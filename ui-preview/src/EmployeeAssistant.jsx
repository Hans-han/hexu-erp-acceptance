import React,{useEffect,useRef,useState} from 'react'
import {IconSend,IconSparkles} from '@tabler/icons-react'
import {Button,Drawer,Tabs,Tag} from './ui.jsx'
import {post,useRead} from './liveApi.js'
import {FeishuSettings,SendResult,useDelivery,useFeishu} from './EmployeeFeishu.jsx'
import {mountQueryCard} from '../../static/query-card.js'
import '../../static/query-card.css'
import './employeeAssistant.css'

const endpoint='/api/assistant'
const tabs=[['helper','对话查数'],['quick','快速查询'],['feishu','我的飞书'],['model','AI 设置']]
const secretHint='请在「AI 设置」里输入 API Key，不要放在问题或查询条件中。'
const hasSecret=(text,key)=>!!text&&((key&&text.includes(key))||/\b(?:sk-[\w-]{12,}|AIza[\w-]{16,})/.test(text))

function ModelSettings({models,model,apply,done}) {
  const [id,setId]=useState(model?.id||models[0]?.id)
  const [error,fail]=useState('')
  const input=useRef()
  const provider=models.find(m=>m.id===id)
  function change(value){
    setId(value)
    input.current.value=''
    fail('')
  }
  function setKey(){
    const value=input.current.value.trim()
    if(!provider||!(/^[!-~]{1,4096}$/).test(value)){
      fail('请粘贴有效的 API Key，不可含空格或换行。')
      return
    }
    input.current.value=''
    apply(provider,value)
    done()
  }
  return <section className="ea-settings stack">
    <div className="between"><h3>个人 API Key</h3><Tag tone={model?'green':'gray'}>{model?model.label+' · 已填写':'未填写'}</Tag></div>
    {!models.length?<div className="ea-block">
      <strong>当前账号或服务未启用云端分析</strong>
      <p>请联系管理员检查员工权限、HTTPS 和云端模型服务。仍可使用对话查数及快速查询。</p>
    </div>:<>
      <p>日常查询由 ERP 直接处理。只有在表格下单独确认分析时，才使用你的密钥调用服务商。</p>
      <label>模型服务商<select value={id} onChange={e=>change(e.target.value)}>
        {models.map(m=><option value={m.id} key={m.id}>{m.label} · {m.default_model}</option>)}
      </select></label>
      <label>API Key<input type="password" ref={input} autoComplete="off" spellCheck={false}
        autoCapitalize="none" maxLength={4096} placeholder={'粘贴 '+provider.label+' 的 API Key'}/></label>
      <small>仅本次助手窗口内有效，关闭或刷新后清空。填写时不发请求，首次分析时验证。费用由该密钥所属账户承担。</small>
      {error&&<p className="ea-alert" role="alert">{error}</p>}
      <div className="row"><Button kind="primary" onClick={setKey}>{model?'替换并返回查数':'本次使用并返回查数'}</Button>
        {model&&<Button onClick={()=>{change(id);apply(null,'')}}>清除密钥</Button>}</div>
    </>}
  </section>
}

function ResultActions({result,agent,secret,model,link,switchTab,analysisPending,setPending}) {
  const [intent,setIntent]=useState('')
  const [question,ask]=useState('分析本页数据，指出异常与下一步应核实的事项。')
  const [answer,setAnswer]=useState(null),[error,fail]=useState('')
  const {state,check}=useDelivery()
  const controller=useRef(null)
  useEffect(()=>()=>controller.current?.abort(),[])
  const {receipt,detail:{card}}=result
  const {query}=card
  const account=link.info
  const canSend=account?.bound&&account.enabled&&account.eligible&&account.can_send&&!link.error
  async function analyze(){
    if(!model||!secret.current||!question.trim()||analysisPending)return
    if(hasSecret(question,secret.current)||hasSecret(JSON.stringify(query),secret.current))return fail(secretHint)
    const {id,label,default_model}=model
    const credential=secret.current
    const ticket=new AbortController()
    controller.current=ticket
    setPending(true)
    setAnswer(null)
    fail('')
    try{
      const response=await post(endpoint,{agent,query,receipt,model:id,model_id:default_model,
        api_key:credential,confirm_self_pay:true,confirm_analysis:true,
        messages:[{role:'user',content:question.trim()}]},{signal:ticket.signal})
      if(ticket.signal.aborted)return
      if(response.model!==id || typeof response.analysis!=='string'|| !response.analysis.trim() ||
         response.analysis.includes(credential))throw Error('未获取有效的分析结果，请核对服务商记录。')
      setAnswer({label,content:response.analysis})
      setIntent('')
    }catch(e){
      if(!ticket.signal.aborted)fail(e.message)
    }finally{if(!ticket.signal.aborted)setPending(false)}
  }
  function send(){
    if(!canSend||state?.status==='sending')return
    setIntent('')
    check(crypto.randomUUID(),{agent,query,receipt})
  }
  const sendable=!state||state.status==='failed'
  if(!receipt||!card.rows?.length)return null
  return <>
    <div className="row ea-tools">
      <Button kind="soft" disabled={analysisPending} onClick={()=>{fail('');model?setIntent('analysis'):switchTab('model')}}>
        <IconSparkles size={16}/>分析本页</Button>
      <Button disabled={!sendable||analysisPending} onClick={()=>{fail('');canSend?setIntent('send'):switchTab('feishu')}}>
        <IconSend size={15}/>发到我的飞书</Button>
    </div>
    <SendResult state={state} check={check}/>
    {intent==='send'&&canSend&&<div className="ea-block stack">
      <p>发送「{card.title}」本页 {card.rows.length} 条记录到与机器人的飞书私聊，接收人 <strong>{account.name}</strong>。不含 AI 分析或密钥。</p>
      <div className="row"><Button kind="primary" onClick={send}>确认发送</Button><Button onClick={()=>setIntent('')}>取消</Button></div>
    </div>}
    {intent==='analysis'&&model&&<div className="ea-block stack">
      <label>分析问题<textarea rows="2" value={question} disabled={analysisPending} onChange={e=>ask(e.target.value)} maxLength={4000}/></label>
      <p>仅将本次问题和本页脱敏数据发给 {model.label} · {model.default_model}。问题原文会发送，请勿填写个人信息、订单号或密钥。费用由你的 API Key 账户承担。</p>
      <div className="row">
        <Button kind="primary" disabled={!question.trim()||analysisPending} onClick={analyze}>{analysisPending?'分析中…':'确认自费分析'}</Button>
        <Button disabled={analysisPending} onClick={()=>{setIntent('');fail('')}}>取消</Button>
      </div>
    </div>}
    {error&&<p className="ea-alert" role="alert">{error}</p>}
    {answer&&<section className="ea-block" aria-label="AI 分析"><strong>{answer.label} 分析 · 仅供参考</strong>
      <p className="ea-answer">{answer.content}</p></section>}
  </>
}

// Reuse the ERP card renderer. Keep pending filters separate from the signed
// query so an old page cannot be sent under a newly typed SKU or date.
function Report({initial,agent,secret,...actions}){
  const slot=useRef()
  const [current,setCurrent]=useState(initial)
  const [dirty,markDirty]=useState(false),[loading,wait]=useState(false)
  const [revision,bump]=useState(0),[analysisPending,setPending]=useState(false)
  useEffect(()=>{
    const life=new AbortController()
    const node=mountQueryCard(slot.current,initial.detail.card,{signal:life.signal,refresh:async(query,signal)=>{
      if(Object.values(query.args).some(value=>typeof value==='string'&&hasSecret(value,secret.current)))throw Error(secretHint)
      wait(true)
      try{
        const reply=await post(endpoint,{agent,query},{signal})
        if(signal.aborted)return
        if(reply.detail?.card?.version!==1||reply.tools?.[0]!==query.tool)throw Error('未获取对应的报表')
        setCurrent(reply)
        bump(n=>n+1)
        markDirty(false)
        return reply.detail.card
      }catch(e){
        if(!signal.aborted)markDirty(true)
        throw e
      }finally{if(!signal.aborted)wait(false)}
    }})
    const form=node.querySelector('form')
    for(const event of ['input','change'])form.addEventListener(event,()=>markDirty(true),{signal:life.signal})
    return ()=>{life.abort();node.remove()}
  },[initial,agent,secret])
  return <div className="ea-report">
    <div ref={slot} inert={analysisPending}/>
    {dirty&&<small role="status">查询条件已变更，请点击查询更新表格后再发送或分析。</small>}
    <div hidden={dirty||loading}><ResultActions key={revision} {...{agent,secret,analysisPending,setPending,...actions}} result={current}/></div>
  </div>
}

function Conversation({options,day,last,session,secret,model,link,switchTab}){
  const [question,type]=useState(''),[history,setHistory]=useState([])
  const [busy,wait]=useState(false),[error,fail]=useState('')
  const input=useRef(null),request=useRef(null)
  const sequence=useRef(0)
  useEffect(()=>()=>request.current?.abort(),[])
  const supported=options.agents||[]
  const canAds=supported.includes('ads')&&session.agent_feed&&options.ad_range!==false
  const canTrade=supported.includes('distribution')
  const canOrders=canTrade&&(session.agent_feed||session.role==='admin')
  const hint=!link.info||link.error?'可在「我的飞书」查看绑定状态。':
    !link.info.eligible?'绑定个人飞书需要独立的员工账号。':
    !link.info.enabled?'企业飞书应用尚未接入。':
    !link.info.bound?'在「我的飞书」扫码绑定后，可发送表格给自己。':
    !link.info.can_send?'个人推送尚未启用。':'可以发送查询结果到个人飞书。'
  const [domain,pick]=useState(canAds&&last?'ads':canTrade?'distribution':'ads')
  async function submit(raw=question,force){
    const text=raw.trim()
    if(!text||busy)return
    if(hasSecret(text,secret.current)){type('');fail(secretHint);return}
    const selected=force||(/消耗|广告|返点|千川|投放|垫款|回款/.test(text)?'ads':
      /库存|条码|货号|订单|应收|应付|经营|原单/.test(text)?'distribution':domain)
    if((selected==='ads'&&!canAds)||(selected==='distribution'&&!canTrade))return fail('当前岗位未开通此项查询。')
    const controller=new AbortController()
    request.current=controller
    pick(selected)
    wait(true)
    fail('')
    try{
      const result=await post(endpoint,{agent:selected,model:'builtin',messages:[{role:'user',content:text}]},{signal:controller.signal})
      if(controller.signal.aborted)return
      if(result.model!=='builtin'||typeof result.answer!=='string')throw Error('未获得有效的 ERP 回答。')
      const row={id:++sequence.current,text,result,agent:selected}
      setHistory(old=>[row,...old.slice(0,9)])
      type('')
    }catch(e){if(!controller.signal.aborted)fail(e.message)}
    finally{if(!controller.signal.aborted)wait(false)}
  }
  function prefill(value){
    type(value)
    input.current?.focus()
  }
  return <div className="ea-conversation stack">
    <form className="ea-entry" onSubmit={e=>{e.preventDefault();submit()}}>
      <input ref={input} aria-label="业务问题" autoComplete="off" maxLength={4000} disabled={busy} value={question}
        placeholder={'输入'+[canTrade&&'库存',canOrders&&'订单号',canAds&&'广告消耗'].filter(Boolean).join('、')+'问题'} onChange={e=>type(e.target.value)}/>
      <Button type="submit" kind="primary" disabled={busy||!question.trim()}>{busy?'查询中…':'查数'}</Button>
    </form>
    <div className="row ea-examples">
      {canTrade&&<>
        <Button kind="soft" onClick={()=>prefill('库存 ')}>查库存</Button>
        {canOrders&&<Button kind="soft" onClick={()=>prefill('订单号 ')}>查订单</Button>}
        <Button kind="soft" disabled={busy} onClick={()=>submit('分销经营汇总','distribution')}>分销汇总</Button>
      </>}
      {canAds&&<Button kind="soft" disabled={busy} onClick={()=>submit(day+' 广告消耗','ads')}>查 {day} 消耗</Button>}
    </div>
    {error&&<p className="ea-alert" role="alert">{error}</p>}
    {!history.length?<div className="ea-block"><h3>直接查询 ERP 数据</h3>
      <p>输入「库存」和货号、条码或商品名{canAds?'，也可以问「近 7 天广告消耗」':''}。在结果表中可修改条件，查数无需模型。</p>
      <p>{model?model.label+' 密钥已填写，点击「分析本页」后确认调用。':options.analysis?'需要分析时在「AI 设置」填写个人 API Key。':'当前账号或服务未启用云端分析。'}
        {hint}</p></div>:
      <div className="between"><small>本次查询 · 最新在前 · 最多保留 10 条</small>
       <Button kind="link" disabled={busy} onClick={()=>setHistory([])}>清空对话</Button></div>}
    {history.map(({id,text,result,agent})=><article key={id} className="ea-turn">
      <p className="ea-question">{text}</p>
      {result.detail?.card?.version===1?<Report initial={result} {...{agent,secret,model,link,switchTab}}/>:
        <p className="ea-answer">{result.answer}</p>}
    </article>)}
  </div>
}

export function EmployeeAssistant({initial,session,day,last,close,children}){
  const [tab,select]=useState(initial)
  const options=useRead(endpoint)
  const link=useFeishu(tab==='feishu')
  const [model,setModel]=useState(null)
  const secret=useRef('')
  useEffect(()=>()=>{secret.current=''},[])
  const enabled=window.isSecureContext&&options.data?.analysis===true&&options.data.byok===true
  const providers=enabled?options.data.models?.filter(m=>['deepseek','openai'].includes(m.id)&&m.configured===true&&m.default_model)||[]:[]
  const returnToChat=()=>select('helper')
  return <Drawer title="业务助手" className="employee-assistant" subtitle={session.username+' · 仅查询当前权限内的数据'} onClose={close}>
    <Tabs options={tabs} value={tab} onChange={select} label="助手功能"/>
    {['model','helper'].includes(tab)&&(options.loading?<p role="status">正在读取查询权限…</p>:
      options.error?<p className="ea-alert" role="alert">未能读取助手权限。<Button onClick={options.retry}>重试</Button></p>:null)}
    {tab==='feishu'&&<FeishuSettings link={link} username={session.username} done={returnToChat}/>}
    {tab==='model'&&options.data&&<ModelSettings models={providers} model={model} done={returnToChat}
      apply={(provider,value)=>{secret.current=value;setModel(provider)}}/>}
    {tab==='quick'&&children}
    {options.data&&<div hidden={tab!=='helper'}><Conversation {...{session,day,last,secret,model,link}} options={options.data} switchTab={select}/></div>}
  </Drawer>
}
