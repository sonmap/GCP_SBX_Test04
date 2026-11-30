# Shared by the helper scripts in this folder (source it, do not run it).
# Sets the platform names and PROVISIONER_URL / ID_TOKEN for calling Cloud Run
# the way the portal does (as sbx-manager).
SBX_GKE_PROJECT="gcp-sbx-gke01"
REGION="asia-northeast3"
ADMIN_ACCOUNT="${ADMIN_ACCOUNT:-user01@sonmap.net}"
TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
CALLER_SA="${CALLER_SA:-sbx-manager@gcp-sbx-gke01.iam.gserviceaccount.com}"
BUNDLE_BUCKET="gcp-sbx-gke01-sbxtest01-bundles"
REQUEST_BUCKET="gcp-sbx-gke01-sbxtest01-requests"

PROVISIONER_URL="$(gcloud run services describe run-sbxtest01-provisioner --project="${SBX_GKE_PROJECT}" \
  --region="${REGION}" --account="${ADMIN_ACCOUNT}" --impersonate-service-account="${TF_MANAGER}" \
  --format='value(status.url)' 2>/dev/null)"
[ -n "${PROVISIONER_URL}" ] || { echo "Cloud Run 주소를 찾지 못했습니다 (run-sbxtest01-provisioner)"; exit 1; }
ID_TOKEN="$(gcloud auth print-identity-token --account="${ADMIN_ACCOUNT}" \
  --impersonate-service-account="${CALLER_SA}" --audiences="${PROVISIONER_URL}" 2>/dev/null)"
[ -n "${ID_TOKEN}" ] || { echo "ID 토큰 발급 실패: ${ADMIN_ACCOUNT} 가 ${CALLER_SA} 를 가장할 수 있는지 확인하세요"; exit 1; }
