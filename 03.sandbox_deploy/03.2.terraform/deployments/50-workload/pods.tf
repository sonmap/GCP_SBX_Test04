# pods mode (workload.pods): several Pods in one task namespace.
#
# Each Pod is its own Deployment, Service and disk, so each one is sized,
# started and stopped on its own:
#   Deployment / Service  jupyter-<pod>
#   PVC                   data-<pod>
#   ConfigMap             hub-config-<pod>-<container>, pip-requirements-<pod>
# The namespace, the Kubernetes service account and the Workload Identity
# binding in main.tf are shared by all Pods of the task.
#
# A Pod can be added, resized or stopped. Removing one from the request fails the
# plan on purpose (prevent_destroy on its disk claim): stop it instead.
locals {
  pods = { for pod in var.pods : pod.name => pod }

  # "<pod>/<container>" => container, with the Pod name attached.
  pod_containers = merge([
    for pod in var.pods : {
      for c in pod.containers : "${pod.name}/${c.name}" => merge(c, { pod = pod.name })
    }
  ]...)
}

# ------------------------------------------------------------------ storage
resource "kubernetes_persistent_volume" "pod" {
  for_each = { for name, pod in local.pods : name => pod if pod.existing_disk != "" }

  metadata {
    name   = "pv-${var.namespace}-data-${each.key}"
    labels = local.labels
  }
  spec {
    capacity                         = { storage = "${each.value.disk_size_gb}Gi" }
    access_modes                     = ["ReadWriteOnce"]
    persistent_volume_reclaim_policy = "Retain"
    storage_class_name               = each.value.storage_class
    volume_mode                      = "Filesystem"

    claim_ref {
      namespace = var.namespace
      name      = "data-${each.key}"
    }
    persistent_volume_source {
      csi {
        driver        = "pd.csi.storage.gke.io"
        volume_handle = "projects/${var.gke_project_id}/zones/${each.value.zone}/disks/${each.value.existing_disk}"
        fs_type       = "ext4"
      }
    }
    node_affinity {
      required {
        node_selector_term {
          match_expressions {
            key      = "topology.gke.io/zone"
            operator = "In"
            values   = [each.value.zone]
          }
        }
      }
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "kubernetes_persistent_volume_claim" "pod" {
  for_each = local.pods

  metadata {
    name      = "data-${each.key}"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = merge(local.labels, { "sandbox/pod" = each.key })
  }
  spec {
    access_modes       = ["ReadWriteOnce"]
    storage_class_name = each.value.storage_class
    volume_name        = each.value.existing_disk != "" ? kubernetes_persistent_volume.pod[each.key].metadata[0].name : null
    resources {
      requests = { storage = "${each.value.disk_size_gb}Gi" }
    }
  }
  wait_until_bound = false

  lifecycle {
    prevent_destroy = true
  }
}

# ------------------------------------------------------------------ hub config
resource "kubernetes_config_map" "pod_hub_config" {
  for_each = var.hub_config_managed ? local.pod_containers : {}

  metadata {
    name      = "hub-config-${each.value.pod}-${each.value.name}"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = merge(local.labels, { "sandbox/pod" = each.value.pod })
  }
  data = {
    "jupyterhub_config.py" = templatefile("${path.module}/templates/jupyterhub_config.py.tftpl", {
      hub_port           = each.value.hub_port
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
      pip_target         = length(local.pods[each.value.pod].pip_packages) > 0 ? local.pip_target : ""
      pip_index_url      = local.pods[each.value.pod].pip_index_url
    })
  }
}

resource "kubernetes_config_map" "pod_pip" {
  for_each = { for name, pod in local.pods : name => pod if length(pod.pip_packages) > 0 }

  metadata {
    name      = "pip-requirements-${each.key}"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = merge(local.labels, { "sandbox/pod" = each.key })
  }
  data = {
    "requirements.txt" = join("\n", concat(each.value.pip_packages, [""]))
  }
}

# ------------------------------------------------------------------ workload
resource "kubernetes_deployment" "pod" {
  for_each = local.pods

  metadata {
    name      = "jupyter-${each.key}"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = merge(local.labels, { "sandbox/pod" = each.key })
    annotations = {
      "sandbox/request-id" = var.request_id
    }
  }
  wait_for_rollout = false

  spec {
    replicas = each.value.running ? 1 : 0

    strategy {
      type = "Recreate"
    }
    selector {
      match_labels = merge(local.selector, { "sandbox/pod" = each.key })
    }

    template {
      metadata {
        labels = merge(local.labels, local.selector, { "sandbox/pod" = each.key })
        annotations = {
          "sandbox/hub-config-hash" = var.hub_config_managed ? sha256(jsonencode({
            for key, config in kubernetes_config_map.pod_hub_config : key => config.data if startswith(key, "${each.key}/")
          })) : "image"
          "sandbox/pip-hash" = sha256(join("\n", concat(each.value.pip_packages, [each.value.pip_index_url])))
        }
      }
      spec {
        service_account_name             = kubernetes_service_account.jupyter.metadata[0].name
        node_selector                    = merge({ "topology.kubernetes.io/zone" = each.value.zone }, local.accelerator_selector)
        termination_grace_period_seconds = 60
        enable_service_links             = false

        dynamic "init_container" {
          for_each = length(each.value.pip_packages) > 0 ? [1] : []
          content {
            name    = "pip-packages"
            image   = each.value.containers[0].image
            command = ["/bin/sh", "-c", local.pip_script]

            dynamic "env" {
              for_each = each.value.pip_index_url != "" ? [1] : []
              content {
                name  = "PIP_INDEX_URL"
                value = each.value.pip_index_url
              }
            }
            resources {
              requests = { cpu = "${floor(each.value.cpu * 1000 / length(each.value.containers))}m", memory = "${floor(each.value.memory_gib * 1024 / length(each.value.containers))}Mi", "ephemeral-storage" = "${floor(var.ephemeral_storage_gib * 1024 / length(each.value.containers))}Mi" }
              limits   = { cpu = "${floor(each.value.cpu * 1000 / length(each.value.containers))}m", memory = "${floor(each.value.memory_gib * 1024 / length(each.value.containers))}Mi", "ephemeral-storage" = "${floor(var.ephemeral_storage_gib * 1024 / length(each.value.containers))}Mi" }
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
          for_each = each.value.containers
          content {
            name    = container.value.name
            image   = container.value.image
            command = length(container.value.command) > 0 ? container.value.command : null
            args    = length(container.value.args) > 0 ? container.value.args : null

            port {
              name           = "hub"
              container_port = container.value.hub_port
            }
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
                cpu                 = "${try(container.value.cpu * 1000, floor(each.value.cpu * 1000 / length(each.value.containers)))}m"
                memory              = "${try(container.value.memory_gib * 1024, floor(each.value.memory_gib * 1024 / length(each.value.containers)))}Mi"
                "ephemeral-storage" = "${floor(var.ephemeral_storage_gib * 1024 / length(each.value.containers))}Mi"
              }, var.gpu != null && container.key == 0 ? { "nvidia.com/gpu" = tostring(var.gpu.count) } : {})
              limits = merge({
                cpu                 = "${try(container.value.cpu * 1000, floor(each.value.cpu * 1000 / length(each.value.containers)))}m"
                memory              = "${try(container.value.memory_gib * 1024, floor(each.value.memory_gib * 1024 / length(each.value.containers)))}Mi"
                "ephemeral-storage" = "${floor(var.ephemeral_storage_gib * 1024 / length(each.value.containers))}Mi"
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
            claim_name = kubernetes_persistent_volume_claim.pod[each.key].metadata[0].name
          }
        }
        dynamic "volume" {
          for_each = length(each.value.pip_packages) > 0 ? [1] : []
          content {
            name = "pip-requirements"
            config_map {
              name = kubernetes_config_map.pod_pip[each.key].metadata[0].name
            }
          }
        }
        dynamic "volume" {
          for_each = var.hub_config_managed ? each.value.containers : []
          content {
            name = "hub-config-${volume.value.name}"
            config_map {
              name = kubernetes_config_map.pod_hub_config["${each.key}/${volume.value.name}"].metadata[0].name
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
# One Service per Pod, one port per container. GKE creates one standalone NEG
# per port; the runner attaches each NEG to its backend service.
resource "kubernetes_service" "pod" {
  for_each = local.pods

  metadata {
    name      = "jupyter-${each.key}"
    namespace = kubernetes_namespace.task.metadata[0].name
    labels    = merge(local.labels, { "sandbox/pod" = each.key })
    annotations = {
      "cloud.google.com/neg" = jsonencode({
        exposed_ports = { for c in each.value.containers : tostring(c.hub_port) => {} }
      })
    }
  }
  spec {
    type     = "ClusterIP"
    selector = merge(local.selector, { "sandbox/pod" = each.key })

    dynamic "port" {
      for_each = each.value.containers
      content {
        name        = port.value.name
        port        = port.value.hub_port
        target_port = port.value.hub_port
      }
    }
  }

  lifecycle {
    ignore_changes = [metadata[0].annotations["cloud.google.com/neg-status"]]
  }
}
