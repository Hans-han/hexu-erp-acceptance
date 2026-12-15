// Exercise the real ERP HTTP stack and forms against a new temporary database.
// No external URL, live application credentials or trade feeds are used.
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
    feed.write_text(json.dumps(dict(version=1, days={'2026-01-02':[
        dict(customer='验收客户', company_id='10', advertiser_name='验收账户', advertiser_id='123',
             mismatch=False, cost_cents=0, bid_cents=0)]})))
    os.environ.update(ERP_DB=str(root/'erp.db'), ERP_AGENT_FILE=str(feed),
                      ERP_AGENT_READER='preview', ERP_GROUP_EDITOR='preview')
    server.initialize()
    with closing(server.connect()) as db, db:
        assert Path(db.execute('PRAGMA database_list').fetchone()[2]).samefile(root / 'erp.db')
        for user in ('preview', 'other-viewer'):
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                       (user, server.hash_password(os.environ['ERP_ADMIN_PASSWORD'])))
    with server.make_server('127.0.0.1', 0, server.application, handler_class=Quiet) as httpd:
        print(httpd.server_port, flush=True)
        try: httpd.serve_forever()
        except KeyboardInterrupt: pass
`;

async function run(browser,baseURL,width,month,through,nextMonth) {
  const mobile=width<600;
  const page=await browser.newPage({baseURL,viewport:{width,height:mobile?844:940},locale:'zh-CN',
    timezoneId:'Asia/Shanghai',serviceWorkers:'block',isMobile:mobile,hasTouch:mobile});
  const errors=[];
  page.setDefaultTimeout(6500);
  page.on('pageerror',err=>errors.push(err.message));
  page.on('response',r=>{
    const url=new URL(r.url());
    if(r.status()>=400 && !(r.status()===409&&url.pathname==='/api/trade/window'))errors.push([url.pathname,r.status()]);
  });
  await page.route('**/*',route=>{
    if(new URL(route.request().url()).origin===baseURL)return route.continue();
    errors.push('Unexpected external request');
    return route.abort();
  });
  const code='GROUP-'+width,sku='SKU-'+width,groupName='月初收纳专场'+width;
  const original=[month+'-01T08:15:00',month+'-04T21:30:00'];
  const updated=[month+'-05T09:30:00',month+'-08T22:45:00'];
  const denied=[nextMonth+'-02T12:05:00',nextMonth+'-06T20:15:00'];
  const dialog=page.locator('dialog.tr-dialog[open]');
  const row=page.locator('#work-panel [data-list] tbody tr').filter({hasText:code});
  const click=el=>mobile?el.tap():el.click();
  const button=(parent,name)=>parent.getByRole('button',{name,exact:true});
  const fill=(key,value)=>dialog.locator('[name="'+key+'"]').fill(value);
  const dates=async pair=>{await fill('starts_at',pair[0].slice(0,16));await fill('ends_at',pair[1].slice(0,16));};
  const shot=async name=>{
    if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/ops-'+width+'-'+name+'.png'});
  };
  const fit=async()=>{
    assert.ok(await dialog.evaluate(e=>e.scrollWidth<=e.clientWidth+1&&e.getBoundingClientRect().right<=innerWidth+1),
              'dialog too wide at '+width);
  };
  const submit=async(path,expected=200)=>{
    const [res]=await Promise.all([
      page.waitForResponse(r=>r.request().method()==='POST' && r.url()===baseURL+'/api/trade/'+path),
      click(dialog.locator('button[type=submit]')),
    ]);
    const result=await res.json();
    assert.equal(res.status(),expected,JSON.stringify(result));
    if(expected===200)await dialog.waitFor({state:'hidden'});
    return result;
  };
  const detail=async(pair,withItem=false)=>{
    await click(button(row,'查看'));
    const text=await dialog.innerText();
    for(const t of [groupName,code,'演练零售商','演练品牌','活动说明','满三件包邮',...pair.map(d=>d.replace('T',' '))]){
      assert.ok(text.includes(t),'group readback missing '+t);
    }
    if(withItem){
      const item=dialog.locator('tbody tr').filter({hasText:sku});
      for(const t of ['折叠收纳盒','39.58','24.67','16.05'])assert.ok((await item.innerText()).includes(t),t);
    }
    await fit();
  };
  const login=async name=>{
    if(name==='preview')await page.goto('/#groups');
    else await page.reload();
    await page.locator('#login-form [name=username]').fill(name);
    await page.locator('#login-form [name=password]').fill(password);
    await click(page.locator('#login-form button[type=submit]'));
    await page.locator('.tr-calendar').waitFor();
    const session=await (await page.request.get('/api/session')).json();
    assert.equal(session.demo,false);
    assert.equal(session.role,'viewer');
    assert.equal(session.username,name);
    assert.equal(session.can_manage_contracts,false);
    assert.equal(session.can_edit_groups,name==='preview');
    return session.csrf;
  };
  const post=(request,path,csrf,data={})=>request.post('/api/'+path,{data,maxRedirects:0,
      headers:{'X-CSRF-Token':csrf,Origin:baseURL}});
  const read=async()=>{
    const res=await page.request.get('/api/trade/groups');
    assert.equal(res.status(),200);
    const groups=(await res.json()).rows.filter(g=>g.code===code);
    assert.equal(groups.length,1);
    return groups[0];
  };

  try{
    const csrf=await login('preview');
    await click(button(page,'新建团次'));
    await fill('code',code);
    await fill('name',groupName);
    await fill('client','演练零售商');
    await fill('brand','演练品牌');
    await fill('mechanism','满三件包邮');
    await dates(original);
    await fit();
    await shot('create');
    assert.equal((await submit('groups')).code,code);
    assert.equal((await read()).items.length,0);
    await detail(original);
    await click(button(dialog,'调整团期'));
    await dates(updated);
    const result=await submit('window');
    assert.deepEqual([result.starts_at,result.ends_at],updated);
    const selectedDay=page.locator('[data-action=pick-day][aria-pressed=true]');
    assert.equal(await selectedDay.getAttribute('data-day'),updated[0].slice(0,10));
    assert.equal(await row.count(),1,'moved group hidden by old calendar day');
    await detail(updated);
    await click(button(dialog,'添加商品'));
    await fill('sku',sku);
    await fill('item_name','名'.repeat(90)+' '+'规'.repeat(30));
    await dialog.locator('[data-name-warn]').filter({hasText:'120'}).waitFor();
    await fill('item_name','折叠收纳盒');
    assert.ok(await dialog.locator('[data-name-warn]').isHidden());
    await fill('retail','39.58');
    await fill('supply','24.67');
    await fill('cost','16.05');
    await fill('warehouse','演练主仓');
    await fit();
    assert.equal((await submit('items')).sku,sku);
    await page.reload();
    await detail(updated,true);
    await shot('saved');
    const saved=await read();
    assert.equal(saved.items.length,1);
    const item=saved.items[0];
    assert.deepEqual([item.sku,item.warehouse,item.retail_cents,item.supply_cents,item.cost_cents],
                     [sku,'演练主仓',3958,2467,1605]);
    for(const path of ['trade/orders','trade/stock','trade/payments','trade/rules','rebate-contracts','finance-control']){
      assert.equal((await post(page.request,path,csrf)).status(),403,path);
    }
    // Close only this synthetic month's books, using a separate authenticated administrator session.
    const admin=await browser.newContext({baseURL,serviceWorkers:'block'});
    try{
      const loginRes=await admin.request.post('/api/login',{data:{username:'qa-owner',password},maxRedirects:0});
      assert.equal(loginRes.status(),200);
      const token=(await loginRes.json()).csrf;
      const close=await post(admin.request,'finance-control',token,{action:'close',through,reason:'隔离演练已复核'});
      assert.equal(close.status(),200,await close.text());
    } finally {await admin.close();}
    await click(button(dialog,'调整团期'));
    await dates(denied);
    const rejected=await submit('window',409);
    assert.match(rejected.error,/会计期间已关闭/);
    await dialog.locator('[role=alert]').filter({hasText:'已关闭'}).waitFor();
    await shot('locked');
    await click(button(dialog,'取消'));
    await page.reload();
    await detail(updated,true);
    assert.deepEqual(await read(),saved);
    await click(button(dialog,'关闭'));
    assert.equal((await post(page.request,'logout',csrf)).status(),200);
    const other=await login('other-viewer');
    assert.equal(await button(page,'新建团次').count(),0);
    await detail(updated,true);
    assert.equal(await button(dialog,'调整团期').count(),0);
    assert.equal(await button(dialog,'添加商品').count(),0);
    for(const path of ['trade/groups','trade/window','trade/items']){
      assert.equal((await post(page.request,path,other)).status(),403,path);
    }
    assert.deepEqual(errors,[]);
    console.log(width,'offline preview: create, reschedule, add item, reload, close lock and roles PASS');
  } finally {await page.close();}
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
  const baseURL='http://127.0.0.1:'+port;
  browser=await chromium.launch(process.env.ERP_QA_CHROME?{executablePath:process.env.ERP_QA_CHROME}:{});
  await run(browser,baseURL,1440,'2026-01','2026-01-31','2026-02');
  await run(browser,baseURL,390,'2026-02','2026-02-28','2026-03');
} finally {
  if(browser)await browser.close();
  if(service.exitCode===null){
    const done=once(service,'exit');
    service.kill('SIGINT');
    await done;
  }
  assert.equal(service.exitCode,0,'offline fixture failed');
}
