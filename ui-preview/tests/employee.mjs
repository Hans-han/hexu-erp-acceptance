// Run against the built preview in a fresh, offline browser context for each workflow.
import assert from 'node:assert/strict'
import {existsSync} from 'node:fs'
import {after, before, test} from 'node:test'
import {chromium} from 'playwright-core'

const entry = 'http://127.0.0.1/api/ui-preview/'
const policy = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
const systemChrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
let browser

before(async () => {
  const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ||
    (!process.env.CI && existsSync(systemChrome) ? systemChrome : undefined)
  browser = await chromium.launch({executablePath, headless: true})
})
after(async () => browser?.close())

const button = (scope, name) => scope.getByRole('button', {name, exact: typeof name === 'string'})
const click = (scope, name) => button(scope, name).click()
const visible = (scope, text) => scope.getByText(text, {exact:true}).waitFor()
const account = page => page.getByRole('combobox', {name:'选择投放账户'})
const side = page => page.getByRole('complementary', {name:'主导航'})

async function openPreview(t, mobile = false) {
  const context = await browser.newContext({
    viewport: mobile ? {width:390, height:844} : {width:1440, height:900},
    locale: 'zh-CN', timezoneId: 'Asia/Shanghai', serviceWorkers: 'block',
    isMobile: mobile, hasTouch: mobile
  })
  const errors = []
  t.after(async () => {
    await context.close()
    assert.deepEqual(errors, [], '页面异常或请求了预览目录以外的资源')
  })
  // No server, sign-in or production data: fulfill only the HTML and its local JS/CSS assets.
  await context.route('**/*', route => {
    const request = route.request()
    const url = request.url()
    const asset = url === entry ? 'index.html' : url.slice(entry.length)
    if (request.method() !== 'GET' || !url.startsWith(entry) ||
        !/^(index\.html|assets\/[\w-]+\.(js|css))$/.test(asset)) {
      errors.push('禁止的请求 ' + new URL(url).pathname)
      return route.abort()
    }
    return route.fulfill({path: 'web/' + asset, headers:{'Content-Security-Policy':policy}})
  })
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  page.on('pageerror', e => errors.push(e.message))
  page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()) })
  await page.goto(entry)
  await page.getByRole('heading', {name:'经营工作台'}).waitFor()
  return page
}

async function search3128(page) {
  await click(page, '全局搜索')
  const field = page.getByRole('searchbox', {name:'全局搜索'})
  await field.fill('3128')
  await field.press('Enter')
  assert.equal(await account(page).inputValue(), '8800000000003128')
}

test('开页无客户时先选择，切换账户后返回，常用试算仍跟随 3128', async t => {
  const page = await openPreview(t)
  await click(side(page), /^返点试算/)
  await page.getByRole('dialog', {name:'选择客户或账户'}).waitFor()
  await page.keyboard.press('Escape')
  await search3128(page)
  await account(page).selectOption('8800000000006142')
  assert.equal(await account(page).inputValue(), '8800000000006142')
  await page.goBack()
  await page.locator('select[aria-label="选择投放账户"] option[value="8800000000003128"]:checked').waitFor({state:'attached'})
  await click(side(page), /^返点试算/)
  assert.equal(await account(page).inputValue(), '8800000000003128')
  await visible(page.locator('.rb-total'), '¥3,091.67')
  await page.getByLabel(/对客扣点/).fill('0.5')
  await visible(page.locator('.rb-profit'), '¥1,166.67')
})

test('单日试算后从首页重进七日，汇总、明细和月度核对一致', async t => {
  const page = await openPreview(t)
  const main = page.getByRole('main')
  await search3128(page)
  await click(main, '返点试算')
  await click(main, '调整周期')
  await page.getByLabel('激励期开始').fill('2026-12-14')
  await click(page, '应用周期')
  await visible(main, '激励期 · 1 天')
  await click(side(page), '工作台')
  const row = main.getByRole('row').filter({hasText:'山野研究所'})
  await visible(row, '¥86,933.64')
  await visible(row, '¥6,558.92')
  await click(row, '返点')
  assert.equal(await account(page).inputValue(), '')
  await visible(main, '激励期 · 7 天')
  await visible(main.locator('.rb-total'), '¥6,558.92')
  await click(main, '日耗明细')
  const totals = main.locator('.ax-totals')
  await visible(totals, '¥86,933.64')
  await visible(totals, '¥1,183,638.32')
  await click(main, '月度核对')
  await visible(totals, '¥1,183,638.32')
  await visible(totals, '¥6,558.92')
  assert.equal(await main.locator('.ax-records tbody tr').count(), 14)
})

test('账户对应的客户随财务和分销切换，清空客户筛选保留截至日', async t => {
  const page = await openPreview(t)
  const main = page.getByRole('main')
  await search3128(page)
  await click(side(page), '财务')
  const ledger = main.getByRole('table').locator('tbody')
  assert.match(await ledger.innerText(), /山野研究所/)
  assert.doesNotMatch(await ledger.innerText(), /有间好物/)
  await click(side(page), '分销')
  await click(main, '订单明细')
  await button(main, '清除订单客户筛选 山野研究所').waitFor()
  const date = main.getByLabel('订单截至日期')
  assert.equal(await date.inputValue(), '2026-12-14')
  await main.getByText(/^共 19 单 ·/).waitFor()
  await date.fill('2026-12-13')
  await main.getByText(/^共 16 单 ·/).waitFor()
  await click(main, '清空筛选')
  await visible(main, '共 48 单 · 有效 43 单 · 已取消 5 单')
  assert.equal(await date.inputValue(), '2026-12-13')
})

test('两个订单入口截至 12 月 13 日均 48 单，财务改期后全局保留', async t => {
  const page = await openPreview(t)
  const main = page.getByRole('main')
  const checkOrders = async () => {
    await visible(main, '共 48 单 · 有效 43 单 · 已取消 5 单')
    assert.equal(await main.getByLabel('订单截至日期').inputValue(), '2026-12-13')
  }
  await click(main, '前一天')
  const metric = button(main, /订单总数/)
  await visible(metric, '48')
  await metric.click()
  await checkOrders()
  await click(side(page), '工作台')
  await click(side(page), '分销')
  await click(main, '订单明细')
  await checkOrders()
  await click(side(page), '财务')
  const date = page.getByLabel('财务截至日期')
  assert.equal(await date.inputValue(), '2026-12-13')
  await date.fill('2026-12-12')
  await click(main, '品牌应付')
  assert.equal(await date.inputValue(), '2026-12-12')
  await click(side(page), '工作台')
  assert.equal(await main.getByLabel('业务日期').inputValue(), '2026-12-12')
  await click(side(page), '财务')
  assert.equal(await date.inputValue(), '2026-12-12')
})

test('从应收明细查单，逐层清除订单和客户筛选，不改变财务截至日', async t => {
  const page = await openPreview(t)
  const main = page.getByRole('main')
  const dialog = page.getByRole('dialog')
  await click(side(page), '财务')
  await click(main, '前一天')
  assert.equal(await main.getByLabel('财务截至日期').inputValue(), '2026-12-13')
  await click(main, '山野研究所 YS-1201 明细')
  await click(dialog, '查看客户销售依据')
  await visible(dialog, '16 单')
  await click(dialog, /XS26121371/)
  await main.getByText(/^共 1 单 ·/).waitFor()
  await button(main, 'XS26121371').waitFor()
  await click(main, '清空筛选')
  await main.getByText(/^共 16 单 ·/).waitFor()
  await button(main, '清除订单客户筛选 山野研究所').waitFor()
  assert.equal(await main.getByLabel('订单截至日期').inputValue(), '2026-12-13')
  await click(main, '清空筛选')
  await visible(main, '共 48 单 · 有效 43 单 · 已取消 5 单')
  assert.equal(await main.getByLabel('订单截至日期').inputValue(), '2026-12-13')
})

async function openDrafts(t, first, second) {
  const page = await openPreview(t)
  await click(side(page), '分销')
  const main = page.getByRole('main')
  const dialog = page.getByRole('dialog')
  const plans = main.locator('.hx-plan-line')
  const conflict = dialog.locator('.hx-conflict')
  async function draft(name, qty) {
    await main.getByRole('searchbox', {name:/搜索商品名/}).fill('HX-2604')
    await click(main.getByRole('row').filter({hasText:'HX-2604'}), '核库存')
    const carry = button(dialog, '带入团次草稿')
    assert.ok(await carry.isDisabled(), '未选仓库时禁止带入')
    await click(dialog, /杭州一仓.*38 件/)
    const quantity = dialog.getByLabel('计划件数', {exact:true})
    await quantity.fill('39')
    assert.ok(await carry.isDisabled(), '单仓只有 38 件')
    await quantity.fill(String(qty))
    await carry.click()
    await dialog.getByLabel('团次名称').fill(name)
    if (name === '乙团') {
      assert.match(await conflict.innerText(), new RegExp('超出 ' + (first + second - 38) + ' 件'))
      assert.match(await conflict.innerText(), /甲团/)
    }
    await click(dialog, '保存草稿')
    await button(plans, new RegExp(name)).waitFor()
  }
  await draft('甲团', first)
  await draft('乙团', second)
  return {page, main, dialog, plans, conflict}
}

test('选仓后草稿冲突可见，首团锁定后拒绝超量并回读余量', async t => {
  const {dialog, plans, conflict} = await openDrafts(t, 30, 20)
  await click(plans, /甲团/)
  await click(dialog, '模拟确认')
  await button(plans, /甲团.*已模拟锁定/).waitFor()
  await click(plans, /乙团/)
  assert.match(await conflict.innerText(), /可用 8 件，超出 12 件/)
  const confirm = button(dialog, '模拟确认')
  assert.ok(await confirm.isDisabled())
  await dialog.getByLabel('HX-2604 杭州一仓计划件数').fill('8')
  await confirm.click()
  await click(plans, /乙团.*已模拟锁定/)
  await visible(dialog, '当前可用 0 件')
})

test('先锁乙团，甲团只转移 7 件缺口，确认后首页和商品搜索同步扣减', async t => {
  const {page, main, dialog, plans, conflict} = await openDrafts(t, 35, 10)
  await click(plans, /乙团/)
  await click(dialog, '模拟确认')
  await button(plans, /乙团.*已模拟锁定/).waitFor()
  await click(plans, /甲团/)
  assert.match(await conflict.innerText(), /可用 28 件，超出 7 件/)
  const confirm = button(dialog, '模拟确认')
  assert.ok(await confirm.isDisabled())
  await click(dialog, '转至宁波二仓 7 件')
  assert.equal(await dialog.getByLabel('HX-2604 杭州一仓计划件数').inputValue(), '28')
  assert.equal(await dialog.getByLabel('HX-2604 宁波二仓计划件数').inputValue(), '7')
  // Moving stock between draft lines must keep both warehouses untouched until confirmation.
  await visible(dialog, '杭州一仓 · 可用 28 件')
  await visible(dialog, '宁波二仓 · 可用 14 件')
  await confirm.click()
  await button(plans, /甲团.*已模拟锁定/).waitFor()
  await click(side(page), '工作台')
  assert.match(await button(main, /当前可用库存/).locator('strong').innerText(), /^5,133\s*件$/)
  await click(page, '全局搜索')
  await dialog.getByRole('searchbox', {name:'全局搜索'}).fill('HX-2604')
  await button(dialog, /HX-2604.*可用 7 件/).waitFor()
})

test('手机搜索、试算、分销及订单可操作，页面没有横向溢出', async t => {
  const page = await openPreview(t, true)
  const main = page.getByRole('main')
  const nav = page.getByRole('navigation', {name:'主导航'})
  async function fits(section) {
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    assert.ok(extra <= 1, section + ' 横向溢出 ' + extra + ' px')
  }
  await fits('工作台')
  await search3128(page)
  await fits('日耗')
  await button(main, '返点试算').tap()
  await page.getByLabel(/对客扣点/).fill('0.5')
  await visible(main.locator('.rb-profit'), '¥1,166.67')
  await fits('试算')
  await button(nav, '分销').tap()
  await main.getByRole('heading', {name:'选品参考'}).waitFor()
  await fits('开团')
  await button(main, '订单明细').tap()
  await main.getByLabel('订单截至日期').waitFor()
  await fits('订单')
})

test('跨客户不继承扣点，返回后顶部搜索、周期页签和七天指标各自正确', async t => {
  const page=await openPreview(t)
  const main=page.getByRole('main')
  await search3128(page)
  await click(main,'返点试算')
  const fee=main.getByLabel(/对客扣点/)
  await fee.fill('0.5')
  await click(main,'调整周期')
  await page.getByLabel('激励期开始').fill('2026-12-14')
  await click(page,'应用周期')
  await click(main,'月度核对')
  await click(main,'返点试算')
  await visible(main,'激励期 · 1 天')
  await click(main,'月度核对')
  await click(main,'试算返点')
  await visible(main,'激励期 · 7 天')
  await visible(main.locator('.rb-total'),'¥3,091.67')
  const client=page.getByLabel('选择客户',{exact:true})
  await client.selectOption({label:'有间好物'})
  assert.equal(await account(page).inputValue(),'')
  assert.equal(await fee.inputValue(),'')
  await page.goBack()
  await main.locator('option[value="8800000000003128"]:checked').waitFor({state:'attached'})
  await click(page,'全局搜索')
  const field=page.getByRole('searchbox',{name:'全局搜索'})
  await field.fill('返点')
  await click(page.getByRole('dialog'),/返点试算.*山野研究所.*3128/)
  await visible(main.locator('.rb-profit'),'¥1,166.67')
  await click(side(page),'工作台')
  await click(main,/七天返点.*3,091.67/)
  assert.equal(await account(page).inputValue(),'8800000000003128')
  await visible(main.locator('.rb-total'),'¥3,091.67')
})

test('过早日期不误报逾期，核对新户只展示两种方案',async t=>{
  const page=await openPreview(t)
  const main=page.getByRole('main')
  await click(main,/核对新户返点/)
  await visible(main.locator('.rb-total'),'两种试算')
  await visible(main,'不计增速奖励')
  await visible(main,'计满增速奖励')
  await click(side(page),'工作台')
  const date=main.getByLabel('业务日期')
  await date.fill('2026-12-10')
  await main.getByText('12/10',{exact:true}).first().waitFor()
  assert.equal(await button(main,/跟进逾期应收/).count(),0)
  await click(main,'后一天')
  await click(main,/跟进逾期应收.*3,280.00/)
  assert.equal(await main.getByLabel('财务截至日期').inputValue(),'2026-12-11')
  await visible(main,'YS-1201')
  await click(main,'客户资金')
  assert.equal(await main.getByRole('columnheader',{name:'获批授信'}).count(),0)
})
