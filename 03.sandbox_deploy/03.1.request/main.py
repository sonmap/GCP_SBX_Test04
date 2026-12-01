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
from datetime import date, datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, request
from google.api_core.client_options import ClientOptions
from google.api_core.exceptions import PreconditionFailed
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
    keys = ("name", "image", "hub_port", "host", "base_path", "command", "args", "cpu", "memory_gib")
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
        "storage": {"size_gb": 10, "zone": pods[0]["storage"]["zone"]}, "packages": {},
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
            }
            for pod in (pods if multi else [])
        ],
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
    if payload["action"] in ("CREATE", "UPDATE") and fill_platform_fields(payload):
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
        for field in ("pods", "containers", "packages", "cpu", "memory_gib"):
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
            if not any(item["image"].startswith(prefix) for prefix in prefixes):
                raise ValueError(f"image registry is not allowed: {item['image'].split('@')[0]}")
            if not any(item["host"].endswith(suffix) for suffix in host_suffixes):
                raise ValueError(f"host is not an approved Jupyter domain: {item['host']}")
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


def assemble_bundles(payload: dict, raw_request: bytes) -> tuple[str, dict]:
    request_id = payload["request_id"]
    release_id = payload["source"]["release_id"]
    prefix = f"requests/{request_id}/{release_id}"
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    variables = stage_variables(payload)
    manifest = {"request_id": request_id, "release_id": release_id, "bundles": {}}

    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        source_root = download_source_archive(payload["source"], temp / "source")
        deployment_root = source_root / SOURCE_DEPLOYMENTS_DIR
        for stage in enabled_stages(payload):
            archive_name = STAGES[stage][0]
            source = deployment_root / stage
            if not source.is_dir():
                raise ValueError(f"missing Terraform root module: {stage}")
            work = temp / "work" / stage
            shutil.copytree(source, work)
            if stage == "05-group":
                write_static_group_imports(work, payload)
            if stage == "40-data":
                write_static_data_imports(work, payload)
            (work / "terraform.auto.tfvars.json").write_text(
                json.dumps(variables[stage], indent=2, sort_keys=True), encoding="utf-8"
            )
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


def start_build(payload: dict, request_uri: str, bundle_prefix: str):
    """One Cloud Build on the private pool:
      step terraform : Infrastructure Manager apply for each stage, in order
      step alb       : runner image attaches the task to the shared ALB
    """
    project = os.environ["SBX_GKE_PROJECT"]
    region = os.environ["GCP_REGION"]
    task = payload["task"]["name"]
    request_id = payload["request_id"]
    release_id = payload["source"]["release_id"]
    worker_pool = os.environ["WORKER_POOL"]
    tf_manager = f"{os.environ.get('TF_MANAGER_SA', 'tf-manager')}@{project}.iam.gserviceaccount.com"
    service_account = f"projects/{project}/serviceAccounts/{tf_manager}"

    commands = ["set -euo pipefail"]
    for stage in enabled_stages(payload):
        archive = STAGES[stage][0]
        # SERVICE_MAINTAINED serves only Google-maintained providers. 50-workload
        # also needs hashicorp/kubernetes, which that mirror rejects (400), so it
        # downloads from registry.terraform.io through the pool's public egress.
        provider_source = "" if stage == "50-workload" else "--provider-source=SERVICE_MAINTAINED "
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
    env = [
        f"SBX_GKE_PROJECT={project}",
        f"GCP_REGION={region}",
        f"BUNDLE_BUCKET={os.environ['BUNDLE_BUCKET']}",
        f"SHARED_URL_MAP_NAME={os.environ['SHARED_URL_MAP_NAME']}",
        f"SHARED_HEALTH_CHECK_NAME={os.environ['SHARED_HEALTH_CHECK_NAME']}",
        f"GKE_ENDPOINT_MODE={os.environ.get('GKE_ENDPOINT_MODE', 'dns')}",
        "KUBECONFIG=/workspace/kubeconfig",
    ]
    build_spec = {
        "steps": [
            {
                "id": "terraform",
                "name": "gcr.io/google.com/cloudsdktool/cloud-sdk:slim",
                "entrypoint": "bash",
                "args": ["-ceu", "\n".join(commands)],
            },
            {
                "id": "alb",
                "name": runner_image,
                "entrypoint": "python3",
                "args": ["/opt/sandbox/reconcile_postdeploy.py", f"{bundle_prefix}/approved-request.json"],
                "env": env,
            },
        ],
        "options": {"logging": "CLOUD_LOGGING_ONLY", "pool": {"name": worker_pool}},
        "service_account": service_account,
        "timeout": "7200s",
        "tags": [f"task-{task}", request_id.lower()[:128]],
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


def start_build_once(payload: dict, request_uri: str, bundle_prefix: str) -> tuple[str, bool]:
    bucket_name, prefix = parse_gs_uri(bundle_prefix)
    lock = storage.Client().bucket(bucket_name).blob(f"{prefix}/dispatch.json")
    starting = json.dumps({"request_id": payload["request_id"], "status": "STARTING"}).encode()
    try:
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
        started = start_build(payload, request_uri, bundle_prefix)
        operation = started.operation.name
        dispatched = json.dumps({
            "request_id": payload["request_id"], "status": "DISPATCHED", "operation": operation,
            "build_id": build_id_of(started),
        }).encode()
        lock.upload_from_string(
            dispatched, content_type="application/json", if_generation_match=generation
        )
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
    """Infrastructure Manager state of each stage. Best effort: [] when it cannot be read."""
    try:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        session = AuthorizedSession(credentials)
        project = os.environ["SBX_GKE_PROJECT"]
        region = os.environ["GCP_REGION"]
        states = []
        for stage in enabled_stages(payload):
            name = deployment_name(payload, stage)
            response = session.get(
                f"https://config.googleapis.com/v1/projects/{project}/locations/{region}/deployments/{name}",
                timeout=10,
            )
            detail = ""
            if response.status_code == 200:
                body = response.json()
                state = body.get("state", "UNKNOWN")
                if state == "FAILED":
                    detail = terraform_error_text(body)
            elif response.status_code == 404:
                state = "NOT_CREATED"
            else:
                # No permission (roles/config.viewer) or an API error: report nothing
                # rather than a wrong state.
                raise RuntimeError(f"deployment lookup returned {response.status_code}")
            states.append({"stage": STAGES[stage][1], "deployment": name, "state": state,
                           **({"error": detail} if detail else {})})
        return states
    except Exception:
        app.logger.warning("stage states are unavailable", exc_info=True)
        return []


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


def request_status(request_id: str) -> tuple[dict, int]:
    found = find_dispatch(request_id)
    if found is None:
        uploaded = storage.Client().bucket(os.environ["REQUEST_BUCKET"]).get_blob(
            f"approved/{request_id}/request.json"
        )
        if uploaded is None:
            return {"request_id": request_id, "status": "NOT_FOUND"}, 404
        # The JSON is in the bucket but /provision has not accepted it (not called, or rejected).
        return {"request_id": request_id, "status": "UPLOADED"}, 200

    prefix, dispatch = found
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    stored = bucket.get_blob(f"{prefix}/result.json")
    if stored is not None:
        # Applied directly (SCALE, or an UPDATE of running flags / schedule): no build.
        return json.loads(stored.download_as_bytes()), 200
    payload = json.loads(bucket.blob(f"{prefix}/approved-request.json").download_as_bytes())
    image_build = payload["action"] == "BUILD_IMAGE"
    summary = {"action": "BUILD_IMAGE", "image": {"name": image_build_target(payload), "digest": "", "uri": ""}} \
        if image_build else request_summary(payload)
    result = {"request_id": request_id, "status": "ACCEPTED", **summary}

    build = find_build(request_id, dispatch.get("build_id", ""))
    if build is None:
        return result, 200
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
        return result, 200
    result["stages"] = stage_states(payload)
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
        message = f"build {build_status.lower()}" + (f" at stage {failed_stage}" if failed_stage else "")
        if failed.get("error"):
            message += f": {failed['error']}"
        elif not result["stages"]:
            message += " (stage states unavailable: check roles/config.viewer of the Provisioner, infra guide 3-24)"
        result["error"] = {"step": failed_step, "stage": failed_stage, "message": message}
    return result, 200


# ------------------------------------------------------------------ direct operations
# Start/stop and schedule changes do not need Terraform. The service applies them
# straight to the cluster (seconds instead of a build per task) and rewrites the
# task document, so the document stays the single description of the task.
CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
# A newer release alone is no reason to rebuild: a start/stop is applied directly
# and the task keeps the release it was last built with.
RUNTIME_ONLY_IGNORED = ("schema_version", "request_id", "approval", "action", "document_version", "requested_by",
                        "source")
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
    return f"gs://{bucket.name}/{prefix}"


def direct_result(request_id: str) -> dict | None:
    bucket = storage.Client().bucket(os.environ["BUNDLE_BUCKET"])
    for kind in ("direct", "scale"):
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
            if not running and selector.get("exclude_exempt", True) and schedule_exempt(document):
                results.append({"task": task, "result": "SKIPPED_EXEMPT"})
                continue
            documents.append(document)
    else:
        for task in payload["tasks"]:
            document = load_applied_request(task)
            if document is None:
                results.append({"task": task, "result": "FAILED", "error": "no applied state for this task"})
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


def image_build_files(payload: dict) -> dict[str, str]:
    """Build context of a derived image. Package names only ever reach the build
    as file contents, never as shell text."""
    image = payload["image"]
    dockerfile = [
        "ARG BASE", "FROM ${BASE}", "ARG BASE_USER=root", "USER root",
        "COPY apt.txt requirements.txt /tmp/sandbox-build/",
    ]
    if any(google_cloud_apt_package(item) for item in image.get("apt", [])):
        # google-cloud-cli* is not in the distribution's own repositories: add
        # Google's signed apt repository first (Debian / Ubuntu bases).
        dockerfile += [
            "RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg "
            "&& curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg "
            "| gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg "
            "&& echo 'deb [signed-by=/usr/share/keyrings/cloud.google.gpg] "
            "https://packages.cloud.google.com/apt cloud-sdk main' "
            "> /etc/apt/sources.list.d/google-cloud-sdk.list",
        ]
    dockerfile += [
        "RUN if [ -s /tmp/sandbox-build/apt.txt ]; then apt-get update "
        "&& xargs -a /tmp/sandbox-build/apt.txt apt-get install -y --no-install-recommends "
        "&& rm -rf /var/lib/apt/lists/*; fi",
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
    }


def start_image_build(payload: dict):
    image = payload["image"]
    if not any(image["base"].startswith(prefix) for prefix in env_list("IMAGE_REGISTRY_PREFIXES")):
        raise ValueError(f"image registry is not allowed: {image['base'].split('@')[0]}")
    if not image.get("pip") and not image.get("apt"):
        raise ValueError("image.pip or image.apt is required")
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
        "schedule": workload.get("schedule", {}),
        "pods": [
            {"name": pod["name"], "running": pod["running"], "cpu": pod["cpu"], "memory_gib": pod["memory_gib"],
             "owner": pod.get("owner", "")}
            for pod in pods_of(workload)
        ],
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
@app.get("/health")
@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/requests/<request_id>")
def get_request(request_id: str):
    """Result for the caller (the portal polls this): status, stages, URLs, failure."""
    if not REQUEST_RE.fullmatch(request_id):
        return jsonify(error="invalid request_id"), 400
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
    return jsonify(task=task, document=document, summary=task_summary(document)), 200


@app.get("/tasks/<task>/resources")
def get_task_resources(task: str):
    if not TASK_RE.fullmatch(task):
        return jsonify(error="invalid task"), 400
    document = load_applied_request(task)
    if document is None:
        return jsonify(error="no applied state for this task", task=task), 404
    return _view(task_resources, document)


@app.get("/images")
def get_images():
    """?repository=<region>-docker.pkg.dev/<project>/<repository> lists another allowed repository."""
    repository = request.args.get("repository", "")

    def view():
        path = allowed_image_repository(repository) if repository else image_repository()
        return {"repository": path, "images": list_built_images(path)}

    return _view(view)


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
                         flags / schedule changed)
      SCALE           -> start or stop many tasks, applied directly
      BUILD_IMAGE     -> build a derived image
    """
    body = request.get_json(silent=True) or {}
    request_id = body.get("request_id", "")
    if not REQUEST_RE.fullmatch(request_id):
        return jsonify(error="invalid request_id"), 400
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
        status_path = f"/requests/{request_id}"
        previous = direct_result(request_id)
        if previous is not None:
            # A repeated call for a request that was applied directly changes nothing.
            return jsonify(**previous, duplicate=True, status_path=status_path), 200
        if payload["action"] == "SCALE":
            result = run_scale(payload, raw)
            return jsonify(**result, mode="direct", status_path=status_path), 200
        if payload["action"] == "BUILD_IMAGE":
            operation, duplicate = dispatch_image_build(payload, raw)
            return jsonify(
                request_id=request_id, status="ACCEPTED", operation=operation, duplicate=duplicate,
                image=image_build_target(payload), status_path=status_path,
            ), 202
        applied = load_applied_request(payload["task"]["name"])
        validate_against_applied(payload, applied)
        if (applied is not None and payload["action"] == "UPDATE"
                and os.environ.get("DIRECT_RUNTIME_UPDATES", "true") == "true"
                and only_runtime_changes(payload, applied)):
            try:
                result = apply_runtime_update(payload, raw, applied.get("source"))
                return jsonify(**result, status_path=status_path), 200
            except Exception:
                # No route or permission to the cluster: the build can still do it.
                app.logger.exception("direct update failed; falling back to a build")
        bundle_prefix, manifest = assemble_bundles(payload, raw)
        operation, duplicate = start_build_once(payload, request_uri, bundle_prefix)
    except (KeyError, TypeError, ValueError) as error:
        return jsonify(error=str(error), request_id=request_id), 400
    except Exception as error:
        app.logger.exception("provisioning request failed")
        # The cause goes back to the caller so a failure can be read without the logs.
        return jsonify(error="internal provisioning error", request_id=request_id,
                       detail=f"{type(error).__name__}: {error}"[:1000]), 500
    return jsonify(
        request_id=request_id, status="ACCEPTED", bundle_prefix=bundle_prefix,
        operation=operation, duplicate=duplicate, bundle_count=len(manifest["bundles"]),
        status_path=f"/requests/{request_id}",
    ), 202
