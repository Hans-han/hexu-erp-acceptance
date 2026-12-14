import {renderScope} from './ad-scope.js';

const ROLE_LABELS={
  admin:'管理员',
  viewer:'内部只读',
  operations:'运营',
  finance:'财务',
  editor:'通用编辑',
  customer:'外部客户',
};

const ASSIGNABLE_ROLES=[
  ['viewer','内部只读（最小权限）'],
  ['operations','运营'],
  ['finance','财务'],
  ['editor','通用编辑'],
];

const ROLE_GUIDE=[
  ['内部只读','viewer','仅可查看经营总览、订单、库存、应收应付、广告消耗及试算利润，无写入或审批权限（新建默认）。'],
  ['运营','operations','可认领订单、维护团配额与排期、登记广告账户/消耗/钱包/限额、维护商品资料与导出任务。'],
  ['财务','finance','可登记收退款、预存/垫款/回款、返点政策与实结、保存利润快照、千川复核过账、授信与月结单、关账与双审。'],
  ['通用编辑','editor','可执行分销、广告、商品、任务与供应商日常读写及千川日耗更正。不可操作管理员专属功能、财务复核过账、客户授信、月结单、平台核对与关账审批。'],
  ['外部客户','customer','仅可访问只读「客户门户」，查看本人订单、对账单、预存与广告余额；不可提升为内部岗位。'],
  ['管理员','admin','拥有完整系统与账号管理权限；管理员增删、改密及停用仅通过主机安全流程维护，网页端不可修改。'],
];

function scopeText(r){
  if(r.role==='customer')return '客户门户：'+(r.client||'未绑定');
  if(r.role==='admin')return '系统全局';
  return r.ad_scoped?'已限定广告客户':'按岗位全部';
}

export async function renderStaff(ui){
  const {root,api,esc:e,signal,toast,refresh,demo}=ui;
  const [{rows:staff,clients=[]},auditData]=await Promise.all([
    api('/api/staff',{signal}),
    api('/api/audit',{signal}).catch(()=>({rows:[]})),
  ]);
  if(signal.aborted)return;

  const editable=staff.filter(r=>r.role!=='admin');
  let selectedName=ui.tabState.selectedStaff||'';
  if(!editable.some(r=>r.name===selectedName))selectedName=editable[0]?.name||'';

  const guideRows=ROLE_GUIDE.map(([label,code,desc])=>
    `<tr><td><strong>${e(label)}</strong> <small class="muted">${e(code)}</small></td><td>${e(desc)}</td></tr>`
  ).join('');

  root.innerHTML=`<div class="stack">
    <section class="panel stack">
      <div class="panel-head">
        <div><h2>账号列表</h2><p class="muted">登录名为唯一不可变身份；显示名独立维护。改岗、重置密码或停用后，目标账号的旧会话立即失效。</p></div>
        <div class="actions">
          <input type="search" data-search placeholder="搜索登录名、显示名、岗位或客户" aria-label="搜索账号" autocomplete="off">
          <select data-filter aria-label="筛选账号">
            <option value="">全部账号（${staff.length}）</option>
            <option value="internal">内部员工</option>
            <option value="customer">外部客户</option>
            <option value="disabled">已停用</option>
          </select>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>登录名</th><th>显示名</th><th>岗位</th><th>可见广告范围</th><th>状态</th><th>操作</th></tr></thead>
          <tbody data-staff-rows></tbody>
        </table>
      </div>
    </section>

    <section class="panel stack" data-editor></section>

    <section class="panel stack">
      <div class="panel-head"><h2>新增账号</h2><small class="muted">新建账号默认最小权限（内部只读），登录名创建后不可修改。</small></div>
      <form class="stack" data-create>
        <div class="form-grid">
          <label>账号类型<select name="kind" required>
            <option value="internal">内部员工</option>
            ${demo?'':'<option value="ad_scoped">限定广告账号（初始无客户）</option>'}
            <option value="customer">外部客户门户</option>
          </select></label>
          <label>登录名<input name="username" required maxlength="64" autocomplete="off" placeholder="1–64 位唯一登录名"></label>
          <label>姓名 / 显示名<input name="display_name" maxlength="64" autocomplete="off" placeholder="选填，可后续修改"></label>
          <label data-create-role>岗位<select name="role">${ASSIGNABLE_ROLES.map(([v,t])=>`<option value="${e(v)}">${e(t)}</option>`).join('')}</select></label>
          <label data-create-client hidden>绑定客户<select name="client"><option value="">请选择客户</option>${clients.map(c=>`<option value="${e(c.id)}">#${e(c.id)} · ${e(c.client)}</option>`).join('')}</select></label>
          <label>初始密码<input name="password" type="password" required minlength="12" maxlength="256" autocomplete="new-password" placeholder="至少 12 位独立密码"></label>
        </div>
        <div class="actions">
          <button class="btn primary" type="submit">创建账号</button>
          <span role="status" aria-live="polite" data-create-msg></span>
        </div>
      </form>
    </section>

    <section class="panel stack">
      <div class="panel-head"><h2>岗位权限说明</h2></div>
      <div class="table-wrap"><table><thead><tr><th>岗位</th><th>权限说明</th></tr></thead><tbody>${guideRows}</tbody></table></div>
    </section>

    <div data-scope-host></div>

    <section class="panel stack">
      <div class="panel-head"><h2>最近账号审计</h2><small class="muted">记录新建、改名、改岗、重置密码、启停及客户范围变更</small></div>
      ${auditData.rows.length?`<div class="table-wrap"><table><thead><tr><th>编号</th><th>操作人</th><th>动作</th><th>时间（UTC）</th></tr></thead><tbody>${
        auditData.rows.slice(0,25).map(a=>`<tr><td>${e(a.id)}</td><td>${e(a.name)}</td><td>${e(a.action)}</td><td>${e(a.created_at)}</td></tr>`).join('')
      }</tbody></table></div>`:'<p class="muted">暂无审计记录</p>'}
    </section>
  </div>`;

  const tbody=root.querySelector('[data-staff-rows]');
  const searchInput=root.querySelector('[data-search]');
  const filterSelect=root.querySelector('[data-filter]');
  const editorHost=root.querySelector('[data-editor]');

  function renderTable(){
    const q=searchInput.value.trim().toLowerCase();
    const f=filterSelect.value;
    const matched=staff.filter(r=>{
      if(f==='internal'&&r.role==='customer')return false;
      if(f==='customer'&&r.role!=='customer')return false;
      if(f==='disabled'&&r.enabled)return false;
      if(!q)return true;
      return [r.name,r.display_name,ROLE_LABELS[r.role]||r.role,r.client,scopeText(r)]
        .some(v=>String(v||'').toLowerCase().includes(q));
    });
    if(!matched.length){
      tbody.innerHTML='<tr><td colspan="6" class="muted">没有匹配的账号</td></tr>';
      return;
    }
    tbody.innerHTML=matched.map(r=>{
      const statusBadge=r.enabled
        ?'<span class="badge good">启用</span>'
        :'<span class="badge warn">停用</span>';
      const action=r.role==='admin'
        ?'<span class="muted">主机安全流程</span>'
        :`<button type="button" class="btn" data-pick="${e(r.name)}">${r.name===selectedName?'已选中':'管理'}</button>`;
      return `<tr>
        <td><strong>${e(r.name)}</strong></td>
        <td>${e(r.display_name||'—')}</td>
        <td>${e(ROLE_LABELS[r.role]||r.role)}</td>
        <td>${e(scopeText(r))}</td>
        <td>${statusBadge}</td>
        <td>${action}</td>
      </tr>`;
    }).join('');
    for(const btn of tbody.querySelectorAll('[data-pick]')){
      btn.onclick=()=>{
        selectedName=btn.dataset.pick;
        ui.tabState.selectedStaff=selectedName;
        renderTable();
        renderEditor();
        editorHost.scrollIntoView({behavior:'smooth',block:'nearest'});
      };
    }
  }

  function renderEditor(){
    if(!editable.length){
      editorHost.innerHTML='<h2>账号维护</h2><p class="muted">暂无可维护的非管理员账号，请先在下方新增账号。</p>';
      return;
    }
    const target=editable.find(r=>r.name===selectedName)||editable[0];
    selectedName=target.name;
    ui.tabState.selectedStaff=selectedName;
    const isCustomer=target.role==='customer';
    editorHost.innerHTML=`
      <div class="panel-head">
        <div><h2>账号维护 · ${e(target.name)}</h2>
          <p class="muted">岗位：${e(ROLE_LABELS[target.role]||target.role)} · 范围：${e(scopeText(target))} · 状态：${target.enabled?'启用':'停用'}</p>
        </div>
        <label>切换账号<select data-target>${editable.map(r=>
          `<option value="${e(r.name)}" ${r.name===target.name?'selected':''}>${e(r.name)}${r.display_name?'（'+e(r.display_name)+'）':''} · ${e(ROLE_LABELS[r.role]||r.role)}</option>`
        ).join('')}</select></label>
      </div>
      <div class="form-grid">
        <form class="stack" data-profile>
          <h3>更改姓名及岗位</h3>
          <label>登录名（不可修改）<input value="${e(target.name)}" disabled></label>
          <label>显示名<input name="display_name" maxlength="64" value="${e(target.display_name||'')}" placeholder="留空表示清除显示名"></label>
          ${isCustomer
            ? '<p class="muted">外部客户账号不可提升或更改为内部岗位。</p>'
            : `<label>岗位<select name="role">${ASSIGNABLE_ROLES.map(([v,t])=>`<option value="${e(v)}" ${v===target.role?'selected':''}>${e(t)}</option>`).join('')}</select></label>`}
          <div class="actions"><button class="btn primary" type="submit">保存姓名与岗位</button><span role="status" aria-live="polite"></span></div>
        </form>

        <form class="stack" data-reset>
          <h3>重置密码</h3>
          <label>新密码<input name="password" type="password" required minlength="12" maxlength="256" autocomplete="new-password" placeholder="至少 12 位新密码"></label>
          <p class="muted">重置后该账号的所有已登录会话立即失效。</p>
          <div class="actions"><button class="btn" type="submit">重置密码</button><span role="status" aria-live="polite"></span></div>
        </form>

        <form class="stack" data-status>
          <h3>启停控制</h3>
          <p class="muted">当前状态：<strong>${target.enabled?'启用中':'已停用'}</strong>。停用后将立即注销其全部会话并禁止登录。</p>
          <div class="actions">
            <button class="btn" type="submit">${target.enabled?'停用该账号':'启用该账号'}</button>
            <span role="status" aria-live="polite"></span>
          </div>
        </form>
      </div>`;

    editorHost.querySelector('[data-target]').onchange=ev=>{
      selectedName=ev.target.value;
      ui.tabState.selectedStaff=selectedName;
      renderTable();
      renderEditor();
    };

    const profileForm=editorHost.querySelector('[data-profile]');
    profileForm.onsubmit=async ev=>{
      ev.preventDefault();
      const btn=profileForm.querySelector('button');
      const status=profileForm.querySelector('[role=status]');
      btn.disabled=true;status.textContent='';
      try{
        const body={username:target.name,display_name:profileForm.elements.display_name.value};
        if(!isCustomer)body.role=profileForm.elements.role.value;
        await api('/api/staff',{method:'POST',body});
        toast('已更新 '+target.name+' 的账号信息');
        await refresh();
      }catch(err){status.textContent=err.message;}
      finally{btn.disabled=false;}
    };

    const resetForm=editorHost.querySelector('[data-reset]');
    resetForm.onsubmit=async ev=>{
      ev.preventDefault();
      const btn=resetForm.querySelector('button');
      const status=resetForm.querySelector('[role=status]');
      btn.disabled=true;status.textContent='';
      try{
        await api('/api/staff/credentials',{
          method:'POST',
          body:{operation:'reset',username:target.name,password:resetForm.elements.password.value},
        });
        resetForm.reset();
        toast('已重置 '+target.name+' 的密码，旧会话已失效');
        await refresh();
      }catch(err){status.textContent=err.message;}
      finally{btn.disabled=false;}
    };

    const statusForm=editorHost.querySelector('[data-status]');
    statusForm.onsubmit=async ev=>{
      ev.preventDefault();
      const nextEnabled=!target.enabled;
      const btn=statusForm.querySelector('button');
      const status=statusForm.querySelector('[role=status]');
      btn.disabled=true;status.textContent='';
      try{
        await api('/api/staff/status',{
          method:'POST',
          body:{username:target.name,enabled:nextEnabled},
        });
        toast((nextEnabled?'已启用 ':'已停用 ')+target.name);
        await refresh();
      }catch(err){status.textContent=err.message;}
      finally{btn.disabled=false;}
    };
  }

  searchInput.oninput=renderTable;
  filterSelect.onchange=renderTable;
  renderTable();
  renderEditor();

  const createForm=root.querySelector('[data-create]');
  const kindEl=createForm.elements.kind;
  const roleWrap=createForm.querySelector('[data-create-role]');
  const clientWrap=createForm.querySelector('[data-create-client]');
  function syncCreateFields(){
    const isCust=kindEl.value==='customer';
    roleWrap.hidden=isCust;
    createForm.elements.role.disabled=isCust;
    clientWrap.hidden=!isCust;
    createForm.elements.client.disabled=!isCust;
    createForm.elements.client.required=isCust;
  }
  kindEl.onchange=syncCreateFields;
  syncCreateFields();

  createForm.onsubmit=async ev=>{
    ev.preventDefault();
    const btn=createForm.querySelector('button');
    const msg=createForm.querySelector('[data-create-msg]');
    btn.disabled=true;msg.textContent='';
    try{
      const fd=new FormData(createForm);
      const body={
        operation:'create',
        kind:fd.get('kind'),
        username:String(fd.get('username')||'').trim(),
        display_name:String(fd.get('display_name')||'').trim(),
        password:String(fd.get('password')||''),
      };
      if(body.kind==='customer'){
        body.client=fd.get('client');
      }else{
        body.role=fd.get('role')||'viewer';
      }
      await api('/api/staff/credentials',{method:'POST',body});
      ui.tabState.selectedStaff=body.username;
      toast('已创建账号 '+body.username);
      await refresh();
    }catch(err){msg.textContent=err.message;}
    finally{btn.disabled=false;}
  };

  if(!demo){
    await renderScope({...ui,root:root.querySelector('[data-scope-host]')});
  }
}
