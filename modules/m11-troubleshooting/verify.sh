#!/bin/bash
# 「장애 진단」 검증 — 랩 전체(「스위칭 기초」~「NAT 와 방화벽」)가 설계대로 동작하는가
#   장애 연습은 이 상태에서 출발한다. 여기서 실패가 있으면 시작하지 말 것.
set -euo pipefail
cd "$(dirname "$0")/../../.."
LAB=${LAB:-1}
cd infra/ansible
echo "== 「장애 진단」 검증 (lab $LAB) =="
ansible-playbook -i "inventory/lab$LAB" playbooks/verify.yml -e lab_stage=m11
