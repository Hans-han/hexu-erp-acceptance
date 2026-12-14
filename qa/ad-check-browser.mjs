// Launch a fresh non-demo database with synthetic data to test #ad-check UI.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { randomBytes } from 'node:crypto';
import { createInterface } from 'node:readline';
import { readFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const password = randomBytes(28).toString('hex');

const setup = String.raw`
import tempfile, os
from contextlib import closing
import server, ads, qianchuan_import

class Quiet(server.RequestHandler):
    def log_message(self, *args): pass

with tempfile.TemporaryDirectory() as directory:
    os.environ['ERP_DB'] = directory + '/ad_check_sample.sqlite3'
    server.initialize()
    with closing(server.connect()) as db, db:
        ads.account(db, dict(client='核对甲', account_id='001234567890123456', start_date='2026-01-30', wallet_id='W-AC'))
        ads.account(db, dict(client='核对甲', account_id='1002', start_date='2026-01-30', wallet_id='W-AC'))
        db.execute("INSERT INTO ad_spend VALUES('001234567890123456','2026-01-31',10000,8000)")
        db.execute("INSERT INTO ad_spend VALUES('1002','2026-01-30',3000,2500)")
        db.execute("INSERT INTO ad_spend VALUES('1002','2026-01-31',5000,4000)")
        qianchuan_import.apply_daily(db, [dict(advertiser_id='1002', day='2026-01-31', cost_cents=5100)])
    with server.make_server('127.0.0.1', 0, server.application, handler_class=Quiet) as httpd:
        print(httpd.server_port, flush=True)
        try: httpd.serve_forever()
        except KeyboardInterrupt: pass
`;

const service = spawn('python3', ['-B', '-c', setup], {
  cwd: fileURLToPath(new URL('../', import.meta.url)),
  env: {
    PATH: process.env.PATH,
    ERP_ADMIN_PASSWORD: password,
    ERP_ADMIN_USER: 'ac-admin',
    ERP_DEMO: '0',
    ERP_SECURE_COOKIE: '0',
  },
  stdio: ['ignore', 'pipe', 'inherit'],
});

let browser;
try {
  const lines = createInterface({ input: service.stdout });
  const { value: port } = await lines[Symbol.asyncIterator]().next();
  assert.match(port, /^[0-9]+$/);
  const baseURL = 'http://127.0.0.1:' + port;
  browser = await chromium.launch(process.env.ERP_QA_CHROME ? { executablePath: process.env.ERP_QA_CHROME } : {});
  const errors = [];

  const page = await browser.newPage({ baseURL, viewport: { width: 1390, height: 920 } });
  page.setDefaultTimeout(7000);
  page.on('pageerror', err => errors.push(err.message));
  page.on('response', r => {
    if (r.status() >= 400) errors.push(r.status() + ' ' + r.url());
  });

  await page.goto('/#ad-check');
  await page.locator('[name=username]').fill('ac-admin');
  await page.locator('[name=password]').fill(password);
  await page.locator('#login-form button[type=submit]').click();

  await page.locator('.ac-page').waitFor();
  assert.match(await page.locator('.ac-page h2').innerText(), /平台文件核对/);
  await page.locator('[data-client]').selectOption('核对甲');
  await page.locator('[data-start]').fill('2026-01-30');
  await page.locator('[data-end]').fill('2026-01-31');

  const csvBody = '\uFEFF日期,账户ID,消耗(元)\n2026-01-31,001234567890123456,120.50\n2026-01-31,1002,45.00\n2026-01-30,001234567890123456,80.00';
  await page.locator('[data-file]').setInputFiles({
    name: 'qianchuan_check.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(csvBody, 'utf-8'),
  });
  await page.locator('[data-run-check]').click();
  await page.locator('[data-result-panel]:not([hidden])').waitFor();

  const summaryText = await page.locator('[data-summary]').innerText();
  assert.match(summaryText, /\+¥15\.50/);
  const tableText = await page.locator('[data-tbody]').innerText();
  assert.match(tableText, /001234567890123456/);
  assert.match(tableText, /待复核/);
  assert.match(tableText, /缺ERP/);
  assert.match(tableText, /缺平台/);

  await page.locator('[data-filter-status]').selectOption('diff');
  assert.equal(await page.locator('[data-tbody] tr').count(), 2);
  await page.locator('[data-filter-status]').selectOption('anomaly');
  assert.equal(await page.locator('[data-tbody] tr').count(), 4);

  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.locator('[data-export-anomaly]').click(),
  ]);
  assert.match(download.suggestedFilename(), /千川异常明细_核对甲_2026-01-30_2026-01-31\.csv/);
  const downloadedPath = await download.path();
  const exported = await readFile(downloadedPath, 'utf-8');
  assert.match(exported, /'001234567890123456/);
  assert.match(exported, /,-5\.00,/);
  assert.doesNotMatch(exported, /'-5\.00/);

  await page.locator('.ac-readiness summary').click();
  for (const field of ['enterprise_verified', 'app_approved', 'read_scope', 'account_authorized']) {
    await page.locator(`[data-ready-field="${field}"]`).selectOption('1');
  }
  await page.locator('[data-ready-code]').fill('40104');
  await page.locator('[data-ready-submit]').click();
  await page.locator('[data-ready-result] .ac-readiness-result').waitFor();
  const readyText = await page.locator('[data-ready-result]').innerText();
  assert.match(readyText, /40104/);
  assert.match(readyText, /访问凭证有效/);
  assert.doesNotMatch(readyText, /token_valid/);

  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  assert.deepEqual(errors, []);
  console.log('PASS ad-check UI upload, anomaly filter, export, readiness, and mobile layout');
} finally {
  if (browser) await browser.close();
  if (service.exitCode === null) {
    const done = once(service, 'exit');
    service.kill('SIGINT');
    await done;
  }
}
