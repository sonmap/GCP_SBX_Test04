locals {
  shared_site_packages_dir = ".sandbox/shared-site-packages"
  shared_site_packages_script = <<-EOT
    target="${var.data_mount_path}/${local.shared_site_packages_dir}"
    source="${var.shared_site_packages}"
    if [ ! -e "$target/.sandbox-seeded" ]; then
      mkdir -p "$target"
      if [ -d "$source" ]; then cp -a "$source/." "$target/" || echo "copy from the image was partial"; fi
      touch "$target/.sandbox-seeded"
      echo "seeded $target from $source"
    fi
    chmod -R a+rwX "$target" 2>/dev/null || true
  EOT
  suffix    = var.pod_name == "" ? "" : "-${var.pod_name}"
  pod_label = var.pod_name == "" ? {} : { "sandbox/pod" = var.pod_name }
  labels    = merge(var.labels, local.pod_label)
  selector  = merge(var.selector, local.pod_label)
  claim     = "data${local.suffix}"
  by_name   = { for c in var.containers : c.name => c }

  # Keys of the Hub config hash, as they were before the module: the port in
  # containers mode, "<pod>/<container>" in pods mode. Same keys = same hash =
  # no Pod restart when a task's state moves into this module.
  hash_key = { for c in var.containers : c.name => (var.pod_name == "" ? tostring(c.hub_port) : "${var.pod_name}/${c.name}") }

  # CPU and memory are split evenly unless a container sets its own;
  # Autopilot bills the Pod total.
  container_count = max(length(var.containers), 1)
  per_cpu_milli   = floor(var.cpu * 1000 / local.container_count)
  per_memory_mib  = floor(var.memory_gib * 1024 / local.container_count)
  per_ephemeral   = floor(var.ephemeral_storage_gib * 1024 / local.container_count)

  has_pip = length(var.pip_packages) > 0

  # Order of the Service ports and Hub config volumes, as before the module:
  # by port in containers mode, by list position in pods mode.
  ordered = var.pod_name == "" ? { for c in var.containers : tostring(c.hub_port) => c } : { for i, c in var.containers : format("%04d", i) => c }
}

# ------------------------------------------------------------------ storage
# Existing disk: the whole AS-IS data disk, attached as it is. Retain keeps the
# disk when the claim or the volume object is removed. prevent_destroy is the
# destroy guard: a plan that would delete or replace the disk objects fails.
resource "kubernetes_persistent_volume" "data" {
  count = var.existing_disk != "" ? 1 : 0

  metadata {
    name   = "pv-${var.namespace}-data${local.suffix}"
    labels = var.labels
  }
  spec {
    capacity                         = { storage = "${var.disk_size_gb}Gi" }
    access_modes                     = ["ReadWriteOnce"]
    persistent_volume_reclaim_policy = "Retain"
    storage_class_name               = var.storage_class
    volume_mode                      = "Filesystem"

    claim_ref {
      namespace = var.namespace
      name      = local.claim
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
  metadata {
    name      = local.claim
    namespace = var.namespace
    labels    = local.labels
  }
  spec {
    access_modes       = ["ReadWriteOnce"]
    storage_class_name = var.storage_class
    volume_name        = var.existing_disk != "" ? kubernetes_persistent_volume.data[0].metadata[0].name : null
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
resource "kubernetes_config_map" "hub" {
  for_each = var.hub_config_managed ? local.by_name : {}

  metadata {
    name      = "hub-config${local.suffix}-${each.key}"
    namespace = var.namespace
    labels    = local.labels
  }
  data = {
    "jupyterhub_config.py" = templatefile("${path.module}/../../templates/jupyterhub_config.py.tftpl", {
      hub_port           = each.value.hub_port
      # Each Hub needs its own internal ports when several share one Pod.
      hub_internal_port  = each.value.hub_port + 800
      proxy_api_port     = each.value.hub_port - 80
      base_url           = each.value.base_path
      public_url         = "https://${each.value.host}${each.value.base_path}"
      auth_mode          = var.hub_settings.auth_mode
      oauth_base_url     = var.hub_settings.oauth_base_url
      portal_members_api = var.hub_settings.portal_members_api
      admin_users        = jsonencode(var.hub_settings.admin_users)
      task_project_id    = var.task_project_id
      data_mount_path    = var.data_mount_path
      pip_target         = local.has_pip ? var.pip_target : ""
      pip_index_url      = var.pip_index_url
      # Names only: the values are in the container environment.
      user_env     = jsonencode(sort(keys(each.value.env)))
      gpu_enabled  = var.gpu != null
      notebook_pip = var.notebook_pip
      git_secret   = var.git_secret
    })
  }
}

resource "kubernetes_config_map" "pip" {
  count = local.has_pip ? 1 : 0

  metadata {
    name      = "pip-requirements${local.suffix}"
    namespace = var.namespace
    labels    = local.labels
  }
  data = {
    "requirements.txt" = join("\n", concat(var.pip_packages, [""]))
  }
}

# ------------------------------------------------------------------ workload
resource "kubernetes_deployment" "jupyter" {
  metadata {
    name      = "jupyter${local.suffix}"
    namespace = var.namespace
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
          "sandbox/hub-config-hash" = var.hub_config_managed ? sha256(jsonencode({
            for name, config in kubernetes_config_map.hub : local.hash_key[name] => config.data
          })) : "image"
          }, !local.has_pip && var.pod_name == "" ? {} : {
          # Roll the Pod (and install again) when the package list changes.
          # Containers mode leaves it out without packages (its Pod template predates it).
          "sandbox/pip-hash" = sha256(join("\n", concat(var.pip_packages, [var.pip_index_url])))
          }, var.gcs_mount == null ? {} : {
          # GKE injects the Cloud Storage FUSE sidecar into Pods with this annotation.
          "gke-gcsfuse/volumes" = "true"
        })
      }
      spec {
        service_account_name             = var.service_account_name
        node_selector                    = merge({ "topology.kubernetes.io/zone" = var.zone }, var.accelerator_selector)
        termination_grace_period_seconds = 60
        enable_service_links             = false
        hostname                         = var.hostname == "" ? null : var.hostname

        dynamic "host_aliases" {
          for_each = var.host_aliases
          content {
            ip        = host_aliases.value.ip
            hostnames = host_aliases.value.hostnames
          }
        }

        dynamic "init_container" {
          for_each = local.has_pip ? [1] : []
          content {
            name    = "pip-packages"
            image   = var.containers[0].image
            command = ["/bin/sh", "-c", var.pip_script]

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

        # VM: the startup script made a shared pip folder in the container (777),
        # kept by docker commit. Here it lives on the data disk; the first start
        # copies what the image has there.
        dynamic "init_container" {
          for_each = var.shared_site_packages != "" ? [1] : []
          content {
            name    = "shared-site-packages"
            image   = var.containers[0].image
            command = ["/bin/sh", "-c", local.shared_site_packages_script]
            resources {
              requests = { cpu = "${local.per_cpu_milli}m", memory = "${local.per_memory_mib}Mi", "ephemeral-storage" = "${local.per_ephemeral}Mi" }
              limits   = { cpu = "${local.per_cpu_milli}m", memory = "${local.per_memory_mib}Mi", "ephemeral-storage" = "${local.per_ephemeral}Mi" }
            }
            volume_mount {
              name       = "data"
              mount_path = var.data_mount_path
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
            dynamic "env" {
              for_each = container.value.env
              content {
                name  = env.key
                value = env.value
              }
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
              for_each = var.shared_site_packages != "" ? [1] : []
              content {
                name       = "data"
                mount_path = var.shared_site_packages
                sub_path   = local.shared_site_packages_dir
              }
            }
            dynamic "volume_mount" {
              for_each = var.gcs_mount != null ? [1] : []
              content {
                name       = "task-bucket"
                mount_path = var.gcs_mount.path
                read_only  = var.gcs_mount.read_only
              }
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
              for_each = var.oauth_secret_name != "" ? [1] : []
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
            claim_name = kubernetes_persistent_volume_claim.data.metadata[0].name
          }
        }
        dynamic "volume" {
          for_each = var.gcs_mount != null ? [1] : []
          content {
            name = "task-bucket"
            csi {
              driver    = "gcsfuse.csi.storage.gke.io"
              read_only = var.gcs_mount.read_only
              volume_attributes = {
                bucketName = var.gcs_mount.bucket
                # Notebook members are different Unix users: everyone may read and write.
                mountOptions = "implicit-dirs,file-mode=666,dir-mode=777"
              }
            }
          }
        }
        dynamic "volume" {
          for_each = local.has_pip ? [1] : []
          content {
            name = "pip-requirements"
            config_map {
              name = kubernetes_config_map.pip[0].metadata[0].name
            }
          }
        }
        dynamic "volume" {
          for_each = var.hub_config_managed ? local.ordered : {}
          content {
            name = "hub-config-${volume.value.name}"
            config_map {
              name = kubernetes_config_map.hub[volume.value.name].metadata[0].name
            }
          }
        }
        dynamic "volume" {
          for_each = var.oauth_secret_name != "" ? [1] : []
          content {
            name = "hub-oauth"
            secret {
              secret_name = var.oauth_secret_name
            }
          }
        }
      }
    }
  }

  # GKE Autopilot adds these to every Pod template (security context: drop
  # NET_RAW, no privilege escalation, seccomp; tolerations of the compute class).
  # They are not in this code, so without this every plan would remove them and
  # Autopilot would add them back: a drift that never ends (T23, 2026-12-02).
  # Index paths: up to 9 containers in one Pod (the platform's limit).
  lifecycle {
    ignore_changes = [
      spec[0].template[0].spec[0].security_context,
      spec[0].template[0].spec[0].toleration,
      spec[0].template[0].spec[0].init_container[0].security_context,
      spec[0].template[0].spec[0].init_container[1].security_context,
      spec[0].template[0].spec[0].container[0].security_context,
      spec[0].template[0].spec[0].container[1].security_context,
      spec[0].template[0].spec[0].container[2].security_context,
      spec[0].template[0].spec[0].container[3].security_context,
      spec[0].template[0].spec[0].container[4].security_context,
      spec[0].template[0].spec[0].container[5].security_context,
      spec[0].template[0].spec[0].container[6].security_context,
      spec[0].template[0].spec[0].container[7].security_context,
      spec[0].template[0].spec[0].container[8].security_context,
    ]
  }
}

# ------------------------------------------------------------------ service
# One port per container. GKE creates one standalone NEG per port; the runner
# attaches each NEG to its backend service and adds the URL map rule.
resource "kubernetes_service" "jupyter" {
  metadata {
    name      = "jupyter${local.suffix}"
    namespace = var.namespace
    labels    = local.labels
    annotations = {
      "cloud.google.com/neg" = jsonencode({
        exposed_ports = { for c in var.containers : tostring(c.hub_port) => {} }
      })
    }
  }
  spec {
    type     = "ClusterIP"
    selector = local.selector

    dynamic "port" {
      for_each = local.ordered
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

output "deployment" { value = kubernetes_deployment.jupyter.metadata[0].name }
output "service" { value = kubernetes_service.jupyter.metadata[0].name }
output "claim" { value = kubernetes_persistent_volume_claim.data.metadata[0].name }
