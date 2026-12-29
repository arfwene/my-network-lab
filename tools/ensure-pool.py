#!/usr/bin/env python3
"""
랩 풀을 만든다 — 랩을 배포하기 직전에 한 번.

usage:  python3 tools/ensure-pool.py --lab 1

왜 풀인가
  한 랩의 VM 을 `lab<N>` 풀에 모아 둔다. Proxmox 화면에서 랩별로 묶여 보이고,
  랩을 지워도 풀은 남아 다음에 그대로 쓴다. VM 을 넣는 일은 Terraform 이 한다(`pool_id`).
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "console"))
import pve      # noqa: E402


def main(lab):
    try:
        made, pid = pve.ensure_pool(lab)
    except Exception as e:                                  # noqa: BLE001
        sys.exit(f"풀을 준비하지 못했다: {type(e).__name__}: {e}\n"
                 "  토큰에 Pool.Allocate 가 없으면 403 이다. Proxmox 호스트에서\n"
                 "  ./infra/proxmox-setup.sh 를 한 번 실행할 것")
    print(f"풀 {pid} {'생성' if made else '확인'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="랩 풀 준비")
    ap.add_argument("--lab", type=int, required=True)
    main(ap.parse_args().lab)
