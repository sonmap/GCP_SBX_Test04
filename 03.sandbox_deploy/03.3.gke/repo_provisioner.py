#!/usr/bin/env python3
"""Task Git repository (improvement 15). Run by the deploy build after the ALB step:

    repo_provisioner.py <approved request: gs:// URI or JSON path>

What it does for a task whose request has repository.create = true:
  1. the repository: made once (from GIT_TEMPLATE_REPO, or empty with a README);
     an existing one is kept as it is
  2. a deploy key with write access, one per task (title sandbox-<task>)
  3. Secret Manager secret GIT_SECRET_NAME (GKE project): clone URL, SSH host and
     port, known hosts and the private key, readable by the task's service account
  4. tasks/<task>/repository.json (and repository.json next to the request) for
     GET /tasks/<task> and GET /requests/<id>
The Hub config (50-workload) reads the secret on login and clones the repository
into the member's home.

Providers: GIT_PROVIDER=github now. GIT_PROVIDER=ssm is the in-house Git the
platform moves to later: SsmProvider has the same methods and is the only part
that changes. The rest (secret, Hub config, request field) stays.

The GitHub token is read from Secret Manager (GIT_TOKEN_SECRET) and is never
printed or written anywhere. This step never fails the deployment: a problem is
printed, recorded with status ERROR, and the exit code is 0.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gcloud(*args, data: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["gcloud", *args], input=data, capture_output=True, check=False)
    if check and result.returncode:
        raise RuntimeError(f"gcloud {' '.join(args[:3])} failed: {result.stderr.decode(errors='replace')[-800:]}")
    return result


class GitHubProvider:
    """GitHub REST API with a token from Secret Manager."""
    api = "https://api.github.com"

    def __init__(self, token: str, owner: str, template: str):
        self.token, self.owner, self.template = token, owner, template

    def call(self, method: str, path: str, body: dict | None = None, ok_missing: bool = False):
        request = urllib.request.Request(
            self.api + path, method=method, data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "sandbox-repo-provisioner"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read()
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as error:
            if ok_missing and error.code == 404:
                return None
            detail = error.read().decode(errors="replace")[:500]
            raise RuntimeError(f"GitHub {method} {path}: HTTP {error.code} {detail}") from None

    def ensure_repository(self, name: str, description: str) -> dict:
        existing = self.call("GET", f"/repos/{self.owner}/{name}", ok_missing=True)
        if existing is not None:
            return {"web_url": existing["html_url"], "created": False}
        body = {"name": name, "private": True, "description": description}
        if self.template:
            self.call("POST", f"/repos/{self.template}/generate", {**body, "owner": self.owner})
        else:
            login = self.call("GET", "/user")["login"]
            path = "/user/repos" if login.lower() == self.owner.lower() else f"/orgs/{self.owner}/repos"
            self.call("POST", path, {**body, "auto_init": True})
        # A repository made from a template appears a moment later.
        for _ in range(15):
            created = self.call("GET", f"/repos/{self.owner}/{name}", ok_missing=True)
            if created is not None:
                return {"web_url": created["html_url"], "created": True}
            time.sleep(2)
        raise RuntimeError(f"repository {self.owner}/{name} did not appear after creation")

    def deploy_keys(self, name: str) -> list[dict]:
        return self.call("GET", f"/repos/{self.owner}/{name}/keys") or []

    def add_deploy_key(self, name: str, title: str, public_key: str) -> None:
        self.call("POST", f"/repos/{self.owner}/{name}/keys", {"title": title, "key": public_key, "read_only": False})

    def remove_deploy_key(self, name: str, key_id: int) -> None:
        self.call("DELETE", f"/repos/{self.owner}/{name}/keys/{key_id}")

    def known_hosts(self, host: str, port: int) -> str:
        """Host keys GitHub publishes (/meta), so the Pod checks the server it talks to."""
        keys = self.call("GET", "/meta").get("ssh_keys", [])
        label = host if port == 22 else f"[{host}]:{port}"
        return "".join(f"{label} {key}\n" for key in keys)


class SsmProvider:
    """In-house Git server (SSM). Fill in when the platform moves: the same
    methods as GitHubProvider, against the server's API."""

    def __init__(self, token: str, owner: str, template: str):
        self.token, self.owner, self.template = token, owner, template

    def _todo(self, *_args, **_kwargs):
        raise NotImplementedError("GIT_PROVIDER=ssm: the in-house Git API is not connected yet (SsmProvider)")

    ensure_repository = deploy_keys = add_deploy_key = remove_deploy_key = known_hosts = _todo


PROVIDERS = {"github": GitHubProvider, "ssm": SsmProvider}


def key_body(public_key: str) -> str:
    """'ssh-ed25519 AAAA...' without the comment, as GitHub lists it."""
    return " ".join(public_key.split()[:2])


def new_key_pair(task: str) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp, "key")
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"sandbox-{task}", "-f", str(path)],
                       check=True, capture_output=True)
        return path.read_text(), Path(f"{path}.pub").read_text().strip()


def read_secret(project: str, name: str) -> dict | None:
    result = gcloud("secrets", "versions", "access", "latest", f"--secret={name}", f"--project={project}", check=False)
    if result.returncode:
        return None
    try:
        return json.loads(result.stdout)
    except ValueError:
        return None


def write_secret(project: str, region: str, name: str, task: str, value: dict, reader: str) -> None:
    if gcloud("secrets", "describe", name, f"--project={project}", "--format=value(name)", check=False).returncode:
        gcloud("secrets", "create", name, f"--project={project}", "--replication-policy=user-managed",
               f"--locations={region}", f"--labels=sandbox-task={task},managed-by=sandbox-platform")
    added = gcloud("secrets", "versions", "add", name, f"--project={project}", "--data-file=-", "--format=value(name)",
                   data=json.dumps(value).encode()).stdout.decode().strip()
    # Older versions hold keys that are no longer on the repository.
    listed = gcloud("secrets", "versions", "list", name, f"--project={project}", "--filter=state=ENABLED",
                    "--format=value(name)").stdout.decode().split()
    for version in listed:
        if added and version.rsplit("/", 1)[-1] != added.rsplit("/", 1)[-1]:
            gcloud("secrets", "versions", "destroy", version.rsplit("/", 1)[-1], f"--secret={name}",
                   f"--project={project}", "--quiet", check=False)
    grant_reader(project, name, reader)


def grant_reader(project: str, name: str, reader: str) -> None:
    gcloud("secrets", "add-iam-policy-binding", name, f"--project={project}",
           f"--member=serviceAccount:{reader}", "--role=roles/secretmanager.secretAccessor", "--condition=None",
           "--format=none")


def provision(request: dict, env: dict) -> dict:
    task = request["task"]["name"]
    project, region = env["SBX_GKE_PROJECT"], env["GCP_REGION"]
    provider_name, owner = env["GIT_PROVIDER"], env["GIT_OWNER"]
    repo, secret_name = env["GIT_REPO_NAME"], env["GIT_SECRET_NAME"]
    ssh_host, ssh_port = env.get("GIT_SSH_HOST", "ssh.github.com"), int(env.get("GIT_SSH_PORT", "443"))
    reader = request["identity"]["jupyter_gsa"]["email"]

    token = gcloud("secrets", "versions", "access", "latest", f"--secret={env['GIT_TOKEN_SECRET']}",
                   f"--project={project}").stdout.decode().strip()
    if not token:
        raise RuntimeError(f"secret {env['GIT_TOKEN_SECRET']} is empty")
    provider = PROVIDERS[provider_name](token, owner, env.get("GIT_TEMPLATE_REPO", ""))

    description = f"Sandbox {task} · {request['task'].get('display_name', '')}".strip(" ·")
    repository = provider.ensure_repository(repo, description[:300])
    print(f"[OK] repository {owner}/{repo} {'created' if repository['created'] else 'exists'}", flush=True)

    title = f"sandbox-{task}"
    stored = read_secret(project, secret_name)
    keys = provider.deploy_keys(repo)
    on_repo = {key_body(item["key"]) for item in keys}
    if stored and stored.get("public_key") and key_body(stored["public_key"]) in on_repo \
            and stored.get("clone_url", "").endswith(f"/{owner}/{repo}.git"):
        # Key and settings are in place; make sure the (possibly new) service account can read them.
        grant_reader(project, secret_name, reader)
        print(f"[OK] deploy key and secret {secret_name} unchanged", flush=True)
    else:
        private_key, public_key = new_key_pair(task)
        provider.add_deploy_key(repo, title, public_key)
        for item in keys:
            if item.get("title") == title:
                provider.remove_deploy_key(repo, item["id"])
        known_hosts = env.get("GIT_KNOWN_HOSTS") or provider.known_hosts(ssh_host, ssh_port)
        domains = [item.strip() for item in env.get("MEMBER_EMAIL_DOMAINS", "").split(",") if item.strip()]
        write_secret(project, region, secret_name, task, {
            "provider": provider_name, "repository": f"{owner}/{repo}", "web_url": repository["web_url"],
            "clone_url": f"ssh://git@{ssh_host}:{ssh_port}/{owner}/{repo}.git",
            "ssh_host": ssh_host, "ssh_port": ssh_port, "known_hosts": known_hosts, "directory": repo,
            "email_domain": domains[0] if domains else "", "public_key": public_key, "private_key": private_key,
        }, reader)
        print(f"[OK] deploy key {title} added; secret {secret_name} written (reader {reader})", flush=True)
    return {"status": "READY", "provider": provider_name, "repository": f"{owner}/{repo}",
            "web_url": repository["web_url"], "created": repository["created"], "secret": secret_name}


def record(result: dict, request: dict, source: str, env: dict) -> None:
    result = {**result, "task": request["task"]["name"], "request_id": request["request_id"], "updated_at": now_utc()}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
    targets = [f"gs://{env['BUNDLE_BUCKET']}/tasks/{request['task']['name']}/repository.json"]
    if source.startswith("gs://"):
        targets.append(source.rsplit("/", 1)[0] + "/repository.json")
    for target in targets:
        gcloud("storage", "cp", stream.name, target, check=False)
    os.unlink(stream.name)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: repo_provisioner.py APPROVED_REQUEST_(GCS_URI|JSON)", file=sys.stderr)
        return 2
    env, source = dict(os.environ), argv[0]
    if source.startswith("gs://"):
        request = json.loads(gcloud("storage", "cat", source).stdout)
    else:
        request = json.loads(Path(source).read_text(encoding="utf-8"))
    try:
        if env.get("GIT_PROVIDER") not in PROVIDERS:
            raise RuntimeError(f"GIT_PROVIDER must be one of {sorted(PROVIDERS)}")
        result = provision(request, env)
    except Exception as error:  # never fail the deployment
        print(f"[WARN] task repository not ready: {error}", flush=True)
        result = {"status": "ERROR", "provider": env.get("GIT_PROVIDER", ""),
                  "repository": f"{env.get('GIT_OWNER', '')}/{env.get('GIT_REPO_NAME', '')}", "message": str(error)[:1000]}
    record(result, request, source, env)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
