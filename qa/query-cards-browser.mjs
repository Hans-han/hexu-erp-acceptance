// Offline end-to-end check. No ERP URL, platform credentials, or model required.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const password = randomBytes(24).toString('hex');
const account = '9900000000000000501';
const setup = String.raw`
import json, os, tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import server, jackyun_report
from test_inventory_catalog import seed, item

class Quiet(server.RequestHandler):
    def log_message(self, *args): pass

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    report, stock = root/'ads.json', root/'stock.json'
    os.environ.update(ERP_DB=str(root/'qa.db'), ERP_AGENT_FILE=str(report),
                      ERP_AGENT_READER='qa-reader', ERP_JKY_INVENTORY_FILE=str(stock))
    days = {}
    for day, cost in [(1, 308), (3, 0), (4, 480), (5, 260), (6, 125), (7, 230)]:
        days[f'2026-01-{day:02d}'] = [
            dict(advertiser_id='${account}', company_id='51', advertiser_name='春季专户',
                 customer='甲测试', cost_cents=cost, bid_cents=cost//2, mismatch=False),
            dict(advertiser_id='902', company_id='52', advertiser_name='夏季专户',
                 customer='乙测试', cost_cents=9000, bid_cents=500, mismatch=False)]
    report.write_text(json.dumps(dict(version=1, days=days)), encoding='utf-8')
    snapshot = seed(10)
    snapshot['rows'] = [item(i, i-1, goodsNo='QA-SKU-042', goodsName='样品收纳盒',
                             skuName=f'规格{i}', warehouseName=f'样品仓{i}',
                             warehouseCode=f'WH{i}', unitName='件', currentQuantity='12.5')
                        for i in range(10)]
    jackyun_report.publish(stock, snapshot)
    original = report.read_bytes(), stock.read_bytes()
    server.initialize()
    with closing(server.connect()) as db, db:
        db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                   ('qa-reader', server.hash_password(os.environ['ERP_ADMIN_PASSWORD'])))
    with patch('llm_provider.complete', side_effect=AssertionError('model call')) as llm, \
         patch('jackyun_report.read_page', side_effect=AssertionError('upstream call')) as upstream:
        with server.make_server('127.0.0.1', 0, server.application, handler_class=Quiet) as app:
            print(app.server_port, flush=True)
            try: app.serve_forever()
            except KeyboardInterrupt: pass
        llm.assert_not_called()
        upstream.assert_not_called()
    assert original == (report.read_bytes(), stock.read_bytes())
`;

async function check(browser, baseURL, width) {
  const page = await browser.newPage({
    baseURL, viewport: { width, height: 900 }, locale: 'zh-CN', timezoneId: 'Asia/Shanghai',
    serviceWorkers: 'block',
  });
  page.setDefaultTimeout(7000);
  const errors = [], posts = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('response', r => {
    if (r.status() >= 400) errors.push(r.status() + ' ' + new URL(r.url()).pathname);
  });
  await page.route('**/*', route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== baseURL) {
      errors.push('external request');
      return route.abort();
    }
    if (req.method() === 'POST' && url.pathname === '/api/assistant') {
      posts.push(req.postDataJSON());
      if (req.headers().authorization) errors.push('unexpected authorization header');
    }
    return route.continue();
  });

  const card = page.locator('.hx-log .hx-qc');
  const dialog = page.locator('dialog.hx-qc-dlg[open]');
  const field = (scope, name) => scope.locator('.hx-qc-fields [name="' + name + '"]');
  const ask = async text => {
    const input = page.locator('.hx-compose textarea');
    await input.fill(text);
    await input.press('Enter');
    await card.locator('tbody tr').first().waitFor();
  };
  const shot = async label => {
    if (process.env.ERP_SHOTS) {
      await page.screenshot({ path: process.env.ERP_SHOTS + '/query-' + label + '-' + width + '.png' });
    }
  };
  const fits = async root => {
    assert.ok(await root.evaluate(el => {
      const box = el.getBoundingClientRect();
      return box.left >= -1 && box.right <= innerWidth + 1 && el.scrollWidth <= el.clientWidth + 1;
    }), 'unexpected horizontal overflow at width ' + width);
  };
  async function refresh(scope, button) {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url() === baseURL + '/api/assistant' && r.request().method() === 'POST'),
      button.click(),
    ]);
    assert.equal(response.status(), 200);
    const result = await response.json();
    assert.equal(result.model, 'builtin');
    await scope.locator('.hx-qc-main[aria-busy=false]').waitFor();
    assert.equal(await scope.locator('tbody tr').count(), result.detail.card.rows.length);
    return result.detail.card;
  }

  await page.goto('/#ads');
  await page.locator('#login-form [name=username]').fill('qa-reader');
  await page.locator('#login-form [name=password]').fill(password);
  await page.locator('#login-form [type=submit]').click();
  await page.locator('.hx-launch').click();
  await page.locator('.hx-switch [data-agent=ads]').click();
  assert.equal(await page.locator('.hx-controls select').inputValue(), 'builtin');
  assert.ok(await page.locator('.hx-byok-toggle').isHidden());
  await ask('2026-01-07 广告消耗');
  assert.equal(await card.locator('tbody tr').count(), 2);
  assert.match(await card.innerText(), /千川/);
  await field(card, 'start').fill('2026-01-01');
  await field(card, 'date').fill('2026-01-04');
  await field(card, 'q').fill(account);
  const filtered = await refresh(card, card.locator('.hx-qc-btn'));
  assert.deepEqual(filtered.chart.points.map(p => p[1]), [308, null, 0, 480]);
  assert.equal(filtered.total, 1);
  assert.match(await card.locator('tbody').innerText(), /7\.88/);
  assert.ok((await card.locator('tbody').innerText()).includes(account));
  assert.doesNotMatch(await card.innerText(), /乙测试/);
  assert.match(await page.locator('.hx-source').getAttribute('href'), /date=2026-01-04/);
  await fits(page.locator('.hx-panel'));
  await fits(card);
  await shot('ads');
  await card.locator('.hx-qc-head .hx-qc-expand').click();
  await dialog.waitFor();
  await fits(dialog);
  const points = dialog.locator('.hx-qc-hit'), readout = dialog.locator('.hx-qc-readout');
  await points.first().click();
  assert.match(await readout.innerText(), /01-01.*3\.08/);
  await points.first().press('ArrowRight');
  assert.match(await readout.innerText(), /01-02.*(未知|缺报|未报)/);
  await points.nth(1).press('ArrowRight');
  assert.match(await readout.innerText(), /01-03.*0\.00/);
  await field(dialog, 'date').fill('2026-01-07');
  const week = await refresh(dialog, dialog.getByRole('button', { name: /近\s*7\s*天/ }));
  assert.equal(week.chart.points.length, 7);
  assert.equal(week.query.args.q, account);
  assert.equal(await points.count(), 7);
  await shot('expanded');
  await dialog.locator('.hx-qc-dlg-top button').click();
  await dialog.waitFor({ state: 'detached' });
  assert.equal(await field(card, 'date').inputValue(), '2026-01-07');
  assert.equal(await card.locator('.hx-qc-hit').count(), 7);

  await page.locator('.hx-switch [data-agent=distribution]').click();
  await ask('库存 QA-SKU-042还有多少');
  assert.match(await card.innerText(), /吉客云/);
  assert.equal(await card.locator('input[type=date]').count(), 0);
  assert.equal(await card.locator('tbody tr').count(), 8);
  assert.match(await card.locator('tbody').innerText(), /12\.5/);
  await card.locator('.hx-qc-head .hx-qc-expand').click();
  await dialog.waitFor();
  const last = await refresh(dialog, dialog.getByRole('button', { name: '下一页' }));
  assert.equal(last.query.offset, 8);
  assert.equal(last.rows.length, 2);
  assert.match(await dialog.locator('tbody').innerText(), /规格9/);
  await fits(dialog);
  await shot('stock');
  await field(dialog, 'warehouse').fill('WH2');
  const warehouse = await refresh(dialog, dialog.locator('.hx-qc-btn'));
  assert.equal(warehouse.query.offset, 0);
  assert.equal(warehouse.total, 1);
  assert.match(await dialog.locator('tbody').innerText(), /规格2/);
  await field(dialog, 'warehouse').fill('');
  await field(dialog, 'sku').fill('NO-MATCH');
  assert.equal((await refresh(dialog, dialog.locator('.hx-qc-btn'))).total, 0);
  await dialog.locator('.hx-qc-tbl-wrap .hx-qc-empty').waitFor();
  await field(dialog, 'sku').fill('00000003');
  const single = await refresh(dialog, dialog.locator('.hx-qc-btn'));
  assert.equal(single.total, 1);
  assert.match(await dialog.locator('tbody').innerText(), /规格3/);
  await page.keyboard.press('Escape');
  await dialog.waitFor({ state: 'detached' });
  assert.equal(await field(card, 'sku').inputValue(), '00000003');
  await fits(card);
  await page.locator('.hx-switch [data-agent=ads]').click();
  await card.locator('tbody tr').first().waitFor();
  assert.equal(await field(card, 'q').inputValue(), account);
  assert.equal(await card.locator('.hx-qc-hit').count(), 7);
  assert.equal(posts.filter(p => p.messages).length, 2);
  assert.equal(posts.filter(p => p.query).length, 6);
  for (const payload of posts) {
    assert.deepEqual(Object.keys(payload).sort(),
      payload.query ? ['agent', 'query'] : ['agent', 'messages', 'model']);
    if (payload.query) assert.deepEqual(Object.keys(payload.query).sort(), ['args', 'offset', 'tool']);
    else assert.equal(payload.model, 'builtin');
    assert.doesNotMatch(JSON.stringify(payload), /api[_-]?key|confirm_self_pay|model_id/i);
  }
  assert.deepEqual(errors, []);
  await page.close();
  console.log(width, 'offline query cards PASS');
}

const service = spawn('python3', ['-B', '-c', setup], {
  cwd: fileURLToPath(new URL('../', import.meta.url)),
  env: {
    PATH: process.env.PATH, PYTHONUTF8: '1', ERP_ADMIN_USER: 'qa-owner', ERP_ADMIN_PASSWORD: password,
    ERP_DEMO: '0', ERP_SECURE_COOKIE: '0', ERP_ASSISTANT_BYOK: '0',
  },
  stdio: ['ignore', 'pipe', 'inherit'],
});
let browser;
try {
  const lines = createInterface({ input: service.stdout });
  const { value: port } = await lines[Symbol.asyncIterator]().next();
  assert.match(port, /^[0-9]+$/);
  browser = await chromium.launch(process.env.ERP_QA_CHROME ? { executablePath: process.env.ERP_QA_CHROME } : {});
  for (const width of [1440, 390]) await check(browser, 'http://127.0.0.1:' + port, width);
} finally {
  if (browser) await browser.close();
  if (service.exitCode === null) {
    const done = once(service, 'exit');
    service.kill('SIGINT');
    await done;
  }
  assert.equal(service.exitCode, 0, 'offline fixture failed');
}
