import {columnClasses} from './table-columns.js';
const h = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const bjt = () => new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10);
const localStamp = value => String(value||'').replace('T',' ');
const bjNow = () => new Date(Date.now()+8*3600000).toISOString().slice(0,19);
const timeInput = (name,value) => input(name,value,'datetime-local','step="1" required');
const reference = prefix => prefix + '-' + Date.now().toString(36).toUpperCase() + '-' + Math.random().toString(36).slice(2,7).toUpperCase();
const badge = (label, cls='') => '<span class="badge '+cls+'">'+h(label)+'</span>';
const button = (key, label, primary=false, extra='') => '<button type="button" class="btn '+(primary?'primary':'secondary')+'" data-action="'+key+'" '+extra+'>'+h(label)+'</button>';
const tiny = (key, label, index) => '<button type="button" class="tr-link" data-action="'+key+'" data-index="'+index+'">'+h(label)+'</button>';
const select = (name, items, selected) => '<select name="'+name+'">'+items.map(([value, label]) =>
  '<option value="'+h(value)+'" '+(String(value)===String(selected)?'selected':'')+'>'+h(label)+'</option>').join('')+'</select>';
const input = (name,value='',kind='text',opts='required') => '<input name="'+name+'" type="'+kind+'" value="'+h(value)+'" '+opts+'>';
const field = (label, control) => '<label>'+h(label)+control+'</label>';
const table = (headers, body) => {
  const classes=columnClasses(headers);
  return '<div class="table-wrap"><table><thead><tr>'+headers.map((k,i)=>'<th'+classes[i]+'>'+h(k)+'</th>').join('')+'</tr></thead><tbody>'+
  (body.length?body.map(row=>'<tr>'+row.map((cell,i)=>'<td'+classes[i]+'>'+cell+'</td>').join('')+'</tr>').join(''):'<tr><td colspan="'+headers.length+'" class="empty">暂无匹配记录</td></tr>')+'</tbody></table></div>';
};
const title = (name, action='') => '<div class="panel-head"><h3>'+h(name)+'</h3><div class="actions">'+action+'</div></div>';
const stats = items => '<div class="stats-grid">'+items.map(([label,value])=>'<div class="stat"><span class="muted">'+h(label)+'</span><strong>'+h(value)+'</strong></div>').join('')+'</div>';
const listSearch = (placeholder, value='') => '<input class="tr-search" data-search type="search" aria-label="'+h(placeholder)+'" placeholder="'+h(placeholder)+'" value="'+h(value)+'">';
const rankLabels = ['待发货','已发货','已签收','已确认'];
const statusBadge = status => badge(status, {'进行中':'good','已确认':'good','待开团':'warn','待发货':'warn'}[status] || '');
const codeOf = s => '<small class="muted">'+h(s)+'</small>';
const stacked = (main,sub) => '<div class="tr-stack-text"><strong>'+h(main)+'</strong>'+codeOf(sub)+'</div>';
const cash = (money,v) => v===null || v===undefined ? '<span class="muted">待补</span>' : h(money(v));
const toYuan = cents => cents == null ? '' : (cents/100).toFixed(2);
const priceInput = (name, value, optional=false) => input(name,toYuan(value),'number','step="0.01" min="0" '+(optional?'':'required'));
const qtyInput = (name,value,min=0) => input(name,value,'number','step="1" min="'+min+'" required');
function cents(value) {
  if (value === null || value === '') return null;
  if (!/^\d+(\.\d{1,2})?$/.test(value)) throw new Error('金额最多保留两位小数');
  const [yuan, fen=''] = value.split('.');
  return Number(yuan)*100 + Number(fen.padEnd(2,'0'));
}
function rowAmount(money, order, kind) {
  const total=order[kind+'_total_cents'],unit=order[kind+'_cents'];
  if (total==null) return '<span class="muted">待补</span>';
  if (unit!=null && unit*order.qty===total) return cash(money,unit);
  return '<span>'+cash(money,total)+'</span><small class="muted">（行总额）</small>';
}
function refundPortion(total, previous, ordered, returned, qty) {
  if (total==null) return null;
  if (!qty) return 0;
  const denominator=2n*BigInt(ordered);
  const cumulative=(2n*BigInt(total)*BigInt(returned+qty)+BigInt(ordered))/denominator;
  return Math.max(0,Number(cumulative)-previous);
}
function formData(form) { return Object.fromEntries(new FormData(form)); }

function styles() {
  if (document.getElementById('trade-style')) return;
  const sheet = document.createElement('style');
  sheet.id = 'trade-style';
  sheet.textContent = '.tr-link{background:transparent;border:0;color:#185f59;text-decoration:underline;text-underline-offset:3px;cursor:pointer;padding:3px 5px;font:inherit;white-space:nowrap}.tr-stack-text{display:grid;gap:3px}.tr-dialog{border:1px solid #dadfdc;border-radius:12px;background:#fff;color:#182823;width:min(760px,93vw);max-height:88vh;padding:22px;box-shadow:0 15px 75px #17312d35}.tr-dialog::backdrop{background:#13272360}.tr-dialog h3{margin:0}.tr-dialog .form-grid{margin:18px 0;display:grid;grid-template-columns:repeat(auto-fit,minmax(195px,1fr));gap:13px}.tr-dialog label{display:grid;gap:6px;min-width:0}.tr-field-warn{font-size:12px;color:#a3392a;line-height:1.4;overflow-wrap:anywhere}.tr-dialog input,.tr-dialog select,.tr-dialog textarea{max-width:100%;width:100%}.tr-dialog textarea{min-height:60px}.tr-dialog .actions{display:flex;justify-content:flex-end;gap:8px}.tr-dialog .tr-error{color:#a3392a}.tr-search{min-width:180px;max-width:100%;width:280px}.tr-panel{margin:16px 0}.tr-controls{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}.tr-actions{display:flex;gap:6px;align-items:center;flex-wrap:wrap}.tr-dialog .table-wrap{max-height:55vh;overflow:auto}.tr-detail{display:flex;flex-wrap:wrap;gap:10px 22px;margin:16px 0;color:#51605a}.tr-detail p{margin:0}.stats-grid .stat strong{display:block;margin-top:5px}.tr-control-select{margin-bottom:8px}.tr-help{font-size:13px;color:#63736d}.tr-dialog button.close{font-size:18px;padding:2px 12px}.tr-stack{display:grid;gap:12px}.tr-csv{white-space:nowrap}';
  document.head.append(sheet);
}
function modal(heading,html,{submitLabel='保存',onSubmit,onOpen,large=false}={}) {
  const dlg=document.createElement('dialog');
  dlg.className='tr-dialog module-root';
  if (large) dlg.style.width='min(1060px,95vw)';
  dlg.innerHTML='<div class="panel-head"><h3>'+h(heading)+'</h3><button type="button" class="btn secondary close" aria-label="关闭">×</button></div>'+
    (onSubmit?'<form>'+html+'<p class="tr-error" role="alert"></p><div class="actions"><button type="button" class="btn secondary cancel">取消</button><button type="submit" class="btn primary">'+h(submitLabel)+'</button></div></form>':html);
  document.body.append(dlg);
  dlg.addEventListener('close',()=>dlg.remove(),{once:true});
  dlg.querySelector('.close').onclick=()=>dlg.close();
  if (onSubmit) {
    dlg.querySelector('.cancel').onclick=()=>dlg.close();
    dlg.querySelector('form').onsubmit=async e=>{
      e.preventDefault();
      const form=e.currentTarget;
      const save=form.querySelector('[type=submit]');
      save.disabled=true;
      try {
        await onSubmit(formData(form),form);
        dlg.close();
      } catch(err) { dlg.querySelector('.tr-error').textContent=err.message || String(err); }
      finally { save.disabled=false; }
    };
  }
  dlg.showModal(); if (onOpen) onOpen(dlg);
  return dlg;
}

function downloadCSV(filename, csv) {
  const url=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}));
  const a=document.createElement('a'); a.href=url; a.download=filename; a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1500);
}

function groupCalendar(groups, month, selectedDay, canOperate) {
  const dayMs = 86400000;
  const parseYmd = s => {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
    if (!m) return null;
    const y = +m[1], mo = +m[2], d = +m[3];
    const ms = Date.UTC(y, mo - 1, d);
    const dt = new Date(ms);
    return dt.getUTCFullYear() === y && dt.getUTCMonth() === mo - 1 && dt.getUTCDate() === d ? ms : null;
  };
  const fmtZh = ymd => {
    const [y, m, d] = ymd.split('-');
    return y + '年' + Number(m) + '月' + Number(d) + '日';
  };
  const today = bjt();
  const baseYm = /^\d{4}-\d{2}$/.test(String(month || '')) ? String(month) : today.slice(0, 7);
  const [yr, mo] = baseYm.split('-').map(Number);
  const firstMs = Date.UTC(yr, mo - 1, 1);
  const offset = (new Date(firstMs).getUTCDay() + 6) % 7;
  const daysInMonth = new Date(Date.UTC(yr, mo, 0)).getUTCDate();
  const totalCells = Math.ceil((offset + daysInMonth) / 7) * 7;
  const gridStartMs = firstMs - offset * dayMs;
  const gridEndMs = gridStartMs + (totalCells - 1) * dayMs;

  const list = Array.isArray(groups) ? groups : [];
  const diff = new Int32Array(totalCells + 1);
  for (let i = 0; i < list.length; i++) {
    const g = list[i];
    if (!g) continue;
    const sMs = parseYmd(g.starts_at);
    if (sMs === null) continue;
    let eMs = parseYmd(g.ends_at);
    if (eMs === null || eMs < sMs) continue;
    if (eMs < gridStartMs || sMs > gridEndMs) continue;
    const i0 = Math.max(0, Math.round((sMs - gridStartMs) / dayMs));
    const i1 = Math.min(totalCells - 1, Math.round((eMs - gridStartMs) / dayMs));
    if (i0 <= i1) {
      diff[i0] += 1;
      diff[i1 + 1] -= 1;
    }
  }

  const picked = parseYmd(selectedDay) !== null ? String(selectedDay).slice(0, 10) : '';
  const weeks = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  let cells = '';
  let running = 0;
  for (let i = 0; i < totalCells; i++) {
    running += diff[i];
    const dt = new Date(gridStartMs + i * dayMs);
    const ymd = dt.toISOString().slice(0, 10);
    const inMonth = dt.getUTCFullYear() === yr && dt.getUTCMonth() === mo - 1;
    const isToday = ymd === today;
    const isSelected = ymd === picked;
    const cls = ['tr-calendar-day'];
    if (!inMonth) cls.push('is-out');
    if (isToday) cls.push('is-today');
    if (isSelected) cls.push('is-selected');
    if (running > 0) cls.push('has-groups');
    const aria = fmtZh(ymd) + (isToday ? '（今天）' : '') + (running > 0 ? '，' + running + '个团次' : '，未录入团次');
    cells += '<button type="button" class="' + cls.join(' ') + '" data-action="pick-day" data-day="' + h(ymd) + '" aria-pressed="' + (isSelected ? 'true' : 'false') + '" aria-label="' + h(aria) + '">' +
      '<span class="tr-calendar-num">' + dt.getUTCDate() + '</span>' +
      (running > 0 ? '<span class="tr-calendar-count">' + running + '团</span>' : '') +
      '</button>';
  }

  const emptyHint = list.length ? '' : '<p class="tr-calendar-empty">尚未录入开团排期。'+
    (canOperate ? '选择开团日，先建团次，商品和价格可后补。' : '由运营或管理员登记客户、品牌和起止时间。当前账号只读。')+'</p>';
  const footerText = picked ? '已选 '+h(fmtZh(picked)) : '选择日期查看当天的团次';
  return '<div class="tr-calendar">' +
    '<div class="tr-calendar-head">' +
      '<div class="tr-calendar-title">' + yr + '年' + mo + '月</div>' +
      '<div class="tr-calendar-nav">' + button('prev-month', '上月') + button('this-month', '本月') + button('next-month', '下月') + '</div>' +
    '</div>' +
    emptyHint +
    '<div class="tr-calendar-weekdays">' + weeks.map(w => '<span>' + w + '</span>').join('') + '</div>' +
    '<div class="tr-calendar-grid">' + cells + '</div>' +
    '<div class="tr-calendar-foot">' +
      '<div class="tr-calendar-selected">' + footerText + '</div>' +
      '<div class="tr-calendar-actions">' + (picked ? button('clear-day', '清除选择') : '') + '</div>' +
    '</div>' +
  '</div>';
}

function shiftMonth(month, delta) {
  const m = /^(\d{4})-(\d{2})$/.exec(String(month || ''));
  const base = m ? new Date(Date.UTC(+m[1], +m[2] - 1 + Number(delta || 0), 1)) : new Date(Date.now() + 8 * 3600000);
  return base.getUTCFullYear() + '-' + String(base.getUTCMonth() + 1).padStart(2, '0');
}

function stockStats(rows) {
  if (!rows || !rows.length) return '';
  const own = rows.filter(r => r.kind === '自有');
  const ownAvailable = !own.length ? '—' : own.some(r => r.available == null) ? '待确认' : own.reduce((s, r) => s + Number(r.available), 0);
  const reserved = rows.some(r=>r.reserved==null) ? '待确认' : rows.reduce((s,r)=>s+r.reserved,0);
  const pendingCount = rows.filter(r => r.on_hand == null || r.available == null).length;
  return stats([
    ['仓库货品', rows.length],
    ['自有仓可用件数', ownAvailable],
    ['待发占用', reserved],
    ['库存待确认', pendingCount]
  ]);
}

export async function renderTrade(page,ui) {
  const {root,api,money,toast}=ui;
  const canOperate=['admin','editor','operations'].includes(ui.role);
  const canEditGroups=canOperate || (page==='groups' && ui.canEditGroups===true);
  const canFinance=['admin','editor','finance'].includes(ui.role);
  const readonly=page==='settlements'?!canFinance:!canOperate;
  styles();
  const get = (path, options) => api('/api/trade'+path, options);
  const post = (path,body) => api('/api/trade'+path,{method:'POST',body});
  const reload = async () => { await renderTrade(page,ui); };
  const saved = async(msg='已保存')=>{ await reload(); toast(msg); };
  const getRows = async path => (await get(path)).rows;
  const grouping = page==='groups';
  const stockPage = page==='inventory';
  const finances = page==='settlements';
  const tradePage = page==='orders';
  if (!(grouping||stockPage||finances||tradePage)) return;
  const state=ui.tabState||{};
  let search=state.search||'', side=state.side||'ar';
  let groups=[], orders=[], stock=[], ar=[], ap=[];
  let offset=state.orderOffset||0, nextOffset=null, pending=null;
  const groupFilter=ui.params?.get('group')||ui.params?.get('group_code');
  const orderStatus=ui.params?.get('status'), orderNumber=ui.params?.get('order_no');
  const orderScope=[groupFilter,orderStatus,orderNumber].filter(Boolean).join(' · ');
  if (grouping) groups=await getRows('/groups');
  let source, report, reportError;
  if (stockPage) {
    const model=await get('/stock?include_jackyun=1',{signal:ui.signal});
    stock=model.rows;
    source=model.stock_source;
    report=model.jackyun;
    reportError=model.report_error;
  }
  const catalog=stockPage && report?.kind==='inventory';
  let warehouse=state.warehouse||'', availability=state.availability||'', catalogPage=0;
  let excludeTest = !!state.excludeTest;
  if(catalog && !report.rows.some(r=>r.warehouseId===warehouse)) warehouse='';
  let month=state.month||bjt().slice(0,7), selectedDay=state.selectedDay||'';
  function orderFilter() {
    const query=new URLSearchParams();
    if(groupFilter) query.set('group_code',groupFilter);
    if(orderStatus){query.set('status',orderStatus);query.set('active_only','1');}
    if(orderNumber) query.set('order_no',orderNumber);
    if(search.trim()) query.set('q',search.trim());
    return query;
  }
  async function loadPage(start) {
    pending?.abort();
    const request=new AbortController();
    pending=request;
    const query=orderFilter();
    query.set('offset',start);
    try {
      const page=await get('/orders?'+query,{signal:request.signal});
      if(request!==pending || !root.isConnected) return false;
      orders=page.rows;
      state.orderOffset=offset=start;
      nextOffset=page.next_offset;
      return true;
    } catch(err) {
      if(err.name==='AbortError') return false;
      throw err;
    }
  }
  if (tradePage) {
    if(state.orderGroup!==groupFilter) offset=0;
    state.orderGroup=groupFilter;
    if(!await loadPage(offset)) return;
  }
  if (finances) [ar,ap]=await Promise.all([getRows('/settlements?side=ar'),getRows('/settlements?side=ap')]);
  if (!root.isConnected) return;
  let visible=[];
  const searchable=(...str)=>str.some(v=>String(v??'').toLowerCase().includes(search.trim().toLowerCase()));
  function main() {
    if (grouping) {
      const summary=groups.length ? stats([['团次数',groups.length],['进行中',groups.filter(g=>g.status==='进行中').length],
        ['有效订单',groups.reduce((n,g)=>n+g.orders,0)],
        ['已知净销售额',money(groups.reduce((s,g)=>s+g.sales,0))]]) : '';
      const actions=button('refresh','刷新')+(groups.length?button('client-performance','按客户汇总'):'')+
        button('check-group-stock','开团前查库存')+(canEditGroups?button('add-group','新建团次',true):'');
      root.innerHTML=summary+'<section class="panel tr-panel">'+title('开团排期',actions)+
        groupCalendar(groups,month,selectedDay,canEditGroups)+'</section>'+
        (groups.length ? '<section class="panel tr-panel">'+title(selectedDay?selectedDay+' 当日团次':'全部团次')+
          '<div class="tr-controls">'+listSearch('搜索团名、客户、品牌或团号',search)+'</div><div data-list></div></section>' : '');
    } else if (tradePage) {
      const missing=orders.filter(o=>o.rank>=0&&o.retail_total_cents===null).length;
      root.innerHTML=stats([['本页订单行',orders.length],['本页销售件数',orders.reduce((s,o)=>s+(o.rank>=0 && o.line_role!=='gift'?o.qty:0),0)],
        ['本页已退件数',orders.reduce((s,o)=>s+o.refunded_qty,0)],['本页实付待补',missing]])+
        '<section class="panel tr-panel">'+title(orderScope?'订单明细 · '+orderScope:'订单明细',(orderScope?'<a class="text-link" href="#orders">清除筛选</a>':'')+button('export','导出明细')+(readonly?'':button('add-order','登记订单',true)))+
        '<div class="tr-controls">'+listSearch('搜索订单号、SKU、团号或客户',search)+'</div><div data-list></div><div class="actions">'+
        (offset ? button('prev','上一页') : '')+'第 '+(1+Math.floor(offset/50))+' 页'+(nextOffset!=null ? button('next','下一页') : '')+'</div></section>';
    } else if (stockPage) {
      if(catalog) {
        root.innerHTML=catalogHeader()+'<section class="panel tr-panel tr-catalog">'+
          title('库存明细',stock.length?button('moves','ERP 库存流水'):'')+catalogControls()+'<div data-list></div></section>';
        root.querySelector('[name=warehouse]').onchange=e=>{
          state.warehouse=warehouse=e.target.value; catalogPage=0; paintList();
        };
        root.querySelector('[name=excludeTest]')?.addEventListener('change',e=>{
          state.excludeTest=excludeTest=e.target.checked;catalogPage=0;paintList();
        });
        root.querySelector('[name=availability]').onchange=e=>{
          state.availability=availability=e.target.value; catalogPage=0; paintList();
        };
      } else root.innerHTML=stockSourcePanel()+stockStats(stock)+
        (stock.length||report?.rows.length ? '<section class="panel tr-panel">'+title('库存明细',stock.length?button('moves','库存流水'):'')+
          '<div class="tr-controls">'+listSearch('搜索 SKU、商品、仓库、货主或条码',search)+'</div><div data-list></div></section>' : '');
    } else {
      root.dataset.ledger = ar.length || ap.length ? 'ready' : 'empty';
      const sum=(a,key)=>a.length ? money(a.reduce((s,r)=>s+r[key],0)) : '—';
      root.innerHTML=stats([['客户未收',sum(ar,'balance')],['品牌未付',sum(ap,'balance')],
        ['已核销收款',sum(ar,'paid')],['已核销付款',sum(ap,'paid')]])+
        (ar.length||ap.length?'':'<p class="rc-source-note">尚未登记往来账。确认客户供货价、品牌结算价和收付款凭证后，才能核算未收未付。</p>')+
        '<section class="panel tr-panel">'+title('往来对账',button('vouchers','收付款流水'))+'<div class="tr-controls"><div class="tr-actions">'+
        button('ar','客户应收',side==='ar')+button('ap','品牌应付',side==='ap')+'</div>'+listSearch('搜索往来单位',search)+'</div><div data-list></div></section>';
    }
    paintList();
    let searchTimer;
    const inputEl=root.querySelector('[data-search]');
    if(inputEl) inputEl.oninput=e=>{
      state.search=search=e.target.value; catalogPage=0;
      clearTimeout(searchTimer);
      if(tradePage) pending?.abort();
      searchTimer=setTimeout(async()=>{
        if(!root.isConnected) return;
        if(!tradePage) {paintList();return;}
        try {
          if(await loadPage(0)) {
            const focused=document.activeElement===e.target;
            main();
            if(focused) root.querySelector('[data-search]').focus();
          }
        } catch(err) {toast(err.message);}
      },250);
    };
    root.onclick=async e=>{
      const b=e.target.closest('[data-action]'); if (!b||!root.contains(b)) return;
      try { await action(b.dataset.action,visible[Number(b.dataset.index)],b.dataset.day); }
      catch(err) { toast(err.message || String(err)); }
    };
  }
  const catalogWhKey = r => r.warehouseId;
  const testName = r => String(r.warehouseName||'').includes('测试');
  const catalogWhLabel = r => r?.warehouseName ? (r.warehouseCode ? r.warehouseName + ' (' + r.warehouseCode + ')' : r.warehouseName) : (r?.warehouseCode || catalogWhKey(r) || '未知仓库');
  const catalogAvailRank = q => (q === null ? 3 : q > 0 ? 0 : q < 0 ? 1 : 2);
  const catalogFiltered = () => {
    const rows = report.rows;
    return rows.filter(r => {
      if (warehouse && catalogWhKey(r) !== warehouse) return false;
      if (excludeTest && testName(r)) return false;
      const q = r.useQuantity;
      if (availability === 'current' && !(Number(r.currentQuantity)>0)) return false;
      if (availability === 'pos' && !(q !== null && q > 0)) return false;
      if (availability === 'zero' && !(q !== null && q === 0)) return false;
      if (availability === 'neg' && !(q !== null && q < 0)) return false;
      return !search.trim() || searchable(
        r.goodsName, r.goodsNo, r.skuName, r.skuBarcode, r.skuId,
        r.warehouseName, r.warehouseCode, r.warehouseId, r.ownerName, r.unitName
      );
    }).sort((a, b) => {
      const qa = a.useQuantity;
      const qb = b.useQuantity;
      const ra = catalogAvailRank(qa);
      const rb = catalogAvailRank(qb);
      if (ra !== rb) return ra - rb;
      if (qa !== null && qb !== null && qa !== qb) return qb - qa;
      return String(a.goodsNo || a.goodsName || '').localeCompare(String(b.goodsNo || b.goodsName || ''), 'zh-Hans-CN')
        || String(a.skuName || a.skuBarcode || '').localeCompare(String(b.skuName || b.skuBarcode || ''), 'zh-Hans-CN')
        || catalogWhLabel(a).localeCompare(catalogWhLabel(b), 'zh-Hans-CN');
    });
  };
  function catalogHeader() {
    const rows = report.rows;
    const endMs = Date.parse(report.end.replace(' ', 'T') + '+08:00');
    const stale = !Number.isFinite(endMs) || Date.now() - endMs > 4 * 3600000;
    const warehouses = new Set(rows.map(catalogWhKey)).size;
    const pos = rows.filter(r=>r.useQuantity>0).length;
    const testPos = rows.filter(r=>r.useQuantity>0 && testName(r)).length;
    const neg = rows.filter(r=>r.useQuantity<0).length;
    const zero = rows.filter(r=>r.useQuantity===0).length;
    const actions = badge('只读') + (stale ? badge('超过 4 小时未更新', 'warn') : '') + button('refresh', '刷新');
    return '<section class="panel tr-panel tr-source">'+title('吉客云库存 · '+warehouses+' 个仓库', actions)+
      '<div class="tr-source-info"><strong>'+h(rows[0].ownerName)+'</strong><span>初始化 '+h(report.start)+' · 同步至 '+h(report.end)+'（北京）</span></div>'+
      hotCheck(report)+
      (stale?'<p class="tr-error" role="alert">目前显示上次成功同步的库存，发货前请在吉客云核实余量。</p>':'')+
      (testPos ? '<p class="tr-help">全快照可用大于 0 的记录中，'+testPos+' 条仓名含“测试”。仓库用途请另行核实。</p>' : '')+
      '<p class="tr-help">每个仓库的每个规格计一条，数量沿用吉客云原值。正品可用无需再减锁定。未提供的数量不按零计。负数请核对占用和出入库记录。刷新只重读快照，不修改库存或账本。</p></section>'+
      stats([['库存记录', rows.length], ['正品可用为正', pos], ['正品可用为零', zero], ['正品可用为负', neg]]);
  }
  function catalogControls() {
    const rows = report.rows;
    const whMap = new Map();
    for (const r of rows) {
      const k = catalogWhKey(r);
      if (k && !whMap.has(k)) whMap.set(k, catalogWhLabel(r));
    }
    const whItems = [['', '全部仓库'], ...[...whMap.entries()].sort((a, b) => a[1].localeCompare(b[1], 'zh-Hans-CN'))];
    const availItems = [
      ['', '全部可用状态'],
      ['pos', '正品可用 > 0'],
      ['zero', '正品可用 = 0'],
      ['neg', '正品可用 < 0'],
      ['current', '当前库存 > 0'],
    ];
    return '<div class="tr-controls">' +
      listSearch('搜索货号、名称、条码、规格或仓库', search) +
      field('仓库',select('warehouse', whItems, warehouse)) +
      field('库存状态',select('availability', availItems, availability)) +
      (excludeTest || rows.some(testName) ? '<label><input name="excludeTest" type="checkbox" '+(excludeTest?'checked':'')+'> 排除仓名含“测试”的记录</label>' : '') +
      button('catalog-reset', '清除筛选') +
      '</div>';
  }
  function paintCatalog(target, ledgerHtml) {
    const rows = report.rows;
    const filtered = catalogFiltered();
    const pageSize = 50;
    const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
    if (catalogPage >= totalPages) catalogPage = totalPages - 1;
    if (catalogPage < 0) catalogPage = 0;
    const slice = filtered.slice(catalogPage * pageSize, (catalogPage + 1) * pageSize);
    const body = slice.map(r => {
      const cur = r.currentQuantity;
      const use = r.useQuantity;
      const curCell = cur === null ? '<span class="muted">未提供</span>' : h(r.currentQuantity);
      const useCell = use === null
        ? badge('未知')
        : use < 0
          ? badge(r.useQuantity, 'warn')
          : use > 0
            ? badge(r.useQuantity, 'good')
            : badge(r.useQuantity);
      return [
        stacked(r.goodsName || '未命名商品', r.goodsNo || '无货号'),
        stacked(r.skuName || '默认规格', r.skuBarcode || 'SKU ' + r.skuId),
        stacked(r.warehouseName || '未知仓库', r.warehouseCode || (r.warehouseId != null ? String(r.warehouseId) : '无仓码')),
        h(r.unitName || '—'),
        curCell,
        h(r.lockedQuantity ?? '未提供'),
        h(r.reserveQuantity ?? '未提供'),
        useCell
      ];
    });
    const pager = '<div class="panel-head"><span class="muted">筛选 ' + filtered.length + ' / ' + rows.length + ' 条 · 第 ' + (catalogPage + 1) + ' / ' + totalPages + ' 页（每页 50 条）</span><div class="actions">' +
      button('catalog-prev', '上一页', false, catalogPage <= 0 ? 'disabled' : '') +
      button('catalog-next', '下一页', false, catalogPage + 1 >= totalPages ? 'disabled' : '') +
      '</div></div>';
    target.innerHTML = pager + '<div class="tr-warehouse">'+
      table(['商品 / 货号', '规格 / 条码', '仓库 / 仓码', '单位', '当前库存', '锁定', '渠道预留', '正品可用'], body)+'</div>'+(ledgerHtml || '');
  }
  function stockSourcePanel() {
    const connected=source?.configured;
    const label=!source?'状态未知':source.busy?'任务运行中':!connected?'代发库存未配置':
      source.last_failed?'最近同步失败':source.last_sync?'已同步':source.previewed?'已预演，待同步':'待预演';
    const status=badge(label,connected&&source.last_sync&&!source.last_failed?'good':'warn');
    const actions='<a class="btn secondary" href="#center?channel=stock">查看吉客云连接</a>'+button('refresh','刷新');
    const info=source?.last_sync?'上次成功同步 '+h(localStamp(source.last_sync))+'。':'';
    const note=stock.length?'':(report?.rows.length?'ERP 尚未建立库存档案。':
      '尚未收到库存记录，实际库存待确认。');
    const guide=connected?'请在平台连接中心核对同步记录。':'需由管理员核对吉客云授权、仓库和商品条码。';
    return '<section class="panel tr-panel tr-source">'+title('吉客云库存',actions)+
      '<div class="tr-source-info">'+status+'<span>'+info+h(note)+(stock.length?'':h(guide))+'</span></div>'+
      (reportError?'<p class="tr-error" role="alert">吉客云变动明细读取失败，请联系管理员检查文件。ERP 台账仍可单独查看。</p>':'')+
      (report?'<p class="tr-help">变动区间（北京） '+h(report.start)+' 至 '+h(report.end)+' · 采集于 '+h(localStamp(report.observed_at))+
        '。仅含区间内变动的货品，未计入 ERP 可用量。</p>':'')+
      '<p class="tr-help">刷新只读取 ERP 已保存的数据，不向吉客云发起查询。</p></section>';
  }
  function paintList() {
    const target=root.querySelector('[data-list]');
    if(!target) return;
    const noMatch=()=>'<div class="empty">'+(search.trim()?'没有匹配的记录。 '+button('clear-search','清除搜索'):'')+
      (grouping&&selectedDay?(!search.trim()?'当天尚未录入团次。 ':'')+button('all-days','查看全部团次'):'')+'</div>';
    let headers,body;
    if (grouping) {
      visible=groups.filter(g=>(!selectedDay||(g.starts_at.slice(0,10)<=selectedDay&&g.ends_at.slice(0,10)>=selectedDay))&&
        searchable(g.code,g.name,g.client,g.brand));
      headers=['团次 / 团号','下游客户','品牌','档期','状态','订单','净销售额','操作'];
      body=visible.map((g,i)=>[stacked(g.name,g.code),h(g.client),h(g.brand),h(localStamp(g.starts_at).slice(0,16))+'<br>'+codeOf(localStamp(g.ends_at).slice(0,16)),
        statusBadge(g.status),h(g.orders),cash(money,g.sales)+(g.missing_retail?' '+badge('实付待补','warn'):''),tiny('group','查看',i)]);
    } else if (tradePage) {
      visible=orders;
      headers=['原订单 / 行','客户 / 团号','商品','下单日','状态','件数 / 已退','消费者实付单价','供货 / 品牌单价','操作'];
      body=visible.map((o,i)=>[stacked(o.order_no,'行 '+o.line_no),stacked(o.client,o.group_code),stacked(o.item_name,o.sku)+(o.line_role==='gift'?badge('赠品'):''),
        h(o.ordered_at?localStamp(o.ordered_at):o.ordered_on),statusBadge(o.dispatch_reversal?'误记发货已撤销':o.status),h(o.qty)+' / '+h(o.refunded_qty),rowAmount(money,o,'retail'),
        rowAmount(money,o,'supply')+' / '+rowAmount(money,o,'cost'),tiny('order','详情',i)]);
    } else if (stockPage) {
      visible=stock.filter(i=>searchable(i.sku,i.name,i.warehouse,i.owner));
      headers=['商品 / SKU','仓库','货主','类型','实物 / 品牌可供','待发占用','可用件数','更新日期','操作'];
      body=visible.map((v,i)=>[stacked(v.name,v.sku),h(v.warehouse),h(v.owner),badge(v.kind),h(v.on_hand??'待确认'),
        h(v.reserved),h(v.available??'待确认'),h(v.updated_on||'—'),readonly?'—':tiny('stock','更新库存',i)]);
    } else {
      visible=(side==='ar'?ar:ap).filter(v=>searchable(v.party));
      const receive=side==='ar';
      headers=[receive?'下游客户':'上游品牌','团次',receive?'累计应收':'累计应付',receive?'已收':'已付',receive?'未收余额':'未付余额','操作'];
      body=visible.map((v,i)=>[h(v.party),h(v.groups),cash(money,v.total),cash(money,v.paid),cash(money,v.balance),
        tiny('party','逐单核销',i)]);
    }
    if (stockPage && report) {
      if(catalog) {
        paintCatalog(target,body.length?title('ERP 库存台账 · 独立记录')+table(headers,body):'');
        return;
      }
      const changes=report.rows.filter(r=>searchable(r.warehouseCode,r.warehouseName,r.skuBarcode,r.goodsName,r.goodsNo,r.skuName));
      target.innerHTML=(changes.length?title('吉客云变动明细 · 仅供核对')+table(
        ['商品 / 货号','规格 / 条码','仓库 / 仓码','吉客云可用量'],
        changes.map(r=>[stacked(r.goodsName,r.goodsNo),stacked(r.skuName,r.skuBarcode),
          stacked(r.warehouseName,r.warehouseCode),h(r.useQuantity??'待确认')])):'')+
        (body.length?title('ERP 库存台账')+table(headers,body):'')+
        (!changes.length&&!body.length?noMatch():'');
      return;
    }
    target.innerHTML=(grouping||stockPage)&&!body.length ? noMatch() : table(headers,body);
  }
  const itemFields=() => field('商品 SKU',input('sku'))+
    '<label>商品名称'+input('item_name')+'<small class="tr-field-warn" data-name-warn role="status" hidden></small></label>'+
    field('开团标价（元）',priceInput('retail',null,true))+field('下游供货单价（元）',priceInput('supply',null))+
    field('品牌结算单价（元）',priceInput('cost',null))+field('履约仓',input('warehouse','品牌代发仓'))+
    field('库存归属',select('kind',[['代发','品牌代发'],['自有','自有库存']],'代发'))+
    '<input type="hidden" name="jky_owner_id"><input type="hidden" name="jky_warehouse_id">'+
    '<input type="hidden" name="jky_sku_id"><input type="hidden" name="jky_quantity_id">'+
    '<input type="hidden" name="jky_unit_name"><input type="hidden" name="jky_bound_sku">'+
    '<input type="hidden" name="jky_bound_wh">';
  const itemFrom=v=>{
    const itemName=String(v.item_name??'').trim();
    if(itemName.length>120) throw new Error('商品名称当前 '+itemName.length+' 字，超过 120 字上限，请编辑精简后再保存');
    const item={sku:v.sku,name:v.item_name,retail_cents:cents(v.retail),supply_cents:cents(v.supply),
      cost_cents:cents(v.cost),warehouse:v.warehouse,kind:v.kind};
    if(v.jky_owner_id && v.jky_warehouse_id && v.jky_sku_id && v.jky_quantity_id && v.jky_unit_name) {
      item.jackyun_binding={ownerId:v.jky_owner_id,warehouseId:v.jky_warehouse_id,skuId:v.jky_sku_id,
        quantityId:v.jky_quantity_id,unitName:v.jky_unit_name};
    }
    return item;
  };
  const syncNameWarn=form=>{
    const warnEl=form?.querySelector('[data-name-warn]');
    const inputEl=form?.elements?.item_name;
    if(!warnEl||!inputEl) return;
    const err=form.querySelector('.tr-error');
    if(err?.textContent.startsWith('商品名称当前 ')) err.textContent='';
    const len=inputEl.value.trim().length;
    if(len>120){
      warnEl.hidden=false;
      warnEl.textContent='当前商品名+规格共 '+len+' 字，已超过 120 字上限，请编辑精简后再保存';
    } else {
      warnEl.hidden=true;
      warnEl.textContent='';
    }
  };
  const initItemForm=dlg=>{
    const form=dlg.querySelector('form');
    if(!form) return;
    form.elements.item_name?.addEventListener('input',()=>syncNameWarn(form));
    syncNameWarn(form);
  };
  const stockPanel='<section class="tr-jky" aria-label="吉客云库存">正在读取吉客云库存…</section>';
  const jkyTest = r => /测试|test/i.test((r.warehouseName || '') + ' ' + (r.warehouseCode || ''));
  const hotCheck = report => {
    const check = report.hot_check;
    if(!check) return '<p class="tr-help">未提供锁定量复核记录，出库前请核实。</p>';
    const label = {complete:'锁定量复核完成',partial:'锁定量部分复核',failed:'锁定量复核失败'}[check.state];
    return '<p class="tr-help">'+badge(label,check.state==='complete'?'ok':'warn')+' '+
      h([check.attempted_at,check.checked_barcodes+'/'+check.total_barcodes+' 个活跃条码',check.reason,
        check.state==='failed' && check.last_success_at && '最近核实于 '+check.last_success_at].filter(Boolean).join(' · '))+'</p>';
  };
  const jkyEndBadge = end => {
    const t = Date.parse(String(end).replace(' ', 'T') + '+08:00');
    return !Number.isFinite(t) || Date.now()-t>4*3600000 ? badge('超过 4 小时未同步，请复核', 'warn') : '';
  };
  const jkyFlags = (r, owner) => {
    const f = [];
    if (jkyTest(r)) f.push(badge('测试仓', 'warn'));
    if (owner && owner!==r.ownerName) f.push(badge('货主不同，请复核', 'warn'));
    if (r.useQuantity < 0) f.push(badge('可用为负', 'warn'));
    else if (r.useQuantity === 0) f.push(badge('缺货', 'warn'));
    if (!r.unitName) f.push(badge('单位缺失', 'warn'));
    return f.join(' ');
  };
  const jkyStr = v => (v === null || v === undefined || typeof v === 'boolean') ? '' : String(v).trim();
  const jkyMatchBinding = (rows, binding) => {
    if (!binding || typeof binding !== 'object') return {label:'未绑定吉客云库存标识，禁止自动判定库存'};
    const ownerId = jkyStr(binding.ownerId), warehouseId = jkyStr(binding.warehouseId), skuId = jkyStr(binding.skuId);
    const quantityId = jkyStr(binding.quantityId), unitName = jkyStr(binding.unitName);
    if (!ownerId || !warehouseId || !skuId || !quantityId || !unitName) {
      return {label:'吉客云绑定证据不完整，禁止自动判定库存'};
    }
    const hits = rows.filter(r =>
      jkyStr(r.ownerId) === ownerId &&
      jkyStr(r.warehouseId) === warehouseId &&
      jkyStr(r.skuId) === skuId
    );
    if (!hits.length) return {label:'原绑定记录不存在或标识已变更，禁止自动判定库存'};
    if (hits.length > 1) return {label:'吉客云存在多条匹配或单位歧义，禁止自动判定库存'};
    const row = hits[0];
    const curQuantityId = jkyStr(row.quantityId), curUnit = jkyStr(row.unitName);
    if (!curQuantityId || curQuantityId !== quantityId) {
      return {label:'库存记录标识已变化，禁止自动判定库存，请复核'};
    }
    if (!curUnit) return {label:'吉客云单位缺失，禁止自动判定库存'};
    if (curUnit !== unitName) {
      return {label:'单位已变化（原 '+unitName+' → 现 '+curUnit+'），禁止自动判定库存，请复核'};
    }
    return {row};
  };
  // A plan is a local comparison against one row, never an inventory reservation.
  const jkyGap = (r, raw) => {
    if (raw === '') return '';
    const p = Number(raw);
    if (!Number.isSafeInteger(p) || p < 1) return badge('请输入正整数', 'warn');
    if (!r.unitName || r.useQuantity < 0) return badge('先复核库存和单位', 'warn');
    const d = p - r.useQuantity;
    return d > 0 ? badge('缺 '+d+' '+r.unitName,'warn') : badge('预计余 '+(-d)+' '+r.unitName);
  };
  const jkyPlan = (r, idx) => !r.unitName || r.useQuantity<0 ? codeOf('请先复核') :
    '<label>计划量（'+h(r.unitName)+'）<input class="tr-jky-plan" aria-label="计划量（'+h(r.unitName)+'）" type="text" inputmode="numeric" maxlength="15" placeholder="可不填" data-jky-i="'+idx+'"></label>'+
    '<output data-jky-g="'+idx+'" aria-live="polite"></output>';
  function jkyPlanEvents(el, getRow) {
    el.oninput = e => {
      if (!e.target.matches('.tr-jky-plan')) return;
      const i = Number(e.target.dataset.jkyI), raw=e.target.value.trim();
      el.querySelector('[data-jky-g="'+i+'"]').innerHTML = raw&&!/^[0-9]+$/.test(raw) ? badge('请输入正整数','warn') : jkyGap(getRow(i),raw);
    };
    el.onkeydown = e => { if(e.key==='Enter' && e.target.matches('.tr-jky-plan')) e.preventDefault(); };
  }
  async function jkyLoad(el) {
    try {
      const j = (await get('/stock?include_jackyun=1', {signal: ui.signal})).jackyun;
      if (!el.isConnected || ui.signal?.aborted) return;
      if (j?.kind==='inventory' && j.rows?.length) return j;
    } catch (e) {
      if (e?.name === 'AbortError') return;
    }
    el.textContent = '暂时无法核对吉客云库存。请查看库存管理，添加商品时仍可手填。';
  }
  const jkyStamp = j => '<div class="tr-jky-head"><strong>吉客云库存</strong> '+codeOf('同步至 '+j.end+'（北京）')+' '+jkyEndBadge(j.end)+'</div>'+hotCheck(j);
  const jkyAmounts = r => '<span>正品可用 <strong>'+h(r.useQuantity)+'</strong> '+h(r.unitName)+'</span> '+codeOf('当前库存 '+(r.currentQuantity??'未提供'));
  async function mountGroupStock(container, g) {
    const j = await jkyLoad(container);
    if (!j) return;
    const matches = g.items.map(it=>jkyMatchBinding(j.rows,it.jackyun_binding));
    const body = g.items.map((it, idx)=>{
      const {row:r,label} = matches[idx];
      const b = it.jackyun_binding;
      const bindMeta = b ? codeOf('复核标识 '+jkyStr(b.quantityId)+' · 单位 '+jkyStr(b.unitName)) : '';
      const barcodeDrift = r && jkyStr(r.skuBarcode) && it.sku!==jkyStr(r.skuBarcode) && it.sku!==jkyStr(r.skuId)
        ? ' '+badge('条码已变化，请复核','warn') : '';
      return '<div class="tr-jky-row">'+stacked(it.name,it.sku+' · '+it.warehouse+' · '+it.owner)+
        (!r?'<div>'+badge(label,'warn')+(bindMeta?'<br>'+bindMeta:'')+'</div>':
        '<div>'+jkyAmounts(r)+'<br>'+codeOf('货主 '+r.ownerName+' · 库存ID '+jkyStr(b.quantityId))+' '+jkyFlags(r,it.owner)+barcodeDrift+
        (!j.hot_check?.verified_ids?.includes(String(r.quantityId))?' '+badge('本轮未核实锁定量','warn'):'')+'</div>'+
        '<div class="tr-jky-gap">'+jkyPlan(r,idx)+'</div>')+'</div>';
    });
    container.innerHTML = jkyStamp(j)+'<p class="tr-help">按吉客云货主、仓库、规格 ID 稳定绑定核对，并校验库存标识与单位；未绑定旧商品禁止自动判定库存。试算只比较单个商品，不预占库存，不代表品牌承诺可供量。</p>'+body.join('');
    jkyPlanEvents(container,i=>matches[i].row);
  }
  async function mountStockPicker(dlg, container, brand) {
    const form=dlg.querySelector('form');
    const j=await jkyLoad(container);
    if(!j) return;
    container.innerHTML=jkyStamp(j)+
      '<p class="tr-help">'+(form?'选用只填入 SKU、商品名称、履约仓并绑定吉客云货主/仓库/规格标识。价格及库存归属需自行确认，不会预占或写入库存数量。':'选中商品和仓库，输入计划量查看预计缺口。')+'</p>'+
      '<div class="tr-jky-bar"><input class="tr-jky-q" type="search" aria-label="搜索吉客云商品" placeholder="搜索品名、规格、货号、条码或仓库">'+
      '<select class="tr-jky-wh" aria-label="选择履约仓"></select></div>'+
      '<div class="tr-jky-list"></div><div class="tr-jky-pager"></div><div class="tr-jky-ref"></div>';
    const refEl = container.querySelector('.tr-jky-ref');
    const qEl = container.querySelector('.tr-jky-q'), whEl = container.querySelector('.tr-jky-wh');
    const listEl = container.querySelector('.tr-jky-list'), pagerEl = container.querySelector('.tr-jky-pager');
    const rows = j.rows, whMap = new Map();
    for (const r of rows) {
      if (!whMap.has(r.warehouseId)) whMap.set(r.warehouseId, (r.warehouseName||'未命名仓')+' · '+(r.warehouseCode||r.warehouseId));
    }
    whEl.innerHTML = '<option value="">全部仓库</option>' + [...whMap].map(([k,l])=>'<option value="'+h(k)+'">'+h(l)+'</option>').join('');
    const readFormBinding = () => {
      const e=form?.elements;
      if(!e) return null;
      const ownerId=jkyStr(e.jky_owner_id?.value), warehouseId=jkyStr(e.jky_warehouse_id?.value),
        skuId=jkyStr(e.jky_sku_id?.value), quantityId=jkyStr(e.jky_quantity_id?.value), unitName=jkyStr(e.jky_unit_name?.value);
      if(!ownerId||!warehouseId||!skuId||!quantityId||!unitName) return null;
      return {ownerId,warehouseId,skuId,quantityId,unitName};
    };
    const clearFormBinding = () => {
      const e=form?.elements;
      if(!e) return;
      for(const k of ['jky_owner_id','jky_warehouse_id','jky_sku_id','jky_quantity_id','jky_unit_name','jky_bound_sku','jky_bound_wh']) {
        if(e[k]) e[k].value='';
      }
    };
    const reference = (r,owner,extraBadge='') => '<div class="tr-jky-selected">'+
      stacked(r.goodsName || r.skuName,[r.skuName,r.skuBarcode||r.skuId,r.warehouseName||r.warehouseCode,r.ownerName,'库存ID '+jkyStr(r.quantityId)].filter(Boolean).join(' · '))+
      '<div>'+jkyAmounts(r)+' '+jkyFlags(r,owner)+(extraBadge?' '+extraBadge:'')+'</div><div class="tr-jky-gap">'+jkyPlan(r,0)+'</div></div>';
    let manualCleared=false;
    const syncRef = () => {
      const sku=form.elements.sku.value;
      const binding=readFormBinding();
      if(!binding){
        if(!sku.trim()){refEl.replaceChildren();return;}
        refEl.innerHTML=badge(manualCleared?'已修改 SKU 或仓库，已解除吉客云绑定，将按手动录入保存':'未绑定吉客云库存标识，不自动关联库存（如需绑定请点击上方“选用”）','warn');
        return;
      }
      const {row:r,label}=jkyMatchBinding(rows,binding);
      const owner=form.elements.kind.value==='自有'?'本公司':(form.elements.brand?.value||brand);
      refEl.innerHTML=r?reference(r,owner):badge(label,'warn');
      if (r) jkyPlanEvents(refEl,()=>r);
    };
    let pg = 1;
    const draw = () => {
      const terms = qEl.value.trim().toLowerCase().split(/\s+/).filter(Boolean), wh = whEl.value, hit = [];
      rows.forEach((r, idx) => {
        if (wh && r.warehouseId !== wh) return;
        if (terms.length) {
          const hay = [r.goodsName, r.skuName, r.goodsNo, r.skuBarcode, r.skuId, r.warehouseName, r.warehouseCode].map(v => String(v ?? '').toLowerCase()).join(' ');
          if (!terms.every(t => hay.includes(t))) return;
        }
        hit.push({r, idx});
      });
      const rank=r=>r.useQuantity>0 ? (jkyTest(r)?1:0) : r.useQuantity===0 ? 2 : 3;
      const exact=r=>terms.length===1 && [r.skuBarcode,r.skuId,r.goodsNo].some(v=>String(v||'').toLowerCase()===terms[0]);
      hit.sort((a,b)=>Number(exact(b.r))-Number(exact(a.r))||rank(a.r)-rank(b.r));
      const pages = Math.max(1, Math.ceil(hit.length / 8));
      pg = Math.min(Math.max(1, pg), pages);
      listEl.innerHTML = hit.slice((pg-1)*8,pg*8).map(({r,idx})=>
        '<div class="tr-jky-row">'+stacked(r.goodsName||'未命名商品',[r.skuName,r.skuBarcode||r.skuId,r.goodsNo].filter(Boolean).join(' · '))+
        '<div>'+stacked(r.warehouseName||r.warehouseCode||'未标明仓库',r.warehouseCode)+jkyAmounts(r)+' '+jkyFlags(r)+'</div>'+
        '<button type="button" class="btn secondary" data-jky-pick="'+idx+'">'+(form?'选用':'试算')+'</button></div>'
      ).join('') || '<p class="tr-help">没有符合条件的库存，试试其他关键词或仓库。</p>';
      listEl.scrollTop=0;
      pagerEl.innerHTML = '<button type="button" class="btn secondary" data-jky-pg="-1"' + (pg <= 1 ? ' disabled' : '') + '>上一页</button>' +
        codeOf(' 第 ' + pg + ' / ' + pages + ' 页（共 ' + hit.length + ' 条） ') +
        '<button type="button" class="btn secondary" data-jky-pg="1"' + (pg >= pages ? ' disabled' : '') + '>下一页</button>';
    };
    container.onkeydown=e=>{ if (e.key==='Enter' && e.target.matches('input,select')) e.preventDefault(); };
    qEl.oninput = whEl.onchange = () => {
      if(!form) refEl.replaceChildren();
      pg=1;
      draw();
    };
    container.onclick = e => {
      const pBtn = e.target.closest('[data-jky-pg]');
      if (pBtn) { pg += Number(pBtn.dataset.jkyPg); draw(); return; }
      const pick = e.target.closest('[data-jky-pick]');
      if (!pick) return;
      const r=rows[Number(pick.dataset.jkyPick)];
      if (!form) {
        refEl.innerHTML=reference(r);
        jkyPlanEvents(refEl,()=>r);
      } else {
        const ownerId=jkyStr(r.ownerId), warehouseId=jkyStr(r.warehouseId), skuId=jkyStr(r.skuId),
          quantityId=jkyStr(r.quantityId), unitName=jkyStr(r.unitName);
        if(!ownerId||!warehouseId||!skuId||!quantityId||!unitName) {
          refEl.innerHTML=badge('该记录缺少货主、仓库、规格、库存标识或单位，不可绑定，未替换商品','warn');
          return;
        }
        const dup=rows.filter(x=>jkyStr(x.ownerId)===ownerId&&jkyStr(x.warehouseId)===warehouseId&&jkyStr(x.skuId)===skuId);
        if(dup.length!==1) {
          refEl.innerHTML=badge('该货主/仓库/规格在快照中存在多条或单位歧义，不可自动绑定','warn');
          return;
        }
        const skuVal=jkyStr(r.skuBarcode)||skuId;
        const whVal=jkyStr(r.warehouseName)||jkyStr(r.warehouseCode)||warehouseId;
        manualCleared=false;
        form.elements.item_name.value=[r.goodsName,r.skuName].filter(Boolean).join(' ');
        form.elements.sku.value=skuVal;
        form.elements.warehouse.value=whVal;
        form.elements.jky_owner_id.value=ownerId;
        form.elements.jky_warehouse_id.value=warehouseId;
        form.elements.jky_sku_id.value=skuId;
        form.elements.jky_quantity_id.value=quantityId;
        form.elements.jky_unit_name.value=unitName;
        form.elements.jky_bound_sku.value=skuVal;
        form.elements.jky_bound_wh.value=whVal;
        syncNameWarn(form);
        syncRef();
      }
      refEl.scrollIntoView({block:'nearest'});
      refEl.querySelector('.tr-jky-plan')?.focus({preventScroll:true});
    };
    if(form) {
      dlg.addEventListener('input', e => {
        if (['sku','warehouse'].includes(e.target.name)) {
          const hasBinding=!!readFormBinding();
          if(hasBinding && (form.elements.sku.value.trim()!==form.elements.jky_bound_sku.value || form.elements.warehouse.value.trim()!==form.elements.jky_bound_wh.value)) {
            clearFormBinding();
            manualCleared=true;
          } else if(!hasBinding) {
            manualCleared=false;
          }
          syncRef();
        } else if (['brand','kind'].includes(e.target.name)) {
          syncRef();
        }
      });
      syncRef();
    }
    draw();
  }
  function checkStock() {
    const note=(selectedDay?'所选排期 '+selectedDay+'。':'')+'按最近一次同步的库存试算，不代表排期当天的余量，不会预占库存。';
    const dlg=modal('开团前查库存','<p class="tr-help">'+h(note)+'</p>'+stockPanel);
    mountStockPicker(dlg,dlg.querySelector('.tr-jky'));
  }
  function newGroup() {
    const day=selectedDay||bjt();
    const nodes=rankLabels.slice(1).map(s=>[s,s]);
    const controls=field('团号',input('code',reference('GR')))+field('团次名称',input('name'))+
      field('下游客户',input('client'))+field('上游品牌',input('brand'))+field('开团时间（北京时间）',timeInput('starts_at',day+'T00:00:00'))+
      field('截团时间（北京时间）',timeInput('ends_at',day+'T23:59:59'))+field('下游应收确认节点',select('ar_node',nodes,'已发货'))+
      field('上游应付确认节点',select('ap_node',nodes,'已发货'));
    modal('新建团次','<div class="form-grid">'+controls+'</div>'+field('开团机制','<textarea name="mechanism" placeholder="规格、买赠、包邮、优惠及费用承担"></textarea>')+
      '<p class="tr-help">可以先保存排期，之后从团次详情添加商品。未关联商品前不会产生库存记录。</p>'+
      '<label class="tr-add-item"><input type="checkbox" name="with_item">同时添加首个商品</label>'+
      '<fieldset hidden disabled>'+stockPanel+'<div class="form-grid">'+itemFields()+'</div></fieldset>',{
        onOpen:dlg=>{
          initItemForm(dlg);
          const extra=dlg.querySelector('fieldset');
          let mounted=false;
          dlg.querySelector('[name=with_item]').onchange=e=>{
            extra.disabled=extra.hidden=!e.target.checked;
            if(e.target.checked && !mounted) {
              mounted=true;
              mountStockPicker(dlg,extra.querySelector('.tr-jky'));
            }
          };
        },onSubmit:async v=>{
        await post('/groups',{code:v.code,name:v.name,client:v.client,brand:v.brand,starts_at:v.starts_at,ends_at:v.ends_at,
          ar_node:v.ar_node,ap_node:v.ap_node,mechanism:v.mechanism,items:v.with_item?[itemFrom(v)]:[]});
        state.search='';
        state.month=v.starts_at.slice(0,7);
        state.selectedDay=v.starts_at.slice(0,10);
        await saved('团次已建立');
      }});
  }
  function groupDetails(g) {
    const detail=modal(g.name,'<div class="tr-detail"><p>'+h(g.code)+' · '+h(g.client)+' · '+h(g.brand)+'</p><p>'+h(localStamp(g.starts_at))+' 至 '+h(localStamp(g.ends_at))+' 北京时间</p>'+statusBadge(g.status)+'</div>'+
      '<p><b>活动说明</b>　'+h(g.mechanism||'待补')+'</p><p class="tr-help">客户在'+h(rankLabels[g.ar_node])+'节点计入应收，品牌在'+h(rankLabels[g.ap_node])+'节点计入应付。</p>'+
      title('商品表现',button('group-orders','本团订单')+(canEditGroups?button('window','调整团期')+button('item','添加商品'):''))+
      table(['商品 / SKU','订单','售出 / 已退 / 赠品净件数','已知净销售额','团标价 / 供货 / 品牌','商品机制'],
        g.items.map((i,idx)=>[stacked(i.name,i.sku),h(i.orders),h([i.qty,i.refunded_qty,i.gift_qty??0].join(' / ')),
          cash(money,i.sales)+(i.missing_retail?' '+badge('实付待补','warn'):''),
          [i.retail_cents,i.supply_cents,i.cost_cents].map(v=>cash(money,v)).join(' / '),
          h(i.mechanism_rule?.public_summary||'待配置')+' '+tiny('rules',i.mechanism_rule?'版本 '+i.mechanism_rule.version:'查看机制',idx)]))+
      (g.items.length?stockPanel:''),{large:true});
    if(g.items.length) mountGroupStock(detail.querySelector('.tr-jky'),g);
    detail.querySelector('[data-action=group-orders]').onclick=()=>{detail.close();location.hash='orders?group='+encodeURIComponent(g.code);};
    for(const btn of detail.querySelectorAll('[data-action=rules]')) btn.onclick=async ()=>{
      try {await ruleHistory(g,g.items[Number(btn.dataset.index)]);detail.close();}catch(e){toast(e.message);}
    };
    if (!canEditGroups) return;
    detail.querySelector('[data-action=window]').onclick=()=>{detail.close();
      modal('调整团期 · '+g.code,'<div class="form-grid">'+field('开团时间（北京时间）',timeInput('starts_at',g.starts_at))+
        field('截团时间（北京时间）',timeInput('ends_at',g.ends_at))+'</div>',{onSubmit:async v=>{
          await post('/window',{group_code:g.code,...v});
          state.month=v.starts_at.slice(0,7);
          state.selectedDay=v.starts_at.slice(0,10);
          await saved('团期已更新');
        }});
    };
    detail.querySelector('[data-action=item]').onclick=()=>{detail.close();modal('添加团商品',stockPanel+'<div class="form-grid">'+itemFields()+'</div>',{
      onOpen:dlg=>{initItemForm(dlg);mountStockPicker(dlg,dlg.querySelector('.tr-jky'),g.brand);},onSubmit:async v=>{
      await post('/items',{group_code:g.code,...itemFrom(v)}); await saved('商品已加入本团');
    }});};
  }
  async function clientPerformance() {
    const clients=await getRows('/client-performance');
    const dlg=modal('客户开团汇总',table(['下游客户','团次','销售订单','净售件数','已知净销售额','未收余额','操作'],clients.map((c,i)=>[
      h(c.client),h(c.groups),h(c.orders),h(c.net_qty),cash(money,c.sales)+(c.missing_retail?' '+badge('实付待补','warn'):''),
      cash(money,c.balance),tiny('client-items','团次与商品',i)])),{large:true});
    for(const b of dlg.querySelectorAll('[data-action=client-items]')) b.onclick=()=>{
      const c=clients[Number(b.dataset.index)];dlg.close();
      const detail=modal(c.client+' · 开团表现',title('团次档期')+
        table(['团次','开团（北京时间）','截团（北京时间）','销售订单','已知净销售额','操作'],c.campaigns.map((g,i)=>[
          stacked(g.name,g.code),h(localStamp(g.starts_at)),h(localStamp(g.ends_at)),h(g.orders),cash(money,g.sales),tiny('campaign','团详情',i)]))+
        title('跨团 SKU 汇总')+table(['商品 / SKU','品牌','团次','订单','售出 / 已退','赠品净件数','已知净销售额'],
        c.items.map(i=>[stacked(i.name,i.sku),h(i.brand),h(i.groups),h(i.orders),h(i.qty+' / '+i.refunded_qty),
          h(i.gift_qty),cash(money,i.sales)+(i.missing_retail?' '+badge('实付待补','warn'):'')])),{large:true});
      for(const target of detail.querySelectorAll('[data-action=campaign]')) target.onclick=()=>{
        const g=groups.find(g=>g.code===c.campaigns[Number(target.dataset.index)].code);
        if(g){detail.close();groupDetails(g);}
      };
    };
  }
  async function ruleHistory(g,item) {
    const history=await getRows('/rules?'+new URLSearchParams({group_code:g.code,sku:item.sku}));
    const dlg=modal(item.name+' · 机制版本', '<p>'+h(g.name)+' · '+h(item.sku)+'</p>'+
      title('版本记录',readonly?'':button('publish','发布新版本',true))+
      table(['版本','生效时间（北京时间）','规则与费用承担'],history.map(r=>['V'+h(r.version),h(localStamp(r.effective_at)),h(r.summary)])),{large:true});
    dlg.querySelector('[data-action=publish]')?.addEventListener('click',()=>{dlg.close();editRule(g,item,history[0]);});
  }
  function editRule(g,item,previous) {
    const r=previous?.rules||{};
    const payers=['品牌','本公司','下游客户'].map(v=>[v,v]);
    const units=(key,label)=>field(label,input(key,r[key]||'','number','min="1" step="1"'));
    const price=(key,label)=>field(label,priceInput(key,r[key]||null,true));
    const payer=(key,label)=>field(label,select(key,payers,r[key]||'品牌'));
    const section=(label,html)=>'<h4>'+h(label)+'</h4><div class="form-grid">'+html+'</div>';
    modal('发布商品机制 · '+item.sku,field('生效时间（北京时间）',timeInput('effective_at',previous?bjNow():g.starts_at))+
      '<p class="tr-help">同一原单、同一 SKU、同一版本合并计算。满减与包邮按开团标价计门槛。组合价可叠加满减。</p>'+
      section('买赠',units('buy_qty','每买件数')+units('gift_qty','赠送件数')+
        field('赠品 SKU',select('gift_sku',[['','无赠品'],...g.items.map(i=>[i.sku,i.name+' · '+i.sku])],r.gift_sku||''))+payer('gift_payer','赠品费用承担方'))+
      section('同款组合价',units('bundle_qty','每组件数')+price('bundle_price_cents','每组价格（元）')+payer('bundle_payer','组合优惠承担方'))+
      section('满减 · 每单一次',price('spend_threshold_cents','满减门槛（元）')+price('discount_cents','减免金额（元）')+payer('discount_payer','满减费用承担方'))+
      section('包邮 · 任选一项门槛',units('free_ship_qty','满件数包邮')+price('free_ship_cents','满金额包邮（元）')+payer('shipping_payer','运费承担方'))+
      field('内部备注','<textarea name="note" maxlength="300">'+h(r.note||'')+'</textarea>'),{submitLabel:'发布版本',onSubmit:async v=>{
        const rules={...v};delete rules.effective_at;
        for(const k of ['buy_qty','gift_qty','bundle_qty','free_ship_qty']) rules[k]=Number(v[k]||0);
        for(const k of ['bundle_price_cents','spend_threshold_cents','discount_cents','free_ship_cents']) rules[k]=cents(v[k])??0;
        await post('/rules',{group_code:g.code,sku:item.sku,effective_at:v.effective_at,rules}); await saved('商品机制版本已发布');
      }});
  }
  function newOrder() {
    const choices=groups.filter(g=>g.items.length);
    if (!choices.length) { toast('请先建立团次并添加一个商品'); return; }
    const fields=field('来源订单行编号',input('source_id',reference('ORD')))+field('原订单号',input('order_no'))+
      field('原订单行号',input('line_no','1'))+field('团次',select('group_code',choices.map(g=>[g.code,g.name+' · '+g.code]),choices[0].code))+
      field('SKU','<select name="sku"></select>')+field('下单日',input('ordered_on',bjt(),'date'))+
      field('下单时刻（北京时间，已知时填写）',input('ordered_time','','time','step="1"'))+
      field('订单行类型',select('line_role',[['sale','销售商品'],['gift','赠品（消费者实付为零）']],'sale'))+
      field('数量',qtyInput('qty',1,1))+field('消费者实付单价（元，可留空）',priceInput('retail',null,true))+
      field('供货单价（元）',priceInput('supply',null))+field('品牌单价（元）',priceInput('cost',null))+
      field('状态',select('status',[...rankLabels,'已取消'].map(s=>[s,s]),'已发货'));
    modal('登记订单','<div class="form-grid">'+fields+'</div><details><summary>按行填实际成交额 / 结算额</summary>'+
      '<p class="tr-help">适用于整单优惠或金额无法平摊到每件的订单。已填的行总额作为实际金额。</p><div class="form-grid">'+
      field('消费者实付行总额（元）',priceInput('retail_total',null,true))+field('客户应收行总额（元）',priceInput('supply_total',null,true))+
      field('品牌应付行总额（元）',priceInput('cost_total',null,true))+'</div></details>', {onOpen:dlg=>{
      const form=dlg.querySelector('form'),e=form.elements;
      const active=()=>choices.find(g=>g.code===e.group_code.value);
      const syncItem=()=>{const i=active().items.find(i=>i.sku===e.sku.value);e.supply.value=toYuan(i.supply_cents);e.cost.value=toYuan(i.cost_cents);};
      const syncGroup=()=>{e.sku.innerHTML=active().items.map(i=>'<option value="'+h(i.sku)+'">'+h(i.name+' · '+i.sku)+'</option>').join('');syncItem();};
      e.group_code.onchange=syncGroup;e.sku.onchange=syncItem;syncGroup();
    },onSubmit:async v=>{
      const result=await post('/orders',{source_id:v.source_id,order_no:v.order_no,line_no:v.line_no,group_code:v.group_code,sku:v.sku,
        ordered_on:v.ordered_on,ordered_at:v.ordered_time?v.ordered_on+'T'+v.ordered_time:null,line_role:v.line_role,qty:Number(v.qty),status:v.status,retail_cents:cents(v.retail),supply_cents:cents(v.supply),cost_cents:cents(v.cost),
        retail_total_cents:cents(v.retail_total),supply_total_cents:cents(v.supply_total),cost_total_cents:cents(v.cost_total)});
      await saved(result.duplicate?'此行已登记，无重复入账':'订单已保存');
    }});
  }
  async function orderDetails(o) {
    const refunds=await getRows('/refunds?order_id='+encodeURIComponent(o.id));
    if(!root.isConnected) return;
    const next=rankLabels.filter((s,i)=>i>o.rank && o.rank>=0);
    if(o.rank===0) next.push('已取消');
    const actions=(canOperate && next.length && !o.dispatch_reversal?button('advance','更新状态'):'')+(canFinance && o.rank>=1 && !o.dispatch_reversal?button('refund','登记售后'):'')+(canFinance && o.retail_total_cents===null?button('actual','补录消费者实付'):'');

    const detail=modal('订单 '+o.order_no,'<div class="tr-detail"><p>'+h(o.item_name)+' · '+h(o.sku)+'</p><p>'+h(o.ordered_at?localStamp(o.ordered_at):o.ordered_on)+' · '+h(o.dispatch_reversal?'误记发货已撤销':o.status)+' · 行 ID '+h(o.id)+' · '+h(o.source_id)+'</p></div>'+
      table(['数量','已退','客户应收','已收','品牌应付','已付'],[[h(o.qty),h(o.refunded_qty),cash(money,o.ar_cents),
        cash(money,o.received_cents),cash(money,o.ap_cents),cash(money,o.paid_cents)]])+
      '<p>'+button('evaluate','核对商品机制'+(o.mechanism_version?' · V'+o.mechanism_version:''))+' '+h(o.mechanism_state)+'</p>'+title('售后流水',actions)+
      table(['售后单号','日期','退货件数','消费者退款','应收冲减','应付冲减','验收入库'],
        refunds.filter(r=>r.order_id===o.id).map(r=>[h(r.source_id),h(r.occurred_on),h(r.qty),cash(money,r.retail_amount),
          cash(money,r.ar_amount),cash(money,r.ap_amount),h(r.restock)])),{large:true});
    detail.querySelector('[data-action=evaluate]').onclick=async ()=>{
      try {await showQuote(o);detail.close();}catch(e){toast(e.message);}
    };
    const advance=detail.querySelector('[data-action=advance]');
    if (advance) advance.onclick=()=>{detail.close();modal('更新订单状态','<div class="form-grid">'+field('目标状态',select('status',next.map(s=>[s,s])))+field('状态日期',input('occurred_on',bjt(),'date'))+'</div>',{
      onSubmit:async v=>{await post('/status',{order_id:o.id,status:v.status,occurred_on:v.occurred_on});await saved('订单状态已更新');}
    });};
    const actual=detail.querySelector('[data-action=actual]');
    if (actual) actual.onclick=()=>{
      detail.close();
      const prior=refunds.filter(r=>r.order_id===o.id);
      modal('补录消费者实付','<div class="form-grid">'+field('该订单行实际支付总额（元）',priceInput('actual',null))+
        prior.map(r=>field('售后 '+r.source_id+' 实际退款（元）',priceInput('r_'+r.id,null))).join('')+'</div>',{
          onSubmit:async v=>{
            const amounts=Object.fromEntries(prior.map(r=>[r.id,cents(v['r_'+r.id])]));
            await post('/retail-price',{order_id:o.id,retail_total_cents:cents(v.actual),refund_amounts:amounts});
            await saved('消费者实付与历史售后已补齐');
          }
        });
    };
    const refund=detail.querySelector('[data-action=refund]');
    if (refund) refund.onclick=()=>{detail.close();
      const max=o.qty-o.refunded_qty;
      const n=max>0?1:0;
      const portion=(totalKey,returnedKey,qty)=>refundPortion(o[totalKey],o[returnedKey],o.qty,o.refunded_qty,qty);
      const retailFor=q=>portion('retail_total_cents','retail_refunded_cents',q);
      const arFor=q=>portion('supply_total_cents','ar_refunded_cents',q);
      const apFor=q=>portion('cost_total_cents','ap_refunded_cents',q);
      const controls=field('售后单号',input('source_id',reference('TH')))+field('售后日期',input('occurred_on',bjt(),'date'))+
        field('本次退货件数',input('qty',n,'number','min="0" max="'+max+'" step="1" required'))+
        field('消费者退款（元）',priceInput('retail',retailFor(n),o.retail_total_cents==null))+
        field('客户应收冲减（元）',priceInput('ar',arFor(n)))+field('品牌应付冲减（元）',priceInput('ap',apFor(n)))+
        field('本次验收入自有仓（件）',qtyInput('restock',0))+field('备注',input('note','','text','maxlength="500"'));
      modal('登记售后','<p class="tr-help">按实际退款及双方确认金额登记。仅退款可填 0 件，品牌代发仓通过品牌库存快照更新。</p><div class="form-grid">'+controls+'</div>',{
        onOpen:dlg=>{const e=dlg.querySelector('form').elements;e.qty.oninput=()=>{const qty=Number(e.qty.value)||0;
          if(!Number.isSafeInteger(qty)||qty<0||qty>max)return;
          e.retail.value=toYuan(retailFor(qty));e.ar.value=toYuan(arFor(qty));e.ap.value=toYuan(apFor(qty));};},
        onSubmit:async v=>{await post('/refunds',{source_id:v.source_id,order_id:o.id,occurred_on:v.occurred_on,qty:Number(v.qty),
          retail_amount:cents(v.retail),ar_amount:cents(v.ar),ap_amount:cents(v.ap),restock:Number(v.restock),note:v.note});await saved('售后已入账');}
      });
    };
  }
  async function showQuote(o) {
    const q=await get('/order-mechanisms?order_id='+o.id);
    const context='<p>'+h(o.order_no)+' · '+h(o.item_name)+' · '+h(o.sku)+'</p>';
    if (!q.offer) {
      const notes={'待补下单时分':'团期或机制在下单当天发生切换，请按来源订单补录北京时间。',
        '历史未留存':'系统升级前的订单保留原有成交记录。','未配置':'登记订单时没有可匹配的 SKU 机制。',
        '团期外':'下单时间在团期以外。','赠品行':q.trigger_id?'本行已关联触发订单行 '+q.trigger_id:'本行按赠品出库，可从触发商品的订单机制中关联。'};
      const dlg=modal('订单商品机制',context+'<p>'+h(q.state)+' · '+h(notes[q.state]||'')+'</p>'+
        (!readonly&&q.state==='待补下单时分'?button('order-time','补下单时刻',true):''));
      dlg.querySelector('[data-action=order-time]')?.addEventListener('click',()=>{dlg.close();
        modal('补录原单时刻','<p>'+h(o.ordered_on)+' · 北京时间</p>'+field('下单钟点',input('time','','time','step="1" required')),{onSubmit:async v=>{
          await post('/order-time',{order_id:o.id,ordered_at:o.ordered_on+'T'+v.time});await saved('下单时刻已补录');
        }});
      });return;
    }
    const rule=q.offer.rules;
    const shipping=q.free_shipping===null?(rule.free_ship_qty||rule.free_ship_cents?'门槛待核':'无包邮规则'):(q.free_shipping?'已达包邮门槛':'未达包邮门槛');
    const delta=q.actual==null||q.quoted==null?null:q.actual-q.quoted;
    const gifts=rule.buy_qty?title('赠品履约',!readonly&&q.gift_remaining>0&&!q.unresolved_lines?button('link-gift','关联来源赠品')+button('issue-gift','登记赠品出库',true):'')+
      '<p>应赠 '+h(q.gift_expected)+' 件，已关联 '+h(q.gift_linked)+' 件，待核销 '+h(q.gift_remaining)+' 件。赠品 SKU '+h(rule.gift_sku)+'</p>'+(q.gift_excess?'<p>已发赠品超出当前可赠数量 '+h(q.gift_excess)+' 件，请核对取消订单和售后。</p>':'')+
      table(['赠品来源行','SKU','发货 / 已退','仓库','状态'],q.gifts.map(g=>[h(g.source_id),h(g.sku),h(g.qty+' / '+g.refunded_qty),h(g.warehouse),statusBadge(g.status)])):'';
    const dlg=modal('订单商品机制 · V'+q.offer.version,context+'<p>'+h(q.offer.summary)+'</p>'+
      (q.unresolved_lines?'<p role="status">本原单还有 '+h(q.unresolved_lines)+' 行下单时刻待补，以下金额仅包含已匹配销售行。</p>':'')+
      '<p class="tr-help">同原单、同 SKU 和版本合并计 '+h(q.qty)+' 件，已退 '+h(q.returned_qty)+' 件。下表为下单时商品金额，售后另记。</p>'+
      table(['标价合计','组合优惠','满减优惠','机制报价','来源实付','实付减报价'],
        [[q.listed_total,q.bundle_discount,q.discount,q.quoted,q.actual,delta].map(v=>cash(money,v))])+
      '<p>'+h(shipping)+(q.free_shipping?' · '+h(rule.shipping_payer)+'承担运费':'')+'</p>'+gifts,{large:true});
    for (const mode of ['link','issue']) dlg.querySelector('[data-action='+mode+'-gift]')?.addEventListener('click',()=>{
      dlg.close();giftForm(o,q,mode);
    });
  }
  function giftForm(o,q,mode) {
    const issue=mode==='issue';
    const fields=field('赠品来源行编号',input('gift_source_id',issue?reference('GIFT'):''))+(issue?
      field('原订单中的赠品行号',input('line_no'))+field('赠品出库日',input('ordered_on',bjt(),'date'))+
      field('出库件数',input('qty',q.gift_remaining,'number','min="1" max="'+q.gift_remaining+'" required'))+
      field('确认向客户收取的行总额（元）',priceInput('supply_total',null))+
      field('确认应付品牌的行总额（元）',priceInput('cost_total',null)):'');
    modal(issue?'登记赠品出库':'关联已发货赠品','<p>'+h(o.order_no)+' · '+h(q.offer.rules.gift_sku)+' · 待核销 '+h(q.gift_remaining)+' 件</p>'+
      '<p class="tr-help">'+(issue?'登记后按赠品的履约仓处理库存，消费者实付为零，双方结算按确认金额入账。':'填写同一原订单里已经发货、消费者实付为零的赠品来源行编号。')+
      '</p><div class="form-grid">'+fields+'</div>',{onSubmit:async v=>{
        const payload={order_id:o.id,mode,gift_source_id:v.gift_source_id};
        if(issue)Object.assign(payload,{line_no:v.line_no,ordered_on:v.ordered_on,qty:Number(v.qty),
          supply_total_cents:cents(v.supply_total),cost_total_cents:cents(v.cost_total)});
        await post('/gifts',payload);await saved('赠品履约已登记');
      }});
  }
  async function partyDetails(v) {
    const selectedSide=side;
    const receive=side==='ar';
    const query=new URLSearchParams({snapshot:selectedSide,[receive?'client':'brand']:v.party});
    const {rows:lines,total,paid:paidTotal,balance}=await get('/orders?'+query);
    if (!root.isConnected || side!==selectedSide) return;
    const due=o=>receive?o.ar_cents:o.ap_cents;
    const paid=o=>receive?o.received_cents:o.paid_cents;
    const detail=modal(v.party+' · '+(receive?'客户对账':'品牌对账'),
      '<div class="tr-detail"><p>累计 '+h(money(total))+'</p><p>已核销 '+h(money(paidTotal))+'</p><p><b>余额 '+h(money(balance))+'</b></p></div>'+
      table(['原单 / 行','团次 / SKU','下单日','结算金额','已核销','余额'],lines.map(o=>[
        stacked(o.order_no,'行 '+o.line_no),stacked(o.group_code,o.sku),h(o.ordered_on),cash(money,due(o)),cash(money,paid(o)),cash(money,due(o)-paid(o))]))+
      '<div class="actions">'+(readonly?'':(lines.some(o=>due(o)>paid(o))?button('allocate',receive?'登记收款核销':'登记付款核销',true):'')+
        (lines.some(o=>due(o)<paid(o))?button('reverse',receive?'登记退给客户':'登记品牌退款'):' '))+'</div>',{large:true});
    if (readonly) return;
    function allocation(reverse) {
      const sign=reverse?-1:1;
      const open=lines.filter(o=>sign*(due(o)-paid(o))>0);
      if (!open.length) {toast('当前无待核销的正余额');return;}
      detail.close();
      modal(v.party+' · '+(reverse?'退款核销':(receive?'登记收款':'登记付款')),'<div class="form-grid">'+field('收付款流水号',input('ref',reference(receive?'SK':'FK')))+
        field('实际到账 / 付款日',input('paid_on',bjt(),'date'))+'</div><p class="tr-help">同一笔银行流水可以拆分至多行订单。填写本次核销的金额，其他行留空。</p>'+
        table(['订单号','行 / 商品','未核销','本次核销（元）'],open.map(o=>[h(o.order_no),stacked(o.item_name,'行 '+o.line_no),
          cash(money,Math.abs(due(o)-paid(o))),input('a_'+o.id,'','number','aria-label="'+h(o.order_no)+' 本次核销金额" min="0" max="'+toYuan(Math.abs(due(o)-paid(o)))+'" step="0.01"')])),{
        large:true,onSubmit:async v=>{
          const allocations=open.map(o=>({order_id:o.id,amount:cents(v['a_'+o.id])})).filter(i=>i.amount>0);
          if (!allocations.length) throw new Error('请至少填入一笔核销金额');
          await post('/payments',{side:selectedSide,direction:reverse?'reverse':'normal',ref:v.ref,paid_on:v.paid_on,allocations});await saved('收付款已核销');
        }
      });
    }
    detail.querySelector('[data-action=allocate]')?.addEventListener('click',()=>allocation(false));
    detail.querySelector('[data-action=reverse]')?.addEventListener('click',()=>allocation(true));
  }
  async function action(key, row, day) {
    if (key==='refresh') return ui.refresh();
    if (catalog && key==='catalog-reset') {
      state.search=search=state.warehouse=warehouse=state.availability=availability='';
      state.excludeTest=excludeTest=false;
      catalogPage=0; main(); root.querySelector('[data-search]').focus(); return;
    }
    if (catalog && (key==='catalog-prev'||key==='catalog-next')) {
      catalogPage+=key==='catalog-next'?1:-1; paintList(); return;
    }
    if (key==='clear-search') {state.search=search='';main();root.querySelector('[data-search]')?.focus();return;}
    if (key==='pick-day'||key==='clear-day'||key==='all-days'||key.endsWith('-month')) {
      if(key==='all-days') state.search=search='';
      if(key==='pick-day') month=day.slice(0,7);
      if(key==='this-month') month=bjt().slice(0,7);
      if(key==='next-month'||key==='prev-month') month=shiftMonth(month,key==='next-month'?1:-1);
      state.month=month;
      state.selectedDay=selectedDay=key==='pick-day'?day:'';
      main();
      if(day) root.querySelector('[data-day="'+day+'"]')?.focus({preventScroll:true});
      return;
    }
    if (key==='client-performance') return clientPerformance();
    if (key==='check-group-stock' && grouping) return checkStock();
    if (key==='add-group' && grouping && canEditGroups) return newGroup();
    if (key==='group') return groupDetails(row);
    if (key==='add-order') {
      groups=await getRows('/groups');
      if(root.isConnected) newOrder();
      return;
    }
    if (key==='next'||key==='prev') {
      if (await loadPage(key==='next'?nextOffset:Math.max(0,offset-50))) main();
      return;
    }
    if (key==='order') return orderDetails(row);
    if (key==='party') return partyDetails(row);
    if (key==='ar'||key==='ap') {state.side=side=key;state.search=search='';main();return;}
    if (key==='stock') {
      modal('更新库存 · '+row.name,'<p class="tr-help">'+h(row.owner+' / '+row.warehouse)+'。'+
        (row.kind==='代发'?'登记品牌最新回传的可供量。':'登记本次实盘实物总数，待发占用将自动扣除。')+'</p><div class="form-grid">'+
        field('操作编号',input('ref',reference('ST')))+field('库存日期',input('occurred_on',bjt(),'date'))+
        field(row.kind==='代发'?'品牌可供件数':'实物总件数',qtyInput('quantity',row.on_hand??''))+'</div>',{onSubmit:async v=>{
          await post('/stock',{ref:v.ref,sku:row.sku,warehouse:row.warehouse,owner:row.owner,occurred_on:v.occurred_on,quantity:Number(v.quantity)});
          await saved('库存已更新');
        }});return;
    }
    if (key==='moves') {
      const moves=await getRows('/moves');
      modal('库存流水',table(['日期','SKU','仓库 / 货主','变动件数','结存','原因'],
        moves.map(m=>[h(m.occurred_on),h(m.sku),stacked(m.warehouse,m.owner),h(m.delta),h(m.ending),h(m.reason)])),{large:true});return;
    }
    if (key==='vouchers') {
      const payments=await getRows('/payments');
      if (!root.isConnected) return;
      modal('收付款流水',table(['流水号','收付日期','类型','往来单位','原订单 / 行','核销金额'],
        payments.map(v=>[h(v.ref),h(v.paid_on),h(v.side==='ar'?'收款':'付款'),h(v.party),stacked(v.order_no,'行 '+v.line_no),cash(money,v.amount)])),{large:true});return;
    }
    if (key==='export') {
      const query=orderFilter();
      query.set('snapshot','csv');
      const {csv,count}=await get('/orders?'+query);
      downloadCSV('分销订单_'+bjt()+'.csv',csv);
      toast('已导出 '+count+' 行订单');
    }
  }
  main();
  if(grouping && groupFilter){const group=groups.find(g=>g.code===groupFilter);if(group)groupDetails(group);}
}
