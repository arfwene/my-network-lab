#!/bin/bash
# 「변경과 기록」 검증 — 랩 전체(「스위칭 기초」~「NAT 와 방화벽」)가 설계대로 동작하는가
set -euo pipefail
cd "$(dirname "$0")/../../.."
LAB=${LAB:-1}
cd infra/ansible
echo "== 「변경과 기록」 검증 (lab $LAB) =="
ansible-playbook -i "inventory/lab$LAB" playbooks/verify.yml -e lab_stage=m11
