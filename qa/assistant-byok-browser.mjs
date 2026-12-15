// Launch a fresh non-demo database with BYOK enabled and a fake HTTPSConnection interceptor.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { randomBytes } from 'node:crypto';
import { createInterface } from 'node:readline';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const password = randomBytes(28).toString('hex');
const fakeKey = 'byok-browser-fake-key-2026';

const setup = String.raw`
import io, json, os, tempfile
from contextlib import closing
from unittest.mock import patch
import ads, server

class Quiet(server.RequestHandler):
    def log_message(self, *args): pass

class FakeResp(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status

def fake_https(host, timeout=25):
    class Conn:
        def request(self, method, path, body=None, headers=None):
            text = body.decode('utf-8') if body else ''
            assert 'ERP_RECEIPT_SECRET' not in text
            assert headers.get('Authorization', '').startswith('Bearer ')
        def getresponse(self):
            return FakeResp(
                b'{"choices":[{"message":{"content":"{\\"tool\\":\\"get_ad_report\\",\\"args\\":{\\"date\\":\\"2026-12-12\\",\\"balance_date\\":\\"2026-12-12\\"}}"}}]}'
            )
        def close(self): pass
    return Conn()

with tempfile.TemporaryDirectory() as directory:
    os.environ['ERP_DB'] = directory + '/byok_qa.sqlite3'
    server.initialize()
    with closing(server.connect()) as db, db:
        ads.account(db, dict(client='测试客户', account_id='AD-QA-1', start_date='2026-12-01', wallet_id='W-QA'))
        db.execute("INSERT INTO ad_spend VALUES('AD-QA-1','2026-12-12',12300,10000)")
    with patch('llm_provider.http.client.HTTPSConnection', side_effect=fake_https):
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
    ERP_ADMIN_USER: 'byok-admin',
    ERP_DEMO: '0',
    ERP_SECURE_COOKIE: '0',
    ERP_ASSISTANT_BYOK: '1',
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

  for (const width of [1440, 390]) {
    const page = await browser.newPage({ baseURL, viewport: { width, height: 900 } });
    page.setDefaultTimeout(7000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('response', r => {
      if (r.status() >= 400) errors.push(r.status() + ' ' + r.url());
    });

    await page.goto('/#connections');
    await page.locator('[name=username]').fill('byok-admin');
    await page.locator('[name=password]').fill(password);
    await page.locator('#login-form button[type=submit]').click();
    await page.locator('.hx-launch').waitFor();

    await page.locator('[data-personal-key="openai"]').click();
    await page.locator('.hx-byok-key').waitFor();
    assert.equal(await page.locator('.hx-byok-provider').inputValue(),'openai');
    assert.equal(await page.locator('.hx-byok-model').inputValue(),'gpt-5-mini');
    await page.locator('.hx-byok-cancel').click();
    await page.locator('.hx-switch [data-agent=ads]').click();

    // Open BYOK panel, type key, verify send is disabled while open, then toggle closed and verify key input is cleared
    await page.locator('.hx-byok-toggle').click();
    await page.locator('.hx-byok-key').fill(fakeKey);
    await page.locator('.hx-chat textarea').fill('测试草稿');
    assert.equal(await page.locator('.hx-chat button[type=submit]').isDisabled(), true);
    await page.locator('.hx-byok-toggle').click();
    assert.equal(await page.locator('.hx-byok-key').inputValue(), '');

    // Enable BYOK properly
    await page.locator('.hx-byok-toggle').click();
    await page.locator('.hx-byok-provider').selectOption('deepseek');
    assert.equal(await page.locator('.hx-byok-model').inputValue(), 'deepseek-flash');
    await page.locator('.hx-byok-key').fill(fakeKey);
    await page.locator('.hx-byok-confirm').check();
    await page.locator('.hx-byok-apply').click();

    await page.locator('.hx-byok-bar').waitFor();
    assert.match(await page.locator('.hx-byok-status').innerText(), /DeepSeek.*deepseek-flash/);
    assert.equal(await page.locator('.hx-byok-key').inputValue(), '');

    // Pasting active key into chat textarea must be intercepted immediately without sending
    const textarea = page.locator('.hx-chat textarea');
    await textarea.fill('请帮我查 ' + fakeKey);
    assert.equal(await textarea.inputValue(), '');
    assert.match(await page.locator('.hx-error').innerText(), /请勿在问题中粘贴密钥/);

    // Submit valid BYOK query
    await textarea.fill('查询 2026-12-12 的广告消耗');
    await textarea.press('Enter');
    await page.locator('.hx-assistant').waitFor();
    assert.match(await page.locator('.hx-assistant').innerText(), /123\.00/);

    // A re-query within a BYOK conversation is still a local-only operation.
    const card = page.locator('.hx-qc');
    await card.locator('[name=balance_date]').fill('2026-12-11');
    await card.locator('.hx-qc-btn').click();
    assert.match(await card.locator('.hx-qc-err').innerText(), /不能早于/);
    await card.locator('[name=balance_date]').fill('2026-12-13');
    const refreshed = page.waitForResponse(r=>r.url().endsWith('/api/assistant') && r.request().method()==='POST');
    await card.locator('.hx-qc-btn').click();
    const receipt = await refreshed;
    const body = receipt.request().postDataJSON();
    assert.deepEqual(Object.keys(body).sort(), ['agent','query']);
    assert.equal(body.query.args.date, '2026-12-12');
    assert.equal(body.query.args.balance_date, '2026-12-13');
    assert.ok(!JSON.stringify(body).includes(fakeKey));
    const payload = await receipt.json();
    assert.equal(payload.model, 'builtin');
    assert.equal(payload.detail.card.query.args.balance_date, '2026-12-13');

    // Verify key is never stored in browser storage or DOM
    const leaked = await page.evaluate(k => {
      return JSON.stringify(localStorage).includes(k)
        || JSON.stringify(sessionStorage).includes(k)
        || document.body.innerHTML.includes(k);
    }, fakeKey);
    assert.equal(leaked, false);

    // Clear key -> reverts to builtin, restores builtin draft, and clears external history
    await page.locator('.hx-byok-clear').click();
    assert.equal(await page.locator('.hx-byok-bar').isHidden(), true);
    assert.equal(await page.locator('.hx-controls select').inputValue(), 'builtin');
    assert.equal(await page.locator('.hx-assistant').count(), 0);
    assert.equal(await textarea.inputValue(), '测试草稿');
    await textarea.fill('');

    // Re-enable BYOK, type external draft, then close panel -> hidden DOM textarea & log must be cleared
    await page.locator('.hx-byok-toggle').click();
    await page.locator('.hx-byok-key').fill(fakeKey);
    await page.locator('.hx-byok-confirm').check();
    await page.locator('.hx-byok-apply').click();
    await textarea.fill('未发送的外部草稿');
    await page.locator('.hx-close').click();
    assert.equal(await textarea.inputValue(), '');
    assert.equal(await page.locator('.hx-controls select').inputValue(), 'builtin');

    // Re-open, enable BYOK, then reload page -> BYOK state cleared on refresh
    await page.locator('.hx-launch').click();
    await page.locator('.hx-byok-toggle').click();
    await page.locator('.hx-byok-key').fill(fakeKey);
    await page.locator('.hx-byok-confirm').check();
    await page.locator('.hx-byok-apply').click();
    await page.reload();
    await page.locator('.hx-launch').click();
    await page.locator('.hx-byok-toggle').waitFor();
    assert.equal(await page.locator('.hx-byok-bar').isHidden(), true);
    assert.equal(await page.locator('.hx-controls select').inputValue(), 'builtin');

    assert.ok(await page.locator('.hx-panel').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
    await page.locator('.hx-close').click();
    assert.deepEqual(errors, []);
    console.log(width, 'BYOK PASS');
    await page.close();
  }
} finally {
  if (browser) await browser.close();
  if (service.exitCode === null) {
    const done = once(service, 'exit');
    service.kill('SIGINT');
    await done;
  }
}
