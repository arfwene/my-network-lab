#!/usr/bin/env python3
"""
STP 계산을 커널 없이 시험한다. 스위치 몇 대를 이어 놓고 케이블을 끊었다 이으며,
루프가 없고 시간이 지나면 모두 이어지는지 본다.

rapid-pvst 는 root 가 사라지면 옛 정보가 이웃 사이를 몇 번 오가는 동안 짧은 루프가 날 수 있다.
실제 장비의 RSTP 도 같다. BPDU 의 수명(6초)이 지나면 끝나야 하므로 BLINK 초까지만 봐준다. pvst 는 한순간도 안 된다.

usage:  python3 tools/check-stp.py [시험 횟수]

루프가 나면 랩 하나로 끝나지 않는다. Proxmox 호스트를 함께 쓰는 다른 VM 까지 느려진다.
그래서 labstp.py 를 고치면 이것부터 돌린다.
"""
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "infra/ansible/roles/switch/files"))
import labstp as S    # noqa: E402

V = 10
BLINK = 8


class Net:
    def __init__(self, n, cables, rapid, seed=0):
        self.now, self.wire, self.down, self.rapid = 0.0, [], set(), rapid
        self.since, self.worst = None, 0.0            # 루프가 시작된 때 · 가장 길었던 루프
        self.rng = random.Random(seed)
        self.cables = cables                          # [((스위치, 포트), (스위치, 포트))]
        self.peer = {}
        for i, (a, b) in enumerate(cables):
            self.peer[a], self.peer[b] = (b, i), (a, i)
        self.fwd = {}
        self.prio = {i: {} for i in range(n)}
        self.sw = [S.Switch(bytes([0x52, 0x54, 0, i + 1, 0, 1]), self.io(i)) for i in range(n)]
        for i in range(n):
            self.setup(i)

    def io(net, me):
        class IO:
            def send(self, port, vlan, data):
                net.wire.append((net.now + net.rng.uniform(.001, .02), me, port, data))

            def state(self, port, vlan, state):
                net.fwd[me, port] = state

            def flush(self, vlan, keep): pass
            def guard(self, port): pass
        return IO()

    def setup(self, i):
        ports = {}
        for (s, p), (_, c) in self.peer.items():
            if s == i:
                ports[p] = dict(num=p, up=(c, i) not in self.down, vlans=frozenset({V}))
        self.sw[i].setup(ports, self.prio[i], self.rapid)

    def cut(self, c, both=True):
        """케이블을 뺀다. both 가 아니면 한쪽만 링크가 내려간 것을 안다."""
        a, b = self.cables[c]
        for s in (a[0], b[0]) if both else (a[0],):
            self.down.add((c, s))
            self.setup(s)

    def join(self, c):
        a, b = self.cables[c]
        for s in (a[0], b[0]):
            self.down.discard((c, s))
            self.setup(s)

    def restart(self, i):
        for k in self.fwd:
            if k[0] == i:
                self.fwd[k] = "BLK"
        self.sw[i] = S.Switch(self.sw[i].mac, self.io(i), self.now)
        self.setup(i)

    def alive(self, c):
        a, b = self.cables[c]
        return (c, a[0]) not in self.down and (c, b[0]) not in self.down

    def run(self, secs):
        end = self.now + secs
        while self.now < end:
            self.now += .01
            for w in sorted(x for x in self.wire if x[0] <= self.now):
                self.wire.remove(w)
                _, s, p, data = w
                (t, q), c = self.peer[s, p]
                if self.alive(c):
                    self.sw[t].receive(q, V, data)
            for s in self.sw:
                s.tick(self.now)
            if not self.loop():
                self.since = None
                continue
            self.since = self.now if self.since is None else self.since
            self.worst = max(self.worst, self.now - self.since + .01)
            assert self.rapid and self.worst < BLINK, f"{self.now:.2f}초에 루프: {self.edges()}"

    def edges(self):
        return [(a[0], b[0]) for c, (a, b) in enumerate(self.cables)
                if self.alive(c) and self.fwd.get(a) == self.fwd.get(b) == "FWD"]

    def loop(self):
        """양쪽이 모두 FWD 인 케이블만 따라가도 돌아오면 루프다."""
        up = list(range(len(self.sw)))

        def find(x):
            while up[x] != x:
                x = up[x]
            return x
        for a, b in self.edges():
            a, b = find(a), find(b)
            if a == b:
                return True
            up[a] = b
        return False

    def parts(self, edges):
        group = {i: i for i in range(len(self.sw))}
        for _ in group:
            for a, b in edges:
                group[a] = group[b] = min(group[a], group[b])
        return tuple(group.values())

    def settled(self):
        live = [(a[0], b[0]) for c, (a, b) in enumerate(self.cables) if self.alive(c)]
        return self.parts(self.edges()) == self.parts(live)


TRIANGLE = [((0, 3), (1, 1)), ((0, 4), (2, 1)), ((1, 2), (2, 2)), ((1, 3), (2, 3))]


def shake(n, rng, times, still):
    """케이블을 뺐다 꽂고, priority 를 바꾸고, 스위치를 다시 켠다."""
    for _ in range(times):
        c, what = rng.randrange(len(n.cables)), rng.random()
        if not n.alive(c):
            n.join(c)
        elif what < .6:
            n.cut(c, rng.random() < .7)
        elif what < .9:
            s = rng.randrange(len(n.sw))
            n.prio[s] = {V: rng.randrange(16) * 4096}
            n.setup(s)
        else:
            n.restart(rng.randrange(len(n.sw)))
        n.run(rng.uniform(0, 12))
    n.run(still)
    assert n.settled(), "끝까지 이어지지 않았다"


def main(rounds):
    for rapid in (False, True):
        n = Net(3, TRIANGLE, rapid)
        n.run(35)
        assert n.settled(), "삼각형이 이어지지 않았다"
        assert n.sw[1].trees[V].root[1] == n.sw[0].mac, "MAC 이 가장 작은 스위치가 root 여야 한다"
        n.prio[1] = {V: 24576}
        n.setup(1)
        n.run(40)
        assert n.sw[0].trees[V].root[1] == n.sw[1].mac and n.settled(), "priority 로 root 가 바뀌어야 한다"
        t = n.now
        n.cut(0)
        while not n.settled():
            n.run(.1)
            assert n.now - t < 60, "돌아가는 길이 열리지 않았다"
        print(f"{'rapid-pvst' if rapid else 'pvst'}: root 쪽 케이블을 빼고 {n.now - t:.1f}초 뒤에 이어졌다")
    worst = []
    for k in range(rounds):                           # 랩의 구성
        rng = random.Random(-k - 1)
        n = Net(3, TRIANGLE, k % 3 > 0, k)
        n.run(rng.uniform(0, 40))
        shake(n, rng, 6, 75)
        worst.append(n.worst)
    print(f"랩의 삼각형 {rounds}번: 모두 이어짐. 짧은 루프 {sum(w > 0 for w in worst)}번, 가장 긴 것 {max(worst):.2f}초")
    worst = []
    for k in range(rounds):
        rng = random.Random(k)
        size, num, cables = rng.randint(3, 5), {}, []

        def port(s):
            num[s] = num.get(s, 0) + 1
            return s, num[s]
        for s in range(1, size):
            cables.append((port(rng.randrange(s)), port(s)))
        for _ in range(rng.randint(1, 4)):
            a, b = rng.sample(range(size), 2)
            cables.append((port(a), port(b)))
        n = Net(size, cables, rng.random() < .6, k)
        n.run(rng.uniform(0, 40))
        shake(n, rng, 4, 75)
        worst.append(n.worst)
    print(f"무작위 구성 {rounds}개: 모두 이어짐. 짧은 루프 {sum(w > 0 for w in worst)}번, 가장 긴 것 {max(worst):.2f}초")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
