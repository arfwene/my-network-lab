#!/usr/bin/env python3
"""교재 문장 규칙(docs/STYLE.md)을 기계가 잰다.

  python3 tools/check-style.py          전체
  python3 tools/check-style.py m01      한 모듈

규칙을 다 잴 수는 없다. 사람이 읽어야 아는 것(논평인가 정보인가)은 못 센다.
대신 **밀도**를 센다 — 굵게가 문장보다 많거나, 일곱 줄에 한 줄이 인용구면
읽는 사람이 무엇이 중요한지 고를 수 없다. 그건 세면 나온다.
"""
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
G, Y, R, N = "\033[32m", "\033[33m", "\033[31m", "\033[0m"

BOLD_MAX = 0.35        # 문장당 굵게
QUOTE_MAX = 8.0        # 100줄당 인용구 줄
TABLE_MAX = 18.0       # 본문 줄 대비 표 줄 %. 날카로운 규칙은 '작은표 0' 쪽이다 —
                       # 이 비율은 '표가 많아 보인다' 는 신호일 뿐, 넘었다고 다 틀린 것은 아니다.
                       # M0 는 찾아보는 표(도구 10행·오류 대응 6행)만으로 16% 가 된다.
PREFIX = ("실무", "주의", "**소요 시간**")   # 인용구에 허용된 머리말
QUIZ_MAX = 12          # 모듈당 퀴즈 문항. 통과 기준이 100점이라 한 문항이 곧 재시험이다 —
                       # 스물이 되면 아는 사람도 다섯 번씩 다시 풀게 된다.
                       # 이것만은 재기만 하지 않고 **막는다** (아래 main 의 exit code).


def strip_blocks(t):
    """코드·다이어그램·표는 문장 규칙 대상이 아니다."""
    t = re.sub(r"```.*?```", "", t, flags=re.S)
    t = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("|"))
    return t


def tables(t):
    """(표 개수, 표가 차지한 줄, 2열 3행 이하 표). 코드 블록은 뺀다."""
    lines = re.sub(r"```.*?```", "", t, flags=re.S).splitlines()
    blocks, cur = [], []
    for l in lines:
        if l.lstrip().startswith("|"):
            cur.append(l)
        elif cur:
            blocks.append(cur); cur = []
    if cur:
        blocks.append(cur)
    tiny = []
    for b in blocks:
        cols = b[0].strip().strip("|").count("|") + 1
        rows = len(b) - 2                       # 머리글 + 구분선 제외
        # 2열 2행 이하는 거의 항상 표가 아니다 — 문장을 두 도막 낸 것이다.
        # 3행부터는 훑어서 한 칸을 찾는 목적이 생기므로 표로 인정한다.
        if cols <= 2 and rows <= 2:
            tiny.append(b[0].strip()[:56])
    return len(blocks), sum(len(b) for b in blocks), tiny, len(lines)


# 모양만 보고 정답을 고를 수 있으면 그 문항은 개념을 묻지 않는다.
#   대시 뒤 근거절이 일부에만 · 굵게가 정답에만 · 정답만 유난히 긺 ·
#   '항상/전부' 같은 단정이 오답에만 — 넷 다 교육생이 실제로 쓰는 요령이다.
SHAPE_OK = {
    # 틀린 단정 자체가 시험하려는 오해인 것들. '항상' 을 빼면 문제가 사라진다.
    ("m04", "q3"), ("m04", "q4"), ("m07", "q10"),
    # 다섯 중 넷이 정답이라 '가장 긴 것' 요령이 통하지 않는다.
    ("m08", "q4"),
}
ABSOLUTE = ("항상", "절대", "전부", "무조건", "반드시", "오직", "만이")
LEN_GAP = 8            # 정답이 2등보다 이만큼 길면 눈에 띈다


def shape_leaks(mod_dir):
    """선택지의 모양이 정답을 가리키는 문항. [(문항id, 무엇이)] 를 돌려준다."""
    f = mod_dir / "assessment.yml"
    if not f.exists():
        return []
    d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    out = []
    for q in ((d.get("quiz") or {}).get("questions") or []):
        if q.get("type") not in ("single", "multi"):
            continue
        if (mod_dir.name[:3], q["id"]) in SHAPE_OK:
            continue
        ch, ans = q["choices"], set(q["answer"])
        length = [len(c) for c in ch]
        why = []
        if max(length) >= LEN_GAP + sorted(length)[-2] and length.index(max(length)) in ans:
            why.append("정답만 긺")
        dash = [i for i, c in enumerate(ch) if "—" in c]
        if dash and len(dash) < len(ch):
            why.append("대시가 일부에만")
        bold = [i for i, c in enumerate(ch) if "**" in c]
        if bold and set(bold) <= ans:
            why.append("굵게가 정답에만")
        hard = [i for i in range(len(ch)) if i not in ans
                and any(a in ch[i] for a in ABSOLUTE)]
        if hard and not [i for i in ans if any(a in ch[i] for a in ABSOLUTE)]:
            why.append("단정이 오답에만")
        if why:
            out.append((q["id"], " · ".join(why)))
    return out


CODE_FENCE = re.compile(r"```[a-z]*\n.*?```", re.S)
MD_IN_CODE = re.compile(r"\*\*[^*\n]+\*\*|\[[^\]\n]+\]\([^)\n]+\)|(?<!`)`[^`\n]+`(?!`)")


def md_in_code(mod_dir):
    """코드 블록 안에 쓴 마크다운. [(파일, 줄)] 을 돌려준다.

    코드 블록은 글자를 **그대로** 보여 주는 자리다. 거기 `**같은 지도**` 라고
    쓰면 화면에 별 네 개가 그대로 찍힌다. 실제로 M4 2.3 이 그랬다.
    구성도(labdiagram · mermaid)는 자체 문법이 있으므로 제외한다.
    """
    out = []
    for f in sorted(mod_dir.glob("*.md.j2")):
        t = f.read_text(encoding="utf-8")
        for m in CODE_FENCE.finditer(t):
            b = m.group(0)
            if b.startswith("```labdiagram") or b.startswith("```mermaid"):
                continue
            for line in b.splitlines()[1:-1]:
                if MD_IN_CODE.search(line):
                    out.append((f.name, line.strip()[:60]))
    return out


# root 가 있어야 도는 명령. 교재의 ```bash 블록에 sudo 없이 적히면 교육생은
# "Operation not permitted" 를 만난다 — 실제로 M2 6.4 의 정리 명령이 그랬다.
# vtysh 의 조회(`-c 'show ...'`)만은 예외다 — 랩 계정이 frrvty 그룹에 있다.
NEEDS_ROOT = re.compile(
    r"^(nft |tcpdump -i |conntrack |ip link set |ip link add |ip link del "
    r"|ip addr add |ip addr del |ip route add |ip route del |ip route flush "
    r"|bridge vlan add |bridge vlan del |sysctl -w |systemctl (start|stop|restart) "
    r"|vtysh(?! -c ['\"]show)|iptables )")


def sudo_missing(mod_dir):
    """```bash 블록에서 sudo 가 빠진 root 명령. [(파일, 줄)] 을 돌려준다."""
    out = []
    for f in sorted(mod_dir.glob("*.md.j2")):
        for m in CODE_FENCE.finditer(f.read_text(encoding="utf-8")):
            b = m.group(0)
            if not b.startswith("```bash"):
                continue
            for line in b.splitlines()[1:-1]:
                if NEEDS_ROOT.match(line):
                    out.append((f.name, line.strip()[:60]))
    return out


# 라우터는 두 곳에서 명령을 친다 — 리눅스 셸과 `vtysh`. 같은 화면처럼 보이는데
# 서로 통하지 않아서, 교재가 어느 쪽인지 말해 주지 않으면 교육생이 vtysh 명령을
# 셸에 치고 "command not found" 를 만난다. 그래서 라우터에서 도는 블록은
# 머리말에 `# r1 - vtysh` 또는 `# r1 - linux` 를 달기로 했다.
#   라우터가 아닌 노드(pc1 · web · sw1 …)에는 vtysh 가 없으므로 붙이지 않는다 —
#   구분할 것이 없는 자리에 표시를 달면 글자만 는다.
ROUTERS = ("r1", "r2", "r3", "r4", "r5", "edge")
ROUTER_PROMPT = re.compile(r"^(%s)(\([^)]*\))?[#>]\s*\S" % "|".join(ROUTERS))
ROUTER_HDR = re.compile(r"^#\s*(%s)\b" % "|".join(ROUTERS))
CTX_MARK = re.compile(r"^#\s*(%s) - (vtysh|linux)\b" % "|".join(ROUTERS))


def ctx_missing(mod_dir):
    """라우터 블록인데 vtysh · linux 표시가 없는 것. [(파일, 줄)] 을 돌려준다."""
    out = []
    for f in sorted(mod_dir.glob("*.md.j2")):
        for m in CODE_FENCE.finditer(f.read_text(encoding="utf-8")):
            b = m.group(0)
            lang = b.splitlines()[0][3:].strip()
            body = [l for l in b.splitlines()[1:-1] if l.strip()]
            if not body:
                continue
            head = body[0]
            if CTX_MARK.match(head):
                continue
            # vtysh 세션(프롬프트로 시작) 이거나, 라우터 이름을 단 bash 블록이거나
            if ROUTER_PROMPT.match(head) or (lang == "bash" and ROUTER_HDR.match(head)):
                out.append((f.name, head.strip()[:60]))
    return out


def quiz_count(mod_dir):
    """그 모듈의 퀴즈 문항 수. assessment.yml 이 없으면 0."""
    f = mod_dir / "assessment.yml"
    if not f.exists():
        return 0
    d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return len((d.get("quiz") or {}).get("questions") or [])


#  교재는 존댓말로 쓴다 (docs/STYLE.md 1). 예전 모듈은 평서형(`~한다`)이라
#  한 번에 다 못 바꾼다 — 막지 않고 **몇 문장 남았는지만** 센다. 0 이면 다 바뀐 것이다.
#  제목과 도입부(첫 `---` 위)는 이름표에 가까우므로 세지 않는다.
#
#  ▸ 왜 문단으로 이어 붙인 뒤에 자르나
#    전에는 줄 하나를 문장 하나로 보고 `다.` 뒤에서만 잘랐다. 그래서
#      · 온점 없이 끝나는 문장(`… 타이핑한다:` `… 감싼다 — 콜론이 겹친다.`)을
#        통째로 놓쳤다. 검사는 0 인데 화면에는 평서형이 그대로 있었다.
#      · 반대로 **줄바꿈에 속아** 멀쩡한 연결형을 셌다 — 한 문장이 두 줄에 걸치면
#        (`… 한 번 내려갔다` / `올라오는 것만으로 …`) 앞줄 끝이 종결처럼 보인다.
#    문단을 먼저 잇고, 그다음에 문장 끝날 자리에서 자르면 둘 다 사라진다.
PLAIN = re.compile(r"(?<!니)(?<!\s)다$")
#  「둘 다」 는 부사, 「~마다 · ~보다」 는 조사다. 종결이 아니다.
NOT_PLAIN = re.compile(r"(마다|보다|만하다)$")
#  산문만 남긴다 — 명령·인용·표시는 문장 규칙 대상이 아니다.
INLINE = re.compile(r"`[^`]*`")                      # 인라인 코드
QUOTED = re.compile(r'"[^"]*"|「[^」]*」')             # 남의 말 · 증상 그대로
LINKED = re.compile(r"\[([^\]]*)\]\([^)]*\)")        # [글자](주소) -> 글자
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
EMPH = re.compile(r"\*\*|\*|__")
#  문장이 끝나는 자리. em 대시와 콜론도 센다 — 이 교재는 거기서 문장을 자주 끊는다.
SPLIT = re.compile(r"[.!?…]\s|[.!?…]$|\s—\s|—$|:\s|:$|\|")


def _sentences(par):
    t = LINKED.sub(r"\1", par)
    t = INLINE.sub(" ", t)
    t = QUOTED.sub(" ", t)
    t = JINJA.sub(" ", t)
    t = EMPH.sub("", t)
    for seg in SPLIT.split(t):
        yield seg.strip(" \t)(»”'·;,:>")


def plain_sentences(raw):
    """평서형으로 끝나는 문장들. 세는 쪽과 보여 주는 쪽이 같은 것을 본다."""
    body = strip_blocks(raw).split("\n---\n", 1)[-1]
    out, par = [], []
    def flush():
        if par:
            for sent in _sentences(" ".join(par)):
                if len(sent) > 2 and PLAIN.search(sent) and not NOT_PLAIN.search(sent):
                    out.append(sent)
            par.clear()
    for line in body.splitlines():
        t = line.strip()
        # 빈 줄 · 제목 · 목차 줄에서 문단이 끊긴다. 목록은 항목마다 끊는다 —
        # 항목 하나가 문장 하나라서, 이어 붙이면 앞 항목의 끝을 놓친다.
        if not t or t.startswith("#") or t.lstrip("> ").startswith("- ["):
            flush()
            continue
        if re.match(r"[-*+]\s|\d+\.\s", t.lstrip("> ")):
            flush()
        par.append(t.lstrip("> "))
    flush()
    return out


def plain_form(raw):
    return len(plain_sentences(raw))


def measure(p):
    raw = p.read_text(encoding="utf-8")
    body = strip_blocks(raw)
    lines = body.splitlines()
    quotes = [l for l in lines if l.lstrip().startswith(">")]
    # 이어지는 인용구 줄은 하나로 센다 (문단 수를 세는 것이 목적)
    blocks, prev = [], False
    for l in lines:
        q = l.lstrip().startswith(">")
        if q and not prev:
            blocks.append(l.lstrip()[1:].strip())
        prev = q
    bad_prefix = [b for b in blocks if not any(b.startswith(x) for x in PREFIX)]
    bold = len(re.findall(r"\*\*[^*\n]+\*\*", body))
    sent = len(re.findall(r"(?:다|요)[.]|[.!?]\s*$", body, re.M)) or 1
    ntab, tab_lines, tiny, all_lines = tables(raw)
    return {
        "plain": len(plain_sentences(raw)),
        "plain_at": [(p.name, t) for t in plain_sentences(raw)],
        "lines": len(lines), "quote_lines": len(quotes), "quote_blocks": len(blocks),
        "bad_prefix": bad_prefix, "bold": bold, "sent": sent, "tiny": tiny,
        "bold_per_sent": bold / sent, "quote_per_100": len(quotes) / max(len(lines), 1) * 100,
        "table_pct": tab_lines / max(all_lines, 1) * 100, "tables": ntab,
    }


def fenced_in_quote(mod_dir):
    """인용구 안의 코드 블록. [(파일, 줄)] 을 돌려준다.

    python-markdown 의 fenced_code 는 **인용구 안에서는 울타리를 못 알아본다.**
    그러면 ``` 가 글자로 찍히고, `#` 로 시작한 줄이 제목이 되고, 명령 여러 줄이
    한 문단으로 붙어 버린다 — 교육생 화면에서 그대로 깨져 보인다.
    코드는 인용구 밖으로 뺄 것.
    """
    out = []
    for f in sorted(mod_dir.glob("*.md.j2")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(">") and line.lstrip().lstrip(">").strip().startswith("```"):
                out.append((f.name, i))
    return out


#  강조 기호와 뜻풀이 번역어 (docs/STYLE.md 16). 부록과 퀴즈까지 함께 본다.
BANNED = re.compile(
    r"[★☆⭐✨※]|매달리|매달림|매달려|매달린|매달렸|두드려|두드리|창구|서비스 행|엔드투엔드|이등분|감별"
    r"|절단 지점|플러딩|리턴 경로|비대칭 경로|단편화|수렴|인접이|인접을|인접은|인접 관계|포트를 듣|듣고 있")


def banned(only=None):
    """쓰지 않기로 한 말. [(파일, 줄번호, 말)] 을 돌려준다."""
    out = []
    for f in sorted([*(ROOT / "modules").glob("*/*.j2"), *(ROOT / "modules").glob("*/*.yml"),
                     *(ROOT / "docs/appendix").glob("*.j2")]):
        if only and not f.parent.name.startswith(only):
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for w in BANNED.findall(line):
                out.append((f"{f.parent.name}/{f.name}", i, w))
    return out


def main(only=None):
    files = sorted((ROOT / "modules").glob("*/README.md.j2"))
    if only:
        files = [f for f in files if f.parent.name.startswith(only)]
    bad = 0
    over, leaks, mds, sudos, ctxs, fqs = [], [], [], [], [], []
    print(f"{'모듈':<6}{'퀴즈':>6}{'모양누출':>9}{'코드속MD':>10}{'sudo빠짐':>10}"
          f"{'라우터표시':>11}{'인용속코드':>11}{'굵게/문장':>10}{'인용/100줄':>11}{'표%':>7}"
          f"{'작은표':>7}{'머리말없는인용':>15}{'평서형':>8}")
    print("-" * 125)
    for f in files:
        m = measure(f)
        nq = quiz_count(f.parent)
        sl = shape_leaks(f.parent)
        mc = md_in_code(f.parent)
        sd = sudo_missing(f.parent)
        marks = []
        if mc:
            marks.append("코드속MD")
            mds += [(f.parent.name[:3], fn, s) for fn, s in mc]
        if sd:
            marks.append("sudo빠짐")
            sudos += [(f.parent.name[:3], fn, s) for fn, s in sd]
        fq = fenced_in_quote(f.parent)
        if fq:
            marks.append("인용속코드")
            fqs += [(f.parent.name[:3], fn_, ln) for fn_, ln in fq]
        cx = ctx_missing(f.parent)
        if cx:
            marks.append("라우터표시")
            ctxs += [(f.parent.name[:3], fn, s) for fn, s in cx]
        if sl:
            marks.append("모양")
            leaks += [(f.parent.name[:3], qid, why) for qid, why in sl]
        if nq > QUIZ_MAX:
            marks.append("퀴즈")
            over.append((f.parent.name, nq))
        if m["bold_per_sent"] > BOLD_MAX: marks.append("굵게")
        if m["quote_per_100"] > QUOTE_MAX: marks.append("인용")
        # 표 비율은 **재기만 한다.** M11 처럼 13행짜리 명령표·9단계 점검표가 본문인
        # 문서는 30% 가 나와도 맞다. 실제로 걸러야 하는 것은 아래 '작은표' 쪽이다.
        if m["tiny"]: marks.append("작은표")
        if m["bad_prefix"]: marks.append("머리말")
        col = R if marks else G
        print(f"{col}{f.parent.name[:4]:<6}{nq:>6}{len(sl):>9}{len(mc):>10}{len(sd):>10}"
              f"{len(cx):>11}{len(fq):>11}{m['bold_per_sent']:>10.2f}"
              f"{m['quote_per_100']:>11.1f}{m['table_pct']:>7.1f}{len(m['tiny']):>7}"
              f"{len(m['bad_prefix']):>15}{m['plain']:>8}{N}")
        # 평서형은 막지 않지만(STYLE §12) **어느 문장인지**는 보여 준다.
        # 개수만 찍으면 어디를 고쳐야 하는지 찾느라 다시 훑게 된다.
        for fn, t in m["plain_at"][:6]:
            print(f"        {Y}평서형{N} {fn}: {t[:72]}")
        if len(m["plain_at"]) > 6:
            print(f"        {Y}평서형{N} … {len(m['plain_at']) - 6}문장 더")
        if marks:
            bad += 1
            for b in m["bad_prefix"][:2]:
                print(f"        {Y}머리말 없는 인용구{N}: {b[:60]}")
            for b in m["tiny"][:2]:
                print(f"        {Y}2열 3행 이하 표{N}: {b}")
    print("-" * 125)
    print(f"기준: 퀴즈 ≤ {QUIZ_MAX}문항 · 모양누출 0 · 코드속MD 0 · sudo빠짐 0 · "
          f"라우터표시 0 · 인용속코드 0 · 굵게/문장 ≤ {BOLD_MAX} · 인용/100줄 ≤ {QUOTE_MAX} · 작은표 0 · "
          f"머리말 없는 인용구 0")
    print("표% 와 평서형은 참고값이다 — 표는 찾아보는 문서면 높아도 맞고,")
    print("평서형은 교재에 존댓말이 아닌 문장이 몇 개인지를 센다 (0 이 목표).")
    if bad:
        print(f"{Y}{bad}개 모듈이 기준을 넘는다 (docs/STYLE.md){N}")
    else:
        print(f"{G}전부 기준 안{N}")
    # 문장 밀도는 사람이 읽고 판단할 몫이라 재기만 한다. 퀴즈 문항 수는
    # 세면 답이 나오는 값이므로 여기서 막는다.
    for mod, fn, s in mds:
        print(f"{R}✘{N} {mod}/{fn} 코드 블록 안에 마크다운이 있다 — {s}")
    for mod, fn, s in sudos:
        print(f"{R}✘{N} {mod}/{fn} root 명령에 sudo 가 없다 — {s}")
    for mod, fn, s in ctxs:
        print(f"{R}✘{N} {mod}/{fn} 라우터 블록에 vtysh · linux 표시가 없다 — {s}")
    for mod, qid, why in leaks:
        print(f"{R}✘{N} {mod} {qid}: {why} — 모양만 보고 정답을 고를 수 있다")
    for name, n in over:
        print(f"{R}✘{N} {name} 의 퀴즈가 {n}문항이다 — {QUIZ_MAX}문항까지만 둔다 "
              f"(modules/{name}/assessment.yml)")
    words = banned(only)
    for name, ln, w in words:
        print(f"{R}✘{N} {name}:{ln} 쓰지 않기로 한 표현 「{w}」 (docs/STYLE.md 16)")
    return 1 if (over or leaks or mds or sudos or ctxs or words) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
