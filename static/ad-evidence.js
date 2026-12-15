import { matches } from './reconcile-search.js';

// Only the API side of a reconciliation. Never infer a cash movement or a credit limit.
const sections = {
  credit: ['授信参考 · 客户投放规模', '按公司编号汇总。额度以审批记录为准，已用额度需查未收垫款。'],
  cashdesk: ['预存核对 · 广告账户归属', '按收款凭证上的广告账户 ID 查客户与公司编号。到账、分配和余额以预存台账为准。'],
  advances: ['垫款核对 · 客户投放明细', '用客户名或账户 ID 核对投放范围。垫款、回款和未收本金以实际资金流水为准。'],
  'ad-check': ['文件核对 · 千川接口原值', '对照同日、同账户、同口径的文件列。全域与竞价不可相加，两项差异不代表错账。']
};

const amount = n => Number.isSafeInteger(n) && n >= 0;
function sum(rows, key) {
  let value=0;
  for(const row of rows){
    if(!amount(row[key]) || !amount(value+row[key]))return null;
    value+=row[key];
  }
  return value;
}

function validate(report, requested) {
  if(report?.source!=='qianchuan_agent'||report.demo||!Array.isArray(report.rows)||
      !/^\d{4}-\d{2}-\d{2}$/.test(report.day)||(requested&&report.day!==requested))throw Error();
  const ids=new Set();
  for(const row of report.rows){
    if(row.day!==report.day||typeof row.advertiser_id!=='string'||!/^\d+$/.test(row.advertiser_id)||
      typeof row.company_id!=='string'||!/^\d+$/.test(row.company_id)||ids.has(row.advertiser_id))throw Error();
    ids.add(row.advertiser_id);
  }
  return report;
}

export async function mountAdEvidence(page, ui, ledgerDay='') {
  const {root, api, esc:e, money, signal, params, tabState={}}=ui;
  if(!ui.agentFeed||ui.demo||signal?.aborted||!['viewer','admin'].includes(ui.role)||!Object.hasOwn(sections,page))return;
  const [title, hint]=sections[page];
  const checking=page==='ad-check', grouped=page==='credit'||page==='advances';
  const restricted=ui.role==='viewer' && (page==='credit'||checking);
  const state=tabState.adEvidence??={};
  const linkedClient=page==='advances'?params?.get('client'):'';
  const box=document.createElement('section');
  box.className='panel rc-daily rc-overview';
  box.dataset.adEvidence=page;
  box.innerHTML=`<div class="rc-bar">
    <div><h2>${title}</h2><small>${hint}${restricted?(checking?' 文件上传与正式核对仅向财务和管理员开放。':' 仅财务和管理员可查看或设置授信。'):''}</small></div>
    <div class="rc-actions"><label>消耗日期（北京） <input data-report-day type="date" required></label>
      <button type="button" data-latest>最近有数据</button></div>
    </div>
    <div class="rc-filters">
      <label>搜索客户或广告账户<input data-report-search type="search" maxlength="100" placeholder="客户名、公司编号、投放名称、ID 或尾号" autocomplete="off"></label>
      <button type="button" data-clear>清空搜索</button>
      <select data-scope aria-label="账户范围"><option value="">全部账户</option><option value="active">当日有消耗</option><option value="mismatch">归属待核对</option><option value="partial">仅部分日期有日报</option></select>
    </div><div data-report></div>`;
  // Existing finance records and editing controls remain in place.
  if(page==='advances'||ui.role==='admin'||root.querySelector('table'))root.append(box);
  else root.prepend(box);
  const q=s=>box.querySelector(s);
  const dayInput=q('[data-report-day]'), latest=q('[data-latest]'), search=q('[data-report-search]'),
    clear=q('[data-clear]'), scope=q('[data-scope]'), body=q('[data-report]');
  search.value=state.term??params?.get('account')??params?.get('q')??'';
  scope.value=state.scope||'';
  let report, serial=0;
  const fmt=n=>amount(n)?e(money(n)):'—';
  const opened=new Set();

  function draw(){
    clear.hidden=!search.value;
    if(!report)return;
    const {day}=report, elapsed=Number(day.slice(-2));
    const covered=r=>Number.isInteger(r.reported_days)&&r.reported_days>=1&&r.reported_days<=elapsed;
    const rows=report.rows.filter(r=>{
      if(linkedClient&&r.customer!==linkedClient)return false;
      if(!matches(r,search.value))return false;
      if(scope.value==='active')return r.cost_cents>0||r.bid_cents>0;
      if(scope.value==='mismatch')return !!r.mismatch;
      if(scope.value==='partial')return r.reported_days!==elapsed;
      return true;
    });
    const clients=new Map();
    for(const row of rows){
      if(!clients.has(row.company_id))clients.set(row.company_id,[]);
      clients.get(row.company_id).push(row);
    }
    const notes=checking?'仅列当日接口数据，未比对文件。':'月内累计仅含所列账户在同一公司名下的已报日。';
    const heading=`<div class="rc-client-heading"><div><h3 role="status">千川代理商日报 · ${e(day)}${report.rows.length?' · '+clients.size+' 家客户 · '+rows.length+' 个账户':''}</h3>
      <small>${(scope.value||search.value)?'仅汇总筛选结果。':''}${notes}</small></div>
      <a href="#reconcile?day=${e(day)}">查看当日日耗 →</a></div>`;
    if(!rows.length){
      const message=report.rows.length?'没有匹配的账户，请核对名称、ID 或筛选条件。':'当天暂无千川日报，请调整日期或选择最近有数据。';
      body.innerHTML=heading+'<p class="rc-hint">'+message+'</p>';
      return;
    }
    const head=[grouped?'客户 / 公司编号':'投放账户 / ID',grouped?'账户数':'客户 / 公司编号','当日全域',checking?'当日竞价':'月内已报全域',
      page==='credit'?'月内全域日均':'本月已报天数','明细'];
    const td=(i,text,label=head[i])=>`<td data-label="${label}"${i>=2&&i<=4?' class="num"':''}>${text}</td>`;
    const client=r=>`<b>${e(r.customer)}</b><small>${e(r.company_id)}</small>`;
    function metrics(items){
      const monthly=sum(items,'month_cost_cents');
      const complete=items.every(r=>!r.mismatch&&r.reported_days===elapsed&&r.customer===items[0].customer);
      const daily=complete && monthly!=null ? fmt(Math.round(monthly/elapsed)) : '—';
      const days=items.map(r=>r.reported_days);
      const daysText=items.every(covered)?(new Set(days).size===1?days[0]:Math.min(...days)+'–'+Math.max(...days))+' / '+elapsed:'—';
      return td(2,fmt(sum(items,'cost_cents')))+td(3,checking?fmt(sum(items,'bid_cents')):fmt(monthly))
        +td(4,(page==='credit'?daily+'<small>已报 '+daysText+' 天</small>':daysText));
    }
    function account(r){
      const href='#reconcile?'+new URLSearchParams({day,account:r.advertiser_id});
      const rebate='#rebates?'+new URLSearchParams({client:r.customer,account:r.advertiser_id,date:day});
      const identity=`<a href="${e(href)}">${e(r.advertiser_name)}</a><small>${e(r.advertiser_id)}</small>`;
      const flag=r.mismatch?'<small class="rc-gap">归属待核对</small>':'';
      const links=`<div class="rc-actions"><a href="${e(href)}">查日耗</a>${!r.mismatch&&r.customer&&page!=='cashdesk'?' <a href="'+e(rebate)+'">试算返点</a>':''}</div>`;
      return '<tr'+(grouped?' class="rc-sub"':'')+'>'+td(0,identity,'投放账户 / ID')+
        td(1,(grouped?e(r.customer):client(r))+flag,grouped?'客户':'客户 / 公司编号')+metrics([r])+td(5,links)+'</tr>';
    }
    const byMonth=(a,b)=>(b.month_cost_cents??-1)-(a.month_cost_cents??-1);
    const content=grouped?[...clients].map(([id,items])=>({id,items,month_cost_cents:sum(items,'month_cost_cents')}))
      .sort(byMonth).map(({id,items})=>{
        const expanded=opened.has(id), first=items[0];
        const warning=items.some(r=>r.mismatch||r.customer!==first.customer)?'<small class="rc-gap">归属待核对</small>':'';
        const toggle=`<button type="button" data-company="${e(id)}" aria-expanded="${expanded}">${expanded?'收起':'查账户'}</button>`;
        return '<tr>'+td(0,client(first)+warning)+td(1,items.length)+metrics(items)+td(5,toggle)+'</tr>'+
          (expanded?items.sort(byMonth).map(account).join(''):'');
      }).join(''):rows.sort(checking?(a,b)=>Number(b.mismatch)-Number(a.mismatch)||b.cost_cents-a.cost_cents:byMonth).map(account).join('');
    body.innerHTML=heading+(page==='credit'?'<small>日均仅在所列账户归属一致、从本月 1 日至所选日每天均有日报时计算。</small>':'')+
      '<div class="table-wrap"><table><thead><tr>'+head.map((text,i)=>'<th'+(i>=2&&i<=4?' class="num"':'')+'>'+text+'</th>').join('')+
      '</tr></thead><tbody>'+content+'</tbody></table></div>';
  }
  async function load(day, initial=false){
    const version=++serial;
    const stale=()=>version!==serial||signal?.aborted||!root.contains(box);
    report=null;
    body.innerHTML='<p class="rc-hint">正在读取千川日报…</p>';
    dayInput.value=day;
    latest.disabled=true;
    const get=async d=>validate(await api('/api/reconcile'+(d?'?day='+encodeURIComponent(d):''),{signal}),d);
    try{
      let result=await get(initial&&day===ui.today?'':day);
      if(stale())return;
      // A ledger cutoff can be later than the latest available daily report.
      if(initial && result.day>day){
        result=await get(day);
        if(stale())return;
      } else if(initial && !result.rows.length && result.latest_day && result.latest_day<day && result.latest_day!==result.day){
        result=await get(result.latest_day);
        if(stale())return;
      }
      report=result;
      latest.textContent=result.latest_day?'最近有数据 ('+result.latest_day+')':'最近有数据';
      state.day=dayInput.value=result.day;
      draw();
    }catch{
      if(!stale())body.innerHTML='<p class="rc-gap" role="alert">千川日报读取失败，请检查同步状态或重新选择日期。</p>';
    }finally{if(!stale())latest.disabled=false;}
  }
  dayInput.onchange=()=>load(dayInput.value);
  latest.onclick=()=>load('');
  search.oninput=()=>{state.term=search.value;draw();};
  clear.onclick=()=>{state.term=search.value='';draw();search.focus();};
  scope.onchange=()=>{state.scope=scope.value;draw();};
  body.onclick=event=>{
    const btn=event.target.closest('[data-company]');
    if(!btn)return;
    const id=btn.dataset.company, scroll=body.querySelector('.table-wrap').scrollTop;
    opened.has(id)?opened.delete(id):opened.add(id);
    draw();
    body.querySelector('.table-wrap').scrollTop=scroll;
    body.querySelector('[data-company="'+id+'"]')?.focus({preventScroll:true});
  };
  const newCutoff=!!ledgerDay && ledgerDay!==state.cutoff;
  state.cutoff=ledgerDay;
  const target=newCutoff?ledgerDay:state.day||params?.get('date')||params?.get('day')||'';
  await load(target,newCutoff);
}
