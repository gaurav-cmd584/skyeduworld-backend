"""address_print.py — postal addresses of University Mediators, Admission Providers and students, and A4 address
slips (with cut lines) to paste on the envelopes in which documents are sent.

Who gets the envelope:
  * Students page      -> the student, or the student's Admission Provider / University Mediator
  * Document Register  -> Student -> University documents go to the Mediator; University -> Student documents to the Provider
  * Mediators & Providers page -> the chosen parties
Recipients are grouped: one slip per person, listing the students / documents inside."""
import re, sys, html as htmlmod
from flask import Blueprint, request, jsonify, session
from psycopg2.extras import Json

core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    core = _main if (_main is not None and hasattr(_main, 'q')) else __import__('app')
q, q_ret, serialize = core.q, core.q_ret, core.serialize
ap_bp = Blueprint('address_print', __name__)

KIND_PERM = {'Mediator': ('can_view_associates', 'can_manage_associates'), 'Provider': ('can_view_references', 'can_manage_references')}
KIND_TABLE = {'Mediator': 'associates', 'Provider': 'references_'}
KIND_LABEL = {'Mediator': 'University Mediator', 'Provider': 'Admission Provider'}
LAYOUTS = {'a4_1': ('1 address per A4 page (large)', 1, 1, 22), 'a4_2': ('2 addresses per A4 page', 1, 2, 17),
           'a4_4': ('4 addresses per A4 page', 2, 2, 13), 'a4_8': ('8 addresses per A4 page (labels)', 2, 4, 11)}


def ensure_schema():
    for sql in ["ALTER TABLE parties ADD COLUMN IF NOT EXISTS address TEXT",
                "ALTER TABLE parties ADD COLUMN IF NOT EXISTS contact_person TEXT",
                """CREATE TABLE IF NOT EXISTS address_settings (tenant_id INTEGER PRIMARY KEY, data JSONB NOT NULL DEFAULT '{}'::jsonb,
                       updated_at TIMESTAMP DEFAULT NOW())"""]:
        try:
            q(sql, commit=True)
        except Exception as ex:
            core.get_db().rollback(); print('address print schema skipped:', str(ex)[:120])


with core.app.app_context():
    ensure_schema()


def _h(v):
    return htmlmod.escape(str(v or ''))


def _tid():
    return core.current_tenant_id()


def _can(perm):
    return core.is_super_admin() or core.has_any_perm(perm)


def _kinds_visible():
    return [k for k, (vp, mp) in KIND_PERM.items() if _can(vp) or _can(mp)]


def _student_ok(sid):
    fs, fp = core.student_filter(session['user_id'], 's')
    return q(f"SELECT s.id, s.name, s.father, s.mobile, s.address, s.course, s.university, s.enroll_no, s.student_code FROM students s WHERE s.id=%s {fs}",
             [sid] + list(fp), one=True)


def _party(pid):
    p = q("SELECT * FROM parties WHERE id=%s AND tenant_id=%s", (pid, _tid()), one=True)
    if p and p['kind'] in _kinds_visible():
        return p
    return None


def student_party(sid, kind):
    """The student's Mediator / Provider as a parties row (or {'name': ...} when only a name is known)."""
    table = KIND_TABLE[kind]
    try:
        r = q(f"SELECT party_id, name FROM {table} WHERE student_id=%s AND parent_id IS NULL ORDER BY (party_id IS NULL), id LIMIT 1", (sid,), one=True)
    except Exception:
        core.get_db().rollback(); r = None
    name = r and r.get('name')
    if r and r.get('party_id'):
        p = q("SELECT * FROM parties WHERE id=%s AND tenant_id=%s", (r['party_id'], _tid()), one=True)
        if p:
            return p
    if not name and kind == 'Provider':
        try:
            pt = q("SELECT pt.name FROM students s JOIN partners pt ON pt.id=s.partner_id WHERE s.id=%s AND pt.kind='reference'", (sid,), one=True)
            name = pt and pt['name']
        except Exception:
            core.get_db().rollback()
    if name:
        p = q("SELECT * FROM parties WHERE tenant_id=%s AND kind=%s AND LOWER(name)=LOWER(%s)", (_tid(), kind, name.strip()), one=True)
        return p or {'name': name}
    return None


def get_settings():
    t = q("SELECT name, billing_address FROM tenants WHERE id=%s", (_tid(),), one=True) or {}
    row = q("SELECT data FROM address_settings WHERE tenant_id=%s", (_tid(),), one=True)
    data = {'sender': '\n'.join(x for x in [t.get('name'), t.get('billing_address')] if x), 'layout': 'a4_2', 'show_phone': True, 'show_sender': True}
    if row and row.get('data'):
        data.update(row['data'])
    return data


# --------------------------------------------------------------------------- routes
@ap_bp.route('/api/address-print/settings', methods=['GET', 'PUT'])
@core.login_required
def settings():
    if request.method == 'GET':
        out = get_settings()
        out['layouts'] = [{'key': k, 'label': v[0]} for k, v in LAYOUTS.items()]
        return jsonify(out)
    d = request.json or {}
    cur = get_settings()
    cur['sender'] = str(d.get('sender') if 'sender' in d else cur.get('sender') or '')[:600]
    if d.get('layout') in LAYOUTS:
        cur['layout'] = d['layout']
    for k in ('show_phone', 'show_sender'):
        if k in d:
            cur[k] = bool(d[k])
    q("""INSERT INTO address_settings (tenant_id, data) VALUES (%s,%s) ON CONFLICT (tenant_id) DO UPDATE SET data=EXCLUDED.data, updated_at=NOW()""",
      (_tid(), Json(cur)), commit=True)
    return jsonify({'success': True})


def _party_out(p, items=None):
    return {'type': 'party', 'id': p['id'], 'kind': p['kind'], 'role': KIND_LABEL.get(p['kind'], p['kind']), 'name': p['name'],
            'contact_person': p.get('contact_person') or '', 'phone': p.get('phone') or '', 'address': p.get('address') or '',
            'items': items or [], 'can_edit': _can(KIND_PERM[p['kind']][1])}


@ap_bp.route('/api/address-print/recipients', methods=['POST'])
@core.login_required
def recipients():
    """Who gets the envelope. {source: students|docs|parties, ids, to: student|provider|mediator|auto}"""
    d = request.json or {}
    src, to = d.get('source'), d.get('to') or 'auto'
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()][:500]
    out, by_party, problems = [], {}, []

    def add_party(p, item):
        if p.get('id'):
            if p['id'] not in by_party:
                by_party[p['id']] = _party_out(p); out.append(by_party[p['id']])
            if item and item not in by_party[p['id']]['items']:
                by_party[p['id']]['items'].append(item)
        else:
            problems.append(f'{p["name"]} ({item}) is not in the Mediators & Providers list: add them there to keep the address')

    if src == 'parties':
        for pid in ids:
            p = _party(pid)
            if p:
                add_party(p, None)
    elif src in ('students', 'docs'):
        rows = []
        if src == 'students':
            for sid in ids:
                s = _student_ok(sid)
                if s:
                    rows.append((s, s['name'], None))
        else:
            for did in ids:
                doc = q("SELECT id, student_id, student, doc_type, direction FROM documents WHERE id=%s AND tenant_id=%s", (did, _tid()), one=True)
                if not doc or not doc.get('student_id'):
                    if doc:
                        problems.append(f'{doc["doc_type"]} of {doc["student"]} is not linked to a student record')
                    continue
                s = _student_ok(doc['student_id'])
                if s:
                    rows.append((s, f'{s["name"]}: {doc["doc_type"]}', doc.get('direction')))
        for s, item, direction in rows:
            who = to
            if who == 'auto':
                who = 'mediator' if direction == 'to_university' else 'provider'
            if who == 'student':
                out.append({'type': 'student', 'id': s['id'], 'role': 'Student', 'name': s['name'], 'contact_person': '',
                            'phone': s.get('mobile') or '', 'address': s.get('address') or '', 'items': [] if src == 'students' else [item.split(': ', 1)[-1]],
                            'can_edit': bool(_can('can_edit_student'))})
                continue
            kind = 'Mediator' if who == 'mediator' else 'Provider'
            if kind not in _kinds_visible():
                return jsonify({'error': f'You do not have permission to see {KIND_LABEL[kind]}s'}), 403
            p = student_party(s['id'], kind)
            if not p:
                problems.append(f'{s["name"]} has no {KIND_LABEL[kind]}')
                continue
            add_party(p, item)
    else:
        return jsonify({'error': 'Unknown source'}), 400
    return jsonify({'recipients': out, 'problems': problems})


@ap_bp.route('/api/address-print/address', methods=['PUT'])
@core.login_required
def save_address():
    """Save the postal address of one recipient from the print window: {type: party|student, id, address, contact_person}"""
    d = request.json or {}
    addr = re.sub(r'\n{3,}', '\n\n', str(d.get('address') or '').replace('\r', '')).strip()[:600]
    try:
        rid = int(d.get('id'))
    except Exception:
        return jsonify({'error': 'Invalid record'}), 400
    if d.get('type') == 'party':
        p = _party(rid)
        if not p:
            return jsonify({'error': 'Not found'}), 404
        if not _can(KIND_PERM[p['kind']][1]):
            return jsonify({'error': 'You do not have permission to edit this party.'}), 403
        cp = str(d.get('contact_person') if 'contact_person' in d else p.get('contact_person') or '').strip()[:120] or None
        q("UPDATE parties SET address=%s, contact_person=%s WHERE id=%s", (addr or None, cp, rid), commit=True)
        core.log_action('Edit', 'Party', rid, f'Address of {p["name"]}')
        return jsonify({'success': True})
    if d.get('type') == 'student':
        if not _can('can_edit_student'):
            return jsonify({'error': 'You do not have permission to edit students.'}), 403
        s = _student_ok(rid)
        if not s:
            return jsonify({'error': 'Not found'}), 404
        q("UPDATE students SET address=%s WHERE id=%s", (addr or None, rid), commit=True)
        core.log_action('Edit', 'Student', rid, f'Address of {s["name"]}')
        return jsonify({'success': True})
    return jsonify({'error': 'Invalid record'}), 400


SLIP_CSS = """@page{size:A4;margin:0}*{box-sizing:border-box}body{margin:0;background:#e5e7eb;font-family:'Times New Roman',Times,serif;color:#000}
.sheet{width:210mm;height:297mm;margin:8mm auto;background:#fff;padding:8mm;display:grid;grid-template-columns:repeat(%(cols)d,1fr);grid-template-rows:repeat(%(rows)d,1fr);
page-break-after:always;break-after:page;box-shadow:0 2px 8px rgba(0,0,0,.15)}.sheet:last-child{page-break-after:auto;break-after:auto}
.slip{border:1px dashed #9ca3af;padding:%(pad)dmm;display:flex;flex-direction:column;justify-content:center;overflow:hidden;font-size:%(fs)dpt;line-height:1.35}
.to{margin-left:8%%}.to .lbl{font-weight:bold}.to .nm{font-weight:bold}.ph{margin-top:1mm}.frm{margin-top:6%%;font-size:.62em;line-height:1.3}
.re{margin-top:4%%;font-size:.55em;color:#333}
.bar{position:sticky;top:0;z-index:5;background:#0f172a;color:#fff;padding:10px 16px;font:13px Arial,sans-serif;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.bar button{padding:7px 14px;border:0;border-radius:6px;cursor:pointer;font-weight:bold}.bar .p{background:#1A6CF6;color:#fff}.bar .warn{background:#FEF08A;color:#92400e;padding:3px 8px;border-radius:5px}
@media print{body{background:#fff}.sheet{margin:0;box-shadow:none}.bar{display:none}}"""
FIT = ("<script>document.querySelectorAll('.slip').forEach(function(s){var f=parseFloat(getComputedStyle(s).fontSize)*0.75;"
       "while((s.scrollHeight>s.clientHeight+1||s.scrollWidth>s.clientWidth+1)&&f>8){f-=0.5;s.style.fontSize=f+'pt';}});</script>")


def render_slips(slips, layout_key, title='Addresses', skipped=None):
    lbl, cols, rows, fs = LAYOUTS.get(layout_key, LAYOUTS['a4_2'])
    per = cols * rows
    pages = ''.join('<section class="sheet">' + ''.join(slips[i:i + per]) + '</section>' for i in range(0, len(slips), per))
    n_pages = (len(slips) + per - 1) // per
    skipped = skipped or []
    warn = (f'<span class="warn">{len(skipped)} skipped: ' + _h('; '.join(skipped[:4])) + ('…' if len(skipped) > 4 else '') + '</span>') if skipped else ''
    css = SLIP_CSS % {'cols': cols, 'rows': rows, 'pad': max(5, 12 - per), 'fs': fs}
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{_h(title)} ({len(slips)})</title><style>{css}</style></head><body>'
            f'<div class="bar"><b>{len(slips)} address(es) on {n_pages} A4 page(s)</b>{warn}<span style="margin-left:auto">Cut along the dotted lines and paste on the envelope.</span>'
            '<button class="p" onclick="window.print()">Print</button><button onclick="window.close()">Close</button></div>' + pages + FIT + '</body></html>'), n_pages


@ap_bp.route('/api/address-print/render', methods=['POST'])
@core.login_required
def render():
    """{recipients:[{type, id, note}], layout, show_sender, show_phone, sender}. Names and addresses are read again from the database."""
    d = request.json or {}
    st = get_settings()
    sender = str(d.get('sender') if d.get('sender') is not None else st.get('sender') or '')[:600]
    show_sender = bool(d.get('show_sender', st.get('show_sender', True))) and sender.strip()
    show_phone = bool(d.get('show_phone', st.get('show_phone', True)))
    slips, skipped = [], []
    for rcp in (d.get('recipients') or [])[:500]:
        try:
            rid = int(rcp.get('id'))
        except Exception:
            continue
        if rcp.get('type') == 'party':
            p = _party(rid)
            if not p:
                continue
            name, addr, phone, attn = p['name'], p.get('address') or '', p.get('phone') or '', p.get('contact_person') or ''
        elif rcp.get('type') == 'student':
            s = _student_ok(rid)
            if not s:
                continue
            name, addr, phone, attn = s['name'], s.get('address') or '', s.get('mobile') or '', ''
        else:
            continue
        if not addr.strip():
            skipped.append(f'{name}: address is empty'); continue
        lines = [f'<div class="nm">{_h(name)}</div>'] + ([f'<div>Attn: {_h(attn)}</div>'] if attn and attn.strip().lower() != name.strip().lower() else [])
        lines += [f'<div>{_h(x.strip())}</div>' for x in addr.split('\n') if x.strip()]
        if show_phone and phone:
            lines.append(f'<div class="ph">Mob: {_h(phone)}</div>')
        frm = ('<div class="frm"><b>From:</b><br>' + '<br>'.join(_h(x) for x in sender.split('\n') if x.strip()) + '</div>') if show_sender else ''
        note = str(rcp.get('note') or '').strip()[:300]
        slips.append(f'<div class="slip"><div class="to"><div class="lbl">To,</div>{"".join(lines)}</div>{frm}' + (f'<div class="re">{_h(note)}</div>' if note else '') + '</div>')
    if not slips:
        return jsonify({'error': 'Nothing to print: ' + ('; '.join(skipped[:5]) or 'no recipient')}), 400
    html, n = render_slips(slips, d.get('layout') or st.get('layout'), 'Addresses', skipped)
    core.log_action('Print', 'Address Slips', None, f'{len(slips)} address(es)')
    return jsonify({'html': html, 'slips': len(slips), 'pages': n, 'skipped': skipped})
