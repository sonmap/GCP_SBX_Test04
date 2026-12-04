FROM gcr.io/google.com/cloudsdktool/cloud-sdk:slim

# ALB step, ARCHIVE/DELETE (task_lifecycle.py), drift check (drift_check.py) and
# the task Git repository (repo_provisioner.py: ssh-keygen for the deploy key).
# Terraform runs in Infrastructure Manager, not in this image.
COPY 03.sandbox_deploy/03.3.gke/requirements.txt /tmp/requirements.txt
COPY 03.sandbox_deploy/03.3.gke/reconcile_postdeploy.py 03.sandbox_deploy/03.3.gke/task_lifecycle.py 03.sandbox_deploy/03.3.gke/drift_check.py 03.sandbox_deploy/03.3.gke/repo_provisioner.py /opt/sandbox/

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates kubectl openssh-client python3-pip google-cloud-cli-gke-gcloud-auth-plugin \
    && pip3 install --no-cache-dir --break-system-packages -r /tmp/requirements.txt \
    && chmod 0555 /opt/sandbox/*.py \
    && rm -rf /var/lib/apt/lists/* /tmp/requirements.txt
