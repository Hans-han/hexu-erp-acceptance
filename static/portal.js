// Customer pages use one server-scoped endpoint, including ledger exports.
export async function renderPortal({root,api,esc,money,toast,today}){
  async function load(range={},offset=0){
    const params=new URLSearchParams({...range,offset});
    const data=await api('/api/portal?'+params);
    const {start,end,wallet,rows}=data;
    const columns=['下单日期','订单号','行号','商品','SKU','数量','已退','状态','应付金额','已核销'];
    const orders=rows.map(r=>'<tr>'+[r.ordered_on,r.order_no,r.line_no,r.item_name,r.sku,r.qty,
      r.refunded_qty,r.status,money(r.ar_cents),money(r.received_cents)].map(v=>'<td>'+esc(v)+'</td>').join('')+'</tr>').join('');
    const balance=wallet?'<section class="panel"><h2>广告账户</h2><p>'+esc(end)+' 消耗 '+money(wallet.spend)+
      ' · 广告余额 '+money(wallet.balance)+' · '+(wallet.balance_fresh?'当日快照':wallet.balance_date?
      '最早快照 '+esc(wallet.balance_date)+'，待更新':'余额待确认')+'</p></section>':'';
    root.innerHTML='<div class="stack"><section class="panel"><div class="panel-head"><h2>'+esc(data.client)+
      ' · #'+esc(data.client_id)+'</h2></div><form class="actions">'+
      '<label>从 <input type="date" name="start" required max="'+esc(today)+'" value="'+esc(start)+'"></label>'+
      '<label>至 <input type="date" name="end" required max="'+esc(today)+'" value="'+esc(end)+'"></label>'+
      '<button class="btn primary">查询</button><button class="btn" type="button" id="statement">下载本期账单</button></form>'+
      '<p class="muted">订单按下单日期筛选，显示最新核销情况。账单按实际结算、售后与收付款日期列示。</p></section>'+
      '<section class="panel"><h2>客户预存</h2><p>截至 '+esc(end)+' 未分配余额 '+money(data.unallocated_deposit)+'</p></section>'+
      balance+'<section class="panel"><div class="panel-head"><h2>我的订单</h2><div class="actions">'+
      '<button class="btn" id="prev" '+(offset?'':'disabled')+'>上一页</button>第 '+(1+offset/50)+' 页'+
      '<button class="btn" id="next" '+(data.next_offset==null?'disabled':'')+'>下一页</button></div></div>'+
      (orders?'<div class="table-wrap"><table><thead><tr>'+columns.map(c=>'<th>'+c+'</th>').join('')+
      '</tr></thead><tbody>'+orders+'</tbody></table></div>':'<p class="muted">本期暂无订单。</p>')+'</section></div>';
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
