// No network, no real clipboard operations. Verify the QR screenshot and access
// link against the intended route, even when the open page has sensitive filters.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const {chromium} = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const styles = ['style.css','workspace.css','mobile.css'];
const files = [...styles, 'mobile-access.js'];
const appleScan = [
  'import Foundation',
  'import CoreImage',
  'let data = FileHandle.standardInput.readDataToEndOfFile()',
  'let image = CIImage(data: data)!',
  'let scanner = CIDetector(ofType: CIDetectorTypeQRCode, context: nil)!',
  'for case let feature as CIQRCodeFeature in scanner.features(in: image) { print(feature.messageString ?? "") }',
].join('\n');

async function decode(page, png) {
  if (process.platform === 'darwin') {
    return execFileSync('swift', ['-e', appleScan], {input:png, encoding:'utf8'}).trim();
  }
  return page.evaluate(async encoded => {
    const img = new Image();
    img.src = 'data:image/png;base64,' + encoded;
    await img.decode();
    const reader = new BarcodeDetector({formats:['qr_code']});
    return (await reader.detect(img)).map(item => item.rawValue).join('\n');
  }, png.toString('base64'));
}

async function check(browser, origin, width, feishuSSO, agentFeed, expectQR) {
  const mobile = width < 600;
  const context = await browser.newContext({offline:true, serviceWorkers:'block', isMobile:mobile,
    hasTouch:mobile, viewport:{width, height:mobile ? 844 : 900}});
  const expected = origin + '/#board';
  const errors = [];
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) {
      errors.push('Unexpected external request');
      return route.abort();
    }
    if (url.pathname === '/') {
      return route.fulfill({contentType:'text/html', body:'<!doctype html><meta charset="utf-8">' +
        '<meta name="viewport" content="width=device-width, initial-scale=1">' +
        styles.map(x => '<link rel="stylesheet" href="/'+x+'">').join('') +
        '<main id="main"><div id="work-panel" class="module-root"></div></main>'});
    }
    const file = url.pathname.slice(1);
    if (!files.includes(file)) return route.abort();
    return route.fulfill({path:path.join(__dirname, '..', 'static', file)});
  });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  page.on('pageerror', e => errors.push(e.message));
  await page.goto(origin + '/?token=synthetic#mobile?account=synthetic');
  await page.evaluate(async ({feishuSSO, agentFeed}) => {
    Object.defineProperty(navigator, 'clipboard', {value:{writeText:async text => {
      if (window.denyCopy) throw new Error('blocked');
      window.copied = text;
    }}});
    const {renderAccess} = await import('/mobile-access.js');
    renderAccess({root:document.querySelector('#work-panel'), feishuSSO, agentFeed});
  }, {feishuSSO, agentFeed});
  assert.equal(await page.getByLabel('看板地址').inputValue(), expected);
  assert.equal(await page.getByRole('link').evaluate(a => a.href), expected);
  const body = await page.locator('body').innerText();
  assert.match(body, agentFeed ? /千川消耗看板/ : /作业看板/);
  assert.match(body, /微信/);
  assert.match(body, feishuSSO ? /使用飞书登录/ : /未启用飞书登录/);
  assert.doesNotMatch(body, feishuSSO ? /未启用飞书登录/ : /使用飞书登录/);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  const qr = page.getByRole('img', {name:agentFeed ? '千川消耗看板二维码' : '作业看板二维码'});
  if (expectQR) {
    assert.equal(await decode(page, await qr.screenshot()), expected);
  } else {
    assert.equal(await page.locator('svg, img, canvas').count(), 0);
  }
  if (process.env.ERP_SHOTS) await page.screenshot({
    path:path.join(process.env.ERP_SHOTS, 'access-'+width+'.png'), fullPage:true});
  const copy = page.getByRole('button', {name:'复制地址'});
  await copy.click();
  assert.equal(await page.evaluate(() => window.copied), expected);
  assert.match(await page.getByRole('status').innerText(), /已复制/);
  await page.evaluate(() => { window.denyCopy = true; });
  await copy.click();
  assert.match(await page.getByRole('status').innerText(), /手动复制/);
  assert.equal(await page.getByLabel('看板地址').evaluate(el =>
    el.value.slice(el.selectionStart, el.selectionEnd)), expected);
  await page.getByRole('link').click();
  assert.equal(page.url(), expected);
  assert.deepEqual(errors, []);
  console.log('PASS', width, expected.length, expectQR ? 'QR decoded' : 'no QR', 'Feishu SSO', !!feishuSSO);
  await context.close();
}

(async () => {
  const browser = await chromium.launch(process.env.ERP_QA_CHROME ?
    {executablePath:process.env.ERP_QA_CHROME} : {});
  try {
    await check(browser, 'https://erp.example.test', 1440, false, true, true);
    await check(browser, 'https://team.example.invalid:8443', 390, true, true, true);
    await check(browser, 'https://192.0.2.101', 360, false, false, true);
    // Byte capacity for v3-L is 53, including scheme and /#board.
    await check(browser, 'https://'+'a'.repeat(30)+'.invalid', 320, undefined, false, true);
    await check(browser, 'https://'+'b'.repeat(31)+'.invalid', 375, false, true, false);
    await check(browser, 'http://offline.invalid', 414, false, false, false);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
