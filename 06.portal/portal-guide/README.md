# 포탈 연동 개발 가이드

포탈 담당자가 Sandbox 플랫폼과 연동하는 부분을 개발하기 위한 문서임.
플랫폼은 **요청 JSON 을 받아 인프라를 만들고, 결과와 상태를 돌려주는 역할만** 함.
화면, 로그인, 권한, 승인, 이력 관리는 포탈이 담당함.

| 문서 · 파일 | 내용 |
|---|---|
| 이 문서 | 역할 분담, 연동 방법, 기능별 개발 방법, 개발 수준 |
| [`openapi.json`](openapi.json) | API 명세 (OpenAPI 3.1). Swagger UI · Postman 으로 가져와 사용. 시험 포탈 `/api-docs` 화면과 같은 내용 |
| [`portal_client.py`](portal_client.py) | 연동 참조 코드 (Python). 다른 언어로 옮길 때 기준 |
| [`../03.sandbox_deploy/03.1.request/sandbox-request.schema.json`](../../03.sandbox_deploy/03.1.request/sandbox-request.schema.json) | 과제 문서 JSON 규격 (JSON Schema) |
| [`../03.sandbox_deploy/03.1.request/bulk-scale.schema.json`](../../03.sandbox_deploy/03.1.request/bulk-scale.schema.json) | 일괄 시작 · 종료 JSON 규격 |
| [`../03.sandbox_deploy/03.1.request/image-build.schema.json`](../../03.sandbox_deploy/03.1.request/image-build.schema.json) | 이미지 빌드 JSON 규격 |
| [`../03.sandbox_deploy/03.1.request/examples/`](../../03.sandbox_deploy/03.1.request/examples/) | 요청 JSON 예시 |
| [`../06.portal/`](../../06.portal/README.md) | 시험용 포탈 (참조 구현). 실제 포탈은 별도 개발 |

기준: GCP_SBX_Test04 `main`. 주소 · 이름은 시험 환경(`sbxtest01`, `sonmap.net`) 값이며 운영에서는 운영 값으로 바뀜.

---

## 1. 역할 분담

```mermaid
flowchart LR
    subgraph P["포탈 (포탈 담당)"]
        UI[화면] --> AUTH[로그인 · 권한 · 승인]
        AUTH --> JSON[요청 JSON 작성]
        DB[(포탈 DB<br/>사용자 · 과제 · 요청 이력)]
    end
    subgraph S["Sandbox 플랫폼 (플랫폼 담당)"]
        GCS[(GCS<br/>요청 버킷)]
        RUN[Cloud Run<br/>Provisioner]
        INFRA[GKE · ALB · 과제 프로젝트<br/>GPU VM · 이미지]
    end
    JSON -->|① JSON 업로드| GCS
    JSON -->|② POST /provision| RUN
    RUN --> INFRA
    RUN -->|③ 결과 · 상태 조회 응답| UI
```

| 구분 | 포탈 담당 | 플랫폼 담당 |
|---|---|---|
| 사용자 | 로그인(SSO), 사용자 · 과제 매핑, 화면별 권한 | 없음 (호출 계정 1개만 검사) |
| 신청 | 입력 화면, 입력값 검사, 승인 절차, 요청 JSON 작성 | JSON 규격 · 정책 검사, 거절 사유 반환 |
| 처리 | JSON 업로드, 처리 요청 호출 | 과제 프로젝트 · 그룹 · 데이터 · GKE · ALB · VM · 이미지 생성 · 변경 |
| 결과 | 상태 조회(주기 호출), 화면 표시, 요청 이력 저장 | 요청 상태 · 단계 · 오류 · 접속 주소 반환 |
| 상태 확인 | 과제 목록 · 상세 · 자원 현황 화면 | 과제 문서 · 실행 중인 Pod · VM 상태 반환 |
| 일정 | 시작 · 종료 시각과 예외 입력, 시각이 되면 시작 · 종료 요청 | 시작 · 종료 요청을 바로 적용 |
| 데이터 원본 | 요청 이력, 승인 기록 | **과제의 현재 상태(과제 문서)** |

> 과제의 현재 설정은 플랫폼이 가진 **과제 문서**가 원본임.
> 포탈은 변경할 때마다 플랫폼에서 현재 문서를 읽어 값을 고친 뒤 다시 보냄.
> 포탈 DB 의 과제 정보는 화면 표시용 사본으로만 씀.

---

## 2. 연동 준비

### 2-1. 플랫폼 담당에게 받을 값

| 항목 | 시험 환경 값 | 용도 |
|---|---|---|
| Provisioner 주소 | `https://run-sbxtest01-provisioner-<해시>-an.a.run.app` (`gcloud run services describe` 로 확인) | 모든 호출의 주소, ID 토큰의 audience |
| 요청 버킷 | `gcp-sbx-gke01-sbxtest01-requests` | 요청 JSON 업로드 |
| 과제 종류 목록 | `general`, `sa`, `com` (4번째 확정 전) | `workload.area` |
| 이름 규칙 | 아래 2-4 | 과제 문서의 이름 항목 |
| 허용 이미지 저장소 | `asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/` | 이미지 주소 검사 |
| 결제 계정 · 폴더 | 결제 계정 ID, 폴더 ID | 신규 과제 프로젝트 |

### 2-2. 포탈 서버의 호출 계정

포탈 서버는 **서비스 계정 1개**로 플랫폼을 부름. 사용자 개인 계정으로 부르지 않음.

| 포탈 서버 위치 | 인증 방법 | 비고 |
|---|---|---|
| GCP VM · GKE | VM(또는 Pod)에 서비스 계정 연결. 메타데이터 서버에서 토큰 발급 | 키 파일 없음. 권장 |
| GCP 밖 (사내 서버) | Workload Identity Federation 으로 서비스 계정 가장 | 키 파일 없음. 사내 IdP 연동 필요 |
| 어디든 | 서비스 계정 키 파일 | 보안상 비권장. 폐쇄망 정책 확인 필요 |

플랫폼 담당이 이 서비스 계정에 부여하는 권한.

| 권한 | 대상 | 용도 |
|---|---|---|
| `roles/run.invoker` | Cloud Run `run-sbxtest01-provisioner` | 처리 요청 · 조회 호출 |
| `roles/storage.objectCreator` | 요청 버킷 | 요청 JSON 업로드 (덮어쓰기 없음) |

### 2-3. 네트워크

| 항목 | 내용 |
|---|---|
| 호출 대상 | Cloud Run 주소(HTTPS 443), `storage.googleapis.com`(HTTPS 443) |
| 시험 환경 | Cloud Run 수신 설정 `all` + IAM 인증 |
| 운영 환경 | Cloud Run 수신을 내부로 제한하면 포탈 서버가 같은 VPC 또는 Private Service Connect 경로에 있어야 함. 플랫폼 담당과 결정 필요 |

### 2-4. 이름 규칙 (과제 문서에 넣는 값)

`<task>` = 과제 ID, `<area>` = 과제 종류. 규칙과 다르면 `400` 으로 거절됨.

| JSON 항목 | 규칙 (시험 환경) | 예 (task01, general) |
|---|---|---|
| `task.name` | 영문 소문자로 시작, 소문자 · 숫자 · `-` 3 ~ 20자 | `task01` |
| `identity.group_email` | `pgrp-gcp-dev-<task>@sonmap.net` | `pgrp-gcp-dev-task01@sonmap.net` |
| `identity.members[]` | 허용 도메인(`sonmap.net`)의 이메일, 50명 이하 | `user01@sonmap.net` |
| `identity.jupyter_gsa.email` | `sa-sbx-<task>-notebook-1-user@<project_id>.iam.gserviceaccount.com` | `sa-sbx-task01-notebook-1-user@gcp-sbx-edp-task01.iam.gserviceaccount.com` |
| `project.project_id` | `gcp-sbx-edp-<task>` | `gcp-sbx-edp-task01` |
| `data.bigquery_dataset` | `<task>_main` (`-` 는 `_`) | `task01_main` |
| `data.gcs_bucket` | `gcp-sbx-edp-<task>-data` | `gcp-sbx-edp-task01-data` |
| `workload.namespace` | `sbx-<area>-<task>` | `sbx-general-task01` |
| `containers[].host` | `sbx.sonmap.net` | `sbx.sonmap.net` |
| `containers[].base_path` | `/<area>/<task>/` (Pod 여러 개는 `/<area>/<task>/<pod>/`) | `/general/task01/` |
| `containers[].hub_port` | 8080 ~ 8089 | `8081` |

> `source`(플랫폼 릴리스)와 `gke`(클러스터) 항목은 **넣지 않음**. 플랫폼이 채움.

---

## 3. 공통 처리 절차

모든 신청 · 변경은 같은 4단계로 처리함.

```mermaid
sequenceDiagram
    participant U as 사용자
    participant P as 포탈
    participant G as GCS 요청 버킷
    participant R as Provisioner (Cloud Run)
    U->>P: 신청 · 변경 · 시작 · 종료
    P->>P: 권한 · 입력값 검사, 승인, 요청번호 발급
    P->>G: ① approved/<요청번호>/request.json 업로드 (덮어쓰기 금지)
    P->>R: ② POST /provision {"request_id"}
    alt 바로 적용 (시작 · 종료 · 일정 · 일괄)
        R-->>P: 200 {status: SUCCEEDED}
    else 배포 필요 (생성 · 자원 변경 · 패키지 · 이미지)
        R-->>P: 202 {status: ACCEPTED}
        loop 30 ~ 60초마다
            P->>R: ③ GET /requests/<요청번호>
            R-->>P: QUEUED → RUNNING → SUCCEEDED / FAILED
        end
    else 거절
        R-->>P: 400 {error: 사유}
    end
    P->>U: 결과 표시 (접속 주소 · 오류)
```

### 3-1. 요청번호

| 규칙 | 내용 |
|---|---|
| 형식 | `^REQ-[A-Z0-9-]{6,64}$` (영문 대문자 · 숫자 · `-`) |
| 예 | `REQ-TASK01-20261201093000-7F3A` |
| 유일성 | 한 번 쓴 번호는 다시 못 씀. 실패한 요청도 **새 번호**로 재신청 |
| 일치 | JSON 안의 `request_id` 와 업로드 경로 · 호출 본문의 번호가 같아야 함 |

### 3-2. ① 업로드

| 항목 | 값 |
|---|---|
| 경로 | `gs://<요청 버킷>/approved/<요청번호>/request.json` |
| 조건 | `ifGenerationMatch=0` (이미 있으면 실패 → 같은 번호 재사용 방지) |
| 형식 | UTF-8 JSON, `Content-Type: application/json` |

### 3-3. ② 처리 요청

```http
POST <Provisioner 주소>/provision
Authorization: Bearer <ID 토큰 (audience = Provisioner 주소)>
Content-Type: application/json

{"request_id": "REQ-TASK01-20261201093000-7F3A"}
```

| 응답 코드 | 본문 | 포탈 처리 |
|---|---|---|
| `200` | `{"status": "SUCCEEDED" \| "PARTIAL" \| "FAILED", "mode": "direct", …}` | 바로 적용됨. 결과 표시하고 끝 |
| `202` | `{"status": "ACCEPTED", "status_path": "/requests/<번호>", "duplicate": false}` | 접수됨. ③ 조회 시작 |
| `202` | `… "duplicate": true` | 이미 접수된 번호. 다시 실행되지 않음. ③ 조회 |
| `400` | `{"error": "<사유>"}` | 거절. 아무것도 만들어지지 않음. 사유를 화면에 표시 |
| `401` · `403` | — | 호출 계정 · 권한 문제. 포탈 설정 확인 |
| `500` | `{"error": "internal provisioning error"}` | 플랫폼 오류. **같은 번호로** 다시 호출해도 안전 |

### 3-4. ③ 결과 조회

```http
GET <Provisioner 주소>/requests/<요청번호>
Authorization: Bearer <ID 토큰>
```

```json
{
  "request_id": "REQ-TASK01-20261201093000-7F3A",
  "status": "SUCCEEDED",
  "task": "task01",
  "action": "CREATE",
  "running": true,
  "compute": "gke",
  "urls": ["https://sbx.sonmap.net/general/task01/"],
  "build": {"id": "428cdcc8-…", "status": "SUCCESS", "log_url": "https://console.cloud.google.com/…"},
  "stages": [{"stage": "group", "state": "ACTIVE"}, {"stage": "project", "state": "ACTIVE"},
             {"stage": "workload", "state": "ACTIVE"}]
}
```

pip 패키지가 있는 요청은 설치 결과가 붙음. 인프라는 성공했고 설치만 실패하면 `status` 는 `SUCCEEDED` 이고 `warnings` 가 붙으므로, 포탈은 **`warnings` 가 있으면 경고로 표시**함.

```json
{
  "status": "SUCCEEDED",
  "packages": [{"pod": "", "ok": false, "exit_code": 1, "message": "ERROR: No matching distribution found for tabulate==0.9.0"}],
  "warnings": ["pip install failed in jupyter: ERROR: No matching distribution found for tabulate==0.9.0"]
}
```

실패하면 `"status": "FAILED"` 와 함께 `"error": {"step": "<실패한 빌드 단계>", "stage": "<실패한 배포 단계>", "message": "<사유>"}` 가 붙음.

| `status` | 화면 표시 | 다음 동작 |
|---|---|---|
| `UPLOADED` | 접수 대기 | ② 호출이 안 되었거나 `400` 거절됨 |
| `WAITING` | 배포 대기 (`queue_position` 번째 · `reason`) | 계속 조회. 같은 과제 배포가 끝나거나 동시 배포 상한 아래로 내려가면 자동 시작 |
| `ACCEPTED` · `QUEUED` | 대기 중 | 계속 조회 |
| `RUNNING` | 생성 중 (`stages` 로 진행 단계 표시) | 계속 조회 |
| `SUCCEEDED` | 완료, `urls` 안내 | 조회 종료 |
| `FAILED` | 실패, `error.message` 표시 | 조회 종료. 원인 수정 후 `RETRY`(`retry_of`) 또는 새 번호로 재신청 |
| `PARTIAL` | 일부 실패 (일괄 작업 · UPGRADE) | `tasks[]` 의 과제별 결과 표시 |
| `DISPATCHED` | UPGRADE 접수 완료 | 조회 종료. `tasks[].request_id` 를 과제별로 조회 |
| `SUPERSEDED` | 더 새 변경으로 합쳐짐 (`superseded_by`) | 조회 종료. 같은 과제의 대기 중 UPDATE 는 새 UPDATE 하나로 합쳐짐 (새 요청 응답에 `supersedes`) · 이 요청으로 바뀐 것은 없음 |
| `NOT_FOUND` (`404`) | — | 요청번호 확인 |

| 처리 시간 (시험 환경 대략값) | 값 |
|---|---|
| 신규 생성 | 20 ~ 30분 (프로젝트 · 그룹 · 데이터 · 워크로드 5단계) |
| 자원 변경 · 패키지 | 10 ~ 15분 |
| 시작 · 종료 · 일정 · 일괄 | 수 초 (바로 적용) |
| 이미지 빌드 | 5 ~ 15분 |
| 동시 처리 | 한 과제는 한 번에 1건. 전체는 `MAX_PARALLEL_DEPLOYMENTS`(테스트 1)까지, 나머지는 `WAITING` |

조회 주기는 30 ~ 60초 권장. 1시간이 지나도 끝나지 않으면 플랫폼 담당에게 요청번호를 전달함.

---

## 4. 과제 문서 다루는 규칙

과제 1개 = JSON 문서 1개. 신규 생성(`CREATE`) 후에는 항상 **현재 문서를 읽어 고친 뒤 `UPDATE` 로 다시 보냄**.

```mermaid
flowchart LR
    A["GET /tasks/&lt;task&gt;<br/>현재 문서"] --> B[값 수정<br/>예: cpu 8 → 16]
    B --> C["request_id 새로 발급<br/>action = UPDATE<br/>document_version + 1"]
    C --> D[업로드 → POST /provision]
```

| 규칙 | 내용 | 어기면 |
|---|---|---|
| 문서 전체 제출 | 바꾼 항목만이 아니라 문서 전체를 보냄 | 빠진 항목은 "없앰" 으로 처리됨 |
| `document_version` | 현재 값 + 1. 동시 수정 방지 | 다른 사람이 먼저 바꿨으면 `400` (다시 읽고 수정) |
| 바꿀 수 없는 항목 | `task.name`, `task.origin`, `workload.area`, `workload.namespace`, `project.project_id`, `identity.group_email`, `identity.jupyter_gsa.email`, `workload.storage.zone`, `workload.compute` | `400` |
| 디스크 | 증설만 가능, 축소 불가 | `400` |
| Pod 여러 개 | Pod 추가 · 규격 변경 · 중지만 가능. 문서에서 Pod 를 빼면 거절 | `400` |
| 구성 방식 | `containers`(Pod 1개) ↔ `pods`(여러 개) ↔ `vm`(GPU VM) 사이 전환 불가 | `400` |
| 빼고 보낼 항목 | `source`, `gke` (플랫폼이 채움) | 넣어도 되지만 불필요 |

바로 적용되는 변경과 배포가 필요한 변경.

| 바뀐 항목 | 처리 | 걸리는 시간 |
|---|---|---|
| `workload.running`, `workload.pods[].running` | 바로 적용 | 수 초 |
| `workload.schedule` | 바로 적용 | 수 초 |
| 위 두 가지만 바뀐 경우 | 바로 적용 (`200`) | 수 초 |
| 그 외 (CPU · 메모리 · 디스크 · 이미지 · 패키지 · 과제원 · Pod 추가) | 배포 (`202`) | 10 ~ 15분 |

---

## 5. 기능별 개발 방법

각 기능의 화면 입력값, 보낼 JSON, 결과 처리를 정리함. JSON 전체 예시는 `examples/` 폴더의 파일 이름으로 표시함.

### 5-1. 과제 목록 · 상세 (환경 상태 확인)

| 항목 | 내용 |
|---|---|
| 호출 | `GET /tasks` (전체 목록), `GET /tasks/<task>` (현재 문서), `GET /tasks/<task>/resources` (실행 중인 자원) |
| `/tasks` 응답 항목 | `task`, `area`, `display_name`, `running`, `compute`, `urls[]`, `schedule`, `document_version`, `pods[]`(이름 · 실행 여부 · CPU · 메모리 · 사용자) |
| `/resources` 응답 항목 | GKE: `pods[]`(이름 · `phase` · 시작 시각 · CPU · 메모리 · `packages` 설치 결과), `requested` 합계. GPU VM: `vm.status` · `machine_type` · `internal_ip` |
| 권한 처리 | 포탈이 로그인 사용자를 `document.identity.members` 와 대조해 자기 과제만 보여 줌 |
| 갱신 | 목록은 포탈 DB 에 사본 저장, 주기적으로 `GET /tasks` 로 갱신 |
| 주의 | `/resources` 는 과제마다 1번 호출. 300개 전체 합산은 호출 수가 많음 (6장 참고) |

### 5-2. 신규 생성

| 항목 | 내용 |
|---|---|
| 화면 입력 | 과제 ID, 과제 이름, 종류, 만료일, 과제원 이메일, CPU · 메모리(규격 선택), 디스크, 이미지(파이썬 버전), pip 패키지, 종료 · 시작 시각 |
| 포탈이 채움 | 이름 규칙 항목(2-4), 결제 계정 · 폴더, `approval`, `request_id`, `document_version: 1` |
| JSON | `action: CREATE`. 예시 `v21-task01-create.json` (Pod 1개), `v21-task31-pods.json` (Pod 여러 개) |
| 응답 | `202` → 조회. 완료 시 `urls[]` 를 접속 주소로 안내 |
| 주의 | 같은 과제 ID 로 두 번 `CREATE` 하면 두 번째는 변경으로 처리됨. 과제 ID 중복은 포탈이 먼저 막음 |

과제 문서의 최소 구성 (Pod 1개, 신규).

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-TASK41-20261201093000-7F3A",
  "requested_by": "user01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-2026-0101", "approved_at": "2026-12-01T00:30:00Z"},
  "action": "CREATE",
  "document_version": 1,
  "task": {"name": "task41", "display_name": "고객 이탈 분석", "expires_on": "2027-06-30", "origin": "NEW"},
  "identity": {
    "group_email": "pgrp-gcp-dev-task41@sonmap.net", "manage_group": true,
    "members": ["user01@sonmap.net", "user02@sonmap.net"],
    "jupyter_gsa": {"email": "sa-sbx-task41-notebook-1-user@gcp-sbx-edp-task41.iam.gserviceaccount.com", "create": true}
  },
  "project": {"manage": true, "project_id": "gcp-sbx-edp-task41", "create_project": true,
              "project_name": "Sandbox task41", "billing_account": "<결제 계정 ID>", "folder_id": "<폴더 ID>"},
  "data": {"manage": true, "bigquery_dataset": "task41_main", "gcs_bucket": "gcp-sbx-edp-task41-data"},
  "workload": {
    "area": "general", "namespace": "sbx-general-task41", "running": true,
    "cpu": 4, "memory_gib": 16,
    "storage": {"size_gb": 100, "zone": "asia-northeast3-a"},
    "containers": [{"name": "jupyter", "image": "<저장소>/<이미지>@sha256:<digest>",
                    "hub_port": 8081, "host": "sbx.sonmap.net", "base_path": "/general/task41/"}],
    "packages": {"pip": ["pandas==2.2.2"]},
    "schedule": {"stop": "20:00"}
  }
}
```

### 5-3. 자원 업데이트 (CPU · 메모리 · 디스크 · 이미지 · 과제원)

| 항목 | 내용 |
|---|---|
| 절차 | `GET /tasks/<task>` → 값 수정 → `UPDATE` (4장) |
| 수정 항목 | `workload.cpu`, `workload.memory_gib`, `workload.storage.size_gb`, `workload.containers[0].image`, `identity.members[]` |
| Pod 여러 개 | `workload.pods[<i>].cpu` 등 Pod 별로 수정 |
| 응답 | `202` → 조회 |
| 사용자 안내 | 적용 시 Pod 가 재시작되어 열려 있던 노트북 세션이 끊김. 디스크의 파일 · 패키지는 유지 |
| 검사 | 메모리는 CPU 의 1 ~ 8배. 디스크는 현재 값 이상 |

### 5-4. 중지 · 기동

| 항목 | 내용 |
|---|---|
| 절차 | `GET /tasks/<task>` → `workload.running` 을 `false`/`true` 로 → `UPDATE` |
| Pod 별 | `workload.pods[<i>].running` 수정 (Pod 여러 개 과제) |
| 응답 | `200`, `"mode": "direct"`, 수 초 안에 끝남 |
| 확인 | `GET /tasks/<task>/resources` 에서 Pod 가 사라지거나(중지) `Running`(기동) |
| 보장 | 중지해도 디스크 · 접속 주소 유지. 기동 시 같은 디스크로 시작 |
| GPU VM | 같은 방식. VM 이 중지 · 시작됨 |

### 5-5. 일괄 중지 · 기동

| 항목 | 내용 |
|---|---|
| JSON | `action: SCALE`. 예시 `v21-scale-tasks.json`(과제 지정), `v21-scale-all.json`(전체) |
| 대상 지정 | `tasks: ["task01", …]` 또는 `selector: {"all": true}` · `{"area": "sa"}` 중 하나 |
| 예외 | `selector` 로 종료하면 자동 종료 예외 과제는 빠짐 (`"exclude_exempt": false` 로 포함) |
| 응답 | `200`, `status` = `SUCCEEDED` · `PARTIAL` · `FAILED`, `tasks[]` 에 과제별 `OK` · `UNCHANGED` · `SKIPPED_EXEMPT` · `FAILED` |
| 과제 문서 | 각 과제 문서의 `running` 도 플랫폼이 함께 고침 (`document_version` + 1) |

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-SCALE-20261201200000-1A2B",
  "requested_by": "scheduler@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "SCHEDULE-20261201", "approved_at": "2026-12-01T11:00:00Z"},
  "action": "SCALE",
  "selector": {"all": true, "exclude_exempt": true},
  "workload": {"running": false},
  "reason": "20:00 자동 종료"
}
```

### 5-6. 시작 · 종료 시각, 자동 종료 예외

| 항목 | 내용 |
|---|---|
| 저장 | 과제 문서 `workload.schedule` 에 `stop`, `start`(HH:MM), `days[]`(MON ~ SUN), `exempt_until`(날짜), `exempt_reason` |
| 변경 | `UPDATE` (바로 적용, 수 초) |
| 실행 주체 | **현재는 포탈**: 5분마다 `GET /tasks` 로 시각이 된 과제를 모아 `SCALE` 1건으로 요청 |
| 규칙 | 종료는 과제마다 하루 1번. 종료 후 사용자가 다시 켜면 그날은 그대로 둠. 예외 만료일이 오늘 이후면 종료 안 함 |
| 참조 코드 | `06.portal/documents.py` 의 `due_actions`, `06.portal/scheduler.py` |
| 승인 | 예외 신청 → 승인은 포탈의 업무 흐름. 승인되면 `exempt_until` 을 넣어 `UPDATE` |

> 예약 실행을 플랫폼(Cloud Scheduler)으로 옮기면 포탈은 `schedule` 값만 넣으면 됨. 결정 필요 (7장).

### 5-7. pip 패키지

| 항목 | 내용 |
|---|---|
| 수정 항목 | `workload.packages.pip[]` (예: `pandas==2.2.2`), `upgrade_pip`, `index_url` (생략하면 플랫폼 PyPI 저장소) |
| 적용 | `UPDATE` → Pod 재시작 시 데이터 디스크에 설치, 노트북에서 바로 import |
| 입력 검사 | 패키지 이름 형식만 허용 (공백 · `;` · `$` 등 거절). 100개 이하 |
| 결과 | `GET /requests/<번호>` 의 `packages[]` (`ok`, `exit_code`, `message`) 와 `warnings[]`. 현재 상태는 `GET /tasks/<task>/resources` 의 `pods[].packages` |
| 저장소 | Pod 는 인터넷에 나가지 못함. 플랫폼 PyPI 저장소(Artifact Registry 원격 저장소) 또는 사내 미러(`index_url`)에서 설치 |
| 유지 | 목록에서 빼도 이미 설치된 패키지는 남음 |

### 5-8. 이미지 생성 (관리자 패키지 · 파이썬 버전)

| 항목 | 내용 |
|---|---|
| JSON | `action: BUILD_IMAGE`. 예시 `v21-image-build.json` |
| 입력 | `image.name`, `image.tag`, `image.base`(바탕 이미지 digest), `image.pip[]`, `image.apt[]`, `image.description` |
| 응답 | `202` → 조회. 완료 시 `image.uri` (`…/sbx-user-<name>@sha256:…`) |
| 적용 | 받은 `image.uri` 를 과제 문서 `containers[0].image` 에 넣어 `UPDATE` |
| 목록 | `GET /images` (이름 · 태그 · 주소 · 수정 시각) |
| 승인 | 빌드는 요청 즉시 실행됨. 승인이 필요하면 포탈이 승인 후에 요청 |
| 파이썬 버전 | 파이썬 버전은 바탕 이미지가 정함. 버전별 바탕 이미지 목록은 플랫폼이 제공 (준비 중) |

### 5-9. GPU VM

| 항목 | 내용 |
|---|---|
| JSON | 신규 생성 문서에서 `workload.compute: "vm"`, `workload.gpu: {"type", "count"}`, `workload.vm: {"machine_type", "boot_image"}`. 예시 `v21-task41-gpu-vm.json` |
| 빼는 항목 | `cpu`, `memory_gib`, `containers`, `packages` |
| 선택 목록 | GPU 모델과 영역 조합 (아래). 영역은 `workload.storage.zone` |
| 접속 | ALB 를 거치지 않음. `GET /tasks/<task>/resources` 의 `vm.internal_ip` 로 안내 |
| 시작 · 종료 | 5-4 와 같음 |

| GPU 모델 (`gpu.type`) | 서울 리전 영역 |
|---|---|
| `nvidia-tesla-t4` | `asia-northeast3-b`, `asia-northeast3-c` |
| `nvidia-l4` | `asia-northeast3-a`, `asia-northeast3-b` |

### 5-9-1. GKE Pod GPU (선택 · 장착 · 교체 · 제거)

GPU VM 과 별개로, 일반 GKE Pod 과제에 GPU 를 붙이는 방식. `workload.gpu` 가 없으면 일반(Balanced) 그룹, 있으면 GPU 그룹.

| 할 일 | 방법 |
|---|---|
| 선택 목록 · 가격표 | `GET /gpus` → `enabled=true` 인 모델만 표시 · `counts` 로 개수 제한 · `hourly_usd_per_gpu × 개수` 로 시간당 참고 비용 표시 (`price_basis` 문구 함께) |
| 장착 | UPDATE (또는 CREATE) 에 `"gpu": {"type": "nvidia-l4", "count": 1}` |
| 교체 · 개수 변경 | UPDATE 에서 `workload.gpu` 값 변경 |
| 제거 | UPDATE 에서 `workload.gpu` 항목 삭제 |
| 존 확인 | 과제 `storage.zone` 이 그 GPU 의 `zones` 에 있어야 함 (없으면 400). 목록에서 미리 비활성 처리 권장 |

세 경우 모두 Pod 가 다시 시작되고 데이터 디스크는 유지됨. 바뀐 단계만 적용되어 50-workload 단계만 실행됨. GPU Pod 는 노드 단위 과금이므로 화면에 "쓰지 않을 때는 종료" 안내를 넣음.

### 5-10. Pod 여러 개 (과제원별 환경)

| 항목 | 내용 |
|---|---|
| JSON | `workload.pods[]`. Pod 마다 `name`, `owner`, `running`, `cpu`, `memory_gib`, `storage`, `containers[]`, `packages` |
| 접속 주소 | Pod 마다 `/<area>/<task>/<pod>/` |
| Pod 추가 | 현재 문서의 `pods[]` 에 항목을 더해 `UPDATE` |
| Pod 중지 | 해당 Pod 의 `running: false` (삭제는 불가) |
| 권한 | 과제원은 `owner` 가 자기인 Pod 만 바꾸도록 포탈이 제한 |

### 5-11. 기존 과제 이관 · 종료 과제 복원

| 항목 | 내용 |
|---|---|
| JSON | `task.origin: "MIGRATED"`, `workload.storage.existing_disk: "<디스크 이름>"`, 프로젝트 · 그룹 · 데이터는 `manage: false` |
| 선행 | VM 스냅샷 → 디스크 생성은 **현재 플랫폼 담당이 스크립트로 수행** (`05.migration`). 포탈은 디스크 이름을 받아 요청 |
| 포탈 화면 | 이관 대상 선택, 디스크 이름 입력, 결과 확인 |

---

## 6. 포탈 개발 수준

요구사항 분석표의 "포탈 추가 개발" 항목을 개발 주체별로 나눔.

| 구분 | 뜻 |
|---|---|
| 포탈 단독 | 플랫폼 호출 · JSON 이 이미 있음. 포탈 화면 · 로직만 개발 |
| 플랫폼 선행 | 플랫폼 기능이 먼저 있어야 포탈 화면을 만들 수 있음 |
| 포탈 업무 | 플랫폼과 무관한 포탈 고유 업무 (인증 · 승인 등) |

| 번호 | 개발 항목 | 구분 | 난이도 | 포탈이 쓰는 호출 · JSON | 플랫폼 선행 작업 |
|---|---|---|---|---|---|
| 1 | 인증 · 보안 (SSO, HTTPS) | 포탈 업무 | 중 | — | 없음 |
| 2 | 승인 절차 (신청 · 이미지 · 예외) | 포탈 업무 | 중 | 승인 후 `approval` 채워 요청 | 없음 |
| 3 | 연동 기본 (업로드 · 호출 · 조회 · 이력) | 포탈 단독 | 중 | ①②③ 전체 | 없음 |
| 4 | 과제 목록 · 상세 · 상태 확인 | 포탈 단독 | 하 | `GET /tasks`, `/tasks/<task>`, `/resources` | 없음 |
| 5 | 신규 생성 화면 (규격 · 파이썬 버전 선택) | 포탈 단독 | 중 | `CREATE` | 파이썬 버전별 바탕 이미지 목록 |
| 6 | 자원 업데이트 화면 | 포탈 단독 | 하 | `UPDATE` (`cpu`, `memory_gib`, `storage`, `image`, `members`) | 없음 |
| 7 | 중지 · 기동 버튼 | 포탈 단독 | 하 | `UPDATE` (`running`) | 없음 |
| 8 | 일괄 중지 · 기동 | 포탈 단독 | 하 | `SCALE` | 없음 |
| 9 | 시작 · 종료 시각, 예외 입력 | 포탈 단독 | 하 | `UPDATE` (`schedule`) | 없음 |
| 10 | 예약 실행 (시각이 되면 시작 · 종료) | 포탈 단독 (결정 필요) | 중 | `GET /tasks` + `SCALE` | 플랫폼으로 옮기면 포탈 개발 없음 |
| 11 | pip 패키지 입력 | 포탈 단독 | 하 | `UPDATE` (`packages`) | 없음 |
| 12 | pip 설치 결과 표시 | 포탈 단독 | 하 | `GET /requests/<번호>` (`packages`, `warnings`), `/resources` (`pods[].packages`) | 없음 (Test04 에 추가됨) |
| 13 | 이미지 생성 · 목록 | 포탈 단독 | 중 | `BUILD_IMAGE`, `GET /images` | 없음 |
| 14 | 이미지 설명 · 파이썬 버전 · 포함 패키지 표시 | 플랫폼 선행 | 하 | `GET /images` | 이미지 정보(라벨) 제공 |
| 15 | 개인별 Pod (생성 · Pod 별 시작 · 종료 · 규격) | 포탈 단독 | 중 | `UPDATE` (`pods[]`) | 없음 |
| 16 | GPU VM 신청 · 접속 주소 | 포탈 단독 | 하 | `CREATE` (`compute: vm`), `/resources` | GPU 할당량 · 서브넷 준비 |
| 17 | 전체 과제 자원 합산 현황 | 포탈 단독 (플랫폼 권장) | 중 | `/tasks/<task>/resources` × 과제 수 | 합산 조회 API 권장 |
| 18 | 과제별 자원 상한 · 잔여량 | 플랫폼 선행 | 중 | (미제공) | 상한 항목 · 잔여량 조회 |
| 19 | 과거 자원 사용 이력 | 플랫폼 선행 | 중 | (미제공) | 사용량 내보내기 또는 조회 API |
| 20 | 이관 · 복원 신청 | 플랫폼 선행 | 중 | `CREATE` (`origin: MIGRATED`) | 스냅샷 → 디스크 단계의 API 화 |
| 21 | 운영이관 신청 | 결정 필요 | — | — | SSM 적용 · 범위 결정 |

난이도: 하 = 기존 화면에 항목 · 버튼 추가, 중 = 새 화면 또는 업무 흐름, 상 = 없음.

**포탈 단독으로 바로 개발 가능한 범위: 3 ~ 13, 15, 16, 17.**
신규 생성 · 자원 업데이트 · 중지 · 기동 · 상태 확인은 모두 이 범위에 들어감.

---

## 7. 결정 · 협의 필요 사항

| 번호 | 항목 | 선택지 | 영향 |
|---|---|---|---|
| 1 | 예약 실행 주체 | (가) 포탈 (현재 참조 구현) (나) 플랫폼 Cloud Scheduler | (나)면 포탈 6장 10번 개발 없음 |
| 2 | 포탈 서버 위치 · 인증 | GCP VM / 사내 서버(WIF) / 키 파일 | 2-2 의 설정 방법 |
| 3 | Cloud Run 네트워크 | 공개 + IAM / 내부 전용 | 포탈 서버의 네트워크 경로 |
| 4 | 과제 종류 4번째 표기 | 영문 이름 확정 | `workload.area`, URL |
| 5 | 이름 규칙 | 운영 명명 규칙 | 2-4 표 전체 |
| 6 | 결과 전달 방식 | (가) 포탈이 조회 (현재) (나) 플랫폼이 포탈로 통지(Webhook · Pub/Sub) | (나)면 포탈에 수신 API 필요 |
| 7 | 이름 자동 생성 | 이름 규칙 항목(2-4)을 플랫폼이 채우는 짧은 요청 형식 | 포탈 JSON 작성량 감소 |

---

## 8. 개발 · 시험 방법

| 단계 | 방법 |
|---|---|
| 규격 검사 | JSON Schema 파일 3개로 포탈에서 미리 검사 (선택) |
| 연동 시험 | 시험 환경 Provisioner 에 요청. 시험용 호출 계정은 플랫폼 담당이 발급 |
| 명령어 시험 | `03.sandbox_deploy/submit-request.sh`, `update-task.sh`, `provisioner-get.sh` 가 포탈과 같은 호출을 함 (`04.tests/e2e-test/README.md`) |
| 참조 화면 | `06.portal` (Flask). 화면 흐름 · JSON 생성 로직 참고용 |
| 참조 코드 | `portal_client.py` — 업로드 · 호출 · 조회 · 문서 갱신 |

참조 코드 사용 예.

```python
from portal_client import SandboxClient, SandboxError

client = SandboxClient("https://run-sbxtest01-provisioner-xxxx-an.a.run.app", "gcp-sbx-gke01-sbxtest01-requests")

# 상태 확인
for task in client.list_tasks():
    print(task["task"], task["running"], task["urls"])

# 중지 (바로 적용)
document = client.get_task("task01")["document"]
document["workload"]["running"] = False
print(client.submit(client.as_update(document, requested_by="user01@sonmap.net"))["status"])   # SUCCEEDED

# 자원 변경 (배포)
document = client.get_task("task01")["document"]
document["workload"]["cpu"], document["workload"]["memory_gib"] = 16, 64
accepted = client.submit(client.as_update(document, requested_by="user01@sonmap.net"))       # ACCEPTED
try:
    result = client.wait(accepted["request_id"])                                                  # SUCCEEDED / FAILED
except SandboxError as error:
    print("거절 또는 오류:", error)
```

---

## 9. 데이터 구조

플랫폼은 SQL DB 를 쓰지 않음. 플랫폼 상태는 GCS 두 버킷의 파일이며 API 로만 읽음.
과제 정보의 기준은 플랫폼의 과제 문서(`tasks/<task>/applied-request.json`)이고, 포탈 DB 의 과제 목록은 사본임.
시험 포탈 `/api-docs` 화면의 "데이터 구조" · "포탈 DB 테이블" 과 같은 내용임.

```mermaid
flowchart TB
  subgraph PORTAL["포탈 영역 · 포탈 담당"]
    direction LR
    UI["포탈 화면 · 예약 실행기"] -- "결과 저장 · 과제 사본 갱신" --> PDB[("포탈 DB · PostgreSQL<br/>users · tasks 사본<br/>requests · schedule_runs")]
  end
  subgraph BOUNDARY["연동 지점 · 포탈이 쓰고 플랫폼이 읽음"]
    REQ["요청 버킷 · GCS<br/>approved/&lt;request_id&gt;/request.json"]
    API["Provisioner API · Cloud Run<br/>POST /provision · GET /requests · /tasks · /images"]
  end
  subgraph PLATFORM["플랫폼 영역 · 플랫폼 담당 · SQL DB 없음"]
    direction LR
    CB["Cloud Build · Infra Manager<br/>프로젝트 · GKE · ALB 생성"]
    subgraph BUNDLE["번들 버킷 · GCS · 플랫폼 상태"]
      DOC["tasks/&lt;task&gt;/applied-request.json<br/>과제 문서 · 기준"]
      HIS["requests/&lt;id&gt;/…<br/>요청별 처리 기록"]
    end
  end
  UI -- "① 업로드" --> REQ
  UI -- "② 처리 요청 · ③ 조회" --> API
  API -- "응답 JSON" --> UI
  REQ -- "읽기" --> API
  API -- "배포" --> CB
  API -- "바로 적용 · 기록" --> BUNDLE
  CB -- "완료 후 갱신" --> BUNDLE
  BUNDLE -- "조회 응답의 근거" --> API
```

| 위치 | 쓰는 쪽 | 읽는 쪽 | 내용 |
|---|---|---|---|
| `gs://<요청 버킷>/approved/<request_id>/request.json` | 포탈 | Provisioner | 승인된 요청 JSON 원본. 덮어쓰기 금지 |
| `gs://<번들 버킷>/tasks/<task>/applied-request.json` | 플랫폼 | `GET /tasks` · `/tasks/{task}` | 과제 문서 현재 상태. 과제 정보의 기준 |
| `gs://<번들 버킷>/requests/<request_id>/…` | 플랫폼 | `GET /requests/{id}` | 요청별 처리 기록 (접수 · 결과 · pip 결과) |
| 포탈 DB | 포탈 | 포탈 | 계정 · 요청 이력 · 과제 사본 · 예약 실행 기록. 플랫폼은 읽지 않음 |

### 9-1. 참조 포탈 DB (06.portal · PostgreSQL)

실제 포탈은 사내 체계에 맞게 따로 설계함. 플랫폼 연동에 꼭 필요한 것은 요청 이력(`request_id` · `payload` · `status` · `result`)과 과제원 매핑뿐임.

```mermaid
erDiagram
    users {
        TEXT email PK "로그인 ID"
        TEXT password_hash "비밀번호 해시"
        TEXT role "admin 또는 member"
        TEXT created_at "생성 시각"
    }
    tasks {
        TEXT task PK "과제 이름"
        TEXT area "general sa com"
        TEXT display_name "표시 이름"
        TEXT compute "gke 또는 vm"
        INTEGER running "1 실행 0 종료"
        TEXT members "과제원 JSON 배열"
        TEXT summary "GET tasks 요약 JSON"
        TEXT synced_at "동기화 시각"
    }
    requests {
        TEXT request_id PK "요청번호"
        TEXT action "CREATE UPDATE SCALE BUILD_IMAGE"
        TEXT task FK "대상 과제"
        TEXT requested_by FK "요청 계정"
        TEXT status "진행 상태"
        TEXT note "화면 메모"
        TEXT payload "요청 JSON 원본"
        TEXT result "마지막 응답 JSON"
        TEXT created_at "요청 시각"
        TEXT updated_at "갱신 시각"
    }
    schedule_runs {
        TEXT task PK "과제 이름"
        TEXT day PK "날짜"
        TEXT kind PK "start 또는 stop"
        TEXT request_id FK "보낸 SCALE 요청"
    }
    users ||--o{ requests : "요청함"
    tasks ||--o{ requests : "대상"
    requests ||--o{ schedule_runs : "예약 실행"
    users }o--o{ tasks : "members 로 소속"
```

| 테이블 | 용도 |
|---|---|
| `users` | 포탈 계정 · 권한 (admin 운영자, member 과제원). 실제 포탈은 사내 SSO 로 대체 |
| `tasks` | `GET /tasks` 결과 사본. 동기화 때마다 통째로 다시 채움 |
| `requests` | 보낸 요청과 마지막 결과. 진행 중이면 `GET /requests/{id}` 로 갱신. `REJECTED` 는 포탈 전용 (② 가 400) |
| `schedule_runs` | 예약 실행기가 같은 날 같은 시작 · 종료를 두 번 하지 않도록 남기는 기록 |

컬럼별 설명은 시험 포탈 `/api-docs#db` 화면 참고. 외래 키 제약은 걸지 않음 (`tasks` 는 다시 채우는 사본).

---

## 10. 신청 형식 3종 · 이전 과제 (포탈 화면 → JSON)

시험 포탈 `06.portal` 의 과제 신청 화면이 만드는 JSON. 실제 포탈도 같은 구조로 만들면 됨. 화면 · JSON 검사는 `04.tests/test_portal_formats.py` 가 플랫폼 규격 · 검사로 확인함.

| 신청 | `task.origin` | `workload` | 접속 주소 · 포트 | 디스크 |
|---|---|---|---|---|
| A. 1 Pod · 1 컨테이너 | NEW · MIGRATED | `cpu` · `memory_gib` · `storage` · `containers[1]` | `/<area>/<task>/` · 8081 | `storage` 1개 |
| B. 1 Pod · 여러 컨테이너 | NEW · MIGRATED | `cpu` · `memory_gib` · `storage` · `containers[n]` (CPU · 메모리는 모두 지정해 합을 맞추거나 모두 생략) | `/<area>/<task>/<컨테이너>/` · 8081, 8082 … (최대 8089) | `storage` 1개를 함께 씀 |
| C. 사용자별 Pod | NEW · MIGRATED | `pods[n]` (`name` · `owner` · `cpu` · `memory_gib` · `storage` · `containers[1]`) · 최상위 `cpu` · `storage` · `containers` 없음 | `/<area>/<task>/<pod>/` · 8081 | Pod 마다 `storage` |

| 이전 과제 (MIGRATED) | 값 |
|---|---|
| `identity.manage_group` · `project.manage` · `data.manage` | `false` (기존 것 사용 · 실행 단계는 `50-workload` 하나) |
| `identity.jupyter_gsa` | 기존 서비스 계정, `create: false` |
| `storage.existing_disk` | GKE 프로젝트에 만들어 둔 PD 이름 (C 는 Pod 마다) → 플랫폼이 정적 PV · PVC 생성 |
| `workload.hub_config` | 이미지에 JupyterHub 가 없으면 `IMAGE` + `containers[].command` · `args` (예: `jupyter lab --port=8081 --ServerApp.base_url=/<area>/<task>/`) |
| `containers[].env` | VM 의 `docker run -e` 값 (예: `DLK_SBX_PORT`). 플랫폼 이름 (`PATH` · `HOME` · `PYTHONPATH` · `PIP_*` · `JUPYTERHUB_*` · `SANDBOX_*` 등) 은 쓸 수 없음 |
| `workload.host_aliases` | VM 의 `--add-host` (예: LDAP) · `[{"ip": "172.31.94.24", "hostnames": ["…"]}]` |
| `workload.hostname` · `pods[].hostname` | 이미지 안 스크립트가 호스트 이름으로 과제코드를 구할 때 |
| `workload.notebook_pip` | 노트북 `pip install` 위치: `user` (과제원 홈 · 권장) · `task` (과제 공용) · `image` (생략 시 · 재시작하면 사라짐) |
| `repository.create` | 과제 Git 저장소 (플랫폼 Git 설정 시). 결과는 `GET /tasks/<과제>` 의 `repository` (`status` · `web_url`) |

사전 점검 · 과제 이미지 (`2.3-과제코드` digest) 는 `05.migration/00_precheck.py` 로 먼저 확인함.

---

## 11. 선택 기능 (2.1 호환 · 개선 ③~⑩)

기존 과제 문서 · SCALE · BUILD_IMAGE 형식은 바뀌지 않음. 아래는 **쓰고 싶을 때만** 보내는 별도 문서(`task-operation.schema.json`)와 응답 값. 업로드 → `POST /provision` → `GET /requests/<요청번호>` 순서는 같음.

| action | 필수 값 | 하는 일 | 응답 |
|---|---|---|---|
| `ARCHIVE` | `task` · (`options.snapshot`, 기본 true) | 중지 → 데이터 디스크 스냅샷 → ALB 경로 제거. 과제 문서 `lifecycle.status = ARCHIVED` | 202 · 결과 `result.snapshots` |
| `DELETE` | `task` | ARCHIVE + 백엔드 · Deployment · Service 삭제, 워크로드 배포 기록 해제(ABANDON). 프로젝트 · 데이터 · 디스크는 남김 | 202 · `lifecycle.status = DELETED` |
| `RETRY` | `retry_of` (FAILED 요청) | 같은 문서를 이 요청 번호로 다시 실행 | 202 · `retry_of` |
| `UPGRADE` | `tasks` 또는 `selector` (`all` · `area`) · (`force`) | 적용된 과제를 최신 릴리스로 다시 적용. 과제마다 UPDATE `<요청>-U001…` | 202 · `status: DISPATCHED` · `tasks[].request_id` |

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-ARCTASK01-20261202010000-1A2B",
  "requested_by": "admin@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-0001", "approved_at": "2026-12-02T01:00:00Z"},
  "action": "ARCHIVE",
  "task": "task01",
  "options": {"snapshot": true},
  "reason": "과제 만료"
}
```

| 포탈이 처리할 것 | 방법 |
|---|---|
| 보관된 과제 복원 | 현재 문서를 읽어 `workload.running = true` 로 UPDATE (빌드로 적용 · ALB 경로 다시 연결). `lifecycle` 은 보내도 무시됨 |
| 보관 · 삭제된 과제 표시 | `GET /tasks` 의 `lifecycle` (`ACTIVE` · `ARCHIVED` · `DELETED`) |
| 만료 안내 | `GET /tasks` 의 `expires_on` 이 7일 이내 → 안내 · 연장(UPDATE `task.expires_on`) 또는 ARCHIVE |
| 사전 점검 | CREATE · UPDATE 가 400 `preflight failed: …` 로 거절되면 그 문장을 입력 화면에 표시. 권한 부족은 응답 `warnings` (경고 표시) |
| 완료 알림 (선택) | 조회 대신 Pub/Sub 구독. data = `{request_id, action, status, task, urls, error, warnings}`, attributes = `request_id` · `action` · `status` · `task` |
| 운영 점검 (관리자 화면) | `GET /queue` · `GET /alb/check` · `POST /drift` · `GET /drift` · 주기 호출 `POST /tick` (5분) |

