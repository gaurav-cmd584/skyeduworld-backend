"""phd_notices.py — Ph.D notices: one record per scholar with every date, ref no. and examiner
needed for the university's Ph.D letters (pre-submission to viva-voce), an Excel import from the
master sheet, a completeness check, date/ref suggestions from the usual process pattern, and
print-ready notices on the university letterhead.

API prefix /api/phd-notices (falls under the 'phd' plan module)."""
import re, sys, html as htmlmod
from datetime import date, datetime, timedelta
from flask import Blueprint, request, jsonify, session
from psycopg2.extras import Json

core = sys.modules.get('app')
if core is None or not hasattr(core, 'q'):
    _main = sys.modules.get('__main__')
    core = _main if (_main is not None and hasattr(_main, 'q')) else __import__('app')
q, q_ret, serialize = core.q, core.q_ret, core.serialize
pn_bp = Blueprint('phd_notices', __name__)


# --------------------------------------------------------------------------- fields
# key, label, group, type ('text' | 'date' | 'long'), header aliases (normalised: lowercase letters/digits only)
FIELDS = [
    ('student_name', 'Student Name', 'student', 'text', ['studentname', 'name', 'scholarname', 'nameofthescholar']),
    ('enrollment_no', 'Enrollment No.', 'student', 'text', ['enrollmentno', 'enrolmentno', 'enrollmentnumber', 'regno', 'registrationno']),
    ('subject', 'Subject', 'student', 'text', ['subject']),
    ('department_school', 'Department / School', 'student', 'text', ['departmentschool', 'department', 'school']),
    ('guide_name', 'Guide (Supervisor)', 'student', 'text', ['guidename', 'supervisorname', 'supervisor', 'guide']),
    ('guide_designation', 'Guide Designation', 'student', 'text', ['guidedesignation']),
    ('co_guide', 'Co-Guide', 'student', 'text', ['coguidename', 'coguide']),
    ('approved_topic', 'Approved Topic', 'student', 'long', ['approvedtopic', 'researchtopic', 'thesistitle', 'topic']),

    ('father_name', "Father's Name", 'reg', 'text', ['fathersname', 'fathername']),
    ('mother_name', "Mother's Name", 'reg', 'text', ['mothername', 'mothersname']),
    ('gender', 'Gender', 'reg', 'text', ['gender']),
    ('dob', 'Date of Birth', 'reg', 'text', ['dob', 'dateofbirth']),
    ('scholar_mode', 'Part-Time / Full-Time', 'reg', 'text', ['parttimefulltime', 'studymode']),
    ('mobile', 'Contact No.', 'reg', 'text', ['contactno', 'mobileno', 'mobile']),
    ('email', 'E-mail ID', 'reg', 'text', ['emailid', 'email']),
    ('student_address', 'Scholar Address', 'reg', 'long', ['address', 'studentaddress']),
    ('admission_letter_date', 'Admission Letter Date', 'reg', 'date', ['givenadmissionletter', 'admissionletterdate']),
    ('cw_certificate_date', 'Course Work Certificate Date', 'reg', 'date', ['givencwcertificate', 'cwcertificatedate']),
    ('cwe_date', 'Course Work Exam Date', 'reg', 'date', ['cwedate', 'courseworkexamdate']),
    ('drc_date', 'RAC / DRC Meeting Date (topic approved)', 'reg', 'date', ['givendrcdate', 'drcdate', 'racdate', 'racmeetingdate']),
    ('drc_letter_date', 'Registration & Topic Approval Letter Date', 'reg', 'date', ['givendrcletter', 'drcletterdate', 'topicapprovalletterdate']),

    ('presub_notice_date', 'Pre-submission Notice Date', 'presub', 'date', ['presubmissionnoticedate']),
    ('presub_notice_ref', 'Pre-submission Notice Ref No.', 'presub', 'text', ['presubmissionnoticerefno', 'presubmissionnoticeref']),
    ('presub_date', 'Pre-submission Seminar Date (15.1)', 'presub', 'date', ['151presubmissiondate', 'presubmissiondate']),
    ('presub_approval_date', 'Pre-submission Approval Date', 'presub', 'date', ['presubmissionapprovaldate']),
    ('presub_members', 'Pre-submission Committee Members (optional)', 'presub', 'long', ['presubmissionmembers']),

    ('thesis_submission_date', 'Thesis Submission Date', 'panel', 'date', ['thesissubmissiondate']),
    ('thesis_submission_ref', 'Thesis Submission Ref No.', 'panel', 'text', ['thesissubmissionrefno', 'thesissubmissionref']),
    ('panel_approval_date', 'Panel Approval Date', 'panel', 'date', ['panelapprovaldate']),
    ('panel_examiner_1', 'Panel Examiner 1', 'panel', 'long', ['panelexaminer1']),
    ('panel_examiner_2', 'Panel Examiner 2', 'panel', 'long', ['panelexaminer2']),
    ('panel_examiner_3', 'Panel Examiner 3', 'panel', 'long', ['panelexaminer3']),
    ('panel_examiner_4', 'Panel Examiner 4', 'panel', 'long', ['panelexaminer4']),

    ('eval_examiner_name', 'External Examiner 1 (Thesis Evaluation) Name', 'eval', 'text', ['thesisevalutaionexaminername', 'thesisevaluationexaminername']),
    ('eval_examiner_address', 'External Examiner 1 Address', 'eval', 'long', ['thesisexamineraddress']),
    ('viva_examiner_name', 'External Examiner 2 (Viva) Name', 'eval', 'text', ['vivaexaminername']),
    ('viva_examiner_address', 'External Examiner 2 Address', 'eval', 'long', ['vivavoceexamineraddress', 'vivaexamineraddress']),
    ('consent_letter_date', 'Consent Letter Date', 'eval', 'date', ['consentletterdate']),
    ('consent_eval_date', 'Consent Date for Thesis Evaluation', 'eval', 'date', ['consentdateforthesisevaluation']),
    ('eval_letter_date', 'Thesis Evaluation Letter Date', 'eval', 'date', ['thesisevalutaionletterdate', 'thesisevaluationletterdate']),
    ('eval_letter_ref', 'Thesis Evaluation Letter Ref No.', 'eval', 'text', ['thesisevaluationletterref', 'thesisevaluationletterrefno', 'tellrefno']),
    ('handover_date', 'Thesis Handover / Sent Date', 'eval', 'date', ['thesishandoverbypostormailcertificatedate', 'thesishandoverdate']),
    ('report_approval_date', 'Thesis Report Approval Date', 'eval', 'date', ['thesisreportapprovaldate']),

    ('viva_examiner_approval_date', 'Viva Examiner Approval Date', 'viva', 'date', ['vivaexaminerapprovaldate']),
    ('viva_consent_request_date', 'Viva Consent Request Date', 'viva', 'date', ['vivaconsentrequestdate']),
    ('viva_consent_approval_date', 'Viva Consent Approval Date', 'viva', 'date', ['vivaconsentapprovaldate']),
    ('viva_invitation_date', 'Viva Invitation Date', 'viva', 'date', ['vivainvitationdate']),
    ('viva_notice_date', 'Viva-Voce Notice Date', 'viva', 'date', ['vivavocenoticedate']),
    ('viva_notice_ref', 'Viva-Voce Notice Ref No.', 'viva', 'text', ['vivavocenoticeref', 'vivavocenoticerefno']),
    ('viva_date', 'Viva-Voce Date', 'viva', 'date', ['vivadate']),
    ('viva_status', 'Viva Status', 'viva', 'text', ['vivastatus', 'vivadone']),

    ('notification_ref', 'Ph.D Notification Ref No.', 'result', 'text', ['phdnotificationref', 'notificationref']),
    ('notification_date', 'Ph.D Notification Date', 'result', 'date', ['notificationdate']),
    ('pdc_issued', 'Provisional Degree Certificate (PDC) Issued', 'result', 'text', ['issuedpdc']),
]
FIELD = {f[0]: {'key': f[0], 'label': f[1], 'group': f[2], 'type': f[3]} for f in FIELDS}
KEYS = [f[0] for f in FIELDS]
DATE_KEYS = [f[0] for f in FIELDS if f[3] == 'date']
ALIAS = {}
for _k, _l, _g, _t, _al in FIELDS:
    for _a in _al:
        ALIAS.setdefault(_a, _k)
GROUPS = [('student', 'Scholar'), ('reg', 'Admission & Registration'), ('presub', 'Pre-submission'), ('panel', 'Thesis Submission & Panel'),
          ('eval', 'Examiners & Thesis Evaluation'), ('viva', 'Viva-Voce'), ('result', 'Result')]

# order in which the dates normally happen (used to warn about dates out of order)
DATE_ORDER = ['presub_notice_date', 'presub_date', 'presub_approval_date', 'thesis_submission_date', 'panel_approval_date',
              'consent_letter_date', 'consent_eval_date', 'eval_letter_date', 'handover_date', 'report_approval_date',
              'viva_consent_request_date', 'viva_invitation_date', 'viva_notice_date', 'viva_date', 'notification_date']

STAGES = [('none', 'Not started'), ('presub', 'Pre-submission'), ('eval', 'Thesis evaluation'), ('viva', 'Viva-voce'), ('done', 'Completed')]

# --------------------------------------------------------------------------- process pattern
# (target, source, days, kind). 'rule' = same gap in nearly every past case; 'estimate' = typical gap, check it.
RULES = [
    ('presub_approval_date', 'presub_date', 0), ('presub_date', 'presub_approval_date', 0),
    ('panel_approval_date', 'thesis_submission_date', 1), ('thesis_submission_date', 'panel_approval_date', -1),
    ('consent_letter_date', 'panel_approval_date', 0), ('panel_approval_date', 'consent_letter_date', 0),
    ('consent_eval_date', 'consent_letter_date', 1), ('consent_letter_date', 'consent_eval_date', -1),
    ('eval_letter_date', 'consent_eval_date', 1), ('consent_eval_date', 'eval_letter_date', -1),
    ('handover_date', 'eval_letter_date', 0), ('eval_letter_date', 'handover_date', 0),
    ('viva_consent_request_date', 'report_approval_date', 1), ('report_approval_date', 'viva_consent_request_date', -1),
    ('viva_invitation_date', 'viva_consent_request_date', 0), ('viva_consent_request_date', 'viva_invitation_date', 0),
    ('viva_notice_date', 'viva_invitation_date', 0), ('viva_invitation_date', 'viva_notice_date', 0),
]
ESTIMATES = [  # tried in this order, one at a time
    ('drc_letter_date', 'drc_date', 4), ('drc_date', 'drc_letter_date', -4),
    ('viva_notice_date', 'viva_date', -7), ('report_approval_date', 'handover_date', 6), ('handover_date', 'report_approval_date', -6),
    ('presub_date', 'presub_notice_date', 4), ('presub_notice_date', 'presub_date', -4), ('viva_date', 'viva_notice_date', 7),
    ('presub_approval_date', 'thesis_submission_date', -23), ('thesis_submission_date', 'presub_approval_date', 23),
]
PATTERN = [  # shown on the page so staff know where suggestions come from
    ('RAC / DRC meeting → topic approval letter', 'about 4 days (2–6)', 'estimate'),
    ('Pre-submission seminar → approval', 'same day', 'rule'),
    ('Thesis submission → panel approval', '+1 day (sometimes same day)', 'rule'),
    ('Panel approval → consent letter', 'same day', 'rule'),
    ('Consent letter → consent for evaluation', '+1 day', 'rule'),
    ('Consent for evaluation → evaluation letter', '+1 day', 'rule'),
    ('Evaluation letter → thesis handover', 'same day (usually)', 'rule'),
    ('Report approval → viva consent request', '+1 day', 'rule'),
    ('Viva consent request → viva invitation → viva notice', 'same day', 'rule'),
    ('Pre-submission notice → seminar', 'about 4 days (2–6)', 'estimate'),
    ('Thesis handover → report approval', 'about 6 days (5–12)', 'estimate'),
    ('Viva notice → viva-voce', 'about 7 days (4–8)', 'estimate'),
    ('Pre-submission approval → thesis submission', 'about 3 weeks (varies a lot)', 'estimate'),
]
REF_FIELDS = {  # ref field -> (profile prefix key, date it belongs to)
    'presub_notice_ref': ('presub_ref_prefix', 'presub_notice_date'),
    'eval_letter_ref': ('eval_ref_prefix', 'eval_letter_date'),
    'thesis_submission_ref': ('thesis_ref_prefix', 'thesis_submission_date'),
    'viva_notice_ref': ('viva_ref_prefix', 'viva_notice_date'),
    'notification_ref': ('notification_ref_prefix', 'notification_date'),
}
DEFAULT_SCHOOLS = """Science: Physics, Chemistry, Mathematics, Zoology, Botany, Bio Chemistry, Biochemistry, Biotechnology, Microbiology, Environmental Science, Life Science
Commerce and Management: Commerce, Management, Business Administration
Humanities: English, Hindi, History, Political Science, Psychology, Sociology, Education, Physical Education, Journalism and Mass Communication, Social Work, Public Administration, Economics, Geography, Philosophy, Sanskrit
Law: Law
Engineering: Computer Science & Engineering, Computer Science, Computer Application, Electronics and Communication Engineering, Mechanical Engineering, Civil Engineering, Electrical Engineering, Information Technology"""


def _initials(name):
    w = [x for x in re.split(r'[^A-Za-z]+', name or '') if x and x.lower() not in ('of', 'the', 'and', 'for')]
    return ''.join(x[0].upper() for x in w)[:6] or 'UNIV'


def default_profile(univ):
    ini = _initials(univ)
    return {
        'university_name': univ or '', 'address': '', 'from_address': '', 'header_caption': 'DEPARTMENT OF RESEARCH',
        'vc_title': "Hon'ble Vice Chancellor", 'dean_title': 'Dean Research', 'registrar_title': 'Registrar',
        'coe_title': 'Controller of Examination', 'viva_venue': f'conference hall, {univ}' if univ else 'conference hall',
        'notice_venue': 'University Campus', 'cc_list': "Hon'ble Vice Chancellor\nHead of Department\nResearch Supervisor\nOffice Copy",
        'presub_ref_prefix': f'{ini}/PPTS/', 'viva_ref_prefix': f'{ini}/PHD/VVE/', 'notification_ref_prefix': f'{ini}/PHD/NO/',
        'thesis_ref_prefix': '', 'eval_ref_prefix': f'{ini}/PHD/TEL/', 'office_caption': 'OFFICE OF THE RESEARCH AND DEVELOPMENT CELL',
        'norms_text': f'{ini} norms', 'ref_digits': 3, 'examiner_designation': 'Professor', 'supervisor_designation': 'Professor',
        'eval_fee': 1000, 'viva_fee': 2000, 'default_comment': 'Satisfactory and recommended to award Ph.D. degree', 'schools': DEFAULT_SCHOOLS, 'header_image': '', 'footer_image': '',
        'research_email': '', 'city_line': '', 'regulation_from': '2022-11-07',
        'regulation_old': 'UGC (Minimum Standards and Procedure for the Award of M.Phil./Ph.D. Degrees) Regulations, 2016',
        'regulation_new': 'UGC Ph.D Regulations 2022',
    }


# --------------------------------------------------------------------------- notices
def _cc(p):
    items = [x.strip() for x in str(p.get('cc_list') or '').split('\n') if x.strip()]
    if not items:
        return ''
    return '<div class="cc"><b>CC to:</b><ol>' + ''.join(f'<li>{_h(x)}</li>' for x in items) + '</ol></div>'


def _h(v):
    return htmlmod.escape(str(v or ''))


class _R:
    """Value helper for templates: blanks are shown as a highlighted line so nothing goes out half-filled unnoticed."""
    def __init__(self, data, prof, datefmt):
        self.d, self.prof, self.fmt = data, prof, datefmt

    def __call__(self, key):
        v = str(self.d.get(key) or '').strip()
        if not v:
            return f'<span class="blank" title="{_h(FIELD[key]["label"])} is empty">{_h(FIELD[key]["label"])}</span>'
        if FIELD[key]['type'] == 'date':
            return _h(fmt_date(v, self.fmt))
        return _h(v).replace('\n', '<br>')

    def p(self, key):
        return _h(self.prof.get(key))

    def lines(self, key):
        return '<br>'.join(_h(x) for x in str(self.prof.get(key) or '').split('\n') if x.strip())

    def opt(self, key):
        """Value or '' (for forms where an empty value is simply left for the person to write in)."""
        v = str(self.d.get(key) or '').strip()
        if not v:
            return ''
        return _h(fmt_date(v, self.fmt)) if FIELD[key]['type'] == 'date' else _h(v).replace('\n', '<br>')

    def person(self, name_key, addr_key):
        a = str(self.d.get(addr_key) or '').strip()
        return self(name_key) + ('<br>' + _h(a).replace('\n', '<br>') if a else '')


def _to_vc(r):
    addr = r.lines('address')
    return f'<p>To<br>{r.p("vc_title")}<br>{r.p("university_name")}' + (f'<br>{addr}' if addr else '') + '</p>'


def _sig(*lines, align='right'):
    return f'<div class="sig {align}">' + '<br>'.join(lines) + '</div>'


def _dated(r, key, ref=None):
    left = f'Ref No.: {r(ref)}' if ref else ''
    return f'<div class="dl"><span>{left}</span><span>Date: {r(key)}</span></div>'


def _scholar_table(r):
    return ('<table class="kv">'
            f'<tr><td>Name of the Scholar</td><td>:-</td><td>{r("student_name")}</td></tr>'
            f'<tr><td>Enrollment No.</td><td>:-</td><td>{r("enrollment_no")}</td></tr>'
            f'<tr><td>Subject</td><td>:-</td><td>{r("subject")}</td></tr>'
            f'<tr><td>Topic</td><td>:-</td><td>{r("approved_topic")}</td></tr></table>')


def n_presub_notice(r):
    return (_dated(r, 'presub_notice_date', 'presub_notice_ref') + '<h2>NOTICE</h2>'
            f'<p class="j">Pre-PhD thesis submission presentation of {r("student_name")} will be conducted on {r("presub_date")} in front of '
            f'research advisory committee to evaluate online/offline thesis of {r("student_name")}, Reg No. {r("enrollment_no")} having topic '
            f'“{r("approved_topic")}.”</p>'
            + (f'<p class="members">{r("presub_members")}</p>' if str(r.d.get('presub_members') or '').strip() else '')  # optional: printed only when filled
            + _sig(r.p('dean_title')) + _cc(r.prof))


def n_presub_report(r):
    return ('<h2>THESIS PRE-SUBMISSION REPORT</h2>' + _dated(r, 'presub_approval_date') +
            f'<p class="j">The Pre-Submission seminar was held on {r("presub_date")} of Mr./Ms. {r("student_name")} has presented his/her thesis '
            f'entitled “{r("approved_topic")}.”</p><p class="j">He/She has done corresponding corrections and comments (if any) in his/her thesis '
            'guided by the committee and allowed for the final submission of thesis.</p>'
            f'<div class="two"><div>Checked By<br>(Research Department)</div><div>Approved by<br>({r.p("dean_title")})</div></div>' + _cc(r.prof))


def n_panel_to_vc(r):
    return (_dated(r, 'panel_approval_date') + _to_vc(r) +
            f'<p><b>Sub: -</b> Recommended list of Panel of Examiners, regarding Ph.D. thesis evaluation of {r("student_name")}.</p>'
            '<p>Respected Sir,</p><p class="j ind">Please find attached list of panel of examiners as received from the supervisor. '
            'You are requested to approve at least two External Examiners from the attached list.</p>'
            '<p class="ind">Necessary approval may kindly be accorded.</p><p>Thanking You.</p>'
            + _sig(r.p('dean_title'), r.p('university_name')) + f'<div class="sig left" style="margin-top:28px">({r.p("vc_title")})</div>' + _cc(r.prof))


def n_panel_list(r):
    cell = lambda k: f'<td>{r(k)}</td>'
    return (_dated(r, 'thesis_submission_date') + _to_vc(r) +
            f'<p><b>Sub: -</b> Submitting the panel of external examiners for the evaluation of the thesis of {r("student_name")} in '
            f'{r("subject")} with enrollment no. {r("enrollment_no")}.</p><p>Respected Sir,</p>'
            f'<p class="j ind">As per the above mentioned subject, please find the below mentioned list of external examiners for the evaluation '
            f'of the thesis of {r("student_name")} in {r("subject")}, Enrollment no. {r("enrollment_no")} on the topic of “{r("approved_topic")}.”</p>'
            '<table class="grid"><tr><th colspan="2">External Examiners</th></tr>'
            f'<tr><td>{r.person("eval_examiner_name", "eval_examiner_address")}</td>{cell("panel_examiner_1")}</tr>'
            f'<tr>{cell("panel_examiner_4")}{cell("panel_examiner_2")}</tr>'
            f'<tr>{cell("panel_examiner_3")}<td>{r.person("viva_examiner_name", "viva_examiner_address")}</td></tr></table>'
            + _sig('Research Supervisor', f'Name: {r("guide_name")}', r.p('university_name'), align='left'))


def _consent_req(r, name, addr):
    return (_dated(r, 'consent_letter_date') + f'<p>To,<br>{r.person(name, addr)}</p>'
            '<p><b>Sub: -</b> Regarding consent for the evaluation of Ph.D. Thesis.</p><p>Dear Sir/Madam,</p>'
            f'<p class="j ind">I am privileged to inform you that out of approved panel of examiners in the subject of {r("subject")}, your name '
            f'has been recommended by the {r.p("vc_title")} for evaluation of the thesis for our research scholar {r("student_name")} of PhD '
            f'thesis. For the same thesis entitled “{r("approved_topic")}” is enclosed for evaluation.</p>'
            '<p>Your Consent is awaited.</p><p>Thank You.</p>' + _sig(r.p('dean_title'), r.p('university_name')) + _cc(r.prof))


def n_consent_ex1(r): return _consent_req(r, 'eval_examiner_name', 'eval_examiner_address')
def n_consent_ex2(r): return _consent_req(r, 'viva_examiner_name', 'viva_examiner_address')


def n_consent_eval(r):
    return (_dated(r, 'consent_eval_date') + '<h2>CONSENT TO EVALUATE THE Ph.D THESIS</h2>'
            f'<p class="j">I am pleased to inform that the external examiners as selected by the {r.p("vc_title")}, {r("eval_examiner_name")} &amp; '
            f'{r("viva_examiner_name")}, have given their consent telephonically to evaluate the thesis of the following Candidate:</p>'
            + _scholar_table(r) + _sig(r.p('dean_title'), 'Research Department') + _cc(r.prof))


def _eval_letter(r, name, addr):
    frm = r.lines('from_address')
    return (_dated(r, 'eval_letter_date') + f'<p>From:<br>{r.p("dean_title")}<br>{r.p("university_name")}' + (f'<br>{frm}' if frm else '') + '</p>'
            f'<p>To,<br>{r.person(name, addr)}</p><p><b>Subject:</b> Regarding Evaluation of Ph.D. Thesis.</p><p>Dear Sir/Madam,</p>'
            f'<p class="j ind">With reference to above subject kindly find the Ph.D. thesis entitled “{r("approved_topic")}” submitted by '
            f'{r("student_name")} (Reg No - {r("enrollment_no")} in {r("subject")}) for the evaluation.</p>'
            '<p class="j ind">Kindly evaluate the same and send your evaluation report as soon as possible on address or email as mentioned above.</p>'
            '<p class="j ind">Kindly send the duly filled remuneration bill attached herewith so that payment can be made in time.</p>'
            '<p class="ind">Thanking you for your kind cooperation.</p>' + _sig(f'({r.p("dean_title")})')
            + '<p><b>Enclosed:</b><br>A. Thesis of the research scholar<br>B. Performa of the Thesis Evaluation Report<br>C. Remuneration Bill</p>' + _cc(r.prof))


def n_eval_ex1(r): return _eval_letter(r, 'eval_examiner_name', 'eval_examiner_address')
def n_eval_ex2(r): return _eval_letter(r, 'viva_examiner_name', 'viva_examiner_address')


def n_handover(r):
    return (_dated(r, 'handover_date') + '<h2>THESIS HANDOVER CERTIFICATE</h2>'
            f'<p class="j">The Thesis is handed over / sent by mail to the External Examiners {r("eval_examiner_name")} &amp; {r("viva_examiner_name")} '
            'for the evaluation of the following Candidate:</p>' + _scholar_table(r) + _sig(r.p('dean_title'), 'Research Department') + _cc(r.prof))


def n_report_to_vc(r):
    return (_dated(r, 'report_approval_date') + _to_vc(r) +
            f'<p><b>Sub: -</b> PhD Thesis evaluation report of {r("student_name")} in {r("subject")}.</p><p>Respected Sir,</p>'
            f'<p class="j ind">Please find enclosed the thesis evaluation reports of External Examiners (2 Nos.) &amp; Supervisor of '
            f'{r("student_name")} in Department of {r("subject")} Reg. No. {r("enrollment_no")}.</p>'
            f'<p>Kindly approve one examiner from the following-</p><ol class="ex"><li>{r("viva_examiner_name")}</li><li>{r("eval_examiner_name")}</li></ol>'
            '<p class="ind">Necessary approval may kindly be accorded.</p><p>Thanking You.</p>' + _sig(r.p('dean_title'), r.p('university_name'))
            + '<p><i>*Encl. (Examiners &amp; Supervisor Report)</i></p>' + f'<div class="sig left">({r.p("vc_title")})</div>' + _cc(r.prof))


def n_viva_consent_request(r):
    return (_dated(r, 'viva_consent_request_date') + f'<p>To,<br>{r.person("viva_examiner_name", "viva_examiner_address")}</p>'
            '<p><b>Sub: -</b> Regarding the Viva-Voce Examination.</p><p>Dear Sir/Madam,</p>'
            f'<p class="j ind">I am privileged to inform you that your name has been recommended by the {r.p("vc_title")} for the Viva-Voce examination '
            f'for our research scholar {r("student_name")} in the subject of {r("subject")} Reg No. {r("enrollment_no")}.</p>'
            '<p>Your Consent is awaited.</p><p>Thank You.</p>' + _sig(r.p('dean_title'), r.p('university_name')) + _cc(r.prof))


def n_viva_consent(r):
    return (_dated(r, 'viva_consent_request_date') + '<h2>CONSENT FOR THE VIVA-VOCE EXAMINATION</h2>'
            f'<p class="j">As per the telephonic conversation held with {r("viva_examiner_name")}, he/she has accepted the invitation to appear in '
            f'person/online (virtual mode) for the Viva-Voce examination of {r("student_name")} in the subject of {r("subject")}, Reg. No. '
            f'{r("enrollment_no")}, thesis entitled “{r("approved_topic")}”.</p>' + _sig(r.p('dean_title'), r.p('university_name')) + _cc(r.prof))


def n_viva_invitation(r):
    return (_dated(r, 'viva_invitation_date') + f'<p>To,<br>{r.person("viva_examiner_name", "viva_examiner_address")}</p>'
            '<p><b>Subject:</b> Invitation for conducting Viva-Voce Examination as a Subject Expert.</p><p>Dear Sir/Madam,</p>'
            f'<p class="j ind">It gives us pleasure in announcing that Research Scholar {r("student_name")} who is registered under the supervision of '
            f'{r("guide_name")} from {r.p("university_name")}, has submitted his/her final work of research thesis.</p>'
            f'<p class="j ind">The {r.p("vc_title")} has suggested your name and extended an invitation for final Viva-Voce examination scheduled on '
            f'{r("viva_date")} at {r.p("viva_venue")}. You are kindly invited for the same.</p><p>Thank You.</p>'
            + _sig(r.p('dean_title'), r.p('university_name')) + _cc(r.prof))


def n_viva_notice(r):
    return (_dated(r, 'viva_notice_date', 'viva_notice_ref') + '<h2>PH.D VIVA-VOCE NOTICE</h2>'
            '<p class="j">This is to inform all concerned that the Viva-Voce Examination of the Ph.D. research scholar(s), as per the provisions of the '
            'UGC (Minimum Standards and Procedure for Award of Ph.D. Degree) Regulations, and the Ph.D. Ordinance of the University, shall be '
            'conducted as per the schedule given below:</p><table class="grid kv2">'
            f'<tr><td>Name of the Research Scholar:</td><td>{r("student_name")}</td></tr>'
            f'<tr><td>Enrollment No.:</td><td>{r("enrollment_no")}</td></tr>'
            f'<tr><td>Programme/Subject:</td><td>{r("subject")}</td></tr>'
            f'<tr><td>Title of the Thesis:</td><td>{r("approved_topic")}</td></tr>'
            f'<tr><td>Date of Viva-Voce:</td><td>{r("viva_date")}</td></tr>'
            f'<tr><td>Venue:</td><td>{r.p("notice_venue")}</td></tr></table>'
            '<p class="j">The Viva-Voce Examination shall be conducted by the duly approved External Examiner, along with the Supervisor(s), as '
            'recommended by the Doctoral Research Committee (DRC) and approved by the competent authority.</p>'
            + _sig(r.p('registrar_title')) + _cc(r.prof))


def n_viva_result(r):
    return (_dated(r, 'viva_date') + _to_vc(r) +
            f'<p><b>Sub: -</b> Viva-Voce result approval of {r("student_name")} in {r("subject")}.</p><p>Respected Sir,</p>'
            f'<p class="j ind">Please find enclosed the Viva-Voce report of PhD Student {r("student_name")} in Subject of {r("subject")}. '
            'Necessary approval may kindly be accorded.</p><p>Thanking You.</p>' + _sig(r.p('dean_title'), r.p('university_name'))
            + f'<div class="sig left" style="margin-top:28px">({r.p("vc_title")})</div>')


def n_forward_coe(r):
    addr = r.lines('address')
    return (_dated(r, 'viva_date') + f'<p>To<br>{r.p("coe_title")}<br>{r.p("university_name")}' + (f'<br>{addr}' if addr else '') + '</p>'
            f'<p><b>Sub: -</b> Forwarding PhD file of {r("student_name")} in {r("subject")}.</p><p>Dear Sir,</p>'
            f'<p class="j ind">Please find enclosed PhD File of {r("student_name")} in {r("subject")} ({r("department_school")}). Please issue PhD '
            'Notification letter and send this file to registrar for issuing the Provisional Certificate.</p><p>Thanking You.</p>'
            + _sig(r.p('dean_title'), r.p('university_name')) + f'<div class="sig left" style="margin-top:28px">({r.p("coe_title")})</div>')




# --------------------------------------------------------------------------- multi-page forms
# A body may hold several pages: '<!--PAGE:lh-->' starts a page with the letterhead, '<!--PAGE:plain-->' one without.
def _one_line(addr_html):
    """Address lines joined with commas for a single dotted line ('Professor,' + 'Dept' -> 'Professor, Dept')."""
    return ', '.join(x.strip().rstrip(',').strip() for x in addr_html.split('<br>') if x.strip().rstrip(','))


def _ln(label, value='', extra=''):
    """'Label: value' on a dotted line that runs to the right edge (value printed on the line when known)."""
    return f'<div class="ln"><b>{label}</b><span>{value}</span>{extra}</div>'


def _ln2(l1, v1, l2, v2):
    return f'<div class="ln2">{_ln(l1, v1)}{_ln(l2, v2)}</div>'


def _blank_lines(n):
    return '<div class="bl"></div>' * n


_ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen',
         'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen']
_TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']


def rupees_words(n):
    """1000 -> 'Rupees One Thousand Only' (Indian system: thousand, lakh, crore)."""
    n = int(n or 0)
    if n <= 0:
        return ''

    def two(x):
        return _ONES[x] if x < 20 else (_TENS[x // 10] + (' ' + _ONES[x % 10] if x % 10 else ''))

    def three(x):
        return ((_ONES[x // 100] + ' Hundred' + (' ' if x % 100 else '')) if x >= 100 else '') + (two(x % 100) if x % 100 else '')
    parts = []
    for div, name in ((10000000, 'Crore'), (100000, 'Lakh'), (1000, 'Thousand')):
        if n >= div:
            parts.append(three(n // div) + ' ' + name); n %= div
    if n:
        parts.append(three(n))
    return 'Rupees ' + ' '.join(parts) + ' Only'


EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
PHONE_RE = re.compile(r'(?<![\w.])\+?\d[\d\s-]{8,15}\d(?![\w@])')


def contact_bits(addr):
    """Email and mobile found in an examiner's address text, and the address without them."""
    addr = str(addr or '')
    email = (EMAIL_RE.search(addr) or [None])[0] if EMAIL_RE.search(addr) else ''
    phone, rest = '', EMAIL_RE.sub('', addr)
    for m in PHONE_RE.finditer(rest):  # 10 to 12 digits = phone (a 6-digit PIN code is left alone)
        dg = re.sub(r'\D', '', m.group(0))
        if 10 <= len(dg) <= 12:
            phone = phone or (dg[-10:] if dg.startswith('91') and len(dg) == 12 else dg)
            rest = rest.replace(m.group(0), '')
    rest = re.sub(r'(?i)\b(e-?mail|mail)(\s*id)?\s*[:.\-]*\s*(?=[,;]|\n|$)|\b(mob(ile)?|ph(one)?|contact|tel)(\s*no\.?)?\s*[:.\-]*\s*(?=[,;]|\n|$)', '', rest)
    lines = [re.sub(r'\s*,\s*,+', ',', l).strip(' ,;:-') for l in rest.split('\n')]
    return email, phone, '\n'.join(l for l in lines if l)


def subject_code(subj):
    w = [x for x in re.split(r'[^A-Za-z]+', str(subj or '')) if x and x.lower() not in ('and', 'of', 'the', 'in')]
    if not w:
        return 'GEN'
    return (w[0][:3] if len(w) == 1 else ''.join(x[0] for x in w)).upper()


def eval_ref(r, n):
    """Ref no. of the evaluation letter: the record's own ref, else built from the subject and the letter date, + examiner no."""
    own = str(r.d.get('eval_letter_ref') or '').strip()
    if own:
        return f'{own}/{n}'
    try:
        dd = date.fromisoformat(str(r.d.get('eval_letter_date') or '')[:10]).strftime('%d%m%y')
    except Exception:
        dd = ''
    enr = re.sub(r'\W', '', str(r.d.get('enrollment_no') or ''))[-3:]
    return '/'.join(x for x in [str(r.prof.get('eval_ref_prefix') or '').rstrip('/'), subject_code(r.d.get('subject')), dd, enr, str(n)] if x)


def _dept(r):
    sub = str(r.d.get('subject') or '').strip()
    return _h(sub if sub.lower().startswith('department') else f'Department of {sub}') if sub else ''


def _tick(on):
    return '<span class="tk">&#10004;</span>' if on else '<span class="tk x">&#10008;</span>'


def _bill(r, name_html, desig, email, phone, addr_html, purpose_label, purpose, amount):
    amt = int(amount or 0)
    return (f'<!--PAGE:plain--><div style="text-align:center"><b style="font-size:14pt">{r.p("university_name")}</b><br>(Remuneration Bill for Examiner)</div>'
            '<table class="grid bill">'
            f'<tr><td>Name of Examiner</td><td><b>{name_html}</b></td></tr><tr><td>Designation</td><td>{_h(desig)}</td></tr><tr><td>Email</td><td>{_h(email)}</td></tr>'
            f'<tr><td>Official Address</td><td>{addr_html}</td></tr><tr><td>{purpose_label}</td><td>{purpose}</td></tr>'
            '<tr><td>Bank Name</td><td></td></tr><tr><td>Account Holder Full Name</td><td></td></tr><tr><td>Bank Account Number</td><td></td></tr>'
            '<tr><td>IFSC Code</td><td></td></tr><tr><td>PAN Number</td><td></td></tr></table><div class="frm" style="margin-top:5mm">'
            + _ln('Amount (Figures):', f'Rs. {amt:,}/-' if amt else '') + _ln('Amount (Words):', rupees_words(amt)) + _ln('Mobile Number:', _h(phone)) + '</div>'
            '<p style="text-align:center;margin-top:9mm"><b><u>VOUCHER VERIFIED BY</u></b></p><div class="frm">' + _ln('Dean/HOD (Name &amp; Signature)') + '</div>'
            '<p style="text-align:center;margin-top:7mm"><b><u>FOR ACCOUNT OFFICE USE ONLY</u></b></p><div class="frm">'
            + '<div class="ln3">' + _ln('Bill No.') + _ln('Date') + _ln('Amount') + '</div>' + _ln2('Total Rupees paid in digit', '', 'or words', '') + _blank_lines(1)
            + _ln2('By cash/by cheque no.', '', 'D.D. no.', '') + '</div>'
            '<div class="two" style="margin-top:22mm"><div>Accountant</div><div style="text-align:center">A.F.O.</div><div>Cashier</div></div>')


def _eval_pack(r, name, addr, n):
    email, phone, clean = contact_bits(r.d.get(addr))
    ex_addr = '<br>'.join(_h(x) for x in clean.split('\n') if x.strip())
    full_addr = '<br>'.join(_h(x) for x in str(r.d.get(addr) or '').split('\n') if x.strip())
    desig = r.prof.get('examiner_designation') or ''
    comment = _h(r.prof.get('default_comment') or '')
    frm = r.lines('from_address') or r.lines('address')
    letter = (f'<div class="ofc">{_h(r.prof.get("office_caption"))}</div>'
              f'<div class="dl"><span>Ref. No. {_h(eval_ref(r, n))}</span><span>Date: {r("eval_letter_date")}</span></div>'
              f'<p>To,<br>{r(name)}' + (f'<br>{full_addr}' if full_addr else '') + '</p>'
              f'<p><b>Subject:</b> Evaluation of Ph.D. Thesis ({r("subject")})</p><p>Dear Sir/Madam,</p>'
              f'<p class="j">It gives me great pleasure to inform you that you have been appointed as an external examiner by the Vice-Chancellor '
              f'for evaluation of the Ph.D. Thesis of the following student.</p>'
              '<table class="grid kv2">'
              f'<tr><td>Name of Scholar</td><td>{r("student_name")}</td></tr><tr><td>Enrollment No.</td><td>{r("enrollment_no")}</td></tr>'
              f'<tr><td>Title of Thesis</td><td>{r("approved_topic")}</td></tr></table>'
              f'<p class="j">Evaluation report and Remuneration bill must be sent by Speed Post/Mail to Research department after evaluation of the '
              f'thesis. The honorarium will be paid as per {_h(r.prof.get("norms_text"))}.</p>'
              f'<div class="sig left" style="margin-top:12mm">With Regards<br>{r.p("dean_title")}<br>{r.p("university_name")}' + (f'<br>{frm}' if frm else '') + '</div>'
              '<p style="margin-top:8mm"><b>Enclosed:</b><br>1. Thesis Copy<br>2. Remuneration Bill<br>3. Examiner Report Proforma</p>')
    crit = ['Introduction', 'Review of Literature', 'Material and Methods', 'Analysis of data and discussion of findings',
            'Summary, Conclusion and Recommendation', 'Research Contribution/Publication Originality', 'References - use of proper format']
    proforma = ('<!--PAGE:plain--><h2 style="margin-top:0">PROFORMA FOR EVALUATION REPORT OF Ph.D. THESIS</h2><div class="frm">'
                + _ln('Name of Examiner:', r.opt(name))
                + _ln2('Name of Department:', _dept(r), 'Designation:', _h(desig)) + _ln2('Contact No.:', _h(phone), 'Email:', _h(email))
                + _ln('Official Address with Pin code:', _one_line(ex_addr)) + ('' if ex_addr else _blank_lines(1))
                + _ln2('Name of Scholar:', r.opt('student_name'), 'Enrollment No.:', r.opt('enrollment_no'))
                + _ln2('Reg. No.:', r.opt('enrollment_no'), 'Subject:', r.opt('subject'))
                + _ln('Name of Supervisor:', r.opt('guide_name')) + _ln('Title of Thesis:', r.opt('approved_topic')) + '</div>'
                + '<p style="margin:4mm 0 1mm"><b><u>Thesis Evaluation Report</u></b></p><table class="grid crit"><tr><th style="width:9%">S.No.</th><th>Evaluation Criteria</th>'
                '<th style="width:16%">Satisfied (Yes/No)</th><th style="width:26%">Comments (if Any)</th></tr>'
                + ''.join(f'<tr><td>{i}</td><td>{c}</td><td style="text-align:center">{_tick(True)} Yes</td><td>Satisfactory</td></tr>' for i, c in enumerate(crit, 1)) + '</table>'
                '<p><b>I recommend the acceptance of this Thesis as fulfillment of partial requirement for the award of Ph.D. Degree subject to the following:</b></p>'
                f'<p>8. Without any change in the Thesis ( {_tick(True)} )</p><p class="j">9. I recommend resubmission of thesis after revisions subject to the following '
                'major corrections/additional research work to be done to the satisfaction of examiners.</p>'
                '<div class="frm">' + _ln('Comments:', 'Not Applicable') + '</div>'
                + (f'<div class="frm" style="margin-top:3mm">{_ln("Overall remarks:", comment)}</div>' if comment else '')
                + f'<div class="sig right" style="margin-top:14mm">{r.opt(name)}<br><span style="font-weight:normal">Name &amp; signature of Examiner with date</span></div>')
    purpose = f'Evaluation of Ph.D. Thesis of {r.opt("student_name")}' + (f' ({r.opt("enrollment_no")})' if r.opt('enrollment_no') else '')
    bill = _bill(r, r.opt(name), desig, email, phone, ex_addr, 'Purpose', purpose, r.prof.get('eval_fee') or 0)
    return letter + proforma + bill


def n_eval_pack_ex1(r): return _eval_pack(r, 'eval_examiner_name', 'eval_examiner_address', 1)
def n_eval_pack_ex2(r): return _eval_pack(r, 'viva_examiner_name', 'viva_examiner_address', 2)
def n_eval_pack_both(r): return n_eval_pack_ex1(r) + '<!--PAGE:lh-->' + n_eval_pack_ex2(r)  # both external examiners evaluate the thesis


def _guide_info(r, name):
    """Designation / department / phone of a supervisor from the Guides list of the main project (when the guide is there)."""
    nm = str(name or '').strip()
    out = {'designation': '', 'mobile': ''}
    if not nm:
        return out
    try:
        from_guides = q("""SELECT g.name, g.designation, g.mobile FROM guides g JOIN universities u ON u.id=g.university_id
                           WHERE g.tenant_id=%s AND LOWER(TRIM(u.name))=LOWER(TRIM(%s))""", (r.tid, r.univ)) if getattr(r, 'tid', None) else []
    except Exception:
        core.get_db().rollback(); from_guides = []
    k = guide_key(nm)
    for g in from_guides:
        if guide_key(g['name']) == k:
            out = {'designation': g.get('designation') or '', 'mobile': g.get('mobile') or ''}
            break
    return out


def n_viva_report(r):
    email, phone, clean = contact_bits(r.d.get('viva_examiner_address'))
    ex_addr = '<br>'.join(_h(x) for x in clean.split('\n') if x.strip())
    comment = _h(r.prof.get('default_comment') or '')
    uni_addr = ', '.join(x for x in [r.prof.get('university_name')] + [l.strip() for l in str(r.prof.get('address') or r.prof.get('from_address') or '').split('\n') if l.strip()] if x)

    def sup(label, key):
        nm = str(r.d.get(key) or '').strip()
        if not nm:
            return (_ln(f'Name of Ph.D. {label}:') + _ln('Designation &amp; Department:') + _ln('Address and contact no.') + _blank_lines(1) + _ln('Date &amp; Signature'))
        gi = _guide_info(r, nm)
        des = gi['designation'] or (r.d.get('guide_designation') if key == 'guide_name' else '') or r.prof.get('supervisor_designation') or ''
        return (_ln(f'Name of Ph.D. {label}:', _h(nm)) + _ln('Designation &amp; Department:', ', '.join(x for x in [_h(des), _dept(r)] if x))
                + _ln('Address and contact no.', _h(uni_addr) + (f', Mob: {_h(gi["mobile"])}' if gi['mobile'] else '')) + _ln('Date &amp; Signature'))
    attended = ''.join(f'<div class="att">{_ln(f"{i}. Name &amp; Designation:")}{_ln("Address:")}<div class="ln2">{_ln("")}{_ln("Phone No.")}</div>{_ln("Sign")}</div>'
                       for i in range(1, 8))
    rep_ = ('<!--PAGE:logo--><h2 style="margin:0 0 1mm">VIVA-VOCE REPORT OF A PH.D. STUDENT</h2>'
            f'<div style="text-align:center;margin-bottom:4mm"><b>Date of viva-voce: {r("viva_date")}</b></div><div class="frm sm">'
            + _ln2('Name of the Student:', r.opt('student_name'), 'Enrollment No:', r.opt('enrollment_no'))
            + _ln('Title of the Thesis:', r.opt('approved_topic')) + '<hr>'
            + sup('Supervisor', 'guide_name') + '<div style="height:3mm"></div>' + sup('Co-Supervisor', 'co_guide') + '<hr></div>'
            '<p style="margin:2mm 0 1mm"><b><u>Recommendations</u></b></p><p class="j sm">The viva-voce board evaluated the Ph.D. thesis of the candidate taking account the '
            'queries/doubts raised by the external examiners and recommended that (tick one):</p><ol class="rec sm">'
            f'<li>The thesis in its present form is recommended for the award of the Ph.D degree.<span class="box">{_tick(True)}</span></li>'
            '<li>The thesis is commended for the award of the Ph.D. degree. However, suggestions for improving the thesis based on the discussion during '
            f'the oral examination and detailed in a separate sheet be incorporated in the thesis.<span class="box">{_tick(False)}</span></li>'
            f'<li>The thesis is not acceptable for the award of the Ph.D. degree.<span class="box">{_tick(False)}</span></li></ol><div class="frm sm">'
            + _ln('Comments (compulsory filled by examiner):', comment) + ('' if comment else _blank_lines(2))
            + _ln('Name of External Examiner:', r("viva_examiner_name"))
            + '<div class="ln"><b>Department &amp; Designation (with full address of University/ Research Institution)</b></div>'
            + (f'<div class="ln"><span style="margin-left:0">{_one_line(ex_addr)}</span></div>' if ex_addr else _blank_lines(2))
            + _ln('Permanent Address:') + _blank_lines(1) + _ln('Date &amp; Signature of External Examiner:') + '</div>')
    att = '<!--PAGE:plain--><p><b><u>Viva Voce attended by:</u></b></p><div class="frm sm">' + attended + '</div>'
    sheet = ('<!--PAGE:lh--><h2 style="margin-top:6mm">Ph.D Viva Voce Attendance</h2><table class="kv att2">'
             f'<tr><td>Student Name -</td><td>{r("student_name")}</td></tr><tr><td>Enrollment No -</td><td>{r("enrollment_no")}</td></tr>'
             f'<tr><td>Topic -</td><td>{r("approved_topic")}</td></tr><tr><td>Supervisor -</td><td>{r("guide_name")}</td></tr>'
             f'<tr><td>Date -</td><td>{r("viva_date")}</td></tr></table><div class="sig right" style="margin-top:22mm">Signature</div>')
    purpose = f'Viva-Voce Examination of {r.opt("student_name")}' + (f' ({r.opt("enrollment_no")})' if r.opt('enrollment_no') else '') + (f' on {r.opt("viva_date")}' if r.opt('viva_date') else '')
    bill = _bill(r, r.opt('viva_examiner_name'), r.prof.get('examiner_designation') or '', email, phone, ex_addr, 'Purpose of Visit', purpose, r.prof.get('viva_fee') or 0)
    return rep_ + bill  # the 'attended by' list and the attendance sheet are not needed


# key, title, stage, fn, fields it prints
NOTICES = [
    ('presub_notice', 'Pre-submission Notice', 'presub', n_presub_notice,
     ['presub_notice_ref', 'presub_notice_date', 'student_name', 'presub_date', 'enrollment_no', 'approved_topic']),
    ('presub_report', 'Pre-submission Report', 'presub', n_presub_report, ['presub_approval_date', 'presub_date', 'student_name', 'approved_topic']),
    ('panel_list', 'Panel of Examiners (from Supervisor)', 'eval', n_panel_list,
     ['thesis_submission_date', 'student_name', 'subject', 'enrollment_no', 'approved_topic', 'eval_examiner_name', 'panel_examiner_1',
      'panel_examiner_2', 'panel_examiner_3', 'panel_examiner_4', 'viva_examiner_name', 'guide_name']),
    ('panel_to_vc', 'Panel Recommendation to VC', 'eval', n_panel_to_vc, ['panel_approval_date', 'student_name']),
    ('consent_ex1', 'Consent Request – Examiner 1', 'eval', n_consent_ex1,
     ['consent_letter_date', 'eval_examiner_name', 'eval_examiner_address', 'subject', 'student_name', 'approved_topic']),
    ('consent_ex2', 'Consent Request – Examiner 2', 'eval', n_consent_ex2,
     ['consent_letter_date', 'viva_examiner_name', 'viva_examiner_address', 'subject', 'student_name', 'approved_topic']),
    ('consent_eval', 'Consent to Evaluate the Thesis', 'eval', n_consent_eval,
     ['consent_eval_date', 'eval_examiner_name', 'viva_examiner_name', 'student_name', 'enrollment_no', 'subject', 'approved_topic']),
    ('eval_ex1', 'Thesis Evaluation Letter – Examiner 1', 'eval', n_eval_ex1,
     ['eval_letter_date', 'eval_examiner_name', 'eval_examiner_address', 'approved_topic', 'student_name', 'enrollment_no', 'subject']),
    ('eval_ex2', 'Thesis Evaluation Letter – Examiner 2', 'eval', n_eval_ex2,
     ['eval_letter_date', 'viva_examiner_name', 'viva_examiner_address', 'approved_topic', 'student_name', 'enrollment_no', 'subject']),
    ('handover', 'Thesis Handover Certificate', 'eval', n_handover,
     ['handover_date', 'eval_examiner_name', 'viva_examiner_name', 'student_name', 'enrollment_no', 'subject', 'approved_topic']),
    ('report_to_vc', 'Evaluation Report to VC', 'eval', n_report_to_vc,
     ['report_approval_date', 'student_name', 'subject', 'enrollment_no', 'viva_examiner_name', 'eval_examiner_name']),
    ('eval_pack_both', 'Thesis Evaluation Set – both External Examiners (6 pages)', 'eval', n_eval_pack_both,
     ['eval_letter_date', 'eval_examiner_name', 'viva_examiner_name', 'subject', 'student_name', 'enrollment_no', 'approved_topic']),
    ('eval_pack_ex1', 'Thesis Evaluation Set – Examiner 1, Thesis Evaluation Examiner (3 pages)', 'eval', n_eval_pack_ex1,
     ['eval_letter_date', 'eval_examiner_name', 'subject', 'student_name', 'enrollment_no', 'approved_topic']),
    ('eval_pack_ex2', 'Thesis Evaluation Set – Examiner 2, Viva-Voce Examiner (3 pages)', 'eval', n_eval_pack_ex2,
     ['eval_letter_date', 'viva_examiner_name', 'subject', 'student_name', 'enrollment_no', 'approved_topic']),
    ('viva_consent_request', 'Viva Consent Request', 'viva', n_viva_consent_request,
     ['viva_consent_request_date', 'viva_examiner_name', 'viva_examiner_address', 'student_name', 'subject', 'enrollment_no']),
    ('viva_consent', 'Consent for Viva-Voce', 'viva', n_viva_consent,
     ['viva_consent_request_date', 'viva_examiner_name', 'student_name', 'subject', 'enrollment_no', 'approved_topic']),
    ('viva_invitation', 'Viva-Voce Invitation', 'viva', n_viva_invitation,
     ['viva_invitation_date', 'viva_examiner_name', 'viva_examiner_address', 'student_name', 'guide_name', 'viva_date']),
    ('viva_notice', 'Viva-Voce Notice', 'viva', n_viva_notice,
     ['viva_notice_ref', 'viva_notice_date', 'student_name', 'enrollment_no', 'subject', 'approved_topic', 'viva_date']),
    ('viva_result', 'Viva-Voce Result Approval', 'viva', n_viva_result, ['viva_date', 'student_name', 'subject']),
    ('viva_report', 'Viva-Voce Report & Viva Remuneration Bill (2 pages)', 'viva', n_viva_report,
     ['viva_date', 'student_name', 'enrollment_no', 'approved_topic', 'guide_name', 'viva_examiner_name']),
    ('forward_coe', 'Forwarding PhD File to CoE', 'viva', n_forward_coe, ['viva_date', 'student_name', 'subject', 'department_school']),
]
NOTICE = {n[0]: n for n in NOTICES}
STAGE_RANK = {'none': 0, 'presub': 1, 'eval': 2, 'viva': 3, 'done': 4}


# --------------------------------------------------------------------------- helpers
def norm(v):
    return re.sub(r'[^a-z0-9]', '', str(v or '').lower())


def norm_key(enr, name, batch):
    e = re.sub(r'\s+', '', str(enr or '')).upper()
    return ('E:' + e) if e else ('N:' + norm(name) + '|' + str(batch or ''))


def parse_date(v):
    """ISO date string from a sheet value (Excel serial, dd-mm-yyyy, dd.mm.yyyy, '15th April 2023', ...). None if not a date."""
    if v is None or v == '':
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 20000 < v < 80000:
            return (date(1899, 12, 30) + timedelta(days=int(round(v)))).isoformat()
        return None
    s = re.sub(r'\(.*?\)', '', str(v)).strip()
    s = re.sub(r'(\d)(st|nd|rd|th)\b', r'\1', s, flags=re.I).replace(',', ' ')
    s = re.sub(r'\s+', ' ', s).strip()
    if re.fullmatch(r'\d+(\.\d+)?', s):
        return parse_date(float(s))
    m = re.match(r'^(\d{4}-\d{2}-\d{2})[ T]\d', s)
    if m:
        s = m.group(1)
    for f in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%d.%m.%Y', '%d-%m-%y', '%d/%m/%y', '%d.%m.%y', '%d %B %Y', '%d %b %Y', '%B %d %Y',
              '%b %d %Y', '%d-%b-%Y', '%d-%B-%Y'):
        try:
            d = datetime.strptime(s, f).date()
            if 1990 <= d.year <= 2100:
                return d.isoformat()
        except Exception:
            pass
    return None


def fmt_date(v, f='DD-MM-YYYY'):
    try:
        d = date.fromisoformat(str(v)[:10])
    except Exception:
        return str(v or '')
    if f == 'DD/MM/YYYY':
        return d.strftime('%d/%m/%Y')
    if f == 'DD.MM.YYYY':
        return d.strftime('%d.%m.%Y')
    if f == 'D Month YYYY':
        return f'{d.day} {d.strftime("%B %Y")}'
    return d.strftime('%d-%m-%Y')


def clean_val(key, v):
    if v is None:
        return ''
    if FIELD[key]['type'] == 'date':
        d = parse_date(v)
        return d if d else re.sub(r'\s+', ' ', str(v)).strip()
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).replace('\r\n', '\n').replace('\r', '\n').strip()
    if key == 'scholar_mode':  # 'Part-Time', 'part time ' -> 'Part time' (as printed in the letters)
        return re.sub(r'[\s_-]+', ' ', s).strip().capitalize()
    return s if FIELD[key]['type'] == 'long' else re.sub(r'[ \t]+', ' ', s)


def clean_data(d):
    out = {}
    for k in KEYS:
        if k in (d or {}):
            out[k] = clean_val(k, d.get(k))[:4000]
    return out


def _d(data, k):
    try:
        return date.fromisoformat(str(data.get(k) or '')[:10])
    except Exception:
        return None


def stage_of(data):
    if (data.get('viva_status') or '').strip().lower() in ('done', 'yes', 'completed') or data.get('notification_date'):
        return 'done'
    if data.get('viva_date') or data.get('viva_notice_date') or data.get('viva_consent_request_date'):
        return 'viva'
    if data.get('thesis_submission_date') or data.get('panel_approval_date'):
        return 'eval'
    if data.get('presub_notice_date') or data.get('presub_date'):
        return 'presub'
    return 'none'


def check(data):
    """Missing fields per due notice, bad dates and dates out of order."""
    st = stage_of(data)
    rank = STAGE_RANK[st]
    notices, missing = {}, []
    for key, title, nst, fn, req in NOTICES:
        miss = [f for f in req if not str(data.get(f) or '').strip()]
        due = STAGE_RANK[nst] <= rank
        notices[key] = {'due': due, 'missing': miss}
        if due:
            for f in miss:
                if f not in missing:
                    missing.append(f)
    warnings = []
    for k in DATE_KEYS:
        v = str(data.get(k) or '').strip()
        if v and not _d(data, k):
            warnings.append(f'{FIELD[k]["label"]}: "{v}" is not a valid date')
    latest = None  # (field, date) of the latest date seen so far in process order
    for k in DATE_ORDER:
        dv = _d(data, k)
        if not dv:
            continue
        if latest and dv < latest[1]:
            warnings.append(f'{FIELD[k]["label"]} ({fmt_date(dv.isoformat())}) is before {FIELD[latest[0]]["label"]} ({fmt_date(latest[1].isoformat())})')
        else:
            latest = (k, dv)
    return {'stage': st, 'missing': missing, 'notices': notices, 'warnings': warnings}


def school_for(subject, schools_text):
    s = norm(subject)
    if not s:
        return None
    for line in str(schools_text or '').split('\n'):
        if ':' not in line:
            continue
        school, subs = line.split(':', 1)
        if any(norm(x) == s for x in subs.split(',') if x.strip()):
            return school.strip()
    return None


def suggest(data, prof, ref_next=None, include_estimates=True):
    """Suggestions for EMPTY fields only: {field: {value, kind, why}}."""
    known = {k: _d(data, k) for k in DATE_KEYS if _d(data, k)}
    val, out = dict(known), {}
    est_src = set()

    def apply_rules():
        changed = True
        while changed:
            changed = False
            for t, s, days in RULES:
                if t not in val and s in val:
                    val[t] = val[s] + timedelta(days=days)
                    kind = 'estimate' if s in est_src else 'rule'
                    if kind == 'estimate':
                        est_src.add(t)
                    out[t] = {'value': val[t].isoformat(), 'kind': kind,
                              'why': f'{FIELD[s]["label"]} ' + ('same day' if days == 0 else f'{days:+d} day' + ('s' if abs(days) > 1 else ''))}
                    changed = True

    apply_rules()
    if include_estimates:
        progress = True
        while progress:
            progress = False
            for t, s, days in ESTIMATES:
                if t not in val and s in val:
                    val[t] = val[s] + timedelta(days=days)
                    est_src.add(t)
                    out[t] = {'value': val[t].isoformat(), 'kind': 'estimate', 'why': f'about {abs(days)} days {"after" if days > 0 else "before"} {FIELD[s]["label"]}'}
                    apply_rules()
                    progress = True
                    break
    if not str(data.get('department_school') or '').strip():
        sc = school_for(data.get('subject'), prof.get('schools'))
        if sc:
            out['department_school'] = {'value': sc, 'kind': 'rule', 'why': f'School of the subject "{data.get("subject")}" (Settings)'}
    if not str(data.get('viva_status') or '').strip() and known.get('viva_date') and known['viva_date'] <= date.today():
        out['viva_status'] = {'value': 'Done', 'kind': 'rule', 'why': 'Viva-voce date has passed'}
    if ref_next:
        for rf, (pk, dk) in REF_FIELDS.items():
            if not str(data.get(rf) or '').strip() and (data.get(dk) or dk in out) and ref_next.get(rf):
                out[rf] = {'value': ref_next[rf], 'kind': 'rule', 'why': 'Next number after the last one used'}
    return out


def _ref_parts(v, prefix):
    v = str(v or '').strip()
    if not v.upper().startswith(str(prefix or '').upper()):
        return None
    m = re.fullmatch(r'\s*(\d+)\s*', v[len(prefix or ''):])
    return (int(m.group(1)), len(m.group(1))) if m else None


def next_refs(tid, univ, prof, bump=None):
    """Next free number for each ref field (prefix + max + 1). bump: {field: extra} for bulk numbering."""
    rows = q("SELECT data FROM phd_notice_records WHERE tenant_id=%s AND university=%s", (tid, univ))
    out = {}
    for rf, (pk, dk) in REF_FIELDS.items():
        prefix = prof.get(pk) or ''
        best, width = 0, int(prof.get('ref_digits') or 3)
        for r in rows:
            p = _ref_parts((r['data'] or {}).get(rf), prefix)
            if p:
                best = max(best, p[0]); width = max(width, p[1])
        n = best + 1 + int((bump or {}).get(rf, 0))
        out[rf] = f'{prefix}{str(n).zfill(width)}'
    return out


# --------------------------------------------------------------------------- schema
def ensure_schema():
    for sql in [
        """CREATE TABLE IF NOT EXISTS phd_notice_records (id SERIAL PRIMARY KEY, tenant_id INTEGER NOT NULL, university TEXT NOT NULL DEFAULT '',
               batch TEXT, student_id INTEGER REFERENCES students(id) ON DELETE SET NULL, match_key TEXT NOT NULL, data JSONB NOT NULL DEFAULT '{}'::jsonb,
               created_by INTEGER, updated_by INTEGER, created_at TIMESTAMP DEFAULT NOW(), updated_at TIMESTAMP DEFAULT NOW())""",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_pnr_key ON phd_notice_records(tenant_id, university, match_key)",
        """CREATE TABLE IF NOT EXISTS phd_notice_profiles (id SERIAL PRIMARY KEY, tenant_id INTEGER NOT NULL, university TEXT NOT NULL DEFAULT '',
               data JSONB NOT NULL DEFAULT '{}'::jsonb, updated_at TIMESTAMP DEFAULT NOW(), UNIQUE (tenant_id, university))""",
        """CREATE TABLE IF NOT EXISTS phd_notice_log (id SERIAL PRIMARY KEY, tenant_id INTEGER, record_id INTEGER, notice TEXT,
               printed_by INTEGER, printed_at TIMESTAMP DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_pnl_rec ON phd_notice_log(record_id)",
        """CREATE TABLE IF NOT EXISTS phd_letter_templates (id SERIAL PRIMARY KEY, tenant_id INTEGER NOT NULL, university TEXT NOT NULL DEFAULT '',
               code TEXT, name TEXT NOT NULL, title TEXT, to_block TEXT, subject TEXT, salutation TEXT, body TEXT, closing TEXT, cc TEXT,
               date_field TEXT, date_style TEXT DEFAULT 'long', ref_prefix TEXT DEFAULT '', show_caption BOOLEAN DEFAULT FALSE,
               active BOOLEAN DEFAULT TRUE, sort_order INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT NOW(), updated_at TIMESTAMP DEFAULT NOW())""",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_plt_code ON phd_letter_templates(tenant_id, code) WHERE code IS NOT NULL",
        """CREATE TABLE IF NOT EXISTS phd_letter_issues (id SERIAL PRIMARY KEY, tenant_id INTEGER NOT NULL,
               record_id INTEGER NOT NULL REFERENCES phd_notice_records(id) ON DELETE CASCADE, template_id INTEGER REFERENCES phd_letter_templates(id) ON DELETE SET NULL,
               ref_no TEXT, letter_date DATE, issued_by INTEGER, issued_at TIMESTAMP DEFAULT NOW(), UNIQUE (record_id, template_id))""",
    ]:
        try:
            q(sql, commit=True)
        except Exception as ex:
            core.get_db().rollback(); print('phd notices schema skipped:', str(ex)[:120])


with core.app.app_context():
    ensure_schema()


# --------------------------------------------------------------------------- access
def _tid():
    return core.current_tenant_id()


def _univ_scope():
    """Universities this user may see ([] = all)."""
    return core.get_user_univs(session.get('user_id'))


def _can_edit():
    return core.is_admin() or core.has_any_perm('can_edit_student', 'can_add_student')


def _can_settings():
    return core.is_admin() or core.has_any_perm('can_manage_masters')


def _deny(msg='You do not have permission for this action.'):
    return jsonify({'error': msg}), 403


def _allowed_univ(u):
    sc = _univ_scope()
    return not sc or u in sc


def get_profile(tid, univ):
    row = q("SELECT data FROM phd_notice_profiles WHERE tenant_id=%s AND university=%s", (tid, univ or ''), one=True)
    prof = default_profile(univ)
    if row and row.get('data'):
        prof.update({k: v for k, v in row['data'].items() if v is not None})
    return prof


def _get_rec(rid):
    r = q("SELECT * FROM phd_notice_records WHERE id=%s AND tenant_id=%s", (rid, _tid()), one=True)
    if r and not _allowed_univ(r['university']):
        return None
    return r


def _row_out(r, with_check=True):
    o = serialize(r)
    o['data'] = r.get('data') or {}
    if with_check:
        o.update(check(o['data']))
    return o


def _link_student(tid, enr):
    enr = re.sub(r'\s+', '', str(enr or ''))
    if not enr:
        return None
    s = q("SELECT id FROM students WHERE tenant_id=%s AND REPLACE(UPPER(COALESCE(enroll_no,'')),' ','')=%s ORDER BY id DESC LIMIT 1", (tid, enr.upper()), one=True)
    return s['id'] if s else None


# --------------------------------------------------------------------------- routes
# --------------------------------------------------------------------------- letter formats (student letters)
# Letters such as the Registration & Topic Approval letter are kept as editable formats: plain text with {{field}}
# placeholders, **bold**, __underline__, numbered lines, and [[field| text ]] for a part printed only when the field is filled.
LT_TEXT_KEYS = ('title', 'to_block', 'subject', 'salutation', 'body', 'closing', 'cc')
PROFILE_PH = {'university_name': 'University name', 'dean_title': 'Dean title', 'registrar_title': 'Registrar title',
              'vc_title': 'Vice Chancellor title', 'coe_title': 'Controller of Examination title',
              'research_email': 'Research office e-mail', 'city_line': 'University place (e.g. Namchi, Sikkim)'}
EXTRA_PH = {'letter_date': 'Letter date', 'ref_no': 'Letter ref no.', 'mr_ms': 'Mr./Ms. (from gender)', 'he_she': 'he/she',
            'his_her': 'his/her', 'him_her': 'him/her', 'today': "Today's date", 'batch': 'Batch / session (e.g. 2022-23)',
            'letter_year': 'Year of the letter date', 'univ_code': 'University short code (e.g. SAU)',
            'ugc_regulations': 'UGC regulation that applies (2016 or 2022, from admission date)', 'cw_exam_month': 'Course work exam month (e.g. February 2023)'}
DEFAULT_LETTERS = [{
    'code': 'reg_topic_approval', 'name': 'Registration & Topic Approval Letter (RAC / DRC)',
    'title': 'REGISTRATION AND TOPIC APPROVAL LETTER',
    'to_block': 'To,\n{{student_name}}\n**Enrollment No.:** {{enrollment_no}}\nRegular ({{scholar_mode}}) Ph.D. Research Scholar in {{subject}}.',
    'subject': 'Registration and Approval of Research Topic',
    'salutation': '**Dear {{student_name}},**',
    'body': ('We are pleased to inform you that your research proposal titled **"{{approved_topic}}"** has been duly approved by the '
             'Research Advisory Committee (RAC) in its meeting held on {{drc_date}}.\n\n'
             'You are expected to pursue your research on the aforementioned topic under the supervision of **{{guide_name}}**'
             '[[co_guide| and co-supervision of **{{co_guide}}**]]. The submission of your thesis shall be governed by the '
             "university's Ph.D. ordinance in accordance with the {{ugc_regulations}}.\n\n"
             'Additionally, you are advised to adhere to the following guidelines during the course of your research:\n\n'
             '1. **Research Publications and Conferences:** You must publish at least **two research papers** related to your research work '
             'in peer-reviewed national or international journals in collaboration with your supervisor. You are also required to **attend at '
             'least two national or international seminars/conferences**, and present your research paper in at least **one of them**.\n'
             '2. **Progress Reports:** You are required to submit a **semester-wise progress report every six months** during the Research '
             'Review Meetings. A **minimum of four such reports** must be submitted and presented before your RAC prior to your '
             'pre-submission presentation.\n'
             '3. **Pre-submission Presentation:** After successful submission of the four mandatory semester progress reports, you are '
             'required to make a **pre-submission presentation** of your research work.\n\n'
             'We wish you all the best for your research journey.'),
    'closing': '**Sincerely,**\n\n\n{{dean_title}}\n{{university_name}}',
    'cc': 'Members of RAC\nDepartment File\nStudent File',
    'date_field': 'drc_letter_date', 'date_style': 'long', 'ref_prefix': '', 'show_caption': False,
}, {
    'code': 'provisional_admission', 'name': 'Provisional Admission Letter (Confirmation of Admission)', 'title': '',
    'to_block': '**Ref. No.: {{univ_code}}/PhD/{{letter_year}}/____** >> **Date: {{letter_date}}**\n\n**To,**\n{{student_name}}\n{{student_address}}',
    'subject': '**Confirmation of Admission to Ph.D. Programme in {{subject}}.**',
    'salutation': 'Dear {{mr_ms}} {{student_name}},',
    'body': ('It gives me immense pleasure to inform you that you have successfully qualified the **Ph.D. Entrance Examination** and '
             '**Personal Interview** conducted by **{{university_name}}** for the academic session {{batch}}. Based on your performance and '
             'fulfillment of the eligibility criteria as per the UGC Regulations, your **provisional admission** to the **Doctor of Philosophy '
             '(Ph.D.) programme in the Department of {{subject}}** has been approved.\n\n'
             'You are hereby required to complete the following formalities at the earliest:\n\n'
             '1. **Submission of Original Documents** (for verification) along with two sets of self-attested copies.\n'
             '2. **Payment of Admission Fees** as per the university fee structure.\n'
             '3. **Completion of Enrollment Formalities** at the Office of the Dean (Research).\n'
             '4. You will be required to undergo semester-long coursework classes, which are mandatory as per UGC regulations. The schedule '
             'for the same will be intimated to you by the Research Department in due course.\n\n'
             'Please treat this letter as your **official confirmation of admission**. We congratulate you on this achievement and extend our '
             'best wishes for your research journey at {{university_name}}.\n\n'
             '[[research_email|For any queries or clarifications, you may contact the Office of Dean (Research) at **{{research_email}}**.]]'),
    'closing': 'With regards,\n\n\nDean, Research\n{{university_name}}[[city_line|\n{{city_line}}]]',
    'cc': '', 'date_field': 'admission_letter_date', 'date_style': 'format', 'ref_prefix': '', 'show_caption': False,
}, {
    'code': 'cw_completion', 'name': 'Course Work Completion Certificate', 'title': 'Course Work Completion Certificate',
    'to_block': '>> Date: {{letter_date}}', 'subject': '', 'salutation': '',
    'body': ('This is to certify that {{student_name}}, bearing Enrollment No. {{enrollment_no}}, has successfully qualified the Ph.D. Course '
             'Work Examination conducted in {{cw_exam_month}}. This qualification fulfills the requirements of the Ph.D. programme in '
             'accordance with the {{ugc_regulations}}.'),
    'closing': '\n\n\n>> Dean (Research)\n>> {{university_name}}',
    'cc': '', 'date_field': 'cw_certificate_date', 'date_style': 'format', 'ref_prefix': '', 'show_caption': False,
}]
PH_RE = re.compile(r'\{\{\s*([a-z0-9_]+)(?::(long|month))?\s*\}\}')
COND_RE = re.compile(r'\[\[\s*([a-z0-9_]+)\s*\|(.*?)\]\]', re.S)


def ordinal_date(v):
    try:
        d = date.fromisoformat(str(v)[:10])
    except Exception:
        return str(v or '')
    n = d.day
    suf = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return f'{n}{suf} {d.strftime("%B %Y")}'


def lt_fields(t):
    """Scholar fields a format needs (placeholders outside [[...]] parts, plus its date field)."""
    out = []
    for k in LT_TEXT_KEYS:
        for m in PH_RE.finditer(COND_RE.sub('', str(t.get(k) or ''))):
            if m.group(1) in FIELD and m.group(1) not in out:
                out.append(m.group(1))
    df = t.get('date_field')
    if df in FIELD and df not in out:
        out.append(df)
    return out


def lt_out(row):
    o = serialize(row)
    o['key'] = f'tpl:{row["id"]}'
    o['fields'] = lt_fields(row)
    return o


def _gender_words(g):
    g = str(g or '').strip().lower()
    if g.startswith('f'):
        return {'mr_ms': 'Ms.', 'he_she': 'she', 'his_her': 'her', 'him_her': 'her'}
    if g.startswith('m'):
        return {'mr_ms': 'Mr.', 'he_she': 'he', 'his_her': 'his', 'him_her': 'him'}
    return {'mr_ms': 'Mr./Ms.', 'he_she': 'he/she', 'his_her': 'his/her', 'him_her': 'him/her'}


def _lt_value(r, key, style, ctx):
    if key in ctx:
        return ctx[key]
    if key in PROFILE_PH:
        return r.p(key)
    if key in FIELD:
        if style and FIELD[key]['type'] == 'date' and str(r.d.get(key) or '').strip() and parse_date(r.d.get(key)):
            dv = parse_date(r.d.get(key))
            return _h(ordinal_date(dv) if style == 'long' else date.fromisoformat(dv).strftime('%B %Y'))
        return r(key)
    return f'<span class="blank">{{{{{_h(key)}}}}}</span>'


def _lr(line):
    """'left >> right' prints both ends of one line; '>> text' prints the line on the right. None for ordinary lines."""
    if '&gt;&gt;' not in line:
        return None
    a, b = line.split('&gt;&gt;', 1)
    return f'<div class="lr"><span>{a.strip()}</span><span>{b.strip()}</span></div>'


def lt_text(text, r, ctx, block=True):
    """Format text -> HTML. block=False keeps every line (address / signature blocks)."""
    text = str(text or '').replace('\r\n', '\n')
    filled = lambda k: str(r.d.get(k) or '').strip() or (k in ctx and ctx[k] and 'class="blank"' not in ctx[k]) or (k in PROFILE_PH and str(r.prof.get(k) or '').strip())
    text = COND_RE.sub(lambda m: m.group(2) if filled(m.group(1)) else '', text)
    t = htmlmod.escape(text, quote=False)
    t = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', t, flags=re.S)
    t = re.sub(r'__(.+?)__', r'<u>\1</u>', t, flags=re.S)
    if block:
        parts = []
        for para in re.split(r'\n\s*\n', t.strip()):
            lines = [x for x in para.split('\n') if x.strip()]
            if not lines:
                continue
            if all(re.match(r'^\s*\d+[.)]\s+', x) for x in lines):
                parts.append('<ol class="lt">' + ''.join('<li>' + re.sub(r'^\s*\d+[.)]\s+', '', x) + '</li>' for x in lines) + '</ol>')
            elif all(re.match(r'^\s*[-•]\s+', x) for x in lines):
                parts.append('<ul class="lt">' + ''.join('<li>' + re.sub(r'^\s*[-•]\s+', '', x) + '</li>' for x in lines) + '</ul>')
            elif all(_lr(x) for x in lines):
                parts.append(''.join(_lr(x) for x in lines))
            else:
                parts.append('<p class="j">' + '<br>'.join(lines) + '</p>')
        t = ''.join(parts)
    else:
        t = ''.join((_lr(x) or (x + '<br>')) if x.strip() else '<span class="gap"></span>' for x in t.strip('\n').split('\n'))
        t = re.sub(r'<br>$', '', t)
    return PH_RE.sub(lambda m: _lt_value(r, m.group(1), m.group(2), ctx), t)


def ugc_regulation(data, batch, prof):
    """Scholars admitted before the UGC 2022 regulations came in (7 Nov 2022) stay under the 2016 regulations."""
    adm = parse_date(data.get('admission_letter_date'))
    if not adm:
        m = re.match(r'\s*(\d{4})', str(batch or ''))
        adm = f'{m.group(1)}-08-01' if m else None  # admissions are in July/August
    cut = parse_date(prof.get('regulation_from')) or '2022-11-07'
    return prof.get('regulation_old') if adm and adm < cut else prof.get('regulation_new')


def lt_body(r, t, letter_date, ref_no, fmt):
    ctx = dict(_gender_words(r.d.get('gender')))
    ld = parse_date(letter_date) if letter_date else None
    if ld:
        ctx['letter_date'] = _h(ordinal_date(ld) if (t.get('date_style') or 'long') == 'long' else fmt_date(ld, fmt))
    else:
        ctx['letter_date'] = f'<span class="blank">{_h(FIELD[t["date_field"]]["label"] if t.get("date_field") in FIELD else "Letter date")}</span>'
    ctx['ref_no'] = _h(ref_no) if ref_no else ''
    ctx['today'] = _h(ordinal_date(date.today().isoformat()))
    ctx['batch'] = _h(getattr(r, 'batch', '') or '') or '<span class="blank">Batch</span>'
    ctx['letter_year'] = ld[:4] if ld else '<span class="blank">Year</span>'
    ctx['univ_code'] = _h(_initials(r.prof.get('university_name') or getattr(r, 'univ', '')))
    ctx['ugc_regulations'] = _h(ugc_regulation(r.d, getattr(r, 'batch', ''), r.prof))
    cw = parse_date(r.d.get('cwe_date')) or parse_date(r.d.get('cw_certificate_date'))
    ctx['cw_exam_month'] = _h(date.fromisoformat(cw).strftime('%B %Y')) if cw else '<span class="blank">Course Work Exam Date</span>'
    out = f'<h2 class="lt">{lt_text(t.get("title"), r, ctx, False)}</h2>' if str(t.get('title') or '').strip() else ''
    if ref_no and 'ref_no' not in ''.join(str(t.get(k) or '') for k in LT_TEXT_KEYS):
        out += f'<div class="ltref">Ref No.: {_h(ref_no)}</div>'
    date_in_text = 'letter_date' in ''.join(str(t.get(k) or '') for k in LT_TEXT_KEYS)
    out += ('<div class="ltto"><div>' + lt_text(t.get('to_block'), r, ctx, False) + '</div>'
            + ('' if date_in_text else f'<div class="ltdate"><b>{ctx["letter_date"]}</b></div>') + '</div>')
    if str(t.get('subject') or '').strip():
        out += f'<p class="ltsub"><b>Subject:</b> {lt_text(t.get("subject"), r, ctx, False)}</p>'
    if str(t.get('salutation') or '').strip():
        out += f'<p>{lt_text(t.get("salutation"), r, ctx, False)}</p>'
    out += lt_text(t.get('body'), r, ctx, True)
    if str(t.get('closing') or '').strip():
        out += f'<div class="ltclose">{lt_text(t.get("closing"), r, ctx, False)}</div>'
    cc = [x.strip() for x in str(t.get('cc') or '').split('\n') if x.strip()]
    if cc:
        out += '<div class="ltcc"><b>Cc:</b><ol>' + ''.join(f'<li>{lt_text(x, r, ctx, False)}</li>' for x in cc) + '</ol></div>'
    return out


def seed_letters(tid):
    have = {x['code'] for x in q("SELECT code FROM phd_letter_templates WHERE tenant_id=%s AND code IS NOT NULL", (tid,))}
    for i, t in enumerate(DEFAULT_LETTERS):
        if t['code'] in have:
            continue
        q("""INSERT INTO phd_letter_templates (tenant_id, university, code, name, title, to_block, subject, salutation, body, closing, cc,
                 date_field, date_style, ref_prefix, show_caption, active, sort_order) VALUES (%s,'',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s)
             ON CONFLICT DO NOTHING""",
          (tid, t['code'], t['name'], t['title'], t['to_block'], t['subject'], t['salutation'], t['body'], t['closing'], t['cc'],
           t['date_field'], t['date_style'], t['ref_prefix'], t['show_caption'], i), commit=True)


def letter_templates(tid, active_only=False):
    seed_letters(tid)
    rows = q("SELECT * FROM phd_letter_templates WHERE tenant_id=%s" + (" AND active" if active_only else "") + " ORDER BY sort_order, id", (tid,))
    sc = _univ_scope()
    return [r for r in rows if not r['university'] or not sc or r['university'] in sc]


def _clean_tpl(d):
    out = {}
    for k in ('name',) + LT_TEXT_KEYS:
        out[k] = str(d.get(k) or '').replace('\r\n', '\n')[:12000 if k == 'body' else 3000]
    out['name'] = out['name'].strip()[:150]
    out['university'] = str(d.get('university') or '').strip()[:200]
    out['date_field'] = d.get('date_field') if d.get('date_field') in DATE_KEYS else ''
    out['date_style'] = 'format' if d.get('date_style') == 'format' else 'long'
    out['ref_prefix'] = str(d.get('ref_prefix') or '').strip()[:60]
    out['show_caption'] = bool(d.get('show_caption'))
    out['active'] = d.get('active', True) is not False
    return out


@pn_bp.route('/api/phd-notices/letter-templates')
@core.login_required
def lt_list():
    return jsonify({'templates': [lt_out(r) for r in letter_templates(_tid())],
                    'placeholders': ([{'key': k, 'label': FIELD[k]['label'], 'kind': 'field', 'date': FIELD[k]['type'] == 'date'} for k in KEYS]
                                     + [{'key': k, 'label': l, 'kind': 'letter'} for k, l in EXTRA_PH.items()]
                                     + [{'key': k, 'label': l, 'kind': 'settings'} for k, l in PROFILE_PH.items()])})


@pn_bp.route('/api/phd-notices/letter-templates', methods=['POST'])
@pn_bp.route('/api/phd-notices/letter-templates/<int:tpl_id>', methods=['PUT', 'DELETE'])
@core.login_required
def lt_save(tpl_id=None):
    if not _can_settings():
        return _deny('Only an Admin can change letter formats.')
    tid = _tid()
    if tpl_id:
        old = q("SELECT * FROM phd_letter_templates WHERE id=%s AND tenant_id=%s", (tpl_id, tid), one=True)
        if not old:
            return jsonify({'error': 'Letter format not found'}), 404
        if request.method == 'DELETE':
            q("DELETE FROM phd_letter_templates WHERE id=%s AND tenant_id=%s", (tpl_id, tid), commit=True)
            core.log_action('Delete', 'Letter Format', tpl_id, old['name'])
            return jsonify({'success': True})
    t = _clean_tpl(request.json or {})
    if not t['name']:
        return jsonify({'error': 'Give the letter a name'}), 400
    if not (t['body'].strip() or t['title'].strip()):
        return jsonify({'error': 'Write the letter text'}), 400
    if t['university'] and not _allowed_univ(t['university']):
        return _deny('You do not have access to this university.')
    cols = ['name', 'university'] + list(LT_TEXT_KEYS) + ['date_field', 'date_style', 'ref_prefix', 'show_caption', 'active']
    if tpl_id:
        q("UPDATE phd_letter_templates SET " + ','.join(f'{c}=%s' for c in cols) + ", updated_at=NOW() WHERE id=%s AND tenant_id=%s",
          [t[c] for c in cols] + [tpl_id, tid], commit=True)
        core.log_action('Edit', 'Letter Format', tpl_id, t['name'])
        new_id = tpl_id
    else:
        row = q_ret("INSERT INTO phd_letter_templates (tenant_id, sort_order, " + ','.join(cols) + ") VALUES (%s,(SELECT COALESCE(MAX(sort_order),0)+1 FROM phd_letter_templates WHERE tenant_id=%s)," + ','.join(['%s'] * len(cols)) + ") RETURNING id",
                    [tid, tid] + [t[c] for c in cols])
        new_id = row['id']
        core.log_action('Create', 'Letter Format', new_id, t['name'])
    return jsonify({'success': True, 'id': new_id})


@pn_bp.route('/api/phd-notices/letter-issues')
@core.login_required
def lt_issues():
    """Register of letters issued (with ref no. and date), newest first."""
    tid = _tid()
    rows = q("""SELECT i.*, t.name AS letter, r.university, r.batch, r.data->>'student_name' AS student_name, r.data->>'enrollment_no' AS enrollment_no
                FROM phd_letter_issues i JOIN phd_notice_records r ON r.id=i.record_id LEFT JOIN phd_letter_templates t ON t.id=i.template_id
                WHERE i.tenant_id=%s ORDER BY i.issued_at DESC LIMIT 2000""", (tid,))
    sc = _univ_scope()
    return jsonify([serialize(r) for r in rows if not sc or r['university'] in sc])


def _next_lt_ref(tid, t, used):
    prefix, width, best = t['ref_prefix'], 3, 0
    for x in q("SELECT ref_no FROM phd_letter_issues WHERE tenant_id=%s AND template_id=%s", (tid, t['id'])):
        p = _ref_parts(x['ref_no'], prefix)
        if p:
            best = max(best, p[0]); width = max(width, p[1])
    n = best + 1 + used.get(t['id'], 0)
    used[t['id']] = used.get(t['id'], 0) + 1
    return f'{prefix}{str(n).zfill(width)}'


@pn_bp.route('/api/phd-notices/meta')
@core.login_required
def meta():
    return jsonify({
        'fields': [dict(FIELD[k]) for k in KEYS], 'groups': [{'key': a, 'label': b} for a, b in GROUPS],
        'notices': [{'key': n[0], 'title': n[1], 'stage': n[2], 'fields': n[4]} for n in NOTICES],
        'letters': [lt_out(r) for r in letter_templates(_tid(), active_only=True)],
        'stages': [{'key': a, 'label': b} for a, b in STAGES], 'pattern': [{'step': a, 'gap': b, 'kind': c} for a, b, c in PATTERN],
        'can_edit': bool(_can_edit()), 'can_settings': bool(_can_settings()),
        'can_sync': bool(core.is_admin() or (core.has_any_perm('can_edit_student') and core.has_any_perm('can_manage_universities'))), 'can_delete': bool(core.is_admin() or core.has_any_perm('can_delete_student')),
    })


@pn_bp.route('/api/phd-notices/universities')
@core.login_required
def universities():
    tid = _tid()
    names = set()
    for r in q("SELECT DISTINCT university FROM phd_notice_records WHERE tenant_id=%s", (tid,)):
        names.add(r['university'])
    for r in q("SELECT name FROM universities WHERE tenant_id=%s", (tid,)):
        names.add(r['name'])
    sc = _univ_scope()
    out = sorted(n for n in names if n and (not sc or n in sc))
    counts = {r['university']: r['c'] for r in q("SELECT university, COUNT(*) AS c FROM phd_notice_records WHERE tenant_id=%s GROUP BY university", (tid,))}
    return jsonify([{'name': n, 'records': counts.get(n, 0)} for n in out])


@pn_bp.route('/api/phd-notices')
@core.login_required
def list_records():
    tid = _tid()
    univ = request.args.get('university')
    sql, params = "SELECT * FROM phd_notice_records WHERE tenant_id=%s", [tid]
    if univ:
        sql += " AND university=%s"; params.append(univ)
    sc = _univ_scope()
    if sc:
        sql += " AND university = ANY(%s)"; params.append(sc)
    rows = q(sql + " ORDER BY batch, (data->>'student_name')", params)
    printed = {}
    if rows:
        for p in q("SELECT record_id, notice, MAX(printed_at) AS at FROM phd_notice_log WHERE tenant_id=%s GROUP BY record_id, notice", (tid,)):
            printed.setdefault(p['record_id'], {})[p['notice']] = p['at'].isoformat() if p['at'] else None
    out = []
    for r in rows:
        o = _row_out(r)
        o['printed'] = printed.get(r['id'], {})
        out.append(o)
    return jsonify(out)


@pn_bp.route('/api/phd-notices/<int:rid>')
@core.login_required
def get_record(rid):
    r = _get_rec(rid)
    if not r:
        return jsonify({'error': 'Record not found'}), 404
    return jsonify(_row_out(r))


@pn_bp.route('/api/phd-notices', methods=['POST'])
@core.login_required
def create_record():
    if not _can_edit():
        return _deny()
    tid, d = _tid(), request.json or {}
    univ = (d.get('university') or '').strip()
    if not univ:
        return jsonify({'error': 'Choose the university'}), 400
    if not _allowed_univ(univ):
        return _deny('You do not have access to this university.')
    data = clean_data(d.get('data') or {})
    if not data.get('student_name'):
        return jsonify({'error': 'Student name is required'}), 400
    batch = (d.get('batch') or '').strip()[:20]
    key = norm_key(data.get('enrollment_no'), data.get('student_name'), batch)
    if q("SELECT 1 FROM phd_notice_records WHERE tenant_id=%s AND university=%s AND match_key=%s", (tid, univ, key), one=True):
        return jsonify({'error': 'A record with this enrollment no. already exists for this university'}), 400
    sid = d.get('student_id') or _link_student(tid, data.get('enrollment_no'))
    if sid and not q("SELECT 1 FROM students WHERE id=%s AND tenant_id=%s", (sid, tid), one=True):
        sid = None
    r = q_ret("""INSERT INTO phd_notice_records (tenant_id, university, batch, student_id, match_key, data, created_by, updated_by)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""", (tid, univ, batch, sid, key, Json(data), session['user_id'], session['user_id']))
    core.log_action('Add', 'PhD Notices', r['id'], data.get('student_name'))
    return jsonify({'success': True, 'record': _row_out(r)})


@pn_bp.route('/api/phd-notices/<int:rid>', methods=['PUT'])
@core.login_required
def update_record(rid):
    if not _can_edit():
        return _deny()
    r = _get_rec(rid)
    if not r:
        return jsonify({'error': 'Record not found'}), 404
    d = request.json or {}
    data = dict(r['data'] or {})
    data.update(clean_data(d.get('data') or {}))
    data = {k: v for k, v in data.items() if v not in (None, '')}
    if not data.get('student_name'):
        return jsonify({'error': 'Student name is required'}), 400
    batch = (d.get('batch') if 'batch' in d else r.get('batch')) or ''
    key = norm_key(data.get('enrollment_no'), data.get('student_name'), batch)
    if q("SELECT 1 FROM phd_notice_records WHERE tenant_id=%s AND university=%s AND match_key=%s AND id<>%s", (r['tenant_id'], r['university'], key, rid), one=True):
        return jsonify({'error': 'Another record already has this enrollment no.'}), 400
    sid = r.get('student_id') or _link_student(r['tenant_id'], data.get('enrollment_no'))
    nr = q_ret("UPDATE phd_notice_records SET data=%s, batch=%s, match_key=%s, student_id=%s, updated_by=%s, updated_at=NOW() WHERE id=%s RETURNING *",
               (Json(data), batch.strip()[:20], key, sid, session['user_id'], rid))
    changed = [FIELD[k]['label'] for k in KEYS if str((r['data'] or {}).get(k) or '') != str(data.get(k) or '')]
    core.log_action('Edit', 'PhD Notices', rid, f"{data.get('student_name')}: " + ', '.join(changed[:12]) if changed else data.get('student_name'))
    return jsonify({'success': True, 'record': _row_out(nr)})


@pn_bp.route('/api/phd-notices/<int:rid>', methods=['DELETE'])
@core.login_required
def delete_record(rid):
    if not (core.is_admin() or core.has_any_perm('can_delete_student')):
        return _deny()
    r = _get_rec(rid)
    if not r:
        return jsonify({'error': 'Record not found'}), 404
    q("DELETE FROM phd_notice_records WHERE id=%s", (rid,), commit=True)
    q("DELETE FROM phd_notice_log WHERE record_id=%s", (rid,), commit=True)
    core.log_action('Delete', 'PhD Notices', rid, (r['data'] or {}).get('student_name'))
    return jsonify({'success': True})


@pn_bp.route('/api/phd-notices/import', methods=['POST'])
@core.login_required
def import_rows():
    """Rows from one sheet of the master Excel: {university, batch, overwrite, headers:[...], rows:[[...], ...]}"""
    if not _can_edit():
        return _deny()
    tid, d = _tid(), request.json or {}
    univ = (d.get('university') or '').strip()
    if not univ:
        return jsonify({'error': 'Choose the university'}), 400
    if not _allowed_univ(univ):
        return _deny('You do not have access to this university.')
    batch = str(d.get('batch') or '').strip()[:20]
    headers, rows = d.get('headers') or [], d.get('rows') or []
    if len(rows) > 3000:
        return jsonify({'error': 'Max 3000 rows in one import'}), 400
    colmap, unmapped, used = {}, [], set()
    for i, h in enumerate(headers):
        k = ALIAS.get(norm(h))
        if k and k not in used:
            colmap[i] = k; used.add(k)
        elif k:
            colmap[i] = ('dup', k)  # a repeated column (e.g. a second "Co-Guide Name") is used only when the first one is empty
        elif str(h or '').strip():
            unmapped.append(str(h).strip())
    if not any(v == 'student_name' for v in colmap.values()) and not any(v == 'enrollment_no' for v in colmap.values()):
        return jsonify({'error': 'This sheet has no "Student Name" or "Enrollment No" column'}), 400
    overwrite = bool(d.get('overwrite'))
    existing = {r['match_key']: r for r in q("SELECT * FROM phd_notice_records WHERE tenant_id=%s AND university=%s", (tid, univ))}
    created = updated = unchanged = skipped = 0
    seen = set()
    for row in rows:
        vals = {}
        for i, k in colmap.items():
            if i >= len(row) or k is None:
                continue
            if isinstance(k, tuple):
                k = k[1]
                if vals.get(k):
                    continue
            v = clean_val(k, row[i])
            if v:
                vals[k] = v[:4000]
        if not vals.get('student_name') and not vals.get('enrollment_no'):
            skipped += 1; continue
        if not vals.get('student_name'):
            skipped += 1; continue
        key = norm_key(vals.get('enrollment_no'), vals.get('student_name'), batch)
        if key in seen:
            skipped += 1; continue
        seen.add(key)
        old = existing.get(key)
        if old:
            data = dict(old['data'] or {})
            before = dict(data)
            for k, v in vals.items():
                if overwrite or not str(data.get(k) or '').strip():
                    data[k] = v
            if data == before:
                unchanged += 1; continue
            q("UPDATE phd_notice_records SET data=%s, batch=COALESCE(NULLIF(batch,''),%s), updated_by=%s, updated_at=NOW() WHERE id=%s",
              (Json(data), batch, session['user_id'], old['id']), commit=True)
            updated += 1
        else:
            sid = _link_student(tid, vals.get('enrollment_no'))
            q("""INSERT INTO phd_notice_records (tenant_id, university, batch, student_id, match_key, data, created_by, updated_by)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (tid, univ, batch, sid, key, Json(vals), session['user_id'], session['user_id']), commit=True)
            created += 1
    core.log_action('Import', 'PhD Notices', None, f'{univ} {batch}: {created} new, {updated} updated')
    return jsonify({'success': True, 'created': created, 'updated': updated, 'unchanged': unchanged, 'skipped': skipped,
                    'mapped': sorted({(v[1] if isinstance(v, tuple) else v) for v in colmap.values() if v}), 'unmapped': unmapped})


@pn_bp.route('/api/phd-notices/<int:rid>/suggest')
@core.login_required
def suggest_one(rid):
    r = _get_rec(rid)
    if not r:
        return jsonify({'error': 'Record not found'}), 404
    prof = get_profile(r['tenant_id'], r['university'])
    return jsonify(suggest(r['data'] or {}, prof, next_refs(r['tenant_id'], r['university'], prof)))


@pn_bp.route('/api/phd-notices/suggest-preview', methods=['POST'])
@core.login_required
def suggest_preview():
    """Suggestions for unsaved form values (edit modal)."""
    d = request.json or {}
    univ = (d.get('university') or '').strip()
    if not _allowed_univ(univ):
        return _deny('You do not have access to this university.')
    prof = get_profile(_tid(), univ)
    refs = next_refs(_tid(), univ, prof)
    if d.get('id'):
        r = _get_rec(int(d['id']))
        if r:  # a ref this record already holds must not be offered again
            for rf in REF_FIELDS:
                if (r['data'] or {}).get(rf):
                    refs.pop(rf, None)
    return jsonify(suggest(clean_data(d.get('data') or {}), prof, refs))


@pn_bp.route('/api/phd-notices/bulk-fill', methods=['POST'])
@core.login_required
def bulk_fill():
    """Fill empty fields of many records from the pattern. Estimates and ref numbers only when asked."""
    if not _can_edit():
        return _deny()
    d = request.json or {}
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()][:1000]
    est, refs, dry = bool(d.get('estimates')), bool(d.get('refs')), bool(d.get('dry_run'))
    recs = [r for r in (_get_rec(i) for i in ids) if r]
    recs.sort(key=lambda r: (r['university'], str((r['data'] or {}).get('viva_notice_date') or (r['data'] or {}).get('presub_notice_date') or '9999'), r['id']))
    bump, fields, changed_recs, preview = {}, {}, 0, []
    profs = {}
    for r in recs:
        u = r['university']
        if u not in profs:
            profs[u] = get_profile(r['tenant_id'], u); bump[u] = {}
        nxt = next_refs(r['tenant_id'], u, profs[u], bump[u]) if refs else None
        sg = suggest(r['data'] or {}, profs[u], nxt, include_estimates=est)
        if not est:
            sg = {k: v for k, v in sg.items() if v['kind'] == 'rule'}
        if not sg:
            continue
        for rf in REF_FIELDS:
            if rf in sg:
                bump[u][rf] = bump[u].get(rf, 0) + 1
        data = dict(r['data'] or {})
        for k, v in sg.items():
            data[k] = v['value']; fields[k] = fields.get(k, 0) + 1
        changed_recs += 1
        preview.append({'id': r['id'], 'student_name': data.get('student_name'), 'fill': {k: v['value'] for k, v in sg.items()},
                        'kinds': {k: v['kind'] for k, v in sg.items()}})
        if not dry:
            q("UPDATE phd_notice_records SET data=%s, updated_by=%s, updated_at=NOW() WHERE id=%s", (Json(data), session['user_id'], r['id']), commit=True)
    if not dry and changed_recs:
        core.log_action('Edit', 'PhD Notices', None, f'Filled from pattern: {changed_recs} records, ' + ', '.join(f'{FIELD[k]["label"]} ×{c}' for k, c in fields.items()))
    return jsonify({'success': True, 'records': changed_recs, 'fields': {FIELD[k]['label']: c for k, c in fields.items()}, 'preview': preview if dry else []})


@pn_bp.route('/api/phd-notices/profile', methods=['GET', 'PUT'])
@core.login_required
def profile():
    tid = _tid()
    univ = request.args.get('university') or ''
    if request.method == 'PUT':
        univ = (request.json or {}).get('university') or univ
    univ = str(univ).strip()
    if not _allowed_univ(univ):
        return _deny('You do not have access to this university.')
    if request.method == 'GET':
        return jsonify(get_profile(tid, univ))
    if not _can_settings():
        return _deny('Only an Admin can change notice settings.')
    d = (request.json or {}).get('data') or {}
    base = default_profile(univ)
    data = {}
    for k in base:
        if k not in d:
            continue
        v = d.get(k)
        if k in ('header_image', 'footer_image'):
            v = str(v or '')
            if v and not re.match(r'^data:image/(png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=]+$', v):
                return jsonify({'error': 'Letterhead must be a PNG, JPG, GIF or WEBP image'}), 400
            if len(v) > 1_400_000:
                return jsonify({'error': 'Letterhead image is too large (max 1 MB)'}), 400
        elif k in ('eval_fee', 'viva_fee'):
            try:
                v = max(0, min(10000000, int(float(v or 0))))
            except Exception:
                v = 0
        elif k == 'ref_digits':
            try:
                v = max(1, min(6, int(v)))
            except Exception:
                v = 3
        else:
            v = str(v or '')[:4000]
        data[k] = v
    old = get_profile(tid, univ)
    old.update(data)
    q("""INSERT INTO phd_notice_profiles (tenant_id, university, data) VALUES (%s,%s,%s)
         ON CONFLICT (tenant_id, university) DO UPDATE SET data=EXCLUDED.data, updated_at=NOW()""", (tid, univ, Json(old)), commit=True)
    core.log_action('Edit', 'PhD Notice Settings', None, univ)
    return jsonify({'success': True})


NOTICE_CSS = """
@page{size:A4;margin:0}
*{box-sizing:border-box}
body{margin:0;background:#e5e7eb;font-family:'Times New Roman',Times,serif;font-size:12pt;color:#000;line-height:1.4}
.page{width:210mm;height:297mm;margin:10mm auto;background:#fff;position:relative;overflow:hidden;page-break-after:always;break-after:page;box-shadow:0 2px 10px rgba(0,0,0,.15)}
.page:last-child{page-break-after:auto;break-after:auto}
.hd{position:absolute;top:9mm;left:14mm;right:14mm;text-align:center}
.hd img{width:100%;max-height:30mm;object-fit:contain}
.hd .cap{font-weight:bold;font-size:12pt;letter-spacing:.5px;margin-top:2mm;border-bottom:1px solid #000;padding-bottom:1mm}
.ft{position:absolute;bottom:7mm;left:14mm;right:14mm}.ft img{width:100%;max-height:16mm;object-fit:contain}
.body{position:absolute;top:50mm;left:25mm;right:25mm;bottom:26mm;overflow:hidden}
.plain .body{top:50mm}
.nocap .body{top:42mm}
h2{text-align:center;font-size:13pt;text-decoration:underline;margin:4mm 0 5mm}
p{margin:0 0 2.8mm}.j{text-align:justify}.ind{text-indent:12mm}
.dl{display:flex;justify-content:space-between;margin-bottom:5mm}
.sig{margin-top:9mm;font-weight:bold}.sig.right{text-align:right}.sig.left{text-align:left}
.two{display:flex;justify-content:space-between;margin-top:16mm;font-weight:bold}.two div:last-child{text-align:right}
.cc{margin-top:6mm;font-size:11pt}.cc ol{margin:1mm 0 0;padding-left:7mm}
table.kv{margin:4mm 0;border-collapse:collapse}table.kv td{padding:1.2mm 2mm;vertical-align:top}table.kv td:first-child{white-space:nowrap;font-weight:bold}
table.grid{width:100%;border-collapse:collapse;margin:4mm 0}table.grid td,table.grid th{border:1px solid #000;padding:2mm 3mm;vertical-align:top;width:50%}
table.kv2 td:first-child{font-weight:bold;width:38%}
ol.ex{margin:0 0 3mm 10mm}
.page.form .body{top:14mm;bottom:12mm;left:20mm;right:18mm}
.page.logo .hdl{position:absolute;top:8mm;left:20mm;right:18mm;text-align:center}.page.logo .hdl img{max-height:27mm;max-width:100%}
.page.logo .body{top:38mm;bottom:10mm;left:20mm;right:18mm}
.tight p{margin-bottom:1.6mm}.tight .frm .ln{margin-bottom:1.3mm;min-height:5mm}.tight .sig{margin-top:6mm}.tight table.grid td,.tight table.grid th{padding-top:1mm;padding-bottom:1mm}
.tight .bl{height:5.5mm}.tight h2{margin:1mm 0 3mm}.tight .two{margin-top:12mm!important}.tight .cc{margin-top:3mm}
.ofc{text-align:center;font-weight:bold;text-decoration:underline;margin-bottom:5mm}
.frm .ln{display:flex;align-items:baseline;margin:0 0 2.4mm;min-height:6mm}.frm .ln b{font-weight:normal;white-space:nowrap}
.frm .ln span{flex:1;border-bottom:1px dotted #000;margin-left:2mm;padding:0 1mm;min-height:5mm;font-weight:bold}
.frm .ln2,.frm .ln3{display:flex;gap:4mm}.frm .ln2>.ln,.frm .ln3>.ln{flex:1}
.bl{border-bottom:1px solid #555;height:7mm}.frm .bl{border-bottom-style:dotted}
.sm{font-size:10.5pt}.frm.sm .ln{margin-bottom:1.6mm}hr{border:0;border-top:1px solid #000;margin:2mm 0}
table.crit td,table.crit th{padding:1.4mm 2mm;font-size:11pt}table.bill td{padding:2mm 3mm}table.bill td:first-child{width:38%}
ol.rec{margin:1mm 0 2mm;padding-left:6mm}ol.rec li{position:relative;padding-right:10mm;margin-bottom:1.5mm}
.box{position:absolute;right:0;top:0;width:5mm;height:5mm;border:1px solid #000;text-align:center;line-height:5mm}
.tk{font-family:'Segoe UI Symbol','DejaVu Sans',Arial,sans-serif;font-weight:bold;color:#000}.box .tk{font-size:10pt}
.att{margin-bottom:3mm}table.att2 td{padding:3mm 2mm;font-size:12.5pt}table.att2 td:first-child{width:38mm}
.two div{flex:1}.members{white-space:pre-line;margin-top:4mm}
h2.lt{margin:0 0 6mm;font-size:13.5pt}.ltref{margin-bottom:3mm}.ltto{display:flex;justify-content:space-between;align-items:flex-start;gap:8mm;margin-bottom:4mm}.ltto>div:first-child{flex:1}.ltdate{white-space:nowrap}.ltsub{margin:3mm 0 4mm}ol.lt,ul.lt{margin:0 0 3mm;padding-left:9mm}ol.lt li,ul.lt li{text-align:justify;margin-bottom:1.5mm}.ltclose{margin-top:6mm}.lr{display:flex;justify-content:space-between;gap:8mm}.lr span:first-child:empty{flex:0}.gap{display:block;height:5mm}.ltcc{margin-top:3mm}.ltcc ol{margin:1mm 0 0;padding-left:9mm}.tight .gap{height:3.5mm}
.blank{background:#FEF08A;border-bottom:1px dashed #b45309;padding:0 2px;font-family:Arial,sans-serif;font-size:9pt;color:#92400e}
.bar{position:sticky;top:0;z-index:5;background:#0f172a;color:#fff;padding:10px 16px;font:13px Arial,sans-serif;display:flex;gap:10px;align-items:center}
.bar button{padding:7px 14px;border:0;border-radius:6px;cursor:pointer;font-weight:bold}.bar .p{background:#1A6CF6;color:#fff}
.bar .warn{background:#FEF08A;color:#92400e;padding:3px 8px;border-radius:5px}
@media print{body{background:#fff}.page{margin:0;box-shadow:none}.bar{display:none}.blank{background:none;border-bottom:1px solid #000;color:#000}}
"""


# A long address or topic can push a letter past one page: shrink that page's text a little (not below 10.5pt)
# and say so in the top bar if it still does not fit.
FIT_JS = """<script>(function(){
/* Same text size on every page of the same kind (letters 12pt, forms 11pt). A page that does not fit first gets tighter
   spacing, then smaller text (not below 10pt); then every page of that kind takes the size of the smallest one so the
   set looks even. */
function base(s){return s.classList.contains('form')||s.classList.contains('logo')?11:12;}
function fits(b){return b.scrollHeight<=b.clientHeight+1;}
var need={};
document.querySelectorAll('.page').forEach(function(s){var b=s.querySelector('.body'),k=base(s),fs=k;b.style.fontSize=fs+'pt';
  if(!fits(b))s.classList.add('tight');
  while(!fits(b)&&fs>10){fs-=0.25;b.style.fontSize=fs+'pt';}
  var g=s.classList.contains('form')||s.classList.contains('logo')?'form':(s.classList.contains('ltrp')?'tpl':'letter');need[g]=Math.min(need[g]||99,fs);s.dataset.g=g;});
var over=0;
document.querySelectorAll('.page').forEach(function(s){var b=s.querySelector('.body');b.style.fontSize=need[s.dataset.g]+'pt';
  if(!fits(b))s.classList.add('tight');if(!fits(b)){over++;s.style.outline='3px solid #dc2626';}});
if(over){var w=document.createElement('span');w.className='warn';w.style.background='#FECACA';w.style.color='#991B1B';
w.textContent=over+' page(s) too long for one sheet (red border): shorten the address or topic';document.querySelector('.bar b').after(w);}})();</script>"""


@pn_bp.route('/api/phd-notices/render', methods=['POST'])
@core.login_required
def render():
    d = request.json or {}
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()][:300]
    tid = _tid()
    tpls = {f'tpl:{t["id"]}': t for t in letter_templates(tid)}
    keys = [k for k in (d.get('notices') or []) if k in NOTICE or k in tpls]
    letter_date = parse_date(d.get('letter_date')) if d.get('letter_date') else None  # for scholars whose letter date is still empty
    # never print the same evaluation letter twice: the 'both examiners' set holds the single sets and their letters
    if 'eval_pack_both' in keys:
        keys = [k for k in keys if k not in ('eval_pack_ex1', 'eval_pack_ex2', 'eval_ex1', 'eval_ex2')]
    if 'eval_pack_ex1' in keys:
        keys = [k for k in keys if k != 'eval_ex1']
    if 'eval_pack_ex2' in keys:
        keys = [k for k in keys if k != 'eval_ex2']
    if not ids or not keys:
        return jsonify({'error': 'Choose at least one student and one notice'}), 400
    letterhead = d.get('letterhead', True)
    fmt = d.get('date_format') or 'DD-MM-YYYY'
    order = d.get('order') or 'student'
    recs = [r for r in (_get_rec(i) for i in ids) if r]
    if not recs:
        return jsonify({'error': 'Records not found'}), 404
    recs.sort(key=lambda r: ids.index(r['id']))
    profs, pages, blanks = {}, [], 0
    pairs = [(r, k) for r in recs for k in keys] if order == 'student' else [(r, k) for k in keys for r in recs]
    # a letter format meant for one university is not printed for another university's scholar
    pairs = [(r, k) for r, k in pairs if k in NOTICE or not tpls[k]['university'] or tpls[k]['university'] == r['university']]
    if not pairs:
        return jsonify({'error': 'The chosen letter format is for another university'}), 400
    issues, ref_used, issued = {}, {}, []
    tpl_ids = [t['id'] for k, t in tpls.items() if k in keys]
    if tpl_ids:
        for x in q("SELECT * FROM phd_letter_issues WHERE tenant_id=%s AND template_id = ANY(%s) AND record_id = ANY(%s)", (tid, tpl_ids, [r['id'] for r in recs])):
            issues[(x['record_id'], x['template_id'])] = x
    for r, k in pairs:
        u = r['university']
        if u not in profs:
            profs[u] = get_profile(r['tenant_id'], u)
        p = profs[u]
        rr = _R(r['data'] or {}, p, fmt); rr.tid, rr.univ, rr.batch = r['tenant_id'], u, r.get('batch') or ''
        tpl = tpls.get(k)
        if tpl:
            data = r['data'] or {}
            iss = issues.get((r['id'], tpl['id']))
            df = tpl.get('date_field')
            ld = (iss and iss['letter_date'] and iss['letter_date'].isoformat()) or (parse_date(data.get(df)) if df else None) or letter_date
            ref = (iss and iss['ref_no']) or (_next_lt_ref(tid, tpl, ref_used) if tpl.get('ref_prefix') else '')
            body = lt_body(rr, tpl, ld, ref, fmt)
            issued.append((r, tpl, ld, ref, bool(iss)))
        else:
            body = NOTICE[k][3](rr)
        blanks += body.count('class="blank"')
        hd = ''
        show_cap = p.get('header_caption') and (not tpl or tpl.get('show_caption'))
        if letterhead:
            hd = ('<div class="hd">' + (f'<img src="{p["header_image"]}" alt="">' if p.get('header_image') else f'<div style="font-size:18pt;font-weight:bold">{_h(p.get("university_name"))}</div>')
                  + (f'<div class="cap">{_h(p.get("header_caption"))}</div>' if show_cap else '') + '</div>'
                  + (f'<div class="ft"><img src="{p["footer_image"]}" alt=""></div>' if p.get('footer_image') else ''))
        parts = re.split(r'<!--PAGE:(lh|plain|logo)-->', body)  # [first, mode, body, mode, body ...]
        segs = ([('lh', parts[0])] if parts[0].strip() else []) + [(parts[i], parts[i + 1]) for i in range(1, len(parts) - 1, 2)]
        for mode, b in segs:
            if mode == 'plain':  # inner pages of a form: no letterhead, more room for writing
                pages.append(f'<section class="page form"><div class="body">{b}</div></section>')
            elif mode == 'logo':  # long forms: only a small letterhead image on top, no footer
                logo = (f'<div class="hdl"><img src="{p["header_image"]}" alt=""></div>' if p.get('header_image') else f'<div class="hdl"><b style="font-size:15pt">{_h(p.get("university_name"))}</b></div>') if letterhead else ''
                pages.append(f'<section class="page logo">{logo}<div class="body">{b}</div></section>')
            else:
                cls = ('' if letterhead else ' plain') + (' ltrp' if tpl else '') + (' nocap' if tpl and not show_cap else '')  # no caption line: the letter can start higher
                pages.append(f'<section class="page{cls}">{hd}<div class="body">{b}</div></section>')
    if not d.get('preview'):
        for r, tpl, ld, ref, had in issued:  # register: ref no. and date stay the same when the letter is printed again
            if not had:
                q("""INSERT INTO phd_letter_issues (tenant_id, record_id, template_id, ref_no, letter_date, issued_by) VALUES (%s,%s,%s,%s,%s,%s)
                     ON CONFLICT (record_id, template_id) DO NOTHING""", (tid, r['id'], tpl['id'], ref or None, ld, session['user_id']), commit=True)
            df = tpl.get('date_field')
            if df and ld and not str((r['data'] or {}).get(df) or '').strip():  # fill the scholar's letter-date column, like the master sheet
                q("UPDATE phd_notice_records SET data = data || %s, updated_by=%s, updated_at=NOW() WHERE id=%s AND tenant_id=%s",
                  (Json({df: ld}), session['user_id'], r['id'], tid), commit=True)
        for r, k in pairs:
            q("INSERT INTO phd_notice_log (tenant_id, record_id, notice, printed_by) VALUES (%s,%s,%s,%s)", (tid, r['id'], k, session['user_id']), commit=True)
        core.log_action('Print', 'PhD Notices', None, f'{len(pages)} notice page(s) for {len(recs)} student(s)')
    title = f'Ph.D Notices ({len(pages)} pages)'
    warn = f'<span class="warn">{blanks} empty field(s) highlighted in yellow</span>' if blanks else '<span>All fields filled</span>'
    doc = (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title><style>{NOTICE_CSS}</style></head><body>'
           f'<div class="bar"><b>{title}</b>{warn}<span style="margin-left:auto"></span><button class="p" onclick="window.print()">Print / Save as PDF</button>'
           '<button onclick="window.close()">Close</button></div>' + ''.join(pages) + FIT_JS + '</body></html>')
    return jsonify({'html': doc, 'pages': len(pages), 'blanks': blanks})


# --------------------------------------------------------------------------- address slips
# The envelopes are bigger than a printer takes, so the address is printed on A4 paper, cut out and pasted on the envelope.
SLIP_LAYOUTS = {  # key -> (label, columns, rows, font pt)
    'a4_1': ('1 address per A4 page (large)', 1, 1, 22),
    'a4_2': ('2 addresses per A4 page', 1, 2, 17),
    'a4_4': ('4 addresses per A4 page', 2, 2, 13),
    'a4_8': ('8 addresses per A4 page (labels)', 2, 4, 11),
}
ENV_WHO = {'ex1': ('eval_examiner_name', 'eval_examiner_address', 'Thesis Evaluation'), 'ex2': ('viva_examiner_name', 'viva_examiner_address', 'Thesis Evaluation / Viva-Voce')}


@pn_bp.route('/api/phd-notices/address-slips', methods=['POST'])
@core.login_required
def address_slips():
    """A4 pages with the external examiners' addresses (To, and optional From), with cut lines, to paste on envelopes."""
    d = request.json or {}
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()][:300]
    who = [w for w in (d.get('who') or ['ex1', 'ex2']) if w in ENV_WHO]
    lay = SLIP_LAYOUTS.get(d.get('layout') or 'a4_2', SLIP_LAYOUTS['a4_2'])
    if not ids or not who:
        return jsonify({'error': 'Choose at least one scholar and one examiner'}), 400
    recs = [r for r in (_get_rec(i) for i in ids) if r]
    recs.sort(key=lambda r: ids.index(r['id']))
    profs, slips, skipped = {}, [], []
    for r in recs:
        data = r['data'] or {}
        u = r['university']
        if u not in profs:
            profs[u] = get_profile(r['tenant_id'], u)
        p = profs[u]
        for w in who:
            nk, ak, purpose = ENV_WHO[w]
            name, addr = str(data.get(nk) or '').strip(), str(data.get(ak) or '').strip()
            if not name or not addr:
                skipped.append(f'{data.get("student_name")}: Examiner {w[-1]} ' + ('name' if not name else 'address') + ' is empty')
                continue
            to = '<br>'.join(_h(x) for x in [name] + [l.strip() for l in addr.split('\n') if l.strip()])
            frm = ''
            if d.get('sender', True):
                lines = [p.get('dean_title'), p.get('university_name')] + [l for l in str(p.get('from_address') or p.get('address') or '').split('\n') if l.strip()]
                frm = '<div class="frm"><b>From:</b><br>' + '<br>'.join(_h(x) for x in lines if x) + '</div>'
            re_line = ''
            if d.get('scholar_line', True):
                re_line = f'<div class="re">Ph.D {purpose}: {_h(data.get("student_name"))}' + (f' ({_h(data.get("enrollment_no"))})' if data.get('enrollment_no') else '') + '</div>'
            slips.append(f'<div class="slip"><div class="to"><div class="lbl">To,</div>{to}</div>{frm}{re_line}</div>')
    if not slips:
        return jsonify({'error': 'Nothing to print: ' + '; '.join(skipped[:5])}), 400
    lbl, cols, rows, fs = lay
    per = cols * rows
    pages = ''.join('<section class="sheet">' + ''.join(slips[i:i + per]) + '</section>' for i in range(0, len(slips), per))
    css = ("@page{size:A4;margin:0}*{box-sizing:border-box}body{margin:0;background:#e5e7eb;font-family:'Times New Roman',Times,serif;color:#000}"
           f".sheet{{width:210mm;height:297mm;margin:8mm auto;background:#fff;padding:8mm;display:grid;grid-template-columns:repeat({cols},1fr);grid-template-rows:repeat({rows},1fr);"
           "page-break-after:always;break-after:page;box-shadow:0 2px 8px rgba(0,0,0,.15)}.sheet:last-child{page-break-after:auto;break-after:auto}"
           f".slip{{border:1px dashed #9ca3af;padding:{max(5, 12 - per)}mm;display:flex;flex-direction:column;justify-content:center;overflow:hidden;font-size:{fs}pt;line-height:1.35}}"
           ".to .lbl{font-weight:bold}.to{margin-left:8%}.frm{margin-top:6%;font-size:.62em;line-height:1.3}.re{margin-top:4%;font-size:.55em;color:#333}"
           ".bar{position:sticky;top:0;z-index:5;background:#0f172a;color:#fff;padding:10px 16px;font:13px Arial,sans-serif;display:flex;gap:10px;align-items:center;flex-wrap:wrap}"
           ".bar button{padding:7px 14px;border:0;border-radius:6px;cursor:pointer;font-weight:bold}.bar .p{background:#1A6CF6;color:#fff}.bar .warn{background:#FEF08A;color:#92400e;padding:3px 8px;border-radius:5px}"
           "@media print{body{background:#fff}.sheet{margin:0;box-shadow:none}.bar{display:none}}")
    fit = ("<script>document.querySelectorAll('.slip').forEach(function(s){var f=parseFloat(getComputedStyle(s).fontSize)*0.75;"
           "while((s.scrollHeight>s.clientHeight+1||s.scrollWidth>s.clientWidth+1)&&f>8){f-=0.5;s.style.fontSize=f+'pt';}});</script>")
    warn = (f'<span class="warn">{len(skipped)} skipped: ' + _h('; '.join(skipped[:4])) + ('…' if len(skipped) > 4 else '') + '</span>') if skipped else ''
    core.log_action('Print', 'PhD Notices', None, f'{len(slips)} address slip(s)')
    n_pages = (len(slips) + per - 1) // per
    doc = (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>Addresses ({len(slips)})</title><style>{css}</style></head><body>'
           f'<div class="bar"><b>{len(slips)} address(es) on {n_pages} A4 page(s)</b>{warn}<span style="margin-left:auto">Cut along the dotted lines and paste on the envelope.</span>'
           '<button class="p" onclick="window.print()">Print</button><button onclick="window.close()">Close</button></div>' + pages + fit + '</body></html>')
    return jsonify({'html': doc, 'slips': len(slips), 'pages': n_pages, 'skipped': skipped})


@pn_bp.route('/api/phd-notices/slip-layouts')
@core.login_required
def slip_layouts():
    return jsonify([{'key': k, 'label': v[0]} for k, v in SLIP_LAYOUTS.items()])


# --------------------------------------------------------------------------- sync into the main student records
TITLE_RE = re.compile(r'^(dr|prof|professor|mr|mrs|ms|miss|shri|smt)\b\.?\s*', re.I)


def guide_key(name):
    """'Dr. D. Sucharitha' and 'D Sucharitha' are the same guide."""
    s = re.sub(r'[^\w\s]', ' ', str(name or '')).strip()
    prev = None
    while prev != s:
        prev = s; s = TITLE_RE.sub('', s).strip()
    return norm(s)


def _clean_guide_name(name):
    return re.sub(r'\s+', ' ', str(name or '')).strip()[:120]


@pn_bp.route('/api/phd-notices/sync-students', methods=['POST'])
@core.login_required
def sync_students():
    """Copy guide, co-guide, topic, enrollment no. and viva date from the notice records into the matching students.
    {university, ids?, overwrite, create_guides, dry_run}. Only fills empty values unless overwrite is set."""
    if not (core.is_admin() or (core.has_any_perm('can_edit_student') and core.has_any_perm('can_manage_universities'))):
        return _deny('Only an Admin (or staff who can edit students and manage universities) can do this.')
    tid, d = _tid(), request.json or {}
    univ = (d.get('university') or '').strip()
    if not _allowed_univ(univ):
        return _deny('You do not have access to this university.')
    dry, overwrite, create = bool(d.get('dry_run', True)), bool(d.get('overwrite')), bool(d.get('create_guides', True))
    u = q("SELECT id, name FROM universities WHERE tenant_id=%s AND LOWER(TRIM(name))=LOWER(TRIM(%s))", (tid, univ), one=True)
    sql, params = "SELECT * FROM phd_notice_records WHERE tenant_id=%s AND university=%s", [tid, univ]
    ids = [int(x) for x in (d.get('ids') or []) if str(x).isdigit()]
    if not ids:  # only the scholars the user picked: the sheet also holds students of other businesses
        return jsonify({'error': 'Tick the scholars to copy first'}), 400
    sql += " AND id = ANY(%s)"; params.append(ids)
    recs = q(sql + " ORDER BY batch, (data->>'student_name')", params)
    studs = q("SELECT id, name, course, subject, university, enroll_no, research_topic, viva_date FROM students WHERE tenant_id=%s", (tid,))
    by_enr = {re.sub(r'\s+', '', str(s['enroll_no'] or '')).upper(): s for s in studs if s.get('enroll_no')}
    by_name = {}
    for s in studs:
        if norm(s.get('university')) == norm(univ):
            by_name.setdefault(norm(s['name']), []).append(s)
    guides = {}
    if u:
        for gr in q("SELECT id, name, designation, subject FROM guides WHERE tenant_id=%s AND university_id=%s", (tid, u['id'])):
            guides.setdefault(guide_key(gr['name']), gr)
    current = {}
    for gs in q("""SELECT gs.student_id, COALESCE(gs.role,'guide') AS role, g.id, g.name FROM guide_students gs JOIN guides g ON g.id=gs.guide_id
                   WHERE g.tenant_id=%s""", (tid,)):
        current[(gs['student_id'], gs['role'])] = gs
    rep = {'records': len(recs), 'matched': 0, 'unmatched': [], 'not_phd': [], 'topic': 0, 'viva_date': 0, 'enroll_no': 0,
           'guide': 0, 'co_guide': 0, 'new_guides': [], 'conflicts': [], 'errors': [], 'linked': 0, 'details': []}
    if not u:
        rep['errors'].append(f'"{univ}" is not in your Universities list, so guides cannot be attached. Add the university first.')
    new_guides = {}
    for r in recs:
        data = r['data'] or {}
        enr = re.sub(r'\s+', '', str(data.get('enrollment_no') or '')).upper()
        s = None
        if r.get('student_id'):
            s = next((x for x in studs if x['id'] == r['student_id']), None)
        if not s and enr:
            s = by_enr.get(enr)
        if not s:
            cands = by_name.get(norm(data.get('student_name')), [])
            s = cands[0] if len(cands) == 1 else None
        if not s:
            rep['unmatched'].append(f'{data.get("student_name")} ({data.get("enrollment_no") or "no enrollment"})'); continue
        rep['matched'] += 1
        chg = []
        rep['details'].append({'name': s['name'], 'changes': chg})
        if not dry and r.get('student_id') != s['id']:
            q("UPDATE phd_notice_records SET student_id=%s WHERE id=%s", (s['id'], r['id']), commit=True); rep['linked'] += 1
        if not core.is_phd_course(s.get('course')):
            rep['not_phd'].append(f'{s["name"]} (course: {s.get("course") or "empty"})'); continue
        topic = str(data.get('approved_topic') or '').strip()
        if topic and (overwrite or not str(s.get('research_topic') or '').strip()) and norm(topic) != norm(s.get('research_topic')):
            rep['topic'] += 1; chg.append('topic')
            if not dry:
                core.save_phd_topic(s['id'], {'research_topic': topic, 'topic_status': 'Approved'})
        if enr and not s.get('enroll_no'):
            rep['enroll_no'] += 1; chg.append('enrollment no.')
            if not dry:
                q("UPDATE students SET enroll_no=%s WHERE id=%s", (data.get('enrollment_no').strip(), s['id']), commit=True)
        vd = parse_date(data.get('viva_date'))
        if vd and (overwrite or not s.get('viva_date')) and str(s.get('viva_date') or '')[:10] != vd:
            rep['viva_date'] += 1; chg.append('viva date ' + fmt_date(vd))
            if not dry:
                q("UPDATE students SET viva_date=%s WHERE id=%s", (vd, s['id']), commit=True)
        if not u:
            continue
        for role, fld in (('guide', 'guide_name'), ('co_guide', 'co_guide')):
            gname = _clean_guide_name(data.get(fld))
            if not gname or guide_key(gname) in ('', 'na', 'nil', 'none'):
                continue
            k = guide_key(gname)
            gr = guides.get(k)
            if not gr:
                if not create:
                    rep['errors'].append(f'{gname} is not a guide of {univ}'); continue
                if k not in new_guides:
                    new_guides[k] = gname; rep['new_guides'].append(gname)
                if dry:
                    gr = {'id': None, 'name': gname}
                else:
                    gr = q_ret("INSERT INTO guides (tenant_id,university_id,name,designation,subject,created_by) VALUES (%s,%s,%s,'',%s,%s) RETURNING id, name, designation, subject",
                               (tid, u['id'], gname, data.get('subject') or s.get('subject') or None, session['user_id']))
                    core.log_action('Add', 'Guide', gr['id'], f'{gname} (from PhD Notices)')
                guides[k] = gr
            cur = current.get((s['id'], role))
            if cur and gr.get('id') and cur['id'] == gr['id']:
                continue
            if cur and guide_key(cur['name']) == k:
                continue
            if cur and not overwrite:
                rep['conflicts'].append(f'{s["name"]}: {"co-guide" if role == "co_guide" else "guide"} in the system is {cur["name"]}, the sheet says {gname}')
                continue
            other = current.get((s['id'], 'co_guide' if role == 'guide' else 'guide'))
            if other and gr.get('id') and other['id'] == gr['id']:
                rep['conflicts'].append(f'{s["name"]}: {gname} is both guide and co-guide in the sheet'); continue
            rep[role] += 1; chg.append(('co-guide ' if role == 'co_guide' else 'guide ') + gr['name'])
            if not dry:
                try:
                    core.assign_student_to_guide(s['id'], gr['id'], role, check_subject=False)
                    current[(s['id'], role)] = {'id': gr['id'], 'name': gr['name']}
                except ValueError as ex:
                    rep['errors'].append(f'{s["name"]}: {ex}')
    if not dry:
        core.log_action('Edit', 'PhD Notices', None, f'Copied to students ({univ}): {rep["matched"]} matched, topics {rep["topic"]}, guides {rep["guide"]}, co-guides {rep["co_guide"]}, viva dates {rep["viva_date"]}')
    rep['dry_run'] = dry
    return jsonify(rep)
