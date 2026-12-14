// Foreground amounts come from the same server-side read transaction.
// Only the bar heights and widths below are computed in the browser.
const url=(page,query)=>'#'+page+'?'+new URLSearchParams(query);
const dayLink=day=>url('agency',{day});
const ledgerLink=date=>url('ads',{date,balance_date:date});
const shortDay=date=>date.slice(5).replace('-','/');

export async function renderAgency({root,api,esc:e,money:m,params,signal,refresh,tabState={}}){
  const day=params.get('day');
  const d=await api('/api/agency-overview'+(day?'?day='+encodeURIComponent(day):''),{signal});
  if(signal.aborted)return;
  const link=(href,label)=>'<a href="'+e(href)+'">'+e(label)+' ↗</a>';
  const money=v=>v==null?'待报':e(m(v));
  const loss=v=>v<0?'ag-risk':'';
  const balanceTime=w=>w.balance_observed_at?.slice(0,16).replace('T',' ')||w.balance_date||'无快照';
  const relative=(label,date)=>'<a href="'+dayLink(date)+'" '+(date===d.day?'aria-current="date"':'')+'>'+e(label)+'</a>';
  const cashLink=url('advances',{date:d.day});
  const rebatesLink=url('rebates',{date:d.day});
  const card=(label,value,note,href,cls='')=>`<a class="ag-card ${cls}" href="${e(href)}">
    <span>${e(label)} <b aria-hidden="true">↗</b></span><strong>${value}</strong><small>${e(note)}</small></a>`;
  const partial=r=>r.posted<r.expected;
  const summary=r=>r.expected===0?'无启用账户':partial(r)?'缺 '+(r.expected-r.posted)+' 个账户日':'全部已报';
  const showSpend=r=>money(r.known)+(partial(r)?'<small class="ag-warn">'+summary(r)+'</small>':'');
  const peak=Math.max(...d.trend.map(r=>r.known??0),1);
  const dayText=r=>shortDay(r.day)+'　'+(r.known==null?'暂无金额':m(r.known))+'　'+r.posted+'/'+r.expected+' 户已报';
  const bars=d.trend.map((r,i)=>{
    const labels=d.trend.length>15?4:2;
    const label=(i===d.trend.length-1||(i%labels===0&&d.trend.length-i>1))?r.day.slice(8):'';
    const state=r.expected===0?'none':partial(r)?'incomplete':r.known===0?'zero':'complete';
    return `<a href="${dayLink(r.day)}" data-bar="${i}" aria-label="${e(dayText(r))}" class="${state}">
      <span><i style="height:${100*(r.known||0)/peak}%"></i></span><small>${label}</small></a>`;
  }).join('');
  const riskList=d.aging.map((r,i)=>`<div class="ag-age ag-age-${i}">
    <span>${e(r.label)}</span><span class="ag-track"><i style="width:${d.outstanding?100*r.amount/d.outstanding:0}%"></i></span>
    <small>${r.count} 笔</small><b>${money(r.amount)}</b></div>`).join('');
  const pendingLink=r=>url('reconcile',{day:r.day,account:r.advertiser_id});
  const review=r=>`<div class="ag-line"><div>${link(pendingLink(r),r.customer+' · '+r.advertiser_id)}
    <small>${e(r.day)} · 账本 ${r.ledger_cents==null?'未入账':money(r.ledger_cents)}</small></div>
    <div>核对金额 ${money(r.effective_cents)}</div></div>`;
  const excluded=d.snapshots.filter(s=>s.status!=='计入');
  const itemLink=s=>url('rebates',{client:s.client,snapshot:s.id,date:d.day});
  const estimate=s=>`<div class="ag-line"><div>${link(itemLink(s),'#'+s.id+' '+s.client+' · '+s.status)}
    <small>${e(s.start)} 至 ${e(s.end)} · ${s.accounts.length} 户 · ${e(s.actor)}</small>
    <small>激励合计 ${money(s.total)} − 对客返点 ${money(s.customer)}</small></div>
    <b class="${s.status==='计入'?loss(s.profit):'ag-muted'}">${money(s.profit)}</b></div>`;
  const attention=(label,items,render)=>!items.length?'':`<details class="ag-attention">
    <summary>${label} <b>${items.length}</b></summary><div>${items.map(render).join('')}</div></details>`;
  const latest=d.latest&&![d.today,d.yesterday,d.day].includes(d.latest)?relative('最近有账 '+d.latest,d.latest):'';
  const filters={
    all:['全部',()=>true], late:['逾期',r=>r.overdue>0], loss:['返点倒挂',r=>r.profit<0],
    gap:['月内缺报',r=>partial(r.month)], wallet:['余额预警',r=>r.wallet?.status==='余额预警'],
    open:['待核算',r=>r.profit==null&&r.month.posted>0]
  };
  const chips=Object.entries(filters).map(([key,[name,test]])=>
    '<button type="button" data-filter="'+key+'">'+name+' '+d.customers.filter(test).length+'</button>').join('');
  root.innerHTML=`<section class="agency">
    <div class="ag-tools"><label>经营日 <input type="date" aria-label="经营日" value="${e(d.day)}" min="2000-01-01" max="${e(d.today)}" required></label>
      ${relative('今天',d.today)}${relative('昨天',d.yesterday)}${latest}
      <small>北京时间 · 按当前账本回看</small><button type="button" data-refresh>刷新</button></div>
    <div class="ag-cards">
      ${card(d.day===d.today?'今日已报消耗':'当日已报消耗',money(d.known),d.accounts?d.posted+' / '+d.accounts+' 户已报'+(d.missing.length?' · 待补齐':''):'无启用账户',ledgerLink(d.day),'ag-lead')}
      ${card('月内已报消耗',money(d.month.known),shortDay(d.start)+' – '+shortDay(d.day)+' · '+summary(d.month),ledgerLink(d.day))}
      ${card('月内返点利润试算',d.profit==null?'待核算':money(d.profit),d.included?d.included+' 份计入 · 覆盖消耗 '+m(d.covered):'尚无可计入的核算记录',rebatesLink,loss(d.profit))}
      ${card('逾期未回本金',money(d.overdue),'待收本金合计 '+m(d.outstanding),cashLink,d.overdue?'ag-risk':'')}
    </div>
    <p class="ag-note">千川全域日耗采集至昨日。缺报金额不补零。利润只汇总月内完整、有效且不重叠的激励期，未扣经营成本。逾期按未还本金统计。</p>
    ${attention('千川待复核 · 截至所选日',d.pending,review)}
    ${attention('未计入利润的核算记录',excluded,estimate)}
    <div class="ag-figures">
      <section class="panel"><header><h2>月内每日消耗</h2><small>点柱形查看当日</small></header>
        <div class="ag-tip">${e(dayText(d.trend.at(-1)))}</div><div class="ag-plot">${bars}</div>
        <div class="ag-legend"><span>已报齐</span><span>有缺报</span><span>已报零消耗</span></div>
      </section>
      <section class="panel"><header><h2>待收本金账龄</h2>${link(cashLink,'回款记录')}</header>
        <div class="ag-ages">${riskList}</div>
      </section>
    </div>
    <section class="panel ag-clients"><header><h2>客户经营明细</h2>
      <input type="search" data-search aria-label="查找客户或账户" placeholder="查找客户或账户" value="${e(tabState.search||'')}">
      <select aria-label="排序方式" data-sort><option value="overdue">逾期金额从高到低</option><option value="profit">返点利润从高到低</option><option value="month">月内消耗从高到低</option></select>
    </header>
    <div class="ag-tabs">${chips}</div>
    <div class="table-wrap"><table><thead><tr><th>客户</th><th>当日已报</th><th>月内已报</th><th>返点利润试算</th><th>钱包余额</th><th>待收本金</th><th>其中逾期</th><th>追溯</th></tr></thead>
      <tbody></tbody></table></div><p class="ag-empty" hidden>没有符合条件的客户</p></section>
    <dialog aria-labelledby="ag-title"></dialog>
  </section>`;
  const q=s=>root.querySelector(s);
  const input=q('.ag-tools input');
  input.onchange=()=>{if(input.reportValidity())location.hash=dayLink(input.value);};
  q('[data-refresh]').onclick=refresh;
  const tip=q('.ag-tip');
  for(const bar of root.querySelectorAll('[data-bar]')){
    bar.onmouseenter=bar.onfocus=()=>{tip.textContent=dayText(d.trend[Number(bar.dataset.bar)]);};
    bar.onmouseleave=bar.onblur=()=>{tip.textContent=dayText(d.trend.at(-1));};
  }
  const search=q('[data-search]'),sort=q('[data-sort]'),body=q('tbody'),dialog=q('dialog');
  const buttons=root.querySelectorAll('[data-filter]');
  sort.value=tabState.sort||'overdue';
  function draw(){
    const filter=tabState.filter||'all';
    for(const b of buttons)b.setAttribute('aria-pressed',String(b.dataset.filter===filter));
    const term=search.value.trim().toLowerCase();
    const metric=c=>sort.value==='month'?c.month.known:c[sort.value];
    const rows=d.customers.map((c,i)=>({c,i})).filter(({c})=>filters[filter][1](c)&&
      [c.client,...c.accounts.map(a=>a.account_id)].some(s=>s.toLowerCase().includes(term)));
    rows.sort((a,b)=>(metric(b.c)??-Infinity)-(metric(a.c)??-Infinity)||a.i-b.i);
    body.innerHTML=rows.map(({c,i})=>`<tr>
      <td><strong>${e(c.client)}</strong><small>${c.accounts.length} 个账户</small></td>
      <td>${showSpend(c.daily)}</td><td>${showSpend(c.month)}</td>
      <td class="${loss(c.profit)}">${c.profit==null?'待核算':money(c.profit)+'<small>覆盖 '+money(c.covered)+'</small>'}</td>
      <td>${c.wallet?.balance==null?'—':money(c.wallet.balance)}<small class="${c.wallet?.status==='余额预警'?'ag-warn':''}">${e(c.wallet?.status||'无已启用账户')}</small></td>
      <td>${money(c.outstanding)}</td><td class="${c.overdue?'ag-risk':''}">${money(c.overdue)}${c.oldest?'<small>最长 '+c.oldest+' 天</small>':''}</td>
      <td><button type="button" data-detail="${i}" aria-label="查看${e(c.client)}明细">明细</button></td></tr>`).join('');
    const labels=q('thead tr').cells;
    for(const td of body.querySelectorAll('td:not(:first-child):not(:last-child)'))
      td.dataset.name=labels[td.cellIndex].textContent;
    q('.ag-empty').hidden=!!rows.length;
  }
  for(const b of buttons)b.onclick=()=>{tabState.filter=b.dataset.filter;draw();};
  sort.onchange=()=>{tabState.sort=sort.value;draw();};
  search.oninput=()=>{tabState.search=search.value;draw();};
  draw();

  function account(a){
    const gaps=a.missing.map(date=>link(ledgerLink(date),shortDay(date))).join('　');
    return `<div class="ag-line"><div><strong>${e(a.account_id)}</strong> · ${e(a.product)}
      ${gaps?'<small>缺报日　'+gaps+'</small>':''}</div><div>当日 ${money(a.spend)}
      <small>月内已报 ${money(a.month.known)}</small></div></div>`;
  }
  function loan(a){
    return `<div class="ag-line"><div><strong>${e(a.ref)}</strong> · ${e(a.owner||'未指定负责人')}
      <small>${e(a.due)} 到期 · 本金 ${money(a.amount)} · 已回 ${money(a.paid)}</small>
      ${a.payments.map(p=>'<small>'+e(p.date)+'　'+e(p.ref)+'　'+money(p.amount)+'</small>').join('')}</div>
      <div class="${a.overdue?'ag-risk':''}">${money(a.remaining)}<small>${a.overdue?'逾期 '+a.overdue+' 天':'未逾期'}</small></div></div>`;
  }
  body.onclick=event=>{
    const button=event.target.closest('[data-detail]');
    if(!button)return;
    const c=d.customers[Number(button.dataset.detail)],w=c.wallet;
    const group=(title,action,rows,render,empty)=>`<section><header><h3>${title}</h3>${action}</header>
      ${rows.length?rows.map(render).join(''):'<p class="ag-note">'+empty+'</p>'}</section>`;
    const pending=d.pending.filter(p=>p.customer===c.client);
    dialog.innerHTML=`<header><div><h2 id="ag-title">${e(c.client)}</h2>
      <small>${e(d.start)} 至 ${e(d.day)} · ${summary(c.month)}</small></div>
      <form method="dialog"><button>关闭</button></form></header>
      <div class="ag-body">
      <p class="ag-note">${link(url('credit',{client:c.client,date:d.day}),'查看授信')}　${link(url('statements',{client:c.client,month:d.day.slice(0,7)}),'查看本月结算单')}</p>
      ${w?'<p class="ag-note">钱包余额 '+(w.balance==null?'待核':money(w.balance))+' · '+e(w.status)+' · '+e(balanceTime(w))+'</p>':''}
      ${group('账户消耗',link(ledgerLink(d.day),'消耗与余额'),c.accounts,account,'无已启用账户')}
      ${pending.length?group('待复核','',pending,review):''}
      ${group('返点利润依据',link(url('rebates',{client:c.client,date:d.day}),'核算返点'),d.snapshots.filter(s=>s.client===c.client),estimate,'暂无核算记录')}
      ${group('未结垫款',link(url('advances',{client:c.client,date:d.day}),'垫款回款'),d.advances.filter(a=>a.client===c.client),loan,'无未结垫款')}
      </div>`;
    dialog.showModal();
  };
}
