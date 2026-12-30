"""단원 교재를 랩별로 렌더링하고 HTML 로 바꾼다. 다이어그램은 인라인 SVG 로 치환한다."""
import re
import struct
import sys
import yaml
from pathlib import Path
from jinja2 import Environment, FileSystemLoader, StrictUndefined, Template
import markdown as md

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import labdesign as L
import mdtoc  # noqa: E402  (tools/)
import topology_svg  # noqa: E402  (console 패키지 내부)
import diagramsvg  # noqa: E402  (tools/)

SRC = L.ROOT / "modules"
MERMAID_FENCE = re.compile(r"```mermaid\n(.*?)```", re.S)
DIAGRAM_FENCE = re.compile(r"```labdiagram\n(.*?)```", re.S)
STAGE_MARK = re.compile(r"^%%\s*lab-stage:\s*(m\d+)\s*$", re.M)


def modules():
    out = []
    for d in sorted(SRC.iterdir()):
        f = d / "meta.yml"
        if d.is_dir() and f.exists():
            m = yaml.safe_load(f.read_text(encoding="utf-8"))
            m["dir"] = d.name
            out.append(m)
    return out


def get(module_id):
    for m in modules():
        if m["id"] == module_id:
            return m
    return None


# ------------------------------------------------------------------ 부록
#  부록은 단원이 아니다 — 통과 게이팅도 퀴즈도 없고, 처음부터 전부 열려 있다.
#  과정 중에는 곁에 두고 보고, 수료 후에는 현장에서 꺼내 보는 문서다.
APX = L.ROOT / "docs/appendix"


def appendix():
    f = APX / "index.yml"
    if not f.exists():
        return []
    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("appendix", [])


def appendix_get(doc_id):
    return next((d for d in appendix() if d["id"] == doc_id), None)


def render_appendix(doc_id, lab_id):
    """부록 하나를 마크다운으로. 랩이 완성된 상태(m11) 기준으로 렌더한다."""
    d = appendix_get(doc_id)
    if not d:
        return None
    src = APX / f"{doc_id}.md.j2"
    if not src.exists():
        return None
    env = Environment(loader=FileSystemLoader(APX), undefined=StrictUndefined,
                      keep_trailing_newline=True)
    return env.get_template(src.name).render(**L.doc_context(lab_id, "m11"), meta=d)


def render_guide(lab_id):
    """[사용법] 화면. 첫 단원과 같은 랩(m1)으로 렌더한다."""
    env = Environment(loader=FileSystemLoader(L.ROOT / "docs/guide"), undefined=StrictUndefined,
                      keep_trailing_newline=True)
    return env.get_template("guide.md.j2").render(**L.doc_context(lab_id, "m1"))


def render_markdown(module, lab_id, kind="README"):
    d = SRC / module["dir"]
    src = d / f"{kind}.md.j2"
    if not src.exists():
        return None
    env = Environment(loader=FileSystemLoader(d), undefined=StrictUndefined,
                      keep_trailing_newline=True)
    ctx = {**L.doc_context(lab_id, module["stage"]), "meta": module}
    ctx["topology_full"] = L.mermaid(lab_id, "m11")
    out = env.get_template(src.name).render(**ctx)
    # 목차는 교재(README)에만 넣는다.
    return mdtoc.insert(out) if kind == "README" else out


def diagram_specs(module, lab_id):
    """그 단원 교재에 든 구성도 스펙을 나온 순서대로. 내려받기가 n 번째를 찾는다."""
    md = render_markdown(module, lab_id) or ""
    return DIAGRAM_FENCE.findall(md)


def captions(module, lab_id=1):
    """구성도의 장비 아래에 적을 글자. 단원이 시작하는 주소가 단계의 완성된 주소와 다를 때 meta.yml 에 적는다."""
    ctx = L.doc_context(lab_id, module["stage"])
    return {n: [Template(s).render(**ctx) for s in v]
            for n, v in (module.get("captions") or {}).items()}


def to_html(text, module=None):
    """마크다운 -> HTML. ```mermaid 블록은 서버에서 그린 SVG 로 바꾼다 (CDN 불필요).

    module 이 없으면(부록) 전체 토폴로지 기준으로 그린다.
    """
    stages = []
    default_stage = module["stage"] if module else "m11"

    def swap(m):
        body = m.group(1)
        # 그림이 스스로 밝힌 단계를 쓴다. 없으면 이 단원의 단계로 그린다.
        # 예전에는 노드 수로 짐작했는데, 전체 토폴로지의 노드가 기준치에 못 미쳐
        # 어떤 그림도 "전체" 로 판정되지 않았다 — M0 의 "최종 모습" 이 M1 로 그려졌다.
        mark = STAGE_MARK.search(body)
        stage = mark.group(1) if mark else default_stage
        stages.append(stage)
        return (f'<div class="topo-wrap" data-stage="{stage}">'
                f'{topology_svg.render(stage)}</div>')

    text = MERMAID_FENCE.sub(swap, text)

    # 교재 안의 작은 구성도. 글자 그림(ASCII)으로는 한글 폭 때문에 상자가
    # 기울어져서, 설계값에서 그리도록 바꿨다 — 스펙이 틀리면 그림 대신
    # 무엇이 틀렸는지를 그 자리에 적는다. 교재 한 장이 통째로 죽는 것보다 낫다.
    seq = [0]

    def draw(m):
        i = seq[0]
        seq[0] += 1
        mid = (module or {}).get("id", "")
        try:
            svg = diagramsvg.render(m.group(1))
        except Exception as e:                       # noqa: BLE001
            return (f'<p class="flash bad">구성도를 그리지 못했습니다 — {e}</p>')
        return (f'<div class="dia-wrap" data-dia="{mid}:{i}">{svg}</div>')

    text = DIAGRAM_FENCE.sub(draw, text)
    # toc 확장이 제목마다 id 를 붙인다. 기본 slugify 는 한글을 통째로 버려서
    # id 가 전부 빈 문자열이 되고, 목차의 모든 줄이 같은 곳을 가리킨다.
    # mdtoc 이 목차를 만들 때 쓴 규칙을 그대로 넘긴다.
    # <details> 안의 마크다운. md_in_html 은 markdown="1" 이 붙은 것만 처리한다.
    # 안 붙이면 접힌 칸 안의 표·인용구·굵게가 전부 날것 그대로 화면에 찍힌다 —
    # 교육생에게는 `**두 번 로그인한다.**` 같은 글자가 그대로 보인다.
    # 교재 원본에는 안 적는다. 그건 화면 사정이지 문서의 내용이 아니다.
    text = re.sub(r"<details(?![^>]*markdown=)", '<details markdown="1"', text)

    html = md.markdown(text, extensions=["tables", "fenced_code", "attr_list",
                                         "sane_lists", "toc", "md_in_html"],
                       extension_configs={"toc": {"slugify": lambda s, sep: mdtoc.slug(s),
                                                  "permalink": False}})
    return IMG.sub(_sized, html)


# 교재에 넣은 화면 그림. 크기를 미리 적어 두면 그림이 뜰 때 글이 밀리지 않고, 쪽을 나눌 때 높이도 잴 수 있다.
IMG = re.compile(r'<img alt="([^"]*)" src="/static/doc/([\w-]+\.(?:png|webp))" ?/?>')


def _sized(m):
    f = Path(__file__).resolve().parent / "static/doc" / m.group(2)
    if f.suffix == ".webp":
        return _moving(m.group(1), f)
    w, h = struct.unpack(">II", f.read_bytes()[16:24])
    # 세로로 긴 입력 화면은 줄여서 보여 준다. 다 보려고 여러 번 내리지 않게 한다.
    if h > w:
        w, h = w * 6 // 10, h * 6 // 10
    return (f'<img class="shot" alt="{m.group(1)}" width="{w}" height="{h}" loading="lazy" '
            f'src="/static/doc/{m.group(2)}?v={int(f.stat().st_mtime)}">')


def _moving(alt, f):
    """움직이는 그림(tools/anim.py). 멈추고 처음부터 다시 볼 수 있게 단추를 붙인다.

    움직임을 줄이도록 설정한 사람에게는 멈춘 그림이 먼저 나온다.
    """
    with f.open("rb") as fh:
        b = fh.read(30)                      # VP8X 머리말의 24~29 번째 바이트가 폭과 높이다
    w, h = (int.from_bytes(b[i:i + 3], "little") + 1 for i in (24, 27))
    v = int(f.stat().st_mtime)
    src, still = (f"/static/doc/{n}?v={v}" for n in (f.name, f"{f.stem}-still.webp"))
    return (f'<span class="anim" data-src="{src}" data-still="{still}"><picture>'
            f'<source media="(prefers-reduced-motion: reduce)" srcset="{still}">'
            f'<img class="shot" alt="{alt}" width="{w * 6 // 10}" height="{h * 6 // 10}" loading="lazy" src="{src}">'
            f'</picture><button type="button" class="animbtn">멈추기</button></span>')


# ------------------------------------------------------------------ 쪽 나누기
#  교재 한 편을 한 화면에 다 펴면 뒤 단원으로 갈수록 끝이 보이지 않는다.
#  제목(##·###·####) 앞에서만 자르고, 짧은 절은 같은 장 안에서 한 쪽으로 묶는다.
#  교재 원본에는 쪽을 적지 않는다. 절을 더하거나 줄여도 여기서 다시 나뉜다.
PAGE_WEIGHT = 1800          # 한 쪽의 높이(px). PC 화면 두 번 남짓 내리면 끝나는 길이다
HEADING = re.compile(r'^<h([234]) id="([^"]*)">(.*?)</h\1>', re.M)


def _weight(html):
    """PC 화면에서 차지할 높이(px) 어림."""
    text = re.sub(r"<svg.*?</svg>", "", html, flags=re.S)
    px = sum(40 + float(h) * min(1, 780 / float(w)) for w, h in
             re.findall(r'<svg viewBox="0 0 ([\d.]+) ([\d.]+)"', html))
    px += sum(30 + int(h) * min(1, 780 / int(w)) for w, h in
              re.findall(r'<img class="shot"[^>]* width="(\d+)" height="(\d+)"', html))
    for pre in re.findall(r"<pre>.*?</pre>", text, re.S):
        px += 80 + 22 * pre.count("\n")
    text = re.sub(r"<pre>.*?</pre>", "", text, flags=re.S)
    px += 45 * text.count("<tr>") + 60 * len(re.findall(r"<h[234]", text))
    text = re.sub(r"<table>.*?</table>", "", text, flags=re.S)
    for para in re.findall(r"<(?:p|li)>(.*?)(?=</p>|</li>|<p>|<li>)", text, re.S):
        px += 14 + 28 * (1 + len(re.sub(r"<[^>]+>", "", para)) // 55)
    return int(px)


def paginate(html):
    """교재 HTML -> [{id, title, html}]. id 는 그 쪽 첫 제목의 id 다."""
    cuts = [m for m in HEADING.finditer(html)
            # 접힌 칸 안의 제목에서 자르면 태그가 짝을 잃는다.
            if html.count("<details", 0, m.start()) == html.count("</details>", 0, m.start())]
    if not cuts:
        return [{"id": "", "title": "", "html": html}]
    parts, section = [], ""
    for m, nxt in zip(cuts, cuts[1:] + [None]):
        title = re.sub(r"<[^>]+>", "", m.group(3)).strip()
        if title == "이 문서의 차례":            # 쪽 이동 칸이 대신한다
            continue
        if m.group(1) == "4":                  # 절 중간에서 넘어온 쪽은 어느 절인지 밝힌다
            no = re.match(r"[\d.]+", section)
            title = f"{no.group(0)} 이어서 — {title}" if no else title
        else:
            section = title
        body = html[m.start():nxt.start() if nxt else len(html)]
        parts.append({"id": m.group(2), "title": title, "level": int(m.group(1)),
                      "html": body, "w": _weight(body)})
    for i, p in enumerate(parts):                # 절 전체의 높이. 소제목까지 더한다
        p["whole"] = p["w"]
        for q in parts[i + 1:]:
            if p["level"] != 3 or q["level"] < 4:
                break
            p["whole"] += q["w"]
    pages, front = [], True
    for p in parts:
        last = pages[-1] if pages else None
        chapter = p["level"] == 2
        numbered = re.match(r"\d", p["title"])
        if chapter and numbered:
            front = False
        if last is None:
            join = False
        elif p["title"].startswith("다음 —"):    # 맺음말만 있는 쪽을 만들지 않는다
            join = True
        elif chapter:                            # 번호 없는 머리 절(목표·복습)끼리는 묶는다
            join = front or last["w"] < 450
        elif p["level"] == 3:                    # 장 소개만 있는 쪽도 만들지 않는다
            join = last["intro"] or (last["level"] != 4
                                     and last["w"] + p["whole"] <= PAGE_WEIGHT)
        else:                                    # 절 안에서는 정말 길 때만 자르고, 짧은 꼬리는 붙인다
            join = last["w"] + p["w"] <= PAGE_WEIGHT * 1.4 or p["w"] < 500
        if join:
            last["html"] += p["html"]
            last["w"] += p["w"]
            last["intro"] = False
        else:
            pages.append({**p, "intro": chapter and p["w"] < PAGE_WEIGHT / 2})
    pages[0]["html"] = html[:cuts[0].start()] + pages[0]["html"]
    return [{k: p[k] for k in ("id", "title", "html")} for p in pages]
