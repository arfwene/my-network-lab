# 웹 콘솔 (v1)

브라우저에서 모듈 교재를 읽고, 버튼으로 그 모듈을 랩에 적용한다.

> **CLI 를 대체하지 않고 감싼다.** 랩 준비는 버튼으로, 학습은 터미널에서.
> 네트워크 엔지니어 교육에서 CLI 를 감추면 배울 것이 사라진다.

## 설치

Proxmox 호스트 위에서 돌려도 되고, 별도의 서버(점프 호스트)에서 원격 Proxmox 에 붙어도 된다.
어느 Proxmox 를 쓸지는 설치 후 웹에서 정한다 → [Proxmox 연결](#proxmox-연결)

```bash
make console-setup
python3 tools/console-user.py add user01 --lab 1 --name "교육생01"
python3 tools/console-user.py add admin2 --role admin --name "관리자2"
```

## 계정

| | |
|---|---|
| 저장 | `var/console.db` (SQLite, 0600) — `make clean` 이 건드리지 않는다 |
| 비밀번호 | `pbkdf2-hmac-sha256` · 200,000회 · 계정별 난수 솔트. 평문 저장 안 함 |
| 세션 | 서명 쿠키에 **username 만**. 권한은 매 요청 DB 에서 다시 읽는다 |

### 계정 종류

| 종류 | 랩 | 계정 관리 | 해설 | 권한 |
|---|---|---|---|---|
| **관리자** `admin` | 전체 | ○ | ○ | 모든 기능 |
| **사용자** `user` | **배정된 랩 하나** | ✗ | ✗ | 랩 생성·실행·삭제만 |

사용자 계정의 권한은 **랩을 하는 데 필요한 것만** 준다.

```
lab.deploy   랩 생성 (Terraform apply)
lab.destroy  랩 삭제 (Terraform destroy)
lab.apply    모듈 적용 (Ansible)
lab.verify   검증
lab.reset    초기화
```

관리자는 여기에 `lab.all`(모든 랩) · `user.manage`(계정 관리) · `module.answers`(퀴즈 해설)가 더해진다.

### 최초 관리자

계정이 하나도 없으면 콘솔이 뜰 때 `config/site.yml` 의 `console.bootstrap_admin` 으로 만든다.

```
admin / admin      ← 첫 로그인에서 비밀번호를 반드시 바꿔야 한다
```

바꾸기 전에는 **어떤 화면도 열리지 않고 어떤 작업도 실행되지 않는다.**

### 비밀번호 규칙

`config/site.yml` 의 `console.password_policy` 에서 정한다. 기본값:

- 8자 이상
- 특수문자 1개 이상
- 계정 이름을 포함할 수 없음
- 기존과 같을 수 없음

관리자가 만든 계정과 초기화한 비밀번호는 **항상 첫 로그인에서 변경을 강제**한다.

### 로그인 시도 제한

`console.login` 에서 정한다. 기본값 **5회 실패 → 5분 잠금**.
존재하지 않는 계정도 동일하게 세므로 계정 열거로 구분할 수 없다.

```bash
python3 tools/console-user.py unlock user01     # 관리자가 즉시 해제
```

### 관리

웹(`/admin`) 또는 CLI 어느 쪽으로도 된다.

```bash
python3 tools/console-user.py add user01 --lab 1 --name "교육생01"
python3 tools/console-user.py add admin2 --role admin --name "관리자2"
python3 tools/console-user.py lab user01 --lab 3      # 재배정 (즉시 반영)
python3 tools/console-user.py disable user01         # 차단 (진행 중 세션도 즉시)
python3 tools/console-user.py unlock user01
python3 tools/console-user.py list                   # = make users
```

**마지막 관리자 계정은 막거나 지울 수 없다.** 자기 자신도 차단·삭제할 수 없다.
차단은 계정을 남긴 채 접근만 막으므로, 문제가 생겼을 때 삭제보다 먼저 쓸 것.

## Proxmox 연결

이 콘솔은 **Proxmox 위에서 직접** 돌 수도 있고, **다른 서버에서 원격 Proxmox 에 붙어서** 돌 수도 있다.
어느 쪽인지는 웹에서 정한다 — `[관리자 → 연결 설정]` (`/admin/settings`).

| | |
|---|---|
| 기본값 | `https://127.0.0.1:8006/` (콘솔이 Proxmox 위에 있는 경우) |
| 입력 항목 | 주소 · 포트 · 노드 이름 · 데이터스토어 · API 토큰 · 인증서 검증 여부 |
| 저장 위치 | `var/console.db` (원본, 토큰 포함) → `var/runtime.yml` (파생, **토큰 제외**) |
| 우선순위 | `config/site.yml` → `config/site.local.yml` → `var/runtime.yml` |

토큰 비밀값만은 파일로 내보내지 않는다. `var/console.db`(0600) 에 두었다가
작업을 실행할 때 `PROXMOX_VE_API_TOKEN` 환경변수로만 넘긴다.
생성물인 tfvars 는 언제든 다시 만들어지고 여러 곳으로 복사되기 때문이다.

> 콘솔을 띄우기 전에 `PROXMOX_VE_API_TOKEN` 을 직접 export 해 뒀다면 그것도 그대로 쓰인다.
> DB 에 토큰을 저장하면 그 값이 우선한다.

### 최초 확인(컨펌)

관리자가 첫 로그인에서 비밀번호를 바꾸고 나면 **연결 설정 화면으로 강제 이동**한다.
값을 확인하고 `[확인하고 저장]` 을 누르기 전까지는 **어떤 화면도 열리지 않고 어떤 랩도 실행되지 않는다.**
Proxmox 를 아직 켜지 않았다면 `[점검 실패해도 확인 처리]` 로 넘어갈 수 있다(그 사실이 DB 에 남는다).

### 상태 점검

랩 작업(`deploy`/`apply`/`verify`/…)은 **Proxmox 가 정상일 때만 나간다.**
관문은 `jobs.Runner.submit` 한 곳이다 — 화면마다 검사를 붙이면 언젠가 빠뜨린 경로가 생긴다.

```
설정 값 → TCP 연결 → TLS 인증서 → API 인증 → 노드 → 데이터스토어 → 템플릿 VM
```

한 번에 "안 된다"고만 하면 원인을 찾을 수 없으므로 **어디까지 갔는지**를 남긴다.
결과는 모든 화면 헤더의 상태 칩(초록/노랑/빨강)에 뜨고, 클릭하면 단계별 결과와
조치 힌트가 나온다. 30초마다 자동 갱신하며, 실행이 거부되면 팝업이 바로 열린다.

- 교육생에게도 보여준다 — "내 설정이 틀린 건가, 랩이 죽은 건가"를 스스로 구분해야 하기 때문이다.
- 다만 조치 힌트는 관리자에게만 보낸다.
- 점검 자체는 30초 캐시를 쓴다. `deploy`/`destroy` 만 캐시를 무시하고 새로 확인한다.

### 토큰 만들기 (Proxmox 셸에서 한 번)

```bash
./infra/proxmox-setup.sh          # Proxmox 호스트에서 root 로, 한 번만
```

역할·사용자·토큰을 한 번에 만들고 **토큰이 실제로 무엇을 할 수 있는지 확인한 뒤**
비밀값을 한 번 출력한다. 그 값을 콘솔 [연결 설정] 에 넣는다.

`pveum` 을 손으로 치지 않는 이유는 두 가지다.
권한을 하나 빠뜨려도 티가 안 나고 나중에 배포가 403 으로 멈추는데 Proxmox 가
무엇이 없는지 알려주지 않는다. 그리고 **권한 이름이 판올림마다 바뀐다** —
PVE 9 는 `VM.Monitor` 를 없앴다. 스크립트는 거부당한 이름을 빼고 다시 물어본다.

`Sys.Modify` 는 랩 브리지 생성에 필요하다 — 빼면 VM 은 만들어져도 **배선이 안 된다**.

## 통과 조건

모듈마다 둘이다. 둘 다 되면 다음 모듈이 열리고, 한 번 통과한 것은 다시 잠기지 않는다.

| | 무엇을 보나 | 정의 |
|---|---|---|
| 퀴즈 | 교재에서 읽은 개념 | `modules/mXX/assessment.yml` 의 `quiz` |
| 검증 | 랩이 교재대로 만들어졌는가 | 같은 파일의 `checks` → `tools/run-checks.py` |

문항과 검사에는 `see: "2.3"` 으로 교재 절 번호를 적는다. 틀렸을 때 화면이 그 절로 보내 준다.

## 안전장치 — 같은 Proxmox 의 다른 자원

이 랩은 회사 Proxmox 위에서 돈다. `[랩 생성]` 을 누르면 **Terraform 보다 먼저** 확인한다.
하나라도 걸리면 아무것도 만들지 않고 무엇과 부딪히는지 이름을 대고 멈춘다.

| 검사 | 막는 사고 |
|---|---|
| VMID 구간이 비어 있는가 | 운영 VM 과 번호 충돌 |
| 템플릿 VMID 가 정말 템플릿인가 | **운영 VM 복제** |
| 브리지 이름이 비어 있는가 | 기존 브리지를 랩 것으로 여기고 삭제 |
| 랩 대역이 호스트 대역과 겹치는가 | 호스트 라우팅 충돌 |
| 호스트에 미적용 네트워크 변경이 있는가 | 브리지 생성 시 남의 변경까지 반영 |

Ansible 인벤토리에는 **관리망 IP 를 못 박는다.** 노드 이름이 `web` · `dns` · `ftp` 라서,
이름 해석에 맡기면 사내 동명 서버로 플레이북이 날아갈 수 있기 때문이다.

하이퍼바이저 보호 규칙은 `dist/host-guard.nft` 로 만들어 두되 **적용은 관리자가 결정한다**
(자세한 내용: `dist/access.md` 6.1).

## 실행

```bash
make console                 # 기본 0.0.0.0:8080
PORT=9000 make console
```

상시 운영은 systemd 로 돌린다 (부팅 시 자동 기동 · 죽으면 재시작).

```bash
./install.sh --service       # = make service. 유닛 원본은 deploy/my-network-lab.service
systemctl status my-network-lab
journalctl -u my-network-lab -f
```

**root 로 돌리지 않는다.** 이 서비스는 Terraform·Ansible 을 자식 프로세스로 띄우는데,
root 로 돌면 생성물(`dist/` · `inventory/` · `var/`)이 전부 root 소유가 되어
관리자가 같은 저장소를 CLI 로 만질 수 없게 된다.

접근은 **사무실 LAN 에서만** 허용할 것. 이 콘솔은 ansible-playbook 을 실행하므로 권한이 크다.
서버 준비부터 첫 랩까지의 전체 절차는 `docs/DEPLOY.md`.

## 접속 키

교육생이 `/sshkey` 에서 자기 공개키를 등록한다. 입력값은 `console/sshkeys.py` 가 파싱해서
검증한다 — 개인키 오붙여넣기, `command=` 같은 authorized_keys 옵션 주입, 줄바꿈으로
여러 키를 밀어넣는 것을 거절한다. 저장되는 건 정규화된 한 줄뿐이다.

키는 `var/console.db` 의 `users.ssh_key` 에 있고, `gen-inventory` 가 **배정된 랩의**
group_vars 에만 실어 보낸다. 배포는 `roles/common` 이 `authorized_keys` (exclusive) 로 한다.

**관리자 키가 하나도 없으면 설정 적용이 중단된다.** exclusive 로 덮는 순간 운영 서버
자신의 키까지 지워져 모든 노드에서 영구히 잠기기 때문이다. 이 랩은 SSH 로만 관리한다.

## 화면

| 영역 | 내용 |
|---|---|
| 좌 | 배우는 순서 — 모듈 목록과 진도 |
| 중 | ① 교재 ② 퀴즈 ③ 검증 탭 (관리자에게는 퀴즈 해설도) |
| 우 | 문서 차례, 그 모듈의 구성도, 내 랩 상태와 실행 버튼 |
| 하 | 실행 로그 (SSE 실시간) |
| 헤더 | Proxmox 연결 상태 칩 — 클릭하면 단계별 점검 결과 |

**교재는 한 번에 한 쪽만 편다.** `docs.paginate()` 가 제목 앞에서 나누고 짧은 절은 한 쪽으로
묶는다. 쪽을 넘길 때마다 `reading` 표에 계정별로 적어 두므로, 다른 기기에서 로그인해도
읽던 쪽이 열린다. 인쇄하면 모든 쪽이 나온다.

**휴대폰과 PC 를 함께 쓴다.** 폭 900px 아래에서는 한 줄로 이어지고, [이전] · 쪽 고르기 · [다음]
이 화면 아래에 붙는다. 새 화면은 폭 390px 에서도 가로로 넘치지 않는지 본다.

## 권한

| 역할 | 볼 수 있는 랩 | 계정 관리 | 연결 설정 | 퀴즈 해설 |
|---|---|---|---|---|
| `user` | **배정된 랩 하나** | ✗ | ✗ (상태만 볼 수 있다) | ✗ |
| `admin` | 전체 | ○ | ○ | ○ |

## 의존성 정책

- **CDN 을 쓰지 않는다.** 랩 서버가 폐쇄망일 수 있다.
- 토폴로지는 Mermaid.js 대신 **서버에서 SVG 로 직접 그린다** (`topology_svg.py`).
- 프론트엔드 프레임워크·빌드 체인 없음. `app.js` + `health.js` 두 파일.
