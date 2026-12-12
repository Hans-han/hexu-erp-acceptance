// Playwright harness with synthetic data. All browser requests are intercepted locally.
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
const require=createRequire(import.meta.url);
const {chromium}=require(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
try {
  const page=await browser.newPage();
  page.setDefaultTimeout(5000);
  await page.route('**/*',async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset="UTF-8"><main></main>'});
    if(!['/workflow.js','/table-columns.js'].includes(path))return route.abort();
    return route.fulfill({contentType:'text/javascript',body:await readFile(new URL('../static'+path,import.meta.url))});
  });
  await page.goto('http://127.0.0.1/');
  await page.evaluate(async()=>{
    const {renderWorkflow}=await import('/workflow.js');
    const esc=value=>String(value).replaceAll('&','&amp;').replaceAll('<','&lt;');
    const api=async path=>{
      if(path==='/api/integrations')return {sources:[],notifications:{state:'未启用',recent:[]}};
      if(path==='/api/staff')return {rows:[]};
      const {searchParams:p}=new URL(path,location.origin);
      const isNext=p.get('before')==='3';
      const id=isNext?2:3;
      const next_before=isNext?null:3;
      if(p.get('export')==='csv')return {csv:'id,query\n'+id+','+p.get('q')+'\n',count:1,next_before};
      return {rows:[{id,created_at:'2026-01-03T17:02:03Z',name:p.get('user')||'老账号',result:p.get('result')||'ok',
        object:'<img src=x>',details:'详情',action:p.get('q')||'收款',request_id:'req'+id}],next_before};
    };
    await renderWorkflow('connections',{api,esc,root:document.querySelector('main'),role:'admin'});
  });
  const table=page.locator('#audit-results');
  assert.match(await table.innerText(),/老账号/);
  assert.equal(await table.locator('img').count(),0);
  assert.match(await table.innerText(),/0?1:02:03/);
  await page.fill('#audit-filter input[name=user]','新账号');
  await page.fill('#audit-filter input[name=q]','A&B');
  await page.selectOption('#audit-filter select[name=result]','rejected');
  await page.locator('#audit-filter button.primary').click();
  assert.match(await table.innerText(),/新账号.*A&B.*已拒绝/);
  await page.click('#audit-more');
  assert.match(await table.innerText(),/req2/);
  await page.click('#audit-prev');
  assert.match(await table.innerText(),/req3/);
  const [download]=await Promise.all([page.waitForEvent('download'),page.click('#audit-export')]);
  assert.equal(await readFile(await download.path(),'utf8'),'\uFEFFid,query\r\n3,A&B\n2,A&B\n');
  await page.locator('#audit-filter button[type=reset]').click();
  assert.match(await table.innerText(),/老账号/);
  console.log('PASS 操作日志筛选、转义、北京时间、翻页、CSV 下载及重置');
}finally{
  await browser.close();
}
