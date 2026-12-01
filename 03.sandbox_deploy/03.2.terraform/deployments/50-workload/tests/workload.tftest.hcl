# Release check of 50-workload (terraform test, Terraform >= 1.7).
# Mock providers: nothing is created and no credentials are needed. The plan
# must succeed for every request shape and name the objects as before.
#   A = one Pod, one container       B = one Pod, several containers
#   C = several Pods (pods mode)     M = migrated task on an existing disk

mock_provider "google" {}

mock_provider "google" {
  alias = "task"
}

mock_provider "kubernetes" {}

override_data {
  target = data.google_container_cluster.sandbox
  values = {
    control_plane_endpoints_config = [{ dns_endpoint_config = [{ endpoint = "gke-test.asia-northeast3.gke.goog", allow_external_traffic = true }] }]
  }
}

variables {
  gke_project_id     = "gcp-sbx-gke01"
  cluster_name       = "gke-sbx-main-an3"
  cluster_location   = "asia-northeast3"
  task_name          = "task01"
  task_project_id    = "gcp-sbx-edp-task01"
  area               = "general"
  namespace          = "sbx-general-task01"
  origin             = "NEW"
  request_id         = "REQ-TEST-0001"
  jupyter_gsa_email  = "sa-task01@gcp-sbx-edp-task01.iam.gserviceaccount.com"
  ksa_name           = "ksa-jupyter-task01"
  running            = true
  cpu                = 4
  memory_gib         = 16
  disk_size_gb       = 100
  zone               = "asia-northeast3-a"
  storage_class      = "standard-rwo"
  hub_config_managed = true
  hub_auth_mode      = "dummy"
  containers = [{
    name      = "jupyter"
    image     = "asia-northeast3-docker.pkg.dev/p/r/jupyter@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    hub_port  = 8000
    host      = "sbx.sonmap.net"
    base_path = "/general/task01/"
  }]
}

run "format_a_one_pod_one_container" {
  command = plan

  assert {
    condition     = output.objects["_single"].deployment == "jupyter" && output.objects["_single"].claim == "data" && output.objects["_single"].service == "jupyter"
    error_message = "containers mode must keep the object names jupyter / data"
  }
  assert {
    condition     = output.replicas == 1
    error_message = "a running task has one replica"
  }
}

run "format_b_one_pod_two_containers" {
  command = plan

  variables {
    pip_packages = ["pandas==2.2.2"]
    containers = [
      { name = "lab", image = "asia-northeast3-docker.pkg.dev/p/r/lab:1", hub_port = 8001, host = "sbx.sonmap.net", base_path = "/general/task01/lab/" },
      { name = "web", image = "asia-northeast3-docker.pkg.dev/p/r/web:1", hub_port = 8000, host = "sbx.sonmap.net", base_path = "/general/task01/web/", cpu = 1, memory_gib = 2 },
    ]
  }

  assert {
    condition     = length(output.objects) == 1 && toset(output.service_ports) == toset(["8000", "8001"])
    error_message = "two containers share one Pod and one Service with two ports"
  }
}

run "format_c_pods" {
  command = plan

  variables {
    containers = []
    pods = [
      {
        name          = "a"
        running       = true
        cpu           = 2
        memory_gib    = 8
        disk_size_gb  = 50
        zone          = "asia-northeast3-a"
        storage_class = "standard-rwo"
        containers = [{
          name      = "jupyter"
          image     = "asia-northeast3-docker.pkg.dev/p/r/j:1"
          hub_port  = 8000
          host      = "sbx.sonmap.net"
          base_path = "/general/task01/a/"
        }]
      },
      {
        name          = "b"
        running       = false
        cpu           = 2
        memory_gib    = 8
        disk_size_gb  = 50
        zone          = "asia-northeast3-a"
        storage_class = "standard-rwo"
        containers = [{
          name      = "jupyter"
          image     = "asia-northeast3-docker.pkg.dev/p/r/j:1"
          hub_port  = 8000
          host      = "sbx.sonmap.net"
          base_path = "/general/task01/b/"
        }]
      },
    ]
  }

  assert {
    condition     = output.objects["a"].deployment == "jupyter-a" && output.objects["b"].claim == "data-b" && !contains(keys(output.objects), "_single")
    error_message = "pods mode names objects jupyter-<pod> / data-<pod>"
  }
  assert {
    condition     = output.replicas == 1
    error_message = "only running Pods count"
  }
}

run "migrated_existing_disk" {
  command = plan

  variables {
    origin             = "MIGRATED"
    existing_disk      = "disk-20261201-123837"
    storage_class      = "sbx-static-pd"
    hub_config_managed = false
  }

  assert {
    condition     = output.objects["_single"].claim == "data"
    error_message = "a migrated task mounts its existing disk through the claim data"
  }
}
