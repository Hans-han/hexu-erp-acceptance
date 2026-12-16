// Exercise the compact distribution workspace against isolated read/write responses.
// A test-only entrypoint lets us check non-advertising roles without loading company data.
import assert from 'node:assert/strict'
import {before,after,test} from 'node:test'
import {existsSync} from 'node:fs'
import {build} from 'vite'
import {chromium} from 'playwright-core'

let browser
const origin='http://127.0.0.1'
const prefix='/api/ui-preview/'
const assets=new Map()
before(async()=>{
  const bundle=await build({logLevel:'warn',build:{write:false},plugins:[{
    name:'isolated-distribution',enforce:'pre',
    load(id){
      if(!id.endsWith('/src/main.jsx'))return
      return `
        import React from 'react'
        import {createRoot} from 'react-dom/client'
        import './styles.css'
        import {LiveTrade} from './LiveTrade.jsx'
        import {bindSession} from './liveApi.js'
        bindSession('only-in-this-test')
        function Workspace(){
          const [route,go]=React.useState(window.fixture.route)
          const {session}=window.fixture
          return <LiveTrade route={route} go={go} day={session.today} session={session}/>
        }
        createRoot(document.getElementById('root')).render(<Workspace/>)
      `
    }
  }]})
  for(const asset of bundle.output)assets.set(prefix+asset.fileName,asset.code||asset.source)
  const chrome='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||
    (!process.env.CI&&existsSync(chrome)?chrome:undefined)})
})
after(async()=>await browser?.close())

const binding={quantityId:'100',ownerId:'123',warehouseId:'321',skuId:'9007199254740993',unitName:'包'}
const row={...binding,warehouseName:'东仓',ownerName:'品牌甲',goodsNo:'00219',skuBarcode:'00235',goodsName:'纸巾',useQuantity:12}
const today='2026-12-17'

async function open(t,session,route={}){
  const page=await browser.newPage({viewport:{width:390,height:844},locale:'zh-CN',timezoneId:'Asia/Shanghai'})
  const errors=[],posts=[],groups=[]
  t.after(async()=>{await page.close();assert.deepEqual(errors,[])})
  await page.addInitScript(options=>{window.fixture=options},{session:{...session,today},route})
  page.setDefaultTimeout(4000)
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',async request=>{
    const req=request.request()
    const {origin:host,pathname}=new URL(req.url())
    if(host!==origin)throw new Error('禁止外部请求')
    if(assets.has(pathname)){
      const contentType=pathname.endsWith('.css')?'text/css':pathname.endsWith('.js')?'text/javascript':'text/html'
      return request.fulfill({contentType,body:assets.get(pathname),headers:{
        'Content-Security-Policy':"default-src 'none'; connect-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; form-action 'none'"}})
    }
    if(req.method()==='GET'){
      if(pathname==='/api/trade/groups')return request.fulfill({json:{rows:groups}})
      if(pathname==='/api/trade/stock')return request.fulfill({json:{jackyun:{kind:'inventory',rows:[row]}}})
      if(pathname==='/api/trade/orders'&&session.agent_feed)return request.fulfill({json:{state:'ready',rows:[]}})
    }
    if(req.method()==='POST'){
      assert.equal(req.headers()['x-csrf-token'],'only-in-this-test')
      const data=req.postDataJSON()
      posts.push({pathname,data})
      const mapped=item=>({...item,owner:'品牌甲'})
      if(pathname==='/api/trade/groups'){
        groups.push({...data,ar_node:1,ap_node:1,items:data.items.map(mapped),orders:0,sales:0})
        return request.fulfill({json:{code:data.code}})
      }
      if(pathname==='/api/trade/window'){
        if(data.starts_at.startsWith('2026-11'))return request.fulfill({status:400,json:{error:'该月已关账'}})
        Object.assign(groups[0],data)
        return request.fulfill({json:data})
      }
      if(pathname==='/api/trade/items'){
        groups[0].items.push(mapped(data))
        return request.fulfill({json:{sku:data.sku}})
      }
    }
    errors.push(req.method()+' '+pathname)
    return request.abort()
  })
  await page.goto(origin+prefix+'index.html')
  const button=name=>page.getByRole('button',{name,exact:true})
  const click=name=>button(name).click()
  const fill=(name,v)=>page.locator('dialog [name="'+name+'"]').fill(v)
  await button('开团前查库存').waitFor()
  return {page,posts,button,click,fill}
}

test('只读岗位仅可试算。未授权订单的岗位不能触发订单查询或选品',async t=>{
  const {page,posts,button,click}=await open(t,{role:'viewer',agent_feed:false},{view:'orders'})
  assert.equal(await button('订单明细').count(),0)
  assert.equal(await button('新建团次').count(),0)
  await click('开团前查库存')
  await click('试算')
  await page.getByLabel('计划量',{exact:false}).fill('15')
  await page.getByText('缺 3 包').waitFor()
  await click('返回排期')
  await click('商品与库存')
  await click('核库存')
  assert.equal(await button('按货号查销售明细').count(),0)
  assert.equal(posts.length,0)
})

test('获授权账号在本页取消、新建、绑定库存、添加手工 SKU、关账驳回及调整后核对',async t=>{
  const {page,posts,click,fill}=await open(t,{role:'viewer',agent_feed:true,can_edit_groups:true})
  await click('新建团次')
  await click('取消')
  assert.equal(posts.length,0)
  await click('新建团次')
  for(const [k,v] of Object.entries({code:'GR1',name:'活动团',client:'客户甲',brand:'品牌甲'}))await fill(k,v)
  await page.getByLabel('同时添加首个商品').check()
  await page.getByLabel('搜索吉客云商品').fill('00219')
  await page.keyboard.press('Enter')
  assert.equal(posts.length,0)
  await click('选用')
  await fill('cost','1.90')
  await fill('supply','2.999')
  await click('保存')
  await page.getByText(/最多两位小数/).waitFor()
  assert.equal(posts.length,0)
  await fill('supply','2.99')
  await click('保存')
  const verified=()=>page.getByText(/保存成功，已重新核对/).waitFor()
  await verified()
  assert.deepEqual(posts[0].data.items[0].jackyun_binding,binding)
  assert.equal(posts[0].data.items[0].supply_cents,299)
  await click('添加商品')
  await click('选用')
  await fill('sku','manual')
  await fill('supply','1')
  await fill('cost','0')
  await click('保存')
  await verified()
  assert.equal(posts[1].data.group_code,'GR1')
  assert.ok(!('jackyun_binding' in posts[1].data))
  await click('调整团期')
  await fill('starts_at','2026-11-01T10:00')
  await click('保存')
  await page.getByText('该月已关账').waitFor()
  await fill('starts_at','2026-12-17T09:30')
  await click('保存')
  await verified()
  assert.equal(posts.length,4)
  assert.equal(posts[3].data.starts_at,'2026-12-17T09:30:00')
  assert.equal(page.url(),origin+prefix+'index.html')
})
