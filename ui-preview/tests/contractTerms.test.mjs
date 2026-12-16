import assert from 'node:assert/strict'
import {test} from 'node:test'
import {contractRows,newContract,verifiedContract,product} from '../src/contractTerms.js'

const client='客户甲',ids=['19000000000000099']
const draft={account_id:ids[0],start_date:'2026-12-14',end_date:'2026-12-15',rate:'0.29',reference:'依据 123'}
const make=patch=>newContract(client,ids,{...draft,...patch})
test('合同明确选择客户全部账户或单户，费率按基点登记且不得超过 100%',()=>{
  assert.equal(make().customer_bps,29)
  assert.equal(make().account_id,ids[0])
  assert.equal(make({account_id:'',rate:'100.00'}).customer_bps,10000)
  assert.equal(make({rate:'0'}).customer_bps,0)
  for(const patch of [{rate:'100.01'},{rate:'500'},{rate:''},{rate:'-1'},{rate:'1e2'},
    {account_id:'其他'},{start_date:'2026-12-18'},{end_date:'2026-12-32'},{reference:'  '}]){
    assert.throws(()=>make(patch))
  }
})
test('拒绝串客户，回读检查新条款或作废原因',()=>{
  const row={...make(),id:1}
  const result={client,product,rows:[row]}
  assert.equal(contractRows(result,'客户乙'),null)
  assert.equal(contractRows({...result,rows:[{...row,client:'乙'}]},client),null)
  assert.equal(verifiedContract(contractRows(result,client),make()),row)
  assert.ok(!verifiedContract(result.rows,make({rate:'0'})))
  const change={action:'void',id:1,reason:'重新登记'}
  assert.ok(!verifiedContract(result.rows,change))
  assert.ok(verifiedContract([{...row,void_at:'2026-12-16',void_reason:change.reason}],change))
})
