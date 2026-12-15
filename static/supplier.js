import {columnClasses} from './table-columns.js';
function saveFile(name, blob) {
  const url=URL.createObjectURL(blob);
  const a=document.createElement('a'); a.href=url; a.download=name; a.click();
  setTimeout(()=>URL.revokeObjectURL(url),3000);
}

export async function renderSupplier(page,ui) {
  if(page!=='supplier') return;
  const {root,api,esc,money,toast}=ui;
  let brand=ui.params?.get('brand')||'', date=ui.params?.get('as_of')||'', tab='bills', state='', search='', data;
  let offset=0, pending, timer;
  const canEdit=['admin','editor','finance'].includes(ui.role);
  const get=(path,params={},options={})=>{const qs=new URLSearchParams(Object.entries(params).filter(([,v])=>v!==''&&v!=null));return api('/api/supplier/'+path+(qs.toString()?'?'+qs:''),options);};
  const post=(path,body)=>api('/api/supplier/'+path,{method:'POST',body});
  const cash=v=>'<span class="num">'+(v==null?'—':esc(money(v)))+'</span>';
  const val=v=>v==null||v===''?'—':esc(String(v));
  const btn=(act,label,extra='')=>'<button type="button" class="btn '+extra+'" data-act="'+esc(act)+'">'+esc(label)+'</button>';
  const ref=(type,id,text)=>'<button type="button" class="action-link" data-'+type+'="'+esc(String(id))+'">'+val(text)+'</button>';
  const badge=s=>'<span class="badge '+(['一致','有效','自动关联','人工关联'].includes(s)?'good':'warn')+'">'+val(s)+'</span>';
  const table=(labels,rows)=>{const classes=columnClasses(labels); return '<div class="table-wrap"><table><thead><tr>'+labels.map((x,i)=>'<th'+classes[i]+'>'+esc(x)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map((x,i)=>'<td'+classes[i]+'>'+x+'</td>').join('')+'</tr>').join('')+'</tbody></table>'+(rows.length?'':'<p class="muted">当前条件下没有记录</p>')+'</div>';};
  const safe=fn=>async e=>{try{await fn(e);}catch(err){toast(err.message||'读取失败');}};
  const criteria=()=>({brand,as_of:date||undefined});
  async function reload() {
    pending?.abort();
    const req=new AbortController();
    pending=req;
    let page;
    try {page=await get('overview',{...criteria(),view:tab,q:search,state,offset},{signal:req.signal});}
    catch(err){if(err.name==='AbortError') return;throw err;}
    if (!root.isConnected || req!==pending) return;
    const focused=document.activeElement===root.querySelector('[data-search]');
    data=page;
    draw();
    if(focused) root.querySelector('[data-search]').focus();
  }
  function selectSource(button) {
    const row=button.closest('tr');
    if(!row)return;
    const list=row.closest('tbody');
    list.querySelectorAll('.is-selected').forEach(x=>x.classList.remove('is-selected'));
    row.classList.add('is-selected');
  }
  function bind(container) {
    container.querySelectorAll('[data-bill]').forEach(b=>b.onclick=safe(()=>{selectSource(b);return bill(b.dataset.bill);}));
    container.querySelectorAll('[data-order]').forEach(b=>b.onclick=safe(()=>{selectSource(b);return order(b.dataset.order);}));
    container.querySelectorAll('[data-link]').forEach(b=>b.onclick=safe(()=>associate(b.dataset.link,b.dataset.line)));
  }
  function body() {
    const out=root.querySelector('[data-results]');
    let html;
    if(tab==='bills') {
      const rows=data.rows;
      html=table(['品牌原单号','品牌','原单口径','单据日期','版本','原单应付','原单未付','状态'],rows.map(b=>[ref('bill',b.id,b.bill),val(b.brand),val(b.kind),val(b.bill_on),val(b.revision),cash(b.amount),cash(b.unpaid),badge(b.status)]));
    }else if(tab==='orders') {
      const rows=data.rows;
      html=table(['订单号 / 行','品牌','SKU','已关联原单行','原单应付','ERP应付','发生差额','ERP已付','核对结果'],rows.map(o=>[ref('order',o.id,o.order_no+' / '+o.line_no),val(o.brand),val(o.sku),val(o.source_lines),cash(o.source),cash(o.accrued),cash(o.delta),cash(o.paid),badge(o.state)]));
    }else if(tab==='unmatched') {
      const rows=data.rows;
      html=table(['原单号 / 行','品牌','来源销售订单','来源行号','SKU','原单行金额','关联'],rows.map(l=>[ref('bill',l.doc_id,l.bill+' / '+l.line_id),val(l.brand),val(l.order_no||l.order_source),val(l.order_line),val(l.sku),cash(l.amount),canEdit?linkButton(l):badge('待关联')]));
    }else {
      const rows=data.rows;
      html=table(['品牌','原单应付','ERP应付','发生差额','ERP已付','ERP未付','原单未付','平台余额','余额截至日','同日余额差额'],rows.map(b=>[val(b.brand),cash(b.source),cash(b.accrued),cash(b.difference),cash(b.paid),cash(b.outstanding),cash(b.unpaid),cash(b.balance),val(b.balance_date),cash(b.balance_difference)]));
    }
    out.innerHTML=html+(offset?btn('prev','上一页'):'')+(data.next_offset!=null?btn('next','下一页'):'');
    for(const b of out.querySelectorAll('[data-act]')) b.onclick=safe(async()=>{
      offset=b.dataset.act==='prev'?Math.max(0,offset-50):data.next_offset;
      await reload();
    });
    bind(out);
  }
  function linkButton(l) {
    return '<button type="button" class="action-link" data-link="'+esc(String(l.doc_id))+'" data-line="'+esc(l.line_id)+'">关联订单</button>';
  }
  function draw() {
    const sum=k=>data.summary.reduce((a,b)=>a+b[k],0);
    const bills=data.summary.some(b=>b.bills>0);
    const hasLedger=bills||data.summary.some(b=>b.accrued||b.paid||b.balance_date)||data.rows.length>0;
    root.dataset.ledger=hasLedger?'ready':'empty';
    const stats=[['原单应付发生额',cash(bills?sum('source'):null)],['ERP 应付发生额',cash(hasLedger?sum('accrued'):null)],['发生差额',cash(bills?sum('difference'):null)],['待关联原单行',val(data.unmatched_count)]];
    const tabs=[['bills','原始账单'],['orders','逐单核对'],['unmatched','待关联行'],['summary','品牌余额']];
    const states=tab==='bills'?['有效','作废']:tab==='orders'?['一致','有差额','缺原单','待确认应付']:[];
    root.innerHTML='<div class="module-root"><div class="stats-grid">'+stats.map(([s,n])=>'<div class="stat"><span class="muted">'+esc(s)+'</span><strong>'+n+'</strong></div>').join('')+'</div><section class="panel"><div class="panel-head"><h3>品牌原账对账</h3><div class="actions">'+(canEdit?btn('import','导入原账','primary'):'')+btn('export','导出对账表')+'</div></div><div class="toolbar"><label>品牌 <select data-brand><option value="">全部品牌</option>'+data.brands.map(b=>'<option '+(b===brand?'selected ':'')+'value="'+esc(b)+'">'+esc(b)+'</option>').join('')+'</select></label><label>截至 <input type="date" data-date value="'+esc(date||data.as_of)+'"></label></div><div class="tabs" role="group" aria-label="对账视图">'+tabs.map(([k,n])=>'<button class="btn '+(k===tab?'primary':'')+'" data-tab="'+k+'" aria-pressed="'+(k===tab)+'">'+esc(n)+'</button>').join('')+'</div><div class="toolbar"><input type="search" aria-label="搜索当前列表" placeholder="搜索单号、品牌或 SKU" data-search value="'+esc(search)+'">'+(states.length?'<select data-state aria-label="状态"><option value="">全部状态</option>'+states.map(s=>'<option '+(s===state?'selected':'')+'>'+s+'</option>').join('')+'</select>':'')+'</div><div data-results></div></section></div>';
    if(!bills){
      const note=document.createElement('p');
      note.className='rc-source-note';
      note.textContent='当前品牌和日期范围内暂无有效应付原单。需按品牌、原单号、订单行及结算金额核对。';
      root.prepend(note);
    }
    root.querySelector('[data-brand]').onchange=safe(async e=>{brand=e.target.value;offset=0;await reload();});
    root.querySelector('[data-date]').onchange=safe(async e=>{date=e.target.value;offset=0;await reload();});
    root.querySelector('[data-search]').oninput=e=>{search=e.target.value;offset=0;pending?.abort();clearTimeout(timer);timer=setTimeout(safe(reload),250);};
    const statesEl=root.querySelector('[data-state]');
    if(statesEl) statesEl.onchange=safe(async e=>{state=e.target.value;offset=0;await reload();});
    root.querySelectorAll('[data-tab]').forEach(el=>el.onclick=safe(async()=>{tab=el.dataset.tab;offset=0;state='';search='';await reload();}));
    root.querySelector('[data-act="export"]').onclick=safe(async()=>{const f=await get('export',criteria());saveFile(f.filename,new Blob([Uint8Array.from(atob(f.base64),c=>c.charCodeAt(0))],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));});
    const imp=root.querySelector('[data-act="import"]');if(imp) imp.onclick=importForm;
    body();
  }
  function dialog(title,content) {
    const el=document.createElement('dialog');el.className='supplier-dialog panel module-root';
    el.style.cssText='max-width:95vw;width:min(980px,95vw);max-height:88vh;overflow:auto';
    el.innerHTML='<div class="panel-head"><h3>'+esc(title)+'</h3>'+btn('close','关闭')+'</div>'+content;
    document.body.append(el);el.querySelector('[data-act="close"]').onclick=()=>el.close();
    el.addEventListener('close',()=>el.remove(),{once:true});el.showModal();bind(el);return el;
  }
  async function bill(id) {
    const x=await get('bill',{id,as_of:date||undefined}),d=x.doc;
    const rows=x.lines.map(l=>[val(l.line_id),val(l.sku),val(l.order_no||l.order_source),cash(l.amount),
      l.order_id?ref('order',l.order_id,(l.erp_order_no||l.order_no)+' / '+(l.erp_line||l.order_line)):val(''),
      cash(l.erp_accrued),cash(l.erp_delta),x.active&&canEdit&&d.status==='有效'&&d.revision===x.history[0].revision?linkButton(l):val(l.match)]);
    dialog('品牌原单 · '+d.bill,'<p>'+val(d.brand)+' · '+val(d.kind)+' · '+val(d.bill_on)+' · '+badge(d.status)+'</p>'+
      table(['版本','生效日','来源','原单应付','原单未付'],[[val(d.revision),val(d.effective_on),val(d.origin),cash(d.amount),cash(d.unpaid)]])+
      '<h4>原单 SKU 与销售订单</h4>'+table(['原单行','SKU','原始订单引用','原单行金额','ERP订单 / 行','整行ERP应付','整行发生差额','关联'],rows)+
      '<h4>源版本记录</h4>'+table(['版本','生效日','状态','原单应付'],x.history.map(h=>[ref('bill',h.id,h.revision),val(h.effective_on),badge(h.status),cash(h.amount)]))+(x.events?.length?'<h4>人工关联记录</h4>'+table(['原单行','销售订单 / 行','关联依据','登记时间（UTC）'],x.events.map(e=>[val(e.line_id),val(e.order_no+' / '+e.line_no),val(e.note),val(e.changed_at)])) : ''));
  }
  async function order(id) {
    const x=await get('order',{id,as_of:date||undefined}),o=x.order;
    dialog('订单核对 · '+o.order_no+' / '+o.line_no,
      '<p>'+val(o.brand)+' · '+val(o.group_name)+' · '+val(o.item_name)+' · '+val(o.sku)+'</p>'+
      table(['采购数量','ERP确认日','ERP应付发生额','原单应付发生额','发生差额','ERP实付','核对状态'],[[val(o.qty),val(o.recognized_on),cash(o.accrued),cash(o.source),cash(o.delta),cash(o.paid),badge(o.state)]])+
      '<h4>关联原单</h4>'+table(['原单号 / 行','版本','原单行金额','状态','关联方式'],x.sources.map(l=>[ref('bill',l.doc_id,l.bill+' / '+l.line_id),val(l.revision),cash(l.amount),badge(l.status),val(l.match)]))+
      '<h4>订单售后</h4>'+table(['退款单号','退款日期','退货数量','应付冲减'],x.refunds.map(r=>[val(r.source_id),val(r.occurred_on),val(r.qty),cash(r.ap_amount)]))+
      '<h4>本地付款流水</h4>'+table(['凭证号','付款日期','付款金额'],x.payments.map(p=>[val(p.ref),val(p.paid_on),cash(p.amount)])));
  }
  async function associate(doc,lineId) {
    const detail=await get('bill',{id:doc,as_of:date||undefined});
    const l=detail.lines.find(r=>r.line_id===lineId);
    const el=dialog('关联销售订单','<p>'+val(detail.doc.brand)+' · '+val(detail.doc.bill)+' / '+val(lineId)+' · '+val(l.sku)+'</p><form><label>搜索订单 <input name="query" placeholder="销售单号或商品名称"></label> '+btn('find','查找')+'<p><label>同品牌订单 <select name="target" required></select></label></p><p><label>关联依据 <input name="note" required maxlength="180" placeholder="例如品牌核对表行号"></label></p><button class="btn primary">保存关联</button></form>');
    const f=el.querySelector('form');
    async function find(){const v=await get('candidates',{brand:detail.doc.brand,sku:l.sku,q:f.elements.query.value});f.elements.target.innerHTML='<option value="">选择销售订单行</option>'+v.rows.map(o=>'<option value="'+esc(String(o.id))+'">'+val(o.order_no)+' / '+val(o.line_no)+' · '+val(o.sku)+' · '+val(o.group_code)+'</option>').join('');}
    f.querySelector('[data-act="find"]').onclick=safe(find);await find();
    f.onsubmit=safe(async e=>{e.preventDefault();await post('link',{doc_id:doc,line_id:lineId,order_id:f.elements.target.value,note:f.elements.note.value});document.querySelectorAll('.supplier-dialog').forEach(d=>d.close());await reload();toast('已保存原单与订单行的关联');});
  }
  function importForm() {
    const el=dialog('导入品牌原账','<form><p><label>文件类型 <select name="mode"><option value="documents">完整原单明细</option><option value="balances">平台应付余额快照</option></select></label> '+btn('template','下载 CSV 模板')+'</p><p class="muted">人民币金额以元填写。每个原单版本应包含全部明细行，红字金额填负数。余额快照单独导入。</p><p><label>UTF-8 CSV 文件 <input type="file" name="file" accept=".csv,text/csv" required></label></p><button class="btn primary">校验并导入</button></form>');
    const f=el.querySelector('form');
    f.querySelector('[data-act="template"]').onclick=safe(async()=>{const mode=f.elements.mode.value, r=await get('template',{mode});saveFile(mode==='balances'?'品牌余额模板.csv':'品牌原单模板.csv',new Blob(['\uFEFF'+r.csv],{type:'text/csv;charset=utf-8'}));});
    f.onsubmit=safe(async e=>{e.preventDefault();const csv=await f.elements.file.files[0].text();const r=await post('import',{mode:f.elements.mode.value,csv});el.close();await reload();toast('新增 '+r.count+' 个版本，重复 '+r.duplicate+' 个');});
  }
  await reload();
}
