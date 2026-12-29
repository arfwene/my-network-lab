#!/usr/bin/env python3
"""
배포 전 검사 — 주소 충돌 · 용량 · 공개 안전성.

  python3 tools/validate-site.py            검사만
  python3 tools/validate-site.py --publish  공개 저장소 유출 검사까지 (커밋/공개 전 필수)

exit code 0 = 통과, 1 = 오류 있음.
"""
import ipaddress
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labdesign as L

ERR, WARN, OK = [], [], []


def err(m): ERR.append(m)
def warn(m): WARN.append(m)
def ok(m): OK.append(m)


def net(c):
    return ipaddress.ip_network(c)


# =============================================================================
# 1. 랩 대역끼리 겹치지 않는가
# =============================================================================
N = L.SITE["networks"]
blocks = {
    "lab_block": N["lab_block"],
    "management": N["management"],
    "public_transit": N["public_transit"],
    "public_service": N["public_service"],
    "external_net": N["external_net"],
    "office_lan": L.SITE["access"]["office_lan"],
}
items = [(k, net(v)) for k, v in blocks.items()]
for i, (k1, n1) in enumerate(items):
    for k2, n2 in items[i + 1:]:
        # transit 과 service 는 같은 /24 안에 있어도 서로 겹치지만 않으면 정상
        if n1.overlaps(n2):
            err(f"대역 충돌: {k1} ({n1}) 와 {k2} ({n2}) 가 겹친다")
if not ERR:
    ok(f"랩 대역 {len(items)}개 상호 충돌 없음")

# office_lan 은 특히 중요 — 겹치면 운영 서버 라우팅이 깨져 접속 자체가 안 된다
office = net(blocks["office_lan"])
for k in ("lab_block", "management"):
    if office.overlaps(net(blocks[k])):
        err(f"치명적: 사무실 대역({office})과 {k}({blocks[k]})가 겹친다. "
            f"운영 서버의 라우팅이 충돌해 랩 접속이 불가능해진다")

# =============================================================================
# 2. 사용 금지 대역과 겹치지 않는가  (M2 · C8 의 자동화)
# =============================================================================
for f in L.SITE.get("forbidden", []):
    fn = net(f["cidr"])
    sev = f.get("severity", "error")
    for k, v in blocks.items():
        if k == "office_lan":
            continue  # 사무실 대역은 우리가 정하는 게 아니다
        if net(v).overlaps(fn):
            msg = f"{k} ({v}) 가 사용 금지 대역 {f['cidr']} 와 겹친다 — {f['reason']}"
            (err if sev == "error" else warn)(msg)
if not any("사용 금지" in e for e in ERR):
    ok(f"사용 금지 대역 {len(L.SITE.get('forbidden', []))}건 검사 통과")

# =============================================================================
# 3. 용량 — 대역이 실제로 충분한가
# =============================================================================
lab = net(N["lab_block"])
try:
    for k, z in L.RULES["zones"].items():
        L._sub4(lab, z["prefix"], z["index"])
    ok(f"lab_block {lab} 안에 구역 {len(L.RULES['zones'])}개 배분 가능")
except ValueError as e:
    err(f"구역 배분 실패: {e}")

mgmt = net(N["management"])
lo, hi = L.SITE["labs"]["id_range"]
try:
    L.mgmt_net(hi)
    ok(f"management {mgmt} 로 랩 {lo}~{hi} 번 관리망 확보 가능 (/{L.RULES['management']['subnet_prefix']} × {hi})")
except ValueError:
    err(f"management {mgmt} 가 랩 {hi}개를 담기에 부족하다")

svc = net(N["public_service"])
for d in L.RULES["public"]["dnat"]:
    a = svc.network_address + d["offset"]
    if a not in svc:
        err(f"공인 서비스 블록 {svc} 에 offset {d['offset']} ({d['node']}) 가 들어가지 않는다")
transit = net(N["public_transit"])
if transit.num_addresses < 4:
    err(f"public_transit {transit} 는 최소 /30 이어야 한다")
if not ERR:
    ok(f"공인 대역 용량 확인 (transit {transit}, service {svc})")

# =============================================================================
# 4. 실무 권고
# =============================================================================
ula = N["ipv6"]["ula"]
if not re.match(r"^fd[0-9a-f]{2}:", ula):
    err(f"ULA 는 fd00::/8 범위여야 한다: {ula}")
elif re.match(r"^fd00:", ula):
    warn(f"ULA {ula} 의 Global ID 가 무작위가 아니다. "
         f"실무에서는 반드시 난수로 생성해야 조직 간 충돌을 피할 수 있다 "
         f"(교육용 가독성을 위한 의도적 선택이면 무시)")

doc_ranges = [net(c) for c in L.SITE.get("publish_guard", {}).get("documentation_ranges", [])
              if ":" not in c]
for k in ("public_transit", "public_service", "external_net"):
    v = net(blocks[k])
    if not any(v.subnet_of(d) for d in doc_ranges):
        warn(f"{k} ({v}) 가 문서 전용 대역(RFC5737) 밖이다. "
             f"실제 인터넷에서 쓰이는 주소일 수 있으니 확인할 것")

# =============================================================================
# 5. 공개 안전성 — 사내 값이 저장소로 새어 나가는가
# =============================================================================
def access_hosts():
    """접속 주소가 말이 되는가.

    office_ip 는 교육생 브라우저가 여는 웹 콘솔 주소다.
    사무실 대역 밖이거나 랩 대역과 겹치면 아무도 접속하지 못한다. 여기서 잡는다.
    """
    A = L.SITE["access"]
    office = A.get("office_lan")
    pairs = [("access.jump_host.office_ip", (A.get("jump_host") or {}).get("office_ip"),
              "랩 운영 서버의 사무실 LAN 주소"),
             ("access.proxmox.host_ip", (A.get("proxmox") or {}).get("host_ip"),
              "Proxmox 호스트 주소")]
    try:
        onet = ipaddress.ip_network(office, strict=False) if office else None
    except ValueError:
        err(f"access.office_lan 이 대역이 아니다: {office}")
        return
    clean = True
    for key, val, what in pairs:
        if not val:
            err(f"{key} 가 비어 있다 — {what}")
            clean = False
            continue
        try:
            addr = ipaddress.ip_address(str(val))
        except ValueError:
            err(f"{key} 가 IP 주소가 아니다: {val} (호스트명·URL 이 아니라 주소를 쓸 것)")
            clean = False
            continue
        if onet and addr not in onet:
            warn(f"{key} ({val}) 가 access.office_lan ({office}) 밖이다 — {what}. "
                 f"교육생 PC 에서 여기로 닿을 수 있는지 확인할 것")
            clean = False
        for name in ("management", "lab_block"):
            block = L.SITE["networks"].get(name)
            if block and addr in ipaddress.ip_network(block):
                err(f"{key} ({val}) 가 networks.{name} ({block}) 안에 있다. "
                    f"랩이 쓸 대역이라 충돌한다")
                clean = False
    if clean:
        ok(f"접속 주소 확인 (운영 서버 {(A.get('jump_host') or {}).get('office_ip')} · "
           f"Proxmox {(A.get('proxmox') or {}).get('host_ip')})")


def _secretish(v):
    """값이 비밀번호·토큰처럼 생겼는가. 흔한 낱말은 걸러 낸다."""
    if not (8 <= len(v) <= 64):
        return False
    if not (any(c.isdigit() for c in v) and any(c.isalpha() for c in v)):
        return False
    if re.search(r"(example|changeme|your|여기|xxx|placeholder|dummy|샘플|<|>)", v, re.I):
        return False
    # 소문자 식별자는 비밀번호가 아니다 — ubuntu-2404-lab, local-lvm, my-network-lab.
    # 이걸 안 걸러 내면 스크립트마다 템플릿 이름이 자격 증명으로 걸린다.
    if re.fullmatch(r"[a-z0-9][a-z0-9._/-]*", v):
        return False
    # 주소·URL 도 아니다 (주소는 따로 본다)
    if re.fullmatch(r"[\d.:/]+", v) or v.startswith(("http://", "https://")):
        return False
    # 코드 조각도 아니다 — DESIGN.md 의 `{fontWeight: 500}` 같은 것.
    if re.search(r"[{}();=]", v):
        return False
    # 기호가 섞였거나 대소문자가 섞였으면 비밀번호로 본다
    return any(not c.isalnum() for c in v) or (v != v.lower() and v != v.upper())


# `아이디` / `비밀번호` 처럼 나란히 적힌 자격 증명을 찾는다.
#  .testenv 출처 검사와 달리 그 파일이 없는 곳에서도 걸린다 — 다른 사람이
#  클론해서 자기 환경 값을 적어 넣는 경우가 그렇다.
CRED_PAIR = re.compile(r"`([^`\s]{2,32})`\s*/\s*`([^`\s]{4,64})`")
CRED_WORD = re.compile(r"(비밀번호|암호|password|passwd|token|secret|api[_-]?key)", re.I)
CRED_LIT = re.compile(r"""[`"']([^`"'\s]{8,64})[`"']""")


def _credentials_in(body):
    """이 텍스트에 자격 증명처럼 보이는 값이 있는가."""
    out = set()
    for line in body.splitlines():
        for _, pw in CRED_PAIR.findall(line):
            if _secretish(pw):
                out.add(pw)
        if CRED_WORD.search(line):
            for v in CRED_LIT.findall(line):
                if _secretish(v):
                    out.add(v)
    return out


def publish_guard():
    import yaml as _y

    def leaf_strings(obj, out):
        """YAML 의 '값'만 모은다. 주석·키는 보지 않는다 (파일명 등 오탐 방지)."""
        if isinstance(obj, dict):
            for v in obj.values():
                leaf_strings(v, out)
        elif isinstance(obj, list):
            for v in obj:
                leaf_strings(v, out)
        elif isinstance(obj, str):
            out.add(obj.strip())
        return out

    # 사내 전용 값의 출처는 셋이다.
    #   config/site.local.yml  사람이 적은 실제 환경 값
    #   var/runtime.yml        웹 콘솔에서 관리자가 입력한 Proxmox 접속 정보
    #   .testenv/server.md     시험 환경 주소·계정 메모
    # 둘 다 git 제외 대상이지만, 그 '값'이 다른 파일로 새는지는 여기서 잡아야 한다.
    sources = [L.ROOT / "config/site.local.yml", L.RUNTIME]
    sensitive = set()
    for local in sources:
        if not local.exists():
            continue
        vals = leaf_strings(_y.safe_load(local.read_text(encoding="utf-8")) or {}, set())
        for v in vals:
            sensitive |= set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b", v))
            sensitive |= set(re.findall(r"\b(?:[a-z0-9-]+\.)+(?:co\.kr|kr|com|net|io|internal)\b", v))

    # 세 번째 출처 — 시험 환경 메모.
    #  이 파일은 YAML 이 아니라 사람이 읽는 메모라 위 두 개와 형식이 다르다.
    #  그런데 여기 적힌 주소와 계정이 실수로 커밋된 적이 있다. 인수인계 문서에
    #  "웹 콘솔 · admin / <비밀번호>" 한 줄을 적었고, 그게 공개 저장소로 나갔다.
    #  검사기는 그것을 잡을 수 없었다 — 비밀번호는 site.local.yml 에 없고,
    #  시험 서버 대역은 개발 PC 의 설정에 없기 때문이다.
    testenv = L.ROOT / ".testenv/server.md"
    if testenv.exists():
        body = testenv.read_text(encoding="utf-8")
        # 이 메모에는 랩 자체의 주소(관리망·랩 대역)도 잔뜩 적혀 있다. 그건
        # site.yml 이 설계한 공개 값이라 유출이 아니다. **프로젝트가 설계한
        # 대역 밖**의 주소 — 시험 서버가 실제로 놓인 사무실 대역 — 만 본다.
        designed = []
        for key in ("management", "lab_block", "public_transit",
                    "public_service", "external_net"):
            v = L.SITE["networks"].get(key)
            if v:
                designed.append(ipaddress.ip_network(v))
        for a in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", body):
            try:
                ip = ipaddress.ip_address(a)
            except ValueError:
                continue
            if ip.is_loopback or any(ip in n for n in designed):
                continue
            # 끝자리가 0 인 것은 대역의 이름이지 장비 주소가 아니다.
            # 이 메모에는 사용 금지 대역도 적혀 있는데, 그 대역들은 교재가
            # 사설 주소를 설명할 때 정당하게 인용한다.
            if a.endswith(".0"):
                continue
            sensitive.add(a)
        # 백틱 안의 값 중 **비밀처럼 생긴 것**만. `admin` 이나 `main` 까지 넣으면
        # 온 문서가 걸린다.
        for tok in re.findall(r"`([^`\s]{8,64})`", body):
            if _secretish(tok):
                sensitive.add(tok)
    sensitive |= set(L.SITE.get("publish_guard", {}).get("forbidden_strings", []))

    # 공개 기본값(site.yml 의 값)은 안전하므로 제외
    safe = set()
    for v in leaf_strings(_y.safe_load((L.ROOT / "config/site.yml").read_text(encoding="utf-8")), set()):
        safe.add(v)
        safe |= set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b", v))
    sensitive -= safe
    sensitive = {s for s in sensitive if len(s) > 6}

    # 값이 **통째로 같을 때만** 찾으면 앞부분만 적은 것을 놓친다.
    #   site.local.yml 에 운영 서버 주소가 있어도, 문서에 그 주소의 앞
    #   세 옥텟만 적고 뒤를 x 로 흐려 놓으면 그냥 지나갔다. 실제로 그렇게
    #   사내 대역이 공개 저장소의 최신 파일로 나갔다 — 그것도 "이 대역이
    #   이력에 남아 있다" 고 경고하는 문서에서.
    # 그래서 주소의 앞 세 옥텟(/24 자리)도 함께 본다. site.yml 의 공개
    # 기본값에서 나온 앞자리는 안전하므로 뺀다.
    # 앞자리를 뽑는 것은 **실제 호스트 주소**에서만 한다.
    # 대역이나 네트워크 주소(끝 옥텟 0)에서 뽑으면 사설 대역 자체의 앞자리가
    # 나오는데, 그건 RFC1918 을 설명하는 M02 교재에 정당하게 등장하는 값이라
    # 교재 전체가 오탐으로 걸린다.
    def octet24(vals):
        out = set()
        for v in vals:
            m = re.fullmatch(r"(\d{1,3}\.\d{1,3}\.\d{1,3})\.(\d{1,3})", v)
            if m and m.group(2) != "0":
                out.add(m.group(1))
        return out

    prefixes = octet24(sensitive) - octet24(safe)

    if not sensitive:
        ok("공개 안전성: 검사할 사내 전용 값이 없다 (site.local.yml · var/runtime.yml 미사용)")
        return

    # "공개되면 올라갈 파일" 전체를 검사한다.
    #   --cached  : 이미 추적 중
    #   --others  : 아직 추적 안 됨(신규)  ← 커밋 전이라도 잡아야 한다
    #   --exclude-standard : .gitignore 에 걸린 것은 제외
    files = []
    try:
        r = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                           cwd=L.ROOT, capture_output=True, text=True, check=True)
        files = [f for f in r.stdout.splitlines() if f]
    except Exception:
        warn("git 저장소가 아니다 — .gitignore 를 반영하지 못해 전체 파일을 검사한다")
    if not files:
        files = [str(p.relative_to(L.ROOT)) for p in L.ROOT.rglob("*")
                 if p.is_file() and ".git" not in p.parts]
    ok(f"공개 대상 파일 {len(files)}개 검사")

    leaks, creds = [], []
    for f in files:
        # 원본 두 개만 제외한다 (둘 다 git 제외 대상이다).
        #   .example 은 **제외하지 않는다** — 이 파일은 커밋되어 공개된다.
        #   전에는 빼 뒀는데, 그 탓에 예시 파일에 실제 사내 주소가 들어간 채
        #   공개 저장소로 나가도 아무도 잡지 못했다.
        if f in ("config/site.local.yml", "var/runtime.yml"):
            continue
        p = L.ROOT / f
        try:
            body = p.read_text(encoding="utf-8")
        except Exception:
            continue
        for s in sensitive:
            if s in body:
                leaks.append((f, s))
        for s in prefixes:
            # 경계를 둔다 — 앞자리 a.b.c 가 a.b.cN.* 에 걸리면 안 된다.
            if re.search(r"\b" + re.escape(s) + r"\b", body):
                leaks.append((f, s + ".x"))
        creds += [(f, s) for s in _credentials_in(body)]

    for f, s in sorted(set(creds)):
        # 값은 찍지 않는다. 찍으면 검사 출력 자체가 비밀번호를 흘린다.
        err(f"공개 위험: {f} 에 자격 증명처럼 보이는 값이 있다 "
            f"(길이 {len(s)}, '{s[0]}…{s[-1]}'). 문서에는 값 대신 "
            f"'.testenv/server.md 참고' 처럼 적을 것")
    if leaks:
        for f, s in sorted(set(leaks)):
            # 비밀번호처럼 생긴 값은 **가려서** 찍는다. 안 그러면 이 검사 출력이
            # 그 자체로 유출 경로가 된다 — 로그에 남고, 화면 캡처에 찍힌다.
            shown = f"{s[0]}…{s[-1]} (길이 {len(s)})" if _secretish(s) else f"'{s}'"
            err(f"공개 위험: {shown} 가 {f} 에 들어 있다 "
                f"(site.local.yml / var/runtime.yml / .testenv 전용 값)")
    elif not creds:
        ok(f"공개 안전성: 사내 전용 값 {len(sensitive)}건 · 대역 앞자리 {len(prefixes)}건이 다른 파일로 새지 않았다")

    # .gitignore 확인
    gi = (L.ROOT / ".gitignore")
    if not gi.exists() or "config/site.local.yml" not in gi.read_text(encoding="utf-8"):
        err(".gitignore 에 config/site.local.yml 이 없다 — 사내 값이 커밋될 수 있다")


# =============================================================================
# 6. 진도 게이팅 — 통과할 수 없는 모듈이 없는가
# =============================================================================
def progress_gating():
    """통과 조건은 퀴즈와 검증 둘이다. 둘 다 없는 모듈은 아무것도 안 해도 넘어간다.

    퀴즈 문항과 검사의 `see` 는 화면이 「교재 2.3 다시 보기」로 쓰는 절 번호다.
    그 번호의 제목이 교재에 없으면 눌러도 아무 데도 가지 않는다.
    """
    import yaml as _y
    items = {}
    mods = []
    for d in sorted((L.ROOT / "modules").iterdir()):
        f = d / "meta.yml"
        if not f.exists():
            continue
        m = _y.safe_load(f.read_text(encoding="utf-8")) or {}
        a = _y.safe_load((d / "assessment.yml").read_text(encoding="utf-8")) or {}
        qs = (a.get("quiz") or {}).get("questions") or []
        blk = a.get("checks") or {}
        cs = blk.get("items") or []
        items[m["id"]] = {c["id"] for c in cs}
        mods.append((m["id"], blk))
        if not (qs or cs or blk.get("include")):
            err(f"{m['id']} 에 퀴즈도 검사도 없다 — 아무것도 안 해도 통과한다")
        heads = set(re.findall(r"^#{2,3} +(\d+(?:\.\d+)*)[. ]",
                               (d / "README.md.j2").read_text(encoding="utf-8"), re.M))
        for it in qs + cs:
            see = str(it.get("see") or "")
            if not see:
                warn(f"{m['id']} {it['id']} 에 see(교재 절 번호)가 없다")
            elif see not in heads:
                err(f"{m['id']} {it['id']} 의 see {see} 에 해당하는 절이 교재에 없다")
    for mid, blk in mods:
        for inc in blk.get("include") or []:
            for cid in (inc.get("only") or []) + (inc.get("exclude") or []):
                if cid not in items.get(inc["from"], set()):
                    err(f"{mid} 가 {inc['from']} 에 없는 검사 {cid} 를 가져온다")
    # 코스 — 모든 모듈이 한 코스에만 들어 있고, 순환 없이 열 수 있는가
    cat = _y.safe_load((L.ROOT / "modules/catalog.yml").read_text(encoding="utf-8"))
    cs = [c for t in cat["tracks"] for c in t["courses"]]
    placed = [m for c in cs for m in c["modules"]]
    ids = {m for m, _ in mods}
    for m in sorted(ids ^ set(placed)) + sorted({m for m in placed if placed.count(m) > 1}):
        err(f"catalog.yml — {m} 은 모듈 폴더와 코스에 꼭 한 번씩 있어야 한다")
    names = {c["id"]: c["modules"] for c in cs}
    for c in cs:
        for r in c.get("requires") or []:
            if r not in names and r not in ids:
                err(f"catalog.yml — {c['id']} 의 requires {r} 는 없는 코스 · 모듈이다")
    done, moved = set(), True
    while moved:
        moved = False
        for c in cs:
            need = {m for r in c.get("requires") or [] for m in names.get(r, [r])}
            if need <= done and not set(c["modules"]) <= done:
                done |= set(c["modules"])
                moved = True
    for m in sorted(ids - done):
        err(f"catalog.yml — {m} 은 무엇을 통과해도 열리지 않는다 (requires 가 서로 물려 있다)")
    ok(f"진도 게이팅 확인 (코스 {len([c for c in cs if c['modules']])}개 · 모듈 {len(mods)}개 · 교재 절 번호 대조)")


progress_gating()

# 접속 주소는 --publish 여부와 무관하게 늘 본다 — 틀리면 아무도 랩에 못 들어온다.
access_hosts()

if "--publish" in sys.argv:
    publish_guard()

# =============================================================================
print("=" * 74)
print(" site 검사 결과")
print("=" * 74)
for m in OK:
    print(f"  \033[32m✔\033[0m {m}")
for m in WARN:
    print(f"  \033[33m!\033[0m {m}")
for m in ERR:
    print(f"  \033[31m✘\033[0m {m}")
print("-" * 74)
print(f"  통과 {len(OK)} · 경고 {len(WARN)} · 오류 {len(ERR)}")
if ERR:
    print("\n오류를 해결하기 전에는 배포하지 말 것. "
          "사내 값은 config/site.local.yml 또는 웹 콘솔의 연결 설정에만 둔다.")
sys.exit(1 if ERR else 0)
