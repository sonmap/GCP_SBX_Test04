"""Google Cloud calls the portal needs, with nothing but the standard library.

On Cloud Run the tokens come from the metadata server (the service's own
service account), so the container needs no gcloud and no Google client
library. On a PC (local run) the same calls fall back to `gcloud auth ...`.

  access_token()            OAuth access token (Cloud Storage JSON API)
  id_token(audience)        ID token to call the Provisioner (Cloud Run)
  verify_google_id_token()  check the token Cloud Scheduler sends to /internal/schedule
  Bucket                    Cloud Storage objects: read · write (generation match) · list · metadata
  MemoryBucket              the same in memory (tests, a quick local run)
"""
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default"
STORAGE = "https://storage.googleapis.com/storage/v1"
UPLOAD = "https://storage.googleapis.com/upload/storage/v1"
TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"


class GcpError(RuntimeError):
    pass


class PreconditionFailed(GcpError):
    """The object changed (or exists) since it was read: read again and retry."""


class NotFound(GcpError):
    pass


# ---------------------------------------------------------------------- tokens
_CACHE: dict[str, tuple[str, float]] = {}


def on_cloud_run() -> bool:
    return bool(os.environ.get("K_SERVICE"))


def _metadata(path: str) -> str:
    request = urllib.request.Request(f"{METADATA}/{path}", headers={"Metadata-Flavor": "Google"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.read().decode()


def _gcloud(*args: str) -> str:
    if not shutil.which("gcloud"):
        raise GcpError("no metadata server and no gcloud: cannot get a token")
    result = subprocess.run(["gcloud", *args], capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise GcpError(f"gcloud {' '.join(args[:3])} failed: {result.stderr.strip()[-300:]}")
    return result.stdout.strip()


def access_token() -> str:
    value, expires = _CACHE.get("access", ("", 0.0))
    if time.time() < expires:
        return value
    try:
        body = json.loads(_metadata("token"))
        value, lifetime = body["access_token"], int(body.get("expires_in", 300))
    except (OSError, ValueError, KeyError):
        if on_cloud_run():
            raise GcpError("metadata server did not give an access token")
        value, lifetime = _gcloud("auth", "print-access-token"), 600
    _CACHE["access"] = (value, time.time() + max(lifetime - 120, 30))
    return value


def id_token(audience: str) -> str:
    key = f"id:{audience}"
    value, expires = _CACHE.get(key, ("", 0.0))
    if time.time() < expires:
        return value
    try:
        value = _metadata("identity?audience=" + urllib.parse.quote(audience, safe="") + "&format=full")
    except OSError:
        if on_cloud_run():
            raise GcpError("metadata server did not give an ID token")
        impersonate = os.environ.get("PORTAL_LOCAL_CALLER", "")
        args = ["auth", "print-identity-token", f"--audiences={audience}"]
        if impersonate:
            args.append(f"--impersonate-service-account={impersonate}")
        value = _gcloud(*args)
    _CACHE[key] = (value, time.time() + 45 * 60)
    return value


def verify_google_id_token(token: str, audience: str, allowed_emails: list[str]) -> dict:
    """Checks a Google-signed ID token (Cloud Scheduler → /internal/schedule).
    Google's tokeninfo endpoint checks the signature and expiry; we check the
    audience and the caller. Raises GcpError when the token is not acceptable."""
    url = f"{TOKENINFO}?id_token={urllib.parse.quote(token, safe='')}"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            claims = json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise GcpError(f"token rejected ({error.code})") from error
    except OSError as error:
        raise GcpError(f"cannot reach tokeninfo: {error}") from error
    if claims.get("aud") != audience:
        raise GcpError("token audience does not match")
    if str(claims.get("email_verified")).lower() != "true" or claims.get("email") not in allowed_emails:
        raise GcpError(f"caller not allowed: {claims.get('email', '?')}")
    return claims


# ---------------------------------------------------------------------- storage
def _call(method: str, url: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
    request = urllib.request.Request(url, method=method, data=data,
                                     headers={"Authorization": f"Bearer {access_token()}", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:300]
        if error.code == 412:
            raise PreconditionFailed(detail) from error
        if error.code == 404:
            raise NotFound(detail) from error
        raise GcpError(f"Cloud Storage {method} {error.code}: {detail}") from error
    except urllib.error.URLError as error:
        raise GcpError(f"cannot reach Cloud Storage: {error.reason}") from error


class Bucket:
    """One bucket. Objects are JSON (or empty markers); custom metadata carries
    the few fields a list page needs, so a list never reads every object."""

    def __init__(self, name: str):
        self.name = name

    def _object_url(self, path: str) -> str:
        return f"{STORAGE}/b/{self.name}/o/{urllib.parse.quote(path, safe='')}"

    def read(self, path: str) -> tuple[bytes, int]:
        """(content, generation). NotFound when the object is not there."""
        meta = json.loads(_call("GET", self._object_url(path) + "?fields=generation"))
        data = _call("GET", self._object_url(path) + f"?alt=media&generation={meta['generation']}")
        return data, int(meta["generation"])

    def write(self, path: str, data: bytes, if_generation: int | None = None,
              metadata: dict | None = None, content_type: str = "application/json") -> int:
        """if_generation: 0 = only when absent, N = only when unchanged since read, None = always."""
        query = {"uploadType": "multipart", "name": path}
        if if_generation is not None:
            query["ifGenerationMatch"] = str(if_generation)
        boundary = "portal-" + os.urandom(8).hex()
        resource = {"name": path, "contentType": content_type, "metadata": metadata or {}}
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(resource)}\r\n--{boundary}\r\nContent-Type: {content_type}\r\n\r\n").encode() \
            + data + f"\r\n--{boundary}--".encode()
        answer = _call("POST", f"{UPLOAD}/b/{self.name}/o?{urllib.parse.urlencode(query)}", body,
                       {"Content-Type": f"multipart/related; boundary={boundary}"})
        return int(json.loads(answer)["generation"])

    def list(self, prefix: str) -> list[dict]:
        """[{"name", "generation", "metadata", "updated"}] for every object under prefix."""
        items, token = [], ""
        while True:
            query = {"prefix": prefix, "fields": "items(name,generation,metadata,updated),nextPageToken",
                     "maxResults": "1000"}
            if token:
                query["pageToken"] = token
            page = json.loads(_call("GET", f"{STORAGE}/b/{self.name}/o?{urllib.parse.urlencode(query)}"))
            items += [{"name": item["name"], "generation": int(item["generation"]),
                       "metadata": item.get("metadata", {}), "updated": item.get("updated", "")}
                      for item in page.get("items", [])]
            token = page.get("nextPageToken", "")
            if not token:
                return items

    def delete(self, path: str) -> None:
        try:
            _call("DELETE", self._object_url(path))
        except NotFound:
            pass


class MemoryBucket:
    """Bucket stand-in kept in memory, with the same generation rules."""

    def __init__(self, name: str = "memory"):
        self.name = name
        self.objects: dict[str, tuple[bytes, int, dict]] = {}
        self._generation = 0

    def read(self, path: str) -> tuple[bytes, int]:
        if path not in self.objects:
            raise NotFound(path)
        data, generation, _ = self.objects[path]
        return data, generation

    def write(self, path: str, data: bytes, if_generation: int | None = None,
              metadata: dict | None = None, content_type: str = "application/json") -> int:
        current = self.objects.get(path, (b"", 0, {}))[1]
        if if_generation is not None and if_generation != current:
            raise PreconditionFailed(path)
        self._generation += 1
        self.objects[path] = (data, self._generation, dict(metadata or {}))
        return self._generation

    def list(self, prefix: str) -> list[dict]:
        return [{"name": name, "generation": generation, "metadata": dict(metadata), "updated": ""}
                for name, (_, generation, metadata) in sorted(self.objects.items()) if name.startswith(prefix)]

    def delete(self, path: str) -> None:
        self.objects.pop(path, None)
