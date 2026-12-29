#!/bin/bash
# 「NAT 와 방화벽」 검증 — NAT 양방향(SNAT · DNAT)이 동작하는가
set -euo pipefail
cd "$(dirname "$0")/../../.."
LAB=${LAB:-1}
cd infra/ansible
echo "== 「NAT 와 방화벽」 검증 (lab $LAB) =="
ansible-playbook -i "inventory/lab$LAB" playbooks/verify.yml -e lab_stage=m10
