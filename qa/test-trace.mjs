// node --test qa/test-trace.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {tracePath,traceCSV,renderWorkflow} from '../static/workflow.js';

test('query retains exact filters with URL escaping; incorrect date range rejected',()=>{
  const filters={user:' 李 四 ',q:'OP&auth=1',start:'2026-12-01',end:'2026-12-02',result:'rejected',role:'admin'};
  const url=new URL(tracePath(filters,13,true),'https://example.com');
  assert.equal(url.pathname,'/api/trace');
  assert.deepEqual(Object.fromEntries(url.searchParams),{user:'李 四',q:'OP&auth=1',start:filters.start,end:filters.end,
    result:'rejected',before:'13',export:'csv'});
  assert.throws(()=>tracePath({...filters,start:'2026-12-03'}),/结束日期/);
});

test('merges cursor pages with a single CSV header, embedded newlines and exact continuation',async()=>{
  const calls=[];
  const api=async path=>{
    calls.push(path);
    return path.includes('before=2')?
      {csv:'序号,详情\r\n1,完成',count:1,next_before:null}:
      {csv:'\uFEFF序号,详情\r\n2,"记录\n详情"\r\n',count:1,next_before:2};
  };
  const data=await traceCSV(api,{result:'pending'},null,()=>{});
  assert.equal(data.count,2);
  assert.equal(await data.blob.text(),'序号,详情\r\n2,"记录\n详情"\r\n1,完成\r\n');
  assert.deepEqual(calls,['/api/trace?result=pending&export=csv','/api/trace?result=pending&before=2&export=csv']);
  const segment=await traceCSV(api,{},null,()=>{},1);
  assert.equal(segment.before,2);
  const last=await traceCSV(api,{},segment.before,()=>{},1);
  assert.equal(last.before,null);
  assert.equal(last.count,1);
  assert.equal(await last.blob.text(),'序号,详情\r\n1,完成\r\n');
});

test('rejects repeated cursors and partial files',async()=>{
  await assert.rejects(traceCSV(async()=>({csv:'id\n2',next_before:2,count:1}),{},null,()=>{}),/分页异常/);
  await assert.rejects(traceCSV(async()=>({csv:'id',next_before:null,count:1}),{},null,()=>{}),/内容不完整/);
});

test('non-admin connections never request or display internal logs',async()=>{
  for(const role of ['finance','operations','editor','viewer']){
    const paths=[];
    const root={querySelectorAll:()=>[]};
    await renderWorkflow('connections',{role,root,esc:String,api:async path=>{
      paths.push(path);
      return {sources:[],notifications:{state:'未启用'}};
    }});
    assert.deepEqual(paths,['/api/integrations']);
    assert.doesNotMatch(root.innerHTML,/操作日志|audit-/);
  }
});
