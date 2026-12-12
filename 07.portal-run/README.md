# Sandbox 포탈 · Cloud Run 판 (07.portal-run)

`06.portal`(VM 에 설치하는 시험 포탈)을 **Cloud Run** 에서 돌도록 바꾼 것. 화면 · 요청 JSON · 승인 흐름은 06 과 같고, 아래 네 가지가 바뀜.

| 항목 | 06.portal (VM) | 07.portal-run (Cloud Run) |
|---|---|---|
| 로그인 | 포탈 자체 계정 (이메일 · 비밀번호, `users` 테이블) | **Okta** (OpenID Connect). 포탈은 계정 · 비밀번호를 두지 않음 |
| 저장소 | PostgreSQL 테이블 5개 | **Cloud Storage 버킷** (포탈 전용 1개, JSON 파일) — DB 없음 |
| 플랫폼 호출 | 사람 계정이 `sbx-manager` 를 가장해 `gcloud` 실행 | 포탈 **Cloud Run 서비스 계정**이 직접 업로드 · 호출 (gcloud 없음) |
| 예약 실행 | systemd 타이머 5분 | **Cloud Scheduler** 5분 → `POST /internal/schedule` |
| 접속 | VM `:8088` HTTP + SSH 포트 전달 | 기존 공유 내부 ALB 에 **경로 1개 추가** `https://sbx.sonmap.net/portal/` (인증서 · DNS · 방화벽 그대로) |
| 과제 이전 화면 | 있음 (`migrate-task.sh` · kubectl) | **제외** (컨테이너에서 실행 불가). 이전은 `03.sandbox_deploy/migrate-task.sh` 로 |
| JupyterLab 토큰 보기 | 있음 (kubectl) | 제외 |

```mermaid
flowchart LR
    PC[사용자 PC] -->|"https://sbx.sonmap.net/portal/"| ALB[공유 내부 ALB<br/>urlmap-alb-sbxtest01-shared]
    PC -.->|로그인| OKTA[Okta]
    ALB -->|"/portal/* (서버리스 NEG)"| RUN[Cloud Run<br/>run-sbxtest01-portal]
    ALB -->|"/general/task01/* …"| JUP[과제 Jupyter]
    RUN -.->|code 교환| OKTA
    RUN <-->|신청 · 이력 · 예약 표식| PB[(gs://…-sbxtest01-portal)]
    RUN -->|① approved/요청번호/request.json| RB[(gs://…-sbxtest01-requests)]
    RUN -->|② POST /provision · ③ GET /requests · /tasks| PROV[Cloud Run<br/>run-sbxtest01-provisioner]
    RUN -->|최신 릴리스 읽기| BB[(gs://…-sbxtest01-bundles)]
    SCH[Cloud Scheduler<br/>5분] -->|"POST /internal/schedule (OIDC)"| RUN
    SM[Secret Manager] -.->|config · 세션 키 · Okta 비밀값| RUN
```

## 파일

| 파일 | 역할 | 06 대비 |
|---|---|---|
| `app.py` | 화면과 요청 처리 (Flask) | 로그인 · 예약 입구 · 경로 접두어 · 이전 화면 제거 |
| `auth.py` | 로그인 3방식 (`okta` · `fixed` · `dev`), 역할 판정 | 새 파일 |
| `db.py` | 버킷 저장소 (함수 이름은 06 의 DB 모듈과 같음) | PostgreSQL → Cloud Storage |
| `gcp.py` | 메타데이터 서버 토큰, Cloud Storage JSON API, Scheduler 토큰 확인 (표준 라이브러리만) | 새 파일 |
| `provisioner.py` | 요청 업로드 · Provisioner 호출 · 최신 릴리스 | gcloud → 서비스 계정 직접 |
| `scheduler.py` | 예약 시작 · 종료 규칙 (06 과 같음) | 실행 주체만 바뀜 |
| `documents.py`, `api_spec.py`, `templates/` | 요청 JSON 생성 · API 명세 · 화면 | 그대로 (로그인 · 메뉴만 수정) |
| `Dockerfile`, `cloudbuild.yaml`, `wsgi.py` | 이미지 (저장소 루트에서 빌드) | 새 파일 (`install.sh` · `systemd/` 대신) |
| `alb_route.py` | 공유 URL Map 에 `/portal/` 경로 추가 · 삭제 (과제 경로와 같은 병합 방식) | 새 파일 |
| `config.example.json` | 설정 예시 → Secret Manager 에 올려 파일로 붙임 | 항목 추가 · 삭제 (아래) |

## 버킷 안의 배치 (DB 대신)

| 06 테이블 | 07 | 내용 |
|---|---|---|
| `users` | 없음 | 계정은 Okta. 역할은 설정의 `admin_emails` (운영자), 나머지는 과제원 |
| `tasks` | `cache/tasks.json` | 과제 목록 사본 (목록 새로 읽기 · 요청 완료 때 다시 씀). 원본은 Provisioner |
| `requests` | `requests/<요청번호>.json` | 요청자 · 메모 · 요청 JSON · 마지막 결과. 목록 화면은 객체 메타데이터만 읽음 |
| `applications` | `applications/<과제>.json` | 신청서 · 상태 · 반려 사유 (포탈에만 있는 유일한 업무 데이터) |
| `schedule_runs` | `schedule/<날짜>/<과제>-<start\|stop>` | 빈 표식 파일. "없을 때만 생성" 으로 하루 한 번 |

모든 다시 쓰기는 "읽은 세대(generation)와 같을 때만 저장" 조건으로 함. 다른 인스턴스가 먼저 썼으면 다시 읽고 재시도하므로 덮어쓰기가 없음. 요청 JSON 은 "없을 때만 생성" 이라 한 번 올린 요청은 바뀌지 않음.

| 규모 | 동작 |
|---|---|
| 신청서 수백 건 | 목록 화면에서 16개씩 병렬로 읽음. 문제없음 |
| 요청 이력 수천 건 | 목록은 메타데이터만 나열하므로 수천 건까지 가능. 더 늘면 수명 주기 규칙(예: 1년 뒤 삭제)을 버킷에 검 |

## 설정

`config.example.json` 을 복사해 값을 채운 뒤 Secret Manager 에 올림(4-3). 06 과 달라진 항목만 표시.

| 항목 | 뜻 |
|---|---|
| `portal_bucket` | 포탈 전용 버킷 (새로 만듦, 2-1) |
| `provisioner_url` | Provisioner 주소 (`gcloud run deploy` 에서 환경 값 `PORTAL_PROVISIONER_URL` 로도 줄 수 있음) |
| `provisioner_audience` | ID 토큰 대상. 비우면 `provisioner_url` |
| `caller_service_account` | API 명세 화면에 표시하는 호출 계정 (= 포탈 서비스 계정) |
| `admin_emails` | 운영자 이메일. 나머지 로그인 사용자는 과제원 |
| `login_domains` | 로그인할 수 있는 이메일 도메인 (비우면 `member_domains`) |
| `scheduler_audience`, `scheduler_callers` | `/internal/schedule` 이 받는 토큰의 대상 주소와 호출 계정 |
| ~~`gcloud_account`~~, ~~`describe_service_account`~~ | 삭제 (gcloud 를 쓰지 않음) |

환경 값 (Cloud Run 배포 때 지정):

| 이름 | 값 |
|---|---|
| `AUTH_MODE` | `okta` (기본) · `fixed` · `dev` |
| `OKTA_ISSUER`, `OKTA_CLIENT_ID` | Okta 앱 값. `OKTA_CLIENT_SECRET` 은 Secret Manager 에서 |
| `PORTAL_BASE_URL` | `https://sbx.sonmap.net/portal` (Okta 콜백 = 이 주소 + `/auth/callback`) |
| `PORTAL_PATH_PREFIX` | `/portal` |
| `PORTAL_SECRET_KEY` | 세션 서명 키 (Secret Manager). 없으면 Cloud Run 에서 시작하지 않음 |
| `PORTAL_FIXED_USER` | `AUTH_MODE=fixed` 일 때 모든 접속자를 이 운영자로 봄 |

| 로그인 방식 | 언제 |
|---|---|
| `okta` | 정상 운영. Okta 앱(웹, 인가 코드 방식) 등록 필요 |
| `fixed` | Okta 앱 등록 전, **운영자만** 쓰는 기간. 로그인 화면 없이 `PORTAL_FIXED_USER` 로 동작하므로 ALB 앞 방화벽이 운영자 대역만 열려 있어야 함 |
| `dev` | PC 에서 로컬 실행. Cloud Run 에서는 시작하지 않음 |

## 0. 공통 변수

아래 블록들은 모두 이 변수를 씀. 새 터미널마다 먼저 실행.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 없음 (변수만) | 실행 계정: 없음
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform"
export PORTAL_SERVICE="run-sbxtest01-portal"
export PORTAL_SA="sa-sbxtest01-portal@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
export CRON_SA="sa-sbxtest01-portal-cron@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
export PORTAL_BUCKET="${SBX_GKE_PROJECT}-sbxtest01-portal"
export REQUEST_BUCKET="${SBX_GKE_PROJECT}-sbxtest01-requests"
export BUNDLE_BUCKET="${SBX_GKE_PROJECT}-sbxtest01-bundles"
export PROVISIONER="run-sbxtest01-provisioner"
export URL_MAP="urlmap-alb-sbxtest01-shared"
export PORTAL_HOST="sbx.sonmap.net"
export PORTAL_PATH="/portal"
export PORTAL_NEG="neg-sbxtest01-portal"
export PORTAL_BES="bes-alb-sbxtest01-portal"
```

| 운영(Test05)으로 옮길 때 바꾸는 값 | 예 |
|---|---|
| 프로젝트 · 계정 | `gcp-prod-dlk-l2comn`, `sa-l2comn-terraform` |
| 이름의 `sbxtest01` | `sbx01` (`run-sbx01-portal`, `gcp-prod-dlk-l2comn-sbx01-portal` …) |
| 이미지 저장소 | `gcp-prod-dlk-l2comn/ar-dlk-sbx-images` |
| 도메인 | `lguplus.co.kr` |

## 1. 서비스 계정 2개

| 계정 | 쓰는 곳 |
|---|---|
| `sa-sbxtest01-portal` | 포탈 Cloud Run 실행 계정. 버킷 3개 · Provisioner 호출 · Secret 읽기 |
| `sa-sbxtest01-portal-cron` | Cloud Scheduler 가 `/internal/schedule` 을 부를 때 토큰을 발급받는 계정. 권한 없음 |

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net
for sa in sa-sbxtest01-portal sa-sbxtest01-portal-cron; do
  email="${sa}@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
  if gcloud iam service-accounts describe "$email" --project="${SBX_GKE_PROJECT}" \
       --account="${ADMIN_ACCOUNT}" --format='value(email)' 2>/dev/null; then
    echo "exists: $email"
  else
    gcloud iam service-accounts create "$sa" --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}"
  fi
done
# 배포 · Scheduler 생성 때 tf-manager 가 두 계정을 지정할 수 있게
for sa in "${PORTAL_SA}" "${CRON_SA}"; do
  gcloud iam service-accounts add-iam-policy-binding "$sa" --project="${SBX_GKE_PROJECT}" \
    --member="serviceAccount:${TF_MANAGER}" --role=roles/iam.serviceAccountUser --account="${ADMIN_ACCOUNT}"
done
```

## 2. 포탈 버킷과 권한

### 2-1. 포탈 버킷

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
gcloud storage buckets describe "gs://${PORTAL_BUCKET}" --format='value(name)' \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
|| gcloud storage buckets create "gs://${PORTAL_BUCKET}" --project="${SBX_GKE_PROJECT}" \
  --location="${REGION}" --uniform-bucket-level-access --public-access-prevention \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
# 잘못 지우거나 덮어쓴 신청서를 되살릴 수 있게
gcloud storage buckets update "gs://${PORTAL_BUCKET}" --versioning \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

### 2-2. 버킷 권한

| 버킷 | 역할 | 이유 |
|---|---|---|
| 포탈 버킷 | `roles/storage.objectUser` | 신청서 · 이력 · 표식 읽기 · 쓰기 · 삭제 |
| 요청 버킷 | `roles/storage.objectCreator` | `approved/<번호>/request.json` 만들기 (덮어쓰기 없음) |
| 번들 버킷 | `roles/storage.objectViewer` | 최신 릴리스(`platform-releases/*/release.json`) 읽기 |

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 (버킷 3개) | 실행 계정: user01@sonmap.net | 가장: tf-manager
gcloud storage buckets add-iam-policy-binding "gs://${PORTAL_BUCKET}" --member="serviceAccount:${PORTAL_SA}" \
  --role=roles/storage.objectUser --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
gcloud storage buckets add-iam-policy-binding "gs://${REQUEST_BUCKET}" --member="serviceAccount:${PORTAL_SA}" \
  --role=roles/storage.objectCreator --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
gcloud storage buckets add-iam-policy-binding "gs://${BUNDLE_BUCKET}" --member="serviceAccount:${PORTAL_SA}" \
  --role=roles/storage.objectViewer --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

### 2-3. Provisioner 호출 권한

`sbx-manager` 대신 포탈 계정이 Provisioner 를 부름 (02.infra-setup 3-21 의 "운영" 행).

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
gcloud run services add-iam-policy-binding "${PROVISIONER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --member="serviceAccount:${PORTAL_SA}" --role=roles/run.invoker \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

## 3. 이미지 빌드

edge AR 쓰기는 `tf-manager` 만 가능 (02.infra-setup 3-11). 빌드는 저장소 루트에서 (요청 규격 파일을 같이 넣음).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 (Cloud Build) → edge AR | 실행 계정: user01@sonmap.net | 가장: tf-manager | 워크로드 실행: tf-manager
cd ~/GCP_SBX_Test04
git pull -q origin main
export TAG="git-$(git rev-parse --short HEAD)"
gcloud builds submit . --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" \
  --gcs-source-staging-dir="gs://${SBX_GKE_PROJECT}-sbxtest01-build-source/source" \
  --config=07.portal-run/cloudbuild.yaml --substitutions=_TAG="${TAG}",_IMAGE_REPO="${AR_REPO}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
echo "image: ${AR_REPO}/run-sbxtest01-portal:${TAG}"
```

Cloud Run 이 이 이미지를 받으려면 Cloud Run 서비스 에이전트에 edge AR 읽기 권한이 있어야 함. Provisioner 때 3-12 에서 이미 줬으면 추가 작업 없음.

## 4. Secret 3개

| Secret | 내용 | 값 넣는 사람 |
|---|---|---|
| `sec-sbxtest01-portal-config` | `config.json` 전체 (결제 계정 · 폴더 · 운영자 목록 포함) | 운영자 (user01) |
| `sec-sbxtest01-portal-session-key` | 세션 서명 키 (무작위 64자) | 운영자 (user01) |
| `sec-sbxtest01-portal-okta-secret` | Okta 앱 Client Secret | 관리자 (admin, Cloud Shell) — `fixed` 로 시작하면 나중에 |

### 4-1. Secret 만들기 · 읽기 권한

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
for name in sec-sbxtest01-portal-config sec-sbxtest01-portal-session-key sec-sbxtest01-portal-okta-secret; do
  gcloud secrets describe "$name" --project="${SBX_GKE_PROJECT}" --format='value(name)' \
    --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  || gcloud secrets create "$name" --project="${SBX_GKE_PROJECT}" --replication-policy=user-managed \
    --locations="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
  gcloud secrets add-iam-policy-binding "$name" --project="${SBX_GKE_PROJECT}" \
    --member="serviceAccount:${PORTAL_SA}" --role=roles/secretmanager.secretAccessor \
    --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
done
```

### 4-2. 세션 키

```bash
# 실행 위치: infra-son01 | 대상: Secret sec-sbxtest01-portal-session-key | 실행 계정: user01@sonmap.net | 가장: tf-manager
python3 -c 'import secrets; print(secrets.token_hex(32), end="")' | \
  gcloud secrets versions add sec-sbxtest01-portal-session-key --project="${SBX_GKE_PROJECT}" --data-file=- \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

### 4-3. 설정 파일

`provisioner_url` 을 Provisioner 주소로, `billing_account` · `folder_id` · `admin_emails` 를 실제 값으로 채워 올림. 설정을 바꿀 때도 이 블록을 다시 실행한 뒤 5장의 배포를 다시 하면 새 버전이 붙음.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Secret sec-sbxtest01-portal-config | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
export BILLING_ACCOUNT="019BE7-53DD39-AF5098"
export FOLDER_ID="154455658682"
export PROVISIONER_URL="$(gcloud run services describe "${PROVISIONER}" --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --format='value(status.url)' --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}")"
export PORTAL_URL_RUN=""   # 5장 배포 뒤 다시 실행할 때 run.app 주소가 채워짐
PORTAL_URL_RUN="$(gcloud run services describe "${PORTAL_SERVICE}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --format='value(status.url)' --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" 2>/dev/null || true)"
python3 - "$BILLING_ACCOUNT" "$FOLDER_ID" "$PROVISIONER_URL" "$PORTAL_URL_RUN" "$CRON_SA" "$PORTAL_SA" "$PORTAL_BUCKET" <<'PY' > /tmp/portal-config.json
import json, sys
billing, folder, provisioner, portal_run, cron, portal_sa, bucket = sys.argv[1:]
config = json.load(open("07.portal-run/config.example.json", encoding="utf-8"))
config.update(billing_account=billing, folder_id=folder, provisioner_url=provisioner, portal_bucket=bucket,
              caller_service_account=portal_sa, scheduler_callers=[cron],
              scheduler_audience=(portal_run + "/internal/schedule") if portal_run else "")
print(json.dumps(config, ensure_ascii=False, indent=2))
PY
grep -E '"(provisioner_url|portal_bucket|scheduler_audience|admin_emails)"' -A1 /tmp/portal-config.json
gcloud secrets versions add sec-sbxtest01-portal-config --project="${SBX_GKE_PROJECT}" \
  --data-file=/tmp/portal-config.json --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
rm -f /tmp/portal-config.json
```

처음 실행 때는 `scheduler_audience` 가 빈 값임. 5장 배포 뒤 이 블록을 한 번 더 실행해 채움.

### 4-4. Okta 비밀값 (Okta 앱 등록 뒤)

```bash
# 실행 위치: Cloud Shell | 대상: Secret sec-sbxtest01-portal-okta-secret | 실행 계정: admin@sonmap.net (값 추가 권한)
read -rsp "Okta client secret: " OKTA_SECRET && echo
printf '%s' "$OKTA_SECRET" | gcloud secrets versions add sec-sbxtest01-portal-okta-secret \
  --project=gcp-sbx-gke01 --data-file=- && unset OKTA_SECRET
```

| Okta 앱 등록 값 (인증 담당에 요청) | 값 |
|---|---|
| 종류 | Web, Authorization Code, Client Secret (Basic) |
| Sign-in redirect URI | `https://sbx.sonmap.net/portal/auth/callback` |
| Scope | `openid email profile` |
| 받을 값 | Issuer 주소, Client ID, Client Secret |

## 5. Cloud Run 배포

| 옵션 | 이유 |
|---|---|
| `--ingress=internal-and-cloud-load-balancing` | 사용자는 내부 ALB 로만, Cloud Scheduler 는 같은 프로젝트라 내부로 들어옴 |
| `--no-invoker-iam-check` | 사용자는 Google 계정이 아니라 Okta 로 로그인. `allUsers` 바인딩 없이 IAM 검사를 끔 (조직 정책상 allUsers 금지여도 가능). 대신 접근은 ingress · ALB 방화벽 · Okta 로 막음 |
| `--service-account` | 포탈 계정 (1장) |
| `--set-secrets` | 설정 파일은 `/etc/portal/config.json` 으로, 키 · Okta 비밀값은 환경 값으로 |
| `--max-instances=2` | 사용자가 적음. 상태는 버킷에 있으므로 2개여도 문제없음 |
| VPC 출구 (선택) | 이 시험 환경의 Provisioner 는 `--ingress=all` 이라 필요 없음. Provisioner 가 `internal` 이면 `--network` · `--subnet` · `--vpc-egress=private-ranges-only` 추가 (VPC 담당 확인) |

Okta 앱 등록 전에는 `AUTH_MODE=fixed` 로 시작함 (운영자 대역만 접속 가능할 때만).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager | 워크로드 실행: sa-sbxtest01-portal
cd ~/GCP_SBX_Test04
export TAG="git-$(git rev-parse --short HEAD)"
export AUTH_ENV="AUTH_MODE=fixed,PORTAL_FIXED_USER=user01@sonmap.net"
# Okta 등록 뒤:
# export AUTH_ENV="AUTH_MODE=okta,OKTA_ISSUER=https://<okta 주소>/oauth2/default,OKTA_CLIENT_ID=<client id>"
# export OKTA_SECRET_ENV=",OKTA_CLIENT_SECRET=sec-sbxtest01-portal-okta-secret:latest"
gcloud run deploy "${PORTAL_SERVICE}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --image="${AR_REPO}/run-sbxtest01-portal:${TAG}" --service-account="${PORTAL_SA}" \
  --ingress=internal-and-cloud-load-balancing --no-invoker-iam-check \
  --cpu=1 --memory=512Mi --concurrency=40 --min-instances=0 --max-instances=2 --timeout=330 \
  --set-env-vars="${AUTH_ENV},PORTAL_BASE_URL=https://${PORTAL_HOST}${PORTAL_PATH},PORTAL_PATH_PREFIX=${PORTAL_PATH}" \
  --set-secrets="/etc/portal/config.json=sec-sbxtest01-portal-config:latest,PORTAL_SECRET_KEY=sec-sbxtest01-portal-session-key:latest${OKTA_SECRET_ENV:-}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

마지막에 `Service URL: https://run-sbxtest01-portal-….run.app` 이 나오면 됨. 4-3 블록을 다시 실행해 `scheduler_audience` 를 채우고 위 배포를 한 번 더 실행함.

## 6. 예약 실행 (Cloud Scheduler)

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
export PORTAL_URL_RUN="$(gcloud run services describe "${PORTAL_SERVICE}" --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --format='value(status.url)' --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}")"
gcloud scheduler jobs describe job-sbxtest01-portal-schedule --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --format='value(name)' --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
|| gcloud scheduler jobs create http job-sbxtest01-portal-schedule --project="${SBX_GKE_PROJECT}" \
  --location="${REGION}" --schedule="*/5 * * * *" --time-zone="Asia/Seoul" \
  --uri="${PORTAL_URL_RUN}/internal/schedule" --http-method=POST \
  --oidc-service-account-email="${CRON_SA}" --oidc-token-audience="${PORTAL_URL_RUN}/internal/schedule" \
  --attempt-deadline=300s --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
# 지금 한 번 실행해 보고 결과 확인
gcloud scheduler jobs run job-sbxtest01-portal-schedule --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
sleep 30
# 결과는 작업 상태로 확인 (tf-manager 에는 로그 조회 권한이 없음)
gcloud scheduler jobs describe job-sbxtest01-portal-schedule --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --format='yaml(state,schedule,lastAttemptTime,status,httpTarget.uri)' \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

`tf-manager` 에 `roles/cloudscheduler.admin` 이 없으면 생성이 `PERMISSION_DENIED` 로 실패함. 프로젝트 IAM 에 한 번 추가함 (작업 3개까지는 결제 계정당 무료 · 실행 횟수는 과금 없음).

```bash
# 실행 위치: infra-son01 (거부되면 Cloud Shell) | 대상: gcp-sbx-gke01 (프로젝트 IAM 1건 추가) | 실행 계정: user01@sonmap.net (거부되면 admin@sonmap.net)
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/cloudscheduler.admin --condition=None --account="${ADMIN_ACCOUNT}"
```

`status: {}` (또는 `status` 줄 없음) 이고 `lastAttemptTime` 이 있으면 정상. `status.code: 7` 이면 포탈이 403 으로 거부한 것. 로그(콘솔의 Cloud Run 로그 탭)에는 `schedule: {'start': [...], 'stop': [...], ...}` 가 찍힘. 거부(`403`)이면 4-3 의 `scheduler_audience` 가 비었거나 Scheduler 의 `--oidc-token-audience` 와 다름. 06 포탈의 systemd 타이머가 돌고 있으면 **같은 과제를 두 번 끄지 않도록** VM 의 타이머를 먼저 끔 (`sudo systemctl disable --now sandbox-portal-scheduler.timer`).

## 7. 공유 내부 ALB 에 `/portal/` 경로 추가

과제 Jupyter 와 같은 주소 · 인증서 · 방화벽을 씀. 새 DNS 이름이나 인증서는 필요 없음.

### 7-1. 서버리스 NEG · 백엔드 서비스

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
gcloud compute network-endpoint-groups describe "${PORTAL_NEG}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --format='value(name)' --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
|| gcloud compute network-endpoint-groups create "${PORTAL_NEG}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --network-endpoint-type=serverless --cloud-run-service="${PORTAL_SERVICE}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
gcloud compute backend-services describe "${PORTAL_BES}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --format='value(name)' --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
|| { gcloud compute backend-services create "${PORTAL_BES}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
       --load-balancing-scheme=INTERNAL_MANAGED --protocol=HTTPS \
       --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" &&
     gcloud compute backend-services add-backend "${PORTAL_BES}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
       --network-endpoint-group="${PORTAL_NEG}" --network-endpoint-group-region="${REGION}" \
       --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"; }
```

### 7-2. URL Map 경로 규칙

과제 경로를 넣는 Provisioner 와 같은 병합 함수를 써서 `/portal`, `/portal/*` 규칙 하나만 더함. 먼저 `--dry-run` 으로 바뀔 URL Map 을 보고, 이상 없으면 다시 실행.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 (URL Map) | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
export CLOUDSDK_CORE_ACCOUNT="${ADMIN_ACCOUNT}" CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT="${TF_MANAGER}"
python3 07.portal-run/alb_route.py --project="${SBX_GKE_PROJECT}" --region="${REGION}" --url-map="${URL_MAP}" \
  --host="${PORTAL_HOST}" --path="${PORTAL_PATH}/" --backend="${PORTAL_BES}" --dry-run
# 확인 뒤:
# python3 07.portal-run/alb_route.py ... (같은 인자, --dry-run 없이)
unset CLOUDSDK_CORE_ACCOUNT CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT
```

되돌릴 때는 같은 인자에 `--remove`.

### 7-3. 접속 확인

PC 에서는 `10.pc-connect` 의 방식(443 포트 전달 + hosts) 그대로 `https://sbx.sonmap.net/portal/` 을 엶.

```bash
# 실행 위치: infra-son01 | 대상: 내부 ALB 172.31.96.2 | 실행 계정: 불필요
curl -sk -o /dev/null -w "health HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/portal/health
curl -sk -o /dev/null -w "login  HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/portal/login
```

`200` 이 두 번이면 정상. `no healthy upstream` 이면 7-1 의 NEG 가 서비스 이름과 맞는지 확인.

## 로컬 실행 (PC, GCP 없이 화면 확인)

```bash
# 실행 위치: PC · 저장소 루트 | 대상: 로컬 | 실행 계정: 불필요
pip install Flask==3.1.2
cd 07.portal-run
AUTH_MODE=dev PORTAL_BUCKET=memory PORTAL_PROVISIONER_URL=http://127.0.0.1:9 python3 app.py
# 브라우저: http://127.0.0.1:8080  (운영자 이메일: config.example.json 의 admin_emails)
```

Provisioner 에 닿지 않으므로 목록 · 이미지는 비어 보이고 요청은 거절로 기록됨. 화면 배치 확인용.

## 확인한 것 · 아직 확인하지 못한 것

| 항목 | 상태 |
|---|---|
| 06 포탈의 화면 시험 33개 (요청 JSON · 승인 · 권한 · 예약 · 일괄 · 이미지 · 운영 점검) | 07 에서 같은 시험 통과 (`04.tests/test_portal_run.py`, 버킷은 메모리 대체) |
| 버킷 저장 (세대 조건 · 재시도 · 메타데이터 목록 · 예약 표식) | 단위 시험 통과 |
| Okta 코드 교환 · 토큰 검사 (iss · aud · exp · nonce · 도메인) | 단위 시험 통과 (Okta 응답은 가짜) |
| `/internal/schedule` 토큰 거부 · 실행, `/portal` 접두어 | 단위 시험 통과 |
| 실제 Cloud Run · GCS · Provisioner 와의 동작 | **확인하지 않음** |
| 이미지 빌드 | **확인하지 않음** (Dockerfile 의 복사 대상 파일 존재만 시험) |
| 서버리스 NEG 를 공유 내부 ALB 에 붙이는 것 | **확인하지 않음**. ALB 프록시 서브넷 · 방화벽은 과제 경로와 같음 |
| Okta 실제 연동 | **확인하지 않음** (앱 등록 필요) |
| Provisioner 운영 점검의 ALB 확인(`/alb/check`) | 포탈 경로가 "과제에 속하지 않은 규칙"으로 보일 수 있음 |
