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

function profitSummary(row,{esc,money}){
  const {period:p,reference:r,inputs:i}=row;
  const base=(label,range,start,end)=>`<p><strong>${label} · ${range.days} 天</strong>
    <small>${esc(start)} 至 ${esc(end)}</small><br>
    ${range.missing?'已录消耗':'总消耗'} ${money(range.spend)} · 日均 ${money(range.average)}
    ${range.missing?`<br>缺少 ${range.missing} 个账户日的消耗记录`:''}</p>`;
  const bases=`<div class="jp-bases">${base('参照期',r,i.ref_start,i.ref_end)}${base('激励期',p,i.start,i.end)}</div>`;
  if(!row.complete)return `<p class="jp-notice">消耗记录不全，暂停核算。请核对缺失日期，无消耗的账户日也需登记 0 元。</p>${bases}`;
  const line=(title,formula,amount,debit=false)=>`<div class="jp-line ${debit?'jp-debit':''}"><span>${title}</span>
    <small>${esc(formula)}</small><b>${debit?'− ':''}${money(amount)}</b></div>`;
  const pct=value=>Number(value.toFixed(6))+'%';
  let growth='参照期日均为零，增速不计奖';
  if(!row.growth_rule){
    growth=`历史门槛制 · 门槛 ${i.target_bps/100}% · ${row.met?'达标，奖励 1%':'未达标，不计奖'}`;
  }else if(row.growth_pct!=null){
    const actual=pct(row.growth_pct),cap=pct(i.target_bps/100);
    const rule=row.met?`按 ${cap} 封顶，返点率 1%`:row.growth_pct<=0?'未增长，不计奖':
      `${actual} ÷ ${cap} × 1% ≈ ${pct(row.growth_rate_pct)}`;
    growth=`实际增速 ${actual} · ${rule}`;
  }
  const tags=row.material_summary;
  const formula=tags?
    `（优质 ${money(tags.quality_cents)} ＋ 首发 ${money(tags.first_cents)}）× 2.5%`:
    `(${i.quality_bps/100}% × 2.5% + ${i.first_bps/100}% × 2.5%) × 激励期总消耗 · 返点率 ${row.material_pct}%`;
  return `<div class="jp-result-head ${row.profit<0?'jp-loss':''}">
    <div>实际利润${row.profit<0?' · 亏损':''}<small>三项返点 ${money(row.total)} − 对客返点 ${money(row.customer)}</small></div>
    <strong>${money(row.profit)}</strong></div>${bases}
    ${tags?`<p class="jp-note">标签明细 ${esc(tags.rows)} 行 · 消耗 ${money(tags.total_cents)} · 其中双标签消耗 ${money(tags.overlap_cents)}，两项分别计奖。</p>`:''}
    ${line('素材返点',formula,row.material)}
    ${line('增速返点',growth,row.growth)}
    ${line('增量返点',`（激励期日均 − 参照期日均）× ${p.days} 天 × 1.5% · 负增量按零计`,row.increment)}
    ${line('对客返点',i.customer_bps==null?'手动填写金额':`激励期总消耗 × ${i.customer_bps/100}%`,row.customer,true)}`;
}

export function mountProfit(host,ui,accounts,day){
  const {esc,api,signal,money}=ui;
  const clients=[...new Set(accounts.map(a=>a.client))];
  const canSave=['admin','editor','finance'].includes(ui.role);
  const shift=n=>new Date(Date.parse(day+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
  const date=(label,name,n)=>`<label>${label}<input type="date" required name="${name}" value="${shift(n)}"></label>`;
  const percent=(label,name,value='',max=100,min=0)=>`<label>${label} (%)<input type="number" inputmode="decimal" required min="${min}" max="${max}" step="0.01" name="${name}" value="${value}" placeholder="如 10"></label>`;
  const option=(id,text)=>`<option value="${esc(id)}">${esc(text)}</option>`;
  host.innerHTML=`<section class="panel jp-profit">
    <div class="jp-head"><div><h2>巨量激励 · 利润核算</h2><small>自选起止日，含首尾两天。按全部消耗独立试算，不写入政策台账。</small></div>
      <label><select aria-label="核算历史" data-history disabled><option>核算历史</option></select></label></div>
    <form>
      <div class="jp-periods">
        <div class="jp-pair"><label>客户<select name="client" required>${clients.map(c=>option(c,c)).join('')}</select></label>
          <label>广告账户<select name="account_id"></select></label></div>
        <div class="jp-pair">${date('参照期开始','ref_start',-13)}${date('参照期结束','ref_end',-7)}</div>
        <div class="jp-pair jp-active">${date('激励期开始','start',-6)}${date('激励期结束','end',0)}</div>
      </div>
      <div class="jp-pair">
        <label>素材返点依据<select name="material_mode"><option value="ratio">手动填写消耗占比</option><option value="tags">导入素材标签明细</option></select></label>
        <label data-upload hidden>素材明细 · CSV UTF-8<input type="file" accept=".csv,text/csv"></label>
        <small data-instructions hidden>按日期、账户和素材填全激励期消耗，含两项均为“否”的素材。两列标签按平台认定填“是”或“否”（支持 YES / NO），未认定请先核实，双标签分别计奖。ID 请用文本格式，最多 30000 行。</small>
        <button type="button" class="btn secondary" data-template hidden>下载素材标签模板</button>
      </div>
      <div class="jp-rates">
        ${percent('优质素材消耗占比','quality_bps')}${percent('首发素材消耗占比','first_bps')}
        ${percent('日均增速封顶值','target_bps',15,15,0.01)}
        <div><label for="jp-charge">对客返点</label><div class="jp-charge">
          <select name="unit" aria-label="对客返点单位"><option value="amount">元</option><option value="bps">%</option></select>
          <input id="jp-charge" name="charge" type="number" step="0.01" min="0" required inputmode="decimal" placeholder="请输入金额"></div></div>
      </div>
      <div class="jp-buttons"><small>两类素材各按 2.5% 计奖。正增速按完成比例计奖，最高返激励期总消耗的 1%。</small>
        <button class="btn primary" type="submit">计算利润</button></div>
    </form>
    <div data-output aria-live="polite"></div>
    <p data-message role="status" class="jp-notice" hidden></p>
    <div class="jp-buttons" data-save hidden><small>按当前消耗保存核算快照，供后续复核。</small>
      <button type="button" class="btn secondary">保存核算结果</button></div>
  </section>`;
  const q=sel=>host.querySelector(sel), form=q('form'), f=form.elements;
  const history=q('[data-history]'), save=q('[data-save]'), output=q('[data-output]'), msg=q('[data-message]');
  const note=text=>{msg.textContent=text;msg.hidden=!text;};
  if(!clients.length){form.hidden=true;note('请先在「消耗与余额」登记广告账户。');return;}
  let rev=0,historyRev=0,rows=[],preview;
  const file=q('[data-upload] input');
  q('[data-template]').onclick=()=>{
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob(['\uFEFF',materialHeader,'\r\n'],{type:'text/csv;charset=utf-8'}));
    link.download='素材标签明细.csv';link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  };
  function setMaterialMode(){
    const tagged=f.material_mode.value==='tags';
    file.value='';file.required=tagged;
    for(const el of [q('[data-upload]'),q('[data-instructions]'),q('[data-template]')])el.hidden=!tagged;
    for(const el of [f.quality_bps,f.first_bps]){
      el.disabled=tagged;el.closest('label').hidden=tagged;
      if(tagged)el.value='';
    }
  }
  function fillAccounts(){
    f.account_id.innerHTML=option('','全部账户')+accounts.filter(a=>a.client===f.client.value)
      .map(a=>option(a.account_id,a.account_id+' · '+a.product)).join('');
  }
  function unit(){
    const pct=f.unit.value==='bps';
    if(pct)f.charge.max='100';else f.charge.removeAttribute('max');
    f.charge.placeholder=pct?'请输入比例':'请输入金额';
  }
  function invalidate(){
    rev++;preview=null;save.hidden=true;output.replaceChildren();note('');
    history.value='';q('[type=submit]').disabled=false;
    ui.tabState.profit=Object.fromEntries(new FormData(form));
  }
  async function fetchHistory(){
    const id=++historyRev;
    history.disabled=true;
    history.innerHTML=option('','正在读取核算历史…');
    try{
      const data=await api('/api/ads/profits?'+new URLSearchParams({client:f.client.value}),{signal});
      if(id!==historyRev||signal.aborted)return;
      rows=data.rows;
      history.innerHTML=option('',rows.length?'核算历史 · 选择已保存结果':'该客户暂无核算历史')+rows.map((r,n)=>
        option(n,`#${r.id} · ${r.inputs.start} 至 ${r.inputs.end} · ${r.inputs.account_id||'全部账户'} · ${money(r.profit)}`)).join('');
      history.disabled=!rows.length;
    }catch(error){if(id===historyRev)history.innerHTML=option('','核算历史读取失败');}
  }
  const draft=ui.tabState.profit;
  if(draft&&clients.includes(draft.client))f.client.value=draft.client;
  fillAccounts();
  if(draft&&draft.client===f.client.value&&Array.from(f.account_id.options).some(o=>o.value===draft.account_id)){
    for(const [name,value] of Object.entries(draft))f.namedItem(name).value=value;
  }
  setMaterialMode();unit();fetchHistory();
  form.oninput=()=>invalidate();
  form.onchange=({target})=>{
    if(target===f.client){fillAccounts();fetchHistory();}
    if(target===f.material_mode)setMaterialMode();
    if([f.client,f.account_id,f.start,f.end].includes(target))file.value='';
    if(target===f.client||target===f.account_id){f.first_bps.value=f.quality_bps.value=f.charge.value='';}
    if(target===f.unit){unit();f.charge.value='';}
    invalidate();
  };
  function show(row){
    output.innerHTML=profitSummary(row,ui);
    if(row.id){
      const stamp=document.createElement('p');
      stamp.className='jp-note';
      stamp.textContent=`已保存快照 #${row.id} · ${row.actor} · ${row.created_at} 北京时间。`+
        (row.material_summary?'重算前请重新选择素材明细文件。':'点击「计算利润」可按现行比例规则和最新消耗重算。');
      output.prepend(stamp);
      if(row.material_summary){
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
          }catch(error){pane.replaceChildren();if(!signal.aborted)note(error.message);}
        };
      }
    }
  }
  history.onchange=()=>{
    const index=history.value;
    if(index===''){invalidate();return;}
    const row=rows[index],i=row.inputs;
    for(const name of ['account_id','start','end','ref_start','ref_end'])f.namedItem(name).value=i[name]||'';
    f.material_mode.value=row.material_summary?'tags':'ratio';
    setMaterialMode();
    if(!row.material_summary)for(const name of ['quality_bps','first_bps'])f.namedItem(name).value=i[name]/100;
    f.target_bps.value=i.target_bps/100;
    f.unit.value=i.customer_bps==null?'amount':'bps';unit();
    f.charge.value=(i.customer_bps??i.customer_amount)/100;
    invalidate();history.value=index;show(row);
  };
  async function request(saving){
    const previous=preview;
    if(saving&&!previous)return;
    invalidate();
    const id=rev;
    const submit=q('[type=submit]');
    try{
      if(f.ref_start.value>f.ref_end.value||f.start.value>f.end.value||f.ref_end.value>=f.start.value)
        throw new Error('请按时间先后选择参照期和激励期，两个区间不能重叠。');
      const body=Object.fromEntries(new FormData(form));
      submit.disabled=true;
      if(body.material_mode==='tags'){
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
      note(saving?'正在保存…':'正在计算…');
      const row=await api('/api/ads/'+(saving?'profits':'profit-preview'),{method:'POST',body,signal});
      if(id!==rev||signal.aborted)return;
      note('');show(row);
      if(saving)fetchHistory();
      else if(canSave&&row.complete){preview=row;save.hidden=false;}
    }catch(error){if(id===rev&&!signal.aborted)note(error.message);}
    finally{if(id===rev)submit.disabled=false;}
  }
  form.onsubmit=event=>{event.preventDefault();request(false);};
  save.querySelector('button').onclick=()=>request(true);
}
