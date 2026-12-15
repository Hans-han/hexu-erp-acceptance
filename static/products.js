const endpoint = '/api/products';
const kinds = {note:'产品笔记', link:'网页资料', pptx:'品牌 PPTX', ppt:'品牌 PPT', image:'商品图片'};
const themes = {
  forest:['#e9eddf','#24382c','#45694e','#cbd8ba'],
  sand:['#f6ebda','#483022','#965637','#e4c5a3'],
  ink:['#e5eaf1','#233247','#405e80','#c0ccdb']
};
const byId = (items, id) => items.find(item => String(item.id) === String(id));
const trimmedDate = date => (date || '').slice(0,10);
const eventTime = value => (value || '').replace('T',' ').slice(0,19).replace(/( \d{2}:\d{2}):00$/, '$1');
const safeURL = raw => {
  try { const url = new URL(raw); return ['https:','http:'].includes(url.protocol) ? url.href : ''; }
  catch { return ''; }
};

function getEncoded(file) {
  return new Promise((resolve,reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.onerror = () => reject(new Error('文件读取失败'));
    reader.readAsDataURL(file);
  });
}
// Only explicitly pasted text and image files are read. No remote resource is fetched.
export async function localPreview({url,title,content},files,encode=getEncoded) {
  const source=new URL(url);
  if(source.protocol!=='https:' || source.username || source.password || source.port)
    throw new Error('请填写不含账号和密码的 HTTPS 来源网址');
  if(!title.trim() || (!content.trim() && !files.length))throw new Error('请填写标题，并粘贴文字或选择商品图');
  if(files.length>2)throw new Error('最多选择两张商品图');
  for(const file of files){
    if(!['image/jpeg','image/png','image/webp'].includes(file.type) || !file.size || file.size>1024*1024)
      throw new Error('仅支持每张不超过 1 MiB 的 PNG、JPEG、WebP 图片');
  }
  // Login redirects and signed URLs frequently carry credentials outside the origin.
  const origin=source.origin+'/';
  const images=await Promise.all(files.map(async (file,i)=>({
    title:title.slice(0,110)+' 配图 '+(i+1),url:origin,mime:file.type,base64:await encode(file)
  })));
  return {url:origin,requested_url:origin,title,content,images,
    image_note:'仅保留来源站点域名。请确认正文与图片中没有个人信息或凭证，再保存。'};
}

export function shareApproved(draft,file,device=navigator) {
  if(!draft?.approved_at)throw new Error('仅可分享已定稿版本');
  if(!device.share || !device.canShare?.({files:[file]}))
    throw new Error('当前设备不支持原生文件分享，请下载版本 PNG');
  return device.share({files:[file],title:draft.snapshot.title});
}

async function getBlob(ui, id) {
  const file = await ui.api(endpoint + '/asset?id=' + encodeURIComponent(id));
  const chars = atob(file.base64);
  const bytes = Uint8Array.from(chars, c => c.charCodeAt(0));
  return {blob:new Blob([bytes], {type:file.mime}), name:file.filename};
}
function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = name; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
function lines(ctx, text, width) {
  const result = [];
  for (const para of String(text || '').split(/\r?\n/)) {
    let line = '';
    for (const char of para) {
      if (line && ctx.measureText(line+char).width > width) {
        result.push(line); line = '';
      }
      line += char;
    }
    result.push(line);
  }
  return result;
}
function textBlock(ctx, text, x, y, width, size, leading, weight='400') {
  ctx.font = weight + ' ' + size + 'px "PingFang SC","Microsoft YaHei",sans-serif';
  for (const line of lines(ctx,text,width)) { ctx.fillText(line,x,y); y+=leading; }
  return y;
}
async function draw(canvas, info, ui) {
  const [paper,ink,accent,pale] = themes[info.theme] || themes.forest;
  let bitmap;
  if (info.image_id) {
    const {blob} = await getBlob(ui,info.image_id);
    const url = URL.createObjectURL(blob);
    try {
      bitmap = new Image(); bitmap.src = url; await bitmap.decode();
    } finally { URL.revokeObjectURL(url); }
  }
  const ctx = canvas.getContext('2d');
  const measure = (text, size, maxWidth, step, weight) => {
    ctx.font = (weight || 400)+' '+size+'px "PingFang SC","Microsoft YaHei",sans-serif';
    return lines(ctx,text,maxWidth).length * step;
  };
  const brand = info.brand || info.product;
  const skuLine = 'SKU  '+info.sku;
  const footerHeight = measure(skuLine,21,796,25);
  const dates = eventTime(info.starts_at||info.starts_on)+' — '+eventTime(info.ends_at||info.ends_on);
  const blockHeight = 255 + measure(brand,28,796,40,600)-40 + footerHeight-25 + (bitmap ? 520 : 0) + measure(info.title,63,796,84,700)
    + (info.copy ? measure(info.copy,32,796,52) + 32 : 0)
    + (info.mechanism ? measure(info.mechanism,30,796,48) + 28 : 0)
    + (info.group ? measure(info.group,29,796,44) + measure(dates,25,796,36)+8 : 0)
    + (info.retail_cents != null ? 115 : 0);
  if (blockHeight > 4900) throw new Error('活动机制较长。请调整活动文案长度后出图。');
  canvas.width=900; canvas.height=Math.max(1120,blockHeight+115);
  ctx.fillStyle=paper; ctx.fillRect(0,0,900,canvas.height);
  ctx.fillStyle=accent; ctx.fillRect(0,0,900,16);
  ctx.fillStyle=ink;
  let y=textBlock(ctx,brand,52,87,796,28,40,'600');
  ctx.strokeStyle=accent; ctx.beginPath(); ctx.moveTo(52,y-2);ctx.lineTo(848,y-2);ctx.stroke();
  y+=70;
  if(info.layout!=='product' || !bitmap) y=textBlock(ctx,info.title,52,y,796,63,84,'700');
  if (bitmap) {
    const h=470; const w=796; ctx.fillStyle=pale; ctx.fillRect(52,y-16,w,h);
    const scale=Math.min(w/bitmap.naturalWidth,h/bitmap.naturalHeight);
    const dw=bitmap.naturalWidth*scale,dh=bitmap.naturalHeight*scale;
    ctx.drawImage(bitmap,52+(w-dw)/2,y-16+(h-dh)/2,dw,dh); y+=h+40;
  }
  ctx.fillStyle=ink;
  if(info.layout==='product' && bitmap) y=textBlock(ctx,info.title,52,y,796,63,84,'700');
  if(info.copy) y=textBlock(ctx,info.copy,52,y+5,796,32,52)+24;
  if(info.retail_cents != null){
    ctx.fillStyle=accent; y=textBlock(ctx,'开团价  ¥'+(info.retail_cents/100).toFixed(2),52,y+22,796,55,72,'700')+20;
  }
  ctx.fillStyle=ink;
  if(info.mechanism) y=textBlock(ctx,info.mechanism,52,y,796,30,48)+18;
  if(info.group){
    y=textBlock(ctx,info.group,52,y,796,29,44,'600');
    textBlock(ctx,dates,52,y,796,25,36);
  }
  const footerTop = canvas.height-footerHeight-49;
  ctx.strokeStyle=accent;ctx.beginPath();ctx.moveTo(52,footerTop);ctx.lineTo(848,footerTop);ctx.stroke();
  ctx.fillStyle=accent;textBlock(ctx,skuLine,52,footerTop+41,796,21,25);
}

// Keep warehouse quantities separate. A SKU can have multiple records and units.
function showWarehouseProducts(host,snapshot,state,e) {
  const {rows,end,observed_at}=snapshot, size=12;
  const text=value=>e(String(value??'') || '未提供');
  const quantity=(value,unit)=>value==null?'未提供':text(value)+(unit?' '+e(unit):'');
  const warehouses=new Map(rows.map(r=>[r.warehouseId,r.warehouseName || r.warehouseCode || r.warehouseId]));
  const cutoff=Date.parse(end.replace(' ','T')+'+08:00');
  const stale=!Number.isFinite(cutoff) || Date.now()-cutoff>4*3600000;
  const searchable=rows.map(r=>[r.goodsName,r.goodsNo,r.skuName,r.skuBarcode,r.skuId,
    r.warehouseName,r.warehouseCode,r.warehouseId,r.ownerName].join(' ').toLowerCase());
  const record=r=>{
    const test=/测试|test/i.test(r.warehouseName+' '+r.warehouseCode);
    const fields=[['商品名称',r.goodsName],['货号',r.goodsNo],['条码',r.skuBarcode],['SKU ID',r.skuId],
      ['规格',r.skuName],['单位',r.unitName],['仓库',r.warehouseName],['仓码',r.warehouseCode],
      ['仓库 ID',r.warehouseId],['货主',r.ownerName],['库存记录 ID',r.quantityId],['采集时间（北京）',observed_at]];
    return '<details class="wc-row"><summary class="wc-grid"><span><strong>'+text(r.goodsName)+
      '</strong><small>货号 '+text(r.goodsNo)+'</small></span><span>'+text(r.skuName)+
      '<small>条码 '+text(r.skuBarcode)+'</small><small>SKU '+text(r.skuId)+'</small></span><span>'+
      text(r.warehouseName)+'<small>仓码 '+text(r.warehouseCode)+'</small>'+
      (test?'<small class="wc-warn">测试仓，请复核</small>':'')+'</span>'+
      '<span class="wc-qty"><small>当前库存</small>'+quantity(r.currentQuantity,r.unitName)+'</span>'+
      '<span class="wc-qty'+(r.useQuantity<0?' wc-warn':'')+'"><small>正品可用</small><strong>'+
      quantity(r.useQuantity,r.unitName)+'</strong></span><span class="wc-toggle">详情</span></summary>'+
      '<dl>'+fields.map(([k,v])=>'<div><dt>'+k+'</dt><dd>'+text(v)+'</dd></div>').join('')+'</dl></details>';
  };
  host.innerHTML='<div class="prod-searchbar"><div><h2>吉客云商品</h2><small class="muted">同步至 '+
    text(end)+'（北京） · 仅展示库存中已有的商品，按仓库分列</small>'+
    (stale?'<small class="wc-warn">超过 4 小时未更新，请复核库存</small>':'')+'</div>'+
    '<button type="button" class="btn secondary" data-wc-refresh>刷新</button></div>'+
    '<form class="wc-filters"><label>搜索商品<input name="q" type="search" maxlength="150" placeholder="商品名、规格、货号、条码或 SKU"></label>'+
    '<label>仓库<select name="warehouse"><option value="">全部仓库</option>'+
    [...warehouses].map(([id,name])=>'<option value="'+e(id)+'">'+e(name)+' · '+e(id)+'</option>').join('')+
    '</select></label><button class="btn primary">查询</button><button type="reset" class="btn secondary">重置</button></form>'+
    '<div class="wc-pages"><span role="status"></span><button type="button" class="btn secondary" data-prev>上一页</button>'+
    '<button type="button" class="btn secondary" data-next>下一页</button></div><div class="wc-results"></div>'+
    '<div class="wc-pages wc-bottom"><span></span><button type="button" class="btn secondary">上一页</button>'+
    '<button type="button" class="btn secondary">下一页</button></div>';
  const form=host.querySelector('form'), {q,warehouse}=form.elements;
  const prev=host.querySelector('[data-prev]'),next=host.querySelector('[data-next]');
  const bottom=host.querySelector('.wc-bottom'), [back,forward]=bottom.querySelectorAll('button');
  q.value=state.query||'';
  warehouse.value=warehouses.has(state.warehouse)?state.warehouse:'';
  let matches=[];
  function render(index) {
    const pages=Math.max(1,Math.ceil(matches.length/size));
    state.page=Math.max(0,Math.min(index,pages-1));
    host.querySelector('[role=status]').textContent=new Set(matches.map(r=>r.skuId)).size+' 个 SKU · '+
      matches.length+' 条仓库记录 · 第 '+(state.page+1)+' / '+pages+' 页';
    bottom.hidden=pages===1;
    bottom.querySelector('span').textContent='第 '+(state.page+1)+' / '+pages+' 页';
    back.disabled=prev.disabled=!state.page;
    forward.disabled=next.disabled=state.page+1>=pages;
    host.querySelector('.wc-results').innerHTML=matches.length?
      '<div class="wc-grid wc-heading"><span>商品 / 货号</span><span>规格 / 条码 / SKU</span><span>仓库</span>'+
      '<span>当前库存</span><span>正品可用</span><span></span></div>'+
      matches.slice(state.page*size,(state.page+1)*size).map(record).join(''):
      '<p class="empty">没有匹配商品，请调整关键词或仓库筛选。</p>';
  }
  function filter(index=0) {
    state.query=q.value;
    state.warehouse=warehouse.value;
    const terms=q.value.toLowerCase().trim().split(/\s+/);
    matches=rows.filter((r,i)=>(!warehouse.value || r.warehouseId===warehouse.value) &&
      terms.every(t=>searchable[i].includes(t)));
    render(index);
  }
  form.onsubmit=event=>{event.preventDefault();filter();};
  form.onreset=event=>{event.preventDefault();q.value=warehouse.value='';filter();};
  q.oninput=warehouse.onchange=()=>filter();
  prev.onclick=()=>render(state.page-1);
  next.onclick=()=>render(state.page+1);
  bottom.onclick=event=>{
    if(event.target!==back && event.target!==forward)return;
    render(state.page+(event.target===back?-1:1));
    host.querySelector('.wc-results').scrollIntoView({block:'start'});
  };
  filter(state.page||0);
}

async function productSources(ui,frame,loadManual) {
  if(ui.demo)return loadManual();
  if(!document.getElementById('warehouse-products-css')){
    const style=document.createElement('link');
    style.id='warehouse-products-css';style.rel='stylesheet';style.href='/static/product-catalog.css';
    document.head.append(style);
  }
  const state=ui.tabState.warehouseProducts??={query:ui.params?.get('q')?.slice(0,150)||''};
  const tabs=document.createElement('div'),catalog=document.createElement('section');
  tabs.className='prod-tabs';
  tabs.innerHTML='<button type="button">吉客云商品 · 只读</button><button type="button">ERP 档案与海报</button>';
  catalog.className='panel prod-module wc-catalog';
  frame.before(tabs,catalog);
  let manualLoaded=false,stockLoaded=false;
  async function loadStock(){
    stockLoaded=true;
    catalog.innerHTML='<p role="status">正在读取吉客云库存…</p>';
    let data;
    try{data=await ui.api('/api/trade/stock?include_jackyun=1');}catch{data={report_error:true};}
    if(!catalog.isConnected || ui.signal.aborted)return;
    const report=data.jackyun;
    if(report?.kind==='inventory' && report.rows?.length){
      showWarehouseProducts(catalog,report,state,ui.esc);
    }else{
      const reason=data.report_error?'暂时无法读取吉客云库存，请稍后重试。':
        '暂无完整的吉客云库存快照，请联系管理员检查同步状态。';
      catalog.innerHTML='<p role="status">'+reason+'</p><button class="btn secondary" data-wc-refresh>重新读取</button>';
    }
    catalog.querySelector('[data-wc-refresh]').onclick=loadStock;
  }
  async function select(manual) {
    state.manual=manual;
    frame.hidden=!manual;
    catalog.hidden=manual;
    [...tabs.children].forEach((button,i)=>{
      const active=manual===(i===1);
      button.classList.toggle('is-active',active);
      button.setAttribute('aria-pressed',String(active));
    });
    if(!manual && !stockLoaded)return loadStock();
    if(manual && !manualLoaded){
      manualLoaded=true;
      frame.textContent='正在读取 ERP 商品档案…';
      try{await loadManual();}catch{
        manualLoaded=false;
        frame.textContent='商品档案暂时无法读取，请重新点击「ERP 档案与海报」重试。';
      }
    }
  }
  tabs.firstElementChild.onclick=()=>select(false);
  tabs.lastElementChild.onclick=()=>select(true);
  await select(!!state.manual);
}

export async function renderProducts(page,ui) {
  if (!document.getElementById('product-module-css')) {
    const style=document.createElement('link');
    style.id='product-module-css';style.rel='stylesheet';style.href='/static/products.css';document.head.append(style);
  }
  const {root,esc:e} = ui;
  const frame=document.createElement('div');
  frame.className='prod-module stack';root.replaceChildren(frame);
  let products=[], selected='', detail=null, groupRows=[], section='sources', mode='', viewDraft=null, search='', run=0;
  let pasted=[], shareReady=null;
  let offset=0, nextOffset=null;
  let groupError=false, pending=false, draftRendered=false, webPreview=null, sourceAddress='';
  const canWrite=['admin','editor','operations'].includes(ui.role);
  const q = sel => frame.querySelector(sel);
  const get = (path,query) => ui.api(endpoint+path+(query?'?'+new URLSearchParams(query):''));
  const post = (path,data) => ui.api(endpoint+path,{method:'POST', body:data});
  const status = msg => {
    const spot=q('.prod-feedback');
    if(spot) {spot.textContent=msg; spot.hidden=false;}
    ui.toast(msg);
  };
  const fresh = async (keep=true) => {
    const token=++run;
    const listing=await get('/list',{q:search,offset});
    if(token!==run || !frame.isConnected) return;
    products=listing.rows;
    nextOffset=listing.next_offset;
    if(!keep || !products.some(p=>p.sku===selected)) selected=products[0]?.sku || '';
    const newDetail=selected ? await get('/detail',{sku:selected}) : null;
    if(token!==run || !frame.isConnected) return;
    detail=newDetail; paint();
  };
  const formValues = form => Object.fromEntries(new FormData(form));
  const sourceCards = sources => sources.length ? sources.map(s=>{
    const url=s.url && safeURL(s.url);
    return '<article class="prod-source"><div class="prod-source-top"><span class="badge">'+e(kinds[s.kind])+
      '</span><span class="muted">'+e(trimmedDate(s.created))+'</span></div><h3>'+e(s.title)+'</h3>'+
      (s.content?'<details><summary>'+(['pptx','ppt'].includes(s.kind)?'阅读幻灯片文字':'阅读原文')+'</summary><div class="prod-excerpt">'+e(s.content)+'</div></details>':'')+
      (['pptx','ppt'].includes(s.kind)&&!s.content?'<small class="muted">未识别到文字，可下载原件查看。</small>':'')+
      (url?'<a href="'+e(url)+'" target="_blank" rel="noopener noreferrer">查看来源 ↗</a>':'')+
      (s.size?'<button class="btn secondary" type="button" data-download="'+s.id+'">下载原件 · '+Math.max(1,Math.round(s.size/1024))+' KB</button>':'')+'</article>';
  }).join(''):'<p class="empty">该商品还没有笔记或资料，可从上方添加。</p>';
  function editor(){
    const p=detail.product, sources=detail.sources, info=viewDraft?.snapshot || {};
    const matching = groupRows.filter(g=>g.items?.some(i=>i.sku===selected));
    const options = (items,current)=>items.map(([v,title])=>'<option value="'+e(String(v))+'" '+(String(v)===String(current)?'selected':'')+'>'+e(title)+'</option>').join('');
    return '<div class="prod-editor"><form class="prod-form" data-form="poster"><label>海报标题<input name="title" required maxlength="40" value="'+e(info.title || p.name)+'"></label>'+
      '<label>开团活动<select name="group_code"><option value="">商品常规海报</option>'+options(matching.map(g=>[g.code,g.name]),info.group_code)+'</select></label>'+
      (groupError?'<small class="muted">团次数据暂不可用，可先制作常规海报。</small>':'')+
      '<div class="prod-groupinfo muted" aria-live="polite"></div>'+
      '<label>文案来源<select name="source_id"><option value="">运营自拟</option>'+options(sources.filter(s=>s.kind!=='image').map(s=>[s.id,s.title]),info.source_id)+'</select></label>'+
      '<div class="prod-source-preview" hidden></div><button class="btn secondary" type="button" data-action="excerpt" hidden>从所选资料摘取文案</button>'+
      '<label>海报文案<textarea rows="4" maxlength="160" name="copy">'+e(info.copy || '')+'</textarea></label>'+
      '<label>商品图片<select name="image_id"><option value="">纯文字版式</option>'+options(sources.filter(s=>s.kind==='image').map(s=>[s.id,s.title]),info.image_id)+'</select></label>'+
      '<label>版式<select name="layout">'+options([['editorial','标题优先'],['product','商品图优先']],info.layout || 'editorial')+'</select></label>'+
      '<label>配色<select name="theme">'+options([['forest','青竹'],['sand','暖沙'],['ink','雾蓝']],info.theme || 'forest')+'</select></label>'+
      '<div class="actions"><button class="btn secondary" type="button" data-action="preview">更新预览</button>'+(canWrite?'<button class="btn primary">保存新版本</button>':'')+'</div></form>'+
      '<div class="prod-canvas"><canvas aria-label="海报草稿"></canvas><button class="btn secondary" type="button" data-action="png" disabled>下载预览 PNG</button></div></div>';
  }
  function formHtml(){
    if(mode==='new') return '<form class="prod-entry form-grid" data-form="new"><label>SKU<input name="sku" maxlength="100" required></label><label>商品名称<input name="name" maxlength="160" required></label><label>品牌<input name="brand" maxlength="100"></label><button class="btn primary">创建商品</button></form>';
    if(mode==='edit'){
      const p=detail.product;
      return '<form class="prod-entry form-grid" data-form="edit"><label>SKU<input name="sku" readonly value="'+e(p.sku)+'"></label>'+
        '<input type="hidden" name="expected_revision" value="'+p.revision+'"><label>商品名称<input name="name" required maxlength="160" value="'+e(p.name)+'"></label>'+
        '<label>品牌<input name="brand" maxlength="100" value="'+e(p.brand)+'"></label><div class="actions"><button class="btn primary">保存档案</button>'+
        '<button class="btn secondary" type="button" data-action="reload-product">重新载入档案</button></div></form>';
    }
    if(mode==='web-save' && webPreview) {
      const previews=webPreview.images.map((img,i)=>'<label class="prod-web-thumb"><input type="checkbox" name="img_'+i+'" checked><img src="data:'+e(img.mime)+';base64,'+e(img.base64)+'" alt=""><span>'+e(img.title)+'</span></label>').join('');
      return '<form class="prod-entry prod-form" data-form="web-save"><a target="_blank" rel="noopener noreferrer" href="'+e(safeURL(webPreview.url))+'">查看提取来源</a>'+
        '<label>资料标题<input name="title" maxlength="160" required value="'+e(webPreview.title)+'"></label>'+
        '<label>保存的正文摘录<textarea name="content" rows="8" maxlength="24000">'+e(webPreview.content)+'</textarea></label>'+
        (previews?'<fieldset class="prod-web-assets"><legend>保存的商品图</legend>'+previews+'</fieldset>':'')+
        (webPreview.image_note?'<small class="muted">'+e(webPreview.image_note)+'</small>':'')+
        '<div class="actions"><button class="btn primary">确认存入商品资料</button><button type="button" class="btn secondary" data-mode="link">换一个网址</button></div></form>';
    }
    if(mode==='capture')return '<form class="prod-entry prod-form" data-form="capture">'+
      '<p>请在原网站自行登录，复制有权使用的商品文字与图片。这里不会读取浏览器登录信息，来源仅保留域名。</p>'+
      '<label>来源站点<input name="url" type="url" required maxlength="2048" placeholder="https://example.com" autocomplete="off"></label>'+
      '<label>标题<input name="title" required maxlength="160"></label>'+
      '<label>粘贴正文或截图<textarea name="content" rows="6" maxlength="24000"></textarea></label>'+
      '<label>也可选择本机商品图（合计最多 2 张，每张 1 MiB）<input type="file" multiple name="pictures" accept="image/png,image/jpeg,image/webp"></label>'+
      '<small data-pasted>尚未粘贴图片</small><div class="actions"><button type="button" class="btn" data-action="clear-pasted">清空粘贴图片</button>'+
      '<button class="btn primary">本机预览，暂不上传</button></div></form>';
    if(mode==='link')return '<form class="prod-entry prod-form" data-form="web-read"><label>公开商品或品牌网址<input name="url" type="url" required maxlength="2048" placeholder="https://" value="'+e(sourceAddress)+'"></label>'+
      '<label class="prod-checkbox"><input type="checkbox" name="include_images" checked>同时提取公开商品图</label>'+
      '<div class="actions"><button class="btn primary">读取网页并预览</button><button class="btn secondary" type="button" data-mode="manual">手工摘录</button></div></form>';
    if(mode==='note'||mode==='manual') return '<form class="prod-entry prod-form" data-form="'+mode+'"><label>标题<input name="title" required maxlength="160"></label>'+
      (mode==='manual'?'<label>来源网址<input name="url" type="url" required placeholder="https://" value="'+e(sourceAddress)+'"></label>':'')+'<label>'+
      (mode==='manual'?'网页摘录':'笔记内容')+'<textarea rows="3" maxlength="24000" name="content" '+(mode==='note'?'required':'')+'></textarea></label><button class="btn primary">保存资料</button></form>';
    if(mode==='file') return '<form class="prod-entry prod-form" data-form="file"><label>品牌 PPT 或商品图片<input type="file" name="file" required accept=".pptx,.ppt,image/jpeg,image/png,image/webp"></label><small class="muted">PPT 和 PPTX 上限 16 MiB，PNG、JPEG 和 WebP 图片上限 4 MiB。</small><button class="btn primary">上传原件</button></form>';
    return '';
  }
  function paint(){
    pasted=[];shareReady=null;
    draftRendered=false;
    const p=detail?.product;
    const history=detail?.changes?.length ? '<details class="prod-entry"><summary>最近修改记录（'+detail.changes.length+'）</summary>'+
      detail.changes.map(change=>'<article><strong>V'+change.revision+' · '+e(eventTime(change.changed_at))+' · '+e(change.actor)+'</strong>'+
        (change.old_name!==change.new_name?'<p>商品名称：'+e(change.old_name)+' → '+e(change.new_name)+'</p>':'')+
        (change.old_brand!==change.new_brand?'<p>品牌：'+e(change.old_brand||'（空）')+' → '+e(change.new_brand||'（空）')+'</p>':'')+'</article>').join('')+'</details>' : '';
    frame.innerHTML='<div class="prod-searchbar"><form data-form="search" class="toolbar"><label class="prod-find"><span>搜索商品与资料</span><input type="search" name="q" maxlength="150" placeholder="商品名、SKU 或笔记关键词" value="'+e(search)+'"></label><button class="btn secondary">查询</button></form>'+
      (canWrite?'<button class="btn primary" type="button" data-mode="new">＋ 新建商品</button>':'')+'</div>'+
      '<p class="prod-feedback" role="status" hidden></p>'+(mode==='new'?formHtml():'')+
      '<div class="prod-layout"><aside class="panel prod-list"><h3>商品档案 <small>'+products.length+'</small></h3>'+
      (products.length?products.map(item=>'<button type="button" class="prod-item '+(selected===item.sku?'is-active':'')+'" data-sku="'+e(item.sku)+'"><strong>'+e(item.name)+'</strong><small>'+e(item.sku)+' · '+item.resources+' 份资料</small></button>').join(''):'<p class="empty">没有匹配商品</p>')+
      (offset?'<button class="btn secondary" data-page="prev">上一页</button>':'')+
      (nextOffset!=null?'<button class="btn secondary" data-page="next">下一页</button>':'')+'</aside>'+
      '<section class="panel prod-detail">'+(p?'<div class="prod-detail-head"><div><small>'+e(p.sku)+(p.brand?' / '+e(p.brand):'')+'</small><h2>'+e(p.name)+'</h2></div>'+
      (canWrite?'<button class="btn secondary" type="button" data-mode="edit">编辑档案</button>':'')+'</div>'+
      (mode==='edit'?formHtml():'')+history+
      '<div class="prod-tabs"><button class="'+(section==='sources'?'is-active':'')+'" type="button" data-tab="sources">资料与笔记</button><button class="'+(section==='poster'?'is-active':'')+'" type="button" data-tab="poster">海报工作区</button></div>'+
      (section==='sources'?(canWrite?'<div class="prod-tools actions"><button class="btn secondary" type="button" data-mode="note">写笔记</button><button class="btn secondary" type="button" data-mode="link">添加网页资料</button><button class="btn secondary" type="button" data-mode="capture">粘贴登录后网页资料</button><button class="btn secondary" type="button" data-mode="file">上传品牌资料</button></div>':'')+
        (mode==='new'||mode==='edit'?'':formHtml())+'<div class="prod-sources">'+sourceCards(detail.sources)+'</div>':
        editor()+(detail.drafts.length?'<h3>已保存的海报</h3><div class="prod-versions">'+detail.drafts.map(d=>'<article><div><strong>'+e(d.snapshot.title)+'</strong><small>V'+d.version+' · '+e(trimmedDate(d.created))+(d.approved_at?' · 已定稿':' · 草稿')+'</small></div>'+(canWrite && !d.approved_at?'<button class="btn secondary" type="button" data-approve="'+d.id+'">确认定稿</button>':'')+'<button class="btn secondary" type="button" data-restore="'+d.id+'">继续编辑</button><button class="btn secondary" type="button" data-saved="'+d.id+'">下载版本 PNG</button>'+(canWrite && d.approved_at?'<button type="button" class="btn secondary" data-share="'+d.id+'">准备分享定稿</button>':'')+'</article>').join('')+'</div>':'')):
      '<p class="empty">选择或新建一个商品以管理资料。</p>')+'</section></div>';
    if(section==='poster' && p) { editorInfo(); renderPreview().catch(err=>status(err.message)); }
  }
  function current(){
    const values=formValues(q('[data-form="poster"]'));
    const p=detail.product, g=groupRows.find(row=>row.code===values.group_code);
    const item=g?.items?.find(row=>row.sku===selected);
    return {...values,sku:selected,brand:p.brand,product:p.name,group:g?.name || '',mechanism:item?.mechanism_rule?.public_summary || g?.mechanism || '',
      mechanism_version:item?.mechanism_rule?.version, starts_at:g?.starts_at,ends_at:g?.ends_at,
      starts_on:g?.starts_on,ends_on:g?.ends_on,retail_cents:item?.retail_cents};
  }
  function editorInfo(){
    const info=current(), box=q('.prod-groupinfo');
    box.textContent=info.group ? [eventTime(info.starts_at||info.starts_on)+' 至 '+eventTime(info.ends_at||info.ends_on),
      info.retail_cents == null ? '团价待补' : '团价 '+ui.money(info.retail_cents),info.mechanism,info.mechanism_version?'机制 V'+info.mechanism_version:''].filter(Boolean).join(' · ') : '';
    const source=byId(detail.sources,info.source_id), preview=q('.prod-source-preview');
    preview.hidden=!source; q('[data-action="excerpt"]').hidden=!source?.content;
    if(source) preview.textContent=source.content || '可在资料与笔记中打开原始来源。';
  }
  let drawing=0;
  async function renderPreview(){
    const token=++drawing, dest=q('canvas'), button=q('[data-action="png"]');
    if(!dest || !button) return;
    draftRendered=false; button.disabled=true;
    const buffer=document.createElement('canvas'); await draw(buffer,current(),ui);
    if(token!==drawing || !dest.isConnected) return;
    dest.width=buffer.width;dest.height=buffer.height;dest.getContext('2d').drawImage(buffer,0,0);
    draftRendered=true;button.disabled=false;
  }
  function downloadCanvas(canvas, name) {
    return new Promise((resolve,reject)=>canvas.toBlob(blob=>{
      if(!blob) { reject(new Error('浏览器未能生成 PNG')); return; }
      saveBlob(blob,name.replace(/[\\/:*?"<>|]/g,'_')+'.png');resolve();
    },'image/png'));
  }
  frame.addEventListener('paste',ev=>{
    if(!ev.target.matches('[data-form="capture"] textarea') || pending)return;
    const files=Array.from(ev.clipboardData?.files||[]);
    if(!files.length)return; // Standard textarea paste only accepts plain text.
    ev.preventDefault();
    if(pasted.length+files.length>2){status('最多粘贴两张图片');return;}
    pasted.push(...files);
    q('[data-pasted]').textContent='已粘贴 '+pasted.length+' 张图片，点击本机预览核对。';
  });
  frame.addEventListener('input', ev=>{
    if(ev.target.closest('[data-form="poster"]')){
      drawing++;draftRendered=false; q('[data-action="png"]').disabled=true;
      if(ev.target.tagName==='SELECT') editorInfo();
    }
  });
  frame.addEventListener('click',async ev=>{
    const button=ev.target.closest('button');
    if(!button || pending) return;
    try{
      if(button.dataset.page){offset=button.dataset.page==='next'?nextOffset:Math.max(0,offset-50);mode='';viewDraft=null;webPreview=null;await fresh(false);}
      else if(button.dataset.sku){ selected=button.dataset.sku;mode='';webPreview=null;sourceAddress='';viewDraft=null;await fresh(); }
      else if(button.dataset.tab){ section=button.dataset.tab;mode=''; viewDraft=null;paint(); }
      else if(button.dataset.mode){
        sourceAddress=q('[data-form="web-read"] [name="url"]')?.value || sourceAddress;
        mode=mode===button.dataset.mode?'':button.dataset.mode;
        if(mode==='link')webPreview=null;
        paint();
      }
      else if(button.dataset.approve){await post('/approve',{sku:selected,draft_id:button.dataset.approve});await fresh();status('该版本已定稿');}
      else if(button.dataset.download){ const {blob,name}=await getBlob(ui,button.dataset.download);saveBlob(blob,name); }
      else if(button.dataset.restore){ viewDraft=byId(detail.drafts,button.dataset.restore);paint(); }
      else if(button.dataset.action==='clear-pasted'){
        pasted=[];q('[data-pasted]').textContent='尚未粘贴图片';
      }
      else if(button.dataset.share && canWrite){
        const draft=byId(detail.drafts,button.dataset.share);
        if(!draft?.approved_at)throw new Error('仅可分享已定稿版本');
        if(shareReady?.id===draft.id){
          // A second click preserves the user gesture even on slow image downloads.
          try{await shareApproved(draft,shareReady.file);status('已交给系统分享面板');}
          catch(err){if(err.name==='AbortError')status('已取消分享');else throw err;}
          return;
        }
        if(!navigator.share || !navigator.canShare || !window.isSecureContext)
          throw new Error('当前环境不支持原生分享，请使用 HTTPS 或下载版本 PNG');
        pending=true;button.disabled=true;
        try{
          const canvas=document.createElement('canvas');
          await draw(canvas,draft.snapshot,ui);
          const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
          if(!blob)throw new Error('无法生成定稿 PNG');
          if(!button.isConnected)return;
          const file=new File([blob],'poster-V'+draft.version+'.png',{type:'image/png'});
          if(!navigator.canShare({files:[file]}))throw new Error('设备不支持分享 PNG，请下载版本 PNG');
          for(const other of frame.querySelectorAll('[data-share]'))other.textContent='准备分享定稿';
          shareReady={id:draft.id,file};
          button.textContent='选择分享目标 · V'+draft.version;
        }finally{pending=false;button.disabled=false;}
      }
      else if(button.dataset.saved){
        const draft=byId(detail.drafts,button.dataset.saved), canvas=document.createElement('canvas');
        await draw(canvas,draft.snapshot,ui);await downloadCanvas(canvas,selected+'-V'+draft.version);
      }
      else if(button.dataset.action==='reload-product'){
        await fresh(); status('已载入当前档案');
      }
      else if(button.dataset.action==='excerpt'){
        const form=q('[data-form="poster"]'), source=byId(detail.sources,form.elements.source_id.value);
        const excerpt=(source?.content || '').split(/\r?\n/).map(s=>s.trim()).filter(s=>s && !/^第 \d+ 页$/.test(s)).join(' ');
        const parts=excerpt.match(/[^。！？.!?]+[。！？.!?]?/g) || [];
        let text='';
        for(const part of parts){ if((text+part).length>160)break; text+=part; }
        if(!text){status('原文较长，请从资料摘录中选取 160 字以内的文案。');return;}
        form.elements.copy.value=text; editorInfo();await renderPreview();
      }
      else if(button.dataset.action==='preview') await renderPreview();
      else if(button.dataset.action==='png' && draftRendered) await downloadCanvas(q('canvas'),selected+'-草稿');
    }catch(err){status(err.message);}
  });
  frame.addEventListener('submit',async ev=>{
    ev.preventDefault();if(pending)return;
    const form=ev.target, type=form.dataset.form, data=formValues(form);
    pending=true;const button=form.querySelector('button:not([type="button"])');
    if(button)button.disabled=true;
    try{
      if(type==='search'){search=data.q.trim();offset=0;mode='';viewDraft=null;await fresh(false);return;}
      if(type==='capture'){
        webPreview=await localPreview(data,[...pasted,...form.elements.pictures.files]);
        mode='web-save';paint();return;
      }
      if(type==='web-read'){
        sourceAddress=data.url;status('正在读取公开网页…');
        webPreview=await post('/web-preview',{sku:selected,url:data.url,include_images:form.elements.include_images.checked});
        mode='web-save';paint();return;
      }
      if(type==='web-save'){
        const images=webPreview.images.filter((_,i)=>form.elements['img_'+i]?.checked);
        await post('/web-save',{sku:selected,title:data.title,content:data.content,url:webPreview.url,requested_url:webPreview.requested_url,images});
        webPreview=null;sourceAddress='';
      } else if(type==='new'){
        await post('/list',data);selected=data.sku.trim();search=selected;offset=0;section='sources';
      } else if(type==='edit'){
        const result=await post('/edit',{...data,expected_revision:Number(data.expected_revision)});
        selected=result.sku;search=selected;offset=0;
      } else if(type==='file'){
        const file=form.elements.file.files[0]; if(!file)throw new Error('请选择文件');
        const limit=/\.pptx?$/i.test(file.name)?16:4;
        if(file.size>limit*1024*1024)throw new Error('该类型文件上限为 '+limit+' MiB');
        await post('/assets',{sku:selected,filename:file.name,base64:await getEncoded(file)});
      } else if(type==='poster'){
        const saved=await post('/drafts',{...data,sku:selected});viewDraft=saved;
      } else {
        await post(type==='note'?'/notes':'/links',{...data,sku:selected});
      }
      mode='';await fresh();status(type==='poster'?'已保存海报新版本':'已保存');
    }catch(err){status(err.message);}finally{pending=false;if(button)button.disabled=false;}
  });
  await productSources(ui,frame,async()=>{
    try {groupRows=(await ui.api('/api/trade/groups')).rows;} catch { groupError=true; }
    await fresh();
  });
}
