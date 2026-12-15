import {columnClasses} from './table-columns.js';
// Monetary inputs are parsed as decimal text before conversion to integer fen.
const titles = { ads: '广告日报', rebates: '返点核算', advances: '垫款与回款' };

function decimalParts(value) {
  const match = /^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(String(value).trim());
  if (!match) throw new Error('金额和百分比最多支持两位小数');
  return Number(match[1]) * 100 + Number((match[2] || '').padEnd(2, '0'));
}

function shanghaiDate(offset = 0) {
  return new Date(Date.now() + (8 + offset * 24) * 3600000).toISOString().slice(0, 10);
}

function table(headers, rows, empty = '暂无记录') {
  const classes=columnClasses(headers);
  return '<div class="table-wrap"><table><thead><tr>' + headers.map((h,i) => '<th'+classes[i]+'>' + h + '</th>').join('') +
    '</tr></thead><tbody>' + (rows.length ? rows.map(r => '<tr>' + r.map((v,i) => '<td'+classes[i]+'>' + v + '</td>').join('') + '</tr>').join('') :
    '<tr><td class="empty" colspan="' + headers.length + '">' + empty + '</td></tr>') + '</tbody></table></div>';
}

function panel(title, detail, contents) {
  return '<section class="panel"><div class="panel-head"><div><h3>' + title + '</h3>' +
    (detail ? '<p class="muted">' + detail + '</p>' : '') + '</div></div>' + contents + '</section>';
}

function command(action, title, primary = false, extra = '') {
  return '<button type="button" class="btn ' + (primary ? 'primary' : 'secondary') +
    '" data-ad-action="' + action + '" ' + extra + '>' + title + '</button>';
}

function input(label, name, value, esc, type = 'text', attrs = 'required') {
  return '<label>' + esc(label) + '<input name="' + name + '" type="' + type + '" value="' + esc(String(value)) + '" ' + attrs + '></label>';
}

function select(label, name, options, esc, chosen) {
  return '<label>' + label + '<select required name="' + name + '">' + options.map(([v, text]) =>
    '<option value="' + esc(v) + '"' + (v === chosen ? ' selected' : '') + '>' + esc(text) + '</option>').join('') + '</select></label>';
}

function formSpec(action, context, item, esc) {
  const accounts = context.accounts;
  const clients = [...new Set(accounts.map(a => a.client))];
  const wallets = context.wallets?.map(w=>w.wallet_id) || [...new Set(accounts.map(a => a.wallet_id))];
  const productChoices = [['*', '全部产品'], ...[...new Set(accounts.map(a => a.product))].map(p => [p,p])];
  const pickClient = select('客户', 'client', clients.map(c => [c,c]), esc, item.client);
  const ref = (s, n) => input(s, n, '', esc, 'text', 'required maxlength="160"');
  const moneyField = (label, name, val = '', optional = false) =>
    input(label, name, val, esc, 'number', (optional ? '' : 'required ') + 'min="0" step="0.01" inputmode="decimal"');
  const dateField = (label, key, val = context.date) => input(label, key, val, esc, 'date');
  const today = shanghaiDate();
  if (action === 'account') return { title: '登记广告账户', endpoint: 'accounts', fields:
    ref('广告账户编号','account_id') + ref('客户名称','client') + ref('资金钱包编号','wallet_id') +
    input('投放产品','product','巨量千川',esc) + dateField('启用日期','start_date') };
  if (action === 'spend') return { title:'登记日消耗', endpoint:'spend', fields:
    select('广告账户','account_id',accounts.map(a => [a.account_id, a.client + ' · ' + a.account_id]),esc) +
    dateField('消耗日期','date') + moneyField('当日消耗（元）','spend') + moneyField('合格消耗（元，确认无合格消耗请填 0）','eligible'),
    amounts:['spend','eligible'] };
  if (action === 'wallet') return { title:'更新钱包余额',endpoint:'wallets',fields:
    select('资金钱包','wallet_id',wallets.map(w => [w,w]),esc) + dateField('余额快照日期','date',context.balance_date || context.date) +
    input('采集时刻（北京时间，可选）','clock','',esc,'time','step="1"') +
    moneyField('可用余额（元）','balance'),amounts:['balance'] };
  if (action === 'limits') return { title:'修改余额预警',endpoint:'limits',fields:
    input('客户','client',item.client,esc,'text','readonly') +
    moneyField('余额阈值（元）','low_balance',(item.low_balance / 100).toFixed(2)) +
    input('可投天数阈值','low_days',item.low_days,esc,'number','required min="0" max="365" step="1"'),
    amounts:['low_balance'] };
  if (action === 'split') {
    const shares = item.allocation?.shares || {};
    const percentFields = item.clients.map((client,i) => input(client+'（%）','part_'+i,
      Object.prototype.hasOwnProperty.call(shares,client) ? (shares[client]/100).toFixed(2) : '',esc,'number','required min="0" max="100" step="0.01"')).join('');
    return {title:'确认共享钱包分摊',endpoint:'allocations',fields:
      input('钱包编号','wallet_id',item.wallet_id,esc,'text','readonly') +
      dateField('生效日','effective_on',context.balance_date) + percentFields +
      input('确认依据（协议、预算单或经办记录）','reference','',esc)};
  }
  if (action === 'policy' || action === 'version') {
    const previous = action==='version';
    const accountsText = (item.account_ids || []).join(', ');
    const tierText = (item.tiers || []).map(t=>(item.metric?t.min:(t.min/100).toFixed(2))+','+(t.bps/100)).join('\n');
    return {title:previous?'登记新版条款':'新建返点政策', endpoint:'policies', amounts:['cap'],fields:
      (previous ? input('上一版本','previous_id',item.policy_id,esc,'text','readonly') : '') +
      ref('新版本编号','policy_id') + input('政策名称','name',item.name||'',esc) + pickClient +
      select('适用产品','product',productChoices,esc,item.product) +
      select('返点方向','layer',[['customer','我方返客户'],['agency','平台返我方（归属该客户）']],esc,item.layer) +
      input('合并达档客户（仅平台返我方，含归属客户，逗号分隔）','pool',(item.pooled_clients||[]).join(', '),esc,'text','') +
      input('考核指标与单位（如新客数，留空按金额达档）','metric',item.metric||'',esc,'text','maxlength="80"') +
      select('计提周期','cycle',[['monthly','自然月'],['quarterly','自然季度'],['contract','整个有效期累计']],esc,item.cycle) +
      dateField('生效日','start_date',previous?'':context.date.slice(0,7)+'-01') + dateField('失效日','end_date',previous?'':context.date) +
      input('政策出处或合同条款','reference',item.reference||'',esc,'text','maxlength="300"') +
      input('限定账户（逗号分隔，留空含全部适用账户）','scope',accountsText,esc,'text','') +
      select('计提基数','basis',[['eligible','已报合格消耗'],['spend','全部消耗']],esc,item.basis) +
      moneyField('基数计入比例（%）','ratio_pct',((item.ratio_bps??10000)/100).toFixed(2)) +
      select('阶梯算法','mode',[['flat','达标后全部按该档'],['progressive','按区间分段累进']],esc,item.mode) +
      '<label>每行填写「门槛（元或指标整数）,费率%」<textarea name="tiers" rows="3" required placeholder="0,2&#10;100000,3.5">'+esc(tierText)+'</textarea></label>' +
      moneyField('每个结算周期封顶（元，可留空）','cap',item.cap==null?'':(item.cap/100).toFixed(2),true) +
      select('奖励组合','combination',[['sole','独占，不与其他政策并计'],['stack','叠加，不同奖励组分别计提'],['highest','同一奖励组只取最高金额']],esc,item.combination) +
      input('奖励组名称（叠加、择高必填）','component',item.component||'',esc,'text','maxlength="160"')};
  }
  if (action === 'metric') return { title:'登记累计指标', endpoint:'confirmations', fields:
    input('政策编号','policy_id',item.policy_id,esc,'text','readonly') +
    input('截至日期','date',item.metric_date,esc,'date','readonly') +
    input('本期累计 · '+item.metric,'metric_value','',esc,'number','required min="0" max="10000000000000" step="1"') +
    ref('指标出处（提交后不可覆盖）','metric_reference') };
  if (action === 'confirm') return { title:item.actual==null?'登记实际返点':'更正实际返点 · V'+item.confirmation_version,endpoint:'confirmations',fields:
    input('政策编号','policy_id',item.policy_id,esc,'text','readonly') +
    input('结算期间','period',item.period,esc,'text','readonly') +
    input('核对日期','date',context.date > item.period_end ? item.period_end : context.date,esc,'date','readonly') +
    moneyField('实结金额（元）','amount',item.actual == null ? '' : (item.actual/100).toFixed(2)) +
    (item.actual==null?'':ref('更正原因（原实结 '+(item.actual/100).toFixed(2)+' 元）','reason')),amounts:['amount'] };
  if (action === 'advance') return { title:'登记垫款',endpoint:'advances',fields:
    ref('垫款单号','ref') + pickClient + dateField('发生日','date',today) + dateField('约定回款日','due',today) +
    '<label>广告账户（选填）<select name="account_id"><option value="">按客户</option>'+accounts.map(a=>'<option value="'+esc(a.account_id)+'">'+esc(a.client+' · '+a.account_id)+'</option>').join('')+'</select></label>' +
    input('跟进负责人（选填）','owner','',esc,'text','maxlength="160"') +
    moneyField('垫款金额（元）','amount'),amounts:['amount'] };
  if (action === 'repay') return { title:'登记分笔回款',endpoint:'repayments',fields:
    input('垫款单号','advance_ref',item.ref,esc,'text','readonly') +
    ref('本次回款流水号','ref') + dateField('实回日期','date',today) +
    moneyField('本次回款（元）','amount',(item.remaining/100).toFixed(2)),amounts:['amount'] };
  throw new Error('未知操作');
}

// Pin a version when the operator selects a key and day, never at submission.
function pinRecordVersion(form, action, context, ui) {
  const wallet = action==='wallet';
  const key = wallet ? 'wallet_id' : 'account_id';
  const collection = wallet ? 'wallets' : 'accounts';
  const initialDay = wallet ? context.balance_date : context.date;
  const status = document.createElement('p');
  status.setAttribute('role','status');
  form.querySelector('.form-grid').after(status);
  const save = form.querySelector('[type="submit"]');
  const idField = form.elements.namedItem(key);
  const dayField = form.elements.namedItem('date');
  let serial=0, pinned=null;
  async function refresh() {
    const request = ++serial;
    const day = dayField.value;
    const id = idField.value;
    pinned = null;
    save.disabled = true;
    status.textContent = '正在核对原记录…';
    try {
      if (!day || !id) throw new Error('请核对编号和日期');
      const result = day===initialDay ? context :
        await ui.api('/api/ads/report?'+new URLSearchParams({date:day,balance_date:day}));
      if (request!==serial) return;
      const row = result[collection].find(r=>r[key]===id);
      if (!Number.isSafeInteger(row?.version)) throw new Error('该日期尚未启用，或无法确认版本，请核对后重试');
      const amount = wallet ? (row.date===day ? row.balance : null) : row.spend;
      status.textContent = (amount==null ? '本日暂无记录' : '原金额 '+ui.money(amount))+' · 版本 '+row.version;
      pinned = {id,day,version:row.version};
      save.disabled = false;
    } catch (error) {
      if (request===serial) status.textContent = error.message;
    }
  }
  idField.addEventListener('change',refresh);
  dayField.addEventListener('input',refresh);
  refresh();
  return payload => {
    if (!pinned || pinned.id!==payload[key] || pinned.day!==payload.date)
      throw new Error('请等原记录核对完成再保存');
    payload.expected_version=pinned.version;
  };
}

function openForm(action, context, item, ui, onSaved) {
  const {esc,api} = ui;
  if (action !== 'account' && !(action==='wallet' ? context.wallets : context.accounts).length) {
    ui.toast('请先在广告日报登记广告账户'); return;
  }
  const spec = formSpec(action, context, item || {}, esc);
  const dialog = document.createElement('dialog');
  dialog.className = 'ad-dialog';
  dialog.setAttribute('aria-label', spec.title);
  dialog.innerHTML = '<form><h2>' + spec.title + '</h2><div class="form-grid">' + spec.fields +
    '</div><p role="alert" class="muted"></p><div class="actions"><button type="button" class="btn secondary" data-cancel>取消</button>' +
    '<button class="btn primary" type="submit">保存</button></div></form>';
  document.body.append(dialog);
  const form = dialog.querySelector('form');
  const pin = ['spend','wallet'].includes(action) ? pinRecordVersion(form,action,context,ui) : null;
  dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
  dialog.onclose = () => dialog.remove();
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    try {
      const payload = Object.fromEntries(new FormData(form));
      if (pin) pin(payload);
      for (const key of spec.amounts || []) {
        if (payload[key] === '') delete payload[key];
        else payload[key] = decimalParts(payload[key]);
      }
      if (action === 'spend' && (!Number.isSafeInteger(payload.eligible) || payload.eligible > payload.spend))
        throw new Error('请按平台认定填写合格消耗，金额不能超过当日消耗。');
      if (action === 'split') {
        payload.shares=Object.fromEntries(item.clients.map((client,i)=>[client,decimalParts(payload['part_'+i])]));
        item.clients.forEach((_,i)=>delete payload['part_'+i]);
        payload.previous_revision=payload.effective_on===item.allocation?.effective_on?item.allocation.revision:0;
      }
      if (action === 'policy' || action === 'version') {
        payload.account_ids=payload.scope.split(/[,，]/).map(x=>x.trim()).filter(Boolean);
        delete payload.scope;
        payload.pooled_clients=payload.pool.split(/[,，]/).map(x=>x.trim()).filter(Boolean);
        delete payload.pool;
        payload.metric=payload.metric.trim();
        payload.ratio_bps=decimalParts(payload.ratio_pct);
        delete payload.ratio_pct;
        payload.tiers = payload.tiers.trim().split(/\r?\n/).map(line => {
          const parts = line.trim().split(/[,，]/);
          if (parts.length !== 2) throw new Error('每行应填写门槛和费率，用逗号分隔');
          if (payload.metric && !/^\d+$/.test(parts[0].trim())) throw new Error('非金额指标门槛须为非负整数');
          return { min: payload.metric ? Number(parts[0]) : decimalParts(parts[0]), bps: decimalParts(parts[1].trim().replace(/%$/,'')) };
        });
      }
      if (action === 'confirm') payload.expected_version = item.confirmation_version;
      if (action === 'metric') payload.metric_value = Number(payload.metric_value);
      if (action === 'limits') payload.low_days = Number(payload.low_days);
      if (action === 'wallet') {
        if (payload.clock) payload.observed_at = payload.date + 'T' + payload.clock + '+08:00';
        delete payload.clock;
      }
      const receipt = await api('/api/ads/' + spec.endpoint, { method:'POST', body:payload });
      dialog.close();
      ui.toast(receipt.stale ? '已有更新的快照，本次记录已忽略' : '已保存');
      await onSaved();
    } catch (err) {
      if (dialog.isConnected) form.querySelector('[role="alert"]').textContent = err.message || '保存失败';
      else ui.toast(err.message || '刷新失败');
    } finally { button.disabled = false; }
  };
  dialog.showModal();
}

function stats(items) {
  return '<div class="stats-grid">' + items.map(([label,value]) => '<div class="stat"><span class="muted">' +
    label + '</span><strong>' + value + '</strong></div>').join('') + '</div>';
}

function badge(text, esc) {
  const kind = ['正常','已结清'].includes(text) ? 'good' :
    ['余额预警','已逾期'].includes(text) ? 'danger' : 'warn';
  return '<span class="badge ' + kind + '">' + esc(text) + '</span>';
}

function drawReport(result, ui) {
  const {esc} = ui;
  const cash = v => v == null ? '<span class="muted">待补</span>' : esc(ui.money(v));
  const customers = result.clients.map((c, idx) => [
    esc(c.client),c.active_on_cutoff?cash(c.spend):'—',c.active_on_cutoff?cash(c.month_spend):'—',c.active_on_cutoff?cash(c.average)+(c.avg_days ? '（'+c.avg_days+' 天）' : ''):'—',cash(c.balance)+(c.balance_date && !c.balance_fresh ? '<br>快照 '+esc(c.balance_date) : ''),
    c.days_left == null ? '—' : esc(String(c.days_left)),badge(c.status,esc),
    command('limits','设阈值',false,'data-row="'+idx+'"')]);
  const wallets = result.wallets.map((w,i) => {
    const shares = w.allocation;
    const labels = shares?.valid ? Object.entries(shares.shares).map(([c,b])=>esc(c)+' '+(b/100)+'% '+cash(w.allocated[c])).join('<br>') : '';
    const split = w.clients.length>1 ? (labels || '待确认')+'<br>'+command('split','确认分摊',false,'data-row="'+i+'"') : '单一客户';
    const source = shares ? '<br><span class="muted">'+esc(shares.effective_on+' · '+shares.reference)+'</span>':'';
    return [esc(w.wallet_id),esc(w.clients.join('、')),cash(w.balance),split+source,esc(w.observed_at ? w.observed_at.slice(0,19).replace('T',' ') : w.date || '待补')];
  });
  const accounts = result.accounts.map(a => [esc(a.account_id),esc(a.client),esc(a.product),esc(a.wallet_id),cash(a.spend)]);
  return stats([['当日消耗',cash(result.totals.spend)],['月累计消耗',cash(result.totals.month_spend)],['钱包可用余额',cash(result.totals.balance)]]) +
    panel('客户消耗与预警','日均取最近 7 天。开户不足 7 天按开户后天数计算，期间缺报则显示待补。',table(
      ['客户','当日消耗','本月累计','近 7 日日均','钱包余额','可投天数','状态','操作'],customers)) +
    panel('资金钱包','每个钱包计入合计一次。余额按所选截止日期前最后一次快照显示。',table(['钱包编号','关联客户','可用余额','分摊明细','快照时间（北京时间）'],wallets)) +
    panel('广告账户','',table(['账户编号','客户','投放产品','资金钱包','当日消耗'],accounts));
}

function drawRebates(result, ui) {
  const {esc} = ui;
  const cash = v => v == null ? '待核' : esc(ui.money(v));
  const layer = l => l==='agency' ? '平台返我方' : '我方返客户';
  const cycle = {monthly:'自然月',quarterly:'自然季',contract:'政策有效期'};
  const combine = {sole:'独占',stack:'叠加',highest:'组内择高'};
  const rows = result.rows.map((r,idx) => {
    const name = '<strong>'+esc(r.name)+'</strong><br><span class="muted">'+esc(r.policy_id)+' · V'+r.version_no+'</span>';
    const metric = r.metric ? '<br>'+esc(r.metric)+' · '+(r.metric_value==null?'待填报':esc(String(r.metric_value))+' · '+esc(r.metric_reference)) : '';
    const base = cash(r.base) + metric + (r.missing ? '<br><span class="badge warn">缺 '+r.missing+' 条账户日数据</span>' : '');
    const terms = '<details><summary>'+esc(combine[r.combination])+' · '+(r.mode==='flat'?'达档':'分段')+'</summary>'+
      '<p>'+esc(r.product==='*'?'全部产品':r.product)+' · '+(r.basis==='spend'?'全部消耗':'合格消耗')+' × '+(r.ratio_bps/100)+'%</p>'+
      '<p>'+r.tiers.map(t=>(r.metric?t.min:cash(t.min))+' 起 '+(t.bps/100)+'%').join('<br>')+'</p>'+
      (r.component?'<p>奖励组 '+esc(r.component)+'</p>':'')+
      (r.cap==null?'':'<p>周期封顶 '+cash(r.cap)+'</p>')+
      (r.reference?'<p>'+esc(r.reference)+'</p>':'')+
      (r.account_ids.length?'<p>限定 '+esc(r.account_ids.join('、'))+'</p>':'')+'</details>';
    const pool = r.pooled_clients?.length ? '<br>合并 '+esc(r.pooled_clients.join('、')) : '';
    const history = r.confirmation_history?.length ? '<details><summary>实结历史 · '+r.confirmation_version+'</summary>'+
      r.confirmation_history.map(h=>'<p>V'+h.version+' · '+cash(h.amount)+' · '+esc(h.actor||'历史记录')+
        '<br>'+esc(h.reason)+'<br>'+esc(h.time||'时间未知')+'</p>').join('')+'</details>' : '';
    const recordMetric = r.metric && r.metric_value==null ? command('metric','填报指标',false,'data-row="'+idx+'"') : '';
    const confirm=r.review?'<a href="#reconcile?day='+encodeURIComponent(r.review.day)+
      '&amp;account='+encodeURIComponent(r.review.account_id)+'">核对日耗 ↗</a>':
      command('confirm',r.actual==null?'登记实结':'更正实结',false,'data-row="'+idx+'"');
    return [name,esc(r.client)+'<br>'+layer(r.layer)+pool,esc(r.period)+'<br><span class="muted">'+esc(r.period_start+' 至 '+r.period_end)+'</span>',
      terms,base,cash(r.estimated)+'<br><span class="muted">'+esc(r.decision)+'</span>',cash(r.actual)+history,
      r.difference==null?'—':cash(r.difference),recordMetric+confirm];
  });
  const totals = result.totals.map(r=>[esc(r.client),layer(r.layer),esc(r.period),cash(r.estimated),
    cash(r.lower_bound_estimated)]);
  const versions = result.versions.map((v,i)=>[
    esc(v.name),esc(v.policy_id)+' · V'+v.version_no,esc(v.client),layer(v.layer),cycle[v.cycle],
    esc(v.start_date+' 至 '+v.effective_end),esc(v.previous_id||'—'),
    v.next_start?'—':command('version','建新版本',false,'data-row="'+i+'"')]);
  return panel('各客户返点','按结算期间和返点方向分别汇总。合并达档的返点整笔计入指定归属客户。',table(['客户','方向','结算期间','预估返点','据已报消耗可确认的下限'],totals,'当期暂无政策'))+
    panel('政策试算明细','金额来自所选日期及以前已报的消耗，缺报的期间显示待核。',table(
    ['政策版本','客户 / 方向','结算期间','计算规则','计提基数','计入金额','实际返点','期末差额','操作'],rows,'当期暂无生效政策'))+
    panel('政策版本','按生效日期保存条款和历史版本。',table(['名称','编号','客户','方向','周期','有效期','前版','操作'],versions));
}

function drawAdvances(result, ui) {
  const {esc} = ui;
  const cash = v => esc(ui.money(v));
  const rows=result.rows.map((r,idx) => {
    const payments = r.payments.length ? '<details><summary>'+r.payments.length+' 笔回款</summary>' +
      r.payments.map(p => '<p>'+esc(p.date)+' · '+esc(p.ref)+' · '+cash(p.amount)+'</p>').join('')+'</details>' : '—';
    const status = !r.remaining?'已结清':r.overdue?'已逾期':'待回款';
    return [esc(r.ref),esc(r.client),esc(r.account_id || '按客户'),esc(r.owner || '未登记'),esc(r.date),esc(r.due),cash(r.amount),cash(r.paid),cash(r.remaining),
      badge(status,esc)+(r.overdue?' '+r.overdue+' 天':''),payments,
      r.remaining ? command('repay','登记回款',false,'data-row="'+idx+'"') : '—'];
  });
  const sum = (fn) => result.rows.reduce((v,r) => v+fn(r),0);
  return stats([['累计垫款',cash(sum(r => r.amount))],['待收本金',cash(sum(r => r.remaining))],['逾期待收',cash(sum(r => r.overdue ? r.remaining : 0))]]) +
    panel('垫款明细','按查看日期核算剩余本金，回款可分笔登记。',table(
      ['垫款单号','客户','广告账户','跟进负责人','发生日','到期日','本金','已回款','待收','状态','回款记录','操作'],rows));
}

export async function renderAds(page, ui) {
  const {root,esc,api} = ui;
  let day = page === 'advances' ? shanghaiDate() : shanghaiDate(-1);
  let balanceDay = shanghaiDate();
  const requested=ui.params?.get('date'), balance=ui.params?.get('balance_date');
  const isoDay=s=>/^\d{4}-\d{2}-\d{2}$/.test(s);
  if(isoDay(requested))day=requested;
  if(isoDay(balance)&&balance>=day)balanceDay=balance;
  const view = document.createElement('div');
  view.className = 'stack';
  root.replaceChildren(view);
  let serial = 0;
  async function load() {
    const version = ++serial;
    const path = {ads:'report',rebates:'rebates',advances:'advances'}[page];
    const params = new URLSearchParams({date:day});
    if (page==='ads') params.set('balance_date',balanceDay);
    const [result,accountList] = await Promise.all([
      api('/api/ads/'+path+'?'+params),
      page==='ads' ? Promise.resolve(null) : api('/api/ads/accounts')
    ]);
    if (version!==serial || !root.contains(view)) return;
    const client=page==='advances'?ui.params?.get('client'):null;
    // The same filtered list supplies row indices for the repayment form.
    if(client)result.rows=result.rows.filter(row=>row.client===client);
    const context = { date: result.date, balance_date:result.balance_date, accounts: accountList || result.accounts, wallets:result.wallets };
    const primary = page==='ads' ? '<a class="btn secondary" href="#reconcile">千川日耗核对</a>'+command('spend','登记消耗',true)+command('wallet','更新余额')+command('account','新增账户') :
      page==='rebates' ? command('policy','新建返点政策',true) : command('advance','新增垫款',true);
    view.innerHTML = '<div class="toolbar"><form class="actions" data-filter>' +
      input(page==='ads'?'消耗日期':'查看截至','date',day,esc,'date') +
      (page==='ads' ? input('余额截至','balance_date',balanceDay,esc,'date') : '') +
      '<button type="submit" class="btn secondary">查询</button></form><div class="actions">'+primary+'</div></div>' +
      (client?'<p>仅看 '+esc(client)+'　<a href="#advances?date='+esc(day)+'">查看全部客户</a></p>':'')+
      (page==='ads' ? drawReport(result,ui) : page==='rebates'?drawRebates(result,ui):(!result.rows.length&&!ui.demo ?
      panel('未查到垫款流水','截至 '+esc(day)+'，所选范围尚无已登记的垫款。金额未知。','<p>请核对垫款单号、实际付款日、本金、约定回款日和逐笔回款凭证。千川消耗仅作客户与账户核对，不能据此认定已垫款。</p><a class="text-link" href="#ads">查看客户与账户 →</a>') : drawAdvances(result,ui)));
    if(page==='rebates'){
      const {mountProfit}=await import('./profit.js');
      if(version!==serial || !root.contains(view))return;
      const host=document.createElement('section');
      view.prepend(host);
      mountProfit(host,ui,accountList,day);
    }
    const operational=new Set(['account','spend','wallet','limits']);
    view.querySelectorAll('[data-ad-action]').forEach(b=>{
      const allowed=operational.has(b.dataset.adAction)?'operations':'finance';
      if(!['admin','editor',allowed].includes(ui.role)) b.remove();
    });
    view.querySelector('[data-filter]').onsubmit = event => {
      event.preventDefault();
      const values = new FormData(event.currentTarget);
      day = values.get('date');
      balanceDay = values.get('balance_date') || day;
      load().catch(e => ui.toast(e.message));
    };
    view.querySelectorAll('[data-ad-action]').forEach(btn => {
      btn.onclick = () => {
        const action=btn.dataset.adAction;
        const records = action==='split' ? result.wallets : action==='version' ? result.versions : page==='ads' ? result.clients : result.rows;
        openForm(btn.dataset.adAction,context,records[Number(btn.dataset.row)],ui,load);
      };
    });
    if(page==='advances' && ui.agentFeed && !ui.demo) {
      const {mountAdEvidence}=await import('./ad-evidence.js');
      if(version===serial&&root.contains(view))await mountAdEvidence(page,{...ui,root:view},day);
    }
  }
  if (!(page in titles)) throw new Error('广告页面不存在');
  await load();
}
