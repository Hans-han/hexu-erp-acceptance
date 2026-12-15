// Exercise the exact production assets under the same CSP, without any account or network access.
import assert from 'node:assert/strict'
import {after, before, test} from 'node:test'
import {existsSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
import {chromium} from 'playwright-core'

const root = 'http://127.0.0.1'
const entry = '/api/ui-preview/'
const policy = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src data:; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const today = '2026-12-15'
const id = '9000000000000421'
const snapshot = {state:'ready', start:'2026-12-08 00:00:00', end:'2026-12-15 10:30:00', observed_at:'2026-12-15 10:31:00'}
const stock = Array.from({length:31}, (_,i)=>({
  quantityId:String(i+100), skuId:String(i+200), goodsNo:'TEST-'+i, skuBarcode:'00000'+i,
  ownerId:'1', ownerName:'测试货主', warehouseId:'2', warehouseName:'测试仓', goodsName:'库存商品'+i,
  unitName:'件', useQuantity:i, currentQuantity:i
}))
const lines = ['A','B','B'].map((order_no,i)=>({
  order_no, line_id:String(i+1), goods_name:'库存商品'+i, sku:'TEST-'+i,
  ordered_at:(i?'2026-12-15':'2026-12-14')+' 08:00:00', status:'9090', qty:1, amount_cents:0, sale_cents:i===2?0:731, allocated_cents:i===2?0:615, gift:i===2?1:0
}))

function fixture(path, params) {
  switch (path) {
    case '/api/session':
      return {authenticated:true,username:'test',role:'viewer',today,agent_feed:true,demo:false,ad_scoped:false,can_edit_groups:true}
    case '/api/ui-preview/data/ads':
      return {source:'qianchuan_agent',days:Object.fromEntries(Array.from({length:14},(_,i)=>[
        '2026-12-'+String(i+1).padStart(2,'0'),[[id,'验收账户','101','验收客户',i<7?10000:12000,false]]
      ]))}
    case '/api/integrations':
      return {live_sources:[{channel:'stock',ok:true,count:stock.length,positive_rows:30,zero_rows:1,negative_rows:0,test_positive_rows:30,as_of:snapshot.end}]}
    case '/api/trade/stock':
      if(params.get('include_jackyun')==='1') return {jackyun:{...snapshot,kind:'inventory',rows:stock}}
      break
    case '/api/trade/settlements':
      if(params.get('side')==='ar') return {rows:[]}
      break
    case '/api/trade/orders': {
      if(params.get('source')!=='jackyun')break
      const base = {...snapshot,source:'jackyun',limit:50,offset:0,next_offset:null}
      if(params.get('view')==='finance'){
        const kind=params.get('kind')
        if(kind==='customer_balance')return {kind,state:'unconfigured'}
        if(kind==='sales')return {...base,kind,total:1,rows:[{
          unit:'测试往来单位',company:'验收公司',date:today,bill_no:'BILL-1',amount_cents:null
        }]}
        break
      }
      const until=params.get('until'), q=params.get('q')||''
      const rows=lines.filter(r=>r.ordered_at.slice(0,10)<=until && (r.sku.includes(q)||r.order_no.includes(q)))
      return {...base,until,rows,order_count:new Set(rows.map(r=>r.order_no)).size,total:rows.length}
    }
  }
}

let browser
before(async()=>{
  const executablePath=process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || (!process.env.CI && existsSync(chrome)?chrome:undefined)
  browser=await chromium.launch({executablePath,headless:true})
})
after(async()=>{await browser?.close()})

const click=(page,name)=>page.getByRole('button',{name,exact:typeof name==='string'}).click()
const visible=(page,text)=>page.getByText(text,{exact:true}).waitFor()
async function open(t,{mobile=false,expire=false}={}){
  const context=await browser.newContext({
    viewport:mobile?{width:390,height:844}:{width:1440,height:900},
    locale:'zh-CN',timezoneId:'Asia/Shanghai',serviceWorkers:'block',isMobile:mobile,hasTouch:mobile
  })
  const errors=[]
  t.after(async()=>{await context.close();assert.deepEqual(errors,[])})
  await context.route('**/*',route=>{
    const req=route.request()
    const {origin,pathname,searchParams}=new URL(req.url())
    if(origin===root && req.method()==='GET'){
      const asset=pathname===entry?'index.html':pathname.slice(entry.length)
      if(pathname.startsWith(entry)&&/^(index\.html|assets\/[\w-]+\.(css|js))$/.test(asset)){
        return route.fulfill({path:fileURLToPath(new URL('../web/'+asset,import.meta.url)),headers:{'Content-Security-Policy':policy}})
      }
      if(expire&&pathname==='/api/trade/stock')return route.fulfill({status:401,json:{}})
      const json=fixture(pathname,searchParams)
      if(json)return route.fulfill({json})
    }
    errors.push(req.method()+' '+pathname)
    return route.abort()
  })
  const page=await context.newPage()
  page.setDefaultTimeout(5000)
  page.on('pageerror',e=>errors.push(e.message))
  page.on('console',msg=>{
    if(msg.type()==='error'&&!(expire&&msg.text().includes('401')))errors.push(msg.text())
  })
  await page.goto(root+entry)
  await page.getByRole('heading',{name:'经营工作台'}).waitFor()
  return page
}

test('正式包 · 工作台去重单数与明细一致，修改截止日后重新统计',async t=>{
  const page=await open(t)
  await visible(page,'2 单')
  await visible(page,'可用为正 30 行 · 其中 30 行仓名含测试 · 12-15 10:30')
  await click(page,/^销售订单/)
  await visible(page,'共 2 单 · 3 行')
  assert.equal(await page.getByLabel('订单截至日期').inputValue(),today)
  await click(page,'前一天')
  await visible(page,'共 1 单 · 1 行')
  await click(page,'A')
  const amounts=page.getByRole('dialog').getByLabel('商品销售金额明细')
  for (const value of ['¥7.31','¥6.15','¥0.00']) await visible(amounts,value)
  await click(page,'按货号查库存')
  await visible(page,'库存商品0')
  await click(page,'清空筛选')
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),30)
  await click(page,'下一页')
  await visible(page,'库存商品0')
  await page.getByLabel('搜索库存').fill('0000030')
  await visible(page,'库存商品30')
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),1)
})

test('正式包 · 财务缺数不记零，不从销售明细推断应收',async t=>{
  const page=await open(t)
  await click(page,/^核对应收应付/)
  await page.getByText(/销售单不自动计作应收款/).waitFor()
  const table=page.getByRole('table',{name:'销售财务单'})
  await visible(table,'—')
  assert.equal(await table.getByText('¥0.00').count(),0)
  await click(page,'客户余额')
  await page.getByText(/尚未接入客户余额/).waitFor()
  assert.equal(await table.count(),0)
})

test('正式包 · 切到库存遇到 401 后清除客户信息并引导重新登录',async t=>{
  const page=await open(t,{expire:true})
  await visible(page,'31 行')
  await page.getByText('验收客户',{exact:true}).first().waitFor()
  await click(page,/^分仓库存/)
  await page.getByText(/登录已过期/).waitFor()
  assert.equal(await page.getByText('验收客户',{exact:true}).count(),0)
  assert.equal(await page.getByRole('link',{name:'打开正式站登录'}).getAttribute('href'),'/')
})

for(const mobile of [false,true])test('正式包 · '+(mobile?'手机':'桌面')+'搜索千川尾号，试算与对客扣点',async t=>{
  const page=await open(t,{mobile})
  async function fits(){
    const excess=await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth)
    assert.ok(excess<=1,'横向溢出 '+excess+' px')
  }
  await fits()
  await click(page,'全局搜索')
  const query=page.getByRole('searchbox',{name:'全局搜索'})
  await query.fill('0421')
  await query.press('Enter')
  assert.equal(await page.getByRole('combobox',{name:'选择投放账户'}).inputValue(),id)
  await fits()
  await click(page.getByRole('main'),'返点试算')
  // 7 x 120 x 1% + (120 - 100) x 7 x 1.5% = 10.50.
  await visible(page.locator('.rb-total'),'¥10.50')
  await page.getByLabel(/对客扣点/).fill('0.5')
  await visible(page.locator('.rb-profit'),'¥6.30')
  await fits()
})

test('正式包 · 只看正品可用为正的库存，可回查零值与缺失的锁定量',async t=>{
  const page=await open(t,{mobile:true})
  await click(page,/^分仓库存/)
  await click(page,/^可用大于 0 · 30 条/)
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),30)
  await click(page,/^可用为 0 · 1 条/)
  await visible(page,'库存商品0')
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),1)
  await click(page,'核库存')
  const detail=page.getByRole('dialog')
  assert.match(await detail.innerText(),/锁定数量\s*未提供/)
  assert.match(await detail.innerText(),/当前库存\s*0/)
  await click(page,'关闭')
  await click(page,'清空筛选')
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true)
})
