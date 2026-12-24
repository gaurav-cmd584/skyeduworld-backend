/* fee_margin.js - fee-type wise accounts (student charge vs university fee vs margin), e.g. a Document Fee charged
   Rs 5,000 to the student of which Rs 3,000 goes to the university.
   * Student form: fee-type comparison under the University Fee Structure
   * Student detail: "+ Document / Other Fee" adds the fee to both sides at once; fee-type wise table
   * Reports: "Fee Type Margin"
   Backend: fee_margin.py */
(function(){
'use strict';
var $=function(id){return document.getElementById(id);};
function el(html){var t=document.createElement('div');t.innerHTML=html.trim();return t.firstChild;}
function E(x){return escH(x==null?'':String(x));}
function rsx(n){return typeof fmt==='function'?fmt(Number(n||0)):'\u20B9'+Number(n||0).toLocaleString('en-IN');}
function tkey(n){return String(n||'').toLowerCase().replace(/[^a-z0-9 ]/g,' ').replace(/\b(fee|fees|charges?)\b/g,' ').replace(/\s+/g,' ').trim()||'other';}

document.head.appendChild(el('<style>'+
'.fm-tbl{width:100%;border-collapse:collapse;font-size:12px;margin-top:8px}.fm-tbl th,.fm-tbl td{padding:6px 8px;border-bottom:1px solid var(--bd);text-align:right}.fm-tbl th:first-child,.fm-tbl td:first-child{text-align:left}'+
'.fm-tbl th{font-size:10.5px;text-transform:uppercase;letter-spacing:.04em;color:var(--slate);font-weight:700}.fm-tbl tr.tot td{font-weight:700;border-top:2px solid var(--bd)}'+
'.fm-pos{color:#047857;font-weight:700}.fm-neg{color:#B91C1C;font-weight:700}.fm-box{border:1px solid var(--bd);border-radius:10px;padding:10px 14px;margin:0 14px 12px;background:var(--slate-lt,#F8FAFC)}'+
'.fm-box h5{margin:0;font-size:12px;display:flex;justify-content:space-between;align-items:center}'+
'</style>'));

/* ------------------------------------------------------------------ student form: fee-type comparison */
function pairRows(sRows,uRows){
  var m={},order=[];
  function add(r,side){var amt=parseFloat(r.amount)||0;if(!amt)return;var k=tkey(r.fee_type);if(!m[k]){m[k]={name:r.fee_type||'Other',s:0,u:0};order.push(k);}m[k][side]+=amt;if(side==='s')m[k].name=r.fee_type||m[k].name;}
  (sRows||[]).forEach(function(r){add(r,'s');});(uRows||[]).forEach(function(r){add(r,'u');});
  return order.map(function(k){return m[k];});
}
function pairTable(rows,extra){
  if(!rows.length)return '';
  var S=0,U=0;
  var body=rows.map(function(r){S+=r.s;U+=r.u;var d=r.s-r.u;
    return '<tr><td>'+E(r.name)+'</td><td>'+rsx(r.s)+'</td><td>'+rsx(r.u)+'</td><td class="'+(d<0?'fm-neg':'fm-pos')+'">'+rsx(d)+(r.s&&!r.u?' <span class="cm">(no university part)</span>':(!r.s&&r.u?' <span class="cm">(not charged to student)</span>':''))+'</td></tr>';}).join('');
  return '<table class="fm-tbl"><thead><tr><th>Fee type</th><th>Charged to student</th><th>Payable to university</th><th>Your margin</th></tr></thead><tbody>'+body+
    '<tr class="tot"><td>Total</td><td>'+rsx(S)+'</td><td>'+rsx(U)+'</td><td class="'+(S-U<0?'fm-neg':'fm-pos')+'">'+rsx(S-U)+'</td></tr></tbody></table>'+(extra||'');
}
function formBox(){
  var m=$('ufee-margin');if(!m)return null;var sec=m.closest('.fee-sec')||m.parentNode.parentNode;var box=$('fm-form');
  if(!box){box=el('<div class="fm-box" id="fm-form"><h5><span>Fee-type wise: student vs university <span class="tip" data-tip="Each fee type of the student is matched with the same fee type of the university. Example: Document Fee 5,000 charged to the student and 3,000 payable to the university = 2,000 margin. Commission is not taken out here.">i</span></span></h5><div id="fm-form-t"></div></div>');
    sec.insertAdjacentElement('afterend',box);}
  return box;
}
if(typeof updateFeeTotals==='function'){var _uftM=updateFeeTotals;updateFeeTotals=function(){var r=_uftM.apply(this,arguments);
  try{var box=formBox();if(box){var rows=pairRows(feeRowsS,feeRowsU);var show=rows.length>1||rows.some(function(x){return x.s&&x.u;});box.style.display=show?'':'none';$('fm-form-t').innerHTML=pairTable(rows);}}catch(e){}
  return r;};}

/* ------------------------------------------------------------------ student detail */
function detailSection(id){
  var body=$('student-detail-body');if(!body)return;
  var addBtn=[].find.call(body.querySelectorAll('button'),function(b){return /\+ Add Breakup/.test(b.textContent);});
  if(addBtn&&!$('fm-add-btn')&&(isSA()||perm('can_edit_student')))addBtn.insertAdjacentElement('beforebegin',el('<button class="btn btn-g btn-sm" id="fm-add-btn" onclick="fmPaired('+id+')" style="margin-right:6px">+ Document / Other Fee</button>'));
  var cards=body.querySelector('.stats-row');if(!cards||$('fm-detail'))return;
  var box=el('<div class="fm-box" id="fm-detail" style="margin:12px 0 0"><h5><span>Fee-type wise account</span><span class="cm">charged · received · university · paid · margin</span></h5><div id="fm-detail-t"><div class="cm">Loading…</div></div></div>');
  cards.insertAdjacentElement('afterend',box);
  api('GET','/students/'+id+'/fee-types').then(function(rows){var t=$('fm-detail-t');if(!t)return;rows=Array.isArray(rows)?rows:[];
    if(!rows.length){box.remove();return;}
    var T=function(f){return rows.reduce(function(n,r){return n+Number(r[f]||0);},0);};
    t.innerHTML='<table class="fm-tbl"><thead><tr><th>Fee type</th><th>Charged</th><th>Received</th><th>To university</th><th>Paid to univ.</th><th>Margin</th><th>Student pending</th><th>Univ. pending</th></tr></thead><tbody>'+
      rows.map(function(r){return '<tr><td>'+E(r.fee_type)+(r.remarks?'<div class="cm">'+E(r.remarks)+'</div>':'')+'</td><td>'+rsx(r.charged)+'</td><td>'+rsx(r.received)+'</td><td>'+rsx(r.univ_amount)+'</td><td>'+rsx(r.univ_paid)+'</td>'+
        '<td class="'+(r.margin<0?'fm-neg':'fm-pos')+'">'+rsx(r.margin)+'</td><td>'+(r.student_pending?'<span class="fm-neg">'+rsx(r.student_pending)+'</span>':'—')+'</td><td>'+(r.univ_pending?'<span class="fm-neg">'+rsx(r.univ_pending)+'</span>':'—')+'</td></tr>';}).join('')+
      '<tr class="tot"><td>Total</td><td>'+rsx(T('charged'))+'</td><td>'+rsx(T('received'))+'</td><td>'+rsx(T('univ_amount'))+'</td><td>'+rsx(T('univ_paid'))+'</td><td>'+rsx(T('margin'))+'</td><td>'+rsx(T('student_pending'))+'</td><td>'+rsx(T('univ_pending'))+'</td></tr></tbody></table>';});
}
if(typeof showStudentDetail==='function'){var _ssdM=showStudentDetail;showStudentDetail=async function(id){var r=await _ssdM.apply(this,arguments);try{detailSection(id);}catch(e){}return r;};}

window.fmPaired=function(sid){
  var names=(typeof feeTypeNames==='function'?feeTypeNames():['Document Fee']);if(names.indexOf('Document Fee')===-1)names.unshift('Document Fee');
  var m=$('m-fm-pair');if(m)m.remove();
  m=el('<div class="modal-bg" id="m-fm-pair"><div class="modal" style="max-width:560px"><div class="modal-hd"><div class="modal-title">Add Document / Other Fee</div><button class="mcls" onclick="closeM(\'m-fm-pair\')">&#10005;</button></div>'+
    '<div style="padding:16px 18px"><div class="cm" style="margin-bottom:12px">One fee on both sides: what you charge the student is added to the student\u2019s fee (to collect), and what the university takes is added to the university payable (to pay). The difference is your margin.</div>'+
    '<div class="form-grid"><div class="fg full"><label class="fl">Fee type</label><select class="fs" id="fmp-type">'+names.map(function(n){return '<option'+(n==='Document Fee'?' selected':'')+'>'+E(n)+'</option>';}).join('')+'</select></div>'+
    '<div class="fg"><label class="fl">Charge to student (\u20B9)</label><input class="fi" type="number" min="0" id="fmp-s" oninput="fmCalc()"></div>'+
    '<div class="fg"><label class="fl">Pay to university (\u20B9)</label><input class="fi" type="number" min="0" id="fmp-u" oninput="fmCalc()"></div>'+
    '<div class="fg"><label class="fl">Due date</label><input class="fi" type="date" id="fmp-due"></div>'+
    '<div class="fg"><label class="fl">Which document / note</label><input class="fi" id="fmp-rem" maxlength="300" placeholder="e.g. Provisional Certificate, Migration"></div>'+
    '<div class="fg full"><div id="fmp-calc" style="font-size:13px;font-weight:700"></div></div></div></div>'+
    '<div class="form-footer"><button class="btn btn-g" onclick="closeM(\'m-fm-pair\')">Cancel</button><button class="btn btn-p" onclick="fmSavePaired('+sid+')">Save</button></div></div></div>');
  document.body.appendChild(m);openM('m-fm-pair');fmCalc();
};
window.fmCalc=function(){var s=parseFloat(v('fmp-s'))||0,u=parseFloat(v('fmp-u'))||0,c=$('fmp-calc');if(!c)return;
  c.innerHTML=(s||u)?'Student '+rsx(s)+' \u2212 University '+rsx(u)+' = <span class="'+(s-u<0?'fm-neg':'fm-pos')+'">Margin '+rsx(s-u)+'</span>':'';};
window.fmSavePaired=async function(sid){
  var s=parseFloat(v('fmp-s'))||0,u=parseFloat(v('fmp-u'))||0;
  if(!s&&!u){toast('Enter the amount for the student or for the university','er');return;}
  if(u>s&&s>0&&!confirm('The university amount is more than what the student is charged (loss of '+rsx(u-s)+'). Save anyway?'))return;
  var r=await api('POST','/students/'+sid+'/paired-fee',{fee_type:v('fmp-type'),student_amount:s,univ_amount:u,due_date:v('fmp-due'),remarks:v('fmp-rem')});
  if(r&&r.success){closeM('m-fm-pair');toast('Added. Margin '+rsx(r.margin),'ok');if(typeof loadStudents==='function')try{await loadStudents();}catch(e){}showStudentDetail(sid);}
};

/* ------------------------------------------------------------------ report */
if(typeof RPT_CFG==='object'){
  RPT_CFG.feemargin={title:'Fee Type Margin',sub:'Per fee type (Document Fee, Degree, Tuition…): charged to student, paid to university, margin and what is pending',
    filtersHTML:function(){var r=typeof presetRange==='function'?presetRange('fy'):{from:'',to:''};
      var unis=(typeof allUnivs!=='undefined'?allUnivs:[]).map(function(u){return '<option>'+E(u.name)+'</option>';}).join('');
      var fts=(typeof feeTypeNames==='function'?feeTypeNames():[]).map(function(n){return '<option'+(n==='Document Fee'?' selected':'')+'>'+E(n)+'</option>';}).join('');
      return '<div class="fg"><label class="fl">Fee date from</label><input class="fi" type="date" id="rf-fmfrom" value="'+r.from+'"></div><div class="fg"><label class="fl">To</label><input class="fi" type="date" id="rf-fmto" value="'+r.to+'"></div>'+
        '<div class="fg"><label class="fl">Fee type</label><select class="fs" id="rf-fmtype"><option value="">All fee types</option>'+fts+'</select></div>'+
        '<div class="fg"><label class="fl">University</label><select class="fs" id="rf-fmuni"><option value="">All</option>'+unis+'</select></div>'+
        '<div class="fg"><label class="fl">Show</label><select class="fs" id="rf-fmgroup"><option value="">Student-wise</option><option value="fee_type">Total per fee type</option><option value="university">Total per university</option></select></div>';},
    getData:async function(){
      var qs='?from='+encodeURIComponent(v('rf-fmfrom')||'')+'&to='+encodeURIComponent(v('rf-fmto')||'')+(v('rf-fmtype')?'&fee_type='+encodeURIComponent(v('rf-fmtype')):'')+(v('rf-fmuni')?'&university='+encodeURIComponent(v('rf-fmuni')):'');
      var d=await api('GET','/reports/fee-type-margin'+qs);if(!Array.isArray(d))throw new Error((d&&d.error)||'Report could not be loaded');
      var T=function(f){return d.reduce(function(s,r){return s+Number(r[f]||0);},0);},g=v('rf-fmgroup');
      if(!g){var rows=d.map(function(r){return [r.student_code||'',r.name,r.university||'',r.fee_type,r.first_date||'',r.charged,r.received,r.univ_amount,r.univ_paid,r.margin,r.student_pending,r.univ_pending,r.remarks||''];});
        rows.push(['Total','','','','',T('charged'),T('received'),T('univ_amount'),T('univ_paid'),T('margin'),T('student_pending'),T('univ_pending'),'']);
        return {title:'Fee_Type_Margin',headers:['Code','Student','University','Fee Type','Fee Date','Charged','Received','To University','Paid to University','Margin','Student Pending','University Pending','Note'],rows:rows};}
      var b={},ord=[];d.forEach(function(r){var k=g==='fee_type'?r.fee_type:(r.university||'(none)');var kk=g==='fee_type'?tkey(k):k;if(!b[kk]){b[kk]={name:k,n:0,c:0,rc:0,u:0,up:0,m:0,sp:0,upd:0};ord.push(kk);}
        var x=b[kk];x.n++;x.c+=+r.charged;x.rc+=+r.received;x.u+=+r.univ_amount;x.up+=+r.univ_paid;x.m+=+r.margin;x.sp+=+r.student_pending;x.upd+=+r.univ_pending;});
      var rows2=ord.sort(function(a,c){return String(b[a].name).localeCompare(String(b[c].name));}).map(function(k){var x=b[k];return [x.name,x.n,x.c,x.rc,x.u,x.up,x.m,x.sp,x.upd];});
      rows2.push(['Total',d.length,T('charged'),T('received'),T('univ_amount'),T('univ_paid'),T('margin'),T('student_pending'),T('univ_pending')]);
      return {title:'Fee_Type_Margin_by_'+g,headers:[g==='fee_type'?'Fee Type':'University','Entries','Charged','Received','To University','Paid to University','Margin','Student Pending','University Pending'],rows:rows2};}};
  var card=document.querySelector('.rep-card[onclick*="openReport(\'margin\')"]');
  if(card&&!document.querySelector('.rep-card[onclick*="feemargin"]'))card.insertAdjacentElement('afterend',el('<div class="rep-card" onclick="openReport(\'feemargin\')"><div class="rep-ico" style="background:var(--gold-lt,#FFF8EC)"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M9 15h6M12 12v6"/></svg></div><div><div style="font-size:13.5px;font-weight:700;color:var(--ink)">Fee Type Margin</div><div style="font-size:11.5px;color:var(--slate);margin-top:2px">Document fee &amp; other fees: charged, paid to university, margin</div></div></div>'));
}
})();

/* ------------------------------------------------------------------ where money goes: Pay University + clearer student ledger */
(function(){
'use strict';
var $=function(id){return document.getElementById(id);};
function el(html){var t=document.createElement('div');t.innerHTML=html.trim();return t.firstChild;}
function canPayUni(){return typeof canManageAccounts==='function'&&canManageAccounts();}

// 1. "Pay University" in the sidebar, right under Receive Fee: opens the payment to university (one or many students at once)
window.fmPayUniversity=async function(btn,univ){
  if(!canPayUni()){toast('You do not have permission to record university payments','er');return;}
  if(btn&&typeof nav==='function'){nav('accounts',btn);if(typeof acctTab==='function')acctTab('upay');}
  await openUniBulkPay();
  if(univ&&$('pp-uni')){var o=[].find.call($('pp-uni').options,function(x){return x.value===univ;});if(o){$('pp-uni').value=univ;await ppUniChange();}}
};
function addNav(){
  var rf=document.querySelector('.nv[onclick*="nav(\'feereceive\'"]');if(!rf||$('nv-payuni'))return;
  var b=el('<button class="nv" id="nv-payuni" onclick="fmPayUniversity(this)" title="Record money you pay to a university, for one or many students"><span class="ni"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18M5 21V10M19 21V10M12 3 3 8h18z"/><path d="M9 21v-6h6v6"/></svg></span>Pay University</button>');
  rf.insertAdjacentElement('afterend',b);
}
addNav();
if(typeof applyPermsPhase2==='function'){var _apF=applyPermsPhase2;applyPermsPhase2=function(){var r=_apF.apply(this,arguments);addNav();var b=$('nv-payuni');if(b)b.style.display=canPayUni()?'':'none';return r;};}

// 2. Student detail: "Pay University" next to the University Payments heading
if(typeof showStudentDetail==='function'){var _ssdP=showStudentDetail;showStudentDetail=async function(id){var r=await _ssdP.apply(this,arguments);
  try{var body=$('student-detail-body'),s=(typeof _detailStudent!=='undefined'&&_detailStudent)||{};
    var add=body&&[].find.call(body.querySelectorAll('button'),function(b){return /addDetailUniversityPay/.test(b.getAttribute('onclick')||'');});
    if(add&&!$('fm-payuni-btn')&&canPayUni())add.insertAdjacentElement('beforebegin',el('<button class="btn btn-g btn-sm" id="fm-payuni-btn" style="margin-right:6px" onclick="closeM(\'m-student-detail\');fmPayUniversity(null,'+JSON.stringify(String(s.university||'')).replace(/"/g,'&quot;')+')">Pay University</button>'));
  }catch(e){}return r;};}

// 3. Student Fee Ledger: say what an entry is and where it is saved
function ledgerHelp(){
  var lt=$('m-ledger');if(lt&&!$('fm-ledger-help')){var btn=[].find.call(lt.querySelectorAll('button'),function(b){return /addLedgerPayment/.test(b.getAttribute('onclick')||'');});
    if(btn){btn.innerHTML='+ Add Payment Received';btn.title='Money received from this student';
      btn.parentNode.insertBefore(el('<div class="cm" id="fm-ledger-help" style="flex:1;line-height:1.5">This ledger lists the money <b>received from this student</b>. Each entry is saved in the student\u2019s <b>Student Payments</b>, Fee Management (Paid / Balance) and the <b>Day Book</b>, with a receipt no. Money you pay to the university is not here: use <b>Pay University</b>.</div>'),btn);
      var sp=btn.parentNode.querySelector('span[style*="flex:1"]');if(sp)sp.remove();}}
  var lp=$('m-ledger-pay');if(lp&&!$('fm-lp-help')){var fg=lp.querySelector('.form-grid');if(fg)fg.insertAdjacentElement('beforebegin',el('<div class="cm" id="fm-lp-help" style="padding:12px 18px 0;line-height:1.5">Records money <b>received from the student</b> (same as Receive Fee). Choose mode <b>Direct to University Account</b> when the student paid the university himself: the university payable of this student is then marked paid too.</div>'));}
}
ledgerHelp();
if(typeof addLedgerPayment==='function'){var _alp=addLedgerPayment;addLedgerPayment=function(){var r=_alp.apply(this,arguments);ledgerHelp();var t=$('ledger-pay-title');if(t)t.textContent='Add Payment Received from Student';return r;};}

// 4. A ledger entry made "Direct to University Account" also pays the university side (as Receive Fee already does)
var _apiL=api;api=async function(method,path,body){
  if(method==='POST'&&/^\/students\/\d+\/payments$/.test(path)&&body&&typeof body==='object'&&$('m-ledger-pay')&&$('m-ledger-pay').classList.contains('open')&&/direct/i.test(body.pay_mode||''))body.direct_to_university=true;
  var r=await _apiL.apply(this,arguments);
  if(method==='POST'&&/^\/students\/\d+\/payments$/.test(path)&&r&&r.receipt_no&&$('m-ledger-pay')&&$('m-ledger-pay').classList.contains('open'))setTimeout(function(){toast('Saved as receipt '+r.receipt_no+' in Student Payments and the Day Book','ok');},300);
  return r;
};
})();
