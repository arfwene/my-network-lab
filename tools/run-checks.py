#!/usr/bin/env python3
"""
단원 검사 실행기 — "설정이 들어갔는가 / 의도한 대로 통신이 되는가" 를 확인한다.

  python3 tools/run-checks.py --lab 1 --module m01

동작
  1) modules/<dir>/assessment.yml 의 checks 를 읽는다 (주소는 Jinja 로 치환)
  2) 호스트별로 묶어 플레이북을 만든다
  3) 각 검사는 결과를 **컨트롤러의 JSON 파일로 직접 쓴다**
     (ansible 표준 출력 파싱은 형식이 바뀌면 깨진다)
  4) 판정 후 결과를 var/state/checks-lab<N>-<module>.json 으로 남긴다
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import yaml
from pathlib import Path
from jinja2 import Template

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labdesign as L

ANSIBLE = L.ROOT / "infra/ansible"


def _bin(name):
    cand = Path(sys.executable).parent / name
    return str(cand) if cand.exists() else name


def module_dir(module_id):
    for d in sorted((L.ROOT / "modules").iterdir()):
        f = d / "meta.yml"
        if d.is_dir() and f.exists():
            if yaml.safe_load(f.read_text(encoding="utf-8"))["id"] == module_id:
                return d
    raise SystemExit(f"없는 단원: {module_id}")


def _read_spec(module_id):
    d = module_dir(module_id)
    meta = yaml.safe_load((d / "meta.yml").read_text(encoding="utf-8"))
    f = d / "assessment.yml"
    spec = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    return meta, spec


def _included(module_id, block):
    """앞 단원의 검사를 그대로 가져온다.

    마무리 단원(M11)이 "앞 단원 전체를 한 번에" 확인하는 방식이다.
    검사를 복사해 두면 원본이 고쳐졌을 때 M11 만 낡아 버리므로 참조로 가져온다.

      · id 는 `<출처>.<원래 id>` 로 바꾼다 — 단원이 다르면 같은 id 가 있을 수 있다
        (m03·m04 의 cross-site-http)
      · 제목 앞에 출처를 붙인다. 모아 놓고 보면 **어느 계층이 깨졌는지**가 바로 보여야 한다
      · 가져온 단원의 include 는 따라가지 않는다 (한 단계만) — 순환을 만들 여지를 없앤다
    """
    out = []
    for inc in block.get("include") or []:
        src = inc["from"]
        items = ((_read_spec(src)[1].get("checks") or {}).get("items")) or []
        have = {c["id"] for c in items}
        only = inc.get("only")
        drop = set(inc.get("exclude") or [])
        # 오타를 조용히 넘기지 않는다. 검사 하나가 소리 없이 빠지는 것이 가장 나쁘다 —
        # 검증은 그대로 돌아가고 아무도 빠진 줄 모른다.
        for wid in list(only or []) + sorted(drop):
            if wid not in have:
                raise SystemExit(f"{module_id}: {src} 에 '{wid}' 검사가 없다")
        for c in items:
            if only is not None and c["id"] not in only:
                continue
            if c["id"] in drop:
                continue
            c = dict(c)
            c["id"] = f"{src}.{c['id']}"
            c["title"] = f"{L.module_name(src)} · {c['title']}"
            c["see_module"] = src
            out.append(c)
    return out


def load_checks(module_id, lab_id):
    meta, spec = _read_spec(module_id)
    block = spec.get("checks") or {}
    items = _included(module_id, block) + (block.get("items") or [])
    # id 가 겹치면 결과 파일 이름이 겹쳐 한쪽이 조용히 사라진다. 앞의 것을 남긴다.
    seen, uniq = set(), []
    for c in items:
        if c["id"] in seen:
            continue
        seen.add(c["id"])
        uniq.append(c)
    items = uniq
    if not items:
        return meta, []
    # 가져온 검사도 **이 단원의 단계**로 치환한다.
    # 원래 단계로 치환하면 그때 아직 살아 있지 않던 인터페이스가 빠져 주소를 못 찾는다.
    ctx = L.doc_context(lab_id, meta["stage"])
    out = []
    for it in items:
        c = dict(it)
        # 판정에 쓰이는 문자열은 전부 같은 규칙으로 치환한다.
        # 하나라도 빠지면 그 항목만 조용히 `{{ ... }}` 리터럴과 비교하게 된다.
        for k in ("run", "expect", "expect_regex", "hint", "title"):
            if isinstance(c.get(k), str):
                c[k] = Template(c[k]).render(**ctx)
        for k in ("expect_all", "expect_none"):
            if c.get(k):
                c[k] = [Template(x).render(**ctx) for x in c[k]]
        out.append(c)
    return meta, out


def build_playbook(checks, result_dir):
    by_host = {}
    for c in checks:
        by_host.setdefault(c["host"], []).append(c)
    plays = []
    for host, items in by_host.items():
        tasks = []
        # 방화벽은 FreeBSD 라 bash 가 없다.
        role = next(n["role"] for n in L.TOPO["nodes"] if n["name"] == host)
        shell = "/bin/sh" if role == "edge" else "/bin/bash"
        for c in items:
            tasks.append({
                "name": f"run::{c['id']}",
                "ansible.builtin.shell": c["run"],
                "args": {"executable": shell},
                # 검사는 대부분 읽기 전용이다. root 가 필요한 검사만 become: true 를 적는다.
                "become": bool(c.get("become", False)),
                "register": "chk",
                "ignore_errors": True,
                "changed_when": False,
            })
            tasks.append({
                "name": f"save::{c['id']}",
                "ansible.builtin.copy": {
                    "content": ("{{ {'id': '%s', 'rc': chk.rc | default(-1), "
                                "'stdout': chk.stdout | default(''), "
                                "'stderr': chk.stderr | default('')} | to_nice_json }}"
                                % c["id"]),
                    "dest": f"{result_dir}/{c['id']}.json",
                },
                "delegate_to": "localhost",
                "become": False,
            })
        plays.append({"hosts": host, "gather_facts": False, "become": False, "tasks": tasks})
    return plays


def evaluate(c, raw):
    """검사 하나의 통과 여부와 이유. 이유는 교육생이 읽는다."""
    if raw is None:
        return False, "장비에 접속하지 못했습니다. 랩이 켜져 있는지 확인해 주세요."
    out = (raw.get("stdout") or "").strip()
    seen = f"실제 결과: {out[:120]}" if out else "실제로는 아무것도 나오지 않았습니다."
    rc = raw.get("rc", -1)
    if rc != c.get("expect_rc", 0):
        why = (raw.get("stderr") or "").strip()[:120]
        return False, f"확인 명령이 실패했습니다 (종료 코드 {rc})." + (f" {why}" if why else "")
    for w in ([c["expect"]] if "expect" in c else []) + list(c.get("expect_all") or []):
        if w not in out:
            return False, f"결과에 '{w}' 이(가) 보여야 합니다. {seen}"
    for w in c.get("expect_none") or []:
        if w in out:
            return False, f"결과에 '{w}' 이(가) 없어야 합니다. {seen}"
    if c.get("expect_regex") and not re.search(c["expect_regex"], out):
        return False, f"결과가 목표와 다릅니다. {seen}"
    return True, "통과"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lab", type=int, default=1)
    ap.add_argument("--module", required=True)
    ap.add_argument("--out")
    ap.add_argument("--inventory", help="기본: infra/ansible/inventory/lab<N>")
    args = ap.parse_args()

    meta, checks = load_checks(args.module, args.lab)
    out_path = Path(args.out) if args.out else \
        L.ROOT / f"var/state/checks-lab{args.lab}-{args.module}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    result = {"lab_id": args.lab, "module_id": args.module, "stage": meta["stage"],
              "total": len(checks), "ok": 0, "passed": False, "items": []}

    if not checks:
        result["passed"] = True
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("검사 항목이 없다 — 통과 처리")
        return 0

    work = L.ROOT / f"var/tmp/checks-lab{args.lab}-{args.module}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    pb = work / "checks.yml"
    pb.write_text(yaml.safe_dump(build_playbook(checks, str(work)),
                                 allow_unicode=True, sort_keys=False), encoding="utf-8")

    print(f"검사 {len(checks)}개 실행 (lab{args.lab} · {args.module})")
    inv = args.inventory or f"inventory/lab{args.lab}"
    subprocess.run([_bin("ansible-playbook"), "-i", inv, str(pb)], cwd=str(ANSIBLE))

    for c in checks:
        f = work / f"{c['id']}.json"
        raw = None
        if f.exists():
            try:
                raw = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                raw = None
        ok, reason = evaluate(c, raw)
        result["ok"] += 1 if ok else 0
        result["items"].append({
            "id": c["id"], "title": c["title"], "kind": c.get("kind", "state"),
            "host": c["host"], "ok": ok, "reason": reason,
            "run": c["run"], "stdout": (raw or {}).get("stdout", "")[:600],
            "hint": c.get("hint", ""),
        })

    result["passed"] = result["ok"] == result["total"]
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    for it in result["items"]:
        print(f"  [{'PASS' if it['ok'] else 'FAIL'}] {it['title']}")
        if not it["ok"]:
            print(f"         {it['reason']}")
            if it["hint"]:
                print(f"         힌트: {it['hint'].strip().splitlines()[0]}")
    print(f"\n{result['ok']}/{result['total']} 통과 → {'합격' if result['passed'] else '불합격'}")
    print(f"결과: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
