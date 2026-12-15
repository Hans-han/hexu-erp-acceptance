// Synthetic sales window + real ERP trade renderer. No HTTP backend or provider access.
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const styles=['style.css','workspace.css','reconcile.css'];
const files=[...styles,'order-reader.js','trade.js','table-columns.js'];
const assets=new Map(await Promise.all(files.map(async f=>['/'+f,await readFile(new URL('../static/'+f,import.meta.url),'utf8')])));
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
async function run(width){
  const page=await browser.newPage({viewport:{width,height:880},hasTouch:width<600,locale:'zh-CN',timezoneId:'Asia/Shanghai'});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(4500);
  await page.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin!=='https://offline.invalid')return r.abort();
    if(u.pathname==='/')return r.fulfill({contentType:'text/html',body:'<!DOCTYPE html><meta charset="utf-8">'+
      styles.map(n=>'<link rel="stylesheet" href="/'+n+'">').join('')+
      '<div id="app" data-view="orders"><div class="shell-content"><main id="main"><div class="page-heading"><h1>订单明细</h1></div><div id="work-panel" class="module-root"></div></main></div></div>'});
    const source=assets.get(u.pathname);
    return source?r.fulfill({contentType:u.pathname.endsWith('.css')?'text/css':'text/javascript',body:source}):r.abort();
  });
  await page.goto('https://offline.invalid/#orders');
  await page.evaluate(async()=>{
    const {renderTrade}=await import('/trade.js');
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
      if((opts.method||'GET')!=='GET'||u.pathname!=='/api/trade/orders'){
        window.writes++;
        throw Error('Unexpected operation');
      }
      const p=u.searchParams;
      if(!p.has('source'))return {rows:[],next_offset:null};
      if(p.get('source')!=='jackyun')throw Error('Unknown source');
      window.calls.push(path);
      const offset=Number(p.get('offset')), q=p.get('q');
      if(q==='slow')await new Promise(resolve=>window.finishSlow=resolve);
      if(window.mode==='exception')throw Error('SENSITIVE INTERNAL MESSAGE');
      const total=q==='无匹配'?0:q?1:51;
      const rows=Array.from({length:Math.min(total-offset,50)},(_,i)=>({
        order_no:q||'S-'+(offset+i+1),goods_name:i===0?'白色 <img src=x> 风扇':'桌面风扇',sku:'S100',
        ordered_at:'2026-12-10 18:00:00',status:i===0?'9090':'6999',qty:2,amount_cents:i===0?1234:null,
      }));
      return {source:'jackyun',state:window.mode,start:'2026-12-11 00:00:00',end:'2026-12-14 23:59:59',
        observed_at:'2026-12-15 00:30:00',excluded_orders:2,total,offset,limit:50,next_offset:offset+50<total?offset+50:null,rows};
    };
    let ac;
    window.openPage=async({role='viewer',agentFeed=true,demo=false,filter=''}={})=>{
      ac?.abort();
      ac=new AbortController();
      const ui={root,role,agentFeed,demo,api,esc,money,signal:ac.signal,params:new URLSearchParams(filter),tabState:{},toast:()=>{}};
      await renderTrade('orders',ui);
      await mountOrderReader(ui);
    };
    await window.openPage();
  });
  const reader=page.locator('[data-order-reader]'), ledger=page.locator('#work-panel'), sales=reader.locator('#sales-window');
  const status=sales.locator('[role=status]'), search=sales.locator('input[type=search]');
  const next=sales.locator('[data-read="50"]');
  const table=sales.locator('tbody tr');
  const issueCount=()=>page.evaluate(()=>window.calls.length);
  const capture=async()=>{if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/orders-'+width+'.png',fullPage:true})};
  assert.ok(await sales.isVisible());
  assert.ok(await ledger.isHidden());
  assert.equal(await table.count(),50);
  assert.match(await status.innerText(),/2026-12-11 00:00:00 至 2026-12-14 23:59:59/);
  assert.match(await status.innerText(),/2026-12-15 00:30:00/);
  assert.match(await status.innerText(),/2 单/);
  assert.match(await table.first().innerText(),/已完成/);
  assert.match(await table.first().innerText(),/12.34/);
  assert.match(await table.nth(1).innerText(),/状态码 6999/);
  assert.match(await table.nth(1).innerText(),/未知/);
  assert.doesNotMatch(await sales.textContent(),/实付|实收/);
  assert.equal(await sales.locator('img, [data-action]').count(),0);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if(width<600)assert.equal(await table.first().locator('td').last().evaluate(el=>getComputedStyle(el,'::before').content),'"终端销售金额"');
  await capture();
  await next.click();
  assert.equal(await table.count(),1);
  assert.match(await table.first().innerText(),/S-51/);
  await sales.getByText('上一页',{exact:true}).click();
  assert.equal(await table.count(),50);
  await search.fill('A#B&C');
  await search.press('Enter');
  assert.equal(await table.count(),1);
  assert.match(await table.first().innerText(),/A#B&C/);
  assert.match(await page.evaluate(()=>window.calls.at(-1)),/q=A%23B%26C&offset=0/);
  await search.fill('slow');
  await search.press('Enter');
  await search.fill('无匹配');
  await search.press('Enter');
  await page.evaluate(()=>window.finishSlow());
  assert.match(await sales.innerText(),/无匹配/);
  await sales.locator('[data-read=clear]').click();
  assert.equal(await table.count(),50);
  await reader.locator('[data-source=erp]').click();
  assert.ok(await sales.isHidden());
  assert.ok(await ledger.isVisible());
  assert.equal(await ledger.locator('[data-action=add-order]').count(),0);
  await ledger.locator('[data-search]').fill('ERP-only');
  await page.waitForFunction(()=>document.activeElement?.dataset.search!==undefined &&
    document.activeElement.value==='ERP-only');
  await reader.locator('[data-source=jackyun]').click();
  assert.equal(await table.count(),50);
  for(const [mode,match] of [['stale',/数据已过期/],['unavailable',/尚未接入/],['error',/读取失败/],['exception',/读取失败/]]){
    await page.evaluate(mode=>window.mode=mode,mode);
    await sales.locator('[data-read=refresh]').click();
    assert.match(await status.innerText(),match);
    assert.doesNotMatch(await sales.innerText(),/SENSITIVE/);
    assert.equal(await table.count(),mode==='stale'?50:0);
  }
  await page.evaluate(async()=>{window.mode='ready';await window.openPage({role:'admin',agentFeed:false,filter:'group=abc'});});
  assert.ok(await ledger.isVisible());
  assert.ok(await ledger.locator('[data-action=add-order]').isVisible());
  await reader.locator('[data-source=jackyun]').click();
  assert.ok(await ledger.isHidden());
  assert.ok(await sales.isVisible());
  assert.equal(await reader.locator('[data-action]').count(),0);
  const before=await issueCount();
  for(const args of [{role:'admin',demo:true},{role:'operations',agentFeed:false},{role:'viewer',agentFeed:false}]){
    await page.evaluate(args=>window.openPage(args),args);
    assert.equal(await reader.count(),0);
    assert.ok(await ledger.isVisible());
  }
  assert.equal(await issueCount(),before);
  assert.equal(await page.evaluate(()=>window.writes),0);
  assert.deepEqual(errors,[]);
  await page.close();
  console.log(width+'px: read-only sales, source switch, ledger roles, paging, search races, empty/stale/error and responsive labels passed');
}
try{for(const width of [1440,390])await run(width)}finally{await browser.close()}
