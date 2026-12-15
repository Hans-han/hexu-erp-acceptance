// Isolated sales evidence tests. No upstream queries or operational writes.
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const styles=['style.css','workspace.css','reconcile.css'];
const files=[...styles,'order-reader.js','sales-evidence.js','finance-evidence.js','trade.js','table-columns.js','supplier.js'];
const assets=new Map(await Promise.all(files.map(async f=>['/'+f,await readFile(new URL('../static/'+f,import.meta.url),'utf8')])));
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});

async function run(width){
  const page=await browser.newPage({viewport:{width,height:880},locale:'zh-CN',timezoneId:'Asia/Shanghai'});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(4500);
  await page.route('**/*',r=>{
    const u=new URL(r.request().url());
    if(u.origin!=='https://offline.invalid')return r.abort();
    if(u.pathname==='/')return r.fulfill({contentType:'text/html',body:'<!DOCTYPE html><meta charset="utf-8">'+
      styles.map(n=>'<link rel="stylesheet" href="/'+n+'">').join('')+
      '<div id="app"><main id="main"><div class="page-heading"><h1></h1></div><div id="work-panel" class="module-root"></div></main></div>'});
    const source=assets.get(u.pathname);
    return source?r.fulfill({contentType:u.pathname.endsWith('.css')?'text/css':'text/javascript',body:source}):r.abort();
  });
  await page.goto('https://offline.invalid/');
  await page.evaluate(async()=>{
    const {renderTrade}=await import('/trade.js');
    const {renderSupplier}=await import('/supplier.js');
    const {mountSalesEvidence}=await import('/sales-evidence.js');
    const {mountOrderReader}=await import('/order-reader.js');
    const root=document.querySelector('#work-panel');
    const yuan=new Intl.NumberFormat('zh-CN',{style:'currency',currency:'CNY'});
    const money=cents=>yuan.format(cents/100);
    const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    window.calls=[];
    window.mode='ready';
    window.writes=0;
    const api=async(path,opts={})=>{
      const u=new URL(path,location.href);
      if((opts.method||'GET')!=='GET') {window.writes++;throw Error('Unexpected write');}
      if(u.pathname==='/api/supplier/overview')return {summary:[],rows:[],brands:[],as_of:'2026-12-14',unmatched_count:0};
      if(u.pathname==='/api/trade/settlements')return {rows:window.ledger?[{party:'内部',balance:120,paid:30,total:150,groups:1}]:[]};
      if(u.pathname!=='/api/trade/orders') throw Error('Unexpected operation');
      const p=u.searchParams;
      if(!p.has('source'))return {rows:[],next_offset:null};
      if(p.get('source')!=='jackyun')throw Error('Unknown source');
      window.calls.push(path);
      if(p.get('view')==='finance'){
        const kind=p.get('kind'),offset=Number(p.get('offset')),q=p.get('q');
        const available_kinds=window.finance||[];
        if(!available_kinds.includes(kind))return {state:'unconfigured',kind,rows:[],total:null,available_kinds};
        if(q==='slow')await new Promise(resolve=>window.finishSlow=resolve);
        const total=window.noBills||q==='无匹配'?0:q?1:51;
        const rows=Array.from({length:Math.min(total-offset,50)},(_,i)=>({
          company:'某公司 <img src=x>',unit:'单位'+(i+offset),date:kind.endsWith('balance')?'2026-12':'2026-12-14 15:00:00',
          bill_no:'D-'+(i+offset),status:'已审核',writeoff:null,amount_cents:12345,available_cents:null,
          income_cents:0,outgo_cents:-2800,
        }));
        return {kind,state:window.mode,start:'2026-12',end:'2026-12',observed_at:'2026-12-15 01:00:00',
          total,rows,offset,limit:50,next_offset:offset+50<total?offset+50:null,available_kinds,...window.financeExtra};
      }
      const offset=Number(p.get('offset')), q=p.get('q');
      if(q==='slow')await new Promise(resolve=>window.finishSlow=resolve);
      if(window.mode==='exception')throw Error('SENSITIVE INTERNAL MESSAGE');
      const detail=p.has('detail')||!p.has('view');
      const total=window.mode==='empty'||q==='无匹配'?0:q||detail||p.get('group')==='status'?1:51;
      const first={goods_name:'测试商品 <img src=x>',sku:'S100',status:'9090'};
      const summary={orders:total,lines:total,qty:total*2,amount_cents:total*1234,unknown_amounts:0};
      const rows=Array.from({length:Math.min(total-offset,50)},(_,i)=>detail?
        {...first,order_no:'A#B&C',ordered_at:'2026-12-10 18:00:00',qty:2,amount_cents:1234}:
        {...first,id:String(offset+i).padStart(64,'0'),orders:1,lines:1,qty:2,amount_cents:i===1?null:1234,unknown_amounts:i===1?1:0});
      return {source:'jackyun',state:window.mode==='empty'?'ready':window.mode,start:'2026-12-11 00:00:00',end:'2026-12-14 23:59:59',
        observed_at:'2026-12-15 00:30:00',excluded_orders:2,total,offset,limit:50,next_offset:offset+50<total?offset+50:null,
        rows,summary,completed:summary,cancelled:{orders:0}};
    };
    let ac;
    window.openPage=async(page,{role='viewer',agentFeed=true,demo=false,filter='',ledger=false}={})=>{
      ac?.abort(); ac=new AbortController(); window.ledger=ledger;
      document.querySelector('#app').dataset.view=page;
      document.querySelector('h1').textContent={settlements:'应收应付',supplier:'品牌原单对账'}[page]||'订单明细';
      const ui={root,role,agentFeed,demo,api,esc,money,signal:ac.signal,params:new URLSearchParams(filter),tabState:{},toast:()=>{}};
      if(page==='supplier')await renderSupplier(page,ui);
      else await renderTrade(page,ui);
      if(page==='orders')await mountOrderReader(ui);
      else await mountSalesEvidence(page,ui);
    };
    await window.openPage('settlements');
  });
  const host=page.locator('[data-sales-evidence]'), ledger=page.locator('#work-panel'), panel=host.locator('#sales-evidence');
  const status=panel.locator('[role=status]'), search=panel.locator('input[type=search]'), table=panel.locator('tbody tr');
  const capture=async name=>{if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/'+name+'-'+width+'.png'})};
  const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.ok(await panel.isVisible());
  assert.ok(await ledger.isHidden());
  assert.match(await table.first().innerText(),/已完成/);
  assert.match(await status.innerText(),/2 单/);
  await fits();await capture('evidence-status');
  await host.locator('[data-source=erp]').click();
  assert.ok(await ledger.isVisible());
  assert.doesNotMatch(await ledger.innerText(),/¥0\.00/);
  await page.evaluate(()=>window.openPage('supplier'));
  await table.first().waitFor();
  assert.equal(await table.count(),50);
  assert.match(await table.nth(1).innerText(),/缺 1 行/);
  assert.equal(await panel.locator('img').count(),0);
  await fits();await capture('evidence-product');
  await panel.locator('[data-offset="50"]').click();
  assert.equal(await table.count(),1);
  await table.first().locator('[data-detail]').click();
  assert.equal(await table.count(),1);
  const link=table.locator('a');
  assert.equal(await link.getAttribute('href'),'#orders?q=A%23B%26C');
  await fits();
  await panel.locator('[data-read=back]').click();
  assert.equal(await table.count(),1);
  await panel.locator('select').selectOption('completed');
  assert.match(await page.evaluate(()=>window.calls.at(-1)),/scope=completed/);
  await search.fill('slow');
  await search.press('Enter');
  await search.fill('无匹配');
  await search.press('Enter');
  await page.evaluate(()=>window.finishSlow());
  assert.match(await panel.innerText(),/没有符合/);
  await panel.locator('[data-read=clear]').click();
  assert.equal(await table.count(),50);
  for(const [mode,pattern] of [['stale',/超过 24/],['empty',/没有可核对/],['error',/读取失败/],['unavailable',/尚未接入/],['exception',/读取失败/]]){
    await page.evaluate(mode=>window.mode=mode,mode);
    await panel.locator('[data-read=refresh]').click();
    assert.match(await panel.innerText(),pattern);
    assert.doesNotMatch(await panel.innerText(),/SENSITIVE/);
  }
  await page.evaluate(()=>{window.mode='ready';return window.openPage('settlements',{ledger:true});});
  assert.ok(await ledger.isVisible());
  assert.match(await ledger.innerText(),/1\.20/);
  await page.evaluate(()=>window.openPage('orders',{filter:'q=A%23B%26C'}));
  assert.equal(await page.locator('#sales-window input').inputValue(),'A#B&C');
  assert.match(await page.evaluate(()=>window.calls.at(-1)),/q=A%23B%26C/);
  await page.evaluate(()=>window.openPage('supplier',{agentFeed:false}));
  assert.equal(await host.count(),0);
  await page.evaluate(()=>window.openPage('settlements',{demo:true}));
  assert.equal(await host.count(),0);
  const financial=page.locator('#finance-evidence');
  const financeTable=financial.locator('tbody tr');
  await page.evaluate(()=>{window.calls=[];return window.openPage('settlements',{role:'finance',agentFeed:false});});
  assert.ok(await financial.isVisible());
  assert.equal(await page.locator('[data-source=jackyun]').count(),0);
  assert.match(await financial.innerText(),/尚无同步数据/);
  assert.doesNotMatch(await financial.innerText(),/¥0/);
  assert.ok(await page.evaluate(()=>window.calls.every(path=>path.includes('view=finance'))));
  await page.evaluate(()=>{window.mode='ready';window.finance=['supplier_balance','sales'];return window.openPage('settlements');});
  assert.ok(await financial.isVisible());
  assert.equal(await financeTable.count(),50);
  assert.equal(await financial.locator('[data-kind=supplier_balance]').getAttribute('aria-pressed'),'true');
  assert.equal(await financial.locator('img').count(),0);
  assert.match(await financeTable.first().innerText(),/123\.45/);
  assert.match(await financeTable.first().innerText(),/—/);
  await fits();await capture('evidence-balance');
  await financial.locator('[data-finance-offset="50"]').click();
  assert.match(await financeTable.first().innerText(),/单位50/);
  await financial.locator('[data-kind=sales]').click();
  assert.match(await financial.innerText(),/未推算收付方向/);
  assert.match(await financeTable.first().innerText(),/D-0/);
  assert.doesNotMatch(await financeTable.first().innerText(),/28\.00/);
  const fSearch=financial.locator('[type=search]');
  await fSearch.fill('slow');
  await fSearch.press('Enter');
  await fSearch.fill('无匹配');
  await fSearch.press('Enter');
  await page.evaluate(()=>window.finishSlow());
  assert.match(await financial.innerText(),/没有符合条件/);
  await page.evaluate(()=>{window.finance=['payable'];return window.openPage('supplier',{role:'admin',agentFeed:false});});
  assert.ok(await financial.isVisible());
  assert.equal(await financial.locator('[data-kind]').count(),2);
  assert.match(await financeTable.first().innerText(),/¥0\.00/);
  assert.match(await financeTable.first().innerText(),/28\.00/);
  assert.doesNotMatch(await financeTable.first().innerText(),/123\.45/);
  await fits();await capture('evidence-payable');
  for(const [mode,pattern] of [['stale',/更新延迟/],['error',/未能读取/]]){
    await page.evaluate(mode=>window.mode=mode,mode);
    await financial.locator('[data-finance-refresh]').click();
    assert.match(await financial.innerText(),pattern);
  }
  assert.equal(await financeTable.count(),0);
  for(const [code,pattern] of [['upstream',/接口异常/],['validation',/未通过校验/],['unavailable',/暂不可用/]]){
    await page.evaluate(code=>window.financeExtra={sync_error:code,attempted_at:'2026-12-15 03:00:00'},code);
    await financial.locator('[data-finance-refresh]').click();
    assert.match(await financial.innerText(),pattern);
    assert.match(await financial.innerText(),/03:00:00/);
    assert.doesNotMatch(await financial.innerText(),/¥|尚无同步数据/);
    assert.equal(await financeTable.count(),0);
  }
  for(const mode of ['ready','stale']){
    await page.evaluate(mode=>{window.mode=mode;window.financeExtra.bill_source='02,15';},mode);
    await financial.locator('[data-finance-refresh]').click();
    const text=await financial.innerText();
    assert.match(text,/上次同步成功于 2026-12-15 01:00:00/);
    assert.match(text,/本次同步失败.*03:00:00/);
    assert.match(text,/仅含来源代码 02,15/);
    assert.equal(await financeTable.count(),50);
  }
  await page.evaluate(()=>{window.noBills=true;window.mode='ready';window.financeExtra={bill_source:'02,15'};});
  await financial.locator('[data-finance-refresh]').click();
  assert.match(await financial.innerText(),/0 笔应付单.*来源代码 02,15.*欠款为零/);
  assert.doesNotMatch(await financial.innerText(),/¥|本次同步失败/);
  await page.evaluate(()=>window.financeExtra={bill_source:'<img src=x>'});
  await financial.locator('[data-finance-refresh]').click();
  assert.match(await financial.innerText(),/未能读取/);
  assert.equal(await financial.locator('img').count(),0);
  await host.locator('[data-source=jackyun]').click();
  assert.ok(await financial.isHidden());
  await page.evaluate(()=>window.openPage('settlements',{role:'finance',demo:true}));
  assert.equal(await financial.count(),0);
  assert.equal(await page.evaluate(()=>window.writes),0);
  assert.deepEqual(errors,[]);
  await page.close();
  console.log(width,'sales evidence PASS');
}
try {for(const width of [1440,390])await run(width);}
finally{await browser.close();}
