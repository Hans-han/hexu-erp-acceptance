// Run without credentials or network. Verify independent failure modes and viewer access.
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
const files=['distribution-overview.js','style.css','workspace.css'];
const assets=new Map(await Promise.all(files.map(async file=>['/'+file,await readFile(new URL('../static/'+file,import.meta.url),'utf8')])));
try{
  for(const width of [1440,390,320]){
    const page=await browser.newPage({viewport:{width,height:850}});
    await page.route('**/*',route=>{
      const url=new URL(route.request().url());
      if(url.origin!=='https://offline.invalid')return route.abort();
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/workspace.css"><div id="app"><main id="main"><div id="work-panel" class="module-root"></div></main></div>'});
      const body=assets.get(url.pathname);
      return body?route.fulfill({contentType:url.pathname.endsWith('.css')?'text/css':'text/javascript',body}):route.abort();
    });
    await page.goto('https://offline.invalid/');
    const results=await page.evaluate(async()=>{
      const {mountDistribution}=await import('/distribution-overview.js');
      const root=document.querySelector('#work-panel');
      const signal=new AbortController().signal;
      let calls=0,unavailable=false;
      const api=async route=>{
        calls++;
        if(route==='/api/integrations')return {live_sources:[
          {name:'仓库 <img>',channel:'stock',ok:true,state:'已同步',count:90,unit:'条库存记录',as_of:'2026-01-03 08:00:00',checked_at:'2026-01-03 09:00:00'},
          {name:'销售单',channel:'jackyun',ok:true,state:'更新延迟',count:12,unit:'行',as_of:'2026-01-01 08:00:00'},
        ]};
        if(unavailable || route!=='/api/trade/orders?source=jackyun&view=evidence')throw Error('bad feed');
        return {state:'ready',summary:{orders:11},completed:{orders:3,amount_cents:null,unknown_amounts:1},cancelled:{orders:1},excluded_orders:2,
          observed_at:'2026-01-03 07:00:00',start:'2026-01-02 07:00:00',end:'2026-01-03 06:59:59'};
      };
      const ui={root,api,signal,role:'viewer',demo:false,agentFeed:true,esc:v=>String(v).replaceAll('<','&lt;'),money:v=>'¥'+v/100};
      await mountDistribution('dashboard',{...ui,agentFeed:false});
      await mountDistribution('jobs',{...ui,demo:true});
      const before=calls;
      root.innerHTML='<div id="old">旧区</div>';
      await mountDistribution('dashboard',ui);
      const dashboard=root.innerText;
      const overflow=root.scrollWidth>root.clientWidth+1;
      unavailable=true;
      root.querySelector('button').click();
      await new Promise(resolve=>requestAnimationFrame(resolve));
      const failure=root.innerText;
      root.innerHTML='<div id="old">历史</div>';
      await mountDistribution('jobs',ui);
      return {before,dashboard,overflow,failure,rows:root.querySelectorAll('tbody tr').length,
        hidden:!!root.querySelector('details:not([open]) #old'),injection:!!root.querySelector('img'),links:[...root.querySelectorAll('a')].map(a=>a.hash)};
    });
    assert.equal(results.before,0);
    assert.match(results.dashboard,/11/);
    assert.match(results.dashboard,/未知/);
    assert.match(results.dashboard,/2 单未列入/);
    assert.equal(results.overflow,false);
    assert.match(results.failure,/订单读取失败/);
    assert.match(results.failure,/90/);
    assert.equal(results.rows,2);
    assert.equal(results.injection,false);
    assert.ok(results.hidden && results.links.includes('#center'));
    await page.close();
    console.log('distribution PASS',width);
  }
}finally{await browser.close();}
