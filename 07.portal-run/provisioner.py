"""What the portal does towards the platform: put the request JSON in the request
bucket and call the Provisioner (Cloud Run).

06.portal ran gcloud with a person's account impersonating sbx-manager. Here the
portal's own Cloud Run service account does both directly:
  upload   Cloud Storage JSON API with the metadata-server access token
  call     HTTPS to the Provisioner with a metadata-server ID token
The call leaves through the VPC (Direct VPC egress or a connector, all traffic),
so the Provisioner (ingress: internal) accepts it as an internal request."""
import json
import time
import urllib.error
import urllib.request

import gcp


class ProvisionerError(RuntimeError):
    pass


class Provisioner:
    def __init__(self, config: dict):
        self.config = config
        self.requests = gcp.Bucket(config["request_bucket"])
        self.bundles = gcp.Bucket(config["bundle_bucket"])
        self._release = (None, 0.0)

    def url(self) -> str:
        url = self.config.get("provisioner_url", "")
        if not url:
            raise ProvisionerError("provisioner_url is not set (config / PORTAL_PROVISIONER_URL)")
        return url.rstrip("/")

    def token(self) -> str:
        try:
            return gcp.id_token(self.config.get("provisioner_audience") or self.url())
        except gcp.GcpError as error:
            raise ProvisionerError(str(error)) from error

    # ------------------------------------------------------------------ HTTP
    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.url() + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token()}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, {"error": raw.decode(errors="replace")[:400]}
        except urllib.error.URLError as error:
            raise ProvisionerError(f"cannot reach the Provisioner: {error.reason}") from error

    def get(self, path: str) -> dict:
        code, body = self.call("GET", path)
        if code != 200:
            raise ProvisionerError(body.get("error", f"HTTP {code}"))
        return body

    # ------------------------------------------------------------------ requests
    def submit(self, payload: dict) -> tuple[int, dict]:
        """Upload approved/<request_id>/request.json (never overwrite), then POST /provision."""
        request_id = payload["request_id"]
        try:
            self.requests.write(f"approved/{request_id}/request.json",
                                json.dumps(payload, ensure_ascii=False, indent=2).encode(), if_generation=0)
        except gcp.PreconditionFailed as error:
            raise ProvisionerError(f"request {request_id} is already uploaded") from error
        except gcp.GcpError as error:
            raise ProvisionerError(f"upload failed: {error}") from error
        return self.call("POST", "/provision", {"request_id": request_id})

    def latest_release(self) -> dict:
        """source block of the newest published platform release."""
        value, expires = self._release
        if value is None or time.time() > expires:
            try:
                items = [item for item in self.bundles.list("platform-releases/")
                         if item["name"].endswith("/release.json")]
                if not items:
                    raise ProvisionerError("no platform release is published")
                newest = max(items, key=lambda item: item["updated"])
                release = json.loads(self.bundles.read(newest["name"])[0])
            except gcp.GcpError as error:
                raise ProvisionerError(f"cannot read the platform release: {error}") from error
            value = {key: release[key] for key in ("release_id", "archive_uri", "generation", "sha256")}
            self._release = (value, time.time() + 300)
        return value
