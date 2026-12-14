// All monetary totals are calculated by the dated ledger. The form sends integer fen.
function parseAmount(value){
  const parts=/^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(value.trim());
  if(!parts)throw Error('请填写非负金额，最多保留两位小数。');
  const amount=Number(parts[1])*100+Number((parts[2]||'').padEnd(2,'0'));
  if(amount>10**13)throw Error('额度超过允许范围。');
  return amount;
}

export async function renderCredit({root,api,esc:e,money:m,params,role,demo,signal,toast,refresh}){
  const path='/api/credit',day=params.get('date');
  const data=await api(path+(day?'?date='+encodeURIComponent(day):''),{signal});
  if(signal?.aborted)return;
  const canEdit=!demo&&['admin','finance'].includes(role);
  const table=(headers,rows)=>'<div class="table-wrap"><table><thead><tr>'+
    headers.map(label=>'<th>'+label+'</th>').join('')+'</tr></thead><tbody>'+
    rows.map(row=>'<tr>'+row.map(cell=>'<td>'+cell+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  const address=(client,asOf=data.date)=>'#credit?'+new URLSearchParams({date:asOf,...(client?{client}:{})});
  const customers=data.rows.sort((a,b)=>b.over_limit_cents-a.over_limit_cents||b.overdue_cents-a.overdue_cents||b.used_cents-a.used_cents);
  const selected=customers.find(c=>c.client===params.get('client'))||customers[0];
  const flag=value=>value?'<span class="badge danger">'+e(m(value))+'</span>':e(m(value));
  const plain=value=>value==null?'—':e(m(value));
  const card=(name,value)=>'<div class="stat"><span>'+name+'</span><strong>'+value+'</strong></div>';
  const summary=card('广告客户',customers.length)+card('授信未设置',customers.filter(c=>c.limit_cents==null).length)+
    card('超额客户',customers.filter(c=>c.over_limit_cents).length)+card('逾期客户',customers.filter(c=>c.overdue_cents).length);
  root.innerHTML='<div class="stack"><div class="actions"><label>截至日期 <input type="date" required value="'+e(data.date)+'" data-date></label>'+
    '<button data-refresh type="button">刷新</button>'+(demo?'<span class="badge">只读演示</span>':'<a href="#advances?date='+e(data.date)+'">垫款与回款 ↗</a>')+'</div>'+
    '<div class="stats-grid">'+summary+'</div><section class="panel"><h2>客户授信</h2>'+
    '<p class="muted">同一客户的所有广告账户共用额度。已用额度按未收垫款本金计算，实际回款和预存核销释放额度，冲正后重新占用。</p>'+
    (customers.length?table(['客户','生效日','授信额度','已用额度','可用额度','超额本金','逾期本金','操作'],
      customers.map(c=>[e(c.client),e(c.effective_on||'—'),c.limit_cents==null?'未设置':plain(c.limit_cents),
        plain(c.used_cents),plain(c.available_cents),c.over_limit_cents==null?'—':flag(c.over_limit_cents),flag(c.overdue_cents),
        c===selected?'<span class="badge good">查看中</span>':'<a href="'+e(address(c.client))+'">查看详情</a>'])):
      '<p class="empty">尚无广告客户。请在广告日报登记账户后再设置授信。</p>')+'</section><div data-detail class="stack"></div></div>';
  root.querySelector('[data-date]').onchange=event=>{
    if(event.target.reportValidity())location.hash=address(selected?.client,event.target.value);
  };
  root.querySelector('[data-refresh]').onclick=refresh;
  if(!selected)return;
  const c=selected;
  const detail=root.querySelector('[data-detail]');
  const advances='#advances?'+new URLSearchParams({date:data.date,client:c.client});
  detail.innerHTML='<section class="panel stack"><div class="panel-head"><h2>'+e(c.client)+' · 未收垫款</h2>'+
    (canEdit?'<a href="'+e(advances)+'">登记垫款或回款 ↗</a>':'')+'</div>'+
    (c.advances.length?table(['垫款单号','广告账户','负责人','垫款日','到期日','本金','已收','未收','逾期天数'],c.advances.map(a=>[
      e(a.ref),e(a.account_id||'—'),e(a.owner||'—'),e(a.date),e(a.due),plain(a.amount),plain(a.paid),plain(a.remaining),a.overdue||'—'])):
      '<p class="muted">截至所选日期无未收垫款。</p>')+'</section>'+
    '<section class="panel stack"><h2>'+e(c.client)+' · 授信记录</h2>'+
    (c.history.length?table(['版本','生效日','授信额度','授信依据','经办人','登记时间（北京）'],c.history.map(r=>[
      'V'+r.version+(r.version===c.current_version?' <span class="badge good">截至日生效</span>':r.effective_on>data.date?' · 未到生效日':''),
      e(r.effective_on),plain(r.limit_cents),e(r.reason),e(r.actor),e(r.recorded_at.slice(0,19).replace('T',' '))])):
      '<p class="muted">未设置额度，新增垫款暂不受授信限制。</p>')+
    (canEdit?'<h3>登记新版本</h3><p class="muted">同一生效日以最后登记的版本为准。额度填 0 可暂停新增垫款。调低额度保留存量垫款，超额本金会单独显示。新增垫款须满足发生日及后续已登记业务日期的额度限制。</p>'+
      '<form class="form-grid"><label>生效日<input type="date" name="effective_on" required value="'+e(data.date)+'"></label>'+
      '<label>授信额度（元）<input name="limit" inputmode="decimal" maxlength="15" placeholder="0.00" required></label>'+
      '<label>授信依据<input name="reason" maxlength="160" required placeholder="合同或审批编号"></label>'+
      '<button type="submit" class="btn primary">保存新版本</button></form><p data-feedback role="status"></p>':'')+'</section>';
  if(!canEdit)return;
  const form=detail.querySelector('form'),button=form.querySelector('button'),feedback=detail.querySelector('[data-feedback]');
  form.onsubmit=async event=>{
    event.preventDefault();
    if(button.disabled)return;
    const fields=new FormData(form);
    button.disabled=true;
    try{
      const body={client:c.client,effective_on:fields.get('effective_on'),limit_cents:parseAmount(fields.get('limit')),
        reason:fields.get('reason').trim(),expected_version:c.version};
      if(!body.reason)throw Error('请填写授信依据。');
      if(!window.confirm('确认将 '+body.client+' 的授信额度从 '+body.effective_on+' 起设置为 '+m(body.limit_cents)+'？')){
        button.disabled=false;
        return;
      }
      const result=await api(path,{method:'POST',body});
      if(signal?.aborted)return;
      toast(result.duplicate?'该版本已登记':'授信版本已保存');
      await refresh();
    }catch(error){
      feedback.textContent=error.message;
      button.disabled=!!error.pending_approval||error.status===409;
    }
  };
}
