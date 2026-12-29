#!/usr/bin/env python3
"""
교재 안의 작은 구성도들 — 배치만 계산한다. 그리지는 않는다.

토폴로지(tools/topolayout.py)와 같은 방식이다. 한 배치에서 두 가지가 나온다.
  console/diagram_svg.py     화면 · 교재 · 인쇄용 인라인 SVG
  tools/diagramdrawio.py     draw.io 에서 손볼 수 있는 .drawio

▸ 왜 만들었나
  교재의 구성도가 글자 그림(ASCII)으로 그려져 있었다. 한글은 화면에서 두 칸을
  먹는데 파이썬의 `%-20s` 는 **글자 수**로 채운다. 그래서 M0 의 상자는 위쪽 절반이
  53칸, 아래쪽 절반이 55칸으로 눈에 보이게 기울어 있었다. 랩 대역 길이가 바뀌면
  더 틀어진다 — 글자로 그리는 한 구조적으로 못 고친다.

▸ 왜 원시 요소를 하나로 뒀나
  모양은 여섯 가지지만 그리는 것은 상자 · 글자 · 선 셋뿐이다. 배치 함수마다
  SVG 를 짜면 여섯 벌이 되고, .drawio 까지 하면 열두 벌이 된다.
  배치는 여섯, 그리는 것은 둘 — 이 경계를 지킨다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import yaml
from topolayout import _tw            # 글자 폭 추정. 규칙을 두 벌 두지 않는다.
import devices                        # 장비 모양 · 색. 랩 지도와 같은 것을 본다.

PAD = 18                              # 캔버스 바깥 여백
FS = 13                               # 기본 글자 크기
FS_SM = 11.5                          # 곁들이는 글자
FS_NAME = 12.5                        # 장비 이름. 랩 지도(.n-name)와 같은 크기
FS_IF = 10                            # 포트 이름. 랩 지도(.if)와 같은 크기
LH = 18                               # 줄 간격


class Scene:
    """상자 · 글자 · 선 · 장비만 담는다. 좌표는 전부 절대값이다."""

    def __init__(self):
        self.boxes, self.texts, self.lines, self.glyphs = [], [], [], []
        self.w = self.h = 0
        # 화면 낭독기에 읽히는 이름. 없으면 모든 그림이 「구성도」 하나로 들린다.
        self.title = ""

    def box(self, x, y, w, h, tone="", rx=8, **kw):
        self.boxes.append({"x": x, "y": y, "w": w, "h": h, "tone": tone, "rx": rx, **kw})
        return self.boxes[-1]

    def text(self, x, y, s, cls="t", anchor="start", size=FS):
        if s is None or s == "":
            return None
        self.texts.append({"x": x, "y": y, "s": str(s), "cls": cls,
                           "anchor": anchor, "size": size})
        return self.texts[-1]

    def glyph(self, x, y, w, h, shape, role):
        """장비 그림 한 개. 모양과 색은 tools/devices.py 가 정한다."""
        self.glyphs.append({"x": x, "y": y, "w": w, "h": h,
                            "shape": shape, "role": role})
        return self.glyphs[-1]

    def line(self, pts, cls="l", arrow=""):
        self.lines.append({"pts": pts, "cls": cls, "arrow": arrow})
        return self.lines[-1]

    def fit(self, extra=PAD):
        """그려 넣은 것을 다 감싸는 캔버스 크기를 정한다."""
        xs, ys = [0], [0]
        for b in self.boxes + self.glyphs:
            xs += [b["x"], b["x"] + b["w"]]
            ys += [b["y"], b["y"] + b["h"]]
        for t in self.texts:
            tw = _tw(t["s"], t["size"])
            x0 = t["x"] - (tw if t["anchor"] == "end" else tw / 2 if t["anchor"] == "middle" else 0)
            xs += [x0, x0 + tw]
            ys += [t["y"] - t["size"], t["y"] + 4]
        for l in self.lines:
            for x, y in l["pts"]:
                xs.append(x)
                ys.append(y)
        #  가운데 맞춘 글자가 첫 칸보다 넓으면 캔버스 왼쪽 밖으로 나간다.
        #  글자를 줄이는 대신 그림 전체를 오른쪽으로 민다.
        dx = max(0, extra - min(xs))
        if dx:
            for b in self.boxes + self.glyphs:
                b["x"] += dx
            for t in self.texts:
                t["x"] += dx
            for l in self.lines:
                l["pts"] = [(x + dx, y) for x, y in l["pts"]]
            xs = [x + dx for x in xs]
        self.w = round(max(xs) + extra)
        self.h = round(max(ys) + extra)
        return self


# ------------------------------------------------------------------ 도우미
def _lines(v):
    """문자열 하나든 목록이든 목록으로."""
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _boxw(title, rows, pad=28, floor=0):
    return max([floor, _tw(title, FS) + pad] + [_tw(r, FS_SM) + pad for r in rows])


# ------------------------------------------------------------------ 모양들
def _zones(spec, S):
    """구역 상자를 위아래로 쌓는다. 관리망 / 서비스망처럼 '층' 을 보여 줄 때."""
    layers = spec["layers"]
    inner = max(_boxw(l.get("title", ""), _lines(l.get("lines")), 34, 200)
                for l in layers)
    side = spec.get("side")
    x0 = PAD + (_tw(side, FS) + 34 if side else 0)
    y = PAD
    for i, l in enumerate(layers):
        rows = _lines(l.get("lines"))
        node = l.get("tone") == "node"
        w = _tw(l.get("title", ""), FS) + 52 if node else inner
        h = 34 if node else 30 + LH * len(rows) + 8
        bx = x0 + (inner - w) / 2
        S.box(bx, y, w, h, tone=l.get("tone", ""), rx=10 if not node else 8)
        S.text(bx + w / 2 if node else bx + 16, y + 21,
               l.get("title", ""), cls="t b",
               anchor="middle" if node else "start")
        for j, r in enumerate(rows):
            S.text(bx + 16, y + 21 + 6 + LH * (j + 1), r, cls="t m", size=FS_SM)
        if l.get("note"):
            S.text(bx + w + 14, y + 21, "← " + l["note"],
                   cls="t note " + (l.get("tone") or ""), size=FS_SM)
        if side and i == 0:
            S.text(x0 - 16, y + 21, side, cls="t", anchor="end")
            S.line([(x0 - 12, y + 16), (bx, y + 16)], arrow="end")
        if i + 1 < len(layers):
            S.line([(x0 + inner / 2, y + h), (x0 + inner / 2, y + h + 26)])
        y += h + 26
    return S


def _fields(spec, S):
    """바이트 필드 띠. 프레임·패킷의 머리말을 칸으로 보여 줄 때."""
    cells = spec["cells"]
    units = sum(c.get("grow", 1) for c in cells)
    need = sum(max(_tw(c.get("label", ""), FS_SM), _tw(c.get("sub", ""), FS_SM)) + 22
               for c in cells)
    total = max(need, 120 * units / max(units, 1))
    x, y, h = PAD, PAD + 6, 52
    spots = []
    for c in cells:
        share = max(_tw(c.get("label", ""), FS_SM), _tw(c.get("sub", ""), FS_SM)) + 22
        w = share / need * total
        S.box(x, y, w, h, tone=c.get("tone", ""), rx=0)
        S.text(x + w / 2, y + (21 if c.get("sub") else 30), c.get("label", ""),
               cls="t b", anchor="middle", size=FS_SM)
        if c.get("sub"):
            S.text(x + w / 2, y + 38, c["sub"], cls="t m", anchor="middle", size=FS_SM)
        spots.append(x + w / 2)
        x += w
    for co in _lines(spec.get("callout")):
        cx = spots[co["at"]]
        S.line([(cx, y + h), (cx, y + h + 18), (cx + 14, y + h + 18)])
        S.text(cx + 20, y + h + 22, co["text"], cls="t m", size=FS_SM)
    return S


def _seq(spec, S):
    """주고받는 차례. 배우를 세로 기둥으로 세우고 화살을 가로로 긋는다.

    배우가 장비면 머리에 장비 그림을 얹는다 — 같은 pc1 이 앞 그림에서는 PC,
    여기서는 회색 네모면 다른 것으로 읽힌다. 장비가 아닌 이름(A · B)은 네모다.
    """
    actors = spec["actors"]
    steps = spec["steps"]
    shapes = spec.get("shapes") or {}
    roles = {a: devices.role_of(a, shapes.get(a)) for a in actors}
    BAND = 40                          # 머리 그림이 차지하는 높이
    head = (BAND + 18) if any(roles.values()) else 26
    labw = max([_tw(s.get("label", ""), FS_SM) for s in steps] + [90]) + 40
    colw = max(labw, 120)
    xs = {a: PAD + 40 + i * colw for i, a in enumerate(actors)}
    top = PAD + head
    y = top + 30
    for s in steps:
        a, b = xs[s["from"]], xs[s["to"]]
        if s.get("n"):
            S.text(PAD, y + 4, s["n"], cls="t m", size=FS_SM)
        S.line([(a, y), (b, y)], cls="l " + (s.get("tone") or ""), arrow="end")
        S.text((a + b) / 2, y - 7, s.get("label", ""), cls="t seg",
               anchor="middle", size=FS_SM)
        if s.get("note"):
            S.text(max(a, b) + 22, y + 4, s["note"],
                   cls="t m " + (s.get("tone") or ""), size=FS_SM)
        y += 34
    for a in actors:
        S.line([(xs[a], top + 8), (xs[a], y - 20)], cls="l dash")
        role = roles[a]
        if role:
            shape = devices.ROLE[role]["shape"]
            gw, gh = devices.GLYPH_SM[shape]
            S.glyph(xs[a] - gw / 2, PAD + (BAND - gh) / 2, gw, gh, shape, role)
            S.text(xs[a], PAD + BAND + 13, a, cls="t b", anchor="middle", size=FS_NAME)
        else:
            w = max(80, _tw(a, FS_NAME) + 24)
            S.box(xs[a] - w / 2, PAD, w, 26, tone="node", rx=6)
            S.text(xs[a], PAD + 18, a, cls="t b", anchor="middle", size=FS_NAME)
    return S


def _steps(spec, S):
    """왼쪽에서 오른쪽으로 이어지는 단계. 상태 전이 · 처리 순서."""
    items = [i if isinstance(i, dict) else {"title": i} for i in spec["items"]]
    x, y = PAD, PAD + 8
    spots = []
    for i, it in enumerate(items):
        w = _tw(it["title"], FS) + 30
        S.box(x, y, w, 34, tone=it.get("tone", ""), rx=6)
        S.text(x + w / 2, y + 22, it["title"], cls="t b", anchor="middle")
        spots.append((x, x + w))
        x += w
        if i + 1 < len(items):
            S.line([(x, y + 17), (x + 26, y + 17)], arrow="end")
            x += 26
    for u in _lines(spec.get("under")):
        a, b = spots[u["at"]]
        cx = (a + b) / 2
        S.line([(cx, y + 34), (cx, y + 52)])
        S.text(cx - 6, y + 68, u["text"], cls="t m", size=FS_SM)
    for sp in _lines(spec.get("span")):
        a = spots[sp["from"]][0]
        b = spots[sp["to"]][1]
        S.line([(a, y + 48), (a, y + 40), (b, y + 40), (b, y + 48)], cls="l dash")
        S.text((a + b) / 2, y + 66, sp["text"], cls="t m", anchor="middle", size=FS_SM)
    return S


def _branch(spec, S):
    """결정 나무. 물음 하나에서 갈래가 아래로 뻗는다 — 중첩할 수 있다."""
    x0, y = PAD, PAD + 8
    root = spec.get("root")
    if root:
        rows = _lines(spec.get("sub"))
        w = _boxw(root, rows, 34)
        # 글자가 아래 테두리에 닿지 않게 아래 여백을 남긴다.
        h = 32 if not rows else 30 + LH * len(rows) + 8
        S.box(x0, y, w, h, tone=spec.get("tone", ""), rx=8)
        S.text(x0 + 16, y + 21, root, cls="t b")
        for j, r in enumerate(rows):
            S.text(x0 + 16, y + 21 + 6 + LH * (j + 1), r, cls="t m", size=FS_SM)
        y += h

    def walk(items, left, top):
        """갈래를 세로로 늘어놓고 왼쪽 세로줄에 매단다. 끝나는 y 를 돌려준다."""
        spine, cy = left + 14, top
        last = top
        for it in items:
            rows = _lines(it.get("lines"))
            cy += 16
            S.line([(spine, last + 4), (spine, cy), (spine + 16, cy)], cls="l")
            lab = it.get("label", "")
            S.text(spine + 24, cy + 5, lab, cls="t b", size=FS_SM)
            ly = cy
            for r in rows:
                ly += LH
                S.text(spine + 24, ly + 5, r, cls="t m", size=FS_SM)
            if it.get("items"):
                ly = walk(it["items"], spine + 24, ly + 6)
            cy = last = ly
        return cy

    y = walk(spec["items"], x0, y)
    return S


def _mini(spec, S):
    """작은 토폴로지 스케치. 열마다 장비를 세우고 이웃 열끼리 잇는다.

    장비 그림은 랩 지도와 같은 프리셋(tools/devices.py)에서 온다 — 교재의 r1 과
    지도의 r1 이 다른 그림이면 교육생은 다른 장비로 읽는다. 이름이 이 랩의 작명
    규칙에 걸리지 않으면(예: "서버망 DHCP") 장비가 아니라 개념 상자로 본다.
    `shapes: {이름: 역할}` 로 직접 지정할 수도 있다.
    """
    cols = [c if isinstance(c, list) else [c] for c in spec["cols"]]
    links = _lines(spec.get("links"))
    marks = spec.get("marks") or {}
    shapes = spec.get("shapes") or {}
    CELL, GAP, ROW = 84, 40, 70
    #  적을 것이 없는 통로는 좁게 둔다 — 휴대폰에서도 한눈에 들어와야 한다.
    #  포트 이름과 대역이 한 통로에 같이 들어가면 부딪힌다. 글자를 줄이는
    #  대신 통로를 넓힌다 — 줄이면 10px 글자가 못 읽는 크기가 되기 때문.
    wend = max([_tw(e, FS_IF) for lk in links for e in _lines(lk.get("ends"))] or [0])
    wlab = max([_tw(lk.get("label") or "", FS_SM) for lk in links]
               + [_tw(lk.get("sub") or "", FS_SM) for lk in links] or [0])
    if wend or wlab:
        GAP = max(GAP, round(2 * wend + wlab + 24))
    BAND, NAME = 40, 18                # 그림이 차지하는 높이 / 그 밑 이름 줄
    #  주석은 **그 장비 바로 밑**에 붙는다. 그림 맨 아래에 모아 두면 한 열에
    #  장비가 둘일 때(r2·r3) 누구의 주석인지 알 수 없다 — 위 장비 것이 아래
    #  장비 밑에 붙어 보인다. 그래서 열 간격을 주석 줄 수만큼 벌린다.
    mrows = max([len(_lines(v)) for v in marks.values()] or [0])
    ROW = max(ROW, BAND + NAME + mrows * LH + 12)
    rows = max(len(c) for c in cols)
    top = PAD + 8
    pos = {}                           # 이름 -> (중심x, 중심y, 반너비)
    for i, col in enumerate(cols):
        cx = PAD + i * (CELL + GAP) + CELL / 2
        off = (rows - len(col)) * ROW / 2
        for j, n in enumerate(col):
            yy = top + off + j * ROW
            role = devices.role_of(n, shapes.get(n))
            if role:
                shape = devices.ROLE[role]["shape"]
                gw, gh = devices.GLYPH_SM[shape]
                S.glyph(cx - gw / 2, yy + (BAND - gh) / 2, gw, gh, shape, role)
                S.text(cx, yy + BAND + 13, n, cls="t b", anchor="middle", size=FS_NAME)
                half = gw / 2          # 선은 그림에 붙는다. 이름 길이와는 무관하다
            else:
                w = max(CELL, _tw(n, FS_NAME) + 24)
                S.box(cx - w / 2, yy, w, BAND, tone="node", rx=7)
                S.text(cx, yy + BAND / 2 + 4, n, cls="t b", anchor="middle", size=FS_NAME)
                half = w / 2
            pos[n] = (cx, yy + BAND / 2, half)
    mid = top + (rows - 1) * ROW / 2 + BAND / 2
    colof = {n: i for i, c in enumerate(cols) for n in c}

    def gap_mid(i):
        return PAD + i * (CELL + GAP) + CELL + GAP / 2

    def draw(a, b, lk, ay, by, xk):
        """장비 둘을 잇는다. ends 는 각 끝의 `포트 .끝자리` 표기."""
        ax, _, ah = pos[a]
        bx, _, bh = pos[b]
        # pair: 같은 두 장비를 잇는 선을 둘 그린다 (L2 루프처럼 경로가 둘일 때)
        for d in (-9, 9) if lk.get("pair") else (0,):
            S.line([(ax + ah, ay), (xk, ay + d), (xk, by + d), (bx - bh, by)],
                   cls="l " + (lk.get("tone") or ""),
                   arrow="end" if lk.get("arrow") else "")
        ends = _lines(lk.get("ends"))
        if ends:
            S.text(ax + ah + 6, ay - 6, ends[0], cls="t if", size=FS_IF)
            if len(ends) > 1:
                S.text(bx - bh - 6, by - 6, ends[1], cls="t if",
                       anchor="end", size=FS_IF)

    subs = []
    #  링크에 a·b 를 적으면 그 짝만 잇는다. 한 열에 장비가 둘이면(r2·r3) 열끼리
    #  모두 잇는 방식으로는 링크마다 다른 대역·포트를 적을 수 없기 때문이다.
    explicit = [lk for lk in links if lk.get("a") and lk.get("b")]
    if explicit:
        STG = 16                       # 한 장비에서 여러 링크가 나갈 때의 층 간격
        gaps = {}
        for lk in explicit:
            gaps.setdefault(min(colof[lk["a"]], colof[lk["b"]]), []).append(lk)
        for g, lks in gaps.items():
            gap_l = PAD + g * (CELL + GAP) + CELL
            #  한 장비에서 둘이 나가면 같은 높이로 겹친다. 상대의 높이 순으로
            #  층을 나눠 내보내면 선도 이름표도 갈라진다 (랩 지도와 같은 방식).
            slot, cnt = {}, {}
            for n in {x for lk in lks for x in (lk["a"], lk["b"])}:
                mine = sorted((lk for lk in lks if n in (lk["a"], lk["b"])),
                              key=lambda lk: pos[lk["b"] if lk["a"] == n else lk["a"]][1])
                cnt[n] = len(mine)
                for j, lk in enumerate(mine):
                    slot[(n, id(lk))] = j
            for m, lk in enumerate(lks):
                a, b = lk["a"], lk["b"]
                ey = lambda n: pos[n][1] + (slot[(n, id(lk))] - (cnt[n] - 1) / 2) * STG
                xk = gap_l + GAP * (m + 1) / (len(lks) + 1)
                ay, by = ey(a), ey(b)
                draw(a, b, lk, ay, by, xk)
                ly = (ay + by) / 2 + 4
                S.text(xk, ly, lk.get("label", ""), cls="t seg",
                       anchor="middle", size=FS_SM)
                if lk.get("sub"):
                    S.text(xk, ly + LH, lk["sub"], cls="t m",
                           anchor="middle", size=FS_SM)
    else:
        for i in range(len(cols) - 1):
            lk = links[i] if i < len(links) else {}
            cxm = gap_mid(i)
            for a in cols[i]:
                for b in cols[i + 1]:
                    draw(a, b, lk, pos[a][1], pos[b][1], cxm)
            S.text(cxm, mid - 12, lk.get("label", ""), cls="t seg",
                   anchor="middle", size=FS_SM)
            subs.append((cxm, lk.get("sub", "")))
    # 아래로 가는 글줄은 층을 나눠 쌓는다 — 같은 높이에 두면 반드시 부딪힌다.
    bottom = top + (rows - 1) * ROW + BAND + NAME
    # 주석은 그 장비의 이름 줄 바로 아래에 쌓는다.
    for n, rowsm in marks.items():
        if n not in pos:
            continue
        cx, cy, _ = pos[n]
        y0 = cy - BAND / 2 + BAND + NAME + 10
        for j, r in enumerate(_lines(rowsm)):
            S.text(cx, y0 + j * LH, r, cls="t m", anchor="middle", size=FS_SM)
    if mrows:
        bottom += mrows * LH + 4
    if any(s for _, s in subs):
        for cx, s in subs:
            S.text(cx, bottom + 18, s, cls="t m", anchor="middle", size=FS_SM)
        bottom += 18 + 6
    for j, note in enumerate(_lines(spec.get("notes"))):
        S.text(PAD, bottom + 24 + j * LH, "← " + note, cls="t m", size=FS_SM)
    return S


def _spans(spec, S):
    """고정폭 한 줄에 밑줄 주석을 단다. 주소·포트의 어느 부분이 무엇인지 짚을 때."""
    x, y = PAD, PAD + 16
    marks = []
    for part in spec["parts"]:
        s = part["text"]
        w = _tw(s, FS + 1)
        S.text(x, y, s, cls="t seg", size=FS + 1)
        if part.get("under"):
            marks.append((x, x + w, part["under"]))
        x += w
    # 이름표가 부딪히면 한 층 아래로 내린다. 칸이 "11" 처럼 좁으면 반드시 겹친다.
    rows_used = []
    for a, b, label in marks:
        w = _tw(label, FS_SM)
        x0, x1 = (a + b) / 2 - w / 2, (a + b) / 2 + w / 2
        r = 0
        while any(r == rr and x0 < xb + 6 and xa < x1 + 6 for rr, xa, xb in rows_used):
            r += 1
        rows_used.append((r, x0, x1))
        S.line([(a + 1, y + 8), (a + 1, y + 14 + r * 16),
                (b - 1, y + 14 + r * 16), (b - 1, y + 8)], cls="l")
        S.text((a + b) / 2, y + 30 + r * 16, label, cls="t m", anchor="middle", size=FS_SM)
    if spec.get("note"):
        S.text(x + 18, y, "← " + spec["note"], cls="t m", size=FS_SM)
    return S


def _checks(spec, S):
    """순서대로 밟는 점검. 각 칸마다 '아니면 여기서 끝' 이 옆으로 빠진다."""
    x, y = PAD, PAD + 8
    # 두 칸으로 나뉜다 — 앞은 번호·이름, 뒤는 무엇을 묻는가.
    # 뒷칸의 시작 자리를 앞칸 길이에서 구한다. 고정값으로 두면 이름이 길 때
    # 두 글자가 겹치고, 폭까지 그 고정값과 어긋나면 뒷글자가 상자 밖으로 나간다.
    lead = max([108] + [_tw(f'{i.get("n","")}  {i.get("title","")}', FS) + 24
                        for i in spec["items"]])
    W = lead + max(_tw(i.get("ask", ""), FS) for i in spec["items"]) + 56
    for k, it in enumerate(spec["items"]):
        S.box(x, y, W, 40, rx=8)
        S.text(x + 16, y + 25, f'{it.get("n","")}  {it.get("title","")}', cls="t b")
        S.text(x + 16 + lead, y + 25, it.get("ask", ""), cls="t")
        if it.get("tool"):
            S.text(x + W + 16, y + 25, it["tool"], cls="t seg", size=FS_SM)
        if it.get("fail"):
            S.line([(x + 26, y + 40), (x + 26, y + 58), (x + 44, y + 58)], cls="l warn")
            S.text(x + 52, y + 62, "아니면 → " + it["fail"], cls="t m warn", size=FS_SM)
            y += 40 + 30
        else:
            y += 40
        if k + 1 < len(spec["items"]):
            S.line([(x + W / 2, y), (x + W / 2, y + 22)], arrow="end")
            y += 22
    return S


# ------------------------------------------------------------------ 플로우차트
GAP_Y = 34                            # 행과 행 사이 — 화살표가 지나는 세로 길이
GAP_X = 32                            # 같은 행의 갈래끼리 가로 간격
DOT = 8                               # 합류점 지름


def _fbox(it):
    """칸 하나의 크기. 모양에 따라 다르다."""
    rows = _lines(it.get("lines"))
    if it.get("shape") == "dot":
        return DOT, DOT
    if it.get("shape") == "decision":
        # 마름모는 가운데 높이에서만 제 폭이 나온다. 글자를 그 선에 얹으므로
        # 폭은 글자 + 여유, 높이는 고정이다. 여러 줄은 마름모에 넣지 않는다.
        return _tw(it.get("title", ""), FS) + 64, 52
    return _boxw(it.get("title", ""), rows, 36, 120), (36 if not rows else 34 + LH * len(rows))


def _flow(spec, S):
    """플로우차트. 행을 위에서 아래로 쌓고, 행과 행 사이는 저절로 이어진다.

    한 행에 칸이 여럿이면 **갈라진 것**이고, 그 다음 행이 한 칸이면 **합류**다.
    작성자는 무엇이 무엇 다음인지만 적는다 — 선은 여기서 긋는다.

    모양이 종류를 말한다 (색이 아니다).
      start · end   양 끝이 둥근 칸    시작과 끝
      step          네모 칸           할 일
      decision      마름모            갈리는 자리 (갈래는 셋까지)
      dot           작은 점           갈래가 다시 만나는 자리
    """
    rows = [[c if isinstance(c, dict) else {"title": c} for c in _lines(r)]
            for r in spec["rows"]]
    sizes = [[_fbox(c) for c in r] for r in rows]
    roww = [sum(w for w, _ in z) + GAP_X * (len(z) - 1) for z in sizes]
    cx = PAD + max(roww) / 2

    placed, y = [], PAD
    for i, (row, size, rw) in enumerate(zip(rows, sizes, roww)):
        h = max(hh for _, hh in size)
        x = cx - rw / 2
        cells = []
        for c, (w, hh) in zip(row, size):
            cells.append({"it": c, "x": x, "y": y + (h - hh) / 2, "w": w, "h": hh})
            x += w + GAP_X
        placed.append(cells)
        # 갈래 이름은 **다음 행 위쪽**에 앉고, 합류점은 이 행 **아래쪽**에 앉는다.
        # 둘 다 행과 행 사이를 쓰므로 그만큼 자리를 더 준다.
        nxt = len(rows[i + 1]) if i + 1 < len(rows) else 1
        y += h + GAP_Y + (12 if nxt > 1 else 0) + (10 if len(cells) > 1 else 0)

    def mid(c):
        return c["x"] + c["w"] / 2

    # --- 선을 먼저 긋는다. 상자가 나중에 그려져 선 끝을 덮는다.
    for i in range(len(placed) - 1):
        up, dn = placed[i], placed[i + 1]
        if len(up) == 1 and len(dn) == 1:
            a, b = up[0], dn[0]
            S.line([(mid(a), a["y"] + a["h"]), (mid(b), b["y"])], arrow="end")
        elif len(up) == 1:
            a = up[0]
            ax, ay, aw, ah = a["x"], a["y"], a["w"], a["h"]
            acy = ay + ah / 2
            vertex = (a["it"].get("shape") == "decision" and len(dn) <= 3
                      and mid(dn[0]) < ax and mid(dn[-1]) > ax + aw)
            for k, b in enumerate(dn):
                bx = mid(b)
                if vertex and k == 0:            # 마름모 왼쪽 꼭짓점
                    pts = [(ax, acy), (bx, acy), (bx, b["y"])]
                elif vertex and k == len(dn) - 1:  # 오른쪽 꼭짓점
                    pts = [(ax + aw, acy), (bx, acy), (bx, b["y"])]
                elif vertex:                     # 아래 꼭짓점
                    pts = [(mid(a), ay + ah), (bx, b["y"])]
                else:
                    # 꼭짓점을 못 쓰면 아래 변에 자리를 나눠 붙이고,
                    # 가로로 꺾이는 높이를 갈래마다 달리해 선끼리 겹치지 않게 한다.
                    sx = ax + aw * (k + 1) / (len(dn) + 1)
                    bus = ay + ah + 14 + 9 * k
                    pts = [(sx, ay + ah), (sx, bus), (bx, bus), (bx, b["y"])]
                S.line(pts, arrow="end")
                if b["it"].get("label"):
                    S.text(bx + 9, b["y"] - 9, b["it"]["label"], cls="t b", size=FS_SM)
        else:
            # 합류 — 갈래를 한 줄에 모아 점 하나로 만든 뒤 한 번만 내려간다.
            b = dn[0]
            bus = max(c["y"] + c["h"] for c in up) + 18
            for c in up:
                S.line([(mid(c), c["y"] + c["h"]), (mid(c), bus)])
            S.line([(mid(up[0]), bus), (mid(up[-1]), bus)])
            S.box(mid(b) - DOT / 2, bus - DOT / 2, DOT, DOT, tone="dot",
                  rx=DOT / 2, shape="dot")
            S.line([(mid(b), bus), (mid(b), b["y"])], arrow="end")

    # --- 칸
    for cells in placed:
        for c in cells:
            it, x, y0, w, h = c["it"], c["x"], c["y"], c["w"], c["h"]
            shape = it.get("shape", "step")
            rx = {"start": h / 2, "end": h / 2, "decision": 0}.get(shape, 6)
            S.box(x, y0, w, h, tone=it.get("tone", ""), rx=rx,
                  shape="diamond" if shape == "decision" else "")
            rows_ = _lines(it.get("lines"))
            ty = y0 + (h / 2 + 5 if not rows_ else 22)
            S.text(x + w / 2, ty, it.get("title", ""), cls="t b", anchor="middle")
            for j, r in enumerate(rows_):
                S.text(x + w / 2, ty + LH * (j + 1), r, cls="t m",
                       anchor="middle", size=FS_SM)
    return S


# ------------------------------------------------------------------ 패킷의 여정
PATH_W = 300                          # 휴대폰 폭에 그대로 들어가는 너비


def _wrap(s, width, size=FS_SM):
    """낱말 사이에서 줄을 바꾼다. SVG 글자는 스스로 접히지 않는다."""
    out, cur = [], ""
    for w in str(s).split():
        t = (cur + " " + w).strip()
        if cur and _tw(t, size) > width:
            out.append(cur)
            cur = w
        else:
            cur = t
    return out + [cur] if cur else out


def _path(spec, S):
    """패킷이 어디까지 갔다가 무엇이 돌아오는지. 경우를 위아래로 나란히 놓고 견준다.

    nodes: [pc1, edge, web]
    cases:
      - title: 열린 포트
        hops:
          - { from: pc1, to: web, label: SYN }
          - { from: pc1, stop: edge, label: SYN }     edge 에서 버려진다 (✕)
        result: 연결됩니다      tone: ok | warn
    """
    nodes = spec["nodes"]
    shapes = spec.get("shapes") or {}
    n = len(nodes)
    at = {name: i for i, name in enumerate(nodes)}
    gap = PATH_W / max(n - 1, 1)
    for c in spec["cases"]:
        for h in _lines(c.get("hops")):
            span = abs(at[h["from"]] - at[h.get("to", h.get("stop"))]) or 1
            gap = max(gap, (_tw(h.get("label", ""), FS_SM) + 30) / span)
    width = gap * (n - 1)
    edge = 30                          # 양 끝 장비 이름이 앉을 자리
    x0 = PAD + edge
    xs = {name: x0 + i * gap for name, i in at.items()}
    BAND = 40
    for name in nodes:
        role = devices.role_of(name, shapes.get(name))
        if role:
            shape = devices.ROLE[role]["shape"]
            gw, gh = devices.GLYPH_SM[shape]
            S.glyph(xs[name] - gw / 2, PAD + (BAND - gh) / 2, gw, gh, shape, role)
            S.text(xs[name], PAD + BAND + 13, name, cls="t b", anchor="middle", size=FS_NAME)
        else:
            w = max(60, _tw(name, FS_NAME) + 20)
            S.box(xs[name] - w / 2, PAD + 14, w, 28, tone="node", rx=6)
            S.text(xs[name], PAD + 33, name, cls="t b", anchor="middle", size=FS_NAME)
    y = PAD + BAND + 26
    full = width + 2 * edge
    for c in spec["cases"]:
        tone = c.get("tone", "")
        heads = _wrap(c["title"], full - 24, FS) if c.get("title") else []
        tails = _wrap(c["result"], full - 24) if c.get("result") else []
        hops = _lines(c.get("hops"))
        h = 10 + 18 * len(heads) + 32 * len(hops) + (6 + LH * len(tails) if tails else 0) + 8
        S.box(PAD, y, full, h, tone=tone, rx=8)
        cy = y + 8
        for t in heads:
            cy += 16
            S.text(PAD + 12, cy, t, cls="t b")
            cy += 2
        for hp in hops:
            cy += 32
            a = xs[hp["from"]]
            b = xs[hp.get("to", hp.get("stop"))]
            d = 1 if b >= a else -1
            stop = "stop" in hp
            S.line([(a, cy - 6), (b - d * (9 if stop else 0), cy - 6)],
                   cls="l " + ("warn" if stop else hp.get("tone", "")), arrow="" if stop else "end")
            S.box(a - 3, cy - 9, 6, 6, tone="dot", rx=3, shape="dot")
            if stop:
                S.text(b, cy - 1, "✕", cls="t b warn", anchor="middle", size=15)
            S.text((a + b) / 2, cy - 13, hp.get("label", ""), cls="t seg", anchor="middle", size=FS_SM)
        cy += 6
        for t in tails:
            cy += LH
            S.text(PAD + 12, cy - 2, t, cls="t note " + tone, size=FS_SM)
        y += h + 10
    return S


def _nest(spec, S):
    """겹겹이 싸는 모습. 바깥 것부터 적는다 — 프레임 안에 IP, 그 안에 TCP."""
    layers = spec["layers"]
    n = len(layers)
    IN = 14
    need = [_boxw(l.get("title", ""), _lines(l.get("lines")), 28) + 2 * IN * i
            for i, l in enumerate(layers)]
    W = max([PATH_W] + need)
    head = [28 + LH * len(_lines(l.get("lines"))) for l in layers]
    for i, l in enumerate(layers):
        x, y = PAD + IN * i, PAD + sum(head[:i])
        h = sum(head[i:]) + IN * (n - 1 - i) + 4
        S.box(x, y, W - 2 * IN * i, h, tone=l.get("tone", "" if i % 2 == 0 else "soft"), rx=8)
        S.text(x + 14, y + 20, l.get("title", ""), cls="t b")
        for j, t in enumerate(_lines(l.get("lines"))):
            S.text(x + 14, y + 20 + LH * (j + 1), t, cls="t m", size=FS_SM)
    return S


def _stacks(spec, S):
    """층 모델을 나란히 쌓는다. span 은 옆 기둥의 몇 칸 높이를 차지하는가."""
    cols, GAP = spec["columns"], 6
    cells = [c for col in cols for c in col["cells"]]
    # 한 칸짜리 중 줄이 가장 많은 것에 칸 높이를 맞춘다.
    unit = 30 + LH * max(len(_lines(c.get("lines"))) for c in cells if c.get("span", 1) == 1)
    x = PAD
    for col in cols:
        w = max([_tw(col["title"], FS) + 8]
                + [_boxw(c["title"], _lines(c.get("lines")), 24) for c in col["cells"]])
        S.text(x + w / 2, PAD + 14, col["title"], cls="t b", anchor="middle")
        y = PAD + 28
        for c in col["cells"]:
            n, rows = c.get("span", 1), _lines(c.get("lines"))
            h = n * unit + (n - 1) * GAP
            S.box(x, y, w, h, tone=c.get("tone", ""))
            ty = y + (h - LH * (len(rows) + 1)) / 2 + 13
            S.text(x + w / 2, ty, c["title"], cls="t b", anchor="middle")
            for j, r in enumerate(rows):
                S.text(x + w / 2, ty + LH * (j + 1), r, cls="t m", anchor="middle", size=FS_SM)
            y += h + GAP
        x += w + 12
    return S


KINDS = {"path": _path, "stacks": _stacks, "nest": _nest, "zones": _zones, "fields": _fields, "seq": _seq, "steps": _steps,
         "branch": _branch, "mini": _mini, "spans": _spans, "checks": _checks,
         "flow": _flow}


def build(spec):
    """스펙(dict) -> Scene. 그리는 쪽은 이 값만 보면 된다."""
    if isinstance(spec, str):
        spec = yaml.safe_load(spec)
    kind = spec.get("kind")
    if kind not in KINDS:
        raise ValueError(f"모르는 구성도 종류: {kind!r} (가능: {', '.join(KINDS)})")
    sc = KINDS[kind](spec, Scene()).fit()
    # 이름을 따로 안 적었으면 그림이 스스로 말하는 것을 쓴다.
    sc.title = str(spec.get("title") or spec.get("root") or "").strip()
    return sc


if __name__ == "__main__":
    import json
    s = build(sys.stdin.read())
    print(json.dumps({"w": s.w, "h": s.h, "boxes": s.boxes,
                      "texts": s.texts, "lines": s.lines}, ensure_ascii=False, indent=1))
