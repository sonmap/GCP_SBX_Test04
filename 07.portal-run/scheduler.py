"""Start/stop by schedule. On Cloud Run, Cloud Scheduler calls POST /internal/schedule
every 5 minutes (app.py), which runs `run` and then `housekeeping` below.
For a check from a PC (same rules, nothing sent):

    PORTAL_BUCKET=<포탈 버킷> python3 scheduler.py --dry-run

It reads the task list from the Provisioner, works out which tasks reached their
start or stop time (workload.schedule; default stop from the portal config) and
submits one SCALE request for each direction. "Done today" is an empty marker
object in the portal bucket (schedule/<day>/<task>-<kind>).

Each run also calls POST /tick on the Provisioner: queued deployments (WAITING)
are started when there is room, and finished requests are announced on the
Pub/Sub topic (NOTIFY_TOPIC). Then the portal reads the state of its open requests."""
import sys
from datetime import datetime, timezone

import documents
from app import load_config
from db import Database
from provisioner import Provisioner

SCHEDULER_USER = "scheduler@portal.local"


def run(config: dict, db: Database, backend, now: datetime | None = None, dry_run: bool = False) -> dict:
    now = now or datetime.now(timezone.utc)
    summaries = backend.get("/tasks")["tasks"]
    due = documents.due_actions(summaries, now, config.get("default_stop", ""),
                                config.get("timezone", "Asia/Seoul"), db.schedule_done)
    by_task = {item["task"]: item for item in summaries}
    for kind, tasks in due.items():
        if not tasks or dry_run:
            continue
        payload = documents.scale_document(tasks, None, kind == "start", SCHEDULER_USER, f"schedule {kind}")
        code, body = backend.submit(payload)
        status = body.get("status", "REJECTED") if code in (200, 202) else "REJECTED"
        db.add_request(payload, SCHEDULER_USER, status, f"예약 {'시작' if kind == 'start' else '종료'}", body)
        results = {item["task"]: item["result"] for item in body.get("tasks", [])}
        for task in tasks:
            # A task that failed is tried again on the next run.
            if results.get(task) in ("OK", "UNCHANGED"):
                schedule = by_task[task].get("schedule") or {}
                day = documents.local_day(now, schedule.get("timezone", config.get("timezone", "Asia/Seoul")))
                db.mark_schedule(task, day, kind, payload["request_id"])
    return due


def housekeeping(db: Database, backend) -> dict:
    """POST /tick, then refresh every open request (WAITING / RUNNING ...)."""
    code, body = backend.call("POST", "/tick", None)
    refreshed = 0
    for row in db.open_requests():
        request_id = row["request_id"]
        try:
            status = backend.get(f"/requests/{request_id}")
        except Exception:
            continue
        if status.get("status") and status["status"] not in ("NOT_FOUND", "UPLOADED"):
            db.update_request(request_id, status["status"], status)
            refreshed += 1
    return {"tick": code, "started": len(body.get("started", [])), "notified": body.get("notified", 0),
            "refreshed": refreshed}


if __name__ == "__main__":
    configuration = load_config()
    database = Database(name=configuration.get("portal_bucket", ""))
    database.init()
    provisioner = Provisioner(configuration)
    outcome = run(configuration, database, provisioner, dry_run="--dry-run" in sys.argv)
    print(f"start: {outcome['start']}\nstop: {outcome['stop']}")
    if "--dry-run" not in sys.argv:
        try:
            print(f"housekeeping: {housekeeping(database, provisioner)}")
        except Exception as error:  # the schedule must not fail because of it
            print(f"housekeeping skipped: {error}")
