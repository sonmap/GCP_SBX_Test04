"""Portal storage in Cloud Storage (no database server).

The method names are the ones 06.portal's PostgreSQL module had, so app.py and
scheduler.py call them the same way. Layout in the portal bucket:

  cache/tasks.json                    task list copy (GET /tasks + members), rewritten by "목록 새로 읽기"
  requests/<request_id>.json          one request the portal sent: who · note · payload · last result
  applications/<task>.json            Sandbox 신청: form, status, reason (the only data that exists nowhere else)
  schedule/<day>/<task>-<kind>        empty marker: the schedule already ran that day ("create only if absent")

Every rewrite is conditional on the generation that was read, so two writers
never overwrite each other (the loser reads again and retries). The request
list is built from object metadata, so a list page does not open every file.
"""
import json
import os
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from gcp import Bucket, MemoryBucket, NotFound, PreconditionFailed

# DISPATCHED: an UPGRADE handed every task over as its own request (followed there).
# SUPERSEDED: replaced in the queue by a newer document of the task (never started).
FINAL_STATUSES = ("SUCCEEDED", "FAILED", "PARTIAL", "REJECTED", "DISPATCHED", "SUPERSEDED")
TASKS = "cache/tasks.json"
RETRIES = 5
TASKS_MEMO_SECONDS = 10


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=1).encode()


def _meta(value: str) -> str:
    """Custom metadata is sent as HTTP headers by some tools: keep it ASCII."""
    return urllib.parse.quote(str(value)[:300], safe=" @.-_:/()")


def _unmeta(value: str) -> str:
    return urllib.parse.unquote(value or "")


def bucket_named(name: str = ""):
    """The portal bucket; "memory" (or nothing, outside Cloud Run) keeps everything in memory."""
    name = name or os.environ.get("PORTAL_BUCKET", "")
    if not name or name == "memory":
        if os.environ.get("K_SERVICE"):
            raise RuntimeError("portal_bucket / PORTAL_BUCKET is not set")
        return MemoryBucket()
    return Bucket(name)


class Database:
    def __init__(self, bucket=None, name: str = ""):
        self.bucket = bucket if bucket is not None else bucket_named(name)
        self._tasks = ([], 0.0)

    def init(self) -> None:
        """Nothing to create: the bucket exists (made once with gcloud, README 2장)."""

    # ------------------------------------------------------------------ helpers
    def _read(self, path: str) -> tuple[dict | None, int]:
        try:
            data, generation = self.bucket.read(path)
        except NotFound:
            return None, 0
        return json.loads(data), generation

    def _change(self, path: str, change, metadata_of=None) -> dict:
        """Read · change · write only if unchanged; retried when someone else wrote first."""
        for _ in range(RETRIES):
            current, generation = self._read(path)
            value = change(current)
            try:
                self.bucket.write(path, _dump(value), generation,
                                  metadata_of(value) if metadata_of else None)
                return value
            except PreconditionFailed:
                time.sleep(0.2)
        raise RuntimeError(f"{path} kept changing; try again")

    # ------------------------------------------------------------------ users
    def user(self, email: str) -> dict | None:
        """Accounts live in Okta; the portal keeps none (auth.py decides the role)."""
        return None

    # ------------------------------------------------------------------ tasks
    def replace_tasks(self, summaries: list[dict], members: dict[str, list[str]]) -> None:
        """Copy of the Provisioner's task list (the task documents are the truth)."""
        rows = [{"task": item["task"], "area": item["area"], "display_name": item["display_name"],
                 "compute": item["compute"], "running": int(item["running"]),
                 "members": members.get(item["task"], []), "summary": item, "synced_at": now()}
                for item in sorted(summaries, key=lambda entry: entry["task"])]
        self.bucket.write(TASKS, _dump(rows))
        self._tasks = (rows, time.time() + TASKS_MEMO_SECONDS)

    def tasks(self) -> list[dict]:
        rows, until = self._tasks
        if time.time() > until:
            rows = self._read(TASKS)[0] or []
            self._tasks = (rows, time.time() + TASKS_MEMO_SECONDS)
        return json.loads(json.dumps(rows))

    # ------------------------------------------------------------------ requests
    @staticmethod
    def _request_metadata(row: dict) -> dict:
        return {key: _meta(row[key]) for key in
                ("action", "task", "requested_by", "status", "note", "created_at", "updated_at")}

    def add_request(self, payload: dict, requested_by: str, status: str, note: str, result: dict) -> None:
        task = payload.get("task", {}).get("name", "") if isinstance(payload.get("task"), dict) else payload.get("task", "")
        if payload["action"] == "BUILD_IMAGE":
            task = payload["image"]["name"]
        row = {"request_id": payload["request_id"], "action": payload["action"], "task": task or "",
               "requested_by": requested_by, "status": status, "note": note, "payload": payload,
               "result": result, "created_at": now(), "updated_at": now()}
        self.bucket.write(f"requests/{payload['request_id']}.json", _dump(row), 0, self._request_metadata(row))

    def update_request(self, request_id: str, status: str, result: dict) -> None:
        def change(row):
            if row is None:
                raise KeyError(request_id)
            return dict(row, status=status, result=result, updated_at=now())
        self._change(f"requests/{request_id}.json", change, self._request_metadata)

    def requests(self, limit: int = 100, task: str = "") -> list[dict]:
        """Newest first, from object metadata only (no `payload` / `result` in these rows)."""
        rows = []
        for item in self.bucket.list("requests/"):
            meta = item["metadata"]
            row = {"request_id": item["name"].removeprefix("requests/").removesuffix(".json")}
            row.update({key: _unmeta(meta.get(key, "")) for key in
                        ("action", "task", "requested_by", "status", "note", "created_at", "updated_at")})
            if not task or row["task"] == task:
                rows.append(row)
        rows.sort(key=lambda row: (row["created_at"], row["request_id"]), reverse=True)
        return rows[:limit]

    def request(self, request_id: str) -> dict | None:
        return self._read(f"requests/{request_id}.json")[0]

    def open_requests(self) -> list[dict]:
        return [{"request_id": row["request_id"]} for row in self.requests(10_000)
                if row["status"] not in FINAL_STATUSES]

    # ------------------------------------------------------------------ applications (Sandbox 신청)
    # DRAFT 임시 저장 · PENDING 승인 대기 · REJECTED 반려 · SUBMITTED 승인되어 CREATE 제출됨.
    # info = 화면 정보 (분석 목적 · 기간 · 부서 · 인원 …), form = 신청 화면 값 (다시 열기 · 승인 때 사용).
    def save_application(self, task: str, status: str, requested_by: str, info: dict, form: dict,
                         request_id: str = "", reason: str = "") -> None:
        def change(current):
            return {"task": task, "status": status, "requested_by": requested_by, "info": info, "form": form,
                    "request_id": request_id, "reason": reason,
                    "created_at": current["created_at"] if current else now(), "updated_at": now()}
        self._change(f"applications/{task}.json", change,
                     lambda row: {"status": row["status"], "requested_by": _meta(row["requested_by"])})

    def application(self, task: str) -> dict | None:
        return self._read(f"applications/{task}.json")[0]

    def applications(self) -> list[dict]:
        names = [item["name"] for item in self.bucket.list("applications/") if item["name"].endswith(".json")]
        with ThreadPoolExecutor(max_workers=16) as pool:
            rows = [row for row, _ in pool.map(self._read, names) if row]
        return sorted(rows, key=lambda row: row["created_at"], reverse=True)

    def delete_application(self, task: str) -> None:
        self.bucket.delete(f"applications/{task}.json")

    # ------------------------------------------------------------------ schedule
    def schedule_done(self, task: str, day: str, kind: str) -> bool:
        try:
            self.bucket.read(f"schedule/{day}/{task}-{kind}")
            return True
        except NotFound:
            return False

    def mark_schedule(self, task: str, day: str, kind: str, request_id: str) -> None:
        try:
            self.bucket.write(f"schedule/{day}/{task}-{kind}", request_id.encode(), 0, content_type="text/plain")
        except PreconditionFailed:
            pass  # already marked (another run got there first)
