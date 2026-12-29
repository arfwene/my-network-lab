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


def repair():
    """앞뒤가 안 맞는 랩 상태를 바로잡는다. 콘솔이 뜰 때 한 번 부른다.

    **주인도 VM 도 없는 랩이 단계를 갖고 있을 수 없다.** 그런 파일이 남아
    있으면 다음에 그 랩을 빌리는 사람이 남의 단계와 「적용됨」 카드를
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
            #   남겨 두면 다음에 빌리는 사람이 **남의 단계에서 시작한다.**
            keep = st["last_job"]
            st = fresh(lab_id)
            st["provisioned"] = False
            st["last_job"] = keep
    return save(lab_id, st)

