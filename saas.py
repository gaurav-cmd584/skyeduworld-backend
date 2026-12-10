"""
saas.py — selling Sky Eduworld as a subscription ERP.

  * Plans (limits + modules) and per-client module switches, enforced on the server
  * Trial accounts and a first-login onboarding checklist
  * Subscription invoices (GST optional, switch it on later), UPI renewal payments with owner verification,
    automatic renewal invoices and expiry reminders
  * Client "My Subscription" page, branding (logo / colour / name on every portal)
  * Security: email OTP two-step login, password rules, idle logout, Terms acceptance,
    account-closure request and owner-side data purge
All client data stays separated by tenant_id; every query here is scoped to one tenant.
"""
import os, re, sys, json, uuid, secrets, hashlib, threading
from datetime import date, datetime, timedelta
from functools import wraps
from flask import Blueprint, request, jsonify, session, Response

core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    core = _main if (_main is not None and hasattr(_main, 'q')) else __import__('app')

q, q_ret, serialize = core.q, core.q_ret, core.serialize
saas_bp = Blueprint('saas', __name__)

# module key -> (label, API path prefixes it owns)
MODULES = {
    'leads':          ('Leads & Follow-up CRM', ['/api/leads', '/api/analytics/funnel']),
    'accounts':       ('Accounts, Day Book & Expenses', ['/api/accounts', '/api/expenses', '/api/health', '/api/wallets', '/api/balance']),
    'khata':          ('Party Khata (mediators & providers)', ['/api/parties', '/api/party-payments', '/api/universities/bulk-payment', '/api/universities/open-fees']),
    'commission':     ('Associates / References commission', ['/api/associates', '/api/references']),
    'partner_portal': ('Partner Portal & referral links', ['/api/partners', '/api/partner/', '/api/public/ref/']),
    'upi':            ('UPI payment verification', ['/api/payment-requests', '/api/student/pay-info', '/api/student/payment-requests']),
    'student_portal': ('Student Portal', ['/api/student/']),
    'reminders':      ('Fee reminders, WhatsApp & email', ['/api/reminders', '/api/settings/test-email', '/api/email-log']),
    'documents':      ('Document Register', ['/api/doc-register', '/api/documents']),
    'phd':            ('Ph.D guides & progress', ['/api/guides', '/api/phd']),
    'reports':        ('Reports & margin analysis', ['/api/reports']),
    'calendar':       ('Calendar', ['/api/calendar']),
}
ALL_MODULES = list(MODULES.keys())
READ_SHARED = {'phd', 'documents'}
DEFAULT_PLANS = [
    ('Basic', 999, 9999, 300, 3, 500, ['documents', 'reports', 'calendar']),
    ('Standard', 1999, 19999, 1500, 8, 2000, ['leads', 'accounts', 'commission', 'documents', 'reports', 'calendar', 'reminders', 'student_portal']),
    ('Premium', 3499, 34999, None, None, 10000, ALL_MODULES),
]
PLATFORM_DEFAULTS = {
    'biz_name': 'Sky Eduworld', 'biz_address': '', 'biz_phone': '', 'biz_email': '', 'gst_enabled': '0', 'gstin': '',
    'gst_rate': '18', 'invoice_prefix': 'SKY-INV', 'upi_id': '', 'upi_name': '', 'bank_details': '', 'trial_days': '14',
    'terms_text': '', 'terms_version': '', 'renewal_invoice_days': '15',
}


# --------------------------------------------------------------------------- schema
def ensure_schema():
    stmts = [
        """CREATE TABLE IF NOT EXISTS platform_settings (key TEXT PRIMARY KEY, value TEXT)""",
        """CREATE TABLE IF NOT EXISTS plans (id SERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, description TEXT,
               price_monthly NUMERIC(12,2) DEFAULT 0, price_yearly NUMERIC(12,2) DEFAULT 0, max_students INTEGER, max_users INTEGER,
               storage_limit_mb INTEGER, modules TEXT, is_active BOOLEAN DEFAULT TRUE, sort_order INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT NOW())""",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS plan_id INTEGER",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS modules_override TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS trial_end DATE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS onboarded BOOLEAN",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS billing_cycle TEXT DEFAULT 'yearly'",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS billing_amount NUMERIC(12,2)",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS billing_email TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS billing_address TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS gstin TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS brand_color TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS require_2fa BOOLEAN DEFAULT FALSE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS password_min_len INTEGER DEFAULT 8",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS idle_timeout_min INTEGER DEFAULT 0",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS closure_requested_at TIMESTAMP",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS closure_reason TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS auto_portal_login BOOLEAN DEFAULT TRUE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS student_fees_default BOOLEAN DEFAULT FALSE",
        "ALTER TABLE students ADD COLUMN IF NOT EXISTS show_fees BOOLEAN",
        "ALTER TABLE partners ADD COLUMN IF NOT EXISTS can_add_students BOOLEAN DEFAULT TRUE",
        "ALTER TABLE partners ADD COLUMN IF NOT EXISTS show_student_fees BOOLEAN DEFAULT FALSE",
        "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS paid_by TEXT",
        "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS payer_name TEXT",
        "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS payer_relation TEXT",
        "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS proof_path TEXT",
        "ALTER TABLE university_payment_entries ADD COLUMN IF NOT EXISTS paid_to TEXT",
        "ALTER TABLE university_payment_entries ADD COLUMN IF NOT EXISTS paid_to_name TEXT",
        "ALTER TABLE university_payment_entries ADD COLUMN IF NOT EXISTS proof_path TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS email TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS twofa_enabled BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_hash TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_expires TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_token TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_attempts INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS terms_accepted TEXT",
        """CREATE TABLE IF NOT EXISTS subscription_invoices (id SERIAL PRIMARY KEY, tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
               invoice_no TEXT, invoice_date DATE DEFAULT CURRENT_DATE, period_from DATE, period_to DATE, plan_name TEXT, description TEXT,
               amount NUMERIC(12,2) DEFAULT 0, discount NUMERIC(12,2) DEFAULT 0, gst_rate NUMERIC(5,2) DEFAULT 0, gst_amount NUMERIC(12,2) DEFAULT 0,
               total NUMERIC(12,2) DEFAULT 0, status TEXT DEFAULT 'Unpaid', due_date DATE, paid_date DATE, pay_mode TEXT, ref_no TEXT,
               notes TEXT, created_by INTEGER, created_at TIMESTAMP DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_sub_inv_tenant ON subscription_invoices(tenant_id)",
        """CREATE TABLE IF NOT EXISTS subscription_payments (id SERIAL PRIMARY KEY, tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
               invoice_id INTEGER REFERENCES subscription_invoices(id) ON DELETE SET NULL, amount NUMERIC(12,2), utr TEXT, pay_date DATE,
               note TEXT, status TEXT DEFAULT 'Pending', remarks TEXT, submitted_by INTEGER, decided_by INTEGER, decided_at TIMESTAMP,
               created_at TIMESTAMP DEFAULT NOW())""",
    ]
    for sql in stmts:
        try:
            q(sql, commit=True)
        except Exception as ex:
            try: core.get_db().rollback()
            except Exception: pass
            print('saas migration skipped:', sql[:70], '->', str(ex)[:120])
    try:
        # existing clients are already set up: do not show them the onboarding checklist
        if not q("SELECT 1 FROM platform_settings WHERE key='_onboarded_migrated'", one=True):
            q("UPDATE tenants SET onboarded=TRUE WHERE onboarded IS NULL", commit=True)
            q("INSERT INTO platform_settings (key,value) VALUES ('_onboarded_migrated','1') ON CONFLICT DO NOTHING", commit=True)
        q("ALTER TABLE tenants ALTER COLUMN onboarded SET DEFAULT FALSE", commit=True)
        if not q("SELECT 1 FROM plans LIMIT 1", one=True):
            for i, (n, pm, py, ms, mu, st, mods) in enumerate(DEFAULT_PLANS):
                q("""INSERT INTO plans (name,price_monthly,price_yearly,max_students,max_users,storage_limit_mb,modules,sort_order)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (n, pm, py, ms, mu, st, ','.join(mods), i), commit=True)
    except Exception as ex:
        try: core.get_db().rollback()
        except Exception: pass
        print('saas seed skipped:', ex)


with core.app.app_context():
    ensure_schema()


# --------------------------------------------------------------------------- helpers
def num(v):
    try: return round(float(v or 0), 2)
    except (TypeError, ValueError): return 0.0


_ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen',
         'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen']
_TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']


def _two(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (' ' + _ONES[n % 10] if n % 10 else ''))


def _three(n):
    return ((_ONES[n // 100] + ' Hundred' + (' ' if n % 100 else '')) if n >= 100 else '') + (_two(n % 100) if n % 100 else '')


def amount_words(v):
    """Indian numbering: 125000 -> 'Rupees One Lakh Twenty Five Thousand Only'."""
    n = int(round(num(v)))
    if n == 0:
        return 'Rupees Zero Only'
    parts = []
    for div, name in ((10000000, 'Crore'), (100000, 'Lakh'), (1000, 'Thousand')):
        if n >= div:
            parts.append(_two(n // div) if n // div < 100 else _three(n // div)); parts[-1] += ' ' + name; n %= div
    if n:
        parts.append(_three(n))
    return 'Rupees ' + ' '.join(parts) + ' Only'


def setting(key):
    r = q("SELECT value FROM platform_settings WHERE key=%s", (key,), one=True)
    return r['value'] if r and r['value'] is not None else PLATFORM_DEFAULTS.get(key, '')


def settings_all():
    out = dict(PLATFORM_DEFAULTS)
    for r in q("SELECT key, value FROM platform_settings WHERE key NOT LIKE '\\_%%'"):
        out[r['key']] = r['value'] or ''
    return out


def owner_tenant_id():
    r = q("SELECT tenant_id FROM users WHERE role='Super Admin' AND tenant_id IS NOT NULL ORDER BY id LIMIT 1", one=True)
    return r['tenant_id'] if r else None


def is_owner():
    return core.is_super_admin() and not session.get('owner_user_id')


def owner_only(f):
    @wraps(f)
    def wrap(*a, **kw):
        if not core.is_super_admin():
            return jsonify({'error': 'Only the software owner can do this.'}), 403
        return f(*a, **kw)
    return wrap


def tenant_modules(tid):
    """Modules a client can use. Clients without a plan (and the owner's own account) get everything."""
    if not tid or tid == owner_tenant_id():
        return ALL_MODULES
    t = q("SELECT plan_id, modules_override FROM tenants WHERE id=%s", (tid,), one=True)
    if not t:
        return ALL_MODULES
    if t.get('modules_override'):
        return [m for m in t['modules_override'].split(',') if m in MODULES]
    if t.get('plan_id'):
        p = q("SELECT modules FROM plans WHERE id=%s", (t['plan_id'],), one=True)
        if p is not None:
            return [m for m in (p.get('modules') or '').split(',') if m in MODULES]
    return ALL_MODULES


def _request_tenant():
    if session.get('user_id'):
        return core.current_tenant_id()
    if session.get('student_id'):
        r = q("SELECT tenant_id FROM students WHERE id=%s", (session['student_id'],), one=True)
        return r and r['tenant_id']
    if session.get('partner_id'):
        r = q("SELECT tenant_id FROM partners WHERE id=%s", (session['partner_id'],), one=True)
        return r and r['tenant_id']
    return None


@saas_bp.before_app_request
def module_and_idle_guard():
    path = request.path
    if not path.startswith('/api/'):
        return None
    # idle logout for staff sessions
    if session.get('user_id') and not core.is_super_admin():
        tid = core.current_tenant_id()
        try:
            t = q("SELECT idle_timeout_min FROM tenants WHERE id=%s", (tid,), one=True) if tid else None
            mins = int((t or {}).get('idle_timeout_min') or 0)
        except Exception:
            mins = 0
        now = datetime.utcnow().timestamp()
        last = session.get('last_seen')
        if mins and last and now - float(last) > mins * 60 and path not in ('/api/login', '/api/logout'):
            session.clear()
            return jsonify({'error': 'You were signed out after being inactive. Please sign in again.', 'redirect': '/'}), 401
        if not path.startswith('/api/notifications'):
            session['last_seen'] = now
    for key, (_, prefixes) in MODULES.items():
        if any(path.startswith(pf) for pf in prefixes):
            if session.get('user_id') and core.is_super_admin():
                break
            if request.method == 'GET' and key in READ_SHARED:
                break  # guide names / document lists still appear inside the student profile
            tid = _request_tenant()
            if tid and key not in tenant_modules(tid):
                return jsonify({'error': f"'{MODULES[key][0]}' is not included in your plan. Contact your software provider to upgrade.", 'module': key}), 403
            break
    return None


def password_policy_error(tid, pw):
    t = q("SELECT password_min_len FROM tenants WHERE id=%s", (tid,), one=True) if tid else None
    n = int((t or {}).get('password_min_len') or 8)
    n = max(6, min(n, 32))
    if len(pw or '') < n:
        return f'Password must be at least {n} characters'
    if not re.search(r'[A-Za-z]', pw) or not re.search(r'\d', pw):
        return 'Password must contain both letters and numbers'
    return None


def saas_payload(user):
    tid = user.get('tenant_id')
    t = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True) if tid else {}
    t = t or {}
    plan = q("SELECT name FROM plans WHERE id=%s", (t.get('plan_id'),), one=True) if t.get('plan_id') else None
    terms_v = setting('terms_version')
    u = q("SELECT terms_accepted, email, twofa_enabled FROM users WHERE id=%s", (user['id'],), one=True) or {}
    trial_left = (t['trial_end'] - date.today()).days if t.get('trial_end') and (t.get('status') or '') == 'Trial' else None
    unpaid = q("SELECT COUNT(*) AS c FROM subscription_invoices WHERE tenant_id=%s AND status='Unpaid'", (tid,), one=True)['c'] if tid else 0
    return {
        'modules': tenant_modules(tid), 'all_modules': {k: v[0] for k, v in MODULES.items()},
        'plan': plan['name'] if plan else (t.get('plan_name') or None),
        'trial_days_left': trial_left, 'brand_color': t.get('brand_color'),
        'needs_onboarding': bool(t) and t.get('onboarded') is False and user.get('role') == 'Admin',
        'idle_timeout_min': int(t.get('idle_timeout_min') or 0),
        'terms_required': bool(setting('terms_text').strip()) and (u.get('terms_accepted') or '') != terms_v and user.get('role') != 'Super Admin',
        'unpaid_invoices': unpaid, 'user_email': u.get('email'), 'twofa_enabled': bool(u.get('twofa_enabled')),
        'is_owner_tenant': bool(tid) and tid == owner_tenant_id(),
        'platform_name': setting('biz_name') or 'Sky Eduworld',
        'expired': (t.get('status') or '') == 'Expired',
    }


# --------------------------------------------------------------------------- two-step login (email OTP)
def _hash_otp(code):
    return hashlib.sha256(('otp:' + code).encode()).hexdigest()


def _send_platform_email(to, subject, inner, tenant_for_branding=None):
    ex = sys.modules.get('extras')
    if not ex:
        return False, 'Email module not loaded'
    own = owner_tenant_id()
    t = ex.tenant_row(tenant_for_branding or own) if (tenant_for_branding or own) else {}
    src = own if (own and ex.email_configured(ex.tenant_row(own))) else tenant_for_branding
    if not src:
        return False, 'Email is not set up'
    return ex.send_email(src, to, subject, ex.email_shell(t or {}, inner), 'system')


def login_second_factor(user):
    """Returns a response when an OTP is needed, or None to continue the normal login."""
    t = q("SELECT require_2fa FROM tenants WHERE id=%s", (user.get('tenant_id'),), one=True) if user.get('tenant_id') else None
    u = q("SELECT email, twofa_enabled FROM users WHERE id=%s", (user['id'],), one=True) or {}
    need = bool(u.get('twofa_enabled')) or (bool((t or {}).get('require_2fa')) and user.get('role') in ('Admin', 'Super Admin'))
    if not need:
        return None
    email = (u.get('email') or '').strip()
    if not email:
        return None  # cannot send a code; Settings warns the admin to add an email
    code = f"{secrets.randbelow(1000000):06d}"
    token = secrets.token_urlsafe(24)
    q("UPDATE users SET otp_hash=%s, otp_expires=NOW() + INTERVAL '10 minutes', otp_token=%s, otp_attempts=0 WHERE id=%s",
      (_hash_otp(code), token, user['id']), commit=True)
    ok, err = _send_platform_email(email, 'Your sign-in code', f"<p>Your sign-in code is</p><p style='font-size:28px;font-weight:800;letter-spacing:6px'>{code}</p><p>It is valid for 10 minutes. If you did not try to sign in, change your password.</p>", user.get('tenant_id'))
    if not ok:
        return None  # email failed: do not lock the user out
    masked = re.sub(r'(^.).*(@.*$)', r'\1•••\2', email)
    return jsonify({'otp_required': True, 'otp_token': token, 'sent_to': masked})


@saas_bp.route('/api/login/verify-otp', methods=['POST'])
def verify_otp():
    d = request.json or {}
    token, code = (d.get('otp_token') or '').strip(), re.sub(r'\D', '', d.get('code') or '')
    if not token or len(code) != 6:
        return jsonify({'error': 'Enter the 6-digit code'}), 400
    user = q("SELECT * FROM users WHERE otp_token=%s", (token,), one=True)
    if not user or not user.get('otp_expires') or user['otp_expires'] < datetime.now():
        return jsonify({'error': 'The code has expired. Please sign in again.'}), 401
    if (user.get('otp_attempts') or 0) >= 5:
        q("UPDATE users SET otp_token=NULL WHERE id=%s", (user['id'],), commit=True)
        return jsonify({'error': 'Too many wrong codes. Please sign in again.'}), 429
    if _hash_otp(code) != user.get('otp_hash'):
        q("UPDATE users SET otp_attempts=COALESCE(otp_attempts,0)+1 WHERE id=%s", (user['id'],), commit=True)
        return jsonify({'error': 'Incorrect code'}), 401
    q("UPDATE users SET otp_hash=NULL, otp_token=NULL, otp_expires=NULL, otp_attempts=0 WHERE id=%s", (user['id'],), commit=True)
    return core.complete_login(user, request.remote_addr or 'unknown')


# --------------------------------------------------------------------------- platform settings (owner)
@saas_bp.route('/api/platform-settings', methods=['GET', 'PUT'])
@core.login_required
@owner_only
def platform_settings():
    if request.method == 'PUT':
        d = request.json or {}
        old_terms = setting('terms_text')
        for k in PLATFORM_DEFAULTS:
            if k in d and k != 'terms_version':
                v = d[k]
                if k == 'gst_enabled':
                    v = '1' if v in (True, '1', 1, 'true') else '0'
                if k == 'gstin' and v and not re.match(r'^[0-9]{2}[A-Z0-9]{13}$', str(v).strip().upper()):
                    return jsonify({'error': 'GSTIN should be 15 characters, e.g. 09ABCDE1234F1Z5'}), 400
                q("INSERT INTO platform_settings (key,value) VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                  (k, str(v).strip().upper() if k == 'gstin' else str(v)), commit=True)
        if d.get('terms_text', old_terms) != old_terms:
            q("INSERT INTO platform_settings (key,value) VALUES ('terms_version',%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
              (datetime.now().strftime('%Y%m%d%H%M%S'),), commit=True)
        core.log_action('Edit', 'Platform Settings', None, 'Owner settings')
    return jsonify(settings_all())


# --------------------------------------------------------------------------- plans (owner)
@saas_bp.route('/api/plans', methods=['GET', 'POST'])
@core.login_required
def plans():
    if request.method == 'POST':
        if not core.is_super_admin():
            return jsonify({'error': 'Only the software owner can do this.'}), 403
        d = request.json or {}
        name = (d.get('name') or '').strip()
        if not name:
            return jsonify({'error': 'Plan name is required'}), 400
        mods = [m for m in (d.get('modules') or []) if m in MODULES]
        try:
            r = q_ret("""INSERT INTO plans (name,description,price_monthly,price_yearly,max_students,max_users,storage_limit_mb,modules,sort_order)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                      (name, d.get('description'), num(d.get('price_monthly')), num(d.get('price_yearly')), d.get('max_students') or None,
                       d.get('max_users') or None, d.get('storage_limit_mb') or None, ','.join(mods), int(d.get('sort_order') or 0)))
        except Exception:
            core.get_db().rollback()
            return jsonify({'error': 'A plan with this name already exists'}), 409
        return jsonify({'success': True, 'id': r['id']}), 201
    rows = q("SELECT * FROM plans ORDER BY sort_order, id")
    out = []
    for p in rows:
        sp = serialize(p); sp['modules'] = [m for m in (p.get('modules') or '').split(',') if m]
        sp['clients'] = q("SELECT COUNT(*) AS c FROM tenants WHERE plan_id=%s", (p['id'],), one=True)['c'] if core.is_super_admin() else None
        out.append(sp)
    return jsonify({'plans': out, 'modules': {k: v[0] for k, v in MODULES.items()}})


@saas_bp.route('/api/plans/<int:pid>', methods=['PUT', 'DELETE'])
@core.login_required
@owner_only
def plan_item(pid):
    if request.method == 'DELETE':
        if q("SELECT 1 FROM tenants WHERE plan_id=%s LIMIT 1", (pid,), one=True):
            return jsonify({'error': 'Clients are using this plan. Move them to another plan first, or mark it inactive.'}), 409
        q("DELETE FROM plans WHERE id=%s", (pid,), commit=True)
        return jsonify({'success': True})
    d = request.json or {}
    mods = [m for m in (d.get('modules') or []) if m in MODULES]
    q("""UPDATE plans SET name=%s, description=%s, price_monthly=%s, price_yearly=%s, max_students=%s, max_users=%s, storage_limit_mb=%s,
         modules=%s, is_active=%s, sort_order=%s WHERE id=%s""",
      ((d.get('name') or '').strip(), d.get('description'), num(d.get('price_monthly')), num(d.get('price_yearly')), d.get('max_students') or None,
       d.get('max_users') or None, d.get('storage_limit_mb') or None, ','.join(mods), bool(d.get('is_active', True)), int(d.get('sort_order') or 0), pid), commit=True)
    if d.get('apply_limits'):
        q("""UPDATE tenants SET max_students=%s, max_users=%s, storage_limit_mb=%s WHERE plan_id=%s""",
          (d.get('max_students') or None, d.get('max_users') or None, d.get('storage_limit_mb') or None, pid), commit=True)
    return jsonify({'success': True})


# --------------------------------------------------------------------------- per-client subscription settings (owner)
TENANT_SAAS_FIELDS = ['plan_id', 'modules_override', 'trial_end', 'billing_cycle', 'billing_amount', 'billing_email', 'billing_address', 'gstin', 'brand_color']


@saas_bp.route('/api/saas/tenants/<int:tid>', methods=['GET', 'PUT'])
@core.login_required
@owner_only
def saas_tenant(tid):
    t = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True)
    if not t:
        return jsonify({'error': 'Client not found'}), 404
    if request.method == 'PUT':
        d = request.json or {}
        plan = q("SELECT * FROM plans WHERE id=%s", (d.get('plan_id'),), one=True) if d.get('plan_id') else None
        mods = d.get('modules_override')
        mods = ','.join(m for m in mods if m in MODULES) if isinstance(mods, list) else None
        q("""UPDATE tenants SET plan_id=%s, plan_name=COALESCE(%s, plan_name), modules_override=%s, trial_end=%s, billing_cycle=%s, billing_amount=%s,
             billing_email=%s, billing_address=%s, gstin=%s WHERE id=%s""",
          (plan['id'] if plan else None, plan['name'] if plan else None, mods or None, core.parse_date_value(d.get('trial_end')),
           d.get('billing_cycle') if d.get('billing_cycle') in ('monthly', 'quarterly', 'half-yearly', 'yearly') else 'yearly',
           num(d.get('billing_amount')) or None, (d.get('billing_email') or '').strip() or None, (d.get('billing_address') or '').strip() or None,
           (d.get('gstin') or '').strip().upper() or None, tid), commit=True)
        if plan and d.get('apply_plan_limits'):
            q("UPDATE tenants SET max_students=%s, max_users=%s, storage_limit_mb=%s WHERE id=%s",
              (plan.get('max_students'), plan.get('max_users'), plan.get('storage_limit_mb'), tid), commit=True)
        if d.get('start_trial'):
            days = int(setting('trial_days') or 14)
            end = (date.today() + timedelta(days=days)).isoformat()
            q("UPDATE tenants SET status='Trial', trial_end=%s, subscription_start=CURRENT_DATE, subscription_end=%s WHERE id=%s", (end, end, tid), commit=True)
        core.log_action('Edit', 'Subscription', tid, t['name'])
        t = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True)
    out = {k: serialize(t).get(k) for k in TENANT_SAAS_FIELDS + ['name', 'status', 'subscription_end', 'max_students', 'max_users', 'storage_limit_mb', 'closure_requested_at', 'closure_reason']}
    out['modules'] = tenant_modules(tid)
    out['modules_override'] = (t.get('modules_override') or '').split(',') if t.get('modules_override') else None
    out['usage'] = usage(tid)
    return jsonify(out)


def usage(tid):
    st = q("SELECT COUNT(*) AS c FROM students WHERE tenant_id=%s", (tid,), one=True)['c']
    us = q("SELECT COUNT(*) AS c FROM users WHERE tenant_id=%s AND is_active=TRUE", (tid,), one=True)['c']
    try:
        mb = num(q("SELECT COALESCE(SUM(size),0) AS b FROM file_store WHERE tenant_id=%s", (tid,), one=True)['b']) / 1048576
    except Exception:
        core.get_db().rollback(); mb = 0
    return {'students': st, 'users': us, 'storage_mb': round(mb, 1)}


# --------------------------------------------------------------------------- invoices
CYCLE_MONTHS = {'monthly': 1, 'quarterly': 3, 'half-yearly': 6, 'yearly': 12}


def add_months(d, m):
    y, mo = d.year + (d.month - 1 + m) // 12, (d.month - 1 + m) % 12 + 1
    import calendar
    return date(y, mo, min(d.day, calendar.monthrange(y, mo)[1]))


def next_invoice_no():
    prefix = setting('invoice_prefix') or 'INV'
    y = date.today().year
    n = q("SELECT COUNT(*)+1 AS n FROM subscription_invoices WHERE EXTRACT(YEAR FROM invoice_date)=%s", (y,), one=True)['n']
    return f"{prefix}/{y}/{int(n):04d}"


def default_invoice_for(t):
    cycle = t.get('billing_cycle') or 'yearly'
    plan = q("SELECT * FROM plans WHERE id=%s", (t.get('plan_id'),), one=True) if t.get('plan_id') else None
    if t.get('billing_amount'):
        amount = num(t['billing_amount'])
    elif plan:
        amount = num(plan['price_yearly']) if cycle == 'yearly' else num(plan['price_monthly']) * CYCLE_MONTHS.get(cycle, 1)
    else:
        amount = 0
    start = (t.get('subscription_end') or date.today())
    if isinstance(start, str):
        start = date.fromisoformat(start[:10])
    if start < date.today():
        start = date.today()
    else:
        start = start + timedelta(days=1) if t.get('subscription_end') else start
    end = add_months(start, CYCLE_MONTHS.get(cycle, 12)) - timedelta(days=1)
    return {'period_from': start.isoformat(), 'period_to': end.isoformat(), 'amount': amount,
            'plan_name': plan['name'] if plan else (t.get('plan_name') or 'Subscription'), 'cycle': cycle}


def create_invoice(tid, d, auto=False):
    t = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True)
    base = default_invoice_for(t)
    amount = num(d.get('amount', base['amount']))
    discount = num(d.get('discount'))
    taxable = max(amount - discount, 0)
    gst_on = setting('gst_enabled') == '1'
    rate = num(setting('gst_rate')) if gst_on else 0
    gst = round(taxable * rate / 100, 2)
    pf = core.parse_date_value(d.get('period_from')) or base['period_from']
    pt = core.parse_date_value(d.get('period_to')) or base['period_to']
    r = q_ret("""INSERT INTO subscription_invoices (tenant_id,invoice_no,period_from,period_to,plan_name,description,amount,discount,gst_rate,gst_amount,total,status,due_date,notes,created_by)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'Unpaid',%s,%s,%s) RETURNING *""",
              (tid, next_invoice_no(), pf, pt, d.get('plan_name') or base['plan_name'],
               d.get('description') or f"{d.get('plan_name') or base['plan_name']} plan subscription",
               amount, discount, rate, gst, round(taxable + gst, 2), core.parse_date_value(d.get('due_date')) or pf, d.get('notes'),
               None if auto else session.get('user_id')))
    core.notify_tenant_admins(tid, 'New subscription invoice', f"Invoice {r['invoice_no']} for Rs. {num(r['total']):,.0f} is ready. Open Settings › My Subscription to pay.", 'info')
    return r


def mark_invoice_paid(inv, pay_mode, ref_no, paid_date=None):
    q("UPDATE subscription_invoices SET status='Paid', paid_date=%s, pay_mode=%s, ref_no=%s WHERE id=%s",
      (paid_date or date.today().isoformat(), pay_mode, ref_no, inv['id']), commit=True)
    t = q("SELECT * FROM tenants WHERE id=%s", (inv['tenant_id'],), one=True)
    cur_end = t.get('subscription_end')
    new_end = inv.get('period_to')
    if new_end and (not cur_end or new_end > cur_end):
        q("UPDATE tenants SET subscription_end=%s WHERE id=%s", (new_end, t['id']), commit=True)
    if (t.get('status') or '') in ('Expired', 'Trial', 'Read Only', 'Suspended', '') or not t.get('status'):
        q("UPDATE tenants SET status='Active' WHERE id=%s", (t['id'],), commit=True)
    try:
        q("""INSERT INTO tenant_renewals (tenant_id,renewed_by,plan_name,amount,pay_mode,payment_status,start_date,end_date,notes)
             VALUES (%s,%s,%s,%s,%s,'Paid',%s,%s,%s)""",
          (t['id'], session.get('user_id'), inv.get('plan_name'), inv.get('total'), pay_mode, inv.get('period_from'), inv.get('period_to'), f"Invoice {inv.get('invoice_no')}"), commit=True)
    except Exception:
        core.get_db().rollback()
    core.notify_tenant_admins(t['id'], 'Subscription renewed', f"Thank you. Your subscription is active till {new_end}.", 'success')


@saas_bp.route('/api/saas/tenants/<int:tid>/invoices', methods=['GET', 'POST'])
@core.login_required
@owner_only
def owner_invoices(tid):
    if not q("SELECT 1 FROM tenants WHERE id=%s", (tid,), one=True):
        return jsonify({'error': 'Client not found'}), 404
    if request.method == 'POST':
        r = create_invoice(tid, request.json or {})
        core.log_action('Add', 'Invoice', tid, r['invoice_no'])
        return jsonify(serialize(r)), 201
    t = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True)
    rows = q("SELECT * FROM subscription_invoices WHERE tenant_id=%s ORDER BY id DESC", (tid,))
    return jsonify({'invoices': [serialize(r) for r in rows], 'suggested': default_invoice_for(t),
                    'gst_enabled': setting('gst_enabled') == '1', 'gst_rate': num(setting('gst_rate'))})


@saas_bp.route('/api/saas/invoices/<int:iid>', methods=['PUT'])
@core.login_required
@owner_only
def owner_invoice_update(iid):
    inv = q("SELECT * FROM subscription_invoices WHERE id=%s", (iid,), one=True)
    if not inv:
        return jsonify({'error': 'Invoice not found'}), 404
    d = request.json or {}
    if d.get('action') == 'paid':
        if inv['status'] == 'Paid':
            return jsonify({'error': 'Invoice is already paid'}), 409
        mark_invoice_paid(inv, d.get('pay_mode') or 'Bank Transfer', d.get('ref_no'), core.parse_date_value(d.get('paid_date')))
    elif d.get('action') == 'cancel':
        q("UPDATE subscription_invoices SET status='Cancelled' WHERE id=%s AND status<>'Paid'", (iid,), commit=True)
    else:
        return jsonify({'error': 'Unknown action'}), 400
    core.log_action('Edit', 'Invoice', inv['tenant_id'], f"{inv['invoice_no']} {d.get('action')}")
    return jsonify({'success': True})


def _invoice_visible(iid):
    inv = q("SELECT * FROM subscription_invoices WHERE id=%s", (iid,), one=True)
    if not inv:
        return None
    if core.is_super_admin() or inv['tenant_id'] == core.current_tenant_id():
        return inv
    return None


@saas_bp.route('/api/subscription/invoices/<int:iid>/print')
@core.login_required
def invoice_print(iid):
    inv = _invoice_visible(iid)
    if not inv:
        return jsonify({'error': 'Invoice not found'}), 404
    t = q("SELECT * FROM tenants WHERE id=%s", (inv['tenant_id'],), one=True)
    S = settings_all()
    ex = sys.modules.get('extras')
    esc = ex.esc if ex else (lambda v: str(v or ''))
    words = amount_words
    gst = num(inv['gst_amount'])
    title = 'TAX INVOICE' if gst and S.get('gstin') else 'INVOICE'
    rows = f"<tr><td>{esc(inv['description'])}<div class='m'>Period {esc(inv['period_from'])} to {esc(inv['period_to'])}</div></td><td class='r'>{num(inv['amount']):,.2f}</td></tr>"
    if num(inv['discount']):
        rows += f"<tr><td>Discount</td><td class='r'>- {num(inv['discount']):,.2f}</td></tr>"
    if gst:
        rows += f"<tr><td>GST @ {num(inv['gst_rate']):g}%</td><td class='r'>{gst:,.2f}</td></tr>"
    status = {'Paid': '#16a34a', 'Unpaid': '#d97706', 'Cancelled': '#94a3b8'}.get(inv['status'], '#64748b')
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{esc(inv['invoice_no'])}</title>
<style>body{{font-family:Arial,sans-serif;color:#0f172a;margin:0;padding:28px}}.box{{max-width:780px;margin:auto}}.top{{display:flex;justify-content:space-between;border-bottom:3px solid #1a6cf6;padding-bottom:14px}}
h1{{font-size:22px;margin:0;color:#1a6cf6}}.m{{color:#64748b;font-size:12px;margin-top:2px}}table{{width:100%;border-collapse:collapse;margin-top:18px;font-size:14px}}th,td{{padding:9px 10px;border-bottom:1px solid #e2e8f0;text-align:left}}
th{{background:#f8fafc;font-size:12px;text-transform:uppercase;color:#64748b}}.r{{text-align:right}}.tot td{{font-weight:800;font-size:16px;border-top:2px solid #0f172a}}.cols{{display:flex;gap:30px;margin-top:18px;font-size:13px}}.cols div{{flex:1}}
.st{{display:inline-block;padding:3px 10px;border-radius:99px;color:#fff;background:{status};font-size:12px;font-weight:700}}@media print{{.np{{display:none}}}}</style></head><body><div class="box">
<div class="top"><div><h1>{esc(S.get('biz_name'))}</h1><div class="m">{esc(S.get('biz_address')).replace(chr(10), '<br>')}</div><div class="m">{esc(S.get('biz_phone'))} {esc(S.get('biz_email'))}</div>
{('<div class="m">GSTIN: <b>' + esc(S['gstin']) + '</b></div>') if S.get('gstin') and S.get('gst_enabled') == '1' else ''}</div>
<div style="text-align:right"><div style="font-size:20px;font-weight:800">{title}</div><div class="m">No. <b>{esc(inv['invoice_no'])}</b></div><div class="m">Date {esc(inv['invoice_date'])}</div><div style="margin-top:6px"><span class="st">{esc(inv['status'])}</span></div></div></div>
<div class="cols"><div><div class="m">BILL TO</div><b>{esc(t['name'])}</b><div class="m">{esc(t.get('billing_address') or '').replace(chr(10), '<br>')}</div>{('<div class="m">GSTIN: ' + esc(t['gstin']) + '</div>') if t.get('gstin') else ''}<div class="m">Client code: {esc(t.get('client_code') or '-')}</div></div>
<div><div class="m">PAYMENT</div>{('UPI: <b>' + esc(S['upi_id']) + '</b><br>') if S.get('upi_id') else ''}<span class="m">{esc(S.get('bank_details') or '').replace(chr(10), '<br>')}</span>{('<div class="m">Paid on ' + esc(inv['paid_date']) + ' · ' + esc(inv.get('pay_mode') or '') + ' ' + esc(inv.get('ref_no') or '') + '</div>') if inv['status'] == 'Paid' else ''}</div></div>
<table><tr><th>Description</th><th class="r">Amount (Rs.)</th></tr>{rows}<tr class="tot"><td>Total</td><td class="r">{num(inv['total']):,.2f}</td></tr></table>
<p class="m">Amount in words: {esc(words(inv['total']))}</p><p class="m">This is a computer generated invoice.</p>
<button class="np" onclick="window.print()" style="padding:10px 18px;border:0;border-radius:8px;background:#1a6cf6;color:#fff;font-weight:700;cursor:pointer">Print / Save as PDF</button></div></body></html>"""
    return Response(html, mimetype='text/html')


# --------------------------------------------------------------------------- client: My Subscription
@saas_bp.route('/api/subscription')
@core.login_required
def my_subscription():
    tid = core.current_tenant_id()
    t = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True)
    if not t:
        return jsonify({'error': 'Account not found'}), 404
    plan = q("SELECT * FROM plans WHERE id=%s", (t.get('plan_id'),), one=True) if t.get('plan_id') else None
    end = t.get('subscription_end')
    invs = q("SELECT * FROM subscription_invoices WHERE tenant_id=%s AND status<>'Cancelled' ORDER BY id DESC LIMIT 50", (tid,))
    pays = q("SELECT * FROM subscription_payments WHERE tenant_id=%s ORDER BY id DESC LIMIT 20", (tid,))
    S = settings_all()
    return jsonify({
        'name': t['name'], 'client_code': t.get('client_code'), 'status': t.get('status') or 'Active',
        'plan': plan['name'] if plan else (t.get('plan_name') or 'Custom'), 'billing_cycle': t.get('billing_cycle'),
        'subscription_start': serialize(t).get('subscription_start'), 'subscription_end': serialize(t).get('subscription_end'),
        'days_left': (end - date.today()).days if end else None, 'trial_end': serialize(t).get('trial_end'),
        'limits': {'students': t.get('max_students'), 'users': t.get('max_users'), 'storage_mb': t.get('storage_limit_mb')},
        'usage': usage(tid), 'modules': tenant_modules(tid), 'all_modules': {k: v[0] for k, v in MODULES.items()},
        'invoices': [serialize(r) for r in invs], 'payments': [serialize(r) for r in pays],
        'pay_to': {'upi_id': S.get('upi_id'), 'upi_name': S.get('upi_name') or S.get('biz_name'), 'bank_details': S.get('bank_details'), 'name': S.get('biz_name')},
        'closure_requested_at': serialize(t).get('closure_requested_at'),
        'is_owner_tenant': tid == owner_tenant_id(),
    })


@saas_bp.route('/api/subscription/payments', methods=['POST'])
@core.login_required
def subscription_pay():
    if not core.is_admin():
        return jsonify({'error': 'Only an Admin can pay the subscription.'}), 403
    tid = core.current_tenant_id()
    d = request.json or {}
    inv = q("SELECT * FROM subscription_invoices WHERE id=%s AND tenant_id=%s AND status='Unpaid'", (d.get('invoice_id'), tid), one=True)
    if not inv:
        return jsonify({'error': 'Choose an unpaid invoice'}), 400
    utr = re.sub(r'\s', '', d.get('utr') or '')
    if not re.match(r'^[A-Za-z0-9\-/]{6,30}$', utr):
        return jsonify({'error': 'Enter the UTR / transaction ID of your payment'}), 400
    if q("SELECT 1 FROM subscription_payments WHERE LOWER(utr)=LOWER(%s) AND status<>'Rejected'", (utr,), one=True):
        return jsonify({'error': 'This UTR has already been submitted'}), 409
    r = q_ret("""INSERT INTO subscription_payments (tenant_id,invoice_id,amount,utr,pay_date,note,submitted_by)
                 VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
              (tid, inv['id'], num(d.get('amount')) or num(inv['total']), utr, core.parse_date_value(d.get('pay_date')) or date.today().isoformat(),
               (d.get('note') or '').strip()[:300] or None, session['user_id']))
    for u in q("SELECT id FROM users WHERE role='Super Admin' AND is_active=TRUE"):
        core.notify_user(u['id'], 'Subscription payment to verify', f"{q('SELECT name FROM tenants WHERE id=%s', (tid,), one=True)['name']} paid invoice {inv['invoice_no']} (UTR {utr}).", 'warning')
    return jsonify({'success': True, 'id': r['id']}), 201


@saas_bp.route('/api/saas/payments')
@core.login_required
@owner_only
def owner_payments():
    st = request.args.get('status', 'Pending')
    rows = q("""SELECT sp.*, t.name AS tenant_name, t.client_code, i.invoice_no, i.total AS invoice_total
                FROM subscription_payments sp JOIN tenants t ON t.id=sp.tenant_id LEFT JOIN subscription_invoices i ON i.id=sp.invoice_id
                WHERE (%s='all' OR sp.status=%s) ORDER BY sp.id DESC LIMIT 200""", (st, st))
    return jsonify([serialize(r) for r in rows])


@saas_bp.route('/api/saas/payments/<int:pid>', methods=['POST'])
@core.login_required
@owner_only
def owner_payment_decide(pid):
    p = q("SELECT * FROM subscription_payments WHERE id=%s", (pid,), one=True)
    if not p or p['status'] != 'Pending':
        return jsonify({'error': 'Payment not found or already decided'}), 404
    d = request.json or {}
    if d.get('action') == 'approve':
        inv = q("SELECT * FROM subscription_invoices WHERE id=%s", (p['invoice_id'],), one=True)
        if inv and inv['status'] == 'Unpaid':
            mark_invoice_paid(inv, 'UPI', p['utr'], p.get('pay_date'))
        q("UPDATE subscription_payments SET status='Approved', decided_by=%s, decided_at=NOW() WHERE id=%s", (session['user_id'], pid), commit=True)
    elif d.get('action') == 'reject':
        reason = (d.get('remarks') or '').strip()
        if not reason:
            return jsonify({'error': 'Give a reason'}), 400
        q("UPDATE subscription_payments SET status='Rejected', remarks=%s, decided_by=%s, decided_at=NOW() WHERE id=%s", (reason, session['user_id'], pid), commit=True)
        core.notify_tenant_admins(p['tenant_id'], 'Subscription payment not verified', f"UTR {p['utr']}: {reason}", 'warning')
    else:
        return jsonify({'error': 'Unknown action'}), 400
    return jsonify({'success': True})


# --------------------------------------------------------------------------- daily: renewal invoices + expiry reminders
def run_daily():
    with core.app.app_context():
        try:
            days_inv = int(setting('renewal_invoice_days') or 15)
            own = owner_tenant_id()
            for t in q("""SELECT * FROM tenants WHERE subscription_end IS NOT NULL AND id<>%s
                          AND COALESCE(status,'Active') NOT IN ('Inactive','Closed','Blocked')""", (own or 0,)):
                left = (t['subscription_end'] - date.today()).days
                # renewal invoice once, N days before expiry (only when a price is known)
                if 0 <= left <= days_inv and (t.get('plan_id') or t.get('billing_amount')) and not q(
                        "SELECT 1 FROM subscription_invoices WHERE tenant_id=%s AND status<>'Cancelled' AND period_from > %s", (t['id'], t['subscription_end']), one=True):
                    if default_invoice_for(t)['amount'] > 0:
                        create_invoice(t['id'], {}, auto=True)
                if left in (15, 7, 3, 1, 0):
                    msg = f"Your subscription ends {'today' if left == 0 else 'in ' + str(left) + ' day(s)'} ({t['subscription_end']}). Renew from Settings › My Subscription."
                    core.notify_tenant_admins(t['id'], 'Subscription renewal', msg, 'warning')
                    to = t.get('billing_email') or (q("SELECT email FROM users WHERE tenant_id=%s AND role='Admin' AND COALESCE(email,'')<>'' ORDER BY id LIMIT 1", (t['id'],), one=True) or {}).get('email')
                    if to:
                        _send_platform_email(to, 'Subscription renewal reminder', f"<p>Dear {t['name']},</p><p>{msg}</p>")
                if (t.get('status') or '') == 'Trial' and t.get('trial_end') and (t['trial_end'] - date.today()).days in (3, 1):
                    core.notify_tenant_admins(t['id'], 'Trial ending', f"Your free trial ends on {t['trial_end']}.", 'warning')
        except Exception as ex:
            print('saas daily failed:', ex)


@saas_bp.route('/api/subscription/daily', methods=['POST'])
@core.login_required
def subscription_daily():
    today = date.today().isoformat()
    cur = q("SELECT value FROM platform_settings WHERE key='_last_daily'", one=True)
    if cur and cur['value'] == today:
        return jsonify({'started': False})
    q("INSERT INTO platform_settings (key,value) VALUES ('_last_daily',%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (today,), commit=True)
    threading.Thread(target=run_daily, daemon=True).start()
    return jsonify({'started': True})


# --------------------------------------------------------------------------- owner dashboard
@saas_bp.route('/api/saas/overview')
@core.login_required
@owner_only
def owner_overview():
    own = owner_tenant_id() or 0
    ts = q("SELECT t.*, p.name AS plan FROM tenants t LEFT JOIN plans p ON p.id=t.plan_id WHERE t.id<>%s", (own,))
    today = date.today()
    mrr = 0.0
    for t in ts:
        if (t.get('status') or 'Active') in ('Active',):
            inv = default_invoice_for(t)
            mrr += inv['amount'] / CYCLE_MONTHS.get(inv['cycle'], 12)
    last = {r['tenant_id']: r['l'] for r in q("SELECT tenant_id, MAX(last_login) AS l FROM users GROUP BY tenant_id")}
    return jsonify({
        'clients': len(ts), 'active': sum(1 for t in ts if (t.get('status') or 'Active') == 'Active'),
        'trial': sum(1 for t in ts if t.get('status') == 'Trial'), 'expired': sum(1 for t in ts if t.get('status') == 'Expired'),
        'expiring_30': [{'id': t['id'], 'name': t['name'], 'end': t['subscription_end'].isoformat()} for t in ts if t.get('subscription_end') and 0 <= (t['subscription_end'] - today).days <= 30],
        'inactive_15': [{'id': t['id'], 'name': t['name']} for t in ts if not last.get(t['id']) or (datetime.now() - last[t['id']]).days > 15],
        'mrr': round(mrr, 2), 'pending_payments': q("SELECT COUNT(*) AS c FROM subscription_payments WHERE status='Pending'", one=True)['c'],
        'unpaid_total': num(q("SELECT COALESCE(SUM(total),0) AS s FROM subscription_invoices WHERE status='Unpaid'", one=True)['s']),
        'closure_requests': [{'id': t['id'], 'name': t['name'], 'at': str(t['closure_requested_at'])[:10], 'reason': t.get('closure_reason')} for t in ts if t.get('closure_requested_at')],
    })


# --------------------------------------------------------------------------- client admin: company, security, onboarding
@saas_bp.route('/api/company-profile', methods=['GET', 'PUT'])
@core.login_required
def company_profile():
    tid = core.current_tenant_id()
    if request.method == 'PUT':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can change the company profile.'}), 403
        d = request.json or {}
        color = (d.get('brand_color') or '').strip()
        if color and not re.match(r'^#[0-9A-Fa-f]{6}$', color):
            return jsonify({'error': 'Choose a valid colour'}), 400
        logo = (d.get('logo_url') or '').strip()
        if logo and not re.match(r'^https?://', logo):
            return jsonify({'error': 'Logo URL must start with http:// or https://'}), 400
        q("""UPDATE tenants SET logo_url=%s, letterhead_text=%s, brand_color=%s, billing_address=%s, billing_email=%s, gstin=%s WHERE id=%s""",
          (logo or None, (d.get('letterhead_text') or '').strip() or None, color or None, (d.get('billing_address') or '').strip() or None,
           (d.get('billing_email') or '').strip() or None, (d.get('gstin') or '').strip().upper() or None, tid), commit=True)
        core.log_action('Edit', 'Settings', tid, 'Company profile')
    t = q("SELECT name, client_code, logo_url, letterhead_text, brand_color, billing_address, billing_email, gstin FROM tenants WHERE id=%s", (tid,), one=True) or {}
    return jsonify(serialize(t))


@saas_bp.route('/api/security-settings', methods=['GET', 'PUT'])
@core.login_required
def security_settings():
    tid = core.current_tenant_id()
    if request.method == 'PUT':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can change security settings.'}), 403
        d = request.json or {}
        try:
            n = max(6, min(int(d.get('password_min_len') or 8), 32)); idle = max(0, min(int(d.get('idle_timeout_min') or 0), 720))
        except (TypeError, ValueError):
            return jsonify({'error': 'Enter valid numbers'}), 400
        q("UPDATE tenants SET require_2fa=%s, password_min_len=%s, idle_timeout_min=%s WHERE id=%s", (bool(d.get('require_2fa')), n, idle, tid), commit=True)
        core.log_action('Edit', 'Settings', tid, 'Security settings')
    t = q("SELECT require_2fa, password_min_len, idle_timeout_min FROM tenants WHERE id=%s", (tid,), one=True) or {}
    no_email = q("SELECT COUNT(*) AS c FROM users WHERE tenant_id=%s AND role IN ('Admin','Super Admin') AND is_active=TRUE AND COALESCE(email,'')=''", (tid,), one=True)['c']
    ex = sys.modules.get('extras')
    email_ready = False
    try:
        own = owner_tenant_id()
        email_ready = bool(ex and ((own and ex.email_configured(ex.tenant_row(own))) or ex.email_configured(ex.tenant_row(tid))))
    except Exception:
        pass
    return jsonify({**serialize(t), 'admins_without_email': no_email, 'email_ready': email_ready})


@saas_bp.route('/api/users/<int:uid>/email', methods=['PUT'])
@core.login_required
def user_email(uid):
    target = q("SELECT id, tenant_id FROM users WHERE id=%s", (uid,), one=True)
    if not target or (uid != session['user_id'] and not (core.is_admin() and core.ensure_tenant_access(target.get('tenant_id')))):
        return jsonify({'error': 'User not found'}), 404
    d = request.json or {}
    em = (d.get('email') or '').strip().lower()
    if em and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', em):
        return jsonify({'error': 'Enter a valid email'}), 400
    q("UPDATE users SET email=%s, twofa_enabled=%s WHERE id=%s", (em or None, bool(d.get('twofa_enabled')) and bool(em), uid), commit=True)
    return jsonify({'success': True})


@saas_bp.route('/api/onboarding', methods=['GET', 'POST'])
@core.login_required
def onboarding():
    tid = core.current_tenant_id()
    if request.method == 'POST':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can finish setup.'}), 403
        q("UPDATE tenants SET onboarded=TRUE WHERE id=%s", (tid,), commit=True)
        return jsonify({'success': True})
    t = q("SELECT logo_url, letterhead_text FROM tenants WHERE id=%s", (tid,), one=True) or {}
    c = lambda sql: q(sql, (tid,), one=True)['c']
    steps = [
        {'key': 'profile', 'title': 'Company profile and logo', 'done': bool(t.get('logo_url') or t.get('letterhead_text'))},
        {'key': 'universities', 'title': 'Add your universities', 'done': c("SELECT COUNT(*) AS c FROM universities WHERE tenant_id=%s") > 0},
        {'key': 'masters', 'title': 'Check courses and fee types', 'done': c("SELECT COUNT(*) AS c FROM courses WHERE tenant_id=%s") > 0},
        {'key': 'staff', 'title': 'Add your staff', 'done': c("SELECT COUNT(*) AS c FROM users WHERE tenant_id=%s") > 1},
        {'key': 'students', 'title': 'Add or import students', 'done': c("SELECT COUNT(*) AS c FROM students WHERE tenant_id=%s") > 0},
        {'key': 'payments', 'title': 'Set UPI and email', 'done': bool((q("SELECT upi_id, smtp_user FROM tenants WHERE id=%s", (tid,), one=True) or {}).get('upi_id'))},
    ]
    return jsonify({'steps': steps, 'done': sum(1 for s in steps if s['done']), 'total': len(steps)})


# --------------------------------------------------------------------------- terms
@saas_bp.route('/api/terms', methods=['GET', 'POST'])
@core.login_required
def terms():
    if request.method == 'POST':
        q("UPDATE users SET terms_accepted=%s WHERE id=%s", (setting('terms_version'), session['user_id']), commit=True)
        return jsonify({'success': True})
    return jsonify({'text': setting('terms_text'), 'version': setting('terms_version'), 'by': setting('biz_name')})


# --------------------------------------------------------------------------- account closure
@saas_bp.route('/api/subscription/close-request', methods=['POST'])
@core.login_required
def close_request():
    if not core.is_admin() or core.is_super_admin():
        return jsonify({'error': 'Only the client Admin can request closure.'}), 403
    tid = core.current_tenant_id()
    reason = ((request.json or {}).get('reason') or '').strip()[:500]
    q("UPDATE tenants SET closure_requested_at=NOW(), closure_reason=%s WHERE id=%s", (reason or None, tid), commit=True)
    name = q("SELECT name FROM tenants WHERE id=%s", (tid,), one=True)['name']
    for u in q("SELECT id FROM users WHERE role='Super Admin' AND is_active=TRUE"):
        core.notify_user(u['id'], 'Account closure requested', f"{name} asked to close their account. {reason}", 'warning')
    core.log_action('Request', 'Account Closure', tid, reason)
    return jsonify({'success': True})


@saas_bp.route('/api/saas/tenants/<int:tid>/purge', methods=['POST'])
@core.login_required
@owner_only
def purge_tenant(tid):
    """Permanently delete every record of one client (after they asked to close and took their backup)."""
    t = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True)
    if not t:
        return jsonify({'error': 'Client not found'}), 404
    if tid == owner_tenant_id() or tid == session.get('tenant_id'):
        return jsonify({'error': 'Your own account cannot be purged'}), 400
    confirm = ((request.json or {}).get('confirm') or '').strip()
    if confirm != (t.get('client_code') or t['name']):
        return jsonify({'error': 'Type the client code exactly to confirm'}), 400
    remove = bool((request.json or {}).get('remove_client'))
    tables = [r['table_name'] for r in q("""SELECT DISTINCT c.table_name FROM information_schema.columns c
                                            JOIN information_schema.tables tb ON tb.table_name=c.table_name AND tb.table_schema=c.table_schema
                                            WHERE c.column_name='tenant_id' AND c.table_schema='public' AND tb.table_type='BASE TABLE'""")]
    keep = {'tenants', 'subscription_invoices', 'subscription_payments', 'tenant_renewals'}  # owner's own billing history stays
    pending = [tb for tb in tables if tb not in keep]
    fks = q("""SELECT cl.relname AS child, att.attname AS col, pl.relname AS parent FROM pg_constraint c
               JOIN pg_class cl ON cl.oid=c.conrelid JOIN pg_class pl ON pl.oid=c.confrelid
               JOIN pg_attribute att ON att.attrelid=c.conrelid AND att.attnum=c.conkey[1]
               WHERE c.contype='f'""")
    deleted = {}; last_err = {}
    conn = core.get_db(); cur = conn.cursor()
    try:
        for _ in range(8):
            progress = False
            for tb in list(pending):
                cur.execute('SAVEPOINT p_tb')
                try:
                    # rows in tables without tenant_id that point at this client's rows (notifications, logs ...)
                    for fk in fks:
                        if fk['parent'] != tb:
                            continue
                        sub = f'SELECT id FROM "{tb}" WHERE tenant_id=%s'
                        if fk['child'] in tables:
                            # rows kept elsewhere (other clients, logs without a client) that still point here: unlink them
                            cur.execute('SAVEPOINT p_nl')
                            try:
                                if fk['child'] in keep:
                                    cur.execute(f'UPDATE "{fk["child"]}" SET "{fk["col"]}"=NULL WHERE "{fk["col"]}" IN ({sub})', (tid,))
                                else:
                                    cur.execute(f'UPDATE "{fk["child"]}" SET "{fk["col"]}"=NULL WHERE "{fk["col"]}" IN ({sub}) AND tenant_id IS DISTINCT FROM %s', (tid, tid))
                                cur.execute('RELEASE SAVEPOINT p_nl')
                            except Exception:
                                cur.execute('ROLLBACK TO SAVEPOINT p_nl')
                            continue
                        cur.execute('SAVEPOINT p_ch')
                        try:
                            cur.execute(f'DELETE FROM "{fk["child"]}" WHERE "{fk["col"]}" IN ({sub})', (tid,))
                            cur.execute('RELEASE SAVEPOINT p_ch')
                        except Exception:
                            cur.execute('ROLLBACK TO SAVEPOINT p_ch')
                            cur.execute(f'UPDATE "{fk["child"]}" SET "{fk["col"]}"=NULL WHERE "{fk["col"]}" IN ({sub})', (tid,))
                    cur.execute(f'DELETE FROM "{tb}" WHERE tenant_id=%s', (tid,))
                    deleted[tb] = cur.rowcount
                    cur.execute('RELEASE SAVEPOINT p_tb')
                    pending.remove(tb); progress = True
                except Exception as ex_tb:
                    cur.execute('ROLLBACK TO SAVEPOINT p_tb'); last_err[tb] = str(ex_tb).split('\n')[0][:160]
            if not pending or not progress:
                break
        if pending:
            raise RuntimeError('could not delete from ' + ', '.join(f"{t} ({last_err.get(t, '')})" for t in pending))
        if remove:
            for tb in keep - {'tenants'}:
                try:
                    cur.execute('SAVEPOINT p_keep'); cur.execute(f'DELETE FROM "{tb}" WHERE tenant_id=%s', (tid,)); cur.execute('RELEASE SAVEPOINT p_keep')
                except Exception:
                    cur.execute('ROLLBACK TO SAVEPOINT p_keep')
            cur.execute("DELETE FROM tenants WHERE id=%s", (tid,))
        else:
            cur.execute("UPDATE tenants SET status='Closed', notes=COALESCE(notes,'') || %s WHERE id=%s", (f"\nData purged on {date.today()}", tid))
        conn.commit()
    except Exception as ex:
        conn.rollback()
        return jsonify({'error': f'Purge failed, nothing was deleted: {str(ex)[:200]}'}), 500
    core.log_action('Delete' if remove else 'Purge', 'Tenant', tid, f"{t['name']}: {sum(deleted.values())} records" + (' (client removed)' if remove else ''))
    return jsonify({'success': True, 'deleted': deleted, 'removed': remove})


# --------------------------------------------------------------------------- public branding (student / partner portals)
@saas_bp.route('/api/public/branding')
def public_branding():
    code = (request.args.get('c') or '').strip()
    t = q("SELECT name, logo_url, brand_color FROM tenants WHERE LOWER(client_code)=LOWER(%s)", (code,), one=True) if code else None
    if not t:
        return jsonify({'name': None})
    return jsonify(serialize(t))


# --------------------------------------------------------------------------- owner: client login details + password reset
@saas_bp.route('/api/saas/tenants/<int:tid>/logins')
@core.login_required
@owner_only
def tenant_logins(tid):
    t = q("SELECT id, name, client_code, billing_email FROM tenants WHERE id=%s", (tid,), one=True)
    if not t:
        return jsonify({'error': 'Client not found'}), 404
    users = q("""SELECT id, username, full_name, role, email, is_active, last_login FROM users WHERE tenant_id=%s
                 ORDER BY (role='Admin') DESC, id""", (tid,))
    return jsonify({'client': serialize(t), 'users': [serialize(u) for u in users]})


@saas_bp.route('/api/saas/tenants/<int:tid>/admin', methods=['POST'])
@core.login_required
@owner_only
def create_tenant_admin(tid):
    """Owner creates the client's first (or another) Admin login in one step.
    Blank password = the admin's 10-digit mobile number."""
    t = q("SELECT id, name, client_code FROM tenants WHERE id=%s", (tid,), one=True)
    if not t:
        return jsonify({'error': 'Client not found'}), 404
    d = request.json or {}
    name = (d.get('full_name') or '').strip()
    username = (d.get('username') or '').strip()
    email = (d.get('email') or '').strip().lower()
    mobile = re.sub(r'\D', '', d.get('mobile') or '')[-10:]
    pw = (d.get('password') or '').strip()
    if not name:
        return jsonify({'error': 'Enter the admin name'}), 400
    if not username or not re.match(r'^[A-Za-z0-9._@-]{3,40}$', username):
        return jsonify({'error': 'Username must be 3-40 letters or numbers (no spaces)'}), 400
    if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
        return jsonify({'error': 'Enter a valid email'}), 400
    if d.get('mobile') and len(mobile) != 10:
        return jsonify({'error': 'Enter a 10-digit mobile number'}), 400
    default_pw = False
    if not pw:
        if not mobile:
            return jsonify({'error': 'Enter a password, or a mobile number to use as the password'}), 400
        pw, default_pw = mobile, True
    else:
        pe = password_policy_error(tid, pw)
        if pe:
            return jsonify({'error': pe}), 400
    if q("SELECT 1 FROM users WHERE LOWER(username)=LOWER(%s)", (username,), one=True):
        return jsonify({'error': 'This username is already taken. Choose another.'}), 409
    lim = core.check_tenant_limit(tid, 'users')
    if lim:
        return jsonify({'error': lim}), 403
    u = q_ret("INSERT INTO users (tenant_id, username, password, full_name, role, is_active, email) VALUES (%s,%s,%s,%s,'Admin',TRUE,%s) RETURNING id",
              (tid, username, core.hash_pw(pw), name[:120], email or None))
    core.log_action('Add', 'User', u['id'], f"Client admin {username} for {t['name']}")
    return jsonify({'success': True, 'id': u['id'], 'username': username, 'password': pw, 'password_is_mobile': default_pw,
                    'client_code': t.get('client_code')}), 201


def _temp_password():
    return ''.join(secrets.choice('ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz') for _ in range(5)) + str(secrets.randbelow(900) + 100)


@saas_bp.route('/api/saas/users/<int:uid>/reset-password', methods=['POST'])
@core.login_required
@owner_only
def owner_reset_password(uid):
    u = q("SELECT id, username, full_name, email, tenant_id FROM users WHERE id=%s", (uid,), one=True)
    if not u:
        return jsonify({'error': 'User not found'}), 404
    if uid == session.get('user_id'):
        return jsonify({'error': 'Change your own password from Settings.'}), 400
    pw = ((request.json or {}).get('password') or '').strip() or _temp_password()
    err = password_policy_error(u['tenant_id'], pw)
    if err:
        return jsonify({'error': err}), 400
    q("UPDATE users SET password=%s, session_token=NULL, failed_logins=0 WHERE id=%s", (core.hash_pw(pw), uid), commit=True)
    try:
        q("UPDATE active_sessions SET is_active=FALSE WHERE user_id=%s", (uid,), commit=True)
    except Exception:
        core.get_db().rollback()
    emailed = False
    if (request.json or {}).get('send_email') and u.get('email'):
        t = q("SELECT client_code FROM tenants WHERE id=%s", (u['tenant_id'],), one=True) or {}
        emailed, _ = _send_platform_email(u['email'], 'Your new password',
            f"<p>Dear {u['full_name'] or u['username']},</p><p>Your password has been reset.</p><p>Client code: <b>{t.get('client_code') or '-'}</b><br>Username: <b>{u['username']}</b><br>Password: <b>{pw}</b></p><p>Please change it after signing in (Settings › Change Password).</p>", u['tenant_id'])
    core.log_action('Reset Password', 'User', uid, u['username'])
    return jsonify({'success': True, 'username': u['username'], 'password': pw, 'emailed': bool(emailed)})


# --------------------------------------------------------------------------- self-service: forgot password (email code)
def _mask(em):
    return re.sub(r'(^.).*(@.*$)', r'\1•••\2', em or '')


@saas_bp.route('/api/password/forgot', methods=['POST'])
def forgot_password():
    d = request.json or {}
    ip = request.remote_addr or 'unknown'
    if core._ip_rate_limited(ip):
        return jsonify({'error': 'Too many attempts. Please wait a minute and try again.'}), 429
    code_ = (d.get('client_code') or '').strip(); uname = (d.get('username') or '').strip()
    if not code_ and not uname:
        return jsonify({'error': 'Enter your client code or username'}), 400
    sql = "SELECT u.* FROM users u LEFT JOIN tenants t ON t.id=u.tenant_id WHERE u.is_active=TRUE"
    params = []
    if code_:
        sql += " AND LOWER(t.client_code)=LOWER(%s)"; params.append(code_)
    if uname:
        sql += " AND LOWER(u.username)=LOWER(%s)"; params.append(uname)
    else:
        sql += " AND u.role IN ('Admin','Super Admin')"
    user = q(sql + " ORDER BY (u.role='Super Admin') DESC, u.id LIMIT 1", params, one=True)
    generic = {'success': True, 'message': 'If the account has an email address, a code has been sent to it.'}
    if not user:
        return jsonify(generic)
    email = (user.get('email') or '').strip()
    if not email:
        return jsonify({'success': False, 'no_email': True,
                        'message': 'No email address is saved for this account. Please contact your software provider to reset your password.'})
    otp = f"{secrets.randbelow(1000000):06d}"; token = secrets.token_urlsafe(24)
    q("UPDATE users SET otp_hash=%s, otp_expires=NOW() + INTERVAL '15 minutes', otp_token=%s, otp_attempts=0 WHERE id=%s",
      (_hash_otp('reset' + otp), token, user['id']), commit=True)
    ok, _ = _send_platform_email(email, 'Reset your password',
        f"<p>Use this code to set a new password for <b>{user['username']}</b>:</p><p style='font-size:28px;font-weight:800;letter-spacing:6px'>{otp}</p><p>It is valid for 15 minutes. If you did not ask for this, ignore this email.</p>", user.get('tenant_id'))
    if not ok:
        return jsonify({'success': False, 'message': 'The email could not be sent. Please contact your software provider to reset your password.'})
    return jsonify({'success': True, 'reset_token': token, 'sent_to': _mask(email), 'username': user['username'],
                    'message': f'A 6-digit code has been sent to {_mask(email)}.'})


@saas_bp.route('/api/password/reset', methods=['POST'])
def reset_password_with_code():
    d = request.json or {}
    token = (d.get('reset_token') or '').strip(); code_ = re.sub(r'\D', '', d.get('code') or ''); pw = d.get('new_password') or ''
    user = q("SELECT * FROM users WHERE otp_token=%s", (token,), one=True) if token else None
    if not user or not user.get('otp_expires') or user['otp_expires'] < datetime.now():
        return jsonify({'error': 'The code has expired. Please start again.'}), 400
    if (user.get('otp_attempts') or 0) >= 5:
        q("UPDATE users SET otp_token=NULL WHERE id=%s", (user['id'],), commit=True)
        return jsonify({'error': 'Too many wrong codes. Please start again.'}), 429
    if _hash_otp('reset' + code_) != user.get('otp_hash'):
        q("UPDATE users SET otp_attempts=COALESCE(otp_attempts,0)+1 WHERE id=%s", (user['id'],), commit=True)
        return jsonify({'error': 'Incorrect code'}), 400
    err = password_policy_error(user.get('tenant_id'), pw)
    if err:
        return jsonify({'error': err}), 400
    q("""UPDATE users SET password=%s, otp_hash=NULL, otp_token=NULL, otp_expires=NULL, otp_attempts=0, session_token=NULL, failed_logins=0
         WHERE id=%s""", (core.hash_pw(pw), user['id']), commit=True)
    return jsonify({'success': True, 'username': user['username'], 'message': 'Password changed. Please sign in with your new password.'})
