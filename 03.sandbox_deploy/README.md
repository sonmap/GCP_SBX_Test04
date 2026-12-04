# 03 · 2차 과제 자동화

[1차 인프라 구축](../02.infra-setup/infra-setup-commend.md)을 마친 뒤 진행합니다. 과제 하나의 생성 · 변경 · 중지 · 이전이 모두 **요청 JSON 한 개**로 실행됩니다.

```mermaid
flowchart LR
    J["포탈<br/>(테스트: submit-request.sh)"] -->|"① 요청 JSON 업로드"| G["GCS approved/"]
    J -->|"② POST /provision"| R["Cloud Run Provisioner<br/>검증 · 번들"]
    G --> R
    J -.->|"③ GET /requests/요청번호"| R
    R --> B["Infrastructure Manager<br/>05 → 10 → 30 → 40 → 50<br/>배포 · State 과제 × 단계별"]
    B --> C["Runner<br/>ALB 연결 · 확인 · 기록"]
```

| 폴더 | 내용 |
|---|---|
| [03.1.request](03.1.request/README.md) | 요청 형식, 접수 API |
| [03.2.terraform](03.2.terraform/README.md) | 과제별 Terraform 5단계 · State 위치 |
| [03.3.gke](03.3.gke/README.md) | Runner (ALB 연결) |

**수행 위치** · 관리 VM 의 Test04 저장소 루트

### 전체 순서 한눈에 보기

**사람이 하는 일**(절 번호)과 **자동으로 일어나는 일**을 나눠 봅니다.

```mermaid
flowchart TD
    subgraph ONCE["한 번만 (코드가 바뀔 때만 다시)"]
        S1["1 · 릴리스 게시<br/>Runner · Provisioner 이미지 + Terraform ZIP<br/>→ release_id"]
        S20["2-0 · 테스트 Jupyter 이미지 빌드<br/>(기존 과제 이미지가 없을 때)"]
    end
    subgraph EACH["과제마다 · 변경할 때마다"]
        S21["2-1 · 이미지 digest 확인"]
        S22["2-2 · 요청 JSON 만들기<br/>예시 + release_id + digest + 결제 계정<br/>→ .local/REQ-….json"]
        S3["3 · 점검 → GCS 에 올리기 → Cloud Run 호출<br/>(접수만 · 몇 초)"]
        S4["4 · 결과 조회<br/>GET /requests/요청번호 반복 (10~20분)"]
    end
    S1 --> S22
    S20 --> S21 --> S22 --> S3 --> S4
    S4 -->|"FAILED"| FIX["원인 수정 → 2-2 를 번호 올려 다시"]
    S4 -->|"SUCCEEDED"| URL["https://sbx.sonmap.net/general/task01/"]
```

**3번을 실행한 뒤 자동으로 일어나는 일**

```mermaid
sequenceDiagram
    autonumber
    actor U as 포탈 (테스트: infra-son01 · submit-request.sh)
    participant G as GCS requests/approved
    participant R as Cloud Run<br/>run-sbxtest01-provisioner
    participant B as GCS bundles
    participant CB as Cloud Build (바깥)<br/>Private Pool · tf-manager
    participant IM as Infrastructure Manager<br/>(안쪽 빌드 · Private Pool)
    participant K as GKE gke-sbx-main-an3
    participant L as 공유 내부 ALB

    U->>G: 요청 JSON 올리기 (번호당 1번만)
    U->>R: POST /provision (request_id)
    R->>G: 요청 읽기 (generation 고정)
    R->>R: 형식 · 값 검사 (image digest · 영역 · 이름 규칙 …)
    alt 검사 실패
        R-->>U: 400 + error (여기서 끝 · 아무것도 안 만들어짐)
    else 검사 통과
        R->>B: 단계별 Terraform 묶음 · 승인 요청 저장
        R->>CB: 빌드 1개 시작
        R-->>U: 202 ACCEPTED (접수만 된 것)
        loop 5단계 순서대로
            CB->>IM: deployments apply (단계 1개)
            IM->>IM: Terraform 실행 · State 저장
            IM-->>CB: ACTIVE 또는 FAILED
        end
        Note over IM,K: 50-workload 단계가 GKE 에<br/>Namespace · 디스크 · Pod · Service 생성
        CB->>K: alb 단계 · Pod 의 NEG 확인
        CB->>L: 백엔드 서비스 · URL 경로 규칙 추가
        CB->>B: 적용된 요청 기록 (applied-request.json)
        loop 완료될 때까지 (예: 1분마다)
            U->>R: GET /requests/요청번호
            R-->>U: RUNNING (단계 상태) → SUCCEEDED (접속 주소) 또는 FAILED (실패 위치)
        end
    end
```

**Infrastructure Manager 5단계** · 배포 이름은 `sbxtest01-<과제>-<해시>-<단계>` 로 고정이라, 실패하면 다음 요청이 같은 배포를 **이어서** 적용합니다(`FAILED` → `UPDATING` → `ACTIVE`).

| 순서 | 배포 이름 끝 | 만드는 것 (task01 예) | 자주 나는 실패 |
|---|---|---|---|
| 1 | `-group` | 그룹 `pgrp-gcp-dev-task01@sonmap.net` · 구성원 | Cloud Identity 권한 · 인터넷 송신 |
| 2 | `-project` | 프로젝트 `gcp-sbx-edp-task01` · 결제 연결 · API | 프로젝트 ID 중복 · 결제 권한 |
| 3 | `-project-iam` | 과제 서비스 계정 · 그룹 권한 | — |
| 4 | `-data` | BigQuery `task01_main` · 버킷 `gcp-sbx-edp-task01-data` | 버킷 이름 중복 |
| 5 | `-workload` | Namespace `sbx-general-task01` · 디스크 · Pod · Service | GKE 접속 · 이미지 받기 · `hashicorp/kubernetes` 400 (Google 관리 provider 전용 설정 → 이 단계만 공개 레지스트리 사용) |


---

## 로그인 방식 (테스트 / 실연동)

`03.1.request/provisioner-env.yaml` 의 `HUB_AUTH_MODE` 한 줄로 바꿉니다. 바꾼 뒤에는 릴리스를 다시 게시합니다(1번).

| 값 | 로그인 | Secret Manager | 로그인 서버 콜백 등록 |
|---|---|---|---|
| `dummy` (현재) | 이름만 입력하면 접속. **테스트 전용** | 불필요 | 불필요 |
| `oauth` | 로그인 서버(Okta 등) 연동 | `jupyter-oauth-client-id` · `-secret` 필요 | 과제별 주소 등록 |

`dummy` 는 내부 ALB 에 닿는 누구나 아무 이름으로 들어올 수 있습니다. 실제 과제 데이터를 붙인 상태에서는 쓰지 않습니다.

## 0. 시작 전 확인

| 확인 | 어디서 | 상태 |
|---|---|---|
| 1차 인프라 3-34 · 4-1 ~ 4-4 완료 | [1차 명령서](../02.infra-setup/infra-setup-commend.md) | 4-1-2 레지스트리 `200` · 4-2-0 `kubectl get ns` 성공 |
| 테스트용 Jupyter 이미지가 edge AR 에 있음 | `gcp-prod-edp-edge-509423/ar-sbxtest01-platform` | 2-1 에서 digest 확인 |
| 결제 계정 | 1차 1-9 | `019BE7-53DD39-AF5098` (예시 파일에 이미 입력) |

### 0-1. 저장소 준비 (git 저장소인지 확인)

1번은 `git` 으로 커밋 번호를 읽으므로 `~/GCP_SBX_Test04` 이 **git 으로 받은 저장소**여야 합니다. `fatal: not a git repository` 가 나오면 이 블록을 실행합니다.

```bash
# 실행 위치: infra-son01 | 대상: 로컬 저장소 ~/GCP_SBX_Test04 | 실행 계정: VM 로그인 사용자
cd ~
if git -C ~/GCP_SBX_Test04 rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git -C ~/GCP_SBX_Test04 pull -q origin main && echo "git 저장소 OK · 최신으로 갱신"
else
  [ -d ~/GCP_SBX_Test04 ] && mv ~/GCP_SBX_Test04 ~/GCP_SBX_Test04.bak-$(date +%Y%m%d%H%M) && echo "기존 폴더는 .bak 으로 보관"
  git clone -q https://github.com/sonmap/GCP_SBX_Test04.git ~/GCP_SBX_Test04 && echo "새로 clone 완료"
fi
cd ~/GCP_SBX_Test04 && git log --oneline -1 && ls 03.sandbox_deploy/03.3.gke/cloudbuild/platform-release.yaml
```

마지막 줄에 커밋 한 줄과 `platform-release.yaml` 경로가 나오면 준비 완료입니다. 이후 블록은 모두 `cd ~/GCP_SBX_Test04` 으로 시작합니다.

아래 블록은 모두 **infra-son01 의 `~/GCP_SBX_Test04`** 에서 순서대로 실행합니다. 블록마다 필요한 변수를 다시 선언하므로 앞 블록을 다시 실행할 필요가 없습니다.

## 1. 릴리스 게시 (처음 한 번 · 코드가 바뀔 때마다)

Runner 이미지, Provisioner 이미지, Terraform ZIP 을 같은 `RELEASE_ID` 로 게시하고 Cloud Run Provisioner 를 새 이미지로 바꿉니다. **커밋되지 않은 변경은 반영되지 않으므로** 먼저 `git pull` 로 `main` 과 맞춥니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
git pull -q origin main
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export BUILD_STAGING_BUCKET="gcp-sbx-gke01-sbxtest01-build-source"
export COMMIT_SHA="$(git rev-parse HEAD)"
export RELEASE_ID="git-$(git rev-parse --short=12 HEAD)"
git status --porcelain   # 아무것도 안 나와야 함
echo "RELEASE_ID=${RELEASE_ID}"
gcloud builds submit . --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=03.sandbox_deploy/03.3.gke/cloudbuild/platform-release.yaml \
  --substitutions="_RELEASE_ID=${RELEASE_ID},_COMMIT_SHA=${COMMIT_SHA}"
```

**infra-son01 이 GitHub 에 닿지 않을 때 (`git pull` 이 멈춤)** · 같은 게시를 **Cloud Shell** 에서 합니다. Cloud Shell 은 인터넷이 되므로 최신 `main` 을 받아 그대로 게시합니다.

```bash
# 실행 위치: Cloud Shell (user01 로그인) | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
# user01 이 로그인돼 있지 않으면 먼저: gcloud auth login user01@sonmap.net --no-launch-browser
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export BUILD_STAGING_BUCKET="gcp-sbx-gke01-sbxtest01-build-source"
cd ~
# 저장소가 private 이면 이 clone 은 GitHub 인증(토큰 또는 SSH 키)이 있어야 합니다.
if [ -d ~/GCP_SBX_Test04/.git ]; then git -C ~/GCP_SBX_Test04 pull -q origin main; else git clone -q https://github.com/sonmap/GCP_SBX_Test04.git ~/GCP_SBX_Test04; fi
cd ~/GCP_SBX_Test04
export COMMIT_SHA="$(git rev-parse HEAD)"
export RELEASE_ID="git-$(git rev-parse --short=12 HEAD)"
echo "RELEASE_ID=${RELEASE_ID}"
gcloud builds submit . --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=03.sandbox_deploy/03.3.gke/cloudbuild/platform-release.yaml \
  --substitutions="_RELEASE_ID=${RELEASE_ID},_COMMIT_SHA=${COMMIT_SHA}"
```

빌드 마지막에 `PLATFORM RELEASE READY` 가 나오면 성공입니다. 결과 파일을 확인합니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net
cd ~/GCP_SBX_Test04
export ADMIN_ACCOUNT="user01@sonmap.net"
export BUNDLE_BUCKET="gcp-sbx-gke01-sbxtest01-bundles"
export RELEASE_ID="git-$(git rev-parse --short=12 HEAD)"
gcloud storage cat "gs://${BUNDLE_BUCKET}/platform-releases/${RELEASE_ID}/release.json" --account="${ADMIN_ACCOUNT}"
```

출력의 `release_id` · `archive_uri` · `generation` · `sha256` 을 2-2 에서 요청 JSON 의 `source` 에 넣습니다.

## 2. 요청 JSON 작성

### 테스트 과제 3개

한 주소(`sbx.sonmap.net`) 아래에 영역별로 과제 하나씩 배치합니다. **task01 하나로 먼저 끝까지 확인**한 뒤 나머지를 합니다.

| 영역 | 과제 | 접속 주소 | Namespace | 요청 파일 |
|---|---|---|---|---|
| general | task01 | `https://sbx.sonmap.net/general/task01/` | `sbx-general-task01` | `v21-task01-create.json` |
| sa | task11 | `https://sbx.sonmap.net/sa/task11/` | `sbx-sa-task11` | task01 파일을 복사해 이름 · 영역(`sa`) 변경 |
| com | task21 | `https://sbx.sonmap.net/com/task21/` | `sbx-com-task21` | task01 파일을 복사해 이름 · 영역(`com`) 변경 |

과제 이름은 Namespace · 서비스 계정 · 버킷 이름에 들어가므로 **영문 소문자 · 숫자 · `-`** 만 씁니다.

### 2-0. 테스트 Jupyter 이미지 만들기 (기존 과제 이미지가 없을 때)

edge AR 에는 자동화 도구 이미지(`sbxtest01-automation-runner` · `run-sbxtest01-provisioner`)만 있고 **과제 Pod 용 Jupyter 이미지가 없습니다.** 테스트용 이미지 `sbxtest01-jupyter-test` 를 만듭니다. 내용은 [03.4.test-image/Dockerfile](03.4.test-image/Dockerfile) 과 같습니다 (JupyterHub 5 · JupyterLab · sudospawner · sudo · `jupyterhub` 그룹).

빌드는 **Cloud Build 기본 풀**(인터넷 가능)에서 하므로 infra-son01 이 인터넷에 닿지 않아도, 저장소가 최신이 아니어도 됩니다.

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 (Cloud Build) · gcp-prod-edp-edge-509423 (AR) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform"
cat > /tmp/build-jupyter-test.yaml <<YAML
steps:
- name: gcr.io/cloud-builders/docker
  entrypoint: bash
  args:
  - -ceu
  - |
    cat > Dockerfile <<'DOCKERFILE'
    FROM quay.io/jupyterhub/jupyterhub:5.2.1
    RUN apt-get update && apt-get install -y --no-install-recommends sudo && rm -rf /var/lib/apt/lists/* && PIP_BREAK_SYSTEM_PACKAGES=1 python3 -m pip install --no-cache-dir jupyterlab==4.2.5 sudospawner==0.5.2 && groupadd --force jupyterhub && mkdir -p /etc/jupyterhub /home/jupyter
    CMD ["jupyterhub", "-f", "/etc/jupyterhub/jupyterhub_config.py"]
    DOCKERFILE
    docker build -t ${AR_REPO}/sbxtest01-jupyter-test:v1 .
    docker push ${AR_REPO}/sbxtest01-jupyter-test:v1
options:
  logging: CLOUD_LOGGING_ONLY
YAML
gcloud builds submit --no-source --config=/tmp/build-jupyter-test.yaml \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}"
```

`STATUS SUCCESS` 이면 2-1 에서 `JUPYTER_IMAGE="sbxtest01-jupyter-test:v1"` 로 digest 를 확인합니다.

### 2-1. Jupyter 이미지 digest 확인

요청에는 태그가 아니라 digest 를 적습니다. `JUPYTER_IMAGE` 를 edge AR 에 올린 이미지 이름:태그로 바꿉니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform"
export JUPYTER_IMAGE="sbxtest01-jupyter-test:v1"   # 2-0 에서 만든 테스트 이미지 (기존 과제 이미지면 그 이름:태그)
gcloud artifacts docker images list "${AR_REPO}" --include-tags \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format="table(package.basename(),tags,version)"
gcloud artifacts docker images describe "${AR_REPO}/${JUPYTER_IMAGE}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='value(image_summary.digest)'
```

### 2-2 · 3 · 4 한 번에 · 권장 (포탈 흉내)

`submit-request.sh` 는 **포탈이 하는 일을 infra-son01 에서 그대로 흉내** 냅니다: 요청 JSON 준비 → 버킷에 업로드 → Cloud Run `POST /provision` 호출 → (`--watch`) `GET /requests/<요청번호>` 로 결과 조회. 최신 릴리스 · 이미지 digest · 결제 계정 · **다음 요청 번호**를 스크립트가 정하므로 블록을 복사하다 생기는 실수(자리표시 · 번호 중복)가 없습니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager (포탈 역할)
cd ~/GCP_SBX_Test04
git pull -q origin main
./03.sandbox_deploy/submit-request.sh v21-task01-create.json --watch
```

| 스크립트 | 포탈의 어떤 동작인가 |
|---|---|
| `submit-request.sh <예시 파일> [--watch]` | 과제 신청: 업로드 + `POST /provision` |
| `request-status.sh <요청번호> [--watch]` | 결과 확인: `GET /requests/<요청번호>` (1분마다 반복) |

task11 · task21 은 `v21-task01-create.json` 을 `.local/` 로 복사해 과제 이름 · 영역 · 그룹 · 프로젝트 이름을 바꾼 뒤 그 파일 경로를 넘깁니다 (또는 포탈 "과제 신청"). 아래 2-2 · 3 · 4 는 같은 일을 단계별로 나눈 것입니다.

### 2-2. 요청 파일 만들기 (task01)

예시를 `.local/` 로 복사하고 이미지 · `source` 를 채웁니다. `.local/` 은 git 에 올라가지 않습니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net
cd ~/GCP_SBX_Test04
export BUNDLE_BUCKET="gcp-sbx-gke01-sbxtest01-bundles"
export ADMIN_ACCOUNT="user01@sonmap.net"
# 가장 최근에 게시된 릴리스를 자동으로 고릅니다 (1번을 어디서 했든 같음)
export RELEASE_ID="$(gcloud storage ls -l "gs://${BUNDLE_BUCKET}/platform-releases/*/release.json" --account="${ADMIN_ACCOUNT}" \
  | grep release.json | sort -k2 | tail -n1 | sed -E 's#.*/platform-releases/([^/]+)/release.json#\1#')"
echo "RELEASE_ID=${RELEASE_ID}"
export REQUEST_ID="REQ-TEST-TASK01-005"   # 게시할 때마다 번호를 올림. 001 ~ 004 는 이미 사용됨
export EXAMPLE="v21-task01-create.json"
export BILLING_ACCOUNT="019BE7-53DD39-AF5098"   # sonmap_billing (1차 1-9)
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform"
export JUPYTER_IMAGE_NAME="sbxtest01-jupyter-test"   # 2-0 테스트 이미지 (기존 과제 이미지면 그 이름)
export JUPYTER_IMAGE_TAG="v1"
# digest 를 자동으로 조회합니다. 비어 있으면 2-0 빌드가 안 된 것이므로 중단합니다.
export JUPYTER_DIGEST="$(gcloud artifacts docker images describe "${AR_REPO}/${JUPYTER_IMAGE_NAME}:${JUPYTER_IMAGE_TAG}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format='value(image_summary.digest)')"
echo "JUPYTER_DIGEST=${JUPYTER_DIGEST}"
export JUPYTER_IMAGE_REF=""
if [[ "${JUPYTER_DIGEST}" =~ ^sha256:[0-9a-f]{64}$ ]]; then
  export JUPYTER_IMAGE_REF="${AR_REPO}/${JUPYTER_IMAGE_NAME}@${JUPYTER_DIGEST}"
else
  echo "digest 없음 → 2-0 을 먼저 실행하세요. 요청 파일을 만들지 않습니다."
fi
mkdir -p .local
gcloud storage cat "gs://${BUNDLE_BUCKET}/platform-releases/${RELEASE_ID}/release.json" \
  --account="${ADMIN_ACCOUNT}" > .local/release.json
[ -n "${JUPYTER_IMAGE_REF}" ] && python3 - "03.sandbox_deploy/03.1.request/examples/${EXAMPLE}" .local/release.json \
  "${REQUEST_ID}" "${JUPYTER_IMAGE_REF}" ".local/${REQUEST_ID}.json" "${BILLING_ACCOUNT}" <<'PY'
import json, sys
src, rel, req_id, image, out, billing = sys.argv[1:]
request = json.load(open(src))
release = json.load(open(rel))
request["request_id"] = req_id
request["workload"]["containers"][0]["image"] = image
request["project"]["billing_account"] = billing
request["source"] = {k: release[k] for k in ("release_id", "archive_uri", "generation", "sha256")}
json.dump(request, open(out, "w"), indent=2, ensure_ascii=False)
print("written", out)
PY
grep -n '"image"\|"release_id"\|"billing_account"\|"request_id"' ".local/${REQUEST_ID}.json"
```

`project.project_id` (`gcp-sbx-edp-task01` 등)는 전 세계에서 하나뿐이어야 합니다. 3번에서 `already exists` 로 실패하면 예시 파일의 프로젝트 ID 를 바꿉니다.

## 3. 게시와 실행

포탈이 하는 두 가지(업로드 · Cloud Run 호출)를 손으로 합니다. Cloud Run 은 요청 번호만 받으면 버킷에서 JSON 을 읽습니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager (포탈 역할)
cd ~/GCP_SBX_Test04
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export SBX_MANAGER="sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export REQUEST_BUCKET="gcp-sbx-gke01-sbxtest01-requests"
export REQUEST_ID="REQ-TEST-TASK01-005"   # 2-2 와 같은 값
export REQUEST_URI="gs://${REQUEST_BUCKET}/approved/${REQUEST_ID}/request.json"
export PROVISIONER_URL="$(gcloud run services describe run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format='value(status.url)')"
# 올리기 전 점검 · 자리표시(<…>, 000000-…)가 남아 있으면 올리지 않고 멈춥니다. 한 번 올린 번호는 다시 쓸 수 없습니다.
if python3 - ".local/${REQUEST_ID}.json" <<'PY'
import json, re, sys
r = json.load(open(sys.argv[1]))
image = r["workload"]["containers"][0]["image"]
billing = r["project"]["billing_account"]
print("request:", r["request_id"])
print("image  :", image)
print("billing:", billing)
ok = r["request_id"] == sys.argv[1].split("/")[-1][:-5] and re.fullmatch(r"[a-z0-9./_:-]+@sha256:[0-9a-f]{64}", image) and not billing.startswith("000000")
sys.exit(0 if ok else 1)
PY
then
  # ① 업로드
  gcloud storage cp --if-generation-match=0 ".local/${REQUEST_ID}.json" "${REQUEST_URI}" --account="${ADMIN_ACCOUNT}" && \
  # ② Cloud Run 직접 호출 (포탈 역할 계정의 ID 토큰)
  export ID_TOKEN="$(gcloud auth print-identity-token --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${SBX_MANAGER}" --audiences="${PROVISIONER_URL}")" && \
  curl -sS -X POST "${PROVISIONER_URL}/provision" \
    -H "Authorization: Bearer ${ID_TOKEN}" -H "Content-Type: application/json" \
    -d "{\"request_id\":\"${REQUEST_ID}\"}" -w '\nHTTP %{http_code}\n'
else
  echo "요청 파일 점검 실패 → 올리지 않았습니다. 2-2 를 다시 실행하세요 (번호는 그대로 써도 됩니다)."
fi
```

| 결과 | 의미 |
|---|---|
| `HTTP 202` · `"status":"ACCEPTED"` | **접수** 완료. 실제 작업은 Cloud Build 에서 진행 → 4번으로 결과 조회 |
| `412` · `Precondition` (업로드 단계) | 같은 `request_id` 가 이미 게시됨 → 2-2 에서 `REQUEST_ID` 번호를 올려 다시 |
| `HTTP 400` + `request schema validation failed` | 요청 값 오류 → 메시지의 항목을 고쳐 2-2 를 **번호를 올려** 다시 (예: `image` 에 `<…>` 가 남음 = digest 미입력) |
| `HTTP 400` + `'approved_json_uri'` | Cloud Run 이 예전 버전 → 1번(릴리스 게시) 후 다시 |
| `HTTP 401` · `403` | 호출 권한 없음 → 1차 3-21 (`run.invoker`) · 1-8 (가장 권한) |
| `"duplicate":true` | 같은 요청 번호가 이미 접수됨. 다시 실행하지 않고 기존 빌드를 알려 줌 |

## 4. 결과 확인

**포탈과 같은 방법 · Cloud Run 에 결과를 물어봅니다.** `--watch` 를 붙이면 1분마다 다시 물어보고, 끝나면 멈춥니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Run run-sbxtest01-provisioner | 실행 계정: user01@sonmap.net | 가장: sbx-manager (포탈 역할)
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/request-status.sh REQ-TEST-TASK01-005 --watch
```

```text
[RUNNING] REQ-TEST-TASK01-005  task=task01  project=gcp-sbx-edp-task01
  build  : 428cdcc8-… WORKING   terraform=WORKING  alb=QUEUED
  stage  : group        ACTIVE
  stage  : project      ACTIVE
  stage  : project-iam  UPDATING
  stage  : data         NOT_CREATED
  stage  : workload     NOT_CREATED
  url    : https://sbx.sonmap.net/general/task01/
```

| 상태 | 의미 |
|---|---|
| `UPLOADED` | JSON 은 버킷에 있지만 접수되지 않음 (호출 안 함 · 또는 검증에서 거절) |
| `QUEUED` · `RUNNING` | 진행 중. `stage` 줄에서 어느 단계인지 확인 |
| `SUCCEEDED` | 완료. `url` 로 접속 |
| `FAILED` | 실패. `error` 의 `step` · `stage` 와 `log` 주소 확인 → 원인 수정 후 번호를 올려 다시 요청 |
| `NOT_FOUND` | 그런 요청 번호가 없음 |

아래는 같은 내용을 `gcloud` 로 직접 보는 방법입니다(운영자용).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export TASK_NAME="task01"
# ① 빌드 목록 (최근 5개)
gcloud builds list --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --limit=5 --format='table(id,status,createTime)'
# ② 이 과제의 Infrastructure Manager 배포 (단계마다 1개)
gcloud infra-manager deployments list --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --filter="labels.task=${TASK_NAME}" --format="table(name.basename(),state,labels.stage)" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"   # user01 은 배포 조회 권한이 없어 tf-manager 로 조회
```

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export BUILD_ID="<① 의 가장 최근 ID>"
gcloud builds log "${BUILD_ID}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" 2>&1 | tail -50
```

마지막 줄이 `[OK] Sandbox task01 reconcile complete` 이면 끝입니다. 접속 주소는 `https://sbx.sonmap.net/general/task01/` 입니다. 실패하면 로그 마지막 50줄을 그대로 보내 주세요.

---

## 포탈 연동 규격

> 포탈 담당자용 전체 가이드는 [06.portal/portal-guide/README.md](../06.portal/portal-guide/README.md) 에 있음. 2.1 부터 요청 JSON 의 `source` · `gke` 는 생략 가능(플랫폼이 채움).

포탈은 **업로드 1번 + 호출 1번**으로 신청하고, **조회**로 결과를 받습니다. `submit-request.sh` · `request-status.sh` 가 이 규격의 실행 예제입니다.

| 순서 | 포탈이 하는 일 | 대상 |
|---|---|---|
| ① | 요청 JSON 업로드 (`ifGenerationMatch=0` · 덮어쓰기 금지) | `gs://gcp-sbx-gke01-sbxtest01-requests/approved/<요청번호>/request.json` |
| ② | `POST <Cloud Run 주소>/provision` | 본문 `{"request_id": "<요청번호>"}` |
| ③ | `GET <Cloud Run 주소>/requests/<요청번호>` 를 주기적으로 호출 (권장 1분) | 상태가 `SUCCEEDED` · `FAILED` 가 될 때까지 |

**인증** · 모든 호출에 `Authorization: Bearer <ID 토큰>` 이 필요합니다. 토큰의 대상(audience)은 Cloud Run 주소이고, 호출 계정에 `roles/run.invoker` 가 있어야 합니다(1차 3-21).

**요청 번호** · `REQ-` 로 시작하고 영문 대문자 · 숫자 · `-` 6 ~ 64자 (`^REQ-[A-Z0-9-]{6,64}$`). 한 번 쓴 번호는 다시 쓸 수 없습니다. JSON 안의 `request_id` 와 같아야 합니다.

**`POST /provision` 응답**

| 코드 | 본문 | 의미 |
|---|---|---|
| `202` | `{"request_id", "status": "ACCEPTED", "duplicate": false, "status_path": "/requests/<요청번호>", …}` | 접수됨. 빌드가 시작됨 |
| `202` | `… "duplicate": true` | 이미 접수된 번호. 다시 실행하지 않음 (재시도해도 안전) |
| `400` | `{"error": "<이유>", "request_id"}` | 형식 · 값 · 변경 불가 항목 위반. 아무것도 만들어지지 않음 |
| `401` · `403` | — | 토큰 없음 · 호출 권한 없음 |
| `500` | `{"error": "internal provisioning error"}` | 내부 오류. 같은 번호로 다시 호출 가능 |

선택 항목: `approved_json_uri` (기본값은 위 ① 의 경로), `generation` · `sha256` (보내면 그 값과 일치하는지 검사).

**`GET /requests/<요청번호>` 응답** (`200`)

```json
{
  "request_id": "REQ-TEST-TASK01-012",
  "status": "SUCCEEDED",
  "task": "task01",
  "action": "CREATE",
  "origin": "NEW",
  "project_id": "gcp-sbx-edp-task01",
  "group_email": "pgrp-gcp-dev-task01@sonmap.net",
  "namespace": "sbx-general-task01",
  "running": true,
  "urls": ["https://sbx.sonmap.net/general/task01/"],
  "build": {"id": "428cdcc8-…", "status": "SUCCESS", "log_url": "https://console.cloud.google.com/…",
            "steps": [{"id": "deploy", "status": "SUCCESS"}]},
  "stages": [{"stage": "group", "deployment": "sbxtest01-task01-e0f070bd-group", "state": "ACTIVE"}]
}
```

| `status` | 포탈 화면 | 다음 동작 |
|---|---|---|
| `UPLOADED` | 접수 대기 | `POST /provision` 을 호출하지 않았거나 `400` 으로 거절됨 |
| `ACCEPTED` · `QUEUED` | 대기 중 | 계속 조회 |
| `RUNNING` | 생성 중 (`stages` 로 진행 단계 표시) | 계속 조회 |
| `SUCCEEDED` | 완료 · `urls` 안내 | 조회 종료 |
| `FAILED` | 실패 · `error.step` · `error.stage` 표시 | 조회 종료. 원인 수정 후 **새 번호**로 재신청 |
| `NOT_FOUND` (`404`) | — | 요청 번호 확인 |

`stages[].state` 는 Infrastructure Manager 의 상태(`ACTIVE` · `CREATING` · `UPDATING` · `FAILED`)이고, 아직 시작하지 않은 단계는 `NOT_CREATED` 입니다. `urls` 는 `SUCCEEDED` 일 때 접속할 수 있습니다.

---

## 규격 2.1 — Test04 에서 추가된 기능

요청 JSON 은 **세 종류**이고, 어느 것이든 올리는 곳과 부르는 방법은 같습니다(위 "포탈 연동 규격"). JSON 안의 `action` 이 처리 방법을 정합니다. 2.1 에서 추가된 항목은 모두 선택 항목이라 2.0 문서는 그대로 쓸 수 있습니다.

| JSON 종류 | `action` | 단위 | 처리 | 규격 파일 |
|---|---|---|---|---|
| 과제 문서 | `CREATE` · `UPDATE` | 과제당 1개. 과제의 모든 설정 | Cloud Build → Infrastructure Manager. 단, **실행 여부 · 시간만 바뀐 `UPDATE` 는 바로 적용** | `sandbox-request.schema.json` |
| 일괄 작업 | `SCALE` | 여러 과제의 시작 · 종료 | Cloud Build 없이 바로 적용 | `bulk-scale.schema.json` |
| 이미지 빌드 | `BUILD_IMAGE` | 이미지 1개 | Cloud Build (docker build → Artifact Registry) | `image-build.schema.json` |

### 과제 문서에 추가된 항목

| 항목 | 내용 | 적용 방법 |
|---|---|---|
| `document_version` | 과제 문서 버전. 마지막으로 적용된 값보다 커야 함 | 두 사람이 같은 과제를 동시에 고치면 늦은 쪽이 거절됨 |
| `requested_by` | 요청한 사람 | 이력용 |
| `workload.containers[].cpu` · `memory_gib` | 컨테이너별 규격 | 모든 컨테이너에 지정하고 합이 Pod 값과 같아야 함. 없으면 균등 분할 |
| `workload.packages.pip[]` · `upgrade_pip` · `index_url` | pip 패키지 | Pod 가 시작할 때 데이터 디스크의 `.sandbox/site-packages` 에 설치하고 노트북의 `PYTHONPATH` 에 넣음. 설치 기록은 `.sandbox/pip-install.log`. `index_url` 이 없으면 플랫폼 PyPI 저장소(`PIP_REPOSITORY`, 1차 5-6)를 씀. 설치 결과는 `GET /requests/<번호>` 의 `packages` · `warnings` 와 `GET /tasks/<과제>/resources` 의 `pods[].packages` 로 나옴 |
| `workload.schedule.start` · `stop` · `days[]` · `timezone` | 자동 시작 · 종료 시각 | 포탈의 예약 실행기가 읽어 `SCALE` 요청을 냄 |
| `workload.schedule.exempt_until` · `exempt_reason` | 자동 종료 예외 | 이 날짜까지 자동 종료와 "전체 종료" 대상에서 빠짐 |
| `workload.pods[]` | Pod 여러 개 | Pod 마다 Deployment `jupyter-<pod>` · Service `jupyter-<pod>` · 디스크 `data-<pod>` · 백엔드 `bes-sbx-<과제>-<pod>-<컨테이너>` |
| `workload.compute: "vm"` + `gpu` + `vm` | GPU VM | 단계 `60-gpu-vm` 이 VM `vm-sbx-<과제>-gpu` 를 만듦. ALB 에는 붙지 않음 |

구성 방식은 과제마다 셋 중 하나이고, 한 번 정하면 바꿀 수 없습니다.

| 방식 | 필요한 항목 | Kubernetes 자원 이름 |
|---|---|---|
| Pod 1개 (컨테이너 1개 또는 여러 개) | `cpu` · `memory_gib` · `storage` · `containers[]` | `jupyter` · `data` (2.0 과 같음) |
| Pod 여러 개 | `pods[]` (Pod 마다 `name` · `cpu` · `memory_gib` · `storage` · `containers[]`) | `jupyter-<pod>` · `data-<pod>` |
| GPU VM | `compute: "vm"` · `gpu` · `vm` · `storage` | 없음 (Compute Engine VM) |

Pod 여러 개 방식의 제한: Pod 는 추가 · 규격 변경 · 중지(`pods[].running: false`)만 됩니다. 문서에서 Pod 를 빼면 요청이 거절됩니다(디스크 보호). `hub_port` 는 지금처럼 8080 ~ 8089 범위입니다.

### 바로 적용되는 요청

| 요청 | 조건 | 응답 |
|---|---|---|
| `UPDATE` | 직전 문서와 다른 곳이 `workload.running` · `workload.pods[].running` · `workload.schedule` 뿐 | `200` · `"status": "SUCCEEDED"` · `"mode": "direct"` |
| `SCALE` | 항상 | `200` · `"status"` 는 `SUCCEEDED` · `PARTIAL` · `FAILED` |

Provisioner 가 GKE 의 Deployment replicas(GPU VM 은 VM 시작 · 종료)를 직접 바꾸고, 과제 문서(`tasks/<과제>/applied-request.json`)를 같은 값으로 고칩니다. 그래서 다음 `UPDATE` 때 Terraform 이 값을 되돌리지 않습니다. 필요한 권한은 1차 5-1 · 5-2 입니다. 권한이나 경로가 없어 직접 적용이 실패하면 `UPDATE` 는 예전처럼 Cloud Build 로 처리되고(`202`), `SCALE` 은 과제별 결과에 `FAILED` 로 남습니다.

`SCALE` 의 대상은 `tasks[]`(과제 지정) 또는 `selector`(`{"all": true}` · `{"area": "sa"}`) 중 하나입니다. `selector` 로 종료할 때는 자동 종료 예외 과제가 빠지며(`SKIPPED_EXEMPT`), `"exclude_exempt": false` 로 포함시킬 수 있습니다.

### 이미지 빌드

`image.base`(digest 로 지정한 바탕 이미지) 위에 `image.pip[]` · `image.apt[]` 를 설치해 `<IMAGE_BUILD_REPO>/<IMAGE_BUILD_NAME_PREFIX><image.name>:<image.tag>` 로 올립니다. 파이썬 버전과 CUDA 는 바탕 이미지가 정합니다. 완료되면 `GET /requests/<요청번호>` 의 `image.uri` 에 digest 주소가 나오고, 이 값을 과제 문서의 `containers[].image` 에 넣습니다. 빌드는 Private Pool 을 쓰므로 과제 배포와 동시에 돌면 한쪽이 대기합니다.

### 추가된 조회

| 호출 | 내용 |
|---|---|
| `GET /tasks` | 적용된 모든 과제의 요약 (종류, 실행 여부, 규격, 일정, 접속 주소) |
| `GET /tasks/<과제>` | 과제의 현재 문서. 이 문서를 고쳐 `UPDATE` 로 제출 |
| `GET /tasks/<과제>/resources` | 실행 중인 Pod 와 요청 자원 (GPU VM 은 VM 상태) |
| `GET /images` | 이미지 저장소의 이미지 목록 |

### 개선 ③~⑩ (선택 · 2.1 호환)

| 호출 · 문서 | 내용 | 명령 |
|---|---|---|
| 응답 `status: WAITING` | 같은 과제 배포 중 · 동시 배포 상한(`MAX_PARALLEL_DEPLOYMENTS`) → 대기열, 자동 시작 | `ops-check.sh queue` · `ops-check.sh tick` |
| `ARCHIVE` · `DELETE` (`task-operation.schema.json`) | 중지 · 스냅샷 · ALB 경로 제거 (+ 워크로드 삭제) | `TASK=<과제> submit-request.sh v21-archive-task01.json` |
| `RETRY` | FAILED 요청을 같은 문서로 다시 실행 | `RETRY_OF=<번호> submit-request.sh v21-retry.json` |
| `UPGRADE` | 과제를 최신 릴리스로 다시 적용 (과제별 UPDATE) | `submit-request.sh v21-upgrade-tasks.json` |
| 사전 점검 | CREATE · UPDATE 전에 프로젝트 ID · 그룹 · 이미지 · 이전 디스크 (`PREFLIGHT_CHECKS`) | 400 `preflight failed: …` |
| `GET /alb/check` · `/tasks/<과제>/alb` | 문서 ↔ URL 맵 ↔ 백엔드 ↔ NEG | `ops-check.sh alb [과제]` |
| `POST /drift` · `GET /drift` | Infra Manager 미리보기로 상태 ↔ 실제 비교 | `ops-check.sh drift-wait` |
| `POST /tick` · `NOTIFY_TOPIC` | 대기열 처리 + 완료 알림(Pub/Sub, 1회) | 포탈 예약 실행기가 5분마다 |

권한 · 설정: 1차 명령서 5-8 ~ 5-11. 실환경 시험: [04.tests/e2e-test](../04.tests/e2e-test/README.md) T18 ~ T23.

### 포탈 없이 시험하기

단계별 실환경 테스트 순서는 [04.tests/e2e-test/README.md](../04.tests/e2e-test/README.md) 에 있습니다. 쓰는 스크립트는 네 가지입니다.

| 스크립트 | 하는 일 |
|---|---|
| `provisioner-get.sh <경로>` | 조회 한 번 (`/tasks`, `/tasks/<과제>`, `/tasks/<과제>/resources`, `/images`, `/requests/<번호>`) |
| `update-task.sh <과제> key=value …` | 기존 과제 변경. 현재 문서를 읽어 값만 바꾼 `UPDATE` 를 제출 (`running`, `cpu`, `memory_gib`, `disk_gb`, `image`, `pip`, `stop`, `start`, `exempt_until`, `gpu`, `env.<이름>`, `host.<IP>`, `hostname`, `notebook_pip`, `repository`) |
| `submit-request.sh <JSON 파일>` | 요청 JSON 1건 제출 (아래) |
| `request-status.sh <요청번호>` | 결과 조회 |

`submit-request.sh` 가 어떤 요청 JSON 이든 새 요청 번호를 붙이고, 릴리스와 이미지 자리를 채워 올린 뒤 Cloud Run 을 부릅니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager (포탈 역할)
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-scale-tasks.json
```

| 예시 파일 (`03.1.request/examples/`) | 내용 | 먼저 필요한 것 |
|---|---|---|
| `v21-scale-tasks.json` | task01 · task11 · task21 종료 | 과제가 만들어져 있음, 1차 5-1 · 5-2 |
| `v21-scale-all.json` | 전체 종료 (예외 과제 제외) | 위와 같음 |
| `v21-task01-packages-schedule.json` | task01 에 컨테이너 1개 추가 + pip 패키지 + 일정 | task01 이 만들어져 있음. `document_version` 을 현재 값보다 크게 |
| `v21-task31-pods.json` | Pod 2개짜리 새 과제 task31 | 없음 |
| `v21-image-build.json` | 시험 이미지 위에 패키지를 얹은 새 이미지 | 1차 5-3 (목록 조회용) |
| `v21-task41-gpu-vm.json` | GPU VM 과제 task41 | 1차 5-4, `boot_image` 를 실제 이미지로 변경 |

---

## 운영 — 중지 · 기동 · 증설 · 이미지 교체

직전 요청을 복사해 `action` 을 `UPDATE` 로, `request_id` 를 새 값으로 바꾸고 원하는 값만 고쳐 2~4번을 반복합니다.

| 작업 | 수정 | 결과 |
|---|---|---|
| 중지 | `running: false` | Pod 종료. 디스크 · 주소 유지 |
| 기동 | `running: true` | 같은 디스크로 Pod 시작 |
| CPU · 메모리 | `cpu`, `memory_gib` | Pod 재시작 |
| 디스크 | `storage.size_gb` (증가만) | PVC 확장 |
| 이미지 | `containers[].image` | Pod 재시작 |

막히는 변경: 프로젝트 · Namespace · 영역 · 디스크 이름 변경, 디스크 축소, 보호 자원 삭제.

## 미검증 항목

코드는 로컬 테스트만 통과했습니다. `terraform validate` 와 실제 배포는 하지 않았습니다. 과제 1개로 먼저 확인합니다.

| # | 확인할 것 | 틀리면 |
|---|---|---|
| 1 | 기존 과제 이미지가 Autopilot 에서 기동하는지 (privileged 불가) | 이미지 수정 필요 |
| 2 | 이미지 안 Hub 설정 파일 경로가 `/etc/jupyterhub/jupyterhub_config.py` 인지 | `hub_config_mount_path` 변경 |
| 3 | Hub 설정 템플릿이 실제 설정과 같은 동작을 하는지 | 템플릿 수정 또는 `hub_config: IMAGE` |
| 4 | Pod 재시작 뒤 계정 UID 가 홈 디렉터리 소유자와 맞는지 | 템플릿의 `useradd -u` 부분 확인 |
| 5 | 정적 PV 가 `sbx-static-pd` StorageClass 로 확장되는지 | 디스크 증설 절차를 수동으로 |
| 6 | `url-maps export → import` 가 fingerprint 충돌을 정확히 알려 주는지 | 재시도 조건 수정 |
| 7 | `cpu:memory = 1:8` 이 지정한 컴퓨트 클래스에서 그대로 배정되는지 | 클래스 또는 비율 변경 |
| 8 | Infrastructure Manager(Private Pool)가 GKE DNS 엔드포인트와 Terraform 레지스트리에 닿는지 | 네트워크 송신 허용 요청 |
| 10 | `gcloud infra-manager deployments apply` 의 `--tf-version-constraint` · `--labels` 가 현재 gcloud 에서 받아들여지는지 | 플래그 조정 |
| 11 | `GET /requests/<요청번호>` 가 실제 Cloud Build · Infrastructure Manager 에서 상태를 읽는지 (로컬 테스트는 모의 객체로만 통과) | `find_build` · `stage_states` 수정 |
| 12 | 예전에 접수된 요청(빌드 ID 기록 없음)을 빌드 태그로 찾는지 | 태그 필터 수정 |
| 9 | Pod 가 0 일 때도 NEG 가 생성되는지 | 중지 상태 이전(`--stopped`) 시 순서 조정 |
| 13 | `50-workload` 의 `moved` 블록으로 기존 과제(task01)의 상태가 교체 없이 옮겨지는지 | **확인됨** (2026-12-02 T18 · T22 · `module.pod[...]` 로 이동) |
| 14 | Pod 여러 개(`modules/jupyter-pod` · pods 모드)가 `terraform validate` 와 실제 배포를 통과하는지 | validate · `terraform test` 는 릴리스에서 통과. 실제 pods 모드 배포는 T10 (결제 한도로 보류) |
| 15 | Provisioner(Cloud Run)가 GKE DNS 엔드포인트에 닿아 replicas 를 바꾸는지 | `DIRECT_RUNTIME_UPDATES: "false"` 로 끄고 Cloud Build 경로 사용 |
| 16 | pip 설치용 init 컨테이너가 Autopilot 에서 기동하고, 노트북에서 패키지가 import 되는지 | 설치 위치 · `PYTHONPATH` 전달 방식 수정 |
| 17 | 이미지 빌드가 Private Pool 에서 바탕 이미지를 받고 올리는지 | `IMAGE_BUILD_WORKER_POOL: default` 또는 권한 추가 |
| 18 | `60-gpu-vm` 이 실제로 VM 을 만드는지 (할당량 · 서브넷 권한 · 과제 서비스 계정 사용) | 1차 5-4 보완 |
| 19 | `GET /images` · `GET /tasks/<과제>/resources` 가 실제 API 응답을 읽는지 | 응답 필드 이름 수정 |
| 20 | 과제 Pod 가 Artifact Registry PyPI 원격 저장소에서 토큰으로 설치하는지 (1차 5-6) | `index_url` 로 다른 저장소 지정 |
