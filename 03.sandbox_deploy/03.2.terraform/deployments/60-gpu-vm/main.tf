# workload.compute = "vm": a GPU task runs on a Compute Engine VM instead of a
# GKE Pod. The same request JSON drives it (size, disk, running), and the VM
# runs as the task's service account, so data access is the same as on GKE.
#
# What this stage does NOT do: it does not attach the VM to the shared ALB.
# Users reach Jupyter on the VM's internal IP (output internal_ip).
locals {
  labels = {
    "sandbox-task"   = var.task_name
    "sandbox-area"   = var.area
    "sandbox-origin" = lower(var.origin)
    "managed-by"     = "terraform"
  }
  create_disk = var.existing_disk == ""
  data_disk   = local.create_disk ? google_compute_disk.data[0].self_link : "projects/${var.gke_project_id}/zones/${var.zone}/disks/${var.existing_disk}"
}

resource "google_compute_disk" "data" {
  count = local.create_disk ? 1 : 0

  name   = "disk-sbx-${var.task_name}-gpu-data"
  zone   = var.zone
  type   = "pd-balanced"
  size   = var.data_disk_gb
  labels = local.labels

  # The data outlives the VM. A request that would delete the disk fails.
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_compute_instance" "gpu" {
  name         = var.instance_name
  zone         = var.zone
  machine_type = var.machine_type
  labels       = local.labels
  tags         = var.network_tags

  # Start/stop is the running flag; resizing needs a stop, which Terraform may do.
  desired_status            = var.running ? "RUNNING" : "TERMINATED"
  allow_stopping_for_update = true

  boot_disk {
    initialize_params {
      image = var.boot_image
      size  = var.boot_disk_gb
      type  = "pd-balanced"
    }
  }

  attached_disk {
    source      = local.data_disk
    device_name = "sandbox-data"
  }

  guest_accelerator {
    type  = var.gpu.type
    count = var.gpu.count
  }

  # GPU VMs cannot live-migrate.
  scheduling {
    on_host_maintenance = "TERMINATE"
    automatic_restart   = true
  }

  # Internal address only.
  network_interface {
    subnetwork = var.subnetwork
  }

  service_account {
    email  = var.service_account_email
    scopes = ["cloud-platform"]
  }

  metadata = {
    enable-oslogin     = "TRUE"
    sandbox-request-id = var.request_id
  }

  shielded_instance_config {
    enable_secure_boot = false # NVIDIA driver modules are not signed on most images
    enable_vtpm        = true
  }

  lifecycle {
    # A new boot image is applied by recreating the VM on purpose, not on every request.
    ignore_changes = [boot_disk[0].initialize_params[0].image, metadata["ssh-keys"]]
  }
}

output "instance_name" { value = google_compute_instance.gpu.name }
output "zone" { value = var.zone }
output "internal_ip" { value = google_compute_instance.gpu.network_interface[0].network_ip }
output "running" { value = var.running }
