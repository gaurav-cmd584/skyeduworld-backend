"""announcements.py — notices from the institute to staff, students and partners,
and from the software owner to every client."""
import sys
from datetime import date
from flask import Blueprint, request, jsonify, session

core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    core = _main if (_main is not None and hasattr(_main, 'q')) else __import__('app')
q, q_ret, serialize = core.q, core.q_ret, core.serialize
ann_bp = Blueprint('announcements', __name__)
AUDIENCES = ('staff', 'students', 'partners', 'clients')


def ensure_schema():
    try:
        q("""CREATE TABLE IF NOT EXISTS announcements (id SERIAL PRIMARY KEY, tenant_id INTEGER, title TEXT NOT NULL, body TEXT,
             audience TEXT DEFAULT 'staff', pinned BOOLEAN DEFAULT FALSE, starts_on DATE DEFAULT CURRENT_DATE, expires_on DATE,
             created_by INTEGER, created_by_name TEXT, created_at TIMESTAMP DEFAULT NOW())""", commit=True)
        q("CREATE INDEX IF NOT EXISTS idx_ann_tenant ON announcements(tenant_id)", commit=True)
    except Exception as ex:
        core.get_db().rollback(); print('announcements schema skipped:', ex)


with core.app.app_context():
    ensure_schema()

ACTIVE = "COALESCE(starts_on, CURRENT_DATE) <= CURRENT_DATE AND (expires_on IS NULL OR expires_on >= CURRENT_DATE)"


def _aud(v):
    items = v if isinstance(v, list) else str(v or '').split(',')
    return ','.join(a for a in AUDIENCES if a in [str(x).strip() for x in items])


def _for(tid, audience):
    """Active notices for one audience of one client (plus owner notices to all clients for staff)."""
    sql = f"""SELECT id, title, body, pinned, starts_on, expires_on, created_at, created_by_name, (tenant_id IS DISTINCT FROM %s) AS from_provider
              FROM announcements WHERE {ACTIVE} AND ((tenant_id=%s AND (',' || audience || ',') LIKE %s)"""
    params = [tid, tid, f'%,{audience},%']
    if audience == 'staff':
        sql += " OR (',' || audience || ',') LIKE '%%,clients,%%'"
    sql += ") ORDER BY pinned DESC, created_at DESC LIMIT 30"
    return [serialize(r) for r in q(sql, params)]


@ann_bp.route('/api/announcements', methods=['GET', 'POST'])
@core.login_required
def staff_announcements():
    tid = core.current_tenant_id()
    if request.method == 'POST':
        if not core.is_admin():
            return jsonify({'error': 'Only an Admin can post announcements.'}), 403
        d = request.json or {}
        title = (d.get('title') or '').strip()[:200]
        aud = _aud(d.get('audience'))
        if 'clients' in aud and not core.is_super_admin():
            aud = _aud([a for a in aud.split(',') if a != 'clients'])
        if not title:
            return jsonify({'error': 'Title is required'}), 400
        if not aud:
            return jsonify({'error': 'Choose who should see it'}), 400
        me = q("SELECT full_name FROM users WHERE id=%s", (session['user_id'],), one=True) or {}
        vals = (title, (d.get('body') or '').strip()[:4000], aud, bool(d.get('pinned')), core.parse_date_value(d.get('starts_on')) or date.today().isoformat(),
                core.parse_date_value(d.get('expires_on')))
        if d.get('id'):
            r = q_ret("""UPDATE announcements SET title=%s, body=%s, audience=%s, pinned=%s, starts_on=%s, expires_on=%s
                         WHERE id=%s AND tenant_id=%s RETURNING id""", vals + (int(d['id']), tid))
            if not r:
                return jsonify({'error': 'Announcement not found'}), 404
        else:
            r = q_ret("""INSERT INTO announcements (tenant_id,title,body,audience,pinned,starts_on,expires_on,created_by,created_by_name)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", (tid,) + vals + (session['user_id'], me.get('full_name')))
            if 'students' in aud and d.get('notify_students'):
                try:
                    q("""INSERT INTO student_notifications (tenant_id, student_id, title, message)
                         SELECT tenant_id, id, %s, %s FROM students WHERE tenant_id=%s AND student_password IS NOT NULL""",
                      ('Announcement: ' + title, (d.get('body') or '')[:500], tid), commit=True)
                except Exception:
                    core.get_db().rollback()
        core.log_action('Add' if not d.get('id') else 'Edit', 'Announcement', r['id'], title)
        return jsonify({'success': True, 'id': r['id']}), 201
    if request.args.get('active') == '1':
        return jsonify(_for(tid, 'staff'))
    rows = q("SELECT * FROM announcements WHERE tenant_id=%s ORDER BY pinned DESC, created_at DESC LIMIT 200", (tid,))
    out = []
    for r in rows:
        sr = serialize(r)
        sr['is_active'] = (not r['starts_on'] or r['starts_on'] <= date.today()) and (not r['expires_on'] or r['expires_on'] >= date.today())
        out.append(sr)
    return jsonify(out)


@ann_bp.route('/api/announcements/<int:aid>', methods=['DELETE'])
@core.login_required
def delete_announcement(aid):
    if not core.is_admin():
        return jsonify({'error': 'Only an Admin can delete announcements.'}), 403
    r = q_ret("DELETE FROM announcements WHERE id=%s AND tenant_id=%s RETURNING id", (aid, core.current_tenant_id()))
    if not r:
        return jsonify({'error': 'Announcement not found'}), 404
    return jsonify({'success': True})


@ann_bp.route('/api/student/announcements')
def student_announcements():
    sid = session.get('student_id')
    if not sid:
        return jsonify({'error': 'Not signed in'}), 401
    st = q("SELECT tenant_id, student_session_token FROM students WHERE id=%s", (sid,), one=True)
    if not st or st.get('student_session_token') != session.get('student_session_token'):
        return jsonify({'error': 'Not signed in'}), 401
    return jsonify(_for(st['tenant_id'], 'students'))


@ann_bp.route('/api/partner/announcements')
def partner_announcements():
    pid = session.get('partner_id')
    if not pid:
        return jsonify({'error': 'Not signed in'}), 401
    p = q("SELECT * FROM partners WHERE id=%s", (pid,), one=True)
    if not p or not p.get('is_active') or p.get('partner_session_token') != session.get('partner_session_token'):
        return jsonify({'error': 'Not signed in'}), 401
    ex = sys.modules.get('extras')
    if ex and hasattr(ex, 'partner_perms') and not ex.partner_perms(p)['view_announcements']:
        return jsonify([])
    return jsonify(_for(p['tenant_id'], 'partners'))
