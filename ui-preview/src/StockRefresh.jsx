import React, {useEffect, useRef, useState} from 'react'
import {api,post} from './liveApi.js'
import {Button} from './ui.jsx'

const path='/api/stock-refresh'
const messages={
  queued:'已请求吉客云，等待采集任务启动。', running:'正在读取库存变化并复核活跃条码…',
  complete:'已更新库存并复核活跃条码。', partial:'已更新库存，部分锁定量未复核，请查看下方记录。',
  unverified:'已读取增量，锁定量复核失败，请检查快照时间。',
  recent:'最近一轮已读取，当前展示已有快照。', pending:'增量尚未读完，暂用上一份快照。',
  failed:'刷新未完成，请核对快照时间，稍后重试。', expired:'吉客云查询授权已到期，请联系管理员。',
  unavailable:'暂时无法确认刷新结果，请稍后重新读取。'
}
const working=s=>s==='queued'||s==='running'
const refreshable=new Set(['complete','partial','recent','unverified'])

export function useStockRefresh(active,reload) {
  const [busy,setBusy]=useState(false)
  const [note,setNote]=useState('')
  const current=useRef(0), timer=useRef(null), retry=useRef(reload)
  retry.current=reload
  // Rejoin an in-flight job on return. Only an explicit click can start a job.
  async function check(id,submit=false,watch=false) {
    try {
      const state=submit?await post(path,{}):await api(path)
      if(id!==current.current)return
      if(working(state.state)){
        setBusy(true)
        setNote(messages[state.state])
        timer.current=setTimeout(()=>check(id,false,true),2000)
        return
      }
      setBusy(false)
      if(!submit&&!watch)return
      const cached=submit&&state.retry_after>0
      const label=cached&&state.state==='complete'?'已读取最近一次结果。':messages[state.state]
      setNote((label||messages.unavailable)+(cached?' '+state.retry_after+' 秒后可再次刷新。':''))
      if(refreshable.has(state.state))retry.current()
    } catch {
      if(id!==current.current)return
      setBusy(false)
      if(submit||watch)setNote(messages.unavailable)
    }
  }
  useEffect(()=>{
    if(active&&!busy)check(++current.current)
  },[active])
  useEffect(()=>()=>{++current.current;clearTimeout(timer.current)},[])
  return {busy,note,submit(){
    setBusy(true);setNote('正在提交刷新请求…');check(++current.current,true)
  }}
}

export function StockRefresh({reload,job:{busy,note,submit}}) {
  return <div className="stock-refresh">
    <div className="row">
      <Button kind="link" onClick={reload} disabled={busy}>重新读取快照</Button>
      <Button kind="primary" disabled={busy} onClick={submit}>{busy?'刷新中…':'刷新吉客云'}</Button>
    </div>
    {note&&<div className="sub" role="status">{note}</div>}
  </div>
}
