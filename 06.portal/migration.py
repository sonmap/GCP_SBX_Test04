"""Migration of an existing VM task from the portal screen.

The checks (data disk, image digest, what the image runs) are the ones of
03.sandbox_deploy/migrate-task.sh: the portal runs it with --check-only, shows
what it found and the request it wrote, and submits that request when the
operator confirms. One implementation for the screen and the command line."""
import json
import os
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPT = REPO / "03.sandbox_deploy" / "migrate-task.sh"
CHECK_TIMEOUT_SECONDS = 420  # pulling a large image for the check can take minutes

FIELDS = {
    "task": r"[a-z][a-z0-9-]{2,19}",
    "disk": r"[a-z]([-a-z0-9]{0,61}[a-z0-9])?",
    "image": r"[a-z0-9./_-]+(:[A-Za-z0-9_.-]+|@sha256:[0-9a-f]{64})",
    "project": r"[a-z][-a-z0-9]{4,28}[a-z0-9]",
    "gsa": r"[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][-a-z0-9]{4,28}[a-z0-9]\.iam\.gserviceaccount\.com",
    "cpu": r"[1-9][0-9]?",
    "memory": r"[1-9][0-9]{0,2}",
    "mode": r"auto|MANAGED|IMAGE",
    "expires": r"20[0-9]{2}-[01][0-9]-[0-3][0-9]",
}
LABELS = {"task": "과제 ID", "disk": "데이터 디스크", "image": "이미지", "project": "기존 프로젝트 ID",
          "gsa": "기존 노트북 서비스 계정", "cpu": "CPU", "memory": "메모리", "mode": "실행 방식", "expires": "만료일"}


def checked_fields(form, areas: list[str]) -> dict:
    values = {key: (form.get(key) or "").strip() for key in (*FIELDS, "area", "members", "display_name")}
    for key, pattern in FIELDS.items():
        if not re.fullmatch(pattern, values[key]):
            raise ValueError(f"{LABELS[key]} 형식이 맞지 않습니다: {values[key] or '(빈 값)'}")
    if values["area"] not in areas:
        raise ValueError(f"종류는 {areas} 중 하나여야 합니다")
    if not values["gsa"].endswith(f"@{values['project']}.iam.gserviceaccount.com"):
        raise ValueError("노트북 서비스 계정은 기존 프로젝트의 서비스 계정이어야 합니다")
    return values


def request_file(task: str) -> Path:
    return REPO / ".local" / f"migrate-{task}.json"


def default_runner(arguments: list[str], environment: dict) -> tuple[int, str]:
    try:
        done = subprocess.run([str(SCRIPT), *arguments], cwd=REPO, env=environment, capture_output=True,
                              text=True, timeout=CHECK_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        return 124, f"{error.stdout or ''}\n점검 시간이 {CHECK_TIMEOUT_SECONDS}초를 넘었습니다 (이미지 받기가 오래 걸리는 중일 수 있음 · 다시 점검)"
    return done.returncode, (done.stdout or "") + (done.stderr or "")


RUNNER = default_runner  # tests replace this


def run_check(config: dict, values: dict, members: list[str]) -> dict:
    """Runs the read-only checks and returns {ok, log, request, summary}."""
    arguments = ["--task", values["task"], "--disk", values["disk"], "--image", values["image"],
                 "--project", values["project"], "--gsa", values["gsa"], "--area", values["area"],
                 "--cpu", values["cpu"], "--memory", values["memory"], "--mode", values["mode"],
                 "--expires", values["expires"], "--check-only"]
    if members:
        arguments += ["--members", ",".join(members)]
    environment = dict(os.environ)
    if config.get("gcloud_account"):
        environment["ADMIN_ACCOUNT"] = config["gcloud_account"]
    path = request_file(values["task"])
    if path.exists():
        path.unlink()
    code, log = RUNNER(arguments, environment)
    request = json.loads(path.read_text(encoding="utf-8")) if code == 0 and path.exists() else None
    return {"ok": request is not None, "log": log.strip(), "request": request, "summary": summary(log)}


def summary(log: str) -> list[tuple[str, str]]:
    """The few lines an operator decides on, picked out of the check output."""
    rows = []
    patterns = (("데이터 디스크", r"^zone=.*$"), ("이미지 (digest)", r"^\S+@sha256:[0-9a-f]{64}$"),
                ("이미지 안", r"^uid=.*$"), ("실행 방식", r"^실행 방식: .*$"))
    for label, pattern in patterns:
        match = re.search(pattern, log, re.M)
        if match:
            rows.append((label, match.group(0).replace("실행 방식: ", "")))
    return rows


def final_request(values: dict, display_name: str, envelope: dict, source: dict) -> dict:
    """The checked request, with this submission's id, approval and platform release."""
    path = request_file(values["task"])
    if not path.exists():
        raise ValueError("점검 결과가 없습니다. 먼저 점검을 실행하세요")
    request = json.loads(path.read_text(encoding="utf-8"))
    if request["task"]["name"] != values["task"] or \
            request["workload"]["storage"].get("existing_disk") != values["disk"]:
        raise ValueError("점검한 내용과 입력이 다릅니다. 다시 점검하세요")
    request.update(envelope)
    request["source"] = source
    if display_name:
        request["task"]["display_name"] = display_name
    return request


def default_log_reader(namespace: str) -> str:
    done = subprocess.run(["kubectl", "logs", "-n", namespace, "deploy/jupyter", "--tail=400"],
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise ValueError(f"로그를 읽지 못했습니다: {(done.stderr or '').strip()[:200]}")
    return done.stdout


LOG_READER = default_log_reader  # tests replace this


def login_token(namespace: str) -> str:
    """JupyterLab token of a task run with hub_config IMAGE (printed in the Pod log)."""
    if not re.fullmatch(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?", namespace):
        raise ValueError("Namespace 형식이 아닙니다")
    tokens = re.findall(r"token=([0-9a-f]{16,})", LOG_READER(namespace))
    if not tokens:
        raise ValueError("Pod 로그에 토큰이 없습니다. Pod 가 막 시작됐다면 1분 뒤 다시 시도하세요")
    return tokens[-1]
