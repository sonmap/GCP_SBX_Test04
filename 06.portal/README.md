# Sandbox 포탈 (infra-son01)

과제원과 운영자가 쓰는 화면입니다. 포탈에서 하는 모든 조작은 **요청 JSON 1건**이 되어 GCS 에 올라가고, Cloud Run(Provisioner)이 그 JSON 대로 처리합니다. 포탈은 GCP 자원을 직접 만들지 않습니다.

```mermaid
flowchart LR
    U[과제원 · 운영자] --> P[포탈 웹<br/>infra-son01 :8088]
    P <--> DB[(PostgreSQL<br/>sandbox_portal)]
    T[예약 실행기<br/>5분마다] --> P2[SCALE 요청]
    P -->|① request.json 업로드| G[GCS requests 버킷]
    P -->|② POST /provision<br/>③ GET /requests · /tasks| R[Cloud Run Provisioner]
    P2 --> G
    P2 --> R
```

## 할 수 있는 일

| 화면 | 기능 | 만들어지는 요청 (`action`) |
|---|---|---|
| 과제 | 내 과제 목록, 접속 주소, 시작·종료 버튼 | `UPDATE` (running 만 변경 → 바로 적용) |
| 과제 | 일괄 시작·종료 (선택 / 전체 / 종류별) — 운영자 | `SCALE` |
| 과제 상세 | CPU·메모리·디스크, 이미지, pip 패키지, 과제원, 시작·종료 시간, 자동 종료 예외 | `UPDATE` |
| 과제 상세 | 자원 현황 (실행 중인 Pod 와 요청 자원) | 조회 |
| 과제 상세 | JSON 직접 수정 (Pod 여러 개, 컨테이너 추가 등) — 운영자 | `UPDATE` |
| 과제 신청 | 새 과제 (GKE Pod 또는 GPU VM) — 운영자 | `CREATE` |
| 이미지 | 이미지 목록, 새 이미지 만들기 (바탕 이미지 + pip · apt) | `BUILD_IMAGE` |
| 요청 이력 | 모든 요청의 상태·단계·오류·요청 JSON | 조회 |
| (화면 없음) | 시작·종료 시간에 맞춰 자동 실행 | `SCALE` |

역할은 두 가지입니다. **운영자(admin)** 는 모든 과제와 모든 기능을 쓰고, **과제원(member)** 은 자신이 과제원으로 등록된 과제만 보고 바꿉니다.

## 화면 구성 (사내 분석 포탈 "상시 Sandbox" 형식)

| 화면 | 주소 | 구성 |
|---|---|---|
| 상시 Sandbox 목록 | `/` | 진행단계 · 요청일 · 검색 → 번호 · 과제코드 · 상시 Sandbox명 · 수행부서 · 대표관리자 · 대행여부 · 대행담당자 · 분석데이터유형 · 요청일 · 과제진행단계 (10개씩) |
| 상시 Sandbox 신청 | `/tasks/new` | 기본 정보 (과제 코드 + 중복확인 · Sandbox명 · 분석 데이터 유형 · 분석목적 · 활용계획 · 분석 기간 · 사업 부서) → 과제 인원 (대표관리자 · 인원 행 · 대행 여부) → Jupyter Hub 정보 (사용 여부 · Slot · vCPU / MEM / Disk) → 플랫폼 설정 (접어 둠). 버튼: 임시 저장 · 승인 요청 · 목록 |
| 신청 상세 | `/applications/<과제>` | 임시저장 · 승인대기 · 반려 · 실패 신청. 운영자: 승인 · 반려 |
| 과제 상세 | `/tasks/<과제>` | 기본정보 · 과제 인원 · Sandbox 정보 (시작 · 종료 · 변경) · 데이터 관리 · 분석 모형 · 진행 현황 · 종료·보관 |

| 과제진행단계 | 뜻 |
|---|---|
| 임시저장 · 승인대기 · 반려 | 포탈 안의 신청 (요청 JSON 은 아직 안 보냄) |
| 발의 | 승인되어 CREATE 요청을 보냄 · 생성 중 |
| 실패 | CREATE 가 거절 · 실패함 (신청 상세에서 "다시 신청") |
| 분석 · 보관 · 삭제 | 과제가 있음 (과제 문서의 lifecycle) |

승인 흐름: 과제원이 "승인 요청" → 승인대기 → 운영자 승인 → CREATE 제출. 운영자가 직접 신청하면 바로 제출(자체 승인). 분석 목적 · 기간 · 부서 · 인원 같은 업무 정보는 포탈 DB(`applications`)에만 두고, 요청 JSON 에는 과제 코드 · 이름 · 만료일(분석 기간 종료일) · 과제원만 들어감 (2.1 형식 그대로). BigQuery Only 는 노트북을 중지 상태로 만듦. 첨부파일은 시험 포탈에서 저장하지 않음.

## 먼저 되어 있어야 하는 것

| 항목 | 확인 |
|---|---|
| 2차 배포가 이미 동작 | `./03.sandbox_deploy/run-request.sh` 로 과제를 만들 수 있는 상태 |
| Test04 릴리스 게시 | `03.sandbox_deploy/README.md` 1번. 규격 2.1 을 처리하는 Provisioner 가 배포됨 |
| 1차 5-1 ~ 5-3 권한 | `02.infra-setup/infra-setup-commend.md` 5장 |
| VM 의 gcloud 로그인 | `user01@sonmap.net` 으로 로그인되어 있고 `sbx-manager` · `tf-manager` 를 가장할 수 있음 (run-request.sh 와 같은 조건) |

## 1. 설치

PostgreSQL, Python 가상환경, 데이터베이스, 서비스 2개(웹 · 예약 실행기)를 설치합니다. 다시 실행해도 설정과 데이터는 유지됩니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: infra-son01 (로컬) | 실행 계정: VM 로그인 사용자 (sudo 가능)
cd ~/GCP_SBX_Test04
git pull -q origin main
./06.portal/install.sh
```

마지막에 `active` 가 두 줄 나오면 설치가 끝난 것입니다.

## 2. 설정 값 채우기

`06.portal/config.json` 은 설치할 때 예시에서 복사됩니다. 아래 세 값을 채웁니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 06.portal/config.json | 실행 계정: VM 로그인 사용자
cd ~/GCP_SBX_Test04
export BILLING_ACCOUNT="019BE7-53DD39-AF5098"
export FOLDER_ID="154455658682"
export ADMIN_ACCOUNT="user01@sonmap.net"
python3 - "${BILLING_ACCOUNT}" "${FOLDER_ID}" "${ADMIN_ACCOUNT}" <<'PY'
import json, sys
path = "06.portal/config.json"
config = json.load(open(path, encoding="utf-8"))
config["billing_account"], config["folder_id"], config["gcloud_account"] = sys.argv[1:]
json.dump(config, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("billing_account, folder_id, gcloud_account 저장")
PY
sudo systemctl restart sandbox-portal.service
```

| 항목 | 뜻 |
|---|---|
| `billing_account`, `folder_id` | 새 과제 프로젝트를 만들 때 쓰는 결제 계정과 폴더 |
| `gcloud_account` | 포탈이 gcloud 를 실행할 계정 |
| `caller_service_account` | Cloud Run 을 호출할 때 가장하는 계정 (`sbx-manager`) |
| `areas` | 과제 종류. `provisioner-env.yaml` 의 `ALLOWED_AREAS` 와 같아야 합니다 |
| `names` | 과제 ID 로 그룹·프로젝트·버킷·경로 이름을 만드는 규칙. `provisioner-env.yaml` 의 규칙과 같아야 합니다 |
| `default_stop` | 과제에 종료 시간이 없을 때 쓰는 기본 종료 시각 |
| `sizes`, `gpu` | 신청 화면의 안내 값과 선택 목록 |

## 3. 계정 만들기

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04/06.portal | 대상: 포탈 DB | 실행 계정: VM 로그인 사용자
cd ~/GCP_SBX_Test04/06.portal
set -a && . ./.env && set +a
.venv/bin/python manage.py add-user user01@sonmap.net admin
```

비밀번호를 물어봅니다(10자 이상). 과제원 계정은 마지막 인자를 `member` 로 바꿔 만듭니다. 과제원의 이메일은 과제의 `identity.members` 에 있는 주소와 같아야 그 과제가 보입니다.

## 4. 접속 확인

```bash
# 실행 위치: infra-son01 | 대상: 포탈 (로컬 8088) | 실행 계정: VM 로그인 사용자
curl -s -o /dev/null -w "HTTP %{http_code}\n" http://127.0.0.1:8088/login
systemctl is-active sandbox-portal.service sandbox-portal-scheduler.timer
```

`HTTP 200` 이 나오면 정상입니다. PC 에서는 ALB 접속 시험 때와 같은 방식(SSH 포트 전달)으로 엽니다.

```bash
# 실행 위치: PC (PowerShell 은 gcloud.cmd) | 대상: infra-son01:8088 | 실행 계정: admin@sonmap.net
gcloud compute ssh infra-son01 --project=gcp-prod-edp-hub-vpchost --zone=asia-northeast3-b -- -L 8088:localhost:8088 -N
```

브라우저에서 `http://localhost:8088` 을 열고 3번에서 만든 계정으로 로그인한 뒤, **목록 새로 읽기**를 누르면 이미 만들어진 과제(task01 등)가 보입니다.

## 5. 예약 실행기

5분마다 실행되어 시작·종료 시간이 된 과제를 모아 `SCALE` 요청 1건으로 보냅니다.

| 규칙 | 내용 |
|---|---|
| 종료 시각 | 과제의 `workload.schedule.stop`. 없으면 `config.json` 의 `default_stop` (20:00) |
| 시작 시각 | 과제의 `workload.schedule.start`. 없으면 자동 시작 안 함 |
| 요일 | `workload.schedule.days`. 없으면 매일 |
| 예외 | `workload.schedule.exempt_until` 이 오늘 이후면 자동 종료 안 함 |
| 하루 한 번 | 종료(또는 시작)는 과제마다 하루에 한 번만 실행. 종료 후 과제원이 다시 시작하면 그날은 그대로 실행 |
| 실패 | 실패한 과제는 다음 실행(5분 뒤)에 다시 시도 |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04/06.portal | 대상: 포탈 예약 실행기 | 실행 계정: VM 로그인 사용자
cd ~/GCP_SBX_Test04/06.portal
set -a && . ./.env && set +a
.venv/bin/python scheduler.py --dry-run
journalctl -u sandbox-portal-scheduler.service -n 20 --no-pager
```

`--dry-run` 은 지금 시작·종료 대상이 되는 과제만 출력하고 요청은 보내지 않습니다.

## 6. 포탈 없이 같은 요청 보내기

포탈이 만드는 JSON 과 같은 예시가 `03.sandbox_deploy/03.1.request/examples/v21-*.json` 에 있습니다. 규격은 `03.sandbox_deploy/README.md` 의 "규격 2.1" 절을 봅니다.

## 구성 파일

| 파일 | 역할 |
|---|---|
| `app.py` | 화면과 요청 처리 (Flask) |
| `documents.py` | 요청 JSON 생성, 변경 항목 비교, 예약 규칙 |
| `provisioner.py` | GCS 업로드와 Cloud Run 호출 (gcloud 사용) |
| `db.py` | DB 테이블: `users`, `tasks`(과제 목록 사본), `requests`(요청 이력), `schedule_runs`(예약 실행 기록) |
| `scheduler.py` | 예약 실행기 |
| `manage.py` | DB 초기화, 계정 추가, 과제 목록 동기화 |
| `install.sh`, `systemd/` | 설치와 서비스 등록 |

과제의 실제 상태는 GCS 의 과제 문서(`tasks/<과제>/applied-request.json`)이고, DB 의 `tasks` 는 목록을 빨리 보여 주기 위한 사본입니다. 과제 상세와 변경은 항상 Provisioner 에서 현재 문서를 다시 읽어서 처리합니다.

## 아직 확인하지 못한 것

| 항목 | 상태 |
|---|---|
| 실제 GCP 와 연결한 동작 | 확인하지 않음. 단위 시험은 가짜 Provisioner 와 SQLite 로 수행 |
| `install.sh` | infra-son01 에서 실행해 보지 않음 |
| PostgreSQL 에서의 동작 | 확인하지 않음 (시험은 SQLite) |
| 사내 인증 연동 | 없음. 포탈 자체 계정(이메일 + 비밀번호)만 지원 |
| HTTPS | 없음. 8088 포트 HTTP. 실제 사용 전에는 앞단에 TLS 가 필요 |
| 승인 절차 | 없음. 포탈에서 낸 요청은 바로 승인된 것으로 처리 |

## API 명세 화면

상단 메뉴 **API 명세** (`/api-docs`). 포탈 개발자가 플랫폼에 요청할 수 있는 API · 요청 JSON 규격 · 응답 예 · 상태 값을 보여 줌.

| 기능 | 대상 |
|---|---|
| 화면 보기 · OpenAPI 파일 받기 (`/api-docs/openapi.json`) | 로그인한 모든 계정 |
| 조회 API 실행해 보기 (GET 만, 실제 플랫폼 호출) | 운영자 (`admin`) |

개발자 계정 추가: `.venv/bin/python manage.py add-user <이메일> member`

명세 원본은 `api_spec.py` 이며 요청 JSON 규격은 Provisioner 가 검사에 쓰는 `*.schema.json` 을 그대로 읽음. 바꾼 뒤 `python3 06.portal/api_spec.py` 로 `08.portal-guide/openapi.json` 을 다시 만듦.
