// Each refresh reads all three lanes from the same database snapshot.
const lanes = [
  {key:'claims', title:'待认领', target:'#fulfillment', action:'前往认领', empty:'没有待认领的订单行',
    icon:'M4 5h16v14H4z M4 13h5l1 2h4l1-2h5 M12 8v4 M10 10h4'},
  {key:'pending', title:'待发货', action:'查看待发货', empty:'没有等待发货的订单行',
    icon:'M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5v4'},
  {key:'shipped', title:'已发货', action:'查看已发货', empty:'没有处于已发货状态的订单行',
    icon:'M3 17V5h12v12H8 M15 9h4l3 4v4h-1 M15 17h2 M8 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M21 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0'},
];
const number = new Intl.NumberFormat('zh-CN');
const clock = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',
  hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
const svg = path => '<svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7" fill="none"><path d="'+path+'"/></svg>';
const arrow = svg('M5 12h14m-6-6 6 6-6 6');
const refreshIcon = svg('M20 10a8 8 0 1 0-1 7 M20 4v6h-6');

function laneHTML(lane, data, esc) {
  const {key,title,action,icon,empty}=lane;
  const {total,rows}=data;
  if(!Number.isSafeInteger(total)||total<0||!Array.isArray(rows)||rows.length>total||(!rows.length&&total)){
    throw new Error('Invalid lane snapshot');
  }
  const href=lane.target||'#orders?status='+encodeURIComponent(title);
  const cards=rows.map(row=>{
    const claim=key==='claims';
    const link=claim?href:href+'&order_no='+encodeURIComponent(row.order_no);
    const party=claim?'店铺 '+row.shop:row.client;
    const assignment=claim?(row.candidates?.length?'候选团 '+row.candidates.length+' 个':'无匹配团'):row.group_code;
    const label=String(row.order_no)+' / '+row.line_no;
    return '<li><a class="ob-ticket" href="'+esc(link)+'">'+
      '<span class="ob-pair"><strong title="'+esc(label)+'">'+esc(label)+'</strong><b>'+esc(number.format(row.qty))+' 件</b></span>'+
      '<span class="ob-pair ob-party"><span>'+esc(party)+'</span><small>'+esc(assignment)+'</small></span>'+
      '<span class="ob-pair ob-item"><span>'+esc(row.sku)+' · '+esc(row.warehouse)+'</span><time>'+esc(row.ordered_on)+'</time></span>'+
      '</a></li>';
  }).join('');
  const list=cards?'<ul class="ob-list">'+cards+'</ul>':'<p class="ob-empty">'+svg(lane.icon)+empty+'</p>';
  return '<section class="ob-lane ob-'+key+'" aria-labelledby="ob-'+key+'">'+
    '<header><h3 id="ob-'+key+'">'+svg(icon)+title+'</h3><div><strong>'+number.format(total)+'</strong> 行</div></header>'+
    '<div class="ob-lane-tools"><span>'+ (total>rows.length?'显示前 '+rows.length+' 行':'全部 '+total+' 行')+
    '</span><a href="'+esc(href)+'">'+action+arrow+'</a></div>'+list+'</section>';
}

export async function renderBoard(ui) {
  const {root, api, esc, signal, tabState={}}=ui;
  if(signal?.aborted||!root.isConnected)return;
  root.innerHTML='<section class="order-board" aria-label="订单作业看板">'+
    '<div class="ob-tools"><div class="ob-stamp"><h2>履约进度</h2><span role="status">正在读取数据…</span></div>'+
    '<div class="ob-controls"><button type="button" data-board-auto><i aria-hidden="true"></i>每 30 秒刷新</button>'+
    '<button type="button" data-board-refresh>'+refreshIcon+'刷新</button></div></div>'+
    '<p class="ob-error" role="alert" hidden></p><div class="ob-columns"></div>'+
    '<p class="ob-foot">按订单行统计 · 日期为下单日 · 已发货不含误发撤销、已签收和已确认记录</p></section>';
  const board=root.querySelector('.order-board');
  const columns=board.querySelector('.ob-columns');
  const message=board.querySelector('.ob-error');
  const stamp=board.querySelector('[role=status]');
  const manual=board.querySelector('[data-board-refresh]');
  const auto=board.querySelector('[data-board-auto]');
  let timer, active=false, lastHTML='', disposed=false;
  tabState.autoRefresh ??= true;
  function dispose(){
    disposed=true;
    clearTimeout(timer);
    document.removeEventListener('visibilitychange',onVisibility);
  }
  function schedule(){
    clearTimeout(timer);
    if(!disposed&&tabState.autoRefresh&&!document.hidden)timer=setTimeout(load,30000);
  }
  function onVisibility(){
    if(document.hidden)clearTimeout(timer);
    else if(tabState.autoRefresh)load();
  }
  async function load(){
    if(disposed||!board.isConnected)return dispose();
    if(active)return;
    clearTimeout(timer);
    active=true;
    manual.disabled=true;
    columns.setAttribute('aria-busy','true');
    try{
      const data=await api('/api/trade/orders?board=1',{signal});
      if(disposed||!board.isConnected)return dispose();
      const html=lanes.map(lane=>laneHTML(lane,data[lane.key],esc)).join('');
      if(lastHTML!==html){
        const focus=columns.contains(document.activeElement)?document.activeElement.getAttribute('href'):null;
        const scrolls=[...columns.querySelectorAll('.ob-lane')].map(l=>l.querySelector('ul')?.scrollTop);
        columns.innerHTML=html;
        lastHTML=html;
        columns.querySelectorAll('.ob-lane').forEach((el,i)=>{
          const list=el.querySelector('ul');
          if(list&&scrolls[i])list.scrollTop=scrolls[i];
        });
        if(focus)Array.from(columns.querySelectorAll('a')).find(a=>a.getAttribute('href')===focus)?.focus({preventScroll:true});
      }
      stamp.textContent='更新于 '+clock.format(new Date())+' 北京时间';
      message.hidden=true;
    }catch(err){
      if(disposed||signal?.aborted)return;
      if(!lastHTML)stamp.textContent='尚未获取数据';
      message.textContent=lastHTML?'刷新失败，当前显示上次成功读取的数据。请重试。':'无法读取作业数据，请点击刷新重试。';
      message.hidden=false;
    }finally{
      active=false;
      manual.disabled=false;
      columns.setAttribute('aria-busy','false');
      schedule();
    }
  }
  signal?.addEventListener('abort',dispose,{once:true});
  document.addEventListener('visibilitychange',onVisibility);
  auto.setAttribute('aria-pressed',String(tabState.autoRefresh));
  auto.onclick=()=>{
    tabState.autoRefresh=!tabState.autoRefresh;
    auto.setAttribute('aria-pressed',String(tabState.autoRefresh));
    schedule();
  };
  manual.onclick=load;
  await load();
}
