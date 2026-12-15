import {matches} from './reconcile-search.js';

export async function renderMonth(ui) {
  const {root,api,signal,params,esc:e,money,tabState:state={}} = ui;
  const open = state.monthOpen ??= new Set();
  const fmt = value => e(money(value));
  const days = dates => dates.map(d=>Number(d.slice(-2))).join('、');
  const sum = (rows,key) => rows.reduce((v,r)=>v+r[key],0);
  root.innerHTML = `<section class="panel rc-daily rc-overview" data-agent-month>
    <div class="rc-bar"><div><h2>客户月内消耗核对 <span class="badge">只读</span></h2>
      <small>按每日归属分别汇总，含月内转出账户。全域和竞价不可相加。仅作核对依据，不生成正式月结单。</small></div>
      <div class="actions"><label>截至日期（北京）<input type="date" data-act="day" required></label>
        <button data-act="latest">最近有数据</button></div></div>
    <div class="rc-filters"><label>搜索客户或投放账户<input type="search" data-act="q" maxlength="100" placeholder="客户、公司编号、投放名称、账户 ID"></label>
      <button data-act="clear">清空搜索</button></div>
    <div data-body></div></section>`;
  const el = key=>root.querySelector('[data-act="'+key+'"]');
  const date=el('day'), q=el('q'), body=root.querySelector('[data-body]');
  q.value=state.q??params?.get('q')??params?.get('client')??params?.get('account')??'';
  let request, report;
  signal?.addEventListener('abort',()=>request?.abort(),{once:true});
  function account(r) {
    const key=r.company_id+'-'+r.advertiser_id;
    const expanded=open.has(key);
    const warning=(r.other_days ? '<small>另有 '+r.other_days+' 天归属其他公司</small>' : '')+
      (r.unreported.length ? '<small class="rc-gap">无日报 '+days(r.unreported)+' 日</small>' : '')+
      (r.mismatch ? '<small class="rc-gap">归属有差异</small>' : '');
    const daily=expanded?r.entries.map(p=>{
      const link='#reconcile?'+new URLSearchParams({day:p.day,account:r.advertiser_id});
      return `<tr><td data-label="日期"><a href="${e(link)}">${e(p.day)}</a></td>
        <td data-label="归属">${p.mismatch?'归属有差异':'本公司'}</td>
        <td class="num" data-label="当日全域">${fmt(p.cost_cents)}</td>
        <td class="num" data-label="当日竞价">${fmt(p.bid_cents)}</td>
        <td data-label="核对"><a href="${e(link)}">查日耗</a></td></tr>`;
    }).join(''):'';
    return `<tr class="rc-sub"><td data-label="投放账户">${e(r.advertiser_name)}<small>${e(r.advertiser_id)}</small></td>
      <td data-label="本公司已报">${r.entries.length} 天${warning}</td>
      <td class="num" data-label="月内全域">${fmt(r.cost_cents)}</td>
      <td class="num" data-label="月内竞价">${fmt(r.bid_cents)}</td>
      <td data-label="明细"><button data-toggle="${key}" aria-expanded="${expanded}">${expanded?'收起逐日':'查逐日'}</button></td></tr>${daily}`;
  }
  function draw() {
    el('clear').hidden=!q.value;
    if (!report) return;
    const {day,missing_days}=report;
    const rows=report.rows.filter(r=>matches(r,q.value));
    const groups=new Map();
    for(const r of rows) {
      if(!groups.has(r.company_id)) groups.set(r.company_id,[]);
      groups.get(r.company_id).push(r);
    }
    const counts=new Set(rows.map(r=>r.advertiser_id));
    let html=day?'<div class="rc-origin">'+e(day.slice(0,8))+'01 至 '+e(day)+
      (q.value?' · 仅汇总筛选结果':'')+' · 无日报日不补零，可能包括未开户或停投日期。'+
      (missing_days.length?'<small class="rc-gap">整日无日报 '+days(missing_days)+' 日</small>':'')+'</div>':'';
    if(!rows.length) {
      body.innerHTML=html+'<p class="empty">'+(report.rows.length?'没有匹配记录，请调整搜索条件。':'本期尚无日报，请修改截止日期。')+'</p>';
      return;
    }
    const cards=[['月内已报全域',fmt(sum(rows,'cost_cents'))],['月内已报竞价',fmt(sum(rows,'bid_cents'))],
      ['投放账户（去重）',counts.size],['客户数',groups.size]];
    html+='<div data-summary>'+cards.map(([k,v])=>'<div>'+k+'<strong>'+v+'</strong></div>').join('')+'</div>';
    const companies=Array.from(groups,([id,items])=>({id,items,total:sum(items,'cost_cents')})).sort((a,b)=>b.total-a.total);
    body.innerHTML=html+'<div class="table-wrap"><table><thead><tr><th>客户 / 账户</th><th>账户 / 已报天数</th>'+
      '<th class="num">全域消耗</th><th class="num">竞价消耗</th><th>明细</th></tr></thead><tbody>'+
      companies.map(({id,items,total})=>{
        const expanded=open.has(id);
        const customer=items.reduce((a,b)=>a.entries.at(-1).day>=b.entries.at(-1).day?a:b).customer;
        const flags=[items.some(r=>r.other_days)&&'月内转户',items.some(r=>r.unreported.length)&&'部分日期无日报',
          items.some(r=>r.mismatch)&&'归属有差异'].filter(Boolean).join(' · ');
        return `<tr><td data-label="客户"><b>${e(customer)}</b><small>${e(id)}</small><small class="rc-gap">${flags}</small></td>
          <td data-label="账户数">${items.length} 户</td><td class="num" data-label="月内全域">${fmt(total)}</td>
          <td class="num" data-label="月内竞价">${fmt(sum(items,'bid_cents'))}</td>
          <td data-label="明细"><button data-toggle="${id}" aria-expanded="${expanded}">${expanded?'收起账户':'查账户'}</button></td></tr>`+
          (expanded?items.map(account).join(''):'');
      }).join('')+'</tbody></table></div>';
  }
  async function load(day) {
    request?.abort();
    const current=request=new AbortController();
    report=null;
    body.innerHTML='<p class="rc-hint">正在核对月内日报…</p>';
    date.value=day;
    try {
      const data=await api('/api/reconcile?view=month'+(day?'&day='+encodeURIComponent(day):''),{signal:current.signal});
      if(current.signal.aborted || signal?.aborted)return;
      if(data.source!=='qianchuan_agent'||data.view!=='month'||(day&&day!==data.day)||
        !Array.isArray(data.rows)||data.rows.some(r=>!/^\d+$/.test(r.company_id)||!/^\d+$/.test(r.advertiser_id)))throw Error();
      report=data;
      state.day=date.value=data.day||'';
      el('latest').textContent=data.latest_day?'最近有数据（'+data.latest_day+'）':'最近有数据';
      draw();
    } catch {
      if(current.signal.aborted || signal?.aborted)return;
      report=null;
      body.innerHTML='<p class="rc-gap">月内日报读取失败，请核对日期或重新读取。</p><button data-retry>重新读取</button>';
    }
  }
  body.onclick=event=>{
    if(event.target.closest('[data-retry]'))return load(date.value);
    const button=event.target.closest('[data-toggle]');
    if(!button)return;
    const key=button.dataset.toggle, top=button.closest('.table-wrap').scrollTop;
    open.has(key)?open.delete(key):open.add(key);
    draw();
    body.querySelector('.table-wrap').scrollTop=top;
    body.querySelector('[data-toggle="'+key+'"]')?.focus({preventScroll:true});
  };
  q.oninput=()=>{state.q=q.value; draw();};
  el('clear').onclick=()=>{state.q=q.value=''; q.focus(); draw();};
  el('latest').onclick=()=>load('');
  date.onchange=()=>load(date.value);
  await load(state.day??params?.get('date')??params?.get('day')??'');
}
