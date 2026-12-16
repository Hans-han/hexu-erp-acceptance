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
async function open(t,{mobile=false,expire=false,read=fixture}={}){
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
      const json=read(pathname,searchParams)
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

test('正式包 · 账户转出和转入后首页、月度和日耗跳转沿用同一客户与范围',async t=>{
  const page=await open(t,{read(path,params){
    if(path==='/api/session')return {...fixture(path,params),today:'2026-12-02'}
    if(path==='/api/ui-preview/data/ads')return {source:'qianchuan_agent',days:{
      '2026-12-01':[['1','甲固定','100','甲公司',10000,false],['2','转户号','100','甲公司',90000,false],['3','乙固定','200','乙公司',5000,false]],
      '2026-12-02':[['1','甲固定','100','甲公司',12000,false],['2','转户号','200','乙公司',10000,false],['3','乙固定','200','乙公司',5000,false]]
    }}
    return fixture(path,params)
  }})
  const company=page.locator('.summary-table tbody tr').filter({hasText:'甲公司'})
  assert.match(await company.innerText(),/88\.0%[\s\S]*1,120\.00/)
  assert.equal(await company.getByLabel('下降').count(),1)
  await click(company,'日耗')
  await click(page,'月度核对')
  const total=page.locator('.ax-totals strong').first()
  const first=page.locator('.ax-records tbody tr').filter({hasText:'12/01'})
  assert.equal(await total.innerText(),'¥1,120.00')
  assert.equal(await first.locator('b').first().innerText(),'¥1,000.00')
  assert.match(await first.innerText(),/900\.00/)
  await click(first,'查日耗')
  assert.equal(await total.innerText(),'¥1,000.00')
  await page.goBack()
  await click(page,'仅比较当前账户')
  assert.equal(await total.innerText(),'¥220.00')
  await click(first,'查日耗')
  assert.equal(await total.innerText(),'¥100.00')
  await click(page,'按每日归属')
  assert.equal(await total.innerText(),'¥1,000.00')
  await page.getByLabel('选择客户').selectOption('200')
  assert.equal(await total.innerText(),'¥50.00')
  assert.doesNotMatch(await first.innerText(),/900\.00/)
})

test('正式包 · 换码仍查原库存，单位冲突停止匹配，未绑定需主动搜索',async t=>{
  const binding={ownerId:'811',warehouseId:'999',skuId:'121',quantityId:'201',unitName:'件'}
  const row={...binding,goodsName:'商品甲',warehouseName:'东仓',skuBarcode:'BETA',useQuantity:4,currentQuantity:4}
  const other={...row,skuId:'122',quantityId:'202',goodsName:'商品乙',skuBarcode:'ALPHA',useQuantity:80,currentQuantity:80}
  const item={sku:'ALPHA',name:'商品甲',warehouse:'东仓',jackyun_binding:binding}
  const page=await open(t,{read(path,params){
    if(path==='/api/trade/groups')return {rows:[{code:'G1',name:'验收团',client:'甲',brand:'品牌',status:'进行中',
      starts_at:'2026-12-01 00:00:00',ends_at:'2026-12-20 23:59:59',sales:0,orders:0,items:[item]}]}
    if(path==='/api/trade/stock')return {jackyun:{...snapshot,kind:'inventory',rows:[row,other],
      hot_check:{state:'failed',attempted_at:snapshot.observed_at,total_barcodes:2,checked_barcodes:0,verified_ids:[],reason:'定向查询失败'}}}
    return fixture(path,params)
  }})
  async function lookup(label){
    await click(page,'开团排期')
    await click(page,'验收团')
    await click(page,label)
    await page.getByText(/锁定量复核失败/).first().waitFor()
  }
  await lookup('核对绑定库存')
  const rows=page.locator('.lt-inventory tbody tr')
  assert.equal(await rows.count(),1)
  assert.match(await rows.innerText(),/商品甲[\s\S]*东仓/)
  assert.equal((await rows.locator('td').nth(4).innerText()).trim(),'4')
  await page.getByText(/条码已变化/).waitFor()
  await click(page,'核库存')
  await page.locator('dialog').getByText(/本轮未核实锁定量/).waitFor()
  await click(page,'返回列表')
  row.unitName='箱'
  await lookup('核对绑定库存')
  await page.getByText(/库存单位已变化/).waitFor()
  assert.equal(await rows.count(),0)
  assert.equal(await page.getByText('按原 SKU 搜索').count(),0)
  item.jackyun_binding=null
  await lookup('按 SKU 查库存')
  assert.equal(await rows.count(),0)
  await click(page,'按原 SKU 搜索')
  await visible(page,'商品乙')
  assert.equal(await page.getByLabel('搜索库存').inputValue(),'ALPHA')
})

test('正式包 · 财务采集待续查只显示上一次完整快照及时间',async t=>{
  const page=await open(t,{read(path,params){
    const res=fixture(path,params)
    return params.get('view')==='finance' && params.get('kind')==='sales'
      ? {...res,sync_error:'pending',attempted_at:'2026-12-15 11:00:00'} : res
  }})
  await click(page,/^核对应收应付/)
  await page.getByRole('alert').filter({hasText:/下轮继续采集/}).waitFor()
  await page.getByText(/上次成功同步于 2026-12-15 10:31:00/).waitFor()
  assert.match(await page.getByRole('table',{name:'销售财务单'}).locator('tbody tr td').nth(1).innerText(),/^BILL-1\s*2026-12-15$/)
})
