const NS='http://www.w3.org/2000/svg';
const ISO=/^\d{4}-\d{2}-\d{2}$/;
const numFmt=new Intl.NumberFormat('zh-CN');
const yuanFmt=new Intl.NumberFormat('zh-CN',{style:'currency',currency:'CNY',currencyDisplay:'narrowSymbol',minimumFractionDigits:2,maximumFractionDigits:2});
const isNum=v=>typeof v==='number'&&Number.isFinite(v);
const fmtCents=v=>isNum(v)?yuanFmt.format(v/100):'—';
const fmtVal=(v,t)=>t==='cents'?fmtCents(v):t==='number'?(isNum(v)?numFmt.format(v):v??'—'):(v==null||v===''?'—':String(v));
const fmtPt=(v,u)=>!isNum(v)?'未知':u==='元'?fmtCents(v):numFmt.format(v)+(u?' '+u:'');
function fmtAx(v){
  const abs=Math.abs(v);
  const [scale,suffix]=abs>=1e12?[1e12,'万亿']:abs>=1e8?[1e8,'亿']:abs>=1e4?[1e4,'万']:[1,''];
  return scale===1?numFmt.format(v):Number((v/scale).toPrecision(3))+suffix;
}
const todayISO=()=>new Date(Date.now()+8*3600e3).toISOString().slice(0,10);

function shiftDate(iso,days){
  if(!ISO.test(iso))return '';
  const [y,m,d]=iso.split('-').map(Number);
  return new Date(Date.UTC(y,m-1,d+days)).toISOString().slice(0,10);
}
function diffDays(a,b){
  if(!ISO.test(a)||!ISO.test(b))return NaN;
  const [y1,m1,d1]=a.split('-').map(Number);
  const [y2,m2,d2]=b.split('-').map(Number);
  return Math.round((Date.UTC(y2,m2-1,d2)-Date.UTC(y1,m1-1,d1))/86400e3);
}
function el(tag,cls,text){
  const n=document.createElement(tag);
  if(cls)n.className=cls;
  if(text!=null)n.textContent=String(text);
  return n;
}
function sv(tag,attrs,text){
  const n=document.createElementNS(NS,tag);
  for(const [k,v] of Object.entries(attrs||{}))if(v!=null)n.setAttribute(k,String(v));
  if(text!=null)n.textContent=String(text);
  return n;
}
function niceTicks(lo,hi){
  const span=hi-lo||3;
  const mag=10**Math.floor(Math.log10(span/3));
  const step=[1,2,2.5,5,10].map(n=>n*mag).find(n=>n>=span/3)||mag*10;
  const lower=Math.floor(lo/step)*step;
  const upper=Math.ceil(hi/step)*step||(lo<0?0:step*3);
  const ticks=[];
  const count=Math.round((upper-lower)/step);
  for(let i=0;i<=count;i++)ticks.push(Number((lower+i*step).toPrecision(12)));
  return {lower,upper,ticks};
}
function shortLbl(s,maxLen=7){
  const t=String(s??'');
  if(ISO.test(t))return t.slice(5).replace('-','/');
  return t.length>maxLen?t.slice(0,maxLen-1)+'…':t;
}

export function mountQueryCard(parent,initialCard,{refresh,signal}={}){
  if(!parent||!initialCard||typeof initialCard!=='object'||signal?.aborted)return;
  const st={
    card:initialCard,
    committedArgs:{...(initialCard.query?.args||{})},
    offset:Math.max(0,Number(initialCard.query?.offset)||0),
    busy:false,
    seq:0,
    ctrl:null,
    activePt:-1,
    dlg:null,
    inputs:new Map(),
    filterSig:''
  };

  const root=el('section','hx-qc');
  const head=el('div','hx-qc-head');
  const titleWrap=el('div','hx-qc-title-wrap');
  const titleEl=el('strong','hx-qc-title');
  const srcEl=el('span','hx-qc-src');
  const expandBtn=el('button','hx-qc-expand','展开');
  expandBtn.type='button';
  expandBtn.setAttribute('aria-label','展开全表与图表');
  titleWrap.append(titleEl,srcEl);
  head.append(titleWrap,expandBtn);

  const noteEl=el('p','hx-qc-note');
  const holder=el('div','hx-qc-holder');
  holder.hidden=true;
  const holderMsg=el('span','','已在宽屏弹窗中展开');
  const holderBtn=el('button','hx-qc-pgbtn','返回卡片');
  holderBtn.type='button';
  holder.append(holderMsg,holderBtn);

  const main=el('div','hx-qc-main');
  const form=el('form','hx-qc-form');
  form.noValidate=true;
  const fieldsEl=el('div','hx-qc-fields');
  const fbar=el('div','hx-qc-fbar');
  const quickEl=el('div','hx-qc-quick');
  quickEl.setAttribute('role','group');
  quickEl.setAttribute('aria-label','快捷日期');
  const btn1d=el('button','hx-qc-chip','单日');
  btn1d.type='button';
  const btn7d=el('button','hx-qc-chip','近7天');
  btn7d.type='button';
  const latest=el('button','hx-qc-chip','最近有数据');
  latest.type='button';
  quickEl.append(btn1d,btn7d,latest);
  const submitBtn=el('button','hx-qc-btn','查询');
  submitBtn.type='submit';
  fbar.append(quickEl,submitBtn);
  form.append(fieldsEl,fbar);

  const errEl=el('p','hx-qc-err');
  errEl.setAttribute('role','alert');
  errEl.hidden=true;

  const metricsEl=el('div','hx-qc-metrics');
  const chartEl=el('div','hx-qc-chart');
  const tblWrap=el('div','hx-qc-tbl-wrap');
  tblWrap.tabIndex=0;
  tblWrap.setAttribute('role','region');
  tblWrap.setAttribute('aria-label','明细表格');
  const pagerEl=el('div','hx-qc-pager');

  main.append(form,errEl,noteEl,metricsEl,chartEl,tblWrap,pagerEl);
  root.append(head,holder,main);
  parent.append(root);

  const setErr=msg=>{
    errEl.textContent=msg||'';
    errEl.hidden=!msg;
  };

  function syncQuick(){
    const hasD=st.inputs.has('date'),hasS=st.inputs.has('start');
    latest.hidden=!st.card.latest;
    quickEl.hidden=!(hasD&&hasS);
    if(quickEl.hidden)return;
    const d=st.inputs.get('date').value;
    const s=st.inputs.get('start').value;
    btn1d.setAttribute('aria-pressed',String(Boolean(d&&(!s||s===d))));
    btn7d.setAttribute('aria-pressed',String(Boolean(d&&s&&diffDays(s,d)===6)));
  }

  function syncBusy(){
    main.setAttribute('aria-busy',String(st.busy));
    submitBtn.disabled=st.busy;
    submitBtn.textContent=st.busy?'查询中…':st.inputs.size?'查询':'刷新';
    btn1d.disabled=btn7d.disabled=latest.disabled=st.busy;
    for(const ctrl of st.inputs.values())ctrl.disabled=st.busy;
    for(const b of pagerEl.querySelectorAll('button')){
      if(st.busy)b.disabled=true;
    }
    if(!st.busy)renderPager();
  }

  function buildFilters(){
    const filters=Array.isArray(st.card.filters)?st.card.filters:[];
    const sig=JSON.stringify(filters);
    if(sig===st.filterSig){
      fieldsEl.hidden=!filters.length;
      for(const [key,ctrl] of st.inputs)ctrl.value=st.committedArgs[key]??'';
      syncQuick();
      return;
    }
    st.inputs.clear();
    fieldsEl.replaceChildren();
    const baseArgs=st.card.query?.args||{};
    for(const f of filters){
      if(!f||!f.key)continue;
      const lbl=el('label','hx-qc-field');
      lbl.append(el('span','hx-qc-lbl',f.label||f.key));
      let ctrl;
      if(f.type==='select'){
        ctrl=document.createElement('select');
        const opts=Array.isArray(f.options)?f.options:[];
        if(!f.required&&!opts.some(o=>String(Array.isArray(o)?o[0]:o)==='')){
          const o=document.createElement('option');
          o.value='';o.textContent='全部';
          ctrl.append(o);
        }
        for(const item of opts){
          const [v,t]=Array.isArray(item)?item:[item,item];
          const o=document.createElement('option');
          o.value=v==null?'':String(v);
          o.textContent=t==null?'':String(t);
          ctrl.append(o);
        }
      }else{
        ctrl=document.createElement('input');
        ctrl.type=f.type==='date'?'date':'text';
        ctrl.autocomplete='off';
        ctrl.spellcheck=false;
        if(f.type!=='date')ctrl.placeholder='输入'+(f.label||f.key);
      }
      if(f.required)ctrl.required=true;
      ctrl.name=f.key;
      const initVal=baseArgs[f.key]??'';
      const strVal=initVal==null?'':String(initVal);
      if(f.type==='select'&&![...ctrl.options].some(o=>o.value===strVal)){
        const fb=baseArgs[f.key]??'';
        ctrl.value=[...ctrl.options].some(o=>o.value===String(fb))?String(fb):'';
      }else ctrl.value=strVal;
      ctrl.addEventListener('input',syncQuick);
      ctrl.addEventListener('change',syncQuick);
      lbl.append(ctrl);
      fieldsEl.append(lbl);
      st.inputs.set(f.key,ctrl);
    }
    fieldsEl.hidden=!filters.length;
    submitBtn.textContent=filters.length?'查询':'刷新';
    st.filterSig=sig;
    syncQuick();
  }

  function readArgs(){
    const base=st.card.query?.args||{};
    const args={};
    for(const [k,v] of Object.entries(base)){
      if(v!==undefined&&v!==null&&v!=='')args[k]=v;
    }
    const filters=Array.isArray(st.card.filters)?st.card.filters:[];
    for(const f of filters){
      const ctrl=st.inputs.get(f.key);
      if(!ctrl)continue;
      const val=ctrl.value.trim();
      if(f.required&&!val){
        setErr('请填写'+(f.label||f.key));
        ctrl.focus();
        return null;
      }
      if(val==='')delete args[f.key];
      else if(f.key==='order_id'){
        if(!/^[0-9]+$/.test(val)||!Number.isSafeInteger(Number(val))||!Number(val)){
          setErr('请填写有效的订单行 ID');return null;
        }
        args[f.key]=Number(val);
      }else args[f.key]=val;
    }
    if(args.balance_date&&args.balance_date<args.date){
      setErr('余额截止日期不能早于消耗日期');
      st.inputs.get('balance_date')?.focus();
      return null;
    }
    if(args.start&&args.date&&args.start>args.date){
      setErr('开始日期不能晚于截止日期');
      st.inputs.get('start')?.focus();
      return null;
    }
    return args;
  }

  function renderMetrics(){
    const metrics=Array.isArray(st.card.metrics)?st.card.metrics:[];
    metricsEl.replaceChildren();
    metricsEl.hidden=!metrics.length;
    for(const item of metrics){
      if(!Array.isArray(item))continue;
      const box=el('div','hx-qc-kpi');
      box.append(el('span','',item[0]??''),el('strong','',item[1]==null||item[1]===''?'—':String(item[1])));
      metricsEl.append(box);
    }
  }

  function renderChart(){
    const chart=st.card.chart;
    chartEl.replaceChildren();
    if(!chart||!Array.isArray(chart.points)||!chart.points.length){
      chartEl.hidden=true;
      return;
    }
    chartEl.hidden=false;
    const pts=chart.points;
    const unit=chart.unit||'';
    const raw=pts.map(p=>(Array.isArray(p)&&isNum(p[1]))?p[1]:null);
    const vals=raw.map(v=>v===null?null:(unit==='元'?v/100:v));
    const known=vals.filter(v=>v!==null);

    const headRow=el('div','hx-qc-chead');
    const lbl=el('span','hx-qc-clbl',(chart.label||'趋势')+(unit?'（'+unit+'）':''));
    const readout=el('span','hx-qc-readout');
    readout.setAttribute('aria-live','polite');
    headRow.append(lbl,readout);
    chartEl.append(headRow);

    if(!known.length){
      readout.textContent='暂无有效数值';
      chartEl.append(el('div','hx-qc-empty','当前图表区间内无有效数值'));
      return;
    }

    if(st.activePt<0||st.activePt>=pts.length){
      let last=vals.length-1;
      while(last>0&&vals[last]===null)last--;
      st.activePt=last;
    }

    const modal=Boolean(st.dlg)&&window.innerWidth>=650;
    const W=modal?680:304,H=modal?204:134;
    const pad=modal?{l:52,r:14,t:12,b:24}:{l:40,r:8,t:10,b:22};
    const lo=Math.min(0,...known),hi=Math.max(0,...known);
    const {lower,upper,ticks}=niceTicks(lo,hi);
    pad.l=Math.max(pad.l,10+Math.max(...ticks.map(v=>fmtAx(v).length))*7);
    const pW=W-pad.l-pad.r,pH=H-pad.t-pad.b;
    const y=v=>pad.t+((upper-v)/(upper-lower||1))*pH;
    const y0=y(0);

    const svg=sv('svg',{viewBox:`0 0 ${W} ${H}`,class:'hx-qc-svg',role:'img','aria-label':(chart.label||'趋势图')+'，可用点击或左右方向键查看数值'});
    for(const tk of ticks){
      const py=y(tk);
      svg.append(sv('line',{x1:pad.l,x2:W-pad.r,y1:py,y2:py,class:tk===0?'hx-qc-zero-line':'hx-qc-grid'}));
      svg.append(sv('text',{x:pad.l-5,y:py+3,'text-anchor':'end',class:'hx-qc-ax'},fmtAx(tk)));
    }

    const barMode=pts.length<=14;
    const slotW=pW/pts.length;
    const cx=i=>barMode?pad.l+(i+0.5)*slotW:pad.l+(pts.length===1?pW/2:(i/(pts.length-1))*pW);

    const selW=barMode?slotW:Math.max(10,slotW);
    const selRect=sv('rect',{x:pad.l,y:pad.t,width:selW,height:pH,rx:3,class:'hx-qc-sel'});
    svg.append(selRect);

    if(barMode){
      const bw=Math.min(modal?30:22,Math.max(5,slotW*0.56));
      for(let i=0;i<pts.length;i++){
        const v=vals[i],x=cx(i);
        if(v===null){
          svg.append(sv('circle',{cx:x,cy:y0,r:2.2,class:'hx-qc-gap'}));
        }else if(v===0){
          svg.append(sv('rect',{x:x-bw/2,y:y0-1.5,width:bw,height:3,rx:1.5,class:'hx-qc-bar hx-qc-zero'}));
        }else{
          const py=y(v),top=Math.min(y0,py),h=Math.max(2,Math.abs(y0-py));
          svg.append(sv('rect',{x:x-bw/2,y:top,width:bw,height:h,rx:2,class:v<0?'hx-qc-bar hx-qc-neg':'hx-qc-bar'}));
        }
      }
    }else{
      let seg=[];
      const segs=[];
      for(let i=0;i<vals.length;i++){
        if(vals[i]===null){if(seg.length)segs.push(seg);seg=[];}
        else seg.push([cx(i),y(vals[i])]);
      }
      if(seg.length)segs.push(seg);
      for(const s of segs){
        if(s.length>1){
          svg.append(sv('path',{d:s.map(([a,b],k)=>(k?'L':'M')+a.toFixed(1)+' '+b.toFixed(1)).join(' '),class:'hx-qc-line'}));
        }
      }
      for(let i=0;i<vals.length;i++){
        const v=vals[i],x=cx(i);
        if(v===null)svg.append(sv('circle',{cx:x,cy:y0,r:2.3,class:'hx-qc-gap'}));
        else svg.append(sv('circle',{cx:x,cy:y(v),r:modal?3.4:2.6,class:v<0?'hx-qc-dot hx-qc-neg':'hx-qc-dot'}));
      }
    }

    const maxTicks=modal?8:5;
    const xTicks=new Set(Array.from({length:Math.min(maxTicks,pts.length)},(_,k)=>Math.round(k*(pts.length-1)/Math.max(1,Math.min(maxTicks,pts.length)-1))));
    for(const i of xTicks){
      const anchor=barMode?'middle':i===0?'start':i===pts.length-1?'end':'middle';
      svg.append(sv('text',{x:cx(i),y:H-5,'text-anchor':anchor,class:'hx-qc-ax'},shortLbl(pts[i][0],modal?10:6)));
    }

    const hits=[];
    function selectPt(idx,focusIt){
      st.activePt=idx;
      const ptLabel=String(pts[idx]?.[0]??'');
      readout.textContent=ptLabel+' · '+fmtPt(raw[idx],unit);
      const sx=barMode?pad.l+idx*slotW:Math.min(W-pad.r-selW,Math.max(pad.l,cx(idx)-selW/2));
      selRect.setAttribute('x',String(sx));
      hits.forEach((h,k)=>{
        h.setAttribute('tabindex',k===idx?'0':'-1');
        h.setAttribute('aria-pressed',String(k===idx));
      });
      if(focusIt)hits[idx]?.focus();
    }

    for(let i=0;i<pts.length;i++){
      const ptLabel=String(pts[i]?.[0]??'');
      const hx=barMode?pad.l+i*slotW:Math.min(W-pad.r-selW,Math.max(pad.l,cx(i)-selW/2));
      const hit=sv('rect',{
        x:hx,y:pad.t,width:selW,height:pH,class:'hx-qc-hit',
        role:'button',tabindex:i===st.activePt?'0':'-1',
        'aria-label':ptLabel+' '+fmtPt(raw[i],unit),
        'aria-pressed':String(i===st.activePt)
      });
      hit.addEventListener('click',()=>selectPt(i,false));
      hit.addEventListener('keydown',e=>{
        let next=null;
        if(e.key==='ArrowRight')next=(i+1)%pts.length;
        else if(e.key==='ArrowLeft')next=(i-1+pts.length)%pts.length;
        else if(e.key==='Home')next=0;
        else if(e.key==='End')next=pts.length-1;
        else if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();selectPt(i,false);return;}
        if(next!==null){e.preventDefault();e.stopPropagation();selectPt(next,true);}
      });
      hits.push(hit);
      svg.append(hit);
    }

    selectPt(st.activePt,false);
    chartEl.append(svg);
  }

  function renderTable(){
    const cols=Array.isArray(st.card.columns)?st.card.columns:[];
    const rows=Array.isArray(st.card.rows)?st.card.rows:[];
    tblWrap.replaceChildren();
    if(!cols.length&&!rows.length){
      tblWrap.append(el('div','hx-qc-empty','当前条件下暂无记录，可调整参数后查询'));
      return;
    }
    const tbl=el('table','hx-qc-tbl');
    const thead=document.createElement('thead');
    const hr=document.createElement('tr');
    for(const c of cols){
      const th=el('th',c.type==='cents'||c.type==='number'?'num':'',c.label||c.key);
      th.scope='col';
      hr.append(th);
    }
    thead.append(hr);
    const tbody=document.createElement('tbody');
    for(const r of rows){
      const tr=document.createElement('tr');
      for(const c of cols){
        const raw=r?.[c.key];
        const numeric=c.type==='cents'||c.type==='number';
        const neg=numeric&&Number(raw)<0;
        const td=el('td',(numeric?'num':'txt')+(neg?' neg':''),fmtVal(raw,c.type));
        if(!numeric&&raw!=null&&raw!=='')td.title=String(raw);
        tr.append(td);
      }
      tbody.append(tr);
    }
    tbl.append(thead,tbody);
    tblWrap.append(tbl);
    if(!rows.length)tblWrap.append(el('div','hx-qc-empty','当前条件下暂无记录，可调整参数后查询'));
  }

  function renderPager(){
    const known=st.card.total!=null;
    const total=Math.max(0,Number(st.card.total)||0);
    const limit=Math.max(1,Number(st.card.limit)||8);
    const offset=st.offset;
    const pages=Math.max(1,Math.ceil(total/limit));
    const page=Math.floor(offset/limit)+1;
    pagerEl.replaceChildren();
    pagerEl.append(el('span','',!known?'第 '+page+' 页 · 本页 '+st.card.rows.length+' 条':total?`第 ${page} / ${pages} 页 · 共 ${numFmt.format(total)} 条`:'共 0 条'));
    if(total>limit||offset>0||st.card.has_more){
      const act=el('div','hx-qc-pgact');
      const prev=el('button','hx-qc-pgbtn','上一页');
      const next=el('button','hx-qc-pgbtn','下一页');
      prev.type=next.type='button';
      prev.disabled=st.busy||offset<=0;
      next.disabled=st.busy||(known?offset+limit>=total:!st.card.has_more);
      prev.onclick=()=>runRefresh({...st.committedArgs},Math.max(0,offset-limit));
      next.onclick=()=>runRefresh({...st.committedArgs},offset+limit);
      act.append(prev,next);
      pagerEl.append(act);
    }
  }

  function renderCardData(){
    titleEl.textContent=st.card.title||'查询结果';
    srcEl.textContent=st.card.source||'';
    srcEl.hidden=!st.card.source;
    noteEl.textContent=st.card.note||'';
    noteEl.hidden=!st.card.note;
    if(st.dlg){
      const dTitle=st.dlg.querySelector('.hx-qc-dlg-top .hx-qc-title');
      const dSrc=st.dlg.querySelector('.hx-qc-dlg-top .hx-qc-src');
      if(dTitle)dTitle.textContent=titleEl.textContent;
      if(dSrc){dSrc.textContent=srcEl.textContent;dSrc.hidden=srcEl.hidden;}
    }
    buildFilters();
    renderMetrics();
    renderChart();
    renderTable();
    renderPager();
  }

  async function runRefresh(args,offset){
    if(signal?.aborted||!root.isConnected)return;
    if(typeof refresh!=='function'){
      setErr('当前暂不支持重新查询');
      return;
    }
    const seq=++st.seq;
    st.ctrl?.abort();
    const ctrl=new AbortController();
    st.ctrl=ctrl;
    const onAbort=()=>ctrl.abort();
    signal?.addEventListener('abort',onAbort,{once:true});
    st.busy=true;
    setErr('');
    syncBusy();
    try{
      const query={tool:st.card.query?.tool||'',args,offset};
      const next=await refresh(query,ctrl.signal);
      if(seq!==st.seq||signal?.aborted||ctrl.signal.aborted||!root.isConnected)return;
      if(!next||typeof next!=='object')throw new Error('返回数据格式异常');
      st.card=next;
      st.activePt=-1;
      st.committedArgs={...(next.query?.args||args)};
      st.offset=Math.max(0,Number(next.query?.offset??offset)||0);
      renderCardData();
    }catch(err){
      if(seq!==st.seq||signal?.aborted||ctrl.signal.aborted||!root.isConnected)return;
      setErr((err?.message||'查询失败')+'。下方保留上次结果。');
    }finally{
      signal?.removeEventListener('abort',onAbort);
      if(st.ctrl===ctrl)st.ctrl=null;
      if(seq===st.seq&&!signal?.aborted&&root.isConnected){
        st.busy=false;
        syncBusy();
      }
    }
  }

  function submitCurrent(){
    const args=readArgs();
    if(!args)return;
    runRefresh(args,0);
  }

  form.addEventListener('submit',e=>{
    e.preventDefault();
    e.stopPropagation();
    submitCurrent();
  });
  form.addEventListener('keydown',e=>{
    if(e.isComposing||e.keyCode===229)return;
    if(e.key==='Escape'&&e.target?.tagName==='SELECT'){e.stopPropagation();return;}
    if(e.key==='Enter'){
      e.preventDefault();
      e.stopPropagation();
      if(e.target?.tagName==='BUTTON'&&e.target.type==='button')e.target.click();
      else submitCurrent();
    }
  });
  btn1d.onclick=()=>{
    const dEl=st.inputs.get('date'),sEl=st.inputs.get('start');
    if(!dEl||!sEl)return;
    if(!dEl.value)dEl.value=st.card.query?.args?.date||todayISO();
    sEl.value=dEl.value;
    syncQuick();
    submitCurrent();
  };
  latest.onclick=()=>{
    if(!st.card.latest)return;
    st.inputs.get('date').value=st.card.latest;
    btn1d.click();
  };
  btn7d.onclick=()=>{
    const dEl=st.inputs.get('date'),sEl=st.inputs.get('start');
    if(!dEl||!sEl)return;
    const end=dEl.value||st.card.query?.args?.date||todayISO();
    dEl.value=end;
    sEl.value=shiftDate(end,-6);
    syncQuick();
    submitCurrent();
  };

  function closeModal(){
    const dlg=st.dlg;
    if(!dlg)return;
    st.dlg=null;
    if(dlg.open)dlg.close();
    if(root.isConnected){
      holder.hidden=true;
      root.append(main);
      renderChart();
      expandBtn.focus();
    }
    dlg.remove();
  }

  function openModal(){
    if(st.dlg||signal?.aborted||!root.isConnected)return;
    const dlg=el('dialog','hx-qc-dlg');
    dlg.setAttribute('aria-label',st.card.title||'数据详情');
    const top=el('div','hx-qc-dlg-top');
    const tw=el('div','hx-qc-title-wrap');
    const dt=el('strong','hx-qc-title',titleEl.textContent);
    const ds=el('span','hx-qc-src',srcEl.textContent);
    ds.hidden=srcEl.hidden;
    tw.append(dt,ds);
    const back=el('button','hx-qc-expand','返回对话');
    back.type='button';
    top.append(tw,back);
    const body=el('div','hx-qc-dlg-body');
    holder.hidden=false;
    body.append(main);
    dlg.append(top,body);
    document.body.append(dlg);
    st.dlg=dlg;
    renderChart();
    dlg.addEventListener('close',closeModal,{once:true});
    dlg.addEventListener('click',e=>{if(e.target===dlg)dlg.close();});
    back.onclick=()=>dlg.close();
    dlg.showModal();
    back.focus();
  }

  expandBtn.onclick=openModal;
  holderBtn.onclick=closeModal;

  const cleanup=()=>{
    st.ctrl?.abort();
    if(st.dlg){
      const d=st.dlg;
      st.dlg=null;
      if(d.open)d.close();
      d.remove();
    }
  };
  signal?.addEventListener('abort',cleanup,{once:true});

  renderCardData();
  return root;
}
