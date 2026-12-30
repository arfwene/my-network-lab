"""STP (802.1D · 802.1w) 를 VLAN 마다 하나씩 돌린다. Cisco 의 pvst · rapid-pvst 와 같은 동작이다.

여기는 계산만 한다. 프레임을 보내고 포트의 상태를 바꾸는 일은 io 가 맡는다 (switchd).
그래서 커널 없이도 스위치 여러 대를 이어 시험할 수 있다 (tools/check-stp.py).

  io.send(port, vlan, bpdu)     BPDU 를 보낸다
  io.state(port, vlan, state)   포트의 상태를 바꾼다: BLK · LIS · LRN · FWD
  io.flush(vlan, keep)          배운 MAC 주소를 지운다. keep 포트는 그대로 둔다
  io.guard(port)                BPDU guard 가 걸린 포트로 BPDU 가 왔다
"""
import struct

HELLO, MAXAGE, DELAY = 2, 20, 15
TC, PROPOSAL, LEARN, FORWARD, AGREE, TCA = 1, 2, 0x10, 0x20, 0x40, 0x80
ROLE_BITS = {"altn": 1, "back": 1, "root": 2, "desg": 3}
INFINITE = (1 << 17, b"\xff" * 6)


def pack(kind, flags=0, root=INFINITE, cost=0, bridge=INFINITE, port=0, age=0):
    if kind == "tcn":
        return bytes([0x42, 0x42, 3, 0, 0, 0, 0x80])
    ver = (0, 0) if kind == "conf" else (2, 2)
    body = struct.pack("!BBBHBBBH6sIH6sHHHHH", 0x42, 0x42, 3, 0, *ver, flags, root[0], root[1], cost,
                       bridge[0], bridge[1], port, int(age * 256), MAXAGE * 256, HELLO * 256, DELAY * 256)
    return body + (b"\0" if kind == "rst" else b"")


def unpack(b):
    """BPDU 를 읽는다. 아니면 None."""
    if b[:3] != b"\x42\x42\x03" or b[3:5] != b"\0\0" or len(b) < 7:
        return None
    if b[6] == 0x80:
        return {"kind": "tcn"}
    if b[6] not in (0, 2) or len(b) < 38:
        return None
    flags, rp, rm, cost, bp, bm, port, age, maxage = struct.unpack("!BH6sIH6sHHH", b[7:34])
    return {"kind": "rst" if b[6] == 2 else "conf", "flags": flags, "age": age / 256, "maxage": maxage / 256,
            "vec": ((rp, rm), cost, (bp, bm), port)}


class Port:
    """장비의 포트 하나. VLAN 마다의 상태는 Leg 가 갖는다."""

    def __init__(self, name, num):
        self.name, self.num, self.up = name, num, False
        self.cost, self.vcost, self.prio = 4, {}, 128
        self.edge = self.guard = False
        self.vlans = frozenset()
        self.heard = False                 # BPDU 를 받은 적이 있다. 그러면 portfast 로 보지 않는다

    @property
    def pid(self):
        return self.prio << 8 | self.num


class Leg:
    """VLAN 하나에서 본 포트."""

    def __init__(self, port):
        self.port, self.role, self.state = port, None, "BLK"
        self.info = None                   # 이 케이블에서 들은 가장 좋은 BPDU 의 (root, cost, bridge, port)
        self.age = self.heard = self.expire = self.next = 0
        self.agreed = self.tca = False
        self.tc = 0

    @property
    def edge(self):
        return self.port.edge and not self.port.heard


class Tree:
    """VLAN 하나의 spanning tree."""

    def __init__(self, sw, vlan):
        self.sw, self.vlan, self.legs = sw, vlan, {}
        self.prio = 32768
        self.root, self.cost, self.via = None, 0, None
        self.tc_until = 0
        self.tcn = self.saw_tc = False
        self.changes, self.changed = 0, None

    @property
    def me(self):
        return (self.prio + self.vlan, self.sw.mac)

    def cost_of(self, leg):
        return leg.port.vcost.get(self.vlan, leg.port.cost)

    def offer(self, leg):
        return (self.root, self.cost, self.me, leg.port.pid)

    # ------------------------------------------------------------ 계산
    def compute(self):
        me, now = self.me, self.sw.now
        best, via = (me, 0, me, 0, 0), None
        for leg in self.legs.values():
            if leg.info and leg.info[2] != me:
                c = (leg.info[0], leg.info[1] + self.cost_of(leg), leg.info[2], leg.info[3], leg.port.pid)
                if c < best:
                    best, via = c, leg
        if (best[0], best[1]) != (self.root, self.cost) or via is not self.via:
            for leg in self.legs.values():
                leg.agreed = False
        self.root, self.cost, self.via = best[0], best[1], via
        # root port 를 맨 뒤에 연다. 먼저 열면 막기 전의 포트와 함께 잠깐 루프가 된다.
        for leg in sorted(self.legs.values(), key=lambda x: x is via):
            if leg is via:
                role = "root"
            elif leg.info and leg.info < self.offer(leg):
                role = "back" if leg.info[2] == me else "altn"
            else:
                role, leg.info = "desg", None
            was, leg.role = leg.role, role
            if role in ("altn", "back"):
                self.put(leg, "BLK")
            elif self.sw.rapid and was == "root" and role == "desg":
                self.put(leg, "LIS")
                leg.next = now + DELAY
            elif role == "root" and self.sw.rapid:    # 예전 root port 는 위에서 이미 막았다
                self.put(leg, "FWD")
            elif leg.state == "BLK":
                if role == "desg" and leg.edge:
                    self.put(leg, "FWD")
                else:
                    self.put(leg, "LIS")
                    leg.next = now + DELAY

    def put(self, leg, state):
        if leg.state == state:
            return
        was, leg.state = leg.state, state
        self.sw.io.state(leg.port.name, self.vlan, state)
        if not leg.edge and (state == "FWD" or was == "FWD" and not self.sw.rapid):
            self.topology_change(None)

    def topology_change(self, source):
        """길이 바뀌었다. 배운 MAC 주소를 지우고 다른 스위치에도 알린다."""
        now = self.sw.now
        self.changes, self.changed = self.changes + 1, now
        self.sw.io.flush(self.vlan, source.port.name if source else None)
        if self.sw.rapid:
            for leg in self.legs.values():
                if leg is not source and leg.role in ("root", "desg") and not leg.edge:
                    leg.tc = now + 2 * HELLO
        elif self.via is None:
            self.tc_until = now + MAXAGE + DELAY
        else:
            self.tcn = True

    # ------------------------------------------------------------ 보내기
    def send(self, leg, extra=0):
        if not leg.port.up:
            return
        flags = extra
        if self.sw.rapid:
            flags |= ROLE_BITS[leg.role] << 2
            flags |= (LEARN if leg.state in ("LRN", "FWD") else 0) | (FORWARD if leg.state == "FWD" else 0)
            flags |= TC if leg.tc > self.sw.now else 0
            flags |= PROPOSAL if leg.role == "desg" and leg.state in ("LIS", "LRN") else 0
        else:
            flags |= TC if self.tc_until > self.sw.now or self.via and self.saw_tc else 0
            flags |= TCA if leg.tca else 0
            leg.tca = False
        #  들은 뒤로 지난 시간도 나이에 넣는다. 빼면 사라진 root 의 정보가 옮겨 갈 때마다 젊어진다.
        age = self.via.age + self.sw.now - self.via.heard + 1 if self.via else 0
        if age < MAXAGE:
            self.sw.io.send(leg.port.name, self.vlan, pack("rst" if self.sw.rapid else "conf", flags, self.root,
                                                           self.cost, self.me, leg.port.pid, age))

    def announce(self):
        for leg in self.legs.values():
            if leg.role == "desg":
                self.send(leg)

    # ------------------------------------------------------------ 받기
    def receive(self, leg, b):
        now = self.sw.now
        if b["kind"] == "tcn":
            if leg.role == "desg":
                leg.tca = True
                self.topology_change(leg)
                self.send(leg)
            return
        vec, flags = b["vec"], b["flags"]
        role = flags >> 2 & 3 if b["kind"] == "rst" else 3
        if flags & AGREE and b["kind"] == "rst":     # 지금 내가 제안하는 값에 대한 동의만 받는다
            if self.sw.rapid and leg.role == "desg" and vec == self.offer(leg):
                leg.agreed = True
                self.put(leg, "FWD")
            return
        if vec[2] == self.me and vec[3] == leg.port.pid or b["age"] >= b["maxage"]:
            return
        if role != 3:                                # root · alternate 포트가 보낸 것은 견줄 값이 아니다
            if flags & TC and leg.role == "desg":
                self.topology_change(leg)
            return
        old = leg.info
        #  priority 를 바꾼 이웃도 같은 이웃이다. MAC 과 포트 번호로 가려낸다.
        same = old is not None and (old[2][1], old[3] & 255) == (vec[2][1], vec[3] & 255)
        if vec[0][1] == self.sw.mac and vec[0] != self.me:
            vec = (INFINITE, *vec[1:])               # 내가 priority 를 바꾸기 전의 값이 아직 돌고 있다
        if vec < (old or self.offer(leg)) or same and (self.sw.rapid or vec == old):
            leg.info, leg.age, leg.heard = vec, b["age"], now
            leg.expire = now + min(3 * HELLO if self.sw.rapid else MAXAGE, b["maxage"] - b["age"])
            was = self.via
            self.compute()
            if self.via is not was or old != vec:
                self.sw.say(f"VLAN{self.vlan:04d} root {self.root[0]} via {self.via.port.name if self.via else 'self'}")
        else:                                        # 못한 값은 전달하지 않는다. 사라진 root 가 계속 돌게 된다
            if leg.role == "desg":
                self.send(leg)                       # 내 값을 알려 준다
            return
        #  root 가 바뀌어도 hello 를 기다려 알린다. 바로 알리면 옛 정보가 도는 동안 BPDU 가 폭증한다.
        if leg.role == "desg":
            self.send(leg)
        if leg.role not in ("root", "altn"):
            return
        if self.sw.rapid:
            if flags & TC and leg.role == "root":
                self.topology_change(leg)
            if flags & PROPOSAL:
                if leg.role == "root":               # 아래쪽을 먼저 막고 나서 동의한다
                    for x in self.legs.values():
                        if x.role == "desg" and not x.edge and not x.agreed and x.state != "LIS":
                            self.put(x, "LIS")
                            x.next = now + DELAY
                    self.put(leg, "FWD")
                #  받은 값을 그대로 돌려준다. 늦게 도착한 동의를 상대가 가려낼 수 있다.
                self.sw.io.send(leg.port.name, self.vlan, pack(
                    "rst", AGREE | ROLE_BITS[leg.role] << 2 | (FORWARD | LEARN if leg.state == "FWD" else 0), *vec))
                self.announce()
        elif leg is self.via:
            if flags & TCA:
                self.tcn = False
            tc = bool(flags & TC)
            if tc and not self.saw_tc:
                self.sw.io.flush(self.vlan, None)
            self.saw_tc = tc
            self.announce()

    # ------------------------------------------------------------ 시간
    def tick(self, hello):
        now, lost = self.sw.now, False
        for leg in self.legs.values():
            if leg.info and now >= leg.expire:
                leg.info, lost = None, True
        if lost:
            self.compute()
            self.sw.say(f"VLAN{self.vlan:04d} BPDU 가 끊겨 다시 계산했다: root {self.root[0]}")
        for leg in self.legs.values():
            if leg.state in ("LIS", "LRN") and now >= leg.next:
                leg.next = now + DELAY
                self.put(leg, "LRN" if leg.state == "LIS" else "FWD")
        if hello:
            if self.via is None:
                self.saw_tc = self.tcn = False
            if self.sw.rapid or self.via is None:
                self.announce()
            elif self.tcn:
                self.sw.io.send(self.via.port.name, self.vlan, pack("tcn"))


class Switch:
    def __init__(self, mac, io, now=0.0):
        self.mac, self.io, self.now, self.rapid = mac, io, now, False
        self.ports, self.trees, self.hello = {}, {}, 0.0

    def say(self, text):
        log = getattr(self.io, "log", None)
        if log:
            log(text)

    def setup(self, ports, prios, rapid):
        """설정이나 케이블의 상태가 바뀌었다. ports: {이름: 값들}, prios: {VLAN: priority}"""
        touched = set()
        if rapid != self.rapid:                       # 방식을 바꾸면 처음부터 다시 계산한다
            self.rapid = rapid
            for t in self.trees.values():
                for leg in t.legs.values():
                    leg.info = leg.role = None
                    leg.state = "BLK"
                    self.io.state(leg.port.name, t.vlan, "BLK")
            touched |= self.trees.keys()
        for n in self.ports.keys() - ports.keys():
            touched |= self.drop(self.ports.pop(n))
        for n, want in ports.items():
            p = self.ports.get(n) or self.ports.setdefault(n, Port(n, want["num"]))
            if p.up and not want["up"]:
                touched |= self.drop(p)
                p.heard = False
            before = (p.up, p.cost, p.vcost, p.prio, p.edge, p.vlans)
            for k, v in want.items():
                setattr(p, k, v)
            if before != (p.up, p.cost, p.vcost, p.prio, p.edge, p.vlans):
                touched |= p.vlans
            for t in list(self.trees.values()):
                if n in t.legs and (not p.up or t.vlan not in p.vlans):
                    del t.legs[n]
                    touched.add(t.vlan)
            for v in p.vlans if p.up else ():
                t = self.trees.get(v) or self.trees.setdefault(v, Tree(self, v))
                if n not in t.legs:
                    t.legs[n] = Leg(p)
                    self.io.state(n, v, "BLK")
                    touched.add(v)
        for v, t in list(self.trees.items()):
            if not t.legs:
                del self.trees[v]
            elif t.prio != prios.get(v, 32768):
                t.prio = prios.get(v, 32768)
                touched.add(v)
        for v in sorted(touched & self.trees.keys()):
            t = self.trees[v]
            for leg in t.legs.values():
                if leg.edge and leg.state in ("LIS", "LRN") and leg.role == "desg":
                    t.put(leg, "FWD")
            t.compute()
            t.announce()

    def drop(self, port):
        out = set()
        for t in self.trees.values():
            leg = t.legs.pop(port.name, None)
            if leg:
                self.io.state(port.name, t.vlan, "BLK")
                out.add(t.vlan)
                if leg.state == "FWD" and not leg.edge:
                    t.topology_change(None)
        return out

    def receive(self, name, vlan, data):
        p, b = self.ports.get(name), unpack(data)
        if not p or not p.up or b is None:
            return
        if p.guard:
            self.io.guard(name)
            return
        if p.edge and not p.heard:
            p.heard = True                            # portfast 포트에 스위치가 연결됐다
            for t in self.trees.values():
                leg = t.legs.get(name)
                if leg and leg.state == "FWD":
                    t.put(leg, "LIS")
                    leg.next = self.now + DELAY
        t = self.trees.get(vlan)
        if t and name in t.legs:
            t.receive(t.legs[name], b)

    def tick(self, now):
        self.now = now
        hello = now >= self.hello
        if hello:
            self.hello = now + HELLO
        for t in self.trees.values():
            t.tick(hello)
