# 1차 인프라 구축 (운영)

운영 환경 `gcp-prod-dlk-l2comn` 에 Sandbox GKE 플랫폼을 구축하는 명령서임. 시험 환경 명령서 [`infra-setup-commend.md`](infra-setup-commend.md) 를 운영 값과 운영 절차로 바꾼 문서이며, 2026-12-09 운영 인벤토리 확인 결과를 반영함.

> **작성 범위** · 변수 값, 계정, 네트워크, 클러스터 생성, Provisioner 배포, 방화벽 · 요청 목록은 운영 기준으로 다시 썼음. 그 밖의 절은 시험 명령서의 값을 운영 값으로 치환한 것이며, 운영에서 실행해 검증한 명령은 아직 없음. 각 절은 실행 전에 조회 명령부터 확인함.

## 운영 기준 값

| 범위 | 값 |
|---|---|
| 실행 위치 | gcloud 는 `vm-dev-dlk-bizmodel-1` 의 저장소 루트, kubectl 은 QueryPie 터미널 (한 줄 명령만 가능) |
| 플랫폼 프로젝트 | `SBX_GKE_PROJECT=gcp-prod-dlk-l2comn` (번호 `625002041939`) · GKE, ALB, Cloud Build, Cloud Run, GCS. L2 배치와 같이 씀 |
| 이미지 저장소 | `AR_PROJECT=gcp-prod-edp-edge` · `AR_REPOSITORY=ar-dlk-sbx-images` (신규, edge 담당 요청) |
| Shared VPC 호스트 | `VPC_HOST_PROJECT=lguplus-edp-hub-prod-vpchost` · VPC `edp-hub-shared-prod-01` (VPC 담당 관리) |
| 클러스터 | `gkea-prod-l2comn-notebook-1` (Autopilot, 신규) |
| 과제 프로젝트 폴더 | `FOLDER_ID=89012917025` (Sandbox/Lake-Prod) |
| 위임(DWD) | 위임 계정 `sa-prod-portal-user@gcp-prod-edp-portal.iam.gserviceaccount.com` · 관리자 사용자 `gcpdlk@lguplus.co.kr` (기존 포탈과 같이 씀, 1-13) |
| 작업 그룹 | `OPERATOR_MEMBER=group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr` |
| 실행 계정 | `ADMIN_ACCOUNT` = 작업 그룹에 속한 작업자의 현재 로그인 계정 (블록마다 자동으로 읽음) |
| 서비스 계정 | `TF_MANAGER=sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com`, `SBX_MANAGER=sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` |

## 서비스 계정 구성 (2개)

| 계정 | 쓰는 곳 |
|---|---|
| `sa-l2comn-terraform` | Cloud Build · Infrastructure Manager. 실제 자원 생성 |
| `sa-l2comn-notebook-node` | **Cloud Run Provisioner 실행 + 새 클러스터 노드 실행** (통합) |

배포 계정은 시험 명령서의 `tf-manager` 를 운영에서 `sa-l2comn-terraform` 로 이름만 바꿨음 (권한과 하는 일은 같음). 플랫폼은 이 이름을 `provisioner-env.yaml` 의 `TF_MANAGER_SA` 에서 읽음.

시험 명령서의 `sbx-manager` 와 노드 계정을 `sa-l2comn-notebook-node` 하나로 합침. 이 구성에서는 노드 계정이 Provisioner 권한(클러스터 변경 · 빌드 제출 · 번들 버킷 쓰기)을 함께 가지므로, 보안 점검에서 노드 계정 과다 권한으로 지적될 수 있음. 나누려면 Provisioner 용 계정을 따로 만들고 이 문서의 `SBX_MANAGER` 값만 그 계정으로 바꾸면 됨 (노드 계정은 1-11 · 3-12 · 3-18 의 값 그대로).

기존 계정(`sa-l2comn-node`, `sa-l2comn-iac-engineer`, `sa-portal-cloudbuild` 등 8개)은 쓰지 않음.

## 시험 명령서와 달라진 곳

| 절 | 변경 |
|---|---|
| 0-0 | 작업 그룹 역할 부여 → 확인만 (그룹이 이미 역할을 가짐) |
| 1-1 · 1-2 | API · 서비스 에이전트가 이미 있음. 확인만 (켜는 명령 없음, `cloudbilling` 은 꺼진 채로 둠) |
| 1-3 | 계정 2개 생성 (`sa-l2comn-terraform`, `sa-l2comn-notebook-node`) |
| 1-11 | 프로젝트 기본 계정 대신 `sa-l2comn-notebook-node` 에 노드 권한 |
| 1-4-2 · 1-9 · 1-12 | **(삭제)** Workspace 그룹 관리자 · 폴더 · 결제 권한을 받지 않음. 위임으로 대체 |
| 1-13 | 기존 포탈의 위임(DWD) 을 같이 씀 (신규) |
| 2장 | 서브넷 · 방화벽 · IAM 은 VPC 담당 요청. 프록시 · VIP 서브넷 · Pool 대역은 재사용. 나가는 방화벽 규칙 추가 |
| 3-10 ~ 3-12 | `ar-dlk-sbx-images` 신규. edge 담당이 실행 |
| 3-13 ~ 3-16 | Okta Secret 을 실행함 (운영은 Okta 로그인) |
| 3-17 | Pool 생성 없음. `pool-prod-dlk-l2comn-2` 재사용 |
| 3-18 | 엔드포인트 서브넷 방식, 노드 계정 지정, 허용 대역 등록 없음 |
| 3-20 | 내부 전용 수신(`internal-and-cloud-load-balancing`), 기존 커넥터 연결, 설정 파일 운영 값 |
| 3-23 · 3-24 · 3-35 · 5-9 · 5-5 | 운영 해당 없음 |
| 4-1-4 | 컨트롤 플레인 접속 방식 (DNS 엔드포인트 승인 여부에 따름) |
| 4-2-0 | kubectl 은 QueryPie |
| 5-10 | Pool 을 다시 만들지 않음 (L2 공용) |
| 5-14 | GitHub → Secure Source Manager. 플랫폼 연동은 미구현 (가능) |
| 5-15 | 위임 동작 첫 확인 (신규) |

## 아직 정해지지 않은 값

이 문서는 아래 값을 **가정값**으로 적었음. 확정되면 해당 값만 바꿈.

| 항목 | 문서에 적은 값 | 확정 주체 |
|---|---|---|
| 노드 서브넷 · 대역 | `subnet-prod-l2comn-int-sbx-gke-1` · 10.133.119.0/24 | **확정** (2026-12-10) |
| Pod 보조 대역 | `subnet-prod-l2comn-notebook-pod-1` · 100.64.160.0/19 (제안) | VPC 담당 회신 대기. 노드 서브넷에 붙는 이름 · 대역을 받아야 3-18 실행 가능 |
| 엔드포인트 서브넷 | `subnet-prod-l2comn-int-sbx-gke-controlplane-1` · 10.133.141.0/28 | **생성 완료** (2026-12-10). 이름 · 대역이 처음 안에서 바뀜 (겹침 해소) |
| VIP 주소 | `subnet-prod-hub-int-lake` 에서 1개 | VPC 담당 지정 |
| 접속 이름 | `sbx.dlk.lguplus.co.kr` | 도메인 결정 (`lguplus.co.kr` 아래 전체 이름) |
| 컨트롤 플레인 접속 | DNS 엔드포인트 꺼짐으로 생성 | 보안 승인. 미승인 시 Provisioner 코드 수정 필요 |
| 과제 그룹 도메인 | `lguplus.co.kr` (위임 관리자 사용자 소속) | 1-13 위임 승인 후 확정 |
| 위임(DWD) 사용 | `sa-l2comn-terraform` → `sa-prod-portal-user` → `gcpdlk@lguplus.co.kr` | 보안 담당 · portal 담당 · Workspace 관리자 (1-13) |
| 환경 이름 | `sbxtest01` (버킷 · Cloud Run · ALB 자원 이름에 들어감) | 운영 이름을 정하면 문서와 `provisioner-env.yaml` 을 함께 바꿈 |
| Okta 주소 · 클라이언트 | 미정 | Okta 담당 |

## 명령 머리말 표기

모든 명령 블록 첫 줄은 `# 실행 위치 | 대상 | 실행 계정 [| 가장]` 형식임

**`vm-dev-dlk-bizmodel-1` 은 `gcp-prod-dlk-l2comn` 작업에만 씀.** 다른 프로젝트(`gcp-prod-edp-portal` · `gcp-prod-edp-edge` · `lguplus-edp-hub-prod-vpchost` 등)를 조회 · 변경 · 사용하는 블록은 그 프로젝트 환경에서 그 프로젝트 담당이 실행하고 결과를 회신받음

| 표기 | 뜻 | 작업 그룹 |
|---|---|---|
| `# 실행 위치: vm-dev-dlk-bizmodel-1 \| 대상: gcp-prod-dlk-l2comn …` | `gcp-prod-dlk-l2comn` 안의 작업 | VM 에서 실행 |
| 머리말 끝 `다른 프로젝트 자원: …` | `gcp-prod-dlk-l2comn` 에 자원을 만들면서 호스트 서브넷 · edge 이미지를 참조만 함 (API 호출 대상은 l2comn) | VM 에서 실행. 적힌 선행 조건 확인 후 |
| `# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → <프로젝트> 환경에서 <담당> 실행` + `# 실행 위치: <프로젝트> 환경 (<담당> 터미널 · Cloud Shell · 콘솔)` | 다른 프로젝트의 조회 · 변경. 실행 계정 · 필요 권한은 그 담당 기준 | **실행하지 않음.** 블록을 담당에게 전달하고 결과를 회신받음 |
| `# ※ 운영 사용 안 함` | VM 에서 다른 프로젝트를 써야 해서 운영에서 빼고 대체 절로 진행 | 실행하지 않음 (참고용) |

## 진행 현황

운영 환경에서 실제로 실행 · 확인한 결과임. 다음 작업은 "남은 일" 에서 고름.

| 절 | 상태 | 확인일 | 결과 |
|---|---|---|---|
| 1-1 | 확인 끝 | 2026-12-10 | 켜진 API 92개. 필요한 API 중 `cloudbilling` 만 꺼짐 (위임 방식이라 켜지 않음) |
| 1-2 | 확인 끝 | 2026-12-10 | Google 자동 계정 8개 모두 있음 |
| 1-3 | **완료** | 2026-12-10 | `sa-l2comn-terraform` (표시 이름 `L2 Sandbox notebook Terraform`), `sa-l2comn-notebook-node` (`L2 Sandbox notebook node`) 생성됨 |
| 1-4 · 1-7 · 5-11 | **완료** | 2026-12-10 | `sa-l2comn-terraform` 프로젝트 역할 18개 |
| 1-5 · 1-11 · 5-1 · 5-8 | **완료** | 2026-12-10 | `sa-l2comn-notebook-node` 프로젝트 역할 8개 |
| 1-8 | **완료 (1줄 남음)** | 2026-12-10 | 계정 단위 권한 9줄 중 8줄. ② 작업 그룹 → `sa-l2comn-notebook-node` Token Creator 는 3-22 확인 전에 넣음 (운영 동작에는 불필요) |
| 1-4-2 · 1-9 · 1-12 | **(삭제)** | 2026-12-10 | 위임으로 대체 (1-13) |
| 1-6 | 운영 해당 없음 | — | 기존 Pool 재사용 |
| 1-5 · 1-7 · 1-8 | 건너뜀 | 2026-12-10 | 1-4 행 확인으로 완료 판정 |
| 1-10 · 2장 | **확인 끝 (일부 회신 대기)** | 2026-12-10 | 노드 `subnet-prod-l2comn-int-sbx-gke-1` + Pod 보조 대역, 엔드포인트 `subnet-prod-l2comn-int-sbx-gke-controlplane-1` 10.133.141.0/28 사용 가능 (2-4 조회). VIP 서브넷 권한 콘솔 확인. GKE 자동 계정 서브넷 권한은 3-18 에서 확인. 방화벽은 3-18 뒤 |
| 1-13 | **확인 끝** | 2026-12-10 | 서명 권한 반영 (`testIamPermissions`). 1-13-3 위임 시험 빌드 `fdf04605` : 서명 · 위임 토큰 · 그룹 조회 모두 `[OK]`. 범위 `admin.directory.group` 등록 확인, Pool → Google OAuth · Admin API 경로 정상. 조회된 그룹에 `lguplus.co.kr` · `lgupluspartners.co.kr` 둘 다 있음 (같은 Workspace 고객). 남은 것: 플랫폼 위임 단계 구현 |
| 3-1 ~ 3-9 | **완료** | 2026-12-10 | 버킷 3개 (`requests` · `bundles` · `build-source`) 생성 · 권한. 환경 이름 `sbxtest01` 그대로 사용 |
| 3-10 ~ 3-12 | 요청 전 | — | edge 담당: `ar-dlk-sbx-images` 생성과 권한 |
| 3-13 ~ 3-16 | 진행 | 2026-12-10 | 기존 Secret 6개와 이름 충돌 없음 확인. `jupyter-oauth-client-id` · `-secret` 생성 · 권한. 값은 Okta 담당 입력 대기 |
| 3-17-1 | **확인 끝** | 2026-12-10 | `pool-prod-dlk-l2comn-2` RUNNING. 3-17-2 운영 해당 없음, 3-17-3 은 3-18 뒤 |
| 3-27 | **완료** | 2026-12-10 | `ip-alb-sbxtest01-shared` 예약 (`subnet-prod-hub-int-lake`, 자동 할당). 같은 서브넷 기존 l2comn 전달 규칙: 172.31.94.144:443 · 172.31.94.151:22 |
| 3-32-2 | **DNS 승인 생성 · CNAME 등록 요청 전** | 2026-12-10 | `dns-auth-sbx` (`sbx.dlk.lguplus.co.kr`, PER_PROJECT_RECORD). 공개 DNS CNAME `_acme-challenge_5pmnubpt2yfuzslr.sbx.dlk.lguplus.co.kr.` → `bcfc566a-1d32-420e-8a8e-dab70de96fb6.4.asia-northeast3.authorize.certificatemanager.goog.` 기존 `gitssm.dlk.lguplus.co.kr` 인증서(`cert-prod-l2comn-01`)와 같은 방식 |
| 3-32-3 | **인증서 생성 · 발급 대기** | 2026-12-10 | `cert-sbx-managed` (`sbx.dlk.lguplus.co.kr`) `PROVISIONING` · `AUTHORIZING`. 외부 DNS CNAME 등록 후 자동 `ACTIVE` |
| 3-18 | **완료 (설정 1건 보정 필요)** | 2026-12-10 | `gkea-prod-l2comn-notebook-1` RUNNING · 1.36.4-gke.2377003 · 엔드포인트 10.133.141.3 · 노드 계정 `sa-l2comn-notebook-node` · DNS 외부 허용 false. 노드 태그 `gke-gkea-prod-l2comn-notebook-1-b3f51528-node`. `privateEndpointEnforcementEnabled: true` 로 생성됨 (배치 클러스터는 false) → 3-18-1 로 false 로 맞춤 |

두 계정의 권한 상태는 아래 조회로 다시 확인할 수 있음 (운영 변경 없음).

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: 두 계정의 프로젝트 역할 수 · 계정 단위 권한 (조회만) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
for SA_EMAIL in sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com; do
  echo "== ${SA_EMAIL%%@*}: 프로젝트 역할 $(gcloud projects get-iam-policy "${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" \
    --flatten='bindings[].members' --filter="bindings.members:serviceAccount:${SA_EMAIL}" --format='value(bindings.role)' | wc -l)개 (기대: terraform 18, notebook-node 8)"
  gcloud iam service-accounts get-iam-policy "${SA_EMAIL}" --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" \
    --flatten="bindings[].members" --format="value(bindings.role,bindings.members)" | sed 's/^/  /'
done
```

## 실행 순서

| 순서 | 절 | 내용 | 실행 | 비고 |
|---|---|---|---|---|
| 1 | 0-0 ~ 0-2 | 작업 그룹 권한 확인, 변수 | 작업자 | |
| 2 | 1-1 · 1-2 | API · 서비스 에이전트 확인 | 작업자 | 생성 없음 |
| 3 | 1-3 | 서비스 계정 2개 생성 | 작업자 | 이후 VPC · edge 요청에 계정 주소 사용 |
| 4 | 1-4 ~ 1-8 · 1-11 | 서비스 계정 권한, 가장 권한 | 작업자 | 1-4-2 (삭제) |
| 5 | 1-13 | 위임(DWD) 사용 승인 (1-9 · 1-12 삭제) | 보안 · portal 담당 · Workspace 관리자 | 요청. 1-13-2 는 portal 환경에서 portal 담당 실행 |
| 6 | 2장 | 서브넷 · 서브넷 IAM | VPC 담당 | 요청. 방화벽은 9번 뒤 |
| 7 | 3-1 ~ 3-9 | 버킷 3개 | 작업자 → `sa-l2comn-terraform` 가장 | |
| 8 | 3-10 ~ 3-16 | 저장소 · Okta Secret | edge 담당 · 작업자 · Okta 담당 | |
| 9 | 3-17 · 3-18 | Pool 확인, 클러스터 생성 | 작업자 → `sa-l2comn-terraform` 가장 | 생성 후 노드 태그로 방화벽 요청 |
| 10 | 3-19 ~ 3-26 | 이미지 빌드, Provisioner | 작업자 → `sa-l2comn-terraform` 가장 | |
| 11 | 3-27 ~ 3-34 | VIP · ALB · 인증서 | 작업자 → `sa-l2comn-terraform` 가장 | DNS · 사내 방화벽 요청 |
| 12 | 4장 · 5장 | 실행 조건, StorageClass, 기능 준비 | 작업자 · QueryPie | |

모든 명령 블록은 혼자서 실행됨. 첫 줄에 `# 실행 위치 | 대상 | 실행 계정 | 가장` 이 있고, 그 아래에 블록이 쓰는 변수를 `export` 로 선언함. `가장` 은 `--impersonate-service-account` 로 API 를 호출하는 계정임.

### 자주 나는 오류

| 오류 | 원인 | 조치 |
|---|---|---|
| `does not have permission to access projects instance [...]` | 대상 프로젝트에 작업 그룹 역할이 없음 (호스트 · edge · 폴더는 권한 없음이 정상) | 해당 담당에게 요청 |
| `iam.serviceAccounts.getAccessToken denied` | 작업자가 아직 `sa-l2comn-terraform` 를 가장할 수 없음 (1-8 전) | 1-8 까지 진행한 뒤 실행 |
| 만든 직후 `does not exist` · `getAccessToken denied` | IAM 반영 지연 | 1 ~ 2분 뒤 다시 실행 |
| `describe` 의 `NOT_FOUND` | 아직 없는 자원 조회 | 정상. 바로 다음 `create` 를 실행 |
| `create` 의 `already exists` · `conflict` | 이미 만든 자원을 다시 만듦 | 정상. 무시하고 다음으로 |
| Cloud Run 배포가 조직 정책으로 거부 | 수신 방식이 `internal-and-cloud-load-balancing` 이 아님 | 3-20 의 `--ingress` 값 확인 |


<a name="0-공통-변수"></a>

<a name="-0-공통-변수"></a>

## 0. 공통 변수

<details>
<summary>내용 펼치기 / 접기</summary>

### 0-0. 시작 전 — 작업 그룹 권한 확인

작업 그룹 `pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr` 은 `gcp-prod-dlk-l2comn` 에서 구축에 필요한 역할을 이미 가지고 있음 (2026-12-09 확인: `iam.serviceAccountAdmin`, `resourcemanager.projectIamAdmin`, `container.admin`, `run.admin`, `storage.admin`, `compute.networkAdmin`, `compute.loadBalancerAdmin`, `certificatemanager.owner`, `serviceusage.serviceUsageAdmin` 등). 역할을 새로 주지 않고 확인만 함.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 (저장소 루트) | 대상: gcp-prod-dlk-l2comn (조회) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export OPERATOR_MEMBER="group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
echo "실행 계정: ${ADMIN_ACCOUNT}"
gcloud projects describe "${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --format='value(projectId,projectNumber,lifecycleState)'
gcloud projects get-iam-policy "${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --flatten="bindings[].members" \
  --filter="bindings.members:${OPERATOR_MEMBER}" --format="value(bindings.role)" | sort
```

| 프로젝트 밖 권한 | 작업 그룹 | 처리 |
|---|---|---|
| 호스트 `lguplus-edp-hub-prod-vpchost` | 없음 | VPC 담당 요청 (2장) |
| `gcp-prod-edp-edge` | 없음 | edge 담당 요청 (3-10 ~ 3-12) |
| 폴더 89012917025 | 없음 | **(삭제)** 요청하지 않음. 위임으로 대체 (1-9) |
| 결제 계정 · Workspace 그룹 | 없음 | 부여 불가 회신 (2026-12-10). 기존 포탈의 위임(DWD) 을 같이 씀 (1-13) |
| `sa-prod-portal-user` 서명 권한 | 없음 | portal 담당 요청 (1-13) |

각 블록이 필요한 변수를 스스로 선언하므로 새 터미널에서 0-1 을 다시 실행하지 않아도 됨. 0-1 은 전체 값을 한눈에 보는 목록임.


<a name="프로젝트-기준과-변수명"></a>

### 0-1. 프로젝트 기준과 변수명

이 작업의 주 대상은 **SBX_GKE_PROJECT=gcp-prod-dlk-l2comn**입니다. 공통 GKE와 Sandbox의 JupyterHub·Notebook Pod가 이 프로젝트에서 실행됩니다. 자동화 실행·이미지 보관은 SBX_GKE_PROJECT, Shared VPC는 VPC_HOST_PROJECT, 과제의 데이터·Query Job 자원은 2차 배포 요청의 `project.project_id`에 지정한 프로젝트에 둡니다. 신규 과제는 2차 Sandbox 배포에서 프로젝트를 생성하고, `10-project` Terraform이 필요한 API와 후속 배포용 프로젝트 IAM을 설정합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: 없음 (변수 선언) | 실행 계정: 불필요
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"              # 주 대상: Sandbox GKE
export AR_PROJECT="gcp-prod-edp-edge"         # 이미지 저장소 (기존 edge AR 사용)
export SBX_NAME="sbx01"                      # 과제·Namespace 이름
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"   # Shared VPC
```

변수명은 대소문자를 구분합니다. SBX_GKE_PROJECT를 모든 자동화·GKE 자원의 공통 프로젝트 변수로 사용합니다. Cloud Run API와 Build 배포 코드 사이의 실행 환경변수도 SBX_GKE_PROJECT로 통일했습니다. Cloud Build 사용자 치환 변수는 형식 제약에 맞춰 _SBX_GKE_PROJECT를 사용합니다. Cloud Run 설정과 API·배포 도구 이미지는 함께 갱신해야 합니다. JSON의 project.project_id·gke.project_id와 Terraform 입력 필드명은 포털 요청 규격이므로 유지합니다.

저장소 루트에서 아래 값을 확인한 뒤 블록을 복사합니다. 변수 지정과 프로젝트 번호 조회만 수행하며 자원은 생성하지 않습니다. 새로운 터미널에서는 다시 설정합니다. 이 값은 기존 PoC 기준이며 프로젝트·GKE 변경은 런타임 Schema와 YAML 입력 파일도 함께 맞춰야 합니다.

```bash
unset CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export OPERATOR_MEMBER=group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export FOLDER_ID=89012917025
export REGION=asia-northeast3
export NETWORK=edp-hub-shared-prod-01
export ILB_VIP_SUBNET=subnet-prod-hub-int-lake
export ILB_PROXY_SUBNET=subnet-prod-hub-int-http-proxy
export ILB_PROXY_CIDR=10.131.9.0/24
export MAIN_CLUSTER=gkea-prod-l2comn-notebook-1
export MAIN_SUBNET=subnet-prod-l2comn-int-sbx-gke-1
export MAIN_POD_RANGE=subnet-prod-l2comn-notebook-pod-1
export ENDPOINT_SUBNET=subnet-prod-l2comn-int-sbx-gke-controlplane-1
export BILLING_ACCOUNT=""
export TF_MANAGER="sa-l2comn-terraform@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT_NUMBER="625002041939"   # gcp-prod-dlk-l2comn 프로젝트 번호 (바뀌지 않음. 확인: gcloud projects describe gcp-prod-dlk-l2comn --format='value(projectNumber)')
```

<a name="조회-결과-확인"></a>

### 0-2. 조회 결과 확인

```bash
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: 로컬 gcloud 설정 | 실행 계정: VM 로그인 사용자
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
gcloud auth list
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
gcloud projects describe "${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" \
  --format='table(projectId,projectNumber)'
```

프로젝트 번호가 숫자가 아니거나 조회가 실패하면 1단계로 진행하지 않습니다. 서비스 계정 표시 이름은 sbx_manager/sa_l2comn_terraform, 실제 ID는 sa-l2comn-notebook-node/sa-l2comn-terraform입니다. 관리자는 여러 프로젝트와 Folder/Billing 범위에 필요한 기존 권한을 보유해야 합니다. Google 서비스 에이전트·노드 기본 SA와 Kubernetes KSA는 두 사용자 관리 계정과 별개입니다.

실행 순서: [1 관리자](#1-api와-관리자-권한) → [2 네트워크](#2-shared-vpc와-네트워크) → [2-2 서브넷별 IAM](#2-2-서브넷별-iam) → [3 공통 기반](#3-공통-기반).

</details>

<a name="1-api와-관리자-권한"></a>

<a name="-1-api와-관리자-권한"></a>

## 1. API와 관리자 권한

<details>
<summary>내용 펼치기 / 접기</summary>

API 활성화 후 서비스 에이전트와 사용자 관리 서비스 계정을 준비합니다. 작업에 필요한 IAM을 프로젝트·폴더·Shared VPC 범위별로 적용합니다.

```mermaid
flowchart TD
    A["대상 프로젝트와 관리자 계정 확인"] --> B["필요한 API 활성화"]
    B --> C["Google 서비스 에이전트 준비"]
    B --> D["sa-l2comn-terraform와 sa-l2comn-notebook-node 준비"]
    C --> E["작업 범위별 IAM 적용"]
    D --> E
    E --> F{"신규 과제에 Billing 연결이 필요한가?"}
    F -->|필요| G["결제 계정 관리자에게 권한 요청"]
    F -->|불필요| H["Shared VPC 준비"]
    G --> H
```

필요한 변수 선언을 아래 코드 블록 맨 앞에 포함했습니다. 별도 문서에서 변수를 설정할 필요 없이, 이 문서의 선언부터 같은 터미널에서 실행합니다. 변수 선언을 실행한 다음 각 단계의 `# 주석`을 보며 순서대로 실행합니다. **계정이 이미 있으면 해당 create 명령을 건너뜁니다.** Billing은 필요한 경우에만 주석을 해제합니다.

```bash
# ── 이 문서에서 사용하는 변수 선언 ──
# 아래 값을 확인하고 이 블록부터 같은 터미널에서 실행합니다.
unset CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export OPERATOR_MEMBER=group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export FOLDER_ID=89012917025
export BILLING_ACCOUNT=""
export TF_MANAGER="sa-l2comn-terraform@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT_NUMBER="625002041939"   # gcp-prod-dlk-l2comn 프로젝트 번호 (바뀌지 않음. 확인: gcloud projects describe gcp-prod-dlk-l2comn --format='value(projectNumber)')
# 프로젝트 번호는 자동 조회합니다. 조회 실패 또는 숫자가 아닌 결과이면 이후 명령을 중단합니다.

```

<a name="-1-필요한-api-활성화--cicd--shared-vpc-host--gke-프로젝트"></a>

<a name="1-필요한-api-활성화--cicd--shared-vpc-host--gke-프로젝트"></a>

### 1-1. 필요한 API — 확인만 (운영에서는 켜지 않음)

플랫폼 프로젝트 `gcp-prod-dlk-l2comn` 에서 Sandbox 가 쓰는 API 를 확인함. 운영 프로젝트라 **켜는 명령은 실행하지 않음.** 꺼진 API 가 있으면 Sandbox 에 필요한지 판단한 뒤 L2 담당과 협의해서 켬. Shared VPC 호스트 프로젝트는 VPC 담당 관리라 이 절의 대상이 아님.

```mermaid
flowchart TD
    P["플랫폼 프로젝트 · gcp-prod-dlk-l2comn"]
    P --> A["사용 설정·권한 관리"]
    P --> B["네트워크·GKE"]
    P --> C["빌드·자동 배포"]
    P --> D["저장·비밀·로그"]
    P --> E["조직·그룹"]
    A --> A1["serviceusage · iam · iamcredentials"]
    B --> B1["servicenetworking · compute · container"]
    C --> C1["cloudbuild · config · run"]
    D --> D1["artifactregistry · storage · secretmanager · logging"]
    E --> E1["cloudresourcemanager · orgpolicy · cloudidentity"]
```

`config` 는 Infrastructure Manager 에 사용함. `certificatemanager.googleapis.com` 은 [3-32절](#3-32-regional-ssl-인증서-확인-및-등록)에서 확인함.

**확인 결과 (2026-12-10)** · 켜진 API 92개. 아래 목록 중 `cloudbilling.googleapis.com` 만 꺼져 있음.

| API | 상태 | 판단 |
|---|---|---|
| `cloudbilling.googleapis.com` | 꺼짐 | **켜지 않음.** 운영에서 결제 연결은 위임(DWD) 으로 관리자 사용자가 하며([1-13](#1-13-위임dwd-사용-권한)), 그 호출은 위임 계정의 프로젝트(`gcp-prod-edp-portal`) 기준으로 처리됨. 위임 구현 후 `Cloud Billing API has not been used in project 625002041939` 오류가 나면 그때 L2 담당과 협의해서 켬 |
| 나머지 16개 | 켜짐 | 조치 없음 |

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn 의 API 사용 상태 (조회만) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export ENABLED_API_FILE="$(mktemp)"
gcloud services list --enabled --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" \
  --format="value(config.name)" | sort > "${ENABLED_API_FILE}"
echo "켜진 API 수: $(wc -l < "${ENABLED_API_FILE}")"
echo "== 꺼져 있는 API (아래가 비어 있으면 모두 켜짐)"
for API_NAME in servicenetworking serviceusage iam iamcredentials compute container cloudbuild config run \
  artifactregistry secretmanager storage logging cloudresourcemanager cloudbilling cloudidentity orgpolicy; do
  grep -qx "${API_NAME}.googleapis.com" "${ENABLED_API_FILE}" || echo "  꺼짐: ${API_NAME}.googleapis.com"
done
rm -f "${ENABLED_API_FILE}"
```

### 1-2. Google 서비스 에이전트 — 확인만

플랫폼이 쓰는 Google 자동 계정은 `gcp-prod-dlk-l2comn` 에 모두 있음 (2026-12-09 확인). 만들지 않고 확인만 함.

| 계정 (`service-625002041939@…`) | 무엇 | 쓰임 |
|---|---|---|
| `container-engine-robot` | GKE | 클러스터 생성. 새 서브넷 사용 권한 필요 (2-2) |
| `625002041939@cloudservices` | Google API | 노드 생성. 새 서브넷 사용 권한 필요 (2-2) |
| `gcp-sa-gkenode` | GKE 노드 | 노드 동작 |
| `gcp-sa-config` | Infrastructure Manager | Terraform 배포 |
| `gcp-sa-cloudbuild` | Cloud Build | `sa-l2comn-terraform` 로 빌드 실행 (1-8) |
| `serverless-robot-prod` | Cloud Run | Provisioner 이미지 받기 (3-12) |
| `gcp-sa-vpcaccess` | VPC 커넥터 | 기존 커넥터 사용 (3-20) |
| `service-networking` | 서비스 네트워킹 | Cloud Build Pool 연결 |

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn (조회) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
gcloud projects get-iam-policy "${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --flatten="bindings[].members" \
  --format="value(bindings.members)" | grep -E "container-engine-robot|cloudservices|gcp-sa-gkenode|gcp-sa-config\.|gcp-sa-cloudbuild|serverless-robot-prod|gcp-sa-vpcaccess|service-networking" | sort -u
```

8줄이 나오면 정상임. 빠진 계정이 있으면 그 서비스의 API 가 꺼져 있는 것이므로 1-1 을 다시 확인함.


<a name="-3-사용자-관리-서비스-계정--sa-l2comn-notebook-node--tf-manager"></a>

<a name="3-사용자-관리-서비스-계정--sa-l2comn-notebook-node--tf-manager"></a>

### 1-3. 사용자 관리 서비스 계정 — sa-l2comn-notebook-node · sa-l2comn-terraform

**운영에서는 2026-12-10 완료됨 (문서 앞 "진행 현황").** 다시 실행해도 `exists` 만 나옴.

자동화가 쓰는 계정 두 개를 만듭니다. 권한은 1-4 절부터 줍니다. 운영에서는 Provisioner 실행 계정과 클러스터 노드 계정을 `sa-l2comn-notebook-node` 하나로 합쳤습니다 (문서 앞의 "서비스 계정 구성" 참고).

| 계정 | 쓰는 곳 | 하는 일 |
|---|---|---|
| `sa-l2comn-notebook-node` | Cloud Run (Provisioner) · GKE 노드 | 요청 검증, 번들 생성, 배포 빌드 시작, 결과 조회. 자원을 직접 만들지 않음 |
| `sa-l2comn-terraform` | Infrastructure Manager · Cloud Build | 실제 자원 생성 (그룹 · 프로젝트 · 데이터 · GKE 워크로드 · ALB 연결). 명령서의 `--impersonate-service-account` 대상 |

요청을 받는 쪽(`sa-l2comn-notebook-node`)과 자원을 바꾸는 쪽(`sa-l2comn-terraform`)을 나눠, 요청 처리 쪽이 뚫려도 자원을 직접 바꿀 수 없게 합니다.

```bash

# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
# 있으면 "exists" 만 출력하고, 없을 때만 만듭니다. 블록 전체를 몇 번 붙여 넣어도 됩니다.
for sa in sa-l2comn-notebook-node sa-l2comn-terraform; do
  email="${sa}@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
  if gcloud iam service-accounts describe "$email" --project="${SBX_GKE_PROJECT}" \
       --account="${ADMIN_ACCOUNT}" --format='value(email)' 2>/dev/null; then
    echo "exists: $email"
  else
    gcloud iam service-accounts create "$sa" --project="${SBX_GKE_PROJECT}" \
      --display-name="L2 Sandbox notebook ${sa##*-}" --account="${ADMIN_ACCOUNT}"
  fi
done

```

처음에는 `Created service account [...]`, 다시 실행하면 `exists: …` 가 나옵니다. 둘 다 정상입니다. `PERMISSION_DENIED` 가 나오면 0-0 의 3) 부터 다시 확인합니다.

만든 직후 다음 절에서 `does not exist` 가 나오면 1분쯤 기다렸다가 같은 명령을 다시 실행합니다.

<a name="-4-tf-manager-권한--cicd-기반-구축--build--infrastructure-manager"></a>

<a name="4-tf-manager-권한--cicd-기반-구축--build--infrastructure-manager"></a>

### 1-4. sa-l2comn-terraform 권한 — CI/CD 기반 구축 · Build · Infrastructure Manager

#### 1-4-1. GCP 프로젝트 IAM 역할 부여

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/serviceusage.serviceUsageAdmin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/iam.serviceAccountAdmin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/resourcemanager.projectIamAdmin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/storage.admin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/secretmanager.admin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/artifactregistry.admin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/cloudbuild.builds.editor --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/cloudbuild.workerPoolUser --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/config.admin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/config.agent --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/run.admin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/container.admin --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/compute.viewer --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/logging.logWriter --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/serviceusage.serviceUsageConsumer --condition=None --account="${ADMIN_ACCOUNT}"
# 리전 Google 관리형 인증서와 DNS 승인을 관리하는 권한입니다.
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/certificatemanager.editor --condition=None --account="${ADMIN_ACCOUNT}"

```

<a name="5-1-tf-manager에-그룹스-관리자-역할-부여"></a>

#### 1-4-2. Google Workspace 그룹스 관리자 역할 부여 (삭제 — 위임으로 대체)

운영에서는 `sa-l2comn-terraform` 에 Workspace 관리자 역할을 주지 않음 (부여 불가 회신, 2026-12-10). 과제 그룹은 기존 포탈의 위임(DWD) 으로 관리자 사용자 `gcpdlk@lguplus.co.kr` 가 만듦. [1-13](#1-13-위임dwd-사용-권한) 참고.


<a name="-5-sa-l2comn-notebook-node-권한--요청-처리--build-제출--결과-조회"></a>

<a name="5-sa-l2comn-notebook-node-권한--요청-처리--build-제출--결과-조회"></a>

### 1-5. sa-l2comn-notebook-node 권한 — 요청 처리 · Build 제출 · 결과 조회

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/cloudbuild.builds.editor --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/cloudbuild.workerPoolUser --condition=None --account="${ADMIN_ACCOUNT}"
# 결과 조회(GET /requests/<요청번호>)에서 Infrastructure Manager 단계 상태를 읽습니다.
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/config.viewer --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/logging.logWriter --condition=None --account="${ADMIN_ACCOUNT}"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/serviceusage.serviceUsageConsumer --condition=None --account="${ADMIN_ACCOUNT}"

```

### 1-6. Private Pool 초기 구성 권한 (운영 해당 없음)

운영은 기존 Pool `pool-prod-dlk-l2comn-2` 를 재사용하므로 Pool 을 만들 권한(`roles/cloudbuild.workerPoolOwner`)을 따로 주지 않음. 서브넷과 서브넷 IAM 은 [2-1절 요청 양식](#2-1-vpc-담당-요청-양식)과 [2-2절](#2-2-서브넷별-iam)으로 VPC 담당에게 요청함.


<a name="-7-tf-manager-권한--gke--공통-로드밸런서"></a>

<a name="7-tf-manager-권한--gke--공통-로드밸런서"></a>

### 1-7. sa-l2comn-terraform 권한 — GKE · 공통 로드밸런서

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/compute.loadBalancerAdmin --condition=None --account="${ADMIN_ACCOUNT}"

```

<a name="-8-서비스-계정-사용위임-권한--운영자--두-계정--서비스-에이전트"></a>

<a name="8-서비스-계정-사용위임-권한--운영자--두-계정--서비스-에이전트"></a>

### 1-8. 서비스 계정 사용·위임 권한 — 운영자 · 두 계정 · 서비스 에이전트

![1-8 서비스 계정 사용·위임 관계](images/1-8-sa-delegation.png)

화살표 하나가 아래 명령 한 줄이고, **"누가 → 어느 계정을 쓸 수 있게 되는가"** 를 뜻합니다. 번호는 명령 순서입니다.

| 역할 | 할 수 있는 일 |
|---|---|
| Token Creator | 그 계정의 토큰을 받아 그 계정으로 직접 API 호출 (`--impersonate-service-account`) |
| Service Account User | 그 계정을 빌드 · Cloud Run 등의 실행 계정으로 지정 (`--service-account`) |

| # | 받는 쪽 → 대상 | 역할 | 쓰이는 곳 |
|---|---|---|---|
| ① | 작업 그룹 → `sa-l2comn-terraform` | Token Creator | 명령서의 `sa-l2comn-terraform` 가장 전부 |
| ② | 작업 그룹 → `sa-l2comn-notebook-node` | Token Creator | `sa-l2comn-notebook-node` 로 동작 확인 |
| ③ | 작업 그룹 → `sa-l2comn-terraform` | Service Account User | `sa-l2comn-terraform` 로 실행되는 빌드 · 배포 제출 |
| ④ | `sa-l2comn-terraform` → `sa-l2comn-notebook-node` | Service Account User | Cloud Run 을 `sa-l2comn-notebook-node` 로 배포 (3-20) |
| ⑤ | `sa-l2comn-notebook-node` → `sa-l2comn-terraform` | Service Account User | Cloud Run 이 과제 배포 빌드를 `sa-l2comn-terraform` 로 시작 |
| ⑥⑦ | `sa-l2comn-terraform` → 자기 자신 | User · Token Creator | 빌드 안에서 Infrastructure Manager 를 `sa-l2comn-terraform` 로 실행 |
| ⑧ | Infrastructure Manager 에이전트 → `sa-l2comn-terraform` | Service Account User | Terraform(05 ~ 50) 실행 |
| ⑨ | Cloud Build 에이전트 → `sa-l2comn-terraform` | Token Creator | Private Pool 빌드 실행 |

⑧⑨ 의 서비스 에이전트는 1-2 에서 만든 계정입니다. 1-2 를 건너뛰었다면 이 두 줄이 `does not exist` 로 실패합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export OPERATOR_MEMBER="group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_GKE_PROJECT_NUMBER="625002041939"   # gcp-prod-dlk-l2comn 프로젝트 번호 (바뀌지 않음. 확인: gcloud projects describe gcp-prod-dlk-l2comn --format='value(projectNumber)')
gcloud iam service-accounts add-iam-policy-binding "${TF_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="${OPERATOR_MEMBER}" --role=roles/iam.serviceAccountTokenCreator --condition=None \
  --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${SBX_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="${OPERATOR_MEMBER}" --role=roles/iam.serviceAccountTokenCreator --condition=None \
  --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${TF_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="${OPERATOR_MEMBER}" --role=roles/iam.serviceAccountUser --condition=None \
  --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${SBX_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/iam.serviceAccountUser --condition=None \
  --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${TF_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:${SBX_MANAGER}" --role=roles/iam.serviceAccountUser --condition=None \
  --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${TF_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/iam.serviceAccountUser --condition=None \
  --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${TF_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/iam.serviceAccountTokenCreator --condition=None \
  --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${TF_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:service-${SBX_GKE_PROJECT_NUMBER}@gcp-sa-config.iam.gserviceaccount.com" \
  --role=roles/iam.serviceAccountUser --condition=None --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding "${TF_MANAGER}" --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:service-${SBX_GKE_PROJECT_NUMBER}@gcp-sa-cloudbuild.iam.gserviceaccount.com" \
  --role=roles/iam.serviceAccountTokenCreator --condition=None --account="${ADMIN_ACCOUNT}"

```

**확인** · 여기까지 끝나면 작업자 이 `sa-l2comn-terraform` 를 가장할 수 있어야 합니다. 이후 `--impersonate-service-account="${TF_MANAGER}"` 가 붙은 명령은 모두 이것이 전제입니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud auth print-access-token --impersonate-service-account="${TF_MANAGER}" \
  --account="${ADMIN_ACCOUNT}" >/dev/null && echo "impersonation OK"
```

`Permission 'iam.serviceAccounts.getAccessToken' denied` 가 나오면 권한 반영 대기입니다. 1 ~ 2분 뒤 다시 실행합니다.

**Workspace 그룹 조회 확인** · 운영에서는 위임 토큰으로 확인함. [1-13-3](#1-13-위임dwd-사용-권한) 에서 실행.



<a name="-9-tf-manager-권한--지정-folder의-프로젝트-생성--iam"></a>

<a name="9-tf-manager-권한--지정-folder의-프로젝트-생성--iam"></a>

### 1-9. sa-l2comn-terraform 권한 — 지정 Folder의 과제 프로젝트 IAM (삭제 — 위임으로 대체)

운영에서는 폴더 `89012917025` 권한을 `sa-l2comn-terraform` 에 요청하지 않음. 과제 프로젝트(`gcp-sbx-edp-XXXX`)에서 하는 일은 모두 위임(DWD) 으로 관리자 사용자 `gcpdlk@lguplus.co.kr` 가 함 ([1-13](#1-13-위임dwd-사용-권한)).

| 과제 프로젝트에서 하는 일 | 원래 필요했던 폴더 권한 | 운영 |
|---|---|---|
| 신규 과제 프로젝트 생성 | `roles/resourcemanager.projectCreator` | (삭제) 위임으로 생성 |
| 과제 그룹에 `roles/bigquery.jobUser` · `roles/browser` 부여 (`30-project-iam`) | `roles/resourcemanager.projectIamAdmin` | (삭제) 위임으로 부여 |
| 과제 Jupyter 서비스 계정에 Pod 연결 `roles/iam.workloadIdentityUser` 추가 (`50-workload`, 이관 과제 포함 모든 과제) | `roles/iam.serviceAccountAdmin` | (삭제) 위임으로 추가 |

위임 구현(1-13-4) 전에 과제를 배포해야 하면, 그때만 임시로 폴더 관리자에게 `roles/iam.serviceAccountAdmin` 을 요청함.

<a name="-10-gke-서비스-에이전트의-shared-vpc-사용-권한"></a>

<a name="10-gke-서비스-에이전트의-shared-vpc-사용-권한"></a>

### 1-10. GKE 서비스 에이전트의 Shared VPC 사용 권한

1-2절에서 서비스 프로젝트의 서비스 에이전트를 준비한 뒤, 호스트 프로젝트의 `roles/container.hostServiceAgentUser` 부여를 [2-2절](#2-2-서브넷별-iam)에 따라 Shared VPC 운영팀에 요청합니다.

<a name="-11-gke-노드-기본-계정-권한--노드-실행--tf-manager의-계정-사용"></a>

<a name="11-gke-노드-기본-계정-권한--노드-실행--tf-manager의-계정-사용"></a>

### 1-11. GKE 노드 계정 권한 — 노드 실행 · sa-l2comn-terraform의 계정 사용

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_GKE_PROJECT_NUMBER="625002041939"   # gcp-prod-dlk-l2comn 프로젝트 번호 (바뀌지 않음. 확인: gcloud projects describe gcp-prod-dlk-l2comn --format='value(projectNumber)')
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" \
  --member="serviceAccount:sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com" \
  --role=roles/container.defaultNodeServiceAccount --condition=None --account="${ADMIN_ACCOUNT}"
gcloud iam service-accounts add-iam-policy-binding \
  "sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com" --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/iam.serviceAccountUser --condition=None \
  --account="${ADMIN_ACCOUNT}"

```

### 1-12. 신규 과제 프로젝트의 Billing 연결 권한 (삭제 — 위임으로 대체)

운영에서는 `sa-l2comn-terraform` 에 `roles/billing.user` 를 주지 않음 (부여 불가 회신, 2026-12-10). 결제 연결은 위임(DWD) 으로 관리자 사용자 `gcpdlk@lguplus.co.kr` 가 함. [1-13](#1-13-위임dwd-사용-권한) 참고.

<a name="1-13-위임dwd-사용-권한"></a>

### 1-13. 위임(DWD) 사용 권한 — 과제 그룹 · 과제 프로젝트 · 결제 연결

운영에서는 `sa-l2comn-terraform` 에 Workspace 그룹 관리자 역할 · `roles/billing.user` · `roles/resourcemanager.projectCreator` 를 주지 않음 (2026-12-10 부여 불가 회신). 대신 기존 포탈이 쓰는 **도메인 전체 위임(DWD)** 을 같이 씀.

| 구성 | 값 | 비고 |
|---|---|---|
| 위임 계정 (열쇠) | `sa-prod-portal-user@gcp-prod-edp-portal.iam.gserviceaccount.com` | Workspace 에 도메인 전체 위임이 등록된 계정. 새로 만들지 않음 |
| 관리자 사용자 | `gcpdlk@lguplus.co.kr` | 결제 · 그룹 · 프로젝트 생성 권한 보유. 위임 토큰은 이 사용자로 동작 |
| 지금 열쇠를 쓰는 계정 | `sa-prod-edge-api-user@gcp-prod-edp-edge.iam.gserviceaccount.com` | 기존 포탈 API. 감사 로그 `SignJwt` · `granted: true` 로 확인됨 |
| 추가로 열쇠를 쓸 계정 | `sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` | 이 절에서 요청 |

동작 순서: `sa-l2comn-terraform` 이 `sa-prod-portal-user` 에 서명(SignJwt) 요청 → 서명된 내용을 Google OAuth 에 내고 `gcpdlk@lguplus.co.kr` 로 동작하는 1시간 토큰을 받음 → 그 토큰으로 과제 그룹 생성 · 구성원 추가, 과제 프로젝트 생성, 결제 연결 → 나머지(권한 · GKE · ALB)는 `sa-l2comn-terraform` 자기 권한으로 진행.

#### 1-13-1. 승인 · 요청

| 순서 | 내용 | 승인 · 실행 주체 |
|---|---|---|
| 1 | 위임 사용 승인: 열쇠를 쓰는 계정이 1개 → 2개로 늘어남. 위임으로 하는 일: 과제 그룹 생성 · 구성원 관리, 과제 프로젝트 생성 · 결제 연결, 과제 그룹 프로젝트 권한 2개, 과제 Jupyter 서비스 계정에 Pod 연결 | 보안 담당 · `gcpdlk@lguplus.co.kr` 관리 책임자 |
| 2 | `sa-l2comn-terraform` 에 `sa-prod-portal-user` 의 `roles/iam.serviceAccountTokenCreator` 부여 | `gcp-prod-edp-portal` 프로젝트에서 서비스 계정 IAM 을 바꿀 수 있는 사람 (Owner · `roles/iam.serviceAccountAdmin` · `roles/resourcemanager.projectIamAdmin` 보유자) |
| 3 | `sa-prod-portal-user` 의 위임 범위(scope) 확인 · 필요 시 추가: 그룹 관리, `cloud-platform` | `lguplus.co.kr` Workspace 최고 관리자 (admin.google.com → 보안 → API 제어 → 도메인 전체 위임) |

위임 계정 자체와 관리자 사용자는 바꾸지 않으므로 기존 포탈 동작에는 영향이 없음.

#### 1-13-2. 현재 상태 조회

`gcp-prod-edp-portal` 의 조회이므로 `vm-dev-dlk-bizmodel-1` 에서 실행하지 않음. 아래 블록을 portal 담당(2번 승인 주체)에게 전달하고 결과를 회신받음

- 2026-12-10 VM 에서 실행한 결과: 서비스 계정 정책 `PERMISSION_DENIED`, 프로젝트 정책에 사람 관리자 없음 (`roles/iam.serviceAccountAdmin` 만 `844812383010@cloudservices` · `sa-prod-portal-user` 보유) → portal 프로젝트의 상위(폴더 · 조직) 관리자가 실행 · 승인 주체
- 회신받을 내용: ① `sa-prod-portal-user` 서명 권한(`roles/iam.serviceAccountTokenCreator`) 보유 계정 목록 ② 2번 승인 가능자

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-portal 환경에서 portal 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-portal 환경 (portal 담당 터미널 · Cloud Shell) | 대상: gcp-prod-edp-portal · sa-prod-portal-user (조회만) | 실행 계정: portal 담당 관리자 계정 (gcp-prod-edp-portal 의 roles/iam.securityReviewer 이상, 상위 폴더 · 조직 상속 포함)
export PORTAL_PROJECT="gcp-prod-edp-portal"
export DWD_SERVICE_ACCOUNT="sa-prod-portal-user@gcp-prod-edp-portal.iam.gserviceaccount.com"
export PORTAL_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
echo "== 열쇠(서명)를 쓸 수 있는 주체"
gcloud iam service-accounts get-iam-policy "${DWD_SERVICE_ACCOUNT}" --project="${PORTAL_PROJECT}" --account="${PORTAL_ADMIN_ACCOUNT}" \
  --flatten="bindings[].members" --format="table(bindings.role,bindings.members)"
echo "== 2번 승인 주체 후보 (portal 프로젝트에 직접 부여된 Owner · 서비스 계정 관리자 · IAM 관리자. 상위 상속분은 콘솔 IAM 화면에서 확인)"
gcloud projects get-iam-policy "${PORTAL_PROJECT}" --account="${PORTAL_ADMIN_ACCOUNT}" --flatten="bindings[].members" \
  --filter="bindings.role:(roles/owner OR roles/iam.serviceAccountAdmin OR roles/resourcemanager.projectIamAdmin)" \
  --format="table(bindings.role,bindings.members)"
```

#### 1-13-2-1. 서명 권한 반영 확인 (빌드 없이)

`sa-l2comn-terraform` 입장에서 `sa-prod-portal-user` 서명 권한이 있는지만 묻는 호출임. 서명 · 위임 토큰 발급은 하지 않음. portal 자원을 묻는 호출이라 VM 사용 규칙의 예외로 둠 (변경 없음).

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 (예외 · portal 자원 권한 질의만) | 대상: sa-prod-portal-user 권한 시험 (변경 없음) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export DWD_SERVICE_ACCOUNT="sa-prod-portal-user@gcp-prod-edp-portal.iam.gserviceaccount.com"
curl -s -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" 2>/dev/null)" \
  -H "Content-Type: application/json" \
  -d '{"permissions":["iam.serviceAccounts.signJwt","iam.serviceAccounts.getAccessToken"]}' \
  "https://iam.googleapis.com/v1/projects/-/serviceAccounts/${DWD_SERVICE_ACCOUNT}:testIamPermissions"
```

두 권한이 모두 나오면 반영됨 (2026-12-10 확인). `{}` 이면 권한 없음 · 반영 전.

#### 1-13-3. 동작 확인 (2 · 3번 완료 후)

`vm-dev-dlk-bizmodel-1` 에서 `gcp-prod-edp-portal` 서명을 직접 쓰지 않음. `gcp-prod-dlk-l2comn` 의 Cloud Build 를 `sa-l2comn-terraform` 으로 실행하고, 서명 · 토큰 교환 · 그룹 조회는 빌드 안에서 함. 실제 배포에서 위임을 쓰는 경로(l2comn Cloud Build · `sa-l2comn-terraform` · Pool `pool-prod-dlk-l2comn-2`)와 같음

- VM 에서 하는 일: `gcp-prod-dlk-l2comn` 에 빌드 제출 · 로그 조회만
- 빌드가 하는 일: 위임 토큰 받기 → `lguplus.co.kr` 그룹 5개 조회. 만들거나 바꾸는 것 없음
- 토큰 값은 빌드 안 변수에만 두고 로그에 출력하지 않음
- `DWD_SCOPE` 는 3번에서 확인한 등록 범위와 **정확히 같은 문자열**이어야 함. 등록되지 않은 범위면 `unauthorized_client`
- 선행: 1-13-1 의 2번 (portal 상위 권한자) · 3번 (Workspace 최고 관리자), 1-8 (작업 그룹의 `sa-l2comn-terraform` 사용 권한)

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn (Cloud Build 제출 · 조회만 하는 빌드) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 워크로드 실행: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export WORKER_POOL="projects/gcp-prod-dlk-l2comn/locations/asia-northeast3/workerPools/pool-prod-dlk-l2comn-2"
export DWD_SERVICE_ACCOUNT="sa-prod-portal-user@gcp-prod-edp-portal.iam.gserviceaccount.com"
export DWD_SUBJECT="gcpdlk@lguplus.co.kr"
export DWD_SCOPE="https://www.googleapis.com/auth/admin.directory.group"
export DWD_WORK_DIR="$(mktemp -d)"
cat > "${DWD_WORK_DIR}/dwd-check.yaml" <<'EOF'
steps:
- name: gcr.io/google.com/cloudsdktool/google-cloud-cli:slim
  entrypoint: bash
  args:
  - -c
  - |
    set -u
    ISSUED_AT="$$(date +%s)"
    printf '{"iss":"%s","sub":"%s","scope":"%s","aud":"https://oauth2.googleapis.com/token","iat":%s,"exp":%s}\n' \
      "${_DWD_SA}" "${_DWD_SUBJECT}" "${_DWD_SCOPE}" "$${ISSUED_AT}" "$$((ISSUED_AT + 600))" > /tmp/claims.json
    if ! gcloud iam service-accounts sign-jwt /tmp/claims.json /tmp/signed.jwt --iam-account="${_DWD_SA}" 2>/tmp/err.txt; then
      echo "[실패] 서명: $$(tail -1 /tmp/err.txt)  → 1-13-1 의 2번 권한 확인"; exit 0
    fi
    echo "[OK] 서명"
    # python3 은 이미지에 없음 → grep · sed 로 처리. 토큰 값은 변수에만 둠
    curl -s -X POST https://oauth2.googleapis.com/token \
      --data-urlencode "grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer" \
      --data-urlencode "assertion=$$(cat /tmp/signed.jwt)" > /tmp/token.json
    rm -f /tmp/signed.jwt
    DWD_ACCESS_TOKEN="$$(grep -o '"access_token" *: *"[^"]*"' /tmp/token.json | sed 's/.*: *"\(.*\)"/\1/')"
    if [ -z "$${DWD_ACCESS_TOKEN}" ]; then
      echo "[실패] 토큰 교환: $$(grep -oE '"error(_description)?" *: *"[^"]*"' /tmp/token.json | tr '\n' ' ')$$( [ -s /tmp/token.json ] || echo '응답 없음 (연결 실패)')"
      echo "       → unauthorized_client 면 위임 범위(DWD_SCOPE) 불일치"
      rm -f /tmp/token.json; exit 0
    fi
    rm -f /tmp/token.json
    echo "[OK] 위임 토큰 (값은 출력하지 않음)"
    curl -s -H "Authorization: Bearer $${DWD_ACCESS_TOKEN}" \
      "https://admin.googleapis.com/admin/directory/v1/groups?customer=my_customer&maxResults=5" > /tmp/groups.json
    if grep -q '"groups"' /tmp/groups.json; then
      echo "[OK] 그룹 조회: $$(grep -oE '"email" *: *"[^"]*"' /tmp/groups.json | sed 's/.*: *"//; s/"$$//' | tr '\n' ' ')"
    else
      echo "[실패] 그룹 조회: $$(grep -oE '"message" *: *"[^"]*"' /tmp/groups.json | head -1)$$( [ -s /tmp/groups.json ] || echo '응답 없음 (연결 실패)')"
    fi
    rm -f /tmp/groups.json
    unset DWD_ACCESS_TOKEN
options:
  logging: CLOUD_LOGGING_ONLY
EOF
gcloud builds submit --no-source --config="${DWD_WORK_DIR}/dwd-check.yaml" \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" --worker-pool="${WORKER_POOL}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" \
  --substitutions="_DWD_SA=${DWD_SERVICE_ACCOUNT},_DWD_SUBJECT=${DWD_SUBJECT},_DWD_SCOPE=${DWD_SCOPE}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
rm -rf "${DWD_WORK_DIR}"
```

빌드 로그 끝의 `[OK]` · `[실패]` 줄로 판정함. 빌드 자체가 시작되지 않으면 아래 표의 마지막 두 줄 확인

| 결과 | 뜻 · 조치 |
|---|---|
| `[OK]` 세 줄 | 위임 사용 준비 완료 |
| 서명 실패 `iam.serviceAccounts.signJwt` denied | 1-13-1 의 2번 권한 없음 · 반영 대기 (1 ~ 2분) |
| 토큰 교환 `unauthorized_client` | 위임 범위에 `DWD_SCOPE` 가 없음. 3번 확인 |
| 그룹 조회 `Not Authorized` | 관리자 사용자에게 그룹 조회 권한이 없거나 범위가 다름 |
| 그룹 조회 연결 실패 · 시간 초과 | Pool 송신 경로에서 `admin.googleapis.com` · `oauth2.googleapis.com` 이 막힘. 4-1-1 확인 · 방화벽 요청 |
| 제출 단계 `iam.serviceAccounts.actAs` · `getAccessToken` denied | 작업 그룹의 `sa-l2comn-terraform` 사용 권한 없음 (1-8) |
| 이미지 받기 실패 `google-cloud-cli:slim` | Pool 에서 `gcr.io` 접근 불가. 3-19 의 `sbxtest01-automation-runner:bootstrap` 이미지(edge AR)로 `name` 바꿔 재실행 |

#### 1-13-4. 플랫폼 반영 상태

| 항목 | 상태 |
|---|---|
| 위임 토큰으로 과제 그룹 · 과제 프로젝트 · 결제 처리 | 미구현 (가능). 배포 빌드에서 `05-group` · `10-project` 대신 위임 토큰을 쓰는 단계를 추가해야 함 |
| 위임 토큰으로 과제 그룹 프로젝트 권한 2개 (`30-project-iam` 대체) | 미구현 (가능) |
| 위임 토큰으로 Pod → 과제 Jupyter 서비스 계정 연결 (`50-workload` 의 `workloadIdentityUser`) | 미구현 (가능). **이관 과제도 필요.** Terraform 은 위임 토큰을 쓸 수 없어 배포 전 단계로 옮김 |
| 구현 전 운영 방법 | 이관 과제는 기존 프로젝트 · 그룹을 쓰므로 `project.create_project: false`, `identity.manage_group: false` 로 처리. 단 Pod 연결에는 권한이 필요하므로 구현 전에 배포하려면 폴더 `roles/iam.serviceAccountAdmin` 을 임시 요청 |


</details>


<a name="2-shared-vpc와-네트워크"></a>

<a name="-2-shared-vpc와-네트워크"></a>

## 2. Shared VPC와 네트워크

<details>
<summary>내용 펼치기 / 접기</summary>

2-2절은 요청할 권한의 기준입니다. 프로젝트 관리자는 2-4절의 첫 조회를 요청 전에, 사용 가능한 서브넷 조회를 운영팀 회신 후에 실행합니다.

```mermaid
sequenceDiagram
    participant S as Sandbox 프로젝트 관리자
    participant V as Shared VPC 운영팀
    participant T as sa-l2comn-terraform
    S->>S: 2-4절에서 프로젝트 번호와 연결 호스트 조회
    S->>V: 서브넷 요청 양식과 2-2절 IAM 목록 전달
    V->>V: 2-3절에서 서브넷·방화벽·IAM 확인 및 적용
    V-->>S: 실제 서브넷·CIDR과 적용 결과 회신
    S->>T: 2-4절에서 sa-l2comn-terraform로 가장
    T-->>S: 사용 가능한 서브넷과 Pod 보조 범위 확인
```

기존 `edp-hub-shared-prod-01`를 사용합니다. 호스트 `lguplus-edp-hub-prod-vpchost`는 Shared VPC로 활성화되어 있고, 서비스 프로젝트 `gcp-prod-dlk-l2comn`의 연결도 확인했습니다. Sandbox 프로젝트팀은 서비스 프로젝트에서 준비와 조회를 수행하고, 호스트 서브넷·방화벽·PSA·IAM 변경은 Shared VPC 운영팀에 요청합니다.

프로젝트팀은 [2-4절의 확인 명령](#2-4-sandbox-프로젝트-관리자-실행-명령)으로 서비스 프로젝트 번호와 현재 연결을 조회한 뒤 아래 요청 양식을 전달합니다.

<a name="2-1-vpc-담당-요청-양식"></a>

### 2-1. VPC 담당 요청 양식

**제목** · [GCP Sandbox] Shared VPC 서브넷 신규 및 사용 권한 요청 (`gcp-prod-dlk-l2comn` · 노트북 클러스터)

`gcp-prod-dlk-l2comn` 에 GKE Autopilot 클러스터 `gkea-prod-l2comn-notebook-1` 과 내부 ALB 를 구성함. 기존 배치 클러스터(`gkea-prod-l2comn-batch`)와 서브넷을 분리해 별도로 구성함.

| 요청 항목 | 요청 내용 |
|---|---|
| 대상 | 호스트 `lguplus-edp-hub-prod-vpchost` · VPC `edp-hub-shared-prod-01` · 리전 `asia-northeast3` |
| GKE 노드 서브넷 (신규) | `subnet-prod-l2comn-int-sbx-gke-1` · 10.133.119.0/24 · Private Google Access 켬 (확정) |
| Pod 보조 대역 (신규) | 위 서브넷의 보조 대역 `subnet-prod-l2comn-notebook-pod-1` · `100.64.160.0/19` |
| 엔드포인트 서브넷 (신규) | `subnet-prod-l2comn-int-sbx-gke-controlplane-1` · 10.133.141.0/28 (생성 완료 2026-12-10) · 기존 `subnet-prod-l2comn-gke-svc-1` 과 같은 방식 |
| ALB VIP (재사용) | `subnet-prod-hub-int-lake` 에서 내부 주소 1개 · 사용할 주소 지정 요청 |
| 프록시 전용 서브넷 (재사용) | `subnet-prod-hub-int-http-proxy` · `10.131.9.0/24` · 요청 없음 |
| Cloud Build Pool (재사용) | `pool-prod-dlk-l2comn-2` · `10.133.117.0/24` · 요청 없음 |
| Cloud Run 커넥터 (재사용) | `vpccon-prod-hub-cf-edge-2` · 요청 없음 |
| 방화벽 | 2-3-2 표. 클러스터 생성 후 노드 태그와 함께 요청 |
| IAM | 2-2 절 표 |

완료 회신에 실제 서브넷 이름과 대역, Pod 보조 대역 이름, VIP 주소, 권한 적용 결과를 포함해 달라고 요청함. 회신값이 이 문서의 제안 이름과 다르면 3-18 · 3-27 의 변수 값을 바꿈.

<a name="2-1-서브넷별-iam"></a>

<a name="2-2-서브넷별-iam"></a>

### 2-2. 서브넷별 IAM

| 권한 적용 위치 | 주 구성원 | 역할 | 비고 |
|---|---|---|---|
| 노드 서브넷 `subnet-prod-l2comn-int-sbx-gke-1` | `service-625002041939@container-engine-robot.iam.gserviceaccount.com` | `roles/compute.networkUser` | 기존 계정. 별도 서브넷이라 다시 등록 |
| 노드 서브넷 `subnet-prod-l2comn-int-sbx-gke-1` | `625002041939@cloudservices.gserviceaccount.com` | `roles/compute.networkUser` | 기존 계정. 다시 등록 |
| 노드 서브넷 `subnet-prod-l2comn-int-sbx-gke-1` | `sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` | `roles/compute.networkUser` | 신규 계정 |
| 엔드포인트 서브넷 `subnet-prod-l2comn-int-sbx-gke-controlplane-1` | 위 세 계정 | `roles/compute.networkUser` | |
| VIP 서브넷 `subnet-prod-hub-int-lake` | `sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` | `roles/compute.networkUser` | 신규 계정 |
| 호스트 프로젝트 | `service-625002041939@container-engine-robot.iam.gserviceaccount.com` | `roles/container.hostServiceAgentUser` | 배치 클러스터 구성 때 이미 받음. 추가 없음 |
| 호스트 프로젝트 | `sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` | `roles/compute.networkViewer`, `roles/serviceusage.serviceUsageConsumer` | 신규 계정 |

Pod 보조 대역은 노드 서브넷의 권한을 따름. 프록시 전용 서브넷에는 사용 권한 등록이 필요 없음. `sa-l2comn-terraform` 는 1-3 에서 먼저 만든 뒤 요청함.


<a name="2-3-shared-vpc-운영팀-실행-명령"></a>

### 2-3. VPC 담당 작업 (운영에서는 직접 실행하지 않음)

운영의 호스트 프로젝트 `lguplus-edp-hub-prod-vpchost` 는 VPC 담당이 관리함. 작업 그룹에는 호스트 프로젝트 권한이 없으므로, 시험 환경 가이드의 2-3절 명령(서브넷 · 방화벽 · 서브넷 IAM · PSA · Private Google Access 생성)은 실행하지 않고 아래 목록으로 요청함. VPC 와 서브넷은 Terraform 대상이 아님.

#### 2-3-1. 서브넷 · 주소

| 번호 | 용도 | 이름 (제안) | 대역 | 구분 | 상태 |
|---|---|---|---|---|---|
| 1 | GKE 노드 | `subnet-prod-l2comn-int-sbx-gke-1` | 10.133.119.0/24 | 신규 | 확정 |
| 2 | GKE Pod (1번의 보조 대역) | `subnet-prod-l2comn-notebook-pod-1` | 100.64.160.0/19 | 신규 | 추가 완료 · UNUSED 확인 (2026-12-10) |
| 3 | 컨트롤 플레인 엔드포인트 | `subnet-prod-l2comn-int-sbx-gke-controlplane-1` | 10.133.141.0/28 | 신규 | 생성 완료 (2026-12-10) |
| 4 | GKE 서비스 대역 | Google 관리 대역 | 34.118.224.0/20 | 자동 | 요청 불필요 |
| 5 | ALB 프록시 전용 | `subnet-prod-hub-int-http-proxy` | 10.131.9.0/24 | 재사용 | 확정 |
| 6 | ALB VIP | `subnet-prod-hub-int-lake` | 주소 1개 | 재사용 | 주소 지정 · 여유 확인 |
| 7 | Cloud Build Pool | `pool-prod-dlk-l2comn-2` 의 대역 | 10.133.117.0/24 | 재사용 | 확정 |
| 8 | Cloud Run → VPC | 커넥터 `vpccon-prod-hub-cf-edge-2` | 기존 커넥터 대역 | 재사용 | 확정 |

- 1 · 3번은 Private Google Access 를 켬. 기존 `subnet-prod-l2comn-gke` · `subnet-prod-l2comn-gke-svc-1` 과 같은 설정
- 2번은 별도 서브넷이 아니라 1번의 보조 대역
- 5번은 신규로 만들 수 없음. 활성 프록시 전용 서브넷은 한 VPC · 한 리전에 1개
- 노드 /24 는 노드 최대 252대, Pod /19 는 전체 Pod 276개와 노드별 예약분 기준
- 3번은 처음 요청한 10.133.140.192/28 이 기존 `subnet-prod-l2comn-gke` (10.133.140.128/25) 와 겹쳐, VPC 담당이 10.133.141.0/28 · 이름 `subnet-prod-l2comn-int-sbx-gke-controlplane-1` 로 생성함 (2026-12-10)

#### 2-3-2. 방화벽

이 VPC 는 나가는 통신도 규칙이 있어야 열리는 것으로 보임 (근거: `gke-prod-edge-cluster-3-egress-master`, `fw-prod-egress-dns-forwarder`). 대상은 Pod 대역이 아니라 **노드 태그**로 지정함. 노드 태그(`gke-gkea-prod-l2comn-notebook-1-<난수>-node`)는 3-18 에서 클러스터를 만든 뒤 정해지므로, 방화벽 요청은 클러스터 생성 직후에 함.

| 번호 | 방향 | 대상 | 출발지 · 목적지 | 포트 | 본보기가 되는 기존 규칙 |
|---|---|---|---|---|---|
| 1 | 들어옴 | 새 클러스터 노드 태그 | 10.131.9.0/24 (ALB 프록시) | tcp:8080-8089 | `fw-prod-edge-allow-gke-batch-grafana-from-client` |
| 2 | 들어옴 | 새 클러스터 노드 태그 | 35.191.0.0/16, 130.211.0.0/22 (헬스체크) | tcp:8080-8089 | 같음 |
| 3 | 나감 | 새 클러스터 노드 태그 | 엔드포인트 서브넷, 새 노드 · Pod 대역 | tcp:443, 8132 등 | `gke-prod-edge-cluster-3-egress-master` |
| 4 | 나감 | 새 클러스터 노드 태그 | 199.36.153.8/30, 199.36.153.4/30 (Google API 사설 주소) | tcp:443 | `fw-prod-portal-worksatation-allow-https` |
| 5 | 나감 | 커넥터 태그 `vpc-connector-asia-northeast3-vpccon-prod-hub-cf-edge-2` | 엔드포인트 서브넷 | tcp:443 | `fw-prod-edp-dmp-cf-allow-lgu-webmail` |
| 6 | 나감 | 새 클러스터 노드 태그 | Okta 주소 | tcp:443 | `fw-prod-ing-vbs-temp-allow-to-okta` |
| 7 | 나감 | 새 클러스터 노드 태그 | 과제가 쓰는 DB · 시스템 | 목적지별 | 기존 Sandbox VM 규칙 (`fw-prod-sbx-*`, `fw-sbx-*`) |

- 5번은 Provisioner 가 사설 IP 로 컨트롤 플레인에 접속할 때만 필요. DNS 엔드포인트 방식이면 생략
- 기존 배치 클러스터(`gkea-prod-l2comn-batch`)에 걸린 나가는 규칙 묶음을 새 클러스터에 복제하는 방식이 가장 간단함
- 사용자 PC → VIP 구간은 GCP 방화벽 대상이 아님. 사내(레거시) 방화벽은 2-3-4 참고

#### 2-3-3. 서브넷 · 호스트 IAM

2-2절 표를 그대로 요청함. `sa-l2comn-terraform` 는 1-3 에서 먼저 만든 뒤 요청해야 주소가 있음.

#### 2-3-4. VPC 밖 요청

| 담당 | 요청 | 시점 |
|---|---|---|
| 보안 (사내 방화벽) | 사용자 대역 → Sandbox VIP, tcp:443 | VIP 예약(3-27) 후. 서브넷 단위로 이미 열려 있으면 생략 |
| DNS | 접속 이름 → VIP (A 레코드), 인증서 확인용 CNAME | 3-32 |
| edge | 저장소 `ar-dlk-sbx-images` 생성과 권한 | 3-10 ~ 3-12 |
| 폴더 관리자 | **(삭제)** 위임으로 대체 | 1-9 |
| portal 담당 | `sa-l2comn-terraform` 에 `sa-prod-portal-user` 의 `roles/iam.serviceAccountTokenCreator` | 1-13 |
| Workspace 관리자 | `sa-prod-portal-user` 위임 범위 확인 (그룹 관리 · cloud-platform) | 1-13 |
| 보안 | 위임(DWD) 사용 계정 추가 승인 | 1-13 |

사용자 대역은 `172.28.107.0/24`, `172.28.108.0/22`, `172.28.112.0/20`, `172.28.160.0/20`, `172.28.176.0/22`, `172.28.180.0/23`, `172.28.184.0/22`, `172.28.188.0/24` (기존 방화벽 규칙의 출발지 기준).

#### 2-3-5. 등록하지 않아도 되는 것

| 항목 | 이유 |
|---|---|
| 컨트롤 플레인 허용 대역 | 기존 클러스터와 같이 사설 엔드포인트에는 허용 대역 검사를 적용하지 않음 (`privateEndpointEnforcementEnabled: false`). Pool · QueryPie · 커넥터 대역 등록 불필요 |
| 프록시 전용 서브넷 권한 | 프록시 전용 서브넷은 사용 권한 등록이 필요 없음 |
| VPC 피어링 | 새 클러스터는 엔드포인트가 서브넷 안에 생기는 방식이라 피어링을 늘리지 않음 |


<a name="2-3-sandbox-프로젝트-관리자-실행-명령"></a>

<a name="2-4-sandbox-프로젝트-관리자-실행-명령"></a>

### 2-4. Sandbox 프로젝트 관리자 실행 명령

앞부분에서 운영팀에 전달할 서비스 프로젝트 정보를 수집합니다. 뒷부분에서는 실제 배포 계정인 `sa-l2comn-terraform`로 조회해 운영팀의 회신과 대조합니다.

```mermaid
flowchart TD
    A["프로젝트 번호·호스트·sa-l2comn-terraform 조회"] --> B["운영팀에 요청 전달"]
    B --> C["공유 결과 회신 받기"]
    C --> D["sa-l2comn-terraform로 사용 가능한 서브넷 조회"]
    D --> E{"GKE·ALB 서브넷과 Pod 보조 범위가 일치하는가?"}
    E -->|일치| F["3절 공통 기반 구축"]
    E -->|불일치| B
```

`gcp-prod-dlk-l2comn` 관리자는 1절의 프로젝트 API 활성화와 서비스 에이전트 준비를 수행합니다. 운영팀에 요청하기 전에 아래 명령으로 서비스 프로젝트 번호와 연결된 호스트를 확인합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"

gcloud projects describe "$SBX_GKE_PROJECT" \
  --account="$ADMIN_ACCOUNT" --format='value(projectNumber)'

gcloud compute shared-vpc get-host-project "$SBX_GKE_PROJECT" \
  --account="$ADMIN_ACCOUNT" --format='value(name)'

gcloud iam service-accounts describe "$TF_MANAGER" \
  --project="$SBX_GKE_PROJECT" --account="$ADMIN_ACCOUNT" --format='yaml(email,uniqueId)'
```

운영팀 회신 후 아래 명령을 배포 주체인 `sa-l2comn-terraform`로 실행해 서비스 프로젝트에 사용 가능한 서브넷을 확인합니다. 호스트 프로젝트가 아니라 `gcp-prod-dlk-l2comn` 의 GKE API 로 조회하므로 VM 에서 실행함. 실행 계정에는 1절에 따라 `sa-l2comn-terraform` 가장 권한이 필요합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn (GKE 가 쓸 수 있는 서브넷 조회만) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
# 호스트 프로젝트를 직접 부르지 않음. l2comn 의 GKE API 에 "이 계정이 쓸 수 있는 서브넷" 을 물음
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud container subnets list-usable --project="$SBX_GKE_PROJECT" --network-project="$VPC_HOST_PROJECT" \
  --account="$ADMIN_ACCOUNT" --impersonate-service-account="$TF_MANAGER" \
  --format="value(subnetwork.basename(),ipCidrRange,secondaryIpRanges[].rangeName.list(),secondaryIpRanges[].ipCidrRange.list(),secondaryIpRanges[].status.list())" \
  | grep -E "subnet-prod-l2comn-int-sbx-gke-1|subnet-prod-l2comn-int-sbx-gke-controlplane-1|subnet-prod-hub-int-lake" \
  || echo "대상 서브넷 없음 (VPC 담당 작업 · 권한 반영 전)"
# --filter 는 쓰지 않음: list-usable 은 서버 필터로 networkProjectId 만 받아 400 invalid_argument 가 남
```

응답에서 운영팀이 회신한 GKE·ALB VIP 서브넷과 GKE Pod 보조 범위를 확인합니다. 서브넷 사용 목록과 운영팀 IAM 적용 결과가 확인되면 3절의 서비스 프로젝트 구축 명령을 실행합니다.

<a name="2-4-1-list-usable-오류"></a>

#### 2-4-1. `list-usable` 이 실패할 때

| 결과 | 원인 | 조치 |
|---|---|---|
| `PERMISSION_DENIED` · `does not have permission` | Shared VPC 연결 전, 또는 `sa-l2comn-terraform` 의 서브넷 사용 권한 없음 | VPC 담당에게 2-2 · [2-3-0](#2-3-shared-vpc-운영팀-실행-명령) 적용 확인 요청 |
| 빈 목록 · 일부 서브넷만 나옴 | 연결은 됐지만 그 서브넷의 IAM 이 없거나 반영 전 | 2-2 의 권한을 VPC 담당이 적용한 뒤 1 ~ 2분 뒤 재조회 |
| `getAccessToken denied` | 작업자 의 `sa-l2comn-terraform` 가장 권한 없음 | 1-8 |

Pod 보조 대역은 `secondaryIpRanges` 의 `rangeName` · `status` 로 확인함 (`UNUSED` 면 사용 가능). 호스트 프로젝트에 직접 조회가 필요하면 VPC 담당에게 요청함 (VM 에서 실행하지 않음)

</details>

<a name="3-공통-기반"></a>

<a name="-3-공통-기반"></a>

## 3. 공통 기반

<details>
<summary>내용 펼치기 / 접기</summary>

GCS와 AR을 준비한 뒤 GKE와 배포 이미지를 구성합니다. 과제 요청을 받는 Cloud Run(Provisioner)을 배포하고, 접속용 내부 ALB와 TLS도 준비합니다.

```mermaid
flowchart TD
    A["Shared VPC·서브넷 IAM 확인"] --> B["3-1~3-16 · GCS·AR·Secret 준비"]
    B --> C{"Cloud Build Private Pool을 사용하는가?"}
    C -->|사용| D["3-17절 · Pool과 GKE 접속 경로 확인"]
    C -->|보류| E["3-18절 · GKE Autopilot 확인"]
    D --> E
    E --> F["3-19절 · Bootstrap 이미지 준비"]
    F --> G["3-20~3-26 · 요청 접수 Cloud Run (Provisioner)"]
    F --> H["3-27~3-34 · 내부 ALB·TLS 구성"]
    H --> J["4절 · JupyterHub 기동 및 접속 확인"]
```

**3-1~3-9절 · Cloud Storage 버킷 구성**

세 버킷은 `gcp-prod-dlk-l2comn`의 `asia-northeast3`에 생성합니다. 도식의 이름은 공통 접두사 `gcp-prod-dlk-l2comn-sbxtest01-` 뒤에 붙습니다. 생성 시 균일한 버킷 수준 액세스와 공개 액세스 방지를 설정하고, 후속 명령에서 객체 버전 관리를 활성화합니다.

```mermaid
flowchart TD
    P["포털 또는 운영자"] -->|승인된 request.json 또는 group.json 저장| R["requests · 3-1~3-2"]
    R -->|승인 요청 읽기| W["Cloud Run Provisioner"]
    S["플랫폼 릴리스 Cloud Build"] -->|release.json과 소스 ZIP 게시| B["bundles · 3-3~3-4"]
    V["Provisioner"] -->|요청별 배포 번들 저장| B
    B -->|Terraform ZIP 읽기| I["Infrastructure Manager"]
    M["관리 VM의 gcloud builds submit"] -->|빌드 소스 업로드| U["build-source · 3-5~3-6"]
    U -->|빌드 소스 읽기| C["Cloud Build"]
```

3-7~3-8절은 `sa-l2comn-notebook-node`에 두 버킷(`requests`, `bundles`)의 객체 관리 권한을 부여합니다. 3-9절은 Infrastructure Manager 서비스 에이전트에 `bundles`의 객체 읽기 권한을 부여합니다.

필요한 변수 선언을 아래 코드 블록 맨 앞에 포함했습니다. 별도 문서에서 변수를 설정할 필요 없이, 이 문서의 선언부터 같은 터미널에서 실행합니다. `# 주석`을 보며 순서대로 실행하고, **기존 자원이 있으면 해당 생성 명령을 건너뜁니다.** 403·인증·연결 오류면 중단합니다. 선택 작업은 주석을 해제한 경우에만 실행합니다.

```bash
# ── 이 문서에서 사용하는 변수 선언 ──
# 아래 값을 확인하고 이 블록부터 같은 터미널에서 실행합니다.
unset CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export OPERATOR_MEMBER=group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export REGION=asia-northeast3
export NETWORK=edp-hub-shared-prod-01
export ILB_VIP_SUBNET=subnet-prod-hub-int-lake
export ILB_PROXY_SUBNET=subnet-prod-hub-int-http-proxy
export ILB_PROXY_CIDR=10.131.9.0/24
export MAIN_CLUSTER=gkea-prod-l2comn-notebook-1
export MAIN_SUBNET=subnet-prod-l2comn-int-sbx-gke-1
export MAIN_POD_RANGE=subnet-prod-l2comn-notebook-pod-1
export ENDPOINT_SUBNET=subnet-prod-l2comn-int-sbx-gke-controlplane-1
export TF_MANAGER="sa-l2comn-terraform@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT_NUMBER="625002041939"   # gcp-prod-dlk-l2comn 프로젝트 번호 (바뀌지 않음. 확인: gcloud projects describe gcp-prod-dlk-l2comn --format='value(projectNumber)')
# 프로젝트 번호는 자동 조회합니다. 조회 실패 또는 숫자가 아닌 결과이면 이후 명령을 중단합니다.

# 2절의 네트워크·서브넷 IAM 확인 후 저장소 루트에서 실행합니다.
# 기존 GKE는 Autopilot · Private Nodes/Endpoint · Subnet · Pod Range를 확인합니다.
# Private Pool이 필요해지면 GKE 사설 접속 경로를 별도로 검토합니다.

```

<a name="-1-storage-buckets-create-gsgcp-prod-dlk-l2comn-sbxtest01-requests"></a>

<a name="1-storage-buckets-create-gsgcp-prod-dlk-l2comn-sbxtest01-requests"></a>

### 3-1. storage buckets create gs://gcp-prod-dlk-l2comn-sbxtest01-requests

```bash
# 기존 자원 확인
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets describe "gs://${SBX_GKE_PROJECT}-sbxtest01-requests" --format=json \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
# 조회 결과가 명시적 Not Found일 때만 아래 생성 명령을 실행합니다.
gcloud storage buckets create "gs://${SBX_GKE_PROJECT}-sbxtest01-requests" \
  --project="${SBX_GKE_PROJECT}" --location="${REGION}" --uniform-bucket-level-access \
  --public-access-prevention --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-2-storage-buckets-update-gsgcp-prod-dlk-l2comn-sbxtest01-requests"></a>

<a name="2-storage-buckets-update-gsgcp-prod-dlk-l2comn-sbxtest01-requests"></a>

### 3-2. storage buckets update gs://gcp-prod-dlk-l2comn-sbxtest01-requests

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets update "gs://${SBX_GKE_PROJECT}-sbxtest01-requests" --versioning \
  --public-access-prevention --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-3-storage-buckets-create-gsgcp-prod-dlk-l2comn-sbxtest01-bundles"></a>

<a name="3-storage-buckets-create-gsgcp-prod-dlk-l2comn-sbxtest01-bundles"></a>

### 3-3. storage buckets create gs://gcp-prod-dlk-l2comn-sbxtest01-bundles

```bash
# 기존 자원 확인
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets describe "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" --format=json \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
# 조회 결과가 명시적 Not Found일 때만 아래 생성 명령을 실행합니다.
gcloud storage buckets create "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" \
  --project="${SBX_GKE_PROJECT}" --location="${REGION}" --uniform-bucket-level-access \
  --public-access-prevention --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-4-storage-buckets-update-gsgcp-prod-dlk-l2comn-sbxtest01-bundles"></a>

<a name="4-storage-buckets-update-gsgcp-prod-dlk-l2comn-sbxtest01-bundles"></a>

### 3-4. storage buckets update gs://gcp-prod-dlk-l2comn-sbxtest01-bundles

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets update "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" --versioning \
  --public-access-prevention --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-5-storage-buckets-create-gsgcp-prod-dlk-l2comn-sbxtest01-build-source"></a>

<a name="5-storage-buckets-create-gsgcp-prod-dlk-l2comn-sbxtest01-build-source"></a>

### 3-5. storage buckets create gs://gcp-prod-dlk-l2comn-sbxtest01-build-source

```bash
# 기존 자원 확인
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets describe "gs://${SBX_GKE_PROJECT}-sbxtest01-build-source" --format=json \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
# 조회 결과가 명시적 Not Found일 때만 아래 생성 명령을 실행합니다.
gcloud storage buckets create "gs://${SBX_GKE_PROJECT}-sbxtest01-build-source" \
  --project="${SBX_GKE_PROJECT}" --location="${REGION}" --uniform-bucket-level-access \
  --public-access-prevention --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-6-storage-buckets-update-gsgcp-prod-dlk-l2comn-sbxtest01-build-source"></a>

<a name="6-storage-buckets-update-gsgcp-prod-dlk-l2comn-sbxtest01-build-source"></a>

### 3-6. storage buckets update gs://gcp-prod-dlk-l2comn-sbxtest01-build-source

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets update "gs://${SBX_GKE_PROJECT}-sbxtest01-build-source" --versioning \
  --public-access-prevention --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-7-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-requests--rolesstorageobjectadmin"></a>

<a name="7-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-requests--rolesstorageobjectadmin"></a>

### 3-7. storage buckets add-iam-policy-binding gs://gcp-prod-dlk-l2comn-sbxtest01-requests · roles/storage.objectAdmin

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-requests" \
  --member="serviceAccount:${SBX_MANAGER}" --role=roles/storage.objectAdmin \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-8-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-bundles--rolesstorageobjectadmin"></a>

<a name="8-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-bundles--rolesstorageobjectadmin"></a>

### 3-8. storage buckets add-iam-policy-binding gs://gcp-prod-dlk-l2comn-sbxtest01-bundles · roles/storage.objectAdmin

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" \
  --member="serviceAccount:${SBX_MANAGER}" --role=roles/storage.objectAdmin \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-9-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-bundles--rolesstorageobjectviewer"></a>

<a name="9-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-bundles--rolesstorageobjectviewer"></a>

### 3-9. storage buckets add-iam-policy-binding gs://gcp-prod-dlk-l2comn-sbxtest01-bundles · roles/storage.objectViewer

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_GKE_PROJECT_NUMBER="625002041939"   # gcp-prod-dlk-l2comn 프로젝트 번호 (바뀌지 않음. 확인: gcloud projects describe gcp-prod-dlk-l2comn --format='value(projectNumber)')
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" \
  --member="serviceAccount:service-${SBX_GKE_PROJECT_NUMBER}@gcp-sa-config.iam.gserviceaccount.com" \
  --role=roles/storage.objectViewer --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-10-artifacts-repositories-create-ar-dlk-sbx-images"></a>

<a name="10-artifacts-repositories-create-ar-dlk-sbx-images"></a>

### 3-10. Artifact Registry — edge 프로젝트의 기존 저장소 사용

이미지는 `gcp-prod-dlk-l2comn` 에 저장소를 만들지 않고 **`gcp-prod-edp-edge` 의 Artifact Registry** 를 씁니다. Runner · Provisioner 이미지와 과제 Jupyter 이미지가 모두 여기에 있습니다. 저장소가 다른 프로젝트에 있으므로 **3-11 · 3-12 의 권한은 edge 프로젝트 관리자가 부여**합니다.

edge 는 운영 프로젝트이므로 Sandbox 작업 계정(작업자 계정)이 아닌 edge 관리자 계정으로 실행합니다. 변수도 `ADMIN_ACCOUNT` 와 분리해 앞 절의 export 가 남아 있어도 섞이지 않도록 합니다.

| 작업 | 필요 역할 |
|---|---|
| 저장소 조회 (3-10) | `roles/artifactregistry.reader` 이상 |
| 권한 부여 (3-11 · 3-12) | `roles/artifactregistry.admin` 또는 `roles/resourcemanager.projectIamAdmin` |

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export REGION="asia-northeast3"
export AR_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"   # 실제 사용할 저장소 이름으로 바꿉니다
gcloud artifacts repositories list --project="${AR_PROJECT}" --location="${REGION}" \
  --format='table(name.basename(),format,createTime)' --account="${AR_ADMIN_ACCOUNT}"
gcloud artifacts repositories describe "${AR_REPOSITORY}" --project="${AR_PROJECT}" \
  --location="${REGION}" --account="${AR_ADMIN_ACCOUNT}"
```

실행 전 해당 계정이 필요한 권한을 보유하고 있는지 확인합니다. `gcloud` 에는 권한 시험 명령이 없어 Resource Manager API 를 직접 호출합니다.

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge (조회) | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export AR_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export AR_PROJECT="gcp-prod-edp-edge"
curl -sS -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token --account="${AR_ADMIN_ACCOUNT}")" \
  -H "Content-Type: application/json" \
  -d '{"permissions":["artifactregistry.repositories.get","artifactregistry.repositories.create","artifactregistry.repositories.setIamPolicy"]}' \
  "https://cloudresourcemanager.googleapis.com/v1/projects/${AR_PROJECT}:testIamPermissions"
```

응답의 `permissions` 에 있는 것이 이 계정이 **가진** 권한입니다.

| 응답에 있는 권한 | 할 수 있는 절 |
|---|---|
| `artifactregistry.repositories.get` | 3-10 조회 |
| `artifactregistry.repositories.create` | 3-10 저장소 생성 |
| `artifactregistry.repositories.setIamPolicy` | 3-11 · 3-12 권한 부여 |

`setIamPolicy` 가 없으면 3-11 · 3-12 를 수행할 수 없으므로 edge 프로젝트 관리자에게 해당 작업을 요청합니다. 응답이 `{}` 이면 세 가지 모두 없는 것입니다.

**`describe` 가 `NOT_FOUND` 이면** 그 이름의 저장소가 edge 프로젝트에 없는 것입니다. 둘 중 하나로 진행합니다.

| 경우 | 조치 |
|---|---|
| 위 `list` 결과에 쓸 저장소가 있음 | 그 이름을 알려 주면 저장소 전체의 `ar-dlk-sbx-images` 을 그 이름으로 바꿉니다 (3-11 · 3-12 · 3-19 · `provisioner-env.yaml` · 요청 예시 모두) |
| 쓸 저장소가 없음 | 아래 명령으로 만듭니다 |

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export REGION="asia-northeast3"
export AR_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"
gcloud artifacts repositories create "${AR_REPOSITORY}" --project="${AR_PROJECT}" \
  --location="${REGION}" --repository-format=docker \
  --description="Sandbox GKE runner, provisioner and task Jupyter images" \
  --account="${AR_ADMIN_ACCOUNT}"
gcloud artifacts repositories describe "${AR_REPOSITORY}" --project="${AR_PROJECT}" \
  --location="${REGION}" --account="${AR_ADMIN_ACCOUNT}" --format='value(name,format)'
```

`PERMISSION_DENIED` 면 담당 관리자 계정 에 edge 프로젝트의 `roles/artifactregistry.admin` 이 없는 것이므로 edge 프로젝트 관리자에게 생성을 요청합니다.

### 3-11. 이미지 올리기 권한 — sa-l2comn-terraform

Cloud Build(`sa-l2comn-terraform` 로 실행)가 Runner · Provisioner 이미지를 올립니다.

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export REGION="asia-northeast3"
export AR_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"
gcloud artifacts repositories add-iam-policy-binding "${AR_REPOSITORY}" \
  --project="${AR_PROJECT}" --location="${REGION}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/artifactregistry.writer \
  --account="${AR_ADMIN_ACCOUNT}"
```

### 3-12. 이미지 받기 권한 — GKE 노드 · Cloud Run · Cloud Build

다른 프로젝트의 이미지를 받으려면 받는 쪽 계정마다 읽기 권한이 필요합니다.

| 받는 계정 | 받는 이미지 |
|---|---|
| GKE 노드 계정 `sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` | 과제 Jupyter 이미지 |
| Cloud Run 서비스 에이전트 `service-${SBX_GKE_PROJECT_NUMBER}@serverless-robot-prod.iam.gserviceaccount.com` | Provisioner 이미지 |
| `sa-l2comn-terraform` (Cloud Build 실행 계정) | Runner 이미지 (3-11 writer 에 포함) |

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export REGION="asia-northeast3"
export AR_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"
export SBX_GKE_PROJECT_NUMBER="625002041939"   # gcp-prod-dlk-l2comn 프로젝트 번호 (바뀌지 않음. 확인: gcloud projects describe gcp-prod-dlk-l2comn --format='value(projectNumber)')
echo "SBX_GKE_PROJECT_NUMBER=${SBX_GKE_PROJECT_NUMBER}"   # 625002041939
if [[ "${SBX_GKE_PROJECT_NUMBER}" =~ ^[0-9]+$ ]]; then
  for member in \
    "serviceAccount:sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com" \
    "serviceAccount:service-${SBX_GKE_PROJECT_NUMBER}@serverless-robot-prod.iam.gserviceaccount.com"; do
    gcloud artifacts repositories add-iam-policy-binding "${AR_REPOSITORY}" \
      --project="${AR_PROJECT}" --location="${REGION}" \
      --member="${member}" --role=roles/artifactregistry.reader \
      --account="${AR_ADMIN_ACCOUNT}" --format=none && echo "[OK] reader: ${member}"
  done
else
  echo "프로젝트 번호 조회 실패. 위 오류를 확인하세요. 권한은 부여하지 않았습니다."
fi
```

VPC Service Controls 경계가 있으면 두 프로젝트가 같은 경계 안에 있거나 경계 규칙이 허용해야 받을 수 있습니다.

<a name="-13-secrets-create-jupyter-oauth-client-id"></a>

<a name="13-secrets-create-jupyter-oauth-client-id"></a>

### 3-13. secrets create jupyter-oauth-client-id

> **운영에서는 3-13 ~ 3-16 을 실행함.** 운영은 Okta 로그인(`HUB_AUTH_MODE: oauth`)을 쓰므로 이 Secret 이 필요함. 값은 Okta 담당이 콘솔(Secret Manager → 해당 Secret → 새 버전)에서 직접 넣고, 명령 · 파일 · 문서에는 적지 않음.

```bash
# 기존 자원 확인
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud secrets describe jupyter-oauth-client-id --project="${SBX_GKE_PROJECT}" --format=json \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
# 조회 결과가 명시적 Not Found일 때만 아래 생성 명령을 실행합니다.
gcloud secrets create jupyter-oauth-client-id --project="${SBX_GKE_PROJECT}" \
  --replication-policy=user-managed --locations="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-14-secrets-add-iam-policy-binding-jupyter-oauth-client-id--rolessecretmanagersecretaccessor"></a>

<a name="14-secrets-add-iam-policy-binding-jupyter-oauth-client-id--rolessecretmanagersecretaccessor"></a>

### 3-14. secrets add-iam-policy-binding jupyter-oauth-client-id · roles/secretmanager.secretAccessor

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud secrets add-iam-policy-binding jupyter-oauth-client-id --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/secretmanager.secretAccessor \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-15-secrets-create-jupyter-oauth-client-secret"></a>

<a name="15-secrets-create-jupyter-oauth-client-secret"></a>

### 3-15. secrets create jupyter-oauth-client-secret

```bash
# 기존 자원 확인
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud secrets describe jupyter-oauth-client-secret --project="${SBX_GKE_PROJECT}" --format=json \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
# 조회 결과가 명시적 Not Found일 때만 아래 생성 명령을 실행합니다.
gcloud secrets create jupyter-oauth-client-secret --project="${SBX_GKE_PROJECT}" \
  --replication-policy=user-managed --locations="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-16-secrets-add-iam-policy-binding-jupyter-oauth-client-secret--rolessecretmanagersecretaccessor"></a>

<a name="16-secrets-add-iam-policy-binding-jupyter-oauth-client-secret--rolessecretmanagersecretaccessor"></a>

### 3-16. secrets add-iam-policy-binding jupyter-oauth-client-secret · roles/secretmanager.secretAccessor

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud secrets add-iam-policy-binding jupyter-oauth-client-secret --project="${SBX_GKE_PROJECT}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/secretmanager.secretAccessor \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-17-shared-vpc-운영팀-작업--private-pool-초기-구성"></a>

<a name="17-shared-vpc-운영팀-작업--private-pool-초기-구성"></a>

### 3-17. Shared VPC 운영팀 작업 · Private Pool 초기 구성

과제 자동화(Infrastructure Manager 와 ALB 단계)는 기존 Pool `pool-prod-dlk-l2comn-2` 를 씀. 새로 만들지 않고 상태만 확인함.

<a name="17-1-기존-pool-조회"></a>

#### 3-17-1. 기존 Pool 조회

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn · Pool pool-prod-dlk-l2comn-2 (조회만) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
gcloud builds worker-pools describe pool-prod-dlk-l2comn-2 \
  --project=gcp-prod-dlk-l2comn --region=asia-northeast3 \
  --account="$(gcloud config get-value account 2>/dev/null)" --format='value(state)'
```

`RUNNING` 이면 정상임. 그 밖의 상태면 Pool 을 만들거나 고치지 말고 L2 담당과 협의함.

#### 3-17-2. Private Pool 생성

운영에서는 실행하지 않음. 기존 Pool `pool-prod-dlk-l2comn-2` (RUNNING · e2-medium · 디스크 100GB · 대역 10.133.117.0/24) 를 그대로 씀. L2 빌드와 같이 쓰므로 동시 실행 수는 5-10 에서 맞춤.


<a name="17-3-상태-및-gke-접속-확인"></a>

#### 3-17-3. 상태 및 GKE 접속 확인

**3-18 클러스터 생성 후에 함** (접속할 클러스터가 있어야 함). 3-17-1을 다시 실행해 `RUNNING`을 확인합니다. 이어서 `vm-dev-dlk-bizmodel-1`에서 [Private Pool의 GKE 접속 점검](reference/cloudbuild-private-gke-vpn-design.md)을 수행합니다. 점검 빌드가 성공하면 [2차 Sandbox의 Workflow 실행 전 확인](../03.sandbox_deploy/README.md#5-배포-전-확인)으로 진행합니다.

### 3-18. container clusters create-auto gkea-prod-l2comn-notebook-1

기존 배치 클러스터와 같은 기준으로 만듦: 사설 노드, 사설 엔드포인트만 사용, 엔드포인트는 전용 서브넷, 허용 대역 기능은 켜되 대역은 등록하지 않음(사설 엔드포인트에는 검사를 적용하지 않는 기본 동작). 노드는 전용 계정 `sa-l2comn-notebook-node` 로 실행함.

| 옵션 | 시험 명령서 | 운영 |
|---|---|---|
| 컨트롤 플레인 | `--master-ipv4-cidr` | `--private-endpoint-subnetwork` (엔드포인트 서브넷) |
| 허용 대역 | `--master-authorized-networks=<관리 VM 대역>` | 등록 없음 |
| 노드 계정 | 프로젝트 기본 계정 | `--service-account=sa-l2comn-notebook-node` |
| DNS 엔드포인트 | `--enable-dns-access` | 넣지 않음. 보안 승인 후 4-1-4 에서 켬 |

서브넷이 아직 없거나 클러스터가 이미 있으면 만들지 않고 멈춤.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 다른 프로젝트 자원: 호스트 서브넷 2개 사용 (선행: 2-2 · VPC 담당이 sa-l2comn-terraform · GKE 자동 계정에 compute.networkUser 부여)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export NETWORK="edp-hub-shared-prod-01"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export NODE_SERVICE_ACCOUNT="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export MAIN_CLUSTER="gkea-prod-l2comn-notebook-1"
export MAIN_SUBNET="subnet-prod-l2comn-int-sbx-gke-1"
export MAIN_POD_RANGE="subnet-prod-l2comn-notebook-pod-1"
export ENDPOINT_SUBNET="subnet-prod-l2comn-int-sbx-gke-controlplane-1"
# 사전 확인은 호스트 프로젝트를 직접 부르지 않고 l2comn 의 GKE API 로 함 (2-4 와 같은 방식)
if ! gcloud container subnets list-usable --project="${SBX_GKE_PROJECT}" --network-project="${VPC_HOST_PROJECT}" \
     --format="value(subnetwork.basename(),secondaryIpRanges[].rangeName.list())" \
     --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
     | grep -E "^${MAIN_SUBNET}[[:space:]]" | grep -q "${MAIN_POD_RANGE}"; then
  echo "중단: ${MAIN_SUBNET} 또는 Pod 대역 ${MAIN_POD_RANGE} 를 볼 수 없음 (VPC 담당 작업 전이거나 sa-l2comn-terraform 의 서브넷 권한 없음)"
elif gcloud container clusters describe "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
     --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(name)" 2>/dev/null | grep -q .; then
  echo "중단: ${MAIN_CLUSTER} 가 이미 있음"
else
  gcloud container clusters create-auto "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
    --network="projects/${VPC_HOST_PROJECT}/global/networks/${NETWORK}" \
    --subnetwork="projects/${VPC_HOST_PROJECT}/regions/${REGION}/subnetworks/${MAIN_SUBNET}" \
    --cluster-secondary-range-name="${MAIN_POD_RANGE}" \
    --enable-private-nodes --enable-private-endpoint \
    --private-endpoint-subnetwork="projects/${VPC_HOST_PROJECT}/regions/${REGION}/subnetworks/${ENDPOINT_SUBNET}" \
    --enable-master-authorized-networks --no-enable-authorized-networks-on-private-endpoint \
    --service-account="${NODE_SERVICE_ACCOUNT}" \
    --release-channel=regular \
    --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
fi
```

#### 3-18-1. 사설 엔드포인트 허용 대역 검사 끄기 (배치 클러스터와 같게)

`--enable-master-authorized-networks` 만 주면 1.36 에서는 사설 엔드포인트에도 허용 대역 검사가 켜짐 (`privateEndpointEnforcementEnabled: true`, 2026-12-10 확인). 등록 대역이 없으므로 Pool · QueryPie · Provisioner 커넥터 · 관리 VM 의 kubectl 이 막힘. 배치 클러스터(`false`)와 같게 끔. 위 생성 명령에는 `--no-enable-authorized-networks-on-private-endpoint` 를 추가해 둠.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn · 클러스터 gkea-prod-l2comn-notebook-1 (운영 변경 · 새 클러스터만) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export MAIN_CLUSTER="gkea-prod-l2comn-notebook-1"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud container clusters update "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --no-enable-authorized-networks-on-private-endpoint \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
gcloud container clusters describe "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format="yaml(controlPlaneEndpointsConfig.ipEndpointsConfig.authorizedNetworksConfig)"
```

`privateEndpointEnforcementEnabled: false` (또는 항목 없음) 이면 완료.

생성 후 노드 태그를 확인해 VPC 담당에게 방화벽(2-3-2)을 요청함.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn (조회) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export MAIN_CLUSTER="gkea-prod-l2comn-notebook-1"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
gcloud container clusters describe "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --format="yaml(status,currentMasterVersion,privateClusterConfig.privateEndpoint,privateClusterConfig.privateEndpointSubnetwork,controlPlaneEndpointsConfig.ipEndpointsConfig.authorizedNetworksConfig,controlPlaneEndpointsConfig.dnsEndpointConfig.allowExternalTraffic,autoscaling.autoprovisioningNodePoolDefaults.serviceAccount)"
echo "노드 태그 (방화벽 대상): gke-${MAIN_CLUSTER}-$(gcloud container clusters describe "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" --format='value(id)' | cut -c1-8)-node"
```

노드 태그는 기존 규칙 이름(`gke-gkea-prod-l2comn-batch-56acc0b5-node`)의 형식을 따라 계산한 값임. 호스트 프로젝트에 자동으로 생긴 `gke-gkea-prod-l2comn-notebook-1-…-vms` 규칙의 대상 태그와 같은지 VPC 담당이 확인함.


<a name="-19-bootstrap-이미지-빌드-및-ar-게시"></a>

<a name="19-bootstrap-이미지-빌드-및-ar-게시"></a>

### 3-19. Bootstrap 이미지 빌드 및 AR 게시

**3-19-1 수동** 과 **3-19-2 자동** 은 결과가 같습니다. 둘 다 같은 이름 · 같은 `:bootstrap` 태그의 이미지 2개를 edge AR 에 올립니다. **하나만 하면 되고, 둘 다 하면 뒤의 것이 앞의 것을 덮어씁니다.** **운영은 3-19-2 로 함.** 3-19-1 은 VM 에서 `gcp-prod-edp-edge` 에 직접 올려야 하므로 운영에서 쓰지 않음 (참고용).

| | 3-19-1 수동 | 3-19-2 자동 |
|---|---|---|
| 빌드 위치 | `vm-dev-dlk-bizmodel-1` 의 Docker | Cloud Build 기본 풀 (Google 관리, 인터넷 가능) |
| 필요한 것 | VM 의 Docker, VM 에서 apt · pip 다운로드 가능 | 빌드 소스 버킷(3-1 ~ 3-9), `sa-l2comn-terraform` 의 AR 쓰기 권한(3-11) |
| 운영 | 사용 안 함 (VM 에서 edge 직접 사용) | **사용.** 빌드 제출 대상은 `gcp-prod-dlk-l2comn`, edge 게시는 빌드 계정 `sa-l2comn-terraform` 이 함 |

이미지 2개는 다음과 같습니다.

| 이미지 | 쓰는 곳 |
|---|---|
| `…/ar-dlk-sbx-images/sbxtest01-automation-runner:bootstrap` | 3-17-3 · 4-1 의 Private Pool 점검 빌드 |
| `…/ar-dlk-sbx-images/run-sbxtest01-provisioner:bootstrap` | 3-20 Cloud Run 첫 배포 |

과제 배포 때는 이 `:bootstrap` 이 아니라 2차 문서의 릴리스 게시(`platform-release.yaml`)로 만든 `:git-<커밋>` 태그 이미지를 씁니다.

<a name="19-1-수동-작업--vm-dev-dlk-bizmodel-1에서-helm-차트-반입-및-이미지-빌드"></a>

#### 3-19-1. 수동 작업 · vm-dev-dlk-bizmodel-1에서 이미지 빌드 (운영 사용 안 함 — 3-19-2 사용)

**1. 준비물** · Helm 차트는 쓰지 않습니다. Runner 이미지는 gcloud · kubectl · Python 만 담습니다. Terraform 은 Infrastructure Manager 가 실행합니다(4-1절).

**2. AR 로그인 및 이미지 빌드** · `vm-dev-dlk-bizmodel-1`의 Test04 저장소 루트에서 실행합니다. Docker 가 설치되어 있어야 합니다. edge 저장소 쓰기 권한은 `sa-l2comn-terraform` 에만 있으므로(3-11) 작업자 이 `sa-l2comn-terraform` 를 가장해 로그인합니다. 로그인 토큰은 1시간 유효하므로, 빌드가 길어 업로드가 `unauthorized` 로 실패하면 로그인 블록을 다시 실행합니다.

```bash
# ※ 운영 사용 안 함 · vm-dev-dlk-bizmodel-1 에서 gcp-prod-edp-edge 를 쓰게 됨 → 3-19-2 사용 (참고용)
# 실행 위치: vm-dev-dlk-bizmodel-1, Test04 저장소 루트 | 대상: gcp-prod-edp-edge (AR) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
cd ~/GCP_SBX_Test04   # 저장소 루트에서 실행 (상대 경로 사용)
export AR_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export AR_HOST="asia-northeast3-docker.pkg.dev"

# edge 저장소의 쓰기 권한은 sa-l2comn-terraform 에만 있으므로(3-11) sa-l2comn-terraform 토큰으로 로그인합니다.
gcloud auth print-access-token --account="$AR_ACCOUNT" --impersonate-service-account="$TF_MANAGER" |
  docker login "$AR_HOST" --username oauth2accesstoken --password-stdin
```

로그인이 성공하면 두 이미지를 빌드합니다.

```bash
# ※ 운영 사용 안 함 · vm-dev-dlk-bizmodel-1 에서 gcp-prod-edp-edge 를 쓰게 됨 → 3-19-2 사용 (참고용)
# 실행 위치: vm-dev-dlk-bizmodel-1, Test04 저장소 루트 | 대상: gcp-prod-edp-edge (AR) | 실행 계정: VM 로그인 사용자
cd ~/GCP_SBX_Test04   # 저장소 루트에서 실행 (상대 경로 사용)
export AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge/ar-dlk-sbx-images"
docker build -f 03.sandbox_deploy/03.3.gke/Dockerfile \
  -t "${AR_REPO}/sbxtest01-automation-runner:bootstrap" .

docker build -t "${AR_REPO}/run-sbxtest01-provisioner:bootstrap" \
  03.sandbox_deploy/03.1.request
```

**3. 이미지 업로드 및 확인** · 두 빌드가 성공하면 같은 터미널에서 실행합니다. 업로드와 조회 모두 `sa-l2comn-terraform` 권한으로 합니다. 작업자 은 edge 저장소에 권한이 없습니다.

VM 에 `gcloud auth configure-docker` 가 설정돼 있으면(`~/.docker/config.json` 의 `credHelpers`) Docker 는 위 `docker login` 대신 **gcloud 의 현재 계정(작업자)** 으로 인증합니다. 그래서 `CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT` 를 붙여 그 경우에도 `sa-l2comn-terraform` 로 올라가게 합니다.

```bash
# ※ 운영 사용 안 함 · vm-dev-dlk-bizmodel-1 에서 gcp-prod-edp-edge 를 쓰게 됨 → 3-19-2 사용 (참고용)
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-edp-edge (AR) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export AR_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export AR_REPO="asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge/ar-dlk-sbx-images"

CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT="$TF_MANAGER" CLOUDSDK_CORE_ACCOUNT="$AR_ACCOUNT" \
  docker push "${AR_REPO}/sbxtest01-automation-runner:bootstrap"
CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT="$TF_MANAGER" CLOUDSDK_CORE_ACCOUNT="$AR_ACCOUNT" \
  docker push "${AR_REPO}/run-sbxtest01-provisioner:bootstrap"

gcloud artifacts docker images list "$AR_REPO" --include-tags \
  --account="$AR_ACCOUNT" --impersonate-service-account="$TF_MANAGER"
```

`uploadArtifacts denied` 가 나오면 아래 순서로 확인합니다.

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge (조회) | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export AR_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
# ① 저장소가 있는지 → 경로와 DOCKER 가 나와야 함. NOT_FOUND 면 3-10 의 생성 블록
gcloud artifacts repositories describe ar-dlk-sbx-images --project=gcp-prod-edp-edge \
  --location=asia-northeast3 --account="$AR_ADMIN_ACCOUNT" --format='value(name,format)'
# ② 저장소 권한 → sa-l2comn-terraform 가 roles/artifactregistry.writer 로 보여야 함. 없으면 3-11
gcloud artifacts repositories get-iam-policy ar-dlk-sbx-images --project=gcp-prod-edp-edge \
  --location=asia-northeast3 --account="$AR_ADMIN_ACCOUNT" \
  --flatten='bindings[].members' --format='table(bindings.role,bindings.members)'
```

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: 로컬 Docker 설정 | 실행 계정: 불필요
# ③ Docker 가 어떤 방식으로 인증하는지 → credHelpers 에 asia-northeast3-docker.pkg.dev 가 있으면 gcloud 계정 사용
cat ~/.docker/config.json
```

두 이미지에 `bootstrap` 태그가 표시되면 3-20절으로 진행합니다.

<a name="19-2-자동-작업--cloud-build로-bootstrap-이미지-빌드-및-게시"></a>

#### 3-19-2. 자동 작업 · Cloud Build로 bootstrap 이미지 빌드 및 게시

`vm-dev-dlk-bizmodel-1`의 Test04 저장소 루트에서 기존 Cloud Build 명령을 실행합니다. VM 은 `gcp-prod-dlk-l2comn` 에 빌드를 제출만 하고, edge 저장소 게시는 빌드 안에서 `sa-l2comn-terraform` 이 함 (선행: 3-11). 이 명령은 bootstrap 이미지 2개를 게시합니다. 빌드가 `SUCCESS`이고 두 이미지의 `bootstrap` 태그가 확인되면 3-20절으로 진행합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 워크로드 실행: sa-l2comn-terraform
cd ~/GCP_SBX_Test04   # 저장소 루트에서 실행 (상대 경로 사용)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud builds submit . --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}" \
  --gcs-source-staging-dir="gs://${SBX_GKE_PROJECT}-sbxtest01-build-source/source" \
  --config=03.sandbox_deploy/03.3.gke/cloudbuild/bootstrap-build.yaml --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-20-run-deploy-run-sbxtest01-provisioner"></a>

<a name="20-run-deploy-run-sbxtest01-provisioner"></a>

### 3-20. 요청 접수 서비스(Provisioner) 배포 — Cloud Run `run-sbxtest01-provisioner`

**Provisioner** 는 과제 요청을 받아 처리를 시작하고 결과를 알려 주는 작은 웹 서비스입니다(코드 `03.sandbox_deploy/03.1.request/main.py`). Cloud Run 에서 `sa-l2comn-notebook-node` 계정으로 실행됩니다. **포탈은 이 서비스를 직접 호출합니다**(사이에 Workflow 를 두지 않습니다). 3-20 ~ 3-26 은 이 서비스를 한 번 설치하는 절입니다.

```mermaid
flowchart LR
    U["포탈<br/>(테스트: vm-dev-dlk-bizmodel-1 의 submit-request.sh)"] -->|"① 요청 JSON 업로드"| RQ[("버킷 requests<br/>approved/요청번호/request.json")]
    U -->|"② POST /provision (3-21 권한)"| CR["Cloud Run<br/>run-sbxtest01-provisioner<br/>(3-20) · sa-l2comn-notebook-node"]
    CR -->|"③ 요청 읽기 · 검증"| RQ
    CR -->|"④ 단계별 Terraform ZIP"| BU[("버킷 bundles")]
    CR -->|"⑤ 빌드 시작"| CB["Cloud Build (Private Pool)<br/>sa-l2comn-terraform<br/>→ Infrastructure Manager · ALB"]
    U -->|"⑥ GET /requests/요청번호 (결과 조회)"| CR
```

| 주소 | 용도 | 응답 |
|---|---|---|
| `POST /provision` | 요청 접수. 본문은 `{"request_id": "…"}` 하나면 됩니다 (`approved_json_uri` · `generation` · `sha256` 은 선택) | `202 ACCEPTED` (즉시) · `400` 검증 오류 |
| `GET /requests/<요청번호>` | 결과 조회. 포탈이 주기적으로 호출 | `QUEUED` · `RUNNING` · `SUCCEEDED` · `FAILED` + 단계 상태 · 접속 주소 · 실패 위치 |
| `GET /health` | 동작 확인 (Cloud Run 이 `/healthz` 경로를 막으므로 `/health`) | `{"status":"ok"}` |

| Provisioner 가 하는 일 | 내용 |
|---|---|
| 검증 | 요청 형식(schema 2.0), 환경 규칙(영역 · 이름 · 이미지 저장소 · 도메인), 이전 적용분과 비교 |
| 번들 생성 | 요청이 관리하는 단계(05 ~ 50)의 Terraform ZIP 과 변수를 `bundles` 버킷에 저장 |
| 빌드 시작 | Private Pool 에서 Infrastructure Manager 적용 → ALB 연결 빌드를 `sa-l2comn-terraform` 로 시작 |
| 결과 조회 | 빌드 상태 · 단계별 배포 상태 · 접속 주소를 모아 응답 |

| 옵션 | 뜻 |
|---|---|
| `--image …:bootstrap` | 3-19 에서 올린 이미지로 첫 배포. 이후 릴리스 게시 때 `:git-<커밋>` 으로 바뀜 |
| `--service-account=sa-l2comn-notebook-node` | 서비스의 실행 계정 |
| `--no-allow-unauthenticated` | 아무나 호출 못 함. 3-21 에서 호출 계정(포탈)만 허용 |
| `--env-vars-file=…/provisioner-env.yaml` | 프로젝트 · 버킷 · 영역 · 도메인 · 로그인 방식 등 환경 값 (저장소 파일) |
| `--max-instances=2` | 요청 처리용이라 인스턴스는 적게 |

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 워크로드 실행: sa-l2comn-notebook-node | 다른 프로젝트 자원: 호스트 커넥터 vpccon-prod-hub-cf-edge-2 · edge 이미지 (선행: 3-12 · edge 담당)
cd ~/GCP_SBX_Test04   # 저장소 루트에서 실행 (상대 경로 사용)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export AR_PROJECT="gcp-prod-edp-edge"
export AR_REPOSITORY="ar-dlk-sbx-images"
gcloud run deploy run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --image="${REGION}-docker.pkg.dev/${AR_PROJECT}/${AR_REPOSITORY}/run-sbxtest01-provisioner:bootstrap" \
  --service-account="${SBX_MANAGER}" --no-allow-unauthenticated --ingress=internal-and-cloud-load-balancing --timeout=300 \
  --max-instances=2 --env-vars-file=03.sandbox_deploy/03.1.request/provisioner-env.yaml \
  --vpc-connector="projects/lguplus-edp-hub-prod-vpchost/locations/${REGION}/connectors/vpccon-prod-hub-cf-edge-2" --vpc-egress=private-ranges-only \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```
**운영에서 바뀌는 배포 옵션**

| 옵션 | 시험 | 운영 | 이유 |
|---|---|---|---|
| `--ingress` | `all` | `internal-and-cloud-load-balancing` | 조직 정책 `run.allowedIngress` 가 이 값만 허용 |
| 네트워크 | `--clear-network` | `--vpc-connector` (기존 `vpccon-prod-hub-cf-edge-2`) · `--vpc-egress=private-ranges-only` | 같은 Shared VPC 의 포탈 서버 호출을 내부 호출로 받기 위함. 사설 IP 접속 방식이면 컨트롤 플레인 경로로도 씀 |
| `--service-account` | `sbx-manager` | `sa-l2comn-notebook-node` | 계정 통합 |

**배포 전에 `03.sandbox_deploy/03.1.request/provisioner-env.yaml` 을 운영 값으로 바꿈.** 저장소의 파일은 시험 값이므로 그대로 배포하면 시험 프로젝트를 가리킴.

| 키 | 운영 값 | 상태 |
|---|---|---|
| `SBX_GKE_PROJECT` | `gcp-prod-dlk-l2comn` | 확정 |
| `GKE_CLUSTER_NAME` | `gkea-prod-l2comn-notebook-1` | 확정 |
| `GKE_ENDPOINT_MODE` | `dns` (승인 시) 또는 `internal` | 4-1-4 결정 |
| `WORKER_POOL` | `projects/gcp-prod-dlk-l2comn/locations/asia-northeast3/workerPools/pool-prod-dlk-l2comn-2` | 확정 |
| `REQUEST_BUCKET` · `BUNDLE_BUCKET` | 3-1 · 3-3 에서 만든 버킷 이름 | 확정 |
| `RUNNER_IMAGE_REPO` · `IMAGE_BUILD_REPO` · `IMAGE_REGISTRY_PREFIXES` | `asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge/ar-dlk-sbx-images` 기준 | 확정 |
| `PIP_REPOSITORY` | edge 의 PyPI 저장소 경로 | edge 담당 회신 (5-6) |
| `TF_MANAGER_SA` | `sa-l2comn-terraform` (배포 계정 이름. 비우면 `tf-manager` 로 읽으므로 반드시 지정) | 확정 |
| `GKE_NODE_SERVICE_ACCOUNT` | `sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` | 확정 |
| `CLOUD_IDENTITY_CUSTOMER_ID` | `lguplus.co.kr` Workspace 의 고객 ID | 1-13-3 확인 |
| 위임 설정 (이름은 구현 때 확정) | 위임 계정 `sa-prod-portal-user@gcp-prod-edp-portal.iam.gserviceaccount.com`, 관리자 사용자 `gcpdlk@lguplus.co.kr`, 결제 계정, 과제 프로젝트 폴더 `89012917025` | 플랫폼 구현 후 (1-13-4) |
| `GROUP_EMAIL_TEMPLATE` · `MEMBER_EMAIL_DOMAINS` | 운영 그룹 이름 규칙 · 도메인 | 결정 필요 |
| `JUPYTER_HOST_SUFFIXES` | `.lguplus.co.kr` | 접속 이름 결정 후 |
| `DATALAKE_PROJECTS` | `gcp-prod-edp-lake` | 확정 |
| `HUB_AUTH_MODE` · `HUB_OAUTH_BASE_URL` | `oauth` · Okta 주소 | Okta 담당 |
| `MAX_PARALLEL_DEPLOYMENTS` | `"1"` 로 시작 | 5-10 |
| `NOTIFY_TOPIC` | 비움 | 확정 |
| `GIT_*` | SSM 연동 구현 전까지 쓰지 않음 | 5-14 |


<a name="-21-run-services-add-iam-policy-binding-run-sbxtest01-provisioner--rolesruninvoker"></a>

<a name="21-run-services-add-iam-policy-binding-run-sbxtest01-provisioner--rolesruninvoker"></a>

### 3-21. Provisioner 호출 권한 — 포탈(호출 계정)이 Cloud Run 을 부를 수 있게

Cloud Run 은 `roles/run.invoker` 가 있는 계정의 ID 토큰만 받습니다. 테스트에서는 작업자 이 `sa-l2comn-notebook-node` 를 가장해 **포탈 역할**을 합니다. 운영에서는 포탈 전용 서비스 계정을 만들어 같은 역할을 줍니다.

| 호출 계정 | 언제 | 필요한 것 |
|---|---|---|
| `sa-l2comn-notebook-node` (작업자가 가장) | 테스트 · `submit-request.sh` | 이 절의 `roles/run.invoker` + 1-8 의 가장 권한 |
| 포탈 전용 서비스 계정 | 운영 | `roles/run.invoker` + 요청 버킷 `roles/storage.objectCreator` |

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud run services add-iam-policy-binding run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --member="serviceAccount:${SBX_MANAGER}" --role=roles/run.invoker \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-22-run-services-describe-run-sbxtest01-provisioner"></a>

<a name="22-run-services-describe-run-sbxtest01-provisioner"></a>

### 3-22. Provisioner 배포 확인 · 직접 호출

Cloud Run 주소를 확인하고, 포탈 역할 계정의 ID 토큰으로 `/health` 를 호출합니다. (`/healthz` 는 Cloud Run 이 예약한 경로라 Google 의 404 가 나옴)

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform · sa-l2comn-notebook-node
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export PROVISIONER_URL="$(gcloud run services describe run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format='value(status.url)')"
echo "PROVISIONER_URL=${PROVISIONER_URL}"
export ID_TOKEN="$(gcloud auth print-identity-token --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${SBX_MANAGER}" --audiences="${PROVISIONER_URL}")"
curl -sS "${PROVISIONER_URL}/health" -H "Authorization: Bearer ${ID_TOKEN}" -w '\nHTTP %{http_code}\n'
```

| 결과 | 의미 |
|---|---|
| `{"status":"ok"}` · `HTTP 200` | 배포 · 호출 권한 · 경로 모두 정상 |
| `HTTP 401` · `403` | 3-21 의 `run.invoker` 또는 1-8 의 가장 권한 확인 |
| Google 의 `404` 페이지 | 내부 전용 수신이라 호출한 위치가 허용 범위 밖임. Shared VPC 안(포탈 서버 등)에서 호출하거나 내부 ALB 를 거쳐야 함. `vm-dev-dlk-bizmodel-1` 은 개발 프로젝트 VM 이라 여기에 해당할 수 있음 |
| 토큰 발급 오류 | 작업자 이 `sa-l2comn-notebook-node` 를 가장할 권한이 없음 → 1-8 |

### 3-23 · 3-24. (운영 해당 없음)

예전 명령서로 만든 시험 환경을 정리하는 절이라 운영에서는 건너뜀.


<a name="-25-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-requests--rolesstorageobjectadmin"></a>

<a name="25-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-requests--rolesstorageobjectadmin"></a>

### 3-25. 요청 버킷 권한 — `requests`

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export OPERATOR_MEMBER="group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-requests" \
  --member="${OPERATOR_MEMBER}" --role=roles/storage.objectAdmin --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-26-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-bundles--rolesstorageobjectviewer"></a>

<a name="26-storage-buckets-add-iam-policy-binding-gsgcp-prod-dlk-l2comn-sbxtest01-bundles--rolesstorageobjectviewer"></a>

### 3-26. 번들 버킷 권한 — `bundles`

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export OPERATOR_MEMBER="group:pgrp-gcp-prod-l2comn-manager@lgupluspartners.co.kr"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export ILB_VIP_SUBNET="subnet-prod-hub-int-lake"
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" \
  --member="${OPERATOR_MEMBER}" --role=roles/storage.objectViewer --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

# ── ALB 사전 확인: sa-l2comn-terraform 이 VIP 서브넷을 쓸 수 있는지 (서브넷에 권한만 물음 · 변경 없음) ──
# 예외: 호스트 자원에 권한만 질의함. VIP 서브넷은 list-usable 목록에 나오지 않으므로 이 방식으로 확인 (2026-12-10 확인: use · get 모두 있음)
curl -s -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" 2>/dev/null)" \
  -H "Content-Type: application/json" \
  -d '{"permissions":["compute.subnetworks.use","compute.subnetworks.get"]}' \
  "https://compute.googleapis.com/compute/v1/projects/lguplus-edp-hub-prod-vpchost/regions/${REGION}/subnetworks/${ILB_VIP_SUBNET}/testIamPermissions"
# "compute.subnetworks.use" 가 나오면 사용 가능. {} 이면 VPC 담당에게 2-2 의 VIP 서브넷 권한 적용을 요청하고 ALB 생성을 중단함
```

<a name="-27-regional-internal-alb-사설-vip-예약"></a>

<a name="27-regional-internal-alb-사설-vip-예약"></a>

### 3-27. Regional Internal ALB: 사설 VIP 예약

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn · 내부 주소 ip-alb-sbxtest01-shared (운영 변경) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 다른 프로젝트 자원: 호스트 서브넷 subnet-prod-hub-int-lake 사용 (선행: 2-2)
# 방화벽 · 프록시 전용 서브넷은 VIP 예약에는 필요 없음
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export ILB_VIP_SUBNET="subnet-prod-hub-int-lake"
export ILB_VIP_NAME="ip-alb-sbxtest01-shared"
export ILB_VIP_FIXED=""   # VPC 담당이 지정한 IP 가 있으면 넣음 (예: 172.31.94.x). 비워 두면 자동 할당

# VIP 서브넷은 list-usable 목록에 나오지 않음. 권한은 3-26 의 testIamPermissions 로 확인 (2026-12-10: use · get 있음). 사전 확인 없이 예약을 시도하며, 권한이 없으면 권한 오류로 끝나고 아무것도 만들어지지 않음
if gcloud compute addresses describe "${ILB_VIP_NAME}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
     --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format="value(name)" >/dev/null 2>&1; then
  echo "[있음] ${ILB_VIP_NAME} — 생성 건너뜀"
else
  gcloud compute addresses create "${ILB_VIP_NAME}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
    --subnet="projects/${VPC_HOST_PROJECT}/regions/${REGION}/subnetworks/${ILB_VIP_SUBNET}" \
    --purpose=SHARED_LOADBALANCER_VIP ${ILB_VIP_FIXED:+--addresses="${ILB_VIP_FIXED}"} \
    --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" && echo "[생성] ${ILB_VIP_NAME}"
fi
gcloud compute addresses describe "${ILB_VIP_NAME}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format="table(name,address,purpose,status)" 2>/dev/null
export ILB_VIP_ADDRESS="$(gcloud compute addresses describe "${ILB_VIP_NAME}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" --format='value(address)' 2>/dev/null)"
```

<a name="-28-기본-regional-health-checkbackend"></a>

<a name="28-기본-regional-health-checkbackend"></a>

### 3-28. 기본 Regional Health Check·Backend

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud compute health-checks describe hc-alb-sbxtest01-shared-default --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --format=json --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
# 명시적 Not Found일 때만 생성합니다.
gcloud compute health-checks create http hc-alb-sbxtest01-shared-default \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" --port=8000 --request-path=/_chp_healthz \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
gcloud compute backend-services describe bes-alb-sbxtest01-shared-default \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" --format=json --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
# 명시적 Not Found일 때만 생성합니다. 기존 scheme은 INTERNAL_MANAGED여야 합니다.
gcloud compute backend-services create bes-alb-sbxtest01-shared-default --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --protocol=HTTP --load-balancing-scheme=INTERNAL_MANAGED \
  --health-checks=hc-alb-sbxtest01-shared-default --health-checks-region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-29-regional-url-map"></a>

<a name="29-regional-url-map"></a>

### 3-29. Regional URL Map

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud compute url-maps describe urlmap-alb-sbxtest01-shared --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --format=json --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
# 명시적 Not Found일 때만 생성합니다.
gcloud compute url-maps create urlmap-alb-sbxtest01-shared --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" \
  --default-service="projects/${SBX_GKE_PROJECT}/regions/${REGION}/backendServices/bes-alb-sbxtest01-shared-default" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-30-regional-http-proxy"></a>

<a name="30-regional-http-proxy"></a>

### 3-30. Regional HTTP Proxy

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud compute target-http-proxies describe http-proxy-alb-sbxtest01-shared \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" --format=json --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
# 명시적 Not Found일 때만 생성합니다.
gcloud compute target-http-proxies create http-proxy-alb-sbxtest01-shared \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --url-map="projects/${SBX_GKE_PROJECT}/regions/${REGION}/urlMaps/urlmap-alb-sbxtest01-shared" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

```

<a name="-31-내부-http-forwarding-rule"></a>

<a name="31-내부-http-forwarding-rule"></a>

### 3-31. 내부 HTTP Forwarding Rule

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 다른 프로젝트 자원: 호스트 서브넷 subnet-prod-hub-int-lake 사용 (선행: 2-2 · VPC 담당이 sa-l2comn-terraform 에 compute.networkUser 부여)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export NETWORK="edp-hub-shared-prod-01"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export ILB_VIP_SUBNET="subnet-prod-hub-int-lake"
gcloud compute forwarding-rules describe fr-alb-sbxtest01-shared-http --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --format=json --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
# 명시적 Not Found일 때만 생성합니다. global-access는 사설 연결의 리전 제한만 해제합니다.
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | Shared VPC lguplus-edp-hub-prod-vpchost | 다른 프로젝트 자원: 호스트 서브넷 subnet-prod-hub-int-lake 사용 (선행: 2-2 · VPC 담당이 sa-l2comn-terraform 에 compute.networkUser 부여)
gcloud compute forwarding-rules create fr-alb-sbxtest01-shared-http --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --load-balancing-scheme=INTERNAL_MANAGED \
  --network="projects/${VPC_HOST_PROJECT}/global/networks/${NETWORK}" \
  --subnet="projects/${VPC_HOST_PROJECT}/regions/${REGION}/subnetworks/${ILB_VIP_SUBNET}" \
  --address=ip-alb-sbxtest01-shared --ports=80 --target-http-proxy=http-proxy-alb-sbxtest01-shared \
  --target-http-proxy-region="${REGION}" --allow-global-access --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

<a name="-32-regional-ssl-인증서-확인-및-등록"></a>

<a name="32-regional-ssl-인증서-확인-및-등록"></a>

<a name="3-32-regional-ssl-인증서-확인-및-등록"></a>

### 3-32. Regional SSL 인증서 확인 및 등록

공유 내부 ALB에는 **Certificate Manager의 리전 Google 관리형 인증서만 적용**합니다. 그룹을 추가할 때는 그룹 JSON의 `domain`과 일치하는 호스트에 대해 DNS 승인과 인증서를 준비합니다. 아래 명령은 `sbx.dlk.lguplus.co.kr` 기준입니다.

<a name="32-4-google-관리형-인증서-자동-갱신"></a>

<a name="3-32-4-google-관리형-인증서-자동-갱신"></a>

#### 3-32-1. 대상 및 권한 확인

**실행 위치** `vm-dev-dlk-bizmodel-1` · **로그인 계정** 작업자 계정 · **가장 계정** `sa-l2comn-terraform`

1-4절에서 `sa-l2comn-terraform`에 Certificate Manager 권한을 적용했는지 확인합니다. `lguplus.co.kr` 공개 DNS에 검증 레코드를 추가할 권한이 있는 담당자와 협의합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@${SBX_GKE_PROJECT}.iam.gserviceaccount.com"
export DOMAIN="sbx.dlk.lguplus.co.kr"
export DNS_AUTH="dns-auth-sbx"
export MANAGED_CERT="cert-sbx-managed"

# 운영에서는 켜지 않고 확인만 함. 기존 인증서 cert-prod-l2comn-01 이 이 API 를 쓰고 있어 켜져 있어야 정상
gcloud services list --enabled --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" \
  --filter="config.name=certificatemanager.googleapis.com" --format="value(config.name)" \
  | grep -q . && echo "[OK] certificatemanager 켜짐" || echo "[확인 필요] certificatemanager 꺼짐 — 켜지 말고 L2 담당과 협의"
```

#### 3-32-2. DNS 승인과 레코드 등록

DNS 승인 리소스가 이미 있으면 조회 명령만 실행합니다. 출력된 `dnsResourceRecord.name`과 `dnsResourceRecord.data`를 공개 CNAME에 그대로 사용합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export DOMAIN="sbx.dlk.lguplus.co.kr"
export DNS_AUTH="dns-auth-sbx"
gcloud certificate-manager dns-authorizations create "${DNS_AUTH}" \
  --project="${SBX_GKE_PROJECT}" --location="${REGION}" --domain="${DOMAIN}" --type=PER_PROJECT_RECORD \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

gcloud certificate-manager dns-authorizations describe "${DNS_AUTH}" \
  --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='yaml(dnsResourceRecord)'
```

| 등록 위치 | 유형 | 이름 | 값 |
|---|---|---|---|
| `lguplus.co.kr` 공개 DNS | CNAME | `dnsResourceRecord.name` | `dnsResourceRecord.data` |
| 사내 DNS | A | `sbx.dlk.lguplus.co.kr` | 실제 내부 ALB VIP (`3-27 에서 예약한 VIP`) |

Google은 공개 CNAME을 발급 및 자동 갱신 검증에 사용합니다. 인증서를 사용하는 동안 CNAME을 유지합니다. 사용자는 사내 DNS에서 내부 ALB IP를 확인해 접속합니다. [리전 Google 관리형 인증서 가이드](https://docs.cloud.google.com/certificate-manager/docs/deploy-google-managed-regional)

##### 3-32-2-1. 외부 DNS 요청서 · 공개 CNAME 등록

아래 값은 `gcp-prod-dlk-l2comn` 의 `dns-auth-sbx` 가 발급한 실제 값입니다(2026-11-28 확인). DNS 승인을 지우고 다시 만들면 값이 바뀌므로 3-32-2 의 `describe` 로 다시 확인합니다. 운영 도메인은 3-32-4절에서 새로 조회한 값으로 작성합니다.

```text
1.작업대상(외부DNS or 내부DNS) :
외부DNS

2.작업내용
[등록]
도메인명 : _acme-challenge_fahvn3ng4zlsxwxs.sbx.dlk.lguplus.co.kr
IP 정보 : b453a935-c98c-4bdb-b13d-f381dc3e6895.4.asia-northeast3.authorize.certificatemanager.goog
TYPE : CNAME

3.등록/변경/삭제 목적
GCP Sandbox JupyterHub 전환으로 SSL 인증서 프로비저닝을 위한 DNS 승인(CNAME) 등록이 필요합니다.

4.완료희망일자
[DNS 반영과 인증서 검증 시간을 고려해 기입]

5.기타
본 CNAME은 인증서 자동 갱신 때마다 재검증에 사용되므로,
작업 완료 후에도 삭제하지 말고 영구 유지 바랍니다.
```

요청서의 `IP 정보` 칸에는 CNAME 대상의 전체 도메인명을 입력합니다. 위 양식에서는 출력 끝의 점을 뺐습니다. DNS 운영 도구가 절대 이름을 요구하면 끝의 점을 포함하고, DNS 영역 접미사가 중복으로 붙지 않았는지 확인합니다.




##### 3-32-2-2. 내부 DNS 요청서 · 접속용 A 레코드 등록

```text
1.작업대상(외부DNS or 내부DNS) :
내부DNS

2.작업내용
[등록]
도메인명 : sbx.dlk.lguplus.co.kr
IP 정보 : 3-27 에서 예약한 VIP
TYPE : A

3.등록/변경/삭제 목적
GCP Sandbox JupyterHub 전환으로 내부도메인 등록이 필요합니다.

4.완료희망일자
[사내 접속 검증 일정에 맞춰 기입]
```

내부 ALB의 HTTP·HTTPS 전달 규칙은 PoC에서 모두 `3-27 에서 예약한 VIP`를 사용했습니다. 실제 등록 전 같은 VIP를 사용할지 [HTTPS 전달 규칙](#3-34-내부-https-forwarding-rule) 조회 결과로 확인합니다. 외부 CNAME과 내부 A 레코드는 각각 발급 승인과 사용자 접속에 쓰이므로 두 요청서는 동시에 제출할 수 있습니다.

#### 3-32-3. 인증서 발급 및 상태 확인

인증서 리소스가 이미 있으면 조회 명령만 실행합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export DOMAIN="sbx.dlk.lguplus.co.kr"
export DNS_AUTH="dns-auth-sbx"
export MANAGED_CERT="cert-sbx-managed"
gcloud certificate-manager certificates create "${MANAGED_CERT}" \
  --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --domains="${DOMAIN}" --dns-authorizations="${DNS_AUTH}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"

gcloud certificate-manager certificates describe "${MANAGED_CERT}" \
  --project="${SBX_GKE_PROJECT}" --location="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='yaml(managed.domains,managed.state,managed.authorizationAttemptInfo)'
```

`managed.domains`에 접속 호스트가 있고 `managed.state`가 `ACTIVE`이면 3-33절로 진행합니다.




#### 3-32-4. 운영 도메인 전환 · `uplus.co.kr`

운영 DNS 담당자와 전체 호스트 이름을 먼저 확정합니다. 호스트가 달라지면 해당 이름으로 리전 DNS 승인과 인증서를 새로 생성합니다. PoC CNAME은 `sonmap.net`용이며, 운영 요청서에는 새 DNS 승인 조회 결과를 사용합니다. 내부 VIP를 재사용하는 경우 운영 A 레코드의 값은 `3-27 에서 예약한 VIP`입니다.

```mermaid
flowchart TD
    H["uplus.co.kr 운영 호스트 확정"]
    H --> D["리전 DNS 승인과 인증서 생성"]
    H --> I["내부 DNS · 운영 호스트 A 등록"]
    D --> P["외부 DNS · 새 검증 CNAME 등록"]
    P --> A["인증서 ACTIVE 확인"]
    A --> T["공유 HTTPS 프록시 인증서 목록 갱신"]
    I --> V["사내 PC에서 운영 호스트 검증"]
    T --> U["그룹 JSON 게시 · URL Map 갱신"]
    U --> V
    V --> N["브라우저 로그인 · Notebook 검증"]
```

1. **운영 값 설정** · 3-32-1절의 공통 변수를 선언한 뒤, 아래 `DOMAIN`을 승인된 운영 FQDN으로 바꿉니다. 예시는 `jupyter-group01.uplus.co.kr`입니다. 조직 표준에 중간 도메인이 있으면 전체 이름을 입력합니다.

   ```bash
   # 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: 로컬 (변수 선언) | 실행 계정: 불필요
   export DOMAIN="jupyter-group01.uplus.co.kr"
   export DNS_AUTH="dns-auth-jupyter-group01-uplus"
   export MANAGED_CERT="cert-jupyter-group01-uplus"
   ```

2. **DNS와 인증서 준비** · 3-32-2절에서 새 DNS 승인 생성·조회 명령을 실행합니다. 외부 요청서에는 새 CNAME 이름·대상을, 내부 요청서에는 새 FQDN과 확인된 ALB VIP를 입력합니다. 3-32-3절에서 새 인증서를 만들고 `ACTIVE`를 확인합니다.
3. **프록시와 그룹 라우팅 반영** · 3-33-2절에서 새 인증서를 적용합니다. 공유 프록시가 함께 서비스하는 모든 호스트의 인증서를 `CERT_REFS`에 포함합니다. 승인된 `group.json`의 `domain`만 새 FQDN으로 바꾸고, 기존 `tasks`를 포함한 전체 그룹 JSON으로 [2차 배포 문서 7-2절](../03.sandbox_deploy/README.md#7-2-그룹-json-게시와-실행)을 다시 실행합니다. URL Map의 새 호스트 규칙과 그룹 백엔드 상태를 확인합니다.
4. **접속 재검증** · 사내 PC에서 운영 호스트의 DNS 응답과 HTTPS 인증서를 확인하고 로그인과 Notebook 실행을 검증합니다. 호스트를 바꿨다면 로그인 서버에 새 콜백 주소도 등록합니다.

전환 때문에 Shared VPC, GKE, 과제 프로젝트 또는 그룹을 새로 구축할 필요는 없습니다. 새 호스트의 **공개 CNAME 승인, 내부 A 레코드, 인증서, URL Map, 로그인**을 확인합니다. PoC용 인증서와 DNS 승인은 참조하는 프록시와 사용자 경로가 사라진 것을 확인한 뒤 정리합니다.

<a name="-33-regional-https-proxy"></a>

<a name="33-regional-https-proxy"></a>

### 3-33. Regional HTTPS Proxy

**실행 위치** `vm-dev-dlk-bizmodel-1` · **로그인 계정** 작업자 계정 · **가장 계정** `sa-l2comn-terraform`

공유 프록시와 URL Map을 조회해 호스트와 인증서 연결 상태를 확인합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud compute target-https-proxies describe https-proxy-alb-sbxtest01-shared \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='yaml(name,urlMap,sslCertificates)'

gcloud compute url-maps describe urlmap-alb-sbxtest01-shared \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='yaml(hostRules)'
```

**조회 결과 읽는 법**

| 명령 | 결과 | 뜻 · 다음 |
|---|---|---|
| 프록시 `describe` | `was not found` | 아직 없음 → **3-33-1 신규 생성** |
| 프록시 `describe` | 이름 · URL Map · 인증서 출력 | 이미 있음 → 인증서가 다르면 3-33-2 갱신, 같으면 3-34 로 |
| URL Map `describe` | `null` | URL Map 은 있고(3-29), 호스트 규칙이 아직 없음. **정상**입니다. 과제 경로 규칙(`/general/task01/*` 등)은 2차 과제 배포가 추가합니다 |
| URL Map `describe` | `was not found` | 3-29 를 먼저 실행 |

아래 `CERT_REFS` 는 `sbx.dlk.lguplus.co.kr` 인증서 하나를 연결합니다. **인증서 이름만 넣습니다**(`cert-sbx-managed`). `projects/…/certificates/…` 전체 경로를 넣으면 gcloud 가 앞에 경로를 한 번 더 붙여 `Invalid value for field 'resource.sslCertificates[0]'` 오류가 납니다. 공유 프록시가 다른 도메인도 서비스한다면 모든 도메인의 리전 Google 관리형 인증서를 `ACTIVE` 로 준비하고, 이름을 쉼표로 이어 붙입니다. 프록시 변경 시 전달한 목록 전체가 적용됩니다. [Google Cloud 인증서 연결 규칙](https://docs.cloud.google.com/load-balancing/docs/ssl-certificates#configuration_method_rules)

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 (저장소 루트) | 대상: 로컬 파일 · 변수 | 실행 계정: 불필요
cd ~/GCP_SBX_Test04   # 저장소 루트에서 실행 (상대 경로 사용)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export MANAGED_CERT="cert-sbx-managed"
export CERT_REFS="${MANAGED_CERT}"   # 이름만. 전체 경로를 넣으면 gcloud 가 경로를 한 번 더 붙여 Invalid value 오류
```

#### 3-33-1. 신규 프록시 생성

프록시 조회에서 `NOT_FOUND`가 확인되면 실행합니다. `Created [...]` 와 함께 `SSL_CERTIFICATES` 에 `cert-sbx-managed` 가 보이면 성공이며, **3-33-2 는 건너뛰고 3-34 로 갑니다.**

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export CERT_REFS="cert-sbx-managed"   # 이름만. gcloud 가 --project · --region 으로 전체 경로를 만듭니다
gcloud compute target-https-proxies create https-proxy-alb-sbxtest01-shared \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --url-map="projects/${SBX_GKE_PROJECT}/regions/${REGION}/urlMaps/urlmap-alb-sbxtest01-shared" \
  --certificate-manager-certificates="${CERT_REFS}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

#### 3-33-2. 기존 프록시 갱신 (해당할 때만)

> **3-33-1 로 방금 만들었다면 실행하지 않습니다.** 아래 경우에만 실행합니다.
> - 3-33-1 이 `already exists` 로 실패했고, 기존 프록시의 인증서가 `cert-sbx-managed` 와 다를 때
> - 나중에 새 도메인 인증서를 추가해 프록시의 인증서 목록을 바꿀 때 (3-32-4 운영 도메인 전환)

프록시가 이미 있으면 준비된 인증서 전체 목록으로 갱신합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export CERT_REFS="cert-sbx-managed"   # 이름만. gcloud 가 --project · --region 으로 전체 경로를 만듭니다
gcloud compute target-https-proxies update https-proxy-alb-sbxtest01-shared \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --certificate-manager-certificates="${CERT_REFS}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

프록시 조회를 다시 실행해 인증서 연결을 확인합니다. 3-34절에서 HTTPS Forwarding Rule을 확인한 뒤 사내 PC에서 그룹 URL에 접속합니다.

<a name="-34-내부-https-forwarding-rule"></a>

<a name="34-내부-https-forwarding-rule"></a>

<a name="3-34-내부-https-forwarding-rule"></a>

### 3-34. 내부 HTTPS Forwarding Rule

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 다른 프로젝트 자원: 호스트 서브넷 subnet-prod-hub-int-lake 사용 (선행: 2-2 · VPC 담당이 sa-l2comn-terraform 에 compute.networkUser 부여)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export NETWORK="edp-hub-shared-prod-01"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export ILB_VIP_SUBNET="subnet-prod-hub-int-lake"
gcloud compute forwarding-rules describe fr-alb-sbxtest01-shared-https --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --format=json --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
# 명시적 Not Found일 때만 생성합니다.
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | Shared VPC lguplus-edp-hub-prod-vpchost | 다른 프로젝트 자원: 호스트 서브넷 subnet-prod-hub-int-lake 사용 (선행: 2-2 · VPC 담당이 sa-l2comn-terraform 에 compute.networkUser 부여)
gcloud compute forwarding-rules create fr-alb-sbxtest01-shared-https --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --load-balancing-scheme=INTERNAL_MANAGED \
  --network="projects/${VPC_HOST_PROJECT}/global/networks/${NETWORK}" \
  --subnet="projects/${VPC_HOST_PROJECT}/regions/${REGION}/subnetworks/${ILB_VIP_SUBNET}" \
  --address=ip-alb-sbxtest01-shared --ports=443 --target-https-proxy=https-proxy-alb-sbxtest01-shared \
  --target-https-proxy-region="${REGION}" --allow-global-access --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"

```

### 3-35. (운영 해당 없음)

GitHub 트리거는 쓰지 않음. 저장소는 Secure Source Manager 로 옮김.

</details>


## 4. 과제 Pod 실행 준비

<details>
<summary>내용 펼치기 / 접기</summary>

과제 자동화([2차 문서](../03.sandbox_deploy/README.md))가 쓰는 공통 자원을 **한 번** 만듭니다. Helm 차트와 Hub·Proxy 이미지는 쓰지 않습니다. 과제 Pod 는 기존 과제 이미지를 그대로 실행합니다.

| 절 | 만드는 것 | 쓰는 곳 |
|---|---|---|
| 4-1 | Infrastructure Manager 실행 조건 | 5단계 모두, 특히 `50-workload` |
| 4-2 | StorageClass `sbx-static-pd` | 기존 디스크를 붙이는 정적 PV |
| 4-3 | 공용 TCP 헬스 체크 | 과제별 백엔드 서비스 |
| 4-4 | 방화벽 포트 확인 | ALB → Pod `8080-8089` |

### 4-1. Infrastructure Manager 실행 조건

과제의 Terraform 5단계가 모두 Infrastructure Manager 배포로 실행됩니다. **State 는 배포마다 Infrastructure Manager 가 보관**하므로 State 버킷은 만들지 않습니다.

| 배포 이름 | 단계 |
|---|---|
| `sbxtest01-<과제>-<해시>-group` | 05-group |
| `sbxtest01-<과제>-<해시>-project` | 10-project |
| `sbxtest01-<과제>-<해시>-project-iam` | 30-project-iam |
| `sbxtest01-<과제>-<해시>-data` | 40-data |
| `sbxtest01-<과제>-<해시>-workload` | 50-workload (모든 과제) |

`50-workload` 가 GKE 안의 자원을 만들기 때문에 아래 세 가지가 필요합니다.

| 조건 | 이유 | 확인 |
|---|---|---|
| Private Pool → `registry.terraform.io` · `releases.hashicorp.com` HTTPS | Kubernetes provider 는 Google 관리 provider 가 아니라 실행할 때 내려받습니다 | 아래 점검 빌드 |
| GKE DNS 엔드포인트 활성화 | Private Pool 의 Terraform · `kubectl` 이 접근 토큰으로 클러스터에 접속합니다 (`GKE_ENDPOINT_MODE: dns`) | 4-1-4 |
| `sa-l2comn-terraform` 의 `roles/container.admin` | Namespace · Pod · PV 생성 | 1-7절 |
| Private Pool → `cloudidentity.googleapis.com` (신규 과제만) | `05-group` 이 그룹을 만듭니다. 이 API 는 Restricted VIP 에서 지원되지 않으므로, Pool 이 Google API 를 Restricted VIP 로만 내보내면 실패합니다 | 첫 신규 과제 배포에서 확인. 실패하면 그룹은 수동 생성하고 `manage_group: false` 로 요청 |

#### 4-1-1. Pool 인터넷 송신 확인

레지스트리 점검(4-1-2)은 Pool 이 인터넷으로 나갈 수 있어야 성공함. 운영 Pool `pool-prod-dlk-l2comn-2` 는 `PUBLIC_EGRESS` 로 확인됨 (2026-12-09). L2 와 같이 쓰는 Pool 이므로 설정을 바꾸지 않고 확인만 함.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn (Pool, 조회) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
gcloud builds worker-pools describe pool-prod-dlk-l2comn-2 \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --format='value(state,privatePoolV1Config.networkConfig.egressOption,privatePoolV1Config.networkConfig.peeredNetworkIpRange,privatePoolV1Config.workerConfig.machineType)'
```

`RUNNING  PUBLIC_EGRESS  10.133.117.0/24  e2-medium` 이면 정상임. `NO_PUBLIC_EGRESS` 로 바뀌어 있으면 Pool 을 고치지 말고 L2 담당과 협의함.


#### 4-1-2. Private Pool → Terraform 레지스트리 점검

4-1-1 에서 송신이 허용된 것을 확인한 뒤 실행합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
# Private Pool 에서 Terraform 레지스트리에 닿는지 확인합니다.
cat > /tmp/check-registry.yaml <<YAML
steps:
- name: gcr.io/google.com/cloudsdktool/cloud-sdk:slim
  entrypoint: bash
  args: ["-c", "curl -sSf -o /dev/null -w '%{http_code}\\n' https://registry.terraform.io/v1/providers/hashicorp/kubernetes/versions"]
options:
  pool: {name: projects/${SBX_GKE_PROJECT}/locations/${REGION}/workerPools/pool-prod-dlk-l2comn-2}
  logging: CLOUD_LOGGING_ONLY
YAML
gcloud builds submit --no-source --config=/tmp/check-registry.yaml \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --service-account="projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}"
```

| 결과 | 조치 |
|---|---|
| `200` | 정상 → 다음 State 확인 |
| `curl: (28) Connection timed out` · `000` | Pool 송신이 막혀 있음 → 4-1-1 다시 확인 |
| 4-1-1 이 `PUBLIC_EGRESS` 인데도 시간 초과 | 네트워크 담당자에게 `registry.terraform.io` · `releases.hashicorp.com` HTTPS 송신 허용 요청 |


#### 4-1-3. 배포 빌드가 `Creating the deployment...` 에서 멈출 때 · Pool 동시 실행

과제 배포 빌드(바깥)는 Pool 작업자 1대를 잡은 채, 안쪽 Infrastructure Manager 빌드가 **같은 Pool 에서 작업자 1대를 더** 받기를 기다립니다. 두 번째 작업자가 뜨지 못하면 안쪽 빌드가 `QUEUED` 로 남고 바깥 빌드는 `WORKING` 으로 1시간 넘게 멈춥니다.

```mermaid
flowchart LR
    O["바깥 빌드 WORKING<br/>terraform 단계<br/>Creating the deployment..."] -->|"작업자 #1 사용 중"| P["pool-prod-dlk-l2comn-2"]
    I["안쪽 IM 빌드 QUEUED"] -->|"작업자 #2 필요"| P
    P -->|"동시 vCPU 할당량 초과<br/>4 vCPU × 2 > 할당량"| X["#2 못 뜸 → 서로 기다림"]
```

① 상태 · 할당량 확인

```bash
# 실행 위치: 해당 담당의 터미널 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 해당 담당 관리자의 로그인 계정
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export POOL_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
gcloud builds worker-pools describe pool-prod-dlk-l2comn-2 --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${POOL_ADMIN_ACCOUNT}" \
  --format='value(state,privatePoolV1Config.workerConfig.machineType,privatePoolV1Config.networkConfig.egressOption)'
gcloud builds list --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${POOL_ADMIN_ACCOUNT}" \
  --filter="status=(QUEUED OR WORKING)" --format='table(id,status,createTime)'
gcloud alpha services quota list --service=cloudbuild.googleapis.com --consumer="projects/${SBX_GKE_PROJECT}" \
  --account="${POOL_ADMIN_ACCOUNT}" --format=json | grep -i -B2 -A12 'pool' | grep -i 'metric\|displayName\|effectiveLimit' | head -20
```

② 멈춘 빌드 취소 → 작업자를 2 vCPU 로 변경

```bash
# 실행 위치: 해당 담당의 터미널 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 해당 담당 관리자의 로그인 계정
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export POOL_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
for B in $(gcloud builds list --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${POOL_ADMIN_ACCOUNT}" \
  --filter="status=(QUEUED OR WORKING)" --format='value(id)'); do
  gcloud builds cancel "${B}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${POOL_ADMIN_ACCOUNT}"
done
gcloud builds worker-pools update pool-prod-dlk-l2comn-2 --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --worker-machine-type=e2-standard-2 --account="${POOL_ADMIN_ACCOUNT}"
gcloud builds worker-pools describe pool-prod-dlk-l2comn-2 --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${POOL_ADMIN_ACCOUNT}" --format='value(state,privatePoolV1Config.workerConfig.machineType)'
```

`gcp-prod-dlk-l2comn` 확인값: `Concurrent Private Pool Build CPUs` = **4** → `e2-standard-4` 는 1대만 떠서 교착, `e2-standard-2` 는 2대(4 vCPU)가 떠서 정상. `RUNNING  e2-standard-2` 이면 2차 문서의 요청을 **번호를 올려** 다시 게시합니다. 취소된 Infrastructure Manager 배포는 다음 실행에서 이어서 적용됩니다. 2 vCPU 로도 멈추면 ① 의 할당량 값을 보고 콘솔 **IAM 및 관리자 → 할당량**에서 Cloud Build Private Pool 동시 vCPU 증설을 요청합니다.

#### 4-1-4. 컨트롤 플레인 접속 방식

플랫폼은 두 곳에서 클러스터에 접속함.

| 접속하는 곳 | 하는 일 | 사설 IP | DNS 엔드포인트 |
|---|---|---|---|
| Cloud Build (Pool `10.133.117.0/24`) | Terraform 적용 · ALB 정리 | 구현 (가능). `GKE_ENDPOINT_MODE: internal` | 구현 (가능). `GKE_ENDPOINT_MODE: dns` |
| Cloud Run Provisioner | 시작 · 종료 바로 적용, 자원 현황 조회 | 미구현 (가능). 코드 수정 + 커넥터 + 나가는 방화벽 규칙 | 구현 (가능) |

운영 기준은 사설 IP 접속임 (기존 클러스터의 DNS 엔드포인트는 사용자 접속이 꺼져 있음). 새 클러스터에만 DNS 엔드포인트를 켜려면 보안 승인이 필요함.

| 결정 | 설정 | 해야 할 일 |
|---|---|---|
| DNS 엔드포인트 승인 | `GKE_ENDPOINT_MODE: dns` | 아래 명령으로 새 클러스터에만 켬. 코드 수정 없음 |
| 사설 IP 만 | `GKE_ENDPOINT_MODE: internal` | Provisioner 의 사설 IP 접속 구현, 방화벽 2-3-2 의 5번. 구현 전에는 `DIRECT_RUNTIME_UPDATES: "false"` 로 두어 시작 · 종료도 빌드로 처리 |

DNS 엔드포인트는 IP 로 열리는 문이 아니며, 주소를 알아도 IAM 권한이 없으면 접속이 거부됨. 사설 IP 엔드포인트는 그대로 유지되어 QueryPie 접속에는 영향이 없음.

```bash
# 승인된 경우에만 실행
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gkea-prod-l2comn-notebook-1 | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export MAIN_CLUSTER="gkea-prod-l2comn-notebook-1"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud container clusters update "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --enable-dns-access --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
gcloud container clusters describe "${MAIN_CLUSTER}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --format="yaml(controlPlaneEndpointsConfig.dnsEndpointConfig)"
```


### 4-2. 정적 PV 용 StorageClass

기존 VM 의 data 디스크를 붙일 때 PV 와 PVC 가 같이 쓰는 클래스입니다. 새 디스크를 만들지 않도록 PV 를 이름으로 지정해 붙이며, 이 클래스는 **확장 허용과 보존 정책**을 위해 둡니다.

#### 4-2-0. 클러스터 접속 (kubectl 을 쓰는 4절 모든 블록의 전제)

운영에서 kubectl 은 QueryPie 터미널에서 실행함. QueryPie 는 kubectl 한 줄 명령만 받으며 스크립트와 변수를 쓸 수 없음. 그래서 이 절의 kubectl 블록은 변수를 값으로 풀어 한 줄씩 입력하고, 파일을 적용하는 명령(`kubectl apply -f`)은 QueryPie 가 허용하는 방식(파일 등록 또는 담당자 적용)으로 처리함. QueryPie 대역 `172.31.87.160/28` 에서 컨트롤 플레인 사설 IP 로 접속하며, 새 클러스터를 QueryPie 에 등록하는 작업이 먼저 필요함.

```bash
# 실행 위치: QueryPie 터미널 | 대상: gkea-prod-l2comn-notebook-1 (조회) | 실행 계정: 현재 접속 계정
kubectl get nodes
kubectl get storageclass
```

#### 4-2-1. StorageClass 생성

정적 PV 용 StorageClass `sbx-static-pd` 를 한 번 만듦. 내용은 아래와 같음.

```yaml
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: sbx-static-pd
provisioner: pd.csi.storage.gke.io
reclaimPolicy: Retain
allowVolumeExpansion: true
volumeBindingMode: WaitForFirstConsumer
```

QueryPie 는 한 줄 명령만 받아 이 내용을 그대로 붙여 넣을 수 없음. 둘 중 하나로 적용함.

| 방법 | 내용 |
|---|---|
| A. QueryPie 의 파일 적용 기능 | QueryPie 가 매니페스트 적용을 지원하면 위 내용을 등록해 적용 |
| B. Cloud Build 로 한 번 적용 | 아래 블록. Pool 에서 사설 IP 로 클러스터에 접속해 적용 (운영에서 아직 실행해 보지 않은 명령) |

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: 클러스터 gkea-prod-l2comn-notebook-1 | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform | 워크로드 실행: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export MAIN_CLUSTER="gkea-prod-l2comn-notebook-1"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export WORKER_POOL="projects/${SBX_GKE_PROJECT}/locations/${REGION}/workerPools/pool-prod-dlk-l2comn-2"
export BUILD_CONFIG="$(mktemp --suffix=.yaml)"
cat > "${BUILD_CONFIG}" <<YAML
steps:
- name: gcr.io/google.com/cloudsdktool/cloud-sdk:slim
  entrypoint: bash
  args:
  - -c
  - |
    set -e
    apt-get install -y -qq kubectl google-cloud-cli-gke-gcloud-auth-plugin >/dev/null
    gcloud container clusters get-credentials ${MAIN_CLUSTER} --project=${SBX_GKE_PROJECT} --region=${REGION} --internal-ip
    printf '%s\n' 'apiVersion: storage.k8s.io/v1' 'kind: StorageClass' 'metadata:' '  name: sbx-static-pd' 'provisioner: pd.csi.storage.gke.io' 'reclaimPolicy: Retain' 'allowVolumeExpansion: true' 'volumeBindingMode: WaitForFirstConsumer' | kubectl apply -f -
    kubectl get storageclass sbx-static-pd standard-rwo
serviceAccount: projects/${SBX_GKE_PROJECT}/serviceAccounts/${TF_MANAGER}
options:
  logging: CLOUD_LOGGING_ONLY
  pool:
    name: ${WORKER_POOL}
YAML
gcloud builds submit --no-source --config="${BUILD_CONFIG}" --project="${SBX_GKE_PROJECT}" --region="${REGION}" \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

적용 후 QueryPie 에서 확인함.

```bash
# 실행 위치: QueryPie 터미널 | 대상: gkea-prod-l2comn-notebook-1 (조회) | 실행 계정: 현재 접속 계정
kubectl get storageclass sbx-static-pd standard-rwo
```


### 4-3. 공용 TCP 헬스 체크

과제마다 Hub 포트가 다를 수 있어 `--use-serving-port` 로 하나를 같이 씁니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud compute health-checks create tcp hc-sbxtest01-jupyter-tcp \
  --project="${SBX_GKE_PROJECT}" --region="${REGION}" --use-serving-port \
  --check-interval=10s --timeout=5s \
  --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}"
```

### 4-4. 방화벽 포트 확인

과제 Pod 의 Hub 포트는 요청 규격상 `8080 ~ 8089` 임. 2-3-2 의 들어오는 규칙 1 · 2번이 새 클러스터 노드 태그로 `tcp:8080-8089` 를 허용해야 함. 호스트 프로젝트의 규칙이라 작업 그룹은 조회 · 변경할 수 없으므로 VPC 담당에게 적용 결과를 확인받음.

| 확인 항목 | 기대값 |
|---|---|
| 대상 | 노드 태그 `gke-gkea-prod-l2comn-notebook-1-<난수>-node` |
| 출발지 | `10.131.9.0/24`, `35.191.0.0/16`, `130.211.0.0/22` |
| 포트 | `tcp:8080-8089` |

규칙이 빠지면 ALB 가 `unconditional drop overload` 또는 `no healthy upstream` 을 돌려줌. Pod 에서 나가는 방향(Okta, 포탈 구성원 조회 API, 과제별 DB)은 2-3-2 의 나가는 규칙으로 따로 엶.

</details>


## 5. 규격 2.1 기능 준비 (직접 적용 · 이미지 빌드 · GPU VM · 포탈)

Test04 에서 추가된 기능에 필요한 권한입니다. 3장·4장까지 끝난 환경에서 한 번 실행합니다. 5-1 ~ 5-3 은 포탈과 일괄 시작·종료를 쓰려면 필요하고, 5-4 는 GPU VM 을 쓸 때만 필요합니다.

| 번호 | 대상 계정 | 권한 | 쓰이는 기능 |
|---|---|---|---|
| 5-1 | `sa-l2comn-notebook-node` | GKE 프로젝트 `roles/container.developer` | 시작·종료를 Cloud Build 없이 GKE 에 바로 적용, 자원 현황 조회 |
| 5-2 | `sa-l2comn-notebook-node` | 번들 버킷 `roles/storage.objectUser` | 과제 문서(`tasks/<과제>/applied-request.json`) 갱신, 직접 적용 결과 저장 |
| 5-3 | `sa-l2comn-notebook-node` | Artifact Registry `roles/artifactregistry.reader` | 이미지 목록 조회(`GET /images`) |
| 5-4 | `sa-l2comn-notebook-node` · `sa-l2comn-terraform` | Compute 권한, 서브넷 사용 권한 | GPU VM 생성·시작·종료 |
| 5-6 | `sa-l2comn-terraform` | PyPI 원격 저장소 `roles/artifactregistry.admin` | 과제 Pod 의 pip 패키지 설치 (인터넷 없이) |
| 5-7 | `sa-l2comn-notebook-node` · GKE 노드 계정 | 이미지 프로젝트 `roles/artifactregistry.reader` | 포탈의 저장소 선택 (`GET /image-repositories`), 빌드 저장소 밖 이미지(예: 이전 과제 이미지) 받기 |
| 5-8 | `sa-l2comn-notebook-node` | GKE 프로젝트 `roles/compute.viewer` | ALB 경로 대조(`GET /alb/check`), 사전 점검의 이전 디스크 확인 |
| 5-9 | — | — | 완료 알림. 운영 1차에서는 쓰지 않음 |
| 5-10 | — (설정) | Private Pool vCPU 할당량 · Pool 주소 범위 | 동시 배포 수 (`MAX_PARALLEL_DEPLOYMENTS`) |
| 5-11 | `sa-l2comn-terraform` | GKE 프로젝트 `roles/compute.storageAdmin` | 종료·보관 · 삭제 전 데이터 디스크 스냅샷 |
| 5-12 | — (설정) | 저장소 `ar-dlk-sbx-images` 정리 정책 | 릴리스마다 쌓이는 플랫폼 이미지 정리 (Pod 이미지는 건드리지 않음) |
| 5-13 | — (할당량) | GPU 모델별 리전 할당량 · `GKE_GPU_TYPES` | GKE Pod GPU (`workload.gpu`) 선택 · 장착 · 교체 · 제거 |
| 5-14 | — | Secure Source Manager | 과제 Git 저장소. 플랫폼 연동은 미구현 (가능) |
| 5-15 | — | 위임(DWD) | 위임 동작 첫 확인 (시험 과제 1개) |

### 5-1. Provisioner 의 GKE 권한 — 시작·종료 직접 적용

`sa-l2comn-notebook-node` 가 GKE DNS 엔드포인트로 Deployment 의 replicas 를 바꿉니다. 이 권한이 없으면 시작·종료 요청은 실패하지 않고 예전처럼 Cloud Build 로 처리됩니다(느림). 일괄 시작·종료(`action=SCALE`)는 이 권한이 있어야만 동작합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/container.developer --condition=None --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
```

### 5-2. Provisioner 의 번들 버킷 쓰기 권한

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud storage buckets add-iam-policy-binding "gs://${SBX_GKE_PROJECT}-sbxtest01-bundles" \
  --member="serviceAccount:${SBX_MANAGER}" --role=roles/storage.objectUser --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
```

### 5-3. Provisioner 의 이미지 목록 조회 권한

이미지 저장소가 있는 프로젝트(`gcp-prod-edp-edge`)에 부여합니다. 이 프로젝트의 IAM 을 바꿀 수 있는 계정으로 실행합니다.

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export AR_PROJECT="gcp-prod-edp-edge"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud artifacts repositories add-iam-policy-binding ar-dlk-sbx-images --project="${AR_PROJECT}" \
  --location="${REGION}" --member="serviceAccount:${SBX_MANAGER}" --role=roles/artifactregistry.reader \
  --account="${VPC_ADMIN_ACCOUNT}"
```

이미지 빌드(`action=BUILD_IMAGE`)는 `sa-l2comn-terraform` 가 Private Pool `pool-prod-dlk-l2comn-2` 에서 실행하고 같은 저장소에 올립니다. 릴리스 게시가 이미 같은 계정으로 이 저장소에 올리고 있으므로 추가 권한은 없습니다.

### 5-7. 다른 이미지 저장소 보기 · 받기 (이전 과제 이미지 등)

5-3 은 빌드 저장소 하나에만 읽기 권한을 줌. 포탈에서 프로젝트의 **모든 Docker 저장소**를 고르고(`GET /image-repositories`), 그 저장소의 이미지를 과제에 쓰려면(예: `cloud-run-source-deploy/base-notebook`) 프로젝트 단위 읽기 권한이 필요함.

| 받는 계정 | 이유 |
|---|---|
| `sa-l2comn-notebook-node` (Provisioner) | 저장소 목록 · 이미지 목록 조회 |
| `sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com` (GKE Autopilot 노드) | 그 저장소의 이미지 받기 (Pod 실행) |

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export AR_PROJECT="gcp-prod-edp-edge"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export GKE_NODE_SA="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
for MEMBER_SA in "${SBX_MANAGER}" "${GKE_NODE_SA}"; do
  gcloud projects add-iam-policy-binding "${AR_PROJECT}" --member="serviceAccount:${MEMBER_SA}" \
    --role=roles/artifactregistry.reader --condition=None --account="${VPC_ADMIN_ACCOUNT}" --format="value(etag)"
done
```

| 확인 | 정상 |
|---|---|
| 포탈 이미지 화면의 "이미지 저장소" 목록 | `ar-dlk-sbx-images (빌드 저장소)` 외에 `cloud-run-source-deploy` 등이 보임 |
| 권한이 없을 때 | 목록 옆에 `일부 프로젝트 목록 조회 실패: gcp-prod-edp-edge: HTTP 403` |

허용 범위는 Provisioner 환경 값 `IMAGE_REGISTRY_PREFIXES`(현재 `asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge/`) 안의 저장소로 제한됨. 다른 프로젝트 저장소를 쓰려면 이 값에 접두사를 추가하고 같은 권한을 그 프로젝트에 부여함.

### 5-4. GPU VM 준비 (GPU VM 을 쓸 때만)

> 이 절은 실제 환경에서 실행해 보지 않았습니다. GPU 할당량과 과제 서비스 계정의 프로젝트 간 사용 허용 여부에 따라 추가 조치가 필요할 수 있습니다.

1. GPU 할당량을 신청합니다: 전역 `GPUs (all regions)` 와 리전 `asia-northeast3` 의 모델별 할당량.
2. VM 을 붙일 서브넷을 정하고 `provisioner-env.yaml` 의 `GPU_VM_SUBNETWORK` 에 self link 를 넣은 뒤 릴리스를 게시합니다. 비어 있으면 GPU VM 요청은 거절됩니다.
3. 아래 권한을 부여합니다.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
# sa-l2comn-terraform: VM · 디스크 생성 (60-gpu-vm 단계)
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/compute.instanceAdmin.v1 --condition=None --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
# sa-l2comn-notebook-node: VM 시작 · 종료 · 상태 조회
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/compute.instanceAdmin.v1 --condition=None --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}"
```

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → lguplus-edp-hub-prod-vpchost 환경에서 VPC 담당 실행 · 결과 회신
# 실행 위치: lguplus-edp-hub-prod-vpchost 환경 (VPC 담당 터미널 · Cloud Shell · 콘솔) | 대상: lguplus-edp-hub-prod-vpchost | 실행 계정: VPC 담당 관리자 계정 (호스트 프로젝트 compute.networkAdmin 이상)
export VPC_HOST_PROJECT="lguplus-edp-hub-prod-vpchost"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export GPU_VM_SUBNET="subnet-prod-edp-admin-an3"
# sa-l2comn-terraform 가 이 서브넷에 VM 을 붙일 수 있게 한다. 서브넷 이름은 환경에 맞게 바꾼다.
gcloud compute networks subnets add-iam-policy-binding "${GPU_VM_SUBNET}" --project="${VPC_HOST_PROJECT}" \
  --region="${REGION}" --member="serviceAccount:${TF_MANAGER}" --role=roles/compute.networkUser \
  --account="${VPC_ADMIN_ACCOUNT}"
```

VM 은 과제 서비스 계정(`identity.jupyter_gsa.email`)으로 실행됩니다. 이 계정은 과제 프로젝트에 있고 VM 은 GKE 프로젝트에 만들어지므로, `sa-l2comn-terraform` 에게 그 계정의 `roles/iam.serviceAccountUser` 가 있어야 하고 조직 정책이 프로젝트 간 서비스 계정 사용을 막지 않아야 합니다.

### 5-6. pip 패키지 저장소 (Artifact Registry PyPI 원격 저장소)

GKE 의 과제 Pod 는 인터넷(pypi.org)에 나가지 못함. 대신 Google 이 pypi.org 를 대신 받아 주는 Artifact Registry 원격 저장소를 만들고, Pod 는 Private Google Access 경로로 이 저장소에서 설치함.

| 항목 | 값 |
|---|---|
| 저장소 | `ar-sbxtest01-pypi` (프로젝트 `gcp-prod-edp-edge`, `asia-northeast3`) |
| 설치 주소 | `https://asia-northeast3-python.pkg.dev/gcp-prod-edp-edge/ar-sbxtest01-pypi/simple/` |
| 읽기 권한 | 과제마다 `50-workload` 가 과제 서비스 계정에 `roles/artifactregistry.reader` 를 부여 |
| 인증 | 설치용 컨테이너가 과제 서비스 계정 토큰을 받아 pip 에 넘김 |
| 설정 | `provisioner-env.yaml` 의 `PIP_REPOSITORY` (이미 들어 있음, 릴리스 게시로 반영) |

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export AR_PROJECT="gcp-prod-edp-edge"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export PIP_REPO="ar-sbxtest01-pypi"
gcloud artifacts repositories create "${PIP_REPO}" --project="${AR_PROJECT}" --location="${REGION}" \
  --repository-format=python --mode=remote-repository --remote-python-repo=PYPI \
  --description="PyPI proxy for Sandbox task Pods" --account="${VPC_ADMIN_ACCOUNT}"
# sa-l2comn-terraform 가 과제마다 읽기 권한을 붙일 수 있게 함 (이 저장소에만)
gcloud artifacts repositories add-iam-policy-binding "${PIP_REPO}" --project="${AR_PROJECT}" --location="${REGION}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/artifactregistry.admin --account="${VPC_ADMIN_ACCOUNT}" \
  --format="value(etag)"
```

확인함.

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge (읽기 전용) | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
export AR_PROJECT="gcp-prod-edp-edge"
export REGION="asia-northeast3"
export VPC_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export PIP_REPO="ar-sbxtest01-pypi"
gcloud artifacts repositories describe "${PIP_REPO}" --project="${AR_PROJECT}" --location="${REGION}" \
  --account="${VPC_ADMIN_ACCOUNT}" --format="value(format,mode)"
```

| 정상 출력 | 실패 시 |
|---|---|
| `PYTHON  REMOTE_REPOSITORY` | `already exists` 는 이미 만든 것이므로 그대로 진행 |

> 운영(폐쇄망)에서 Artifact Registry 원격 저장소가 pypi.org 를 받는 것도 허용되지 않으면, 사내 PyPI 미러 주소를 요청 JSON 의 `workload.packages.index_url` 에 넣거나 `PIP_REPOSITORY` 를 비움. 같은 설치 기능이 그 주소를 씀.

### 5-8. Provisioner 의 Compute 조회 권한 — ALB 경로 대조 · 사전 점검

`GET /alb/check` 는 공유 URL 맵 · 백엔드 서비스 · NEG 상태를 읽고, 사전 점검은 이전 과제 디스크가 VM 에 붙어 있는지 읽음. 둘 다 읽기만 함.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원) | 가장: sa-l2comn-terraform
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
export SBX_MANAGER="sa-l2comn-notebook-node@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${SBX_MANAGER}" \
  --role=roles/compute.viewer --condition=None --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${TF_MANAGER}" --format="value(etag)"
```

사전 점검의 나머지 항목은 권한이 없으면 **거절하지 않고 경고(warnings)** 로 돌려줌. 운영에서 경고 대신 확인까지 하려면 아래를 추가로 부여함 (선택).

| 점검 | 필요한 권한 | 없을 때 |
|---|---|---|
| 프로젝트 ID 중복 | 과제 프로젝트 폴더의 `roles/browser` | 경고 `existence not confirmed` |
| 그룹 이미 있음 | 운영에서는 Workspace 역할을 받지 않음. 위임 구현 후 위임 토큰으로 확인 (1-13-4) | 확인 안 함 |
| 이미지 pull 권한 (노드) | 이미지 프로젝트 `roles/iam.securityReviewer` (IAM 정책 읽기) | 확인 안 함 |

### 5-9. 완료 알림 토픽 (운영 1차에서는 쓰지 않음)

포탈은 `GET /requests/<요청번호>` 조회 방식으로 결과를 받음. Pub/Sub 토픽은 만들지 않으며 `NOTIFY_TOPIC` 은 비워 둠.

### 5-10. 동시 배포 수 — Pool 을 L2 와 같이 씀 (설정만)

코드는 한 과제에 한 번에 하나의 배포만 실행하고, 전체 동시 배포는 `MAX_PARALLEL_DEPLOYMENTS` 까지만 시작함. 넘치는 요청은 대기열에 들어감.

운영 Pool `pool-prod-dlk-l2comn-2` 는 L2 빌드와 같이 쓰므로 **지우거나 다시 만들지 않음.** 대역이 `10.133.117.0/24` 라 주소는 충분하고, 제약은 프로젝트의 Cloud Build 동시 CPU 할당량임.

| 항목 | 값 | 비고 |
|---|---|---|
| Pool 작업자 | e2-medium (2 vCPU) · 디스크 100GB | 변경하지 않음 |
| 과제 1개 배포 | 작업자 2대 (4 vCPU) | |
| `MAX_PARALLEL_DEPLOYMENTS` 시작값 | `"1"` | L2 빌드와 겹치는 정도를 보고 올림 |
| 이관 목표 (하루 10과제) | `"3"` 이상 권장 | 할당량 `Concurrent Private Pool Build CPUs` 가 L2 사용분 + 12 이상이어야 함 |

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn 의 Cloud Build 실행 현황 (조회) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
gcloud builds list --project="${SBX_GKE_PROJECT}" --region="${REGION}" --account="${ADMIN_ACCOUNT}" \
  --ongoing --format="table(id,status,createTime,options.pool.name.basename())"
```

값을 올릴 때는 `03.sandbox_deploy/03.1.request/provisioner-env.yaml` 의 `MAX_PARALLEL_DEPLOYMENTS` 만 바꿔 릴리스함.


### 5-11. sa-l2comn-terraform 의 스냅샷 권한 — 종료·보관 · 삭제

`ARCHIVE` · `DELETE` 빌드(sa-l2comn-terraform)가 데이터 디스크 스냅샷을 만듦. URL 맵 · 백엔드 변경(1-7 `roles/compute.loadBalancerAdmin`), Deployment 삭제(1-7 `roles/container.admin`), Infrastructure Manager 배포 해제(기존 배포 권한)는 이미 있음.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 | 대상: gcp-prod-dlk-l2comn | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export TF_MANAGER="sa-l2comn-terraform@gcp-prod-dlk-l2comn.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "${SBX_GKE_PROJECT}" --member="serviceAccount:${TF_MANAGER}" \
  --role=roles/compute.storageAdmin --condition=None --account="${ADMIN_ACCOUNT}" --format="value(etag)"
# 확인: 스냅샷 목록 (보관 후)
gcloud compute snapshots list --project="${SBX_GKE_PROJECT}" --filter="labels.sandbox-task:*" \
  --format="table(name,sourceDisk.basename(),labels.sandbox-task,creationTimestamp)" --account="${ADMIN_ACCOUNT}"
```

### 5-12. 플랫폼 이미지 정리 정책 — 저장소 `ar-dlk-sbx-images`

저장소에는 두 종류가 섞여 있음. 포탈 이미지 화면과 `GET /images` 는 플랫폼 이미지를 기본으로 숨기고, 과제가 쓰는 이미지에 "사용 과제"를 표시함.

| 구분 | 이름 | 생기는 때 | 정리 |
|---|---|---|---|
| 플랫폼 | `sbxtest01-automation-runner` · `run-sbxtest01-provisioner` | 릴리스마다 1개씩 (`git-…` 태그 + `latest`) | 아래 정책: 최근 10개는 보존, 그보다 오래되고 30일 지난 것 삭제 |
| Pod | `sbx-user-…` (이미지 생성) · `sbxtest01-jupyter-test` 등 | 이미지 생성 요청 · 손으로 올린 것 | 정책 대상 아님 (과제가 쓰는 이미지가 지워지면 Pod 가 뜨지 못함) |

최근 10개를 남기는 이유: 예전 릴리스로 만든 요청을 RETRY 하면 그 릴리스의 실행기 이미지를 씀. 정책 파일: `02.infra-setup/policies/ar-dlk-sbx-images-cleanup.json`.

```bash
# ※ 다른 프로젝트 작업 · vm-dev-dlk-bizmodel-1 사용 안 함 → gcp-prod-edp-edge 환경에서 edge 담당 실행 · 결과 회신
# 실행 위치: gcp-prod-edp-edge 환경 (edge 담당 터미널 · Cloud Shell · 콘솔) | 대상: gcp-prod-edp-edge · ar-dlk-sbx-images | 실행 계정: edge 담당 관리자 계정 (gcp-prod-edp-edge 의 roles/artifactregistry.admin 이상)
cd ~/GCP_SBX_Test04
export AR_PROJECT="gcp-prod-edp-edge"
export AR_LOCATION="asia-northeast3"
export AR_REPOSITORY="ar-dlk-sbx-images"
export AR_ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
# ① 지금 쌓인 양 (이미지 이름별 버전 수)
gcloud artifacts docker images list "${AR_LOCATION}-docker.pkg.dev/${AR_PROJECT}/${AR_REPOSITORY}" \
  --account="${AR_ADMIN_ACCOUNT}" --format="value(package)" | sed 's#.*/##' | sort | uniq -c | sort -rn
# ② 정책을 시험 모드로 적용 (지우지 않고 지울 대상만 기록)
gcloud artifacts repositories set-cleanup-policies "${AR_REPOSITORY}" --project="${AR_PROJECT}" \
  --location="${AR_LOCATION}" --policy=02.infra-setup/policies/ar-dlk-sbx-images-cleanup.json \
  --dry-run --account="${AR_ADMIN_ACCOUNT}"
# ③ 하루 뒤 결과가 맞으면 실제 적용 (--no-dry-run). 정리는 하루 1번 정도 자동 실행됨
gcloud artifacts repositories set-cleanup-policies "${AR_REPOSITORY}" --project="${AR_PROJECT}" \
  --location="${AR_LOCATION}" --policy=02.infra-setup/policies/ar-dlk-sbx-images-cleanup.json \
  --no-dry-run --account="${AR_ADMIN_ACCOUNT}"
```

시험 모드 결과는 Cloud Logging 의 Artifact Registry 정리 로그(`artifactregistry.googleapis.com` · cleanup)에 남음.


### 5-13. GKE Pod GPU — 선택 목록 · 할당량 (설정만)

일반 과제는 `Balanced` 노드에, GPU 를 고른 과제는 GPU 노드에 뜸 (요청 JSON 의 `workload.gpu` 유무로 구분 · Terraform 변경 없음). 포탈 과제 신청 · 변경 화면에서 GPU 모델과 개수를 고르고, 같은 화면에서 제거 · 다른 모델로 교체함.

| GPU (`workload.gpu.type`) | 서울 존 | Pod 당 개수 | 머신 | 기본 설정 |
|---|---|---|---|---|
| `nvidia-l4` (24GB) | a · b | 1 · 2 · 4 · 8 | G2 | 선택 가능 |
| `nvidia-tesla-t4` (16GB) | b · c | 1 · 2 · 4 | N1 + T4 | 선택 가능 |
| `nvidia-tesla-a100` (40GB) | b | 1 · 2 · 4 · 8 · 16 | A2 Standard | 선택 가능 |
| `nvidia-h100-80gb` (80GB) | c | 1 · 2 · 4 · 8 | A3 High | 미사용 (예약 · 할당량 협의 후 `GKE_GPU_TYPES` 에 추가) |

| 항목 | 위치 | 내용 |
|---|---|---|
| 선택 가능 모델 | `provisioner-env.yaml` 의 `GKE_GPU_TYPES` | 쉼표 구분 · 비우면 GPU Pod 요청 거절 · 바꾼 뒤 릴리스 |
| 모델별 존 · 개수 · 참고 가격 | `03.1.request/gpu-catalog.json` | 포탈 가격표의 원본 (`GET /gpus`) · 가격은 참고가이므로 운영 전 서울 가격으로 갱신 · 바꾼 뒤 릴리스 |
| 존 제약 | Provisioner · 포탈 검사 | 데이터 디스크는 한 존에 있음 → 그 존에서 제공되는 GPU 만 가능. GPU 과제는 디스크를 b 존에 두면 L4 · T4 · A100 을 오갈 수 있음 |
| 과금 | — | GPU Pod 는 노드 단위 과금 · 종료(실행 해제)해야 비용이 멈춤 |
| 서브넷 | 2-3-1 | GPU 노드도 노드마다 Pod IP `/26` 사용 (표의 L4 노드 수에 포함) |

GPU 는 모델별 리전 할당량과 전체 할당량(`GPUS_ALL_REGIONS`)이 모두 있어야 노드가 생김. 아래로 지금 값을 확인하고, 부족하면 콘솔 "IAM 및 관리자 → 할당량" 에서 증가를 요청함.

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 · ~/GCP_SBX_Test04 | 대상: gcp-prod-dlk-l2comn 할당량 (읽기 전용) | 실행 계정: 현재 로그인 계정 (작업 그룹 구성원)
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export REGION="asia-northeast3"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
# ① 리전 할당량 (모델별 · limit 이 0 이면 그 GPU 는 뜨지 않음) · describe 는 --filter 를 받지 않아 JSON 을 걸러 씀
gcloud compute regions describe "${REGION}" --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --format=json \
  | python3 -c 'import json,sys; [print(q["metric"].ljust(28), "limit=%g" % q["limit"], "usage=%g" % q["usage"]) for q in json.load(sys.stdin)["quotas"] if q["metric"].startswith("NVIDIA_") and q["metric"].endswith("_GPUS")]'
# ② 전체 할당량 (모든 리전의 GPU 합)
gcloud compute project-info describe --project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" --format=json \
  | python3 -c 'import json,sys; [print(q["metric"].ljust(28), "limit=%g" % q["limit"], "usage=%g" % q["usage"]) for q in json.load(sys.stdin)["quotas"] if q["metric"]=="GPUS_ALL_REGIONS"]'
```

| 결과 | 조치 |
|---|---|
| 쓰려는 모델의 limit ≥ 필요한 장수 · `GPUS_ALL_REGIONS` ≥ 합계 | 그대로 사용 |
| limit 0 또는 부족 | 할당량 증가 요청 (운영 100% 기준 L4 10장) |
| 요청은 SUCCEEDED 인데 Pod 가 `Pending` | 할당량 또는 그 존의 재고 부족 → `kubectl describe pod` 의 이벤트 확인 · 다른 모델로 교체하거나 GPU 제거 |

증가 요청 (명령). 처음 실행하면 `gcp-prod-dlk-l2comn` 에 Cloud Quotas API 를 켤지 물음 → `y`. `--billing-project` 를 빼면 요청 횟수가 admin 계정의 기본 프로젝트에서 차감되어, 하루 요청 한도를 넘으면 `429 Quota Increase Requests per day` 오류가 남 (한국 시각 오후 5시경 초기화).

```bash
# 실행 위치: vm-dev-dlk-bizmodel-1 · ~/GCP_SBX_Test04 | 대상: gcp-prod-dlk-l2comn 할당량 증가 요청 (GPUS_ALL_REGIONS → 1) | 실행 계정: 해당 담당 관리자의 로그인 계정
export SBX_GKE_PROJECT="gcp-prod-dlk-l2comn"
export ADMIN_ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
export REQUEST_EMAIL="$(gcloud config get-value account 2>/dev/null)"
gcloud beta quotas preferences create --account="${ADMIN_ACCOUNT}" \
  --project="${SBX_GKE_PROJECT}" --billing-project="${SBX_GKE_PROJECT}" --service=compute.googleapis.com \
  --quota-id=GPUS-ALL-REGIONS-per-project --preferred-value=1 \
  --preference-id=sbx-gpus-all-regions-1 --email="${REQUEST_EMAIL}" \
  --justification="Sandbox GKE Autopilot L4 GPU Pod test (1 GPU, short test)"
# 진행 상태: GRANTED_VALUE 가 1 이고 RECONCILING False 면 승인
gcloud beta quotas preferences list --project="${SBX_GKE_PROJECT}" --billing-project="${SBX_GKE_PROJECT}" --account="${ADMIN_ACCOUNT}" \
  --format="table(quotaId, quotaConfig.preferredValue, quotaConfig.grantedValue, reconciling)"
```

| 결과 | 뜻 |
|---|---|
| `1  0  True` | 검토 중 (메일 대기) |
| `1  1  False` | 승인 → 위 할당량 확인에서 `GPUS_ALL_REGIONS limit=1` 확인 |
| `1  0  False` | 거절 → 메일의 사유 확인 (신규 결제 계정은 GPU 증가가 거절되기 쉬움) |

### 5-14. 과제 Git 저장소 — Secure Source Manager (운영)

운영은 GitHub 대신 Secure Source Manager(`gitssm.dlk.lguplus.co.kr`)를 씀.

| 항목 | 시험 (GitHub) | 운영 (SSM) |
|---|---|---|
| 인증 | 토큰을 Secret `sbx-github-token` 에 저장 | 토큰 없음. 서비스 계정 권한(IAM)으로 접근 |
| 토큰 Secret 생성 | 필요 | 불필요 |
| 저장소 생성 · 권한 부여 | 플랫폼이 GitHub API 호출 | 플랫폼을 SSM API 용으로 수정해야 함 |
| 상태 | 구현 (가능) | 미구현 (가능) |

작업 그룹은 SSM 역할(`securesourcemanager.admin` · `instanceOwner` · `instanceRepositoryCreator`)을 이미 가지고 있음. SSM 연동이 구현되기 전까지 요청 JSON 의 `repository.create` 는 쓰지 않고, 과제 저장소는 SSM 에서 직접 만듦. 권한 구성은 기존 `sa-prod-l2comn-ssm-user` 를 본보기로 함.

<a name="5-15-위임-동작-첫-확인"></a>

### 5-15. 위임(DWD) 동작 첫 확인 — 시험 과제 1개

1-13 의 위임과 플랫폼 구현이 끝난 뒤 한 번 함. 운영 변경임 (시험 과제 그룹 · 프로젝트가 실제로 생기고 결제가 연결됨).

| 순서 | 확인 | 기대 결과 |
|---|---|---|
| 1 | 신규 시험 과제 요청 1건 (`create_project: true`, `manage_group: true`) | 요청 접수 |
| 2 | 배포 빌드 로그 | 위임 단계 `[OK]`, 토큰 값은 로그에 없음 |
| 3 | 결과 | 과제 그룹 생성, 과제 프로젝트가 폴더 89012917025 아래 생성, 결제 연결 |
| 4 | 감사 로그 (`gcp-prod-edp-portal`, `iamcredentials.googleapis.com` · `SignJwt`) | 요청 계정 `sa-l2comn-terraform`, `granted: true` |
| 5 | 정리 | 시험 과제 종료 · 그룹 · 프로젝트 삭제 여부는 운영 담당과 협의 |



### 5-5. 포탈 (운영 포탈과 연동)

시험용 포탈(`06.portal`)은 설치하지 않음. 운영 포탈이 Provisioner 를 호출하며, 연동 규격은 `06.portal/portal-guide/portal-developer-start.md` 와 `portal-screen-dev-spec.md` 를 따름.

