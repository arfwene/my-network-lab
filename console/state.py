"""랩별 진행 상태 — 어느 단계까지 적용했고, 무엇이 검증을 통과했는가."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import labdesign as L

# dist/ 는 make clean 대상이다. 진행 상태는 재생성할 수 없으므로 var/ 에 둔다.
DIR = L.ROOT / "var/state"


def _path(lab_id):
    DIR.mkdir(parents=True, exist_ok=True)
    try:
        DIR.parent.chmod(0o700)      # var/ 는 계정 DB 도 들어 있다
    except OSError:
        pass
    return DIR / f"lab{lab_id}.json"


def fresh(lab_id):
    """아무것도 하지 않은 랩의 상태. 랩을 지우면 여기로 되돌린다."""
    return {"lab_id": lab_id, "stage": None, "applied": [], "verified": [],
            "last_job": None, "provisioned": None}


def owner(lab_id):
    """이 랩을 쓰는 교육생의 이름. 아무도 없으면 None.

    db 를 여기서 늦게 부른다 — state 는 파일만 다루는 모듈이고, 계정 표는
    콘솔이 뜬 뒤에야 준비된다.
    """
    import db                                          # noqa: PLC0415
    try:
        return db.lab_owner(lab_id)
    except Exception:
        # 물어볼 수 없으면 **있다고 본다.** 틀렸을 때 잃는 것이 훨씬 크다.
        return "?"


def load(lab_id):
    p = _path(lab_id)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return fresh(lab_id)


def save(lab_id, st):
    _path(lab_id).write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    return st


def provisioned(lab_id):
    """이 랩의 VM 이 만들어져 있는가 — **마지막으로 알고 있는 값.**

    진실은 Proxmox 에 있다 (pve.lab_vms). 그런데 그건 API 왕복이라 요청마다
    물을 수 없다. 그래서 배포·삭제가 끝날 때 여기에 적어 두고, 화면 관문은
    이 값을 본다. 마법사는 들어갈 때 Proxmox 에 다시 물어 이 값을 고친다.

    None 은 '아니다' 가 아니라 '아직 모른다' 다 — 이 기능이 생기기 전에
    만들어진 랩이 그렇다. 모르면 한 번 물어보게 둔다.
    """
    return load(lab_id).get("provisioned")


def set_provisioned(lab_id, ok):
    st = load(lab_id)
    if st.get("provisioned") is bool(ok):
        return st                      # 바뀐 게 없으면 파일을 건드리지 않는다
    st["provisioned"] = bool(ok)
    return save(lab_id, st)


def stage_gap(lab_id, module_stage):
    """이 모듈을 하려면 랩이 어느 단계여야 하는가 — 지금 상태와 비교한다.

    설정은 누적이다(m4 를 적용하면 m1~m4 가 다 들어간다). 그래서 "적용 목록에
    있는가"가 아니라 "지금 단계가 어디까지 왔는가"로 본다.

      behind — 랩이 모자란다. [이 모듈 적용] 을 누르면 그 단계까지 올라간다.
      ok     — 맞다.
      ahead  — 랩이 앞서 있다. 되돌려야 실습 결과가 교재와 맞는다.

    site.yml 만 다시 올리는 것으로는 뒤로 갈 수 없다. node_active 가 거짓인 노드는
    역할이 통째로 건너뛰어지는데, 건너뛴다는 것은 "되돌린다"가 아니라 "손대지 않는다"라서
    netplan 만 되돌아가고 FRR·nftables 는 앞 단계 그대로 남는다. 그래서 [이 모듈 적용]
    버튼은 site.yml 이 아니라 reset.yml 을 부른다 (흔적을 지운 뒤 site.yml 을 import 한다).
    """
    now = load(lab_id).get("stage")
    if module_stage not in L.STAGES:
        return {"dir": "ok", "now": now, "need": module_stage}
    if now not in L.STAGES:
        return {"dir": "behind", "now": None, "need": module_stage}
    i, j = L.STAGES.index(now), L.STAGES.index(module_stage)
    return {"dir": "ok" if i == j else ("behind" if i < j else "ahead"),
            "now": now, "need": module_stage}


def repair():
    """앞뒤가 안 맞는 랩 상태를 바로잡는다. 콘솔이 뜰 때 한 번 부른다.

    **주인도 VM 도 없는 랩이 단계를 갖고 있을 수 없다.** 그런 파일이 남아
    있으면 다음에 그 랩을 배정받는 사람이 남의 단계와 「적용됨」 카드를
    물려받는다. 지울 때 함께 되돌리지만, 계정을 지우는 것처럼 **나중에**
    주인이 없어지는 길도 있어서 여기서 한 번 더 훑는다.

    VM 이 살아 있는 랩(provisioned)과 주인이 있는 랩은 건드리지 않는다.
    고칠 것이 없으면 아무 파일도 건드리지 않는다.
    """
    fixed = []
    if not DIR.exists():
        return fixed
    for f in sorted(DIR.glob("lab*.json")):
        try:
            st = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if st.get("provisioned") is not False:
            continue
        if not (st.get("stage") or st.get("applied") or st.get("verified")):
            continue
        lab_id = st.get("lab_id")
        if owner(lab_id):
            continue
        keep = st.get("last_job")
        st = fresh(lab_id)
        st["provisioned"] = False
        st["last_job"] = keep
        save(lab_id, st)
        fixed.append(lab_id)
    return fixed


def record(lab_id, action, stage=None, ok=True, job_id=None):
    st = load(lab_id)
    st["last_job"] = {"action": action, "stage": stage, "ok": ok,
                      "job_id": job_id}
    # 적용과 초기화는 **둘 다** 랩을 그 단계로 만든다 —
    # reset.yml 은 흔적을 지운 뒤 site.yml 을 import 한다.
    # 초기화를 빼놓으면 단계가 올라가지 않아, 실제로는 m4 인 랩을 화면은 계속
    # m1 이라고 말한다 ("아직 이 모듈의 단계가 아니다" 안내가 영원히 안 사라진다).
    if ok and action in ("apply", "reset") and stage:
        st["stage"] = stage
        if stage not in st["applied"]:
            st["applied"].append(stage)
        st["verified"] = [v for v in st["verified"] if v != stage]
    if ok and action == "verify" and stage and stage not in st["verified"]:
        st["verified"].append(stage)
    # 랩이 생겼는지 없어졌는지. 관문이 요청마다 Proxmox 를 두드리지 않도록
    # 여기서 적어 둔다 — 진실은 아니고, 마지막으로 확인한 값이다.
    if ok and action == "deploy":
        st["provisioned"] = True
    if ok and action == "destroy":
        st["provisioned"] = False
        if not owner(lab_id):
            # 주인이 없는 랩만 시작점으로 되돌린다.
            #   [랩 생성] 은 저장된 stage 를 그대로 다시 올린다. 그래서 랩이
            #   망가져 지웠다 다시 만드는 교육생은 있던 자리로 돌아온다 —
            #   여기서 stage 를 지워 버리면 M0 부터 다시 적용해야 한다.
            #   반대로 주인이 없으면 되돌릴 사람도 없다. 남겨 두면 다음에
            #   배정받는 사람이 **남의 단계에서 시작한다.**
            keep = st["last_job"]
            st = fresh(lab_id)
            st["provisioned"] = False
            st["last_job"] = keep
    return save(lab_id, st)


def module_status(lab_id, module):
    """모듈 카드에 표시할 상태."""
    st = load(lab_id)
    stage = module["stage"]
    if stage in st.get("verified", []):
        return "verified"
    if stage in st.get("applied", []) or st.get("stage") == stage:
        return "applied"
    # 모르는 단계가 오면 "아직" 으로 본다.
    #   단계 목록은 **프로세스가 뜰 때** 한 번 읽는다. 단계를 늘리는 배포를 하고
    #   콘솔을 재시작하지 않으면, 저장된 진행에는 있는 단계가 목록에는 없다.
    #   그때 예외를 던지면 대시보드 전체가 500 이 되어 모든 교육생이 막힌다 —
    #   실제로 M5 를 끼워 넣은 배포에서 그렇게 됐다. 카드 하나가 덜 정확한 편이 낫다.
    now = st.get("stage")
    if now in L.STAGES and stage in L.STAGES and L.STAGES.index(now) > L.STAGES.index(stage):
        return "passed"
    return "pending"
