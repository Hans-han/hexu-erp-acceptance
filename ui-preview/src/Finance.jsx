import React, {useEffect, useState} from 'react';
import {IconAlertCircle, IconChevronRight, IconClipboardList, IconLock, IconSearch} from '@tabler/icons-react';
import {Tabs, Drawer, Button, DayPick, Tag, money} from './ui.jsx';
import {clients} from './model.js';
import {ORDERS} from './Trade.jsx';
import './finance.css';

const views = [['receive','客户应收'],['pay','品牌应付'],['funds','客户资金']];
const dec = n => '2026-12-' + String(n).padStart(2,'0');
const labels = {receive:'收',pay:'付'};
// All ledger amounts are integer cents. A sale is never treated as a receipt.
const ledgers = {
  receive: [
    ['山野研究所','YS-1201',1,10,824000,[[8,496000]]],
    ['有间好物','YS-1203',3,16,1275600,[[5,400000],[12,260000]]],
    ['禾木生活','YS-1207',7,18,482000,[]],
    ['山野研究所','YS-1210',10,25,361600,[]],
    ['有间好物','YS-1202',2,11,744000,[[9,744000]]],
    ['禾木生活','YS-1204',4,12,184200,[[12,184200]]],
  ],
  pay: [
    ['柚白个护','YF-1203',3,16,724000,[[7,240000]]],
    ['栖木家居','YF-1206',6,20,381600,[]],
    ['清风日用','YF-1208',8,22,295000,[[10,100000]]],
    ['云涧茶业','YF-1202',2,11,591000,[[6,300000],[9,291000]]],
  ],
};

function ledgerRows(view, day) {
  return ledgers[view].filter(row=>dec(row[2])<=day).map(([name,no,start,due,amount,events])=>{
    const payments=events.filter(([d])=>dec(d)<=day);
    const paid=payments.reduce((sum,[,value])=>sum+value,0);
    const left=amount-paid;
    const state=!left?'已结清':dec(due)<day?'已逾期':'待'+labels[view];
    return {name,no,start:dec(start),due:dec(due),amount,paid,left,state,payments};
  });
}

// No evidence is distinct from a verified zero. All records are fictitious.
const cashRecords = [
  {credit:6000000,deposit:1800000,advance:700000},
  {credit:2400000,deposit:0,advance:null},
  {credit:null,deposit:560000,advance:0},
  {credit:5000000,deposit:null,advance:1560000},
  {credit:1200000,deposit:200000,advance:null},
];
function fundRows(day, canSeeCredit) {
  return clients.map((client,i)=>{
    const known=day>=dec(i+1) ? cashRecords[i] : null;
    const credit=canSeeCredit ? known?.credit : undefined;
    const deposit=known?.deposit, advance=known?.advance;
    return {name:client.name,no:client.id,credit,deposit,advance,asof:dec(i+1),
      hasRecord:[credit,deposit,advance].some(n=>n!=null)};
  });
}

const tones={'已结清':'green','已逾期':'red','待收':'amber','待付':'amber'};
function Value({amount}) {
  return amount==null?<span className="fx-unknown">无凭证</span>:money(amount);
}

function LedgerDetail({item,verb,onClose,sales}) {
  return <Drawer title={item.name} subtitle={'禾序示例台账 · '+item.no} onClose={onClose}
    footer={<>{sales&&<Button kind="plain" onClick={sales}>查看客户销售依据</Button>}<Button kind="primary" onClick={onClose}>返回列表</Button></>}>
    <div className="fx-sheet">
      <div className="fx-balance"><div className="between"><span>台账待{verb}</span><Tag tone={tones[item.state]}>{item.state}</Tag></div><strong>{money(item.left)}</strong></div>
      <dl><dt>应{verb}金额</dt><dd>{money(item.amount)}</dd><dt>已{verb}金额</dt><dd>{money(item.paid)}</dd><dt>登记日</dt><dd>{item.start}</dd><dt>到期日</dt><dd>{item.due}</dd></dl>
      <h3>{verb}款记录</h3>
      {item.payments.length?<dl>{item.payments.map(([d,value])=>
        <React.Fragment key={d}><dt>{dec(d)}</dt><dd>{money(value)}</dd></React.Fragment>)}</dl>:<p>截至所选日期，台账尚无{verb}款记录。</p>}
      <p className="muted">仅按已登记的应{verb}与{verb}款记录计算，未与吉客云余额核对。</p>
    </div>
  </Drawer>;
}

function SalesDetail({day,company,onClose,openOrder}) {
  const [lookup,setLookup]=useState('');
  const orders = ORDERS.filter(order=>order.date<=day && order.date.slice(0,7)===day.slice(0,7) && (!company||order.company===company)&&
    [order.no,order.sku,order.name,order.company].join(' ').toLowerCase().includes(lookup.trim().toLowerCase()));
  return <Drawer title="销售依据" subtitle={(company||'全部客户')+' · 月初至 '+day} onClose={onClose}
    footer={<Button kind="primary" onClick={onClose}>返回核对</Button>}>
    <div className="fx-sheet">
      <p className="fx-note">这里展示终端销售额，含取消单。销售金额不计入待收或待付。</p>
      <div className="fx-lookup"><input type="search" aria-label="查找销售依据" placeholder="搜索客户、商品或订单号" value={lookup} onChange={e=>setLookup(e.target.value)}/><span>{orders.length} 单</span></div>
      {orders.length===0&&<p className="empty">所选范围暂无销售单。</p>}
      {orders.map(order=><button type="button" className="fx-sale" key={order.no} onClick={()=>openOrder(order.no)}>
        <span><b>{order.name}</b><small>{order.company} · {order.date}</small><small>{order.no} · {order.status}</small></span>
        <strong>{money(order.amount)}</strong><IconChevronRight size={16}/>
      </button>)}
    </div>
  </Drawer>;
}

function SourceDetail({day,isPay,onClose}) {
  const doc=isPay?'供应商应付单':'销售财务单';
  return <Drawer title="核对依据" subtitle={'月初至 '+day+' · 模拟同步结果'} onClose={onClose}
    footer={<Button kind="primary" onClick={onClose}>返回核对</Button>}>
    <div className="fx-sheet">
      <h3>禾序往来台账</h3><p>仅汇总所选日期前及当日已登记的单据和收付款。每笔待结金额可在明细中核对。</p>
      <h3>吉客云{isPay?'供应商':'客户'}余额</h3>
      <p className="fx-note">余额查询失败，暂无可核实的余额。本页保留禾序台账，并单独标出未获取的项目。</p>
      <h3>吉客云{doc}</h3>
      <dl><dt>{isPay?'单据日期':'创建日期'}</dt><dd>{day.slice(0,7)}-01 至 {day}</dd><dt>来源代码</dt><dd>{isPay?'2, 11, 12, 13, 21, 22':'18'}</dd><dt>匹配单据</dt><dd>0 笔</dd></dl>
      <p className="muted">只代表本期所选来源没有匹配原单，无法据此确认欠款已结清。</p>
    </div>
  </Drawer>;
}

function FundsDetail({item,day,canSeeCredit,onClose}) {
  return <Drawer title={item.name} subtitle={'客户资金 · 截至 '+day} onClose={onClose}
    footer={<Button kind="primary" onClick={onClose}>返回列表</Button>}>
    <div className="fx-sheet">
      <dl>{canSeeCredit&&<><dt>获批授信额度</dt><dd><Value amount={item.credit}/></dd></>}
        <dt>客户预存余额</dt><dd><Value amount={item.deposit}/></dd>
        <dt>垫款待收本金</dt><dd><Value amount={item.advance}/></dd></dl>
      {item.hasRecord&&<><h3>核对依据</h3>
        <dl>{canSeeCredit&&item.credit!=null&&<><dt>授信审批记录</dt><dd>{item.asof}</dd></>}
          {item.deposit!=null&&<><dt>预存对账单</dt><dd>{item.asof}</dd></>}
          {item.advance!=null&&<><dt>垫款对账单</dt><dd>{item.asof}</dd></>}</dl></>}
      {!canSeeCredit&&<p className="fx-lock"><IconLock size={15}/> 授信额度仅财务岗位可见</p>}
      <p className="muted">无凭证的项目保留未知。预存和垫款分别核对，不自动抵扣。</p>
    </div>
  </Drawer>;
}

export function Finance({route,go,day,role}) {
  const view=views.some(([k])=>k===route.view)?route.view:'receive';
  const isPay=view==='pay',funds=view==='funds',verb=labels[view],canSeeCredit=role==='finance';
  const [query,setQuery]=useState(route.q||'');
  const [state,setState]=useState(route.status||'');
  const [asOf,setAsOf]=useState(day||dec(14));
  const [drawer,setDrawer]=useState(null);
  const close=()=>setDrawer(null);
  useEffect(()=>{setQuery(route.q||'');setState(route.status||'');setDrawer(null)},[route.q,route.status,view,role]);
  useEffect(()=>{if(day)setAsOf(day)},[day]);
  const date=asOf||day||dec(14);
  const entries=funds?fundRows(date,canSeeCredit):ledgerRows(view,date);
  const term=query.trim().toLowerCase();
  const filtered=entries.filter(row=>[row.name,row.no].some(v=>v.toLowerCase().includes(term))&&(!state||row.state===state));
  const pending=filtered.reduce((s,r)=>s+(r.left||0),0);
  const overdue=filtered.filter(r=>r.state==='已逾期').reduce((s,r)=>s+r.left,0);
  const openSales=company=>setDrawer({kind:'sales',company});
  const show=entry=>setDrawer({kind:funds?'funds':'ledger',item:entry});
  const dateLabel=<DayPick label="财务截至日期" day={date} setDay={setAsOf} />;
  return <div className="stack fx-root">
    <div className="page-heading"><h1>财务</h1>{dateLabel}</div>
    <Tabs options={views} value={view} onChange={key=>go({page:'finance',view:key,q:''})}/>
    {!funds&&<section className="panel fx-totals" aria-label="台账和外部来源">
      <div><span>{query.trim()||state?'筛选':'台账'}待{verb}合计</span><strong>{filtered.length?money(pending):'无记录'}</strong></div>
      <div><span>逾期待{verb}</span><strong className={overdue?'fx-overdue':''}>{filtered.length?money(overdue):'无记录'}</strong></div>
      <div><span>吉客云{isPay?'供应商':'客户'}余额</span><strong className="fx-unread"><IconAlertCircle size={16}/>未获取</strong></div>
      <div><span>本月{isPay?'应付原单':'销售财务原单'}</span><strong>0 笔</strong></div>
      <Button kind="link" onClick={()=>setDrawer({kind:'source'})}>核对依据<IconChevronRight size={15}/></Button>
    </section>}
    <section className="panel fx-book">
      <div className="panel-head fx-filters">
        <h2>{funds?'资金明细':'往来台账'}<span className="muted" aria-live="polite">{filtered.length} {funds?'家':'笔'}</span></h2>
        <div className="fx-actions">
          <label className="fx-search"><IconSearch size={16}/><input type="search" placeholder={funds?'搜索客户':'往来单位或单号'} aria-label={funds?'搜索资金客户':'筛选往来单位或单号'} value={query} onChange={e=>setQuery(e.target.value)}/></label>
          {!funds&&<><select aria-label="台账状态" value={state} onChange={e=>setState(e.target.value)}>
            <option value="">全部状态</option>{['已逾期','待'+verb,'已结清'].map(k=><option key={k}>{k}</option>)}
          </select><Button kind="plain" onClick={()=>openSales('')}><IconClipboardList size={16}/>销售依据</Button></>}
          {funds&&!canSeeCredit&&<span className="fx-lock"><IconLock size={15}/>授信仅财务可见</span>}
        </div>
      </div>
      <div className="table-wrap"><table className={funds?"fx-table fx-funds":"fx-table"}>
        <thead>{funds?<tr><th>客户</th>{canSeeCredit&&<th className="num">获批授信</th>}<th className="num">预存余额</th><th className="num">垫款待收</th><th>操作</th></tr>:
        <tr><th>往来单位 / 单号</th><th className="fx-secondary">到期日</th><th className="num fx-secondary">应{verb}金额</th><th className="num fx-secondary">已{verb}</th><th className="num">待{verb}</th><th>状态</th><th>操作</th></tr>}</thead>
        <tbody>{filtered.map(r=><tr key={r.no}>
          <td><b>{r.name}</b>{!funds&&<small>{r.no}</small>}</td>
          {funds?<>{canSeeCredit&&<td className="num"><Value amount={r.credit}/></td>}<td className="num"><Value amount={r.deposit}/></td><td className="num"><Value amount={r.advance}/></td></>:
          <><td className="fx-secondary">{r.due}</td><td className="num fx-secondary">{money(r.amount)}</td><td className="num fx-secondary">{money(r.paid)}</td>
          <td className={'num '+(r.state==='已逾期'?'fx-overdue':'')}><b>{money(r.left)}</b></td><td><Tag tone={tones[r.state]}>{r.state}</Tag></td></>}
          <td><Button kind="link" aria-label={r.name+' '+r.no+' 明细'} onClick={()=>show(r)}>明细</Button></td>
        </tr>)}</tbody>
      </table></div>
      {!filtered.length&&<div className="empty">{entries.length?'没有符合条件的记录':'截至所选日期暂无台账记录'} <Button kind="link" onClick={()=>{setState('');setQuery('');if(!entries.length)setAsOf(dec(14))}}>{entries.length?'清空筛选':'查看 12 月 14 日'}</Button></div>}
      {funds&&<p className="fx-caption">仅列已确认的金额。无凭证表示数据未知，未按零处理。</p>}
    </section>
    {drawer?.kind==='source'&&<SourceDetail day={date} isPay={isPay} onClose={close}/>}
    {drawer?.kind==='ledger'&&<LedgerDetail item={drawer.item} verb={verb} onClose={close} sales={!isPay?()=>openSales(drawer.item.name):null}/>}
    {drawer?.kind==='funds'&&<FundsDetail item={drawer.item} day={date} canSeeCredit={canSeeCredit} onClose={close}/>}
    {drawer?.kind==='sales'&&<SalesDetail day={date} company={drawer.company} onClose={close} openOrder={q=>go({page:'trade',view:'orders',q})}/>}
  </div>;
}
