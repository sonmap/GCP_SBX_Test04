# 05 · 기존 VM 과제 이전

VM 의 **data 디스크를 통째로** GKE 프로젝트로 옮기고, 같은 이미지 · 같은 서비스 계정으로 Pod 를 띄웁니다. 이전도 요청 JSON(`origin: MIGRATED`)으로 실행하므로, 이전 뒤의 중지 · 증설은 신규 과제와 같은 경로를 탑니다.

```mermaid
flowchart LR
    P["00 · 사전 점검<br/>이미지 · push · 홈 디스크 · 권한"] --> I["01 · 조사<br/>VM · 디스크 · SA"]
    I --> S["02 · VM 중지 → 스냅샷<br/>→ GKE 프로젝트에 디스크"]
    S --> R["03 · 요청 JSON 생성"]
    R --> D["03.sandbox_deploy<br/>2~4번 실행"]
    D --> V["04 · 확인"]
    V -.문제.-> B["되돌리기<br/>running:false → VM 기동"]
```

| 스크립트 | 하는 일 | 변경 |
|---|---|---|
| `00_precheck.py` | VM 1대 사전 점검: 과제 이미지 (`2.3-과제코드` · `-merged` · `-needs-merge`) · 마지막 push · `/home/jupyter` 디스크 · 권한 차이 · 시작 스크립트의 `--add-host` · `-e` → 요청 제안값 | 없음 (조회) |
| `01_inventory.sh` | 과제 프로젝트들의 VM · data 디스크 · 서비스 계정을 CSV 로 | 없음 (조회) |
| `02_snapshot_to_disk.sh` | VM 중지 → 스냅샷 → GKE 프로젝트에 디스크 생성 | VM 중지, 스냅샷 · 디스크 생성 |
| `03_make_request.py` | 과제 요청 JSON 생성 | 없음 |
| `04_verify.sh` | PVC · Pod · Workload Identity · 홈 디렉터리 · 로그인 화면 | 없음 (조회) |

기존 VM startup-script 를 Pod 로 옮길 때의 적용 포인트 (과제별 이미지 · 디스크 · 로그인 · GPU · 권한 · docker/airflow 계정) 는 [vm-startup-to-pod.md](vm-startup-to-pod.md) 참고.

## 이전 전 준비 · 과제 프로젝트 권한 (과제마다 한 번)

신규 과제는 `10-project` 단계가 자동화 계정 권한을 넣습니다. **이전 과제는 프로젝트가 이미 있으므로 아래 세 가지를 과제 프로젝트마다 한 번 부여합니다.**

| 받는 주체 | 과제 프로젝트에서 필요한 권한 | 이유 |
|---|---|---|
| Terraform 실행 계정 (`tf-manager` 또는 `WI_IMPERSONATE_SA`) | 과제 서비스 계정에 `roles/iam.serviceAccountAdmin` | Workload Identity 바인딩 추가 |
| GKE 노드 서비스 계정 | 과제 이미지 저장소에 `roles/artifactregistry.reader` | Pod 이미지 받기 |
| 디스크를 만드는 계정 | `roles/compute.storageAdmin` (스냅샷 생성 · 읽기) | 스냅샷 → GKE 프로젝트 디스크 |

```bash
# 실행 위치: infra-son01 | 대상: 과제 프로젝트 | 실행 계정: 과제 프로젝트 IAM 관리자
export TF_MANAGER="tf-manager@gcp-sbx-gke01.iam.gserviceaccount.com"
export TASK_PROJECT="<과제 프로젝트>"
export TASK_GSA="<과제 서비스 계정 이메일>"
gcloud iam service-accounts add-iam-policy-binding "${TASK_GSA}" --project="${TASK_PROJECT}" \
  --member="serviceAccount:${TF_MANAGER}" --role=roles/iam.serviceAccountAdmin
```

## 과제 1개 이전

```bash
# 사전 점검 (FAIL 이면 해결 후 다시). --ssh: IAP 로 VM 안 /home/jupyter 확인 · 안 되면 --guest-output
./05.migration/00_precheck.py --project gcp-sbx-edp-rsch --vm vm-sbx-rsch-notebook-4 --zone asia-northeast3-a \
  --gsa sa-sbx-rsch-notebook-1-user@gcp-sbx-edp-rsch.iam.gserviceaccount.com --ssh --deep

./05.migration/01_inventory.sh projects.txt > inventory.csv

./05.migration/02_snapshot_to_disk.sh rsch gcp-sbx-edp-rsch vm-sbx-rsch-notebook-4 \
  asia-northeast3-a <data 디스크 이름> gcp-sbx-gke01

./05.migration/03_make_request.py --defaults 05.migration/defaults.example.json \
  --task rsch --project gcp-sbx-edp-rsch --area general \
  --gsa sa-sbx-rsch-notebook-1-user@gcp-sbx-edp-rsch.iam.gserviceaccount.com \
  --disk disk-sbx-rsch-data --zone asia-northeast3-a --size-gb 100 \
  --image "<저장소>/<이미지>@sha256:<digest>" > .local/REQ-MIG-RSCH.json
```

이후 [03.sandbox_deploy 2~4번](../03.sandbox_deploy/README.md#3-게시와-실행)을 실행하고 확인합니다.

```bash
./05.migration/04_verify.sh sbx-general-rsch rsch \
  sa-sbx-rsch-notebook-1-user@gcp-sbx-edp-rsch.iam.gserviceaccount.com \
  https://sbx.sonmap.net/general/rsch/
```

## 디스크가 이미 준비된 1건 이전 (한 번에)

스냅샷 → GKE 프로젝트 디스크를 이미 만들어 둔 경우 `03.sandbox_deploy/migrate-task.sh` 하나로 점검 · 요청 JSON · 제출을 함. 이미지에 jupyterhub 가 없으면(base-notebook 계열) 이미지의 `jupyter lab` 을 base_url · 포트에 맞춰 실행하는 방식(`hub_config: IMAGE`)으로 자동 선택. 절차는 [04.tests/e2e-test T16](../04.tests/e2e-test/README.md#t16-기존-vm-과제-이전-migrated--데이터-디스크--pv).

`04_verify.sh` 의 Workload Identity · `hub/login` 확인은 MANAGED 방식 기준임. IMAGE 방식은 T16-4 확인 명령을 씀.

### 사전 점검 판정 (`00_precheck.py`)

| 항목 | OK | WARN (확인 후 결정) | FAIL (해결 후 이전) |
|---|---|---|---|
| A1 · A3 과제 이미지 | `2.3-과제코드` 또는 `-merged` | 공용 `2.3` 만 있음 | `-needs-merge` 만 있음 · 이미지 없음 |
| A2 마지막 push | 마지막 부팅 때 push 됨 | 실행 중 · push 뒤 30분 넘게 사용 | 마지막 부팅의 push 없음 |
| B1 · B2 `/home/jupyter` | 첫 데이터 디스크 최상위 | 다른 데이터 디스크 · 하위 폴더 (subPath) | 부팅 디스크 |
| E1 권한 | 노트북 계정 = VM 계정 · 역할 차이 없음 | 노트북 계정에 없는 역할 (부여 명령 출력) | — |
| C7 · C8 · C9 시작 스크립트 | 추가 설정 없음 | `--add-host` · `-e` · 호스트 이름 사용 → 제안값 검토 | — |

VM 안 확인 명령 (`--ssh` 가 안 될 때 VM 에서 실행해 파일로 저장 → `--guest-output 파일`):

```bash
# 실행 위치: 노트북 VM (QueryPie 등) | 대상: /home/jupyter | 실행 계정: VM 사용자
findmnt -no SOURCE,TARGET -T /home/jupyter; echo ---; ls -l /dev/disk/by-id/ | grep -E ' google-' | awk '{print $9, $11}'; echo ---; df -P /home/jupyter | tail -1
```

디스크가 준비된 뒤 `migrate-task.sh` 에 `--task-code 과제코드` 를 주면 `--image` 없이 같은 규칙으로 과제 이미지 digest 를 고정함. 시작 스크립트 제안값은 `--env 이름=값` · `--host IP=호스트` · `--hostname 이름` 으로 넘김.

## 지켜야 할 것

- **VM 과 원본 디스크는 지우지 않습니다.** 되돌릴 때는 Pod 를 중지(`running: false`)하고 VM 을 켭니다. 그 사이 Pod 에서 쓴 데이터는 VM 에 없습니다.
- **VM 과 Pod 를 동시에 켜지 않습니다.** 디스크가 서로 다른 복사본이라 내용이 갈라집니다.
- 디스크는 **클러스터 프로젝트 · 같은 영역(zone)** 에 있어야 붙습니다.
- VM 이 여러 대이거나 data 디스크가 여러 개인 과제는 `inventory.csv` 에서 먼저 골라내 따로 판단합니다.
- 1개 → 10개 → 묶음 순서로 늘립니다.
