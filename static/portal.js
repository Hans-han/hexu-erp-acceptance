// Customer pages use one server-scoped endpoint, including ledger exports.
export async function renderPortal({root,api,esc,money,toast,today}){
  const heading=root.closest?.('#main')?.querySelector('.page-heading h1');
  if(heading && !heading.querySelector('.portal-brand')){
    heading.insertAdjacentHTML('afterbegin','<span class="portal-brand"><span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span>禾序 ERP</span>');
  }
  const downloadIcon='<svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>';
  const metric=(label,value,note)=>'<div class="portal-metric"><dt>'+label+'</dt><dd>'+
    esc(money(value))+'<small>'+esc(note)+'</small></dd></div>';
  const orderRow=r=>'<tr><td><strong>'+esc(r.order_no)+'</strong><small>'+esc(r.ordered_on)+' · 第 '+esc(r.line_no)+' 行</small></td>'+
    '<td>'+esc(r.item_name)+'<small>'+esc(r.sku)+'</small></td>'+
    '<td><span class="portal-state">'+esc(r.status)+'</span></td>'+
    '<td class="num" data-label="数量 / 已退">'+esc(r.qty)+' / '+esc(r.refunded_qty)+'</td>'+
    '<td class="num" data-label="应付金额">'+esc(money(r.ar_cents))+'</td>'+
    '<td class="num" data-label="已核销">'+esc(money(r.received_cents))+'</td></tr>';
  async function load(range={},offset=0){
    const params=new URLSearchParams({...range,offset});
    const data=await api('/api/portal?'+params);
    const {start,end,wallet,rows}=data;
    const balanceNote=!wallet?.balance_date?'等待余额快照':wallet.balance==null?'余额待确认':
      (wallet.balance_fresh?'当日快照':'最早快照 '+wallet.balance_date+'，待更新');
    root.innerHTML='<div class="portal-home"><div class="portal-overview">'+
      '<div class="portal-account"><h2>'+esc(data.client)+'</h2><span>客户编号 '+esc(data.client_id)+'</span></div>'+
      '<form class="portal-range"><label>开始日期<input type="date" name="start" required max="'+esc(today)+'" value="'+esc(start)+'"></label>'+
      '<label>结束日期<input type="date" name="end" required max="'+esc(today)+'" value="'+esc(end)+'"></label>'+
      '<button class="btn" type="submit">查询</button><button class="btn primary" type="button" id="statement">'+downloadIcon+'下载本期账单</button></form></div>'+
      '<dl class="portal-summary">'+metric('客户预存余额',data.unallocated_deposit,'截至 '+end+' 未分配')+
      (wallet?metric('广告余额',wallet.balance,balanceNote)+metric('广告消耗',wallet.spend,end+' 当日'):'')+'</dl>'+
      '<section class="portal-orders"><div class="portal-title"><div><h2>我的订单</h2>'+
      '<p>按下单日期筛选，核销金额为最新值。账单按结算、售后和收付款日期列示。</p></div>'+
      '<nav aria-label="订单分页"><button class="btn" id="prev" '+(offset?'':'disabled')+'>上一页</button>'+
      '<span aria-live="polite">第 '+(1+offset/50)+' 页</span>'+
      '<button class="btn" id="next" '+(data.next_offset==null?'disabled':'')+'>下一页</button></nav></div>'+
      (rows.length?'<div class="portal-scroll"><table aria-label="我的订单"><thead><tr>'+
      '<th>订单号 / 下单日期</th><th>商品 / SKU</th><th>状态</th><th class="num">数量 / 已退</th>'+
      '<th class="num">应付金额</th><th class="num">已核销</th></tr></thead><tbody>'+
      rows.map(orderRow).join('')+'</tbody></table></div>':'<p class="portal-empty">本期暂无订单</p>')+'</section></div>';
    const form=root.querySelector('form');
    const run=async action=>{
      const buttons=root.querySelectorAll('button:not(:disabled)');
      buttons.forEach(b=>b.disabled=true);
      try{await action();}catch(err){toast(err.message,'error');}finally{buttons.forEach(b=>b.disabled=false);}
    };
    form.onsubmit=e=>{e.preventDefault();run(()=>load(Object.fromEntries(new FormData(form))));};
    root.querySelector('#prev').onclick=()=>run(()=>load({start,end},offset-50));
    root.querySelector('#next').onclick=()=>run(()=>load({start,end},data.next_offset));
    root.querySelector('#statement').onclick=()=>run(async()=>{
      if(!form.reportValidity())return;
      const query=new URLSearchParams(new FormData(form));
      query.set('download','1');
      const {filename,content}=await api('/api/portal?'+query);
      const blob=new Blob([Uint8Array.from(atob(content),ch=>ch.charCodeAt(0))],
        {type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'});
      const link=document.createElement('a');
      link.href=URL.createObjectURL(blob);link.download=filename;link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    });
  }
  await load();
}
