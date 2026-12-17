import React, {useEffect, useMemo, useRef, useState} from 'react'
import qrCode from 'qrcode-generator'
import {api, post} from './liveApi.js'
import {Button, Tag} from './ui.jsx'

const endpoint='/api/employee/feishu'
const pending=['waiting','scanning','confirm']

// The single-use ticket never goes to an external image host, URL bar or browser storage.
function BindingCode({url}) {
  const path=useMemo(()=>{
    if(!url || !window.isSecureContext || !url.startsWith(location.origin+'/'))return null
    const suffix=url.slice(location.origin.length)
    if(!/^\/auth\/employee\/feishu\/start\?ticket=[A-Za-z0-9_-]{43}$/.test(suffix))return null
    const qr=qrCode(0,'M')
    qr.addData(url)
    qr.make()
    const n=qr.getModuleCount()
    let d=''
    for(let y=0;y<n;y++)for(let x=0;x<n;x++)if(qr.isDark(y,x))d+='M'+x+' '+y+'h1v1h-1z'
    return {d,size:n+8}
  },[url])
  if(!path)return <p className="ea-alert">二维码已失效，请取消后重新生成。</p>
  return <svg className="ea-qr" viewBox={'-4 -4 '+path.size+' '+path.size} shapeRendering="crispEdges"
      role="img" aria-label="飞书个人绑定二维码"><path d={path.d}/></svg>
}

export function useFeishu(active) {
  const [info,setInfo]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState('')
  const [deadline,setDeadline]=useState(0)
  const latest=useRef(null)
  async function refresh(action,extra={}) {
    latest.current?.abort()
    const controller=new AbortController()
    latest.current=controller
    const {signal}=controller
    if(action)setBusy(action)
    setError('')
    try{
      const value=action?await post(endpoint,{action,...extra},{signal}):await api(endpoint,{signal})
      if(signal.aborted)return
      // The server issues the URL only on start. Never restore it after a different challenge.
      setInfo(old=>({...value,url:action==='start'?value.url:
        value.stage==='waiting'&&old?.expires_at===value.expires_at?old?.url:null}))
      setDeadline(value.expires_in!=null?Date.now()+Math.max(0,value.expires_in)*1000:
        Number(value.expires_at||0)*1000)
    }catch(e){
      if(!signal.aborted)setError(e.message)
    }finally{
      if(!signal.aborted)setBusy('')
    }
  }
  useEffect(()=>{
    refresh()
    return ()=>latest.current?.abort()
  },[])
  useEffect(()=>{
    if(active && !busy && !error && ['waiting','scanning'].includes(info?.stage)){
      const timer=setTimeout(()=>refresh(),2200)
      return ()=>clearTimeout(timer)
    }
  },[info,busy,error,active])
  return {info,busy,error,refresh,deadline}
}

export function FeishuSettings({link,username,done}) {
  const {info,busy,error,refresh,deadline}=link
  const [unbind,setUnbind]=useState(false),[code,setCode]=useState('')
  const [now,setNow]=useState(Date.now)
  const stage=info?.stage, left=Math.max(0,Math.ceil((deadline-now)/1000))
  const inProgress=pending.includes(stage)
  useEffect(()=>{
    if(inProgress){
      const timer=setInterval(()=>setNow(Date.now()),1000)
      return ()=>clearInterval(timer)
    }
  },[inProgress])
  function perform(action) {
    const args=action==='confirm'?{confirmation:info.confirmation,match_code:code}:{}
    setCode('')
    setUnbind(false)
    refresh(action,args)
  }
  const expired=inProgress&&deadline>0&&left===0
  return <div className="stack ea-settings">
    <div className="between"><h3>{username} 的飞书账号</h3>
      {info&&<Tag tone={info.bound?'green':'gray'}>{info.bound?'已绑定':'未绑定'}</Tag>}</div>
    <p>每次发送都会重新核对你的 ERP 权限。查询结果仅发到你与应用机器人的私聊。</p>
    {error&&<div role="alert" className="ea-alert">{error} <Button kind="link" disabled={!!busy} onClick={()=>refresh()}>刷新绑定状态</Button></div>}
    {!info&&!error&&<p role="status">读取绑定状态…</p>}
    {info?.message&&info.eligible&&!inProgress&&<p role="status">{info.message}</p>}
    {info&&(
      info.bound?<div className="ea-block stack">
        <strong>飞书 · {info.name}</strong>
        {!info.can_send&&<p className="ea-alert">个人推送尚未启用，请联系管理员检查应用机器人及发送权限。</p>}
        {unbind?<><p>解除后将停止向该账号发送新消息，飞书中的历史消息仍会保留。</p>
          <div className="row"><Button disabled={!!busy} onClick={()=>setUnbind(false)}>取消</Button>
            <Button disabled={!!busy} onClick={()=>perform('unbind')}>确认解除</Button></div></>:
          <div className="row"><Button kind="primary" onClick={done}>返回查数</Button>
            <Button disabled={!!busy} onClick={()=>setUnbind(true)}>解除绑定</Button></div>}
      </div>:!info.eligible?<p className="ea-alert">请用本人独立的 ERP 员工账号登录。共享账号不能绑定个人飞书。</p>:
      !info.enabled?<div className="ea-block"><h3>需管理员完成企业接入</h3>
        <ol><li>在企业自建应用中启用机器人。</li><li>配置登录回调与应用发消息权限，发布给使用员工。</li><li>接通 ERP 后，在此处使用飞书扫码。</li></ol>
        <Button disabled={!!busy} onClick={()=>refresh()}>重新检查</Button>
      </div>:inProgress?<div className="ea-block stack">
        {expired?<p>绑定请求已过期，请重新生成二维码。</p>:<>
          {stage==='waiting'&&<><BindingCode url={info.url}/><strong>请用本人的飞书扫码，不要转发二维码。</strong></>}
          {stage==='scanning'&&<p role="status">请在手机上完成授权，页面会自动更新。</p>}
          {stage==='confirm'&&<>
            <strong>确认将 {username} 绑定到飞书 · {info.name}</strong>
            <label>输入扫码手机上显示的 6 位核对码
              <input type="text" inputMode="numeric" autoComplete="off" maxLength={6} placeholder="六位数字"
                value={code} onChange={e=>setCode(e.target.value.replace(/\D/g,''))}/></label>
            <Button kind="primary" disabled={!!busy||!info.confirmation||code.length!==6} onClick={()=>perform('confirm')}>确认绑定</Button>
          </>}
          {deadline>0&&<small>剩余 {left} 秒</small>}
        </>}
        <Button disabled={!!busy} onClick={()=>perform('cancel')}>{expired?'关闭过期请求':'取消绑定'}</Button>
      </div>:<Button kind="primary" disabled={!!busy} onClick={()=>perform('start')}>{busy==='start'?'正在生成二维码…':'扫码绑定飞书'}</Button>
    )}
  </div>
}

export function SendResult({state,check}) {
  if(!state)return null
  const labels={accepted:'飞书已受理，请在与机器人的私聊中查收。',sending:'正在等待飞书回执…',
    failed:'飞书发送失败，请核对个人绑定和应用权限。',unknown:'结果尚未确认，请先查看飞书私聊，避免重复发送。'}
  return <p className={['failed','unknown'].includes(state.status)?'ea-alert':'ea-status'} role="status">
    {state.message||labels[state.status]}
    {state.status==='unknown'&&<Button kind="link" onClick={()=>check(state.id)}>检查回执</Button>}
  </p>
}

export function useDelivery(){
  const [state,setState]=useState(null)
  const active=useRef(null)
  useEffect(()=>()=>active.current?.abort(),[])
  async function check(id,body,round=0){
    active.current?.abort()
    const controller=new AbortController()
    active.current=controller
    const {signal}=controller
    setState({id,status:'sending'})
    try{
      const data=body?await post(endpoint+'/send',{...body,request_id:id,confirm:true},{signal}):
        await api(endpoint+'/send?request_id='+encodeURIComponent(id),{signal})
      if(signal.aborted)return
      if(data.status==='sending'&&round<15){
        const timer=setTimeout(()=>check(id,null,round+1),2000)
        signal.addEventListener('abort',()=>clearTimeout(timer),{once:true})
      }else if(['accepted','failed','unknown'].includes(data.status)){
        setState({id,status:data.status,message:data.message})
      }else setState({id,status:'unknown'})
    }catch(e){
      if(signal.aborted)return
      if(body&&[400,403,404,409,422].includes(e.status))setState({id,status:'failed',message:e.message})
      else setState({id,status:'unknown'})
    }
  }
  return {state,check}
}
