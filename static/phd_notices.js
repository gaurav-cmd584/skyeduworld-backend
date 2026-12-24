/* phd_notices.js - "PhD Notices" page: scholar records with every date / ref no. / examiner the university's
   Ph.D letters need, Excel import from the master sheet, completeness check, pattern-based suggestions and
   print-ready notices. Loaded after saas_ui.js. Backend: phd_notices.py (/api/phd-notices). */
(function(){
'use strict';
var $=function(id){return document.getElementById(id);};
function el(html){var t=document.createElement('div');t.innerHTML=html.trim();return t.firstChild;}
function E(x){return escH(x==null?'':String(x));}
function dmy(iso){var m=/^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso||''));return m?m[3]+'-'+m[2]+'-'+m[1]:String(iso||'');}
function isIso(x){return /^\d{4}-\d{2}-\d{2}$/.test(String(x||''));}
function pmodal(id,title,body,footer,width){
  var m=$(id);if(m)m.remove();
  m=el('<div class="modal-bg" id="'+id+'"><div class="modal" style="max-width:'+(width||620)+'px"><div class="modal-hd"><div class="modal-title">'+title+'</div><button class="mcls" onclick="closeM(\''+id+'\')">&#10005;</button></div><div class="pn-body">'+body+'</div>'+(footer?'<div class="form-footer">'+footer+'</div>':'')+'</div></div>');
  document.body.appendChild(m);m.addEventListener('click',function(e){if(e.target===m)closeM(id);});openM(id);return m;
}

document.head.appendChild(el('<style>'+
'.pn-body{padding:16px 18px;max-height:74vh;overflow:auto}'+
'.pn-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--bd)}.pn-bar .fi,.pn-bar .fs{width:auto;padding:6px 9px;font-size:12px}#pn-vr .fi{width:140px}'+
'.pn-bulk{display:none;gap:8px;align-items:center;padding:8px 14px;background:#EFF6FF;border-bottom:1px solid #BFDBFE;font-size:12.5px;flex-wrap:wrap}.pn-bulk.on{display:flex}'+
'.pn-stat{cursor:pointer}.pn-stat.on{outline:2px solid var(--sky)}'+
'.pn-miss{display:inline-block;padding:2px 8px;border-radius:99px;font-size:10.5px;font-weight:700;cursor:pointer}.pn-miss.ok{background:#ECFDF5;color:#065F46}.pn-miss.no{background:#FFF1F4;color:#9F1239}'+
'.pn-warn{color:#B45309;font-weight:700;cursor:help;margin-left:4px}'+
'.pn-sec{border:1px solid var(--bd);border-radius:10px;margin-bottom:12px;overflow:hidden}.pn-sec>h4{margin:0;padding:9px 14px;background:var(--slate-lt,#F8FAFC);font-size:12.5px;border-bottom:1px solid var(--bd);display:flex;justify-content:space-between}'+
'.pn-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px 14px;padding:12px 14px}.pn-grid .full{grid-column:1/-1}'+
'.pn-f label{display:block;font-size:11px;font-weight:600;color:var(--ink2);margin-bottom:3px}.pn-f.need .fi,.pn-f.need .ft{border-color:#F59E0B;background:#FFFBEB}'+
'.pn-sg{display:inline-flex;gap:6px;align-items:center;margin-top:4px;font-size:11px;padding:3px 8px;border-radius:7px;cursor:pointer;border:1px dashed}'+
'.pn-sg.rule{background:#ECFDF5;color:#065F46;border-color:#6EE7B7}.pn-sg.estimate{background:#FFFBEB;color:#92400E;border-color:#FCD34D}'+
'.pn-alert{padding:9px 12px;border-radius:9px;font-size:12px;margin-bottom:10px}.pn-alert.w{background:#FFFBEB;border:1px solid #FDE68A;color:#92400E}.pn-alert.i{background:#EFF6FF;border:1px solid #BFDBFE;color:#1E40AF}.pn-alert.r{background:#FFF1F2;border:1px solid #FECDD3;color:#9F1239}'+
'.pn-nl{display:grid;grid-template-columns:1fr 1fr;gap:4px 16px}.pn-nl label{display:flex;gap:7px;align-items:flex-start;font-size:12.5px;padding:4px 0;cursor:pointer}.pn-nl small{color:#B45309;display:block}'+
'.pn-chips{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 10px}.pn-chip{font-size:11.5px;padding:3px 10px;border-radius:99px;background:var(--slate-lt,#F1F5F9);border:1px solid var(--bd);cursor:pointer}'+
'.pn-tbl{width:100%;border-collapse:collapse;font-size:12px}.pn-tbl td,.pn-tbl th{border-bottom:1px solid var(--bd);padding:6px 8px;text-align:left;vertical-align:top}'+
'.pn-img{max-width:100%;max-height:70px;border:1px solid var(--bd);border-radius:6px;display:block;margin-top:6px;background:#fff}'+
'@media(max-width:700px){.pn-grid,.pn-nl{grid-template-columns:1fr}#pn-stats{grid-template-columns:1fr 1fr!important;gap:8px}#pn-stats .sc{padding:11px}#pn-stats .sc-sub,#pn-stats .sc-ico{display:none}.pn-bar .fi,.pn-bar .fs{flex:1 1 140px}}'+
'</style>'));

var META=null,REC=[],SEL=new Set(),UNIVS=[],FILT={};
var F={};  // field key -> meta

function canEdit(){return META&&META.can_edit;}
async function loadMeta(){if(META)return META;META=await api('GET','/phd-notices/meta');if(META)META.fields.forEach(function(f){F[f.key]=f;});return META;}

/* ------------------------------------------------------------------ page */
function build(){
  if($('view-phdnotices'))return;
  var anchor=$('view-phdtopics')||$('view-phdext');if(!anchor)return;
  anchor.parentNode.insertBefore(el('<div class="view" id="view-phdnotices">'+
    '<div class="stats-row" id="pn-stats" style="grid-template-columns:repeat(5,1fr)"></div>'+
    '<div class="card"><div class="card-hd"><div><div class="card-title">Ph.D Notices <span class="tip" data-tip="Every date, ref no. and examiner needed for the Ph.D letters, from the pre-submission notice to the viva-voce. Import your master Excel, fill the gaps, then print the notices on the letterhead.">i</span></div><div class="card-sub" id="pn-sub">Pre-submission, thesis evaluation and viva-voce letters</div></div>'+
    '<div class="card-acts"><button class="btn btn-g btn-sm" onclick="pnPattern()">How dates are suggested</button><button class="btn btn-g btn-sm" onclick="pnLetters()" title="Registration &amp; topic approval letter and your own letter formats">Letter formats</button><button class="btn btn-g btn-sm" id="pn-b-set" onclick="pnSettings()">Settings</button><button class="btn btn-g btn-sm" onclick="pnExport()">Excel</button><button class="btn btn-g btn-sm" id="pn-b-sync" onclick="pnSync()" title="Copy guide, co-guide, topic, enrollment no. and viva date into the students already in the software">Copy to Students</button><button class="btn btn-g btn-sm pn-ed" onclick="pnImport()">Import Excel</button><button class="btn btn-p btn-sm pn-ed" onclick="pnEdit(0)">+ Add Scholar</button></div></div>'+
    '<div class="pn-bar"><select class="fs" id="pn-u" onchange="pnLoad()"></select><select class="fs" id="pn-batch" onchange="pnRender()"><option value="">All batches</option></select>'+
    '<select class="fs" id="pn-stage" onchange="pnRender()"><option value="">All stages</option></select>'+
    '<input class="fi" id="pn-q" placeholder="Search name, enrollment, subject, guide…" style="width:230px" oninput="pnRender()">'+
    '<select class="fs" id="pn-viva" onchange="pnVivaMode()" title="Filter by viva-voce date"><option value="">Viva date: any</option><option value="has">Viva date filled</option><option value="none">Viva date empty</option>'+
    '<option value="upcoming">Viva upcoming (from today)</option><option value="past">Viva done (before today)</option><option value="month">Viva this month</option><option value="lastmonth">Viva last month</option><option value="range">Viva between dates…</option></select>'+
    '<span id="pn-vr" style="display:none;gap:6px;align-items:center"><input class="fi" type="date" id="pn-v1" onchange="pnRender()" title="From"><span class="cm">to</span><input class="fi" type="date" id="pn-v2" onchange="pnRender()" title="To"></span>'+
    '<select class="fs" id="pn-sort" onchange="pnRender()"><option value="">Sort: name</option><option value="viva_desc">Viva date: newest first</option><option value="viva_asc">Viva date: oldest first</option><option value="miss">Most empty fields first</option></select></div>'+
    '<div class="pn-bulk" id="pn-bulk"><b id="pn-bulk-n"></b><button class="btn btn-p btn-sm" onclick="pnPrint(null,\'reg\')">&#128196; Print letters</button><button class="btn btn-p btn-sm" onclick="pnPrint()">Print notices</button><button class="btn btn-g btn-sm" onclick="pnEnvelope()">&#9993; Print addresses</button><button class="btn btn-g btn-sm pn-ed" onclick="pnFill()">Fill empty fields from pattern</button><button class="btn btn-r btn-sm" id="pn-b-del" onclick="pnBulkDel()">Delete</button><button class="btn btn-g btn-sm" onclick="pnClearSel()">Clear</button></div>'+
    '<div class="tw"><table><thead><tr><th style="width:28px"><input type="checkbox" id="pn-all" onchange="pnAll(this.checked)"></th><th>Scholar</th><th>Subject / Guide</th><th>Batch</th><th>Stage</th><th>Viva Date</th><th>Data</th><th>Printed</th><th></th></tr></thead><tbody id="pn-body"><tr><td colspan="9" style="text-align:center;padding:22px;color:var(--slate)">Loading…</td></tr></tbody></table></div></div>'+
    '</div>'),anchor.nextSibling);
  var b=(typeof navBtn==='function'&&(navBtn('phdtopics')||navBtn('phdext')))||document.querySelector('.nv[onclick*="nav(\'phdext\'"]');
  if(b&&!document.querySelector('.nv[onclick*="nav(\'phdnotices\'"]'))b.insertAdjacentElement('afterend',el('<button class="nv" onclick="nav(\'phdnotices\',this)"><span class="ni"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M8 13h8M8 17h5"/></svg></span>PhD Notices</button>'));
  if(typeof TITLES==='object')TITLES.phdnotices='PhD Notices';
}

window.pnOpen=async function(){
  await loadMeta();if(!META)return;
  document.querySelectorAll('#view-phdnotices .pn-ed').forEach(function(x){x.style.display=canEdit()?'':'none';});
  $('pn-b-set').style.display=META.can_settings?'':'none';$('pn-b-sync').style.display=META.can_sync?'':'none';$('pn-b-del').style.display=META.can_delete?'':'none';
  $('pn-stage').innerHTML='<option value="">All stages</option>'+META.stages.map(function(s){return '<option value="'+s.key+'">'+E(s.label)+'</option>';}).join('');
  UNIVS=await api('GET','/phd-notices/universities')||[];
  var cur=v('pn-u'),withRec=UNIVS.filter(function(u){return u.records;});
  if(!cur||!UNIVS.some(function(u){return u.name===cur;}))cur=(withRec[0]||UNIVS[0]||{}).name||'';
  $('pn-u').innerHTML=UNIVS.length?UNIVS.map(function(u){return '<option'+(u.name===cur?' selected':'')+' value="'+E(u.name)+'">'+E(u.name)+(u.records?' ('+u.records+')':'')+'</option>';}).join(''):'<option value="">No university yet</option>';
  pnLoad();
};
window.pnLoad=async function(){
  var u=v('pn-u');SEL.clear();
  REC=u?(await api('GET','/phd-notices?university='+encodeURIComponent(u))||[]):[];
  var bs={};REC.forEach(function(r){if(r.batch)bs[r.batch]=1;});var cb=v('pn-batch');
  $('pn-batch').innerHTML='<option value="">All batches</option>'+Object.keys(bs).sort().map(function(b){return '<option'+(b===cb?' selected':'')+'>'+E(b)+'</option>';}).join('');
  pnRender();
};
function stageLabel(k){var s=(META.stages||[]).find(function(x){return x.key===k;});return s?s.label:k;}
var STAGE_TAG={none:'tsl',presub:'tg',eval:'ta',viva:'tg',done:'tgr'};
function visible(){
  var qv=(v('pn-q')||'').toLowerCase(),b=v('pn-batch'),st=v('pn-stage'),vm=v('pn-viva'),vr=vivaRange(vm);
  var out=REC.filter(function(r){var d=r.data||{},vd=isIso(d.viva_date)?d.viva_date:'';
    if(b&&r.batch!==b)return false;if(st&&r.stage!==st)return false;
    if(vm==='has'&&!d.viva_date)return false;if(vm==='none'&&d.viva_date)return false;
    if(vr&&(!vd||(vr[0]&&vd<vr[0])||(vr[1]&&vd>vr[1])))return false;
    if(FILT.k==='ready'&&r.missing.length)return false;if(FILT.k==='need'&&!r.missing.length)return false;if(FILT.k==='warn'&&!r.warnings.length)return false;
    if(FILT.k==='viva'&&!d.viva_date)return false;
    return !qv||[d.student_name,d.enrollment_no,d.subject,d.guide_name,d.approved_topic].join(' ').toLowerCase().indexOf(qv)!==-1;});
  var so=v('pn-sort'),vk=function(r){return isIso(r.data.viva_date)?r.data.viva_date:'';};
  if(so==='viva_desc')out.sort(function(a,b){return (vk(b)||'0').localeCompare(vk(a)||'0');});
  else if(so==='viva_asc')out.sort(function(a,b){return (vk(a)||'9').localeCompare(vk(b)||'9');});
  else if(so==='miss')out.sort(function(a,b){return b.missing.length-a.missing.length;});
  return out;
}
function iso(d){return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');}
function vivaRange(m){  // [from, to] ISO strings for the viva filter ('' = open end)
  var t=new Date(),today=iso(t);
  if(m==='upcoming')return [today,''];
  if(m==='past')return ['',iso(new Date(t.getFullYear(),t.getMonth(),t.getDate()-1))];
  if(m==='month')return [iso(new Date(t.getFullYear(),t.getMonth(),1)),iso(new Date(t.getFullYear(),t.getMonth()+1,0))];
  if(m==='lastmonth')return [iso(new Date(t.getFullYear(),t.getMonth()-1,1)),iso(new Date(t.getFullYear(),t.getMonth(),0))];
  if(m==='range')return (v('pn-v1')||v('pn-v2'))?[v('pn-v1'),v('pn-v2')]:null;
  return null;
}
window.pnVivaMode=function(){$('pn-vr').style.display=v('pn-viva')==='range'?'inline-flex':'none';pnRender();};
window.pnStat=function(k){FILT.k=FILT.k===k?'':k;pnRender();};
window.pnRender=function(){
  if(!META)return;
  var rows=visible(),base=REC.filter(function(r){var b=v('pn-batch');return !b||r.batch===b;});
  var n={all:base.length,viva:base.filter(function(r){return r.data.viva_date;}).length,ready:base.filter(function(r){return r.stage!=='none'&&!r.missing.length;}).length,
    need:base.filter(function(r){return r.missing.length;}).length,warn:base.filter(function(r){return r.warnings.length;}).length};
  var sc=function(k,l,val,sub,ico,col){return '<div class="sc pn-stat'+(FILT.k===k?' on':'')+'" onclick="pnStat(\''+k+'\')"><div class="sc-lbl">'+l+'</div><div class="sc-val">'+val+'</div><div class="sc-sub">'+sub+'</div><div class="sc-ico '+col+'">'+ico+'</div></div>';};
  $('pn-stats').innerHTML=sc('','Scholars',n.all,'in this list','&#127891;','blue')+sc('viva','Viva date filled',n.viva,'all notices due','&#128197;','blue')+
    sc('ready','Ready to print',n.ready,'no empty field','&#10003;','green')+sc('need','Data needed',n.need,'fields still empty','!','rose')+sc('warn','Date warnings',n.warn,'dates out of order','&#9888;','gold');
  var vsel=$('pn-viva');var vlab=vsel&&vsel.value?' · '+vsel.options[vsel.selectedIndex].text+(vsel.value==='range'&&(v('pn-v1')||v('pn-v2'))?' '+dmy(v('pn-v1')||'…')+' – '+dmy(v('pn-v2')||'…'):''):'';
  $('pn-sub').textContent=rows.length+' of '+REC.length+' scholars'+vlab+(FILT.k?' · filter: '+({viva:'viva date filled',ready:'ready',need:'data needed',warn:'date warnings'}[FILT.k]):'');
  var total=META.notices.length+(META.letters||[]).length;
  $('pn-body').innerHTML=rows.length?rows.map(function(r){var d=r.data||{},np=Object.keys(r.printed||{}).length;
    var miss=r.stage==='none'?'<span class="cm">—</span>':(r.missing.length?'<span class="pn-miss no" onclick="pnEdit('+r.id+')" title="'+E(r.missing.map(function(k){return F[k]?F[k].label:k;}).join(', '))+'">'+r.missing.length+' empty</span>':'<span class="pn-miss ok">Ready</span>');
    if(r.warnings.length)miss+='<span class="pn-warn" title="'+E(r.warnings.join('\n'))+'">&#9888; '+r.warnings.length+'</span>';
    return '<tr><td><input type="checkbox" '+(SEL.has(r.id)?'checked ':'')+'onchange="pnSel('+r.id+',this.checked)"></td>'+
      '<td><b style="cursor:pointer" onclick="pnEdit('+r.id+')">'+E(d.student_name)+'</b><div class="cm">'+E(d.enrollment_no||'No enrollment no.')+(r.student_id?' · <span title="Linked to the student record">&#128279;</span>':'')+'</div></td>'+
      '<td>'+E(d.subject||'—')+'<div class="cm">'+E(d.guide_name||'')+'</div></td><td style="white-space:nowrap">'+E(r.batch||'—')+'</td>'+
      '<td><span class="tag '+(STAGE_TAG[r.stage]||'tsl')+'">'+E(stageLabel(r.stage))+'</span></td><td style="white-space:nowrap">'+(d.viva_date?E(dmy(d.viva_date)):'—')+'</td><td style="white-space:nowrap">'+miss+'</td>'+
      '<td class="cm">'+(np?np+'/'+total:'—')+'</td>'+
      '<td style="white-space:nowrap"><button class="btn btn-g btn-sm" onclick="pnEdit('+r.id+')">'+(canEdit()?'Edit':'View')+'</button> <button class="btn btn-g btn-sm" onclick="pnPrint(['+r.id+'],\'reg\')" title="Registration &amp; topic approval, admission letter, course work certificate…">Letters</button> <button class="btn btn-p btn-sm" onclick="pnPrint(['+r.id+'])">Print</button></td></tr>';}).join('')
    :'<tr><td colspan="9" style="text-align:center;padding:26px;color:var(--slate)">'+(REC.length?'No scholar matches the filters':'No scholars yet. Use <b>Import Excel</b> to bring in your master sheet, or <b>+ Add Scholar</b>.')+'</td></tr>';
  syncBulk();
};
window.pnSel=function(id,on){if(on)SEL.add(id);else SEL.delete(id);syncBulk();};
window.pnAll=function(on){visible().forEach(function(r){if(on)SEL.add(r.id);else SEL.delete(r.id);});pnRender();};
window.pnClearSel=function(){SEL.clear();pnRender();};
function syncBulk(){$('pn-bulk').classList.toggle('on',SEL.size>0);$('pn-bulk-n').textContent=SEL.size+' selected';var a=$('pn-all');if(a){var vis=visible();a.checked=vis.length>0&&vis.every(function(r){return SEL.has(r.id);});}}

/* ------------------------------------------------------------------ edit / add */
var _edit=null,_sugg={};
function fieldHtml(f,val,need){
  var id='pnf-'+f.key,ro=canEdit()?'':' disabled',inp;
  if(f.type==='long')inp='<textarea class="ft" id="'+id+'" rows="'+(/address|panel_examiner|members/.test(f.key)?3:2)+'"'+ro+'>'+E(val)+'</textarea>';
  else if(f.type==='date'&&(!val||isIso(val)))inp='<input class="fi" type="date" id="'+id+'" value="'+E(val)+'"'+ro+'>';
  else inp='<input class="fi" id="'+id+'" value="'+E(val)+'"'+ro+(f.type==='date'?' title="Not a valid date: pick it again" style="border-color:#DC2626"':'')+'>';
  var wide=f.type==='long'||f.key==='student_name';
  return '<div class="pn-f'+(need?' need':'')+(wide?' full':'')+'" id="pnw-'+f.key+'"><label>'+E(f.label)+(need?' <span style="color:#B45309">• needed</span>':'')+'</label>'+inp+'<div id="pns-'+f.key+'"></div></div>';
}
window.pnEdit=async function(id){
  await loadMeta();
  var r=id?(REC.find(function(x){return x.id===id;})||await api('GET','/phd-notices/'+id)):null;
  if(id&&!r)return;
  _edit={id:id||0,university:r?r.university:v('pn-u'),batch:r?r.batch:(v('pn-batch')||'')};_sugg={};
  var d=(r&&r.data)||{},need={};((r&&r.missing)||[]).forEach(function(k){need[k]=1;});
  var top='';
  if(r&&r.warnings.length)top+='<div class="pn-alert w"><b>Check these dates:</b><br>'+r.warnings.map(E).join('<br>')+'</div>';
  if(r&&r.missing.length)top+='<div class="pn-alert r"><b>'+r.missing.length+' field(s) needed for the notices due at this stage</b> are highlighted. <b>Suggest dates</b> fills what the usual pattern can work out; examiner names and committee members must be typed.</div>';
  var head='<div class="pn-grid" style="padding:0 0 12px"><div class="pn-f"><label>University</label>'+(id?'<input class="fi" value="'+E(_edit.university)+'" disabled>':
    '<input class="fi" id="pnf-_univ" list="pnf-_ul" value="'+E(_edit.university)+'" placeholder="University name"><datalist id="pnf-_ul">'+UNIVS.map(function(u){return '<option value="'+E(u.name)+'">';}).join('')+'</datalist>')+'</div>'+
    '<div class="pn-f"><label>Batch / Session</label><input class="fi" id="pnf-_batch" value="'+E(_edit.batch)+'" placeholder="e.g. 2022-23"'+(canEdit()?'':' disabled')+'></div>'+
    (!id?'<div class="pn-f full"><label>Fill from a Ph.D student already in the system (optional)</label><select class="fs" id="pnf-_stu" onchange="pnPickStudent(this.value)"><option value="">Choose student…</option></select></div>':'')+'</div>';
  var body=top+head+META.groups.map(function(g){
    var fs=META.fields.filter(function(f){return f.group===g.key;});
    var nn=fs.filter(function(f){return need[f.key];}).length;
    return '<div class="pn-sec"><h4><span>'+E(g.label)+'</span>'+(nn?'<span style="color:#B45309">'+nn+' needed</span>':'')+'</h4><div class="pn-grid">'+fs.map(function(f){return fieldHtml(f,d[f.key]||'',need[f.key]);}).join('')+'</div></div>';}).join('');
  var foot='<div style="display:flex;gap:8px;flex-wrap:wrap">'+(canEdit()?'<button class="btn btn-g" onclick="pnSuggest()">&#10024; Suggest dates</button><span id="pn-sg-acts"></span>':'')+'</div><div style="display:flex;gap:8px">'+
    (id&&META.can_delete?'<button class="btn btn-r" onclick="pnDel('+id+')">Delete</button>':'')+(id?'<button class="btn btn-g" onclick="closeM(\'m-pn-edit\');pnEnvelope(['+id+'])">&#9993; Address</button><button class="btn btn-g" onclick="closeM(\'m-pn-edit\');pnPrint(['+id+'])">Print</button>':'')+
    '<button class="btn btn-g" onclick="closeM(\'m-pn-edit\')">Close</button>'+(canEdit()?'<button class="btn btn-p" onclick="pnSave()">Save</button>':'')+'</div>';
  pmodal('m-pn-edit',(id?E(d.student_name):'Add Scholar'),body,foot,900);
  if(!id){var ph=await api('GET','/phd-topics')||[];var s=$('pnf-_stu');if(s){window._pnStu=ph;s.innerHTML+=ph.map(function(x){return '<option value="'+x.id+'">'+E(x.name)+' · '+E(x.university||'')+'</option>';}).join('');}}
};
window.pnPickStudent=function(sid){var x=(window._pnStu||[]).find(function(s){return String(s.id)===String(sid);});if(!x)return;_edit.student_id=x.id;
  var set=function(k,val){var i=$('pnf-'+k);if(i&&val&&!i.value)i.value=val;};
  set('student_name',x.name);set('subject',x.subject);set('guide_name',x.guide);set('approved_topic',x.research_topic);
  var u=$('pnf-_univ');if(u&&x.university)u.value=x.university;};
function formData(){var d={};META.fields.forEach(function(f){var i=$('pnf-'+f.key);if(i)d[f.key]=i.value.trim();});return d;}
window.pnSuggest=async function(){
  var uni=_edit.id?_edit.university:v('pnf-_univ');
  var s=await api('POST','/phd-notices/suggest-preview',{id:_edit.id||null,university:uni,data:formData()});if(!s)return;
  _sugg=s;META.fields.forEach(function(f){var w=$('pns-'+f.key);if(w)w.innerHTML='';});
  var keys=Object.keys(s);
  keys.forEach(function(k){var w=$('pns-'+k);if(!w)return;var x=s[k];
    w.innerHTML='<span class="pn-sg '+x.kind+'" onclick="pnUse(\''+k+'\')" title="'+E(x.why)+'">'+(x.kind==='rule'?'&#10003;':'&#8776;')+' Use '+E(F[k].type==='date'?dmy(x.value):x.value)+' <span style="opacity:.75">· '+E(x.why)+'</span></span>';});
  var nr=keys.filter(function(k){return s[k].kind==='rule';}).length,ne=keys.length-nr;
  $('pn-sg-acts').innerHTML=keys.length?(nr?'<button class="btn btn-g" onclick="pnUseAll(false)">Use '+nr+' sure</button>':'')+(ne?'<button class="btn btn-g" onclick="pnUseAll(true)" title="Estimates use the typical gap between steps. Check them before printing.">Use all '+keys.length+' (incl. '+ne+' estimates)</button>':''):'<span class="cm" style="align-self:center">Nothing to suggest: fill the main dates first.</span>';
  if(keys.length){var first=$('pnw-'+keys[0]);if(first)first.scrollIntoView({block:'center',behavior:'smooth'});}
  toast(keys.length?keys.length+' suggestion(s): green = usual pattern, yellow = estimate':'No empty field can be worked out from the pattern',keys.length?'ok':'');
};
window.pnUse=function(k){var x=_sugg[k],i=$('pnf-'+k);if(!x||!i)return;
  if(F[k].type==='date'&&i.type!=='date'){var w=$('pnw-'+k);w.outerHTML=fieldHtml(F[k],x.value,false);i=$('pnf-'+k);}
  i.value=x.value;i.style.background=x.kind==='rule'?'#ECFDF5':'#FFFBEB';var s=$('pns-'+k);if(s)s.innerHTML='';delete _sugg[k];};
window.pnUseAll=function(est){Object.keys(_sugg).forEach(function(k){if(est||_sugg[k].kind==='rule')pnUse(k);});$('pn-sg-acts').innerHTML='';toast('Filled. Check the highlighted values, then Save.','ok');};
window.pnSave=async function(){
  var d=formData();if(!d.student_name){toast('Student name is required','er');return;}
  var body={data:d,batch:v('pnf-_batch')},r;
  if(_edit.id)r=await api('PUT','/phd-notices/'+_edit.id,body);
  else{body.university=v('pnf-_univ').trim();if(!body.university){toast('Enter the university','er');return;}body.student_id=_edit.student_id||null;r=await api('POST','/phd-notices',body);}
  if(r&&r.success){toast('Saved','ok');closeM('m-pn-edit');
    if(!_edit.id&&body.university&&body.university!==v('pn-u')){await pnOpen();$('pn-u').value=body.university;}
    await pnLoad();var x=r.record;if(x&&x.missing.length)toast(x.missing.length+' field(s) still empty for this stage','');}
};
window.pnDel=async function(id){var r=REC.find(function(x){return x.id===id;});if(!confirm('Delete the notice record of '+((r&&r.data.student_name)||'this scholar')+'? The student record itself is not touched.'))return;
  var x=await api('DELETE','/phd-notices/'+id);if(x&&x.success){toast('Deleted','ok');closeM('m-pn-edit');pnLoad();}};
window.pnBulkDel=async function(){var ids=Array.from(SEL);if(!ids.length)return;if(prompt('Delete '+ids.length+' notice record(s)? Student records are not touched.\nType DELETE to confirm')!=='DELETE')return;
  var n=0;for(var i=0;i<ids.length;i++){var x=await api('DELETE','/phd-notices/'+ids[i]);if(x&&x.success)n++;}toast(n+' deleted','ok');pnLoad();};

/* ------------------------------------------------------------------ print */
var _pr=[];
async function ensureLetters(){
  if(META.letters&&META.letters.length)return META.letters;
  var x=await api('GET','/phd-notices/letter-templates');
  META.letters=x&&x.templates?x.templates.filter(function(t){return t.active!==false;}):[];
  if(!x)toast('Letter formats could not be loaded. Upload the new phd_notices.py to the server as well.','er');
  return META.letters;
}
window.pnPrint=async function(ids,preset){
  await loadMeta();_pr=ids||Array.from(SEL);if(!_pr.length){toast('Select at least one scholar','er');return;}
  await ensureLetters();
  var recs=_pr.map(function(id){return REC.find(function(r){return r.id===id;});}).filter(Boolean);
  var byStage={presub:'Pre-submission',eval:'Thesis evaluation',viva:'Viva-voce'};
  var list=Object.keys(byStage).map(function(st){return '<div style="grid-column:1/-1;font-weight:700;font-size:12px;margin-top:6px;color:var(--slate);text-transform:uppercase;letter-spacing:.04em">'+byStage[st]+'</div>'+
    META.notices.filter(function(n){return n.stage===st;}).map(function(n){
      var miss=recs.filter(function(r){return r.notices&&r.notices[n.key]&&r.notices[n.key].missing.length;}).length;
      return '<label><input type="checkbox" class="pn-nk" value="'+n.key+'" data-st="'+n.stage+'"><span>'+E(n.title)+(miss?'<small>'+(recs.length>1?miss+' of '+recs.length+' scholars have':'has')+' empty fields</small>':'')+'</span></label>';}).join('');}).join('');
  var unis={};recs.forEach(function(r){unis[r.university]=1;});
  var lets=(META.letters||[]).filter(function(t){return !t.university||unis[t.university];});
  list='<div style="grid-column:1/-1;font-weight:700;font-size:12px;margin-top:6px;color:var(--slate);text-transform:uppercase;letter-spacing:.04em">Admission &amp; registration letters</div>'+
    lets.map(function(t){var miss=recs.filter(function(r){return (!t.university||t.university===r.university)&&t.fields.some(function(f){return f!==t.date_field&&!String((r.data||{})[f]||'').trim();});}).length;
      var nodate=t.date_field?recs.filter(function(r){return !String((r.data||{})[t.date_field]||'').trim();}).length:0;
      return '<label><input type="checkbox" class="pn-nk" value="'+t.key+'" data-st="reg"><span>'+E(t.name)+(t.university?' <span class="cm">('+E(t.university)+')</span>':'')+
        (miss?'<small>'+(recs.length>1?miss+' of '+recs.length+' scholars have':'has')+' empty fields</small>':'')+(nodate?'<small style="color:#1E40AF">'+(recs.length>1?nodate+' without':'No')+' letter date: give it below</small>':'')+'</span></label>';}).join('')+
    (lets.length?'':'<div class="cm" style="grid-column:1/-1">No letter format found. Open <b>Letter formats</b> on the page to add one.</div>')+list;
  var one=recs.length===1?recs[0]:null;
  var body='<div class="pn-alert i">'+recs.length+' scholar(s) selected. Choose the notices to print. Empty fields print as a yellow box so you can spot them before printing.</div>'+
    '<div class="pn-chips">'+(lets.length?'<span class="pn-chip" onclick="pnPick(\'reg\')">Letters</span>':'')+'<span class="pn-chip" onclick="pnPick(\'presub\')">Pre-submission set</span><span class="pn-chip" onclick="pnPick(\'eval\')">Evaluation set</span><span class="pn-chip" onclick="pnPick(\'viva\')">Viva set</span>'+
    (one?'<span class="pn-chip" onclick="pnPick(\'due\')">Due for this stage</span>':'')+'<span class="pn-chip" onclick="pnPick(\'all\')">All</span><span class="pn-chip" onclick="pnPick(\'none\')">None</span></div>'+
    '<div class="pn-nl">'+list+'</div><hr style="border:0;border-top:1px solid var(--bd);margin:14px 0">'+
    '<div class="pn-grid" style="padding:0"><div class="pn-f"><label>Letterhead</label><select class="fs" id="pn-lh"><option value="1">Print the letterhead (from Settings)</option><option value="0">Blank top, for pre-printed letterhead paper</option></select></div>'+
    (lets.length?'<div class="pn-f"><label>Letter date <span class="tip" data-tip="Used only for scholars whose letter date (e.g. Registration &amp; Topic Approval Letter Date) is still empty. After printing it is saved in that field, and the letter keeps the same date and ref no. when printed again.">i</span></label><input class="fi" type="date" id="pn-ld"></div>':'')+
    '<div class="pn-f"><label>Date format</label><select class="fs" id="pn-df"><option>DD-MM-YYYY</option><option>DD/MM/YYYY</option><option>DD.MM.YYYY</option><option>D Month YYYY</option></select></div>'+
    (recs.length>1?'<div class="pn-f full"><label>Order</label><select class="fs" id="pn-ord"><option value="student">Scholar by scholar (all notices of one scholar together)</option><option value="notice">Notice by notice (one notice for every scholar, then the next)</option></select></div>':'')+'</div>';
  pmodal('m-pn-print','Print Ph.D Notices',body,'<span class="cm" id="pn-pc"></span><div style="display:flex;gap:8px"><button class="btn btn-g" onclick="pnDoPrint(true)">Preview</button><button class="btn btn-p" onclick="pnDoPrint(false)">Open for printing</button></div>',720);
  document.querySelectorAll('.pn-nk').forEach(function(c){c.addEventListener('change',function(){pnClash(c);pnCount();});});
  pnPick(preset||(one?'due':'all'));
};
window.pnPick=function(k){var recs=_pr.map(function(id){return REC.find(function(r){return r.id===id;});}).filter(Boolean);
  // the 'both examiners' set already holds the single-examiner sets and its own evaluation letters
  var skip={eval_pack_ex1:1,eval_pack_ex2:1,eval_ex1:1,eval_ex2:1};
  document.querySelectorAll('.pn-nk').forEach(function(c){c.checked=!skip[c.value]&&((k==='all'&&c.dataset.st!=='reg')||c.dataset.st===k||(k==='due'&&recs[0]&&recs[0].notices[c.value]&&recs[0].notices[c.value].due));});pnCount();};
/* Thesis evaluation letters come in three overlapping forms; ticking one unticks the ones that would print the same letter again. */
var PN_CLASH={eval_pack_both:['eval_pack_ex1','eval_pack_ex2','eval_ex1','eval_ex2'],eval_pack_ex1:['eval_pack_both','eval_ex1'],eval_pack_ex2:['eval_pack_both','eval_ex2'],
  eval_ex1:['eval_pack_both','eval_pack_ex1'],eval_ex2:['eval_pack_both','eval_pack_ex2']};
function pnClash(c){if(!c.checked||!PN_CLASH[c.value])return;var off=[];PN_CLASH[c.value].forEach(function(k){var o=document.querySelector('.pn-nk[value="'+k+'"]');if(o&&o.checked){o.checked=false;off.push(o.parentNode.textContent.trim());}});
  if(off.length)toast('Unticked so the evaluation letter does not print twice: '+off.join(', '),'');}
var PN_PAGES={eval_pack_both:6,eval_pack_ex1:3,eval_pack_ex2:3,viva_report:2};
function pnCount(){var ks=[].map.call(document.querySelectorAll('.pn-nk:checked'),function(c){return c.value;});var pg=ks.reduce(function(a,k){return a+(PN_PAGES[k]||1);},0);
  $('pn-pc').textContent=ks.length+' notice(s) × '+_pr.length+' scholar(s) = '+(pg*_pr.length)+' page(s)';}
window.pnDoPrint=async function(preview){
  var keys=[].map.call(document.querySelectorAll('.pn-nk:checked'),function(c){return c.value;});
  if(!keys.length){toast('Choose at least one notice','er');return;}
  var w=window.open('','_blank');if(!w){toast('Allow pop-ups for this site to open the notices','er');return;}
  w.document.write('<p style="font:14px Arial;padding:20px">Preparing notices…</p>');
  var r=await api('POST','/phd-notices/render',{ids:_pr,notices:keys,letterhead:v('pn-lh')!=='0',date_format:v('pn-df'),order:v('pn-ord')||'student',preview:!!preview,letter_date:($('pn-ld')&&v('pn-ld'))||''});
  if(!r||!r.html){w.close();return;}
  w.document.open();w.document.write(r.html);w.document.close();
  if(!preview){closeM('m-pn-print');pnLoad();}
};

/* ------------------------------------------------------------------ examiner addresses on A4, to paste on envelopes */
var _env=[];
window.pnEnvelope=async function(ids){
  _env=ids||Array.from(SEL);if(!_env.length){toast('Select at least one scholar','er');return;}
  var sizes=await api('GET','/phd-notices/slip-layouts')||[];
  var recs=_env.map(function(id){return REC.find(function(r){return r.id===id;});}).filter(Boolean);
  var miss=function(n,a){return recs.filter(function(r){return !r.data[n]||!r.data[a];}).length;};
  var m1=miss('eval_examiner_name','eval_examiner_address'),m2=miss('viva_examiner_name','viva_examiner_address');
  var body='<div class="pn-alert i">Addresses of the external examiners of '+recs.length+' scholar(s), printed on A4 paper with dotted cut lines, to paste on the envelope. Name and address come from the scholar record; the sender from Settings.</div>'+
    '<label class="chk"><input type="checkbox" id="pn-e1" checked> External Examiner 1 (Thesis Evaluation)'+(m1?' <span style="color:#B45309">· name/address empty for '+m1+'</span>':'')+'</label>'+
    '<label class="chk"><input type="checkbox" id="pn-e2" checked> External Examiner 2 (Viva)'+(m2?' <span style="color:#B45309">· name/address empty for '+m2+'</span>':'')+'</label>'+
    '<div class="pn-grid" style="padding:10px 0 0"><div class="pn-f full"><label>Addresses per A4 page</label><select class="fs" id="pn-es">'+sizes.map(function(x){return '<option value="'+x.key+'"'+(x.key==='a4_2'?' selected':'')+'>'+E(x.label)+'</option>';}).join('')+'</select></div></div>'+
    '<label class="chk"><input type="checkbox" id="pn-esnd" checked> Print the sender (From: Dean Research, university address) below the address</label>'+
    '<label class="chk"><input type="checkbox" id="pn-ere" checked> Print the scholar\'s name and enrollment no. (helps when sending many theses)</label>';
  pmodal('m-pn-env','Print Addresses for Envelopes',body,'<span></span><button class="btn btn-p" onclick="pnDoEnv()">Open for printing</button>',600);
};
window.pnDoEnv=async function(){
  var who=[];if($('pn-e1').checked)who.push('ex1');if($('pn-e2').checked)who.push('ex2');if(!who.length){toast('Choose at least one examiner','er');return;}
  var w=window.open('','_blank');if(!w){toast('Allow pop-ups for this site to open the addresses','er');return;}
  w.document.write('<p style="font:14px Arial;padding:20px">Preparing addresses…</p>');
  var r=await api('POST','/phd-notices/address-slips',{ids:_env,who:who,layout:v('pn-es'),sender:$('pn-esnd').checked,scholar_line:$('pn-ere').checked});
  if(!r||!r.html){w.close();return;}
  w.document.open();w.document.write(r.html);w.document.close();closeM('m-pn-env');
  if(r.skipped&&r.skipped.length)toast(r.skipped.length+' address(es) skipped: examiner name or address empty','er');
};

/* ------------------------------------------------------------------ fill from pattern (bulk) */
window.pnFill=async function(){
  var ids=Array.from(SEL);if(!ids.length)return;
  var body='<div class="pn-alert i">Only <b>empty</b> fields of the '+ids.length+' selected scholar(s) are filled. Nothing already entered is changed.</div>'+
    '<label class="chk"><input type="checkbox" checked disabled> Dates that follow the usual pattern (same day / +1 day), the school from the subject, and viva status</label>'+
    '<label class="chk"><input type="checkbox" id="pn-f-est"> Also estimate other dates from the typical gap (check them before printing)</label>'+
    '<label class="chk"><input type="checkbox" id="pn-f-ref"> Also give the next ref numbers (pre-submission notice, thesis submission, viva notice)</label>'+
    '<div id="pn-f-prev" style="margin-top:12px"></div>';
  pmodal('m-pn-fill','Fill empty fields from the pattern',body,'<button class="btn btn-g" onclick="pnFillRun(true)">Show what will change</button><button class="btn btn-p" id="pn-f-go" onclick="pnFillRun(false)">Fill now</button>',760);
};
window.pnFillRun=async function(dry){
  var ids=Array.from(SEL),est=$('pn-f-est').checked,ref=$('pn-f-ref').checked;
  var r=await api('POST','/phd-notices/bulk-fill',{ids:ids,estimates:est,refs:ref,dry_run:dry});if(!r)return;
  if(!dry){toast(r.records+' scholar(s) updated','ok');closeM('m-pn-fill');pnLoad();return;}
  if(!r.records){$('pn-f-prev').innerHTML='<div class="pn-alert w">Nothing to fill for the selected scholars with these options.</div>';return;}
  $('pn-f-prev').innerHTML='<div class="cm" style="margin-bottom:6px">'+r.records+' scholar(s) · '+Object.keys(r.fields).map(function(k){return E(k)+' ×'+r.fields[k];}).join(', ')+'</div>'+
    '<table class="pn-tbl"><thead><tr><th>Scholar</th><th>Will be filled</th></tr></thead><tbody>'+r.preview.map(function(p){return '<tr><td><b>'+E(p.student_name)+'</b></td><td>'+
      Object.keys(p.fill).map(function(k){return '<span style="display:inline-block;margin:0 10px 3px 0'+(p.kinds[k]==='estimate'?';background:#FFFBEB':'')+'">'+E(F[k]?F[k].label:k)+': <b>'+E(F[k]&&F[k].type==='date'?dmy(p.fill[k]):p.fill[k])+'</b></span>';}).join('')+'</td></tr>';}).join('')+'</tbody></table>';
};

/* ------------------------------------------------------------------ copy guide / topic / viva date into the students */
window.pnSync=async function(){
  var u=v('pn-u');if(!u){toast('Choose the university first','er');return;}
  var ids=Array.from(SEL);if(!ids.length){toast('First tick the scholars of your business, then press Copy to Students','er');return;}
  var body='<div class="pn-alert i">Copies <b>guide, co-guide, approved topic, enrollment no. and viva date</b> from the <b>'+ids.length+' ticked scholar(s)</b> of <b>'+E(u)+'</b> into the same students in the software (matched by enrollment no., or by name in this university). No new student is created: scholars who are not in your software are only listed and left alone.</div>'+
    '<label class="chk"><input type="checkbox" id="pn-s-cg" checked> Add guides that are not yet in the Guides list of this university (their designation must be set later)</label>'+
    '<label class="chk"><input type="checkbox" id="pn-s-ow"> Replace values already in the student record (otherwise only empty ones are filled)</label>'+
    '<div id="pn-s-res" style="margin-top:12px"></div>';
  pmodal('m-pn-sync','Copy to Students',body,'<button class="btn btn-g" onclick="pnSyncRun(true)">Check first</button><button class="btn btn-p" id="pn-s-go" onclick="pnSyncRun(false)" disabled>Copy now</button>',760);
  pnSyncRun(true);
};
function syncList(title,arr,cls){if(!arr||!arr.length)return '';return '<details style="margin-top:8px"><summary style="cursor:pointer;font-weight:700;font-size:12.5px'+(cls?';color:'+cls:'')+'">'+title+' ('+arr.length+')</summary><div class="cm" style="margin-top:4px;line-height:1.6">'+arr.map(E).join('<br>')+'</div></details>';}
window.pnSyncRun=async function(dry){
  var ids=Array.from(SEL);
  if(!dry&&!confirm('Copy into the student records now?'))return;
  var r=await api('POST','/phd-notices/sync-students',{university:v('pn-u'),ids:ids,overwrite:$('pn-s-ow').checked,create_guides:$('pn-s-cg').checked,dry_run:dry});if(!r)return;
  var line=function(n,l){return '<tr><td>'+l+'</td><td><b>'+n+'</b></td></tr>';};
  $('pn-s-res').innerHTML=(r.errors||[]).map(function(e){return '<div class="pn-alert r">'+E(e)+'</div>';}).join('')+
    '<div class="pn-alert '+(dry?'w':'i')+'"><b>'+(dry?'Nothing changed yet. This is what will be copied:':'Done.')+'</b></div>'+
    '<table class="pn-tbl"><tbody>'+line(r.matched+' of '+r.records,'Scholars found in the software')+line(r.guide,'Guide '+(dry?'to attach':'attached'))+line(r.co_guide,'Co-guide '+(dry?'to attach':'attached'))+
    line(r.topic,'Topic '+(dry?'to fill':'filled'))+line(r.viva_date,'Viva date '+(dry?'to fill':'filled'))+line(r.enroll_no,'Enrollment no. '+(dry?'to fill':'filled'))+line(r.new_guides.length,'New guides '+(dry?'to add':'added'))+'</tbody></table>'+
    syncList('Students that will be updated',(r.details||[]).filter(function(x){return x.changes.length;}).map(function(x){return x.name+': '+x.changes.join(', ');}))+syncList('New guides',r.new_guides)+syncList('Different guide already in the software (not changed)',r.conflicts,'#B45309')+syncList('Course is not Ph.D in the software (skipped)',r.not_phd,'#B45309')+syncList('Not found in the software',r.unmatched,'#64748B');
  $('pn-s-go').disabled=!dry;
  if(!dry){$('pn-s-go').textContent='Copied';if(typeof loadGuides==='function')loadGuides();pnLoad();}
};

/* ------------------------------------------------------------------ import */
var _wb=null;
window.pnImport=async function(){
  await loadMeta();_wb=null;
  var opts=UNIVS.map(function(u){return '<option value="'+E(u.name)+'">';}).join('');
  var body='<div class="pn-alert i">Upload the master Excel (.xlsx / .xlsm). Each sheet is one batch. Columns are matched by their heading (Student Name, Enrollment No, Viva Date, Panel Examiner 1…). A scholar already here is matched by Enrollment No.</div>'+
    '<div class="pn-grid" style="padding:0"><div class="pn-f"><label>University</label><input class="fi" id="pn-i-u" list="pn-i-ul" value="'+E(v('pn-u'))+'" placeholder="University name"><datalist id="pn-i-ul">'+opts+'</datalist></div>'+
    '<div class="pn-f"><label>Excel file</label><input class="fi" type="file" id="pn-i-f" accept=".xlsx,.xlsm,.xls,.csv" onchange="pnReadFile(this)"></div>'+
    '<div class="pn-f full"><label>If a value already exists here</label><select class="fs" id="pn-i-ow"><option value="0">Keep the value already here (only fill empty fields)</option><option value="1">Replace it with the value from Excel</option></select></div></div>'+
    '<div id="pn-i-sheets" style="margin-top:12px"></div><div id="pn-i-res"></div>';
  pmodal('m-pn-imp','Import from Excel',body,'<span class="cm" id="pn-i-st"></span><button class="btn btn-p" id="pn-i-go" onclick="pnDoImport()" disabled>Import</button>',720);
};
var NAME_HDR=/^(student\s*name|name|enrol+ment\s*no)/i;
window.pnReadFile=function(inp){
  var f=inp.files[0];if(!f)return;if(typeof XLSX==='undefined'){toast('Excel library could not be loaded. Check your internet connection.','er');return;}
  var rd=new FileReader();rd.onload=function(e){
    try{_wb=XLSX.read(new Uint8Array(e.target.result),{type:'array',cellDates:false});}catch(ex){toast('Could not read this file: '+ex.message,'er');return;}
    var rows=_wb.SheetNames.map(function(n){var a=sheetRows(n);var h=a[0]||[];var ok=h.some(function(x){return NAME_HDR.test(String(x).trim());});
      var enr=h.some(function(x){return /^enrol+ment\s*no/i.test(String(x).trim());});
      var cnt=a.slice(1).filter(function(r){return r.some(function(c){return String(c).trim();});}).length;
      return '<tr><td><input type="checkbox" class="pn-i-sh" value="'+E(n)+'"'+(ok&&enr&&cnt?' checked':'')+(ok?'':' disabled')+'></td><td><b>'+E(n)+'</b>'+(ok?(enr?'':'<div class="cm">No Enrollment No column: probably a summary sheet</div>'):'<div class="cm">No Student Name / Enrollment No column</div>')+'</td><td>'+cnt+' rows</td>'+
        '<td><input class="fi pn-i-b" data-s="'+E(n)+'" value="'+E(/\d{4}/.test(n)?n:'')+'" placeholder="Batch" style="width:110px;padding:5px 8px"'+(ok?'':' disabled')+'></td></tr>';}).join('');
    $('pn-i-sheets').innerHTML='<div class="fl" style="margin-bottom:4px">Sheets to import</div><table class="pn-tbl"><thead><tr><th></th><th>Sheet</th><th>Rows</th><th>Batch</th></tr></thead><tbody>'+rows+'</tbody></table>';
    $('pn-i-go').disabled=false;};
  rd.readAsArrayBuffer(f);
};
function sheetRows(name){
  var a=XLSX.utils.sheet_to_json(_wb.Sheets[name],{header:1,raw:true,defval:'',blankrows:false});
  if(!a.length)return a;var h=a[0],w=0;h.forEach(function(x,i){if(String(x).trim())w=i+1;});  // drop the empty columns after the last heading
  return a.map(function(r){return r.slice(0,w);});
}
window.pnDoImport=async function(){
  var u=v('pn-i-u').trim();if(!u){toast('Enter the university','er');return;}
  var sh=[].map.call(document.querySelectorAll('.pn-i-sh:checked'),function(c){return c.value;});if(!sh.length){toast('Choose at least one sheet','er');return;}
  $('pn-i-go').disabled=true;var tot={created:0,updated:0,unchanged:0,skipped:0},unm={},out=[];
  for(var i=0;i<sh.length;i++){
    var a=sheetRows(sh[i]),head=a[0],data=a.slice(1).filter(function(r){return r.some(function(c){return String(c).trim();});});
    var b=(document.querySelector('.pn-i-b[data-s="'+CSS.escape(sh[i])+'"]')||{}).value||'';var res={created:0,updated:0,unchanged:0,skipped:0};
    for(var j=0;j<data.length;j+=250){
      $('pn-i-st').textContent='Importing '+sh[i]+' ('+Math.min(j+250,data.length)+'/'+data.length+')…';
      var r=await api('POST','/phd-notices/import',{university:u,batch:b,overwrite:v('pn-i-ow')==='1',headers:head,rows:data.slice(j,j+250)});
      if(!r||!r.success){$('pn-i-st').textContent='';$('pn-i-go').disabled=false;return;}
      ['created','updated','unchanged','skipped'].forEach(function(k){res[k]+=r[k];tot[k]+=r[k];});(r.unmapped||[]).forEach(function(x){unm[x]=1;});
    }
    out.push('<tr><td><b>'+E(sh[i])+'</b></td><td>'+res.created+'</td><td>'+res.updated+'</td><td>'+res.unchanged+'</td><td>'+res.skipped+'</td></tr>');
  }
  $('pn-i-st').textContent='';
  $('pn-i-res').innerHTML='<div class="pn-alert i" style="margin-top:12px"><b>Done.</b> '+tot.created+' new, '+tot.updated+' updated, '+tot.unchanged+' unchanged'+(tot.skipped?', '+tot.skipped+' rows skipped (no name or repeated)':'')+'.</div>'+
    '<table class="pn-tbl"><thead><tr><th>Sheet</th><th>New</th><th>Updated</th><th>Unchanged</th><th>Skipped</th></tr></thead><tbody>'+out.join('')+'</tbody></table>'+
    (Object.keys(unm).length?'<div class="cm" style="margin-top:8px">Columns not used for notices: '+Object.keys(unm).map(E).join(', ')+'</div>':'');
  $('pn-i-go').textContent='Import again';$('pn-i-go').disabled=false;
  await pnOpen();$('pn-u').value=u;pnLoad();
};

/* ------------------------------------------------------------------ settings */
var PROF_FIELDS=[['university_name','University name (as printed)'],['header_caption','Caption under the letterhead'],['address','University address (in "To" lines)','long'],
  ['from_address','Address in "From" lines','long'],['vc_title','Vice Chancellor title'],['dean_title','Dean / signatory title'],['registrar_title','Registrar title (viva notice)'],
  ['coe_title','Controller of Examination title'],['viva_venue','Viva-voce venue (invitation letter)'],['notice_venue','Venue (viva notice)'],['cc_list','CC to (one per line)','long'],
  ['office_caption','Heading of the thesis evaluation letter'],['examiner_designation','Designation printed for the external examiners'],['supervisor_designation','Supervisor designation (when not in the Guides list)'],
  ['eval_fee','Thesis evaluation fee (Rs.)'],['viva_fee','Viva-voce fee (Rs.)'],['default_comment','Default comment (evaluation proforma and viva report)'],['norms_text','Honorarium "as per …" (evaluation letter)'],['presub_ref_prefix','Pre-submission notice ref prefix'],['eval_ref_prefix','Thesis evaluation letter ref prefix'],['viva_ref_prefix','Viva notice ref prefix'],['notification_ref_prefix','Ph.D notification ref prefix'],['thesis_ref_prefix','Thesis submission ref prefix'],
  ['ref_digits','Digits in ref numbers'],['research_email','Research office e-mail (admission letter)'],['city_line','University place under the signature (e.g. Namchi, Sikkim)'],['regulation_old','UGC regulation for scholars admitted before the change','long'],['regulation_new','UGC regulation for scholars admitted after the change','long'],['regulation_from','Date the new UGC regulation applies from (YYYY-MM-DD)'],['schools','School of each subject (School: subject, subject…)','long']];
var _prof=null;
window.pnSettings=async function(){
  var u=v('pn-u');if(!u){toast('Import or add a university first','er');return;}
  _prof=await api('GET','/phd-notices/profile?university='+encodeURIComponent(u));if(!_prof)return;
  var img=function(k,l,tip){return '<div class="pn-f full"><label>'+l+' <span class="tip" data-tip="'+tip+'">i</span></label><input class="fi" type="file" accept="image/png,image/jpeg,image/webp,image/gif" onchange="pnImg(\''+k+'\',this)"><div id="pn-pi-'+k+'">'+(_prof[k]?'<img class="pn-img" src="'+_prof[k]+'"><button class="btn btn-g btn-sm" style="margin-top:4px" onclick="pnImgClear(\''+k+'\')">Remove</button>':'<span class="cm">No image</span>')+'</div></div>';};
  var body='<div class="pn-alert i">These settings are for <b>'+E(u)+'</b>. They are printed on every notice of this university.</div><div class="pn-grid" style="padding:0">'+
    img('header_image','Letterhead top (image)','A wide image of the university logo and name, as on the top of the official letter. Max 1 MB.')+
    img('footer_image','Letterhead bottom (image)','Address strip printed at the bottom of every page. Max 1 MB.')+
    PROF_FIELDS.map(function(p){var val=_prof[p[0]]==null?'':_prof[p[0]];
      return '<div class="pn-f'+(p[2]?' full':'')+'"><label>'+E(p[1])+'</label>'+(p[2]?'<textarea class="ft" id="pnp-'+p[0]+'" rows="'+(p[0]==='schools'?6:3)+'">'+E(val)+'</textarea>':'<input class="fi" id="pnp-'+p[0]+'" value="'+E(val)+'"'+(p[0]==='ref_digits'?' type="number" min="1" max="6"':'')+'>')+'</div>';}).join('')+'</div>';
  pmodal('m-pn-set','Notice Settings',body,'<span></span><div style="display:flex;gap:8px"><button class="btn btn-g" onclick="closeM(\'m-pn-set\')">Cancel</button><button class="btn btn-p" onclick="pnSaveSettings()">Save</button></div>',760);
};
window.pnImg=function(k,inp){var f=inp.files[0];if(!f)return;if(f.size>1024*1024){toast('Image is too large (max 1 MB)','er');inp.value='';return;}
  var rd=new FileReader();rd.onload=function(e){_prof[k]=e.target.result;$('pn-pi-'+k).innerHTML='<img class="pn-img" src="'+_prof[k]+'">';};rd.readAsDataURL(f);};
window.pnImgClear=function(k){_prof[k]='';$('pn-pi-'+k).innerHTML='<span class="cm">No image</span>';};
window.pnSaveSettings=async function(){
  var d={header_image:_prof.header_image||'',footer_image:_prof.footer_image||''};PROF_FIELDS.forEach(function(p){d[p[0]]=v('pnp-'+p[0]);});
  var r=await api('PUT','/phd-notices/profile',{university:v('pn-u'),data:d});if(r&&r.success){toast('Settings saved','ok');closeM('m-pn-set');}
};

/* ------------------------------------------------------------------ pattern info + export */
window.pnPattern=async function(){
  await loadMeta();
  pmodal('m-pn-pat','How dates are suggested','<p style="font-size:12.5px;margin:0 0 10px">Worked out from the past Ph.D files: the gap between one letter and the next. <b>Suggest dates</b> (in a scholar) and <b>Fill empty fields from pattern</b> (for many scholars) only fill <b>empty</b> fields.</p>'+
    '<table class="pn-tbl"><thead><tr><th>From → To</th><th>Gap</th><th></th></tr></thead><tbody>'+META.pattern.map(function(p){return '<tr><td>'+E(p.step)+'</td><td>'+E(p.gap)+'</td><td>'+(p.kind==='rule'?'<span class="tag tgr">Sure</span>':'<span class="tag ta">Estimate</span>')+'</td></tr>';}).join('')+'</tbody></table>'+
    '<p class="cm" style="margin-top:10px">Ref numbers continue from the highest number already used (for example SAU/PPTS/078 → SAU/PPTS/079). Examiner names and addresses, committee members and the topic are never guessed.</p>',null,640);
};
window.pnExport=function(){
  var rows=visible();if(!rows.length){toast('No data to export','er');return;}
  var head=['University','Batch','Stage','Empty fields'].concat(META.fields.map(function(f){return f.label;}));
  dlExcel(head,rows.map(function(r){return [r.university,r.batch||'',stageLabel(r.stage),r.missing.map(function(k){return F[k]?F[k].label:k;}).join(', ')].concat(META.fields.map(function(f){var x=r.data[f.key]||'';return f.type==='date'&&isIso(x)?dmy(x):x;}));}),'PhD_Notices.xlsx','PhD Notices');
};

/* ------------------------------------------------------------------ letter formats (student letters) */
var LT=null,_lt=null,_ltFocus=null;
async function ltLoad(){LT=await api('GET','/phd-notices/letter-templates');return LT;}
async function ltRefreshMeta(){META=null;await loadMeta();}
window.pnLetters=async function(){
  await loadMeta();if(!await ltLoad())return;
  var rows=LT.templates.map(function(t){return '<tr><td><b>'+E(t.name)+'</b>'+(t.active?'':' <span class="tag tsl">Hidden</span>')+'<div class="cm">'+E(t.university||'All universities')+(t.ref_prefix?' · Ref '+E(t.ref_prefix)+'001…':'')+(t.date_field&&F[t.date_field]?' · Date: '+E(F[t.date_field].label):'')+'</div></td>'+
    '<td style="white-space:nowrap;text-align:right">'+(META.can_settings?'<button class="btn btn-g btn-sm" onclick="pnLtEdit('+t.id+')">Edit</button> <button class="btn btn-g btn-sm" onclick="pnLtEdit('+t.id+',1)">Copy</button>':'')+'</td></tr>';}).join('');
  var body='<div class="pn-alert i">Letters issued to scholars, such as the <b>Registration &amp; Topic Approval Letter</b>. Each format takes the scholar\'s details (name, enrollment no., topic, guide, RAC date…) from this page, so tick the scholars, click <b>Print notices</b> and choose the letter. Ref no. and date stay the same when a letter is printed again.</div>'+
    '<table class="pn-tbl"><tbody>'+(rows||'<tr><td class="cm">No letter formats yet</td></tr>')+'</tbody></table>';
  pmodal('m-pn-lts','Letter formats',body,'<button class="btn btn-g" onclick="pnLtIssued()">Letters issued (register)</button><div style="display:flex;gap:8px"><button class="btn btn-g" onclick="closeM(\'m-pn-lts\')">Close</button>'+(META.can_settings?'<button class="btn btn-p" onclick="pnLtEdit(0)">+ New letter format</button>':'')+'</div>',720);
};
var LT_BOXES=[['title','Heading','text'],['to_block','To / address block (date is printed on the right of its first line)','area',4],['subject','Subject line','text'],['salutation','Salutation','text'],
  ['body','Letter text','area',14],['closing','Closing and signatory (empty lines = space for the signature)','area',5],['cc','Cc (one per line; leave empty for none)','area',3]];
window.pnLtEdit=async function(id,copy){
  if(!LT&&!await ltLoad())return;
  var t=id?LT.templates.find(function(x){return x.id===id;}):null;
  _lt=t?Object.assign({},t):{name:'',university:'',title:'',to_block:'To,\n{{student_name}}\n**Enrollment No.:** {{enrollment_no}}',subject:'',salutation:'Dear {{student_name}},',body:'',closing:'**Sincerely,**\n\n\n{{dean_title}}\n{{university_name}}',cc:'',date_field:'',date_style:'long',ref_prefix:'',show_caption:false,active:true};
  if(copy){_lt.id=0;_lt.name=_lt.name+' (copy)';}else _lt.id=id||0;
  var dates=META.fields.filter(function(f){return f.type==='date';});
  var unis=UNIVS.map(function(u){return '<option'+(u.name===_lt.university?' selected':'')+'>'+E(u.name)+'</option>';}).join('');
  var ph=function(kind,label){return '<div style="font-size:11px;font-weight:700;color:var(--slate);margin:8px 0 4px">'+label+'</div>'+LT.placeholders.filter(function(p){return p.kind===kind;}).map(function(p){
    return '<span class="pn-chip" style="display:inline-block;margin:0 4px 4px 0" title="{{'+p.key+'}}" onclick="pnLtIns(\''+p.key+'\')">'+E(p.label)+'</span>'+(p.date?'<span class="pn-chip" style="display:inline-block;margin:0 4px 4px 0;font-size:10.5px" title="{{'+p.key+':long}} e.g. 10th April 2024" onclick="pnLtIns(\''+p.key+':long\')">… as 10th April</span>':'');}).join('');};
  var form='<div class="pn-grid" style="padding:0"><div class="pn-f"><label>Name of the letter</label><input class="fi" id="plt-name" value="'+E(_lt.name)+'" placeholder="e.g. Course Work Completion Certificate"></div>'+
    '<div class="pn-f"><label>University</label><select class="fs" id="plt-university"><option value="">All universities</option>'+unis+(_lt.university&&!UNIVS.some(function(u){return u.name===_lt.university;})?'<option selected>'+E(_lt.university)+'</option>':'')+'</select></div>'+
    LT_BOXES.map(function(b){var val=_lt[b[0]]||'';return '<div class="pn-f full"><label>'+E(b[1])+'</label>'+(b[2]==='area'?'<textarea class="ft plt-tx" id="plt-'+b[0]+'" rows="'+b[3]+'">'+E(val)+'</textarea>':'<input class="fi plt-tx" id="plt-'+b[0]+'" value="'+E(val)+'">')+'</div>';}).join('')+
    '<div class="pn-f"><label>Letter date comes from <span class="tip" data-tip="The scholar field that holds this letter\'s date. When it is empty, the date given while printing is used and saved into it.">i</span></label><select class="fs" id="plt-date_field"><option value="">— (date given while printing)</option>'+dates.map(function(f){return '<option value="'+f.key+'"'+(f.key===_lt.date_field?' selected':'')+'>'+E(f.label)+'</option>';}).join('')+'</select></div>'+
    '<div class="pn-f"><label>Letter date style</label><select class="fs" id="plt-date_style"><option value="long"'+(_lt.date_style!=='format'?' selected':'')+'>10th April 2024</option><option value="format"'+(_lt.date_style==='format'?' selected':'')+'>Same as the print date format (10-04-2024)</option></select></div>'+
    '<div class="pn-f"><label>Ref no. prefix (optional) <span class="tip" data-tip="e.g. SAU/RTA/ gives SAU/RTA/001, 002… in the order letters are issued. Leave empty for letters without a ref no.">i</span></label><input class="fi" id="plt-ref_prefix" value="'+E(_lt.ref_prefix)+'"></div>'+
    '<div class="pn-f" style="display:flex;flex-direction:column;gap:6px;justify-content:flex-end"><label style="display:flex;gap:6px;align-items:center;font-weight:500"><input type="checkbox" id="plt-show_caption"'+(_lt.show_caption?' checked':'')+'> Print the caption under the letterhead (Settings)</label>'+
    '<label style="display:flex;gap:6px;align-items:center;font-weight:500"><input type="checkbox" id="plt-active"'+(_lt.active!==false?' checked':'')+'> Show in Print notices</label></div></div>';
  var help='<div class="pn-alert i" style="margin-bottom:8px">Click a field to put it where the cursor is. <b>**bold**</b>, __underline__, lines starting 1. 2. 3. become a numbered list, an empty line starts a new paragraph. <code>left &gt;&gt; right</code> prints both ends of one line, <code>&gt;&gt; text</code> prints a line on the right. <code>[[co_guide| and co-supervision of {{co_guide}}]]</code> prints that part only when the field is filled.</div>';
  var body='<div style="display:grid;grid-template-columns:minmax(0,1fr) 250px;gap:14px"><div>'+form+'</div><div style="border-left:1px solid var(--bd);padding-left:12px;max-height:64vh;overflow:auto">'+help+ph('field','Scholar fields')+ph('letter','Letter')+ph('settings','From Settings')+'</div></div>';
  var foot='<div>'+(_lt.id?'<button class="btn btn-r" onclick="pnLtDel('+_lt.id+')">Delete</button>':'')+'</div><div style="display:flex;gap:8px"><button class="btn btn-g" onclick="closeM(\'m-pn-lt\')">Cancel</button><button class="btn btn-g" onclick="pnLtSave(1)">Save &amp; preview</button><button class="btn btn-p" onclick="pnLtSave(0)">Save</button></div>';
  pmodal('m-pn-lt',_lt.id?'Edit letter format':'New letter format',body,foot,1060);
  _ltFocus=$('plt-body');
  document.querySelectorAll('.plt-tx').forEach(function(x){x.addEventListener('focus',function(){_ltFocus=x;});});
};
window.pnLtIns=function(k){var x=_ltFocus||$('plt-body');if(!x)return;var t='{{'+k+'}}',a=x.selectionStart==null?x.value.length:x.selectionStart,b=x.selectionEnd==null?a:x.selectionEnd;
  x.value=x.value.slice(0,a)+t+x.value.slice(b);x.focus();x.selectionStart=x.selectionEnd=a+t.length;};
window.pnLtSave=async function(preview){
  var d={};['name','university','date_field','date_style','ref_prefix'].concat(LT_BOXES.map(function(b){return b[0];})).forEach(function(k){d[k]=$('plt-'+k).value;});
  d.show_caption=$('plt-show_caption').checked;d.active=$('plt-active').checked;
  if(!d.name.trim()){toast('Give the letter a name','er');return;}
  var r=_lt.id?await api('PUT','/phd-notices/letter-templates/'+_lt.id,d):await api('POST','/phd-notices/letter-templates',d);
  if(!r||!r.success)return;_lt.id=r.id;toast('Letter format saved','ok');await ltRefreshMeta();await ltLoad();
  if(preview){var ids=Array.from(SEL);if(!ids.length&&REC.length)ids=[visible()[0]?visible()[0].id:REC[0].id];
    if(!ids.length){toast('Add a scholar first to see the preview','er');return;}
    var w=window.open('','_blank');if(!w){toast('Allow pop-ups for this site','er');return;}
    var x=await api('POST','/phd-notices/render',{ids:ids.slice(0,5),notices:['tpl:'+r.id],preview:true,date_format:'DD-MM-YYYY'});
    if(!x||!x.html){w.close();return;}w.document.open();w.document.write(x.html);w.document.close();return;}
  closeM('m-pn-lt');pnLetters();
};
window.pnLtDel=function(id){
  var go=async function(){var r=await api('DELETE','/phd-notices/letter-templates/'+id);if(r&&r.success){toast('Letter format deleted','ok');closeM('m-pn-lt');await ltRefreshMeta();pnLetters();}};
  if(typeof showConfirm==='function')showConfirm('Delete this letter format? Letters already issued stay in the register.',go);else if(confirm('Delete this letter format?'))go();
};
window.pnLtIssued=async function(){
  var rows=await api('GET','/phd-notices/letter-issues')||[];window._ltIss=rows;
  var body='<input class="fi" id="plt-q" placeholder="Search scholar, enrollment, letter, ref no.…" oninput="pnLtIssRender()" style="margin-bottom:10px"><div id="plt-iss"></div>';
  pmodal('m-pn-iss','Letters issued',body,'<button class="btn btn-g" onclick="pnLtIssXls()">Excel</button><button class="btn btn-g" onclick="closeM(\'m-pn-iss\')">Close</button>',860);pnLtIssRender();
};
function ltIssFiltered(){var qv=(v('plt-q')||'').toLowerCase();return (window._ltIss||[]).filter(function(r){return !qv||[r.student_name,r.enrollment_no,r.letter,r.ref_no,r.university,r.batch].join(' ').toLowerCase().indexOf(qv)!==-1;});}
window.pnLtIssRender=function(){var rows=ltIssFiltered();
  $('plt-iss').innerHTML=rows.length?'<table class="pn-tbl"><thead><tr><th>Scholar</th><th>Letter</th><th>Ref No.</th><th>Letter date</th><th>Printed on</th><th></th></tr></thead><tbody>'+rows.map(function(r){
    return '<tr><td><b>'+E(r.student_name)+'</b><div class="cm">'+E(r.enrollment_no||'')+' · '+E(r.batch||'')+'</div></td><td>'+E(r.letter||'(format deleted)')+'</td><td>'+E(r.ref_no||'—')+'</td><td>'+E(r.letter_date?dmy(r.letter_date):'—')+'</td><td class="cm">'+E(r.issued_at?dmy(r.issued_at):'')+'</td>'+
      '<td>'+(r.template_id?'<button class="btn btn-g btn-sm" onclick="pnLtReprint('+r.record_id+','+r.template_id+')">Print again</button>':'')+'</td></tr>';}).join('')+'</tbody></table>':'<div class="cm" style="padding:16px;text-align:center">No letters issued yet</div>';};
window.pnLtReprint=async function(rid,tid){var w=window.open('','_blank');if(!w){toast('Allow pop-ups for this site','er');return;}
  var x=await api('POST','/phd-notices/render',{ids:[rid],notices:['tpl:'+tid],preview:true});if(!x||!x.html){w.close();return;}w.document.open();w.document.write(x.html);w.document.close();};
window.pnLtIssXls=function(){var rows=ltIssFiltered();if(!rows.length){toast('No data to export','er');return;}
  dlExcel(['Scholar','Enrollment No.','University','Batch','Letter','Ref No.','Letter Date','Printed On'],rows.map(function(r){return [r.student_name,r.enrollment_no||'',r.university,r.batch||'',r.letter||'',r.ref_no||'',r.letter_date?dmy(r.letter_date):'',r.issued_at?dmy(r.issued_at):''];}),'Letters_Issued.xlsx','Letters Issued');};

build();
var _navPN=nav;nav=function(id,btn){build();var r=_navPN.apply(this,arguments);if(id==='phdnotices')pnOpen();return r;};
})();
