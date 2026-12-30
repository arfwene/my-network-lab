"""브라우저 터미널. 랩 장비에 여는 SSH 를 콘솔이 대신 붙들고 있는다.

브라우저는 화면을 옮길 때마다 새로 붙는다. SSH 연결과 지난 출력은 여기 남아 있으므로
다시 붙으면 보던 화면이 그대로 나온다. 붙은 브라우저가 없는 채로 오래 두면 닫는다.

  나가는 것   SSE 하나에 여러 터미널을 함께 싣는다 (브라우저의 동시 연결 수는 정해져 있다)
  들어오는 것  POST. 순서는 브라우저가 앞의 것이 끝난 뒤 보내서 지킨다
"""
import asyncio
import base64
import fcntl
import json
import os
import signal
import struct
import termios
import time
import uuid

import labdesign as L

KEEP = 256 * 1024       # 다시 붙었을 때 보여 줄 지난 출력
PER_USER = 8            # 한 사람이 동시에 열 수 있는 수
ORPHAN = 30 * 60        # 붙은 브라우저가 없을 때 남겨 두는 시간(초)
CHUNK = 16 * 1024

_all: dict = {}


class Full(RuntimeError):
    pass


def _argv(ip):
    """장비에 붙는 명령. 랩을 다시 만들면 호스트 키가 바뀌므로 기억하지 않는다."""
    a = ["ssh", "-tt", "-e", "none", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR",
         "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
         "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]
    j = L.IPAM["access"]["jump_host"]
    if j.get("proxy_via_proxmox"):
        a += ["-o", f"ProxyJump={j.get('proxmox_ssh_user') or 'root'}@{L.IPAM['access']['proxmox']['host_ip']}"]
    return a + [f"{L.IPAM['access']['lab_user']}@{ip}"]


class Term:
    def __init__(self, user, lab_id, node):
        self.id = uuid.uuid4().hex
        self.user, self.lab_id, self.node = user, lab_id, node
        self.buf, self.base = bytearray(), 0        # base = 버린 앞부분의 길이
        self.alive, self.detached = True, time.time()
        self.watch: set = set()
        self.pending = bytearray()
        self.fd = self.proc = None

    @property
    def end(self):
        return self.base + len(self.buf)

    async def open(self, cols, rows):
        self.fd, slave = os.openpty()
        try:
            self._winsize(cols, rows)
            os.set_blocking(self.fd, False)
            self.proc = await asyncio.create_subprocess_exec(
                *_argv(L.mgmt_ip(self.lab_id, self.node)), stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True, env={**os.environ, "TERM": "xterm-256color"})
        except BaseException:
            os.close(self.fd)
            self.fd = None
            raise
        finally:
            os.close(slave)
        asyncio.get_running_loop().add_reader(self.fd, self._read)
        self._waiter = asyncio.create_task(self._wait())

    def _winsize(self, cols, rows):
        cols, rows = max(20, min(int(cols), 400)), max(4, min(int(rows), 200))
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def resize(self, cols, rows):
        if self.alive and self.fd is not None:
            self._winsize(cols, rows)
            self.proc.send_signal(signal.SIGWINCH)

    def _emit(self, data):
        self.buf += data
        if len(self.buf) > KEEP:
            cut = len(self.buf) - KEEP
            del self.buf[:cut]
            self.base += cut
        for ev in self.watch:
            ev.set()

    def _read(self):
        loop = asyncio.get_running_loop()
        try:
            data = os.read(self.fd, CHUNK)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        loop.remove_reader(self.fd)
        if not data:
            return
        self._emit(data)
        # 화면이 못 따라갈 만큼 쏟아지는 출력(yes 등)이 콘솔 전체를 붙들지 않게 잠깐 쉰다.
        if len(data) == CHUNK:
            loop.call_later(0.01, self._resume)
        else:
            self._resume()

    def _resume(self):
        if self.fd is not None:
            asyncio.get_running_loop().add_reader(self.fd, self._read)

    def write(self, data):
        if not self.alive or self.fd is None:
            return
        if len(self.pending) + len(data) > 1024 * 1024:
            raise ValueError("한 번에 붙여 넣기에는 너무 깁니다")
        self.pending += data
        self._flush()

    def _flush(self):
        loop = asyncio.get_running_loop()
        try:
            while self.pending:
                n = os.write(self.fd, self.pending[:1024])
                del self.pending[:n]
        except BlockingIOError:
            loop.add_writer(self.fd, self._flush)
            return
        except OSError:
            self.pending.clear()
        loop.remove_writer(self.fd)

    async def _wait(self):
        await self.proc.wait()
        await asyncio.sleep(0.1)                    # 마지막 출력을 마저 읽는다
        self._shut()

    def _shut(self):
        if self.fd is not None:
            loop = asyncio.get_running_loop()
            loop.remove_reader(self.fd)
            loop.remove_writer(self.fd)
            os.close(self.fd)
            self.fd = None
        self.alive = False
        self.detached = time.time()
        for ev in self.watch:
            ev.set()

    def close(self):
        _all.pop(self.id, None)
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.terminate()
            except ProcessLookupError:
                pass
        self._shut()


def mine(user):
    return [t for t in _all.values() if t.user == user]


def get(user, sid):
    t = _all.get(sid)
    return t if t and t.user == user else None


async def open_(user, lab_id, node, cols, rows):
    for t in mine(user):
        if not t.alive:
            t.close()
    if len(mine(user)) >= PER_USER:
        raise Full(f"터미널은 {PER_USER}개까지 열 수 있습니다. 안 쓰는 것을 닫아 주세요")
    t = Term(user, lab_id, node)
    _all[t.id] = t                                  # 기다리는 사이 한도를 넘지 않게 먼저 넣는다
    try:
        await t.open(cols, rows)
    except BaseException:
        _all.pop(t.id, None)
        raise
    return t


def close_where(user=None, lab_id=None, keep=()):
    """계정을 막거나 랩을 지울 때 그쪽 터미널을 모두 닫는다. keep = 계속 켜 둘 장비."""
    for t in list(_all.values()):
        if (user is None or t.user.lower() == user.lower()) and (lab_id is None or t.lab_id == lab_id) \
                and t.node not in keep:
            t.close()


async def sweep():
    while True:
        await asyncio.sleep(30)
        for t in list(_all.values()):
            if not t.watch and time.time() - t.detached > ORPHAN:
                t.close()


async def stream(user, at, allowed):
    """SSE. at = {터미널 id: 어디까지 받았는가}, allowed() 가 거짓이 되면 끊는다."""
    ts = {sid: t for sid in at if (t := get(user, sid))}
    ev = asyncio.Event()
    for t in ts.values():
        t.watch.add(ev)
    gone = [s for s in at if s not in ts]
    checked = time.time()
    try:
        yield "retry: 1000\n\n"
        for s in gone:
            yield f"event: gone\ndata: {json.dumps({'s': s})}\n\n"
        while ts:
            ev.clear()
            for sid, t in list(ts.items()):
                if at[sid] > t.end:
                    at[sid] = 0
                while at[sid] < t.end:
                    skip = at[sid] < t.base         # 앞부분을 놓쳤다. 화면을 비우고 남은 것부터 준다
                    pos = max(at[sid], t.base)
                    part = bytes(t.buf[pos - t.base:pos - t.base + 65536])
                    at[sid] = pos + len(part)
                    mark = ",".join(f"{k}:{v}" for k, v in at.items() if k in ts)
                    yield (f"id: {mark}\ndata: "
                           + json.dumps({"s": sid, "b": base64.b64encode(part).decode(),
                                         "r": skip and pos > 0, "e": at[sid] >= t.end}) + "\n\n")
                if not t.alive:
                    del ts[sid]
                    t.watch.discard(ev)
                    yield f"event: gone\ndata: {json.dumps({'s': sid})}\n\n"
            if time.time() - checked > 15:
                checked = time.time()
                if not allowed():
                    return
            try:
                await asyncio.wait_for(ev.wait(), 15)
                await asyncio.sleep(0.012)          # 그 사이 쌓인 것을 한 번에 보낸다
            except asyncio.TimeoutError:
                yield ": \n\n"
    finally:
        for t in _all.values():
            if ev in t.watch:
                t.watch.discard(ev)
                t.detached = time.time()


def parse_at(text):
    out = {}
    for part in (text or "").split(",")[:PER_USER * 2]:
        sid, _, n = part.partition(":")
        if sid:
            out[sid] = int(n) if n.isdigit() else 0
    return out
