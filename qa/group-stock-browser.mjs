// Run with Node and Playwright. All API responses are synthetic and no server is used.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE||'playwright');
const browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
const sources=['trade.js','table-columns.js','style.css','workspace.css'];
const assets=Object.fromEntries(await Promise.all(sources.map(async name=>[name,await readFile(new URL('../static/'+name,import.meta.url),'utf8')])));
async function run(width) {
  const page=await browser.newPage({viewport:{width,height:840},locale:'zh-CN',timezoneId:'Asia/Shanghai'});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(4500);
  await page.route('**/*',async route=>{
    const u=new URL(route.request().url());
    if(u.origin!=='https://offline.invalid')return route.abort();
    if(u.pathname==='/')return route.fulfill({contentType:'text/html',body:'<!DOCTYPE html><meta charset="utf-8"><link rel="stylesheet" href="style.css"><link rel="stylesheet" href="workspace.css"><div id="app"><main id="main"><div id="root" class="module-root"></div></main></div>'});
    const source=assets[u.pathname.slice(1)];
    return source?route.fulfill({contentType:u.pathname.endsWith('.css')?'text/css':'text/javascript',body:source}):route.abort();
  });
  await page.goto('https://offline.invalid/');
  await page.evaluate(async()=>{
    const {renderTrade}=await import('/trade.js');
    const stock={warehouseName:'一仓',warehouseId:'1',warehouseCode:'WA',ownerName:'品牌A',skuBarcode:'00123',skuId:'90071992547409931',
      goodsName:'<img src=x> 甲商品',goodsNo:'SKU-NO',skuName:'大号',quantityId:'51',currentQuantity:'20.50',useQuantity:8,unitName:'台'};
    const rows=[stock,{...stock,quantityId:'52',warehouseName:'二仓测试',warehouseCode:'WB',warehouseId:'2',useQuantity:-3},
      {...stock,quantityId:'53',skuBarcode:'123',skuId:'1234',useQuantity:0},
      {...stock,quantityId:'54',skuBarcode:'',skuId:'90071992547409934',goodsName:'无条码商品'}];
    const item={name:'甲商品',sku:'00123',warehouse:'一仓',owner:'品牌A',qty:1,orders:1,refunded_qty:0,sales:100};
    const group={code:'G1',name:'样例团',client:'样例客户',brand:'品牌A',orders:5,sales:500,status:'已结束',ar_node:1,ap_node:1,
      starts_at:'2025-02-01 00:00:00',ends_at:'2025-02-02 23:59:59',
      items:[item,{...item,warehouse:'WB'},{...item,sku:'123',owner:'其他'},{...item,sku:'SKU-NO'},{...item,warehouse:'三仓'}]};
    window.writes=[];
    window.catalog={kind:'inventory',end:'2024-03-10 12:00:00',rows};
    const api=async(path,opts)=>{
      if(opts?.method==='POST'){window.writes.push([path,opts.body]);return {};}
      if(path==='/api/trade/stock?include_jackyun=1')return {rows:[],jackyun:window.catalog};
      if(path==='/api/trade/groups')return {rows:[group]};
      if(path.startsWith('/api/trade/rules?'))return {rows:[]};
      throw Error('Unexpected request '+path);
    };
    window.go=async(canEditGroups,role='viewer')=>renderTrade('groups',{root:document.querySelector('#root'),role,canEditGroups,api,money:String,toast:()=>{},tabState:{month:'2025-02'}});
    await window.go(false);
  });
  const action=k=>page.locator('[data-action="'+k+'"]').first();
  const dlg=page.locator('dialog[open]');
  const close=()=>dlg.locator('button.close').click();
  const click=k=>action(k).click();
  const read=()=>page.evaluate(()=>window.writes);
  const field=n=>dlg.locator('[name="'+n+'"]');
  assert.equal(await action('add-group').count(),0);
  await page.locator('[data-day="2025-02-02"]').click();
  await click('check-group-stock');
  const q=dlg.locator('.tr-jky-q');
  const output=dlg.locator('.tr-jky-ref');
  await q.fill('00123');
  await q.press('Enter');
  assert.match(await dlg.innerText(),/2025-02-02/);
  assert.match(await dlg.innerText(),/超过 4 小时/);
  assert.equal(await dlg.locator('img').count(),0);
  await dlg.locator('.tr-jky-wh').selectOption('1');
  assert.equal(await dlg.locator('[data-jky-pick]').count(),1);
  await dlg.locator('[data-jky-pick]').click();
  await output.locator('input').fill('11');
  assert.match(await output.innerText(),/缺 3 台/);
  assert(await dlg.evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  await close();
  await click('group');
  assert.equal(await action('item').count(),0);
  assert.equal(await action('window').count(),0);
  const detail=dlg.locator('.tr-jky');
  await detail.locator('.tr-jky-head').waitFor();
  const text=await detail.innerText();
  for (const proof of ['货主不同','缺货','测试仓','可用为负','无匹配','20.50']) assert(text.includes(proof),proof);
  assert.equal(await detail.locator('.tr-jky-plan').count(),2);
  await detail.locator('.tr-jky-plan').first().fill('6');
  assert.match(await detail.innerText(),/预计余 2 台/);
  await close();
  await page.evaluate(()=>window.go(true));
  assert.equal(await action('add-group').count(),1);
  await click('group');
  await click('rules');
  assert.equal(await action('publish').count(),0);
  await close();
  await click('group');
  assert.equal(await action('window').count(),1);
  await click('item');
  await field('supply').fill('20');
  await field('cost').fill('10');
  await field('kind').selectOption('自有');
  await q.fill('无条码商品');
  await q.press('Enter');
  assert.deepEqual(await read(),[]);
  await dlg.locator('[data-jky-pick]').click();
  assert.equal(await field('sku').inputValue(),'90071992547409934');
  assert.equal(await field('warehouse').inputValue(),'一仓');
  assert.equal(await field('kind').inputValue(),'自有');
  assert.equal(await field('supply').inputValue(),'20');
  assert.match(await output.innerText(),/货主不同/);
  await field('warehouse').fill('其他仓库');
  assert.match(await output.innerText(),/无匹配/);
  await close();
  await click('add-group');
  await field('name').fill('新团');
  await field('client').fill('下游');
  await field('brand').fill('品牌A');
  await field('with_item').check();
  await field('supply').fill('12');
  await field('cost').fill('10');
  await q.fill('00123 一仓');
  await dlg.locator('[data-jky-pick]').click();
  await output.locator('.tr-jky-plan').fill('11');
  await output.locator('.tr-jky-plan').press('Enter');
  assert.deepEqual(await read(),[]);
  assert.equal(await field('sku').inputValue(),'00123');
  await dlg.locator('[type=submit]').click();
  await dlg.waitFor({state:'hidden'});
  const writes=await read();
  assert.equal(writes.length,1);
  assert.equal(writes[0][0],'/api/trade/groups');
  assert.deepEqual(writes[0][1].items,[{sku:'00123',name:'<img src=x> 甲商品 大号',warehouse:'一仓',kind:'代发',retail_cents:null,supply_cents:1200,cost_cents:1000}]);
  await page.evaluate(async()=>{
    window.catalog.rows.push({...window.catalog.rows[0],quantityId:'100',skuId:'1000',useQuantity:300});
    await window.go(false,'operations');
  });
  await click('group');
  assert.equal(await action('item').count(),1);
  assert.match(await detail.innerText(),/匹配不唯一/);
  await close();
  await page.evaluate(()=>{window.catalog.kind='changes';});
  await click('check-group-stock');
  assert.match(await detail.innerText(),/暂时无法核对/);
  assert.equal(await q.count(),0);
  assert.deepEqual(errors,[]);
  await page.close();
  console.log('Group inventory picker, plan, scope and payload passed at width',width);
}
try {for(const width of [1440,390]) await run(width);}
finally {await browser.close();}
