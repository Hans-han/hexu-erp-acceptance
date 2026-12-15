// Synthetic isolated stock file and database. No business writes.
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
import os, tempfile
from contextlib import closing
from pathlib import Path
import server, jackyun_report
from test_inventory_catalog import seed

class Quiet(server.RequestHandler):
    def log_message(self, *args): pass

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    f=root/'inventory.json'
    inventory=seed(30)
    inventory['rows'][1].update(skuId=inventory['rows'][0]['skuId'])
    inventory['rows'][8].update(goodsName='防晒 <img src=x> & 配件',skuName='浅灰色',currentQuantity='12.5')
    inventory['rows'][9].update(currentQuantity=None,useQuantity=0)
    jackyun_report.publish(f, inventory)
    original=f.read_bytes()
    os.environ.update(ERP_DB=str(root/'erp.db'), ERP_JKY_INVENTORY_FILE=str(f),
                      ERP_AGENT_READER='preview', ERP_GROUP_EDITOR='preview')
    server.initialize()
    with closing(server.connect()) as db, db:
        assert Path(db.execute('PRAGMA database_list').fetchone()[2]).samefile(root / 'erp.db')
        db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                   ('preview',server.hash_password(os.environ['ERP_ADMIN_PASSWORD'])))
    with server.make_server('127.0.0.1', 0, server.application, handler_class=Quiet) as httpd:
        print(httpd.server_port, flush=True)
        try: httpd.serve_forever()
        except KeyboardInterrupt: pass
        assert f.read_bytes()==original
`;

async function check(browser,baseURL,width) {
  const mobile=width<600, errors=[];
  const click=el=>mobile?el.tap():el.click();
  for(const name of ['preview','qa-owner']){
    const page=await browser.newPage({baseURL,viewport:{width,height:mobile?844:940},locale:'zh-CN',
      timezoneId:'Asia/Shanghai',serviceWorkers:'block',isMobile:mobile,hasTouch:mobile});
    let stockCalls=0;
    try{
      page.setDefaultTimeout(5500);
      page.on('pageerror',err=>errors.push(err.message));
      page.on('response',r=>{if(r.status()>=400)errors.push([new URL(r.url()).pathname,r.status()]);});
      await page.route('**/*',route=>{
        const req=route.request(),url=new URL(req.url());
        if(url.origin!==baseURL || (req.method()!=='GET' && url.pathname!=='/api/login')){
          errors.push('Unexpected request '+url.pathname);
          return route.abort();
        }
        if(url.pathname==='/api/trade/stock' && url.searchParams.get('include_jackyun')==='1')stockCalls++;
        return route.continue();
      });
      await page.goto('/#products');
      await page.locator('#login-form [name=username]').fill(name);
      await page.locator('#login-form [name=password]').fill(password);
      await click(page.locator('#login-form button[type=submit]'));
      const panel=page.locator('.wc-catalog'),rows=panel.locator('.wc-row');
      const search=panel.locator('[name=q]'),warehouse=panel.locator('select');
      const results=panel.locator('[role=status]');
      const fits=async()=>assert.ok(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth+1 &&
        e.getBoundingClientRect().right<=innerWidth+1 && document.documentElement.scrollWidth<=innerWidth+1),
        'catalog overflows '+width);
      const shot=async id=>{
        if(process.env.ERP_SHOTS)await page.screenshot({path:process.env.ERP_SHOTS+'/products-'+width+'-'+id+'.png'});
      };
      await search.waitFor();
      const session=await (await page.request.get('/api/session')).json();
      assert.equal(session.username,name);
      assert.equal(session.role,name==='preview'?'viewer':'admin');
      assert.equal(session.demo,false);
      assert.match(await panel.innerText(),/同步至 2024-01-04 11:00:00/);
      assert.match(await panel.innerText(),/超过 4 小时/);
      assert.match(await results.innerText(),/29 个 SKU · 30 条仓库记录 · 第 1 . 3 页/);
      assert.equal(await rows.count(),12);
      await fits();
      await shot('list');
      await click(panel.locator('[data-next]'));
      await click(panel.locator('.wc-bottom button').last());
      assert.equal(await rows.count(),6);
      assert.ok(await panel.locator('[data-next]').isDisabled());
      await click(panel.locator('[data-prev]'));
      assert.match(await results.innerText(),/第 2 . 3 页/);
      await search.fill('9900000000000000000');
      assert.equal(await rows.count(),2);
      await warehouse.selectOption('1');
      assert.equal(await rows.count(),1);
      assert.match(await rows.innerText(),/GO-00000/);
      await search.fill('go-00008');
      assert.match(await panel.innerText(),/没有匹配商品/);
      await warehouse.selectOption('');
      for(const value of ['防晒 浅灰色','go-00008','9900000000000000008','00000008']){
        await search.fill(value);
        assert.equal(await rows.count(),1);
        assert.match(await rows.innerText(),/GO-00008/);
      }
      await search.press('Enter');
      await click(rows.locator('summary'));
      for(const key of ['12.5 个','-1 个','测试货主','测试仓 9','测试仓，请复核','防晒 <img src=x> & 配件','9900000000000000008']){
        assert.ok((await rows.innerText()).includes(key),'missing '+key);
      }
      assert.equal(await panel.locator('img,textarea,[data-mode],input:not([type=search])').count(),0);
      await fits();
      await shot('detail');
      await search.fill('GO-00009');
      assert.match(await rows.innerText(),/未提供/);
      assert.match(await rows.innerText(),/0 个/);
      await click(panel.locator('button[type=reset]'));
      assert.equal(await rows.count(),12);
      assert.equal(stockCalls,1);
      await search.fill('00000008');
      await click(page.getByRole('button',{name:'ERP 档案与海报'}));
      await page.locator('.prod-list').waitFor();
      const create=page.locator('[data-mode=new]');
      if(name==='preview')assert.equal(await create.count(),0);
      else{
        await click(create);
        await page.locator('[data-form=new]').waitFor();
      }
      await click(page.getByRole('button',{name:'吉客云商品 · 只读'}));
      assert.equal(await rows.count(),1);
      assert.equal(stockCalls,1);
      await click(panel.locator('[data-wc-refresh]'));
      await search.waitFor();
      assert.equal(await search.inputValue(),'00000008');
      assert.equal(await rows.count(),1);
      assert.equal(stockCalls,2);
      assert.deepEqual(errors,[]);
      console.log(width,name,'warehouse rows, paging, SKU search, details, read-only, manual ERP permissions PASS');
    }catch(error){
      console.log(errors,(await page.locator('body').innerText()).slice(-670));
      throw error;
    }finally{await page.close();}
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
