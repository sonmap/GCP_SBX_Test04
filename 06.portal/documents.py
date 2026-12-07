"""Builds the request JSON documents (schema 2.1) the portal submits.

A task has one document. Every change on a task starts from the document the
Provisioner currently holds, edits a few values and submits the whole document
again as UPDATE."""
import copy
import re
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

RUNTIME_ONLY_IGNORED = ("schema_version", "request_id", "approval", "action", "document_version", "requested_by",
                        "lifecycle", "options")
DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
TASK_RE = re.compile(r"^[a-z][a-z0-9-]{2,19}$")
TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
IPV4_RE = re.compile(r"^((25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])\.){3}(25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
HOSTNAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
IMAGE_PRESETS = {
    "gcloud-sdk": "gcloud SDK 업그레이드 · NVIDIA · Google apt 키 교체",
    "gcc11": "gcc · g++ 11 · conda 컴파일러 · libstdc++ 링크",
    "python-build": "pip 소스 빌드용 라이브러리 (sqlite · bz2 · ffi · ssl 등)",
}
SHARED_SITE_PACKAGES = "/opt/conda/dlk/site-packages"   # notebook VM image: shared pip folder (777)
GCS_MOUNT_PATH = "/home/jupyter/gcs"
NOTEBOOK_PIP = {"user": "과제원별 홈 (권장)", "task": "과제 공용 폴더", "image": "이미지 안 (재시작하면 사라짐)"}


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


LAYOUTS = {
    "single": "1 Pod · 1 컨테이너",
    "multi": "1 Pod · 여러 컨테이너",
    "pods": "사용자별 Pod",
}
CONTAINER_NAME_RE = re.compile(r"[a-z]([-a-z0-9]{0,30}[a-z0-9])?")
POD_NAME_RE = re.compile(r"[a-z]([-a-z0-9]{0,18}[a-z0-9])?")
PROJECT_RE = re.compile(r"[a-z][-a-z0-9]{4,28}[a-z0-9]")
DISK_RE = re.compile(r"[a-z]([-a-z0-9]{0,61}[a-z0-9])?")
MAX_HUB_PORT = 8089


def form_list(form, key: str) -> list[str]:
    """All values of a repeated field (rows added on the form)."""
    if hasattr(form, "getlist"):
        values = form.getlist(key)
    else:
        value = form.get(key, [])
        values = value if isinstance(value, list) else [value]
    return [str(item).strip() for item in values]


def form_rows(form, fields: tuple[str, ...]) -> list[dict]:
    """Rows of repeated fields; a row left completely empty is ignored."""
    columns = {field: form_list(form, field) for field in fields}
    count = max((len(values) for values in columns.values()), default=0)
    rows = []
    for index in range(count):
        row = {field: (values[index] if index < len(values) else "") for field, values in columns.items()}
        if any(row.values()):
            rows.append(row)
    return rows


def plain_lines(text: str) -> list[str]:
    """One item per line (commas kept: command arguments can contain them)."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def digest_image(value: str, where: str) -> str:
    image = (value or "").strip()
    if "@sha256:" not in image:
        raise ValueError(f"{where}: 이미지는 digest(@sha256:…)로 지정해야 합니다")
    return image


def positive_int(value: str, where: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: 숫자를 입력하세요") from None
    if number < 1:
        raise ValueError(f"{where}: 1 이상이어야 합니다")
    return number


def container_spec(config: dict, name: str, image: str, base_path: str, port: int,
                   command: list[str], args: list[str]) -> dict:
    """One container behind the shared ALB. {base_path} and {port} in the command or
    arguments become this container's values (an image that runs its own server)."""
    item = {"name": name, "image": image, "hub_port": port, "host": config["host"], "base_path": base_path}

    def fill(values: list[str]) -> list[str]:
        return [value.replace("{base_path}", base_path).replace("{port}", str(port)) for value in values]

    if command:
        item["command"] = fill(command)
    if args:
        item["args"] = fill(args)
    return item


def gke_workload(config: dict, form, names: dict, members: list[str], migrated: bool) -> dict:
    """workload fields of a GKE task for the chosen request format (A · B · C)."""
    layout = form.get("layout", "single") or "single"
    if layout not in LAYOUTS:
        raise ValueError(f"신청 형식은 {', '.join(LAYOUTS.values())} 중 하나여야 합니다")
    base_path, zone, first_port = names["base_path"], form["zone"], int(config["hub_port"])
    command, args = plain_lines(form.get("command", "")), plain_lines(form.get("args", ""))
    packages = packages_from_form(form)
    workload = {}
    if form.get("hub_config") == "IMAGE":
        workload["hub_config"] = "IMAGE"

    def storage(size: str, existing: str, where: str) -> dict:
        item = {"size_gb": positive_int(size, f"{where} 디스크"), "zone": zone}
        existing = (existing or "").strip()
        if existing:
            if not DISK_RE.fullmatch(existing):
                raise ValueError(f"{where}: 기존 디스크 이름 형식이 아닙니다: {existing}")
            item["existing_disk"] = existing
        elif migrated:
            raise ValueError(f"{where}: 이전 과제는 기존 디스크 이름이 필요합니다")
        return item

    if layout == "pods":
        rows = form_rows(form, ("pod_name", "pod_owner", "pod_cpu", "pod_memory_gib", "pod_disk_gb",
                                "pod_existing_disk", "pod_image"))
        if not rows:
            raise ValueError("사용자별 Pod 를 한 개 이상 입력하세요")
        pods, member_set = [], {item.lower() for item in members}
        for row in rows:
            name = row["pod_name"]
            if not POD_NAME_RE.fullmatch(name):
                raise ValueError(f"Pod 이름은 소문자로 시작하는 2~20자(소문자·숫자·-)여야 합니다: {name or '(빈 값)'}")
            where = f"Pod {name}"
            pod = {"name": name, "cpu": positive_int(row["pod_cpu"], f"{where} CPU"),
                   "memory_gib": positive_int(row["pod_memory_gib"], f"{where} 메모리"),
                   "storage": storage(row["pod_disk_gb"], row["pod_existing_disk"], where),
                   "containers": [container_spec(config, "jupyter", digest_image(row["pod_image"], where),
                                                 f"{base_path}{name}/", first_port, command, args)]}
            if row["pod_owner"]:
                if row["pod_owner"].lower() not in member_set:
                    raise ValueError(f"{where}: 사용자 {row['pod_owner']} 는 과제원 목록에 없습니다")
                pod["owner"] = row["pod_owner"]
            if packages:
                pod["packages"] = packages
            pods.append(pod)
        workload["pods"] = pods
        return workload

    cpu, memory = positive_int(form["cpu"], "CPU"), positive_int(form["memory_gib"], "메모리")
    workload.update(cpu=cpu, memory_gib=memory,
                    storage=storage(form["disk_gb"], form.get("existing_disk", ""), "과제"))
    if layout == "single":
        workload["containers"] = [container_spec(config, "jupyter", digest_image(form["image"], "이미지"),
                                                 base_path, first_port, command, args)]
    else:
        rows = form_rows(form, ("container_name", "container_image", "container_cpu", "container_memory_gib"))
        if len(rows) < 2:
            raise ValueError("여러 컨테이너 형식은 컨테이너를 2개 이상 입력하세요")
        if first_port + len(rows) - 1 > MAX_HUB_PORT:
            raise ValueError(f"컨테이너는 최대 {MAX_HUB_PORT - first_port + 1}개까지입니다 (포트 {first_port}~{MAX_HUB_PORT})")
        containers = []
        for index, row in enumerate(rows):
            name = row["container_name"]
            if not CONTAINER_NAME_RE.fullmatch(name):
                raise ValueError(f"컨테이너 이름은 소문자로 시작하는 2~32자(소문자·숫자·-)여야 합니다: {name or '(빈 값)'}")
            containers.append(container_spec(config, name, digest_image(row["container_image"], f"컨테이너 {name}"),
                                             f"{base_path}{name}/", first_port + index, command, args))
        for field, label, total in (("container_cpu", "CPU", cpu), ("container_memory_gib", "메모리", memory)):
            given = [row[field] for row in rows if row[field]]
            if given:
                if len(given) != len(rows):
                    raise ValueError(f"컨테이너별 {label} 는 모두 입력하거나 모두 비워 두세요 (비우면 균등 분할)")
                values = [positive_int(value, f"컨테이너 {label}") for value in given]
                if sum(values) != total:
                    raise ValueError(f"컨테이너별 {label} 합계({sum(values)})가 Pod {label}({total})와 같아야 합니다")
                for item, value in zip(containers, values):
                    item["cpu" if field == "container_cpu" else "memory_gib"] = value
        names_seen = [item["name"] for item in containers]
        if len(names_seen) != len(set(names_seen)):
            raise ValueError("컨테이너 이름이 중복되었습니다")
        workload["containers"] = containers
    if packages:
        workload["packages"] = packages
    return workload


# ------------------------------------------------------------------ 데이터 관리: users · permissions
# Roles the platform grants, as written in the Terraform stages (tests compare
# these with the .tf files, so the page never shows a role that is not given).
GROUP_PROJECT_ROLES = ("roles/bigquery.jobUser", "roles/browser")      # 30-project-iam
DATASET_ROLE = "roles/bigquery.dataEditor"                             # 40-data: group · notebook account
BUCKET_ROLE = "roles/storage.objectUser"                               # 40-data: group · notebook account
JOB_ROLE = "roles/bigquery.jobUser"                                    # 40-data: notebook account
DATALAKE_ROLE = "roles/bigquery.dataViewer"                            # 40-data: data.datalake_datasets
WORKLOAD_IDENTITY_ROLE = "roles/iam.workloadIdentityUser"              # 50-workload: KSA -> notebook account
DATA_MOUNT_PATH = "/home/jupyter"                                      # 50-workload data_mount_path


def notebook_users(document: dict) -> list[dict]:
    """Members and the notebook account each gets: the Hub uses the part of the
    e-mail before @ in lower case, and the home is on the data disk."""
    users = []
    for email in document["identity"].get("members", []):
        username = email.split("@")[0].lower()
        users.append({"email": email, "username": username, "home": f"{DATA_MOUNT_PATH}/{username}"})
    return users


def granted_roles(document: dict, repository: dict | None = None, vm_name: str = "") -> list[dict]:
    """Who gets which role on what, from the task document (stages the task manages)."""
    rows = []
    project = document["project"]["project_id"]
    group = document["identity"]["group_email"]
    notebook = document["identity"]["jupyter_gsa"]["email"]
    data, workload = document["data"], document["workload"]

    def add(who, kind, target, role, stage):
        rows.append({"who": who, "kind": kind, "target": target, "role": role, "stage": stage})

    if document["project"]["manage"]:
        for role in GROUP_PROJECT_ROLES:
            add(group, "그룹", f"프로젝트 {project}", role, "30-project-iam")
    if data["manage"]:
        dataset, bucket = f"BigQuery {project}.{data['bigquery_dataset']}", f"GCS {data['gcs_bucket']}"
        add(group, "그룹", dataset, DATASET_ROLE, "40-data")
        add(group, "그룹", bucket, BUCKET_ROLE, "40-data")
        add(notebook, "노트북 서비스 계정", dataset, DATASET_ROLE, "40-data")
        add(notebook, "노트북 서비스 계정", bucket, BUCKET_ROLE, "40-data")
        add(notebook, "노트북 서비스 계정", f"프로젝트 {project}", JOB_ROLE, "40-data")
        for item in data.get("datalake_datasets", []):
            add(notebook, "노트북 서비스 계정", f"BigQuery {item['project_id']}.{item['dataset_id']}", DATALAKE_ROLE,
                "40-data (datalake)")
    if workload.get("compute", "gke") == "gke":
        add(f"{workload['namespace']}/ksa-jupyter-{document['task']['name']}", "Pod (KSA)", notebook,
            WORKLOAD_IDENTITY_ROLE, "50-workload")
    else:
        add(vm_name or "GPU VM", "GPU VM", notebook, "VM 에 연결된 서비스 계정", "60-gpu-vm")
    if repository and repository.get("status") == "READY" and repository.get("secret"):
        add(notebook, "노트북 서비스 계정", f"Secret {repository['secret']}", "roles/secretmanager.secretAccessor",
            "Git 저장소")
    return rows


# ------------------------------------------------------------------ VM parity (items 10 · 11 · 15)
# What the notebook VM got from `docker run -e / --add-host / --hostname`, where
# `pip install` in a notebook goes, and the task Git repository.
def env_from_text(text: str) -> dict:
    """NAME=value per line ('#' lines and blank lines are skipped)."""
    env = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not ENV_NAME_RE.fullmatch(name):
            raise ValueError(f"환경 변수는 '이름=값' 형식이고 이름은 영문·숫자·_ 여야 합니다: {line}")
        if name in env:
            raise ValueError(f"환경 변수 {name} 가 두 번 들어 있습니다")
        env[name] = value.strip()
    return env


def host_aliases_from_text(text: str) -> list[dict]:
    """'IP host [host ...]' per line, like /etc/hosts. Lines of one IP are joined."""
    aliases: dict[str, list[str]] = {}
    for line in (text or "").splitlines():
        parts = line.split("#", 1)[0].split()
        if not parts:
            continue
        ip, hosts = parts[0], parts[1:]
        if not IPV4_RE.fullmatch(ip) or not hosts:
            raise ValueError(f"호스트 항목은 'IP 호스트이름' 형식입니다 (예: 172.31.94.24 ldap.example.com): {line.strip()}")
        for host in hosts:
            if not HOST_RE.fullmatch(host):
                raise ValueError(f"호스트 이름 형식이 아닙니다: {host}")
            if host not in aliases.setdefault(ip, []):
                aliases[ip].append(host)
    return [{"ip": ip, "hostnames": hosts} for ip, hosts in aliases.items()]


def env_text(workload: dict) -> str:
    containers = [item for pod in workload.get("pods", []) for item in pod["containers"]] + workload.get("containers", [])
    env = containers[0].get("env", {}) if containers else {}
    return "\n".join(f"{name}={value}" for name, value in env.items())


def host_aliases_text(workload: dict) -> str:
    return "\n".join(f"{item['ip']} {' '.join(item['hostnames'])}" for item in workload.get("host_aliases", []))


def apply_vm_parity(document: dict, form) -> None:
    """Fields of the 'VM 이전 호환' box. A field not on the form is left as it is.
    The environment goes to every container of the task."""
    workload = document["workload"]
    if workload.get("compute", "gke") != "gke":
        return
    containers = [item for pod in workload.get("pods", []) for item in pod["containers"]] + workload.get("containers", [])
    # The box shows the first container's values. Unchanged text leaves every
    # container as it is (containers may differ after a JSON edit).
    if "env" in form and env_from_text(form.get("env", "")) != (containers[0].get("env", {}) if containers else {}):
        env = env_from_text(form.get("env", ""))
        for container in containers:
            container.pop("env", None)
            if env:
                container["env"] = dict(env)
    if "host_aliases" in form and host_aliases_from_text(form.get("host_aliases", "")) != workload.get("host_aliases", []):
        workload.pop("host_aliases", None)
        aliases = host_aliases_from_text(form.get("host_aliases", ""))
        if aliases:
            workload["host_aliases"] = aliases
    if "hostname" in form and "pods" not in workload:
        hostname = (form.get("hostname") or "").strip().lower()
        workload.pop("hostname", None)
        if hostname:
            if not HOSTNAME_RE.fullmatch(hostname):
                raise ValueError(f"hostname 은 소문자·숫자·- 로 63자 이내여야 합니다: {hostname}")
            workload["hostname"] = hostname
    if form.get("notebook_pip"):
        choice = form["notebook_pip"]
        if choice not in NOTEBOOK_PIP:
            raise ValueError(f"노트북 pip 위치는 {list(NOTEBOOK_PIP)} 중 하나입니다")
        # Leaving an absent field absent keeps the Hub config (and the Pod) as it is.
        if choice != "image" or "notebook_pip" in workload:
            workload["notebook_pip"] = choice
    if "vm_box" in form:
        if form.get("shared_site_packages"):
            folder = (form.get("shared_site_packages_path") or SHARED_SITE_PACKAGES).strip()
            if not re.fullmatch(r"/[A-Za-z0-9._/-]{1,200}", folder):
                raise ValueError(f"공용 pip 폴더는 절대 경로여야 합니다: {folder}")
            workload["shared_site_packages"] = folder
        else:
            workload.pop("shared_site_packages", None)
        if form.get("gcs_mount"):
            if not document["data"].get("gcs_bucket"):
                raise ValueError("과제 GCS 버킷이 없어 연결할 수 없습니다 (data.gcs_bucket)")
            folder = (form.get("gcs_mount_path") or GCS_MOUNT_PATH).strip()
            if not re.fullmatch(r"/[A-Za-z0-9._/-]{1,200}", folder):
                raise ValueError(f"GCS 연결 폴더는 절대 경로여야 합니다: {folder}")
            mount = {"path": folder}
            if form.get("gcs_mount_read_only"):
                mount["read_only"] = True
            workload["gcs_mount"] = mount
        else:
            workload.pop("gcs_mount", None)
    if "repository_shown" in form:
        repository = document.get("repository", {})
        if form.get("repository"):
            document["repository"] = {**repository, "create": True}
        elif repository:
            document["repository"] = {**repository, "create": False}


def pod_gpu_from_form(form) -> dict | None:
    """GPU of a GKE Pod task from the form: pod_gpu = model ("" = none), pod_gpu_count."""
    model = (form.get("pod_gpu") or "").strip()
    if not model:
        return None
    return {"type": model, "count": positive_int(form.get("pod_gpu_count") or "1", "GPU 개수")}


def check_gpu_choice(workload: dict, catalog: dict) -> None:
    """The portal's own check of workload.gpu against GET /gpus, with a message
    the user can act on. The Provisioner checks the same again."""
    gpu = workload.get("gpu")
    if not gpu or workload.get("compute", "gke") != "gke" or not catalog.get("gpus"):
        return
    item = next((entry for entry in catalog["gpus"] if entry["type"] == gpu["type"] and entry.get("enabled")), None)
    if item is None:
        raise ValueError(f"선택할 수 없는 GPU 입니다: {gpu['type']}")
    if gpu["count"] not in item["counts"]:
        raise ValueError(f"{item['name']} 는 {' · '.join(map(str, item['counts']))} 장만 선택할 수 있습니다")
    pods = workload.get("pods") or [workload]
    for pod in pods:
        zone = pod["storage"]["zone"]
        if zone not in item["zones"]:
            raise ValueError(f"{item['name']} 는 {' · '.join(item['zones'])} 존에서만 제공됩니다. "
                             f"이 과제의 데이터 디스크는 {zone} 에 있습니다 (다른 GPU 를 고르거나 영역을 바꾸세요)")


def new_task_document(config: dict, form: dict, requested_by: str, source: dict) -> dict:
    """CREATE document for a new task, from the portal form.

    origin NEW      : group · project · data · workload are created.
    origin MIGRATED : an existing project and service account are reused and the
                      data disk restored from the old VM is attached as a PV."""
    task, area = form["task"].strip(), form["area"]
    if not TASK_RE.fullmatch(task):
        raise ValueError("과제 ID 는 영문 소문자로 시작하는 3~20자(소문자·숫자·-)여야 합니다")
    if area not in config["areas"]:
        raise ValueError(f"과제 종류는 {config['areas']} 중 하나여야 합니다")
    migrated = form.get("origin") == "MIGRATED"
    members = checked_members(form.get("members", ""), member_domains(config))
    names = planned_names(config, task, area)
    document = envelope("CREATE", task, requested_by)
    document.update({
        "document_version": 1,
        "task": {"name": task, "display_name": form["display_name"].strip(),
                 "expires_on": form["expires_on"], "origin": "MIGRATED" if migrated else "NEW"},
        "gke": {"project_id": config["gke_project"], "cluster_name": config["cluster_name"],
                "location": config["region"]},
        "source": source,
    })
    if migrated:
        project_id = (form.get("existing_project") or "").strip()
        gsa = (form.get("existing_gsa") or "").strip()
        if not PROJECT_RE.fullmatch(project_id):
            raise ValueError("이전 과제: 기존 프로젝트 ID 를 입력하세요")
        if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@" + re.escape(project_id) + r"\.iam\.gserviceaccount\.com", gsa):
            raise ValueError("이전 과제: 노트북 서비스 계정은 기존 프로젝트의 서비스 계정이어야 합니다")
        document.update({
            "identity": {"group_email": names["group_email"], "manage_group": False, "members": members,
                         "jupyter_gsa": {"email": gsa, "create": False}},
            "project": {"manage": False, "project_id": project_id},
            "data": {"manage": False},
        })
    else:
        document.update({
            "identity": {
                "group_email": names["group_email"], "manage_group": True, "members": members,
                "jupyter_gsa": {"email": names["jupyter_gsa"], "create": True},
            },
            "project": {
                "manage": True, "project_id": names["project_id"], "create_project": True,
                "project_name": names["project_name"], "billing_account": config["billing_account"],
                "folder_id": config["folder_id"],
            },
            "data": {"manage": True, "bigquery_dataset": names["bigquery_dataset"],
                     "gcs_bucket": names["gcs_bucket"]},
        })
    workload = {"area": area, "namespace": names["namespace"], "running": True}
    schedule = schedule_from_form(form)
    if schedule:
        workload["schedule"] = schedule
    if form.get("compute") == "vm":
        storage = {"size_gb": positive_int(form["disk_gb"], "디스크"), "zone": form["zone"]}
        if (form.get("existing_disk") or "").strip():
            storage["existing_disk"] = form["existing_disk"].strip()
        workload.update(
            compute="vm", storage=storage,
            gpu={"type": form["gpu_type"], "count": int(form.get("gpu_count") or 1)},
            vm={"machine_type": form["machine_type"], "boot_image": form["boot_image"].strip()},
        )
    else:
        workload.update(gke_workload(config, form, names, members, migrated))
        gpu = pod_gpu_from_form(form)
        if gpu:
            workload["gpu"] = gpu
    document["workload"] = workload
    apply_vm_parity(document, form)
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
    # lifecycle (ARCHIVED ...) belongs to the platform; an UPDATE makes the task ACTIVE again.
    document.pop("lifecycle", None)
    document.update(envelope("UPDATE", current["task"]["name"], requested_by))
    document["document_version"] = current.get("document_version", 0) + 1
    document["source"] = current["source"] if only_runtime_changes(document, current) else latest_source
    return document


def apply_task_form(current: dict, form: dict, domains: list[str] | None = None) -> dict:
    """The edit form of a single-Pod task: size, image, packages, schedule, members, running."""
    document = copy.deepcopy(current)
    # options are per request: never carried over from the applied document.
    document.pop("options", None)
    if form.get("full_apply"):
        document["options"] = {"full_apply": True}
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
    if "pod_gpu" in form and workload.get("compute", "gke") == "gke":
        # "" = remove the GPU (back to the general Balanced group); a model = attach or replace.
        workload.pop("gpu", None)
        gpu = pod_gpu_from_form(form)
        if gpu:
            workload["gpu"] = gpu
    if "containers" in workload and workload.get("compute", "gke") == "gke":
        workload["cpu"], workload["memory_gib"] = int(form["cpu"]), int(form["memory_gib"])
        # image_manual (typed address) wins over the list choice; both empty = keep.
        image = (form.get("image_manual") or "").strip() or (form.get("image") or "").strip()
        if image:
            workload["containers"][0]["image"] = image
        for container in workload["containers"]:
            # Per-container sizes were tied to the old total; the split is even again.
            container.pop("cpu", None)
            container.pop("memory_gib", None)
        packages = packages_from_form(form)
        workload.pop("packages", None)
        if packages:
            workload["packages"] = packages
    apply_vm_parity(document, form)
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
    # sudoers lines keep their commas (user lists, command lists).
    sudoers = [line for line in plain_lines(form.get("sudoers", "")) if not line.startswith("#")]
    if sudoers:
        image["sudoers"] = sudoers
    presets = [name for name in IMAGE_PRESETS if form.get(f"preset_{name}")]
    if presets:
        image["presets"] = presets
    for field in ("index_url", "description"):
        if (form.get(field) or "").strip():
            image[field] = form[field].strip()
    if not any(key in image for key in ("pip", "apt", "sudoers", "presets")):
        raise ValueError("pip · apt 패키지, sudoers 줄 또는 VM 호환 작업을 하나 이상 고르세요")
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


# ------------------------------------------------------------------ task operations (2.1, optional)
OPERATION_LABELS = {"ARCHIVE": "ARC", "DELETE": "DEL", "RETRY": "RETRY", "UPGRADE": "UPGRADE"}


def operation_document(action: str, requested_by: str, *, task: str = "", retry_of: str = "",
                       tasks: list[str] | None = None, selector: dict | None = None, reason: str = "",
                       snapshot: bool = True, force: bool = False) -> dict:
    """ARCHIVE / DELETE (task), RETRY (retry_of), UPGRADE (tasks or selector)."""
    document = envelope(action, OPERATION_LABELS[action] + task.upper(), requested_by)
    if action in ("ARCHIVE", "DELETE"):
        if not TASK_RE.fullmatch(task):
            raise ValueError("과제 ID 가 올바르지 않습니다")
        document.update(task=task, options={"snapshot": snapshot})
    elif action == "RETRY":
        document["retry_of"] = retry_of
    else:
        if tasks:
            document["tasks"] = sorted(set(tasks))
        else:
            document["selector"] = selector or {"all": True}
        if force:
            document["force"] = True
    if reason:
        document["reason"] = reason[:200]
    return document


def expiring(summaries: list[dict], today, days: int = 7) -> list[dict]:
    """Active tasks whose expires_on is within `days` (or past): the D-7 notice."""
    found = []
    for item in summaries:
        expires = item.get("expires_on", "")
        if not expires or item.get("lifecycle", "ACTIVE") != "ACTIVE":
            continue
        left = (datetime.strptime(expires, "%Y-%m-%d").date() - today).days
        if left <= days:
            found.append({"task": item["task"], "expires_on": expires, "days_left": left})
    return sorted(found, key=lambda item: item["days_left"])



# ------------------------------------------------------------------ Sandbox 신청 화면
# Business information of an application (purpose, period, department, people) is
# kept by the portal (table applications). The request JSON gets only what the
# platform needs: task code, name, expiry (= end of the analysis period), members.
DATA_TYPES = ("MNO", "MVNO", "타사")
HUB_OPTIONS = {"cpu": [2, 4, 8, 16], "memory_gib": [8, 16, 32, 64, 128], "disk_gb": [50, 100, 200, 500]}
STAGE_LABELS = ("임시저장", "승인대기", "반려", "발의", "실패", "분석", "보관", "삭제")


def hub_options(config: dict) -> dict:
    return {**HUB_OPTIONS, **config.get("hub_options", {})}


def form_lists(form) -> dict:
    """Form values as {name: [values]} (saved with an application, reloaded as a MultiDict)."""
    if hasattr(form, "getlist"):
        return {key: form.getlist(key) for key in form.keys() if key != "csrf"}
    return {key: (value if isinstance(value, list) else [value]) for key, value in form.items() if key != "csrf"}


def people_from_form(form) -> list[dict]:
    """과제 인원 rows: e-mail, department, 대행 여부 (Y/N)."""
    if not hasattr(form, "getlist"):
        return []
    emails, departments, delegates = (form.getlist(name) for name in ("member_email", "member_dept", "member_delegate"))
    people = []
    for index, email in enumerate(emails):
        email = email.strip()
        if email:
            people.append({"email": email, "department": (departments[index] if index < len(departments) else "").strip(),
                           "delegate": "Y" if index < len(delegates) and delegates[index] == "Y" else "N"})
    return people


def application_info(form, requested_by: str) -> dict:
    get = form.get
    return {
        "display_name": (get("display_name") or "").strip(), "data_type": get("data_type") or "",
        "purpose": (get("purpose") or "").strip(), "plan": (get("plan") or "").strip(),
        "period_start": get("period_start") or "", "period_end": get("period_end") or get("expires_on") or "",
        "department": (get("department") or "").strip(), "area": get("area") or "",
        "hub_use": get("hub_use") or "jupyter", "representative": requested_by, "people": people_from_form(form),
        "cpu": get("cpu") or "", "memory_gib": get("memory_gib") or "", "disk_gb": get("disk_gb") or "",
    }


def check_application(form, domains: list[str] | None) -> None:
    """Required fields of the Sandbox form (the screen of the existing portal)."""
    task = (form.get("task") or "").strip()
    if not TASK_RE.fullmatch(task):
        raise ValueError("과제 코드는 영문 소문자로 시작하는 3~20자(소문자·숫자·-)여야 합니다")
    if len((form.get("display_name") or "").strip()) < 3:
        raise ValueError("Sandbox명을 3자 이상 입력하세요")
    if form.get("data_type") not in DATA_TYPES:
        raise ValueError("분석 데이터 유형을 선택하세요")
    for field, label in (("purpose", "분석목적"), ("plan", "활용계획")):
        if not (form.get(field) or "").strip():
            raise ValueError(f"{label}을 입력하세요")
    start, end = form.get("period_start") or "", form.get("period_end") or ""
    if not start or not end:
        raise ValueError("분석 기간을 입력하세요")
    if start > end:
        raise ValueError("분석 기간의 시작일이 종료일보다 늦습니다")
    people = people_from_form(form)
    if not people:
        raise ValueError("과제 인원을 한 명 이상 입력하세요")
    checked_members(",".join(item["email"] for item in people), domains)
    if form.get("hub_use", "jupyter") == "jupyter":
        cpu, memory = positive_int(form.get("cpu"), "vCPU"), positive_int(form.get("memory_gib"), "MEM")
        if memory < cpu or memory > 8 * cpu:
            raise ValueError(f"MEM 은 vCPU 의 1~8배여야 합니다 (vCPU {cpu} → {cpu}~{8 * cpu} GB)")


def request_form(form, defaults: dict):
    """The form new_task_document reads: members from the 과제 인원 rows, expiry from
    the end of the analysis period, image from the default when none was picked."""
    from werkzeug.datastructures import MultiDict

    merged = MultiDict(form_lists(form))
    people = people_from_form(form)
    if people:
        merged.setlist("members", ["\n".join(item["email"] for item in people)])
    if form.get("period_end"):
        merged.setlist("expires_on", [form["period_end"]])
    for name, value in defaults.items():
        if value and not (merged.get(name) or "").strip():
            merged.setlist(name, [value])
    return merged


def stage_of(application: dict | None, task_row: dict | None, request_row: dict | None) -> str:
    """과제진행단계 shown in the list (same words as the existing portal where they exist)."""
    if task_row is not None:
        lifecycle = task_row["summary"].get("lifecycle", "ACTIVE")
        return {"ARCHIVED": "보관", "DELETED": "삭제"}.get(lifecycle, "분석")
    if application is None:
        return "분석"
    status = application["status"]
    if status in ("DRAFT", "PENDING", "REJECTED"):
        return {"DRAFT": "임시저장", "PENDING": "승인대기", "REJECTED": "반려"}[status]
    if request_row is not None and request_row["status"] in ("FAILED", "REJECTED", "PARTIAL"):
        return "실패"
    return "발의"
