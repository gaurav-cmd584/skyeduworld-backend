"""
Sky Eduworld — Management System (PHASE 2 UPGRADE)
Backend: Flask + PostgreSQL
"""

import os, sys, csv, io, hashlib, uuid, json, re, secrets, time
from datetime import datetime, timedelta, date
from decimal import Decimal
from functools import wraps

from flask import Flask, request, jsonify, send_from_directory, session, Response, g
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
import psycopg2, psycopg2.extras

load_dotenv()
app = Flask(__name__, static_folder='static')

# Render/most PaaS hosts put the app behind ONE reverse proxy, so without this
# request.remote_addr is the proxy's IP for every visitor and the per-IP login
# throttle below would lock out ALL users together. Set TRUST_PROXY=0 if the
# app is ever exposed directly (no proxy) so X-Forwarded-For can't be spoofed.
if os.environ.get('TRUST_PROXY', '1') != '0':
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

IS_PRODUCTION = os.environ.get('FLASK_ENV') != 'development'
_secret_key_env = os.environ.get('SECRET_KEY')
if _secret_key_env:
    app.secret_key = _secret_key_env
else:
    # No hardcoded fallback: generate a random key each process start instead of a
    # predictable default. NOTE: sessions are invalidated on every restart/redeploy
    # unless SECRET_KEY is set in the environment - set a real SECRET_KEY in your
    # Render/production environment variables for stable sessions.
    app.secret_key = secrets.token_hex(32)
    print('WARNING: SECRET_KEY env var not set. Using a random ephemeral key for this '
          'process only. Set SECRET_KEY in your environment for stable sessions across restarts.')

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=IS_PRODUCTION,
    MAX_CONTENT_LENGTH=int(os.environ.get('MAX_UPLOAD_BYTES', 5 * 1024 * 1024)) + (1024 * 1024),  # upload size + 1MB headroom for form/JSON overhead
)

app.permanent_session_lifetime = timedelta(hours=8)
DATABASE_URL = os.environ.get('DATABASE_URL', 'postgresql://postgres:password@localhost:5432/sky_eduworld')
UPLOAD_FOLDER = os.environ.get('UPLOAD_FOLDER', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
ALLOWED = {'png','jpg','jpeg','gif','webp','pdf','doc','docx'}
MAX_UPLOAD_BYTES = int(os.environ.get('MAX_UPLOAD_BYTES', 5 * 1024 * 1024))  # 5 MB default (was 512 KB)

# ---- Login brute-force protection ----
MAX_FAILED_LOGINS = int(os.environ.get('MAX_FAILED_LOGINS', 5))
LOCKOUT_MINUTES = int(os.environ.get('LOCKOUT_MINUTES', 15))
# Lightweight in-memory per-IP throttle (defense-in-depth; per-account lockout below is
# the primary, DB-persisted protection). Resets on process restart and is per-instance
# only - fine for a single Render web service instance.
_login_attempts_by_ip = {}

def _ip_rate_limited(ip):
    now = time.time()
    window = 60.0  # seconds
    max_attempts = 20  # generous cap across all usernames from one IP per minute
    attempts = [t for t in _login_attempts_by_ip.get(ip, []) if now - t < window]
    _login_attempts_by_ip[ip] = attempts
    if len(attempts) >= max_attempts:
        return True
    attempts.append(now)
    _login_attempts_by_ip[ip] = attempts
    return False


def parse_amount(v):
    try: return float(str(v or 0).replace(',','').strip() or 0)
    except Exception: return 0.0

def parse_date_value(v):
    v = str(v or '').strip()
    if not v: return None
    for fmt in ('%Y-%m-%d','%d-%m-%Y','%d/%m/%Y','%m/%d/%Y'):
        try: return datetime.strptime(v[:10], fmt).date().isoformat()
        except Exception: pass
    return v[:10]

def split_entries(text):
    if not text: return []
    return [x.strip() for x in str(text).replace('\n',';').split(';') if x.strip()]

def parse_payment_entries(text, default_type='Tuition Fee', default_mode='Cash'):
    out=[]
    for item in split_entries(text):
        parts=[p.strip() for p in item.split('|')]
        if len(parts) >= 6:
            out.append({'date':parse_date_value(parts[0]),'fee_type':parts[1] or default_type,'amount':parse_amount(parts[2]),'mode':parts[3] or default_mode,'ref':parts[4],'remarks':parts[5]})
        elif len(parts) >= 3:
            out.append({'date':parse_date_value(parts[0]),'fee_type':default_type,'amount':parse_amount(parts[1]),'mode':default_mode,'ref':'','remarks':parts[2]})
        elif len(parts) == 1:
            out.append({'date':None,'fee_type':default_type,'amount':parse_amount(parts[0]),'mode':default_mode,'ref':'','remarks':''})
    return [x for x in out if x['amount']>0]


def collect_numbered_payments(d, prefix, count=5, default_type='Tuition Fee', default_mode='Cash'):
    out=[]
    for n in range(1,count+1):
        amt=parse_amount(d.get(f'{prefix}{n}_amount'))
        if amt<=0: continue
        out.append({'date':parse_date_value(d.get(f'{prefix}{n}_date')),'fee_type':d.get(f'{prefix}{n}_type') or default_type,'amount':amt,'mode':d.get(f'{prefix}{n}_mode') or default_mode,'ref':d.get(f'{prefix}{n}_ref') or '','remarks':d.get(f'{prefix}{n}_remarks') or ''})
    return out

def collect_numbered_university_payments(d, prefix='univ_pay', count=5, default_type='Tuition', default_mode='Cash'):
    out=[]
    for n in range(1,count+1):
        payable=parse_amount(d.get(f'{prefix}{n}_payable'))
        paid=parse_amount(d.get(f'{prefix}{n}_paid'))
        if payable<=0 and paid<=0: continue
        out.append({'date':parse_date_value(d.get(f'{prefix}{n}_date')),'fee_type':d.get(f'{prefix}{n}_type') or default_type,'payable':payable,'paid':paid,'mode':d.get(f'{prefix}{n}_mode') or default_mode,'ref':d.get(f'{prefix}{n}_ref') or '','remarks':d.get(f'{prefix}{n}_remarks') or ''})
    return out

def parse_university_entries(text, default_fee_type='Tuition Fee', default_mode='Cash'):
    out=[]
    for item in split_entries(text):
        parts=[p.strip() for p in item.split('|')]
        if len(parts) >= 7:
            out.append({'date':parse_date_value(parts[0]),'fee_type':parts[1] or default_fee_type,'payable':parse_amount(parts[2]),'paid':parse_amount(parts[3]),'mode':parts[4] or default_mode,'ref':parts[5],'remarks':parts[6]})
        elif len(parts) >= 4:
            out.append({'date':parse_date_value(parts[0]),'fee_type':parts[1] or default_fee_type,'payable':parse_amount(parts[2]),'paid':parse_amount(parts[3]),'mode':default_mode,'ref':'','remarks':''})
    return [x for x in out if x['payable']>0 or x['paid']>0]

def norm_key(v):
    return str(v or '').strip().lower().replace('*','').replace('_',' ')

def first_val(d, *keys):
    if not d: return ''
    normalized = {norm_key(k): v for k, v in d.items()}
    for key in keys:
        if key in d and str(d.get(key) or '').strip() != '':
            return d.get(key)
        nk = norm_key(key)
        if nk in normalized and str(normalized[nk] or '').strip() != '':
            return normalized[nk]
    return ''

def clean_row(row):
    return {str(k or '').strip().replace('*','').strip(): ('' if v is None else str(v).strip()) for k, v in (row or {}).items()}

def make_student_code(sid):
    try:
        return f"STU{int(sid):06d}"
    except Exception:
        return ''

def assign_student_code(sid):
    code = make_student_code(sid)
    if not code: return None
    q("UPDATE students SET student_code=COALESCE(NULLIF(student_code,''),%s) WHERE id=%s", (code, sid), commit=True)
    return code


def norm_import_part(v):
    return ' '.join(str(v or '').strip().lower().split())

def student_import_key(d):
    parts = [norm_import_part(d.get('name')), norm_import_part(d.get('father')), norm_import_part(d.get('course')), norm_import_part(d.get('subject')), norm_import_part(d.get('university'))]
    if any(not p for p in parts):
        return None
    return hashlib.md5('|'.join(parts).encode('utf-8')).hexdigest()


def ensure_student_import_columns():
    try:
        q("ALTER TABLE students ADD COLUMN IF NOT EXISTS import_key TEXT", commit=True)
        q("ALTER TABLE students ADD COLUMN IF NOT EXISTS student_code TEXT", commit=True)
        q("ALTER TABLE students ADD COLUMN IF NOT EXISTS external_id TEXT", commit=True)
        q("ALTER TABLE fee_installments ADD COLUMN IF NOT EXISTS fee_type TEXT", commit=True)
        q("CREATE INDEX IF NOT EXISTS idx_students_import_key ON students(import_key)", commit=True)
    except Exception:
        get_db().rollback()

def find_student_for_import(row, allow_name_match=True):
    tf, tp = tenant_filter('', include_super=True)
    sid = first_val(row, 'student_id', 'Student ID', 'ID', 'Access ID', 'Old Student ID', 'Import Student ID')
    if sid:
        sid_text = str(sid).strip()
        sid_int = sid_text[:-2] if sid_text.endswith('.0') else sid_text
        st = q("SELECT * FROM students WHERE external_id IN (%s,%s)"+tf+" ORDER BY id DESC LIMIT 1", (sid_text, sid_int, *tp), one=True)
        if st: return st
    student_code = first_val(row, 'student_code', 'Student Code', 'Auto ID', 'Code')
    if student_code:
        st = q("SELECT * FROM students WHERE UPPER(student_code)=UPPER(%s)"+tf+" ORDER BY id DESC LIMIT 1", (student_code, *tp), one=True)
        if st: return st
    mobile = first_val(row, 'mobile', 'Contact No', 'Contact', 'Phone')
    name = first_val(row, 'name', 'student_name', 'Student Name', 'Student')
    if mobile:
        st = q("SELECT * FROM students WHERE regexp_replace(COALESCE(mobile,''),'[^0-9]','','g')=regexp_replace(%s,'[^0-9]','','g')"+tf+" ORDER BY id DESC LIMIT 1", (mobile, *tp), one=True)
        if st: return st
    if allow_name_match and name:
        st = q("SELECT * FROM students WHERE LOWER(trim(name))=LOWER(trim(%s))"+tf+" ORDER BY id DESC LIMIT 1", (name, *tp), one=True)
        if st: return st
        normalized_name = ' '.join(str(name or '').split())
        st = q("SELECT * FROM students WHERE regexp_replace(LOWER(COALESCE(name,'')),'\\s+',' ','g')=LOWER(%s)"+tf+" ORDER BY id DESC LIMIT 1", (normalized_name, *tp), one=True)
        if st: return st
    return None

def allowed_file(fn): return '.' in fn and fn.rsplit('.',1)[1].lower() in ALLOWED

# ---- Upload storage -------------------------------------------------------
# Render (and most PaaS) disks are wiped on every deploy/restart, so every
# uploaded file is ALSO kept in Postgres (table file_store). The disk copy is
# just a cache: if it is missing, the file is restored from the database.
FILE_STORE_DB = os.environ.get('FILE_STORE', 'db').lower() != 'disk'

def _guess_mime(name):
    import mimetypes
    return mimetypes.guess_type(name)[0] or 'application/octet-stream'

def store_upload(file, filename, tenant_id=None):
    """Save an uploaded werkzeug FileStorage to disk + database."""
    data = file.read()
    path = os.path.join(UPLOAD_FOLDER, filename)
    with open(path, 'wb') as fh: fh.write(data)
    store_bytes(filename, data, tenant_id)
    return filename

def store_bytes(filename, data, tenant_id=None):
    if not FILE_STORE_DB: return
    try:
        q("""INSERT INTO file_store (path, tenant_id, data, mime, size) VALUES (%s,%s,%s,%s,%s)
             ON CONFLICT (path) DO UPDATE SET data=EXCLUDED.data, mime=EXCLUDED.mime, size=EXCLUDED.size""",
          (filename, tenant_id, psycopg2.Binary(data), _guess_mime(filename), len(data)), commit=True)
    except Exception as ex:
        try: get_db().rollback()
        except Exception: pass
        print('file_store save failed:', ex)

def ensure_local_file(filename):
    """Make sure uploads/<filename> exists on disk (restore from DB if needed)."""
    if not filename or '/' in filename or '\\' in filename or filename.startswith('.'): return False
    path = os.path.join(UPLOAD_FOLDER, filename)
    if os.path.exists(path): return True
    try:
        row = q("SELECT data FROM file_store WHERE path=%s", (filename,), one=True)
    except Exception:
        try: get_db().rollback()
        except Exception: pass
        row = None
    if not row or row.get('data') is None: return False
    with open(path, 'wb') as fh: fh.write(bytes(row['data']))
    return True

def send_upload(filename, **kw):
    if not ensure_local_file(filename):
        return jsonify({'error': 'File not found. It may have been removed from the server.'}), 404
    return send_from_directory(UPLOAD_FOLDER, filename, **kw)

def delete_upload(filename):
    if not filename: return
    try: os.remove(os.path.join(UPLOAD_FOLDER, filename))
    except Exception: pass
    try: q("DELETE FROM file_store WHERE path=%s", (filename,), commit=True)
    except Exception:
        try: get_db().rollback()
        except Exception: pass

def get_db():
    if 'db' not in g:
        g.db = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
        g.db.autocommit = False
    return g.db

@app.teardown_appcontext
def close_db(e=None):
    db = g.pop('db', None)
    if db: db.close()

def q(sql, params=(), one=False, commit=False):
    conn = get_db(); cur = conn.cursor(); cur.execute(sql, params)
    if commit: conn.commit(); return cur.rowcount
    if one:
        row = cur.fetchone(); return dict(row) if row else None
    return [dict(r) for r in cur.fetchall()]

def q_ret(sql, params=()):
    conn = get_db(); cur = conn.cursor(); cur.execute(sql, params)
    row = cur.fetchone(); conn.commit(); return dict(row) if row else None

def hash_pw(pw):
    """Secure salted password hash (PBKDF2 via Werkzeug)."""
    return generate_password_hash(pw)

def _legacy_sha256(pw):
    return hashlib.sha256(pw.encode()).hexdigest()

def verify_pw(stored_hash, pw):
    """Verify a password against a stored hash.
    Supports both new Werkzeug (salted PBKDF2/scrypt) hashes and legacy
    unsalted SHA-256 hashes from before this security fix, so existing users
    are not locked out. Returns True/False.
    """
    if not stored_hash or not pw:
        return False
    if stored_hash.startswith(('pbkdf2:', 'scrypt:')):
        try:
            return check_password_hash(stored_hash, pw)
        except Exception:
            return False
    # Legacy unsalted SHA-256 hash - verify against old scheme only.
    return stored_hash == _legacy_sha256(pw)

def is_legacy_hash(stored_hash):
    return bool(stored_hash) and not stored_hash.startswith(('pbkdf2:', 'scrypt:'))

# Never send these to any browser, even when a query used SELECT *.
SENSITIVE_KEYS = {'otp_hash', 'otp_token', 'student_password', 'student_session_token', 'student_failed_logins', 'student_locked_until',
                  'password', 'session_token', 'smtp_pass', 'partner_session_token'}

def serialize(row):
    out = {}
    for k, v in row.items():
        if k in SENSITIVE_KEYS: continue
        if hasattr(v,'isoformat'): out[k] = v.isoformat()
        elif isinstance(v, Decimal): out[k] = float(v)  # ints stay ints (id 2, not 2.0)
        else: out[k] = v
    return out

def log_action(action, module, record_id=None, detail=None, changes=None):
    try:
        uid = session.get('user_id')
        if not uid: return
        q("INSERT INTO activity_logs (tenant_id,user_id,action_type,module_name,record_id,detail,ip_address,changes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
          (current_tenant_id(), uid, action, module, record_id, detail, request.remote_addr or 'unknown',
           json.dumps(changes, ensure_ascii=False, default=str) if changes else None), commit=True)
    except Exception:
        try: get_db().rollback()
        except Exception: pass

def diff_rows(before, after, fields=None):
    """{field: [old, new]} for every field whose value changed (for the audit log)."""
    before, after = before or {}, after or {}
    out = {}
    for k in (fields or sorted(set(before) | set(after))):
        if k in ('created_at', 'updated_at') or k in SENSITIVE_KEYS: continue
        ov, nv = before.get(k), after.get(k)
        norm = lambda v: '' if v is None else (str(float(v)) if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) else str(v)[:10] if isinstance(v, (date, datetime)) else str(v).strip())
        if norm(ov) != norm(nv):
            out[k] = [ov if not isinstance(ov, (date, datetime, Decimal)) else str(ov), nv if not isinstance(nv, (date, datetime, Decimal)) else str(nv)]
    return out

# fee_payments with a bounced cheque never count as paid
PAID_SUM_SQL = "COALESCE((SELECT SUM(amount) FROM fee_payments WHERE student_id=%s AND COALESCE(cheque_status,'')<>'Bounced'),0)"

def record_active_session(user, token):
    try:
        ua = (request.headers.get('User-Agent') or '')[:300]
        q("""INSERT INTO active_sessions (tenant_id,user_id,session_token,ip_address,user_agent,last_seen,is_active)
             VALUES (%s,%s,%s,%s,%s,NOW(),TRUE)""",
          (user.get('tenant_id'), user.get('id'), token, request.remote_addr or 'unknown', ua), commit=True)
    except Exception: pass

def touch_active_session():
    try:
        token = session.get('session_token')
        uid = session.get('user_id')
        if token and uid:
            q("UPDATE active_sessions SET last_seen=NOW() WHERE user_id=%s AND session_token=%s AND is_active=TRUE",
              (uid, token), commit=True)
    except Exception: pass

def notify_user(uid, title, msg, ntype='info', link=None):
    try:
        recent = q("SELECT id FROM notifications WHERE user_id=%s AND title=%s AND message=%s AND created_at > NOW() - INTERVAL '24 hours' LIMIT 1", (uid,title,msg), one=True)
        if recent: return
        q("INSERT INTO notifications (user_id,title,message,type,link) VALUES (%s,%s,%s,%s,%s)",
          (uid, title, msg, ntype, link), commit=True)
    except Exception: pass

def notify_tenant_admins(tid, title, msg, ntype='info', link=None):
    try:
        for u in q("SELECT id FROM users WHERE tenant_id=%s AND role IN ('Admin','Super Admin') AND is_active=TRUE", (tid,)):
            notify_user(u['id'], title, msg, ntype, link)
    except Exception: pass

def is_super_admin(): return session.get('role') == 'Super Admin'
def is_admin(): return session.get('role') in ('Admin','Super Admin')

def current_tenant_id():
    if session.get('tenant_id'): return session.get('tenant_id')
    uid = session.get('user_id')
    if not uid: return None
    row = q("SELECT tenant_id FROM users WHERE id=%s", (uid,), one=True)
    if row and row.get('tenant_id'): return row.get('tenant_id')
    if is_super_admin():
        default_tenant = q("SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1", one=True)
        return default_tenant.get('id') if default_tenant else None
    return None

def tenant_filter(alias='', include_super=False):
    # Normal app screens must always stay inside the active tenant context.
    # Super Admin can inspect another tenant through Tenant Management support login.
    if is_super_admin() and include_super and not request.path.startswith('/api/tenants') and not request.path.startswith('/api/backup') and not request.path.startswith('/api/audit') and not request.path.startswith('/api/active-sessions') and not request.path.startswith('/api/activity-history') and not request.path.startswith('/api/login-history'):
        include_super = False
    tid = current_tenant_id()
    if not tid:
        return '', []
    p = f"{alias}." if alias else ""
    return f" AND {p}tenant_id=%s", [tid]

def ensure_tenant_access(tid):
    return is_super_admin() or (tid and int(tid) == int(current_tenant_id() or 0))

def get_user_perms(user_id):
    user_row = q("SELECT id,tenant_id,role FROM users WHERE id=%s", (user_id,), one=True)
    if user_row and user_row['role'] == 'Super Admin':
        return {p:True for p in [
            'can_add_student','can_edit_student','can_delete_student','can_save_partial_student',
            'can_view_payments','can_add_payment','can_view_fee_types','can_manage_fee_types',
            'can_view_associates','can_manage_associates',
            'can_view_references','can_manage_references',
            'can_view_documents','can_upload_document','can_issue_document','can_delete_document','can_manage_masters',
            'can_view_student_report','can_view_fee_report',
            'can_view_outstanding_report','can_view_assocref_report','can_view_leads_report',
            'can_manage_universities','can_view_all_students','can_view_accounts','can_manage_accounts','can_view_profit_report',
            'can_manage_leads','can_view_audit_logs','can_manage_users','can_download_backup','can_view_reports']}
    default_tenant = q("SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1", one=True)
    default_tenant_id = default_tenant['id'] if default_tenant else None
    if user_row and user_row['role'] == 'Admin' and user_row.get('tenant_id') and user_row.get('tenant_id') != default_tenant_id:
        return {p:True for p in [
            'can_add_student','can_edit_student','can_delete_student','can_save_partial_student',
            'can_view_payments','can_add_payment','can_view_fee_types','can_manage_fee_types',
            'can_view_associates','can_manage_associates',
            'can_view_references','can_manage_references',
            'can_view_documents','can_upload_document','can_issue_document','can_delete_document','can_manage_masters',
            'can_view_student_report','can_view_fee_report',
            'can_view_outstanding_report','can_view_assocref_report','can_view_leads_report',
            'can_manage_universities','can_view_all_students','can_view_accounts','can_manage_accounts','can_view_profit_report',
            'can_manage_leads','can_view_audit_logs','can_manage_users','can_download_backup','can_view_reports']}
    perms = q("SELECT * FROM user_permissions WHERE user_id=%s", (user_id,), one=True)
    if not perms:
        return {
            'can_add_student':True,'can_edit_student':True,'can_delete_student':False,'can_save_partial_student':False,
            'can_view_payments':True,'can_add_payment':True,'can_view_fee_types':True,'can_manage_fee_types':False,
            'can_view_associates':False,'can_manage_associates':False,
            'can_view_references':False,'can_manage_references':False,
            'can_view_documents':True,'can_upload_document':True,'can_issue_document':False,'can_delete_document':False,'can_manage_masters':False,
            'can_view_student_report':False,'can_view_fee_report':False,
            'can_view_outstanding_report':False,'can_view_assocref_report':False,'can_view_leads_report':False,
            'can_manage_universities':False,'can_view_all_students':False,
            'can_manage_leads':False,'can_view_audit_logs':False,'can_manage_users':False,'can_download_backup':False,'can_view_accounts':False,'can_manage_accounts':False,'can_view_profit_report':False,'can_view_reports':False}
    out = dict(perms)
    if out.get('can_manage_references'):
        out['can_view_references'] = True
    if out.get('can_manage_associates'):
        out['can_view_associates'] = True
    if out.get('can_manage_accounts'):
        out['can_view_accounts'] = True
    if out.get('can_manage_fee_types'):
        out['can_view_fee_types'] = True
    out['can_view_reports'] = bool(out.get('can_view_reports') or out.get('can_view_student_report') or out.get('can_view_fee_report') or out.get('can_view_outstanding_report') or out.get('can_view_assocref_report') or out.get('can_view_leads_report') or out.get('can_view_profit_report'))
    return out

def get_user_univs(user_id):
    if is_super_admin(): return []
    rows = q("SELECT u.name FROM user_universities uu JOIN universities u ON u.id=uu.university_id WHERE uu.user_id=%s AND u.tenant_id=%s", (user_id,current_tenant_id()))
    return [r['name'] for r in rows]

def student_filter(user_id, alias=''):
    p = f"{alias}." if alias else ""
    perms = get_user_perms(user_id)
    clauses, params = [], []
    if not perms.get('can_view_all_students') and not is_super_admin():
        clauses.append(f"{p}created_by = %s"); params.append(user_id)
    tf, tp = tenant_filter(alias)
    if tf:
        clauses.append(tf.replace(' AND ','',1)); params.extend(tp)
    univs = get_user_univs(user_id)
    if univs:
        ph = ','.join(['%s']*len(univs)); clauses.append(f"{p}university IN ({ph})"); params.extend(univs)
    sql = (' AND ' + ' AND '.join(clauses)) if clauses else ''
    return sql, params

def get_active_session():
    tf,tp = tenant_filter('', include_super=True)
    try:
        return q("SELECT * FROM academic_sessions WHERE is_active=TRUE"+tf+" ORDER BY id DESC LIMIT 1", tp, one=True)
    except Exception:
        try: get_db().rollback()
        except Exception: pass
        try:
            q("CREATE TABLE IF NOT EXISTS tenants (id SERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, status TEXT DEFAULT 'Active', subscription_start DATE DEFAULT CURRENT_DATE, subscription_end DATE, plan_name TEXT DEFAULT 'Custom', client_code TEXT UNIQUE, logo_url TEXT, letterhead_text TEXT, grace_days INTEGER DEFAULT 0, max_students INTEGER, max_users INTEGER, storage_limit_mb INTEGER, notes TEXT, created_at TIMESTAMP DEFAULT NOW())", commit=True)
            q("INSERT INTO tenants (name,status,notes) VALUES (%s,%s,%s) ON CONFLICT (name) DO NOTHING", ('Sky Eduworld','Active','Default tenant for existing data'), commit=True)
            q("ALTER TABLE academic_sessions ADD COLUMN IF NOT EXISTS tenant_id INTEGER", commit=True)
            q("UPDATE academic_sessions SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL", commit=True)
            tf,tp = tenant_filter('', include_super=True)
            return q("SELECT * FROM academic_sessions WHERE is_active=TRUE"+tf+" ORDER BY id DESC LIMIT 1", tp, one=True)
        except Exception:
            try: get_db().rollback()
            except Exception: pass
            return None

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({'error':'Not authenticated','redirect':'/'}), 401
        try:
            stored = q("SELECT id,tenant_id,role,session_token,is_active FROM users WHERE id=%s", (session['user_id'],), one=True)
            if not stored:
                # the user (or the whole client) was deleted: end the session at once
                session.clear(); return jsonify({'error':'This account no longer exists.','redirect':'/'}), 401
            if stored.get('tenant_id') and not q("SELECT 1 FROM tenants WHERE id=%s", (stored['tenant_id'],), one=True):
                session.clear(); return jsonify({'error':'This account no longer exists.','redirect':'/'}), 401
            if stored:
                token = session.get('session_token')
                active = q("SELECT id FROM active_sessions WHERE user_id=%s AND session_token=%s AND is_active=TRUE", (session['user_id'], token), one=True)
                if not active and stored.get('session_token') != token:
                    session.clear(); return jsonify({'error':'Session expired','redirect':'/'}), 401
                if not stored.get('is_active'):
                    session.clear(); return jsonify({'error':'Account disabled','redirect':'/'}), 401
                blocked = subscription_block(stored)
                if blocked:
                    session.clear(); return jsonify({'error':blocked,'redirect':'/'}), 403
                touch_active_session()
        except Exception: pass
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not is_admin(): return jsonify({'error':'Admin required'}), 403
        return f(*args, **kwargs)
    return decorated

def super_admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not is_super_admin(): return jsonify({'error':'Super Admin required'}), 403
        return f(*args, **kwargs)
    return decorated

def require_perm(perm):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not get_user_perms(session.get('user_id')).get(perm):
                return jsonify({'error':f'Permission denied: {perm}'}), 403
            return f(*args, **kwargs)
        return decorated
    return decorator

def has_any_perm(*perms):
    if is_super_admin(): return True
    p = get_user_perms(session.get('user_id'))
    return any(p.get(x) for x in perms)

def require_any_perm(*perms):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not has_any_perm(*perms):
                return jsonify({'error':'Permission denied: ' + ' / '.join(perms)}), 403
            return f(*args, **kwargs)
        return decorated
    return decorator

# Sign-in / sign-out style endpoints that do not act on an existing staff session.
# They must work even when the same browser is still signed in to the staff console.
CSRF_EXEMPT_ENDPOINTS = {
    'extras.partner_login', 'extras.partner_logout',
    'student_portal.public_student_login', 'student_portal.public_student_register', 'student_portal.student_logout',
    'saas.forgot_password', 'saas.reset_password_with_code', 'saas.verify_otp',
}

@app.before_request
def enforce_csrf_token():
    """Double-submit CSRF check for state-changing API requests.
    The frontend must echo back the csrf_token (issued at login / via /api/me)
    in an X-CSRF-Token header. Combined with SameSite=Lax session cookies this
    protects state-changing endpoints from cross-site request forgery."""
    if not request.path.startswith('/api/') or request.method in ('GET','HEAD','OPTIONS'):
        return None
    if request.endpoint in ('login','login_with_diagnostics') or request.endpoint in CSRF_EXEMPT_ENDPOINTS:
        return None
    if not session.get('user_id'):
        return None  # let login_required on the view produce the 401
    expected = session.get('csrf_token')
    provided = request.headers.get('X-CSRF-Token')
    if not expected or not provided or not secrets.compare_digest(str(expected), str(provided)):
        return jsonify({'error':'Invalid or missing CSRF token. Please refresh the page and try again.'}), 403
    return None

@app.before_request
def enforce_read_only_tenant():
    if not request.path.startswith('/api/') or request.method in ('GET','HEAD','OPTIONS'):
        return None
    if request.endpoint in ('login','login_with_diagnostics','logout','stop_impersonation'):
        return None
    if is_super_admin() or not session.get('user_id'):
        return None
    if request.path.startswith(('/api/subscription', '/api/terms', '/api/change-password', '/api/notifications', '/api/login')):
        return None
    tenant = q("SELECT status FROM tenants WHERE id=%s", (current_tenant_id(),), one=True) if current_tenant_id() else None
    st = (tenant.get('status') or '').lower() if tenant else ''
    if st == 'expired':
        return jsonify({'error':'Your subscription has expired. Renew it from Settings › My Subscription to continue adding or editing data.', 'expired': True}), 403
    if st in ('read only','readonly','suspended'):
        return jsonify({'error':'This account is in read-only mode. You can view data but cannot add, edit or delete.'}), 403
    return None

def _date_value(v):
    if not v: return None
    if isinstance(v, str):
        try: return date.fromisoformat(v[:10])
        except Exception: return None
    return v

def tenant_payload(tid):
    tenant = q("SELECT id,name,status,subscription_start,subscription_end,plan_name,client_code,custom_domain,subdomain,logo_url,letterhead_text,grace_days,crm_status,next_followup_date,crm_notes,notes,max_students,max_users,storage_limit_mb FROM tenants WHERE id=%s", (tid,), one=True) if tid else None
    if not tenant: return {'tenant_name':'Sky Eduworld','subscription_days_left':None,'subscription_expired':False}
    end_date = _date_value(tenant.get('subscription_end'))
    days_left = (end_date - date.today()).days if end_date else None
    if days_left is not None and days_left in (7, 3, 1, 0):
        notify_tenant_admins(tid, 'Subscription renewal reminder', f"{tenant.get('name')} subscription expires in {days_left} days.", 'warning')
    return {
        'tenant': serialize(tenant),
        'tenant_name': tenant.get('name') or 'Sky Eduworld',
        'tenant_status': tenant.get('status') or 'Active',
        'plan_name': tenant.get('plan_name') or 'Custom',
        'client_code': tenant.get('client_code'),
        'custom_domain': tenant.get('custom_domain'),
        'subdomain': tenant.get('subdomain'),
        'logo_url': tenant.get('logo_url'),
        'letterhead_text': tenant.get('letterhead_text'),
        'grace_days': tenant.get('grace_days'),
        'crm_status': tenant.get('crm_status'),
        'next_followup_date': tenant.get('next_followup_date'),
        'subscription_days_left': days_left,
        'max_students': tenant.get('max_students'),
        'max_users': tenant.get('max_users'),
        'storage_limit_mb': tenant.get('storage_limit_mb'),
        'subscription_expired': bool(days_left is not None and days_left < 0)
    }

def user_payload(user):
    perms = get_user_perms(user['id']); univs = get_user_univs(user['id'])
    active_sess = get_active_session()
    return {**tenant_payload(user.get('tenant_id')),
        'id':user['id'],'username':user['username'],'full_name':user['full_name'],'role':user['role'],
        'tenant_id':user.get('tenant_id'),'permissions':perms,'assigned_universities':univs,
        'active_session':serialize(active_sess) if active_sess else None,
        'impersonating': bool(session.get('owner_user_id')),
        **(sys.modules['saas'].saas_payload(user) if sys.modules.get('saas') else {})}

def subscription_block(user):
    if not user or user.get('role') == 'Super Admin': return None
    tenant = q("SELECT id,status,subscription_end,grace_days FROM tenants WHERE id=%s", (user.get('tenant_id'),), one=True) if user.get('tenant_id') else None
    if not tenant: return None
    status = (tenant.get('status') or 'Active').lower()
    if status in ('inactive','blocked','closed'):
        return 'This account is not active. Please contact your software provider.'
    end_date = _date_value(tenant.get('subscription_end'))
    if end_date:
        days = (date.today() - end_date).days
        grace = int(tenant.get('grace_days') or 0)
        if days > grace and status != 'expired':
            # Expired accounts can still sign in (read-only) so they can see their data and renew.
            try: q("UPDATE tenants SET status='Expired' WHERE id=%s", (tenant.get('id'),), commit=True)
            except Exception: pass
    return None

def tenant_limit(tid, field):
    row = q(f"SELECT {field} FROM tenants WHERE id=%s", (tid,), one=True) if tid else None
    val = row.get(field) if row else None
    try: return int(val) if val is not None else None
    except Exception: return None

def check_tenant_limit(tid, kind):
    if kind == 'students':
        limit = tenant_limit(tid, 'max_students')
        if limit:
            used = q("SELECT COUNT(*) AS c FROM students WHERE tenant_id=%s", (tid,), one=True)['c']
            if used >= limit: return f"Student limit reached ({used}/{limit}). Please upgrade your plan."
    if kind == 'users':
        limit = tenant_limit(tid, 'max_users')
        if limit:
            used = q("SELECT COUNT(*) AS c FROM users WHERE tenant_id=%s", (tid,), one=True)['c']
            if used >= limit: return f"User limit reached ({used}/{limit}). Please upgrade your plan."
    return None

def tenant_storage_used_bytes(tid):
    total = 0
    paths = []
    for sql in [
        "SELECT file_path FROM documents WHERE tenant_id=%s AND file_path IS NOT NULL",
        "SELECT file_path FROM student_photos WHERE tenant_id=%s AND file_path IS NOT NULL",
        "SELECT file_path FROM guides WHERE tenant_id=%s AND file_path IS NOT NULL"
    ]:
        try: paths += [r['file_path'] for r in q(sql, (tid,)) if r.get('file_path')]
        except Exception: pass
    for name in paths:
        try:
            full = os.path.join(UPLOAD_FOLDER, os.path.basename(name))
            if os.path.exists(full): total += os.path.getsize(full)
        except Exception: pass
    return total

def check_storage_limit(tid, new_bytes=0):
    limit_mb = tenant_limit(tid, 'storage_limit_mb')
    if not limit_mb: return None
    used = tenant_storage_used_bytes(tid)
    if used + int(new_bytes or 0) > limit_mb * 1024 * 1024:
        return f"Storage limit reached ({round(used/1024/1024,2)}/{limit_mb} MB). Please upgrade your plan."
    return None

def next_receipt_no(payment_id=None, tenant_id=None):
    prefix = os.environ.get('RECEIPT_PREFIX', 'SKY')
    if tenant_id:
        try:
            t = q("SELECT receipt_prefix FROM tenants WHERE id=%s", (tenant_id,), one=True)
            if t and (t.get('receipt_prefix') or '').strip(): prefix = t['receipt_prefix'].strip()
        except Exception:
            get_db().rollback()
    year = date.today().year
    n = int(payment_id or 0)
    if not n:
        try:
            row = q("SELECT COALESCE(MAX(id),0)+1 AS n FROM fee_payments", one=True)
            n = int(row['n'] or 1)
        except Exception:
            n = int(datetime.now().timestamp())
    return f"{prefix}/{year}/{str(n).zfill(5)}"

def duplicate_candidates(name=None, mobile=None, email=None, father=None, tenant_id=None, exclude_student_id=None, aadhar=None):
    """Students of the same client that look like the same person (mobile / email / Aadhaar / name + father)."""
    tenant_id = tenant_id or current_tenant_id()
    params = [tenant_id]
    sql = """SELECT id,student_code,name,father,mobile,email,course,university,status,'student' AS type,
                    CASE WHEN %s<>'' AND RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=%s THEN 'Same mobile'
                         WHEN %s<>'' AND LOWER(COALESCE(email,''))=LOWER(%s) THEN 'Same email'
                         WHEN %s<>'' AND regexp_replace(COALESCE(aadhar,''),'\\D','','g')=%s THEN 'Same Aadhaar'
                         ELSE 'Same name and father' END AS reason
             FROM students WHERE tenant_id=%s"""
    mob = re.sub(r'\D', '', mobile or '')[-10:]
    em = (email or '').strip()
    ad = re.sub(r'\D', '', aadhar or '')
    params = [mob, mob, em, em, ad, ad, tenant_id]
    clauses = []
    if len(mob) == 10: clauses.append("RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=%s"); params.append(mob)
    if em: clauses.append("LOWER(email)=LOWER(%s)"); params.append(em)
    if len(ad) == 12: clauses.append("regexp_replace(COALESCE(aadhar,''),'\\D','','g')=%s"); params.append(ad)
    if name and father and name.strip() and father.strip():
        clauses.append("(LOWER(TRIM(name))=LOWER(TRIM(%s)) AND LOWER(TRIM(COALESCE(father,'')))=LOWER(TRIM(%s)))")
        params += [name, father]
    if not clauses: return []
    sql += " AND (" + " OR ".join(clauses) + ")"
    if exclude_student_id:
        sql += " AND id<>%s"; params.append(int(exclude_student_id))
    rows = q(sql + " ORDER BY id DESC LIMIT 8", params)
    return [serialize(r) for r in rows]

# Every university payable's paid_amount must equal the sum of its dated payment
# entries. Old rows (and imports) only had a single paid_amount, so the missing
# part becomes one entry dated paid_date (or the row's creation date).
RECONCILE_UNIV_ENTRIES_SQL = """INSERT INTO university_payment_entries (tenant_id,payable_id,student_id,amount,pay_date,pay_mode,ref_no,remarks)
    SELECT up.tenant_id, up.id, up.student_id, up.paid_amount - COALESCE(e.s,0), COALESCE(up.paid_date, up.created_at::date),
           up.pay_mode, up.ref_no, 'Opening paid amount'
    FROM university_payables up
    LEFT JOIN (SELECT payable_id, SUM(amount) AS s FROM university_payment_entries GROUP BY payable_id) e ON e.payable_id=up.id
    WHERE COALESCE(up.paid_amount,0) > COALESCE(e.s,0)"""

def init_db():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS tenants (id SERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, status TEXT DEFAULT 'Active', subscription_start DATE DEFAULT CURRENT_DATE, subscription_end DATE, plan_name TEXT DEFAULT 'Custom', client_code TEXT UNIQUE, custom_domain TEXT, subdomain TEXT, logo_url TEXT, letterhead_text TEXT, grace_days INTEGER DEFAULT 0, crm_status TEXT DEFAULT 'Active Client', next_followup_date DATE, crm_notes TEXT, max_students INTEGER, max_users INTEGER, storage_limit_mb INTEGER, cloud_backup_enabled BOOLEAN DEFAULT FALSE, cloud_backup_provider TEXT, cloud_backup_folder TEXT, notes TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS users (id SERIAL PRIMARY KEY, tenant_id INTEGER REFERENCES tenants(id), username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, full_name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'Staff', is_active BOOLEAN DEFAULT TRUE, session_token TEXT, failed_logins INTEGER DEFAULT 0, last_login TIMESTAMP, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS user_permissions (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        can_add_student BOOLEAN DEFAULT TRUE, can_edit_student BOOLEAN DEFAULT TRUE, can_delete_student BOOLEAN DEFAULT FALSE, can_save_partial_student BOOLEAN DEFAULT FALSE,
        can_view_payments BOOLEAN DEFAULT TRUE, can_add_payment BOOLEAN DEFAULT TRUE, can_view_fee_types BOOLEAN DEFAULT TRUE, can_manage_fee_types BOOLEAN DEFAULT FALSE,
        can_view_associates BOOLEAN DEFAULT FALSE, can_manage_associates BOOLEAN DEFAULT FALSE,
        can_view_references BOOLEAN DEFAULT FALSE, can_manage_references BOOLEAN DEFAULT FALSE,
        can_view_documents BOOLEAN DEFAULT TRUE, can_upload_document BOOLEAN DEFAULT TRUE, can_issue_document BOOLEAN DEFAULT FALSE, can_delete_document BOOLEAN DEFAULT FALSE, can_manage_masters BOOLEAN DEFAULT FALSE,
        can_view_student_report BOOLEAN DEFAULT FALSE, can_view_fee_report BOOLEAN DEFAULT FALSE,
        can_view_outstanding_report BOOLEAN DEFAULT FALSE, can_view_assocref_report BOOLEAN DEFAULT FALSE, can_view_leads_report BOOLEAN DEFAULT FALSE,
        can_manage_universities BOOLEAN DEFAULT FALSE, can_view_all_students BOOLEAN DEFAULT FALSE,
        can_manage_leads BOOLEAN DEFAULT FALSE, can_view_audit_logs BOOLEAN DEFAULT FALSE, can_manage_users BOOLEAN DEFAULT FALSE, can_download_backup BOOLEAN DEFAULT FALSE, can_view_accounts BOOLEAN DEFAULT FALSE, can_manage_accounts BOOLEAN DEFAULT FALSE, can_view_profit_report BOOLEAN DEFAULT FALSE,
        UNIQUE(user_id));
    CREATE TABLE IF NOT EXISTS universities (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, state TEXT, color TEXT DEFAULT '#1A6CF6', is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS guides (id SERIAL PRIMARY KEY, university_id INTEGER REFERENCES universities(id) ON DELETE CASCADE, name TEXT NOT NULL, designation TEXT NOT NULL, department TEXT, subject TEXT, mobile TEXT, email TEXT, assigned_students INTEGER DEFAULT 0, file_path TEXT, file_name TEXT, created_by INTEGER REFERENCES users(id), created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS user_universities (id SERIAL PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, university_id INTEGER NOT NULL REFERENCES universities(id) ON DELETE CASCADE, UNIQUE(user_id,university_id));
    CREATE TABLE IF NOT EXISTS academic_sessions (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, start_date DATE, end_date DATE, is_active BOOLEAN DEFAULT FALSE, created_by INTEGER REFERENCES users(id), created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS fee_types (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, category TEXT DEFAULT 'Student Fee', is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS courses (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS subjects (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, course_name TEXT, is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS document_types (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, category TEXT DEFAULT 'Student', is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS student_statuses (id SERIAL PRIMARY KEY, tenant_id INTEGER, name TEXT NOT NULL, category TEXT DEFAULT 'Student', is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS students (id SERIAL PRIMARY KEY, student_code TEXT UNIQUE, external_id TEXT, import_key TEXT, created_by INTEGER REFERENCES users(id), session_id INTEGER REFERENCES academic_sessions(id), name TEXT NOT NULL, father TEXT, mother TEXT, dob DATE, gender TEXT, mobile TEXT, email TEXT, aadhar TEXT, address TEXT, course TEXT, subject TEXT, university TEXT, batch TEXT, enroll_no TEXT, roll_no TEXT, adm_date DATE, remarks TEXT, total_fee NUMERIC(12,2) DEFAULT 0, paid NUMERIC(12,2) DEFAULT 0, univ_fee NUMERIC(12,2) DEFAULT 0, pay_mode TEXT, utr TEXT, doc_notes TEXT, status TEXT DEFAULT 'Active', photo_path TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS fee_installments (id SERIAL PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE, created_by INTEGER REFERENCES users(id), amount NUMERIC(12,2) NOT NULL, fee_type TEXT, due_date DATE, paid_date DATE, status TEXT DEFAULT 'Pending', remarks TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS fee_payments (id SERIAL PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE, recorded_by INTEGER REFERENCES users(id), installment_id INTEGER REFERENCES fee_installments(id), amount NUMERIC(12,2) NOT NULL, fee_type TEXT, pay_mode TEXT, ref_no TEXT, pay_date DATE, remarks TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS associates (id SERIAL PRIMARY KEY, created_by INTEGER REFERENCES users(id), parent_id INTEGER REFERENCES associates(id) ON DELETE CASCADE, name TEXT NOT NULL, phone TEXT, student TEXT, work_done TEXT, amount NUMERIC(12,2) DEFAULT 0, paid_amount NUMERIC(12,2) DEFAULT 0, pay_date DATE, pay_mode TEXT, utr TEXT, status TEXT DEFAULT 'Paid', notes TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS references_ (id SERIAL PRIMARY KEY, created_by INTEGER REFERENCES users(id), parent_id INTEGER REFERENCES references_(id) ON DELETE CASCADE, name TEXT NOT NULL, phone TEXT, student TEXT, university TEXT, amount NUMERIC(12,2) DEFAULT 0, paid_amount NUMERIC(12,2) DEFAULT 0, pay_date DATE, pay_mode TEXT, utr TEXT, status TEXT DEFAULT 'Paid', notes TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS documents (id SERIAL PRIMARY KEY, student_id INTEGER REFERENCES students(id) ON DELETE SET NULL, student TEXT NOT NULL, doc_type TEXT NOT NULL, university TEXT, issue_date DATE, status TEXT DEFAULT 'Delivered', delivered_to TEXT, file_path TEXT, file_name TEXT, uploaded_by INTEGER REFERENCES users(id), created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS student_photos (id SERIAL PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE, file_path TEXT NOT NULL, file_name TEXT, uploaded_by INTEGER REFERENCES users(id), uploaded_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS leads (id SERIAL PRIMARY KEY, created_by INTEGER REFERENCES users(id), name TEXT NOT NULL, mobile TEXT, email TEXT, course TEXT, university TEXT, source TEXT DEFAULT 'Walk-in', status TEXT DEFAULT 'New', remarks TEXT, follow_up_date DATE, converted_to INTEGER REFERENCES students(id), created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS follow_ups (id SERIAL PRIMARY KEY, created_by INTEGER REFERENCES users(id), student_id INTEGER REFERENCES students(id) ON DELETE CASCADE, lead_id INTEGER REFERENCES leads(id) ON DELETE CASCADE, note TEXT NOT NULL, follow_type TEXT DEFAULT 'Call', next_date DATE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS activity_logs (id SERIAL PRIMARY KEY, tenant_id INTEGER, user_id INTEGER REFERENCES users(id), action_type TEXT NOT NULL, module_name TEXT, record_id INTEGER, detail TEXT, ip_address TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS login_history (id SERIAL PRIMARY KEY, tenant_id INTEGER, user_id INTEGER REFERENCES users(id), username TEXT, status TEXT DEFAULT 'Success', ip_address TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS active_sessions (id SERIAL PRIMARY KEY, tenant_id INTEGER, user_id INTEGER REFERENCES users(id), session_token TEXT NOT NULL, ip_address TEXT, user_agent TEXT, last_seen TIMESTAMP DEFAULT NOW(), created_at TIMESTAMP DEFAULT NOW(), is_active BOOLEAN DEFAULT TRUE, revoked_at TIMESTAMP, revoked_by INTEGER REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS notifications (id SERIAL PRIMARY KEY, user_id INTEGER REFERENCES users(id), title TEXT NOT NULL, message TEXT, type TEXT DEFAULT 'info', is_read BOOLEAN DEFAULT FALSE, link TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS student_notes (id SERIAL PRIMARY KEY, tenant_id INTEGER, student_id INTEGER REFERENCES students(id) ON DELETE CASCADE, created_by INTEGER REFERENCES users(id), note TEXT NOT NULL, is_pinned BOOLEAN DEFAULT FALSE, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS approval_requests (id SERIAL PRIMARY KEY, tenant_id INTEGER, requested_by INTEGER REFERENCES users(id), module_name TEXT, record_id INTEGER, action_type TEXT, reason TEXT, status TEXT DEFAULT 'Pending', decided_by INTEGER REFERENCES users(id), decided_at TIMESTAMP, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS tenant_renewals (id SERIAL PRIMARY KEY, tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE, renewed_by INTEGER REFERENCES users(id), plan_name TEXT, amount NUMERIC(12,2) DEFAULT 0, pay_mode TEXT, payment_status TEXT DEFAULT 'Paid', payment_provider TEXT, payment_link TEXT, start_date DATE, end_date DATE, notes TEXT, invoice_sent_at TIMESTAMP, invoice_send_channel TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS backup_history (id SERIAL PRIMARY KEY, tenant_id INTEGER, downloaded_by INTEGER REFERENCES users(id), scope TEXT, file_name TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS university_payables (id SERIAL PRIMARY KEY, student_id INTEGER REFERENCES students(id) ON DELETE SET NULL, created_by INTEGER REFERENCES users(id), university TEXT, student TEXT, amount NUMERIC(12,2) DEFAULT 0, paid_amount NUMERIC(12,2) DEFAULT 0, fee_type TEXT DEFAULT 'Tuition', due_date DATE, paid_date DATE, pay_mode TEXT, ref_no TEXT, status TEXT DEFAULT 'Pending', remarks TEXT, created_at TIMESTAMP DEFAULT NOW());
    CREATE TABLE IF NOT EXISTS expenses (id SERIAL PRIMARY KEY, created_by INTEGER REFERENCES users(id), expense_date DATE DEFAULT CURRENT_DATE, category TEXT DEFAULT 'Office', amount NUMERIC(12,2) NOT NULL, pay_mode TEXT, paid_to TEXT, student TEXT, university TEXT, associate TEXT, reference_name TEXT, remarks TEXT, created_at TIMESTAMP DEFAULT NOW());
    """)
    cur.execute("INSERT INTO tenants (name,status,notes) VALUES (%s,%s,%s) ON CONFLICT (name) DO NOTHING", ('Sky Eduworld','Active','Default tenant for existing data'))
    cur.execute("SELECT id FROM tenants WHERE name='Sky Eduworld'")
    default_tenant = cur.fetchone()['id']
    for m in [
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_students INTEGER",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_users INTEGER",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS storage_limit_mb INTEGER",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS cloud_backup_enabled BOOLEAN DEFAULT FALSE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS cloud_backup_provider TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS cloud_backup_folder TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS plan_name TEXT DEFAULT 'Custom'",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS client_code TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS custom_domain TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS subdomain TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS logo_url TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS letterhead_text TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS grace_days INTEGER DEFAULT 0",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS crm_status TEXT DEFAULT 'Active Client'",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS next_followup_date DATE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS crm_notes TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS grace_days INTEGER DEFAULT 0",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tenants_client_code ON tenants(lower(client_code)) WHERE client_code IS NOT NULL AND client_code<>''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_token TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_logins INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login TIMESTAMP",
        "ALTER TABLE universities ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "ALTER TABLE academic_sessions ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "ALTER TABLE fee_types ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "ALTER TABLE subjects ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "ALTER TABLE document_types ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "ALTER TABLE student_statuses ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
        "UPDATE users SET tenant_id=%s WHERE tenant_id IS NULL",
        "UPDATE universities SET tenant_id=%s WHERE tenant_id IS NULL",
        "UPDATE academic_sessions SET tenant_id=%s WHERE tenant_id IS NULL",
        "UPDATE fee_types SET tenant_id=%s WHERE tenant_id IS NULL",
        "UPDATE courses SET tenant_id=%s WHERE tenant_id IS NULL",
        "UPDATE subjects SET tenant_id=%s WHERE tenant_id IS NULL",
        "UPDATE document_types SET tenant_id=%s WHERE tenant_id IS NULL",
        "UPDATE student_statuses SET tenant_id=%s WHERE tenant_id IS NULL"
    ]:
        try:
            if '%s' in m:
                cur.execute(m, (default_tenant,))
            else:
                cur.execute(m)
            conn.commit()
        except Exception:
            conn.rollback()
    cur.execute("SELECT id FROM users WHERE username='admin'")
    if not cur.fetchone():
        _bootstrap_pw = os.environ.get('ADMIN_BOOTSTRAP_PASSWORD')
        _generated = False
        if not _bootstrap_pw:
            _bootstrap_pw = secrets.token_urlsafe(12)
            _generated = True
        cur.execute("INSERT INTO users (tenant_id,username,password,full_name,role) VALUES (%s,%s,%s,%s,%s)",
                    (default_tenant, 'admin', hash_pw(_bootstrap_pw), 'Admin', 'Super Admin'))
        if _generated:
            print('=' * 70)
            print('FIRST-RUN SETUP: no admin user existed, so one was created.')
            print('  Username: admin')
            print(f'  Password: {_bootstrap_pw}')
            print('Log in once and change this password immediately, or set')
            print('ADMIN_BOOTSTRAP_PASSWORD in your environment before first deploy.')
            print('=' * 70)
    else:
        cur.execute("UPDATE users SET tenant_id=%s, is_active=TRUE, role='Super Admin' WHERE LOWER(username)=LOWER('admin')", (default_tenant,))
    cur.execute("SELECT id FROM academic_sessions LIMIT 1")
    if not cur.fetchone():
        cur.execute("INSERT INTO academic_sessions (tenant_id,name,start_date,end_date,is_active) VALUES (%s,%s,%s,%s,%s)",
                    (default_tenant,'2025-26','2025-07-01','2026-06-30',True))
    for c in ['B.Ed','M.Ed','BPT','MBA','BBA','B.Com','M.Com','BA','MA','BCA','MCA','B.Sc','M.Sc','D.El.Ed','B.P.Ed']:
        cur.execute("INSERT INTO courses (tenant_id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (default_tenant,c))
    for sub in ['Hindi','English','Education','Political Science','History','Sociology','Commerce','Computer Application','Management','Science','Mathematics']:
        cur.execute("INSERT INTO subjects (tenant_id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (default_tenant,sub))
    for ft in ['Admission Fee','Tuition Fee','Examination Fee','Registration Fee','Degree','Migration','Notification','Other Fee']:
        cur.execute("INSERT INTO fee_types (tenant_id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (default_tenant,ft))
    for dt in ['Aadhar Card','10th Marksheet','12th Marksheet','Graduation Certificate','Passport Photos','Transfer Certificate','Admission Letter','Admission Confirmation Letter','Course Work Letter','Course Work Marksheet','Examination Hall Ticket','Degree Certificate','Migration Certificate','Migration / PG Document','Provisional Certificate','PG Document','PG Marksheet','PG Degree','Affidavit','All Documents']:
        cur.execute("INSERT INTO document_types (tenant_id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (default_tenant,dt))
    for st in ['Active','In Process','Pending','Completed','Dropped','Cancelled','Refund','Draft']:
        cur.execute("INSERT INTO student_statuses (tenant_id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (default_tenant,st))
    for u in [('Sikkim Alpine University','Sikkim','#3B82F6'),('Sunrise University','Rajasthan','#10B981'),
              ('Glocal University','Uttar Pradesh','#F5A623'),('YBN University','Jharkhand','#8B5CF6'),
              ('Nirwan University','Rajasthan','#F43F5E'),('Manglaytan University','Uttar Pradesh','#06B6D4'),
              ('Monad University','Uttar Pradesh','#84CC16'),('Calorax Teachers University','Rajasthan','#EF4444'),
              ('IEC University','Himachal Pradesh','#F97316'),('Pratap University','Rajasthan','#EC4899'),
              ('Arni University','Himachal Pradesh','#14B8A6'),('Saroj University','Uttar Pradesh','#A855F7'),
              ('Shridhar University','Rajasthan','#0EA5E9'),('Madhyanchal Professional University','Madhya Pradesh','#D97706'),
              ('Mansarovar Global University','Madhya Pradesh','#7C3AED'),('Mats University','Chhattisgarh','#059669'),
              ('North Eastern Christian University','Nagaland','#64748B'),('Sabarmati University','Gujarat','#DC2626'),
              ('P K University','Rajasthan','#0891B2')]:
        cur.execute("INSERT INTO universities (tenant_id,name,state,color) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (default_tenant,)+u)
    for m in [
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_students INTEGER",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_users INTEGER",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS storage_limit_mb INTEGER",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS cloud_backup_enabled BOOLEAN DEFAULT FALSE",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS cloud_backup_provider TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS cloud_backup_folder TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS plan_name TEXT DEFAULT 'Custom'",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS client_code TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS custom_domain TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS subdomain TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS logo_url TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS letterhead_text TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS grace_days INTEGER DEFAULT 0",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS crm_status TEXT DEFAULT 'Active Client'",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS next_followup_date DATE",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS crm_notes TEXT",
              "ALTER TABLE tenant_renewals ADD COLUMN IF NOT EXISTS invoice_sent_at TIMESTAMP",
              "ALTER TABLE tenant_renewals ADD COLUMN IF NOT EXISTS invoice_send_channel TEXT",
              "ALTER TABLE tenant_renewals ADD COLUMN IF NOT EXISTS payment_status TEXT DEFAULT 'Paid'",
              "ALTER TABLE tenant_renewals ADD COLUMN IF NOT EXISTS payment_provider TEXT",
              "ALTER TABLE tenant_renewals ADD COLUMN IF NOT EXISTS payment_link TEXT",
              "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS receipt_no TEXT",
              "ALTER TABLE documents ADD COLUMN IF NOT EXISTS expiry_date DATE",
              "ALTER TABLE student_notes ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE approval_requests ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE activity_logs ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE login_history ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "CREATE TABLE IF NOT EXISTS active_sessions (id SERIAL PRIMARY KEY, tenant_id INTEGER, user_id INTEGER REFERENCES users(id), session_token TEXT NOT NULL, ip_address TEXT, user_agent TEXT, last_seen TIMESTAMP DEFAULT NOW(), created_at TIMESTAMP DEFAULT NOW(), is_active BOOLEAN DEFAULT TRUE, revoked_at TIMESTAMP, revoked_by INTEGER REFERENCES users(id))",
              "CREATE TABLE IF NOT EXISTS wallet_entries (id SERIAL PRIMARY KEY, tenant_id INTEGER, owner_type TEXT NOT NULL DEFAULT 'tenant', owner_id INTEGER, entry_type TEXT NOT NULL, amount NUMERIC(12,2) NOT NULL, note TEXT, created_by INTEGER REFERENCES users(id), created_at TIMESTAMP DEFAULT NOW())",
              "ALTER TABLE wallet_entries ADD COLUMN IF NOT EXISTS student_id INTEGER",
              "ALTER TABLE wallet_entries ADD COLUMN IF NOT EXISTS fee_type TEXT",
              "ALTER TABLE wallet_entries ADD COLUMN IF NOT EXISTS ref_no TEXT",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_fee_payments_receipt_no ON fee_payments(receipt_no) WHERE receipt_no IS NOT NULL AND receipt_no<>''",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_tenants_client_code ON tenants(lower(client_code)) WHERE client_code IS NOT NULL AND client_code<>''",
              "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
              "ALTER TABLE users ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "UPDATE users SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_token TEXT",
              "ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_logins INTEGER DEFAULT 0",
              "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login TIMESTAMP",
              "ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMP",
              "ALTER TABLE associates ADD COLUMN IF NOT EXISTS email TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS tags TEXT",
              "ALTER TABLE leads ADD COLUMN IF NOT EXISTS assigned_to INTEGER",
              "ALTER TABLE leads ADD COLUMN IF NOT EXISTS assigned_partner_id INTEGER",
              "ALTER TABLE follow_ups ADD COLUMN IF NOT EXISTS by_partner TEXT",
              "ALTER TABLE users ADD COLUMN IF NOT EXISTS leads_scope TEXT DEFAULT 'assigned'",
              "ALTER TABLE leads ADD COLUMN IF NOT EXISTS lost_reason TEXT",
              "ALTER TABLE follow_ups ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'Pending'",
              "ALTER TABLE follow_ups ADD COLUMN IF NOT EXISTS done_at TIMESTAMP",
              "ALTER TABLE follow_ups ADD COLUMN IF NOT EXISTS done_by INTEGER",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS contact_person TEXT",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS contact_phone TEXT",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS contact_email TEXT",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS address TEXT",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS notes TEXT",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS mou_path TEXT",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS mou_name TEXT",
              "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS cheque_status TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS receipt_prefix TEXT",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS monthly_target NUMERIC(12,2)",
              "ALTER TABLE activity_logs ADD COLUMN IF NOT EXISTS changes TEXT",
              "CREATE TABLE IF NOT EXISTS university_payment_entries (id SERIAL PRIMARY KEY, tenant_id INTEGER, payable_id INTEGER REFERENCES university_payables(id) ON DELETE CASCADE, student_id INTEGER, amount NUMERIC(12,2) NOT NULL, pay_date DATE, pay_mode TEXT, ref_no TEXT, remarks TEXT, created_by INTEGER, created_at TIMESTAMP DEFAULT NOW())",
              "CREATE INDEX IF NOT EXISTS idx_upe_payable ON university_payment_entries(payable_id)",
              "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS bill_path TEXT",
              "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS bill_name TEXT",
              "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS is_recurring BOOLEAN DEFAULT FALSE",
              "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS recurring_parent_id INTEGER",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS opening_cash NUMERIC(12,2) DEFAULT 0",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS opening_bank NUMERIC(12,2) DEFAULT 0",
              "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS opening_date DATE",
              "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS email TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS student_code TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS external_id TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS import_key TEXT",
        "ALTER TABLE fee_installments ADD COLUMN IF NOT EXISTS fee_type TEXT",
              "UPDATE students SET import_key=md5(lower(trim(coalesce(name,'')))||'|'||lower(trim(coalesce(father,'')))||'|'||lower(trim(coalesce(course,'')))||'|'||lower(trim(coalesce(subject,'')))||'|'||lower(trim(coalesce(university,'')))) WHERE (import_key IS NULL OR import_key='') AND trim(coalesce(name,''))<>'' AND trim(coalesce(father,''))<>'' AND trim(coalesce(course,''))<>'' AND trim(coalesce(subject,''))<>'' AND trim(coalesce(university,''))<>''",
              "CREATE INDEX IF NOT EXISTS idx_students_import_key ON students(import_key)",
              "UPDATE students SET student_code='STU' || LPAD(id::text,6,'0') WHERE student_code IS NULL OR student_code=''",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_students_student_code ON students(student_code)",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS created_by INTEGER",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS photo_path TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS session_id INTEGER",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS subject TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS state TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS district TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS pincode TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS branch TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS apaar_id TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS research_topic TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS topic_status TEXT",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS topic_updated_at TIMESTAMP",
              "ALTER TABLE universities ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE academic_sessions ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE fee_types ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE courses ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE subjects ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE document_types ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE student_statuses ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE fee_installments ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE associates ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE documents ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE student_photos ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE leads ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE follow_ups ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE university_payables ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "ALTER TABLE expenses ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "CREATE INDEX IF NOT EXISTS idx_fee_payments_tenant_date ON fee_payments(tenant_id, pay_date)",
              "CREATE INDEX IF NOT EXISTS idx_expenses_tenant_date ON expenses(tenant_id, expense_date)",
              "ALTER TABLE guides ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
              "UPDATE universities SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE academic_sessions SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE fee_types SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE courses SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE subjects SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE document_types SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE student_statuses SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE students s SET tenant_id=COALESCE(u.tenant_id,(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1)) FROM users u WHERE s.created_by=u.id AND s.tenant_id IS NULL",
              "UPDATE students SET tenant_id=(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1) WHERE tenant_id IS NULL",
              "UPDATE fee_installments fi SET tenant_id=s.tenant_id FROM students s WHERE fi.student_id=s.id AND fi.tenant_id IS NULL",
              "UPDATE fee_payments fp SET tenant_id=s.tenant_id FROM students s WHERE fp.student_id=s.id AND fp.tenant_id IS NULL",
              "UPDATE university_payables up SET tenant_id=s.tenant_id FROM students s WHERE up.student_id=s.id AND up.tenant_id IS NULL",
              "UPDATE documents d SET tenant_id=s.tenant_id FROM students s WHERE d.student_id=s.id AND d.tenant_id IS NULL",
              "UPDATE student_photos sp SET tenant_id=s.tenant_id FROM students s WHERE sp.student_id=s.id AND sp.tenant_id IS NULL",
              "UPDATE leads l SET tenant_id=COALESCE(u.tenant_id,(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1)) FROM users u WHERE l.created_by=u.id AND l.tenant_id IS NULL",
              "UPDATE follow_ups f SET tenant_id=COALESCE(u.tenant_id,(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1)) FROM users u WHERE f.created_by=u.id AND f.tenant_id IS NULL",
              "UPDATE associates a SET tenant_id=COALESCE(u.tenant_id,(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1)) FROM users u WHERE a.created_by=u.id AND a.tenant_id IS NULL",
              "UPDATE references_ r SET tenant_id=COALESCE(u.tenant_id,(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1)) FROM users u WHERE r.created_by=u.id AND r.tenant_id IS NULL",
              "UPDATE expenses e SET tenant_id=COALESCE(u.tenant_id,(SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1)) FROM users u WHERE e.created_by=u.id AND e.tenant_id IS NULL",
              "UPDATE guides g SET tenant_id=u.tenant_id FROM universities u WHERE g.university_id=u.id AND g.tenant_id IS NULL",
              "ALTER TABLE universities DROP CONSTRAINT IF EXISTS universities_name_key",
              "ALTER TABLE courses DROP CONSTRAINT IF EXISTS courses_name_key",
              "ALTER TABLE subjects DROP CONSTRAINT IF EXISTS subjects_name_key",
              "ALTER TABLE fee_types DROP CONSTRAINT IF EXISTS fee_types_name_key",
              "ALTER TABLE document_types DROP CONSTRAINT IF EXISTS document_types_name_key",
              "ALTER TABLE student_statuses DROP CONSTRAINT IF EXISTS student_statuses_name_key",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_universities_tenant_name ON universities(tenant_id, lower(name))",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_courses_tenant_name ON courses(tenant_id, lower(name))",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_subjects_tenant_name ON subjects(tenant_id, lower(name))",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_fee_types_tenant_name ON fee_types(tenant_id, lower(name))",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_document_types_tenant_name ON document_types(tenant_id, lower(name))",
              "CREATE UNIQUE INDEX IF NOT EXISTS idx_student_statuses_tenant_name ON student_statuses(tenant_id, lower(name))",
              "ALTER TABLE guides ADD COLUMN IF NOT EXISTS assigned_students INTEGER DEFAULT 0",
              "ALTER TABLE guides ADD COLUMN IF NOT EXISTS file_path TEXT",
              "ALTER TABLE guides ADD COLUMN IF NOT EXISTS file_name TEXT",
              "CREATE TABLE IF NOT EXISTS guide_students (id SERIAL PRIMARY KEY, guide_id INTEGER NOT NULL REFERENCES guides(id) ON DELETE CASCADE, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE, created_at TIMESTAMP DEFAULT NOW(), UNIQUE(guide_id,student_id))",
              "ALTER TABLE guide_students ADD COLUMN IF NOT EXISTS role TEXT DEFAULT 'guide'",
              "UPDATE guide_students SET role='guide' WHERE role IS NULL",
              "ALTER TABLE students ADD COLUMN IF NOT EXISTS viva_date DATE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_save_partial_student BOOLEAN DEFAULT FALSE",
              "ALTER TABLE university_payables ADD COLUMN IF NOT EXISTS fee_type TEXT DEFAULT 'Tuition'",
              "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS recorded_by INTEGER",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_fee_types BOOLEAN DEFAULT TRUE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_manage_fee_types BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_download_backup BOOLEAN DEFAULT FALSE",
              "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS installment_id INTEGER",
              "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS account_bucket TEXT DEFAULT 'student_receivable'",
              "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW()",
              "ALTER TABLE fee_installments ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW()",
              "ALTER TABLE leads ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW()",
              "ALTER TABLE follow_ups ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW()",
              "ALTER TABLE university_payables ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW()",
              "ALTER TABLE associates ADD COLUMN IF NOT EXISTS account_bucket TEXT DEFAULT 'associate_expense'",
              "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS account_bucket TEXT DEFAULT 'reference_expense'",
              "ALTER TABLE associates ADD COLUMN IF NOT EXISTS created_by INTEGER",
              "ALTER TABLE associates ADD COLUMN IF NOT EXISTS parent_id INTEGER",
              "ALTER TABLE associates ADD COLUMN IF NOT EXISTS paid_amount NUMERIC(12,2) DEFAULT 0",
              "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS created_by INTEGER",
              "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS parent_id INTEGER",
              "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS paid_amount NUMERIC(12,2) DEFAULT 0",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_manage_leads BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_audit_logs BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_manage_users BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_issue_document BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_student_report BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_fee_report BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_outstanding_report BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_assocref_report BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_leads_report BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_delete_document BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_manage_masters BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_accounts BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_manage_accounts BOOLEAN DEFAULT FALSE",
              "ALTER TABLE user_permissions ADD COLUMN IF NOT EXISTS can_view_profit_report BOOLEAN DEFAULT FALSE",
              "UPDATE users SET is_active=TRUE WHERE is_active IS NULL",
              RECONCILE_UNIV_ENTRIES_SQL]:
        # Commit each migration on its own: before, one failing statement rolled
        # back every earlier statement in this list too.
        try: cur.execute(m); conn.commit()
        except Exception as ex:
            conn.rollback(); print('migration skipped:', m[:70], '->', str(ex)[:120])
    conn.commit(); conn.close(); print("Phase 2 DB ready.")

# App startup pe init_db run karo
with app.app_context():
    try:
        init_db()
    except Exception as e:
        print(f"Init DB error: {e}")

# STATIC

try:
    from student_portal import student_bp
    app.register_blueprint(student_bp)
except Exception as _sp_ex:
    print('student_portal blueprint not loaded:', _sp_ex)
try:
    from saas import saas_bp
    app.register_blueprint(saas_bp)
except Exception as _sa_ex:
    import traceback; traceback.print_exc()
    print('saas blueprint not loaded:', _sa_ex)
try:
    from khata import khata_bp
    app.register_blueprint(khata_bp)
except Exception as _kh_ex:
    import traceback; traceback.print_exc()
    print('khata blueprint not loaded:', _kh_ex)
try:
    from extras import extras_bp
    app.register_blueprint(extras_bp)
except Exception as _ex_ex:
    import traceback; traceback.print_exc()
    print('extras blueprint not loaded:', _ex_ex)
try:
    from phd_notices import pn_bp
    app.register_blueprint(pn_bp)
except Exception as _pn_ex:
    import traceback; traceback.print_exc()
    print('phd_notices blueprint not loaded:', _pn_ex)
try:
    from address_print import ap_bp
    app.register_blueprint(ap_bp)
except Exception as _ap_ex:
    import traceback; traceback.print_exc()
    print('address_print blueprint not loaded:', _ap_ex)
try:
    from fee_margin import fm_bp
    app.register_blueprint(fm_bp)
except Exception as _fm_ex:
    import traceback; traceback.print_exc()
    print('fee_margin blueprint not loaded:', _fm_ex)
try:
    from announcements import ann_bp
    app.register_blueprint(ann_bp)
except Exception as _an_ex:
    import traceback; traceback.print_exc()
    print('announcements blueprint not loaded:', _an_ex)

@app.route('/')
def index(): return send_from_directory('static','index.html')

@app.route('/uploads/<path:filename>')
@login_required
def serve_upload(filename):
    if filename.startswith('doc_') and not is_admin():
        return jsonify({'error':'Only Admin/Super Admin can open uploaded document files'}), 403
    # Tenant check: a file may only be opened by staff of the tenant that owns it.
    m = re.match(r'^(doc|student|guide|ext|exp|univ|pay)_(?:s)?(\d+)_', filename)
    if m and not is_super_admin():
        table = {'doc':'documents','student':'students','guide':'guides','ext':'students','exp':'expenses','univ':'universities','pay':'payment_requests'}[m.group(1)]
        if m.group(1) == 'doc' and filename.startswith('doc_s'):
            table = 'students'  # student-portal uploads: doc_s<student_id>_...
        owner = q(f"SELECT tenant_id FROM {table} WHERE id=%s", (int(m.group(2)),), one=True)
        if not owner or not ensure_tenant_access(owner.get('tenant_id')):
            return jsonify({'error':'Access denied'}), 403
    return send_upload(filename)

# AUTH
@app.route('/api/login', methods=['POST'])
def login():
    d = request.json or {}
    ip = request.remote_addr or 'unknown'
    username = (d.get('username') or '').strip()
    password = (d.get('password') or '').strip()
    client_code = (d.get('client_code') or '').strip()
    if '/' in username or ':' in username:
        sep = '/' if '/' in username else ':'
        client_code, username = [x.strip() for x in username.split(sep, 1)]
    if client_code and not username:
        # "Client code + password" signs in as that client's main Admin account
        try:
            main_admin = q("""SELECT u.username FROM users u JOIN tenants t ON t.id=u.tenant_id
                              WHERE LOWER(t.client_code)=LOWER(%s) AND u.role IN ('Admin','Super Admin') AND u.is_active=TRUE
                              ORDER BY (u.role='Super Admin') DESC, u.id LIMIT 1""", (client_code,), one=True)
        except Exception:
            get_db().rollback(); main_admin = None
        if not main_admin:
            return jsonify({'error': 'Client code not found. Check the code or sign in with your username.'}), 401
        username = main_admin['username']
    if not username and not client_code:
        return jsonify({'error': 'Enter your username or client code'}), 400

    if _ip_rate_limited(ip):
        return jsonify({'error': 'Too many login attempts from this network. Please wait a minute and try again.'}), 429

    def ensure_schema_and_bootstrap_admin():
        """Creates core tables/columns if missing, and creates the FIRST admin
        user ONLY if no admin/Super Admin user exists anywhere yet. This is a
        one-time bootstrap for a brand-new deployment - it NEVER overwrites or
        bypasses an existing admin's password (unlike the old recovery-mode
        logic this replaces)."""
        try:
            if q("SELECT 1 FROM users WHERE LOWER(role)='super admin' OR LOWER(username)='admin' LIMIT 1", one=True) if q("SELECT to_regclass('public.users') AS t", one=True)['t'] else None:
                return  # normal case: schema + admin already exist, nothing to do
            q("CREATE TABLE IF NOT EXISTS tenants (id SERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, status TEXT DEFAULT 'Active', subscription_start DATE DEFAULT CURRENT_DATE, subscription_end DATE, plan_name TEXT DEFAULT 'Custom', client_code TEXT UNIQUE, custom_domain TEXT, subdomain TEXT, logo_url TEXT, letterhead_text TEXT, grace_days INTEGER DEFAULT 0, crm_status TEXT DEFAULT 'Active Client', next_followup_date DATE, crm_notes TEXT, max_students INTEGER, max_users INTEGER, storage_limit_mb INTEGER, notes TEXT, created_at TIMESTAMP DEFAULT NOW())", commit=True)
            q("CREATE TABLE IF NOT EXISTS users (id SERIAL PRIMARY KEY, tenant_id INTEGER, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, full_name TEXT NOT NULL DEFAULT 'Admin', role TEXT NOT NULL DEFAULT 'Staff', is_active BOOLEAN DEFAULT TRUE, session_token TEXT, failed_logins INTEGER DEFAULT 0, last_login TIMESTAMP, created_at TIMESTAMP DEFAULT NOW())", commit=True)
            q("INSERT INTO tenants (name,status,notes) VALUES (%s,%s,%s) ON CONFLICT (name) DO NOTHING", ('Sky Eduworld','Active','Default tenant for existing data'), commit=True)
            for sql in [
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_students INTEGER",
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS max_users INTEGER",
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS storage_limit_mb INTEGER",
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS plan_name TEXT DEFAULT 'Custom'",
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS client_code TEXT",
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS logo_url TEXT",
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS letterhead_text TEXT",
                "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS grace_days INTEGER DEFAULT 0",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS tenant_id INTEGER",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS full_name TEXT NOT NULL DEFAULT 'Admin'",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'Staff'",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_token TEXT",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_logins INTEGER DEFAULT 0",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login TIMESTAMP",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMP",
            ]:
                # ALTER TABLE locks the whole table even when the column already
                # exists, so only run the ones that are actually missing (this
                # used to run on EVERY admin login and could stall it).
                mt = re.match(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+)", sql)
                if mt and q("SELECT 1 FROM information_schema.columns WHERE table_name=%s AND column_name=%s", (mt.group(1), mt.group(2)), one=True):
                    continue
                q(sql, commit=True)
            existing_admin = q("SELECT id FROM users WHERE LOWER(role)='super admin' OR LOWER(username)='admin' LIMIT 1", one=True)
            if not existing_admin:
                tenant = q("SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1", one=True)
                tenant_id = tenant['id'] if tenant else None
                bootstrap_pw = os.environ.get('ADMIN_BOOTSTRAP_PASSWORD')
                generated = False
                if not bootstrap_pw:
                    bootstrap_pw = secrets.token_urlsafe(12)
                    generated = True
                q("INSERT INTO users (tenant_id,username,password,full_name,role,is_active,failed_logins) VALUES (%s,%s,%s,%s,%s,TRUE,0)",
                  (tenant_id, 'admin', hash_pw(bootstrap_pw), 'Admin', 'Super Admin'), commit=True)
                if generated:
                    print('=' * 70)
                    print('FIRST-RUN SETUP: no admin user existed, so one was created.')
                    print('  Username: admin')
                    print(f'  Password: {bootstrap_pw}')
                    print('Log in once and change this password immediately (Settings > Change')
                    print('Password), or set ADMIN_BOOTSTRAP_PASSWORD in your environment before')
                    print('the next first-time deploy to choose your own initial password.')
                    print('=' * 70)
        except Exception as ex:
            try: get_db().rollback()
            except Exception: pass
            print('schema bootstrap failed:', ex)

    if username.lower() == 'admin':
        ensure_schema_and_bootstrap_admin()

    if client_code:
        user = q("""SELECT u.* FROM users u JOIN tenants t ON t.id=u.tenant_id
                    WHERE LOWER(t.client_code)=LOWER(%s) AND LOWER(u.username)=LOWER(%s) LIMIT 1""", (client_code,username), one=True)
    else:
        user = q("SELECT * FROM users WHERE LOWER(username)=LOWER(%s) LIMIT 1", (username,), one=True)

    def record_failed(u):
        try:
            q("INSERT INTO login_history (tenant_id,user_id,username,status,ip_address) VALUES (%s,%s,%s,%s,%s)",
              (u.get('tenant_id') if u else None, u['id'] if u else None, username, 'Failed', ip), commit=True)
            if u:
                new_count = (u.get('failed_logins') or 0) + 1
                if new_count >= MAX_FAILED_LOGINS:
                    q("UPDATE users SET failed_logins=%s, locked_until=NOW() + (%s || ' minutes')::interval WHERE id=%s",
                      (new_count, LOCKOUT_MINUTES, u['id']), commit=True)
                else:
                    q("UPDATE users SET failed_logins=%s WHERE id=%s", (new_count, u['id']), commit=True)
        except Exception: pass

    if not user:
        record_failed(None)
        return jsonify({'error':'Invalid username or password'}), 401

    locked_until = user.get('locked_until')
    if locked_until:
        try:
            lu = locked_until if isinstance(locked_until, datetime) else datetime.fromisoformat(str(locked_until))
            if lu > datetime.now():
                mins_left = max(1, int((lu - datetime.now()).total_seconds() // 60) + 1)
                return jsonify({'error': f'Account temporarily locked due to repeated failed logins. Try again in about {mins_left} minute(s).'}), 403
        except Exception:
            pass

    if not verify_pw(user.get('password'), password):
        record_failed(user)
        return jsonify({'error':'Invalid username or password'}), 401

    # Transparently upgrade legacy unsalted SHA-256 hashes to salted PBKDF2 on next successful login.
    if is_legacy_hash(user.get('password')):
        try:
            q("UPDATE users SET password=%s WHERE id=%s", (hash_pw(password), user['id']), commit=True)
        except Exception: pass

    if not user.get('is_active',True):
        return jsonify({'error':'Account disabled. Contact admin.'}), 401
    blocked = subscription_block(user)
    if blocked:
        return jsonify({'error': blocked}), 403
    sa = sys.modules.get('saas')
    if sa:
        second = sa.login_second_factor(user)
        if second is not None:
            return second
    return complete_login(user, ip)

def complete_login(user, ip):
    """Create the staff session (after password, and OTP when two-step verification is on)."""
    token = str(uuid.uuid4())
    csrf_token = secrets.token_hex(16)
    q("UPDATE users SET session_token=%s, failed_logins=0, locked_until=NULL, last_login=NOW() WHERE id=%s", (token, user['id']), commit=True)
    try:
        q("INSERT INTO login_history (tenant_id,user_id,username,status,ip_address) VALUES (%s,%s,%s,%s,%s)",
          (user.get('tenant_id'), user['id'], user['username'], 'Success', ip), commit=True)
    except Exception: pass
    record_active_session(user, token)
    # Staff login replaces any student-portal login in the same browser.
    for k in ('student_id', 'is_student', 'student_session_token', 'owner_user_id', 'partner_id', 'is_partner', 'partner_session_token'):
        session.pop(k, None)
    session.permanent = True
    session['user_id'] = user['id']; session['username'] = user['username']; session['tenant_id'] = user.get('tenant_id')
    session['role'] = user['role']; session['session_token'] = token; session['csrf_token'] = csrf_token
    return jsonify({'success':True,'user':user_payload(user),'csrf_token':csrf_token})

_login_impl = login
def login_with_diagnostics():
    try:
        return _login_impl()
    except Exception as ex:
        try:
            get_db().rollback()
        except Exception:
            pass
        if os.environ.get('LOGIN_DEBUG', '0') == '1':
            return jsonify({'error': f'Login server error: {type(ex).__name__}: {str(ex)[:500]}'}), 500
        return jsonify({'error': 'Login server error. Set LOGIN_DEBUG=1 on the server and redeploy to see the exact error.'}), 500
app.view_functions['login'] = login_with_diagnostics

@app.route('/api/logout', methods=['POST'])
def logout():
    if 'user_id' in session:
        log_action('Logout','Auth')
        q("UPDATE active_sessions SET is_active=FALSE, revoked_at=NOW(), revoked_by=%s WHERE user_id=%s AND session_token=%s",
          (session['user_id'], session['user_id'], session.get('session_token')), commit=True)
    session.clear(); return jsonify({'success':True})

@app.route('/api/me')
@login_required
def me():
    user = q("SELECT id,tenant_id,username,full_name,role,last_login FROM users WHERE id=%s", (session['user_id'],), one=True)
    blocked = subscription_block(user)
    if blocked:
        session.clear()
        return jsonify({'error':blocked,'redirect':'/'}), 403
    if not session.get('csrf_token'):
        session['csrf_token'] = secrets.token_hex(16)
    unread = q("SELECT COUNT(*) AS c FROM notifications WHERE user_id=%s AND is_read=FALSE", (session['user_id'],), one=True)
    payload = user_payload(user)
    payload['last_login'] = serialize(user).get('last_login')
    payload['unread_notifications'] = unread['c'] if unread else 0
    payload['csrf_token'] = session['csrf_token']
    return jsonify(payload)

# DASHBOARD
@app.route('/api/dashboard')
@login_required
def dashboard():
    uid = session['user_id']; fs, fp = student_filter(uid, 's')
    stats = q(f"SELECT COUNT(*) AS student_count, COALESCE(SUM(s.paid),0) AS total_collected, COALESCE(SUM(s.total_fee-s.paid),0) AS outstanding, COALESCE(SUM(s.univ_fee),0) AS univ_fee_total FROM students s WHERE TRUE {fs}", fp, one=True)
    perms = get_user_perms(uid)
    assoc_total = ref_total = 0
    if perms.get('can_view_associates') or is_super_admin():
        a = q("SELECT COALESCE(SUM(amount),0) AS t FROM associates WHERE tenant_id=%s", (current_tenant_id(),), one=True)
        assoc_total = float(a['t'])
    if perms.get('can_view_references') or is_super_admin():
        r = q("SELECT COALESCE(SUM(amount),0) AS t FROM references_ WHERE tenant_id=%s", (current_tenant_id(),), one=True)
        ref_total = float(r['t'])
    stats['assoc_ref_paid'] = assoc_total + ref_total
    today_col = q(f"SELECT COALESCE(SUM(fp.amount),0) AS t FROM fee_payments fp JOIN students s ON s.id=fp.student_id WHERE DATE(fp.created_at)=CURRENT_DATE {fs}", fp, one=True)
    stats['today_collection'] = float(today_col['t'])
    try:
        pending_inst = q(f"SELECT COUNT(*) AS c, COALESCE(SUM(fi.amount),0) AS total FROM fee_installments fi JOIN students s ON s.id=fi.student_id WHERE fi.status='Pending' AND fi.due_date <= CURRENT_DATE {fs}", fp, one=True)
        stats['overdue_count'] = pending_inst['c']; stats['overdue_amount'] = float(pending_inst['total'])
    except Exception: stats['overdue_count'] = 0; stats['overdue_amount'] = 0
    try:
        leads_count = q("SELECT COUNT(*) AS c FROM leads WHERE status != 'Converted' AND tenant_id=%s", (current_tenant_id(),), one=True)
        stats['active_leads'] = leads_count['c']
    except Exception: stats['active_leads'] = 0
    recent = q(f"SELECT s.*, u.full_name AS created_by_name FROM students s LEFT JOIN users u ON u.id=s.created_by WHERE TRUE {fs} ORDER BY s.id DESC LIMIT 6", fp)
    fee_tracker = q(f"SELECT s.* FROM students s WHERE TRUE {fs} AND s.total_fee > s.paid ORDER BY (s.total_fee-s.paid) DESC LIMIT 5", fp)
    univs = q("SELECT u.name, u.color, COUNT(s.id) AS count FROM universities u LEFT JOIN students s ON s.university=u.name AND s.tenant_id=u.tenant_id WHERE u.tenant_id=%s GROUP BY u.name,u.color ORDER BY count DESC LIMIT 10", (current_tenant_id(),))
    user_summary = []
    if is_super_admin():
        user_summary = [serialize(r) for r in q("SELECT u.id, u.full_name, u.role, u.last_login, COUNT(s.id) AS student_count, COALESCE(SUM(s.paid),0) AS total_collected, COALESCE(SUM(s.total_fee-s.paid),0) AS outstanding FROM users u LEFT JOIN students s ON s.created_by=u.id AND s.tenant_id=u.tenant_id WHERE u.tenant_id=%s GROUP BY u.id,u.full_name,u.role,u.last_login ORDER BY student_count DESC", (current_tenant_id(),))]
    try:
        followups = q("SELECT f.*, s.name AS student_name FROM follow_ups f LEFT JOIN students s ON s.id=f.student_id WHERE f.tenant_id=%s AND f.next_date >= CURRENT_DATE AND f.next_date <= CURRENT_DATE+7 AND COALESCE(f.status,'Pending')<>'Done' AND f.created_by=%s ORDER BY f.next_date LIMIT 5", (current_tenant_id(),uid))
    except Exception: followups = []
    expiring_tenants = []
    if is_super_admin():
        try:
            expiring_tenants = [serialize(r) for r in q("""SELECT id,name,plan_name,status,subscription_end,
                (subscription_end - CURRENT_DATE)::int AS days_left
                FROM tenants
                WHERE subscription_end IS NOT NULL AND subscription_end >= CURRENT_DATE AND subscription_end <= CURRENT_DATE + 15
                ORDER BY subscription_end LIMIT 8""")]
        except Exception: expiring_tenants = []
        try:
            rev = q("SELECT COALESCE(SUM(amount),0) AS month_revenue FROM tenant_renewals WHERE created_at >= date_trunc('month', CURRENT_DATE)", one=True)
            due = q("SELECT COUNT(*) AS c FROM tenants WHERE subscription_end IS NOT NULL AND subscription_end <= CURRENT_DATE + 15", one=True)
            pending = q("SELECT COALESCE(SUM(amount),0) AS t, COUNT(*) AS c FROM tenant_renewals WHERE COALESCE(payment_status,'Paid')='Pending'", one=True)
            analytics = q("""SELECT to_char(d::date,'DD Mon') AS day,
                COALESCE((SELECT COUNT(*) FROM login_history lh WHERE DATE(lh.created_at)=d::date AND lh.status='Success'),0)::int AS logins,
                COALESCE((SELECT COUNT(*) FROM students st WHERE DATE(st.created_at)=d::date),0)::int AS students,
                COALESCE((SELECT COUNT(*) FROM documents doc WHERE DATE(doc.created_at)=d::date),0)::int AS documents
                FROM generate_series(CURRENT_DATE-6, CURRENT_DATE, INTERVAL '1 day') AS d ORDER BY d""")
            stats['subscription_revenue'] = float(rev['month_revenue'] or 0)
            stats['renewals_due'] = due['c'] or 0
            stats['pending_subscription_amount'] = float(pending['t'] or 0)
            stats['pending_subscription_count'] = pending['c'] or 0
            usage_analytics = [serialize(r) for r in analytics]
        except Exception:
            stats['subscription_revenue'] = 0; stats['renewals_due'] = 0
            stats['pending_subscription_amount'] = 0; stats['pending_subscription_count'] = 0; usage_analytics = []
    else:
        usage_analytics = []
    # Period (date range) figures + collection trend + monthly target
    tid = current_tenant_id()
    pf, pt = parse_date_value(request.args.get('from')), parse_date_value(request.args.get('to'))
    pcond, pparams = "", []
    if pf: pcond += " AND COALESCE(fp.pay_date,fp.created_at::date) >= %s"; pparams.append(pf)
    if pt: pcond += " AND COALESCE(fp.pay_date,fp.created_at::date) <= %s"; pparams.append(pt)
    pc = q(f"SELECT COALESCE(SUM(fp.amount),0) AS t, COUNT(*)::int AS c FROM fee_payments fp JOIN students s ON s.id=fp.student_id WHERE COALESCE(fp.cheque_status,'')<>'Bounced' {pcond} {fs}", pparams + list(fp), one=True)
    acond, aparams = "", []
    if pf: acond += " AND COALESCE(s.adm_date,s.created_at::date) >= %s"; aparams.append(pf)
    if pt: acond += " AND COALESCE(s.adm_date,s.created_at::date) <= %s"; aparams.append(pt)
    pa = q(f"SELECT COUNT(*)::int AS c, COALESCE(SUM(s.total_fee),0) AS business FROM students s WHERE COALESCE(s.status,'Active')<>'Draft' {acond} {fs}", aparams + list(fp), one=True)
    stats['period_collection'] = float(pc['t'] or 0); stats['period_receipts'] = pc['c']
    stats['period_admissions'] = pa['c']; stats['period_business'] = float(pa['business'] or 0)
    tf_from = date.fromisoformat(pf) if pf else date.today() - timedelta(days=29)
    tf_to = date.fromisoformat(pt) if pt else date.today()
    monthly = (tf_to - tf_from).days > 62
    bucket = "TO_CHAR(COALESCE(fp.pay_date,fp.created_at::date),'YYYY-MM')" if monthly else "COALESCE(fp.pay_date,fp.created_at::date)::text"
    tr = q(f"""SELECT {bucket} AS b, COALESCE(SUM(fp.amount),0) AS amount FROM fee_payments fp JOIN students s ON s.id=fp.student_id
               WHERE COALESCE(fp.cheque_status,'')<>'Bounced' AND COALESCE(fp.pay_date,fp.created_at::date) BETWEEN %s AND %s {fs} GROUP BY 1""",
           [tf_from, tf_to] + list(fp))
    got = {r['b']: float(r['amount'] or 0) for r in tr}
    trend = []
    if monthly:
        y, m = tf_from.year, tf_from.month
        while (y, m) <= (tf_to.year, tf_to.month) and len(trend) < 60:
            k = f"{y}-{m:02d}"; trend.append({'label': k, 'amount': got.get(k, 0)})
            m += 1
            if m > 12: y, m = y + 1, 1
    else:
        dcur = tf_from
        while dcur <= tf_to:
            trend.append({'label': dcur.isoformat(), 'amount': got.get(dcur.isoformat(), 0)}); dcur += timedelta(days=1)
    ten = q("SELECT monthly_target FROM tenants WHERE id=%s", (tid,), one=True) or {}
    mc = q(f"SELECT COALESCE(SUM(fp.amount),0) AS t FROM fee_payments fp JOIN students s ON s.id=fp.student_id WHERE COALESCE(fp.cheque_status,'')<>'Bounced' AND COALESCE(fp.pay_date,fp.created_at::date) >= date_trunc('month', CURRENT_DATE)::date {fs}", list(fp), one=True)
    target = {'monthly_target': float(ten.get('monthly_target') or 0), 'month_collection': float(mc['t'] or 0)}
    return jsonify({'stats':{k:float(v) if isinstance(v,(int,float)) else v for k,v in stats.items()},
                    'trend':trend,'trend_monthly':monthly,'target':target,
                    'recent':[serialize(r) for r in recent],'fee_tracker':[serialize(r) for r in fee_tracker],
                    'universities':univs,'user_summary':user_summary,'permissions':perms,
                    'upcoming_followups':[serialize(r) for r in followups],
                    'expiring_tenants':expiring_tenants,'usage_analytics':usage_analytics})

@app.route('/api/smart-search')
@login_required
def smart_search():
    term = (request.args.get('q') or '').strip()
    if len(term) < 2: return jsonify([])
    like = f"%{term}%"
    uid = session['user_id']; fs, fp = student_filter(uid, 's')
    out = []
    for r in q(f"""SELECT s.id, s.student_code, s.name, s.mobile, s.course, s.university, 'Student' AS kind
                   FROM students s WHERE TRUE {fs}
                   AND (s.student_code ILIKE %s OR s.name ILIKE %s OR s.father ILIKE %s OR s.mobile ILIKE %s OR s.email ILIKE %s OR s.enroll_no ILIKE %s)
                   ORDER BY s.id DESC LIMIT 8""", list(fp)+[like,like,like,like,like,like]):
        out.append({'kind':'Student','id':r['id'],'title':r['name'],'sub':f"{r.get('student_code') or ''} | {r.get('course') or ''} | {r.get('university') or ''}",'action':'student'})
    tf,tp = tenant_filter('l', include_super=True)
    _lf, _lp = lead_scope_sql('l')
    for r in q(f"""SELECT l.id,l.name,l.mobile,l.course,l.university,l.status FROM leads l WHERE TRUE {tf}{_lf}
                   AND (l.name ILIKE %s OR l.mobile ILIKE %s OR l.email ILIKE %s OR l.course ILIKE %s)
                   ORDER BY l.id DESC LIMIT 6""", list(tp)+_lp+[like,like,like,like]):
        out.append({'kind':'Lead','id':r['id'],'title':r['name'],'sub':f"{r.get('mobile') or ''} | {r.get('course') or ''} | {r.get('status') or ''}",'action':'lead'})
    for r in q(f"""SELECT fp.id, fp.receipt_no, fp.amount, fp.pay_date, s.id AS student_id, s.name AS student_name
                   FROM fee_payments fp JOIN students s ON s.id=fp.student_id
                   WHERE TRUE {fs} AND (fp.receipt_no ILIKE %s OR fp.ref_no ILIKE %s OR s.name ILIKE %s)
                   ORDER BY fp.id DESC LIMIT 6""", list(fp)+[like,like,like]):
        out.append({'kind':'Receipt','id':r['student_id'],'title':r['receipt_no'] or f"Payment #{r['id']}",'sub':f"{r.get('student_name')} | Rs {r.get('amount')} | {r.get('pay_date')}",'action':'student'})
    for r in q(f"""SELECT d.id,d.doc_type,d.student,s.id AS student_id FROM documents d LEFT JOIN students s ON s.id=d.student_id
                   WHERE (d.student_id IS NULL OR d.student_id IN (SELECT id FROM students s WHERE TRUE {fs}))
                   AND (d.doc_type ILIKE %s OR d.student ILIKE %s OR d.file_name ILIKE %s)
                   ORDER BY d.id DESC LIMIT 6""", list(fp)+[like,like,like]):
        out.append({'kind':'Document','id':r.get('student_id') or r['id'],'title':r.get('doc_type') or 'Document','sub':r.get('student') or 'General document','action':'student' if r.get('student_id') else 'documents'})
    return jsonify(out[:20])

@app.route('/api/duplicates')
@login_required
def duplicate_check():
    rows = duplicate_candidates(request.args.get('name'), request.args.get('mobile'), request.args.get('email'), request.args.get('father'), current_tenant_id(), request.args.get('student_id'), request.args.get('aadhar'))
    return jsonify(rows)

@app.route('/api/students/<int:sid>/timeline')
@login_required
def student_timeline(sid):
    uid=session['user_id']; fs, fp = student_filter(uid,'s')
    st=q(f"SELECT * FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    tid=st.get('tenant_id'); items=[]
    def add(kind, title, detail, when):
        items.append({'kind':kind,'title':title,'detail':detail,'created_at':serialize({'x':when}).get('x') if isinstance(when,(datetime,date)) else when})
    add('Admission','Student added',st.get('course') or '',st.get('created_at'))
    for r in q("SELECT * FROM fee_payments WHERE student_id=%s AND tenant_id=%s ORDER BY created_at DESC", (sid,tid)):
        add('Payment',r.get('receipt_no') or 'Fee payment',f"Rs {r.get('amount')} | {r.get('fee_type') or ''}",r.get('created_at') or r.get('pay_date'))
    for r in q("SELECT * FROM documents WHERE student_id=%s AND tenant_id=%s ORDER BY created_at DESC", (sid,tid)):
        add('Document',r.get('doc_type') or 'Document',r.get('status') or '',r.get('created_at') or r.get('issue_date'))
    for r in q("SELECT * FROM follow_ups WHERE student_id=%s AND tenant_id=%s ORDER BY created_at DESC", (sid,tid)):
        add('Follow-up',r.get('follow_type') or 'Follow-up',r.get('note') or '',r.get('created_at'))
    for r in q("SELECT * FROM activity_logs WHERE record_id=%s AND module_name='Student' ORDER BY created_at DESC LIMIT 20", (sid,)):
        add(r.get('action_type') or 'Activity',r.get('module_name') or 'Student',r.get('detail') or '',r.get('created_at'))
    items.sort(key=lambda x: str(x.get('created_at') or ''), reverse=True)
    return jsonify(items)

@app.route('/api/students/<int:sid>/notes', methods=['GET','POST'])
@login_required
def student_notes_api(sid):
    uid=session['user_id']; fs, fp = student_filter(uid,'s')
    st=q(f"SELECT id,tenant_id,name FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    if request.method == 'POST':
        note=(request.json or {}).get('note','').strip()
        if not note: return jsonify({'error':'Note required'}), 400
        row=q_ret("INSERT INTO student_notes (tenant_id,student_id,created_by,note,is_pinned) VALUES (%s,%s,%s,%s,%s) RETURNING *",
                  (st.get('tenant_id'),sid,uid,note,bool((request.json or {}).get('is_pinned'))))
        log_action('Add','Student Note',sid,st.get('name'))
        return jsonify(serialize(row)), 201
    rows=q("""SELECT sn.*, u.full_name AS by_name FROM student_notes sn
              LEFT JOIN users u ON u.id=sn.created_by
              WHERE sn.student_id=%s AND sn.tenant_id=%s ORDER BY sn.is_pinned DESC, sn.id DESC""", (sid,st.get('tenant_id')))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/student-notes/<int:nid>/pin', methods=['PUT'])
@login_required
def pin_student_note(nid):
    row=q_ret("""UPDATE student_notes SET is_pinned=%s WHERE id=%s AND tenant_id=%s RETURNING *""",
              (bool((request.json or {}).get('is_pinned')),nid,current_tenant_id()))
    if not row and is_super_admin():
        row=q_ret("UPDATE student_notes SET is_pinned=%s WHERE id=%s RETURNING *", (bool((request.json or {}).get('is_pinned')),nid))
    if not row: return jsonify({'error':'Note not found'}), 404
    return jsonify(serialize(row))

@app.route('/api/student-notes/<int:nid>', methods=['DELETE'])
@login_required
def delete_student_note(nid):
    if is_super_admin(): q("DELETE FROM student_notes WHERE id=%s", (nid,), commit=True)
    else: q("DELETE FROM student_notes WHERE id=%s AND tenant_id=%s", (nid,current_tenant_id()), commit=True)
    return jsonify({'success':True})

@app.route('/api/insights')
@login_required
def app_insights():
    uid=session['user_id']; fs, fp = student_filter(uid,'s')
    insights=[]
    try:
        inactive=q("SELECT COUNT(*) AS c FROM leads WHERE status NOT IN ('Converted','Lost') AND created_at < NOW()-INTERVAL '7 days' AND tenant_id=%s", (current_tenant_id(),), one=True)
        if inactive and inactive['c']: insights.append({'type':'CRM','title':'Inactive leads', 'detail':f"{inactive['c']} leads have not been updated for 7 days."})
    except Exception: pass
    try:
        due=q(f"SELECT COUNT(*) AS c, COALESCE(SUM(fi.amount),0) AS amount FROM fee_installments fi JOIN students s ON s.id=fi.student_id WHERE fi.status='Pending' AND fi.due_date<CURRENT_DATE {fs}", fp, one=True)
        if due and due['c']: insights.append({'type':'Finance','title':'Overdue fee recovery', 'detail':f"{due['c']} installments are overdue, about Rs {float(due['amount'] or 0):,.0f}."})
    except Exception: pass
    try:
        docs=q(f"SELECT COUNT(*) AS c FROM students s WHERE TRUE {fs} AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.student_id=s.id)", fp, one=True)
        if docs and docs['c']: insights.append({'type':'Documents','title':'No documents uploaded', 'detail':f"{docs['c']} students have missing documents."})
    except Exception: pass
    try:
        course=q(f"SELECT COALESCE(course,'Unknown') AS course, COUNT(*) AS c, COALESCE(SUM(paid),0) AS paid FROM students s WHERE TRUE {fs} GROUP BY COALESCE(course,'Unknown') ORDER BY paid ASC LIMIT 1", fp, one=True)
        if course and course['c']: insights.append({'type':'Business','title':'Course watch', 'detail':f"{course['course']} collections need attention."})
    except Exception: pass
    return jsonify(insights[:8])

@app.route('/api/document-alerts')
@login_required
@require_perm('can_view_documents')
def document_alerts():
    uid=session['user_id']; fs, fp = student_filter(uid,'s')
    rows=q(f"""SELECT d.*, s.name AS student_name, (d.expiry_date - CURRENT_DATE)::int AS days_left FROM documents d JOIN students s ON s.id=d.student_id
              WHERE d.expiry_date IS NOT NULL AND d.expiry_date <= CURRENT_DATE+30 {fs}
              ORDER BY d.expiry_date LIMIT 30""", fp)
    return jsonify([serialize(r) for r in rows])

@app.route('/api/approvals', methods=['GET','POST'])
@login_required
def approvals_api():
    if request.method == 'POST':
        d=request.json or {}; reason=(d.get('reason') or '').strip()
        if not reason: return jsonify({'error':'Reason required'}), 400
        row=q_ret("""INSERT INTO approval_requests (tenant_id,requested_by,module_name,record_id,action_type,reason,status)
                     VALUES (%s,%s,%s,%s,%s,%s,'Pending') RETURNING *""",
                  (current_tenant_id(),session['user_id'],d.get('module_name') or 'General',d.get('record_id') or None,d.get('action_type') or 'Approval',reason))
        try:
            admins=q("SELECT id FROM users WHERE tenant_id=%s AND role IN ('Admin','Super Admin') AND is_active=TRUE", (current_tenant_id(),))
            for a in admins: notify_user(a['id'],'Approval Request',reason,'info')
        except Exception: pass
        return jsonify(serialize(row)), 201
    if is_super_admin():
        rows=q("""SELECT ar.*, u.full_name AS requested_by_name, t.name AS tenant_name FROM approval_requests ar
                  LEFT JOIN users u ON u.id=ar.requested_by LEFT JOIN tenants t ON t.id=ar.tenant_id
                  ORDER BY ar.id DESC LIMIT 100""")
    elif is_admin():
        rows=q("""SELECT ar.*, u.full_name AS requested_by_name FROM approval_requests ar
                  LEFT JOIN users u ON u.id=ar.requested_by WHERE ar.tenant_id=%s ORDER BY ar.id DESC LIMIT 100""", (current_tenant_id(),))
    else:
        rows=q("""SELECT ar.*, u.full_name AS requested_by_name FROM approval_requests ar
                  LEFT JOIN users u ON u.id=ar.requested_by WHERE ar.tenant_id=%s AND ar.requested_by=%s ORDER BY ar.id DESC LIMIT 100""", (current_tenant_id(),session['user_id']))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/approvals/<int:aid>/status', methods=['PUT'])
@login_required
@admin_required
def approval_status(aid):
    status=(request.json or {}).get('status') or 'Approved'
    if status not in ('Approved','Rejected','Pending'): return jsonify({'error':'Invalid status'}), 400
    if is_super_admin():
        row=q_ret("UPDATE approval_requests SET status=%s, decided_by=%s, decided_at=NOW() WHERE id=%s RETURNING *", (status,session['user_id'],aid))
    else:
        row=q_ret("UPDATE approval_requests SET status=%s, decided_by=%s, decided_at=NOW() WHERE id=%s AND tenant_id=%s RETURNING *", (status,session['user_id'],aid,current_tenant_id()))
    if not row: return jsonify({'error':'Approval not found'}), 404
    log_action(status,'Approval',aid,row.get('reason'))
    return jsonify(serialize(row))

@app.route('/api/work/today')
@login_required
def work_today():
    uid=session['user_id']; fs, fp = student_filter(uid,'s')
    tasks=[]
    for r in q("SELECT f.*, s.name AS student_name, l.name AS lead_name FROM follow_ups f LEFT JOIN students s ON s.id=f.student_id LEFT JOIN leads l ON l.id=f.lead_id WHERE f.tenant_id=%s AND f.next_date<=CURRENT_DATE AND COALESCE(f.status,'Pending')<>'Done' AND (f.created_by=%s OR %s) ORDER BY f.next_date LIMIT 12", (current_tenant_id(),uid,is_admin())):
        tasks.append({'type':'Follow-up','title':r.get('student_name') or r.get('lead_name') or 'Follow-up','detail':r.get('note'),'date':serialize(r).get('next_date')})
    for r in q(f"SELECT fi.*, s.name AS student_name, s.mobile FROM fee_installments fi JOIN students s ON s.id=fi.student_id WHERE fi.status='Pending' AND fi.due_date<=CURRENT_DATE {fs} ORDER BY fi.due_date LIMIT 12", fp):
        tasks.append({'type':'Fee Due','title':r.get('student_name'),'detail':f"Rs {r.get('amount')} due",'date':serialize(r).get('due_date'),'student_id':r.get('student_id')})
    required = ['Aadhar Card','10th Marksheet','12th Marksheet','Graduation Certificate']
    for r in q(f"SELECT s.id,s.name,COUNT(d.id) AS docs FROM students s LEFT JOIN documents d ON d.student_id=s.id WHERE TRUE {fs} GROUP BY s.id,s.name HAVING COUNT(d.id)<%s ORDER BY s.id DESC LIMIT 10", list(fp)+[len(required)]):
        tasks.append({'type':'Documents','title':r.get('name'),'detail':f"{r.get('docs')}/{len(required)} basic docs uploaded",'student_id':r.get('id')})
    return jsonify(tasks[:25])

@app.route('/api/leads/pipeline')
@login_required
def lead_pipeline():
    tf,tp = tenant_filter('l', include_super=True)
    lf, lp = lead_scope_sql('l')
    rows=q(f"SELECT l.* FROM leads l WHERE TRUE {tf}{lf} ORDER BY l.id DESC", list(tp)+lp)
    stages=['New','Contacted','Interested','Document Pending','Converted','Lost']
    out={s:[] for s in stages}
    for r in rows:
        sr=serialize(r); out.setdefault(sr.get('status') or 'New', []).append(sr)
    return jsonify(out)

@app.route('/api/leads/<int:lid>/status', methods=['PUT'])
@login_required
@require_perm('can_manage_leads')
def lead_status_update(lid):
    d = request.json or {}
    status=d.get('status') or 'New'
    if status not in ('New','Contacted','Interested','Document Pending','Converted','Lost'): return jsonify({'error':'Invalid status'}), 400
    tf,tp=tenant_filter('', include_super=True)
    old=q("SELECT status, lost_reason FROM leads WHERE id=%s"+tf, (lid,*tp), one=True)
    if not old: return jsonify({'error':'Lead not found'}), 404
    row=q_ret("UPDATE leads SET status=%s, lost_reason=CASE WHEN %s='Lost' THEN COALESCE(%s, lost_reason) ELSE lost_reason END WHERE id=%s"+tf+" RETURNING *", (status,status,d.get('lost_reason') or None,lid,*tp))
    log_action('Status','Lead',lid,status,{'status':[old.get('status'),status]} if old.get('status')!=status else None)
    return jsonify(serialize(row))

@app.route('/api/fee-calendar')
@login_required
def fee_calendar():
    uid=session['user_id']; fs, fp=student_filter(uid,'s')
    rows=q(f"SELECT fi.*, s.name AS student_name, s.mobile, s.university FROM fee_installments fi JOIN students s ON s.id=fi.student_id WHERE fi.status='Pending' AND fi.due_date BETWEEN CURRENT_DATE-7 AND CURRENT_DATE+30 {fs} ORDER BY fi.due_date", fp)
    return jsonify([serialize(r) for r in rows])

@app.route('/api/analytics/funnel')
@login_required
def admission_funnel():
    tf,tp=tenant_filter('l', include_super=True)
    rows=q(f"SELECT status, COUNT(*) AS c FROM leads l WHERE TRUE {tf} GROUP BY status", tp)
    data={r['status'] or 'New':r['c'] for r in rows}
    converted=data.get('Converted',0); total=sum(data.values()) or 1
    course=q(f"SELECT COALESCE(course,'Unknown') AS course, COUNT(*) AS c FROM leads l WHERE TRUE {tf} GROUP BY COALESCE(course,'Unknown') ORDER BY c DESC LIMIT 8", tp)
    return jsonify({'stages':data,'conversion_rate':round(converted*100/total,2),'course_wise':[serialize(r) for r in course]})

@app.route('/api/reports/custom', methods=['POST'])
@login_required
def custom_report():
    perms = get_user_perms(session['user_id'])
    if not (is_super_admin() or perms.get('can_view_student_report') or perms.get('can_view_fee_report') or perms.get('can_view_leads_report')):
        return jsonify({'error':'Permission denied: reports'}), 403
    d=request.json or {}; entity=d.get('entity') or 'students'
    allowed={
        'students':['student_code','name','father','mobile','email','course','subject','university','batch','status','total_fee','paid','adm_date'],
        'leads':['name','mobile','email','course','university','source','status','follow_up_date','created_at'],
        'payments':['receipt_no','student_name','amount','fee_type','pay_mode','ref_no','pay_date']
    }
    cols=[c for c in (d.get('columns') or allowed.get(entity,[])) if c in allowed.get(entity,[])]
    if not cols: cols=allowed.get(entity,[])[:6]
    uid=session['user_id']; fs, fp=student_filter(uid,'s')
    if entity=='students':
        rows=q(f"SELECT {','.join(cols)} FROM students s WHERE TRUE {fs} ORDER BY s.id DESC", fp)
    elif entity=='leads':
        tf,tp=tenant_filter('l', include_super=True)
        rows=q(f"SELECT {','.join(cols)} FROM leads l WHERE TRUE {tf} ORDER BY l.id DESC", tp)
    else:
        select_cols=[]
        for c in cols:
            select_cols.append("s.name AS student_name" if c=='student_name' else f"fp.{c}")
        rows=q(f"SELECT {','.join(select_cols)} FROM fee_payments fp JOIN students s ON s.id=fp.student_id WHERE TRUE {fs} ORDER BY fp.id DESC", fp)
    csv_rows=[[r.get(c,'') for c in cols] for r in rows]
    return csv_response(csv_rows, cols, f'Custom_{entity}_{datetime.now().strftime("%Y%m%d")}.csv')

# STUDENTS
@app.route('/api/wallets', methods=['GET'])
@login_required
def get_wallets():
    tid = current_tenant_id()
    if is_super_admin() and request.args.get('tenant_id'):
        tid = int(request.args.get('tenant_id'))
    rows = q("""SELECT we.*, u.full_name AS by_name, s.name AS student_name, s.student_code, t.name AS tenant_name
                FROM wallet_entries we LEFT JOIN users u ON u.id=we.created_by
                LEFT JOIN students s ON s.id=we.student_id AND s.tenant_id=we.tenant_id
                LEFT JOIN tenants t ON t.id=we.tenant_id
                WHERE we.tenant_id=%s ORDER BY we.id DESC""", (tid,))
    balance = sum((float(r.get('amount') or 0) if r.get('entry_type')=='Credit' else -float(r.get('amount') or 0)) for r in rows)
    return jsonify({'balance': max(balance, 0), 'entries': [serialize(r) for r in rows]})

def can_manage_wallet_entry():
    return is_super_admin() or is_admin() or get_user_perms(session.get('user_id')).get('can_manage_accounts')

def wallet_balance(tid, exclude_id=None):
    sql = "SELECT COALESCE(SUM(CASE WHEN entry_type='Credit' THEN amount ELSE -amount END),0) AS balance FROM wallet_entries WHERE tenant_id=%s"
    params = [tid]
    if exclude_id:
        sql += " AND id<>%s"; params.append(exclude_id)
    row = q(sql, params, one=True)
    return float((row or {}).get('balance') or 0)

def parse_wallet_payload(d, existing_id=None):
    amount = float(d.get('amount',0) or 0)
    if amount <= 0: return None, ({'error':'Amount required'}, 400)
    et = 'Credit' if d.get('entry_type') == 'Credit' else 'Debit'
    tid = int(d.get('tenant_id') or current_tenant_id())
    if et == 'Credit' and not is_super_admin():
        return None, ({'error':'Only the Super Admin can add a credit entry'}, 403)
    if is_super_admin() and et == 'Credit' and not d.get('tenant_id'):
        return None, ({'error':'Select a client for the credit entry'}, 400)
    if not is_super_admin() and tid != current_tenant_id():
        return None, ({'error':'Access denied'}, 403)
    student_id = d.get('student_id') or None
    if et == 'Debit':
        if not student_id:
            return None, ({'error':'Select a student for the debit entry'}, 400)
        if wallet_balance(tid, existing_id) < amount:
            return None, ({'error':'You do not have sufficient balance'}, 400)
    if student_id:
        st = q("SELECT id FROM students WHERE id=%s AND tenant_id=%s", (int(student_id),tid), one=True)
        if not st: return None, ({'error':'Student not found in selected tenant'}, 404)
    return {'tenant_id':tid,'entry_type':et,'amount':amount,'student_id':student_id}, None

@app.route('/api/wallets', methods=['POST'])
@login_required
def add_wallet_entry():
    if not can_manage_wallet_entry(): return jsonify({'error':'Permission denied: wallet'}), 403
    d = request.json or {}; uid=session['user_id']
    parsed, err = parse_wallet_payload(d)
    if err: return jsonify(err[0]), err[1]
    row = q_ret("""INSERT INTO wallet_entries (tenant_id,owner_type,owner_id,entry_type,amount,note,created_by,student_id,fee_type,ref_no)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (parsed['tenant_id'],d.get('owner_type') or 'tenant',d.get('owner_id'),parsed['entry_type'],parsed['amount'],d.get('note'),uid,parsed['student_id'],d.get('fee_type'),d.get('ref_no')))
    log_action(parsed['entry_type'], 'Wallet', row.get('id') if row else None, d.get('note'))
    return jsonify(serialize(row)), 201

@app.route('/api/wallets/<int:wid>', methods=['PUT'])
@login_required
def update_wallet_entry(wid):
    if not can_manage_wallet_entry(): return jsonify({'error':'Permission denied: wallet'}), 403
    old = q("SELECT * FROM wallet_entries WHERE id=%s", (wid,), one=True)
    if not old: return jsonify({'error':'Wallet entry not found'}), 404
    if not is_super_admin() and old.get('tenant_id') != current_tenant_id():
        return jsonify({'error':'Access denied'}), 403
    d = request.json or {}
    parsed, err = parse_wallet_payload(d, wid)
    if err: return jsonify(err[0]), err[1]
    row = q_ret("""UPDATE wallet_entries SET tenant_id=%s, owner_type=%s, owner_id=%s, entry_type=%s, amount=%s,
                   note=%s, student_id=%s, fee_type=%s, ref_no=%s WHERE id=%s RETURNING *""",
                (parsed['tenant_id'],d.get('owner_type') or 'tenant',d.get('owner_id'),parsed['entry_type'],parsed['amount'],
                 d.get('note'),parsed['student_id'],d.get('fee_type'),d.get('ref_no'),wid))
    log_action('Update', 'Wallet', wid, d.get('note'))
    return jsonify(serialize(row))

@app.route('/api/wallets/<int:wid>', methods=['DELETE'])
@login_required
def delete_wallet_entry(wid):
    if not can_manage_wallet_entry(): return jsonify({'error':'Permission denied: wallet'}), 403
    old = q("SELECT * FROM wallet_entries WHERE id=%s", (wid,), one=True)
    if not old: return jsonify({'error':'Wallet entry not found'}), 404
    if not is_super_admin() and old.get('tenant_id') != current_tenant_id():
        return jsonify({'error':'Access denied'}), 403
    q("DELETE FROM wallet_entries WHERE id=%s", (wid,), commit=True)
    log_action('Delete', 'Wallet', wid, old.get('note'))
    return jsonify({'success':True})

@app.route('/api/students', methods=['GET'])
@login_required
def get_students():
    uid = session['user_id']; search = request.args.get('q','').strip()
    univ = request.args.get('university',''); status = request.args.get('status','')
    registration = request.args.get('registration','').strip().lower()
    target_user = request.args.get('user_id'); sess_id = request.args.get('session_id')
    fs, fp = student_filter(uid, 's')
    sql = f"""SELECT s.*, u.full_name AS created_by_name, ac.name AS session_name,
              (SELECT MAX(COALESCE(fp.pay_date, fp.created_at::date)) FROM fee_payments fp WHERE fp.student_id=s.id) AS last_payment_date,
              (SELECT MIN(fi.due_date) FROM fee_installments fi WHERE fi.student_id=s.id AND COALESCE(fi.status,'Pending')<>'Paid') AS next_due_date,
              (SELECT COUNT(*) FROM documents dd WHERE dd.student_id=s.id)::int AS docs_count
              FROM students s LEFT JOIN users u ON u.id=s.created_by LEFT JOIN academic_sessions ac ON ac.id=s.session_id WHERE TRUE {fs}"""
    params = list(fp)
    if is_super_admin() and target_user: sql += " AND s.created_by=%s"; params.append(int(target_user))
    if search:
        sql += " AND (s.student_code ILIKE %s OR s.name ILIKE %s OR s.father ILIKE %s OR s.mobile ILIKE %s OR s.course ILIKE %s OR s.university ILIKE %s OR s.enroll_no ILIKE %s)"
        p = f'%{search}%'; params += [p,p,p,p,p,p,p]
    if univ: sql += " AND s.university=%s"; params.append(univ)
    if registration in ('unregistered','draft','partial'):
        sql += " AND COALESCE(s.status,'Draft')='Draft'"
    elif status:
        sql += " AND s.status=%s"; params.append(status)
    else:
        sql += " AND COALESCE(s.status,'Active')<>'Draft'"
    if sess_id: sql += " AND s.session_id=%s"; params.append(int(sess_id))
    sql += " ORDER BY s.id DESC"
    return jsonify([serialize(r) for r in q(sql, params)])

@app.route('/api/students', methods=['POST'])
@login_required
@require_perm('can_add_student')
def add_student():
    d = request.json or {}; uid = session['user_id']
    if d.get('university'): d['university'] = canonical_university(current_tenant_id(), d['university'])
    partial = bool(d.get('is_partial'))
    if partial and not (is_super_admin() or get_user_perms(uid).get('can_save_partial_student')): return jsonify({'error':'Permission denied: can_save_partial_student'}), 403
    if not partial and (not d.get('name') or not d.get('mobile') or not d.get('father')): return jsonify({'error':'Name, Mobile and Father Name are required'}), 400
    univs = get_user_univs(uid)
    if univs and d.get('university') not in univs: return jsonify({'error':'Not assigned to this university'}), 403
    active_sess = get_active_session()
    tid = current_tenant_id()
    if d.get('aadhar') and q("SELECT id FROM students WHERE tenant_id=%s AND NULLIF(regexp_replace(COALESCE(aadhar,''),'\\D','','g'),'')=%s LIMIT 1", (tid, re.sub(r'\D','',str(d.get('aadhar')))), one=True):
        return jsonify({'error':'Same Aadhar number already exists'}), 400
    limit_error = check_tenant_limit(tid, 'students')
    if limit_error: return jsonify({'error':limit_error}), 403
    row = q_ret("""INSERT INTO students (tenant_id,created_by,session_id,name,father,mother,dob,gender,mobile,email,aadhar,address,state,district,pincode,course,branch,subject,university,batch,enroll_no,roll_no,adm_date,remarks,total_fee,paid,univ_fee,pay_mode,utr,doc_notes,status,apaar_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
               (tid, uid, active_sess['id'] if active_sess else None, d.get('name'), d.get('father'), d.get('mother'),
                d.get('dob') or None, d.get('gender'), d.get('mobile'), d.get('email'), d.get('aadhar'), d.get('address'),
                d.get('state'), d.get('district'), d.get('pincode'), d.get('course'), d.get('branch'), d.get('subject'), d.get('university'), d.get('batch'), d.get('enroll_no'), d.get('roll_no'),
                d.get('adm_date') or None, d.get('remarks'), d.get('total_fee',0), d.get('paid',0),
                d.get('univ_fee',0), d.get('pay_mode'), d.get('utr'), d.get('doc_notes'), 'Draft' if partial else 'Active', d.get('apaar_id')))
    paid = float(d.get('paid',0) or 0)
    if paid > 0 and row:
        conn = get_db(); cur = conn.cursor()
        cur.execute("INSERT INTO fee_payments (tenant_id,student_id,recorded_by,amount,fee_type,pay_mode,ref_no,pay_date) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                    (tid,row['id'],uid,paid,'Initial Payment',d.get('pay_mode'),d.get('utr'),d.get('adm_date') or None))
        payment_id = cur.fetchone()['id']
        cur.execute("UPDATE fee_payments SET receipt_no=%s WHERE id=%s", (next_receipt_no(payment_id, tid), payment_id))
        conn.commit()
    if row:
        assign_student_code(row['id'])
        save_phd_topic(row['id'], d)
        ensure_phd_tracking(row['id'])
        row = q('SELECT * FROM students WHERE id=%s', (row['id'],), one=True)
    warnings = []
    if row and isinstance(d.get('fee_components'), list):
        warnings += sync_student_fee_structure(row['id'], tid, uid, d['fee_components'])
    if row and isinstance(d.get('univ_components'), list):
        warnings += sync_university_structure(row['id'], tid, uid, d['univ_components'])
    elif row and float(d.get('univ_fee',0) or 0) > 0:
        q_ret("INSERT INTO university_payables (tenant_id,student_id,created_by,university,student,amount,fee_type,status,remarks) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (tid,row['id'],uid,d.get('university'),d.get('name'),d.get('univ_fee',0),'Tuition','Pending','Auto from student admission'))
    if row and isinstance(d.get('commissions'), dict):
        warnings += _sync_commissions(row['id'], d['commissions'])
    if row and (d.get('guide_id') or d.get('co_guide_id') or d.get('viva_date')):
        try:
            if d.get('viva_date'): save_viva_date(row['id'], d.get('viva_date'))
            if d.get('guide_id'): assign_student_to_guide(row['id'], d.get('guide_id'))
            if d.get('co_guide_id'): assign_student_to_guide(row['id'], d.get('co_guide_id'), 'co_guide')
        except ValueError as e:
            return jsonify({'error':str(e)}), 400
    log_action('Add','Student',row['id'] if row else None, d.get('name'))
    if row: row = q('SELECT * FROM students WHERE id=%s', (row['id'],), one=True)
    out = serialize(row); out['warnings'] = warnings
    sp_ = sys.modules.get('student_portal')
    if sp_ and out.get('id') and not partial: sp_.auto_portal_login(out['id'])
    return jsonify(out), 201

@app.route('/api/students/<int:sid>', methods=['GET'])
@login_required
def get_student(sid):
    uid = session['user_id']; fs, fp = student_filter(uid,'s')
    row = q(f"SELECT s.* FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True)
    if not row: return jsonify({'error':'Not found or access denied'}), 404
    tid = row.get('tenant_id')
    photo = q("SELECT * FROM student_photos WHERE student_id=%s AND tenant_id=%s ORDER BY id DESC LIMIT 1", (sid,tid), one=True)
    payments = q("SELECT fp.*, u.full_name AS by_name FROM fee_payments fp LEFT JOIN users u ON u.id=fp.recorded_by WHERE fp.student_id=%s AND fp.tenant_id=%s ORDER BY fp.id DESC", (sid,tid))
    installments = q("SELECT * FROM fee_installments WHERE student_id=%s AND tenant_id=%s ORDER BY due_date", (sid,tid))
    university_payments = q("SELECT * FROM university_payables WHERE student_id=%s AND tenant_id=%s ORDER BY id DESC", (sid,tid))
    associates = q("SELECT * FROM associates WHERE tenant_id=%s AND LOWER(TRIM(COALESCE(student,'')))=LOWER(TRIM(%s)) ORDER BY id DESC", (tid,row.get('name')))
    references = q("SELECT * FROM references_ WHERE tenant_id=%s AND LOWER(TRIM(COALESCE(student,'')))=LOWER(TRIM(%s)) ORDER BY id DESC", (tid,row.get('name')))
    followups = q("SELECT f.*, u.full_name AS by_name FROM follow_ups f LEFT JOIN users u ON u.id=f.created_by WHERE f.student_id=%s AND f.tenant_id=%s ORDER BY f.created_at DESC", (sid,tid))
    docs = q("SELECT * FROM documents WHERE student_id=%s AND tenant_id=%s ORDER BY id DESC", (sid,tid))
    guide = q("SELECT g.*, u.name AS university FROM guide_students gs JOIN guides g ON g.id=gs.guide_id JOIN universities u ON u.id=g.university_id WHERE gs.student_id=%s AND g.tenant_id=%s AND COALESCE(gs.role,'guide')='guide' ORDER BY gs.id DESC LIMIT 1", (sid,tid), one=True)
    co_guide = q("SELECT g.id, g.name, g.designation, u.name AS university FROM guide_students gs JOIN guides g ON g.id=gs.guide_id JOIN universities u ON u.id=g.university_id WHERE gs.student_id=%s AND g.tenant_id=%s AND gs.role='co_guide' ORDER BY gs.id DESC LIMIT 1", (sid,tid), one=True)
    row['co_guide'] = serialize(co_guide) if co_guide else None
    row['photo'] = serialize(photo) if photo else None
    row['payments'] = [serialize(r) for r in payments]
    row['installments'] = [serialize(r) for r in installments]
    row['university_payments'] = [serialize(r) for r in university_payments]
    row['associates'] = [serialize(r) for r in associates]
    row['references'] = [serialize(r) for r in references]
    row['followups'] = [serialize(r) for r in followups]
    row['documents'] = [serialize(r) for r in docs]
    row['guide'] = serialize_guide(guide) if guide else None
    return jsonify(serialize(row))

def cleanup_student_related_rows(student_ids=None, student_names=None, tenant_id=None):
    student_ids = list(dict.fromkeys([int(x) for x in (student_ids or []) if x]))
    student_names = list(dict.fromkeys([str(n).strip() for n in (student_names or []) if str(n or '').strip()]))
    deleted = 0
    if student_ids:
        for sql in [
            "DELETE FROM follow_ups WHERE student_id = ANY(%s) AND tenant_id=%s",
            "DELETE FROM documents WHERE student_id = ANY(%s) AND tenant_id=%s",
            "DELETE FROM student_photos WHERE student_id = ANY(%s) AND tenant_id=%s",
            "DELETE FROM fee_payments WHERE student_id = ANY(%s) AND tenant_id=%s",
            "DELETE FROM fee_installments WHERE student_id = ANY(%s) AND tenant_id=%s",
            "DELETE FROM university_payables WHERE student_id = ANY(%s) AND tenant_id=%s",
        ]:
            try:
                deleted += q(sql, (student_ids,tenant_id), commit=True)
            except Exception:
                pass
    if student_names:
        normalized = [n.strip().lower() for n in student_names if n.strip()]
        deleted += q("DELETE FROM expenses WHERE tenant_id=%s AND LOWER(TRIM(COALESCE(student,''))) = ANY(%s)", (tenant_id,normalized), commit=True)
        deleted += q("DELETE FROM documents WHERE tenant_id=%s AND LOWER(TRIM(COALESCE(student,''))) = ANY(%s)", (tenant_id,normalized), commit=True)
        assoc_parent_ids = [r['id'] for r in q("SELECT id FROM associates WHERE tenant_id=%s AND parent_id IS NULL AND LOWER(TRIM(COALESCE(student,''))) = ANY(%s)", (tenant_id,normalized))]
        ref_parent_ids = [r['id'] for r in q("SELECT id FROM references_ WHERE tenant_id=%s AND parent_id IS NULL AND LOWER(TRIM(COALESCE(student,''))) = ANY(%s)", (tenant_id,normalized))]
        if assoc_parent_ids:
            deleted += q("DELETE FROM associates WHERE tenant_id=%s AND parent_id = ANY(%s)", (tenant_id,assoc_parent_ids), commit=True)
            deleted += q("DELETE FROM associates WHERE tenant_id=%s AND id = ANY(%s)", (tenant_id,assoc_parent_ids), commit=True)
        if ref_parent_ids:
            deleted += q("DELETE FROM references_ WHERE tenant_id=%s AND parent_id = ANY(%s)", (tenant_id,ref_parent_ids), commit=True)
            deleted += q("DELETE FROM references_ WHERE tenant_id=%s AND id = ANY(%s)", (tenant_id,ref_parent_ids), commit=True)
    return deleted

@app.route('/api/students/<int:sid>', methods=['PUT'])
@login_required
@require_perm('can_edit_student')
def update_student(sid):
    uid = session['user_id']; fs, fp = student_filter(uid)
    existing = q(f"SELECT * FROM students WHERE id=%s {fs}", [sid]+list(fp), one=True)
    if not existing:
        return jsonify({'error':'Not found or access denied'}), 404
    d = request.json or {}
    if d.get('university'): d['university'] = canonical_university(existing.get('tenant_id'), d['university'])
    if d.get('aadhar') and q("SELECT id FROM students WHERE tenant_id=%s AND id<>%s AND NULLIF(regexp_replace(COALESCE(aadhar,''),'\\D','','g'),'')=%s LIMIT 1", (existing.get('tenant_id'), sid, re.sub(r'\D','',str(d.get('aadhar')))), one=True):
        return jsonify({'error':'Same Aadhar number already exists'}), 400
    safe_name = d.get('name') if (existing.get('status') == 'Draft') else existing.get('name')
    row = q_ret("""UPDATE students SET name=%s,father=%s,mother=%s,dob=%s,gender=%s,mobile=%s,email=%s,aadhar=%s,address=%s,state=%s,district=%s,pincode=%s,course=%s,branch=%s,subject=%s,university=%s,batch=%s,enroll_no=%s,roll_no=%s,adm_date=%s,remarks=%s,total_fee=%s,univ_fee=%s,pay_mode=%s,utr=%s,doc_notes=%s,status=%s,apaar_id=%s WHERE id=%s RETURNING *""",
               (safe_name,d.get('father'),d.get('mother'),d.get('dob') or None,d.get('gender'),d.get('mobile'),d.get('email'),d.get('aadhar'),d.get('address'),d.get('state'),d.get('district'),d.get('pincode'),d.get('course'),d.get('branch'),d.get('subject'),d.get('university'),d.get('batch'),d.get('enroll_no'),d.get('roll_no'),d.get('adm_date') or None,d.get('remarks'),d.get('total_fee',0),d.get('univ_fee',0),d.get('pay_mode'),d.get('utr'),d.get('doc_notes'),d.get('status','Active'),d.get('apaar_id'),sid))
    try:
        if 'viva_date' in d: save_viva_date(sid, d.get('viva_date'))
        assign_student_to_guide(sid, d.get('guide_id'))
        if 'co_guide_id' in d: assign_student_to_guide(sid, d.get('co_guide_id'), 'co_guide')
    except ValueError as e:
        return jsonify({'error':str(e)}), 400
    # Totals always follow the components when components exist (the typed
    # total_fee / univ_fee is only used for students without any components).
    warnings = []
    stid = existing.get('tenant_id')
    if isinstance(d.get('fee_components'), list):
        warnings += sync_student_fee_structure(sid, stid, uid, d['fee_components'])
    elif q("SELECT 1 FROM fee_installments WHERE student_id=%s LIMIT 1", (sid,), one=True):
        refresh_student_fee_total(sid)
    if isinstance(d.get('univ_components'), list):
        warnings += sync_university_structure(sid, stid, uid, d['univ_components'])
    elif q("SELECT 1 FROM university_payables WHERE student_id=%s LIMIT 1", (sid,), one=True):
        refresh_student_univ_fee(sid)
    if isinstance(d.get('commissions'), dict):
        warnings += _sync_commissions(sid, d['commissions'])
    save_phd_topic(sid, d)
    ensure_phd_tracking(sid)
    row = q('SELECT * FROM students WHERE id=%s', (sid,), one=True)
    log_action('Edit','Student',sid,row.get('name'), diff_rows(existing, row, ['name','father','mother','dob','gender','mobile','email','aadhar','address','state','district','pincode','course','branch','subject','university','batch','enroll_no','roll_no','adm_date','status','total_fee','univ_fee','apaar_id','remarks']))
    out = serialize(row); out['warnings'] = warnings
    return jsonify(out)


TOPIC_STATUSES = ('Proposed', 'Submitted', 'Approved', 'Changed', 'Rejected')

def is_phd_course(course):
    c = re.sub(r'[^a-z]', '', str(course or '').lower())
    return c.startswith('phd') or 'doctor' in c

def ensure_phd_tracking(sid):
    sp = sys.modules.get('student_portal')
    if sp and hasattr(sp, 'ensure_phd_tracking'):
        sp.ensure_phd_tracking(sid)

def save_phd_topic(sid, d):
    """Research topic is kept only for Ph.D students."""
    if 'research_topic' not in d and 'topic_status' not in d:
        return
    st = q("SELECT course, research_topic, topic_status FROM students WHERE id=%s", (sid,), one=True)
    if not st or not is_phd_course(st.get('course')):
        return
    topic = re.sub(r'\s+', ' ', str(d.get('research_topic') if 'research_topic' in d else (st.get('research_topic') or ''))).strip()[:500] or None
    status = d.get('topic_status') if 'topic_status' in d else st.get('topic_status')
    status = status if status in TOPIC_STATUSES else (('Proposed' if topic else None) if not st.get('topic_status') else st.get('topic_status'))
    if topic == st.get('research_topic') and status == st.get('topic_status'):
        return
    q("UPDATE students SET research_topic=%s, topic_status=%s, topic_updated_at=NOW() WHERE id=%s", (topic, status if topic else None, sid), commit=True)

@app.route('/api/students/<int:sid>', methods=['DELETE'])
@login_required
@require_perm('can_delete_student')
def delete_student(sid):
    uid = session['user_id']; fs, fp = student_filter(uid)
    st = q(f"SELECT id,name,tenant_id FROM students WHERE id=%s {fs}", [sid]+list(fp), one=True)
    if not st:
        return jsonify({'error':'Not found or access denied'}), 404
    cleanup_student_related_rows([sid], [st.get('name')], current_tenant_id() if not is_super_admin() else q("SELECT tenant_id FROM students WHERE id=%s", (sid,), one=True).get('tenant_id'))
    log_action('Delete','Student',sid)
    q("DELETE FROM students WHERE id=%s AND tenant_id=%s", (sid,st.get('tenant_id') if st.get('tenant_id') else current_tenant_id()), commit=True)
    return jsonify({'success':True})


@app.route('/api/students/bulk-status', methods=['POST'])
@login_required
@require_perm('can_edit_student')
def bulk_status_students():
    d = request.json or {}
    status = (d.get('status') or '').strip()
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    if not status or not ids: return jsonify({'error':'Select a status and at least one student'}), 400
    fs, fp = student_filter(session['user_id'], 's')
    rows = q(f"SELECT s.id, s.status FROM students s WHERE s.id = ANY(%s) {fs}", [ids] + list(fp))
    ok = [r['id'] for r in rows]
    if ok:
        q("UPDATE students SET status=%s WHERE id = ANY(%s)", (status, ok), commit=True)
        log_action('Bulk Status', 'Student', None, f"{len(ok)} students -> {status}", {'ids': [ok, status]})
    return jsonify({'success': True, 'updated': len(ok)})

@app.route('/api/students/<int:sid>/tags', methods=['PUT'])
@login_required
@require_perm('can_edit_student')
def student_tags(sid):
    fs, fp = student_filter(session['user_id'], 's')
    st = q(f"SELECT s.id, s.tags FROM students s WHERE s.id=%s {fs}", [sid] + list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    tags = ', '.join(dict.fromkeys(t.strip()[:30] for t in str((request.json or {}).get('tags') or '').split(',') if t.strip()))[:300]
    q("UPDATE students SET tags=%s WHERE id=%s", (tags or None, sid), commit=True)
    log_action('Edit', 'Student', sid, 'Tags', {'tags': [st.get('tags'), tags]})
    return jsonify({'success': True, 'tags': tags})

@app.route('/api/students/<int:sid>/documents.zip')
@login_required
@admin_required
def student_documents_zip(sid):
    import zipfile
    fs, fp = student_filter(session['user_id'], 's')
    st = q(f"SELECT s.id, s.name, s.student_code FROM students s WHERE s.id=%s {fs}", [sid] + list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    docs = q("SELECT doc_type, file_path, file_name FROM documents WHERE student_id=%s AND file_path IS NOT NULL", (sid,))
    buf = io.BytesIO(); n = 0
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for dct in docs:
            full = os.path.join(UPLOAD_FOLDER, os.path.basename(dct['file_path']))
            if os.path.exists(full):
                ext = dct['file_path'].rsplit('.', 1)[-1]
                z.write(full, f"{n+1:02d}_{re.sub(r'[^A-Za-z0-9]+','_',dct.get('doc_type') or 'Document')}.{ext}"); n += 1
    if not n: return jsonify({'error':'This student has no document files'}), 404
    log_action('Download', 'Document', sid, f'ZIP ({n} files)')
    fname = re.sub(r'[^A-Za-z0-9]+', '_', f"{st.get('student_code') or sid}_{st.get('name') or ''}_documents") + '.zip'
    return Response(buf.getvalue(), mimetype='application/zip', headers={'Content-Disposition': f'attachment; filename={fname}'})

@app.route('/api/students/bulk-delete', methods=['POST'])
@login_required
@require_perm('can_delete_student')
def bulk_delete_students():
    d = request.json or {}
    uid = session['user_id']; tid = current_tenant_id()
    fs, fp = student_filter(uid, 's')
    sql = f"SELECT s.id,s.name FROM students s WHERE TRUE {fs}"
    params = list(fp)
    selected_ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    if selected_ids:
        sql += " AND s.id = ANY(%s)"; params.append(selected_ids)
    if d.get('university'):
        sql += " AND s.university=%s"; params.append(d.get('university'))
    if d.get('status'):
        sql += " AND s.status=%s"; params.append(d.get('status'))
    rows = q(sql, params)
    ids = [r['id'] for r in rows]
    if not ids:
        return jsonify({'success': True, 'deleted': 0})
    cleanup_student_related_rows(ids, [r.get('name') for r in rows], current_tenant_id())
    q("DELETE FROM students WHERE id = ANY(%s) AND tenant_id=%s", (ids,current_tenant_id()), commit=True)
    log_action('Bulk Delete', 'Student', None, f'{len(ids)} students')
    return jsonify({'success': True, 'deleted': len(ids)})

@app.route('/api/students/<int:sid>/photo', methods=['POST'])
@login_required
def upload_photo(sid):
    uid = session['user_id']; fs, fp = student_filter(uid)
    st = q(f"SELECT tenant_id FROM students WHERE id=%s {fs}", [sid]+list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    if 'photo' not in request.files: return jsonify({'error':'No photo'}), 400
    file = request.files['photo']
    if not allowed_file(file.filename): return jsonify({'error':'Invalid type'}), 400
    file.seek(0, os.SEEK_END); size = file.tell(); file.seek(0)
    storage_error = check_storage_limit(st.get('tenant_id'), size)
    if storage_error: return jsonify({'error':storage_error}), 403
    ext = file.filename.rsplit('.',1)[1].lower()
    filename = f"student_{sid}_photo_{uuid.uuid4().hex[:8]}.{ext}"
    store_upload(file, filename, current_tenant_id())
    q("UPDATE students SET photo_path=%s WHERE id=%s AND tenant_id=%s", (filename,sid,st.get('tenant_id')), commit=True)
    q_ret("INSERT INTO student_photos (tenant_id,student_id,file_path,file_name,uploaded_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
          (st.get('tenant_id'), sid, filename, file.filename, session['user_id']))
    return jsonify({'success':True,'filename':filename,'url':f'/uploads/{filename}'})

# FEE PAYMENTS
@app.route('/api/students/<int:sid>/payments', methods=['GET'])
@login_required
@require_perm('can_view_payments')
def get_payments(sid):
    uid = session['user_id']; fs, fp = student_filter(uid,'s')
    st = q(f"SELECT id,tenant_id FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    rows = q("SELECT fp.*, u.full_name AS by_name FROM fee_payments fp LEFT JOIN users u ON u.id=fp.recorded_by WHERE fp.student_id=%s AND fp.tenant_id=%s ORDER BY fp.id DESC", (sid,st.get('tenant_id')))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/students/<int:sid>/payments', methods=['POST'])
@login_required
@require_perm('can_add_payment')
def add_payment(sid):
    uid = session['user_id']; d = request.json or {}
    try: amount = float(d.get('amount',0) or 0)
    except (TypeError, ValueError): amount = 0
    if amount <= 0: return jsonify({'error':'Enter a valid amount'}), 400
    fs, fp = student_filter(uid)
    student = q(f"SELECT * FROM students WHERE id=%s {fs}", [sid]+list(fp), one=True)
    if not student: return jsonify({'error':'Student not found or access denied'}), 404
    installment_id = d.get('installment_id') or None
    if installment_id and not q("SELECT id FROM fee_installments WHERE id=%s AND student_id=%s", (installment_id, sid), one=True):
        return jsonify({'error':'Selected fee component not found'}), 404
    res = create_fee_payment(student, uid, amount, d.get('fee_type','Tuition Fee'), d.get('pay_mode','Cash'), d.get('ref_no',''),
                             d.get('pay_date') or date.today().isoformat(), d.get('remarks',''), installment_id, d.get('cheque_status'))
    kh = sys.modules.get('khata'); extra = {}
    if kh and (d.get('direct_to_university') or d.get('collected_by_party_id')):
        try: extra = kh.after_fee_payment(student, res['payment_id'], d) or {}
        except Exception as ex:
            try: get_db().rollback()
            except Exception: pass
            extra = {'warning': f'Payment saved, but the provider/university part failed: {ex}'}
    updated = q("SELECT * FROM students WHERE id=%s", (sid,), one=True)
    if d.get('paid_by') or d.get('payer_name'):
        pb = d.get('paid_by') if d.get('paid_by') in ('Student', 'Parent', 'Third Party') else 'Third Party'
        q("UPDATE fee_payments SET paid_by=%s, payer_name=%s, payer_relation=%s WHERE id=%s",
          (pb, (d.get('payer_name') or '').strip()[:120] or None, (d.get('payer_relation') or '').strip()[:60] or None, res['payment_id']), commit=True)
    return jsonify({'success':True,**extra,'new_paid':res['new_paid'],'payment_id':res['payment_id'],'receipt_no':res['receipt_no'],
                    'pay_date':d.get('pay_date') or date.today().isoformat(),'student':serialize(updated)})

def create_fee_payment(student, uid, amount, fee_type, pay_mode, ref_no, pay_date, remarks, installment_id=None, cheque_status=None):
    """Single place that records a student fee payment (staff entry, UPI approval, ...)."""
    sid = student['id']
    conn = get_db(); cur = conn.cursor()
    cur.execute("INSERT INTO fee_payments (tenant_id,student_id,recorded_by,installment_id,amount,fee_type,pay_mode,ref_no,pay_date,remarks,cheque_status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (student.get('tenant_id'),sid,uid,installment_id,amount,fee_type or 'Tuition Fee',pay_mode or 'Cash',ref_no or '',pay_date or date.today().isoformat(),remarks or '',
                 cheque_status if cheque_status in ('Received','Cleared','Bounced') else None))
    payment_id = cur.fetchone()['id']
    receipt_no = next_receipt_no(payment_id, student.get('tenant_id'))
    cur.execute("UPDATE fee_payments SET receipt_no=%s WHERE id=%s", (receipt_no, payment_id))
    if installment_id:
        cur.execute("""UPDATE fee_installments
                       SET status=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= amount THEN 'Paid' ELSE 'Pending' END,
                           paid_date=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= amount THEN CURRENT_DATE ELSE NULL END
                       WHERE id=%s""", (installment_id, installment_id, installment_id))
    # paid is always the real sum of payments (bounced cheques excluded)
    cur.execute("UPDATE students SET paid="+PAID_SUM_SQL+" WHERE id=%s RETURNING paid", (sid,sid))
    new_paid = float(cur.fetchone()['paid'] or 0)
    conn.commit()
    log_action('Payment','Fee',sid,f"Rs{amount} {receipt_no}")
    if uid and new_paid >= float(student.get('total_fee') or 0) > 0:
        notify_user(uid,'Fee cleared',f"{student['name']} has paid the full fee.",'success')
    return {'payment_id': payment_id, 'receipt_no': receipt_no, 'new_paid': new_paid}

@app.route('/api/students/<int:sid>/payments/<int:pid>', methods=['PUT','DELETE'])
@login_required
@require_perm('can_add_payment')
def payment_item(sid, pid):
    uid=session['user_id']; fs, fp = student_filter(uid)
    student=q(f"SELECT * FROM students WHERE id=%s {fs}", [sid]+list(fp), one=True)
    if not student: return jsonify({'error':'Not found or access denied'}), 404
    old=q("SELECT * FROM fee_payments WHERE id=%s AND student_id=%s", (pid,sid), one=True)
    if not old: return jsonify({'error':'Payment not found'}), 404
    if request.method == 'DELETE':
        kh = sys.modules.get('khata')
        if kh: kh.before_fee_payment_delete(pid)
        q("DELETE FROM fee_payments WHERE id=%s AND tenant_id=%s", (pid,student.get('tenant_id')), commit=True)
    else:
        d=request.json or {}; amount=float(d.get('amount',0) or 0)
        if amount<=0: return jsonify({'error':'Valid amount required'}), 400
        q("UPDATE fee_payments SET amount=%s, fee_type=%s, pay_mode=%s, ref_no=%s, pay_date=%s, remarks=%s WHERE id=%s", (amount,d.get('fee_type','Tuition Fee'),d.get('pay_mode','Cash'),d.get('ref_no',''),d.get('pay_date') or date.today().isoformat(),d.get('remarks',''),pid), commit=True)
    if old.get('installment_id'):
        q("""UPDATE fee_installments
             SET status=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= amount THEN 'Paid' ELSE 'Pending' END,
                 paid_date=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= amount THEN CURRENT_DATE ELSE NULL END
             WHERE id=%s""", (old.get('installment_id'), old.get('installment_id'), old.get('installment_id')), commit=True)
    q("UPDATE students SET paid="+PAID_SUM_SQL+" WHERE id=%s", (sid,sid), commit=True)
    new_row = q("SELECT * FROM fee_payments WHERE id=%s", (pid,), one=True)
    log_action('Delete' if request.method == 'DELETE' else 'Edit', 'Payment', sid,
               f"{student.get('name')} - {old.get('receipt_no') or ('#'+str(pid))}",
               diff_rows(old, new_row or {}, ['amount','fee_type','pay_mode','ref_no','pay_date','remarks']))
    updated=q("SELECT * FROM students WHERE id=%s", (sid,), one=True)
    return jsonify({'success':True,'student':serialize(updated)})

@app.route('/api/payments/<int:pid>/proof', methods=['GET', 'POST'])
@login_required
def payment_proof(pid):
    """Transaction screenshot / proof attached to a fee payment."""
    uid = session['user_id']; fs, fp = student_filter(uid, 's')
    pay = q(f"SELECT fp.id, fp.tenant_id, fp.proof_path, fp.student_id FROM fee_payments fp JOIN students s ON s.id=fp.student_id WHERE fp.id=%s {fs}", [pid]+list(fp), one=True)
    if not pay: return jsonify({'error':'Payment not found'}), 404
    if request.method == 'GET':
        if not pay.get('proof_path'): return jsonify({'error':'No proof attached'}), 404
        return send_upload(pay['proof_path'])
    if not (is_super_admin() or get_user_perms(uid).get('can_add_payment')): return jsonify({'error':'Permission denied: can_add_payment'}), 403
    file = request.files.get('file')
    if not file or not file.filename or not re.search(r'\.(jpe?g|png|webp|pdf)$', file.filename, re.I):
        return jsonify({'error':'Attach a JPG, PNG, WEBP or PDF file'}), 400
    file.seek(0, os.SEEK_END); size = file.tell(); file.seek(0)
    if size > 5*1024*1024: return jsonify({'error':'File must be under 5 MB'}), 400
    fname = f"payproof_{pid}_{uuid.uuid4().hex[:8]}." + file.filename.rsplit('.',1)[-1].lower()
    path = store_upload(file, fname, pay['tenant_id'])
    if pay.get('proof_path'): delete_upload(pay['proof_path'])
    q("UPDATE fee_payments SET proof_path=%s WHERE id=%s", (path, pid), commit=True)
    log_action('Upload','Payment Proof',pay['student_id'],fname)
    return jsonify({'success':True})

@app.route('/api/payments/<int:pid>/cheque-status', methods=['PUT'])
@login_required
@require_perm('can_add_payment')
def payment_cheque_status(pid):
    """Cheque payments: Received -> Cleared / Bounced. A bounced cheque no longer
    counts towards the student's paid amount (and is left out of the Day Book)."""
    status = (request.json or {}).get('status') or ''
    if status not in ('', 'Received', 'Cleared', 'Bounced'): return jsonify({'error':'Invalid status'}), 400
    tf, tp = tenant_filter('', include_super=True)
    old = q("SELECT * FROM fee_payments WHERE id=%s"+tf, (pid, *tp), one=True)
    if not old: return jsonify({'error':'Payment not found'}), 404
    q("UPDATE fee_payments SET cheque_status=%s WHERE id=%s", (status or None, pid), commit=True)
    q("UPDATE students SET paid="+PAID_SUM_SQL+" WHERE id=%s", (old['student_id'], old['student_id']), commit=True)
    log_action('Cheque ' + (status or 'Reset'), 'Payment', old['student_id'], old.get('receipt_no'),
               {'cheque_status': [old.get('cheque_status'), status or None]})
    return jsonify({'success': True})

@app.route('/api/payments/check-ref')
@login_required
def payment_check_ref():
    """Duplicate UTR / cheque number warning before saving a payment."""
    ref = (request.args.get('ref') or '').strip()
    if len(ref) < 4: return jsonify([])
    rows = q("""SELECT fp.id, fp.amount, fp.pay_date, fp.receipt_no, s.name AS student_name FROM fee_payments fp
                LEFT JOIN students s ON s.id=fp.student_id
                WHERE fp.tenant_id=%s AND LOWER(TRIM(fp.ref_no))=LOWER(%s) ORDER BY fp.id DESC LIMIT 5""", (current_tenant_id(), ref))
    return jsonify([serialize(r) for r in rows])


# INSTALLMENTS
def refresh_student_fee_total(sid):
    # Student Total Fee = sum of its fee components (Admission, Tuition, Degree, ...)
    total = q("SELECT COALESCE(SUM(amount),0) AS total FROM fee_installments WHERE student_id=%s", (sid,), one=True)['total']
    q("UPDATE students SET total_fee=%s WHERE id=%s", (total, sid), commit=True)
    return total

def _sync_commissions(sid, data):
    kh = sys.modules.get('khata')
    if not kh: return []
    try: return kh.sync_student_commissions(sid, data) or []
    except Exception as ex:
        try: get_db().rollback()
        except Exception: pass
        return [f'Commission not saved: {ex}']

def refresh_student_univ_fee(sid):
    # University fee = sum of the university payable components of this student
    if not sid: return 0
    total = q("SELECT COALESCE(SUM(amount),0) AS total FROM university_payables WHERE student_id=%s", (sid,), one=True)['total']
    q("UPDATE students SET univ_fee=%s WHERE id=%s", (total, sid), commit=True)
    return total

def _clean_components(comps):
    out = []
    for c in (comps or []):
        if not isinstance(c, dict): continue
        amt = parse_amount(c.get('amount'))
        if amt <= 0: continue
        cid = c.get('id')
        cid = int(cid) if str(cid or '').isdigit() else None
        out.append({'id': cid, 'fee_type': (str(c.get('fee_type') or '').strip() or 'Tuition Fee')[:80], 'amount': amt,
                    'due_date': parse_date_value(c.get('due_date')), 'remarks': (str(c.get('remarks') or '').strip() or None)})
    return out

def sync_student_fee_structure(sid, tid, uid, comps):
    """Make the student's fee components exactly match `comps` (insert / update /
    delete) and set total_fee = their sum. A component that already has payments
    linked to it is never deleted. Returns list of warnings."""
    comps = _clean_components(comps); warnings = []
    existing = {r['id']: r for r in q("SELECT * FROM fee_installments WHERE student_id=%s", (sid,))}
    if not comps and not existing:
        return warnings  # no structure at all -> keep the manually entered total
    keep = set()
    for c in comps:
        if c['id'] in existing:
            q("""UPDATE fee_installments SET fee_type=%s, amount=%s, due_date=%s, remarks=%s,
                   status=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= %s THEN 'Paid' ELSE 'Pending' END
                 WHERE id=%s AND student_id=%s""", (c['fee_type'], c['amount'], c['due_date'], c['remarks'], c['id'], c['amount'], c['id'], sid), commit=True)
            keep.add(c['id'])
        else:
            r = q_ret("INSERT INTO fee_installments (tenant_id,student_id,created_by,amount,fee_type,due_date,remarks,status) VALUES (%s,%s,%s,%s,%s,%s,%s,'Pending') RETURNING id",
                      (tid, sid, uid, c['amount'], c['fee_type'], c['due_date'], c['remarks']))
            keep.add(r['id'])
    for eid, r in existing.items():
        if eid in keep: continue
        if q("SELECT 1 FROM fee_payments WHERE installment_id=%s LIMIT 1", (eid,), one=True):
            warnings.append(f"'{r.get('fee_type')}' was not removed because a payment has been recorded against it"); continue
        q("DELETE FROM fee_installments WHERE id=%s AND student_id=%s", (eid, sid), commit=True)
    refresh_student_fee_total(sid)
    return warnings

def sync_university_structure(sid, tid, uid, comps):
    """Same as above for the amounts payable to the university. Rows that already
    have a paid amount are never deleted."""
    comps = _clean_components(comps); warnings = []
    st = q("SELECT name, university FROM students WHERE id=%s", (sid,), one=True) or {}
    existing = {r['id']: r for r in q("SELECT * FROM university_payables WHERE student_id=%s", (sid,))}
    if not comps and not existing:
        return warnings
    keep = set()
    for c in comps:
        if c['id'] in existing:
            q("""UPDATE university_payables SET fee_type=%s, amount=%s, due_date=%s, remarks=COALESCE(%s,remarks), university=%s, student=%s,
                   status=CASE WHEN %s>0 AND COALESCE(paid_amount,0) >= %s THEN 'Paid' WHEN COALESCE(paid_amount,0)>0 THEN 'Partial' ELSE 'Pending' END
                 WHERE id=%s AND student_id=%s""", (c['fee_type'], c['amount'], c['due_date'], c['remarks'], st.get('university'), st.get('name'),
                                                 c['amount'], c['amount'], c['id'], sid), commit=True)
            keep.add(c['id'])
        else:
            r = q_ret("""INSERT INTO university_payables (tenant_id,student_id,created_by,university,student,amount,paid_amount,fee_type,due_date,status,remarks)
                         VALUES (%s,%s,%s,%s,%s,%s,0,%s,%s,'Pending',%s) RETURNING id""",
                      (tid, sid, uid, st.get('university'), st.get('name'), c['amount'], c['fee_type'], c['due_date'], c['remarks']))
            keep.add(r['id'])
    for eid, r in existing.items():
        if eid in keep: continue
        if float(r.get('paid_amount') or 0) > 0:
            warnings.append(f"University '{r.get('fee_type')}' was not removed because a payment has been made against it"); continue
        q("DELETE FROM university_payables WHERE id=%s AND student_id=%s", (eid, sid), commit=True)
    refresh_student_univ_fee(sid)
    return warnings

@app.route('/api/students/<int:sid>/installments', methods=['GET'])
@login_required
def get_installments(sid):
    uid = session['user_id']; fs, fp = student_filter(uid,'s')
    st = q(f"SELECT id,tenant_id FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    return jsonify([serialize(r) for r in q("SELECT * FROM fee_installments WHERE student_id=%s AND tenant_id=%s ORDER BY due_date", (sid,st.get('tenant_id')))])

@app.route('/api/students/<int:sid>/installments', methods=['POST'])
@login_required
@require_any_perm('can_add_student','can_edit_student','can_add_payment')
def add_installment(sid):
    uid = session['user_id']; fs, fp = student_filter(uid)
    if not q(f"SELECT id FROM students WHERE id=%s {fs}", [sid]+list(fp), one=True):
        return jsonify({'error':'Not found or access denied'}), 404
    d = request.json or {}
    amount = float(d.get('amount',0) or 0)
    if amount <= 0:
        return jsonify({'error':'Valid amount required'}), 400
    row = q_ret("INSERT INTO fee_installments (tenant_id,student_id,created_by,amount,fee_type,due_date,remarks) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (current_tenant_id(), sid, uid, amount, d.get('fee_type') or 'Tuition Fee', d.get('due_date') or None, d.get('remarks')))
    total = refresh_student_fee_total(sid)
    out = serialize(row); out['student_total_fee'] = total
    log_action('Add','Fee Breakup',sid,d.get('fee_type') or 'Tuition Fee')
    return jsonify(out), 201

@app.route('/api/students/<int:sid>/installments/<int:iid>', methods=['PUT','DELETE'])
@login_required
@require_any_perm('can_add_student','can_edit_student','can_add_payment')
def installment_item(sid, iid):
    uid = session['user_id']; fs, fp = student_filter(uid)
    if not q(f"SELECT id FROM students WHERE id=%s {fs}", [sid]+list(fp), one=True):
        return jsonify({'error':'Not found or access denied'}), 404
    old = q("SELECT * FROM fee_installments WHERE id=%s AND student_id=%s", (iid, sid), one=True)
    if not old:
        return jsonify({'error':'Fee breakup not found'}), 404
    if request.method == 'DELETE':
        q("DELETE FROM fee_installments WHERE id=%s AND tenant_id=%s", (iid,current_tenant_id()), commit=True)
        total = refresh_student_fee_total(sid)
        log_action('Delete','Fee Breakup',sid,old.get('fee_type'))
        return jsonify({'success':True,'student_total_fee':total})
    d = request.json or {}
    amount = float(d.get('amount',0) or 0)
    if amount <= 0:
        return jsonify({'error':'Valid amount required'}), 400
    row = q_ret("UPDATE fee_installments SET amount=%s, fee_type=%s, due_date=%s, remarks=%s, status=%s WHERE id=%s AND student_id=%s RETURNING *",
                (amount, d.get('fee_type') or 'Tuition Fee', d.get('due_date') or None, d.get('remarks'), d.get('status') or old.get('status') or 'Pending', iid, sid))
    total = refresh_student_fee_total(sid)
    out = serialize(row); out['student_total_fee'] = total
    log_action('Edit','Fee Breakup',sid,d.get('fee_type') or old.get('fee_type'))
    return jsonify(out)

@app.route('/api/installments/overdue')
@login_required
def overdue_installments():
    uid = session['user_id']; fs, fp = student_filter(uid,'s')
    rows = q(f"SELECT fi.*, s.name AS student_name, s.mobile, s.university, s.course FROM fee_installments fi JOIN students s ON s.id=fi.student_id WHERE fi.status='Pending' AND fi.due_date <= CURRENT_DATE {fs} ORDER BY fi.due_date", fp)
    return jsonify([serialize(r) for r in rows])

# FOLLOW-UPS
@app.route('/api/students/<int:sid>/followups', methods=['GET'])
@login_required
def get_followups(sid):
    uid = session['user_id']; fs, fp = student_filter(uid,'s')
    st = q(f"SELECT id,tenant_id FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True)
    if not st: return jsonify({'error':'Not found or access denied'}), 404
    rows = q("SELECT f.*, u.full_name AS by_name FROM follow_ups f LEFT JOIN users u ON u.id=f.created_by WHERE f.student_id=%s AND f.tenant_id=%s ORDER BY f.created_at DESC", (sid,st.get('tenant_id')))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/students/<int:sid>/followups', methods=['POST'])
@login_required
def add_followup(sid):
    d = request.json or {}
    uid = session['user_id']; fs, fp = student_filter(uid,'s')
    if not q(f"SELECT id FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True): return jsonify({'error':'Not found or access denied'}), 404
    row = q_ret("INSERT INTO follow_ups (tenant_id,created_by,student_id,note,follow_type,next_date) VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                (current_tenant_id(),session['user_id'],sid,d.get('note'),d.get('follow_type','Call'),d.get('next_date') or None))
    sp_ = sys.modules.get('student_portal')
    if sp_ and (row.get('status') or '') != 'Draft': sp_.auto_portal_login(sid)
    return jsonify(serialize(row)), 201

@app.route('/api/followups/upcoming')
@login_required
def upcoming_followups():
    """scope=upcoming (default, next N days) | missed (date passed, still pending) | done | all"""
    uid = session['user_id']
    try: days = max(0, min(int(request.args.get('days', 7)), 365))
    except ValueError: days = 7
    scope = request.args.get('scope', 'upcoming')
    sql = """SELECT f.*, s.name AS student_name, s.mobile AS student_mobile, l.name AS lead_name, l.mobile AS lead_mobile,
                    u.full_name AS by_name, d.full_name AS done_by_name
             FROM follow_ups f LEFT JOIN students s ON s.id=f.student_id LEFT JOIN leads l ON l.id=f.lead_id
             LEFT JOIN users u ON u.id=f.created_by LEFT JOIN users d ON d.id=f.done_by WHERE f.tenant_id=%s"""
    params = [current_tenant_id()]
    if not is_admin(): sql += " AND f.created_by=%s"; params.append(uid)
    if scope == 'missed': sql += " AND f.next_date < CURRENT_DATE AND COALESCE(f.status,'Pending')<>'Done'"
    elif scope == 'done': sql += " AND COALESCE(f.status,'Pending')='Done'"
    elif scope == 'upcoming': sql += " AND f.next_date BETWEEN CURRENT_DATE AND CURRENT_DATE+%s AND COALESCE(f.status,'Pending')<>'Done'"; params.append(days)
    sql += " ORDER BY f.next_date NULLS LAST, f.id DESC LIMIT 500"
    return jsonify([serialize(r) for r in q(sql, params)])

@app.route('/api/followups/<int:fid>/done', methods=['PUT'])
@login_required
def followup_done(fid):
    f = q("SELECT * FROM follow_ups WHERE id=%s AND tenant_id=%s", (fid, current_tenant_id()), one=True)
    if not f: return jsonify({'error':'Follow-up not found'}), 404
    if not is_admin() and f.get('created_by') != session['user_id']: return jsonify({'error':'You can only update your own follow-ups'}), 403
    done = bool((request.json or {}).get('done', True))
    q("UPDATE follow_ups SET status=%s, done_at=%s, done_by=%s WHERE id=%s",
      ('Done' if done else 'Pending', datetime.now() if done else None, session['user_id'] if done else None, fid), commit=True)
    log_action('Done' if done else 'Reopen', 'Follow-up', fid, f.get('note'))
    return jsonify({'success': True})

# LEADS
@app.route('/api/leads', methods=['GET'])
@login_required
def get_leads():
    uid = session['user_id']; status = request.args.get('status','')
    sql = """SELECT l.*, u.full_name AS by_name, COALESCE(a.full_name, pt.name) AS assigned_name, pt.name AS assigned_partner_name,
                    CASE WHEN l.assigned_partner_id IS NOT NULL THEN 'p:'||l.assigned_partner_id ELSE l.assigned_to::text END AS assignee,
                    (SELECT MAX(f.created_at) FROM follow_ups f WHERE f.lead_id=l.id) AS last_followup_at
             FROM leads l LEFT JOIN users u ON u.id=l.created_by LEFT JOIN users a ON a.id=l.assigned_to LEFT JOIN partners pt ON pt.id=l.assigned_partner_id
             WHERE l.tenant_id=%s"""; params = [current_tenant_id()]
    lf, lp = lead_scope_sql('l'); sql += lf; params += lp
    if status: sql += " AND l.status=%s"; params.append(status)
    if request.args.get('mine') == '1': sql += " AND l.assigned_to=%s"; params.append(uid)
    return jsonify([serialize(r) for r in q(sql+' ORDER BY l.id DESC', params)])

@app.route('/api/leads', methods=['POST'])
@login_required
@require_perm('can_manage_leads')
def add_lead():
    d = request.json or {}
    if not (d.get('name') or '').strip(): return jsonify({'error':'Name is required'}), 400
    row = q_ret("INSERT INTO leads (tenant_id,created_by,name,mobile,email,course,university,source,status,remarks,follow_up_date,assigned_to,lost_reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (current_tenant_id(),session['user_id'],d.get('name'),d.get('mobile'),d.get('email'),d.get('course'),d.get('university'),d.get('source','Walk-in'),d.get('status','New'),d.get('remarks'),d.get('follow_up_date') or None,_tenant_user_id(d.get('assigned_to')),d.get('lost_reason') or None))
    if row: _set_lead_partner(row['id'], d)
    log_action('Add','Lead',row['id'] if row else None, d.get('name'))
    return jsonify(serialize(row)), 201

@app.route('/api/leads/<int:lid>', methods=['PUT'])
@login_required
@require_perm('can_manage_leads')
def update_lead(lid):
    d = request.json or {}
    tf,tp = tenant_filter('', include_super=True)
    old = q("SELECT * FROM leads WHERE id=%s"+tf, (lid, *tp), one=True)
    if not old: return jsonify({'error':'Lead not found'}), 404
    row = q_ret("UPDATE leads SET name=%s,mobile=%s,email=%s,course=%s,university=%s,source=%s,status=%s,remarks=%s,follow_up_date=%s,assigned_to=%s,lost_reason=%s WHERE id=%s"+tf+" RETURNING *",
                (d.get('name'),d.get('mobile'),d.get('email'),d.get('course'),d.get('university'),d.get('source','Walk-in'),d.get('status','New'),d.get('remarks'),d.get('follow_up_date') or None,_tenant_user_id(d.get('assigned_to')),d.get('lost_reason') or None, lid, *tp))
    _set_lead_partner(lid, d)
    row = q("SELECT * FROM leads WHERE id=%s", (lid,), one=True)
    log_action('Edit','Lead',lid,row.get('name'), diff_rows(old, row, ['name','mobile','email','course','university','source','status','remarks','follow_up_date','assigned_to','assigned_partner_id','lost_reason']))
    return jsonify(serialize(row))

def leads_restricted():
    """Staff see only leads assigned to them or added by them, unless the Admin gives them 'All leads'."""
    if is_admin():
        return False
    u = q("SELECT COALESCE(leads_scope,'assigned') AS s FROM users WHERE id=%s", (session.get('user_id'),), one=True)
    return not (u and u['s'] == 'all')

def lead_scope_sql(alias='l'):
    if not leads_restricted():
        return '', []
    p = f"{alias}." if alias else ''
    return f" AND ({p}assigned_to=%s OR ({p}created_by=%s AND {p}assigned_to IS NULL AND {p}assigned_partner_id IS NULL))", [session['user_id'], session['user_id']]

def _set_lead_partner(lid, d):
    """assigned_to may be a staff user id or 'p:<partner id>' (an Admission Provider)."""
    v = str(d.get('assigned_to') or '')
    pid = None
    if v.startswith('p:') and v[2:].isdigit():
        if q("SELECT 1 FROM partners WHERE id=%s AND tenant_id=%s", (int(v[2:]), current_tenant_id()), one=True):
            pid = int(v[2:])
    q("UPDATE leads SET assigned_partner_id=%s, assigned_to=CASE WHEN %s IS NOT NULL THEN NULL ELSE assigned_to END WHERE id=%s", (pid, pid, lid), commit=True)

@app.before_request
def guard_lead_access():
    m = re.match(r'^/api/leads/(\d+)(/|$)', request.path or '')
    if not m or 'user_id' not in session:
        return None
    lf, lp = lead_scope_sql('')
    if lf and not q("SELECT 1 FROM leads WHERE id=%s AND tenant_id=%s" + lf, [int(m.group(1)), current_tenant_id()] + lp, one=True):
        return jsonify({'error': 'Lead not found'}), 404
    return None

@app.route('/api/leads/assignees')
@login_required
def lead_assignees():
    users = q("SELECT id, full_name, role FROM users WHERE tenant_id=%s AND is_active=TRUE ORDER BY full_name", (current_tenant_id(),))
    try:
        parts = q("SELECT id, name, kind FROM partners WHERE tenant_id=%s AND is_active=TRUE ORDER BY name", (current_tenant_id(),))
    except Exception:
        get_db().rollback(); parts = []
    return jsonify({'users': [serialize(r) for r in users], 'partners': [serialize(r) for r in parts]})

@app.route('/api/users/<int:uid>/leads-scope', methods=['PUT'])
@login_required
def set_leads_scope(uid):
    if not is_admin():
        return jsonify({'error': 'Only an Admin can change this.'}), 403
    if not q("SELECT 1 FROM users WHERE id=%s AND tenant_id=%s", (uid, current_tenant_id()), one=True):
        return jsonify({'error': 'User not found'}), 404
    scope = 'all' if (request.json or {}).get('scope') == 'all' else 'assigned'
    q("UPDATE users SET leads_scope=%s WHERE id=%s", (scope, uid), commit=True)
    return jsonify({'success': True, 'scope': scope})

def _tenant_user_id(v):
    """Only accept a user id that belongs to the current tenant (lead assignment)."""
    try: v = int(v)
    except (TypeError, ValueError): return None
    return v if q("SELECT 1 FROM users WHERE id=%s AND tenant_id=%s", (v, current_tenant_id()), one=True) else None

@app.route('/api/users/basic')
@login_required
def users_basic():
    """Active users of this tenant (for 'assign to' dropdowns) — names only."""
    rows = q("SELECT id, full_name, role FROM users WHERE tenant_id=%s AND is_active=TRUE ORDER BY full_name", (current_tenant_id(),))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/leads/duplicates')
@login_required
def lead_duplicates():
    digits = re.sub(r'\D', '', request.args.get('mobile') or '')[-10:]
    if len(digits) < 8: return jsonify([])
    ex = request.args.get('exclude') or 0
    tid = current_tenant_id()
    leads = q("""SELECT id, name, mobile, status, 'Lead' AS kind FROM leads WHERE tenant_id=%s AND id<>%s
                 AND RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=%s LIMIT 5""", (tid, int(ex) if str(ex).isdigit() else 0, digits))
    studs = q("""SELECT id, name, mobile, status, 'Student' AS kind FROM students WHERE tenant_id=%s
                 AND RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=%s LIMIT 5""", (tid, digits))
    return jsonify([serialize(r) for r in leads + studs])

@app.route('/api/leads/<int:lid>/history')
@login_required
def lead_history(lid):
    tf, tp = tenant_filter('', include_super=True)
    lead = q("SELECT id FROM leads WHERE id=%s"+tf, (lid, *tp), one=True)
    if not lead: return jsonify({'error':'Lead not found'}), 404
    items = []
    for r in q("SELECT f.*, COALESCE(u.full_name, f.by_partner) AS by_name FROM follow_ups f LEFT JOIN users u ON u.id=f.created_by WHERE f.lead_id=%s", (lid,)):
        items.append({'kind': 'Follow-up', 'title': r.get('follow_type') or 'Follow-up', 'detail': r.get('note') or '', 'by': r.get('by_name'),
                      'status': r.get('status') or 'Pending', 'next_date': r['next_date'].isoformat() if r.get('next_date') else None,
                      'created_at': r['created_at'].isoformat() if r.get('created_at') else ''})
    for r in q("SELECT al.*, u.full_name AS by_name FROM activity_logs al LEFT JOIN users u ON u.id=al.user_id WHERE al.module_name='Lead' AND al.record_id=%s AND al.tenant_id=%s", (lid, current_tenant_id())):
        items.append({'kind': r.get('action_type'), 'title': r.get('detail') or '', 'detail': r.get('changes') or '', 'by': r.get('by_name'),
                      'created_at': r['created_at'].isoformat() if r.get('created_at') else ''})
    items.sort(key=lambda x: x['created_at'], reverse=True)
    return jsonify(items)

@app.route('/api/leads/import', methods=['POST'])
@login_required
@require_perm('can_manage_leads')
def import_leads():
    rows = request.json or []
    if not isinstance(rows, list) or len(rows) > 2000: return jsonify({'error':'Max 2000 rows'}), 400
    tid, uid = current_tenant_id(), session['user_id']
    created = skipped = 0; errors = []
    for i, r in enumerate(rows, start=2):
        r = clean_row(r)
        name = first_val(r, 'Name', 'Student Name', 'name')
        mobile = first_val(r, 'Mobile', 'Phone', 'Contact', 'mobile')
        if not name: errors.append({'row': i, 'error': 'Name missing'}); continue
        digits = re.sub(r'\D', '', mobile or '')[-10:]
        if digits and q("SELECT 1 FROM leads WHERE tenant_id=%s AND RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=%s", (tid, digits), one=True):
            skipped += 1; continue
        q_ret("INSERT INTO leads (tenant_id,created_by,name,mobile,email,course,university,source,status,remarks,follow_up_date) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'New',%s,%s) RETURNING id",
              (tid, uid, name, mobile, first_val(r,'Email','email') or None, first_val(r,'Course','course') or None, first_val(r,'University','university') or None,
               first_val(r,'Source','source') or 'Import', first_val(r,'Remarks','Remark','remarks') or None, parse_date_value(first_val(r,'Follow-up Date','Follow Up','follow_up_date')) or None))
        created += 1
    log_action('Import', 'Lead', None, f'{created} created, {skipped} duplicate skipped')
    return jsonify({'success': True, 'created': created, 'skipped': skipped, 'errors': errors})

@app.route('/api/leads/<int:lid>/convert', methods=['POST'])
@login_required
@require_perm('can_manage_leads')
def convert_lead(lid):
    tf,tp = tenant_filter('', include_super=True)
    lead = q("SELECT * FROM leads WHERE id=%s"+tf, (lid, *tp), one=True)
    if not lead: return jsonify({'error':'Lead not found'}), 404
    active_sess = get_active_session()
    row = q_ret("INSERT INTO students (tenant_id,created_by,session_id,name,mobile,email,course,university,status,adm_date) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'Active',CURRENT_DATE) RETURNING *",
                (lead.get('tenant_id') or current_tenant_id(), session['user_id'], active_sess['id'] if active_sess else None, lead['name'],lead['mobile'],lead['email'],lead['course'],lead['university']))
    if row:
        assign_student_code(row['id']); ensure_phd_tracking(row['id'])
        row = q('SELECT * FROM students WHERE id=%s', (row['id'],), one=True)
        q("UPDATE leads SET status='Converted', converted_to=%s WHERE id=%s", (row['id'],lid), commit=True)
        log_action('Convert','Lead',lid,lead['name'])
    return jsonify({'success':True,'student_id':row['id'] if row else None})

@app.route('/api/leads/<int:lid>/followups', methods=['POST'])
@login_required
@require_perm('can_manage_leads')
def add_lead_followup(lid):
    d = request.json or {}
    tf,tp = tenant_filter('', include_super=True)
    lead = q("SELECT tenant_id FROM leads WHERE id=%s"+tf, (lid,*tp), one=True)
    if not lead: return jsonify({'error':'Lead not found'}), 404
    row = q_ret("INSERT INTO follow_ups (tenant_id,created_by,lead_id,note,follow_type,next_date) VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                (lead.get('tenant_id'),session['user_id'],lid,d.get('note'),d.get('follow_type','Call'),d.get('next_date') or None))
    if d.get('next_date'): q("UPDATE leads SET follow_up_date=%s WHERE id=%s AND tenant_id=%s", (d['next_date'],lid,lead.get('tenant_id')), commit=True)
    return jsonify(serialize(row)), 201

@app.route('/api/leads/<int:lid>', methods=['DELETE'])
@login_required
@require_perm('can_manage_leads')
def delete_lead(lid):
    tf,tp = tenant_filter('', include_super=True)
    row = q_ret("DELETE FROM leads WHERE id=%s"+tf+" RETURNING id", (lid,*tp))
    if not row: return jsonify({'error':'Lead not found'}), 404
    return jsonify({'success':True})

# ASSOCIATES
@app.route('/api/associates', methods=['GET'])
@login_required
@require_perm('can_view_associates')
def get_associates():
    uid = session['user_id']
    if is_super_admin(): rows = q("SELECT a.*, u.full_name AS by_name FROM associates a LEFT JOIN users u ON u.id=a.created_by WHERE a.parent_id IS NULL AND a.tenant_id=%s ORDER BY a.id DESC", (current_tenant_id(),))
    else: rows = q("SELECT a.*, u.full_name AS by_name FROM associates a LEFT JOIN users u ON u.id=a.created_by WHERE a.parent_id IS NULL AND a.tenant_id=%s ORDER BY a.id DESC", (current_tenant_id(),))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/associates', methods=['POST'])
@login_required
@require_perm('can_manage_associates')
def add_associate():
    d = request.json or {}
    row = q_ret("INSERT INTO associates (tenant_id,created_by,name,phone,email,student,work_done,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (current_tenant_id(),session['user_id'],d.get('name'),d.get('phone'),(d.get('email') or '').strip().lower() or None,d.get('student'),d.get('work_done'),d.get('amount',0),d.get('paid_amount',d.get('amount',0)),d.get('pay_date') or None,d.get('pay_mode','Cash'),d.get('utr'),d.get('status','Paid'),d.get('notes')))
    if sys.modules.get('khata'): sys.modules['khata'].link_records(); row = q("SELECT * FROM "+('associates' if 'associates' in request.path else 'references_')+" WHERE id=%s", (row['id'],), one=True) if row else row
    return jsonify(serialize(row)), 201

@app.route('/api/associates/<int:aid>', methods=['PUT','DELETE'])
@login_required
@require_perm('can_manage_associates')
def delete_associate(aid):
    if not is_super_admin():
        if not q("SELECT id FROM associates WHERE id=%s AND tenant_id=%s", (aid,current_tenant_id()), one=True): return jsonify({'error':'Access denied'}), 403
    if request.method == 'PUT':
        d = request.json or {}
        tf,tp = tenant_filter('', include_super=True)
        row = q_ret("UPDATE associates SET name=%s,phone=%s,email=%s,student=%s,work_done=%s,amount=%s,paid_amount=%s,pay_date=%s,pay_mode=%s,utr=%s,status=%s,notes=%s WHERE id=%s"+tf+" RETURNING *",
                    (d.get('name'),d.get('phone'),(d.get('email') or '').strip().lower() or None,d.get('student'),d.get('work_done'),d.get('amount',0),d.get('paid_amount',0),d.get('pay_date') or None,d.get('pay_mode','Cash'),d.get('utr'),d.get('status','Pending'),d.get('notes'),aid,*tp))
        if sys.modules.get('khata'): sys.modules['khata'].link_records(); row = q("SELECT * FROM "+('associates' if 'associates' in request.path else 'references_')+" WHERE id=%s", (row['id'],), one=True) if row else row
        return jsonify(serialize(row))
    tf,tp = tenant_filter('', include_super=True)
    # part payouts go with their main record (parent_id has no foreign key on older databases)
    if q("SELECT 1 FROM associates WHERE id=%s"+tf, (aid,*tp), one=True): q("DELETE FROM associates WHERE parent_id=%s", (aid,), commit=True)
    q("DELETE FROM associates WHERE id=%s"+tf, (aid,*tp), commit=True); return jsonify({'success':True})

@app.route('/api/associates/bulk-delete', methods=['POST'])
@login_required
@require_perm('can_manage_associates')
def bulk_delete_associates():
    d = request.json or {}
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    if not ids or d.get('confirm') != 'DELETE': return jsonify({'error':'Confirm DELETE and select records'}), 400
    if is_super_admin():
        q("DELETE FROM associates WHERE parent_id = ANY(%s)", (ids,), commit=True)
        deleted = q("DELETE FROM associates WHERE id = ANY(%s)", (ids,), commit=True)
    else:
        q("DELETE FROM associates WHERE parent_id = ANY(%s) AND tenant_id=%s", (ids,current_tenant_id()), commit=True)
        deleted = q("DELETE FROM associates WHERE id = ANY(%s) AND tenant_id=%s", (ids,current_tenant_id()), commit=True)
    return jsonify({'success':True,'deleted':deleted})

# REFERENCES
@app.route('/api/references', methods=['GET'])
@login_required
@require_perm('can_view_references')
def get_references():
    uid = session['user_id']
    if is_super_admin(): rows = q("SELECT r.*, u.full_name AS by_name FROM references_ r LEFT JOIN users u ON u.id=r.created_by WHERE r.parent_id IS NULL AND r.tenant_id=%s ORDER BY r.id DESC", (current_tenant_id(),))
    else: rows = q("SELECT r.*, u.full_name AS by_name FROM references_ r LEFT JOIN users u ON u.id=r.created_by WHERE r.parent_id IS NULL AND r.tenant_id=%s ORDER BY r.id DESC", (current_tenant_id(),))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/references', methods=['POST'])
@login_required
@require_perm('can_manage_references')
def add_reference():
    d = request.json or {}
    row = q_ret("INSERT INTO references_ (tenant_id,created_by,name,phone,email,student,university,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (current_tenant_id(),session['user_id'],d.get('name'),d.get('phone'),(d.get('email') or '').strip().lower() or None,d.get('student'),d.get('university'),d.get('amount',0),d.get('paid_amount',d.get('amount',0)),d.get('pay_date') or None,d.get('pay_mode','Cash'),d.get('utr'),d.get('status','Paid'),d.get('notes')))
    if sys.modules.get('khata'): sys.modules['khata'].link_records(); row = q("SELECT * FROM "+('associates' if 'associates' in request.path else 'references_')+" WHERE id=%s", (row['id'],), one=True) if row else row
    return jsonify(serialize(row)), 201

@app.route('/api/references/<int:rid>', methods=['PUT','DELETE'])
@login_required
@require_perm('can_manage_references')
def delete_reference(rid):
    if not is_super_admin():
        if not q("SELECT id FROM references_ WHERE id=%s AND tenant_id=%s", (rid,current_tenant_id()), one=True): return jsonify({'error':'Access denied'}), 403
    if request.method == 'PUT':
        d = request.json or {}
        tf,tp = tenant_filter('', include_super=True)
        row = q_ret("UPDATE references_ SET name=%s,phone=%s,email=%s,student=%s,university=%s,amount=%s,paid_amount=%s,pay_date=%s,pay_mode=%s,utr=%s,status=%s,notes=%s WHERE id=%s"+tf+" RETURNING *",
                    (d.get('name'),d.get('phone'),(d.get('email') or '').strip().lower() or None,d.get('student'),d.get('university'),d.get('amount',0),d.get('paid_amount',0),d.get('pay_date') or None,d.get('pay_mode','Cash'),d.get('utr'),d.get('status','Pending'),d.get('notes'),rid,*tp))
        if sys.modules.get('khata'): sys.modules['khata'].link_records(); row = q("SELECT * FROM "+('associates' if 'associates' in request.path else 'references_')+" WHERE id=%s", (row['id'],), one=True) if row else row
        return jsonify(serialize(row))
    tf,tp = tenant_filter('', include_super=True)
    # part payouts go with their main record (parent_id has no foreign key on older databases)
    if q("SELECT 1 FROM references_ WHERE id=%s"+tf, (rid,*tp), one=True): q("DELETE FROM references_ WHERE parent_id=%s", (rid,), commit=True)
    q("DELETE FROM references_ WHERE id=%s"+tf, (rid,*tp), commit=True); return jsonify({'success':True})

@app.route('/api/references/bulk-delete', methods=['POST'])
@login_required
@require_perm('can_manage_references')
def bulk_delete_references():
    d = request.json or {}
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    if not ids or d.get('confirm') != 'DELETE': return jsonify({'error':'Confirm DELETE and select records'}), 400
    if is_super_admin():
        q("DELETE FROM references_ WHERE parent_id = ANY(%s)", (ids,), commit=True)
        deleted = q("DELETE FROM references_ WHERE id = ANY(%s)", (ids,), commit=True)
    else:
        q("DELETE FROM references_ WHERE parent_id = ANY(%s) AND tenant_id=%s", (ids,current_tenant_id()), commit=True)
        deleted = q("DELETE FROM references_ WHERE id = ANY(%s) AND tenant_id=%s", (ids,current_tenant_id()), commit=True)
    return jsonify({'success':True,'deleted':deleted})


@app.route('/api/associates/<int:aid>/parts', methods=['GET','POST'])
@login_required
@require_perm('can_manage_associates')
def add_associate_part(aid):
    uid=session['user_id']; tf,tp = tenant_filter('', include_super=True); parent=q("SELECT * FROM associates WHERE id=%s AND parent_id IS NULL"+tf, (aid,*tp), one=True)
    if not parent: return jsonify({'error':'Associate record not found'}), 404
    if request.method == 'GET': return jsonify([serialize(r) for r in q("SELECT * FROM associates WHERE parent_id=%s AND tenant_id=%s ORDER BY pay_date,id", (aid,parent.get('tenant_id')))])
    d=request.json or {}; amt=float(d.get('amount',0) or 0)
    if amt<=0: return jsonify({'error':'Valid amount required'}), 400
    if sys.modules.get('khata'): sys.modules['khata'].ensure_parts('associates', aid)
    row=q_ret("INSERT INTO associates (tenant_id,created_by,parent_id,name,phone,student,work_done,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s,%s) RETURNING *", (parent.get('tenant_id'),uid,aid,parent['name'],parent.get('phone'),parent.get('student'),parent.get('work_done'),amt,d.get('pay_date') or date.today().isoformat(),d.get('pay_mode','Cash'),d.get('utr'),d.get('status','Paid'),d.get('notes')))
    total=q("SELECT COALESCE(SUM(paid_amount),0) AS t FROM associates WHERE parent_id=%s AND tenant_id=%s", (aid,parent.get('tenant_id')), one=True)['t']
    q("UPDATE associates SET paid_amount=%s,status=%s WHERE id=%s AND tenant_id=%s", (total,'Paid' if float(total)>=float(parent.get('amount') or 0) else 'Partial',aid,parent.get('tenant_id')), commit=True)
    return jsonify(serialize(row)),201

@app.route('/api/references/<int:rid>/parts', methods=['GET','POST'])
@login_required
@require_perm('can_manage_references')
def add_reference_part(rid):
    uid=session['user_id']; tf,tp = tenant_filter('', include_super=True); parent=q("SELECT * FROM references_ WHERE id=%s AND parent_id IS NULL"+tf, (rid,*tp), one=True)
    if not parent: return jsonify({'error':'Reference record not found'}), 404
    if request.method == 'GET': return jsonify([serialize(r) for r in q("SELECT * FROM references_ WHERE parent_id=%s AND tenant_id=%s ORDER BY pay_date,id", (rid,parent.get('tenant_id')))])
    d=request.json or {}; amt=float(d.get('amount',0) or 0)
    if amt<=0: return jsonify({'error':'Valid amount required'}), 400
    if sys.modules.get('khata'): sys.modules['khata'].ensure_parts('references_', rid)
    row=q_ret("INSERT INTO references_ (tenant_id,created_by,parent_id,name,phone,student,university,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s,%s) RETURNING *", (parent.get('tenant_id'),uid,rid,parent['name'],parent.get('phone'),parent.get('student'),parent.get('university'),amt,d.get('pay_date') or date.today().isoformat(),d.get('pay_mode','Cash'),d.get('utr'),d.get('status','Paid'),d.get('notes')))
    total=q("SELECT COALESCE(SUM(paid_amount),0) AS t FROM references_ WHERE parent_id=%s AND tenant_id=%s", (rid,parent.get('tenant_id')), one=True)['t']
    q("UPDATE references_ SET paid_amount=%s,status=%s WHERE id=%s AND tenant_id=%s", (total,'Paid' if float(total)>=float(parent.get('amount') or 0) else 'Partial',rid,parent.get('tenant_id')), commit=True)
    return jsonify(serialize(row)),201

# UNIVERSITIES
@app.route('/api/universities', methods=['GET'])
@login_required
def get_universities():
    uid = session['user_id']; assigned = get_user_univs(uid)
    tf,tp = tenant_filter('u')
    rows = q("""SELECT u.id, u.name, u.state, u.color, u.is_active, u.tenant_id, u.contact_person, u.contact_phone, u.contact_email, u.address, u.notes, u.mou_name,
                     COUNT(s.id)::int AS student_count, COALESCE(SUM(s.paid),0) AS collected, COALESCE(SUM(s.total_fee),0) AS business,
                     (SELECT COALESCE(SUM(up.amount - COALESCE(up.paid_amount,0)),0) FROM university_payables up WHERE up.tenant_id=u.tenant_id AND up.university=u.name) AS payable_balance
              FROM universities u LEFT JOIN students s ON s.university=u.name AND s.tenant_id=u.tenant_id AND COALESCE(s.status,'Active')<>'Draft'
              WHERE TRUE"""+tf+" GROUP BY u.id ORDER BY u.name", tp)
    if assigned: rows = [r for r in rows if r['name'] in assigned]
    out = []
    for r in rows:
        sr = serialize(r)
        if r.get('mou_name'): sr['mou_url'] = f"/api/universities/{r['id']}/mou"
        out.append(sr)
    return jsonify(out)

GUIDE_LIMITS = {'Professor': 8, 'Associate Professor': 6, 'Assistant Professor': 4}

def guide_capacity(designation):
    return GUIDE_LIMITS.get((designation or '').strip(), 0)

def norm_text(v):
    return ' '.join(str(v or '').strip().lower().split())

def is_phd_course(v):
    return 'phd' in norm_text(v).replace('.', '')

# A Ph.D seat is taken from the day the student is attached to a guide (or co-guide) until the viva-voce:
# on and after the viva date the seat is free again. Dropped / cancelled students do not hold a seat either.
SEAT_FREE_STATUSES = ('dropped', 'cancelled', 'canceled', 'refund')
GUIDE_ROLES = ('guide', 'co_guide')
ROLE_LABEL = {'guide': 'Guide', 'co_guide': 'Co-Guide'}


def _seat_holds(st):
    vd = st.get('viva_date')
    if vd and str(vd)[:10] <= date.today().isoformat():
        return False
    return str(st.get('status') or '').strip().lower() not in SEAT_FREE_STATUSES


def guide_seats(gid, role='guide', exclude_student=None):
    """(seats held, capacity, students) for one guide and role."""
    rows = q("""SELECT s.id, s.student_code, s.name, s.course, s.subject, s.university, s.status, s.viva_date, s.enroll_no, s.batch
                FROM guide_students gs JOIN students s ON s.id=gs.student_id
                WHERE gs.guide_id=%s AND COALESCE(gs.role,'guide')=%s ORDER BY s.name""", (gid, role))
    held = sum(1 for r in rows if _seat_holds(r) and r['id'] != exclude_student)
    return held, rows


def _seat_warning(guide, role, held):
    cap = guide_capacity(guide.get('designation'))
    if not cap:
        return f"{guide.get('name')}: designation not set, so the seat limit is unknown"
    if held > cap:
        art = 'an' if str(guide.get('designation') or '')[:1].lower() in 'aeiou' else 'a'
        return f"{guide.get('name')} now has {held} {ROLE_LABEL[role].lower()} students, {held - cap} more than the {cap} seats of {art} {guide.get('designation')}"
    return None


def _add_warning(msg):
    if msg:
        if not hasattr(g, 'seat_warnings'):
            g.seat_warnings = []
        if msg not in g.seat_warnings:
            g.seat_warnings.append(msg)


@app.after_request
def _attach_seat_warnings(resp):
    """Guide seat warnings never block a save; they ride along in the JSON answer as 'seat_warnings'."""
    w = getattr(g, 'seat_warnings', None)
    if w and resp.is_json and resp.status_code < 400:
        try:
            data = resp.get_json()
            if isinstance(data, dict):
                data['seat_warnings'] = w
                resp.set_data(json.dumps(data, default=str))
        except Exception:
            pass
    return resp


def serialize_guide(r):
    gd = serialize(r)
    cap = guide_capacity(gd.get('designation'))
    gd['capacity'] = cap
    for role, key in (('guide', ''), ('co_guide', 'co_')):
        held, rows = guide_seats(gd['id'], role) if gd.get('id') else (0, [])
        studs = []
        for s in rows:
            o = serialize(s)
            o['holds_seat'] = _seat_holds(s)
            studs.append(o)
        gd[key + 'students'] = studs
        gd[key + 'active'] = held
        gd[key + 'completed'] = sum(1 for s in rows if s.get('viva_date') and str(s['viva_date'])[:10] <= date.today().isoformat())
        gd[key + 'available_seats'] = max(cap - held, 0)
        gd[key + 'over'] = max(held - cap, 0) if cap else 0
    gd['assigned_students'] = gd['active']  # seats in use (used by the guide pickers)
    if gd.get('file_path') and is_admin():
        gd['file_url'] = f'/uploads/{gd["file_path"]}'
    return gd


def _refresh_assigned(gid):
    held, _ = guide_seats(gid, 'guide')
    q("UPDATE guides SET assigned_students=%s WHERE id=%s", (int(held), gid), commit=True)


def sync_guide_students(gid, student_ids, role='guide'):
    gid = int(gid)
    guide = q("SELECT * FROM guides WHERE id=%s", (gid,), one=True)
    if not guide: return
    ids = []
    for x in (student_ids or []):
        try:
            sid = int(x)
            if sid not in ids: ids.append(sid)
        except Exception:
            pass
    if ids:
        rows = q("SELECT id,name,course,subject FROM students WHERE id = ANY(%s) AND tenant_id=%s", (ids, guide.get('tenant_id')))
        found = {int(r['id']): r for r in rows}
        guide_subject = norm_text(guide.get('subject'))
        for sid in ids:
            st = found.get(int(sid))
            if not st or not is_phd_course(st.get('course')) or (guide_subject and norm_text(st.get('subject')) != guide_subject):
                raise ValueError('Only Ph.D students of the guide\'s subject can be added')
    affected = [gid] + ([r['guide_id'] for r in q("SELECT DISTINCT guide_id FROM guide_students WHERE student_id = ANY(%s) AND COALESCE(role,'guide')=%s", (ids, role))] if ids else [])
    q("DELETE FROM guide_students WHERE guide_id=%s AND COALESCE(role,'guide')=%s", (gid, role), commit=True)
    for sid in ids:
        q("DELETE FROM guide_students WHERE student_id=%s AND (COALESCE(role,'guide')=%s OR guide_id=%s)", (sid, role, gid), commit=True)
        q("INSERT INTO guide_students (guide_id,student_id,role) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (gid, sid, role), commit=True)
    for agid in list(dict.fromkeys(affected)):
        _refresh_assigned(agid)
    held, _ = guide_seats(gid, role)
    _add_warning(_seat_warning(guide, role, held))


def assign_student_to_guide(student_id, guide_id, role='guide', check_subject=True):
    """Attach a student to a guide (role 'guide') or co-guide (role 'co_guide'); empty guide_id removes it.
    A full guide does not block the save: a warning is returned in the answer instead."""
    old_ids = [r['guide_id'] for r in q("SELECT guide_id FROM guide_students WHERE student_id=%s AND COALESCE(role,'guide')=%s", (student_id, role))]
    gid = int(guide_id) if guide_id else None
    if gid:
        guide = q("SELECT * FROM guides WHERE id=%s", (gid,), one=True)
        if not guide: return
        st = q("SELECT id,course,subject,tenant_id FROM students WHERE id=%s", (student_id,), one=True)
        if not st or st.get('tenant_id') != guide.get('tenant_id') or not is_phd_course(st.get('course')):
            raise ValueError('Only Ph.D students can be assigned to a guide')
        if check_subject and role == 'guide' and guide.get('subject') and norm_text(st.get('subject')) != norm_text(guide.get('subject')):
            raise ValueError('Only Ph.D students of the guide\'s subject can be assigned')
        other = 'co_guide' if role == 'guide' else 'guide'
        if q("SELECT 1 FROM guide_students WHERE student_id=%s AND guide_id=%s AND COALESCE(role,'guide')=%s", (student_id, gid, other), one=True):
            raise ValueError(f"{guide.get('name')} is already this student's {ROLE_LABEL[other].lower()}")
        if old_ids == [gid]:
            return
    q("DELETE FROM guide_students WHERE student_id=%s AND COALESCE(role,'guide')=%s", (student_id, role), commit=True)
    if gid:
        q("INSERT INTO guide_students (guide_id,student_id,role) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (gid, student_id, role), commit=True)
        held, _ = guide_seats(gid, role)
        _add_warning(_seat_warning(guide, role, held))
    for x in list(dict.fromkeys(old_ids + ([gid] if gid else []))):
        _refresh_assigned(x)


def save_viva_date(student_id, v):
    """Viva-voce date of a Ph.D student (frees the guide seats from that day). '' clears it."""
    d = None
    if v:
        try:
            d = datetime.strptime(str(v)[:10], '%Y-%m-%d').date()
        except Exception:
            raise ValueError('Viva-voce date is not a valid date')
    q("UPDATE students SET viva_date=%s WHERE id=%s", (d, student_id), commit=True)


@app.route('/api/guides', methods=['GET'])
@login_required
def get_guides():
    uid = session['user_id']; assigned = get_user_univs(uid)
    tf,tp = tenant_filter('g')
    rows = q("SELECT g.*, u.name AS university, u.state AS university_state FROM guides g JOIN universities u ON u.id=g.university_id WHERE TRUE"+tf+" ORDER BY u.name,g.name", tp)
    if assigned: rows = [r for r in rows if r.get('university') in assigned]
    return jsonify([serialize_guide(r) for r in rows])

@app.route('/api/universities/<int:uid_>/detail', methods=['GET'])
@login_required
def university_detail(uid_):
    tf,tp = tenant_filter('u')
    u = q("SELECT u.id, u.tenant_id, u.name, u.state, u.color, u.is_active, COUNT(s.id)::int AS student_count FROM universities u LEFT JOIN students s ON s.university=u.name AND s.tenant_id=u.tenant_id WHERE u.id=%s"+tf+" GROUP BY u.id,u.tenant_id,u.name,u.state,u.color,u.is_active", [uid_]+tp, one=True)
    if not u: return jsonify({'error':'University not found'}), 404
    assigned = get_user_univs(session['user_id'])
    if assigned and u['name'] not in assigned: return jsonify({'error':'Permission denied'}), 403
    students = q("SELECT id,student_code,name,course,subject,batch,mobile,status FROM students WHERE university=%s AND tenant_id=%s ORDER BY id DESC LIMIT 50", (u['name'],u['tenant_id']))
    guides = q("SELECT * FROM guides WHERE university_id=%s AND tenant_id=%s ORDER BY name", (uid_,u['tenant_id']))
    data = serialize(u)
    data['students'] = [serialize(r) for r in students]
    data['guides'] = [serialize_guide(r) for r in guides]
    data['guide_capacity_total'] = sum(g['capacity'] for g in data['guides'])
    data['guide_assigned_total'] = sum(int(g.get('assigned_students') or 0) for g in data['guides'])
    return jsonify(data)

@app.route('/api/universities', methods=['POST'])
@login_required
@require_perm('can_manage_universities')
def add_university():
    d = request.json or {}; tid = current_tenant_id()
    name = re.sub(r'\s+', ' ', str(d.get('name') or '')).strip()
    if not name: return jsonify({'error':'University name is required'}), 400
    same, similar = university_matches(tid, name)
    if same: return jsonify({'error': f'This university already exists as "{same}"', 'existing': same}), 409
    if similar and not d.get('force'):
        return jsonify({'error': 'A similar university already exists: ' + ', '.join(similar), 'similar': similar, 'need_confirm': True}), 409
    try: q_ret("INSERT INTO universities (tenant_id,name,state,color) VALUES (%s,%s,%s,%s) RETURNING id", (tid,name,d.get('state'),d.get('color','#1A6CF6')))
    except psycopg2.errors.UniqueViolation: get_db().rollback(); return jsonify({'error':'Already exists'}), 409
    return jsonify({'success':True}), 201


UNIV_STOP = {'university', 'univ', 'uni', 'the', 'of', 'and', 'vishwavidyalaya', 'vishwavidyalay', 'vidyapeeth', 'vidyapith'}


def univ_key(name):
    """'Sikkim Alpine University, ' / 'SIKKIM ALPINE UNIV.' / 'sikkim-alpine university' -> 'alpinesikkim' style key."""
    words = re.sub(r'[^a-z0-9 ]+', ' ', str(name or '').lower()).split()
    return ''.join(sorted(w for w in words if w not in UNIV_STOP)) or ''.join(words)


def university_matches(tid, name):
    """(exact existing name or None, [similar names])."""
    import difflib
    key = univ_key(name); low = re.sub(r'\s+', ' ', str(name or '')).strip().lower()
    same = None; similar = []
    for r in q("SELECT name FROM universities WHERE tenant_id=%s", (tid,)):
        n = r['name'] or ''
        if n.strip().lower() == low: same = n; break
        k = univ_key(n)
        if k and (k == key or difflib.SequenceMatcher(None, k, key).ratio() >= 0.86):
            similar.append(n)
    return same, similar


def canonical_university(tid, name):
    """Use the master list spelling when the typed name is the same university written differently."""
    name = re.sub(r'\s+', ' ', str(name or '')).strip()
    if not name or not tid: return name
    key = univ_key(name)
    for r in q("SELECT name FROM universities WHERE tenant_id=%s", (tid,)):
        if (r['name'] or '').strip().lower() == name.lower() or univ_key(r['name']) == key:
            return r['name']
    return name


UNIV_NAME_TABLES = ('students', 'university_payables', 'leads', 'references_', 'documents', 'expenses')


@app.route('/api/universities/duplicates')
@login_required
@require_perm('can_manage_universities')
def university_duplicates():
    """Groups of master entries that look like the same university, and names used on records that are not in the master list."""
    import difflib
    tid = current_tenant_id()
    unis = q("SELECT id, name FROM universities WHERE tenant_id=%s ORDER BY id", (tid,))
    usage = {}
    for r in q("SELECT LOWER(TRIM(university)) AS n, COUNT(*) AS c FROM students WHERE tenant_id=%s AND COALESCE(TRIM(university),'')<>'' GROUP BY 1", (tid,)):
        usage[r['n']] = r['c']
    groups, used = [], set()
    for i, a in enumerate(unis):
        if a['id'] in used: continue
        ka = univ_key(a['name']); grp = [a]
        for b in unis[i+1:]:
            if b['id'] in used: continue
            kb = univ_key(b['name'])
            if ka == kb or difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.86:
                grp.append(b); used.add(b['id'])
        if len(grp) > 1:
            used.add(a['id'])
            groups.append([{'id': g['id'], 'name': g['name'], 'students': usage.get((g['name'] or '').strip().lower(), 0)} for g in grp])
    master = {(u['name'] or '').strip().lower(): u['name'] for u in unis}
    unknown = []
    for r in q("SELECT TRIM(university) AS n, COUNT(*) AS c FROM students WHERE tenant_id=%s AND COALESCE(TRIM(university),'')<>'' GROUP BY 1 ORDER BY 2 DESC", (tid,)):
        if r['n'].lower() in master: continue
        if r['n'] in master.values(): continue
        suggest = canonical_university(tid, r['n'])
        unknown.append({'name': r['n'], 'students': r['c'], 'suggest': suggest if suggest != r['n'] else None})
    return jsonify({'groups': groups, 'unknown': unknown, 'universities': [serialize(u) for u in unis]})


@app.route('/api/universities/merge', methods=['POST'])
@login_required
@require_perm('can_manage_universities')
def merge_universities():
    """Move everything from duplicate universities (or from loose names on records) to one university in the master list."""
    d = request.json or {}; tid = current_tenant_id()
    target = q("SELECT * FROM universities WHERE id=%s AND tenant_id=%s", (d.get('target_id'), tid), one=True)
    if not target: return jsonify({'error':'Choose the university to keep'}), 400
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit() and int(x) != target['id']]
    srcs = q("SELECT id, name FROM universities WHERE id = ANY(%s) AND tenant_id=%s", (ids, tid)) if ids else []
    names = [x['name'] for x in srcs] + [str(n).strip() for n in (d.get('names') or []) if str(n).strip()]
    if not names: return jsonify({'error':'Choose what to merge'}), 400
    moved = 0
    for n in names:
        for tbl in UNIV_NAME_TABLES:
            try: moved += q(f"UPDATE {tbl} SET university=%s WHERE tenant_id=%s AND LOWER(TRIM(university))=LOWER(TRIM(%s))", (target['name'], tid, n), commit=True) or 0
            except Exception: get_db().rollback()
        try: q("UPDATE parties SET universities=REPLACE(universities,%s,%s) WHERE tenant_id=%s AND universities ILIKE %s", (n, target['name'], tid, '%'+n+'%'), commit=True)
        except Exception: get_db().rollback()
    fks = q("""SELECT cl.relname AS child, att.attname AS col FROM pg_constraint c JOIN pg_class cl ON cl.oid=c.conrelid JOIN pg_class pl ON pl.oid=c.confrelid
               JOIN pg_attribute att ON att.attrelid=c.conrelid AND att.attnum=c.conkey[1] WHERE c.contype='f' AND pl.relname='universities'""")
    for src in srcs:
        for fk in fks:
            try:
                if fk['child'] == 'user_universities':
                    q("DELETE FROM user_universities WHERE university_id=%s AND user_id IN (SELECT user_id FROM user_universities WHERE university_id=%s)", (src['id'], target['id']), commit=True)
                q(f'UPDATE "{fk["child"]}" SET "{fk["col"]}"=%s WHERE "{fk["col"]}"=%s', (target['id'], src['id']), commit=True)
            except Exception: get_db().rollback()
        q("DELETE FROM universities WHERE id=%s AND tenant_id=%s", (src['id'], tid), commit=True)
    log_action('Merge','University',target['id'], f"{', '.join(names)} -> {target['name']}")
    return jsonify({'success':True,'merged':len(names),'records_updated':moved,'kept':target['name']})

@app.route('/api/universities/<int:uid_>', methods=['PUT'])
@login_required
@require_perm('can_manage_universities')
def update_university(uid_):
    d = request.json or {}
    tf,tp = tenant_filter('', include_super=True)
    old = q("SELECT * FROM universities WHERE id=%s"+tf, (uid_,*tp), one=True)
    if not old: return jsonify({'error':'University not found'}), 404
    name = (d.get('name') or '').strip() or old['name']
    if name.lower() != (old['name'] or '').lower() and q("SELECT 1 FROM universities WHERE tenant_id=%s AND LOWER(name)=LOWER(%s) AND id<>%s", (old['tenant_id'], name, uid_), one=True):
        return jsonify({'error':'A university with this name already exists'}), 409
    q("""UPDATE universities SET name=%s,state=%s,color=%s,is_active=%s,contact_person=%s,contact_phone=%s,contact_email=%s,address=%s,notes=%s WHERE id=%s""",
      (name,d.get('state'),d.get('color') or old.get('color') or '#1A6CF6',d.get('is_active',True),d.get('contact_person'),d.get('contact_phone'),d.get('contact_email'),d.get('address'),d.get('notes'),uid_), commit=True)
    if name != old['name']:
        # Students / payables / leads store the university NAME, so a rename must follow through.
        for tbl in ('students', 'university_payables', 'leads', 'references_', 'documents', 'expenses'):
            try: q(f"UPDATE {tbl} SET university=%s WHERE tenant_id=%s AND university=%s", (name, old['tenant_id'], old['name']), commit=True)
            except Exception: get_db().rollback()
    new = q("SELECT * FROM universities WHERE id=%s", (uid_,), one=True)
    log_action('Edit','University',uid_,name, diff_rows(old, new, ['name','state','is_active','contact_person','contact_phone','contact_email','address','notes']))
    return jsonify({'success':True})

@app.route('/api/universities/<int:uid_>/mou', methods=['GET', 'POST'])
@login_required
def university_mou(uid_):
    tf,tp = tenant_filter('', include_super=True)
    u = q("SELECT id, tenant_id, mou_path FROM universities WHERE id=%s"+tf, (uid_,*tp), one=True)
    if not u: return jsonify({'error':'University not found'}), 404
    if request.method == 'GET':
        if not u.get('mou_path'): return jsonify({'error':'MOU upload failed'}), 404
        return send_upload(u['mou_path'])
    if not has_any_perm('can_manage_universities'): return jsonify({'error':'Permission denied: can_manage_universities'}), 403
    file = request.files.get('file')
    if not file or not file.filename or not allowed_file(file.filename): return jsonify({'error':'Choose a PDF, image or DOC file'}), 400
    file.seek(0, os.SEEK_END); size = file.tell(); file.seek(0)
    if size > MAX_UPLOAD_BYTES: return jsonify({'error':f'File size max {MAX_UPLOAD_BYTES // (1024*1024)} MB allowed'}), 400
    err = check_storage_limit(u['tenant_id'], size)
    if err: return jsonify({'error': err}), 403
    fname = f"univ_{uid_}_{uuid.uuid4().hex[:8]}.{file.filename.rsplit('.',1)[1].lower()}"
    store_upload(file, fname, current_tenant_id())
    q("UPDATE universities SET mou_path=%s, mou_name=%s WHERE id=%s", (fname, file.filename, uid_), commit=True)
    log_action('Upload','University',uid_,'MOU '+file.filename)
    return jsonify({'success':True})

@app.route('/api/universities/<int:uid_>', methods=['DELETE'])
@login_required
@require_perm('can_manage_universities')
def delete_university(uid_):
    tf,tp = tenant_filter('', include_super=True)
    row = q_ret("DELETE FROM universities WHERE id=%s"+tf+" RETURNING id", (uid_,*tp))
    if not row: return jsonify({'error':'University not found'}), 404
    return jsonify({'success':True})

@app.route('/api/universities/<int:uid_>/guides', methods=['POST'])
@login_required
@require_perm('can_manage_universities')
def add_guide(uid_):
    d = request.form if request.form else (request.json or {})
    if not d.get('name'): return jsonify({'error':'Guide name required'}), 400
    if guide_capacity(d.get('designation')) <= 0: return jsonify({'error':'Select valid designation'}), 400
    univ = q("SELECT tenant_id FROM universities WHERE id=%s", (uid_,), one=True)
    if not univ or not ensure_tenant_access(univ.get('tenant_id')): return jsonify({'error':'University access denied'}), 403
    row = q_ret("INSERT INTO guides (tenant_id,university_id,name,designation,department,subject,mobile,email,assigned_students,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (univ.get('tenant_id'),uid_,d.get('name'),d.get('designation'),d.get('department'),d.get('subject'),d.get('mobile'),d.get('email'),0,session['user_id']))
    try:
        sync_guide_students(row['id'], d.get('student_ids') or [])
    except ValueError as e:
        q("DELETE FROM guides WHERE id=%s", (row['id'],), commit=True)
        return jsonify({'error':str(e)}), 400
    row = q("SELECT * FROM guides WHERE id=%s", (row['id'],), one=True)
    return jsonify(serialize_guide(row)), 201

@app.route('/api/guides/<int:gid>', methods=['PUT'])
@login_required
@require_perm('can_manage_universities')
def update_guide(gid):
    d = request.form if request.form else (request.json or {})
    if guide_capacity(d.get('designation')) <= 0: return jsonify({'error':'Select valid designation'}), 400
    tf,tp = tenant_filter('', include_super=True)
    row = q_ret("UPDATE guides SET name=%s,designation=%s,department=%s,subject=%s,mobile=%s,email=%s,assigned_students=%s WHERE id=%s"+tf+" RETURNING *",
                (d.get('name'),d.get('designation'),d.get('department'),d.get('subject'),d.get('mobile'),d.get('email'),int(d.get('assigned_students') or 0),gid,*tp))
    if not row: return jsonify({'error':'Guide not found or access denied'}), 404
    if 'student_ids' in d:
        try:
            sync_guide_students(gid, d.get('student_ids') or [])
        except ValueError as e:
            return jsonify({'error':str(e)}), 400
        row = q("SELECT * FROM guides WHERE id=%s", (gid,), one=True)
    return jsonify(serialize_guide(row))

@app.route('/api/guides/<int:gid>/upload', methods=['POST'])
@login_required
@require_perm('can_manage_universities')
def upload_guide_file(gid):
    tf,tp = tenant_filter('', include_super=True)
    guide = q("SELECT id,tenant_id FROM guides WHERE id=%s"+tf, (gid,*tp), one=True)
    if not guide: return jsonify({'error':'Guide not found or access denied'}), 404
    if 'file' not in request.files: return jsonify({'error':'No file'}), 400
    file = request.files['file']
    file.seek(0, os.SEEK_END); size = file.tell(); file.seek(0)
    if size > MAX_UPLOAD_BYTES: return jsonify({'error':f'File size max {MAX_UPLOAD_BYTES // (1024*1024)} MB allowed'}), 400
    storage_error = check_storage_limit(guide.get('tenant_id'), size)
    if storage_error: return jsonify({'error':storage_error}), 403
    if not allowed_file(file.filename): return jsonify({'error':'Invalid type'}), 400
    ext = file.filename.rsplit('.',1)[1].lower()
    filename = f"guide_{gid}_{uuid.uuid4().hex[:8]}.{ext}"
    store_upload(file, filename, current_tenant_id())
    q("UPDATE guides SET file_path=%s,file_name=%s WHERE id=%s"+tf, (filename,file.filename,gid,*tp), commit=True)
    return jsonify({'success':True,'url':f'/uploads/{filename}'})

@app.route('/api/guides/<int:gid>', methods=['DELETE'])
@login_required
@require_perm('can_manage_universities')
def delete_guide(gid):
    tf,tp = tenant_filter('', include_super=True)
    row = q("SELECT file_path FROM guides WHERE id=%s"+tf, (gid,*tp), one=True)
    if not row: return jsonify({'error':'Guide not found or access denied'}), 404
    if row and row.get('file_path'):
        delete_upload(row['file_path'])
    q("DELETE FROM guides WHERE id=%s"+tf, (gid,*tp), commit=True)
    return jsonify({'success':True})

# ACADEMIC SESSIONS
@app.route('/api/sessions', methods=['GET'])
@login_required
def get_sessions():
    tf,tp = tenant_filter('a', include_super=True)
    return jsonify([serialize(r) for r in q("SELECT a.*, (SELECT COUNT(*) FROM students s WHERE s.session_id=a.id)::int AS student_count FROM academic_sessions a WHERE TRUE"+tf+" ORDER BY a.id DESC", tp)])

@app.route('/api/sessions/<int:sid>', methods=['PUT'])
@login_required
@super_admin_required
def update_session(sid):
    d = request.json or {}
    if not (d.get('name') or '').strip(): return jsonify({'error':'Session name is required'}), 400
    row = q_ret("UPDATE academic_sessions SET name=%s, start_date=%s, end_date=%s WHERE id=%s AND tenant_id=%s RETURNING *",
                (d['name'].strip(), parse_date_value(d.get('start_date')), parse_date_value(d.get('end_date')), sid, current_tenant_id()))
    if not row: return jsonify({'error':'Session not found'}), 404
    log_action('Edit','Session',sid,row['name'])
    return jsonify(serialize(row))

@app.route('/api/sessions', methods=['POST'])
@login_required
@super_admin_required
def add_session():
    d = request.json or {}
    row = q_ret("INSERT INTO academic_sessions (tenant_id,name,start_date,end_date,is_active,created_by) VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                (current_tenant_id(),d.get('name'),d.get('start_date') or None,d.get('end_date') or None,False,session['user_id']))
    return jsonify(serialize(row)), 201

@app.route('/api/sessions/<int:sid>/activate', methods=['POST'])
@login_required
@super_admin_required
def activate_session(sid):
    tid=current_tenant_id()
    q("UPDATE academic_sessions SET is_active=FALSE WHERE tenant_id=%s", (tid,), commit=True)
    q("UPDATE academic_sessions SET is_active=TRUE WHERE id=%s AND tenant_id=%s", (sid,tid), commit=True)
    log_action('Activate','Session',sid)
    return jsonify({'success':True})

@app.route('/api/sessions/<int:sid>', methods=['DELETE'])
@login_required
@super_admin_required
def delete_session(sid):
    active = q("SELECT is_active FROM academic_sessions WHERE id=%s AND tenant_id=%s", (sid,current_tenant_id()), one=True)
    if active and active['is_active']: return jsonify({'error':'Cannot delete active session'}), 400
    q("DELETE FROM academic_sessions WHERE id=%s AND tenant_id=%s", (sid,current_tenant_id()), commit=True); return jsonify({'success':True})

# MASTER DATA
def clean_fee_type(v):
    """Imported sheets sometimes carry numbers or blanks in the Fee Type column: never turn those into fee types."""
    v = re.sub(r'\s+', ' ', str(v or '')).strip()
    if not v or re.fullmatch(r'[\d\s.,/-]+', v) or len(v) < 2:
        return 'Tuition Fee'
    return v


FEE_TYPE_COLUMNS = [('fee_installments', 'fee_type'), ('fee_payments', 'fee_type'), ('university_payables', 'fee_type')]


def fee_type_usage(tid, name):
    used = 0
    for table, col in FEE_TYPE_COLUMNS:
        try: used += int(q(f"SELECT COUNT(*) AS c FROM {table} WHERE tenant_id=%s AND LOWER(TRIM({col}))=LOWER(TRIM(%s))", (tid, name), one=True)['c'])
        except Exception: get_db().rollback()
    return used


@app.route('/api/masters/fee-types/merge', methods=['POST'])
@login_required
def merge_fee_types():
    """Move every use of one or more fee types to another fee type, then remove them."""
    if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_fee_types')):
        return jsonify({'error':'Permission denied: can_manage_fee_types'}), 403
    d = request.json or {}; tid = current_tenant_id()
    target = q("SELECT * FROM fee_types WHERE id=%s AND tenant_id=%s", (d.get('target_id'), tid), one=True)
    if not target: return jsonify({'error':'Choose the fee type to keep'}), 400
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit() and int(x) != target['id']]
    srcs = q("SELECT id, name FROM fee_types WHERE id = ANY(%s) AND tenant_id=%s", (ids, tid)) if ids else []
    if not srcs: return jsonify({'error':'Choose the fee types to merge'}), 400
    moved = 0
    for src in srcs:
        for table, col in FEE_TYPE_COLUMNS:
            try:
                moved += q(f"UPDATE {table} SET {col}=%s WHERE tenant_id=%s AND LOWER(TRIM({col}))=LOWER(TRIM(%s))", (target['name'], tid, src['name']), commit=True) or 0
            except Exception:
                get_db().rollback()
        q("DELETE FROM fee_types WHERE id=%s AND tenant_id=%s", (src['id'], tid), commit=True)
    log_action('Merge','Fee Type',target['id'],f"{', '.join(x['name'] for x in srcs)} -> {target['name']}")
    return jsonify({'success':True,'merged':len(srcs),'records_updated':moved})


@app.route('/api/masters/fee-types/delete-unused', methods=['POST'])
@login_required
def delete_unused_fee_types():
    if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_fee_types')):
        return jsonify({'error':'Permission denied: can_manage_fee_types'}), 403
    tid = current_tenant_id(); ids = set(int(x) for x in ((request.json or {}).get('ids') or []) if str(x).isdigit())
    gone = []
    for r in q("SELECT id, name FROM fee_types WHERE tenant_id=%s", (tid,)):
        if ids and r['id'] not in ids: continue
        if not fee_type_usage(tid, r['name']):
            q("DELETE FROM fee_types WHERE id=%s", (r['id'],), commit=True); gone.append(r['name'])
    log_action('Delete','Fee Type',None,'Unused: ' + ', '.join(gone))
    return jsonify({'success':True,'deleted':gone})


MASTER_TABLES = {'courses':'courses','subjects':'subjects','document-types':'document_types','fee-types':'fee_types','student-statuses':'student_statuses'}

def master_table(kind):
    table = MASTER_TABLES.get(kind)
    if not table: return None
    return table

MASTER_USAGE_SQL = {
    'courses': ["SELECT COUNT(*) AS c FROM students WHERE tenant_id=%s AND LOWER(course)=LOWER(%s)"],
    'subjects': ["SELECT COUNT(*) AS c FROM students WHERE tenant_id=%s AND LOWER(subject)=LOWER(%s)"],
    'document_types': ["SELECT COUNT(*) AS c FROM documents WHERE tenant_id=%s AND LOWER(doc_type)=LOWER(%s)"],
    'fee_types': ["SELECT COUNT(*) AS c FROM fee_installments WHERE tenant_id=%s AND LOWER(TRIM(fee_type))=LOWER(TRIM(%s))",
                  "SELECT COUNT(*) AS c FROM fee_payments WHERE tenant_id=%s AND LOWER(TRIM(fee_type))=LOWER(TRIM(%s))",
                  "SELECT COUNT(*) AS c FROM university_payables WHERE tenant_id=%s AND LOWER(TRIM(fee_type))=LOWER(TRIM(%s))"],
    'student_statuses': ["SELECT COUNT(*) AS c FROM students WHERE tenant_id=%s AND LOWER(status)=LOWER(%s)"],
}
def master_usage(table, tid, name):
    total = 0
    for sql in MASTER_USAGE_SQL.get(table, []):
        try: total += int(q(sql, (tid, name), one=True)['c'] or 0)
        except Exception: get_db().rollback()
    return total

@app.route('/api/masters/<kind>', methods=['GET'])
@login_required
def list_master(kind):
    table = master_table(kind)
    if not table: return jsonify({'error':'Invalid master'}), 404
    if request.args.get('usage') == '1':
        tf,tp = tenant_filter('', include_super=True)
        rows = q(f"SELECT * FROM {table} WHERE TRUE"+tf+" ORDER BY name", tp)
        out = []
        for r in rows:
            sr = serialize(r); sr['usage'] = master_usage(table, r.get('tenant_id'), r.get('name')); out.append(sr)
        return jsonify(out)
    tf,tp = tenant_filter('', include_super=True)
    if table == 'subjects':
        rows = q("SELECT id,name,course_name,is_active,created_at FROM subjects WHERE TRUE"+tf+" ORDER BY name", tp)
    elif table == 'fee_types':
        rows = q("SELECT id,name,category,is_active,created_at FROM fee_types WHERE TRUE"+tf+" ORDER BY name", tp)
    elif table == 'document_types':
        rows = q("SELECT id,name,category,is_active,created_at FROM document_types WHERE TRUE"+tf+" ORDER BY name", tp)
    elif table == 'student_statuses':
        rows = q("SELECT id,name,category,is_active,created_at FROM student_statuses WHERE TRUE"+tf+" ORDER BY name", tp)
    else:
        rows = q("SELECT id,name,is_active,created_at FROM courses WHERE TRUE"+tf+" ORDER BY name", tp)
    return jsonify([serialize(r) for r in rows])

@app.route('/api/masters/<kind>', methods=['POST'])
@login_required
def add_master(kind):
    if kind == 'fee-types':
        if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_fee_types')): return jsonify({'error':'Permission denied: can_manage_fee_types'}), 403
    elif not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_masters')): return jsonify({'error':'Permission denied: can_manage_masters'}), 403

    table = master_table(kind)
    if not table: return jsonify({'error':'Invalid master'}), 404
    d = request.json or {}; name = (d.get('name') or '').strip()
    if not name: return jsonify({'error':'Name required'}), 400
    try:
        if table == 'subjects':
            row = q_ret("INSERT INTO subjects (tenant_id,name,course_name,is_active) VALUES (%s,%s,%s,%s) RETURNING *", (current_tenant_id(),name,d.get('course_name'),d.get('is_active',True)))
        elif table == 'fee_types':
            row = q_ret("INSERT INTO fee_types (tenant_id,name,category,is_active) VALUES (%s,%s,%s,%s) RETURNING *", (current_tenant_id(),name,d.get('category','Student Fee'),d.get('is_active',True)))
        elif table == 'document_types':
            row = q_ret("INSERT INTO document_types (tenant_id,name,category,is_active) VALUES (%s,%s,%s,%s) RETURNING *", (current_tenant_id(),name,d.get('category','Student'),d.get('is_active',True)))
        elif table == 'student_statuses':
            row = q_ret("INSERT INTO student_statuses (tenant_id,name,category,is_active) VALUES (%s,%s,%s,%s) RETURNING *", (current_tenant_id(),name,d.get('category','Student'),d.get('is_active',True)))
        else:
            row = q_ret("INSERT INTO courses (tenant_id,name,is_active) VALUES (%s,%s,%s) RETURNING *", (current_tenant_id(),name,d.get('is_active',True)))
    except psycopg2.errors.UniqueViolation:
        get_db().rollback(); return jsonify({'error':'Already exists'}), 409
    log_action('Add','Master',row['id'] if row else None,f'{kind}: {name}')
    return jsonify(serialize(row)), 201

def rename_document_type(tid, old, new):
    """A document type renamed in Masters is renamed everywhere: recorded documents and the required-document lists."""
    q("UPDATE documents SET doc_type=%s WHERE tenant_id=%s AND LOWER(TRIM(doc_type))=LOWER(TRIM(%s))", (new, tid, old), commit=True)
    t = q("SELECT univ_doc_rules, student_doc_rules FROM tenants WHERE id=%s", (tid,), one=True) or {}
    for col in ('univ_doc_rules', 'student_doc_rules'):
        r = t.get(col)
        if isinstance(r, str):
            try: r = json.loads(r)
            except Exception: r = None
        if not isinstance(r, dict):
            kh = sys.modules.get('khata')  # rules never saved: start from the built-in default list
            dflt = kh and (kh.DEFAULT_STUDENT_DOC_RULES if col == 'student_doc_rules' else kh.DEFAULT_DOC_RULES)
            if not dflt:
                continue
            r = json.loads(json.dumps(dflt))
            if not any(str(x).strip().lower() == old.strip().lower() for v in [r.get('PHD'), r.get('PG'), r.get('UG')] for x in (v or [])):
                continue
            q(f"UPDATE tenants SET {col}=%s WHERE id=%s", (json.dumps(r), tid), commit=True)
        fix = lambda lst: list(dict.fromkeys(new if str(x).strip().lower() == old.strip().lower() else x for x in (lst or [])))
        changed = json.dumps(r)
        for k in ('PHD', 'PG', 'UG'):
            if isinstance(r.get(k), list): r[k] = fix(r[k])
        if isinstance(r.get('courses'), dict):
            r['courses'] = {c: fix(v) for c, v in r['courses'].items()}
        if json.dumps(r) != changed:
            q(f"UPDATE tenants SET {col}=%s WHERE id=%s", (json.dumps(r), tid), commit=True)

@app.route('/api/masters/<kind>/<int:mid>', methods=['PUT'])
@login_required
def update_master(kind, mid):
    if kind == 'fee-types':
        if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_fee_types')): return jsonify({'error':'Permission denied: can_manage_fee_types'}), 403
    elif not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_masters')): return jsonify({'error':'Permission denied: can_manage_masters'}), 403
    table = master_table(kind)
    if not table: return jsonify({'error':'Invalid master'}), 404
    d = request.json or {}; name = (d.get('name') or '').strip()
    if not name: return jsonify({'error':'Name required'}), 400
    if table == 'subjects':
        row = q_ret("UPDATE subjects SET name=%s,course_name=%s,is_active=%s WHERE id=%s AND tenant_id=%s RETURNING *", (name,d.get('course_name'),d.get('is_active',True),mid,current_tenant_id()))
    elif table == 'fee_types':
        row = q_ret("UPDATE fee_types SET name=%s,category=%s,is_active=%s WHERE id=%s AND tenant_id=%s RETURNING *", (name,d.get('category','Student Fee'),d.get('is_active',True),mid,current_tenant_id()))
    elif table == 'document_types':
        prev = q("SELECT name FROM document_types WHERE id=%s AND tenant_id=%s", (mid, current_tenant_id()), one=True)
        if prev and prev['name'].strip().lower() != name.lower() and q("SELECT 1 FROM document_types WHERE tenant_id=%s AND LOWER(name)=LOWER(%s) AND id<>%s", (current_tenant_id(), name, mid), one=True):
            return jsonify({'error': 'A document type with this name already exists'}), 409
        row = q_ret("UPDATE document_types SET name=%s,category=%s,is_active=%s WHERE id=%s AND tenant_id=%s RETURNING *", (name,d.get('category','Student'),d.get('is_active',True),mid,current_tenant_id()))
        if row and prev and prev['name'] != name:
            rename_document_type(current_tenant_id(), prev['name'], name)
    elif table == 'student_statuses':
        row = q_ret("UPDATE student_statuses SET name=%s,category=%s,is_active=%s WHERE id=%s AND tenant_id=%s RETURNING *", (name,d.get('category','Student'),d.get('is_active',True),mid,current_tenant_id()))
    else:
        row = q_ret("UPDATE courses SET name=%s,is_active=%s WHERE id=%s AND tenant_id=%s RETURNING *", (name,d.get('is_active',True),mid,current_tenant_id()))
    if not row: return jsonify({'error':'Not found'}), 404
    log_action('Edit','Master',mid,f'{kind}: {name}')
    return jsonify(serialize(row))

@app.route('/api/masters/<kind>/<int:mid>', methods=['DELETE'])
@login_required
def delete_master(kind, mid):
    if kind == 'fee-types':
        if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_fee_types')): return jsonify({'error':'Permission denied: can_manage_fee_types'}), 403
    elif not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_masters')): return jsonify({'error':'Permission denied: can_manage_masters'}), 403
    table = master_table(kind)
    if not table: return jsonify({'error':'Invalid master'}), 404
    item = q(f"SELECT name FROM {table} WHERE id=%s AND tenant_id=%s", (mid,current_tenant_id()), one=True)
    if not item: return jsonify({'error':'Not found'}), 404
    used = master_usage(table, current_tenant_id(), item['name'])
    if used:
        return jsonify({'error':f"'{item['name']}' is used in {used} records. Mark it Inactive instead of deleting."}), 409
    q(f"DELETE FROM {table} WHERE id=%s AND tenant_id=%s", (mid,current_tenant_id()), commit=True)
    log_action('Delete','Master',mid,kind)
    return jsonify({'success':True})
# DOCUMENTS
@app.route('/api/documents', methods=['GET'])
@login_required
@require_perm('can_view_documents')
def get_documents():
    uid = session['user_id']; sid = request.args.get('student_id')
    fs, fp = student_filter(uid,'s')
    sql = "SELECT d.*, s.name AS student_name, u.full_name AS by_name FROM documents d LEFT JOIN students s ON s.id=d.student_id LEFT JOIN users u ON u.id=d.uploaded_by WHERE TRUE"
    params = []
    if not is_super_admin():
        sql += f" AND (d.student_id IS NULL OR d.student_id IN (SELECT id FROM students WHERE TRUE {fs}))"; params.extend(fp)
    if sid: sql += " AND d.student_id=%s"; params.append(int(sid))
    result = []
    for r in q(sql+' ORDER BY d.id DESC', params):
        sr = serialize(r)
        if r.get('file_path') and is_admin(): sr['file_url'] = f'/uploads/{r["file_path"]}'
        result.append(sr)
    return jsonify(result)

@app.route('/api/documents', methods=['POST'])
@login_required
@require_perm('can_issue_document')
def add_document():
    d = request.json or {}
    tid = current_tenant_id()
    if d.get('student_id'):
        fs, fp = student_filter(session['user_id'],'s')
        st = q(f"SELECT tenant_id FROM students s WHERE s.id=%s {fs}", [d.get('student_id')]+list(fp), one=True)
        if not st: return jsonify({'error':'Student access denied'}), 403
        tid = st.get('tenant_id')
    row = q_ret("INSERT INTO documents (tenant_id,student_id,student,doc_type,university,issue_date,expiry_date,status,delivered_to,uploaded_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
          (tid,d.get('student_id'),d.get('student'),d.get('doc_type'),d.get('university'),d.get('issue_date') or None,d.get('expiry_date') or None,d.get('status','Delivered'),d.get('delivered_to'),session['user_id']))
    log_action('Issue','Document',row['id'] if row else None,d.get('doc_type'))
    return jsonify(serialize(row)), 201

@app.route('/api/documents/<int:did>/upload', methods=['POST'])
@login_required
@require_perm('can_upload_document')
def upload_doc_file(did):
    tf,tp = tenant_filter('', include_super=True)
    doc = q("SELECT id,tenant_id FROM documents WHERE id=%s"+tf, (did,*tp), one=True)
    if not doc: return jsonify({'error':'Document not found or access denied'}), 404
    if 'file' not in request.files: return jsonify({'error':'No file'}), 400
    file = request.files['file']
    file.seek(0, os.SEEK_END); size = file.tell(); file.seek(0)
    if size > MAX_UPLOAD_BYTES: return jsonify({'error':f'File size max {MAX_UPLOAD_BYTES // (1024*1024)} MB allowed'}), 400
    storage_error = check_storage_limit(doc.get('tenant_id'), size)
    if storage_error: return jsonify({'error':storage_error}), 403
    if not allowed_file(file.filename): return jsonify({'error':'Invalid type'}), 400
    ext = file.filename.rsplit('.',1)[1].lower()
    filename = f"doc_{did}_{uuid.uuid4().hex[:8]}.{ext}"
    store_upload(file, filename, current_tenant_id())
    q("UPDATE documents SET file_path=%s,file_name=%s,uploaded_by=%s WHERE id=%s"+tf,
      (filename,file.filename,session['user_id'],did,*tp), commit=True)
    return jsonify({'success':True,'url':f'/uploads/{filename}'})

@app.route('/api/documents/<int:did>', methods=['PUT'])
@login_required
@require_any_perm('can_issue_document', 'can_upload_document')
def update_document(did):
    tf, tp = tenant_filter('', include_super=True)
    old = q("SELECT * FROM documents WHERE id=%s"+tf, (did, *tp), one=True)
    if not old: return jsonify({'error':'Document not found or access denied'}), 404
    d = request.json or {}
    row = q_ret("""UPDATE documents SET doc_type=COALESCE(NULLIF(%s,''),doc_type), status=COALESCE(NULLIF(%s,''),status), delivered_to=%s,
                   issue_date=%s, expiry_date=%s WHERE id=%s RETURNING *""",
                (d.get('doc_type'), d.get('status'), d.get('delivered_to'), parse_date_value(d.get('issue_date')), parse_date_value(d.get('expiry_date')), did))
    log_action('Edit', 'Document', did, row.get('doc_type'), diff_rows(old, row, ['doc_type','status','delivered_to','issue_date','expiry_date']))
    return jsonify(serialize(row))

@app.route('/api/documents/<int:did>', methods=['DELETE'])
@login_required
@require_perm('can_delete_document')
def delete_document(did):
    tf,tp = tenant_filter('', include_super=True)
    doc = q("SELECT file_path FROM documents WHERE id=%s"+tf, (did,*tp), one=True)
    if not doc: return jsonify({'error':'Document not found or access denied'}), 404
    if doc and doc.get('file_path'):
        delete_upload(doc['file_path'])
    q("DELETE FROM documents WHERE id=%s"+tf, (did,*tp), commit=True); log_action('Delete','Document',did); return jsonify({'success':True})

# NOTIFICATIONS
@app.route('/api/notifications', methods=['GET'])
@login_required
def get_notifications():
    uid = session['user_id']
    return jsonify([serialize(r) for r in q("SELECT * FROM notifications WHERE user_id=%s ORDER BY created_at DESC LIMIT 30", (uid,))])

@app.route('/api/notifications/read-all', methods=['POST'])
@login_required
def mark_all_read():
    q("UPDATE notifications SET is_read=TRUE WHERE user_id=%s", (session['user_id'],), commit=True); return jsonify({'success':True})

@app.route('/api/notifications/<int:nid>/read', methods=['POST'])
@login_required
def mark_read(nid):
    q("UPDATE notifications SET is_read=TRUE WHERE id=%s AND user_id=%s", (nid,session['user_id']), commit=True); return jsonify({'success':True})

# USERS
@app.route('/api/tenants', methods=['GET'])
@login_required
@super_admin_required
def get_tenants():
    if is_super_admin():
        rows = q("""SELECT t.*,
                    COUNT(DISTINCT u.id)::int AS user_count,
                    COUNT(DISTINCT s.id)::int AS student_count
                    FROM tenants t
                    LEFT JOIN users u ON u.tenant_id=t.id
                    LEFT JOIN students s ON s.tenant_id=t.id
                    GROUP BY t.id
                    ORDER BY t.id""")
    else:
        rows = q("""SELECT t.*,
                    COUNT(DISTINCT u.id)::int AS user_count,
                    COUNT(DISTINCT s.id)::int AS student_count
                    FROM tenants t
                    LEFT JOIN users u ON u.tenant_id=t.id
                    LEFT JOIN students s ON s.tenant_id=t.id
                    WHERE t.id=%s
                    GROUP BY t.id""", (current_tenant_id(),))
    # Client health score (was mistakenly computed per fee-payment row instead).
    last_logins = {r['tenant_id']: r['last_login'] for r in q("SELECT tenant_id, MAX(last_login) AS last_login FROM users GROUP BY tenant_id")}
    out = []
    for r in rows:
        sr = serialize(r); score = 30
        end = _date_value(r.get('subscription_end'))
        if end and end >= date.today(): score += 25
        if (r.get('status') or 'Active') == 'Active': score += 20
        if int(r.get('student_count') or 0) > 0: score += 15
        ll = last_logins.get(r['id'])
        if ll and (datetime.now() - ll).days <= 15: score += 10
        sr['health_score'] = min(score, 100)
        out.append(sr)
    return jsonify(out)

@app.route('/api/tenants', methods=['POST'])
@login_required
@super_admin_required
def add_tenant():
    if not is_super_admin(): return jsonify({'error':'Only Super Admin can add clients'}), 403
    d = request.json or {}
    name = (d.get('name') or '').strip()
    if not name: return jsonify({'error':'Client name required'}), 400
    row = q_ret("""INSERT INTO tenants (name,status,subscription_start,subscription_end,plan_name,client_code,custom_domain,subdomain,logo_url,letterhead_text,grace_days,crm_status,next_followup_date,crm_notes,max_students,max_users,storage_limit_mb,cloud_backup_enabled,cloud_backup_provider,cloud_backup_folder,notes)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (name) DO UPDATE SET status=EXCLUDED.status, subscription_start=EXCLUDED.subscription_start,
                   subscription_end=EXCLUDED.subscription_end, plan_name=EXCLUDED.plan_name, client_code=EXCLUDED.client_code,
                   custom_domain=EXCLUDED.custom_domain, subdomain=EXCLUDED.subdomain,
                   logo_url=EXCLUDED.logo_url, letterhead_text=EXCLUDED.letterhead_text, grace_days=EXCLUDED.grace_days,
                   crm_status=EXCLUDED.crm_status, next_followup_date=EXCLUDED.next_followup_date, crm_notes=EXCLUDED.crm_notes,
                   max_students=EXCLUDED.max_students, max_users=EXCLUDED.max_users,
                   storage_limit_mb=EXCLUDED.storage_limit_mb, cloud_backup_enabled=EXCLUDED.cloud_backup_enabled,
                   cloud_backup_provider=EXCLUDED.cloud_backup_provider, cloud_backup_folder=EXCLUDED.cloud_backup_folder, notes=EXCLUDED.notes
                   RETURNING *""",
                (name,d.get('status','Active'),d.get('subscription_start') or date.today().isoformat(),d.get('subscription_end') or None,d.get('plan_name') or 'Custom',d.get('client_code') or None,d.get('custom_domain') or None,d.get('subdomain') or None,d.get('logo_url') or None,d.get('letterhead_text') or None,d.get('grace_days') or 0,d.get('crm_status') or 'Active Client',d.get('next_followup_date') or None,d.get('crm_notes') or None,d.get('max_students') or None,d.get('max_users') or None,d.get('storage_limit_mb') or None,bool(d.get('cloud_backup_enabled')),d.get('cloud_backup_provider') or None,d.get('cloud_backup_folder') or None,d.get('notes')))
    src = q("SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1", one=True)
    src_id = src['id'] if src else row['id']
    tenant_id = row['id']
    for sql in [
        "INSERT INTO academic_sessions (tenant_id,name,start_date,end_date,is_active,created_by) SELECT %s,name,start_date,end_date,is_active,%s FROM academic_sessions WHERE tenant_id=%s ON CONFLICT DO NOTHING",
        "INSERT INTO courses (tenant_id,name,is_active) SELECT %s,name,is_active FROM courses WHERE tenant_id=%s ON CONFLICT DO NOTHING",
        "INSERT INTO subjects (tenant_id,name,course_name,is_active) SELECT %s,name,course_name,is_active FROM subjects WHERE tenant_id=%s ON CONFLICT DO NOTHING",
        "INSERT INTO fee_types (tenant_id,name,category,is_active) SELECT %s,name,category,is_active FROM fee_types WHERE tenant_id=%s ON CONFLICT DO NOTHING",
        "INSERT INTO document_types (tenant_id,name,category,is_active) SELECT %s,name,category,is_active FROM document_types WHERE tenant_id=%s ON CONFLICT DO NOTHING",
        "INSERT INTO student_statuses (tenant_id,name,category,is_active) SELECT %s,name,category,is_active FROM student_statuses WHERE tenant_id=%s ON CONFLICT DO NOTHING"
    ]:
        try: q(sql, (tenant_id,session['user_id'],src_id) if 'created_by' in sql else (tenant_id,src_id), commit=True)
        except Exception: get_db().rollback()
    log_action('Add','Tenant',tenant_id,name)
    if d.get('renewal_amount') or d.get('subscription_end'):
        q("INSERT INTO tenant_renewals (tenant_id,renewed_by,plan_name,amount,pay_mode,payment_status,start_date,end_date,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
          (tenant_id,session['user_id'],d.get('plan_name') or 'Custom',d.get('renewal_amount') or 0,d.get('renewal_mode') or '',d.get('payment_status') or 'Paid',d.get('subscription_start') or date.today().isoformat(),d.get('subscription_end') or None,d.get('notes')), commit=True)
    return jsonify(serialize(row)), 201

@app.route('/api/tenants/<int:tid>', methods=['PUT'])
@login_required
@super_admin_required
def update_tenant(tid):
    if not is_super_admin() and tid != current_tenant_id(): return jsonify({'error':'Tenant access denied'}), 403
    d = request.json or {}
    row = q_ret("""UPDATE tenants SET name=%s,status=%s,subscription_start=%s,subscription_end=%s,plan_name=%s,client_code=%s,custom_domain=%s,subdomain=%s,logo_url=%s,letterhead_text=%s,grace_days=%s,crm_status=%s,next_followup_date=%s,crm_notes=%s,max_students=%s,max_users=%s,storage_limit_mb=%s,cloud_backup_enabled=%s,cloud_backup_provider=%s,cloud_backup_folder=%s,notes=%s
                   WHERE id=%s RETURNING *""",
                ((d.get('name') or '').strip(),d.get('status','Active'),d.get('subscription_start') or None,d.get('subscription_end') or None,d.get('plan_name') or 'Custom',d.get('client_code') or None,d.get('custom_domain') or None,d.get('subdomain') or None,d.get('logo_url') or None,d.get('letterhead_text') or None,d.get('grace_days') or 0,d.get('crm_status') or 'Active Client',d.get('next_followup_date') or None,d.get('crm_notes') or None,d.get('max_students') or None,d.get('max_users') or None,d.get('storage_limit_mb') or None,bool(d.get('cloud_backup_enabled')),d.get('cloud_backup_provider') or None,d.get('cloud_backup_folder') or None,d.get('notes'),tid))
    if not row: return jsonify({'error':'Client not found'}), 404
    if d.get('renewal_amount'):
        q("INSERT INTO tenant_renewals (tenant_id,renewed_by,plan_name,amount,pay_mode,payment_status,start_date,end_date,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
          (tid,session['user_id'],d.get('plan_name') or row.get('plan_name') or 'Custom',d.get('renewal_amount') or 0,d.get('renewal_mode') or '',d.get('payment_status') or 'Paid',d.get('subscription_start') or None,d.get('subscription_end') or None,d.get('renewal_notes') or d.get('notes')), commit=True)
    log_action('Edit','Tenant',tid,row.get('name'))
    return jsonify(serialize(row))

@app.route('/api/tenants/<int:tid>/renewals', methods=['GET'])
@login_required
@super_admin_required
def tenant_renewal_history(tid):
    rows = q("""SELECT tr.*, u.full_name AS renewed_by_name FROM tenant_renewals tr
                LEFT JOIN users u ON u.id=tr.renewed_by
                WHERE tr.tenant_id=%s ORDER BY tr.id DESC""", (tid,))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/tenant-renewals/<int:rid>/invoice')
@login_required
@super_admin_required
def tenant_invoice(rid):
    row = q("""SELECT tr.*, t.name AS tenant_name, t.client_code, t.logo_url, t.letterhead_text, u.full_name AS renewed_by_name
               FROM tenant_renewals tr
               JOIN tenants t ON t.id=tr.tenant_id
               LEFT JOIN users u ON u.id=tr.renewed_by
               WHERE tr.id=%s""", (rid,), one=True)
    if not row: return jsonify({'error':'Invoice not found'}), 404
    logo = f"<img src='{row.get('logo_url')}' style='height:54px;object-fit:contain'>" if row.get('logo_url') else "<div style='font-size:34px'>🎓</div>"
    html = f"""<!doctype html><html><head><meta charset='utf-8'><title>Invoice #{rid}</title>
    <style>body{{font-family:Arial,sans-serif;color:#0f172a;padding:32px}}.box{{max-width:760px;margin:auto;border:1px solid #dbe3ef;border-radius:10px;padding:28px}}.top{{display:flex;justify-content:space-between;gap:20px;align-items:flex-start}}.muted{{color:#64748b;font-size:13px}}table{{width:100%;border-collapse:collapse;margin-top:24px}}td,th{{border-bottom:1px solid #e2e8f0;padding:11px;text-align:left}}.total{{font-size:24px;font-weight:800;text-align:right;margin-top:20px}}@media print{{button{{display:none}}body{{padding:0}}.box{{border:0}}}}</style></head>
    <body><div class='box'><div class='top'><div>{logo}<h2>{row.get('tenant_name')}</h2><div class='muted'>{row.get('letterhead_text') or 'Sky Eduworld Subscription Invoice'}</div><div class='muted'>Client Code: {row.get('client_code') or '-'}</div></div><div><h1>Invoice</h1><div class='muted'>Invoice #: SKY-SUB-{rid}</div><div class='muted'>Date: {str(row.get('created_at'))[:10]}</div></div></div>
    <table><tr><th>Plan</th><td>{row.get('plan_name') or 'Custom'}</td></tr><tr><th>Period</th><td>{row.get('start_date') or '-'} to {row.get('end_date') or '-'}</td></tr><tr><th>Payment Mode</th><td>{row.get('pay_mode') or '-'}</td></tr><tr><th>Received By</th><td>{row.get('renewed_by_name') or '-'}</td></tr><tr><th>Notes</th><td>{row.get('notes') or '-'}</td></tr></table>
    <div class='total'>Amount: ₹{float(row.get('amount') or 0):,.2f}</div><p class='muted'>This is a computer generated invoice.</p><button onclick='window.print()'>Print / Save PDF</button></div></body></html>"""
    return Response(html, mimetype='text/html')

@app.route('/api/tenant-renewals/<int:rid>/send-invoice', methods=['POST'])
@login_required
@super_admin_required
def send_tenant_invoice(rid):
    d = request.json or {}
    channel = d.get('channel') or 'Manual'
    row = q_ret("UPDATE tenant_renewals SET invoice_sent_at=NOW(), invoice_send_channel=%s WHERE id=%s RETURNING *", (channel,rid))
    if not row: return jsonify({'error':'Renewal not found'}), 404
    log_action('Send Invoice','Tenant Renewal',rid,channel)
    return jsonify({'success':True,'message':'Invoice send log saved.'})

@app.route('/api/tenant-renewals/<int:rid>/payment-status', methods=['PUT'])
@login_required
@super_admin_required
def update_tenant_payment_status(rid):
    status = (request.json or {}).get('payment_status') or 'Paid'
    if status not in ('Pending','Paid','Failed'): return jsonify({'error':'Invalid payment status'}), 400
    row = q_ret("UPDATE tenant_renewals SET payment_status=%s WHERE id=%s RETURNING *", (status,rid))
    if not row: return jsonify({'error':'Renewal not found'}), 404
    log_action('Update Payment Status','Tenant Renewal',rid,status)
    return jsonify(serialize(row))

@app.route('/api/tenant-renewals/<int:rid>/payment-link', methods=['POST'])
@login_required
@super_admin_required
def create_tenant_payment_link(rid):
    d = request.json or {}
    row = q("""SELECT tr.*, t.name AS tenant_name, t.client_code
               FROM tenant_renewals tr JOIN tenants t ON t.id=tr.tenant_id
               WHERE tr.id=%s""", (rid,), one=True)
    if not row: return jsonify({'error':'Renewal not found'}), 404
    provider = d.get('provider') or os.environ.get('PAYMENT_PROVIDER') or 'Razorpay/PhonePe'
    base = os.environ.get('PUBLIC_APP_URL', '').rstrip('/') or request.host_url.rstrip('/')
    code = row.get('client_code') or f"T{row.get('tenant_id')}"
    payment_link = f"{base}/pay/subscription/{rid}?client={code}"
    q("UPDATE tenant_renewals SET payment_status='Pending', payment_provider=%s, payment_link=%s WHERE id=%s",
      (provider, payment_link, rid), commit=True)
    log_action('Create Payment Link','Tenant Renewal',rid,provider)
    return jsonify({'success':True,'provider':provider,'payment_link':payment_link,'message':'Payment link is ready.'})

@app.route('/api/cloud-backup/run', methods=['POST'])
@login_required
@super_admin_required
def run_cloud_backup():
    d = request.json or {}
    tenant_id = int(d.get('tenant_id') or current_tenant_id())
    tenant = q("SELECT * FROM tenants WHERE id=%s", (tenant_id,), one=True)
    if not tenant: return jsonify({'error':'Client not found'}), 404
    provider = d.get('provider') or tenant.get('cloud_backup_provider') or 'Google Drive/S3'
    folder = d.get('folder') or tenant.get('cloud_backup_folder') or ''
    fname = f"cloud_backup_request_{tenant_id}_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
    q("INSERT INTO backup_history (tenant_id,downloaded_by,scope,file_name) VALUES (%s,%s,%s,%s)",
      (tenant_id, session['user_id'], f'cloud:{provider}', fname), commit=True)
    log_action('Cloud Backup Requested','Backup',tenant_id,f'{provider} {folder}'.strip())
    return jsonify({'success':True,'message':'Cloud backup request saved. Automatic upload starts once Google Drive/S3 keys are configured.'})

@app.route('/api/tenants/<int:tid>/impersonate', methods=['POST'])
@login_required
@super_admin_required
def impersonate_tenant(tid):
    tenant = q("SELECT * FROM tenants WHERE id=%s", (tid,), one=True)
    if not tenant: return jsonify({'error':'Client not found'}), 404
    user = q("SELECT * FROM users WHERE tenant_id=%s AND role='Admin' AND is_active=TRUE ORDER BY id LIMIT 1", (tid,), one=True)
    if not user:
        user = q("SELECT * FROM users WHERE tenant_id=%s AND is_active=TRUE ORDER BY id LIMIT 1", (tid,), one=True)
    if not user: return jsonify({'error':'This client has no login yet. Create one with + Admin (or Login Details)'}), 404
    blocked = subscription_block(user)
    if blocked: return jsonify({'error':blocked}), 403
    session['owner_user_id'] = session.get('owner_user_id') or session['user_id']
    token = str(uuid.uuid4())
    q("UPDATE users SET session_token=%s, failed_logins=0, last_login=NOW() WHERE id=%s", (token,user['id']), commit=True)
    session['user_id'] = user['id']; session['username'] = user['username']; session['tenant_id'] = user.get('tenant_id')
    session['role'] = user['role']; session['session_token'] = token
    log_action('Support Login','Tenant',tid,tenant.get('name'))
    return jsonify({'success':True,'user':user_payload(user)})

@app.route('/api/impersonation/stop', methods=['POST'])
@login_required
def stop_impersonation():
    owner_id = session.get('owner_user_id')
    if not owner_id: return jsonify({'error':'Support login is not active'}), 400
    owner = q("SELECT * FROM users WHERE id=%s AND is_active=TRUE", (owner_id,), one=True)
    if not owner:
        session.clear()
        return jsonify({'error':'Could not restore the owner session'}), 401
    token = str(uuid.uuid4())
    q("UPDATE users SET session_token=%s WHERE id=%s", (token,owner['id']), commit=True)
    session.pop('owner_user_id', None)
    session['user_id'] = owner['id']; session['username'] = owner['username']; session['tenant_id'] = owner.get('tenant_id')
    session['role'] = owner['role']; session['session_token'] = token
    log_action('Stop Support Login','Tenant',owner.get('tenant_id'))
    return jsonify({'success':True,'user':user_payload(owner)})

@app.route('/api/users', methods=['GET'])
@login_required
@require_perm('can_manage_users')
def get_users():
    requested_tenant = request.args.get('tenant_id')
    if is_super_admin() and requested_tenant:
        try:
            tenant_id = int(requested_tenant)
        except (TypeError, ValueError):
            return jsonify({'error':'Invalid tenant'}), 400
    else:
        tenant_id = current_tenant_id()
    if not is_super_admin() and tenant_id != current_tenant_id():
        return jsonify({'error':'Tenant access denied'}), 403
    rows = q("SELECT u.id,u.tenant_id,t.name AS tenant_name,u.username,u.full_name,u.role,u.is_active,u.last_login,u.created_at,u.email,u.twofa_enabled,COALESCE(u.leads_scope,'assigned') AS leads_scope FROM users u LEFT JOIN tenants t ON t.id=u.tenant_id WHERE u.tenant_id=%s ORDER BY u.id", (tenant_id,))
    result = []
    for r in rows:
        sr = serialize(r); sr['permissions'] = get_user_perms(r['id'])
        univs = q("SELECT u.id,u.name FROM user_universities uu JOIN universities u ON u.id=uu.university_id WHERE uu.user_id=%s", (r['id'],))
        sr['assigned_universities'] = univs
        sr['assigned_university_ids'] = [u['id'] for u in univs]
        result.append(sr)
    return jsonify(result)

@app.route('/api/users', methods=['POST'])
@login_required
@require_perm('can_manage_users')
def add_user():
    d = request.json or {}
    if d.get('role') == 'Super Admin' and not is_super_admin(): return jsonify({'error':'Only Super Admin can create Super Admin'}), 403
    if d.get('role') == 'Admin' and not is_admin(): return jsonify({'error':'Only an Admin can create an Admin account'}), 403
    existing_tenant = q("SELECT id FROM tenants WHERE name=%s", ((d.get('tenant_name') or '').strip(),), one=True) if is_super_admin() and d.get('tenant_name') else None
    if existing_tenant:
        tenant_id = existing_tenant['id']  # adding a user to an existing client must not reset its subscription
    elif is_super_admin() and d.get('tenant_name'):
        tenant = q_ret("INSERT INTO tenants (name,status,subscription_start,subscription_end,plan_name,max_students,max_users,storage_limit_mb,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (name) DO UPDATE SET status=EXCLUDED.status, subscription_end=EXCLUDED.subscription_end, plan_name=EXCLUDED.plan_name, max_students=EXCLUDED.max_students, max_users=EXCLUDED.max_users, storage_limit_mb=EXCLUDED.storage_limit_mb RETURNING id",
                       (d.get('tenant_name').strip(), d.get('tenant_status','Active'), d.get('subscription_start') or date.today().isoformat(), d.get('subscription_end') or None, d.get('plan_name') or 'Custom', d.get('max_students') or None, d.get('max_users') or None, d.get('storage_limit_mb') or None, d.get('tenant_notes')))
        tenant_id = tenant['id']
        src = q("SELECT id FROM tenants WHERE name='Sky Eduworld' LIMIT 1", one=True)
        src_id = src['id'] if src else tenant_id
        q("INSERT INTO academic_sessions (tenant_id,name,start_date,end_date,is_active,created_by) SELECT %s,name,start_date,end_date,is_active,%s FROM academic_sessions WHERE tenant_id=%s ON CONFLICT DO NOTHING", (tenant_id,session['user_id'],src_id), commit=True)
        q("INSERT INTO courses (tenant_id,name,is_active) SELECT %s,name,is_active FROM courses WHERE tenant_id=%s ON CONFLICT DO NOTHING", (tenant_id,src_id), commit=True)
        q("INSERT INTO subjects (tenant_id,name,course_name,is_active) SELECT %s,name,course_name,is_active FROM subjects WHERE tenant_id=%s ON CONFLICT DO NOTHING", (tenant_id,src_id), commit=True)
        q("INSERT INTO fee_types (tenant_id,name,category,is_active) SELECT %s,name,category,is_active FROM fee_types WHERE tenant_id=%s ON CONFLICT DO NOTHING", (tenant_id,src_id), commit=True)
        q("INSERT INTO document_types (tenant_id,name,category,is_active) SELECT %s,name,category,is_active FROM document_types WHERE tenant_id=%s ON CONFLICT DO NOTHING", (tenant_id,src_id), commit=True)
        q("INSERT INTO student_statuses (tenant_id,name,category,is_active) SELECT %s,name,category,is_active FROM student_statuses WHERE tenant_id=%s ON CONFLICT DO NOTHING", (tenant_id,src_id), commit=True)
    else:
        tenant_id = current_tenant_id()
    limit_error = check_tenant_limit(tenant_id, 'users')
    if limit_error: return jsonify({'error':limit_error}), 403
    if sys.modules.get('saas'):
        pe = sys.modules['saas'].password_policy_error(tenant_id, d.get('password',''))
        if pe: return jsonify({'error':pe}), 400
    try:
        new_user = q_ret("INSERT INTO users (tenant_id,username,password,full_name,role) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                         (tenant_id,d.get('username'), hash_pw(d.get('password','')), d.get('full_name'), d.get('role','Staff')))
    except psycopg2.errors.UniqueViolation:
        get_db().rollback(); return jsonify({'error':'Username already exists'}), 409
    uid = new_user['id']; perms = d.get('permissions',{})
    em = (d.get('email') or '').strip().lower()
    if em and re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', em):
        q("UPDATE users SET email=%s WHERE id=%s", (em, uid), commit=True)
    q_ret("""INSERT INTO user_permissions (user_id,
        can_add_student,can_edit_student,can_delete_student,
        can_view_payments,can_add_payment,
        can_view_associates,can_manage_associates,
        can_view_references,can_manage_references,
        can_view_documents,can_upload_document,can_issue_document,can_delete_document,can_manage_masters,
        can_view_student_report,can_view_fee_report,
        can_view_outstanding_report,can_view_assocref_report,can_view_leads_report,
        can_manage_universities,can_view_all_students,
        can_manage_leads,can_view_audit_logs)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
          (uid,
           perms.get('can_add_student',True),perms.get('can_edit_student',True),perms.get('can_delete_student',False),
           perms.get('can_view_payments',True),perms.get('can_add_payment',True),
           perms.get('can_view_associates',False),perms.get('can_manage_associates',False),
           perms.get('can_view_references',False),perms.get('can_manage_references',False),
           perms.get('can_view_documents',True),perms.get('can_upload_document',True),perms.get('can_issue_document',False),perms.get('can_delete_document',False),perms.get('can_manage_masters',False),
           perms.get('can_view_student_report',perms.get('can_view_reports',False)),perms.get('can_view_fee_report',perms.get('can_view_reports',False)),
           perms.get('can_view_outstanding_report',perms.get('can_view_reports',False)),perms.get('can_view_assocref_report',perms.get('can_view_reports',False)),perms.get('can_view_leads_report',perms.get('can_view_reports',False)),
           perms.get('can_manage_universities',False),perms.get('can_view_all_students',False),
           perms.get('can_manage_leads',False),perms.get('can_view_audit_logs',False)))
    q("UPDATE user_permissions SET can_view_accounts=%s, can_manage_accounts=%s, can_view_profit_report=%s, can_manage_users=%s, can_save_partial_student=%s, can_view_fee_types=%s, can_manage_fee_types=%s, can_download_backup=%s WHERE user_id=%s", (perms.get('can_view_accounts',False),perms.get('can_manage_accounts',False),perms.get('can_view_profit_report',False),perms.get('can_manage_users',False),perms.get('can_save_partial_student',False),perms.get('can_view_fee_types',True),perms.get('can_manage_fee_types',False),perms.get('can_download_backup',False),uid), commit=True)
    for univ_id in d.get('assigned_university_ids',[]):
        try: q_ret("INSERT INTO user_universities (user_id,university_id) VALUES (%s,%s) RETURNING id", (uid,univ_id))
        except Exception: get_db().rollback()
    notify_user(uid,'Welcome!',f"Welcome, {d.get('full_name')}!",'success')
    log_action('Add','User',uid,d.get('full_name'))
    return jsonify({'success':True,'id':uid}), 201

@app.route('/api/users/<int:uid>', methods=['PUT'])
@login_required
@require_perm('can_manage_users')
def update_user(uid):
    d = request.json or {}
    if d.get('role') == 'Super Admin' and not is_super_admin(): return jsonify({'error':'Only Super Admin can assign Super Admin role'}), 403
    target = q("SELECT tenant_id,role FROM users WHERE id=%s", (uid,), one=True)
    if not target or not ensure_tenant_access(target.get('tenant_id')): return jsonify({'error':'User access denied'}), 403
    if target.get('role') == 'Super Admin' and not is_super_admin(): return jsonify({'error':'User access denied'}), 403
    if (target.get('role') == 'Admin' or d.get('role') == 'Admin') and not is_admin():
        return jsonify({'error':'Only an Admin can create or change an Admin account'}), 403
    if target.get('role') == 'Admin' and d.get('role') and d.get('role') != 'Admin':
        others = q("SELECT COUNT(*) AS c FROM users WHERE tenant_id=%s AND role='Admin' AND is_active=TRUE AND id<>%s", (target['tenant_id'], uid), one=True)['c']
        if not others: return jsonify({'error':'This is the only active Admin of this account. Make another user Admin first.'}), 400
    if d.get('full_name') or d.get('role'):
        q("UPDATE users SET full_name=%s,role=%s WHERE id=%s", (d.get('full_name'),d.get('role'),uid), commit=True)
    if 'email' in d:
        em = (d.get('email') or '').strip().lower()
        if em and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', em): return jsonify({'error':'Enter a valid email'}), 400
        q("UPDATE users SET email=%s WHERE id=%s", (em or None, uid), commit=True)
    if d.get('new_password'):
        if len(d['new_password']) < 6: return jsonify({'error':'Password must be at least 6 characters'}), 400
        if sys.modules.get('saas'):
            pe = sys.modules['saas'].password_policy_error(target.get('tenant_id'), d['new_password'])
            if pe: return jsonify({'error':pe}), 400
        q("UPDATE users SET password=%s WHERE id=%s", (hash_pw(d['new_password']),uid), commit=True)
    if 'permissions' in d:
        perms = d['permissions']
        pv = (
            perms.get('can_add_student',True),perms.get('can_edit_student',True),perms.get('can_delete_student',False),
            perms.get('can_view_payments',True),perms.get('can_add_payment',True),
            perms.get('can_view_associates',False),perms.get('can_manage_associates',False),
            perms.get('can_view_references',False),perms.get('can_manage_references',False),
            perms.get('can_view_documents',True),perms.get('can_upload_document',True),perms.get('can_issue_document',False),perms.get('can_delete_document',False),perms.get('can_manage_masters',False),
            perms.get('can_view_student_report',perms.get('can_view_reports',False)),perms.get('can_view_fee_report',perms.get('can_view_reports',False)),
            perms.get('can_view_outstanding_report',perms.get('can_view_reports',False)),perms.get('can_view_assocref_report',perms.get('can_view_reports',False)),perms.get('can_view_leads_report',perms.get('can_view_reports',False)),
            perms.get('can_manage_universities',False),perms.get('can_view_all_students',False),
            perms.get('can_manage_leads',False),perms.get('can_view_audit_logs',False))
        if q("SELECT id FROM user_permissions WHERE user_id=%s", (uid,), one=True):
            q("""UPDATE user_permissions SET
                can_add_student=%s,can_edit_student=%s,can_delete_student=%s,
                can_view_payments=%s,can_add_payment=%s,
                can_view_associates=%s,can_manage_associates=%s,
                can_view_references=%s,can_manage_references=%s,
                can_view_documents=%s,can_upload_document=%s,can_issue_document=%s,can_delete_document=%s,can_manage_masters=%s,
                can_view_student_report=%s,can_view_fee_report=%s,
                can_view_outstanding_report=%s,can_view_assocref_report=%s,can_view_leads_report=%s,
                can_manage_universities=%s,can_view_all_students=%s,
                can_manage_leads=%s,can_view_audit_logs=%s
                WHERE user_id=%s""", pv+(uid,), commit=True)
        else:
            q_ret("""INSERT INTO user_permissions (user_id,
                can_add_student,can_edit_student,can_delete_student,
                can_view_payments,can_add_payment,
                can_view_associates,can_manage_associates,
                can_view_references,can_manage_references,
                can_view_documents,can_upload_document,can_issue_document,can_delete_document,can_manage_masters,
                can_view_student_report,can_view_fee_report,
                can_view_outstanding_report,can_view_assocref_report,can_view_leads_report,
                can_manage_universities,can_view_all_students,
                can_manage_leads,can_view_audit_logs)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (uid,)+pv)
        q("UPDATE user_permissions SET can_view_accounts=%s, can_manage_accounts=%s, can_view_profit_report=%s, can_manage_users=%s, can_save_partial_student=%s, can_view_fee_types=%s, can_manage_fee_types=%s, can_download_backup=%s WHERE user_id=%s", (perms.get('can_view_accounts',False),perms.get('can_manage_accounts',False),perms.get('can_view_profit_report',False),perms.get('can_manage_users',False),perms.get('can_save_partial_student',False),perms.get('can_view_fee_types',True),perms.get('can_manage_fee_types',False),perms.get('can_download_backup',False),uid), commit=True)
    if 'assigned_university_ids' in d:
        q("DELETE FROM user_universities WHERE user_id=%s", (uid,), commit=True)
        for univ_id in d['assigned_university_ids']:
            try: q_ret("INSERT INTO user_universities (user_id,university_id) VALUES (%s,%s) RETURNING id", (uid,univ_id))
            except Exception: get_db().rollback()
    return jsonify({'success':True})

@app.route('/api/users/<int:uid>/toggle-active', methods=['POST'])
@login_required
@require_perm('can_manage_users')
def toggle_user_active(uid):
    if uid == session.get('user_id'): return jsonify({'error':'Cannot disable yourself'}), 400
    user = q("SELECT is_active,tenant_id,role FROM users WHERE id=%s", (uid,), one=True)
    if not user: return jsonify({'error':'Not found'}), 404
    if not ensure_tenant_access(user.get('tenant_id')) or (user.get('role') == 'Super Admin' and not is_super_admin()):
        return jsonify({'error':'User access denied'}), 403
    new_state = not user['is_active']
    q("UPDATE users SET is_active=%s WHERE id=%s", (new_state,uid), commit=True)
    if not new_state:
        q("UPDATE users SET session_token=NULL WHERE id=%s", (uid,), commit=True)
        q("UPDATE active_sessions SET is_active=FALSE, revoked_at=NOW(), revoked_by=%s WHERE user_id=%s AND is_active=TRUE", (session['user_id'],uid), commit=True)
    return jsonify({'success':True,'is_active':new_state})

@app.route('/api/users/<int:uid>/force-logout', methods=['POST'])
@login_required
@require_perm('can_manage_users')
def force_logout_user(uid):
    if uid == session.get('user_id'): return jsonify({'error':'Cannot force-logout yourself'}), 400
    target = q("SELECT tenant_id,role FROM users WHERE id=%s", (uid,), one=True)
    if not target: return jsonify({'error':'Not found'}), 404
    if not ensure_tenant_access(target.get('tenant_id')) or (target.get('role') == 'Super Admin' and not is_super_admin()):
        return jsonify({'error':'User access denied'}), 403
    q("UPDATE users SET session_token=NULL WHERE id=%s", (uid,), commit=True)
    q("UPDATE active_sessions SET is_active=FALSE, revoked_at=NOW(), revoked_by=%s WHERE user_id=%s AND is_active=TRUE", (session['user_id'],uid), commit=True)
    log_action('Force Logout','User',uid)
    return jsonify({'success':True})

@app.route('/api/active-sessions')
@login_required
@admin_required
def get_active_sessions():
    uid_filter = request.args.get('user_id')
    sql = """SELECT s.id, s.tenant_id, t.name AS tenant_name, s.user_id, u.full_name AS user_name, u.username,
                    u.role, s.ip_address, s.user_agent, s.created_at, s.last_seen,
                    CASE WHEN s.user_id=%s AND s.session_token=%s THEN TRUE ELSE FALSE END AS is_current
             FROM active_sessions s
             LEFT JOIN users u ON u.id=s.user_id
             LEFT JOIN tenants t ON t.id=s.tenant_id
             WHERE s.is_active=TRUE"""
    params = [session.get('user_id'), session.get('session_token')]
    if not is_super_admin():
        sql += " AND s.tenant_id=%s"; params.append(current_tenant_id())
    if uid_filter:
        sql += " AND s.user_id=%s"; params.append(int(uid_filter))
    sql += " ORDER BY s.last_seen DESC LIMIT 200"
    return jsonify([serialize(r) for r in q(sql, params)])

@app.route('/api/active-sessions/<int:sid>/logout', methods=['POST'])
@login_required
@admin_required
def logout_active_session(sid):
    sess = q("SELECT * FROM active_sessions WHERE id=%s AND is_active=TRUE", (sid,), one=True)
    if not sess: return jsonify({'error':'Session not found'}), 404
    if not is_super_admin() and sess.get('tenant_id') != current_tenant_id():
        return jsonify({'error':'Session access denied'}), 403
    is_current = sess.get('user_id') == session.get('user_id') and sess.get('session_token') == session.get('session_token')
    q("UPDATE active_sessions SET is_active=FALSE, revoked_at=NOW(), revoked_by=%s WHERE id=%s", (session['user_id'],sid), commit=True)
    user = q("SELECT id,session_token FROM users WHERE id=%s", (sess.get('user_id'),), one=True)
    if user and user.get('session_token') == sess.get('session_token'):
        q("UPDATE users SET session_token=NULL WHERE id=%s", (user.get('id'),), commit=True)
    log_action('Logout Session','Auth',sid,f"User #{sess.get('user_id')} from {sess.get('ip_address')}")
    if is_current:
        session.clear()
    return jsonify({'success':True,'logged_out_current':is_current})

def _user_guard(uid, action):
    """Shared checks before an admin changes another user. Returns (target, error_response)."""
    if uid == session.get('user_id'):
        return None, (jsonify({'error': f'You cannot {action} your own account'}), 400)
    target = q("SELECT id,tenant_id,role,username,full_name,is_active FROM users WHERE id=%s", (uid,), one=True)
    if not target: return None, (jsonify({'error':'User not found'}), 404)
    if not ensure_tenant_access(target.get('tenant_id')): return None, (jsonify({'error':'User access denied'}), 403)
    if target.get('role') == 'Super Admin' and not is_super_admin():
        return None, (jsonify({'error':'User access denied'}), 403)
    if target.get('role') in ('Admin', 'Super Admin') and not is_admin():
        return None, (jsonify({'error':'Only an Admin can change an Admin account'}), 403)
    if (target.get('username') or '').lower() == 'admin' and target.get('role') == 'Super Admin':
        return None, (jsonify({'error':'The owner account cannot be changed here'}), 403)
    if target.get('role') == 'Admin' and target.get('is_active') and action in ('disable', 'delete'):
        others = q("SELECT COUNT(*) AS c FROM users WHERE tenant_id=%s AND role='Admin' AND is_active=TRUE AND id<>%s", (target['tenant_id'], uid), one=True)['c']
        if not others:
            return None, (jsonify({'error':'This is the only active Admin of this account. Make another user Admin first.'}), 400)
    return target, None


def _end_user_sessions(uid):
    q("UPDATE users SET session_token=NULL WHERE id=%s", (uid,), commit=True)
    try:
        q("UPDATE active_sessions SET is_active=FALSE, revoked_at=NOW(), revoked_by=%s WHERE user_id=%s AND is_active=TRUE", (session['user_id'],uid), commit=True)
    except Exception:
        get_db().rollback()


@app.route('/api/users/<int:uid>/status', methods=['POST'])
@login_required
@require_perm('can_manage_users')
def set_user_status(uid):
    active = bool((request.json or {}).get('active'))
    target, err = _user_guard(uid, 'enable' if active else 'disable')
    if err: return err
    if active:
        lim = check_tenant_limit(target['tenant_id'], 'users') if not target.get('is_active') else None
        if lim: return jsonify({'error': lim}), 403
    q("UPDATE users SET is_active=%s, failed_logins=0 WHERE id=%s", (active, uid), commit=True)
    if not active: _end_user_sessions(uid)
    log_action('Enable' if active else 'Disable', 'User', uid, target['username'])
    return jsonify({'success': True, 'is_active': active})


@app.route('/api/users/<int:uid>', methods=['DELETE'])
@login_required
@require_perm('can_manage_users')
def delete_user(uid):
    """Permanently remove a user. Students, fees and other records they entered stay; only the link to the user is cleared."""
    target, err = _user_guard(uid, 'delete')
    if err: return err
    _end_user_sessions(uid)
    fks = q("""SELECT cl.relname AS child, att.attname AS col, att.attnotnull AS notnull, c.confdeltype AS ondel FROM pg_constraint c
               JOIN pg_class cl ON cl.oid=c.conrelid JOIN pg_class pl ON pl.oid=c.confrelid
               JOIN pg_attribute att ON att.attrelid=c.conrelid AND att.attnum=c.conkey[1]
               WHERE c.contype='f' AND pl.relname='users'""")
    conn = get_db(); cur = conn.cursor()
    try:
        for fk in fks:
            if fk['ondel'] == 'c':
                continue  # permissions, university access: removed together with the user
            if fk['child'] in ('notifications', 'active_sessions') or fk['notnull']:
                cur.execute(f'DELETE FROM "{fk["child"]}" WHERE "{fk["col"]}"=%s', (uid,))
            else:
                cur.execute(f'UPDATE "{fk["child"]}" SET "{fk["col"]}"=NULL WHERE "{fk["col"]}"=%s', (uid,))
        cur.execute("DELETE FROM users WHERE id=%s", (uid,))
        conn.commit()
    except Exception as ex:
        conn.rollback()
        return jsonify({'error': 'Could not delete the user. Disable the account instead. (' + str(ex).split(chr(10))[0][:120] + ')'}), 500
    log_action('Delete','User',uid, f"{target['username']} ({target.get('full_name') or ''})")
    return jsonify({'success':True,'deleted':True})

@app.route('/api/settings/company', methods=['GET', 'PUT'])
@login_required
def company_settings():
    tid = current_tenant_id()
    if request.method == 'PUT':
        if not is_admin(): return jsonify({'error':'Only an Admin can change company settings'}), 403
        d = request.json or {}
        prefix = re.sub(r'[^A-Za-z0-9\-]', '', str(d.get('receipt_prefix') or ''))[:10].upper() or None
        old = q("SELECT receipt_prefix, logo_url, letterhead_text, monthly_target FROM tenants WHERE id=%s", (tid,), one=True) or {}
        logo = (d.get('logo_url') or '').strip() or None
        if logo and not re.match(r'^https?://', logo): return jsonify({'error':'Logo URL must start with http:// or https://'}), 400
        q("UPDATE tenants SET receipt_prefix=%s, logo_url=%s, letterhead_text=%s, monthly_target=%s WHERE id=%s",
          (prefix, logo, (d.get('letterhead_text') or '').strip() or None, parse_amount(d.get('monthly_target')) or None, tid), commit=True)
        new = q("SELECT receipt_prefix, logo_url, letterhead_text, monthly_target FROM tenants WHERE id=%s", (tid,), one=True)
        log_action('Edit', 'Company Settings', tid, None, diff_rows(old, new))
    r = q("SELECT name, receipt_prefix, logo_url, letterhead_text, monthly_target FROM tenants WHERE id=%s", (tid,), one=True) or {}
    out = serialize(r); out['receipt_prefix_effective'] = (r.get('receipt_prefix') or os.environ.get('RECEIPT_PREFIX', 'SKY'))
    return jsonify(out)

# ============================================================ reports: collection + pending commission
@app.route('/api/reports/collection')
@login_required
@require_perm('can_view_fee_report')
def report_collection():
    """Fee collection by PAYMENT date. group = none (every receipt) | day | month | mode | staff | fee_type | university | course"""
    uid = session['user_id']; fs, fp = student_filter(uid, 's')
    f, t = parse_date_value(request.args.get('from')), parse_date_value(request.args.get('to'))
    group = request.args.get('group', 'none')
    cond, params = "", []
    if f: cond += " AND COALESCE(fp.pay_date,fp.created_at::date) >= %s"; params.append(f)
    if t: cond += " AND COALESCE(fp.pay_date,fp.created_at::date) <= %s"; params.append(t)
    base = f"FROM fee_payments fp JOIN students s ON s.id=fp.student_id LEFT JOIN users u ON u.id=fp.recorded_by WHERE COALESCE(fp.cheque_status,'')<>'Bounced' {cond} {fs}"
    if group == 'none':
        rows = q(f"""SELECT COALESCE(fp.pay_date,fp.created_at::date) AS pay_date, fp.receipt_no, s.student_code, s.name AS student, s.course, s.university,
                           fp.fee_type, COALESCE(NULLIF(fp.pay_mode,''),'Cash') AS pay_mode, fp.ref_no, fp.amount, u.full_name AS received_by
                    {base} ORDER BY 1 DESC, fp.id DESC LIMIT 10000""", params + list(fp))
        return jsonify([serialize(r) for r in rows])
    expr = {'day': "COALESCE(fp.pay_date,fp.created_at::date)::text", 'month': "TO_CHAR(COALESCE(fp.pay_date,fp.created_at::date),'YYYY-MM')",
            'mode': "COALESCE(NULLIF(fp.pay_mode,''),'Cash')", 'staff': "COALESCE(u.full_name,'—')", 'fee_type': "COALESCE(fp.fee_type,'—')",
            'university': "COALESCE(s.university,'—')", 'course': "COALESCE(s.course,'—')"}.get(group)
    if not expr: return jsonify({'error':'Invalid group'}), 400
    rows = q(f"SELECT {expr} AS bucket, COUNT(*)::int AS receipts, COALESCE(SUM(fp.amount),0) AS amount {base} GROUP BY 1 ORDER BY {'1' if group in ('day','month') else '3 DESC'}", params + list(fp))
    return jsonify([serialize(r) for r in rows])

@app.route('/api/reports/pending-commission')
@login_required
@require_perm('can_view_assocref_report')
def report_pending_commission():
    tid = current_tenant_id(); out = []
    for kind, table in (('Associate', 'associates'), ('Reference', 'references_')):
        for r in q(f"""SELECT name, phone, email, COUNT(*)::int AS students, COALESCE(SUM(amount),0) AS decided, COALESCE(SUM(paid_amount),0) AS paid
                        FROM {table} WHERE tenant_id=%s AND parent_id IS NULL GROUP BY name, phone, email
                        HAVING COALESCE(SUM(amount),0) > COALESCE(SUM(paid_amount),0) ORDER BY (COALESCE(SUM(amount),0)-COALESCE(SUM(paid_amount),0)) DESC""", (tid,)):
            sr = serialize(r); sr['kind'] = kind; sr['pending'] = sr['decided'] - sr['paid']; out.append(sr)
    return jsonify(out)

@app.route('/api/change-password', methods=['POST'])
@login_required
def change_password():
    d = request.json or {}; user = q("SELECT * FROM users WHERE id=%s", (session['user_id'],), one=True)
    if not user: return jsonify({'error':'Account not found'}), 404
    if not verify_pw(user.get('password'), d.get('old_password','')): return jsonify({'error':'Current password is wrong'}), 400
    new_pw = d.get('new_password','')
    if len(new_pw) < 6: return jsonify({'error':'Password must be at least 6 characters'}), 400
    if sys.modules.get('saas'):
        pe = sys.modules['saas'].password_policy_error(user.get('tenant_id'), new_pw)
        if pe: return jsonify({'error':pe}), 400

    # Rotate the session token on password change so every OTHER device/browser
    # this account is currently logged in on gets signed out immediately. Only
    # the session making this request (this browser) is kept alive, with a
    # freshly issued token, so the user isn't logged out of their own change.
    new_token = str(uuid.uuid4())
    q("UPDATE users SET password=%s, session_token=%s WHERE id=%s", (hash_pw(new_pw), new_token, user['id']), commit=True)
    q("UPDATE active_sessions SET is_active=FALSE, revoked_at=NOW(), revoked_by=%s WHERE user_id=%s AND is_active=TRUE",
      (user['id'], user['id']), commit=True)
    record_active_session(user, new_token)
    session['session_token'] = new_token

    who = f"{user.get('full_name') or user.get('username')} ({user.get('role')})"
    log_action('Change Password', 'Auth', user['id'], f"{who} changed their own password - all other active sessions for this account were logged out")
    return jsonify({
        'success': True,
        'account': user.get('username'),
        'full_name': user.get('full_name'),
        'role': user.get('role'),
        'message': f"Password updated for {who}. You have been logged out on every other device/browser where this account was signed in."
    })

# AUDIT LOGS
@app.route('/api/audit-logs')
@login_required
@require_perm('can_view_audit_logs')
def get_audit_logs():
    uid_filter = request.args.get('user_id'); module = request.args.get('module','')
    limit = int(request.args.get('limit',100))
    sql = "SELECT al.*, u.full_name AS user_name, t.name AS tenant_name FROM activity_logs al LEFT JOIN users u ON u.id=al.user_id LEFT JOIN tenants t ON t.id=COALESCE(al.tenant_id,u.tenant_id) WHERE TRUE"
    params = []
    if not is_super_admin():
        sql += " AND COALESCE(al.tenant_id,u.tenant_id)=%s"; params.append(current_tenant_id())
    if uid_filter: sql += " AND al.user_id=%s"; params.append(int(uid_filter))
    if module: sql += " AND al.module_name=%s"; params.append(module)
    f, t = parse_date_value(request.args.get('from')), parse_date_value(request.args.get('to'))
    if f: sql += " AND al.created_at::date >= %s"; params.append(f)
    if t: sql += " AND al.created_at::date <= %s"; params.append(t)
    limit = max(1, min(limit, 2000))
    out = []
    for r in q(f"{sql} ORDER BY al.created_at DESC LIMIT {limit}", params):
        sr = serialize(r)
        try: sr['changes'] = json.loads(r['changes']) if r.get('changes') else None
        except Exception: sr['changes'] = None
        out.append(sr)
    return jsonify(out)

@app.route('/api/audit/export')
@login_required
@require_perm('can_view_audit_logs')
def export_audit_logs():
    tenant_id = request.args.get('tenant_id')
    params = []
    sql = """SELECT al.created_at, COALESCE(u.full_name,'System') AS user_name, COALESCE(u.username,'') AS username,
                    COALESCE(t.name,'') AS tenant_name, al.action_type, al.module_name, al.record_id,
                    al.detail, al.ip_address
             FROM activity_logs al
             LEFT JOIN users u ON u.id=al.user_id
             LEFT JOIN tenants t ON t.id=u.tenant_id
             WHERE TRUE"""
    if is_super_admin() and tenant_id:
        sql += " AND u.tenant_id=%s"; params.append(int(tenant_id))
    elif not is_super_admin():
        sql += " AND u.tenant_id=%s"; params.append(current_tenant_id())
    sql += " ORDER BY al.created_at DESC LIMIT 5000"
    rows = q(sql, params)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['Date','Tenant','User','Username','Action','Module','Record ID','Detail','IP'])
    for r in rows:
        w.writerow([r.get('created_at'), r.get('tenant_name'), r.get('user_name'), r.get('username'), r.get('action_type'), r.get('module_name'), r.get('record_id'), r.get('detail'), r.get('ip_address')])
    return Response(out.getvalue(), mimetype='text/csv', headers={'Content-Disposition':'attachment; filename=tenant_audit_logs.csv'})

@app.route('/api/login-history')
@login_required
@admin_required
def get_login_history():
    uid_filter = request.args.get('user_id')
    sql = "SELECT lh.*, u.full_name AS user_name, t.name AS tenant_name FROM login_history lh LEFT JOIN users u ON u.id=lh.user_id LEFT JOIN tenants t ON t.id=COALESCE(lh.tenant_id,u.tenant_id) WHERE TRUE"
    params = []
    if not is_super_admin():
        sql += " AND COALESCE(lh.tenant_id,u.tenant_id)=%s"; params.append(current_tenant_id())
    if uid_filter: sql += " AND lh.user_id=%s"; params.append(int(uid_filter))
    return jsonify([serialize(r) for r in q(sql+' ORDER BY lh.created_at DESC LIMIT 100', params)])

@app.route('/api/activity-history')
@login_required
@admin_required
def get_activity_history():
    uid_filter = request.args.get('user_id')
    module = request.args.get('module','')
    limit = min(int(request.args.get('limit',200)), 500)
    login_sql = """SELECT lh.created_at, COALESCE(lh.tenant_id,u.tenant_id) AS tenant_id, COALESCE(t.name,'') AS tenant_name,
                          lh.user_id, COALESCE(u.full_name,lh.username,'Unknown') AS user_name, COALESCE(u.username,lh.username,'') AS username,
                          CASE WHEN lh.status='Success' THEN 'Login' ELSE 'Login Failed' END AS action_type,
                          'Auth' AS module_name, NULL::INTEGER AS record_id, lh.status AS detail, lh.ip_address
                   FROM login_history lh
                   LEFT JOIN users u ON u.id=lh.user_id
                   LEFT JOIN tenants t ON t.id=COALESCE(lh.tenant_id,u.tenant_id)
                   WHERE TRUE"""
    audit_sql = """SELECT al.created_at, COALESCE(al.tenant_id,u.tenant_id) AS tenant_id, COALESCE(t.name,'') AS tenant_name,
                          al.user_id, COALESCE(u.full_name,'System') AS user_name, COALESCE(u.username,'') AS username,
                          al.action_type, al.module_name, al.record_id, al.detail, al.ip_address
                   FROM activity_logs al
                   LEFT JOIN users u ON u.id=al.user_id
                   LEFT JOIN tenants t ON t.id=COALESCE(al.tenant_id,u.tenant_id)
                   WHERE TRUE"""
    login_params = []
    audit_params = []
    if not is_super_admin():
        login_sql += " AND COALESCE(lh.tenant_id,u.tenant_id)=%s"; login_params.append(current_tenant_id())
        audit_sql += " AND COALESCE(al.tenant_id,u.tenant_id)=%s"; audit_params.append(current_tenant_id())
    if uid_filter:
        login_sql += " AND lh.user_id=%s"; login_params.append(int(uid_filter))
        audit_sql += " AND al.user_id=%s"; audit_params.append(int(uid_filter))
    if module:
        audit_sql += " AND al.module_name=%s"; audit_params.append(module)
    sql = f"SELECT * FROM ({login_sql} UNION ALL {audit_sql}) x ORDER BY created_at DESC LIMIT {limit}"
    return jsonify([serialize(r) for r in q(sql, login_params + audit_params)])

@app.route('/enquiry/<code>')
def public_enquiry_page(code):
    tenant = q("SELECT * FROM tenants WHERE lower(client_code)=lower(%s) OR lower(subdomain)=lower(%s)", (code,code), one=True)
    if not tenant: return Response("Admission form not found", status=404)
    logo = f"<img src='{tenant.get('logo_url')}' alt='' style='height:58px;object-fit:contain'>" if tenant.get('logo_url') else "<div class='logo'>🎓</div>"
    html = f"""<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{tenant.get('name')} Admission Enquiry</title>
    <style>body{{margin:0;font-family:Arial,sans-serif;background:#0f172a;color:#0f172a}}.wrap{{min-height:100vh;display:grid;place-items:center;padding:24px;background:linear-gradient(135deg,#0f172a,#1d4ed8)}}.card{{width:min(720px,100%);background:#fff;border-radius:18px;box-shadow:0 24px 80px rgba(0,0,0,.28);overflow:hidden}}.hero{{padding:30px;background:#f8fafc;border-bottom:1px solid #e2e8f0;display:flex;gap:16px;align-items:center}}.logo{{width:58px;height:58px;border-radius:16px;background:#2563eb;color:#fff;display:grid;place-items:center;font-size:28px}}h1{{margin:0;font-size:28px}}p{{margin:6px 0 0;color:#64748b}}form{{padding:24px;display:grid;grid-template-columns:1fr 1fr;gap:14px}}label{{font-size:13px;font-weight:700;color:#334155}}input,select,textarea{{width:100%;box-sizing:border-box;margin-top:6px;border:1px solid #cbd5e1;border-radius:10px;padding:12px;font-size:15px}}textarea{{min-height:88px}}.full{{grid-column:1/-1}}button{{grid-column:1/-1;border:0;border-radius:12px;background:#2563eb;color:#fff;font-weight:800;font-size:16px;padding:14px;cursor:pointer}}#msg{{grid-column:1/-1;font-weight:700}}@media(max-width:640px){{form{{grid-template-columns:1fr}}}}</style></head>
    <body><div class='wrap'><div class='card'><div class='hero'>{logo}<div><h1>{tenant.get('name')}</h1><p>{tenant.get('letterhead_text') or 'Admission enquiry form'}</p></div></div>
    <form id='f'><div><label>Name *<input name='name' required></label></div><div><label>Mobile *<input name='mobile' required></label></div><div><label>Email<input name='email'></label></div><div><label>Course Interest<input name='course'></label></div><div class='full'><label>University Interest<input name='university'></label></div><div class='full'><label>Message<textarea name='remarks'></textarea></label></div><div id='msg'></div><button>Submit Enquiry</button></form></div></div>
    <script>document.getElementById('f').onsubmit=async function(e){{e.preventDefault();var msg=document.getElementById('msg');msg.textContent='Submitting...';var body=Object.fromEntries(new FormData(this).entries());var r=await fetch('/api/public/enquiry/{code}',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});var d=await r.json();msg.style.color=r.ok?'#059669':'#dc2626';msg.textContent=d.message||d.error||'Done';if(r.ok)this.reset();}};</script></body></html>"""
    return Response(html, mimetype='text/html')

@app.route('/api/public/enquiry/<code>', methods=['POST'])
def public_enquiry_submit(code):
    tenant = q("SELECT * FROM tenants WHERE lower(client_code)=lower(%s) OR lower(subdomain)=lower(%s)", (code,code), one=True)
    if not tenant: return jsonify({'error':'Admission form not found'}), 404
    if (tenant.get('status') or 'Active') not in ('Active','Read Only','Readonly'):
        return jsonify({'error':'Admission form currently inactive'}), 403
    d = request.json or {}
    name = (d.get('name') or '').strip()
    mobile = (d.get('mobile') or '').strip()
    if not name or not mobile: return jsonify({'error':'Name and mobile required'}), 400
    row = q_ret("""INSERT INTO leads (tenant_id,name,mobile,email,course,university,source,status,remarks)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (tenant['id'],name,mobile,d.get('email'),d.get('course'),d.get('university'),'Public Form','New',d.get('remarks')))
    return jsonify({'success':True,'message':'Thank you. Admission team aapse contact karegi.','lead_id':row['id']}), 201

@app.route('/pay/subscription/<int:rid>')
def subscription_payment_placeholder(rid):
    row = q("""SELECT tr.*, t.name AS tenant_name FROM tenant_renewals tr JOIN tenants t ON t.id=tr.tenant_id WHERE tr.id=%s""", (rid,), one=True)
    if not row: return Response("Payment request not found", status=404)
    html = f"""<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Subscription Payment</title>
    <style>body{{font-family:Arial,sans-serif;background:#0f172a;color:#0f172a;display:grid;place-items:center;min-height:100vh;margin:0}}.card{{background:#fff;border-radius:16px;padding:28px;max-width:460px;box-shadow:0 20px 60px rgba(0,0,0,.3)}}h1{{margin-top:0}}.amt{{font-size:34px;font-weight:900;color:#2563eb;margin:14px 0}}.note{{color:#64748b;line-height:1.5}}</style></head>
    <body><div class='card'><h1>{row.get('tenant_name')}</h1><div class='note'>Subscription payment request</div><div class='amt'>₹{float(row.get('amount') or 0):,.2f}</div><p class='note'>Online payment gateway is not configured.</p></div></body></html>"""
    return Response(html, mimetype='text/html')

# BALANCE
@app.route('/api/balance/overview')
@login_required
def balance_overview():
    uid = session['user_id']; fs, fp = student_filter(uid)
    stats = q(f"SELECT COALESCE(SUM(total_fee),0) AS total_fee, COALESCE(SUM(paid),0) AS total_paid, COALESCE(SUM(total_fee-paid),0) AS outstanding, COALESCE(SUM(univ_fee),0) AS univ_fee_total, COUNT(*) AS student_count FROM students WHERE TRUE {fs}", fp, one=True)
    result = {k:float(v) if hasattr(v,'__float__') else v for k,v in stats.items()}
    daily = q(f"SELECT DATE(fp.created_at) AS day, COALESCE(SUM(fp.amount),0) AS amount FROM fee_payments fp JOIN students s ON s.id=fp.student_id WHERE fp.created_at >= CURRENT_DATE-7 {fs} GROUP BY DATE(fp.created_at) ORDER BY day", fp)
    result['daily_collections'] = [{'day':str(r['day']),'amount':float(r['amount'])} for r in daily]
    if is_super_admin():
        per_user = q("SELECT u.id, u.full_name, COALESCE(SUM(s.total_fee),0) AS total_fee, COALESCE(SUM(s.paid),0) AS total_paid, COALESCE(SUM(s.total_fee-s.paid),0) AS outstanding, COUNT(s.id) AS student_count FROM users u LEFT JOIN students s ON s.created_by=u.id AND s.tenant_id=u.tenant_id WHERE u.role != 'Super Admin' AND u.tenant_id=%s GROUP BY u.id,u.full_name ORDER BY total_paid DESC", (current_tenant_id(),))
        result['per_user'] = [{'id':r['id'],'full_name':r['full_name'],'total_fee':float(r['total_fee']),'total_paid':float(r['total_paid']),'outstanding':float(r['outstanding']),'student_count':r['student_count']} for r in per_user]
    return jsonify(result)

# REPORTS
def csv_response(rows, headers, filename):
    buf = io.StringIO(); w = csv.writer(buf); w.writerow(headers); w.writerows(rows)
    return Response('﻿'+buf.getvalue(), mimetype='text/csv; charset=utf-8-sig',
                    headers={'Content-Disposition':f'attachment; filename={filename}'})

@app.route('/api/reports/students')
@login_required
@require_perm('can_view_student_report')
def report_students():
    uid = session['user_id']; fs, fp = student_filter(uid)
    data = q(f"SELECT * FROM students WHERE TRUE {fs} ORDER BY name", fp)
    rows = [[s['id'],s['name'],s['father'],s['mobile'],s['course'],s['university'],s['batch'],s['enroll_no'],s['adm_date'],float(s['total_fee']),float(s['paid']),float(s['total_fee'])-float(s['paid']),s['status']] for s in data]
    return csv_response(rows,['ID','Name','Father','Mobile','Course','University','Batch','Enrollment','Adm Date','Total Fee','Paid','Balance','Status'],f'Students_{datetime.now().strftime("%Y%m%d")}.csv')

@app.route('/api/reports/fees')
@login_required
@require_perm('can_view_fee_report')
def report_fees():
    uid = session['user_id']; fs, fp = student_filter(uid)
    data = q(f"SELECT * FROM students WHERE TRUE {fs} ORDER BY name", fp)
    rows = [[s['name'],s['university'],s['course'],float(s['total_fee']),float(s['paid']),float(s['total_fee'])-float(s['paid']),'Cleared' if float(s['total_fee'])==float(s['paid']) else 'Pending'] for s in data]
    return csv_response(rows,['Student','University','Course','Total Fee','Paid','Balance','Status'],f'Fees_{datetime.now().strftime("%Y%m%d")}.csv')

@app.route('/api/reports/outstanding')
@login_required
@require_perm('can_view_outstanding_report')
def report_outstanding():
    uid = session['user_id']; fs, fp = student_filter(uid)
    data = q(f"SELECT * FROM students WHERE paid < total_fee {fs} ORDER BY (total_fee-paid) DESC", fp)
    rows = [[s['name'],s['mobile'],s['university'],s['course'],float(s['total_fee']),float(s['paid']),float(s['total_fee'])-float(s['paid'])] for s in data]
    return csv_response(rows,['Student','Mobile','University','Course','Total Fee','Paid','Outstanding'],f'Outstanding_{datetime.now().strftime("%Y%m%d")}.csv')

@app.route('/api/reports/assoc-ref')
@login_required
@require_perm('can_view_assocref_report')
def report_assoc_ref():
    uid = session['user_id']
    assocs = q("SELECT * FROM associates WHERE tenant_id=%s ORDER BY pay_date DESC", (current_tenant_id(),))
    refs = q("SELECT * FROM references_ WHERE tenant_id=%s ORDER BY pay_date DESC", (current_tenant_id(),))
    rows = [['Associate',a['name'],a['phone'],a['student'],a['work_done'],float(a['amount']),a['pay_date'],a['pay_mode'],a['utr'],a['notes']] for a in assocs]
    rows += [['Reference',r['name'],r['phone'],r['student'],'Referral',float(r['amount']),r['pay_date'],r['pay_mode'],r['utr'],r['notes']] for r in refs]
    return csv_response(rows,['Type','Name','Phone','Student','Work','Amount','Date','Mode','UTR','Notes'],f'AssocRef_{datetime.now().strftime("%Y%m%d")}.csv')

@app.route('/api/reports/leads')
@login_required
@require_perm('can_view_leads_report')
def report_leads():
    uid = session['user_id']
    data = q("SELECT * FROM leads WHERE tenant_id=%s ORDER BY created_at DESC", (current_tenant_id(),))
    rows = [[r['name'],r['mobile'],r['course'],r['university'],r['source'],r['status'],str(r['created_at'])[:10]] for r in data]
    return csv_response(rows,['Name','Mobile','Course','University','Source','Status','Date'],f'Leads_{datetime.now().strftime("%Y%m%d")}.csv')

# ACCOUNTING / PROFIT
# ----------------------------------------------------------------------------
# ACCOUNTS (Phase 2): date ranges, cash/bank split, day book, P&L
# ----------------------------------------------------------------------------
def _range_args():
    """from/to (YYYY-MM-DD) from the query string; None means open-ended."""
    f = parse_date_value(request.args.get('from')) or None
    t = parse_date_value(request.args.get('to')) or None
    return f, t

def _is_cash_sql(col):
    return f"(COALESCE(NULLIF(TRIM({col}),''),'Cash') ILIKE '%%cash%%')"

def money_movements_sql():
    """One row per money movement of the current tenant: (d, kind, direction,
    particulars, ref, mode, amount, created_by_name). direction is 'in' or 'out'.
    Associate/Reference payouts: part payments when they exist, otherwise the
    paid_amount stored on the main record."""
    return """
    SELECT COALESCE(fp.pay_date, fp.created_at::date) AS d, 'Student Fee' AS kind, 'in' AS direction,
           COALESCE(s.name,'') || ' - ' || COALESCE(fp.fee_type,'Fee')
             || CASE WHEN COALESCE(fp.kept_commission,0)>0 THEN ' (via provider, commission kept ' || TRIM(TO_CHAR(fp.kept_commission,'FM99999999.00')) || ')' WHEN fp.collected_by_party_id IS NOT NULL THEN ' (via provider)' ELSE '' END AS particulars,
           COALESCE(NULLIF(fp.receipt_no,''), fp.ref_no) AS ref, fp.pay_mode AS mode, fp.amount - COALESCE(fp.kept_commission,0) AS amount, fp.id AS rid,
           fp.student_id AS link_id, COALESCE(s.name,'') AS link_name, 'fp' AS src, NULL::integer AS bulk_id, (s.id IS NULL) AS orphan
      FROM fee_payments fp LEFT JOIN students s ON s.id=fp.student_id WHERE fp.tenant_id=%(tid)s AND COALESCE(fp.cheque_status,'')<>'Bounced'
       AND NOT COALESCE(fp.direct_to_university,FALSE) AND fp.amount - COALESCE(fp.kept_commission,0) > 0
    UNION ALL
    SELECT COALESCE(e.expense_date, e.created_at::date), 'Expense', 'out',
           COALESCE(e.category,'Expense') || ' - ' || COALESCE(e.paid_to,''), NULL, e.pay_mode, e.amount, e.id, e.id, COALESCE(e.paid_to,''), 'exp', NULL, FALSE
      FROM expenses e WHERE e.tenant_id=%(tid)s
    UNION ALL
    SELECT COALESCE(pe.pay_date, pe.created_at::date), 'University', 'out',
           COALESCE(up.university,'University') || ' - ' || COALESCE(up.student,'') || ' (' || COALESCE(up.fee_type,'') || ')'
             || CASE WHEN pe.party_payment_id IS NOT NULL THEN ' · Bulk #' || pe.party_payment_id ELSE '' END,
           pe.ref_no, pe.pay_mode, pe.amount, pe.id, pe.payable_id, COALESCE(up.student,''), 'upe', pe.party_payment_id, FALSE
      FROM university_payment_entries pe JOIN university_payables up ON up.id=pe.payable_id WHERE pe.tenant_id=%(tid)s AND pe.fee_payment_id IS NULL
    UNION ALL
    SELECT COALESCE(a.pay_date, a.created_at::date), 'Mediator', 'out',
           COALESCE(a.name,'') || ' - ' || COALESCE(a.student,'') || CASE WHEN a.party_payment_id IS NOT NULL THEN ' · Bulk #' || a.party_payment_id ELSE '' END,
           a.utr, a.pay_mode, a.paid_amount, a.id, COALESCE(a.parent_id, a.id), COALESCE(a.student,''), 'assoc', a.party_payment_id,
           (a.parent_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM associates pa WHERE pa.id=a.parent_id AND pa.parent_id IS NULL))
      FROM associates a WHERE a.tenant_id=%(tid)s AND COALESCE(a.paid_amount,0)>0 AND COALESCE(a.pay_mode,'')<>'Adjusted'
       AND (a.parent_id IS NOT NULL OR NOT EXISTS (SELECT 1 FROM associates c WHERE c.parent_id=a.id))
    UNION ALL
    SELECT COALESCE(r.pay_date, r.created_at::date), 'Provider', 'out',
           COALESCE(r.name,'') || ' - ' || COALESCE(r.student,'') || CASE WHEN r.party_payment_id IS NOT NULL THEN ' · Bulk #' || r.party_payment_id ELSE '' END,
           r.utr, r.pay_mode, r.paid_amount, r.id, COALESCE(r.parent_id, r.id), COALESCE(r.student,''), 'ref', r.party_payment_id,
           (r.parent_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM references_ pr WHERE pr.id=r.parent_id AND pr.parent_id IS NULL))
      FROM references_ r WHERE r.tenant_id=%(tid)s AND COALESCE(r.paid_amount,0)>0 AND COALESCE(r.pay_mode,'')<>'Adjusted'
       AND (r.parent_id IS NOT NULL OR NOT EXISTS (SELECT 1 FROM references_ c WHERE c.parent_id=r.id))
    UNION ALL
    SELECT pp.pay_date, CASE WHEN p.kind='Provider' THEN 'Provider' WHEN p.kind='Mediator' THEN 'Mediator' ELSE 'University' END, 'out',
           'Advance - ' || COALESCE(p.name, pp.university, '') || ' · Bulk #' || pp.id,
           pp.ref_no, pp.pay_mode,
           pp.amount - COALESCE((SELECT SUM(paid_amount) FROM associates x WHERE x.party_payment_id=pp.id),0)
                     - COALESCE((SELECT SUM(paid_amount) FROM references_ x WHERE x.party_payment_id=pp.id),0)
                     - COALESCE((SELECT SUM(amount) FROM university_payment_entries x WHERE x.party_payment_id=pp.id),0),
           pp.id, pp.party_id, COALESCE(p.name, pp.university, ''), 'pp', pp.id, FALSE
      FROM party_payments pp LEFT JOIN parties p ON p.id=pp.party_id WHERE pp.tenant_id=%(tid)s
       AND pp.amount - COALESCE((SELECT SUM(paid_amount) FROM associates x WHERE x.party_payment_id=pp.id),0)
                     - COALESCE((SELECT SUM(paid_amount) FROM references_ x WHERE x.party_payment_id=pp.id),0)
                     - COALESCE((SELECT SUM(amount) FROM university_payment_entries x WHERE x.party_payment_id=pp.id),0) > 0.001
    """

def _period_flows(tid, f, t):
    where, params = [], {'tid': tid}
    if f: where.append("m.d >= %(f)s"); params['f'] = f
    if t: where.append("m.d <= %(t)s"); params['t'] = t
    w = (" WHERE " + " AND ".join(where)) if where else ""
    rows = q(f"""SELECT m.kind, m.direction, {_is_cash_sql('m.mode')} AS is_cash, COALESCE(SUM(m.amount),0) AS total, COUNT(*)::int AS cnt
                 FROM ({money_movements_sql()}) m {w} GROUP BY m.kind, m.direction, is_cash""", params)
    out = {'received': 0.0, 'expenses': 0.0, 'university_paid': 0.0, 'associate_paid': 0.0, 'reference_paid': 0.0,
           'cash_in': 0.0, 'bank_in': 0.0, 'cash_out': 0.0, 'bank_out': 0.0, 'receipts_count': 0}
    key = {'Student Fee': 'received', 'Expense': 'expenses', 'University': 'university_paid', 'Mediator': 'associate_paid', 'Provider': 'reference_paid'}
    for r in rows:
        amt = float(r['total'] or 0)
        out[key[r['kind']]] += amt
        if r['kind'] == 'Student Fee': out['receipts_count'] += r['cnt']
        out[('cash_' if r['is_cash'] else 'bank_') + r['direction']] += amt
    out['total_out'] = out['expenses'] + out['university_paid'] + out['associate_paid'] + out['reference_paid']
    out['net'] = out['received'] - out['total_out']
    return out

@app.route('/api/accounts/overview')
@login_required
@require_perm('can_view_accounts')
def accounts_overview():
    uid = session['user_id']; fs, fp = student_filter(uid, 's'); tid = current_tenant_id()
    f, t = _range_args()
    # Balances are "as of today" (receivable / payable right now)
    st = q(f"SELECT COALESCE(SUM(s.total_fee),0) AS student_total, COALESCE(SUM(s.paid),0) AS student_received, COALESCE(SUM(s.total_fee-s.paid),0) AS student_due FROM students s WHERE TRUE {fs}", fp, one=True)
    up = q(f"SELECT COALESCE(SUM(up.amount),0) AS payable, COALESCE(SUM(up.paid_amount),0) AS paid FROM university_payables up LEFT JOIN students s ON s.id=up.student_id WHERE TRUE {fs}", fp, one=True)
    period = _period_flows(tid, f, t)
    prev = None
    if f and t:
        df, dt = date.fromisoformat(f), date.fromisoformat(t)
        span = (dt - df).days + 1
        prev = _period_flows(tid, (df - timedelta(days=span)).isoformat(), (df - timedelta(days=1)).isoformat())
    modes = q(f"""SELECT COALESCE(NULLIF(TRIM(fp.pay_mode),''),'Cash') AS mode, COALESCE(SUM(fp.amount),0) AS amount, COUNT(*)::int AS cnt
                  FROM fee_payments fp WHERE fp.tenant_id=%s AND COALESCE(fp.cheque_status,'')<>'Bounced' {"AND COALESCE(fp.pay_date,fp.created_at::date) >= %s" if f else ""} {"AND COALESCE(fp.pay_date,fp.created_at::date) <= %s" if t else ""}
                  GROUP BY 1 ORDER BY 2 DESC""", [tid] + ([f] if f else []) + ([t] if t else []))
    univ = q(f"""SELECT COALESCE(up.university,'—') AS university, COALESCE(SUM(up.amount),0) AS payable, COALESCE(SUM(up.paid_amount),0) AS paid,
                        COUNT(DISTINCT up.student_id)::int AS students
                 FROM university_payables up LEFT JOIN students s ON s.id=up.student_id WHERE TRUE {fs} GROUP BY 1 ORDER BY 2 DESC""", fp)
    cats = q(f"""SELECT COALESCE(category,'Other') AS category, COALESCE(SUM(amount),0) AS amount, COUNT(*)::int AS cnt FROM expenses
                 WHERE tenant_id=%s {"AND expense_date >= %s" if f else ""} {"AND expense_date <= %s" if t else ""} GROUP BY 1 ORDER BY 2 DESC""",
             [tid] + ([f] if f else []) + ([t] if t else []))
    received_all = float(st['student_received'])
    # legacy fields kept for older screens
    legacy_exp = _period_flows(tid, None, None)['total_out']
    return jsonify({
        'as_of': date.today().isoformat(), 'from': f, 'to': t,
        'student_total': float(st['student_total']), 'student_received': received_all, 'student_due': float(st['student_due']),
        'university_payable': float(up['payable']), 'university_paid': float(up['paid']),
        'university_balance': float(up['payable']) - float(up['paid']),
        'expenses_total': legacy_exp, 'net_profit': received_all - legacy_exp,
        'period': period, 'previous': prev,
        'modes': [serialize(r) for r in modes], 'universities': [serialize(r) for r in univ], 'expense_categories': [serialize(r) for r in cats],
    })

@app.route('/api/accounts/daybook')
@login_required
@require_perm('can_view_accounts')
def accounts_daybook():
    """Day Book / Cash Book: every money movement in date order with a running balance.
    mode=cash|bank|all. Opening balance = tenant opening balance + all movements before `from`."""
    tid = current_tenant_id(); f, t = _range_args()
    mode = (request.args.get('mode') or 'all').lower()
    ten = q("SELECT opening_cash, opening_bank, opening_date FROM tenants WHERE id=%s", (tid,), one=True) or {}
    ob_date = ten.get('opening_date')
    mode_sql = "" if mode == 'all' else (" AND " + (_is_cash_sql('m.mode') if mode == 'cash' else "NOT " + _is_cash_sql('m.mode')))
    base = f"SELECT * FROM ({money_movements_sql()}) m WHERE TRUE {mode_sql}"
    params = {'tid': tid}
    if ob_date:
        base += " AND m.d >= %(obd)s"; params['obd'] = ob_date
    opening = float(ten.get('opening_cash') or 0) * (mode in ('all', 'cash')) + float(ten.get('opening_bank') or 0) * (mode in ('all', 'bank'))
    if f:
        prior = q(f"SELECT COALESCE(SUM(CASE WHEN x.direction='in' THEN x.amount ELSE -x.amount END),0) AS bal FROM ({base}) x WHERE x.d < %(f)s", dict(params, f=f), one=True)
        opening += float(prior['bal'] or 0)
    sql = f"SELECT * FROM ({base}) x WHERE TRUE" + (" AND x.d >= %(f)s" if f else "") + (" AND x.d <= %(t)s" if t else "") + " ORDER BY x.d, x.direction, x.rid LIMIT 5000"
    rows = q(sql, dict(params, f=f, t=t))
    bal = opening; out = []; tin = tout = 0.0
    for r in rows:
        amt = float(r['amount'] or 0)
        if r['direction'] == 'in': bal += amt; tin += amt
        else: bal -= amt; tout += amt
        out.append({'date': r['d'].isoformat() if r['d'] else None, 'kind': r['kind'], 'particulars': r['particulars'], 'ref': r['ref'],
                    'rid': r['rid'], 'link_id': r['link_id'], 'link_name': r['link_name'], 'src': r['src'], 'bulk_id': r['bulk_id'], 'orphan': bool(r.get('orphan')),
                    'mode': r['mode'] or 'Cash', 'in': amt if r['direction'] == 'in' else 0, 'out': amt if r['direction'] == 'out' else 0, 'balance': round(bal, 2)})
    return jsonify({'opening': round(opening, 2), 'closing': round(bal, 2), 'total_in': tin, 'total_out': tout, 'rows': out,
                    'opening_date': ob_date.isoformat() if ob_date else None})

@app.route('/api/accounts/daybook/delete', methods=['POST'])
@login_required
@require_perm('can_manage_accounts')
def accounts_daybook_delete():
    """Delete several Day Book entries at once. Each entry is removed from its own section:
    Student Fee -> fee payment (student paid recalculated), University -> payment entry (payable recalculated),
    Expense -> expense, Associate/Reference -> part payout deleted, or for a record without part payouts
    the paid amount is cleared (the commission record itself is kept)."""
    d = request.json or {}
    if d.get('confirm') != 'DELETE':
        return jsonify({'error': 'Type DELETE to confirm'}), 400
    items = d.get('items') or []
    if not isinstance(items, list) or not items:
        return jsonify({'error': 'Select at least one entry'}), 400
    tid = current_tenant_id(); uid = session['user_id']; perms = {} if is_super_admin() else get_user_perms(uid)
    can = lambda p: is_super_admin() or bool(perms.get(p))
    done, skipped, touched_students, touched_payables = 0, [], set(), set()
    for it in items[:1000]:
        kind = (it or {}).get('kind'); src = (it or {}).get('src')
        kind = {'Associate': 'Mediator', 'Reference': 'Provider'}.get(kind, kind)
        try: rid = int((it or {}).get('rid'))
        except (TypeError, ValueError): continue
        try:
            kh = sys.modules.get('khata')
            if src == 'pp':
                if not kh or not q("SELECT 1 FROM party_payments WHERE id=%s AND tenant_id=%s", (rid, tid), one=True):
                    skipped.append({'kind': kind, 'rid': rid, 'reason': 'Not found'}); continue
                kh._delete_payment(rid)
                log_action('Delete', 'Party Payment', None, f"Day Book bulk delete #{rid}")
                done += 1; continue
            if kind == 'University' and q("SELECT 1 FROM university_payment_entries WHERE id=%s AND party_payment_id IS NOT NULL", (rid,), one=True) \
               or kind in ('Mediator', 'Provider') and q(f"SELECT 1 FROM {'associates' if kind == 'Mediator' else 'references_'} WHERE id=%s AND party_payment_id IS NOT NULL", (rid,), one=True):
                skipped.append({'kind': kind, 'rid': rid, 'reason': 'Part of a bulk payment - delete that payment from Party Khata'}); continue
            if kind == 'Student Fee':
                if not can('can_add_payment'): skipped.append({'kind': kind, 'rid': rid, 'reason': 'No permission to delete fee payments'}); continue
                fp = q("SELECT * FROM fee_payments WHERE id=%s AND tenant_id=%s", (rid, tid), one=True)
                if not fp: skipped.append({'kind': kind, 'rid': rid, 'reason': 'Not found'}); continue
                if kh: kh.before_fee_payment_delete(rid)
                q("DELETE FROM fee_payments WHERE id=%s", (rid,), commit=True)
                if fp.get('installment_id'):
                    iid = fp['installment_id']
                    q("""UPDATE fee_installments SET status=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= amount THEN 'Paid' ELSE 'Pending' END,
                         paid_date=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= amount THEN paid_date ELSE NULL END WHERE id=%s""", (iid, iid, iid), commit=True)
                touched_students.add(fp['student_id'])
                log_action('Delete', 'Payment', fp['student_id'], f"Day Book bulk delete {fp.get('receipt_no') or '#'+str(rid)} Rs{fp.get('amount')}")
            elif kind == 'University':
                e = q("SELECT * FROM university_payment_entries WHERE id=%s AND tenant_id=%s", (rid, tid), one=True)
                if not e: skipped.append({'kind': kind, 'rid': rid, 'reason': 'Not found'}); continue
                q("DELETE FROM university_payment_entries WHERE id=%s", (rid,), commit=True)
                touched_payables.add(e['payable_id'])
                log_action('Delete', 'University Payment', e['payable_id'], f"Day Book bulk delete Rs{e.get('amount')}")
            elif kind == 'Expense':
                ex = q("SELECT * FROM expenses WHERE id=%s AND tenant_id=%s", (rid, tid), one=True)
                if not ex: skipped.append({'kind': kind, 'rid': rid, 'reason': 'Not found'}); continue
                q("UPDATE expenses SET recurring_parent_id=NULL WHERE recurring_parent_id=%s", (rid,), commit=True)
                q("DELETE FROM expenses WHERE id=%s", (rid,), commit=True)
                if ex.get('bill_path'): delete_upload(ex['bill_path'])
                log_action('Delete', 'Expense', rid, f"Day Book bulk delete {ex.get('category')} Rs{ex.get('amount')}")
            elif kind in ('Mediator', 'Provider'):
                table = 'associates' if kind == 'Mediator' else 'references_'
                if not can('can_manage_associates' if kind == 'Mediator' else 'can_manage_references'):
                    skipped.append({'kind': kind, 'rid': rid, 'reason': f'No permission to manage {table.rstrip("_")}'}); continue
                row = q(f"SELECT * FROM {table} WHERE id=%s AND tenant_id=%s", (rid, tid), one=True)
                if not row: skipped.append({'kind': kind, 'rid': rid, 'reason': 'Not found'}); continue
                if row.get('parent_id'):
                    q(f"DELETE FROM {table} WHERE id=%s", (rid,), commit=True)
                    par = q(f"SELECT * FROM {table} WHERE id=%s", (row['parent_id'],), one=True)
                    if par:
                        tot = float(q(f"SELECT COALESCE(SUM(paid_amount),0) AS t FROM {table} WHERE parent_id=%s", (par['id'],), one=True)['t'] or 0)
                        st = 'Paid' if tot >= float(par.get('amount') or 0) > 0 else ('Partial' if tot > 0 else 'Pending')
                        q(f"UPDATE {table} SET paid_amount=%s, status=%s WHERE id=%s", (tot, st, par['id']), commit=True)
                else:
                    q(f"UPDATE {table} SET paid_amount=0, status='Pending' WHERE id=%s", (rid,), commit=True)
                log_action('Delete', kind, rid, f"Day Book bulk delete payout {row.get('name')} Rs{row.get('paid_amount')}")
            else:
                skipped.append({'kind': kind, 'rid': rid, 'reason': 'Unknown entry type'}); continue
            done += 1
        except Exception as ex:
            try: get_db().rollback()
            except Exception: pass
            skipped.append({'kind': kind, 'rid': rid, 'reason': str(ex)[:120]})
    for sid in touched_students:
        q("UPDATE students SET paid="+PAID_SUM_SQL+" WHERE id=%s", (sid, sid), commit=True)
    for pid in touched_payables:
        recompute_univ_payable(pid)
        pr = q("SELECT student_id FROM university_payables WHERE id=%s", (pid,), one=True)
        if pr and pr.get('student_id'):
            try: refresh_student_univ_fee(pr['student_id'])
            except Exception: pass
    return jsonify({'success': True, 'deleted': done, 'skipped': skipped})

@app.route('/api/accounts/pnl')
@login_required
@require_perm('can_view_accounts')
def accounts_pnl():
    """Month-wise Profit & Loss (cash basis: money actually received / paid)."""
    tid = current_tenant_id(); f, t = _range_args()
    where, params = [], {'tid': tid}
    if f: where.append("m.d >= %(f)s"); params['f'] = f
    if t: where.append("m.d <= %(t)s"); params['t'] = t
    w = (" WHERE " + " AND ".join(where)) if where else ""
    rows = q(f"""SELECT TO_CHAR(m.d,'YYYY-MM') AS month, m.kind, COALESCE(SUM(m.amount),0) AS total
                 FROM ({money_movements_sql()}) m {w} GROUP BY 1,2 ORDER BY 1""", params)
    months = {}
    for r in rows:
        mth = months.setdefault(r['month'] or '—', {'month': r['month'] or '—', 'income': 0.0, 'university': 0.0, 'associate': 0.0, 'reference': 0.0, 'expenses': 0.0})
        k = {'Student Fee': 'income', 'University': 'university', 'Mediator': 'associate', 'Provider': 'reference', 'Expense': 'expenses'}[r['kind']]
        mth[k] += float(r['total'] or 0)
    out = []
    for m in sorted(months.values(), key=lambda x: x['month']):
        m['total_out'] = m['university'] + m['associate'] + m['reference'] + m['expenses']
        m['net'] = m['income'] - m['total_out']
        out.append(m)
    tot = {k: sum(m[k] for m in out) for k in ('income', 'university', 'associate', 'reference', 'expenses', 'total_out', 'net')}
    return jsonify({'months': out, 'totals': tot})

@app.route('/api/accounts/opening-balance', methods=['GET', 'PUT'])
@login_required
@require_perm('can_view_accounts')
def accounts_opening_balance():
    tid = current_tenant_id()
    if request.method == 'PUT':
        if not has_any_perm('can_manage_accounts'): return jsonify({'error': 'Permission denied: can_manage_accounts'}), 403
        d = request.json or {}
        q("UPDATE tenants SET opening_cash=%s, opening_bank=%s, opening_date=%s WHERE id=%s",
          (parse_amount(d.get('opening_cash')), parse_amount(d.get('opening_bank')), parse_date_value(d.get('opening_date')), tid), commit=True)
        log_action('Update', 'Opening Balance', tid, f"cash {d.get('opening_cash')} bank {d.get('opening_bank')}")
    r = q("SELECT opening_cash, opening_bank, opening_date FROM tenants WHERE id=%s", (tid,), one=True) or {}
    return jsonify(serialize(r))

# ---------------------------------------------------------------- university part payments
def recompute_univ_payable(pid):
    q("""UPDATE university_payables up SET paid_amount=COALESCE(e.s,0), paid_date=e.d,
            status=CASE WHEN up.amount>0 AND COALESCE(e.s,0)>=up.amount THEN 'Paid' WHEN COALESCE(e.s,0)>0 THEN 'Partial' ELSE 'Pending' END
         FROM (SELECT SUM(amount) AS s, MAX(pay_date) AS d FROM university_payment_entries WHERE payable_id=%s) e
         WHERE up.id=%s""", (pid, pid), commit=True)

def _payable_for_user(pid):
    tf, tp = tenant_filter('', include_super=True)
    return q("SELECT * FROM university_payables WHERE id=%s" + tf, (pid, *tp), one=True)

@app.route('/api/accounts/university-payables/<int:pid>/payments', methods=['GET', 'POST'])
@login_required
def university_payable_payments(pid):
    up = _payable_for_user(pid)
    if not up: return jsonify({'error': 'Record not found'}), 404
    new_e = None
    if request.method == 'POST':
        if not has_any_perm('can_manage_accounts'): return jsonify({'error': 'Permission denied: can_manage_accounts'}), 403
        d = request.json or {}
        amt = parse_amount(d.get('amount'))
        if amt <= 0: return jsonify({'error': 'A valid amount is required'}), 400
        paid_to = 'Third Party' if d.get('paid_to') == 'Third Party' else 'University'
        if paid_to == 'Third Party' and not (d.get('paid_to_name') or '').strip():
            return jsonify({'error': 'Enter the name of the account the university asked you to pay'}), 400
        new_e = q_ret("""INSERT INTO university_payment_entries (tenant_id,payable_id,student_id,amount,pay_date,pay_mode,ref_no,remarks,created_by,paid_to,paid_to_name)
                 VALUES (%s,%s,%s,%s,COALESCE(%s::date,CURRENT_DATE),%s,%s,%s,%s,%s,%s) RETURNING id""",
              (up['tenant_id'], pid, up.get('student_id'), amt, parse_date_value(d.get('pay_date')), d.get('pay_mode') or 'Cash',
               d.get('ref_no'), d.get('remarks'), session['user_id'], paid_to, (d.get('paid_to_name') or '').strip()[:120] or None))
        recompute_univ_payable(pid)
        log_action('Payment', 'University Payable', pid, f"Rs{amt}")
    elif not has_any_perm('can_view_accounts'):
        return jsonify({'error': 'Permission denied: can_view_accounts'}), 403
    rows = q("""SELECT pe.*, u.full_name AS by_name, fp.proof_path AS fee_proof_path, fp.payer_name AS fee_payer_name
                FROM university_payment_entries pe LEFT JOIN users u ON u.id=pe.created_by LEFT JOIN fee_payments fp ON fp.id=pe.fee_payment_id
                WHERE pe.payable_id=%s ORDER BY pe.pay_date, pe.id""", (pid,))
    out = []
    for r in rows:
        sr = serialize(r)
        sr['proof_url'] = (f"/api/accounts/university-payment-entries/{r['id']}/proof" if r.get('proof_path') else
                           (f"/api/payments/{r['fee_payment_id']}/proof" if r.get('fee_proof_path') and r.get('fee_payment_id') else None))
        sr['proof_from_fee'] = bool(not r.get('proof_path') and r.get('fee_proof_path'))
        sr.pop('fee_proof_path', None)
        out.append(sr)
    fresh = q("SELECT * FROM university_payables WHERE id=%s", (pid,), one=True)
    res = {'payable': serialize(fresh), 'payments': out}
    if request.method == 'POST': res['new_id'] = new_e['id'] if new_e else None
    return jsonify(res), (201 if request.method == 'POST' else 200)


@app.route('/api/accounts/university-payment-entries/<int:eid>/proof', methods=['GET', 'POST'])
@login_required
def university_entry_proof(eid):
    e = q("SELECT * FROM university_payment_entries WHERE id=%s", (eid,), one=True)
    if not e or not _payable_for_user(e['payable_id']): return jsonify({'error': 'Entry not found'}), 404
    if request.method == 'GET':
        if e.get('proof_path'): return send_upload(e['proof_path'])
        if e.get('fee_payment_id'):
            fp_ = q("SELECT proof_path FROM fee_payments WHERE id=%s", (e['fee_payment_id'],), one=True)
            if fp_ and fp_.get('proof_path'): return send_upload(fp_['proof_path'])
        return jsonify({'error': 'No screenshot attached'}), 404
    if not has_any_perm('can_manage_accounts'): return jsonify({'error': 'Permission denied: can_manage_accounts'}), 403
    file = request.files.get('file')
    if not file or not file.filename or not re.search(r'\.(jpe?g|png|webp|pdf)$', file.filename, re.I):
        return jsonify({'error': 'Attach a JPG, PNG, WEBP or PDF file'}), 400
    file.seek(0, os.SEEK_END); size = file.tell(); file.seek(0)
    if size > 5*1024*1024: return jsonify({'error': 'File must be under 5 MB'}), 400
    fname = f"univproof_{eid}_{uuid.uuid4().hex[:8]}." + file.filename.rsplit('.',1)[-1].lower()
    path = store_upload(file, fname, e['tenant_id'])
    if e.get('proof_path'): delete_upload(e['proof_path'])
    q("UPDATE university_payment_entries SET proof_path=%s WHERE id=%s", (path, eid), commit=True)
    return jsonify({'success': True})

@app.route('/api/accounts/university-payment-entries/<int:eid>', methods=['PUT'])
@login_required
@require_perm('can_manage_accounts')
def update_university_payment_entry(eid):
    e = q("SELECT * FROM university_payment_entries WHERE id=%s", (eid,), one=True)
    if not e or not _payable_for_user(e['payable_id']): return jsonify({'error': 'Entry not found'}), 404
    d = request.json or {}
    linked = e.get('fee_payment_id') or e.get('party_payment_id')
    amt = parse_amount(d.get('amount')) if 'amount' in d else float(e['amount'] or 0)
    if linked and abs(amt - float(e['amount'] or 0)) > 0.001:
        return jsonify({'error': 'This amount comes from ' + ("the student's fee payment. Change it in the student's Fee Ledger." if e.get('fee_payment_id') else "a bulk payment in Party Khata. Change it there.")}), 400
    if amt <= 0: return jsonify({'error': 'A valid amount is required'}), 400
    paid_to = 'Third Party' if d.get('paid_to') == 'Third Party' else 'University'
    if paid_to == 'Third Party' and not (d.get('paid_to_name') or '').strip():
        return jsonify({'error': 'Enter the account holder name'}), 400
    q("""UPDATE university_payment_entries SET amount=%s, pay_date=COALESCE(%s::date,pay_date), pay_mode=%s, ref_no=%s, remarks=%s, paid_to=%s, paid_to_name=%s
         WHERE id=%s""", (amt, parse_date_value(d.get('pay_date')), e['pay_mode'] if linked else (d.get('pay_mode') or e['pay_mode']), d.get('ref_no'),
                           d.get('remarks'), paid_to, (d.get('paid_to_name') or '').strip()[:120] or None, eid), commit=True)
    recompute_univ_payable(e['payable_id'])
    new = q("SELECT * FROM university_payment_entries WHERE id=%s", (eid,), one=True)
    log_action('Edit', 'University Payment', e['payable_id'], f"Rs{amt}", diff_rows(e, new, ['amount','pay_date','pay_mode','ref_no','remarks','paid_to','paid_to_name']))
    return jsonify({'success': True})

@app.route('/api/accounts/university-payment-entries/<int:eid>', methods=['DELETE'])
@login_required
@require_perm('can_manage_accounts')
def delete_university_payment_entry(eid):
    e = q("SELECT * FROM university_payment_entries WHERE id=%s", (eid,), one=True)
    if not e or not _payable_for_user(e['payable_id']): return jsonify({'error': 'Entry not found'}), 404
    q("DELETE FROM university_payment_entries WHERE id=%s", (eid,), commit=True)
    recompute_univ_payable(e['payable_id'])
    log_action('Delete', 'University Payment', e['payable_id'], f"Rs{e.get('amount')}")
    return jsonify({'success': True})

@app.route('/api/accounts/university-payables', methods=['GET','POST'])
@login_required
def university_payables():
    if request.method == 'POST':
        if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_accounts')): return jsonify({'error':'Permission denied: can_manage_accounts'}), 403
        d=request.json or {}; uid=session['user_id']
        sid = d.get('student_id')
        fs, fp = student_filter(uid,'s')
        student = q(f"SELECT id,tenant_id,name,university,univ_fee FROM students s WHERE s.id=%s {fs}", [sid]+list(fp), one=True) if sid else None
        if not student: return jsonify({'error':'Valid existing student select karo'}), 400
        if not q("SELECT id FROM universities WHERE name=%s AND tenant_id=%s AND is_active=TRUE", (student['university'],student.get('tenant_id')), one=True): return jsonify({'error':"The student's university is not active in the master list"}), 400
        amount = d.get('amount') if d.get('amount') not in (None,'') else student.get('univ_fee',0)
        paid_amount = float(d.get('paid_amount',0) or 0)
        status = 'Paid' if paid_amount >= float(amount or 0) and float(amount or 0)>0 else d.get('status','Pending')
        row=q_ret("INSERT INTO university_payables (tenant_id,student_id,created_by,university,student,amount,paid_amount,fee_type,due_date,paid_date,pay_mode,ref_no,status,remarks) VALUES (%s,%s,%s,%s,%s,%s,0,%s,%s,NULL,%s,%s,'Pending',%s) RETURNING *", (student.get('tenant_id'),student['id'],uid,student['university'],student['name'],amount,d.get('fee_type','Tuition'),d.get('due_date') or None,d.get('pay_mode'),d.get('ref_no'),d.get('remarks')))
        if row and paid_amount > 0:  # "paid now" becomes the first dated payment entry
            q_ret("""INSERT INTO university_payment_entries (tenant_id,payable_id,student_id,amount,pay_date,pay_mode,ref_no,remarks,created_by)
                     VALUES (%s,%s,%s,%s,COALESCE(%s::date,CURRENT_DATE),%s,%s,%s,%s) RETURNING id""",
                  (row['tenant_id'], row['id'], student['id'], paid_amount, d.get('paid_date') or None, d.get('pay_mode') or 'Cash', d.get('ref_no'), d.get('remarks'), uid))
            recompute_univ_payable(row['id'])
            row = q("SELECT * FROM university_payables WHERE id=%s", (row['id'],), one=True)
        log_action('Add','University Payable',row['id'] if row else None,d.get('student'))
        refresh_student_univ_fee(student['id'])
        return jsonify(serialize(row)),201
    if not (is_super_admin() or get_user_perms(session['user_id']).get('can_view_accounts')): return jsonify({'error':'Permission denied: can_view_accounts'}), 403
    uid=session['user_id']; fs, fp = student_filter(uid, 's')
    rows=q(f"""SELECT up.*, s.student_code, u.full_name AS by_name,
                     (SELECT COUNT(*) FROM university_payment_entries pe WHERE pe.payable_id=up.id)::int AS payments_count
              FROM university_payables up LEFT JOIN students s ON s.id=up.student_id LEFT JOIN users u ON u.id=up.created_by
              WHERE TRUE {fs} ORDER BY up.created_at DESC""", fp)
    return jsonify([serialize(r) for r in rows])

@app.route('/api/expenses', methods=['GET','POST'])
@login_required
def expenses_api():
    if request.method == 'POST':
        if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_accounts')): return jsonify({'error':'Permission denied: can_manage_accounts'}), 403
        d=request.json or {}; uid=session['user_id']

        try: amount_val=float(d.get('amount',0) or 0)
        except (TypeError, ValueError): amount_val=0
        if not d.get('category') or not d.get('paid_to') or amount_val <= 0: return jsonify({'error':'Category, Paid To and a valid amount are required'}), 400
        row=q_ret("INSERT INTO expenses (tenant_id,created_by,expense_date,category,amount,pay_mode,paid_to,student,university,associate,reference_name,remarks,is_recurring) VALUES (%s,%s,COALESCE(%s::date,CURRENT_DATE),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *", (current_tenant_id(),uid,d.get('expense_date') or None,d.get('category','Office'),amount_val,d.get('pay_mode'),d.get('paid_to'),d.get('student'),d.get('university'),d.get('associate'),d.get('reference_name'),d.get('remarks'),bool(d.get('is_recurring'))))
        log_action('Add','Expense',row['id'] if row else None,d.get('category'))
        return jsonify(serialize(row)),201
    if not (is_super_admin() or get_user_perms(session['user_id']).get('can_view_accounts')): return jsonify({'error':'Permission denied: can_view_accounts'}), 403
    generate_recurring_expenses(current_tenant_id())
    rows=q("""SELECT e.*, u.full_name AS by_name FROM expenses e LEFT JOIN users u ON u.id=e.created_by
              WHERE e.tenant_id=%s ORDER BY e.expense_date DESC, e.id DESC""", (current_tenant_id(),))
    out=[]
    for r in rows:
        sr=serialize(r)
        if r.get('bill_path'): sr['bill_url']=f"/api/expenses/{r['id']}/bill"
        out.append(sr)
    return jsonify(out)

def _add_months(d, n):
    import calendar
    y, m = d.year + (d.month - 1 + n) // 12, (d.month - 1 + n) % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))

def generate_recurring_expenses(tid):
    """Monthly recurring expenses (rent, salary...): when the list is opened, any
    month that has passed since the last copy gets its entry created automatically."""
    try:
        for tpl in q("SELECT * FROM expenses WHERE tenant_id=%s AND is_recurring=TRUE AND recurring_parent_id IS NULL", (tid,)):
            base = tpl.get('expense_date')
            if not base: continue
            last = q("SELECT MAX(expense_date) AS d FROM expenses WHERE id=%s OR recurring_parent_id=%s", (tpl['id'], tpl['id']), one=True)['d'] or base
            k = 0
            while True:
                k += 1
                nxt = _add_months(base, ((last.year - base.year) * 12 + last.month - base.month) + 1)
                if nxt > date.today() or k > 24: break
                q("""INSERT INTO expenses (tenant_id,created_by,expense_date,category,amount,pay_mode,paid_to,student,university,associate,reference_name,remarks,recurring_parent_id)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (tid, tpl.get('created_by'), nxt, tpl.get('category'), tpl.get('amount'), tpl.get('pay_mode'), tpl.get('paid_to'), tpl.get('student'),
                   tpl.get('university'), tpl.get('associate'), tpl.get('reference_name'), ((tpl.get('remarks') or '') + ' (auto monthly)').strip(), tpl['id']), commit=True)
                last = nxt
    except Exception as ex:
        get_db().rollback(); print('recurring expense generation failed:', ex)

@app.route('/api/expenses/<int:eid>/bill', methods=['GET', 'POST'])
@login_required
def expense_bill(eid):
    tf,tp = tenant_filter('', include_super=True)
    e = q("SELECT id,tenant_id,bill_path FROM expenses WHERE id=%s"+tf, (eid,*tp), one=True)
    if not e: return jsonify({'error':'Expense not found'}), 404
    if request.method == 'GET':
        if not has_any_perm('can_view_accounts'): return jsonify({'error':'Permission denied'}), 403
        if not e.get('bill_path'): return jsonify({'error':'No bill attached'}), 404
        return send_upload(e['bill_path'])
    if not has_any_perm('can_manage_accounts'): return jsonify({'error':'Permission denied: can_manage_accounts'}), 403
    file = request.files.get('file')
    if not file or not file.filename: return jsonify({'error':'Please choose a file'}), 400
    if not allowed_file(file.filename): return jsonify({'error':'Only image, PDF or DOC files are allowed'}), 400
    file.seek(0, os.SEEK_END); size = file.tell(); file.seek(0)
    if size > MAX_UPLOAD_BYTES: return jsonify({'error':f'File size max {MAX_UPLOAD_BYTES // (1024*1024)} MB allowed'}), 400
    storage_error = check_storage_limit(e['tenant_id'], size)
    if storage_error: return jsonify({'error':storage_error}), 403
    fname = f"exp_{eid}_{uuid.uuid4().hex[:8]}.{file.filename.rsplit('.',1)[1].lower()}"
    store_upload(file, fname, current_tenant_id())
    if e.get('bill_path'):
        delete_upload(e['bill_path'])
    q("UPDATE expenses SET bill_path=%s, bill_name=%s WHERE id=%s", (fname, file.filename, eid), commit=True)
    return jsonify({'success':True,'bill_url':f'/api/expenses/{eid}/bill'})


@app.route('/api/expenses/<int:eid>', methods=['PUT','DELETE'])
@login_required
def expense_item(eid):
    if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_accounts')): return jsonify({'error':'Permission denied: can_manage_accounts'}), 403
    if request.method == 'DELETE':
        tf,tp = tenant_filter('', include_super=True)
        old = q("SELECT bill_path, is_recurring FROM expenses WHERE id=%s"+tf, (eid,*tp), one=True)
        if not old: return jsonify({'error':'Expense not found'}), 404
        # deleting a recurring "template" only stops future copies; past copies stay
        q("UPDATE expenses SET recurring_parent_id=NULL WHERE recurring_parent_id=%s", (eid,), commit=True)
        q("DELETE FROM expenses WHERE id=%s"+tf, (eid,*tp), commit=True)
        if old.get('bill_path'):
            delete_upload(old['bill_path'])
        log_action('Delete','Expense',eid)
        return jsonify({'success':True})
    d=request.json or {}
    try: amount_val=float(d.get('amount',0) or 0)
    except (TypeError, ValueError): amount_val=0
    if not d.get('category') or not d.get('paid_to') or amount_val <= 0: return jsonify({'error':'Category, Paid To and a valid amount are required'}), 400
    tf,tp = tenant_filter('', include_super=True)
    old_exp = q("SELECT * FROM expenses WHERE id=%s"+tf, (eid,*tp), one=True)
    row=q_ret("UPDATE expenses SET expense_date=COALESCE(%s::date,expense_date),category=%s,amount=%s,pay_mode=%s,paid_to=%s,student=%s,university=%s,associate=%s,reference_name=%s,remarks=%s,is_recurring=CASE WHEN recurring_parent_id IS NULL THEN %s ELSE FALSE END WHERE id=%s"+tf+" RETURNING *", (d.get('expense_date') or None,d.get('category'),amount_val,d.get('pay_mode'),d.get('paid_to'),d.get('student'),d.get('university'),d.get('associate'),d.get('reference_name'),d.get('remarks'),bool(d.get('is_recurring')),eid,*tp))
    if not row: return jsonify({'error':'Expense not found'}), 404
    log_action('Edit','Expense',eid,d.get('category'), diff_rows(old_exp, row, ['expense_date','category','amount','pay_mode','paid_to','remarks','is_recurring']) if old_exp else None)
    return jsonify(serialize(row))

@app.route('/api/accounts/university-payables/<int:pid>', methods=['PUT','DELETE'])
@login_required
def university_payable_item(pid):
    if not (is_super_admin() or get_user_perms(session['user_id']).get('can_manage_accounts')): return jsonify({'error':'Permission denied: can_manage_accounts'}), 403
    tf,tp = tenant_filter('', include_super=True)
    old = q("SELECT student_id FROM university_payables WHERE id=%s"+tf, (pid,*tp), one=True)
    if not old: return jsonify({'error':'Record not found'}), 404
    if request.method == 'DELETE':
        q("DELETE FROM university_payables WHERE id=%s"+tf, (pid,*tp), commit=True)
        refresh_student_univ_fee(old.get('student_id'))
        return jsonify({'success':True})
    d=request.json or {}
    amount = parse_amount(d.get('amount'))
    if amount <= 0: return jsonify({'error':'A valid amount is required'}), 400
    # Paid amount is no longer typed here: it is the sum of the dated payment
    # entries (Payments button), so the history and the total can never disagree.
    row=q_ret("UPDATE university_payables SET amount=%s,fee_type=%s,due_date=%s,remarks=%s WHERE id=%s"+tf+" RETURNING *", (amount,d.get('fee_type','Tuition'),d.get('due_date') or None,d.get('remarks'),pid,*tp))
    recompute_univ_payable(pid)
    row = q("SELECT * FROM university_payables WHERE id=%s", (pid,), one=True)
    refresh_student_univ_fee(old.get('student_id'))
    return jsonify(serialize(row))

@app.route('/api/reports/profit')
@login_required
@require_perm('can_view_profit_report')
def report_profit():
    uid=session['user_id']; group=request.args.get('group','month')
    if is_admin():
        fs, fp = student_filter(uid, 's')
    else:
        fs, fp = ' AND s.created_by = %s', [uid]
    params=list(fp); where=f" WHERE TRUE {fs}"
    assoc_filter_vals=[v for v in request.args.get('associates','').split('|') if v]
    ref_filter_vals=[v for v in request.args.get('references','').split('|') if v]
    def add_in(field, key):
        nonlocal where, params
        vals=[v for v in request.args.get(key,'').split('|') if v]
        if vals:
            where += f" AND {field} IN (" + ','.join(['%s']*len(vals)) + ")"
            params.extend(vals)
    add_in('s.name','students'); add_in('s.university','universities'); add_in('s.course','courses'); add_in('s.subject','subjects')
    if assoc_filter_vals:
        where += " AND EXISTS (SELECT 1 FROM associates a2 WHERE LOWER(TRIM(COALESCE(a2.student,'')))=LOWER(TRIM(COALESCE(s.name,''))) AND a2.name IN (" + ','.join(['%s']*len(assoc_filter_vals)) + "))"
        params.extend(assoc_filter_vals)
    if ref_filter_vals:
        where += " AND EXISTS (SELECT 1 FROM references_ r2 WHERE LOWER(TRIM(COALESCE(r2.student,'')))=LOWER(TRIM(COALESCE(s.name,''))) AND r2.name IN (" + ','.join(['%s']*len(ref_filter_vals)) + "))"
        params.extend(ref_filter_vals)
    expr = {'student':'s.name','year':"TO_CHAR(COALESCE(fp.pay_date,fp.created_at::date),'YYYY')"}.get(group, "TO_CHAR(COALESCE(fp.pay_date,fp.created_at::date),'YYYY-MM')")
    if group == 'associate':
        where_assoc = "WHERE a.tenant_id=%s AND a.parent_id IS NULL"
        assoc_params = [current_tenant_id()]
        if assoc_filter_vals:
            where_assoc += " AND a.name IN (" + ','.join(['%s']*len(assoc_filter_vals)) + ")"
            assoc_params += assoc_filter_vals
        rows=q(f"""SELECT COALESCE(a.name,'Unassigned') AS bucket, COALESCE(SUM(a.paid_amount),0) AS income, COALESCE(SUM(a.amount),0) AS university_cost FROM associates a {where_assoc} GROUP BY bucket ORDER BY bucket""", assoc_params)
    elif group == 'reference':
        where_ref = "WHERE r.tenant_id=%s AND r.parent_id IS NULL"
        ref_params = [current_tenant_id()]
        if ref_filter_vals:
            where_ref += " AND r.name IN (" + ','.join(['%s']*len(ref_filter_vals)) + ")"
            ref_params += ref_filter_vals
        rows=q(f"""SELECT COALESCE(r.name,'Unassigned') AS bucket, COALESCE(SUM(r.paid_amount),0) AS income, COALESCE(SUM(r.amount),0) AS university_cost FROM references_ r {where_ref} GROUP BY bucket ORDER BY bucket""", ref_params)
    else:
        rows=q(f"""WITH pay AS (
                   SELECT fp.student_id, {expr} AS bucket, SUM(fp.amount) AS income
                   FROM fee_payments fp
                   JOIN students s ON s.id=fp.student_id
                   {where}
                   GROUP BY fp.student_id, bucket
                 ),
                 up AS (
                   SELECT student_id, SUM(amount) AS university_cost
                   FROM university_payables
                   GROUP BY student_id
                 )
                 SELECT pay.bucket, COALESCE(SUM(pay.income),0) AS income, COALESCE(SUM(up.university_cost),0) AS university_cost
                 FROM pay
                 LEFT JOIN up ON up.student_id=pay.student_id
                 GROUP BY pay.bucket ORDER BY pay.bucket""", params)
    out=[]
    for r in rows:
        bucket=r['bucket'] or 'Unassigned'; income=float(r['income']); exp=float(r['university_cost'])
        out.append({'bucket':bucket,'income':income,'expense':exp,'profit':income-exp})
    return jsonify(out)

@app.route('/api/reports/staff-business')
@login_required
@admin_required
def report_staff_business():
    f, t = _range_args()
    cond, params = "", []
    if f: cond += " AND COALESCE(s.adm_date, s.created_at::date) >= %s"; params.append(f)
    if t: cond += " AND COALESCE(s.adm_date, s.created_at::date) <= %s"; params.append(t)
    rows=q(f"""SELECT u.id, u.full_name, u.role, COUNT(s.id)::int AS admissions, COALESCE(SUM(s.total_fee),0) AS total_business, COALESCE(SUM(s.paid),0) AS received, COALESCE(SUM(s.total_fee-s.paid),0) AS outstanding, COALESCE(SUM(s.univ_fee),0) AS university_payable FROM users u LEFT JOIN students s ON s.created_by=u.id AND s.tenant_id=u.tenant_id AND COALESCE(s.status,'Active')<>'Draft' {cond} WHERE u.role <> 'Super Admin' AND u.tenant_id=%s GROUP BY u.id,u.full_name,u.role ORDER BY total_business DESC""", params + [current_tenant_id()])
    return jsonify([serialize(r) for r in rows])

@app.route('/api/backup')
@login_required
@require_perm('can_download_backup')
def download_backup():
    uid=session['user_id']
    scope=request.args.get('scope','mine')
    requested_tenant = request.args.get('tenant_id')
    system = scope == 'system' and is_admin()
    tenant_id = int(requested_tenant) if (requested_tenant and is_super_admin()) else current_tenant_id()
    all_tenants = system and is_super_admin() and not requested_tenant
    data = {'generated_at': datetime.now().isoformat(timespec='seconds'), 'scope': 'system' if system else 'mine', 'user_id': uid, 'tenant_id': None if all_tenants else tenant_id, 'tables': {}}
    def rows(sql, params=()): return [serialize(r) for r in q(sql, params)]
    # every table that belongs to a client, found automatically, so new features are always in the backup
    skip = {'file_store', 'active_sessions'}
    logs = {'activity_logs', 'login_history', 'email_log', 'reminder_log', 'backup_history', 'users'}
    names = sorted(r['table_name'] for r in q("""SELECT DISTINCT c.table_name FROM information_schema.columns c
              JOIN information_schema.tables t ON t.table_name=c.table_name AND t.table_schema=c.table_schema
              WHERE c.table_schema='public' AND c.column_name='tenant_id' AND t.table_type='BASE TABLE'"""))
    names = [t for t in names if t not in skip and (system or t not in logs)]
    if system and 'users' not in names: names.append('users')
    for t in names:
        try:
            if all_tenants:
                data['tables'][t]=rows(f'SELECT * FROM "{t}" ORDER BY 1')
            else:
                data['tables'][t]=rows(f'SELECT * FROM "{t}" WHERE tenant_id=%s ORDER BY 1', (tenant_id,))
        except Exception as ex:
            get_db().rollback(); data['tables'][t]={'error':str(ex)[:120]}
    for t, rs_ in data['tables'].items():
        if isinstance(rs_, list):
            for r in rs_:
                for k in list(r.keys()):
                    if isinstance(r[k], (bytes, memoryview)) or k in ('otp_hash', 'otp_token', 'smtp_pass'): r.pop(k, None)
    data['table_counts'] = {t: (len(v) if isinstance(v, list) else 0) for t, v in data['tables'].items()}
    payload=json.dumps(data, ensure_ascii=False, indent=2)
    fname=f"sky_backup_{data['scope']}_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
    try:
        q("INSERT INTO backup_history (tenant_id,downloaded_by,scope,file_name) VALUES (%s,%s,%s,%s)",
          (None if all_tenants else tenant_id,uid,data['scope'],fname), commit=True)
        log_action('Download','Backup',tenant_id if tenant_id else None,fname)
    except Exception: pass
    return Response(payload, mimetype='application/json', headers={'Content-Disposition': f'attachment; filename={fname}'})

@app.route('/api/backup-history', methods=['GET'])
@login_required
@super_admin_required
def backup_history():
    rows = q("""SELECT bh.*, t.name AS tenant_name, u.full_name AS downloaded_by_name
                FROM backup_history bh
                LEFT JOIN tenants t ON t.id=bh.tenant_id
                LEFT JOIN users u ON u.id=bh.downloaded_by
                ORDER BY bh.id DESC LIMIT 100""")
    return jsonify([serialize(r) for r in rows])

@app.route('/api/import/multi', methods=['POST'])
@login_required
def import_multi():
    payload = request.json or {}
    if not isinstance(payload, dict): return jsonify({'error':'Invalid multi import data'}), 400
    uid = session['user_id']
    tid = current_tenant_id()  # was never defined -> every multi import failed with NameError
    if not tid: return jsonify({'error':'Tenant not found'}), 400
    perms = get_user_perms(uid)
    if not (is_super_admin() or perms.get('can_add_student')): return jsonify({'error':'Permission denied: can_add_student'}), 403
    # Wiping a tenant's whole student data is now opt-in, Admin-only, and needs
    # an explicit typed confirmation (the old frontend sent cleanup_all on EVERY import).
    if payload.get('cleanup_all') and not (is_admin() and payload.get('confirm_cleanup') == 'DELETE'):
        return jsonify({'error':'Deleting all data requires an Admin login and typing DELETE to confirm'}), 403

    sheets = {str(k or '').strip().lower(): v for k, v in payload.items() if isinstance(v, list)}
    students = [clean_row(r) for r in (sheets.get('students') or [])]
    fee_structure_rows = [clean_row(r) for r in (sheets.get('student fee structure') or sheets.get('fee structure') or sheets.get('fee installments') or [])]
    fee_rows = [clean_row(r) for r in (sheets.get('student payments') or sheets.get('fee payments') or [])]
    univ_rows = [clean_row(r) for r in (sheets.get('university payments') or sheets.get('university payables') or [])]
    associate_rows = [clean_row(r) for r in (sheets.get('associates') or sheets.get('associate incentives') or sheets.get('university mediators') or sheets.get('mediator commission') or sheets.get('mediators') or [])]
    reference_rows = [clean_row(r) for r in (sheets.get('references') or sheets.get('reference incentives') or sheets.get('admission providers') or sheets.get('provider commission') or sheets.get('providers') or [])]

    ensure_student_import_columns()
    active_sess = get_active_session()
    stats = {'students_created':0,'students_updated':0,'fee_structures':0,'student_payments':0,'university_payments':0,'associates':0,'references':0,'duplicates_skipped':0,'cleaned_students':0,'cleaned_related_rows':0}
    errors = []

    def cleanup_all_student_data():
        deleted = 0
        student_count = 0
        try:
            student_count = q("SELECT COUNT(*) AS c FROM students WHERE tenant_id=%s", (tid,), one=True)['c']
        except Exception:
            student_count = 0
        for sql in [
            "DELETE FROM follow_ups WHERE tenant_id=%s",
            "DELETE FROM documents WHERE tenant_id=%s",
            "DELETE FROM student_photos WHERE tenant_id=%s",
            "DELETE FROM fee_payments WHERE tenant_id=%s",
            "DELETE FROM fee_installments WHERE tenant_id=%s",
            "DELETE FROM university_payables WHERE tenant_id=%s",
            # expenses are NOT part of the import sheets, so they are no longer wiped
            "DELETE FROM associates WHERE tenant_id=%s",
            "DELETE FROM references_ WHERE tenant_id=%s",
            "DELETE FROM students WHERE tenant_id=%s",
        ]:
            try:
                deleted += q(sql, (tid,), commit=True) or 0
            except Exception:
                pass
        stats['cleaned_students'] = int(student_count or 0)
        stats['cleaned_related_rows'] = deleted
        return deleted

    def student_payload(row):
        return {
            'external_id': first_val(row,'Student ID','ID','Access ID','Old Student ID','Import Student ID'),
            'name': first_val(row,'Student Name','Name','student_name'),
            'father': first_val(row,'Father Name','Father','father'),
            'mother': first_val(row,'Mother Name','Mother','mother'),
            'dob': parse_date_value(first_val(row,'DOB','Date of Birth')),
            'gender': first_val(row,'Gender'),
            'mobile': first_val(row,'Mobile','Contact No','Contact','Phone'),
            'email': first_val(row,'Email','Mail ID','Mail'),
            'aadhar': first_val(row,'Aadhar','Adhar No','Aadhar No'),
            'address': first_val(row,'Address'),
            'course': first_val(row,'Course','Course Name'),
            'subject': first_val(row,'Subject','Subject Name'),
            'university': canonical_university(tid, first_val(row,'University','University Name')),
            'batch': first_val(row,'Batch','Session'),
            'enroll_no': first_val(row,'Enroll No','University Reg No','Registration No'),
            'roll_no': first_val(row,'Roll No'),
            'adm_date': parse_date_value(first_val(row,'Admission Date','Adm Date','Date of Admission')),
            'remarks': first_val(row,'Remarks','Student Remarks'),
            'total_fee': parse_amount(first_val(row,'Total Fee','Student Decided Fee','Decided Fee for Student','Fee Decided')),
            'univ_fee': parse_amount(first_val(row,'Univ Fee','University Fee','University Decided Fee','Decided for University')),
        }

    def same_text_sql(col):
        return f"LOWER(TRIM(COALESCE({col},'')))=LOWER(TRIM(%s))"

    def is_duplicate_fee_structure(student_id, fee_type, amount):
        return q(f"""SELECT id FROM fee_installments
                    WHERE tenant_id=%s AND student_id=%s AND amount=%s AND {same_text_sql('fee_type')}
                    LIMIT 1""", (tid, student_id, amount, fee_type), one=True)

    def is_duplicate_student_payment(student_id, amount, pay_date, pay_mode, fee_type, ref_no, remarks):
        return q(f"""SELECT id FROM fee_payments
                    WHERE tenant_id=%s AND student_id=%s AND amount=%s AND pay_date=%s
                      AND {same_text_sql('pay_mode')}
                      AND {same_text_sql('fee_type')}
                      AND {same_text_sql('ref_no')}
                      AND {same_text_sql('remarks')}
                    LIMIT 1""", (tid, student_id, amount, pay_date, pay_mode, fee_type, ref_no, remarks), one=True)

    def is_duplicate_university_payment(student_id, payable, paid, pay_date, pay_mode, fee_type, ref_no, remarks):
        return q(f"""SELECT id FROM university_payables
                    WHERE tenant_id=%s AND student_id=%s AND amount=%s AND paid_amount=%s
                      AND COALESCE(paid_date::text,'')=COALESCE(%s,'')
                      AND {same_text_sql('pay_mode')}
                      AND {same_text_sql('fee_type')}
                      AND {same_text_sql('ref_no')}
                      AND {same_text_sql('remarks')}
                    LIMIT 1""", (tid, student_id, payable, paid, pay_date, pay_mode, fee_type, ref_no, remarks), one=True)

    def is_duplicate_associate(name, student_name, work_done, decided):
        return q(f"""SELECT id FROM associates
                    WHERE tenant_id=%s AND parent_id IS NULL AND amount=%s
                      AND {same_text_sql('name')}
                      AND {same_text_sql('student')}
                      AND {same_text_sql('work_done')}
                    LIMIT 1""", (tid, decided, name, student_name, work_done), one=True)

    def is_duplicate_reference(name, student_name, university, decided):
        return q(f"""SELECT id FROM references_
                    WHERE tenant_id=%s AND parent_id IS NULL AND amount=%s
                      AND {same_text_sql('name')}
                      AND {same_text_sql('student')}
                      AND {same_text_sql('university')}
                    LIMIT 1""", (tid, decided, name, student_name, university), one=True)

    def cleanup_existing_import_rows(student_rows):
        student_ids, student_names = [], []
        for raw in student_rows:
            d = student_payload(raw)
            if d.get('name'):
                student_names.append(d['name'])
            st = None
            if d.get('external_id'):
                sid_text = str(d['external_id']).strip()
                sid_int = sid_text[:-2] if sid_text.endswith('.0') else sid_text
                st = q("SELECT id,name FROM students WHERE tenant_id=%s AND external_id IN (%s,%s) ORDER BY id DESC LIMIT 1", (tid,sid_text,sid_int), one=True)
            if not st and d.get('name'):
                imp_key = student_import_key(d)
                st = q("SELECT id,name FROM students WHERE tenant_id=%s AND import_key=%s ORDER BY id DESC LIMIT 1", (tid,imp_key), one=True) if imp_key else None
            if st:
                student_ids.append(st['id'])
                if st.get('name'):
                    student_names.append(st['name'])

        student_ids = list(dict.fromkeys(student_ids))
        student_names = list(dict.fromkeys([n for n in student_names if n]))
        deleted = cleanup_student_related_rows(student_ids, student_names, tid)
        if student_ids:
            q("UPDATE students SET paid=0,total_fee=0 WHERE id = ANY(%s) AND tenant_id=%s", (student_ids,tid), commit=True)
        stats['cleaned_students'] = len(student_ids)
        stats['cleaned_related_rows'] = deleted
        return deleted

    try:
        if payload.get('cleanup_all'):
            cleanup_all_student_data()
            if payload.get('cleanup_only'):
                get_db().commit()
                return jsonify({'success':0, 'stats':stats, 'errors':errors})

        if payload.get('replace_existing') or payload.get('cleanup_only'):
            cleanup_existing_import_rows(students)
            if payload.get('cleanup_only'):
                get_db().commit()
                return jsonify({'success':0, 'stats':stats, 'errors':errors})

        for idx, raw in enumerate(students, start=2):
            try:
                d = student_payload(raw)
                if not d['name']:
                    errors.append({'sheet':'Students','row':idx,'error':'Student Name required'}); continue
                imp_key = student_import_key(d)
                st = q("SELECT * FROM students WHERE tenant_id=%s AND import_key=%s ORDER BY id DESC LIMIT 1", (tid,imp_key), one=True) if imp_key else None
                if not st and imp_key:
                    st = q("""SELECT * FROM students
                            WHERE tenant_id=%s
                              AND LOWER(TRIM(COALESCE(name,'')))=LOWER(TRIM(%s))
                              AND LOWER(TRIM(COALESCE(father,'')))=LOWER(TRIM(%s))
                              AND LOWER(TRIM(COALESCE(course,'')))=LOWER(TRIM(%s))
                              AND LOWER(TRIM(COALESCE(subject,'')))=LOWER(TRIM(%s))
                              AND LOWER(TRIM(COALESCE(university,'')))=LOWER(TRIM(%s))
                            ORDER BY id DESC LIMIT 1""",
                           (tid, d['name'], d['father'], d['course'], d['subject'], d['university']), one=True)
                if st:
                    q("""UPDATE students SET external_id=COALESCE(NULLIF(%s,''),external_id),name=%s,father=COALESCE(NULLIF(%s,''),father),mother=COALESCE(NULLIF(%s,''),mother),dob=COALESCE(%s::date,dob),gender=COALESCE(NULLIF(%s,''),gender),mobile=COALESCE(NULLIF(%s,''),mobile),email=COALESCE(NULLIF(%s,''),email),aadhar=COALESCE(NULLIF(%s,''),aadhar),address=COALESCE(NULLIF(%s,''),address),course=COALESCE(NULLIF(%s,''),course),subject=COALESCE(NULLIF(%s,''),subject),university=COALESCE(NULLIF(%s,''),university),batch=COALESCE(NULLIF(%s,''),batch),enroll_no=COALESCE(NULLIF(%s,''),enroll_no),roll_no=COALESCE(NULLIF(%s,''),roll_no),adm_date=COALESCE(%s::date,adm_date),remarks=COALESCE(NULLIF(%s,''),remarks),total_fee=CASE WHEN %s>0 THEN %s ELSE total_fee END,univ_fee=CASE WHEN %s>0 THEN %s ELSE univ_fee END,import_key=%s,status=COALESCE(status,'Active') WHERE id=%s AND tenant_id=%s""",
                      (d['external_id'],d['name'],d['father'],d['mother'],d['dob'],d['gender'],d['mobile'],d['email'],d['aadhar'],d['address'],d['course'],d['subject'],d['university'],d['batch'],d['enroll_no'],d['roll_no'],d['adm_date'],d['remarks'],d['total_fee'],d['total_fee'],d['univ_fee'],d['univ_fee'],imp_key,st['id'],tid), commit=True)
                    # a blank cell keeps what is already saved (address, mobile ... added in the software are not wiped);
                    # a blank Total Fee / Univ Fee cell must not wipe the fees; with a fee structure the totals come from its components
                    if q("SELECT 1 FROM fee_installments WHERE student_id=%s LIMIT 1", (st['id'],), one=True): refresh_student_fee_total(st['id'])
                    if q("SELECT 1 FROM university_payables WHERE student_id=%s LIMIT 1", (st['id'],), one=True): refresh_student_univ_fee(st['id'])
                    stats['students_updated'] += 1
                else:
                    new_student = q_ret("""INSERT INTO students (tenant_id,created_by,session_id,external_id,name,father,mother,dob,gender,mobile,email,aadhar,address,course,subject,university,batch,enroll_no,roll_no,adm_date,remarks,total_fee,paid,univ_fee,import_key,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,'Active') RETURNING id""",
                      (tid,uid,active_sess['id'] if active_sess else None,d['external_id'],d['name'],d['father'],d['mother'],d['dob'],d['gender'],d['mobile'],d['email'],d['aadhar'],d['address'],d['course'],d['subject'],d['university'],d['batch'],d['enroll_no'],d['roll_no'],d['adm_date'],d['remarks'],d['total_fee'],d['univ_fee'],imp_key))
                    if new_student: assign_student_code(new_student['id']); ensure_phd_tracking(new_student['id'])
                    stats['students_created'] += 1
            except Exception as row_ex:
                get_db().rollback()
                errors.append({'sheet':'Students','row':idx,'error':str(row_ex)[:180]})
                continue

        for idx, raw in enumerate(fee_structure_rows, start=2):
            try:
                st = find_student_for_import(raw)
                amount = parse_amount(first_val(raw,'Amount','Decided Amount','Fee Amount','Student Decided Fee','Total Fee'))
                fee_type = clean_fee_type(first_val(raw,'Fee Type','Type'))
                if not st or amount <= 0:
                    errors.append({'sheet':'Student Fee Structure','row':idx,'error':'Valid existing student and amount required'}); continue
                if is_duplicate_fee_structure(st['id'], fee_type, amount):
                    stats['duplicates_skipped'] += 1
                    continue
                try:
                    q("INSERT INTO fee_types (tenant_id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (tid,fee_type), commit=True)
                except Exception:
                    pass
                q_ret("INSERT INTO fee_installments (tenant_id,student_id,created_by,amount,fee_type,due_date,remarks,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (tid,st['id'],uid,amount,fee_type,parse_date_value(first_val(raw,'Due Date','Date')),first_val(raw,'Remarks','Remark'),'Pending'))
                q("UPDATE students SET total_fee=COALESCE((SELECT SUM(amount) FROM fee_installments WHERE student_id=%s AND tenant_id=%s),0) WHERE id=%s AND tenant_id=%s", (st['id'],tid,st['id'],tid), commit=True)
                stats['fee_structures'] += 1
            except Exception as ex:
                get_db().rollback()
                errors.append({'sheet':'Student Fee Structure','row':idx,'error':str(ex)[:180]})

        for idx, raw in enumerate(fee_rows, start=2):
            try:
                st = find_student_for_import(raw)
                amount = parse_amount(first_val(raw,'Amount','Received Amount','Payment Amount','Fee Received'))
                if not st or amount <= 0:
                    errors.append({'sheet':'Student Payments','row':idx,'error':'Valid existing student and amount required'}); continue
                fee_type = clean_fee_type(first_val(raw,'Fee Type','Type'))
                pay_mode = first_val(raw,'Payment Mode','Mode','Pay Mode') or 'Cash'
                ref_no = first_val(raw,'Ref No / UTR','UTR','Ref No')
                pay_date = parse_date_value(first_val(raw,'Payment Date','Receiving Date','Reciving Date','Date')) or date.today().isoformat()
                remarks = first_val(raw,'Remarks','Remark')
                if is_duplicate_student_payment(st['id'], amount, pay_date, pay_mode, fee_type, ref_no, remarks):
                    stats['duplicates_skipped'] += 1
                    continue
                # put the payment against the student's fee component of the same type that still has a balance,
                # so that component shows Paid / Pending correctly (Document Fee paid -> Document Fee component Paid)
                inst = q("""SELECT fi.id, fi.amount, COALESCE((SELECT SUM(amount) FROM fee_payments fp WHERE fp.installment_id=fi.id),0) AS got
                             FROM fee_installments fi WHERE fi.student_id=%s
                               AND TRIM(REGEXP_REPLACE(LOWER(COALESCE(fi.fee_type,'')), '\\s*fees?\\y', '', 'g'))
                                   = TRIM(REGEXP_REPLACE(LOWER(COALESCE(%s,'')), '\\s*fees?\\y', '', 'g'))
                             ORDER BY (fi.amount - COALESCE((SELECT SUM(amount) FROM fee_payments fp WHERE fp.installment_id=fi.id),0)) <= 0,
                                      fi.due_date NULLS LAST, fi.id LIMIT 1""", (st['id'], fee_type), one=True)
                inst_id = inst['id'] if inst and float(inst['amount'] or 0) > float(inst['got'] or 0) else None
                q_ret("INSERT INTO fee_payments (tenant_id,student_id,recorded_by,amount,fee_type,pay_mode,ref_no,pay_date,remarks,account_bucket,installment_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (tid,st['id'],uid,amount,fee_type,pay_mode,ref_no,pay_date,remarks,'student_receivable',inst_id))
                if inst_id:
                    q("""UPDATE fee_installments SET status=CASE WHEN COALESCE((SELECT SUM(amount) FROM fee_payments WHERE installment_id=%s),0) >= amount
                                 THEN 'Paid' ELSE 'Pending' END WHERE id=%s""", (inst_id, inst_id), commit=True)
                q("UPDATE students SET paid=COALESCE((SELECT SUM(amount) FROM fee_payments WHERE student_id=%s AND tenant_id=%s),0) WHERE id=%s AND tenant_id=%s", (st['id'],tid,st['id'],tid), commit=True)
                stats['student_payments'] += 1
            except Exception as ex:
                get_db().rollback()
                errors.append({'sheet':'Student Payments','row':idx,'error':str(ex)[:180]})

        for idx, raw in enumerate(univ_rows, start=2):
            try:
                st = find_student_for_import(raw)
                payable = parse_amount(first_val(raw,'Payable Amount','University Payable','Decided for University','University Decided Fee','Univ Fee'))
                paid = parse_amount(first_val(raw,'Paid Amount','University Paid','Paid'))
                if not st or (payable <= 0 and paid <= 0):
                    errors.append({'sheet':'University Payments','row':idx,'error':'Valid existing student and payable/paid amount required'}); continue
                if payable < 0: payable = 0
                status = 'Paid' if payable > 0 and paid >= payable else ('Partial' if paid > 0 else 'Pending')
                fee_type = clean_fee_type(first_val(raw,'Fee Type','University Fee Type'))
                pay_date = parse_date_value(first_val(raw,'Payment Date','Paid Date'))
                pay_mode = first_val(raw,'Payment Mode','Mode','Pay Mode')
                ref_no = first_val(raw,'Ref No / UTR','UTR','Ref No')
                remarks = first_val(raw,'Remarks','Remark')
                if is_duplicate_university_payment(st['id'], payable, paid, pay_date, pay_mode, fee_type, ref_no, remarks):
                    stats['duplicates_skipped'] += 1
                    continue
                q_ret("INSERT INTO university_payables (tenant_id,student_id,created_by,university,student,amount,paid_amount,fee_type,due_date,paid_date,pay_mode,ref_no,status,remarks) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (tid,st['id'],uid,st.get('university'),st.get('name'),payable,paid,fee_type,parse_date_value(first_val(raw,'Due Date')),pay_date,pay_mode,ref_no,status,remarks))
                q(RECONCILE_UNIV_ENTRIES_SQL, commit=True)
                refresh_student_univ_fee(st['id'])
                stats['university_payments'] += 1
            except Exception as ex:
                get_db().rollback()
                errors.append({'sheet':'University Payments','row':idx,'error':str(ex)[:180]})

        for idx, raw in enumerate(associate_rows, start=2):
            try:
                name = first_val(raw,'Associate Name','Mediator Name','Mediator','Name')
                decided = parse_amount(first_val(raw,'Decided Amount','Amount','Associate Amount'))
                paid = parse_amount(first_val(raw,'Paid Amount','Paid'))
                student_name = first_val(raw,'Student Name','Student')
                if not name or decided <= 0:
                    errors.append({'sheet':'Associates','row':idx,'error':'Associate name and decided amount required'}); continue
                work_done = first_val(raw,'Work Done','Work') or 'Admission'
                if is_duplicate_associate(name, student_name, work_done, decided):
                    stats['duplicates_skipped'] += 1
                    continue
                parent = q_ret("INSERT INTO associates (tenant_id,created_by,name,phone,student,work_done,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s) RETURNING id",
                      (tid,uid,name,first_val(raw,'Phone','Mobile'),student_name,work_done,decided,parse_date_value(first_val(raw,'Decided Date','Date')),first_val(raw,'Payment Mode','Mode') or 'Cash',first_val(raw,'UTR','Ref No / UTR'), 'Pending', first_val(raw,'Remarks','Notes')))
                if paid > 0 and parent:
                    q_ret("INSERT INTO associates (tenant_id,created_by,parent_id,name,phone,student,work_done,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (tid,uid,parent['id'],name,first_val(raw,'Phone','Mobile'),student_name,work_done,paid,parse_date_value(first_val(raw,'Payment Date','Paid Date')),first_val(raw,'Payment Mode','Mode') or 'Cash',first_val(raw,'UTR','Ref No / UTR'),'Paid',first_val(raw,'Remarks','Notes')))
                    q("UPDATE associates SET paid_amount=%s,status=%s WHERE id=%s AND tenant_id=%s", (paid,'Paid' if paid>=decided else 'Partial',parent['id'],tid), commit=True)
                stats['associates'] += 1
            except Exception as ex:
                get_db().rollback()
                errors.append({'sheet':'Associates','row':idx,'error':str(ex)[:180]})

        for idx, raw in enumerate(reference_rows, start=2):
            try:
                name = first_val(raw,'Reference Name','Provider Name','Provider','Reference','Name')
                decided = parse_amount(first_val(raw,'Decided Amount','Amount','Reference Amount'))
                paid = parse_amount(first_val(raw,'Paid Amount','Paid'))
                student_name = first_val(raw,'Student Name','Student')
                if not name or not student_name:
                    errors.append({'sheet':'References','row':idx,'error':'Reference name and student required'}); continue
                university = first_val(raw,'University')
                if is_duplicate_reference(name, student_name, university, decided):
                    stats['duplicates_skipped'] += 1
                    continue
                parent = q_ret("INSERT INTO references_ (tenant_id,created_by,name,phone,student,university,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s) RETURNING id",
                      (tid,uid,name,first_val(raw,'Phone','Mobile'),student_name,university,decided,parse_date_value(first_val(raw,'Decided Date','Date')),first_val(raw,'Payment Mode','Mode') or 'Cash',first_val(raw,'UTR','Ref No / UTR'),'Pending',first_val(raw,'Remarks','Notes')))
                if paid > 0 and parent:
                    q_ret("INSERT INTO references_ (tenant_id,created_by,parent_id,name,phone,student,university,amount,paid_amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s,%s) RETURNING id",
                      (tid,uid,parent['id'],name,first_val(raw,'Phone','Mobile'),student_name,university,paid,parse_date_value(first_val(raw,'Payment Date','Paid Date')),first_val(raw,'Payment Mode','Mode') or 'Cash',first_val(raw,'UTR','Ref No / UTR'),'Paid',first_val(raw,'Remarks','Notes')))
                    q("UPDATE references_ SET paid_amount=%s,status=%s WHERE id=%s AND tenant_id=%s", (paid,'Paid' if paid>=decided else 'Partial',parent['id'],tid), commit=True)
                stats['references'] += 1
            except Exception as ex:
                get_db().rollback()
                errors.append({'sheet':'References','row':idx,'error':str(ex)[:180]})

        if sys.modules.get('khata'):
            sys.modules['khata'].import_extra(tid, uid, sheets, stats, errors)
        get_db().commit()
    except Exception as ex:
        get_db().rollback()
        return jsonify({'error':str(ex)[:220], 'stats':stats, 'errors':errors}), 500

    log_action('Import','Multi',None,json.dumps(stats))
    if sys.modules.get('khata'): sys.modules['khata'].link_records()
    return jsonify({'success':sum(stats.values()), 'stats':stats, 'errors':errors})

@app.route('/api/import/students', methods=['POST'])
@login_required
@require_perm('can_add_student')
def import_students():
    rows=request.json or []
    if not isinstance(rows,list): return jsonify({'error':'Invalid import data'}),400
    uid=session['user_id']; tid=current_tenant_id(); ok=0; errors=[]; dup=0
    for i,d in enumerate(rows, start=1):
        try:

            # Row-wise payment import: copied fee receiving detail sheets usually have one payment per row.
            row_name = d.get('name') or d.get('student_name') or d.get('student')
            row_amount = parse_amount(d.get('amount') or d.get('payment_amount') or d.get('received_amount') or d.get('fee_received'))
            row_date = parse_date_value(d.get('payment_date') or d.get('date') or d.get('pay_date'))
            if row_name and row_amount > 0 and (not d.get('father') or not d.get('mobile')):
                st = q("SELECT * FROM students WHERE tenant_id=%s AND LOWER(name)=LOWER(%s) ORDER BY id DESC LIMIT 1", (tid,row_name), one=True)
                if not st:
                    errors.append({'row':i,'error':f'Student not found for payment row: {row_name}'}); continue
                if q("SELECT 1 FROM fee_payments WHERE tenant_id=%s AND student_id=%s AND amount=%s AND pay_date IS NOT DISTINCT FROM %s::date LIMIT 1", (tid,st['id'],row_amount,row_date or date.today().isoformat()), one=True):
                    dup+=1; continue  # same payment already imported earlier
                q_ret("INSERT INTO fee_payments (tenant_id,student_id,recorded_by,amount,fee_type,pay_mode,ref_no,pay_date,remarks,account_bucket) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (tid,st['id'],uid,row_amount,d.get('fee_type') or 'Imported Payment',d.get('payment_mode') or d.get('mode') or d.get('pay_mode') or 'Cash',d.get('ref_no') or d.get('utr') or d.get('utr_no') or '',row_date or date.today().isoformat(),d.get('remarks') or d.get('remark') or '', 'student_receivable'))
                q("UPDATE students SET paid=COALESCE(paid,0)+%s WHERE id=%s AND tenant_id=%s", (row_amount,st['id'],tid), commit=True)
                univ_paid_row=parse_amount(d.get('university_paid') or d.get('univ_paid'))
                if univ_paid_row>0:
                    q_ret("INSERT INTO university_payables (tenant_id,student_id,created_by,university,student,amount,paid_amount,fee_type,paid_date,pay_mode,ref_no,status,remarks) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (tid,st['id'],uid,st.get('university'),st.get('name'),parse_amount(d.get('university_payable') or d.get('univ_fee') or st.get('univ_fee')),univ_paid_row,d.get('university_fee_type') or 'Tuition',row_date,d.get('payment_mode') or d.get('mode') or 'Cash',d.get('ref_no') or d.get('utr') or '', 'Pending', d.get('university_remarks') or d.get('remarks') or 'Imported'))
                ok+=1
                continue
            if not d.get('name'):
                errors.append({'row':i,'error':'Required fields missing'}); continue
            # same name + father + (mobile or enrollment) already present -> skip, so re-importing a file does not duplicate students
            if q("""SELECT 1 FROM students WHERE tenant_id=%s AND LOWER(TRIM(name))=LOWER(TRIM(%s)) AND LOWER(TRIM(COALESCE(father,'')))=LOWER(TRIM(COALESCE(%s,'')))
                   AND ((COALESCE(%s,'')<>'' AND mobile=%s) OR (COALESCE(%s,'')<>'' AND enroll_no=%s) OR (COALESCE(%s,'')='' AND COALESCE(%s,'')='')) LIMIT 1""",
                 (tid,d.get('name'),d.get('father'),d.get('mobile') or '',d.get('mobile') or '',d.get('enroll_no') or '',d.get('enroll_no') or '',d.get('mobile') or '',d.get('enroll_no') or ''), one=True):
                dup+=1; continue
            student_total=parse_amount(d.get('total_fee'))
            legacy_paid=parse_amount(d.get('paid'))
            univ_fee=parse_amount(d.get('univ_fee'))
            row=q_ret("""INSERT INTO students (tenant_id,created_by,session_id,name,father,mother,dob,gender,mobile,email,aadhar,address,course,subject,university,batch,enroll_no,roll_no,adm_date,remarks,total_fee,paid,univ_fee,pay_mode,utr,doc_notes,status) VALUES (%s,%s,(SELECT id FROM academic_sessions WHERE is_active=TRUE AND tenant_id=%s LIMIT 1),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (tid,uid,tid,d.get('name'),d.get('father'),d.get('mother'),parse_date_value(d.get('dob')),d.get('gender'),d.get('mobile'),d.get('email'),d.get('aadhar'),d.get('address'),d.get('course'),d.get('subject'),d.get('university'),d.get('batch'),d.get('enroll_no'),d.get('roll_no'),parse_date_value(d.get('adm_date')),d.get('remarks') or d.get('student_remarks'),student_total,legacy_paid,univ_fee,d.get('pay_mode'),d.get('utr'),d.get('doc_notes'),'Active'))
            sid=row['id']
            assign_student_code(sid); ensure_phd_tracking(sid)
            student_payments=collect_numbered_payments(d,'pay',5,d.get('fee_type') or 'Initial Payment',d.get('pay_mode') or 'Cash') or parse_payment_entries(d.get('student_payments') or d.get('fee_payments'), d.get('fee_type') or 'Initial Payment', d.get('pay_mode') or 'Cash')
            if not student_payments and legacy_paid>0:
                student_payments=[{'date':parse_date_value(d.get('payment_date')) or date.today().isoformat(),'fee_type':d.get('fee_type') or 'Initial Payment','amount':legacy_paid,'mode':d.get('pay_mode') or 'Cash','ref':d.get('utr') or '','remarks':d.get('student_fee_remarks') or d.get('remarks') or 'Imported'}]
            paid_total=0
            for pay in student_payments:
                paid_total += pay['amount']
                q_ret("INSERT INTO fee_payments (tenant_id,student_id,recorded_by,amount,fee_type,pay_mode,ref_no,pay_date,remarks,account_bucket) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (tid,sid,uid,pay['amount'],pay['fee_type'],pay['mode'],pay['ref'],pay['date'] or date.today().isoformat(),pay['remarks'],'student_receivable'))
            if paid_total and paid_total != legacy_paid:
                q("UPDATE students SET paid=%s WHERE id=%s AND tenant_id=%s", (paid_total,sid,tid), commit=True)
            univ_entries=collect_numbered_university_payments(d,'univ_pay',5,d.get('university_fee_type') or 'Tuition',d.get('univ_pay_mode') or d.get('pay_mode') or 'Cash') or parse_university_entries(d.get('university_payments') or d.get('univ_payments'), d.get('university_fee_type') or 'Tuition', d.get('univ_pay_mode') or d.get('pay_mode') or 'Cash')
            legacy_univ_paid=parse_amount(d.get('univ_paid'))
            if not univ_entries and (univ_fee>0 or legacy_univ_paid>0):
                univ_entries=[{'date':parse_date_value(d.get('univ_payment_date')),'fee_type':d.get('university_fee_type') or 'Tuition','payable':univ_fee,'paid':legacy_univ_paid,'mode':d.get('univ_pay_mode') or d.get('pay_mode') or 'Cash','ref':d.get('univ_ref') or '','remarks':d.get('university_remarks') or 'Imported from student sheet'}]
            for up in univ_entries:
                status='Paid' if up['payable']>0 and up['paid']>=up['payable'] else 'Pending'
                q_ret("INSERT INTO university_payables (tenant_id,student_id,created_by,university,student,amount,paid_amount,fee_type,paid_date,pay_mode,ref_no,status,remarks) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (tid,sid,uid,d.get('university'),d.get('name'),up['payable'] or univ_fee,up['paid'],up['fee_type'],up['date'],up['mode'],up['ref'],status,up['remarks']))
            assoc_amt=parse_amount(d.get('associate_amount'))
            if d.get('associate_name') and assoc_amt>0:
                q_ret("INSERT INTO associates (tenant_id,created_by,name,phone,student,work_done,amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (tid,uid,d.get('associate_name'),d.get('associate_phone'),d.get('name'),d.get('associate_work') or 'Admission',assoc_amt,parse_date_value(d.get('associate_pay_date')),d.get('associate_pay_mode') or 'Cash',d.get('associate_utr') or '',d.get('associate_status') or 'Paid',d.get('associate_remarks') or 'Imported'))
            ref_amt=parse_amount(d.get('reference_amount'))
            if d.get('reference_name') and ref_amt>0:
                q_ret("INSERT INTO references_ (tenant_id,created_by,name,phone,student,university,amount,pay_date,pay_mode,utr,status,notes) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (tid,uid,d.get('reference_name'),d.get('reference_phone'),d.get('name'),d.get('university'),ref_amt,parse_date_value(d.get('reference_pay_date')),d.get('reference_pay_mode') or 'Cash',d.get('reference_utr') or '',d.get('reference_status') or 'Paid',d.get('reference_remarks') or 'Imported'))
            ok+=1
        except Exception as ex:
            get_db().rollback(); errors.append({'row':i,'error':str(ex)[:180]})
    get_db().commit()
    try: q(RECONCILE_UNIV_ENTRIES_SQL, commit=True)
    except Exception: get_db().rollback()
    log_action('Import','Students',None,f'{ok} rows')
    return jsonify({'success':ok,'errors':errors,'stats':{'duplicates_skipped':dup}})

if __name__ == '__main__':
    port = int(os.environ.get('PORT',5000))
    print(f"\n{'='*50}\n  Sky Eduworld Phase 2\n  URL: http://localhost:{port}\n  First-run admin password: see the FIRST-RUN SETUP log above (or ADMIN_BOOTSTRAP_PASSWORD)\n{'='*50}\n")
    app.run(host='0.0.0.0', port=port, debug=os.environ.get('FLASK_ENV')=='development')






























