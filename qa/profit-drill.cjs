// Synthetic history responses, with no network or persistent storage.
const {JSDOM}=require('jsdom');
const assert=require('node:assert/strict');
const {mountProfit}=require('../static/profit.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const client='甲&乙',product='巨量千川',day='2026-01-10';
const accounts=['1','2','3'].map(account_id=>({account_id,client:account_id==='1'?'其他':client,product,start_date:'2026-01-01'}));
const inputs={client,product,account_ids:['2','3'],start:day,end:day,ref_start:'2026-01-01',ref_end:'2026-01-01',
  quality_bps:500,first_bps:1000,target_bps:1500,customer_bps:50};
const period={days:1,spend:10000,average:10000,missing:0};
const saved={id:21,inputs,period,reference:period,scope_ids:['2','3'],source_hash:'source',complete:true,
  actor:'财务',created_at:day,material:38,growth:0,increment:0,total:38,customer:50,profit:-12,stale:true};
const link={client,snapshot:'21',date:day};

function mount({params=link,rows=[saved],load,tabState={}}={}){
  const {window}=new JSDOM('<main></main>');
  global.document=window.document;
  global.FormData=window.FormData;
  const root=document.querySelector('main'),q=s=>root.querySelector(s),calls=[];
  const api=async(path,{body})=>{
    calls.push({path,body});
    if(body)return {...saved,stale:false,id:undefined};
    return load?load(path):{rows};
  };
  mountProfit(root,{api,root,params:new URLSearchParams(params),role:'finance',tabState,
    signal:new AbortController().signal,esc:String,money:String},accounts,day);
  return {q,f:q('form').elements,calls,tabState,change:(field,value,type='change')=>{
    field.value=value;field.dispatchEvent(new window.Event(type,{bubbles:true}));
  }};
}

(async()=>{
  const originals=Array.from({length:20},(_,n)=>({...saved,id:41-n}));
  const {q,f,calls}=mount({rows:[...originals,saved]});
  await tick();
  assert.deepEqual(calls,[{path:'/api/ads/profits?'+new URLSearchParams({client,snapshot:'21'}),body:undefined}]);
  assert.equal(f.client.value,client);
  assert.equal(q('[data-history]').value,'20');
  assert.match(q('[data-selected]').textContent,/#21.*待重算/);
  assert.match(q('[data-output]').textContent,/2、3/);
  assert.equal(f.coverage.value,'subset');
  assert(q('[data-save]').hidden);
  q('form').requestSubmit();
  await tick();
  assert.equal(calls.length,2);
  assert.equal(calls[1].path,'/api/ads/profit-preview');
  assert.deepEqual(calls[1].body,inputs);
  assert(!q('[data-save]').hidden);
  console.log('older snapshot and explicit recalculation ok');

  for(const [flag,label] of [[{overlap:true,stale:false},/重叠/],[{unresolved:2},/待复核/]]){
    const view=mount({rows:[{...saved,...flag}]});
    await tick();
    assert.match(view.q('[data-selected]').textContent,label);
    assert.equal(view.calls.length,1);
  }
  const selected=mount({params:{client}});
  await tick();
  assert.equal(selected.f.client.value,client);
  assert(!selected.calls[0].path.includes('snapshot'));
  assert.equal(selected.q('[data-history]').value,'');
  selected.change(selected.q('[data-history]'),'0');
  assert.equal(selected.f.coverage.value,'subset');
  console.log('client selection and status ok');

  const broad={...saved,inputs:{...inputs,account_ids:undefined,account_id:''}};
  const all=mount({rows:[broad]});
  await tick();
  assert.equal(all.f.coverage.value,'all');
  assert(!all.q('[type=submit]').disabled);
  const legacy=mount({rows:[{...broad,source_hash:undefined}]});
  await tick();
  assert.equal(legacy.f.coverage.value,'');
  assert(legacy.q('[type=submit]').disabled);
  for(const replacement of [{account_ids:['2','gone']},{account_id:'gone'},
                            {product:'已下线'},{account_id:''}]){
    const row={...saved,scope_ids:['2'],inputs:{...inputs,account_ids:undefined,...replacement}};
    const view=mount({rows:[row]});
    await tick();
    assert.match(view.q('[data-output]').textContent,/#21/);
    assert.match(view.q('[data-message]').textContent,/原核算范围已变化/);
    assert.equal(view.f.coverage.value,'');
    assert(view.q('[type=submit]').disabled);
  }
  for(const bad of [{params:{client:'未知'}},{params:{snapshot:'21'}},{rows:[{...saved,inputs:{...inputs,client:'其他'}}]},
                    {load:async()=>{throw Error('不存在');}}]){
    const view=mount(bad);
    await tick();
    assert(!view.q('[data-message]').hidden);
    assert(view.q('[type=submit]').disabled);
    assert(view.q('[data-selected]').hidden);
  }
  console.log('unknown client, unavailable scope and missing snapshot ok');

  for(const field of ['quality_bps','client']){
    let release;
    const view=mount({load:path=>path.includes('snapshot')?new Promise(resolve=>{release=resolve;}):{rows:[]}});
    view.change(view.f[field],field==='client'?'其他':'19',field==='client'?'change':'input');
    release({rows:[saved]});
    await tick();
    assert.equal(view.f[field].value,field==='client'?'其他':'19');
    assert(view.q('[data-selected]').hidden);
    assert.equal(view.q('[data-history]').value,'');
    const remount=mount({tabState:view.tabState});
    await tick();
    assert.equal(remount.f[field].value,view.f[field].value);
    assert(!remount.calls[0].path.includes('snapshot'));
  }
  console.log('delayed responses and tab drafts ok');
})();
