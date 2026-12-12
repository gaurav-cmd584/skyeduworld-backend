"""
student_portal.py — Student self-registration + PHD progress module.

Drop this file next to your app.py (same folder). It plugs into your existing
Flask app as a Blueprint and reuses your existing DB helpers (q, q_ret,
hash_pw, verify_pw, tenant_filter, current_tenant_id, is_admin, get_user_perms,
login_required, super_admin_required, log_action, notify_tenant_admins,
assign_student_code, serialize) directly from app.py — nothing in app.py's
logic is duplicated or forked.

INTEGRATION — add these lines near the top of app.py, AFTER `app = Flask(...)`
and after all the helper functions below it are defined (safest spot: right
before your `@app.route('/')` index route):

    try:
        from student_portal import student_bp
        app.register_blueprint(student_bp)
    except Exception as _sp_ex:
        print('student_portal blueprint not loaded:', _sp_ex)

That's it — two new pages become available:
  /student-portal      -> student self-registration + login + PHD progress
  /referrer-console     -> staff page: referred/unregistered students,
                            PHD stage updates, referral fee entry
                            (uses your EXISTING staff session/login, so a
                            logged-in Admin/Staff user can just open it)

WHAT THIS ADDS
---------------
1. New columns (auto-migrated on first import, safe / idempotent):
     associates.email, references_.email
     students.ref_email, students.referred_type, students.referred_id,
     students.registration_stage, students.student_password,
     students.student_session_token, students.self_registered,
     students.extension_status, students.extension_remarks,
     students.extension_requested_at, students.extension_decided_at
2. New tables: student_phd_stages (8 standard PhD lifecycle stages per
   student), student_progress_reports (4 six-monthly progress reports per
   student)
3. Public routes (no staff login needed):
     POST /api/public/student-register   (name, phone, email, ref_email)
     POST /api/public/student-login      (identifier, password)
4. Student-session routes (student must be logged in):
     POST /api/student/logout
     GET  /api/student/me
     POST /api/student/complete-profile
     POST /api/student/change-password
     POST /api/student/request-extension
5. Staff routes (existing @login_required from app.py — Admin/Staff session):
     GET  /api/referred-students
     GET  /api/students/<id>/phd-stages
     PUT  /api/students/<id>/phd-stages/<stage_id>
     GET  /api/students/<id>/progress-reports
     PUT  /api/students/<id>/progress-reports/<report_id>
     PUT  /api/students/<id>/extension           (Admin only — approve/reject)
     GET  /api/students/<id>/referral-fee
     POST /api/students/<id>/referral-fee
     GET  /api/unassigned-students          (Super Admin only)
     GET  /api/unassigned-students/candidates?tenant_id=  (Super Admin only)
     POST /api/unassigned-students/<id>/assign (Super Admin only — also accepts
          an optional tenant_id to move the student to a different institute)

HOW THE REFERENCE-EMAIL LINK WORKS
-----------------------------------
Student fills Name / Phone / Email / Reference Email on the public form.
Reference Email is matched (case-insensitive) against `associates.email`
first, then `references_.email` (an Associate and a Reference/Consultant
record are treated the same way — you told me Consultant = Reference).
  - match in associates    -> referred_type='associate', referred_id=<id>
  - match in references_   -> referred_type='reference', referred_id=<id>
  - no match anywhere      -> referred_type='unassigned' and the record is
                              queued for Super Admin to manually assign via
                              /referrer-console (Super Admin section) or the
                              /api/unassigned-students endpoints.

The student lands in your existing `students` table with status='Draft'
(same convention your app already uses for partial/unregistered students)
and registration_stage='Unregistered'. After they log in and submit the
full profile form, registration_stage becomes 'Profile Completed'. The FEE
SECTION (total_fee / payments) is only ever touched by:
  - Admin / Super Admin (always), or
  - the specific Associate-manager (can_manage_associates permission) if
    referred_type='associate', or
  - the specific Reference/Consultant-manager (can_manage_references
    permission) if referred_type='reference'.
A student can NEVER see fee data — /api/student/me deliberately returns only
name/mobile/email/course/university/registration stage + profile fields +
PHD progress, never total_fee/paid/fee_payments.
"""

import os
import re
import sys
import uuid
from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, request, jsonify, session, g, send_from_directory

# Reuse the already-loading app module instead of importing it a second time.
# Under gunicorn (app:app) it is sys.modules['app']; with `python app.py` it is
# '__main__' — a plain `import app` there would load app.py twice (two Flask
# apps, init_db twice).
core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    if _main is not None and hasattr(_main, 'q'):
        core = _main
    else:
        import app as core  # noqa: E402

STUDENT_MAX_FAILED = 5
STUDENT_LOCK_MINUTES = 15
NAME_RE = re.compile(r"^[A-Za-zऀ-ॿ .'\-]{2,100}$")  # English/Hindi letters, space . ' -

student_bp = Blueprint('student_portal', __name__)

PHD_STAGES = [
    'Registration',
    'Coursework',
    'RRC / Proposal Approval',
    'Synopsis Submission',
    'Pre-Submission Seminar',
    'Thesis Submission',
    'Viva-Voce',
    'Degree Awarded',
]

# Minimum 4 six-monthly progress reports, required between RRC/Proposal
# Approval and Synopsis Submission in the real PhD lifecycle.
NUM_PROGRESS_REPORTS = 4

# Fields the student fills in on the "Complete Profile" form — also the
# fields /api/student/me must send back so the frontend can correctly compute
# % completion and show the profile summary instead of getting stuck showing
# the edit form / incomplete banner forever.
PROFILE_FIELDS = [
    'father', 'mother', 'dob', 'gender', 'aadhar', 'state', 'district',
    'pincode', 'course', 'subject', 'university', 'batch', 'enroll_no',
    'roll_no', 'address',
]


# --------------------------------------------------------------------------
# One-time schema migration (idempotent — safe to run on every deploy)
# --------------------------------------------------------------------------
def ensure_schema():
    try:
        core.q("ALTER TABLE associates ADD COLUMN IF NOT EXISTS email TEXT", commit=True)
        core.q("ALTER TABLE references_ ADD COLUMN IF NOT EXISTS email TEXT", commit=True)
        for col_sql in [
            "ADD COLUMN IF NOT EXISTS ref_email TEXT",
            "ADD COLUMN IF NOT EXISTS referred_type TEXT",
            "ADD COLUMN IF NOT EXISTS referred_id INTEGER",
            "ADD COLUMN IF NOT EXISTS registration_stage TEXT DEFAULT 'Registered'",
            "ADD COLUMN IF NOT EXISTS student_password TEXT",
            "ADD COLUMN IF NOT EXISTS student_session_token TEXT",
            "ADD COLUMN IF NOT EXISTS self_registered BOOLEAN DEFAULT FALSE",
            "ADD COLUMN IF NOT EXISTS extension_status TEXT DEFAULT 'Not Requested'",
            "ADD COLUMN IF NOT EXISTS extension_remarks TEXT",
            "ADD COLUMN IF NOT EXISTS extension_requested_at TIMESTAMP",
            "ADD COLUMN IF NOT EXISTS extension_decided_at TIMESTAMP",
            "ADD COLUMN IF NOT EXISTS extension_reason TEXT",
            "ADD COLUMN IF NOT EXISTS extension_duration_months INTEGER",
            "ADD COLUMN IF NOT EXISTS extension_document_path TEXT",
            "ADD COLUMN IF NOT EXISTS extension_document_name TEXT",
            "ADD COLUMN IF NOT EXISTS student_failed_logins INTEGER DEFAULT 0",
            "ADD COLUMN IF NOT EXISTS student_locked_until TIMESTAMP",
            "ADD COLUMN IF NOT EXISTS student_must_change_password BOOLEAN DEFAULT FALSE",
        ]:
            core.q(f"ALTER TABLE students {col_sql}", commit=True)
        core.q("""
            CREATE TABLE IF NOT EXISTS student_notifications (
                id SERIAL PRIMARY KEY,
                tenant_id INTEGER,
                student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                message TEXT,
                is_read BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """, commit=True)
        core.q("""
            CREATE TABLE IF NOT EXISTS student_phd_stages (
                id SERIAL PRIMARY KEY,
                tenant_id INTEGER,
                student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
                stage_order INTEGER NOT NULL,
                stage_name TEXT NOT NULL,
                status TEXT DEFAULT 'Pending',
                remarks TEXT,
                updated_by INTEGER REFERENCES users(id),
                updated_at TIMESTAMP DEFAULT NOW(),
                created_at TIMESTAMP DEFAULT NOW()
            )
        """, commit=True)
        core.q("""
            CREATE TABLE IF NOT EXISTS student_progress_reports (
                id SERIAL PRIMARY KEY,
                tenant_id INTEGER,
                student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
                report_no INTEGER NOT NULL,
                status TEXT DEFAULT 'Pending',
                remarks TEXT,
                updated_by INTEGER REFERENCES users(id),
                updated_at TIMESTAMP DEFAULT NOW(),
                created_at TIMESTAMP DEFAULT NOW(),
                UNIQUE(student_id, report_no)
            )
        """, commit=True)
        core.q("UPDATE students SET registration_stage='Registered' WHERE registration_stage IS NULL", commit=True)
        core.q("UPDATE students SET extension_status='Not Requested' WHERE extension_status IS NULL", commit=True)
        # Backfill progress-report rows for any self-registered student, in ONE
        # query (was 4 queries per student on every deploy).
        core.q("""INSERT INTO student_progress_reports (tenant_id,student_id,report_no,status)
                  SELECT s.tenant_id, s.id, n, 'Pending' FROM students s CROSS JOIN generate_series(1,%s) AS n
                  WHERE s.self_registered=TRUE
                  ON CONFLICT (student_id,report_no) DO NOTHING""", (NUM_PROGRESS_REPORTS,), commit=True)
    except Exception as ex:
        try:
            core.get_db().rollback()
        except Exception:
            pass
        print('student_portal schema migration failed:', ex)
    # Separate step: may fail on old data that already has duplicate stages.
    try:
        core.q("CREATE UNIQUE INDEX IF NOT EXISTS idx_phd_stage_unique ON student_phd_stages(student_id, stage_order)", commit=True)
    except Exception as ex:
        try:
            core.get_db().rollback()
        except Exception:
            pass
        print('student_portal schema migration failed:', ex)


with core.app.app_context():
    ensure_schema()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def resolve_tenant_id(d):
    """Multi-tenant aware: tries subdomain, then client_code in the payload,
    then falls back to the default 'Sky Eduworld' tenant (same fallback your
    /api/login route already uses)."""
    host = (request.host or '').split(':')[0].lower()
    parts = host.split('.')
    if len(parts) >= 3:
        t = core.q("SELECT id FROM tenants WHERE LOWER(subdomain)=LOWER(%s)", (parts[0],), one=True)
        if t:
            return t['id']
    client_code = (d.get('client_code') or '').strip()
    if client_code:
        t = core.q("SELECT id FROM tenants WHERE LOWER(client_code)=LOWER(%s)", (client_code,), one=True)
        if t:
            return t['id']
    t = core.q("SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1", one=True)
    return t['id'] if t else None


def find_referrer_by_email(tenant_id, email):
    email = (email or '').strip().lower()
    if not email:
        return 'unassigned', None
    a = core.q("SELECT id FROM associates WHERE tenant_id=%s AND parent_id IS NULL AND LOWER(email)=%s LIMIT 1",
               (tenant_id, email), one=True)
    if a:
        return 'associate', a['id']
    r = core.q("SELECT id FROM references_ WHERE tenant_id=%s AND parent_id IS NULL AND LOWER(email)=%s LIMIT 1",
               (tenant_id, email), one=True)
    if r:
        return 'reference', r['id']
    return 'unassigned', None


def seed_phd_stages(student_id, tenant_id):
    for i, name in enumerate(PHD_STAGES, start=1):
        status = 'Completed' if i == 1 else 'Pending'
        core.q("INSERT INTO student_phd_stages (tenant_id,student_id,stage_order,stage_name,status) "
               "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", (tenant_id, student_id, i, name, status), commit=True)


def ensure_phd_tracking(sid):
    """Every Ph.D student gets the Ph.D stages and progress reports, however they were added."""
    try:
        st = core.q("SELECT id, tenant_id, course, status FROM students WHERE id=%s", (sid,), one=True)
        if not st or not is_phd_course(st.get('course')):
            return
        if not core.q("SELECT 1 FROM student_phd_stages WHERE student_id=%s LIMIT 1", (sid,), one=True):
            for i, name in enumerate(PHD_STAGES, start=1):
                core.q("INSERT INTO student_phd_stages (tenant_id,student_id,stage_order,stage_name,status) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                       (st['tenant_id'], sid, i, name, 'Completed' if (i == 1 and st.get('status') != 'Draft') else 'Pending'), commit=True)
        elif st.get('status') != 'Draft':
            # admission confirmed: registration stage is done (unless staff set it themselves)
            core.q("UPDATE student_phd_stages SET status='Completed', updated_at=NOW() WHERE student_id=%s AND stage_order=1 AND status='Pending' AND updated_by IS NULL", (sid,), commit=True)
        seed_progress_reports(sid, st['tenant_id'])
    except Exception as ex:
        try: core.get_db().rollback()
        except Exception: pass
        print('ensure_phd_tracking failed:', ex)


def backfill_phd_tracking():
    rows = core.q("""SELECT s.id, s.course FROM students s WHERE COALESCE(s.course,'')<>''
                      AND NOT EXISTS (SELECT 1 FROM student_phd_stages x WHERE x.student_id=s.id)""")
    n = 0
    for r in rows:
        if is_phd_course(r.get('course')):
            ensure_phd_tracking(r['id']); n += 1
    return n


def notify_student(student, title, message):
    """In-portal notification for the student (students have no staff user id,
    so they get their own small table)."""
    try:
        core.q("INSERT INTO student_notifications (tenant_id,student_id,title,message) VALUES (%s,%s,%s,%s)",
               (student.get('tenant_id'), student['id'], title, message), commit=True)
    except Exception:
        try: core.get_db().rollback()
        except Exception: pass


def recalc_student_paid(sid):
    core.q("UPDATE students SET paid=" + core.PAID_SUM_SQL + " WHERE id=%s",
           (sid, sid), commit=True)


def seed_progress_reports(student_id, tenant_id):
    for i in range(1, NUM_PROGRESS_REPORTS + 1):
        core.q("INSERT INTO student_progress_reports (tenant_id,student_id,report_no,status) "
               "VALUES (%s,%s,%s,'Pending') ON CONFLICT (student_id,report_no) DO NOTHING",
               (tenant_id, student_id, i), commit=True)


def student_public_payload(s):
    payload = {
        'id': s['id'], 'name': s.get('name'), 'mobile': s.get('mobile'), 'email': s.get('email'),
        'student_code': s.get('student_code'), 'registration_stage': s.get('registration_stage'),
        'course': s.get('course'), 'university': s.get('university'),
        'photo_path': s.get('photo_path'),
        # Uses our own /api/student/photo/<id> route, not /uploads/<file>,
        # because /uploads/ requires a staff session and would 401/redirect
        # for a student-only session — see get_student_photo() below.
        'photo_url': (f"/api/student/photo/{s['id']}" if s.get('photo_path') else None),
    }
    # Full profile sub-object (used by the frontend's completion % + summary
    # view). Previously these fields were missing entirely from this
    # response, so the frontend's completion check could never reach 100%
    # even after the student filled everything in — the profile status
    # never showed as complete no matter what.
    profile = {f: (s.get(f).isoformat() if hasattr(s.get(f), 'isoformat') else s.get(f)) for f in PROFILE_FIELDS}
    payload['profile'] = profile
    payload.update(profile)  # also flat, for callers that read fields directly
    payload['show_fees'] = fees_visible(s)
    payload['is_phd'] = is_phd_course(s.get('course'))
    return payload


def is_phd_course(course):
    c = re.sub(r'[^a-z]', '', str(course or '').lower())
    return c.startswith('phd') or 'doctor' in c


def fees_visible(s):
    """Fees are shown to a student only when the institute switches it on (for everyone, or for that student)."""
    if s.get('show_fees') is not None:
        return bool(s['show_fees'])
    try:
        t = core.q("SELECT COALESCE(student_fees_default, FALSE) AS v FROM tenants WHERE id=%s", (s.get('tenant_id'),), one=True)
        return bool(t and t['v'])
    except Exception:
        core.get_db().rollback(); return False


def student_login_required(f):
    @wraps(f)
    def wrap(*a, **kw):
        sid = session.get('student_id')
        if not sid or not session.get('is_student'):
            return jsonify({'error': 'Student login required'}), 401
        student = core.q("SELECT * FROM students WHERE id=%s", (sid,), one=True)
        if not student or student.get('student_session_token') != session.get('student_session_token'):
            session.clear()
            return jsonify({'error': 'Session expired, please login again'}), 401
        g.student = student
        return f(*a, **kw)
    return wrap


def can_manage_fee(student, fallback_perm='can_add_payment'):
    """Fee / progress gate: Admin/Super Admin always; for referred students the
    matching Associate/Reference manager; for every other student the normal
    app permission (before: ANY logged-in staff was allowed)."""
    if core.is_admin():
        return True
    uid = session.get('user_id')
    if not uid:
        return False
    perms = core.get_user_perms(uid)
    rtype = student.get('referred_type')
    if rtype == 'associate':
        return bool(perms.get('can_manage_associates'))
    if rtype == 'reference':
        return bool(perms.get('can_manage_references'))
    return bool(perms.get(fallback_perm))


# --------------------------------------------------------------------------
# Public: registration + login
# --------------------------------------------------------------------------
@student_bp.route('/api/public/student-register', methods=['POST'])
def public_student_register():
    d = request.json or {}
    ip = request.remote_addr or 'unknown'
    if core._ip_rate_limited(ip):
        return jsonify({'error': 'Too many attempts. Please try again later.'}), 429

    name = (d.get('name') or '').strip()
    phone = re.sub(r'\D', '', str(d.get('phone') or ''))
    email = (d.get('email') or '').strip()
    ref_email = (d.get('ref_email') or '').strip()
    partner = None
    if d.get('ref_code'):
        ex = sys.modules.get('extras')
        partner = ex.resolve_ref_code(d.get('ref_code')) if ex else None
        if not partner:
            return jsonify({'error': 'This referral link is no longer valid. Please contact the institute.'}), 400
        ref_email = partner['email']

    if not name or not phone or not email or not ref_email:
        return jsonify({'error': 'Name, phone, email and reference email are required'}), 400
    if len(phone) < 8:
        return jsonify({'error': 'Enter a valid phone number'}), 400
    # Honeypot: a hidden "website" field that real users never fill. Bots do.
    if (d.get('website') or '').strip():
        return jsonify({'success': True, 'message': 'Registration successful.'}), 201
    if not NAME_RE.match(name):
        return jsonify({'error': 'Name may contain only letters, spaces, dots or hyphens'}), 400
    email_re = r'^[^@\s<>"\']+@[^@\s<>"\']+\.[^@\s<>"\']+$'
    if not re.match(email_re, email) or not re.match(email_re, ref_email):
        return jsonify({'error': 'Enter a valid email address'}), 400
    if len(phone) > 13:
        return jsonify({'error': 'Enter a valid phone number'}), 400
    # Indian numbers typed with 0 / 91 / +91 are stored as the plain 10 digits
    if len(phone) == 11 and phone.startswith('0'):
        phone = phone[1:]
    elif len(phone) == 12 and phone.startswith('91'):
        phone = phone[2:]

    code = (d.get('client_code') or '').strip()
    if code and not partner and not core.q("SELECT 1 FROM tenants WHERE LOWER(client_code)=LOWER(%s)", (code,), one=True):
        return jsonify({'error': 'This registration link is not valid. Please ask your institute for the correct link.'}), 400
    password = str(d.get('password') or '')
    if password and (len(password) < 6 or not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password)):
        return jsonify({'error': 'Password must be at least 6 characters with letters and numbers'}), 400
    tid = partner['tenant_id'] if partner else resolve_tenant_id(d)
    if not tid:
        return jsonify({'error': 'Institute not found'}), 404
    tenant = core.q("SELECT status FROM tenants WHERE id=%s", (tid,), one=True) or {}
    if (tenant.get('status') or 'Active').lower() in ('inactive', 'expired', 'blocked', 'suspended', 'read only', 'readonly'):
        return jsonify({'error': 'Registration is currently closed for this institute'}), 403
    limit_error = core.check_tenant_limit(tid, 'students')
    if limit_error:
        return jsonify({'error': 'Registration is currently closed for this institute (seat limit reached)'}), 403

    dup = core.q("""SELECT id FROM students WHERE tenant_id=%s AND (
                        RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=RIGHT(%s,10) OR LOWER(TRIM(email))=LOWER(%s))""",
                 (tid, phone, email), one=True)
    if dup:
        return jsonify({'error': 'An account with this phone or email already exists. Please log in.'}), 400

    referred_type, referred_id = find_referrer_by_email(tid, ref_email)
    if partner and referred_type == 'unassigned':
        referred_type = partner['kind']

    row = core.q_ret("""
        INSERT INTO students (tenant_id,name,mobile,email,ref_email,referred_type,referred_id,
                               registration_stage,status,student_password,self_registered,
                               student_must_change_password)
        VALUES (%s,%s,%s,%s,%s,%s,%s,'Unregistered','Draft',%s,TRUE,%s) RETURNING *
    """, (tid, name, phone, email, ref_email, referred_type, referred_id, core.hash_pw(password or phone), not password))

    if not row:
        return jsonify({'error': 'Registration failed. Please try again.'}), 500
    if partner:
        core.q("UPDATE students SET partner_id=%s WHERE id=%s", (partner['id'], row['id']), commit=True)

    student_code = None
    try:
        student_code = core.assign_student_code(row['id'])
        seed_phd_stages(row['id'], tid)
        seed_progress_reports(row['id'], tid)
        if referred_type == 'unassigned':
            core.notify_tenant_admins(tid, 'New unassigned student registration',
                                       f"{name} has registered but the reference email did not match. Please assign.",
                                       'warning')
        else:
            core.notify_tenant_admins(tid, 'New student registration',
                                       f"{name} has registered (via {referred_type}).", 'info')
    except Exception:
        pass

    return jsonify({
        'success': True,
        'message': ('Registration successful. Sign in with your phone number and the password you created.' if password else
                    f'Registration successful. Your temporary password is your phone number ({phone}). Please sign in and change it.'),
        'login_id': phone, 'client_code': (core.q("SELECT client_code FROM tenants WHERE id=%s", (tid,), one=True) or {}).get('client_code'),
        'student_code': student_code or row.get('student_code'),
    }), 201


@student_bp.route('/api/public/student-login', methods=['POST'])
def public_student_login():
    d = request.json or {}
    ip = request.remote_addr or 'unknown'
    if core._ip_rate_limited(ip):
        return jsonify({'error': 'Too many attempts. Please try again later.'}), 429

    identifier = (d.get('identifier') or '').strip()
    password = (d.get('password') or '').strip()
    client_code = (d.get('client_code') or '').strip()
    if not identifier or not password:
        return jsonify({'error': 'Enter your phone/email and password'}), 400

    # Phone may be typed as "+91 98xxx" / "98xxx-xxxxx": compare digits only
    # (last 10 digits, so a +91 prefix still matches).
    digits = re.sub(r'\D', '', identifier)
    sql = """SELECT s.* FROM students s LEFT JOIN tenants t ON t.id=s.tenant_id
             WHERE s.student_password IS NOT NULL AND (
                   (%s <> '' AND RIGHT(regexp_replace(COALESCE(s.mobile,''),'\\D','','g'),10)=RIGHT(%s,10))
                   OR LOWER(s.email)=LOWER(%s))"""
    params = [digits, digits, identifier]
    if client_code and not core.q("SELECT 1 FROM tenants WHERE LOWER(client_code)=LOWER(%s)", (client_code,), one=True):
        client_code = ''  # an old or wrong link: search every institute instead
    if client_code:
        sql += " AND LOWER(COALESCE(t.client_code,''))=LOWER(%s)"
        params.append(client_code)
    candidates = core.q(sql + " ORDER BY s.id", params)
    if not candidates and client_code and not core.q("SELECT 1 FROM tenants WHERE LOWER(client_code)=LOWER(%s)", (client_code,), one=True):
        return jsonify({'error': 'Institute code not found. Clear the code and try again.', 'bad_client_code': True}), 401
    if not candidates:
        exists = core.q("""SELECT 1 FROM students s WHERE ((%s <> '' AND RIGHT(regexp_replace(COALESCE(s.mobile,''),'\\D','','g'),10)=RIGHT(%s,10))
                              OR LOWER(s.email)=LOWER(%s)) LIMIT 1""", (digits, digits, identifier), one=True)
        if exists:
            return jsonify({'error': 'Your portal login has not been activated yet. Please ask your institute to activate it (Student › Portal Login).',
                            'not_activated': True}), 401
        return jsonify({'error': 'No account found with this phone number or email. Please register first.'}), 401

    now = datetime.now()
    unlocked = [c for c in candidates if not (c.get('student_locked_until') and c['student_locked_until'] > now)]
    if not unlocked:
        return jsonify({'error': f'Too many wrong attempts. The account is locked for {STUDENT_LOCK_MINUTES} minutes.'}), 403
    pw_digits = re.sub(r'\D', '', password)
    alt = pw_digits[-10:] if (len(pw_digits) >= 10 and re.fullmatch(r'[\d\s+\-]+', password)) else None
    matches = [c for c in unlocked if core.verify_pw(c['student_password'], password)
               or (alt and c.get('student_must_change_password') and core.verify_pw(c['student_password'], alt))]
    if not matches:
        for c in unlocked:
            fails = int(c.get('student_failed_logins') or 0) + 1
            lock = now + timedelta(minutes=STUDENT_LOCK_MINUTES) if fails >= STUDENT_MAX_FAILED else None
            core.q("UPDATE students SET student_failed_logins=%s, student_locked_until=%s WHERE id=%s",
                   (0 if lock else fails, lock, c['id']), commit=True)
        return jsonify({'error': 'Wrong password. If you have not changed it yet, your temporary password is your 10-digit mobile number. Forgot it? Ask your institute to reset it.'}), 401
    if len(matches) > 1:
        # Same phone/email registered with more than one institute.
        return jsonify({'error': 'This phone/email is registered with more than one institute. Please enter the Institute Code.',
                        'need_client_code': True}), 409
    student = matches[0]

    token = str(uuid.uuid4())
    core.q("UPDATE students SET student_session_token=%s, student_failed_logins=0, student_locked_until=NULL WHERE id=%s",
           (token, student['id']), commit=True)

    for k in ('user_id', 'role', 'tenant_id', 'session_token', 'csrf_token', 'partner_id', 'is_partner', 'partner_session_token'):
        session.pop(k, None)
    session.permanent = True
    session['student_id'] = student['id']
    session['is_student'] = True
    session['student_session_token'] = token

    return jsonify({'success': True, 'student': student_public_payload(student)})


@student_bp.route('/api/student/logout', methods=['POST'])
def student_logout():
    sid = session.get('student_id')
    if sid:
        core.q("UPDATE students SET student_session_token=NULL WHERE id=%s", (sid,), commit=True)
    session.clear()
    return jsonify({'success': True})


# --------------------------------------------------------------------------
# Student-session routes
# --------------------------------------------------------------------------
@student_bp.route('/api/student/me', methods=['GET'])
@student_login_required
def student_me():
    s = g.student
    stages = core.q(
        "SELECT stage_order,stage_name,status,remarks,updated_at FROM student_phd_stages "
        "WHERE student_id=%s ORDER BY stage_order", (s['id'],))
    reports = core.q(
        "SELECT report_no,status,remarks,updated_at FROM student_progress_reports "
        "WHERE student_id=%s ORDER BY report_no", (s['id'],))
    payload = student_public_payload(s)
    payload['profile_complete'] = s.get('registration_stage') != 'Unregistered'
    payload['phd_progress'] = [core.serialize(x) for x in stages]
    payload['progress_reports'] = [core.serialize(x) for x in reports]
    payload['extension_status'] = s.get('extension_status') or 'Not Requested'
    payload['extension_remarks'] = s.get('extension_remarks')
    payload['extension_reason'] = s.get('extension_reason')
    payload['extension_duration_months'] = s.get('extension_duration_months')
    payload['extension_document_name'] = s.get('extension_document_name')
    payload['extension_document_url'] = (f"/api/student/extension-document/{s['id']}"
                                          if s.get('extension_document_path') else None)
    payload['must_change_password'] = bool(s.get('student_must_change_password'))
    # Assigned PhD guide (the Guide / University tab was always empty before).
    guide = None
    try:
        guide = core.q("""SELECT g.name, g.email, g.mobile AS phone, g.department, g.designation
                          FROM guide_students gs JOIN guides g ON g.id=gs.guide_id
                          WHERE gs.student_id=%s AND COALESCE(gs.role,'guide')='guide' ORDER BY gs.id DESC LIMIT 1""", (s['id'],), one=True)
    except Exception:
        try: core.get_db().rollback()
        except Exception: pass
    payload['guide'] = guide or {}
    # optional: documents still awaited from the university
    try:
        t = core.q("SELECT COALESCE(student_doc_pendency,FALSE) AS v FROM tenants WHERE id=%s", (s['tenant_id'],), one=True)
        kh = sys.modules.get('khata')
        if kh:
            pr = kh.compute_pendency(s['tenant_id'], [s['id']])
            row = pr[0] if pr else {}
            # documents the student must submit are always shown; university documents only if the institute allows it
            payload['doc_pendency'] = {'student': row.get('student') or [], 'student_required': row.get('student_required') or []}
            if t and t['v']:
                payload['doc_pendency'].update({'soft': row.get('soft') or [], 'hard': row.get('hard') or []})
    except Exception:
        try: core.get_db().rollback()
        except Exception: pass
    return jsonify(payload)


@student_bp.route('/api/student/complete-profile', methods=['POST'])
@student_login_required
def student_complete_profile():
    s = g.student
    d = request.json or {}
    required = ['father', 'dob', 'gender', 'address', 'course', 'university']
    missing = [r for r in required if not d.get(r)]
    if missing:
        return jsonify({'error': f"These fields are required: {', '.join(missing)}"}), 400
    aadhar_digits = re.sub(r'\D', '', str(d.get('aadhar') or ''))
    if aadhar_digits and core.q("""SELECT id FROM students WHERE tenant_id=%s AND id<>%s
                                    AND regexp_replace(COALESCE(aadhar,''),'\\D','','g')=%s LIMIT 1""",
                                 (s['tenant_id'], s['id'], aadhar_digits), one=True):
        return jsonify({'error': 'This Aadhaar number is already used in another registration'}), 400

    # Once staff have activated the admission, the academic/enrolment fields
    # belong to staff — the student can no longer overwrite them.
    locked = s.get('registration_stage') == 'Active'
    def val(field):
        return s.get(field) if locked else d.get(field)
    first_time = s.get('registration_stage') in (None, '', 'Unregistered', 'Registered')
    new_stage = 'Profile Completed' if first_time else s.get('registration_stage')  # never move backwards
    core.q("""
        UPDATE students SET father=%s, mother=%s, dob=%s, gender=%s, aadhar=%s, address=%s, state=%s,
               district=%s, pincode=%s, course=%s, subject=%s, university=%s, batch=%s, enroll_no=%s,
               roll_no=%s, remarks=%s, registration_stage=%s
        WHERE id=%s
    """, (d.get('father'), d.get('mother'), d.get('dob') or None, d.get('gender'), d.get('aadhar'),
          d.get('address'), d.get('state'), d.get('district'), d.get('pincode'), val('course'),
          d.get('subject') if not locked else s.get('subject'), val('university'), val('batch'),
          val('enroll_no'), val('roll_no'), d.get('remarks'), new_stage, s['id']), commit=True)
    if first_time:
        core.notify_tenant_admins(s['tenant_id'], 'Student profile completed',
                                   f"{s['name']} completed their profile. Please fill in the fee details.", 'info')
    return jsonify({'success': True, 'academic_locked': locked})


@student_bp.route('/api/student/change-password', methods=['POST'])
@student_login_required
def student_change_password():
    s = g.student
    d = request.json or {}
    old = (d.get('old_password') or '').strip()
    new = (d.get('new_password') or '').strip()
    if not core.verify_pw(s.get('student_password'), old):
        return jsonify({'error': 'Current password is incorrect'}), 400
    if len(new) < 6:
        return jsonify({'error': 'New password must be at least 6 characters'}), 400
    mobile_digits = re.sub(r'\D', '', s.get('mobile') or '')
    if new.isdigit() and mobile_digits and new[-10:] == mobile_digits[-10:]:
        return jsonify({'error': 'Do not use your phone number as the password. Choose a different one.'}), 400
    if new == old:
        return jsonify({'error': 'New password must be different from the current one'}), 400
    # Rotate the session token: every other device gets logged out, this one stays.
    token = str(uuid.uuid4())
    core.q("""UPDATE students SET student_password=%s, student_must_change_password=FALSE,
              student_session_token=%s WHERE id=%s""", (core.hash_pw(new), token, s['id']), commit=True)
    session['student_session_token'] = token
    return jsonify({'success': True, 'message': 'Password changed. You have been signed out on all other devices.'})


# --------------------------------------------------------------------------
# Student documents + notifications (the portal called these but they did
# not exist, so uploads 404'd and the tabs showed a fallback message)
# --------------------------------------------------------------------------
@student_bp.route('/api/student/documents', methods=['GET'])
@student_login_required
def student_documents():
    s = g.student
    rows = core.q("""SELECT id, doc_type, status, issue_date, file_path, file_name, created_at
                     FROM documents WHERE student_id=%s AND tenant_id=%s ORDER BY id DESC""",
                  (s['id'], s['tenant_id']))
    return jsonify([{
        'id': r['id'], 'type': r.get('doc_type'), 'name': r.get('doc_type'),
        'status': r.get('status'), 'issued_date': (r['issue_date'].isoformat() if r.get('issue_date') else None),
        'file_name': r.get('file_name'),
        'url': (f"/api/student/document-file/{r['id']}" if r.get('file_path') else None),
    } for r in rows])


@student_bp.route('/api/student/documents', methods=['POST'])
@student_login_required
def student_upload_document():
    s = g.student
    doc_type = (request.form.get('doc_type') or '').strip()
    file = request.files.get('file')
    if not doc_type or len(doc_type) > 80:
        return jsonify({'error': 'Document type is required'}), 400
    if not file or not file.filename:
        return jsonify({'error': 'Please choose a file'}), 400
    if not core.allowed_file(file.filename):
        return jsonify({'error': 'Only image, PDF or DOC files are allowed'}), 400
    file.seek(0, 2); size = file.tell(); file.seek(0)
    if size > core.MAX_UPLOAD_BYTES:
        return jsonify({'error': f'File size max {core.MAX_UPLOAD_BYTES // (1024*1024)} MB allowed'}), 400
    storage_error = core.check_storage_limit(s.get('tenant_id'), size)
    if storage_error:
        return jsonify({'error': storage_error}), 403
    ext = file.filename.rsplit('.', 1)[1].lower()
    # "doc_" prefix keeps app.py's rule that only Admins open document files
    # from /uploads; "s<id>" lets the tenant check find the owning student.
    filename = f"doc_s{s['id']}_{uuid.uuid4().hex[:10]}.{ext}"
    core.store_upload(file, filename, s.get('tenant_id'))
    row = core.q_ret("""INSERT INTO documents (tenant_id,student_id,student,doc_type,university,issue_date,status,
                                               delivered_to,file_path,file_name,uploaded_by)
                        VALUES (%s,%s,%s,%s,%s,CURRENT_DATE,'Uploaded by Student','',%s,%s,NULL) RETURNING id""",
                     (s['tenant_id'], s['id'], s.get('name'), doc_type, s.get('university'), filename, file.filename))
    core.notify_tenant_admins(s['tenant_id'], 'Student uploaded a document',
                               f"{s.get('name')} uploaded '{doc_type}'. Please verify.", 'info')
    return jsonify({'success': True, 'id': row['id'] if row else None}), 201


@student_bp.route('/api/student/document-file/<int:doc_id>')
def student_document_file(doc_id):
    doc = core.q("SELECT id,tenant_id,student_id,file_path FROM documents WHERE id=%s", (doc_id,), one=True)
    if not doc or not doc.get('file_path'):
        return jsonify({'error': 'Not found'}), 404
    is_owner_student = session.get('is_student') and doc.get('student_id') and session.get('student_id') == doc['student_id']
    is_staff = 'user_id' in session
    if not is_owner_student and not is_staff:
        return jsonify({'error': 'Login required'}), 401
    if is_staff and not is_owner_student and not core.is_super_admin():
        if doc.get('tenant_id') != core.current_tenant_id():
            return jsonify({'error': 'Access denied'}), 403
    return core.send_upload(doc['file_path'])


@student_bp.route('/api/student/notifications', methods=['GET'])
@student_login_required
def student_notifications():
    s = g.student
    rows = core.q("SELECT id,title,message,is_read,created_at FROM student_notifications WHERE student_id=%s ORDER BY id DESC LIMIT 50",
                  (s['id'],))
    out = [{'id': r['id'], 'title': r['title'], 'message': r.get('message'), 'read': bool(r.get('is_read')),
            'created_at': r['created_at'].strftime('%d %b %Y, %I:%M %p') if r.get('created_at') else ''} for r in rows]
    return jsonify(out)


@student_bp.route('/api/student/notifications/read-all', methods=['POST'])
@student_login_required
def student_notifications_read_all():
    core.q("UPDATE student_notifications SET is_read=TRUE WHERE student_id=%s", (g.student['id'],), commit=True)
    return jsonify({'success': True})


@student_bp.route('/api/student/photo', methods=['POST'])
@student_login_required
def student_upload_photo():
    """Student self-service profile photo upload. Mirrors app.py's staff-side
    /api/students/<sid>/photo route (same students.photo_path column and
    student_photos history table) so photos uploaded here also show up in
    the main admin console's student detail view."""
    s = g.student
    if 'photo' not in request.files:
        return jsonify({'error': 'No photo file uploaded'}), 400
    file = request.files['photo']
    if not file or not file.filename:
        return jsonify({'error': 'No photo file uploaded'}), 400
    if not core.allowed_file(file.filename):
        return jsonify({'error': 'Invalid file type — JPG/PNG/GIF/WEBP allowed'}), 400
    file.seek(0, 2); size = file.tell(); file.seek(0)
    if size > core.MAX_UPLOAD_BYTES:
        return jsonify({'error': f'File size max {core.MAX_UPLOAD_BYTES // (1024*1024)} MB allowed'}), 400
    storage_error = core.check_storage_limit(s.get('tenant_id'), size)
    if storage_error:
        return jsonify({'error': storage_error}), 403
    ext = file.filename.rsplit('.', 1)[1].lower()
    filename = f"student_{s['id']}_photo_{uuid.uuid4().hex[:8]}.{ext}"
    core.store_upload(file, filename, s.get('tenant_id'))
    core.q("UPDATE students SET photo_path=%s WHERE id=%s", (filename, s['id']), commit=True)
    core.q_ret("INSERT INTO student_photos (tenant_id,student_id,file_path,file_name,uploaded_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
               (s.get('tenant_id'), s['id'], filename, file.filename, None))
    core.log_action('Upload', 'Student Photo', s['id'], 'Self-uploaded via student portal')
    return jsonify({'success': True, 'filename': filename, 'url': f"/api/student/photo/{s['id']}"})


@student_bp.route('/api/student/request-extension', methods=['POST'])
@student_login_required
def student_request_extension():
    s = g.student
    current = s.get('extension_status') or 'Not Requested'
    if current == 'Requested':
        return jsonify({'error': 'An extension request is already pending approval.'}), 400
    if current == 'Approved':
        return jsonify({'error': 'The extension has already been approved.'}), 400

    # Accepts multipart/form-data (so a supporting document can be attached)
    # as well as plain JSON (so old callers without a file still work).
    if request.content_type and 'multipart/form-data' in request.content_type:
        d = request.form
    else:
        d = request.json or {}

    reason = (d.get('reason') or '').strip()
    duration_raw = str(d.get('duration_months') or '').strip()
    if not reason:
        return jsonify({'error': 'Please give a reason for the extension'}), 400
    try:
        duration_months = int(duration_raw)
    except (TypeError, ValueError):
        return jsonify({'error': 'Enter the number of months required'}), 400
    if duration_months < 1 or duration_months > 24:
        return jsonify({'error': 'Duration must be between 1 and 24 months'}), 400

    doc_path, doc_name = None, None
    file = request.files.get('document') if request.files else None
    if file and file.filename:
        file.seek(0, 2); size = file.tell(); file.seek(0)
        if size > core.MAX_UPLOAD_BYTES:
            return jsonify({'error': f'File size max {core.MAX_UPLOAD_BYTES // (1024*1024)} MB allowed'}), 400
        storage_error = core.check_storage_limit(s.get('tenant_id'), size)
        if storage_error:
            return jsonify({'error': storage_error}), 403
        if not core.allowed_file(file.filename):
            return jsonify({'error': 'Invalid file type — PDF/DOC/DOCX/image allowed'}), 400
        ext = file.filename.rsplit('.', 1)[1].lower()
        doc_name = file.filename
        doc_path = f"ext_{s['id']}_{uuid.uuid4().hex[:8]}.{ext}"
        core.store_upload(file, doc_path, s.get('tenant_id'))

    core.q("""UPDATE students SET extension_status='Requested', extension_remarks=NULL,
              extension_reason=%s, extension_duration_months=%s,
              extension_document_path=%s, extension_document_name=%s,
              extension_requested_at=NOW(), extension_decided_at=NULL WHERE id=%s""",
           (reason, duration_months, doc_path, doc_name, s['id']), commit=True)
    core.notify_tenant_admins(s['tenant_id'], 'Extension request',
                               f"{s['name']} requested a {duration_months}-month extension.",
                               'warning')
    core.log_action('Request', 'PhD Extension', s['id'], f'Requested ({duration_months}mo)')
    return jsonify({'success': True})


@student_bp.route('/api/student/extension-document/<int:sid>')
def get_extension_document(sid):
    student = core.q("SELECT id,tenant_id,extension_document_path FROM students WHERE id=%s", (sid,), one=True)
    if not student or not student.get('extension_document_path'):
        return jsonify({'error': 'Not found'}), 404

    is_owner_student = session.get('is_student') and session.get('student_id') == sid
    is_staff = 'user_id' in session
    if not is_owner_student and not is_staff:
        return jsonify({'error': 'Login required'}), 401
    if is_staff and not is_owner_student and not core.is_super_admin():
        tid = core.current_tenant_id()
        if tid and student.get('tenant_id') != tid:
            return jsonify({'error': 'Access denied'}), 403

    return core.send_upload(student['extension_document_path'])


@student_bp.route('/api/student/photo/<int:sid>')
def get_student_photo(sid):
    """Serves a student's profile photo to either the student themselves or
    staff of the same tenant. The generic /uploads/<filename> route in
    app.py requires a staff session (session['user_id']), so a student-only
    session can never load it — that was causing the uploaded photo to
    disappear again after logging back in (browser could show it once from
    the instant local preview, but never again from the real /uploads/ URL).
    This route mirrors get_extension_document()'s dual-auth check instead."""
    student = core.q("SELECT id,tenant_id,photo_path FROM students WHERE id=%s", (sid,), one=True)
    if not student or not student.get('photo_path'):
        return jsonify({'error': 'Not found'}), 404

    is_owner_student = session.get('is_student') and session.get('student_id') == sid
    is_staff = 'user_id' in session
    if not is_owner_student and not is_staff:
        return jsonify({'error': 'Login required'}), 401
    if is_staff and not is_owner_student and not core.is_super_admin():
        tid = core.current_tenant_id()
        if tid and student.get('tenant_id') != tid:
            return jsonify({'error': 'Access denied'}), 403

    return core.send_upload(student['photo_path'])


# --------------------------------------------------------------------------
# Staff-session routes (reuses app.py's existing login_required / permissions)
# --------------------------------------------------------------------------
@student_bp.route('/api/referred-students', methods=['GET'])
@core.login_required
def referred_students():
    tid = core.current_tenant_id()
    uid = session.get('user_id')
    base = "SELECT * FROM students WHERE tenant_id=%s AND self_registered=TRUE"
    params = [tid]
    if not core.is_admin():
        perms = core.get_user_perms(uid)
        clauses = []
        if perms.get('can_manage_associates'):
            clauses.append("referred_type='associate'")
        if perms.get('can_manage_references'):
            clauses.append("referred_type='reference'")
        if not clauses:
            return jsonify([])
        base += " AND (" + " OR ".join(clauses) + ")"
    base += " ORDER BY id DESC"
    rows = core.q(base, params)
    return jsonify([core.serialize(r) for r in rows])


@student_bp.route('/api/students/<int:sid>/phd-stages', methods=['GET'])
@core.login_required
def get_phd_stages(sid):
    tf, tp = core.tenant_filter('', include_super=True)
    student = core.q(f"SELECT * FROM students WHERE id=%s{tf}", (sid, *tp), one=True)
    if not student:
        return jsonify({'error': 'Not found'}), 404
    # Safety net: staff-created PhD students never had stages seeded.
    if not core.q("SELECT 1 FROM student_phd_stages WHERE student_id=%s LIMIT 1", (sid,), one=True):
        seed_phd_stages(sid, student.get('tenant_id'))
    rows = core.q("SELECT * FROM student_phd_stages WHERE student_id=%s ORDER BY stage_order", (sid,))
    return jsonify([core.serialize(r) for r in rows])


@student_bp.route('/api/students/<int:sid>/phd-stages/<int:stage_id>', methods=['PUT'])
@core.login_required
def update_phd_stage(sid, stage_id):
    tf, tp = core.tenant_filter('', include_super=True)
    student = core.q(f"SELECT * FROM students WHERE id=%s{tf}", (sid, *tp), one=True)
    if not student:
        return jsonify({'error': 'Not found'}), 404
    if not can_manage_fee(student, 'can_edit_student'):
        return jsonify({'error': 'Permission denied. Only an Admin or the referring associate/reference handler can update this.'}), 403
    d = request.json or {}
    status = d.get('status', 'Pending')
    if status not in ('Pending', 'In Progress', 'Completed'):
        return jsonify({'error': 'Invalid status'}), 400
    stage = core.q_ret("UPDATE student_phd_stages SET status=%s, remarks=%s, updated_by=%s, updated_at=NOW() "
                       "WHERE id=%s AND student_id=%s RETURNING stage_name", (status, d.get('remarks'), session.get('user_id'), stage_id, sid))
    if not stage:
        return jsonify({'error': 'Stage not found'}), 404
    core.log_action('Update', 'PHD Stage', sid, f"{stage['stage_name']}: {status}")
    if stage['stage_name'] == 'Viva-Voce' and status == 'Completed' and not student.get('viva_date'):
        # the guide's seat is free from the viva-voce; today is the best date we have when none was entered
        core.q("UPDATE students SET viva_date=CURRENT_DATE WHERE id=%s", (sid,), commit=True)
    notify_student(student, 'PhD progress update', f"{stage['stage_name']} is now '{status}'.")
    return jsonify({'success': True})


@student_bp.route('/api/students/<int:sid>/progress-reports', methods=['GET'])
@core.login_required
def get_progress_reports(sid):
    tf, tp = core.tenant_filter('', include_super=True)
    student = core.q(f"SELECT * FROM students WHERE id=%s{tf}", (sid, *tp), one=True)
    if not student:
        return jsonify({'error': 'Not found'}), 404
    seed_progress_reports(sid, student.get('tenant_id'))  # safety net for old students
    rows = core.q("SELECT * FROM student_progress_reports WHERE student_id=%s ORDER BY report_no", (sid,))
    return jsonify([core.serialize(r) for r in rows])


@student_bp.route('/api/students/<int:sid>/progress-reports/<int:report_id>', methods=['PUT'])
@core.login_required
def update_progress_report(sid, report_id):
    tf, tp = core.tenant_filter('', include_super=True)
    student = core.q(f"SELECT * FROM students WHERE id=%s{tf}", (sid, *tp), one=True)
    if not student:
        return jsonify({'error': 'Not found'}), 404
    if not can_manage_fee(student, 'can_edit_student'):
        return jsonify({'error': 'Permission denied. Only an Admin or the referring associate/reference handler can update this.'}), 403
    d = request.json or {}
    status = d.get('status', 'Pending')
    if status not in ('Pending', 'In Progress', 'Completed'):
        return jsonify({'error': 'Invalid status'}), 400
    rep = core.q_ret("UPDATE student_progress_reports SET status=%s, remarks=%s, updated_by=%s, updated_at=NOW() "
                     "WHERE id=%s AND student_id=%s RETURNING report_no", (status, d.get('remarks'), session.get('user_id'), report_id, sid))
    if not rep:
        return jsonify({'error': 'Report not found'}), 404
    core.log_action('Update', 'Progress Report', sid, f"Report {rep['report_no']}: {status}")
    notify_student(student, 'Progress report update', f"Progress Report {rep['report_no']} is now '{status}'.")
    return jsonify({'success': True})


@student_bp.route('/api/students/<int:sid>/extension', methods=['PUT'])
@core.login_required
def update_extension(sid):
    tf, tp = core.tenant_filter('', include_super=True)
    student = core.q(f"SELECT * FROM students WHERE id=%s{tf}", (sid, *tp), one=True)
    if not student:
        return jsonify({'error': 'Not found'}), 404
    if not core.is_admin():
        return jsonify({'error': 'Permission denied. Only an Admin can approve or reject extensions.'}), 403
    d = request.json or {}
    decision = d.get('status')
    if decision not in ('Approved', 'Rejected'):
        return jsonify({'error': "status must be 'Approved' or 'Rejected'"}), 400
    core.q("""UPDATE students SET extension_status=%s, extension_remarks=%s, extension_decided_at=NOW()
              WHERE id=%s""", (decision, d.get('remarks'), sid), commit=True)
    core.log_action('Decide', 'PhD Extension', sid, decision)
    months = student.get('extension_duration_months')
    notify_student(student, f"Extension request {decision.lower()}",
                   (f"Your {months}-month extension has been approved." if decision == 'Approved' and months
                    else f"Your extension request has been {decision.lower()}.")
                   + (f" Remarks: {d.get('remarks')}" if d.get('remarks') else ''))
    core.notify_tenant_admins(student.get('tenant_id'),
                               f"Extension {decision.lower()}",
                               f"{student.get('name')}'s extension request has been {decision.lower()}.", 'info')
    return jsonify({'success': True})


@student_bp.route('/api/students/<int:sid>/referral-fee', methods=['GET', 'POST'])
@core.login_required
def referral_fee(sid):
    tf, tp = core.tenant_filter('', include_super=True)
    student = core.q(f"SELECT * FROM students WHERE id=%s{tf}", (sid, *tp), one=True)
    if not student:
        return jsonify({'error': 'Not found'}), 404
    if not can_manage_fee(student):
        return jsonify({'error': 'Permission denied. Only an Admin or the referring associate/reference handler can access fees.'}), 403

    if request.method == 'GET':
        payments = core.q("SELECT * FROM fee_payments WHERE student_id=%s ORDER BY id DESC", (sid,))
        return jsonify({'student': core.serialize(student), 'payments': [core.serialize(p) for p in payments]})

    d = request.json or {}
    uid = session.get('user_id')
    tid = student.get('tenant_id')
    try:
        amount = float(d.get('amount') or 0)
        total_fee = None if d.get('total_fee') in (None, '') else float(d.get('total_fee'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Amount and Total Fee must be valid numbers'}), 400
    if amount < 0 or (total_fee is not None and total_fee < 0):
        return jsonify({'error': 'Amount cannot be negative'}), 400
    if amount == 0 and total_fee is None:
        return jsonify({'error': 'Enter a payment amount or a total fee'}), 400

    receipt_no = None
    if amount > 0:
        pay = core.q_ret("""INSERT INTO fee_payments (tenant_id,student_id,recorded_by,amount,fee_type,pay_mode,ref_no,pay_date,remarks,account_bucket)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,COALESCE(%s::date,CURRENT_DATE),%s,'student_receivable') RETURNING id""",
                         (tid, sid, uid, amount, d.get('fee_type') or 'Tuition Fee', d.get('pay_mode') or 'Cash',
                          d.get('ref_no'), d.get('pay_date') or None, d.get('remarks')))
        receipt_no = core.next_receipt_no(pay['id'], tid)
        core.q("UPDATE fee_payments SET receipt_no=%s WHERE id=%s", (receipt_no, pay['id']), commit=True)
        # Keep students.paid in sync — before, referral payments never showed up
        # in the dashboard, fee management or outstanding report.
        recalc_student_paid(sid)
    if total_fee is not None:
        core.q("UPDATE students SET total_fee=%s WHERE id=%s", (total_fee, sid), commit=True)
    if student.get('registration_stage') != 'Active':
        core.q("UPDATE students SET registration_stage='Active', status='Active' WHERE id=%s", (sid,), commit=True)
        notify_student(student, 'Admission active', 'Your admission is now active.')
    core.log_action('Add', 'Referral Fee', sid, f"{amount} {receipt_no or ''}".strip())
    return jsonify({'success': True, 'receipt_no': receipt_no})


@student_bp.route('/api/unassigned-students', methods=['GET'])
@core.login_required
@core.super_admin_required
def unassigned_students():
    rows = core.q("""SELECT s.*, t.name AS tenant_name FROM students s JOIN tenants t ON t.id=s.tenant_id
                      WHERE s.referred_type='unassigned' ORDER BY s.id DESC""")
    return jsonify([core.serialize(r) for r in rows])


@student_bp.route('/api/unassigned-students/<int:sid>/assign', methods=['POST'])
@core.login_required
@core.super_admin_required
def assign_unassigned(sid):
    d = request.json or {}
    rtype = d.get('referred_type')
    rid = d.get('referred_id')
    new_tenant_id = d.get('tenant_id')
    if rtype not in ('associate', 'reference') or not rid:
        return jsonify({'error': "referred_type ('associate'/'reference') and referred_id required"}), 400

    student = core.q("SELECT * FROM students WHERE id=%s", (sid,), one=True)
    if not student:
        return jsonify({'error': 'Not found'}), 404

    # A student registers under whichever tenant the registration form was
    # opened under — if it later turns out they actually belong to a
    # DIFFERENT institute/tenant, Super Admin can move them here too instead
    # of only being able to pick an associate/reference within the wrong
    # tenant.
    try:
        tid = int(new_tenant_id) if new_tenant_id else student['tenant_id']
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid tenant_id'}), 400

    table = 'associates' if rtype == 'associate' else 'references_'
    match = core.q(f"SELECT id FROM {table} WHERE id=%s AND tenant_id=%s AND parent_id IS NULL", (rid, tid), one=True)
    if not match:
        return jsonify({'error': f'The selected {rtype} does not belong to the chosen institute'}), 400

    tenant_changed = tid != student['tenant_id']
    core.q("UPDATE students SET referred_type=%s, referred_id=%s, tenant_id=%s WHERE id=%s",
           (rtype, rid, tid, sid), commit=True)
    if tenant_changed:
        # Keep the seeded PHD-stage / progress-report rows' tenant_id in sync
        # so tenant-scoped staff queries elsewhere in the app still find them.
        core.q("UPDATE student_phd_stages SET tenant_id=%s WHERE student_id=%s", (tid, sid), commit=True)
        core.q("UPDATE student_progress_reports SET tenant_id=%s WHERE student_id=%s", (tid, sid), commit=True)

    core.log_action('Assign', 'Unassigned Student', sid, f'{rtype}:{rid} tenant:{tid}')
    return jsonify({'success': True})


@student_bp.route('/api/unassigned-students/candidates', methods=['GET'])
@core.login_required
@core.super_admin_required
def unassigned_candidates():
    """Associates + References available for a given tenant, so the
    referrer-console can offer a proper dropdown instead of asking Super
    Admin to type a raw numeric ID."""
    tid = request.args.get('tenant_id')
    if not tid:
        return jsonify({'error': 'tenant_id required'}), 400
    associates = core.q("SELECT id,name,phone,email FROM associates WHERE tenant_id=%s AND parent_id IS NULL ORDER BY name", (tid,))
    references = core.q("SELECT id,name,phone,email FROM references_ WHERE tenant_id=%s AND parent_id IS NULL ORDER BY name", (tid,))
    return jsonify({
        'associates': [core.serialize(r) for r in associates],
        'references': [core.serialize(r) for r in references],
    })


# --------------------------------------------------------------------------
# Static pages
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------- staff: give a student a portal login
def _portal_student(sid):
    fs, fp = core.student_filter(session['user_id'])
    return core.q(f"SELECT id, name, mobile, email, tenant_id, student_password FROM students WHERE id=%s {fs}", [sid] + list(fp), one=True)


def auto_portal_login(sid):
    """Give a staff-added student a portal login straight away (temporary password = 10-digit mobile, must change)."""
    try:
        st = core.q("""SELECT s.id, s.mobile, s.student_password, s.status, COALESCE(t.auto_portal_login, TRUE) AS auto
                       FROM students s LEFT JOIN tenants t ON t.id=s.tenant_id WHERE s.id=%s""", (sid,), one=True)
        if not st or not st['auto'] or st.get('student_password'):
            return False
        mob = re.sub(r'\D', '', st.get('mobile') or '')[-10:]
        if len(mob) != 10:
            return False
        core.q("UPDATE students SET student_password=%s, student_must_change_password=TRUE WHERE id=%s", (core.hash_pw(mob), sid), commit=True)
        return True
    except Exception as ex:
        core.get_db().rollback(); print('auto portal login skipped:', ex); return False


@student_bp.route('/api/student-portal/settings', methods=['GET', 'PUT'])
@core.login_required
def student_portal_settings():
    tid = core.current_tenant_id()
    if request.method == 'PUT':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can change this.'}), 403
        d_ = request.json or {}
        if 'auto_portal_login' in d_:
            core.q("UPDATE tenants SET auto_portal_login=%s WHERE id=%s", (bool(d_.get('auto_portal_login')), tid), commit=True)
        if 'student_fees_default' in d_:
            core.q("UPDATE tenants SET student_fees_default=%s WHERE id=%s", (bool(d_.get('student_fees_default')), tid), commit=True)
    t = core.q("SELECT COALESCE(auto_portal_login, TRUE) AS auto, COALESCE(student_fees_default, FALSE) AS fees FROM tenants WHERE id=%s", (tid,), one=True) or {'auto': True, 'fees': False}
    c = core.q("""SELECT COUNT(*) FILTER (WHERE student_password IS NOT NULL) AS active,
                         COUNT(*) FILTER (WHERE student_password IS NULL AND LENGTH(regexp_replace(COALESCE(mobile,''),'\\D','','g'))>=10) AS pending,
                         COUNT(*) FILTER (WHERE student_password IS NULL AND LENGTH(regexp_replace(COALESCE(mobile,''),'\\D','','g'))<10) AS no_mobile
                  FROM students WHERE tenant_id=%s""", (tid,), one=True)
    return jsonify({'auto_portal_login': bool(t['auto']), 'student_fees_default': bool(t['fees']), 'active': c['active'], 'pending': c['pending'], 'no_mobile': c['no_mobile']})


@student_bp.route('/api/students/<int:sid>/portal-fees', methods=['GET', 'PUT'])
@core.login_required
def student_portal_fees(sid):
    """Show / hide the Fees section in one student's portal. show_fees: true, false or null (= institute setting)."""
    st = _portal_student(sid)
    if not st:
        return jsonify({'error': 'Student not found'}), 404
    if request.method == 'PUT':
        if not (core.is_admin() or core.get_user_perms(session['user_id']).get('can_edit_student')):
            return jsonify({'error': 'You do not have permission for this action.'}), 403
        v = (request.json or {}).get('show_fees')
        core.q("UPDATE students SET show_fees=%s WHERE id=%s", (None if v is None else bool(v), sid), commit=True)
    row = core.q("SELECT id, tenant_id, show_fees FROM students WHERE id=%s", (sid,), one=True)
    return jsonify({'show_fees': row['show_fees'], 'effective': fees_visible(row)})


@student_bp.route('/api/student-portal/activate-all', methods=['POST'])
@core.login_required
def student_portal_activate_all():
    if not core.is_admin():
        return jsonify({'error': 'Only an Admin can do this.'}), 403
    tid = core.current_tenant_id(); n = 0
    for r in core.q("SELECT id, mobile FROM students WHERE tenant_id=%s AND student_password IS NULL", (tid,)):
        mob = re.sub(r'\D', '', r.get('mobile') or '')[-10:]
        if len(mob) == 10:
            core.q("UPDATE students SET student_password=%s, student_must_change_password=TRUE WHERE id=%s", (core.hash_pw(mob), r['id']), commit=True); n += 1
    core.log_action('Edit', 'Student', None, f'Portal login activated for {n} students')
    return jsonify({'success': True, 'activated': n})


@student_bp.route('/api/students/<int:sid>/portal-access', methods=['GET', 'POST'])
@core.login_required
def staff_portal_access(sid):
    """GET: is the login active. POST: create / reset it with a temporary password the student must change."""
    st = _portal_student(sid)
    if not st:
        return jsonify({'error': 'Student not found'}), 404
    t = core.q("SELECT client_code, name FROM tenants WHERE id=%s", (st['tenant_id'],), one=True) or {}
    base = request.host_url.rstrip('/')
    link = base + '/student-portal' + (('?c=' + t['client_code']) if t.get('client_code') else '')
    login_id = (st.get('mobile') or '').strip() or (st.get('email') or '').strip()
    if request.method == 'GET':
        return jsonify({'active': bool(st.get('student_password')), 'login_id': login_id, 'link': link, 'client_code': t.get('client_code')})
    if not (core.get_user_perms(session['user_id']).get('can_edit_student') or core.is_admin()):
        return jsonify({'error': 'You do not have permission to change student logins.'}), 403
    if not login_id:
        return jsonify({'error': 'Add the student\'s mobile number or email first. It is used as the login ID.'}), 400
    pw = ((request.json or {}).get('password') or '').strip()
    if pw and len(pw) < 6:
        return jsonify({'error': 'Password must be at least 6 characters'}), 400
    if not pw:
        import secrets
        pw = ''.join(secrets.choice('ABCDEFGHJKMNPQRSTUVWXYZ23456789') for _ in range(4)) + str(secrets.randbelow(9000) + 1000)
    core.q("""UPDATE students SET student_password=%s, student_must_change_password=TRUE, student_failed_logins=0,
              student_locked_until=NULL, student_session_token=NULL WHERE id=%s""", (core.hash_pw(pw), sid), commit=True)
    core.log_action('Edit', 'Student', sid, 'Student portal login ' + ('reset' if st.get('student_password') else 'created'))
    return jsonify({'success': True, 'login_id': login_id, 'password': pw, 'link': link, 'client_code': t.get('client_code'), 'name': st['name']})


@student_bp.route('/student-portal')
def student_portal_page():
    return send_from_directory(core.app.static_folder, 'student_portal.html')


@student_bp.route('/referrer-console')
def referrer_console_page():
    return send_from_directory(core.app.static_folder, 'referrer_console.html')


with core.app.app_context():
    try:
        backfill_phd_tracking()
    except Exception as _ex:
        try: core.get_db().rollback()
        except Exception: pass
        print('phd backfill failed:', _ex)
