# 실환경 테스트 절차 (Test04)

Test04 에서 추가한 기능을 infra-son01 에서 **명령어로** 하나씩 확인하는 순서입니다. 위에서 아래로 그대로 실행합니다. 각 단계에는 실행 명령, 정상일 때 나오는 출력, 실패했을 때 볼 곳이 있습니다.

> 이 저장소의 추가 기능은 로컬 단위 시험만 통과했고 실제 GCP 에서는 실행한 적이 없습니다. 그래서 영향이 작은 것부터 확인하도록 순서를 잡았습니다. 실패하면 그 단계에서 멈추고 출력 내용을 남겨 주세요.

## 전체 순서

| 단계 | 내용 | 바뀌는 것 | 걸리는 시간 |
|---|---|---|---|
| T0 | 시작 전 상태 확인 | 없음 | 2분 |
| T1 | 저장소 받기 | infra-son01 폴더 | 5분 |
| T2 | 권한 추가 3건 | `sbx-manager` 권한 | 5분 |
| T3 | 릴리스 게시 | Cloud Run 이 Test04 버전으로 바뀜 | 10 ~ 15분 |
| T4 | 조회 4종 (환경 상태 확인) | 없음 | 3분 |
| T5 | 중지 · 기동 | task01 Pod | 5분 |
| T6 | 종료 시각 변경 | task01 문서 | 2분 |
| T7 | 자원 업데이트 (CPU · 메모리) | task01 Pod 재시작 | 15분 |
| T8 | pip 패키지 적용 (PyPI 저장소 · 릴리스 포함) | task01 Pod 재시작, AR 저장소 1개 | 30분 |
| T9 | 신규 생성 (Pod 1개) — **보류**: 결제 계정 프로젝트 연결 한도(5개) 초과 | 새 과제 task11 | 20 ~ 30분 |
| T10 | 신규 생성 (Pod 여러 개) — **보류**: 위와 같음 | 새 과제 task31 | 20 ~ 30분 |
| T11 | 일괄 중지 · 기동 | 모든 과제 Pod | 3분 |
| T12 | 이미지 빌드 | 새 이미지 1개 | 10분 |
| T13 | 포탈 설치와 화면 확인 | infra-son01 | 20분 |
| T14 | 예약 실행기 | 없음 (dry-run) | 2분 |
| T15 | 마무리 (비용 절감) | 모든 과제 중지 | 2분 |
| T16 | 기존 VM 과제 이전 (데이터 디스크 → PV) | 새 과제 mig01 (기존 디스크 · 기존 프로젝트) | 20분 |
| T17 | 포탈 신청 형식 3종 · 이전 신청 화면 | 포탈 | 10분 |

T9 와 T10 은 각각 새 과제 프로젝트를 만들고 결제 계정에 연결합니다. 시험 환경의 결제 계정은 연결 한도(5개)가 차 있고 결제 권한이 없어 **보류**합니다. 한도 증설 후 T9 "실패 사례" ③ ~ ⑤ 로 이어서 진행합니다. 나머지 단계는 새 프로젝트가 필요 없어 그대로 진행합니다.

## 쓰는 스크립트

| 스크립트 | 하는 일 | 포탈에서의 같은 동작 |
|---|---|---|
| `03.sandbox_deploy/provisioner-get.sh <경로>` | 조회 한 번 | 과제 목록 · 상세 · 자원 현황 화면 |
| `03.sandbox_deploy/update-task.sh <과제> <항목>=<값> [<항목>=<값>] [--watch] [--dry-run]` | 기존 과제 변경. 항목: `running` `cpu` `memory_gib` `disk_gb` `image` `pip` `upgrade_pip` `stop` `start` `exempt_until` | 과제 상세의 변경 · 시작 · 종료 |
| `03.sandbox_deploy/submit-request.sh <JSON 파일>` | 요청 JSON 1건 제출 | 일괄 시작 · 종료, 이미지 생성, 과제 신청 |
| `03.sandbox_deploy/request-status.sh <요청번호>` | 요청 결과 조회 | 요청 상세 화면 |
| `03.sandbox_deploy/migrate-task.sh --task … --disk … --image … --project … --gsa … [--check-only] [--watch]` | 기존 VM 과제 이전 (점검 · JSON · 제출) | 과제 신청 · 이전 과제 |

모든 스크립트는 포탈과 똑같이 "요청 JSON 을 GCS 에 올리고 Cloud Run 을 부르는" 일만 합니다.

## 단계별 명령어 전체 (복사용)

각 단계의 핵심 명령만 모은 것입니다. 확인 명령과 해석은 아래 각 단계에 있습니다. 모든 블록은 그 블록 안에서 쓰는 변수를 직접 선언하므로 하나씩 그대로 붙여 넣으면 됩니다.

```bash
# [T0] 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud auth list --filter=status:ACTIVE --format="value(account)"
gcloud container clusters describe gke-sbx-main-an3 --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(status)"
gcloud compute forwarding-rules describe fr-alb-sbxtest01-shared-https --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(IPAddress)"
kubectl -n sbx-general-task01 get deployment jupyter
```

```bash
# [T1] 실행 위치: infra-son01 | 대상: 로컬 저장소 ~/GCP_SBX_Test04 | 실행 계정: VM 로그인 사용자 (Deploy key 등록 후)
if [ -d ~/GCP_SBX_Test04/.git ]; then git -C ~/GCP_SBX_Test04 pull -q origin main; else git clone -q git@github-test04:sonmap/GCP_SBX_Test04.git ~/GCP_SBX_Test04; fi
git -C ~/GCP_SBX_Test04 log --oneline -1
```

```bash
# [T2-1·2] 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export SBX_MANAGER="sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" --role=roles/container.developer --condition=None --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(etag)"
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" --member="serviceAccount:${SBX_MANAGER}" --role=roles/storage.objectUser --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(etag)"
```

```bash
# [T2-3] 실행 위치: infra-son01 또는 Cloud Shell | 대상: gcp-prod-edp-edge-509423 | 실행 계정: admin@sonmap.net
export AR_PROJECT="gcp-prod-edp-edge-509423"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="admin@sonmap.net"
export SBX_MANAGER="sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud artifacts repositories add-iam-policy-binding ar-sbxtest01-platform --project="${AR_PROJECT}" --location="${REGION}" --member="serviceAccount:${SBX_MANAGER}" --role=roles/artifactregistry.reader --account="${VPC_ADMIN_ACCOUNT}" --format="value(etag)"
```

```bash
# [T3] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
git pull -q origin main
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export BUILD_STAGING_BUCKET="gcp-sbx-gke01-sbxtest01-build-source"
export COMMIT_SHA="$(git rev-parse HEAD)"
export RELEASE_ID="git-$(git rev-parse --short=12 HEAD)"
echo "RELEASE_ID=${RELEASE_ID}"
gcloud builds submit . --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" --config=03.sandbox_deploy/03.3.gke/cloudbuild/platform-release.yaml --substitutions="_RELEASE_ID=${RELEASE_ID},_COMMIT_SHA=${COMMIT_SHA}"
./03.sandbox_deploy/provisioner-get.sh /health
```

```bash
# [T4] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Run (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/provisioner-get.sh /tasks
./03.sandbox_deploy/provisioner-get.sh /tasks/task01
./03.sandbox_deploy/provisioner-get.sh /tasks/task01/resources
./03.sandbox_deploy/provisioner-get.sh /requests/REQ-TEST-TASK01-012
```

```bash
# [T5] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 running=false
kubectl -n sbx-general-task01 get deployment jupyter
./03.sandbox_deploy/update-task.sh task01 running=true
kubectl -n sbx-general-task01 rollout status deployment/jupyter --timeout=600s
curl -sk -o /dev/null -w "HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/general/task01/hub/login
```

```bash
# [T6] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 stop=22:00
./03.sandbox_deploy/provisioner-get.sh /tasks/task01 | grep -A3 '"schedule"'
```

```bash
# [T7] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 cpu=4 memory_gib=16 --watch
kubectl -n sbx-general-task01 get deployment jupyter -o jsonpath='{.spec.template.spec.containers[0].resources.requests}{"\n"}'
kubectl -n sbx-general-task01 get pvc data -o jsonpath='{.metadata.creationTimestamp} {.status.phase}{"\n"}'
./03.sandbox_deploy/update-task.sh task01 cpu=8 memory_gib=64 --watch
```

```bash
# [T8] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
# 먼저 T8-1 (PyPI 저장소 만들기) 과 T8-2 (릴리스 다시 게시) 를 실행함
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 pip=tabulate==0.9.0,six==1.16.0 --watch
export REQUEST_ID="$(python3 -c 'import json; print(json.load(open(".local/update-request.json"))["request_id"])')"
./03.sandbox_deploy/provisioner-get.sh "/requests/${REQUEST_ID}" | grep -A8 '"packages"'
kubectl -n sbx-general-task01 rollout status deployment/jupyter --timeout=600s
kubectl -n sbx-general-task01 exec deploy/jupyter -c jupyter -- tail -n 6 /home/jupyter/.sandbox/pip-install.log
kubectl -n sbx-general-task01 exec deploy/jupyter -c jupyter -- ls /home/jupyter/.sandbox/site-packages
```

```bash
# [T9] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 새 과제 task11 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh .local/task11-create.json --watch   # v21-task01-create.json 에서 이름 · 영역 변경한 파일
kubectl -n sbx-sa-task11 get deployment,service,pvc,resourcequota
curl -sk -o /dev/null -w "HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/sa/task11/hub/login
```

```bash
# [T10] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 새 과제 task31 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-task31-pods.json --watch
kubectl -n sbx-general-task31 get deployment,service,pvc,configmap
curl -sk -o /dev/null -w "user01-a HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/general/task31/user01-a/hub/login
```

```bash
# [T11] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 모든 과제 · 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-scale-all.json
kubectl get deployment -A | grep sbx-
./03.sandbox_deploy/submit-request.sh v21-start-task01.json
./03.sandbox_deploy/submit-request.sh v21-stop-task01.json
```

```bash
# [T12] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Artifact Registry ar-sbxtest01-platform | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-image-build.json --watch
./03.sandbox_deploy/provisioner-get.sh /images
```

```bash
# [T13] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: infra-son01 (로컬) | 실행 계정: VM 로그인 사용자 (sudo 가능)
cd ~/GCP_SBX_Test04
./06.portal/install.sh
export BILLING_ACCOUNT="019BE7-53DD39-AF5098"
export FOLDER_ID="154455658682"
export ADMIN_ACCOUNT="user01@sonmap.net"
python3 -c 'import json,sys; p="06.portal/config.json"; c=json.load(open(p,encoding="utf-8")); c["billing_account"],c["folder_id"],c["gcloud_account"]=sys.argv[1:]; json.dump(c,open(p,"w",encoding="utf-8"),ensure_ascii=False,indent=2)' "${BILLING_ACCOUNT}" "${FOLDER_ID}" "${ADMIN_ACCOUNT}"
sudo systemctl restart sandbox-portal.service
cd 06.portal
set -a && . ./.env && set +a
.venv/bin/python manage.py add-user user01@sonmap.net admin
.venv/bin/python manage.py sync
curl -s -o /dev/null -w "HTTP %{http_code}\n" http://127.0.0.1:8088/login
```

```bash
# [T13-PC] 실행 위치: PC (PowerShell 은 gcloud 대신 gcloud.cmd) | 대상: infra-son01:8088 | 실행 계정: admin@sonmap.net
gcloud compute ssh infra-son01 --project=gcp-prod-edp-hub-vpchost --zone=asia-northeast3-b --account=admin@sonmap.net -- -L 8088:localhost:8088 -N
```

```bash
# [T14] 실행 위치: infra-son01 · ~/GCP_SBX_Test04/06.portal | 대상: 포탈 예약 실행기 (읽기 전용) | 실행 계정: VM 로그인 사용자
cd ~/GCP_SBX_Test04/06.portal
set -a && . ./.env && set +a
.venv/bin/python scheduler.py --dry-run
systemctl list-timers sandbox-portal-scheduler.timer --no-pager
```

```bash
# [T15] 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 모든 과제 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-scale-all.json
kubectl get pods -A | grep sbx- || echo "실행 중인 과제 Pod 없음"
```

### update-task.sh 항목 전체

| 항목 | 예시 (풀텍스트) | 처리 방식 |
|---|---|---|
| `running` | `./03.sandbox_deploy/update-task.sh task01 running=false` | 바로 적용 |
| `stop` | `./03.sandbox_deploy/update-task.sh task01 stop=22:00` | 바로 적용 |
| `start` | `./03.sandbox_deploy/update-task.sh task01 start=08:00` | 바로 적용 |
| `exempt_until` | `./03.sandbox_deploy/update-task.sh task01 exempt_until=2026-12-31` | 바로 적용 |
| 일정 지우기 | `./03.sandbox_deploy/update-task.sh task01 stop= start= exempt_until=` | 바로 적용 |
| `cpu` · `memory_gib` | `./03.sandbox_deploy/update-task.sh task01 cpu=4 memory_gib=16 --watch` | Cloud Build |
| `disk_gb` | `./03.sandbox_deploy/update-task.sh task01 disk_gb=200 --watch` | Cloud Build (증설만) |
| `image` | `./03.sandbox_deploy/update-task.sh task01 image=asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform/sbxtest01-jupyter-test@sha256:ab684be5bf35eee8cbbcc0f84c005b0a36962b22aac16c4a4323be3c644937c1 --watch` | Cloud Build |
| `pip` | `./03.sandbox_deploy/update-task.sh task01 pip=pandas==2.2.2,scikit-learn --watch` | Cloud Build |
| `pip` 지우기 | `./03.sandbox_deploy/update-task.sh task01 pip= --watch` | Cloud Build |
| `upgrade_pip` | `./03.sandbox_deploy/update-task.sh task01 upgrade_pip=true --watch` | Cloud Build |
| 요청 파일만 만들기 | `./03.sandbox_deploy/update-task.sh task01 cpu=4 memory_gib=16 --dry-run` | 제출 안 함 (`.local/update-request.json` 확인용) |

### submit-request.sh 예시 파일 전체

| 명령 (풀텍스트) | 내용 |
|---|---|
| `./03.sandbox_deploy/submit-request.sh v21-stop-task01.json` | task01 중지 |
| `./03.sandbox_deploy/submit-request.sh v21-start-task01.json` | task01 기동 |
| `./03.sandbox_deploy/submit-request.sh v21-scale-tasks.json` | task01 · task11 · task21 중지 |
| `./03.sandbox_deploy/submit-request.sh v21-scale-all.json` | 전체 중지 (예외 과제 제외) |
| `./03.sandbox_deploy/submit-request.sh v21-task31-pods.json --watch` | Pod 2개짜리 새 과제 task31 |
| `./03.sandbox_deploy/submit-request.sh v21-task01-packages-schedule.json --watch` | task01 에 컨테이너 1개 추가 + pip + 일정 (`document_version` 을 현재 값보다 크게 고친 뒤) |
| `./03.sandbox_deploy/submit-request.sh v21-image-build.json --watch` | 새 이미지 빌드 |
| `./03.sandbox_deploy/submit-request.sh v21-task41-gpu-vm.json --watch` | GPU VM 과제 task41 (1차 5-4 와 `boot_image` 준비 후) |

### 조회 전체

| 명령 (풀텍스트) | 내용 |
|---|---|
| `./03.sandbox_deploy/provisioner-get.sh /health` | Cloud Run 기동 확인 |
| `./03.sandbox_deploy/provisioner-get.sh /tasks` | 과제 목록 · 실행 여부 · 규격 · 일정 · 접속 주소 |
| `./03.sandbox_deploy/provisioner-get.sh /tasks/task01` | task01 의 현재 문서 전체 |
| `./03.sandbox_deploy/provisioner-get.sh /tasks/task01/resources` | task01 의 실행 중인 Pod 와 요청 자원 |
| `./03.sandbox_deploy/provisioner-get.sh /images` | 이미지 목록 |
| `./03.sandbox_deploy/provisioner-get.sh /requests/REQ-TEST-TASK01-012` | 요청 결과 (요청 번호만 바꿈) |
| `./03.sandbox_deploy/request-status.sh REQ-TEST-TASK01-012 --watch` | 요청 결과를 60초마다 다시 조회 |

---

## T0. 시작 전 상태 확인

비용 절감을 위해 꺼 둔 자원이 있으면 먼저 켭니다. 아래 네 가지가 모두 정상이어야 다음 단계로 갑니다.

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
echo "① gcloud 계정"; gcloud auth list --filter=status:ACTIVE --format="value(account)"
echo "② 클러스터"; gcloud container clusters describe gke-sbx-main-an3 --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(status)" 2>/dev/null
echo "③ ALB 전달 규칙"; gcloud compute forwarding-rules describe fr-alb-sbxtest01-shared-https --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(IPAddress)" 2>/dev/null
echo "④ task01 Pod"; kubectl -n sbx-general-task01 get deployment jupyter -o jsonpath='{.spec.replicas} / {.status.readyReplicas}{"\n"}'
```

| 번호 | 정상 출력 | 다르면 |
|---|---|---|
| ① | `user01@sonmap.net` | `gcloud auth login user01@sonmap.net --no-launch-browser` |
| ② | `RUNNING` | 클러스터가 없거나 복구 중. 1차 3-18 확인 |
| ③ | `172.31.96.2` | 전달 규칙을 지워 둔 상태. 비용 절감 복구 절차로 다시 만듦 |
| ④ | `1 / 1` (실행 중) 또는 `0 / ` (중지) | 오류가 나면 kubectl 접속 문제. 1차 4-2-0 확인 |

④ 가 `0 /` 이면 중지 상태입니다. 그대로 진행해도 됩니다(T5 에서 기동합니다).

## T1. 저장소 받기

저장소가 private 이므로 읽기 전용 키를 등록한 뒤 받습니다. 이미 `~/GCP_SBX_Test04` 가 있으면 마지막 블록만 실행합니다.

```bash
# 실행 위치: infra-son01 | 대상: infra-son01 (로컬 SSH 키) | 실행 계정: VM 로그인 사용자
ssh-keygen -t ed25519 -f ~/.ssh/gcp_sbx_test04 -N "" -C "infra-son01 Test04 read-only"
cat >> ~/.ssh/config <<'CONFIG'
Host github-test04
  HostName github.com
  User git
  IdentityFile ~/.ssh/gcp_sbx_test04
  IdentitiesOnly yes
CONFIG
chmod 600 ~/.ssh/config
cat ~/.ssh/gcp_sbx_test04.pub
```

출력된 `ssh-ed25519 …` 한 줄을 GitHub 의 `GCP_SBX_Test04` → Settings → Deploy keys → Add deploy key 에 붙여 넣습니다. **Allow write access 는 체크하지 않습니다.**

```bash
# 실행 위치: infra-son01 | 대상: 로컬 저장소 ~/GCP_SBX_Test04 | 실행 계정: VM 로그인 사용자
if [ -d ~/GCP_SBX_Test04/.git ]; then git -C ~/GCP_SBX_Test04 pull -q origin main; else git clone -q git@github-test04:sonmap/GCP_SBX_Test04.git ~/GCP_SBX_Test04; fi
cd ~/GCP_SBX_Test04
git log --oneline -1
ls 03.sandbox_deploy/update-task.sh 06.portal/install.sh 04.tests/e2e-test/README.md
```

| 정상 출력 | 실패 시 |
|---|---|
| 최신 커밋 한 줄과 파일 3개 이름 | `Permission denied (publickey)` → Deploy key 등록을 다시 확인. 연결이 멈추면 22번 포트가 막힌 것이므로 `~/.ssh/config` 의 `HostName` 을 `ssh.github.com` 으로 바꾸고 `Port 443` 줄을 추가 |

## T2. 권한 추가 3건

`02.infra-setup/infra-setup-commend.md` 의 5-1, 5-2, 5-3 을 실행합니다. 같은 명령입니다.

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export SBX_MANAGER="sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
# 5-1: 중지 · 기동을 GKE 에 바로 적용
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/container.developer --condition=None --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}" --format="value(etag)"
# 5-2: 과제 문서 갱신
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" \
  --member="serviceAccount:${SBX_MANAGER}" --role=roles/storage.objectUser --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}" --format="value(etag)"
```

```bash
# 실행 위치: infra-son01 | 대상: gcp-prod-edp-edge-509423 | 실행 계정: admin@sonmap.net
export AR_PROJECT="gcp-prod-edp-edge-509423"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="admin@sonmap.net"
export SBX_MANAGER="sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
# 5-3: 이미지 목록 조회
gcloud artifacts repositories add-iam-policy-binding ar-sbxtest01-platform --project="${AR_PROJECT}" \
  --location="${REGION}" --member="serviceAccount:${SBX_MANAGER}" --role=roles/artifactregistry.reader \
  --account="${VPC_ADMIN_ACCOUNT}" --format="value(etag)"
```

확인합니다.

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export SBX_MANAGER="sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud projects get-iam-policy "${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --flatten="bindings[].members" --filter="bindings.members:serviceAccount:${SBX_MANAGER}" --format="value(bindings.role)" | sort
```

| 정상 출력 | 실패 시 |
|---|---|
| 목록에 `roles/container.developer` 가 있음 | `PERMISSION_DENIED` → `tf-manager` 에 프로젝트 IAM 변경 권한이 없는 것. 프로젝트 소유자 계정으로 같은 명령을 `--impersonate-service-account` 없이 실행 |

5-3 은 `admin@sonmap.net` 이 infra-son01 의 gcloud 에 로그인되어 있지 않으면 Cloud Shell 에서 실행합니다. 5-3 이 안 되어도 T12 의 이미지 목록 조회만 실패하고 나머지는 진행됩니다.

## T3. 릴리스 게시

Cloud Run Provisioner 를 Test04 버전으로 바꿉니다. `03.sandbox_deploy/README.md` 1번과 같은 명령입니다.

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

끝나면 새 버전이 떠 있는지 확인합니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Run run-sbxtest01-provisioner | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud run services describe run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format="value(spec.template.spec.containers[0].image)"
./03.sandbox_deploy/provisioner-get.sh /health
```

| 정상 출력 | 실패 시 |
|---|---|
| 빌드 마지막에 `PLATFORM RELEASE READY` | 빌드 출력의 마지막 20줄을 남김 |
| 이미지 주소 끝이 `:git-<T1 의 커밋 12자리>` | 예전 값이면 빌드가 실패했거나 다른 폴더에서 실행한 것 |
| `{"status": "ok"}` 와 `HTTP 200` | `HTTP 401/403` → `sbx-manager` 의 `roles/run.invoker` (1차 3-21). `HTTP 500/503` → 새 이미지가 기동하지 못한 것. 아래 로그 명령 실행 |

```bash
# 실행 위치: infra-son01 | 대상: Cloud Run 로그 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="run-sbxtest01-provisioner" AND severity>=WARNING' \
  --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --freshness=30m --limit=20 --format="value(timestamp,textPayload)"
```

이 로그 명령은 뒤 단계에서 Cloud Run 이 `500` 을 돌려줄 때마다 같은 방법으로 씁니다.

## T4. 조회 4종 (환경 상태 확인)

아무것도 바꾸지 않습니다. 포탈이 화면을 그릴 때 쓰는 호출입니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Run (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/provisioner-get.sh /tasks
./03.sandbox_deploy/provisioner-get.sh /tasks/task01 | head -40
./03.sandbox_deploy/provisioner-get.sh /tasks/task01/resources
./03.sandbox_deploy/provisioner-get.sh /requests/REQ-TEST-TASK01-012
```

| 호출 | 정상 출력 | 실패 시 |
|---|---|---|
| `/tasks` | `"task": "task01"` 이 든 목록, `HTTP 200` | `HTTP 500` → 번들 버킷 읽기 문제. 아래 Cloud Run 로그 명령 |
| `/tasks/task01` | `"document"` 아래에 task01 의 전체 JSON | `HTTP 404` → task01 의 `applied-request.json` 이 없음 |
| `/tasks/task01/resources` | `"pods"` 에 Pod 이름 · `phase` · `cpu` · `memory_gib` (중지 상태면 빈 목록) | `HTTP 500` → **Cloud Run 이 GKE 에 닿지 못함.** T2 의 5-1 과 `GKE_ENDPOINT_MODE: dns` 확인. 이 호출이 되어야 T5 가 됩니다 |
| `/requests/REQ-TEST-TASK01-012` | `"status": "SUCCEEDED"` 와 단계 5개 | 단계가 비어 있으면 `sbx-manager` 의 `roles/config.viewer` (1차 3-24) |

`/tasks/task01/resources` 가 Test04 에서 가장 먼저 검증되는 새 경로(Cloud Run → GKE)입니다.

`HTTP 500` 이 나오면 Cloud Run 로그를 봅니다.

```bash
# 실행 위치: infra-son01 | 대상: Cloud Run 로그 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="run-sbxtest01-provisioner" AND severity>=WARNING' \
  --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --freshness=30m --limit=20 --format="value(timestamp,textPayload)"
```

## T5. 중지 · 기동

Cloud Build 없이 바로 적용됩니다. 응답이 수 초 안에 와야 합니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 running=false
kubectl -n sbx-general-task01 get deployment jupyter
kubectl -n sbx-general-task01 get pvc
```

| 정상 출력 | 뜻 |
|---|---|
| `처리 방식 예상: 바로 적용 (Cloud Build 없음)` | 요청 JSON 에서 바뀐 값이 `workload.running` 뿐 |
| `"status": "SUCCEEDED"`, `"mode": "direct"`, `HTTP 200` | Provisioner 가 GKE 에 직접 적용 |
| Deployment `READY 0/0` | Pod 가 꺼짐 |
| PVC `data` 가 `Bound` | 디스크는 그대로 |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 running=true
kubectl -n sbx-general-task01 rollout status deployment/jupyter --timeout=600s
curl -sk -o /dev/null -w "HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/general/task01/hub/login
```

| 정상 출력 | 실패 시 |
|---|---|
| `deployment "jupyter" successfully rolled out` | 노드를 새로 붙이느라 수 분 걸릴 수 있음 |
| `HTTP 200` 또는 `HTTP 302` | `503` 이면 1 ~ 2분 뒤 다시. ALB 상태 확인이 통과해야 열림 |
| (실패) `HTTP 202` 와 `"status": "ACCEPTED"` | 직접 적용에 실패해 Cloud Build 로 넘어간 것. 동작은 하지만 느림. 아래 로그 명령으로 원인 확인 (대개 5-1 권한) |

```bash
# 실행 위치: infra-son01 | 대상: Cloud Run 로그 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="run-sbxtest01-provisioner" AND severity>=WARNING' \
  --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --freshness=30m --limit=20 --format="value(timestamp,textPayload)"
```

## T6. 종료 시각 변경

일정만 바꾸는 요청도 바로 적용됩니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 stop=22:00
./03.sandbox_deploy/provisioner-get.sh /tasks | grep -A3 '"schedule"'
```

| 정상 출력 |
|---|
| `HTTP 200`, `"mode": "direct"` |
| `"schedule": { "stop": "22:00" }` |

## T7. 자원 업데이트 (CPU · 메모리)

여기서 Cloud Build 와 Terraform 이 처음 돌아갑니다. **기존 task01 의 Terraform 주소가 교체 없이 옮겨지는지**가 확인됩니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 cpu=4 memory_gib=16 --watch
```

`--watch` 가 60초마다 상태를 보여 주고 `SUCCEEDED` 또는 `FAILED` 에서 멈춥니다. 끝난 뒤 확인합니다.

```bash
# 실행 위치: infra-son01 | 대상: 과제 task01 (읽기 전용) | 실행 계정: user01@sonmap.net
kubectl -n sbx-general-task01 get deployment jupyter -o jsonpath='{.spec.template.spec.containers[0].resources.requests}{"\n"}'
kubectl -n sbx-general-task01 get pvc data -o jsonpath='{.metadata.creationTimestamp} {.status.phase}{"\n"}'
```

| 정상 출력 | 뜻 |
|---|---|
| `처리 방식 예상: Cloud Build` | 규격이 바뀌어 배포가 필요 |
| 단계 5개 모두 `ACTIVE`, `status: SUCCEEDED` | 적용 완료 |
| `{"cpu":"4","ephemeral-storage":"…","memory":"16Gi"}` (표기는 `4000m` · `16384Mi` 일 수 있음) | Pod 규격이 바뀜 |
| PVC 생성 시각이 **예전 날짜 그대로** | 디스크가 교체되지 않음 |

실패하면 빌드 로그에서 원인을 찾습니다. 요청 번호는 위 출력의 `REQUEST_ID` 입니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Build 로그 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export REQUEST_ID="$(python3 -c 'import json; print(json.load(open(".local/update-request.json"))["request_id"])')"
export BUILD_ID="$(gcloud builds list --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}" --filter="tags=$(echo "${REQUEST_ID}" | tr '[:upper:]' '[:lower:]')" \
  --limit=1 --format='value(id)')"
echo "REQUEST_ID=${REQUEST_ID} BUILD_ID=${BUILD_ID}"
# 로그 읽기는 가장 없이 user01 로 함 (tf-manager 는 로그 보기 권한이 없음)
gcloud builds log "${BUILD_ID}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  | grep -n -i "error\|destroy\|prevent_destroy\|moved\|Plan:" | head -40
```

| 로그에 보이는 것 | 뜻 | 조치 |
|---|---|---|
| `has moved to` 3줄, `Plan: … 0 to destroy` | 주소 이동 정상 | 없음 |
| `Instance cannot be destroyed` / `prevent_destroy` | 주소 이동이 안 되어 Terraform 이 교체하려다 보호 장치에 막힘. **데이터는 그대로** | 로그를 남기고 중단. `main` 에서 수정 필요 |
| `Unsupported argument` / `Invalid reference` 등 | Terraform 문법 오류 | 로그를 남기고 중단 |
| `Value for undeclared variable` | 경고일 뿐 실패 원인이 아님 | 없음 |

끝나면 원래 규격으로 되돌립니다(같은 명령, 값만 다름).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 cpu=8 memory_gib=64 --watch
```

## T8. pip 패키지 적용

Pod 가 시작할 때 패키지를 데이터 디스크에 설치하는 기능입니다. GKE 의 Pod 는 인터넷(pypi.org)에 나가지 못하므로 **Artifact Registry PyPI 원격 저장소**에서 받습니다.

> 처음 시험(2026-12-01)에서는 저장소 없이 pypi.org 로 접속해 `Connection to pypi.org timed out` 으로 실패했고, 노트북은 정상 기동했습니다. 아래 T8-1 · T8-2 를 먼저 합니다.

### T8-1. 저장소 만들기 (1차 5-6)

```bash
# 실행 위치: infra-son01 또는 Cloud Shell | 대상: gcp-prod-edp-edge-509423 | 실행 계정: admin@sonmap.net
export AR_PROJECT="gcp-prod-edp-edge-509423"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="admin@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export PIP_REPO="ar-sbxtest01-pypi"
gcloud artifacts repositories create "${PIP_REPO}" --project="${AR_PROJECT}" --location="${REGION}" \
  --repository-format=python --mode=remote-repository --remote-python-repo=PYPI \
  --description="PyPI proxy for Sandbox task Pods" --account="${VPC_ADMIN_ACCOUNT}"
gcloud artifacts repositories add-iam-policy-binding "${PIP_REPO}" --project="${AR_PROJECT}" --location="${REGION}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/artifactregistry.admin --account="${VPC_ADMIN_ACCOUNT}" \
  --format="value(etag)"
gcloud artifacts repositories describe "${PIP_REPO}" --project="${AR_PROJECT}" --location="${REGION}" \
  --account="${VPC_ADMIN_ACCOUNT}" --format="value(format,mode)"
```

| 정상 출력 | 실패 시 |
|---|---|
| 마지막 줄 `PYTHON  REMOTE_REPOSITORY` | `already exists` 는 이미 있는 것이므로 그대로 진행 |

### T8-2. 릴리스 다시 게시

`provisioner-env.yaml` 의 `PIP_REPOSITORY` 와 설치 방식 변경이 들어간 소스를 반영합니다. T3 과 같은 명령입니다.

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
echo "RELEASE_ID=${RELEASE_ID}"
gcloud builds submit . --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}" --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=03.sandbox_deploy/03.3.gke/cloudbuild/platform-release.yaml \
  --substitutions="_RELEASE_ID=${RELEASE_ID},_COMMIT_SHA=${COMMIT_SHA}"
./03.sandbox_deploy/provisioner-get.sh /health
```

### T8-3. 패키지 적용

같은 목록을 다시 보내면 바뀐 것이 없어 배포되지 않으므로, 패키지를 하나 더해 보냅니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 pip=tabulate==0.9.0,six==1.16.0 --watch
```

| 정상 출력 | 뜻 |
|---|---|
| `처리 방식 예상: Cloud Build` | 패키지 목록이 바뀌어 배포 |
| `[SUCCEEDED]` 와 warning 줄 없음 | 인프라 적용 + 설치 성공 |
| (실패) `[SUCCEEDED]` 뒤에 `warning : pip install failed in jupyter: …` | 인프라는 적용, 설치만 실패. 아래 확인 명령으로 원인 확인 |

### T8-4. 설치 결과 확인

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
export REQUEST_ID="$(python3 -c 'import json; print(json.load(open(".local/update-request.json"))["request_id"])')"
./03.sandbox_deploy/provisioner-get.sh "/requests/${REQUEST_ID}" | grep -A8 '"packages"'
./03.sandbox_deploy/provisioner-get.sh /tasks/task01/resources | grep -A4 '"packages"'
kubectl -n sbx-general-task01 rollout status deployment/jupyter --timeout=600s
kubectl -n sbx-general-task01 exec deploy/jupyter -c jupyter -- tail -n 6 /home/jupyter/.sandbox/pip-install.log
kubectl -n sbx-general-task01 exec deploy/jupyter -c jupyter -- ls /home/jupyter/.sandbox/site-packages
kubectl -n sbx-general-task01 get pod -l '!sandbox/pod' -o jsonpath='{.items[0].status.initContainerStatuses[0].state.terminated.message}{"\n"}'
```

| 확인 | 정상 출력 | 실패 시 |
|---|---|---|
| `/requests/<번호>` 의 `packages` | `"ok": true`, `"exit_code": 0` | `"ok": false` 와 `message` 에 pip 오류 |
| `/resources` 의 `pods[].packages` | `"ok": true` | 위와 같음 |
| 설치 기록 끝 | `Successfully installed six-1.16.0 tabulate-0.9.0`, `pip exit code: 0` | 아래 표 |
| `site-packages` | `tabulate` · `six` 폴더 | — |
| Pod 상태의 결과 | `exit=0` 과 `Successfully installed …` | — |

| 설치 기록의 오류 | 원인 | 조치 |
|---|---|---|
| `Connection to pypi.org timed out` | 새 릴리스가 반영되지 않아 아직 pypi.org 로 접속 | T8-2 다시, `/health` 확인 |
| `401` · `403` (`python.pkg.dev`) | 과제 서비스 계정에 저장소 읽기 권한이 없음 | 빌드 로그에서 `google_artifact_registry_repository_iam_member` 오류 확인. T8-1 의 tf-manager 권한 |
| `404` · `No matching distribution` (`python.pkg.dev`) | 저장소 이름 · 위치가 다름, 또는 패키지 이름 오타 | `PIP_REPOSITORY` 와 T8-1 의 저장소 비교 |
| `metadata.google.internal` 관련 오류 | 토큰을 받지 못함 (Workload Identity) | `kubectl -n sbx-general-task01 get sa ksa-jupyter-task01 -o yaml` 의 annotation 확인 |

브라우저에서 노트북을 열어 `import tabulate` 가 되는지 확인하면 끝까지 검증됩니다.

> 노트북 안에서 과제원이 직접 `pip install` 하는 것은 아직 이 저장소를 쓰지 않습니다(인증 토큰 처리 없음). 이미지에 `keyrings.google-artifactregistry-auth` 를 넣는 후속 작업이 필요합니다.

## T9. 신규 생성 (Pod 1개)

> 2026-12-02 정리: `run-request.sh` · 2.0 예시 `test-task*.json` 삭제. 다시 할 때는 `submit-request.sh` 와 `v21-task01-create.json` 을 복사해 이름 · 영역을 바꾼 파일을 사용함.

2.0 형식 예시로 새 과제 `task11`(종류 `sa`)을 만듭니다. Test04 의 Terraform 으로 과제가 처음부터 만들어지는지 확인합니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 새 과제 task11 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh .local/task11-create.json --watch   # v21-task01-create.json 에서 이름 · 영역 변경한 파일
```

```bash
# 실행 위치: infra-son01 | 대상: 과제 task11 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
kubectl -n sbx-sa-task11 get deployment,service,pvc,resourcequota
gcloud compute backend-services get-health bes-sbx-task11-jupyter --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(status.healthStatus[].healthState)"
curl -sk -o /dev/null -w "HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/sa/task11/hub/login
```

| 정상 출력 |
|---|
| 단계 5개 `ACTIVE`, `status: SUCCEEDED`, `url: https://sbx.sonmap.net/sa/task11/` |
| Deployment `jupyter 1/1`, Service `jupyter`, PVC `data Bound`, ResourceQuota `task-quota` |
| `HEALTHY` |
| `HTTP 200` 또는 `HTTP 302` |

### T9 이 실패했을 때 (배포 단계별 오류)

```bash
# 실행 위치: infra-son01 | 대상: Infrastructure Manager (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export TASK="task11"
gcloud infra-manager deployments list --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --filter="name~sbxtest01-${TASK}-" --format="table(name.basename(),state,latestRevision.basename())"
export FAILED_DEPLOYMENT="$(gcloud infra-manager deployments list --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --filter="name~sbxtest01-${TASK}- AND state=FAILED" --format="value(name.basename())" | head -n1)"
echo "FAILED_DEPLOYMENT=${FAILED_DEPLOYMENT}"
gcloud infra-manager deployments describe "${FAILED_DEPLOYMENT}" --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format="yaml(state,stateDetail,errorCode,tfErrors,errorLogs)"
gcloud infra-manager revisions describe "projects/${SBX_GKE_PROJECT}/locations/${REGION}/deployments/${FAILED_DEPLOYMENT}/revisions/r-0" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format="yaml(state,stateDetail,errorCode,tfErrors,errorLogs,logs)"
```

`tfErrors` 의 `errorDescription` 이 Terraform 오류 원문입니다. 이 출력을 남깁니다.

### T9 실패 사례: 결제 계정 할당량 초과 (2026-12-01)

| 항목 | 내용 |
|---|---|
| 오류 | `Cloud billing quota exceeded` — `Error setting billing account "019BE7-53DD39-AF5098" for project "projects/gcp-sbx-edp-task11"` |
| 뜻 | 결제 계정에 연결할 수 있는 프로젝트 수를 넘음. 프로젝트는 만들어졌고 결제 연결만 실패 |
| 함께 나온 오류 | `Cannot destroy project as deletion_policy is set to PREVENT` — 실패한 프로젝트를 지우려다 보호 설정에 막힘. 프로젝트는 그대로 남음 |
| 주의 | 같은 요청을 그대로 다시 내면 Terraform 이 이 프로젝트를 교체하려다 같은 보호 설정에 막혀 또 실패함 |
| 결제 명령 위치 | infra-son01 은 Restricted VIP 를 써서 Cloud Billing API 가 막힘. **결제 명령은 Cloud Shell 에서** 실행 |

**① 결제 계정 사용 현황 (Cloud Shell)**

```bash
# 실행 위치: Cloud Shell | 대상: 결제 계정 019BE7-53DD39-AF5098 (읽기 전용) | 실행 계정: admin@sonmap.net
export BILLING_ACCOUNT="019BE7-53DD39-AF5098"
gcloud billing projects list --billing-account="${BILLING_ACCOUNT}" --format="table(projectId,billingEnabled)"
```

**② 쓰지 않는 프로젝트의 결제 해제 (Cloud Shell)** — ① 목록에서 지워도 되는 시험 프로젝트를 골라 `UNUSED_PROJECT` 에 넣음. 결제가 끊기면 그 프로젝트의 유료 자원이 멈추므로 확인 후 실행. 할당량 증설을 요청하는 방법도 있음(오류 메시지의 링크).

```bash
# 실행 위치: Cloud Shell | 대상: 결제 연결 해제할 프로젝트 1개 | 실행 계정: admin@sonmap.net
export UNUSED_PROJECT="여기에-해제할-프로젝트-ID"
gcloud billing projects unlink "${UNUSED_PROJECT}"
```

**③ task11 프로젝트에 결제 연결 (Cloud Shell)**

```bash
# 실행 위치: Cloud Shell | 대상: gcp-sbx-edp-task11 | 실행 계정: admin@sonmap.net
export BILLING_ACCOUNT="019BE7-53DD39-AF5098"
export TASK_PROJECT="gcp-sbx-edp-task11"
gcloud billing projects link "${TASK_PROJECT}" --billing-account="${BILLING_ACCOUNT}"
gcloud billing projects describe "${TASK_PROJECT}" --format="value(billingEnabled)"
```

`True` 가 나와야 다음으로 감.

**④ 실패한 배포 기록만 지움 (프로젝트는 남김)**

```bash
# 실행 위치: infra-son01 | 대상: Infrastructure Manager 배포 1개 | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export FAILED_DEPLOYMENT="sbxtest01-task11-9ff392ab-project"
gcloud infra-manager deployments delete "${FAILED_DEPLOYMENT}" --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --delete-policy=abandon --quiet --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

`--delete-policy=abandon` 은 Terraform 기록만 지우고 실제 프로젝트는 지우지 않음.

**⑤ 만들어진 프로젝트를 그대로 쓰는 요청으로 다시 제출**

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task11 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
mkdir -p .local
python3 - <<'PY'
import json
path = ".local/task11-create.json"   # T9 에서 만든 파일
document = json.load(open(path, encoding="utf-8"))
document["project"]["create_project"] = False   # 이미 있는 gcp-sbx-edp-task11 을 사용
json.dump(document, open(".local/test-task11-adopt.json", "w", encoding="utf-8"), indent=2, ensure_ascii=False)
print("project.create_project =", document["project"]["create_project"])
PY
./03.sandbox_deploy/submit-request.sh .local/test-task11-adopt.json --watch
```

`10-project` 단계는 프로젝트를 새로 만들지 않고 API 활성화와 권한만 적용함. 이후 단계는 T9 와 같음.

**⑥ 결과 화면에 단계가 비어 나올 때** — Provisioner 의 단계 조회 권한(1차 3-24)을 확인함.

```bash
# 실행 위치: infra-son01 | 대상: gcp-sbx-gke01 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export SBX_MANAGER="sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
gcloud projects get-iam-policy "${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --flatten="bindings[].members" --filter="bindings.members:serviceAccount:${SBX_MANAGER}" --format="value(bindings.role)" | sort
```

목록에 `roles/config.viewer` 가 없으면 1차 3-24 를 실행함.

## T10. 신규 생성 (Pod 여러 개)

Pod 2개짜리 과제 `task31` 을 만듭니다. 둘째 Pod 는 중지 상태(`running: false`)로 만들어집니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 새 과제 task31 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-task31-pods.json --watch
```

```bash
# 실행 위치: infra-son01 | 대상: 과제 task31 (읽기 전용) | 실행 계정: user01@sonmap.net
kubectl -n sbx-general-task31 get deployment,service,pvc,configmap
curl -sk -o /dev/null -w "user01-a HTTP %{http_code}\n" --resolve sbx.sonmap.net:443:172.31.96.2 https://sbx.sonmap.net/general/task31/user01-a/hub/login
```

| 정상 출력 |
|---|
| Deployment `jupyter-user01-a 1/1`, `jupyter-user01-b 0/0` |
| Service `jupyter-user01-a`, `jupyter-user01-b` |
| PVC `data-user01-a`, `data-user01-b` |
| ConfigMap `hub-config-user01-a-jupyter`, `hub-config-user01-b-jupyter`, `pip-requirements-user01-a` |
| `user01-a HTTP 200` 또는 `302` |

이 단계는 pods 모드(`modules/jupyter-pod` 를 Pod 마다 1번)가 실제 배포로 처음 실행되는 곳이라 실패 가능성이 가장 높습니다. 실패하면 빌드 로그를 뽑아 출력을 남깁니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Build 로그 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export REQUEST_ID="$(python3 -c 'import json; print(json.load(open(".local/submit-request.json"))["request_id"])')"
export BUILD_ID="$(gcloud builds list --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}" --filter="tags=$(echo "${REQUEST_ID}" | tr '[:upper:]' '[:lower:]')" \
  --limit=1 --format='value(id)')"
echo "REQUEST_ID=${REQUEST_ID} BUILD_ID=${BUILD_ID}"
# 로그 읽기는 가장 없이 user01 로 함 (tf-manager 는 로그 보기 권한이 없음)
gcloud builds log "${BUILD_ID}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  | grep -n -i "error\|destroy\|pods\|Plan:" | head -40
```

## T11. 일괄 중지 · 기동

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 모든 과제 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-scale-all.json
kubectl get deployment -A | grep sbx-
```

| 정상 출력 |
|---|
| `HTTP 200`, `"status": "SUCCEEDED"`, 과제마다 `"result": "OK"` (이미 꺼진 과제는 `UNCHANGED`) |
| 모든 과제의 Deployment 가 `0/0` |

한 과제만 켜고 끄는 예시도 있습니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-start-task01.json
./03.sandbox_deploy/submit-request.sh v21-stop-task01.json
```

`v21-scale-tasks.json` 은 task01 · task11 · task21 을 지정합니다. 만들지 않은 과제는 `"result": "FAILED"`(no applied state)로 나오고 전체 상태가 `PARTIAL` 이 되는 것이 정상입니다.

## T12. 이미지 빌드

시험 이미지 위에 패키지를 얹은 새 이미지를 만듭니다. Private Pool 을 쓰므로 과제 배포가 도는 동안에는 대기합니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Artifact Registry ar-sbxtest01-platform | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-image-build.json --watch
./03.sandbox_deploy/provisioner-get.sh /images | head -30
```

| 정상 출력 | 실패 시 |
|---|---|
| `status: SUCCEEDED`, `image: …/sbx-user-jupyter-ml@sha256:…` | `FAILED` → 빌드 로그(`log` 줄의 주소)에서 `apt-get` 또는 `pip` 오류 확인 |
| `/images` 목록에 `sbx-user-jupyter-ml` | `HTTP 500` → 응답의 `detail` 줄이 원인. `PERMISSION_DENIED` 면 T2 의 5-3 권한 |

나온 이미지를 task01 에 적용하려면 아래를 실행합니다. 이미지 빌드 요청 번호로 결과를 읽어 digest 주소를 꺼낸 뒤 `UPDATE` 를 냅니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 task01 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
export IMAGE_REQUEST_ID="$(python3 -c 'import json; print(json.load(open(".local/submit-request.json"))["request_id"])')"
export NEW_IMAGE="$(./03.sandbox_deploy/provisioner-get.sh "/requests/${IMAGE_REQUEST_ID}" | sed '$d' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["image"]["uri"])')"
echo "IMAGE_REQUEST_ID=${IMAGE_REQUEST_ID}"
echo "NEW_IMAGE=${NEW_IMAGE}"
./03.sandbox_deploy/update-task.sh task01 "image=${NEW_IMAGE}" --watch
```

`NEW_IMAGE` 가 비어 있으면 빌드가 아직 끝나지 않았거나 실패한 것입니다. `./03.sandbox_deploy/request-status.sh "${IMAGE_REQUEST_ID}"` 로 상태를 봅니다.

### T12-2. 포탈 "새 이미지 만들기" 화면과 같은 입력으로 시험

`build-image.sh` 의 옵션 하나가 포탈 화면의 입력 칸 하나입니다. 먼저 `--dry-run` 으로 JSON 만 확인하고, 그다음 제출합니다.

| 포탈 입력 칸 | 옵션 | 생략 시 |
|---|---|---|
| 이름 | `--name` | 필수 (소문자·숫자·`-`, 저장소에는 `sbx-user-` 가 앞에 붙음) |
| 태그 | `--tag` | 필수 |
| 바탕 이미지 (digest) | `--base` (`<이름>:<태그>` 또는 `…@sha256:…`) | 시험 Jupyter 이미지 `sbxtest01-jupyter-test:v1` |
| pip 패키지 (한 줄에 하나) | `--pip` 반복 또는 `--pip-file` | 없음 (pip · apt 중 하나는 필수) |
| OS 패키지 (apt) (한 줄에 하나) | `--apt` 반복 또는 `--apt-file` | 없음 |
| 패키지 저장소 주소 | `--index-url` | 이미지 기본값 |
| 설명 | `--description` | 없음 |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Artifact Registry ar-sbxtest01-platform | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
git fetch -q origin main && git reset -q --hard origin/main
export IMAGE_NAME="jupyter-ds"
export IMAGE_TAG="v1"
export BASE_IMAGE="sbx-user-jupyter-ml:v1"
export PIP_LIST_FILE=".local/image-pip.txt"
mkdir -p .local
printf '%s\n' "# 한 줄에 하나" "pandas==2.2.2" "tabulate" > "${PIP_LIST_FILE}"
./03.sandbox_deploy/build-image.sh --name "${IMAGE_NAME}" --tag "${IMAGE_TAG}" --base "${BASE_IMAGE}" \
  --pip-file "${PIP_LIST_FILE}" --apt graphviz --description "T12-2 시험" --dry-run
./03.sandbox_deploy/build-image.sh --name "${IMAGE_NAME}" --tag "${IMAGE_TAG}" --base "${BASE_IMAGE}" \
  --pip-file "${PIP_LIST_FILE}" --apt graphviz --description "T12-2 시험" --watch
```

| 정상 출력 | 실패 시 |
|---|---|
| `--dry-run`: JSON 과 `새 이미지: …/sbx-user-jupyter-ds:v1` | `형식 오류` 줄 → 해당 입력 수정 (업로드 전 검사) |
| 제출: `HTTP 202` → `[SUCCEEDED]`, `image : …/sbx-user-jupyter-ds@sha256:…` | `HTTP 400` → 응답의 `error` 줄 |
| | `[FAILED]` → 빌드 로그에서 `apt-get` · `pip` 오류 확인 |

## T13. 포탈 설치와 화면 확인

`06.portal/README.md` 의 1 ~ 4번을 실행합니다. 요약입니다.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: infra-son01 (로컬) | 실행 계정: VM 로그인 사용자 (sudo 가능)
cd ~/GCP_SBX_Test04
./06.portal/install.sh
export BILLING_ACCOUNT="019BE7-53DD39-AF5098"
export FOLDER_ID="154455658682"
export ADMIN_ACCOUNT="user01@sonmap.net"
python3 - "${BILLING_ACCOUNT}" "${FOLDER_ID}" "${ADMIN_ACCOUNT}" <<'PY'
import json, sys
path = "06.portal/config.json"
config = json.load(open(path, encoding="utf-8"))
config["billing_account"], config["folder_id"], config["gcloud_account"] = sys.argv[1:]
json.dump(config, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
sudo systemctl restart sandbox-portal.service
cd 06.portal
set -a && . ./.env && set +a
.venv/bin/python manage.py add-user user01@sonmap.net admin
.venv/bin/python manage.py sync
curl -s -o /dev/null -w "HTTP %{http_code}\n" http://127.0.0.1:8088/login
```

| 정상 출력 | 실패 시 |
|---|---|
| `active` 두 줄 | `journalctl -u sandbox-portal.service -n 30 --no-pager` |
| `synced <과제 수> tasks` | gcloud 오류가 나오면 `config.json` 의 `gcloud_account` 와 VM 의 gcloud 로그인 확인 |
| `HTTP 200` | 위 `journalctl` 출력을 남김 |

PC 에서 포트를 연결합니다. 창을 닫으면 연결이 끊기므로 열어 둔 채로 브라우저를 씁니다.

```bash
# 실행 위치: PC (PowerShell 은 gcloud 대신 gcloud.cmd) | 대상: infra-son01:8088 | 실행 계정: admin@sonmap.net
gcloud compute ssh infra-son01 --project=gcp-prod-edp-hub-vpchost --zone=asia-northeast3-b --account=admin@sonmap.net -- -L 8088:localhost:8088 -N
```

브라우저에서 `http://localhost:8088` 을 열고 `user01@sonmap.net` 으로 로그인합니다.

| 화면 | 할 일 | 같은 명령 단계 |
|---|---|---|
| 과제 → 목록 새로 읽기 | 과제가 보임 | T4 |
| 과제 → 종료 / 시작 | "적용되었습니다 (SUCCEEDED)" | T5 |
| 과제 상세 → CPU 변경 → 변경 요청 | 요청 상세에 단계별 진행 | T7 |
| 과제 상세 → pip 패키지 입력 | 요청 상세에 진행 | T8 |
| 과제 상세 → 자원 현황 보기 | Pod 와 요청 자원 | T4 |
| 일괄 종료 (전체) | 과제별 결과 표 | T11 |
| 이미지 → 새 이미지 만들기 | 요청 상세에 이미지 주소 | T12 |
| 과제 신청 | 새 과제 생성 | T9 |

## T14. 예약 실행기

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04/06.portal | 대상: 포탈 예약 실행기 (읽기 전용) | 실행 계정: VM 로그인 사용자
cd ~/GCP_SBX_Test04/06.portal
set -a && . ./.env && set +a
.venv/bin/python scheduler.py --dry-run
systemctl list-timers sandbox-portal-scheduler.timer --no-pager
```

| 정상 출력 |
|---|
| `start: [...]` 과 `stop: [...]` 두 줄. 20시 이후에 실행 중인 과제가 있으면 `stop` 에 나옴 |
| 다음 실행 시각이 5분 이내 |

`--dry-run` 을 빼면 실제로 종료 요청을 보냅니다. 타이머가 5분마다 같은 일을 자동으로 합니다.

## T15. 마무리 (비용 절감)

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 모든 과제 | 실행 계정: user01@sonmap.net | 가장: sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-scale-all.json
kubectl get pods -A | grep sbx- || echo "실행 중인 과제 Pod 없음"
```

## T16. 기존 VM 과제 이전 (MIGRATED · 데이터 디스크 → PV)

스냅샷에서 복원해 `gcp-sbx-gke01` 에 만들어 둔 데이터 디스크를 **정적 PV · PVC** 로 붙이고, 기존 이미지로 Pod 를 띄움. 그룹 · 프로젝트 · 데이터 단계는 건너뛰고 `50-workload` 만 실행함 (결제 한도와 무관).

| 항목 | 시험 값 |
|---|---|
| 과제 이름 | `mig01` (새 이름 · 접속 주소 `https://sbx.sonmap.net/general/mig01/`) |
| 데이터 디스크 | `disk-20261201-123837` (gcp-sbx-gke01) |
| 이미지 | `…/cloud-run-source-deploy/base-notebook:latest` → digest 로 고정 |
| 기존 프로젝트 · 서비스 계정 | 시험은 task01 것을 빌려 씀: `gcp-sbx-edp-task01` · `sa-sbx-task01-notebook-1-user@…` (실제 이전은 과제 자기 프로젝트) |

```mermaid
flowchart LR
  S["스냅샷"] --> D["PD disk-20261201-123837<br/>gcp-sbx-gke01 · 같은 영역"]
  D --> PV["PV pv-sbx-general-mig01-data<br/>StorageClass sbx-static-pd · Retain"]
  PV --> PVC["PVC data (sbx-general-mig01)"]
  PVC --> POD["Pod jupyter<br/>/home/jupyter 에 마운트"]
  IMG["base-notebook@sha256"] --> POD
  POD --> ALB["ALB /general/mig01/"]
```

### T16-0. 포탈 화면으로 이전 (권장)

포탈 상단 **과제 이전** (`/tasks/migrate`, 운영자). 화면은 아래 T16-1 · T16-3 과 같은 점검 · 요청을 실행함 (`migrate-task.sh --check-only` 를 포탈 서버에서 실행하고, 점검한 요청을 포탈 이름으로 제출).

| 순서 | 화면 | 넣을 값 · 확인 |
|---|---|---|
| 1 | ① 입력 | 과제 ID `mig01` · 데이터 디스크 `disk-20261201-123837` · 이미지 `…/cloud-run-source-deploy/base-notebook:latest` · 기존 프로젝트 `gcp-sbx-edp-task01` · 서비스 계정 `sa-sbx-task01-notebook-1-user@gcp-sbx-edp-task01.iam.gserviceaccount.com` · 과제원 `user01@sonmap.net` |
| 2 | ② 점검 | 1 ~ 5분 (이미지 첫 받기). 결과 표: 디스크 영역 · 크기 · `연결된VM=0`, 이미지 digest, 이미지 안 사용자, 실행 방식. `통과` 이면 아래에 "③ 이전 신청" 버튼 |
| 3 | ③ 이전 신청 | 요청 상세 화면으로 이동 → F5 로 `RUNNING` → `SUCCEEDED` (10 ~ 15분) |
| 4 | 과제 → mig01 | "자원 현황 보기" 로 Pod `Running`, 실행 방식이 IMAGE 면 "로그인 토큰 보기" |
| 5 | 브라우저 | `https://sbx.sonmap.net/general/mig01/` → 토큰 입력 |

| 점검 실패 | 조치 |
|---|---|
| `디스크가 VM 에 연결되어 있습니다` | 원본 VM 에서 디스크 분리 후 다시 점검 |
| `이미지 점검 실패 … ErrImagePull` | T16-2 권한 부여 후 다시 점검 |
| `점검 시간이 420초를 넘었습니다` | 이미지 받는 중. 1 ~ 2분 뒤 다시 점검 (두 번째는 빠름) |

아래 T16-1 ~ T16-4 는 같은 일을 명령으로 하는 방법 (화면이 안 될 때 · 원인 확인용).

### T16-1. 점검 (변경 없음 · 임시 점검 Pod 만 잠깐 실행)

`migrate-task.sh --check-only` 가 ① 디스크 영역 · 크기 · VM 연결 여부 ② 이미지 digest ③ 이미지 안의 jupyterhub · jupyter · 실행 사용자 ④ 요청 JSON 을 확인함.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 디스크 · 이미지 점검 (default Namespace 에 임시 Pod) | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
git fetch -q origin main && git reset -q --hard origin/main
export MIGRATION_TASK="mig01"
export MIGRATION_DISK="disk-20261201-123837"
export MIGRATION_IMAGE="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy/base-notebook:latest"
export MIGRATION_PROJECT="gcp-sbx-edp-task01"
export MIGRATION_GSA="sa-sbx-task01-notebook-1-user@gcp-sbx-edp-task01.iam.gserviceaccount.com"
./03.sandbox_deploy/migrate-task.sh --task "${MIGRATION_TASK}" --disk "${MIGRATION_DISK}" --image "${MIGRATION_IMAGE}" \
  --project "${MIGRATION_PROJECT}" --gsa "${MIGRATION_GSA}" --members user01@sonmap.net --check-only
```

| 정상 출력 | 실패 시 |
|---|---|
| `zone=asia-northeast3-? size=…GB status=READY … 연결된VM=0` | `연결된VM` 이 1 이상: 디스크를 VM 에서 분리 (`gcloud compute instances detach-disk`) |
| `…/base-notebook@sha256:…` | `이미지를 찾지 못했습니다`: 주소 · 태그 확인 |
| `uid=1000 …`, `jupyter=/opt/conda/bin/jupyter` 등 | `이미지 점검 실패 … ErrImagePull`: 아래 T16-2 권한 부여 후 다시 |
| `실행 방식: IMAGE` (jupyterhub 없는 이미지) 또는 `MANAGED` | `jupyterhub 도 jupyter 도 없습니다`: 이미지 실행 명령을 알려 주면 맞춰 줌 |
| 요청 JSON 출력 · `--check-only: 제출하지 않았습니다` | |

| 실행 방식 | 언제 | Pod 안에서 |
|---|---|---|
| `MANAGED` | 이미지에 jupyterhub · configurable-http-proxy · sudospawner 가 모두 있음 | 플랫폼 JupyterHub 설정 (`hub/login`) |
| `IMAGE` | 위가 없고 jupyter 만 있음 (base-notebook 계열) | `jupyter lab --port=8081 --ServerApp.base_url=/general/mig01/ --ServerApp.root_dir=/home/jupyter` · 로그인은 토큰 |

### T16-2. (필요할 때만) GKE 노드에 이미지 저장소 읽기 권한

T16-1 에서 `ErrImagePull` · `403` 이 나올 때만 실행. GKE Autopilot 노드는 프로젝트 기본 Compute 서비스 계정으로 이미지를 받음.

```bash
# 실행 위치: infra-son01 | 대상: Artifact Registry cloud-run-source-deploy (gcp-prod-edp-edge-509423) | 실행 계정: admin@sonmap.net
export AR_PROJECT="gcp-prod-edp-edge-509423"
export AR_REPOSITORY="cloud-run-source-deploy"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="admin@sonmap.net"
export GKE_NODE_SA="402269387486-compute@developer.gserviceaccount.com"
gcloud artifacts repositories add-iam-policy-binding "${AR_REPOSITORY}" --project="${AR_PROJECT}" --location="${REGION}" \
  --member="serviceAccount:${GKE_NODE_SA}" --role=roles/artifactregistry.reader --account="${VPC_ADMIN_ACCOUNT}"
```

### T16-3. 이전 실행

T16-1 과 같은 인자에서 `--check-only` 를 `--watch` 로 바꿈.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 이전 과제 mig01 (PV · PVC · Pod · ALB 경로) | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/migrate-task.sh --task "${MIGRATION_TASK}" --disk "${MIGRATION_DISK}" --image "${MIGRATION_IMAGE}" \
  --project "${MIGRATION_PROJECT}" --gsa "${MIGRATION_GSA}" --members user01@sonmap.net --watch
```

| 정상 출력 | 실패 시 |
|---|---|
| `HTTP 202` → `[RUNNING]` → `[SUCCEEDED]` (10 ~ 15분, `50-workload` 한 단계) | `HTTP 400`: `error` 줄 |
| 단계 `workload ACTIVE` | `[FAILED]`: 출력 전체 |

### T16-4. 확인

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 과제 mig01 (읽기 전용) | 실행 계정: user01@sonmap.net
export MIGRATION_NAMESPACE="sbx-general-mig01"
kubectl get pv pv-${MIGRATION_NAMESPACE}-data -o custom-columns=NAME:.metadata.name,STATUS:.status.phase,RECLAIM:.spec.persistentVolumeReclaimPolicy,DISK:.spec.csi.volumeHandle
kubectl get pvc,pods -n "${MIGRATION_NAMESPACE}"
kubectl get events -n "${MIGRATION_NAMESPACE}" --sort-by=.lastTimestamp | tail -8
kubectl exec -n "${MIGRATION_NAMESPACE}" deploy/jupyter -- sh -c 'id; df -h /home/jupyter; ls -ln /home/jupyter | head -15'
kubectl logs -n "${MIGRATION_NAMESPACE}" deploy/jupyter | grep -o 'token=[0-9a-f]*' | tail -1
```

| 정상 출력 | 문제 · 조치 |
|---|---|
| PV `Bound` · `Retain` · `…/disks/disk-20261201-123837` | PVC `Pending`: 디스크 영역과 `storage.zone` 이 같은지 |
| Pod `1/1 Running` | 이벤트 `MountVolume … wrong fs type`: 디스크에 파티션이 있거나 ext4 가 아님 → 디스크 구성 알려 주기 |
| `df` 에 디스크 크기, `ls` 에 기존 데이터 | `Permission denied` 로 쓰기 실패: 파일 소유자(UID)가 이미지 사용자(`id` 의 uid)와 다름 → 소유자 맞추기 필요 |
| `token=…` (IMAGE 방식) | |

브라우저: `https://sbx.sonmap.net/general/mig01/` → IMAGE 방식이면 토큰 입력 화면에 위 `token=` 값 입력.

| 지켜야 할 것 | 내용 |
|---|---|
| 원본 VM · 디스크 | 지우지 않음. 되돌리기는 `update-task.sh mig01 running=false` 후 VM 기동 |
| 동시 실행 | VM 과 Pod 를 동시에 켜지 않음 (복사본이 갈라짐) |
| 디스크 보호 | PV 는 `Retain` · Terraform `prevent_destroy`. 과제를 지워도 디스크는 남음 |

## T17. 포탈 신청 형식 3종 · 이전 신청 화면

포탈 과제 신청 화면에서 **신청 유형**(신규 · 이전)과 **신청 형식**(1 Pod · 1 컨테이너 / 1 Pod · 여러 컨테이너 / 사용자별 Pod)을 고름. 화면이 만든 JSON 은 플랫폼 규격 · 검사와 같은 테스트로 확인됨.

| 형식 | 화면 입력 | 만들어지는 JSON |
|---|---|---|
| 1 Pod · 1 컨테이너 | CPU · 메모리 · 이미지 1개 | `workload.containers[1]` |
| 1 Pod · 여러 컨테이너 | 컨테이너 행 (이름 · 이미지 · CPU · 메모리) "컨테이너 추가" | `workload.containers[n]` · 포트 8081, 8082 … · 주소 `/<종류>/<과제>/<컨테이너>/` |
| 사용자별 Pod | Pod 행 (이름 · 사용자 · CPU · 메모리 · 디스크 · 기존 디스크 · 이미지) "Pod 추가" | `workload.pods[n]` · 주소 `/<종류>/<과제>/<Pod>/` · Pod 별 디스크 |
| 이전 과제 | 기존 프로젝트 · 서비스 계정 · 기존 디스크 · 실행 방식(고급) | `origin: MIGRATED` · `manage: false` · `existing_disk` |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 포탈 (sandbox-portal.service) | 실행 계정: VM 로그인 사용자 (sudo 가능)
cd ~/GCP_SBX_Test04
git fetch -q origin main && git reset -q --hard origin/main
sudo systemctl restart sandbox-portal.service
sleep 5
curl -s -o /dev/null -w "HTTP %{http_code}\n" http://127.0.0.1:8088/login
```

브라우저 `http://localhost:18088/tasks/new` 에서 확인할 것:

| 순서 | 동작 | 정상 |
|---|---|---|
| 1 | 신청 유형 "이전 과제" 선택 | 기존 프로젝트 · 서비스 계정 · 기존 디스크 칸이 나타나고, 자원 표가 "기존 것 사용" 으로 바뀜 |
| 2 | 신청 형식 "1 Pod · 여러 컨테이너" | 컨테이너 행 2개 · "컨테이너 추가" 버튼 |
| 3 | 신청 형식 "사용자별 Pod" | Pod 행 · "Pod 추가" 버튼, CPU · 메모리 칸은 Pod 행으로 이동 |
| 4 | 컨테이너 이름을 같게 넣고 신청 | "컨테이너 이름이 중복되었습니다", 입력값 유지, 요청 이력 없음 |

새 프로젝트가 필요한 신규 신청(2 · 3번 형식)의 실제 생성은 결제 한도 상황에 따라 진행. 이전 과제는 새 프로젝트를 만들지 않으므로 T16 과 같은 값으로 화면에서 신청해도 됨 (T16 을 이미 했으면 과제 이름을 바꿔서).

## T18. 개선 1차 릴리스 · 버전 고정 · 릴리스 검사 · 모듈 정리 (①②⑪)

릴리스 빌드에 단계가 2개 늘어남. 앞 단계가 실패하면 이미지 · 소스는 만들어지지 않음.

| 단계 | 하는 일 | 실패하면 |
|---|---|---|
| `terraform-lock-validate` (Terraform 1.5.7) | fmt 확인(경고만) → 단계별 `providers lock` → `validate` | 릴리스 중단 · 로그의 오류 파일 · 줄 |
| `terraform-test` (Terraform 1.9.8) | 50-workload 를 가짜 provider 로 plan (형식 A · B · C · 이전) | 릴리스 중단 (`_TF_TEST_ENFORCE=false` 로 잠시 끌 수 있음) |
| `publish-sandbox-source` | `.terraform.lock.hcl` 이 단계마다 있는지 확인 후 zip | 릴리스 중단 |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
git fetch -q origin main && git reset -q --hard origin/main
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export BUILD_STAGING_BUCKET="gcp-sbx-gke01-sbxtest01-build-source"
export BUNDLE_BUCKET="gcp-sbx-gke01-sbxtest01-bundles"
export COMMIT_SHA="$(git rev-parse HEAD)"
export RELEASE_ID="git-$(git rev-parse --short=12 HEAD)"
gcloud builds submit . --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" \
  --gcs-source-staging-dir="gs://${BUILD_STAGING_BUCKET}/source" \
  --config=03.sandbox_deploy/03.3.gke/cloudbuild/platform-release.yaml \
  --substitutions="_RELEASE_ID=${RELEASE_ID},_COMMIT_SHA=${COMMIT_SHA}"
# 확인: 소스 zip 안의 lock 파일 6개
mkdir -p .local && gcloud storage cp "gs://${BUNDLE_BUCKET}/platform-releases/${RELEASE_ID}/sandbox-source.zip" \
  .local/sandbox-source.zip --account="${ADMIN_ACCOUNT}" --quiet
python3 -c 'import sys,zipfile; [print(n) for n in zipfile.ZipFile(sys.argv[1]).namelist() if n.endswith(".terraform.lock.hcl")]' .local/sandbox-source.zip
```

| 정상 | 실패 시 |
|---|---|
| 빌드 로그 `== 50-workload` 아래 `provider registry.terraform.io/hashicorp/kubernetes` 와 `version = "2.x.x"` · `Success! The configuration is valid.` | 오류 줄 그대로 전달 |
| `terraform test` → `4 passed, 0 failed` | `_TF_TEST_ENFORCE=false` 로 다시 릴리스하고 실패 내용 전달 |
| zip 에 `deployments/<단계>/.terraform.lock.hcl` 6줄 | `publish-sandbox-source.sh` 로그 확인 |
| 배포의 `tf-init` 단계 `doesn't match any of the checksums previously recorded in the dependency lock file` | (2026-12-02 task02 05-group) 예전에 `SERVICE_MAINTAINED` 로 만든 배포가 Google 미러 패키지를 받은 것. `56dd448` 다음 커밋부터 `--provider-source=PROVIDER_SOURCE_UNSPECIFIED`(공개 레지스트리)를 항상 명시함. 그래도 같으면 `_TF_LOCK_HASHES=false` 로 다시 릴리스 (버전만 고정) |

**모듈 정리(⑪) 확인 — 적용 전에 바꾸는 것 없이 먼저 확인.** 기존 과제 상태를 새 구조(`module.pod[...]`)로 옮기는 `moved` 만 생기고 실제 변경은 없어야 함. 아래 드리프트 점검(⑨)이 새 코드로 미리보기를 만들어 확인함 (명령서 5-8 이전에도 실행 가능).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Run run-sbxtest01-provisioner | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/ops-check.sh drift-wait task01 task02
```

| 결과 | 뜻 | 다음 |
|---|---|---|
| `IN_SYNC` 2건 | 옮기기만 하고 바뀌는 것 없음 | T19 진행 |
| `DRIFT` · `update` (Deployment) | 손으로 바꾼 값이 있거나 모듈 값 차이 | changes 의 address 를 전달. UPDATE 는 아직 하지 않음 |
| `ERROR` · `prevent_destroy` | 옮기기 누락 → 디스크 · 서비스를 지우려는 계획 (보호되어 멈춤) | 진행 중지 · 출력 전달 |

## T19. 병렬 처리 — 과제별 1건 · 동시 상한 · 대기열 (③)

`MAX_PARALLEL_DEPLOYMENTS: "1"` (테스트 Pool vCPU 4). 빌드가 필요한 변경 2건을 연달아 보내면 두 번째는 `WAITING` 이 되고 첫 번째가 끝나면 시작됨. 아래 cpu · memory_gib 는 지금 값과 다르게 넣음 (같으면 바뀐 값 없음).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task01 · task02 | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task01 cpu=4 memory_gib=16
./03.sandbox_deploy/update-task.sh task02 cpu=4 memory_gib=16
./03.sandbox_deploy/ops-check.sh queue
```

| 정상 | 실패 시 |
|---|---|
| 첫 번째 응답 `status: ACCEPTED`, 두 번째 `status: WAITING` · `queue_position: 1` · `reason: 1 deployment(s) running (MAX_PARALLEL_DEPLOYMENTS=1)` | 두 번째도 ACCEPTED → 릴리스가 T18 버전인지 (`provisioner-env.yaml` 반영) |
| `queue` → running 1건(task01) · waiting 1건(task02) | |
| 첫 번째 끝난 뒤 `./03.sandbox_deploy/ops-check.sh tick` (또는 포탈 예약 실행기 5분) → `started` 에 task02 요청 | `request-status.sh <task02 요청>` 의 error.step=`dispatch` 메시지 전달 |

같은 과제 2건(task01 두 번)을 보내면 두 번째는 `reason: task task01 has a deployment in progress`. 할당량 · Pool 범위 증설은 명령서 5-10 (설정만).

## T20. 종료·보관 · 복원 · 삭제 (④)

준비: 명령서 5-11 (tf-manager 스냅샷 권한). task02 로 보관 → 복원을 시험함. 삭제는 버려도 되는 과제로만 (선택).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task02 | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
TASK=task02 ./03.sandbox_deploy/submit-request.sh v21-archive-task01.json --watch
gcloud compute snapshots list --project="${SBX_GKE_PROJECT}" --filter="labels.sandbox-task=task02" \
  --format="table(name,sourceDisk.basename(),creationTimestamp)" --account="${ADMIN_ACCOUNT}"
./03.sandbox_deploy/ops-check.sh alb task02
```

| 정상 | 실패 시 |
|---|---|
| `[SUCCEEDED]` · `result : ARCHIVED · 스냅샷 snap-task02-data-…` | 빌드 로그(`log`)의 마지막 `[RUN]` 줄 전달 |
| 스냅샷 1건 (원본 디스크 `pvc-…`) | 5-11 권한 |
| `alb task02` → `ARCHIVED_OK` · 브라우저 `…/general/task02/` 는 연결 안 됨 | `ARCHIVED_STILL_ROUTED` → 로그 확인 |
| 포탈 과제 화면 제목 옆 `보관됨` · 일괄 시작에서 `SKIPPED_ARCHIVED` | |

복원: 포탈 과제 화면 "복원" 버튼, 또는 아래 명령 (빌드로 적용 · ALB 경로 다시 연결).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task02 | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/update-task.sh task02 running=true
./03.sandbox_deploy/ops-check.sh alb task02
```

정상: 요청이 바로 적용(200)되지 않고 202 빌드 → SUCCEEDED, `alb task02` → `OK` · 정상 엔드포인트 `1/1`.

삭제(선택, 버려도 되는 과제 `<과제>`): `TASK=<과제> ./03.sandbox_deploy/submit-request.sh v21-delete-task01.json --watch` → `DELETED`. 남는 것: 프로젝트 · 그룹 · BigQuery · GCS · Namespace · PVC · 디스크 · 스냅샷. 같은 과제 ID 는 다시 쓸 수 없음 (수동 정리 후).

## T21. 사전 점검 · 다시 시도 (⑥⑤)

준비: 명령서 5-8. 없는 이미지로 바꾸면 빌드 없이 바로 400 으로 거절되어야 함.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task01 (변경 없음 · 거절 확인) | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
export MISSING_IMAGE="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform/no-such-image@sha256:$(printf '1%.0s' $(seq 64))"
./03.sandbox_deploy/update-task.sh task01 image="${MISSING_IMAGE}"
```

| 정상 | 실패 시 |
|---|---|
| `HTTP 400` · `preflight failed: image … was not found` | 202 접수 → 릴리스 · `PREFLIGHT_CHECKS` 확인 |
| 이전 과제 디스크가 VM 에 붙은 채 이전 신청 → `disk … is attached to <VM>; stop and detach it first` | |
| 권한 없는 점검은 응답 `warnings` 에만 표시 | |

다시 시도: 포탈 요청 이력에서 FAILED 요청 → "다시 시도", 또는 명령.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: FAILED 요청 1건 | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
export FAILED_REQUEST_ID="<FAILED 상태 요청 번호>"
RETRY_OF="${FAILED_REQUEST_ID}" ./03.sandbox_deploy/submit-request.sh v21-retry.json --watch
```

정상: 새 요청 번호로 같은 문서가 다시 실행됨 (`retry_of` 표시). FAILED 가 아닌 요청 → 400 `only a FAILED request can be retried`. CREATE 를 다시 시도하면 프로젝트 생성까지 다시 진행되므로 결제 한도가 있는 테스트 환경에서는 원인 해결 후 실행.

## T22. 릴리스 갱신 (⑦)

T18 릴리스 후 task01 · task02 를 새 릴리스로 다시 적용. 과제마다 UPDATE 1건(`<요청>-U001` …)이 생기고 대기열 순서대로 실행됨.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task01 · task02 | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/submit-request.sh v21-upgrade-tasks.json --watch
./03.sandbox_deploy/ops-check.sh queue
```

| 정상 | 실패 시 |
|---|---|
| `[DISPATCHED]` · `task : task01 ACCEPTED REQ-UPGRADE-…-U001` · `task02 WAITING …-U002` | `FAILED` 줄의 error 전달 |
| 각 `…-U00n` 을 `request-status.sh <번호> --watch` → SUCCEEDED · Pod 재시작 없음 (`kubectl get pods -A` 의 AGE 유지) | Pod 가 다시 시작됨 → T18 드리프트 결과와 함께 전달 |
| `provisioner-get.sh /tasks` 의 `release_id` 가 새 릴리스 | 이미 최신이면 `UNCHANGED` (`"force": true` 로 강제) |

## T23. ALB 경로 대조 · 드리프트 · 완료 알림 (⑧⑨⑩)

준비: 명령서 5-8 (조회 권한), 5-9 (토픽 · `NOTIFY_TOPIC` 설정 후 릴리스).

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 공유 ALB · 과제 전체 | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
./03.sandbox_deploy/ops-check.sh alb
./03.sandbox_deploy/ops-check.sh drift-wait
```

| 정상 | 실패 시 |
|---|---|
| `alb` → 과제마다 `OK` · 실행 중 과제 `1/1`, 중지 과제 `0/0` | `MISSING` · `WRONG_BACKEND` · `ORPHAN` 줄 전달 |
| `drift-wait` → `IN_SYNC` (과제 수만큼) | `DRIFT` 의 address · actions 전달 |
| 포탈 "운영 점검" 화면에서 같은 결과 | |

완료 알림: 시작 · 종료 1건을 보낸 뒤 구독에서 확인.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: gcp-sbx-gke01 Pub/Sub | 실행 계정: user01@sonmap.net | 가장: tf-manager · sbx-manager
cd ~/GCP_SBX_Test04
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export NOTIFY_SUBSCRIPTION_NAME="sbx-request-events-portal"
./03.sandbox_deploy/update-task.sh task02 running=false
./03.sandbox_deploy/ops-check.sh tick
gcloud pubsub subscriptions pull "${NOTIFY_SUBSCRIPTION_NAME}" --project="${SBX_GKE_PROJECT}" \
  --limit=5 --auto-ack --account="${ADMIN_ACCOUNT}" \
  --format="table(message.attributes.request_id,message.attributes.action,message.attributes.status,message.attributes.task)"
```

정상: `REQ-TASK02-… UPDATE SUCCEEDED task02` 1줄 (같은 요청은 한 번만).

## T24. 바뀐 단계만 적용 (UPDATE 단축)

이미지 · CPU · 메모리 · pip 만 바꾼 UPDATE 는 50-workload 하나와 ALB 확인만 실행됨. 05 · 10 · 30 · 40 은 "단계 코드 + 생성 파일 + 입력 값" 이 지금 적용된 것과 같으면 건너뜀.

| 건너뛰지 않는 경우 (전체 적용) | 이유 |
|---|---|
| CREATE · RETRY · UPGRADE · 보관 복원 | 처음부터 맞춰야 함 |
| 과제의 마지막 배포 빌드가 실패 · 취소 | 단계가 반쯤 적용됐을 수 있음 |
| 같은 과제 요청이 진행 중 · 대기열에 있음 | 앞 요청이 값을 바꿀 수 있음 |
| 포탈 "전체 단계 다시 적용" 체크 (`options.full_apply`) · `SKIP_UNCHANGED_STAGES: "false"` | 운영자 선택 |

포탈: task01 → 변경 → 이미지만 바꿔 변경 요청. 요청 상세의 단계 표에서 05 · 10 · 30 · 40 이 "건너뜀 (변경 없음)" 이면 정상. 걸린 시간은 아래로 확인함.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: Cloud Build 기록 (읽기 전용) | 실행 계정: user01@sonmap.net
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="user01@sonmap.net"
export TASK_NAME="task01"
gcloud builds list --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --filter="tags=task-${TASK_NAME} AND tags=sandbox-deploy" --sort-by="~createTime" --limit=5 \
  --format="table(createTime.date('%m-%d %H:%M', tz=Asia/Seoul), status, duration(start=startTime,end=finishTime,precision=0), tags[2])"
```

| 정상 | 실패 시 |
|---|---|
| 이미지 변경 빌드가 이전 빌드보다 짧음 (대략 절반 이하) · 로그에 `infra-manager deployments apply` 1번 | 요청 상세 오류 문구 · 빌드 로그 전달 |

## T24-1. 빌드 한 단계 · 경로 그대로면 ALB 확인 생략

| 변경 | 내용 |
|---|---|
| 한 단계 | 배포 빌드가 `deploy` 한 단계 (실행기 이미지 1개) · 예전에는 `terraform` → `alb` 두 단계라 이미지를 2번 받음 |
| ALB 확인 생략 | 컨테이너 · 포트 · 주소가 적용된 문서와 같은 UPDATE 는 백엔드 · NEG · URL Map 조회를 건너뛰고 Pod 응답 대기 + 결과 기록만 함 |
| 되돌리기 | `provisioner-env.yaml` 의 `DEPLOY_SINGLE_STEP: "false"` (두 단계) · 요청의 "전체 단계 다시 적용" 체크 (ALB 확인 포함 전체 실행) |

확인: task01 에서 CPU 나 이미지만 바꿔 변경 요청 → 빌드 로그에 단계가 `deploy` 하나이고 `[OK] routes unchanged: backend / URL map reconcile skipped` 가 보이면 정상. 접속 주소가 그대로 열리는지 확인함.

## T25. GKE Pod GPU 선택 · 장착 · 교체 · 제거

준비: 1차 5-13 의 할당량 확인 (쓰려는 모델 limit ≥ 1). 과제 디스크 존에서 제공되는 모델만 고를 수 있음 (task01 디스크 존은 과제 화면 "Sandbox 정보" 에서 확인).

| 순서 | 포탈 화면 | 정상 |
|---|---|---|
| 1 | task01 → 변경 → GPU 모델 `NVIDIA L4` · 개수 1 → 변경 요청 | 가격표 · 예상 비용 표시 · 요청 SUCCEEDED · 단계 표에서 05~40 "건너뜀" |
| 2 | Jupyter Terminal 에서 `nvidia-smi` (없으면 `/usr/local/nvidia/bin/nvidia-smi`) | L4 1장 표시 · 드라이버는 노드가 제공 · 학습 코드에는 CUDA 가 든 이미지가 필요 |
| 3 | 같은 화면에서 개수 2 또는 다른 모델로 변경 요청 | Pod 재시작 후 새 GPU · `/home/jupyter` 데이터 그대로 |
| 4 | GPU 모델 "없음" 으로 변경 요청 | 일반 노드로 돌아감 · `nvidia-smi` 없음 |
| 5 | 디스크 존에서 제공되지 않는 모델 선택 | 목록에서 비활성 · 직접 요청하면 "존에서만 제공됩니다" 오류 |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task01 Pod (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export TASK_NAMESPACE="sbx-general-task01"
kubectl get pods --namespace="${TASK_NAMESPACE}" \
  --output=custom-columns='POD:.metadata.name,NODE:.spec.nodeName,GPU:.spec.containers[0].resources.limits.nvidia\.com/gpu,SELECTOR:.spec.nodeSelector'
```

| 정상 | 실패 시 |
|---|---|
| GPU 장착 중: `GPU` 칸에 개수 · `SELECTOR` 에 `gke-accelerator` / 제거 후: `<none>` · `compute-class:Balanced` | Pod `Pending`: 할당량 · 재고 확인 (5-13) → 다른 모델 또는 "없음" 으로 변경 요청 |

CLI 로는 `./03.sandbox_deploy/update-task.sh task01 gpu=nvidia-l4:1 --watch` · 제거는 `gpu=` .

## T26. VM 이전 호환 — 환경 변수 · 호스트 · hostname · 노트북 pip · GPU 경로 · sudoers

릴리스 뒤 포탈 task01 → 변경 → **VM 이전 호환 · 노트북 환경 (고급)** 을 펼쳐 아래 값을 넣고 변경 요청 (Pod 1회 재시작).

| 칸 | 값 |
|---|---|
| 환경 변수 | `DLK_SBX_PORT=8081` |
| 호스트 추가 | `172.31.94.24 ldap-test.sonmap.net` |
| hostname | `sbx-task01` |
| 노트북 pip install 위치 | 과제원별 홈 (권장) |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task01 Pod (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export TASK_NAMESPACE="sbx-general-task01"
kubectl exec --namespace="${TASK_NAMESPACE}" deploy/jupyter -- sh -c \
  'hostname; grep ldap-test /etc/hosts; echo "DLK_SBX_PORT=${DLK_SBX_PORT}"; grep -c PIP_USER /etc/jupyterhub/jupyterhub_config.py; grep NoNewPrivs /proc/self/status'
```

| 정상 | 실패 시 |
|---|---|
| `sbx-task01` · `172.31.94.24 ldap-test.sonmap.net` · `DLK_SBX_PORT=8081` · `1` | 요청이 SUCCEEDED 인데 값이 없으면 Pod 가 재시작되지 않은 것 → `kubectl rollout status deploy/jupyter -n sbx-general-task01` |

노트북 (Jupyter Terminal) 에서 확인:

| 순서 | 명령 | 정상 |
|---|---|---|
| 1 | `echo $DLK_SBX_PORT $PIP_USER $PYTHONUSERBASE` | `8081 1 /home/jupyter/<계정>/.local` |
| 2 | `pip install tabulate==0.9.0` → 포탈에서 종료 · 시작 → `python -c "import tabulate; print(tabulate.__file__)"` | 재시작 뒤에도 import 됨 · 경로가 `/home/jupyter/<계정>/.local/…` |
| 3 | (GPU 장착 중일 때) `nvidia-smi` | `LD_LIBRARY_PATH` 를 직접 넣지 않아도 L4 표시 (CUDA 없는 이미지 포함) |
| 4 | (sudoers 넣은 이미지일 때) `sudo -n /opt/conda/lib/R/bin/R --version` | R 버전 표시. 위 명령의 `NoNewPrivs: 1` 이면 Autopilot 이 권한 상승을 막아 과제원 sudo 는 동작하지 않음 → 결과 기록표에 적고 R 패키지는 사용자 라이브러리 (`R_LIBS_USER`, 홈) 로 안내 |

CLI: `./03.sandbox_deploy/update-task.sh task01 env.DLK_SBX_PORT=8081 host.172.31.94.24=ldap-test.sonmap.net hostname=sbx-task01 notebook_pip=user --watch`. 이미지 sudoers: `./03.sandbox_deploy/build-image.sh --name jupyter-r --tag v1 --sudoers 'ALL ALL=(root) NOPASSWD: /opt/conda/lib/R/bin/R' --watch`.

## T27. 과제 Git 저장소 (GitHub)

준비: 1차 5-14 ① ~ ④. 포탈 task01 → 변경 → VM 이전 호환 칸의 **과제 Git 저장소 만들기** 체크 → 변경 요청.

| 순서 | 확인 | 정상 |
|---|---|---|
| 1 | 요청 화면 · 빌드 로그 | `== task repository` 다음 `[OK] repository sonmap/sbx-general-task01 created` · `deploy key … added` |
| 2 | 과제 화면 "Sandbox 정보" | `Git 저장소 sonmap/sbx-general-task01` 링크 (GitHub 비공개 저장소 · 템플릿 내용) |
| 3 | 노트북 로그아웃 · 다시 로그인 → 홈 | `sbx-general-task01/` 폴더 (clone) |
| 4 | Terminal: `cd ~/sbx-general-task01 && git pull && echo test >> README.md && git commit -am test && git push` | push 성공 (배포 키 쓰기 권한) |
| 5 | 같은 과제에 다른 변경 요청 (예: 종료 시각) | 저장소 · 키 그대로 (`unchanged`) |

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task01 저장소 기록 · Secret (읽기 전용 · 키 값은 보지 않음) | 실행 계정: user01@sonmap.net
export SBX_GKE_PROJECT="gcp-sbx-gke01"
export ADMIN_ACCOUNT="user01@sonmap.net"
export BUNDLE_BUCKET="gcp-sbx-gke01-sbxtest01-bundles"
gcloud storage cat "gs://${BUNDLE_BUCKET}/tasks/task01/repository.json" --account="${ADMIN_ACCOUNT}"
gcloud secrets get-iam-policy sbx-git-task01 --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" \
  --format="table(bindings.role,bindings.members)"
```

| 정상 | 실패 시 |
|---|---|
| `"status": "READY"` · `web_url` · Secret 읽기 권한에 과제 서비스 계정 | `"status": "ERROR"` · `message` 로 원인 확인: `HTTP 401/403` 토큰 권한 · `secret … is empty` ① · `PERMISSION_DENIED` ② · 연결 시간 초과는 Pool 외부 통신 |

## T28. 같은 과제의 대기 중 변경 합치기 (SUPERSEDED)

task01 에 배포가 진행 중일 때 (예: 이미지 변경 요청 직후) 같은 과제에 변경 요청을 연달아 2건 (종료 시각 · pip 패키지 등 빌드가 필요한 변경).

| 순서 | 확인 | 정상 |
|---|---|---|
| 1 | 두 번째 요청 화면 | `WAITING` |
| 2 | 세 번째 요청 화면 | `WAITING` · "대기 중이던 변경 REQ-… 을(를) 이 요청 하나로 합쳤습니다" |
| 3 | 두 번째 요청 화면 | `SUPERSEDED` · 합친 요청 링크 · 조회 종료 |
| 4 | 첫 배포가 끝난 뒤 | 세 번째 요청만 실행 · 과제 문서는 세 번째 요청 내용 |

포탈은 변경을 **적용된 문서**에서 고쳐 보냄. 그래서 두 번째 · 세 번째 요청은 서로의 변경을 모름: 차례로 실행해도 마지막 요청이 앞 요청의 변경을 되돌리므로, 합치기 전후 최종 결과는 같음. 두 변경이 모두 필요하면 세 번째 요청에 함께 넣음.

`COALESCE_QUEUED_UPDATES: "false"` 이면 예전처럼 차례로 실행.

**배포 중 시작 · 종료** · 다른 변경이 배포 중일 때 누른 시작 · 종료는 `WAITING` 으로 기다렸다가, 앞 배포가 끝나면 빌드 없이 바로 적용됨 (요청 화면 `SUCCEEDED` · `mode: direct`). 2026-12-07 T30 중 발견: 크기 변경 배포 중 누른 "시작" 이 전체 빌드로 돌면서 몇 분 동안 Pod 0개 → URL 에 `unconditional drop overload`.

## T29. 이전 사전 점검 (00_precheck.py)

기존 VM 이 있는 환경 (운영 · 폐쇄망) 에서 실행. Test 환경에는 `lguplus-deeplearning` 저장소 · 노트북 VM 이 없으므로 저장소 경로를 시험 이미지로 바꿔 `image` 판정만 확인.

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: 시험 이미지 저장소 (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
cd ~/GCP_SBX_Test04
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export TEST_IMAGE_PATH="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform/sbxtest01-jupyter-test"
./05.migration/00_precheck.py image --task-code task01 --base-tag v1 --image "${TEST_IMAGE_PATH}" \
  --impersonate "${TF_MANAGER}" --json
```

| 정상 | 뜻 |
|---|---|
| `"verdict": "WARN", "tag": "v1"` · `reference` 에 `@sha256:` | `v1-task01` 이 없어 공용 `v1` 을 고름 (운영에서는 `2.3-과제코드`) |

운영 VM 1대: `./05.migration/00_precheck.py --project <과제 프로젝트> --vm <VM> --zone <존> --ssh --deep` → FAIL 0건이면 `migrate-task.sh --task-code <과제코드> …` 로 이전 (05.migration/README.md).

## T30. VM 시작 스크립트 대체 — 공용 pip 폴더 · 과제 GCS 버킷 · VM 호환 이미지

**① VM 호환 이미지** · 포탈 "새 이미지 만들기" → 기반 이미지 선택 → **VM 호환 작업** 3개 체크 (gcloud-sdk · gcc11 · python-build) → 만들기. CLI: `./03.sandbox_deploy/build-image.sh --name jupyter-vmcompat --tag v1 --preset gcloud-sdk --preset gcc11 --preset python-build --watch`

빌드가 `FAILED` 이면 이미지가 없으므로 과제 이미지 교체로 넘어가지 않습니다 (digest 가 비면 `…@` 로 400 거절).

| 확인 (새 이미지로 바꾼 task01 노트북 Terminal) | 정상 |
|---|---|
| `gcc --version \| head -1` · `g++ --version \| head -1` | 11 이상 |
| `gcloud --version \| head -1` | 빌드 시점 최신 SDK |
| `ls -l /opt/conda/lib/libstdc++.so.6` | `/usr/lib/x86_64-linux-gnu/libstdc++.so.6` 로 연결 (conda 가 있는 이미지) |

**② 공용 pip 폴더 · 과제 버킷** · 포탈 task01 → 변경 → VM 이전 호환 칸에서 **공용 pip 폴더를 데이터 디스크로** (`/opt/conda/dlk/site-packages`) · **과제 GCS 버킷을 폴더로 연결** (`/home/jupyter/gcs`) 체크 → 변경 요청 (Pod 1회 재시작). CLI: `./03.sandbox_deploy/update-task.sh task01 shared_site_packages=/opt/conda/dlk/site-packages gcs_mount=/home/jupyter/gcs --watch`

```bash
# 실행 위치: infra-son01 · ~/GCP_SBX_Test04 | 대상: task01 Pod (읽기 전용) | 실행 계정: user01@sonmap.net | 가장: tf-manager
export TASK_NAMESPACE="sbx-general-task01"
kubectl get pods --namespace="${TASK_NAMESPACE}" -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.spec.initContainers[*].name}{"\n"}{end}'
kubectl exec --namespace="${TASK_NAMESPACE}" deploy/jupyter -c jupyter -- sh -c \
  'ls -ld /opt/conda/dlk/site-packages; mount | grep -E "site-packages|gcs" ; ls /home/jupyter/gcs | head -5'
```

| 정상 | 실패 시 |
|---|---|
| init 컨테이너에 `shared-site-packages` · `gke-gcsfuse-sidecar` · 폴더 권한 `drwxrwxrwx` · `/home/jupyter/gcs` 에 버킷 내용 | Pod 가 `Pending`/`Init` 에 머묾 → `kubectl describe pod` 에서 gcsfuse 오류 확인: 권한 (`storage.objects.list`) 이면 노트북 서비스 계정의 버킷 권한, 드라이버 없음이면 클러스터의 Cloud Storage FUSE CSI 사용 설정 |

노트북 Terminal: `pip install --target /opt/conda/dlk/site-packages tabulate` → 포탈에서 종료 · 시작 → `ls /opt/conda/dlk/site-packages | grep tabulate` 가 남아 있으면 정상 (데이터 디스크). `echo test > ~/gcs/t30.txt` → `gcloud storage ls gs://gcp-sbx-edp-task01-data/` 에 `t30.txt`.

## 결과 기록표

| 단계 | 결과 (성공 / 실패) | 요청 번호 또는 비고 |
|---|---|---|
| T3 릴리스 게시 | | |
| T4 조회 4종 | | |
| T5 중지 · 기동 | | |
| T6 종료 시각 | | |
| T7 자원 업데이트 | | |
| T8 pip 패키지 | | |
| T9 신규 (Pod 1개) | 보류 | 결제 한도 초과 (REQ-TEST-TASK11-001) |
| T10 신규 (Pod 여러 개) | 보류 | 결제 한도 |
| T11 일괄 중지 · 기동 | | |
| T12 이미지 빌드 | | |
| T13 포탈 | | |
| T14 예약 실행기 | | |
| T16 기존 VM 과제 이전 | | |
| T17 포탈 신청 형식 | | |
| T18 개선 릴리스 · 드리프트 IN_SYNC | 성공 | 2026-12-02 · lock 6개 · terraform test 통과 · 체크섬 오류(05-group) 수정 `5f8d4a9` |
| T19 병렬 처리 · 대기열 | 성공 | pip 변경 2건 · 순서대로 실행 |
| T20 보관 · 복원 (· 삭제) | 성공 (삭제 미시험) | task02 보관 → 복원 · ALB OK 1/1 |
| T21 사전 점검 · 다시 시도 | 성공 | 없는 이미지 400 · REQ-RETRY-20261202005631 |
| T22 릴리스 갱신 | 성공 | REQ-UPGRADE-20261202015113 · pip 있는 과제 재시작 → 수정 `a8db622` |
| T23 ALB 대조 · 드리프트 · 알림 | 성공 (알림 미시험) | ALB 문제 0건 · drift-20261202t030453 IN_SYNC · Autopilot 기본값 무시 `b38d609` |
| T24 바뀐 단계만 적용 | | |
| T24-1 빌드 한 단계 · ALB 확인 생략 | | |
| T25 GKE Pod GPU | 장착 성공 (제거 · 교체 미시험) | 2026-12-03 task01 (a 존) L4 × 1 · Driver 580.178.04 · CUDA 13.0 · `GPUS_ALL_REGIONS` 0→1 증가 승인 후 · CUDA 없는 이미지는 `LD_LIBRARY_PATH=/usr/local/nvidia/lib64` 필요 |
| T26 VM 이전 호환 (env · hosts · hostname · 노트북 pip · GPU 경로 · sudoers) | | |
| T27 과제 Git 저장소 | | |
| T28 대기 중 변경 합치기 | | |
| T29 이전 사전 점검 | | |
| T30 공용 pip 폴더 · 과제 GCS 버킷 · VM 호환 이미지 | ① 1차 실패 → 수정 · 배포 중 시작 지연 → 수정 | 2026-12-07 REQ-IMG-20261207045211 · gcloud 없는 바탕 이미지에서 gcloud-sdk 작업 중단 (dpkg-query 종료 코드 1) → 수정 · ② 미시험 |

## 이 절차에 없는 것

| 항목 | 이유 |
|---|---|
| GPU VM (`v21-task41-gpu-vm.json`) | GPU 할당량, VM 서브넷, 부팅 이미지 준비(1차 5-4)가 먼저 필요 |
| 여러 과제 일괄 이관 (VM 중지 · 스냅샷 · 디스크 생성) | `05.migration/README.md` 의 별도 절차. 1건 이전은 T16 |
| 브라우저에서의 노트북 사용 | 접속 주소로 직접 확인 |
