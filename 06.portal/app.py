"""Sandbox portal: the screen in front of the Provisioner.

Everything a member or an operator does here becomes one request JSON
(schema 2.1) that is uploaded to the request bucket and handed to Cloud Run:
  create a task, change size / image / packages / schedule / members,
  start and stop (one task, selected tasks, all tasks), build an image,
  request a GPU VM, and follow the result of every request."""
import json
from datetime import datetime, timedelta, timezone
import os
import re
import secrets
from urllib.parse import quote
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

import api_spec
import documents
import migration
from db import FINAL_STATUSES, SCHEMA as DB_SCHEMA_SQL, Database
from provisioner import Provisioner, ProvisionerError

HERE = Path(__file__).parent


def load_config() -> dict:
    path = Path(os.environ.get("PORTAL_CONFIG", HERE / "config.json"))
    return json.loads(path.read_text(encoding="utf-8"))


def create_app(config: dict | None = None, database: Database | None = None, provisioner=None) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("PORTAL_SECRET_KEY") or secrets.token_hex(32)
    config = config or load_config()
    db = database or Database()
    db.init()
    backend = provisioner or Provisioner(config)
    app.config.update(PORTAL=config, DB=db, BACKEND=backend)

    # ------------------------------------------------------------------ session
    def current_user() -> dict | None:
        return db.user(session["email"]) if "email" in session else None

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                return redirect(url_for("login", next=request.path))
            if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
                abort(400, "invalid form token")
            return view(user, *args, **kwargs)
        return wrapper

    def admin_required(view):
        @wraps(view)
        def wrapper(user, *args, **kwargs):
            if user["role"] != "admin":
                abort(403)
            return view(user, *args, **kwargs)
        return login_required(wrapper)

    @app.context_processor
    def inject():
        return {"user": current_user(), "csrf": session.get("csrf", ""), "portal": config,
                "final_statuses": FINAL_STATUSES, "days": documents.DAYS}

    def visible(user: dict, row: dict) -> bool:
        return user["role"] == "admin" or user["email"] in row["members"]

    def task_row(user: dict, task: str) -> dict:
        row = next((item for item in db.tasks() if item["task"] == task), None)
        if row is None or not visible(user, row):
            abort(404)
        return row

    # ------------------------------------------------------------------ platform calls
    def sync_tasks() -> None:
        summaries = backend.get("/tasks")["tasks"]
        members = {}
        for item in summaries:
            members[item["task"]] = backend.get(f"/tasks/{item['task']}")["document"]["identity"].get("members", [])
        db.replace_tasks(summaries, members)

    def submit(payload: dict, user: dict, note: str):
        """Upload + call, and keep the request in the history whatever the answer."""
        try:
            code, body = backend.submit(payload)
        except ProvisionerError as error:
            code, body = 0, {"error": str(error)}
        if code in (200, 202):
            status = body.get("status", "ACCEPTED")
        else:
            status = "REJECTED"
        db.add_request(payload, user["email"], status, note, body)
        if status == "REJECTED":
            flash(f"요청이 거절되었습니다: {body.get('error', code)}", "error")
        elif status in FINAL_STATUSES:
            flash(f"적용되었습니다 ({status}) · {payload['request_id']}", "ok")
        else:
            flash(f"접수되었습니다 · {payload['request_id']}", "ok")
        return redirect(url_for("request_detail", request_id=payload["request_id"]))

    def refresh_request(request_id: str) -> None:
        try:
            body = backend.get(f"/requests/{request_id}")
        except ProvisionerError:
            return
        if body.get("status") and body["status"] not in ("NOT_FOUND", "UPLOADED"):
            db.update_request(request_id, body["status"], body)

    # ------------------------------------------------------------------ login
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            user = db.user(request.form.get("email", "").strip().lower())
            if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
                session.clear()
                session.update(email=user["email"], csrf=secrets.token_hex(16))
                target = request.args.get("next", "")
                return redirect(target if target.startswith("/") and not target.startswith("//") else url_for("index"))
            flash("이메일 또는 비밀번호가 맞지 않습니다", "error")
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ------------------------------------------------------------------ tasks
    @app.get("/")
    @login_required
    def index(user):
        rows = [row for row in db.tasks() if visible(user, row)]
        today = datetime.now(timezone.utc).date()
        notice = documents.expiring([dict(row["summary"], task=row["task"]) for row in rows], today,
                                    int(config.get("expiry_notice_days", 7)))
        return render_template("tasks.html", rows=rows, expiring=notice)

    @app.post("/sync")
    @login_required
    def sync(user):
        try:
            sync_tasks()
            for item in db.open_requests():
                refresh_request(item["request_id"])
            flash("과제 목록을 새로 읽었습니다", "ok")
        except ProvisionerError as error:
            flash(f"과제 목록을 읽지 못했습니다: {error}", "error")
        return redirect(request.form.get("back") or url_for("index"))

    @app.route("/tasks/new", methods=["GET", "POST"])
    @admin_required
    def task_new(user):
        if request.method == "POST":
            try:
                existing = {row["task"] for row in db.tasks()}
                if request.form.get("task", "").strip() in existing:
                    raise ValueError(f"이미 있는 과제입니다: {request.form['task'].strip()} · "
                                     "과제 화면에서 시작 · 자원 변경을 하세요")
                payload = documents.new_task_document(config, request.form, user["email"], backend.latest_release())
            except (ValueError, KeyError, ProvisionerError) as error:
                flash(str(error), "error")
                return render_template("task_new.html", form=request.form, **image_browser(),
                                       member_domains=documents.member_domains(config),
                               layouts=documents.LAYOUTS)
            return submit(payload, user, "과제 생성")
        return render_template("task_new.html", form={}, **image_browser(),
                               member_domains=documents.member_domains(config),
                               layouts=documents.LAYOUTS)

    def images_or_empty(repository: str = "") -> list[dict]:
        path = "/images" + (f"?repository={quote(repository, safe='')}" if repository else "")
        try:
            return backend.get(path)["images"]
        except ProvisionerError as error:
            if repository:
                flash(f"이미지 목록을 읽지 못했습니다: {error}", "error")
            return []

    def image_browser() -> dict:
        """Repository picker values: every allowed Docker repository and the images of the chosen one."""
        try:
            listing = backend.get("/image-repositories")
        except ProvisionerError:
            listing = {"repositories": [], "errors": []}
        repositories = listing.get("repositories", [])
        chosen = request.args.get("repository") or request.form.get("repository", "")
        if chosen not in {item["repository"] for item in repositories}:
            chosen = next((item["repository"] for item in repositories if item.get("build")), "")
        build = next((item["repository"] for item in repositories if item.get("build")), "")
        return {"repositories": repositories, "repository": chosen, "repository_errors": listing.get("errors", []),
                "images": images_or_empty("" if chosen == build else chosen)}

    @app.get("/tasks/<task>")
    @login_required
    def task_detail(user, task):
        task_row(user, task)
        try:
            current = backend.get(f"/tasks/{task}")
        except ProvisionerError as error:
            flash(f"과제 문서를 읽지 못했습니다: {error}", "error")
            return redirect(url_for("index"))
        resources = None
        if request.args.get("resources"):
            try:
                resources = backend.get(f"/tasks/{task}/resources")
            except ProvisionerError as error:
                flash(f"자원 현황을 읽지 못했습니다: {error}", "error")
        document = current["document"]
        workload = document["workload"]
        simple = "containers" in workload and workload.get("compute", "gke") == "gke"
        token = None
        if request.args.get("token") and user["role"] == "admin" and workload.get("hub_config") == "IMAGE":
            try:
                token = migration.login_token(workload["namespace"])
            except (ValueError, OSError) as error:
                flash(str(error), "error")
        return render_template(
            "task_detail.html", task=task, document=document, summary=current["summary"], simple=simple,
            document_json=json.dumps(document, ensure_ascii=False, indent=2), resources=resources,
            history=db.requests(20, task), images=images_or_empty() if simple else [], token=token)

    @app.post("/tasks/<task>")
    @login_required
    def task_update(user, task):
        task_row(user, task)
        try:
            current = backend.get(f"/tasks/{task}")["document"]
            if request.form.get("mode") == "json":
                if user["role"] != "admin":
                    abort(403)
                changed = json.loads(request.form["document_json"])
                if changed.get("task", {}).get("name") != task:
                    raise ValueError("task.name 은 바꿀 수 없습니다")
            else:
                changed = documents.apply_task_form(current, request.form, documents.member_domains(config))
            payload = documents.update_document(current, changed, user["email"], backend.latest_release())
        except (ValueError, KeyError, ProvisionerError) as error:
            flash(str(error), "error")
            return redirect(url_for("task_detail", task=task))
        fields = documents.changed_fields(payload, current)
        if not fields:
            flash("바뀐 값이 없습니다", "error")
            return redirect(url_for("task_detail", task=task))
        return submit(payload, user, "변경: " + ", ".join(fields)[:300])

    @app.post("/tasks/<task>/running")
    @login_required
    def task_running(user, task):
        """Start / stop button: the same UPDATE, with only workload.running changed."""
        task_row(user, task)
        try:
            current = backend.get(f"/tasks/{task}")["document"]
            changed = json.loads(json.dumps(current))
            changed["workload"]["running"] = request.form.get("running") == "true"
            payload = documents.update_document(current, changed, user["email"], current["source"])
        except ProvisionerError as error:
            flash(str(error), "error")
            return redirect(url_for("index"))
        return submit(payload, user, "시작" if changed["workload"]["running"] else "종료")

    # ------------------------------------------------------------------ lifecycle (2.1 task operations)
    @app.post("/tasks/<task>/archive")
    @admin_required
    def task_archive(user, task):
        """종료·보관 (ARCHIVE) or 삭제 (DELETE, the task ID typed again to confirm)."""
        task_row(user, task)
        action = "DELETE" if request.form.get("action") == "delete" else "ARCHIVE"
        if action == "DELETE" and request.form.get("confirm", "").strip() != task:
            flash("삭제하려면 확인 칸에 과제 ID 를 그대로 입력하세요", "error")
            return redirect(url_for("task_detail", task=task))
        payload = documents.operation_document(action, user["email"], task=task,
                                               reason=request.form.get("reason", ""),
                                               snapshot=bool(request.form.get("snapshot")))
        return submit(payload, user, ("삭제" if action == "DELETE" else "종료·보관")
                      + (" (스냅샷)" if payload["options"]["snapshot"] else ""))

    @app.post("/tasks/<task>/restore")
    @admin_required
    def task_restore(user, task):
        """A task that was archived: UPDATE with running=true (the build adds its routes back)."""
        task_row(user, task)
        try:
            current = backend.get(f"/tasks/{task}")["document"]
            changed = json.loads(json.dumps(current))
            changed["workload"]["running"] = True
            payload = documents.update_document(current, changed, user["email"], current["source"])
        except ProvisionerError as error:
            flash(str(error), "error")
            return redirect(url_for("task_detail", task=task))
        return submit(payload, user, "복원")

    @app.post("/requests/<request_id>/retry")
    @login_required
    def request_retry(user, request_id):
        row = db.request(request_id)
        if row is None or (user["role"] != "admin" and row["requested_by"] != user["email"]):
            abort(404)
        if row["status"] != "FAILED":
            flash("실패(FAILED)한 요청만 다시 시도할 수 있습니다", "error")
            return redirect(url_for("request_detail", request_id=request_id))
        payload = documents.operation_document("RETRY", user["email"], retry_of=request_id)
        return submit(payload, user, f"다시 시도: {request_id} ({row['task'] or row['action']})")

    @app.route("/ops", methods=["GET", "POST"])
    @admin_required
    def ops(user):
        """운영 점검: deployment queue, ALB routes, drift report, release upgrade."""
        if request.method == "POST":
            step = request.form.get("step", "")
            if step == "upgrade":
                scope = request.form.get("scope", "all")
                tasks = documents.split_lines(request.form.get("tasks", "")) if scope == "tasks" else None
                selector = None if tasks else ({"all": True} if scope in ("all", "tasks") else {"area": scope})
                payload = documents.operation_document("UPGRADE", user["email"], tasks=tasks, selector=selector,
                                                       force=bool(request.form.get("force")),
                                                       reason=request.form.get("reason", ""))
                return submit(payload, user, f"릴리스 갱신 ({scope})")
            path, body = {"drift": ("/drift", {}), "tick": ("/tick", None)}.get(step, ("", None))
            if not path:
                abort(400)
            try:
                code, answer = backend.call("POST", path, body)
            except ProvisionerError as error:
                code, answer = 0, {"error": str(error)}
            if code in (200, 202):
                flash({"drift": "드리프트 점검을 시작했습니다 (몇 분 뒤 새로 고침)",
                       "tick": f"대기열 처리: 시작 {len(answer.get('started', []))}건 · 알림 {answer.get('notified', 0)}건"}[step], "ok")
            else:
                flash(f"실패: {answer.get('error', code)}", "error")
            return redirect(url_for("ops"))
        views = {}
        for name, path in (("queue", "/queue"), ("drift", "/drift")) + ((("alb", "/alb/check"),) if request.args.get("alb") else ()):
            try:
                views[name] = backend.get(path)
            except ProvisionerError as error:
                views[name] = {"error": str(error)}
        try:
            release = backend.latest_release()
        except ProvisionerError:
            release = {}
        return render_template("ops.html", release=release, **views)

    @app.post("/scale")
    @admin_required
    def scale(user):
        running = request.form.get("running") == "true"
        scope = request.form.get("scope", "selected")
        tasks, selector = None, None
        if scope == "selected":
            tasks = request.form.getlist("task")
            if not tasks:
                flash("과제를 선택하세요", "error")
                return redirect(url_for("index"))
        elif scope == "all":
            selector = {"all": True, "exclude_exempt": not request.form.get("include_exempt")}
        else:
            selector = {"area": scope, "exclude_exempt": not request.form.get("include_exempt")}
        payload = documents.scale_document(tasks, selector, running, user["email"], request.form.get("reason", ""))
        response = submit(payload, user, f"일괄 {'시작' if running else '종료'} ({scope})")
        try:
            sync_tasks()
        except ProvisionerError:
            pass
        return response

    # ------------------------------------------------------------------ images
    @app.route("/images", methods=["GET", "POST"])
    @login_required
    def images(user):
        if request.method == "POST":
            try:
                payload = documents.image_document(request.form, user["email"])
            except (ValueError, KeyError) as error:
                flash(str(error), "error")
                return redirect(url_for("images"))
            return submit(payload, user, "이미지 생성")
        return render_template("images.html", **image_browser())

    # ------------------------------------------------------------------ requests
    @app.get("/requests")
    @login_required
    def request_list(user):
        rows = db.requests(200)
        if user["role"] != "admin":
            rows = [row for row in rows if row["requested_by"] == user["email"]]
        return render_template("requests.html", rows=rows)

    @app.get("/requests/<request_id>")
    @login_required
    def request_detail(user, request_id):
        row = db.request(request_id)
        if row is None or (user["role"] != "admin" and row["requested_by"] != user["email"]):
            abort(404)
        if row["status"] not in FINAL_STATUSES:
            refresh_request(request_id)
            row = db.request(request_id)
            if row["status"] in FINAL_STATUSES and row["action"] in ("CREATE", "UPDATE"):
                try:
                    sync_tasks()
                except ProvisionerError:
                    pass
        return render_template(
            "request_detail.html", row=row,
            payload_json=json.dumps(row["payload"], ensure_ascii=False, indent=2),
            result_json=json.dumps(row["result"], ensure_ascii=False, indent=2))

    # ------------------------------------------------------------------ migration
    @app.route("/tasks/migrate", methods=["GET", "POST"])
    @admin_required
    def task_migrate(user):
        """Existing VM task -> GKE: check (read-only), then submit the checked request."""
        default_expires = (datetime.now(timezone.utc) + timedelta(days=365)).strftime("%Y-%m-%d")
        page = {**image_browser(), "default_expires": default_expires}
        if request.method == "GET":
            return render_template("migrate.html", form={}, check=None, **page)
        form, check = request.form, None
        try:
            values = migration.checked_fields(form, config["areas"])
            if values["task"] in {row["task"] for row in db.tasks()}:
                raise ValueError(f"이미 있는 과제입니다: {values['task']}")
            members = documents.checked_members(form.get("members", ""), documents.member_domains(config)) \
                if form.get("members", "").strip() else []
            if form.get("step") == "submit":
                envelope = documents.envelope("CREATE", values["task"], user["email"])
                payload = migration.final_request(values, values["display_name"], envelope, backend.latest_release())
                return submit(payload, user, "과제 이전")
            check = migration.run_check(config, values, members)
            if check["request"]:
                check["request_json"] = json.dumps(check["request"], ensure_ascii=False, indent=2)
        except (ValueError, KeyError, ProvisionerError) as error:
            flash(str(error), "error")
        return render_template("migrate.html", form=form, check=check, **page)

    # ------------------------------------------------------------------ API docs
    # For portal developers: what the platform accepts and returns. Generated from
    # the same JSON Schemas the Provisioner validates with.
    def provisioner_url() -> str:
        try:
            return backend.url()
        except (ProvisionerError, KeyError, AttributeError):
            return config.get("provisioner_url") or "https://<Provisioner 주소>"

    @app.get("/api-docs")
    @login_required
    def api_docs(user):
        return render_template(
            "api_docs.html", operations=api_spec.operations_for_page(), schemas=api_spec.schema_sections(),
            statuses=api_spec.STATUS_VALUES, request_bucket=config.get("request_bucket", "<요청 버킷>"),
            server_url=provisioner_url(), caller=config.get("caller_service_account", "<호출 서비스 계정>"),
            data_stores=api_spec.DATA_STORES, db_tables=api_spec.DB_TABLES,
            db_recommendations=api_spec.DB_RECOMMENDATIONS, db_schema_sql=DB_SCHEMA_SQL.strip())

    @app.get("/api-docs/openapi.json")
    @login_required
    def api_docs_openapi(user):
        response = app.response_class(
            json.dumps(api_spec.openapi(provisioner_url()), ensure_ascii=False, indent=2),
            mimetype="application/json")
        response.headers["Content-Disposition"] = "attachment; filename=sandbox-provisioner-openapi.json"
        return response

    @app.post("/api-docs/try")
    @admin_required
    def api_docs_try(user):
        """Runs one read-only GET against the Provisioner and shows the raw answer."""
        operation = request.form.get("operation", "")
        if operation not in api_spec.TRY_PATHS:
            return jsonify(code=400, body={"error": "only the GET lookups can be run here"}), 400
        values = {"task": request.form.get("task", "").strip(), "request_id": request.form.get("request_id", "").strip()}
        path = api_spec.TRY_PATHS[operation]
        for key, value in values.items():
            if "{" + key + "}" in path:
                if not re.fullmatch(r"[A-Za-z0-9-]{1,80}", value):
                    return jsonify(code=400, body={"error": f"{key} 를 입력하세요"}), 400
                path = path.replace("{" + key + "}", value)
        try:
            code, body = backend.call("GET", path)
        except ProvisionerError as error:
            code, body = 0, {"error": str(error)}
        return jsonify(code=code, path=path, body=body)

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("PORT", "8088")))
