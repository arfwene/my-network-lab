"""실습 랩. 실습을 시작할 때 만들고, 끝내거나 시간이 다 되면 지운다.

장비는 그 코스에 필요한 것만 켜 둔다. 다른 코스로 옮기면 필요 없어진 장비를 끄고, 없는 것만 새로 만든다.

관리자와 교육생이 같은 방법으로 쓴다. 비어 있는 랩 번호를 콘솔이 골라
빌려주고(`leases` 표), 쓰는 사람은 번호를 볼 일이 없다.

  creating  만드는 중 · 단원에 맞추는 중
  ready     쓰는 중
  failed    만들지 못했다. 다시 시작하거나 시간이 지나면 지운다
  deleting  지우는 중. 다 지워야 번호가 다시 빈다
"""
import asyncio
import sys
import time
from datetime import datetime

import catalog
import db
import docs
import fw
import jobs
import labdesign as L
import pve
import state
import term

HOURS = float((L.SITE.get("console", {}).get("temp_lab") or {}).get("hours", 4))
WARN_MIN = 30                   # 이만큼 남으면 화면이 알리고 연장할 수 있다
FAILED_KEEP = 30 * 60           # 실패한 랩을 남겨 두는 시간
SPARE_MB = 2048                 # 랩을 만든 뒤에도 Proxmox 에 남겨 둘 메모리
SCAN = 300                      # 주인 없는 랩을 찾아보는 간격
RETRY = 120                     # 지우기에 실패했을 때 다시 해 보는 간격

_pick = asyncio.Lock()
_task: dict = {}                # 랩 번호 -> 지금 도는 일
_step: dict = {}                # 랩 번호 -> 준비하는 단계 (화면에 보여 줄 것)
_later: dict = {}               # 랩 번호 -> 이 시각까지는 다시 지우지 않는다
_left: list = []                # 빌린 사람이 없는데 VM 이 남아 있는 랩
_left_at = 0.0


class Busy(RuntimeError):
    """빌려줄 랩이 없거나 지금은 할 수 없다. 문장을 그대로 화면에 보여 준다."""


def _log(msg):
    print(f"[labs] {msg}", file=sys.stderr)


def slots():
    lo, _ = L.SITE["labs"]["id_range"]
    return range(lo, L.SITE["labs"]["default_count"] + 1)


def course_stage(module):
    """이 단원이 든 코스를 끝까지 하는 데 필요한 장비의 범위. 그만큼만 켜 둔다."""
    out = module["stage"]
    for m in (catalog.course_of(module["id"]) or {"modules": []})["modules"]:
        out = L.reach_add(out, docs.get(m)["stage"])
    return out


async def _free():
    """비어 있는 랩 번호. 없으면 None."""
    used = {x["lab_id"] for x in db.leases()}
    for n in slots():
        if n in used or n in _task:
            continue
        have = await asyncio.to_thread(pve.vm_count, n)
        if have is None:
            raise Busy("Proxmox 에 연결할 수 없어 실습 환경을 만들지 못했습니다. 교육 담당자에게 알려 주세요")
        if have == 0:               # 주인 없는 랩은 관리자가 지울 때까지 그대로 둔다
            return n
    return None


def _want(stage):
    return {n["name"] for n in L.TOPO["nodes"] if L.reach_has(stage, n["stage"])}


async def _room(stage, lab=None):
    """새로 켤 장비의 메모리가 Proxmox 에 남아 있는가. 같은 호스트에 회사 VM 이 함께 돈다.

    코스를 옮길 때는 앞 코스의 장비를 먼저 끄므로 그만큼은 돌려받는 것으로 센다.
    """
    want, on = _want(stage), set()
    if lab:
        try:
            on = {n for n, up in (await asyncio.to_thread(pve.lab_vms, lab)).items() if up}
        except Exception:                           # noqa: BLE001
            pass                                    # 모르면 모두 새로 켜는 것으로 센다
    mem = {n["name"]: L.node_config(1, n)["memory"] for n in L.TOPO["nodes"]}
    need = sum(mem[n] for n in want - on) - sum(mem[n] for n in on - want)
    free = await asyncio.to_thread(pve.free_mb)
    if need > 0 and free is not None and free < need + SPARE_MB:
        raise Busy("서버 메모리가 모자라 실습 환경을 더 만들 수 없습니다. 교육 담당자에게 알려 주세요")


async def _firewall(stage, have=""):
    """방화벽이 필요한 코스인데 그 템플릿이 아직 없으면 여기서 멈춘다."""
    at = next(n["stage"] for n in L.TOPO["nodes"] if n["name"] == fw.NODE)
    if L.reach_has(stage, at) and not L.reach_has(have, at) \
            and await asyncio.to_thread(pve.firewall_template) is False:
        raise Busy("방화벽 이미지가 아직 준비되지 않아 이 코스를 시작할 수 없습니다. 교육 담당자에게 알려 주세요")


async def start(runner, user, module):
    """실습을 시작하거나, 이미 있으면 이 단원의 시작 상태로 맞춘다."""
    async with _pick:
        now, need = time.time(), course_stage(module)
        le = db.lease_of(user["username"])
        if le:
            if le["status"] == "creating":
                raise Busy("이미 준비하고 있습니다. 잠시만 기다려 주세요")
            if le["lab_id"] in _task or runner.busy(le["lab_id"]):
                raise Busy("랩에서 다른 작업이 돌고 있습니다. 끝난 뒤 다시 눌러 주세요")
            await _firewall(need, le["built"])
            await _room(need, le["lab_id"])
            db.set_lease(le["lab_id"], status="creating", module=module["id"], note="",
                         vms=need,
                         expires_at=max(le["expires_at"], now + 3600))
            lab = le["lab_id"]
        else:
            lab = await _free()
            if lab is None:
                ends = [x["expires_at"] for x in db.leases() if x["status"] == "ready"]
                when = f" 가장 먼저 비는 시각은 {datetime.fromtimestamp(min(ends)):%H:%M} 입니다" if ends else ""
                raise Busy("지금은 실습 자리가 모두 찼습니다." + when)
            await _firewall(need)
            await _room(need)
            db.add_lease(lab, user["username"], module["id"], need, now, now + HOURS * 3600)
        _spawn(lab, _provision(runner, lab))


def _spawn(lab, coro):
    t = asyncio.create_task(coro)
    _task[lab] = t

    def done(_t):
        _task.pop(lab, None)
        _step.pop(lab, None)
        if not _t.cancelled() and _t.exception():
            _log(f"lab{lab}: {_t.exception()!r}")
    t.add_done_callback(done)


async def _job(runner, lab, action, stage, user, **kw):
    """작업 하나를 걸고 끝날 때까지 기다린다. 성공했는가를 돌려준다."""
    for _ in range(200):
        try:
            j = await runner.submit(lab, action, stage, user, on_done=lambda j: state.record(
                j.lab_id, j.action, j.stage, j.status == "ok", j.id), **kw)
            break
        except jobs.NotReady:
            raise
        except RuntimeError:                        # 연결 확인 같은 짧은 일이 끼어 있다
            await asyncio.sleep(3)
    else:
        return False
    while j.status in ("queued", "running"):
        await asyncio.sleep(0.5)
    if j.status != "ok":                            # 화면에는 쉬운 말만 나온다. 원인은 서버 기록에 남긴다
        bad = [x for x in j.lines if x.startswith(("fatal:", "failed:", "Error:", "│ Error", "!!"))]
        for x in bad[:6] or j.lines[-3:]:
            _log(f"lab{lab} {action}: {x[:600]}")
    return j.status == "ok"


async def _differs(lab, stage):
    """켜고 끌 장비가 있는가. 지금 켜진 것과 이 코스에 필요한 것이 다르면 그렇다."""
    if L.built_nodes(lab) != _want(stage):
        return True
    try:
        now = await asyncio.to_thread(pve.lab_vms, lab)
    except Exception:                               # noqa: BLE001
        return False                                # 이어지는 작업이 연결부터 확인한다
    return {n for n, up in now.items() if up} != _want(stage)


async def _provision(runner, lab):
    le = db.lease(lab)
    module, first = docs.get(le["module"]), not le["ready_at"]
    why = ""
    try:
        # 만들어 둔 장비는 지우지 않는다. 이 코스에 필요 없는 것은 꺼 두었다가 돌아오면 다시 켠다.
        term.close_where(lab_id=lab, keep=_want(le["vms"]))
        made, stage, who = L.reach_add(le["built"], le["vms"]), module["stage"], le["username"]
        if made != le["built"]:
            _step[lab] = "make"
            if await _job(runner, lab, "deploy", stage, who, vms=made, on=le["vms"]):
                db.set_lease(lab, built=made)
            else:
                why = "가상 장비를 만들지 못했습니다"
        elif await _differs(lab, le["vms"]):
            _step[lab] = "power"
            if not await _job(runner, lab, "power", stage, who, vms=made, on=le["vms"]):
                why = "가상 장비를 켜지 못했습니다"
        _step[lab] = "config"
        if not why and (db.lease(lab) or {}).get("status") == "creating" \
                and not await _job(runner, lab, "reset", module["stage"], le["username"], module=module["id"]):
            why = "장비에 설정을 올리지 못했습니다"
    except jobs.NotReady as e:
        why = e.message
    if (db.lease(lab) or {}).get("status") != "creating":
        return                                      # 기다리는 사이 [실습 끝내기] 를 눌렀다
    now = time.time()
    if why:
        _log(f"lab{lab} ({le['username']}): {why}")
        db.set_lease(lab, status="failed", note=why,
                     **({"expires_at": now + FAILED_KEEP} if first else {}))
        return
    # 시간은 쓸 수 있게 된 때부터 센다.
    db.set_lease(lab, status="ready", note="",
                 **({"ready_at": now, "expires_at": now + HOURS * 3600} if first else {}))


def extend(user):
    le = db.lease_of(user["username"])
    if not le or le["status"] != "ready":
        raise Busy("연장할 실습이 없습니다")
    db.set_lease(le["lab_id"], expires_at=time.time() + HOURS * 3600)


def end(username=None, lab_id=None):
    """지우도록 표시한다. 실제로 지우는 것은 watch 가 한다."""
    le = db.lease(lab_id) if lab_id else db.lease_of(username)
    if le and le["status"] != "deleting":
        db.set_lease(le["lab_id"], status="deleting", note="")
        term.close_where(lab_id=le["lab_id"])


def leftovers():
    """빌린 사람이 없는데 VM 이 남아 있는 랩 번호."""
    return list(_left)


async def _scan():
    global _left_at
    _left_at = time.time()
    out = []
    for n in slots():
        if n in _task or db.lease(n):
            continue
        if await asyncio.to_thread(pve.vm_count, n) and n not in _task and not db.lease(n):
            out.append(n)
    _left[:] = out


def clear(lab_id):
    """주인 없는 랩을 지운다."""
    if lab_id in _left and not db.lease(lab_id):
        now = time.time()
        db.add_lease(lab_id, "", "", L.STAGES[-1], now, now, status="deleting")
        _left.remove(lab_id)


async def _destroy(runner, lab):
    le = db.lease(lab)
    term.close_where(lab_id=lab)
    try:
        ok = await _job(runner, lab, "destroy", L.STAGES[0], le["username"])
        why = "" if ok else "Proxmox 에서 랩을 지우지 못했습니다"
    except jobs.NotReady as e:
        ok, why = False, e.message
    if not ok:
        _later[lab] = time.time() + RETRY
        db.set_lease(lab, note=why)
        _log(f"lab{lab} 삭제 실패, {RETRY}초 뒤 다시: {why}")
        return
    fw.forget(lab)
    L.built_file(lab).unlink(missing_ok=True)
    db.drop_lease(lab)
    state.save(lab, {**state.fresh(lab), "provisioned": False})


async def tick(runner):
    now = time.time()
    if now - _left_at > SCAN:
        await _scan()
    for le in db.leases():
        lab = le["lab_id"]
        if le["status"] != "deleting" and le["expires_at"] <= now and lab not in _task:
            end(lab_id=lab)
            le = db.lease(lab)
        if lab in _task or runner.busy(lab):
            continue
        if le["status"] == "deleting" and _later.get(lab, 0) <= now:
            _spawn(lab, _destroy(runner, lab))
        elif le["status"] == "creating":            # 만드는 도중에 콘솔이 다시 떴다. 이어서 만든다
            _spawn(lab, _provision(runner, lab))


async def watch(runner):
    while True:
        try:
            await tick(runner)
        except Exception as e:                      # noqa: BLE001
            _log(f"{type(e).__name__}: {e}")
        await asyncio.sleep(5)


def view(runner, user):
    """화면이 물어보는 랩 상태."""
    le = db.lease_of(user["username"])
    lab_id = le["lab_id"] if le else None
    out = {"lab": lab_id, "status": "none", "nodes": [], "stage": None,
           "hours": HOURS, "warn": WARN_MIN}
    if not le:
        return out
    st = state.load(lab_id)
    out["stage"] = st.get("stage")
    nodes = [n["name"] for n in L.TOPO["nodes"] if n["name"] in L.built_nodes(lab_id)]
    out.update(status=le["status"], note=le["note"], module=le["module"],
               left=max(0, round(le["expires_at"] - time.time())))
    if le["status"] == "ready" or le["ready_at"]:
        out["nodes"] = nodes
    # 방화벽 화면은 방화벽을 쓰는 단계에서만 연다. 그 전에는 켜져 있어도 비어 있다.
    at = next(n["stage"] for n in L.TOPO["nodes"] if n["name"] == fw.NODE)
    out["fw"] = le["status"] == "ready" and fw.NODE in nodes and st.get("stage") in L.ALL_STAGES and L.stage_le(at, st["stage"])
    if le["status"] == "creating":
        j = runner.jobs.get(runner.active.get(lab_id))
        out["step"] = _step.get(lab_id) or ("config" if L.reach_add(le["built"], le["vms"]) == le["built"] else "make")
        if j and j.action == "deploy":
            out["pct"] = j.pct()
    return out
