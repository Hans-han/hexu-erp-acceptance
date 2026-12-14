const endpoint='/api/staff/ad-scope';
const roles={viewer:'只读',editor:'业务操作员',operations:'运营',finance:'财务'};

export async function renderScope({root,api,esc:e,signal,toast,refresh}){
  const {users,accounts}=await api(endpoint,{signal});
  if(signal.aborted)return;
  const panel=document.createElement('section');
  panel.className='panel stack scope-admin';
  root.append(panel);
  panel.innerHTML='<h2>广告客户权限</h2><p>限定后，员工仅能进入“我的广告客户”。可操作岗位还能更正所分配的千川日耗。客户门户和管理员不在此处设置。</p>';
  if(!users.length){
    panel.insertAdjacentHTML('beforeend','<p class="muted">请先创建或启用内部员工账号。</p>');
    return;
  }
  const grouped=new Map();
  for(const a of accounts){
    if(!grouped.has(a.client))grouped.set(a.client,[]);
    grouped.get(a.client).push(a);
  }
  const clients=[...grouped.keys()];
  panel.insertAdjacentHTML('beforeend','<label>内部员工<select data-member>'+
    '<option value="">选择员工</option>'+users.map((u,i)=>'<option value="'+i+'">'+e(u.username)+' · '+
      e(roles[u.role]||u.role)+' · '+(u.restricted?'已限定':'按岗位')+'</option>').join('')+'</select></label><div data-policy></div>');
  const member=panel.querySelector('[data-member]'),slot=panel.querySelector('[data-policy]');
  member.onchange=()=>{
    const u=users[member.value];
    if(!u){slot.replaceChildren();return;}
    const choices=clients.map((client,i)=>{
      const g=u.grants.find(a=>a.client===client),whole=g?.accounts.length===0;
      return '<fieldset data-client="'+i+'"><legend>'+e(client)+'</legend>'+
        '<label><input type="checkbox" data-whole '+(whole?'checked':'')+'>全部账户（含以后新增）</label>'+
        grouped.get(client).map(a=>'<label><input type="checkbox" data-key value="'+e(a.account_id)+'" '+
        (whole?'disabled':g?.accounts.includes(a.account_id)?'checked':'')+'>'+e(a.account_id)+' · '+e(a.product)+'</label>').join('')+'</fieldset>';
    }).join('');
    slot.innerHTML='<form class="stack"><div class="scope-pick">'+(choices||'还没有已登记的广告账户。')+'</div>'+
      '<p class="muted">仅勾选账户可逐户授权。全部留空再保存限定范围，该员工将看不到任何客户。每次变更都会注销该员工的全部会话。</p>'+
      '<label>变更原因<input name="reason" maxlength="200" required></label><div class="actions">'+
      '<button class="btn primary" value="restrict">保存限定范围</button>'+
      (u.restricted?'<button class="btn" value="restore">恢复岗位全部权限</button>':'')+'</div><p role="alert"></p></form>'+
      '<details><summary>最近十次授权变更</summary>'+u.history.map(h=>'<p>V'+h.version+' · '+e(h.changed_at)+' UTC · '+e(h.actor)+' · '+e(h.reason)+'<br>'+
      (h.restricted?h.grants.map(g=>e(g.client)+'（'+(g.accounts.map(e).join('、')||'全部账户')+'）').join('，')||'无可见客户':'恢复岗位全部权限')+'</p>').join('')+'</details>';
    const form=slot.querySelector('form'),groups=[...form.querySelectorAll('fieldset')];
    for(const group of groups){
      group.querySelector('[data-whole]').onchange=event=>{
        for(const input of group.querySelectorAll('[data-key]'))input.disabled=event.target.checked;
      };
    }
    form.onsubmit=async event=>{
      event.preventDefault();
      const restricted=event.submitter?.value!=='restore',grants=[];
      if(restricted)for(const group of groups){
        const whole=group.querySelector('[data-whole]').checked;
        const accounts=whole?[]:[...group.querySelectorAll('[data-key]:checked')].map(input=>input.value);
        if(whole||accounts.length)grants.push({client:clients[Number(group.dataset.client)],accounts});
      }
      if(!restricted&&!confirm('恢复 '+u.username+' 的岗位权限后，该员工可访问原岗位允许的全部客户和业务。确认恢复？'))return;
      if(restricted&&!grants.length&&!confirm('确认限制 '+u.username+' 且不分配任何客户？'))return;
      member.disabled=true;
      for(const b of form.querySelectorAll('button'))b.disabled=true;
      try{
        await api(endpoint,{method:'POST',body:{username:u.username,expected_version:u.version,restricted,grants,reason:form.elements.reason.value}});
        if(signal.aborted)return;
        toast('已更新 '+u.username+' 的权限，旧会话已失效');
        await refresh();
      }catch(err){form.querySelector('[role=alert]').textContent=err.message;}
      finally{member.disabled=false;for(const b of form.querySelectorAll('button'))b.disabled=false;}
    };
  };
}

export async function renderMine(ui,reconcile){
  const {root,api,esc:e,money,params,role,signal}=ui;
  const edit=role!=='viewer',daily=edit&&reconcile;
  const day=params.get('day')||'',suffix=day?'?day='+encodeURIComponent(day):'';
  root.innerHTML='<nav class="scope-tabs"><a class="btn '+(daily?'':'primary')+'" href="#my-ads'+suffix+'">账户消耗</a>'+
    (edit?'<a class="btn '+(daily?'primary':'')+'" href="#reconcile'+suffix+'">千川日耗核对</a>':'')+'</nav><div data-own></div>';
  const body=root.querySelector('[data-own]');
  if(daily){
    const {renderReconcile}=await import('./reconcile.js');
    if(!signal.aborted)await renderReconcile({...ui,root:body});
    return;
  }
  const data=await api('/api/my-ads'+suffix,{signal});
  if(signal.aborted)return;
  const amount=n=>n==null?'<span class="badge warn">待报</span>':e(money(n));
  body.innerHTML='<section class="panel stack"><div class="actions"><label>经营日<input type="date" value="'+e(data.day)+'"></label>'+
    '<p>仅列出当天已启用的授权账户。月内已报金额不含缺报日。</p></div>'+
    (data.rows.length?'<div class="table-wrap"><table><thead><tr><th>客户</th><th>账户</th><th>产品</th><th>当日消耗</th><th>月内已报</th><th>缺报天数</th></tr></thead><tbody>'+
    data.rows.map(r=>'<tr><td>'+e(r.client)+'</td><td>'+e(r.account_id)+'</td><td>'+e(r.product)+'</td><td>'+amount(r.daily_cents)+
    '</td><td>'+amount(r.month_cents)+'</td><td>'+e(r.missing_days)+'</td></tr>').join('')+'</tbody></table></div>':
    '<p>所选日期没有可见账户。请核对日期或联系管理员分配客户。</p>')+'</section>';
  body.querySelector('input').onchange=event=>{if(event.target.value)location.hash='my-ads?day='+event.target.value;};
}
