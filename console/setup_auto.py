"""설치 절차를 콘솔이 스스로 끝까지 진행한다.

콘솔이 뜰 때 한 번, 그 뒤로 주기마다 "지금 상태"와 "있어야 할 상태"를 견주어
모자란 것만 채운다. 순서가 곧 의존 관계다.
  ① 관리망 브리지  Proxmox 에 없으면 만든다
  ② 관리망 연결    이 서버를 그 브리지에 붙인다
  ③ 방화벽 템플릿  OPNsense 이미지를 받아 템플릿으로 등록한다

무엇을 **안** 하는가
  · Proxmox 호스트에 **적용되지 않은 네트워크 변경**이 남아 있으면 ① 을 건너뛴다.
    브리지를 만들면 Proxmox 가 호스트 네트워크를 다시 읽고(ifreload), 그때
    남의 대기 중 변경까지 함께 적용된다 — 관계없는 VM 의 통신이 끊길 수 있다.
    이건 콘솔이 대신 판단할 일이 아니다. 정리한 뒤 누르라고 버튼만 남긴다.
  · Proxmox 연결이 확인되기 전에는 하지 않는다. 토큰이 아직 없다.
  · root 헬퍼가 없으면 ② 를 하지 않는다. 눌러 봐야 비밀번호를 묻다가 실패한다.

막힌 것은 감추지 않는다. 왜 못 했는지를 [설치] 화면이 그대로 보여 주고,
그 단계에만 버튼이 남는다.
"""
import asyncio
import subprocess
import sys
import time
from pathlib import Path

import db
import jobs
import pve

FIRST = 10.0            # 콘솔이 뜨고 이만큼 뒤에 첫 바퀴 (기동 중에는 건드리지 않는다)
EVERY = 300.0           # 그 뒤 주기
MAX_TRIES = 3           # 한 단계를 이만큼 시도하고 그만둔다 — 안 그러면 영원히 돈다

STEPS = ("mgmt-bridge", "mgmt-net", "fw-template")
LABEL = {"mgmt-bridge": "관리망 브리지", "mgmt-net": "이 서버를 관리망에 연결",
         "fw-template": "방화벽 템플릿"}
# 막힌 단계에 남길 버튼. 없는 단계는 손으로도 할 것이 없다는 뜻이다.
BUTTON = {"mgmt-bridge": "setup-mgmt", "mgmt-net": "setup-mgmt-net", "fw-template": "setup-fw"}

_done: dict = {}        # 단계 -> 끝낸 시각
_blocked: dict = {}     # 단계 -> 왜 못 했는가
# 앞 단계가 안 끝나서 못 한 것. 사유는 보여 주되 **버튼은 주지 않는다** —
# 눌러 봐야 같은 이유로 실패한다. 앞 단계를 고치면 이쪽은 저절로 풀린다.
_waiting: set = set()
_tries: dict = {}
_running = False
_ran_at = ""

ready_mgmt = None


def _log(msg):
    print(f"[setup-auto] {msg}", file=sys.stderr)


def status():
    """[설치] 화면이 그대로 보여 준다."""
    return {
        "running": _running, "ran_at": _ran_at,
        "steps": [{"id": s, "label": LABEL[s], "done": _done.get(s),
                   "blocked": _blocked.get(s), "waiting": s in _waiting,
                   "action": BUTTON[s]}
                  for s in STEPS],
        # 화면이 버튼을 다는 것들. 순서는 절차 순서 그대로다.
        "blocked": {s: _blocked[s] for s in STEPS
                    if _blocked.get(s) and s not in _waiting},
    }


def _mark(step, ok, why="", button=True, tried=False):
    """단계 하나의 결과를 적는다.

    두 가지를 따로 적는다. 섞으면 둘 다 틀린다.
      button — 사람이 지금 누를 수 있는 일인가. 앞 단계를 기다리는 중이거나
               root 헬퍼가 없어서 못 하는 것은 눌러 봐야 같은 이유로 실패한다.
      tried  — **실제로 돌려 보고** 실패했는가. 돌려 보지도 않은 것을 세면,
               잠깐 막혔던 사유가 풀린 뒤에도 자동 진행이 영영 안 돈다.
    """
    _waiting.discard(step)
    if ok:
        _done[step] = time.strftime("%Y-%m-%d %H:%M:%S")
        _blocked.pop(step, None)
        _tries.pop(step, None)
        return
    _blocked[step] = why
    if not button:
        _waiting.add(step)
    if tried:
        _tries[step] = _tries.get(step, 0) + 1


def _spent(step):
    """이 단계를 이미 충분히 시도했는가. 사유가 안 풀리는데 계속 두드리지 않는다."""
    return _tries.get(step, 0) >= MAX_TRIES


# ------------------------------------------------------------------ 작업 큐 단계
async def _run(runner, step, action, why_busy="다른 설치 작업이 도는 중이다"):
    """설치 작업 하나를 걸고 끝날 때까지 기다린다."""
    try:
        job = await runner.submit(jobs.SETUP_LAB, action, "m11", None)
    except jobs.NotReady as e:
        _mark(step, False, getattr(e, "message", None) or str(e), tried=True)
        return False
    except (RuntimeError, ValueError) as e:                 # 잠김 · 잘못된 요청
        _mark(step, False, f"{why_busy} ({e})", tried=True)
        return False
    while job.status in ("queued", "running"):
        await asyncio.sleep(1.0)
    if job.status == "ok":
        _mark(step, True)
        return True
    _mark(step, False, f"작업이 실패했다 (종료 코드 {job.rc})", tried=True)
    _log(f"{action} 실패 (rc={job.rc})")
    return False


# ------------------------------------------------------------------ 한 바퀴
async def once(runner):
    """모자란 것만 채운다. 이미 되어 있는 것은 건드리지 않는다."""
    global _running, _ran_at
    _running = True
    _ran_at = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        await asyncio.to_thread(_close_jump)
        if not pve.confirmed():
            for s in STEPS:
                _mark(s, False, "Proxmox 연결이 아직 확인되지 않았다", button=False)
        else:
            await _step_mgmt(runner)
            await _step_fw(runner)
    finally:
        _running = False


def _close_jump():
    """이 서버를 거쳐 장비로 들어가던 SSH 계정을 닫는다. 장비에는 브라우저 터미널로만 들어간다.

    그 계정은 root 소유 프로그램만 고칠 수 있다. 등록된 키가 없으면 전부 회수한다.
    """
    tool = "/usr/local/sbin/lab-access-apply"
    if db.get_setting("jump.closed") or not Path(tool).exists():
        return
    r = subprocess.run(["sudo", "-n", tool], capture_output=True, text=True, timeout=60)
    if r.returncode == 0:
        db.set_setting("jump.closed", "1")
        _log("장비로 들어가던 SSH 계정을 닫았다")
    else:
        _log(f"SSH 계정을 닫지 못했다: {(r.stderr or r.stdout).strip()[:200]}")


async def _step_mgmt(runner):
    try:
        pf = await asyncio.to_thread(pve.preflight, 1)
    except Exception as e:                                  # noqa: BLE001
        _mark("mgmt-bridge", False, f"Proxmox 를 읽지 못했다: {type(e).__name__}")
        return
    by = {c["id"]: c for c in pf.get("checks", [])}
    bridge = by.get("mgmt-bridge", {})
    pending = by.get("pending", {})

    if bridge.get("status") == "ok":
        _mark("mgmt-bridge", True)
    elif pending.get("status") == "warn":
        # 여기서 멈추는 것이 이 파일의 핵심이다. 위 머리말 참고.
        _mark("mgmt-bridge", False,
              "Proxmox 호스트에 적용되지 않은 네트워크 변경이 남아 있다 — "
              "브리지를 만들면 그 변경까지 함께 적용된다. "
              "Proxmox 화면에서 먼저 정리한 뒤 아래 버튼으로 만들 것")
    elif "이미 다른 용도" in (bridge.get("detail") or ""):
        # 이름이 남의 것과 겹친다. 콘솔이 정할 수 없다 — 사람이 이름을 바꿔야 한다.
        _mark("mgmt-bridge", False, bridge.get("detail") or "브리지 이름이 겹친다")
    elif not _spent("mgmt-bridge"):
        await _run(runner, "mgmt-bridge", "setup-mgmt")

    # 브리지가 있어야 이 서버를 붙일 수 있다.
    if not _done.get("mgmt-bridge"):
        _mark("mgmt-net", False, "관리망 브리지가 먼저다", button=False)
        return
    if pve.mgmt_attached():
        _mark("mgmt-net", True)
    elif ready_mgmt and not ready_mgmt():
        _mark("mgmt-net", False, "콘솔이 netplan 을 직접 쓸 수 없다 — "
              "./install.sh --no-apt 를 한 번 실행할 것", button=False)
    elif not _spent("mgmt-net"):
        await _run(runner, "mgmt-net", "setup-mgmt-net")


async def _step_fw(runner):
    if not _done.get("mgmt-net"):
        _mark("fw-template", False, "이 서버를 관리망에 연결하는 것이 먼저다", button=False)
        return
    have = await asyncio.to_thread(pve.firewall_template)
    if have:
        _mark("fw-template", True)
    elif have is None:
        _mark("fw-template", False, "Proxmox 를 읽지 못했다", button=False)
    elif not _spent("fw-template"):
        await _run(runner, "fw-template", "setup-fw")


async def worker(runner):
    await asyncio.sleep(FIRST)
    while True:
        try:
            await once(runner)
        except asyncio.CancelledError:
            raise
        except Exception as e:                              # noqa: BLE001
            _log(f"예상 못한 오류(무시하고 계속): {e}")
        await asyncio.sleep(EVERY)
