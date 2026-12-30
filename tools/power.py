#!/usr/bin/env python3
"""
이미 만들어 둔 랩의 VM 을 이 코스에 맞게 켜고 끈다.

usage:  python3 tools/power.py --lab 1

  무엇을 켜 둘지는 gen-tfvars.py 가 적어 둔 목록(labdesign.built_nodes)을 따른다.
  끄는 것을 먼저 끝내고 켠다. 그래야 비운 메모리를 새로 켤 장비가 쓴다.
  아직 만들지 않은 장비는 건너뛴다. 그것은 이어서 Terraform 이 만든다.
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "console"))
import labdesign as L   # noqa: E402
import pve              # noqa: E402

GRACE = 30              # 스스로 꺼지기를 기다리는 시간. 넘으면 Proxmox 가 전원을 내린다
LIMIT = 120             # 한 묶음이 끝나기를 기다리는 시간
BATCH = 4               # 한꺼번에 켜는 수. 같은 호스트의 다른 VM 이 느려지지 않게 나눈다


def send(cfg, lab, node, action, **kw):
    vmid = L.node_config(lab, next(n for n in L.TOPO["nodes"] if n["name"] == node))["vmid"]
    pve._api_write(cfg, "POST", f"/api2/json/nodes/{cfg['node']}/qemu/{vmid}/status/{action}", **kw)


def until(lab, nodes, up):
    end = time.time() + LIMIT
    left = set(nodes)
    while time.time() < end:
        now = pve.lab_vms(lab)
        left = {n for n in nodes if n in now and now[n] != up}
        if not left:
            return
        time.sleep(2)
    sys.exit(f"{'켜지지' if up else '꺼지지'} 않은 장비가 있다: {', '.join(sorted(left))}")


def main(lab):
    cfg, want, now = pve.config(), L.built_nodes(lab), pve.lab_vms(lab)
    off = sorted(n for n, up in now.items() if up and n not in want)
    on = sorted(n for n, up in now.items() if not up and n in want)
    if off:
        print(f"끈다: {', '.join(off)}", flush=True)
        for n in off:
            send(cfg, lab, n, "shutdown", timeout=GRACE, forceStop=1)
        until(lab, off, False)
    for i in range(0, len(on), BATCH):
        part = on[i:i + BATCH]
        print(f"켠다: {', '.join(part)}", flush=True)
        for n in part:
            send(cfg, lab, n, "start")
        until(lab, part, True)
    if not off and not on:
        print("켜고 끌 장비가 없다")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="랩의 VM 을 이 코스에 맞게 켜고 끈다")
    ap.add_argument("--lab", type=int, required=True)
    main(ap.parse_args().lab)
