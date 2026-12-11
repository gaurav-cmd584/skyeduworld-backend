/* saas_ui.js - subscription, branding, security, calendar, duplicate alert and balance fixes.
   Loaded after the main script in index.html; it extends existing functions by wrapping them. */
(function(){
'use strict';
var $=function(id){return document.getElementById(id);};
var MOD_NAV={leads:['leads'],accounts:['accounts','expenses','wallets'],khata:['khata'],commission:['associates','references'],partner_portal:['partners'],
  upi:['payverify'],reminders:['reminders'],documents:['docs-issued','docs-uploaded','docpend'],phd:['guides','phdext','phdtopics','phdnotices'],reports:['reports'],calendar:['calendar']};
function hasMod(m){var u=currentUser||{};return !u.modules||u.modules.indexOf(m)!==-1;}
function isOwner(){return isSA()&&!(currentUser&&currentUser.impersonating);}
function inr(n){return '₹'+(Number(n)||0).toLocaleString('en-IN',{maximumFractionDigits:2});}
function d10(x){return String(x||'').slice(0,10);}
function el(html){var t=document.createElement('div');t.innerHTML=html.trim();return t.firstChild;}
function modal(id,title,body,footer,width){
  var m=$(id);if(m)m.remove();
  m=el('<div class="modal-bg" id="'+id+'"><div class="modal" style="max-width:'+(width||620)+'px"><div class="modal-hd"><div class="modal-title">'+title+'</div><button class="mcls" onclick="closeM(\''+id+'\')">&#10005;</button></div><div class="sx-body">'+body+'</div>'+(footer?'<div class="form-footer">'+footer+'</div>':'')+'</div></div>');
  document.body.appendChild(m);openM(id);return m;
}

/* ------------------------------------------------------------------ styles */
document.head.appendChild(el('<style>'+
'.tag.tb{background:#E0F2FE;color:#075985}.sx-body{padding:16px 18px;max-height:72vh;overflow:auto}a.btn{text-decoration:none}#ft-bulk .btn{margin-left:0}'+
'.sx-banner{display:flex;gap:10px;align-items:center;padding:10px 14px;border-radius:10px;margin-bottom:14px;font-size:13px;font-weight:600}'+
'.sx-banner .btn{margin-left:auto}.sx-red{background:#FFF1F2;color:#9F1239;border:1px solid #FECDD3}.sx-gold{background:#FFFBEB;color:#92400E;border:1px solid #FDE68A}.sx-blue{background:#EFF6FF;color:#1E40AF;border:1px solid #BFDBFE}'+
'.sx-meter{height:7px;background:var(--slate-lt,#F1F5F9);border-radius:99px;overflow:hidden;margin-top:4px}.sx-meter>div{height:100%;background:var(--sky);border-radius:99px}'+
'.sx-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}.sx-k{font-size:11px;color:var(--slate);text-transform:uppercase;letter-spacing:.03em}.sx-v{font-size:15px;font-weight:700;color:var(--ink)}'+
'.sx-chips{display:flex;flex-wrap:wrap;gap:6px}.sx-chip{font-size:11.5px;padding:3px 9px;border-radius:99px;background:var(--slate-lt,#F1F5F9);color:var(--slate)}.sx-chip.on{background:#ECFDF5;color:#047857}'+
'.sx-mods{display:grid;grid-template-columns:1fr 1fr;gap:6px;font-size:12.5px}.sx-step{display:flex;gap:10px;align-items:center;padding:10px 12px;border:1px solid var(--bd);border-radius:10px;margin-bottom:8px}'+
'.sx-step .ok{width:22px;height:22px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:12px;background:var(--slate-lt,#F1F5F9);color:var(--slate)}.sx-step.done .ok{background:#10B981;color:#fff}'+
'.sx-step .btn{margin-left:auto}.sx-dup{margin:0 0 12px;padding:10px 14px;border-radius:10px;background:#FFFBEB;border:1px solid #FDE68A;font-size:12.5px;color:#92400E}'+
'.sx-dup a{color:var(--sky);font-weight:700;cursor:pointer}.sx-otp{letter-spacing:8px;font-size:22px;text-align:center;font-weight:700}'+
'.cal-hd{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:12px 16px;border-bottom:1px solid var(--bd)}.cal-hd .cal-m{font-size:16px;font-weight:700;min-width:160px}'+
'.cal-grid{display:grid;grid-template-columns:repeat(7,1fr);border-left:1px solid var(--bd)}.cal-dow{font-size:11px;font-weight:700;color:var(--slate);padding:6px 8px;border-right:1px solid var(--bd);border-bottom:1px solid var(--bd);background:var(--slate-lt,#F8FAFC)}'+
'.cal-day{min-height:104px;border-right:1px solid var(--bd);border-bottom:1px solid var(--bd);padding:4px 5px;cursor:pointer;overflow:hidden}.cal-day:hover{background:#F8FAFC}.cal-day.out{background:#FAFAFA;color:#CBD5E1}.cal-day.today .cal-n{background:var(--sky);color:#fff}'+
'.cal-day.sel{outline:2px solid var(--sky);outline-offset:-2px}.cal-n{display:inline-block;font-size:11.5px;font-weight:700;min-width:22px;text-align:center;border-radius:99px;padding:1px 4px}'+
'.cal-ev{font-size:10.5px;padding:2px 5px;border-radius:4px;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;border-left:3px solid}'+
'.cal-followup{background:#EFF6FF;border-color:#3B82F6;color:#1E3A8A}.cal-lead{background:#F5F3FF;border-color:#8B5CF6;color:#4C1D95}.cal-fee{background:#ECFDF5;border-color:#10B981;color:#064E3B}.cal-university{background:#FFF7ED;border-color:#F97316;color:#7C2D12}'+
'.cal-more{font-size:10.5px;color:var(--slate);margin-top:2px}.cal-list .cal-ev{font-size:12.5px;padding:8px 10px;white-space:normal;margin:0 0 6px;cursor:pointer}'+
'.cal-legend{display:flex;gap:10px;flex-wrap:wrap;font-size:12px}.cal-legend label{display:flex;gap:5px;align-items:center;cursor:pointer}'+
'@media(max-width:700px){.cal-day{min-height:62px}.cal-ev{display:none}.cal-day.has::after{content:"";display:block;width:6px;height:6px;border-radius:50%;background:var(--sky);margin:4px auto}}'+
'</style>'));

/* ------------------------------------------------------------------ skip background calls to modules outside the plan */
var MOD_API={leads:['/leads','/analytics/funnel'],accounts:['/accounts','/expenses','/health','/wallets','/balance'],khata:['/parties','/party-payments','/universities/bulk-payment','/universities/open-fees'],
  commission:['/associates','/references'],partner_portal:['/partners'],upi:['/payment-requests'],reminders:['/reminders','/email-log'],reports:['/reports'],calendar:['/calendar']};
function blockedMod(path){if(!currentUser||!currentUser.modules||isSA())return null;var p=String(path||'').split('?')[0];
  for(var m in MOD_API){if(MOD_API[m].some(function(x){return p===x||p.indexOf(x+'/')===0||p.indexOf(x+'?')===0;}))return hasMod(m)?null:m;}return null;}
var _apiS=api;
api=async function(method,path){if(method==='GET'&&blockedMod(path))return /count|overview|summary|pnl|check/.test(path)?{}:[];return _apiS.apply(this,arguments);};

/* ------------------------------------------------------------------ friendlier messages */
var _toast=toast,_lastPlanMsg=0;
toast=function(msg,type){
  msg=String(msg||'');
  if(/not included in your plan/.test(msg)){if(Date.now()-_lastPlanMsg<8000)return;_lastPlanMsg=Date.now();}
  msg=msg.replace('Please contact Sky Eduworld to renew.','Renew it from Settings › My Subscription.');
  return _toast.call(this,msg,type);
};

/* ------------------------------------------------------------------ login: client code + two-step code */
var _loginWired=false;
function wireLogin(){
  if(_loginWired||!$('l-user'))return;_loginWired=true;
  var params=new URLSearchParams(location.search),code=params.get('c')||'';
  try{if(!code)code=localStorage.getItem('sx_client_code')||'';}catch(e){}
  if(!$('l-code')){var lbl=$('l-user').previousElementSibling;var wrap=el('<div><label class="lbl">Client Code</label><input class="inp" type="text" id="l-code" style="text-transform:uppercase"></div>');lbl.parentNode.insertBefore(wrap,lbl);}
  $('l-code').value=code;
  $('l-code').addEventListener('keydown',function(e){if(e.key==='Enter')$('l-pass').focus();});
  setStudentLink(code);
  $('l-code').addEventListener('change',function(){var c=this.value.trim();setStudentLink(c);if(c)loadLoginBrand(c);});
  var otp=el('<div id="l-otp-wrap" style="display:none"><label class="lbl">Sign-in code <span class="cm" id="l-otp-to" style="font-weight:400"></span></label><input class="inp sx-otp" id="l-otp" inputmode="numeric" maxlength="6" autocomplete="one-time-code"><button class="btn-login" id="l-otp-btn" onclick="verifyLoginOtp()">Verify</button><p style="text-align:center;margin-top:8px;font-size:12px"><a href="#" onclick="cancelLoginOtp();return false" style="color:#1A6CF6">Back to sign in</a></p></div>');
  $('l-btn').parentNode.insertBefore(otp,$('l-btn').nextSibling);
  $('l-otp').addEventListener('keydown',function(e){if(e.key==='Enter')verifyLoginOtp();});
  if(code)loadLoginBrand(code);
}
function setStudentLink(code){var a=$('l-student-link');if(a)a.href='/student-portal'+(code?'?c='+encodeURIComponent(code.toUpperCase()):'');}
async function loadLoginBrand(code){
  try{var r=await fetch('/api/public/branding?c='+encodeURIComponent(code));var b=await r.json();if(!b||!b.name)return;
    var h=document.querySelector('.l-logo h1');if(h)h.textContent=b.name;document.title=b.name;
    if(b.logo_url){var ic=document.querySelector('.l-icon');if(ic)ic.innerHTML='<img src="'+escH(b.logo_url)+'" style="width:100%;height:100%;object-fit:contain;border-radius:inherit" alt="">';}
    if(b.brand_color)setBrandColor(b.brand_color);
  }catch(e){}
}
var _otpToken=null;
function loginView(step){
  ['l-code','l-user','l-pass'].forEach(function(id){var x=$(id);if(x){x.style.display=step==='otp'?'none':'';var l=x.previousElementSibling;if(l&&l.classList.contains('lbl'))l.style.display=step==='otp'?'none':'';}});
  var lc=$('l-code');if(lc&&lc.parentNode)lc.parentNode.style.display=step==='otp'?'none':'';
  document.querySelectorAll('.l-or,.l-links').forEach(function(x){x.style.display=step==='otp'?'none':'';});
  $('l-btn').style.display=step==='otp'?'none':'';$('l-otp-wrap').style.display=step==='otp'?'':'none';
}
window.cancelLoginOtp=function(){_otpToken=null;loginView('pass');};
async function finishLogin(data){
  currentUser=data.user;csrfToken=data.csrf_token||null;
  Object.keys(localStorage).filter(function(k){return k.startsWith('user_perms_');}).forEach(function(k){localStorage.removeItem(k);});
  $('sb-av').textContent=ini(currentUser.full_name);$('sb-name').textContent=currentUser.full_name;$('sb-role').textContent=currentUser.role;
  var cpw=$('cp-whoami');if(cpw)cpw.textContent='Signed in as '+currentUser.full_name+' ('+currentUser.role+', username: '+currentUser.username+')';
  applyTenantBrand();showSubscriptionNotice();applyPermsPhase2();
  $('login-screen').style.display='none';$('app').style.display='block';
  if($('l-otp'))$('l-otp').value='';loginView('pass');
  await initApp();await preloadPeopleForReports();
}
doLogin=async function(){
  var code=($('l-code')&&$('l-code').value||'').trim(),u=$('l-user').value.trim(),p=$('l-pass').value;
  var err=$('l-err');err.style.display='none';
  if(!u&&!code){err.textContent='Enter your client code or username';err.style.display='block';return;}
  if(!p){err.textContent='Enter your password';err.style.display='block';return;}
  var btn=$('l-btn');btn.disabled=true;btn.textContent='Signing in…';
  var r,data={};
  try{r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({client_code:code,username:u,password:p})});data=await r.json().catch(function(){return {};});}
  catch(e){r={ok:false};data={error:'Could not reach the server. Check your internet connection.'};}
  btn.disabled=false;btn.textContent='Login';
  if(!r.ok){err.textContent=data.error||'Incorrect username or password';err.style.display='block';return;}
  try{localStorage.setItem('sx_client_code',code);}catch(e){}
  if(data.otp_required){_otpToken=data.otp_token;$('l-otp-to').textContent=data.sent_to?'(sent to '+data.sent_to+')':'';loginView('otp');setTimeout(function(){$('l-otp').focus();},50);return;}
  await finishLogin(data);
};
window.verifyLoginOtp=async function(){
  var err=$('l-err');err.style.display='none';var b=$('l-otp-btn');b.disabled=true;
  var r=await fetch('/api/login/verify-otp',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({otp_token:_otpToken,code:$('l-otp').value})});
  var data=await r.json().catch(function(){return {};});b.disabled=false;
  if(!r.ok){err.textContent=data.error||'Incorrect code';err.style.display='block';if(r.status!==401||/expired|again/.test(data.error||''))cancelLoginOtp();return;}
  await finishLogin(data);
};
var _logout=doLogout;doLogout=async function(){window._dashAnn=null;var da=$('sx-dash-ann');if(da)da.innerHTML='';await _logout.apply(this,arguments);removeBanners();_afterDone=null;setBrandColor(null);};

/* ------------------------------------------------------------------ branding, modules, banners */
var _origSky=null;
function setBrandColor(c){
  var root=document.documentElement;
  if(_origSky===null)_origSky=getComputedStyle(root).getPropertyValue('--sky');
  if(!c){root.style.removeProperty('--sky');root.style.removeProperty('--sky-dk');return;}
  root.style.setProperty('--sky',c);root.style.setProperty('--sky-dk',c);
}
function applyModules(){
  if(!currentUser)return;
  Object.keys(MOD_NAV).forEach(function(m){
    var on=hasMod(m);
    MOD_NAV[m].forEach(function(view){
      document.querySelectorAll('.nv[onclick*="nav(\''+view+'\'"]').forEach(function(b){if(!on){b.style.display='none';b.dataset.modOff='1';}else if(b.dataset.modOff){b.style.display='';delete b.dataset.modOff;}});
    });
  });
  var ft=$('nav-feetypes');
}
function removeBanners(){var b=$('sx-banners');if(b)b.innerHTML='';}
function renderBanners(){
  var host=$('sx-banners');
  if(!host){var main=$('view-dashboard');if(!main)return;host=el('<div id="sx-banners"></div>');main.parentNode.insertBefore(host,main.parentNode.firstChild);}
  var u=currentUser||{},h='';
  if(!isOwner()&&u.expired)h+='<div class="sx-banner sx-red">Your subscription has expired. You can view your data, but changes are paused until you renew.<button class="btn btn-p btn-sm" onclick="openMySubscription()">Renew now</button></div>';
  else if(!isOwner()&&u.trial_days_left!==null&&u.trial_days_left!==undefined)h+='<div class="sx-banner sx-gold">Free trial: '+Math.max(u.trial_days_left,0)+' day(s) left.<button class="btn btn-g btn-sm" onclick="openMySubscription()">View plans</button></div>';
  else if(!isOwner()&&u.unpaid_invoices&&isAdm())h+='<div class="sx-banner sx-blue">You have '+u.unpaid_invoices+' unpaid subscription invoice(s).<button class="btn btn-g btn-sm" onclick="openMySubscription()">Open</button></div>';
  host.innerHTML=h;
}
showSubscriptionNotice=function(){
  if(!currentUser||isSA())return;var d=currentUser.subscription_days_left;
  if(d!==null&&d!==undefined&&d>=0&&d<=7&&!currentUser.expired)toast('Your subscription ends in '+d+' day(s). Renew it from Settings › My Subscription.','er');
};
var _brand=applyTenantBrand;
applyTenantBrand=function(){
  _brand.apply(this,arguments);
  var u=currentUser||{};
  setBrandColor(u.brand_color||null);
  var logo=u.tenant&&u.tenant.logo_url,ic=document.querySelector('.sb-icon');
  if(ic){if(!ic.dataset.orig)ic.dataset.orig=ic.innerHTML;ic.innerHTML=logo?'<img src="'+escH(logo)+'" alt="" style="width:100%;height:100%;object-fit:contain;border-radius:inherit">':ic.dataset.orig;}
  document.title=(tenantName()||'Management System')+' · Management System';
  applyModules();renderBanners();afterLogin();
};
var _ap=applyPermsPhase2;applyPermsPhase2=function(){_ap.apply(this,arguments);applyModules();};

var _afterDone=null,_idleTimer=null;
function afterLogin(){
  var u=currentUser;if(!u||_afterDone===u.id+'|'+u.tenant_id)return;_afterDone=u.id+'|'+u.tenant_id;
  setTimeout(function(){
    if(u.terms_required)showTerms();
    else if(u.needs_onboarding&&!u.impersonating)openOnboarding();
  },600);
  setupIdle(u.idle_timeout_min||0);
  loadDashAnnouncements(true);
  try{if(sessionStorage.getItem('sx_daily')!==new Date().toDateString()){sessionStorage.setItem('sx_daily',new Date().toDateString());api('POST','/subscription/daily',{});}}catch(e){}
}
function setupIdle(mins){
  ['mousemove','keydown','click','touchstart','scroll'].forEach(function(ev){document.removeEventListener(ev,bump,true);});
  if(_idleTimer){clearTimeout(_idleTimer);_idleTimer=null;}
  if(!mins||isSA())return;
  function bump(){if(_idleTimer)clearTimeout(_idleTimer);_idleTimer=setTimeout(async function(){await doLogout();var e=$('l-err');if(e){e.textContent='You were signed out after '+mins+' minutes of inactivity.';e.style.display='block';}},mins*60000);}
  window._sxBump=bump;
  ['mousemove','keydown','click','touchstart','scroll'].forEach(function(ev){document.addEventListener(ev,bump,true);});bump();
}
function bump(){if(window._sxBump)window._sxBump();}

/* ------------------------------------------------------------------ terms + onboarding */
async function showTerms(){
  var t=await api('GET','/terms');if(!t||!t.text)return;
  var m=modal('m-terms','Terms of Service','<div class="cm" style="margin-bottom:8px">From '+escH(t.by||'your software provider')+'</div><div style="white-space:pre-wrap;font-size:13px;line-height:1.6;border:1px solid var(--bd);border-radius:10px;padding:14px;max-height:50vh;overflow:auto">'+escH(t.text)+'</div><label class="chk" style="margin-top:12px"><input type="checkbox" id="terms-ok"> I have read and accept these terms</label>',
    '<button class="btn btn-g" onclick="doLogout()">Sign out</button><button class="btn btn-p" onclick="acceptTerms()">Accept and continue</button>',640);
  m.querySelector('.mcls').style.display='none';
}
window.acceptTerms=async function(){if(!$('terms-ok').checked){toast('Tick the box to accept the terms','er');return;}
  var r=await api('POST','/terms',{});if(r&&r.success){currentUser.terms_required=false;closeM('m-terms');if(currentUser.needs_onboarding)openOnboarding();}};
var STEP_GO={profile:function(){nav('settings',navBtn('settings'));},universities:function(){nav('universities',navBtn('universities'));},masters:function(){nav('masters',navBtn('masters'));},
  staff:function(){nav('settings',navBtn('settings'));setTimeout(function(){openM('m-user');},300);},students:function(){nav('addstudent',navBtn('addstudent'));},payments:function(){nav('settings',navBtn('settings'));}};
function navBtn(v){return document.querySelector('.nv[onclick*="nav(\''+v+'\'"]');}
window.openOnboarding=async function(){
  var s=await api('GET','/onboarding');if(!s)return;
  var body='<p style="margin:0 0 12px;font-size:13.5px">Welcome! Complete these steps to set up your account. You can come back to this list from Settings.</p>'+
    '<div class="sx-meter" style="margin-bottom:14px"><div style="width:'+Math.round(s.done*100/s.total)+'%"></div></div>'+
    s.steps.map(function(x){return '<div class="sx-step'+(x.done?' done':'')+'"><span class="ok">'+(x.done?'&#10003;':'')+'</span><span>'+escH(x.title)+'</span><button class="btn btn-g btn-sm" onclick="closeM(\'m-onb\');onbGo(\''+x.key+'\')">'+(x.done?'Review':'Open')+'</button></div>';}).join('');
  modal('m-onb','Set up your account ('+s.done+'/'+s.total+')',body,'<button class="btn btn-g" onclick="closeM(\'m-onb\')">Later</button><button class="btn btn-p" onclick="finishOnboarding()">Finish setup</button>',560);
};
window.onbGo=function(k){(STEP_GO[k]||function(){})();};
window.finishOnboarding=async function(){var r=await api('POST','/onboarding',{});if(r&&r.success){currentUser.needs_onboarding=false;closeM('m-onb');toast('Setup complete','ok');}};

/* ------------------------------------------------------------------ calendar */
var CAL={y:0,m:0,sel:null,events:[],types:{followup:true,lead:true,fee:true,university:true}};
var CAL_LBL={followup:'Follow-ups',lead:'Lead call-backs',fee:'Fee instalments due',university:'University fees to pay'};
function iso(d){return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');}
function buildCalendar(){
  if($('view-calendar'))return;
  var anchor=$('view-settings');if(!anchor)return;
  var v=el('<div class="view" id="view-calendar"><div class="card"><div class="cal-hd"><button class="btn btn-g btn-sm" onclick="calMove(-1)" aria-label="Previous month">&#8249;</button><div class="cal-m" id="cal-title"></div><button class="btn btn-g btn-sm" onclick="calMove(1)" aria-label="Next month">&#8250;</button><button class="btn btn-g btn-sm" onclick="calMove(0)">Today</button><div class="cal-legend" id="cal-legend" style="margin-left:auto"></div></div><div class="cal-grid" id="cal-grid"></div></div><div class="card" style="margin-top:14px"><div class="card-hd"><div><div class="card-title" id="cal-day-title">Selected day</div><div class="card-sub">Click an entry to open it</div></div></div><div class="cal-list" id="cal-list" style="padding:14px 16px"></div></div></div>');
  anchor.parentNode.insertBefore(v,anchor);
  var fb=navBtn('followups');
  if(fb&&!navBtn('calendar')){var b=el('<button class="nv" onclick="nav(\'calendar\',this)"><span class="ni"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/><path d="M8 14h.01M12 14h.01M16 14h.01M8 18h.01M12 18h.01"/></svg></span>Calendar</button>');fb.parentNode.insertBefore(b,fb);}
  $('cal-legend').innerHTML=Object.keys(CAL_LBL).map(function(k){return '<label><input type="checkbox" '+(CAL.types[k]?'checked':'')+' onchange="calToggle(\''+k+'\',this.checked)"><span class="cal-ev cal-'+k+'" style="margin:0">'+CAL_LBL[k]+'</span></label>';}).join('');
}
window.calToggle=function(k,on){CAL.types[k]=on;renderCal();};
window.calMove=function(n){if(!n){var t=new Date();CAL.y=t.getFullYear();CAL.m=t.getMonth();CAL.sel=iso(t);}else{CAL.m+=n;if(CAL.m<0){CAL.m=11;CAL.y--;}if(CAL.m>11){CAL.m=0;CAL.y++;}}loadCal();};
async function loadCal(){
  if(!CAL.y){var t=new Date();CAL.y=t.getFullYear();CAL.m=t.getMonth();CAL.sel=iso(t);}
  var first=new Date(CAL.y,CAL.m,1),start=new Date(first);start.setDate(1-((first.getDay()+6)%7));
  var end=new Date(start);end.setDate(start.getDate()+41);
  $('cal-title').textContent=first.toLocaleDateString('en-IN',{month:'long',year:'numeric'});
  $('cal-grid').innerHTML='<div style="grid-column:1/8;padding:30px;text-align:center" class="cm">Loading…</div>';
  var r=await api('GET','/calendar?from='+iso(start)+'&to='+iso(end));
  CAL.events=(r&&r.events)||[];CAL.start=start;renderCal();
}
function renderCal(){
  var by={};CAL.events.forEach(function(e,i){e._i=i;if(!CAL.types[e.type])return;(by[e.date]=by[e.date]||[]).push(e);});
  var h=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(function(d){return '<div class="cal-dow">'+d+'</div>';}).join(''),today=iso(new Date());
  for(var i=0;i<42;i++){var d=new Date(CAL.start);d.setDate(CAL.start.getDate()+i);var k=iso(d),list=by[k]||[];
    h+='<div class="cal-day'+(d.getMonth()!==CAL.m?' out':'')+(k===today?' today':'')+(k===CAL.sel?' sel':'')+(list.length?' has':'')+'" onclick="calSelect(\''+k+'\')"><span class="cal-n">'+d.getDate()+'</span>'+
      list.slice(0,3).map(function(e){return '<div class="cal-ev cal-'+e.type+'" title="'+escH(e.title+' - '+e.detail)+'">'+escH(e.title)+'</div>';}).join('')+(list.length>3?'<div class="cal-more">+'+(list.length-3)+' more</div>':'')+'</div>';}
  $('cal-grid').innerHTML=h;renderCalDay(by);
}
window.calSelect=function(k){CAL.sel=k;renderCal();};
function renderCalDay(by){
  var list=(by[CAL.sel]||[]);$('cal-day-title').textContent=CAL.sel?fmtDay(CAL.sel)+' · '+list.length+' item(s)':'Selected day';
  $('cal-list').innerHTML=list.length?list.map(function(e){return '<div class="cal-ev cal-'+e.type+'" onclick="calOpen('+e._i+')"><b>'+escH(e.title)+'</b> <span style="opacity:.75">· '+escH(CAL_LBL[e.type])+'</span><br>'+escH(e.detail||'')+'</div>';}).join(''):'<div class="cm">Nothing scheduled.</div>';
}
window.calOpen=function(i){var e=CAL.events[i];if(!e)return;
  if(e.student_id&&e.type!=='university'){showStudentDetail(e.student_id);return;}
  if(e.type==='lead'||e.lead_id){nav('leads',navBtn('leads'));return;}
  if(e.type==='university'){nav('accounts',navBtn('accounts'));return;}};

/* ------------------------------------------------------------------ nav hook */
var _navS=nav;
nav=function(id,btn){
  if(id==='calendar'){
    if(!hasMod('calendar')){toast('Calendar is not included in your plan.','er');return;}
    _navS('dashboard',null);document.querySelectorAll('.view').forEach(function(x){x.classList.remove('active');});$('view-calendar').classList.add('active');
    document.querySelectorAll('.nv').forEach(function(n){n.classList.remove('active');});if(btn)btn.classList.add('active');
    $('pg-title').textContent='Calendar';$('pg-bc').innerHTML='<span class="pg-bc-home" onclick="nav(\'dashboard\',null)">'+escH(tenantName())+'</span> › Calendar';
    loadCal();return;}
  var r=_navS.apply(this,arguments);
  if(id==='tenants'&&isOwner())setTimeout(loadOwnerOverview,50);
  return r;
};

/* ------------------------------------------------------------------ settings cards */
function card(id,title,sub,body,acts){return '<div class="card" id="'+id+'"><div class="card-hd"><div><div class="card-title">'+title+'</div>'+(sub?'<div class="card-sub">'+sub+'</div>':'')+'</div>'+(acts||'')+'</div>'+body+'</div>';}
function buildSettingsCards(){
  var anchor=$('company-card');if(!anchor||$('sx-sub-card'))return;
  var host=anchor.parentNode;
  var html=card('sx-link-card','Student Registration Link','Share this link with students to register and sign in','<div style="padding:14px 18px;display:flex;gap:16px;align-items:center;flex-wrap:wrap"><div id="sx-link-qr" style="width:120px"></div><div style="flex:1;min-width:220px"><input class="fi" id="sx-link" readonly onclick="this.select()"><div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap"><button class="btn btn-p btn-sm" onclick="navigator.clipboard.writeText(v(\'sx-link\'));toast(\'Link copied\',\'ok\')">Copy Link</button><a class="btn btn-wa btn-sm" id="sx-link-wa" target="_blank">Share on WhatsApp</a><a class="btn btn-g btn-sm" id="sx-link-open" target="_blank">Open</a></div><div class="cm" style="margin-top:8px">Students who register here appear under Unregistered Students. For students you add yourself, open the student and use Portal Login.</div></div></div>')+
    card('sx-sub-card','My Subscription','Plan, validity, usage and invoices','<div id="sx-sub-body" style="padding:16px 18px"></div>')+
    card('sx-brand-card','Branding & Billing Details','Shown on your portals and on subscription invoices','<div class="form-grid"><div class="fg"><label class="fl">Brand Colour</label><input class="fi" type="color" id="sx-color" style="height:38px;padding:3px"></div><div class="fg"><label class="fl">Logo URL <span class="tip" data-tip="A public image link (https://...). Shown in the sidebar, Student Portal and Partner Portal.">i</span></label><input class="fi" id="sx-logo"></div><div class="fg full"><label class="fl">Billing Address</label><textarea class="ft" id="sx-baddr" style="min-height:52px"></textarea></div><div class="fg"><label class="fl">Billing Email</label><input class="fi" id="sx-bemail" type="email"></div><div class="fg"><label class="fl">GSTIN (optional)</label><input class="fi" id="sx-gstin" maxlength="15" style="text-transform:uppercase"></div></div><div class="form-footer"><button class="btn btn-g" onclick="openOnboarding()">Setup checklist</button><button class="btn btn-p" onclick="saveBrand()">Save</button></div>')+
    card('sx-sec-card','Security','Sign-in protection for this account','<div style="padding:14px 18px"><div id="sx-sec-warn"></div><label class="chk"><input type="checkbox" id="sx-2fa"> Admins must enter an email code at every sign-in <span class="tip" data-tip="A 6-digit code is emailed to the admin. Each admin needs an email address below, and email sending must be set up.">i</span></label><div class="form-grid" style="padding:10px 0 0"><div class="fg"><label class="fl">Minimum password length</label><input class="fi" type="number" id="sx-pwlen" min="6" max="32"></div><div class="fg"><label class="fl">Sign out after inactivity (minutes) <span class="tip" data-tip="0 keeps users signed in. 30 is a good value for shared office computers.">i</span></label><input class="fi" type="number" id="sx-idle" min="0" max="720"></div></div><div style="font-size:12px;font-weight:700;margin:12px 0 6px">Staff emails for sign-in codes</div><div class="tw"><table><thead><tr><th>User</th><th>Role</th><th>Email</th><th>Email code</th><th></th></tr></thead><tbody id="sx-uemail"></tbody></table></div></div><div class="form-footer"><button class="btn btn-p" onclick="saveSecurity()">Save Security</button></div>')+
    card('sx-myacc-card','My Sign-in','Your email and two-step sign-in','<div class="form-grid"><div class="fg full"><label class="fl">My Email</label><input class="fi" id="sx-myemail" type="email"></div><div class="fg full"><label class="chk"><input type="checkbox" id="sx-my2fa"> Ask me for an email code when I sign in</label></div></div><div class="form-footer"><button class="btn btn-p" onclick="saveMyEmail()">Save</button></div>')+
    card('sx-plat-card','Platform Settings (Owner)','Your business details for subscription invoices, GST and Terms','<div class="form-grid"><div class="fg"><label class="fl">Business Name</label><input class="fi" id="ps-biz_name"></div><div class="fg"><label class="fl">Phone</label><input class="fi" id="ps-biz_phone"></div><div class="fg"><label class="fl">Email</label><input class="fi" id="ps-biz_email"></div><div class="fg"><label class="fl">Invoice Prefix</label><input class="fi" id="ps-invoice_prefix"></div><div class="fg full"><label class="fl">Address</label><textarea class="ft" id="ps-biz_address" style="min-height:50px"></textarea></div><div class="fg full"><label class="chk"><input type="checkbox" id="ps-gst_enabled" onchange="gstUI()"> Charge GST on subscription invoices <span class="tip" data-tip="Keep this off until you have GST registration. Turning it on adds GST to new invoices only.">i</span></label></div><div class="fg sx-gst"><label class="fl">Your GSTIN</label><input class="fi" id="ps-gstin" maxlength="15" style="text-transform:uppercase"></div><div class="fg sx-gst"><label class="fl">GST Rate (%)</label><input class="fi" type="number" id="ps-gst_rate"></div><div class="fg"><label class="fl">UPI ID (clients pay here)</label><input class="fi" id="ps-upi_id"></div><div class="fg"><label class="fl">UPI Payee Name</label><input class="fi" id="ps-upi_name"></div><div class="fg full"><label class="fl">Bank Details (printed on invoices)</label><textarea class="ft" id="ps-bank_details" style="min-height:50px"></textarea></div><div class="fg"><label class="fl">Free Trial Days</label><input class="fi" type="number" id="ps-trial_days"></div><div class="fg"><label class="fl">Auto renewal invoice (days before expiry)</label><input class="fi" type="number" id="ps-renewal_invoice_days"></div><div class="fg full"><label class="fl">Terms of Service <span class="tip" data-tip="When you change this text every client user is asked to accept it again at next sign-in. Leave blank to skip.">i</span></label><textarea class="ft" id="ps-terms_text" style="min-height:90px"></textarea></div></div><div class="form-footer"><button class="btn btn-p" onclick="savePlatform()">Save Platform Settings</button></div>')+
    card('sx-plans-card','Subscription Plans (Owner)','Limits and modules for each plan','<div class="tw"><table><thead><tr><th>Plan</th><th>Monthly</th><th>Yearly</th><th>Students</th><th>Users</th><th>Storage</th><th>Modules</th><th>Clients</th><th></th></tr></thead><tbody id="sx-plans"></tbody></table></div>','<button class="btn btn-p btn-sm" onclick="editPlan()">+ Plan</button>');
  var tmp=document.createElement('div');tmp.innerHTML=html;
  while(tmp.firstChild)host.insertBefore(tmp.firstChild,anchor);
}
var _ls=loadSettings;
loadSettings=async function(){
  var r=await _ls.apply(this,arguments);buildSettingsCards();
  var adm=isAdm(),own=isOwner();
  $('sx-link-card').style.display=(adm&&hasMod('student_portal'))?'':'none';
  $('sx-sub-card').style.display=(!own&&adm)?'':'none';
  $('sx-brand-card').style.display=adm?'':'none';$('sx-sec-card').style.display=adm?'':'none';
  $('sx-plat-card').style.display=own?'':'none';$('sx-plans-card').style.display=own?'':'none';
  if(!own&&adm)loadMySub();
  if(adm){loadBrand();loadSecurity();}
  loadMyEmail();
  if(own){loadPlatform();loadPlans();}
  return r;
};
window.openMySubscription=function(){nav('settings',navBtn('settings'));setTimeout(function(){var c=$('sx-sub-card');if(c)c.scrollIntoView({behavior:'smooth'});},400);};

/* My Subscription */
var _sub=null;
async function loadMySub(){
  var s=await api('GET','/subscription');if(!s)return;_sub=s;
  var lim=s.limits||{},us=s.usage||{};
  function meter(lbl,used,max,unit){var pct=max?Math.min(100,Math.round(used*100/max)):0;return '<div><div class="sx-k">'+lbl+'</div><div class="sx-v">'+used+(unit||'')+' <span class="cm" style="font-weight:400">/ '+(max?max+(unit||''):'Unlimited')+'</span></div>'+(max?'<div class="sx-meter"><div style="width:'+pct+'%;'+(pct>=90?'background:var(--rose)':'')+'"></div></div>':'')+'</div>';}
  var stTag={Active:'tgr',Trial:'tg',Expired:'tr'}[s.status]||'tsl';
  var invRows=(s.invoices||[]).map(function(i){return '<tr><td>'+escH(i.invoice_no)+'</td><td>'+fmtDay(d10(i.invoice_date))+'</td><td class="cm">'+fmtDay(d10(i.period_from))+' – '+fmtDay(d10(i.period_to))+'</td><td class="cmo">'+inr(i.total)+'</td><td><span class="tag '+(i.status==='Paid'?'tgr':'tg')+'">'+escH(i.status)+'</span></td><td style="white-space:nowrap"><a class="btn btn-g btn-sm" target="_blank" href="/api/subscription/invoices/'+i.id+'/print">Print</a>'+(i.status==='Unpaid'?' <button class="btn btn-p btn-sm" onclick="paySubInvoice('+i.id+')">Pay</button>':'')+'</td></tr>';}).join('')||'<tr><td colspan="6" class="cm" style="text-align:center;padding:14px">No invoices yet</td></tr>';
  var payRows=(s.payments||[]).map(function(p){return '<tr><td>'+fmtDay(d10(p.pay_date))+'</td><td>'+escH(p.utr)+'</td><td class="cmo">'+inr(p.amount)+'</td><td><span class="tag '+({Approved:'tgr',Rejected:'tr'}[p.status]||'tg')+'">'+escH(p.status)+'</span>'+(p.remarks?'<div class="cm">'+escH(p.remarks)+'</div>':'')+'</td></tr>';}).join('');
  $('sx-sub-body').innerHTML='<div class="sx-grid" style="margin-bottom:14px"><div><div class="sx-k">Plan</div><div class="sx-v">'+escH(s.plan||'Custom')+'</div></div><div><div class="sx-k">Status</div><div class="sx-v"><span class="tag '+stTag+'">'+escH(s.status)+'</span></div></div><div><div class="sx-k">Valid till</div><div class="sx-v">'+(s.subscription_end?fmtDay(d10(s.subscription_end)):'—')+'</div>'+(s.days_left!==null&&s.days_left!==undefined?'<div class="cm">'+(s.days_left>=0?s.days_left+' day(s) left':'Ended '+(-s.days_left)+' day(s) ago')+'</div>':'')+'</div><div><div class="sx-k">Client Code</div><div class="sx-v">'+escH(s.client_code||'—')+'</div></div></div>'+
    '<div class="sx-grid" style="margin-bottom:14px">'+meter('Students',us.students||0,lim.students)+meter('Users',us.users||0,lim.users)+meter('Storage',us.storage_mb||0,lim.storage_mb,' MB')+'</div>'+
    '<div class="sx-k" style="margin-bottom:6px">Modules</div><div class="sx-chips" style="margin-bottom:16px">'+Object.keys(s.all_modules||{}).map(function(k){var on=(s.modules||[]).indexOf(k)!==-1;return '<span class="sx-chip'+(on?' on':'')+'" title="'+(on?'Included':'Not in your plan')+'">'+(on?'&#10003; ':'')+escH(s.all_modules[k])+'</span>';}).join('')+'</div>'+
    '<div class="sx-k" style="margin-bottom:6px">Invoices</div><div class="tw" style="margin-bottom:14px"><table><thead><tr><th>No.</th><th>Date</th><th>Period</th><th>Amount</th><th>Status</th><th></th></tr></thead><tbody>'+invRows+'</tbody></table></div>'+
    (payRows?'<div class="sx-k" style="margin-bottom:6px">Payments submitted</div><div class="tw" style="margin-bottom:14px"><table><thead><tr><th>Paid on</th><th>UTR</th><th>Amount</th><th>Status</th></tr></thead><tbody>'+payRows+'</tbody></table></div>':'')+
    '<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;border-top:1px solid var(--bd);padding-top:12px"><span class="cm">'+(s.closure_requested_at?'Account closure requested on '+fmtDay(d10(s.closure_requested_at))+'. Your provider will contact you.':'Need to stop using the software? Download your backup first, then request closure.')+'</span>'+(s.closure_requested_at?'':'<button class="btn btn-r btn-sm" onclick="requestClosure()">Request account closure</button>')+'</div>';
}
window.paySubInvoice=function(id){
  var s=_sub||{},inv=(s.invoices||[]).find(function(i){return i.id===id;})||{},pt=s.pay_to||{};
  var upi=pt.upi_id?'upi://pay?pa='+encodeURIComponent(pt.upi_id)+'&pn='+encodeURIComponent(pt.upi_name||'')+'&am='+Number(inv.total||0).toFixed(2)+'&cu=INR&tn='+encodeURIComponent(inv.invoice_no||''):'';
  var qr='';if(upi&&window.qrcode){try{var q=qrcode(0,'M');q.addData(upi);q.make();qr=q.createSvgTag({cellSize:4,margin:2});}catch(e){}}
  modal('m-subpay','Pay invoice '+escH(inv.invoice_no||''),
    '<div style="display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start"><div style="text-align:center">'+(qr||'<div class="cm" style="padding:20px;border:1px dashed var(--bd);border-radius:10px;width:180px">UPI details not available. Use the bank details.</div>')+'</div><div style="flex:1;min-width:200px"><div class="sx-k">Amount</div><div class="sx-v" style="font-size:20px">'+inr(inv.total)+'</div>'+(pt.upi_id?'<div class="cm" style="margin-top:6px">UPI ID: <b>'+escH(pt.upi_id)+'</b></div>':'')+(pt.bank_details?'<div class="cm" style="white-space:pre-wrap;margin-top:6px">'+escH(pt.bank_details)+'</div>':'')+'</div></div>'+
    '<div class="form-grid" style="padding:14px 0 0"><div class="fg"><label class="fl">UTR / Transaction ID *</label><input class="fi" id="sp-utr"></div><div class="fg"><label class="fl">Paid On</label><input class="fi" type="date" id="sp-date" value="'+iso(new Date())+'"></div><div class="fg full"><label class="fl">Note</label><input class="fi" id="sp-note"></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-subpay\')">Cancel</button><button class="btn btn-p" onclick="submitSubPay('+id+')">Submit for verification</button>',520);
};
window.submitSubPay=async function(id){var r=await api('POST','/subscription/payments',{invoice_id:id,utr:v('sp-utr'),pay_date:v('sp-date'),note:v('sp-note')});
  if(r&&r.success){closeM('m-subpay');toast('Payment submitted. You will be notified once it is verified.','ok');loadMySub();}};
window.requestClosure=async function(){var reason=prompt('Tell us why you want to close the account (optional):');if(reason===null)return;
  if(!confirm('Request closure of this account? Your provider will confirm before any data is deleted.'))return;
  var r=await api('POST','/subscription/close-request',{reason:reason});if(r&&r.success){toast('Closure request sent','ok');loadMySub();}};

/* branding */
function renderRegLink(code){var link=location.origin+'/student-portal'+(code?'?c='+encodeURIComponent(code):'');if(!$('sx-link'))return;$('sx-link').value=link;$('sx-link-open').href=link;
  $('sx-link-wa').href='https://wa.me/?text='+encodeURIComponent('Register for admission and track your fees and documents here: '+link);
  if(window.qrcode){try{var q=qrcode(0,'M');q.addData(link);q.make();$('sx-link-qr').innerHTML=q.createSvgTag({cellSize:3,margin:1});var sv=$('sx-link-qr').querySelector('svg');if(sv){sv.style.width='100%';sv.style.height='auto';}}catch(e){}}}
async function loadBrand(){var b=await api('GET','/company-profile');if(!b)return;renderRegLink(b.client_code);$('sx-color').value=b.brand_color||'#1A6CF6';$('sx-logo').value=b.logo_url||'';$('sx-baddr').value=b.billing_address||'';$('sx-bemail').value=b.billing_email||'';$('sx-gstin').value=b.gstin||'';window._sxProfile=b;}
window.saveBrand=async function(){var b=window._sxProfile||{};
  var r=await api('PUT','/company-profile',{brand_color:v('sx-color'),logo_url:v('sx-logo').trim(),letterhead_text:b.letterhead_text||'',billing_address:v('sx-baddr'),billing_email:v('sx-bemail'),gstin:v('sx-gstin')});
  if(r&&!r.error){toast('Saved','ok');currentUser.brand_color=r.brand_color;if(currentUser.tenant)currentUser.tenant.logo_url=r.logo_url;applyTenantBrand();if($('cs-logo'))$('cs-logo').value=r.logo_url||'';}};

/* security */
async function loadSecurity(){
  var s=await api('GET','/security-settings');if(!s)return;
  $('sx-2fa').checked=!!s.require_2fa;$('sx-pwlen').value=s.password_min_len||8;$('sx-idle').value=s.idle_timeout_min||0;
  var w=[];if(!s.email_ready)w.push('Email sending is not set up yet (Settings › Payments & Email), so sign-in codes cannot be sent.');
  if(s.admins_without_email)w.push(s.admins_without_email+' admin(s) have no email address. They will sign in without a code until you add one.');
  $('sx-sec-warn').innerHTML=w.map(function(x){return '<div class="sx-banner sx-gold" style="font-weight:500">'+escH(x)+'</div>';}).join('');
  var users=await api('GET','/users')||[];
  $('sx-uemail').innerHTML=users.filter(function(u){return u.tenant_id===currentUser.tenant_id;}).map(function(u){return '<tr><td>'+escH(u.full_name)+'<div class="cm">'+escH(u.username)+'</div></td><td>'+escH(u.role)+'</td><td><input class="fi" id="ue-'+u.id+'" type="email" value="'+escH(u.email||'')+'" style="min-width:180px"></td><td><input type="checkbox" id="ue2-'+u.id+'" '+(u.twofa_enabled?'checked':'')+'></td><td><button class="btn btn-g btn-sm" onclick="saveUserEmail('+u.id+')">Save</button></td></tr>';}).join('');
}
window.saveUserEmail=async function(id){var r=await api('PUT','/users/'+id+'/email',{email:v('ue-'+id),twofa_enabled:$('ue2-'+id).checked});if(r&&r.success)toast('Saved','ok');};
window.saveSecurity=async function(){var r=await api('PUT','/security-settings',{require_2fa:$('sx-2fa').checked,password_min_len:+v('sx-pwlen')||8,idle_timeout_min:+v('sx-idle')||0});
  if(r&&!r.error){toast('Security settings saved','ok');currentUser.idle_timeout_min=r.idle_timeout_min;setupIdle(r.idle_timeout_min);loadSecurity();}};
async function loadMyEmail(){var u=currentUser||{};$('sx-myemail').value=u.user_email||'';$('sx-my2fa').checked=!!u.twofa_enabled;}
window.saveMyEmail=async function(){var r=await api('PUT','/users/'+currentUser.id+'/email',{email:v('sx-myemail'),twofa_enabled:$('sx-my2fa').checked});
  if(r&&r.success){currentUser.user_email=v('sx-myemail');currentUser.twofa_enabled=$('sx-my2fa').checked&&!!v('sx-myemail');toast('Saved','ok');}};

/* owner: platform settings + plans */
var PS_KEYS=['biz_name','biz_phone','biz_email','invoice_prefix','biz_address','gstin','gst_rate','upi_id','upi_name','bank_details','trial_days','renewal_invoice_days','terms_text'];
async function loadPlatform(){var s=await api('GET','/platform-settings');if(!s)return;PS_KEYS.forEach(function(k){var x=$('ps-'+k);if(x)x.value=s[k]||'';});$('ps-gst_enabled').checked=s.gst_enabled==='1';gstUI();}
window.gstUI=function(){var on=$('ps-gst_enabled').checked;document.querySelectorAll('.sx-gst').forEach(function(x){x.style.display=on?'':'none';});};
window.savePlatform=async function(){var b={gst_enabled:$('ps-gst_enabled').checked};PS_KEYS.forEach(function(k){b[k]=v('ps-'+k);});
  var r=await api('PUT','/platform-settings',b);if(r&&!r.error){toast('Platform settings saved','ok');loadPlatform();}};
var _plans=[],_modNames={};
async function loadPlans(){var r=await api('GET','/plans');if(!r)return;_plans=r.plans;_modNames=r.modules;
  if(!$('sx-plans'))return;
  $('sx-plans').innerHTML=_plans.map(function(p){return '<tr'+(p.is_active===false?' style="opacity:.55"':'')+'><td class="cp">'+escH(p.name)+'</td><td class="cmo">'+inr(p.price_monthly)+'</td><td class="cmo">'+inr(p.price_yearly)+'</td><td>'+(p.max_students||'∞')+'</td><td>'+(p.max_users||'∞')+'</td><td>'+(p.storage_limit_mb?p.storage_limit_mb+' MB':'∞')+'</td><td class="cm">'+p.modules.length+' of '+Object.keys(_modNames).length+'</td><td>'+(p.clients||0)+'</td><td><button class="btn btn-g btn-sm" onclick="editPlan('+p.id+')">Edit</button></td></tr>';}).join('');}
function modChecks(prefix,selected){return '<div class="sx-mods">'+Object.keys(_modNames).map(function(k){return '<label><input type="checkbox" class="'+prefix+'" value="'+k+'" '+(selected.indexOf(k)!==-1?'checked':'')+'> '+escH(_modNames[k])+'</label>';}).join('')+'</div><div class="cm" style="margin-top:6px">Students, fees, receipts, universities, masters, users and backup are always included.</div>';}
window.editPlan=async function(id){
  if(!Object.keys(_modNames).length)await loadPlans();
  var p=_plans.find(function(x){return x.id===id;})||{name:'',modules:Object.keys(_modNames),is_active:true};
  modal('m-plan',id?'Edit Plan':'New Plan','<div class="form-grid" style="padding:0"><div class="fg"><label class="fl">Plan Name *</label><input class="fi" id="pl-name" value="'+escH(p.name)+'"></div><div class="fg"><label class="fl">Sort Order</label><input class="fi" type="number" id="pl-sort" value="'+(p.sort_order||0)+'"></div><div class="fg"><label class="fl">Price / month (₹)</label><input class="fi" type="number" id="pl-pm" value="'+(p.price_monthly||0)+'"></div><div class="fg"><label class="fl">Price / year (₹)</label><input class="fi" type="number" id="pl-py" value="'+(p.price_yearly||0)+'"></div><div class="fg"><label class="fl">Max Students</label><input class="fi" type="number" id="pl-ms" value="'+(p.max_students||'')+'" title="Blank = unlimited"></div><div class="fg"><label class="fl">Max Users</label><input class="fi" type="number" id="pl-mu" value="'+(p.max_users||'')+'" title="Blank = unlimited"></div><div class="fg"><label class="fl">Storage (MB)</label><input class="fi" type="number" id="pl-st" value="'+(p.storage_limit_mb||'')+'" title="Blank = unlimited"></div><div class="fg"><label class="chk" style="margin-top:24px"><input type="checkbox" id="pl-active" '+(p.is_active!==false?'checked':'')+'> Active</label></div><div class="fg full"><label class="fl">Description</label><input class="fi" id="pl-desc" value="'+escH(p.description||'')+'"></div><div class="fg full"><label class="fl">Modules</label>'+modChecks('pl-mod',p.modules)+'</div>'+(id?'<div class="fg full"><label class="chk"><input type="checkbox" id="pl-apply"> Also update student / user / storage limits of clients on this plan</label></div>':'')+'</div>',
    (id?'<button class="btn btn-r" style="margin-right:auto" onclick="deletePlan('+id+')">Delete</button>':'')+'<button class="btn btn-g" onclick="closeM(\'m-plan\')">Cancel</button><button class="btn btn-p" onclick="savePlan('+(id||0)+')">Save Plan</button>',640);
};
window.savePlan=async function(id){var b={name:v('pl-name'),sort_order:+v('pl-sort')||0,price_monthly:v('pl-pm'),price_yearly:v('pl-py'),max_students:v('pl-ms')||null,max_users:v('pl-mu')||null,storage_limit_mb:v('pl-st')||null,
  is_active:$('pl-active').checked,description:v('pl-desc'),modules:[].map.call(document.querySelectorAll('.pl-mod:checked'),function(x){return x.value;}),apply_limits:!!($('pl-apply')&&$('pl-apply').checked)};
  var r=await api(id?'PUT':'POST',id?'/plans/'+id:'/plans',b);if(r&&r.success){closeM('m-plan');toast('Plan saved','ok');loadPlans();}};
window.deletePlan=async function(id){if(!confirm('Delete this plan?'))return;var r=await api('DELETE','/plans/'+id);if(r&&r.success){closeM('m-plan');loadPlans();}};

/* ------------------------------------------------------------------ owner: tenant management additions */
async function loadOwnerOverview(){
  var view=$('view-tenants');if(!view)return;
  var box=$('sx-owner');if(!box){box=el('<div id="sx-owner"></div>');view.insertBefore(box,view.firstChild);}
  var o=await api('GET','/saas/overview');if(!o)return;
  var pays=await api('GET','/saas/payments?status=Pending')||[];
  var h='<div class="stats-row" style="grid-template-columns:repeat(5,1fr)"><div class="sc blue"><div class="sc-lbl">Monthly recurring</div><div class="sc-val">'+inr(o.mrr)+'</div></div><div class="sc green"><div class="sc-lbl">Active / Trial</div><div class="sc-val">'+o.active+' / '+o.trial+'</div></div><div class="sc rose"><div class="sc-lbl">Expired</div><div class="sc-val">'+o.expired+'</div></div><div class="sc gold"><div class="sc-lbl">Unpaid invoices</div><div class="sc-val">'+inr(o.unpaid_total)+'</div></div><div class="sc"><div class="sc-lbl">Payments to verify</div><div class="sc-val">'+o.pending_payments+'</div></div></div>';
  var notes=[];
  if(o.expiring_30.length)notes.push('<b>Renewing within 30 days:</b> '+o.expiring_30.map(function(t){return escH(t.name)+' ('+fmtDay(t.end)+')';}).join(', '));
  if(o.inactive_15.length)notes.push('<b>No sign-in for 15+ days:</b> '+o.inactive_15.map(function(t){return escH(t.name);}).join(', '));
  if(o.closure_requests.length)notes.push('<b>Closure requested:</b> '+o.closure_requests.map(function(t){return escH(t.name)+' ('+t.at+(t.reason?': '+escH(t.reason):'')+')';}).join(', '));
  if(notes.length)h+='<div class="sx-banner sx-blue" style="display:block;font-weight:500;line-height:1.7">'+notes.join('<br>')+'</div>';
  if(pays.length)h+=card('sx-pays','Subscription Payments to Verify','Check the amount in your bank / UPI app, then approve','<div class="tw"><table><thead><tr><th>Client</th><th>Invoice</th><th>Amount</th><th>UTR</th><th>Paid On</th><th>Note</th><th></th></tr></thead><tbody>'+pays.map(function(p){return '<tr><td class="cp">'+escH(p.tenant_name)+'<div class="cm">'+escH(p.client_code||'')+'</div></td><td>'+escH(p.invoice_no||'')+'<div class="cm">'+inr(p.invoice_total)+'</div></td><td class="cmo">'+inr(p.amount)+'</td><td>'+escH(p.utr)+'</td><td>'+fmtDay(d10(p.pay_date))+'</td><td class="cm">'+escH(p.note||'')+'</td><td style="white-space:nowrap"><button class="btn btn-p btn-sm" onclick="decideSubPay('+p.id+',\'approve\')">Approve</button> <button class="btn btn-r btn-sm" onclick="decideSubPay('+p.id+',\'reject\')">Reject</button></td></tr>';}).join('')+'</tbody></table></div>');
  box.innerHTML=h;
}
window.decideSubPay=async function(id,action){var b={action:action};
  if(action==='reject'){b.remarks=prompt('Reason for rejecting (shown to the client):');if(!b.remarks)return;}
  else if(!confirm('Approve this payment? The invoice will be marked paid and the subscription extended.'))return;
  var r=await api('POST','/saas/payments/'+id,b);if(r&&r.success){toast(action==='approve'?'Approved':'Rejected','ok');loadOwnerOverview();if(typeof loadTenants==='function')loadTenants();}};
var _rt=renderTenants;
renderTenants=function(){_rt.apply(this,arguments);if(!isOwner())return;
  document.querySelectorAll('#tenant-table button[onclick^="editTenant("]').forEach(function(b){if(b.nextSibling&&b.nextSibling.dataset&&b.nextSibling.dataset.sx)return;var id=(b.getAttribute('onclick').match(/\d+/)||[])[0];
    var nb=el('<button class="btn btn-p btn-sm" data-sx="1" onclick="openTenantSaas('+id+')">Subscription</button>');b.parentNode.insertBefore(nb,b.nextSibling);});
};
var _ts=null;
window.openTenantSaas=async function(tid){
  if(!_plans.length)await loadPlans();
  var t=await api('GET','/saas/tenants/'+tid);if(!t||t.error)return;_ts={id:tid,t:t};
  var inv=await api('GET','/saas/tenants/'+tid+'/invoices')||{invoices:[],suggested:{}};_ts.inv=inv;
  var custom=!!t.modules_override,mods=t.modules_override||t.modules||[];
  var planOpts='<option value="">No plan (all modules)</option>'+_plans.map(function(p){return '<option value="'+p.id+'" '+(p.id===t.plan_id?'selected':'')+'>'+escH(p.name)+(p.is_active===false?' (inactive)':'')+'</option>';}).join('');
  var us=t.usage||{};
  var body='<div class="sx-grid" style="margin-bottom:12px"><div><div class="sx-k">Status</div><div class="sx-v">'+escH(t.status||'Active')+'</div></div><div><div class="sx-k">Valid till</div><div class="sx-v">'+(t.subscription_end?fmtDay(d10(t.subscription_end)):'—')+'</div></div><div><div class="sx-k">Usage</div><div class="sx-v" style="font-size:13px">'+(us.students||0)+' students · '+(us.users||0)+' users · '+(us.storage_mb||0)+' MB</div></div></div>'+
    (t.closure_requested_at?'<div class="sx-banner sx-red" style="display:block">Closure requested on '+fmtDay(d10(t.closure_requested_at))+(t.closure_reason?': '+escH(t.closure_reason):'')+'</div>':'')+
    '<div class="form-grid" style="padding:0"><div class="fg"><label class="fl">Plan</label><select class="fs" id="ts-plan">'+planOpts+'</select></div><div class="fg"><label class="chk" style="margin-top:24px"><input type="checkbox" id="ts-apply" checked> Copy plan limits to this client</label></div>'+
    '<div class="fg"><label class="fl">Billing Cycle</label><select class="fs" id="ts-cycle">'+['monthly','quarterly','half-yearly','yearly'].map(function(c){return '<option '+(c===(t.billing_cycle||'yearly')?'selected':'')+'>'+c+'</option>';}).join('')+'</select></div><div class="fg"><label class="fl">Special Price (₹) <span class="tip" data-tip="Leave blank to use the plan price for the chosen billing cycle.">i</span></label><input class="fi" type="number" id="ts-amt" value="'+(t.billing_amount||'')+'"></div>'+
    '<div class="fg"><label class="fl">Billing Email</label><input class="fi" id="ts-bemail" value="'+escH(t.billing_email||'')+'"></div><div class="fg"><label class="fl">Client GSTIN</label><input class="fi" id="ts-gstin" value="'+escH(t.gstin||'')+'"></div><div class="fg full"><label class="fl">Billing Address</label><textarea class="ft" id="ts-baddr" style="min-height:48px">'+escH(t.billing_address||'')+'</textarea></div>'+
    '<div class="fg"><label class="fl">Trial ends</label><input class="fi" type="date" id="ts-trial" value="'+d10(t.trial_end)+'"></div><div class="fg"><label class="chk" style="margin-top:24px"><input type="checkbox" id="ts-starttrial"> Start a free trial now</label></div>'+
    '<div class="fg full"><label class="chk"><input type="checkbox" id="ts-custom" '+(custom?'checked':'')+' onchange="document.getElementById(\'ts-modbox\').style.display=this.checked?\'\':\'none\'"> Custom modules for this client</label><div id="ts-modbox" style="'+(custom?'':'display:none;')+'margin-top:8px">'+modChecks('ts-mod',mods)+'</div></div></div>'+
    '<div style="display:flex;justify-content:flex-end;margin:10px 0 18px"><button class="btn btn-p" onclick="saveTenantSaas()">Save Subscription Settings</button></div>'+
    '<div class="sx-k" style="margin-bottom:6px">Invoices</div><div class="tw"><table><thead><tr><th>No.</th><th>Period</th><th>Total</th><th>Status</th><th></th></tr></thead><tbody>'+((inv.invoices||[]).map(function(i){return '<tr><td>'+escH(i.invoice_no)+'<div class="cm">'+fmtDay(d10(i.invoice_date))+'</div></td><td class="cm">'+fmtDay(d10(i.period_from))+' – '+fmtDay(d10(i.period_to))+'</td><td class="cmo">'+inr(i.total)+(Number(i.gst_amount)?'<div class="cm">incl. GST '+inr(i.gst_amount)+'</div>':'')+'</td><td><span class="tag '+({Paid:'tgr',Cancelled:'tsl'}[i.status]||'tg')+'">'+escH(i.status)+'</span></td><td style="white-space:nowrap"><a class="btn btn-g btn-sm" target="_blank" href="/api/subscription/invoices/'+i.id+'/print">Print</a>'+(i.status==='Unpaid'?' <button class="btn btn-p btn-sm" onclick="invPaid('+i.id+')">Mark Paid</button> <button class="btn btn-g btn-sm" onclick="invCancel('+i.id+')">Cancel</button>':'')+'</td></tr>';}).join('')||'<tr><td colspan="5" class="cm" style="text-align:center;padding:12px">No invoices</td></tr>')+'</tbody></table></div>'+
    '<div style="border:1px solid var(--bd);border-radius:10px;padding:12px;margin-top:10px"><div style="font-weight:700;font-size:13px;margin-bottom:8px">New invoice'+(inv.gst_enabled?' <span class="cm" style="font-weight:400">(GST '+inv.gst_rate+'% will be added)</span>':' <span class="cm" style="font-weight:400">(GST is off)</span>')+'</div><div class="form-grid" style="padding:0"><div class="fg"><label class="fl">Amount (₹)</label><input class="fi" type="number" id="ni-amt" value="'+(inv.suggested.amount||0)+'"></div><div class="fg"><label class="fl">Discount (₹)</label><input class="fi" type="number" id="ni-disc" value="0"></div><div class="fg"><label class="fl">Period From</label><input class="fi" type="date" id="ni-from" value="'+(inv.suggested.period_from||'')+'"></div><div class="fg"><label class="fl">Period To</label><input class="fi" type="date" id="ni-to" value="'+(inv.suggested.period_to||'')+'"></div><div class="fg full"><label class="fl">Notes</label><input class="fi" id="ni-notes"></div></div><div style="display:flex;justify-content:flex-end;margin-top:8px"><button class="btn btn-p btn-sm" onclick="createInvoice()">Create Invoice</button></div></div>'+
    '<div style="border:1px solid #FECDD3;border-radius:10px;padding:12px;margin-top:14px;background:#FFF1F2"><div style="font-weight:700;font-size:13px;color:#9F1239;margin-bottom:4px">Delete all client data</div><div class="cm" style="margin-bottom:8px">Permanently removes every student, payment, document and user of this client. Take their backup first. Billing history is kept.</div><button class="btn btn-r btn-sm" onclick="purgeTenant()">Delete client data…</button></div>';
  modal('m-tsaas','Subscription · '+escH(t.name),body,'<button class="btn btn-g" onclick="closeM(\'m-tsaas\')">Close</button>',760);
};
window.saveTenantSaas=async function(){var b={plan_id:+v('ts-plan')||null,apply_plan_limits:$('ts-apply').checked,billing_cycle:v('ts-cycle'),billing_amount:v('ts-amt'),billing_email:v('ts-bemail'),gstin:v('ts-gstin'),billing_address:v('ts-baddr'),trial_end:v('ts-trial')||null,start_trial:$('ts-starttrial').checked,
  modules_override:$('ts-custom').checked?[].map.call(document.querySelectorAll('.ts-mod:checked'),function(x){return x.value;}):null};
  var r=await api('PUT','/saas/tenants/'+_ts.id,b);if(r&&!r.error){toast('Saved','ok');openTenantSaas(_ts.id);if(typeof loadTenants==='function')loadTenants();}};
window.createInvoice=async function(){var r=await api('POST','/saas/tenants/'+_ts.id+'/invoices',{amount:v('ni-amt'),discount:v('ni-disc'),period_from:v('ni-from'),period_to:v('ni-to'),notes:v('ni-notes')});
  if(r&&r.id){toast('Invoice '+r.invoice_no+' created','ok');openTenantSaas(_ts.id);}};
window.invPaid=async function(id){var mode=prompt('Payment mode (UPI / Bank Transfer / Cash / Cheque):','UPI');if(mode===null)return;var ref=prompt('Reference / UTR (optional):','')||'';
  var r=await api('PUT','/saas/invoices/'+id,{action:'paid',pay_mode:mode,ref_no:ref});if(r&&r.success){toast('Marked paid, validity extended','ok');openTenantSaas(_ts.id);if(typeof loadTenants==='function')loadTenants();}};
window.invCancel=async function(id){if(!confirm('Cancel this invoice?'))return;var r=await api('PUT','/saas/invoices/'+id,{action:'cancel'});if(r&&r.success)openTenantSaas(_ts.id);};
window.purgeTenant=async function(){var t=(allTenants||[]).find(function(x){return x.id===_ts.id;})||{};var code=t.client_code||_ts.t.name;
  var typed=prompt('This cannot be undone. Type the client code "'+code+'" to delete all data of '+_ts.t.name+':');if(typed===null)return;
  var r=await api('POST','/saas/tenants/'+_ts.id+'/purge',{confirm:typed.trim()});
  if(r&&r.success){var n=Object.values(r.deleted||{}).reduce(function(a,b){return a+b;},0);toast('Deleted '+n+' records','ok');closeM('m-tsaas');if(typeof loadTenants==='function')loadTenants();}};

/* ------------------------------------------------------------------ role templates */
(function(){var s=$('nu-template');if(s&&!s.querySelector('option[value="manager"]')){s.insertAdjacentHTML('beforeend','<option value="manager">Manager</option><option value="viewer">Viewer (read only)</option>');}
  var _rt2=applyRoleTemplate;applyRoleTemplate=function(type){
    var sets={manager:['p-add','p-edit','p-vall','p-vpay','p-apay','p-vassoc','p-massoc','p-vref','p-mref','p-vdoc','p-udoc','p-issue','p-vfeetypes','p-vacct','p-macct','p-profit','p-vrep','p-muniv','p-leads','p-audit','p-partial'],viewer:['p-vall','p-vpay','p-vassoc','p-vref','p-vdoc','p-vfeetypes','p-vacct','p-vrep']};
    _rt2.call(this,sets[type]?'':type);
    if(sets[type]){sets[type].forEach(function(id){var x=$(id);if(x)x.checked=true;});$('nu-r').value='Staff';}
  };})();

/* ------------------------------------------------------------------ duplicate student alert */
var _dupT=null,_dupKey='';
function dupBox(){var b=$('sx-dupbox');if(b)return b;var anchor=$('f-mobile');if(!anchor)return null;var grid=anchor.closest('.form-grid');if(!grid)return null;
  b=el('<div class="sx-dup" id="sx-dupbox" style="display:none"></div>');grid.parentNode.insertBefore(b,grid);return b;}
async function runDupCheck(){
  var name=v('f-name').trim(),mobile=v('f-mobile').trim(),email=v('f-email').trim(),father=v('f-father').trim(),aadhar=v('f-aadhar').trim();
  var digits=mobile.replace(/\D/g,''),ad=aadhar.replace(/\D/g,'');
  var box=dupBox();if(!box)return;
  if(digits.length<10&&!/@/.test(email)&&ad.length!==12&&!(name&&father)){box.style.display='none';return;}
  var key=[name,digits,email,father,ad,editingId||''].join('|');if(key===_dupKey)return;_dupKey=key;
  var rows=await api('GET','/duplicates?name='+encodeURIComponent(name)+'&mobile='+encodeURIComponent(mobile)+'&father='+encodeURIComponent(father)+'&email='+encodeURIComponent(email)+'&aadhar='+encodeURIComponent(aadhar)+(editingId?'&student_id='+encodeURIComponent(editingId):''))||[];
  if(!Array.isArray(rows)||!rows.length){box.style.display='none';return;}
  box.innerHTML='<b>&#9888; Possible duplicate student'+(rows.length>1?'s':'')+'</b><div style="margin-top:6px">'+rows.slice(0,5).map(function(r){return '<div style="margin-top:3px">'+escH(r.student_code||('#'+r.id))+' · <b>'+escH(r.name)+'</b>'+(r.father?' s/o '+escH(r.father):'')+' · '+escH(r.mobile||'')+' · '+escH(r.university||'')+' <span class="sx-chip">'+escH(r.reason||'match')+'</span> <a onclick="showStudentDetail('+r.id+')">Open</a></div>';}).join('')+'</div>';
  box.style.display='';
}
function wireDup(){['f-mobile','f-aadhar','f-email','f-father','f-name'].forEach(function(id){var x=$(id);if(!x||x.dataset.sxDup)return;x.dataset.sxDup='1';
  x.addEventListener('blur',function(){clearTimeout(_dupT);_dupT=setTimeout(runDupCheck,150);});
  x.addEventListener('input',function(){var d=v('f-mobile').replace(/\D/g,'');if(id==='f-mobile'&&d.length===10||id==='f-aadhar'&&v('f-aadhar').replace(/\D/g,'').length===12){clearTimeout(_dupT);_dupT=setTimeout(runDupCheck,400);}});});}
checkDuplicateStudent=async function(name,mobile,father,email,excludeId){
  var aadhar=v('f-aadhar');var key=[name,mobile,father,email,aadhar,excludeId||''].join('|');if(window._lastDupKey===key)return false;
  var rows=await api('GET','/duplicates?name='+encodeURIComponent(name||'')+'&mobile='+encodeURIComponent(mobile||'')+'&father='+encodeURIComponent(father||'')+'&email='+encodeURIComponent(email||'')+'&aadhar='+encodeURIComponent(aadhar||'')+(excludeId?'&student_id='+encodeURIComponent(excludeId):''))||[];
  if(Array.isArray(rows)&&rows.length){var msg='Possible duplicate found:\n'+rows.map(function(r){return (r.student_code||r.id)+' - '+r.name+' - '+(r.mobile||'')+' ('+(r.reason||'match')+')';}).join('\n')+'\n\nSave anyway?';if(!confirm(msg))return true;window._lastDupKey=key;}
  return false;
};

/* ------------------------------------------------------------------ balance due in the edit form */
function paidField(edit,paid){
  var f=$('f-paid');if(!f)return;var lbl=f.previousElementSibling;
  if(edit){f.readOnly=true;f.style.background='var(--slate-lt)';f.value=paid;if(lbl)lbl.innerHTML='Paid So Far (&#8377;) <span class="tip" data-tip="Total of all payments received. Use Receive Fee to add a payment.">i</span>';}
  else{f.readOnly=false;f.style.background='';if(lbl)lbl.innerHTML='Initial Payment (&#8377;)';}
}
var _es=editStudent;
editStudent=async function(id){
  var r=await _es.apply(this,arguments);
  try{var d=await api('GET','/students/'+id);if(d&&!d.error){var pays=d.payments||(d.student&&d.student.payments)||[];
    var paid=pays.filter(function(p){return (p.cheque_status||'')!=='Bounced';}).reduce(function(a,p){return a+(Number(p.amount)||0);},0);
    if(!pays.length&&d.paid!==undefined)paid=Number(d.paid)||0;
    paidField(true,paid);calcBal();}}catch(e){}
  _dupKey='';var b=$('sx-dupbox');if(b)b.style.display='none';
  return r;
};
var _rf=resetForm;resetForm=function(){var r=_rf.apply(this,arguments);paidField(false);_dupKey='';var b=$('sx-dupbox');if(b)b.style.display='none';return r;};
calcBal=function(){var t=parseFloat(v('f-total'))||0,p=parseFloat(v('f-paid'))||0,b=$('f-bal');if(!b)return;var bal=t-p;b.value=bal<0?'Advance ₹ '+Math.abs(bal).toLocaleString('en-IN'):'₹ '+bal.toLocaleString('en-IN');b.style.color=bal>0?'var(--rose)':'var(--em)';};

/* ------------------------------------------------------------------ delete student: refresh every list it appears in */
var _delBusy={};
function refreshStudentLists(id){
  allStudents=(allStudents||[]).filter(function(s){return s.id!==id;});
  window._unregisteredStudents=(window._unregisteredStudents||[]).filter(function(s){return s.id!==id;});
  var nb=$('nb-s');if(nb)nb.textContent=allStudents.length;
  try{populateDropdowns();}catch(e){}
  try{loadStudents();}catch(e){}
  if(typeof loadUnregisteredStudents==='function'&&$('view-unregistered')&&$('view-unregistered').classList.contains('active'))loadUnregisteredStudents();
  if(typeof loadUnregisteredCount==='function')loadUnregisteredCount();
}
delStudent=async function(id){
  if(_delBusy[id])return;
  if(!confirm('Delete this student? This cannot be undone.'))return;
  _delBusy[id]=true;
  try{
    var r=await fetch('/api/students/'+id,{method:'DELETE',headers:{'Content-Type':'application/json','X-CSRF-Token':csrfToken||''},credentials:'same-origin'});
    var d=await r.json().catch(function(){return {};});
    if(r.ok){toast('Student deleted','ok');refreshStudentLists(id);}
    else if(r.status===404){toast('This student was already deleted. The list has been refreshed.','ok');refreshStudentLists(id);}
    else toast(d.error||'Could not delete the student','er');
  }finally{delete _delBusy[id];}
};

/* ------------------------------------------------------------------ student portal login from the student profile */
var _ssd=showStudentDetail;
showStudentDetail=async function(id){
  var r=await _ssd.apply(this,arguments);
  try{
    if(!hasMod('student_portal')||!(perm('can_edit_student')||isAdm()))return r;
    var bar=document.querySelector('#student-detail-body .sd-bar');if(!bar||bar.querySelector('.sx-portal'))return r;
    var b=el('<button class="btn btn-p btn-sm sx-portal" onclick="openPortalLogin('+id+')">&#127891; Portal Login</button>');bar.insertBefore(b,bar.firstChild);
  }catch(e){}
  return r;
};
window.openPortalLogin=async function(id){
  var st=await api('GET','/students/'+id+'/portal-access');if(!st||st.error)return;
  modal('m-portal','Student Portal Login',
    '<p style="font-size:13px;margin:0 0 12px">'+(st.active?'This student already has a portal login. Resetting gives a new temporary password; the old one stops working.':'This student does not have a portal login yet. Create one and share the details with the student.')+'</p>'+
    '<div class="sx-grid" style="margin-bottom:12px"><div><div class="sx-k">Login ID</div><div class="sx-v">'+escH(st.login_id||'Add mobile or email first')+'</div></div><div><div class="sx-k">Status</div><div class="sx-v"><span class="tag '+(st.active?'tgr':'tsl')+'">'+(st.active?'Active':'Not created')+'</span></div></div></div>'+
    '<label class="fl">Password <span class="tip" data-tip="Leave blank to generate one. The student is asked to change it at first sign-in.">i</span></label><input class="fi" id="pa-pw" autocomplete="new-password"><div id="pa-out"></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-portal\')">Close</button><button class="btn btn-p" onclick="createPortalLogin('+id+')">'+(st.active?'Reset Password':'Create Login')+'</button>',500);
};
window.createPortalLogin=async function(id){
  var r=await api('POST','/students/'+id+'/portal-access',{password:v('pa-pw')});if(!r||!r.success)return;
  var msg='Dear '+r.name+', your Student Portal login is ready.\nLink: '+r.link+'\nLogin ID: '+r.login_id+'\nPassword: '+r.password+'\nPlease change the password after signing in.';
  window._paMsg=msg;
  var mob=(r.login_id||'').replace(/\D/g,'');if(mob.length===10)mob='91'+mob;
  $('pa-out').innerHTML='<div class="cred-box" style="margin-top:12px"><pre>'+escH(msg)+'</pre></div><div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap"><button class="btn btn-g btn-sm" onclick="navigator.clipboard.writeText(window._paMsg);toast(\'Copied\',\'ok\')">Copy</button>'+(mob.length>=12?'<a class="btn btn-wa btn-sm" target="_blank" href="https://wa.me/'+mob+'?text='+encodeURIComponent(msg)+'">Send on WhatsApp</a>':'')+'</div>';
  toast('Portal login ready','ok');
};

/* ------------------------------------------------------------------ fee types: clean dropdowns + clean-up tool */
function goodFeeType(n){n=String(n||'').trim();return n.length>=2&&!/^[\d\s.,\/-]+$/.test(n);}
feeTypeNames=function(){
  var arr=(allFeeTypes&&allFeeTypes.length?allFeeTypes.filter(function(f){return f.is_active!==false;}).map(function(f){return f.name;}):['Admission Fee','Tuition Fee','Examination Fee','Registration Fee','Degree','Migration','Notification','Other Fee']);
  var seen={};return arr.filter(function(n){var k=String(n).trim().toLowerCase();if(!goodFeeType(n)||seen[k])return false;seen[k]=1;return true;}).sort(function(a,b){return a.localeCompare(b);});
};
feeTypeOptions=function(){return feeTypeNames().map(function(n){return '<option>'+escH(n)+'</option>';}).join('');};
var _rmt=renderMasterTable;
renderMasterTable=function(){
  var r=_rmt.apply(this,arguments);
  var acts=document.querySelector('#masters-card .card-acts');
  if(acts&&!$('ft-clean-btn'))acts.insertAdjacentHTML('beforeend','<button class="btn btn-p btn-sm" id="ft-clean-btn" onclick="openFeeTypeCleanup()" title="Merge duplicate or wrong fee types and delete unused ones">Clean up fee types</button>');
  var can=masterKind==='fee-types'&&(isSA()||((currentUser||{}).permissions||{}).can_manage_fee_types);
  var b=$('ft-clean-btn');if(b)b.style.display=can?'':'none';
  ftBulkBar(can);
  if(can){
    var rows=masterRows(),trs=document.querySelectorAll('#master-table > tr');
    trs.forEach(function(tr,i){var rr=rows[i];if(!rr||tr.querySelector('.ftsel'))return;var td=tr.firstElementChild;if(!td)return;
      td.insertAdjacentHTML('afterbegin','<input type="checkbox" class="ftsel" value="'+rr.id+'" onclick="event.stopPropagation()" onchange="ftSelCount()" style="margin-right:10px;width:16px;height:16px;vertical-align:middle;cursor:pointer">');
      if(!goodFeeType(rr.name))td.insertAdjacentHTML('beforeend',' <span class="tag tr" title="Looks like a number, not a fee name">Check</span>');});
    ftSelCount();
  }
  return r;
};
function ftBulkBar(show){
  var tb=$('master-table');if(!tb)return;var wrap=tb.closest('.tw')||tb.closest('table');var bar=$('ft-bulk');
  if(!bar){bar=el('<div id="ft-bulk" class="sx-banner sx-blue" style="margin:10px 16px;display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-weight:500"></div>');wrap.parentNode.insertBefore(bar,wrap);}
  bar.style.display=show?'flex':'none';if(!show)return;
  var opts=masterRows().filter(function(r){return goodFeeType(r.name);}).map(function(r){return '<option value="'+r.id+'">'+escH(r.name)+'</option>';}).join('');
  var keep=$('ftb-keep')?$('ftb-keep').value:'';
  bar.innerHTML='<label class="chk" style="margin:0"><input type="checkbox" id="ftb-all" onchange="document.querySelectorAll(\'.ftsel\').forEach(function(c){if(c.closest(\'tr\').style.display!==\'none\')c.checked=this.checked}.bind(this));ftSelCount()"> Select all</label>'+
    '<b id="ftb-n">0 selected</b><span style="margin-left:auto">Merge into</span><select class="fs" id="ftb-keep" style="width:200px">'+opts+'</select>'+
    '<button class="btn btn-p btn-sm" onclick="ftBulkMerge()">Merge selected</button><button class="btn btn-r btn-sm" onclick="ftBulkDelete()">Delete selected</button><button class="btn btn-g btn-sm" onclick="openFeeTypeCleanup()">Clean-up wizard</button>';
  if(keep&&$('ftb-keep').querySelector('option[value="'+keep+'"]'))$('ftb-keep').value=keep;
  else{var tf=masterRows().find(function(r){return /^tuition fee$/i.test(r.name);});if(tf)$('ftb-keep').value=tf.id;}
}
window.ftSelCount=function(){var n=document.querySelectorAll('.ftsel:checked').length;var e=$('ftb-n');if(e)e.textContent=n+' selected';};
function ftSelected(){return [].map.call(document.querySelectorAll('.ftsel:checked'),function(c){return +c.value;});}
window.ftBulkMerge=async function(){var t=+v('ftb-keep'),ids=ftSelected().filter(function(i){return i!==t;});if(!ids.length){toast('Tick the fee types to merge','er');return;}
  var name=($('ftb-keep').selectedOptions[0]||{}).textContent;
  if(!confirm('Merge '+ids.length+' fee type(s) into "'+name+'"? All fees and receipts using them will show "'+name+'" and the ticked names will be removed. This cannot be undone.'))return;
  var r=await api('POST','/masters/fee-types/merge',{target_id:t,ids:ids});
  if(r&&r.success){toast(r.merged+' merged, '+r.records_updated+' records updated','ok');await loadMasters();switchMaster('fee-types');}};
window.ftBulkDelete=async function(){var ids=ftSelected();if(!ids.length){toast('Tick the fee types to delete','er');return;}
  if(!confirm('Delete '+ids.length+' ticked fee type(s)? Ones that are used in fees or receipts are skipped - merge those instead.'))return;
  var r=await api('POST','/masters/fee-types/delete-unused',{ids:ids});
  if(r&&r.success){var skipped=ids.length-r.deleted.length;toast((r.deleted.length?'Deleted '+r.deleted.length:'Nothing deleted')+(skipped?' · '+skipped+' in use, merge them instead':''),r.deleted.length?'ok':'er');await loadMasters();switchMaster('fee-types');}};
function ftNorm(n){return String(n||'').toLowerCase().replace(/fees?$/,'').replace(/[^a-z]/g,'').replace(/tution/,'tuition');}
window.openFeeTypeCleanup=async function(){
  var rows=await api('GET','/masters/fee-types?usage=1')||[];window._ftRows=rows;
  var groups={};rows.forEach(function(r){var k=ftNorm(r.name);(groups[k]=groups[k]||[]).push(r.id);});
  var body='<p style="font-size:13px;margin:0 0 10px">Tick the wrong or duplicate fee types, choose the correct one to keep, and press <b>Merge</b>. All fees and receipts that use them are moved to the fee type you keep. Rows marked <span class="tag tr">Check</span> look wrong (numbers) or duplicate.</p>'+
    '<div class="tw" style="max-height:52vh;overflow:auto"><table><thead><tr><th><input type="checkbox" onchange="document.querySelectorAll(\'.ftc\').forEach(function(c){c.checked=this.checked}.bind(this))"></th><th>Fee Type</th><th>Category</th><th>Used in</th><th></th></tr></thead><tbody>'+
    rows.map(function(r){var bad=!goodFeeType(r.name),dup=(groups[ftNorm(r.name)]||[]).length>1;
      return '<tr><td><input type="checkbox" class="ftc" value="'+r.id+'" '+(bad?'checked':'')+'></td><td class="cp">'+escH(r.name)+'</td><td class="cm">'+escH(r.category||'')+'</td><td class="cm">'+(r.usage?r.usage+' records':'Not used')+'</td><td>'+(bad?'<span class="tag tr">Check</span>':dup?'<span class="tag tg">Possible duplicate</span>':'')+'</td></tr>';}).join('')+'</tbody></table></div>'+
    '<div class="form-grid" style="padding:12px 0 0"><div class="fg full"><label class="fl">Keep this fee type (ticked ones are merged into it)</label><select class="fs" id="ft-target">'+rows.filter(function(r){return goodFeeType(r.name);}).map(function(r){return '<option value="'+r.id+'">'+escH(r.name)+'</option>';}).join('')+'</select></div></div>';
  modal('m-ftclean','Clean up Fee Types',body,'<button class="btn btn-g" onclick="closeM(\'m-ftclean\')">Close</button><button class="btn btn-r" onclick="ftDeleteUnused()">Delete ticked (unused only)</button><button class="btn btn-p" onclick="ftMerge()">Merge ticked</button>',720);
};
function ftTicked(){return [].map.call(document.querySelectorAll('.ftc:checked'),function(c){return +c.value;});}
window.ftMerge=async function(){var ids=ftTicked(),t=+v('ft-target');ids=ids.filter(function(i){return i!==t;});if(!ids.length){toast('Tick the fee types to merge','er');return;}
  var name=($('ft-target').selectedOptions[0]||{}).textContent;
  if(!confirm('Merge '+ids.length+' fee type(s) into "'+name+'"? Fees and receipts using them will show "'+name+'". This cannot be undone.'))return;
  var r=await api('POST','/masters/fee-types/merge',{target_id:t,ids:ids});
  if(r&&r.success){toast(r.merged+' merged, '+r.records_updated+' records updated','ok');await loadMasters();openFeeTypeCleanup();}};
window.ftDeleteUnused=async function(){var ids=ftTicked();if(!ids.length){toast('Tick the fee types to delete','er');return;}
  if(!confirm('Delete the ticked fee types that are not used anywhere? Used ones are skipped.'))return;
  var r=await api('POST','/masters/fee-types/delete-unused',{ids:ids});
  if(r&&r.success){toast(r.deleted.length?('Deleted: '+r.deleted.join(', ')):'Nothing deleted - the ticked fee types are in use. Merge them instead.',r.deleted.length?'ok':'er');await loadMasters();openFeeTypeCleanup();}};

/* ------------------------------------------------------------------ announcements */
var AUD_LBL={staff:'Staff',students:'Students',partners:'Partners',clients:'All clients'};
function buildAnnouncements(){
  if($('view-announcements'))return;var anchor=$('view-settings');if(!anchor)return;
  anchor.parentNode.insertBefore(el('<div class="view" id="view-announcements"><div class="card"><div class="card-hd"><div><div class="card-title">Announcements</div><div class="card-sub">Notices for your staff, students and partners</div></div><div class="card-acts"><button class="btn btn-p btn-sm" id="ann-new" onclick="editAnnouncement()">+ New Announcement</button></div></div><div id="ann-list" style="padding:14px 18px"></div></div></div>'),anchor);
  var sb=navBtn('settings');
  if(sb&&!navBtn('announcements'))sb.parentNode.insertBefore(el('<button class="nv" onclick="nav(\'announcements\',this)"><span class="ni"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11v2a1 1 0 0 0 1 1h2l5 4V6L6 10H4a1 1 0 0 0-1 1z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 5.5a9 9 0 0 1 0 13"/></svg></span>Announcements</button>'),sb);
}
var _anns=[];
async function loadAnnouncements(){
  _anns=await api('GET','/announcements')||[];var adm=isAdm();$('ann-new').style.display=adm?'':'none';
  $('ann-list').innerHTML=_anns.length?_anns.map(function(a){return '<div class="sx-step" style="align-items:flex-start;display:block;'+(a.is_active?'':'opacity:.6')+'"><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">'+(a.pinned?'<span class="tag tg">Pinned</span>':'')+'<b style="font-size:14px">'+escH(a.title)+'</b>'+(a.is_active?'':'<span class="tag tsl">'+((a.expires_on&&d10(a.expires_on)<iso(new Date()))?'Expired':'Scheduled')+'</span>')+'<span style="margin-left:auto" class="cm">'+fmtDay(d10(a.created_at))+(a.created_by_name?' · '+escH(a.created_by_name):'')+'</span></div>'+
    (a.body?'<div style="white-space:pre-wrap;font-size:13px;margin-top:6px;line-height:1.55">'+escH(a.body)+'</div>':'')+
    '<div style="display:flex;gap:6px;align-items:center;margin-top:8px;flex-wrap:wrap">'+String(a.audience||'').split(',').filter(Boolean).map(function(x){return '<span class="sx-chip on">'+escH(AUD_LBL[x]||x)+'</span>';}).join('')+(a.expires_on?'<span class="cm">Until '+fmtDay(d10(a.expires_on))+'</span>':'')+
    (adm?'<span style="margin-left:auto"></span><button class="btn btn-g btn-sm" onclick="editAnnouncement('+a.id+')">Edit</button><button class="btn btn-r btn-sm" onclick="deleteAnnouncement('+a.id+')">Delete</button>':'')+'</div></div>';}).join(''):'<div class="cm" style="text-align:center;padding:24px">No announcements yet.</div>';
}
window.editAnnouncement=function(id){
  var a=_anns.find(function(x){return x.id===id;})||{audience:'staff,students',starts_on:iso(new Date())};var aud=String(a.audience||'').split(',');
  var opts=['staff','students','partners'].concat(isOwner()?['clients']:[]);
  modal('m-ann',id?'Edit Announcement':'New Announcement','<div class="form-grid" style="padding:0"><div class="fg full"><label class="fl">Title *</label><input class="fi" id="an-title" maxlength="200" value="'+escH(a.title||'')+'"></div><div class="fg full"><label class="fl">Message</label><textarea class="ft" id="an-body" style="min-height:120px">'+escH(a.body||'')+'</textarea></div>'+
    '<div class="fg full"><label class="fl">Show to</label><div class="sx-chips">'+opts.map(function(k){return '<label class="chk" style="margin-right:12px"><input type="checkbox" class="an-aud" value="'+k+'" '+(aud.indexOf(k)!==-1?'checked':'')+'> '+AUD_LBL[k]+(k==='clients'?' <span class="tip" data-tip="Shown on the dashboard of every client account.">i</span>':'')+'</label>';}).join('')+'</div></div>'+
    '<div class="fg"><label class="fl">Show from</label><input class="fi" type="date" id="an-start" value="'+d10(a.starts_on)+'"></div><div class="fg"><label class="fl">Show until <span class="tip" data-tip="Leave blank to keep it until you delete it.">i</span></label><input class="fi" type="date" id="an-end" value="'+d10(a.expires_on)+'"></div>'+
    '<div class="fg full"><label class="chk"><input type="checkbox" id="an-pin" '+(a.pinned?'checked':'')+'> Pin to the top</label>'+(id?'':'<label class="chk"><input type="checkbox" id="an-notify"> Also send it to the notifications of students who have a portal login</label>')+'</div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-ann\')">Cancel</button><button class="btn btn-p" onclick="saveAnnouncement('+(id||0)+')">'+(id?'Save':'Publish')+'</button>',600);
};
window.saveAnnouncement=async function(id){
  var b={id:id||undefined,title:v('an-title'),body:v('an-body'),audience:[].map.call(document.querySelectorAll('.an-aud:checked'),function(x){return x.value;}),starts_on:v('an-start'),expires_on:v('an-end')||null,pinned:$('an-pin').checked,notify_students:!!($('an-notify')&&$('an-notify').checked)};
  var r=await api('POST','/announcements',b);if(r&&r.success){closeM('m-ann');toast(id?'Saved':'Published','ok');loadAnnouncements();loadDashAnnouncements(true);}
};
window.deleteAnnouncement=async function(id){if(!confirm('Delete this announcement?'))return;var r=await api('DELETE','/announcements/'+id);if(r&&r.success){loadAnnouncements();loadDashAnnouncements(true);}};
function annSeen(){try{return JSON.parse(localStorage.getItem('sx_ann_hidden_'+(currentUser||{}).id)||'[]');}catch(e){return [];}}
window.hideAnn=function(id){var h=annSeen();h.push(id);try{localStorage.setItem('sx_ann_hidden_'+currentUser.id,JSON.stringify(h.slice(-200)));}catch(e){}loadDashAnnouncements();};
async function loadDashAnnouncements(fresh){
  var view=$('view-dashboard');if(!view||!currentUser)return;
  if(fresh||!window._dashAnn)window._dashAnn=await api('GET','/announcements?active=1')||[];
  var hidden=annSeen(),list=window._dashAnn.filter(function(a){return hidden.indexOf(a.id)===-1;});
  var box=$('sx-dash-ann');if(!box){box=el('<div id="sx-dash-ann"></div>');view.insertBefore(box,view.firstChild);}
  box.innerHTML=list.slice(0,3).map(function(a){return '<div class="sx-banner sx-blue" style="display:block;font-weight:500"><div style="display:flex;gap:8px;align-items:center"><span>&#128227;</span><b>'+escH(a.title)+'</b>'+(a.from_provider?'<span class="sx-chip">From your software provider</span>':'')+'<button class="btn btn-g btn-sm" style="margin-left:auto" onclick="hideAnn('+a.id+')" title="Hide on this computer">Dismiss</button></div>'+(a.body?'<div style="white-space:pre-wrap;margin-top:6px;color:var(--ink2)">'+escH(a.body)+'</div>':'')+'</div>';}).join('');
}
var _navA=nav;
nav=function(id,btn){
  if(id==='announcements'){
    _navA('dashboard',null);document.querySelectorAll('.view').forEach(function(x){x.classList.remove('active');});$('view-announcements').classList.add('active');
    document.querySelectorAll('.nv').forEach(function(n){n.classList.remove('active');});if(btn)btn.classList.add('active');
    $('pg-title').textContent='Announcements';$('pg-bc').innerHTML='<span class="pg-bc-home" onclick="nav(\'dashboard\',null)">'+escH(tenantName())+'</span> › Announcements';
    loadAnnouncements();return;}
  var r=_navA.apply(this,arguments);if(id==='dashboard')loadDashAnnouncements(true);return r;
};

/* ------------------------------------------------------------------ user email in the user form */
var _apiU=api;
api=async function(method,path,body){
  var m=$('m-user');
  if(m&&m.classList.contains('open')&&body&&typeof body==='object'&&((method==='POST'&&path==='/users')||(method==='PUT'&&/^\/users\/\d+$/.test(path)))){
    var em=(v('nu-email')||'').trim();
    if(em&&!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(em)){toast('Enter a valid email','er');return null;}
    if(method==='POST'&&!em&&body.role==='Admin'&&isOwner()&&body.tenant_name){toast('Add the client admin’s email. It is needed to recover a forgotten password.','er');return null;}
    body.email=em;
  }
  return _apiU.apply(this,arguments);
};
var _eu=editUser;editUser=async function(id){var r=await _eu.apply(this,arguments);var u=(allUsers||[]).find(function(x){return x.id===id;})||{};if($('nu-email'))$('nu-email').value=u.email||'';return r;};
var _om=openM;openM=function(id){_om.apply(this,arguments);if(id==='m-user'&&!v('mu-id')&&$('nu-email'))$('nu-email').value='';};

/* ------------------------------------------------------------------ forgot password (login page) */
var _fp={};
function wireForgot(){
  if(!$('l-pass')||$('l-forgot'))return;
  var a=el('<div style="text-align:right;margin-top:6px"><a href="#" id="l-forgot" style="color:#1A6CF6;font-size:12px;font-weight:700" onclick="openForgot();return false">Forgot password?</a></div>');
  var pw=$('l-pass');pw.parentNode.insertBefore(a,pw.nextSibling);
}
window.openForgot=function(){
  _fp={};
  var m=modal('m-forgot','Reset your password','<div id="fp-step1"><p style="font-size:13px;margin:0 0 10px">Enter your client code or username. A 6-digit code will be sent to the email saved on your account.</p><label class="fl">Client Code</label><input class="fi" id="fp-code" style="text-transform:uppercase" value="'+escH(v('l-code'))+'"><div class="l-or">OR</div><label class="fl">Username</label><input class="fi" id="fp-user" value="'+escH(v('l-user'))+'"><div id="fp-msg1" class="cm" style="margin-top:10px"></div></div>'+
    '<div id="fp-step2" style="display:none"><p style="font-size:13px;margin:0 0 10px" id="fp-sent"></p><label class="fl">6-digit code</label><input class="fi sx-otp" id="fp-otp" inputmode="numeric" maxlength="6"><label class="fl" style="margin-top:10px">New password</label><input class="fi" type="password" id="fp-p1" autocomplete="new-password"><label class="fl" style="margin-top:10px">Confirm new password</label><input class="fi" type="password" id="fp-p2" autocomplete="new-password"><div id="fp-msg2" class="cm" style="margin-top:10px"></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-forgot\')">Cancel</button><button class="btn btn-p" id="fp-btn" onclick="forgotNext()">Send code</button>',440);
  m.style.zIndex=10000;
};
window.forgotNext=async function(){
  var b=$('fp-btn');
  if(!_fp.token){
    var code=v('fp-code').trim(),user=v('fp-user').trim();if(!code&&!user){$('fp-msg1').textContent='Enter your client code or username';return;}
    b.disabled=true;var r=await fetch('/api/password/forgot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({client_code:code,username:user})});var d=await r.json().catch(function(){return {};});b.disabled=false;
    if(!r.ok||!d.reset_token){$('fp-msg1').innerHTML='<span style="color:'+(d.no_email||d.success===false||!r.ok?'var(--rose)':'var(--ink2)')+'">'+escH(d.error||d.message||'Could not send the code')+'</span>';return;}
    _fp.token=d.reset_token;$('fp-step1').style.display='none';$('fp-step2').style.display='';$('fp-sent').textContent=d.message+' Enter it below with your new password.';b.textContent='Set new password';$('fp-otp').focus();return;
  }
  if(v('fp-p1')!==v('fp-p2')){$('fp-msg2').innerHTML='<span style="color:var(--rose)">The two passwords do not match</span>';return;}
  b.disabled=true;var r2=await fetch('/api/password/reset',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reset_token:_fp.token,code:v('fp-otp'),new_password:v('fp-p1')})});var d2=await r2.json().catch(function(){return {};});b.disabled=false;
  if(!r2.ok){$('fp-msg2').innerHTML='<span style="color:var(--rose)">'+escH(d2.error||'Could not reset the password')+'</span>';if(/start again/.test(d2.error||''))_fp={};return;}
  closeM('m-forgot');$('l-user').value=d2.username||'';$('l-pass').value='';var e=$('l-err');e.textContent='Password changed. Sign in with your new password.';e.style.display='block';e.style.background='#ECFDF5';e.style.color='#047857';$('l-pass').focus();
};

/* ------------------------------------------------------------------ owner: client logins, reset password, delete client */
var _rt3=renderTenants;
renderTenants=function(){_rt3.apply(this,arguments);if(!isOwner())return;
  document.querySelectorAll('#tenant-table button[data-sx="1"]').forEach(function(b){if(b.dataset.sx2)return;b.dataset.sx2='1';var id=(b.getAttribute('onclick').match(/\d+/)||[])[0];
    var own=(allTenants||[]).find(function(t){return String(t.id)===id;});var isOwn=own&&currentUser&&own.id===currentUser.tenant_id;
    b.insertAdjacentHTML('afterend','<button class="btn btn-g btn-sm" onclick="openTenantLogins('+id+')">Login Details</button>'+(isOwn?'':'<button class="btn btn-r btn-sm" onclick="deleteClient('+id+')">Delete Client</button>'));});
};
window.openTenantLogins=async function(tid){
  var d=await api('GET','/saas/tenants/'+tid+'/logins');if(!d||d.error)return;var c=d.client||{};
  var rows=(d.users||[]).map(function(u){return '<tr><td class="cmo">'+escH(u.username)+'</td><td>'+escH(u.full_name||'')+'<div class="cm">'+escH(u.role)+(u.is_active===false?' · Inactive':'')+'</div></td><td>'+(u.email?escH(u.email):'<span class="tag tr">No email</span>')+'</td><td class="cm">'+(u.last_login?String(u.last_login).slice(0,16).replace('T',' '):'Never')+'</td><td style="white-space:nowrap"><button class="btn btn-g btn-sm" onclick="editLoginEmail('+tid+','+u.id+',\''+escH(u.email||'').replace(/'/g,'')+'\')">Email</button> <button class="btn btn-p btn-sm" onclick="ownerResetPw('+tid+','+u.id+','+(u.email?1:0)+')">Reset Password</button></td></tr>';}).join('')||'<tr><td colspan="5" class="cm" style="text-align:center;padding:14px">No users. Add an admin with + Admin.</td></tr>';
  modal('m-logins','Login Details · '+escH(c.name||''),'<div class="sx-grid" style="margin-bottom:12px"><div><div class="sx-k">Client Code</div><div class="sx-v">'+escH(c.client_code||'Not set')+'</div></div><div><div class="sx-k">Billing Email</div><div class="sx-v" style="font-size:13px">'+escH(c.billing_email||'—')+'</div></div></div>'+
    (c.client_code?'':'<div class="sx-banner sx-gold" style="font-weight:500">This client has no client code. Set one with Edit so they can sign in with the client code.</div>')+
    '<div class="tw"><table><thead><tr><th>Username</th><th>Name</th><th>Email</th><th>Last sign-in</th><th></th></tr></thead><tbody>'+rows+'</tbody></table></div><div id="lg-out"></div><p class="cm" style="margin-top:10px">Passwords are stored encrypted and cannot be seen. Use Reset Password to give the client a new one.</p>',
    '<button class="btn btn-g" onclick="closeM(\'m-logins\')">Close</button>',760);
};
window.editLoginEmail=async function(tid,uid,cur){var em=prompt('Email for this user (used for password recovery):',cur||'');if(em===null)return;
  var r=await api('PUT','/users/'+uid,{email:em.trim()});if(r&&!r.error){toast('Email saved','ok');openTenantLogins(tid);}};
window.ownerResetPw=async function(tid,uid,hasEmail){
  if(!confirm('Reset this user’s password? The old password will stop working.'))return;
  var send=hasEmail?confirm('Also email the new password to the user?'):false;
  var r=await api('POST','/saas/users/'+uid+'/reset-password',{send_email:send});if(!r||!r.success)return;
  var t=(allTenants||[]).find(function(x){return x.id===tid;})||{};
  var msg='Your login details:\nLink: '+location.origin+'/\nClient Code: '+(t.client_code||'-')+'\nUsername: '+r.username+'\nNew Password: '+r.password+'\nPlease change the password after signing in.';
  window._lgMsg=msg;
  $('lg-out').innerHTML='<div class="cred-box" style="margin-top:12px"><pre>'+escH(msg)+'</pre></div><div style="display:flex;gap:8px;margin-top:8px"><button class="btn btn-g btn-sm" onclick="navigator.clipboard.writeText(window._lgMsg);toast(\'Copied\',\'ok\')">Copy</button><a class="btn btn-wa btn-sm" target="_blank" href="https://wa.me/?text='+encodeURIComponent(msg)+'">Send on WhatsApp</a>'+(r.emailed?'<span class="tag tgr">Emailed</span>':'')+'</div>';
  toast('Password reset','ok');
};
window.deleteClient=async function(tid){
  var t=(allTenants||[]).find(function(x){return x.id===tid;});if(!t)return;var code=t.client_code||t.name;
  if(!confirm('Delete client "'+t.name+'" completely?\n\nAll its students, fees, documents, users and invoices will be permanently deleted. Download their Backup first if you may need it.'))return;
  var typed=prompt('This cannot be undone. Type "'+code+'" to confirm:');if(typed===null)return;
  var r=await api('POST','/saas/tenants/'+tid+'/purge',{confirm:typed.trim(),remove_client:true});
  if(r&&r.success){toast('Client deleted','ok');if(typeof loadTenants==='function')loadTenants();loadOwnerOverview();}
};

/* ------------------------------------------------------------------ user list: status, enable / disable, delete */
function userRows(data){
  var me=(currentUser||{}).id,adm=isAdm();
  return (data||[]).map(function(u){
    var owner=u.username==='admin'&&u.role==='Super Admin',self=u.id===me,isA=u.role==='Admin'||u.role==='Super Admin';
    var acts;
    if(owner)acts='<span class="cm">Owner</span>';
    else if(self)acts='<span class="cm">You</span> <button class="btn btn-g btn-sm" onclick="editUser('+u.id+')">Edit</button>';
    else if(isA&&!adm)acts='<span class="cm">Admin only</span>';
    else acts='<div style="display:flex;gap:4px;flex-wrap:wrap"><button class="btn btn-g btn-sm" onclick="editUser('+u.id+')" title="Name, role, permissions, password">Edit</button>'+
      (u.is_active===false?'<button class="btn btn-p btn-sm" onclick="setUserActive('+u.id+',true)" title="Allow this user to sign in again">Enable</button>':'<button class="btn btn-g btn-sm" onclick="setUserActive('+u.id+',false)" title="Block sign-in but keep the account">Disable</button>')+
      '<button class="btn btn-r btn-sm" onclick="delUser('+u.id+')" title="Delete permanently">&#128465;</button></div>';
    var last=u.last_login?String(u.last_login).slice(0,16).replace('T',' '):'Never';
    return '<tr'+(u.is_active===false?' style="opacity:.65"':'')+'><td class="cmo">'+escH(u.username)+'</td><td class="cp">'+escH(u.full_name||'')+(u.email?'<div class="cm">'+escH(u.email)+'</div>':'')+'</td><td><span class="tag '+(u.role==='Super Admin'?'tgr':u.role==='Admin'?'tg':'tsl')+'">'+escH(u.role||'Staff')+'</span></td><td>'+(u.is_active===false?'<span class="tag tr">Disabled</span>':'<span class="tag tgr">Active</span>')+'</td><td class="cm" style="white-space:nowrap">'+escH(last)+'</td><td>'+acts+'</td></tr>';
  }).join('')||'<tr><td colspan="6" style="text-align:center;padding:18px;color:var(--slate)">No users yet</td></tr>';
}
function refreshUserTables(){
  var t=$('users-table');if(t&&(allUsers||[]).length&&!/permission/.test(t.textContent))t.innerHTML=userRows(allUsers.filter(function(u){return u.tenant_id===currentUser.tenant_id;}));
  var tu=$('tenant-users-id'),m=$('m-tenant-users');if(tu&&tu.value&&m&&m.classList.contains('open'))openTenantUsers(parseInt(tu.value));
}
var _ls2=loadSettings;loadSettings=async function(){var r=await _ls2.apply(this,arguments);var t=$('users-table');if(t&&!/permission/.test(t.textContent))t.innerHTML=userRows(allUsers);return r;};
var _otu=openTenantUsers;openTenantUsers=async function(id){var r=await _otu.apply(this,arguments);var tb=$('tenant-users-table');if(tb)tb.innerHTML=userRows(allUsers);return r;};
window.setUserActive=async function(id,on){
  var u=(allUsers||[]).find(function(x){return x.id===id;})||{};
  if(!on&&!confirm('Disable '+(u.full_name||u.username)+'?\n\nThey will be signed out and cannot sign in until you enable the account again. Their records stay as they are.'))return;
  var r=await api('POST','/users/'+id+'/status',{active:on});if(r&&r.success){toast(on?'User enabled':'User disabled','ok');u.is_active=on;await loadSettings();refreshUserTables();}
};
delUser=async function(id){
  var u=(allUsers||[]).find(function(x){return x.id===id;})||{};
  if(!confirm('Delete '+(u.full_name||u.username)+' permanently?\n\nStudents, fees and other records they entered are kept; only the user account is removed. To stop them signing in temporarily, use Disable instead.'))return;
  var r=await api('DELETE','/users/'+id);if(!r||!r.success)return;
  allUsers=(allUsers||[]).filter(function(x){return x.id!==id;});toast('User deleted','ok');await loadSettings();refreshUserTables();
};

/* ------------------------------------------------------------------ Party Khata: delete party */
var _lk=loadKhata;
loadKhata=async function(){
  var r=await _lk.apply(this,arguments);
  var canM=perm(_khKind==='Mediator'?'can_manage_associates':'can_manage_references');if(!canM)return r;
  document.querySelectorAll('#kh-table button[onclick^="openPartyForm("]').forEach(function(b){if(b.nextSibling&&b.nextSibling.dataset&&b.nextSibling.dataset.del)return;
    var id=(b.getAttribute('onclick').match(/\d+/)||[])[0];b.insertAdjacentHTML('afterend','<button class="btn btn-r btn-sm" data-del="1" title="Delete this party" onclick="deleteParty('+id+')">&#128465;</button>');});
  return r;
};
window.deleteParty=async function(id){
  var p=(_parties||[]).find(function(x){return x.id===id;})||{};
  if(!confirm('Delete '+(p.name||'this party')+'?'))return;
  var r=await fetch('/api/parties/'+id,{method:'DELETE',headers:{'X-CSRF-Token':csrfToken||''},credentials:'same-origin'});var d=await r.json().catch(function(){return {};});
  if(r.ok){toast('Deleted','ok');loadKhata();return;}
  if(r.status===409){
    if(confirm(d.error+'\n\nTheir khata history cannot be deleted. Mark '+(p.name||'them')+' as Inactive so they are hidden from new entries?')){
      var u=await api('PUT','/parties/'+id,{name:p.name,phone:p.phone,email:p.email,universities:p.universities,notes:p.notes,opening_balance:p.opening_balance,is_active:false});
      if(u&&!u.error){toast('Marked inactive','ok');loadKhata();}
    }return;}
  toast(d.error||'Could not delete','er');
};

/* ------------------------------------------------------------------ Mediators / Providers pages: show the people from Party Khata */
var _lis=loadIncStats;
loadIncStats=async function(){
  var r=await _lis.apply(this,arguments);
  var kind=incTab==='associate'?'Mediator':'Provider',label=kind==='Mediator'?'University Mediators':'Admission Providers';
  var prm=incPerms();if(!(kind==='Mediator'?prm.vA:prm.vR))return r;
  var parties=(await api('GET','/parties?kind='+kind)||[]);if(!Array.isArray(parties))parties=[];
  parties=parties.filter(function(p){return p.kind===kind||!p.kind;});
  var tot=parties.reduce(function(a,p){a.c+=+p.commission||0;a.p+=+p.paid||0;a.b+=Math.max(+p.balance||0,0);return a;},{c:0,p:0,b:0});
  $('inc-stats').innerHTML='<div class="sc blue"><div class="sc-lbl">'+label+'</div><div class="sc-val">'+parties.length+'</div><div class="sc-sub">People in Party Khata</div></div><div class="sc gold"><div class="sc-lbl">Commission Decided</div><div class="sc-val">'+fmt(tot.c)+'</div></div><div class="sc green"><div class="sc-lbl">Paid</div><div class="sc-val">'+fmt(tot.p)+'</div></div><div class="sc rose"><div class="sc-lbl">Balance to Pay</div><div class="sc-val">'+fmt(tot.b)+'</div></div>';
  var box=$('inc-people');if(!box){box=el('<div class="card" id="inc-people" style="margin-bottom:16px"></div>');$('inc-stats').parentNode.insertBefore(box,$('inc-stats').nextSibling);}
  var canM=kind==='Mediator'?prm.mA:prm.mR;
  box.innerHTML='<div class="card-hd"><div><div class="card-title">'+label+'</div><div class="card-sub">Everyone added in Party Khata. Add a commission for a student to start their account.</div></div><div class="card-acts"><button class="btn btn-g btn-sm" onclick="nav(\'khata\',document.querySelector(\'.nv[onclick*=khata]\'));setTimeout(function(){khTab(\''+kind+'\')},200)">Open Party Khata</button></div></div>'+
    '<div class="tw"><table><thead><tr><th>Name</th><th>Phone</th><th>Students</th><th>Commission</th><th>Paid</th><th>Balance</th><th></th></tr></thead><tbody>'+
    (parties.map(function(p){return '<tr'+(p.is_active===false?' style="opacity:.6"':'')+'><td class="cp">'+escH(p.name)+(p.is_active===false?' <span class="tag tr">Inactive</span>':'')+'</td><td class="cm">'+escH(p.phone||'—')+'</td><td class="cmo">'+(p.students||0)+'</td><td class="cmo">'+fmt(p.commission)+'</td><td class="cmo" style="color:var(--em)">'+fmt(p.paid)+'</td><td class="cmo" style="font-weight:800;color:'+((+p.balance||0)>0?'var(--rose)':'var(--em)')+'">'+fmt(p.balance)+'</td><td style="white-space:nowrap"><button class="btn btn-g btn-sm" onclick="openPartyKhata('+p.id+')">Khata</button>'+(canM&&p.is_active!==false?' <button class="btn btn-p btn-sm" onclick="addCommissionFor('+p.id+')">+ Commission</button>':'')+'</td></tr>';}).join('')||'<tr><td colspan="7" style="text-align:center;padding:16px;color:var(--slate)">No '+label.toLowerCase()+' yet. Add them in Party Khata.</td></tr>')+'</tbody></table></div>';
  window._incParties=parties;
  return r;
};
window.addCommissionFor=function(id){
  var p=(window._incParties||[]).find(function(x){return x.id===id;})||{};openIncModal();
  var pre=incTab==='associate'?'ma':'mr';setTimeout(function(){if($(pre+'-name'))$(pre+'-name').value=p.name||'';if($(pre+'-phone'))$(pre+'-phone').value=p.phone||'';if($(pre+'-email'))$(pre+'-email').value=p.email||'';var s=$(pre+'-s');if(s)s.focus();},50);
};

/* ------------------------------------------------------------------ multi import: new sheets and names */
(function(){
  if(typeof MULTI_IMPORT_SHEETS==='undefined')return;
  var S=MULTI_IMPORT_SHEETS,old={a:S['Associates'],r:S['References']};
  delete S['Associates'];delete S['References'];
  S['University Mediators']={headers:['Mediator Name *','Phone','Student Name','Work Done','Decided Amount *','Paid Amount','Payment Date','Payment Mode','UTR','Remarks'],example:['Preetam','9999999999','Bansude Rahul','Admission','25000','10000','2026-05-20','Online','','Part paid']};
  S['Admission Providers']={headers:['Provider Name *','Phone','Student Name','University','Decided Amount *','Paid Amount','Payment Date','Payment Mode','UTR','Remarks'],example:['Ravi Agent','9999999998','Bansude Rahul','Sikkim Alpine University','15000','5000','2026-05-20','Online','','Part paid']};
  S['Parties']={headers:['Kind *','Name *','Phone','Email','Universities','Opening Balance','Notes'],example:['Mediator','Preetam','9999999999','preetam@example.com','Sikkim Alpine University','0','University side']};
  S['Expenses']={headers:['Date','Category *','Amount *','Paid To','Payment Mode','Remarks'],example:['2026-05-01','Office Rent','15000','Landlord','Bank Transfer','May rent']};
  S['Document Register']={headers:['Student ID','Student Name *','Mobile','Direction *','Document Type *','Copy','Received Date','Received From','Sent Date','Sent To','Sent Via','Returned Date','Ref No','Remarks'],example:['317','Bansude Rahul','','To University','10th Marksheet','Original','2026-05-12','Student','2026-05-15','University office','Courier','','','']};
  S['Leads']={headers:['Name *','Mobile','Email','Course','University','Source','Status','Follow-up Date','Remarks'],example:['Amit Kumar','9876543210','','PhD','Sikkim Alpine University','Walk-in','New','2026-05-25','Interested in Physics']};
  window._sxOldSheets=old;

/* ------------------------------------------------------------------ owner: create a client's Admin login in one step */
function adminFormHtml(px){
  return '<div class="form-grid" style="padding:0"><div class="fg"><label class="fl">Admin Name *</label><input class="fi" id="'+px+'-name" placeholder="e.g. Nimish Sharma"></div>'+
    '<div class="fg"><label class="fl">Username * <span class="tip" data-tip="Login ID for the client. The client can also sign in with just the Client Code and password.">i</span></label><input class="fi" id="'+px+'-user" placeholder="e.g. nimish" autocomplete="off"></div>'+
    '<div class="fg"><label class="fl">Mobile <span class="tip" data-tip="If you leave Password blank, this mobile number becomes the password.">i</span></label><input class="fi" id="'+px+'-mob" inputmode="numeric" maxlength="14" placeholder="10-digit mobile"></div>'+
    '<div class="fg"><label class="fl">Email <span class="tip" data-tip="Used for Forgot password and sign-in codes.">i</span></label><input class="fi" id="'+px+'-email" type="email" autocomplete="off"></div>'+
    '<div class="fg full"><label class="fl">Password <span class="tip" data-tip="Leave blank to use the mobile number as the password. The client should change it after the first sign-in.">i</span></label><input class="fi" id="'+px+'-pw" type="text" autocomplete="new-password" placeholder="Blank = mobile number"></div></div>';
}
function adminFormVals(px){var g=function(k){var el=$(px+'-'+k);return el?el.value.trim():'';};
  return {full_name:g('name'),username:g('user'),mobile:g('mob'),email:g('email'),password:g('pw')};}
function adminCredsHtml(t,r,mobile){
  var msg='Your '+(t.name||'')+' login details:\nLink: '+location.origin+'/\nClient Code: '+(r.client_code||t.client_code||'-')+'\nUsername: '+r.username+'\nPassword: '+r.password+(r.password_is_mobile?' (your mobile number)':'')+'\n\nYou can sign in with Client Code + Password, or Username + Password. Please change the password after signing in.';
  window._admMsg=msg;var wa=(mobile||'').replace(/\D/g,'').slice(-10);
  return '<div class="cred-box" style="margin-top:12px"><div class="cp" style="margin-bottom:6px">Admin login created. Share these details with the client:</div><pre>'+escH(msg)+'</pre></div><div style="display:flex;gap:8px;margin-top:8px"><button class="btn btn-g btn-sm" onclick="navigator.clipboard.writeText(window._admMsg);toast(\'Copied\',\'ok\')">Copy</button><a class="btn btn-wa btn-sm" target="_blank" href="https://wa.me/'+(wa?'91'+wa:'')+'?text='+encodeURIComponent(msg)+'">Send on WhatsApp</a></div>';
}
window.openTenantAdmin=function(tid){
  var t=(allTenants||[]).find(function(x){return x.id===tid;})||{};
  modal('m-tadmin','Create Admin Login · '+escH(t.name||''),
    '<p class="cm" style="margin:0 0 12px">This is the client’s main login. After signing in, the client creates logins for their own staff from Settings › Users.</p>'+
    (t.client_code?'':'<div class="sx-banner sx-gold" style="font-weight:500">This client has no Client Code yet. Set one with Edit so they can sign in with the code.</div>')+
    adminFormHtml('ta')+'<div id="ta-out"></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-tadmin\')">Close</button><button class="btn btn-p" id="ta-save" onclick="saveTenantAdmin('+tid+')">Create Login</button>',680);
};
window.saveTenantAdmin=async function(tid){
  var b=adminFormVals('ta');if(!b.full_name||!b.username){toast('Enter the admin name and username','er');return;}
  if(!b.password&&!b.mobile){toast('Enter a mobile number or a password','er');return;}
  var r=await api('POST','/saas/tenants/'+tid+'/admin',b);if(!r||!r.success)return;
  var t=(allTenants||[]).find(function(x){return x.id===tid;})||{};
  $('ta-out').innerHTML=adminCredsHtml(t,r,b.mobile);$('ta-save').style.display='none';
  toast('Admin login created','ok');if(typeof loadTenants==='function')loadTenants();
};
// "+ Admin" button and the Users window's "+ Add User" open the simple form
openTenantUser=function(id){if(isOwner())return openTenantAdmin(id);};
var _otl=openTenantLogins;window.openTenantLogins=async function(tid){
  await _otl(tid);var body=document.querySelector('#m-logins tbody');
  if(body&&/No users/.test(body.textContent))body.innerHTML='<tr><td colspan="5" style="text-align:center;padding:16px"><div class="cm" style="margin-bottom:8px">This client has no login yet.</div><button class="btn btn-p btn-sm" onclick="closeM(\'m-logins\');openTenantAdmin('+tid+')">+ Create Admin Login</button></td></tr>';
  else if(body){var m=document.querySelector('#m-logins .tw');if(m&&!document.getElementById('lg-addadm'))m.insertAdjacentHTML('afterend','<div style="margin-top:8px"><button id="lg-addadm" class="btn btn-g btn-sm" onclick="closeM(\'m-logins\');openTenantAdmin('+tid+')">+ Add another Admin</button></div>');}
};
(function(){var b=document.querySelector('#m-tenant-users button[onclick^="openTenantUser"]');if(b)b.textContent='+ Add Admin';})();
var _otu2=openTenantUsers;openTenantUsers=async function(id){var r=await _otu2.apply(this,arguments);var tb=$('tenant-users-table');
  if(tb&&/No users yet/.test(tb.textContent))tb.innerHTML='<tr><td colspan="6" style="text-align:center;padding:18px"><div class="cm" style="margin-bottom:8px">No login yet. Create the client’s Admin login — the client then adds their own staff.</div><button class="btn btn-p btn-sm" onclick="closeM(\'m-tenant-users\');openTenantAdmin('+id+')">+ Create Admin Login</button></td></tr>';return r;};
// Add Client: optional admin login section, created right after the client is saved
var _otm=openTenantModal;openTenantModal=function(){_otm.apply(this,arguments);var w=$('tc-admin-wrap');
  if(!w){var g=document.querySelector('#m-tenant .form-grid');if(!g)return;g.insertAdjacentHTML('afterend','<div id="tc-admin-wrap" style="padding:0 18px 6px"><div style="font-size:13px;font-weight:700;margin:6px 0 8px">Client Admin Login <span class="tip" data-tip="Creates the client’s main login together with the client. You can also do it later with + Admin.">i</span></div>'+adminFormHtml('tc')+'</div>');w=$('tc-admin-wrap');}
  w.style.display='';['name','user','mob','email','pw'].forEach(function(k){var el=$('tc-'+k);if(el)el.value='';});};
var _et=editTenant;editTenant=function(){var r=_et.apply(this,arguments);var w=$('tc-admin-wrap');if(w)w.style.display='none';return r;};
var _st=saveTenant;saveTenant=async function(){
  var isNew=!$('tenant-id').value,w=$('tc-admin-wrap'),b=(isNew&&w&&w.style.display!=='none')?adminFormVals('tc'):null,name=$('tenant-name').value.trim();
  if(b&&(b.full_name||b.username||b.mobile||b.password)){
    if(!b.full_name||!b.username){toast('Enter the admin name and username, or leave the Admin Login section empty','er');return;}
    if(!b.password&&!b.mobile){toast('Enter the admin mobile number or a password','er');return;}
  }else b=null;
  await _st.apply(this,arguments);
  if(!b)return;var t=(allTenants||[]).find(function(x){return (x.name||'').toLowerCase()===name.toLowerCase();});if(!t)return;
  var r=await api('POST','/saas/tenants/'+t.id+'/admin',b);if(!r||!r.success){toast('Client saved, but the admin login was not created. Use + Admin.','er');return;}
  modal('m-tadmin','Client Created · '+escH(t.name),adminCredsHtml(t,r,b.mobile),'<button class="btn btn-p" onclick="closeM(\'m-tadmin\')">Done</button>',640);loadTenants();
};


/* ------------------------------------------------------------------ Partner Access: "Portal Access" tab (what each partner can see / do) */
var PA_SHORT={pendency_tools:'Pendency Msg & Excel',view_leads:'Leads',view_pendency:'Doc Pendency',university_documents:'Univ. Documents',confirm_delivery:'Confirm Delivery',view_photos:'Photos',view_progress:'Progress',view_phd_topics:'Ph.D Topics',view_students:'Students',add_students:'Add Admissions',upload_documents:'Upload Docs',show_fees:'Student Fees',view_earnings:'Earnings',view_payments:'Payments',view_statement:'Statement',referral_link:'Referral Link',view_announcements:'Announcements'};
var PA={perms:[],partners:[],sel:{}};
function paTabs(){
  var v=$('view-partners');if(!v||$('pa-tabs'))return;
  var card=v.querySelector('.card');
  card.insertAdjacentHTML('beforebegin','<div class="acct-tabs" id="pa-tabs" style="margin-bottom:14px"><button class="acct-tab active" data-k="list" onclick="paShow(\'list\')">Partners</button><button class="acct-tab" data-k="access" onclick="paShow(\'access\')">Portal Access</button></div>');
  card.id=card.id||'pa-list-card';
  card.insertAdjacentHTML('afterend','<div class="card" id="pa-access-card" style="display:none"><div class="card-hd"><div><div class="card-title">Portal Access <span class="tip" data-tip="Choose what each mediator or provider can see and do in the Partner Portal. Tick partners on the left to change many at once.">i</span></div><div class="card-sub">What each partner can see and do in the Partner Portal</div></div></div><div id="pa-bulk" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:0 18px 12px"></div><div class="tw"><table><thead id="pa-head"></thead><tbody id="pa-body"></tbody></table></div></div>');
}
window.paShow=function(k){paTabs();document.querySelectorAll('#pa-tabs .acct-tab').forEach(function(b){b.classList.toggle('active',b.dataset.k===k);});
  var lc=$('view-partners').querySelector('.card:not(#pa-access-card)');if(lc)lc.style.display=k==='list'?'':'none';$('pa-access-card').style.display=k==='access'?'':'none';if(k==='access')paLoad();};
window.paLoad=async function(){var r=await api('GET','/partners/access');if(!r)return;PA.perms=r.perms||[];PA.partners=r.partners||[];
  var keep={};PA.partners.forEach(function(p){if(PA.sel[p.id])keep[p.id]=1;});PA.sel=keep;paRender();};
function paRender(){
  var all=PA.partners.length&&PA.partners.every(function(p){return PA.sel[p.id];});
  $('pa-head').innerHTML='<tr><th style="width:34px"><input type="checkbox" '+(all?'checked':'')+' onchange="paSelAll(this.checked)" title="Select all"></th><th>Partner</th>'+PA.perms.map(function(x){return '<th style="text-align:center;white-space:nowrap">'+escH(PA_SHORT[x.key]||x.key)+' <span class="tip" data-tip="'+escH(x.label)+'">i</span></th>';}).join('')+'</tr>';
  $('pa-body').innerHTML=PA.partners.length?PA.partners.map(function(p){return '<tr><td><input type="checkbox" '+(PA.sel[p.id]?'checked':'')+' onchange="paSel('+p.id+',this.checked)"></td><td><b>'+escH(p.name)+'</b><div class="cm" style="font-size:11.5px">'+(p.kind==='associate'?'Mediator':'Provider')+(p.is_active?'':' · Disabled')+'</div></td>'+
    PA.perms.map(function(x){return '<td style="text-align:center"><input type="checkbox" style="width:17px;height:17px;cursor:pointer" '+(p.perms[x.key]?'checked':'')+' onchange="paSet(['+p.id+'],\''+x.key+'\',this.checked)"></td>';}).join('')+'</tr>';}).join(''):'<tr><td colspan="'+(PA.perms.length+2)+'" style="text-align:center;padding:18px" class="cm">No partner logins yet. Create one in the Partners tab.</td></tr>';
  var n=Object.keys(PA.sel).length;
  $('pa-bulk').innerHTML=n?'<b style="font-size:13px">'+n+' selected:</b><select class="fs" id="pa-bk" style="width:auto"><option value="*">All access</option>'+PA.perms.map(function(x){return '<option value="'+x.key+'">'+escH(PA_SHORT[x.key])+'</option>';}).join('')+'</select><button class="btn btn-p btn-sm" onclick="paBulk(true)">Allow</button><button class="btn btn-g btn-sm" onclick="paBulk(false)">Block</button>':'<span class="cm" style="font-size:12.5px">Tick partners to change their access together, or click a box to change one partner.</span>';
}
window.paSel=function(id,on){if(on)PA.sel[id]=1;else delete PA.sel[id];paRender();};
window.paSelAll=function(on){PA.sel={};if(on)PA.partners.forEach(function(p){PA.sel[p.id]=1;});paRender();};
window.paSet=async function(ids,key,on){var perms={};if(key==='*')PA.perms.forEach(function(x){perms[x.key]=on;});else perms[key]=on;
  var r=await api('POST','/partners/access',{ids:ids,perms:perms});if(r&&r.success){toast('Access updated'+(ids.length>1?' for '+ids.length+' partners':''),'ok');}await paLoad();};
window.paBulk=function(on){var ids=Object.keys(PA.sel).map(Number);if(!ids.length)return;paSet(ids,$('pa-bk').value,on);};
var _lp=loadPartners;loadPartners=async function(){var r=await _lp.apply(this,arguments);paTabs();if($('pa-access-card')&&$('pa-access-card').style.display!=='none')paLoad();return r;};


/* ------------------------------------------------------------------ Ph.D research topics: field in the student form + PhD Topics page */
var TOPIC_ST=['Proposed','Submitted','Approved','Changed','Rejected'];
function topicFields(){
  if($('f-topic'))return;var g=$('f-guide');if(!g)return;var fg=g.closest('.fg');
  fg.insertAdjacentHTML('afterend','<div class="fg full" id="fg-topic"><label class="fl">Ph.D Research Topic <span class="tip" data-tip="Kept only for Ph.D students. Partners can see it only if you allow Ph.D Topics in Partner Access › Portal Access.">i</span></label><textarea class="ft" id="f-topic" maxlength="500" style="min-height:60px" placeholder="Title of the research topic"></textarea></div><div class="fg" id="fg-topic-st"><label class="fl">Topic Status</label><select class="fs" id="f-topic-st"><option value="">Select</option>'+TOPIC_ST.map(function(x){return '<option>'+x+'</option>';}).join('')+'</select></div>');
}
var _acr=applyCourseRules;applyCourseRules=function(){topicFields();_acr.apply(this,arguments);var phd=courseLevel(v('f-course'))==='PHD';['fg-topic','fg-topic-st'].forEach(function(id){if($(id))$(id).style.display=phd?'':'none';});};
var _es4=editStudent;editStudent=async function(id){var r=await _es4.apply(this,arguments);topicFields();
  var s=(allStudents||[]).find(function(x){return x.id===id;});if(!s||s.research_topic===undefined)s=await api('GET','/students/'+id)||{};
  if($('f-topic'))$('f-topic').value=s.research_topic||'';if($('f-topic-st'))$('f-topic-st').value=s.topic_status||'';applyCourseRules();return r;};
var _rf4=resetForm;resetForm=function(){var r=_rf4.apply(this,arguments);topicFields();if($('f-topic'))$('f-topic').value='';if($('f-topic-st'))$('f-topic-st').value='';return r;};
var _apiT=api;api=async function(method,path,body){
  if(body&&typeof body==='object'&&((method==='POST'&&path==='/students')||(method==='PUT'&&/^\/students\/\d+$/.test(path)))&&$('f-topic')&&courseLevel(body.course||v('f-course'))==='PHD'){
    body.research_topic=v('f-topic');body.topic_status=v('f-topic-st')||(v('f-topic')?'Proposed':'');}
  return _apiT.apply(this,arguments);};
function buildTopics(){
  if($('view-phdtopics'))return;var anchor=$('view-phdext');if(!anchor)return;
  anchor.parentNode.insertBefore(el('<div class="view" id="view-phdtopics"><div class="card"><div class="card-hd"><div><div class="card-title">Ph.D Research Topics <span class="tip" data-tip="Topics of all Ph.D students. Add or change a topic here or in the student form (Academic step).">i</span></div><div class="card-sub" id="tp-sub">Research topics of Ph.D students</div></div><div class="card-acts"><input class="fi" id="tp-q" placeholder="Search student, topic, guide…" style="width:240px" oninput="renderTopics()"><select class="fs" id="tp-f" style="width:auto" onchange="renderTopics()"><option value="">All</option><option value="__none">No topic yet</option>'+TOPIC_ST.map(function(x){return '<option>'+x+'</option>';}).join('')+'</select><button class="btn btn-g btn-sm" onclick="exportTopics()">Excel</button></div></div><div class="tw"><table><thead><tr><th>Student</th><th>University</th><th>Guide</th><th style="min-width:280px">Research Topic</th><th>Status</th><th>Updated</th><th></th></tr></thead><tbody id="tp-body"></tbody></table></div></div></div>'),anchor.nextSibling);
  var b=navBtn('phdext');if(b&&!navBtn('phdtopics'))b.insertAdjacentElement('afterend',el('<button class="nv" onclick="nav(\'phdtopics\',this)"><span class="ni"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg></span>PhD Topics</button>'));
  if(typeof TITLES==='object')TITLES.phdtopics='PhD Topics';
}
var _tp=[];
window.loadTopics=async function(){_tp=await api('GET','/phd-topics')||[];renderTopics();};
window.renderTopics=function(){var qv=(v('tp-q')||'').toLowerCase(),f=v('tp-f');
  var rows=_tp.filter(function(r){if(f==='__none'&&r.research_topic)return false;if(f&&f!=='__none'&&r.topic_status!==f)return false;return !qv||[r.name,r.research_topic,r.guide,r.university,r.student_code].join(' ').toLowerCase().indexOf(qv)!==-1;});
  var withT=_tp.filter(function(r){return r.research_topic;}).length;$('tp-sub').textContent=_tp.length+' Ph.D students · '+withT+' with a topic · '+(_tp.length-withT)+' without';
  var cls={Approved:'tg',Rejected:'tr',Changed:'ta',Submitted:'tb',Proposed:'tsl'};
  $('tp-body').innerHTML=rows.length?rows.map(function(r){return '<tr><td><b>'+escH(r.name)+'</b><div class="cm" style="font-size:11.5px">'+escH(r.student_code||'')+'</div></td><td>'+escH(r.university||'—')+'</td><td>'+escH(r.guide||'—')+'</td><td style="white-space:normal">'+(r.research_topic?escH(r.research_topic):'<span class="cm">Not added</span>')+'</td><td>'+(r.topic_status?'<span class="tag '+(cls[r.topic_status]||'tsl')+'">'+escH(r.topic_status)+'</span>':'—')+'</td><td>'+(r.topic_updated_at?fmtDay(String(r.topic_updated_at).slice(0,10)):'—')+'</td><td><button class="btn btn-g btn-sm" onclick="editTopic('+r.id+')">'+(r.research_topic?'Edit':'+ Add')+'</button></td></tr>';}).join(''):'<tr><td colspan="7" style="text-align:center;padding:20px" class="cm">No Ph.D students found.</td></tr>';};
window.editTopic=function(id){var r=_tp.find(function(x){return x.id===id;})||{};
  modal('m-topic','Research Topic · '+escH(r.name||''),'<div class="form-grid" style="padding:0"><div class="fg full"><label class="fl">Research Topic</label><textarea class="ft" id="tp-t" maxlength="500" style="min-height:90px">'+escH(r.research_topic||'')+'</textarea></div><div class="fg"><label class="fl">Status</label><select class="fs" id="tp-s">'+TOPIC_ST.map(function(x){return '<option'+(x===(r.topic_status||'Proposed')?' selected':'')+'>'+x+'</option>';}).join('')+'</select></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-topic\')">Cancel</button><button class="btn btn-p" onclick="saveTopic('+id+')">Save</button>',560);};
window.saveTopic=async function(id){var r=await api('PUT','/students/'+id+'/phd-topic',{research_topic:v('tp-t'),topic_status:v('tp-s')});if(r&&r.success){closeM('m-topic');toast('Topic saved','ok');loadTopics();}};
window.exportTopics=function(){if(!_tp.length){toast('No data to export','er');return;}dlExcel(['Student','Student No.','University','Guide','Research Topic','Status','Updated'],_tp.map(function(r){return [r.name,r.student_code||'',r.university||'',r.guide||'',r.research_topic||'',r.topic_status||'',String(r.topic_updated_at||'').slice(0,10)];}),'PhD_Topics.xlsx','PhD Topics');};
buildTopics();
var _navT=nav;nav=function(id,btn){buildTopics();var r=_navT.apply(this,arguments);if(id==='phdtopics')loadTopics();return r;};


/* ------------------------------------------------------------------ Document Register: university documents, soft copy then hard copy */
DR_STATUS.from_university=['Soft copy received','Soft copy shared','Hard copy received','Hard copy with Provider','Delivered to Student'];
var DSTEPS=[['soft_received','Soft copy received','Received from',''],['soft_shared','Soft copy shared','Shared with','Via (WhatsApp / Email)'],['hard_received','Hard copy received','Received from',''],['hard_to_provider','Hard copy sent to provider','Provider','Via (courier, hand) / tracking no.'],['hard_to_student','Hard copy handed to student','Handed by','']];
var DCOL={soft_received:['soft_received_date','soft_received_from'],soft_shared:['soft_shared_date','soft_shared_to','soft_shared_via'],hard_received:['hard_received_date','hard_received_from'],hard_to_provider:['hard_to_provider_date','hard_to_provider','hard_via'],hard_to_student:['hard_to_student_date','hard_to_student_by']};
function d10s(x){return x?fmtDay(String(x).slice(0,10)):'';}
function drFromRender(){
  var p=(currentUser&&currentUser.permissions)||{},canEdit=isSA()||p.can_issue_document||p.can_upload_document;
  var st=v('dr-status'),all=(window._docs||[]).filter(function(d){return (d.direction||'from_university')==='from_university';});
  var rows=all.filter(function(d){return !st||d.status===st;});
  $('dr-stats').style.gridTemplateColumns='repeat(5,1fr)';
  $('dr-head').innerHTML='<tr><th>'+(canEdit?'<input type="checkbox" onchange="drAll(this)">':'')+'</th><th>Student</th><th>Document</th><th>Soft copy <span class="tip" data-tip="Scan / PDF from the mediator, shared with the provider or student">i</span></th><th>Hard copy <span class="tip" data-tip="Original from the mediator → sent to the provider → handed to the student">i</span></th><th>Status</th><th>File</th><th></th></tr>';
  function cell(dt,txt,cls){return dt?'<div><span class="tag '+cls+'">'+txt+'</span> <span class="cm">'+d10s(dt)+'</span></div>':'';}
  $('docreg-table').innerHTML=rows.map(function(d){
    var soft=cell(d.soft_received_date,'Received','tb')+(d.soft_received_from?'<div class="cm" style="font-size:11px">from '+escH(d.soft_received_from)+'</div>':'')+cell(d.soft_shared_date,'Shared','tg')+(d.soft_shared_to?'<div class="cm" style="font-size:11px">to '+escH(d.soft_shared_to)+(d.soft_shared_via?' · '+escH(d.soft_shared_via):'')+'</div>':'');
    var hrd=cell(d.hard_received_date||(!d.soft_received_date&&d.received_date),'Received','tb')+((d.hard_received_from||(!d.soft_received_date&&d.received_from))?'<div class="cm" style="font-size:11px">from '+escH(d.hard_received_from||d.received_from)+'</div>':'')+cell(d.hard_to_provider_date,'To provider','ta')+(d.hard_to_provider?'<div class="cm" style="font-size:11px">'+escH(d.hard_to_provider)+(d.hard_via?' · '+escH(d.hard_via):'')+'</div>':'')+cell(d.hard_to_student_date||d.sent_date,'To student','tgr');
    var stc=/Delivered/.test(d.status||'')?'tgr':(/Provider/.test(d.status||'')?'ta':(/shared/.test(d.status||'')?'tg':'tb'));
    var file=d.file_url?'<a class="tag tg" href="'+d.file_url+'" target="_blank">Soft copy</a>':'<span class="cm">—</span>';
    var up=canEdit?'<input type="file" id="dru-'+d.id+'" style="display:none" onchange="uploadSoft('+d.id+',this.files[0])"><button class="btn btn-g btn-sm" title="Attach soft copy" onclick="document.getElementById(\'dru-'+d.id+'\').click()">&#128206;</button>':'';
    var del=(isSA()||p.can_delete_document)?'<button class="btn btn-r btn-sm" onclick="deleteDoc('+d.id+')">&#128465;</button>':'';
    return '<tr class="db-row"><td>'+(canEdit?'<input type="checkbox" '+(_drSel.has(d.id)?'checked':'')+' onchange="drToggle('+d.id+',this.checked)">':'')+'</td><td><div class="cp">'+escH(d.student||d.student_name||'—')+'</div><div class="cm">'+escH(d.university||'')+'</div></td><td>'+escH(d.doc_type||'')+(d.ref_no?'<div class="cm">'+escH(d.ref_no)+'</div>':'')+'</td><td style="min-width:150px">'+(soft||'<span class="cm">Awaited</span>')+'</td><td style="min-width:170px">'+(hrd||'<span class="cm">Awaited</span>')+'</td><td><span class="tag '+stc+'">'+escH(d.status||'')+'</span></td><td>'+file+'</td><td><div style="display:flex;gap:4px">'+(canEdit?'<button class="btn btn-p btn-sm" onclick="openDocTrack('+d.id+')">Update</button>':'')+up+del+'</div></td></tr>';
  }).join('')||'<tr><td colspan="8" style="text-align:center;padding:22px;color:var(--slate)">No documents</td></tr>';
  var b=$('dr-bulk-sent');if(b){var n=_drSel.size;b.style.display=n?'':'none';b.textContent='Update step ('+n+')';b.onclick=openDocStepBulk;}
}
var _ldr=loadDocRegister;loadDocRegister=async function(){var r=await _ldr.apply(this,arguments);var b=$('dr-bulk-sent');
  if(_drDir==='from_university')drFromRender();else{$('dr-stats').style.gridTemplateColumns='repeat(3,1fr)';if(b)b.onclick=function(){openDrBulk('sent');};}return r;};
var _dsu=drSelUI;drSelUI=function(){_dsu.apply(this,arguments);if(_drDir==='from_university'){var b=$('dr-bulk-sent'),n=_drSel.size;if(b){b.style.display=n?'':'none';b.textContent='Update step ('+n+')';b.onclick=openDocStepBulk;}}};
window.uploadSoft=async function(id,f){if(!f)return;var fd=new FormData();fd.append('file',f);var r=await apiUpload('/documents/'+id+'/upload',fd);if(!r)return;
  var d=(window._docs||[]).find(function(x){return x.id===id;})||{};if(!d.soft_received_date)await api('POST','/doc-register/track',{ids:[id],step:'soft_received'});toast('Soft copy attached','ok');loadDocRegister();};
window.openDocTrack=async function(id){var d=(window._docs||[]).find(function(x){return x.id===id;});if(!d)return;
  var sp=d.student_id?(await api('GET','/students/'+d.student_id+'/parties')||{}):{};
  var hint={soft_received:sp.mediator||d.university,hard_received:sp.mediator||d.university,soft_shared:sp.provider||'Student',hard_to_provider:sp.provider||'',hard_to_student:sp.provider||'Institute'};
  modal('m-doctrack',escH(d.doc_type||'Document')+' · '+escH(d.student||''),
    '<div class="cm" style="margin-bottom:10px">Fill the date when each step happens. Leave a date blank if it has not happened yet.'+(sp.mediator||sp.provider?' Mediator: <b>'+escH(sp.mediator||'—')+'</b> · Provider: <b>'+escH(sp.provider||'—')+'</b>':'')+'</div>'+
    '<table style="width:100%"><thead><tr><th style="text-align:left">Step</th><th style="text-align:left">Date</th><th style="text-align:left">Party</th><th style="text-align:left">Via / note</th></tr></thead><tbody>'+DSTEPS.map(function(s){var c=DCOL[s[0]],dt=d[c[0]]||(s[0]==='hard_to_student'?d.sent_date:''),pt=d[c[1]]||'';
      return '<tr><td style="padding:6px 8px 6px 0;font-weight:600;font-size:13px;white-space:nowrap">'+(s[0]==='soft_received'?'<div class="cm" style="font-size:10.5px;text-transform:uppercase;letter-spacing:.05em">Soft copy</div>':s[0]==='hard_received'?'<div class="cm" style="font-size:10.5px;text-transform:uppercase;letter-spacing:.05em;margin-top:6px">Hard copy</div>':'')+s[1]+'</td><td style="padding:4px"><input class="fi" type="date" id="dt-'+s[0]+'-d" value="'+String(dt||'').slice(0,10)+'"></td><td style="padding:4px"><input class="fi" id="dt-'+s[0]+'-p" value="'+escH(pt)+'" placeholder="'+escH(hint[s[0]]||s[2])+'"></td><td style="padding:4px">'+(s[3]?'<input class="fi" id="dt-'+s[0]+'-v" value="'+escH(d[c[2]]||'')+'" placeholder="'+escH(s[3])+'">':'')+'</td></tr>';}).join('')+'</tbody></table>'+
    '<div style="margin-top:10px;display:flex;gap:8px;align-items:center">'+(d.file_url?'<a class="btn btn-g btn-sm" href="'+d.file_url+'" target="_blank">Open soft copy</a>':'<span class="cm">No soft copy attached yet.</span>')+'<label class="btn btn-g btn-sm" style="cursor:pointer">'+(d.file_url?'Replace':'Attach')+' soft copy<input type="file" style="display:none" onchange="closeM(\'m-doctrack\');uploadSoft('+id+',this.files[0])"></label></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-doctrack\')">Cancel</button><button class="btn btn-g" onclick="closeM(\'m-doctrack\');openDocRegEdit('+id+')">Other details</button><button class="btn btn-p" onclick="saveDocTrack('+id+')">Save</button>',760);
  window._dtHint=hint;};
window.saveDocTrack=async function(id){var steps={};DSTEPS.forEach(function(s){var k=s[0],dt=v('dt-'+k+'-d');steps[k]={date:dt||null,party:v('dt-'+k+'-p')||(dt?(window._dtHint||{})[k]||'':''),via:$('dt-'+k+'-v')?v('dt-'+k+'-v'):undefined};});
  var r=await api('PUT','/doc-register/'+id+'/track',{steps:steps});if(r&&!r.error){closeM('m-doctrack');toast('Saved','ok');loadDocRegister();}};
window.openDocStepBulk=function(){var n=_drSel.size;if(!n)return;
  modal('m-docstep','Update '+n+' document'+(n>1?'s':''),'<div class="form-grid" style="padding:0"><div class="fg full"><label class="fl">Step</label><select class="fs" id="ds-step">'+DSTEPS.map(function(s){return '<option value="'+s[0]+'">'+s[1]+'</option>';}).join('')+'</select></div><div class="fg"><label class="fl">Date</label><input class="fi" type="date" id="ds-date" value="'+iso(new Date())+'"></div><div class="fg"><label class="fl">Party <span class="tip" data-tip="Leave blank to use each student’s own mediator or provider.">i</span></label><input class="fi" id="ds-party" placeholder="Automatic"></div><div class="fg full"><label class="fl">Via / note</label><input class="fi" id="ds-via" placeholder="WhatsApp, Email, courier name and tracking no."></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-docstep\')">Cancel</button><button class="btn btn-p" onclick="saveDocStepBulk()">Save</button>',480);};
window.saveDocStepBulk=async function(){var r=await api('POST','/doc-register/track',{ids:[..._drSel],step:v('ds-step'),date:v('ds-date'),party:v('ds-party'),via:v('ds-via')});if(r&&r.success){closeM('m-docstep');toast(r.updated+' document(s) updated','ok');_drSel.clear();loadDocRegister();}};
// Record Documents: what was received (soft / hard / both), and the mediator filled in automatically
var _ddc=draDirChange;draDirChange=async function(){_ddc.apply(this,arguments);var fromU=v('dra-dir')==='from_university';
  var w=$('dra-copy-wrap');if(!w){var f=$('dra-from');if(f){f.closest('.fg').insertAdjacentHTML('afterend','<div class="fg" id="dra-copy-wrap"><label class="fl">What did you receive?</label><select class="fs" id="dra-copy"><option value="soft">Soft copy (scan / PDF)</option><option value="hard">Hard copy (original)</option><option value="both">Both</option></select></div>');w=$('dra-copy-wrap');}}
  if(w)w.style.display=fromU?'':'none';
  if(fromU&&v('dra-student')&&!v('dra-from')){var sp=await api('GET','/students/'+v('dra-student')+'/parties');if(sp&&sp.mediator&&!v('dra-from'))$('dra-from').value=sp.mediator;}};
var _apiD=api;api=async function(method,path,body){if(method==='POST'&&path==='/doc-register'&&body&&body.direction==='from_university'&&$('dra-copy'))body.received_copy=v('dra-copy');return _apiD.apply(this,arguments);};


/* ------------------------------------------------------------------ Doc Pendency: required university documents not yet received (soft / hard) */
var _pd={rows:[],totals:{}},_pdTab='student';
function buildPend(){
  if($('view-docpend'))return;var anchor=$('view-documents');if(!anchor)return;
  anchor.parentNode.insertBefore(el('<div class="view" id="view-docpend"><div class="stats-row" id="pd-stats" style="grid-template-columns:repeat(4,1fr)"></div><div class="card"><div class="card-hd"><div><div class="card-title">Document Pendency <span class="tip" data-tip="Documents needed for each student, by course: from the student, and from the university (soft copy and hard copy separately). A document leaves this list as soon as it is uploaded or recorded in the Document Register.">i</span></div><div class="card-sub">Required documents not yet received: from students and from the university</div></div><div class="card-acts"><input class="fi" id="pd-q" placeholder="Search student, document…" style="width:200px" oninput="renderPend()"><select class="fs" id="pd-med" style="width:auto" onchange="renderPend()"></select><select class="fs" id="pd-prov" style="width:auto" onchange="renderPend()"></select><button class="btn btn-g btn-sm" onclick="exportPend()">Excel</button><button class="btn btn-g btn-sm" onclick="openPartyExcel()" title="One Excel per provider or mediator, to send in bulk">Party-wise Excel</button><button class="btn btn-g btn-sm" id="pd-rules-btn" onclick="openDocRules()">Required Documents</button></div></div>'+
    '<div class="acct-tabs" id="pd-tabs"><button class="acct-tab active" data-k="student" onclick="pdTab(\'student\')">From Student</button><button class="acct-tab" data-k="soft" onclick="pdTab(\'soft\')">Soft Copy Pending</button><button class="acct-tab" data-k="hard" onclick="pdTab(\'hard\')">Hard Copy Pending</button></div><div class="tw"><table><thead><tr><th>Student</th><th>Course / University</th><th>Mediator</th><th>Provider</th><th style="min-width:260px">Pending documents</th><th></th></tr></thead><tbody id="pd-body"></tbody></table></div></div></div>'),anchor);
  var b=navBtn('docs-issued');if(b&&!navBtn('docpend'))b.insertAdjacentElement('afterend',el('<button class="nv" onclick="nav(\'docpend\',this)"><span class="ni"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg></span>Doc Pendency<span class="nb" id="nb-docpend" style="background:var(--gold);display:none">0</span></button>'));
  if(typeof TITLES==='object')TITLES.docpend='Document Pendency';
}
window.pdBadge=async function(){var b=$('nb-docpend');if(!b||!currentUser||!hasMod('documents'))return;var t=await _apiT('GET','/doc-pendency?count=1');if(!t||t.error)return;var n=(t.soft||0)+(t.hard||0)+(t.student||0);b.textContent=n;b.style.display=n?'':'none';b.title=(t.student||0)+' from students, '+t.soft+' soft copies and '+t.hard+' hard copies from the university pending';};
window.loadPend=async function(){_pd=await api('GET','/doc-pendency')||{rows:[],totals:{}};
  var meds={},provs={};_pd.rows.forEach(function(r){if(r.mediator)meds[r.mediator]=1;if(r.provider)provs[r.provider]=1;});
  var m=v('pd-med'),pv=v('pd-prov');$('pd-med').innerHTML='<option value="">All mediators</option>'+Object.keys(meds).sort().map(function(x){return '<option>'+escH(x)+'</option>';}).join('');$('pd-med').value=m;
  $('pd-prov').innerHTML='<option value="">All providers</option>'+Object.keys(provs).sort().map(function(x){return '<option>'+escH(x)+'</option>';}).join('');$('pd-prov').value=pv;
  $('pd-rules-btn').style.display=isAdm()?'':'none';renderPend();pdBadge();};
window.pdTab=function(k){_pdTab=k;document.querySelectorAll('#pd-tabs .acct-tab').forEach(function(b){b.classList.toggle('active',b.dataset.k===k);});renderPend();};
function pdRows(){var qv=(v('pd-q')||'').toLowerCase(),m=v('pd-med'),pv=v('pd-prov');return (_pd.rows||[]).filter(function(r){return r[_pdTab].length&&(!m||r.mediator===m)&&(!pv||r.provider===pv)&&(!qv||[r.name,r.student_code,r.course,r.university,r[_pdTab].join(' ')].join(' ').toLowerCase().indexOf(qv)!==-1);});}
window.renderPend=function(){var t=_pd.totals||{};
  $('pd-stats').innerHTML='<div class="sc gold"><div class="sc-lbl">Students with pending documents</div><div class="sc-val">'+(t.students||0)+'</div></div><div class="sc blue" style="cursor:pointer" onclick="pdTab(\'soft\')"><div class="sc-lbl">Soft copies pending</div><div class="sc-val">'+(t.soft||0)+'</div></div><div class="sc green" style="cursor:pointer" onclick="pdTab(\'hard\')"><div class="sc-lbl">Hard copies pending</div><div class="sc-val">'+(t.hard||0)+'</div></div><div class="sc rose" style="cursor:pointer" onclick="pdTab(\'student\')"><div class="sc-lbl">Pending from students</div><div class="sc-val">'+(t.student||0)+'</div></div>';
  document.querySelector('#pd-tabs [data-k=soft]').textContent='Soft Copy Pending ('+(t.soft||0)+')';document.querySelector('#pd-tabs [data-k=hard]').textContent='Hard Copy Pending ('+(t.hard||0)+')';document.querySelector('#pd-tabs [data-k=student]').textContent='From Student ('+(t.student||0)+')';
  var rows=pdRows(),noRules=!(_pd.rows||[]).length&&!(t.students);
  $('pd-body').innerHTML=rows.length?rows.map(function(r){return '<tr><td><b>'+escH(r.name)+'</b><div class="cm" style="font-size:11.5px">'+escH(r.student_code||'')+'</div></td><td>'+escH(r.course||'')+'<div class="cm">'+escH(r.university||'')+'</div></td><td>'+(r.mediator?'<a href="#" onclick="pdMsg('+r.student_id+',\'mediator\');return false" title="Message the mediator about this student" style="color:var(--sky);font-weight:600">'+escH(r.mediator)+'</a>':'—')+'</td><td>'+(r.provider?'<a href="#" onclick="pdMsg('+r.student_id+',\'provider\');return false" title="Message the provider about this student" style="color:var(--sky);font-weight:600">'+escH(r.provider)+'</a>':'—')+'</td><td style="white-space:normal">'+r[_pdTab].map(function(d){return  '<span class="tag '+(_pdTab==='soft'?'tb':_pdTab==='student'?'tr':'ta')+'" style="margin:2px 4px 2px 0;display:inline-block">'+escH(d)+'</span>';}).join('')+'<div class="cm" style="font-size:11px;margin-top:2px">'+r[_pdTab].length+' of '+(_pdTab==='student'?r.student_required:r.required).length+' pending</div></td><td><div style="display:flex;gap:4px"><button class="btn btn-g btn-sm" onclick="pdMsg('+r.student_id+')" title="Write a message about the pending documents">Message</button><button class="btn btn-p btn-sm" onclick="pdRecord('+r.student_id+')">Record</button></div></td></tr>';}).join(''):'<tr><td colspan="6" style="text-align:center;padding:22px" class="cm">'+(noRules?'No pending documents. '+(isAdm()?'Set the required documents for each course with <b>Required Documents</b>.':''):'Nothing pending here.')+'</td></tr>';};
window.pdRecord=async function(sid){var r=(_pd.rows||[]).find(function(x){return x.student_id===sid;});if(!r)return;
  _drDir=_pdTab==='student'?'to_university':'from_university';openDocRegAdd();var sel=$('dra-student');sel.value=String(sid);try{sel.dispatchEvent(new Event('change'));}catch(e){}
  $('dra-dir').value=_pdTab==='student'?'to_university':'from_university';await draDirChange();if($('dra-copy')&&_pdTab!=='student')$('dra-copy').value=_pdTab;
  _drItems=r[_pdTab].map(function(d){return {doc_type:d,copy_type:_pdTab==='soft'?'Digital':'Original',ref_no:''};});renderDraItems();
  var _o=window._pdAfter;window._pdAfter=true;};
window.exportPend=function(){var rows=pdRows();if(!rows.length){toast('No data to export','er');return;}dlExcel(['Student','Student No.','Course','University','Mediator','Provider','Pending ('+({soft:'soft copy',hard:'hard copy',student:'from student'})[_pdTab]+')'],rows.map(function(r){return [r.name,r.student_code||'',r.course||'',r.university||'',r.mediator||'',r.provider||'',r[_pdTab].join(', ')];}),({soft:'Soft_Copy',hard:'Hard_Copy',student:'Student_Documents'})[_pdTab]+'_Pendency.xlsx','Pendency');};
window.openDocRules=async function(){var r=await api('GET','/doc-pendency/rules');if(!r)return;window._dr=r;window._dpk={};if(!(allDocTypes||[]).length)allDocTypes=await api('GET','/masters/document-types')||[];
  var cs=Object.keys(r.courses||{});
  var sr=r.student||{},scs=Object.keys(sr.courses||{});
  var sec=function(t,tip){return '<div class="fg full" style="margin-top:6px"><div style="font-weight:800;font-size:14px;border-bottom:1px solid var(--bd);padding-bottom:6px">'+t+(tip?' <span class="tip" data-tip="'+tip+'">i</span>':'')+'</div></div>';};
  modal('m-docrules','Required Documents','<div class="cm" style="margin-bottom:10px">Choose the documents needed for each course from your document list (Masters › Document Types), so the names always match. A student shows a document as pending until it is recorded or uploaded.</div>'+
    '<div class="form-grid" style="padding:0">'+sec('Documents from the student','Documents the student must give for admission. Always shown to the student, and to their mediator and provider.')+
    '<div class="fg full"><label class="fl">Ph.D courses</label>'+dpk('SPHD',sr.PHD)+'</div><div class="fg full"><label class="fl">PG courses</label>'+dpk('SPG',sr.PG)+'</div><div class="fg full"><label class="fl">UG courses</label>'+dpk('SUG',sr.UG)+'</div>'+
    '<div class="fg full"><label class="fl">Different list for a particular course</label><div id="dr-scourses">'+scs.map(function(c){return drCourseRow(c,sr.courses[c]||[]);}).join('')+'</div><button class="btn btn-g btn-sm" onclick="document.getElementById(\'dr-scourses\').insertAdjacentHTML(\'beforeend\',drCourseRow(\'\',[]))" style="margin-top:6px">+ Add course</button></div>'+
    sec('Documents from the university','Documents the university issues for the student. Tracked as soft copy and hard copy.')+
    '<div class="fg full"><label class="fl">Ph.D courses</label>'+dpk('PHD',r.PHD)+'</div><div class="fg full"><label class="fl">PG courses</label>'+dpk('PG',r.PG)+'</div><div class="fg full"><label class="fl">UG courses</label>'+dpk('UG',r.UG)+'</div>'+
    '<div class="fg full"><label class="fl">Different list for a particular course <span class="tip" data-tip="Optional. Used instead of the Ph.D / PG / UG list for that course only.">i</span></label><div id="dr-courses">'+cs.map(function(c){return drCourseRow(c,r.courses[c]||[]);}).join('')+'</div><button class="btn btn-g btn-sm" onclick="document.getElementById(\'dr-courses\').insertAdjacentHTML(\'beforeend\',drCourseRow(\'\',[]))" style="margin-top:6px">+ Add course</button></div>'+
    '<div class="fg full"><label class="chk"><input type="checkbox" id="dr-stu" '+(r.student_doc_pendency?'checked':'')+'> Also show pending <b>university</b> documents to students in their portal</label></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-docrules\')">Cancel</button><button class="btn btn-p" onclick="saveDocRules()">Save</button>',760);};
window.drCourseRow=function(c,list){var k='C'+(++_dpkN);return '<div class="dr-crow" data-k="'+k+'" style="display:grid;grid-template-columns:200px 1fr 34px;gap:8px;margin-bottom:8px;align-items:start"><select class="fs dr-c"><option value="">Select course</option>'+(allCourses||[]).map(function(x){var n=x.name||x;return '<option'+(n===c?' selected':'')+'>'+escH(n)+'</option>';}).join('')+(c&&!(allCourses||[]).some(function(x){return (x.name||x)===c;})?'<option selected>'+escH(c)+'</option>':'')+'</select>'+dpk(k,Array.isArray(list)?list:String(list||'').split('\n').filter(Boolean))+'<button class="btn btn-r btn-sm" onclick="this.parentNode.remove()">&#10005;</button></div>';};
// document picker: chips + dropdown of the common document list (Masters › Document Types)
window._dpk={};
function docNames(){var list=(allDocTypes||[]).filter(function(x){return x.is_active!==false;}).map(function(x){return x.name;});return list.filter(function(n,i){return list.indexOf(n)===i;}).sort(function(a,b){return a.localeCompare(b);});}
window.dpk=function(k,sel){window._dpk[k]=(sel||[]).slice();return '<div class="dpk" id="dpk-'+k+'" style="border:1.5px solid var(--bd);border-radius:10px;padding:8px;background:#fff"><div id="dpk-'+k+'-chips" style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:6px">'+dpkChips(k)+'</div><select class="fs" id="dpk-'+k+'-sel" onchange="dpkAdd(\''+k+'\',this)">'+dpkOpts(k)+'</select></div>';};
function dpkChips(k){var s=window._dpk[k]||[];return s.length?s.map(function(n,i){var known=docNames().indexOf(n)!==-1;return '<span class="sx-chip on" style="display:inline-flex;align-items:center;gap:6px'+(known?'':';background:#FFF7ED;color:#9A3412;border-color:#FED7AA')+'" title="'+(known?'':'Not in your document list')+'"><span style="opacity:.6;font-size:11px">'+(i+1)+'.</span>'+escH(n)+'<a href="#" onclick="dpkDel(\''+k+'\','+i+');return false" style="color:inherit;text-decoration:none;font-weight:800" title="Remove">&times;</a></span>';}).join(''):'<span class="cm" style="font-size:12px">No documents chosen</span>';}
function dpkOpts(k){var s=window._dpk[k]||[];return '<option value="">+ Add a document…</option>'+docNames().filter(function(n){return s.indexOf(n)===-1;}).map(function(n){return '<option>'+escH(n)+'</option>';}).join('')+'<option value="__new">+ New document type…</option>';}
function dpkRefresh(k){$('dpk-'+k+'-chips').innerHTML=dpkChips(k);$('dpk-'+k+'-sel').innerHTML=dpkOpts(k);}
window.dpkDel=function(k,i){window._dpk[k].splice(i,1);dpkRefresh(k);};
window.dpkAdd=async function(k,el){var n=el.value;el.value='';if(!n)return;
  if(n==='__new'){n=(prompt('Name of the new document type (it is added to Masters › Document Types for everyone)')||'').replace(/\s+/g,' ').trim();if(!n)return;
    var ex=docNames().find(function(x){return x.toLowerCase()===n.toLowerCase();});
    if(ex)n=ex;else{var r=await api('POST','/masters/document-types',{name:n,category:'University',is_active:true});if(!r||r.error)return;allDocTypes=await api('GET','/masters/document-types')||allDocTypes;Object.keys(window._dpk).forEach(function(x){if($('dpk-'+x+'-sel'))$('dpk-'+x+'-sel').innerHTML=dpkOpts(x);});}}
  if(window._dpk[k].indexOf(n)===-1)window._dpk[k].push(n);dpkRefresh(k);};
window.saveDocRules=async function(){var rows=function(sel){var o={};document.querySelectorAll(sel+' .dr-crow').forEach(function(r){var c=r.querySelector('.dr-c').value,d=window._dpk[r.dataset.k]||[];if(c&&d.length)o[c]=d;});return o;};
  var r=await api('PUT','/doc-pendency/rules',{PHD:_dpk.PHD,PG:_dpk.PG,UG:_dpk.UG,courses:rows('#dr-courses'),student:{PHD:_dpk.SPHD,PG:_dpk.SPG,UG:_dpk.SUG,courses:rows('#dr-scourses')},student_doc_pendency:$('dr-stu').checked});
  if(r&&!r.error){closeM('m-docrules');toast('Required documents saved','ok');try{if(typeof loadMasters==='function')loadMasters();}catch(e){}loadPend();}};
buildPend();
var _navP=nav;nav=function(id,btn){buildPend();var r=_navP.apply(this,arguments);if(id==='docpend')loadPend();else if(id==='dashboard')pdBadge();return r;};
var _ldr2=loadDocRegister;loadDocRegister=async function(){var r=await _ldr2.apply(this,arguments);pdBadge();return r;};
var _apiPd=api;api=async function(method,path,body){var r=await _apiPd.apply(this,arguments);if(method!=='GET'&&/^\/doc-register|^\/documents/.test(path||'')&&r&&!r.error){setTimeout(function(){pdBadge();if($('view-docpend')&&$('view-docpend').classList.contains('active'))loadPend();},300);}return r;};
setTimeout(pdBadge,2500);


/* ------------------------------------------------------------------ Leads: assign to staff or Admission Provider; staff see only their leads */
async function leadAssignees(){var r=await _apiT('GET','/leads/assignees');return r&&!r.error?r:{users:[],partners:[]};}
var _flf=fillLeadForm;fillLeadForm=async function(l){var r=await _flf.apply(this,arguments);var a=await leadAssignees(),sel=$('lead-assigned');if(!sel)return r;
  var prov=a.partners.filter(function(p){return p.kind==='reference';}),med=a.partners.filter(function(p){return p.kind==='associate';});
  sel.innerHTML='<option value="">Not assigned</option><optgroup label="Staff">'+a.users.map(function(u){return '<option value="'+u.id+'">'+escH(u.full_name)+' · '+escH(u.role||'Staff')+'</option>';}).join('')+'</optgroup>'+
    (prov.length?'<optgroup label="Admission Providers">'+prov.map(function(p){return '<option value="p:'+p.id+'">'+escH(p.name)+' (Provider)</option>';}).join('')+'</optgroup>':'')+
    (med.length?'<optgroup label="University Mediators">'+med.map(function(p){return '<option value="p:'+p.id+'">'+escH(p.name)+' (Mediator)</option>';}).join('')+'</optgroup>':'');
  sel.value=(l&&(l.assignee||l.assigned_to))?String(l.assignee||l.assigned_to):'';
  var fg=sel.closest('.fg');if(fg&&!$('lead-assign-tip')){var lb=fg.querySelector('.fl');if(lb)lb.insertAdjacentHTML('beforeend',' <span class="tip" id="lead-assign-tip" data-tip="Staff see only the leads assigned to them. A provider sees the lead in the Partner Portal if Leads is allowed in Partner Access › Portal Access.">i</span>');}
  return r;};
// user form: which leads a staff member sees
function leadScopeField(){if($('nu-leads'))return;var em=$('nu-email');if(!em)return;em.closest('.fg').insertAdjacentHTML('afterend','<div class="fg" id="nu-leads-wrap"><label class="fl">Leads access <span class="tip" data-tip="Admins always see all leads.">i</span></label><select class="fs" id="nu-leads"><option value="assigned">Only leads assigned to them</option><option value="all">All leads</option></select></div>');}
leadScopeField();
var _eu2=editUser;editUser=async function(id){var r=await _eu2.apply(this,arguments);leadScopeField();var u=(allUsers||[]).find(function(x){return x.id===id;})||{};if($('nu-leads'))$('nu-leads').value=u.leads_scope||'assigned';return r;};
var _om2=openM;openM=function(id){_om2.apply(this,arguments);if(id==='m-user'){leadScopeField();if(!v('mu-id')&&$('nu-leads'))$('nu-leads').value='assigned';}};
var _apiLS=api;api=async function(method,path,body){var m=$('m-user'),scope=(m&&m.classList.contains('open')&&$('nu-leads'))?v('nu-leads'):null;
  var isU=body&&typeof body==='object'&&((method==='POST'&&path==='/users')||(method==='PUT'&&/^\/users\/\d+$/.test(path)));
  var r=await _apiLS.apply(this,arguments);
  if(isU&&scope&&r&&!r.error&&isAdm()){var id=method==='PUT'?path.split('/')[2]:(r.id||(r.user&&r.user.id));if(id)await _apiLS('PUT','/users/'+id+'/leads-scope',{scope:scope});}
  return r;};


/* ------------------------------------------------------------------ Doc Pendency: message for one student (to student / provider / mediator), party-wise Excel */
function pdList(t,l){return l&&l.length?'\n'+t+':\n'+l.map(function(d,i){return (i+1)+'. '+d;}).join('\n')+'\n':'';}
function pdText(r,to,inc){var inst=tenantName(),c=[r.course,r.university].filter(Boolean).join(', ');
  if(to==='student'){var t='Dear '+r.name+',\nGreetings from '+inst+'.\n';
    if(inc.student&&r.student.length)t+='\nPlease submit these documents for your admission ('+c+'):'+pdList('Pending from you',r.student)+'You can upload them in your Student Portal: '+location.origin+'/student-portal'+(r.provider?' or give them to '+r.provider:'')+'.\n';
    if((inc.soft&&r.soft.length)||(inc.hard&&r.hard.length))t+='\nThese documents from the university are still awaited. We will share them as soon as we receive them.\n'+(inc.soft?pdList('Soft copy',r.soft):'')+(inc.hard?pdList('Hard copy',r.hard):'');
    return t+'\nThank you,\n'+inst;}
  var who=to==='provider'?r.provider:r.mediator;
  var t='Dear '+(who||'Sir/Madam')+',\nPending documents of '+r.name+(r.student_code?' ('+r.student_code+')':'')+' - '+c+':\n';
  if(inc.student)t+=pdList('From the student',r.student);
  if(inc.soft)t+=pdList('From the university - soft copy',r.soft);
  if(inc.hard)t+=pdList('From the university - hard copy',r.hard);
  return t+'\nPlease arrange them at the earliest.\n'+inst;}
function waLink(ph,txt){var d=String(ph||'').replace(/\D/g,'').slice(-10);return 'https://wa.me/'+(d.length===10?'91'+d:'')+'?text='+encodeURIComponent(txt);}
window.pdMsg=function(sid,to){var r=(_pd.rows||[]).find(function(x){return x.student_id===sid;});if(!r)return;window._pdm=r;
  var opt=function(v,l,ph,dis){return '<option value="'+v+'"'+(dis?' disabled':'')+'>'+escH(l)+(dis?'':(ph?' · '+escH(ph):' · no mobile saved'))+'</option>';};
  modal('m-pdmsg','Pending documents · '+escH(r.name),'<div class="form-grid" style="padding:0"><div class="fg"><label class="fl">Send to</label><select class="fs" id="pm-to" onchange="pdMsgBuild()">'+opt('student','Student: '+r.name,r.mobile)+opt('provider','Provider: '+(r.provider||'none'),r.provider_phone,!r.provider)+opt('mediator','Mediator: '+(r.mediator||'none'),r.mediator_phone,!r.mediator)+'</select></div>'+
    '<div class="fg"><label class="fl">Include</label><div style="display:flex;gap:12px;flex-wrap:wrap;padding-top:6px"><label class="chk"><input type="checkbox" id="pm-s" checked onchange="pdMsgBuild()"> From student ('+r.student.length+')</label><label class="chk"><input type="checkbox" id="pm-so" onchange="pdMsgBuild()"> Univ. soft ('+r.soft.length+')</label><label class="chk"><input type="checkbox" id="pm-h" onchange="pdMsgBuild()"> Univ. hard ('+r.hard.length+')</label></div></div>'+
    '<div class="fg full"><label class="fl">Message <span class="tip" data-tip="You can edit it before sending.">i</span></label><textarea class="ft" id="pm-text" style="min-height:240px;font-family:inherit"></textarea></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-pdmsg\')">Close</button><button class="btn btn-g" onclick="navigator.clipboard.writeText(document.getElementById(\'pm-text\').value);toast(\'Copied\',\'ok\')">Copy</button><a class="btn btn-wa" id="pm-wa" target="_blank" rel="noopener">Send on WhatsApp</a>',640);
  if(to&&r[to])$('pm-to').value=to;
  if(!r.student.length){$('pm-s').checked=false;$('pm-so').checked=!!r.soft.length;$('pm-h').checked=!!r.hard.length;}
  if(_pdTab!=='student'&&r[_pdTab].length){$('pm-s').checked=false;$('pm-so').checked=_pdTab==='soft';$('pm-h').checked=_pdTab==='hard';}
  if(v('pm-to')!=='student'){$('pm-s').checked=!!r.student.length;$('pm-so').checked=!!r.soft.length;$('pm-h').checked=!!r.hard.length;}
  pdMsgBuild();$('pm-text').oninput=function(){$('pm-wa').href=waLink(pdPhone(),v('pm-text'));};};
function pdPhone(){var r=window._pdm,to=v('pm-to');return to==='provider'?r.provider_phone:to==='mediator'?r.mediator_phone:r.mobile;}
window.pdMsgBuild=function(){var r=window._pdm;var t=pdText(r,v('pm-to'),{student:$('pm-s').checked,soft:$('pm-so').checked,hard:$('pm-h').checked});$('pm-text').value=t;$('pm-wa').href=waLink(pdPhone(),t);};
function pxKey(s){return String(s||'').trim().replace(/\s+/g,' ').toLowerCase();}
window.openPartyExcel=function(){var rows=_pd.rows||[];var names=function(k){var o={};rows.forEach(function(r){if(r[k]){var key=pxKey(r[k]);if(!o[key]||/[A-Z]/.test(r[k]))o[key]=r[k].trim();}});return Object.values(o).sort(function(a,b){return a.localeCompare(b);});};
  window._pxNames={provider:names('provider'),mediator:names('mediator')};
  modal('m-pdx','Party-wise Pending Documents','<div class="cm" style="margin-bottom:10px">Download an Excel of pending documents for each provider or mediator, or send one of them a WhatsApp summary.</div><div class="form-grid" style="padding:0"><div class="fg"><label class="fl">For</label><select class="fs" id="px-k" onchange="pxNames()"><option value="provider">Admission Providers</option><option value="mediator">University Mediators</option></select></div><div class="fg"><label class="fl">Name</label><select class="fs" id="px-n" onchange="pxBtns()"></select></div>'+
    '<div class="fg full"><label class="fl">Include</label><div style="display:flex;gap:14px;flex-wrap:wrap"><label class="chk"><input type="checkbox" id="px-s" checked> From student</label><label class="chk"><input type="checkbox" id="px-so" checked> University soft copy</label><label class="chk"><input type="checkbox" id="px-h" checked> University hard copy</label></div></div>'+
    '<div class="fg full cm" id="px-info"></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-pdx\')">Close</button><button class="btn btn-wa" id="px-wa" onclick="pxWhatsApp()">WhatsApp summary</button><button class="btn btn-p" onclick="pxExcel()">Download Excel</button>',600);pxNames();};
window.pxNames=function(){var k=v('px-k'),l=window._pxNames[k];$('px-n').innerHTML='<option value="">All '+(k==='provider'?'providers':'mediators')+' (one sheet each)</option>'+l.map(function(n){var c=(_pd.rows||[]).filter(function(r){return pxKey(r[k])===pxKey(n);}).length;return '<option value="'+escH(n)+'">'+escH(n)+' ('+c+' students)</option>';}).join('');pxBtns();};
window.pxBtns=function(){$('px-wa').style.display=v('px-n')?'':'none';var k=v('px-k'),n=v('px-n'),rs=(_pd.rows||[]).filter(function(r){return r[k]&&(!n||pxKey(r[k])===pxKey(n));});var none=(_pd.rows||[]).filter(function(r){return !r[k];}).length;
  $('px-info').textContent=rs.length+' students'+(n?'':', '+window._pxNames[k].length+' '+(k==='provider'?'providers':'mediators'))+(none&&!n?'. '+none+' students without a '+k+' are not included.':'');};
function pxRows(rs,inc){return rs.filter(function(r){return (inc.student&&r.student.length)||(inc.soft&&r.soft.length)||(inc.hard&&r.hard.length);}).map(function(r){var o=[r.name,r.student_code||'',r.mobile||'',r.course||'',r.university||''];if(inc.student)o.push(r.student.join(', '));if(inc.soft)o.push(r.soft.join(', '));if(inc.hard)o.push(r.hard.join(', '));return o;});}
function pxInc(){return {student:$('px-s').checked,soft:$('px-so').checked,hard:$('px-h').checked};}
window.pxExcel=function(){if(typeof XLSX==='undefined'){toast('Excel library could not be loaded. Check your internet connection.','er');return;}
  var k=v('px-k'),n=v('px-n'),inc=pxInc(),hd=['Student','Student No.','Mobile','Course','University'];if(inc.student)hd.push('Pending from student');if(inc.soft)hd.push('University soft copy pending');if(inc.hard)hd.push('University hard copy pending');
  var wb=XLSX.utils.book_new(),used={},cnt=0;var list=n?[n]:window._pxNames[k];
  list.forEach(function(p){var rs=pxRows((_pd.rows||[]).filter(function(r){return pxKey(r[k])===pxKey(p);}),inc);if(!rs.length)return;var nm=p.replace(/[\\\/\?\*\[\]:]/g,' ').slice(0,28)||'Sheet',b=nm,i=2;while(used[nm.toLowerCase()])nm=b.slice(0,25)+' '+(i++);used[nm.toLowerCase()]=1;
    var ws=XLSX.utils.aoa_to_sheet([[(k==='provider'?'Provider: ':'Mediator: ')+p+' · '+tenantName()+' · '+fmtDay(iso(new Date()))],[]].concat([hd]).concat(rs));ws['!cols']=hd.map(function(h,i){return {wch:i<5?18:45};});XLSX.utils.book_append_sheet(wb,ws,nm);cnt++;});
  if(!cnt){toast('Nothing pending for this selection','er');return;}
  XLSX.writeFile(wb,'Pending_Documents_'+(n?n.replace(/[^\w]+/g,'_'):(k==='provider'?'All_Providers':'All_Mediators'))+'_'+iso(new Date())+'.xlsx');toast('Excel downloaded'+(cnt>1?' ('+cnt+' sheets)':''),'ok');};
window.pxWhatsApp=function(){var k=v('px-k'),n=v('px-n'),inc=pxInc();if(!n)return;var rs=(_pd.rows||[]).filter(function(r){return pxKey(r[k])===pxKey(n);});
  var t='Dear '+n+',\nPending documents of your students ('+tenantName()+'):\n';var i=0;
  rs.forEach(function(r){var parts=[];if(inc.student&&r.student.length)parts.push('From student: '+r.student.join(', '));if(inc.soft&&r.soft.length)parts.push('Univ. soft copy: '+r.soft.join(', '));if(inc.hard&&r.hard.length)parts.push('Univ. hard copy: '+r.hard.join(', '));if(parts.length)t+='\n'+(++i)+'. '+r.name+(r.course?' ('+r.course+')':'')+'\n   '+parts.join('\n   ')+'\n';});
  if(!i){toast('Nothing pending for this selection','er');return;}
  var withPh=rs.find(function(r){return r[k+'_phone'];});
  t+='\nPlease arrange them at the earliest.\n'+tenantName();window.open(waLink(withPh?withPh[k+'_phone']:'',t),'_blank');};


/* ------------------------------------------------------------------ student form: Documents step built from Masters + Required Documents (course-wise) */
function dKey(n){return String(n||'').toLowerCase().replace(/[^a-z0-9]/g,'');}
window._stuRules=null;
window.loadStuRules=async function(){var r=await _apiT('GET','/doc-pendency/rules');if(r&&!r.error){window._stuRules=r.student||null;window._univRules=r;}applyCourseRules();};
function stuReq(course){var r=window._stuRules;if(!r)return null;var c=String(course||'').trim().toLowerCase();
  var ov=Object.keys(r.courses||{}).find(function(x){return x.trim().toLowerCase()===c;});if(ov)return r.courses[ov];return r[courseLevel(course)]||[];}
function studentDocNames(){var seen={},out=[];var add=function(n){n=String(n||'').trim();var k=dKey(n);if(!n||seen[k])return;seen[k]=1;out.push(n);};
  (allDocTypes||[]).filter(function(x){return x.is_active!==false&&(x.category||'Student')==='Student';}).forEach(function(x){add(x.name);});
  var r=window._stuRules;if(r){['UG','PG','PHD'].forEach(function(k){(r[k]||[]).forEach(add);});Object.values(r.courses||{}).forEach(function(l){l.forEach(add);});}
  if(!out.length)['Aadhar Card','10th Marksheet','12th Marksheet','Graduation Certificate','Passport Photos','Transfer Certificate'].forEach(add);
  return out;}
window.buildDocGrid=function(force){var grid=document.querySelector('#td .doc-grid');if(!grid)return;var names=studentDocNames(),sig=names.map(dKey).join('|');
  var busy=[].some.call(grid.querySelectorAll('input[type=file]'),function(f){return f.files&&f.files.length;});
  if(!force&&(grid.dataset.sig===sig||busy))return;grid.dataset.sig=sig;
  grid.innerHTML=names.map(function(n,i){i=i+1;var e=escH(n);return '<div class="doc-row"><input type="checkbox" id="dc-'+i+'" data-doc="'+e+'"><div><label class="fl" for="dc-'+i+'" style="margin:0;cursor:pointer">'+e+'</label><div class="cm" id="doc-note-'+i+'">No file selected</div></div><label class="doc-upload" for="doc-file-'+i+'">Choose File</label><input type="file" id="doc-file-'+i+'" data-doc="'+e+'" accept=".jpg,.jpeg,.png,.webp,.pdf,.doc,.docx" style="display:none" onchange="handleStudentDocFile('+i+',this)"><div class="doc-file" id="doc-preview-'+i+'"></div></div>';}).join('');};
function docRowCount(){return document.querySelectorAll('#td .doc-grid .doc-row').length;}
resetStudentDocUploads=function(){for(var i=1;i<=docRowCount();i++){var c=$('dc-'+i),f=$('doc-file-'+i),n=$('doc-note-'+i),p=$('doc-preview-'+i);if(c)c.checked=false;if(f)f.value='';if(n)n.textContent='No file selected';if(p)p.innerHTML='';}};
uploadStudentDocFiles=async function(studentId,studentName,university){var uploaded=0;
  for(var i=1;i<=docRowCount();i++){var input=$('doc-file-'+i),chk=$('dc-'+i);var file=input&&input.files&&input.files[0];if(!file)continue;
    if(file.size>DOC_UPLOAD_MAX){toast('Document '+i+' is larger than 5 MB','er');continue;}
    var docType=(input.getAttribute('data-doc')||(chk&&chk.getAttribute('data-doc'))||'Document');
    var dr=await api('POST','/documents',{student_id:studentId,student:studentName,doc_type:docType,university:university,issue_date:new Date().toISOString().slice(0,10),status:'Uploaded',delivered_to:''});
    if(dr&&dr.id){var fd=new FormData();fd.append('file',file);var up=await apiUpload('/documents/'+dr.id+'/upload',fd);if(up){uploaded++;var note=$('doc-note-'+i);if(note)note.innerHTML='<span class="doc-ok">Uploaded</span> · '+escH(file.name);}}}
  if(uploaded)toast(uploaded+' document file'+(uploaded>1?'s':'')+' uploaded','ok');};
var _acr2=applyCourseRules;applyCourseRules=function(){buildDocGrid();_acr2.apply(this,arguments);
  var course=v('f-course'),req=stuReq(course),showAll=!!window._docShowAll;if(!req||!req.length)return;var want={};req.forEach(function(n){want[dKey(n)]=1;});
  document.querySelectorAll('#td .doc-row').forEach(function(row){var c=row.querySelector('input[data-doc]');if(!c)return;var f=row.querySelector('input[type=file]');var has=(f&&f.files&&f.files.length)||c.checked||row.querySelector('.sx-doc-have');
    row.style.display=(showAll||want[dKey(c.getAttribute('data-doc'))]||has)?'':'none';});
  var t=$('doc-level-note');if(t)t.innerHTML='Showing the <b>'+req.length+'</b> documents required for '+escH(course||courseLevel(course))+' (set in Doc Pendency › Required Documents). <a href="#" onclick="window._docShowAll=!window._docShowAll;applyCourseRules();return false" style="color:var(--sky);font-weight:700">'+(showAll?'Show only required':'Show all documents')+'</a>';};
var _lm2=loadMasters;loadMasters=async function(){var r=await _lm2.apply(this,arguments);buildDocGrid();return r;};
var _sdr=saveDocRules;window.saveDocRules=async function(){await _sdr.apply(this,arguments);loadStuRules();};
setTimeout(function(){if(currentUser)loadStuRules();},2000);
var _navD=nav;nav=function(id){var r=_navD.apply(this,arguments);if((id==='addstudent'||id==='students')&&!window._stuRules)loadStuRules();return r;};

})();
// accept workbooks that still use the old sheet names "Associates" / "References"
var _pam=parseAndPreviewMulti;
parseAndPreviewMulti=function(wb){
  var map={'Associates':'University Mediators','References':'Admission Providers','Associate Incentives':'University Mediators','Reference Incentives':'Admission Providers'};
  Object.keys(map).forEach(function(o){if(wb.Sheets[o]&&!wb.Sheets[map[o]]){wb.Sheets[map[o]]=wb.Sheets[o];if(wb.SheetNames.indexOf(map[o])===-1)wb.SheetNames.push(map[o]);}});
  return _pam.apply(this,arguments);
};

/* ------------------------------------------------------------------ student form: photo, student no., keep saved values in dropdowns */
var _pendingPhoto=null;
function photoPreview(src){var b=$('sx-photo-prev');if(!b)return;b.innerHTML=src?'<img src="'+src+'" style="width:100%;height:100%;object-fit:cover">':'&#128100;';}
window.sxPickPhoto=async function(file){
  if(!file)return;if(file.size>5*1024*1024){toast('Photo must be under 5 MB','er');return;}
  if(!/\.(jpe?g|png|webp)$/i.test(file.name)){toast('Use a JPG, PNG or WEBP photo','er');return;}
  var url=URL.createObjectURL(file);photoPreview(url);
  if(editingId){var fd=new FormData();fd.append('photo',file);var r=await apiUpload('/students/'+editingId+'/photo',fd);if(r){$('sx-photo-note').textContent='Saved';toast('Photo uploaded','ok');}}
  else{_pendingPhoto=file;$('sx-photo-note').textContent='Will be saved with the student';}
  $('sx-photo-file').value='';
};
var _usdf=uploadStudentDocFiles;
uploadStudentDocFiles=async function(sid){
  var r=await _usdf.apply(this,arguments);
  if(_pendingPhoto&&sid){var f=_pendingPhoto;_pendingPhoto=null;var fd=new FormData();fd.append('photo',f);if(await apiUpload('/students/'+sid+'/photo',fd))$('sx-photo-note').textContent='Saved';}
  var s=(allStudents||[]).find(function(x){return x.id===sid;});
  return r;
};
function ensureOption(id,val){
  var sel=$(id);if(!sel||!val)return;if(sel.value===String(val))return;
  var low=String(val).trim().toLowerCase(),opt=[].find.call(sel.options,function(o){return o.value.trim().toLowerCase()===low||o.textContent.trim().toLowerCase()===low;});
  if(opt){sel.value=opt.value;return;}
  var o=document.createElement('option');o.value=val;o.textContent=val+' (not in master list)';sel.appendChild(o);sel.value=val;
}
var _es2=editStudent;
editStudent=async function(id){
  var r=await _es2.apply(this,arguments);
  var s=await api('GET','/students/'+id);if(!s||s.error)return r;
  ensureOption('f-univ',s.university);
  if(typeof populateGuideSelect==='function'){populateGuideSelect();if(s.guide&&$('f-guide'))$('f-guide').value=s.guide.id;}
  ensureOption('f-course',s.course);ensureOption('f-subject',s.subject);ensureOption('f-batch',s.batch);
  _pendingPhoto=null;photoPreview(s.photo_path?'/uploads/'+s.photo_path:null);if($('sx-photo-note'))$('sx-photo-note').textContent='';
  if($('sx-stu-code'))$('sx-stu-code').textContent=s.student_code||('#'+s.id);
  if($('pg-title'))$('pg-title').textContent='Edit Student';
  return r;
};
var _rf2=resetForm;resetForm=function(){var r=_rf2.apply(this,arguments);_pendingPhoto=null;photoPreview(null);if($('sx-photo-note'))$('sx-photo-note').textContent='';if($('sx-stu-code'))$('sx-stu-code').textContent='Generated on save';return r;};

/* ------------------------------------------------------------------ universities: duplicate check, merge, loose names */
var _apiUv=api;
api=async function(method,path,body){
  if(method==='POST'&&path==='/universities'&&body&&!body.force){
    var r=await fetch('/api/universities',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrfToken||''},credentials:'same-origin',body:JSON.stringify(body)});
    var d=await r.json().catch(function(){return {};});
    if(r.ok)return d;
    if(r.status===409&&d.need_confirm){
      if(!confirm('A similar university is already in your list:\n\n'+d.similar.join('\n')+'\n\nIs "'+body.name+'" a different university? Press OK to add it anyway, or Cancel to use the existing one.'))return null;
      body=Object.assign({},body,{force:true});return _apiUv.call(this,'POST','/universities',body);
    }
    toast(d.error||'Could not add the university','er');return null;
  }
  return _apiUv.apply(this,arguments);
};
function univDupButton(){var v_=$('view-universities');if(!v_||$('univ-dup-btn'))return;var hd=v_.querySelector('.card-hd');if(!hd)return;var add=hd.querySelector('.btn-p');
  var wrap=el('<div class="card-acts"></div>');hd.appendChild(wrap);wrap.appendChild(el('<button class="btn btn-g btn-sm" id="univ-dup-btn" onclick="openUnivDuplicates()" title="Find the same university entered with different spellings and merge them">Find duplicates</button>'));if(add)wrap.appendChild(add);}
window.openUnivDuplicates=async function(){
  var d=await api('GET','/universities/duplicates');if(!d)return;window._uvd=d;
  var opts=function(sel){return (d.universities||[]).map(function(u){return '<option value="'+u.id+'"'+(u.name===sel?' selected':'')+'>'+escH(u.name)+'</option>';}).join('');};
  var g=(d.groups||[]).map(function(grp,gi){return '<div class="sx-step" style="display:block"><div style="font-weight:700;margin-bottom:6px">Looks like the same university</div>'+grp.map(function(u,i){return '<label class="chk" style="display:flex;gap:8px"><input type="radio" name="uvg'+gi+'" value="'+u.id+'" '+(i===0?'checked':'')+'> Keep <b>'+escH(u.name)+'</b> <span class="cm">'+u.students+' student(s)</span></label>';}).join('')+'<div style="text-align:right;margin-top:6px"><button class="btn btn-p btn-sm" onclick="mergeUnivGroup('+gi+')">Merge into the ticked one</button></div></div>';}).join('')||'<div class="cm" style="padding:6px 0 12px">No duplicate universities in your list.</div>';
  var u=(d.unknown||[]).map(function(x,i){return '<tr><td class="cp">'+escH(x.name)+'</td><td class="cmo">'+x.students+'</td><td><select class="fs" id="uvu-'+i+'" style="min-width:220px"><option value="">Choose university…</option>'+opts(x.suggest)+'</select></td><td style="white-space:nowrap"><button class="btn btn-p btn-sm" onclick="mapUnivName('+i+')">Apply</button> <button class="btn btn-g btn-sm" onclick="addUnivName('+i+')" title="It is a new university: add it to the list">Add to list</button></td></tr>';}).join('');
  modal('m-uvdup','University names: duplicates and spellings','<div style="font-weight:700;font-size:13px;margin-bottom:8px">Duplicates in the University list</div>'+g+
    '<div style="font-weight:700;font-size:13px;margin:14px 0 4px">Names on students that are not in the list</div><div class="cm" style="margin-bottom:8px">Pick the right university and press Apply. All students, fees, documents and commissions with that spelling move to it.</div>'+
    (u?'<div class="tw"><table><thead><tr><th>Name on records</th><th>Students</th><th>Correct university</th><th></th></tr></thead><tbody>'+u+'</tbody></table></div>':'<div class="cm">All students use names from the list.</div>'),
    '<button class="btn btn-g" onclick="closeM(\'m-uvdup\')">Close</button>',760);
};
window.mergeUnivGroup=async function(gi){var grp=window._uvd.groups[gi];var keep=+(document.querySelector('input[name="uvg'+gi+'"]:checked')||{}).value;
  var others=grp.filter(function(u){return u.id!==keep;});var kn=(grp.find(function(u){return u.id===keep;})||{}).name;
  if(!confirm('Merge '+others.map(function(u){return '"'+u.name+'"';}).join(', ')+' into "'+kn+'"?\n\nStudents, fees, guides, documents and commissions move to "'+kn+'" and the other names are removed from the list.'))return;
  var r=await api('POST','/universities/merge',{target_id:keep,ids:others.map(function(u){return u.id;})});
  if(r&&r.success){toast('Merged, '+r.records_updated+' records updated','ok');await afterUnivChange();openUnivDuplicates();}};
window.mapUnivName=async function(i){var x=window._uvd.unknown[i],t=+v('uvu-'+i);if(!t){toast('Choose the university','er');return;}
  var r=await api('POST','/universities/merge',{target_id:t,names:[x.name]});if(r&&r.success){toast(r.records_updated+' records now use "'+r.kept+'"','ok');await afterUnivChange();openUnivDuplicates();}};
window.addUnivName=async function(i){var x=window._uvd.unknown[i];var r=await _apiUv.call(this,'POST','/universities',{name:x.name,force:true});
  if(r){await afterUnivChange();var u=(allUnivs||[]).find(function(z){return z.name.trim().toLowerCase()===x.name.trim().toLowerCase();});
    if(u&&u.name!==x.name)await api('POST','/universities/merge',{target_id:u.id,names:[x.name]});toast('Added to the list','ok');openUnivDuplicates();}};
async function afterUnivChange(){try{await loadUniversities();}catch(e){}try{allStudents=await api('GET','/students')||allStudents;populateDropdowns();}catch(e){}if(typeof renderUniversities==='function')try{renderUniversities();}catch(e){}}

/* ------------------------------------------------------------------ student portal logins (settings) */
var _ls3=loadSettings;
loadSettings=async function(){
  var r=await _ls3.apply(this,arguments);
  var c=$('sx-link-card');if(!c||c.style.display==='none')return r;
  var box=$('sx-sp-login');if(!box){box=el('<div id="sx-sp-login" style="border-top:1px solid var(--bd);padding:14px 18px"></div>');c.appendChild(box);}
  var st=await api('GET','/student-portal/settings');if(!st)return r;
  box.innerHTML='<div style="font-weight:700;font-size:13px;margin-bottom:6px">Student logins</div>'+
    '<label class="chk"><input type="checkbox" id="sp-auto" '+(st.auto_portal_login?'checked':'')+' onchange="saveSpAuto()"> Create a portal login automatically when you add a student <span class="tip" data-tip="Login ID = mobile number, temporary password = the same 10-digit mobile number. The student must set a new password at first sign-in.">i</span></label>'+
    '<div class="sx-grid" style="margin:10px 0"><div><div class="sx-k">Login active</div><div class="sx-v">'+st.active+'</div></div><div><div class="sx-k">Not activated</div><div class="sx-v">'+st.pending+'</div></div><div><div class="sx-k">No mobile number</div><div class="sx-v">'+st.no_mobile+'</div></div></div>'+
    (st.pending?'<button class="btn btn-p btn-sm" onclick="spActivateAll('+st.pending+')">Activate login for '+st.pending+' student(s)</button> ':'')+'<span class="cm">For one student, open the student and press Portal Login.</span>';
  return r;
};
window.saveSpAuto=async function(){var r=await api('PUT','/student-portal/settings',{auto_portal_login:$('sp-auto').checked});if(r)toast('Saved','ok');};
window.spActivateAll=async function(n){if(!confirm('Activate the Student Portal login for '+n+' student(s)?\n\nLogin ID: their mobile number\nTemporary password: the same 10-digit mobile number\nThey will be asked to set a new password at first sign-in.'))return;
  var r=await api('POST','/student-portal/activate-all',{});if(r&&r.success){toast(r.activated+' login(s) activated','ok');loadSettings();}};

/* ------------------------------------------------------------------ image compression before upload (saves storage) */
function compressImage(file,maxSide,quality){
  return new Promise(function(res){
    if(!file||!/^image\/(jpeg|png|webp)$/i.test(file.type)||file.size<350*1024){res(file);return;}
    var img=new Image(),url=URL.createObjectURL(file);
    img.onload=function(){try{var w=img.width,h=img.height,k=Math.min(1,(maxSide||1600)/Math.max(w,h));var c=document.createElement('canvas');c.width=Math.round(w*k);c.height=Math.round(h*k);
      c.getContext('2d').drawImage(img,0,0,c.width,c.height);c.toBlob(function(b){URL.revokeObjectURL(url);if(!b||b.size>=file.size){res(file);return;}
        res(new File([b],file.name.replace(/\.(png|webp|jpe?g)$/i,'')+'.jpg',{type:'image/jpeg'}));},'image/jpeg',quality||0.8);}catch(e){res(file);}};
    img.onerror=function(){res(file);};img.src=url;});
}
var _apiUp=apiUpload;
apiUpload=async function(path,fd){
  try{var out=new FormData(),ents=[];fd.forEach(function(v_,k){ents.push([k,v_]);});
    for(var i=0;i<ents.length;i++){var k=ents[i][0],val=ents[i][1];if(val instanceof File){var f=await compressImage(val,k==='photo'?800:1600,0.8);out.append(k,f,f.name);}else out.append(k,val);}
    fd=out;}catch(e){}
  return _apiUp.call(this,path,fd);
};

/* ------------------------------------------------------------------ fee payment: paid by (student / parent / third person) + transaction screenshot */
function payerFields(pfx){
  var ref=$(pfx+'-ref');if(!ref||$(pfx+'-paidby'))return;var fg=ref.closest('.fg')||ref.parentNode;
  var html='<div class="fg"><label class="fl">Paid By</label><select class="fs" id="'+pfx+'-paidby" onchange="payerToggle(\''+pfx+'\')"><option>Student</option><option>Parent</option><option value="Third Party">Third person</option></select></div>'+
    '<div class="fg '+pfx+'-payer" style="display:none"><label class="fl">Payer Name</label><input class="fi" id="'+pfx+'-payer"></div>'+
    '<div class="fg '+pfx+'-payer" style="display:none"><label class="fl">Relation to Student</label><input class="fi" id="'+pfx+'-rel" placeholder="Brother, friend, sponsor…"></div>'+
    '<div class="fg"><label class="fl">Transaction Screenshot <span class="tip" data-tip="Optional. JPG, PNG or PDF of the payment confirmation, up to 5 MB. Large photos are compressed automatically.">i</span></label><input class="fi" type="file" id="'+pfx+'-proof" accept=".jpg,.jpeg,.png,.webp,.pdf" style="padding:6px"></div>';
  var tmp=document.createElement('div');tmp.innerHTML=html;var after=fg;while(tmp.firstChild){var n=tmp.firstChild;after.parentNode.insertBefore(n,after.nextSibling);after=n;}
}
window.payerToggle=function(pfx){var on=v(pfx+'-paidby')!=='Student';document.querySelectorAll('.'+pfx+'-payer').forEach(function(x){x.style.display=on?'':'none';});};
function payerReset(pfx){if(!$(pfx+'-paidby'))return;$(pfx+'-paidby').value='Student';$(pfx+'-payer').value='';$(pfx+'-rel').value='';$(pfx+'-proof').value='';payerToggle(pfx);}
var _apiPay=api;
api=async function(method,path,body){
  var m=/^\/students\/(\d+)\/payments$/.exec(path||'');
  if(method==='POST'&&m&&body&&typeof body==='object'){
    var pfx=($('m-qfee')&&$('m-qfee').classList.contains('open'))?'qf':(($('fr-amt')&&$('fr-amt').offsetParent&&!($('m-ledger')&&$('m-ledger').classList.contains('open')))?'fr':null);
    var proof=null;
    if(pfx&&$(pfx+'-paidby')){
      body.paid_by=v(pfx+'-paidby');if(body.paid_by!=='Student'){body.payer_name=v(pfx+'-payer').trim();body.payer_relation=v(pfx+'-rel').trim();
        if(body.paid_by==='Third Party'&&!body.payer_name){toast('Enter the name of the person who paid','er');return null;}}
      proof=$(pfx+'-proof').files[0]||null;if(proof&&proof.size>5*1024*1024){toast('Screenshot must be under 5 MB','er');return null;}
    }
    var r=await _apiPay.apply(this,arguments);
    if(r&&r.payment_id&&proof){var fd=new FormData();fd.append('file',proof);var up=await apiUpload('/payments/'+r.payment_id+'/proof',fd);if(up)toast('Screenshot attached','ok');}
    if(r&&!r.error&&pfx)payerReset(pfx);
    return r;
  }
  return _apiPay.apply(this,arguments);
};
var _rlr=renderLedgerRows;
renderLedgerRows=function(){var r=_rlr.apply(this,arguments);var canEdit=perm('can_add_payment');
  document.querySelectorAll('#ledger-table tr').forEach(function(tr){var c=tr.children;if(c.length<8)return;var rn=(c[1].textContent||'').trim();var p=(_ledgerRows||[]).find(function(x){return (x.receipt_no||'')===rn;});if(!p)return;
    var extra='';if(p.payer_name||(p.paid_by&&p.paid_by!=='Student'))extra+='<div class="cm">Paid by '+escH(p.payer_name||p.paid_by)+(p.payer_relation?' ('+escH(p.payer_relation)+')':'')+'</div>';
    extra+='<button class="btn btn-g btn-sm" style="margin-top:3px" title="View / print receipt" onclick="ledgerReceipt('+p.id+')">&#129534; Receipt</button> ';
    if(p.proof_path)extra+='<a class="btn btn-g btn-sm" style="margin-top:3px" target="_blank" href="/api/payments/'+p.id+'/proof">&#128206; Screenshot</a>';
    else if(canEdit)extra+='<label class="btn btn-g btn-sm" style="margin-top:3px;cursor:pointer" title="Attach transaction screenshot">&#128206; Attach<input type="file" accept=".jpg,.jpeg,.png,.webp,.pdf" style="display:none" onchange="attachProof('+p.id+',this.files[0])"></label>';
    if(extra)c[7].insertAdjacentHTML('beforeend',extra);});
  return r;};
window.ledgerReceipt=function(pid){var p=(_ledgerRows||[]).find(function(x){return x.id===pid;});if(!p||!_ledgerStudent)return;window._forceReceipt=true;showReceipt(_ledgerStudent,p.amount,p.fee_type,p.pay_mode,p.receipt_no,p.pay_date);};
window.attachProof=async function(pid,f){if(!f)return;var fd=new FormData();fd.append('file',f);if(await apiUpload('/payments/'+pid+'/proof',fd)){toast('Screenshot attached','ok');if(_ledgerStudent)openStudentLedger(_ledgerStudent.id);}};

/* ------------------------------------------------------------------ student form: guide only for PhD, documents by course level */
function courseLevel(c){c=String(c||'').toLowerCase().replace(/[^a-z]/g,'');
  if(/^phd|doctor/.test(c))return 'PHD';
  if(/^(m(a|sc|com|tech|ba|ca|ed|phil|pharm|e|s|d|lib|sw|des|arch|pt|plan|fa|voc)|master|pg|llm|postgrad)/.test(c))return 'PG';
  return 'UG';}
var DOC_LEVEL=[[/graduation|bachelor|\bug\b|degree certificate/i,'PG'],[/\bpg\b|post ?grad|master|m\.?phil/i,'PHD']];
function applyCourseRules(){
  var lvl=courseLevel(v('f-course')),showAll=!!window._docShowAll;
  var g=$('f-guide');if(g){var fg=g.closest('.fg');if(fg)fg.style.display=lvl==='PHD'?'':'none';if(lvl!=='PHD')g.value='';}
  document.querySelectorAll('#td .doc-row').forEach(function(row){var c=row.querySelector('input[data-doc]');if(!c)return;var name=c.getAttribute('data-doc');var need='UG';
    DOC_LEVEL.forEach(function(d){if(d[0].test(name))need=d[1];});var order={UG:1,PG:2,PHD:3};var show=showAll||order[lvl]>=order[need]||c.checked;row.style.display=show?'':'none';});
  var t=$('doc-level-note');if(!t){var grid=document.querySelector('#td .doc-grid');if(grid){t=el('<div id="doc-level-note" class="cm" style="margin-bottom:10px"></div>');grid.parentNode.insertBefore(t,grid);}}
  if(t)t.innerHTML='Showing documents for a <b>'+({UG:'UG',PG:'PG',PHD:'Ph.D'}[lvl])+'</b> course'+(v('f-course')?' ('+escH(v('f-course'))+')':'')+'. <a href="#" onclick="window._docShowAll=!window._docShowAll;applyCourseRules();return false" style="color:var(--sky);font-weight:700">'+(showAll?'Show only needed':'Show all documents')+'</a>';
}
(function(){var c=$('f-course');if(c)c.addEventListener('change',applyCourseRules);})();
var _es3=editStudent;editStudent=async function(){var r=await _es3.apply(this,arguments);applyCourseRules();return r;};
var _rf3=resetForm;resetForm=function(){var r=_rf3.apply(this,arguments);window._docShowAll=false;setTimeout(applyCourseRules,0);return r;};

/* ------------------------------------------------------------------ fees visible in student portal */
var _opl=openPortalLogin;
openPortalLogin=async function(id){
  await _opl.apply(this,arguments);
  var f=await api('GET','/students/'+id+'/portal-fees');if(!f)return;var body=document.querySelector('#m-portal .sx-body');if(!body)return;
  var cur=f.show_fees===null||f.show_fees===undefined?'':(f.show_fees?'1':'0');
  body.insertAdjacentHTML('beforeend','<div style="border-top:1px solid var(--bd);margin-top:14px;padding-top:12px"><label class="fl">Fees in Student Portal</label><select class="fs" id="pa-fees" onchange="savePortalFees('+id+')"><option value="">Institute setting ('+(f.effective&&cur===''?'shown':'hidden')+')</option><option value="1">Show fees to this student</option><option value="0">Hide fees from this student</option></select><div class="cm" style="margin-top:4px">When hidden, the student sees no Fees section anywhere in the portal.</div></div>');
  $('pa-fees').value=cur;
};
window.savePortalFees=async function(id){var val=v('pa-fees');var r=await api('PUT','/students/'+id+'/portal-fees',{show_fees:val===''?null:val==='1'});if(r)toast(r.effective?'Fees are visible to this student':'Fees are hidden from this student','ok');};
var _ls4=loadSettings;
loadSettings=async function(){var r=await _ls4.apply(this,arguments);var box=$('sx-sp-login');if(!box||$('sp-fees'))return r;
  var st=await api('GET','/student-portal/settings');if(!st)return r;
  box.insertAdjacentHTML('afterbegin','<label class="chk" style="margin-bottom:6px"><input type="checkbox" id="sp-fees" '+(st.student_fees_default?'checked':'')+' onchange="saveSpFees()"> Show fee details to all students in their portal <span class="tip" data-tip="Leave this off to keep fees private. You can still show fees to one student: open the student › Portal Login › Fees in Student Portal.">i</span></label>');
  return r;};
window.saveSpFees=async function(){var r=await api('PUT','/student-portal/settings',{student_fees_default:$('sp-fees').checked});if(r)toast(r.student_fees_default?'Fees shown to students':'Fees hidden from students','ok');};

/* ------------------------------------------------------------------ receipt pop-up only when wanted */
function autoReceipt(){try{return localStorage.getItem('sx_auto_receipt')==='1';}catch(e){return false;}}
var _srOff=showReceipt;
showReceipt=function(s_,amt,type,mode,receiptNo,payDate){
  if(window._forceReceipt||autoReceipt()){window._forceReceipt=false;return _srOff.apply(this,arguments);}
  var args=arguments;window._lastReceiptArgs=args;
  toast('Payment saved'+(receiptNo?' · Receipt '+receiptNo:''),'ok');
  return;
};
window.openLastReceipt=function(){if(window._lastReceiptArgs){window._forceReceipt=true;showReceipt.apply(null,window._lastReceiptArgs);}};
function receiptToggle(){
  var m=$('m-qfee');if(!m||$('qf-autorcpt'))return;var ft=m.querySelector('.form-footer')||m.querySelector('.modal-ft');if(!ft)return;
  ft.insertAdjacentHTML('afterbegin','<label class="chk" style="margin-right:auto;font-size:12px"><input type="checkbox" id="qf-autorcpt" '+(autoReceipt()?'checked':'')+' onchange="try{localStorage.setItem(\'sx_auto_receipt\',this.checked?\'1\':\'0\')}catch(e){}"> Show receipt after saving</label>');
}

/* ------------------------------------------------------------------ university payments: paid to third-party account + screenshot */
function uppFields(){
  var rem=$('upp-rem');if(!rem||$('upp-paidto'))return;var form=$('upp-form');if(!form)return;
  form.insertAdjacentHTML('afterend','<div id="upp-extra" style="display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end;padding:0 24px 14px">'+
    '<div><label class="fl">Paid To</label><select class="fs" id="upp-paidto" onchange="document.getElementById(\'upp-pt-wrap\').style.display=this.value===\'Third Party\'?\'\':\'none\'" style="min-width:200px"><option value="University">University account</option><option value="Third Party">Third-party account (university asked)</option></select></div>'+
    '<div id="upp-pt-wrap" style="display:none"><label class="fl">Account holder name</label><input class="fi" id="upp-ptname" placeholder="Name on the account" style="min-width:220px"></div>'+
    '<div><label class="fl">Transaction Screenshot</label><input class="fi" type="file" id="upp-proof" accept=".jpg,.jpeg,.png,.webp,.pdf" style="padding:6px"></div></div>');
}
var _sup=saveUpayPayment;
saveUpayPayment=async function(){
  var amt=parseFloat(v('upp-amt'))||0;if(amt<=0){toast('Enter an amount','er');return;}
  var to=v('upp-paidto')||'University',nm=(v('upp-ptname')||'').trim();if(to==='Third Party'&&!nm){toast('Enter the account holder name','er');return;}
  var f=$('upp-proof')&&$('upp-proof').files[0];if(f&&f.size>5*1024*1024){toast('Screenshot must be under 5 MB','er');return;}
  var r=await api('POST','/accounts/university-payables/'+_upayPayId+'/payments',{amount:amt,pay_date:v('upp-date'),pay_mode:v('upp-mode'),ref_no:v('upp-ref'),remarks:v('upp-rem'),paid_to:to,paid_to_name:nm});
  if(!r||r.error)return;
  if(f&&r.new_id){var fd=new FormData();fd.append('file',f);await apiUpload('/accounts/university-payment-entries/'+r.new_id+'/proof',fd);}
  toast('Payment saved','ok');if($('upp-proof'))$('upp-proof').value='';if($('upp-ptname'))$('upp-ptname').value='';if($('upp-paidto')){$('upp-paidto').value='University';$('upp-pt-wrap').style.display='none';}
  await openUpayPayments(_upayPayId);loadAccounts();if(_detailStudent)showStudentDetail(_detailStudent.id);
};
var _oup=openUpayPayments;
openUpayPayments=async function(pid){
  uppFields();
  var r=await _oup.apply(this,arguments);
  var d=await api('GET','/accounts/university-payables/'+pid+'/payments');if(!d||!d.payments)return r;var canManage=canManageAccounts();
  var trs=document.querySelectorAll('#upp-table tr');
  (d.payments||[]).forEach(function(e,i){var tr=trs[i];if(!tr||tr.children.length<5)return;var cell=tr.children[4];var extra='';
    if(e.paid_to==='Third Party')extra+='<div style="color:var(--gold,#B45309);font-weight:600">Paid to third-party account: '+escH(e.paid_to_name||'')+'</div>';
    if(e.proof_url)extra+='<a class="btn btn-g btn-sm" style="margin-top:3px" target="_blank" href="'+e.proof_url+'">&#128206; Screenshot'+(e.proof_from_fee?' (from student payment)':'')+'</a>';
    else if(canManage)extra+='<label class="btn btn-g btn-sm" style="margin-top:3px;cursor:pointer">&#128206; Attach<input type="file" accept=".jpg,.jpeg,.png,.webp,.pdf" style="display:none" onchange="attachUnivProof('+e.id+',this.files[0])"></label>';
    if(extra)cell.insertAdjacentHTML('beforeend',extra);
    var last=tr.children[tr.children.length-1];if(canManage&&last)last.insertAdjacentHTML('afterbegin','<button class="btn btn-g btn-sm" style="margin-right:4px" onclick="editUnivEntry('+e.id+')">Edit</button>');
    if(last)last.style.whiteSpace='nowrap';});
  window._uppRows=d.payments||[];
  return r;
};
window.editUnivEntry=function(eid){
  var e=(window._uppRows||[]).find(function(x){return x.id===eid;});if(!e)return;
  var linked=!!(e.fee_payment_id||e.party_payment_id),third=e.paid_to==='Third Party';
  modal('m-upe','Edit University Payment',
    (linked?'<div class="sx-banner sx-blue" style="font-weight:500">'+(e.fee_payment_id?'This entry comes from the student’s fee payment. Change the amount from the student’s Fee Ledger.':'This entry is part of a bulk payment in Party Khata. Change the amount there.')+'</div>':'')+
    '<div class="form-grid" style="padding:0"><div class="fg"><label class="fl">Amount *</label><input class="fi" type="number" id="ue-amt" value="'+(e.amount||'')+'"'+(linked?' readonly style="background:var(--slate-lt)"':'')+'></div>'+
    '<div class="fg"><label class="fl">Date</label><input class="fi" type="date" id="ue-date" value="'+d10(e.pay_date)+'"></div>'+
    '<div class="fg"><label class="fl">Mode</label><select class="fs" id="ue-mode"'+(linked?' disabled':'')+'>'+['Cash','UPI','Bank Transfer','Cheque','NEFT','RTGS','IMPS','Online'].concat(e.pay_mode&&['Cash','UPI','Bank Transfer','Cheque','NEFT','RTGS','IMPS','Online'].indexOf(e.pay_mode)===-1?[e.pay_mode]:[]).map(function(m){return '<option'+(m===e.pay_mode?' selected':'')+'>'+escH(m)+'</option>';}).join('')+'</select></div>'+
    '<div class="fg"><label class="fl">Ref / UTR</label><input class="fi" id="ue-ref" value="'+escH(e.ref_no||'')+'"></div>'+
    '<div class="fg"><label class="fl">Paid To</label><select class="fs" id="ue-to" onchange="document.getElementById(\'ue-nm-wrap\').style.display=this.value===\'Third Party\'?\'\':\'none\'"><option value="University">University account</option><option value="Third Party"'+(third?' selected':'')+'>Third-party account</option></select></div>'+
    '<div class="fg" id="ue-nm-wrap" style="'+(third?'':'display:none')+'"><label class="fl">Account holder name</label><input class="fi" id="ue-nm" value="'+escH(e.paid_to_name||'')+'"></div>'+
    '<div class="fg full"><label class="fl">Remarks</label><input class="fi" id="ue-rem" value="'+escH(e.remarks||'')+'"></div>'+
    '<div class="fg full"><label class="fl">Transaction Screenshot</label>'+(e.proof_url?'<a class="btn btn-g btn-sm" target="_blank" href="'+e.proof_url+'">&#128206; View current</a> ':'')+'<input class="fi" type="file" id="ue-proof" accept=".jpg,.jpeg,.png,.webp,.pdf" style="padding:6px;margin-top:6px"></div></div>',
    '<button class="btn btn-g" onclick="closeM(\'m-upe\')">Cancel</button><button class="btn btn-p" onclick="saveUnivEntry('+eid+')">Save</button>',560);
};
window.saveUnivEntry=async function(eid){
  var r=await api('PUT','/accounts/university-payment-entries/'+eid,{amount:v('ue-amt'),pay_date:v('ue-date'),pay_mode:v('ue-mode'),ref_no:v('ue-ref'),remarks:v('ue-rem'),paid_to:v('ue-to'),paid_to_name:v('ue-nm')});
  if(!r||!r.success)return;
  var f=$('ue-proof').files[0];if(f){var fd=new FormData();fd.append('file',f);await apiUpload('/accounts/university-payment-entries/'+eid+'/proof',fd);}
  closeM('m-upe');toast('Payment updated','ok');await openUpayPayments(_upayPayId);loadAccounts();
};
window.attachUnivProof=async function(eid,f){if(!f)return;var fd=new FormData();fd.append('file',f);if(await apiUpload('/accounts/university-payment-entries/'+eid+'/proof',fd)){toast('Screenshot attached','ok');openUpayPayments(_upayPayId);}};

/* ------------------------------------------------------------------ documents step: show files already uploaded */
async function showUploadedDocs(sid){
  var box=$('sx-doc-uploaded');
  document.querySelectorAll('#td .sx-doc-have').forEach(function(x){x.remove();});
  if(!sid){if(box)box.innerHTML='';return;}
  var docs=await api('GET','/documents?student_id='+sid)||[];if(!Array.isArray(docs))docs=[];
  docs=docs.filter(function(d){return d.file_path;});
  var used={};
  document.querySelectorAll('#td .doc-row').forEach(function(row){var c=row.querySelector('input[data-doc]');if(!c)return;var name=(c.getAttribute('data-doc')||'').trim().toLowerCase();
    var mine=docs.filter(function(d){return (d.doc_type||'').trim().toLowerCase()===name;});if(!mine.length)return;
    mine.forEach(function(d){used[d.id]=1;});c.checked=true;
    var i=(c.id||'').replace('dc-',''),note=$('doc-note-'+i)||row;if(note.id&&/No file selected/.test(note.textContent))note.textContent='Already uploaded';
    note.insertAdjacentHTML('afterend','<div class="sx-doc-have" style="margin-top:4px;font-size:12px">'+mine.map(function(d){return '<span class="tag tgr" style="margin-right:6px">&#10003; Uploaded '+escH(String(d.issue_date||d.created_at||'').slice(0,10))+'</span><a href="'+(d.file_url||('/uploads/'+d.file_path))+'" target="_blank" style="color:var(--sky);font-weight:700;margin-right:10px">View</a>'+(perm('can_delete_document')||isAdm()?'<a href="#" onclick="delUploadedDoc('+d.id+','+sid+');return false" style="color:var(--rose);margin-right:10px">Delete</a>':'');}).join('<br>')+'<span class="cm">Choose a file again to add a newer copy.</span></div>');
  });
  var others=docs.filter(function(d){return !used[d.id];});
  if(!box){var grid=document.querySelector('#td .doc-grid');if(!grid)return;box=el('<div id="sx-doc-uploaded" style="margin-top:14px"></div>');grid.parentNode.appendChild(box);}
  box.innerHTML=others.length?'<div style="font-weight:700;font-size:13px;margin-bottom:6px">Other uploaded documents</div>'+others.map(function(d){return '<div class="sx-step"><span>&#128196; <b>'+escH(d.doc_type||'Document')+'</b> <span class="cm">'+escH(String(d.issue_date||'').slice(0,10))+'</span></span><a class="btn btn-g btn-sm" style="margin-left:auto" target="_blank" href="'+(d.file_url||('/uploads/'+d.file_path))+'">View</a></div>';}).join(''):'';
  if(typeof applyCourseRules==='function')applyCourseRules();
}
window.delUploadedDoc=async function(id,sid){if(!confirm('Delete this uploaded document?'))return;var r=await api('DELETE','/documents/'+id);if(r&&!r.error){toast('Document deleted','ok');showUploadedDocs(sid);}};
var _es4=editStudent;editStudent=async function(id){var r=await _es4.apply(this,arguments);showUploadedDocs(id);return r;};
var _rf4=resetForm;resetForm=function(){var r=_rf4.apply(this,arguments);showUploadedDocs(null);return r;};
var _usdf2=uploadStudentDocFiles;uploadStudentDocFiles=async function(sid){var r=await _usdf2.apply(this,arguments);for(var i=1;i<=10;i++){var f_=$('doc-file-'+i);if(f_&&f_.files&&f_.files.length)f_.value='';}if(sid)setTimeout(function(){showUploadedDocs(sid);},300);return r;};

/* ------------------------------------------------------------------ partner access: full name list + "can submit admissions" */
ptNames=async function(){
  var kind=v('pt-kind');var rows=kind==='associate'?(await api('GET','/associates')||[]):(await api('GET','/references')||[]);
  var parties=await api('GET','/parties?kind='+(kind==='associate'?'Mediator':'Provider'))||[];if(!Array.isArray(parties))parties=[];
  var seen={},list=[];
  parties.concat(rows).forEach(function(x){var k=(x.name||'').trim().toLowerCase();if(!k||seen[k])return;seen[k]=1;list.push({name:x.name.trim(),email:x.email,phone:x.phone});});
  list.sort(function(a,b){return a.name.localeCompare(b.name);});window._ptPeople=list;
  $('pt-names').innerHTML=list.map(function(x){return '<option value="'+escH(x.name)+'">';}).join('');
  var sel=$('pt-name-pick');
  if(!sel){var nm=$('pt-name');sel=el('<select class="fs" id="pt-name-pick" style="margin-bottom:6px" onchange="if(this.value){document.getElementById(\'pt-name\').value=this.value;ptPick();}"></select>');nm.parentNode.insertBefore(sel,nm);}
  sel.innerHTML='<option value="">'+(list.length?'Choose from your '+(kind==='associate'?'mediators':'providers')+' ('+list.length+')…':'No '+(kind==='associate'?'mediators':'providers')+' yet - type a name below')+'</option>'+list.map(function(x){return '<option>'+escH(x.name)+'</option>';}).join('');
  sel.style.display=v('pt-id')?'none':'';
  if($('pt-addst')&&!v('pt-id'))$('pt-addst').checked=true;
  if(!$('pt-addst')){var w=$('pt-send-wrap')||$('pt-active-wrap');if(w)w.insertAdjacentHTML('afterend','<div class="fg full"><label class="chk"><input type="checkbox" id="pt-addst" checked> Allow this partner to submit new admissions from the Partner Portal</label></div><div class="fg full"><label class="chk"><input type="checkbox" id="pt-fees"> Show their students’ fees (total, paid, pending) in the Partner Portal</label></div>');}
  if($('pt-fees')&&!v('pt-id'))$('pt-fees').checked=false;
};
var _ptEdit=editPartner;editPartner=function(id){_ptEdit.apply(this,arguments);var p=(window._partners||[]).find(function(x){return x.id===id;})||{};
  if(!$('pt-addst'))ptNames();setTimeout(function(){if($('pt-addst'))$('pt-addst').checked=p.can_add_students!==false;if($('pt-fees'))$('pt-fees').checked=!!p.show_student_fees;if($('pt-name-pick'))$('pt-name-pick').style.display='none';},50);};
var _apiPt=api;
api=async function(method,path,body){
  if(body&&typeof body==='object'&&((method==='POST'&&path==='/partners')||(method==='PUT'&&/^\/partners\/\d+$/.test(path)))&&$('pt-addst')&&$('m-partner-acc')&&$('m-partner-acc').classList.contains('open')){body.can_add_students=$('pt-addst').checked;if($('pt-fees'))body.show_student_fees=$('pt-fees').checked;}
  return _apiPt.apply(this,arguments);
};

/* ------------------------------------------------------------------ start */
function start(){wireLogin();wireForgot();univDupButton();payerFields('qf');payerFields('fr');receiptToggle();buildCalendar();buildAnnouncements();wireDup();var b=document.querySelector('.l-logo h1');}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start);else start();
})();
