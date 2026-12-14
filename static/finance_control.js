function preflightView({preflight:p,pending},esc,money){
  const table=(headers,rows)=>'<div class="table-wrap"><table><thead><tr>'+
    headers.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+
    rows.map(cells=>'<tr>'+cells.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  const reviews=rows=>table(['业务日期','客户','千川账户','待核金额','账本金额','明细'],rows.map(r=>[
    esc(r.day),esc(r.customer),esc(r.advertiser_id),esc(money(r.effective_cents)),
    r.ledger_cents==null?'未入账':esc(money(r.ledger_cents)),
    '<a href="#reconcile?day='+encodeURIComponent(r.day)+'&amp;account='+encodeURIComponent(r.advertiser_id)+'">查看对账</a>']));
  const parts=[p.account_count?
    '<p>'+esc(p.start)+' 至 '+esc(p.through)+' · '+p.account_count+' 个广告账户。各账户从启用日与本期首日中较晚的一天起算，零消耗算已报。</p>':
    '<p class="muted">截至 '+esc(p.through)+' 未找到启用的广告账户，请核对账户映射。</p>'];
  if(pending.length)parts.push('<p><span class="badge danger">暂不能关账</span> 还有 '+pending.length+' 笔待审批单据。</p>');
  if(p.pending_review.length)parts.push('<p><span class="badge danger">暂不能关账</span> 本期有 '+p.pending_review.length+' 条千川日耗待复核。</p>',reviews(p.pending_review));
  else parts.push('<p>本期已同步的千川记录中没有待复核项。</p>');
  if(p.missing_days){
    parts.push('<p><span class="badge warn">账本缺报</span> '+p.missing_accounts.length+' 个账户合计缺报 '+p.missing_days+' 个账户日。关账后无法补录，请先核对来源。</p>',
      table(['客户','广告账户','产品','起算日','缺报天数','最早缺报日'],p.missing_accounts.map(r=>[
        esc(r.client),esc(r.account_id),esc(r.product),esc(r.start),r.missing_days,esc(r.first_missing)])));
  }else if(p.account_count)parts.push('<p>已登记的账户逐日都有账本记录，金额仍需与平台账单核对。</p>');
  if(p.closed_review.length)parts.push('<p><span class="badge warn">已关账期间</span> 历史迟到或未核差异 '+p.closed_review.length+' 条，请另行核查。历史账本保持锁定，不阻止本期关账。</p>',reviews(p.closed_review));
  return parts.join('');
}

// Render on the existing staff/integrations tab, sharing session, CSRF and refresh.
export async function renderFinanceControl({root,api,esc,money,role,toast,refresh,signal}) {
  const endpoint='/api/finance-control';
  const state=await api(endpoint,{signal});
  if(signal?.aborted)return;
  const panel=document.createElement('section');
  panel.className='panel stack';
  const admin=role==='admin';
  const reason='<label>原因<input name="reason" required maxlength="200"></label>';
  const beijing=stamp=>esc(new Date(stamp.replace(' ','T')+'Z').toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}));
  function details(row,open){
    return '<details data-id="'+row.id+'"><summary>#'+row.id+' · '+esc(row.path)+' · '+esc(row.maker)+' · '+beijing(row.created)+
      (open?'':' · '+(row.state==='approved'?'已批准':'已驳回')+' · '+esc(row.checker))+'</summary>'+
      (open?'':'<p>'+beijing(row.checked)+' · '+esc(row.reason)+'</p>')+
      '<pre style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:22rem;overflow:auto">读取中…</pre>'+
      (open?'<form hidden>'+reason+' <button class="btn primary" value="approve">复核通过并入账</button> <button class="btn" value="reject">驳回</button></form>':'')+'</details>';
  }
  panel.innerHTML='<h2>财务审批与关账</h2><p>双人审批'+(state.dual?'已启用':'未启用')+' · 关账截止日 '+esc(state.closed_through||'尚未关账')+'</p>'+
    (admin&&!state.dual?'<form>'+reason+' <button class="btn" value="enable">启用双人审批</button></form><p>启用后机器直传和目录导入不能直接入账收付款、退款，须由人员通过网页送审。启用后不可直接关闭。</p>':'')+
    '<h3>待复核（'+state.pending.length+'）</h3><p class="muted">展开查看原始单据，金额单位为分。请由另一位财务或管理员复核。</p>'+
    state.pending.map(row=>details(row,true)).join('')+
    '<h3>关账前广告检查</h3><form data-close class="stack"><div class="actions"><label>已结束月份的最后一天<input name="through" type="date" required></label>'+
    '<button class="btn" type="button" data-check>重新检查</button></div>'+
    '<div class="stack" data-result aria-live="polite">选择截止日，查看广告账本缺报和千川待复核记录。</div>'+
    (admin?'<div class="actions">'+reason+' <button class="btn" value="close" disabled>关账</button></div><p>关账覆盖截止日及以前的业务日期，不能回退。请先确认来源数据已齐全、对账完成。</p>':'')+'</form>'+
    '<h3>最近 50 条复核记录</h3>'+state.history.map(row=>details(row,false)).join('');
  root.querySelector('.stack').prepend(panel);
  const closeForm=panel.querySelector('[data-close]'),date=closeForm.elements.through;
  const output=closeForm.querySelector('[data-result]'),close=closeForm.querySelector('[value=close]');
  const recheck=closeForm.querySelector('[data-check]');
  let serial=0,checked=null;
  function resetCheck(){
    ++serial;
    checked=null;
    if(close)close.disabled=true;
    output.textContent='请选择已结束月份的最后一天。';
  }
  async function inspect(){
    resetCheck();
    if(!date.reportValidity())return;
    const version=serial,through=date.value;
    output.textContent='正在检查广告账本…';
    try{
      const data=await api(endpoint+'?through='+encodeURIComponent(through),{signal});
      if(version!==serial||signal?.aborted||date.value!==through)return;
      output.innerHTML=preflightView(data,esc,money);
      checked=data.preflight;
      if(close&&!checked.preflight_hash)throw Error('关账检查版本已更新，请刷新页面后重试。');
      if(close)close.disabled=!!(data.pending.length||checked.pending_review.length);
    }catch(err){if(version===serial&&!signal?.aborted)output.textContent=err.message;}
  }
  date.oninput=resetCheck;
  date.onchange=inspect;
  recheck.onclick=inspect;
  for(const node of panel.querySelectorAll('details'))node.ontoggle=async()=>{
    if(!node.open||node.dataset.loaded)return;
    const pre=node.querySelector('pre');
    try{
      const {payload}=await api(endpoint+'?id='+node.dataset.id);
      pre.textContent=JSON.stringify(payload,null,2);
      const form=node.querySelector('form');
      if(form)form.hidden=false;
      node.dataset.loaded='1';
    }catch(err){pre.textContent=err.message;}
  };
  for(const form of panel.querySelectorAll('form'))form.onsubmit=async event=>{
    event.preventDefault();
    const target=event.submitter;
    if(!target||target.disabled||form.dataset.submitting)return;
    const body={...Object.fromEntries(new FormData(form)),action:target.value};
    const node=form.closest('details');
    if(node)body.id=Number(node.dataset.id);
    let warning='';
    if(form===closeForm){
      if(!admin||target!==close||checked?.through!==body.through||!checked.preflight_hash)return;
      body.preflight_hash=checked.preflight_hash;
      if(checked.missing_days)warning='仍有 '+checked.missing_accounts.length+' 个账户缺报，共 '+checked.missing_days+' 个账户日。关账后无法补录这些日耗。\n';
      else if(!checked.account_count)warning='未找到启用的广告账户，请确认已核对账户范围。\n';
      warning+='关账后无法回退。';
    }
    if(!window.confirm(warning+'确认'+target.textContent+(body.id?' #'+body.id:'')+(body.through?'至 '+body.through:'')+'？'))return;
    if(target.disabled||form.dataset.submitting)return;
    form.dataset.submitting='1';
    const buttons=[...form.querySelectorAll('button,input[type=submit]')];
    for(const btn of buttons)btn.disabled=true;
    if(form===closeForm)date.disabled=recheck.disabled=true;
    let committed=false;
    try{
      await api(endpoint,{method:'POST',body});
      committed=true;
      toast('操作已完成');
    }catch(err){toast(err.message,'error');}
    if(committed){
      if(form===closeForm){
        checked=null;
        if(close)close.disabled=true;
      }
      try{await refresh();}catch(err){if(!signal?.aborted)toast('操作已完成，页面刷新失败。请重新加载页面核对结果。','error');}
      return;
    }
    delete form.dataset.submitting;
    if(form===closeForm){
      date.disabled=recheck.disabled=false;
      if(!signal?.aborted)await inspect();
    }else for(const btn of buttons)btn.disabled=false;
  };
}
