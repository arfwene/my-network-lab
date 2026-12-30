"""방화벽(OPNsense) 웹 화면을 콘솔 안에서 보여 준다.

교육생의 브라우저는 랩 관리망에 닿지 않는다. 콘솔이 요청을 받아 그 사람의 랩에 있는
방화벽으로 넘기고, 응답을 받는 대로 흘려보낸다. 실시간 로그처럼 끝나지 않는 응답이 있어
모아서 주면 안 된다.

로그인은 콘솔이 대신 한다. 방화벽의 세션 쿠키는 여기에만 두고 브라우저에 주지 않는다.
주소는 방화벽이 쓰는 그대로다 (/ui/… · /api/… · /javascript/… · /….php). 콘솔은 이 이름을 쓰지 않는다.
"""
import asyncio
import html
import re
import ssl
from urllib.parse import urlencode

import db
import labdesign as L
import state

NODES = {n["name"]: n["stage"] for n in L.TOPO["nodes"] if n["role"] == "edge"}
HOME = "/ui/firewall/filter/"
LIMIT = 8 << 20                         # 넘겨받을 요청 본문의 최대 크기
# 이 연결에만 뜻이 있거나, 콘솔 주소에 붙으면 안 되는 것
DROP = {"connection", "keep-alive", "transfer-encoding", "content-length", "upgrade", "set-cookie",
        "strict-transport-security", "public-key-pins", "clear-site-data", "alt-svc", "server", "date"}
SEND = {"accept", "accept-language", "content-type", "x-csrftoken", "x-requested-with", "user-agent",
        "if-none-match", "if-modified-since", "range", "last-event-id"}

_tls = ssl._create_unverified_context()         # 랩마다 새로 만들어지는 자체 서명 인증서다
_cookie: dict = {}                              # 방화벽 주소 -> 세션 쿠키
_lock: dict = {}


def node_at(stage):
    """이 단계의 랩이 쓰는 방화벽. 없으면 None."""
    return next((n for n, at in NODES.items() if stage in L.ALL_STAGES and L.stage_le(at, stage)), None)


def _ip(lab_id):
    return L.mgmt_ip(lab_id, node_at(state.load(lab_id).get("stage")) or "edge")


class Down(RuntimeError):
    """방화벽에 닿지 못했다. 문장을 그대로 화면에 보여 준다."""


class Reply:
    def __init__(self, status, headers, reader, writer):
        self.status, self.headers, self.r, self.w = status, headers, reader, writer

    def get(self, name, default=""):
        return next((v for k, v in self.headers if k == name), default)

    async def body(self):
        """본문을 오는 대로 준다. 듣는 사람이 떠나면 연결도 닫는다."""
        try:
            if "chunked" in self.get("transfer-encoding").lower():
                while n := int((await self.r.readline()).split(b";")[0] or b"0", 16):
                    while n:
                        b = await self.r.read(min(n, 65536))
                        if not b:
                            return
                        n -= len(b)
                        yield b
                    await self.r.readline()
            else:
                left = int(self.get("content-length", "-1"))
                while left:
                    b = await self.r.read(65536 if left < 0 else min(left, 65536))
                    if not b:
                        return
                    left -= len(b) if left > 0 else 0
                    yield b
        finally:
            self.w.close()

    async def text(self):
        return b"".join([b async for b in self.body()]).decode("utf-8", "replace")


async def _ask(lab_id, method, path, headers=(), body=b"", cookie=""):
    ip = _ip(lab_id)
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(ip, 443, ssl=_tls, limit=1 << 18), 6)
    except (OSError, asyncio.TimeoutError):
        raise Down("방화벽이 아직 켜지지 않았거나 다시 켜지는 중입니다. 30초쯤 뒤에 새로고침해 주세요")
    try:
        head = [f"{method} {path} HTTP/1.1", f"Host: {ip}", "Connection: close", "Accept-Encoding: identity"]
        head += [f"{k}: {v}" for k, v in headers]
        if cookie:
            head.append(f"Cookie: {cookie}")
        if body or method in ("POST", "PUT"):
            head.append(f"Content-Length: {len(body)}")
        w.write("\r\n".join(head).encode("latin-1") + b"\r\n\r\n" + body)
        await w.drain()
        line = await asyncio.wait_for(r.readline(), 90)
        got = []
        while (h := await r.readline()).strip():
            k, _, v = h.decode("latin-1").partition(":")
            got.append((k.strip().lower(), v.strip()))
        return Reply(int(line.split()[1]), got, r, w)
    except (OSError, asyncio.TimeoutError, IndexError, ValueError):
        w.close()
        raise Down("방화벽이 응답하지 않습니다. 잠시 뒤에 새로고침해 주세요")


def _jar(reply, had=""):
    c = dict(x.split("=", 1) for x in had.split("; ") if "=" in x)
    for k, v in reply.headers:
        if k == "set-cookie":
            n, _, val = v.split(";", 1)[0].partition("=")
            c[n] = val
    return "; ".join(f"{k}={v}" for k, v in c.items())


async def _login(lab_id):
    page = await _ask(lab_id, "GET", "/")
    jar, text = _jar(page), await page.text()
    form = {"usernamefld": L.IPAM["access"]["lab_user"], "passwordfld": db.lab_console_password(), "login": "1"}
    # 로그인 화면이 숨겨 둔 값(CSRF)을 함께 돌려준다. 이름이 매번 다르다.
    for tag in re.findall(r"<input[^>]*type=[\"']hidden[\"'][^>]*>", text):
        a = dict(re.findall(r"(\w+)=[\"']([^\"']*)[\"']", tag))
        if a.get("name"):
            form[a["name"]] = html.unescape(a.get("value", ""))
    done = await _ask(lab_id, "POST", "/", [("Content-Type", "application/x-www-form-urlencoded")],
                      urlencode(form).encode(), jar)
    jar = _jar(done, jar)
    await done.text()
    if done.status not in (302, 303):
        raise Down("방화벽에 로그인하지 못했습니다. [시작 상태로 맞추기] 를 누른 뒤 다시 열어 주세요")
    _cookie[_ip(lab_id)] = jar


def _out(reply):
    """로그인이 풀렸는가."""
    return reply.status == 401 or reply.status in (302, 303) and re.match(r"/(\?url=|index\.php|$)", reply.get("location"))


async def session(lab_id, stale=None):
    """로그인된 쿠키. 여러 요청이 한꺼번에 와도 로그인은 한 번만 한다."""
    async with _lock.setdefault(lab_id, asyncio.Lock()):
        if _cookie.get(_ip(lab_id)) in (None, stale):
            await _login(lab_id)
        return _cookie[_ip(lab_id)]


async def ready(lab_id):
    """화면을 열기 전에 로그인이 살아 있는지 본다."""
    jar = await session(lab_id)
    r = await _ask(lab_id, "GET", "/api/core/menu/tree", cookie=jar)
    await r.text()
    if _out(r):
        await session(lab_id, jar)


async def forward(lab_id, method, path, headers, body):
    """요청 하나를 넘긴다. (상태, 헤더, 본문 생성기)"""
    keep = [(k, v) for k, v in headers if k.lower() in SEND]
    jar = await session(lab_id)
    r = await _ask(lab_id, method, path, keep, body, jar)
    if _out(r):
        await r.text()
        r = await _ask(lab_id, method, path, keep, body, await session(lab_id, jar))
    out = [(k, v) for k, v in r.headers if k not in DROP]
    ip = _ip(lab_id)
    out = [(k, v.replace(f"https://{ip}", "") if k == "location" else v) for k, v in out]
    if (n := r.get("content-length")) and "chunked" not in r.get("transfer-encoding"):
        out.append(("content-length", n))
    return r.status, out, r.body()


def forget(lab_id):
    for n in NODES:
        _cookie.pop(L.mgmt_ip(lab_id, n), None)
