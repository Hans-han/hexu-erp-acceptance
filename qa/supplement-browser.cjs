// Offline browser regression. Exercise the deployed UI modules and Python calculator
// on the same temporary, synthetic material file as test_profit_supplement.py.
const assert = require('node:assert/strict');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const root = path.resolve(__dirname, '..');
const run = [
  'import json, sys, agent_read',
  'from test_profit_supplement import fixture',
  'with fixture() as (db, feed):',
  '    print(json.dumps(agent_read.profit(feed, json.load(sys.stdin), contract_db=db)))',
].join('\n');
const scope = {client:'甲', product:'巨量千川', account_id:'111', ref_start:'2026-01-01',
  ref_end:'2026-01-01', start:'2026-01-02', end:'2026-01-02'};
const origin = 'https://offline.invalid';
const styles = ['style.css', 'workspace.css', 'mobile.css', 'profit.css'];
const assets = [...styles, 'profit.js', 'auto-profit.js', 'rebate-contracts.js', 'rebate-source.js'];

async function check(browser, width) {
  const mobile = width < 600;
  const page = await browser.newPage({locale:'zh-CN', timezoneId:'Asia/Shanghai', serviceWorkers:'block',
    isMobile:mobile, hasTouch:mobile, viewport:{width, height:mobile ? 844 : 900}});
  page.setDefaultTimeout(6000);
  const errors = [], results = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/') {
      return route.fulfill({contentType:'text/html', body:'<!doctype html><meta charset="utf-8">' +
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        styles.map(x => '<link rel="stylesheet" href="/'+x+'">').join('') + '<div id="root"></div>'});
    }
    const asset = url.pathname.slice(1);
    if (!assets.includes(asset)) return route.abort();
    return route.fulfill({path:path.join(root, 'static', asset)});
  });
  await page.exposeFunction('calc', body => {
    const result = JSON.parse(execFileSync('python3', ['-B', '-c', run], {
      cwd:root, env:{PATH:process.env.PATH, PYTHONUTF8:'1'}, input:JSON.stringify(body), encoding:'utf8',
    }));
    results.push({body, result});
    return result;
  });
  await page.goto(origin);
  await page.evaluate(async base => {
    const {mountProfit} = await import('/profit.js');
    mountProfit(document.querySelector('#root'), {
      demo:false, agentFeed:true, manageContracts:false, role:'viewer', signal:new AbortController().signal,
      tabState:{autoScope:base}, params:new URLSearchParams(), money:v => (v/100).toFixed(2), esc:String,
      api:async (url, options) => {
        if (url === '/api/ads/profit-preview' && options.method === 'POST') return window.calc(options.body);
        if (options?.method && options.method !== 'GET') throw Error('意外写入请求 ' + url);
        return {rows:[]};
      },
    }, [base], base.end);
  }, scope);
  await page.locator('.ap-hero').waitFor();
  assert.equal(results[0].result.total,883333);
  await page.locator('[name=trial_pct]').fill('1');
  await page.locator('[data-rebate-options] [type=submit]').click();
  await page.locator('.ap-hero').waitFor();
  assert.equal(results[1].result.profit,-216667);
  await page.locator('[data-clear-rate]').click();
  await page.locator('.ap-hero').waitFor();
  assert.equal(results[2].result.customer,null);
  results.length=0;
  await page.locator('[name=basis]').selectOption('legacy');
  await page.getByRole('button', {name:'补充资料试算'}).click();
  const form = page.locator('[data-host="manual"] form');
  assert.equal(await form.locator('[name=material_mode]').inputValue(), 'auto_official');
  for (const field of ['first_bps','quality_bps']) {
    const input = form.locator('[name='+field+']');
    assert.ok(await input.isDisabled());
    assert.equal(await input.inputValue(), '');
  }
  assert.equal(await form.locator('[name=unit]').inputValue(), 'bps');
  await form.locator('#jp-charge').fill('1');
  await form.getByRole('button', {name:'计算利润'}).click();
  const output = page.locator('[data-host="manual"] [data-output]');
  await output.getByText('-2164.22', {exact:true}).waitFor();
  assert.equal(results.length, 2);
  assert.deepEqual(results[1].body, {...scope, algorithm:'auto_2026', supplement_customer_bps:100});
  assert.deepEqual(results.map(({result:r}) => [r.material, r.profit]), [[245, null], [245, -216422]]);
  assert.deepEqual(results[1].result.material_summary, results[0].result.material_summary);
  const material = output.locator('.jp-line').filter({hasText:'素材返点'});
  assert.match(await material.innerText(), /优质 49\.00.*首发 49\.00/);
  assert.equal(await material.locator('b').innerText(), '2.45');
  assert.match(await output.innerText(), /仅试算不保存/);
  assert.ok(await page.locator('[data-save]').isHidden());
  assert.deepEqual(errors, []);
  if (process.env.ERP_SHOTS) await page.screenshot({
    path:path.join(process.env.ERP_SHOTS, 'supplement-'+width+'.png'), fullPage:true});
  console.log('PASS', width, '仅补充 1%，素材返点 2.45 元，试算利润 -2164.22 元，未保存。');
  await page.close();
}

(async () => {
  const browser = await chromium.launch(process.env.ERP_QA_CHROME ?
    {executablePath:process.env.ERP_QA_CHROME} : {});
  try {
    for (const width of [1440, 390]) await check(browser, width);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
