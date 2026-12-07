# One Jupyter Pod of a task: disk (PV/PVC), Hub config, pip list, Deployment, Service.
# Used once per Pod by the root module, for both request shapes:
#   containers mode : pod_name = ""     -> objects jupyter, data, pip-requirements, hub-config-<container>
#   pods mode       : pod_name = <pod>  -> objects jupyter-<pod>, data-<pod>, pip-requirements-<pod>, hub-config-<pod>-<container>
# The object names, labels and Pod template annotations are the ones the two
# shapes had before this module existed, so moving a task's state here changes nothing.

variable "pod_name" {
  type        = string
  description = "\"\" for the single Pod of containers mode, else the Pod name."
}

variable "namespace" { type = string }
variable "gke_project_id" { type = string }
variable "task_project_id" { type = string }
variable "request_id" { type = string }
variable "service_account_name" { type = string }

variable "labels" {
  type        = map(string)
  description = "Task labels. The module adds sandbox/pod in pods mode."
}

variable "selector" {
  type        = map(string)
  description = "Task selector. The module adds sandbox/pod in pods mode."
}

variable "running" { type = bool }
variable "cpu" { type = number }
variable "memory_gib" { type = number }
variable "ephemeral_storage_gib" { type = number }
variable "accelerator_selector" { type = map(string) }

variable "gpu" {
  type    = object({ type = string, count = number })
  default = null
}

variable "disk_size_gb" { type = number }
variable "zone" { type = string }
variable "existing_disk" { type = string }
variable "storage_class" { type = string }
variable "data_mount_path" { type = string }

variable "containers" {
  type = list(object({
    name       = string
    image      = string
    hub_port   = number
    host       = string
    base_path  = string
    command    = optional(list(string), [])
    args       = optional(list(string), [])
    cpu        = optional(number)
    memory_gib = optional(number)
    env        = optional(map(string), {})
  }))
}

variable "hostname" {
  type    = string
  default = ""
}

variable "host_aliases" {
  type = list(object({
    ip        = string
    hostnames = list(string)
  }))
  default = []
}

variable "notebook_pip" {
  type    = string
  default = "image"
}

variable "git_secret" {
  type    = string
  default = ""
}

variable "pip_packages" { type = list(string) }
variable "pip_index_url" { type = string }
variable "pip_script" { type = string }
variable "pip_target" { type = string }

variable "hub_config_managed" { type = bool }
variable "hub_config_mount_path" { type = string }

variable "hub_settings" {
  type = object({
    auth_mode          = string
    oauth_base_url     = string
    portal_members_api = string
    admin_users        = list(string)
  })
}

variable "oauth_secret_name" {
  type        = string
  description = "Name of the hub-oauth Secret, \"\" when the Hub does not use OAuth."
}

variable "shared_site_packages" {
  type        = string
  default     = ""
  description = "Shared pip folder of the notebook VM image (e.g. /opt/conda/dlk/site-packages), kept on the data disk. \"\" = off."
}

variable "gcs_mount" {
  type = object({
    bucket    = string
    path      = string
    read_only = bool
  })
  default     = null
  description = "Task bucket as a folder in the Pod (Cloud Storage FUSE CSI). null = off."
}
