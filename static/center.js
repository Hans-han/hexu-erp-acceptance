// Non-secret examples only. Credentials live in password controls, never in tab state.
const endpoint='/api/center';
const templates={
  jackyun:{mapping:{
    tenant:"replace-with-stable-tenant-code",
    response:{"code":"code","success":"200","orders":"result.data.trades","total":"result.data.totalResults","cursor":"result.data.scrollId"},
    order:{"id":"tradeId","number":"tradeNo","time":"tradeTime","modified":"gmtModified","status":"tradeStatus","shop":"shopId","group":"tradeOrderColumnExt.customizeTradeColumn1","warehouse":"warehouseCode","lines":"goodsDetail","deleted":"isDelete"},
    line:{"id":"subTradeId","sku":"goodsNo","qty":"sellCount"},
    groups:{"EXAMPLE_SHOP_ID":{"EXAMPLE_SOURCE_CAMPAIGN":"EXAMPLE_ERP_GROUP"}},
    warehouses:{"EXAMPLE_WAREHOUSE_CODE":"EXAMPLE_ERP_WAREHOUSE"},
    statuses:{"EXAMPLE_PENDING_STATUS_ID":"待发货","EXAMPLE_SHIPPED_STATUS_ID":"已发货"},
    status_dates:{"EXAMPLE_PENDING_STATUS_ID":"tradeTime","EXAMPLE_SHIPPED_STATUS_ID":"consignTime"},
    currency:{"order_field":"chargeCurrencyCode"},
    prices:{"retail":{"mode":"line_total","field":"customerTotal","allow_missing":true},"supply":{"mode":"group_contract"},"cost":{"mode":"group_contract"}},
  }},
  stock:{mapping:{
    tenant:"",
    response:{"code":"code","success":200,"records":"result.data.goodsStockQuantity","warehouseCode":"warehouseCode","skuBarcode":"skuBarcode","available":"useQuantity"},
    items:[{"warehouseCode":"","skuBarcode":"","sku":"","warehouse":"","owner":""}],
  }},
  supplier:{mapping:{
    tenant:"与销售同步相同的账套标识",
    sources:[{"mode":"balances","method":"fin-fbs.unitbalance.get","unit":"yuan","sign":1,"currency":{"fixed":"CNY"},"scope":{"REPLACE_DIRECTION_FIELD":["REPLACE_AP_VALUE"]},"brands":{"REPLACE_SUPPLIER_ID":"ERP中的品牌名称"},"request":{"end":"REPLACE_END_DATE_PARAM","page":"REPLACE_PAGE_PARAM","size":"REPLACE_SIZE_PARAM","date_format":"date","first_page":1,"fixed":{"REPLACE_SCOPE_PARAM":"REPLACE_AP_VALUE"}},"response":{"code":"REPLACE_CODE_PATH","success":"REPLACE_SUCCESS_VALUE","total":"REPLACE_TOTAL_PATH","records":"REPLACE_ROWS_PATH"},"fields":{"brand":"REPLACE_SUPPLIER_ID_PATH","balance":"REPLACE_ENDING_PAYABLE_BALANCE_PATH"},"as_of_source":"requested_end","revision_source":"requested_end"}],
  }},
  spend:{agent_id:'',account_ids:[''],eligible_field:'cash_cost',unit:'fen'},
  qianchuan_mcp:{account_ids:['']},
  qianchuan_spend:{
    accounts:[{id:'',product:'巨量千川',balance_endpoint:'qianchuan'}],
    qianchuan_spend:{records:'list',fields:['stat_cost'],spend:'stat_cost',eligible:'stat_cost',unit:'yuan',filtering:{}}
  },
  account_balance:{
    accounts:[{id:'',product:'巨量千川',wallet:'',balance_endpoint:'qianchuan'}],
    qianchuan_balance:{records:'.',balance:'balance',unit:'yuan'},
    advertiser_balance:{records:'.',balance:'balance',unit:'yuan'}
  },
  wallet:{account_id:'',account_type:'AGENT',wallets:{'平台钱包编号':'ERP 钱包编号'},
    mapping:{records:'list',wallet_id:'id',available_balance:'funds.available',unit:'yuan'}}
};
const authChannels=['jackyun_auth','ocean_mcp'];
const platforms=[
  {name:'吉客云',channels:['jackyun','stock','supplier']},
  {name:'巨量引擎与千川',channels:['spend','qianchuan_spend','qianchuan_mcp','account_balance','wallet']},
  {name:'平台授权',channels:authChannels}
];
const realtime=new Set(['stock','account_balance','wallet']);
const spend=new Set(['spend','qianchuan_spend','qianchuan_mcp']);
const labels={
  agent_id:'代理商 ID',account_ids:'广告账户 ID',account_id:'账户 ID',account_type:'账户类型',wallets:'钱包编号对应关系',
  wallet:'ERP 钱包编号',wallet_id:'钱包编号字段',available_balance:'可用余额字段',eligible_field:'合格消耗字段',
  accounts:'广告账户',id:'编号',product:'广告产品',balance_endpoint:'余额接口',qianchuan_spend:'千川消耗字段',
  qianchuan_balance:'千川余额字段',advertiser_balance:'巨量广告余额字段',balance:'余额字段',unit:'金额单位',
  records:'明细列表路径',fields:'字段',spend:'消耗字段',eligible:'合格消耗字段',filtering:'筛选条件',
  tenant:'账套标识',response:'响应字段',order:'销售订单',line:'商品明细',statuses:'订单状态映射',groups:'店铺与团号映射',
  warehouses:'仓库映射',status_dates:'状态日期映射',currency:'币种',prices:'结算口径',items:'库存对应关系',
  warehouseCode:'平台仓库编号',skuBarcode:'平台条码',sku:'ERP 商品编码',warehouse:'ERP 仓库',owner:'货主',
  sources:'应付数据源',method:'平台方法',brands:'品牌映射',request:'请求字段',scope:'数据范围',mapping:'平台字段映射',
  available:'可用数量',code:'响应码',success:'成功值',total:'总条数',orders:'订单列表',cursor:'翻页游标',
  number:'单号',modified:'修改时间',time:'业务时间',status:'状态',shop:'店铺',group:'活动编号',lines:'订单行',
  deleted:'删除标记',qty:'数量',order_field:'订单币种',retail:'消费者成交价',supply:'下游供货价',cost:'品牌成本',
  mode:'取值方式',field:'来源字段',allow_missing:'允许缺失',sign:'方向系数',fixed:'固定参数',page:'页码',
  size:'每页数量',date_format:'日期格式',first_page:'首个页码',end:'截止日期',brand:'品牌',as_of_source:'余额日期来源',
  revision_source:'修订来源'
};
const intervals=[[0,'关闭定时'],[15,'每 15 分钟'],[60,'每小时'],[360,'每 6 小时'],[1440,'每 24 小时']];
const actions={test:'测试连接',preview:'预览',sync:'同步',schedule:'定时设置',save:'保存配置',clear:'清除配置'};
const states={queued:'排队中',running:'运行中',success:'成功',failed:'失败'};
const stamp=value=>value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—';
const dayBefore=date=>new Date(Date.parse(date+'T00:00:00Z')-86400000).toISOString().slice(0,10);
const disabled=flag=>flag?' disabled':'';
const clone=data=>JSON.parse(JSON.stringify(data));

// Input paths are indices into a private table, never expressions evaluated from user keys.
function fieldEditor(config,esc){
  const fields=[],arrays=[];
  function render(value,parent,key,path){
    const label=Object.hasOwn(labels,key)?labels[key]:key;
    const title=typeof key==='number'?'第 '+(key+1)+' 项':esc(label);
    const caption=typeof key==='number'?'':'<small>'+esc(key)+'</small>';
    const list=Array.isArray(value);
    const object=value!==null && typeof value==='object';
    if(object && Object.keys(value).length && !['wallets','groups','warehouses','statuses','status_dates','brands','scope','fixed'].includes(key)){
      const index=arrays.length;
      if(list)arrays.push(value);
      const entries=Object.entries(value).map(([name,item])=>render(item,value,list?Number(name):name,[...path,name])).join('');
      const controls=list?'<div class="cc-inline"><button type="button" data-array="'+index+'" data-delta="1">增加一项</button>'+
        '<button type="button" data-array="'+index+'" data-delta="-1"'+disabled(value.length<2)+'>移除末项</button></div>':'';
      return '<details class="cc-group"'+(path.length<2||list?' open':'')+'><summary>'+title+caption+'</summary>'+
        '<div class="cc-fields">'+entries+'</div>'+controls+'</details>';
    }
    const id=fields.length;
    const type=object||value===null?'json':typeof value;
    fields.push({parent,key,type,path:path.join('.')});
    const options=type==='boolean'?[[true,'是'],[false,'否']]:key==='unit'?[['yuan','元'],['fen','分']]:
      key==='eligible_field'?[['cash_cost','现金消耗 cash_cost'],['stat_cost','总消耗 stat_cost']]:
      key==='account_type'?[['AGENT','代理商 AGENT'],['AD','广告主 AD'],['QIANCHUAN','千川 QIANCHUAN'],['LOCAL','本地 LOCAL']]:
      key==='balance_endpoint'?[['qianchuan','巨量千川'],['advertiser','巨量广告']]:null;
    let input;
    if(options && options.some(([v])=>v===value)){
      input='<select data-field="'+id+'">'+options.map(([v,name])=>'<option value="'+v+'"'+(v===value?' selected':'')+'>'+name+'</option>').join('')+'</select>';
    }else if(type==='json'){
      input='<textarea data-field="'+id+'" spellcheck="false" rows="4">'+esc(JSON.stringify(value,null,2))+'</textarea>';
    }else{
      input='<input data-field="'+id+'" type="'+(type==='number'?'number':'text')+'" value="'+esc(value)+'" autocomplete="off">';
    }
    return '<label class="'+(type==='json'?'cc-wide':'')+'"><span>'+title+caption+'</span>'+input+'</label>';
  }
  const html=Object.entries(config).filter(([key])=>key!=='channel')
    .map(([key,value])=>render(value,config,key,[key])).join('');
  function read(form){
    for(const el of form.querySelectorAll('[data-field]')){
      const {parent,key,type,path}=fields[el.dataset.field];
      const raw=el.value.trim();
      if(type==='json'){
        try{parent[key]=JSON.parse(raw);}catch{el.focus();throw Error(path+' 的 JSON 格式无效');}
      }else if(type==='boolean')parent[key]=raw==='true';
      else if(type==='number'){
        if(!raw||!Number.isFinite(Number(raw)))throw Error(path+' 需要数值');
        parent[key]=Number(raw);
      }else parent[key]=raw;
    }
    return config;
  }
  return {html,arrays,read};
}

export async function renderCenter(ui){
  const {api,esc:e,role,root,signal,tabState={}}=ui;
  const get=()=>api(endpoint,{signal});
  let model=await get();
  if(signal?.aborted)return;
  const editable=role==='admin'&&!model.demo;
  const channels=()=>model.channels.filter(r=>platforms.some(p=>p.channels.includes(r.channel)));
  if(!channels().length){root.innerHTML='<p class="empty">没有可用的连接通道。</p>';return;}
  let selected,dirty=false,advanced=false,editor,config,version,submitting=false,timer,liveTimer,requestId=0,lastCheckedAt=Date.now();
  const liveSources=()=>Array.isArray(model.live_sources)?model.live_sources:[];
  const liveFor=ch=>liveSources().find(s=>s&&s.channel===ch);
  const liveStateText=s=>s?.state||(s?.ok?'已同步':'读取失败');
  const liveTone=s=>!s||s.state==='读取失败'? 'error':s.state==='更新延迟'||!s.ok?'warn':'ok';
  const hasLiveData=s=>Boolean(s&&s.state!=='读取失败'&&(s.ok||Number(s.count)>0));
  const isConnected=item=>Boolean(item.configured||hasLiveData(liveFor(item.channel)));
  const formatCount=s=>s&&s.count!==null&&s.count!==undefined&&s.count!==''?e(String(s.count))+(s.unit?' '+e(s.unit):''):'—';
  const requested=ui.params?.get('channel')||tabState.channel;
  selected=channels().find(c=>c.channel===requested)?.channel
    ||liveSources().find(s=>s&&s.state!=='读取失败'&&Number(s.count)>0&&channels().some(c=>c.channel===s.channel))?.channel
    ||liveSources().find(s=>hasLiveData(s)&&channels().some(c=>c.channel===s.channel))?.channel
    ||channels().find(c=>c.configured)?.channel
    ||channels()[0].channel;
  const current=()=>channels().find(c=>c.channel===selected);
  const choices=p=>p.channels.map(key=>channels().find(c=>c.channel===key)).filter(Boolean);
  const isAuth=()=>authChannels.includes(selected);
  const isDaily=()=>selected==='qianchuan_mcp';
  const isJack=()=>selected==='jackyun_auth'||platforms[0].channels.includes(selected);
  const dateDefault=()=>spend.has(selected)?dayBefore(model.today):model.today;
  const q=sel=>root.querySelector(sel);
  const notice=(msg,error=false)=>{
    const output=q('.cc-notice');
    if(output){output.textContent=msg;output.classList.toggle('cc-error',error);}
    if(error)ui.toast(msg,'error');
  };
  const gated=()=>!editable||submitting||current().busy||dirty||version!==current().version||!current().configured;
  const canSync=day=>current().preview_days?.includes(day);
  const safeDay=day=>realtime.has(selected)?model.today:day;
  const runs=()=>model.runs.filter(r=>r.channel===selected);
  const stateName=c=>{
    if(c.busy)return '运行中';
    const s=liveFor(c.channel);
    if(!c.configured)return s?liveStateText(s):'未配置';
    if(isAuth())return '凭证已保存';
    if(c.interval)return '定时运行';
    if(s)return liveStateText(s);
    return c.previewed?'已预览':'待预览';
  };
  function choose(channel){
    if(channel===selected||submitting)return;
    if(dirty&&!confirm('放弃本通道未保存的修改并切换？'))return;
    selected=channel;tabState.channel=channel;paint();
  }
  function drawFields(){
    if(isDaily()&&!advanced){
      const ids=config.account_ids;
      q('[data-editor]').innerHTML='<label>采集范围<select name="scope"><option value="ids">指定投放账户</option>'+
        '<option value="all"'+(!ids.length?' selected':'')+'>ERP 已绑定的全部千川账户（含后续新增）</option></select></label>'+
        '<label>千川投放账户 ID（每行一个）<textarea rows="5" name="ids" spellcheck="false"'+disabled(!ids.length)+'>'+
        e(ids.join('\n'))+'</textarea></label><p>指定范围最多 50 户。全部已绑定账户最多 200 户，每批最多 50 户，全部成功后统一写入核对区。仅查询已结束的北京时间自然日。请填写方舟投放账户 ID，勿填代理商或店铺 ID。</p>';
      q('[data-toggle]').textContent='高级 JSON';
      return;
    }
    editor=fieldEditor(config,e);
    q('[data-editor]').innerHTML=advanced?
      '<label class="cc-raw">配置 JSON（不含凭证）<textarea rows="14" spellcheck="false">'+e(JSON.stringify(config,null,2))+'</textarea></label>':
      '<div class="cc-fields">'+editor.html+'</div>';
    q('[data-toggle]').textContent=advanced?'返回字段编辑':'高级 JSON';
  }
  function readFields(saving=false){
    if(advanced){
      let value;
      try{value=JSON.parse(q('.cc-raw textarea').value);}
      catch{throw Error('请检查配置 JSON 的括号、引号和逗号');}
      if(!value || value.channel!==selected)throw Error('配置的 channel 必须为 '+selected);
      config=value;
    }else if(isDaily()){
      const all=q('[name=scope]').value==='all';
      const ids=all?[]:q('[name=ids]').value.trim().split(/[\s,，]+/);
      config={channel:selected,account_ids:ids};
    }else config=editor.read(q('[data-editor]'));
    if(isDaily()){
      const ids=config.account_ids;
      if(!Array.isArray(ids)||ids.length>50||ids.some(id=>typeof id!=='string'||(saving||id)&&!/^\d+$/.test(id))||new Set(ids).size!==ids.length)
        throw Error('请填写最多 50 个不重复的投放账户 ID。JSON 中请将每个数字 ID 写成字符串。');
    }
    return config;
  }
  function credential(){
    if(selected==='ocean_mcp'){
      const value=q('[name=mcp]').value.trim();
      try{
        const parsed=JSON.parse(value);
        if(parsed&&typeof parsed==='object'&&!Array.isArray(parsed))return value;
      }catch{/* Do not echo JSON parse errors containing secrets. */}
      throw Error('请粘贴官方生成的单个 MCP 客户端 JSON 配置');
    }
    if(isJack()){
      const app_key=q('[name=app_key]').value.trim();
      const app_secret=q('[name=app_secret]').value.trim();
      if(Boolean(app_key)!==Boolean(app_secret))throw Error('应用 Key 和 Secret 需要同时填写');
      return app_key?JSON.stringify({app_key,app_secret}):'';
    }
    return q('[name=token]').value.trim();
  }
  function applyGates(){
    if(!editable)return;
    const blocked=gated(), c=current(), stale=version!==c.version;
    const day=isAuth()?model.today:q('[name=day]').value;
    const badDay=!day||day>dateDefault();
    if(isDaily())q('[data-daily]').disabled=badDay||submitting||current().busy;
    q('[data-op=test]').disabled=blocked||badDay;
    if(!isAuth()){
      q('[data-op=preview]').disabled=blocked||badDay;
      q('[data-op=sync]').disabled=blocked||badDay||!canSync(day);
      q('[data-op=schedule]').disabled=blocked||(!c.previewed&&q('[name=interval]').value!=='0');
    }
    q('[data-op=save]').disabled=submitting||c.busy||stale||(isAuth()&&!dirty);
    q('[data-op=clear]').disabled=submitting||!c.configured||c.busy||stale;
    q('.cc-hint').textContent=stale?'配置已变更，请重新载入后核对。':dirty?'修改尚未保存，请先保存。':
      c.busy?'任务运行中，下方记录将自动更新。':
      !c.configured?(liveFor(selected)?'当前由独立定时任务采集快照；如需在本页手动执行，请先保存通道配置。':'请先保存通道配置。'):
      isAuth()?'保存后不会自动调用。测试结果请查看下方运行记录。':
      canSync(day)?'所选日期预览通过，可同步入库。':'请先预览所选日期，核对结果后再同步。';
    for(const b of root.querySelectorAll('[data-retry]')){
      const r=runs().find(item=>String(item.id)===b.dataset.retry);
      b.disabled=blocked||!r||(r.action==='sync'&&!canSync(safeDay(r.day)));
    }
  }
  async function showDaily(){
    const output=q('[data-reconciliation]'),day=q('[name=day]').value;
    if(!day||day>dateDefault())throw Error('请选择昨日或更早的业务日期');
    const pending=document.createElement('p');
    pending.textContent='正在查询已同步数据…';
    output.replaceChildren(pending);
    try{
      const {rows}=await api(endpoint+'?daily='+encodeURIComponent(day),{signal});
      if(signal?.aborted||!pending.isConnected)return;
      if(!rows.length){pending.textContent=day+' 暂无已同步数据，请先预览并同步。';return;}
      const total=rows.reduce((sum,r)=>sum+r.cost_cents,0);
      output.innerHTML='<p>'+e(day)+' · '+rows.length+' 个账户 · 全域合计 '+e(ui.money(total))+'</p>'+
        '<div class="table-wrap"><table><thead><tr><th>客户</th><th>千川投放账户 ID</th><th>全域消耗</th><th>ERP 账本</th><th>差额（全域减账本）</th></tr></thead><tbody>'+
        rows.map(r=>'<tr><td>'+e(r.customer)+'</td><td>'+e(r.advertiser_id)+'</td><td>'+e(ui.money(r.cost_cents))+
          '</td><td>'+(r.ledger_cents==null?'暂无账本记录':e(ui.money(r.ledger_cents)))+'</td><td>'+e(ui.money(r.difference_cents))+'</td></tr>').join('')+
        '</tbody></table></div><p>账本可能包含其他投放类型，差额仅供核对。</p>';
    }catch(error){
      if(pending.isConnected&&!signal?.aborted){pending.remove();throw error;}
    }
  }
  const navHtml=platform=>platforms.filter(p=>choices(p).length).map(p=>
    '<button type="button" data-channel="'+e((choices(p).find(isConnected)||choices(p)[0]).channel)+'" aria-pressed="'+(platform===p)+'">'+e(p.name)+
    '<span>'+choices(p).filter(isConnected).length+' / '+choices(p).length+'</span></button>').join('');
  const channelsHtml=platform=>choices(platform).map(item=>{
    const s=liveFor(item.channel);
    return '<button type="button" data-channel="'+e(item.channel)+'" aria-pressed="'+(selected===item.channel)+'">'+
      '<i class="'+(isConnected(item)?'cc-linked':'')+'"></i>'+e(item.name)+
      (s?'<small class="cc-ch-state" data-live-tone="'+liveTone(s)+'">'+e(liveStateText(s))+'</small>':'')+
      '</button>';
  }).join('');
  function drawLiveSources(){
    const host=q('[data-live-sources]');
    if(!host)return;
    const sources=liveSources();
    const note='检测已同步的数据，刷新不消耗上游查询次数'+(role!=='admin'?' · 页面可见时每 60 秒自动检测':'');
    if(!sources.length){
      host.innerHTML='<section class="cc-card cc-live" aria-label="实际数据源"><div class="cc-between cc-live-head">'+
        '<h3>实际数据源</h3><small class="cc-live-note">'+e(note)+'</small></div>'+
        '<p class="cc-empty">暂无已接入的独立定时数据源。</p></section>';
      return;
    }
    const items=sources.map(s=>{
      const ch=channels().find(item=>item.channel===s.channel);
      const tone=liveTone(s);
      const title=e(s.name||ch?.name||s.channel);
      const body='<div class="cc-live-top"><strong>'+title+'</strong>'+
        '<span class="cc-live-badge" data-live-tone="'+tone+'">'+e(liveStateText(s))+'</span></div>'+
        '<div class="cc-live-metrics">'+
        '<span><small>数据截至</small><strong>'+e(s.as_of||'—')+'</strong></span>'+
        '<span><small>数量</small><strong>'+formatCount(s)+'</strong></span>'+
        '<span><small>检测时间</small><strong>'+e(s.checked_at||'—')+'</strong></span>'+
        '</div>';
      return ch?'<button type="button" class="cc-live-item" data-channel="'+e(s.channel)+'" data-live-tone="'+tone+
        '" aria-current="'+(selected===s.channel?'true':'false')+'">'+body+'</button>':
        '<div class="cc-live-item" data-live-tone="'+tone+'">'+body+'</div>';
    }).join('');
    host.innerHTML='<section class="cc-card cc-live" aria-label="实际数据源"><div class="cc-between cc-live-head">'+
      '<h3>实际数据源</h3><small class="cc-live-note">'+e(note)+'</small></div>'+
      '<div class="cc-live-list">'+items+'</div></section>';
  }
  function update(){
    const c=current(), history=runs(), s=liveFor(c.channel);
    const platform=platforms.find(p=>p.channels.includes(selected));
    const navEl=q('.cc-nav nav');
    if(navEl)navEl.innerHTML=navHtml(platform);
    const chEl=q('.cc-channels');
    if(chEl)chEl.innerHTML=channelsHtml(platform);
    drawLiveSources();
    const liveChannelHost=q('[data-live-channel]');
    if(liveChannelHost){
      if(s){
        const tone=liveTone(s);
        liveChannelHost.innerHTML='<div class="cc-live-channel" data-live-tone="'+tone+'">'+
          '<span class="cc-live-badge" data-live-tone="'+tone+'">'+e(liveStateText(s))+'</span>'+
          '<span>独立采集任务</span>'+
          (s.attempted_at?'<span>上次尝试 '+e(s.attempted_at)+'</span>':'')+
          (s.hot_check?'<span>锁定量复核 '+e(s.hot_check.attempted_at)+' · '+e(s.hot_check.checked_barcodes)+'/'+
            e(s.hot_check.total_barcodes)+' 个活跃条码 '+e(s.hot_check.reason||'')+'</span>':'')+
          '<span>数据截至 <strong>'+e(s.as_of||'—')+'</strong></span>'+
          '<span>数量 <strong>'+formatCount(s)+'</strong></span>'+
          '<span>检测时间 <strong>'+e(s.checked_at||'—')+'</strong></span></div>';
      }else liveChannelHost.replaceChildren();
    }
    if(editable&&isDaily()){
      const check=model.qianchuan_check;
      q('[data-check]').innerHTML=!check?'': '<h3>最近一次账户核对 · '+e(check.day)+'</h3>'+
        '<div class="table-wrap"><table><thead><tr><th>投放 ID</th><th>平台开户主体</th><th>ERP 客户</th><th>核对结果</th></tr></thead><tbody>'+
        check.rows.map(r=>'<tr><td>'+e(r.advertiser_id)+'</td><td>'+e(r.company)+'</td><td>'+e(r.customer||'未绑定')+'</td><td>'+
          (r.matched?'一致':'需人工核实')+'</td></tr>').join('')+'</tbody></table></div>';
    }
    if(editable&&isDaily()&&c.busy)q('[data-reconciliation]').replaceChildren();
    const host=q('.cc-log');
    q('.cc-status').textContent=stateName(c);
    const schedText=isAuth()?'仅手动测试':c.interval?'每 '+c.interval+' 分钟'+(s?' · 另有独立定时':''):s?'独立定时快照':'定时已关';
    q('.cc-version').textContent='配置版本 '+c.version+' · '+schedText;
    host.innerHTML=history.length?'<div class="table-wrap"><table><thead><tr><th>任务 / 发起时间（北京）</th>'+
      '<th>操作 / 业务日</th><th>经办人</th><th>状态</th><th>结果</th><th>结束时间（北京）</th><th>操作</th></tr></thead><tbody>'+
      history.map(r=>{
        const retry=editable&&!isAuth()&&r.state==='failed'&&['test','preview','sync'].includes(r.action);
        return '<tr><td>#'+e(r.id)+'<small>'+e(stamp(r.created_at))+'</small></td><td>'+e(actions[r.action]||r.action)+
          '<small>'+e(r.day||'—')+'</small></td><td>'+e(r.actor)+'</td><td><strong data-state="'+e(r.state)+'">'+e(states[r.state]||r.state)+
          '</strong></td><td class="cc-result">'+e(r.message||'—')+'</td><td>'+e(stamp(r.finished_at))+'</td><td>'+
          (retry?'<button type="button" data-retry="'+e(r.id)+'">重试</button>':'—')+'</td></tr>';
      }).join('')+'</tbody></table></div>':s?
      '<p class="cc-empty">该通道由独立任务采集。最新结果见上方数据源，<a href="#jobs">查看全部采集任务</a>。</p>':
      '<p class="cc-empty">最近 50 条任务中暂无此通道记录。</p>';
    applyGates();
  }
  function authPanel(secretInput){
    const help=isJack()?
      '仅填写已订阅查询接口的吉客云应用凭证。订单、库存和应付通道未单独保存凭证时，使用此共享授权。保存或清除会暂停依赖通道的定时任务，需重新预览。清除后不会自动切换账套。':
      '前往 <a href="https://open.oceanengine.com/mcp" target="_blank" rel="noopener noreferrer">巨量引擎官方 MCP 授权页 ↗</a>，仅勾选所需账户和只读权限。若无法限定权限，请暂停授权。将官方生成的单个客户端 JSON 配置粘贴到下方。';
    return '<div class="cc-grid"><section class="cc-card cc-config"><h3>云端凭证</h3><p>'+help+'</p>'+
      '<div class="cc-fields cc-secret">'+(isJack()?secretInput('app_key','应用 Key')+secretInput('app_secret','应用 Secret'):
      '<div class="cc-wide">'+secretInput('mcp','MCP 客户端配置 JSON')+'</div>')+'</div>'+
      '<p>凭证保存后不回显。清除本地配置不会撤销平台授权。</p>'+
      '<div class="cc-between cc-bottom"><button type="button" data-op="clear">清除凭证</button>'+
      '<button type="button" class="primary" data-op="save">保存凭证</button></div></section>'+
      '<div class="cc-side"><section class="cc-card"><h3>只读验证</h3><p>'+testScope()+'</p>'+
      '<button type="button" data-op="test">测试连接</button><p class="cc-hint" role="status"></p></section></div></div>';
  }
  function testScope(){
    return isJack()?'查询当天 2 分钟内的库存变动，最多返回 1 条，每次测试使用 1 次查询额度。':
      '只进行 MCP 握手和工具发现，不调用业务工具，也不验证账户或报表权限。';
  }
  function paint(){
    dirty=false;advanced=false;
    const c=current(),platform=platforms.find(p=>p.channels.includes(selected));
    const live=realtime.has(selected);
    version=c.version;
    config=clone(c.config||{channel:selected,...templates[selected]});
    const status=c.has_secret?'已配置，留空沿用原凭证':isJack()?'留空优先使用吉客云共享授权，未配置时使用服务端 CLI':isDaily()?'请填写千川 MCP 的 API Key':'请填写平台访问令牌';
    const secretInput=(name,label)=>'<label>'+label+'<input name="'+name+'" type="password" autocomplete="new-password" placeholder="不回显已保存凭证"></label>';
    root.innerHTML='<div class="cc-home"><style>'+
      '.cc-home .cc-live{margin-bottom:12px}'+
      '.cc-home .cc-live-head{gap:8px;flex-wrap:wrap;margin-bottom:8px}'+
      '.cc-home .cc-live-head h3{margin:0}'+
      '.cc-home .cc-live-note{color:#166534;opacity:.85}'+
      '.cc-home .cc-live-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}'+
      '.cc-home .cc-live-item{appearance:none;display:flex;flex-direction:column;gap:8px;width:100%;padding:10px 12px;border-radius:10px;border:1px solid rgba(22,163,74,.22);background:rgba(22,163,74,.05);color:inherit;font:inherit;text-align:left;cursor:pointer;transition:border-color .15s,background-color .15s}'+
      '.cc-home div.cc-live-item{cursor:default}'+
      '.cc-home button.cc-live-item:hover,.cc-home button.cc-live-item[aria-current="true"]{border-color:rgba(22,163,74,.55);background:rgba(22,163,74,.11)}'+
      '.cc-home .cc-live-item[data-live-tone="warn"]{border-color:rgba(217,119,6,.3);background:rgba(217,119,6,.06)}'+
      '.cc-home .cc-live-item[data-live-tone="error"]{border-color:rgba(220,38,38,.28);background:rgba(220,38,38,.05)}'+
      '.cc-home .cc-live-top{display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%}'+
      '.cc-home .cc-live-badge,.cc-home .cc-ch-state{display:inline-flex;align-items:center;padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600;line-height:1.4;background:rgba(22,163,74,.14);color:#15803d;white-space:normal}'+
      '.cc-home .cc-ch-state{margin-left:6px;padding:1px 6px;font-size:11px}'+
      '.cc-home [data-live-tone="warn"].cc-live-badge,.cc-home [data-live-tone="warn"].cc-ch-state{background:rgba(217,119,6,.15);color:#b45309}'+
      '.cc-home [data-live-tone="error"].cc-live-badge,.cc-home [data-live-tone="error"].cc-ch-state{background:rgba(220,38,38,.12);color:#b91c1c}'+
      '.cc-home .cc-live-metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(90px,1fr));gap:8px;width:100%}'+
      '.cc-home .cc-live-metrics span{display:flex;flex-direction:column;gap:2px;min-width:0}'+
      '.cc-home .cc-live-metrics small{font-size:11px;opacity:.72}'+
      '.cc-home .cc-live-metrics strong{font-size:13px;font-weight:600;word-break:break-word}'+
      '.cc-home .cc-live-channel{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin:8px 0 4px;padding:8px 12px;border-radius:8px;border:1px solid rgba(22,163,74,.22);background:rgba(22,163,74,.05);font-size:13px}'+
      '.cc-home .cc-live-channel[data-live-tone="warn"]{border-color:rgba(217,119,6,.3);background:rgba(217,119,6,.06)}'+
      '.cc-home .cc-live-channel[data-live-tone="error"]{border-color:rgba(220,38,38,.28);background:rgba(220,38,38,.05)}'+
      '</style><div class="cc-nav"><nav aria-label="接入平台"></nav>'+
      '<div class="cc-inline"><button type="button" data-reload>重新载入</button></div></div>'+
      '<div data-live-sources></div>'+
      '<nav class="cc-channels" aria-label="业务通道"></nav>'+
      '<div class="cc-summary"><h2>'+e(c.name)+'</h2><span class="cc-status"></span><span class="cc-version"></span></div>'+
      '<div data-live-channel></div>'+
      '<p class="cc-notice" role="status" aria-live="polite"></p>'+
      (editable?isAuth()?authPanel(secretInput):'<div class="cc-grid"><section class="cc-card cc-config"><div class="cc-between"><h3>授权与字段映射</h3>'+
      '<button type="button" data-toggle>高级 JSON</button></div><p>'+status+'</p><div class="cc-fields cc-secret">'+
      (isJack()?secretInput('app_key','应用 Key')+secretInput('app_secret','应用 Secret'):'<div class="cc-wide">'+secretInput('token',isDaily()?'千川 MCP API Key':'访问令牌 Access Token')+'</div>')+
      '</div><p>凭证仅填在授权栏。'+(isDaily()?'仅读取全域投放消耗，暂存用于对账，不改写账本、合格消耗或返点。':'请用真实账套、平台编号和字段替换示例。')+'</p>'+
      '<div data-editor></div><div class="cc-between cc-bottom"><button type="button" data-op="clear">清除配置</button>'+
      '<button type="button" class="primary" data-op="save">保存配置</button></div></section>'+
      '<div class="cc-side"><section class="cc-card"><div class="cc-between"><h3>手动任务</h3><button type="button" data-op="test">测试连接</button></div>'+
      '<label>'+(live?'实时采集日':'业务日期 · 支持单日补采')+'<input type="date" name="day" max="'+e(dateDefault())+'" value="'+e(dateDefault())+'"'+disabled(live)+'></label>'+
      '<p>'+(live?'只采集当前快照，无法回补历史。':spend.has(selected)?'消耗默认取北京时间昨日。':'按北京时间选择采集日期。')+'</p>'+
      '<div class="cc-pair"><button type="button" data-op="preview">预览数据</button><button type="button" class="primary" data-op="sync">立即同步</button></div>'+
      '<p class="cc-hint" role="status"></p></section>'+
      '<section class="cc-card"><h3>定时同步</h3><label>执行间隔<select name="interval">'+intervals.map(([v,text])=>
      '<option value="'+v+'"'+(c.interval===v?' selected':'')+'>'+text+'</option>').join('')+'</select></label>'+
      '<p>订单和应付每天先复核昨日，再采集今日。消耗取昨日，余额和库存取实时快照。修改配置后需重新预览并开启。</p>'+
      '<button type="button" data-op="schedule">应用定时设置</button></section></div></div>':
      '<p class="cc-readonly">'+(model.demo?'演示环境仅展示状态和历史，不连接真实平台。':'当前岗位仅可查看通道状态与任务记录。')+'</p>')+
      (editable&&isDaily()?'<section class="cc-card"><div class="cc-between"><h3>千川全域对账</h3><a class="btn secondary" href="#reconcile">核对与更正</a><button type="button" data-daily>查询所选日已同步数据</button></div>'+
        '<div data-check></div><div data-reconciliation aria-live="polite"></div></section>':'')+
      '<section class="cc-card"><div class="cc-between"><h3>运行记录</h3><small>按通道筛选最近 50 条任务</small></div><div class="cc-log"></div></section></div>';
    if(editable&&!isAuth())drawFields();
    update();
  }

  const isVisible=()=>typeof document==='undefined'||document.visibilityState!=='hidden';
  function scheduleLive(){
    clearTimeout(liveTimer);
    if(role==='admin'||signal?.aborted||!isVisible())return;
    const wait=Math.max(0,60000-(Date.now()-lastCheckedAt));
    liveTimer=setTimeout(async()=>{
      if(role==='admin'||signal?.aborted||!isVisible())return;
      try{
        await reload(false);
      }catch{
        lastCheckedAt=Date.now();
        if(!signal?.aborted)notice('自动检测失败，当前仍显示上次结果，请重新载入。',true);
        scheduleLive();
      }
    },wait);
  }
  function onVisibility(){
    if(signal?.aborted)return;
    if(isVisible())scheduleLive();
    else clearTimeout(liveTimer);
  }
  function schedulePoll(){
    clearTimeout(timer);
    if(!signal?.aborted&&model.channels.some(c=>c.busy))
      timer=setTimeout(()=>reload(false).catch(err=>{
        if(!signal?.aborted){notice('任务状态更新失败：'+err.message,true);schedulePoll();}
      }),3000);
  }
  async function reload(reset){
    const id=++requestId;
    const latest=await get();
    if(signal?.aborted||requestId!==id)return;
    model=latest;
    lastCheckedAt=Date.now();
    if(reset)paint();else update();
    schedulePoll();
    scheduleLive();
  }
  async function submit(action,retry){
    if(!editable||submitting||current().busy||version!==current().version)return;
    const c=current();
    const data={action,channel:selected,version};
    const reset=['save','clear','schedule'].includes(action);
    if(isAuth()&&!['save','clear','test'].includes(action))return;
    if(isAuth()&&action==='save'){
      data.config={channel:selected};
      data.secret=credential();
      if(!data.secret)throw Error('请填写完整的应用凭证');
      if(c.configured&&!confirm('确认替换「'+c.name+'」的云端凭证？'))return;
    }else if(action==='save'){
      data.config=readFields(true);data.secret=credential();data.interval=0;
      if(c.interval&&!confirm('保存会关闭本通道定时任务，需要重新预览并开启。继续保存？'))return;
    }else if(action==='clear'){
      if(!confirm(isAuth()?'确认清除「'+c.name+'」云端凭证？使用该凭证的通道可能受影响。':'清除「'+c.name+'」配置及凭证并停止定时任务？此操作无法撤销。'))return;
    }else if(gated())return;
    else if(isAuth()){
      if(!confirm(testScope()+'确认测试？'))return;
      data.day=model.today;
    }
    else if(action==='schedule'){
      data.interval=Number(q('[name=interval]').value);
      if(data.interval&&!confirm('确认每 '+data.interval+' 分钟自动同步「'+c.name+'」并入库？'))return;
    }else{
      data.day=safeDay(retry?.day||q('[name=day]').value);
      if(!data.day||data.day>dateDefault())throw Error('请选择有效的业务日期');
      if(action==='sync'&&!canSync(data.day))throw Error('该日期尚未预览，请先预览');
      if((retry||action==='sync')&&!confirm((retry?'使用当前配置重试任务 #'+retry.id+'。':'')+
        '确认对「'+c.name+'」执行'+actions[action]+'（'+data.day+'）'+(action==='sync'?'并写入 ERP':'')+'？'))return;
    }
    submitting=true;requestId++;clearTimeout(timer);
    const controls=root.querySelectorAll('.cc-home :is(input,select,textarea,button):not(:disabled)');
    controls.forEach(el=>el.disabled=true);
    notice('正在提交…');
    try{
      const result=await api(endpoint,{method:'POST',body:data});
      if(signal?.aborted)return;
      if(reset)for(const item of root.querySelectorAll('.cc-secret input'))item.value='';
      try{await reload(reset);}
      catch{
        // Do not silently repeat a POST if only the following status read failed.
        if(!signal?.aborted)notice('已提交，状态暂不可用。请重新载入核对任务。',true);
        return;
      }
      if(!signal?.aborted)notice(reset?'已'+actions[action]:'任务 #'+result.id+' 已提交，请在运行记录核对结果。');
    }finally{
      submitting=false;
      controls.forEach(el=>el.disabled=false);
      if(!signal?.aborted){applyGates();schedulePoll();}
    }
  }
  root.oninput=ev=>{
    if(ev.target.closest('.cc-config'))dirty=true;
    if(editable&&isDaily()&&ev.target.name==='day')q('[data-reconciliation]').replaceChildren();
    applyGates();
  };
  root.onchange=ev=>{
    if(editable&&isDaily()&&ev.target.name==='scope')q('[name=ids]').disabled=ev.target.value==='all';
    applyGates();
  };
  root.onclick=async ev=>{
    const button=ev.target.closest('button');
    if(!button||submitting||button.disabled)return;
    const d=button.dataset;
    try{
      if(d.channel){
        if(button.closest('.cc-nav')&&button.getAttribute('aria-pressed')==='true')return;
        choose(d.channel);
      }else if('reload' in d){
        if(!dirty||confirm('重新载入会放弃未保存的修改，是否继续？'))await reload(true);
      }else if(editable){
        if('daily' in d&&isDaily())await showDaily();
        else if('toggle' in d){
          readFields();advanced=!advanced;drawFields();
        }else if('array' in d){
          readFields();
          const list=editor.arrays[Number(d.array)];
          if(d.delta==='1')list.push(typeof list[0]==='object'?clone(list[0]):'');
          else if(list.length>1)list.pop();
          dirty=true;drawFields();applyGates();
        }else if(d.op)await submit(d.op);
        else if(d.retry){
          const run=runs().find(r=>String(r.id)===d.retry);
          if(run?.state==='failed')await submit(run.action,run);
        }
      }
    }catch(error){if(!signal?.aborted)notice(error.message,true);}
  };
  if(role!=='admin'&&typeof document!=='undefined')document.addEventListener('visibilitychange',onVisibility);
  signal?.addEventListener('abort',()=>{
    clearTimeout(timer);
    clearTimeout(liveTimer);
    if(typeof document!=='undefined')document.removeEventListener('visibilitychange',onVisibility);
    for(const item of root.querySelectorAll('.cc-secret input'))item.value='';
  },{once:true});
  paint();schedulePoll();scheduleLive();
}
