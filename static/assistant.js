const endpoint='/api/assistant';
const domains={
  ads:{label:'广告',examples:['查询昨天的广告消耗','查询返点','查询垫款']},
  distribution:{label:'分销',examples:['分销经营汇总','待认领订单','查询库存 SKU']}
};
const localModel=id=>id==='builtin'||id==='mock';
const sources={
  get_ad_report:['广告消耗与余额','ads'],get_advances:['垫款回款','advances'],get_rebates:['返点核算','rebates'],
  find_order:['订单明细','orders'],get_stock:['库存管理','inventory'],get_settlement:['应收应付','settlements'],
  list_pending_claims:['待认领订单','fulfillment'],get_overview:['分销经营汇总','groups'],
  get_supplier_bills:['品牌原单对账','supplier'],get_dispatch_review:['误发复核','orders']
};
function pageAgent(view){
  if(['ads','rebates','advances','cashdesk'].includes(view))return 'ads';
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
      </div>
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
  const launch=q('.hx-launch'),panel=q('.hx-panel'),tabs=q('.hx-switch'),select=q('select');
  const log=q('.hx-log'),clear=q('.hx-clear'),form=q('form'),input=q('textarea'),send=q('[type=submit]');
  const life=new AbortController(),threads=new Map();
  const app=document.getElementById('app');
  let agent,models,agents,loading=false,lastPage,demo=false;
  function followPage(){
    if(panel.hidden||!models)return;
    const view=app?.dataset.view||location.hash.slice(1).replace(/^\//,'').split('?')[0];
    if(view===lastPage)return; // Same-page refreshes never undo a manual selection.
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
  // Keep each model's context and unsent text local to this signed-in session.
  function thread(){
    const key=JSON.stringify([agent,select.value]);
    if(!threads.has(key))threads.set(key,{messages:[],draft:'',error:'',busy:false});
    return threads.get(key);
  }
  function controls(){
    const t=thread();
    input.disabled=t.busy;
    send.disabled=t.busy||!t.draft.trim();
    clear.disabled=t.busy||!(t.messages.length||t.draft||t.error);
  }
  function render(){
    const t=thread(),domain=domains[agent],local=localModel(select.value);
    for(const btn of tabs.children)btn.setAttribute('aria-pressed',String(btn.dataset.agent===agent));
    input.value=t.draft;
    input.placeholder='向'+domain.label+'助手提问…';
    q('.hx-note').textContent=local?
      (select.value==='mock'?'离线模拟，不调用外部模型，不产生模型费用。':'内置查询仅使用 ERP 数据。')+(demo?'演示环境禁用外部模型。':models.some(m=>!m.configured)?'未配置的模型需管理员设置服务端环境变量。':''):
      '仅向 '+select.selectedOptions[0].textContent+' 发送近期提问，不发送 ERP 查询回执。请勿输入密钥或敏感信息。';
    log.replaceChildren();
    if(!t.messages.length&&!t.busy){
      add(log,'h3','',domain.label+'助手可以帮你查什么？');
      add(log,'p','hx-guide','选择示例填写问题。切换助手或模型后，对话各自保留，刷新或退出后清空。');
      for(const example of domain.examples){
        const btn=add(log,'button','hx-example',example);
        btn.onclick=()=>{
          input.value=t.draft=example;
          controls();
          input.focus();
          if(example.endsWith('SKU'))input.setSelectionRange(example.length-3,example.length);
        };
      }
    }
    for(const m of t.messages){
      if(m.detail?.metrics)reportCard(log,m.detail);
      else add(log,'p','hx-'+m.role,m.content);
      // Only local, fixed routes are navigable. Never follow a model-supplied URL.
      if(Array.isArray(m.tools)){
        for(const key of new Set(m.tools)){
          if(typeof key!=='string'||!Object.hasOwn(sources,key))continue;
          const [label,route]=sources[key];
          const link=add(log,'a','hx-source',label+' · 查看明细 →');
          const filters=new URLSearchParams();
          for(const field of ['date','balance_date']){
            const v=m.detail?.[field];
            if(/^\d{4}-\d{2}-\d{2}$/.test(v))filters.set(field,v);
          }
          link.href='#'+route+(filters.toString()?'?'+filters:'');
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
      if(demo)data.models=data.models.map(m=>localModel(m.id)?m:{...m,configured:false});
      if(!agents.length||!data.models.some(m=>m.configured))throw Error('当前账号没有可用助手或模型，请联系管理员。');
      models=data.models;
      agent=agents[0];
      if(data.demo)q('.hx-top small').textContent='演示 · 只读';
      for(const id of agents){
        const btn=add(tabs,'button','',domains[id].label+'助手');
        btn.dataset.agent=id;
        btn.onclick=()=>{agent=id;render();};
      }
      for(const m of models){
        const option=add(select,'option','',m.label+(m.configured?'':data.demo&&!localModel(m.id)?'（演示禁用）':'（未配置）'));
        option.value=m.id;
        option.disabled=!m.configured;
      }
      select.value=(models.find(m=>m.id==='builtin'&&m.configured)||models.find(m=>m.configured)).id;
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
  let pendingOpen=null;
  function applyOpen(){
    if(!pendingOpen||panel.hidden)return;
    const {id,text}=pendingOpen;
    pendingOpen=null;
    if(!agents.includes(id))return;
    agent=id;
    const t=thread();
    if(text&&!t.busy&&!t.draft)t.draft=text;
  }
  launch.onclick=()=>{
    launch.hidden=true;
    launch.setAttribute('aria-expanded','true');
    panel.hidden=false;
    app?.classList.add('hx-docked');
    followPage();
    q('.hx-close').focus();
    if(models){applyOpen();render();}else load();
  };
  q('.hx-close').onclick=()=>{
    pendingOpen=null;
    panel.hidden=true;
    app?.classList.remove('hx-docked');
    launch.hidden=false;
    launch.setAttribute('aria-expanded','false');
    launch.focus();
  };
  panel.onkeydown=ev=>{
    ev.stopPropagation();
    if(ev.isComposing||ev.keyCode===229)return;
    if(ev.key==='Escape'&&ev.target!==select)q('.hx-close').click();
    if(ev.target===input&&ev.key==='Enter'&&!ev.shiftKey){
      ev.preventDefault();
      if(!send.disabled)form.requestSubmit();
    }
  };
  select.onchange=render;
  clear.onclick=()=>{
    if(confirm('清空当前助手在此模型下的对话和草稿？')){
      threads.delete(JSON.stringify([agent,select.value]));
      render();
      input.focus();
    }
  };
  input.oninput=()=>{thread().draft=input.value;controls();};
  form.onsubmit=async ev=>{
    ev.preventDefault();
    const t=thread(),content=t.draft.trim(),model=select.value;
    if(!content||t.busy||!models.some(m=>m.id===model&&m.configured))return;
    const question={role:'user',content};
    const messages=t.messages.slice(-10).map(m=>({role:m.role,content:m.content.slice(0,4000)}));
    messages.push(question);
    t.busy=true;
    t.error='';
    render();
    try{
      const result=await api(endpoint,{method:'POST',body:{agent,model,messages},signal:life.signal});
      if(life.signal.aborted)return;
      if(result.model!==model||typeof result.answer!=='string'||!result.answer.trim())throw Error('返回的模型或内容异常，请重新提问。');
      t.messages.push(question,{role:'assistant',content:result.answer,tools:result.tools,detail:result.detail});
      t.draft='';
    }catch(err){
      t.error=err.message||'查询失败，请重试。';
    }finally{
      t.busy=false;
      if(!life.signal.aborted&&thread()===t)render();
    }
  };
  const dispose=()=>{life.abort();observer.disconnect();app?.classList.remove('hx-docked');threads.clear();root.remove();};
  dispose.open=(id,text='')=>{pendingOpen={id,text};launch.onclick();};
  return dispose;
}
