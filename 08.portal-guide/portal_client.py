"""Reference client for the portal team.

Everything the portal needs to drive the Sandbox platform, in one file:
upload the request JSON, call Cloud Run, follow the result, read the state.
Port it to the portal's own language; the HTTP calls are the contract.

    from portal_client import SandboxClient
    client = SandboxClient(provisioner_url="https://run-sbxtest01-provisioner-xxxx.a.run.app",
                           request_bucket="gcp-sbx-gke01-sbxtest01-requests")
    document = client.get_task("task01")["document"]          # current task document
    document["workload"]["running"] = False                    # change values
    result = client.submit(client.as_update(document, requested_by="user01@sonmap.net"))
    if result["status"] not in client.FINAL:
        result = client.wait(result["request_id"])

Authentication: Application Default Credentials. On a GCP VM the attached
service account is used; elsewhere set GOOGLE_APPLICATION_CREDENTIALS (Workload
Identity Federation configuration). Requires google-auth and requests.
"""
import copy
import json
import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import quote

FINAL = ("SUCCEEDED", "FAILED", "PARTIAL")
REQUEST_RE = re.compile(r"^REQ-[A-Z0-9-]{6,64}$")
# Fields the platform fills or checks per request; never copied from an old document.
ENVELOPE = ("schema_version", "request_id", "approval", "action", "document_version", "requested_by")


class SandboxError(RuntimeError):
    """The platform refused the request or could not be reached."""

    def __init__(self, message: str, status_code: int = 0, body: dict | None = None):
        super().__init__(message)
        self.status_code, self.body = status_code, body or {}


def new_request_id(label: str) -> str:
    """REQ-<LABEL>-<UTC time>-<random>. A number can be used only once."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    label = re.sub(r"[^A-Z0-9]", "", label.upper())[:20] or "PORTAL"
    return f"REQ-{label}-{stamp}-{secrets.token_hex(2).upper()}"


def approval_block(approval_id: str, approved_at: str | None = None) -> dict:
    return {
        "status": "APPROVED",
        "approval_id": approval_id,
        "approved_at": approved_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


class GoogleAuth:
    """ID token for Cloud Run and an access token for Cloud Storage (ADC)."""

    def __init__(self, audience: str):
        import google.auth
        import google.auth.transport.requests
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import id_token

        self._request = google.auth.transport.requests.Request()
        self._id_token, self.audience = id_token, audience
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/devstorage.read_write"])
        self.storage = AuthorizedSession(credentials)
        import requests

        self.http = requests.Session()
        self._token, self._expires = "", 0.0

    def bearer(self) -> str:
        if time.time() > self._expires:
            self._token = self._id_token.fetch_id_token(self._request, self.audience)
            self._expires = time.time() + 45 * 60
        return self._token


class SandboxClient:
    FINAL = FINAL

    def __init__(self, provisioner_url: str, request_bucket: str, auth=None, poll_seconds: int = 30):
        self.url = provisioner_url.rstrip("/")
        self.bucket = request_bucket
        self.auth = auth or GoogleAuth(self.url)
        self.poll_seconds = poll_seconds

    # ------------------------------------------------------------------ HTTP
    def _call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        response = self.auth.http.request(
            method, self.url + path, timeout=300,
            headers={"Authorization": f"Bearer {self.auth.bearer()}", "Content-Type": "application/json"},
            data=json.dumps(body) if body is not None else None,
        )
        try:
            payload = response.json()
        except ValueError:
            payload = {"error": response.text[:400]}
        return response.status_code, payload

    def _get(self, path: str) -> dict:
        code, body = self._call("GET", path)
        if code != 200:
            raise SandboxError(body.get("error", f"HTTP {code}"), code, body)
        return body

    # ------------------------------------------------------------------ lookups
    def list_tasks(self) -> list[dict]:
        """GET /tasks: summary of every applied task."""
        return self._get("/tasks")["tasks"]

    def get_task(self, task: str) -> dict:
        """GET /tasks/<task>: {"document": <current task document>, "summary": {...}}."""
        return self._get(f"/tasks/{quote(task)}")

    def task_resources(self, task: str) -> dict:
        """GET /tasks/<task>/resources: running Pods and their requests, or the VM state."""
        return self._get(f"/tasks/{quote(task)}/resources")

    def list_images(self) -> list[dict]:
        return self._get("/images")["images"]

    def request_status(self, request_id: str) -> dict:
        """GET /requests/<id>. 404 (unknown number) is returned as status NOT_FOUND."""
        code, body = self._call("GET", f"/requests/{quote(request_id)}")
        if code not in (200, 404):
            raise SandboxError(body.get("error", f"HTTP {code}"), code, body)
        return body

    # ------------------------------------------------------------------ requests
    def upload(self, payload: dict) -> None:
        """approved/<request_id>/request.json, never overwriting an existing object."""
        request_id = payload["request_id"]
        response = self.auth.storage.post(
            f"https://storage.googleapis.com/upload/storage/v1/b/{self.bucket}/o",
            params={"uploadType": "media", "name": f"approved/{request_id}/request.json", "ifGenerationMatch": "0"},
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, timeout=60,
        )
        if response.status_code == 412:
            raise SandboxError(f"request_id already used: {request_id}", 412)
        if response.status_code != 200:
            raise SandboxError(f"upload failed: HTTP {response.status_code}", response.status_code)

    def submit(self, payload: dict) -> dict:
        """Upload, then POST /provision. Returns the answer of the platform.

        200 -> applied directly (status SUCCEEDED / PARTIAL / FAILED)
        202 -> accepted, follow it with wait() or request_status()
        400 -> SandboxError with the reason; nothing was created"""
        if not REQUEST_RE.fullmatch(payload.get("request_id", "")):
            raise SandboxError("request_id must match ^REQ-[A-Z0-9-]{6,64}$")
        self.upload(payload)
        return self.provision(payload["request_id"])

    def provision(self, request_id: str) -> dict:
        """POST /provision alone. Safe to repeat for the same number (it is not run twice)."""
        code, body = self._call("POST", "/provision", {"request_id": request_id})
        if code in (200, 202):
            return {**body, "http_status": code}
        raise SandboxError(body.get("error", f"HTTP {code}"), code, body)

    def wait(self, request_id: str, timeout_seconds: int = 3600) -> dict:
        """Poll GET /requests/<id> until SUCCEEDED / FAILED / PARTIAL."""
        deadline = time.time() + timeout_seconds
        while True:
            status = self.request_status(request_id)
            if status.get("status") in FINAL or status.get("status") == "NOT_FOUND":
                return status
            if time.time() > deadline:
                raise SandboxError(f"still {status.get('status')} after {timeout_seconds}s", 0, status)
            time.sleep(self.poll_seconds)

    # ------------------------------------------------------------------ documents
    @staticmethod
    def as_update(document: dict, requested_by: str, approval_id: str = "") -> dict:
        """The edited task document as a new UPDATE request.

        Start from get_task(task)["document"], change values, pass it here. The
        document_version moves on by one, so a second person editing an older
        copy is refused (400) instead of silently overwriting."""
        update = copy.deepcopy(document)
        for key in ENVELOPE:
            update.pop(key, None)
        request_id = new_request_id(document["task"]["name"])
        update.update(
            schema_version="2.1", request_id=request_id, action="UPDATE", requested_by=requested_by,
            document_version=document.get("document_version", 0) + 1,
            approval=approval_block(approval_id or request_id),
        )
        return update

    @staticmethod
    def scale_request(running: bool, requested_by: str, tasks: list[str] | None = None,
                      selector: dict | None = None, reason: str = "", approval_id: str = "") -> dict:
        """SCALE: start or stop several tasks. Give tasks, or a selector ({"all": true} / {"area": "sa"})."""
        if (tasks is None) == (selector is None):
            raise ValueError("give tasks or selector")
        request_id = new_request_id("SCALE")
        payload = {
            "schema_version": "2.1", "request_id": request_id, "requested_by": requested_by,
            "approval": approval_block(approval_id or request_id), "action": "SCALE",
            "workload": {"running": running},
        }
        payload.update({"tasks": sorted(set(tasks))} if tasks is not None else {"selector": selector})
        if reason:
            payload["reason"] = reason
        return payload
