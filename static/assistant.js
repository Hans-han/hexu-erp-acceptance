const endpoint='/api/assistant';
let cards;
function loadCards(){
  if(!cards){
    const css=document.createElement('link');
    css.rel='stylesheet';
    css.href=new URL('./query-card.css',import.meta.url);
    document.head.append(css);
    cards=import('./query-card.js').catch(()=>{cards=null;css.remove();return null;});
  }
  return cards;
}
const domains={
  ads:{label:'广告',examples:['查询昨天的广告消耗','查询返点','查询垫款']},
  distribution:{label:'分销',examples:['分销经营汇总','待认领订单','查询库存 SKU','订单 订单号','应收 客户名','应付 品牌名','品牌原单 品牌名','误发复核 订单行ID']}
};
const localModel=id=>id==='builtin'||id==='mock';
const sources={
  get_ad_report:['广告消耗与余额','ads'],get_advances:['垫款回款','advances'],get_rebates:['返点核算','rebates'],
  find_order:['订单明细','orders'],get_stock:['库存管理','inventory'],get_settlement:['应收应付','settlements'],
  list_pending_claims:['待认领订单','fulfillment'],get_overview:['分销经营汇总','groups'],
  get_supplier_bills:['品牌原单对账','supplier'],get_dispatch_review:['误发复核','orders']
};
function pageAgent(view){
  if(['ads','rebates','advances','cashdesk','reconcile','agency'].includes(view))return 'ads';
  if(['orders','inventory','groups','settlements','supplier','fulfillment'].includes(view))return 'distribution';
}
const spark='<svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M10 4Q11 12 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 4ZM19 1V9M15 5H23"/></svg>';
function add(parent,tag,cls,text){
  const el=document.createElement(tag);
  el.className=cls;
  el.textContent=text;
  parent.append(el);
  return el;
}

function reportCard(log,detail){
  const card=add(log,'section','hx-assistant hx-report','');
  add(card,'strong','hx-report-title',detail.date+' · 广告日报');
  for(const [label,value] of detail.metrics){
    const line=add(card,'div','hx-measure','');
    add(line,'span','',label);
    add(line,'strong','',value);
  }
  add(card,'small','hx-cutoff','余额截至 '+detail.balance_date+' · 共 '+detail.count+' 家'+(detail.count>6?'，显示前 6 家':''));
  for(const client of detail.clients){
    const row=add(card,'div','hx-client','');
    const line=add(row,'div','hx-measure','');
    add(line,'strong','',client.name);
    add(line,'span',client.state==='正常'?'hx-normal':'hx-watch',client.state);
    add(row,'small','','消耗 '+client.spend+' · 余额 '+client.balance);
    if(client.as_of!==detail.balance_date)add(row,'small','','余额快照 '+(client.as_of||'待补'));
  }
}

export function mountAssistant({api,host}){
  const root=document.createElement('div');
  root.className='hx-chat';
  // All variable text, including model output, is inserted using textContent.
  root.innerHTML=`
    <button type="button" class="hx-launch" aria-label="打开业务助手" aria-expanded="false">${spark}<span>业务助手</span></button>
    <section class="hx-panel" role="dialog" aria-label="业务助手" hidden>
      <div class="hx-top"><span>${spark}</span><h2>禾序助手</h2><small>只读</small>
        <button type="button" class="hx-clear" disabled>清空对话</button>
        <button type="button" class="hx-close" aria-label="收起助手">×</button>
      </div>
      <div class="hx-controls" hidden>
        <div class="hx-switch" role="group" aria-label="选择助手"></div>
        <label>模型<select aria-label="选择模型"></select></label>
        <button type="button" class="hx-byok-toggle" aria-expanded="false" hidden>自带 API Key</button>
      </div>
      <div class="hx-byok-bar" hidden>
        <span class="hx-byok-status"></span>
        <button type="button" class="hx-byok-clear">清除密钥</button>
      </div>
      <section class="hx-byok" aria-label="自带 API Key 设置" hidden>
        <div class="hx-byok-grid">
          <label>服务商<select class="hx-byok-provider" aria-label="选择服务商"></select></label>
          <label>模型 ID<input type="text" class="hx-byok-model" maxlength="160" autocomplete="off" spellcheck="false" placeholder="例如 deepseek-flash"></label>
        </div>
        <label>API Key<input type="password" class="hx-byok-key" maxlength="4096" autocomplete="off" spellcheck="false" placeholder="仅本页临时使用，不会保存"></label>
        <label class="hx-byok-check"><input type="checkbox" class="hx-byok-confirm"><span>我确认使用自己的 Key，费用由该 Key 对应账户承担</span></label>
        <p class="hx-byok-notice">密钥经本公司 ERP 转交所选服务商。近期提问会发给服务商，请勿填写敏感信息。收起、刷新或退出即清除密钥。</p>
        <p class="hx-byok-err" role="alert" hidden></p>
        <div class="hx-byok-actions">
          <button type="button" class="hx-byok-apply">启用自带 Key</button>
          <button type="button" class="hx-byok-cancel">取消</button>
        </div>
      </section>
      <div class="hx-log" role="log" aria-label="当前对话" aria-live="polite" tabindex="0"></div>
      <form class="hx-compose" hidden>
        <p class="hx-note"></p>
        <div class="hx-box">
          <textarea aria-label="提问" rows="2" maxlength="4000" autocomplete="off" spellcheck="false"></textarea>
          <div><small>Enter 发送 · Shift + Enter 换行</small><button type="submit">发送 ↑</button></div>
        </div>
      </form>
    </section>`;
  host.append(root);
  const q=sel=>root.querySelector(sel);
  const launch=q('.hx-launch'),panel=q('.hx-panel'),tabs=q('.hx-switch'),select=q('.hx-controls select');
  const log=q('.hx-log'),clear=q('.hx-clear'),form=q('form'),input=q('textarea'),send=q('[type=submit]');
  const byokToggle=q('.hx-byok-toggle'),byokBar=q('.hx-byok-bar'),byokStatus=q('.hx-byok-status');
  const byokClear=q('.hx-byok-clear'),byokPanel=q('.hx-byok'),byokProvider=q('.hx-byok-provider');
  const byokModel=q('.hx-byok-model'),byokKey=q('.hx-byok-key'),byokConfirm=q('.hx-byok-confirm');
  const byokErr=q('.hx-byok-err'),byokApply=q('.hx-byok-apply'),byokCancel=q('.hx-byok-cancel');
  const life=new AbortController(),threads=new Map();
  const app=document.getElementById('app');
  let agent,models,agents,loading=false,lastPage,demo=false,byokAllowed=false,view;
  let byokState=null,byokEpoch=0,externalAbort=null;

  function isSecureContextHost(){
    return window.isSecureContext||/^(localhost|127\.0\.0\.1|\[::1\])$/i.test(location.hostname);
  }
  function providerInfo(id){
    return models?.find(m=>m.id===id&&!localModel(m.id));
  }
  function containsSecret(text){
    if(!text)return false;
    if(byokState?.apiKey&&text.includes(byokState.apiKey))return true;
    if(byokKey.value&&byokKey.value.length>=4&&text.includes(byokKey.value))return true;
    return false;
  }
  function syncByokForm(providerId){
    const info=providerInfo(providerId)||models?.find(m=>!localModel(m.id));
    if(info){
      byokProvider.value=info.id;
      byokModel.value=info.default_model||'';
    }
    byokKey.value='';
    byokConfirm.checked=false;
    byokErr.textContent='';
    byokErr.hidden=true;
  }
  function dropExternalThreads(){
    for(const key of [...threads.keys()]){
      const parsed=JSON.parse(key);
      if(!localModel(parsed[1]))threads.delete(key);
    }
  }
  function clearByok({switchBuiltin=true}={}){
    externalAbort?.abort();
    externalAbort=null;
    byokState=null;
    byokEpoch++;
    dropExternalThreads();
    input.value='';
    view?.abort();
    view=new AbortController();
    const signal=view.signal, scope=agent;
    log.replaceChildren();
    q('.hx-note').textContent='';
    byokKey.value='';
    byokConfirm.checked=false;
    byokErr.textContent='';
    byokErr.hidden=true;
    byokPanel.hidden=true;
    byokToggle.setAttribute('aria-expanded','false');
    byokBar.hidden=true;
    byokStatus.textContent='';
    if(byokProvider.options.length)syncByokForm(byokProvider.value);
    if(switchBuiltin&&models){
      const extOpt=select.querySelector('option[data-byok-opt]');
      if(extOpt)extOpt.remove();
      select.value=(models.find(m=>m.id==='builtin'&&m.configured)||models.find(m=>m.configured))?.id||'builtin';
    }
  }
  function followPage(){
    if(panel.hidden||!models)return;
    const view=app?.dataset.view||location.hash.slice(1).replace(/^\//,'').split('?')[0];
    if(view===lastPage)return;
    lastPage=view;
    const next=pageAgent(view);
    if(next&&next!==agent&&agents.includes(next)&&!thread().draft&&!thread().busy){
      agent=next;
      render();
    }
  }
  const observer=new MutationObserver(followPage);
  if(app)observer.observe(app,{attributes:true,attributeFilter:['data-view']});
  window.addEventListener('hashchange',followPage,{signal:life.signal});
  window.addEventListener('pagehide',()=>clearByok({switchBuiltin:true}),{signal:life.signal});

  function threadKey(){
    const m=select.value;
    return localModel(m)?JSON.stringify([agent,m]):JSON.stringify([agent,m,byokState?.epoch||byokEpoch]);
  }
  function thread(){
    const key=threadKey();
    if(!threads.has(key))threads.set(key,{messages:[],draft:'',error:'',busy:false});
    return threads.get(key);
  }
  function controls(){
    const t=thread();
    const editingByok=!byokPanel.hidden;
    input.disabled=t.busy;
    send.disabled=t.busy||editingByok||!t.draft.trim();
    clear.disabled=t.busy||!(t.messages.length||t.draft||t.error);
  }
  function render(){
    const t=thread(),domain=domains[agent],local=localModel(select.value);
    for(const btn of tabs.children)btn.setAttribute('aria-pressed',String(btn.dataset.agent===agent));
    input.value=t.draft;
    input.placeholder='向'+domain.label+'助手提问…';
    if(byokAllowed&&byokState){
      const pLabel=providerInfo(byokState.provider)?.label||byokState.provider;
      byokStatus.textContent='自带 Key 已启用 · '+pLabel+' · '+byokState.modelId;
      byokBar.hidden=false;
    }else{
      byokBar.hidden=true;
      byokStatus.textContent='';
    }
    q('.hx-note').textContent=local?
      (select.value==='mock'?'离线模拟，不调用外部模型，不产生模型费用。':'内置查询仅使用 ERP 数据。')+(demo?'演示环境禁用外部模型。':''):
      '自带 Key 模式：仅向 '+(providerInfo(select.value)?.label||select.value)+'（'+(byokState?.modelId||'')+'）发送近期提问，不发送 ERP 回执，费用由该 Key 对应账户承担。';
    view?.abort();
    view=new AbortController();
    const signal=view.signal, scope=agent;
    log.replaceChildren();
    if(!t.messages.length&&!t.busy){
      add(log,'h3','',domain.label+'助手可以帮你查什么？');
      add(log,'p','hx-guide','选择示例或直接提问。可在结果中改条件、翻页或展开图表。每个对话保留最近 12 次查询，刷新后清空。');
      for(const example of domain.examples){
        const btn=add(log,'button','hx-example',example);
        btn.onclick=()=>{
          input.value=t.draft=example;
          controls();
          input.focus();
          if(example.includes(' '))input.setSelectionRange(example.indexOf(' ')+1,example.length);
        };
      }
    }
    for(const m of t.messages){
      let source;
      const updateLink=()=>{
        const filters=new URLSearchParams();
        for(const field of ['date','balance_date']){
          const v=m.detail?.[field];
          if(/^\d{4}-\d{2}-\d{2}$/.test(v))filters.set(field,v);
        }
        if(source)source.href='#'+sources[m.tools[0]][1]+(filters.toString()?'?'+filters:'');
      };
      if(m.detail?.card?.version===1){
        const slot=add(log,'div','hx-query-slot','');
        loadCards().then(mod=>{
          if(signal.aborted||!slot.isConnected)return;
          if(!mod){add(slot,'p','hx-assistant',m.content);return;}
          const card=mod.mountQueryCard(slot,m.detail.card,{signal,refresh:async(query,requestSignal)=>{
            if(Object.values(query.args).some(v=>typeof v==='string'&&containsSecret(v)))throw Error('请勿在查询条件中粘贴密钥');
            const res=await api(endpoint,{method:'POST',body:{agent:scope,query},signal:requestSignal,redirect:'error'});
            if(signal.aborted||requestSignal?.aborted)return;
            if(res.detail?.card?.version!==1||res.tools?.[0]!==query.tool)throw Error('未能更新报表，请重试');
            m.detail=res.detail;
            m.content=res.answer;
            updateLink();
            return m.detail.card;
          }});
          card?.classList.add('hx-assistant');
          if(m===t.messages.at(-1)&&!t.busy)log.scrollTop+=slot.getBoundingClientRect().top-log.getBoundingClientRect().top-44;
        });
      }else if(m.detail?.metrics)reportCard(log,m.detail);
      else add(log,'p','hx-'+m.role,m.content);
      if(Array.isArray(m.tools)){
        for(const key of new Set(m.tools)){
          if(typeof key!=='string'||!Object.hasOwn(sources,key))continue;
          const [label,route]=sources[key];
          const link=add(log,'a','hx-source',label+' · 查看明细 →');
          source=link;updateLink();
          link.onclick=()=>{
            if(!window.matchMedia('(min-width:1280px)').matches)q('.hx-close').click();
          };
        }
      }
    }
    if(t.busy){
      add(log,'p','hx-user',t.draft);
      add(log,'p','hx-guide','正在查询…');
      input.value='';
    }
    if(t.error)add(log,'p','hx-error',t.error);
    controls();
    log.scrollTop=t.messages.length||t.error||t.busy?log.scrollHeight:0;
  }
  async function load(){
    if(loading||models)return;
    loading=true;
    log.textContent='正在读取可用模型…';
    try{
      const data=await api(endpoint,{signal:life.signal});
      if(life.signal.aborted)return;
      agents=data.agents.filter(a=>Object.hasOwn(domains,a));
      demo=Boolean(data.demo);
      if(data.ad_range&&!domains.ads.examples.includes('近7天千川消耗'))domains.ads.examples.splice(1,0,'近7天千川消耗');
      byokAllowed=Boolean(data.byok)&&!demo&&isSecureContextHost();
      if(demo)data.models=data.models.map(m=>localModel(m.id)?m:{...m,configured:false});
      if(!agents.length||!data.models.some(m=>localModel(m.id)&&m.configured))throw Error('当前账号没有可用助手或模型，请联系管理员。');
      models=data.models;
      agent=agents[0];
      if(data.demo)q('.hx-top small').textContent='演示 · 只读';
      for(const id of agents){
        const btn=add(tabs,'button','',domains[id].label+'助手');
        btn.dataset.agent=id;
        btn.onclick=()=>{agent=id;render();};
      }
      for(const m of models){
        if(!localModel(m.id))continue;
        const option=add(select,'option','',m.label);
        option.value=m.id;
        option.disabled=!m.configured;
      }
      select.value=(models.find(m=>m.id==='builtin'&&m.configured)||models.find(m=>m.configured)).id;
      if(byokAllowed){
        for(const m of models){
          if(localModel(m.id))continue;
          const opt=add(byokProvider,'option','',m.label);
          opt.value=m.id;
        }
        syncByokForm(byokProvider.value);
        byokToggle.hidden=false;
      }
      q('.hx-controls').hidden=form.hidden=false;
      followPage();
      applyOpen();
      render();
    }catch(err){
      if(life.signal.aborted)return;
      log.textContent='';
      add(log,'p','hx-error',err.message);
      add(log,'button','','重新加载').onclick=load;
    }finally{loading=false;}
  }
  let pendingOpen=null, pendingProvider=null;
  function applyOpen(){
    if(pendingProvider && !panel.hidden){
      const provider=pendingProvider;
      pendingProvider=null;
      if(byokAllowed&&providerInfo(provider)){
        if(byokState && byokState.provider!==provider)clearByok({switchBuiltin:true});
        if(byokPanel.hidden)byokToggle.click();
        syncByokForm(provider);
        byokKey.focus();
      }
      return;
    }
    if(!pendingOpen||panel.hidden)return;
    const {id,text}=pendingOpen;
    pendingOpen=null;
    if(!agents.includes(id))return;
    agent=id;
    const t=thread();
    if(text&&!t.busy&&!t.draft)t.draft=text;
  }
  byokToggle.onclick=()=>{
    if(!byokAllowed)return;
    const open=byokPanel.hidden;
    if(open){
      byokPanel.hidden=false;
      byokToggle.setAttribute('aria-expanded','true');
      syncByokForm(byokState?.provider||byokProvider.value);
      controls();
      byokKey.focus();
    }else{
      syncByokForm(byokState?.provider||byokProvider.value);
      byokPanel.hidden=true;
      byokToggle.setAttribute('aria-expanded','false');
      controls();
    }
  };
  byokCancel.onclick=()=>{
    syncByokForm(byokState?.provider||byokProvider.value);
    byokPanel.hidden=true;
    byokToggle.setAttribute('aria-expanded','false');
    controls();
  };
  byokProvider.onchange=()=>{
    if(byokState&&byokState.provider!==byokProvider.value){
      clearByok({switchBuiltin:true});
      byokPanel.hidden=false;
      byokToggle.setAttribute('aria-expanded','true');
      render();
    }
    syncByokForm(byokProvider.value);
  };
  byokApply.onclick=()=>{
    if(!byokAllowed)return;
    const provider=byokProvider.value;
    const modelId=byokModel.value.trim();
    const apiKey=byokKey.value;
    const showErr=msg=>{byokErr.textContent=msg;byokErr.hidden=false;};
    if(!providerInfo(provider))return showErr('请选择支持的服务商。');
    if(!/^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$/.test(modelId))return showErr('请输入有效的模型 ID。');
    if(!/^[!-~]{1,4096}$/.test(apiKey))return showErr('请输入有效的 API Key（不含空白或控制字符）。');
    if(apiKey===modelId||modelId.includes(apiKey)||/^(sk-|AIza)/.test(modelId))return showErr('模型 ID 不可包含密钥。');
    if(!byokConfirm.checked)return showErr('请先勾选确认使用自己的 Key 并承担对应费用。');
    externalAbort?.abort();
    externalAbort=null;
    byokEpoch++;
    dropExternalThreads();
    for(const th of threads.values()){
      if(th.draft&&th.draft.includes(apiKey)){
        th.draft='';
        th.error='请勿在问题中粘贴密钥';
      }
    }
    if(input.value&&input.value.includes(apiKey))input.value='';
    byokState={provider,modelId,apiKey,confirmed:true,epoch:byokEpoch};
    byokKey.value='';
    byokConfirm.checked=false;
    byokErr.textContent='';
    byokErr.hidden=true;
    byokPanel.hidden=true;
    byokToggle.setAttribute('aria-expanded','false');
    const oldOpt=select.querySelector('option[data-byok-opt]');
    if(oldOpt)oldOpt.remove();
    const opt=add(select,'option','',providerInfo(provider).label+'（自带 Key）');
    opt.value=provider;
    opt.dataset.byokOpt='1';
    select.value=provider;
    render();
    input.focus();
  };
  byokClear.onclick=()=>{
    clearByok({switchBuiltin:true});
    render();
    input.focus();
  };
  launch.onclick=()=>{
    loadCards();
    launch.hidden=true;
    launch.setAttribute('aria-expanded','true');
    panel.hidden=false;
    app?.classList.add('hx-docked');
    followPage();
    q('.hx-close').focus();
    if(models){applyOpen();render();}else load();
  };
  q('.hx-close').onclick=()=>{
    pendingOpen=null;pendingProvider=null;
    if(byokState||!byokPanel.hidden||!localModel(select.value)){
      clearByok({switchBuiltin:true});
      if(models)render();
    }
    view?.abort();
    panel.hidden=true;
    app?.classList.remove('hx-docked');
    launch.hidden=false;
    launch.setAttribute('aria-expanded','false');
    launch.focus();
  };
  panel.onkeydown=ev=>{
    ev.stopPropagation();
    if(ev.isComposing||ev.keyCode===229)return;
    if(ev.key==='Escape'&&ev.target!==select&&ev.target!==byokProvider)q('.hx-close').click();
    if(ev.target===input&&ev.key==='Enter'&&!ev.shiftKey){
      ev.preventDefault();
      if(!send.disabled)form.requestSubmit();
    }
  };
  select.onchange=()=>{
    if(select.value==='builtin'&&byokState)clearByok({switchBuiltin:true});
    render();
  };
  clear.onclick=()=>{
    if(confirm('清空当前助手在此模型下的对话和草稿？')){
      threads.delete(threadKey());
      render();
      input.focus();
    }
  };
  input.oninput=()=>{
    if(containsSecret(input.value)){
      const t=thread();
      t.draft='';
      t.error='请勿在问题中粘贴密钥';
      input.value='';
      render();
      return;
    }
    thread().draft=input.value;
    controls();
  };
  form.onsubmit=async ev=>{
    ev.preventDefault();
    if(!byokPanel.hidden)return;
    const t=thread(),content=t.draft.trim(),model=select.value,local=localModel(model);
    if(!content||t.busy)return;
    if(containsSecret(content)||t.messages.some(m=>containsSecret(m.content))){
      t.draft='';
      t.error='请勿在问题中粘贴密钥';
      input.value='';
      render();
      return;
    }
    if(local&&!models.some(m=>m.id===model&&m.configured))return;
    if(!local&&(!byokAllowed||!byokState||byokState.provider!==model||!byokState.confirmed||!byokState.apiKey))return;
    const question={role:'user',content};
    const messages=t.messages.slice(-10).map(m=>({role:m.role,content:m.role==='assistant'?'已响应':m.content}));
    messages.push(question);
    const body=local?{agent,model,messages}:{
      agent,model,model_id:byokState.modelId,api_key:byokState.apiKey,confirm_self_pay:true,messages
    };
    const reqCtrl=local?null:new AbortController();
    if(reqCtrl){
      externalAbort?.abort();
      externalAbort=reqCtrl;
      life.signal.addEventListener('abort',()=>reqCtrl.abort(),{once:true});
    }
    t.busy=true;
    t.error='';
    render();
    try{
      const result=await api(endpoint,{method:'POST',body,signal:reqCtrl?reqCtrl.signal:life.signal,redirect:'error'});
      if(life.signal.aborted||reqCtrl?.signal.aborted)return;
      if(result.model!==model||typeof result.answer!=='string'||!result.answer.trim())throw Error('返回的模型或内容异常，请重新提问。');
      if(t.messages.length>=24)t.messages.splice(0,2);
      t.messages.push(question,{role:'assistant',content:result.answer,tools:result.tools,detail:result.detail});
      t.draft='';
    }catch(err){
      if(life.signal.aborted||reqCtrl?.signal.aborted)return;
      t.error=err.message||'查询失败，请重试。';
    }finally{
      t.busy=false;
      if(reqCtrl&&externalAbort===reqCtrl)externalAbort=null;
      if(!life.signal.aborted&&!reqCtrl?.signal.aborted&&thread()===t)render();
    }
  };
  const dispose=()=>{clearByok({switchBuiltin:true});life.abort();view?.abort();observer.disconnect();app?.classList.remove('hx-docked');threads.clear();root.remove();};
  dispose.open=(id,text='')=>{pendingOpen={id,text};launch.onclick();};
  dispose.openKey=provider=>{pendingProvider=provider;pendingOpen=null;launch.onclick();};
  return dispose;
}
