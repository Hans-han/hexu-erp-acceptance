import React from 'react'
import {createRoot} from 'react-dom/client'
import './styles.css'
import {App} from './LiveApp.jsx'
import {api} from './liveApi.js'
import {initializeAds} from './liveModel.js'
import './live.css'

const root=createRoot(document.getElementById('root'))
let ended=false
let identity=null
function message(text,login=false){
  root.render(<main className="live-start panel"><h1>禾序 ERP · 精简版</h1>
    <p role="status">{text}</p>
    {login&&<a href="/">打开正式站登录</a>}
    <button className="btn btn-primary" onClick={()=>location.reload()}>重新读取</button>
  </main>)
}
function expire(){
  if(ended)return
  ended=true
  initializeAds(null,identity?.today)
  message('登录已过期或访问权限发生变化，请重新登录。',true)
}
function allowed(s){
  return s?.authenticated===true && s.agent_feed===true && s.demo===false && !s.ad_scoped
    && ['admin','viewer'].includes(s.role) && !!s.username && /^\d{4}-\d{2}-\d{2}$/.test(s.today)
}
window.addEventListener('hexu:expired',expire)
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
async function verify(){
  if(!identity||ended||document.hidden)return
  try{
    const s=await api('/api/session')
    if(!allowed(s)||s.username!==identity.username||s.role!==identity.role||s.can_edit_groups!==identity.can_edit_groups)expire()
  }catch{expire()}
}
document.addEventListener('visibilitychange',verify)
setInterval(verify,60000)
async function start(){
  root.render(<main className="live-start panel" role="status">正在读取正式账套…</main>)
  try{
    const s=await api('/api/session')
    if(!allowed(s))return expire()
    const {username,role,today,can_edit_groups,agent_feed,can_manage_contracts}=s
    identity={username,role,today,can_edit_groups,agent_feed,can_manage_contracts}
    let error=''
    try{
      const payload=await api('/api/ui-preview/data/ads')
      if(ended)return
      initializeAds(payload,today)
    }catch(e){
      if(ended||e.status===403||e.status===401)return expire()
      initializeAds(null,today)
      error='千川日报暂时无法读取。仍可核对分销和财务。'
    }
    if(!ended)root.render(<App session={identity} adsError={error}/>)
  }catch{
    if(!ended)message('正式账套暂时无法读取，请检查网络或重新登录。',true)
  }
}
start()
