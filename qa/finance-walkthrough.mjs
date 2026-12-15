// Fresh local-only production-mode database. Exercise both the UI and stored contract readback.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {createRequire} from 'node:module';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE||'playwright');
const password=randomBytes(24).toString('hex');
const fixture=String.raw`
import json, os, tempfile
from contextlib import closing
from pathlib import Path
import server

class Quiet(server.RequestHandler):
    def log_message(self, *args): pass

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    feed = root/'agent.json'
    daily = [dict(customer='合同演练公司'+w, company_id='90'+w, advertiser_name='验收账户',
                  advertiser_id='99000000000000'+w, mismatch=False, cost_cents=10000, bid_cents=5000)
             for w in ('1440','390')]
    feed.write_text(json.dumps(dict(version=1, days={f'2026-06-{day:02}':daily for day in range(1,15)})))
    os.environ.update(ERP_DB=str(root/'erp.db'), ERP_AGENT_FILE=str(feed),
                      ERP_AGENT_READER='preview', ERP_GROUP_EDITOR='preview')
    server.initialize()
    with closing(server.connect()) as db, db:
        assert Path(db.execute('PRAGMA database_list').fetchone()[2]).samefile(root / 'erp.db')
        for name, role in [('preview','viewer'),('qa-finance','editor')]:
            db.execute('INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,?)',
                       (name,server.hash_password(os.environ['ERP_ADMIN_PASSWORD']),role))
        db.execute("INSERT INTO erp_job_roles(user_id,job) SELECT id,'finance' FROM erp_users WHERE name='qa-finance'")
    with server.make_server('127.0.0.1', 0, server.application, handler_class=Quiet) as httpd:
        print(httpd.server_port, flush=True)
        try: httpd.serve_forever()
        except KeyboardInterrupt: pass
`;

async function check(browser,baseURL,width) {
  const mobile=width<600,client='合同演练公司'+width,account='99000000000000'+width;
  const reference='QA-REF-'+width,reason='财务演练结束 '+width;
  const endpoint='/api/rebate-contracts';
  const url=endpoint+'?'+new URLSearchParams({client,product:'巨量千川'});
  const create={action:'create',client,product:'巨量千川',account_id:account,
    start_date:'2026-06-08',end_date:'2026-06-14',customer_bps:325,reference};
  const errors=[],pages=[];
  const click=el=>mobile?el.tap():el.click();
  const open=async name=>{
    const page=await browser.newPage({baseURL,viewport:{width,height:mobile?844:940},locale:'zh-CN',
      timezoneId:'Asia/Shanghai',serviceWorkers:'block',isMobile:mobile,hasTouch:mobile});
    pages.push(page);
    page.setDefaultTimeout(6500);
    page.on('pageerror',e=>errors.push(e.message));
    page.on('response',r=>{
      if(r.status()>=400 && !(r.url()===baseURL+endpoint&&r.status()===400))errors.push([new URL(r.url()).pathname,r.status()]);
    });
    await page.route('**/*',route=>{
      if(new URL(route.request().url()).origin===baseURL)return route.continue();
      errors.push('Unexpected external request');
      return route.abort();
    });
    await page.goto('/#rebates?'+new URLSearchParams({client,account,date:'2026-06-14'}));
    await page.locator('#login-form [name=username]').fill(name);
    await page.locator('#login-form [name=password]').fill(password);
    await click(page.locator('#login-form button[type=submit]'));
    await page.locator('.ap-hero').waitFor();
    assert.equal(await page.locator('.ap-wrap [name=client]').inputValue(),client);
    assert.equal(await page.locator('.ap-wrap [name=account_id]').inputValue(),account);
    const session=await (await page.request.get('/api/session')).json();
    assert.equal(session.username,name);
    assert.equal(session.demo,false);
    assert.equal(session.role,name==='preview'?'viewer':'finance');
    assert.equal(session.can_manage_contracts,name!=='preview');
    if(name==='preview')assert.equal(session.can_edit_groups,true);
    return {page,csrf:session.csrf};
  };
  try{
    const {page}=await open('qa-finance');
    const box=page.locator('.hxc-box'),item=box.locator('.hxc-item').filter({hasText:reference});
    const field=name=>box.locator('[name=rc_'+name+']');
    const button=key=>box.locator('[data-rc-'+key+']');
    const shot=async id=>{
      if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/finance-'+width+'-'+id+'.png'});
    };
    const expand=async()=>{
      await box.waitFor();
      if((await box.getAttribute('open'))===null)await click(box.locator('summary'));
      await box.locator('[data-rc-submit]:enabled').waitFor();
    };
    const stored=async()=>{
      const response=await page.request.get(url);
      assert.equal(response.status(),200);
      return (await response.json()).rows;
    };
    const submit=async(action,body,status=200)=>{
      const [response]=await Promise.all([
        page.waitForResponse(r=>r.url()===baseURL+endpoint && r.request().method()==='POST'),
        click(button(action)),
      ]);
      assert.deepEqual(response.request().postDataJSON(),body);
      const result=await response.json();
      assert.equal(response.status(),status,JSON.stringify(result));
      return result;
    };
    const verify=async record=>{
      await item.waitFor();
      const text=await item.innerText();
      for(const str of [account,'3.25%','2026-06-08','2026-06-14','qa-finance',reference]){
        assert.ok(text.includes(str),'missing '+str);
      }
      assert.deepEqual(await stored(),[record]);
      const customer=page.locator('.ap-hero-side div').first();
      if(record.void_by){
        assert.match(text,/已作废/);
        assert.ok(text.includes(reason));
        assert.equal(await item.locator('[data-rc-void-id]').count(),0);
        assert.doesNotMatch(await customer.innerText(),/22\.75/);
      }else{
        assert.match(await customer.innerText(),/22\.75/);
      }
      assert.ok(await box.evaluate(e=>e.scrollWidth<=e.clientWidth+1&&e.getBoundingClientRect().right<=innerWidth+1),
                'contract panel overflows at '+width);
    };
    await expand();
    assert.deepEqual(await stored(),[]);
    assert.equal(await field('account').inputValue(),account);
    assert.equal(await field('start').inputValue(),create.start_date);
    assert.equal(await field('end').inputValue(),create.end_date);
    await field('rate').fill('500');
    await click(button('submit'));
    assert.match(await button('err').innerText(),/100/);
    await field('rate').fill('3.25');
    await click(button('submit'));
    assert.match(await button('err').innerText(),/合同编号|依据/);
    await field('ref').fill(reference);
    await click(button('submit'));
    assert.match(await button('confirm').innerText(),/3\.25%/);
    await click(button('create-cancel'));
    assert.deepEqual(await stored(),[]);
    await click(button('submit'));
    await shot('confirm');
    const [saved]=(await submit('create-ok',create)).rows;
    assert.equal(saved.created_by,'qa-finance');
    assert.equal(saved.company_id,'90'+width);
    assert.equal(saved.customer_bps,325);
    assert.equal(saved.void_at,'');
    await verify(saved);
    await page.reload();
    await expand();
    await verify(saved);
    await shot('saved');
    const {page:viewer,csrf}=await open('preview');
    assert.equal(await viewer.locator('.hxc-box').count(),0);
    assert.ok(!(await viewer.locator('#work-panel').innerText()).includes(reference));
    assert.equal((await viewer.request.get(url)).status(),403);
    const cancel={action:'void',id:saved.id,reason};
    for(const data of [create,cancel]){
      const reply=await viewer.request.post(endpoint,{data,maxRedirects:0,headers:{'X-CSRF-Token':csrf,Origin:baseURL}});
      assert.equal(reply.status(),403);
    }
    await verify(saved);
    await page.bringToFront();
    await field('rate').fill('3.25');
    await field('ref').fill(reference);
    await click(button('submit'));
    assert.match((await submit('create-ok',create,400)).error,/重叠/);
    await button('err').filter({hasText:'重叠'}).waitFor();
    await click(button('create-cancel'));
    await verify(saved);
    await click(item.locator('[data-rc-void-id]'));
    await click(button('void-ok'));
    assert.match(await button('err').innerText(),/作废原因/);
    await button('void-reason').fill(reason);
    const [voided]=(await submit('void-ok',cancel)).rows;
    assert.equal(voided.void_by,'qa-finance');
    assert.equal(voided.void_reason,reason);
    assert.ok(voided.void_at);
    await box.locator('.hxc-item-void').waitFor();
    await verify(voided);
    await page.reload();
    await expand();
    await verify(voided);
    await shot('voided');
    assert.deepEqual(errors,[]);
    console.log(width,'offline finance: rate validation, create, rebate calculation, preview denied, overlap, void, reload PASS');
  }finally{
    for(const page of pages)await page.close();
  }
}

const service=spawn('python3',['-B','-c',fixture],{
  cwd:fileURLToPath(new URL('../',import.meta.url)),
  env:{PATH:process.env.PATH,PYTHONUTF8:'1',ERP_ADMIN_USER:'qa-owner',ERP_ADMIN_PASSWORD:password,
       ERP_DEMO:'0',ERP_SECURE_COOKIE:'0',ERP_ASSISTANT_BYOK:'0'},
  stdio:['ignore','pipe','inherit'],
});
let browser;
try{
  const lines=createInterface({input:service.stdout});
  const {value:port}=await lines[Symbol.asyncIterator]().next();
  assert.match(port,/^[0-9]+$/);
  browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
  for(const width of [1440,390])await check(browser,'http://127.0.0.1:'+port,width);
}finally{
  if(browser)await browser.close();
  if(service.exitCode===null){
    const done=once(service,'exit');
    service.kill('SIGINT');
    await done;
  }
  assert.equal(service.exitCode,0,'offline fixture failed');
}
