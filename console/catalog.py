"""카테고리 · 코스. modules/catalog.yml 을 읽어 화면과 진도가 쓰는 모양으로 바꾼다."""
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import devices
import labdesign as L

SRC = ROOT / "modules/catalog.yml"


def tracks():
    return yaml.safe_load(SRC.read_text(encoding="utf-8"))["tracks"]


def courses():
    """[코스]. 어느 카테고리에 속하는지를 함께 담는다."""
    return [{**c, "track": {k: t[k] for k in ("id", "title")},
             "closed": bool(t.get("closed"))}
            for t in tracks() for c in t["courses"]]


def track(track_id):
    return next((t for t in tracks() if t["id"] == track_id), None)


def course(course_id):
    return next((c for c in courses() if c["id"] == course_id), None)


def course_of(module_id):
    return next((c for c in courses() if module_id in c["modules"]), None)


def name(module_id):
    """화면과 교재가 단원을 부르는 이름. 제목에서 「 — 」 앞부분이다."""
    return L.module_name(module_id)


def number(module_id):
    """코스 안에서 몇 번째인가."""
    c = course_of(module_id)
    return c["modules"].index(module_id) + 1 if c else ""


def missing(c, done):
    """이 코스를 열기 전에 마쳐야 하는데 아직인 것. [단원 id]

    done: 통과한 단원 id 의 집합. requires 의 코스는 그 코스의 모든 단원으로 푼다.
    """
    by = {x["id"]: x["modules"] for x in courses()}
    need = []
    for r in c.get("requires") or []:
        need += [m for m in by.get(r, [r]) if m not in done and m not in need]
    return need


def art(roles):
    """카드에 그릴 장비 그림. 교재와 같은 그림을 쓴다."""
    roles = [roles] if isinstance(roles, str) else list(roles)
    out, x, H = [], 2, 48
    size = {"host": (54, 44), "switch": (58, 34), "router": (44, 44),
            "server": (36, 46), "edge": (52, 44), "cloud": (62, 40)}
    for i, r in enumerate(roles):
        w, h = size[r]
        if i:
            out.append(f'<path class="l" d="M{x - 18},{H / 2} H{x}"/>')
        out.append(f'<g class="node" style="--f:{devices.FILL[r]}"><g transform='
                   f'"translate({x},{(H - h) / 2:.1f})">{devices.body(devices.ROLE[r]["shape"], w, h)}</g></g>')
        x += w + 18
    return (f'<svg class="dia art" viewBox="0 0 {x - 16} {H}" width="{x - 16}" height="{H}" '
            f'aria-hidden="true">{"".join(out)}</svg>')
