import {matches,searchMarkup,mountSearch} from './reconcile-search.js';
// Only simulated corrections may be stored in the current browser tab.
const endpoint='/api/reconcile';
const keyFor=r=>'hexu:demo:daily:'+JSON.stringify([r.day,r.advertiser_id,r.customer,r.cost_cents]);
const changed=r=>r.effective_cents!==r.cost_cents;
const difference=r=>r.ledger_cents==null?null:r.effective_cents-r.ledger_cents;
const amountText=n=>Math.floor(n/100)+'.'+String(n%100).padStart(2,'0');
function parseFen(value){
  const parts=/^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(value.trim());
  if(!parts)throw Error('请填写非负金额，最多两位小数。');
  const fen=Number(parts[1])*100+Number((parts[2]||'').padEnd(2,'0'));
  if(fen>1e13)throw Error('金额超出系统上限。');
  return fen;
}
function sample(row){
  const history=JSON.parse(sessionStorage.getItem(keyFor(row))||'[]');
  return {...row,history,version:history.length,effective_cents:history[0]?.after_cents??row.cost_cents};
}
function saveSample(row,cost,reason){
  const fresh=sample(row);
  if(fresh.version!==row.version)throw Error('数据已变更，请关闭并刷新后再试。');
  const change={actor:'本页模拟',time:new Date().toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}),
    before_cents:row.effective_cents,after_cents:cost,version:row.version+1,reason};
  sessionStorage.setItem(keyFor(row),JSON.stringify([change,...fresh.history]));
  return change;
}

export async function renderReconcile(ui){
  const {api,esc:e,money,root,signal,toast,tabState:state={}}=ui;
  let data,directory,showMatches,visible=[],loading=false;
  const linked=ui.params?.get('account')||'';
  if(state.term===undefined){state.term=linked;state.exact=linked;}
  const q=s=>root.querySelector(s);
  const get=day=>api(endpoint+(day?'?day='+encodeURIComponent(day):''),{signal});
  const signed=n=>n==null?'—':(n>0?'+':'')+money(n);
  const canEdit=()=>data.demo===true||data.editable===true;
  const canPost=r=>data.demo===false&&data.can_post===true&&r.needs_review===true&&!r.pending_approval;
  const ledger=n=>n==null?'未入账':e(money(n));
  const button=(title,action,index)=>'<button type="button" data-op="'+action+'" data-index="'+index+'">'+title+'</button>';

  const actual=()=>data.source==='qianchuan_agent';
  function cells(r,i){
    if(actual())return `<td><strong>${e(r.advertiser_name || r.customer)}</strong><small>${e(r.advertiser_id)}</small></td>
      <td data-label="客户">${e(r.customer)}<small>${e(r.company_id)}${r.mismatch?' · 归属待核':''}</small></td>
      <td class="num" data-label="当日全域"><b>${e(money(r.cost_cents))}</b></td>
      <td class="num" data-label="当日竞价">${e(money(r.bid_cents))}</td>
      <td class="num" data-label="月内全域">${e(money(r.month_cost_cents))}<small>已报 ${e(r.reported_days)} 天</small></td>
      <td><a class="btn secondary" href="#rebates?client=${encodeURIComponent(r.customer)}&amp;account=${encodeURIComponent(r.advertiser_id)}&amp;date=${e(r.day)}">试算返点</a></td>`;

    const diff=difference(r);
    const status=r.pending_approval?'<small>审批中 #'+e(r.pending_approval)+'</small>':
      r.needs_review?(data.closed?'<small>已关账 · 待另行核查</small>':'<small>待复核</small>'):'';
    return '<td><strong>'+e(r.customer)+'</strong><small>'+e(r.advertiser_id)+'</small></td>'+
      '<td class="num">'+e(money(r.cost_cents))+'</td><td class="num"'+(canEdit()&&!r.pending_approval?' data-amount="'+i+'" title="双击修改对账金额"':'')+'><b>'+e(money(r.effective_cents))+'</b>'+
      (changed(r)?'<small>修正 '+e(signed(r.effective_cents-r.cost_cents))+'</small>':'')+'</td>'+
      '<td class="num">'+(diff==null?'<span class="badge">未入账</span>':e(money(r.ledger_cents)))+'</td>'+
      '<td class="num">'+(diff===0&&!status?'<span class="badge good">一致</span>':'<span class="rc-gap">'+e(signed(diff))+status+'</span>')+'</td>'+
      '<td><div class="rc-actions">'+(canPost(r)?button('复核过账','post',i):'')+
      (canEdit()&&!r.pending_approval?button('修改','edit',i):'')+
      button('历史 ('+(r.version+(r.postings?.length||0))+')','history',i)+'</div></td>';
  }

  function draw(edited=null){
    const previous=visible;
    const term=q('[data-search]').value,filter=q('[data-status]').value;
    state.term=term;state.filter=filter;
    const matched=data.rows.filter(r=>matches(r,term,state.exact));
    visible=actual()?matched.filter(r=>filter==='all'||(filter==='active'?r.bid_cents>0||r.cost_cents>0:
      filter==='inactive'?r.bid_cents===0&&r.cost_cents===0:r.mismatch)):matched.filter(r=>(filter==='all'||(filter==='review'?r.needs_review:filter==='edited'?changed(r):filter==='missing'?r.ledger_cents==null:
        filter==='different'?difference(r)!=null&&difference(r)!==0:difference(r)===0)));
    const total=key=>visible.reduce((sum,r)=>sum+r[key],0);
    const original=total('cost_cents'),current=actual()?null:total('effective_cents');
    const metrics=actual()?[['当日全域消耗',money(original)],['当日竞价消耗',money(total('bid_cents'))],
      ['月内已报全域消耗',money(total('month_cost_cents'))],['有消耗账户 / 筛选账户',visible.filter(r=>r.bid_cents>0||r.cost_cents>0).length+' / '+visible.length]]:
      [['平台原始消耗',money(original)],['当前对账金额',money(current)],['净修正额',signed(current-original)],['已修正账户',visible.filter(changed).length+' / '+visible.length]];
    q('[data-summary]').innerHTML=metrics.map(([name,value])=>'<div><span>'+name+'</span><strong>'+(visible.length?e(value):'—')+'</strong></div>').join('');
    q('[data-count]').textContent='筛选结果 '+visible.length+' / '+data.rows.length+' 个账户';
    const body=q('tbody');
    if(edited && visible.length===previous.length && visible.every((item,i)=>item===previous[i])){
      const index=visible.indexOf(edited);
      if(index!==-1)body.rows[index].innerHTML=cells(edited,index);
    }else{
      body.innerHTML=visible.map((r,i)=>'<tr>'+cells(r,i)+'</tr>').join('');
    }
    q('.table-wrap').hidden=!visible.length;
    showMatches(matched.length,visible.length);
  }

  function select(id,day){
    if(loading||!day)return;
    if(day!==data.day)return reload(day,id);
    state.exact=id;
    q('[data-search]').value=id;
    q('[data-status]').value='all';
    draw();
  }

  function paint(){
    root.innerHTML=`<section class="panel rc-daily">
      <div class="rc-bar"><div><h2>${actual()?'千川代理商日耗':'千川全域日耗'}</h2><p>${actual()?'千川代理商报表 · 全域消耗（ROI2）与竞价消耗不可相加。':data.closed?'该日已关账，迟到差异请另行核查。历史账本保持锁定。':'保留平台原值，不回写千川。修正后须复核过账，账本更新后请重新核算返点。'}</p></div>
      <span class="badge ${data.demo?'warn':'good'}">${actual()?'正式数据 · 只读 · 更新至 '+e(data.latest_day):data.demo?'样例数据 · 修改仅保留在本标签页':canEdit()?'已同步数据 · 可修正':'已同步数据 · 只读'}</span></div>
      <fieldset class="rc-filters"><label>业务日期（北京）<input type="date" data-day value="${e(data.day)}"></label>
      <button data-latest type="button">最近有数据</button>
      ${searchMarkup(e,state)}
      ${actual()?'<label>消耗筛选<select data-status><option value="all">全部账户</option><option value="active">有消耗</option><option value="inactive">零消耗</option><option value="mismatch">归属待核</option></select></label>':`<label>对账筛选<select data-status><option value="all">全部账户</option>${data.demo?'':'<option value="review">待复核</option>'}<option value="edited">已修正</option><option value="different">存在差额</option><option value="missing">未入账</option><option value="same">金额一致</option></select></label>`}
      <button data-refresh type="button">刷新</button></fieldset>
      <div data-lookup aria-live="polite"></div>
      <div data-summary aria-live="polite"></div>
      <div class="rc-bar"><strong data-count></strong><small>${actual()?'月内仅含所列账户同归属的已报日，未接入余额和合同。':'差额 = 当前对账金额 − ERP 账本'}</small></div>
      <div class="table-wrap"><table><thead><tr>${actual()?'<th>投放名称 / 账户 ID</th><th>客户 / 公司 ID</th><th class="num">当日全域</th><th class="num">当日竞价</th><th class="num">月内全域</th>':'<th>客户 / 投放账户 ID</th><th class="num">平台原值</th><th class="num">当前对账金额</th><th class="num">ERP 账本</th><th class="num">差额</th>'}<th>操作</th></tr></thead><tbody></tbody></table></div>
      <dialog aria-labelledby="rc-title"></dialog>
    </section>`;
    const status=q('[data-status]');
    status.value=state.filter||'all';
    if(!status.value)status.value='all';
    q('[data-day]').onchange=event=>reload(event.target.value);
    q('[data-refresh]').onclick=()=>reload(data.day);
    q('[data-latest]').onclick=()=>reload('');
    showMatches=mountSearch({root,e,data,state,directory,select,draw});
    q('[data-status]').onchange=()=>draw();
    q('tbody').ondblclick=event=>{
      const cell=event.target.closest('[data-amount]');
      if(cell&&!loading&&canEdit()){
        q('tbody').rows[cell.dataset.amount].querySelector('[data-op=edit]').focus({preventScroll:true});
        open(visible[cell.dataset.amount],'edit');
      }
    };
    q('tbody').onclick=event=>{
      const b=event.target.closest('button[data-op]');
      if(b&&!loading)open(visible[b.dataset.index],b.dataset.op);
    };
    draw();
  }

  async function reload(day,selected){
    if(loading)return;
    loading=true;
    const filters=q('.rc-filters');
    if(filters)filters.disabled=true;
    try{
      const [next,listing]=await Promise.all([
        get(day),api(endpoint+'?directory=1',{signal}).catch(()=>null)
      ]);
      if(signal.aborted)return;
      if(next.demo===true)next.rows=next.rows.map(sample);
      directory=listing?.demo===next.demo&&Array.isArray(listing?.accounts)?listing.accounts:null;
      if(selected)Object.assign(state,{term:selected,exact:selected,filter:'all'});
      data=next;state.day=data.day;
      paint();
    }catch(err){
      if(signal.aborted)return;
      if(!data)throw err;
      q('[data-day]').value=data.day||'';
      toast('加载失败。'+err.message,'error');
    }finally{loading=false;if(filters)filters.disabled=false;}
  }

  function updateRow(row,previous,mark){
    const oldIndex=visible.indexOf(previous);
    data.rows[data.rows.indexOf(previous)]=row;
    // Keep the active filter. A resolved discrepancy may leave the list.
    draw(row===previous?row:null);
    const index=visible.indexOf(row);
    const next=index===-1?Math.min(Math.max(oldIndex,0),visible.length-1):index;
    const tr=q('tbody').rows[next];
    if(index!==-1&&mark)tr.classList.add('rc-saved');
    const focus=tr?.querySelector('[data-op=edit]')||q('[data-status]');
    focus.focus({preventScroll:!!tr});
    return index!==-1;
  }

  function open(r,op,draft=null){
    const modal=q('dialog'),edit=op==='edit'&&canEdit()&&!r.pending_approval;
    const post=op==='post'&&canPost(r);
    const postings=(r.postings||[]).map(p=>'<li><strong>过账 '+ledger(p.before_cents)+' → '+ledger(p.cost_cents)+'</strong><p>合格消耗 '+ledger(p.eligible_cents)+' · '+e(p.reason)+'</p><small>'+e(p.actor)+' · '+e(p.time)+' · 账本版本 '+e(p.ledger_version)+'</small></li>').join('');
    const history=edit?null:(r.history||[]).map(h=>'<li><strong>'+e(money(h.before_cents))+' → '+e(money(h.after_cents))+'</strong><p>'+e(h.reason)+'</p><small>'+e(h.actor)+' · '+e(h.time)+' · 版本 '+e(h.version)+'</small></li>').join('');
    modal.innerHTML=`<div class="rc-bar"><h2 id="rc-title">${post?'复核过账':edit?'修改对账金额':'修正与过账历史'}</h2><button type="button" data-close>关闭</button></div>
      <strong>${e(r.customer)}</strong><small>${e(r.advertiser_id)} · ${e(data.day)}</small>
      <p class="rc-origin">平台原值 ${e(money(r.cost_cents))}　当前 ${e(money(r.effective_cents))}</p>
      ${post?`<form>
        <div class="rc-ledger"><span>ERP 账本 ${ledger(r.ledger_cents)}</span><strong>拟入账 ${ledger(r.effective_cents)}</strong></div>
        ${r.history?.length?'<small>最近修正 · '+e(r.history[0].actor)+' · '+e(r.history[0].reason)+'</small>':''}
        ${r.eligible_cents==null?'':'<small>原账本可计返点消耗 '+ledger(r.eligible_cents)+'</small>'}
        <label>可计返点消耗（元）<input name="amount" inputmode="decimal" required autocomplete="off" placeholder="按凭证填写，无合格消耗请填 0"></label>
        <label>复核依据<textarea name="reason" required maxlength="160" placeholder="请填写报表编号或核对依据"></textarea></label>
        <p>提交后将更新正式账本。已启用双人审批时，须由另一人审批后入账。人工修正人不得自行复核。</p>
        <div class="form-error" role="alert"></div>
        <button type="button" data-compare hidden>核实最新状态并保留输入</button>
        <button type="submit" class="primary">确认提交过账</button></form>`:
      edit?`<form><label>修正后金额（元）<input name="amount" inputmode="decimal" required autocomplete="off" value="${amountText(r.effective_cents)}"></label>
        ${changed(r)?'<button type="button" data-restore>恢复原值</button>':''}
        <label>修改原因<textarea name="reason" required maxlength="160" placeholder="填写差额原因或核对依据"></textarea></label>
        <p>${data.demo?'模拟修改只保存在本标签页。':'保存后记录经办人和修改历史，不影响正式账本及返点。'}</p>
        <div class="form-error" role="alert"></div>
        <button type="button" data-compare hidden>读取最新金额并保留输入</button>
        <button type="submit" class="primary" aria-keyshortcuts="Control+S Meta+S">${data.demo?'保存模拟修改':'保存修改'}</button>
        <small class="rc-hint">Enter 前往原因 · Ctrl / ⌘ + S 保存 · Esc 取消</small></form>`:
        history||postings?(postings?'<h3>过账记录</h3><ol>'+postings+'</ol>':'')+(history?'<h3>修正记录</h3><ol>'+history+'</ol>':''):'<p>尚无修改记录。</p>'}`;
    let busy=false;
    modal.oncancel=ev=>{if(busy)ev.preventDefault();};
    q('[data-close]').onclick=()=>modal.close();
    modal.showModal();
    if(!edit&&!post)return;
    const form=q('dialog form'),amount=form.elements.amount;
    const message=q('dialog .form-error'),submit=q('dialog [type=submit]'),compare=q('[data-compare]');
    const saveText=submit.textContent;
    const controls=modal.querySelectorAll('button,input,textarea');
    function lock(value){
      busy=value;
      controls.forEach(el=>el.disabled=value);
      submit.disabled=value||!compare.hidden;
    }
    if(draft){
      amount.value=draft.amount;
      form.elements.reason.value=draft.reason;
      message.textContent='最新对账金额为 '+money(r.effective_cents)+'，请重新核对后再保存。';
    }
    amount.select();
    if(q('[data-restore]'))q('[data-restore]').onclick=()=>{amount.value=amountText(r.cost_cents);form.elements.reason.focus();};
    form.onkeydown=ev=>{
      if(ev.isComposing)return;
      if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='s'){
        ev.preventDefault();
        ev.stopPropagation();
        if(!post&&!ev.repeat&&!submit.disabled)form.requestSubmit();
      }else if(ev.target===amount&&ev.key==='Enter'){
        ev.preventDefault();
        form.elements.reason.focus();
      }
    };
    // Never retry a contested write automatically. Require a fresh review.
    compare.onclick=async()=>{
      if(busy)return;
      lock(true);
      try{
        const latest=await get(data.day);
        if(signal.aborted)return;
        const row=latest.rows.find(x=>x.advertiser_id===r.advertiser_id);
        if(!(post?latest.can_post:latest.editable)||latest.demo!==data.demo||!row||row.customer!==r.customer||row.cost_cents!==r.cost_cents)
          throw Error('权限或原始数据已变化，请关闭后刷新核实。');
        const input={amount:amount.value,reason:form.elements.reason.value};
        modal.close();
        updateRow(row,r,false);
        if(row.pending_approval||post&&!row.needs_review){
          toast(row.pending_approval?'已有待审批申请 #'+row.pending_approval:'该账户已处理，请核对过账历史。');
          return;
        }
        open(row,op,input);
      }catch(err){
        if(!signal.aborted)message.textContent=err.message;
      }finally{lock(false);}
    };
    form.onsubmit=async ev=>{
      ev.preventDefault();
      if(busy||submit.disabled)return;
      const reason=form.elements.reason.value.trim();
      let change;
      try{
        const cost=parseFen(amount.value);
        if(post&&cost>r.effective_cents)throw Error('合格消耗不能高于拟入账金额。');
        if(edit&&cost===r.effective_cents)throw Error('修改后金额与当前一致。');
        if(!reason)throw Error(post?'请填写复核依据。':'请填写修改原因。');
        lock(true);
        submit.textContent='正在保存…';
        message.textContent='';
        if(post){
          let pending,receipt;
          try{
            receipt=await api(endpoint+'/post-review',{method:'POST',signal,body:{
              day:data.day,advertiser_id:r.advertiser_id,expected_version:r.version,
              ledger_version:r.ledger_version,cost_cents:r.effective_cents,eligible_cents:cost,reason
            }});
            pending=receipt.pending_approval;
            if(!pending&&(!receipt.ok||receipt.cost_cents!==r.effective_cents||receipt.eligible_cents!==cost||
                 receipt.version!==r.version||!Number.isInteger(receipt.ledger_version)))throw Error('未收到过账回执，请核实最新状态。');
          }catch(err){
            if(!err.pending_approval)throw err;
            pending=err.pending_approval;
          }
          if(signal.aborted)return;
          modal.close();
          // A failed follow-up read must never leave the old submit button active.
          if(pending)r.pending_approval=pending;
          else Object.assign(r,{ledger_cents:receipt.cost_cents,ledger_version:receipt.ledger_version,
            eligible_cents:receipt.eligible_cents,needs_review:false});
          updateRow(r,r,false);
          toast(pending?'已提交审批 #'+pending+'，请到「接口与岗位」复核。':'已过账，请重新核算返点。');
          const table=q('.table-wrap'),position=[table.scrollLeft,table.scrollTop];
          await reload(data.day);
          if(signal.aborted)return;
          const fresh=q('.table-wrap');
          [fresh.scrollLeft,fresh.scrollTop]=position;
          const index=visible.findIndex(item=>item.advertiser_id===r.advertiser_id);
          (q('tbody').rows[index]?.querySelector('[data-op=history]')||q('[data-status]')).focus({preventScroll:true});
          return;
        }
        if(data.demo===true)change=saveSample(r,cost,reason);
        else if(data.editable===true){
          const result=await api(endpoint,{method:'POST',signal,body:{day:data.day,advertiser_id:r.advertiser_id,expected_version:r.version,cost_cents:cost,reason}});
          change=result.change;
          if(!change||change.version!==r.version+1||change.after_cents!==cost)
            throw Error('保存结果待核实，请读取最新金额。');
        }else throw Error('当前账号只可查看。');
      }catch(error){
        if(signal.aborted)return;
        message.textContent=error.message;
        if(busy&&!data.demo&&(error.status===409||!error.status||error.status>=500))compare.hidden=false;
        lock(false);
        submit.textContent=saveText;
        (compare.hidden?amount:compare).focus();
        return;
      }
      if(signal.aborted)return;
      modal.close();
      r.effective_cents=change.after_cents;
      r.version=change.version;
      r.history.unshift(change);
      if(!data.demo)r.needs_review=difference(r)!==0||changed(r);
      const shown=updateRow(r,r,true);
      toast((data.demo?'模拟修改已保存到本标签页':'已保存修正，平台原值保持不变')+(shown?'':'。该账户已移出当前筛选结果。'));
    };
  }
  await reload(state.day||ui.params?.get('day')||'');
}
