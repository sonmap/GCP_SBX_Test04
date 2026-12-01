"""Builds the request JSON documents (schema 2.1) the portal submits.

A task has one document. Every change on a task starts from the document the
Provisioner currently holds, edits a few values and submits the whole document
again as UPDATE."""
import copy
import re
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

RUNTIME_ONLY_IGNORED = ("schema_version", "request_id", "approval", "action", "document_version", "requested_by")
DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
TASK_RE = re.compile(r"^[a-z][a-z0-9-]{2,19}$")
TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def new_request_id(label: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    label = re.sub(r"[^A-Z0-9]", "", label.upper())[:20] or "PORTAL"
    return f"REQ-{label}-{stamp}-{secrets.token_hex(2).upper()}"


def envelope(action: str, label: str, requested_by: str) -> dict:
    """Fields every request carries. The portal is the approval system here."""
    request_id = new_request_id(label)
    return {
        "schema_version": "2.1",
        "request_id": request_id,
        "requested_by": requested_by,
        "approval": {
            "status": "APPROVED", "approval_id": request_id,
            "approved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "action": action,
    }


def split_lines(text: str) -> list[str]:
    return [item.strip() for item in re.split(r"[\n,]", text or "") if item.strip()]


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def member_domains(config: dict) -> list[str]:
    """Domains the platform accepts for members (Provisioner MEMBER_EMAIL_DOMAINS).
    Defaults to the domain of the group e-mail template."""
    domains = config.get("member_domains") or [config["names"]["group_email"].rsplit("@", 1)[1]]
    return [domain.lower() for domain in domains]


def checked_members(text: str, domains: list[str] | None) -> list[str]:
    """Members from the form, checked before anything is sent: a typo in a domain
    is shown on the form instead of becoming a rejected request."""
    members = split_lines(text)
    if not members:
        raise ValueError("과제원을 한 명 이상 입력하세요")
    wrong = [item for item in members if not EMAIL_RE.fullmatch(item)]
    if wrong:
        raise ValueError(f"이메일 형식이 아닙니다: {', '.join(wrong)}")
    if domains:
        outside = [item for item in members if item.rsplit("@", 1)[1].lower() not in domains]
        if outside:
            raise ValueError(f"허용되지 않은 도메인입니다 ({', '.join(domains)} 만 가능): {', '.join(outside)}")
    if len(set(item.lower() for item in members)) != len(members):
        raise ValueError("과제원 이메일이 중복되었습니다")
    return members


def planned_names(config: dict, task: str, area: str) -> dict:
    """Names the platform will create for a new task (shown on the form)."""
    return {key: value.format(task=task, area=area) for key, value in config["names"].items()}


def schedule_from_form(form: dict) -> dict:
    schedule = {}
    for field in ("start", "stop"):
        value = (form.get(f"schedule_{field}") or "").strip()
        if value:
            if not TIME_RE.fullmatch(value):
                raise ValueError(f"시각은 HH:MM 형식이어야 합니다: {value}")
            schedule[field] = value
    days = [day for day in DAYS if form.get(f"day_{day}")]
    if days and len(days) < 7:
        schedule["days"] = days
    if (form.get("exempt_until") or "").strip():
        schedule["exempt_until"] = form["exempt_until"].strip()
        if (form.get("exempt_reason") or "").strip():
            schedule["exempt_reason"] = form["exempt_reason"].strip()
    return schedule


def packages_from_form(form: dict) -> dict:
    packages = {}
    pip = split_lines(form.get("pip", ""))
    if pip:
        packages["pip"] = pip
    if form.get("upgrade_pip"):
        packages["upgrade_pip"] = True
    if (form.get("index_url") or "").strip():
        packages["index_url"] = form["index_url"].strip()
    return packages


def new_task_document(config: dict, form: dict, requested_by: str, source: dict) -> dict:
    """CREATE document for a new task, from the short form on the portal."""
    task, area = form["task"].strip(), form["area"]
    if not TASK_RE.fullmatch(task):
        raise ValueError("과제 ID 는 영문 소문자로 시작하는 3~20자(소문자·숫자·-)여야 합니다")
    if area not in config["areas"]:
        raise ValueError(f"과제 종류는 {config['areas']} 중 하나여야 합니다")
    members = checked_members(form.get("members", ""), member_domains(config))
    names = planned_names(config, task, area)
    zone = form["zone"]
    document = envelope("CREATE", task, requested_by)
    document.update({
        "document_version": 1,
        "task": {"name": task, "display_name": form["display_name"].strip(),
                 "expires_on": form["expires_on"], "origin": "NEW"},
        "identity": {
            "group_email": names["group_email"], "manage_group": True, "members": members,
            "jupyter_gsa": {"email": names["jupyter_gsa"], "create": True},
        },
        "project": {
            "manage": True, "project_id": names["project_id"], "create_project": True,
            "project_name": names["project_name"], "billing_account": config["billing_account"],
            "folder_id": config["folder_id"],
        },
        "data": {"manage": True, "bigquery_dataset": names["bigquery_dataset"], "gcs_bucket": names["gcs_bucket"]},
        "gke": {"project_id": config["gke_project"], "cluster_name": config["cluster_name"],
                "location": config["region"]},
        "source": source,
    })
    workload = {"area": area, "namespace": names["namespace"], "running": True,
                "storage": {"size_gb": int(form["disk_gb"]), "zone": zone}}
    schedule = schedule_from_form(form)
    if schedule:
        workload["schedule"] = schedule
    if form.get("compute") == "vm":
        workload.update(
            compute="vm",
            gpu={"type": form["gpu_type"], "count": int(form.get("gpu_count") or 1)},
            vm={"machine_type": form["machine_type"], "boot_image": form["boot_image"].strip()},
        )
    else:
        image = form["image"].strip()
        if "@sha256:" not in image:
            raise ValueError("이미지는 digest(@sha256:…)로 지정해야 합니다")
        workload.update(
            cpu=int(form["cpu"]), memory_gib=int(form["memory_gib"]),
            containers=[{"name": "jupyter", "image": image, "hub_port": int(config["hub_port"]),
                         "host": config["host"], "base_path": names["base_path"]}],
        )
        packages = packages_from_form(form)
        if packages:
            workload["packages"] = packages
    document["workload"] = workload
    return document


def only_runtime_changes(new: dict, old: dict) -> bool:
    """Same rule as the Provisioner: running flags and schedule need no build."""
    def static_part(document: dict) -> dict:
        document = copy.deepcopy(document)
        for key in RUNTIME_ONLY_IGNORED:
            document.pop(key, None)
        workload = document["workload"]
        workload.pop("running", None)
        workload.pop("schedule", None)
        for pod in workload.get("pods", []):
            pod.pop("running", None)
        return document

    return static_part(new) == static_part(old)


def update_document(current: dict, changed: dict, requested_by: str, latest_source: dict) -> dict:
    """UPDATE document: `changed` is the edited copy of the current task document.

    The release is moved to the newest one only when something has to be built;
    a start/stop or schedule change keeps it, so it is applied directly."""
    document = copy.deepcopy(changed)
    document.update(envelope("UPDATE", current["task"]["name"], requested_by))
    document["document_version"] = current.get("document_version", 0) + 1
    document["source"] = current["source"] if only_runtime_changes(document, current) else latest_source
    return document


def apply_task_form(current: dict, form: dict, domains: list[str] | None = None) -> dict:
    """The edit form of a single-Pod task: size, image, packages, schedule, members, running."""
    document = copy.deepcopy(current)
    workload = document["workload"]
    workload["running"] = bool(form.get("running"))
    schedule = schedule_from_form(form)
    workload.pop("schedule", None)
    if schedule:
        workload["schedule"] = schedule
    if form.get("members") is not None and document["identity"].get("manage_group"):
        document["identity"]["members"] = checked_members(form["members"], domains)
    if form.get("disk_gb"):
        workload["storage"]["size_gb"] = int(form["disk_gb"])
    if "containers" in workload and workload.get("compute", "gke") == "gke":
        workload["cpu"], workload["memory_gib"] = int(form["cpu"]), int(form["memory_gib"])
        if (form.get("image") or "").strip():
            workload["containers"][0]["image"] = form["image"].strip()
        for container in workload["containers"]:
            # Per-container sizes were tied to the old total; the split is even again.
            container.pop("cpu", None)
            container.pop("memory_gib", None)
        packages = packages_from_form(form)
        workload.pop("packages", None)
        if packages:
            workload["packages"] = packages
    return document


def changed_fields(new: dict, old: dict, prefix: str = "") -> list[str]:
    """Dotted paths whose value differs, for the confirmation screen and history."""
    if isinstance(new, dict) and isinstance(old, dict):
        paths = []
        for key in sorted(set(new) | set(old)):
            if prefix == "" and key in RUNTIME_ONLY_IGNORED:
                continue
            paths += changed_fields(new.get(key), old.get(key), f"{prefix}{key}.")
        return paths
    return [] if new == old else [prefix.rstrip(".")]


def scale_document(tasks: list[str] | None, selector: dict | None, running: bool, requested_by: str,
                   reason: str) -> dict:
    document = envelope("SCALE", "SCALE", requested_by)
    if tasks:
        document["tasks"] = sorted(set(tasks))
    else:
        document["selector"] = selector
    document["workload"] = {"running": running}
    if reason:
        document["reason"] = reason
    return document


def image_document(form: dict, requested_by: str) -> dict:
    document = envelope("BUILD_IMAGE", "IMG-" + form["name"], requested_by)
    image = {"name": form["name"].strip(), "tag": form["tag"].strip(), "base": form["base"].strip()}
    for field, key in (("pip", "pip"), ("apt", "apt")):
        values = split_lines(form.get(field, ""))
        if values:
            image[key] = values
    for field in ("index_url", "description"):
        if (form.get(field) or "").strip():
            image[field] = form[field].strip()
    if "pip" not in image and "apt" not in image:
        raise ValueError("pip 또는 apt 패키지를 하나 이상 입력하세요")
    document["image"] = image
    return document


# ------------------------------------------------------------------ schedule
def local_day(now: datetime, zone: str) -> str:
    return now.astimezone(ZoneInfo(zone)).strftime("%Y-%m-%d")


def due_actions(summaries: list[dict], now: datetime, default_stop: str, default_timezone: str,
                done) -> dict[str, list[str]]:
    """Tasks to start and to stop now.

    A time fires once per day (`done(task, day, kind)`), at or after the set time.
    So a task a member starts again after the evening stop keeps running that day."""
    due = {"start": [], "stop": []}
    for item in summaries:
        schedule = item.get("schedule") or {}
        local = now.astimezone(ZoneInfo(schedule.get("timezone", default_timezone)))
        day, clock = local.strftime("%Y-%m-%d"), local.strftime("%H:%M")
        if DAYS[local.weekday()] not in schedule.get("days", DAYS):
            continue
        stop, start = schedule.get("stop", default_stop), schedule.get("start")
        exempt = bool(schedule.get("exempt_until")) and schedule["exempt_until"] >= day
        if stop and clock >= stop:
            if item["running"] and not exempt and not done(item["task"], day, "stop"):
                due["stop"].append(item["task"])
        elif start and clock >= start:
            if not item["running"] and not done(item["task"], day, "start"):
                due["start"].append(item["task"])
    return due
