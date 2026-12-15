import test from 'node:test'
import assert from 'node:assert/strict'
import { adDirectory } from '../src/adDirectory.js'
import { clients, spend, shift } from '../src/model.js'
import { idsOf, cost, growth, mtd } from '../src/reporting.js'

const DAY = '2026-12-14'

test('activeOnly on 2026-12-14 keeps full client totals while matched tracks active account for 南风茶事', () => {
  const nanfeng = clients.find(c => c.name === '南风茶事')
  assert.ok(nanfeng, '南风茶事 should exist in clients')
  assert.equal(nanfeng.accounts.length, 2)

  const activeAccount = nanfeng.accounts.find(a => spend(a.id, DAY) > 0)
  const inactiveAccount = nanfeng.accounts.find(a => spend(a.id, DAY) === 0)
  assert.ok(activeAccount, '南风茶事 should have 1 active account on 2026-12-14')
  assert.ok(inactiveAccount, '南风茶事 should have 1 zero-spend account on 2026-12-14')

  const { rows, companies } = adDirectory(DAY, '', true)
  assert.ok(rows.every(r => spend(r.id, DAY) > 0))
  assert.ok(rows.some(r => r.id === activeAccount.id))
  assert.ok(!rows.some(r => r.id === inactiveAccount.id))

  const entry = companies.find(c => c.id === nanfeng.id)
  assert.ok(entry)
  assert.equal(entry.accounts.length, 2)
  assert.equal(entry.matches.length, 1)
  assert.equal(entry.matches[0].id, activeAccount.id)
  assert.equal(entry.matches[0].client.id, nanfeng.id)

  const prevDay = shift(DAY, -1)
  const allIds = idsOf(nanfeng)
  const activeIds = [activeAccount.id]

  assert.equal(entry.full.month, 35914337)
  assert.equal(entry.matched.month, 25345418)
  assert.equal(entry.full.today, cost(allIds, DAY))
  assert.equal(entry.matched.today, cost(activeIds, DAY))
  assert.equal(entry.full.change, growth(entry.full.today, cost(allIds, prevDay)))
  assert.equal(entry.matched.change, growth(entry.matched.today, cost(activeIds, prevDay)))
})

test('single keyword search matches case- and whitespace-insensitively without shrinking full totals', () => {
  const nanfeng = clients.find(c => c.name === '南风茶事')
  const activeAccount = nanfeng.accounts.find(a => spend(a.id, DAY) > 0)
  const inactiveAccount = nanfeng.accounts.find(a => spend(a.id, DAY) === 0)

  const byAccountId = adDirectory(DAY, `  ${activeAccount.id.toUpperCase()}  `, false)
  assert.equal(byAccountId.rows.length, 1)
  assert.equal(byAccountId.companies.length, 1)
  assert.equal(byAccountId.companies[0].id, nanfeng.id)
  assert.equal(byAccountId.companies[0].matches.length, 1)
  assert.equal(byAccountId.companies[0].matches[0].id, activeAccount.id)
  assert.equal(byAccountId.companies[0].full.month, 35914337)
  assert.equal(byAccountId.companies[0].matched.month, 25345418)

  const byClientName = adDirectory(DAY, ' 南风 茶事 ', false)
  assert.equal(byClientName.companies.length, 1)
  assert.equal(byClientName.companies[0].matches.length, 2)
  assert.deepEqual(byClientName.companies[0].matched, byClientName.companies[0].full)
  assert.equal(byClientName.companies[0].full.month, 35914337)

  const inactiveWithActiveOnly = adDirectory(DAY, inactiveAccount.id, true)
  assert.deepEqual(inactiveWithActiveOnly, { rows: [], companies: [] })
})

test('unmatched query returns empty rows and companies', () => {
  const res = adDirectory(DAY, '完全不存在的关键词_NO_MATCH_999', false)
  assert.deepEqual(res, { rows: [], companies: [] })

  const activeRes = adDirectory(DAY, '完全不存在的关键词_NO_MATCH_999', true)
  assert.deepEqual(activeRes, { rows: [], companies: [] })
})

test('three-account client with 2 of 3 matched computes full vs matched accurately', () => {
  const realAccounts = clients.flatMap(c => c.accounts)
  assert.ok(realAccounts.length >= 3)
  const [a0, a1, a2] = realAccounts

  const customSource = [
    {
      id: 'c-three',
      name: '三户测试客户',
      accounts: [
        { id: a0.id, name: '星火搜索主户' },
        { id: a1.id, name: '星火信息流户' },
        { id: a2.id, name: '常规备用账户' },
      ],
    },
  ]

  const { rows, companies } = adDirectory(DAY, '星火', false, customSource)
  assert.equal(rows.length, 2)
  assert.equal(companies.length, 1)

  const c = companies[0]
  assert.equal(c.accounts.length, 3)
  assert.deepEqual(c.matches.map(a => a.id), [a0.id, a1.id])
  assert.ok(c.matches.every(a => a.client === customSource[0]))

  const prevDay = shift(DAY, -1)
  const allIds = [a0.id, a1.id, a2.id]
  const matchedIds = [a0.id, a1.id]

  assert.equal(c.full.today, cost(allIds, DAY))
  assert.equal(c.full.change, growth(c.full.today, cost(allIds, prevDay)))
  assert.equal(c.full.month, mtd(allIds, DAY))

  assert.equal(c.matched.today, cost(matchedIds, DAY))
  assert.equal(c.matched.change, growth(c.matched.today, cost(matchedIds, prevDay)))
  assert.equal(c.matched.month, mtd(matchedIds, DAY))
})

test('sorts companies by full.today descending, preserves nulls last, and does not mutate source', () => {
  const nanfeng = clients.find(c => c.name === '南风茶事')
  const activeAccount = nanfeng.accounts.find(a => spend(a.id, DAY) > 0)
  const inactiveAccount = nanfeng.accounts.find(a => spend(a.id, DAY) === 0)

  const source = Object.freeze([
    Object.freeze({
      id: 'c-null',
      name: '缺数客户',
      accounts: Object.freeze([Object.freeze({ id: 'missing-account-id', name: '缺失账户' })]),
    }),
    Object.freeze({
      id: 'c-zero',
      name: '零耗客户',
      accounts: Object.freeze([Object.freeze({ id: inactiveAccount.id, name: '零耗账户' })]),
    }),
    Object.freeze({
      id: 'c-high',
      name: '高耗客户',
      accounts: Object.freeze([Object.freeze({ id: activeAccount.id, name: '活跃账户' })]),
    }),
  ])

  const before = JSON.stringify(source)
  const { companies, rows } = adDirectory(DAY, '', false, source)

  assert.equal(JSON.stringify(source), before)
  assert.equal(rows.length, 3)
  assert.deepEqual(companies.map(c => c.id), ['c-high', 'c-zero', 'c-null'])
  assert.ok(companies[0].full.today > 0)
  assert.equal(companies[1].full.today, 0)
  assert.deepEqual(companies[2].full, { today: null, change: null, month: null })
  assert.deepEqual(companies[2].matched, { today: null, change: null, month: null })
  assert.equal('matches' in source[0], false)
  assert.equal('client' in source[0].accounts[0], false)
})
