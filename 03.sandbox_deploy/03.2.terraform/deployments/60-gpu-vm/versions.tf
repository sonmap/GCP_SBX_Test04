terraform {
  # Infrastructure Manager runs Terraform 1.5.7.
  required_version = ">= 1.5.7, < 2.0.0"

  # No backend block: Infrastructure Manager keeps the state of this
  # deployment (<prefix>-<task>-<hash>-gpu-vm).
  required_providers {
    google = { source = "hashicorp/google", version = "~> 7.0" }
  }
}

provider "google" {
  project = var.gke_project_id
}
