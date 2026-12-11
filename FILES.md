# 저장소 파일 안내 (GCP_SBX_Test04)

폴더 · 파일 하나하나의 역할과 언제 쓰는지 정리함. 기준 2026-12-07 · 198개 파일.

```mermaid
flowchart LR
  classDef doc fill:#f5f7fa,stroke:#8a94a6,color:#222
  classDef run fill:#e8f1ff,stroke:#2f6fd0,color:#222
  classDef ui fill:#fbeff2,stroke:#c2185b,color:#222
  classDef test fill:#e9f7ee,stroke:#1c7c3c,color:#222
  subgraph MAIN["주 업무 폴더"]
    A["02.infra-setup<br/>1차 인프라 (수작업 명령서)"]:::doc --> B["03.sandbox_deploy<br/>과제 자동화 (Provisioner · Terraform · 실행기)"]:::run
    B --> D["05.migration<br/>VM 과제 일괄 이전"]:::run
    B --> C["06.portal<br/>시험 포탈 · portal-guide (실제 포탈 개발 가이드)"]:::ui
    C --> E["07.portal-run<br/>포탈 Cloud Run 판 (Okta · GCS · Scheduler)"]:::ui
  end
  subgraph SUB["보조 폴더"]
    H["01.docs<br/>시작 안내 · architecture (구성도 · 개선점)"]:::doc
    G["04.tests<br/>로컬 검증 · e2e-test (실환경 시험 절차)"]:::test
    I["10.pc-connect · 11.daily-ops<br/>PC 연결 · 매일 중지/시작"]:::doc
  end
  B -.-> G
```

| 표시 | 뜻 |
|---|---|
| 실행 | 플랫폼이 실제로 쓰는 코드 · 설정 (릴리스에 들어감) |
| 운영 | 사람이 infra-son01 · Cloud Shell 에서 실행하는 스크립트 |
| 문서 | 읽는 문서 · 그림 |
| 시험 | 로컬 테스트 · 시험용 자료 |

## 최상위

| 파일 | 구분 | 내용 |
|---|---|---|
| `README.md` | 문서 | 저장소 소개 · 폴더 순서 · Test04 에서 추가된 기능 |
| `FILES.md` | 문서 | 이 파일 |
| `.gitignore` | 설정 | Terraform 상태 · `.local/` · 포탈 설정(`config.json`) · DB 파일 제외 |
| `01.docs/README.md` | 문서 | 문서 목차 · 시작 순서 (구성도 · 개선점 · 파일 안내로 연결) |

## 02.infra-setup — 1차 인프라 (수작업)

| 파일 | 구분 | 내용 |
|---|---|---|
| `infra-setup-commend.md` | 문서 | **1차 구축 명령서** (4,000줄). 1장 계정 · 권한, 2장 VPC 운영팀 요청, 3장 AR · 버킷 · Cloud Run · Pool, 4장 GKE · ALB, **5장 Test04 추가 권한 (5-1 ~ 5-12)** |
| `grant-operator-group.sh` | 운영 | 작업 그룹에 콘솔 이름으로 적은 역할을 찾아 부여 (명령서 1장) |
| `policies/ar-sbxtest01-platform-cleanup.json` | 설정 | AR 정리 정책: 플랫폼 이미지만, 최근 10개 보존 · 30일 지난 것 삭제 (명령서 5-12) |
| `images/1-8-sa-delegation.mmd` · `.png` | 문서 | 서비스 계정 사용 · 위임 관계 그림 (명령서 1-8) |
| `images/4-2-0-authorized-networks.mmd` · `.png` | 문서 | GKE 접속 허용 네트워크 그림 (명령서 4-2-0) |
| `images/billing-account-user.png` | 문서 | 결제 계정 사용자 권한 화면 (명령서) |
| `reference/README.md` | 문서 | 참고 문서 목록 |
| `reference/cloudbuild-private-gke-vpn-design.md` | 문서 | Private Pool → 사설 GKE 경로(VPN) 설계 검토. 지금은 DNS 엔드포인트 방식이라 참고용 |
| `reference/check-private-gke.yaml` | 운영 | Private Pool 에서 GKE 접속을 확인하는 읽기 전용 빌드 |
| `reference/cloud-identity-group-terraform.md` | 문서 | Cloud Identity 그룹을 Terraform 으로 만들 때의 주의점 |

## 03.sandbox_deploy — 과제 자동화

### 03.1.request — Provisioner (Cloud Run)

| 파일 | 구분 | 내용 |
|---|---|---|
| `main.py` | 실행 | **Provisioner 전체** (2,700줄): 요청 검사 · 사전 점검 · 대기열 · 빌드 시작 · 직접 적용 · ARCHIVE/RETRY/UPGRADE · 조회 API · ALB 대조 · 드리프트 · 알림 |
| `provisioner-env.yaml` | 설정 | Cloud Run 환경 값 (프로젝트 · 버킷 · 이름 규칙 · 동시 배포 상한 · 사전 점검 · 알림 …). 릴리스 때 적용 |
| `sandbox-request.schema.json` | 실행 | 과제 문서 규격 (CREATE · UPDATE · 2.0 / 2.1) |
| `bulk-scale.schema.json` | 실행 | 일괄 시작 · 종료 (SCALE) 규격 |
| `image-build.schema.json` | 실행 | 이미지 생성 (BUILD_IMAGE) 규격 |
| `task-operation.schema.json` | 실행 | 선택 기능 ARCHIVE · DELETE · RETRY · UPGRADE 규격 |
| `gpu-catalog.json` | 설정 | GKE Pod GPU 목록 (서울 제공 모델 · 존 · 허용 개수 · 참고 가격). `GET /gpus` · 포탈 가격표의 원본 · 고치면 릴리스 |
| `image-presets/gcloud-sdk.sh` · `gcc11.sh` · `python-build.sh` | 실행 | 이미지 만들기의 VM 호환 작업 (VM 시작 스크립트가 부팅마다 하던 SDK 업그레이드 · apt 키 · gcc 11 · libstdc++ · 빌드 라이브러리를 이미지에 한 번) |
| `Dockerfile` · `requirements.txt` | 실행 | Provisioner 이미지 |
| `README.md` | 문서 | Provisioner 설명 |
| `examples/v21-*.json` (16개) | 시험 | 2.1 요청 예시. `submit-request.sh` · 테스트 · API 명세가 씀 (신규 Pod 1개 `v21-task01-create` · 시작 · 종료 · 일정 · Pod 여러 개 · GPU VM · SCALE · 이미지 · 보관 · 삭제 · 재시도 · 갱신) |

### 03.2.terraform — 과제 Terraform (Infrastructure Manager)

| 파일 | 구분 | 내용 |
|---|---|---|
| `README.md` | 문서 | 단계 · 자원 · 50-workload 파일 설명 |
| `deployments/05-group/` | 실행 | 과제 그룹 (Cloud Identity) · 구성원 |
| `deployments/10-project/` | 실행 | 과제 프로젝트 생성 · 결제 연결 · API |
| `deployments/30-project-iam/` | 실행 | 그룹에 프로젝트 역할 부여 |
| `deployments/40-data/` | 실행 | BigQuery 데이터셋 · GCS 버킷 · 노트북 서비스 계정 · 데이터레이크 읽기 권한 |
| `deployments/50-workload/main.tf` | 실행 | Namespace · KSA · Workload Identity · OAuth Secret · 할당량 · Pod 마다 `module "pod"` · 상태 이동(`moved`) |
| `deployments/50-workload/modules/jupyter-pod/` (3개) | 실행 | Pod 1개분: PV · PVC · Hub 설정 · pip 목록 · Deployment · Service |
| `deployments/50-workload/templates/jupyterhub_config.py.tftpl` | 실행 | 플랫폼 JupyterHub 설정 (`hub_config: MANAGED`) |
| `deployments/50-workload/tests/workload.tftest.hcl` | 시험 | 릴리스 때 `terraform test` (zip 에는 안 들어감) |
| `deployments/50-workload/variables.tf` · `versions.tf` | 실행 | 입력 값 · 프로바이더 · GKE 접속 |
| `deployments/60-gpu-vm/` | 실행 | GPU VM 과제 (`workload.compute: vm`) |

각 단계의 `variables.tf` · `versions.tf` 는 입력 값과 프로바이더 버전 범위(`google ~> 7.0`, Terraform `>= 1.5.7`).

### 03.3.gke — 실행기 이미지 · 릴리스

| 파일 | 구분 | 내용 |
|---|---|---|
| `reconcile_postdeploy.py` | 실행 | 배포 빌드의 ALB 단계: 백엔드 · NEG · URL Map 경로 · 상태 확인 · 과제 문서 기록 |
| `task_lifecycle.py` | 실행 | ARCHIVE · DELETE 빌드 |
| `drift_check.py` | 실행 | 드리프트 점검 빌드 |
| `repo_provisioner.py` | 실행 | 배포 빌드의 과제 Git 저장소 단계 (GitHub · 나중에 SSM): 템플릿으로 저장소 · 배포 키 · Secret `sbx-git-<과제>` · 실패해도 배포는 성공 |
| `Dockerfile` · `requirements.txt` | 실행 | 실행기 이미지 (`sbxtest01-automation-runner`) |
| `cloudbuild/platform-release.yaml` | 실행 | **릴리스 빌드** (Terraform 검사 → 이미지 2개 → 소스 zip → Provisioner 교체) |
| `cloudbuild/publish-sandbox-source.sh` | 실행 | 소스 zip 게시 |
| `cloudbuild/bootstrap-build.yaml` | 운영 | 1차 구축 때 한 번 쓰는 `:bootstrap` 이미지 빌드 |
| `README.md` | 문서 | 실행기 설명 |

### 03.4.test-image

| 파일 | 구분 | 내용 |
|---|---|---|
| `Dockerfile` | 시험 | 시험용 Jupyter 이미지 (`sbxtest01-jupyter-test`). 실제 과제 이미지가 없을 때만 |

### 03.sandbox_deploy 의 스크립트 (infra-son01 에서 실행)

| 파일 | 구분 | 내용 |
|---|---|---|
| `README.md` | 문서 | 과제 자동화 사용법 · 규격 · 미검증 항목 |
| `platform-env.sh` | 운영 | 다른 스크립트가 읽는 공통 값 (Cloud Run 주소 · ID 토큰) |
| `submit-request.sh` | 운영 | **요청 JSON 1건 제출** (모든 action) |
| `update-task.sh` · `task_update.py` | 운영 | 기존 과제를 `key=value` 로 바꿔 UPDATE 제출 |
| `request-status.sh` | 운영 | 요청 상태 조회 (`--watch`) |
| `provisioner-get.sh` | 운영 | 조회 API 1회 (`/tasks`, `/queue` …) |
| `ops-check.sh` | 운영 | 대기열 · `/tick` · ALB 대조 · 드리프트 |
| `build-image.sh` | 운영 | 이미지 생성 요청 (포탈 화면과 같은 입력) |
| `migrate-task.sh` | 운영 | VM 과제 1건 이전 (점검 · 요청 생성). 포탈 이전 화면도 이 스크립트를 씀 |
| `inventory.sh` | 운영 | 프로젝트별 자원 조회 (읽기 전용) |
| `platform-pause.sh` · `platform-resume.sh` · `platform-status.sh` | 운영 | 매일 중지 · 시작 · 상태 (11.daily-ops) |

## 04.tests — 로컬 검증 (252개 통과)

| 파일 | 확인하는 것 |
|---|---|
| `request_fixtures.py` · `requirements-dev.txt` · `README.md` | 시험용 요청 데이터 · 패키지 · 실행 방법 |
| `test_provisioning.py` | 번들 조립 · 빌드 단계 · 프로바이더 경로 |
| `test_schema21.py` | 2.1 규격 · Pod 여러 개 · GPU VM · 직접 적용 · SCALE |
| `test_operations.py` | 개선 ③~⑪: 대기열 · 사전 점검 · 보관 · 재시도 · 갱신 · ALB · 드리프트 · 알림 · moved · 릴리스 검사 · 이미지 구분 |
| `test_workload.py` | 50-workload 입력 값 · 보호 설정 · Hub 설정 |
| `test_internal_alb.py` | URL Map 경로 병합 |
| `test_pip_repository.py` | pip 저장소 · 설치 결과 |
| `test_portal_api.py` · `test_portal_contract.py` | `POST /provision` · `GET /requests` · 참조 클라이언트 |
| `test_portal_app.py` · `test_portal_formats.py` · `test_portal_migration.py` | 포탈 화면 · 신청 형식 · 승인 흐름 · 이전 화면 |
| `test_portal_run.py` | 07.portal-run: 06 화면 시험 재실행 · 버킷 저장 · Okta · 예약 입구 · ALB 경로 |
| `test_api_docs.py` | API 명세 ↔ 실제 경로 · DB 표 |
| `test_task_update.py` · `test_build_image_cli.py` | 스크립트가 만드는 JSON |
| `test_repo_provisioner.py` | 과제 Git 저장소 단계 (GitHub · Secret Manager 가짜로 대체 · 토큰 노출 없음) |
| `test_migration_precheck.py` | 이전 사전 점검 판정 (과제 이미지 · push · 홈 디스크 · 권한 · 시작 스크립트) |
| `test_commandbooks.py` · `test_build_paths.py` · `test_release_bootstrap.py` | 명령서 블록 형식 · 빌드 경로 · 릴리스 첫 단계 |

## 05.migration — 기존 VM 과제 일괄 이전

| 파일 | 구분 | 내용 |
|---|---|---|
| `README.md` | 문서 | 일괄 이전 절차 |
| `vm-startup-to-pod.md` | 문서 | 기존 VM startup-script → Pod 적용 포인트 (환경 보존 · 디스크 · 로그인 · GPU · 권한 · docker/airflow 계정) |
| `00_precheck.py` | 운영 | VM 1대 사전 점검 (읽기 전용): 과제 이미지 `2.3-과제코드` · `-merged` · `-needs-merge` · 마지막 push · `/home/jupyter` 디스크 · 권한 차이 · 시작 스크립트 제안값 · `migrate-task.sh --task-code` 가 씀 |
| `01_inventory.sh` | 운영 | 노트북 VM · 데이터 디스크 목록 (CSV) |
| `02_snapshot_to_disk.sh` | 운영 | VM 중지 → 스냅샷 → GKE 프로젝트에 디스크 |
| `03_make_request.py` · `defaults.example.json` | 운영 | 이전 과제 요청 JSON 생성 (2.0) |
| `04_verify.sh` | 운영 | 이전 후 확인 |

1건 이전은 `migrate-task.sh` 또는 포탈 "과제 이전" 화면. 여러 건을 한꺼번에 옮길 때 이 폴더를 씀.

## 06.portal — 시험 포탈 (infra-son01)

| 파일 | 구분 | 내용 |
|---|---|---|
| `app.py` | 실행 | 화면 · 경로 (목록 · 신청 · 승인 · 과제 · 이미지 · 요청 · 이전 · 운영 점검 · API 명세) |
| `documents.py` | 실행 | 화면 입력 → 요청 JSON · 진행단계 · 만료 안내 |
| `db.py` | 실행 | PostgreSQL / SQLite (users · tasks · requests · applications · schedule_runs) |
| `provisioner.py` | 실행 | 업로드 + Cloud Run 호출 (gcloud) |
| `scheduler.py` | 실행 | 예약 시작 · 종료 + `/tick` (5분마다) |
| `migration.py` | 실행 | 이전 화면 (migrate-task.sh 호출) |
| `api_spec.py` | 실행 | API 명세 화면 · `openapi.json` 생성 |
| `manage.py` | 운영 | DB 초기화 · 사용자 추가 · 동기화 |
| `install.sh` | 운영 | 설치 (PostgreSQL · venv · systemd) |
| `wsgi.py` | 실행 | gunicorn 진입점 (`sandbox-portal.service` 가 씀) |
| `config.example.json` · `requirements.txt` | 설정 | 포탈 설정 예시 · 패키지 |
| `systemd/` (3개) | 설정 | 웹 서비스 · 예약 실행기 서비스 · 타이머 |
| `templates/` (19개) | 실행 | 화면: `base` · `tasks` · `task_new` · `application_detail` · `task_detail` · `_sandbox_info` · `_gpu_choice` (GPU 선택 · 가격표) · `_zone_gpus` (디스크 존에서 쓸 수 있는 GPU) · `_auto_refresh` (진행 중 요청 자동 갱신) · `_vm_parity` (환경 변수 · 호스트 · hostname · 노트북 pip · Git 저장소) · `images` · `requests` · `request_detail` · `migrate` · `ops` · `api_docs` · `login` · `_schedule` · `_repository_picker` |
| `README.md` | 문서 | 설치 · 화면 구성 · 진행단계 |

## 07.portal-run — 시험 포탈 Cloud Run 판

| 파일 | 구분 | 내용 |
|---|---|---|
| `app.py` | 실행 | 06 의 화면 + Okta 로그인 · `/internal/schedule` (Cloud Scheduler) · `/health` · `/portal` 접두어. 이전 화면 없음 |
| `auth.py` | 실행 | 로그인 방식 `okta` · `fixed` · `dev`, 역할(`admin_emails`) |
| `db.py` | 실행 | GCS 버킷 저장 (`cache/tasks.json` · `requests/` · `applications/` · `schedule/`), 세대 조건 쓰기 |
| `gcp.py` | 실행 | 메타데이터 서버 토큰 · GCS JSON API · Scheduler 토큰 확인 (표준 라이브러리) |
| `provisioner.py` | 실행 | 업로드 + Cloud Run 호출 (서비스 계정 직접, gcloud 없음) |
| `scheduler.py` · `documents.py` · `api_spec.py` · `templates/` | 실행 | 06 과 같은 규칙 · 화면 (로그인 · 메뉴만 수정) |
| `wsgi.py` · `Dockerfile` · `cloudbuild.yaml` · `requirements.txt` | 설정 | 이미지 (저장소 루트에서 빌드, 요청 규격 포함) |
| `alb_route.py` | 운영 | 공유 URL Map 에 `/portal/` 경로 추가 · 삭제 |
| `config.example.json` | 설정 | 설정 예시 (Secret Manager 로 올림) |
| `README.md` | 문서 | 06 과의 차이 · 버킷 배치 · 배포 명령 (계정 · 버킷 · Secret · Cloud Run · Scheduler · ALB) |

## 01.docs · 04.tests/e2e-test · 06.portal/portal-guide · 10 · 11

| 파일 | 내용 |
|---|---|
| `04.tests/e2e-test/README.md` | 실환경 시험 T3 ~ T23 · 결과 기록표 (실제 업무가 아니라 시험 절차라 04.tests 아래) |
| `06.portal/portal-guide/README.md` | 실제 포탈 개발 가이드 (호출 순서 · JSON · 상태 값 · DB · 선택 기능) |
| `06.portal/portal-guide/screen-catalog.md` | 시험 포탈 화면 18장 썸네일 · 화면별 정의 · 구현 내용 · 관련 요구 (`screens/thumbs/`, `screens/00-thumbnails.png`) |
| `06.portal/portal-guide/customer-support-evidence.md` | 고객 제출용 요구사항 지원 확인서 (Q1-1~Q4-3 · S1~S25 지원 여부 + 화면 썸네일) |
| `06.portal/portal-guide/customer-support-evidence.html` | 위 확인서의 단일 파일판 (화면 내장 · 브라우저로 바로 열림 · md 에서 생성) |
| `06.portal/portal-guide/requirements-gaps.md` | 요구사항분석 xlsx (12/01) 보완 사항: 고칠 문구 · 빠진 구현 항목 · 다뤄지지 않은 주제 |
| `06.portal/portal-guide/requirements-matching.md` | 요구사항분석·사용자시나리오 (2026-12-01 xlsx) ↔ 시험 포탈 화면 충족 확인 (`screens/` 캡처 18장) |
| `06.portal/portal-guide/portal-developer-start.md` | 포탈 개발 시작 안내: 포탈 · VPC · GKE 프로젝트 흐름도, 지킬 규칙, 요청 JSON, 호출 방법, Java 예제, PostgreSQL 표 (`screens/20~22` 그림) |
| `06.portal/portal-guide/portal-screen-dev-spec.md` · `.html` | 포탈 화면별 개발 명세 (P1~P9): 화면 캡처 · 화면 항목 ↔ JSON 경로 · 읽는 API 응답 · 보내는 요청 JSON · DB SQL (`.html` 은 화면 내장 단일 파일) |
| `06.portal/portal-guide/openapi.json` | OpenAPI 3.1 (`api_spec.py` 가 생성 · 손으로 고치지 않음) |
| `06.portal/portal-guide/portal_client.py` | 포탈 개발자용 참조 클라이언트 |
| `01.docs/architecture/README.md` | 전체 구성 · 요청 흐름 · 네트워크 · 과제 구조 그림 (Mermaid 4장 · 개선 이전 기준) |
| `01.docs/architecture/big.json` | 큰 그림 렌더링 설정 (Mermaid ELK). 그림을 다시 만들 때만 |
| `01.docs/architecture/improvements/` (30개) | 개선점 13개 AS-IS / TO-BE 그림 · 구현 후 흐름(14) · 상태표 |
| `10.pc-connect/` | PC 에서 포탈 · Jupyter 연결 (PowerShell) |
| `11.daily-ops/README.md` | 매일 중지 · 시작 · 상태 확인 |

## 정리 기록

| 날짜 | 삭제한 것 | 이유 · 대체 |
|---|---|---|
| 2026-12-02 | `examples/new-task.json` · `migrated-task.json` · `migrated-multi-container.json` | 2.0 초기 예시 · 참조 없음 |
| 2026-12-02 | `run-request.sh` · `examples/test-task01-general.json` · `test-task11-sa.json` · `test-task21-com.json` | `submit-request.sh` 와 중복 · 신규 과제 예시는 `v21-task01-create.json` (2.1) 로 대체 |
| 2026-12-02 | `01.docs/architecture/01~04 .mmd · .png` (8개) | `architecture/README.md` 안 Mermaid 와 같은 내용 · 개선 이전 그림 |

## 남은 검토 대상 (유지 중)

| 대상 | 이유 | 권장 |
|---|---|---|
| `01.docs/architecture/README.md` 그림 4장 | 개선 ③~⑪ 이전 구성 | 운영 이관 때 현재 구성으로 다시 그림 |
| `03.4.test-image/Dockerfile` | 시험 이미지 · task01 등이 지금 사용 | 실제 과제 이미지로 바꾼 뒤 정리 |
| `02.infra-setup/reference/` | VPN 방식 검토 자료 | 유지 (운영 폐쇄망 대비) |
| 저장소 밖: `ar-sbxtest01-platform` 플랫폼 이미지 | 릴리스마다 쌓임 | 명령서 5-12 정리 정책 |
