import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE||'playwright');
const baseURL=process.env.ERP_QA_URL||'http://127.0.0.1:18792';
assert.equal((await (await fetch(baseURL+'/api/session')).json()).local_demo,true);
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
try{
 for(const width of [1440,390]){
  const page=await browser.newPage({baseURL,viewport:{width,height:900}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(4500);
  await page.goto('/#ads');
  await page.locator('#demo-login').click();
  await page.locator('.hx-launch').click();
  await page.locator('.hx-example').first().click();
  const question=page.locator('.hx-chat textarea');
  await question.press('Enter');
  await page.locator('.hx-assistant').waitFor();
  assert.match(await page.locator('.hx-assistant').innerText(),/消耗/);
  const shot=async name=>{if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/'+name+width+'.png'});};
  await shot('ads');
  const select=page.locator('.hx-controls select');
  await select.selectOption('mock');
  assert.equal(await page.locator('.hx-user').count(),0);
  await question.fill('查询返点');await question.press('Enter');
  await page.locator('.hx-source').click();
  await page.waitForURL('**/#rebates?date=*');
  if(width<1280)await page.locator('.hx-launch').click();
  await select.selectOption('builtin');
  assert.match(await page.locator('.hx-assistant').innerText(),/消耗/);
  await page.goto('/#orders');
  await page.locator('.hx-switch [data-agent=distribution][aria-pressed=true]').waitFor();
  await question.fill('待认领订单');await question.press('Enter');
  await page.locator('.hx-assistant').waitFor();
  assert.match(await page.locator('.hx-assistant').innerText(),/待认领/);
  await shot('orders');
  assert.ok(await page.locator('.hx-panel').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await page.locator('.hx-close').click();
  assert.deepEqual(errors,[]);
  console.log(width,'PASS');
  await page.close();
 }
}finally{await browser.close()}
