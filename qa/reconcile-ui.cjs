const {JSDOM}=require('jsdom');
const assert=require('assert/strict');
const {matches}=require('../static/reconcile-search.js');
const target={advertiser_id:'900719925474099301',advertiser_name:'青木小店',customer:'青木有限公司'};
assert(matches(target,'账户ＩＤ：９００ ７１９-９２５ ４７４ ０９９ ３０１'));
assert(matches(target,'青 木小 店')&&matches(target,'青木有限')&&matches(target,'99301'));
assert(!matches(target,'--')&&!matches(target,'900719925474099300'));
assert(!matches(target,'900','900'));
const {renderReconcile}=require('../static/reconcile.js');
const delay=()=>new Promise(r=>setImmediate(r));
(async()=>{
for(let mode of ['demo','ok','conflict','network','denied']){
const {window:w}=new JSDOM('<main></main>',{url:'https://example.org'});
global.sessionStorage=w.sessionStorage;
w.HTMLDialogElement.prototype.showModal=function(){this.open=true};
w.HTMLDialogElement.prototype.close=function(){this.open=false};
let root=w.document.querySelector('main'),q=s=>root.querySelector(s),log=[],rows=[1,2].map(n=>({day:'2026-12-01',advertiser_id:'qc'+n,customer:'name',ledger_cents:10000,cost_cents:10000,version:0,effective_cents:10000,history:[]}));
const api=async(path,{body})=>{
if(path==='/api/reconcile?directory=1')return {demo:mode==='demo',accounts:rows.map(({advertiser_id,customer,day})=>({advertiser_id,customer,latest_day:day}))};
log.push(body);
if(!body)return {demo:mode==='demo',editable:mode!=='denied',day:rows[0].day,rows:structuredClone(rows)};
if(log.length===2&&['conflict','network'].includes(mode)){
  if(mode==='conflict'){rows[0].version=1; rows[0].effective_cents=11000;}
  throw Object.assign(Error('recheck'),{status:mode==='conflict'?409:undefined});
}
assert.equal(body.expected_version,rows[0].version);
return {change:{version:body.expected_version+1,after_cents:body.cost_cents,before_cents:rows[0].effective_cents,actor:'tester',reason:body.reason,time:'12:00'}};
};
await renderReconcile({root,api,esc:String,money:String,signal:new AbortController().signal,toast:()=>{}});
if(mode==='denied'){assert(!q('[data-amount]'));assert(!q('[data-op=edit]'));console.log(mode,'ok');continue;}
const second=q('tr:last-child td:nth-child(3)');
q('[data-amount]').dispatchEvent(new w.MouseEvent('dblclick',{bubbles:true}));
assert(q('dialog').open);
q('[name=amount]').value='123.22';
q('[name=amount]').dispatchEvent(new w.KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
assert.equal(w.document.activeElement,q('[name=reason]'));
q('[name=reason]').value='reviewed';
const save=async()=>{q('[name=reason]').dispatchEvent(new w.KeyboardEvent('keydown',{key:'s',ctrlKey:true,bubbles:true}));await delay();};
await save();
if(['network','conflict'].includes(mode)){
  assert.equal(q('[data-compare]').hidden,false);
  assert.equal(q('[type=submit]').disabled,true);
  q('[data-compare]').click();await delay();
  assert.equal(q('[name=reason]').value,'reviewed');
  assert.equal(q('[name=amount]').value,'123.22');
  assert.equal(log.length,3);
  await save();
}else {assert.equal(log.length,mode==='demo'?1:2);assert.equal(second,q('tr:last-child td:nth-child(3)'));}
assert(!q('dialog').open);
assert.equal(q('[data-amount] b').textContent,'12322');
assert.equal(w.document.activeElement,q('[data-op=edit]'));
q('[data-op=history]').click();
assert.match(q('dialog').textContent,/reviewed/);
q('[data-close]').click();
if(mode==='demo'){
  q('[data-status]').value='different'; q('[data-status]').onchange();
  q('[data-op=edit]').click();q('[data-restore]').click();q('[name=reason]').value='restore';await save();
  assert.equal(q('tbody').rows.length,0);assert.equal(w.document.activeElement,q('[data-status]'));
}
console.log(mode,'ok');
}
})();
