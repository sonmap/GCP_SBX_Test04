variable "gke_project_id" {
  type        = string
  description = "Platform project. The VM and its disks are created here."
}

variable "task_name" { type = string }
variable "area" { type = string }
variable "origin" { type = string }
variable "request_id" { type = string }

variable "instance_name" { type = string }
variable "zone" { type = string }
variable "machine_type" { type = string }

variable "boot_image" {
  type        = string
  description = "Image name, or projects/<p>/global/images/[family/]<name>. It must already contain the NVIDIA driver and Jupyter."
}

variable "boot_disk_gb" {
  type    = number
  default = 100
}

variable "gpu" {
  type = object({ type = string, count = number })
}

variable "data_disk_gb" { type = number }

variable "existing_disk" {
  type        = string
  default     = ""
  description = "Name of an existing data disk in the same zone. Empty = create one."
}

variable "running" {
  type        = bool
  description = "false = the VM is stopped. Disks stay."
}

variable "subnetwork" {
  type        = string
  description = "Self link of the Shared VPC subnet the VM is attached to."
}

variable "network_tags" {
  type    = list(string)
  default = []
}

variable "service_account_email" {
  type        = string
  description = "Service account the VM runs as: the task's notebook service account."
}
