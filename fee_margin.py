"""fee_margin.py — fee-type wise accounts: for each fee type (Document Fee, Degree, Migration, Tuition ...) what the
student is charged, what goes to the university and what stays with you.

A student's fee components (fee_installments) and the university's components (university_payables) are matched by
fee type, so a Document Fee of Rs 5,000 charged to the student and Rs 3,000 payable to the university shows a margin of
Rs 2,000, with what has been received from the student and paid to the university so far.

  POST /api/students/<id>/paired-fee        add a fee to both sides at once (student charge + university payable)
  GET  /api/reports/fee-type-margin          per student per fee type, with filters"""
import re, sys
from datetime import date
from flask import Blueprint, request, jsonify, session

core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    core = _main if (_main is not None and hasattr(_main, 'q')) else __import__('app')
q, q_ret, serialize = core.q, core.q_ret, core.serialize
fm_bp = Blueprint('fee_margin', __name__)


def ensure_schema():
    try:  # a ready fee type for documents bought from the university (each client gets it once)
        q("""INSERT INTO fee_types (tenant_id, name, category, is_active)
             SELECT t.id, 'Document Fee', 'Student Fee', TRUE FROM tenants t
             WHERE NOT EXISTS (SELECT 1 FROM fee_types f WHERE f.tenant_id=t.id AND LOWER(f.name)='document fee')""", commit=True)
    except Exception as ex:
        core.get_db().rollback(); print('fee margin seed skipped:', str(ex)[:120])


with core.app.app_context():
    ensure_schema()


def type_key(name):
    """'Tuition' and 'Tuition Fee' are the same fee type; so are 'Degree' and 'Degree Fee'."""
    s = re.sub(r'[^a-z0-9 ]', ' ', str(name or '').lower())
    s = re.sub(r'\b(fee|fees|charges?)\b', ' ', s)
    return re.sub(r'\s+', ' ', s).strip() or 'other'


def num(v):
    try:
        return float(v or 0)
    except Exception:
        return 0.0


def _student(sid):
    fs, fp = core.student_filter(session['user_id'], 's')
    return q(f"SELECT s.id, s.tenant_id, s.name, s.university, s.course FROM students s WHERE s.id=%s {fs}", [sid] + list(fp), one=True)


@fm_bp.route('/api/students/<int:sid>/paired-fee', methods=['POST'])
@core.login_required
def add_paired_fee(sid):
    """One fee on both sides: charged to the student, and (part of it) payable to the university."""
    if not (core.is_admin() or core.has_any_perm('can_edit_student')):
        return jsonify({'error': 'You do not have permission to edit students.'}), 403
    st = _student(sid)
    if not st:
        return jsonify({'error': 'Student not found'}), 404
    d = request.json or {}
    ft = str(d.get('fee_type') or '').strip()[:80]
    if not ft:
        return jsonify({'error': 'Choose the fee type'}), 400
    sa, ua = core.parse_amount(d.get('student_amount')), core.parse_amount(d.get('univ_amount'))
    if sa <= 0 and ua <= 0:
        return jsonify({'error': 'Enter the amount for the student or for the university'}), 400
    if sa < 0 or ua < 0:
        return jsonify({'error': 'Amounts cannot be negative'}), 400
    due = core.parse_date_value(d.get('due_date'))
    rem = (str(d.get('remarks') or '').strip() or None)
    rem = rem[:300] if rem else None
    uid = session['user_id']
    out = {}
    if sa > 0:
        r = q_ret("""INSERT INTO fee_installments (tenant_id,student_id,created_by,amount,fee_type,due_date,remarks,status)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,'Pending') RETURNING id""", (st['tenant_id'], sid, uid, sa, ft, due, rem))
        out['installment_id'] = r['id']
        core.refresh_student_fee_total(sid)
    if ua > 0:
        r = q_ret("""INSERT INTO university_payables (tenant_id,student_id,created_by,university,student,amount,paid_amount,fee_type,due_date,status,remarks)
                     VALUES (%s,%s,%s,%s,%s,%s,0,%s,%s,'Pending',%s) RETURNING id""",
                  (st['tenant_id'], sid, uid, st.get('university'), st.get('name'), ua, ft, due, rem))
        out['payable_id'] = r['id']
        core.refresh_student_univ_fee(sid)
    core.log_action('Add', 'Fee', sid, f"{ft} for {st['name']}: student Rs {sa:,.0f}, university Rs {ua:,.0f}, margin Rs {sa - ua:,.0f}" + (f' ({rem})' if rem else ''))
    out.update({'success': True, 'margin': round(sa - ua, 2)})
    return jsonify(out)


def fee_type_rows(student_ids=None, where_extra='', params_extra=None):
    """Per student and fee type: charged, received, university payable, paid to university."""
    fs, fp = core.student_filter(session['user_id'], 's')
    where, params = f"WHERE COALESCE(s.status,'Active')<>'Draft' {fs}", list(fp)
    if student_ids:
        where += " AND s.id = ANY(%s)"; params.append(list(student_ids))
    where += where_extra; params += list(params_extra or [])
    studs = {r['id']: r for r in q(f"SELECT s.id, s.name, s.student_code, s.course, s.university, s.adm_date, s.created_at FROM students s {where}", params)}
    if not studs:
        return []
    ids = list(studs)
    acc = {}

    def slot(sid, ft):
        k = (sid, type_key(ft))
        if k not in acc:
            acc[k] = {'student_id': sid, 'fee_type': (ft or 'Other').strip(), 'charged': 0.0, 'received': 0.0, 'univ_amount': 0.0, 'univ_paid': 0.0,
                      'first_date': None, 'remarks': []}
        return acc[k]

    def seen(a, dt):
        if dt and (a['first_date'] is None or str(dt) < str(a['first_date'])):
            a['first_date'] = str(dt)[:10]

    for r in q("SELECT id, student_id, fee_type, amount, due_date, created_at, remarks FROM fee_installments WHERE student_id = ANY(%s)", (ids,)):
        a = slot(r['student_id'], r['fee_type'] or 'Tuition Fee'); a['charged'] += num(r['amount']); seen(a, r['due_date'] or r['created_at'])
        if r.get('remarks') and r['remarks'] not in a['remarks']:
            a['remarks'].append(r['remarks'])
    inst_type = {r['id']: r['fee_type'] for r in q("SELECT id, fee_type FROM fee_installments WHERE student_id = ANY(%s)", (ids,))}
    for r in q("""SELECT student_id, installment_id, fee_type, amount FROM fee_payments WHERE student_id = ANY(%s)
                  AND COALESCE(cheque_status,'') NOT IN ('Bounced','bounced')""", (ids,)):
        ft = inst_type.get(r['installment_id']) or r['fee_type'] or 'Tuition Fee'
        slot(r['student_id'], ft)['received'] += num(r['amount'])
    for r in q("SELECT student_id, fee_type, amount, paid_amount, due_date, created_at, remarks FROM university_payables WHERE student_id = ANY(%s)", (ids,)):
        a = slot(r['student_id'], r['fee_type'] or 'Tuition'); a['univ_amount'] += num(r['amount']); a['univ_paid'] += num(r['paid_amount'])
        seen(a, r['due_date'] or r['created_at'])
        if r.get('remarks') and r['remarks'] not in a['remarks']:
            a['remarks'].append(r['remarks'])
    out = []
    for (sid, _k), a in acc.items():
        s = studs[sid]
        a.update({'name': s['name'], 'student_code': s.get('student_code'), 'course': s.get('course'), 'university': s.get('university'),
                  'adm_date': str(s.get('adm_date') or s.get('created_at') or '')[:10],
                  'margin': round(a['charged'] - a['univ_amount'], 2), 'student_pending': round(max(a['charged'] - a['received'], 0), 2),
                  'univ_pending': round(max(a['univ_amount'] - a['univ_paid'], 0), 2),
                  'cash_in_hand': round(a['received'] - a['univ_paid'], 2), 'remarks': '; '.join(a['remarks'])[:300]})
        for k in ('charged', 'received', 'univ_amount', 'univ_paid'):
            a[k] = round(a[k], 2)
        out.append(a)
    out.sort(key=lambda x: (x['name'] or '', x['fee_type']))
    return out


@fm_bp.route('/api/reports/fee-type-margin')
@core.login_required
def report_fee_type_margin():
    if not (core.is_admin() or core.has_any_perm('can_view_profit_report')):
        return jsonify({'error': 'You do not have permission for this report.'}), 403
    extra, params = '', []
    if request.args.get('university'):
        extra += " AND s.university=%s"; params.append(request.args['university'])
    rows = fee_type_rows(None, extra, params)
    ft = request.args.get('fee_type')
    if ft:
        rows = [r for r in rows if type_key(r['fee_type']) == type_key(ft)]
    f, t = request.args.get('from'), request.args.get('to')
    if f or t:  # by the date of the fee component (due date, else the day it was added)
        rows = [r for r in rows if r['first_date'] and (not f or r['first_date'] >= f) and (not t or r['first_date'] <= t)]
    if request.args.get('only') == 'both':
        rows = [r for r in rows if r['charged'] > 0 and r['univ_amount'] > 0]
    return jsonify(rows)


@fm_bp.route('/api/students/<int:sid>/fee-types')
@core.login_required
def student_fee_types(sid):
    if not _student(sid):
        return jsonify({'error': 'Student not found'}), 404
    return jsonify(fee_type_rows([sid]))
