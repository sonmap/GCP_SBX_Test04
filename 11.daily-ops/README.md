# 매일 종료 · 시작 · 상태 확인

시험 환경을 하루 작업 끝에 **비용이 나가는 것만 멈추고**, 다음 날 **같은 상태로 다시 켜는** 절차. 데이터(과제 디스크 · 버킷 · 과제 문서 · 포탈 DB)는 지우지 않음.

| 구분 | 어디서 | 명령 | 걸리는 시간 |
|---|---|---|---|
| 1. 종료 | infra-son01 | `./03.sandbox_deploy/platform-pause.sh` | 3 ~ 5분 |
| 1-4. (선택) VM 중지 | PC PowerShell | `gcloud.cmd compute instances stop infra-son01 …` | 1분 |
| 2. 시작 | PC → infra-son01 | VM 시작 → `./03.sandbox_deploy/platform-resume.sh task01 task02` | 5 ~ 10분 |
| 3. PC 연결 | PC PowerShell 2개 | 포탈 터널 · Jupyter 터널 | 1분 |
| 4. 상태 확인 | infra-son01 | `./03.sandbox_deploy/platform-status.sh` | 30초 |

```mermaid
flowchart LR
  subgraph STOP["1. 종료 (platform-pause.sh)"]
    direction TB
    P1["과제 Pod 전체 중지<br/>(예외 과제 포함 · 디스크 유지)"] --> P2["ALB 전달 규칙 2개 삭제<br/>(URL 맵 · 백엔드 · 인증서 · IP 유지)"] --> P3["포탈 웹 · 예약 실행기<br/>PostgreSQL 중지"]
  end
  subgraph START["2. 시작 (platform-resume.sh)"]
    direction TB
    R0["PostgreSQL · 포탈 웹<br/>예약 실행기 시작"] --> R1["ALB 전달 규칙 2개 생성<br/>(없을 때만 · IP 172.31.96.2 그대로)"] --> R2["과제 Pod 시작<br/>(지정한 과제)"] --> R3["Pod 준비 대기<br/>→ 상태 출력"]
  end
  STOP -. "다음 날" .-> START
```

## 무엇이 멈추고 무엇이 남나

| 자원 | 종료 후 | 비용 |
|---|---|---|
| 과제 Pod (task01 · task02 · mig01 …) | Deployment 0개 | 없음 (Autopilot 은 Pod 단위 과금) |
| 과제 디스크 (PVC · 이전 디스크) | 그대로 | 디스크 용량만 |
| 내부 ALB 전달 규칙 (80 · 443) | 삭제 | 없음 |
| ALB URL 맵 · 백엔드 · 인증서 · 고정 IP | 그대로 | 없음 또는 미미 |
| 포탈 웹 · 예약 실행기 · PostgreSQL | 중지 (DB 파일 유지) | VM 을 켜 두면 VM 비용은 계속 |
| infra-son01 VM | 1-4 를 하면 중지 | 부팅 디스크만 |
| GKE 클러스터 · Cloud Run · Worker Pool | 그대로 | 클러스터 관리 요금만 (Cloud Run · Pool 은 쓸 때만) |

## 1. 종료

### 1-1 ~ 1-3. 한 번에 (infra-son01)

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 모든 과제 Pod · 내부 ALB 전달 규칙 · 포탈 서비스 | 실행 계정: user01@sonmap.net (VM 로그인 사용자 · sudo) | 가장: sbx-manager · tf-manager
cd ~/GCP_SBX_Test04
rm -f .git/ORIG_HEAD
git fetch -q origin main
git reset -q --hard origin/main
./03.sandbox_deploy/platform-pause.sh
```

| 단계 | 정상 출력 |
|---|---|
| 1/3 과제 Pod 중지 | `HTTP 200` · `"status": "SUCCEEDED"` · 과제별 `OK` → `남은 과제 Pod 0개` |
| 2/3 ALB 전달 규칙 | `삭제: fr-alb-sbxtest01-shared-http` · `삭제: fr-alb-sbxtest01-shared-https` (이미 없으면 `없음:`) |
| 3/3 서비스 중지 | `inactive inactive inactive` |
| 마지막 상태 | 서비스 `inactive` · 전달 규칙 `없음` · 과제 Pod `없음` · 과제별 `running=false` |

자동 종료 예외(`exempt_until`)가 걸린 과제도 같이 멈춤 (`v21-scale-all-force.json`). 다시 켤 때는 2-2 에서 과제를 이름으로 지정함.

### 1-4. (선택) infra-son01 VM 중지 · PC PowerShell

VM 안에서는 자기 자신을 멈추지 않음. 1-1 ~ 1-3 을 끝내고 PuTTY 창을 닫은 뒤 실행.

```powershell
# 실행 위치: PC PowerShell | 대상: infra-son01 | 실행 계정: admin@sonmap.net
gcloud.cmd compute instances stop infra-son01 --project=gcp-prod-edp-hub-vpchost --zone=asia-northeast3-b --account=admin@sonmap.net
gcloud.cmd compute instances list --project=gcp-prod-edp-hub-vpchost --account=admin@sonmap.net --format="table(name,status)"
```

| 정상 출력 |
|---|
| `infra-son01  TERMINATED` (GCP 의 "중지됨") |

### 1-5. PC 정리 (관리자 PowerShell)

```powershell
# 실행 위치: PC PowerShell (관리자) | 대상: hosts 파일 | 실행 계정: PC 관리자
(Get-Content "$env:SystemRoot\System32\drivers\etc\hosts") | Where-Object { $_ -notmatch "sbx\.sonmap\.net" } | Set-Content "$env:SystemRoot\System32\drivers\etc\hosts"; ipconfig /flushdns
```

"사용 중" 오류가 나면 몇 초 뒤 다시 실행.

## 2. 시작

### 2-1. infra-son01 VM 시작 · PC PowerShell (1-4 를 했을 때만)

```powershell
# 실행 위치: PC PowerShell | 대상: infra-son01 | 실행 계정: admin@sonmap.net
gcloud.cmd compute instances start infra-son01 --project=gcp-prod-edp-hub-vpchost --zone=asia-northeast3-b --account=admin@sonmap.net
```

| 정상 출력 |
|---|
| `Updated [...infra-son01]` · 1분 뒤 SSH 가능 |

VM 이 켜지면 PostgreSQL · 포탈은 자동 시작으로 설정되어 있음. 2-2 가 한 번 더 확인 · 시작함.

### 2-2. 서비스 · ALB · 과제 Pod 시작 (infra-son01)

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 포탈 서비스 · 내부 ALB 전달 규칙 · 과제 Pod | 실행 계정: user01@sonmap.net (VM 로그인 사용자 · sudo) | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
rm -f .git/ORIG_HEAD
git fetch -q origin main
git reset -q --hard origin/main
./03.sandbox_deploy/platform-resume.sh task01 task02
```

켤 과제를 뒤에 이름으로 나열함 (예: `task01 task02 mig01`). 생략하면 task01 만.

| 단계 | 정상 출력 | 다르면 |
|---|---|---|
| 0/3 서비스 | `active active active` | `journalctl -u sandbox-portal.service -n 30 --no-pager` |
| 1/3 ALB | `Created …fr-alb-sbxtest01-shared-http` · `…-https` (이미 있으면 `있음:`) · IP `172.31.96.2` | 오류 줄 |
| 2/3 과제 시작 | 과제별 `"mode": "direct"` · `SUCCEEDED` | `HTTP 400`: 과제 이름 확인 |
| 3/3 Pod 대기 | `Pod n개 중 준비 안 됨 0개` (큰 이미지는 5분 넘게 걸릴 수 있음) | 5분 후에도 준비 안 됨: 4 의 상태 확인 |
| 마지막 상태 | 서비스 `active` · 포탈 `HTTP 200` · 전달 규칙 2개 · Pod `1/1 Running` · `running=true` | |

저녁 시험이면: 종료 시각(기본 20:00) 이후 예약 실행기가 다시 끌 수 있음. 오늘 계속 쓸 과제는 `./03.sandbox_deploy/update-task.sh <과제> exempt_until=<내일 날짜>`.

## 3. PC 연결 (PowerShell 2개)

창 2개에 하나씩 실행. 뜨는 **PuTTY 창은 닫지 않음**.

### 3-1. 포탈 (일반 PowerShell)

```powershell
# 실행 위치: PC PowerShell | 대상: infra-son01:8088 (포탈) | 실행 계정: admin@sonmap.net
gcloud.cmd compute ssh infra-son01 --project=gcp-prod-edp-hub-vpchost --zone=asia-northeast3-b --account=admin@sonmap.net --tunnel-through-iap -- -L 18088:localhost:8088
```

브라우저: `http://localhost:18088` → `user01@sonmap.net` 로그인.

### 3-2. Jupyter (관리자 PowerShell)

첫 줄은 hosts 에 `127.0.0.1 sbx.sonmap.net` 추가 (1-5 로 지웠을 때만 다시).

```powershell
# 실행 위치: PC PowerShell (관리자) | 대상: hosts 파일 · 내부 ALB 172.31.96.2:443 | 실행 계정: PC 관리자 · admin@sonmap.net
Add-Content -Path "$env:SystemRoot\System32\drivers\etc\hosts" -Value "127.0.0.1 sbx.sonmap.net"; ipconfig /flushdns
gcloud.cmd compute ssh infra-son01 --project=gcp-prod-edp-hub-vpchost --zone=asia-northeast3-b --account=admin@sonmap.net --tunnel-through-iap -- -L 443:172.31.96.2:443
```

브라우저: `https://sbx.sonmap.net/general/task01/` (포트 없이 · 이 이름 그대로).

| 증상 | 원인 · 조치 |
|---|---|
| `bind … Address already in use` | 같은 포트 터널이 이미 열려 있음 → 이전 PuTTY 창을 닫고 다시 |
| `-L 18088:localhost:8088,` 처럼 끝에 쉼표 | 쉼표 없이 입력 (쉼표가 붙으면 포트 설정이 틀어짐) |
| 포탈 연결 거부 | VM 재시작 후 터널이 끊김 → 3-1 다시 · 4 에서 포탈 `HTTP 200` 확인 |
| Jupyter `no healthy upstream` | Pod 준비 전 → 4 의 과제 Pod `1/1` 확인 후 새로 고침 |
| Jupyter "연결할 수 없음" | ALB 전달 규칙 없음 → 2-2 다시 · 3-2 터널 확인 |
| 이전 과제(IMAGE 방식) 로그인 | 포탈 과제 화면 → "로그인 토큰 보기" |

## 4. 상태 확인 (언제든 · 읽기 전용)

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 포탈 서비스 · 내부 ALB · 과제 Pod · 과제 문서 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/platform-status.sh
```

| 항목 | 켜진 상태 | 꺼진 상태 |
|---|---|---|
| `postgresql` · `sandbox-portal.service` · `sandbox-portal-scheduler.timer` | `active` | `inactive` |
| 포탈 `http://127.0.0.1:18088/login` | `HTTP 200` | `HTTP 000` |
| 내부 ALB 전달 규칙 | `fr-alb-sbxtest01-shared-http 172.31.96.2 80-80` · `…-https … 443-443` | `없음 (삭제됨 · 접속 불가 · 비용 없음)` |
| 과제 Pod | `sbx-general-task01 jupyter-… 1/1 Running` | `없음 (모두 중지)` |
| 과제별 running | `running=true` + 접속 주소 | `running=false` |

VM 이 꺼져 있는지(PC에서):

```powershell
# 실행 위치: PC PowerShell | 대상: infra-son01 (읽기 전용) | 실행 계정: admin@sonmap.net
gcloud.cmd compute instances list --project=gcp-prod-edp-hub-vpchost --account=admin@sonmap.net --format="table(name,status)"
```

## 참고

| 항목 | 내용 |
|---|---|
| 스크립트 | `03.sandbox_deploy/platform-pause.sh` · `platform-resume.sh` · `platform-status.sh` |
| 일괄 중지 요청 | `03.sandbox_deploy/03.1.request/examples/v21-scale-all-force.json` (예외 과제 포함). 예외 과제를 남기려면 `v21-scale-all.json` |
| 삭제한 전달 규칙 설정 | `.local/fr-alb-sbxtest01-shared-http.json` · `…-https.json` (다시 만들 때는 스크립트가 같은 값으로 생성) |
| 포탈 DB | 서비스만 멈춤. 계정 · 요청 이력은 그대로 |
| 데이터 지우기 | 이 절차에는 없음. 과제 · 디스크 삭제는 별도로 판단 |
| 오래 안 쓸 과제 | 중지 대신 종료·보관(ARCHIVE): 스냅샷 + ALB 경로 제거, 복원 가능 (포탈 과제 화면 · e2e T20) |
| 매일 점검 (선택) | `./03.sandbox_deploy/ops-check.sh alb` · `./03.sandbox_deploy/ops-check.sh drift-wait` (결과가 IN_SYNC 가 아니면 종료 코드 2) |
