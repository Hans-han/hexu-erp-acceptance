// Offline, synthetic sales snapshot only. Exercise both insertion points.
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const styles=['style.css','workspace.css','reconcile.css'];
const files=[...styles,'planning-evidence.js','order-reader.js'];
const assets=new Map(await Promise.all(files.map(async f=>['/'+f,await readFile(new URL('../static/'+f,import.meta.url),'utf8')])));
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
async function run(width) {
  const page=await browser.newPage({viewport:{width,height:900},locale:'zh-CN'});
  const errors=[];
  page.on('pageerror',err=>errors.push(err.message));
  page.setDefaultTimeout(4500);
  await page.route('**/*',r=>{
    const u=new URL(r.request().url());
    if(u.origin!=='https://offline.invalid')return r.abort();
    if(u.pathname==='/')return r.fulfill({contentType:'text/html',body:'<!DOCTYPE html><meta charset="utf-8">'+
      styles.map(n=>'<link rel="stylesheet" href="/'+n+'">').join('')+
      '<div id="app"><main id="main"><div id="work-panel" class="module-root">ERP 台账</div></main></div>'});
    const source=assets.get(u.pathname);
    return source?r.fulfill({contentType:u.pathname.endsWith('.css')?'text/css':'text/javascript',body:source}):r.abort();
  });
  await page.goto('https://offline.invalid/');
  await page.evaluate(async()=>{
    const {mountPlanning}=await import('/planning-evidence.js');
    window.calls=[];
    window.mode='ready';
    window.bad=0;
    let controller;
    const esc=v=>{const e=document.createElement('div');e.textContent=v;return e.innerHTML.replaceAll('"','&quot;');};
    const api=async(path,opts)=>{
      const u=new URL(path,location.href);
      const {source,view,group,scope,q,offset,detail}=Object.fromEntries(u.searchParams);
      if(u.pathname!=='/api/trade/orders'||opts.method||source!=='jackyun'||view!=='evidence'||group!=='product'||
         !['other','completed'].includes(scope))window.bad++;
      window.calls.push(path);
      if(q==='slow')await new Promise(resolve=>window.release=resolve);
      if(window.mode==='exception')throw Error('private diagnostic');
      const total=q==='none'?0:q||detail?1:51;
      const rows=Array.from({length:Math.min(total-Number(offset),50)},(_,i)=>detail?
        {order_no:'S#11',ordered_at:'2026-12-14 10:10:10',qty:4,status:scope==='completed'?'9090':'6000'}:
        {id:'b'.repeat(64),sku:i?'':'001&A#B',goods_name:i?'有机米':'<img src=x> 白米 '+('A'.repeat(80)),orders:2,qty:4});
      return {source,state:window.mode,start:'2026-12-14 10:00:01',end:'2026-12-15 10:00:00',observed_at:'2026-12-15 10:00:30',
        excluded_orders:2,summary:{orders:2,qty:4},rows,total,offset:Number(offset),limit:50,next_offset:Number(offset)+50<total?50:null};
    };
    window.openPanel=async(page='groups',enabled=true)=>{
      controller?.abort();
      controller=new AbortController();
      await mountPlanning(page,{root:document.querySelector('#work-panel'),esc,api,agentFeed:enabled,role:'viewer',signal:controller.signal});
    };
    await window.openPanel();
  });
  const panel=page.locator('[data-planning]');
  const rows=panel.locator('tbody tr');
  const search=panel.locator('input');
  const fits=()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth);
  assert.equal(await page.locator('#work-panel + [data-planning]').count(),1);
  assert.equal(await rows.count(),50);
  assert.equal(await panel.locator('img').count(),0);
  assert.match(await panel.innerText(),/51 组商品 · 2 单 · 4 件/);
  assert.equal(await rows.first().getByText('查订单').getAttribute('href'),'#orders?q=001%26A%23B');
  assert.equal(await rows.first().getByText('核库存').getAttribute('href'),'#products?q=001%26A%23B');
  assert.equal(await rows.nth(1).getByText('查订单').getAttribute('href'),'#orders?q='+encodeURIComponent('有机米'));
  assert.ok(await fits());
  if(width<600)assert.equal(await rows.first().locator('td').nth(1).evaluate(el=>getComputedStyle(el,'::before').content),'"订单数"');
  if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/planning-'+width+'.png'});
  await panel.getByText('下一页').click();
  assert.equal(await rows.count(),1);
  await rows.first().getByText('查状态').click();
  assert.match(await rows.first().innerText(),/发货在途/);
  assert.equal(await rows.first().locator('a').getAttribute('href'),'#orders?q=S%2311');
  assert.ok(await fits());
  await panel.getByText('返回商品').click();
  assert.match(await panel.innerText(),/第 2 \/ 2 页/);
  await panel.locator('select').selectOption('completed');
  await rows.first().getByText('查状态').click();
  assert.match(await rows.first().innerText(),/已完成/);
  await search.fill('slow');
  await search.press('Enter');
  await search.fill('none');
  await search.press('Enter');
  await page.evaluate(()=>window.release());
  assert.match(await panel.innerText(),/没有匹配/);
  await panel.getByText('重置').click();
  assert.equal(await rows.count(),50);
  await page.evaluate(()=>window.openPanel('fulfillment'));
  assert.equal(await page.locator('[data-planning] + #work-panel').count(),1);
  await page.evaluate(()=>document.querySelector('#work-panel').replaceChildren());
  assert.match(await panel.innerText(),/归团核对/);
  for (const [mode,hint] of [['stale',/历史核对/],['unavailable',/暂未接入/],['error',/读取失败/],['exception',/读取失败/]]) {
    await page.evaluate(v=>window.mode=v,mode);
    await panel.locator('[data-refresh]').click();
    assert.match(await panel.innerText(),hint);
    assert.doesNotMatch(await panel.innerText(),/private diagnostic/);
    assert.equal(await rows.count(),mode==='stale'?50:0);
  }
  const before=await page.evaluate(()=>window.calls.length);
  await page.evaluate(()=>window.openPanel('groups',false));
  assert.equal(await panel.count(),0);
  assert.equal(await page.evaluate(()=>window.calls.length),before);
  assert.equal(await page.evaluate(()=>window.bad),0);
  assert.deepEqual(errors,[]);
  await page.close();
  console.log(width+'px: planning and claim evidence passed');
}
try {for(const width of [1440,390,320])await run(width);} finally {await browser.close();}
