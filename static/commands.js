// Aliases improve matching, never supply a destination or a permission.
const aliases = new Map(Object.entries({
  dashboard:'首页 仪表盘', credit:'授信额度 赊销 垫款', statements:'月度结算 客户对账 账单导出', agency:'老板 经营看板 垫款风险 逾期 风险敞口', orders:'订单查询', inventory:'仓库 库存流水',
  settlements:'收款 付款 结算', supplier:'供应商 应付原单', ads:'巨量引擎 钱包 广告消耗',
  reconcile:'对账 千川消耗 日消耗 修正', 'ad-check':'平台文件核对 CSV 消耗核对 接入自查', rebates:'利润 激励 政策 返利',
  jobs:'导入 导出 报表', center:'吉客云 巨量引擎 千川 同步',
  connections:'账号 权限 审计 日志 用户', mobile:'飞书 飞书工作台 移动端'
}));
const normalize = text => text.normalize('NFKC').trim().toLowerCase();
const available = link => link.isConnected && !link.closest('[hidden],[inert],[aria-hidden="true"],[aria-disabled="true"]');

export function installCommands(app){
  const nav=app.querySelector('#sidebar nav');
  if(!nav)return ()=>{};
  const dialog=document.createElement('dialog');
  dialog.className='hx-commands';
  dialog.setAttribute('aria-label','快速跳转');
  dialog.innerHTML=`
    <div class="cmd-query">
      <svg width="21" height="21" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
      <input autofocus role="combobox" aria-label="搜索业务页面" aria-expanded="true" aria-controls="cmd-results" aria-autocomplete="list" autocomplete="off" spellcheck="false" placeholder="搜索页面，例如订单、千川、利润">
      <button type="button" aria-label="关闭快速跳转">关闭</button>
    </div>
    <div class="cmd-meta" role="status"></div>
    <div id="cmd-results" role="listbox" aria-label="业务页面"></div>
    <div class="cmd-help" aria-hidden="true"><kbd>↑</kbd><kbd>↓</kbd> 选择 <kbd>Enter</kbd> 打开 <kbd>Esc</kbd> 关闭</div>`;
  document.body.append(dialog);
  const input=dialog.querySelector('input');
  const list=dialog.querySelector('[role=listbox]');
  const status=dialog.querySelector('[role=status]');
  const events=new AbortController();
  let pages=[],matches=[],active=-1;

  function select(index){
    if(index===active)return;
    list.children[active]?.setAttribute('aria-selected','false');
    active=index;
    const option=list.children[index];
    option.setAttribute('aria-selected','true');
    input.setAttribute('aria-activedescendant',option.id);
    option.scrollIntoView({block:'nearest'});
  }
  function update(){
    const query=normalize(input.value);
    const words=query.split(/\s+/);
    matches=pages.filter(page=>words.every(word=>page.keywords.includes(word)));
    if(query)matches.sort((a,b)=>Number(b.name.includes(query))-Number(a.name.includes(query)));
    active=-1;
    input.removeAttribute('aria-activedescendant');
    list.replaceChildren();
    list.scrollTop=0;
    status.textContent=matches.length ? (query?'匹配页面':'全部页面')+' · '+matches.length :
      '没有匹配的页面，请换个关键词或清除侧栏筛选。';
    matches.forEach(({link,name,group,tab},index)=>{
      const option=document.createElement('div');
      option.id='cmd-page-'+index;
      option.dataset.index=index;
      option.setAttribute('role','option');
      option.setAttribute('aria-selected','false');
      const icon=link.querySelector('svg');
      if(icon)option.append(icon.cloneNode(true));
      const label=document.createElement('span');
      label.textContent=name;
      const hint=document.createElement('small');
      hint.textContent=link.hasAttribute('aria-current')?'当前页面':tab?'已打开 · '+group:group;
      option.append(label,hint);
      list.append(option);
    });
    if(matches.length)select(0);
  }
  function open(){
    if(dialog.open){input.select();return;}
    if(!nav.isConnected || app.classList.contains('wall-mode') || document.querySelector('dialog[open]'))return;
    if(app.classList.contains('nav-open'))app.querySelector('.sidebar-close')?.click();
    pages=[...nav.querySelectorAll('a[data-route]')].filter(available).map(link=>{
      const route=link.dataset.route;
      const name=link.textContent.trim();
      const group=link.closest('.nav-section')?.querySelector('.nav-caption')?.textContent||'';
      const tab=document.getElementById('tab-'+route);
      return {link,name,group,tab,keywords:normalize([name,group,route,aliases.get(route)].join(' '))};
    });
    input.value='';
    dialog.showModal();
    update();
    input.focus();
  }
  function choose(index){
    const page=matches[index];
    if(!page)return;
    dialog.close();
    if(!nav.contains(page.link)||!available(page.link))return;
    // Reuse the open tab's address, including any in-session filters.
    const target=page.tab && available(page.tab)?page.tab:page.link;
    target.click();
  }
  input.oninput=update;
  input.onkeydown=event=>{
    if(event.isComposing || !matches.length)return;
    const n=matches.length;
    if(event.key==='Enter'){event.preventDefault();choose(active);}
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){
      event.preventDefault();
      select((active+(event.key==='ArrowDown'?1:-1)+n)%n);
    }
  };
  list.onclick=event=>{
    const option=event.target.closest('[role=option]');
    if(option)choose(Number(option.dataset.index));
  };
  dialog.querySelector('button').onclick=()=>dialog.close();
  dialog.onclick=event=>{if(event.target===dialog)dialog.close();};
  app.addEventListener('click',event=>{
    if(event.target.closest('[data-commands]'))open();
  },{signal:events.signal});
  document.addEventListener('keydown',event=>{
    if(event.defaultPrevented||event.isComposing||event.altKey||event.shiftKey||
        !(event.metaKey||event.ctrlKey)||event.key.toLowerCase()!=='k')return;
    if(!event.repeat)open();
    if(dialog.open)event.preventDefault();
  },{signal:events.signal});
  return ()=>{
    events.abort();
    dialog.close();
    dialog.remove();
  };
}
