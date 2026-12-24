"""
khata.py — Party Khata (ledger) for Sky Eduworld CRM.

Parties:
  * Mediator  — university-side person. Commission records live in `associates`.
                University fees can also be paid through a mediator.
  * Provider  — market admission provider. Commission records live in `references_`.

A payment to a party (or a lump-sum payment straight to a university) is stored once in
`party_payments` and split ("allocated") over students:
  * commission  -> a part-payout row in associates / references_ (parent_id = commission record)
  * university  -> a row in university_payment_entries
Whatever is not allocated stays as an advance with the party and can be allocated later.
"""
import sys, re
from datetime import date, timedelta
from flask import Blueprint, request, jsonify, session

core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    core = _main if (_main is not None and hasattr(_main, 'q')) else __import__('app')

q, q_ret, serialize = core.q, core.q_ret, core.serialize
khata_bp = Blueprint('khata', __name__)

KIND_TABLE = {'Mediator': 'associates', 'Provider': 'references_'}
KIND_PERM = {'Mediator': ('can_view_associates', 'can_manage_associates'), 'Provider': ('can_view_references', 'can_manage_references')}


# --------------------------------------------------------------------------- schema
def ensure_schema():
    stmts = [
        """CREATE TABLE IF NOT EXISTS parties (id SERIAL PRIMARY KEY, tenant_id INTEGER, kind TEXT NOT NULL, name TEXT NOT NULL,
               phone TEXT, email TEXT, universities TEXT, notes TEXT, opening_balance NUMERIC(12,2) DEFAULT 0,
               is_active BOOLEAN DEFAULT TRUE, created_by INTEGER, created_at TIMESTAMP DEFAULT NOW())""",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_parties_unique ON parties(tenant_id, kind, LOWER(name))",
        "ALTER TABLE parties ADD COLUMN IF NOT EXISTS address TEXT",
        "ALTER TABLE parties ADD COLUMN IF NOT EXISTS contact_person TEXT",
        """CREATE TABLE IF NOT EXISTS party_payments (id SERIAL PRIMARY KEY, tenant_id INTEGER, party_id INTEGER REFERENCES parties(id) ON DELETE CASCADE,
               university TEXT, amount NUMERIC(12,2) NOT NULL, pay_date DATE, pay_mode TEXT, ref_no TEXT, remarks TEXT,
               created_by INTEGER, created_at TIMESTAMP DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_party_payments_party ON party_payments(party_id)",
        "ALTER TABLE associates ADD COLUMN IF NOT EXISTS party_id INTEGER",
        "ALTER TABLE associates ADD COLUMN IF NOT EXISTS student_id INTEGER",
        "ALTER TABLE associates ADD COLUMN IF NOT EXISTS party_payment_id INTEGER",
        "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS party_id INTEGER",
        "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS student_id INTEGER",
        "ALTER TABLE references_ ADD COLUMN IF NOT EXISTS party_payment_id INTEGER",
        "ALTER TABLE university_payment_entries ADD COLUMN IF NOT EXISTS party_payment_id INTEGER",
        "ALTER TABLE university_payment_entries ADD COLUMN IF NOT EXISTS fee_payment_id INTEGER",
        "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS collected_by_party_id INTEGER",
        "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS kept_commission NUMERIC(12,2) DEFAULT 0",
        "ALTER TABLE fee_payments ADD COLUMN IF NOT EXISTS direct_to_university BOOLEAN DEFAULT FALSE",
        "CREATE INDEX IF NOT EXISTS idx_assoc_party ON associates(party_id)",
        "CREATE INDEX IF NOT EXISTS idx_ref_party ON references_(party_id)",
        # document register (student -> university, university -> student)
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS direction TEXT DEFAULT 'from_university'",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS copy_type TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS received_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS received_from TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS sent_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS sent_to TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS sent_via TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS returned_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS ref_no TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS remarks TEXT",
        # university documents: soft copy first, then hard copy (mediator -> institute -> provider -> student)
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS soft_received_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS soft_received_from TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS soft_shared_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS soft_shared_to TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS soft_shared_via TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS hard_received_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS hard_received_from TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS hard_to_provider_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS hard_to_provider TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS hard_via TEXT",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS hard_to_student_date DATE",
        "ALTER TABLE documents ADD COLUMN IF NOT EXISTS hard_to_student_by TEXT",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS univ_doc_rules JSONB",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS student_doc_pendency BOOLEAN DEFAULT FALSE",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS student_doc_rules JSONB",
    ]
    for sql in stmts:
        try:
            q(sql, commit=True)
        except Exception as ex:
            try: core.get_db().rollback()
            except Exception: pass
            print('khata migration skipped:', sql[:70], '->', str(ex)[:120])
    backfill()


def link_records():
    """Link new associate/reference records to parties and students (cheap, safe to call often)."""
    backfill(docs=False)


def backfill(docs=True):
    """One-time links for existing data: parties from associate/reference names, student ids from names,
    and old 'issued documents' moved into the University -> Student register."""
    try:
        for kind, table in KIND_TABLE.items():
            q(f"""INSERT INTO parties (tenant_id, kind, name, phone, email)
                  SELECT DISTINCT ON (t.tenant_id, LOWER(TRIM(t.name))) t.tenant_id, %s, TRIM(t.name), t.phone, t.email
                  FROM {table} t WHERE t.parent_id IS NULL AND t.party_id IS NULL AND COALESCE(TRIM(t.name),'')<>''
                  ORDER BY t.tenant_id, LOWER(TRIM(t.name)), t.id DESC
                  ON CONFLICT DO NOTHING""", (kind,), commit=True)
            q(f"""UPDATE {table} t SET party_id=p.id FROM parties p
                  WHERE t.party_id IS NULL AND p.kind=%s AND p.tenant_id IS NOT DISTINCT FROM t.tenant_id AND LOWER(p.name)=LOWER(TRIM(t.name))""", (kind,), commit=True)
            q(f"""UPDATE {table} t SET student_id=s.id FROM students s
                  WHERE t.student_id IS NULL AND COALESCE(TRIM(t.student),'')<>'' AND s.tenant_id IS NOT DISTINCT FROM t.tenant_id
                    AND LOWER(TRIM(s.name))=LOWER(TRIM(t.student))
                    AND (SELECT COUNT(*) FROM students s2 WHERE s2.tenant_id IS NOT DISTINCT FROM t.tenant_id AND LOWER(TRIM(s2.name))=LOWER(TRIM(t.student)))=1""", commit=True)
        if not docs:
            return
        q("""UPDATE documents SET direction='from_university', sent_date=COALESCE(sent_date, issue_date), sent_to=COALESCE(sent_to, delivered_to)
             WHERE direction IS NULL OR (direction='from_university' AND sent_date IS NULL AND status='Delivered' AND issue_date IS NOT NULL)""", commit=True)
    except Exception as ex:
        try: core.get_db().rollback()
        except Exception: pass
        print('khata backfill skipped:', ex)


with core.app.app_context():
    ensure_schema()


# --------------------------------------------------------------------------- helpers
def tid():
    return core.current_tenant_id()


def num(v):
    try:
        return round(float(v or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def can(perm):
    return core.is_super_admin() or core.has_any_perm(perm)


def party_or_404(pid):
    p = q("SELECT * FROM parties WHERE id=%s AND tenant_id=%s", (pid, tid()), one=True)
    return p


def ensure_parts(table, parent_id):
    """Before adding a part payout to a commission record that has a paid amount but no parts yet,
    keep that old paid amount as its own part row so it is not lost when paid_amount is recalculated."""
    par = q(f"SELECT * FROM {table} WHERE id=%s", (parent_id,), one=True)
    if not par:
        return None
    has_parts = q(f"SELECT 1 FROM {table} WHERE parent_id=%s LIMIT 1", (parent_id,), one=True)
    if not has_parts and num(par.get('paid_amount')) > 0:
        cols = "tenant_id,created_by,parent_id,name,phone,student,amount,paid_amount,pay_date,pay_mode,utr,status,notes,party_id,student_id"
        extra = ",work_done" if table == 'associates' else ",university"
        q(f"""INSERT INTO {table} ({cols}{extra})
              SELECT tenant_id,created_by,id,name,phone,student,0,paid_amount,COALESCE(pay_date,created_at::date),pay_mode,utr,'Paid','Opening paid amount',party_id,student_id{extra}
              FROM {table} WHERE id=%s""", (parent_id,), commit=True)
    return par


def recompute_parent(table, parent_id):
    par = q(f"SELECT * FROM {table} WHERE id=%s", (parent_id,), one=True)
    if not par:
        return
    tot = num(q(f"SELECT COALESCE(SUM(paid_amount),0) AS t FROM {table} WHERE parent_id=%s", (parent_id,), one=True)['t'])
    has_parts = q(f"SELECT 1 FROM {table} WHERE parent_id=%s LIMIT 1", (parent_id,), one=True)
    if not has_parts:
        # every payout was removed (an old paid amount would still be there as an 'Opening paid amount' part)
        q(f"UPDATE {table} SET paid_amount=0, status='Pending' WHERE id=%s", (parent_id,), commit=True)
        return
    amt = num(par.get('amount'))
    st = 'Paid' if amt > 0 and tot >= amt else ('Partial' if tot > 0 else 'Pending')
    q(f"UPDATE {table} SET paid_amount=%s, status=%s WHERE id=%s", (tot, st, parent_id), commit=True)


def add_part(table, parent_id, amount, pay_date, pay_mode, ref_no, notes, party_payment_id=None):
    par = ensure_parts(table, parent_id)
    if not par:
        raise ValueError('Commission record not found')
    extra_col = 'work_done' if table == 'associates' else 'university'
    q(f"""INSERT INTO {table} (tenant_id,created_by,parent_id,name,phone,student,{extra_col},amount,paid_amount,pay_date,pay_mode,utr,status,notes,party_id,student_id,party_payment_id)
          VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,'Paid',%s,%s,%s,%s)""",
      (par.get('tenant_id'), session.get('user_id'), parent_id, par['name'], par.get('phone'), par.get('student'), par.get(extra_col),
       amount, pay_date or date.today().isoformat(), pay_mode or 'Cash', ref_no, notes, par.get('party_id'), par.get('student_id'), party_payment_id), commit=True)
    recompute_parent(table, parent_id)


def commission_rows(p):
    """Commission records (parent rows) of a party with paid / balance."""
    table = KIND_TABLE[p['kind']]
    extra = 'work_done' if table == 'associates' else 'university'
    rows = q(f"""SELECT t.id, t.student, t.student_id, t.amount, t.paid_amount, t.status, t.pay_date, t.created_at, t.{extra} AS detail,
                        s.university AS student_university, s.course, s.student_code
                 FROM {table} t LEFT JOIN students s ON s.id=t.student_id
                 WHERE t.tenant_id=%s AND t.parent_id IS NULL AND t.party_id=%s ORDER BY COALESCE(t.pay_date, t.created_at::date), t.id""",
             (p['tenant_id'], p['id']))
    out = []
    for r in rows:
        sr = serialize(r)
        sr['balance'] = round(max(num(r['amount']) - num(r['paid_amount']), 0), 2)
        out.append(sr)
    return out


def university_open_items(universities, t_id):
    if not universities:
        return []
    rows = q("""SELECT up.id, up.student, up.student_id, up.university, up.fee_type, up.amount, up.paid_amount, up.due_date, s.student_code, s.course
                FROM university_payables up LEFT JOIN students s ON s.id=up.student_id
                WHERE up.tenant_id=%s AND up.university = ANY(%s) AND COALESCE(up.amount,0) > COALESCE(up.paid_amount,0)
                ORDER BY up.due_date NULLS LAST, up.id""", (t_id, list(universities)))
    out = []
    for r in rows:
        sr = serialize(r)
        sr['balance'] = round(num(r['amount']) - num(r['paid_amount']), 2)
        out.append(sr)
    return out


def party_universities(p):
    return [u.strip() for u in (p.get('universities') or '').split(',') if u.strip()]


def payment_allocated(pp_id):
    a = q("SELECT COALESCE(SUM(paid_amount),0) AS s FROM associates WHERE party_payment_id=%s", (pp_id,), one=True)['s']
    r = q("SELECT COALESCE(SUM(paid_amount),0) AS s FROM references_ WHERE party_payment_id=%s", (pp_id,), one=True)['s']
    u = q("SELECT COALESCE(SUM(amount),0) AS s FROM university_payment_entries WHERE party_payment_id=%s", (pp_id,), one=True)['s']
    return round(num(a) + num(r) + num(u), 2)


def party_summary(p):
    rows = commission_rows(p)
    total = sum(num(r['amount']) for r in rows)
    paid = sum(num(r['paid_amount']) for r in rows)
    pays = q("SELECT id, amount FROM party_payments WHERE party_id=%s", (p['id'],))
    advance = round(sum(num(x['amount']) - payment_allocated(x['id']) for x in pays), 2)
    univ_via = num(q("""SELECT COALESCE(SUM(pe.amount),0) AS s FROM university_payment_entries pe JOIN party_payments pp ON pp.id=pe.party_payment_id
                        WHERE pp.party_id=%s""", (p['id'],), one=True)['s'])
    opening = num(p.get('opening_balance'))
    balance = round(opening + total - paid - advance, 2)
    return {'students': len(rows), 'commission': round(total, 2), 'paid': round(paid, 2), 'advance': advance,
            'balance': balance, 'opening': opening, 'univ_paid_via': univ_via}


def visible_kinds():
    return [k for k, (v, m) in KIND_PERM.items() if can(v) or can(m)]


# --------------------------------------------------------------------------- parties
@khata_bp.route('/api/parties', methods=['GET', 'POST'])
@core.login_required
def parties():
    if request.method == 'POST':
        d = request.json or {}
        kind = d.get('kind')
        if kind not in KIND_TABLE:
            return jsonify({'error': 'Choose Mediator or Provider'}), 400
        if not can(KIND_PERM[kind][1]):
            return jsonify({'error': 'You do not have permission for this action.'}), 403
        name = (d.get('name') or '').strip()
        if not name:
            return jsonify({'error': 'Name is required'}), 400
        if q("SELECT 1 FROM parties WHERE tenant_id=%s AND kind=%s AND LOWER(name)=LOWER(%s)", (tid(), kind, name), one=True):
            return jsonify({'error': f'A {kind.lower()} with this name already exists'}), 409
        r = q_ret("""INSERT INTO parties (tenant_id,kind,name,phone,email,universities,notes,opening_balance,created_by,address,contact_person)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                  (tid(), kind, name[:120], (d.get('phone') or '').strip() or None, (d.get('email') or '').strip().lower() or None,
                   ', '.join(u.strip() for u in (d.get('universities') or []) if u.strip()) if isinstance(d.get('universities'), list) else (d.get('universities') or None),
                   (d.get('notes') or '').strip() or None, num(d.get('opening_balance')), session['user_id'],
                   str(d.get('address') or '').replace('\r', '').strip()[:600] or None, str(d.get('contact_person') or '').strip()[:120] or None))
        core.log_action('Add', 'Party', r['id'], f"{kind} {name}")
        return jsonify(serialize(r)), 201
    kinds = visible_kinds()
    k = request.args.get('kind')
    if k:
        kinds = [x for x in kinds if x == k]
    if not kinds:
        return jsonify([])
    rows = q("SELECT * FROM parties WHERE tenant_id=%s AND kind = ANY(%s) ORDER BY kind, name", (tid(), kinds))
    out = []
    light = request.args.get('light') == '1'
    for p in rows:
        sr = serialize(p)
        if not light:
            sr.update(party_summary(p))
        out.append(sr)
    return jsonify(out)


@khata_bp.route('/api/parties/<int:pid>', methods=['PUT', 'DELETE'])
@core.login_required
def party_item(pid):
    p = party_or_404(pid)
    if not p:
        return jsonify({'error': 'Party not found'}), 404
    if not can(KIND_PERM[p['kind']][1]):
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    table = KIND_TABLE[p['kind']]
    if request.method == 'DELETE':
        used = q(f"SELECT COUNT(*) AS c FROM {table} WHERE party_id=%s", (pid,), one=True)['c']
        pays = q("SELECT COUNT(*) AS c FROM party_payments WHERE party_id=%s", (pid,), one=True)['c']
        if used or pays:
            return jsonify({'error': f'{p["name"]} has {used} commission record(s) and {pays} payment(s). Mark as inactive instead.'}), 409
        q("DELETE FROM parties WHERE id=%s", (pid,), commit=True)
        return jsonify({'success': True})
    d = request.json or {}
    name = (d.get('name') or p['name']).strip()
    if name.lower() != p['name'].lower() and q("SELECT 1 FROM parties WHERE tenant_id=%s AND kind=%s AND LOWER(name)=LOWER(%s) AND id<>%s", (p['tenant_id'], p['kind'], name, pid), one=True):
        return jsonify({'error': 'Another party already has this name'}), 409
    unis = d.get('universities')
    unis = ', '.join(u.strip() for u in unis if u.strip()) if isinstance(unis, list) else (unis if unis is not None else p.get('universities'))
    q("""UPDATE parties SET name=%s, phone=%s, email=%s, universities=%s, notes=%s, opening_balance=%s, is_active=%s WHERE id=%s""",
      (name[:120], (d.get('phone') or '').strip() or None, (d.get('email') or '').strip().lower() or None, unis or None,
       (d.get('notes') or '').strip() or None, num(d.get('opening_balance', p.get('opening_balance'))), bool(d.get('is_active', True)), pid), commit=True)
    if 'address' in d or 'contact_person' in d:  # postal address for document envelopes (address_print.py)
        q("UPDATE parties SET address=%s, contact_person=%s WHERE id=%s",
          (str(d.get('address', p.get('address')) or '').replace('\r', '').strip()[:600] or None,
           str(d.get('contact_person', p.get('contact_person')) or '').strip()[:120] or None, pid), commit=True)
    if name != p['name']:
        q(f"UPDATE {table} SET name=%s WHERE party_id=%s", (name, pid), commit=True)
    new = q("SELECT * FROM parties WHERE id=%s", (pid,), one=True)
    core.log_action('Edit', 'Party', pid, name, core.diff_rows(p, new, ['name', 'phone', 'email', 'universities', 'opening_balance', 'is_active']))
    return jsonify(serialize(new))


@khata_bp.route('/api/parties/<int:pid>/statement')
@core.login_required
def party_statement(pid):
    p = party_or_404(pid)
    if not p:
        return jsonify({'error': 'Party not found'}), 404
    if not (can(KIND_PERM[p['kind']][0]) or can(KIND_PERM[p['kind']][1])):
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    return jsonify(build_statement(p))


def build_statement(p):
    pid = p['id']
    table = KIND_TABLE[p['kind']]
    comm = commission_rows(p)
    lines = []
    if num(p.get('opening_balance')):
        lines.append({'date': None, 'type': 'Opening', 'particulars': 'Opening balance', 'debit': max(num(p['opening_balance']), 0),
                      'credit': max(-num(p['opening_balance']), 0)})
    for r in comm:
        lines.append({'date': (r.get('pay_date') or str(r.get('created_at') or ''))[:10], 'type': 'Commission', 'particulars': f"{r.get('student') or '-'}" + (f" ({r.get('detail')})" if r.get('detail') else ''),
                      'debit': num(r['amount']), 'credit': 0, 'student_id': r.get('student_id'), 'record_id': r['id']})
    ids = [r['id'] for r in comm]
    # payouts not made through a bulk payment (old part payouts, kept-from-fee adjustments, paid amount on records without parts)
    if ids:
        parts = q(f"""SELECT id, parent_id, student, paid_amount, pay_date, pay_mode, utr, notes FROM {table}
                      WHERE parent_id = ANY(%s) AND party_payment_id IS NULL""", (ids,))
        with_parts = {x['parent_id'] for x in q(f"SELECT DISTINCT parent_id FROM {table} WHERE parent_id = ANY(%s)", (ids,))}
        for x in parts:
            lines.append({'date': str(x['pay_date'] or '')[:10], 'type': 'Adjusted' if (x.get('pay_mode') == 'Adjusted') else 'Payout',
                          'particulars': f"{x.get('student') or ''}" + (f" - {x['notes']}" if x.get('notes') else '') + (f" ({x['pay_mode']})" if x.get('pay_mode') else ''),
                          'ref': x.get('utr'), 'debit': 0, 'credit': num(x['paid_amount']), 'part_id': x['id']})
        for r in comm:
            if r['id'] not in with_parts and num(r['paid_amount']) > 0:
                lines.append({'date': (r.get('pay_date') or '')[:10], 'type': 'Payout', 'particulars': f"{r.get('student') or ''} (paid)",
                              'debit': 0, 'credit': num(r['paid_amount'])})
    pays = q("SELECT * FROM party_payments WHERE party_id=%s ORDER BY pay_date, id", (pid,))
    payments = []
    for x in pays:
        alloc = allocations_of(x['id'])
        comm_alloc = sum(num(a['amount']) for a in alloc if a['type'] == 'commission')
        univ_alloc = sum(num(a['amount']) for a in alloc if a['type'] == 'university')
        adv = round(num(x['amount']) - comm_alloc - univ_alloc, 2)
        sx = serialize(x); sx.update({'allocations': alloc, 'commission_part': comm_alloc, 'university_part': univ_alloc, 'advance': adv})
        payments.append(sx)
        # only the commission part + advance reduce what we owe the party; university fees paid through them are pass-through
        if comm_alloc + adv:
            lines.append({'date': str(x['pay_date'] or '')[:10], 'type': 'Payment', 'particulars': f"Payment #{x['id']}" + (f" - {x['remarks']}" if x.get('remarks') else '')
                          + (f" (+ university fees {univ_alloc:,.0f} passed on)" if univ_alloc else ''),
                          'ref': x.get('ref_no'), 'mode': x.get('pay_mode'), 'debit': 0, 'credit': round(comm_alloc + adv, 2), 'payment_id': x['id']})
    lines.sort(key=lambda l: (l['date'] or '0000', 0 if l['debit'] else 1))
    bal = 0.0
    for l in lines:
        bal += num(l['debit']) - num(l['credit'])
        l['balance'] = round(bal, 2)
    univ_items = university_open_items(party_universities(p), p['tenant_id']) if p['kind'] == 'Mediator' else []
    return {'party': serialize(p), 'summary': party_summary(p), 'lines': lines, 'commission': comm,
            'open_commission': [r for r in comm if r['balance'] > 0], 'open_university': univ_items, 'payments': payments}


def partner_khata(partner):
    """Read-only khata for the Partner Portal: the party with the same name or email."""
    kind = 'Mediator' if partner['kind'] == 'associate' else 'Provider'
    p = q("""SELECT * FROM parties WHERE tenant_id=%s AND kind=%s AND (LOWER(name)=LOWER(%s)
             OR (COALESCE(email,'')<>'' AND LOWER(email)=LOWER(COALESCE(%s,'')))) ORDER BY (LOWER(name)=LOWER(%s)) DESC, id LIMIT 1""",
          (partner['tenant_id'], kind, partner['name'], partner.get('email'), partner['name']), one=True)
    if not p:
        return None
    st = build_statement(p)
    univ_paid = []
    for x in st['payments']:
        for a in x['allocations']:
            if a['type'] == 'university':
                univ_paid.append({'date': x.get('pay_date'), 'student': a.get('student'), 'detail': a.get('detail'), 'amount': a['amount'], 'payment_id': x['id']})
    keep = ('date', 'type', 'particulars', 'ref', 'mode', 'debit', 'credit', 'balance')
    return {'summary': st['summary'], 'lines': [{k: l.get(k) for k in keep} for l in st['lines']], 'university_paid': univ_paid,
            'open_university': [{k: r.get(k) for k in ('student', 'university', 'fee_type', 'amount', 'paid_amount', 'balance', 'due_date')} for r in st['open_university']]}


def allocations_of(pp_id):
    out = []
    for kind, table in KIND_TABLE.items():
        for r in q(f"SELECT id, parent_id, student, paid_amount FROM {table} WHERE party_payment_id=%s", (pp_id,)):
            out.append({'type': 'commission', 'id': r['id'], 'record_id': r['parent_id'], 'student': r['student'], 'amount': num(r['paid_amount'])})
    for r in q("""SELECT pe.id, pe.payable_id, pe.amount, up.student, up.fee_type, up.university FROM university_payment_entries pe
                  JOIN university_payables up ON up.id=pe.payable_id WHERE pe.party_payment_id=%s""", (pp_id,)):
        out.append({'type': 'university', 'id': r['id'], 'record_id': r['payable_id'], 'student': r['student'],
                    'detail': f"{r['university']} - {r['fee_type']}", 'amount': num(r['amount'])})
    return out


# --------------------------------------------------------------------------- payments with allocation
def _apply_allocations(pp, p_kind, allocations, t_id, allowed_univs):
    """allocations: [{type:'commission'|'university', id, amount}]"""
    table = KIND_TABLE.get(p_kind)
    remaining = num(pp['amount']) - payment_allocated(pp['id'])
    touched = set()
    for a in allocations:
        amt = num(a.get('amount'))
        if amt <= 0:
            continue
        if amt > remaining + 0.001:
            raise ValueError('Allocated amount is more than the payment')
        if a.get('type') == 'commission':
            if not table:
                raise ValueError('Commission cannot be allocated on a university payment')
            rec = q(f"SELECT * FROM {table} WHERE id=%s AND tenant_id=%s AND parent_id IS NULL AND party_id=%s", (a.get('id'), t_id, pp['party_id']), one=True)
            if not rec:
                raise ValueError('Commission record not found for this party')
            bal = num(rec['amount']) - num(rec['paid_amount'])
            if amt > bal + 0.001:
                raise ValueError(f"Allocation for {rec.get('student')} is more than the balance ({bal:,.0f})")
            add_part(table, rec['id'], amt, pp['pay_date'], pp['pay_mode'], pp.get('ref_no'), f"Payment #{pp['id']}", pp['id'])
        elif a.get('type') == 'university':
            up = q("SELECT * FROM university_payables WHERE id=%s AND tenant_id=%s", (a.get('id'), t_id), one=True)
            if not up or (allowed_univs is not None and up.get('university') not in allowed_univs):
                raise ValueError('University fee not found for this payment')
            bal = num(up['amount']) - num(up['paid_amount'])
            if amt > bal + 0.001:
                raise ValueError(f"Allocation for {up.get('student')} ({up.get('fee_type')}) is more than the balance ({bal:,.0f})")
            q("""INSERT INTO university_payment_entries (tenant_id,payable_id,student_id,amount,pay_date,pay_mode,ref_no,remarks,created_by,party_payment_id)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
              (t_id, up['id'], up.get('student_id'), amt, pp['pay_date'], pp['pay_mode'], pp.get('ref_no'), f"Payment #{pp['id']}", session.get('user_id'), pp['id']), commit=True)
            core.recompute_univ_payable(up['id'])
            if up.get('student_id'):
                touched.add(up['student_id'])
        remaining -= amt
    for sid in touched:
        try: core.refresh_student_univ_fee(sid)
        except Exception: pass


@khata_bp.route('/api/parties/<int:pid>/payments', methods=['POST'])
@core.login_required
def party_payment_create(pid):
    p = party_or_404(pid)
    if not p:
        return jsonify({'error': 'Party not found'}), 404
    if not (can(KIND_PERM[p['kind']][1]) and can('can_manage_accounts')):
        return jsonify({'error': 'You need Manage Accounts permission to record payments.'}), 403
    return _create_payment(p, None, request.json or {})


@khata_bp.route('/api/universities/bulk-payment', methods=['POST'])
@core.login_required
def university_bulk_payment():
    if not can('can_manage_accounts'):
        return jsonify({'error': 'You need Manage Accounts permission to record payments.'}), 403
    d = request.json or {}
    uni = (d.get('university') or '').strip()
    if not uni or not q("SELECT 1 FROM universities WHERE tenant_id=%s AND name=%s", (tid(), uni), one=True):
        return jsonify({'error': 'Choose a university'}), 400
    return _create_payment(None, uni, d)


def _create_payment(p, uni, d):
    amount = num(d.get('amount'))
    if amount <= 0:
        return jsonify({'error': 'Enter a valid amount'}), 400
    allocs = d.get('allocations') or []
    total_alloc = sum(num(a.get('amount')) for a in allocs)
    if total_alloc > amount + 0.001:
        return jsonify({'error': f'Allocated {total_alloc:,.0f} is more than the payment {amount:,.0f}'}), 400
    if uni and total_alloc < amount - 0.001:
        return jsonify({'error': 'A direct university payment must be fully allocated to students'}), 400
    pay_date = core.parse_date_value(d.get('pay_date')) or date.today().isoformat()
    pp = q_ret("""INSERT INTO party_payments (tenant_id,party_id,university,amount,pay_date,pay_mode,ref_no,remarks,created_by)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
               (tid(), p['id'] if p else None, uni, amount, pay_date, d.get('pay_mode') or 'Bank Transfer', (d.get('ref_no') or '').strip() or None,
                (d.get('remarks') or '').strip() or None, session['user_id']))
    try:
        allowed = [uni] if uni else (party_universities(p) if p['kind'] == 'Mediator' else [])
        _apply_allocations(pp, p['kind'] if p else None, allocs, tid(), allowed)
    except ValueError as ex:
        _delete_payment(pp['id'])
        return jsonify({'error': str(ex)}), 400
    core.log_action('Payment', 'Party', p['id'] if p else None, f"{(p or {}).get('name') or uni} Rs{amount} (#{pp['id']})")
    return jsonify({'success': True, 'id': pp['id'], 'allocated': payment_allocated(pp['id'])}), 201


@khata_bp.route('/api/party-payments/<int:ppid>/allocate', methods=['POST'])
@core.login_required
def party_payment_allocate(ppid):
    """Use a party's advance (unallocated money) against students later."""
    pp = q("SELECT * FROM party_payments WHERE id=%s AND tenant_id=%s", (ppid, tid()), one=True)
    if not pp or not pp.get('party_id'):
        return jsonify({'error': 'Payment not found'}), 404
    if not can('can_manage_accounts'):
        return jsonify({'error': 'You need Manage Accounts permission.'}), 403
    p = party_or_404(pp['party_id'])
    try:
        _apply_allocations(pp, p['kind'], (request.json or {}).get('allocations') or [], tid(), party_universities(p) if p['kind'] == 'Mediator' else [])
    except ValueError as ex:
        return jsonify({'error': str(ex)}), 400
    return jsonify({'success': True, 'allocated': payment_allocated(ppid)})


def _delete_payment(ppid):
    pp = q("SELECT * FROM party_payments WHERE id=%s", (ppid,), one=True)
    if not pp:
        return
    for table in KIND_TABLE.values():
        parents = {r['parent_id'] for r in q(f"SELECT parent_id FROM {table} WHERE party_payment_id=%s", (ppid,))}
        q(f"DELETE FROM {table} WHERE party_payment_id=%s", (ppid,), commit=True)
        for par in parents:
            recompute_parent(table, par)
    ups = q("SELECT DISTINCT pe.payable_id, up.student_id FROM university_payment_entries pe JOIN university_payables up ON up.id=pe.payable_id WHERE pe.party_payment_id=%s", (ppid,))
    q("DELETE FROM university_payment_entries WHERE party_payment_id=%s", (ppid,), commit=True)
    for u in ups:
        core.recompute_univ_payable(u['payable_id'])
        if u.get('student_id'):
            try: core.refresh_student_univ_fee(u['student_id'])
            except Exception: pass
    q("DELETE FROM party_payments WHERE id=%s", (ppid,), commit=True)


@khata_bp.route('/api/party-payments/<int:ppid>', methods=['DELETE'])
@core.login_required
def party_payment_delete(ppid):
    pp = q("SELECT * FROM party_payments WHERE id=%s AND tenant_id=%s", (ppid, tid()), one=True)
    if not pp:
        return jsonify({'error': 'Payment not found'}), 404
    if not can('can_manage_accounts'):
        return jsonify({'error': 'You need Manage Accounts permission.'}), 403
    _delete_payment(ppid)
    core.log_action('Delete', 'Party Payment', pp.get('party_id'), f"#{ppid} Rs{pp['amount']}")
    return jsonify({'success': True})


@khata_bp.route('/api/universities/open-fees')
@core.login_required
def university_open_fees():
    uni = request.args.get('university') or ''
    return jsonify(university_open_items([uni], tid()))


# --------------------------------------------------------------------------- student commissions
def sync_student_commissions(sid, data):
    """data = {'mediator': {'party_id', 'amount'}, 'provider': {'party_id', 'amount'}} — one commission record per student per kind."""
    st = q("SELECT id, name, tenant_id, university FROM students WHERE id=%s", (sid,), one=True)
    if not st:
        return []
    warnings = []
    for key, kind in (('mediator', 'Mediator'), ('provider', 'Provider')):
        if key not in data:
            continue
        c = data.get(key) or {}
        table = KIND_TABLE[kind]
        amt = num(c.get('amount'))
        party = q("SELECT * FROM parties WHERE id=%s AND tenant_id=%s AND kind=%s", (c.get('party_id'), st['tenant_id'], kind), one=True) if c.get('party_id') else None
        rec = q(f"SELECT * FROM {table} WHERE student_id=%s AND parent_id IS NULL ORDER BY id LIMIT 1", (sid,), one=True)
        if not party:
            if rec:
                if num(rec.get('paid_amount')) > 0:
                    warnings.append(f"{kind} commission was not removed because a payout has already been made")
                else:
                    q(f"DELETE FROM {table} WHERE id=%s", (rec['id'],), commit=True)
            continue
        if rec:
            if rec.get('party_id') != party['id'] and num(rec.get('paid_amount')) > 0:
                warnings.append(f"{kind} cannot be changed because a payout has already been made to {rec.get('name')}")
                continue
            paid = num(rec.get('paid_amount'))
            st_status = 'No Commission' if amt <= 0 and paid <= 0 else ('Paid' if paid >= amt else ('Partial' if paid > 0 else 'Pending'))
            q(f"UPDATE {table} SET party_id=%s, name=%s, phone=%s, amount=%s, status=%s, student=%s WHERE id=%s",
              (party['id'], party['name'], party.get('phone'), amt, st_status, st['name'], rec['id']), commit=True)
        else:
            extra_col = 'work_done' if table == 'associates' else 'university'
            extra_val = 'Admission' if table == 'associates' else st.get('university')
            q(f"""INSERT INTO {table} (tenant_id,created_by,name,phone,email,student,{extra_col},amount,paid_amount,status,party_id,student_id,pay_date)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,CURRENT_DATE)""",
              (st['tenant_id'], session.get('user_id'), party['name'], party.get('phone'), party.get('email'), st['name'], extra_val, amt,
               'No Commission' if amt <= 0 else 'Pending', party['id'], sid), commit=True)
    return warnings


@khata_bp.route('/api/students/<int:sid>/commissions')
@core.login_required
def student_commissions(sid):
    fs, fp = core.student_filter(session['user_id'], 's')
    if not q(f"SELECT 1 FROM students s WHERE s.id=%s {fs}", [sid] + list(fp), one=True):
        return jsonify({'error': 'Student not found'}), 404
    out = {}
    for key, kind in (('mediator', 'Mediator'), ('provider', 'Provider')):
        r = q(f"SELECT id, party_id, name, amount, paid_amount, status FROM {KIND_TABLE[kind]} WHERE student_id=%s AND parent_id IS NULL ORDER BY id LIMIT 1", (sid,), one=True)
        out[key] = serialize(r) if r else None
    return jsonify(out)


# --------------------------------------------------------------------------- fee collected by provider / paid directly to university
def after_fee_payment(student, payment_id, d):
    """Called by app.add_payment after a fee payment is saved."""
    amount = num(d.get('amount'))
    if d.get('direct_to_university'):
        q("UPDATE fee_payments SET direct_to_university=TRUE WHERE id=%s", (payment_id,), commit=True)
        left = amount
        pay = q("SELECT * FROM fee_payments WHERE id=%s", (payment_id,), one=True)
        # the university component of the same fee type first (a Document Fee paid directly clears the university's Document Fee)
        ups = q("""SELECT * FROM university_payables WHERE student_id=%s AND COALESCE(amount,0) > COALESCE(paid_amount,0)
                   ORDER BY CASE WHEN TRIM(REGEXP_REPLACE(LOWER(COALESCE(fee_type,'')), '\\s*fees?\\y', '', 'g'))
                                    = TRIM(REGEXP_REPLACE(LOWER(COALESCE(%s,'')), '\\s*fees?\\y', '', 'g')) THEN 0 ELSE 1 END,
                            due_date NULLS LAST, id""", (student['id'], (pay or {}).get('fee_type')))
        for up in ups:
            if left <= 0:
                break
            use = min(left, num(up['amount']) - num(up['paid_amount']))
            q("""INSERT INTO university_payment_entries (tenant_id,payable_id,student_id,amount,pay_date,pay_mode,ref_no,remarks,created_by,fee_payment_id)
                 VALUES (%s,%s,%s,%s,%s,'Paid by student directly',%s,%s,%s,%s)""",
              (student.get('tenant_id'), up['id'], student['id'], use, pay.get('pay_date'), pay.get('ref_no'), f"Student paid directly - {pay.get('receipt_no')}",
               session.get('user_id'), payment_id), commit=True)
            core.recompute_univ_payable(up['id'])
            left -= use
        core.refresh_student_univ_fee(student['id'])
        return {'unallocated_university': round(left, 2)}
    party_id = d.get('collected_by_party_id')
    if party_id:
        party = q("SELECT * FROM parties WHERE id=%s AND tenant_id=%s AND kind='Provider'", (party_id, student.get('tenant_id')), one=True)
        if not party:
            return {}
        kept = min(num(d.get('kept_commission')), amount)
        q("UPDATE fee_payments SET collected_by_party_id=%s, kept_commission=%s WHERE id=%s", (party['id'], kept, payment_id), commit=True)
        if kept > 0:
            rec = q("SELECT * FROM references_ WHERE student_id=%s AND parent_id IS NULL AND party_id=%s ORDER BY id LIMIT 1", (student['id'], party['id']), one=True)
            if not rec:
                q("""INSERT INTO references_ (tenant_id,created_by,name,phone,student,university,amount,paid_amount,status,party_id,student_id,pay_date)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,0,'Pending',%s,%s,CURRENT_DATE)""",
                  (student.get('tenant_id'), session.get('user_id'), party['name'], party.get('phone'), student['name'], student.get('university'), kept, party['id'], student['id']), commit=True)
                rec = q("SELECT * FROM references_ WHERE student_id=%s AND parent_id IS NULL AND party_id=%s ORDER BY id DESC LIMIT 1", (student['id'], party['id']), one=True)
            elif num(rec['amount']) - num(rec['paid_amount']) < kept:
                q("UPDATE references_ SET amount=%s WHERE id=%s", (num(rec['paid_amount']) + kept, rec['id']), commit=True)
            pay = q("SELECT receipt_no, pay_date FROM fee_payments WHERE id=%s", (payment_id,), one=True)
            add_part('references_', rec['id'], kept, pay.get('pay_date'), 'Adjusted', pay.get('receipt_no'), f"Kept from fee {pay.get('receipt_no')}")
    return {}


def before_fee_payment_delete(payment_id):
    """Undo what after_fee_payment did."""
    ups = q("SELECT DISTINCT payable_id FROM university_payment_entries WHERE fee_payment_id=%s", (payment_id,))
    if ups:
        q("DELETE FROM university_payment_entries WHERE fee_payment_id=%s", (payment_id,), commit=True)
        for u in ups:
            core.recompute_univ_payable(u['payable_id'])
    pay = q("SELECT receipt_no, student_id FROM fee_payments WHERE id=%s", (payment_id,), one=True)
    if pay and pay.get('receipt_no'):
        parts = q("SELECT id, parent_id FROM references_ WHERE pay_mode='Adjusted' AND utr=%s AND student_id=%s", (pay['receipt_no'], pay['student_id']))
        for x in parts:
            q("DELETE FROM references_ WHERE id=%s", (x['id'],), commit=True)
            recompute_parent('references_', x['parent_id'])
    if pay and pay.get('student_id'):
        try: core.refresh_student_univ_fee(pay['student_id'])
        except Exception: pass


# --------------------------------------------------------------------------- margin (profit per admission)
@khata_bp.route('/api/reports/margin')
@core.login_required
def report_margin():
    if not (core.is_admin() or core.has_any_perm('can_view_profit_report')):
        return jsonify({'error': 'You do not have permission for this report.'}), 403
    fs, fp = core.student_filter(session['user_id'], 's')
    where, params = f"WHERE COALESCE(s.status,'Active')<>'Draft' {fs}", list(fp)
    for arg, col in (('university', 's.university'), ('course', 's.course')):
        if request.args.get(arg):
            where += f" AND {col}=%s"; params.append(request.args[arg])
    f, t = request.args.get('from'), request.args.get('to')
    if f: where += " AND COALESCE(s.adm_date, s.created_at::date) >= %s"; params.append(f)
    if t: where += " AND COALESCE(s.adm_date, s.created_at::date) <= %s"; params.append(t)
    rows = q(f"""SELECT s.id, s.name, s.student_code, s.course, s.university, s.adm_date, COALESCE(s.total_fee,0) AS total_fee, COALESCE(s.paid,0) AS received,
                        COALESCE((SELECT SUM(amount) FROM university_payables up WHERE up.student_id=s.id),0) AS university_fee,
                        COALESCE((SELECT SUM(paid_amount) FROM university_payables up WHERE up.student_id=s.id),0) AS university_paid,
                        COALESCE((SELECT SUM(amount) FROM associates a WHERE a.student_id=s.id AND a.parent_id IS NULL),0) AS mediator_commission,
                        (SELECT string_agg(DISTINCT a.name, ', ') FROM associates a WHERE a.student_id=s.id AND a.parent_id IS NULL) AS mediator,
                        COALESCE((SELECT SUM(amount) FROM references_ r WHERE r.student_id=s.id AND r.parent_id IS NULL),0) AS provider_commission,
                        (SELECT string_agg(DISTINCT r.name, ', ') FROM references_ r WHERE r.student_id=s.id AND r.parent_id IS NULL) AS provider
                 FROM students s {where} ORDER BY s.id DESC""", params)
    med_f, prov_f = request.args.get('mediator'), request.args.get('provider')
    out = []
    for r in rows:
        if med_f and med_f not in (r.get('mediator') or ''):
            continue
        if prov_f and prov_f not in (r.get('provider') or ''):
            continue
        sr = serialize(r)
        sr['margin'] = round(num(r['total_fee']) - num(r['university_fee']) - num(r['mediator_commission']) - num(r['provider_commission']), 2)
        sr['margin_pct'] = round(sr['margin'] * 100 / num(r['total_fee']), 1) if num(r['total_fee']) else 0
        out.append(sr)
    return jsonify(out)


# --------------------------------------------------------------------------- document register
DOC_FIELDS = ['doc_type', 'copy_type', 'received_date', 'received_from', 'sent_date', 'sent_to', 'sent_via', 'returned_date', 'ref_no', 'remarks']


def doc_status(direction, d):
    if direction == 'to_university':
        if d.get('returned_date'): return 'Returned to Student'
        if d.get('sent_date'): return 'Submitted to University'
        return 'Received from Student'
    if d.get('hard_to_student_date') or d.get('sent_date'): return 'Delivered to Student'
    if d.get('hard_to_provider_date'): return 'Hard copy with Provider'
    if d.get('hard_received_date'): return 'Hard copy received'
    if d.get('soft_shared_date'): return 'Soft copy shared'
    if d.get('soft_received_date'): return 'Soft copy received'
    return 'Received from University'


# step -> (date column, party column, via column)
DOC_STEPS = {
    'soft_received': ('soft_received_date', 'soft_received_from', None),
    'soft_shared': ('soft_shared_date', 'soft_shared_to', 'soft_shared_via'),
    'hard_received': ('hard_received_date', 'hard_received_from', None),
    'hard_to_provider': ('hard_to_provider_date', 'hard_to_provider', 'hard_via'),
    'hard_to_student': ('hard_to_student_date', 'hard_to_student_by', None),
}
TRACK_COLS = [c for v in DOC_STEPS.values() for c in v if c]


def student_parties(sid):
    """Mediator and provider of a student (names), for the document chain."""
    out = {'mediator': None, 'provider': None}
    try:
        m = q("SELECT name FROM associates WHERE student_id=%s AND parent_id IS NULL ORDER BY id LIMIT 1", (sid,), one=True)
        p = q("SELECT name FROM references_ WHERE student_id=%s AND parent_id IS NULL ORDER BY id LIMIT 1", (sid,), one=True)
        if not p:
            p = q("SELECT pt.name FROM students s JOIN partners pt ON pt.id=s.partner_id WHERE s.id=%s AND pt.kind='reference'", (sid,), one=True)
        out['mediator'] = m and m['name']; out['provider'] = p and p['name']
    except Exception:
        core.get_db().rollback()
    return out


def save_doc_track(r, step, when, party=None, via=None, clear=False):
    """Mark one step of a university document. Keeps the older columns in step for reports."""
    dcol, pcol, vcol = DOC_STEPS[step]
    if clear:
        r[dcol] = None
        if pcol: r[pcol] = None
        if vcol: r[vcol] = None
    else:
        r[dcol] = when
        if pcol: r[pcol] = (party or r.get(pcol) or '').strip()[:120] or None
        if vcol and via is not None: r[vcol] = (via or '').strip()[:60] or None
    if step == 'hard_to_student':
        r['sent_date'] = r.get('hard_to_student_date'); r['sent_to'] = r.get('hard_to_student_by') or r.get('sent_to')
    if not r.get('received_date'):
        r['received_date'] = r.get('soft_received_date') or r.get('hard_received_date')
        r['received_from'] = r.get('received_from') or r.get('soft_received_from') or r.get('hard_received_from')
    status = doc_status('from_university', r)
    q(f"UPDATE documents SET {', '.join(c + '=%s' for c in TRACK_COLS)}, sent_date=%s, sent_to=%s, received_date=%s, received_from=%s, status=%s, issue_date=COALESCE(%s, issue_date), delivered_to=COALESCE(%s, delivered_to) WHERE id=%s",
      [r.get(c) for c in TRACK_COLS] + [r.get('sent_date'), r.get('sent_to'), r.get('received_date'), r.get('received_from'), status, r.get('sent_date'), r.get('sent_to'), r['id']], commit=True)
    return status


def _doc_perm():
    return core.is_super_admin() or core.has_any_perm('can_issue_document', 'can_upload_document')


def _clean_doc(d):
    out = {}
    for k in DOC_FIELDS:
        v = d.get(k)
        if k.endswith('_date'):
            v = core.parse_date_value(v) if v else None
        else:
            v = (str(v).strip()[:200] or None) if v is not None else None
        out[k] = v
    return out


@khata_bp.route('/api/doc-register', methods=['POST'])
@core.login_required
def doc_register_add():
    if not _doc_perm():
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    d = request.json or {}
    direction = d.get('direction') if d.get('direction') in ('to_university', 'from_university') else None
    if not direction:
        return jsonify({'error': 'Choose the document direction'}), 400
    fs, fp = core.student_filter(session['user_id'], 's')
    st = q(f"SELECT id, name, university, tenant_id FROM students s WHERE s.id=%s {fs}", [d.get('student_id')] + list(fp), one=True)
    if not st:
        return jsonify({'error': 'Select a student'}), 400
    items = [i for i in (d.get('items') or []) if (i.get('doc_type') or '').strip()]
    if not items:
        return jsonify({'error': 'Add at least one document'}), 400
    base = _clean_doc(d)
    if not base['received_date']:
        base['received_date'] = date.today().isoformat()
    ids = []
    for it in items[:50]:
        row = dict(base); row['doc_type'] = it['doc_type'].strip()[:120]; row['copy_type'] = (it.get('copy_type') or base.get('copy_type') or 'Original')[:20]
        if it.get('ref_no'): row['ref_no'] = str(it['ref_no']).strip()[:60]
        r = q_ret(f"""INSERT INTO documents (tenant_id,student_id,student,university,direction,status,issue_date,delivered_to,uploaded_by,{','.join(DOC_FIELDS)})
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,{','.join(['%s'] * len(DOC_FIELDS))}) RETURNING id""",
                  [st['tenant_id'], st['id'], st['name'], st.get('university'), direction, doc_status(direction, row),
                   row.get('sent_date') if direction == 'from_university' else row.get('received_date'),
                   row.get('sent_to'), session['user_id']] + [row[k] for k in DOC_FIELDS])
        ids.append(r['id'])
        if direction == 'from_university':
            got = d.get('received_copy') or ('soft' if row.get('copy_type') == 'Digital' else 'hard')
            nr = q("SELECT * FROM documents WHERE id=%s", (r['id'],), one=True)
            frm = row.get('received_from')
            if got in ('soft', 'both'):
                save_doc_track(nr, 'soft_received', row['received_date'], frm)
            if got in ('hard', 'both'):
                save_doc_track(nr, 'hard_received', row['received_date'], frm)
    core.log_action('Add', 'Document', st['id'], f"{len(ids)} document(s) {direction.replace('_', ' ')}")
    return jsonify({'success': True, 'ids': ids}), 201


@khata_bp.route('/api/doc-register/<int:did>', methods=['PUT'])
@core.login_required
def doc_register_edit(did):
    if not _doc_perm():
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    old = q("SELECT * FROM documents WHERE id=%s AND tenant_id=%s", (did, tid()), one=True)
    if not old:
        return jsonify({'error': 'Document not found'}), 404
    row = _clean_doc(request.json or {})
    row['doc_type'] = row['doc_type'] or old['doc_type']
    direction = old.get('direction') or 'from_university'
    q(f"""UPDATE documents SET {', '.join(k + '=%s' for k in DOC_FIELDS)}, status=%s, issue_date=%s, delivered_to=%s WHERE id=%s""",
      [row[k] for k in DOC_FIELDS] + [doc_status(direction, {**{c: old.get(c) for c in TRACK_COLS}, **row}), row.get('sent_date') if direction == 'from_university' else row.get('received_date'), row.get('sent_to'), did], commit=True)
    new = q("SELECT * FROM documents WHERE id=%s", (did,), one=True)
    core.log_action('Edit', 'Document', did, new.get('doc_type'), core.diff_rows(old, new, DOC_FIELDS + ['status']))
    return jsonify(serialize(new))


@khata_bp.route('/api/doc-register/bulk', methods=['POST'])
@core.login_required
def doc_register_bulk():
    if not _doc_perm():
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    d = request.json or {}
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    action = d.get('action')
    when = core.parse_date_value(d.get('date')) or date.today().isoformat()
    if not ids or action not in ('sent', 'returned'):
        return jsonify({'error': 'Select documents and an action'}), 400
    n = 0
    for r in q("SELECT * FROM documents WHERE id = ANY(%s) AND tenant_id=%s", (ids, tid())):
        direction = r.get('direction') or 'from_university'
        if action == 'sent' and direction == 'from_university':
            save_doc_track(r, 'hard_to_student', when, (d.get('to') or '').strip() or None)
            n += 1
            continue
        if action == 'sent':
            r['sent_date'] = when; r['sent_to'] = (d.get('to') or r.get('sent_to') or '').strip() or None; r['sent_via'] = (d.get('via') or r.get('sent_via') or '').strip() or None
        else:
            if direction != 'to_university':
                continue
            r['returned_date'] = when
        q("UPDATE documents SET sent_date=%s, sent_to=%s, sent_via=%s, returned_date=%s, status=%s, issue_date=COALESCE(%s, issue_date), delivered_to=COALESCE(%s, delivered_to) WHERE id=%s",
          (r.get('sent_date'), r.get('sent_to'), r.get('sent_via'), r.get('returned_date'), doc_status(direction, r),
           r.get('sent_date') if direction == 'from_university' else None, r.get('sent_to') if direction == 'from_university' else None, r['id']), commit=True)
        n += 1
    core.log_action('Edit', 'Document', None, f"{n} document(s) marked {action}")
    return jsonify({'success': True, 'updated': n})


# --------------------------------------------------------------------------- data health check
LEFTOVER_TABLES = [
    ('fee_installments', 'Fee instalments', 'x.fee_type, x.amount, x.due_date'),
    ('university_payables', 'University fees to pay', 'x.student, x.university, x.fee_type, x.amount'),
    ('follow_ups', 'Follow-ups', 'x.note, x.next_date'),
    ('documents', 'Documents', 'x.doc_type, x.student'),
    ('payment_requests', 'UPI payment requests', 'x.amount, x.utr, x.status'),
]


def _health_issues(t_id):
    out = []

    def add(key, title, help_text, rows, actions, severity='warn'):
        out.append({'key': key, 'title': title, 'help': help_text, 'count': len(rows), 'rows': [serialize(r) for r in rows],
                    'actions': actions, 'severity': severity, 'total': round(sum(num(r.get('amount')) for r in rows), 2)})

    for kind, table, label in (('Mediator', 'associates', 'mediator / associate'), ('Provider', 'references_', 'provider / reference')):
        rows = q(f"""SELECT c.id, c.name, c.student, c.paid_amount AS amount, c.pay_date, c.pay_mode, c.parent_id
                     FROM {table} c WHERE c.tenant_id=%s AND c.parent_id IS NOT NULL
                       AND NOT EXISTS (SELECT 1 FROM {table} p WHERE p.id=c.parent_id AND p.parent_id IS NULL)
                     ORDER BY c.pay_date, c.id""", (t_id,))
        add('orphan_' + table, f'{kind} payouts without a main record',
            f'These {label} payouts appear in the Day Book, but their main commission record was deleted earlier, so they cannot be opened. '
            'Restore turns each one into a normal paid commission record; Delete removes the payout from the accounts.',
            rows, ['restore', 'delete'], 'error')
        rows = q(f"""SELECT p.id, p.name, p.student, p.amount AS commission, p.paid_amount AS amount,
                            (SELECT COALESCE(SUM(paid_amount),0) FROM {table} c WHERE c.parent_id=p.id) AS parts_total
                     FROM {table} p WHERE p.tenant_id=%s AND p.parent_id IS NULL AND EXISTS (SELECT 1 FROM {table} c WHERE c.parent_id=p.id)
                       AND ABS(COALESCE(p.paid_amount,0) - (SELECT COALESCE(SUM(paid_amount),0) FROM {table} c WHERE c.parent_id=p.id)) > 0.009""", (t_id,))
        add('paidmismatch_' + table, f'{kind} records whose paid total does not match their payouts',
            'The paid amount saved on the record differs from the sum of its payouts. Recalculate sets it to the sum of payouts.', rows, ['recalc'])
        rows = q(f"""SELECT id, name, student, amount AS commission, paid_amount AS amount FROM {table}
                     WHERE tenant_id=%s AND parent_id IS NULL AND COALESCE(paid_amount,0) > COALESCE(amount,0) + 0.009""", (t_id,))
        add('overpaid_' + table, f'{kind} records paid more than the commission',
            'Paid amount is higher than the decided commission. Check the record; it may be an entry mistake.', rows, [], 'info')

    rows = q("""SELECT fp.id, fp.student_id, fp.amount, fp.pay_date, fp.receipt_no, fp.pay_mode FROM fee_payments fp
                WHERE fp.tenant_id=%s AND NOT EXISTS (SELECT 1 FROM students s WHERE s.id=fp.student_id)""", (t_id,))
    add('fee_no_student', 'Fee payments of deleted students',
        'These fee receipts belong to students that no longer exist. They still count as money received in the Day Book.', rows, ['delete'], 'error')
    rows = q("""SELECT pe.id, pe.amount, pe.pay_date, pe.ref_no FROM university_payment_entries pe
                WHERE pe.tenant_id=%s AND NOT EXISTS (SELECT 1 FROM university_payables up WHERE up.id=pe.payable_id)""", (t_id,))
    add('univ_no_payable', 'University payments without a payable', 'Leftover university payment entries whose payable was deleted.', rows, ['delete'])
    rows = q(f"""SELECT s.id, s.name, s.student_code, s.paid AS amount, {core.PAID_SUM_SQL.replace('%s', 's.id')} AS actual FROM students s
                 WHERE s.tenant_id=%s AND ABS(COALESCE(s.paid,0) - {core.PAID_SUM_SQL.replace('%s', 's.id')}) > 0.009""", (t_id,))
    add('student_paid_mismatch', 'Students whose paid amount does not match their receipts',
        'The paid amount shown for the student differs from the total of their fee receipts. Recalculate fixes the student balance.', rows, ['recalc'])
    rows = q("""SELECT up.id, up.student, up.university, up.fee_type, up.paid_amount AS amount,
                       (SELECT COALESCE(SUM(amount),0) FROM university_payment_entries pe WHERE pe.payable_id=up.id) AS actual
                FROM university_payables up WHERE up.tenant_id=%s
                  AND ABS(COALESCE(up.paid_amount,0) - (SELECT COALESCE(SUM(amount),0) FROM university_payment_entries pe WHERE pe.payable_id=up.id)) > 0.009""", (t_id,))
    add('payable_mismatch', 'University payables whose paid amount does not match their payments',
        'Recalculate sets the paid amount to the total of recorded university payments.', rows, ['recalc'])
    dup = q("""SELECT MIN(fp.id) AS id, fp.student_id, MAX(s.name) AS student, fp.amount, fp.pay_date, COUNT(*) AS times, string_agg(fp.id::text, ',') AS ids
               FROM fee_payments fp LEFT JOIN students s ON s.id=fp.student_id WHERE fp.tenant_id=%s
               GROUP BY fp.student_id, fp.amount, fp.pay_date, COALESCE(fp.ref_no,'') HAVING COUNT(*) > 1""", (t_id,))
    add('dup_fee', 'Possible duplicate fee receipts', 'Same student, amount, date and reference entered more than once. Open the student ledger to check.', dup, [], 'info')
    dup = q("""SELECT MIN(pe.id) AS id, MAX(up.student) AS student, MAX(up.university) AS university, MAX(up.fee_type) AS fee_type, pe.amount, pe.pay_date,
                      COUNT(*) AS times, string_agg(pe.id::text, ',') AS ids, MAX(pe.payable_id) AS payable_id
               FROM university_payment_entries pe JOIN university_payables up ON up.id=pe.payable_id WHERE pe.tenant_id=%s
               GROUP BY up.student_id, up.student, pe.amount, pe.pay_date, COALESCE(pe.ref_no,'') HAVING COUNT(*) > 1""", (t_id,))
    add('dup_univ', 'Possible duplicate university payments', 'Same student, amount and date paid to the university more than once. Check before deleting.', dup, [], 'info')
    for table, label, cols in LEFTOVER_TABLES:
        try:
            gone = "(x.student_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM students s WHERE s.id=x.student_id))"
            if table == 'documents':  # documents keep the name when the student row is removed
                gone = f"""({gone} OR (x.student_id IS NULL AND COALESCE(TRIM(x.student),'')<>'' AND NOT EXISTS
                         (SELECT 1 FROM students s WHERE s.tenant_id=x.tenant_id AND LOWER(TRIM(s.name))=LOWER(TRIM(x.student)))))"""
            rows = q(f"SELECT x.id, x.student_id, {cols} FROM {table} x WHERE x.tenant_id=%s AND {gone} ORDER BY x.id", (t_id,))
        except Exception:
            core.get_db().rollback(); continue
        add('leftover_' + table, f'{label} of deleted students',
            f'These {label.lower()} still belong to students that no longer exist. They can show up in calendars, reminders or totals. Delete them.', rows, ['delete'])
    rows = q("""SELECT MIN(s.id) AS id, string_agg(COALESCE(s.student_code,'#'||s.id) || ' ' || s.name, ', ' ORDER BY s.id) AS students,
                      MAX(s.mobile) AS mobile, COUNT(*) AS times
               FROM students s WHERE s.tenant_id=%s AND LENGTH(regexp_replace(COALESCE(s.mobile,''),'\\D','','g')) >= 10
               GROUP BY RIGHT(regexp_replace(s.mobile,'\\D','','g'),10) HAVING COUNT(*) > 1
               UNION ALL
               SELECT MIN(s.id), string_agg(COALESCE(s.student_code,'#'||s.id) || ' ' || s.name, ', ' ORDER BY s.id), MAX(s.email), COUNT(*)
               FROM students s WHERE s.tenant_id=%s AND COALESCE(TRIM(s.email),'')<>''
               GROUP BY LOWER(TRIM(s.email)) HAVING COUNT(*) > 1""", (t_id, t_id))
    urows = q("""SELECT MIN(s.id) AS id, TRIM(s.university) AS university, COUNT(*) AS students FROM students s
                WHERE s.tenant_id=%s AND COALESCE(TRIM(s.university),'')<>''
                AND NOT EXISTS (SELECT 1 FROM universities u WHERE u.tenant_id=s.tenant_id AND LOWER(TRIM(u.name))=LOWER(TRIM(s.university)))
                GROUP BY TRIM(s.university) ORDER BY 3 DESC""", (t_id,))
    add('univ_unknown', 'University names not in the University list',
        'Students saved with a university spelling that is not in your University list. Open Universities › Find duplicates to map them to the right university.', urows, [], 'warn')
    add('dup_students', 'Possible duplicate students',
        'Same mobile number (ignoring 0 / +91) or same email on more than one student. Open Students, keep one and delete the other.', rows, [], 'warn')
    rows = q("""SELECT id, name, student_code, mobile, created_at FROM students WHERE tenant_id=%s AND COALESCE(status,'Draft')='Draft'
                AND created_at < NOW() - INTERVAL '60 days' ORDER BY id""", (t_id,))
    add('old_drafts', 'Unregistered students older than 60 days',
        'Drafts and self-registrations nobody has completed for 2 months. Open Unregistered Students to complete or delete them.', rows, [], 'info')
    for table, kind in (('associates', 'Mediator'), ('references_', 'Provider')):
        rows = q(f"""SELECT id, name, student, amount FROM {table} WHERE tenant_id=%s AND parent_id IS NULL AND student_id IS NULL AND COALESCE(TRIM(student),'')<>''""", (t_id,))
        add('nolink_' + table, f'{kind} records not linked to a student',
            'The student name on these records does not exactly match any student, so they are left out of student-wise reports. Edit the record and correct the student name.', rows, [], 'info')
    return out


@khata_bp.route('/api/health/check')
@core.login_required
def health_check():
    if not (core.is_admin() or can('can_manage_accounts')):
        return jsonify({'error': 'Only an Admin can run the data check.'}), 403
    issues = _health_issues(tid())
    return jsonify({'issues': issues, 'problems': sum(i['count'] for i in issues if i['severity'] != 'info')})


@khata_bp.route('/api/health/fix', methods=['POST'])
@core.login_required
def health_fix():
    if not (core.is_admin() or can('can_manage_accounts')):
        return jsonify({'error': 'Only an Admin can fix data.'}), 403
    d = request.json or {}
    key, action = d.get('key'), d.get('action')
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    t_id = tid()
    valid = {i['key']: i for i in _health_issues(t_id)}
    if key not in valid or action not in valid[key]['actions']:
        return jsonify({'error': 'Unknown fix'}), 400
    allowed = {r['id'] for r in valid[key]['rows']}
    ids = [i for i in ids if i in allowed] if ids else list(allowed)
    if not ids:
        return jsonify({'success': True, 'fixed': 0})
    n = 0
    if key.startswith('orphan_'):
        table = key[len('orphan_'):]
        if action == 'delete':
            n = q(f"DELETE FROM {table} WHERE id = ANY(%s) AND tenant_id=%s", (ids, t_id), commit=True)
        else:
            # rebuild one main record per lost parent and put its payouts back under it (history kept)
            extra = 'work_done' if table == 'associates' else 'university'
            groups = {}
            for r in q(f"SELECT * FROM {table} WHERE id = ANY(%s) AND tenant_id=%s ORDER BY pay_date, id", (ids, t_id)):
                groups.setdefault(r['parent_id'], []).append(r)
            for old_parent, rows in groups.items():
                f0 = rows[0]; tot = sum(num(r['paid_amount']) for r in rows)
                newp = q_ret(f"""INSERT INTO {table} (tenant_id,created_by,name,phone,student,{extra},amount,paid_amount,pay_date,pay_mode,status,notes)
                                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'Paid','Restored by Data Check') RETURNING id""",
                               (t_id, session.get('user_id'), f0['name'], f0.get('phone'), f0.get('student'), f0.get(extra), tot, tot, f0.get('pay_date'), f0.get('pay_mode')))
                q(f"UPDATE {table} SET parent_id=%s WHERE id = ANY(%s)", (newp['id'], [r['id'] for r in rows]), commit=True)
                n += len(rows)
            link_records()
    elif key.startswith('paidmismatch_'):
        table = key[len('paidmismatch_'):]
        for i in ids:
            recompute_parent(table, i); n += 1
    elif key == 'fee_no_student':
        n = q("DELETE FROM fee_payments WHERE id = ANY(%s) AND tenant_id=%s", (ids, t_id), commit=True)
    elif key.startswith('leftover_'):
        table = key[len('leftover_'):]
        if table in {t for t, _, _ in LEFTOVER_TABLES}:
            if table == 'university_payables':
                q("DELETE FROM university_payment_entries WHERE payable_id = ANY(%s) AND tenant_id=%s", (ids, t_id), commit=True)
            n = q(f"DELETE FROM {table} WHERE id = ANY(%s) AND tenant_id=%s", (ids, t_id), commit=True)
    elif key == 'univ_no_payable':
        n = q("DELETE FROM university_payment_entries WHERE id = ANY(%s) AND tenant_id=%s", (ids, t_id), commit=True)
    elif key == 'student_paid_mismatch':
        for i in ids:
            q("UPDATE students SET paid=" + core.PAID_SUM_SQL + " WHERE id=%s AND tenant_id=%s", (i, i, t_id), commit=True); n += 1
    elif key == 'payable_mismatch':
        for i in ids:
            core.recompute_univ_payable(i)
            sid = (q("SELECT student_id FROM university_payables WHERE id=%s", (i,), one=True) or {}).get('student_id')
            if sid:
                try: core.refresh_student_univ_fee(sid)
                except Exception: pass
            n += 1
    core.log_action('Fix', 'Data Check', None, f"{key} {action} ({n})")
    return jsonify({'success': True, 'fixed': n})


# --------------------------------------------------------------------------- calendar
@khata_bp.route('/api/calendar')
@core.login_required
def calendar_events():
    """Everything with a date in one place: follow-ups, lead call-backs, fee instalments due, university fees due."""
    t_id = tid()
    d_from = core.parse_date_value(request.args.get('from')) or date.today().replace(day=1).isoformat()
    d_to = core.parse_date_value(request.args.get('to')) or (date.fromisoformat(str(d_from)) + timedelta(days=42)).isoformat()
    uid = session['user_id']
    fs, fp = core.student_filter(uid, 's')
    ev = []
    for r in q(f"""SELECT f.id, f.next_date AS d, f.note, f.follow_type, f.student_id, f.lead_id, s.name AS sname, l.name AS lname
                   FROM follow_ups f LEFT JOIN students s ON s.id=f.student_id LEFT JOIN leads l ON l.id=f.lead_id
                   WHERE f.tenant_id=%s AND f.next_date BETWEEN %s AND %s AND COALESCE(f.status,'Pending')<>'Done'
                   AND (f.created_by=%s OR %s)""", (t_id, d_from, d_to, uid, core.is_admin())):
        ev.append({'date': str(r['d']), 'type': 'followup', 'title': (r['sname'] or r['lname'] or 'Follow-up'),
                   'detail': f"{r.get('follow_type') or 'Call'}: {r.get('note') or ''}", 'student_id': r['student_id'], 'lead_id': r['lead_id']})
    if core.has_any_perm('can_manage_leads', 'can_view_all_students') or core.is_admin():
        try:
            _lf, _lp = core.lead_scope_sql('')
            for r in q("""SELECT id, name, mobile, status, follow_up_date AS d FROM leads WHERE tenant_id=%s AND follow_up_date BETWEEN %s AND %s
                          AND COALESCE(status,'') NOT IN ('Converted','Lost')""" + _lf, [t_id, d_from, d_to] + _lp):
                ev.append({'date': str(r['d']), 'type': 'lead', 'title': r['name'], 'detail': f"Lead call-back ({r.get('status') or 'New'}) {r.get('mobile') or ''}", 'lead_id': r['id']})
        except Exception:
            core.get_db().rollback()
    if core.has_any_perm('can_view_payments', 'can_add_payment', 'can_view_all_students') or core.is_admin():
        for r in q(f"""SELECT i.id, i.due_date AS d, i.amount, i.fee_type, s.id AS sid, s.name, s.mobile FROM fee_installments i JOIN students s ON s.id=i.student_id
                       WHERE i.tenant_id=%s AND i.due_date BETWEEN %s AND %s AND COALESCE(i.status,'Pending')<>'Paid' {fs}""", [t_id, d_from, d_to] + fp):
            ev.append({'date': str(r['d']), 'type': 'fee', 'title': r['name'], 'detail': f"{r.get('fee_type') or 'Fee'} due Rs. {num(r['amount']):,.0f}",
                       'amount': num(r['amount']), 'student_id': r['sid']})
    if core.has_any_perm('can_view_accounts', 'can_manage_accounts') or core.is_admin():
        for r in q("""SELECT id, due_date AS d, university, student, student_id, fee_type, amount, paid_amount FROM university_payables
                      WHERE tenant_id=%s AND due_date BETWEEN %s AND %s AND COALESCE(amount,0) > COALESCE(paid_amount,0)""", (t_id, d_from, d_to)):
            ev.append({'date': str(r['d']), 'type': 'university', 'title': r['university'] or 'University',
                       'detail': f"{r.get('student') or ''} - {r.get('fee_type') or 'Fee'} Rs. {num(r['amount']) - num(r['paid_amount']):,.0f} to pay",
                       'amount': round(num(r['amount']) - num(r['paid_amount']), 2), 'student_id': r['student_id'], 'payable_id': r['id']})
    ev.sort(key=lambda e: (e['date'], e['type']))
    return jsonify({'from': str(d_from), 'to': str(d_to), 'events': ev})


# --------------------------------------------------------------------------- multi import: extra sheets
def _v(row, *names):
    for n in names:
        for k, val in row.items():
            if str(k).strip().rstrip('*').strip().lower() == n.lower() and str(val or '').strip():
                return str(val).strip()
    return ''


def import_extra(t_id, uid, sheets, stats, errors):
    """Parties, Expenses, Document Register and Leads sheets of the multi-import workbook."""
    pick = lambda *names: next((sheets[n] for n in names if sheets.get(n)), [])
    for key in ('parties', 'expenses', 'documents', 'leads'):
        stats.setdefault(key, 0)
    for idx, raw in enumerate(pick('parties', 'party khata', 'mediators & providers'), start=2):
        try:
            kind = _v(raw, 'Kind', 'Type').lower()
            kind = 'Mediator' if kind.startswith(('med', 'uni', 'ass')) else 'Provider' if kind.startswith(('pro', 'adm', 'ref')) else None
            name = _v(raw, 'Name', 'Party Name')
            if not kind or not name:
                errors.append({'sheet': 'Parties', 'row': idx, 'error': 'Kind (Mediator / Provider) and Name are required'}); continue
            if q("SELECT 1 FROM parties WHERE tenant_id=%s AND kind=%s AND LOWER(name)=LOWER(%s)", (t_id, kind, name), one=True):
                stats['duplicates_skipped'] += 1; continue
            q("""INSERT INTO parties (tenant_id,kind,name,phone,email,universities,notes,opening_balance,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
              (t_id, kind, name[:120], _v(raw, 'Phone', 'Mobile') or None, _v(raw, 'Email').lower() or None, _v(raw, 'Universities', 'University') or None,
               _v(raw, 'Notes', 'Remarks') or None, core.parse_amount(_v(raw, 'Opening Balance', 'Opening')), uid), commit=True)
            stats['parties'] += 1
        except Exception as ex:
            core.get_db().rollback(); errors.append({'sheet': 'Parties', 'row': idx, 'error': str(ex)[:180]})
    for idx, raw in enumerate(pick('expenses'), start=2):
        try:
            amt = core.parse_amount(_v(raw, 'Amount'))
            if amt <= 0:
                errors.append({'sheet': 'Expenses', 'row': idx, 'error': 'Amount is required'}); continue
            d = core.parse_date_value(_v(raw, 'Date', 'Expense Date')) or date.today().isoformat()
            cat = _v(raw, 'Category') or 'Office'; to = _v(raw, 'Paid To')
            if q("SELECT 1 FROM expenses WHERE tenant_id=%s AND expense_date=%s AND amount=%s AND LOWER(COALESCE(category,''))=LOWER(%s) AND LOWER(COALESCE(paid_to,''))=LOWER(%s)",
                 (t_id, d, amt, cat, to), one=True):
                stats['duplicates_skipped'] += 1; continue
            q("INSERT INTO expenses (tenant_id,created_by,expense_date,category,amount,pay_mode,paid_to,remarks) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
              (t_id, uid, d, cat, amt, _v(raw, 'Payment Mode', 'Mode') or 'Cash', to or None, _v(raw, 'Remarks', 'Notes') or None), commit=True)
            stats['expenses'] += 1
        except Exception as ex:
            core.get_db().rollback(); errors.append({'sheet': 'Expenses', 'row': idx, 'error': str(ex)[:180]})
    for idx, raw in enumerate(pick('document register', 'documents'), start=2):
        try:
            st = core.find_student_for_import(raw)
            doc = _v(raw, 'Document Type', 'Document', 'Doc Type')
            if not st or not doc:
                errors.append({'sheet': 'Document Register', 'row': idx, 'error': 'Existing student and Document Type are required'}); continue
            dr = _v(raw, 'Direction').lower()
            direction = 'from_university' if ('from' in dr and 'univ' in dr) or dr.startswith('univ') else 'to_university'
            row = {'doc_type': doc[:120], 'copy_type': (_v(raw, 'Copy', 'Copy Type') or 'Original')[:20],
                   'received_date': core.parse_date_value(_v(raw, 'Received Date', 'Received On')) or date.today().isoformat(),
                   'received_from': _v(raw, 'Received From') or None, 'sent_date': core.parse_date_value(_v(raw, 'Sent Date', 'Given Date', 'Submitted Date')),
                   'sent_to': _v(raw, 'Sent To', 'Given To') or None, 'sent_via': _v(raw, 'Sent Via', 'Via') or None,
                   'returned_date': core.parse_date_value(_v(raw, 'Returned Date')), 'ref_no': _v(raw, 'Ref No', 'Reference No') or None, 'remarks': _v(raw, 'Remarks') or None}
            if q("SELECT 1 FROM documents WHERE student_id=%s AND direction=%s AND LOWER(doc_type)=LOWER(%s) AND COALESCE(received_date,'1900-01-01')=COALESCE(%s::date,'1900-01-01')",
                 (st['id'], direction, doc, row['received_date']), one=True):
                stats['duplicates_skipped'] += 1; continue
            q(f"""INSERT INTO documents (tenant_id,student_id,student,university,direction,status,issue_date,delivered_to,uploaded_by,{','.join(DOC_FIELDS)})
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,{','.join(['%s'] * len(DOC_FIELDS))})""",
              [t_id, st['id'], st['name'], st.get('university'), direction, doc_status(direction, row),
               row.get('sent_date') if direction == 'from_university' else row.get('received_date'), row.get('sent_to'), uid] + [row[k] for k in DOC_FIELDS], commit=True)
            stats['documents'] += 1
        except Exception as ex:
            core.get_db().rollback(); errors.append({'sheet': 'Document Register', 'row': idx, 'error': str(ex)[:180]})
    for idx, raw in enumerate(pick('leads'), start=2):
        try:
            name = _v(raw, 'Name', 'Lead Name')
            if not name:
                errors.append({'sheet': 'Leads', 'row': idx, 'error': 'Name is required'}); continue
            mob = _v(raw, 'Mobile', 'Phone')
            if mob and q("SELECT 1 FROM leads WHERE tenant_id=%s AND RIGHT(regexp_replace(COALESCE(mobile,''),'\\D','','g'),10)=RIGHT(regexp_replace(%s,'\\D','','g'),10)", (t_id, mob), one=True):
                stats['duplicates_skipped'] += 1; continue
            q("""INSERT INTO leads (tenant_id,created_by,name,mobile,email,course,university,source,status,remarks,follow_up_date)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
              (t_id, uid, name[:120], mob or None, _v(raw, 'Email') or None, _v(raw, 'Course') or None, _v(raw, 'University') or None,
               _v(raw, 'Source') or 'Import', _v(raw, 'Status') or 'New', _v(raw, 'Remarks', 'Notes') or None,
               core.parse_date_value(_v(raw, 'Follow-up Date', 'Follow Up Date', 'Next Date'))), commit=True)
            stats['leads'] += 1
        except Exception as ex:
            core.get_db().rollback(); errors.append({'sheet': 'Leads', 'row': idx, 'error': str(ex)[:180]})


@khata_bp.route('/api/doc-register/track', methods=['POST'])
@core.login_required
def doc_register_track():
    """Mark a step (soft copy received / shared, hard copy received / to provider / to student) for one or many documents."""
    if not _doc_perm():
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    d = request.json or {}
    step = d.get('step')
    if step not in DOC_STEPS:
        return jsonify({'error': 'Choose a step'}), 400
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    when = core.parse_date_value(d.get('date')) or date.today().isoformat()
    rows = q("SELECT * FROM documents WHERE id = ANY(%s) AND tenant_id=%s AND COALESCE(direction,'from_university')='from_university'", (ids, tid()))
    if not rows:
        return jsonify({'error': 'Select documents received from the university'}), 400
    n = 0
    for r in rows:
        party = (d.get('party') or '').strip()
        if not party and not d.get('clear'):
            sp = student_parties(r.get('student_id')) if r.get('student_id') else {}
            party = {'soft_received': sp.get('mediator') or r.get('university'), 'hard_received': sp.get('mediator') or r.get('university'),
                     'soft_shared': sp.get('provider') or 'Student', 'hard_to_provider': sp.get('provider'),
                     'hard_to_student': sp.get('provider') or 'Institute'}.get(step) or ''
        save_doc_track(r, step, when, party, d.get('via'), clear=bool(d.get('clear')))
        n += 1
    core.log_action('Edit', 'Document', None, f"{n} document(s): {step.replace('_', ' ')}" + (' cleared' if d.get('clear') else ''))
    return jsonify({'success': True, 'updated': n})


@khata_bp.route('/api/doc-register/<int:did>/track', methods=['PUT'])
@core.login_required
def doc_register_track_one(did):
    """Save all steps of one document at once: {steps: {step: {date, party, via}}}."""
    if not _doc_perm():
        return jsonify({'error': 'You do not have permission for this action.'}), 403
    r = q("SELECT * FROM documents WHERE id=%s AND tenant_id=%s", (did, tid()), one=True)
    if not r:
        return jsonify({'error': 'Document not found'}), 404
    steps = (request.json or {}).get('steps') or {}
    for step in DOC_STEPS:
        if step not in steps:
            continue
        s = steps[step] or {}
        dt = core.parse_date_value(s.get('date')) if s.get('date') else None
        save_doc_track(r, step, dt, s.get('party'), s.get('via'), clear=not dt)
        r = q("SELECT * FROM documents WHERE id=%s", (did,), one=True)
    core.log_action('Edit', 'Document', did, r.get('doc_type'))
    return jsonify(serialize(r))


@khata_bp.route('/api/students/<int:sid>/parties')
@core.login_required
def student_parties_api(sid):
    fs, fp = core.student_filter(session['user_id'], 's')
    if not q(f"SELECT 1 FROM students s WHERE s.id=%s {fs}", [sid] + list(fp), one=True):
        return jsonify({'error': 'Not found'}), 404
    return jsonify(student_parties(sid))



# --------------------------------------------------------------------------- course-wise required university documents & pendency
DEFAULT_DOC_RULES = {
    'PHD': ['Admission Letter', 'Fee Receipt', 'Registration Letter', 'Coursework Marksheet', 'Coursework Certificate', 'RRC / Proposal Approval Letter'],
    'PG': [], 'UG': [], 'courses': {},
}
DEFAULT_STUDENT_DOC_RULES = {
    'UG': ['Aadhar Card', '10th Marksheet', '12th Marksheet', 'Passport Photos', 'Transfer Certificate'],
    'PG': ['Aadhar Card', '10th Marksheet', '12th Marksheet', 'Graduation Certificate', 'Passport Photos', 'Transfer Certificate'],
    'PHD': ['Aadhar Card', '10th Marksheet', '12th Marksheet', 'Graduation Certificate', 'PG Marksheet', 'PG Degree', 'Passport Photos'],
    'courses': {},
}
PENDENCY_SKIP_STATUS = ('draft', 'dropped', 'cancelled', 'canceled', 'refund', 'inactive', 'left')


def course_level(course):
    c = re.sub(r'[^a-z]', '', str(course or '').lower())
    if c.startswith('phd') or 'doctor' in c:
        return 'PHD'
    if re.match(r'^(m(a|sc|com|tech|ba|ca|ed|phil|pharm|e|s|d|lib|sw|des|arch|pt|plan|fa|voc)|master|pg|llm|postgrad)', c):
        return 'PG'
    return 'UG'


def doc_rules(t_id, kind='university'):
    col, dflt = ('student_doc_rules', DEFAULT_STUDENT_DOC_RULES) if kind == 'student' else ('univ_doc_rules', DEFAULT_DOC_RULES)
    r = q(f"SELECT {col} AS r FROM tenants WHERE id=%s", (t_id,), one=True)
    rules = r and r.get('r')
    if isinstance(rules, str):
        try:
            import json as _j; rules = _j.loads(rules)
        except Exception:
            rules = None
    out = {k: list(v) if isinstance(v, list) else dict(v) for k, v in dflt.items()}
    if isinstance(rules, dict):
        for k in ('PHD', 'PG', 'UG'):
            if isinstance(rules.get(k), list):
                out[k] = [str(x).strip()[:120] for x in rules[k] if str(x).strip()]
        if isinstance(rules.get('courses'), dict):
            out['courses'] = {str(c).strip(): [str(x).strip()[:120] for x in v if str(x).strip()] for c, v in rules['courses'].items() if isinstance(v, list) and str(c).strip()}
    return out


def required_docs(rules, course):
    for c, docs in (rules.get('courses') or {}).items():
        if c.strip().lower() == str(course or '').strip().lower():
            return docs
    return rules.get(course_level(course)) or []


def dkey(name):
    """Document name key that ignores case, spaces and punctuation (\"10th Marksheet\" == \"10th marksheet.\")."""
    return re.sub(r'[^a-z0-9]', '', str(name or '').lower())


def compute_pendency(t_id, student_ids=None, extra_sql='', extra_params=()):
    """Required university documents not yet received, per student: soft copy and hard copy separately."""
    rules = doc_rules(t_id)
    srules = doc_rules(t_id, 'student')
    has = lambda r: any(r.get(k) for k in ('PHD', 'PG', 'UG')) or r.get('courses')
    if not has(rules) and not has(srules):
        return []
    sql = f"""SELECT s.id, s.name, s.student_code, s.mobile, s.course, s.university, s.status, s.adm_date, s.photo_path FROM students s
              WHERE s.tenant_id=%s AND LOWER(COALESCE(s.status,'active')) <> ALL(%s) {extra_sql}"""
    params = [t_id, list(PENDENCY_SKIP_STATUS)] + list(extra_params)
    if student_ids is not None:
        sql += " AND s.id = ANY(%s)"; params.append(list(student_ids) or [0])
    studs = [s for s in q(sql + " ORDER BY s.name", params) if required_docs(rules, s.get('course')) or required_docs(srules, s.get('course'))]
    if not studs:
        return []
    ids = [s['id'] for s in studs]
    have, got_any = {}, set()
    for d in q("SELECT student_id, doc_type AS dt FROM documents WHERE student_id = ANY(%s)", (ids,)):
        got_any.add((d['student_id'], dkey(d['dt'])))
    for d in q("""SELECT student_id, doc_type AS dt, soft_received_date, file_path, hard_received_date, received_date, hard_to_provider_date, hard_to_student_date, sent_date
                  FROM documents WHERE student_id = ANY(%s) AND COALESCE(direction,'from_university')='from_university'""", (ids,)):
        h = have.setdefault((d['student_id'], dkey(d['dt'])), {'soft': False, 'hard': False})
        if d.get('soft_received_date') or d.get('file_path'):
            h['soft'] = True
        if d.get('hard_received_date') or d.get('hard_to_provider_date') or d.get('hard_to_student_date') or d.get('sent_date') or (d.get('received_date') and not d.get('soft_received_date')):
            h['hard'] = True
    med, prov, mph, pph = {}, {}, {}, {}
    try:
        for r in q("""SELECT DISTINCT ON (a.student_id) a.student_id, COALESCE(pa.name, a.name) AS name, COALESCE(NULLIF(a.phone,''), pa.phone) AS phone FROM associates a
                      LEFT JOIN parties pa ON pa.id=a.party_id WHERE a.student_id = ANY(%s) AND a.parent_id IS NULL ORDER BY a.student_id, a.id""", (ids,)):
            med[r['student_id']] = r['name']; mph[r['student_id']] = r.get('phone')
        for r in q("""SELECT DISTINCT ON (a.student_id) a.student_id, COALESCE(pa.name, a.name) AS name, COALESCE(NULLIF(a.phone,''), pa.phone) AS phone FROM references_ a
                      LEFT JOIN parties pa ON pa.id=a.party_id WHERE a.student_id = ANY(%s) AND a.parent_id IS NULL ORDER BY a.student_id, a.id""", (ids,)):
            prov[r['student_id']] = r['name']; pph[r['student_id']] = r.get('phone')
    except Exception:
        core.get_db().rollback()
    out = []
    for s in studs:
        req = required_docs(rules, s.get('course'))
        soft = [d for d in req if not have.get((s['id'], dkey(d)), {}).get('soft')]
        hard = [d for d in req if not have.get((s['id'], dkey(d)), {}).get('hard')]
        sreq = required_docs(srules, s.get('course'))
        stu = [d for d in sreq if (s['id'], dkey(d)) not in got_any]
        if soft or hard or stu:
            out.append({'student_id': s['id'], 'name': s['name'], 'student_code': s.get('student_code'), 'course': s.get('course'),
                        'university': s.get('university'), 'adm_date': s.get('adm_date'), 'level': course_level(s.get('course')),
                        'mobile': s.get('mobile'), 'mediator_phone': mph.get(s['id']), 'provider_phone': pph.get(s['id']),
                        'mediator': med.get(s['id']), 'provider': prov.get(s['id']), 'required': req, 'soft': soft, 'hard': hard,
                        'student_required': sreq, 'student': stu,
                        'has_photo': bool(s.get('photo_path'))})
    return out


def pendency_totals(rows):
    return {'students': len(rows), 'soft': sum(len(r['soft']) for r in rows), 'hard': sum(len(r['hard']) for r in rows),
            'student': sum(len(r.get('student') or []) for r in rows)}


@khata_bp.route('/api/doc-pendency')
@core.login_required
def doc_pendency():
    fs, fp = core.student_filter(session['user_id'], 's')
    rows = compute_pendency(tid(), extra_sql=fs, extra_params=fp)
    if request.args.get('count'):
        return jsonify(pendency_totals(rows))
    return jsonify({'rows': [serialize(r) for r in rows], 'totals': pendency_totals(rows)})


@khata_bp.route('/api/doc-pendency/rules', methods=['GET', 'PUT'])
@core.login_required
def doc_pendency_rules():
    t = tid()
    if request.method == 'PUT':
        if not (core.is_admin() or core.is_super_admin()):
            return jsonify({'error': 'Only an Admin can change required documents.'}), 403
        d = request.json or {}
        clean = lambda v: list(dict.fromkeys(str(x).strip()[:120] for x in (v or []) if str(x).strip()))[:40]
        mk = lambda x: {'PHD': clean(x.get('PHD')), 'PG': clean(x.get('PG')), 'UG': clean(x.get('UG')),
                        'courses': {str(c).strip()[:120]: clean(v) for c, v in (x.get('courses') or {}).items() if str(c).strip() and clean(v)}}
        import json as _j
        todo = []
        if any(x in d for x in ('PHD', 'PG', 'UG', 'courses')):
            rules = mk(d)
            q("UPDATE tenants SET univ_doc_rules=%s WHERE id=%s", (_j.dumps(rules), t), commit=True)
            todo.append((rules, 'University'))
        if isinstance(d.get('student'), dict):
            sr = mk(d['student'])
            q("UPDATE tenants SET student_doc_rules=%s WHERE id=%s", (_j.dumps(sr), t), commit=True)
            todo.append((sr, 'Student'))
        # make every required document available in the document lists
        for rules, cat in todo:
            for name in set(rules['PHD'] + rules['PG'] + rules['UG'] + [x for v in rules['courses'].values() for x in v]):
                try:
                    if not q("SELECT 1 FROM document_types WHERE tenant_id=%s AND LOWER(name)=LOWER(%s)", (t, name), one=True):
                        q("INSERT INTO document_types (tenant_id,name,category,is_active) VALUES (%s,%s,%s,TRUE)", (t, name, cat), commit=True)
                except Exception:
                    core.get_db().rollback()
        if 'student_doc_pendency' in d:
            q("UPDATE tenants SET student_doc_pendency=%s WHERE id=%s", (bool(d['student_doc_pendency']), t), commit=True)
        core.log_action('Edit', 'Required Documents', None, 'Course-wise required university documents updated')
    tr = q("SELECT COALESCE(student_doc_pendency,FALSE) AS v FROM tenants WHERE id=%s", (t,), one=True)
    return jsonify({**doc_rules(t), 'student': doc_rules(t, 'student'), 'student_doc_pendency': bool(tr and tr['v'])})
