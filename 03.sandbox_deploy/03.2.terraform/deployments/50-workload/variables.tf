# ---------------------------------------------------------------- platform
variable "gke_project_id" { type = string }
variable "cluster_name" { type = string }
variable "cluster_location" { type = string }

variable "gke_endpoint_mode" {
  type    = string
  default = "dns"
  validation {
    condition     = contains(["dns", "internal"], var.gke_endpoint_mode)
    error_message = "gke_endpoint_mode must be dns or internal."
  }
}

variable "wi_impersonate_service_account" {
  type    = string
  default = ""
}

# ---------------------------------------------------------------- task
variable "task_name" { type = string }
variable "task_project_id" { type = string }
variable "area" { type = string }
variable "namespace" { type = string }
variable "origin" { type = string }
variable "request_id" { type = string }

# Full email of the task project's service account used by the Pod.
variable "jupyter_gsa_email" { type = string }

variable "ksa_name" { type = string }

# ---------------------------------------------------------------- sizing
variable "running" {
  type        = bool
  description = "false = replicas 0. Disk, Service and routing stay."
}

variable "cpu" { type = number }
variable "memory_gib" { type = number }

variable "ephemeral_storage_gib" {
  type    = number
  default = 10
}

variable "compute_class" {
  type    = string
  default = "Balanced"
}

variable "gpu" {
  type    = object({ type = string, count = number })
  default = null
}

# ---------------------------------------------------------------- storage
variable "disk_size_gb" { type = number }
variable "zone" { type = string }

variable "existing_disk" {
  type        = string
  default     = ""
  description = "Name of a PD in the GKE project (restored from the VM data-disk snapshot). Empty = new disk."
}

variable "storage_class" {
  type        = string
  description = "Dynamic class for new disks, or the static class shared by PV and PVC for existing disks."
}

variable "data_mount_path" {
  type    = string
  default = "/home/jupyter"
}

# ---------------------------------------------------------------- containers
variable "containers" {
  type = list(object({
    name      = string
    image     = string
    hub_port  = number
    host      = string
    base_path = string
    command   = optional(list(string), [])
    args      = optional(list(string), [])
    # Per-container sizing. Unset = the Pod total split evenly.
    cpu        = optional(number)
    memory_gib = optional(number)
    # Environment of the container (VM: docker run -e). Passed on to notebooks
    # by the managed Hub config.
    env = optional(map(string), {})
  }))
  description = "Containers of the single Pod (containers mode). Empty when var.pods is used."
}

# ---------------------------------------------------------------- packages
variable "pip_packages" {
  type        = list(string)
  default     = []
  description = "requirements lines installed on the data disk each time the Pod starts (containers mode)."
}

variable "pip_repository" {
  type        = string
  default     = ""
  description = "projects/<p>/locations/<l>/repositories/<r>: Artifact Registry PyPI repository the task's service account may read. Empty = none."
}

variable "pip_index_url" {
  type    = string
  default = ""
}

# ---------------------------------------------------------------- several Pods
# pods mode: one Deployment, Service and disk per entry, named jupyter-<name> and
# data-<name>. When this list is not empty the single-Pod inputs above (cpu,
# memory_gib, disk_size_gb, containers, ...) are ignored.
variable "pods" {
  type = list(object({
    name          = string
    running       = bool
    cpu           = number
    memory_gib    = number
    disk_size_gb  = number
    zone          = string
    existing_disk = optional(string, "")
    storage_class = string
    containers = list(object({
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
    pip_packages  = optional(list(string), [])
    pip_index_url = optional(string, "")
    hostname      = optional(string, "")
  }))
  default = []
}

# ---------------------------------------------------------------- Pod network identity
# What the notebook VM got from `docker run --hostname / --add-host`.
variable "hostname" {
  type        = string
  default     = ""
  description = "hostname of the single Pod (containers mode). \"\" = the name Kubernetes gives."
}

variable "host_aliases" {
  type = list(object({
    ip        = string
    hostnames = list(string)
  }))
  default     = []
  description = "/etc/hosts entries of every Pod of the task."
}

# ---------------------------------------------------------------- notebooks
variable "notebook_pip" {
  type        = string
  default     = "image"
  description = "Where `pip install` in a notebook goes: user = ~/.local of the member (data disk), task = one folder on the data disk for all members, image = inside the container (lost on restart)."
  validation {
    condition     = contains(["user", "task", "image"], var.notebook_pip)
    error_message = "notebook_pip must be user, task or image."
  }
}

variable "git_secret" {
  type        = string
  default     = ""
  description = "projects/<p>/secrets/<s>: clone settings and deploy key of the task repository, read by the Hub on login. \"\" = no repository."
}

# ---------------------------------------------------------------- hub config
variable "hub_config_managed" {
  type        = bool
  description = "true = mount the rendered jupyterhub_config.py over the image's own file."
}

variable "hub_config_mount_path" {
  type    = string
  default = "/etc/jupyterhub/jupyterhub_config.py"
}

variable "hub_auth_mode" {
  type        = string
  default     = "oauth"
  description = "oauth = login server (needs the hub-oauth Secret). dummy = no login check, tests only."
  validation {
    condition     = contains(["oauth", "dummy"], var.hub_auth_mode)
    error_message = "hub_auth_mode must be oauth or dummy."
  }
}

variable "hub_oauth_base_url" {
  type    = string
  default = ""
}

variable "portal_members_api" {
  type    = string
  default = ""
}

variable "hub_admin_users" {
  type    = list(string)
  default = []
}

# Secret Manager secrets (in the GKE project) copied into the namespace when
# hub_auth_mode = "oauth". The values are stored in the deployment's state.
variable "oauth_client_id_secret" {
  type    = string
  default = "jupyter-oauth-client-id"
}

variable "oauth_client_secret_secret" {
  type    = string
  default = "jupyter-oauth-client-secret"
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
