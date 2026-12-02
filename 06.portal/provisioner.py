"""What the portal does towards the platform: put the request JSON in the request
bucket and call the Provisioner (Cloud Run). Both go through gcloud, with the
same identities submit-request.sh uses, so the VM needs nothing but gcloud."""
import json
import subprocess
import tempfile
import time
import urllib.error
import urllib.request


class ProvisionerError(RuntimeError):
    pass


class Provisioner:
    def __init__(self, config: dict):
        self.config = config
        self._token = ("", 0.0)
        self._url = config.get("provisioner_url", "")
        self._release = (None, 0.0)

    # ------------------------------------------------------------------ gcloud
    def gcloud(self, *args: str, impersonate: str = "") -> str:
        command = ["gcloud", *args]
        if self.config.get("gcloud_account"):
            command.append(f"--account={self.config['gcloud_account']}")
        if impersonate:
            command.append(f"--impersonate-service-account={impersonate}")
        result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise ProvisionerError(f"gcloud {' '.join(args[:3])} failed: {result.stderr.strip()[-400:]}")
        return result.stdout.strip()

    def url(self) -> str:
        if not self._url:
            self._url = self.gcloud(
                "run", "services", "describe", self.config["provisioner_service"],
                f"--project={self.config['gke_project']}", f"--region={self.config['region']}",
                "--format=value(status.url)", impersonate=self.config.get("describe_service_account", ""))
        return self._url

    def token(self) -> str:
        value, expires = self._token
        if time.time() > expires:
            value = self.gcloud(
                "auth", "print-identity-token", f"--audiences={self.url()}",
                impersonate=self.config["caller_service_account"])
            self._token = (value, time.time() + 45 * 60)
        return value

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
        """Upload approved/<request_id>/request.json, then POST /provision."""
        request_id = payload["request_id"]
        with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            self.gcloud("storage", "cp", "--if-generation-match=0", stream.name,
                        f"gs://{self.config['request_bucket']}/approved/{request_id}/request.json")
        return self.call("POST", "/provision", {"request_id": request_id})

    def latest_release(self) -> dict:
        """source block of the newest published platform release."""
        value, expires = self._release
        if value is None or time.time() > expires:
            bucket = self.config["bundle_bucket"]
            listing = self.gcloud("storage", "ls", "-l", f"gs://{bucket}/platform-releases/*/release.json")
            lines = sorted((line.split() for line in listing.splitlines() if "release.json" in line),
                           key=lambda parts: parts[1])
            if not lines:
                raise ProvisionerError("no platform release is published")
            release = json.loads(self.gcloud("storage", "cat", lines[-1][-1]))
            value = {key: release[key] for key in ("release_id", "archive_uri", "generation", "sha256")}
            self._release = (value, time.time() + 300)
        return value
