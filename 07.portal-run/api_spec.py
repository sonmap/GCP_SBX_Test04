"""API specification for portal developers: what the platform accepts and returns.

One source for three outputs:
  * the web page /api-docs of this portal
  * /api-docs/openapi.json (OpenAPI 3.1, for Swagger UI / Postman / code generators)
  * 06.portal/portal-guide/openapi.json in the repository (written by `python3 api_spec.py`)

The request bodies are the JSON Schemas the Provisioner itself validates with
(03.sandbox_deploy/03.1.request/*.schema.json), so the page never drifts from them."""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).parent
# In the container the schemas are copied next to the code (Dockerfile); in the repository
# they stay in 03.sandbox_deploy. The developer guide lives in 06.portal/portal-guide.
REQUEST_DIR = Path(os.environ.get("PORTAL_SCHEMA_DIR", HERE.parent / "03.sandbox_deploy" / "03.1.request"))
GUIDE_FILE = HERE.parent / "06.portal" / "portal-guide" / "openapi.json"

SCHEMAS = {
    "TaskDocument": ("sandbox-request.schema.json", "과제 문서 (CREATE · UPDATE)",
                     "과제 1개 = 문서 1개. 신규는 CREATE, 이후 변경은 현재 문서를 읽어 고친 뒤 UPDATE."),
    "BulkScale": ("bulk-scale.schema.json", "일괄 시작 · 종료 (SCALE)",
                  "과제 목록(tasks) 또는 선택 조건(selector) 중 하나로 여러 과제를 한 번에 시작 · 종료."),
    "ImageBuild": ("image-build.schema.json", "이미지 생성 (BUILD_IMAGE)",
                   "바탕 이미지 위에 pip · apt 패키지를 얹어 새 이미지를 만듦."),
    "TaskOperation": ("task-operation.schema.json", "과제 운영 (ARCHIVE · DELETE · RETRY · UPGRADE)",
                      "선택 기능. 종료·보관, 삭제, 실패 요청 재시도, 최신 릴리스로 다시 적용. 2.1 과제 문서는 바뀌지 않음."),
}

# Example request files shown under each schema (03.1.request/examples).
EXAMPLES = {
    "TaskDocument": [("v21-task01-packages-schedule.json", "UPDATE: 자원 · pip · 일정"),
                     ("v21-stop-task01.json", "UPDATE: 종료 (바로 적용)"),
                     ("v21-task31-pods.json", "CREATE: Pod 여러 개"),
                     ("v21-task41-gpu-vm.json", "CREATE: GPU VM")],
    "BulkScale": [("v21-scale-tasks.json", "과제 지정 종료"), ("v21-scale-all.json", "전체 종료")],
    "ImageBuild": [("v21-image-build.json", "TensorFlow + Java 이미지")],
    "TaskOperation": [("v21-archive-task01.json", "ARCHIVE: 종료·보관"), ("v21-delete-task01.json", "DELETE: 삭제"),
                      ("v21-retry.json", "RETRY: 실패 요청 재시도"), ("v21-upgrade-all.json", "UPGRADE: 전체 최신 릴리스")],
}

ERROR = {"type": "object", "properties": {"error": {"type": "string"}, "request_id": {"type": "string"},
                                          "detail": {"type": "string"}}}

STATUS_VALUES = ["UPLOADED", "WAITING", "ACCEPTED", "QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "PARTIAL", "DISPATCHED",
                 "NOT_FOUND"]

# Each operation: method, path, summary, description, parameters, request body, responses.
# Response examples are taken from the test environment (sonmap.net, 2026-12-01).
OPERATIONS = [
    {
        "method": "post", "path": "/provision", "tag": "요청 처리", "id": "provision",
        "summary": "② 처리 요청 (모든 신청 · 변경)",
        "description": (
            "① 요청 JSON 을 `gs://<요청 버킷>/approved/<request_id>/request.json` 에 업로드(ifGenerationMatch=0)한 뒤 호출. "
            "JSON 의 action 에 따라 처리 방식이 정해짐.\n"
            "- 시작 · 종료 · 일정만 바뀐 UPDATE, SCALE → 바로 적용, 200\n"
            "- CREATE, 그 밖의 UPDATE, BUILD_IMAGE → 배포 접수, 202 → ③ GET /requests/{request_id} 로 조회\n"
            "- 같은 과제가 배포 중이거나 동시 배포 상한이면 status=WAITING (대기열 순서 queue_position) → 자동 시작\n"
            "- CREATE · UPDATE 는 사전 점검(프로젝트 ID · 그룹 · 이미지 · 이전 디스크): 확실한 문제는 400, 권한 부족은 warnings[]\n"
            "- 선택 기능 (TaskOperation): ARCHIVE · DELETE → 202, RETRY(retry_of) → 202, UPGRADE → 202 (과제별 요청 tasks[].request_id)\n"
            "- 같은 request_id 재호출은 안전 (duplicate=true, 다시 실행되지 않음)"),
        "body": {"type": "object", "required": ["request_id"], "properties": {
            "request_id": {"type": "string", "pattern": "^REQ-[A-Z0-9-]{6,64}$", "description": "업로드한 JSON 의 request_id"},
            "approved_json_uri": {"type": "string", "description": "생략 가능. gs://<요청 버킷>/approved/<request_id>/request.json"},
            "generation": {"type": "string", "description": "생략 가능. 업로드 응답의 generation (다른 내용으로 바뀌지 않았는지 확인)"},
            "sha256": {"type": "string", "description": "생략 가능. 업로드한 파일의 SHA-256 (hex)"}}},
        "body_example": {"request_id": "REQ-TASK01-20261201093000"},
        "responses": {
            "200": ("바로 적용됨 (종료 · 시작 · 일정 · SCALE)", {
                "request_id": "REQ-SCALE-20261201061530", "action": "SCALE", "running": False,
                "status": "SUCCEEDED", "mode": "direct", "applied_at": "2026-12-01T06:15:33Z",
                "tasks": [{"task": "task01", "result": "OK"}], "counts": {"ok": 1, "failed": 0, "other": 0},
                "status_path": "/requests/REQ-SCALE-20261201061530"}),
            "202": ("배포 접수 (CREATE · UPDATE · BUILD_IMAGE · ARCHIVE · DELETE · RETRY · UPGRADE). status=ACCEPTED 또는 WAITING + queue_position · reason (같은 과제 배포 중 · 동시 배포 상한)", {
                "request_id": "REQ-IMG-20261201063449", "status": "ACCEPTED", "duplicate": False,
                "operation": "operations/build/gcp-sbx-gke01/OWUy…",
                "image": "asia-northeast3-docker.pkg.dev/…/ar-sbxtest01-platform/sbx-user-jupyter-ml:v1",
                "status_path": "/requests/REQ-IMG-20261201063449"}),
            "400": ("거절. 아무것도 만들어지지 않음. error 를 화면에 표시하고 새 request_id 로 재신청", {
                "error": "document_version must be greater than 11; reload the task document and apply the change again", "request_id": "REQ-TASK01-…"}),
            "401": ("ID 토큰 없음 · 만료 (audience = Provisioner 주소)", None),
            "403": ("호출 계정에 roles/run.invoker 없음", None),
            "500": ("플랫폼 오류. 같은 request_id 로 다시 호출해도 안전. detail 을 플랫폼 담당에게 전달", {
                "error": "internal provisioning error", "request_id": "REQ-…", "detail": "InvalidArgument: …"}),
        },
    },
    {
        "method": "get", "path": "/requests/{request_id}", "tag": "요청 처리", "id": "request-status",
        "summary": "③ 결과 조회",
        "description": ("202 를 받은 요청은 30 ~ 60초마다 조회. status 가 SUCCEEDED · FAILED · PARTIAL 이면 조회 종료.\n"
                        "- 인프라는 성공했지만 pip 설치가 실패하면 status=SUCCEEDED 와 warnings[] → 경고로 표시\n"
                        "- FAILED 이면 error.message 표시"),
        "params": [("request_id", "path", "요청번호", "REQ-TASK01-20261201093000")],
        "responses": {
            "200": ("현재 상태", {
                "request_id": "REQ-TASK01-20261201093000", "status": "SUCCEEDED", "action": "UPDATE",
                "task": "task01", "origin": "NEW", "project_id": "gcp-sbx-edp-task01",
                "group_email": "pgrp-gcp-dev-task01@sonmap.net", "namespace": "sbx-general-task01",
                "running": True, "compute": "gke", "urls": ["https://sbx.sonmap.net/general/task01/"],
                "build": {"id": "9e236854-…", "status": "SUCCESS", "log_url": "https://console.cloud.google.com/…",
                          "steps": [{"id": "deploy", "status": "SUCCESS"}]},
                "stages": [{"stage": "workload", "deployment": "sbxtest01-task01-…-50-workload", "state": "ACTIVE"}],
                "packages": [{"pod": "", "ok": True, "exit_code": 0, "message": "Successfully installed tabulate-0.9.0"}]}),
            "404": ("요청번호 없음", {"request_id": "REQ-…", "status": "NOT_FOUND"}),
        },
        "status_table": True,
    },
    {
        "method": "get", "path": "/tasks", "tag": "조회", "id": "tasks",
        "summary": "과제 목록 (환경 상태)",
        "description": "적용된 모든 과제의 요약. 포탈 과제 목록 화면 · 예약 실행기가 사용.",
        "responses": {"200": ("과제 요약 목록", {"tasks": [{
            "task": "task01", "action": "UPDATE", "area": "general", "display_name": "시험 과제 01",
            "project_id": "gcp-sbx-edp-task01", "namespace": "sbx-general-task01", "running": True, "compute": "gke",
            "urls": ["https://sbx.sonmap.net/general/task01/"], "expires_on": "2027-06-30",
            "document_version": 11, "request_id": "REQ-TASK01-…",
            "schedule": {"stop": "20:00", "timezone": "Asia/Seoul"},
            "pods": [{"name": "", "running": True, "cpu": 6, "memory_gib": 48, "owner": ""}]}]})},
    },
    {
        "method": "get", "path": "/tasks/{task}", "tag": "조회", "id": "task",
        "summary": "과제 문서 (변경의 출발점)",
        "description": ("현재 적용된 과제 문서 전체. 변경할 때는 document 를 고치고 document_version 을 1 올리고 "
                        "request_id · approval 을 새로 넣어 action=UPDATE 로 제출."),
        "params": [("task", "path", "과제 이름", "task01")],
        "responses": {"200": ("문서와 요약", {"task": "task01", "document": {"schema_version": "2.1",
                                                                           "document_version": 11, "action": "UPDATE", "…": "…"},
                                          "summary": {"task": "task01", "running": True, "…": "…"}}),
                      "404": ("적용된 적 없는 과제", {"error": "no applied state for this task", "task": "task99"})},
    },
    {
        "method": "get", "path": "/tasks/{task}/resources", "tag": "조회", "id": "task-resources",
        "summary": "실행 중인 자원 (Pod · VM)",
        "description": "지금 떠 있는 Pod 와 요청 CPU · 메모리, pip 설치 결과. GPU VM 과제는 VM 상태.",
        "params": [("task", "path", "과제 이름", "task01")],
        "responses": {"200": ("현재 자원", {"task": "task01", "compute": "gke", "namespace": "sbx-general-task01",
                                         "pods": [{"name": "jupyter-7d9c…", "pod": "", "phase": "Running",
                                                   "started": "2026-12-01T06:16:02Z", "node": "gk3-…",
                                                   "packages": {"ok": True, "exit_code": 0, "message": "…"},
                                                   "cpu": 6.0, "memory_gib": 48.0}],
                                         "requested": {"cpu": 6.0, "memory_gib": 48.0}})},
    },
    {
        "method": "get", "path": "/images", "tag": "조회", "id": "images",
        "summary": "이미지 목록",
        "description": ("이미지 저장소의 이미지 (최신순). 바탕 이미지 선택 · 과제 이미지 변경에 uri(digest) 를 그대로 사용. "
                        "?repository=<region>-docker.pkg.dev/<project>/<저장소> 로 다른 허용 저장소 조회 "
                        "(생략 = 빌드 저장소). 읽을 권한이 없으면 400 과 부여할 역할 안내.\n"
                        "- kind: pod (과제용) · platform (릴리스마다 쌓이는 실행기 · Provisioner 이미지). platform 은 ?all=1 일 때만\n"
                        "- used_by: 지금 그 이미지(digest)로 실행되는 과제. 사용 중인 이미지가 먼저 옴"),
        "params": [("repository", "query", "저장소 경로 (생략 가능)",
                    "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy"),
                   ("all", "query", "1 = 플랫폼 이미지도 포함 (생략 가능)", "1")],
        "responses": {"200": ("이미지 목록", {
            "repository": "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform",
            "images": [{"name": "sbx-user-jupyter-ml", "tags": ["v1"], "updated": "2026-12-01T06:38:55Z",
                        "uri": "asia-northeast3-docker.pkg.dev/…/sbx-user-jupyter-ml@sha256:20237a2c…",
                        "kind": "pod", "used_by": ["task01"]}],
            "hidden_platform_images": 18})},
    },
    {
        "method": "get", "path": "/gpus", "tag": "조회", "id": "gpus",
        "summary": "선택 가능한 GPU 목록 · 참고 가격",
        "description": ("GKE Pod 에 장착할 수 있는 GPU (리전에서 제공되는 모델). 과제 신청 · 변경 화면의 GPU 선택 목록과 "
                        "가격표에 사용. enabled=true 인 모델만 요청 가능 (GKE_GPU_TYPES). zones 는 그 GPU 가 제공되는 존 · "
                        "과제 데이터 디스크의 존이 여기에 있어야 함. counts 는 Pod 1개에 붙일 수 있는 장수. "
                        "hourly_usd_per_gpu 는 참고가 (price_basis 참고)이며 청구 금액이 아님.\n\n"
                        "- 장착: UPDATE 에 `workload.gpu: {type, count}` 추가\n"
                        "- 다른 GPU 로 교체 · 장수 변경: `workload.gpu` 값 변경\n"
                        "- 제거: `workload.gpu` 항목 삭제 (일반 Balanced 그룹으로 돌아감)\n"
                        "세 경우 모두 Pod 가 다시 시작되고 데이터 디스크는 유지됨."),
        "responses": {"200": ("GPU 목록", {
            "region": "asia-northeast3", "currency": "USD", "updated": "2026-12-03",
            "price_basis": "온디맨드 참고가 …",
            "gpus": [{"type": "nvidia-l4", "name": "NVIDIA L4", "memory_gb": 24, "machine": "G2",
                      "zones": ["asia-northeast3-a", "asia-northeast3-b"], "counts": [1, 2, 4, 8],
                      "hourly_usd_per_gpu": 0.71, "use": "추론 · 가벼운 학습", "enabled": True}]})},
    },
    {
        "method": "get", "path": "/image-repositories", "tag": "조회", "id": "image-repositories",
        "summary": "이미지 저장소 목록",
        "description": ("허용된 이미지 저장소(IMAGE_REGISTRY_PREFIXES 의 프로젝트)의 Docker 저장소. "
                        "이미지 화면 · 과제 신청 · 과제 이전에서 저장소를 고를 때 사용. "
                        "프로젝트 목록을 읽을 권한이 없으면 errors 에 표시하고 빌드 저장소만 돌려줌."),
        "responses": {"200": ("저장소 목록", {
            "repositories": [
                {"repository": "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform",
                 "name": "ar-sbxtest01-platform", "project": "gcp-prod-edp-edge-509423", "build": True,
                 "mode": "STANDARD_REPOSITORY", "description": "", "updated": "2026-12-01T07:29:00Z"},
                {"repository": "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/cloud-run-source-deploy",
                 "name": "cloud-run-source-deploy", "project": "gcp-prod-edp-edge-509423", "build": False,
                 "mode": "STANDARD_REPOSITORY", "description": "", "updated": "2026-11-20T02:10:00Z"}],
            "errors": []})},
    },
    {
        "method": "get", "path": "/queue", "tag": "운영", "id": "queue",
        "summary": "배포 대기열",
        "description": ("실행 중인 배포 빌드와 WAITING 요청(순서대로). 한 과제는 한 번에 하나만 배포되고, "
                        "전체 동시 배포는 MAX_PARALLEL_DEPLOYMENTS 까지."),
        "responses": {"200": ("대기열", {"limit": 1, "running": [{"build_id": "9e23…", "status": "WORKING", "task": "task01"}],
                                       "waiting": [{"position": 1, "request_id": "REQ-TASK02-…", "task": "task02",
                                                    "action": "UPDATE", "reason": "1 deployment(s) running (MAX_PARALLEL_DEPLOYMENTS=1)",
                                                    "queued_at": "2026-12-02T01:00:00Z"}]})},
    },
    {
        "method": "post", "path": "/queue/drain", "tag": "운영", "id": "queue-drain",
        "summary": "대기 요청 시작",
        "description": "자리가 있으면 WAITING 요청을 오래된 순서로 시작. /tick 이 같은 일을 하므로 보통은 /tick 사용.",
        "responses": {"200": ("시작한 요청", {"started": [{"request_id": "REQ-TASK02-…", "task": "task02",
                                                         "operation": "operations/build/…"}]})},
    },
    {
        "method": "post", "path": "/tick", "tag": "운영", "id": "tick",
        "summary": "주기 작업 (예약 실행기가 5분마다 호출)",
        "description": ("WAITING 요청 시작 + 끝난 요청을 NOTIFY_TOPIC(Pub/Sub)에 한 번씩 알림. "
                        "알림 메시지 data = {request_id, action, status, task, urls, error, warnings, notified_at}, "
                        "attributes = request_id · action · status · task (구독 필터용)."),
        "responses": {"200": ("처리 결과", {"started": [], "notified": 2, "queue": 0})},
    },
    {
        "method": "get", "path": "/alb/check", "tag": "운영", "id": "alb-check",
        "summary": "ALB 경로 대조",
        "description": ("과제 문서 ↔ 공유 URL 맵 ↔ 백엔드 ↔ NEG 상태 비교. result: OK · MISSING · WRONG_BACKEND · "
                        "BACKEND_MISSING · UNHEALTHY · ARCHIVED_STILL_ROUTED. orphans = 문서 없는 sbx 경로. "
                        "?task=<과제> 로 한 과제만. Provisioner 에 roles/compute.viewer 필요 (명령서 5-8)."),
        "params": [("task", "query", "과제 (생략 = 전체)", "task01")],
        "responses": {"200": ("점검 결과", {
            "url_map": "urlmap-alb-sbxtest01-shared", "checked_at": "2026-12-02T01:00:00Z", "status": "PROBLEMS", "problems": 1,
            "items": [{"task": "task01", "pod": "", "container": "jupyter", "url": "https://sbx.sonmap.net/general/task01/",
                       "lifecycle": "ACTIVE", "running": True, "backend": "bes-sbx-task01-jupyter", "route": "OK",
                       "routed_to": "bes-sbx-task01-jupyter", "exists": True, "healthy": 1, "endpoints": 1, "result": "OK"}],
            "orphans": [{"path_matcher": "h-sbx-sonmap-net", "paths": "/general/old/*", "backend": "bes-sbx-old-jupyter"}]})},
    },
    {
        "method": "get", "path": "/tasks/{task}/alb", "tag": "운영", "id": "task-alb",
        "summary": "ALB 경로 대조 (과제 1개)",
        "description": "GET /alb/check?task=<과제> 와 같음.",
        "params": [("task", "path", "과제 이름", "task01")],
        "responses": {"200": ("점검 결과", {"status": "OK", "problems": 0, "items": ["…"], "orphans": []})},
    },
    {
        "method": "post", "path": "/drift", "tag": "운영", "id": "drift-start",
        "summary": "드리프트 점검 시작",
        "description": ("적용된 과제 문서로 Infrastructure Manager 미리보기를 만들어 실제 자원과 비교 (바꾸는 것 없음). "
                        "기본은 과제별 마지막 단계(50-workload · 60-gpu-vm), all_stages=true 면 모든 단계. "
                        "동시 배포 상한에 걸리면 400."),
        "body": {"type": "object", "properties": {
            "tasks": {"type": "array", "items": {"type": "string"}, "description": "생략 = 전체 과제"},
            "all_stages": {"type": "boolean", "default": False}}},
        "body_example": {"tasks": ["task01"]},
        "responses": {"202": ("시작", {"drift_id": "drift-20261202t010000", "status": "ACCEPTED",
                                      "operation": "operations/build/…", "items": 1, "report_path": "/drift/drift-20261202t010000"})},
    },
    {
        "method": "get", "path": "/drift", "tag": "운영", "id": "drift-latest",
        "summary": "드리프트 결과 (최근)",
        "description": "가장 최근 점검 결과. status: IN_SYNC · ATTENTION. 과제별 status: IN_SYNC · DRIFT · ERROR · NOT_DEPLOYED.",
        "responses": {"200": ("결과", {
            "drift_id": "drift-20261202t010000", "status": "ATTENTION", "counts": {"IN_SYNC": 1, "DRIFT": 1},
            "items": [{"task": "task02", "stage": "workload", "deployment": "projects/…/deployments/sbxtest01-task02-…-workload",
                       "status": "DRIFT", "changes": [{"address": "module.pod[\"_single\"].kubernetes_deployment.jupyter",
                                                       "actions": ["update"]}]}]}),
                      "404": ("아직 결과 없음", {"error": "no drift report yet", "drift_id": "latest"})},
    },
    {
        "method": "get", "path": "/drift/{drift_id}", "tag": "운영", "id": "drift-report",
        "summary": "드리프트 결과 (지정)",
        "description": "POST /drift 의 drift_id 로 조회. 빌드가 끝나기 전에는 404.",
        "params": [("drift_id", "path", "점검 ID", "drift-20261202t010000")],
        "responses": {"200": ("결과", {"drift_id": "drift-20261202t010000", "status": "IN_SYNC", "items": ["…"]}),
                      "404": ("아직 결과 없음", {"error": "no drift report yet", "drift_id": "drift-…"})},
    },
    {
        "method": "get", "path": "/health", "tag": "조회", "id": "health",
        "summary": "상태 확인",
        "description": "연결 · 인증 확인용. (/healthz 는 Cloud Run 예약 경로라 쓰지 않음)",
        "responses": {"200": ("정상", {"status": "ok"})},
    },
]

# GET endpoints a portal operator may run from the page (read-only).
TRY_PATHS = {"tasks": "/tasks", "task": "/tasks/{task}", "task-resources": "/tasks/{task}/resources",
             "images": "/images", "gpus": "/gpus", "image-repositories": "/image-repositories", "health": "/health", "request-status": "/requests/{request_id}",
             "queue": "/queue", "alb-check": "/alb/check", "task-alb": "/tasks/{task}/alb", "drift-latest": "/drift"}


def load_schema(name: str) -> dict:
    return json.loads((REQUEST_DIR / SCHEMAS[name][0]).read_text(encoding="utf-8"))


def load_example(file_name: str) -> dict:
    return json.loads((REQUEST_DIR / "examples" / file_name).read_text(encoding="utf-8"))


def _content(example, schema=None) -> dict:
    media = {"schema": schema or {"type": "object"}}
    if example is not None:
        media["example"] = example
    return {"application/json": media}


def openapi(server_url: str = "https://<Provisioner 주소>") -> dict:
    """OpenAPI 3.1 document. The three request schemas go in components/schemas;
    their own $defs stay inside them, which OpenAPI 3.1 (JSON Schema 2020-12) allows."""
    paths: dict = {}
    for op in OPERATIONS:
        item = {
            "operationId": op["id"], "tags": [op["tag"]], "summary": op["summary"], "description": op["description"],
            "security": [{"idToken": []}],
            "responses": {code: {"description": text, **({"content": _content(example, ERROR if code[0] in "45" else None)}
                                                         if example is not None else {})}
                          for code, (text, example) in op["responses"].items()},
        }
        if op.get("params"):
            item["parameters"] = [{"name": name, "in": where, "required": where == "path", "description": text,
                                   "schema": {"type": "string"}, "example": example}
                                  for name, where, text, example in op["params"]]
        if op.get("body"):
            item["requestBody"] = {"required": True, "content": _content(op["body_example"], op["body"])}
        paths.setdefault(op["path"], {})[op["method"]] = item
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Sandbox Provisioner API", "version": "2.1",
            "description": (
                "포탈이 플랫폼에 요청하고 결과를 받는 API. 처리 순서: "
                "① 요청 JSON 을 GCS gs://<요청 버킷>/approved/<request_id>/request.json 에 업로드 (ifGenerationMatch=0) → "
                "② POST /provision → ③ GET /requests/{request_id}. "
                "요청 JSON 규격은 components/schemas 의 TaskDocument · BulkScale · ImageBuild."),
        },
        "servers": [{"url": server_url, "description": "Cloud Run run-sbxtest01-provisioner (내부 전용)"}],
        "tags": [{"name": "요청 처리"}, {"name": "조회"}],
        "paths": paths,
        "components": {
            "securitySchemes": {"idToken": {
                "type": "http", "scheme": "bearer", "bearerFormat": "Google ID token",
                "description": "호출 서비스 계정의 ID 토큰. audience = Provisioner 주소. 계정에 roles/run.invoker 필요."}},
            "schemas": {name: {**load_schema(name), "description": SCHEMAS[name][2]} for name in SCHEMAS},
        },
        "x-upload": {
            "step": "①", "target": "gs://<요청 버킷>/approved/<request_id>/request.json",
            "condition": "ifGenerationMatch=0 (이미 있으면 실패, 같은 번호 재사용 방지)",
            "content_type": "application/json; charset=utf-8",
            "body": "components/schemas 의 TaskDocument · BulkScale · ImageBuild 중 하나",
        },
        "x-status": STATUS_VALUES,
    }


# ------------------------------------------------------------------ field tables
def _resolve(schema: dict, root: dict) -> dict:
    ref = schema.get("$ref", "")
    if ref.startswith("#/$defs/"):
        return {**root["$defs"][ref.split("/")[-1]], **{k: v for k, v in schema.items() if k != "$ref"}}
    return schema


def _type_text(schema: dict) -> str:
    if "const" in schema:
        return f"고정 {json.dumps(schema['const'], ensure_ascii=False)}"
    if "enum" in schema:
        return " | ".join(json.dumps(item, ensure_ascii=False) for item in schema["enum"])
    kind = schema.get("type", "object" if "properties" in schema else "")
    if isinstance(kind, list):
        kind = " | ".join(kind)
    if kind == "array" and isinstance(schema.get("items"), dict):
        inner = schema["items"]
        kind = f"array<{inner.get('type', 'object' if 'properties' in inner or '$ref' in inner else '')}>"
    return kind


def _rule_text(schema: dict) -> str:
    parts = []
    for key, label in (("pattern", "형식"), ("format", "형식"), ("minimum", "최소"), ("maximum", "최대"),
                       ("minLength", "최소 길이"), ("maxLength", "최대 길이"), ("minItems", "최소 개수"),
                       ("maxItems", "최대 개수"), ("default", "기본값")):
        if key in schema:
            value = schema[key]
            parts.append(f"{label} {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}")
    if schema.get("uniqueItems"):
        parts.append("중복 불가")
    return " · ".join(parts)


def _conditions(schema: dict) -> list[str]:
    notes = []
    for rule in schema.get("allOf", []):
        condition = rule.get("if", {}).get("properties", {})
        then = rule.get("then", {})
        if condition and then.get("required"):
            when = ", ".join(f"{key}={json.dumps(value.get('const'), ensure_ascii=False)}"
                             for key, value in condition.items())
            notes.append(f"{when} 이면 {', '.join(then['required'])} 필수")
    return notes


def field_rows(schema: dict, root: dict | None = None, prefix: str = "", depth: int = 0) -> list[dict]:
    """Flat rows (path, type, required, rule, description) of a JSON Schema, for the page."""
    root = root or schema
    schema = _resolve(schema, root)
    rows = []
    required = set(schema.get("required", []))
    for name, child in schema.get("properties", {}).items():
        child = _resolve(child, root)
        path = f"{prefix}{name}"
        notes = _conditions(child)
        rows.append({"path": path, "depth": depth, "type": _type_text(child), "required": name in required,
                     "rule": _rule_text(child), "description": " / ".join([child.get("description", ""), *notes]).strip(" /")})
        if "properties" in child:
            rows += field_rows(child, root, f"{path}.", depth + 1)
        items = child.get("items")
        if isinstance(items, dict):
            items = _resolve(items, root)
            if "properties" in items:
                rows += field_rows(items, root, f"{path}[].", depth + 1)
    return rows


def schema_sections() -> list[dict]:
    sections = []
    for name, (file_name, title, summary) in SCHEMAS.items():
        schema = load_schema(name)
        sections.append({
            "name": name, "file": file_name, "title": title, "summary": summary,
            "conditions": _conditions(schema), "rows": field_rows(schema),
            "examples": [{"file": file, "label": label,
                          "json": json.dumps(load_example(file), ensure_ascii=False, indent=2)}
                         for file, label in EXAMPLES.get(name, [])],
        })
    return sections


def operations_for_page() -> list[dict]:
    pages = []
    for op in OPERATIONS:
        pages.append({
            **op, "method": op["method"].upper(),
            "body_example_json": json.dumps(op["body_example"], ensure_ascii=False, indent=2) if op.get("body") else "",
            "body_rows": field_rows(op["body"]) if op.get("body") else [],
            "response_rows": [{"code": code, "text": text,
                               "json": json.dumps(example, ensure_ascii=False, indent=2) if example is not None else ""}
                              for code, (text, example) in op["responses"].items()],
            "try": op["id"] in TRY_PATHS,
        })
    return pages


def write_guide_file(path: Path = GUIDE_FILE) -> Path:
    path.write_text(json.dumps(openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    print(write_guide_file(Path(sys.argv[1]) if len(sys.argv) > 1 else GUIDE_FILE))


# ------------------------------------------------------------------ data structure
# Where each piece of state lives. The platform keeps no SQL database: its state is
# objects in two GCS buckets. The portal keeps its own database (here the reference
# portal's PostgreSQL tables); the platform never reads it.
DATA_STORES = [
    # (owner, location, written by, read by, contents)
    ("포탈 → 플랫폼", "gs://<요청 버킷>/approved/<request_id>/request.json", "포탈 (① 업로드)", "Provisioner",
     "승인된 요청 JSON 원본. 덮어쓰기 금지. 플랫폼에 전달하는 유일한 입력"),
    ("플랫폼", "gs://<번들 버킷>/tasks/<task>/applied-request.json", "Provisioner · 배포 빌드", "GET /tasks · /tasks/{task}",
     "과제 문서의 현재 상태 (과제당 1개). 성공한 CREATE · UPDATE · 바로 적용 결과로 갱신. 과제 정보의 기준"),
    ("플랫폼", "gs://<번들 버킷>/requests/<request_id>/<release | direct | scale | image>/", "Provisioner · 배포 빌드",
     "GET /requests/{id}", "요청별 처리 기록: approved-request.json · dispatch.json (접수) · result.json (바로 적용 결과) · "
     "postdeploy.json (pip 결과) · 배포 묶음 · manifest.json"),
    ("플랫폼", "gs://<번들 버킷>/platform-releases/<release_id>/release.json", "릴리스 게시 (운영자)", "Provisioner",
     "플랫폼 코드 버전. 요청의 source 를 비우면 최신 릴리스로 채움"),
    ("플랫폼", "Infrastructure Manager 배포 · Cloud Build 이력", "배포 빌드", "GET /requests/{id} 의 stages · build",
     "단계별 Terraform 상태, 빌드 로그"),
    ("포탈", "gs://<포탈 버킷>/ (applications · requests · schedule · cache)", "포탈 (Cloud Run)", "포탈 화면 · 예약 실행",
     "이 시험 포탈(07.portal-run)은 DB 대신 버킷에 JSON 으로 둠: 신청서, 요청 이력, 예약 실행 표식, 과제 목록 사본. "
     "플랫폼은 읽지 않음. 사내 포탈은 아래 표를 참고해 자체 DB 에 둠"),
]

DB_TABLES = [
    {"name": "users", "title": "포탈 계정",
     "description": "포탈 로그인 계정과 권한. 실제 포탈은 사내 SSO · 권한 체계로 대체.",
     "columns": [("email", "TEXT", "PK", "로그인 ID (이메일)"),
                 ("password_hash", "TEXT", "", "비밀번호 해시 (werkzeug). 평문 저장 안 함"),
                 ("role", "TEXT", "", "admin = 운영자 (전체 과제 · 과제 신청 · 일괄 · API 실행해 보기), member = 과제원 (자기 과제만)"),
                 ("created_at", "TEXT", "", "생성 시각 (UTC, ISO 8601)")]},
    {"name": "tasks", "title": "과제 목록 사본",
     "description": "GET /tasks 와 /tasks/{task} 결과의 사본. 화면 표시 · 권한 확인용. 기준은 플랫폼의 과제 문서이며 "
                    "목록 새로 읽기 · 요청 완료 때마다 통째로 다시 채움 (DELETE 후 INSERT).",
     "columns": [("task", "TEXT", "PK", "과제 이름 (task.name)"),
                 ("area", "TEXT", "", "구역 general · sa · com"),
                 ("display_name", "TEXT", "", "과제 표시 이름"),
                 ("compute", "TEXT", "", "gke · vm"),
                 ("running", "INTEGER", "", "1 = 실행 중, 0 = 종료"),
                 ("members", "TEXT (JSON 배열)", "", "과제원 이메일 목록 (document.identity.members). member 계정이 볼 수 있는 과제 판단"),
                 ("summary", "TEXT (JSON)", "", "GET /tasks 의 과제 요약 1건 전체 (urls · schedule · pods · document_version 등)"),
                 ("synced_at", "TEXT", "", "마지막 동기화 시각 (UTC)")]},
    {"name": "requests", "title": "요청 이력",
     "description": "포탈이 보낸 모든 요청과 마지막 결과. 진행 중인 요청은 화면을 열 때 GET /requests/{id} 로 갱신.",
     "columns": [("request_id", "TEXT", "PK", "요청번호 (JSON 의 request_id)"),
                 ("action", "TEXT", "", "CREATE · UPDATE · SCALE · BUILD_IMAGE"),
                 ("task", "TEXT", "→ tasks.task", "대상 과제. BUILD_IMAGE 는 이미지 이름, SCALE 은 빈 값"),
                 ("requested_by", "TEXT", "→ users.email", "요청한 계정. 예약 실행기는 scheduler@portal.local"),
                 ("status", "TEXT", "", "ACCEPTED · WAITING · QUEUED · RUNNING · SUCCEEDED · FAILED · PARTIAL · SUPERSEDED (대기 중 새 변경으로 합쳐짐), 그리고 포탈 전용 REJECTED (② 가 400 등으로 거절)"),
                 ("note", "TEXT", "", "화면 표시용 메모 (예: 자원 변경, 예약 종료)"),
                 ("payload", "TEXT (JSON)", "", "업로드한 요청 JSON 원본"),
                 ("result", "TEXT (JSON)", "", "② 응답 또는 마지막 GET /requests/{id} 응답"),
                 ("created_at", "TEXT", "", "요청 시각 (UTC)"),
                 ("updated_at", "TEXT", "", "마지막 상태 갱신 시각 (UTC)")]},
    {"name": "applications", "title": "Sandbox 신청",
     "description": "신청 화면의 값과 진행 단계. 승인되면 CREATE 요청(request_id)으로 제출됨. 인프라 JSON 에 없는 업무 정보(목적 · 기간 · 부서 · 인원)는 여기에만 있음.",
     "columns": [("task", "TEXT", "PK", "과제 코드 (= task.name)"),
                 ("status", "TEXT", "", "DRAFT 임시 저장 · PENDING 승인 대기 · REJECTED 반려 · SUBMITTED 제출됨"),
                 ("requested_by", "TEXT", "", "신청자 (대표관리자)"),
                 ("info", "TEXT (JSON)", "", "Sandbox명 · 분석 데이터 유형 · 분석 목적 · 활용 계획 · 분석 기간 · 사업 부서 · 과제 인원 · Jupyter Hub 사용 여부"),
                 ("form", "TEXT (JSON)", "", "신청 화면 값 그대로 (다시 열기 · 승인 시 CREATE 문서 생성)"),
                 ("request_id", "TEXT", "", "제출된 CREATE 요청 번호 (requests.request_id)"),
                 ("reason", "TEXT", "", "반려 사유"),
                 ("created_at", "TEXT", "", "신청 시각 (UTC) · 목록의 요청일"),
                 ("updated_at", "TEXT", "", "마지막 변경 시각 (UTC)")]},
    {"name": "schedule_runs", "title": "예약 실행 기록",
     "description": "예약 실행기(5분 타이머)가 같은 날 같은 일을 두 번 하지 않도록 남기는 기록. "
                    "저녁 자동 종료 뒤 과제원이 다시 켜면 그날은 다시 끄지 않음.",
     "columns": [("task", "TEXT", "PK", "과제 이름"),
                 ("day", "TEXT", "PK", "과제 시간대 기준 날짜 (YYYY-MM-DD)"),
                 ("kind", "TEXT", "PK", "start · stop"),
                 ("request_id", "TEXT", "→ requests.request_id", "그때 보낸 SCALE 요청번호")]},
]

# What a production portal usually adds on top of the reference tables.
DB_RECOMMENDATIONS = [
    ("승인", "approvals", "신청 · 결재 단계 (신청자, 결재자, 상태, 결재 시각). 승인 후 요청 JSON 의 approval 블록을 채움"),
    ("과제원 변경 이력", "requests.payload", "과제원 추가 · 삭제도 UPDATE 요청이므로 별도 테이블 없이 요청 이력으로 추적 가능"),
    ("문서 버전", "tasks.summary.document_version", "UPDATE 보낼 때 이 값 + 1. 400 (document_version …) 이면 다시 읽고 재작성"),
    ("이력 보관", "requests", "요청 JSON · 결과는 감사 자료. 삭제하지 않고 기간 보관 정책 적용"),
]


def db_columns_in_schema(schema_sql: str) -> dict[str, list[str]]:
    """Column names per table from CREATE TABLE statements (for the consistency test)."""
    import re

    tables = {}
    for name, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\);", schema_sql, re.S):
        tables[name] = [line.split()[0] for line in body.strip().splitlines()
                        if line.strip() and not line.strip().startswith("PRIMARY KEY")]
    return tables


# Reference tables for a portal that keeps a database (the tables above, as SQL).
# 07.portal-run itself keeps the same data as JSON objects in its bucket (db.py).
REFERENCE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    email TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    task TEXT PRIMARY KEY,
    area TEXT NOT NULL,
    display_name TEXT NOT NULL,
    compute TEXT NOT NULL,
    running INTEGER NOT NULL,
    members TEXT NOT NULL,
    summary TEXT NOT NULL,
    synced_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    task TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL,
    payload TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS applications (
    task TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    info TEXT NOT NULL,
    form TEXT NOT NULL,
    request_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedule_runs (
    task TEXT NOT NULL,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    request_id TEXT NOT NULL,
    PRIMARY KEY (task, day, kind)
);
"""
