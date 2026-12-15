// Offline browser acceptance for the live-feed account list and board, using synthetic data only.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const styles=['style.css','workspace.css','board.css','reconcile.css'];
const assets=new Map(await Promise.all([...styles,'agent-overview.js','reconcile-search.js'].map(async name=>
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
  await page.goto('https://offline.invalid/#ads?date=2026-12-14');
  await page.evaluate(async ([companyA,companyB])=>{
    const {renderAgent}=await import('/agent-overview.js');
    const root=document.querySelector('#work-panel'), tabs={};
    const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const yuan=new Intl.NumberFormat('zh-CN',{style:'currency',currency:'CNY'});
    const money=cents=>yuan.format(cents/100);
    const base={advertiser_id:'91100000000003128',advertiser_name:'甲店 <img src=x>',company_id:companyA,
      customer:'同名公司',cost_cents:11102,bid_cents:10900,month_cost_cents:14002,reported_days:3};
    const feeds={
      '2026-12-14':[base,{...base,advertiser_id:'91100000000002128',advertiser_name:'乙店',cost_cents:200,bid_cents:100,month_cost_cents:320},
        {...base,advertiser_id:'91100000000004128',advertiser_name:'丙店',company_id:companyB,cost_cents:39,bid_cents:30,month_cost_cents:92,mismatch:true},
        {...base,advertiser_id:'91100000000005128',advertiser_name:'外贸店',company_id:'55555',customer:'杭州样例 <img src=x> 电子商务股份有限公司',cost_cents:0,bid_cents:0,month_cost_cents:0}],
      '2026-12-15':[{...base,cost_cents:1234,bid_cents:815,month_cost_cents:15236}],
    };
    window.requests=[];
    const api=async path=>{
      const u=new URL(path,location.href);
      if(u.pathname!=='/api/reconcile')throw Error('unexpected API '+path);
      window.requests.push(path);
      const day=u.searchParams.get('day')||'2026-12-15';
      return {day,source:'qianchuan_agent',latest_day:'2026-12-15',rows:(feeds[day]||[]).map(row=>({...row,day}))};
    };
    let ac;
    window.render=async page=>{
      ac?.abort();
      ac=new AbortController();
      document.querySelector('#app').dataset.view=page;
      document.querySelector('h1').textContent=page==='ads'?'消耗与余额':'作业看板';
      await renderAgent({root,api,esc,money,params:new URLSearchParams(location.hash.split('?')[1]),tabState:tabs[page]??={},signal:ac.signal},page);
    };
    await window.render('ads');
  },[companyA,companyB]);
  const $=s=>page.locator(s);
  const clients=$('[data-summary] button[data-act=clients]'), q=$('[data-act=q]'), day=$('[data-act=day]');
  const count=()=>clients.locator('strong').textContent();
  const groupA=$('tr:has(> td button[data-toggle="'+companyA+'"])'), detailsA=groupA.locator('button');
  const amount=async row=>(await row.locator('.num').allTextContents()).map(v=>v.replace(/[¥￥]/g,''));
  const capture=async view=>{if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/overview-'+view+'-'+width+'.png',fullPage:true})};
  const readable=()=>page.evaluate(()=>['#app','.panel','.page-heading h1','.panel h2','.panel small','tbody td.num','[data-summary]>:nth-child(2) strong','[data-act=q]'].map(s=>{
    const css=getComputedStyle(document.querySelector(s));
    return [css.backgroundColor,css.color];
  }));
  const fits=()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
    [...document.querySelectorAll('.rc-overview,.table-wrap,[data-summary]')].every(el=>el.scrollWidth<=el.clientWidth+1));
  const light=await readable();
  assert.equal(await day.inputValue(),'2026-12-14');
  assert.equal(await count(),'3');
  assert.equal(await $('tbody tr').count(),4);
  if(width<600)assert.equal(await $('td[data-label="客户"]').first().evaluate(el=>getComputedStyle(el,'::before').content),'"客户"');
  assert.equal(await fits(),true);
  await clients.locator('strong').click();
  assert.equal(await clients.getAttribute('aria-expanded'),'true');
  assert.equal(await $('tbody tr').count(),3);
  assert.equal(await $('button[data-toggle="'+companyB+'"]').count(),1);
  assert.deepEqual(await amount(groupA),['2','113.02','110.00','143.22']);
  assert.match(await $('.rc-client-heading').textContent(),/2026-12-14 · 3 家客户 · 4 个账户/);
  await detailsA.click();
  assert.equal(await detailsA.getAttribute('aria-expanded'),'true');
  assert.equal(await $('.rc-sub').count(),2);
  assert.equal(await $('.rc-sub a').first().getAttribute('href'),'#reconcile?day=2026-12-14&account=91100000000003128');
  assert.equal(await $('img').count(),0);
  assert.equal(await fits(),true);
  await capture('customers');
  await detailsA.click();
  assert.equal(await $('.rc-sub').count(),0);
  await q.fill('同名');
  assert.equal(await count(),'2');
  await q.fill(companyA);
  assert.equal(await count(),'1');
  assert.deepEqual(await amount(groupA),['2','113.02','110.00','143.22']);
  await q.fill('账户 ID：９１１００００００００００３１２８');
  assert.deepEqual(await amount(groupA),['1','111.02','109.00','140.02']);
  assert.match(await $('.rc-client-heading').textContent(),/仅汇总匹配的账户/);
  await q.fill('无结果');
  assert.equal(await count(),'0');
  assert.ok(await $('.rc-hint').isVisible());
  await $('[data-act=clear]').click();
  assert.equal(await count(),'3');
  assert.equal(await q.inputValue(),'');
  assert.deepEqual(await page.evaluate(()=>window.requests),['/api/reconcile?day=2026-12-14']);
  await q.fill('甲店');
  await day.fill('2026-12-15');
  await detailsA.click();
  assert.deepEqual(await amount(groupA),['1','12.34','8.15','152.36']);
  assert.equal(await $('.rc-sub a').first().getAttribute('href'),'#reconcile?day=2026-12-15&account=91100000000003128');
  await $('.rc-client-heading button').click();
  assert.equal(await clients.getAttribute('aria-expanded'),'false');
  assert.equal(await q.inputValue(),'甲店');
  assert.equal(await day.inputValue(),'2026-12-15');
  assert.equal(await $('tbody tr').count(),1);
  await clients.press('Enter');
  assert.equal(await clients.getAttribute('aria-expanded'),'true');
  await day.fill('2026-11-01');
  assert.equal(await count(),'—');
  assert.match(await $('.rc-hint').innerText(),/当天没有已同步记录/);
  await clients.click();
  await $('[data-act=latest]').click();
  assert.equal(await day.inputValue(),'2026-12-15');
  await page.evaluate(async()=>{location.hash='#board?date=2026-12-14';await window.render('board')});
  assert.deepEqual(await readable(),light);
  assert.equal(await fits(),true);
  assert.equal(await $('tbody tr').count(),3);
  await detailsA.click();
  assert.equal(await $('.rc-sub').count(),2);
  await capture('board');
  const orderBg=await page.evaluate(()=>{
    document.querySelector('#work-panel').innerHTML='<section class="order-board"></section>';
    return getComputedStyle(document.querySelector('#app')).backgroundColor;
  });
  assert.equal(orderBg,'rgb(11, 20, 36)');
  assert.deepEqual(errors,[]);
  console.log(width+'px: customer grouping, drill-down, search, dates, navigation, responsive labels and both board themes passed');
  await page.close();
}
try {for(const width of [1440,390])await run(width)}finally{await browser.close()}
