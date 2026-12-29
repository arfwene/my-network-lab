#!/usr/bin/env python3
"""
root 헬퍼(lab-mgmt-apply)가 읽을 정책 파일을 만든다 — 표준 출력으로 JSON.

usage:  python3 tools/gen-policy.py            (install.sh 가 sudo tee 로 받는다)
설치 위치: /etc/my-network-lab/policy.json     (root:root 0644)

왜 별도 파일인가
  헬퍼는 root 로 돈다. 그 프로그램이 저장소의 파일을 읽으면, 저장소를 쓸 수 있는
  콘솔 계정이 곧 root 가 된다. 그래서 헬퍼가 필요로 하는 값만 뽑아
  **root 만 쓸 수 있는 자리**에 미리 놓아 둔다.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labdesign as L      # noqa: E402

NETPLAN = "/etc/netplan/60-lab-mgmt.yaml"


def build():
    return {
        "_comment": "자동 생성: tools/gen-policy.py — 직접 수정하지 말 것",
        # 인터페이스 **이름**을 넣지 않는다 — 이름은 부팅 순서에 따라 바뀌고,
        # 무엇보다 콘솔이 고를 수 있는 값이면 안 된다. root 헬퍼가 MAC 으로 직접 찾는다.
        "mgmt": {
            "netplan": NETPLAN,
            "trunk_mac": L.ops_trunk_mac(),
            "vlans": L.mgmt_labs(),
        },
    }


if __name__ == "__main__":
    print(json.dumps(build(), indent=2, ensure_ascii=False))
