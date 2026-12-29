#!/usr/bin/env python3
"""
방화벽(OPNsense) 템플릿을 만든다. 콘솔 [설치] 화면의 버튼이 부른다. 최초 1회.

usage:  python3 tools/build-firewall-template.py [--force]

  --force   이미 있어도 새로 만든다

순서
  ① OPNsense 이미지를 내려받아 해시를 확인한다
  ② 골든 템플릿을 복제한 임시 VM 을 켜고, 빈 디스크에 이미지를 쓴다
  ③ 그 디스크로 다시 켜서 랩 설정 도구(infra/opnsense/)를 넣는다
  ④ 끄고 템플릿으로 바꾼다

Proxmox 의 root 도, 파일을 올릴 권한도 필요 없다. 콘솔이 이미 가진 토큰만 쓴다.
"""
import argparse
import base64
import bz2
import hashlib
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "console"))
import labdesign as L       # noqa: E402
import pve                  # noqa: E402

FW = L.SITE["labs"]["firewall"]
VMID = int(FW["template_vmid"])
NAME = f"opnsense-{str(FW['version']).replace('.', '')}-lab"
BUILDING = NAME + "-build"
BOX = ROOT / "infra/opnsense"
HOST = 250                  # 만드는 동안 쓸 관리망 주소의 마지막 숫자. 랩 장비는 쓰지 않는다
MARK = b"<trigger_initial_wizard/>"

CFG = pve.config()
NODE = f"/api2/json/nodes/{CFG['node']}"


def say(msg):
    print(f"▸ {msg}", flush=True)


def get(path):
    return pve._api(CFG, NODE + path)


def do(method, path, **kw):
    """Proxmox 를 바꾸고 끝날 때까지 기다린다."""
    t = pve._api_write(CFG, method, NODE + path, **kw)
    while isinstance(t, str) and t.startswith("UPID"):
        s = get(f"/tasks/{urllib.parse.quote(t, safe='')}/status")
        if s["status"] == "stopped":
            if not str(s.get("exitstatus")).startswith(("OK", "WARNINGS")):
                sys.exit(f"Proxmox 작업이 실패했다: {s.get('exitstatus')}")
            return
        time.sleep(1)


def conf(vmid):
    try:
        return get(f"/qemu/{vmid}/config")
    except urllib.error.HTTPError as e:
        if e.code in (400, 404, 500):
            return None
        raise


# ------------------------------------------------------------------ 이미지
def image():
    d = ROOT / "var/cache"
    d.mkdir(parents=True, exist_ok=True)
    url = FW["image"].format(version=FW["version"])
    f = d / url.rsplit("/", 1)[-1]
    if not (f.exists() and digest(f) == FW["sha256"]):
        say(f"이미지를 내려받는다 — {url}")
        tmp = f.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as out:
            total, got, shown = int(r.headers.get("Content-Length") or 0), 0, 0
            while b := r.read(1 << 20):
                out.write(b)
                got += len(b)
                if total and got * 10 // total > shown:
                    shown = got * 10 // total
                    print(f"   {shown * 10}%", flush=True)
        if digest(tmp) != FW["sha256"]:
            tmp.unlink()
            sys.exit("내려받은 이미지의 해시가 config/site.yml 의 값과 다르다. 다시 시도할 것")
        tmp.rename(f)
    say("이미지 해시 확인")
    return f


def digest(f):
    h = hashlib.sha256()
    with open(f, "rb") as r:
        while b := r.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def opened(raw, ip, prefix):
    """이미지에 든 기본 설정을 같은 길이로 바꾼다. 관리 주소와 이 서버의 키만 넣는다."""
    key = base64.b64encode("\n".join(L.IPAM["access"]["ssh_public_keys"]).encode()).decode()
    s = re.sub(r"\n\s*", "", raw.decode())
    s = s.replace(MARK.decode(), "")
    s = s.replace("<uid>0</uid>", f"<uid>0</uid><authorizedkeys>{key}</authorizedkeys>", 1)
    s = re.sub(r"<ssh>.*?</ssh>", "<ssh><group>admins</group><enabled>enabled</enabled>"
               "<permitrootlogin>1</permitrootlogin></ssh>", s)
    s = re.sub(r"<timeservers>.*?</timeservers>", "<timeservers/>", s)
    s = re.sub(r"<ntpd>.*?</ntpd>", "<ntpd/>", s)
    s = re.sub(r"<dnsmasq>.*?</dnsmasq>", "", s)
    s = re.sub(r"<unbound>.*?</unbound>", "", s)
    s = re.sub(r"<OPNsense>.*</OPNsense>", "", s)
    s = re.sub(r"<interfaces>.*?</interfaces>",
               f"<interfaces><lan><enable>1</enable><if>vtnet0</if><ipaddr>{ip}</ipaddr>"
               f"<subnet>{prefix}</subnet></lan></interfaces>", s)
    b = s.encode()
    if len(b) > len(raw) or key not in s or ip not in s:
        sys.exit("이미지의 기본 설정이 예상한 모양이 아니다. OPNsense 판본을 확인할 것")
    i = b.rindex(b"</opnsense>")
    return b[:i] + b"\n" * (len(raw) - len(b)) + b[i:]


def chunks(f, ip, prefix):
    """풀어 낸 이미지를 흘려보낸다. 지나가는 길에 설정 자리를 바꾼다."""
    edge, buf, done = 1 << 16, b"", False
    with bz2.open(f, "rb") as r:
        while True:
            b = r.read(4 << 20)
            buf += b
            if not done:
                for m in re.finditer(re.escape(MARK), buf):
                    a = buf.rfind(b"<?xml", 0, m.start())
                    z = buf.find(b"</opnsense>", m.start())
                    if a < 0 or z < 0:
                        continue
                    z += len(b"</opnsense>")
                    if b"<primaryconsole>serial" in buf[a:z] and b"<use_mfs_var/>" in buf[a:z]:
                        buf, done = buf[:a] + opened(buf[a:z], ip, prefix) + buf[z:], True
                        break
            if not b:
                yield buf
                break
            keep = 0 if done else edge
            yield buf[:len(buf) - keep]
            buf = buf[len(buf) - keep:]
    if not done:
        sys.exit("이미지에서 기본 설정을 찾지 못했다. OPNsense 판본을 확인할 것")


# ------------------------------------------------------------------ SSH
def ssh(user, ip, cmd, **kw):
    a = ["ssh", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=5",
         "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null"]
    j = L.IPAM["access"]["jump_host"]
    if j.get("proxy_via_proxmox"):
        a += ["-o", f"ProxyJump={j.get('proxmox_ssh_user') or 'root'}@{L.IPAM['access']['proxmox']['host_ip']}"]
    return subprocess.Popen([*a, f"{user}@{ip}", cmd], **kw)


def run(user, ip, cmd, data=None, timeout=120):
    cmd = "/bin/sh -c " + shlex.quote(cmd)          # OPNsense 의 root 는 csh 를 쓴다
    p = ssh(user, ip, cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = p.communicate(data, timeout=timeout)
    return p.returncode, out.decode("utf-8", "replace").strip()


def wait(user, ip, want, limit=180):
    end, out = time.time() + limit, ""
    while time.time() < end:
        try:
            rc, out = run(user, ip, want, timeout=15)
            if rc == 0:
                return out
        except subprocess.TimeoutExpired:
            pass
        time.sleep(2)
    sys.exit(f"임시 VM 에 접속하지 못했다 ({user}@{ip}). {out[-200:]}")


# ------------------------------------------------------------------ 만들기
def drop(vmid):
    if (get(f"/qemu/{vmid}/status/current") or {}).get("status") == "running":
        do("POST", f"/qemu/{vmid}/status/stop")
    do("DELETE", f"/qemu/{vmid}")


def main(force):
    old = conf(VMID)
    if old:
        if old.get("name") not in (NAME, BUILDING):
            sys.exit(f"VMID {VMID} 를 다른 VM({old.get('name')})이 쓰고 있다. "
                     "config/site.local.yml 의 labs.firewall.template_vmid 를 비어 있는 번호로 바꿀 것")
        if old.get("template") and not force:
            print(f"방화벽 템플릿이 이미 있다 (VMID {VMID}, {NAME})")
            return
    base = int(L.SITE["labs"]["template_vmid"])
    if not (conf(base) or {}).get("template"):
        sys.exit(f"골든 템플릿(VMID {base})이 먼저 있어야 한다")
    if not L.IPAM["access"].get("ssh_public_keys"):
        sys.exit("이 서버의 공개키가 없다. config/site.local.yml 의 access.ssh_public_keys 를 채울 것")
    img = image()
    if old:
        say(f"이전 것을 지운다 (VMID {VMID})")
        drop(VMID)

    lab = L.SITE["labs"]["id_range"][0]
    net = L.mgmt_net(lab)
    ip, prefix = str(net[HOST]), net.prefixlen
    say(f"임시 VM 을 만든다 (VMID {VMID}, {ip})")
    do("POST", f"/qemu/{base}/clone", newid=VMID, name=BUILDING, full=0)
    keys = "\n".join(L.IPAM["access"]["ssh_public_keys"])
    do("PUT", f"/qemu/{VMID}/config", memory=2048, cores=2, cpu="host", tags="my-network-lab",
       net0=f"virtio,bridge={L.mgmt_bridge_name()},firewall=0,tag={L.mgmt_vlan(lab)}",
       ipconfig0=f"ip={ip}/{prefix}", ciuser=L.IPAM["access"]["lab_user"],
       sshkeys=urllib.parse.quote(keys, safe=""), scsi1=f"{CFG['datastore']}:8",
       description="방화벽 템플릿을 만드는 중. 끝나면 템플릿으로 바뀐다")
    do("POST", f"/qemu/{VMID}/status/start")
    user = L.IPAM["access"]["lab_user"]
    wait(user, ip, "test -b /dev/sdb && test $(lsblk -dno SIZE /dev/sdb) = 8G && sudo -n true")

    say("디스크에 이미지를 쓴다 (1~2분)")
    p = ssh(user, ip, "gzip -dc | sudo dd of=/dev/sdb bs=4M iflag=fullblock conv=sparse status=none && sync",
            stdin=subprocess.PIPE)
    z = subprocess.Popen(["gzip", "-1c"], stdin=subprocess.PIPE, stdout=p.stdin)
    p.stdin.close()
    h, size = hashlib.sha256(), 0
    for b in chunks(img, ip, prefix):
        h.update(b)
        size += len(b)
        z.stdin.write(b)
    z.stdin.close()
    if z.wait() or p.wait():
        sys.exit("이미지를 쓰지 못했다")
    rc, out = run(user, ip, f"sudo head -c {size} /dev/sdb | sha256sum", timeout=180)
    if rc or out.split()[0] != h.hexdigest():
        sys.exit("쓴 이미지가 원본과 다르다. 다시 시도할 것")

    say("OPNsense 로 다시 켠다")
    do("POST", f"/qemu/{VMID}/status/stop")
    vol = conf(VMID)["scsi1"].split(",")[0]
    do("PUT", f"/qemu/{VMID}/config", delete="scsi0,scsi1")
    do("PUT", f"/qemu/{VMID}/config", scsi0=vol, boot="order=scsi0", ostype="other", agent="0")
    junk = [k for k in conf(VMID) if k.startswith("unused")]
    if junk:
        do("PUT", f"/qemu/{VMID}/config", delete=",".join(junk))
    do("POST", f"/qemu/{VMID}/status/start")
    ver = wait("root", ip, "opnsense-version && test -S /var/run/configd.socket && test -f /conf/config.xml")
    say(f"켜졌다 — {ver.splitlines()[0]}")

    for src, dst, mode in (("base.xml", "/usr/local/etc/lab/base.xml", 644),
                           ("lab-config", "/usr/local/sbin/lab-config", 755),
                           ("10-lab", "/usr/local/etc/rc.syshook.d/import/10-lab", 755)):
        rc, out = run("root", ip, f"mkdir -p {dst.rsplit('/', 1)[0]} && cat > {dst} && chmod {mode} {dst}",
                      (BOX / src).read_bytes())
        if rc:
            sys.exit(f"{src} 를 넣지 못했다: {out}")
    # 랩마다 새로 만들어야 하는 것(SSH 호스트 키, 설정 백업)은 남기지 않는다.
    # 접속 키도 지우므로 다시 들어올 수 없다. 끄는 것까지 이 접속에서 걸어 둔다.
    say("정리하고 끈다")
    rc, out = run("root", ip, "/usr/local/sbin/lab-config >/dev/null 2>&1; "
                  "cp /usr/local/etc/lab/base.xml /conf/config.xml && chmod 640 /conf/config.xml && "
                  "rm -rf /conf/lab /conf/backup/* /conf/sshd/* /root/.ssh /tmp/config.cache && sync && "
                  "/usr/sbin/daemon -f /bin/sh -c 'sleep 3; /sbin/shutdown -p now' && echo done")
    if rc or not out.endswith("done"):
        sys.exit(f"정리하지 못했다: {out}")
    for _ in range(60):
        if get(f"/qemu/{VMID}/status/current")["status"] == "stopped":
            break
        time.sleep(1)
    else:
        sys.exit("임시 VM 이 꺼지지 않는다")
    say("템플릿으로 바꾼다")
    do("PUT", f"/qemu/{VMID}/config", name=NAME, memory=1024, cores=1, delete="ipconfig0,sshkeys,ciuser",
       description="my-network-lab 방화벽 템플릿. 랩의 edge 가 이것을 복제한다")
    do("POST", f"/qemu/{VMID}/template")
    print(f"완료 — 방화벽 템플릿 VMID {VMID} ({NAME})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="방화벽 템플릿 만들기")
    ap.add_argument("--force", action="store_true")
    main(ap.parse_args().force)
