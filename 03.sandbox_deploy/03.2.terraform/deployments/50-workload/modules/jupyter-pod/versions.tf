terraform {
  required_version = ">= 1.5.7, < 2.0.0"
  required_providers {
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.35" }
  }
}
