#!/usr/bin/env python3
"""교재의 움직이는 그림(WebP)을 만든다. 결과는 console/static/doc/ 에 둔다.

시간에 따라 바뀌는 동작만 여기서 만든다. 나머지는 교재의 labdiagram 으로 그린다.
만든 파일을 함께 커밋하므로 콘솔 서버에는 Pillow 도 글꼴도 필요 없다.

    pip install pillow
    python3 tools/anim.py --font NotoSansCJK-Regular.ttc --bold NotoSansCJK-Bold.ttc [이름 …]

그림 하나는 장면 함수 하나다. 함수는 t(초)에 보일 모습을 그린다.
좌표는 폭 360 기준이다. 휴대폰 화면에 그대로 들어가는 크기라 글자가 줄어들지 않는다.
주소는 적지 않는다. 랩마다 다른 값이라 그림에 박아 둘 수 없다.
"""
import argparse
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "console/static/doc"
W, UP, OUTW, FPS = 360, 5, 900, 12
INK, MUTED, WIRE, WARN, BAD, OK = "#171717", "#777777", "#a3a3a3", "#f5a623", "#b45309", "#1a7f37"
VA, VB = "#2f6fd0", "#a83a8e"
FONT = {}


class Pic:
    def __init__(self, h):
        self.im = Image.new("RGB", (W * UP, h * UP), "#ffffff")
        self.d = ImageDraw.Draw(self.im)
        self.h = h

    def text(self, x, y, s, size=11, color=INK, bold=False, anchor="mm"):
        key = (bold, size)
        if key not in FONT:
            FONT[key] = ImageFont.truetype(FONT["bold" if bold else "font"], int(size * UP), index=1)
        self.d.text((x * UP, y * UP), s, font=FONT[key], fill=color, anchor=anchor)

    def line(self, a, b, color=WIRE, w=1.4):
        self.d.line([a[0] * UP, a[1] * UP, b[0] * UP, b[1] * UP], fill=color, width=int(w * UP))

    def box(self, x, y, w, h, fill="#ffffff", edge=None, r=3, lw=1):
        self.d.rounded_rectangle([x * UP, y * UP, (x + w) * UP, (y + h) * UP], r * UP, fill=fill,
                                 outline=edge, width=int(lw * UP) if edge else 0)

    def dot(self, x, y, color, r=4.5):
        self.d.ellipse([(x - r) * UP, (y - r) * UP, (x + r) * UP, (y + r) * UP], fill=color)

    def cross(self, x, y, r=6, color=BAD):
        self.line((x - r, y - r), (x + r, y + r), color, 2.4)
        self.line((x - r, y + r), (x + r, y - r), color, 2.4)

    def switch(self, x, y, name, w=48, up=False):
        self.box(x - w / 2, y - 12, w, 24, "#dcfce7", "#8fb79a")
        self.text(x, y, name, 11, bold=True)

    def pc(self, x, y, name, below=True):
        self.box(x - 16, y - 12, 32, 20, "#dbeafe", "#8ea9cc")
        self.box(x - 9, y + 10, 18, 3, "#a3a3a3", r=1)
        self.text(x, y + 22 if below else y - 20, name, 10.5, bold=True)

    def router(self, x, y, name, off=False):
        self.dot(x, y, "#cccccc" if off else "#d3b85a", 15.5)
        self.dot(x, y, "#f3f3f3" if off else "#fef3c7", 14.5)
        self.text(x, y, name, 11, MUTED if off else INK, True)

    def server(self, x, y, name):
        self.box(x - 12, y - 15, 24, 30, "#ede4f3", "#9673a6")
        for k in (-6, 2):
            self.line((x - 7, y + k), (x + 7, y + k), "#9673a6", 1)
        self.text(x, y + 25, name, 10.5, bold=True)

    def fw(self, x, y, name):
        self.box(x - 18, y - 14, 36, 28, "#fde2e0", "#b85450")
        self.line((x - 18, y - 5), (x + 18, y - 5), "#b85450", .8)
        self.line((x - 18, y + 5), (x + 18, y + 5), "#b85450", .8)
        for k, r in ((-6, 0), (8, 0), (0, 1), (-6, 2), (8, 2)):
            self.line((x + k, y - 14 + r * 10), (x + k, y - 5 + r * 10 - (r == 2)), "#b85450", .8)
        self.text(x, y + 24, name, 10.5, bold=True)

    def chip(self, x, y, s, color=VA, solid=False, size=10):
        self.text(-99, -99, "")
        self.text(-99, -99, "", size, bold=True)
        w = self.d.textlength(s, font=FONT[(True, size)]) / UP + 12
        self.box(x - w / 2, y - 9, w, 18, color if solid else "#ffffff", color, 4, 1.3)
        self.text(x, y, s, size, "#ffffff" if solid else color, True)

    def frame(self, x, y, tag=None, grow=1.0, label=None):
        """지나가는 프레임. tag 가 있으면 가운데에 VLAN 칸이 끼어든다."""
        if label:
            self.box(x - 19, y - 9, 38, 18, "#ffffff", VA, 2, 1.3)
            self.text(x, y, label, 10.5, VA, True)
            return
        tw = 44 * grow if tag else 0
        x0 = x - (52 + tw) / 2
        self.box(x0, y - 9, 24, 18, "#ffffff", "#666666", 0)
        self.text(x0 + 12, y, "MAC", 8.5)
        if tag:
            c = VA if tag == 10 else VB
            self.box(x0 + 24, y - 9, tw, 18, c, c, 0)
            if grow > .95:
                self.text(x0 + 24 + tw / 2, y, f"VLAN {tag}", 8.5, "#ffffff", True)
        self.box(x0 + 24 + tw, y - 9, 28, 18, "#eeeeee", "#666666", 0)
        self.text(x0 + 38 + tw, y, "데이터", 8.5)

    def say(self, t, lines):
        """[(시작 초, 글자)] 가운데 지금 보일 설명."""
        now = [s for a, s in lines if a <= t]
        self.box(10, self.h - 34, W - 20, 26, "#f4f4f5", r=5)
        if now:
            self.text(W / 2, self.h - 21, now[-1], 11.5, bold=True)


def ease(u):
    return u * u * (3 - 2 * u)


def on(p, q, u):
    return p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * u


def go(t, a, b, p, q):
    """a 초에서 b 초까지 p 에서 q 로. 그 시간이 아니면 None."""
    return on(p, q, ease((t - a) / (b - a))) if a <= t < b else None


def along(t, a, hop, pts):
    """a 초에 떠나 한 구간을 hop 초에 지난다. (위치, 지난 구간 수). 떠나기 전과 도착한 뒤에는 None."""
    k = int((t - a) // hop)
    if t < a or k >= len(pts) - 1:
        return None
    return on(pts[k], pts[k + 1], (t - a) / hop - k), k


# ------------------------------------------------------------------ 장면
def mac_learning(t):
    c = Pic(216)
    A, B, C = (40, 136), (112, 136), (184, 136)
    port = {"A": (40, 58), "B": (112, 58), "C": (184, 58)}
    for n, p in zip("ABC", (A, B, C)):
        c.line(port[n], p)
    c.box(14, 26, 196, 32, "#dcfce7", "#8fb79a")
    c.text(112, 36, "스위치", 11, bold=True)
    for i, n in enumerate("ABC"):
        c.text(port[n][0], 50, f"port{i + 1}", 9, MUTED)
        c.pc(port[n][0], 136, n)
    c.text(288, 20, "MAC 주소 테이블", 11, bold=True)
    c.box(230, 30, 116, 72, "#ffffff", "#cccccc")
    c.line((230, 50), (346, 50), "#cccccc", 1)
    c.text(259, 40, "MAC", 9.5, MUTED)
    c.text(316, 40, "포트", 9.5, MUTED)
    for i, (at, m, p) in enumerate([(1.9, "A", "port1"), (6.2, "C", "port3")]):
        if t >= at:
            y = 63 + 24 * i
            if t < at + 1.4:
                c.box(233, y - 10, 110, 20, "#fef3c7", r=2)
            c.text(259, y, m, 11, bold=True)
            c.text(316, y, p, 10.5)
    moves = [(.8, 1.8, "A", 1, "A→C"), (3.2, 4.2, "B", 0, "A→C"), (3.2, 4.2, "C", 0, "A→C"),
             (5.1, 6.1, "C", 1, "C→A"), (7.6, 8.6, "A", 0, "C→A"),
             (9.8, 10.7, "A", 1, "A→C"), (11.0, 12.0, "C", 0, "A→C")]
    for a, b, n, upward, label in moves:
        low, high = (port[n][0], 118), (port[n][0], 70)
        p = go(t, a, b, *((low, high) if upward else (high, low)))
        if p:
            c.frame(*p, label=label)
    if 4.2 <= t < 5.1:
        c.cross(112, 118)
    c.say(t, [(0, "A 가 C 에게 보냅니다"), (1.9, "출발지 A 를 port1 로 배웁니다"),
              (3.0, "C 를 모르므로 나머지 포트로 모두"), (4.2, "B 는 버리고, C 는 받습니다"),
              (5.1, "C 가 답합니다"), (6.2, "출발지 C 를 port3 으로 배웁니다"),
              (7.5, "A 는 테이블에 있으니 port1 로만"), (9.7, "이제 A 가 보내면 port3 으로만 갑니다")])
    return c


def vlan_tag(t):
    c = Pic(214)
    s1, s2 = (118, 88), (242, 88)
    ends = {10: ((34, 50), (326, 50)), 20: ((34, 122), (326, 122))}
    for v, (l, r) in ends.items():
        c.line(l, s1, VA if v == 10 else VB)
        c.line(r, s2, VA if v == 10 else VB)
    c.line(s1, s2, "#666666", 3)
    c.text(180, 116, "trunk", 10.5, MUTED, True)
    c.text(76, 116 + 26, "access", 10, MUTED)
    c.text(284, 116 + 26, "access", 10, MUTED)
    for n, v, i in (("영업1", 10, 0), ("영업3", 10, 1), ("개발1", 20, 0), ("개발3", 20, 1)):
        c.pc(*ends[v][i], n, below=v == 20)
    c.switch(*s1, "1층")
    c.switch(*s2, "2층")
    for v, o in ((10, 0.6), (20, 9.4)):
        l, r = ends[v]
        k = 1 if v == 10 else .72
        d = lambda x: o + x * k                           # noqa: E731
        up = -26 if v == 10 else 26
        a, b = (s1[0], s1[1] + up), (s2[0], s2[1] + up)
        for p, tag, g in ((go(t, d(0), d(1.4), (l[0] + 14, l[1]), a), None, 1),
                          (a if d(1.4) <= t < d(2.8) else None, v, min(1, max(0, (t - d(1.7)) / .5))),
                          (go(t, d(2.8), d(4.4), a, b), v, 1),
                          (b if d(4.4) <= t < d(6.0) else None, v, max(0, 1 - max(0, t - d(5.1)) / .5)),
                          (go(t, d(6.0), d(7.4), b, (r[0] - 14, r[1])), None, 1)):
            if p:
                c.frame(*p, tag if g > .02 else None, g)
    c.say(t, [(0, "PC 는 태그 없이 보냅니다"), (2.0, "1층이 VLAN 10 태그를 끼워 넣습니다"),
              (3.4, "트렁크에서는 태그가 붙어 있습니다"), (5.0, "2층이 번호를 읽고 태그를 뗍니다"),
              (6.6, "받는 PC 도 태그를 보지 못합니다"), (9.2, "개발부의 프레임은 번호만 다릅니다"),
              (13.8, "2층은 번호를 보고 받을 PC 를 가립니다")])
    return c


def stp_storm(t):
    c = Pic(248)
    pc3, s3, s4, s5, pc5 = (34, 100), (116, 100), (232, 46), (232, 154), (326, 46)
    hop, sent = .6, [1.0, 6.25, 8.35, 10.3, 11.42]
    ring = [s3, s4, s5]
    live, got = [], 0
    for at in sent:
        if t < at:
            continue
        if t < at + hop:
            live.append((on(pc3, s3, (t - at) / hop), VA))
            continue
        k = int((t - at - hop) / hop)
        u = (t - at - hop) / hop - k
        for way in (1, -1):
            p, q = ring[(k * way) % 3], ring[((k + 1) * way) % 3]
            live.append((on(p, q, u), WARN))
            if k and p == s4:
                live.append((on(s4, pc5, u), WARN))
            if k and p == s3:
                live.append((on(s3, pc3, u), WARN))
            got += sum(1 for j in range(1, k) if ring[(j * way) % 3] == s4)
    n = 2 * sum(t >= at + hop for at in sent)
    heat = ["#a3a3a3", "#e0b060", "#e8983a", "#df7a28", "#cf5a1e", "#b91c1c"][n // 2]
    c.line(pc3, s3)
    c.line(s4, pc5)
    for a, b in ((s3, s4), (s4, s5), (s5, s3)):
        c.line(a, b, heat, 1.4 + n * .35)
    for p, col in live:
        c.dot(*p, col)
    c.pc(*pc3, "pc3")
    c.pc(*pc5, "pc5")
    for p, name in ((s3, "sw3"), (s4, "sw4"), (s5, "sw5")):
        c.switch(*p, name)
    c.text(16, 18, f"고리를 도는 프레임  {n}", 11.5, BAD if n else MUTED, True, "lm")
    c.text(16, 36, f"pc5 가 받은 프레임  {got}", 11.5, BAD if got > 1 else MUTED, True, "lm")
    c.say(t, [(0, "STP 가 없는 고리"), (1.0, "pc3 이 broadcast 를 하나 보냅니다"),
              (1.7, "sw3 이 양쪽으로 내보내 둘이 됩니다"), (3.2, "사라지지 않고 계속 돕니다"),
              (6.0, "broadcast 가 나올 때마다 더 쌓입니다"), (11.6, "케이블이 가득 차 통신이 멈춥니다")])
    return c


CUT, SLOW = 2.4, 8.0                 # 끊는 때, PVST+ 의 30초를 줄여 보여 주는 시간


def stp_failover(t):
    c = Pic(330)
    clock = min(30, max(0, (t - CUT) / SLOW * 30))
    for y0, name, rapid in ((0, "PVST+", False), (146, "Rapid PVST+", True)):
        pc3, s3, s4, s5, pc5 = (30, y0 + 84), (102, y0 + 84), (226, y0 + 52), (226, y0 + 122), (326, y0 + 52)
        back = CUT + (.12 if rapid else SLOW)
        cut, opened = t >= CUT, t >= back
        c.box(6, y0 + 6, W - 12, 138, "#ffffff", "#dddddd", 6)
        c.text(16, y0 + 21, name, 12.5, INK, True, "lm")
        c.line(pc3, s3)
        c.line(s4, pc5)
        c.line(s4, s5)
        c.line(s3, s4, "#dddddd" if cut else WIRE)
        c.line(s3, s5, WIRE if opened else "#dddddd")
        at = CUT - 2.4
        while at <= t:                                    # ping 을 일정한 간격으로 보낸다
            u, sp = t - at, .38
            hitcut = at + sp <= CUT < at + 2 * sp
            if at + sp < CUT:
                path = [pc3, s3, s4, pc5]
            elif at + sp >= back:
                path = [pc3, s3, s5, s4, pc5]
            else:
                path = [pc3, s3]
            k = int(u / sp)
            if k < len(path) - 1:
                p = on(path[k], path[k + 1], u / sp - k)
                if not (hitcut and t >= CUT):
                    c.dot(*p, VA, 4)
            elif len(path) == 2 and u < sp + .25:
                c.cross(s3[0] + 34, s3[1], 4)
            at += .4
        if cut:
            c.cross(*on(s3, s4, .5))
        mid = on(s3, s5, .5)
        state, col = (("FWD", OK) if opened else ("BLK", BAD) if not cut else
                      ("LIS", BAD) if clock < 15 else ("LRN", BAD))
        c.box(mid[0] - 17, mid[1] - 8, 34, 16, col, r=8)
        c.text(*mid, state, 9.5, "#ffffff", True)
        c.pc(*pc3, "pc3")
        c.pc(*pc5, "pc5")
        for p, nm in ((s3, "sw3"), (s4, "sw4"), (s5, "sw5")):
            c.switch(*p, nm, 42)
        if cut:
            sec = clock if not rapid else min(clock, 1)
            word = "1초 안에 다시 통신" if rapid else f"{sec:.0f}초 뒤 다시 통신" if opened else f"{sec:.0f}초째 끊김"
            c.text(344, y0 + 21, word, 11.5, OK if opened else BAD, True, "rm")
    c.say(t, [(0, "평소에는 sw4 로 바로 갑니다"), (CUT, "sw3 과 sw4 사이가 끊겼습니다"),
              (CUT + 1.6, "PVST+ 는 Listening 15초를 기다리고"), (CUT + SLOW / 2, "Learning 15초를 더 기다립니다"),
              (CUT + SLOW, "막아 둔 포트가 열려 sw5 로 돌아갑니다")])
    return c


def etherchannel(t):
    c = Pic(212)
    a, b, s4, s5, srv = (30, 48), (30, 122), (112, 85), (236, 85), (326, 85)
    y1, y2, cut, moved = 71, 99, 4.4, 6.6
    c.line(a, s4)
    c.line(b, s4)
    c.line(s5, srv)
    for y, dead, name in ((y1, t >= cut, "케이블 1"), (y2, False, "케이블 2")):
        c.line((s4[0], y), (s5[0], y), "#dddddd" if dead else WIRE, 2)
        c.text(190, y - 14 if y == y1 else y + 14, name, 10, MUTED)
    c.d.ellipse([147 * UP, 62 * UP, 157 * UP, 108 * UP], outline=OK, width=int(1.6 * UP))
    c.text(142, 50, "Po1", 10.5, OK, True)
    for src, col, off in ((a, VA, 0), (b, VB, .3)):
        at = off
        while at <= t:
            u, sp = t - at, .5
            y = y1 if src is a and at + sp < moved else y2
            lost = y == y1 and at + 2 * sp > cut
            path = [src, (s4[0], y), (s5[0], y), srv]
            k = int(u / sp)
            if k < 3 and not (lost and t >= max(cut, at + sp)):
                p = on(path[k], path[k + 1], u / sp - k)
                c.dot(*p, col)
            at += .6
    if t >= cut:
        c.cross(186, y1)
    c.pc(*a, "PC-A")
    c.pc(*b, "PC-B")
    for p, n in ((s4, "sw4"), (s5, "sw5")):
        c.box(p[0] - 22, p[1] - 24, 44, 48, "#dcfce7", "#8fb79a")
        c.text(*p, n, 11, bold=True)
    c.box(srv[0] - 13, srv[1] - 16, 26, 32, "#ede4f3", "#9673a6")
    c.line((srv[0] - 8, srv[1] - 6), (srv[0] + 8, srv[1] - 6), "#9673a6", 1)
    c.line((srv[0] - 8, srv[1] + 3), (srv[0] + 8, srv[1] + 3), "#9673a6", 1)
    c.text(srv[0], srv[1] + 28, "서버", 10.5, bold=True)
    c.say(t, [(0, "통신마다 쓰는 케이블이 정해집니다"), (cut, "케이블 1 이 끊겼습니다"),
              (moved, "몇 초 안에 케이블 2 로 옮겨 갑니다"), (moved + 2.4, "속도는 줄지만 통신은 이어집니다")])
    return c


def ip_gateway(t):
    c = Pic(220)
    a, r, b = (40, 50), (180, 50), (320, 50)
    c.line(a, r)
    c.line(r, b)
    c.pc(*a, "pc1")
    c.pc(*b, "pc2")
    x = 62 + 118 * ease(min(1, max(0, (t - 1.6) / 1.8))) + 118 * ease(min(1, max(0, (t - 6.4) / 1.8)))
    new = t >= 5.0
    c.line((x, 72), (x, 98), "#cccccc", 1)
    c.dot(x, 50, VA, 5)
    c.router(*r, "r1")
    c.box(x - 54, 98, 108, 54, "#ffffff", "#999999", 4)
    c.box(x - 53, 99, 106, 26, "#fef3c7" if 4.2 <= t < 6.2 else "#ffffff", r=3)
    c.line((x - 54, 125), (x + 54, 125), "#cccccc", 1)
    for y, k, v, col in ((112, "MAC", "r1 → pc2" if new else "pc1 → r1", BAD if new else INK),
                         (139, "IP", "pc1 → pc2", VA)):
        c.text(x - 46, y, k, 9.5, MUTED, anchor="lm")
        c.text(x + 46, y, v, 11, col, True, "rm")
    c.say(t, [(0, "목적지 IP 는 pc2, 목적지 MAC 은 r1"), (4.0, "r1 이 프레임을 새로 만듭니다"),
              (5.0, "MAC 은 바뀌고 IP 는 그대로입니다"), (8.2, "pc2 는 r1 이 보낸 프레임을 받습니다")])
    return c


ROW = {"pc1": (30, 62), "r1": (105, 62), "r2": (180, 62), "r4": (255, 62), "web": (330, 62)}


def _row(c):
    c.line(ROW["pc1"], ROW["web"])
    c.pc(*ROW["pc1"], "pc1")
    c.server(*ROW["web"], "web")
    for n in ("r1", "r2", "r4"):
        c.router(*ROW[n], n)


def routing_return(t):
    c = Pic(188)
    _row(c)
    way = [ROW[n] for n in ("pc1", "r1", "r2", "r4", "web")]
    up = lambda pts: [(x, y - 32) for x, y in pts]        # noqa: E731
    fixed = t >= 8.6
    c.chip(255, 104, "Site-A 경로 있음" if fixed else "Site-A 경로 없음", OK if fixed else BAD, fixed)
    for a in (.8, 9.8):
        p = along(t, a, .65, up(way))
        if p:
            c.chip(*p[0], "요청", VA)
    p = along(t, 4.0, .65, up(way[:2:-1]))
    if p:
        c.chip(*p[0], "응답", VB)
    if 4.65 <= t < 8.6:
        c.cross(255, 30)
        c.text(30, 24, "응답 없음", 10, BAD, True)
    p = along(t, 12.8, .65, up(way[::-1]))
    if p:
        c.chip(*p[0], "응답", VB)
    if t >= 15.4:
        c.text(30, 24, "통신됨", 10, OK, True)
    c.say(t, [(0, "요청은 web 까지 갑니다"), (3.6, "web 이 응답을 보냅니다"),
              (4.65, "r4 가 돌려보낼 곳을 몰라 버립니다"), (8.6, "r4 에 Site-A 경로를 넣었습니다"),
              (12.6, "이제 응답이 돌아옵니다")])
    return c


def ttl_traceroute(t):
    c = Pic(262)
    _row(c)
    names, sp, a, now = ["pc1", "r1", "r2", "r4", "web"], .5, .8, "TTL 을 1 로 보냅니다"
    c.box(100, 108, 160, 108, "#fafafa", "#cccccc")
    c.text(112, 121, "traceroute 화면", 9.5, MUTED, anchor="lm")
    for n in range(1, 5):
        pts = [(ROW[m][0], 30) for m in names[:n + 1]]
        back = a + n * sp + .35
        p = along(t, a, sp, pts)
        if p:
            c.chip(*p[0], f"TTL {n - p[1]}", VA)
        if a + n * sp <= t < back:
            c.chip(*pts[-1], "TTL 0" if n < 4 else "도착", BAD if n < 4 else OK, True)
        p = along(t, back, sp * .7, pts[::-1])
        if p:
            c.chip(*p[0], "Time Exceeded" if n < 4 else "응답", BAD if n < 4 else OK)
        end = back + n * sp * .7
        if t >= a:
            now = f"TTL {n} 로 보냅니다"
        if t >= a + n * sp:
            now = f"{names[n]} 에서 0 이 되어 알려 줍니다" if n < 4 else "web 에 도착해 끝납니다"
        if t >= end:
            c.text(112, 121 + 19 * n, f"{n}   {names[n]}", 11, INK, True, "lm")
        a = end + .7
    c.say(t, [(0, now)])
    return c


def ospf_converge(t):
    c = Pic(256)
    r1, r2, r3, r4 = (62, 104), (180, 46), (180, 162), (298, 104)
    cut, spf, new = 2.6, 6.2, 7.6
    dead = t >= cut
    for p, q in ((r1, r2), (r1, r3), (r3, r4)):
        c.line(p, q)
    c.line(r2, r4, "#dddddd" if dead else WIRE)
    at, sp = 0, .6
    while at <= t:
        u, k = t - at, int((t - at) / sp)
        path = [r1, r3, r4] if at >= new else [r1, r2, r4] if at + sp < cut else [r1, r2]
        if k < len(path) - 1 and not (len(path) == 3 and path[1] == r2 and k == 1 and dead):
            c.dot(*on(path[k], path[k + 1], u / sp - k), VA)
        elif len(path) == 2 and u < sp + .3:
            c.cross(r2[0] + 24, r2[1] - 8, 4)
        at += .5
    if dead:
        c.cross(*on(r2, r4, .5))
    for a, p, q in ((3.6, r2, r1), (3.6, r4, r3), (4.8, r1, r3), (4.8, r3, r1)):
        g = go(t, a, a + 1.1, p, q)
        if g:
            side = 0 if a < 4 else 1 if p is r1 else -1      # 마주 오는 둘은 선의 양옆으로 비킨다
            c.chip(g[0] + 6 * side, g[1] - 12 * side, "LSA", WARN, True)
    for p, n in ((r1, "r1"), (r2, "r2"), (r3, "r3"), (r4, "r4")):
        c.router(*p, n)
        if spf <= t < new:
            c.chip(p[0], p[1] - 25, "SPF", OK, True, 9)
    c.say(t, [(0, "평소에는 r2 를 거쳐 갑니다"), (cut, "r2 와 r4 사이가 끊겼습니다"),
              (3.6, "바뀐 내용을 LSA 로 모두에게 알립니다"), (spf, "라우터마다 경로를 다시 계산합니다"),
              (new, "r3 을 거쳐 다시 통신됩니다")])
    return c


def vrrp_failover(t):
    c = Pic(262)
    r1, r5, sw, pc = (92, 64), (268, 64), (180, 126), (180, 180)
    die, take, back = 3.2, 6.8, 10.6
    dead = die <= t < back
    lead = r5 if take <= t < back + .8 else r1
    for r in (r1, r5):
        c.line(r, (r[0], 22), "#dddddd" if r is r1 and dead else WIRE)
        c.line(r, sw, "#dddddd" if r is r1 and dead else WIRE)
    c.line(sw, pc)
    c.text(180, 16, "서버 쪽", 10, MUTED)
    at, sp = 0, .4
    while at <= t:                                       # PC 가 가상 IP 로 보내는 패킷
        u, k = t - at, int((t - at) / sp)
        s = at + sp
        gw = None if die - .4 <= s < take else r5 if take <= s < back + .8 else r1
        path = [pc, sw, gw, (gw[0], 22)] if gw else [pc, sw]
        if k < len(path) - 1:
            c.dot(*on(path[k], path[k + 1], u / sp - k), VA, 4)
        elif not gw and u < sp + .25:
            c.cross(sw[0], sw[1] - 20, 4)
        at += .5
    for a in (.2, 1.2, 2.2, 6.8, 7.8, 8.8, 9.8, 10.8, 11.8, 12.8):
        src, dst = (r5, r1) if take <= a < back else (r1, r5)
        p = along(t, a, .4, [src, sw, dst] if not dead else [src, sw])
        if p:
            c.chip(*p[0], "광고", WARN, True, 9)
    if dead:
        c.router(*r1, "r1", off=True)
        c.cross(r1[0] - 34, r1[1], 7)
    else:
        c.router(*r1, "r1")
    c.router(*r5, "r5")
    if not die <= t < take:
        c.chip(lead[0] + (-46 if lead is r1 else 46), 64, "MASTER", OK, True, 9)
    if die <= t < take:
        c.text(268, 98, f"광고 없음 {t - die:.1f}초", 11, BAD, True)
    c.switch(*sw, "sw1")
    c.pc(*pc, "pc1")
    c.say(t, [(0, "r1 이 1초마다 살아 있다고 알립니다"), (die, "r1 이 멈춰 광고가 끊깁니다"),
              (4.8, "r5 가 약 3.6초를 기다립니다"), (take, "r5 가 MASTER 가 되어 이어받습니다"),
              (back, "r1 이 돌아오면 다시 MASTER 가 됩니다")])
    return c


def slaac(t):
    c = Pic(232)
    p, r = (44, 52), (316, 52)
    c.line(p, r)
    c.pc(*p, "pc1")
    c.router(*r, "r1")
    for a, x, y, s, col in ((.8, p, r, "RS", VA), (3.2, r, p, "RA · prefix", OK), (9.4, p, r, "이 주소 쓰는 분?", WARN)):
        g = go(t, a, a + 1.6, (x[0], 30), (y[0], 30))
        if g:
            c.chip(min(max(g[0], 60), 300), 30, s, col)
    c.text(180, 98, "pc1 이 만드는 주소", 10, MUTED)
    for a, x, w, s, u, col in ((4.8, 30, 148, "prefix", "r1 이 알려 준 앞부분", OK),
                               (6.8, 182, 148, "interface ID", "pc1 이 만든 뒷부분", VA)):
        c.box(x, 112, w, 28, "#ffffff", "#dddddd")
        if t >= a:
            c.box(x, 112, w, 28, "#ffffff", col, lw=1.6)
            c.text(x + w / 2, 126, s, 12, col, True)
            c.text(x + w / 2, 152, u, 10, MUTED)
    if t >= 12.4:
        c.chip(180, 174, "겹치지 않음 → 사용", OK, True)
    c.say(t, [(0, "라우터가 있는지 묻습니다"), (3.0, "라우터가 prefix 를 알려 줍니다"),
              (4.8, "받은 prefix 를 앞에 놓습니다"), (6.8, "뒷부분은 스스로 만들어 붙입니다"),
              (9.2, "같은 주소가 있는지 확인합니다 (DAD)"), (12.4, "대답이 없으면 그 주소를 씁니다")])
    return c


def tcp_session(t):
    c = Pic(316)
    L, R, y0, dy = 92, 268, 66, 25
    c.pc(L, 24, "", True)
    c.server(R, 22, "")
    c.text(L - 24, 24, "pc1", 11, bold=True, anchor="rm")
    c.text(R + 20, 24, "web", 11, bold=True, anchor="lm")
    for x in (L, R):
        c.line((x, 42), (x, y0 + dy * 8 - 6), "#cccccc", 1)
    msgs = [(.8, 1, "SYN", VA), (2.3, 0, "SYN-ACK", VA), (3.8, 1, "ACK", VA), (5.6, 1, "요청", INK), (6.7, 0, "응답", INK),
            (8.6, 1, "FIN", BAD), (9.8, 0, "ACK", BAD), (11.0, 0, "FIN", BAD), (12.2, 1, "ACK", BAD)]
    for i, (a, right, s, col) in enumerate(msgs):
        if t < a:
            continue
        y = y0 + (dy - 2.5) * i
        p, q = ((L, y), (R, y)) if right else ((R, y), (L, y))
        e = on(p, q, min(1, (t - a) / .9))
        c.line(p, e, col, 1.6)
        d = -1 if right else 1
        c.d.polygon([(e[0] * UP, e[1] * UP), ((e[0] + 7 * d) * UP, (e[1] - 4) * UP), ((e[0] + 7 * d) * UP, (e[1] + 4) * UP)], fill=col)
        c.text(180, y - 8, s, 10.5, col, True)
    left = [(0, "", MUTED), (.8, "SYN-SENT", BAD), (3.2, "ESTABLISHED", OK), (8.6, "FIN-WAIT", BAD), (12.0, "TIME-WAIT", MUTED)]
    right = [(0, "LISTEN", MUTED), (1.7, "SYN-RCVD", BAD), (4.7, "ESTABLISHED", OK), (9.5, "CLOSE-WAIT", BAD), (11.0, "LAST-ACK", BAD), (13.1, "CLOSED", MUTED)]
    for x, st in ((44, left), (316, right)):
        _, s, col = [v for v in st if v[0] <= t][-1]
        if s:
            y = 60 + min(200, 200 * t / 13.1)
            c.text(x, y, s, 10.5, col, True)
    c.say(t, [(0, "먼저 연결을 맺습니다"), (.8, "세 번 주고받아 서로 확인합니다"), (4.8, "양쪽이 ESTABLISHED, 데이터를 보냅니다"),
              (8.4, "끝낼 때는 양쪽이 각자 알립니다"), (13.2, "먼저 끊은 쪽은 잠시 TIME-WAIT 로 남습니다")])
    return c


def dns_lookup(t):
    c = Pic(268)
    pc, dns, root, com, auth = (34, 110), (142, 110), (316, 34), (316, 104), (316, 174)
    c.line(pc, dns)
    for s in (root, com, auth):
        c.line(dns, s)
    q, ans = VA, OK
    legs = [(.8, pc, dns, "주소는?", q), (2.4, dns, root, "주소는?", q), (3.8, root, dns, ".com 서버에", WARN),
            (5.4, dns, com, "주소는?", q), (6.8, com, dns, "example.com 서버에", WARN),
            (8.4, dns, auth, "주소는?", q), (9.8, auth, dns, "IP 주소", ans), (11.4, dns, pc, "IP 주소", ans),
            (14.2, pc, dns, "주소는?", q), (15.7, dns, pc, "IP 주소", ans)]
    for p, n in ((root, "root"), (com, ".com"), (auth, "원본 서버")):
        c.server(*p, n)
    c.pc(*pc, "PC")
    c.server(*dns, "회사 DNS")
    if t >= 11.0:
        c.chip(142, 160, "캐시에 저장됨", OK, True, 9.5)
    for a, x, y, s, col in legs:
        g = go(t, a, a + 1.2, x, y)
        if g:
            c.chip(min(max(g[0], 32), 306), g[1] - 12, s, col)
    c.text(12, 16, "web.example.com 을 찾습니다", 11, MUTED, True, "lm")
    c.say(t, [(0, "PC 는 회사 DNS 에만 묻습니다"), (2.4, "root 는 .com 서버를 알려 줍니다"),
              (5.4, ".com 은 example.com 의 서버를 알려 줍니다"), (8.4, "원본 서버가 IP 주소를 답합니다"),
              (11.4, "받은 답은 TTL 동안 기억합니다"), (14.0, "다시 물으면 기억한 답을 바로 줍니다")])
    return c


def nat_pat(t):
    c = Pic(300)
    p1, p2, e, s = (36, 44), (36, 124), (160, 84), (322, 84)
    c.line(p1, e)
    c.line(p2, e)
    c.line(e, s)
    c.pc(*p1, "pc1")
    c.pc(*p2, "pc2")
    c.fw(*e, "edge")
    c.server(*s, "바깥 서버")
    c.text(20, 172, "NAT 테이블", 11, INK, True, "lm")
    c.box(18, 182, 324, 70, "#ffffff", "#cccccc")
    c.line((18, 202), (342, 202), "#cccccc", 1)
    c.text(100, 192, "안쪽", 10, MUTED)
    c.text(260, 192, "밖에서 보이는 것", 10, MUTED)
    for i, (at, src, port, new, col) in enumerate(((.8, p1, "pc1:41000", "공인:52001", VA), (4.4, p2, "pc2:41000", "공인:52002", VB))):
        if t >= at + 1.4:
            y = 214 + 24 * i
            hit = 9.4 + 4 * (1 - i) <= t < 10.8 + 4 * (1 - i)
            if t < at + 2.6 or hit:
                c.box(20, y - 11, 320, 22, "#fef3c7", r=2)
            c.text(100, y, port, 11.5, col, True)
            c.text(180, y, "↔", 11, MUTED)
            c.text(260, y, new, 11.5, col, True)
        g = go(t, at, at + 1.4, (src[0] + 34, src[1]), (e[0] - 48, e[1] + (src[1] - e[1]) * .3))
        if g:
            c.chip(g[0], g[1] - 6, port, col)
        g = go(t, at + 1.8, at + 3.2, (e[0] + 30, e[1]), (s[0] - 34, s[1]))
        if g:
            c.chip(g[0], g[1] - 14, new, col)
    for a, src, port, new, col in ((8.2, p2, "→ pc2:41000", "→ 공인:52002", VB), (12.2, p1, "→ pc1:41000", "→ 공인:52001", VA)):
        g = go(t, a, a + 1.3, (s[0] - 34, s[1]), (e[0] + 30, e[1]))
        if g:
            c.chip(g[0], g[1] - 14, new, col)
        g = go(t, a + 2.2, a + 3.5, (e[0] - 52, e[1] + (src[1] - e[1]) * .3), (src[0] + 40, src[1]))
        if g:
            c.chip(g[0], g[1] - 6, port, col)
    c.say(t, [(0, "pc1 이 41000번 포트로 접속합니다"), (2.2, "edge 가 공인 주소와 새 포트로 바꿉니다"),
              (4.4, "pc2 도 같은 41000번을 씁니다"), (6.2, "포트를 다르게 바꿔 구분합니다"),
              (8.2, "응답이 온 포트를 테이블에서 찾습니다"), (10.4, "52002 는 pc2 의 것입니다"),
              (12.2, "52001 은 pc1 의 것입니다")])
    return c


def stateful(t):
    c = Pic(238)
    a, f, o = (40, 60), (180, 60), (318, 60)
    c.line(a, f)
    c.line(f, o)
    c.pc(*a, "사내 PC")
    c.fw(*f, "방화벽")
    c.box(294, 46, 48, 28, "#f4f4f5", "#999999", 12)
    c.text(318, 60, "인터넷", 10.5, bold=True)
    c.text(180, 112, "기억한 연결", 10.5, MUTED, True)
    c.box(84, 122, 192, 28, "#ffffff", "#cccccc")
    if t >= 2.4:
        c.box(86, 124, 188, 24, "#fef3c7" if t < 3.6 or 6.0 <= t < 7.4 else "#ffffff", r=2)
        c.text(180, 136, "사내 PC ↔ 인터넷 서버", 11, VA, True)
    else:
        c.text(180, 136, "없음", 10.5, MUTED)
    for s, x, y, w, col in ((.8, a, f, "SYN", VA), (2.8, f, o, "SYN", VA), (4.8, o, f, "SYN-ACK", OK), (6.8, f, a, "SYN-ACK", OK),
                            (9.6, o, f, "SYN", BAD)):
        g = go(t, s, s + 1.3, (x[0], 30), (y[0], 30))
        if g:
            c.chip(*g, w, col)
    if 2.1 <= t < 2.8:
        c.chip(180, 30, "규칙: 허용", OK, True)
    if 6.1 <= t < 6.8:
        c.chip(180, 30, "기억한 연결", OK, True)
    if t >= 10.9:
        c.cross(206, 30)
        c.text(180, 170, "기억에 없음 · 허용 규칙 없음", 11, BAD, True)
    c.say(t, [(0, "안에서 연결을 시작합니다"), (2.1, "규칙에 맞아 통과시키고 기억합니다"),
              (4.8, "응답이 돌아옵니다"), (6.0, "기억한 연결이라 규칙 없이 통과합니다"),
              (9.4, "밖에서 먼저 시작한 연결은"), (10.9, "기억에도 규칙에도 없어 버립니다")])
    return c


#  이름: (장면, 길이, 멈춘 그림으로 쓸 때)
SCENES = {
    "mac-learning": (mac_learning, 14.5, 3.7),
    "vlan-tag": (vlan_tag, 16.5, 4.2),
    "stp-storm": (stp_storm, 15.0, 11.0),
    "stp-failover": (stp_failover, 13.6, 7.0),
    "etherchannel": (etherchannel, 12.0, 8.0),
    "ip-gateway": (ip_gateway, 11.0, 5.6),
    "routing-return": (routing_return, 17.5, 6.0),
    "ttl-traceroute": (ttl_traceroute, 14.8, 4.6),
    "ospf-converge": (ospf_converge, 11.0, 4.2),
    "vrrp-failover": (vrrp_failover, 14.5, 5.6),
    "slaac": (slaac, 15.5, 8.0),
    "tcp-session": (tcp_session, 16.5, 15.0),
    "dns-lookup": (dns_lookup, 19.0, 7.4),
    "nat-pat": (nat_pat, 17.5, 9.0),
    "stateful": (stateful, 14.0, 11.5),
}


def shot(name, t):
    im = SCENES[name][0](t).im
    return im.resize((OUTW, round(im.height * OUTW / im.width)), Image.LANCZOS)


def make(job):
    name, fonts = job
    FONT.update(fonts)
    _, length, still = SCENES[name]
    frames, keep = [], []
    for i in range(int(length * FPS)):
        im = shot(name, i / FPS)
        if frames and im.tobytes() == frames[-1].tobytes():
            keep[-1] += 1000 // FPS
        else:
            frames.append(im)
            keep.append(1000 // FPS)
    f = OUT / f"{name}.webp"
    frames[0].save(f, save_all=True, append_images=frames[1:], duration=keep, loop=0,
                   quality=80, method=4, minimize_size=False, allow_mixed=True)
    shot(name, still).save(OUT / f"{name}-still.webp", quality=88, method=6)
    return f"{f.name:22} {len(frames):4}장  {f.stat().st_size // 1024:5} KB"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--font", required=True)
    ap.add_argument("--bold", required=True)
    ap.add_argument("names", nargs="*", default=[])
    o = ap.parse_args()
    jobs = [(n, {"font": o.font, "bold": o.bold}) for n in (o.names or SCENES)]
    with ProcessPoolExecutor(4) as ex:
        for line in ex.map(make, jobs):
            print(line)
