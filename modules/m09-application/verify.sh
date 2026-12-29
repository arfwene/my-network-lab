#!/bin/bash
# 「DNS 와 HTTP」 검증 — 이름 해석 · HTTP · FTP 가 모두 동작하는가
set -euo pipefail
cd "$(dirname "$0")/../../.."
LAB=${LAB:-1}
cd infra/ansible
echo "== 「DNS 와 HTTP」 검증 (lab $LAB) =="
ansible-playbook -i "inventory/lab$LAB" playbooks/verify.yml -e lab_stage=m9
