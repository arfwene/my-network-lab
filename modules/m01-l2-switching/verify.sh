#!/bin/bash
# 「스위칭 기초」 검증 — L2 통신이 정상인가
set -euo pipefail
cd "$(dirname "$0")/../../.."
LAB=${LAB:-1}
cd infra/ansible
echo "== 「스위칭 기초」 검증 (lab $LAB) =="
ansible-playbook -i "inventory/lab$LAB" playbooks/verify.yml -e lab_stage=m1
