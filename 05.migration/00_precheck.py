#!/usr/bin/env python3
"""Pre-migration check of one notebook VM (improvements 8 · 9). Read-only.

    ./05.migration/00_precheck.py --project gcp-sbx-edp-rsch --vm vm-sbx-rsch-notebook-4 \
        --zone asia-northeast3-a [--task-code rsch] [--gsa <notebook SA>] [--ssh | --guest-output FILE] [--deep]
    ./05.migration/00_precheck.py image --task-code rsch      # only the image (used by migrate-task.sh)

What it checks (vm-startup-to-pod.md):
  A1 · A3  task image   lguplus-deeplearning:2.3-<code>, -merged, -needs-merge -> the digest to use
  A2       last push    the VM commits at stop and pushes at the next boot: image time vs VM start / stop
  B1 · B2  /home/jupyter which disk holds it (boot disk = data left behind) and whether it is the top
                        of that disk (else subPath)                      needs --ssh or --guest-output
  E1       permissions  roles of the VM service account the notebook service account lacks
                        (project; with --deep every resource, via Cloud Asset)
  C7 · C8 · C9          --add-host, -e DLK_* and hostname from the startup script -> request values
Verdicts: OK · WARN (look, then decide) · FAIL (fix before moving). Exit code 1 when a check FAILs.
Nothing is changed anywhere.
"""
import argparse
import json
import re
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone

DEFAULT_IMAGE = "asia-northeast3-docker.pkg.dev/gcp-prod-edp-edge/dlk/lguplus-deeplearning"
DEFAULT_BASE_TAG = "2.3"
GUEST_COMMAND = ("findmnt -no SOURCE,TARGET -T /home/jupyter; echo ---; "
                 "ls -l /dev/disk/by-id/ | grep -E ' google-' | awk '{print $9, $11}'; echo ---; "
                 "df -P /home/jupyter | tail -1")
PUSH_ONLY_SESSION = timedelta(minutes=30)


# ------------------------------------------------------------------ helpers
class Gcloud:
    def __init__(self, flags: list[str]):
        self.flags = flags

    def json(self, *args, check=True):
        result = subprocess.run(["gcloud", *args, *self.flags, "--format=json"], capture_output=True, text=True)
        if result.returncode:
            if check:
                raise RuntimeError(f"gcloud {' '.join(args[:4])}: {result.stderr.strip()[-400:]}")
            return None
        return json.loads(result.stdout or "null")

    def text(self, *args):
        result = subprocess.run(["gcloud", *args, *self.flags], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f"gcloud {' '.join(args[:4])}: {result.stderr.strip()[-400:]}")
        return result.stdout


def parse_time(value: str) -> datetime | None:
    if not value:
        return None
    value = re.sub(r"\.(\d{6})\d*", r".\1", value.replace("Z", "+00:00"))
    return datetime.fromisoformat(value)


def report(rows: list[tuple[str, str, str, str]]) -> None:
    width = max(len(row[1]) for row in rows) if rows else 10
    for verdict, item, detail, action in rows:
        print(f"[{verdict:4}] {item:<{width}}  {detail}")
        if action:
            print(f"{'':7}{'':<{width}}  → {action}")


# ------------------------------------------------------------------ A1 · A3 task image
def pick_image(tags: dict[str, dict], task_code: str, base_tag: str = DEFAULT_BASE_TAG) -> dict:
    """tags: tag -> {"digest", "updated"}. Returns the tag to use and why.
    -merged present  : the cleaned image the next boot would switch to (newest)
    -needs-merge only: layer clean-up pending (VM rule: 100+ layers or disk 80%+) -> FAIL
    2.3-<code>       : the task image
    none             : only the shared 2.3 -> the task's own changes are not there"""
    task_tag = f"{base_tag}-{task_code}"
    if f"{task_tag}-merged" in tags:
        return {"verdict": "OK", "tag": f"{task_tag}-merged", **tags[f"{task_tag}-merged"],
                "detail": "층 정리된 이미지(-merged)가 최신"}
    if f"{task_tag}-needs-merge" in tags:
        return {"verdict": "FAIL", "tag": f"{task_tag}-needs-merge", **tags[f"{task_tag}-needs-merge"],
                "detail": "층 정리 대기(-needs-merge)", "action": "층 정리 후 -merged 가 생기면 다시 점검"}
    if task_tag in tags:
        return {"verdict": "OK", "tag": task_tag, **tags[task_tag], "detail": "과제 이미지"}
    if base_tag in tags:
        return {"verdict": "WARN", "tag": base_tag, **tags[base_tag], "detail": f"{task_tag} 없음 · 공용 {base_tag} 만 있음",
                "action": "과제원이 설치한 apt · conda · R 변경은 없음 (VM 에서 push 된 적 없는 과제인지 확인)"}
    return {"verdict": "FAIL", "tag": "", "digest": "", "updated": "", "detail": f"{task_tag} · {base_tag} 모두 없음",
            "action": "이미지 저장소 · 과제코드 확인"}


def image_tags(gcloud: Gcloud, image: str, task_code: str, base_tag: str) -> dict[str, dict]:
    wanted = {base_tag, f"{base_tag}-{task_code}", f"{base_tag}-{task_code}-merged", f"{base_tag}-{task_code}-needs-merge"}
    found = {}
    for item in gcloud.json("artifacts", "docker", "images", "list", image, "--include-tags",
                            f"--filter=tags:{base_tag}-{task_code} OR tags:{base_tag}"):
        tags = item.get("tags") or []
        tags = [tag.strip() for tag in tags.split(",")] if isinstance(tags, str) else tags
        for tag in tags:
            if tag in wanted:
                found[tag] = {"digest": item.get("version", ""), "updated": item.get("updateTime", "")}
    return found


# ------------------------------------------------------------------ A2 last push
def push_verdict(pushed: datetime | None, vm: dict) -> tuple[str, str, str]:
    """The VM commits the container at stop and pushes it at the next boot."""
    start, stop = parse_time(vm.get("lastStartTimestamp", "")), parse_time(vm.get("lastStopTimestamp", ""))
    detail = f"이미지 {pushed:%Y-%m-%d %H:%M} · 기동 {start:%Y-%m-%d %H:%M}" if pushed and start else "시각 정보 부족"
    if pushed is None or start is None:
        return "WARN", detail, "VM 기동 · 이미지 시각을 직접 확인"
    if vm.get("status") == "RUNNING":
        if pushed < start:
            return "FAIL", detail + " · 실행 중 · 이번 부팅 push 없음", "push 로그 확인 (부팅 스크립트) · 사용 종료 후 중지→기동→push 확인→중지"
        return "WARN", detail + " · 실행 중", "사용 종료 공지 → 중지(commit) → 기동(push) → push 확인 → 중지 순서로 마지막 상태를 올림"
    if pushed < start:
        return "FAIL", detail + " · 마지막 부팅의 push 가 없음", "VM 을 한 번 기동해 push 완료 확인 (또는 VM 에서 docker push) 후 다시 점검"
    if stop and stop - pushed > PUSH_ONLY_SESSION:
        return ("WARN", detail + f" · 중지 {stop:%Y-%m-%d %H:%M} (push 뒤 {int((stop - pushed).total_seconds() // 60)}분 사용)",
                "push 뒤 사용한 변경은 commit 만 되고 AR 에 없음 → 한 번 더 기동해 push 확인")
    return "OK", detail + " · 마지막 부팅 때 push 됨", ""


# ------------------------------------------------------------------ B1 · B2 /home/jupyter
def disk_location(guest_output: str, vm: dict) -> tuple[str, str, str, str]:
    """guest_output = GUEST_COMMAND run on the VM. Returns verdict, detail, action, disk."""
    parts = guest_output.split("---")
    if len(parts) < 2:
        return "WARN", "VM 안 결과를 읽지 못함", f"VM 에서 실행: {GUEST_COMMAND}", ""
    source, _, target = parts[0].strip().partition(" ")
    target = target.strip()
    device_by_link = {}
    for line in parts[1].strip().splitlines():
        name, _, link = line.strip().partition(" ")
        if name.startswith("google-") and link:
            # google-<device>-part1 -> the partition of disk <device>
            device_by_link.setdefault(link.rsplit("/", 1)[-1], re.sub(r"-part\d+$", "", name[len("google-"):]))
    base = source.rsplit("/", 1)[-1]
    device = device_by_link.get(base) or device_by_link.get(re.sub(r"p?\d+$", "", base))
    disks = {disk.get("deviceName"): disk for disk in vm.get("disks", [])}
    disk = disks.get(device)
    if disk is None:
        return "WARN", f"{source} → 디스크를 찾지 못함", "lsblk 로 직접 확인", ""
    name = disk.get("source", "").rsplit("/", 1)[-1]
    if disk.get("boot"):
        return ("FAIL", f"/home/jupyter 가 부팅 디스크 {name} 에 있음",
                "이전 도구는 데이터 디스크만 가져감 → 홈 데이터를 데이터 디스크로 옮기거나 부팅 디스크 스냅샷을 따로 처리", name)
    data = [item for item in vm.get("disks", []) if not item.get("boot")]
    first = data[0].get("source", "").rsplit("/", 1)[-1] if data else ""
    detail = f"데이터 디스크 {name} ({source} · 마운트 {target})"
    if target != "/home/jupyter":
        sub = "/home/jupyter"[len(target):].lstrip("/") if "/home/jupyter".startswith(target.rstrip("/") + "/") else ""
        return ("WARN", detail + f" · 디스크 안 하위 폴더 {sub or '(바인드)'}",
                "Pod 는 디스크 최상위를 /home/jupyter 에 붙임 → subPath 필요 (B2 · 미구현)", name)
    if name != first:
        return "WARN", detail + f" · 첫 데이터 디스크({first})가 아님", f"02_snapshot_to_disk.sh 에 {name} 을 지정", name
    return "OK", detail, "", name


# ------------------------------------------------------------------ E1 roles
def project_roles(policy: dict, member: str) -> set[str]:
    return {binding["role"] for binding in policy.get("bindings", [])
            if member in binding.get("members", []) and not binding.get("condition")}


def missing_roles(policy: dict, vm_sa: str, notebook_sa: str) -> list[str]:
    return sorted(project_roles(policy, f"serviceAccount:{vm_sa}") - project_roles(policy, f"serviceAccount:{notebook_sa}"))


def resource_roles(results: list[dict], member: str) -> set[tuple[str, str]]:
    """Cloud Asset search-all-iam-policies results -> (resource, role) of the member."""
    found = set()
    for item in results or []:
        for binding in item.get("policy", {}).get("bindings", []):
            if member in binding.get("members", []):
                found.add((item.get("resource", ""), binding.get("role", "")))
    return found


# ------------------------------------------------------------------ C7 · C8 · C9 startup script
def startup_values(script: str) -> dict:
    """--add-host and -e values of the VM startup script, as request fields to review."""
    hosts = re.findall(r"--add-host[= ]['\"]?([A-Za-z0-9.-]+):([0-9]{1,3}(?:\.[0-9]{1,3}){3})", script)
    env = re.findall(r"(?:^|\s)-e\s+['\"]?([A-Z_][A-Z0-9_]*)=([^\s'\"]*)", script)
    aliases: dict[str, list[str]] = {}
    for host, ip in hosts:
        if host not in aliases.setdefault(ip, []):
            aliases[ip].append(host)
    return {"host_aliases": [{"ip": ip, "hostnames": names} for ip, names in aliases.items()],
            "env": dict(env), "uses_hostname": bool(re.search(r"\bhostname\b|HOSTNAME", script))}


def metadata_value(vm: dict, key: str) -> str:
    return next((item.get("value", "") for item in vm.get("metadata", {}).get("items", []) if item.get("key") == key), "")


# ------------------------------------------------------------------ main
def run_image(args, gcloud: Gcloud) -> dict:
    tags = image_tags(gcloud, args.image, args.task_code, args.base_tag)
    picked = pick_image(tags, args.task_code, args.base_tag)
    picked["reference"] = f"{args.image}@{picked['digest']}" if picked.get("digest") else ""
    return picked


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", nargs="?", choices=["all", "image"], default="all")
    parser.add_argument("--project", help="task project (VM)")
    parser.add_argument("--vm")
    parser.add_argument("--zone")
    parser.add_argument("--task-code", help="과제코드 (SBXCD). 생략하면 VM 이름에서 vm-sbx-<code>-… 로 추정")
    parser.add_argument("--gsa", help="Pod 가 쓸 노트북 서비스 계정 (생략 = VM 서비스 계정 그대로)")
    parser.add_argument("--image", default=DEFAULT_IMAGE, help=f"과제 이미지 경로 (기본 {DEFAULT_IMAGE})")
    parser.add_argument("--base-tag", default=DEFAULT_BASE_TAG)
    parser.add_argument("--ssh", action="store_true", help="gcloud compute ssh --tunnel-through-iap 로 VM 안 확인")
    parser.add_argument("--guest-output", help="VM 안에서 받은 결과 파일 (명령은 --help 의 B1 참고)")
    parser.add_argument("--deep", action="store_true", help="자원 단위 권한까지 비교 (Cloud Asset API)")
    parser.add_argument("--impersonate", help="gcloud --impersonate-service-account")
    parser.add_argument("--json", action="store_true", help="결과를 JSON 으로")
    args = parser.parse_args(argv)
    gcloud = Gcloud([f"--impersonate-service-account={args.impersonate}"] if args.impersonate else [])

    if args.mode == "image":
        if not args.task_code:
            parser.error("image needs --task-code")
        picked = run_image(args, gcloud)
        print(json.dumps(picked, ensure_ascii=False) if args.json else picked["reference"])
        return 0 if picked["verdict"] != "FAIL" else 1

    for name in ("project", "vm", "zone"):
        if not getattr(args, name):
            parser.error(f"--{name.replace('_', '-')} is required")
    vm = gcloud.json("compute", "instances", "describe", args.vm, f"--project={args.project}", f"--zone={args.zone}")
    if not args.task_code:
        match = re.match(r"vm-sbx-([a-z0-9]+)-", args.vm)
        args.task_code = match.group(1) if match else args.vm
    vm_sa = (vm.get("serviceAccounts") or [{}])[0].get("email", "")
    notebook_sa = args.gsa or vm_sa
    rows, result = [], {"vm": args.vm, "task_code": args.task_code}

    # A1 · A3 image, A2 push
    try:
        picked = run_image(args, gcloud)
        rows.append((picked["verdict"], "A1·A3 과제 이미지", f"{picked.get('tag') or '-'} {picked['detail']}"
                     + (f" · {picked['digest'][:19]}" if picked.get("digest") else ""), picked.get("action", "")))
        result["image"] = picked
        verdict, detail, action = push_verdict(parse_time(picked.get("updated", "")), vm)
        rows.append((verdict, "A2 마지막 push", detail, action))
    except RuntimeError as error:
        rows.append(("WARN", "A1·A3 과제 이미지", str(error), "이미지 저장소 읽기 권한 확인 (artifactregistry.reader)"))

    # B1 · B2 /home/jupyter
    guest = ""
    if args.guest_output:
        guest = open(args.guest_output, encoding="utf-8").read()
    elif args.ssh:
        try:
            guest = gcloud.text("compute", "ssh", args.vm, f"--project={args.project}", f"--zone={args.zone}",
                                "--tunnel-through-iap", f"--command={GUEST_COMMAND}")
        except RuntimeError as error:
            rows.append(("WARN", "B1 /home/jupyter", f"VM 접속 실패: {error}", "QueryPie 등으로 VM 에서 직접 실행"))
    if guest:
        verdict, detail, action, disk = disk_location(guest, vm)
        rows.append((verdict, "B1·B2 /home/jupyter", detail, action))
        result["data_disk"] = disk
    elif not args.ssh:
        rows.append(("WARN", "B1 /home/jupyter", "VM 안 확인 안 함",
                     f"--ssh 또는 VM 에서 실행 후 --guest-output: {GUEST_COMMAND}"))

    # E1 roles
    if notebook_sa == vm_sa:
        rows.append(("OK", "E1 권한", f"노트북 계정 = VM 계정 ({vm_sa}) · 권한 동일", ""))
    else:
        policy = gcloud.json("projects", "get-iam-policy", args.project)
        lacking = missing_roles(policy, vm_sa, notebook_sa)
        commands = "; ".join(f"gcloud projects add-iam-policy-binding {args.project} "
                             f"--member=serviceAccount:{notebook_sa} --role={role}" for role in lacking)
        rows.append(("WARN" if lacking else "OK", "E1 권한 (프로젝트)",
                     f"VM 계정에만 있는 역할 {lacking}" if lacking else "VM 계정 역할을 모두 가짐", commands))
        if args.deep:
            searched = {}
            for sa in (vm_sa, notebook_sa):
                searched[sa] = gcloud.json("asset", "search-all-iam-policies", f"--scope=projects/{args.project}",
                                           f"--query=policy:serviceAccount:{sa}", check=False)
            if searched[vm_sa] is None:
                rows.append(("WARN", "E1 권한 (자원)", "Cloud Asset 검색 실패", "cloudasset API · 권한 확인"))
            else:
                extra = sorted(resource_roles(searched[vm_sa], f"serviceAccount:{vm_sa}")
                               - {(resource, role) for resource, role in resource_roles(
                                   searched[notebook_sa] or [], f"serviceAccount:{notebook_sa}")})
                rows.append(("WARN" if extra else "OK", "E1 권한 (자원)",
                             f"VM 계정에만 있는 자원 권한 {len(extra)}건: " + ", ".join(f"{r.rsplit('/', 1)[-1]}={role}" for r, role in extra[:10])
                             if extra else "버킷 · 데이터셋 권한 차이 없음", ""))
    scopes = (vm.get("serviceAccounts") or [{}])[0].get("scopes", [])
    if scopes and "https://www.googleapis.com/auth/cloud-platform" not in scopes:
        rows.append(("WARN", "E1 VM 접근 범위", "VM 은 접근 범위(scope)로 제한됨 · Pod 는 범위 제한 없음",
                     "Pod 에서 VM 보다 넓게 접근 가능 → 역할로 제한되는지 확인"))

    # C7 · C8 · C9 startup script
    script = metadata_value(vm, "startup-script")
    values = startup_values(script) if script else {"host_aliases": [], "env": {}, "uses_hostname": False}
    result["suggest"] = {"hostname": vm.get("hostname", args.vm).split(".")[0][:63], **values}
    if script:
        rows.append(("OK" if not (values["host_aliases"] or values["env"]) else "WARN", "C7·C8 시작 스크립트",
                     f"--add-host {len(values['host_aliases'])}건 · -e {len(values['env'])}건",
                     "아래 제안값을 요청 JSON (host_aliases · containers[].env) 에 검토 후 반영" if values["host_aliases"] or values["env"] else ""))
        if values["uses_hostname"]:
            rows.append(("WARN", "C9 hostname", "시작 스크립트가 호스트 이름을 씀",
                         f"workload.hostname={result['suggest']['hostname']} 지정 검토"))
    else:
        rows.append(("WARN", "C7·C8 시작 스크립트", "metadata startup-script 없음 (startup-script-url 등)", "스크립트 위치 확인"))

    result["rows"] = [dict(zip(("verdict", "item", "detail", "action"), row)) for row in rows]
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"== {args.vm} ({args.project} · {args.zone}) · 과제코드 {args.task_code} · VM 계정 {vm_sa}")
        report(rows)
        print("\n== 요청 JSON 제안값 (검토 후 사용)")
        print(json.dumps(result["suggest"], ensure_ascii=False, indent=2))
        if result.get("image", {}).get("reference"):
            print(f"\n이미지: {result['image']['reference']}")
            print("migrate-task.sh: --image " + shlex.quote(result["image"]["reference"]))
        if result.get("data_disk"):
            print(f"02_snapshot_to_disk.sh 의 DATA_DISK: {result['data_disk']}")
    return 1 if any(row[0] == "FAIL" for row in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
