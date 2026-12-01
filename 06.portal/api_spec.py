"""API specification for portal developers: what the platform accepts and returns.

One source for three outputs:
  * the web page /api-docs of this portal
  * /api-docs/openapi.json (OpenAPI 3.1, for Swagger UI / Postman / code generators)
  * 08.portal-guide/openapi.json in the repository (written by `python3 api_spec.py`)

The request bodies are the JSON Schemas the Provisioner itself validates with
(03.sandbox_deploy/03.1.request/*.schema.json), so the page never drifts from them."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
REQUEST_DIR = HERE.parent / "03.sandbox_deploy" / "03.1.request"
GUIDE_FILE = HERE.parent / "08.portal-guide" / "openapi.json"

SCHEMAS = {
    "TaskDocument": ("sandbox-request.schema.json", "과제 문서 (CREATE · UPDATE)",
                     "과제 1개 = 문서 1개. 신규는 CREATE, 이후 변경은 현재 문서를 읽어 고친 뒤 UPDATE."),
    "BulkScale": ("bulk-scale.schema.json", "일괄 시작 · 종료 (SCALE)",
                  "과제 목록(tasks) 또는 선택 조건(selector) 중 하나로 여러 과제를 한 번에 시작 · 종료."),
    "ImageBuild": ("image-build.schema.json", "이미지 생성 (BUILD_IMAGE)",
                   "바탕 이미지 위에 pip · apt 패키지를 얹어 새 이미지를 만듦."),
}

# Example request files shown under each schema (03.1.request/examples).
EXAMPLES = {
    "TaskDocument": [("v21-task01-packages-schedule.json", "UPDATE: 자원 · pip · 일정"),
                     ("v21-stop-task01.json", "UPDATE: 종료 (바로 적용)"),
                     ("v21-task31-pods.json", "CREATE: Pod 여러 개"),
                     ("v21-task41-gpu-vm.json", "CREATE: GPU VM")],
    "BulkScale": [("v21-scale-tasks.json", "과제 지정 종료"), ("v21-scale-all.json", "전체 종료")],
    "ImageBuild": [("v21-image-build.json", "TensorFlow + Java 이미지")],
}

ERROR = {"type": "object", "properties": {"error": {"type": "string"}, "request_id": {"type": "string"},
                                          "detail": {"type": "string"}}}

STATUS_VALUES = ["UPLOADED", "ACCEPTED", "QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "PARTIAL", "NOT_FOUND"]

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
            "202": ("배포 접수 (CREATE · UPDATE · BUILD_IMAGE)", {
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
                          "steps": [{"id": "terraform", "status": "SUCCESS"}, {"id": "alb", "status": "SUCCESS"}]},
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
        "description": "이미지 저장소의 이미지 (최신순). 바탕 이미지 선택 · 과제 이미지 변경에 uri(digest) 를 그대로 사용.",
        "responses": {"200": ("이미지 목록", {
            "repository": "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge-509423/ar-sbxtest01-platform",
            "images": [{"name": "sbx-user-jupyter-ml", "tags": ["v1"], "updated": "2026-12-01T06:38:55Z",
                        "uri": "asia-northeast3-docker.pkg.dev/…/sbx-user-jupyter-ml@sha256:20237a2c…"}]})},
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
             "images": "/images", "health": "/health", "request-status": "/requests/{request_id}"}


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
            item["parameters"] = [{"name": name, "in": where, "required": True, "description": text,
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
