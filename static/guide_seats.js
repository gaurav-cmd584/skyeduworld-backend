/* guide_seats.js - Ph.D guide and co-guide seats.
   * Student form: Co-Guide and Viva-Voce Date (Ph.D only)
   * Guides page: seats in use / limit / free for guide and co-guide roles, warnings when a guide is over the limit,
     seats freed by the viva-voce
   * Guide window: a full guide is a warning, not a block
   * Any save that pushes a guide over the limit shows the warning sent by the server (seat_warnings)
   Backend: app.py (serialize_guide, assign_student_to_guide) and phd_notices.py (sync-students). */
(function(){
'use strict';
var $=function(id){return document.getElementById(id);};
function el(html){var t=document.createElement('div');t.innerHTML=html.trim();return t.firstChild;}
function E(x){return escH(x==null?'':String(x));}
function dmy(iso){var m=/^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso||''));return m?m[3]+'-'+m[2]+'-'+m[1]:'';}
function today(){var d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');}
var FREE_ST=['dropped','cancelled','canceled','refund'];
function holdsSeat(s){if(!s)return false;if(s.viva_date&&String(s.viva_date).slice(0,10)<=today())return false;return FREE_ST.indexOf(String(s.status||'').trim().toLowerCase())===-1;}

document.head.appendChild(el('<style>'+
'.gs-bar{height:6px;border-radius:99px;background:#E2E8F0;overflow:hidden;margin-top:4px;width:120px}.gs-bar i{display:block;height:100%;background:var(--sky)}.gs-bar.full i{background:#F59E0B}.gs-bar.over i{background:#DC2626}'+
'.gs-over{color:#B91C1C;font-weight:700;font-size:11px}.gs-warn{color:#B45309;font-weight:700;font-size:11px}.gs-free{color:#047857;font-size:11px;font-weight:600}'+
'tr.gs-row-over td{background:#FFF1F2}.gs-st{display:block;font-size:12px;line-height:1.5}.gs-st.done{color:var(--slate);text-decoration:line-through}.gs-st small{color:var(--slate);text-decoration:none}'+
'.gs-filters{display:flex;gap:8px;flex-wrap:wrap;padding:10px 14px;border-bottom:1px solid var(--bd)}.gs-filters .fs{width:auto;padding:6px 9px;font-size:12px}'+
'.gs-stat{cursor:pointer}.gs-stat.on{outline:2px solid var(--sky)}'+
'</style>'));

/* ------------------------------------------------------------------ server warnings (over the limit) */
var _apiG=api;api=async function(method,path,body){
  if(body&&typeof body==='object'&&((method==='POST'&&path==='/students')||(method==='PUT'&&/^\/students\/\d+$/.test(path)))&&$('f-coguide')){
    var phd=isPhdCourse({course:body.course||v('f-course')});
    body.co_guide_id=phd?v('f-coguide'):'';body.viva_date=phd?v('f-viva'):'';
    if(phd&&body.co_guide_id&&String(body.co_guide_id)===String(body.guide_id||'')){toast('Guide and co-guide cannot be the same person','er');return null;}
  }
  var r=await _apiG.apply(this,arguments);
  if(r&&r.seat_warnings&&r.seat_warnings.length)setTimeout(function(){toast('⚠ '+r.seat_warnings.join(' • '),'er');},400);
  return r;
};

/* ------------------------------------------------------------------ student form: co-guide + viva date */
function formFields(){
  if($('f-coguide'))return;var gsel=$('f-guide');if(!gsel)return;var fg=gsel.closest('.fg');
  fg.insertAdjacentHTML('afterend','<div class="fg" id="fg-coguide"><label class="fl">Co-Guide <span class="tip" data-tip="Optional. A co-guide also uses one co-guide seat until the viva-voce.">i</span></label><select class="fs" id="f-coguide"><option value="">No co-guide</option></select></div>'+
    '<div class="fg" id="fg-viva"><label class="fl">Viva-Voce Date <span class="tip" data-tip="From this date the guide and co-guide seats of this student are free again.">i</span></label><input class="fi" type="date" id="f-viva"></div>');
}
window.gsLabel=function(g){
  var cap=Number(g.capacity||0),used=Number(g.active!=null?g.active:g.assigned_students||0);
  return (g.name||'')+' - '+(g.subject||g.designation||'')+' ('+(cap?used+'/'+cap+(used>=cap?' FULL':''):used+' / limit not set')+')';
};
guideLabel=function(g){return gsLabel(g);};
function fillCoGuide(){
  var c=$('f-coguide');if(!c)return;var cur=c.value,univ=v('f-univ');
  var rows=(allGuides||[]).filter(function(g){return !univ||g.university===univ;});
  c.innerHTML='<option value="">No co-guide</option>'+rows.map(function(g){var cap=Number(g.capacity||0),u=Number(g.co_active||0);
    return '<option value="'+g.id+'">'+E((g.name||'')+' - '+(g.subject||g.designation||'')+' (co-guide '+(cap?u+'/'+cap+(u>=cap?' FULL':''):u)+')')+'</option>';}).join('');
  c.value=cur;
}
var _pgs=populateGuideSelect;populateGuideSelect=function(){var r=_pgs.apply(this,arguments);formFields();fillCoGuide();return r;};
function phdRules(){formFields();var phd=isPhdCourse({course:v('f-course')});['fg-coguide','fg-viva'].forEach(function(id){if($(id))$(id).style.display=phd?'':'none';});}
(function(){var c=$('f-course');if(c)c.addEventListener('change',phdRules);})();
var _esG=editStudent;editStudent=async function(id){var r=await _esG.apply(this,arguments);formFields();fillCoGuide();
  var s=await api('GET','/students/'+id)||{};if($('f-coguide'))$('f-coguide').value=s.co_guide?s.co_guide.id:'';if($('f-viva'))$('f-viva').value=s.viva_date?String(s.viva_date).slice(0,10):'';phdRules();return r;};
var _rfG=resetForm;resetForm=function(){var r=_rfG.apply(this,arguments);formFields();if($('f-coguide'))$('f-coguide').value='';if($('f-viva'))$('f-viva').value='';phdRules();return r;};
formFields();phdRules();

/* ------------------------------------------------------------------ guide window: warn, do not block */
function activeSelected(){return guideSelectedStudentIds.map(function(id){return (allStudents||[]).find(function(s){return String(s.id)===String(id);});}).filter(holdsSeat).length;}
updateGuideCapacityNote=function(){
  var cap=guideCap(v('guide-desig')),act=activeSelected(),done=guideSelectedStudentIds.length-act,e=$('guide-assigned');
  if(e)e.value=(cap?act+' / '+cap+(act>cap?'  (over by '+(act-cap)+')':''):act+' (limit not set)')+(done?'  · '+done+' seat(s) free after viva':'');
  if(e)e.style.color=cap&&act>cap?'#B91C1C':'';
};
addGuideStudent=function(){
  var p=$('guide-student-picker'),sid=parseInt(p&&p.value||'0',10);if(!sid){toast('Select a student','er');return;}
  var st=(allStudents||[]).find(function(s){return String(s.id)===String(sid);});if(!guideStudentMatches(st)){toast('Only Ph.D students of the guide’s subject can be added','er');return;}
  var cap=guideCap(v('guide-desig')),act=activeSelected();
  if(cap&&holdsSeat(st)&&act>=cap&&!confirm('All '+cap+' seats of a '+v('guide-desig')+' are in use.\nAdd '+st.name+' anyway? The guide will be shown as over the limit.'))return;
  if(!guideSelectedStudentIds.includes(sid))guideSelectedStudentIds.push(sid);
  populateGuideStudentOptions();
};
renderGuideStudentTable=function(){
  var tb=$('guide-student-table');if(!tb)return;
  var rows=guideSelectedStudentIds.map(function(id){return (allStudents||[]).find(function(s){return String(s.id)===String(id);});}).filter(Boolean);
  tb.innerHTML=rows.map(function(s){var code=s.student_code||('STU'+String(s.id).padStart(6,'0')),free=!holdsSeat(s);
    return '<tr'+(free?' style="opacity:.6"':'')+'><td><b>'+E(s.name)+'</b><div class="cm">'+E(code)+(free?' · <span class="gs-free">seat free'+(s.viva_date?' (viva '+dmy(s.viva_date)+')':'')+'</span>':'')+'</div></td><td>'+E(s.course||'')+'</td><td>'+E(s.subject||'')+'</td><td><button type="button" class="btn btn-r btn-sm" onclick="removeGuideStudent('+s.id+')">&#128465;</button></td></tr>';}).join('')||'<tr><td colspan="4" style="text-align:center;padding:12px;color:var(--slate)">No student selected</td></tr>';
  updateGuideCapacityNote();
};
saveGuide=async function(){
  var uid=v('guide-univ'),id=v('guide-id'),name=v('guide-name').trim(),desig=v('guide-desig'),studentIds=selectedGuideStudentIds();
  if(!uid){toast('Select a university','er');return;}if(!name){toast('Guide name is required','er');return;}if(!v('guide-subject')){toast('Select the guide subject','er');return;}
  var cap=guideCap(desig),act=activeSelected();
  if(cap&&act>cap&&!confirm(name+' will have '+act+' students for '+cap+' seats ('+(act-cap)+' over the limit). Save anyway?'))return;
  var body={name:name,designation:desig,student_ids:studentIds,department:v('guide-dept'),subject:v('guide-subject'),mobile:v('guide-mobile'),email:v('guide-email')};
  var r=id?await api('PUT','/guides/'+id,body):await api('POST','/universities/'+uid+'/guides',body);if(!r)return;
  var file=$('guide-file').files[0];if(file&&r.id){var fd=new FormData();fd.append('file',file);await apiUpload('/guides/'+r.id+'/upload',fd);}
  closeM('m-guide');toast(id?'Guide updated':'Guide added','ok');await loadGuides();if(currentUniversityDetail){await openUniversityDetail(uid);}renderUnivGrid();renderGuidePage();populateGuideSelect();
};
(function(){var d=$('guide-desig');if(d&&!d.querySelector('option[value=""]'))d.insertAdjacentHTML('beforeend','<option value="">Not set (limit unknown)</option>');})();
var _ogm=openGuideModal;openGuideModal=function(id,row){var r=_ogm.apply(this,arguments);var g=row||(id?(currentGuides||allGuides||[]).find(function(x){return x.id===id;}):null);
  if(g&&!g.designation&&$('guide-desig'))$('guide-desig').value='';updateGuideCapacityNote();return r;};

/* ------------------------------------------------------------------ guides page */
var GF={k:''};
function buildGuidePage(){
  var view=$('view-guides');if(!view||$('gs-stats'))return;
  var card=view.querySelector('.card');
  view.insertBefore(el('<div class="stats-row" id="gs-stats" style="grid-template-columns:repeat(5,1fr)"></div>'),card);
  var hd=card.querySelector('.card-hd');
  hd.insertAdjacentElement('afterend',el('<div class="gs-filters"><select class="fs" id="gs-univ" onchange="renderGuidePage()"><option value="">All universities</option></select>'+
    '<select class="fs" id="gs-show" onchange="GF_k(this.value)"><option value="">All guides</option><option value="over">Over the limit</option><option value="free">With free seats</option><option value="full">Full</option><option value="nodesig">Designation not set</option></select>'+
    '<span class="cm" style="align-self:center">Seat limits: Professor 8 · Associate Professor 6 · Assistant Professor 4 (guide and co-guide counted separately). A seat is free from the viva-voce date.</span></div>'));
  var th=card.querySelector('thead tr');if(th)th.innerHTML='<th>Guide</th><th>University / Subject</th><th>Guide Seats</th><th>Co-Guide Seats</th><th>Students</th><th>Document</th><th>Actions</th>';
}
window.GF_k=function(k){GF.k=k;if($('gs-show'))$('gs-show').value=k;renderGuidePage();};
function seatCell(cap,act,done,over){
  if(!cap)return '<b>'+act+'</b> <span class="cm">in use</span><div class="gs-warn">Designation not set</div>'+(done?'<div class="cm">'+done+' viva done</div>':'');
  var pct=Math.min(100,Math.round(act*100/cap));
  return '<b>'+act+' / '+cap+'</b> <span class="cm">in use</span><div class="gs-bar'+(over?' over':(act>=cap?' full':''))+'"><i style="width:'+pct+'%"></i></div>'+
    (over?'<div class="gs-over">&#9888; '+over+' over the limit</div>':(act>=cap?'<div class="gs-warn">Full</div>':'<div class="gs-free">'+(cap-act)+' free</div>'))+(done?'<div class="cm">'+done+' viva done (seat free)</div>':'');
}
function stLine(s,prefix){var free=!s.holds_seat;var why=s.viva_date&&String(s.viva_date).slice(0,10)<=today()?'viva '+dmy(s.viva_date):(free?String(s.status||''):'');
  return '<span class="gs-st'+(free?' done':'')+'">'+(prefix||'')+'<span class="cp" onclick="showStudentDetail('+s.id+')" style="text-decoration:inherit">'+E(s.name)+'</span>'+(why?' <small>('+E(why)+')</small>':'')+'</span>';}
renderGuidePage=function(){
  buildGuidePage();var tb=$('guide-table');if(!tb)return;
  var us=$('gs-univ');if(us){var cur=us.value,names={};(allGuides||[]).forEach(function(g){if(g.university)names[g.university]=1;});us.innerHTML='<option value="">All universities</option>'+Object.keys(names).sort().map(function(n){return '<option'+(n===cur?' selected':'')+'>'+E(n)+'</option>';}).join('');}
  var qv=(v('guide-search')||'').toLowerCase(),uf=v('gs-univ'),canManage=isSA()||((currentUser&&currentUser.permissions)||{}).can_manage_universities;
  var base=(allGuides||[]).filter(function(g){return !uf||g.university===uf;});
  var st={n:base.length,used:0,cap:0,over:0,nodesig:0,free:0};
  base.forEach(function(g){st.used+=g.active||0;st.cap+=g.capacity||0;if(g.over||g.co_over)st.over++;if(!g.capacity)st.nodesig++;st.free+=g.capacity?(g.available_seats||0):0;});
  var sc=function(k,l,val,sub,col){return '<div class="sc gs-stat'+(GF.k===k&&k?' on':'')+'" onclick="GF_k(\''+(GF.k===k?'':k)+'\')"><div class="sc-lbl">'+l+'</div><div class="sc-val">'+val+'</div><div class="sc-sub">'+sub+'</div><div class="sc-ico '+col+'">'+(k==='over'?'!':k==='nodesig'?'?':'&#127891;')+'</div></div>';};
  $('gs-stats').innerHTML=sc('','Guides',st.n,uf||'all universities','blue')+sc('full','Guide seats in use',st.used+' / '+st.cap,'students before viva','blue')+sc('free','Free guide seats',st.free,'can take new students','green')+
    sc('over','Over the limit',st.over,'guide or co-guide','rose')+sc('nodesig','Designation not set',st.nodesig,'limit unknown','gold');
  var rows=base.filter(function(g){
    if(GF.k==='over'&&!(g.over||g.co_over))return false;if(GF.k==='free'&&!(g.capacity&&g.available_seats>0))return false;if(GF.k==='full'&&!(g.capacity&&g.active>=g.capacity))return false;if(GF.k==='nodesig'&&g.capacity)return false;
    return String((g.name||'')+' '+(g.university||'')+' '+(g.subject||'')+' '+(g.designation||'')+' '+(g.students||[]).concat(g.co_students||[]).map(function(s){return s.name;}).join(' ')).toLowerCase().indexOf(qv)!==-1;});
  tb.innerHTML=rows.map(function(g){
    var studs=(g.students||[]).map(function(s){return stLine(s);}).join('')+(g.co_students||[]).map(function(s){return stLine(s,'<span class="tag tsl" style="font-size:9.5px;padding:0 5px;margin-right:4px">Co</span>');}).join('')||'<span class="cm">No student</span>';
    var doc=g.file_url?'<a class="tag tg" target="_blank" href="'+g.file_url+'">Open</a>':(g.file_name?'<span class="tag tsl">Admin only</span>':'<span class="cm">No file</span>');
    var acts=canManage?'<button class="btn btn-g btn-sm" onclick="openGuideRegistration('+g.id+')">Edit</button> <button class="btn btn-r btn-sm" onclick="deleteGuide('+g.id+')">&#128465;</button>':'';
    return '<tr'+((g.over||g.co_over)?' class="gs-row-over"':'')+'><td><b>'+E(g.name)+'</b><div class="cm">'+E(g.designation||'Designation not set')+(g.mobile?' · '+E(g.mobile):'')+'</div></td>'+
      '<td>'+E(g.university)+'<div class="cm">'+E(g.subject||'')+'</div></td><td>'+seatCell(g.capacity,g.active||0,g.completed||0,g.over||0)+'</td>'+
      '<td>'+((g.co_students||[]).length?seatCell(g.capacity,g.co_active||0,g.co_completed||0,g.co_over||0):'<span class="cm">—</span>')+'</td>'+
      '<td style="min-width:170px">'+studs+'</td><td>'+doc+'</td><td style="white-space:nowrap">'+acts+'</td></tr>';}).join('')||'<tr><td colspan="7" style="text-align:center;padding:22px;color:var(--slate)">No guide matches</td></tr>';
};
})();
