// Launch a fresh non-demo database with synthetic users, no upstream credentials.
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createRequire} from 'node:module';
import {randomBytes} from 'node:crypto';
import {createInterface} from 'node:readline';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE||'playwright');
const password=randomBytes(28).toString('hex');
const setup=String.raw`
import tempfile,os
from contextlib import closing
import server,ads,qianchuan_import
class Quiet(server.RequestHandler):
    def log_message(self,*args): pass
with tempfile.TemporaryDirectory() as directory:
    os.environ['ERP_DB']=directory+'/sample.sqlite3'
    server.initialize()
    with closing(server.connect()) as db, db:
        uid=db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'editor')",
            ('scope-reviewer',server.hash_password(os.environ['ERP_ADMIN_PASSWORD']))).lastrowid
        db.execute("INSERT INTO erp_job_roles VALUES(?,'operations')",(uid,))
        for key,client in [('101','试点甲'),('102','试点甲'),('103','试点乙')]:
            ads.account(db,dict(client=client,account_id=key,start_date='2026-01-31',wallet_id='W'))
            db.execute("INSERT INTO ad_spend VALUES(?,'2026-01-31',10000,6000)",(key,))
            qianchuan_import.apply_daily(db,[dict(advertiser_id=key,day='2026-01-31',cost_cents=10000)])
    with server.make_server('127.0.0.1',0,server.application,handler_class=Quiet) as httpd:
        print(httpd.server_port,flush=True)
        try: httpd.serve_forever()
        except KeyboardInterrupt: pass
`;
const service=spawn('python3',['-B','-c',setup],{cwd:fileURLToPath(new URL('../',import.meta.url)),
  env:{PATH:process.env.PATH,ERP_ADMIN_PASSWORD:password,ERP_ADMIN_USER:'scope-owner',ERP_DEMO:'0',ERP_SECURE_COOKIE:'0'},
  stdio:['ignore','pipe','inherit']});
let browser;
try{
  const lines=createInterface({input:service.stdout});
  const {value:port}=await lines[Symbol.asyncIterator]().next();
  assert.match(port,/^[0-9]+$/);
  const baseURL='http://127.0.0.1:'+port;
  browser=await chromium.launch({executablePath:process.env.ERP_QA_CHROME||undefined});
  const errors=[];
  async function login(username,route,width){
    const page=await browser.newPage({baseURL,viewport:{width,height:920}});
    page.setDefaultTimeout(6500);
    page.on('pageerror',err=>errors.push(err.message));
    page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url());});
    page.on('dialog',d=>d.accept());
    await page.goto('/#'+route);
    await page.locator('[name=username]').fill(username);
    await page.locator('[name=password]').fill(password);
    await page.locator('#login-form button[type=submit]').click();
    return page;
  }
  const admin=await login('scope-owner','connections',1390);
  const policy=admin.locator('.scope-admin');
  await policy.locator('[data-member]').selectOption('0');
  await policy.locator('[data-key][value="101"]').check();
  await policy.locator('[name=reason]').fill('仅限一个账户');
  await policy.getByRole('button',{name:'保存限定范围'}).click();
  await policy.locator('[data-member] option').filter({hasText:'已限定'}).waitFor({state:'attached'});
  const op=await login('scope-reviewer','dashboard',390);
  await op.locator('[data-own] tbody tr').waitFor();
  assert.equal(await op.locator('[data-own] tbody tr').count(),1);
  assert.match(await op.locator('body').innerText(),/试点甲/);
  assert.doesNotMatch(await op.locator('body').innerText(),/试点乙|经营总览|业务助手/);
  await op.getByText('千川日耗核对',{exact:true}).click();
  await op.locator('[data-op=edit]').waitFor();
  assert.equal(await op.locator('[data-op=edit]').count(),1);
  assert.equal(await op.locator('[data-op=post]').count(),0);
  assert.equal(await op.evaluate(()=>document.documentElement.scrollWidth),390);
  await op.locator('#logout').click();
  await op.locator('#login-form').waitFor();
  console.log('PASS scope assignment, mobile staff view, correction permissions and logout');
  await admin.goto('/#credit?date=2026-01-31&client=试点甲');
  await admin.locator('[name=limit]').fill('1234.56');
  await admin.locator('[data-detail] input[name=reason]').fill('临时验收');
  await admin.getByText('保存新版本').click();
  await admin.getByText('截至日生效').waitFor();
  assert.match(await admin.locator('[data-detail]').innerText(),/1,234\.56/);
  await admin.goto('/#statements?client=试点甲&month=2026-01');
  await admin.locator('[data-save]').click();
  for(const kind of ['customer','internal']){
    const [file]=await Promise.all([admin.waitForEvent('download'),admin.locator('[data-file='+kind+']').click()]);
    assert.match(file.suggestedFilename(),/试点甲_2026-01_V1/);
    assert.equal(await file.failure(),null);
  }
  console.log('PASS credit entry and both monthly workbook downloads');
  await admin.goto('/#rebates?client=试点甲');
  await admin.locator('[name=material_mode]').selectOption('official');
  await admin.getByText(/自动下载尚未启用/).waitFor();
  assert.ok(await admin.locator('[data-fetch]').isDisabled());
  assert.deepEqual(errors,[]);
  console.log('PASS official channel stays disabled without configuration');
}finally{
  if(browser)await browser.close();
  if(service.exitCode===null){const done=once(service,'exit');service.kill('SIGINT');await done;}
}
