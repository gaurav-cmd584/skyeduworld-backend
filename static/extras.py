"""
extras.py — Phase 4 features for Sky Eduworld CRM.

Plugs into app.py as a Blueprint (registered next to student_portal):
  * UPI payment collection + verification queue (student submits UTR, staff approves)
  * Email (Gmail / any SMTP) — receipts, fee reminders, partner credentials
  * Fee reminders (manual + optional daily auto email) and click-to-WhatsApp logging
  * Editable message templates
  * Partner portal (associates / references) with referral link + QR
  * Database-backed upload storage (file_store) — survives Render redeploys
"""
import os, re, sys, uuid, json, secrets, smtplib, threading, html as htmlmod
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from flask import Blueprint, request, jsonify, session, g, send_from_directory, Response

core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    if _main is not None and hasattr(_main, 'q'):
        core = _main
    else:
        import app as core  # noqa: E402

q, q_ret, serialize = core.q, core.q_ret, core.serialize
extras_bp = Blueprint('extras', __name__)

PARTNER_MAX_FAILED = 5
PARTNER_LOCK_MINUTES = 15
EMAIL_RE = re.compile(r'^[^@\s<>"\']+@[^@\s<>"\']+\.[^@\s<>"\']+$')
UTR_RE = re.compile(r'^[A-Za-z0-9\-/]{6,30}$')


# --------------------------------------------------------------------------- schema
def ensure_schema():
    stmts = [
        """CREATE TABLE IF NOT EXISTS file_store (path TEXT PRIMARY KEY, tenant_id INTEGER, data BYTEA,
               mime TEXT, size INTEGER, created_at TIMESTAMP DEFAULT NOW())""",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS upi_id TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS upi_name TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS smtp_user TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS smtp_pass TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS smtp_from_name TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS auto_reminders BOOLEAN DEFAULT FALSE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS reminder_days INTEGER DEFAULT 3",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS last_auto_reminder DATE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS email_receipts BOOLEAN DEFAULT FALSE",
        "ALTER TABLE students ADD COLUMN IF NOT EXISTS partner_id INTEGER",
        """CREATE TABLE IF NOT EXISTS payment_requests (id SERIAL PRIMARY KEY, tenant_id INTEGER, student_id INTEGER REFERENCES students(id) ON DELETE CASCADE,
               amount NUMERIC(12,2) NOT NULL, utr TEXT, pay_date DATE, note TEXT, proof_path TEXT, proof_name TEXT,
               status TEXT DEFAULT 'Pending', remarks TEXT, payment_id INTEGER, decided_by INTEGER, decided_at TIMESTAMP,
               created_at TIMESTAMP DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_payreq_tenant_status ON payment_requests(tenant_id, status)",
        """CREATE TABLE IF NOT EXISTS partners (id SERIAL PRIMARY KEY, tenant_id INTEGER, kind TEXT NOT NULL, name TEXT NOT NULL,
               email TEXT NOT NULL, phone TEXT, ref_code TEXT UNIQUE NOT NULL, password TEXT, must_change_password BOOLEAN DEFAULT TRUE,
               partner_session_token TEXT, failed_logins INTEGER DEFAULT 0, locked_until TIMESTAMP, last_login TIMESTAMP,
               clicks INTEGER DEFAULT 0, is_active BOOLEAN DEFAULT TRUE, created_by INTEGER, created_at TIMESTAMP DEFAULT NOW())""",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_partners_tenant_email ON partners(tenant_id, LOWER(email))",
        "ALTER TABLE partners ADD COLUMN IF NOT EXISTS can_add_students BOOLEAN DEFAULT TRUE",
        "ALTER TABLE partners ADD COLUMN IF NOT EXISTS show_student_fees BOOLEAN DEFAULT FALSE",
        "ALTER TABLE partners ADD COLUMN IF NOT EXISTS portal_perms JSONB",
        """CREATE TABLE IF NOT EXISTS email_log (id SERIAL PRIMARY KEY, tenant_id INTEGER, to_email TEXT, subject TEXT, kind TEXT,
               status TEXT, error TEXT, created_by INTEGER, created_at TIMESTAMP DEFAULT NOW())""",
        """CREATE TABLE IF NOT EXISTS reminder_log (id SERIAL PRIMARY KEY, tenant_id INTEGER, student_id INTEGER, lead_id INTEGER,
               channel TEXT, kind TEXT, note TEXT, created_by INTEGER, created_at TIMESTAMP DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_reminder_student ON reminder_log(student_id, created_at)",
        """CREATE TABLE IF NOT EXISTS msg_templates (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, text TEXT NOT NULL,
               sort_order INTEGER DEFAULT 0)""",
    ]
    for sql in stmts:
        try:
            q(sql, commit=True)
        except Exception as ex:
            try: core.get_db().rollback()
            except Exception: pass
            print('extras migration skipped:', sql[:70], '->', str(ex)[:120])


with core.app.app_context():
    ensure_schema()


# --------------------------------------------------------------------------- helpers
def tid():
    return core.current_tenant_id()


def tenant_row(t=None):
    return q("SELECT * FROM tenants WHERE id=%s", (t or tid(),), one=True) or {}


def esc(v):
    return htmlmod.escape('' if v is None else str(v))


def money(v):
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        n = 0
    s = f"{abs(n):,.0f}"
    # Indian grouping: 12,34,567
    raw = f"{abs(int(round(n)))}"
    if len(raw) > 3:
        head, tail = raw[:-3], raw[-3:]
        head = re.sub(r'(\d)(?=(\d\d)+$)', r'\1,', head)
        s = head + ',' + tail
    else:
        s = raw
    return ('-' if n < 0 else '') + 'Rs. ' + s


def fmt_date(v):
    if not v:
        return ''
    try:
        d = v if isinstance(v, (date, datetime)) else datetime.strptime(str(v)[:10], '%Y-%m-%d')
        return d.strftime('%d %b %Y')
    except Exception:
        return str(v)[:10]


def need_perm(*perms):
    def deco(f):
        @wraps(f)
        def wrap(*a, **kw):
            if not core.has_any_perm(*perms):
                return jsonify({'error': 'You do not have permission for this action.'}), 403
            return f(*a, **kw)
        return wrap
    return deco


def admin_only(f):
    @wraps(f)
    def wrap(*a, **kw):
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can change these settings.'}), 403
        return f(*a, **kw)
    return wrap


def student_in_scope(sid):
    fs, fp = core.student_filter(session['user_id'])
    return q(f"SELECT * FROM students WHERE id=%s {fs}", [sid] + list(fp), one=True)


def wa_number(mobile):
    d = re.sub(r'\D', '', str(mobile or ''))
    if len(d) == 10:
        d = '91' + d
    elif len(d) == 11 and d.startswith('0'):
        d = '91' + d[1:]
    return d if len(d) >= 11 else ''


def public_base():
    return (os.environ.get('PUBLIC_BASE_URL') or request.host_url).rstrip('/')


# --------------------------------------------------------------------------- email
def smtp_config(t):
    user = (t.get('smtp_user') or os.environ.get('SMTP_USER') or '').strip()
    pw = (t.get('smtp_pass') or os.environ.get('SMTP_PASS') or '').strip()
    return {
        'host': os.environ.get('SMTP_HOST', 'smtp.gmail.com'),
        'port': int(os.environ.get('SMTP_PORT', '587')),
        'user': user, 'pass': pw,
        'from_name': (t.get('smtp_from_name') or t.get('name') or 'Sky Eduworld').strip(),
    }


def email_configured(t):
    c = smtp_config(t)
    return bool(c['user'] and c['pass'])


def send_email(tenant_id, to, subject, html_body, kind='general', attachments=None, user_id=None):
    """Returns (ok, error_text). Every attempt is written to email_log."""
    t = q("SELECT * FROM tenants WHERE id=%s", (tenant_id,), one=True) or {}
    c = smtp_config(t)
    err = None
    if not to or not EMAIL_RE.match(to.strip()):
        err = 'Invalid email address'
    elif not (c['user'] and c['pass']):
        err = 'Email is not set up. Add the sender Gmail and App Password in Settings > Payments & Email.'
    else:
        try:
            msg = EmailMessage()
            msg['Subject'] = subject
            msg['From'] = f"{c['from_name']} <{c['user']}>"
            msg['To'] = to.strip()
            plain = re.sub(r'<[^>]+>', ' ', html_body)
            msg.set_content(re.sub(r'\s+\n', '\n', htmlmod.unescape(plain)))
            msg.add_alternative(html_body, subtype='html')
            for (fname, data, mime) in (attachments or []):
                main, sub = (mime or 'application/octet-stream').split('/', 1)
                msg.add_attachment(data, maintype=main, subtype=sub, filename=fname)
            with smtplib.SMTP(c['host'], c['port'], timeout=20) as s:
                s.ehlo(); s.starttls(); s.login(c['user'], c['pass']); s.send_message(msg)
        except smtplib.SMTPAuthenticationError:
            err = 'Email login failed. For Gmail use a 16-character App Password, not your normal password.'
        except Exception as ex:
            err = 'Email could not be sent: ' + str(ex)[:200]
    try:
        q("INSERT INTO email_log (tenant_id,to_email,subject,kind,status,error,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s)",
          (tenant_id, to, subject[:200], kind, 'Failed' if err else 'Sent', err, user_id), commit=True)
    except Exception:
        try: core.get_db().rollback()
        except Exception: pass
    return (err is None), err


def email_shell(t, inner):
    logo = f'<img src="{esc(t.get("logo_url"))}" style="max-height:48px;margin-bottom:8px"><br>' if t.get('logo_url') else ''
    lh = esc(t.get('letterhead_text') or '').replace('\n', '<br>')
    return f"""<div style="font-family:Arial,Helvetica,sans-serif;max-width:640px;margin:0 auto;color:#0f172a">
      <div style="border-bottom:3px solid #1a6cf6;padding:16px 0 10px">{logo}<b style="font-size:18px">{esc(t.get('name'))}</b>
      <div style="font-size:12px;color:#64748b">{lh}</div></div>
      <div style="padding:18px 0;font-size:14px;line-height:1.6">{inner}</div>
      <div style="border-top:1px solid #e2e8f0;padding-top:10px;font-size:11px;color:#94a3b8">This is an automated message from {esc(t.get('name'))}.</div></div>"""


def receipt_html(t, pay, st):
    bal = float(st.get('total_fee') or 0) - float(st.get('paid') or 0)
    rows = [('Receipt No.', pay.get('receipt_no')), ('Date', fmt_date(pay.get('pay_date'))), ('Student', st.get('name')),
            ('Student ID', st.get('student_code')), ('Course', st.get('course')), ('University', st.get('university')),
            ('Fee Type', pay.get('fee_type')), ('Payment Mode', pay.get('pay_mode')), ('Reference / UTR', pay.get('ref_no')),
            ('Amount Received', money(pay.get('amount'))), ('Total Fee', money(st.get('total_fee'))),
            ('Total Paid', money(st.get('paid'))), ('Balance', money(bal))]
    trs = ''.join(f'<tr><td style="padding:6px 10px;border:1px solid #e2e8f0;color:#64748b;width:40%">{esc(k)}</td>'
                  f'<td style="padding:6px 10px;border:1px solid #e2e8f0;font-weight:600">{esc(v or "-")}</td></tr>' for k, v in rows)
    return email_shell(t, f"<p>Dear {esc(st.get('name'))},</p><p>We have received your payment. Your receipt details are below.</p>"
                          f"<table style='border-collapse:collapse;width:100%;font-size:13px'>{trs}</table>"
                          f"<p style='margin-top:14px'>Thank you.</p>")


# --------------------------------------------------------------------------- message templates
DEFAULT_TEMPLATES = [
    {'name': 'Fee Due', 'text': 'Dear {name}, this is a reminder that your fee of {amount} is due on {due_date}. Please make the payment at the earliest. UPI: {upi_id}. - {institute}'},
    {'name': 'Fee Overdue', 'text': 'Dear {name}, your fee of {amount} was due on {due_date} and is still pending. Kindly clear it at the earliest to avoid any delay in your admission process. - {institute}'},
    {'name': 'Payment Received', 'text': 'Dear {name}, we have received your payment of {amount} (Receipt {receipt_no}). Thank you. - {institute}'},
    {'name': 'Document Pending', 'text': 'Dear {name}, the following documents are pending for your admission: {documents}. Please submit them at the earliest. - {institute}'},
    {'name': 'Admission Confirmation', 'text': 'Dear {name}, congratulations! Your admission to {course} has been confirmed. - {institute}'},
    {'name': 'Follow-up', 'text': 'Dear {name}, thank you for your interest in {course}. Please let us know a convenient time to talk. - {institute}'},
]


@extras_bp.route('/api/message-templates', methods=['GET', 'PUT'])
@core.login_required
def message_templates():
    t = tid()
    if request.method == 'PUT':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can edit message templates.'}), 403
        rows = request.json if isinstance(request.json, list) else []
        clean = [(str(r.get('name') or '').strip()[:60], str(r.get('text') or '').strip()[:1000]) for r in rows]
        clean = [c for c in clean if c[0] and c[1]]
        q("DELETE FROM msg_templates WHERE tenant_id=%s", (t,), commit=True)
        for i, (n, x) in enumerate(clean):
            q("INSERT INTO msg_templates (tenant_id,name,text,sort_order) VALUES (%s,%s,%s,%s)", (t, n, x, i), commit=True)
        core.log_action('Edit', 'Settings', t, 'Message templates')
    rows = q("SELECT name, text FROM msg_templates WHERE tenant_id=%s ORDER BY sort_order, id", (t,))
    return jsonify(rows or DEFAULT_TEMPLATES)


# --------------------------------------------------------------------------- settings: payments & email
@extras_bp.route('/api/settings/payments-email', methods=['GET', 'PUT'])
@core.login_required
def payments_email_settings():
    t = tid()
    if request.method == 'PUT':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can change these settings.'}), 403
        d = request.json or {}
        upi = (d.get('upi_id') or '').strip()
        if upi and not re.match(r'^[A-Za-z0-9.\-_]{2,256}@[A-Za-z][A-Za-z0-9.\-]{1,63}$', upi):
            return jsonify({'error': 'Enter a valid UPI ID, for example name@okicici'}), 400
        smtp_user = (d.get('smtp_user') or '').strip()
        if smtp_user and not EMAIL_RE.match(smtp_user):
            return jsonify({'error': 'Enter a valid sender email address'}), 400
        try:
            days = max(0, min(30, int(d.get('reminder_days') or 3)))
        except (TypeError, ValueError):
            days = 3
        q("""UPDATE tenants SET upi_id=%s, upi_name=%s, smtp_user=%s, smtp_from_name=%s, auto_reminders=%s,
                 reminder_days=%s, email_receipts=%s WHERE id=%s""",
          (upi or None, (d.get('upi_name') or '').strip() or None, smtp_user or None, (d.get('smtp_from_name') or '').strip() or None,
           bool(d.get('auto_reminders')), days, bool(d.get('email_receipts')), t), commit=True)
        new_pass = re.sub(r'\s', '', str(d.get('smtp_pass') or ''))
        if new_pass:
            q("UPDATE tenants SET smtp_pass=%s WHERE id=%s", (new_pass, t), commit=True)
        if d.get('clear_smtp_pass'):
            q("UPDATE tenants SET smtp_pass=NULL WHERE id=%s", (t,), commit=True)
        core.log_action('Edit', 'Settings', t, 'Payments & Email settings')
    r = tenant_row(t)
    return jsonify({
        'upi_id': r.get('upi_id'), 'upi_name': r.get('upi_name') or r.get('name'),
        'smtp_user': r.get('smtp_user'), 'smtp_from_name': r.get('smtp_from_name'),
        'smtp_pass_set': bool(r.get('smtp_pass')), 'env_email': bool(os.environ.get('SMTP_USER') and os.environ.get('SMTP_PASS')),
        'email_ready': email_configured(r), 'auto_reminders': bool(r.get('auto_reminders')),
        'reminder_days': r.get('reminder_days') or 3, 'email_receipts': bool(r.get('email_receipts')),
        'institute': r.get('name'),
    })


@extras_bp.route('/api/settings/test-email', methods=['POST'])
@core.login_required
@admin_only
def test_email():
    to = ((request.json or {}).get('to') or '').strip()
    t = tenant_row()
    ok, err = send_email(t['id'], to, f"Test email from {t.get('name')}",
                         email_shell(t, '<p>Your email settings are working correctly.</p>'), 'test', user_id=session.get('user_id'))
    return (jsonify({'success': True}) if ok else (jsonify({'error': err}), 400))


@extras_bp.route('/api/email-log')
@core.login_required
@admin_only
def email_log():
    rows = q("SELECT id, to_email, subject, kind, status, error, created_at FROM email_log WHERE tenant_id=%s ORDER BY id DESC LIMIT 200", (tid(),))
    return jsonify([serialize(r) for r in rows])


# --------------------------------------------------------------------------- receipts by email
@extras_bp.route('/api/payments/<int:pid>/email-receipt', methods=['POST'])
@core.login_required
@need_perm('can_add_payment', 'can_view_payments')
def email_receipt(pid):
    pay = q("SELECT * FROM fee_payments WHERE id=%s", (pid,), one=True)
    if not pay:
        return jsonify({'error': 'Payment not found'}), 404
    st = student_in_scope(pay['student_id'])
    if not st:
        return jsonify({'error': 'Student not found or access denied'}), 404
    to = ((request.json or {}).get('to') or st.get('email') or '').strip()
    if not to:
        return jsonify({'error': 'This student has no email address. Add it to the student profile first.'}), 400
    t = tenant_row(st.get('tenant_id'))
    ok, err = send_email(t['id'], to, f"Fee Receipt {pay.get('receipt_no') or ''} - {t.get('name')}",
                         receipt_html(t, pay, st), 'receipt', user_id=session.get('user_id'))
    if not ok:
        return jsonify({'error': err}), 400
    core.log_action('Email', 'Payment', st['id'], f"Receipt {pay.get('receipt_no')} to {to}")
    return jsonify({'success': True, 'to': to})


def auto_email_receipt(payment_id):
    """Fire-and-forget receipt email when the tenant turned on 'email receipts automatically'."""
    try:
        pay = q("SELECT * FROM fee_payments WHERE id=%s", (payment_id,), one=True)
        st = q("SELECT * FROM students WHERE id=%s", (pay['student_id'],), one=True) if pay else None
        if not st or not st.get('email'):
            return
        t = tenant_row(st.get('tenant_id'))
        if not t.get('email_receipts') or not email_configured(t):
            return
        uid = session.get('user_id')

        def run():
            with core.app.app_context():
                send_email(t['id'], st['email'], f"Fee Receipt {pay.get('receipt_no') or ''} - {t.get('name')}",
                           receipt_html(t, pay, st), 'receipt', user_id=uid)
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        pass


@extras_bp.after_app_request
def _auto_receipt_hook(resp):
    # Staff added a payment -> send the receipt email automatically (if enabled).
    try:
        if (request.method == 'POST' and resp.status_code == 200 and request.path.endswith('/payments')
                and request.path.startswith('/api/students/') and resp.is_json):
            pid = (resp.get_json(silent=True) or {}).get('payment_id')
            if pid:
                auto_email_receipt(pid)
    except Exception:
        pass
    return resp


# --------------------------------------------------------------------------- UPI payment requests
def notify_student_safe(student, title, msg):
    try:
        sp = sys.modules.get('student_portal')
        if sp and hasattr(sp, 'notify_student'):
            sp.notify_student(student, title, msg)
    except Exception:
        pass


def student_session():
    sid = session.get('student_id')
    if not sid or not session.get('is_student'):
        return None
    st = q("SELECT * FROM students WHERE id=%s", (sid,), one=True)
    if not st or st.get('student_session_token') != session.get('student_session_token'):
        return None
    return st


@extras_bp.route('/api/student/pay-info')
def student_pay_info():
    st = student_session()
    if not st:
        return jsonify({'error': 'Student login required'}), 401
    sp_ = sys.modules.get('student_portal')
    if sp_ and not sp_.fees_visible(st):
        return jsonify({'error': 'Fee details are not available. Please contact your institute.', 'fees_hidden': True}), 403
    t = tenant_row(st.get('tenant_id'))
    reqs = q("SELECT id, amount, utr, pay_date, status, remarks, created_at FROM payment_requests WHERE student_id=%s ORDER BY id DESC LIMIT 20", (st['id'],))
    pays = q("SELECT receipt_no, amount, pay_date, pay_mode, fee_type FROM fee_payments WHERE student_id=%s AND COALESCE(cheque_status,'')<>'Bounced' ORDER BY pay_date DESC, id DESC LIMIT 50", (st['id'],))
    due = q("""SELECT fee_type, amount, due_date, status FROM fee_installments WHERE student_id=%s ORDER BY due_date NULLS LAST, id""", (st['id'],))
    return jsonify({
        'upi_id': t.get('upi_id'), 'upi_name': t.get('upi_name') or t.get('name'), 'institute': t.get('name'),
        'total_fee': float(st.get('total_fee') or 0), 'paid': float(st.get('paid') or 0),
        'balance': max(float(st.get('total_fee') or 0) - float(st.get('paid') or 0), 0),
        'student_code': st.get('student_code'),
        'requests': [serialize(r) for r in reqs], 'payments': [serialize(r) for r in pays], 'schedule': [serialize(r) for r in due],
    })


@extras_bp.route('/api/student/payment-requests', methods=['POST'])
def student_payment_request():
    st = student_session()
    if not st:
        return jsonify({'error': 'Student login required'}), 401
    sp_ = sys.modules.get('student_portal')
    if sp_ and not sp_.fees_visible(st):
        return jsonify({'error': 'Fee details are not available. Please contact your institute.', 'fees_hidden': True}), 403
    d = request.form if request.form else (request.json or {})
    amount = core.parse_amount(d.get('amount'))
    utr = re.sub(r'\s', '', str(d.get('utr') or ''))
    if not amount or amount <= 0:
        return jsonify({'error': 'Enter the amount you paid'}), 400
    if amount > 10000000:
        return jsonify({'error': 'Amount looks too large'}), 400
    if not UTR_RE.match(utr):
        return jsonify({'error': 'Enter the 12-digit UTR / transaction ID shown in your UPI app'}), 400
    dup = q("""SELECT 1 FROM payment_requests WHERE tenant_id=%s AND LOWER(utr)=LOWER(%s) AND status<>'Rejected'
               UNION SELECT 1 FROM fee_payments WHERE tenant_id=%s AND LOWER(TRIM(ref_no))=LOWER(%s)""",
            (st['tenant_id'], utr, st['tenant_id'], utr), one=True)
    if dup:
        return jsonify({'error': 'This UTR has already been submitted.'}), 409
    pending = q("SELECT COUNT(*) AS c FROM payment_requests WHERE student_id=%s AND status='Pending'", (st['id'],), one=True)['c']
    if pending >= 5:
        return jsonify({'error': 'You already have 5 payments waiting for verification. Please wait for them to be verified.'}), 429
    pay_date = core.parse_date_value(d.get('pay_date')) or date.today().isoformat()
    row = q_ret("""INSERT INTO payment_requests (tenant_id,student_id,amount,utr,pay_date,note) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                (st['tenant_id'], st['id'], amount, utr, pay_date, (d.get('note') or '').strip()[:300] or None))
    f = request.files.get('proof')
    if f and f.filename:
        if not core.allowed_file(f.filename):
            return jsonify({'error': 'Screenshot must be an image or PDF'}), 400
        f.seek(0, 2); size = f.tell(); f.seek(0)
        if size <= core.MAX_UPLOAD_BYTES:
            fname = f"pay_{row['id']}_{uuid.uuid4().hex[:8]}.{f.filename.rsplit('.', 1)[1].lower()}"
            core.store_upload(f, fname, st['tenant_id'])
            q("UPDATE payment_requests SET proof_path=%s, proof_name=%s WHERE id=%s", (fname, f.filename, row['id']), commit=True)
    core.notify_tenant_admins(st['tenant_id'], 'Payment to verify',
                              f"{st.get('name')} submitted a UPI payment of Rs. {amount:,.0f} (UTR {utr}).", 'warning')
    return jsonify({'success': True, 'id': row['id']}), 201


@extras_bp.route('/api/payment-requests')
@core.login_required
@need_perm('can_add_payment')
def list_payment_requests():
    status = request.args.get('status', 'Pending')
    fs, fp = core.student_filter(session['user_id'], 's')
    sql = f"""SELECT pr.*, s.name AS student_name, s.student_code, s.mobile, s.email, s.course, s.university,
                     s.total_fee, s.paid, u.full_name AS decided_by_name
              FROM payment_requests pr JOIN students s ON s.id=pr.student_id LEFT JOIN users u ON u.id=pr.decided_by
              WHERE 1=1 {fs}"""
    params = list(fp)
    if status in ('Pending', 'Approved', 'Rejected'):
        sql += " AND pr.status=%s"; params.append(status)
    sql += " ORDER BY pr.id DESC LIMIT 300"
    out = []
    for r in q(sql, params):
        sr = serialize(r)
        sr['proof_url'] = f"/uploads/{r['proof_path']}" if r.get('proof_path') else None
        out.append(sr)
    return jsonify(out)


@extras_bp.route('/api/payment-requests/count')
@core.login_required
def payment_requests_count():
    if not core.has_any_perm('can_add_payment'):
        return jsonify({'pending': 0})
    fs, fp = core.student_filter(session['user_id'], 's')
    r = q(f"SELECT COUNT(*) AS c FROM payment_requests pr JOIN students s ON s.id=pr.student_id WHERE pr.status='Pending' {fs}", list(fp), one=True)
    return jsonify({'pending': r['c'] if r else 0})


@extras_bp.route('/api/payment-requests/<int:rid>/approve', methods=['POST'])
@core.login_required
@need_perm('can_add_payment')
def approve_payment_request(rid):
    pr = q("SELECT * FROM payment_requests WHERE id=%s", (rid,), one=True)
    if not pr:
        return jsonify({'error': 'Request not found'}), 404
    st = student_in_scope(pr['student_id'])
    if not st:
        return jsonify({'error': 'Student not found or access denied'}), 404
    if pr['status'] != 'Pending':
        return jsonify({'error': f"This request is already {pr['status'].lower()}."}), 409
    d = request.json or {}
    amount = core.parse_amount(d.get('amount')) or float(pr['amount'])
    inst = d.get('installment_id') or None
    if inst and not q("SELECT id FROM fee_installments WHERE id=%s AND student_id=%s", (inst, st['id']), one=True):
        inst = None
    res = core.create_fee_payment(st, session['user_id'], amount, d.get('fee_type') or 'Tuition Fee', 'UPI', pr.get('utr'),
                                  core.parse_date_value(d.get('pay_date')) or pr.get('pay_date'), 'UPI payment verified' + (f" - {pr['note']}" if pr.get('note') else ''), inst)
    q("UPDATE payment_requests SET status='Approved', payment_id=%s, decided_by=%s, decided_at=NOW(), amount=%s WHERE id=%s",
      (res['payment_id'], session['user_id'], amount, rid), commit=True)
    notify_student_safe(st, 'Payment verified', f"Your payment of Rs. {amount:,.0f} has been verified. Receipt {res['receipt_no']}.")
    auto_email_receipt(res['payment_id'])
    return jsonify({'success': True, **res})


@extras_bp.route('/api/payment-requests/<int:rid>/reject', methods=['POST'])
@core.login_required
@need_perm('can_add_payment')
def reject_payment_request(rid):
    pr = q("SELECT * FROM payment_requests WHERE id=%s", (rid,), one=True)
    if not pr:
        return jsonify({'error': 'Request not found'}), 404
    st = student_in_scope(pr['student_id'])
    if not st:
        return jsonify({'error': 'Student not found or access denied'}), 404
    if pr['status'] != 'Pending':
        return jsonify({'error': f"This request is already {pr['status'].lower()}."}), 409
    reason = ((request.json or {}).get('remarks') or '').strip()
    if not reason:
        return jsonify({'error': 'Please give a reason for rejecting'}), 400
    q("UPDATE payment_requests SET status='Rejected', remarks=%s, decided_by=%s, decided_at=NOW() WHERE id=%s",
      (reason[:300], session['user_id'], rid), commit=True)
    core.log_action('Reject', 'Payment', st['id'], f"UPI {pr.get('utr')}: {reason}")
    notify_student_safe(st, 'Payment not verified', f"Your payment (UTR {pr.get('utr')}) could not be verified: {reason}")
    return jsonify({'success': True})


# --------------------------------------------------------------------------- reminders
def _fee_due_rows(days, student_ids=None, exact_day=None):
    """Students with a pending fee component due within `days` (or overdue) and a positive balance."""
    fs, fp = core.student_filter(session['user_id'], 's') if session.get('user_id') else ('', [])
    cutoff = (date.today() + timedelta(days=days)).isoformat()
    cond = "fi.due_date <= %s"
    params = [cutoff]
    if exact_day is not None:
        cond = "(fi.due_date = %s OR fi.due_date = CURRENT_DATE)"
        params = [exact_day]
    extra = ''
    if student_ids:
        extra = " AND s.id = ANY(%s)"
    sql = f"""SELECT s.id, s.name, s.student_code, s.mobile, s.email, s.course, s.university, s.tenant_id,
                     s.total_fee, s.paid, (COALESCE(s.total_fee,0)-COALESCE(s.paid,0)) AS balance,
                     MIN(fi.due_date) AS due_date, SUM(fi.amount) AS due_components,
                     (SELECT MAX(created_at) FROM reminder_log rl WHERE rl.student_id=s.id) AS last_reminded,
                     (SELECT channel FROM reminder_log rl WHERE rl.student_id=s.id ORDER BY id DESC LIMIT 1) AS last_channel
              FROM students s JOIN fee_installments fi ON fi.student_id=s.id AND COALESCE(fi.status,'Pending')<>'Paid' AND fi.due_date IS NOT NULL
              WHERE COALESCE(s.status,'Active') NOT IN ('Draft','Dropped','Cancelled') AND {cond}
                    AND COALESCE(s.total_fee,0)-COALESCE(s.paid,0) > 0 {fs} {extra}
              GROUP BY s.id ORDER BY MIN(fi.due_date), s.name"""
    params = params + list(fp) + ([list(student_ids)] if student_ids else [])
    out = []
    today = date.today()
    for r in q(sql, params):
        sr = serialize(r)
        due = min(float(r['balance'] or 0), float(r['due_components'] or 0)) or float(r['balance'] or 0)
        sr['due_amount'] = round(due, 2)
        dd = r['due_date']
        sr['days_overdue'] = (today - dd).days if dd and dd < today else 0
        sr['days_left'] = (dd - today).days if dd and dd >= today else 0
        sr['wa'] = wa_number(r.get('mobile'))
        out.append(sr)
    return out


def fill_template(text, vals):
    return re.sub(r'\{(\w+)\}', lambda m: str(vals.get(m.group(1), m.group(0))), text or '')


@extras_bp.route('/api/reminders/fees')
@core.login_required
@need_perm('can_view_payments', 'can_add_payment')
def reminders_fees():
    try:
        days = max(0, min(90, int(request.args.get('days', 7))))
    except ValueError:
        days = 7
    return jsonify(_fee_due_rows(days))


@extras_bp.route('/api/reminders/log', methods=['POST'])
@core.login_required
def reminders_log():
    d = request.json or {}
    sid, lid = d.get('student_id'), d.get('lead_id')
    if sid and not student_in_scope(int(sid)):
        return jsonify({'error': 'Student not found'}), 404
    if lid and not q("SELECT id FROM leads WHERE id=%s AND tenant_id=%s", (lid, tid()), one=True):
        return jsonify({'error': 'Lead not found'}), 404
    q("INSERT INTO reminder_log (tenant_id,student_id,lead_id,channel,kind,note,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s)",
      (tid(), sid, lid, (d.get('channel') or 'WhatsApp')[:20], (d.get('kind') or 'Fee Due')[:40], (d.get('note') or '')[:300], session['user_id']), commit=True)
    return jsonify({'success': True})


def _reminder_email(t, r, template_text):
    vals = {'name': r['name'], 'amount': money(r['due_amount']), 'due_date': fmt_date(r['due_date']),
            'institute': t.get('name'), 'course': r.get('course') or '', 'upi_id': t.get('upi_id') or '-'}
    body = esc(fill_template(template_text, vals)).replace('\n', '<br>')
    pay = ''
    if t.get('upi_id'):
        pay = (f"<p style='background:#f1f5f9;padding:10px 12px;border-radius:8px'>Pay by UPI to <b>{esc(t['upi_id'])}</b>"
               f" ({esc(t.get('upi_name') or t.get('name'))}). After paying, submit the UTR in the Student Portal so we can verify it.</p>")
    return email_shell(t, f"<p>{body}</p>{pay}")


def _template_text(t_id, name):
    r = q("SELECT text FROM msg_templates WHERE tenant_id=%s AND name=%s LIMIT 1", (t_id, name), one=True)
    if r:
        return r['text']
    return next((x['text'] for x in DEFAULT_TEMPLATES if x['name'] == name), DEFAULT_TEMPLATES[0]['text'])


@extras_bp.route('/api/reminders/email', methods=['POST'])
@core.login_required
@need_perm('can_add_payment')
def reminders_email():
    ids = [int(x) for x in ((request.json or {}).get('student_ids') or []) if str(x).isdigit()][:200]
    if not ids:
        return jsonify({'error': 'Select at least one student'}), 400
    t = tenant_row()
    if not email_configured(t):
        return jsonify({'error': 'Email is not set up. Go to Settings > Payments & Email.'}), 400
    rows = _fee_due_rows(3650, ids)
    sent, failed, no_email = 0, [], 0
    for r in rows:
        if not r.get('email'):
            no_email += 1; continue
        tpl = _template_text(t['id'], 'Fee Overdue' if r['days_overdue'] > 0 else 'Fee Due')
        ok, err = send_email(t['id'], r['email'], f"Fee reminder - {t.get('name')}", _reminder_email(t, r, tpl), 'reminder', user_id=session['user_id'])
        if ok:
            sent += 1
            q("INSERT INTO reminder_log (tenant_id,student_id,channel,kind,created_by) VALUES (%s,%s,'Email','Fee Due',%s)", (t['id'], r['id'], session['user_id']), commit=True)
        else:
            failed.append({'name': r['name'], 'error': err})
            if 'login failed' in (err or '') or 'not set up' in (err or ''):
                break
    return jsonify({'success': True, 'sent': sent, 'failed': failed, 'no_email': no_email})


def run_auto_reminders(tenant_id):
    """Daily: email students whose fee falls due in N days, or today. Runs once per tenant per day."""
    with core.app.app_context():
        try:
            t = q("SELECT * FROM tenants WHERE id=%s", (tenant_id,), one=True)
            if not t or not t.get('auto_reminders') or not email_configured(t):
                return
            target = (date.today() + timedelta(days=int(t.get('reminder_days') or 3))).isoformat()
            rows = q("""SELECT s.id, s.name, s.email, s.course, MIN(fi.due_date) AS due_date,
                               LEAST(COALESCE(s.total_fee,0)-COALESCE(s.paid,0), SUM(fi.amount)) AS due_amount
                        FROM students s JOIN fee_installments fi ON fi.student_id=s.id AND COALESCE(fi.status,'Pending')<>'Paid'
                        WHERE s.tenant_id=%s AND COALESCE(s.email,'')<>'' AND COALESCE(s.status,'Active') NOT IN ('Draft','Dropped','Cancelled')
                              AND (fi.due_date=%s OR fi.due_date=CURRENT_DATE)
                              AND COALESCE(s.total_fee,0)-COALESCE(s.paid,0) > 0
                              AND NOT EXISTS (SELECT 1 FROM reminder_log rl WHERE rl.student_id=s.id AND rl.channel='Email' AND rl.created_at::date=CURRENT_DATE)
                        GROUP BY s.id LIMIT 300""", (tenant_id, target))
            tpl = _template_text(tenant_id, 'Fee Due')
            for r in rows:
                r = dict(r); r['due_amount'] = float(r['due_amount'] or 0)
                ok, err = send_email(tenant_id, r['email'], f"Fee reminder - {t.get('name')}", _reminder_email(t, r, tpl), 'auto-reminder')
                if ok:
                    q("INSERT INTO reminder_log (tenant_id,student_id,channel,kind,note) VALUES (%s,%s,'Email','Fee Due','Automatic')", (tenant_id, r['id']), commit=True)
                elif 'login failed' in (err or ''):
                    break
        except Exception as ex:
            print('auto reminders failed:', ex)


@extras_bp.route('/api/reminders/auto-run', methods=['POST'])
@core.login_required
def reminders_auto_run():
    """Called by the dashboard. Starts today's automatic reminder emails once per day (no cron needed)."""
    t = tid()
    claimed = q("""UPDATE tenants SET last_auto_reminder=CURRENT_DATE WHERE id=%s AND auto_reminders=TRUE
                   AND (last_auto_reminder IS NULL OR last_auto_reminder < CURRENT_DATE)""", (t,), commit=True)
    if claimed:
        threading.Thread(target=run_auto_reminders, args=(t,), daemon=True).start()
    return jsonify({'started': bool(claimed)})


# --------------------------------------------------------------------------- partners (associates / references) + referral links
def _gen_code():
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    for _ in range(20):
        c = ''.join(secrets.choice(alphabet) for _ in range(7))
        if not q("SELECT 1 FROM partners WHERE ref_code=%s", (c,), one=True):
            return c
    return uuid.uuid4().hex[:10].upper()


def _mobile_password(phone):
    """Default partner password = their 10-digit mobile number."""
    digits = re.sub(r'\D', '', phone or '')
    return digits[-10:] if len(digits) >= 10 else None


def _temp_password():
    alphabet = 'abcdefghjkmnpqrstuvwxyz23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(8))


def _partner_perm(kind):
    return 'can_manage_associates' if kind == 'associate' else 'can_manage_references'


def _partner_table(kind):
    return 'associates' if kind == 'associate' else 'references_'


def referral_link(p, t=None):
    t = t or tenant_row(p['tenant_id'])
    code = t.get('client_code')
    return f"{public_base()}/student-portal?ref={p['ref_code']}" + (f"&c={code}" if code else '')


def _partner_party(p):
    """The Party Khata record of this partner (same name or email), or None."""
    kind = 'Mediator' if p['kind'] == 'associate' else 'Provider'
    try:
        return q("""SELECT * FROM parties WHERE tenant_id=%s AND kind=%s AND (LOWER(name)=LOWER(%s)
                    OR (COALESCE(email,'')<>'' AND LOWER(email)=LOWER(COALESCE(%s,'')))) ORDER BY (LOWER(name)=LOWER(%s)) DESC, id LIMIT 1""",
                 (p['tenant_id'], kind, p['name'], p.get('email'), p['name']), one=True)
    except Exception:
        core.get_db().rollback()
        return None


def _partner_commission(p):
    """Commission records of the partner: linked to their Party Khata, or with the same email / name."""
    table = _partner_table(p['kind'])
    party = _partner_party(p)
    rows = q(f"""SELECT id, student, student_id, amount, paid_amount, status, pay_date, created_at, {'work_done' if p['kind']=='associate' else 'university'} AS detail
                 FROM {table} WHERE tenant_id=%s AND parent_id IS NULL
                 AND (party_id=%s OR LOWER(COALESCE(email,''))=LOWER(%s) OR LOWER(TRIM(name))=LOWER(TRIM(%s)))
                 ORDER BY COALESCE(pay_date, created_at::date) DESC NULLS LAST, id DESC""",
             (p['tenant_id'], party['id'] if party else -1, p['email'], p['name']))
    ids = [r['id'] for r in rows]
    parts = q(f"SELECT parent_id, paid_amount AS amount, pay_date, pay_mode, notes AS remarks FROM {table} WHERE parent_id = ANY(%s) ORDER BY pay_date DESC NULLS LAST", (ids,)) if ids else []
    return rows, parts


def _partner_students(p, comm_rows):
    """Every student of the partner: referred / submitted by them, or with a commission entry for them."""
    sids = [r['student_id'] for r in comm_rows if r.get('student_id')]
    names = [(r['student'] or '').strip().lower() for r in comm_rows if not r.get('student_id') and r.get('student')]
    return q("""SELECT s.id, s.name, s.course, s.university, s.status, s.registration_stage, s.created_at, s.adm_date,
                       COALESCE(s.total_fee,0) AS total_fee, COALESCE(s.paid,0) AS paid, s.research_topic, s.photo_path
                FROM students s WHERE s.tenant_id=%s AND (s.partner_id=%s
                      OR (s.referred_type=%s AND LOWER(COALESCE(s.ref_email,''))=LOWER(%s))
                      OR s.id = ANY(%s) OR LOWER(TRIM(s.name)) = ANY(%s))
                ORDER BY s.id DESC""", (p['tenant_id'], p['id'], p['kind'], p['email'], sids or [0], names or ['']))


@extras_bp.route('/api/partners', methods=['GET', 'POST'])
@core.login_required
def partners_list():
    t = tid()
    if request.method == 'POST':
        d = request.json or {}
        kind = d.get('kind') if d.get('kind') in ('associate', 'reference') else None
        if not kind:
            return jsonify({'error': 'Choose Associate or Reference'}), 400
        if not core.has_any_perm(_partner_perm(kind)):
            return jsonify({'error': 'You do not have permission for this action.'}), 403
        name = (d.get('name') or '').strip()
        email = (d.get('email') or '').strip().lower()
        if not name:
            return jsonify({'error': 'Name is required'}), 400
        if not EMAIL_RE.match(email):
            return jsonify({'error': 'A valid email is required (it is the login ID)'}), 400
        if q("SELECT 1 FROM partners WHERE tenant_id=%s AND LOWER(email)=%s", (t, email), one=True):
            return jsonify({'error': 'A partner login with this email already exists'}), 409
        phone = (d.get('phone') or '').strip()
        pw = _mobile_password(phone) or _temp_password()
        p = q_ret("""INSERT INTO partners (tenant_id,kind,name,email,phone,ref_code,password,created_by)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                  (t, kind, name[:120], email, (d.get('phone') or '').strip()[:20] or None, _gen_code(), core.hash_pw(pw), session['user_id']))
        # keep the commission ledger's email in step so the partner sees their entries
        q(f"UPDATE {_partner_table(kind)} SET email=%s WHERE tenant_id=%s AND LOWER(name)=LOWER(%s) AND COALESCE(email,'')=''", (email, t, name), commit=True)
        if d.get('can_add_students') is False:
            q("UPDATE partners SET can_add_students=FALSE WHERE id=%s", (p['id'],), commit=True)
        if d.get('show_student_fees'):
            q("UPDATE partners SET show_student_fees=TRUE WHERE id=%s", (p['id'],), commit=True)
        core.log_action('Add', 'Partner', p['id'], f"{kind} {name}")
        emailed = None
        if d.get('send_email'):
            emailed = _send_partner_credentials(p, pw)
        return jsonify({'success': True, 'partner': _partner_out(p), 'password': pw, 'emailed': emailed}), 201
    allowed = [k for k in ('associate', 'reference') if core.has_any_perm('can_view_associates' if k == 'associate' else 'can_view_references', _partner_perm(k))]
    if not allowed:
        return jsonify([])
    rows = q("SELECT p.* FROM partners p WHERE p.tenant_id=%s AND p.kind = ANY(%s) ORDER BY p.name", (t, allowed))
    for r in rows:  # same student list the partner sees in the portal
        try:
            r['students'] = len(_partner_students(r, _partner_commission(r)[0]))
        except Exception:
            core.get_db().rollback(); r['students'] = 0
    trow = tenant_row(t)
    return jsonify([_partner_out(r, trow) for r in rows])


def _partner_out(p, t=None):
    out = serialize(p)
    out['link'] = referral_link(p, t)
    return out


def _send_partner_credentials(p, pw):
    t = tenant_row(p['tenant_id'])
    inner = (f"<p>Dear {esc(p['name'])},</p><p>Your partner account with {esc(t.get('name'))} is ready.</p>"
             f"<table style='font-size:14px'><tr><td style='padding:4px 12px 4px 0;color:#64748b'>Portal</td><td><a href='{esc(public_base())}/partner'>{esc(public_base())}/partner</a></td></tr>"
             f"<tr><td style='padding:4px 12px 4px 0;color:#64748b'>Login email</td><td><b>{esc(p['email'])}</b></td></tr>"
             f"<tr><td style='padding:4px 12px 4px 0;color:#64748b'>Password</td><td><b>{esc(pw)}</b></td></tr>"
             + (f"<tr><td style='padding:4px 12px 4px 0;color:#64748b'>Institute code</td><td><b>{esc(t.get('client_code'))}</b></td></tr>" if t.get('client_code') else '')
             + f"</table><p>Your referral link:<br><a href='{esc(referral_link(p, t))}'>{esc(referral_link(p, t))}</a></p>"
             f"<p>Your password is your mobile number. Please change it after the first login.</p>")
    ok, err = send_email(t['id'], p['email'], f"Your partner account - {t.get('name')}", email_shell(t, inner), 'partner', user_id=session.get('user_id'))
    return {'ok': ok, 'error': err}


@extras_bp.route('/api/partners/<int:pid>', methods=['PUT', 'DELETE'])
@core.login_required
def partner_item(pid):
    p = q("SELECT * FROM partners WHERE id=%s AND tenant_id=%s", (pid, tid()), one=True)
    if not p:
        return jsonify({'error': 'Partner not found'}), 404
    if not core.has_any_perm(_partner_perm(p['kind'])):
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    if request.method == 'DELETE':
        q("UPDATE students SET partner_id=NULL WHERE partner_id=%s", (pid,), commit=True)
        q("DELETE FROM partners WHERE id=%s", (pid,), commit=True)
        core.log_action('Delete', 'Partner', pid, p['name'])
        return jsonify({'success': True})
    d = request.json or {}
    email = (d.get('email') or p['email']).strip().lower()
    if not EMAIL_RE.match(email):
        return jsonify({'error': 'Enter a valid email'}), 400
    if email != p['email'].lower() and q("SELECT 1 FROM partners WHERE tenant_id=%s AND LOWER(email)=%s AND id<>%s", (p['tenant_id'], email, pid), one=True):
        return jsonify({'error': 'Another partner already uses this email'}), 409
    q("UPDATE partners SET name=%s, email=%s, phone=%s, is_active=%s WHERE id=%s",
      ((d.get('name') or p['name']).strip()[:120], email, (d.get('phone') or '').strip()[:20] or None,
       bool(d.get('is_active', True)), pid), commit=True)
    upd = {}
    if 'can_add_students' in d:
        upd['add_students'] = bool(d.get('can_add_students'))
    if 'show_student_fees' in d:
        upd['show_fees'] = bool(d.get('show_student_fees'))
    if upd:
        _save_partner_perms(pid, upd)
    if not d.get('is_active', True):
        q("UPDATE partners SET partner_session_token=NULL WHERE id=%s", (pid,), commit=True)
    new = q("SELECT * FROM partners WHERE id=%s", (pid,), one=True)
    core.log_action('Edit', 'Partner', pid, p['name'], core.diff_rows(p, new, ['name', 'email', 'phone', 'is_active']))
    return jsonify({'success': True, 'partner': _partner_out(new)})


@extras_bp.route('/api/partners/<int:pid>/reset-password', methods=['POST'])
@core.login_required
def partner_reset_password(pid):
    p = q("SELECT * FROM partners WHERE id=%s AND tenant_id=%s", (pid, tid()), one=True)
    if not p:
        return jsonify({'error': 'Partner not found'}), 404
    if not core.has_any_perm(_partner_perm(p['kind'])):
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    pw = _mobile_password(p.get('phone')) or _temp_password()
    q("UPDATE partners SET password=%s, must_change_password=TRUE, partner_session_token=NULL, failed_logins=0, locked_until=NULL WHERE id=%s",
      (core.hash_pw(pw), pid), commit=True)
    core.log_action('Reset Password', 'Partner', pid, p['name'])
    emailed = _send_partner_credentials(p, pw) if (request.json or {}).get('send_email') else None
    return jsonify({'success': True, 'password': pw, 'emailed': emailed})


@extras_bp.route('/api/partners/<int:pid>/statement')
@core.login_required
def partner_statement_admin(pid):
    p = q("SELECT * FROM partners WHERE id=%s AND tenant_id=%s", (pid, tid()), one=True)
    if not p:
        return jsonify({'error': 'Partner not found'}), 404
    rows, parts = _partner_commission(p)
    studs = _partner_students(p, rows)
    return jsonify({'partner': _partner_out(p), 'commission': [serialize(r) for r in rows],
                    'payouts': [serialize(r) for r in parts], 'students': [serialize(r) for r in studs]})


@extras_bp.route('/api/public/ref/<code>')
def public_ref(code):
    p = q("SELECT p.id, p.name, p.kind, p.tenant_id, p.is_active, t.name AS institute, t.client_code FROM partners p JOIN tenants t ON t.id=p.tenant_id WHERE p.ref_code=%s",
          (str(code).upper()[:20],), one=True)
    if not p or not p.get('is_active'):
        return jsonify({'error': 'This referral link is not valid'}), 404
    if request.args.get('hit') == '1':
        q("UPDATE partners SET clicks=COALESCE(clicks,0)+1 WHERE id=%s", (p['id'],), commit=True)
    return jsonify({'name': p['name'], 'institute': p['institute'], 'client_code': p['client_code'], 'kind': p['kind']})


def resolve_ref_code(code):
    """Used by student self-registration: ref_code -> (tenant_id, partner row)."""
    if not code:
        return None
    return q("SELECT * FROM partners WHERE ref_code=%s AND is_active=TRUE", (str(code).strip().upper()[:20],), one=True)


# ----- partner portal session
def partner_required(f):
    @wraps(f)
    def wrap(*a, **kw):
        pid = session.get('partner_id')
        if not pid or not session.get('is_partner'):
            return jsonify({'error': 'Please log in'}), 401
        p = q("SELECT * FROM partners WHERE id=%s", (pid,), one=True)
        if not p or not p.get('is_active') or p.get('partner_session_token') != session.get('partner_session_token'):
            for k in ('partner_id', 'is_partner', 'partner_session_token'):
                session.pop(k, None)
            return jsonify({'error': 'Your session has expired. Please log in again.'}), 401
        g.partner = p
        return f(*a, **kw)
    return wrap


@extras_bp.route('/api/partner/login', methods=['POST'])
def partner_login():
    d = request.json or {}
    ip = request.remote_addr or 'unknown'
    if core._ip_rate_limited(ip):
        return jsonify({'error': 'Too many attempts. Please wait a minute and try again.'}), 429
    email = (d.get('email') or '').strip().lower()
    pw = d.get('password') or ''
    code = (d.get('client_code') or '').strip()
    if not email or not pw:
        return jsonify({'error': 'Enter your email or mobile number and password'}), 400
    if '@' in email:
        rows = q("SELECT p.*, t.client_code, t.status AS tenant_status FROM partners p JOIN tenants t ON t.id=p.tenant_id WHERE LOWER(p.email)=%s", (email,))
    else:
        mob = re.sub(r'\D', '', email)[-10:]
        rows = q("""SELECT p.*, t.client_code, t.status AS tenant_status FROM partners p JOIN tenants t ON t.id=p.tenant_id
                   WHERE RIGHT(REGEXP_REPLACE(COALESCE(p.phone,''), '\\D', '', 'g'), 10)=%s""", (mob,)) if len(mob) == 10 else []
    if code:
        rows = [r for r in rows if (r.get('client_code') or '').lower() == code.lower()]
    if len(rows) > 1:
        return jsonify({'error': 'This login is registered with more than one institute. Enter your institute code.', 'need_client_code': True}), 409
    p = rows[0] if rows else None
    if not p:
        return jsonify({'error': 'Incorrect email or password'}), 401
    if p.get('locked_until') and p['locked_until'] > datetime.now():
        return jsonify({'error': 'Too many wrong attempts. Try again after 15 minutes.'}), 423
    if not core.verify_pw(p.get('password'), pw):
        fails = (p.get('failed_logins') or 0) + 1
        lock = datetime.now() + timedelta(minutes=PARTNER_LOCK_MINUTES) if fails >= PARTNER_MAX_FAILED else None
        q("UPDATE partners SET failed_logins=%s, locked_until=%s WHERE id=%s", (0 if lock else fails, lock, p['id']), commit=True)
        return jsonify({'error': 'Incorrect email or password'}), 401
    if not p.get('is_active'):
        return jsonify({'error': 'Your account is disabled. Please contact the institute.'}), 403
    token = secrets.token_hex(24)
    q("UPDATE partners SET partner_session_token=%s, failed_logins=0, locked_until=NULL, last_login=NOW() WHERE id=%s", (token, p['id']), commit=True)
    for k in ('user_id', 'role', 'tenant_id', 'session_token', 'csrf_token', 'username', 'student_id', 'is_student', 'student_session_token'):
        session.pop(k, None)
    session.permanent = True
    session['partner_id'] = p['id']; session['is_partner'] = True; session['partner_session_token'] = token
    return jsonify({'success': True, 'must_change_password': bool(p.get('must_change_password'))})


@extras_bp.route('/api/partner/logout', methods=['POST'])
def partner_logout():
    pid = session.get('partner_id')
    if pid:
        q("UPDATE partners SET partner_session_token=NULL WHERE id=%s", (pid,), commit=True)
    for k in ('partner_id', 'is_partner', 'partner_session_token'):
        session.pop(k, None)
    return jsonify({'success': True})


@extras_bp.route('/api/partner/me')
@partner_required
def partner_me():
    p = g.partner
    t = tenant_row(p['tenant_id'])
    perms = partner_perms(p)
    rows, parts = _partner_commission(p)
    studs = _partner_students(p, rows)
    show_fees = perms['show_fees'] and perms['view_students']
    decided = sum(float(r['amount'] or 0) for r in rows)
    paid = sum(float(r['paid_amount'] or 0) for r in rows)
    out_studs = []
    for s in studs:
        x = serialize(s)
        fee, fpaid = float(s.get('total_fee') or 0), float(s.get('paid') or 0)
        x.pop('total_fee', None); x.pop('paid', None)
        if show_fees:
            x.update({'total_fee': fee, 'fee_paid': fpaid, 'fee_pending': max(fee - fpaid, 0)})
        has_photo = bool(x.pop('photo_path', None))
        if perms['view_photos'] and has_photo:
            x['photo_url'] = f"/api/partner/students/{s['id']}/photo"
        topic = x.pop('research_topic', None)
        x['is_phd'] = core.is_phd_course(x.get('course'))
        if perms['view_phd_topics'] and x['is_phd']:
            x['research_topic'] = topic
        out_studs.append(x)
    stats = {'students': len(studs), 'admitted': sum(1 for s in studs if (s.get('status') or '') not in ('Draft', '')),
             'awaiting': sum(1 for s in studs if (s.get('status') or '') == 'Draft')}
    if perms['view_earnings']:
        stats.update({'decided': decided, 'paid': paid, 'pending': max(decided - paid, 0)})
    if show_fees:
        stats['fee_pending'] = sum(x['fee_pending'] for x in out_studs)
    return jsonify({
        'name': p['name'], 'email': p['email'], 'phone': p['phone'], 'kind': p['kind'], 'ref_code': p['ref_code'],
        'link': referral_link(p, t) if perms['referral_link'] else None, 'clicks': p.get('clicks') or 0, 'must_change_password': False,
        'institute': t.get('name'), 'logo_url': t.get('logo_url'), 'show_fees': show_fees, 'perms': perms,
        'stats': stats, 'students': out_studs if perms['view_students'] else [],
        'commission': [serialize(r) for r in rows] if perms['view_earnings'] else [],
        'payouts': [serialize(r) for r in parts] if perms['view_payments'] else [],
        'khata': _safe_khata(p) if perms['view_statement'] else None,
    })


@extras_bp.route('/api/partners/access', methods=['GET', 'POST'])
@core.login_required
def partners_access():
    """Portal access matrix. POST {ids:[...], perms:{key:bool}} sets the same access for many partners at once."""
    t = tid()
    allowed = [k for k in ('associate', 'reference') if core.has_any_perm(_partner_perm(k))]
    if request.method == 'POST':
        d = request.json or {}
        ids = [int(i) for i in (d.get('ids') or []) if str(i).isdigit()]
        perms = {k: bool(v) for k, v in (d.get('perms') or {}).items() if k in dict((x[0], 1) for x in PARTNER_PERMS)}
        if not ids or not perms:
            return jsonify({'error': 'Choose partners and access to change'}), 400
        ok = q("SELECT id FROM partners WHERE tenant_id=%s AND kind = ANY(%s) AND id = ANY(%s)", (t, allowed, ids))
        if len(ok) != len(set(ids)):
            return jsonify({'error': 'Not found or access denied'}), 404
        for r in ok:
            _save_partner_perms(r['id'], perms)
        core.log_action('Edit', 'Partner Access', None, f"{len(ok)} partner(s): " + ', '.join(f"{k}={'on' if v else 'off'}" for k, v in perms.items()))
        return jsonify({'success': True, 'updated': len(ok)})
    if not allowed:
        return jsonify({'perms': [], 'partners': []})
    rows = q("SELECT * FROM partners WHERE tenant_id=%s AND kind = ANY(%s) ORDER BY name", (t, [k for k in ('associate', 'reference') if core.has_any_perm('can_view_associates' if k == 'associate' else 'can_view_references', _partner_perm(k))]))
    return jsonify({'perms': [{'key': k, 'label': l} for k, l, _ in PARTNER_PERMS],
                    'partners': [{'id': r['id'], 'name': r['name'], 'kind': r['kind'], 'phone': r['phone'], 'is_active': r['is_active'],
                                  'perms': partner_perms(r)} for r in rows]})


def _safe_khata(p):
    kh = sys.modules.get('khata')
    if not kh:
        return None
    try:
        return serialize_deep(kh.partner_khata(p))
    except Exception as ex:
        core.get_db().rollback()
        print('partner khata failed:', ex)
        return None


def serialize_deep(v):
    if isinstance(v, dict):
        return {k: serialize_deep(x) for k, x in v.items()}
    if isinstance(v, list):
        return [serialize_deep(x) for x in v]
    if hasattr(v, 'isoformat'):
        return v.isoformat()
    if v.__class__.__name__ == 'Decimal':
        return float(v)
    return v


@extras_bp.route('/api/partner/change-password', methods=['POST'])
@partner_required
def partner_change_password():
    d = request.json or {}
    p = g.partner
    if not core.verify_pw(p.get('password'), d.get('old_password') or ''):
        return jsonify({'error': 'Current password is incorrect'}), 400
    new = d.get('new_password') or ''
    if len(new) < 8:
        return jsonify({'error': 'New password must be at least 8 characters'}), 400
    token = secrets.token_hex(24)
    q("UPDATE partners SET password=%s, must_change_password=FALSE, partner_session_token=%s WHERE id=%s", (core.hash_pw(new), token, p['id']), commit=True)
    session['partner_session_token'] = token
    return jsonify({'success': True})


@extras_bp.route('/partner')
def partner_page():
    return send_from_directory(core.app.static_folder, 'partner_portal.html')


# --------------------------------------------------------------------------- storage maintenance
@extras_bp.route('/api/storage/sync-to-db', methods=['POST'])
@core.login_required
@admin_only
def storage_sync():
    """Copy files that exist only on disk (uploaded before this update) into the database."""
    folder = core.UPLOAD_FOLDER
    have = {r['path'] for r in q("SELECT path FROM file_store")}
    copied, total = 0, 0
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        full = os.path.join(folder, name)
        if not os.path.isfile(full) or name in have or name.startswith('.'):
            continue
        total += 1
        try:
            with open(full, 'rb') as fh:
                core.store_bytes(name, fh.read(), None)
            copied += 1
        except Exception:
            pass
    return jsonify({'success': True, 'copied': copied, 'found': total})


@extras_bp.route('/api/storage/status')
@core.login_required
@admin_only
def storage_status():
    r = q("SELECT COUNT(*) AS files, COALESCE(SUM(size),0) AS bytes FROM file_store WHERE tenant_id=%s OR tenant_id IS NULL", (tid(),), one=True)
    on_disk = len([n for n in os.listdir(core.UPLOAD_FOLDER)]) if os.path.isdir(core.UPLOAD_FOLDER) else 0
    return jsonify({'db_files': r['files'], 'db_bytes': int(r['bytes']), 'disk_files': on_disk, 'enabled': core.FILE_STORE_DB})


# --------------------------------------------------------------------------- partner: submit a student admission
PARTNER_STUDENT_FIELDS = ('father', 'mother', 'dob', 'gender', 'aadhar', 'address', 'state', 'district', 'pincode', 'course', 'university', 'remarks')


# What a partner can see and do in the Partner Portal. Staff set these per partner (Partner Access › Portal Access).
PARTNER_PERMS = [
    ('view_students', 'See their students and admission status', True),
    ('add_students', 'Submit new admissions', True),
    ('upload_documents', 'Upload documents for admissions they submit', True),
    ('show_fees', "See their students' fees (total, paid, pending)", False),
    ('view_earnings', 'See their earnings', True),
    ('view_payments', 'See payments received', True),
    ('view_statement', 'See their account statement', True),
    ('referral_link', 'Use a referral link and QR code', True),
    ('view_announcements', 'See announcements', True),
    ('view_progress', "See each student's progress (stage, documents, Ph.D progress)", True),
    ('view_photos', 'See student photos', True),
    ('university_documents', 'See university documents and download soft copies', True),
    ('confirm_delivery', 'Confirm when they hand a hard copy to the student', True),
    ('view_pendency', 'See pending documents: from students, and from the university (soft and hard copy)', True),
    ('view_leads', 'See and manage leads assigned to them', False),
    ('pendency_tools', 'Send pending-document messages to their students and download the pending list', False),
    ('view_phd_topics', 'See Ph.D research topics of their students', False),
]


def partner_perms(p):
    out = {k: dflt for k, _, dflt in PARTNER_PERMS}
    if p.get('can_add_students') is False:
        out['add_students'] = False
    if p.get('show_student_fees'):
        out['show_fees'] = True
    pp = p.get('portal_perms')
    if isinstance(pp, str):
        try:
            pp = json.loads(pp)
        except Exception:
            pp = None
    if isinstance(pp, dict):
        for k in out:
            if k in pp:
                out[k] = bool(pp[k])
    return out


def _save_partner_perms(pid, new):
    p = q("SELECT * FROM partners WHERE id=%s", (pid,), one=True)
    cur = partner_perms(p)
    for k, v in (new or {}).items():
        if k in cur:
            cur[k] = bool(v)
    q("UPDATE partners SET portal_perms=%s, can_add_students=%s, show_student_fees=%s WHERE id=%s",
      (json.dumps(cur), cur['add_students'], cur['show_fees'], pid), commit=True)
    return cur


def _partner_can_add(p):
    return partner_perms(p)['add_students']


@extras_bp.route('/api/partner/options')
@partner_required
def partner_options():
    p = g.partner
    unis = [r['name'] for r in q("SELECT name FROM universities WHERE tenant_id=%s ORDER BY name", (p['tenant_id'],))]
    try:
        courses = [r['name'] for r in q("SELECT name FROM courses WHERE tenant_id=%s AND COALESCE(is_active,TRUE) ORDER BY name", (p['tenant_id'],))]
    except Exception:
        core.get_db().rollback(); courses = []
    try:
        docs = [r['name'] for r in q("SELECT name FROM document_types WHERE tenant_id=%s AND COALESCE(is_active,TRUE) AND COALESCE(category,'Student')='Student' ORDER BY id", (p['tenant_id'],))]
    except Exception:
        core.get_db().rollback(); docs = []
    # only papers a student brings for admission, not the ones the university issues later
    docs = [d for d in docs if not re.search(r'admission|confirmation|course ?work|hall ?ticket|provisional|degree certificate|result|receipt|id card|offer|award|thesis|viva', d, re.I)]
    return jsonify({'universities': unis, 'courses': courses, 'can_add_students': _partner_can_add(p), 'can_upload_documents': partner_perms(p)['upload_documents'],
                    'documents': docs or ['Aadhar Card', '10th Marksheet', '12th Marksheet', 'Graduation Certificate', 'PG Marksheet', 'Passport Photos', 'Transfer Certificate']})


@extras_bp.route('/api/partner/students', methods=['POST'])
@partner_required
def partner_add_student():
    p = g.partner
    if not _partner_can_add(p):
        return jsonify({'error': 'Adding students is not enabled for your account. Please contact the institute.'}), 403
    d = request.json or {}
    name = re.sub(r'\s+', ' ', str(d.get('name') or '')).strip()
    mobile = re.sub(r'\D', '', str(d.get('mobile') or ''))
    if len(mobile) == 12 and mobile.startswith('91'): mobile = mobile[2:]
    if len(mobile) == 11 and mobile.startswith('0'): mobile = mobile[1:]
    email = (d.get('email') or '').strip().lower()
    aadhar = re.sub(r'\D', '', str(d.get('aadhar') or ''))
    if len(name) < 2: return jsonify({'error': 'Student name is required'}), 400
    if len(mobile) != 10: return jsonify({'error': 'Enter a valid 10-digit mobile number'}), 400
    if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email): return jsonify({'error': 'Enter a valid email'}), 400
    if aadhar and len(aadhar) != 12: return jsonify({'error': 'Aadhaar number must have 12 digits'}), 400
    tid_ = p['tenant_id']
    lim = core.check_tenant_limit(tid_, 'students')
    if lim: return jsonify({'error': 'The institute cannot accept new students right now.'}), 403
    dup = q("""SELECT id FROM students WHERE tenant_id=%s AND (RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=%s
               OR (%s<>'' AND LOWER(TRIM(email))=%s) OR (%s<>'' AND regexp_replace(COALESCE(aadhar,''),'\\D','','g')=%s)) LIMIT 1""",
            (tid_, mobile, email, email, aadhar, aadhar), one=True)
    if dup:
        return jsonify({'error': 'This student (same mobile, email or Aadhaar) is already registered with the institute. Please contact the institute.'}), 409
    vals = {k: (str(d.get(k)).strip()[:300] if d.get(k) not in (None, '') else None) for k in PARTNER_STUDENT_FIELDS}
    vals['aadhar'] = aadhar or None
    vals['dob'] = core.parse_date_value(d.get('dob'))
    if vals.get('university'): vals['university'] = core.canonical_university(tid_, vals['university'])
    ref_type = p['kind']
    cols = ['tenant_id', 'name', 'mobile', 'email', 'ref_email', 'referred_type', 'partner_id', 'registration_stage', 'status', 'self_registered'] + list(PARTNER_STUDENT_FIELDS)
    row = core.q_ret(f"INSERT INTO students ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))}) RETURNING id, name",
                     [tid_, name, mobile, email or None, p.get('email'), ref_type, p['id'], 'Unregistered', 'Draft', False] + [vals[k] for k in PARTNER_STUDENT_FIELDS])
    try:
        q("UPDATE students SET remarks=TRIM(COALESCE(remarks,'') || %s) WHERE id=%s", (f" [Submitted by {p['name']} via Partner Portal]", row['id']), commit=True)
    except Exception:
        core.get_db().rollback()
    core.notify_tenant_admins(tid_, 'New admission from partner', f"{p['name']} submitted {name} ({mobile}). Open Unregistered Students to review.", 'info')
    if d.get('research_topic'):
        core.save_phd_topic(row['id'], {'research_topic': d.get('research_topic'), 'topic_status': 'Proposed'})
    core.ensure_phd_tracking(row['id'])
    core.log_action('Add', 'Student', row['id'], f"Submitted by partner {p['name']}")
    return jsonify({'success': True, 'id': row['id']}), 201


@extras_bp.route('/api/partner/students/<int:sid>/documents', methods=['POST'])
@partner_required
def partner_student_document(sid):
    p = g.partner
    st = q("SELECT id, name, university, tenant_id, status FROM students WHERE id=%s AND tenant_id=%s AND partner_id=%s", (sid, p['tenant_id'], p['id']), one=True)
    if not st: return jsonify({'error': 'Student not found'}), 404
    if not partner_perms(p)['upload_documents']:
        return jsonify({'error': 'Uploading documents is not enabled for your account. Please send them to the institute.'}), 403
    if (st.get('status') or '') != 'Draft':
        return jsonify({'error': 'This admission has already been processed. Send further documents to the institute.'}), 400
    f = request.files.get('file'); doc_type = (request.form.get('doc_type') or 'Document').strip()[:80]
    if not f or not f.filename or not re.search(r'\.(jpe?g|png|webp|pdf)$', f.filename, re.I):
        return jsonify({'error': 'Attach a JPG, PNG, WEBP or PDF file'}), 400
    f.seek(0, os.SEEK_END); size = f.tell(); f.seek(0)
    if size > 5 * 1024 * 1024: return jsonify({'error': 'File must be under 5 MB'}), 400
    fname = f"doc_partner_{sid}_{uuid.uuid4().hex[:8]}." + f.filename.rsplit('.', 1)[-1].lower()
    path = core.store_upload(f, fname, st['tenant_id'])
    q("""INSERT INTO documents (tenant_id,student_id,student,university,doc_type,status,issue_date,file_path,remarks)
         VALUES (%s,%s,%s,%s,%s,'Uploaded',CURRENT_DATE,%s,%s)""",
      (st['tenant_id'], sid, st['name'], st.get('university'), doc_type, path, f"Uploaded by partner {p['name']}"), commit=True)
    return jsonify({'success': True})


# --------------------------------------------------------------------------- Ph.D research topics
@extras_bp.route('/api/phd-topics')
@core.login_required
def phd_topics():
    uid = session['user_id']
    fs, fp = core.student_filter(uid, 's')
    rows = q(f"""SELECT s.id, s.student_code, s.name, s.course, s.subject, s.branch, s.university, s.status, s.adm_date,
                        s.research_topic, s.topic_status, s.topic_updated_at,
                        (SELECT g.name FROM guide_students gs JOIN guides g ON g.id=gs.guide_id WHERE gs.student_id=s.id AND COALESCE(gs.role,'guide')='guide' ORDER BY gs.id DESC LIMIT 1) AS guide
                 FROM students s WHERE TRUE {fs} ORDER BY s.name""", fp)
    return jsonify([serialize(r) for r in rows if core.is_phd_course(r.get('course'))])


@extras_bp.route('/api/students/<int:sid>/phd-topic', methods=['PUT'])
@core.login_required
def update_phd_topic(sid):
    if not core.has_any_perm('can_edit_student', 'can_add_student'):
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    uid = session['user_id']
    fs, fp = core.student_filter(uid, 's')
    st = q(f"SELECT s.id, s.name, s.course FROM students s WHERE s.id=%s {fs}", [sid] + list(fp), one=True)
    if not st:
        return jsonify({'error': 'Not found or access denied'}), 404
    if not core.is_phd_course(st.get('course')):
        return jsonify({'error': 'Research topics are kept only for Ph.D students'}), 400
    d = request.json or {}
    core.save_phd_topic(sid, {'research_topic': d.get('research_topic') or '', 'topic_status': d.get('topic_status')})
    core.log_action('Edit', 'PhD Topic', sid, st['name'])
    r = q("SELECT research_topic, topic_status, topic_updated_at FROM students WHERE id=%s", (sid,), one=True)
    return jsonify({'success': True, **serialize(r)})


# --------------------------------------------------------------------------- partner: one student's progress
@extras_bp.route('/api/partner/students/<int:sid>')
@partner_required
def partner_student_detail(sid):
    p = g.partner
    perms = partner_perms(p)
    if not (perms['view_students'] and perms['view_progress']):
        return jsonify({'error': 'Student progress is not enabled for your account.'}), 403
    rows, _ = _partner_commission(p)
    if sid not in {s['id'] for s in _partner_students(p, rows)}:
        return jsonify({'error': 'Student not found'}), 404
    s = q("SELECT * FROM students WHERE id=%s AND tenant_id=%s", (sid, p['tenant_id']), one=True)
    phd = core.is_phd_course(s.get('course'))
    out = {'id': s['id'], 'name': s['name'], 'student_code': s.get('student_code'), 'course': s.get('course'), 'subject': s.get('subject'),
           'university': s.get('university'), 'status': 'Awaiting institute' if s.get('status') == 'Draft' else (s.get('status') or ''),
           'registration_stage': s.get('registration_stage'), 'adm_date': s.get('adm_date'), 'enroll_no': s.get('enroll_no'),
           'created_at': s.get('created_at'), 'is_phd': phd,
           'photo_url': f"/api/partner/students/{sid}/photo" if (perms['view_photos'] and s.get('photo_path')) else None}
    try:
        docs = q("SELECT * FROM documents WHERE student_id=%s AND tenant_id=%s ORDER BY id", (sid, p['tenant_id']))
    except Exception:
        core.get_db().rollback(); docs = []
    out['documents'] = [{'name': d['doc_type'], 'status': d.get('status') or 'Received', 'date': d.get('issue_date') or d.get('created_at')}
                        for d in docs if (d.get('direction') or '') == 'to_university' or not perms['university_documents']]
    out['university_documents'] = [_partner_doc_out(p, d, perms) for d in docs if (d.get('direction') or 'from_university') == 'from_university'] if perms['university_documents'] else []
    if phd:
        try:
            out['phd_progress'] = q("SELECT stage_order, stage_name, status, remarks, updated_at FROM student_phd_stages WHERE student_id=%s ORDER BY stage_order", (sid,))
            out['progress_reports'] = q("SELECT report_no, status, updated_at FROM student_progress_reports WHERE student_id=%s ORDER BY report_no", (sid,))
            gd = q("SELECT g.name FROM guide_students gs JOIN guides g ON g.id=gs.guide_id WHERE gs.student_id=%s AND COALESCE(gs.role,'guide')='guide' ORDER BY gs.id DESC LIMIT 1", (sid,), one=True)
        except Exception:
            core.get_db().rollback(); out['phd_progress'] = []; out['progress_reports'] = []; gd = None
        out['guide'] = gd['name'] if gd else None
        out['extension_status'] = s.get('extension_status')
        if perms['view_phd_topics']:
            out['research_topic'] = s.get('research_topic')
            out['topic_status'] = s.get('topic_status')
    if perms['show_fees']:
        fee, fpaid = float(s.get('total_fee') or 0), float(s.get('paid') or 0)
        out.update({'total_fee': fee, 'fee_paid': fpaid, 'fee_pending': max(fee - fpaid, 0)})
    return jsonify(serialize_deep(out))


@extras_bp.route('/api/partner/students/<int:sid>/photo')
@partner_required
def partner_student_photo(sid):
    p = g.partner
    perms = partner_perms(p)
    if not (perms['view_students'] and perms['view_photos']):
        return jsonify({'error': 'Not allowed'}), 403
    rows, _ = _partner_commission(p)
    if sid not in {s['id'] for s in _partner_students(p, rows)}:
        return jsonify({'error': 'Not found'}), 404
    st = q("SELECT photo_path FROM students WHERE id=%s AND tenant_id=%s", (sid, p['tenant_id']), one=True)
    if not st or not st.get('photo_path'):
        return jsonify({'error': 'Not found'}), 404
    resp = core.send_upload(st['photo_path'])
    try:
        resp.headers['Cache-Control'] = 'private, max-age=3600'
    except Exception:
        pass
    return resp



# --------------------------------------------------------------------------- partner: university documents (soft copy, then hard copy)
def _partner_doc_out(p, d, perms):
    out = {'id': d['id'], 'student_id': d.get('student_id'), 'student': d.get('student'), 'name': d.get('doc_type'), 'status': d.get('status'),
           'soft_received': d.get('soft_received_date'), 'soft_shared': d.get('soft_shared_date'), 'soft_shared_to': d.get('soft_shared_to'),
           'hard_received': d.get('hard_received_date') or (d.get('received_date') if not d.get('soft_received_date') else None),
           'hard_to_provider': d.get('hard_to_provider_date'), 'hard_to_provider_name': d.get('hard_to_provider'), 'hard_via': d.get('hard_via'),
           'hard_to_student': d.get('hard_to_student_date') or d.get('sent_date'), 'ref_no': d.get('ref_no')}
    if p['kind'] == 'associate':
        out['from_you'] = any((x or '').strip().lower() == p['name'].strip().lower() for x in (d.get('soft_received_from'), d.get('hard_received_from'), d.get('received_from')))
    out['soft_url'] = f"/api/partner/documents/{d['id']}/file" if (d.get('file_path') and perms['university_documents']) else None
    out['can_confirm'] = bool(p['kind'] == 'reference' and perms['confirm_delivery'] and d.get('hard_to_provider_date') and not out['hard_to_student'])
    return serialize_deep(out)


def _partner_doc(p, did):
    rows, _ = _partner_commission(p)
    ids = [s['id'] for s in _partner_students(p, rows)]
    return q("SELECT * FROM documents WHERE id=%s AND tenant_id=%s AND student_id = ANY(%s) AND COALESCE(direction,'from_university')='from_university'",
             (did, p['tenant_id'], ids or [0]), one=True)


@extras_bp.route('/api/partner/documents')
@partner_required
def partner_documents():
    p = g.partner
    perms = partner_perms(p)
    if not perms['university_documents']:
        return jsonify([])
    rows, _ = _partner_commission(p)
    ids = [s['id'] for s in _partner_students(p, rows)]
    docs = q("""SELECT * FROM documents WHERE tenant_id=%s AND student_id = ANY(%s) AND COALESCE(direction,'from_university')='from_university'
                ORDER BY COALESCE(hard_to_student_date, sent_date) NULLS FIRST, id DESC""", (p['tenant_id'], ids or [0]))
    return jsonify([_partner_doc_out(p, d, perms) for d in docs])


@extras_bp.route('/api/partner/documents/<int:did>/file')
@partner_required
def partner_document_file(did):
    p = g.partner
    if not partner_perms(p)['university_documents']:
        return jsonify({'error': 'Not allowed'}), 403
    d = _partner_doc(p, did)
    if not d or not d.get('file_path'):
        return jsonify({'error': 'Not found'}), 404
    return core.send_upload(d['file_path'], as_attachment=True, download_name=d.get('file_name') or f"{d.get('doc_type') or 'document'}")


@extras_bp.route('/api/partner/documents/<int:did>/delivered', methods=['POST'])
@partner_required
def partner_document_delivered(did):
    p = g.partner
    if p['kind'] != 'reference' or not partner_perms(p)['confirm_delivery']:
        return jsonify({'error': 'Not allowed'}), 403
    d = _partner_doc(p, did)
    if not d:
        return jsonify({'error': 'Not found'}), 404
    if not d.get('hard_to_provider_date'):
        return jsonify({'error': 'The institute has not sent this hard copy to you yet.'}), 400
    if d.get('hard_to_student_date') or d.get('sent_date'):
        return jsonify({'error': 'Already marked as handed to the student.'}), 400
    kh = sys.modules.get('khata')
    when = core.parse_date_value((request.json or {}).get('date')) or date.today().isoformat()
    kh.save_doc_track(d, 'hard_to_student', when, p['name'])
    try:
        core.notify_tenant_admins(p['tenant_id'], 'Document delivered', f"{p['name']} handed {d.get('doc_type')} to {d.get('student')}.")
    except Exception:
        core.get_db().rollback()
    return jsonify({'success': True})



@extras_bp.route('/api/partner/doc-pendency')
@partner_required
def partner_doc_pendency():
    p = g.partner
    if not partner_perms(p)['view_pendency']:
        return jsonify({'rows': [], 'totals': {'students': 0, 'soft': 0, 'hard': 0, 'student': 0}})
    kh = sys.modules.get('khata')
    rows, _ = _partner_commission(p)
    ids = [s['id'] for s in _partner_students(p, rows)]
    pend = kh.compute_pendency(p['tenant_id'], ids) if ids else []
    show_photo = partner_perms(p)['view_photos']
    out = []
    for r in pend:
        x = {k: r.get(k) for k in ('student_id', 'name', 'course', 'university', 'soft', 'hard', 'required', 'student', 'student_required', 'adm_date')}
        if partner_perms(p)['pendency_tools']:
            x['mobile'] = r.get('mobile')
        if p['kind'] == 'reference':
            x['mediator'] = None
        x['photo_url'] = f"/api/partner/students/{r['student_id']}/photo" if (show_photo and r.get('has_photo')) else None
        out.append(serialize_deep(x))
    return jsonify({'rows': out, 'totals': kh.pendency_totals(pend), 'can_tools': partner_perms(p)['pendency_tools'],
                    'institute': (tenant_row(p['tenant_id']) or {}).get('name')})



# --------------------------------------------------------------------------- partner: leads assigned to them
LEAD_STATUSES = ('New', 'Contacted', 'Interested', 'Document Pending', 'Converted', 'Lost')


def _partner_lead(p, lid):
    return q("SELECT * FROM leads WHERE id=%s AND tenant_id=%s AND assigned_partner_id=%s", (lid, p['tenant_id'], p['id']), one=True)


@extras_bp.route('/api/partner/leads')
@partner_required
def partner_leads():
    p = g.partner
    if not partner_perms(p)['view_leads']:
        return jsonify([])
    rows = q("""SELECT l.id, l.name, l.mobile, l.email, l.course, l.university, l.source, l.status, l.remarks, l.follow_up_date, l.lost_reason, l.created_at,
                       (SELECT MAX(f.created_at) FROM follow_ups f WHERE f.lead_id=l.id) AS last_followup_at
                FROM leads l WHERE l.tenant_id=%s AND l.assigned_partner_id=%s ORDER BY (l.status IN ('Converted','Lost')), l.follow_up_date NULLS LAST, l.id DESC""",
             (p['tenant_id'], p['id']))
    out = []
    for r in rows:
        x = serialize(r)
        x['followups'] = [serialize(f) for f in q("""SELECT f.note, f.follow_type, f.next_date, f.created_at, COALESCE(u.full_name, f.by_partner) AS by_name
                                                     FROM follow_ups f LEFT JOIN users u ON u.id=f.created_by WHERE f.lead_id=%s ORDER BY f.created_at DESC LIMIT 20""", (r['id'],))]
        out.append(x)
    return jsonify(out)


@extras_bp.route('/api/partner/leads/<int:lid>', methods=['PUT'])
@partner_required
def partner_update_lead(lid):
    p = g.partner
    if not partner_perms(p)['view_leads']:
        return jsonify({'error': 'Leads are not enabled for your account.'}), 403
    old = _partner_lead(p, lid)
    if not old:
        return jsonify({'error': 'Lead not found'}), 404
    d = request.json or {}
    status = d.get('status') if d.get('status') in LEAD_STATUSES else old.get('status')
    if status == 'Converted' and old.get('status') != 'Converted':
        status = old.get('status')  # only the institute converts a lead into an admission
    fu = core.parse_date_value(d.get('follow_up_date')) if d.get('follow_up_date') else None
    remarks = (d.get('remarks') if 'remarks' in d else old.get('remarks'))
    lost = ((d.get('lost_reason') or old.get('lost_reason') or '').strip()[:200] or None) if status == 'Lost' else None
    q("UPDATE leads SET status=%s, remarks=%s, follow_up_date=%s, lost_reason=%s WHERE id=%s",
      (status, (remarks or '')[:2000] or None, fu if 'follow_up_date' in d else old.get('follow_up_date'), lost, lid), commit=True)
    q("INSERT INTO activity_logs (tenant_id,action_type,module_name,record_id,detail) VALUES (%s,%s,%s,%s,%s)",
      (p['tenant_id'], 'Edit', 'Lead', lid, f"Updated by partner {p['name']}: status {old.get('status')} -> {status}"), commit=True)
    if status != old.get('status') and status in ('Interested', 'Document Pending', 'Lost'):
        try:
            core.notify_tenant_admins(p['tenant_id'], 'Lead update', f"{p['name']} marked lead {old['name']} as {status}.")
        except Exception:
            core.get_db().rollback()
    return jsonify({'success': True, 'status': status})


@extras_bp.route('/api/partner/leads/<int:lid>/followups', methods=['POST'])
@partner_required
def partner_lead_followup(lid):
    p = g.partner
    if not partner_perms(p)['view_leads']:
        return jsonify({'error': 'Leads are not enabled for your account.'}), 403
    lead = _partner_lead(p, lid)
    if not lead:
        return jsonify({'error': 'Lead not found'}), 404
    d = request.json or {}
    note = (d.get('note') or '').strip()
    if not note:
        return jsonify({'error': 'Write what happened'}), 400
    nd = core.parse_date_value(d.get('next_date')) if d.get('next_date') else None
    q("INSERT INTO follow_ups (tenant_id,lead_id,note,follow_type,next_date,by_partner) VALUES (%s,%s,%s,%s,%s,%s)",
      (p['tenant_id'], lid, note[:2000], (d.get('follow_type') or 'Call')[:30], nd, p['name']), commit=True)
    if nd:
        q("UPDATE leads SET follow_up_date=%s WHERE id=%s", (nd, lid), commit=True)
    if (lead.get('status') or 'New') == 'New':
        q("UPDATE leads SET status='Contacted' WHERE id=%s", (lid,), commit=True)
    return jsonify({'success': True}), 201
