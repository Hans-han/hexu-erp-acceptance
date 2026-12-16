// These are Jackyun finance records. Do not merge them with retail lines or ERP entries.
const kinds = {
  customer_balance:'客户余额', supplier_balance:'供应商余额', payable:'应付单', sales:'销售财务单',
};
const columns = {
  company:'公司', unit:'往来单位', date:'单据日期', bill_no:'单号', status:'单据状态',
  writeoff:'核销状态', amount_cents:'原单金额', available_cents:'可用余额',
  income_cents:'收入', outgo_cents:'支出',
};

const TS_RE = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01]) ([01]\d|2[0-3]):[0-5]\d:[0-5]\d$/;
const REASONS = Object.assign(Object.create(null), {
  pending: '本轮查询已达上限，这类资料将在下轮继续采集。',
  upstream_null: '吉客云返回空指针异常（0030099009）。',
  upstream: '未能取得吉客云响应。',
  validation: '吉客云数据未通过范围、金额或分页核验。',
});

export function financeSyncNotice(data) {
  if (!data || typeof data !== 'object') return '';
  if (!data.sync_error && data.state !== 'error') return '';
  const code = typeof data.sync_error === 'string' ? data.sync_error : '';
  const reason = REASONS[code] || '财务数据暂不可用。';
  const attempt = typeof data.attempted_at === 'string' && TS_RE.test(data.attempted_at) ? data.attempted_at : '';
  const hasPrior = ['ready','stale'].includes(data.state) && typeof data.observed_at === 'string' && TS_RE.test(data.observed_at);
  const head = attempt ? `最近尝试时间 ${attempt}（北京）。` : '';
  const tail = hasPrior ? '下方仅展示上次成功同步的记录。' : '暂无可核对的数据，不能据此认定欠款为零。';
  return head + reason + tail;
}

export function financeEvidence(host, page, ui) {
  const {api,esc,money,signal} = ui;
  const choices = page==='supplier' ? ['payable','supplier_balance'] : Object.keys(kinds);
  const tab = ui.tabState || {};
  const state = tab.financeEvidence ||= {kind:choices[0], q:'', offset:0};
  const panel = document.createElement('section');
  panel.id = 'finance-evidence';
  panel.className = 'panel rc-daily rc-overview';
  panel.hidden = true;
  panel.innerHTML = '<div class="rc-bar"><h2>吉客云财务 <span class="badge">只读</span></h2>'+
    '<button type="button" data-finance-refresh>重新读取</button></div>'+
    '<div class="actions" role="group" aria-label="财务资料类型">'+choices.map(kind=>
      '<button type="button" data-kind="'+kind+'">'+kinds[kind]+'</button>').join('')+'</div>'+
    '<form class="rc-filters" role="search"><label>搜索财务记录<input type="search" maxlength="100" placeholder="公司、往来单位或单号" autocomplete="off"></label>'+
      '<div class="actions"><button type="submit" class="primary">查询</button><button type="button" data-finance-clear>重置</button></div></form>'+
    '<div role="status"></div><div data-finance-results></div>';
  host.append(panel);
  const form = panel.querySelector('form'), q = form.querySelector('input');
  const status = panel.querySelector('[role=status]'), results = panel.querySelector('[data-finance-results]');
  q.value=state.q;
  let request, timer;
  function stop() {
    clearTimeout(timer);
    request?.abort();
    request=null;
  }
  function hide() {
    stop();
    panel.hidden=true;
    results.replaceChildren();
    status.textContent='';
  }
  function col(k,balance) {
    if(balance && k==='date') return '月份';
    if(balance && k==='amount_cents') return '期末余额';
    return columns[k];
  }
  function cell(row,k) {
    const v=row[k];
    if(k.endsWith('_cents')) return Number.isSafeInteger(v) ? esc(money(v)) : '—';
    return v==null||v==='' ? '—' : esc(v);
  }
  function syncNotice(data) {
    if(!data.sync_error) return '';
    const summary=data.sync_error==='pending'?'待续采':'本次同步失败';
    return '<p class="rc-gap"><strong>'+kinds[data.kind]+summary+'</strong>。'+esc(financeSyncNotice(data))+'</p>';
  }
  function render(data) {
    const {kind,start,end,observed_at,rows,total,offset,limit,next_offset}=data;
    if(kind!==state.kind) throw Error();
    if(data.state==='error' && data.sync_error) {
      status.innerHTML=syncNotice(data)+'<a class="text-link" href="#center">查看平台连接中心 →</a>';
      return;
    }
    if(data.state==='unconfigured') {
      status.innerHTML='<div class="rc-origin"><strong>'+kinds[kind]+'尚无同步数据</strong>'+
       '<p>请管理员在吉客云核实本账套的「'+kinds[kind]+'」查询权限，授权后启用对应财务同步。'+
       '销售单和库存无法证明欠款、实收或核销金额。</p><a class="text-link" href="#center">查看平台连接中心 →</a></div>';
      return;
    }
    if(!['ready','stale'].includes(data.state) || !observed_at || !Array.isArray(rows) ||
       !Number.isSafeInteger(total) || total<0 || !Number.isSafeInteger(limit) || limit<1 ||
       offset!==state.offset || rows.length!==Math.max(0,Math.min(limit,total-offset)) ||
       next_offset!==(offset+limit<total?offset+limit:null)) throw Error();
    const balance=kind.endsWith('_balance');
    const period=balance?'余额月份':kind==='payable'?'单据日期':'创建时间';
    const limited=data.bill_source!=null && data.bill_source!=='';
    if(limited && (typeof data.bill_source!=='string' || !/^\d+(,\d+)*$/.test(data.bill_source))) throw Error();
    const source=limited?'仅含来源代码 '+esc(data.bill_source)+' · ':'';
    const note=balance?'余额按月份逐条列出，不能跨月相加。':
      kind==='payable'?'收入和支出按吉客云原单分别列示，不能据此认定已付款。':'原单金额沿用吉客云口径，未推算收付方向。';
    status.innerHTML=syncNotice(data)+(data.state==='stale'?'<p class="rc-gap">数据更新延迟，仅供历史核对。</p>':'')+
      '<div class="rc-origin">'+(start&&end?period+' '+esc(start)+' 至 '+esc(end)+' · ':'')+source+
      (data.sync_error?'上次同步成功于 ':'同步于 ')+esc(observed_at)+'（北京）<p>'+note+'仅显示可确认的人民币金额，缺失项用「—」标明。不写入 ERP 台账。</p></div>';
    if(!rows.length) {
      const empty=(state.q?'没有符合条件的财务记录。':'本期查到 0 笔'+kinds[kind]+'。')+
        '结果仅限上述期间'+(limited?'、来源代码 '+esc(data.bill_source):'')+(state.q?'和当前关键词':'')+'，不能据此认定欠款为零。';
      results.innerHTML='<p class="empty">'+(offset?'同步内容已变化，请返回首页。':empty)+'</p>'+
       (offset?'<button data-finance-offset="0">首页</button>':'');
      return;
    }
    const fields=balance?['unit','company','date','amount_cents','available_cents']:
      ['bill_no','company','unit','date','status','writeoff',...(kind==='payable'?['income_cents','outgo_cents']:['amount_cents'])];
    const align=k=>k.endsWith('_cents')?' class="num"':'';
    results.innerHTML='<div class="rc-bar"><b>共 '+total+' 条</b><div class="actions">'+
      (offset?'<button data-finance-offset="0">首页</button><button data-finance-offset="'+Math.max(0,offset-limit)+'">上一页</button>':'')+
      '第 '+(Math.floor(offset/limit)+1)+' / '+Math.ceil(total/limit)+' 页'+
      (next_offset===null?'':'<button data-finance-offset="'+next_offset+'">下一页</button>')+'</div></div>'+
      '<div class="table-wrap"><table aria-label="'+kinds[kind]+'"><thead><tr>'+
      fields.map(k=>'<th'+align(k)+'>'+col(k,balance)+'</th>').join('')+'</tr></thead><tbody>'+
      rows.map(row=>'<tr>'+fields.map(k=>'<td data-label="'+col(k,balance)+'"'+align(k)+'>'+cell(row,k)+'</td>').join('')+'</tr>').join('')+
      '</tbody></table></div>';
  }
  async function read() {
    stop();
    const current = request = new AbortController();
    const query = new URLSearchParams({source:'jackyun',view:'finance',kind:state.kind,q:state.q,offset:state.offset});
    let data;
    try { data=await api('/api/trade/orders?'+query,{signal:current.signal}); }
    catch { data={kind:state.kind,state:'error'}; }
    if(request===current && !signal?.aborted && host.isConnected) return data;
  }
  async function show(initial) {
    panel.hidden=false;
    for(const btn of panel.querySelectorAll('[data-kind]')){
      const chosen=btn.dataset.kind===state.kind;
      btn.setAttribute('aria-pressed',String(chosen));
      btn.classList.toggle('primary',chosen);
    }
    results.replaceChildren();
    status.textContent='正在读取'+kinds[state.kind]+'…';
    const data=initial||await read();
    if(!data || panel.hidden) return;
    try { render(data); }
    catch {
      results.replaceChildren();
      status.textContent='未能读取'+kinds[state.kind]+'，请重新读取或联系管理员检查同步记录。';
    }
  }
  function search(offset=0) {
    state.q=q.value.trim();
    state.offset=offset;
    return show();
  }
  form.onsubmit=e=>{e.preventDefault();search();};
  q.oninput=e=>{
    stop();
    state.q=q.value;
    state.offset=0;
    results.replaceChildren();
    status.textContent='正在筛选…';
    if(!e.isComposing) timer=setTimeout(search,250);
  };
  panel.onclick=e=>{
    const btn=e.target.closest('button');
    if(!btn) return;
    if(btn.dataset.kind) {
      state.kind=btn.dataset.kind;
      q.value='';
      return search();
    }
    if(btn.dataset.financeOffset!=null) return search(Number(btn.dataset.financeOffset));
    if(btn.hasAttribute('data-finance-clear')) {q.value='';q.focus();return search();}
    if(btn.hasAttribute('data-finance-refresh')) return search();
  };
  signal?.addEventListener('abort',hide,{once:true});
  async function preferred() {
    const first = await read();
    if(!first || (first.state==='ready' && first.total>0)) return first;
    const alternatives = Array.isArray(first.available_kinds) ? first.available_kinds : [];
    let preferred=first;
    for(const k of choices) {
      if(k===first.kind || !alternatives.includes(k)) continue;
      state.kind=k;
      const other=await read();
      if(!other) return;
      if(other.state==='ready' && other.total>0) return other;
      if(preferred.state==='unconfigured' || preferred.state==='error') preferred=other;
    }
    state.kind=preferred.kind;
    return preferred;
  }
  return {hide,show,preferred};
}
