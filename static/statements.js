// XLSX files are frozen by the server together with the statement revision.
const endpoint='/api/agency-statements';
const url=(page,params)=>'#'+page+'?'+new URLSearchParams(params);
const fetchUrl=params=>endpoint+'?'+new URLSearchParams(params);
function download(result){
  const binary=Uint8Array.from(atob(result.content),s=>s.charCodeAt(0));
  const blob=new Blob([binary],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob);a.download=result.filename;
  document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(a.href),30000);
}

export async function renderStatements({root,api,signal,params,esc:e,money,toast,refresh,demo}){
  const opts=await api(endpoint,{signal});
  if(signal.aborted)return;
  if(!opts.clients.length){
    root.innerHTML='<section class="panel">还没有广告客户。请先到 <a href="#ads">消耗与余额</a> 登记账户。</section>';
    return;
  }
  const client=params.get('client')||opts.clients[0];
  const month=params.get('month')||(demo?opts.current:opts.month);
  const selected=params.get('revision');
  const key={client,month};
  const previewUrl=url('statements',key);
  const link=(href,text)=>'<a href="'+e(href)+'">'+e(text)+'</a>';
  const go=href=>{if(location.hash===href)refresh();else location.hash=href;};
  const choices=opts.clients.map(c=>'<option '+(c===client?'selected':'')+' value="'+e(c)+'">'+e(c)+'</option>').join('');
  root.innerHTML=`<div class="st-month"><form class="st-filter">
    <label>客户<select name="client" required>${choices}</select></label>
    <label>账月<input name="month" type="month" required value="${e(month)}" min="2000-01" max="${e(opts.current)}"></label>
    <button type="submit">查看最新账本</button>
    <span>${demo?'样例数据 · 仅供浏览':'北京时间 · 单位元'}</span>
    </form><div data-body aria-live="polite">正在核对账本…</div></div>`;
  const form=root.querySelector('.st-filter'), body=root.querySelector('[data-body]');
  form.onsubmit=event=>{event.preventDefault();go(url('statements',new FormData(form)));};
  // Keep an old customer's archive and download buttons out of reach after a
  // filter change, including changes while a preview is still being loaded.
  form.oninput=()=>{
    body.hidden=form.elements.client.value!==client||form.elements.month.value!==month;
    form.querySelector('button').textContent=body.hidden?'查询所选账单':'查看最新账本';
  };
  let data;
  try{data=await api(fetchUrl(selected?{...key,revision:selected}:key),{signal});}
  catch(err){if(!signal.aborted)body.innerHTML='<p role="alert">'+e(err.message)+'</p>';return;}
  if(signal.aborted)return;
  const s=data.statement, a=s.advances, d=s.deposits, r=s.rebates, sp=s.spend;
  const archived=data.revision!=null;
  const unchanged=!archived&&data.history[0]?.digest===data.digest;
  const revisionLink=n=>url('statements',{...key,revision:n});
  const m=(v,empty='—')=>v==null?e(empty):e(money(v));
  const card=(title,value,detail)=>'<div><span>'+title+'</span><strong>'+value+'</strong><small>'+detail+'</small></div>';
  const block=(title,content)=>'<section class="panel"><h2>'+title+'</h2>'+content+'</section>';
  const detail=(title,content)=>'<details><summary>'+title+'</summary>'+content+'</details>';
  const table=(head,rows)=>rows.length?
    '<div class="table-wrap"><table><thead><tr>'+head.map(h=>'<th>'+e(h)+'</th>').join('')+
    '</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+
    '</tbody></table></div>':'<p>本期无明细</p>';
  const chips=items=>'<div class="st-line">'+items.map(([name,value])=>'<span>'+name+' <b>'+m(value)+'</b></span>').join('')+'</div>';
  const history=table(['版本','存档时间','经办人','依据摘要','查看'],data.history.map(v=>[
    'V'+v.revision,e(v.created_at.slice(0,19).replace('T',' ')),e(v.actor),e(v.digest.slice(0,12)),
    v.revision===data.revision?'正在查看':link(revisionLink(v.revision),'查看存档')]));
  const save=unchanged?link(revisionLink(data.latest_revision),'与 V'+data.latest_revision+' 一致 · 查看下载'):
    '<button class="btn primary" type="button" data-save>存档为 V'+(data.latest_revision+1)+'</button>';
  const files='<button type="button" class="btn primary" data-file="customer">下载客户版 Excel</button>'+
    '<button type="button" data-file="internal">下载内部版 Excel</button>';
  const spendRows=sp.rows.map(row=>{
    const needs=row.review_amount!=null;
    const status=row.amount==null?'缺报':row.amount===0?'零消耗':'已报';
    const jump=needs?url('reconcile',{day:row.day,account:row.account}):url('ads',{date:row.day,balance_date:row.day});
    return [e(row.day),e(row.account),e(row.product),m(row.amount),m(row.eligible),
      link(jump,status+(needs?' · 待复核':''))];
  });
  const spendHead=['日期','投放账户','产品','消耗','合格消耗','核对'];
  const problems=spendRows.filter((_,i)=>sp.rows[i].amount==null||sp.rows[i].review_amount!=null);
  const repayments=a.rows.flatMap(row=>row.payments.map(p=>[e(p.day),e(row.ref),e(p.kind),e(p.ref),m(p.amount)]));
  body.innerHTML=`
    <section class="panel st-top">
      <header><div><h2>${e(s.client)} · ${e(s.month)}</h2>
        <small>${archived?'已存档 V'+data.revision:'最新账本预览'}　${e(s.start)} 至 ${e(s.end)}</small></div>
        <div class="st-actions">${archived?link(previewUrl,'返回最新账本'):''}${demo?'':archived?files:save}</div>
      </header>
      ${s.warnings.length?'<p class="st-alert">'+s.warnings.map(e).join('　·　')+'</p>':''}
      <div class="st-summary">
        ${card('已报消耗',m(sp.known,'待报'),sp.posted+' / '+sp.expected+' 个账户日已报')}
        ${card('期末预存',m(d.closing),'含通用预存及分销核销')}
        ${card('期末未回本金',m(a.closing),'其中逾期 '+m(a.overdue))}
        ${card('对客实结返点',m(r.customer.amount,r.customer.pending?'待核':'暂无'),r.customer.pending?'已核 '+m(r.customer.known)+' · 待核 '+r.customer.pending+' 项':'按结算到期月列示')}
      </div>
      <p>${demo?'仅显示演示账本。':'存档保留当前依据及两份 Excel，不会发送给客户或变更账本。'}客户版只列客户日耗、预存、垫款及对客实结，隐去内部凭证、平台返点和利润。</p>
      ${data.history.length?detail('历史版本 · '+data.history.length,history):''}
    </section>
    ${block('账户消耗', (problems.length?detail('缺报或待复核 · '+problems.length+' 个账户日',table(spendHead,problems)):'')+
      detail('查看每日账本 · '+sp.expected+' 个账户日',table(spendHead,spendRows)))}
    ${block('客户预存',chips([['期初',d.opening],['到账',d.receipts],['核销',d.applied],['冲正',d.reversed],['退款',d.refunded],['期末',d.closing]])+
      detail('预存流水 · '+d.events.length,table(['日期','类型','流水号','原预存','关联单号','余额变动'],
        d.events.map(v=>[e(v.day),e(v.kind),e(v.ref),e(v.deposit_ref),e(v.target),m(v.amount)])))+
      detail('逐笔余额 · '+d.lots.length,table(['到账日','预存流水','指定账户','期初','期末'],
        d.lots.map(v=>[e(v.day),e(v.ref),e(v.account||'通用'),m(v.opening),m(v.closing)]))))}
    ${block('垫款与回款',chips([['期初未回',a.opening],['新增本金',a.principal],['净回款',a.repaid],['期末未回',a.closing]])+
      '<p>净回款含预存抵还，冲正按负数计入。预存、垫款和广告消耗分开核对。</p>'+
      detail('垫款明细 · '+a.rows.length,table(['垫款号','到期日','期初未回','新增','净回款','期末未回','其中逾期'],
        a.rows.map(v=>[e(v.ref),e(v.due),m(v.opening),m(v.principal),m(v.repaid),m(v.closing),m(v.overdue)])))+
      detail('回款凭证 · '+repayments.length,table(['日期','垫款号','类型','凭证号','净回款'],repayments)))}
    ${block('返点结算',chips([['对客实结',r.customer.amount],['平台实结',r.agency.amount]])+
      '<p>季度和合同按周期结束月计入，跨客户合并政策单列。未到期、待核和未分摊的金额不计入合计。</p>'+
      table(['方向','政策','结算周期','试算','实结','实结版本','处理'],r.rows.map(v=>[
        v.layer==='agency'?'平台':'对客',e(v.name)+'<small>'+e(v.policy_id)+'</small>',e(v.period),m(v.estimated),m(v.actual),v.version?'V'+v.version:'—',e(v.status)])))}
    ${block('月内返点利润试算',chips([['计入利润',s.profit]])+
      '<p>计入 '+s.included+' 份，排除 '+(s.snapshots.length-s.included)+' 份。试算与实结分别列示，未扣经营成本。</p>'+
      table(['核算快照','激励期','消耗','激励合计','对客返点','试算利润','处理'],s.snapshots.map(v=>[
        link(url('rebates',{client,snapshot:v.id,date:s.end}),'#'+v.id),e(v.start)+' 至 '+e(v.end),m(v.spend),m(v.total),m(v.customer),m(v.profit),e(v.status)])))}
    <small>明细链接打开当前账本。存档版本保留生成时的数字。</small>`;
  body.onclick=async event=>{
    const button=event.target.closest('[data-save],[data-file]');
    if(!button||button.disabled||demo)return;
    button.disabled=true;
    try{
      if(button.dataset.file){
        const result=await api(fetchUrl({...key,revision:data.revision,download:button.dataset.file}),{signal});
        if(!signal.aborted)download(result);
      }else{
        const saved=await api(endpoint,{method:'POST',body:{...key,digest:data.digest,expected_revision:data.latest_revision},signal});
        if(signal.aborted)return;
        toast((saved.duplicate?'相同依据已存档为':'已存档为')+' V'+saved.revision);
        go(revisionLink(saved.revision));
      }
    }catch(err){if(!signal.aborted)toast(err.message,'error');}
    finally{button.disabled=false;}
  };
}
