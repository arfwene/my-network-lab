#!/usr/bin/env python3
"""
이미 사라진 VM 을 terraform 기록에서 뺀다 — 랩을 지우기 직전에 한 번.

usage:  python3 tools/prune-state.py --lab 1

왜 필요한가
  지우는 도중에 콘솔이 다시 뜨면 VM 은 지워졌는데 tfstate 에는 남을 수 있다.
  provider 는 없는 VM 을 지우라는 말을 오류로 끝내므로, 그대로 두면 다시 시도해도
  매번 같은 자리에서 멈춘다.

  Proxmox 가 "그 VM 의 설정 파일이 없다" 고 답한 것만 뺀다. 연결 실패나 권한 부족으로
  알 수 없을 때는 그대로 둔다. 있는 VM 을 기록에서 빼면 아무도 지우지 못한다.
"""
import argparse
import json
import subprocess
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "console"))
import jobs     # noqa: E402
import pve      # noqa: E402


def gone(cfg, node, vmid):
    try:
        pve._api(cfg, f"/api2/json/nodes/{node}/qemu/{vmid}/status/current")
    except urllib.error.HTTPError as e:
        said = f"{e.reason} {e.read().decode('utf-8', 'replace')}"
        return e.code == 500 and f"/{vmid}.conf' does not exist" in said
    except Exception:                                       # noqa: BLE001
        return False
    return False


def main(lab):
    env = jobs.tf_env(lab)
    state = env / "terraform.tfstate"
    if not state.exists():
        return
    cfg, lost = pve.config(), []
    for r in json.loads(state.read_text(encoding="utf-8")).get("resources", []):
        if r["mode"] != "managed" or r["type"] != "proxmox_virtual_environment_vm":
            continue
        for i in r["instances"]:
            a = i["attributes"]
            if gone(cfg, a["node_name"], a["vm_id"]):
                key = f"[{json.dumps(i['index_key'])}]" if "index_key" in i else ""
                mod = f"{r['module']}." if r.get("module") else ""
                lost.append(f"{mod}{r['type']}.{r['name']}{key}")
    if lost:
        print(f"이미 사라진 VM {len(lost)}대를 기록에서 뺀다", flush=True)
        sys.exit(subprocess.run([jobs.TF, "state", "rm", "-lock-timeout=30s", *lost], cwd=env).returncode)
    print("기록과 Proxmox 의 VM 이 맞는다")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="사라진 VM 을 terraform 기록에서 뺀다")
    ap.add_argument("--lab", type=int, required=True)
    main(ap.parse_args().lab)
