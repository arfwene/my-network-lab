"""퀴즈 채점과 검사 결과 해석. 정답은 서버 밖으로 내보내지 않는다."""
import importlib.util
import ipaddress
import json
import re
import sys
import yaml
from pathlib import Path
from jinja2 import Template

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import labdesign as L      # noqa: E402
import db                  # noqa: E402
import catalog
import docs                # noqa: E402

SRC = L.ROOT / "modules"

# 검증 화면이 보여 줄 항목은 실행기가 읽는 것과 같은 코드로 읽는다.
_rc_spec = importlib.util.spec_from_file_location("run_checks", L.ROOT / "tools/run-checks.py")
_rc = importlib.util.module_from_spec(_rc_spec)
_rc_spec.loader.exec_module(_rc)


# 퀴즈 통과 기준. 단원이 assessment.yml 에 적어 두면 그 값이 이긴다.
#   100 = 다 맞혀야 넘어간다. 개념 확인 문항이라 "대충 알면 통과" 를 두지 않는다.
PASS_SCORE = 100

_spec_cache = {}        # 경로 -> (수정 시각, 내용)


def spec(module):
    """평가 정의. 파일이 바뀌었을 때만 다시 읽는다 — 화면 하나에 수십 번 불린다."""
    f = SRC / module["dir"] / "assessment.yml"
    try:
        stamp = f.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    hit = _spec_cache.get(f)
    if not hit or hit[0] != stamp:
        hit = (stamp, yaml.safe_load(f.read_text(encoding="utf-8")) or {})
        _spec_cache[f] = hit
    return hit[1]


def has_quiz(module):
    return bool((spec(module).get("quiz") or {}).get("questions"))


def has_checks(module):
    # 마무리 단원은 자기 항목 없이 **앞 단원의 검사를 가져오기만** 한다 (run-checks 의 include).
    # items 만 보면 그런 단원이 "검사 없음" 으로 취급되어 통과 게이팅이 통째로 빠진다.
    blk = spec(module).get("checks") or {}
    return bool(blk.get("items") or blk.get("include"))


def check_items(module, lab_id):
    """검증에서 볼 항목. 누르기 전에도 무엇을 보는지 알려 준다."""
    if not has_checks(module):
        return []
    return [{"id": c["id"], "title": c["title"], "host": c["host"], "run": c["run"],
             "hint": c.get("hint", ""), "see": str(c.get("see") or ""),
             "see_module": c.get("see_module", "")}
            for c in _rc.load_checks(module["id"], lab_id)[1]]


def quiz_for_client(module, lab_id):
    """정답(answer)과 해설(explain)을 뺀 문항만 내보낸다."""
    q = spec(module).get("quiz") or {}
    ctx = L.doc_context(lab_id, module["stage"])
    out = []
    for it in q.get("questions", []):
        out.append({
            "id": it["id"], "type": it["type"], "see": str(it.get("see") or ""),
            "text": Template(it["text"]).render(**ctx),
            "choices": [Template(c).render(**ctx) for c in it.get("choices", [])],
        })
    return {"pass_score": q.get("pass_score", PASS_SCORE), "questions": out}


def _norm(s):
    """단답형 비교용 정규화.

    공백을 **전부** 없앤다. 남겨 두면 `경로 요약` 은 맞고 `경로요약` 은 틀린다 —
    맞는 답을 띄어쓰기로 떨어뜨리는 셈이다. 양쪽 다 지우므로 `ip route` 같은
    답도 서로 같게 비교된다.

    끝에 붙은 마침표·느낌표도 뗀다. 문장 습관이지 답의 일부가 아니다.
    """
    s = str(s or "").lower()
    s = "".join(s.split())
    return s.rstrip(".!?。")


_MAC = re.compile(r"(?:[0-9a-f]{2}([:-])[0-9a-f]{2}(?:\1[0-9a-f]{2}){4}"
                  r"|[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4})\Z", re.I)


def _mac_key(s):
    """MAC 으로 읽히면 16진수 12자리. 아니면 None."""
    s = str(s or "").strip()
    return re.sub(r"[^0-9a-f]", "", s.lower()) if _MAC.match(s) else None


def _addr_key(s):
    """주소로 읽히면 (주소, 접두길이 or None). 아니면 None."""
    body, _, pref = str(s or "").strip().partition("/")
    try:
        a = ipaddress.ip_address(body)
    except ValueError:
        return None
    if not pref:
        return (a, None)
    if not pref.isdigit() or int(pref) > a.max_prefixlen:
        return None
    return (a, int(pref))


def _same(given, want, notation=False):
    """단답형 한 건 비교.

    주소는 **글자가 아니라 주소로** 견준다. `fe80::5054:ff:fe12:1` 과
    `fe80::5054:ff:fe12:0001` 은 같은 주소인데 글자로는 다르다 — 맞게 적고도
    틀리는 자리였다. MAC 도 `:` `-` `.` 어느 표기든 받는다.
    접두 길이는 **정답이 달고 있을 때만** 따진다 (`10.30.8.0/22` 를 물었으면
    `/22` 까지 맞아야 하고, 주소만 물었으면 붙여 적어도 넘어간다).

    notation 이 참인 문항은 표기 자체를 묻는다(가장 짧게 축약하라).
    거기서 주소로 견주면 문제가 사라지므로 글자 그대로 비교한다.
    """
    if _norm(given) == _norm(want):
        return True
    if notation:
        return False
    mw = _mac_key(want)
    if mw:
        return _mac_key(given) == mw
    aw = _addr_key(want)
    if aw:
        ag = _addr_key(given)
        return bool(ag) and ag[0] == aw[0] and (aw[1] is None or ag[1] == aw[1])
    return False


def _snip(s, n=90):
    """결과 목록에 쓸 한 줄 요약.

    지문에는 교재와 같은 표기(`**굵게**`, 백틱 코드)가 들어 있다. 그냥 잘라
    내면 여는 표시만 남은 채 끝나 화면에 별 두 개가 그대로 보인다 —
    화면이 마크다운 원문을 노출하는 그 증상이다. 잘린 표시는 닫아 준다.
    """
    s = (s or "").strip().splitlines()
    s = s[0] if s else ""
    cut = len(s) > n
    if cut:
        s = s[:n].rstrip()
    if s.count("`") % 2:
        s += "`"
    if s.count("**") % 2:
        s += "**"
    return s + "…" if cut else s


def _picked(it, given, ctx):
    """교육생이 고른 답을 사람이 읽을 수 있는 문장으로. 정답은 담지 않는다."""
    if it["type"] in ("single", "multi"):
        out = []
        for g in given:
            try:
                out.append(Template(str(it["choices"][int(g)])).render(**ctx).strip())
            except (ValueError, IndexError, KeyError):
                continue
        return out
    return [str(g).strip() for g in given if str(g).strip()]


def grade_quiz(module, lab_id, answers):
    """answers: {질문id: [값...]}  →  점수와 문항별 결과."""
    q = spec(module).get("quiz") or {}
    ctx = L.doc_context(lab_id, module["stage"])
    detail, correct = [], 0
    for it in q.get("questions", []):
        given = answers.get(it["id"], [])
        if it["type"] == "single":
            ok = len(given) == 1 and str(given[0]).isdigit() and int(given[0]) in it["answer"]
        elif it["type"] == "multi":
            try:
                ok = {int(g) for g in given} == set(it["answer"])
            except ValueError:
                ok = False
        else:  # short
            # 정답도 랩 값으로 렌더한다. 단답형 답이 주소인 문항 —
            # "web 의 IP 는?" — 은 랩마다 답이 다르므로 `{{ ip.web }}` 로 적어야 하는데,
            # 지문만 렌더하고 정답을 원문 그대로 비교하면 아무도 맞힐 수 없다.
            want = [Template(str(a)).render(**ctx) for a in it["answer"]]
            ok = bool(given) and any(_same(given[0], a, it.get("notation"))
                                     for a in want)
        correct += 1 if ok else 0
        # 해설(explain)은 **여기서 내보내지 않는다.**
        #  해설은 정답을 그대로 말한다 ("UP 인데 NO-CARRIER 면 …"). 틀린 문항에
        #  해설을 바로 붙여 주면 교육생은 교재로 돌아가지 않고 해설만 읽고 다시
        #  제출한다 — 통과는 하지만 배우지는 않는다. 통과 기준이 100점이라
        #  이 지름길은 특히 매력적이다.
        #  틀렸다는 사실과 **자기가 고른 답**만 돌려준다. 무엇이 맞는지는
        #  교재에서 찾아야 한다. 해설은 [해설] 탭에 그대로 있고 관리자만 본다.
        detail.append({
            "id": it["id"], "ok": ok,
            "text": _snip(Template(it["text"]).render(**ctx)),
            "given": given,
            "given_text": _picked(it, given, ctx),
        })
    total = len(q.get("questions", []))
    score = round(correct / total * 100) if total else 100
    return {"score": score, "correct": correct, "total": total,
            "pass_score": q.get("pass_score", PASS_SCORE),
            "passed": score >= q.get("pass_score", PASS_SCORE), "items": detail}


def checks_result_path(lab_id, module_id):
    return L.ROOT / f"var/state/checks-lab{lab_id}-{module_id}.json"


def read_checks_result(lab_id, module_id):
    p = checks_result_path(lab_id, module_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


# ------------------------------------------------------------------ 진도·잠금
def quiz_answers_md(module, lab_id):
    """[해설] 탭에 붙일 퀴즈 정답·해설 (마크다운).

    **손으로 적지 않는다.** 따로 옮겨 적으면 문항을 고칠 때마다
    두 곳을 고쳐야 하고, 한 곳만 고치면 강사가 틀린 답을 들고 서게 된다.
    assessment.yml 하나에서 그때그때 만든다.

    문항마다 접어 둔다. 열두 개를 펼쳐 놓으면 찾는 문항이 어디 있는지 보이지
    않는다 — 지문 한 줄만 늘어놓고 필요한 것만 열게 한다.
    """
    q = spec(module).get("quiz") or {}
    items = q.get("questions") or []
    if not items:
        return ""
    ctx = L.doc_context(lab_id, module["stage"])

    def r(s):
        return Template(str(s)).render(**ctx)

    def plain(s):
        """summary 안에서는 마크다운이 처리되지 않는다 — 표시를 걷어낸다."""
        return re.sub(r"\*\*|`", "", " ".join(str(s).split()))

    out = ["## 퀴즈 정답 · 해설", "",
           f"{len(items)}문항 · 통과 기준 {q.get('pass_score', PASS_SCORE)}점. "
           "교육생에게는 맞았는지 틀렸는지만 보이고, 정답과 해설은 나오지 않습니다.", ""]
    for i, it in enumerate(items, 1):
        kind = {"single": "택1", "multi": "복수", "short": "단답"}.get(it["type"], it["type"])
        head = plain(r(it["text"]))
        if len(head) > 62:
            head = head[:61].rstrip() + "…"
        out.append('<details markdown="1">')
        out.append(f"<summary>{i}. ({kind}) {head}</summary>")
        out.append("")
        out.append(" ".join(r(it["text"]).split()))
        out.append("")
        if it["type"] == "short":
            out.append("**정답** " + " · ".join(f"`{r(a)}`" for a in it["answer"]))
            out.append("")
            out.append("> 주소·MAC 은 표기가 달라도 같은 값이면 맞게 칩니다 "
                       "(`fe80::…:1` 과 `…:0001`). 표기 자체를 묻는 문항만 글자로 봅니다.")
            out.append("")
        else:
            for j, c in enumerate(it["choices"]):
                mark = "**✔**" if j in it["answer"] else "　　"
                out.append(f"- {mark} {r(c)}")
            out.append("")
        if it.get("explain"):
            out.append("**해설** — " + " ".join(r(it["explain"]).split()))
            out.append("")
        out.append("</details>")
        out.append("")
    return "\n".join(out)


def module_state(username, module, pr=None):
    """단원 하나의 진행 상태. 통과 조건은 퀴즈와 검증 둘뿐이다. pr 은 이미 읽어 둔 progress 행이다."""
    pr = (db.get_progress(username, module["id"]) if pr is None else pr) or {}
    need_quiz, need_checks = has_quiz(module), has_checks(module)
    quiz_ok = bool(pr.get("quiz_passed")) or not need_quiz
    checks_ok = bool(pr.get("checks_passed")) or not need_checks
    return {
        "quiz_passed": bool(pr.get("quiz_passed")),
        "checks_passed": bool(pr.get("checks_passed")),
        "need_quiz": need_quiz, "need_checks": need_checks,
        "complete": bool(pr.get("passed_at")) or (
            quiz_ok and checks_ok and (need_quiz or need_checks)),
        "best_score": pr.get("best_score", 0), "tries": pr.get("tries", 0),
        "passed_at": pr.get("passed_at"),
    }


def open_modules():
    """볼 수 있는 단원 id. 통과 여부와 상관없이 모두 열려 있다.

    닫아 둔 분야(catalog.yml 의 closed)만 관리자를 포함해 아무도 열 수 없다.
    """
    return {m for c in catalog.courses() if not c["closed"] for m in c["modules"]}


def overview(username):
    """한 사람의 진도를 코스별로 모은다. 관리자 화면과 이력이 쓴다.

    단원의 state: done 통과 · doing 열어 봤거나 하는 중 · none 아직
    """
    rows, seen = db.get_progress(username), db.get_reading(username)
    mods, courses = {m["id"]: m for m in docs.modules()}, []
    for c in catalog.courses():
        if c["closed"] or not c["modules"]:
            continue
        units = []
        for i in c["modules"]:
            st = module_state(username, mods[i], rows.get(i) or {})
            state = "done" if st["complete"] else "doing" if i in rows or i in seen else "none"
            units.append({"id": i, "name": catalog.name(i), "state": state})
        courses.append({"id": c["id"], "title": c["title"], "units": units, "total": len(units),
                        "done": sum(u["state"] == "done" for u in units)})
    units = [u for c in courses for u in c["units"]]
    # 마지막에 한 일 — 교재를 넘겼거나, 퀴즈나 검증을 냈거나
    acts = [(r["updated_at"][:19], i) for t in (rows, seen) for i, r in t.items()]
    at, last = max(acts, default=(None, None))
    return {"courses": courses, "total": len(units), "done": sum(u["state"] == "done" for u in units),
            "at": at, "last": catalog.name(last) if last else ""}


def sync_progress(username, lab_id, module, quiz=None, checks=None):
    """채점 결과를 이력과 진도에 반영한다."""
    st_before = module_state(username, module)
    if quiz is not None:
        db.record_attempt(username, lab_id, module["id"], "quiz", quiz["score"],
                          quiz["correct"], quiz["total"], quiz["passed"], quiz["items"])
        db.update_progress(username, module["id"], quiz_passed=quiz["passed"],
                           score=quiz["score"], bump_try=True)
    if checks is not None:
        db.record_attempt(username, lab_id, module["id"], "checks",
                          round(checks["ok"] / checks["total"] * 100) if checks["total"] else 100,
                          checks["ok"], checks["total"], checks["passed"], checks["items"])
        db.update_progress(username, module["id"], checks_passed=checks["passed"])
    st = module_state(username, module)
    if st["complete"] and not st_before["complete"]:
        db.update_progress(username, module["id"], module_complete=True)
    return module_state(username, module)
