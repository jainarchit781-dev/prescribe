import json
import os
import re
import secrets
import socket
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_login import (
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash

from formulary import (
    DEFAULT_TEMPLATES,
    explain_medicine,
    parse_voice_dictation,
    run_safety_checks,
    search_formulary,
)
from models import (
    AuditLog,
    ClinicalTemplate,
    DoseLog,
    Prescription,
    PrescriptionItem,
    PrescriptionVersion,
    User,
    db,
)
from pdf import build_prescription_pdf
from security import (
    SlidingRateLimiter,
    compute_rx_content_hash,
    generate_recovery_codes,
    generate_totp_secret,
    qr_svg_data_uri,
    record_audit,
    sign_rx_token,
    totp_uri,
    verify_audit_chain,
    verify_rx_token,
    verify_totp,
)


def _is_vercel() -> bool:
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def _persistent_secret(instance_path: str) -> str:
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    target_dir = "/tmp/prescribe_instance" if _is_vercel() else instance_path
    try:
        os.makedirs(target_dir, exist_ok=True)
        key_file = os.path.join(target_dir, ".secret_key")
        if os.path.exists(key_file):
            with open(key_file, "r", encoding="utf-8") as fh:
                val = fh.read().strip()
                if val:
                    return val
        val = secrets.token_hex(32)
        with open(key_file, "w", encoding="utf-8") as fh:
            fh.write(val)
        return val
    except OSError:
        return secrets.token_hex(32)


def create_app(config=None):
    is_vercel = _is_vercel()
    is_prod = os.environ.get("PRODUCTION") == "1" or is_vercel
    default_db = "sqlite:////tmp/prescribe.db" if is_vercel else "sqlite:///prescribe.db"
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=_persistent_secret(app.instance_path),
        SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", default_db),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=is_prod,
        TEMPLATES_AUTO_RELOAD=not is_prod,
        SEND_FILE_MAX_AGE_DEFAULT=43200 if is_prod else 0,
    )
    if config:
        app.config.update(config)
    if is_prod:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    CSRFProtect(app)
    login_manager = LoginManager(app)
    login_manager.login_view = "login"
    rate_limiter = SlidingRateLimiter(max_attempts=5, window_seconds=300)

    with app.app_context():
        db.create_all()

    @login_manager.user_loader
    def load_user(uid):
        return db.session.get(User, int(uid))

    # ------------------------------------------------------------ helpers
    def role_required(*roles):
        def deco(fn):
            @wraps(fn)
            @login_required
            def wrapper(*a, **kw):
                if current_user.role not in roles:
                    abort(403)
                if current_user.role in ("doctor", "pharmacist") and not current_user.approved:
                    abort(403)
                return fn(*a, **kw)

            return wrapper

        return deco

    def home_for(user):
        return url_for(
            {
                "doctor": "doctor_dashboard",
                "patient": "patient_dashboard",
                "pharmacist": "pharmacist_dashboard",
                "admin": "admin_dashboard",
            }[user.role]
        )

    def can_view(rx):
        return current_user.is_authenticated and current_user.id in (
            rx.doctor_id,
            rx.patient_id,
        )

    def client_ip():
        return (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()

    def audit(action, target_type="", target_id="", details="", actor=None):
        u = actor if actor is not None else (current_user if current_user.is_authenticated else None)
        record_audit(
            db,
            AuditLog,
            actor_id=u.id if u else None,
            actor_email=u.email if u else "anonymous",
            actor_role=u.role if u else "anonymous",
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            details=details,
            ip_address=client_ip(),
        )

    def active_meds_for_patient(patient_id: int, exclude_rx_id: int | None = None) -> list[str]:
        q = Prescription.query.filter_by(patient_id=patient_id, status="active")
        if exclude_rx_id is not None:
            q = q.filter(Prescription.id != exclude_rx_id)
        meds = []
        for r in q.all():
            for it in r.items:
                meds.append(it.medicine)
        return meds

    def parse_med_items_from_form(form_data) -> list[dict]:
        meds = [m.strip() for m in form_data.getlist("medicine")]

        def col(key, maxlen=80):
            vals = [v.strip()[:maxlen] for v in form_data.getlist(key)]
            return vals + [""] * max(0, len(meds) - len(vals))

        doses = col("dosage")
        freqs = col("frequency")
        durs = col("duration")
        timings = col("timing")

        items = []
        for i, m in enumerate(meds):
            if m:
                items.append({
                    "medicine": m[:160],
                    "dosage": doses[i],
                    "frequency": freqs[i],
                    "duration": durs[i],
                    "timing": timings[i],
                })
        return items

    def seal_prescription(rx: Prescription):
        """Compute canonical content hash and signed QR token for an Rx."""
        if not rx.rx_code:
            yr = (rx.created_at or datetime.now(timezone.utc)).year
            rx.rx_code = f"PR-{yr}-{rx.id:04d}"
        item_dicts = [
            {
                "medicine": it.medicine,
                "dosage": it.dosage,
                "frequency": it.frequency,
                "duration": it.duration,
                "timing": it.timing,
            }
            for it in rx.items
        ]
        rx.content_hash = compute_rx_content_hash(
            rx_code=rx.rx_code,
            doctor_id=rx.doctor_id,
            patient_id=rx.patient_id,
            version=rx.version,
            diagnosis=rx.diagnosis,
            notes=rx.notes or "",
            follow_up=rx.follow_up.isoformat() if rx.follow_up else "",
            items=item_dicts,
        )
        rx.qr_token = sign_rx_token(
            rx.id,
            rx.rx_code,
            rx.version,
            rx.content_hash,
            app.config["SECRET_KEY"],
        )

    # --------------------------------------------------------------- public
    @app.route("/")
    def index():
        if current_user.is_authenticated:
            return redirect(home_for(current_user))
        return render_template("index.html")

    @app.route("/features")
    def features():
        stats = {
            "prescriptions": Prescription.query.count(),
            "doctors": User.query.filter_by(role="doctor", approved=True).count(),
            "pharmacists": User.query.filter_by(role="pharmacist", approved=True).count(),
        }
        return render_template("features.html", stats=stats)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            f = request.form
            role = f.get("role")
            name = f.get("name", "").strip()
            email = f.get("email", "").strip().lower()
            pw = f.get("password", "")
            if role not in ("doctor", "patient", "pharmacist"):
                abort(400)
            if not name or "@" not in email or len(pw) < 8:
                flash("Enter a full name, valid email, and password (min 8 characters).", "error")
            elif User.query.filter_by(email=email).first():
                flash("That email is already registered.", "error")
            elif role == "doctor" and not f.get("registration_no", "").strip():
                flash("Doctors must provide a medical registration number.", "error")
            elif role == "pharmacist" and not f.get("pharmacy_license", "").strip():
                flash("Pharmacists must provide a pharmacy license number.", "error")
            else:
                u = User(name=name, email=email, role=role)
                u.set_password(pw)
                if role == "doctor":
                    u.registration_no = f.get("registration_no", "").strip()
                    u.specialization = f.get("specialization", "").strip()
                    u.clinic_name = f.get("clinic_name", "").strip()
                    u.clinic_address = f.get("clinic_address", "").strip()
                    u.approved = False
                elif role == "pharmacist":
                    u.pharmacy_license = f.get("pharmacy_license", "").strip()
                    u.pharmacy_name = f.get("pharmacy_name", "").strip()
                    u.approved = False
                else:
                    u.age = int(f["age"]) if f.get("age", "").isdigit() else None
                    u.gender = f.get("gender") or None
                    u.phone = f.get("phone", "").strip() or None
                    u.blood_group = f.get("blood_group") or None
                    if f.get("weight_kg"):
                        try:
                            u.weight_kg = float(f["weight_kg"])
                        except ValueError:
                            u.weight_kg = None
                    u.allergies = f.get("allergies", "").strip()
                    u.chronic_conditions = f.get("chronic_conditions", "").strip()
                    u.approved = True

                db.session.add(u)
                db.session.commit()
                audit(
                    "USER_REGISTER",
                    target_type="user",
                    target_id=u.id,
                    details=f"Registered {role}: {email}",
                    actor=u,
                )
                if role in ("doctor", "pharmacist"):
                    flash(
                        f"Registered as {role}. An admin must verify your credentials before you can log in.",
                        "info",
                    )
                else:
                    flash("Patient account created. Please log in.", "success")
                return redirect(url_for("login"))
        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            pw = request.form.get("password", "")
            limit_key = f"{client_ip()}:{email}"
            limited, wait_s = rate_limiter.is_limited(limit_key)
            if limited:
                audit("LOGIN_RATE_LIMITED", target_type="auth", target_id=email, details=f"Blocked for {wait_s}s")
                flash(f"Too many failed attempts. Try again in {wait_s} seconds.", "error")
                return render_template("login.html"), 429

            u = User.query.filter_by(email=email).first()
            if not u or not u.check_password(pw):
                rate_limiter.record_failure(limit_key)
                audit("LOGIN_FAILED", target_type="auth", target_id=email, details="Invalid credentials")
                flash("Invalid email or password.", "error")
            elif u.role in ("doctor", "pharmacist") and not u.approved:
                flash(f"Your {u.role} account is awaiting admin approval.", "info")
            else:
                rate_limiter.reset(limit_key)
                if u.totp_enabled and u.totp_secret:
                    session["pending_2fa_uid"] = u.id
                    session["pending_2fa_ts"] = int(datetime.now(timezone.utc).timestamp())
                    return redirect(url_for("login_2fa"))
                login_user(u)
                audit("LOGIN_SUCCESS", target_type="user", target_id=u.id, details="Password login", actor=u)
                return redirect(home_for(u))
        return render_template("login.html")

    @app.route("/login/2fa", methods=["GET", "POST"])
    def login_2fa():
        uid = session.get("pending_2fa_uid")
        ts = session.get("pending_2fa_ts", 0)
        if not uid or (int(datetime.now(timezone.utc).timestamp()) - ts > 300):
            session.pop("pending_2fa_uid", None)
            session.pop("pending_2fa_ts", None)
            flash("2FA session expired. Please log in again.", "info")
            return redirect(url_for("login"))

        u = db.session.get(User, uid)
        if not u:
            return redirect(url_for("login"))

        if request.method == "POST":
            code = request.form.get("code", "").strip()
            limit_key = f"2fa:{u.id}"
            limited, wait_s = rate_limiter.is_limited(limit_key)
            if limited:
                flash(f"Too many invalid 2FA attempts. Wait {wait_s}s.", "error")
                return render_template("login_2fa.html", email=u.email), 429

            if verify_totp(u.totp_secret, code) or u.consume_recovery_code(code):
                db.session.commit()
                rate_limiter.reset(limit_key)
                session.pop("pending_2fa_uid", None)
                session.pop("pending_2fa_ts", None)
                login_user(u)
                audit("LOGIN_2FA_SUCCESS", target_type="user", target_id=u.id, details="TOTP/recovery verified", actor=u)
                return redirect(home_for(u))

            rate_limiter.record_failure(limit_key)
            audit("LOGIN_2FA_FAILED", target_type="user", target_id=u.id, details="Invalid 2FA code", actor=u)
            flash("Invalid 6-digit authenticator or recovery code.", "error")

        return render_template("login_2fa.html", email=u.email)

    @app.post("/logout")
    @login_required
    def logout():
        audit("LOGOUT", target_type="user", target_id=current_user.id, details="User logged out")
        logout_user()
        return redirect(url_for("index"))

    # ----------------------------------------------------- account security (2FA)
    @app.route("/account/security", methods=["GET", "POST"])
    @login_required
    def account_security():
        qr_img = None
        pending_secret = session.get("setup_totp_secret")

        if request.method == "POST":
            action = request.form.get("action")
            if action == "start_2fa":
                pending_secret = generate_totp_secret()
                session["setup_totp_secret"] = pending_secret
            elif action == "confirm_2fa":
                code = request.form.get("code", "").strip()
                if not pending_secret or not verify_totp(pending_secret, code):
                    flash("Invalid verification code. Scan the QR or check your authenticator app.", "error")
                else:
                    raw_codes = generate_recovery_codes(6)
                    current_user.totp_secret = pending_secret
                    current_user.totp_enabled = True
                    current_user.recovery_codes_json = json.dumps(
                        [generate_password_hash(c) for c in raw_codes]
                    )
                    db.session.commit()
                    session.pop("setup_totp_secret", None)
                    audit("2FA_ENABLED", target_type="user", target_id=current_user.id, details="TOTP 2FA enabled")
                    flash("Two-factor authentication is now enabled. Save your recovery codes below!", "success")
                    return render_template(
                        "account_security.html",
                        qr_img=None,
                        pending_secret=None,
                        recovery_codes=raw_codes,
                    )
            elif action == "disable_2fa":
                pw = request.form.get("password", "")
                if not current_user.check_password(pw):
                    flash("Current password incorrect.", "error")
                else:
                    current_user.totp_enabled = False
                    current_user.totp_secret = None
                    current_user.recovery_codes_json = "[]"
                    db.session.commit()
                    audit("2FA_DISABLED", target_type="user", target_id=current_user.id, details="TOTP 2FA disabled")
                    flash("Two-factor authentication disabled.", "info")

        if pending_secret and not current_user.totp_enabled:
            uri = totp_uri(pending_secret, current_user.email)
            qr_img = qr_svg_data_uri(uri, size=180)

        return render_template(
            "account_security.html",
            qr_img=qr_img,
            pending_secret=pending_secret,
            recovery_codes=None,
        )

    # --------------------------------------------------------------- doctor
    @app.route("/doctor")
    @role_required("doctor")
    def doctor_dashboard():
        q = request.args.get("q", "").strip()
        status_filter = request.args.get("status", "").strip()
        base_q = Prescription.query.filter_by(doctor_id=current_user.id)
        all_rxs = base_q.order_by(Prescription.created_at.desc()).all()

        filtered = base_q
        if status_filter in ("active", "dispensed", "revoked"):
            filtered = filtered.filter_by(status=status_filter)
        if q:
            filtered = filtered.join(User, Prescription.patient_id == User.id).filter(
                User.name.ilike(f"%{q}%")
                | User.email.ilike(f"%{q}%")
                | Prescription.diagnosis.ilike(f"%{q}%")
                | Prescription.rx_code.ilike(f"%{q}%")
            )
        rxs = filtered.order_by(Prescription.created_at.desc()).all()

        # Analytics metrics
        unique_patients = len({r.patient_id for r in all_rxs})
        alerts_caught = sum(len(r.safety_alerts) for r in all_rxs)
        dispensed_count = sum(1 for r in all_rxs if r.status == "dispensed")
        diag_counts = Counter(r.diagnosis for r in all_rxs).most_common(5)

        # Last 7 days Rx volume
        today = datetime.now(timezone.utc).date()
        day_labels = [(today - timedelta(days=i)) for i in range(6, -1, -1)]
        day_map = Counter(r.created_at.date() for r in all_rxs)
        activity = [{"label": d.strftime("%d %b"), "count": day_map.get(d, 0)} for d in day_labels]

        custom_templates = ClinicalTemplate.query.filter_by(doctor_id=current_user.id).order_by(ClinicalTemplate.name).all()

        return render_template(
            "doctor_dashboard.html",
            rxs=rxs,
            q=q,
            status_filter=status_filter,
            metrics={
                "total": len(all_rxs),
                "patients": unique_patients,
                "alerts_caught": alerts_caught,
                "dispensed": dispensed_count,
            },
            diag_counts=diag_counts,
            activity=activity,
            custom_templates=custom_templates,
        )

    def _doctor_templates_payload():
        custom = [
            {
                "id": f"custom-{t.id}",
                "db_id": t.id,
                "name": t.name,
                "diagnosis": t.diagnosis,
                "notes": t.notes,
                "items": t.items_list,
                "custom": True,
            }
            for t in ClinicalTemplate.query.filter_by(doctor_id=current_user.id).all()
        ]
        built_in = [
            {
                "id": f"std-{idx}",
                "name": t["name"],
                "diagnosis": t["diagnosis"],
                "notes": t["notes"],
                "items": t["items"],
                "custom": False,
            }
            for idx, t in enumerate(DEFAULT_TEMPLATES)
        ]
        return built_in + custom

    @app.route("/doctor/new", methods=["GET", "POST"])
    @role_required("doctor")
    def new_prescription():
        templates = _doctor_templates_payload()
        patients = User.query.filter_by(role="patient").order_by(User.name).all()

        if request.method == "POST":
            f = request.form
            patient = User.query.filter_by(
                email=f.get("patient_email", "").strip().lower(), role="patient"
            ).first()
            diagnosis = f.get("diagnosis", "").strip()
            vitals = f.get("vitals", "").strip()
            notes = f.get("notes", "").strip()
            override_reason = f.get("override_reason", "").strip()
            items = parse_med_items_from_form(f)

            if not patient:
                flash("No registered patient found with that email.", "error")
                return render_template(
                    "prescription_form.html",
                    mode="new",
                    form=f,
                    items=items,
                    safety=None,
                    templates=templates,
                    patients=patients,
                )

            if not diagnosis or not items:
                flash("Diagnosis and at least one medicine are required.", "error")
                return render_template(
                    "prescription_form.html",
                    mode="new",
                    form=f,
                    items=items,
                    safety=None,
                    templates=templates,
                    patients=patients,
                )

            follow_up = None
            if f.get("follow_up"):
                try:
                    follow_up = date.fromisoformat(f["follow_up"])
                except ValueError:
                    flash("Invalid follow-up date.", "error")
                    return render_template(
                        "prescription_form.html",
                        mode="new",
                        form=f,
                        items=items,
                        safety=None,
                        templates=templates,
                        patients=patients,
                    )

            safety = run_safety_checks(
                items,
                patient_allergies=patient.allergies or "",
                patient_age=patient.age,
                patient_weight_kg=patient.weight_kg,
                active_meds=active_meds_for_patient(patient.id),
            )
            if safety["requires_override"] and not override_reason:
                flash(
                    "High-severity medication safety alerts detected. Adjust the prescription or enter a clinical override justification.",
                    "error",
                )
                return render_template(
                    "prescription_form.html",
                    mode="new",
                    form=f,
                    items=items,
                    safety=safety,
                    patient_ctx=patient,
                    templates=templates,
                    patients=patients,
                )

            rx = Prescription(
                doctor_id=current_user.id,
                patient_id=patient.id,
                diagnosis=diagnosis,
                vitals=vitals,
                notes=notes,
                follow_up=follow_up,
                safety_alerts_json=json.dumps(safety["alerts"]),
                override_reason=override_reason if safety["alerts"] else "",
            )
            for it in items:
                rx.items.append(PrescriptionItem(**it))

            db.session.add(rx)
            db.session.flush()  # assign rx.id
            seal_prescription(rx)
            db.session.commit()

            audit(
                "RX_CREATED",
                target_type="prescription",
                target_id=rx.rx_code,
                details=f"Issued to {patient.email} ({len(items)} meds, {len(safety['alerts'])} safety alerts)",
            )
            if safety["requires_override"] and override_reason:
                audit(
                    "RX_OVERRIDE_ALERT",
                    target_type="prescription",
                    target_id=rx.rx_code,
                    details=f"Doctor overrode {safety['high_count']} HIGH alert(s): {override_reason}",
                )

            flash(f"Prescription {rx.rx_code} issued and cryptographically signed.", "success")
            return redirect(url_for("view_prescription", rx_id=rx.id))

        # GET: check if repeating an existing prescription
        initial_form = {}
        initial_items = []
        patient_ctx = None
        repeat_id = request.args.get("repeat", type=int)
        if repeat_id:
            old_rx = db.session.get(Prescription, repeat_id)
            if old_rx and old_rx.doctor_id == current_user.id:
                patient_ctx = old_rx.patient
                initial_form = {
                    "patient_email": old_rx.patient.email,
                    "diagnosis": old_rx.diagnosis,
                    "vitals": old_rx.vitals or "",
                    "notes": old_rx.notes or "",
                }
                initial_items = [
                    {
                        "medicine": it.medicine,
                        "dosage": it.dosage,
                        "frequency": it.frequency,
                        "duration": it.duration,
                        "timing": it.timing,
                    }
                    for it in old_rx.items
                ]

        return render_template(
            "prescription_form.html",
            mode="new",
            form=initial_form,
            items=initial_items,
            safety=None,
            patient_ctx=patient_ctx,
            templates=templates,
            patients=patients,
        )

    @app.route("/doctor/rx/<int:rx_id>/edit", methods=["GET", "POST"])
    @role_required("doctor")
    def edit_prescription(rx_id):
        rx = db.get_or_404(Prescription, rx_id)
        if rx.doctor_id != current_user.id:
            abort(403)
        if rx.status != "active":
            flash(f"Cannot edit a {rx.status} prescription.", "error")
            return redirect(url_for("view_prescription", rx_id=rx.id))

        templates = _doctor_templates_payload()
        patients = [rx.patient]

        if request.method == "POST":
            f = request.form
            diagnosis = f.get("diagnosis", "").strip()
            vitals = f.get("vitals", "").strip()
            notes = f.get("notes", "").strip()
            edit_reason = f.get("edit_reason", "").strip() or "Clinical amendment"
            override_reason = f.get("override_reason", "").strip()
            items = parse_med_items_from_form(f)

            if not diagnosis or not items:
                flash("Diagnosis and at least one medicine are required.", "error")
                return render_template(
                    "prescription_form.html",
                    mode="edit",
                    rx=rx,
                    form=f,
                    items=items,
                    safety=None,
                    patient_ctx=rx.patient,
                    templates=templates,
                    patients=patients,
                )

            follow_up = None
            if f.get("follow_up"):
                try:
                    follow_up = date.fromisoformat(f["follow_up"])
                except ValueError:
                    flash("Invalid follow-up date.", "error")
                    return render_template(
                        "prescription_form.html",
                        mode="edit",
                        rx=rx,
                        form=f,
                        items=items,
                        safety=None,
                        patient_ctx=rx.patient,
                        templates=templates,
                        patients=patients,
                    )

            safety = run_safety_checks(
                items,
                patient_allergies=rx.patient.allergies or "",
                patient_age=rx.patient.age,
                patient_weight_kg=rx.patient.weight_kg,
                active_meds=active_meds_for_patient(rx.patient_id, exclude_rx_id=rx.id),
            )
            if safety["requires_override"] and not override_reason:
                flash(
                    "High-severity safety alert triggered on edited prescription. Provide an override justification or revise.",
                    "error",
                )
                return render_template(
                    "prescription_form.html",
                    mode="edit",
                    rx=rx,
                    form=f,
                    items=items,
                    safety=safety,
                    patient_ctx=rx.patient,
                    templates=templates,
                    patients=patients,
                )

            # Snapshot prior version before mutating
            snap = PrescriptionVersion(
                prescription_id=rx.id,
                version=rx.version,
                diagnosis=rx.diagnosis,
                vitals=rx.vitals or "",
                notes=rx.notes or "",
                follow_up=rx.follow_up,
                items_json=json.dumps([
                    {
                        "medicine": it.medicine,
                        "dosage": it.dosage,
                        "frequency": it.frequency,
                        "duration": it.duration,
                        "timing": it.timing,
                    }
                    for it in rx.items
                ]),
                safety_alerts_json=rx.safety_alerts_json,
                override_reason=rx.override_reason,
                content_hash=rx.content_hash,
                edit_reason=edit_reason,
            )
            db.session.add(snap)

            # Mutate current prescription and increment version + re-sign QR
            rx.version += 1
            rx.diagnosis = diagnosis
            rx.vitals = vitals
            rx.notes = notes
            rx.follow_up = follow_up
            rx.safety_alerts_json = json.dumps(safety["alerts"])
            rx.override_reason = override_reason if safety["alerts"] else ""
            rx.items.clear()
            for it in items:
                rx.items.append(PrescriptionItem(**it))

            db.session.flush()
            seal_prescription(rx)
            db.session.commit()

            audit(
                "RX_UPDATED",
                target_type="prescription",
                target_id=rx.rx_code,
                details=f"Amended to v{rx.version}: {edit_reason}",
            )
            flash(f"Prescription updated to v{rx.version} and QR signature refreshed.", "success")
            return redirect(url_for("view_prescription", rx_id=rx.id))

        form = {
            "patient_email": rx.patient.email,
            "diagnosis": rx.diagnosis,
            "vitals": rx.vitals or "",
            "notes": rx.notes or "",
            "follow_up": rx.follow_up.isoformat() if rx.follow_up else "",
            "override_reason": rx.override_reason or "",
        }
        items = [
            {
                "medicine": it.medicine,
                "dosage": it.dosage,
                "frequency": it.frequency,
                "duration": it.duration,
                "timing": it.timing,
            }
            for it in rx.items
        ]
        return render_template(
            "prescription_form.html",
            mode="edit",
            rx=rx,
            form=form,
            items=items,
            safety=None,
            patient_ctx=rx.patient,
            templates=templates,
            patients=patients,
        )

    @app.post("/doctor/rx/<int:rx_id>/revoke")
    @role_required("doctor")
    def revoke_prescription(rx_id):
        rx = db.get_or_404(Prescription, rx_id)
        if rx.doctor_id != current_user.id:
            abort(403)
        if rx.status != "active":
            flash(f"Prescription is already {rx.status}.", "info")
            return redirect(url_for("view_prescription", rx_id=rx.id))
        reason = request.form.get("reason", "").strip() or "Cancelled by issuing physician"
        rx.status = "revoked"
        rx.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        rx.revoke_reason = reason[:300]
        db.session.commit()
        audit("RX_REVOKED", target_type="prescription", target_id=rx.rx_code, details=reason)
        flash(f"Prescription {rx.rx_code} has been revoked.", "info")
        return redirect(url_for("view_prescription", rx_id=rx.id))

    @app.post("/doctor/templates/save")
    @role_required("doctor")
    def save_template():
        name = request.form.get("template_name", "").strip()
        diagnosis = request.form.get("diagnosis", "").strip()
        notes = request.form.get("notes", "").strip()
        items = parse_med_items_from_form(request.form)
        if not name or not diagnosis or not items:
            return jsonify({"ok": False, "error": "Template name, diagnosis, and >=1 medicine required."}), 400
        tpl = ClinicalTemplate(
            doctor_id=current_user.id,
            name=name[:120],
            diagnosis=diagnosis[:300],
            notes=notes,
            items_json=json.dumps(items),
        )
        db.session.add(tpl)
        db.session.commit()
        return jsonify({"ok": True, "id": tpl.id, "name": tpl.name})

    @app.post("/doctor/templates/<int:tpl_id>/delete")
    @role_required("doctor")
    def delete_template(tpl_id):
        tpl = db.get_or_404(ClinicalTemplate, tpl_id)
        if tpl.doctor_id != current_user.id:
            abort(403)
        db.session.delete(tpl)
        db.session.commit()
        flash("Clinical template removed.", "info")
        return redirect(url_for("doctor_dashboard"))

    # --------------------------------------------------------------- doctor APIs
    @app.get("/api/medicines")
    @login_required
    def api_medicines():
        q = request.args.get("q", "")
        return jsonify({"results": search_formulary(q, limit=12)})

    @app.get("/api/patient-context")
    @role_required("doctor")
    def api_patient_context():
        email = request.args.get("email", "").strip().lower()
        p = User.query.filter_by(email=email, role="patient").first()
        if not p:
            return jsonify({"found": False})
        return jsonify({
            "found": True,
            "name": p.name,
            "age": p.age,
            "gender": p.gender,
            "blood_group": p.blood_group,
            "weight_kg": p.weight_kg,
            "allergies": p.allergies or "",
            "chronic_conditions": p.chronic_conditions or "",
            "active_meds": active_meds_for_patient(p.id),
        })

    @app.post("/api/safety-check")
    @role_required("doctor")
    def api_safety_check():
        payload = request.get_json(silent=True) or {}
        email = (payload.get("patient_email") or "").strip().lower()
        p = User.query.filter_by(email=email, role="patient").first() if email else None
        exclude_id = payload.get("exclude_rx_id")
        res = run_safety_checks(
            payload.get("items") or [],
            patient_allergies=(p.allergies or "") if p else "",
            patient_age=p.age if p else None,
            patient_weight_kg=p.weight_kg if p else None,
            active_meds=active_meds_for_patient(p.id, exclude_rx_id=exclude_id) if p else [],
        )
        return jsonify(res)

    @app.post("/api/parse-voice")
    @role_required("doctor")
    def api_parse_voice():
        payload = request.get_json(silent=True) or {}
        transcript = payload.get("transcript", "")
        parsed = parse_voice_dictation(transcript)
        follow_up_iso = ""
        if parsed.get("follow_up_days"):
            follow_up_iso = (datetime.now(timezone.utc).date() + timedelta(days=parsed["follow_up_days"])).isoformat()
        parsed["follow_up"] = follow_up_iso
        return jsonify(parsed)

    # -------------------------------------------------------------- patient
    @app.route("/patient")
    @role_required("patient")
    def patient_dashboard():
        rxs = (
            Prescription.query.filter_by(patient_id=current_user.id)
            .order_by(Prescription.created_at.desc())
            .all()
        )
        today = datetime.now(timezone.utc).date()
        todays_logs = DoseLog.query.filter_by(patient_id=current_user.id, taken_date=today).all()
        taken_keys = {(d.prescription_id, d.medicine, d.slot) for d in todays_logs}
        active_rxs = [r for r in rxs if r.status == "active"]
        return render_template(
            "patient_dashboard.html",
            rxs=rxs,
            active_rxs=active_rxs,
            taken_keys=taken_keys,
            today=today,
        )

    @app.route("/patient/profile", methods=["GET", "POST"])
    @role_required("patient")
    def patient_profile():
        if request.method == "POST":
            f = request.form
            current_user.name = f.get("name", current_user.name).strip() or current_user.name
            current_user.age = int(f["age"]) if f.get("age", "").isdigit() else None
            current_user.gender = f.get("gender") or None
            current_user.phone = f.get("phone", "").strip() or None
            current_user.blood_group = f.get("blood_group") or None
            if f.get("weight_kg"):
                try:
                    current_user.weight_kg = float(f["weight_kg"])
                except ValueError:
                    pass
            else:
                current_user.weight_kg = None
            current_user.allergies = f.get("allergies", "").strip()
            current_user.chronic_conditions = f.get("chronic_conditions", "").strip()
            current_user.emergency_contact = f.get("emergency_contact", "").strip()
            db.session.commit()
            audit("PATIENT_PROFILE_UPDATED", target_type="user", target_id=current_user.id, details="Updated medical/allergy profile")
            flash("Health & allergy profile updated.", "success")
            return redirect(url_for("patient_profile"))
        return render_template("patient_profile.html")

    @app.post("/patient/dose-log")
    @role_required("patient")
    def log_dose():
        rx_id = request.form.get("rx_id", type=int)
        medicine = request.form.get("medicine", "").strip()
        slot = request.form.get("slot", "Morning").strip()
        rx = db.get_or_404(Prescription, rx_id)
        if rx.patient_id != current_user.id or slot not in ("Morning", "Afternoon", "Night"):
            abort(403)
        today = datetime.now(timezone.utc).date()
        existing = DoseLog.query.filter_by(
            prescription_id=rx.id,
            patient_id=current_user.id,
            medicine=medicine,
            taken_date=today,
            slot=slot,
        ).first()
        if existing:
            db.session.delete(existing)
            db.session.commit()
        else:
            db.session.add(
                DoseLog(
                    prescription_id=rx.id,
                    patient_id=current_user.id,
                    medicine=medicine,
                    taken_date=today,
                    slot=slot,
                )
            )
            db.session.commit()
        return redirect(url_for("patient_dashboard"))

    # ----------------------------------------------------- shared (guarded)
    def _unified_host() -> str | None:
        hn = socket.gethostname()
        if hn and hn.endswith(".local"):
            return hn
        try:
            out = subprocess.check_output(["ifconfig"], text=True, timeout=1)
            ips = [x for x in re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", out) if not x.startswith("127.")]
            if ips:
                return ips[0]
        except Exception:
            pass
        return None

    def qr_verify_url(token: str) -> str:
        public_base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
        path = url_for("verify_prescription", token=token)
        if public_base:
            return f"{public_base}{path}"
        url = url_for("verify_prescription", token=token, _external=True)
        if not app.config.get("TESTING") and request.host.startswith(("127.0.0.1", "localhost")):
            host = _unified_host()
            if host:
                port = f":{request.host.split(':', 1)[1]}" if ":" in request.host else ""
                url = f"{request.scheme}://{host}{port}{path}"
        return url

    @app.route("/prescription/<int:rx_id>")
    @login_required
    def view_prescription(rx_id):
        rx = db.get_or_404(Prescription, rx_id)
        if not can_view(rx):
            abort(403)
        verify_url = qr_verify_url(rx.qr_token)
        qr_img = qr_svg_data_uri(verify_url, size=150)
        explanations = [
            {
                "medicine": it.medicine,
                **explain_medicine(it.medicine, it.dosage, it.frequency, it.timing),
            }
            for it in rx.items
        ]
        audit("RX_VIEWED", target_type="prescription", target_id=rx.rx_code or rx.id, details=f"Viewed by {current_user.role}")
        return render_template(
            "prescription_view.html",
            rx=rx,
            qr_img=qr_img,
            verify_url=verify_url,
            explanations=explanations,
        )

    @app.route("/prescription/<int:rx_id>/pdf")
    @login_required
    def prescription_pdf(rx_id):
        rx = db.get_or_404(Prescription, rx_id)
        if not can_view(rx):
            abort(403)
        verify_url = qr_verify_url(rx.qr_token)
        audit("RX_PDF_DOWNLOADED", target_type="prescription", target_id=rx.rx_code or rx.id, details="Exported signed PDF")
        return send_file(
            build_prescription_pdf(rx, verify_url=verify_url),
            mimetype="application/pdf",
            download_name=f"{rx.rx_code or f'prescription-{rx.id}'}.pdf",
        )

    @app.route("/prescription/<int:rx_id>/reminder.ics")
    @login_required
    def prescription_ics(rx_id):
        rx = db.get_or_404(Prescription, rx_id)
        if not can_view(rx):
            abort(403)
        start_dt = (rx.follow_up or (datetime.now(timezone.utc).date() + timedelta(days=1))).strftime("%Y%m%d")
        med_lines = "\\n".join(f"- {it.medicine} ({it.dosage}, {it.frequency})" for it in rx.items)
        ics = "\r\n".join([
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Prescribe//Medication Reminder//EN",
            "BEGIN:VEVENT",
            f"UID:pr-{rx.id}-v{rx.version}@prescribe.local",
            f"DTSTART;VALUE=DATE:{start_dt}",
            f"SUMMARY:{rx.rx_code} Medication & Follow-up ({rx.diagnosis})",
            f"DESCRIPTION:Dr. {rx.doctor.name}\\n{med_lines}",
            "END:VEVENT",
            "END:VCALENDAR",
        ])
        return Response(
            ics,
            mimetype="text/calendar",
            headers={"Content-Disposition": f"attachment; filename={rx.rx_code or rx.id}-reminder.ics"},
        )

    # ------------------------------------------------- pharmacist & QR verify
    @app.route("/verify", methods=["GET", "POST"])
    def verify_prescription():
        token = (request.values.get("token") or "").strip()
        code = (request.values.get("code") or "").strip().upper()
        result = None

        if token:
            parsed = verify_rx_token(token, app.config["SECRET_KEY"])
            if not parsed:
                result = {
                    "state": "invalid",
                    "headline": "TAMPERED OR INVALID QR SIGNATURE",
                    "detail": "The cryptographic HMAC-SHA256 signature on this QR token failed verification.",
                }
                audit("RX_VERIFY_FAILED", target_type="qr_token", target_id=token[:24], details="Invalid HMAC signature")
            else:
                rx = db.session.get(Prescription, parsed["rx_id"])
                if not rx or rx.rx_code != parsed["rx_code"]:
                    result = {
                        "state": "invalid",
                        "headline": "PRESCRIPTION NOT FOUND",
                        "detail": "Token signature is formatted correctly, but no matching prescription exists.",
                    }
                elif rx.version != parsed["version"] or rx.content_hash[:16] != parsed["hash16"]:
                    result = {
                        "state": "superseded",
                        "headline": f"OUTDATED / SUPERSEDED VERSION (QR v{parsed['version']}, Current v{rx.version})",
                        "detail": "This QR code belongs to an older version or modified record. Request the latest prescription copy.",
                        "rx": rx,
                    }
                elif rx.status == "revoked":
                    result = {
                        "state": "revoked",
                        "headline": "REVOKED BY ISSUING PHYSICIAN",
                        "detail": rx.revoke_reason or "This prescription was cancelled and must not be dispensed.",
                        "rx": rx,
                    }
                elif rx.status == "dispensed":
                    result = {
                        "state": "dispensed",
                        "headline": "ALREADY DISPENSED (CANNOT REUSE)",
                        "detail": f"Dispensed on {rx.dispensed_at.strftime('%d %b %Y %H:%M') if rx.dispensed_at else '-'}.",
                        "rx": rx,
                    }
                else:
                    result = {
                        "state": "valid",
                        "headline": "AUTHENTIC & ACTIVE PRESCRIPTION",
                        "detail": "Cryptographic HMAC-SHA256 & content hash verified against immutable clinic record.",
                        "rx": rx,
                    }
                if rx:
                    audit("RX_VERIFIED", target_type="prescription", target_id=rx.rx_code, details=f"Verify result: {result['state']}")
        elif code:
            rx = Prescription.query.filter_by(rx_code=code).first()
            if not rx:
                result = {
                    "state": "invalid",
                    "headline": f"NO PRESCRIPTION FOUND FOR {code}",
                    "detail": "Double-check the Prescription ID or scan the QR code directly.",
                }
            else:
                state_map = {
                    "active": ("valid", "AUTHENTIC & ACTIVE PRESCRIPTION", "Record verified by Prescription ID lookup."),
                    "dispensed": ("dispensed", "ALREADY DISPENSED (CANNOT REUSE)", "Already fulfilled by a pharmacy."),
                    "revoked": ("revoked", "REVOKED BY ISSUING PHYSICIAN", rx.revoke_reason or "Cancelled by doctor."),
                }
                st, hl, dt = state_map.get(rx.status, ("invalid", "UNKNOWN STATUS", ""))
                result = {"state": st, "headline": hl, "detail": dt, "rx": rx}
                audit("RX_VERIFIED", target_type="prescription", target_id=rx.rx_code, details=f"Code lookup result: {st}")

        can_see_clinical = bool(
            result
            and result.get("rx")
            and current_user.is_authenticated
            and (
                (current_user.role == "pharmacist" and current_user.approved)
                or current_user.id in (result["rx"].doctor_id, result["rx"].patient_id)
            )
        )
        can_open_pdf = bool(
            result
            and result.get("rx")
            and (
                can_see_clinical
                or (token and result.get("state") in ("valid", "dispensed", "revoked"))
            )
        )
        pdf_token = result["rx"].qr_token if can_open_pdf else ""
        return render_template(
            "verify.html",
            token=token,
            code=code,
            result=result,
            can_see_clinical=can_see_clinical,
            can_open_pdf=can_open_pdf,
            pdf_token=pdf_token,
        )

    @app.route("/verify/pdf")
    def verify_pdf():
        token = (request.args.get("token") or "").strip()
        parsed = verify_rx_token(token, app.config["SECRET_KEY"])
        if not parsed:
            abort(403)
        rx = db.session.get(Prescription, parsed["rx_id"])
        if (
            not rx
            or rx.rx_code != parsed["rx_code"]
            or rx.version != parsed["version"]
            or rx.content_hash[:16] != parsed["hash16"]
        ):
            abort(403)
        download = request.args.get("download") == "1"
        audit(
            "RX_PDF_OPENED_VIA_VERIFY",
            target_type="prescription",
            target_id=rx.rx_code,
            details="Opened signed PDF from QR verification",
        )
        return send_file(
            build_prescription_pdf(rx, verify_url=qr_verify_url(rx.qr_token)),
            mimetype="application/pdf",
            as_attachment=download,
            download_name=f"{rx.rx_code}.pdf",
        )

    @app.route("/pharmacist")
    @role_required("pharmacist")
    def pharmacist_dashboard():
        dispensed_rxs = (
            Prescription.query.filter_by(dispensed_by_id=current_user.id)
            .order_by(Prescription.dispensed_at.desc())
            .all()
        )
        active_count = Prescription.query.filter_by(status="active").count()
        return render_template(
            "pharmacist_dashboard.html",
            dispensed_rxs=dispensed_rxs,
            active_count=active_count,
        )

    @app.post("/pharmacist/dispense/<int:rx_id>")
    @role_required("pharmacist")
    def dispense_prescription(rx_id):
        rx = db.get_or_404(Prescription, rx_id)
        if rx.status != "active":
            flash(f"Blocked: prescription {rx.rx_code} is {rx.status} and cannot be dispensed.", "error")
            return redirect(url_for("verify_prescription", token=rx.qr_token))

        notes = request.form.get("dispense_notes", "").strip()[:300]
        rx.status = "dispensed"
        rx.dispensed_by_id = current_user.id
        rx.dispensed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        rx.dispense_notes = notes
        db.session.commit()

        audit(
            "RX_DISPENSED",
            target_type="prescription",
            target_id=rx.rx_code,
            details=f"Dispensed by {current_user.pharmacy_name or current_user.name}. Notes: {notes or 'None'}",
        )
        flash(f"Prescription {rx.rx_code} marked as DISPENSED and locked against reuse.", "success")
        return redirect(url_for("verify_prescription", token=rx.qr_token))

    # ---------------------------------------------------------------- admin
    @app.route("/admin")
    @role_required("admin")
    def admin_dashboard():
        pending_doctors = User.query.filter_by(role="doctor", approved=False).all()
        approved_doctors = User.query.filter_by(role="doctor", approved=True).all()
        pending_pharmacists = User.query.filter_by(role="pharmacist", approved=False).all()
        approved_pharmacists = User.query.filter_by(role="pharmacist", approved=True).all()
        chain_status = verify_audit_chain(AuditLog.query.order_by(AuditLog.seq.asc()).all())
        stats = {
            "patients": User.query.filter_by(role="patient").count(),
            "prescriptions": Prescription.query.count(),
            "dispensed": Prescription.query.filter_by(status="dispensed").count(),
        }
        return render_template(
            "admin_dashboard.html",
            pending_doctors=pending_doctors,
            approved_doctors=approved_doctors,
            pending_pharmacists=pending_pharmacists,
            approved_pharmacists=approved_pharmacists,
            chain_status=chain_status,
            stats=stats,
        )

    @app.post("/admin/approve/<int:uid>")
    @role_required("admin")
    def approve_user(uid):
        u = db.get_or_404(User, uid)
        if u.role not in ("doctor", "pharmacist"):
            abort(400)
        u.approved = True
        db.session.commit()
        audit("USER_APPROVED", target_type="user", target_id=u.id, details=f"Approved {u.role}: {u.email}")
        flash(f"{u.role.title()} {u.name} approved.", "success")
        return redirect(url_for("admin_dashboard"))

    @app.post("/admin/reject/<int:uid>")
    @role_required("admin")
    def reject_user(uid):
        u = db.get_or_404(User, uid)
        if u.role not in ("doctor", "pharmacist") or u.approved:
            abort(400)
        email, role = u.email, u.role
        db.session.delete(u)
        db.session.commit()
        audit("USER_REJECTED", target_type="user", target_id=uid, details=f"Rejected pending {role}: {email}")
        flash(f"Rejected pending {role} application ({email}).", "info")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/audit")
    @role_required("admin")
    def admin_audit():
        action_filter = request.args.get("action", "").strip()
        all_entries = AuditLog.query.order_by(AuditLog.seq.asc()).all()
        chain_status = verify_audit_chain(all_entries)
        entries = list(reversed(all_entries))
        if action_filter:
            entries = [e for e in entries if e.action == action_filter]
        actions = sorted({e.action for e in all_entries})
        return render_template(
            "audit_log.html",
            entries=entries[:250],
            chain_status=chain_status,
            action_filter=action_filter,
            actions=actions,
        )

    # ------------------------------------------------------- error handlers
    @app.errorhandler(403)
    def forbidden(_):
        return render_template("error.html", code=403, msg="You do not have permission to access this resource."), 403

    @app.errorhandler(404)
    def not_found(_):
        return render_template("error.html", code=404, msg="The requested page was not found."), 404

    # ------------------------------------------------------------------ CLI
    @app.cli.command("create-admin")
    def create_admin():
        """Create the admin account (reads ADMIN_EMAIL / ADMIN_PASSWORD)."""
        email = os.environ.get("ADMIN_EMAIL", "admin@example.com").strip().lower()
        pw = os.environ.get("ADMIN_PASSWORD") or secrets.token_urlsafe(10)
        if User.query.filter_by(email=email).first():
            print("Admin already exists.")
            return
        u = User(name="System Admin", email=email, role="admin", approved=True)
        u.set_password(pw)
        db.session.add(u)
        db.session.commit()
        record_audit(
            db,
            AuditLog,
            actor_id=u.id,
            actor_email=u.email,
            actor_role="admin",
            action="ADMIN_CREATED",
            target_type="user",
            target_id=u.id,
            details="CLI create-admin",
        )
        print(f"Admin created: {email} / {pw}")

    def _seed_demo_data() -> bool:
        if User.query.filter_by(email="doctor@prescribe.demo").first():
            return False

        admin = User.query.filter_by(role="admin").first()
        if not admin:
            admin = User(name="Admin Coordinator", email="admin@prescribe.demo", role="admin", approved=True)
            admin.set_password("AdminPass123!")
            db.session.add(admin)

        doc = User(
            name="Meera Nair",
            email="doctor@prescribe.demo",
            role="doctor",
            specialization="MD Internal Medicine",
            registration_no="MCI-2019-48210",
            clinic_name="CarePlus Digital Clinic",
            clinic_address="Sector 18, Noida, UP",
            approved=True,
        )
        doc.set_password("DoctorPass123!")

        pending_doc = User(
            name="Rohan Kapoor",
            email="pending.doc@prescribe.demo",
            role="doctor",
            specialization="Pediatrics",
            registration_no="DMC-2023-99104",
            clinic_name="Sunrise Child Care",
            approved=False,
        )
        pending_doc.set_password("DoctorPass123!")

        pharm = User(
            name="Vikram Joshi",
            email="pharmacy@prescribe.demo",
            role="pharmacist",
            pharmacy_name="Apollo Care Pharmacy",
            pharmacy_license="DL-UP-2021-7741",
            approved=True,
        )
        pharm.set_password("PharmaPass123!")

        pat1 = User(
            name="Aarav Sharma",
            email="patient@prescribe.demo",
            role="patient",
            age=32,
            gender="Male",
            phone="+91-98100-11223",
            blood_group="B+",
            weight_kg=72.0,
            allergies="Penicillin, Sulfa",
            chronic_conditions="Mild Seasonal Allergic Rhinitis",
            emergency_contact="Priya Sharma (+91-98100-99887)",
            approved=True,
        )
        pat1.set_password("PatientPass123!")

        pat2 = User(
            name="Sunita Verma",
            email="sunita@prescribe.demo",
            role="patient",
            age=58,
            gender="Female",
            phone="+91-98200-44556",
            blood_group="O+",
            weight_kg=64.0,
            allergies="",
            chronic_conditions="Type 2 Diabetes, Essential Hypertension",
            approved=True,
        )
        pat2.set_password("PatientPass123!")

        db.session.add_all([doc, pending_doc, pharm, pat1, pat2])
        db.session.flush()

        # Sample Rx 1 (Active, for Aarav)
        rx1 = Prescription(
            doctor_id=doc.id,
            patient_id=pat1.id,
            diagnosis="Acute Viral Fever with Pharyngitis",
            vitals="BP 118/76 mmHg · Temp 100.8°F · SpO2 99%",
            notes="Hydration + warm saline gargles twice daily. Monitor fever chart.",
            follow_up=datetime.now(timezone.utc).date() + timedelta(days=4),
            status="active",
        )
        rx1.items.extend([
            PrescriptionItem(medicine="Paracetamol 650mg (Dolo)", dosage="1 tablet (650mg)", frequency="TDS", duration="3 days", timing="After food"),
            PrescriptionItem(medicine="Cetirizine 10mg", dosage="1 tablet (10mg)", frequency="OD", duration="5 days", timing="Bedtime"),
            PrescriptionItem(medicine="Pantoprazole 40mg", dosage="1 tablet (40mg)", frequency="OD", duration="5 days", timing="Empty stomach"),
        ])
        db.session.add(rx1)
        db.session.flush()
        seal_prescription(rx1)

        # Sample Rx 2 (Dispensed, for Sunita, with v2 version history)
        rx2 = Prescription(
            doctor_id=doc.id,
            patient_id=pat2.id,
            diagnosis="Essential Hypertension & Dyslipidemia Follow-up",
            vitals="BP 134/84 mmHg · Pulse 76 bpm",
            notes="Low-sodium diet, 30 min brisk walk daily.",
            follow_up=datetime.now(timezone.utc).date() + timedelta(days=30),
            status="dispensed",
            version=2,
            dispensed_by_id=pharm.id,
            dispensed_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=3),
            dispense_notes="30-day supply dispensed with counseling.",
        )
        rx2.items.extend([
            PrescriptionItem(medicine="Telmisartan 40mg", dosage="1 tablet (40mg)", frequency="OD", duration="30 days", timing="Morning"),
            PrescriptionItem(medicine="Atorvastatin 20mg", dosage="1 tablet (20mg)", frequency="OD", duration="30 days", timing="Bedtime"),
        ])
        db.session.add(rx2)
        db.session.flush()
        seal_prescription(rx2)

        db.session.add(
            PrescriptionVersion(
                prescription_id=rx2.id,
                version=1,
                diagnosis="Essential Hypertension Review",
                vitals="BP 142/88 mmHg",
                notes="Initial review.",
                items_json=json.dumps([
                    {"medicine": "Telmisartan 40mg", "dosage": "1 tablet (40mg)", "frequency": "OD", "duration": "15 days", "timing": "Morning"}
                ]),
                content_hash="v1-initial-snapshot",
                edit_reason="Added Atorvastatin 20mg after lipid profile review",
            )
        )
        db.session.commit()

        record_audit(db, AuditLog, actor_id=admin.id, actor_email=admin.email, actor_role="admin",
                     action="SEED_DEMO", target_type="system", target_id="prescribe", details="Seeded demo users & prescriptions")
        record_audit(db, AuditLog, actor_id=doc.id, actor_email=doc.email, actor_role="doctor",
                     action="RX_CREATED", target_type="prescription", target_id=rx1.rx_code, details=f"Issued to {pat1.email}")
        record_audit(db, AuditLog, actor_id=pharm.id, actor_email=pharm.email, actor_role="pharmacist",
                     action="RX_DISPENSED", target_type="prescription", target_id=rx2.rx_code, details="30-day supply dispensed")
        return True

    @app.cli.command("seed-demo")
    def seed_demo():
        """Populate sample clinical accounts and prescriptions across all 4 portals."""
        if not _seed_demo_data():
            print("Demo data already seeded.")
            return
        print("Demo data seeded successfully!")
        print("  Admin:      admin@prescribe.demo / AdminPass123!")
        print("  Doctor:     doctor@prescribe.demo / DoctorPass123!")
        print("  Pharmacist: pharmacy@prescribe.demo / PharmaPass123!")
        print("  Patient:    patient@prescribe.demo / PatientPass123! (Allergies: Penicillin, Sulfa)")

    if (is_vercel or os.environ.get("AUTO_SEED") == "1") and not app.config.get("TESTING"):
        with app.app_context():
            if User.query.count() == 0:
                _seed_demo_data()

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("PRODUCTION") != "1")
