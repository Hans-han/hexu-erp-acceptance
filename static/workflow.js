import {columnClasses} from './table-columns.js';
// Pilot workflows share the ERP's session, error handling and transaction endpoints.
export async function renderWorkflow(page,ui,offsets={pending:0,history:0}) {
  const {api,esc,root,role,money}=ui;
  const operations=['admin','editor','operations'].includes(role);
  const finance=['admin','editor','finance'].includes(role);
  const today=new Date(Date.now()+8*3600000).toISOString().slice(0,10);
  const panel=(name,html)=>'<section class="panel"><div class="panel-head"><h2>'+esc(name)+'</h2></div>'+html+'</section>';
  const table=(headers,rows)=>{const classes=columnClasses(headers); return rows.length?'<div class="table-wrap"><table><thead><tr>'+headers.map((h,i)=>'<th'+classes[i]+'>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map((v,i)=>'<td'+classes[i]+'>'+esc(v??'—')+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>':'<p class="muted">暂无记录</p>';};
  const select=(key,label,options)=>'<label>'+esc(label)+'<select required name="'+key+'">'+options.map(([id,name])=>'<option value="'+esc(id)+'">'+esc(name)+'</option>').join('')+'</select></label>';
  const input=(key,label,type='text',value='',attrs='required')=>'<label>'+esc(label)+'<input name="'+key+'" type="'+type+'" value="'+esc(value)+'" '+attrs+'></label>';
  const form=(path,fields,title)=>'<form class="stack" data-path="'+path+'"><div class="form-grid">'+fields+'</div><div><button class="btn primary">'+esc(title)+'</button></div><span role="status" aria-live="polite"></span></form>';
  const qty=(key,label,min=0,val='')=>input(key,label,'number',val,'required step="1" min="'+min+'"');
  const date=(key,label)=>input(key,label,'date',today);
  const amount=()=>input('yuan','金额（元）','number','','required step="0.01" min="0.01"');
  const beijing=stamp=>new Date(stamp).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
  let parts=[];
  if(page==='fulfillment'){
    const [pending,history,limits,groups,tasks,corrections]=await Promise.all(
      ['trade/claims?offset='+offsets.pending,'trade/claims?history=1&offset='+offsets.history,'trade/quotas','trade/groups','jobs/group-schedules','trade/dispatch-reversals'].map(p=>api('/api/'+p)));
    const g=groups.rows.map(x=>[x.code,x.code+' · '+x.name]);
    const queue=pending.rows.map(r=>panel(r.order_no+' / '+r.line_no,
      '<p>'+esc([r.shop,r.sku,r.qty+' 件',r.warehouse,r.ordered_on].join(' · '))+'</p>'+
      (operations&&r.candidates.length?form('trade/claims',input('source_id','','hidden',r.source_id)+select('group_code','归入团号',r.candidates.map(v=>[v,v])),'确认归团'):
        '<p class="muted">'+(r.candidates.length?'等待运营认领':'没有匹配店铺、仓库及日期的已配置团，请核对团档案和来源映射。')+'</p>'))).join('');
    const pager=(key,data)=>['上一页','下一页'].map((label,i)=>{
      const offset=i?data.next_offset:offsets[key]-50;
      return offset!=null&&offset>=0?'<button class="btn" data-queue="'+key+'" data-offset="'+offset+'">'+label+'</button>':'';
    }).join('');
    parts.push(panel('待认领订单',(queue||'<p class="muted">暂无待认领订单</p>')+pager('pending',pending)),
      panel('已认领记录',table(['订单','行号','团号','经办人','记录时间（北京时间）'],history.rows.map(r=>[r.order_no,r.line_no,r.assigned_group,r.actor,beijing(r.assigned_at.replace(' ','T')+'Z')]))+pager('history',history)));
    const items=groups.rows.flatMap(r=>r.items.map(i=>[JSON.stringify([r.code,i.sku]),r.code+' · '+i.sku]));
    parts.push(panel('团配额',table(['团号','SKU','额度','剩余'],limits.rows.map(r=>[r.group_code,r.sku,r.capacity,r.remaining]))+
      (operations&&items.length?form('trade/quotas',select('item','团与 SKU',items)+qty('capacity','可接总件数'),'保存硬配额'):'')));
    parts.push(panel('分团账期导出',table(['团号','首期开始','周期','北京时间','下期开始','启用'],tasks.rows.map(r=>[r.group_code,r.first_day,r.cadence==='month'?'自然月':r.period_days+' 天'+(r.cadence==='once'?'（一次）':''),r.at_time,r.next_start,r.enabled?'是':'否']))+
      (operations&&g.length?form('jobs/group-schedules',select('group_code','团号',g)+select('cadence','周期',[['days','按固定天数循环'],['month','按自然月'],['once','只执行一次']])+date('first_day','首个账期开始')+qty('period_days','每期天数（自然月自动计算）',1,7)+input('at_time','期末次日出报时间','time','09:00')+select('enabled','任务状态',[['1','启用'],['0','停用']]),'保存账期任务'):'')));
    parts.push(panel('误记发货撤销',table(['订单行 ID','撤销编号','日期','原因','经办人'],corrections.rows.map(r=>[r.order_id,r.ref,r.occurred_on,r.reason,r.actor]))+
      (finance?form('trade/dispatch-reversals',qty('order_id','订单行 ID',1)+input('ref','撤销编号')+date('occurred_on','撤销日期')+input('reason','原因')+'<label><input type="checkbox" required name="confirmed_unshipped">已核实货物从未实际出库</label>','登记撤销'):'')));
  }else if(page==='cashdesk'){
    const [ledger,accounts,groups]=await Promise.all(['ads/deposits','ads/accounts','trade/groups'].map(p=>api('/api/'+p)));
    const clients=[...new Set([...accounts.map(r=>r.client),...groups.rows.map(r=>r.client)])].sort();
    parts.push(panel('客户预存流水',table(['银行流水','客户','广告账户','到账日','到账金额','未分配'],ledger.rows.map(r=>[r.ref,r.client,r.account_id,r.received_on,money(r.amount),money(r.remaining)]))+
      (finance&&clients.length?form('ads/deposits',input('ref','银行流水号')+select('client','客户',clients.map(v=>[v,v]))+input('account_id','限定广告账户（选填）','text','','')+date('received_on','到账日')+amount(),'登记到账'):'')));
    parts.push(panel('预存分配记录',table(['分配流水','原预存流水','用途','对象编号','分配日','金额'],ledger.applications.map(r=>[r.ref,r.deposit_ref,({order:'订单',advance:'垫款',ad_funding:'广告充值'})[r.target_type],r.target,r.applied_on,money(r.amount)]))+
      (finance&&ledger.rows.some(r=>r.remaining>0)?form('ads/deposit-applications',input('ref','分配流水号')+select('deposit_ref','预存流水',ledger.rows.filter(r=>r.remaining>0).map(r=>[r.ref,r.client+' · '+r.ref+' · '+money(r.remaining)]))+select('target_type','用途',[['order','抵客户应收订单行'],['advance','归还广告垫款'],['ad_funding','登记已执行的广告充值']])+input('target','订单行 ID / 垫款单号 / 广告账户')+date('applied_on','分配日期')+amount(),'确认分配'):'')));
    const reversed=new Set(ledger.adjustments.map(r=>r.use_ref));
    const reversible=ledger.applications.filter(r=>!reversed.has(r.ref));
    const reason=input('ref','操作流水号')+date('day','业务日期')+input('reason','原因');
    parts.push(panel('预存冲正和退款',table(['流水','原预存','原分配','日期','余额变动','原因','经办人'],ledger.adjustments.map(r=>[r.ref,r.deposit_ref,r.use_ref,r.day,money(r.amount),r.reason,r.actor]))+
      (finance&&reversible.length?form('ads/deposit-adjustments',input('kind','','hidden','reverse')+
        select('original','撤销原分配',reversible.map(r=>[JSON.stringify([r.deposit_ref,r.ref]),r.ref+' · '+money(r.amount)]))+reason,'全额撤销分配'):'')+
      (finance&&ledger.rows.some(r=>r.remaining>0)?form('ads/deposit-adjustments',input('kind','','hidden','refund')+
        select('deposit_ref','退还未分配余额',ledger.rows.filter(r=>r.remaining>0).map(r=>[r.ref,r.ref+' · '+money(r.remaining)]))+amount()+reason,'登记已退款'):'')));
  }else{
    const [info, assistant]=await Promise.all([api('/api/integrations'),api('/api/assistant').catch(()=>null)]);
    const providers=(assistant?.models||[]).filter(m=>m.configured&&['deepseek','openai'].includes(m.id));
    parts.push(panel('业务助手 · 个人 API Key',
      '<p>内置查询无需密钥。使用个人 Key 时，只有你的提问和只读工具说明会发给所选服务商，费用由该 Key 的账户承担。</p>'+
      (assistant?.byok&&providers.length?'<div class="actions">'+providers.map(m=>'<button type="button" class="btn '+(m.id==='deepseek'?'primary':'secondary')+'" data-personal-key="'+m.id+'">配置 '+esc(m.label)+'</button>').join('')+'</div><p class="muted">选好服务商后粘贴密钥并确认。模型已预填，关闭助手或刷新即清除。</p>':'<p class="muted">当前账号或连接未启用自带密钥。可直接使用内置查询。</p>')));
    const active=info.sources.filter(r=>r.state!=='无运行记录');
    parts.push(panel('平台采集','<p><a class="text-link" href="#center">打开平台连接中心 →</a></p>'+(active.length?table(['来源','最近状态','数据截至或上次成功','同步进度'],active.map(r=>[r.name,r.state,r.last_success,r.watermark])):'<p>尚无采集记录</p>')),
      panel('手机与飞书','<a class="text-link" href="#mobile">扫码打开工作台 →</a><p>飞书日报 · '+esc(info.notifications.state)+'</p>'),
      panel('ERP 数据导入接口','<p>'+esc(info.machine_import?'已配置机器凭证。允许类型：'+info.kinds.join('、'):'机器凭证尚未配置')+'</p><a href="/api/openapi.json" target="_blank" rel="noopener">打开 OpenAPI 接口定义</a>'));
    if(role==='admin'){
      const {rows:staff,clients=[]}=await api('/api/staff');
      const names={admin:'管理员',editor:'通用编辑',operations:'运营',finance:'财务',viewer:'只读'};
      const targets=staff.filter(r=>r.role!=='admin').map(r=>[r.name,r.name]);
      const internal=staff.filter(r=>!['admin','customer'].includes(r.role)).map(r=>[r.name,r.name]);
      parts.push(panel('客户门户账号',clients.length?
        '<p>仅开放所选客户的订单、对账单、预存与广告余额。请核实客户全称，账号创建后不可转让。</p>'+
        form('staff/credentials',input('operation','','hidden','create')+input('kind','','hidden','customer')+
          select('client','绑定客户',[['','请选择客户'],...clients.map(c=>[c.id,'#'+c.id+' · '+c.client])])+
          input('username','新账号')+input('password','初始密码','password','','required minlength="12" maxlength="256" autocomplete="new-password"'),'创建客户账号')
          :'<p>请先在开团管理或广告账户中登记客户。</p>'));
      parts.push(panel('账号管理',form('staff/credentials',select('operation','操作',[['create','新增只读账号（原岗位范围）'],...(ui.demo?[]:[['limited','新增限定广告账号（初始无客户）']]),['reset','重置非管理员密码']])+input('username','账号')+input('password','新密码','password','','required minlength="12" maxlength="256" autocomplete="new-password"'),'保存账号')+
        (targets.length?form('staff/status',select('username','账号',targets)+select('enabled','账号状态',[['0','停用'],['1','启用']]),'更新账号状态'):'')));
      parts.push(panel('操作日志',tracePanel(input)));
      const delivery=info.notifications.recent;
      parts.push(panel('飞书送达核对',table(['报表 ID','日期','状态','尝试次数'],delivery.map(r=>[r.report_id,r.day,r.status,r.attempts]))+
        form('notifications/resolve',qty('report_id','报表 ID',1)+select('received','已人工核对群消息',[['','请选择'],['yes','已收到，确认送达'],['no','未收到，请安排补发']]),'提交核对结果')));
      parts.push(panel('岗位分配',table(['账号','岗位','绑定客户','状态'],staff.map(r=>[r.name,r.role==='customer'?'外部客户':names[r.role],r.ad_scoped?'广告客户范围已限定':r.client,r.enabled?'启用':'停用']))+(internal.length?form('staff',select('username','账号',internal)+select('role','岗位',Object.entries(names).filter(r=>r[0]!=='admin')),'保存并更新会话'):'<p class="muted">新建内部账号后可在此分配岗位。</p>')));
    }
  }
  root.innerHTML='<div class="stack">'+parts.join('')+'</div>';
  for(const button of root.querySelectorAll('[data-personal-key]'))button.onclick=()=>ui.openKey?.(button.dataset.personalKey);
  for(const button of root.querySelectorAll('[data-queue]'))button.onclick=()=>renderWorkflow(page,ui,{...offsets,[button.dataset.queue]:Number(button.dataset.offset)});
  if(page==='connections'&&role==='admin')bindTrace(ui,table,beijing);
  for(const f of root.querySelectorAll('form[data-path]'))f.onsubmit=async event=>{
    event.preventDefault();
    const body=Object.fromEntries(new FormData(f));
    const button=f.querySelector('button');button.disabled=true;
    try{
      if(body.operation==='limited'){body.operation='create';body.kind='ad_scoped';}
      if(body.original){[body.deposit_ref,body.use_ref]=JSON.parse(body.original);delete body.original;}
      if('received' in body)body.received=body.received==='yes';
      if(body.item){[body.group_code,body.sku]=JSON.parse(body.item);delete body.item;}
      for(const k of ['order_id','capacity','period_days'])if(k in body)body[k]=Number(body[k]);
      if('enabled' in body)body.enabled=body.enabled==='1';
      if('confirmed_unshipped' in body)body.confirmed_unshipped=true;
      if('yuan' in body){
        if(!/^\d{1,12}(\.\d{1,2})?$/.test(body.yuan))throw Error('请输入最多两位小数的金额');
        const [units,fen='']=body.yuan.split('.');body.amount=Number(units)*100+Number(fen.padEnd(2,'0'));delete body.yuan;
      }
      await api('/api/'+f.dataset.path,{method:'POST',body});ui.toast('已保存');await ui.refresh();
    }catch(error){f.querySelector('[role=status]').textContent=error.message;}finally{button.disabled=false;}
  };
}

const traceStatuses={ok:'成功',conflict:'冲突',rejected:'已拒绝',error:'错误',duplicate:'重复',preview:'预览',pending:'待处理'};

function tracePanel(input){
  const options=Object.entries(traceStatuses).map(([key,name])=>'<option value="'+key+'">'+name+'</option>').join('');
  return '<form id="audit-filter" class="stack">'+
    '<div class="form-grid">'+input('user','经办人','text','','autocomplete="off"')+
    input('start','开始日期（北京时间）','date','','')+input('end','结束日期（北京时间）','date','','')+
    input('q','关键词','search','','placeholder="操作、对象、请求编号"')+
    '<label>结果<select name="result"><option value="">全部结果</option>'+options+'</select></label></div>'+
    '<div class="actions"><button class="btn primary">查询</button><button type="reset" class="btn">重置</button>'+
    '<button class="btn" type="button" id="audit-export">导出筛选结果 CSV</button>'+
    '<span id="audit-status" class="muted" role="status" aria-live="polite"></span></div>'+
    '<div id="audit-results"></div><div class="actions">'+
    '<button id="audit-prev" type="button" class="btn" hidden>上一页</button>'+
    '<span id="audit-page" class="muted"></span>'+
    '<button id="audit-more" type="button" class="btn" hidden>下一页</button></div></form>';
}

export function tracePath(filters,before=null,csv=false){
  const params=new URLSearchParams();
  for(const field of ['user','start','end','q','result']){
    const value=filters[field]?.trim();
    if(value)params.set(field,value);
  }
  if(params.get('start')&&params.get('end')&&params.get('start')>params.get('end'))throw Error('结束日期不能早于开始日期');
  if(before!=null)params.set('before',before);
  if(csv)params.set('export','csv');
  return '/api/trace?'+params;
}

// Each response contains a fresh header. Keep embedded newlines in quoted data intact.
export async function traceCSV(api,filters,before,progress,limit=16*1024*1024){
  const parts=['\uFEFF'];
  let header,count=0,size=0;
  do{
    const page=await api(tracePath(filters,before,true));
    const text=page.csv.replace(/^\uFEFF/,'');
    const split=text.indexOf('\n');
    const columns=(split<0?text:text.slice(0,split)).trimEnd();
    if(!Number.isSafeInteger(page.count)||page.count<0||(!columns&&page.count)||
       (header!=null&&header!==columns))throw Error('导出格式变化，请重新查询');
    if(header==null){
      header=columns;
      parts.push(header+'\r\n');
    }
    if(page.count){
      const body=text.slice(split+1);
      if(split<0||!body)throw Error('日志导出内容不完整');
      parts.push(body);
      if(!body.endsWith('\n'))parts.push('\r\n');
      size+=new TextEncoder().encode(body).length;
      count+=page.count;
      progress(count);
    }
    const next=page.next_before;
    if(next!=null&&(!page.count||!Number.isSafeInteger(next)||next<=0||(before!=null&&next>=before))){
      throw Error('日志分页异常，请重新查询');
    }
    before=next;
  }while(before!=null&&size<limit);
  return {blob:new Blob(parts,{type:'text/csv;charset=utf-8'}),count,before};
}

function bindTrace({root,api},table,beijing){
  const form=root.querySelector('#audit-filter');
  const get=id=>form.querySelector('#audit-'+id);
  const prev=get('prev'),next=get('more'),save=get('export'),status=get('status');
  let filters={},pages=[null],after=null,resume=null,segment=1,busy=false;
  function resetExport(){
    resume=null;
    segment=1;
    save.textContent='导出筛选结果 CSV';
  }
  async function run(label,fn){
    if(busy)return;
    busy=true;
    status.textContent=label;
    const values=Object.fromEntries(new FormData(form));
    for(const item of form.elements)item.disabled=true;
    try{await fn(values);}
    catch(error){status.textContent=error.message;}
    finally{
      for(const item of form.elements)item.disabled=false;
      busy=false;
    }
  }
  function load(target){
    return run('正在读取…',async values=>{
      const selected=target?filters:values;
      const sequence=target||[null];
      const data=await api(tracePath(selected,sequence.at(-1)));
      if(!form.isConnected)return;
      if(!target)resetExport();
      filters=selected;
      pages=sequence;
      after=data.next_before;
      get('results').innerHTML=table(['序号','北京时间','经办人','操作','对象','结果','详情','请求编号'],
        data.rows.map(r=>[r.id,beijing(r.created_at),r.name,r.action,r.object,
          traceStatuses[r.result]||r.result,r.details,r.request_id]));
      get('page').textContent='第 '+pages.length+' 页 · 本页 '+data.rows.length+' 条';
      prev.hidden=pages.length===1;
      next.hidden=after==null;
      status.textContent='';
    });
  }
  form.onsubmit=e=>{e.preventDefault();load();};
  form.onreset=()=>queueMicrotask(()=>{resetExport();load();});
  form.oninput=()=>{
    resetExport();
    prev.hidden=next.hidden=true;
    status.textContent='筛选条件已修改，请查询刷新列表。';
  };
  prev.onclick=()=>load(pages.slice(0,-1));
  next.onclick=()=>load([...pages,after]);
  save.onclick=()=>run('正在导出…',async values=>{
    const result=await traceCSV(api,values,resume,n=>{
      if(!form.isConnected)throw Error('已离开操作日志');
      status.textContent='已读取 '+n+' 条…';
    });
    if(!result.count){status.textContent='没有可导出的记录。';return;}
    const link=document.createElement('a');
    link.href=URL.createObjectURL(result.blob);
    link.download='操作日志-'+segment+'.csv';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    status.textContent='第 '+segment+' 段共 '+result.count+' 条。'+(result.before==null?'已导出全部结果。':'请继续下载下一段。');
    if(result.before==null)resetExport();
    else{
      resume=result.before;
      segment++;
      save.textContent='继续下载第 '+segment+' 段 CSV';
    }
  });
  load();
}
