// Run against a separately launched demo instance. Package resolution can point
// to an isolated Playwright install to keep the ERP runtime dependency-free.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const baseURL = new URL(process.env.ERP_QA_URL || 'http://127.0.0.1:8765').origin;
const initial = await fetch(baseURL + '/api/session').then(r => r.json());
assert.equal(initial.demo, true, '本脚本需运行演示环境');

const browser = await chromium.launch(process.env.ERP_QA_CHROME ? {executablePath:process.env.ERP_QA_CHROME} : {});
try {
  const ctx = await browser.newContext({baseURL, viewport:{width:1440,height:1000}});
  const page = await ctx.newPage();
  const faults = [];
  page.on('pageerror', e => faults.push(e.message));
  page.on('response', r => {
    if (r.url().startsWith(baseURL + '/api/') && r.status() >= 400) {
      faults.push(r.status() + ' ' + new URL(r.url()).pathname);
    }
  });

  await page.goto('/');
  await page.locator('#demo-login').click();
  await page.locator('#trend-chart svg').waitFor();
  await page.locator('[data-series="spend"]').click();
  assert.equal(await page.locator('[data-series="spend"]').getAttribute('aria-pressed'), 'true');
  const routes = await page.locator('nav [data-route]').evaluateAll(links =>
    links.map(a => a.dataset.route));
  for (const key of ['fulfillment','cashdesk','connections','board','center','mobile','agency','reconcile','ad-check','credit','statements']) assert.ok(routes.includes(key));
  assert.ok(routes.includes('staff'), '管理员缺少账号入口');
  assert.equal(routes.length, 23);
  assert.equal(new Set(routes).size, routes.length);
  const mobileLink=page.locator('#sidebar nav [data-route="mobile"]');
  assert.equal(await mobileLink.innerText(),'移动速览');
  assert.equal(await mobileLink.evaluate(a=>a.closest('.nav-section').querySelector('.nav-caption').innerText),'运营工具');
  assert.equal(routes.at(-1),'mobile');

  console.log('PASS dashboard');
  for (const key of routes.filter(key => key !== 'dashboard')) {
    await page.locator('nav [data-route="' + key + '"]').click();
    await page.locator('nav [data-route="' + key + '"][aria-current="page"]').waitFor();
    await page.locator('#work-panel[aria-busy="false"]').waitFor();
    if(key==='rebates'){
      assert.equal(await page.locator('.ap-year').innerText(),'2026 年算法');
      const auto=page.locator('.jp-profit [data-host="auto"]');
      await auto.locator('.ap-hero-main strong').waitFor();
      assert.match(await auto.locator('.ap-hero-main strong').innerText(),/¥/);
      assert.equal(await auto.locator('.ap-line').count(),4);
      await page.getByRole('button',{name:'手动试算',exact:true}).click();
      await page.locator('.jp-profit form [name="quality_bps"]').waitFor();
      await page.getByRole('button',{name:'自动核算',exact:true}).click();
      assert.ok(await auto.isVisible());
    }
    if(key==='mobile'){
      await page.locator('.mx-quick').waitFor();
      for(const [id,question,answer] of [['ads','查询昨天的广告消耗','广告日报'],['distribution','分销经营汇总','净销售']]){
        await page.locator('.mx-ask[data-agent="'+id+'"]').click();
        const input=page.getByRole('textbox',{name:'提问'});
        await input.waitFor();
        assert.equal(await input.inputValue(),question);
        await input.press('Enter');
        await page.locator('.hx-log').getByText(answer,{exact:false}).first().waitFor();
        await page.locator('.hx-close').click();
      }
    }
    if(key==='board'){
      await page.locator('.ob-shipped header strong').waitFor();
      await page.getByRole('button',{name:'大屏模式'}).click();
      assert.equal(await page.locator('#sidebar').isVisible(),false);
      await page.keyboard.press('Escape');
      assert.equal(await page.locator('#sidebar').isVisible(),true);
    }
    const text = (await page.locator('#work-panel').innerText()).trim();
    assert.ok(text.length > 10, key + ' 页面没有业务内容');
    assert.equal(await page.locator('.module-root .error-state, .module-root .error-box, .module-root .error-panel').count(), 0, key);
    console.log('PASS '+key);
  }

  await page.getByRole('tab',{name:'订单明细',exact:true}).click();
  const search=page.getByRole('searchbox',{name:'搜索订单号、SKU、团号或客户'});
  await search.fill('DX-41004');
  await page.getByRole('tab',{name:'库存管理',exact:true}).click();
  await page.getByRole('tabpanel',{name:'库存管理'}).getByText('库存明细',{exact:true}).waitFor();
  await page.getByRole('tab',{name:'订单明细',exact:true}).click();
  await search.waitFor();
  assert.equal(await search.inputValue(),'DX-41004');
  await page.getByRole('row').filter({hasText:'DX-41004'}).waitFor();

  await page.locator('nav [data-route="supplier"]').click();
  await page.locator('[data-results] [data-bill]').first().waitFor();
  const example = page.getByRole('button', {name:'YS-DEMO-002',exact:true});
  await example.click();
  const sourceDialog = page.locator('dialog[open]').last();
  await sourceDialog.locator('[data-order]').first().click();
  const orderDialog = page.locator('dialog[open]').filter({hasText:'本地付款流水'});
  await orderDialog.waitFor();
  assert.match(await orderDialog.innerText(), /AP-DX-11001/);
  assert.match(await orderDialog.innerText(), /401\.56/);
  // Escape returns through the source bill before leaving this module.
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await page.locator('nav [data-route="groups"]').click();
  await page.locator('[data-action="client-performance"]').click();
  await page.locator('dialog[open] [data-action="client-items"]').first().click();
  await page.locator('dialog[open]').filter({hasText:'跨团 SKU 汇总'}).last().waitFor();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');

  await page.setViewportSize({width:390,height:844});
  await page.locator('.mobile-menu').click();
  await page.locator('nav [data-route="dashboard"]').click();
  await page.locator('#trend-chart svg').waitFor();
  assert.ok(await page.locator('.mobile-menu').isVisible(), '窄屏导航不可用');
  await page.setViewportSize({width:1440,height:1000});
  await page.locator('#logout').click();
  await page.locator('#demo-login').waitFor();
  assert.deepEqual(faults, []);
  console.log('演示登录、'+routes.length+' 个页面、趋势切换、手机导航及退出均通过。');
} finally {
  await browser.close();
}
