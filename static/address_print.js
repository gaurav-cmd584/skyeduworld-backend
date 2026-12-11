/* address_print.js - postal address of Mediators / Providers (party form) and A4 address slips for document envelopes,
   from the Students page, the Document Register and the Mediators & Providers (Khata) page. Backend: address_print.py */
(function(){
'use strict';
var $=function(id){return document.getElementById(id);};
function el(html){var t=document.createElement('div');t.innerHTML=html.trim();return t.firstChild;}
function E(x){return escH(x==null?'':String(x));}

document.head.appendChild(el('<style>'+
'.ap-body{padding:16px 18px;max-height:72vh;overflow:auto}.ap-tbl{width:100%;border-collapse:collapse;font-size:12.5px}.ap-tbl td,.ap-tbl th{border-bottom:1px solid var(--bd);padding:8px 6px;vertical-align:top;text-align:left}'+
'.ap-tbl tr.miss td{background:#FFFBEB}.ap-tbl textarea{min-height:62px;font-size:12px}.ap-tbl .fi{font-size:12px;padding:5px 8px}.ap-role{font-size:10.5px;color:var(--slate)}'+
'.ap-opts{display:grid;grid-template-columns:1fr 1fr;gap:10px 14px;margin-top:14px}.ap-opts .full{grid-column:1/-1}.ap-alert{padding:9px 12px;border-radius:9px;font-size:12px;margin-bottom:10px}'+
'.ap-alert.w{background:#FFFBEB;border:1px solid #FDE68A;color:#92400E}.ap-alert.i{background:#EFF6FF;border:1px solid #BFDBFE;color:#1E40AF}'+
'@media(max-width:700px){.ap-opts{grid-template-columns:1fr}.ap-tbl td{display:block;border:0;padding:4px 6px}.ap-tbl tr{display:block;border-bottom:1px solid var(--bd);padding:6px 0}.ap-tbl thead{display:none}}'+
'</style>'));

/* ------------------------------------------------------------------ party form: address + contact person */
function partyFields(){
  if($('pf-address'))return;var em=$('pf-email');if(!em)return;var fg=em.closest('.fg');
  fg.insertAdjacentHTML('afterend','<div class="fg"><label class="fl">Contact Person <span class="tip" data-tip="Printed as &quot;Attn:&quot; on the address slip when it is different from the party name.">i</span></label><input class="fi" id="pf-contact" maxlength="120"></div>'+
    '<div class="fg full"><label class="fl">Postal Address <span class="tip" data-tip="Used to print the address slip for the envelope when you send student documents. Write it the way it should appear on the envelope, line by line, with the PIN code.">i</span></label><textarea class="ft" id="pf-address" rows="3" maxlength="600" placeholder="House / office, street&#10;City, District&#10;State - PIN"></textarea></div>');
}
if(typeof openPartyForm==='function'){
  var _opf=openPartyForm;openPartyForm=function(id){partyFields();var r=_opf.apply(this,arguments);
    var p=id?(_parties||[]).find(function(x){return x.id===id;}):null;$('pf-address').value=(p&&p.address)||'';$('pf-contact').value=(p&&p.contact_person)||'';return r;};
}
var _apiA=api;api=async function(method,path,body){
  if(body&&typeof body==='object'&&$('pf-address')&&$('m-party')&&$('m-party').classList.contains('open')&&((method==='POST'&&path==='/parties')||(method==='PUT'&&/^\/parties\/\d+$/.test(path)))){
    body.address=$('pf-address').value;body.contact_person=$('pf-contact').value;}
  return _apiA.apply(this,arguments);};

/* ------------------------------------------------------------------ buttons on the existing pages */
function addButtons(){
  var bd=$('bulk-del-btn');
  if(bd&&!$('ap-st-btn'))bd.insertAdjacentElement('beforebegin',el('<button class="btn btn-g btn-sm" id="ap-st-btn" style="display:none" onclick="apFromStudents()">&#9993; Print address</button>'));
  var ds=$('dr-bulk-sent');
  if(ds&&!$('ap-dr-btn'))ds.insertAdjacentElement('beforebegin',el('<button class="btn btn-g btn-sm" id="ap-dr-btn" style="display:none" onclick="apFromDocs()">&#9993; Print address</button>'));
  var ka=$('kh-add');
  if(ka&&!$('ap-kh-btn'))ka.insertAdjacentElement('beforebegin',el('<button class="btn btn-g btn-sm" id="ap-kh-btn" onclick="apFromParties()">&#9993; Print addresses</button>'));
}
addButtons();
if(typeof updateStudentSelectionUI==='function'){var _uss=updateStudentSelectionUI;updateStudentSelectionUI=function(){var r=_uss.apply(this,arguments);addButtons();var b=$('ap-st-btn');if(b){var n=selectedStudentIds.size;b.style.display=n?'':'none';b.textContent='✉ Print address ('+n+')';}return r;};}
if(typeof drSelUI==='function'){var _dsu=drSelUI;drSelUI=function(){var r=_dsu.apply(this,arguments);addButtons();var b=$('ap-dr-btn');if(b){var n=_drSel.size;b.style.display=n?'':'none';b.textContent='✉ Print address ('+n+')';}return r;};}

window.apFromStudents=function(){var ids=Array.from(selectedStudentIds||[]);if(!ids.length){toast('Select students first','er');return;}apOpen('students',ids,'provider');};
window.apFromDocs=function(){var ids=Array.from(_drSel||[]);if(!ids.length){toast('Select documents first','er');return;}apOpen('docs',ids,'auto');};
window.apFromParties=async function(){var list=(await api('GET','/parties?light=1')||[]).filter(function(p){return p.kind===(window._khKind||'Mediator')&&p.is_active!==false;});
  if(!list.length){toast('No '+(_khKind==='Provider'?'providers':'mediators')+' yet','er');return;}apOpen('parties',list.map(function(p){return p.id;}),null);};

/* ------------------------------------------------------------------ the print window */
var AP={src:null,ids:[],rows:[],set:null};
var TO_OPTS={students:[['provider','Admission Provider of the student'],['mediator','University Mediator of the student'],['student','The student']],
  docs:[['auto','Automatic: Student → University docs to the Mediator, University → Student docs to the Provider'],['provider','Admission Provider'],['mediator','University Mediator'],['student','The student']]};
window.apOpen=async function(src,ids,to){
  AP={src:src,ids:ids,rows:[],set:await api('GET','/address-print/settings')||{}};
  var s=AP.set;
  var body=(TO_OPTS[src]?'<div class="fg" style="margin-bottom:12px"><label class="fl">Send the envelope to</label><select class="fs" id="ap-to" onchange="apLoad()">'+TO_OPTS[src].map(function(o){return '<option value="'+o[0]+'"'+(o[0]===to?' selected':'')+'>'+E(o[1])+'</option>';}).join('')+'</select></div>':'')+
    '<div id="ap-list"><div class="cm">Loading…</div></div>'+
    '<div class="ap-opts"><div class="fg"><label class="fl">Addresses per A4 page</label><select class="fs" id="ap-lay">'+(s.layouts||[]).map(function(l){return '<option value="'+l.key+'"'+(l.key===s.layout?' selected':'')+'>'+E(l.label)+'</option>';}).join('')+'</select></div>'+
    '<div class="fg"><label class="fl">&nbsp;</label><label class="chk" style="margin:0"><input type="checkbox" id="ap-ph"'+(s.show_phone!==false?' checked':'')+'> Print the mobile number</label></div>'+
    '<div class="fg full"><label class="chk" style="margin:0 0 4px"><input type="checkbox" id="ap-snd"'+(s.show_sender!==false?' checked':'')+'> Print the sender ("From") below the address</label><textarea class="ft" id="ap-sender" rows="3" maxlength="600" placeholder="Your office name&#10;Address&#10;Phone">'+E(s.sender||'')+'</textarea></div></div>';
  var m=$('m-ap');if(m)m.remove();
  m=el('<div class="modal-bg" id="m-ap"><div class="modal" style="max-width:860px"><div class="modal-hd"><div class="modal-title">Print Address for Envelope</div><button class="mcls" onclick="closeM(\'m-ap\')">&#10005;</button></div><div class="ap-body">'+body+'</div><div class="form-footer"><span class="cm" id="ap-count"></span><button class="btn btn-p" onclick="apPrint()">Open for printing</button></div></div></div>');
  document.body.appendChild(m);m.addEventListener('click',function(e){if(e.target===m)closeM('m-ap');});openM('m-ap');
  apLoad();
};
function defaultNote(r){
  if(!r.items||!r.items.length)return '';
  if(AP.src==='docs')return ('Documents: '+r.items.join('; ')).slice(0,300);
  return ('Documents of: '+r.items.join(', ')).slice(0,300);
}
window.apLoad=async function(){
  var res=await api('POST','/address-print/recipients',{source:AP.src,ids:AP.ids,to:$('ap-to')?$('ap-to').value:null});
  if(!res||res.error){$('ap-list').innerHTML='<div class="ap-alert w">'+E((res&&res.error)||'Could not load')+'</div>';return;}
  AP.rows=res.recipients;var miss=AP.rows.filter(function(r){return !r.address.trim();}).length;
  var h=(res.problems||[]).length?'<div class="ap-alert w">'+res.problems.map(E).join('<br>')+'</div>':'';
  h+='<div class="ap-alert i">'+AP.rows.length+' address(es)'+(AP.src!=='parties'?', one per person (students / documents of the same person go in one envelope)':'')+'.'+(miss?' <b>'+miss+' without an address</b>: type it here and press Save, it is kept for next time.':'')+'</div>';
  h+=AP.rows.length?'<table class="ap-tbl"><thead><tr><th style="width:26px"><input type="checkbox" id="ap-all" onchange="apAll(this.checked)"></th><th style="width:32%">To</th><th>Postal address</th><th style="width:26%">Line on the slip (optional)</th></tr></thead><tbody>'+AP.rows.map(function(r,i){
    var has=!!r.address.trim();
    return '<tr id="ap-r'+i+'" class="'+(has?'':'miss')+'"><td><input type="checkbox" class="ap-ck" data-i="'+i+'"'+(has?' checked':'')+' onchange="apCount()"></td>'+
      '<td><b>'+E(r.name)+'</b><div class="ap-role">'+E(r.role)+(r.phone?' · '+E(r.phone):'')+'</div>'+(r.type==='party'?'<input class="fi" id="ap-cp'+i+'" placeholder="Contact person (optional)" value="'+E(r.contact_person)+'" style="margin-top:6px"'+(r.can_edit?' oninput="apDirty('+i+')"':' disabled')+'>':'')+'</td>'+
      '<td><textarea class="ft" id="ap-ad'+i+'" placeholder="Address not saved yet"'+(r.can_edit?' oninput="apDirty('+i+')"':' disabled')+'>'+E(r.address)+'</textarea><button class="btn btn-p btn-sm" id="ap-sv'+i+'" style="display:none;margin-top:4px" onclick="apSave('+i+')">Save address</button></td>'+
      '<td><textarea class="ft" id="ap-nt'+i+'" maxlength="300">'+E(defaultNote(r))+'</textarea></td></tr>';}).join('')+'</tbody></table>':'<div class="cm">Nobody to print for.</div>';
  $('ap-list').innerHTML=h;apCount();
};
window.apAll=function(on){document.querySelectorAll('.ap-ck').forEach(function(c){c.checked=on;});apCount();};
function apCount(){var n=document.querySelectorAll('.ap-ck:checked').length;var c=$('ap-count');if(c)c.textContent=n+' address(es) selected';var a=$('ap-all');if(a){var all=document.querySelectorAll('.ap-ck');a.checked=all.length&&n===all.length;}}
window.apCount=apCount;
window.apDirty=function(i){$('ap-sv'+i).style.display='';};
window.apSave=async function(i){
  var r=AP.rows[i],body={type:r.type,id:r.id,address:$('ap-ad'+i).value};if(r.type==='party')body.contact_person=$('ap-cp'+i).value;
  var x=await api('PUT','/address-print/address',body);if(x&&x.success){r.address=body.address;if(r.type==='party')r.contact_person=body.contact_person;
    $('ap-sv'+i).style.display='none';$('ap-r'+i).classList.toggle('miss',!r.address.trim());var ck=document.querySelector('.ap-ck[data-i="'+i+'"]');if(ck&&r.address.trim())ck.checked=true;apCount();toast('Address saved','ok');
    if(r.type==='party'&&typeof partiesList==='function')partiesList(true);}
};
window.apPrint=async function(){
  var unsaved=AP.rows.filter(function(r,i){var b=$('ap-sv'+i);return b&&b.style.display!=='none';});
  if(unsaved.length&&!confirm(unsaved.length+' address change(s) are not saved. Print without them?'))return;
  var picks=[].filter.call(document.querySelectorAll('.ap-ck'),function(c){return c.checked;}).map(function(c){var i=+c.dataset.i,r=AP.rows[i];return {type:r.type,id:r.id,note:$('ap-nt'+i).value};});
  if(!picks.length){toast('Tick at least one address','er');return;}
  var opts={layout:v('ap-lay'),show_phone:$('ap-ph').checked,show_sender:$('ap-snd').checked,sender:$('ap-sender').value};
  var w=window.open('','_blank');if(!w){toast('Allow pop-ups for this site to open the addresses','er');return;}
  w.document.write('<p style="font:14px Arial;padding:20px">Preparing addresses…</p>');
  var r=await api('POST','/address-print/render',Object.assign({recipients:picks},opts));
  if(!r||!r.html){w.close();return;}
  w.document.open();w.document.write(r.html);w.document.close();
  api('PUT','/address-print/settings',opts);  // remember the choices for next time
  closeM('m-ap');
};
})();
