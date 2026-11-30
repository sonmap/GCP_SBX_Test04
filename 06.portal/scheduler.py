"""Start/stop by schedule. Run every few minutes (systemd timer):

    python3 scheduler.py            # act
    python3 scheduler.py --dry-run  # only print what would be started / stopped

It reads the task list from the Provisioner, works out which tasks reached their
start or stop time (workload.schedule; default stop from the portal config) and
submits one SCALE request for each direction."""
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


if __name__ == "__main__":
    configuration = load_config()
    database = Database()
    database.init()
    outcome = run(configuration, database, Provisioner(configuration), dry_run="--dry-run" in sys.argv)
    print(f"start: {outcome['start']}\nstop: {outcome['stop']}")
