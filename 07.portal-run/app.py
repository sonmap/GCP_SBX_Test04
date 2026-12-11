"""Sandbox portal on Cloud Run: the screen in front of the Provisioner.

Everything a member or an operator does here becomes one request JSON
(schema 2.1) that is uploaded to the request bucket and handed to Cloud Run:
  create a task, change size / image / packages / schedule / members,
  start and stop (one task, selected tasks, all tasks), build an image,
  request a GPU VM, and follow the result of every request.

Differences from 06.portal (VM): sign-in through Okta (auth.py), storage in a
Cloud Storage bucket instead of PostgreSQL (db.py), platform calls with the
service's own identity (provisioner.py), and the schedule run by Cloud Scheduler
calling POST /internal/schedule. The migration screen is not part of it."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import re
import secrets
import socket
import time
from urllib.parse import quote, urlparse
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.datastructures import MultiDict
from werkzeug.middleware.proxy_fix import ProxyFix

import api_spec
import auth
import documents
import gcp
from db import FINAL_STATUSES, Database
from provisioner import Provisioner, ProvisionerError

HERE = Path(__file__).parent


# Environment values that override config.json (set by `gcloud run deploy`, README 4장).
ENV_OVERRIDES = {"PORTAL_PROVISIONER_URL": "provisioner_url", "PORTAL_REQUEST_BUCKET": "request_bucket",
                 "PORTAL_BUNDLE_BUCKET": "bundle_bucket", "PORTAL_BUCKET": "portal_bucket"}


def load_config() -> dict:
    """config.json (mounted from Secret Manager on Cloud Run), then the environment overrides."""
    path = Path(os.environ.get("PORTAL_CONFIG", HERE / "config.json"))
    if not path.exists():
        if gcp.on_cloud_run():
            raise RuntimeError(f"{path} is missing (Secret Manager volume, README 4-3)")
        path = HERE / "config.example.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    for name, key in ENV_OVERRIDES.items():
        if os.environ.get(name):
            config[key] = os.environ[name]
    return config


_RESOLVER = ThreadPoolExecutor(max_workers=2)
_HOST_IPS: dict[str, tuple[float, str]] = {}


def host_ip(host: str) -> str:
    """IP of a URL host as this VM's DNS answers (the internal ALB of the
    Jupyter URL). 2 s at most; kept 10 minutes ("" for 1 minute)."""
    cached = _HOST_IPS.get(host)
    if cached and time.time() < cached[0]:
        return cached[1]
    try:
        ip = _RESOLVER.submit(socket.gethostbyname, host).result(timeout=2)
    except Exception:
        ip = ""
    _HOST_IPS[host] = (time.time() + (600 if ip else 60), ip)
    return ip


def access_points(urls: list[str]) -> list[dict]:
    return [{"url": url, "host": urlparse(url).hostname or "", "ip": host_ip(urlparse(url).hostname or "")}
            for url in urls]


class PathPrefix:
    """Serve the portal under a path of the shared ALB host (e.g. https://sbx.sonmap.net/portal/):
    the ALB passes /portal/... through unchanged; url_for then adds the prefix to every link.
    Requests without the prefix (Cloud Scheduler → the run.app address) are served as they are."""

    def __init__(self, wsgi_app, prefix: str):
        self.wsgi_app, self.prefix = wsgi_app, prefix.rstrip("/")

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if self.prefix and (path == self.prefix or path.startswith(self.prefix + "/")):
            environ["SCRIPT_NAME"] = self.prefix
            environ["PATH_INFO"] = path[len(self.prefix):] or "/"
        return self.wsgi_app(environ, start_response)


def create_app(config: dict | None = None, database: Database | None = None, provisioner=None) -> Flask:
    app = Flask(__name__, root_path=str(HERE))
    # The ALB and Cloud Run front end terminate TLS: trust one hop of X-Forwarded-*.
    app.wsgi_app = ProxyFix(PathPrefix(app.wsgi_app, os.environ.get("PORTAL_PATH_PREFIX", "")),
                            x_for=1, x_proto=1, x_host=1)
    # {{ items|selectattr('zones', 'contains', zone) }}: GPUs offered in a disk zone.
    app.jinja_env.tests["contains"] = lambda value, item: item in (value or ())
    app.jinja_env.globals["notebook_pip_choices"] = documents.NOTEBOOK_PIP
    app.jinja_env.globals["image_presets"] = documents.IMAGE_PRESETS
    app.jinja_env.globals["shared_site_packages_default"] = documents.SHARED_SITE_PACKAGES
    app.jinja_env.globals["gcs_mount_default"] = documents.GCS_MOUNT_PATH
    if gcp.on_cloud_run() and not os.environ.get("PORTAL_SECRET_KEY"):
        # Every instance must sign sessions with the same key (Secret Manager).
        raise RuntimeError("PORTAL_SECRET_KEY is not set")
    app.secret_key = os.environ.get("PORTAL_SECRET_KEY") or secrets.token_hex(32)
    auth_mode = auth.mode()
    app.config.update(SESSION_COOKIE_SECURE=auth_mode != "dev", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(hours=10),
                      # The ALB host is shared with the Jupyter paths: own cookie name, only under the portal path.
                      SESSION_COOKIE_NAME="sbx_portal_session",
                      SESSION_COOKIE_PATH=(os.environ.get("PORTAL_PATH_PREFIX", "").rstrip("/") or "/"))
    config = config or load_config()
    db = database or Database(name=config.get("portal_bucket", ""))
    db.init()
    backend = provisioner or Provisioner(config)
    app.config.update(PORTAL=config, DB=db, BACKEND=backend)

    # ------------------------------------------------------------------ session
    def current_user() -> dict | None:
        if auth_mode == "fixed" and "email" not in session:
            session.update(email=auth.fixed_user(), csrf=secrets.token_hex(16))
        if "email" not in session:
            return None
        return {"email": session["email"], "role": auth.role_of(session["email"], config)}

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                return redirect(url_for("login", next=request.script_root + request.path))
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

    def refresh_open(rows: list[dict], limit: int = 10) -> None:
        """Read the latest status of the newest unfinished requests in rows (the
        page then shows it); sync the task list when one of them has finished."""
        finished = False
        for row in [item for item in rows if item["status"] not in FINAL_STATUSES][:limit]:
            refresh_request(row["request_id"])
            updated = db.request(row["request_id"])
            finished = finished or (updated["status"] in FINAL_STATUSES and updated["action"] in ("CREATE", "UPDATE"))
        if finished:
            try:
                sync_tasks()
            except ProvisionerError:
                pass

    def refresh_request(request_id: str) -> None:
        try:
            body = backend.get(f"/requests/{request_id}")
        except ProvisionerError:
            return
        if body.get("status") and body["status"] not in ("NOT_FOUND", "UPLOADED"):
            db.update_request(request_id, body["status"], body)

    # ------------------------------------------------------------------ sign-in (auth.py)
    def start_session(email: str):
        target = session.get("next", "") or request.args.get("next", "")
        session.clear()
        session.permanent = True
        session.update(email=email, csrf=secrets.token_hex(16))
        return redirect(target if target.startswith("/") and not target.startswith("//") else url_for("index"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if auth_mode == "fixed":
            return redirect(url_for("index"))
        if auth_mode == "dev":
            if request.method == "POST":
                email = request.form.get("email", "").strip().lower()
                if auth.allowed_email(email, config):
                    return start_session(email)
                flash("허용된 도메인의 이메일을 입력하세요", "error")
            return render_template("login.html", mode=auth_mode)
        if request.args.get("start"):
            session["next"] = request.args.get("next", "")
            try:
                return redirect(auth.login_url(session))
            except auth.AuthError as error:
                flash(f"Okta 로그인을 시작하지 못했습니다: {error}", "error")
        return render_template("login.html", mode=auth_mode)

    @app.get("/auth/callback")
    def auth_callback():
        try:
            email = auth.finish_login(session, request.args)
        except auth.AuthError as error:
            flash(f"로그인하지 못했습니다: {error}", "error")
            return redirect(url_for("login"))
        if not auth.allowed_email(email, config):
            flash(f"이 포탈을 쓸 수 없는 계정입니다: {email}", "error")
            return redirect(url_for("login"))
        return start_session(email)

    @app.post("/logout")
    def logout():
        session.clear()
        if auth_mode == "fixed":
            return redirect(url_for("index"))
        flash("로그아웃했습니다. Okta 세션은 그대로이므로 다시 로그인하면 바로 들어옵니다.", "ok")
        return redirect(url_for("login"))

    # ------------------------------------------------------------------ Cloud Run
    @app.get("/health")
    def health():
        """(Cloud Run keeps /healthz for itself.)"""
        return jsonify(status="ok")

    @app.post("/internal/schedule")
    def internal_schedule():
        """Cloud Scheduler (every 5 minutes, OIDC token of its service account):
        start/stop by schedule, then POST /tick and refresh the open requests."""
        import scheduler  # scheduler imports this module

        if auth_mode != "dev":
            header = request.headers.get("Authorization", "")
            audience = os.environ.get("PORTAL_SCHEDULER_AUDIENCE") or config.get("scheduler_audience", "")
            callers = [item.strip() for item in (os.environ.get("PORTAL_SCHEDULER_CALLERS") or
                                                 ",".join(config.get("scheduler_callers", []))).split(",") if item.strip()]
            if not header.startswith("Bearer ") or not audience or not callers:
                abort(403)
            try:
                gcp.verify_google_id_token(header[7:], audience, callers)
            except gcp.GcpError as error:
                app.logger.warning("schedule call refused: %s", error)
                abort(403)
        dry_run = request.args.get("dry_run") == "1"
        try:
            due = scheduler.run(config, db, backend, dry_run=dry_run)
        except ProvisionerError as error:
            return jsonify(error=str(error)), 502
        outcome = {"start": due["start"], "stop": due["stop"], "dry_run": dry_run}
        if not dry_run:
            try:
                outcome["housekeeping"] = scheduler.housekeeping(db, backend)
            except Exception as error:  # the schedule must not fail because of it
                outcome["housekeeping"] = {"skipped": str(error)}
        app.logger.info("schedule: %s", outcome)
        return jsonify(outcome)

    # ------------------------------------------------------------------ tasks
    @app.get("/")
    @login_required
    def index(user):
        """Sandbox 목록: applications (신청) and tasks (적용된 과제) in one table."""
        rows = [row for row in db.tasks() if visible(user, row)]
        today = datetime.now(timezone.utc).date()
        notice = documents.expiring([dict(row["summary"], task=row["task"]) for row in rows], today,
                                    int(config.get("expiry_notice_days", 7)))
        items = sandbox_items(user)
        filters = {key: request.args.get(key, "").strip() for key in ("stage", "date_from", "date_to", "q")}
        if filters["stage"]:
            items = [item for item in items if item["stage"] == filters["stage"]]
        if filters["date_from"]:
            items = [item for item in items if item["requested"] and item["requested"] >= filters["date_from"]]
        if filters["date_to"]:
            items = [item for item in items if item["requested"] and item["requested"] <= filters["date_to"]]
        if filters["q"]:
            word = filters["q"].lower()
            items = [item for item in items if any(word in str(item[key]).lower()
                                                   for key in ("task", "name", "department", "manager"))]
        size = 10
        pages = max((len(items) + size - 1) // size, 1)
        page = min(max(int(request.args.get("page", "1") or 1), 1), pages)
        return render_template("tasks.html", rows=rows, expiring=notice, items=items[(page - 1) * size:page * size],
                               total=len(items), page=page, pages=pages, size=size, filters=filters,
                               stages=documents.STAGE_LABELS)

    def sandbox_items(user: dict) -> list[dict]:
        applications = {item["task"]: item for item in db.applications()}
        tasks = {row["task"]: row for row in db.tasks()}
        items = []
        for code in set(applications) | set(tasks):
            application, task_row = applications.get(code), tasks.get(code)
            mine = application is not None and application["requested_by"] == user["email"]
            if user["role"] != "admin" and not mine and not (task_row and visible(user, task_row)):
                continue
            request_row = db.request(application["request_id"]) if application and application["request_id"] \
                and task_row is None else None
            info = application["info"] if application else {}
            delegate = next((item for item in info.get("people", []) if item.get("delegate") == "Y"), None)
            items.append({
                "task": code, "name": info.get("display_name") or (task_row or {}).get("display_name", ""),
                "department": info.get("department", ""), "manager": application["requested_by"] if application else "",
                "delegate": "Y" if delegate else ("N" if application else ""),
                "delegate_name": delegate["email"] if delegate else "", "data_type": info.get("data_type", ""),
                "requested": application["created_at"][:10] if application else "",
                "stage": documents.stage_of(application, task_row, request_row), "task_row": task_row,
                "application": application,
            })
        return sorted(items, key=lambda item: (item["requested"], item["task"]), reverse=True)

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

    # ------------------------------------------------------------------ Sandbox 신청
    def form_page(form, user: dict, status: int = 200):
        return render_template("task_new.html", form=form, **image_browser(), gpu_catalog=gpus_or_empty(),
                               member_domains=documents.member_domains(config), layouts=documents.LAYOUTS,
                               hub=documents.hub_options(config), data_types=documents.DATA_TYPES,
                               representative=user["email"]), status

    def code_in_use(task: str, user: dict) -> str:
        """Why a task code cannot be applied for, or ""."""
        if task in {row["task"] for row in db.tasks()}:
            return f"이미 있는 과제입니다: {task} · 과제 화면에서 시작 · 자원 변경을 하세요"
        application = db.application(task)
        if application and (application["requested_by"] != user["email"] and user["role"] != "admin"):
            return f"다른 신청이 쓰고 있는 과제 코드입니다 (중복): {task}"
        if application and application["status"] in ("PENDING", "SUBMITTED") and documents.stage_of(
                application, None, db.request(application["request_id"]) if application["request_id"] else None) != "실패":
            return f"이미 신청된 과제 코드입니다 (중복): {task}"
        return ""

    def default_image() -> str:
        if config.get("default_image"):
            return config["default_image"]
        images = images_or_empty()
        return images[0]["uri"] if images else ""

    def build_create(form, applicant: str) -> dict:
        merged = documents.request_form(form, {"image": default_image() if (form.get("layout") or "single") == "single" else ""})
        payload = documents.new_task_document(config, merged, applicant, backend.latest_release())
        documents.check_gpu_choice(payload["workload"], gpus_or_empty())
        if form.get("hub_use") == "bigquery":
            # BigQuery Only: the notebook exists but stays stopped until someone starts it.
            payload["workload"]["running"] = False
        return payload

    @app.route("/tasks/new", methods=["GET", "POST"])
    @login_required
    def task_new(user):
        """Sandbox 신청. 임시 저장 = DRAFT. 승인 요청: 운영자는 바로 제출(자체 승인),
        과제원은 승인 대기(PENDING) → 운영자가 신청 화면에서 승인 · 반려."""
        if request.method == "GET":
            draft = db.application(request.args.get("draft", ""))
            if draft and (draft["requested_by"] == user["email"] or user["role"] == "admin"):
                return form_page(MultiDict(draft["form"]), user)
            return form_page(MultiDict(), user)
        form = request.form
        task = (form.get("task") or "").strip()
        step = form.get("step", "request")
        try:
            reason = code_in_use(task, user)
            if reason:
                raise ValueError(reason)
            if step == "draft":
                if not documents.TASK_RE.fullmatch(task):
                    raise ValueError("과제 코드를 먼저 입력하세요 (영문 소문자로 시작 3~20자)")
                db.save_application(task, "DRAFT", user["email"], documents.application_info(form, user["email"]),
                                    documents.form_lists(form))
                flash(f"임시 저장했습니다 · {task}", "ok")
                return redirect(url_for("application_detail", task=task))
            if form.get("data_type") is not None:
                documents.check_application(form, documents.member_domains(config))
            payload = build_create(form, user["email"])
        except (ValueError, KeyError, ProvisionerError) as error:
            flash(str(error), "error")
            return form_page(form, user)
        info = documents.application_info(form, user["email"])
        if user["role"] != "admin":
            db.save_application(task, "PENDING", user["email"], info, documents.form_lists(form))
            flash(f"승인 요청했습니다 · {task} (운영자 승인 후 생성)", "ok")
            return redirect(url_for("application_detail", task=task))
        db.save_application(task, "SUBMITTED", user["email"], info, documents.form_lists(form), payload["request_id"])
        return submit(payload, user, "과제 생성")

    @app.get("/tasks/check")
    @login_required
    def task_code_check(user):
        """중복확인 button."""
        task = request.args.get("task", "").strip()
        if not documents.TASK_RE.fullmatch(task):
            return jsonify(available=False, message="영문 소문자로 시작하는 3~20자(소문자·숫자·-)")
        reason = code_in_use(task, user)
        return jsonify(available=not reason, message=reason or "사용할 수 있는 과제 코드입니다")

    def own_application(user: dict, task: str) -> dict:
        application = db.application(task)
        if application is None or (user["role"] != "admin" and application["requested_by"] != user["email"]):
            abort(404)
        return application

    @app.get("/applications/<task>")
    @login_required
    def application_detail(user, task):
        task_row = next((row for row in db.tasks() if row["task"] == task), None)
        if task_row is not None and (user["role"] == "admin" or visible(user, task_row)):
            return redirect(url_for("task_detail", task=task))
        application = own_application(user, task)
        request_row = db.request(application["request_id"]) if application["request_id"] else None
        return render_template("application_detail.html", application=application, info=application["info"],
                               stage=documents.stage_of(application, None, request_row), request_row=request_row)

    @app.post("/applications/<task>/approve")
    @admin_required
    def application_approve(user, task):
        application = own_application(user, task)
        if application["status"] != "PENDING":
            flash("승인 대기 중인 신청만 승인할 수 있습니다", "error")
            return redirect(url_for("application_detail", task=task))
        try:
            payload = build_create(MultiDict(application["form"]), application["requested_by"])
        except (ValueError, KeyError, ProvisionerError) as error:
            flash(f"승인할 수 없습니다: {error}", "error")
            return redirect(url_for("application_detail", task=task))
        db.save_application(task, "SUBMITTED", application["requested_by"], application["info"], application["form"],
                            payload["request_id"])
        return submit(payload, {"email": application["requested_by"]}, f"과제 생성 (승인: {user['email']})")

    @app.post("/applications/<task>/reject")
    @admin_required
    def application_reject(user, task):
        application = own_application(user, task)
        reason = request.form.get("reason", "").strip() or "사유 없음"
        db.save_application(task, "REJECTED", application["requested_by"], application["info"], application["form"],
                            application["request_id"], reason)
        flash(f"반려했습니다 · {task}", "ok")
        return redirect(url_for("application_detail", task=task))

    @app.post("/applications/<task>/delete")
    @login_required
    def application_delete(user, task):
        application = own_application(user, task)
        if application["status"] not in ("DRAFT", "REJECTED"):
            flash("임시 저장 · 반려된 신청만 지울 수 있습니다", "error")
            return redirect(url_for("application_detail", task=task))
        db.delete_application(task)
        flash(f"신청을 지웠습니다 · {task}", "ok")
        return redirect(url_for("index"))

    def gpus_or_empty() -> dict:
        """GPU models a GKE Pod can request (zones · counts · reference price)."""
        try:
            return backend.get("/gpus")
        except ProvisionerError:
            return {"gpus": []}

    def images_or_empty(repository: str = "", include_platform: bool = False) -> list[dict]:
        query = [f"repository={quote(repository, safe='')}"] if repository else []
        if include_platform:
            query.append("all=1")
        path = "/images" + ("?" + "&".join(query) if query else "")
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
        refresh_open(db.requests(20, task), limit=3)   # a request that just finished shows the new state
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
        application = db.application(task)
        return render_template(
            "task_detail.html", task=task, document=document, summary=current["summary"], simple=simple,
            application=application, info=(application or {}).get("info", {}),
            document_json=json.dumps(document, ensure_ascii=False, indent=2), resources=resources,
            history=db.requests(20, task), images=images_or_empty() if simple else [],
            gpu_catalog=gpus_or_empty(), env_text=documents.env_text(workload), repository=current.get("repository"),
            hosts_text=documents.host_aliases_text(workload), access=access_points(current["summary"].get("urls", [])),
            users=documents.notebook_users(document),
            roles=documents.granted_roles(document, current.get("repository"),
                                          current["summary"].get("vm", {}).get("name", "")))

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
                documents.check_gpu_choice(changed["workload"], gpus_or_empty())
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
        browser = image_browser()
        include_platform = request.args.get("all") == "1"
        if include_platform:
            build = next((item["repository"] for item in browser["repositories"] if item.get("build")), "")
            browser["images"] = images_or_empty("" if browser["repository"] == build else browser["repository"], True)
        return render_template("images.html", **browser, include_platform=include_platform)

    # ------------------------------------------------------------------ requests
    @app.get("/requests")
    @login_required
    def request_list(user):
        """요청 이력 (?task=<과제> 이면 그 과제의 진행 현황)."""
        task = request.args.get("task", "")
        refresh_open(db.requests(200, task))
        rows = db.requests(200, task)
        if user["role"] != "admin":
            rows = [row for row in rows if row["requested_by"] == user["email"]
                    or (task and any(item["task"] == task and visible(user, item) for item in db.tasks()))]
        return render_template("requests.html", rows=rows, task=task)

    @app.get("/requests/<request_id>")
    @login_required
    def request_detail(user, request_id):
        row = db.request(request_id)
        if row is None or (user["role"] != "admin" and row["requested_by"] != user["email"]):
            abort(404)
        just_finished = False
        if row["status"] not in FINAL_STATUSES:
            refresh_request(request_id)
            row = db.request(request_id)
            just_finished = row["status"] in FINAL_STATUSES
            if just_finished and row["action"] in ("CREATE", "UPDATE"):
                try:
                    sync_tasks()
                except ProvisionerError:
                    pass
        return render_template(
            "request_detail.html", row=row, just_finished=just_finished,
            payload_json=json.dumps(row["payload"], ensure_ascii=False, indent=2),
            result_json=json.dumps(row["result"], ensure_ascii=False, indent=2))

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
            db_recommendations=api_spec.DB_RECOMMENDATIONS, db_schema_sql=api_spec.REFERENCE_SCHEMA_SQL.strip())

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
    # Local run on a PC: AUTH_MODE=dev PORTAL_BUCKET=memory python3 app.py
    create_app().run(host="127.0.0.1", port=int(os.environ.get("PORT", "8080")))
