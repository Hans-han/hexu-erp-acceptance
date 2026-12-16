import assert from 'node:assert/strict'
import {before,after,test} from 'node:test'
import {randomBytes} from 'node:crypto'
import {existsSync} from 'node:fs'
import {spawn} from 'node:child_process'
import {once} from 'node:events'
import {chromium} from 'playwright-core'

let server,browser,origin
const pw=randomBytes(24).toString('hex')
before(async()=>{
  const chrome='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||
    (!process.env.CI&&existsSync(chrome)?chrome:undefined)})
  server=spawn('python3',['-B','tests/workspace.py'],{stdio:['pipe','pipe','inherit']})
  server.stdin.end(pw+'\n')
  const port=await Promise.race([once(server.stdout,'data'),once(server,'exit').then(()=>{throw Error('fixture server stopped')})])
  origin='http://127.0.0.1:'+Number(port[0].toString())
})
after(async()=>{server?.kill();await browser?.close()})

const btn=(page,name)=>page.getByRole('button',{name,exact:true})
async function enter(t,name,small=false){
  const page=await browser.newPage({viewport:small?{width:390,height:844}:{width:1458,height:936},locale:'zh-CN',timezoneId:'Asia/Shanghai'})
  page.setDefaultTimeout(6000)
  const problems=[]
  t.after(async()=>{await page.close();assert.deepEqual(problems,[])})
  page.on('pageerror',e=>problems.push(e.message))
  page.on('response',r=>{if(r.status()>=400)problems.push([r.status(),r.url()])})
  await page.route('**/*',route=>{
    const url=new URL(route.request().url())
    if(url.origin!==origin || /^\/static\/(?!compact-login)/.test(url.pathname)){
      problems.push(url.pathname)
      return route.abort()
    }
    return route.continue()
  })
  await page.goto(origin+'/')
  await page.getByLabel('账号').fill(name)
  await page.getByLabel('密码').fill(pw)
  await btn(page,'登录禾序 ERP').click()
  await page.getByRole('heading',{name:'经营工作台'}).waitFor()
  assert.equal(page.url(),origin+'/')
  assert.doesNotMatch(await page.locator('body').innerText(),/完整版|演练数据/)
  return page
}
test('登录、查数、保存开团后回读、注销均使用同一工作台和实际 API',async t=>{
  const page=await enter(t,'worker')
  await btn(page,'全局搜索').click()
  await page.getByRole('searchbox',{name:'全局搜索'}).fill('0993')
  await page.keyboard.press('Enter')
  await btn(page.getByRole('main'),'返点试算').click()
  await page.getByLabel(/对客扣点/).fill('0.5')
  await page.getByText('平台返点合计').waitFor()
  await btn(page,'财务').click()
  await btn(page,'开团排期').click()
  await btn(page,'新建团次').click()
  await page.getByLabel('团次名称').fill('后退保护')
  await page.keyboard.press('Escape')
  await btn(page,'继续填写').click()
  const entry=await page.evaluate(()=>history.state.compact)
  await page.goBack()
  await btn(page,'继续填写').click()
  await page.waitForFunction(id=>history.state.compact===id,entry)
  assert.equal(await page.getByLabel('团次名称').inputValue(),'后退保护')
  const dialog=page.getByRole('dialog')
  for(const [key,val] of [['name','隔离验收'],['brand','品牌甲'],['client','客户甲']]){
    await dialog.locator('[name='+key+']').fill(val)
  }
  await btn(dialog,'保存').click()
  await page.getByText('保存成功，已重新核对团次。').waitFor()
  await btn(dialog,'返回列表').click()
  await page.reload()
  await btn(page,'开团排期').click()
  await btn(page,'隔离验收').click()
  await btn(dialog,'调整团期').click()
  await btn(dialog,'取消').click()
  await btn(dialog,'返回列表').click()
  await btn(page,'设置').click()
  assert.equal(await btn(dialog,'返点合同').count(),0)
  await btn(page,'退出登录').click()
  await page.locator('#login').waitFor()
  const response=await page.request.get(origin+'/api/session')
  assert.equal((await response.json()).authenticated,false)
})
test('手机登录普通岗位不发起广告和订单查询',async t=>{
  const page=await enter(t,'ordinary',true)
  assert.equal(await btn(page,'客户与广告').count(),0)
  await btn(page,'查看开团排期').click()
  await page.getByText('团次排期',{exact:false}).first().waitFor()
  for(const label of ['订单明细','新建团次','返点试算'])assert.equal(await btn(page,label).count(),0)
  await btn(page,'设置').click()
  await btn(page,'退出登录').click()
  await page.locator('#login').waitFor()
})
