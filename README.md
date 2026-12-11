# GCP Sandbox Test04

[Test03](https://github.com/sonmap/GCP_SBX_Test03) `main`(`c4bbb9c`)을 그대로 복사한 뒤(첫 커밋), 고객 요구사항을 받기 위한 기능을 더한 저장소입니다. Test03 은 그대로 둡니다.

**주 업무 폴더 4개**

| 순서 | 폴더 | 내용 | 방식 |
|---|---|---|---|
| 1 | [02.infra-setup](02.infra-setup/infra-setup-commend.md) | VPC · GKE · 내부 ALB · AR · 버킷 · 계정. **5장 = Test04 추가 권한** | **수작업** (명령서) |
| 2 | [03.sandbox_deploy](03.sandbox_deploy/README.md) | 과제 생성 · 변경 · 시작 · 종료 · 이미지 빌드 · 보관 · 갱신 | **Terraform 자동화** + 직접 적용 |
| 3 | [05.migration](05.migration/README.md) | 기존 VM 과제를 Pod 로 이전 (일괄) | 스크립트 + 같은 Terraform |
| 4 | [06.portal](06.portal/README.md) | 과제원 · 운영자 화면, 예약 실행기 (infra-son01) · **포탈 개발 가이드** [portal-guide](06.portal/portal-guide/README.md) | Flask + PostgreSQL |
| 5 | [07.portal-run](07.portal-run/README.md) | 06 포탈을 **Cloud Run** 으로 옮긴 판: Okta 로그인 · DB 대신 GCS 버킷 · Cloud Scheduler · 공유 ALB `/portal/` | Cloud Run + GCS |

**보조 폴더**

| 폴더 | 내용 |
|---|---|
| [01.docs](01.docs/README.md) | 시작 안내 · 구성도 [architecture](01.docs/architecture/README.md) (Mermaid + PNG · 개선점 AS-IS / TO-BE) |
| [04.tests](04.tests/README.md) | 로컬 검증 (`unittest`) · 실환경 시험 절차 [e2e-test](04.tests/e2e-test/README.md) |
| [10.pc-connect](10.pc-connect/README.md) · [11.daily-ops](11.daily-ops/README.md) | PC 에서 내부망 연결 · 매일 중지 / 시작 |
| [FILES.md](FILES.md) | **폴더 · 파일 하나하나 설명** · 정리 후보 |

## Test04 에서 추가된 것

| 기능 | 요청 JSON | 구현 위치 |
|---|---|---|
| Pod 여러 개 (과제원별 Pod) | `workload.pods[]` | `50-workload/modules/jupyter-pod` (Pod 마다 1번) |
| 컨테이너별 CPU · 메모리 | `workload.containers[].cpu` · `memory_gib` | `50-workload/modules/jupyter-pod` |
| pip 패키지 적용 · pip 업데이트 | `workload.packages` | `50-workload` (init 컨테이너) |
| 시작 · 종료 시간, 자동 종료 예외 | `workload.schedule` | `06.portal/scheduler.py` |
| 시작 · 종료를 바로 적용 | `UPDATE` (running 만 변경) | `03.1.request/main.py` |
| 일괄 시작 · 종료 | `action: SCALE` | `03.1.request/main.py` |
| 골든 이미지에 없는 이미지 생성 | `action: BUILD_IMAGE` | `03.1.request/main.py` |
| GPU 요청 → VM 구성 | `workload.compute: "vm"` | `60-gpu-vm` |
| 과제 목록 · 문서 · 자원 현황 · 이미지 조회 | `GET /tasks` · `/tasks/<과제>` · `/tasks/<과제>/resources` · `/images` | `03.1.request/main.py` |
| 동시 수정 방지 | `document_version` | `03.1.request/main.py` |
| 포탈 화면 · SQL DB | 위 요청을 화면에서 생성 (사내 포탈 형식 · 신청 → 승인) | `06.portal` |
| 배포 대기열 · 과제당 1건 · 동시 상한 | 응답 `status: WAITING` | `03.1.request/main.py` |
| 사전 점검 (프로젝트 ID · 그룹 · 이미지 · 디스크) | CREATE · UPDATE 가 400 으로 거절 | `03.1.request/main.py` |
| 종료·보관 · 삭제 · 재시도 · 릴리스 갱신 | `action: ARCHIVE · DELETE · RETRY · UPGRADE` (선택) | `task-operation.schema.json` · `03.3.gke/task_lifecycle.py` |
| ALB 대조 · 드리프트 · 완료 알림 | `GET /alb/check` · `POST /drift` · `NOTIFY_TOPIC` | `03.1.request/main.py` · `03.3.gke/drift_check.py` |
| 버전 고정 · 릴리스 검사 | 릴리스마다 `.terraform.lock.hcl` · `terraform test` | `03.3.gke/cloudbuild/platform-release.yaml` |

모든 조작은 요청 JSON 으로 처리합니다. 과제에 관한 것은 **과제당 JSON 1개**(과제 문서)에 모두 들어 있고, 값만 고쳐 다시 제출합니다. 규격은 [03.sandbox_deploy/README.md](03.sandbox_deploy/README.md#규격-21--test04-에서-추가된-기능)에 있습니다.

> Test04 는 Test03 과 **같은 GCP 환경**(`sbxtest01` 자원)을 씁니다. Test04 에서 릴리스를 게시하면 Cloud Run `run-sbxtest01-provisioner` 가 Test04 버전으로 바뀝니다. 2.0 요청은 그대로 처리됩니다.

## 구조

```mermaid
flowchart LR
    P["포털<br/>과제 요청 JSON"] --> W["Cloud Run Provisioner<br/>검증 · 결과 조회"]
    W --> B["Infrastructure Manager<br/>그룹 · 프로젝트 · IAM · BQ · GCS · 워크로드"]
    B --> K["GKE Autopilot<br/>Namespace · Pod · PVC · Service"]
    B --> R["Runner"] --> L["내부 ALB<br/>백엔드 · URL Map 규칙"]
```

- **과제 1개 = Namespace 1 · 서비스 계정 1, 기본은 Pod 1 · 디스크 1.** `workload.pods` 로 Pod 를 여러 개 둘 수 있습니다. Pod 안에서 기존 과제 이미지(JupyterHub 포함)를 그대로 실행합니다.
- **요청 JSON 은 과제의 전체 상태입니다.** 신규 · 중지 · 기동 · 증설 · 이미지 교체 · 이전이 모두 같은 형식, 같은 경로입니다.
- **코드는 한 벌, Terraform 은 전부 Infrastructure Manager** 로 실행하고 State 도 그 배포(과제 × 단계) 안에 있습니다. 과제가 늘어도 Terraform 코드는 늘지 않습니다.

## Test02 → Test03 에서 달라진 점

| 구분 | Test02 | Test03 |
|---|---|---|
| 워크로드 | z2jh Helm · 그룹 공유 Hub | 기존 과제 이미지를 그대로 실행하는 Pod |
| Terraform 실행 | Infrastructure Manager (그룹~데이터) + Python 스크립트 (K8s) | Infrastructure Manager (5단계 모두) |
| State | K8s 자원은 State 없음 | 모든 단계가 Infrastructure Manager 배포에 |
| 요청 | `CREATE` 1회 | 전체 상태 `CREATE` / `UPDATE` |
| 기존 과제 | 대상 아님 | `origin: MIGRATED` — 기존 디스크 · 기존 서비스 계정 사용 |
| 과제별 서브넷 | `20-network` | 삭제 |
| 환경 값 | 스키마 · 코드에 고정 | `provisioner-env.yaml` |

**Test04 에서 추가한 기능은 실환경에서 검증하지 않았습니다(로컬 단위 시험만 통과).** 검증이 필요한 항목은 [03.sandbox_deploy/README.md](03.sandbox_deploy/README.md#미검증-항목)에 있습니다.
