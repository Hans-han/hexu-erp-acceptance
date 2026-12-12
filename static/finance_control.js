// Render on the existing staff/integrations tab, sharing session, CSRF and refresh.
export async function renderFinanceControl({root,api,esc,role,toast,refresh}) {
  const endpoint='/api/finance-control';
  const state=await api(endpoint);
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
    (admin?'<form><label>已结束月份的最后一天<input name="through" type="date" required></label>'+reason+' <button class="btn" value="close">关账</button></form><p>关账覆盖截止日及以前的业务日期，不能回退。请先确认来源数据已齐全、对账完成。</p>':'')+
    '<h3>最近 50 条复核记录</h3>'+state.history.map(row=>details(row,false)).join('');
  root.querySelector('.stack').prepend(panel);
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
    if(!target||target.disabled)return;
    const body={...Object.fromEntries(new FormData(form)),action:target.value};
    const node=form.closest('details');
    if(node)body.id=Number(node.dataset.id);
    if(!window.confirm('确认'+target.textContent+(body.id?' #'+body.id:'')+(body.through?'至 '+body.through:'')+'？'))return;
    target.disabled=true;
    try{
      await api(endpoint,{method:'POST',body});
      toast('操作已完成');
      await refresh();
    }catch(err){toast(err.message,'error');}
    finally{target.disabled=false;}
  };
}
