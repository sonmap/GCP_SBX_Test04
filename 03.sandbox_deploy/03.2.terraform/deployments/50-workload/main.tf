locals {
  labels = {
    "sandbox/task"                 = var.task_name
    "sandbox/area"                 = var.area
    "sandbox/origin"               = lower(var.origin)
    "app.kubernetes.io/managed-by" = "terraform"
  }
  selector = { "app" = "jupyter", "sandbox/task" = var.task_name }

  # containers mode = one Pod with the 2.0 object names (jupyter, data).
  # pods mode      = var.pods, see pods.tf. Exactly one of the two is used.
  single_pod  = length(var.pods) == 0
  static_disk = local.single_pod && var.existing_disk != ""
  mount_oauth = var.hub_config_managed && var.hub_auth_mode == "oauth"
  ports       = { for c in var.containers : tostring(c.hub_port) => c }

  # CPU and memory are split evenly unless a container sets its own;
  # Autopilot bills the Pod total.
  container_count = max(length(var.containers), 1)
  per_cpu_milli   = floor(var.cpu * 1000 / local.container_count)
  per_memory_mib  = floor(var.memory_gib * 1024 / local.container_count)
  per_ephemeral   = floor(var.ephemeral_storage_gib * 1024 / local.container_count)

  accelerator_selector = var.gpu == null ? { "cloud.google.com/compute-class" = var.compute_class } : {
    "cloud.google.com/gke-accelerator" = var.gpu.type
  }
  node_selector = merge({ "topology.kubernetes.io/zone" = var.zone }, local.accelerator_selector)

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
      echo "== $(date -u +%Y-%m-%dT%H:%M:%SZ) request ${var.request_id}"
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

# Resource addresses of the single Pod gained an index when pods mode was added.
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

# ------------------------------------------------------------------ storage
# Existing disk: the whole AS-IS data disk, attached as it is. Retain keeps the
# disk when the claim or the volume object is removed.
resource "kubernetes_persistent_volume" "data" {
  count = local.static_disk ? 1 : 0

  metadata {
    name   = "pv-${var.namespace}-data"
    labels = local.labels
  }
  spec {
    capacity                         = { storage = "${var.disk_size_gb}Gi" }
    access_modes                     = ["ReadWriteOnce"]
    persistent_volume_reclaim_policy = "Retain"
    storage_class_name               = var.storage_class
    volume_mode                      = "Filesystem"

    claim_ref {
      namespace = var.namespace
      name      = "data"
    }
    persistent_volume_source {
      csi {
        driver        = "pd.csi.storage.gke.io"
        volume_handle = "projects/${var.gke_project_id}/zones/${var.zone}/disks/${var.existing_disk}"
        fs_type       = "ext4"
      }
    }
    node_affinity {
      required {
        node_selector_term {
          match_expressions {
            key      = "topology.gke.io/zone"
            operator = "In"
            values   = [var.zone]
          }
        }
      }
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "kubernetes_persistent_volume_claim" "data" {
  count = local.single_pod ? 1 : 0

  metadata {
    name      = "data"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
  }
  spec {
    access_modes       = ["ReadWriteOnce"]
    storage_class_name = var.storage_class
    volume_name        = local.static_disk ? kubernetes_persistent_volume.data[0].metadata[0].name : null
    resources {
      requests = { storage = "${var.disk_size_gb}Gi" }
    }
  }
  # New disks bind when the Pod is scheduled (WaitForFirstConsumer).
  wait_until_bound = false

  lifecycle {
    prevent_destroy = true
  }
}

# ------------------------------------------------------------------ hub config
resource "kubernetes_config_map" "hub_config" {
  for_each = var.hub_config_managed ? local.ports : {}

  metadata {
    name      = "hub-config-${each.value.name}"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
  }
  data = {
    "jupyterhub_config.py" = templatefile("${path.module}/templates/jupyterhub_config.py.tftpl", {
      hub_port           = each.value.hub_port
      # Each Hub needs its own internal ports when several share one Pod.
      hub_internal_port  = each.value.hub_port + 800
      proxy_api_port     = each.value.hub_port - 80
      base_url           = each.value.base_path
      public_url         = "https://${each.value.host}${each.value.base_path}"
      auth_mode          = var.hub_auth_mode
      oauth_base_url     = var.hub_oauth_base_url
      portal_members_api = var.portal_members_api
      admin_users        = jsonencode(var.hub_admin_users)
      task_project_id    = var.task_project_id
      data_mount_path    = var.data_mount_path
      pip_target         = length(var.pip_packages) > 0 ? local.pip_target : ""
      pip_index_url      = var.pip_index_url
    })
  }
}

resource "kubernetes_config_map" "pip" {
  count = local.single_pod && length(var.pip_packages) > 0 ? 1 : 0

  metadata {
    name      = "pip-requirements"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
  }
  data = {
    "requirements.txt" = join("\n", concat(var.pip_packages, [""]))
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

# ------------------------------------------------------------------ workload
resource "kubernetes_deployment" "jupyter" {
  count = local.single_pod ? 1 : 0

  metadata {
    name      = "jupyter"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
    annotations = {
      "sandbox/request-id" = var.request_id
    }
  }
  # A stopped task has no Pod; do not wait for a rollout that will not happen.
  wait_for_rollout = false

  spec {
    replicas = var.running ? 1 : 0

    # The disk is ReadWriteOnce. A rolling update would start a second Pod that
    # can never mount it.
    strategy {
      type = "Recreate"
    }
    selector {
      match_labels = local.selector
    }

    template {
      metadata {
        labels = merge(local.labels, local.selector)
        annotations = merge({
          # Roll the Pod when the rendered Hub config changes.
          "sandbox/hub-config-hash" = var.hub_config_managed ? sha256(jsonencode({ for k, v in kubernetes_config_map.hub_config : k => v.data })) : "image"
          }, length(var.pip_packages) == 0 ? {} : {
          # Roll the Pod (and install again) when the package list changes. Absent
          # without packages, so tasks that have none keep their Pod template.
          "sandbox/pip-hash" = sha256(join("\n", concat(var.pip_packages, [var.pip_index_url])))
        })
      }
      spec {
        service_account_name             = kubernetes_service_account.jupyter.metadata[0].name
        node_selector                    = local.node_selector
        termination_grace_period_seconds = 60
        enable_service_links             = false

        dynamic "init_container" {
          for_each = length(var.pip_packages) > 0 ? [1] : []
          content {
            name    = "pip-packages"
            image   = var.containers[0].image
            command = ["/bin/sh", "-c", local.pip_script]

            dynamic "env" {
              for_each = var.pip_index_url != "" ? [1] : []
              content {
                name  = "PIP_INDEX_URL"
                value = var.pip_index_url
              }
            }
            resources {
              requests = { cpu = "${local.per_cpu_milli}m", memory = "${local.per_memory_mib}Mi", "ephemeral-storage" = "${local.per_ephemeral}Mi" }
              limits   = { cpu = "${local.per_cpu_milli}m", memory = "${local.per_memory_mib}Mi", "ephemeral-storage" = "${local.per_ephemeral}Mi" }
            }
            volume_mount {
              name       = "data"
              mount_path = var.data_mount_path
            }
            volume_mount {
              name       = "pip-requirements"
              mount_path = "/etc/sandbox/pip"
              read_only  = true
            }
          }
        }

        dynamic "container" {
          for_each = var.containers
          content {
            name    = container.value.name
            image   = container.value.image
            command = length(container.value.command) > 0 ? container.value.command : null
            args    = length(container.value.args) > 0 ? container.value.args : null

            port {
              name           = "hub"
              container_port = container.value.hub_port
            }

            # The Hub's pre_spawn_hook reads the project with
            # `gcloud config get-value project`; on a VM that came from metadata.
            env {
              name  = "CLOUDSDK_CORE_PROJECT"
              value = var.task_project_id
            }
            env {
              name  = "GOOGLE_CLOUD_PROJECT"
              value = var.task_project_id
            }

            resources {
              requests = merge({
                cpu                 = "${try(container.value.cpu * 1000, local.per_cpu_milli)}m"
                memory              = "${try(container.value.memory_gib * 1024, local.per_memory_mib)}Mi"
                "ephemeral-storage" = "${local.per_ephemeral}Mi"
              }, var.gpu != null && container.key == 0 ? { "nvidia.com/gpu" = tostring(var.gpu.count) } : {})
              limits = merge({
                cpu                 = "${try(container.value.cpu * 1000, local.per_cpu_milli)}m"
                memory              = "${try(container.value.memory_gib * 1024, local.per_memory_mib)}Mi"
                "ephemeral-storage" = "${local.per_ephemeral}Mi"
              }, var.gpu != null && container.key == 0 ? { "nvidia.com/gpu" = tostring(var.gpu.count) } : {})
            }

            volume_mount {
              name       = "data"
              mount_path = var.data_mount_path
            }

            dynamic "volume_mount" {
              for_each = var.hub_config_managed ? [1] : []
              content {
                name       = "hub-config-${container.value.name}"
                mount_path = var.hub_config_mount_path
                sub_path   = "jupyterhub_config.py"
                read_only  = true
              }
            }
            dynamic "volume_mount" {
              for_each = local.mount_oauth ? [1] : []
              content {
                name       = "hub-oauth"
                mount_path = "/etc/jupyterhub/oauth"
                read_only  = true
              }
            }

            startup_probe {
              tcp_socket {
                port = container.value.hub_port
              }
              period_seconds    = 10
              failure_threshold = 60
            }
            readiness_probe {
              tcp_socket {
                port = container.value.hub_port
              }
              period_seconds = 10
            }
          }
        }

        volume {
          name = "data"
          persistent_volume_claim {
            claim_name = kubernetes_persistent_volume_claim.data[0].metadata[0].name
          }
        }
        dynamic "volume" {
          for_each = length(var.pip_packages) > 0 ? [1] : []
          content {
            name = "pip-requirements"
            config_map {
              name = kubernetes_config_map.pip[0].metadata[0].name
            }
          }
        }
        dynamic "volume" {
          for_each = var.hub_config_managed ? local.ports : {}
          content {
            name = "hub-config-${volume.value.name}"
            config_map {
              name = kubernetes_config_map.hub_config[volume.key].metadata[0].name
            }
          }
        }
        dynamic "volume" {
          for_each = local.mount_oauth ? [1] : []
          content {
            name = "hub-oauth"
            secret {
              secret_name = kubernetes_secret_v1.hub_oauth[0].metadata[0].name
            }
          }
        }
      }
    }
  }

  depends_on = [google_service_account_iam_member.workload_identity]
}

# ------------------------------------------------------------------ service
# One port per container. GKE creates one standalone NEG per port; the runner
# attaches each NEG to its backend service and adds the URL map rule.
resource "kubernetes_service" "jupyter" {
  count = local.single_pod ? 1 : 0

  metadata {
    name      = "jupyter"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = local.labels
    annotations = {
      "cloud.google.com/neg" = jsonencode({
        exposed_ports = { for port, c in local.ports : port => {} }
      })
    }
  }
  spec {
    type     = "ClusterIP"
    selector = local.selector

    dynamic "port" {
      for_each = local.ports
      content {
        name        = port.value.name
        port        = port.value.hub_port
        target_port = port.value.hub_port
      }
    }
  }

  lifecycle {
    prevent_destroy = true
    # Written by the NEG controller.
    ignore_changes = [metadata[0].annotations["cloud.google.com/neg-status"]]
  }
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
