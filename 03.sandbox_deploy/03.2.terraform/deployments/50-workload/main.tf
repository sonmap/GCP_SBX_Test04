locals {
  labels = {
    "sandbox/task"                 = var.task_name
    "sandbox/area"                 = var.area
    "sandbox/origin"               = lower(var.origin)
    "app.kubernetes.io/managed-by" = "terraform"
  }
  selector = { "app" = "jupyter", "sandbox/task" = var.task_name }

  # containers mode = one Pod with the 2.0 object names (jupyter, data).
  # pods mode      = var.pods. Exactly one of the two is used.
  single_pod  = length(var.pods) == 0
  mount_oauth = var.hub_config_managed && var.hub_auth_mode == "oauth"
  ports       = { for c in var.containers : tostring(c.hub_port) => c }

  accelerator_selector = var.gpu == null ? { "cloud.google.com/compute-class" = var.compute_class } : {
    "cloud.google.com/gke-accelerator" = var.gpu.type
  }

  # Every Pod of the task in one shape. Key "_single" = the Pod of containers mode.
  pod_list = local.single_pod ? [{
    name          = ""
    running       = var.running
    cpu           = var.cpu
    memory_gib    = var.memory_gib
    disk_size_gb  = var.disk_size_gb
    zone          = var.zone
    existing_disk = var.existing_disk
    storage_class = var.storage_class
    containers    = var.containers
    pip_packages  = var.pip_packages
    pip_index_url = var.pip_index_url
    hostname      = var.hostname
  }] : var.pods
  pod_inputs = { for pod in local.pod_list : (pod.name == "" ? "_single" : pod.name) => pod }

  # Packages are installed on the data disk, outside the image, so they survive
  # restarts and never shadow the Hub's own libraries: only notebooks get the
  # directory on PYTHONPATH (jupyterhub_config template).
  pip_target = "${var.data_mount_path}/.sandbox/site-packages"
  pip_script = <<-EOT
    target="${local.pip_target}"
    log="${var.data_mount_path}/.sandbox/pip-install.log"
    out=/tmp/pip-install.out
    mkdir -p "$target"
    # Artifact Registry needs a token: take the one of the task's service account
    # (Workload Identity) from the metadata server. pip masks it in its output.
    case "$${PIP_INDEX_URL:-}" in
      https://*-python.pkg.dev/*)
        token="$(python3 -c 'import json,urllib.request as u; r=u.Request("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",headers={"Metadata-Flavor":"Google"}); print(json.load(u.urlopen(r,timeout=10))["access_token"])' 2>>"$out")"
        [ -n "$token" ] && export PIP_INDEX_URL="https://oauth2accesstoken:$token@$${PIP_INDEX_URL#https://}"
        ;;
    esac
    python3 -m pip install --upgrade --no-warn-script-location --target "$target" -r /etc/sandbox/pip/requirements.txt >> "$out" 2>&1
    code=$?
    {
      # No request ID here: the script is part of the Pod template, so a value that
      # changes with every request would restart the Pod on every apply (T22).
      # The packages (pip-hash annotation) decide when the Pod restarts.
      echo "== $(date -u +%Y-%m-%dT%H:%M:%SZ) pip install"
      cat "$out"
      echo "pip exit code: $code"
    } >> "$log"
    # The result goes to the Pod status (termination message) for the platform to report.
    { echo "exit=$code"; grep -E "^(ERROR|Successfully installed)" "$out" | tail -n 5; } | head -c 3500 > /dev/termination-log
    chmod -R a+rX "${var.data_mount_path}/.sandbox"
    # A failed install must not keep the notebook from starting; the log tells why.
    exit 0
  EOT
}

# The task's service account may read the platform PyPI repository (Artifact
# Registry), so Pods install packages without internet access.
locals {
  pip_repository = var.pip_repository == "" ? null : regex("^projects/([^/]+)/locations/([^/]+)/repositories/([^/]+)$", var.pip_repository)
}

resource "google_artifact_registry_repository_iam_member" "pip" {
  count      = local.pip_repository == null ? 0 : 1
  project    = local.pip_repository[0]
  location   = local.pip_repository[1]
  repository = local.pip_repository[2]
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${var.jupyter_gsa_email}"
}

# Resource addresses of the single Pod gained an index when pods mode was added,
# then moved into module.pod["_single"] (modules/jupyter-pod). Moves whose
# addresses depend on the request (Hub config per port, every Pod of pods mode)
# are written by the Provisioner into the bundle (workload-moves.tf).
moved {
  from = kubernetes_persistent_volume_claim.data
  to   = kubernetes_persistent_volume_claim.data[0]
}
moved {
  from = kubernetes_deployment.jupyter
  to   = kubernetes_deployment.jupyter[0]
}
moved {
  from = kubernetes_service.jupyter
  to   = kubernetes_service.jupyter[0]
}
moved {
  from = kubernetes_persistent_volume.data[0]
  to   = module.pod["_single"].kubernetes_persistent_volume.data[0]
}
moved {
  from = kubernetes_persistent_volume_claim.data[0]
  to   = module.pod["_single"].kubernetes_persistent_volume_claim.data
}
moved {
  from = kubernetes_config_map.pip[0]
  to   = module.pod["_single"].kubernetes_config_map.pip[0]
}
moved {
  from = kubernetes_deployment.jupyter[0]
  to   = module.pod["_single"].kubernetes_deployment.jupyter
}
moved {
  from = kubernetes_service.jupyter[0]
  to   = module.pod["_single"].kubernetes_service.jupyter
}

# ------------------------------------------------------------------ namespace
# prevent_destroy on the resources below is the destroy guard: a request whose
# plan would delete or replace one of them fails before anything changes.
resource "kubernetes_namespace" "task" {
  metadata {
    name   = var.namespace
    labels = local.labels
  }
  lifecycle {
    prevent_destroy = true
  }
}

# ------------------------------------------------------------------ identity
resource "kubernetes_service_account" "jupyter" {
  metadata {
    name      = var.ksa_name
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
    annotations = {
      "iam.gke.io/gcp-service-account" = var.jupyter_gsa_email
    }
  }
  lifecycle {
    prevent_destroy = true
  }
}

# Lets <namespace>/<ksa> act as the task's service account. For migrated tasks
# this is the service account the notebook VM used, so data access is unchanged.
resource "google_service_account_iam_member" "workload_identity" {
  provider           = google.task
  service_account_id = "projects/${var.task_project_id}/serviceAccounts/${var.jupyter_gsa_email}"
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.gke_project_id}.svc.id.goog[${var.namespace}/${var.ksa_name}]"

  lifecycle {
    prevent_destroy = true
  }
}

# ------------------------------------------------------------------ oauth secret
data "google_secret_manager_secret_version" "oauth" {
  for_each = local.mount_oauth ? {
    client_id     = var.oauth_client_id_secret
    client_secret = var.oauth_client_secret_secret
  } : {}
  project = var.gke_project_id
  secret  = each.value
}

resource "kubernetes_secret_v1" "hub_oauth" {
  count = local.mount_oauth ? 1 : 0
  metadata {
    name      = "hub-oauth"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
  }
  data = { for key, version in data.google_secret_manager_secret_version.oauth : key => version.secret_data }
}

# ------------------------------------------------------------------ Pods
# One module instance per Pod: disk, Hub config, pip list, Deployment, Service.
# A Pod can be added, resized or stopped. Removing one fails the plan on purpose
# (prevent_destroy on its disk claim): stop it instead.
module "pod" {
  source   = "./modules/jupyter-pod"
  for_each = local.pod_inputs

  pod_name              = each.value.name
  namespace             = kubernetes_namespace.task.metadata[0].name
  gke_project_id        = var.gke_project_id
  task_project_id       = var.task_project_id
  request_id            = var.request_id
  service_account_name  = kubernetes_service_account.jupyter.metadata[0].name
  labels                = local.labels
  selector              = local.selector
  running               = each.value.running
  cpu                   = each.value.cpu
  memory_gib            = each.value.memory_gib
  ephemeral_storage_gib = var.ephemeral_storage_gib
  accelerator_selector  = local.accelerator_selector
  gpu                   = var.gpu
  disk_size_gb          = each.value.disk_size_gb
  zone                  = each.value.zone
  existing_disk         = each.value.existing_disk
  storage_class         = each.value.storage_class
  data_mount_path       = var.data_mount_path
  containers            = each.value.containers
  pip_packages          = each.value.pip_packages
  pip_index_url         = each.value.pip_index_url
  pip_script            = local.pip_script
  pip_target            = local.pip_target
  hub_config_managed    = var.hub_config_managed
  hub_config_mount_path = var.hub_config_mount_path
  hostname              = each.value.hostname
  host_aliases          = var.host_aliases
  notebook_pip          = var.notebook_pip
  git_secret            = var.git_secret
  shared_site_packages  = var.shared_site_packages
  gcs_mount             = var.gcs_mount

  hub_settings = {
    auth_mode          = var.hub_auth_mode
    oauth_base_url     = var.hub_oauth_base_url
    portal_members_api = var.portal_members_api
    admin_users        = var.hub_admin_users
  }
  oauth_secret_name = local.mount_oauth ? kubernetes_secret_v1.hub_oauth[0].metadata[0].name : ""

  depends_on = [google_service_account_iam_member.workload_identity]
}

resource "kubernetes_resource_quota" "task" {
  metadata {
    name      = "task-quota"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
  }
  spec {
    # One disk per Pod; twice the Pods leaves room for a Pod being replaced.
    hard = {
      "persistentvolumeclaims" = tostring(max(length(var.pods), 1))
      "pods"                   = tostring(2 * max(length(var.pods), 1))
    }
  }
}

output "namespace" { value = var.namespace }
output "service_ports" { value = keys(local.ports) }
output "replicas" { value = local.single_pod ? (var.running ? 1 : 0) : length([for pod in var.pods : pod if pod.running]) }
output "pods" { value = [for pod in var.pods : pod.name] }
# Kubernetes object names of each Pod ("_single" = containers mode). Read by the
# release tests (tests/*.tftest.hcl) and handy in the deployment's outputs.
output "objects" {
  value = { for key, pod in module.pod : key => { deployment = pod.deployment, service = pod.service, claim = pod.claim } }
}
