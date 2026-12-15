import {mountAssistant} from './assistant.js';
import {installCommands} from './commands.js';
let disposeAssistant, disposeCommands, displayedTab;
if ('scrollRestoration' in history) history.scrollRestoration='manual';
const app = document.getElementById('app');
const notices = document.getElementById('notices');
const symbols = {
  agency:'<path d="M3 20h18M6 16v-4m6 4V8m6 8V4"/><path d="m3 8 6-5 4 1"/>',
  dashboard:'<rect x="3" y="3" width="7" height="7" rx="1.3"/><rect x="14" y="3" width="7" height="7" rx="1.3"/><rect x="3" y="14" width="7" height="7" rx="1.3"/><rect x="14" y="14" width="7" height="7" rx="1.3"/>',
  groups:'<path d="m4 9 8-5 8 5-8 5-8-5Zm0 5 8 5 8-5"/>',
  orders:'<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2h6v2M9 10h6m-6 4h6"/>',
  inventory:'<path d="m3 8 9-5 9 5-9 5-9-5Zm0 0v9l9 5 9-5V8m-9 5v9M7.5 5.5l9 5"/>',
  settlements:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18m-5 5h2"/>',
  ads:'<path d="M3 20h18M6 16v-3m6 3V9m6 7V5"/>',
  rebates:'<path d="m5 19 14-14"/><circle cx="7" cy="7" r="2.5"/><circle cx="17" cy="17" r="2.5"/>',
  advances:'<path d="M4 7h15m-4-4 4 4-4 4m5 6H5m4-4-4 4 4 4"/>',
  products:'<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/><path d="M7 13h10"/>',
  jobs:'<path d="M4 7h10m4 0h2M4 17h3m4 0h9"/><circle cx="16" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  supplier:'<rect x="3" y="5" width="10" height="13" rx="1.5"/><path d="M7 5V3h14v14h-4m-10-7h3m-3 4h2m4 4 2 2 5-6"/>',
  search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  rows:'<path d="M4 5h16M4 10h16M4 15h16M4 20h16"/>',
  calendar:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v5m10-5v5M3 11h18"/>',
  cash:'<rect x="2" y="5" width="20" height="14" rx="2"/><circle cx="12" cy="12" r="3"/><path d="M6 12h.3m11.4 0h.3"/>',
  incoming:'<path d="m6 5 9 9m0-7v7H8M3 15v4a1 1 0 0 0 1 1h15a1 1 0 0 0 1-1v-4"/>',
  outgoing:'<path d="m6 14 9-9m-7 0h7v7M3 15v4a1 1 0 0 0 1 1h15a1 1 0 0 0 1-1v-4"/>',
  chevron:'<path d="m9 6 6 6-6 6"/>',arrow:'<path d="M4 12h15m-5-5 5 5-5 5"/>',
  menu:'<path d="M3 6h18M3 12h18M3 18h18"/>',logout:'<path d="M10 4H5v16h5m-1-8h11m-4-4 4 4-4 4"/>',
  close:'<path d="m6 6 12 12M6 18 18 6"/>',clock:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  bell:'<path d="M5 17h14l-2-3V9a5 5 0 0 0-10 0v5l-2 3Zm5 3a2 2 0 0 0 4 0"/>',
  alert:'<path d="M11 4a1.2 1.2 0 0 1 2 0l8 14a1.2 1.2 0 0 1-1 2H4a1.2 1.2 0 0 1-1-2Z"/><path d="M12 9v4m0 3v.1"/>',
  check:'<path d="m4 12 5 5L20 6"/>', trend:'<path d="m3 16 6-6 4 4 7-8m-6 0h6v6"/>',
  user:'<circle cx="12" cy="8" r="3"/><path d="M5 20v-2a7 7 0 0 1 14 0v2"/>',
};
const icon = (name, size=18) => '<svg class="icon" aria-hidden="true" width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'+(symbols[name] || '')+'</svg>';
const mark = '<span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span>';
symbols.board='<rect x="2" y="4" width="20" height="16" rx="3"/><path d="M8.5 4v16M15.5 4v16"/>';
symbols.fulfillment=symbols.check;
symbols.connections=symbols.user;
symbols.staff=symbols.user;
symbols.center='<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/><path d="M10 6h7v5m-3 7H7v-5"/>';
symbols.reconcile='<path d="M4 3h16v18H4zM8 8h8M8 12h4m-4 4 2 2 5-5"/>';
symbols.cashdesk=symbols.credit=symbols.cash;
symbols.statements=symbols.reconcile;
symbols.mobile='<rect x="5" y="2" width="14" height="20" rx="3"/><path d="M10 18h4"/>';
symbols['ad-check']='<path d="M4 4h16v16H4z"/><path d="M8 9h8M8 13h5m-5 4h3"/><path d="m16 14 2 2 3-4"/>';
const sections = [
  ['工作台',[['dashboard','经营总览'],['agency','代理经营'],['board','作业看板']]],
  ['分销业务',[['groups','开团管理'],['orders','订单明细'],['inventory','库存管理'],['settlements','应收应付'],['supplier','品牌原单对账'],['fulfillment','认领与配额']]],
  ['广告业务',[['ads','消耗与余额'],['reconcile','千川日耗核对'],['ad-check','平台文件核对'],['rebates','返点核算'],['advances','垫款回款'],['credit','客户授信'],['statements','客户月结单'],['cashdesk','客户预存']]],
  ['运营工具',[['products','商品资料'],['jobs','数据与任务'],['center','平台连接中心'],['connections','接口与岗位'],['staff','账号管理'],['mobile','手机与飞书']]],
];
const pageNames = Object.fromEntries(sections.flatMap(s=>s[1]));
let session = {};
let revision = 0;
let toastTimer;
let routeFocus = false;
// Only the active session owns these page addresses, which can include business IDs.
let openPages = [];
const lastSectionPage = new Map();
let compactRows = true;
const num = new Intl.NumberFormat('zh-CN');
const yuan = new Intl.NumberFormat('zh-CN',{style:'currency',currency:'CNY',currencyDisplay:'narrowSymbol',minimumFractionDigits:2,maximumFractionDigits:2});
const esc = value => String(value ?? '').replace(/[&<>"']/g, chr=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[chr]));
const finite = value => typeof value==='number' && Number.isFinite(value);
const money = cents => finite(cents) ? yuan.format(cents/100) : '—';
const iso = value => /^\d{4}-\d{2}-\d{2}$/.test(String(value ?? ''));
function dateParts(date){
  if (!iso(date)) return {full:'',weekday:''};
  const d = new Date(date+'T12:00:00+08:00');
  return {full:new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'long',day:'numeric',timeZone:'Asia/Shanghai'}).format(d),
    weekday:new Intl.DateTimeFormat('zh-CN',{weekday:'long',timeZone:'Asia/Shanghai'}).format(d)};
}
let pageController;
function boardKey(){return 'hexu-board:'+session.username;}
function boardPinned(){
  try{return localStorage.getItem(boardKey())==='1';}catch{return false;}
}
function homePage(){
  if(boardPinned())return 'board';
  return ({operations:'orders',editor:'orders',finance:'settlements'})[session.role]||'dashboard';
}
const financePage=key=>['agency','credit','statements','ad-check'].includes(key);
const adminPage=key=>key==='staff';
function showAgency(){return session.demo||session.agent_feed||['finance','admin'].includes(session.role);}
function showAdmin(){return session.role==='admin';}
function route(){
  const slug = location.hash.slice(1).replace(/^\//,'').split('?')[0];
  if(financePage(slug)&&!showAgency())return homePage();
  if(adminPage(slug)&&!showAdmin())return homePage();
  return Object.hasOwn(pageNames,slug) ? slug : homePage();
}
function toast(message,tone=''){
  clearTimeout(toastTimer);
  notices.textContent=String(message);
  notices.className=tone==='error'?'notices shown error':'notices shown';
  toastTimer=setTimeout(()=>{notices.textContent='';notices.className='notices';},3600);
}
async function api(path,options={}){
  const req={credentials:'same-origin',...options,headers:{Accept:'application/json',...options.headers}};
  const method=String(req.method||'GET').toUpperCase();
  if (!['GET','HEAD'].includes(method) && session.csrf) req.headers['X-CSRF-Token']=session.csrf;
  if (req.body!=null && typeof req.body==='object' && !(req.body instanceof FormData)) {
    req.body=JSON.stringify(req.body); req.headers['Content-Type']='application/json';
  }
  const r=await fetch(path,req);
  let data;
  try{data=await r.json();}catch{throw new Error('服务返回了无法读取的内容，请刷新重试。');}
  if (!r.ok) {
    if(r.status===401 && session.authenticated && path!=='/api/login'){
      session={...session,authenticated:false,csrf:null};
      login('登录已过期，请重新登录。');
    }
    throw Object.assign(new Error(data.error || '请求失败，请稍后重试。'),{status:r.status});
  }
  if(data?.pending_approval)throw Object.assign(new Error('已提交审批 #'+data.pending_approval+'，尚未入账（接口与岗位中复核）'),{pending_approval:data.pending_approval});
  return data;
}
function drawError(root,error,retry){
  root.innerHTML='<section class="panel error-panel" role="alert">'+icon('alert',23)+'<h2>暂时无法读取数据</h2><p>'+esc(error.message || '请稍后重试。')+'</p><button class="btn" type="button">重新加载</button></section>';
  root.querySelector('button').onclick=retry;
}
function login(note=''){
  disposeCommands?.();disposeCommands=null;
  displayedTab=null;
  disposeAssistant?.();disposeAssistant=null;
  pageController?.abort();
  delete app.dataset.view;
  delete app.dataset.density;
  revision++;
  openPages=[];
  lastSectionPage.clear();
  app.classList.remove('nav-open');
  document.title='登录 · 禾序 ERP';
  app.setAttribute('aria-busy','false');
  app.innerHTML='<main class="login-layout" id="main"><section class="login-brand"><div class="login-logo">'+mark+'<span>禾序 <small>ERP</small></span></div><div class="login-intro"><h1>电商经营工作台</h1><p>分销订单、库存与广告账务</p></div><div class="field-art" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div></section><section class="login-side"><form id="login-form" class="login-form"><h2>登录工作台</h2><p class="muted">'+(session.local_demo?'当前为演示环境，可使用演示账号体验。':'请输入你的工作账号。')+'</p><label>账号<input name="username" required autocomplete="username" placeholder="输入账号"></label><label>密码<input name="password" type="password" required autocomplete="current-password" placeholder="输入密码"></label><p id="login-error" class="form-error" role="alert">'+esc(note)+'</p><button class="btn primary" type="submit">登录 '+icon('arrow',17)+'</button>'+(session.local_demo?'<button class="btn" type="button" id="demo-login">使用演示账号</button>':'')+'</form></section></main>';
  const form=app.querySelector('form');
  if(session.feishu_sso){
    const link=document.createElement('a');
    link.className='btn';
    link.href='/auth/feishu/start?view='+(matchMedia('(max-width: 760px)').matches?'mobile':'dashboard');
    link.textContent='使用飞书登录';
    form.append(link);
  }
  async function submitLogin(body){
    const buttons=form.querySelectorAll('button');
    buttons.forEach(b=>b.disabled=true);
    form.querySelector('#login-error').textContent='';
    try{
      await api('/api/login',{method:'POST',body});
      session=await api('/api/session');
      if(!session.authenticated)throw new Error('登录状态未保存，请检查浏览器 Cookie 设置。');
      shell(); display();
    }catch(error){form.querySelector('#login-error').textContent=error.message;}finally{buttons.forEach(b=>b.disabled=false);}
  }
  form.onsubmit=ev=>{
    ev.preventDefault();
    const fields=new FormData(form);
    return submitLogin({username:fields.get('username'),password:fields.get('password')});
  };
  const demo=form.querySelector('#demo-login');
  if(demo)demo.onclick=()=>submitLogin({demo:true});
}
async function logout(){
  try{await api('/api/logout',{method:'POST',body:{}});session=await api('/api/session');history.replaceState(null,'',location.pathname+location.search);login();}
  catch(error){toast(error.message,'error');}
}
function shell(){
  disposeCommands?.();disposeCommands=null;
  displayedTab=null;
  disposeAssistant?.();disposeAssistant=null;
  if(session.ad_scoped){
    app.setAttribute('aria-busy','false');
    app.innerHTML='<main id="main" tabindex="-1"><div class="page-heading"><h1>我的广告客户</h1><button class="btn" id="logout">退出登录</button></div><div class="module-root"></div></main>';
    app.querySelector('#logout').onclick=logout;
    return;
  }
  if(session.role==='customer'){
    app.setAttribute('aria-busy','false');
    app.innerHTML='<main id="main" tabindex="-1"><div class="page-heading"><h1>客户门户</h1><button class="btn" id="logout">退出登录</button></div><div class="module-root"></div></main>';
    app.querySelector('#logout').onclick=logout;
    return;
  }
  disposeAssistant=mountAssistant({api,host:document.body});
  const displayUser=session.username||'操作员';
  const nav=sections.map(([name,items])=>'<div class="nav-section"><div class="nav-caption">'+esc(name)+'</div>'+items.filter(([key])=>(!financePage(key)||showAgency())&&(!adminPage(key)||showAdmin())).map(([key,label])=>'<a href="#'+key+'" data-route="'+key+'">'+icon(key,18)+'<span>'+esc(label)+'</span></a>').join('')+'</div>').join('');
  app.setAttribute('aria-busy','false');
  restoreDensity();
  app.innerHTML='<aside id="sidebar" class="sidebar" aria-label="侧栏"><a class="brand" href="#dashboard" aria-label="禾序 ERP 首页">'+mark+'<span>禾序</span><b>ERP</b></a><button class="sidebar-close icon-button" aria-label="关闭导航">'+icon('close')+'</button><label class="nav-search">'+icon('search',15)+'<input type="search" placeholder="查找菜单" aria-label="查找菜单" autocomplete="off"></label><p class="nav-empty" hidden>没有匹配的菜单</p><nav aria-label="主导航">'+nav+'</nav><div class="sidebar-user"><span class="avatar">'+esc(displayUser.charAt(0).toUpperCase())+'</span><div><strong>'+esc(displayUser)+'</strong><small>'+esc(session.can_edit_groups?'开团编辑':({admin:'管理员',editor:'业务操作员',operations:'运营人员',finance:'财务人员',viewer:'只读成员'})[session.role] || '工作台成员')+'</small></div><button id="logout" class="icon-button" aria-label="退出登录" title="退出登录">'+icon('logout',17)+'</button></div></aside><button class="nav-backdrop" aria-label="关闭导航" tabindex="-1"></button><div class="shell-content"><header class="topbar"><button class="mobile-menu icon-button" aria-controls="sidebar" aria-label="打开导航" aria-expanded="false">'+icon('menu')+'</button><div class="crumb"><span id="crumb-section">工作台</span>'+icon('chevron',13)+'<strong id="crumb-current"></strong></div><div class="topbar-right"><button type="button" data-commands aria-haspopup="dialog" aria-keyshortcuts="Meta+k Control+k" aria-label="快速跳转">'+icon('search',15)+'<span>快速跳转</span><kbd>⌘ K</kbd></button><button type="button" id="row-density" class="density-control" aria-pressed="true">'+icon('rows',14)+'<span>紧凑表格</span></button>'+(session.demo?'<span class="demo-dot">演示环境</span>':session.agent_feed?'<span class="demo-dot">正式环境</span>':'')+'<span class="top-date">'+icon('calendar',15)+'<span>'+esc(session.today||'')+'</span></span></div></header><nav id="module-nav" aria-label="业务模块"></nav><div id="workspace-tabs" role="tablist" aria-label="业务页签"></div><main id="main" tabindex="-1"></main></div>';
  if(session.agent_feed && !session.demo && !session.ad_scoped){
    const compact=document.createElement('a');
    compact.href='/api/ui-preview/';
    compact.innerHTML=icon('dashboard',18)+'<span>精简版</span>';
    compact.setAttribute('aria-label','打开禾序精简版');
    app.querySelector('.nav-section')?.append(compact);
  }
  disposeCommands=installCommands(app);
  const search=app.querySelector('.nav-search input');
  function filterMenu(){
    const term=search.value.trim().toLowerCase();
    let count=0;
    for(const group of app.querySelectorAll('.nav-section')){
      let inGroup=0;
      for(const link of group.querySelectorAll('a')){
        const match=(link.textContent+' '+group.querySelector('.nav-caption').textContent)
          .toLowerCase().includes(term);
        link.hidden=!match;
        if(match)inGroup++;
      }
      count+=inGroup;
      group.hidden=inGroup===0;
    }
    app.querySelector('.nav-empty').hidden=count>0;
  }
  search.addEventListener('input',filterMenu);
  search.addEventListener('keydown',e=>{
    if(e.key==='Escape' && search.value){e.stopPropagation();search.value='';filterMenu();}
    if(e.key==='Enter'){
      const link=app.querySelector('nav a:not([hidden])');
      if(link){search.value='';filterMenu();link.click();}
    }
  });
  updateDensity();
  app.querySelector('#row-density').onclick=()=>{
    compactRows=!compactRows;
    try{localStorage.setItem('hexu-density:'+session.username,compactRows?'compact':'standard');}catch{}
    updateDensity();
  };
  const close=()=>toggleNav(false);
  app.querySelector('.mobile-menu').onclick=()=>toggleNav(true);
  app.querySelector('.sidebar-close').onclick=close;
  app.querySelector('.nav-backdrop').onclick=close;
  app.querySelector('nav').onclick=e=>{if(e.target.closest('a')){close();routeFocus=true;}};
  app.querySelector('#logout').onclick=logout;
}
// Modules share table presentation even when a filter replaces its result body.
function restoreDensity(){
  compactRows=true;
  try{compactRows=localStorage.getItem('hexu-density:'+session.username)!=='standard';}catch{}
}
function updateDensity(){
  app.dataset.density=compactRows?'compact':'standard';
  const button=app.querySelector('#row-density');
  if(button)button.setAttribute('aria-pressed',String(compactRows));
}
function renderPageTabs(page){
  const host=app.querySelector('#workspace-tabs');
  const address=route()===location.hash.slice(1).split('?')[0]?location.hash:'#'+page;
  if(!openPages.length)openPages=(session.agent_feed?['dashboard','agency','ads','reconcile']:['dashboard','orders','inventory','settlements']).map(key=>({page:key,address:'#'+key,state:{}}));
  const section=sections.find(([,items])=>items.some(([key])=>key===page))[0];
  lastSectionPage.set(section,page);
  const modules=app.querySelector('#module-nav');
  modules.innerHTML=sections.map(([name,items])=>{
    const target=lastSectionPage.get(name)||items[0][0];
    const address=openPages.find(item=>item.page===target)?.address||'#'+target;
    return '<a href="'+esc(address)+'"'+(name===section?' aria-current="true"':'')+'>'+esc(name)+'</a>';
  }).join('');
  const current=openPages.find(item=>item.page===page);
  if(current){
    if(current.address!==address){current.state={};current.scroll=null;}
    current.address=address;
  }else openPages.push({page,address,state:{}});
  host.innerHTML=openPages.map(item=>{
    const active=item.page===page;
    const label=pageNames[item.page];
    return '<div class="workspace-tab'+(active?' selected':'')+'"><a role="tab" id="tab-'+item.page+'" aria-controls="work-panel" aria-selected="'+active+'" tabindex="'+(active?0:-1)+'" href="'+esc(item.address)+'"'
      +(active?' aria-current="page"':'')+'>'+icon(item.page,14)+esc(label)+'</a>'
      +(item.page==='dashboard'?'':'<button type="button" data-close-page="'+esc(item.page)+'" aria-label="关闭'+esc(label)+'页面">'+icon('close',12)+'</button>')+'</div>';
  }).join('');
  for(const button of host.querySelectorAll('[data-close-page]'))button.onclick=()=>{
    const pos=openPages.findIndex(item=>item.page===button.dataset.closePage);
    if(pos<1)return;
    const active=openPages[pos].page===page;
    const [removed]=openPages.splice(pos,1);
    for(const [name,key] of lastSectionPage)if(key===removed.page)lastSectionPage.delete(name);
    if(active)location.hash=openPages[Math.max(0,pos-1)].address;
    else renderPageTabs(page);
  };
  // The home tab stays fixed. Only drags originating in this tab strip can reorder it.
  function moveTab(from,to){
    if(from<1||to<1||to>=openPages.length||from===to)return;
    const [moved]=openPages.splice(from,1);
    openPages.splice(to,0,moved);
    renderPageTabs(page);
    host.querySelector('#tab-'+moved.page).focus();
    toast(pageNames[moved.page]+' 已移到第 '+(to+1)+' 个页签');
  }
  let dragged=null;
  const entries=[...host.querySelectorAll('.workspace-tab')];
  entries.forEach((entry,index)=>{
    const link=entry.querySelector('a');
    link.draggable=index>0;
    if(!index)return;
    link.title='拖动排序，或按 Alt + 左右方向键移动';
    link.ondragstart=e=>{
      dragged=index;
      e.dataTransfer.effectAllowed='move';
      e.dataTransfer.setData('text/plain',link.textContent);
    };
    link.ondragend=()=>{dragged=null;entries.forEach(el=>el.removeAttribute('data-drop'));};
    entry.ondragover=e=>{
      if(dragged===null||dragged===index)return;
      e.preventDefault();
      entry.dataset.drop=dragged<index?'after':'before';
    };
    entry.ondragleave=e=>{if(!entry.contains(e.relatedTarget))entry.removeAttribute('data-drop');};
    entry.ondrop=e=>{
      if(dragged===null)return;
      e.preventDefault();
      moveTab(dragged,index);
    };
  });
  host.onkeydown=event=>{
    if(!event.target.matches('[role=tab]'))return;
    const tabs=[...host.querySelectorAll('[role=tab]')];
    const index=tabs.indexOf(event.target);
    if(event.altKey&&['ArrowLeft','ArrowRight'].includes(event.key)){
      event.preventDefault();
      moveTab(index,index+(event.key==='ArrowLeft'?-1:1));
      return;
    }
    if(event.key==='Delete'&&index>0){
      event.preventDefault();
      const selected=event.target.getAttribute('aria-selected')==='true';
      event.target.parentNode.querySelector('button').click();
      if(!selected)host.querySelector('[aria-selected=true]')?.focus();
      return;
    }
    const next={ArrowLeft:(index+tabs.length-1)%tabs.length,ArrowRight:(index+1)%tabs.length,Home:0,End:tabs.length-1}[event.key];
    if(next===undefined)return;
    event.preventDefault();
    tabs[next].focus();
    // Manual activation lets a user scan labels before fetching a new page.
  };
  const tab=host.querySelector('.selected');
  if(tab){
    const end=tab.offsetLeft+tab.offsetWidth;
    if(end>host.scrollLeft+host.clientWidth)host.scrollLeft=end-host.clientWidth;
    if(tab.offsetLeft<host.scrollLeft)host.scrollLeft=tab.offsetLeft;
  }
}
function toggleNav(open){
  app.classList.toggle('nav-open',open);
  const trigger=app.querySelector('.mobile-menu');
  trigger?.setAttribute('aria-expanded',String(open));
  if(open)app.querySelector('.sidebar-close')?.focus();
  else if(window.matchMedia('(max-width: 900px)').matches)trigger?.focus();
}
async function display(){
  if(!session.authenticated)return;
  pageController?.abort();
  if(displayedTab?.ready){
    displayedTab.scroll={y:window.scrollY,tables:[...app.querySelectorAll('#main .table-wrap')].map(el=>[el.scrollLeft,el.scrollTop])};
  }
  pageController=new AbortController();
  const version=++revision;
  const page=route();
  app.dataset.view=session.ad_scoped||session.role==='customer'?'portal':page;
  const main=app.querySelector('#main');
  if(!main)return;
  if(session.ad_scoped){
    document.title='我的广告客户 · 禾序 ERP';
    const root=main.querySelector('.module-root');
    root.replaceChildren();
    try{
      const {renderMine}=await import('./ad-scope.js');
      if(version===revision)await renderMine({root,api,esc,money,toast,role:session.role,signal:pageController.signal,
        params:new URLSearchParams(location.hash.split('?')[1]||''),refresh:display},page==='reconcile');
    }catch(error){if(version===revision)drawError(root,error,display);}
    return;
  }
  if(session.role==='customer'){
    document.title='客户门户 · 禾序 ERP';
    const root=main.querySelector('.module-root');
    try{
      const {renderPortal}=await import('./portal.js');
      if(version===revision)await renderPortal({root,api,esc,money,toast,today:session.today});
    }catch(error){if(version===revision)drawError(root,error,display);}
    return;
  }
  document.title=pageNames[page]+' · 禾序 ERP';
  for(const item of app.querySelectorAll('[data-route]')){
    const current=item.dataset.route===page;
    if(current)item.setAttribute('aria-current','page');else item.removeAttribute('aria-current');
  }
  app.querySelector('#crumb-current').textContent=pageNames[page];
  app.querySelector('#crumb-section').textContent=sections.find(([,items])=>items.some(([key])=>key===page))[0];
  renderPageTabs(page);
  displayedTab=openPages.find(item=>item.page===page);
  displayedTab.ready=false;
  main.innerHTML='<div class="page-heading"><div><h1>'+esc(pageNames[page])+'</h1>'+(page==='dashboard'?'<p class="heading-meta"></p>':'')+'</div>'+(page==='dashboard'?'<a class="btn utility-button" href="#jobs">'+icon('jobs',16)+' 数据与任务</a>':'')+'</div><div id="work-panel" role="tabpanel" aria-labelledby="tab-'+page+'" class="module-root" aria-busy="true"><div class="loading-row">正在读取数据…</div></div>';
  const root=main.querySelector('.module-root');
  const ui={root,canEditGroups:session.can_edit_groups===true,manageContracts:session.can_manage_contracts===true,agentFeed:session.agent_feed,demo:session.demo,today:session.today,signal:pageController.signal,api,esc,money,toast,tabState:displayedTab.state,role:session.role,params:new URLSearchParams(location.hash.split('?')[1]||''),refresh:()=>version===revision?display():Promise.resolve()};
  if(routeFocus){main.focus({preventScroll:true});window.scrollTo(0,0);routeFocus=false;}
  try{
    if(ui.agentFeed&&['dashboard','agency','ads','statements','board'].includes(page)){
      const {renderAgent}=await import('./agent-overview.js');
      if(version===revision)await renderAgent(ui,page);
    }else if((ui.agentFeed||ui.manageContracts)&&page==='rebates'){
      const [mod,listing]=await Promise.all([import('./profit.js'),api(ui.agentFeed?'/api/reconcile?directory=profit':'/api/rebate-contracts?directory=1',{signal:ui.signal})]);
      if(version!==revision)return;
      if(listing.source!=='qianchuan_agent')throw Error('读取代理商数据失败，请重新登录。');
      const accounts=listing.accounts.map(r=>({account_id:r.advertiser_id,client:r.customer,product:'巨量千川',is_current:r.is_current,first_day:r.first_day,latest_day:r.latest_day,company_id:r.company_id}));
      const recent=listing.accounts.map(r=>r.latest_day).sort().at(-1);
      root.innerHTML='<section class="stack"><p class="rc-origin">按千川全域消耗试算。默认合计增速与增量两项，扣点选填。结果只供试算，不入账。</p><div data-live-profit></div></section>';
      mod.mountProfit(root.querySelector('[data-live-profit]'),{...ui,agentFeed:true},accounts,ui.params.get('date')||recent);
    }else if(ui.agentFeed&&['credit','ad-check'].includes(page)&&ui.role==='viewer'){
      // Viewers can review the source report, never the restricted financial ledger.
      root.replaceChildren();
    }else if(page==='agency'){
      const {renderAgency}=await import('./agency.js');
      if(version===revision)await renderAgency(ui);
    }else if(page==='credit'){
      const {renderCredit}=await import('./credit.js');
      if(version===revision)await renderCredit(ui);
    }else if(page==='statements'){
      const {renderStatements}=await import('./statements.js');
      if(version===revision)await renderStatements(ui);
    }else if(page==='mobile'&&!ui.demo){
      const {renderAccess}=await import('./mobile-access.js');
      if(version===revision)await renderAccess({...ui,feishuSSO:!!session.feishu_sso});
    }else if(page==='mobile'){
      const {renderMobile}=await import('./mobile.js');
      if(version===revision)await renderMobile({...ui,openAssistant:(id,text)=>disposeAssistant?.open(id,text)});
    }else if(page==='reconcile'){
      const {renderReconcile}=await import('./reconcile.js');
      if(version===revision)await renderReconcile(ui);
    }else if(page==='ad-check'){
      const {renderAdCheck}=await import('./ad-check.js');
      if(version===revision)await renderAdCheck(ui);
    }else if(page==='center'){
      const {renderCenter}=await import('./center.js');
      if(version===revision)await renderCenter(ui);
    }else if(page==='staff'){
      const {renderStaff}=await import('./staff.js');
      if(version===revision)await renderStaff(ui);
    }else if(page==='board'){
      const pin=document.createElement('button');
      pin.className='btn';
      const update=()=>{
        pin.textContent=boardPinned()?'恢复岗位首页':'设为本机首页';
        pin.setAttribute('aria-pressed',String(boardPinned()));
      };
      update();
      pin.onclick=()=>{
        try{
          if(boardPinned())localStorage.removeItem(boardKey());
          else localStorage.setItem(boardKey(),'1');
          update();
          toast('本机登录首页已更新 · '+pageNames[homePage()]);
        }catch{toast('浏览器未允许保存偏好','error');}
      };
      const wall=document.createElement('button');
      wall.className='btn';
      function setWall(enabled){
        app.classList.toggle('wall-mode',enabled);
        wall.textContent=enabled?'退出大屏':'大屏模式';
        wall.setAttribute('aria-pressed',String(enabled));
        pin.hidden=enabled;
      }
      setWall(false);
      wall.onclick=()=>setWall(!app.classList.contains('wall-mode'));
      window.addEventListener('keydown',e=>{
        if(e.key==='Escape')setWall(false);
      },{signal:ui.signal});
      ui.signal.addEventListener('abort',()=>setWall(false),{once:true});
      main.querySelector('.page-heading').append(pin,wall);
      const {renderBoard}=await import('./board.js');
      if(version===revision)await renderBoard(ui);
    }else if(page==='dashboard'){
      const data=await api('/api/dashboard');
      if(version!==revision)return;
      const d=dateParts(data.today||session.today);
      main.querySelector('.heading-meta').textContent=[d.full,d.weekday].filter(Boolean).join(' · ');
      dashboard(data,root);
    }else if(['groups','orders','inventory','settlements'].includes(page)){
      const {renderTrade}=await import('./trade.js');await renderTrade(page,ui);
      if(page==='orders'&&!ui.demo&&(ui.agentFeed||ui.role==='admin')&&version===revision){
        const {mountOrderReader}=await import('./order-reader.js');
        if(version===revision)await mountOrderReader(ui);
      }
    }else if(['ads','rebates','advances'].includes(page)){
      const {renderAds}=await import('./ads.js');await renderAds(page,ui);
    }else if(['fulfillment','cashdesk','connections'].includes(page)){
      const {renderWorkflow}=await import('./workflow.js');await renderWorkflow(page,{...ui,openKey:provider=>disposeAssistant?.openKey(provider)});
      if(page==='connections'&&['finance','admin'].includes(ui.role)){
        const {renderFinanceControl}=await import('./finance_control.js');
        await renderFinanceControl(ui);
        if(ui.role==='admin'&&!ui.demo&&version===revision){
          const {renderScope}=await import('./ad-scope.js');
          await renderScope(ui);
        }
      }
    }else if(page==='supplier'){
      const {renderSupplier}=await import('./supplier.js');await renderSupplier(page,ui);
    }else if(page==='jobs'){
      const {renderJobs}=await import('./jobs.js');await renderJobs(page,ui);
    }else{
      const {renderProducts}=await import('./products.js');await renderProducts(page,ui);
    }
    if(version!==revision)return;
    const canReadSales = !ui.demo && (ui.agentFeed || ui.role==='admin');
    if(!ui.demo && ['settlements','supplier'].includes(page) && (canReadSales || ui.role==='finance')){
      const {mountSalesEvidence}=await import('./sales-evidence.js');
      if(version===revision)await mountSalesEvidence(page,ui);
    }else if(canReadSales && ['groups','fulfillment'].includes(page)){
      const {mountPlanning}=await import('./planning-evidence.js');
      if(version===revision)await mountPlanning(page,ui);
    }else if(ui.agentFeed && ['cashdesk','credit','ad-check'].includes(page)){
      const {mountAdEvidence}=await import('./ad-evidence.js');
      if(version===revision)await mountAdEvidence(page,ui);
    }else if((canReadSales && ['dashboard','jobs'].includes(page)) || (page==='jobs' && !ui.demo && ui.role==='finance')){
      const {mountDistribution}=await import('./distribution-overview.js');
      if(version===revision)await mountDistribution(page,ui);
    }
    if(version!==revision)return;
    const position=displayedTab.scroll;
    if(position && !root.querySelector('.error-panel')){
      root.querySelectorAll('.table-wrap').forEach((el,i)=>{
        if(position.tables[i]) [el.scrollLeft,el.scrollTop]=position.tables[i];
      });
      if(!window.scrollY)window.scrollTo(0,position.y);
    }
    displayedTab.ready=true;
  }catch(error){if(version===revision)drawError(root,error,display);}
  finally{if(version===revision)root.setAttribute('aria-busy','false');}
}
function kpi(label,value,glyph,url,extra,accent=false){
  const cents=money(value);
  const currency=cents!=='—' && cents.startsWith('¥')?'<small>¥</small>':'';
  return '<a class="kpi '+(accent?'feature':'')+'" href="#'+url+'"><div class="kpi-top"><span>'+esc(label)+'</span><i>'+icon(glyph,18)+'</i></div><strong class="kpi-number">'+currency+esc(currency?cents.slice(1):cents)+'</strong><div class="kpi-bottom"><span>'+esc(extra)+'</span>'+icon('arrow',14)+'</div></a>';
}
function dashboard(data,root){
  const tr=data.trade||{},ad=data.ads||{};
  const groups=Array.isArray(tr.groups)?tr.groups:[];
  const alerts=Array.isArray(ad.alerts)?ad.alerts:[];
  const adsDay=ad.as_of||ad.date;
  const alertBody=alerts.slice(0,3).map(a=>'<a class="alert-row" href="#ads"><span class="alert-dot"></span><div><strong>'+esc(a.client)+'</strong><p>'+esc(a.message)+'</p></div>'+icon('chevron',14)+'</a>').join('');
  const spaceLink=(page,label)=>'<a class="desk-link" href="#'+page+'">'+icon(page,16)+'<span>'+label+'</span>'+icon('chevron',14)+'</a>';
  root.innerHTML='<div class="dashboard-layout"><div class="kpi-grid">'+
    kpi(tr.missing_retail?'已知净销售额':'累计净销售额',tr.net_sales,'trend','orders',tr.missing_retail?'实付待补 '+num.format(tr.missing_retail)+' 行':'成交订单 '+num.format(tr.order_count??0)+' 单',true)+
    kpi('客户未收款',tr.receivable,'incoming','settlements','按分销订单核算')+
    kpi('品牌未付款',tr.payable,'outgoing','settlements','按订单结算价核算')+
    kpi('广告消耗',ad.spend,'ads','ads',iso(adsDay)?adsDay+' 消耗':'前一日投放消耗')+
    '</div><div class="overview-grid"><section class="panel chart-panel"><div class="panel-head"><div><h2>经营趋势</h2><p id="chart-caption" class="muted"></p></div><div class="segmented" role="group" aria-label="趋势指标"><button type="button" data-series="sales" aria-pressed="true">净销售额</button><button type="button" data-series="spend" aria-pressed="false">广告消耗</button></div></div><div id="trend-chart"></div></section>'+
    '<section class="panel alert-panel"><div class="panel-head"><h2>余额提醒 <span class="alert-count">'+alerts.length+'</span></h2><a class="text-link" href="#ads">全部账户 '+icon('arrow',14)+'</a></div><div class="alert-list">'+(alertBody||'<div class="no-alert">'+icon('check',18)+'<span>暂无余额预警</span></div>')+'</div><div class="desk-links"><h3>常用工作</h3>'+spaceLink('board','查看订单作业看板')+spaceLink('supplier','核对品牌结算原单')+spaceLink('advances','查询垫款与回款')+'</div></section></div>'+
    '<section class="panel groups-panel"><div class="panel-head"><h2>开团销售排行</h2><div class="actions"><div class="segmented" role="group" aria-label="排行依据"><button type="button" data-rank="sales" aria-pressed="true">按净销售额</button><button type="button" data-rank="orders" aria-pressed="false">按订单数</button></div><a class="text-link" href="#groups">全部团次 '+icon('arrow',15)+'</a></div></div><div class="table-wrap"><table><thead><tr><th>团次 / 团号</th><th>下游客户</th><th class="num">订单数</th><th class="num">净销售额</th><th>状态</th></tr></thead><tbody data-ranking></tbody></table></div>'+(groups.length?'':'<div class="empty">还没有已记录的开团数据。</div>')+'</section></div>';
  const rank=key=>{
    const top=[...groups].sort((a,b)=>(b[key]??-Infinity)-(a[key]??-Infinity)
      ||String(a.code||'').localeCompare(String(b.code||''),'zh-CN')).slice(0,5);
    root.querySelector('[data-ranking]').innerHTML=top.map((g,i)=>{
      const query=g.code?'?group='+encodeURIComponent(g.code):'';
      const detail='<a class="rank-link" href="#groups'+esc(query)+'"><strong>'+esc(g.name||g.code)+'</strong><small>'+esc(g.code)+'</small></a>';
      return '<tr><td><div class="rank-identity"><span class="table-index">'+(i+1)+'</span>'+detail+'</div></td><td>'+esc(g.client)+'</td><td class="num"><a class="number-link" aria-label="'+esc(g.name+'的订单明细')+'" href="#orders'+esc(query)+'">'+esc(num.format(g.orders??0))+'</a></td><td class="num">'+esc(money(g.sales))+(g.missing_retail?' <small class="muted">实付待补</small>':'')+'</td><td><span class="badge '+(String(g.status).includes('中')?'good':'')+'">'+esc(g.status||'—')+'</span></td></tr>';
    }).join('');
    for(const button of root.querySelectorAll('[data-rank]'))button.setAttribute('aria-pressed',String(button.dataset.rank===key));
  };
  for(const button of root.querySelectorAll('[data-rank]'))button.onclick=()=>rank(button.dataset.rank);
  rank('sales');
  const change=key=>{
    const chart=root.querySelector('#trend-chart');
    const points=(key==='sales'?tr.trend:ad.trend)||[];
    for(const b of root.querySelectorAll('[data-series]'))b.setAttribute('aria-pressed',String(b.dataset.series===key));
    plot(chart,root.querySelector('#chart-caption'),points,key);
    if(key==='sales'&&tr.missing_retail) root.querySelector('#chart-caption').append(' · 仅含已知实付');
  };
  root.querySelectorAll('[data-series]').forEach(b=>b.onclick=()=>change(b.dataset.series));
  change('sales');
}
function plot(el,caption,raw,key){
  const points=[...raw].filter(p=>iso(p.date)).sort((a,b)=>a.date.localeCompare(b.date)).slice(-30);
  if(!points.length || !points.some(p=>finite(p[key]))){caption.textContent='';el.innerHTML='<div class="empty chart-empty">此期间暂无趋势数据。</div>';return;}
  const name=key==='sales'?'净销售额':'广告消耗';
  caption.textContent=points[0].date+' 至 '+points.at(-1).date+' · 元';
  const width=660,height=189,left=58,right=14,top=13,bottom=30;
  const data=points.map(p=>finite(p[key])?p[key]/100:null);
  const lo=Math.min(0,...data.filter(n=>n!==null)),hi=Math.max(0,...data.filter(n=>n!==null));
  const magnitude=Math.pow(10,Math.floor(Math.log10((hi-lo||3)/3)));
  const step=[1,2,2.5,5,10].map(n=>n*magnitude).find(n=>n>=(hi-lo||3)/3)||magnitude*10;
  const lower=Math.floor(lo/step)*step,upper=Math.ceil(hi/step)*step || (lo<0?0:step*3);
  const x=i=>left+(width-left-right)*(points.length===1?0.5:i/(points.length-1));
  const y=v=>top+(upper-v)/(upper-lower)*(height-top-bottom);
  const labels=v=>Math.abs(v)>=10000?num.format(v/10000)+'万':num.format(v);
  const grid=[];
  for(let i=0;i<=Math.round((upper-lower)/step);i++){
    const val=lower+i*step,py=y(val);
    grid.push('<path d="M'+left+' '+py+'H'+(width-right)+'" class="chart-grid"/><text x="'+(left-9)+'" y="'+(py+4)+'" text-anchor="end">'+esc(labels(val))+'</text>');
  }
  const ticks=new Set(Array.from({length:Math.min(6,points.length)},(_,i)=>Math.round(i*(points.length-1)/Math.max(1,Math.min(6,points.length)-1))));
  const dates=[...ticks].map(i=>'<text x="'+x(i)+'" y="'+(height-5)+'" text-anchor="middle">'+esc(points[i].date.slice(5).replace('-','/'))+'</text>').join('');
  let parts=[],segment=[];
  for(let i=0;i<data.length;i++){
    if(data[i]===null){if(segment.length)parts.push(segment);segment=[];}else segment.push([x(i),y(data[i])]);
  }
  if(segment.length)parts.push(segment);
  const lines=parts.map(s=>{
    const line=s.map(([a,b],i)=>(i?'L':'M')+a+' '+b).join(' ');
    return '<path d="'+line+' L'+s.at(-1)[0]+' '+y(0)+' L'+s[0][0]+' '+y(0)+' Z" fill="url(#chart-fill)"/><path class="chart-line" d="'+line+'"/>';
  }).join('');
  const dots=points.map((p,i)=>data[i]===null?'':'<circle cx="'+x(i)+'" cy="'+y(data[i])+'" r="'+(points.length>16?2:3)+'" class="chart-dot"/><circle cx="'+x(i)+'" cy="'+y(data[i])+'" r="8" fill="transparent"><title>'+esc(p.date+' '+name+' '+money(p[key]))+'</title></circle>').join('');
  el.innerHTML='<div class="chart-scroll"><svg viewBox="0 0 '+width+' '+height+'" class="chart-svg" role="img" aria-label="'+esc(name+'，'+caption.textContent)+'"><defs><linearGradient id="chart-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#418d7e" stop-opacity=".27"/><stop offset="100%" stop-color="#8fc9bc" stop-opacity=".045"/></linearGradient></defs>'+grid.join('')+dates+lines+dots+'</svg></div><details class="chart-details"><summary>逐日数据</summary><div class="table-wrap"><table><thead><tr><th>日期</th><th class="num">'+name+'</th></tr></thead><tbody>'+points.map(p=>'<tr><td>'+esc(p.date)+'</td><td class="num">'+esc(money(p[key]))+'</td></tr>').join('')+'</tbody></table></div></details>';
}
async function start(){
  try{session=await api('/api/session');if(session.authenticated){shell();await display();}else login();}
  catch(error){app.setAttribute('aria-busy','false');drawError(app,error,start);}
}
document.querySelector('.skip-link').onclick=e=>{e.preventDefault();app.querySelector('#main')?.focus();};
window.addEventListener('hashchange',()=>{routeFocus=true;display();});
window.addEventListener('keydown',e=>{
  if(!app.classList.contains('nav-open'))return;
  if(e.key==='Escape')toggleNav(false);
  if(e.key==='Tab'){
    const items=[...document.querySelectorAll('#sidebar a,#sidebar button,#sidebar input')].filter(x=>x.offsetParent!==null);
    if(!items.length)return;
    if(e.shiftKey&&document.activeElement===items[0]){e.preventDefault();items.at(-1).focus();}
    else if(!e.shiftKey&&document.activeElement===items.at(-1)){e.preventDefault();items[0].focus();}
  }
});
start();
