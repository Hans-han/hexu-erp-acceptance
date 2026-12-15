import {mountRebateSource,showRebateProof} from './rebate-source.js';
import {mountAuto} from './auto-profit.js';

// Only convert user-entered percentages and yuan here. The server computes all payouts.
function hundredths(text){
  const parts=/^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(text.trim().replace(/^\./,'0.'));
  if(!parts)throw new Error('请输入非负金额或百分数，最多保留两位小数。');
  return Number(parts[1])*100+Number((parts[2]||'').padEnd(2,'0'));
}

const materialHeader='日期,账户ID,素材ID,消耗元,优质,首发';

async function readMaterials(file){
  if(!file||!file.size||file.size>4*1024*1024)throw Error('请选择非空的 UTF-8 素材 CSV 文件，最大 4 MiB。');
  const bytes=await file.arrayBuffer();
  let text;
  try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}
  catch{throw Error('编码有误，请另存为 CSV UTF-8。');}
  // The six template fields contain no embedded commas, quotes or newlines.
  const lines=text.trimEnd().split(/\r\n?|\n/);
  const fields=line=>line.split(',').map(s=>s.trim().replace(/^"([^"]*)"$/,'$1').trim());
  if(fields(lines.shift()).join(',')!==materialHeader)throw Error('请使用素材模板的六列标题及顺序。');
  if(!lines.length||lines.length>30000)throw Error('请提供 1 至 30000 行素材明细。');
  return lines.map((line,index)=>{
    const values=fields(line), [day,account_id,material_id,yuan,quality,first]=values;
    const fail=reason=>{throw Error(`CSV 第 ${index+2} 行：${reason}`);};
    if(values.length!==6||values.some(s=>!s||s.includes('"')))fail('须有六个非空字段，字段内不能含引号或逗号。');
    if(!/^\d{4}-\d{2}-\d{2}$/.test(day))fail('日期请用 YYYY-MM-DD。');
    if([account_id,material_id].some(id=>/^[=+@-]|^\d+(?:\.\d+)?[eE][+-]?\d+$|^\d+\.\d+$/.test(id)))
      fail('请从原报表重新以文本格式导入完整 ID，避免科学计数或精度丢失。');
    if(![quality,first].every(tag=>['是','否','YES','NO'].includes(tag)))fail('优质和首发均须明确填“是”或“否”，未认定不能填“否”。');
    let cost_cents;
    try{cost_cents=hundredths(yuan);}catch{fail('消耗须为非负金额，最多两位小数。');}
    return {day,account_id,material_id,cost_cents,quality:['是','YES'].includes(quality),first:['是','YES'].includes(first)};
  });
}

function scopeName(i){
  return i.account_id || (i.account_ids ? '组合 '+i.account_ids.length+' 户' : i.product||'全部产品');
}

function profitSummary(row,{esc,money}){
  const {period:p,reference:r,inputs:i}=row;
  const base=(label,range,start,end)=>`<p><strong>${label} · ${range.days} 天</strong>
    <small>${esc(start)} 至 ${esc(end)}</small><br>
    ${range.missing?'已录消耗':'总消耗'} ${range.missing === range.days * range.accounts?'待报':money(range.spend)} · 日均 ${money(range.average)}
    ${range.missing?`<br>缺少 ${range.missing} 个账户日的消耗记录`:''}</p>`;
  const bases=`<div class="jp-bases">${base('参照期',r,i.ref_start,i.ref_end)}${base('激励期',p,i.start,i.end)}</div>`;
  if(!row.complete&&row.material==null&&row.customer==null)return `<p class="jp-notice">消耗记录不全，暂停核算。请核对缺失日期，无消耗的账户日也需登记 0 元。</p>${bases}`;
  const line=(title,formula,amount,debit=false)=>`<div class="jp-line ${debit?'jp-debit':''}"><span>${title}</span>
    <small>${esc(formula)}</small><b>${debit?'− ':''}${money(amount)}</b></div>`;
  const tags=row.material_summary;
  const formula=tags?
    `（优质 ${money(tags.quality_cents)} ＋ 首发 ${money(tags.first_cents)}）× 2.5%`:
    `(${i.quality_bps/100}% × 2.5% + ${i.first_bps/100}% × 2.5%) × 激励期总消耗 · 返点率 ${row.material_pct}%`;
  if(row.policy_pending&&row.scenarios?.length){
    const [s0,s1]=row.scenarios;
    const diff=s1?s1.total-s0.total:0;
    const scen=(title,s)=>`<p><strong>${title}</strong><br>
      增速返点（折前） ${money(s.growth)}<br>
      折前平台三项 ${money(s.subtotal)} · 按七折试算 ${money(s.total)}<br>
      试算利润 ${money(s.profit)}</p>`;
    return `<p class="jp-notice">参照期总消耗为 0，政策待确认，仅供试算，不入账。</p>${bases}
      <div class="jp-bases">${scen('口径一 · 增速不计',s0)}${s1?scen('口径二 · 增速按 1%',s1):''}</div>
      ${tags?`<p class="jp-note">标签明细 ${esc(tags.rows)} 行 · 消耗 ${money(tags.total_cents)} · 其中双标签消耗 ${money(tags.overlap_cents)}，两项分别计奖。</p>`:''}
      ${line('素材返点（折前）',formula,row.material)}
      ${line('增量返点（折前）',`（激励期日均 − 参照期日均）× ${p.days} 天 × 1.5% · 负增量按零计`,row.increment)}
      ${line('对客返点（不打折）',i.customer_bps==null?'手动填写金额':`激励期总消耗 × ${i.customer_bps/100}%`,row.customer,true)}
      ${s1?line('折后差额','口径二与口径一折后总额差额（增速 1% × 70%）',diff):''}`;
  }
  if(row.policy_pending&&row.known_scenarios?.length){
    const [s0,s1]=row.known_scenarios;
    const scen=(title,s)=>`<p><strong>${title}</strong><br>
      增速返点（折前） ${money(s.growth)}<br>
      七折后小计（未含素材） ${money(s.known_platform_cents)}</p>`;
    return `<p class="jp-notice">参照期总消耗为 0，且缺少当前范围的官方素材明细，暂不计算素材返点、总激励与利润。</p>${bases}
      <div class="jp-bases">${scen('口径一 · 增速不计',s0)}${s1?scen('口径二 · 增速按 1%',s1):''}</div>
      <div class="jp-line"><span>素材返点（折前）</span><small>${esc(row.material_source||'缺少官方素材明细')}</small><b>缺明细</b></div>
      ${line('增量返点（折前）',`（激励期日均 − 参照期日均）× ${p.days} 天 × 1.5% · 负增量按零计`,row.increment)}
      ${row.customer!=null?line('对客返点（不打折）',i.customer_bps==null?'手动填写金额':`激励期总消耗 × ${i.customer_bps/100}%`,row.customer,true):`<div class="jp-line jp-debit"><span>对客返点（不打折）</span><small>${esc(row.customer_source||'缺对客依据')}</small><b>缺依据</b></div>`}`;
  }
  if(row.material==null||row.total==null||row.profit==null){
    const reason=!row.complete?'参照期缺报，下方素材为折前金额，暂不计算合计和利润。':row.unresolved
      ?'存在待复核消耗数据，暂不计算总激励与利润。'
      :row.material==null
      ?'当前范围缺少官方素材明细，暂不计算素材返点、总激励与利润，请核对日期、账户与产品范围或改用手动试算。'
      :'缺少必要核算依据，暂不计算总激励与利润。';
    return `<p class="jp-notice">${esc(reason)}</p>${bases}
      ${row.material!=null?line('素材返点',formula,row.material):`<div class="jp-line"><span>素材返点</span><small>${esc(row.material_source||'缺少官方素材明细')}</small><b>缺明细</b></div>`}
      ${row.growth!=null?line('增速返点','激励期总消耗 × 1% × 增速目标完成率，完成率范围 0% 至 100%',row.growth):'<div class="jp-line"><span>增速返点</span><small>需要完整且已复核的两期消耗</small><b>缺完整消耗</b></div>'}
      ${row.increment!=null?line('增量返点',`（激励期日均 − 参照期日均）× ${p.days} 天 × 1.5% · 负增量按零计`,row.increment):'<div class="jp-line"><span>增量返点</span><small>需要完整且已复核的两期消耗</small><b>缺完整消耗</b></div>'}
      ${row.customer!=null?line('对客返点',i.customer_bps==null?'手动填写金额':`激励期总消耗 × ${i.customer_bps/100}%`,row.customer,true):`<div class="jp-line jp-debit"><span>对客返点</span><small>${esc(row.customer_source||'缺对客依据')}</small><b>缺依据</b></div>`}`;
  }
  const pct=value=>Number(value.toFixed(6))+'%';
  let growth='按比例制 · 参照期日均为零，完成率 0%，实际奖励率 0%，增速不计奖';
  if(!row.growth_rule){
    growth=`历史门槛制 · 门槛 ${i.target_bps/100}% · ${row.met?'达标，奖励 1%':'未达标，不计奖'}`;
  }else if(row.growth_rule==='threshold_v2'){
    growth=`历史达标制 · 门槛 ${pct(i.target_bps/100)} · ${row.growth_pct!=null?`实际增速 ${pct(row.growth_pct)} · `:''}${row.met?'已达标，奖励 1%':'未达标，返 0'}`;
  }else if(row.growth_rule==='proportional_v1'){
    if(row.growth_pct!=null){
      const actual=pct(row.growth_pct),cap=pct(i.target_bps/100);
      const rule=row.met?`按 ${cap} 封顶，返点率 1%`:row.growth_pct<=0?'未增长，不计奖':
        `${actual} ÷ ${cap} × 1% ≈ ${pct(row.growth_rate_pct)}`;
      growth=`原比例制 · 实际增速 ${actual} · ${rule}`;
    }else{
      growth='原比例制 · 参照期日均为零，增速不计奖';
    }
  }else if(row.growth_pct!=null){
    const actual=pct(row.growth_pct),cap=pct(i.target_bps/100);
    const completion=i.target_bps>0?Math.max(0,Math.min(100,row.growth_pct/(i.target_bps/100)*100)):0;
    const compRounded=Number(completion.toFixed(6));
    const compText=!row.met&&compRounded>=100?'不足100%':compRounded+'%';
    const rateRounded=Number(row.growth_rate_pct.toFixed(6));
    const rateText=!row.met&&rateRounded>=1?'不足1%':rateRounded+'%';
    growth=row.met?`按比例制 · 实际增速 ${actual} / 封顶目标 ${cap} · 完成率 100% · 实际奖励率 ${rateText}（1% 封顶拿满）`:
      row.growth_pct<=0?`按比例制 · 实际增速 ${actual} / 封顶目标 ${cap} · 完成率 0% · 实际奖励率 0%（未增长，不计奖）`:
      `按比例制 · 实际增速 ${actual} / 封顶目标 ${cap} · 完成率 ${compText} · 实际奖励率 ${rateText}（按比例 × 1%，1% 封顶）`;
  }else{
    growth=`按比例制 · 参照期日均为零（封顶目标 ${pct(i.target_bps/100)}），完成率 0%，实际奖励率 0%，增速不计奖`;
  }
  const ruleLabel=row.policy_pending?'历史待确认 · 不计入汇总':row.growth_rule==='prorated_v3'?'按比例制':row.growth_rule==='threshold_v2'?'历史达标制（待重算）':row.growth_rule==='proportional_v1'?'原比例制（待重算）':'历史门槛制（待重算）';
  return `<div class="jp-result-head ${row.profit<0?'jp-loss':''}">
    <div>${row.policy_pending?'历史待确认 · 不计入汇总':row.source==='qianchuan_agent'?'试算利润':'实际利润'}${row.profit<0?' · 亏损':''}<small>三项返点 ${money(row.total)} − 对客返点 ${money(row.customer)} · 规则：${ruleLabel}</small></div>
    <strong>${money(row.profit)}</strong></div>${bases}
    ${tags?`<p class="jp-note">标签明细 ${esc(tags.rows)} 行 · 消耗 ${money(tags.total_cents)} · 其中双标签消耗 ${money(tags.overlap_cents)}，两项分别计奖。</p>`:''}
    ${line('素材返点',formula,row.material)}
    ${line('增速返点',growth,row.growth)}
    ${line('增量返点',`（激励期日均 − 参照期日均）× ${p.days} 天 × 1.5% · 负增量按零计`,row.increment)}
    ${line('对客返点',i.customer_bps==null?'手动填写金额':`激励期总消耗 × ${i.customer_bps/100}%`,row.customer,true)}`;
}

export function mountProfit(host,ui,accounts,day){
  const state=ui.tabState||(ui.tabState={});
  const deepSnapshot=ui.params?.get('snapshot');
  let mode=(deepSnapshot!=null&&deepSnapshot!==state.profitSnapshotSeen)||(!state.profitMode&&state.profit?.snapshot!=null)?'manual':(state.profitMode||'auto');
  if(deepSnapshot!=null)state.profitSnapshotSeen=deepSnapshot;
  host.innerHTML=`<section class="panel jp-profit">
    <div class="ap-head">
      <div><h2>巨量激励 · 利润核算</h2><span class="ap-year"${mode==='auto'?'':' hidden'}>2026 年算法</span></div>
      <div class="ap-switch" role="group" aria-label="核算模式">
        <button type="button" data-mode="auto" aria-pressed="${mode==='auto'}">自动核算</button>
        <button type="button" data-mode="manual" aria-pressed="${mode==='manual'}">手动试算</button>
      </div>
    </div>
    <div data-host="auto"${mode==='auto'?'':' hidden'}></div>
    <div data-host="manual"${mode==='manual'?'':' hidden'}></div>
  </section>`;
  const year=host.querySelector('.ap-year');
  const hosts={auto:host.querySelector('[data-host="auto"]'),manual:host.querySelector('[data-host="manual"]')};
  const buttons=[...host.querySelectorAll('.ap-switch [data-mode]')];
  const mounted={auto:false,manual:false};
  const activate=next=>{
    mode=next;
    state.profitMode=mode;
    year.hidden=mode!=='auto';
    for(const btn of buttons)btn.setAttribute('aria-pressed',String(btn.dataset.mode===mode));
    hosts.auto.hidden=mode!=='auto';
    hosts.manual.hidden=mode!=='manual';
    if(!mounted[mode]){
      mounted[mode]=true;
      if(mode==='auto'){
        mountAuto(hosts.auto,ui,accounts,day);
      }else{
        // Seed only the first manual comparison. Never overwrite edits or a historical snapshot.
        const a=state.autoResult || state.autoScope;
        if(a&&!state.profit&&deepSnapshot==null){
          const rate=v=>v==null?'':String(v/100);
          const official=Boolean(ui.agentFeed&&a.official_material);
          state.profit={client:a.client,product:a.product,account_id:a.account_id,
            coverage:a.account_id?'single':'all',ref_start:a.ref_start,ref_end:a.ref_end,start:a.start,end:a.end,
            material_mode:official?'auto_official':'ratio',
            quality_bps:official?'':(ui.demo?rate(a.quality_bps):''),
            first_bps:official?'':(ui.demo?rate(a.first_bps):''),
            target_bps:'15',unit:'bps',charge:rate(a.customer_bps)};
        }
        mountManual(hosts.manual,ui,accounts,day);
      }
    }
  };
  for(const btn of buttons)btn.addEventListener('click',()=>{if(btn.dataset.mode!==mode)activate(btn.dataset.mode);});
  hosts.auto.addEventListener('click',event=>{
    if(!event.target.closest('[data-fill-profit]')||!state.autoResult)return;
    const a=state.autoResult, current=state.profit;
    const official=Boolean(ui.agentFeed&&a.official_material);
    const same=current&&['client','product','account_id','ref_start','ref_end','start','end'].every(k=>current[k]===a[k])
      && !current.snapshot && current.coverage===(a.account_id?'single':'all')
      && (!official||current.material_mode==='auto_official');
    if(!same){
      if(current&&!confirm('要用当前客户、账户和日期开始新试算吗？原手动试算页的未保存输入将清空。')) return;
      state.profit={client:a.client,product:a.product,account_id:a.account_id,coverage:a.account_id?'single':'all',
        ref_start:a.ref_start,ref_end:a.ref_end,start:a.start,end:a.end,
        material_mode:official?'auto_official':'ratio',
        quality_bps:official||a.quality_bps==null?'':String(a.quality_bps/100),
        first_bps:official||a.first_bps==null?'':String(a.first_bps/100),
        target_bps:'15',unit:'bps',charge:a.customer_bps==null?'':String(a.customer_bps/100)};
      mounted.manual=false;
    }
    activate('manual');
    hosts.manual.querySelector('input:enabled:required:invalid')?.focus();
  });
  activate(mode);
}

function mountManual(host,ui,accounts,day){
  const {esc,api,signal,money}=ui;
  const clients=[...new Set(accounts.map(a=>a.client))];
  const canSave=!ui.agentFeed&&['admin','editor','finance'].includes(ui.role);
  const canSource=!ui.agentFeed&&ui.demo===false&&['admin','finance'].includes(ui.role);
  const canAutoOfficial=ui.demo===false&&Boolean(ui.agentFeed);
  const shift=n=>new Date(Date.parse(day+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
  const date=(label,name,n)=>`<label>${label}<input type="date" required name="${name}" value="${shift(n)}"></label>`;
  const percent=(label,name,value='',max=100,min=0)=>`<label>${label} (%)<input type="number" inputmode="decimal" required min="${min}" max="${max}" step="0.01" name="${name}" value="${value}" placeholder="如 10"></label>`;
  const option=(id,text)=>`<option value="${esc(id)}">${esc(text)}</option>`;
  host.innerHTML=`
    <div class="jp-head"><div><small>可调整周期、素材占比和对客费率，或查看历史快照。手动试算不改变自动核算结果。</small></div>
      <label><select aria-label="核算历史" data-history disabled><option>核算历史</option></select></label></div>
    <p data-selected class="jp-selected" role="status" hidden></p>
    <form>
      <div class="jp-periods">
        <div class="jp-pair"><label>客户<select name="client" required>${clients.map(c=>option(c,c)).join('')}</select></label>
          <label>投放产品<select name="product"></select></label></div>
        <div class="jp-pair">${date('参照期开始','ref_start',-13)}${date('参照期结束','ref_end',-7)}</div>
        <div class="jp-pair jp-active">${date('激励期开始','start',-6)}${date('激励期结束','end',0)}</div>
      </div>
      <div class="jp-scope">
        <label>核算范围<select name="coverage" required><option value="all">所选产品全部账户</option><option value="single">单个账户</option><option value="subset">指定账户组合</option><option disabled value="">请重新选择核算范围</option></select></label>
        <label data-single hidden>广告账户<select name="account_id"></select></label>
        <fieldset data-subset hidden><legend>选择合并考核的账户</legend><div data-choices></div></fieldset>
        <p data-scope-note aria-live="polite"></p>
      </div>
      <div class="jp-pair">
        <label>素材返点依据<select name="material_mode"><option value="ratio">手动填写消耗占比</option><option value="tags">导入素材标签明细</option>${canSource?'<option value="official">巨量代理返点任务</option>':''}${canAutoOfficial?'<option value="auto_official">沿用已核对官方明细（补对客费率）</option>':''}</select></label>
        <label data-upload hidden>素材明细 · CSV UTF-8<input type="file" accept=".csv,text/csv"></label>
        <small data-instructions hidden>按日期、账户和素材填全激励期消耗，含两项均为“否”的素材。两列标签按平台认定填“是”或“否”（支持 YES / NO），未认定请先核实，双标签分别计奖。ID 请用文本格式，最多 30000 行。</small>
        <small data-auto-official-note hidden></small>
        <button type="button" class="btn secondary" data-template hidden>下载素材标签模板</button>
      </div>
      <section data-source class="jp-source" hidden></section>
      <div class="jp-rates">
        ${percent('优质素材消耗占比','quality_bps')}${percent('首发素材消耗占比','first_bps')}
        ${percent('日均增速封顶目标','target_bps',15,15,0.01)}
        <div><label for="jp-charge">对客返点</label><div class="jp-charge">
          <select name="unit" aria-label="对客返点单位"><option value="amount">元</option><option value="bps">%</option></select>
          <input id="jp-charge" name="charge" type="number" step="0.01" min="0" required inputmode="decimal" placeholder="请输入金额"></div></div>
      </div>
      <div class="jp-buttons"><small>两类素材各按 2.5% 计奖。增速返点按「实际增速 ÷ 封顶目标」完成率（0% 至 100%）× 1% 计奖，1% 封顶，负增长返 0；零基数（参照期总消耗为 0）提供增速不计与按 1% 两种试算。</small>
        <button class="btn primary" type="submit">计算利润</button></div>
    </form>
    <div data-output aria-live="polite"></div>
    <p data-message role="status" class="jp-notice" hidden></p>
    <div class="jp-buttons" data-save hidden><small>按当前消耗保存核算快照，供后续复核。</small>
      <button type="button" class="btn secondary">保存核算结果</button></div>`;
  const q=sel=>host.querySelector(sel), form=q('form'), f=form.elements;
  const history=q('[data-history]'), save=q('[data-save]'), output=q('[data-output]'), msg=q('[data-message]');
  const selected=q('[data-selected]');
  const note=text=>{msg.textContent=text;msg.hidden=!text;};
  if(!clients.length){form.hidden=true;note('请先在「消耗与余额」登记广告账户。');return;}
  let rev=0,historyRev=0,rows=[],preview;
  const source=canSource?mountRebateSource(q('[data-source]'),ui,()=>f.client.value,invalidate):null;
  const file=q('[data-upload] input');
  q('[data-template]').onclick=()=>{
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob(['\uFEFF',materialHeader,'\r\n'],{type:'text/csv;charset=utf-8'}));
    link.download='素材标签明细.csv';link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  };
  const autoOfficialMode=()=>f.material_mode.value==='auto_official';
  function matchesAutoScope(){
    const a=ui.tabState.autoResult;
    if(!a?.official_material)return false;
    const cov=a.account_id?'single':'all';
    return f.client.value===a.client && f.product.value===a.product && f.coverage.value===cov
      && (cov!=='single'||f.account_id.value===a.account_id)
      && f.ref_start.value===a.ref_start && f.ref_end.value===a.ref_end
      && f.start.value===a.start && f.end.value===a.end;
  }
  function updateAutoOfficialNote(){
    const el=q('[data-auto-official-note]');
    if(!el)return;
    if(!autoOfficialMode()){el.hidden=true;el.textContent='';return;}
    el.hidden=false;
    if(f.coverage.value==='subset'||!f.product.value){
      el.textContent='沿用官方明细仅支持单个投放产品及「全部账户」或「单个账户」，请调整范围或改用手动填写。';
    }else if(matchesAutoScope()){
      el.textContent='按官方素材消耗金额直接计奖。补填费率仅供试算，有效合同优先。';
    }else{
      el.textContent='将按当前范围重新核对官方素材与合同。缺少明细时暂停利润计算。';
    }
  }
  function setMaterialMode(){
    const tagged=f.material_mode.value==='tags';
    const official=f.material_mode.value==='official';
    const autoOfficial=autoOfficialMode();
    source?.show(official);
    file.value='';file.required=tagged;
    for(const el of [q('[data-upload]'),q('[data-instructions]'),q('[data-template]')])el.hidden=!tagged;
    for(const el of [f.quality_bps,f.first_bps]){
      el.disabled=tagged||official||autoOfficial;el.closest('label').hidden=tagged||official||autoOfficial;
      if(el.disabled)el.value='';
    }
    f.target_bps.disabled=autoOfficial;f.target_bps.closest('label').hidden=autoOfficial;
    if(!autoOfficial&&!f.target_bps.value)f.target_bps.value='15';
    const amountOpt=f.unit.querySelector('option[value="amount"]');
    if(amountOpt)amountOpt.disabled=autoOfficial;
    if(autoOfficial&&f.unit.value!=='bps'){f.unit.value='bps';unit();}
    updateAutoOfficialNote();
  }
  const forClient=()=>accounts.filter(a=>a.client===f.client.value);
  const chosen=()=>Array.from(q('[data-choices]').querySelectorAll(':checked'),el=>el.value);
  function fillProducts(preferred){
    const products=[...new Set(forClient().map(a=>a.product))];
    f.product.innerHTML=products.map(p=>option(p,p)).join('')+option('','全部产品');
    f.product.value=preferred??(products.includes('巨量千川')?'巨量千川':products[0]);
    if(f.product.selectedIndex<0){
      const missing=document.createElement('option');
      missing.textContent='原产品不可用，请重新选择';
      missing.value=preferred||'';missing.disabled=true;
      f.product.append(missing);missing.selected=true;
    }
  }
  function fillAccounts(ids=[]){
    const options=forClient().filter(a=>!f.product.value||a.product===f.product.value);
    f.account_id.innerHTML=options.map(a=>option(a.account_id,a.account_id+' · '+a.product)).join('');
    const selected=new Set(ids);
    q('[data-choices]').innerHTML=options.map(a=>
      `<label><input type="checkbox" value="${esc(a.account_id)}" ${selected.has(a.account_id)?'checked':''}>${esc(a.account_id)} · ${esc(a.product)}</label>`).join('');
  }
  const invalidScope=()=>!f.client.value||f.product.selectedOptions[0]?.disabled||!f.coverage.value||(autoOfficialMode()&&(f.coverage.value==='subset'||!f.product.value));
  function scopeMode(){
    const single=f.coverage.value==='single',subset=f.coverage.value==='subset';
    f.account_id.disabled=q('[data-single]').hidden=!single;
    f.account_id.required=single;
    q('[data-subset]').hidden=!subset;
    const warning=!f.product.value&&!single;
    const el=q('[data-scope-note]');
    if(autoOfficialMode()&&(subset||!f.product.value)){
      el.className='jp-notice';
      el.textContent='沿用官方明细试算仅支持单个投放产品，且仅支持「所选产品全部账户」或「单个账户」。请调整范围或切换素材返点依据。';
      return;
    }
    if(invalidScope()){
      el.className='jp-notice';
      el.textContent='核算范围尚未确认，请核对客户、投放产品和账户后再试算。';
      return;
    }
    el.className=warning?'jp-notice':'jp-note';
    el.textContent=(subset?'已选 '+chosen().length+' 户。':'')+(warning?
      '全部产品可能合并千川和其他投放，改变增速与盈亏。请核对合同考核范围。':'按所选账户合并计算增速，分户结果不能直接相加。');
  }
  function restoreScope(i){
    fillProducts(i.product||'');
    fillAccounts(i.account_ids);
    f.coverage.value=i.coverage??(i.account_ids?'subset':i.account_id?'single':'all');
    if(i.account_id)f.account_id.value=i.account_id;
    const explicit=i.account_ids||[];
    if(f.product.selectedOptions[0]?.disabled ||
       (f.coverage.value==='single'&&!f.account_id.value) ||
       (f.coverage.value==='subset'&&chosen().length!==explicit.length))f.coverage.value='';
    scopeMode();
  }
  function unit(){
    const pct=f.unit.value==='bps';
    if(pct)f.charge.max='100';else f.charge.removeAttribute('max');
    f.charge.placeholder=pct?'请输入比例':'请输入金额';
  }
  function invalidate(){
    rev++;preview=null;save.hidden=true;output.replaceChildren();note('');
    selected.hidden=true;
    history.value='';q('[type=submit]').disabled=!!invalidScope();
    updateAutoOfficialNote();
    ui.tabState.profit={...Object.fromEntries(new FormData(form)),account_ids:chosen(),
      client:f.client.value,product:f.product.value,coverage:f.coverage.value};
  }
  async function fetchHistory(snapshot){
    if(ui.agentFeed){history.innerHTML=option('','只读试算，不保存历史');return;}
    const id=++historyRev,at=rev,client=f.client.value;
    const current=()=>id===historyRev&&!signal.aborted&&client===f.client.value&&(!ui.root||ui.root.contains(host));
    const query=new URLSearchParams({client});
    if(snapshot!=null)query.set('snapshot',snapshot);
    history.disabled=true;
    history.innerHTML=option('','正在读取核算历史…');
    try{
      const data=await api('/api/ads/profits?'+query,{signal});
      if(!current())return;
      rows=data.rows.filter(r=>r.inputs.client===client);
      history.innerHTML=option('',rows.length?'核算历史 · 选择已保存结果':'该客户暂无核算历史')+rows.map((r,n)=>
        option(n,`#${r.id}${r.unresolved?' 待复核':r.stale?' 待重算':r.overlap?' 范围重叠':''} · ${r.inputs.start} 至 ${r.inputs.end} · ${scopeName(r.inputs)} · ${money(r.profit)}`)).join('');
      history.disabled=!rows.length;
      if(snapshot!=null&&at===rev){
        const index=rows.findIndex(r=>String(r.id)===snapshot);
        if(index<0){note('未找到该客户的指定快照，请重新选择核算历史。');return;}
        restoreHistory(String(index));
      }
    }catch(error){
      if(!current())return;
      history.innerHTML=option('','核算历史读取失败');
      if(snapshot!=null&&at===rev)note('指定快照读取失败。'+error.message);
    }
  }
  const draft=ui.tabState.profit;
  const requested=draft?draft.client:ui.params?.get('client');
  const snapshot=draft?draft.snapshot:ui.params?.get('snapshot');
  if(requested!=null||snapshot!=null)f.client.value=requested||'';
  if(!f.client.value){
    note('未找到指定客户的广告账户，请核对客户名称后重新选择。');
    f.coverage.value='';scopeMode();
  }else if(snapshot!=null){
    fillProducts();fillAccounts();f.coverage.value='';scopeMode();
  }else if(draft){
    restoreScope(draft);
    for(const name of ['start','end','ref_start','ref_end','quality_bps','first_bps','charge','unit','target_bps'])
      if(draft[name]!=null)f.namedItem(name).value=draft[name];
    if(draft.material_mode&&[...f.material_mode.options].some(o=>o.value===draft.material_mode))
      f.material_mode.value=draft.material_mode;
  }else{fillProducts();fillAccounts();scopeMode();}
  setMaterialMode();unit();scopeMode();
  q('[type=submit]').disabled=!!invalidScope();
  if(f.client.value)fetchHistory(snapshot);
  form.oninput=()=>invalidate();
  form.onchange=({target})=>{
    const switched=[f.client,f.product,f.coverage,f.account_id].includes(target)||target.type==='checkbox';
    if(target===f.client){fillProducts();fetchHistory();}
    if(target===f.client||target===f.product)fillAccounts();
    if(target===f.material_mode||target===f.client)setMaterialMode();
    if(switched||target===f.material_mode)scopeMode();
    if(switched||[f.start,f.end].includes(target))file.value='';
    if(switched){f.first_bps.value=f.quality_bps.value=f.charge.value='';}
    if(target===f.unit){unit();f.charge.value='';}
    invalidate();
  };
  function show(row){
    const warnings=[];
    if(row.unresolved)warnings.push('两期内有 '+row.unresolved+' 个账户日待核对。请先完成千川日耗复核。');
    if(row.stale&&!row.unresolved&&!row.policy_pending)warnings.push(row.growth_rule!=='prorated_v3'?'原规则快照待重算（已保留原金额，避免与现行按比例制混算），请点击「计算利润」重新试算。':'历史快照待重算。账本或账户范围已变化，或旧记录缺少核算依据，请勿据此结算。');
    if(row.overlap)warnings.push('与其他快照的激励期和账户有重叠，不能累加。');
    if(row.policy_pending&&!row.scenarios?.length&&!row.known_scenarios?.length)warnings.push('历史待确认记录，保留历史数值，不计入汇总。');
    if(row.scope_notice)warnings.push(row.scope_notice);
    if(Array.isArray(row.issues))for(const issue of row.issues)if(issue&&!warnings.includes(issue))warnings.push(issue);
    const accounts=row.source_hash?row.scope_ids||[]:row.inputs.account_ids||(row.inputs.account_id?[row.inputs.account_id]:[]);
    output.innerHTML=(warnings.length?'<p class="jp-notice">'+esc(warnings.join(' '))+'</p>':'')+
      (accounts.length?'<details class="jp-note"><summary>核算范围 · '+esc(row.inputs.product||'全部产品')+' · '+accounts.length+' 户</summary>'+esc(accounts.join('、'))+'</details>':'')+
      profitSummary(row,ui);
    if(row.algorithm==='auto_2026'){
      const stamp=document.createElement('p');
      stamp.className='jp-note';
      stamp.textContent=`官方口径试算（仅试算不保存）· 素材依据：${row.material_source||'未提供'} · 对客依据：${row.customer_source||'未提供'}`;
      output.prepend(stamp);
    }
    if(row.id){
      const status=row.policy_pending?'历史待确认（不计入汇总）':row.unresolved?'待复核':row.stale?'待重算':row.overlap?'范围重叠':'已保存';
      selected.textContent=`快照 #${row.id} · ${row.inputs.client} · ${row.inputs.start} 至 ${row.inputs.end} · ${status} · 原返点利润 ${money(row.profit)}`;
      selected.hidden=false;
      selected.className=warnings.length?'jp-notice':'jp-selected';
      const stamp=document.createElement('p');
      stamp.className='jp-note';
      stamp.textContent=`已保存快照 #${row.id} · ${row.actor} · ${row.created_at} 北京时间。`+
        (row.material_summary?'重算前请重新选择素材明细来源。':'点击「计算利润」可按现行按比例制规则和最新消耗重算。');
      output.prepend(stamp);
      if(row.material_summary&&(canSource||ui.demo)){
        const review=document.createElement('details');
        const title=document.createElement('summary');
        title.textContent='复核导入标签 · '+row.material_summary.rows+' 条';
        review.append(title);
        const pane=document.createElement('div');
        review.append(pane);output.append(review);
        review.ontoggle=async()=>{
          if(!review.open||pane.childNodes.length)return;
          pane.textContent='正在加载…';
          try{
            const query=new URLSearchParams({client:row.inputs.client,material_version:row.version});
            const {rows}=await api('/api/ads/profits?'+query,{signal});
            let page=0;
            const render=()=>{
              pane.replaceChildren();
              const table=document.createElement('table');
              const add=values=>{
                const tr=table.insertRow();
                for(const value of values)tr.insertCell().textContent=value;
              };
              add(['日期','账户','素材 ID','消耗','优质','首发']);
              for(const r of rows.slice(page*50,page*50+50))
                add([r.day,r.account_id,r.material_id,money(r.cost_cents),r.quality?'是':'否',r.first?'是':'否']);
              pane.className='table-wrap';pane.append(table);
              for(const delta of [-1,1]){
                const button=document.createElement('button');
                button.type='button';button.textContent=delta<0?'上一页':'下一页';
                button.disabled=page+delta<0||(page+delta)*50>=rows.length;
                button.onclick=()=>{page+=delta;render();};pane.append(button);
              }
            };
            render();
          }catch(error){pane.replaceChildren();if(!signal.aborted&&output.contains(review))note(error.message);}
        };
      }
    }
    if(canSource&&row.material_summary&&(row.id||row.rebate_source)){
      const proof=document.createElement('details');
      proof.className='jp-note';proof.hidden=true;
      output.prepend(proof);
      showRebateProof(proof,row,ui);
    }
  }
  function restoreHistory(index){
    if(index===''){invalidate();return;}
    const row=rows[index],i=row.inputs;
    restoreScope(i);
    // An all-account estimate can silently grow when a new account is backdated.
    if(f.coverage.value==='all'){
      // Older snapshots have no original list. The server may only know today's IDs.
      const ids=new Set(row.source_hash?row.scope_ids:[]);
      const live=forClient().filter(a=>(!i.product||a.product===i.product)&&(!a.start_date||a.start_date<=i.end));
      if(!ids.size||live.length!==ids.size||live.some(a=>!ids.has(a.account_id))){
        f.coverage.value='';scopeMode();
      }
    }
    for(const name of ['start','end','ref_start','ref_end'])f.namedItem(name).value=i[name]||'';
    f.material_mode.value=row.material_summary?'tags':'ratio';
    setMaterialMode();
    if(!row.material_summary)for(const name of ['quality_bps','first_bps'])f.namedItem(name).value=i[name]/100;
    f.target_bps.value=i.target_bps/100;
    f.unit.value=i.customer_bps==null?'amount':'bps';unit();
    f.charge.value=(i.customer_bps??i.customer_amount)/100;
    invalidate();history.value=index;show(row);
    ui.tabState.profit.snapshot=String(row.id);
    if(invalidScope())note('原核算范围已变化或无法确认，当前只展示历史结果。请重新选择投放产品与账户范围。');
  }
  history.onchange=()=>restoreHistory(history.value);
  async function request(saving){
    if(invalidScope()){note('请先确认客户、投放产品与核算范围。');return;}
    const previous=preview;
    if(saving&&!previous)return;
    invalidate();
    const id=rev;
    const submit=q('[type=submit]');
    try{
      if(f.ref_start.value>f.ref_end.value||f.start.value>f.end.value||f.ref_end.value>=f.start.value)
        throw new Error('请按时间先后选择参照期和激励期，两个区间不能重叠。');
      if(saving&&(autoOfficialMode()||previous.algorithm==='auto_2026'||previous.version==null))
        throw new Error('沿用官方明细的补充试算结果不可保存。');
      const body=Object.fromEntries(new FormData(form));
      if(body.material_mode==='auto_official'){
        if(!body.product||body.coverage==='subset')
          throw Error('沿用官方明细试算仅支持单个投放产品及「全部账户」或「单个账户」。');
        if(body.unit!=='bps')
          throw Error('沿用官方明细试算仅支持填写对客返点比例 (%)。');
        const supplement_customer_bps=hundredths(body.charge);
        if(supplement_customer_bps>10000)
          throw Error('对客返点比例须在 0% 至 100% 之间。');
        Object.keys(body).forEach(k=>delete body[k]);
        Object.assign(body,{
          algorithm:'auto_2026',
          client:f.client.value,
          product:f.product.value,
          account_id:f.coverage.value==='single'?f.account_id.value:'',
          ref_start:f.ref_start.value,
          ref_end:f.ref_end.value,
          start:f.start.value,
          end:f.end.value,
          supplement_customer_bps,
        });
        submit.disabled=true;
      }else{
        if(body.coverage==='subset'){
          body.account_ids=chosen();
          if(!body.account_ids.length)throw Error('请勾选需要合并核算的账户。');
        }
        delete body.coverage;
        submit.disabled=true;
        if(body.material_mode==='official'){
          body.rebate_batch=source.batch();
        }else if(body.material_mode==='tags'){
          body.material_rows=await readMaterials(file.files[0]);
          if(id!==rev||signal.aborted)return;
        }else{
          for(const name of ['quality_bps','first_bps'])body[name]=hundredths(body[name]);
        }
        delete body.material_mode;
        body.target_bps=hundredths(body.target_bps);
        body['customer_'+body.unit]=hundredths(body.charge);
        delete body.unit;delete body.charge;
        if(saving)body.version=previous.version;
      }
      note(saving?'正在保存…':'正在计算…');
      const row=await api('/api/ads/'+(saving?'profits':'profit-preview'),{method:'POST',body,signal});
      if(id!==rev||signal.aborted)return;
      note('');show(row);
      if(saving)fetchHistory();
      else if(canSave&&row.complete&&!row.unresolved&&!row.policy_pending&&row.algorithm!=='auto_2026'&&row.version!=null){preview=row;save.hidden=false;}
    }catch(error){if(id===rev&&!signal.aborted)note(error.message);}
    finally{if(id===rev)submit.disabled=!!invalidScope();}
  }
  form.onsubmit=event=>{event.preventDefault();request(false);};
  save.querySelector('button').onclick=()=>request(true);
}
