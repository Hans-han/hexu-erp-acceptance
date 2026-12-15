// Fully offline. Includes the real advances renderer and synthetic agent-feed responses.
import {createRequire} from 'node:module';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const styles=['style.css','workspace.css','reconcile.css'];
const assets=new Map(await Promise.all([...styles,'ad-evidence.js','ads.js','table-columns.js','reconcile-search.js']
  .map(async name=>['/'+name,await readFile(new URL('../static/'+name,import.meta.url),'utf8')])));
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
async function run(width){
  const page=await browser.newPage({viewport:{width,height:930},hasTouch:width<600,locale:'zh-CN',timezoneId:'Asia/Shanghai'});
  page.setDefaultTimeout(4000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.origin!=='https://offline.invalid')return route.abort();
    if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!DOCTYPE html><meta charset="utf-8">'+
      styles.map(s=>'<link rel="stylesheet" href="/'+s+'">').join('')+
      '<div id="app"><div class="shell-content"><main id="main"><div id="work-panel" class="module-root"></div></main></div></div>'});
    const src=assets.get(url.pathname);
    return src?route.fulfill({contentType:url.pathname.endsWith('.css')?'text/css':'text/javascript',body:src}):route.abort();
  });
  await page.goto('https://offline.invalid/');
  await page.evaluate(async()=>{
    const {mountAdEvidence}=await import('/ad-evidence.js'),{renderAds}=await import('/ads.js');
    const root=document.querySelector('#work-panel');
    const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const money=v=>'¥'+(v/100).toFixed(2);
    const row={advertiser_id:'90100000000000318',advertiser_name:'甲 <img src=x>',company_id:'70000000000000108',customer:'客户一',
      cost_cents:359,bid_cents:550,month_cost_cents:1200,reported_days:3,mismatch:false};
    const rows=[row,{...row,advertiser_id:'200',advertiser_name:'乙',cost_cents:1,bid_cents:1,month_cost_cents:301},
      {...row,advertiser_id:'300',advertiser_name:'丙',company_id:'70000000000000109',reported_days:1,mismatch:true},
      {...row,advertiser_id:'400',advertiser_name:'丁',customer:'客户二',company_id:'600',bid_cents:0,cost_cents:0,month_cost_cents:0}];
    window.calls=[];
    const api=async(path,opts={})=>{
      calls.push([opts.method||'GET',path]);
      const u=new URL(path,location.href);
      if(u.pathname==='/api/ads/advances')return {rows:[],date:u.searchParams.get('date')};
      if(u.pathname==='/api/ads/accounts')return [];
      if(u.pathname!=='/api/reconcile')throw Error('unexpected request');
      const day=u.searchParams.get('day')||'2026-12-03';
      const list=day==='2026-12-03' ? rows : day==='2026-12-02'?[row,row]:[];
      return {day,latest_day:'2026-12-03',source:'qianchuan_agent',rows:list.map(r=>({...r,day}))};
    };
    let controller;
    window.show=async (name,params='',overrides={})=>{
      controller?.abort();controller=new AbortController();
      root.innerHTML=name==='cashdesk'?'<div id="ledger">客户预存流水</div>':'';
      document.querySelector('#app').dataset.view=name;
      const ui={root,api,esc,money,today:'2026-12-04',role:'viewer',demo:false,agentFeed:true,
        params:new URLSearchParams(params),tabState:{},signal:controller.signal,...overrides};
      if(name==='advances')await renderAds(name,ui);
      else await mountAdEvidence(name,ui);
    };
    await show('credit');
  });
  const $=s=>page.locator(s), rows=$('[data-ad-evidence] tbody tr');
  const fits=()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&
    [...document.querySelectorAll('.rc-overview,.rc-overview .table-wrap')].every(el=>el.scrollWidth<=el.clientWidth+1));
  const shot=async p=>{if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/ad-evidence-'+p+width+'.png',fullPage:true})};
  assert.equal(await rows.count(),3);
  assert.match(await rows.first().innerText(),/¥15\.01/);
  assert.match(await rows.first().innerText(),/¥5\.00/);
  assert.match(await rows.nth(1).innerText(),/—/);
  await $('[data-company]').first().click();
  assert.equal(await rows.count(),5);
  assert.equal(await $('img').count(),0);
  assert.equal(await $('a[href*="account=90100000000000318"]').first().getAttribute('href'),'#reconcile?day=2026-12-03&account=90100000000000318');
  assert.equal(await fits(),true);
  await shot('credit');
  await $('[data-report-search]').fill('３１８');
  assert.equal(await rows.count(),2);
  assert.match(await rows.first().innerText(),/¥12\.00/);
  await $('[data-clear]').click();
  await $('[data-scope]').selectOption('mismatch');
  assert.equal(await rows.count(),1);
  assert.equal(await page.evaluate(()=>calls.length),1);
  await $('[data-report-day]').fill('2026-12-02');
  await $('[role=alert]').waitFor();
  assert.equal(await rows.count(),0);
  await $('[data-report-day]').fill('2026-11-01');
  await $('.rc-hint').filter({hasText:'暂无千川日报'}).waitFor();
  await $('[data-latest]').click();
  await rows.first().waitFor();
  await page.evaluate(()=>show('ad-check'));
  assert.equal(await rows.count(),4);
  assert.match(await rows.first().innerText(),/归属待核对/);
  assert.equal(await rows.first().locator('a[href^="#rebates"]').count(),0);
  assert.match(await rows.first().innerText(),/¥5\.50/);
  await shot('check');
  await page.evaluate(()=>show('cashdesk','account=318'));
  assert.equal(await rows.count(),1);
  assert.equal(await $('#ledger').innerText(),'客户预存流水');
  await page.evaluate(()=>show('advances','client=客户一&date=2026-12-04'));
  assert.match(await $('#work-panel').innerText(),/未查到垫款流水/);
  assert.equal(await $('[data-filter] [name=date]').inputValue(),'2026-12-04');
  assert.equal(await $('[data-report-day]').inputValue(),'2026-12-03');
  assert.equal(await rows.count(),2);
  assert.equal(await $('[data-ad-action]').count(),0);
  assert.equal(await fits(),true);
  await shot('advances');
  await page.evaluate(async()=>{
    const count=calls.length;
    for(const override of [{demo:true},{agentFeed:false},{role:'customer'}]){
      await show('credit','',override);
      if(calls.length!==count)throw Error('Unexpected API read');
    }
  });
  assert.deepEqual(await page.evaluate(()=>calls.filter(([m,p])=>m!=='GET'||p.startsWith('/api/credit')||p.startsWith('/api/ad-check'))),[]);
  assert.deepEqual(errors,[]);
  await page.close();
  console.log(width+'px credit, deposits, platform values, advances, scopes, dates, IDs and layout passed');
}
try{for(const width of [1440,390])await run(width)}finally{await browser.close()}
