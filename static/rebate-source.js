// Only submit an existing Ocean Engine task ID. Credentials and downloads stay on the worker.
const endpoint='/api/rebate-source';
const states={queued:'排队中',running:'下载中',failed:'失败',ready:'已解析'};
const idLabel=row=>'批次 #'+row.id+' · '+row.task_id+' · '+row.reference;

export function mountRebateSource(root,ui,client,invalidate){
  const {api,signal,role,esc,money}=ui;
  root.innerHTML=`<div class="jp-source-head">
    <label>返点任务批次<select data-batch aria-label="返点任务批次"></select></label>
    <button type="button" class="btn secondary" data-refresh>刷新批次</button>
    </div>
    <p class="jp-note">仅列当前客户最近 50 次采集。解析通过后，点击「计算利润」按所选日期、账户逐日核对账本。首次使用须用真实任务文件复核字段和标签。</p>
    <p class="jp-note" data-summary></p><p role="status" data-state></p>
    <div data-jobs></div>
    ${role==='admin'?`<details data-add><summary>读取巨量代理返点任务</summary>
      <div class="jp-pair">
        <label>任务 ID<input data-task type="text" maxlength="160" autocomplete="off" placeholder="已产出的任务编号"></label>
        <label>核对依据<input data-reference type="text" maxlength="160" autocomplete="off" placeholder="如政策版本或结算单号"></label>
      </div>
      <label class="jp-verify"><input data-verified type="checkbox">已核实为正式返点明细，优质和首发按结算口径认定，未使用前测或画风标签。</label>
      <button type="button" class="btn secondary" data-fetch>提交只读下载</button>
      <p class="jp-note">系统只保留所选客户匹配的明细。此处请勿填写任何密钥或下载链接。</p>
    </details>`:''}`;
  const q=s=>root.querySelector(s),select=q('[data-batch]'),state=q('[data-state]'),fetch=q('[data-fetch]');
  let seq=0,timer,currentClient,rows=[];
  const active=id=>id===seq&&!signal.aborted&&!root.hidden&&client()===currentClient&&(!ui.root||ui.root.contains(root));
  const note=(message,warn=false)=>{state.textContent=message;state.className=warn?'jp-notice':'jp-note';};
  function summary(){
    const item=rows.find(r=>String(r.id)===select.value);
    const s=item?.summary;
    q('[data-summary]').textContent=s?
      `${s.start} 至 ${s.end} · ${s.accounts} 户 · ${s.rows} 条 · 消耗 ${money(s.total_cents)} · 优质 ${money(s.quality_cents)} · 首发 ${money(s.first_cents)} · 双标签 ${money(s.overlap_cents)} · 全文件去重 ${s.duplicates} 条 · 未匹配当前客户 ${s.excluded} 条。核对依据为${item.reference}。`:'';
  }
  async function refresh(attempts=8){
    clearTimeout(timer);
    const id=++seq;
    if(fetch)fetch.disabled=true;
    note('正在读取批次…');
    try{
      const result=await api(endpoint+'?'+new URLSearchParams({client:currentClient}),{signal});
      if(!active(id))return;
      const previous=select.value;
      rows=result.rows;
      select.innerHTML='<option value="">请选择已解析的任务</option>'+rows.filter(r=>r.state==='ready').map(r=>
        '<option value="'+esc(r.id)+'">'+esc(idLabel(r))+'</option>').join('');
      if(previous&&rows.some(r=>r.state==='ready'&&String(r.id)===previous))select.value=previous;
      if(previous!==select.value)invalidate();
      summary();
      const open=rows.filter(r=>['queued','running'].includes(r.state));
      const recent=rows.filter(r=>r.state!=='ready').slice(0,5);
      q('[data-jobs]').innerHTML=recent.map(r=>'<p class="jp-note">'+esc(idLabel(r)+' · '+states[r.state]+(r.error?' · '+r.error:''))+'</p>').join('');
      if(fetch)fetch.disabled=!result.configured;
      if(!result.configured)note(result.message+'。自动下载尚未启用。',true);
      else if(open.length)note(attempts?'后台正在处理，稍后自动更新。':'任务仍在处理中，请稍后刷新批次。');
      else if(!rows.some(r=>r.state==='ready'))note('尚无已解析的任务，请由管理员提交下载。');
      else note('');
      if(open.length&&attempts)timer=setTimeout(()=>{if(active(id))refresh(attempts-1);},3000);
    }catch(error){if(active(id))note(error.message,true);}
  }
  function show(enabled){
    ++seq;clearTimeout(timer);
    root.hidden=!enabled;
    if(!enabled)return;
    currentClient=client();
    rows=[];select.replaceChildren();summary();
    q('[data-jobs]').replaceChildren();
    q('[data-refresh]').disabled=false;
    if(fetch){
      q('[data-task]').value=q('[data-reference]').value='';
      q('[data-verified]').checked=false;fetch.disabled=true;
    }
    if(currentClient)refresh();else note('请先选择客户。');
  }
  q('[data-refresh]').onclick=()=>refresh();
  if(fetch)fetch.onclick=async()=>{
    const task_id=q('[data-task]').value.trim(),reference=q('[data-reference]').value.trim();
    if(!/^[\w-]{1,160}$/.test(task_id)||!reference||!q('[data-verified]').checked){
      note('请填写有效的任务编号、核对依据，并确认任务来源。',true);return;
    }
    const id=++seq;
    clearTimeout(timer);
    fetch.disabled=q('[data-refresh]').disabled=true;
    note('正在提交只读下载任务…');
    try{
      await api(endpoint,{method:'POST',body:{client:currentClient,task_id,reference,confirmed:true},signal});
      if(!active(id))return;
      q('[data-verified]').checked=false;
      q('[data-refresh]').disabled=false;
      await refresh();
    }catch(error){
      if(active(id)){
        note(error.message+'。请先刷新批次核实提交结果。',true);
        q('[data-refresh]').disabled=false;
      }
    }
  };
  // These controls are outside the contract inputs. Only choosing a batch changes the quote.
  root.oninput=event=>event.stopPropagation();
  root.onchange=event=>{
    event.stopPropagation();
    if(event.target===select){summary();invalidate();}
  };
  root.onkeydown=event=>{if(event.key==='Enter'&&event.target.matches('input'))event.preventDefault();};
  signal.addEventListener('abort',()=>clearTimeout(timer),{once:true});
  return {show,batch(){
    if(root.hidden||currentClient!==client()||!select.value)throw Error('请选择该客户已解析的正式返点任务批次。');
    return Number(select.value);
  }};
}

export async function showRebateProof(pane,row,ui){
  try{
    let rows;
    if(row.rebate_source)rows=[row.rebate_source];
    else {
      const query=new URLSearchParams({client:row.inputs.client,version:row.version});
      rows=(await ui.api(endpoint+'?'+query,{signal:ui.signal})).rows;
    }
    if(!rows.length||ui.signal.aborted)return;
    const title=document.createElement('summary');
    title.textContent='关联返点任务 · '+rows.length+' 份';
    pane.append(title);
    for(const item of rows){
      const p=document.createElement('p');
      p.textContent=idLabel(item)+' · 文件 SHA-256 '+item.file_hash+' · 客户明细 SHA-256 '+item.digest;
      pane.append(p);
    }
    pane.hidden=false;
  }catch(error){
    if(!ui.signal.aborted){pane.textContent='返点任务依据读取失败，请重新打开历史记录。';pane.hidden=false;}
  }
}
