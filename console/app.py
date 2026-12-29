"""
my-network-lab 웹 콘솔 (v1)

  · 모듈 개요·목표·실습 내용을 브라우저에서 읽고
  · 버튼으로 그 모듈을 랩에 적용·검증·초기화하고
  · 토폴로지를 그 단계 기준으로 확인한다.

설계 의도: CLI 를 **대체하지 않고 감싼다.** 학습 자체는 여전히 터미널에서 한다.

실행 위치는 Proxmox 호스트일 수도, 별도의 서버일 수도 있다. 어느 Proxmox 에 붙을지는
[관리자 → 연결 설정] 에서 정하고(기본값 localhost), 그 상태가 정상일 때만 작업이 나간다.
어느 쪽이든 사무실 LAN 에서만 접근 허용할 것.
"""
import asyncio
import html
import secrets
import time
import subprocess
import json
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import (HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse, Response, StreamingResponse)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from markupsafe import Markup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "tools"))

import labdesign as L          # noqa: E402
import preflight              # noqa: E402  (tools/ — make doctor 와 같은 검사)
import assess, auth, db, docs, jobs, passwords, pve, state, topology_svg  # noqa: E402
import catalog, fw, labs, term  # noqa: E402
import topodrawio, diagramdrawio  # noqa: E402  (tools/ — topology_svg 가 경로를 먼저 넣는다)
import setup_auto          # noqa: E402  (설치 절차 자동 진행기)

db.init()   # 스키마 생성 + (있다면) 예전 YAML 계정 이관
state.repair()   # 지운 랩이 단계를 들고 있는 등, 앞뒤가 안 맞는 상태를 바로잡는다
pve.sync()  # DB 에 저장된 Proxmox 접속 정보를 var/runtime.yml 로 다시 내보낸다

runner = jobs.Runner()


@asynccontextmanager
async def lifespan(_app):
    """배경 작업을 띄운다."""
    setup_auto.ready_mgmt = _mgmt_apply_ready
    tasks = [asyncio.create_task(setup_auto.worker(runner)),   # 설치 절차를 스스로 끝까지 진행한다
             asyncio.create_task(labs.watch(runner)),          # 시간이 다 된 랩을 지운다
             asyncio.create_task(term.sweep())]
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        term.close_where()


app = FastAPI(title="my-network-lab console", docs_url=None, redoc_url=None,
              lifespan=lifespan)
#  세션 유효기간.
#   Starlette 은 **세션 값이 바뀔 때만** 쿠키를 다시 굽는다. 로그인 뒤로 세션을
#   건드리지 않으면 쿠키가 영영 갱신되지 않아서, 기본값 14일이 '마지막 활동'
#   기준이 아니라 '로그인 시각' 기준의 고정 만료가 된다 — 유휴 시간 제한이
#   사실상 없었다. 아래 _touch_session 이 요청마다 시각을 새로 적어
#   그 14일을 진짜 유휴 시간으로 바꾼다.
#   세션 서명 키는 var/console.db 에 있어 재시작해도 그대로다(수업 중 콘솔을
#   다시 띄웠다고 전원이 로그아웃되면 안 된다). 그래서 재부팅으로는 안 풀리고,
#   풀리는 것은 오직 이 유휴 시간이다.
SESSION_IDLE = int((L.SITE.get("console", {}).get("login", {})
                    or {}).get("idle_minutes", 240)) * 60
SESSION_TOUCH = 60          # 매 요청마다 쿠키를 다시 굽지는 않는다

app.add_middleware(SessionMiddleware, secret_key=auth.session_secret(),
                   session_cookie="labconsole", same_site="lax",
                   max_age=SESSION_IDLE)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
tpl = Jinja2Templates(directory=str(HERE / "templates"))


def _labtext(value):
    """교재에서 온 여러 줄 텍스트를 안전하게 HTML 로.

    퀴즈 지문에는 `<NO-CARRIER,BROADCAST,MULTICAST,UP>` 같은 문자열이 그대로 나온다.
    이스케이프하지 않고 |safe 로 내보내면 브라우저가 이것을 **태그로 읽어 통째로 삼킨다** —
    플래그를 읽는 문제인데 정작 플래그가 화면에서 사라진다.
    그래서 ① 먼저 이스케이프하고 ② 백틱만 <code> 로 살리고 ③ 줄바꿈을 <br> 로 바꾼다.
    """
    text = html.escape(str(value or ""))
    # 코드 조각을 먼저 빼 둔다. 굵게 표시를 그 안에서도 찾으면
    # `a**b**c` 같은 문자열이 코드가 아니라 강조로 읽힌다.
    spans = []

    def _stash(m):
        spans.append(m.group(1))
        return f"\x00{len(spans) - 1}\x00"

    text = re.sub(r"`([^`\n]+)`", _stash, text)
    # 교재와 같은 표기를 퀴즈에서도 쓴다. 안 하면 화면에 별 두 개가 그대로 보인다.
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: f"<code>{spans[int(m.group(1))]}</code>", text)
    return Markup(text.replace("\n", "<br>"))


tpl.env.filters["labtext"] = _labtext
# 화면 파일이 바뀌면 주소도 바뀌게 한다. 그래야 업데이트한 뒤 브라우저가 묵은 것을 쓰지 않는다.
#   휴대폰에는 강력 새로고침(Ctrl+F5)이 없다.
tpl.env.globals["asset"] = lambda f: f"/static/{f}?v={int((HERE / 'static' / f).stat().st_mtime)}"
tpl.env.globals["art"] = catalog.art
# 모듈 id(m00)는 안에서만 쓴다. 화면에는 코스 안의 순서나 이름으로 보여 준다.
tpl.env.filters["mno"] = lambda s: catalog.number(s) if s else ""
tpl.env.filters["mname"] = lambda s: catalog.name(s) if s else ""


# ------------------------------------------------------------------ 헬퍼
def current_user(request, touch=True):
    """세션에는 username 만 있다. 권한은 매 요청 DB 에서 다시 읽는다.

    쿠키에 role 을 넣어두면 계정을 막거나 권한을 바꿔도
    이미 로그인한 세션에는 반영되지 않는다(권한 회수 불가).
    """
    sess = request.session.get("user") or {}
    now = int(time.time())
    seen = sess.get("seen") or 0
    if seen and now - seen > SESSION_IDLE:
        request.session.clear()
        return None
    u = auth.load_user(sess.get("username"))
    if not u:
        request.session.clear()
        return u
    # 세션을 건드려야 쿠키가 다시 구워지고 유효기간이 밀린다.
    #   화면이 혼자 되묻는 요청(touch=False)은 사람이 쓰고 있다는 뜻이 아니다.
    if touch and now - seen >= SESSION_TOUCH:
        request.session["user"] = {**sess, "seen": now}
    return u


def require(request, cap=None, skip_setup=False):
    """로그인 → 비밀번호 변경 → 최초 연결 설정 확인 → 권한 확인 순.

    Proxmox 접속 정보 확인을 비밀번호 변경 바로 다음에 두는 이유:
    이 값이 틀리면 어떤 버튼도 동작하지 않는다. 교육생이 먼저 부딪히기 전에
    관리자가 한 번 보고 넘어가게 한다.
    """
    u = current_user(request)
    if not u:
        return None, RedirectResponse("/login", status_code=303)
    if u.get("must_change_password"):
        return None, RedirectResponse("/password", status_code=303)
    if not skip_setup and auth.can(u, "user.manage") and not pve.confirmed():
        return None, RedirectResponse("/admin/settings?setup=1", status_code=303)
    if cap and not auth.can(u, cap):
        return None, HTMLResponse("권한이 없습니다.", status_code=403)
    return u, None


def _rev():
    """지금 돌고 있는 코드의 커밋. **프로세스가 뜰 때 한 번만** 읽는다.

    콘솔은 파이썬 코드를 프로세스 시작 때 읽는다. `git pull` 만 하고 다시 띄우지
    않으면 파일은 새것인데 도는 것은 옛것이다 — 그 상태에서 "고쳤는데 그대로다"
    를 몇 번 겪었다. 화면이 스스로 어느 커밋으로 도는지 말하게 한다.
    """
    try:
        out = subprocess.run(["git", "-C", str(L.ROOT), "log", "-1",
                              "--format=%h %cd", "--date=format:%m-%d %H:%M"],
                             capture_output=True, text=True, timeout=3)
        return out.stdout.strip() or "?"
    except Exception:                                        # noqa: BLE001
        return "?"


APP_REV = _rev()


def admin_alerts(user):
    """관리자가 **지금 해야 할 일**. 헤더 아래 띠로 모든 화면에 나온다.

    설치 화면을 열어 봐야 알 수 있는 것들이 있었다. 콘솔이 대신 못 하는 일은
    누군가 그 화면에 들어오기 전까지 아무도 모르고, 그 사이 교육생은 첫 홉에서
    막혀 있다. 그래서 **들어오자마자 보이게** 한다.

    여기 있는 것은 전부 "사람이 손대야 풀리는 것" 뿐이다. 콘솔이 스스로
    처리하는 중인 것(setup_auto 가 다음 바퀴에 채울 것)은 넣지 않는다 —
    할 일이 아닌 것을 할 일로 보여 주면 이 띠를 아무도 안 읽게 된다.

    값은 전부 메모리이거나 이미 세고 있는 것이라 요청마다 불러도 싸다.
    """
    if not auth.can(user, "user.manage"):
        return []
    out = []
    for step, why in (setup_auto.status().get("blocked") or {}).items():
        out.append({"level": "warn", "href": "/admin/setup",
                    "what": setup_auto.LABEL.get(step, step), "why": why})
    left = labs.leftovers()
    if left:
        out.append({"level": "warn", "href": "/admin", "what": "주인 없는 랩",
                    "why": f"{', '.join(f'lab{n}' for n in left)} 이(가) 실습 자리를 차지하고 있습니다. "
                           f"쓰지 않는다면 지워 주세요"})
    h = pve.last() or {}
    if h.get("level") == "error":
        out.append({"level": "bad", "href": "/admin/settings", "what": "Proxmox 연결",
                    "why": h.get("checks") and next(
                        (c["detail"] for c in h["checks"] if c["status"] == "error"),
                        "연결에 문제가 있습니다") or "연결에 문제가 있습니다"})
    return out


def my_lab(user):
    """이 사람이 지금 쓰는 랩 번호. 실습을 시작하지 않았으면 None."""
    le = db.lease_of(user["username"])
    return le["lab_id"] if le else None


def nav_ctx(user, here):
    """모든 화면이 같은 헤더를 그리는 데 필요한 것.

    전에는 템플릿마다 헤더를 손으로 썼고, 그래서 화면마다 링크가 달랐다.
    무엇을 보여 줄지는 한 곳에서 정한다.
    """
    is_admin = auth.can(user, "user.manage")
    return {
        "nav": here,
        "nav_admin": is_admin,
        "lab_view": labs.view(runner, user),
        "alerts": admin_alerts(user),
        "app_rev": APP_REV,
        "health": pve.last(),
        "site_name": L.SITE["site"]["name"],
    }


def base_ctx(request, user):
    mods = docs.modules()
    is_admin = auth.can(user, "lab.all")
    unlocked = assess.unlocked_modules(user["username"], is_admin)
    reading = db.get_reading(user["username"])
    return {
        **nav_ctx(user, "lab"),
        "request": request, "user": user,
        "modules": [{**m, "unlocked": unlocked.get(m["id"], False),
                     "progress": assess.module_state(user["username"], m),
                     "reading": reading.get(m["id"])}
                    for m in mods],
        "unlocked": unlocked,
        "is_admin": is_admin,
        "site_name": L.SITE["site"]["name"],
        "health": pve.last(),          # 마지막 점검 결과. 화면은 즉시 뜨고 JS 가 갱신한다
        "pve": pve.public(),
    }


# ------------------------------------------------------------------ 인증
@app.get("/login", response_class=HTMLResponse)
async def login_form(request: Request, error: str = ""):
    return tpl.TemplateResponse(request, "login.html",
                                {"error": error, "site_name": L.SITE["site"]["name"]})


@app.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    try:
        u = auth.authenticate(username, password)
    except auth.LoginError as e:
        return tpl.TemplateResponse(request, "login.html",
                                    {"error": e.message, "site_name": L.SITE["site"]["name"]},
                                    status_code=401)
    # 권한은 담지 않는다 — seen 은 유휴 시간 제한의 기준 시각이다.
    request.session["user"] = {"username": u["username"], "seen": int(time.time())}
    if u.get("must_change_password"):
        return RedirectResponse("/password", status_code=303)
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------- 비밀번호 변경 (강제 포함)
@app.get("/password", response_class=HTMLResponse)
async def password_form(request: Request):
    u = current_user(request)
    if not u:
        return RedirectResponse("/login", status_code=303)
    return tpl.TemplateResponse(request, "password.html",
                                {"user": u, "errors": [], "forced": u["must_change_password"],
                                 "policy": passwords.policy_text(),
                                 "site_name": L.SITE["site"]["name"]})


@app.post("/password", response_class=HTMLResponse)
async def password_change(request: Request, current: str = Form(""),
                          new1: str = Form(...), new2: str = Form(...)):
    u = current_user(request)
    if not u:
        return RedirectResponse("/login", status_code=303)
    errors = []
    if new1 != new2:
        errors.append("새 비밀번호가 서로 다릅니다")
    else:
        # 최초 비밀번호 변경은 현재 비밀번호를 다시 묻지 않는다 (방금 로그인했다)
        errors = auth.change_password(u["username"], new1, current,
                                      require_current=not u["must_change_password"])
    if errors:
        # 거절되면 같은 화면이 다시 뜬다. 사용자가 오류 문구를 못 보고
        # "안 넘어간다" 고 느끼는 일이 있어, 서버 로그에도 이유를 남긴다.
        print(f"[auth] {u['username']} 비밀번호 변경 거절: {' / '.join(errors)}",
              file=sys.stderr)
        return tpl.TemplateResponse(request, "password.html",
                                    {"user": u, "errors": errors,
                                     "forced": u["must_change_password"],
                                     "policy": passwords.policy_text(),
                                     "site_name": L.SITE["site"]["name"]}, status_code=400)
    print(f"[auth] {u['username']} 비밀번호 변경 완료", file=sys.stderr)
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
async def logout(request: Request):
    term.close_where(user=(request.session.get("user") or {}).get("username") or "")
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ------------------------------------------------------------------ 화면
def _course_view(c, ctx):
    """코스 하나에 이 사람의 진도를 얹는다."""
    by = {m["id"]: m for m in ctx["modules"]}
    mods = [by[m] for m in c["modules"]]
    done = {m["id"] for m in ctx["modules"] if m["progress"]["complete"]}
    need = catalog.missing(c, done)
    # 코스 하나가 통째로 남았으면 코스 이름으로, 아니면 모듈 이름으로 알려 준다.
    names = []
    for x in catalog.courses():
        left = [m for m in x["modules"] if m in need]
        if left:
            names.append(f"「{x['title']}」" if len(left) == len(x["modules"])
                         else " · ".join(f"「{by[m]['title']}」" for m in left))
    nxt = next((m["id"] for m in mods if m["unlocked"] and not m["progress"]["complete"]), None)
    return {**c, "mods": mods, "total": len(mods),
            "done": sum(m["progress"]["complete"] for m in mods),
            "open": any(m["unlocked"] for m in mods), "next": nxt,
            "need_text": ", ".join(names)}


def _resume(ctx):
    """첫 화면의 「이어서 학습」. 마지막에 보던 모듈, 없으면 다음에 할 모듈."""
    by = {m["id"]: m for m in ctx["modules"]}
    left = [by[m] for c in catalog.courses() for m in c["modules"]
            if by[m]["unlocked"] and not by[m]["progress"]["complete"]]
    if not left:
        return None
    seen = db.get_reading(ctx["user"]["username"])
    m = next((by[i] for i in seen if by.get(i) in left), left[0])
    return {"module": m, "course": catalog.course_of(m["id"]), "reading": seen.get(m["id"]),
            "fresh": not seen and not any(x["progress"]["complete"] for x in ctx["modules"])}


def _home(request, view, **pick):
    """첫 화면 · 카테고리 · 코스. (응답) 을 돌려준다."""
    user, redir = require(request)
    if redir:
        return redir
    ctx = base_ctx(request, user)
    ctx["view"] = view
    if view == "home":
        ctx["resume"] = _resume(ctx)
        ctx["tracks"] = []
        for t in catalog.tracks():
            cs = [_course_view(c, ctx) for c in t["courses"]]
            ctx["tracks"].append({**t, "total": sum(c["total"] for c in cs),
                                  "done": sum(c["done"] for c in cs)})
    elif view == "track":
        t = catalog.track(pick["track"])
        if not t or t.get("closed"):
            return RedirectResponse("/", status_code=303)
        ctx["track"] = {**t, "courses": [_course_view(c, ctx) for c in t["courses"]]}
        ctx["page_name"] = t["title"]
    else:
        c = catalog.course(pick["course"])
        if not c or c["closed"] or not c["modules"]:
            return RedirectResponse("/", status_code=303)
        ctx["course"] = _course_view(c, ctx)
        ctx["page_name"] = c["title"]
    return tpl.TemplateResponse(request, "home.html", ctx)


@app.get("/", response_class=HTMLResponse)
async def home(request: Request, m: str | None = None):
    if m:                               # 모듈을 바로 가리키는 주소
        return RedirectResponse("/learn?" + str(request.query_params), status_code=303)
    return _home(request, "home")


@app.get("/t/{track_id}", response_class=HTMLResponse)
async def track_view(request: Request, track_id: str):
    return _home(request, "track", track=track_id)


@app.get("/c/{course_id}", response_class=HTMLResponse)
async def course_view(request: Request, course_id: str):
    return _home(request, "course", course=course_id)


@app.get("/learn", response_class=HTMLResponse)
async def index(request: Request, m: str | None = None):
    user, redir = require(request)
    if redir:
        return redir
    lab_id = my_lab(user)
    ctx = base_ctx(request, user)
    module = docs.get(m) if m and ctx["unlocked"].get(m) else None
    if not module:
        r = _resume(ctx)
        if not r:
            return RedirectResponse("/", status_code=303)
        module = docs.get(r["module"]["id"])
    ctx["module"] = module
    db.mark_tab_seen(user["username"], module["id"], "README")
    ctx.update(_pages_ctx(module, lab_id, user))
    ctx["topology_svg"] = topology_svg.render(module["stage"])
    ctx["kind"] = "README"
    ctx.update(_assess_ctx(user, lab_id, module))
    ctx.update(_tab_ctx(user, module))
    ctx["course"] = _course_view(ctx["course"], ctx)
    return tpl.TemplateResponse(request, "index.html", ctx)


def _module_html(module, lab_id, user, kind="README"):
    if kind == "answers":
        # 해설은 관리자만 본다(위에서 이미 걸렀다). 퀴즈 정답을 assessment.yml 에서
        # 그때 만든다 — 옮겨 적으면 문항을 고칠 때 한쪽만 고치게 된다.
        text = assess.quiz_answers_md(module, lab_id or 1)
    else:
        text = docs.render_markdown(module, lab_id or 1, kind)
        # 소요 시간과 단계는 화면 머리에 이미 있다.
        text = re.sub(r"^> \*\*소요 시간\*\*.*\n", "", text or "", count=1, flags=re.M)
    if not text:
        return "<p>문서가 없습니다.</p>"
    return docs.to_html(text, module)


def _pages_ctx(module, lab_id, user):
    """교재를 쪽으로 나누고, 이 사람이 읽던 쪽을 고른다."""
    pages = docs.paginate(_module_html(module, lab_id, user))
    at, seen = 0, db.get_reading(user["username"]).get(module["id"])
    if seen:
        at = next((i for i, p in enumerate(pages) if p["id"] == seen["page"]),
                  min(max(seen["no"], 1), len(pages)) - 1)
    return {"pages": pages, "page_at": at}


@app.post("/m/{module_id}/page")
async def save_page(request: Request, module_id: str, page: str = Form(...),
                    no: int = Form(...), total: int = Form(...)):
    """읽던 쪽을 적어 둔다. 계정에 남기므로 다른 PC 에서 들어와도 이어진다."""
    user, redir = require(request)
    if redir:
        return JSONResponse({"error": "로그인이 필요합니다"}, status_code=401)
    unlocked = assess.unlocked_modules(user["username"], auth.can(user, "lab.all"))
    if not docs.get(module_id) or not unlocked.get(module_id):
        return JSONResponse({"error": "열려 있지 않은 모듈"}, status_code=404)
    if len(page) > 300 or not 1 <= no <= total <= 500:
        return JSONResponse({"error": "잘못된 쪽"}, status_code=400)
    db.save_reading(user["username"], module_id, page, no, total)
    return JSONResponse({"ok": True})


@app.get("/m/{module_id}", response_class=HTMLResponse)
async def module_view(request: Request, module_id: str,
                      kind: str = "README"):
    user, redir = require(request)
    if redir:
        return redir
    lab_id = my_lab(user)
    module = docs.get(module_id)
    if not module:
        return HTMLResponse("없는 모듈", status_code=404)
    if kind == "answers" and not auth.can_see_answers(user):
        return HTMLResponse('<div class="notice">해설은 관리자만 볼 수 있습니다.</div>',
                            status_code=403)
    is_admin = auth.can(user, "lab.all")
    # 교재 → 퀴즈 → 검증. 화면에서 막는 것만으로는 부족하다(URL 로 건너뛸 수 있다).
    if not db.tab_allowed(user["username"], module_id, kind, is_admin):
        label = {"README": "교재", "quiz": "퀴즈", "verify": "검증"}
        prev = db.TAB_ORDER[max(0, db.TAB_ORDER.index(kind) - 1)] if kind in db.TAB_ORDER else "README"
        return HTMLResponse(
            f'<div class="notice"><b>{label.get(prev, prev)}</b> 를 먼저 보세요. '
            f'교재 → 퀴즈 → 검증 순서로 진행합니다.</div>',
            status_code=403)
    db.mark_tab_seen(user["username"], module_id, kind)
    ctx = base_ctx(request, user)
    if not ctx["unlocked"].get(module_id, False):
        return HTMLResponse(
            '<div class="notice">앞 모듈을 통과해야 열립니다. '
            '앞 모듈의 퀴즈와 검증을 마쳐 주세요.</div>', status_code=403)
    ctx["module"] = module
    ctx["kind"] = kind
    # 퀴즈·검증 탭은 마크다운이 아니라 폼이다.
    if kind == "README":
        ctx.update(_pages_ctx(module, lab_id, user))
    else:
        ctx["module_html"] = "" if kind in ("quiz", "verify") else _module_html(module, lab_id, user, kind)
    ctx.update(_assess_ctx(user, lab_id, module))
    ctx.update(_tab_ctx(user, module))
    return tpl.TemplateResponse(request, "_module.html", ctx)


def _tab_ctx(user, module):
    """탭 잠금 상태. 화면이 왜 잠겼는지 말해 줄 수 있어야 한다."""
    is_admin = auth.can(user, "lab.all")
    return {"tab_allowed": {k: db.tab_allowed(user["username"], module["id"], k, is_admin)
                            for k in db.TAB_ORDER}}


def _assess_ctx(user, lab_id, module):
    course = catalog.course_of(module["id"])
    rest = course["modules"][course["modules"].index(module["id"]) + 1:]
    return {
        "course": course,
        "quiz": assess.quiz_for_client(module, lab_id or 1) if assess.has_quiz(module) else None,
        "has_checks": assess.has_checks(module),
        "check_items": assess.check_items(module, lab_id or 1),
        "mstate": assess.module_state(user["username"], module),
        "last_quiz": db.latest_attempt(user["username"], module["id"], "quiz"),
        "last_checks": db.latest_attempt(user["username"], module["id"], "checks"),
        "next_module": docs.get(rest[0]) if rest else None,      # 이 코스의 다음 모듈
    }


# ------------------------------------------------------------------ 제출·검증
@app.post("/m/{module_id}/submit")
async def submit(request: Request, module_id: str):
    user, redir = require(request)
    if redir:
        return JSONResponse({"error": "로그인이 필요합니다"}, status_code=401)
    module = docs.get(module_id)
    if not module:
        return JSONResponse({"error": "없는 모듈"}, status_code=404)
    lab_id = my_lab(user)
    form = await request.form()
    # 어느 단계에서 낸 것인가. 퀴즈는 개념 확인이라 랩을 건드리지 않는다 —
    # 랩 검사를 같이 돌리면 아직 설정도 안 한 랩에서 검사가 무조건 실패한다.
    phase = (form.get("phase") or "verify").strip()

    # 퀴즈는 **퀴즈 단계에서만** 채점한다. 검증 폼에는 문항이 없으므로,
    # 여기서 그냥 채점하면 빈 답으로 0점을 매겨 이미 통과한 점수를 덮어쓴다.
    quiz_res = None
    if phase == "quiz" and assess.has_quiz(module):
        answers = {}
        for k in form.keys():
            if k.startswith("q_"):
                answers[k[2:]] = form.getlist(k)
        quiz_res = assess.grade_quiz(module, lab_id or 1, answers)
    assess.sync_progress(user["username"], lab_id or 0, module, quiz=quiz_res)

    if phase == "quiz" or not assess.has_checks(module):
        return JSONResponse({"quiz": quiz_res, "job_id": None})

    le = db.lease_of(user["username"])
    if not le or le["status"] != "ready":
        return JSONResponse({"quiz": quiz_res, "job_id": None,
                             "error": "실습 환경이 준비된 뒤에 확인할 수 있습니다. 교재 탭에서 [실습 시작] 을 눌러 주세요"},
                            status_code=409)

    def done(job):
        res = assess.read_checks_result(job.lab_id, job.module)
        if res:
            assess.sync_progress(job.user, job.lab_id, module, checks=res)
        state.record(job.lab_id, "check", job.stage, job.status == "ok", job.id)

    try:
        job = await runner.submit(lab_id, "check", module["stage"],
                                  user["username"], on_done=done, module=module["id"])
    except jobs.NotReady as e:
        # 퀴즈 채점은 이미 끝났고 저장됐다. 검사만 못 돌렸음을 분명히 알린다.
        return JSONResponse({"quiz": quiz_res, "job_id": None,
                             "error": e.message, "health": e.health}, status_code=503)
    except RuntimeError as e:
        return JSONResponse({"quiz": quiz_res, "job_id": None,
                             "error": f"{e} — 끝난 뒤 다시 제출할 것"}, status_code=409)
    return JSONResponse({"quiz": quiz_res, "job_id": job.id})


# ------------------------------------------------------------------ 이력
@app.get("/history", response_class=HTMLResponse)
async def history(request: Request, who: str = "", module: str = ""):
    user, redir = require(request)
    if redir:
        return redir
    target = user["username"]
    if who and who != user["username"]:
        if not auth.can(user, "user.manage"):
            return HTMLResponse("본인 이력만 볼 수 있습니다.", status_code=403)
        target = who
    mods = {m["id"]: m for m in docs.modules()}
    if module and module not in mods:
        module = ""
    is_admin = auth.can(user, "user.manage")
    # 관리자는 교육생만 고르면 된다. 다른 관리자의 이력은 이 화면의 용도가 아니다.
    people = [u for u in db.list_users() if u["role"] != "admin"] if is_admin else []
    return tpl.TemplateResponse(request, "history.html", {
        **nav_ctx(user, "history"),
        "user": user, "target": target, "module_filter": module,
        "attempts": db.list_attempts(target, module or None, 200),
        "progress": db.get_progress(target),
        "modules": mods,
        "is_admin": is_admin, "people": people,
        "health": pve.last(),
        "site_name": L.SITE["site"]["name"],
    })


@app.get("/topology.svg")
async def topology(request: Request, stage: str = "m11"):
    user, redir = require(request)
    if redir:
        return redir
    if stage not in L.STAGES:
        stage = "m11"
    return HTMLResponse(topology_svg.render(stage, standalone=True),
                        media_type="image/svg+xml")


@app.get("/diagram.drawio")
async def diagram_drawio(request: Request, module: str = "", n: int = 0):
    """교재 안의 구성도 하나를 draw.io 파일로 내려준다.

    화면에 뜬 SVG 와 같은 배치에서 나온다 (tools/diagram.py). 어느 그림인지는
    모듈 + 그 안에서 몇 번째인가로 가리킨다 — 그림에 이름을 따로 붙이면
    교재를 고칠 때마다 이름도 맞춰야 한다.
    """
    user, redir = require(request)
    if redir:
        return redir
    mod = docs.get(module)
    if not mod:
        return PlainTextResponse("없는 모듈입니다", status_code=404)
    specs = docs.diagram_specs(mod, my_lab(user) or 1)
    if not 0 <= n < len(specs):
        return PlainTextResponse("없는 구성도입니다", status_code=404)
    return PlainTextResponse(
        diagramdrawio.drawio(specs[n], f"{catalog.name(mod['id'])} 구성도 {n + 1}"),
        media_type="application/xml",
        headers={"Content-Disposition":
                 f'attachment; filename="{mod["id"]}-diagram-{n + 1}.drawio"'})


@app.get("/topology.drawio")
async def topology_drawio(request: Request, stage: str = "m11"):
    """구성도를 draw.io 파일로 내려준다 (그림을 크게 본 화면의 내려받기 단추).

    화면에 뜬 SVG 와 같은 배치에서 나온다 — 열어서 손보거나, 발표 자료로
    PNG · PDF 로 내보내는 데 쓴다. 랩마다 주소가 같으므로 파일도 하나뿐이다.
    """
    user, redir = require(request)
    if redir:
        return redir
    if stage not in L.STAGES:
        stage = "m11"
    return PlainTextResponse(
        topodrawio.drawio(stage), media_type="application/xml",
        headers={"Content-Disposition":
                 f'attachment; filename="lab-topology-{stage}.drawio"'})


# ------------------------------------------------------------------ 실행
@app.post("/action")
async def action(request: Request, action: str = Form(...)):
    """내 랩에서 [연결 확인] 을 돌린다. 만들고 맞추고 지우는 일은 /lab/ 이 맡는다."""
    user = current_user(request)
    if not user:
        return JSONResponse({"error": "로그인이 필요합니다"}, status_code=401)
    if user.get("must_change_password"):
        return JSONResponse({"error": "비밀번호를 먼저 변경해 주세요"}, status_code=403)
    if action != "verify":
        return JSONResponse({"error": f"'{action}' 권한이 없습니다"}, status_code=403)
    le = db.lease_of(user["username"])
    if not le or le["status"] != "ready":
        return JSONResponse({"error": "실습 환경이 준비된 뒤에 확인할 수 있습니다"}, status_code=409)
    lab = le["lab_id"]
    try:
        job = await runner.submit(lab, "verify", state.load(lab).get("stage") or docs.get(le["module"])["stage"],
                                  user["username"], on_done=lambda j: state.record(
                                      j.lab_id, j.action, j.stage, j.status == "ok", j.id))
    except jobs.NotReady as e:
        return JSONResponse({"error": e.message, "health": e.health}, status_code=503)
    except RuntimeError as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse({"job_id": job.id})


@app.get("/jobs/{job_id}")
async def job_info(request: Request, job_id: str):
    """작업 하나의 상태와 진행률. 진행 막대만 그리면 되는 화면이 쓴다.
    """
    user = current_user(request)
    job = runner.jobs.get(job_id)
    # 설치 작업(lab 0)은 누구의 랩도 아니다 — 아래 스트림과 **같은 기준**으로 연다.
    # 전에는 여기만 빠져 있어서, 관리자가 로그는 볼 수 있는데 진행 상태는
    # 403 을 받았다. 두 경로가 다른 답을 하면 안 된다.
    allowed = bool(job) and (
        (job.lab_id == jobs.SETUP_LAB and auth.can(user, "user.manage"))
        or job.lab_id == my_lab(user))
    if not user or not allowed:
        return JSONResponse({"error": "권한 없음"}, status_code=403)
    return JSONResponse(job.as_dict())


@app.get("/jobs/{job_id}/stream")
async def job_stream(request: Request, job_id: str):
    user = current_user(request)
    job = runner.jobs.get(job_id)
    # 설치 작업(lab 0)은 누구의 랩도 아니다 — 관리자에게만 연다.
    allowed = (job and job.lab_id == jobs.SETUP_LAB and auth.can(user, "user.manage")) \
        or (job and job.lab_id == my_lab(user))
    if not user or not allowed:
        return JSONResponse({"error": "권한 없음"}, status_code=403)

    def sse(lines):
        """한 프레임에 여러 줄을 싣는다.

        전에는 한 줄에 프레임 하나였다. terraform apply 가 수천 줄을 쏟으면
        브라우저가 그만큼 콜백을 돌고 그만큼 DOM 을 건드려 탭이 굳었다.
        묶음 크기는 서버가 정하지 않는다 — 그 순간 쌓인 만큼이라 한가할 때는 한 줄이다.
        """
        if isinstance(lines, str):
            lines = [lines]
        return f"data: {json.dumps(lines, ensure_ascii=False)}\n\n"

    async def gen():
        # 붙자마자 한 번 보낸다. 이게 없으면 이미 한참 돌던 작업에 새로 붙은
        # 화면이 첫 keep-alive(최대 15초)까지 0초부터 세기 시작한다.
        el0, q0 = job.quiet()
        yield ("event: tick\ndata: "
               + json.dumps({"elapsed": el0, "quiet": q0}, ensure_ascii=False) + "\n\n")
        async for chunk in runner.stream(job_id):
            if not chunk:
                # keep-alive. 전에는 빈 줄을 그대로 보냈고 화면은 그것을 버렸다 —
                # 조용한 구간에 아무것도 안 보여서 멈춘 것처럼 읽혔다.
                # 이제 "살아 있다 + 얼마나 조용했다" 를 같이 보낸다.
                el, q = job.quiet()
                yield ("event: tick\ndata: "
                       + json.dumps({"elapsed": el, "quiet": q}, ensure_ascii=False)
                       + "\n\n")
            else:
                yield sse(chunk)
        d = json.dumps(job.as_dict(), ensure_ascii=False)
        yield f"event: done\ndata: {d}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ 실습 랩
def _api_user(request, touch=True):
    """(사용자, 거절 응답). 화면이 아니라 스크립트가 부르는 주소가 쓴다."""
    u = current_user(request, touch)
    if not u or u.get("must_change_password"):
        return None, JSONResponse({"error": "로그인이 필요합니다"}, status_code=401)
    return u, None


@app.get("/lab/state")
async def lab_state(request: Request):
    user, no = _api_user(request, touch=False)
    return no or JSONResponse(labs.view(runner, user))


@app.post("/lab/{op}")
async def lab_op(request: Request, op: str, module: str = Form("")):
    user, no = _api_user(request)
    if no:
        return no
    try:
        if op == "start":
            mod = docs.get(module)
            if not mod or not assess.unlocked_modules(
                    user["username"], auth.can(user, "lab.all")).get(module):
                return JSONResponse({"error": "열려 있지 않은 모듈입니다"}, status_code=404)
            await labs.start(runner, user, mod)
        elif op == "extend":
            labs.extend(user)
        elif op == "end":
            labs.end(user["username"])
        else:
            return JSONResponse({"error": "없는 작업입니다"}, status_code=404)
    except labs.Busy as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    return JSONResponse(labs.view(runner, user))


@app.post("/admin/leases/{lab_id}/end")
async def admin_lease_end(request: Request, lab_id: int):
    user, redir = require(request, "user.manage")
    if redir:
        return redir
    if lab_id in labs.leftovers():
        labs.clear(lab_id)
    else:
        labs.end(lab_id=lab_id)
    return RedirectResponse(f"/admin?msg=lab{lab_id} 을 지우고 있습니다", status_code=303)


# ------------------------------------------------------------------ 브라우저 터미널
@app.get("/term/list")
async def term_list(request: Request):
    user, no = _api_user(request, touch=False)
    return no or JSONResponse([{"s": t.id, "node": t.node, "lab": t.lab_id, "free": not t.watch}
                               for t in term.mine(user["username"]) if t.alive])


@app.post("/term/open")
async def term_open(request: Request, node: str = Form(...),
                    cols: int = Form(80), rows: int = Form(24)):
    user, no = _api_user(request)
    if no:
        return no
    v = labs.view(runner, user)
    if node not in v["nodes"]:
        return JSONResponse({"error": "실습 환경이 준비되면 열 수 있습니다" if not v["nodes"]
                             else f"지금 랩에는 {node} 장비가 없습니다"}, status_code=409)
    try:
        t = await term.open_(user["username"], v["lab"], node, cols, rows)
    except term.Full as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    return JSONResponse({"s": t.id, "node": node, "lab": v["lab"]})


@app.get("/term/stream")
async def term_stream(request: Request, s: str = ""):
    user, no = _api_user(request, touch=False)
    if no:
        return no
    at = term.parse_at(s)
    # 끊겼다 다시 붙을 때는 브라우저가 마지막으로 받은 자리를 알려 준다.
    at.update({k: v for k, v in term.parse_at(request.headers.get("last-event-id")).items() if k in at})
    name = user["username"]

    def allowed():
        u = auth.load_user(name)
        return bool(u) and all(t.lab_id == my_lab(u) for t in term.mine(name))
    return StreamingResponse(term.stream(name, at, allowed), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/term/{sid}/{op}")
async def term_send(request: Request, sid: str, op: str):
    user, no = _api_user(request)
    if no:
        return no
    t = term.get(user["username"], sid)
    if not t or t.lab_id != my_lab(user):
        return JSONResponse({"error": "닫힌 터미널입니다"}, status_code=404)
    if op == "in":
        try:
            t.write(await request.body())
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=413)
    elif op == "size":
        f = await request.form()
        try:
            t.resize(f["cols"], f["rows"])
        except (KeyError, ValueError):
            return JSONResponse({"error": "잘못된 크기"}, status_code=400)
    elif op == "close":
        t.close()
    return Response(status_code=204)


# ------------------------------------------------------------------ 방화벽 화면
def _fw_lab(user):
    """이 사람의 랩에 방화벽이 있으면 그 번호."""
    v = labs.view(runner, user)
    return v["lab"] if v.get("fw") else None


def _fw_note(request, user, text, status=503):
    return tpl.TemplateResponse(request, "firewall.html", {
        **nav_ctx(user, "firewall"), "request": request, "user": user, "text": text,
        "site_name": L.SITE["site"]["name"], "health": pve.last(), "pve": pve.public(),
    }, status_code=status)


@app.get("/firewall", response_class=HTMLResponse)
async def firewall(request: Request, to: str = fw.HOME):
    """로그인을 대신 하고 방화벽 화면으로 보낸다."""
    user, redir = require(request)
    if redir:
        return redir
    lab = _fw_lab(user)
    if lab is None:
        return _fw_note(request, user, "지금은 열 수 있는 방화벽이 없습니다. "
                        "방화벽을 쓰는 모듈에서 [실습 시작] 을 누르고, 준비가 끝나면 다시 열어 주세요", 409)
    try:
        await fw.ready(lab)
    except fw.Down as e:
        return _fw_note(request, user, str(e))
    return RedirectResponse(to if to.startswith("/ui/") else fw.HOME, status_code=303)


@app.api_route("/ui/{path:path}", methods=["GET", "POST"])
@app.api_route("/api/{path:path}", methods=["GET", "POST"])
@app.api_route("/{path}.php", methods=["GET", "POST"])
async def firewall_page(request: Request, path: str):
    here = request.url.path
    if here == "/index.php":                    # 방화벽의 로그인 · 로그아웃 화면. 콘솔이 대신한다
        return RedirectResponse("/firewall", status_code=303)
    page = here.startswith("/ui/") and "text/html" in request.headers.get("accept", "")
    user, no = _api_user(request, touch=page or request.method == "POST")
    if no:
        return RedirectResponse("/login", status_code=303) if page else no
    lab = _fw_lab(user)
    if lab is None:
        return RedirectResponse("/firewall", status_code=303) if page else \
            JSONResponse({"error": "열 수 있는 방화벽이 없습니다"}, status_code=404)
    if int(request.headers.get("content-length") or 0) > fw.LIMIT:
        return JSONResponse({"error": "너무 큽니다"}, status_code=413)
    raw = request.scope["raw_path"].decode("latin-1") + (f"?{request.url.query}" if request.url.query else "")
    try:
        status, headers, body = await fw.forward(lab, request.method, raw, request.headers.items(),
                                                 await request.body())
    except fw.Down as e:
        return _fw_note(request, user, str(e)) if page else JSONResponse({"error": str(e)}, status_code=503)
    out = StreamingResponse(body, status_code=status)
    out.raw_headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers] + [(b"x-accel-buffering", b"no")]
    return out


# ------------------------------------------------------------------ 부록
@app.get("/terminal", response_class=HTMLResponse)
async def terminal(request: Request):
    """터미널만 있는 화면. [새 탭에서 보기] 가 연다."""
    user, redir = require(request)
    if redir:
        return redir
    return tpl.TemplateResponse(request, "terminal.html", {
        **nav_ctx(user, "terminal"),
        "request": request, "user": user, "site_name": L.SITE["site"]["name"],
        "health": pve.last(), "pve": pve.public(),
    })


@app.get("/labmap", response_class=HTMLResponse)
async def labmap(request: Request):
    """랩 지도. 교재가 상시 참조하라고 하는 문서다."""
    user, redir = require(request)
    if redir:
        return redir
    # 설계 파일에서 그 자리에 만든다 — 관리자가 미리 돌려 둘 것이 없다.
    md = docs.lab_map(my_lab(user) or 1)
    return tpl.TemplateResponse(request, "labmap.html", {
        **nav_ctx(user, "labmap"),
        "request": request, "user": user, "site_name": L.SITE["site"]["name"],
        "health": pve.last(), "pve": pve.public(),
        "doc_html": Markup(docs.to_html(md)),
    })


@app.get("/appendix", response_class=HTMLResponse)
async def appendix(request: Request, doc: str = ""):
    """치트시트 · 플로우차트 · 용어집 · 벤더 CLI 매핑.

    모듈과 달리 **게이팅이 없다.** 부록은 곁에 두고 보는 것이다.
    """
    user, redir = require(request)
    if redir:
        return redir
    docs_all = docs.appendix()
    if not docs_all:
        return HTMLResponse("부록이 아직 없습니다. <code>make appendix</code> 를 먼저 실행해 주세요.",
                            status_code=404)
    cur = docs.appendix_get(doc) or docs_all[0]
    text = docs.render_appendix(cur["id"], my_lab(user) or 1)
    return tpl.TemplateResponse(request, "appendix.html", {
        **nav_ctx(user, "appendix"),
        "request": request, "user": user,
        "docs": docs_all, "doc": cur,
        "doc_html": docs.to_html(text) if text else "<p>문서를 찾을 수 없습니다.</p>",
        "health": pve.last(), "site_name": L.SITE["site"]["name"],
    })


# ------------------------------------------------------------------ 계정 관리
# ------------------------------------------------------------------ 설치
#  "설치하고 GUI 열면 그냥 쓸 수 있어야 한다" — 맞는 말이다.
#  남은 준비 작업을 화면 하나에 모으고, 콘솔이 스스로 할 수 있는 것은 버튼으로 만든다.
#  root 나 다른 호스트가 필요한 것만 명령으로 보여 준다 (복사 버튼과 함께).
def _setup_buttons(auto):
    """이 화면에 남길 버튼.

    콘솔이 스스로 하는 일에는 버튼을 두지 않는다. **막힌 것에만** 둔다 —
    자동으로 못 한 사유를 읽고 사람이 치우고 나서 다시 걸 자리가 필요하다.
    """
    # 막힌 것을 **절차 순서대로** 앞에 놓는다. setup_auto 가 이미 그 순서로 준다 —
    # 브리지를 만들기 전에 「관리망에 연결」 이 위에 보이면 순서를 거꾸로 읽는다.
    b = [{**BLOCKED_BUTTON[step], "need": why}
         for step, why in (auto.get("blocked") or {}).items()
         if step in BLOCKED_BUTTON]
    return b + [dict(x) for x in SETUP_BUTTONS]


#  콘솔이 **스스로** 하는 일에는 버튼을 두지 않는다 (console/setup_auto.py).
#  여기 남는 것은 **자동으로 못 하는 것**뿐이다.
#    · 문서 생성  — 언제 뽑을지는 관리자가 정한다 (교재를 인쇄해 나눠 줄 때)
#    · 막힌 단계  — 아래 _setup_buttons 가 사유와 함께 그때만 끼워 넣는다
SETUP_BUTTONS = [
    {"action": "setup-docs", "label": "문서 생성",
     "what": "교재·부록·랩 지도를 dist/ 에 파일로 뽑습니다. "
             "웹 화면은 이것 없이도 나옵니다 — 인쇄·배포용입니다.",
     "need": ""},
]

#  막힌 단계에 끼워 넣을 버튼. 사유는 setup_auto 가 준다.
BLOCKED_BUTTON = {
    "mgmt-bridge": {"action": "setup-mgmt", "label": "관리망 브리지 만들기",
                    "what": "Proxmox 에 VLAN 브리지 1개를 만듭니다. 전 랩 공용이라 최초 1회면 됩니다."},
    "mgmt-net": {"action": "setup-mgmt-net", "label": "이 서버를 관리망에 연결",
                 "what": "관리망 트렁크 NIC 을 붙이고 랩별 VLAN 주소를 올립니다."},
    "fw-template": {"action": "setup-fw", "label": "방화벽 템플릿 만들기",
                    "what": "OPNsense 이미지(약 470MB)를 내려받아 템플릿으로 등록합니다. 5분쯤 걸립니다. 최초 1회."},
}


_HELPER_READY = {}
_HELPER_READY_TTL = 60.0


def _mgmt_apply_ready(force=False):
    """콘솔이 관리망 netplan 을 직접 적용할 수 있는가. 같은 방식이다."""
    return _helper_ready(jobs.MGMT_HELPER, force)


def _helper_ready(helper, force=False):
    now = time.time()
    c = _HELPER_READY.get(helper)
    if c and not force and now - c["at"] < _HELPER_READY_TTL:
        return c["val"]
    val = False
    if Path(helper).exists():
        try:
            r = subprocess.run(["sudo", "-n", helper, "--probe"],
                               capture_output=True, text=True, timeout=5)
            val = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            val = False
    _HELPER_READY[helper] = {"at": now, "val": val}
    return val


def _setup_manual(mgmt_ready=False):
    """콘솔이 대신 할 수 없는 절차. 왜 못 하는지까지 같이 적는다."""
    root = str(L.ROOT)
    node = L.SITE["access"]["proxmox"].get("node_name", "<노드>")
    return [
        {"title": "Proxmox 권한·API 토큰",
         "where": f"Proxmox 호스트({node}) 에서 root",
         "why": "Proxmox 자신의 계정을 만드는 일이라 API 로는 할 수 없습니다. 최초 1회.",
         "cmd": "./infra/proxmox-setup.sh"},
        {"title": "골든 템플릿 (VMID 9000)",
         "where": f"Proxmox 호스트({node}) 에서 root",
         "why": "디스크 이미지를 내려받아 가공합니다. 최초 1회.",
         "cmd": "./infra/template/build-golden-template.sh --storage local-lvm"},
        *([] if mgmt_ready else [
            {"title": "이 서버를 관리망에 연결",
             "where": "이 운영 서버, sudo",
             "why": ("netplan 을 쓰는 데 root 가 필요합니다. 콘솔은 root 로 돌지 않습니다. 최초 1회. "
                     "아래 한 줄을 한 번 실행해 두면 이 일도 콘솔이 스스로 합니다 — "
                     f"cd {root} && ./install.sh --no-apt"),
             "cmd": f"cd {root} && make mgmt-net"}]),
    ]


@app.get("/admin/setup", response_class=HTMLResponse)
async def admin_setup(request: Request, lab: int = 1, fresh: int = 0):
    # skip_setup: 이 화면은 **연결 설정을 확인하기 전에도** 열려야 한다.
    # 여기가 무엇이 안 됐는지 알려 주는 곳인데, 안 됐다는 이유로 튕기면 순환이다.
    user, redir = require(request, "user.manage", skip_setup=True)
    if redir:
        return redir
    # make doctor 와 **같은 검사**를 부른다. 화면과 CLI 가 다른 말을 하면 안 된다.
    # 소켓을 쓰므로 이벤트 루프를 막지 않게 스레드로 돌린다.
    # 기본은 **다시 재지 않는다.** Proxmox 왕복(4초)과 도구 버전 확인(1초)은
    # 화면을 열 때마다 값이 달라지지 않는데, 그걸 매번 재느라 이 화면이 18초 걸렸다.
    # [다시 검사] 는 ?fresh=1 로 온다.
    checks = await asyncio.to_thread(preflight.collect, lab, False, bool(fresh))
    mgmt_ready = await asyncio.to_thread(_mgmt_apply_ready, bool(fresh))
    auto = setup_auto.status()
    n = {"ok": 0, "warn": 0, "error": 0, "skip": 0}
    for c in checks:
        if c["status"] in n:
            n[c["status"]] += 1
    return tpl.TemplateResponse(request, "setup.html", {
        **nav_ctx(user, "setup"),
        "user": user, "site_name": L.SITE["site"]["name"],
        "health": pve.last(),
        "checks": checks, "counts": n, "lab": lab,
        "buttons": _setup_buttons(auto), "auto": auto,
        "manual": _setup_manual(mgmt_ready), "mgmt_ready": mgmt_ready,
        "busy": runner.busy(jobs.SETUP_LAB),
    })


@app.post("/admin/setup/{action}")
async def admin_setup_run(request: Request, action: str):
    user = current_user(request)
    if not user or not auth.can(user, "user.manage"):
        return JSONResponse({"error": "권한이 없습니다"}, status_code=403)
    if action not in jobs.SETUP_ACTIONS:
        return JSONResponse({"error": f"모르는 작업: {action}"}, status_code=400)
    try:
        job = await runner.submit(jobs.SETUP_LAB, action, "m11",
                                  user.get("username"))
    except jobs.NotReady as e:
        return JSONResponse({"error": e.message, "health": e.health}, status_code=503)
    except RuntimeError as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse({"job_id": job.id})


# ------------------------------------------------------- 임시 비밀번호 한 번 보여주기
#  임시 비밀번호를 리다이렉트 URL 에 실으면 그 값이 브라우저 주소창·방문 기록·
#  uvicorn 접근 로그·중간 프록시 로그에 **평문으로 남는다.** 화면에서 지워도 로그에는 남는다.
#  그래서 URL 에는 뜻 없는 표만 싣고, 값은 이 프로세스의 메모리에 잠깐 둔다.
#    · 디스크에 쓰지 않는다 (var/console.db 에도 남기지 않는다)
#    · 한 번 꺼내면 사라진다 — 새로고침해도 다시 보이지 않는다
#    · 5분이 지나면 사라진다
#  콘솔은 uvicorn 단일 프로세스로 돈다(deploy/my-network-lab.service). 메모리로 충분하다.
_ONCE = {}
_ONCE_TTL = 300.0
_ONCE_MAX = 64


def _once_gc(now=None):
    now = now if now is not None else time.monotonic()
    for k in [k for k, (exp, _) in _ONCE.items() if exp <= now]:
        _ONCE.pop(k, None)


def once_put(payload):
    _once_gc()
    if len(_ONCE) >= _ONCE_MAX:                  # 오래된 것부터 버린다 (무한히 쌓이지 않게)
        for k in sorted(_ONCE, key=lambda k: _ONCE[k][0])[:len(_ONCE) - _ONCE_MAX + 1]:
            _ONCE.pop(k, None)
    tok = secrets.token_urlsafe(16)
    _ONCE[tok] = (time.monotonic() + _ONCE_TTL, payload)
    return tok


def once_take(tok):
    _once_gc()
    v = _ONCE.pop(tok or "", None)
    return v[1] if v else None


@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, msg: str = "", err: str = "", once: str = ""):
    user, redir = require(request, "user.manage")
    if redir:
        return redir
    return tpl.TemplateResponse(request, "admin.html", {
        **nav_ctx(user, "users"),
        "user": user, "users": db.list_users(), "msg": msg, "err": err,
        "secret": once_take(once),
        "health": pve.last(),
        "slots": len(labs.slots()), "leftovers": labs.leftovers(),
        "console_user": L.IPAM["access"]["lab_user"], "console_pw": db.lab_console_password(create=False),
        "leases": [{**x, "left": max(0, round((x["expires_at"] - time.time()) / 60))} for x in db.leases()],
        "hours": labs.HOURS,
        "policy": passwords.policy_text(),
        "role_label": auth.ROLE_LABEL,
        "site_name": L.SITE["site"]["name"],
    })


@app.post("/admin/users")
async def admin_create(request: Request, username: str = Form(...), name: str = Form(""),
                       role: str = Form("user"),
                       password: str = Form("")):
    user, redir = require(request, "user.manage")
    if redir:
        return redir
    username = username.strip()
    okname, why = auth.valid_username(username)
    if not okname:
        return RedirectResponse(f"/admin?err={why}", status_code=303)
    if db.get_user(username):
        return RedirectResponse(f"/admin?err=이미 있는 계정: {username}", status_code=303)
    if role not in ("admin", "user"):
        return RedirectResponse("/admin?err=알 수 없는 계정 종류", status_code=303)
    pw = password or passwords.generate()
    errs = passwords.validate(pw, username)
    if errs:
        return RedirectResponse("/admin?err=" + " / ".join(errs), status_code=303)
    db.add_user(username, auth.hash_password(pw), role=role,
                name=name or username, must_change=True)
    tok = once_put({"username": username, "password": pw, "what": "생성됨"})
    return RedirectResponse(f"/admin?once={tok}", status_code=303)


@app.post("/admin/users/{target}/{op}")
async def admin_op(request: Request, target: str, op: str):
    user, redir = require(request, "user.manage")
    if redir:
        return redir
    t = db.get_user(target)
    if not t:
        return RedirectResponse("/admin?err=없는 계정", status_code=303)

    # 마지막 관리자를 잠그거나 지우지 못하게 막는다
    if t["role"] == "admin" and op in ("disable", "delete") and db.count_admins(exclude=target) == 0:
        return RedirectResponse("/admin?err=마지막 관리자 계정은 막거나 지울 수 없습니다", status_code=303)
    if target.lower() == user["username"].lower() and op in ("disable", "delete"):
        return RedirectResponse("/admin?err=자기 계정에는 할 수 없습니다", status_code=303)

    if op == "disable":
        db.set_disabled(target, True)
        term.close_where(user=target)
        m = f"{target} 차단됨 (진행 중인 세션도 즉시 막힙니다)"
    elif op == "enable":
        db.set_disabled(target, False)
        m = f"{target} 차단 해제"
    elif op == "delete":
        labs.end(target)
        term.close_where(user=target)
        db.delete_user(target)
        m = f"{target} 삭제됨"
    elif op == "reset":
        pw = passwords.generate()
        db.set_password(target, auth.hash_password(pw), must_change=True)
        db.clear_failures(target)
        tok = once_put({"username": target, "password": pw, "what": "비밀번호 재발급"})
        return RedirectResponse(f"/admin?once={tok}", status_code=303)
    elif op == "unlock":
        db.clear_failures(target)
        m = f"{target} 로그인 잠금 해제"
    else:
        return RedirectResponse("/admin?err=알 수 없는 작업", status_code=303)
    return RedirectResponse(f"/admin?msg={m}", status_code=303)


# --------------------------------------------------------------- Proxmox 상태
@app.get("/health/pve")
async def health_pve(request: Request, force: int = 0):
    """헤더의 상태 아이콘이 주기적으로 부른다. 로그인한 사람이면 누구나 볼 수 있다.

    교육생에게도 보여주는 이유: '내 잘못인가 랩이 죽은 건가' 를 스스로 구분하게 해야
    한다. 다만 주소·노드명 외의 내부 값은 내보내지 않는다.
    """
    u = current_user(request)
    if not u:
        return JSONResponse({"error": "로그인이 필요합니다"}, status_code=401)
    res = await asyncio.to_thread(pve.cached, bool(force))
    if not auth.can(u, "user.manage"):
        res = {**res, "checks": [{**c, "hint": ""} for c in res["checks"]]}
    return JSONResponse({**res, "can_fix": auth.can(u, "user.manage")})


@app.get("/admin/settings", response_class=HTMLResponse)
async def settings_form(request: Request, setup: int = 0, msg: str = "", err: str = ""):
    user, redir = require(request, "user.manage", skip_setup=True)
    if redir:
        return redir
    return tpl.TemplateResponse(request, "settings.html", {
        **nav_ctx(user, "settings"),
        "user": user, "pve": pve.public(), "health": pve.last(),
        "setup": bool(setup) or not pve.confirmed(),
        "confirmed": pve.confirmed(), "errors": [], "msg": msg, "err": err,
        "template_vmid": L.SITE["labs"]["template_vmid"],
        "site_name": L.SITE["site"]["name"],
        "lab_range": L.SITE["labs"]["id_range"],
    })


@app.post("/admin/settings", response_class=HTMLResponse)
async def settings_save(request: Request, host: str = Form(...), port: str = Form("8006"),
                        node: str = Form(...), datastore: str = Form(...),
                        token_id: str = Form(""), token_secret: str = Form(""),
                        insecure_tls: str = Form(""), clear_token: str = Form(""),
                        lab_count: str = Form(""),
                        confirm: str = Form(""), force_confirm: str = Form("")):
    user, redir = require(request, "user.manage", skip_setup=True)
    if redir:
        return redir
    values = {"host": host.strip(), "port": port.strip() or "8006",
              "node": node.strip(), "datastore": datastore.strip(),
              "token_id": token_id.strip(), "token_secret": token_secret.strip(),
              "insecure_tls": bool(insecure_tls), "clear_token": bool(clear_token)}
    if lab_count.strip():
        values["lab_count"] = lab_count.strip()
    errors = pve.save(values, user["username"])
    health = None
    if not errors:
        health = await asyncio.to_thread(pve.cached, True)     # 저장했으면 바로 확인한다
        if confirm:
            if health["ok"]:
                pve.mark_confirmed(user["username"])
                # 연결이 되면 다음 관문은 "환경이 준비됐는가" 다. 그 화면으로 바로 보낸다.
                # 여기서 설정 화면에 머물게 하면, 다음에 무엇을 해야 하는지를
                # 관리자가 문서에서 찾아내야 한다 — 그게 배포를 어렵게 만든다.
                return RedirectResponse("/admin/setup", status_code=303)
            if force_confirm:
                pve.mark_confirmed(user["username"], forced=True)
                return RedirectResponse(
                    "/admin/settings?msg=" + "점검을 통과하지 못한 채로 확인 처리했습니다. "
                    "랩 실행 시 다시 막힐 수 있습니다.", status_code=303)
            # 여기 오기 전에 pve.save 가 이미 끝났다. "다시 저장할 것" 이라고만 하면
            # 저장이 안 된 줄로 읽힌다 — 무엇이 됐고 무엇이 안 됐는지 나눠 말한다.
            errors = ["설정은 저장했습니다. 다만 연결 점검을 통과하지 못해 확인 처리는 하지 않았습니다. "
                      "아래 결과를 보고 고친 뒤 다시 저장하거나, "
                      "Proxmox 를 아직 켜지 않았다면 [점검 실패해도 확인 처리] 를 체크해 주세요"]
    return tpl.TemplateResponse(request, "settings.html", {
        **nav_ctx(user, "settings"),
        "user": user, "pve": {**pve.public(), **{k: v for k, v in values.items()
                                                 if k in ("host", "node", "datastore",
                                                          "token_id", "lab_count")}},
        "health": health, "setup": not pve.confirmed(),
        "confirmed": pve.confirmed(), "errors": errors, "msg": "", "err": "",
        "template_vmid": L.SITE["labs"]["template_vmid"],
        "site_name": L.SITE["site"]["name"],
        "lab_range": L.SITE["labs"]["id_range"],
    }, status_code=400 if errors else 200)


@app.post("/admin/settings/test")
async def settings_test(request: Request):
    """저장하지 않고 지금 값으로만 점검한다."""
    user, redir = require(request, "user.manage", skip_setup=True)
    if redir:
        return JSONResponse({"error": "권한이 없습니다"}, status_code=403)
    form = await request.form()
    cfg = pve.config()
    probe = {**cfg,
             "host": (form.get("host") or cfg["host"]).strip(),
             "port": int((form.get("port") or cfg["port"]) or 8006),
             "node": (form.get("node") or cfg["node"]).strip(),
             "datastore": (form.get("datastore") or cfg["datastore"]).strip(),
             "token_id": (form.get("token_id") or cfg["token_id"]).strip(),
             "insecure_tls": bool(form.get("insecure_tls")),
             # 저장 전 값으로 점검하므로 랩 개수도 지금 화면의 값을 쓴다 —
             # 그래야 [지금 만들기] 확인창의 VLAN 범위가 화면과 어긋나지 않는다.
             "lab_count": int((form.get("lab_count") or cfg["lab_count"]) or 1)}
    if (form.get("token_secret") or "").strip():
        probe["token_secret"] = form["token_secret"].strip()
    return JSONResponse(await asyncio.to_thread(pve.check, probe))


@app.get("/healthz")
async def healthz():
    return {"ok": True, "modules": len(docs.modules())}
