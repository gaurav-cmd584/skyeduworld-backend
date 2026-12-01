"""
extras.py — Phase 4 features for Sky Eduworld CRM.

Plugs into app.py as a Blueprint (registered next to student_portal):
  * UPI payment collection + verification queue (student submits UTR, staff approves)
  * Email (Gmail / any SMTP) — receipts, fee reminders, partner credentials
  * Fee reminders (manual + optional daily auto email) and click-to-WhatsApp logging
  * Editable message templates
  * Partner portal (associates / references) with referral link + QR
  * Certificates / letters with verification QR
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
        """CREATE TABLE IF NOT EXISTS cert_templates (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, title TEXT,
               body TEXT NOT NULL, is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW(), updated_at TIMESTAMP DEFAULT NOW())""",
        """CREATE TABLE IF NOT EXISTS certificates (id SERIAL PRIMARY KEY, tenant_id INTEGER, student_id INTEGER REFERENCES students(id) ON DELETE CASCADE,
               template_name TEXT, title TEXT, cert_no TEXT, verify_code TEXT UNIQUE, body_html TEXT, issued_by INTEGER,
               issued_at TIMESTAMP DEFAULT NOW(), is_revoked BOOLEAN DEFAULT FALSE, revoked_reason TEXT)""",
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


def _partner_commission(p):
    table = _partner_table(p['kind'])
    rows = q(f"""SELECT id, student, amount, paid_amount, status, pay_date, {'work_done' if p['kind']=='associate' else 'university'} AS detail
                 FROM {table} WHERE tenant_id=%s AND parent_id IS NULL
                 AND (LOWER(COALESCE(email,''))=LOWER(%s) OR (COALESCE(email,'')='' AND LOWER(name)=LOWER(%s)))
                 ORDER BY pay_date DESC NULLS LAST, id DESC""", (p['tenant_id'], p['email'], p['name']))
    ids = [r['id'] for r in rows]
    parts = q(f"SELECT parent_id, paid_amount AS amount, pay_date, pay_mode, notes AS remarks FROM {table} WHERE parent_id = ANY(%s) ORDER BY pay_date DESC NULLS LAST", (ids,)) if ids else []
    return rows, parts


def _partner_students_sql():
    return """SELECT s.id, s.name, s.course, s.university, s.status, s.registration_stage, s.created_at, s.adm_date
              FROM students s WHERE s.tenant_id=%s AND (s.partner_id=%s
                    OR (s.referred_type=%s AND LOWER(COALESCE(s.ref_email,''))=LOWER(%s)))
              ORDER BY s.id DESC"""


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
        pw = _temp_password()
        p = q_ret("""INSERT INTO partners (tenant_id,kind,name,email,phone,ref_code,password,created_by)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                  (t, kind, name[:120], email, (d.get('phone') or '').strip()[:20] or None, _gen_code(), core.hash_pw(pw), session['user_id']))
        # keep the commission ledger's email in step so the partner sees their entries
        q(f"UPDATE {_partner_table(kind)} SET email=%s WHERE tenant_id=%s AND LOWER(name)=LOWER(%s) AND COALESCE(email,'')=''", (email, t, name), commit=True)
        core.log_action('Add', 'Partner', p['id'], f"{kind} {name}")
        emailed = None
        if d.get('send_email'):
            emailed = _send_partner_credentials(p, pw)
        return jsonify({'success': True, 'partner': _partner_out(p), 'password': pw, 'emailed': emailed}), 201
    allowed = [k for k in ('associate', 'reference') if core.has_any_perm('can_view_associates' if k == 'associate' else 'can_view_references', _partner_perm(k))]
    if not allowed:
        return jsonify([])
    rows = q("""SELECT p.*, (SELECT COUNT(*) FROM students s WHERE s.tenant_id=p.tenant_id AND (s.partner_id=p.id OR
                 (s.referred_type=p.kind AND LOWER(COALESCE(s.ref_email,''))=LOWER(p.email)))) AS students
               FROM partners p WHERE p.tenant_id=%s AND p.kind = ANY(%s) ORDER BY p.name""", (t, allowed))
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
             f"<tr><td style='padding:4px 12px 4px 0;color:#64748b'>Temporary password</td><td><b>{esc(pw)}</b></td></tr>"
             + (f"<tr><td style='padding:4px 12px 4px 0;color:#64748b'>Institute code</td><td><b>{esc(t.get('client_code'))}</b></td></tr>" if t.get('client_code') else '')
             + f"</table><p>Your referral link:<br><a href='{esc(referral_link(p, t))}'>{esc(referral_link(p, t))}</a></p>"
             f"<p>Please change your password after the first login.</p>")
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
    pw = _temp_password()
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
    studs = q(_partner_students_sql(), (p['tenant_id'], p['id'], p['kind'], p['email']))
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
        return jsonify({'error': 'Enter your email and password'}), 400
    rows = q("SELECT p.*, t.client_code, t.status AS tenant_status FROM partners p JOIN tenants t ON t.id=p.tenant_id WHERE LOWER(p.email)=%s", (email,))
    if code:
        rows = [r for r in rows if (r.get('client_code') or '').lower() == code.lower()]
    if len(rows) > 1:
        return jsonify({'error': 'This email is registered with more than one institute. Enter your institute code.', 'need_client_code': True}), 409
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
    rows, parts = _partner_commission(p)
    studs = q(_partner_students_sql(), (p['tenant_id'], p['id'], p['kind'], p['email']))
    decided = sum(float(r['amount'] or 0) for r in rows)
    paid = sum(float(r['paid_amount'] or 0) for r in rows)
    return jsonify({
        'name': p['name'], 'email': p['email'], 'phone': p['phone'], 'kind': p['kind'], 'ref_code': p['ref_code'],
        'link': referral_link(p, t), 'clicks': p.get('clicks') or 0, 'must_change_password': bool(p.get('must_change_password')),
        'institute': t.get('name'), 'logo_url': t.get('logo_url'),
        'stats': {'students': len(studs), 'admitted': sum(1 for s in studs if (s.get('status') or '') not in ('Draft', '')),
                  'decided': decided, 'paid': paid, 'pending': max(decided - paid, 0)},
        'students': [serialize(s) for s in studs],
        'commission': [serialize(r) for r in rows], 'payouts': [serialize(r) for r in parts],
    })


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


# --------------------------------------------------------------------------- certificates
DEFAULT_CERTS = [
    {'key': 'bonafide', 'name': 'Bonafide Certificate', 'title': 'BONAFIDE CERTIFICATE',
     'body': 'This is to certify that <b>{student_name}</b>, son/daughter of <b>{father}</b>, Student ID <b>{student_code}</b>, '
             'is a bonafide student of <b>{course}</b>{subject_part} at <b>{university}</b> for the session <b>{session}</b>.'
             '<br><br>This certificate is issued on request for the purpose of {purpose}.'},
    {'key': 'admission', 'name': 'Admission Confirmation Letter', 'title': 'ADMISSION CONFIRMATION',
     'body': 'Dear <b>{student_name}</b>,<br><br>We are pleased to confirm your admission to <b>{course}</b>{subject_part} at '
             '<b>{university}</b>. Your Student ID is <b>{student_code}</b>{enroll_part}.<br><br>Date of admission: <b>{adm_date}</b>.'
             '<br>Total programme fee: <b>{total_fee}</b>.<br><br>We wish you every success in your studies.'},
    {'key': 'feepaid', 'name': 'Fee Paid Certificate', 'title': 'FEE PAYMENT CERTIFICATE',
     'body': 'This is to certify that <b>{student_name}</b> (Student ID <b>{student_code}</b>), enrolled in <b>{course}</b> at '
             '<b>{university}</b>, has paid a total amount of <b>{paid}</b> ({paid_words}) towards the programme fee as on {today}.'
             '<br><br>Total fee: <b>{total_fee}</b> &nbsp;|&nbsp; Balance: <b>{balance}</b>.'},
    {'key': 'nodues', 'name': 'No Dues Certificate', 'title': 'NO DUES CERTIFICATE',
     'body': 'This is to certify that <b>{student_name}</b> (Student ID <b>{student_code}</b>), student of <b>{course}</b> at '
             '<b>{university}</b>, has cleared all dues payable to {institute} as on {today}. Nothing is outstanding against the student.'},
    {'key': 'fee_structure', 'name': 'Fee Structure Letter', 'title': 'FEE STRUCTURE',
     'body': 'Dear <b>{student_name}</b>,<br><br>The fee structure for your programme <b>{course}</b> at <b>{university}</b> is given below.'
             '<br><br>{fee_table}<br>Amount paid so far: <b>{paid}</b>. Balance: <b>{balance}</b>.'},
]
CERT_PLACEHOLDERS = ['student_name', 'father', 'mother', 'student_code', 'enroll_no', 'course', 'subject', 'university', 'session', 'batch',
                     'adm_date', 'dob', 'mobile', 'email', 'address', 'total_fee', 'paid', 'balance', 'paid_words', 'fee_table',
                     'today', 'institute', 'purpose', 'subject_part', 'enroll_part']

_ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen',
         'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen']
_TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']


def words(n):
    n = int(round(float(n or 0)))
    if n == 0:
        return 'Zero'

    def two(x):
        return _ONES[x] if x < 20 else (_TENS[x // 10] + ((' ' + _ONES[x % 10]) if x % 10 else ''))

    def three(x):
        return ((_ONES[x // 100] + ' Hundred' + (' ' if x % 100 else '')) if x >= 100 else '') + (two(x % 100) if x % 100 else '')
    parts = []
    for div, label in ((10000000, 'Crore'), (100000, 'Lakh'), (1000, 'Thousand')):
        if n >= div:
            parts.append(two(n // div) if n // div < 100 else three(n // div)); parts[-1] += ' ' + label; n %= div
    if n:
        parts.append(three(n))
    return ' '.join(parts) + ' Rupees Only'


def cert_values(st, t, purpose=''):
    sess = q("SELECT name FROM academic_sessions WHERE id=%s", (st.get('session_id'),), one=True) if st.get('session_id') else None
    inst = q("SELECT fee_type, amount, due_date, status FROM fee_installments WHERE student_id=%s ORDER BY due_date NULLS LAST, id", (st['id'],))
    table = ''
    if inst:
        trs = ''.join(f"<tr><td>{esc(i['fee_type'])}</td><td>{esc(fmt_date(i['due_date']) or '-')}</td><td style='text-align:right'>{esc(money(i['amount']))}</td></tr>" for i in inst)
        table = ("<table class='ft'><tr><th>Fee Component</th><th>Due Date</th><th style='text-align:right'>Amount</th></tr>" + trs +
                 f"<tr><th colspan='2'>Total</th><th style='text-align:right'>{esc(money(st.get('total_fee')))}</th></tr></table>")
    bal = float(st.get('total_fee') or 0) - float(st.get('paid') or 0)
    v = {
        'student_name': st.get('name'), 'father': st.get('father') or '-', 'mother': st.get('mother') or '-',
        'student_code': st.get('student_code') or f"STU{st['id']:06d}", 'enroll_no': st.get('enroll_no') or '',
        'course': st.get('course') or '-', 'subject': st.get('subject') or '', 'university': st.get('university') or '-',
        'session': (sess or {}).get('name') or st.get('batch') or '-', 'batch': st.get('batch') or '',
        'adm_date': fmt_date(st.get('adm_date')) or '-', 'dob': fmt_date(st.get('dob')), 'mobile': st.get('mobile') or '',
        'email': st.get('email') or '', 'address': st.get('address') or '', 'total_fee': money(st.get('total_fee')),
        'paid': money(st.get('paid')), 'balance': money(max(bal, 0)), 'paid_words': words(st.get('paid')),
        'today': fmt_date(date.today()), 'institute': t.get('name') or '', 'purpose': purpose or 'official use',
    }
    safe = {k: esc(x) for k, x in v.items()}
    safe['subject_part'] = f" ({esc(st.get('subject'))})" if st.get('subject') else ''
    safe['enroll_part'] = f" and Enrollment No. <b>{esc(st.get('enroll_no'))}</b>" if st.get('enroll_no') else ''
    safe['fee_table'] = table or '<i>No fee components recorded.</i>'
    return safe


ALLOWED_TAGS = re.compile(r'<(?!/?(b|strong|i|em|u|br|p|div|span|ul|ol|li|table|tr|td|th|h3|h4|center)\b)[^>]*>', re.I)


def clean_body(body):
    body = re.sub(r'<script.*?</script>', '', body or '', flags=re.I | re.S)
    body = re.sub(r'\son\w+\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', '', body, flags=re.I)
    body = re.sub(r'javascript:', '', body, flags=re.I)
    return ALLOWED_TAGS.sub('', body)


@extras_bp.route('/api/cert-templates', methods=['GET', 'POST'])
@core.login_required
def cert_templates():
    t = tid()
    if request.method == 'POST':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can edit certificate templates.'}), 403
        d = request.json or {}
        name = (d.get('name') or '').strip()[:80]
        if not name or not (d.get('body') or '').strip():
            return jsonify({'error': 'Name and text are required'}), 400
        r = q_ret("INSERT INTO cert_templates (tenant_id,name,title,body) VALUES (%s,%s,%s,%s) RETURNING id",
                  (t, name, (d.get('title') or name).strip()[:120], clean_body(d['body'])))
        core.log_action('Add', 'Certificate Template', r['id'], name)
        return jsonify({'success': True, 'id': r['id']}), 201
    custom = q("SELECT id, name, title, body, is_active FROM cert_templates WHERE tenant_id=%s ORDER BY name", (t,))
    out = [{'id': 'default:' + c['key'], 'name': c['name'], 'title': c['title'], 'body': c['body'], 'is_default': True} for c in DEFAULT_CERTS]
    out += [dict(serialize(c), is_default=False) for c in custom]
    return jsonify({'templates': out, 'placeholders': CERT_PLACEHOLDERS})


@extras_bp.route('/api/cert-templates/<int:cid>', methods=['PUT', 'DELETE'])
@core.login_required
@admin_only
def cert_template_item(cid):
    c = q("SELECT * FROM cert_templates WHERE id=%s AND tenant_id=%s", (cid, tid()), one=True)
    if not c:
        return jsonify({'error': 'Template not found'}), 404
    if request.method == 'DELETE':
        q("DELETE FROM cert_templates WHERE id=%s", (cid,), commit=True)
        return jsonify({'success': True})
    d = request.json or {}
    q("UPDATE cert_templates SET name=%s, title=%s, body=%s, is_active=%s, updated_at=NOW() WHERE id=%s",
      ((d.get('name') or c['name']).strip()[:80], (d.get('title') or c['title'] or '').strip()[:120],
       clean_body(d.get('body') or c['body']), bool(d.get('is_active', True)), cid), commit=True)
    return jsonify({'success': True})


def _template_by_id(tpl_id):
    if str(tpl_id).startswith('default:'):
        key = str(tpl_id).split(':', 1)[1]
        c = next((x for x in DEFAULT_CERTS if x['key'] == key), None)
        return dict(c) if c else None
    try:
        return q("SELECT * FROM cert_templates WHERE id=%s AND tenant_id=%s", (int(tpl_id), tid()), one=True)
    except (TypeError, ValueError):
        return None


@extras_bp.route('/api/certificates', methods=['GET', 'POST'])
@core.login_required
@need_perm('can_issue_document', 'can_upload_document', 'can_edit_student')
def certificates():
    if request.method == 'GET':
        sid = request.args.get('student_id')
        fs, fp = core.student_filter(session['user_id'], 's')
        sql = f"""SELECT c.id, c.cert_no, c.title, c.template_name, c.issued_at, c.is_revoked, c.verify_code, c.student_id,
                         s.name AS student_name, s.student_code, u.full_name AS issued_by_name
                  FROM certificates c JOIN students s ON s.id=c.student_id LEFT JOIN users u ON u.id=c.issued_by WHERE 1=1 {fs}"""
        params = list(fp)
        if sid:
            sql += " AND c.student_id=%s"; params.append(int(sid))
        sql += " ORDER BY c.id DESC LIMIT 500"
        return jsonify([serialize(r) for r in q(sql, params)])
    d = request.json or {}
    st = student_in_scope(int(d.get('student_id') or 0))
    if not st:
        return jsonify({'error': 'Student not found or access denied'}), 404
    tpl = _template_by_id(d.get('template_id'))
    if not tpl:
        return jsonify({'error': 'Choose a certificate type'}), 400
    t = tenant_row(st.get('tenant_id'))
    vals = cert_values(st, t, (d.get('purpose') or '').strip()[:120])
    body = clean_body(d.get('body')) if d.get('body') else tpl['body']
    html_body = re.sub(r'\{(\w+)\}', lambda m: vals.get(m.group(1), m.group(0)), body)
    year = date.today().year
    seq = q("SELECT COUNT(*)+1 AS n FROM certificates WHERE tenant_id=%s AND EXTRACT(YEAR FROM issued_at)=%s", (st['tenant_id'], year), one=True)['n']
    prefix = (t.get('receipt_prefix') or os.environ.get('RECEIPT_PREFIX', 'SKY'))
    cert_no = f"{prefix}/CERT/{year}/{int(seq):04d}"
    code = secrets.token_urlsafe(9).replace('-', 'x').replace('_', 'y')
    r = q_ret("""INSERT INTO certificates (tenant_id,student_id,template_name,title,cert_no,verify_code,body_html,issued_by)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
              (st['tenant_id'], st['id'], tpl['name'], tpl.get('title') or tpl['name'], cert_no, code, html_body, session['user_id']))
    core.log_action('Issue', 'Certificate', st['id'], f"{tpl['name']} {cert_no}")
    return jsonify({'success': True, 'id': r['id'], **_cert_payload(r['id'])}), 201


def _cert_payload(cid):
    c = q("""SELECT c.*, s.name AS student_name, s.student_code, s.photo_path, t.name AS institute, t.logo_url, t.letterhead_text
             FROM certificates c JOIN students s ON s.id=c.student_id JOIN tenants t ON t.id=c.tenant_id WHERE c.id=%s""", (cid,), one=True)
    out = serialize(c)
    out['verify_url'] = f"{public_base()}/verify/{c['verify_code']}"
    return out


@extras_bp.route('/api/certificates/<int:cid>', methods=['GET'])
@core.login_required
def certificate_item(cid):
    c = q("SELECT student_id FROM certificates WHERE id=%s", (cid,), one=True)
    if not c or not student_in_scope(c['student_id']):
        return jsonify({'error': 'Certificate not found'}), 404
    return jsonify(_cert_payload(cid))


@extras_bp.route('/api/certificates/<int:cid>/revoke', methods=['POST'])
@core.login_required
@admin_only
def certificate_revoke(cid):
    c = q("SELECT * FROM certificates WHERE id=%s AND tenant_id=%s", (cid, tid()), one=True)
    if not c:
        return jsonify({'error': 'Certificate not found'}), 404
    reason = ((request.json or {}).get('reason') or '').strip()[:200]
    q("UPDATE certificates SET is_revoked=TRUE, revoked_reason=%s WHERE id=%s", (reason or None, cid), commit=True)
    core.log_action('Revoke', 'Certificate', c['student_id'], f"{c['cert_no']} {reason}")
    return jsonify({'success': True})


@extras_bp.route('/verify/<code>')
def verify_certificate_page(code):
    c = q("""SELECT c.cert_no, c.title, c.issued_at, c.is_revoked, c.revoked_reason, s.name AS student_name, s.student_code,
                    s.course, s.university, t.name AS institute, t.logo_url
             FROM certificates c JOIN students s ON s.id=c.student_id JOIN tenants t ON t.id=c.tenant_id WHERE c.verify_code=%s""",
          (str(code)[:40],), one=True)
    if not c:
        status_html = "<div class='st bad'>Not found</div><p>No certificate matches this verification code.</p>"
        body = ''
        title = 'Certificate Verification'
    else:
        ok = not c['is_revoked']
        status_html = (f"<div class='st {'ok' if ok else 'bad'}'>{'Valid certificate' if ok else 'Revoked'}</div>"
                       + ('' if ok else f"<p>{esc(c.get('revoked_reason') or 'This certificate has been withdrawn by the institute.')}</p>"))
        rows = [('Certificate', c['title']), ('Certificate No.', c['cert_no']), ('Issued to', c['student_name']),
                ('Student ID', c['student_code']), ('Programme', c['course']), ('University', c['university']),
                ('Issued by', c['institute']), ('Issue date', fmt_date(c['issued_at']))]
        body = '<table>' + ''.join(f"<tr><td>{esc(k)}</td><td><b>{esc(v or '-')}</b></td></tr>" for k, v in rows) + '</table>'
        title = esc(c['institute']) + ' - Certificate Verification'
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><meta name="robots" content="noindex">
<style>body{{font-family:Inter,Arial,sans-serif;background:#f1f5f9;margin:0;padding:24px;color:#0f172a}}.box{{max-width:520px;margin:30px auto;background:#fff;border-radius:14px;box-shadow:0 10px 30px rgba(15,23,42,.08);padding:26px}}
h1{{font-size:18px;margin:0 0 14px}}.st{{display:inline-block;padding:6px 14px;border-radius:99px;font-weight:700;font-size:14px;margin-bottom:12px}}.ok{{background:#dcfce7;color:#166534}}.bad{{background:#fee2e2;color:#991b1b}}
table{{width:100%;border-collapse:collapse;font-size:14px}}td{{padding:8px 4px;border-bottom:1px solid #f1f5f9}}td:first-child{{color:#64748b;width:42%}}</style></head>
<body><div class="box"><h1>Certificate Verification</h1>{status_html}{body}</div></body></html>"""
    return Response(page, mimetype='text/html')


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
