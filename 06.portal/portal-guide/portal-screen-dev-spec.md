# 포탈 화면별 개발 명세

포탈 개발자가 화면을 만들 때 쓰는 문서임
화면마다 **화면 모습 · 화면 항목과 JSON 의 대응 · 읽는 API 와 응답 JSON · 보내는 요청 JSON · DB 처리** 를 적음
화면은 시험 포탈 (참조 구현) 캡처이며, 실제 포탈은 사내 화면 표준에 맞춰 다시 만듦

| 함께 볼 문서 | 내용 |
|---|---|
| [portal-developer-start.md](portal-developer-start.md) | 전체 흐름 · 지킬 규칙 · Java 연동 클라이언트 · DB 표 DDL |
| [README.md](README.md) | 연동 개발 가이드 (세부 규칙 · 기능별 설명) |
| [openapi.json](openapi.json) | API 명세 (Swagger · Postman 으로 가져오기) |
| `03.sandbox_deploy/03.1.request/*.schema.json` · `examples/` | 요청 JSON 규격 · 예시 |

주소 · 이름은 시험 환경 값 (`sonmap.net` · `sbxtest01`) 임

## 0. 공통

### 0-0. 전체 그림

**① 구성도: 포탈 · VPC · GKE 프로젝트**
포탈은 요청 버킷 (GCS) 업로드와 Cloud Run 호출만 함 · 그 뒤 인프라 생성은 플랫폼이 처리함 · 과제원은 내부 ALB 로 노트북에 접속함

<a href="screens/20-portal-vpc-gke-flow.png"><img src="screens/20-portal-vpc-gke-flow.png" width="900"></a>

**② 처리 순서: 신청 → 업로드 → 호출 → 조회**
바로 적용 (200) · 배포 (202 후 조회) · 거절 (400) 세 경우로 나뉨

<a href="screens/21-portal-request-sequence.png"><img src="screens/21-portal-request-sequence.png" width="900"></a>

**③ 포탈 DB 구조 (PostgreSQL)**
요청 이력 (`sbx_request`) 과 과제원 매핑 (`sbx_task_member`) 이 핵심임 · 과제 표는 플랫폼에서 읽어 온 사본임

<a href="screens/22-portal-db-erd.png"><img src="screens/22-portal-db-erd.png" width="900"></a>

### 0-1. 모든 쓰기 요청의 처리 순서

| 순서 | 처리 | DB |
|---|---|---|
| 1 | 로그인 사용자 권한 검사 (운영자 또는 그 과제의 과제원) | `sbx_task_member` 조회 |
| 2 | 요청번호 발급 `REQ-<과제 대문자>-<UTC yyyyMMddHHmmss>-<16진 4자>` | — |
| 3 | 요청 JSON 작성 (아래 봉투 + 화면별 내용) | — |
| 4 | 요청 이력 저장 | `INSERT sbx_request (status = 'CREATED')` |
| 5 | ① 업로드 `gs://<요청 버킷>/approved/<요청번호>/request.json` (이미 있으면 실패) | — |
| 6 | ② `POST /provision {"request_id": "<요청번호>"}` | — |
| 7 | 응답 저장: 200 → 결과 상태 · 202 → `ACCEPTED`/`WAITING` · 400 → `REJECTED` + 사유 | `UPDATE sbx_request` |
| 8 | 202 인 요청은 스케줄러가 30 ~ 60초마다 ③ `GET /requests/<요청번호>` | `UPDATE sbx_request` |
| 9 | `SUCCEEDED` 이면 과제 사본 갱신 | `sbx_task` · `sbx_task_member` 다시 채움 |

### 0-2. 요청 봉투 (모든 요청 JSON 의 앞부분)

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-TASK41-20261201093000-7F3A",
  "requested_by": "user01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-2026-0101", "approved_at": "2026-12-01T00:30:00Z"},
  "action": "CREATE"
}
```

| 항목 | 값 | 출처 |
|---|---|---|
| `request_id` | 새로 발급 · 한 번만 사용 | 포탈 |
| `requested_by` | 로그인 사용자 이메일 | 세션 |
| `approval.approval_id` · `approved_at` | 승인 번호 · 승인 시각 (UTC) | 포탈 결재 (`sbx_application`) |
| `action` | `CREATE` · `UPDATE` · `SCALE` · `BUILD_IMAGE` · `ARCHIVE` · `DELETE` · `RETRY` · `UPGRADE` | 화면 |

### 0-3. 공통 SQL

```sql
-- 4. 요청 이력 저장
INSERT INTO sbx_request (request_id, action, task, requested_by, status, note, payload)
VALUES (:request_id, :action, :task, :user, 'CREATED', :note, CAST(:payload AS jsonb));

-- 7 · 8. 응답 저장
UPDATE sbx_request SET status = :status, result = CAST(:result AS jsonb), updated_at = now()
WHERE request_id = :request_id;

-- 8. 스케줄러가 조회할 요청
SELECT request_id, task FROM sbx_request
WHERE status NOT IN ('SUCCEEDED','FAILED','PARTIAL','REJECTED','DISPATCHED','SUPERSEDED')
ORDER BY created_at;

-- 9. 과제 사본 갱신 (GET /tasks 결과 한 건)
INSERT INTO sbx_task (task, area, display_name, compute, running, summary, synced_at)
VALUES (:task, :area, :display_name, :compute, :running, CAST(:summary AS jsonb), now())
ON CONFLICT (task) DO UPDATE SET area = EXCLUDED.area, display_name = EXCLUDED.display_name,
  compute = EXCLUDED.compute, running = EXCLUDED.running, summary = EXCLUDED.summary, synced_at = now();

-- 9. 과제원 매핑 (GET /tasks/{task} 의 document.identity.members)
DELETE FROM sbx_task_member WHERE task = :task;
INSERT INTO sbx_task_member (task, email) VALUES (:task, :email);   -- 과제원 수만큼
```

표 정의 (DDL) 는 [portal-developer-start.md](portal-developer-start.md) 8장

### 0-4. 화면 목록

| 번호 | 화면 | 읽기 | 쓰기 |
|---|---|---|---|
| P1 | 과제 목록 | `sbx_task` · `sbx_application` | 시작 · 종료 (`UPDATE`) · 일괄 (`SCALE`) |
| P2 | 과제 상세 | `GET /tasks/{task}` · `/resources` · `sbx_request` | — |
| P3 | 과제 신청 | `GET /images` · `/gpus` | 임시 저장 · 승인 요청 (DB) → 승인 후 `CREATE` |
| P4 | 과제 변경 | `GET /tasks/{task}` · `/images` · `/gpus` | `UPDATE` |
| P5 | 요청 이력 · 요청 상세 | `sbx_request` · `GET /requests/{id}` | `RETRY` |
| P6 | 이미지 | `GET /images` | `BUILD_IMAGE` |
| P7 | 종료 · 보관 · 삭제 | `GET /tasks/{task}` | `ARCHIVE` · `DELETE` |
| P8 | 과제 이전 | `GET /images` | `CREATE` (`origin` = `MIGRATED`) |
| P9 | 운영 점검 | `GET /queue` · `/alb/check` · `/drift` | `POST /tick` · `POST /drift` · `UPGRADE` |

---

## P1. 과제 목록

<a href="screens/02-sandbox-list.png"><img src="screens/thumbs/02-sandbox-list.png" width="420"></a>

### 화면 항목

| 화면 항목 | 값의 출처 |
|---|---|
| 과제코드 · Sandbox명 | `sbx_task.task` · `display_name` (신청 중이면 `sbx_application.task_code` · `form.display_name`) |
| 수행부서 · 대표관리자 · 대행여부 · 분석데이터유형 · 요청일 | `sbx_application.form` (포탈 고유 정보 · 플랫폼에 없음) |
| 과제진행단계 | 신청서 상태와 과제 사본으로 계산 (아래 표) |
| 디스크 존 · GPU | `summary.pods[]` · 과제 문서 `workload.storage.zone` · `workload.gpu` |
| Jupyter 실행 중 / 종료 | `sbx_task.running` |
| 열기 | `summary.urls[0]` |

| 과제진행단계 | 조건 |
|---|---|
| 임시저장 · 승인대기 · 반려 | `sbx_application.status` = `DRAFT` · `REQUESTED` · `REJECTED` (과제 사본 없음) |
| 발의 | 승인됨 · `CREATE` 요청 진행 중 |
| 실패 | `CREATE` 요청이 `FAILED` · `REJECTED` · `PARTIAL` |
| 분석 | 과제 사본 있음 · `summary.lifecycle` = `ACTIVE` |
| 보관 · 삭제 | `summary.lifecycle` = `ARCHIVED` · `DELETED` |

### 읽기

```sql
-- 운영자: 전체 · 과제원: 자기 과제만
SELECT t.task, t.display_name, t.area, t.running, t.summary, a.form, a.status AS application_status
FROM sbx_task t
LEFT JOIN sbx_application a ON a.task_code = t.task
WHERE :is_admin OR t.task IN (SELECT task FROM sbx_task_member WHERE email = :user)
ORDER BY t.task;
```

"목록 새로 읽기" 와 주기 동기화 (5 ~ 10분) 는 `GET /tasks` 를 불러 `sbx_task` 를 다시 채움

```json
{"tasks": [{
  "task": "task01", "area": "general", "display_name": "Test task01 (general)",
  "project_id": "gcp-sbx-edp-task01", "namespace": "sbx-general-task01",
  "running": true, "compute": "gke",
  "urls": ["https://sbx.sonmap.net/general/task01/"],
  "expires_on": "2026-12-31", "document_version": 48, "request_id": "REQ-TASK01-20261207063721",
  "schedule": {"stop": "22:00", "timezone": "Asia/Seoul"},
  "pods": [{"name": "", "running": true, "cpu": 2, "memory_gib": 16, "owner": ""}]
}]}
```

### 쓰기 ① 시작 · 종료 버튼

현재 문서를 읽어 `workload.running` 만 바꿔 `UPDATE` 로 보냄 · 응답 200 (수 초)

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-TASK01-20261207055940-D16E",
  "requested_by": "user01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "REQ-TASK01-20261207055940-D16E", "approved_at": "2026-12-07T05:59:40Z"},
  "action": "UPDATE",
  "document_version": 45,
  "task": {"…": "GET /tasks/task01 의 document 그대로"},
  "identity": {"…": "그대로"}, "project": {"…": "그대로"}, "data": {"…": "그대로"},
  "workload": {"…": "그대로", "running": false}
}
```

응답

```json
{"request_id": "REQ-TASK01-20261207055940-D16E", "status": "SUCCEEDED", "mode": "direct",
 "applied": [{"deployment": "jupyter", "replicas": 0}], "task": "task01", "running": false,
 "urls": ["https://sbx.sonmap.net/general/task01/"]}
```

- 같은 과제의 다른 변경이 배포 중이면 202 `WAITING` 이 옴 → 앞 배포가 끝나면 자동 적용되므로 계속 조회함
- 성공하면 `UPDATE sbx_task SET running = :running WHERE task = :task`

### 쓰기 ② 일괄 시작 · 종료

| 화면 항목 | JSON |
|---|---|
| 대상: 위에서 선택한 과제 | `"tasks": ["task01", "task02"]` |
| 대상: 전체 / 종류별 | `"selector": {"all": true}` / `{"area": "sa"}` |
| 자동 종료 예외 과제도 포함 | `"selector": {"all": true, "exclude_exempt": false}` |
| 일괄 종료 / 일괄 시작 | `"workload": {"running": false}` / `true` |
| 사유 | `"reason"` |

```json
{
  "schema_version": "2.1", "request_id": "REQ-SCALE-20261207110000-A1B2", "requested_by": "ops01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-2026-0200", "approved_at": "2026-12-07T11:00:00Z"},
  "action": "SCALE",
  "workload": {"running": false},
  "tasks": ["task01", "task02"],
  "reason": "야간 점검"
}
```

응답 200 · `status` 가 `PARTIAL` 이면 `tasks[]` 의 과제별 결과를 표로 보여 줌

---

## P2. 과제 상세

<a href="screens/03-task-detail.png"><img src="screens/thumbs/03-task-detail.png" width="270"></a> <a href="screens/06-data-management.png"><img src="screens/thumbs/06-data-management.png" width="270"></a> <a href="screens/07-iam-model-history.png"><img src="screens/thumbs/07-iam-model-history.png" width="270"></a>

### 읽기

| 화면 영역 | 출처 |
|---|---|
| 기본정보 (대표관리자 · 사업부서 · 분석데이터유형 · 목적 · 계획 · 첨부) | `sbx_application.form` |
| 과제 인원 | `document.identity.members` + `sbx_application.form.people` (부서 · 대행) |
| Sandbox 정보 · 데이터 관리 · 분석 모형 | `GET /tasks/{task}` 의 `document` |
| 자원 현황 보기 · Pod IP | `GET /tasks/{task}/resources` (버튼을 누를 때만 호출) |
| 진행 현황 | `SELECT … FROM sbx_request WHERE task = :task ORDER BY created_at DESC LIMIT 30` |

`GET /tasks/task01` 응답의 `document` (화면에 쓰는 항목)

```json
{
  "schema_version": "2.1", "action": "UPDATE", "document_version": 48,
  "request_id": "REQ-TASK01-20261207063721",
  "task": {"name": "task01", "display_name": "Test task01 (general)", "expires_on": "2026-12-31", "origin": "NEW"},
  "identity": {
    "group_email": "pgrp-gcp-dev-task01@sonmap.net", "manage_group": true,
    "members": ["user01@sonmap.net"],
    "jupyter_gsa": {"email": "sa-sbx-task01-notebook-1-user@gcp-sbx-edp-task01.iam.gserviceaccount.com", "create": true}
  },
  "project": {"manage": true, "project_id": "gcp-sbx-edp-task01"},
  "data": {"manage": true, "bigquery_dataset": "task01_main", "gcs_bucket": "gcp-sbx-edp-task01-data"},
  "workload": {
    "area": "general", "namespace": "sbx-general-task01", "running": true,
    "cpu": 2, "memory_gib": 16,
    "storage": {"size_gb": 100, "zone": "asia-northeast3-a"},
    "containers": [{"name": "jupyter",
      "image": "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform/sbx-user-jupyter-web@sha256:c7a8a124…",
      "hub_port": 8081, "host": "sbx.sonmap.net", "base_path": "/general/task01/"}],
    "packages": {"pip": ["tabulate==0.9.0"], "upgrade_pip": true},
    "schedule": {"stop": "22:00"}
  }
}
```

| 화면 항목 | `document` 경로 |
|---|---|
| 상태 (실행 중 / 종료) | `workload.running` |
| 방식 · 규격 | `workload.compute` (없으면 gke) · `workload.cpu` · `memory_gib` · `workload.gpu` |
| 문서 버전 · 마지막 요청 | `document_version` · `request_id` |
| 데이터 디스크 | `workload.storage.size_gb` · `zone` |
| 이 존에서 쓸 수 있는 GPU | `GET /gpus` 의 `gpus[]` 중 `zones` 에 그 존이 있고 `enabled` 인 것 |
| 접속 URL | `https://` + `containers[].host` + `containers[].base_path` |
| 프로젝트 · 그룹 · 서비스 계정 | `project.project_id` · `identity.group_email` · `identity.jupyter_gsa.email` |
| BigQuery · GCS · Namespace | `data.bigquery_dataset` · `data.gcs_bucket` · `workload.namespace` |
| 노트북 계정 · 홈 폴더 | `identity.members[]` 의 `@` 앞부분 · `/home/jupyter/<계정>` |
| 분석 모형 | `workload.containers[].image` · `workload.packages.pip` |

`GET /tasks/task01/resources` 응답

```json
{"task": "task01", "compute": "gke", "namespace": "sbx-general-task01",
 "pods": [{"name": "jupyter-c4c9f467b-gk7w6", "pod": "", "phase": "Running",
           "started": "2026-12-07T06:37:25Z", "node": "gk3-…", "pod_ip": "100.64.128.67",
           "packages": {"ok": true, "exit_code": 0, "message": "…"}, "cpu": 2.0, "memory_gib": 16.0}],
 "requested": {"cpu": 2.0, "memory_gib": 16.0}}
```

### 권한

과제원은 `sbx_task_member` 에 자기 이메일이 있는 과제만 열 수 있게 함 (플랫폼은 사용자별 검사를 하지 않음)

---

## P3. 과제 신청

<a href="screens/09-new-basic.png"><img src="screens/thumbs/09-new-basic.png" width="270"></a> <a href="screens/10-new-members-hub.png"><img src="screens/thumbs/10-new-members-hub.png" width="270"></a> <a href="screens/11-new-platform.png"><img src="screens/thumbs/11-new-platform.png" width="270"></a>

<a href="screens/12-new-image-gpu-vm.png"><img src="screens/thumbs/12-new-image-gpu-vm.png" width="270"></a> <a href="screens/13-new-gpu-schedule.png"><img src="screens/thumbs/13-new-gpu-schedule.png" width="270"></a>

### 단계

| 단계 | 버튼 | 처리 | DB |
|---|---|---|---|
| 1 | 중복확인 | 과제 코드가 `sbx_application` · `sbx_task` 에 없는지 확인 | SELECT |
| 2 | 임시 저장 | 입력값 저장 | `sbx_application` (`status = 'DRAFT'`, `form` = 입력값) |
| 3 | 승인 요청 | 필수 항목 검사 후 결재 요청 | `status = 'REQUESTED'` |
| 4 | 승인 (승인자) | 승인 기록 → `CREATE` 요청 JSON 작성 → 공통 순서 4 ~ 8 | `status = 'APPROVED'` · `request_id` 저장 · `sbx_request` INSERT |
| 5 | 완료 | `SUCCEEDED` → 과제 사본 생성 · 접속 URL 안내 | `sbx_task` · `sbx_task_member` |

### 화면 항목 → 저장 위치

| 화면 항목 | `sbx_application.form` 키 | 요청 JSON 경로 |
|---|---|---|
| 과제 코드 | `task` | `task.name` (+ 이름 규칙의 재료) |
| Sandbox명 | `display_name` | `task.display_name` |
| 분석 데이터 유형 · 분석목적 · 활용계획 · 사업 부서 · 첨부 | `data_type` · `purpose` · `plan` · `department` | — (포탈만 보관) |
| 분석 기간 종료일 | `period_end` | `task.expires_on` |
| 종류 (영역) | `area` | `workload.area` (+ Namespace · 경로) |
| 과제 인원 이메일 | `people[].email` | `identity.members[]` |
| 과제 인원 부서 · 대행 여부 | `people[].department` · `delegate` | — (포탈만 보관) |
| Jupyter Hub 사용 여부 | `hub_use` | `jupyter` 일 때만 `workload` 작성 |
| vCPU · MEM · Disk | `cpu` · `memory_gib` · `disk_gb` | `workload.cpu` · `memory_gib` · `storage.size_gb` |
| 신청 유형 (신규 / 이전) | `origin` | `task.origin` (`NEW` / `MIGRATED` → P8) |
| 방식 (GKE Pod / GPU VM) | `compute` | `workload.compute` (`vm` 일 때만 넣음) |
| 영역 (데이터 디스크 존) | `zone` | `workload.storage.zone` |
| 신청 형식 | `layout` | `single` → `containers` 1개 · `multi` → `containers` 여러 개 · `pods` → `workload.pods[]` |
| 이미지 (digest) | `image` | `workload.containers[].image` (비우면 포탈 설정의 기본 이미지) |
| pip 패키지 · pip 최신 · 저장소 주소 | `pip` · `upgrade_pip` · `index_url` | `workload.packages.pip[]` · `upgrade_pip` · `index_url` |
| GPU 모델 · 개수 (GKE Pod) | `pod_gpu` · `pod_gpu_count` | `workload.gpu.type` · `count` |
| GPU VM: 모델 · 개수 · 머신 유형 · 부팅 이미지 | `gpu_type` · `gpu_count` · `machine_type` · `boot_image` | `workload.gpu` · `workload.vm.machine_type` · `boot_image` |
| 자동 시작 · 자동 종료 · 요일 | `schedule_start` · `schedule_stop` · `day_*` | `workload.schedule.start` · `stop` · `days[]` |
| 예외 만료일 · 사유 | `exempt_until` · `exempt_reason` | `workload.schedule.exempt_until` · `exempt_reason` |

### 포탈이 자동으로 채우는 값 (이름 규칙)

| JSON 경로 | 규칙 (시험 환경) |
|---|---|
| `identity.group_email` | `pgrp-gcp-dev-{task}@sonmap.net` |
| `identity.jupyter_gsa.email` | `sa-sbx-{task}-notebook-1-user@gcp-sbx-edp-{task}.iam.gserviceaccount.com` |
| `project.project_id` · `project_name` | `gcp-sbx-edp-{task}` · `Sandbox {task}` |
| `project.billing_account` · `folder_id` | 포탈 설정값 (플랫폼 담당에게 받음) |
| `data.bigquery_dataset` · `gcs_bucket` | `{task}_main` · `gcp-sbx-edp-{task}-data` |
| `workload.namespace` | `sbx-{area}-{task}` |
| `containers[].host` · `base_path` · `hub_port` | `sbx.sonmap.net` · `/{area}/{task}/` · `8081` (컨테이너가 여럿이면 8081 부터 차례로, 최대 8089) |

### 입력 검사 (포탈에서 먼저)

| 항목 | 규칙 |
|---|---|
| 과제 코드 | 영문 소문자로 시작 · 소문자 · 숫자 · `-` · 3 ~ 20자 |
| Sandbox명 | 3자 이상 |
| 분석 기간 | 시작일 ≤ 종료일 |
| 과제 인원 | 1명 이상 · 허용 도메인 이메일 · 50명 이하 |
| MEM | vCPU 의 1 ~ 8배 |
| 시각 | `HH:MM` |
| 이미지 | `…@sha256:<64자>` 형식 |
| GPU | `GET /gpus` 의 `enabled` · `counts` · `zones` 와 맞는지 (디스크 존에서 제공되는 모델만) |

### 선택 목록용 읽기

`GET /images`

```json
{"repository": "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform",
 "images": [{"name": "sbx-user-jupyter-web", "tags": ["v1"], "updated": "2026-12-01T07:29:00Z",
             "uri": "asia-northeast3-docker.pkg.dev/…/sbx-user-jupyter-web@sha256:c7a8a124…",
             "kind": "pod", "used_by": ["task01", "task02"]}],
 "hidden_platform_images": 18}
```

`GET /gpus`

```json
{"region": "asia-northeast3", "currency": "USD", "updated": "2026-12-03", "price_basis": "온디맨드 참고가 …",
 "gpus": [{"type": "nvidia-l4", "name": "NVIDIA L4", "memory_gb": 24, "machine": "G2",
           "zones": ["asia-northeast3-a", "asia-northeast3-b"], "counts": [1, 2, 4, 8],
           "hourly_usd_per_gpu": 0.71, "use": "추론 · 가벼운 학습", "enabled": true}]}
```

- 이미지 선택 값은 `uri` 를 그대로 씀
- 예상 비용 = `hourly_usd_per_gpu` × 개수 · `price_basis` 문구를 함께 표시

### 보내는 요청 JSON (승인 후 · 1 Pod · 1 컨테이너)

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
    "cpu": 4, "memory_gib": 32,
    "storage": {"size_gb": 100, "zone": "asia-northeast3-a"},
    "containers": [{"name": "jupyter", "image": "<GET /images 의 uri>",
                    "hub_port": 8081, "host": "sbx.sonmap.net", "base_path": "/general/task41/"}],
    "packages": {"pip": ["pandas==2.2.2"], "upgrade_pip": true},
    "gpu": {"type": "nvidia-l4", "count": 1},
    "schedule": {"stop": "20:00", "days": ["MON", "TUE", "WED", "THU", "FRI"]}
  }
}
```

신청 형식이 "사용자별 Pod" 이면 `cpu` · `memory_gib` · `storage` · `containers` 대신 `pods[]` 를 넣음

```json
"workload": {
  "area": "general", "namespace": "sbx-general-task31", "running": true,
  "pods": [
    {"name": "user01-a", "owner": "user01@sonmap.net", "cpu": 4, "memory_gib": 16,
     "storage": {"size_gb": 50, "zone": "asia-northeast3-a"},
     "containers": [{"name": "jupyter", "image": "<uri>", "hub_port": 8081,
                     "host": "sbx.sonmap.net", "base_path": "/general/task31/user01-a/"}]},
    {"name": "user02-a", "owner": "user02@sonmap.net", "cpu": 8, "memory_gib": 32,
     "storage": {"size_gb": 50, "zone": "asia-northeast3-a"},
     "containers": [{"name": "jupyter", "image": "<uri>", "hub_port": 8081,
                     "host": "sbx.sonmap.net", "base_path": "/general/task31/user02-a/"}]}
  ]
}
```

GPU VM 이면 `"compute": "vm"`, `"gpu": {"type": "nvidia-tesla-t4", "count": 1}`, `"vm": {"machine_type": "n1-standard-8", "boot_image": "<이미지>"}` 를 넣고 `containers` 는 넣지 않음 (예시 `v21-task41-gpu-vm.json`)

응답 202 → 요청 상세 (P5) 로 이동 · 신규 생성은 20 ~ 30분

---

## P4. 과제 변경

<a href="screens/04-task-change.png"><img src="screens/thumbs/04-task-change.png" width="400"></a> <a href="screens/05-task-change-schedule.png"><img src="screens/thumbs/05-task-change-schedule.png" width="400"></a>

### 처리

| 순서 | 처리 |
|---|---|
| 1 | 화면을 열 때 `GET /tasks/{task}` 로 현재 `document` 를 읽어 입력칸을 채움 · 읽은 `document_version` 을 숨은 값으로 둠 |
| 2 | 제출하면 **다시** `GET /tasks/{task}` 로 현재 문서를 읽고, 버전이 다르면 "다른 변경이 먼저 적용됨 · 다시 열기" 안내 |
| 3 | 아래 표대로 문서의 값을 고침 (화면에 없는 항목은 건드리지 않음) |
| 4 | 봉투를 새로 채움: 새 `request_id` · `action` = `UPDATE` · `document_version` = 읽은 값 + 1 |
| 5 | 공통 순서 4 ~ 9 |

### 화면 항목 → 문서 경로

| 화면 항목 | 문서 경로 | 값이 비었을 때 |
|---|---|---|
| 실행 (체크) | `workload.running` | false |
| CPU · 메모리 | `workload.cpu` · `workload.memory_gib` | 필수 |
| 디스크 (증설만) | `workload.storage.size_gb` | 그대로 · 줄이면 400 |
| 이미지 선택 / 직접 입력 | `workload.containers[0].image` (직접 입력이 우선) | 그대로 |
| pip 패키지 · pip 최신 · 저장소 | `workload.packages.pip[]` · `upgrade_pip` · `index_url` | `packages` 항목 삭제 |
| GPU 모델 · 개수 | `workload.gpu.type` · `count` | `gpu` 항목 삭제 (GPU 제거) |
| 과제원 이메일 | `identity.members[]` | 필수 (그룹을 플랫폼이 관리하는 과제만) |
| 자동 시작 · 종료 · 요일 · 예외 | `workload.schedule.start` · `stop` · `days[]` · `exempt_until` · `exempt_reason` | `schedule` 항목 삭제 (기본 20:00 적용) |
| 전체 단계 다시 적용 | `options.full_apply` = true (그 요청에만) | 넣지 않음 |
| 환경 변수 (VM 호환) | `workload.containers[].env` `{이름: 값}` | 삭제 |
| hosts (VM 호환) | `workload.host_aliases[]` `{ip, hostnames[]}` | 삭제 |
| hostname | `workload.hostname` | 삭제 |
| 노트북 pip 위치 | `workload.notebook_pip` — `user` (과제원별 홈 · 권장) · `task` (과제 공용 폴더) · `image` (이미지 안 · 재시작하면 사라짐) | 그대로 |
| 공용 pip 폴더 | `workload.shared_site_packages` (경로 문자열) | 삭제 |
| 과제 GCS 연결 | `workload.gcs_mount` `{path, read_only}` | 삭제 |

### 변경 요청 JSON 의 예 (메모리 16 → 32 · GPU L4 장착)

```json
{
  "schema_version": "2.1",
  "request_id": "REQ-TASK01-20261207070000-9C1D",
  "requested_by": "user01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-2026-0310", "approved_at": "2026-12-07T07:00:00Z"},
  "action": "UPDATE",
  "document_version": 49,
  "task": {"name": "task01", "display_name": "Test task01 (general)", "expires_on": "2026-12-31", "origin": "NEW"},
  "identity": {"…": "읽은 문서 그대로"},
  "project": {"…": "읽은 문서 그대로"},
  "data": {"…": "읽은 문서 그대로"},
  "workload": {
    "area": "general", "namespace": "sbx-general-task01", "running": true,
    "cpu": 2, "memory_gib": 32,
    "storage": {"size_gb": 100, "zone": "asia-northeast3-a"},
    "containers": [{"…": "읽은 문서 그대로"}],
    "packages": {"pip": ["tabulate==0.9.0"], "upgrade_pip": true},
    "gpu": {"type": "nvidia-l4", "count": 1},
    "schedule": {"stop": "22:00"}
  }
}
```

### 응답 처리

| 바뀐 내용 | 응답 | 화면 |
|---|---|---|
| 실행 · 일정만 | 200 `SUCCEEDED` (`mode: direct`) | 바로 완료 표시 |
| 그 외 | 202 `ACCEPTED` 또는 `WAITING` | 요청 상세로 이동 · "Pod 가 다시 시작됩니다" 안내 |
| 대기 중이던 같은 과제의 변경이 있음 | 202 + `supersedes: [이전 요청번호]` | "대기 중이던 변경을 이 요청 하나로 합쳤습니다" 안내 · 이전 요청은 `SUPERSEDED` |
| 규칙 위반 | 400 `{"error": "…"}` | 사유 그대로 표시 (예: 디스크 축소 · 존에 없는 GPU · 버전 불일치) |

`sbx_request.note` 에는 바뀐 경로를 적어 진행 현황에 보여 줌 (예: `변경: workload.memory_gib, workload.gpu`)

---

## P5. 요청 이력 · 요청 상세

<a href="screens/15-requests.png"><img src="screens/thumbs/15-requests.png" width="420"></a>

### 목록

```sql
SELECT request_id, action, task, status, requested_by, note, created_at
FROM sbx_request
WHERE :is_admin OR task IN (SELECT task FROM sbx_task_member WHERE email = :user)
ORDER BY created_at DESC LIMIT 100;
```

### 요청 상세: `GET /requests/{request_id}`

진행 중

```json
{"request_id": "REQ-TASK01-20261207062931-73B5", "status": "RUNNING", "task": "task01", "action": "UPDATE",
 "build": {"id": "9e23…", "status": "WORKING", "log_url": "https://console.cloud.google.com/cloud-build/builds;region=asia-northeast3/9e23…"},
 "stages": [{"stage": "workload", "state": "UPDATING"}]}
```

대기 중

```json
{"request_id": "REQ-TASK02-…", "status": "WAITING", "queue_position": 1,
 "reason": "task task02 has a deployment in progress", "task": "task02", "action": "UPDATE"}
```

완료

```json
{"request_id": "REQ-TASK01-20261207062931-73B5", "status": "SUCCEEDED", "task": "task01", "action": "UPDATE",
 "running": true, "compute": "gke",
 "urls": ["https://sbx.sonmap.net/general/task01/"],
 "build": {"id": "9e23…", "status": "SUCCESS", "log_url": "…"},
 "stages": [{"stage": "workload", "state": "ACTIVE"}],
 "packages": [{"pod": "", "ok": true, "exit_code": 0, "message": "…"}]}
```

실패

```json
{"request_id": "REQ-IMG-20261207045211", "status": "FAILED", "action": "BUILD_IMAGE",
 "error": {"step": "build-image", "stage": "", "message": "build failure"},
 "build": {"id": "1b4c5718-…", "status": "FAILURE", "log_url": "…"}}
```

| 화면 항목 | 응답 경로 |
|---|---|
| 상태 배지 | `status` |
| 대기 순서 · 이유 | `queue_position` · `reason` |
| 진행 단계 | `stages[]` — `stage`: `group` · `project` · `project-iam` · `data` · `workload` / `state`: `NOT_CREATED` · `CREATING` · `UPDATING` · `ACTIVE` · `FAILED` · `skipped: true` 는 이번에 바뀌지 않은 단계 |
| 접속 주소 | `urls[]` |
| 실패 사유 | `error.message` · `error.step` · `error.stage` |
| 경고 (pip 설치 실패 등) | `warnings[]` · `packages[]` |
| 빌드 로그 (운영자만) | `build.log_url` |
| 합쳐진 요청 | `superseded_by` · `supersedes[]` |

### 재시도

실패한 요청은 원인을 고친 뒤 새 번호로 `RETRY` 를 보냄

```json
{"schema_version": "2.1", "request_id": "REQ-RETRY-20261207080000-55AA", "requested_by": "ops01@sonmap.net",
 "approval": {"status": "APPROVED", "approval_id": "APR-2026-0320", "approved_at": "2026-12-07T08:00:00Z"},
 "action": "RETRY", "retry_of": "REQ-TASK41-20261201093000-7F3A"}
```

---

## P6. 이미지

<a href="screens/14-images.png"><img src="screens/thumbs/14-images.png" width="420"></a>

### 읽기

`GET /images` (응답은 P3 참고) · 목록 열: `kind` · `name` · `tags[]` · `used_by[]` · `updated` · `uri`

### 화면 항목 → 요청 JSON (`BUILD_IMAGE`)

| 화면 항목 | JSON 경로 | 규칙 |
|---|---|---|
| 이름 | `image.name` | 저장소에는 `sbx-user-<이름>` 으로 만들어짐 |
| 태그 | `image.tag` | 예: `v1` |
| 바탕 이미지 (digest) | `image.base` | `GET /images` 의 `uri` |
| pip 패키지 | `image.pip[]` | 한 줄에 하나 |
| OS 패키지 (apt) | `image.apt[]` | 한 줄에 하나 |
| VM 호환 작업 (체크) | `image.presets[]` | `gcloud-sdk` · `gcc11` · `python-build` |
| sudo 권한 줄 | `image.sudoers[]` | 정해진 형식만 허용 |
| 패키지 저장소 · 설명 | `image.index_url` · `image.description` | 선택 |

pip · apt · sudoers · presets 중 하나는 있어야 함

```json
{
  "schema_version": "2.1", "request_id": "REQ-IMG-JUPYTERML-20261207090000-1F2E", "requested_by": "ops01@sonmap.net",
  "approval": {"status": "APPROVED", "approval_id": "APR-2026-0330", "approved_at": "2026-12-07T09:00:00Z"},
  "action": "BUILD_IMAGE",
  "image": {
    "name": "jupyter-ml", "tag": "v1",
    "base": "asia-northeast3-docker.pkg.dev/…/sbxtest01-jupyter-test@sha256:ab684be5…",
    "pip": ["tensorflow==2.16.1"],
    "apt": ["openjdk-17-jre-headless"],
    "presets": ["gcc11"],
    "description": "TensorFlow 2.16 + Java"
  }
}
```

응답 202 → `GET /requests/{id}` · 완료되면 `image.uri` (digest 주소) 가 옴 → 과제 변경 화면 (P4) 의 이미지로 선택

```json
{"request_id": "REQ-IMG-…", "status": "SUCCEEDED", "action": "BUILD_IMAGE",
 "image": {"name": "…/sbx-user-jupyter-ml:v1", "digest": "sha256:20237a2c…", "uri": "…/sbx-user-jupyter-ml@sha256:20237a2c…"}}
```

DB: `sbx_request` 에 `task = ''` 로 저장 · 이미지 목록은 DB 에 두지 않고 매번 `GET /images` 로 읽음

---

## P7. 종료 · 보관 · 삭제

<a href="screens/08-archive-delete.png"><img src="screens/thumbs/08-archive-delete.png" width="420"></a>

| 화면 항목 | JSON 경로 |
|---|---|
| 종료·보관 / 삭제 버튼 | `action` = `ARCHIVE` / `DELETE` |
| 과제 | `task` (문자열 · 과제 ID) |
| 사유 | `reason` |
| 데이터 디스크 스냅샷 먼저 만들기 | `options.snapshot` |
| 삭제 확인 (과제 ID 입력) | 포탈에서만 검사 (입력값 = 과제 ID 일 때만 전송) |

```json
{"schema_version": "2.1", "request_id": "REQ-ARCHIVE-TASK01-20261207100000-0A0B", "requested_by": "ops01@sonmap.net",
 "approval": {"status": "APPROVED", "approval_id": "APR-2026-0340", "approved_at": "2026-12-07T10:00:00Z"},
 "action": "ARCHIVE", "task": "task01", "options": {"snapshot": true}, "reason": "과제 종료 (만료)"}
```

- 응답 202 → 조회 · 완료 후 `GET /tasks` 의 `lifecycle` 이 `ARCHIVED` / `DELETED` 로 바뀜 → 목록의 과제진행단계 "보관" · "삭제"
- 보관한 과제의 복원: 현재 문서를 읽어 `workload.running` = true 로 `UPDATE`
- 삭제해도 프로젝트 · 그룹 · BigQuery · GCS · 디스크 · 스냅샷은 남음 · 같은 과제 ID 는 다시 쓸 수 없음

---

## P8. 과제 이전 (기존 VM 과제)

<a href="screens/16-migrate.png"><img src="screens/thumbs/16-migrate.png" width="420"></a>

| 화면 항목 | JSON 경로 |
|---|---|
| 과제 ID · 과제 이름 · 종류 · 만료일 | `task.name` · `display_name` · `workload.area` · `task.expires_on` |
| 데이터 디스크 (GKE 프로젝트의 PD 이름) | `workload.storage.existing_disk` |
| 이미지 (digest) | `workload.containers[0].image` |
| 기존 프로젝트 ID | `project.project_id` (`project.manage` = false) |
| 기존 노트북 서비스 계정 | `identity.jupyter_gsa.email` (`create` = false) |
| CPU · 메모리 | `workload.cpu` · `memory_gib` |
| 과제원 이메일 | `identity.members[]` |

신규 생성과 다른 부분만

```json
{
  "action": "CREATE", "document_version": 1,
  "task": {"name": "mig01", "display_name": "mig01 (VM 이전)", "expires_on": "2027-12-07", "origin": "MIGRATED"},
  "identity": {"group_email": "pgrp-gcp-dev-mig01@sonmap.net", "manage_group": false,
               "members": ["user01@sonmap.net"],
               "jupyter_gsa": {"email": "<기존 서비스 계정>@<기존 프로젝트>.iam.gserviceaccount.com", "create": false}},
  "project": {"manage": false, "project_id": "<기존 프로젝트 ID>"},
  "data": {"manage": false},
  "workload": {
    "area": "general", "namespace": "sbx-general-mig01", "running": true,
    "cpu": 4, "memory_gib": 16,
    "storage": {"size_gb": 100, "zone": "asia-northeast3-a", "existing_disk": "disk-20261201-123837"},
    "containers": [{"name": "jupyter", "image": "<uri>", "hub_port": 8081,
                    "host": "sbx.sonmap.net", "base_path": "/general/mig01/"}]
  }
}
```

- ② 점검은 포탈이 요청을 보내기 전에 입력값 · 디스크 · 이미지를 확인하는 단계임 (변경 없음)
- VM 스냅샷 → 디스크 만들기는 플랫폼 담당이 먼저 수행하고, 포탈은 디스크 이름을 받아 넣음
- 원본 VM · 디스크는 지우지 않음 · VM 과 Pod 를 동시에 켜지 않음

---

## P9. 운영 점검 (운영자)

<a href="screens/17-ops.png"><img src="screens/thumbs/17-ops.png" width="420"></a>

| 화면 영역 | 호출 | 응답에서 쓰는 값 |
|---|---|---|
| 배포 대기열 | `GET /queue` | `limit` · `running[]` · `waiting[]` (`position` · `request_id` · `task` · `action` · `reason` · `queued_at`) |
| 대기열 처리 · 완료 알림 | `POST /tick` (스케줄러가 몇 분마다 호출) | 시작된 요청 목록 |
| ALB 경로 대조 | `GET /alb/check` | `status` · `problems` · `items[]` (`task` · `url` · `route` · `healthy` · `result`) |
| 드리프트 | `POST /drift` (시작) · `GET /drift` (최근 결과) | 과제 · 단계 · 결과 (`IN_SYNC` 등) |
| 릴리스 갱신 | `UPGRADE` 요청 | `tasks[]` 의 과제별 요청번호 |

`GET /queue`

```json
{"limit": 1,
 "running": [{"build_id": "9e23…", "status": "WORKING", "task": "task01"}],
 "waiting": [{"position": 1, "request_id": "REQ-TASK02-…", "task": "task02", "action": "UPDATE",
              "reason": "1 deployment(s) running (MAX_PARALLEL_DEPLOYMENTS=1)", "queued_at": "2026-12-02T01:00:00Z"}]}
```

릴리스 갱신 요청

```json
{"schema_version": "2.1", "request_id": "REQ-UPGRADE-20261207120000-7788", "requested_by": "ops01@sonmap.net",
 "approval": {"status": "APPROVED", "approval_id": "APR-2026-0350", "approved_at": "2026-12-07T12:00:00Z"},
 "action": "UPGRADE", "selector": {"all": true}, "reason": "릴리스 갱신"}
```

응답 `DISPATCHED` + `tasks[].request_id` → 과제별 요청번호를 `sbx_request` 에 넣고 각각 조회함

### 예약 시작 · 종료 (스케줄러)

| 순서 | 처리 |
|---|---|
| 1 | 5분마다 `GET /tasks` 로 과제별 `schedule` (`start` · `stop` · `days` · `exempt_until` · `timezone`) 을 읽음 |
| 2 | 지금 시각이 종료 시각 (없으면 기본 20:00) 을 지난 실행 중 과제 → 종료 대상 · `exempt_until` 이 오늘 이후면 제외 |
| 3 | 오늘 이미 보냈는지 확인: `SELECT 1 FROM sbx_schedule_run WHERE task = :task AND day = :today AND kind = 'stop'` |
| 4 | 대상 과제를 모아 `SCALE` 한 건으로 보냄 → `INSERT sbx_schedule_run` |

예약 실행을 플랫폼이 맡기로 결정하면 이 부분은 개발하지 않음

---

## 부록. 오류 응답 예 (화면에 그대로 표시)

```json
{"error": "request schema validation failed at workload.containers.0.image: '…@' does not match '^[a-z0-9./_:-]+@sha256:[0-9a-f]{64}$'",
 "request_id": "REQ-TASK01-20261207045439"}
```

| 400 사유 (예) | 사용자 안내 |
|---|---|
| `request schema validation failed at <경로>` | 그 항목의 입력 형식 확인 |
| `document_version …` | 다른 변경이 먼저 적용됨 · 화면을 다시 열어 재요청 |
| 디스크 축소 · 바꿀 수 없는 항목 변경 | 해당 항목은 변경 불가 |
| GPU 가 그 존에서 제공되지 않음 | 다른 GPU 선택 |
| 과제가 삭제됨 · 보관됨 | 상태 확인 |
