#!/usr/bin/env python3
"""
설계 -> Terraform 변수(JSON) 생성.

usage:  python3 tools/gen-tfvars.py --lab 1 [--stage m11] [--vms m3+s1] [--on m3]

  --vms   이 범위의 장비만 만든다 (없으면 m 단계 전부). 스위칭 코스까지 만들면 m3+s1
  --on    그중 켜 둘 범위 (없으면 만든 것 모두). 나머지는 꺼진 채로 남는다

출력:   infra/terraform/envs/lab<N>/lab.auto.tfvars.json

Terraform 이 YAML 을 직접 파싱하지 않게 한다. 주소 조합 로직은 labdesign.py 한 곳에만 둔다.
"""
import shutil
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import labdesign as L


def main(lab_id, stage, vms=None, on=None):
    # 배선은 늘 전체다. 장비를 나중에 더 켜도 이미 있는 장비의 포트가 바뀌지 않는다.
    vms = vms or stage
    ends = [s for s in (stage, *L.LAST_STAGES[1:]) if any(r[0] == s[0] for r in vms.split("+"))]
    keep = {n["name"] for n in L.TOPO["nodes"] if L.reach_has(vms, n["stage"])}
    nodes = [c for s in ends for c in L.all_nodes(lab_id, s) if c["node"] in keep]
    bridges = [b for s in ends for b in L.all_bridges(lab_id, s)]
    rate = {b["name"]: b["rate"] for b in bridges}
    A = L.IPAM["access"]
    data = {
        "lab_id": lab_id,
        "pve_endpoint": A["proxmox"]["api_endpoint"],
        "pve_node": A["proxmox"]["node_name"],
        "pve_insecure": A["proxmox"]["insecure_tls"],
        "datastore_id": A["proxmox"]["datastore"],
        "lab_user": A["lab_user"],
        "ssh_public_keys": A["ssh_public_keys"],
        "lab_stage": stage,
        # mgmt_bridge · mgmt_vlan 을 여기 최상위로 내보내지 않는다.
        #   루트 모듈이 선언하지 않는 값이라 apply 마다 "undeclared variable" 경고가
        #   두 줄씩 붙었다. 실제로 쓰이는 값은 아래 nodes[].nics[] 안에 이미 있다 —
        #   같은 값을 두 곳에 두면 한쪽만 고쳐질 때 조용히 어긋난다.
        "mgmt_cidr": L.mgmt_cidr(lab_id),
        "mgmt_gateway": L.mgmt_gateway(lab_id),
        "bridges": [
            {"name": b["name"], "comment": f'lab{lab_id} {b["alias"]} — {b["desc"]}'}
            for b in bridges
        ],
        "nodes": [
            {
                "name": c["node"],
                "on": L.reach_has(on or vms, c["stage"]),
                "vm_name": c["vm_name"],
                "vmid": c["vmid"],
                "template_vmid": L.template_vmid(c["node_role"]),
                "agent": c["node_role"] != "edge",
                "cores": c["cores"],
                "memory": c["memory"],
                "disk": c["disk"],
                "role": c["node_role"],
                "desc": c["desc"],
                "mgmt_ip": c["mgmt_ip"],
                "mgmt_prefixlen": c["mgmt_prefixlen"],
                "mgmt_mac": c["mgmt_mac"],
                # net0 = 관리망, net1.. = 랩 링크 (물리 NIC 이 필요한 것만)
                #   관리망만 VLAN 태그를 단다. 전 랩이 같은 브리지를 쓰고 VLAN 으로 갈린다.
                #   태깅은 브리지가 하므로 게스트는 untagged 만 본다 — 노드 설정은 랩마다 동일하다.
                "nics": [{"bridge": L.mgmt_bridge_name(), "mac": c["mgmt_mac"],
                          "purpose": "mgmt", "vlan_id": L.mgmt_vlan(lab_id), "rate": None}]
                        + [{"bridge": i["bridge"], "mac": i["mac"], "purpose": i["name"],
                            "vlan_id": None, "rate": rate.get(i["bridge"])}
                           for i in c["lab_interfaces"]
                           if i.get("bridge") and i["active"]],
            }
            for c in nodes
        ],
    }
    out = L.ROOT / f"infra/terraform/envs/lab{lab_id}"
    out.mkdir(parents=True, exist_ok=True)
    # 랩마다 같은 main.tf 를 쓴다. 손으로 복사하지 않도록 여기서 배치한다.
    shutil.copy2(L.ROOT / "infra/terraform/envs/_template/main.tf", out / "main.tf")
    (out / "lab.auto.tfvars.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    total_mem = sum(n["memory"] for n in data["nodes"] if n["on"])
    print(f"generated {out}/lab.auto.tfvars.json  "
          f"(nodes={len(data['nodes'])}, on={sum(n['on'] for n in data['nodes'])}, bridges={len(data['bridges'])}, RAM={total_mem}MB)")


if __name__ == "__main__":
    a = sys.argv
    main(int(a[a.index("--lab") + 1]) if "--lab" in a else 1,
         a[a.index("--stage") + 1] if "--stage" in a else "m11",
         a[a.index("--vms") + 1] if "--vms" in a else None,
         a[a.index("--on") + 1] if "--on" in a else None)
