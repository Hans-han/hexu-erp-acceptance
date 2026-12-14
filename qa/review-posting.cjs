const {JSDOM}=require('jsdom');
const assert=require('node:assert/strict');
const {renderReconcile}=require('../static/reconcile.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));

async function check(mode){
  const {window:w}=new JSDOM('<main></main>',{url:'https://example.org'});
  global.sessionStorage=w.sessionStorage;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  const root=w.document.querySelector('main'),q=selector=>root.querySelector(selector);
  const day='2026-12-01',advertiser_id='100';
  const row={day,advertiser_id,customer:'甲',cost_cents:12000,ledger_cents:10000,eligible_cents:8800,
    effective_cents:10000,ledger_version:3,version:1,needs_review:true,history:[],postings:[]};
  const writes=[];
  const api=async(path,{body})=>{
    if(!body){
      assert.equal(path,'/api/reconcile?day='+day);
      return {demo:mode==='demo',editable:true,can_post:mode!=='denied',day,
        rows:structuredClone([row,{...row,advertiser_id:'1009'}])};
    }
    assert.equal(path,'/api/reconcile/post-review');
    writes.push(body);
    if(mode==='pending'){
      row.pending_approval=17;
      throw Object.assign(Error('双审'),{pending_approval:17});
    }
    if(mode==='stale'&&writes.length===1){
      row.ledger_version++;
      throw Object.assign(Error('版本冲突'),{status:409});
    }
    row.needs_review=false;
    row.ledger_version++;
    row.eligible_cents=body.eligible_cents;
    row.postings.push({actor:'乙',reason:body.reason,time:day,cost_cents:10000,eligible_cents:8000,ledger_version:row.ledger_version});
    return {ok:true,version:1,ledger_version:row.ledger_version,cost_cents:10000,eligible_cents:8000};
  };
  await renderReconcile({root,api,esc:String,money:String,signal:new AbortController().signal,
    params:new URLSearchParams({day,account:advertiser_id}),toast:()=>{}});
  assert.equal(q('tbody').rows.length,1);
  if(['denied','demo'].includes(mode)){assert(!q('[data-op=post]'));return;}
  q('[data-op=post]').click();
  assert.equal(q('[name=amount]').value,'');
  q('[name=reason]').value='报表复核';
  q('[name=amount]').value='100.01';
  q('form').requestSubmit();
  assert.equal(writes.length,0);
  q('[name=amount]').value='80';
  q('form').requestSubmit();
  q('form').requestSubmit();
  await tick();
  assert.equal(writes.length,1);
  assert.deepEqual(writes[0],{day,advertiser_id,expected_version:1,ledger_version:3,cost_cents:10000,eligible_cents:8000,reason:'报表复核'});
  if(mode==='stale'){
    assert(q('[type=submit]').disabled);
    q('[data-compare]').click();await tick();
    assert.equal(q('[name=amount]').value,'80');
    assert.equal(q('[name=reason]').value,'报表复核');
    q('form').requestSubmit();await tick();
    assert.equal(writes[1].ledger_version,4);
  }
  assert(!q('[data-op=post]'));
  if(mode==='pending')assert.match(q('tbody').textContent,/审批中 #17/);
  else{
    q('[data-op=history]').click();
    assert.match(q('dialog').textContent,/报表复核/);
  }
}
(async()=>{
  for(const mode of ['demo','denied','ok','pending','stale']){
    await check(mode);
    console.log(mode,'ok');
  }
})();
