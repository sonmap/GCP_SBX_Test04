import base64
import copy
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, jsonify, request
from google.api_core.client_options import ClientOptions
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.cloud import storage
from google.cloud.devtools import cloudbuild_v1
from jsonschema import Draft202012Validator, FormatChecker

app = Flask(__name__)
REQUEST_RE = re.compile(r"^REQ-[A-Z0-9-]{6,64}$")
TASK_RE = re.compile(r"^[a-z][a-z0-9-]{2,19}$")


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads(Path(__file__).with_name(name).read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


# One document format per kind of request. The task document (CREATE / UPDATE)
# is the whole desired state of one task.
SCHEMA = json.loads(Path(__file__).with_name("sandbox-request.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
VALIDATORS = {
    "CREATE": VALIDATOR, "UPDATE": VALIDATOR,
    "SCALE": _validator("bulk-scale.schema.json"),
    "BUILD_IMAGE": _validator("image-build.schema.json"),
}
# Operations on existing tasks (optional, 2.1-compatible): a separate document.
TASK_OPERATION_VALIDATOR = _validator("task-operation.schema.json")
VALIDATORS.update({action: TASK_OPERATION_VALIDATOR for action in ("ARCHIVE", "DELETE", "RETRY", "UPGRADE")})
# Operations that run as a Cloud Build in the runner image (task_lifecycle.py).
LIFECYCLE_ACTIONS = ("ARCHIVE", "DELETE")

# stage -> (archive name, Infrastructure Manager deployment suffix).
# Every stage is one Infrastructure Manager deployment per task, and
# Infrastructure Manager keeps its state:
#   projects/<gke project>/locations/<region>/deployments/<prefix>-<task>-<hash>-<suffix>
STAGES = {
    "05-group": ("group.zip", "group"),
    "10-project": ("project.zip", "project"),
    "30-project-iam": ("project-iam.zip", "project-iam"),
    "40-data": ("data.zip", "data"),
    "50-workload": ("workload.zip", "workload"),
    # workload.compute = "vm": a Compute Engine GPU VM instead of the GKE workload.
    "60-gpu-vm": ("gpu-vm.zip", "gpu-vm"),
}
# Terraform source layout inside the released sandbox-source.zip.
SOURCE_DEPLOYMENTS_DIR = "deployments"
# Fields that can never change after the first apply. A change means a new task.
IMMUTABLE_FIELDS = (
    ("task", "origin"),
    ("project", "project_id"),
    ("identity", "group_email"),
    ("identity", "jupyter_gsa", "email"),
    ("gke", "project_id"),
    ("gke", "cluster_name"),
    ("workload", "area"),
    ("workload", "namespace"),
    ("workload", "storage", "zone"),
    ("workload", "storage", "existing_disk"),
    ("workload", "storage", "storage_class"),
)


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


GPU_CATALOG = json.loads(Path(__file__).with_name("gpu-catalog.json").read_text(encoding="utf-8"))


def gke_gpu_types() -> dict[str, dict]:
    """GPU models a GKE Pod may request: the catalog entries (models the region
    offers, their zones, allowed counts, reference price) that GKE_GPU_TYPES
    enables. Empty GKE_GPU_TYPES = no GPU Pods on this platform."""
    enabled = env_list("GKE_GPU_TYPES")
    return {item["type"]: item for item in GPU_CATALOG["types"] if item["type"] in enabled}


def check_pod_gpu(workload: dict) -> None:
    """workload.gpu of a GKE task: an enabled model, a count the model supports,
    and every data disk in a zone that offers the model (a disk is zonal, so the
    Pod can only run where its disk is)."""
    gpu = workload.get("gpu")
    if not gpu:
        return
    types = gke_gpu_types()
    if gpu["type"] not in types:
        raise ValueError(f"workload.gpu.type must be one of {sorted(types)} (GKE_GPU_TYPES)")
    item = types[gpu["type"]]
    if gpu["count"] not in item["counts"]:
        raise ValueError(f"workload.gpu.count for {gpu['type']} must be one of {item['counts']}")
    for pod in pods_of(workload):
        zone = pod["storage"]["zone"]
        if zone not in item["zones"]:
            where = f"pods[{pod['name']}].storage" if pod["name"] else "workload.storage"
            raise ValueError(f"{gpu['type']} is offered in {item['zones']} only, but {where}.zone is {zone} "
                             "(the data disk is zonal; choose another GPU or move the disk)")


# Environment variables the platform sets itself (Hub config, pip, Git, GKE).
# A request may not override them: the notebook would lose its project, its
# packages or its home.
RESERVED_ENV = {"PATH", "HOME", "USER", "SHELL", "PYTHONPATH", "PYTHONUSERBASE", "PIP_USER", "PIP_TARGET",
                "PIP_INDEX_URL", "CLOUDSDK_CORE_PROJECT", "GOOGLE_CLOUD_PROJECT"}
RESERVED_ENV_PREFIXES = ("JUPYTERHUB_", "KUBERNETES_", "SANDBOX_")


def check_container_env(container: dict, where: str) -> None:
    for name in container.get("env", {}):
        if name in RESERVED_ENV or name.startswith(RESERVED_ENV_PREFIXES):
            raise ValueError(f"{where}.env.{name}: this name is set by the platform "
                             f"(reserved: {sorted(RESERVED_ENV)} and {list(RESERVED_ENV_PREFIXES)}*)")


# ------------------------------------------------------------------ Git repository (item 15)
# The repository itself is made after the deploy, by the runner
# (03.3.gke/repo_provisioner.py). The Provisioner only decides whether the task
# has one and where its settings live; the Hub config reads them on login.
def git_provider() -> str:
    provider = os.environ.get("GIT_PROVIDER", "")
    if provider not in ("", "github", "ssm"):
        raise ValueError("GIT_PROVIDER must be empty, github or ssm")
    return provider


def git_wanted(payload: dict) -> bool:
    return (bool(git_provider()) and compute_of(payload["workload"]) == "gke"
            and payload.get("repository", {}).get("create", False))


def git_repo_name(payload: dict) -> str:
    name = payload.get("repository", {}).get("name")
    if name:
        return name
    template = os.environ.get("GIT_REPO_TEMPLATE", "sbx-{area}-{task}")
    return template.format(area=payload["workload"]["area"], task=payload["task"]["name"]).lower()


def git_secret_name(task: str) -> str:
    return os.environ.get("GIT_SECRET_TEMPLATE", "sbx-git-{task}").format(task=task)


def git_secret_path(payload: dict) -> str:
    """Secret Manager secret (GKE project) with the clone settings and the
    deploy key of the task repository. "" = the task has no repository."""
    if not git_wanted(payload):
        return ""
    return f"projects/{payload['gke']['project_id']}/secrets/{git_secret_name(payload['task']['name'])}"


def git_build_env(payload: dict) -> list[str]:
    """Settings of repo_provisioner.py in the deploy build. No token here: the
    script reads it from Secret Manager (GIT_TOKEN_SECRET)."""
    task = payload["task"]["name"]
    values = {
        "GIT_PROVIDER": git_provider(), "GIT_OWNER": os.environ.get("GIT_OWNER", ""),
        "GIT_TEMPLATE_REPO": os.environ.get("GIT_TEMPLATE_REPO", ""),
        "GIT_TOKEN_SECRET": os.environ.get("GIT_TOKEN_SECRET", "sbx-github-token"),
        "GIT_REPO_NAME": git_repo_name(payload), "GIT_SECRET_NAME": git_secret_name(task),
        "GIT_SSH_HOST": os.environ.get("GIT_SSH_HOST", "ssh.github.com"),
        "GIT_SSH_PORT": os.environ.get("GIT_SSH_PORT", "443"),
        "GIT_KNOWN_HOSTS": os.environ.get("GIT_KNOWN_HOSTS", ""),
        "MEMBER_EMAIL_DOMAINS": os.environ.get("MEMBER_EMAIL_DOMAINS", ""),
    }
    return [f"{key}={value}" for key, value in values.items()]


DATA_MOUNT_PATH = "/home/jupyter"  # 50-workload data_mount_path


def gcs_mount_variables(payload: dict) -> dict | None:
    """Task bucket as a folder in the Pod (Cloud Storage FUSE CSI). None = off."""
    mount = payload["workload"].get("gcs_mount")
    if mount is None:
        return None
    return {"bucket": payload["data"]["gcs_bucket"], "path": mount.get("path", f"{DATA_MOUNT_PATH}/gcs"),
            "read_only": mount.get("read_only", False)}


def hub_auth_mode() -> str:
    """oauth = real login server. dummy = no login check, for tests only."""
    mode = os.environ.get("HUB_AUTH_MODE", "oauth")
    if mode not in ("oauth", "dummy"):
        raise ValueError("HUB_AUTH_MODE must be oauth or dummy")
    return mode


def compute_of(workload: dict) -> str:
    return workload.get("compute", "gke")


def pods_of(workload: dict) -> list[dict]:
    """The Pods of a GKE task in one shape.

    containers mode -> one Pod named "" (Kubernetes objects keep their 2.0 names:
    Deployment/Service "jupyter", PVC "data"). pods mode -> one entry per Pod
    (objects are named "jupyter-<pod>", "data-<pod>")."""
    if compute_of(workload) == "vm":
        return []
    if "pods" in workload:
        return [
            {**pod, "running": workload["running"] and pod.get("running", True),
             "packages": pod.get("packages", workload.get("packages", {}))}
            for pod in workload["pods"]
        ]
    return [{
        "name": "", "running": workload["running"], "cpu": workload["cpu"],
        "memory_gib": workload["memory_gib"], "storage": workload["storage"],
        "containers": workload["containers"], "packages": workload.get("packages", {}),
        "hostname": workload.get("hostname", ""),
    }]


def workload_object_name(base: str, pod_name: str) -> str:
    return f"{base}-{pod_name}" if pod_name else base


def all_containers(workload: dict) -> list[dict]:
    return [item for pod in pods_of(workload) for item in pod["containers"]]


def pip_repository_index_url() -> str:
    """Simple index of the platform's Artifact Registry PyPI repository, if any.
    PIP_REPOSITORY = projects/<project>/locations/<location>/repositories/<repository>."""
    repository = os.environ.get("PIP_REPOSITORY", "")
    if not repository:
        return ""
    match = re.fullmatch(r"projects/([a-z0-9-]+)/locations/([a-z0-9-]+)/repositories/([a-z0-9-]+)", repository)
    if not match:
        raise ValueError("PIP_REPOSITORY must be projects/<project>/locations/<location>/repositories/<repository>")
    project, location, name = match.groups()
    return f"https://{location}-python.pkg.dev/{project}/{name}/simple/"


def pip_index_url(packages: dict) -> str:
    """The request's index_url, else the platform repository (only when there is something to install)."""
    if packages.get("index_url"):
        return packages["index_url"]
    return pip_repository_index_url() if pip_requirements(packages) else ""


def pip_requirements(packages: dict) -> list[str]:
    """Lines of the requirements file installed when the Pod starts."""
    lines = list(packages.get("pip", []))
    if packages.get("upgrade_pip") and "pip" not in lines:
        lines.insert(0, "pip")
    return lines


def enabled_stages(payload: dict) -> list[str]:
    """Stages this request applies, in order. The last stage always runs
    (50-workload, or 60-gpu-vm for a VM task); the others only when the request
    manages them (migrated tasks manage none)."""
    stages = []
    if payload["identity"]["manage_group"]:
        stages.append("05-group")
    if payload["project"]["manage"]:
        stages.extend(["10-project", "30-project-iam"])
    if payload["data"]["manage"]:
        stages.append("40-data")
    stages.append("60-gpu-vm" if compute_of(payload["workload"]) == "vm" else "50-workload")
    return stages


def deployment_name(payload: dict, stage: str) -> str:
    prefix = os.environ.get("DEPLOYMENT_PREFIX", "sbx")
    key = hashlib.sha256(payload["project"]["project_id"].encode()).hexdigest()[:8]
    return f"{prefix}-{payload['task']['name']}-{key}-{STAGES[stage][1]}"


def _storage_variables(storage: dict) -> dict:
    existing_disk = storage.get("existing_disk", "")
    default_class = os.environ.get("STATIC_STORAGE_CLASS", "sbx-static-pd") if existing_disk else os.environ.get(
        "DYNAMIC_STORAGE_CLASS", "standard-rwo")
    return {
        "disk_size_gb": storage["size_gb"], "zone": storage["zone"], "existing_disk": existing_disk,
        "storage_class": storage.get("storage_class", default_class),
    }


def _container_variables(containers: list[dict]) -> list[dict]:
    keys = ("name", "image", "hub_port", "host", "base_path", "command", "args", "cpu", "memory_gib", "env")
    return [{key: item[key] for key in keys if key in item} for item in containers]


def workload_variables(payload: dict) -> dict:
    """Inputs of 50-workload. Environment values come from provisioner-env."""
    task = payload["task"]
    workload = payload["workload"]
    pods = pods_of(workload)
    multi = "pods" in workload
    # In pods mode the single-Pod inputs are placeholders; the module ignores them.
    single = pods[0] if not multi else {
        "running": workload["running"], "cpu": 1, "memory_gib": 1, "containers": [],
        "storage": {"size_gb": 10, "zone": pods[0]["storage"]["zone"]}, "packages": {}, "hostname": "",
    }
    return {
        "gke_project_id": payload["gke"]["project_id"],
        "cluster_name": payload["gke"]["cluster_name"],
        "cluster_location": payload["gke"]["location"],
        "gke_endpoint_mode": os.environ.get("GKE_ENDPOINT_MODE", "dns"),
        "wi_impersonate_service_account": os.environ.get("WI_IMPERSONATE_SA", ""),
        "task_name": task["name"],
        "task_project_id": payload["project"]["project_id"],
        "area": workload["area"],
        "namespace": workload["namespace"],
        "origin": task["origin"],
        "request_id": payload["request_id"],
        "jupyter_gsa_email": payload["identity"]["jupyter_gsa"]["email"],
        "ksa_name": f"ksa-jupyter-{task['name']}",
        "running": single["running"],
        "cpu": single["cpu"],
        "memory_gib": single["memory_gib"],
        "ephemeral_storage_gib": workload.get("ephemeral_storage_gib", 10),
        "compute_class": workload.get("compute_class", "Balanced"),
        "gpu": workload.get("gpu"),
        **_storage_variables(single["storage"]),
        "containers": _container_variables(single["containers"]),
        "pip_packages": pip_requirements(single["packages"]),
        "pip_index_url": pip_index_url(single["packages"]),
        "pip_repository": os.environ.get("PIP_REPOSITORY", ""),
        "pods": [
            {
                "name": pod["name"], "running": pod["running"], "cpu": pod["cpu"],
                "memory_gib": pod["memory_gib"], **_storage_variables(pod["storage"]),
                "containers": _container_variables(pod["containers"]),
                "pip_packages": pip_requirements(pod["packages"]),
                "pip_index_url": pip_index_url(pod["packages"]),
                "hostname": pod.get("hostname", ""),
            }
            for pod in (pods if multi else [])
        ],
        "hostname": single["hostname"],
        "host_aliases": workload.get("host_aliases", []),
        "notebook_pip": workload.get("notebook_pip", "image"),
        "git_secret": git_secret_path(payload),
        "shared_site_packages": workload.get("shared_site_packages", ""),
        "gcs_mount": gcs_mount_variables(payload),
        "hub_config_managed": workload.get("hub_config", "MANAGED") == "MANAGED",
        "hub_auth_mode": hub_auth_mode(),
        "hub_oauth_base_url": os.environ.get("HUB_OAUTH_BASE_URL", ""),
        "portal_members_api": os.environ.get("PORTAL_MEMBERS_API", ""),
        "hub_admin_users": env_list("HUB_ADMIN_USERS"),
    }


def gpu_vm_name(task: str) -> str:
    return f"vm-sbx-{task}-gpu"


def gpu_vm_variables(payload: dict) -> dict:
    """Inputs of 60-gpu-vm."""
    task = payload["task"]
    workload = payload["workload"]
    storage = workload["storage"]
    return {
        "gke_project_id": payload["gke"]["project_id"],
        "task_name": task["name"],
        "area": workload["area"],
        "origin": task["origin"],
        "request_id": payload["request_id"],
        "instance_name": gpu_vm_name(task["name"]),
        "zone": storage["zone"],
        "machine_type": workload["vm"]["machine_type"],
        "boot_image": workload["vm"]["boot_image"],
        "boot_disk_gb": workload["vm"].get("boot_disk_gb", 100),
        "gpu": workload["gpu"],
        "data_disk_gb": storage["size_gb"],
        "existing_disk": storage.get("existing_disk", ""),
        "running": workload["running"],
        "subnetwork": os.environ["GPU_VM_SUBNETWORK"],
        "network_tags": env_list("GPU_VM_NETWORK_TAGS"),
        "service_account_email": payload["identity"]["jupyter_gsa"]["email"],
    }


def parse_gs_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("gs://"):
        raise ValueError("approved_json_uri must use gs://")
    bucket, separator, name = uri[5:].partition("/")
    if not bucket or not separator or not name:
        raise ValueError("approved_json_uri must include bucket and object")
    return bucket, name


def download_approved_request(
    uri: str, generation: int | None = None, expected_sha256: str | None = None
) -> tuple[dict, bytes]:
    """Reads the approved request.

    generation and expected_sha256 are optional: a caller (the portal) that only
    uploads the JSON and calls this service does not have to compute them. The
    object is always read at one pinned generation, so what was validated is
    exactly what gets applied.
    """
    bucket_name, object_name = parse_gs_uri(uri)
    if bucket_name != os.environ["REQUEST_BUCKET"]:
        raise ValueError("request bucket is not allowed")

    bucket = storage.Client().bucket(bucket_name)
    if generation is None:
        current = bucket.get_blob(object_name)
        if current is None:
            raise ValueError("approved request JSON was not found")
        generation = current.generation
    blob = bucket.blob(object_name, generation=generation)
    raw = blob.download_as_bytes()
    if expected_sha256:
        actual_hash = hashlib.sha256(raw).hexdigest()
        if not hmac.compare_digest(actual_hash, expected_sha256.lower()):
            raise ValueError("request sha256 mismatch")

    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("request JSON must be an object")
    validator = VALIDATORS.get(payload.get("action"))
    if validator is None:
        raise ValueError(f"action must be one of {sorted(VALIDATORS)}")
    errors = sorted(validator.iter_errors(payload), key=lambda error: list(error.path))
    if errors:
        location = ".".join(str(value) for value in errors[0].path) or "$"
        raise ValueError(f"request schema validation failed at {location}: {errors[0].message}")
    # lifecycle is written by the platform (ARCHIVE / DELETE). A resubmitted task
    # document may still carry it; what is applied is always an ACTIVE task.
    stripped = payload["action"] in ("CREATE", "UPDATE") and payload.pop("lifecycle", None) is not None
    if payload["action"] in ("CREATE", "UPDATE") and (fill_platform_fields(payload) or stripped):
        # What is stored and applied is the completed document.
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
    if payload["action"] in ("CREATE", "UPDATE"):
        validate_semantics(payload)
    return payload, raw


_release_sources: dict[str, dict] = {}


def platform_release_source() -> dict:
    """source block of the release this Provisioner was deployed with."""
    release_id = os.environ.get("PLATFORM_RELEASE_ID", "")
    if not release_id:
        raise ValueError("source is required: this Provisioner does not know its release (PLATFORM_RELEASE_ID)")
    if release_id not in _release_sources:
        blob = storage.Client().bucket(os.environ["BUNDLE_BUCKET"]).get_blob(
            f"platform-releases/{release_id}/release.json")
        if blob is None:
            raise ValueError(f"release.json of {release_id} was not found")
        release = json.loads(blob.download_as_bytes())
        _release_sources[release_id] = {key: release[key] for key in ("release_id", "archive_uri", "generation", "sha256")}
    return dict(_release_sources[release_id])


def fill_platform_fields(payload: dict) -> bool:
    """Platform values a portal does not need to know: the release (source) and
    the cluster (gke). Filled only when the request leaves them out."""
    filled = False
    if "gke" not in payload:
        payload["gke"] = {
            "project_id": os.environ["SBX_GKE_PROJECT"], "cluster_name": os.environ["GKE_CLUSTER_NAME"],
            "location": os.environ["GCP_REGION"],
        }
        filled = True
    if "source" not in payload:
        payload["source"] = platform_release_source()
        filled = True
    return filled


def validate_semantics(payload: dict) -> None:
    """Environment policy. Naming rules live in env vars, not in the schema."""
    identity, project, data = payload["identity"], payload["project"], payload["data"]
    gke, workload = payload["gke"], payload["workload"]
    task = payload["task"]["name"]
    migrated = payload["task"]["origin"] == "MIGRATED"

    if payload["source"]["sha256"] == "0" * 64:
        raise ValueError("publish a platform release and update request source first")

    # --- identity -----------------------------------------------------------
    expected_group = os.environ["GROUP_EMAIL_TEMPLATE"].format(task=task)
    if identity["group_email"] != expected_group:
        raise ValueError(f"group_email must be {expected_group}")
    members = identity.get("members", [])
    if identity["manage_group"]:
        customer_id = os.environ.get("CLOUD_IDENTITY_CUSTOMER_ID", "")
        if not re.fullmatch(r"C[A-Za-z0-9]+", customer_id):
            raise ValueError("configure CLOUD_IDENTITY_CUSTOMER_ID before deployment")
        if not members:
            raise ValueError("identity.members is required when manage_group=true")
        domains = env_list("MEMBER_EMAIL_DOMAINS")
        for member in members:
            if member.rsplit("@", 1)[1].lower() not in domains:
                raise ValueError(f"member domain is not allowed: {member}")
    group_name = identity.get("group_resource_name")
    membership_names = identity.get("membership_resource_names", {})
    if membership_names and not group_name:
        raise ValueError("group_resource_name is required when importing memberships")
    if not set(membership_names).issubset(members):
        raise ValueError("imported membership keys must be approved identity.members")
    for name in membership_names.values():
        if not name.startswith(f"{group_name}/memberships/"):
            raise ValueError("membership resource must belong to group_resource_name")

    gsa = identity["jupyter_gsa"]
    if not gsa["email"].endswith(f"@{project['project_id']}.iam.gserviceaccount.com"):
        raise ValueError("jupyter_gsa.email must be a service account of the task project")
    if gsa["create"] and not data["manage"]:
        raise ValueError("jupyter_gsa.create=true requires data.manage=true (40-data creates it)")
    if project.get("create_project", False) and not gsa["create"]:
        raise ValueError("new projects require identity.jupyter_gsa.create=true")
    if data.get("datalake_datasets"):
        if not data["manage"]:
            raise ValueError("datalake access requires data.manage=true")
        allowed = env_list("DATALAKE_PROJECTS")
        for item in data["datalake_datasets"]:
            if item["project_id"] not in allowed:
                raise ValueError(f"datalake project is not allowed: {item['project_id']}")

    # --- migrated tasks: never touch what already exists ------------------------
    if migrated:
        if project.get("create_project", False) or gsa["create"]:
            raise ValueError("MIGRATED tasks reuse the existing project and service account")

    # --- GKE / workload -------------------------------------------------------
    if gke["project_id"] != os.environ["SBX_GKE_PROJECT"]:
        raise ValueError("gke.project_id must be the platform GKE project")
    if gke["cluster_name"] != os.environ["GKE_CLUSTER_NAME"]:
        raise ValueError("gke.cluster_name must be the platform cluster")
    if gke["location"] != os.environ["GCP_REGION"]:
        raise ValueError("gke.location must be the platform region")
    if workload["area"] not in env_list("ALLOWED_AREAS"):
        raise ValueError(f"workload.area must be one of {env_list('ALLOWED_AREAS')}")
    expected_namespace = os.environ["NAMESPACE_TEMPLATE"].format(task=task, area=workload["area"])
    if workload["namespace"] != expected_namespace:
        raise ValueError(f"workload.namespace must be {expected_namespace}")
    validate_workload_shape(payload)


def validate_workload_shape(payload: dict) -> None:
    """Exactly one of: containers (one Pod), pods (several Pods), vm (GPU VM)."""
    workload, location = payload["workload"], payload["gke"]["location"]
    migrated = payload["task"]["origin"] == "MIGRATED"
    schedule = workload.get("schedule", {})
    if schedule.get("exempt_reason") and not schedule.get("exempt_until"):
        raise ValueError("workload.schedule.exempt_reason requires exempt_until")

    def check_storage(storage: dict, where: str) -> None:
        if not storage["zone"].startswith(location + "-"):
            raise ValueError(f"{where}.zone must be a zone of gke.location")

    if compute_of(workload) == "vm":
        for field in ("vm", "gpu", "storage"):
            if field not in workload:
                raise ValueError(f"workload.{field} is required when compute=vm")
        for field in ("pods", "containers", "packages", "cpu", "memory_gib", "hostname", "host_aliases",
                      "notebook_pip", "shared_site_packages", "gcs_mount"):
            if field in workload:
                raise ValueError(f"workload.{field} is not used when compute=vm")
        check_storage(workload["storage"], "workload.storage")
        if not os.environ.get("GPU_VM_SUBNETWORK"):
            raise ValueError("GPU VM is not configured on this platform (GPU_VM_SUBNETWORK)")
        allowed = env_list("GPU_VM_GPU_TYPES")
        if allowed and workload["gpu"]["type"] not in allowed:
            raise ValueError(f"workload.gpu.type must be one of {allowed}")
        return
    if "vm" in workload:
        raise ValueError("workload.vm requires compute=vm")
    if "pods" in workload and "hostname" in workload:
        raise ValueError("workload.hostname is for the single Pod; use pods[].hostname")
    if "gcs_mount" in workload and not payload["data"].get("gcs_bucket"):
        raise ValueError("workload.gcs_mount needs data.gcs_bucket (the task bucket to mount)")
    for field in ("shared_site_packages", "gcs_mount"):
        value = workload.get(field)
        target = value if isinstance(value, str) else (value or {}).get("path", f"{DATA_MOUNT_PATH}/gcs")
        if value is not None and target.rstrip("/") in ("", DATA_MOUNT_PATH, "/etc/jupyterhub"):
            raise ValueError(f"workload.{field}: {target} would hide the data disk or the Hub config")
    git_provider()

    if "pods" in workload:
        for field in ("containers", "cpu", "memory_gib", "storage"):
            if field in workload:
                raise ValueError(f"workload.{field} cannot be combined with workload.pods")
        if migrated and any(not pod["storage"].get("existing_disk") for pod in workload["pods"]):
            raise ValueError("MIGRATED tasks require storage.existing_disk on every Pod")
        names = [pod["name"] for pod in workload["pods"]]
        if len(names) != len(set(names)):
            raise ValueError("pods[].name must be unique within the task")
    else:
        for field in ("containers", "cpu", "memory_gib", "storage"):
            if field not in workload:
                raise ValueError(f"workload.{field} is required (or use workload.pods)")
        if migrated and not workload["storage"].get("existing_disk"):
            raise ValueError("MIGRATED tasks require workload.storage.existing_disk")

    # Autopilot bills what it rounds up to; keep requests inside a real ratio.
    max_ratio = float(os.environ.get("MAX_MEMORY_PER_CPU", "8"))
    prefixes = env_list("IMAGE_REGISTRY_PREFIXES")
    host_suffixes = env_list("JUPYTER_HOST_SUFFIXES")
    for pod in pods_of(workload):
        where = f"pods[{pod['name']}]" if pod["name"] else "workload"
        check_storage(pod["storage"], f"{where}.storage")
        ratio = pod["memory_gib"] / pod["cpu"]
        if ratio < 1 or ratio > max_ratio:
            raise ValueError(f"{where}: memory_gib per cpu must be between 1 and {max_ratio:g}")
        containers = pod["containers"]
        for field in ("name", "hub_port"):
            values = [item[field] for item in containers]
            if len(values) != len(set(values)):
                raise ValueError(f"containers[].{field} must be unique within the {'Pod' if pod['name'] else 'task'}")
        for field, total in (("cpu", pod["cpu"]), ("memory_gib", pod["memory_gib"])):
            given = [item[field] for item in containers if field in item]
            if given and (len(given) != len(containers) or sum(given) != total):
                raise ValueError(f"{where}: containers[].{field} must be set on every container and add up to {total}")
        for item in containers:
            check_container_env(item, f"{where}.containers[{item['name']}]")
            if not any(item["image"].startswith(prefix) for prefix in prefixes):
                raise ValueError(f"image registry is not allowed: {item['image'].split('@')[0]}")
            if not any(item["host"].endswith(suffix) for suffix in host_suffixes):
                raise ValueError(f"host is not an approved Jupyter domain: {item['host']}")
    check_pod_gpu(workload)
    routes = [(item["host"], item["base_path"]) for item in all_containers(workload)]
    if len(routes) != len(set(routes)):
        raise ValueError("containers[] host + base_path must be unique within the task")


def _dig(data: dict, path: tuple):
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def validate_against_applied(payload: dict, applied: dict | None) -> None:
    """Compare with the last successfully applied request of the same task."""
    if applied is None:
        if payload["action"] == "UPDATE":
            raise ValueError("no applied state for this task; submit action=CREATE first")
        return
    if payload["action"] == "CREATE":
        # Applied state is written only after a successful apply, so a failed CREATE
        # can still be retried; an existing task is changed with UPDATE.
        raise ValueError(
            f"task {payload['task']['name']} already exists (document_version "
            f"{applied.get('document_version', 0)}); change it with action=UPDATE")
    if "document_version" in payload and payload["document_version"] <= applied.get("document_version", 0):
        raise ValueError(
            f"document_version must be greater than {applied['document_version']}; "
            "reload the task document and apply the change again")
    new, old = payload["workload"], applied["workload"]
    if compute_of(new) != compute_of(old):
        raise ValueError("workload.compute cannot change after the first apply")
    if ("pods" in new) != ("pods" in old):
        raise ValueError("a task cannot switch between workload.containers and workload.pods")
    for path in IMMUTABLE_FIELDS:
        if _dig(payload, path) != _dig(applied, path):
            raise ValueError(f"{'.'.join(path)} cannot change after the first apply")

    def check_storage(new_storage: dict, old_storage: dict, where: str) -> None:
        if new_storage["size_gb"] < old_storage["size_gb"]:
            raise ValueError(f"{where}.size_gb cannot shrink")
        for field in ("zone", "existing_disk", "storage_class"):
            if new_storage.get(field) != old_storage.get(field):
                raise ValueError(f"{where}.{field} cannot change after the first apply")

    if "pods" in new:
        new_pods = {pod["name"]: pod for pod in new["pods"]}
        for pod in old["pods"]:
            if pod["name"] not in new_pods:
                raise ValueError(f"pods[{pod['name']}] cannot be removed; set its running to false")
            check_storage(new_pods[pod["name"]]["storage"], pod["storage"], f"pods[{pod['name']}].storage")
    else:
        check_storage(new["storage"], old["storage"], "workload.storage")
    if compute_of(new) == "vm" and new["gpu"]["type"] != old["gpu"]["type"]:
        raise ValueError("workload.gpu.type cannot change after the first apply")
    if payload["project"].get("create_project", False) != applied["project"].get("create_project", False):
        raise ValueError("project.create_project cannot change after the first apply")


def load_applied_request(task: str) -> dict | None:
    """The runner writes this object after a fully successful apply."""
    blob = storage.Client().bucket(os.environ["BUNDLE_BUCKET"]).blob(f"tasks/{task}/applied-request.json")
    if not blob.exists():
        return None
    return json.loads(blob.download_as_bytes())


def download_source_archive(source: dict, destination: Path) -> Path:
    bucket_name, object_name = parse_gs_uri(source["archive_uri"])
    if bucket_name != os.environ["BUNDLE_BUCKET"]:
        raise ValueError("source archive must use the internal bundle bucket")
    if not object_name.startswith("platform-releases/"):
        raise ValueError("source archive must use platform-releases/")
    blob = storage.Client().bucket(bucket_name).blob(
        object_name, generation=int(source["generation"])
    )
    raw = blob.download_as_bytes()
    actual_hash = hashlib.sha256(raw).hexdigest()
    if not hmac.compare_digest(actual_hash, source["sha256"].lower()):
        raise ValueError("source archive sha256 mismatch")

    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        base = destination.resolve()
        for member in archive.infolist():
            target = (destination / member.filename).resolve()
            if base not in target.parents and target != base:
                raise ValueError("unsafe source archive path")
        archive.extractall(destination)
    return destination


def stage_variables(payload: dict) -> dict[str, dict]:
    task = payload["task"]
    project = payload["project"]
    data = payload["data"]
    identity = payload["identity"]
    region = payload["gke"]["location"]
    tf_manager = f"{os.environ.get('TF_MANAGER_SA', 'tf-manager')}@{os.environ['SBX_GKE_PROJECT']}.iam.gserviceaccount.com"

    return {
        "05-group": {
            "identity_project_id": os.environ["SBX_GKE_PROJECT"],
            "customer_id": os.environ.get("CLOUD_IDENTITY_CUSTOMER_ID", ""),
            "group_email": identity["group_email"],
            "display_name": task["display_name"],
            "members": identity.get("members", []),
        },
        "10-project": {
            "create_project": project.get("create_project", False),
            "project_id": project["project_id"], "project_name": project.get("project_name"),
            "folder_id": project.get("folder_id"), "org_id": project.get("org_id"),
            "billing_account": project.get("billing_account"),
            "task_name": task["name"], "expires_on": task["expires_on"], "region": region,
            "project_iam_service_account": tf_manager,
            "data_admin_service_account": tf_manager,
        },
        "30-project-iam": {
            "project_id": project["project_id"], "group_email": identity["group_email"],
        },
        "40-data": {
            "project_id": project["project_id"], "region": region, "task_name": task["name"],
            "group_email": identity["group_email"],
            "bigquery_dataset": data.get("bigquery_dataset"), "gcs_bucket": data.get("gcs_bucket"),
            "jupyter_gsa_email": identity["jupyter_gsa"]["email"],
            "create_jupyter_gsa": identity["jupyter_gsa"]["create"],
            "datalake_datasets": data.get("datalake_datasets", []),
        },
        **({"60-gpu-vm": gpu_vm_variables(payload)} if compute_of(payload["workload"]) == "vm"
           else {"50-workload": workload_variables(payload)}),
    }


def zip_directory(source: Path) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source))
    return output.getvalue()


def write_static_data_imports(work: Path, payload: dict) -> None:
    """Write literal import IDs for data resources that were approved for adoption.

    Import block IDs are written as literals so the bundle is self-contained and
    reference input variables. This generated file is included only in the
    request-specific bundle, so its values are already approved and immutable.
    """
    if not payload["data"].get("adopt_existing_resources", False):
        return

    project_id = payload["project"]["project_id"]
    dataset_id = payload["data"]["bigquery_dataset"]
    bucket_name = payload["data"]["gcs_bucket"]
    imports = (
        "import {\n"
        "  to = google_bigquery_dataset.sandbox\n"
        f"  id = {json.dumps(f'projects/{project_id}/datasets/{dataset_id}')}\n"
        "}\n\n"
        "import {\n"
        "  to = google_storage_bucket.sandbox\n"
        f"  id = {json.dumps(bucket_name)}\n"
        "}\n"
    )
    (work / "imports.tf").write_text(imports, encoding="utf-8")


def write_static_group_imports(work: Path, payload: dict) -> None:
    """Import approved existing group/memberships with Terraform 1.5 literal IDs."""
    identity = payload["identity"]
    group_name = identity.get("group_resource_name")
    if not group_name:
        return
    blocks = [
        'import {\n  to = google_cloud_identity_group.sandbox\n'
        f'  id = {json.dumps(group_name)}\n}}\n'
    ]
    for email, name in sorted(identity.get("membership_resource_names", {}).items()):
        blocks.append(
            'import {\n'
            f'  to = google_cloud_identity_group_membership.member[{json.dumps(email)}]\n'
            f'  id = {json.dumps(name)}\n}}\n'
        )
    (work / "imports.tf").write_text("\n".join(blocks), encoding="utf-8")


def upload_immutable(blob, content: bytes, content_type: str) -> None:
    try:
        blob.upload_from_string(content, content_type=content_type, if_generation_match=0)
    except PreconditionFailed:
        # A repeated call for the same approved request and immutable release
        # reuses the already-created bundle.
        return


def prepare_stage(source_root: Path, stage: str, payload: dict, variables: dict, work: Path) -> Path:
    """Root module of one stage with the request's generated files and variables."""
    source = source_root / SOURCE_DEPLOYMENTS_DIR / stage
    if not source.is_dir():
        raise ValueError(f"missing Terraform root module: {stage}")
    shutil.copytree(source, work)
    if stage == "05-group":
        write_static_group_imports(work, payload)
    if stage == "40-data":
        write_static_data_imports(work, payload)
    if stage == "50-workload":
        write_workload_moves(work, payload)
    (work / "terraform.auto.tfvars.json").write_text(
        json.dumps(variables[stage], indent=2, sort_keys=True), encoding="utf-8"
    )
    return work


def tree_digest(root: Path) -> str:
    """sha256 over the relative paths and contents (not times) of every file."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def unchanged_stages(payload: dict, applied: dict, source_root: Path, temp: Path) -> list[str]:
    """Stages whose bundle (Terraform code of the stage + generated files +
    variables) is the same for the new document as for the applied one. The
    last stage (50-workload / 60-gpu-vm) is never in the list."""
    same_release = payload["source"]["release_id"] == applied.get("source", {}).get("release_id")
    applied_root = source_root if same_release else download_source_archive(applied["source"], temp / "applied-source")
    new_variables, old_variables = stage_variables(payload), stage_variables(applied)
    old_stages = set(enabled_stages(applied))
    skipped = []
    for stage in enabled_stages(payload)[:-1]:
        if stage not in old_stages:
            continue
        new = tree_digest(prepare_stage(source_root, stage, payload, new_variables, temp / "compare-new" / stage))
        old = tree_digest(prepare_stage(applied_root, stage, applied, old_variables, temp / "compare-old" / stage))
        if new == old:
            skipped.append(stage)
    return skipped


def assemble_bundles(payload: dict, raw_request: bytes, prefix: str = "",
                     stages: list[str] | None = None, applied: dict | None = None) -> tuple[str, dict]:
    """Per-stage Terraform bundles of one task document. prefix / stages are
    given by the drift check (bundles of the applied document, last stage only).
    applied: compare with this document and leave out the stages that would not
    change (UPDATE fast path; see skip_unchanged_allowed). The build applies
    exactly the stages of manifest["bundles"]."""
    request_id = payload["request_id"]
    release_id = payload["source"]["release_id"]
    prefix = prefix or f"requests/{request_id}/{release_id}"
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    variables = stage_variables(payload)
    manifest = {"request_id": request_id, "release_id": release_id, "bundles": {}, "skipped_stages": []}

    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        source_root = download_source_archive(payload["source"], temp / "source")
        selected = list(stages or enabled_stages(payload))
        if applied is not None and stages is None:
            try:
                manifest["skipped_stages"] = unchanged_stages(payload, applied, source_root, temp)
            except Exception:
                # Comparison is an optimisation only: any doubt means a full apply.
                app.logger.warning("stage comparison failed; applying every stage", exc_info=True)
                manifest["skipped_stages"] = []
            selected = [stage for stage in selected if stage not in manifest["skipped_stages"]]
            manifest["routes_unchanged"] = bool(route_keys(payload)) and route_keys(payload) == route_keys(applied)
        for stage in selected:
            archive_name = STAGES[stage][0]
            work = prepare_stage(source_root, stage, payload, variables, temp / "work" / stage)
            archive = zip_directory(work)
            object_name = f"{prefix}/{archive_name}"
            upload_immutable(bucket.blob(object_name), archive, "application/zip")
            manifest["bundles"][stage] = {
                "uri": f"gs://{bucket.name}/{object_name}",
                "sha256": hashlib.sha256(archive).hexdigest(),
            }

        upload_immutable(bucket.blob(f"{prefix}/approved-request.json"), raw_request, "application/json")
        upload_immutable(
            bucket.blob(f"{prefix}/manifest.json"),
            json.dumps(manifest, indent=2, sort_keys=True).encode(),
            "application/json",
        )
    return f"gs://{bucket.name}/{prefix}", manifest


def route_keys(document: dict) -> list:
    """What the ALB attachment of a GKE task depends on: per container the Pod,
    name, port, host and path. Equal lists = same backends, NEGs and URL map routes."""
    workload = document["workload"]
    if compute_of(workload) == "vm":
        return []
    return sorted([pod["name"], item["name"], item["hub_port"], item["host"], item["base_path"]]
                  for pod in pods_of(workload) for item in pod["containers"])


def start_build(payload: dict, request_uri: str, bundle_prefix: str):
    """One Cloud Build on the private pool, one step (DEPLOY_SINGLE_STEP, default):
      step deploy    : runner image; Infrastructure Manager apply for each stage,
                       then the ALB attachment (reconcile_postdeploy.py)
    DEPLOY_SINGLE_STEP=false keeps the earlier two steps (two image pulls):
      step terraform : cloud-sdk image, the applies
      step alb       : runner image, the ALB attachment
    """
    project = os.environ["SBX_GKE_PROJECT"]
    region = os.environ["GCP_REGION"]
    task = payload["task"]["name"]
    request_id = payload["request_id"]
    release_id = payload["source"]["release_id"]
    worker_pool = os.environ["WORKER_POOL"]
    tf_manager = f"{os.environ.get('TF_MANAGER_SA', 'tf-manager')}@{project}.iam.gserviceaccount.com"
    service_account = f"projects/{project}/serviceAccounts/{tf_manager}"

    manifest = bundle_manifest(bundle_prefix)
    commands = ["set -euo pipefail"]
    for stage in bundle_stages(payload, manifest):
        archive = STAGES[stage][0]
        provider_source = provider_source_flag(stage)
        commands.append(
            "gcloud infra-manager deployments apply "
            f"\"projects/{project}/locations/{region}/deployments/{deployment_name(payload, stage)}\" "
            f"--service-account=\"{service_account}\" "
            f"--gcs-source=\"{bundle_prefix}/{archive}\" "
            f"--worker-pool=\"{worker_pool}\" "
            f"--tf-version-constraint=\"{os.environ.get('TF_VERSION_CONSTRAINT', '1.5.7')}\" "
            f"{provider_source}"
            f"--labels=\"task={task},stage={STAGES[stage][1]}\" "
            f"--annotations=\"request_id={request_id}\" "
            "--quiet"
        )
        if stage == "05-group":
            # Group visibility in IAM may lag creation. Failures stop the build.
            commands.append("sleep 60")

    runner_image = f"{os.environ['RUNNER_IMAGE_REPO']}:{release_id}"
    reconcile = ["python3", "/opt/sandbox/reconcile_postdeploy.py", f"{bundle_prefix}/approved-request.json"]
    env = [
        f"SBX_GKE_PROJECT={project}",
        f"GCP_REGION={region}",
        f"BUNDLE_BUCKET={os.environ['BUNDLE_BUCKET']}",
        f"SHARED_URL_MAP_NAME={os.environ['SHARED_URL_MAP_NAME']}",
        f"SHARED_HEALTH_CHECK_NAME={os.environ['SHARED_HEALTH_CHECK_NAME']}",
        f"GKE_ENDPOINT_MODE={os.environ.get('GKE_ENDPOINT_MODE', 'dns')}",
        "KUBECONFIG=/workspace/kubeconfig",
    ]
    if manifest.get("routes_unchanged"):
        # Containers, ports, host and paths are those of the applied document:
        # the step only waits for the backends and records the result.
        env.append("ROUTES_UNCHANGED=true")
    # Task Git repository (repository.create): after the ALB step, never fails the build.
    repository = ["python3", "/opt/sandbox/repo_provisioner.py", f"{bundle_prefix}/approved-request.json"]
    repository_env = git_build_env(payload) if git_wanted(payload) else []
    if os.environ.get("DEPLOY_SINGLE_STEP", "true") == "true":
        # The runner image is cloud-sdk:slim + kubectl + the scripts, so it runs
        # the applies too: one image pull instead of two.
        script = commands + ['echo "== terraform done; ALB attachment"', " ".join(reconcile)]
        if repository_env:
            script += ['echo "== task repository"',
                       " ".join(repository) + ' || echo "[WARN] repository step failed; the deployment is done"']
        steps = [{"id": "deploy", "name": runner_image, "entrypoint": "bash", "args": ["-ceu", "\n".join(script)],
                  "env": env + repository_env}]
    else:
        steps = [
            {"id": "terraform", "name": "gcr.io/google.com/cloudsdktool/cloud-sdk:slim", "entrypoint": "bash",
             "args": ["-ceu", "\n".join(commands)]},
            {"id": "alb", "name": runner_image, "entrypoint": reconcile[0], "args": reconcile[1:], "env": env},
        ]
        if repository_env:
            steps.append({"id": "repository", "name": runner_image, "entrypoint": repository[0],
                          "args": repository[1:], "env": env + repository_env, "allow_failure": True})
    build_spec = {
        "steps": steps,
        "options": {"logging": "CLOUD_LOGGING_ONLY", "pool": {"name": worker_pool}},
        "service_account": service_account,
        "timeout": "7200s",
        "tags": deploy_tags(task, request_id),
    }
    build = cloudbuild_v1.Build(build_spec)
    client = cloudbuild_v1.CloudBuildClient(
        client_options=ClientOptions(
            api_endpoint=f"{region}-cloudbuild.googleapis.com"
        )
    )
    return client.create_build(request=cloudbuild_v1.CreateBuildRequest(
        parent=f"projects/{project}/locations/{region}",
        project_id=project,
        build=build,
    ))


def bundle_manifest(bundle_prefix: str) -> dict:
    """manifest.json of a bundle prefix; {} when it cannot be read. Then every
    enabled stage is applied, and a stage left out of the bundle makes the
    build fail on its missing zip (never a silent partial apply)."""
    try:
        bucket_name, prefix = parse_gs_uri(bundle_prefix)
        blob = storage.Client().bucket(bucket_name).get_blob(f"{prefix}/manifest.json")
        manifest = json.loads(blob.download_as_bytes()) if blob is not None else {}
        return manifest if isinstance(manifest, dict) else {}
    except Exception:
        app.logger.warning("manifest of %s is unreadable", bundle_prefix, exc_info=True)
        return {}


def bundle_stages(payload: dict, manifest: dict) -> list[str]:
    """Stages the build applies: the bundles that were written (in stage order).
    An older bundle without a manifest applies every enabled stage."""
    bundles = manifest.get("bundles")
    if not bundles:
        return enabled_stages(payload)
    return [stage for stage in enabled_stages(payload) if stage in bundles]


def last_deploy_succeeded(task: str) -> bool:
    """The newest deployment build of the task finished with SUCCESS. A failed or
    cancelled one may have left a stage half-applied: then nothing is skipped."""
    project, region = os.environ["SBX_GKE_PROJECT"], os.environ["GCP_REGION"]
    builds = cloudbuild_client().list_builds(request=cloudbuild_v1.ListBuildsRequest(
        parent=f"projects/{project}/locations/{region}", project_id=project, page_size=5,
        filter=f'tags="task-{task}" AND tags="{DEPLOY_TAG}"',
    ))
    newest = None
    for build in builds:
        created = getattr(build, "create_time", None)
        if newest is None or (created is not None and getattr(newest, "create_time", None) is not None
                              and created > newest.create_time):
            newest = build
    return newest is not None and enum_name(newest.status) == "SUCCESS"


def skip_unchanged_allowed(payload: dict, applied: dict | None) -> bool:
    """UPDATE fast path: apply only the stages that change. Never for CREATE,
    RETRY, UPGRADE, a restore, a busy task or after a failed deployment."""
    if os.environ.get("SKIP_UNCHANGED_STAGES", "true") != "true":
        return False
    if applied is None or payload["action"] != "UPDATE" or lifecycle_status(applied) != "ACTIVE":
        return False
    if payload.get("options", {}).get("full_apply") or "source" not in applied:
        return False
    task = payload["task"]["name"]
    try:
        return not task_busy(task) and not task_queued(task) and last_deploy_succeeded(task)
    except Exception:
        app.logger.warning("cannot check the last deployment of %s; applying every stage", task, exc_info=True)
        return False


def provider_source_flag(stage: str) -> str:
    """Where Infrastructure Manager downloads providers. Always given explicitly:
    an apply without the flag keeps the source the deployment had before, so a
    deployment created with SERVICE_MAINTAINED would stay on Google's mirror,
    whose packages do not match the registry checksums of the release's
    .terraform.lock.hcl (2026-12-02, task02 05-group: "doesn't match any of the
    checksums previously recorded in the dependency lock file").

    registry (default): PROVIDER_SOURCE_UNSPECIFIED = public registry.terraform.io,
    where `terraform providers lock` took the versions and checksums.
    service_maintained: Google's mirror for every stage but 50-workload (the
    mirror has no hashicorp/kubernetes); needs a release without lock checksums
    (_TF_LOCK_HASHES=false)."""
    mode = os.environ.get("PROVIDER_SOURCE", "registry")
    if mode not in ("registry", "service_maintained"):
        raise ValueError("PROVIDER_SOURCE must be registry or service_maintained")
    if mode == "service_maintained" and stage != "50-workload":
        return "--provider-source=SERVICE_MAINTAINED "
    return "--provider-source=PROVIDER_SOURCE_UNSPECIFIED "


def deploy_tags(task: str, request_id: str) -> list[str]:
    """task-<task>: one deployment per task at a time. sandbox-deploy: counted
    against MAX_PARALLEL_DEPLOYMENTS. Last: the request, for GET /requests."""
    return [f"task-{task}", DEPLOY_TAG, request_id.lower()[:128]]


def start_any_build(payload: dict, request_uri: str, bundle_prefix: str):
    if payload["action"] in LIFECYCLE_ACTIONS:
        return start_lifecycle_build(payload, bundle_prefix)
    return start_build(payload, request_uri, bundle_prefix)


def start_build_once(payload: dict, request_uri: str, bundle_prefix: str, waiting: bool = False) -> tuple[str, bool]:
    """Start the build of one request exactly once (dispatch.json is the lock).
    waiting=True: the request was queued (dispatch.json says WAITING) and is
    now taken from the queue."""
    bucket_name, prefix = parse_gs_uri(bundle_prefix)
    lock = storage.Client().bucket(bucket_name).blob(f"{prefix}/dispatch.json")
    starting = json.dumps({"request_id": payload["request_id"], "status": "STARTING"}).encode()
    try:
        if waiting:
            lock.reload()
            if json.loads(lock.download_as_bytes()).get("status") != "WAITING":
                raise ValueError("this request is no longer waiting")
            lock.upload_from_string(starting, content_type="application/json", if_generation_match=lock.generation)
        else:
            lock.upload_from_string(starting, content_type="application/json", if_generation_match=0)
    except PreconditionFailed:
        previous = json.loads(lock.download_as_bytes())
        operation = previous.get("operation")
        if operation:
            return operation, True
        raise ValueError("this approved request is already being dispatched")

    lock.reload()
    generation = lock.generation
    try:
        started = start_any_build(payload, request_uri, bundle_prefix)
        operation = started.operation.name
        build_id = build_id_of(started)
        dispatched = json.dumps({
            "request_id": payload["request_id"], "status": "DISPATCHED", "operation": operation,
            "build_id": build_id,
        }).encode()
        lock.upload_from_string(
            dispatched, content_type="application/json", if_generation_match=generation
        )
        record_lease_build(task_of(payload), payload["request_id"], build_id)
        return operation, False
    except Exception:
        lock.delete(if_generation_match=generation)
        raise


def build_id_of(started) -> str:
    """Build ID of a just-created build, or "" when the client does not expose it."""
    try:
        return started.metadata.build.id or ""
    except AttributeError:
        return ""


# Cloud Build status -> status reported to the caller.
BUILD_STATUS = {
    "PENDING": "QUEUED", "QUEUED": "QUEUED", "WORKING": "RUNNING", "SUCCESS": "SUCCEEDED",
    "FAILURE": "FAILED", "INTERNAL_ERROR": "FAILED", "TIMEOUT": "FAILED",
    "CANCELLED": "FAILED", "EXPIRED": "FAILED",
}


def enum_name(value) -> str:
    return getattr(value, "name", None) or str(value)


def find_dispatch(request_id: str) -> tuple[str, dict] | None:
    """Bundle prefix and dispatch record of a request, newest release first."""
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    found = [
        blob for blob in bucket.list_blobs(prefix=f"requests/{request_id}/")
        if blob.name.endswith("/dispatch.json")
    ]
    if not found:
        return None
    newest = max(found, key=lambda blob: blob.updated or 0)
    return newest.name.rsplit("/", 1)[0], json.loads(newest.download_as_bytes())


def find_build(request_id: str, build_id: str = ""):
    project = os.environ["SBX_GKE_PROJECT"]
    region = os.environ["GCP_REGION"]
    client = cloudbuild_v1.CloudBuildClient(
        client_options=ClientOptions(api_endpoint=f"{region}-cloudbuild.googleapis.com")
    )
    parent = f"projects/{project}/locations/{region}"
    if build_id:
        return client.get_build(request=cloudbuild_v1.GetBuildRequest(
            name=f"{parent}/builds/{build_id}", project_id=project, id=build_id,
        ))
    # Requests dispatched before build_id was recorded are found by their tag.
    builds = client.list_builds(request=cloudbuild_v1.ListBuildsRequest(
        parent=parent, project_id=project, filter=f'tags="{request_id.lower()[:128]}"',
    ))
    return next(iter(builds), None)


def terraform_error_text(deployment: dict) -> str:
    """First Terraform error of a failed Infrastructure Manager deployment, with
    quota violations, in one line for a portal to show."""
    parts = []
    for item in deployment.get("tfErrors", [])[:2]:
        text = " ".join((item.get("errorDescription") or "").split())
        for detail in (item.get("error") or {}).get("details", []):
            for violation in detail.get("violations", []):
                if violation.get("description"):
                    text += f" [{violation['description']}]"
        if text:
            parts.append(text)
    if not parts and deployment.get("stateDetail"):
        parts.append(" ".join(deployment["stateDetail"].split()))
    return " | ".join(parts)[:1000]


def stage_states(payload: dict) -> list[dict]:
    """Infrastructure Manager state of each stage. Best effort: a stage that
    cannot be read is UNKNOWN (with the reason) instead of hiding the others."""
    try:
        session = google_session()
    except Exception:
        app.logger.warning("stage states are unavailable", exc_info=True)
        return []
    project = os.environ["SBX_GKE_PROJECT"]
    region = os.environ["GCP_REGION"]
    states = []
    for stage in enabled_stages(payload):
        name = deployment_name(payload, stage)
        item = {"stage": STAGES[stage][1], "deployment": name}
        try:
            response = session.get(
                f"https://config.googleapis.com/v1/projects/{project}/locations/{region}/deployments/{name}",
                timeout=10,
            )
            if response.status_code == 200:
                body = response.json()
                item["state"] = body.get("state", "UNKNOWN")
                if item["state"] == "FAILED":
                    detail = terraform_error_text(body)
                    if not detail and body.get("latestRevision"):
                        # The reason of a failed apply (e.g. terraform init) is on the revision.
                        revision = session.get(f"https://config.googleapis.com/v1/{body['latestRevision']}", timeout=10)
                        if revision.status_code == 200:
                            detail = terraform_error_text(revision.json())
                    if detail:
                        item["error"] = detail
            elif response.status_code == 404:
                item["state"] = "NOT_CREATED"
            else:
                item.update(state="UNKNOWN", error=f"deployment lookup returned HTTP {response.status_code} "
                                                   "(roles/config.viewer of the Provisioner, infra guide 3-24)")
        except Exception as error:
            app.logger.warning("stage state of %s is unavailable", name, exc_info=True)
            item.update(state="UNKNOWN", error=f"{type(error).__name__}: {error}"[:200])
        states.append(item)
    return states


def request_summary(payload: dict) -> dict:
    workload = payload["workload"]
    vm = compute_of(workload) == "vm"
    return {
        "task": payload["task"]["name"],
        "action": payload["action"],
        "origin": payload["task"]["origin"],
        "project_id": payload["project"]["project_id"],
        "group_email": payload["identity"]["group_email"],
        "namespace": workload["namespace"],
        "running": workload["running"],
        "compute": compute_of(workload),
        "urls": [f"https://{item['host']}{item['base_path']}" for item in all_containers(workload)],
        **({"vm": {"name": gpu_vm_name(payload["task"]["name"]), "zone": workload["storage"]["zone"]}} if vm else {}),
    }


TERMINAL_STATUSES = ("SUCCEEDED", "FAILED", "PARTIAL")


def request_status(request_id: str) -> tuple[dict, int]:
    """Status of one request. A finished one is also announced once on
    NOTIFY_TOPIC (when set), whoever asks first: the portal's poll or /tick."""
    body, code, prefix = _request_status(request_id)
    if prefix and body.get("status") in TERMINAL_STATUSES:
        notify_once(prefix, body)
    return body, code


def operation_summary(payload: dict) -> dict:
    """The summary part of a status for every kind of request."""
    if payload["action"] == "BUILD_IMAGE":
        return {"action": "BUILD_IMAGE", "image": {"name": image_build_target(payload), "digest": "", "uri": ""}}
    if payload["action"] in LIFECYCLE_ACTIONS:
        return {"action": payload["action"], "task": payload["task"]}
    return request_summary(payload)


def _request_status(request_id: str) -> tuple[dict, int, str]:
    found = find_dispatch(request_id)
    if found is None:
        uploaded = storage.Client().bucket(os.environ["REQUEST_BUCKET"]).get_blob(
            f"approved/{request_id}/request.json"
        )
        if uploaded is None:
            return {"request_id": request_id, "status": "NOT_FOUND"}, 404, ""
        # The JSON is in the bucket but /provision has not accepted it (not called, or rejected).
        return {"request_id": request_id, "status": "UPLOADED"}, 200, ""

    prefix, dispatch = found
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    stored = bucket.get_blob(f"{prefix}/result.json")
    if stored is not None:
        # Applied directly (SCALE, or an UPDATE of running flags / schedule): no build.
        return json.loads(stored.download_as_bytes()), 200, prefix
    payload = json.loads(bucket.blob(f"{prefix}/approved-request.json").download_as_bytes())
    image_build = payload["action"] == "BUILD_IMAGE"
    result = {"request_id": request_id, "status": "ACCEPTED", **operation_summary(payload)}
    if dispatch.get("status") == "WAITING":
        # Queued: the task has a deployment in progress, or MAX_PARALLEL_DEPLOYMENTS is reached.
        waiting = {**result, "status": "WAITING", "reason": dispatch.get("reason", ""),
                   "queue_position": queue_position(request_id)}
        if dispatch.get("supersedes"):
            waiting["supersedes"] = dispatch["supersedes"]
        return waiting, 200, prefix
    repository = bucket.get_blob(f"{prefix}/repository.json")
    if repository is not None:
        result["repository"] = json.loads(repository.download_as_bytes())
    if dispatch.get("status") == "SUPERSEDED":
        # Replaced in the queue by a newer document of the task; never started.
        return {**result, "status": "SUPERSEDED", "superseded_by": dispatch.get("superseded_by", ""),
                "superseded_at": dispatch.get("superseded_at", "")}, 200, prefix
    if dispatch.get("status") == "FAILED":
        # Taken from the queue but the build could not be started.
        return {**result, "status": "FAILED", "error": {
            "step": "dispatch", "stage": "", "message": dispatch.get("error", "build could not be started")}}, 200, prefix

    build = find_build(request_id, dispatch.get("build_id", ""))
    if build is None:
        return result, 200, prefix
    build_status = enum_name(build.status)
    steps = [{"id": step.id, "status": enum_name(step.status)} for step in build.steps]
    result["status"] = BUILD_STATUS.get(build_status, "RUNNING")
    result["build"] = {
        "id": build.id, "status": build_status, "log_url": build.log_url, "steps": steps,
    }
    if image_build:
        if result["status"] == "SUCCEEDED":
            result["image"] = built_image(build, image_build_target(payload))
        elif result["status"] == "FAILED":
            result["error"] = {"step": "build-image", "stage": "", "message": f"build {build_status.lower()}"}
        return result, 200, prefix
    if payload["action"] in LIFECYCLE_ACTIONS:
        done = bucket.get_blob(f"{prefix}/lifecycle-result.json")
        if done is not None:
            result["result"] = json.loads(done.download_as_bytes())
        if result["status"] == "FAILED":
            result["error"] = {"step": "lifecycle", "stage": "", "message": f"build {build_status.lower()} (see log_url)"}
        return result, 200, prefix
    result["stages"] = stage_states(payload)
    try:
        stored_manifest = bucket.get_blob(f"{prefix}/manifest.json")
        skipped = json.loads(stored_manifest.download_as_bytes()).get("skipped_stages", []) if stored_manifest else []
    except Exception:
        skipped = []
    if skipped:
        names = {STAGES[stage][1] for stage in skipped}
        for item in result["stages"]:
            if item["stage"] in names:
                item["skipped"] = True   # unchanged by this request: not applied (state is the earlier apply)
        result["skipped_stages"] = skipped
    postdeploy = bucket.get_blob(f"{prefix}/postdeploy.json")
    if postdeploy is not None:
        # The infrastructure is in place; a failed package install is a warning.
        packages = json.loads(postdeploy.download_as_bytes()).get("packages", [])
        result["packages"] = packages
        warnings = [
            f"pip install failed in {item['pod'] or 'jupyter'}: {item.get('message') or 'see .sandbox/pip-install.log'}"
            for item in packages if item.get("ok") is False
        ]
        if warnings:
            result["warnings"] = warnings
    if result["status"] == "FAILED":
        failed_step = next((step["id"] for step in steps if step["status"] not in ("SUCCESS", "QUEUED")), "")
        failed = next((item for item in result["stages"] if item["state"] == "FAILED"), {})
        failed_stage = failed.get("stage", "")
        if failed_step == "deploy":
            # One step does both parts; error.step keeps saying which part failed:
            # a stage that failed or never became ACTIVE = terraform, else the ALB part.
            applied_stages = [item for item in result["stages"] if not item.get("skipped")]
            failed_step = "terraform" if failed_stage or any(item["state"] != "ACTIVE" for item in applied_stages) else "alb"
        message = f"build {build_status.lower()}" + (f" at stage {failed_stage}" if failed_stage else "")
        if failed.get("error"):
            message += f": {failed['error']}"
        elif not result["stages"]:
            message += " (stage states unavailable: check roles/config.viewer of the Provisioner, infra guide 3-24)"
        result["error"] = {"step": failed_step, "stage": failed_stage, "message": message}
    return result, 200, prefix


# ------------------------------------------------------------------ direct operations
# Start/stop and schedule changes do not need Terraform. The service applies them
# straight to the cluster (seconds instead of a build per task) and rewrites the
# task document, so the document stays the single description of the task.
CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
# A newer release alone is no reason to rebuild: a start/stop is applied directly
# and the task keeps the release it was last built with.
RUNTIME_ONLY_IGNORED = ("schema_version", "request_id", "approval", "action", "document_version", "requested_by",
                        "source", "lifecycle", "options")
_cluster_hosts: dict[str, str] = {}


def google_session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=[CLOUD_PLATFORM_SCOPE])
    return AuthorizedSession(credentials)


def cluster_host(session) -> str:
    """https://<DNS endpoint of the platform cluster>. The private endpoint is not
    reachable from this service, so direct operations need GKE_ENDPOINT_MODE=dns."""
    if os.environ.get("GKE_ENDPOINT_MODE", "dns") != "dns":
        raise RuntimeError("direct cluster operations need GKE_ENDPOINT_MODE=dns")
    project, region, cluster = (os.environ[key] for key in ("SBX_GKE_PROJECT", "GCP_REGION", "GKE_CLUSTER_NAME"))
    key = f"{project}/{region}/{cluster}"
    if key not in _cluster_hosts:
        response = session.get(
            f"https://container.googleapis.com/v1/projects/{project}/locations/{region}/clusters/{cluster}",
            timeout=15,
        )
        response.raise_for_status()
        endpoint = response.json()["controlPlaneEndpointsConfig"]["dnsEndpointConfig"]["endpoint"]
        _cluster_hosts[key] = f"https://{endpoint}"
    return _cluster_hosts[key]


def scale_deployment(session, host: str, namespace: str, name: str, replicas: int) -> None:
    response = session.patch(
        f"{host}/apis/apps/v1/namespaces/{namespace}/deployments/{name}/scale",
        data=json.dumps({"spec": {"replicas": replicas}}),
        headers={"Content-Type": "application/merge-patch+json"}, timeout=20,
    )
    if response.status_code != 200:
        raise RuntimeError(f"scale {namespace}/{name} -> HTTP {response.status_code}")


def set_vm_running(session, zone: str, name: str, running: bool) -> None:
    project = os.environ["SBX_GKE_PROJECT"]
    response = session.post(
        f"https://compute.googleapis.com/compute/v1/projects/{project}/zones/{zone}/instances/{name}/"
        f"{'start' if running else 'stop'}", timeout=20,
    )
    if response.status_code != 200:
        raise RuntimeError(f"{'start' if running else 'stop'} {name} -> HTTP {response.status_code}")


def apply_running(session, document: dict) -> list[dict]:
    """Make the cluster (or the VM) match the running flags of a task document."""
    workload, task = document["workload"], document["task"]["name"]
    if compute_of(workload) == "vm":
        set_vm_running(session, workload["storage"]["zone"], gpu_vm_name(task), workload["running"])
        return [{"vm": gpu_vm_name(task), "running": workload["running"]}]
    host, applied = cluster_host(session), []
    for pod in pods_of(workload):
        name = workload_object_name("jupyter", pod["name"])
        scale_deployment(session, host, workload["namespace"], name, 1 if pod["running"] else 0)
        applied.append({"deployment": name, "replicas": 1 if pod["running"] else 0})
    return applied


def applied_blob(task: str):
    return storage.Client().bucket(os.environ["BUNDLE_BUCKET"]).blob(f"tasks/{task}/applied-request.json")


def save_applied_request(document: dict) -> None:
    applied_blob(document["task"]["name"]).upload_from_string(
        json.dumps(document, indent=2, ensure_ascii=False).encode(), content_type="application/json",
    )


def only_runtime_changes(payload: dict, applied: dict) -> bool:
    """True when the new task document differs from the applied one only in what
    can be applied without Terraform: running flags and the schedule."""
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

    return static_part(payload) == static_part(applied)


def record_direct_result(request_id: str, kind: str, raw_request: bytes, result: dict) -> str:
    """Store the request and its result the way built requests are stored, so
    GET /requests/<id> answers for every kind of request."""
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    prefix = f"requests/{request_id}/{kind}"
    for name, content in (
        ("approved-request.json", raw_request),
        ("result.json", json.dumps(result, indent=2, ensure_ascii=False).encode()),
        ("dispatch.json", json.dumps({"request_id": request_id, "status": "APPLIED"}).encode()),
    ):
        bucket.blob(f"{prefix}/{name}").upload_from_string(content, content_type="application/json")
    notify_once(prefix, result)
    return f"gs://{bucket.name}/{prefix}"


def direct_result(request_id: str) -> dict | None:
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    for kind in ("direct", "scale", "upgrade"):
        stored = bucket.get_blob(f"requests/{request_id}/{kind}/result.json")
        if stored is not None:
            return json.loads(stored.download_as_bytes())
    return None


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def apply_runtime_update(payload: dict, raw: bytes, built_source: dict | None = None) -> dict:
    """UPDATE whose only changes are running flags / schedule. The stored task
    document keeps the release the task was really built with."""
    applied = apply_running(google_session(), payload)
    save_applied_request({**payload, "source": built_source} if built_source else payload)
    result = {
        "request_id": payload["request_id"], "status": "SUCCEEDED", "mode": "direct",
        "applied_at": now_utc(), "applied": applied, **request_summary(payload),
    }
    record_direct_result(payload["request_id"], "direct", raw, result)
    return result


def schedule_exempt(document: dict, today: date | None = None) -> bool:
    until = document["workload"].get("schedule", {}).get("exempt_until")
    return bool(until) and date.fromisoformat(until) >= (today or date.today())


def list_applied_requests() -> list[dict]:
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    return [
        json.loads(blob.download_as_bytes())
        for blob in bucket.list_blobs(prefix="tasks/")
        if blob.name.endswith("/applied-request.json")
    ]


def run_scale(payload: dict, raw: bytes) -> dict:
    """SCALE: start or stop many tasks in one request."""
    running = payload["workload"]["running"]
    selector = payload.get("selector")
    if ("tasks" in payload) == (selector is not None):
        raise ValueError("give exactly one of tasks and selector")
    results, documents = [], []
    if selector is not None:
        if ("area" in selector) == ("all" in selector):
            raise ValueError("selector needs exactly one of area and all")
        for document in list_applied_requests():
            task = document["task"]["name"]
            if "area" in selector and document["workload"]["area"] != selector["area"]:
                continue
            if lifecycle_status(document) != "ACTIVE":
                results.append({"task": task, "result": f"SKIPPED_{lifecycle_status(document)}"})
                continue
            if not running and selector.get("exclude_exempt", True) and schedule_exempt(document):
                results.append({"task": task, "result": "SKIPPED_EXEMPT"})
                continue
            documents.append(document)
    else:
        for task in payload["tasks"]:
            document = load_applied_request(task)
            if document is None:
                results.append({"task": task, "result": "FAILED", "error": "no applied state for this task"})
            elif lifecycle_status(document) != "ACTIVE":
                results.append({"task": task, "result": "FAILED",
                                "error": f"task is {lifecycle_status(document)}; restore it with UPDATE (running=true)"})
            else:
                documents.append(document)

    session = google_session() if documents else None
    for document in documents:
        task = document["task"]["name"]
        if document["workload"]["running"] == running:
            results.append({"task": task, "result": "UNCHANGED"})
            continue
        document["workload"]["running"] = running
        if "document_version" in document:
            document["document_version"] += 1
        try:
            apply_running(session, document)
            save_applied_request(document)
            results.append({"task": task, "result": "OK"})
        except Exception as error:
            app.logger.exception("scale failed for %s", task)
            results.append({"task": task, "result": "FAILED", "error": str(error)})

    failed = sum(1 for item in results if item["result"] == "FAILED")
    changed = sum(1 for item in results if item["result"] == "OK")
    result = {
        "request_id": payload["request_id"], "action": "SCALE", "running": running,
        "status": "SUCCEEDED" if not failed else ("PARTIAL" if changed else "FAILED"),
        "applied_at": now_utc(), "tasks": sorted(results, key=lambda item: item["task"]),
        "counts": {"ok": changed, "failed": failed, "other": len(results) - changed - failed},
    }
    record_direct_result(payload["request_id"], "scale", raw, result)
    return result


# ------------------------------------------------------------------ image build
def image_repository() -> str:
    repository = os.environ.get("IMAGE_BUILD_REPO", "")
    if not repository:
        raise ValueError("image build is not configured on this platform (IMAGE_BUILD_REPO)")
    return repository.rstrip("/")


def image_build_target(payload: dict) -> str:
    image = payload["image"]
    return f"{image_repository()}/{os.environ.get('IMAGE_BUILD_NAME_PREFIX', 'sbx-user-')}{image['name']}:{image['tag']}"


def google_cloud_apt_package(item: str) -> bool:
    """apt packages that come only from Google's cloud-sdk repository."""
    name = item.split("=", 1)[0]
    return name == "kubectl" or name.startswith("google-cloud-cli")


# Image presets: reviewed scripts (image-presets/*.sh) for what the notebook VM
# startup script did at every boot. A request can only pick them by name.
IMAGE_PRESETS = {path.stem: path.read_text(encoding="utf-8")
                 for path in sorted(Path(__file__).with_name("image-presets").glob("*.sh"))}
# Before the apt step (repairs apt keys) / after it (needs the distribution's packages).
PRESETS_BEFORE_APT, PRESETS_AFTER_APT = ("gcloud-sdk",), ("gcc11", "python-build")


def image_build_files(payload: dict) -> dict[str, str]:
    """Build context of a derived image. Package names only ever reach the build
    as file contents, never as shell text."""
    image = payload["image"]
    presets = image.get("presets", [])
    unknown = sorted(set(presets) - set(IMAGE_PRESETS))
    if unknown:
        raise ValueError(f"unknown image preset: {unknown}")
    dockerfile = [
        "ARG BASE", "FROM ${BASE}", "ARG BASE_USER=root", "USER root",
        "COPY apt.txt requirements.txt sudoers " + "".join(f"preset-{name}.sh " for name in presets)
        + "/tmp/sandbox-build/",
    ]
    dockerfile += [f"RUN bash /tmp/sandbox-build/preset-{name}.sh" for name in PRESETS_BEFORE_APT if name in presets]
    if any(google_cloud_apt_package(item) for item in image.get("apt", [])):
        # google-cloud-cli* is not in the distribution's own repositories: add
        # Google's signed apt repository first (Debian / Ubuntu bases).
        # Skipped when the base already has it (an image built earlier with gcloud):
        # a second entry with another keyring makes apt fail (Signed-By conflict).
        # gpg --batch --yes: no /dev/tty in a build, and the key file may exist.
        dockerfile += [
            "RUN if grep -rqs packages.cloud.google.com /etc/apt/sources.list /etc/apt/sources.list.d/; "
            "then echo 'Google Cloud apt repository already configured in the base image'; "
            "else apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg "
            "&& curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg "
            "| gpg --batch --yes --dearmor -o /usr/share/keyrings/cloud.google.gpg "
            "&& echo 'deb [signed-by=/usr/share/keyrings/cloud.google.gpg] "
            "https://packages.cloud.google.com/apt cloud-sdk main' "
            "> /etc/apt/sources.list.d/google-cloud-sdk.list; fi",
        ]
    dockerfile += [
        "RUN if [ -s /tmp/sandbox-build/apt.txt ]; then apt-get update "
        "&& xargs -a /tmp/sandbox-build/apt.txt apt-get install -y --no-install-recommends "
        "&& rm -rf /var/lib/apt/lists/*; fi",
    ]
    dockerfile += [f"RUN bash /tmp/sandbox-build/preset-{name}.sh" for name in PRESETS_AFTER_APT if name in presets]
    if image.get("sudoers"):
        # Rules the notebook VM added at boot (e.g. R for every member, F1). The
        # file is checked by visudo; a wrong line fails the build, not the Pod.
        dockerfile += [
            "RUN command -v visudo >/dev/null || (apt-get update && apt-get install -y --no-install-recommends sudo "
            "&& rm -rf /var/lib/apt/lists/*) "
            "&& install -m 0440 -o root -g root /tmp/sandbox-build/sudoers /etc/sudoers.d/sandbox "
            "&& (grep -Eq '^[#@]includedir[[:space:]]+/etc/sudoers.d' /etc/sudoers "
            "|| echo '#includedir /etc/sudoers.d' >> /etc/sudoers) "
            "&& visudo -c",
        ]
    if image.get("index_url"):
        dockerfile += ["ARG PIP_INDEX_URL"]
    dockerfile += [
        "RUN if [ -s /tmp/sandbox-build/requirements.txt ]; then "
        "python3 -m pip install --no-cache-dir -r /tmp/sandbox-build/requirements.txt; fi",
        f'LABEL sandbox.request-id="{payload["request_id"]}" sandbox.base="{image["base"]}"',
        "USER ${BASE_USER}",
    ]
    return {
        "Dockerfile": "\n".join(dockerfile) + "\n",
        "apt.txt": "".join(f"{item}\n" for item in image.get("apt", [])),
        "requirements.txt": "".join(f"{item}\n" for item in image.get("pip", [])),
        "sudoers": "".join(f"{item}\n" for item in image.get("sudoers", [])),
        **{f"preset-{name}.sh": IMAGE_PRESETS[name] for name in presets},
    }


def start_image_build(payload: dict):
    image = payload["image"]
    if not any(image["base"].startswith(prefix) for prefix in env_list("IMAGE_REGISTRY_PREFIXES")):
        raise ValueError(f"image registry is not allowed: {image['base'].split('@')[0]}")
    if not any(image.get(field) for field in ("pip", "apt", "sudoers", "presets")):
        raise ValueError("image.pip, image.apt, image.sudoers or image.presets is required")
    project, region = os.environ["SBX_GKE_PROJECT"], os.environ["GCP_REGION"]
    target = image_build_target(payload)
    commands = ["set -euo pipefail", "mkdir -p /workspace/context", "cd /workspace/context"]
    for name, content in image_build_files(payload).items():
        commands.append(f"echo {base64.b64encode(content.encode()).decode()} | base64 -d > {name}")
    build_args = ['--build-arg "BASE=${BASE_IMAGE}"', '--build-arg "BASE_USER=${base_user:-root}"']
    if image.get("index_url"):
        build_args.append('--build-arg "PIP_INDEX_URL=${PIP_INDEX_URL}"')
    commands += [
        'docker pull "${BASE_IMAGE}"',
        # Keep the user the base image runs as; packages are installed as root.
        "base_user=\"$(docker inspect --format '{{.Config.User}}' \"${BASE_IMAGE}\")\"",
        f'docker build {" ".join(build_args)} -t "${{TARGET_IMAGE}}" .',
    ]
    tf_manager = f"{os.environ.get('TF_MANAGER_SA', 'tf-manager')}@{project}.iam.gserviceaccount.com"
    worker_pool = os.environ.get("IMAGE_BUILD_WORKER_POOL", os.environ["WORKER_POOL"])
    options = {"logging": "CLOUD_LOGGING_ONLY"}
    if worker_pool != "default":
        options["pool"] = {"name": worker_pool}
    build = cloudbuild_v1.Build({
        "steps": [{
            "id": "build-image", "name": "gcr.io/cloud-builders/docker", "entrypoint": "bash",
            # Cloud Build reads $NAME / ${NAME} in args and env as substitutions and
            # rejects unknown ones (INVALID_ARGUMENT). $$ hands a literal $ to bash.
            "args": ["-c", "\n".join(commands).replace("$", "$$")],
            "env": [f"BASE_IMAGE={image['base']}", f"TARGET_IMAGE={target}",
                    f"PIP_INDEX_URL={image.get('index_url', '')}"],
        }],
        "images": [target],
        "options": options,
        "service_account": f"projects/{project}/serviceAccounts/{tf_manager}",
        "timeout": "3600s",
        "tags": ["image-build", payload["request_id"].lower()[:128]],
    })
    client = cloudbuild_v1.CloudBuildClient(
        client_options=ClientOptions(api_endpoint=f"{region}-cloudbuild.googleapis.com")
    )
    return client.create_build(request=cloudbuild_v1.CreateBuildRequest(
        parent=f"projects/{project}/locations/{region}", project_id=project, build=build,
    ))


def dispatch_image_build(payload: dict, raw: bytes) -> tuple[str, bool]:
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    prefix = f"requests/{payload['request_id']}/image"
    lock = bucket.blob(f"{prefix}/dispatch.json")
    try:
        lock.upload_from_string(
            json.dumps({"request_id": payload["request_id"], "status": "STARTING"}).encode(),
            content_type="application/json", if_generation_match=0,
        )
    except PreconditionFailed:
        previous = json.loads(lock.download_as_bytes())
        if previous.get("operation"):
            return previous["operation"], True
        raise ValueError("this approved request is already being dispatched")
    try:
        upload_immutable(bucket.blob(f"{prefix}/approved-request.json"), raw, "application/json")
        started = start_image_build(payload)
        lock.upload_from_string(json.dumps({
            "request_id": payload["request_id"], "status": "DISPATCHED",
            "operation": started.operation.name, "build_id": build_id_of(started),
        }).encode(), content_type="application/json")
        return started.operation.name, False
    except Exception:
        lock.delete()
        raise


def built_image(build, target: str) -> dict:
    """Name and digest of the pushed image, for workload.containers[].image."""
    digest = next((item.digest for item in getattr(build.results, "images", []) if item.name == target), "")
    return {"name": target, "digest": digest, "uri": f"{target.rsplit(':', 1)[0]}@{digest}" if digest else ""}


def allowed_image_repository(repository: str) -> str:
    """A Docker repository path the portal may browse: inside IMAGE_REGISTRY_PREFIXES."""
    repository = repository.strip().rstrip("/")
    if not re.fullmatch(r"[a-z0-9-]+-docker\.pkg\.dev/[a-z][-a-z0-9]{4,28}[a-z0-9]/[a-z][-a-z0-9]{0,62}", repository):
        raise ValueError("repository must look like <region>-docker.pkg.dev/<project>/<repository>")
    if not any((repository + "/").startswith(prefix) for prefix in env_list("IMAGE_REGISTRY_PREFIXES")):
        raise ValueError(f"repository is not allowed: {repository}")
    return repository


def list_image_repositories() -> tuple[list[dict], list[str]]:
    """Docker repositories of the projects in IMAGE_REGISTRY_PREFIXES (location from the host).

    Needs roles/artifactregistry.reader on those projects for the Provisioner account.
    Without it, the build repository is still listed."""
    session, found, errors = google_session(), {}, []
    for prefix in env_list("IMAGE_REGISTRY_PREFIXES"):
        host, _, rest = prefix.rstrip("/").partition("/")
        project = rest.split("/", 1)[0]
        location = host.removesuffix("-docker.pkg.dev")
        if not project or location == host:
            continue
        response = session.get(
            f"https://artifactregistry.googleapis.com/v1/projects/{project}/locations/{location}/repositories",
            params={"pageSize": 500}, timeout=20)
        if response.status_code != 200:
            errors.append(f"{project}: HTTP {response.status_code}")
            continue
        for item in response.json().get("repositories", []):
            if item.get("format") != "DOCKER":
                continue
            name = item["name"].rsplit("/", 1)[1]
            path = f"{host}/{project}/{name}"
            if any((path + "/").startswith(allowed) for allowed in env_list("IMAGE_REGISTRY_PREFIXES")):
                found[path] = {"repository": path, "name": name, "project": project, "mode": item.get("mode", ""),
                               "description": item.get("description", ""), "updated": item.get("updateTime", "")}
    build = os.environ.get("IMAGE_BUILD_REPO", "").rstrip("/")
    if build and build not in found:
        found[build] = {"repository": build, "name": build.rsplit("/", 1)[1], "project": build.split("/")[1],
                        "mode": "", "description": "", "updated": ""}
    for item in found.values():
        item["build"] = item["repository"] == build
    return [found[key] for key in sorted(found, key=lambda key: (not found[key]["build"], key))], errors


def list_built_images(repository: str = "") -> list[dict]:
    """Images in a Docker repository (default: the build repository), newest first."""
    host, project, repository = (allowed_image_repository(repository) if repository else image_repository()).split("/", 2)
    location = host.removesuffix("-docker.pkg.dev")
    session, images, token = google_session(), [], ""
    while True:
        response = session.get(
            f"https://artifactregistry.googleapis.com/v1/projects/{project}/locations/{location}"
            f"/repositories/{repository}/dockerImages",
            params={"pageSize": 500, **({"pageToken": token} if token else {})}, timeout=20,
        )
        if response.status_code in (403, 404):
            raise ValueError(f"cannot read images of {host}/{project}/{repository} (HTTP {response.status_code}): "
                             "grant roles/artifactregistry.reader on it to the Provisioner account")
        response.raise_for_status()
        body = response.json()
        for item in body.get("dockerImages", []):
            images.append({
                "uri": item["uri"], "name": item["uri"].split("@")[0].rsplit("/", 1)[1],
                "tags": item.get("tags", []), "updated": item.get("updateTime", ""),
            })
        token = body.get("nextPageToken", "")
        if not token:
            return sorted(images, key=lambda item: item["updated"], reverse=True)


# ------------------------------------------------------------------ task views
def task_summary(document: dict) -> dict:
    workload = document["workload"]
    return {
        **request_summary(document),
        "area": workload["area"],
        "display_name": document["task"]["display_name"],
        "expires_on": document["task"]["expires_on"],
        "document_version": document.get("document_version"),
        "request_id": document["request_id"],
        "lifecycle": lifecycle_status(document),
        "release_id": document.get("source", {}).get("release_id", ""),
        "schedule": workload.get("schedule", {}),
        "pods": [
            {"name": pod["name"], "running": pod["running"], "cpu": pod["cpu"], "memory_gib": pod["memory_gib"],
             "owner": pod.get("owner", ""), "zone": pod["storage"]["zone"], "disk_gb": pod["storage"]["size_gb"]}
            for pod in pods_of(workload)
        ],
        # The data disk is zonal: the Pod runs in its zone, so only GPUs of that zone fit.
        "zones": sorted({pod["storage"]["zone"] for pod in pods_of(workload)}),
        "gpu": workload.get("gpu"),
    }


def _quantity(value: str, units: dict[str, float]) -> float:
    for suffix, factor in units.items():
        if value.endswith(suffix):
            return float(value[: -len(suffix)]) * factor
    return float(value)


def task_resources(document: dict) -> dict:
    """What is running for a task right now: Pods with their requests, or the VM."""
    workload, task = document["workload"], document["task"]["name"]
    session = google_session()
    if compute_of(workload) == "vm":
        project, zone = os.environ["SBX_GKE_PROJECT"], workload["storage"]["zone"]
        response = session.get(
            f"https://compute.googleapis.com/compute/v1/projects/{project}/zones/{zone}/instances/{gpu_vm_name(task)}",
            timeout=20,
        )
        response.raise_for_status()
        body = response.json()
        return {"task": task, "compute": "vm", "vm": {
            "name": body["name"], "status": body["status"], "machine_type": body["machineType"].rsplit("/", 1)[1],
            "internal_ip": body["networkInterfaces"][0].get("networkIP", ""),
            "last_start": body.get("lastStartTimestamp", ""),
        }}
    response = session.get(f"{cluster_host(session)}/api/v1/namespaces/{workload['namespace']}/pods", timeout=20)
    response.raise_for_status()
    pods = []
    for item in response.json().get("items", []):
        requests_ = [container.get("resources", {}).get("requests", {}) for container in item["spec"]["containers"]]
        package_status = next((status for status in item["status"].get("initContainerStatuses", [])
                               if status.get("name") == "pip-packages"), None)
        packages = None
        if package_status is not None:
            terminated = package_status.get("state", {}).get("terminated") or {}
            lines = (terminated.get("message") or "").strip().splitlines()
            if lines and lines[0].startswith("exit=") and lines[0][5:].lstrip("-").isdigit():
                packages = {"ok": lines[0] == "exit=0", "exit_code": int(lines[0][5:]), "message": "\n".join(lines[1:])}
            else:
                packages = {"ok": None, "exit_code": None, "message": "installing" if not terminated else ""}
        pods.append({
            "name": item["metadata"]["name"],
            "pod": item["metadata"].get("labels", {}).get("sandbox/pod", ""),
            "phase": item["status"].get("phase", ""),
            "started": item["status"].get("startTime", ""),
            "node": item["spec"].get("nodeName", ""),
            "pod_ip": item["status"].get("podIP", ""),
            "packages": packages,
            "cpu": round(sum(_quantity(r.get("cpu", "0"), {"m": 0.001}) for r in requests_), 3),
            "memory_gib": round(sum(
                _quantity(r.get("memory", "0"), {"Gi": 1, "Mi": 1 / 1024, "Ki": 1 / 1024 ** 2}) for r in requests_), 3),
        })
    return {
        "task": task, "compute": "gke", "namespace": workload["namespace"], "pods": pods,
        "requested": {"cpu": sum(pod["cpu"] for pod in pods), "memory_gib": sum(pod["memory_gib"] for pod in pods)},
    }


# Cloud Run reserves some paths ending in "z" (/healthz answers with Google's own
# 404 before reaching the service), so the check is /health. /healthz is kept for
# local runs only.
# ------------------------------------------------------------------ deployment queue
# Deployments run as Cloud Builds on the private pool. Two rules:
#   one task      : one deployment at a time (a lease object per task)
#   all tasks     : at most MAX_PARALLEL_DEPLOYMENTS builds at once (0 = no limit)
# A request that cannot start now is WAITING in queue/ (GCS) and is started,
# oldest first, by the next call to /provision, /requests/<id>, /queue/drain
# or /tick (the portal scheduler calls /tick every few minutes).
DEPLOY_TAG = "sandbox-deploy"
ACTIVE_BUILD_STATUSES = ("STATUS_UNKNOWN", "PENDING", "QUEUED", "WORKING")
LEASE_GRACE_SECONDS = 900


def bundle_bucket():
    return storage.Client().bucket(os.environ["BUNDLE_BUCKET"])


def task_of(payload: dict) -> str:
    """Task of a task document (task.name) or of an operation document (task)."""
    task = payload.get("task")
    return task["name"] if isinstance(task, dict) else (task or "")


def cloudbuild_client():
    return cloudbuild_v1.CloudBuildClient(
        client_options=ClientOptions(api_endpoint=f"{os.environ['GCP_REGION']}-cloudbuild.googleapis.com"))


def deploy_builds(hours: int = 8) -> list:
    """Deployment builds created in the last hours (a build times out after 2 h)."""
    project, region = os.environ["SBX_GKE_PROJECT"], os.environ["GCP_REGION"]
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return list(cloudbuild_client().list_builds(request=cloudbuild_v1.ListBuildsRequest(
        parent=f"projects/{project}/locations/{region}", project_id=project,
        filter=f'tags="{DEPLOY_TAG}" AND create_time>"{since}"',
    )))


def active_deploy_builds() -> list:
    return [build for build in deploy_builds() if enum_name(build.status) in ACTIVE_BUILD_STATUSES]


def parallel_limit() -> int:
    return max(int(os.environ.get("MAX_PARALLEL_DEPLOYMENTS", "0") or 0), 0)


def _age_seconds(stamp: str) -> float:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds()


def lease_active(lease: dict) -> bool:
    """A lease holds while its build runs. Without a build yet (being started),
    it holds for LEASE_GRACE_SECONDS."""
    build_id = lease.get("build_id", "")
    if not build_id:
        return _age_seconds(lease.get("taken_at", "1970-01-01T00:00:00Z")) < LEASE_GRACE_SECONDS
    try:
        return enum_name(find_build("", build_id).status) in ACTIVE_BUILD_STATUSES
    except NotFound:
        return False


def task_lease_blob(task: str):
    return bundle_bucket().blob(f"locks/task-{task}.json")


def acquire_task_lease(task: str, request_id: str) -> bool:
    blob = task_lease_blob(task)
    lease = json.dumps({"task": task, "request_id": request_id, "build_id": "", "taken_at": now_utc()}).encode()
    try:
        blob.upload_from_string(lease, content_type="application/json", if_generation_match=0)
        return True
    except PreconditionFailed:
        pass
    try:
        blob.reload()
        current = json.loads(blob.download_as_bytes())
    except NotFound:
        return acquire_task_lease(task, request_id)
    if current.get("request_id") == request_id:
        return True
    if lease_active(current):
        return False
    try:
        # The holder finished: take over, unless someone else just did.
        blob.upload_from_string(lease, content_type="application/json", if_generation_match=blob.generation)
        return True
    except PreconditionFailed:
        return False


def task_busy(task: str) -> bool:
    """True when another request holds the task's lease (read only)."""
    blob = task_lease_blob(task)
    try:
        return lease_active(json.loads(blob.download_as_bytes()))
    except NotFound:
        return False


def record_lease_build(task: str, request_id: str, build_id: str) -> None:
    if not task:
        return
    blob = task_lease_blob(task)
    try:
        blob.reload()
        current = json.loads(blob.download_as_bytes())
        if current.get("request_id") == request_id:
            current["build_id"] = build_id
            blob.upload_from_string(json.dumps(current).encode(), content_type="application/json",
                                    if_generation_match=blob.generation)
    except (NotFound, PreconditionFailed):
        app.logger.warning("lease of %s was not updated with build %s", task, build_id)


def release_task_lease(task: str, request_id: str) -> None:
    blob = task_lease_blob(task)
    try:
        blob.reload()
        if json.loads(blob.download_as_bytes()).get("request_id") == request_id:
            blob.delete(if_generation_match=blob.generation)
    except (NotFound, PreconditionFailed):
        pass


def start_blocker(task: str, request_id: str) -> tuple[str, str]:
    """("", "") when the request may start now (the task lease is then held),
    else (code, reason): TASK_BUSY or LIMIT."""
    if not acquire_task_lease(task, request_id):
        return "TASK_BUSY", f"task {task} has a deployment in progress"
    limit = parallel_limit()
    if limit:
        running = len(active_deploy_builds())
        if running >= limit:
            release_task_lease(task, request_id)
            return "LIMIT", f"{running} deployment(s) running (MAX_PARALLEL_DEPLOYMENTS={limit})"
    return "", ""


def queue_blobs() -> list:
    return sorted(bundle_bucket().list_blobs(prefix="queue/"), key=lambda blob: blob.name)


def task_queued(task: str) -> bool:
    """A request of this task is waiting in the queue (it would run first)."""
    for blob in queue_blobs():
        try:
            if json.loads(blob.download_as_bytes()).get("task") == task:
                return True
        except NotFound:
            continue
    return False


def queue_position(request_id: str) -> int:
    names = [blob.name for blob in queue_blobs()]
    return next((index + 1 for index, name in enumerate(names) if name.endswith(f"-{request_id}.json")), 0)


def enqueue(payload: dict, request_uri: str, bundle_prefix: str, reason: str, stamp: str = "") -> int:
    """stamp = the queue place (oldest first). A request that replaces queued
    ones of its task takes the place of the oldest of them."""
    request_id = payload["request_id"]
    stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    entry = {"request_id": request_id, "task": task_of(payload), "action": payload["action"],
             "document_version": payload.get("document_version", 0),
             "request_uri": request_uri, "bundle_prefix": bundle_prefix, "reason": reason, "queued_at": now_utc()}
    bundle_bucket().blob(f"queue/{stamp}-{request_id}.json").upload_from_string(
        json.dumps(entry, indent=2).encode(), content_type="application/json", if_generation_match=0)
    return queue_position(request_id)


def coalesce_queued(payload: dict) -> tuple[str, list[str]]:
    """An UPDATE replaces the UPDATEs of its task still waiting in the queue.

    A task document is the whole wanted state, so only the newest one has to run:
    5 quick changes of one task become 1 deployment instead of 5 in a row. The
    replaced requests end as SUPERSEDED (never started, nothing changed). The
    portal builds every change from the applied document, so two quick changes
    usually carry the same document_version: the later one replaces the earlier.
    A queued document with a higher version (the new one is stale) is kept, and
    CREATE and other actions always run.
    Returns the queue place of the oldest replaced request and their IDs."""
    if payload["action"] != "UPDATE" or os.environ.get("COALESCE_QUEUED_UPDATES", "true") != "true":
        return "", []
    task, version = task_of(payload), payload.get("document_version", 0)
    bucket, stamp, replaced = bundle_bucket(), "", []
    for blob in queue_blobs():
        try:
            entry = json.loads(blob.download_as_bytes())
        except NotFound:
            continue
        if entry.get("task") != task or entry.get("action") != "UPDATE":
            continue
        _, prefix = parse_gs_uri(entry["bundle_prefix"])
        queued_version = entry.get("document_version")
        if queued_version is None:
            queued_version = json.loads(bucket.blob(f"{prefix}/approved-request.json").download_as_bytes()).get(
                "document_version", 0)
        if queued_version > version:
            continue
        try:
            # Whoever deletes the entry owns the request (drain_queue starts it, this replaces it).
            blob.delete(if_generation_match=blob.generation)
        except (NotFound, PreconditionFailed):
            continue
        bucket.blob(f"{prefix}/dispatch.json").upload_from_string(json.dumps({
            "request_id": entry["request_id"], "status": "SUPERSEDED", "superseded_by": payload["request_id"],
            "superseded_at": now_utc(),
        }).encode(), content_type="application/json")
        stamp = stamp or blob.name[len("queue/"):].split("-", 1)[0]
        replaced.append(entry["request_id"])
    if replaced:
        app.logger.info("request %s replaces queued %s of task %s", payload["request_id"], replaced, task)
    return stamp, replaced


def dispatch_deploy(payload: dict, request_uri: str, bundle_prefix: str) -> dict:
    """Start the build of a request now, or queue it (status WAITING)."""
    request_id, task = payload["request_id"], task_of(payload)
    bucket_name, prefix = parse_gs_uri(bundle_prefix)
    lock = storage.Client().bucket(bucket_name).blob(f"{prefix}/dispatch.json")
    if lock.exists():
        previous = json.loads(lock.download_as_bytes())
        if previous.get("operation"):
            return {"status": "ACCEPTED", "operation": previous["operation"], "duplicate": True}
        if previous.get("status") == "WAITING":
            return {"status": "WAITING", "reason": previous.get("reason", ""), "duplicate": True,
                    "queue_position": queue_position(request_id)}
        if previous.get("status") == "SUPERSEDED":
            return {"status": "SUPERSEDED", "superseded_by": previous.get("superseded_by", ""), "duplicate": True}
        raise ValueError("this approved request is already being dispatched")

    # Requests queued earlier go first.
    if queue_blobs():
        drain_queue()
    code, reason = ("QUEUE", "earlier requests are waiting") if queue_blobs() else start_blocker(task, request_id)
    if code:
        waiting = {"request_id": request_id, "status": "WAITING", "reason": reason}
        try:
            lock.upload_from_string(json.dumps(waiting).encode(), content_type="application/json", if_generation_match=0)
        except PreconditionFailed:
            return dispatch_deploy(payload, request_uri, bundle_prefix)
        stamp, replaced = coalesce_queued(payload)
        if replaced:
            lock.upload_from_string(json.dumps({**waiting, "supersedes": replaced}).encode(),
                                    content_type="application/json")
        position = enqueue(payload, request_uri, bundle_prefix, reason, stamp=stamp)
        result = {"status": "WAITING", "reason": reason, "duplicate": False, "queue_position": position}
        return {**result, "supersedes": replaced} if replaced else result
    try:
        operation, duplicate = start_build_once(payload, request_uri, bundle_prefix)
    except Exception:
        release_task_lease(task, request_id)
        raise
    return {"status": "ACCEPTED", "operation": operation, "duplicate": duplicate}


def apply_queued_runtime_update(payload: dict, raw: bytes, prefix: str) -> bool:
    """A queued UPDATE that, now that the task's earlier deployment has finished,
    only changes running flags / schedule is applied directly instead of a build.

    Example (T30, 2026-12-07): "시작" pressed while a size change was deploying
    waited for the queue and then ran a whole build (minutes with no Pod and
    "unconditional drop overload" on the URL). Now it scales at once when the
    earlier deployment ends. Returns True when applied."""
    if payload.get("action") != "UPDATE" or os.environ.get("DIRECT_RUNTIME_UPDATES", "true") != "true":
        return False
    applied = load_applied_request(task_of(payload))
    if applied is None or lifecycle_status(applied) != "ACTIVE" or not only_runtime_changes(payload, applied):
        return False
    try:
        result = apply_runtime_update(payload, raw, applied.get("source"))
    except Exception:
        app.logger.exception("queued request %s: direct update failed; starting a build", payload["request_id"])
        return False
    # The bundle prefix answers GET /requests/<id> the same way as the direct record.
    bucket = bundle_bucket()
    bucket.blob(f"{prefix}/result.json").upload_from_string(
        json.dumps(result, indent=2, ensure_ascii=False).encode(), content_type="application/json")
    bucket.blob(f"{prefix}/dispatch.json").upload_from_string(json.dumps({
        "request_id": payload["request_id"], "status": "APPLIED", "mode": "direct", "applied_at": result["applied_at"],
    }).encode(), content_type="application/json")
    return True


def drain_queue(max_starts: int = 20) -> list[dict]:
    """Start queued requests, oldest first. A task's requests keep their order."""
    started, held_tasks = [], set()
    bucket = bundle_bucket()
    for blob in queue_blobs():
        if len(started) >= max_starts:
            break
        try:
            entry = json.loads(blob.download_as_bytes())
        except NotFound:
            continue
        task, request_id = entry["task"], entry["request_id"]
        if task in held_tasks:
            continue
        code, _ = start_blocker(task, request_id)
        if code == "LIMIT":
            break
        if code:
            held_tasks.add(task)
            continue
        try:
            # Whoever deletes the entry starts the request.
            blob.delete(if_generation_match=blob.generation)
        except (NotFound, PreconditionFailed):
            release_task_lease(task, request_id)
            continue
        _, prefix = parse_gs_uri(entry["bundle_prefix"])
        try:
            raw = bucket.blob(f"{prefix}/approved-request.json").download_as_bytes()
            payload = json.loads(raw)
            if apply_queued_runtime_update(payload, raw, prefix):
                release_task_lease(task, request_id)
                started.append({"request_id": request_id, "task": task, "mode": "direct"})
                continue
            operation, _ = start_build_once(payload, entry["request_uri"], entry["bundle_prefix"], waiting=True)
            started.append({"request_id": request_id, "task": task, "operation": operation})
        except Exception as error:
            app.logger.exception("queued request %s could not be started", request_id)
            release_task_lease(task, request_id)
            bucket.blob(f"{prefix}/dispatch.json").upload_from_string(json.dumps({
                "request_id": request_id, "status": "FAILED", "error": f"{type(error).__name__}: {error}"[:1000],
            }).encode(), content_type="application/json")
    return started


def drain_queue_quietly() -> None:
    try:
        if next(iter(bundle_bucket().list_blobs(prefix="queue/", max_results=1)), None) is not None:
            drain_queue()
    except Exception:
        app.logger.warning("queue drain failed", exc_info=True)


def queue_view() -> dict:
    entries = []
    for index, blob in enumerate(queue_blobs()):
        entry = json.loads(blob.download_as_bytes())
        entries.append({"position": index + 1, **{key: entry.get(key, "") for key in
                                                    ("request_id", "task", "action", "reason", "queued_at")}})
    active = active_deploy_builds()
    return {"limit": parallel_limit(), "running": [
        {"build_id": build.id, "status": enum_name(build.status),
         "task": next((tag[5:] for tag in build.tags if tag.startswith("task-")), "")} for build in active],
        "waiting": entries}


# ------------------------------------------------------------------ preflight (CREATE / UPDATE)
# Problems a build would only find after minutes, checked before anything starts.
# A definite problem rejects the request (400). A check this service has no
# permission for becomes a warning in the response.
DOCKER_HOST_RE = re.compile(r"^([a-z0-9-]+)-docker\.pkg\.dev/([^/]+)/([^/]+)/(.+?)(?:@(sha256:[0-9a-f]{64})|:([\w][\w.-]{0,127}))?$")
READER_ROLES = ("roles/artifactregistry.reader", "roles/artifactregistry.writer",
                "roles/artifactregistry.repoAdmin", "roles/artifactregistry.admin", "roles/owner", "roles/editor",
                "roles/viewer")


def _iam_has_member(policy: dict, member: str, roles: tuple[str, ...]) -> bool:
    return any(binding.get("role") in roles and member in binding.get("members", [])
               for binding in policy.get("bindings", []))


def check_project(session, payload: dict, errors: list, warnings: list) -> None:
    project = payload["project"]
    project_id = project["project_id"]
    response = session.get(f"https://cloudresourcemanager.googleapis.com/v3/projects/{project_id}", timeout=15)
    creating = project["manage"] and project.get("create_project", False)
    if creating:
        # A project ID is global. 403 says nothing (no access, or it does not exist).
        if response.status_code == 200:
            errors.append(f"project {project_id} already exists; use create_project=false to manage it")
        return
    if response.status_code == 404:
        errors.append(f"project {project_id} does not exist")
    elif response.status_code != 200:
        warnings.append(f"project {project_id}: existence not confirmed (HTTP {response.status_code}, "
                        "Provisioner needs resourcemanager.projects.get)")


def check_group(session, payload: dict, errors: list, warnings: list) -> None:
    identity = payload["identity"]
    email = identity["group_email"]
    response = session.get("https://cloudidentity.googleapis.com/v1/groups:lookup",
                           params={"groupKey.id": email}, timeout=15)
    if identity["manage_group"] and not identity.get("group_resource_name"):
        if response.status_code == 200:
            errors.append(f"group {email} already exists ({response.json().get('name', '')}); "
                          "set identity.group_resource_name to adopt it")
        return
    if response.status_code not in (200,):
        warnings.append(f"group {email}: existence not confirmed (HTTP {response.status_code})")


def check_image(session, image: str, errors: list, warnings: list) -> None:
    match = DOCKER_HOST_RE.fullmatch(image)
    if not match:
        return
    location, project, repository, path, digest, tag = match.groups()
    reference = digest or tag or "latest"
    response = session.head(
        f"https://{location}-docker.pkg.dev/v2/{project}/{repository}/{path}/manifests/{reference}",
        headers={"Accept": ", ".join((
            "application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
            "application/vnd.docker.distribution.manifest.list.v2+json",
            "application/vnd.docker.distribution.manifest.v2+json"))}, timeout=15)
    if response.status_code == 404:
        errors.append(f"image {image} was not found")
        return
    if response.status_code != 200:
        warnings.append(f"image {image}: not readable by the Provisioner (HTTP {response.status_code}, "
                        "grant roles/artifactregistry.reader; infra guide 5-7)")
        return
    node_account = os.environ.get("GKE_NODE_SERVICE_ACCOUNT", "")
    if not node_account:
        return
    member = f"serviceAccount:{node_account}"
    readable = []
    for url, method in (
        (f"https://artifactregistry.googleapis.com/v1/projects/{project}/locations/{location}/repositories/{repository}:getIamPolicy", "get"),
        (f"https://cloudresourcemanager.googleapis.com/v1/projects/{project}:getIamPolicy", "post"),
    ):
        policy = session.get(url, timeout=15) if method == "get" else session.post(url, json={}, timeout=15)
        if policy.status_code == 200:
            readable.append(True)
            if _iam_has_member(policy.json(), member, READER_ROLES):
                return
    if readable:
        warnings.append(f"image {image}: GKE nodes ({node_account}) have no reader role on {project}/{repository} "
                        "(may come from a folder or group; else the Pod cannot pull: infra guide 5-7)")


def check_disk(session, zone: str, disk: str, errors: list, warnings: list) -> None:
    project = os.environ["SBX_GKE_PROJECT"]
    response = session.get(f"https://compute.googleapis.com/compute/v1/projects/{project}/zones/{zone}/disks/{disk}",
                           timeout=15)
    if response.status_code == 404:
        errors.append(f"disk {disk} was not found in {project}/{zone}")
        return
    if response.status_code != 200:
        warnings.append(f"disk {disk}: not checked (HTTP {response.status_code})")
        return
    body = response.json()
    users = [user.rsplit("/", 1)[-1] for user in body.get("users", [])]
    if users:
        errors.append(f"disk {disk} is attached to {', '.join(users)}; stop and detach it first")
    if body.get("status", "READY") != "READY":
        errors.append(f"disk {disk} is {body.get('status')}, not READY")


def existing_disks(document: dict | None) -> dict[str, str]:
    """existing_disk -> zone of every Pod (or the VM) of a task document."""
    if document is None:
        return {}
    workload = document["workload"]
    storages = [workload["storage"]] if compute_of(workload) == "vm" else [pod["storage"] for pod in pods_of(workload)]
    return {item["existing_disk"]: item["zone"] for item in storages if item.get("existing_disk")}


def preflight(payload: dict, applied: dict | None) -> list[str]:
    """Checks of CREATE (project, group, images, disks) and of what an UPDATE adds
    (new images, new disks). Raises ValueError on definite problems; returns warnings."""
    if os.environ.get("PREFLIGHT_CHECKS", "true") != "true":
        return []
    errors, warnings = [], []
    session = google_session()
    checks = []
    if payload["action"] == "CREATE":
        checks += [lambda: check_project(session, payload, errors, warnings),
                   lambda: check_group(session, payload, errors, warnings)]
    old_images = {item["image"] for item in all_containers(applied["workload"])} if applied else set()
    for image in sorted({item["image"] for item in all_containers(payload["workload"])} - old_images):
        checks.append(lambda image=image: check_image(session, image, errors, warnings))
    old_disks = existing_disks(applied)
    for disk, zone in sorted(existing_disks(payload).items()):
        if disk not in old_disks:
            checks.append(lambda disk=disk, zone=zone: check_disk(session, zone, disk, errors, warnings))
    for check in checks:
        try:
            check()
        except Exception as error:
            warnings.append(f"preflight check skipped: {type(error).__name__}: {error}"[:300])
    if errors:
        raise ValueError("preflight failed: " + "; ".join(errors))
    return warnings


# ------------------------------------------------------------------ deploy one task document
def deploy_document(payload: dict, raw: bytes, request_uri: str, applied: dict | None, full: bool = False) -> dict:
    """CREATE / UPDATE (and the documents RETRY and UPGRADE make): direct apply
    of running/schedule changes, else bundles + build (now or queued)."""
    validate_against_applied(payload, applied)
    task = payload["task"]["name"]
    if applied is not None and lifecycle_status(applied) == "DELETED":
        raise ValueError(f"task {task} was deleted; its name cannot be used again without manual cleanup")
    warnings = preflight(payload, applied)
    if (applied is not None and payload["action"] == "UPDATE"
            and lifecycle_status(applied) == "ACTIVE"
            and os.environ.get("DIRECT_RUNTIME_UPDATES", "true") == "true"
            and only_runtime_changes(payload, applied) and not task_busy(task)):
        try:
            result = apply_runtime_update(payload, raw, applied.get("source"))
            return {**result, **({"warnings": warnings} if warnings else {})}
        except Exception:
            # No route or permission to the cluster: the build can still do it.
            app.logger.exception("direct update failed; falling back to a build")
    # An archived task is restored by a build: the runner adds its ALB routes back.
    compare = applied if not full and skip_unchanged_allowed(payload, applied) else None
    bundle_prefix, manifest = assemble_bundles(payload, raw, applied=compare)
    dispatched = dispatch_deploy(payload, request_uri, bundle_prefix)
    return {
        "request_id": payload["request_id"], "bundle_prefix": bundle_prefix,
        "bundle_count": len(manifest["bundles"]), "stages": list(manifest["bundles"]),
        "skipped_stages": manifest.get("skipped_stages", []),
        **dispatched, **({"warnings": warnings} if warnings else {}),
    }


# ------------------------------------------------------------------ ARCHIVE / DELETE
def lifecycle_status(document: dict) -> str:
    return document.get("lifecycle", {}).get("status", "ACTIVE")


def run_lifecycle(payload: dict, raw: bytes) -> dict:
    """ARCHIVE / DELETE: a build in the runner image (task_lifecycle.py), queued
    like a deployment so it never runs beside one of the same task."""
    task, action = payload["task"], payload["action"]
    prefix = f"requests/{payload['request_id']}/lifecycle"
    bucket = bundle_bucket()
    if bucket.blob(f"{prefix}/dispatch.json").exists():
        # The same request again: report what it became, do not check the state twice.
        return {"request_id": payload["request_id"], "task": task, "action": action,
                **dispatch_deploy(payload, "", f"gs://{bucket.name}/{prefix}")}
    applied = load_applied_request(task)
    if applied is None:
        raise ValueError(f"no applied state for task {task}")
    state = lifecycle_status(applied)
    if state == "DELETED" or (action == "ARCHIVE" and state == "ARCHIVED"):
        raise ValueError(f"task {task} is already {state}")
    upload_immutable(bucket.blob(f"{prefix}/approved-request.json"), raw, "application/json")
    upload_immutable(bucket.blob(f"{prefix}/task-document.json"),
                     json.dumps(applied, indent=2, ensure_ascii=False).encode(), "application/json")
    return {"request_id": payload["request_id"], "task": task, "action": action,
            **dispatch_deploy(payload, "", f"gs://{bucket.name}/{prefix}")}


def start_lifecycle_build(payload: dict, bundle_prefix: str):
    project, region = os.environ["SBX_GKE_PROJECT"], os.environ["GCP_REGION"]
    task = payload["task"]
    _, prefix = parse_gs_uri(bundle_prefix)
    document = json.loads(bundle_bucket().blob(f"{prefix}/task-document.json").download_as_bytes())
    last_stage = enabled_stages(document)[-1]
    tf_manager = f"{os.environ.get('TF_MANAGER_SA', 'tf-manager')}@{project}.iam.gserviceaccount.com"
    release_id = os.environ.get("PLATFORM_RELEASE_ID") or document["source"]["release_id"]
    build = cloudbuild_v1.Build({
        "steps": [{
            "id": payload["action"].lower(),
            "name": f"{os.environ['RUNNER_IMAGE_REPO']}:{release_id}",
            "entrypoint": "python3",
            "args": ["/opt/sandbox/task_lifecycle.py", payload["action"].lower(), f"{bundle_prefix}/approved-request.json"],
            "env": [
                f"SBX_GKE_PROJECT={project}", f"GCP_REGION={region}",
                f"BUNDLE_BUCKET={os.environ['BUNDLE_BUCKET']}",
                f"SHARED_URL_MAP_NAME={os.environ['SHARED_URL_MAP_NAME']}",
                f"GKE_ENDPOINT_MODE={os.environ.get('GKE_ENDPOINT_MODE', 'dns')}",
                f"LAST_DEPLOYMENT=projects/{project}/locations/{region}/deployments/{deployment_name(document, last_stage)}",
                f"VM_NAME={gpu_vm_name(task) if compute_of(document['workload']) == 'vm' else ''}",
                "KUBECONFIG=/workspace/kubeconfig",
            ],
        }],
        "options": {"logging": "CLOUD_LOGGING_ONLY", "pool": {"name": os.environ["WORKER_POOL"]}},
        "service_account": f"projects/{project}/serviceAccounts/{tf_manager}",
        "timeout": "3600s",
        "tags": deploy_tags(task, payload["request_id"]),
    })
    return cloudbuild_client().create_build(request=cloudbuild_v1.CreateBuildRequest(
        parent=f"projects/{project}/locations/{region}", project_id=project, build=build))


# ------------------------------------------------------------------ RETRY
def run_retry(payload: dict) -> dict:
    """Run a FAILED request again: the same document under the new request ID."""
    original_id = payload["retry_of"]
    status, _ = request_status(original_id)
    if status.get("status") != "FAILED":
        raise ValueError(f"{original_id} is {status.get('status')}; only a FAILED request can be retried")
    prefix, _ = find_dispatch(original_id)
    original = json.loads(bundle_bucket().blob(f"{prefix}/approved-request.json").download_as_bytes())
    if original["action"] not in ("CREATE", "UPDATE", *LIFECYCLE_ACTIONS):
        raise ValueError(f"{original['action']} requests are not retried; submit them again")
    again = copy.deepcopy(original)
    again["request_id"] = payload["request_id"]
    again["approval"] = payload["approval"]
    if payload.get("requested_by"):
        again["requested_by"] = payload["requested_by"]
    raw = json.dumps(again, indent=2, ensure_ascii=False).encode("utf-8")
    if again["action"] in LIFECYCLE_ACTIONS:
        result = run_lifecycle(again, raw)
    else:
        result = deploy_document(again, raw, "", load_applied_request(again["task"]["name"]), full=True)
    return {**result, "retry_of": original_id, "action": again["action"]}


# ------------------------------------------------------------------ UPGRADE
def selected_documents(payload: dict) -> tuple[list[dict], list[dict]]:
    """Applied task documents chosen by tasks or selector, and results for the missing ones."""
    if ("tasks" in payload) == ("selector" in payload):
        raise ValueError("give exactly one of tasks and selector")
    if "selector" in payload:
        selector = payload["selector"]
        if ("area" in selector) == ("all" in selector):
            raise ValueError("selector needs exactly one of area and all")
        documents = [document for document in list_applied_requests()
                     if "all" in selector or document["workload"]["area"] == selector["area"]]
        return sorted(documents, key=lambda item: item["task"]["name"]), []
    documents, missing = [], []
    for task in payload["tasks"]:
        document = load_applied_request(task)
        if document is None:
            missing.append({"task": task, "result": "FAILED", "error": "no applied state for this task"})
        else:
            documents.append(document)
    return documents, missing


def run_upgrade(payload: dict, raw: bytes) -> dict:
    """Apply every selected task again with the release this Provisioner runs.
    Each task becomes its own UPDATE request <request_id>-U<n>, queued."""
    latest = platform_release_source()
    documents, results = selected_documents(payload)
    for index, document in enumerate(documents, start=1):
        task = document["task"]["name"]
        current = document.get("source", {}).get("release_id", "")
        if lifecycle_status(document) != "ACTIVE":
            results.append({"task": task, "result": f"SKIPPED_{lifecycle_status(document)}"})
            continue
        if current == latest["release_id"] and not payload.get("force", False):
            results.append({"task": task, "result": "UNCHANGED", "release_id": current})
            continue
        child_id = f"{payload['request_id']}-U{index:03d}"
        if not REQUEST_RE.fullmatch(child_id):
            raise ValueError("request_id is too long for UPGRADE (needs 5 more characters)")
        child = copy.deepcopy(document)
        child.pop("lifecycle", None)
        child.update(request_id=child_id, action="UPDATE", approval=payload["approval"], source=latest,
                     document_version=document.get("document_version", 0) + 1)
        if payload.get("requested_by"):
            child["requested_by"] = payload["requested_by"]
        try:
            errors = sorted(VALIDATOR.iter_errors(child), key=lambda error: list(error.path))
            if errors:
                raise ValueError(f"schema: {errors[0].message}")
            validate_semantics(child)
            child_raw = json.dumps(child, indent=2, ensure_ascii=False).encode("utf-8")
            bundle_prefix, _ = assemble_bundles(child, child_raw)
            dispatched = dispatch_deploy(child, "", bundle_prefix)
            results.append({"task": task, "result": dispatched["status"], "request_id": child_id,
                            "from_release": current, "to_release": latest["release_id"]})
        except Exception as error:
            app.logger.exception("upgrade of %s failed", task)
            results.append({"task": task, "result": "FAILED", "error": f"{type(error).__name__}: {error}"[:500]})
    failed = sum(1 for item in results if item["result"] == "FAILED")
    result = {
        "request_id": payload["request_id"], "action": "UPGRADE", "release_id": latest["release_id"],
        # DISPATCHED: every task request was handed over (started or WAITING); each one finishes on its own.
        "status": "DISPATCHED" if not failed else ("PARTIAL" if failed < len(results) else "FAILED"),
        "applied_at": now_utc(), "tasks": sorted(results, key=lambda item: item["task"]),
        "note": "each task is its own request (request_id of the task); poll GET /requests/<that id>",
    }
    record_direct_result(payload["request_id"], "upgrade", raw, result)
    return result


# ------------------------------------------------------------------ ALB check
def backend_name(task: str, container: str, pod: str = "") -> str:
    """Same rule as the runner (reconcile_postdeploy.backend_name)."""
    middle = f"{pod}-{container}" if pod else container
    return f"bes-sbx-{task}-{middle}"[:63].rstrip("-")


def routed_service(url_map: dict, host: str, base_path: str) -> str:
    """Backend service URL the URL map sends https://<host><base_path> to, or ""."""
    rule = next((item for item in url_map.get("hostRules", []) if host in item.get("hosts", [])), None)
    if rule is None:
        return ""
    matcher = next((item for item in url_map.get("pathMatchers", []) if item["name"] == rule["pathMatcher"]), {})
    if base_path == "/":
        return "" if matcher.get("pathRules") else matcher.get("defaultService", "")
    paths = {base_path.rstrip("/"), base_path + "*"}
    return next((item.get("service", "") for item in matcher.get("pathRules", []) if paths & set(item.get("paths", []))), "")


def backend_health(session, project: str, region: str, name: str) -> dict:
    base = f"https://compute.googleapis.com/compute/v1/projects/{project}/regions/{region}/backendServices/{name}"
    response = session.get(base, timeout=15)
    if response.status_code == 404:
        return {"exists": False, "healthy": 0, "endpoints": 0}
    response.raise_for_status()
    healthy = endpoints = 0
    for backend in response.json().get("backends", []):
        health = session.post(f"{base}/getHealth", json={"group": backend["group"]}, timeout=15)
        health.raise_for_status()
        for item in health.json().get("healthStatus", []):
            endpoints += 1
            healthy += item.get("healthState") == "HEALTHY"
    return {"exists": True, "healthy": healthy, "endpoints": endpoints}


def alb_check(task: str = "") -> dict:
    """Task documents against the shared URL map: route, backend and NEG health
    of every container, and routes to sbx backends no task document claims."""
    project, region = os.environ["SBX_GKE_PROJECT"], os.environ["GCP_REGION"]
    session = google_session()
    response = session.get(f"https://compute.googleapis.com/compute/v1/projects/{project}/regions/{region}/"
                           f"urlMaps/{os.environ['SHARED_URL_MAP_NAME']}", timeout=15)
    response.raise_for_status()
    url_map = response.json()
    documents = [load_applied_request(task)] if task else list_applied_requests()
    if task and documents[0] is None:
        raise ValueError(f"no applied state for task {task}")
    items, expected = [], set()
    for document in documents:
        name, workload = document["task"]["name"], document["workload"]
        state = lifecycle_status(document)
        if compute_of(workload) == "vm" or state == "DELETED":
            continue
        for pod in pods_of(workload):
            for container in pod["containers"]:
                backend = backend_name(name, container["name"], pod["name"])
                expected.add(backend)
                service = routed_service(url_map, container["host"], container["base_path"])
                if state == "ARCHIVED":
                    route = "ARCHIVED_OK" if not service else "ARCHIVED_STILL_ROUTED"
                elif not service:
                    route = "MISSING"
                else:
                    route = "OK" if service.rsplit("/", 1)[-1] == backend else "WRONG_BACKEND"
                item = {"task": name, "pod": pod["name"], "container": container["name"],
                        "url": f"https://{container['host']}{container['base_path']}", "lifecycle": state,
                        "running": pod["running"], "backend": backend, "route": route,
                        "routed_to": service.rsplit("/", 1)[-1] if service else ""}
                if state == "ACTIVE":
                    try:
                        item.update(backend_health(session, project, region, backend))
                    except Exception as error:
                        item["health_error"] = f"{type(error).__name__}: {error}"[:200]
                    if not item.get("exists", True):
                        item["result"] = "BACKEND_MISSING"
                    elif route != "OK":
                        item["result"] = route
                    elif pod["running"] and item.get("healthy", 0) == 0 and "health_error" not in item:
                        item["result"] = "UNHEALTHY"
                    else:
                        item["result"] = "OK"
                else:
                    item["result"] = "OK" if route == "ARCHIVED_OK" else route
                items.append(item)
    orphans = []
    if not task:
        for matcher in url_map.get("pathMatchers", []):
            routes = [("(default)", matcher.get("defaultService", ""))] + [
                (",".join(rule.get("paths", [])), rule.get("service", "")) for rule in matcher.get("pathRules", [])]
            for paths, service in routes:
                backend = service.rsplit("/", 1)[-1]
                if backend.startswith("bes-sbx-") and backend not in expected:
                    orphans.append({"path_matcher": matcher["name"], "paths": paths, "backend": backend})
    problems = sum(1 for item in items if item["result"] != "OK") + len(orphans)
    return {"url_map": os.environ["SHARED_URL_MAP_NAME"], "checked_at": now_utc(),
            "status": "OK" if not problems else "PROBLEMS", "problems": problems, "items": items, "orphans": orphans}


# ------------------------------------------------------------------ drift check
def start_drift_check(tasks: list[str] | None = None, all_stages: bool = False) -> dict:
    """Infrastructure Manager previews of the applied task documents, in a build
    (drift_check.py). The report lands in drift/<id>/report.json and drift/latest.json."""
    limit = parallel_limit()
    if limit and len(active_deploy_builds()) >= limit:
        raise ValueError("deployments are running (MAX_PARALLEL_DEPLOYMENTS); run the drift check later")
    project, region = os.environ["SBX_GKE_PROJECT"], os.environ["GCP_REGION"]
    drift_id = "drift-" + datetime.now(timezone.utc).strftime("%Y%m%dt%H%M%S")
    documents = list_applied_requests() if not tasks else [load_applied_request(task) for task in tasks]
    items = []
    for document in documents:
        if document is None or lifecycle_status(document) != "ACTIVE":
            continue
        task = document["task"]["name"]
        stages = enabled_stages(document) if all_stages else enabled_stages(document)[-1:]
        raw = json.dumps(document, indent=2, ensure_ascii=False).encode("utf-8")
        _, manifest = assemble_bundles(document, raw, prefix=f"drift/{drift_id}/{task}", stages=stages)
        for stage in stages:
            items.append({"task": task, "stage": STAGES[stage][1], "provider_source": provider_source_flag(stage).strip(),
                          "deployment": f"projects/{project}/locations/{region}/deployments/{deployment_name(document, stage)}",
                          "bundle": manifest["bundles"][stage]["uri"]})
    if not items:
        raise ValueError("no active task to check")
    bucket = bundle_bucket()
    manifest_uri = f"gs://{bucket.name}/drift/{drift_id}/manifest.json"
    bucket.blob(f"drift/{drift_id}/manifest.json").upload_from_string(
        json.dumps({"drift_id": drift_id, "items": items}, indent=2).encode(), content_type="application/json")
    tf_manager = f"{os.environ.get('TF_MANAGER_SA', 'tf-manager')}@{project}.iam.gserviceaccount.com"
    release_id = os.environ.get("PLATFORM_RELEASE_ID", "latest")
    build = cloudbuild_v1.Build({
        "steps": [{
            "id": "drift", "name": f"{os.environ['RUNNER_IMAGE_REPO']}:{release_id}", "entrypoint": "python3",
            "args": ["/opt/sandbox/drift_check.py", manifest_uri],
            "env": [f"SBX_GKE_PROJECT={project}", f"GCP_REGION={region}", f"BUNDLE_BUCKET={bucket.name}",
                    f"WORKER_POOL={os.environ['WORKER_POOL']}", f"TF_MANAGER={tf_manager}",
                    f"TF_VERSION_CONSTRAINT={os.environ.get('TF_VERSION_CONSTRAINT', '1.5.7')}"],
        }],
        "options": {"logging": "CLOUD_LOGGING_ONLY", "pool": {"name": os.environ["WORKER_POOL"]}},
        "service_account": f"projects/{project}/serviceAccounts/{tf_manager}",
        "timeout": "7200s", "tags": [DEPLOY_TAG, "sandbox-drift", drift_id],
    })
    started = cloudbuild_client().create_build(request=cloudbuild_v1.CreateBuildRequest(
        parent=f"projects/{project}/locations/{region}", project_id=project, build=build))
    return {"drift_id": drift_id, "status": "ACCEPTED", "operation": started.operation.name,
            "items": len(items), "report_path": f"/drift/{drift_id}"}


def drift_report(drift_id: str = "latest") -> dict | None:
    name = "drift/latest.json" if drift_id == "latest" else f"drift/{drift_id}/report.json"
    blob = bundle_bucket().get_blob(name)
    return json.loads(blob.download_as_bytes()) if blob is not None else None


# ------------------------------------------------------------------ completion notice
def publish_event(event: dict) -> None:
    """One message on NOTIFY_TOPIC (projects/<p>/topics/<t>, or a topic name in
    the platform project). Attributes allow subscription filters."""
    topic = os.environ.get("NOTIFY_TOPIC", "")
    if not topic:
        return
    if "/" not in topic:
        topic = f"projects/{os.environ['SBX_GKE_PROJECT']}/topics/{topic}"
    message = {
        "data": base64.b64encode(json.dumps(event, ensure_ascii=False).encode()).decode(),
        "attributes": {key: str(event.get(key, "")) for key in ("request_id", "action", "status", "task")},
    }
    response = google_session().post(f"https://pubsub.googleapis.com/v1/{topic}:publish",
                                     json={"messages": [message]}, timeout=15)
    response.raise_for_status()


def notify_once(prefix: str, result: dict) -> None:
    """Announce a finished request once (marker <prefix>/notified.json)."""
    if not os.environ.get("NOTIFY_TOPIC") or result.get("status") not in TERMINAL_STATUSES:
        return
    marker = bundle_bucket().blob(f"{prefix}/notified.json")
    try:
        marker.upload_from_string(json.dumps({"at": now_utc()}).encode(), content_type="application/json",
                                  if_generation_match=0)
    except PreconditionFailed:
        return
    event = {key: result.get(key) for key in ("request_id", "action", "status", "task", "urls", "error", "warnings")
             if result.get(key) not in (None, "", [])}
    event["notified_at"] = now_utc()
    try:
        publish_event(event)
    except Exception:
        app.logger.exception("notification of %s failed", result.get("request_id"))
        marker.delete()


def tick() -> dict:
    """Housekeeping for a scheduler: start queued requests, announce finished ones."""
    started = drain_queue()
    notified = 0
    if os.environ.get("NOTIFY_TOPIC"):
        for build in deploy_builds(hours=6):
            if enum_name(build.status) in ACTIVE_BUILD_STATUSES:
                continue
            request_id = next((tag.upper() for tag in build.tags if REQUEST_RE.fullmatch(tag.upper())), "")
            if request_id:
                body, _, prefix = _request_status(request_id)
                if prefix and body.get("status") in TERMINAL_STATUSES and \
                        bundle_bucket().get_blob(f"{prefix}/notified.json") is None:
                    notify_once(prefix, body)
                    notified += 1
    return {"started": started, "notified": notified, "queue": len(queue_blobs())}


# ------------------------------------------------------------------ moved blocks (50-workload)
def workload_moves(payload: dict) -> str:
    """moved blocks whose addresses depend on the request: Hub config per port
    (containers mode) and every Pod of pods mode, into module.pod[...]. Static
    ones (single Pod objects) are in 50-workload/main.tf."""
    workload = payload["workload"]
    blocks = []

    def move(source: str, target: str) -> None:
        blocks.append(f"moved {{\n  from = {source}\n  to   = {target}\n}}\n")

    managed = workload.get("hub_config", "MANAGED") == "MANAGED"
    if "pods" not in workload:
        if managed:
            for container in workload["containers"]:
                move(f"kubernetes_config_map.hub_config[{json.dumps(str(container['hub_port']))}]",
                     f'module.pod["_single"].kubernetes_config_map.hub[{json.dumps(container["name"])}]')
        return "\n".join(blocks)
    for pod in pods_of(workload):
        key = json.dumps(pod["name"])
        target = f"module.pod[{key}]"
        if pod["storage"].get("existing_disk"):
            move(f"kubernetes_persistent_volume.pod[{key}]", f"{target}.kubernetes_persistent_volume.data[0]")
        move(f"kubernetes_persistent_volume_claim.pod[{key}]", f"{target}.kubernetes_persistent_volume_claim.data")
        if pip_requirements(pod["packages"]):
            move(f"kubernetes_config_map.pod_pip[{key}]", f"{target}.kubernetes_config_map.pip[0]")
        move(f"kubernetes_deployment.pod[{key}]", f"{target}.kubernetes_deployment.jupyter")
        move(f"kubernetes_service.pod[{key}]", f"{target}.kubernetes_service.jupyter")
        if managed:
            for container in pod["containers"]:
                move(f"kubernetes_config_map.pod_hub_config[{json.dumps(pod['name'] + '/' + container['name'])}]",
                     f"{target}.kubernetes_config_map.hub[{json.dumps(container['name'])}]")
    return "\n".join(blocks)


def write_workload_moves(work: Path, payload: dict) -> None:
    moves = workload_moves(payload)
    if moves:
        (work / "workload-moves.tf").write_text(
            "# Written by the Provisioner for this request: state addresses from before\n"
            "# modules/jupyter-pod. A move whose source is not in the state does nothing.\n\n" + moves,
            encoding="utf-8")


@app.get("/health")
@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/requests/<request_id>")
def get_request(request_id: str):
    """Result for the caller (the portal polls this): status, stages, URLs, failure."""
    if not REQUEST_RE.fullmatch(request_id):
        return jsonify(error="invalid request_id"), 400
    drain_queue_quietly()
    try:
        body, code = request_status(request_id)
    except Exception:
        app.logger.exception("status lookup failed")
        return jsonify(error="internal status error", request_id=request_id), 500
    return jsonify(body), code


def _view(handler, *args):
    try:
        return jsonify(handler(*args)), 200
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except Exception:
        app.logger.exception("lookup failed")
        return jsonify(error="internal lookup error"), 500


@app.get("/tasks")
def get_tasks():
    """Every task that has been applied, from its task document."""
    return _view(lambda: {"tasks": sorted(
        (task_summary(document) for document in list_applied_requests()), key=lambda item: item["task"])})


@app.get("/tasks/<task>")
def get_task(task: str):
    """The current task document. A portal edits this and submits it as UPDATE."""
    if not TASK_RE.fullmatch(task):
        return jsonify(error="invalid task"), 400
    document = load_applied_request(task)
    if document is None:
        return jsonify(error="no applied state for this task", task=task), 404
    body = {"task": task, "document": document, "summary": task_summary(document)}
    repository = task_repository(task)
    if repository:
        body["repository"] = repository
    return jsonify(body), 200


def task_repository(task: str) -> dict | None:
    """tasks/<task>/repository.json (repo_provisioner.py): web address and state."""
    try:
        blob = storage.Client().bucket(os.environ["BUNDLE_BUCKET"]).get_blob(f"tasks/{task}/repository.json")
        return json.loads(blob.download_as_bytes()) if blob is not None else None
    except Exception:
        app.logger.warning("repository record of %s is unreadable", task, exc_info=True)
        return None


@app.get("/tasks/<task>/resources")
def get_task_resources(task: str):
    if not TASK_RE.fullmatch(task):
        return jsonify(error="invalid task"), 400
    document = load_applied_request(task)
    if document is None:
        return jsonify(error="no applied state for this task", task=task), 404
    return _view(task_resources, document)


def platform_image_names() -> set[str]:
    """Images of the platform itself (release pipeline): not for Pods.
    PLATFORM_IMAGE_NAMES, default: the runner (RUNNER_IMAGE_REPO) and the Provisioner."""
    names = env_list("PLATFORM_IMAGE_NAMES", "run-sbxtest01-provisioner")
    runner = os.environ.get("RUNNER_IMAGE_REPO", "")
    if runner:
        names.append(runner.rsplit("/", 1)[-1])
    return set(names)


def image_usage(documents: list[dict] | None = None) -> dict[str, list[str]]:
    """sha256 digest -> tasks whose Pods (or containers) use that image."""
    usage: dict[str, list[str]] = {}
    for document in list_applied_requests() if documents is None else documents:
        if compute_of(document["workload"]) == "vm":
            continue
        for container in all_containers(document["workload"]):
            digest = container["image"].rsplit("@", 1)[-1] if "@" in container["image"] else container["image"]
            tasks = usage.setdefault(digest, [])
            if document["task"]["name"] not in tasks:
                tasks.append(document["task"]["name"])
    return usage


def classify_images(images: list[dict], usage: dict[str, list[str]], include_platform: bool) -> list[dict]:
    """kind: platform (release images) or pod; used_by: tasks running it. Pod images
    first when in use, then newest. Platform images only with include_platform."""
    platform = platform_image_names()
    result = []
    for image in images:
        digest = image["uri"].rsplit("@", 1)[-1]
        kind = "platform" if image["name"] in platform else "pod"
        if kind == "platform" and not include_platform:
            continue
        result.append({**image, "kind": kind, "used_by": usage.get(digest, [])})
    return sorted(result, key=lambda item: (not item["used_by"], item["kind"] == "platform"))


@app.get("/images")
def get_images():
    """?repository=<region>-docker.pkg.dev/<project>/<repository> lists another allowed repository.
    Platform images (runner, Provisioner: one per release) are left out unless ?all=1.
    Each image says which tasks use it (used_by)."""
    repository = request.args.get("repository", "")
    include_platform = request.args.get("all", "") in ("1", "true")

    def view():
        path = allowed_image_repository(repository) if repository else image_repository()
        images = list_built_images(path)
        try:
            usage = image_usage()
        except Exception:
            app.logger.warning("image usage is unavailable", exc_info=True)
            usage = {}
        listed = classify_images(images, usage, include_platform)
        return {"repository": path, "images": listed,
                "hidden_platform_images": sum(1 for item in images if item["name"] in platform_image_names())
                if not include_platform else 0}

    return _view(view)


@app.get("/gpus")
def list_gpus():
    """GPU models a GKE Pod can request here, for the portal's selection list:
    zones, allowed counts and the reference hourly price of each."""
    enabled = gke_gpu_types()
    return jsonify({
        "region": GPU_CATALOG["region"], "currency": GPU_CATALOG["currency"],
        "price_basis": GPU_CATALOG["price_basis"], "updated": GPU_CATALOG["updated"],
        "gpus": [dict(item, enabled=item["type"] in enabled) for item in GPU_CATALOG["types"]],
    })


@app.get("/image-repositories")
def get_image_repositories():
    def view():
        repositories, errors = list_image_repositories()
        return {"repositories": repositories, "errors": errors}

    return _view(view)


@app.post("/provision")
def provision():
    """Accepts one approved request. The JSON is already in the request bucket.

    Body: request_id (required); approved_json_uri, generation, sha256 (optional).
    The action inside the JSON decides what happens:
      CREATE / UPDATE -> Terraform build (or applied directly when only running
                         flags / schedule changed). Status ACCEPTED, or WAITING
                         when the task is busy or MAX_PARALLEL_DEPLOYMENTS is reached
      SCALE           -> start or stop many tasks, applied directly
      BUILD_IMAGE     -> build a derived image
      ARCHIVE/DELETE  -> stop, snapshot, remove routes (DELETE: also the workload)
      RETRY           -> run a FAILED request again under this request_id
      UPGRADE         -> apply tasks again with the current release
    """
    body = request.get_json(silent=True) or {}
    request_id = body.get("request_id", "")
    if not REQUEST_RE.fullmatch(request_id):
        return jsonify(error="invalid request_id"), 400
    status_path = f"/requests/{request_id}"
    try:
        request_object = f"approved/{request_id}/request.json"
        request_uri = body.get("approved_json_uri") or f"gs://{os.environ['REQUEST_BUCKET']}/{request_object}"
        if parse_gs_uri(request_uri)[1] != request_object:
            raise ValueError("approved_json_uri must use approved/<request_id>/request.json")
        generation = body.get("generation")
        payload, raw = download_approved_request(
            request_uri, int(generation) if generation not in (None, "") else None, body.get("sha256"),
        )
        if payload["request_id"] != request_id:
            raise ValueError("request_id does not match approved JSON")
        previous = direct_result(request_id)
        if previous is not None:
            # A repeated call for a request that was applied directly changes nothing.
            return jsonify(**previous, duplicate=True, status_path=status_path), 200
        action = payload["action"]
        if action == "SCALE":
            result = run_scale(payload, raw)
            return jsonify(**result, mode="direct", status_path=status_path), 200
        if action == "BUILD_IMAGE":
            operation, duplicate = dispatch_image_build(payload, raw)
            return jsonify(
                request_id=request_id, status="ACCEPTED", operation=operation, duplicate=duplicate,
                image=image_build_target(payload), status_path=status_path,
            ), 202
        if action in LIFECYCLE_ACTIONS:
            result = run_lifecycle(payload, raw)
        elif action == "RETRY":
            result = run_retry(payload)
        elif action == "UPGRADE":
            return jsonify(**run_upgrade(payload, raw), status_path=status_path), 202
        else:
            result = deploy_document(payload, raw, request_uri, load_applied_request(payload["task"]["name"]))
    except (KeyError, TypeError, ValueError) as error:
        return jsonify(error=str(error), request_id=request_id), 400
    except Exception as error:
        app.logger.exception("provisioning request failed")
        # The cause goes back to the caller so a failure can be read without the logs.
        return jsonify(error="internal provisioning error", request_id=request_id,
                       detail=f"{type(error).__name__}: {error}"[:1000]), 500
    if result.get("mode") == "direct":
        return jsonify(**result, status_path=status_path), 200
    return jsonify(**{"request_id": request_id, **result}, status_path=status_path), 202


@app.get("/queue")
def get_queue():
    """Deployments running (sandbox-deploy builds) and requests WAITING, in order."""
    return _view(queue_view)


@app.post("/queue/drain")
def post_queue_drain():
    return _view(lambda: {"started": drain_queue()})


@app.post("/tick")
def post_tick():
    """For a scheduler (every 5 minutes): start queued requests, announce finished ones."""
    return _view(tick)


@app.get("/alb/check")
def get_alb_check():
    """?task=<task> checks one task; without it every task plus orphan routes."""
    task = request.args.get("task", "")
    if task and not TASK_RE.fullmatch(task):
        return jsonify(error="invalid task"), 400
    return _view(alb_check, task)


@app.get("/tasks/<task>/alb")
def get_task_alb(task: str):
    if not TASK_RE.fullmatch(task):
        return jsonify(error="invalid task"), 400
    return _view(alb_check, task)


@app.post("/drift")
def post_drift():
    """Body (optional): tasks (list), all_stages (bool, default: last stage only)."""
    body = request.get_json(silent=True) or {}
    tasks = body.get("tasks") or None
    if tasks is not None and (not isinstance(tasks, list) or not all(TASK_RE.fullmatch(str(item)) for item in tasks)):
        return jsonify(error="tasks must be a list of task IDs"), 400
    body, code = _view(start_drift_check, tasks, bool(body.get("all_stages", False)))
    return body, (202 if code == 200 else code)


@app.get("/drift")
@app.get("/drift/<drift_id>")
def get_drift(drift_id: str = "latest"):
    if drift_id != "latest" and not re.fullmatch(r"drift-\d{8}t\d{6}", drift_id):
        return jsonify(error="invalid drift id"), 400
    report = drift_report(drift_id)
    if report is None:
        return jsonify(error="no drift report yet", drift_id=drift_id), 404
    return jsonify(report), 200
