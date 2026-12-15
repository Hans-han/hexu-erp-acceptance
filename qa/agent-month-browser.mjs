// Offline browser acceptance for the live-feed monthly owner history, using synthetic data only.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const styles=['style.css','workspace.css','board.css','reconcile.css'];
const assets=new Map(await Promise.all([...styles,'agent-overview.js','agent-month.js','reconcile-search.js'].map(async name=>
  ['/'+name,await readFile(new URL('../static/'+name,import.meta.url),'utf8')])));
const browser=await chromium.launch(process.env.ERP_QA_CHROME ? {executablePath:process.env.ERP_QA_CHROME} : {});
const companyA='90071992547409931', companyB='90071992547409932';
async function run(width) {
  const page=await browser.newPage({viewport:{width,height:880},hasTouch:width<600,locale:'zh-CN',timezoneId:'Asia/Shanghai'});
  page.setDefaultTimeout(3000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',async route=>{
    const u=new URL(route.request().url());
    if(u.origin!=='https://offline.invalid')return route.abort();
    if(u.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!DOCTYPE html><meta charset="utf-8">'+
      styles.map(s=>'<link rel="stylesheet" href="/'+s+'">').join('')+
      '<div id="app"><div class="shell-content"><main id="main"><div class="page-heading"><div><h1>消耗与余额</h1></div></div><div id="work-panel" class="module-root"></div></main></div></div>'});
    const source=assets.get(u.pathname);
    return source?route.fulfill({contentType:u.pathname.endsWith('.css')?'text/css':'text/javascript',body:source}):route.abort();
  });
  await page.goto('https://offline.invalid/#statements?date=2026-12-14');
  await page.evaluate(async ([companyA,companyB])=>{
    const {renderAgent}=await import('/agent-overview.js');
    const root=document.querySelector('#work-panel');
    const esc=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
    const base={advertiser_id:'9900000000000000001',advertiser_name:'甲 <img src=x>',company_id:companyA,customer:'客户甲',
      entries:[{day:'2026-12-01',cost_cents:100,bid_cents:310}],cost_cents:100,bid_cents:310,unreported:['2026-12-02'],other_days:1};
    window.calls=[];
    const api=async path=>{
      window.calls.push(path);
      const day=new URL(path,location.href).searchParams.get('day')||'2026-12-03';
      if(day==='2026-11-30')await new Promise(resolve=>window.release=resolve);
      return {source:'qianchuan_agent',view:'month',latest_day:'2026-12-03',day,missing_days:['2026-12-02'],rows:[
        base,{...base,company_id:companyB,customer:'客户乙',entries:[{day:'2026-12-03',cost_cents:200,bid_cents:310}],cost_cents:200}]};
    };
    await renderAgent({root,api,esc,money:n=>(n/100).toFixed(2),agentFeed:true,signal:new AbortController().signal},'statements');
  },[companyA,companyB]);
  const body=page.locator('[data-agent-month]'), q=body.locator('input[type=search]');
  assert.deepEqual(await page.evaluate(()=>window.calls),['/api/reconcile?view=month']);
  assert.deepEqual(await body.locator('[data-summary] strong').allInnerTexts(),['3.00','6.20','1','2']);
  assert.match(await body.innerText(),/整日无日报 2 日/);
  for(const [company,day] of [[companyA,'01'],[companyB,'03']]){
    await body.locator('[data-toggle="'+company+'"]').click();
    await body.locator('[data-toggle="'+company+'-9900000000000000001"]').click();
    assert.ok(await body.locator('a[href="#reconcile?day=2026-12-'+day+'&account=9900000000000000001"]').count()===2);
  }
  assert.equal(await body.locator('img').count(),0);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await q.fill('客户甲');
  assert.deepEqual(await body.locator('[data-summary] strong').allInnerTexts(),['1.00','3.10','1','1']);
  await body.locator('[data-act=clear]').click();
  await body.locator('[data-act=day]').fill('2026-11-30');
  await body.locator('[data-act=latest]').click();
  await page.evaluate(()=>window.release());
  assert.equal(await body.locator('[data-act=day]').inputValue(),'2026-12-03');
  assert.deepEqual(errors,[]);
  await page.close();
  console.log(width+'px: historical company split, missing dates, daily links, query and stale response passed');
}
try { for(const width of [1440,390,320])await run(width); } finally {await browser.close();}
