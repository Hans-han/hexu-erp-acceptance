// Run: node --test qa/test-product-sharing.mjs. No actual browser or outbound requests.
import assert from 'node:assert/strict';
import test from 'node:test';
import {readFile} from 'node:fs/promises';
const source=await readFile(new URL('../static/products.js',import.meta.url));
const {localPreview,shareApproved}=await import('data:text/javascript;base64,'+source.toString('base64'));
const page={url:'https://shop.example.com/private/order?token=secret#session',title:'茶叶',content:'产地说明'};
const image={type:'image/png',size:128,name:'private-session.png'};

test('local preview strips login URL path, query, fragment, filenames and unselected fields',async()=>{
  const preview=await localPreview({...page,cookie:'private-cookie'},[image],async()=> 'aW1hZ2U=');
  assert.equal(preview.url,'https://shop.example.com/');
  assert.equal(preview.images[0].url,preview.url);
  assert.equal(preview.content,page.content);
  assert.doesNotMatch(JSON.stringify(preview),/secret|private|session|cookie/);
});
test('invalid source, file count, size and MIME rejected before reading bytes',async()=>{
  let reads=0;
  const read=()=>{reads++;};
  await assert.rejects(localPreview({...page,url:'https://name:pwd@example.com'},[image],read));
  await assert.rejects(localPreview(page,[image,image,image],read));
  await assert.rejects(localPreview(page,[image,{...image,size:1048577}],read));
  await assert.rejects(localPreview(page,[{...image,type:'image/svg+xml'}],read));
  assert.equal(reads,0);
});
test('sharing requires approval and file support and forwards only approved PNG',async()=>{
  const attempts=[];
  const device={canShare:()=>true,share:data=>attempts.push(data)};
  const draft={snapshot:{title:'茶叶'}};
  assert.throws(()=>shareApproved(draft,image,device),/已定稿/);
  draft.approved_at='2026-12-12';
  assert.throws(()=>shareApproved(draft,image,{...device,canShare:()=>false}),/下载/);
  assert.equal(attempts.length,0);
  await shareApproved(draft,image,device);
  assert.deepEqual(attempts,[{title:'茶叶',files:[image]}]);
});
