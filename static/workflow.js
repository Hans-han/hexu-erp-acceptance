// Pilot workflows share the ERP's session, error handling and transaction endpoints.
export async function renderWorkflow(page,ui) {
  const {api,esc,root,role,money}=ui;
  const operations=['admin','editor','operations'].includes(role);
  const finance=['admin','editor','finance'].includes(role);
  const today=new Date(Date.now()+8*3600000).toISOString().slice(0,10);
  const panel=(name,html)=>'<section class="panel"><div class="panel-head"><h2>'+esc(name)+'</h2></div>'+html+'</section>';
  const table=(headers,rows)=>rows.length?'<div class="table-wrap"><table><thead><tr>'+headers.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+esc(v??'—')+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>':'<p class="muted">暂无记录</p>';
  const select=(key,label,options)=>'<label>'+esc(label)+'<select required name="'+key+'">'+options.map(([id,name])=>'<option value="'+esc(id)+'">'+esc(name)+'</option>').join('')+'</select></label>';
  const input=(key,label,type='text',value='',attrs='required')=>'<label>'+esc(label)+'<input name="'+key+'" type="'+type+'" value="'+esc(value)+'" '+attrs+'></label>';
  const form=(path,fields,title)=>'<form class="stack" data-path="'+path+'"><div class="form-grid">'+fields+'</div><div><button class="btn primary">'+esc(title)+'</button></div><span role="status" aria-live="polite"></span></form>';
  const qty=(key,label,min=0,val='')=>input(key,label,'number',val,'required step="1" min="'+min+'"');
  const date=(key,label)=>input(key,label,'date',today);
  const amount=()=>input('yuan','金额（元）','number','','required step="0.01" min="0.01"');
  let parts=[];
  if(page==='fulfillment'){
    const [pending,history,limits,groups,tasks,corrections]=await Promise.all(
      ['trade/claims','trade/claims?history=1','trade/quotas','trade/groups','jobs/group-schedules','trade/dispatch-reversals'].map(p=>api('/api/'+p)));
    const g=groups.rows.map(x=>[x.code,x.code+' · '+x.name]);
    const queue=pending.rows.map(r=>panel(r.order_no+' / '+r.line_no,
      '<p>'+esc([r.shop,r.sku,r.qty+' 件',r.warehouse,r.ordered_on].join(' · '))+'</p>'+
      (operations&&r.candidates.length?form('trade/claims',input('source_id','','hidden',r.source_id)+select('group_code','归入团号',r.candidates.map(v=>[v,v])),'确认归团'):
        '<p class="muted">'+(r.candidates.length?'等待运营认领':'没有匹配店铺、仓库及日期的已配置团，请核对团档案和来源映射。')+'</p>'))).join('');
    parts.push(panel('待认领订单',queue||'<p class="muted">暂无待认领订单</p>'),
      panel('已认领记录',table(['订单','行号','团号','经办人','记录时间（UTC）'],history.rows.map(r=>[r.order_no,r.line_no,r.assigned_group,r.actor,r.assigned_at]))));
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
  }else{
    const info=await api('/api/integrations');
    parts.push(panel('平台采集',table(['来源','最近执行状态','上次成功','同步进度'],info.sources.map(r=>[r.name,r.state,r.last_success,r.watermark]))),
      panel('飞书日报',esc(info.notifications.state)),
      panel('机器对接','<p>'+esc(info.machine_import?'已配置机器凭证。允许类型：'+info.kinds.join('、'):'机器凭证尚未配置')+'</p><a href="/api/openapi.json" target="_blank" rel="noopener">打开 OpenAPI 接口定义</a>'));
    if(role==='admin'){
      const staff=(await api('/api/staff')).rows;
      const names={admin:'管理员',editor:'通用编辑',operations:'运营',finance:'财务',viewer:'只读'};
      const targets=staff.filter(r=>r.role!=='admin').map(r=>[r.name,r.name]);
      parts.push(panel('岗位分配',table(['账号','岗位'],staff.map(r=>[r.name,names[r.role]]))+(targets.length?form('staff',select('username','账号',targets)+select('role','岗位',Object.entries(names).filter(r=>r[0]!=='admin')),'保存并更新会话'):'<p class="muted">可通过 server.py --user 创建工作账号。</p>')));
    }
  }
  root.innerHTML='<div class="stack">'+parts.join('')+'</div>';
  for(const f of root.querySelectorAll('form[data-path]'))f.onsubmit=async event=>{
    event.preventDefault();
    const body=Object.fromEntries(new FormData(f));
    const button=f.querySelector('button');button.disabled=true;
    try{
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
