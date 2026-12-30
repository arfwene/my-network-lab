"""
인증 · 권한.

계정 종류
  admin : 모든 단원 + 계정 · 랩 관리 + 해설 열람
  user  : 순서대로 열리는 단원

실습 랩은 누구나 같은 방법으로 빌려 쓴다 (labs.py).

권한은 매 요청 DB 에서 다시 읽는다. 세션 쿠키에는 username 만 담는다.
그래야 계정을 막거나 권한을 바꿨을 때 즉시 반영된다.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import labdesign as L      # noqa: E402
import db                  # noqa: E402
import passwords           # noqa: E402

hash_password = passwords.hash_password
verify_password = passwords.verify_password

_LOGIN = (L.SITE.get("console") or {}).get("login") or {}
MAX_ATTEMPTS = int(_LOGIN.get("max_attempts", 5))
LOCKOUT_MINUTES = int(_LOGIN.get("lockout_minutes", 5))

CAPABILITIES = {"user": set(), "admin": {"lab.all", "user.manage", "module.answers"}}
ROLE_LABEL = {"admin": "관리자", "user": "사용자"}

# ---------------------------------------------------------------------- 계정 이름
USERNAME_RE = re.compile(r"^[a-z][a-z0-9_-]{2,31}$")

def valid_username(name):
    """(괜찮은가, 사유). 사유는 화면에 그대로 보여 줄 수 있는 문장이다."""
    n = (name or "").strip()
    if not USERNAME_RE.match(n):
        return False, ("아이디는 영문 소문자로 시작하고 3~32자여야 합니다. "
                       "쓸 수 있는 글자는 영문 소문자 · 숫자 · - · _ 뿐입니다")
    return True, ""


def can(user, cap):
    return bool(user) and cap in CAPABILITIES.get(user.get("role", ""), set())


def can_see_answers(user):
    return can(user, "module.answers")


# ---------------------------------------------------------------------- 사용자
def load_user(username):
    """요청마다 DB 에서 다시 읽는다."""
    if not username:
        return None
    u = db.get_user(username)
    if not u or u.get("disabled"):
        return None
    u = {k: v for k, v in u.items() if k != "password"}
    u["role_label"] = ROLE_LABEL.get(u.get("role"), u.get("role"))
    return u


class LoginError(Exception):
    def __init__(self, message, locked_seconds=0, remaining=None):
        super().__init__(message)
        self.message = message
        self.locked_seconds = locked_seconds
        self.remaining = remaining


def authenticate(username, password):
    """성공하면 사용자 dict. 실패하면 LoginError(횟수 제한 포함)."""
    username = (username or "").strip()
    if not username:
        raise LoginError("아이디를 입력해 주세요")

    left = db.locked_seconds(username)
    if left > 0:
        raise LoginError(
            f"로그인 시도가 {MAX_ATTEMPTS}회를 넘어 잠겼습니다. "
            f"{left // 60}분 {left % 60}초 뒤에 다시 시도해 주세요.", locked_seconds=left)

    u = db.get_user(username)
    ok = bool(u) and not u.get("disabled") and verify_password(password, u["password"])
    if not ok:
        # 계정이 없어도 같은 시간이 걸리도록 한 번 해싱한다 (계정 열거 방지)
        if not u:
            verify_password(password, hash_password("dummy"))
        remaining, until = db.record_failure(username, MAX_ATTEMPTS, LOCKOUT_MINUTES)
        if remaining == 0:
            raise LoginError(
                f"로그인 시도 {MAX_ATTEMPTS}회 실패. {LOCKOUT_MINUTES}분간 잠깁니다.",
                locked_seconds=LOCKOUT_MINUTES * 60)
        raise LoginError(f"아이디 또는 비밀번호가 맞지 않습니다. "
                         f"({MAX_ATTEMPTS - remaining}/{MAX_ATTEMPTS}회 실패)",
                         remaining=remaining)

    db.clear_failures(username)
    db.touch_login(username)
    db.purge_old_attempts()
    return load_user(username)


def change_password(username, new_password, current_password=None, require_current=True):
    """정책 검사 후 변경. 위반 목록을 반환(비어 있으면 성공)."""
    u = db.get_user(username)
    if not u:
        return ["없는 계정"]
    if require_current and not verify_password(current_password or "", u["password"]):
        return ["현재 비밀번호가 맞지 않습니다"]
    if verify_password(new_password, u["password"]):
        return ["기존과 다른 비밀번호를 써야 합니다"]
    errs = passwords.validate(new_password, username)
    if errs:
        return errs
    db.set_password(username, hash_password(new_password), must_change=False)
    return []


# ----------------------------------------------------------------- 세션 시크릿
def session_secret():
    import os
    return os.environ.get("LAB_CONSOLE_SECRET") or db.session_secret()
