const types = {orders:"分销订单",spend:"账户日消耗",wallets:"钱包余额",accounts:"账户归属",ads:"广告日报",customer:"客户对账单",brand:"品牌对账单",stock:"品牌库存快照",retail:"终端实付补录",refunds:"售后退款",payments:"收付款核销"};
const post = (ui,path,body) => ui.api("/api/jobs"+path,{method:"POST",body});
const options = names => names.map(k=>`<option value="${k}">${types[k]}</option>`).join("");
function download(file, blob) {
  const a = document.createElement("a");
  const url = URL.createObjectURL(blob);
  a.href=url;
  a.download=file;
  a.click();
  window.setTimeout(()=>URL.revokeObjectURL(url), 2000);
}
function formInfo(form, message, error=false) {
  const el=form.querySelector("[role=status]");
  el.textContent=message;
  el.classList.toggle("danger",error);
}
function stamp(s) {return (s||"").replace("T"," ").slice(0,19);}
function table(head, rows, empty) {
  if (!rows.length) return `<p class="empty">${empty}</p>`;
  return `<div class="table-wrap"><table><thead><tr>${head.map(s=>`<th>${s}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}
export async function renderJobs(page,ui) {
  const data=await ui.api("/api/jobs/state");
  const root=ui.root;
  const e=ui.esc;
  const yesterdayDate=new Date(data.today+"T12:00:00Z");
  yesterdayDate.setUTCDate(yesterdayDate.getUTCDate()-1);
  const yesterday=yesterdayDate.toISOString().slice(0,10);
  const scheduleRows=data.schedules.map(s=>`<form class="toolbar job-schedule" data-kind="${e(s.kind)}">
    <strong>${s.kind==="ads"?"广告日报":"昨日订单导出"}</strong>
    <label>北京时间 <input type="time" name="at_time" value="${e(s.at_time)}" required></label>
    ${s.kind==="ads"?`<label>消耗截止<select name="lag_days"><option value="1" ${s.lag_days===1?"selected":""}>昨日（T−1）</option><option value="2" ${s.lag_days===2?"selected":""}>前天（T−2）</option></select></label>`:""}
    <label><input type="checkbox" name="enabled" ${s.enabled?"checked":""}> 启用</label>
    <button class="btn secondary" type="submit">保存</button><span role="status" class="muted"></span></form>`).join("");
  const reportRows=data.reports.map(r=>`<tr><td><strong>${e(r.kind==="orders"?"内部订单明细":types[r.kind])}</strong>${r.party?" · "+e(r.party):""}
      ${r.issue_day?`<div class="muted">${e(r.issue_day)} 出报</div>`:""}</td>
    <td>${e(r.start_day)}${r.start_day!==r.end_day?" 至 "+e(r.end_day):""}</td><td class="num">${e(r.count)}</td><td>${e(stamp(r.stamp))}</td>
    <td><span class="badge ${r.state==="完成"?"good":"warn"}">${r.revision>1?"已修订":e(r.state)}${r.issue_day?" · V"+e(r.revision):""}</span>${r.reason?" "+e(r.reason):""}</td>
    <td>${r.state==="完成"?`<button type="button" class="btn secondary" data-download="${e(r.id)}">下载 Excel</button>`:r.state==="失败"?`<button type="button" class="btn secondary" data-retry="${e(r.id)}">重新生成</button>`:""}
    ${r.issue_day?`<button type="button" class="btn secondary" aria-expanded="false" data-versions="${e(r.id)}">版本记录</button>`:""}</td></tr>
    ${r.issue_day?`<tr hidden id="job-versions-${e(r.id)}"><td colspan="6"></td></tr>`:""}`);
  const summary=s=>s?`新增 ${s.inserted} · 更新 ${s.updated} · 重复 ${s.duplicate} · 过期跳过 ${s.stale}`:"历史批次";
  const imports=data.imports.map(r=>`<tr><td>#${r.id} ${e(types[r.kind])}</td>
    <td>${e(r.source)} ${e(r.actor||"")}${r.revision_id?`<div>修订 ${e(r.revision_id)} · ${e(r.reason)}</div>`:""}</td>
    <td class="num">${e(r.count)}</td><td>${e(summary(r.summary))}
    ${r.kind==="spend"&&r.summary?`<button type="button" class="btn secondary" data-diff="${r.id}">查看金额变动</button>`:""}</td>
    <td>${e(stamp(r.stamp))}</td></tr>`);
  root.innerHTML=`<div class="stack">
  <section class="panel"><div class="panel-head"><h2>数据接入</h2><span class="badge">${data.feed_configured?"已配置文件接入":"手工导入"}</span></div>
    <p class="muted">可按模板导入分销和投放数据。配置接入目录后，调度进程会自动读取新增文件。</p></section>
  <div class="grid-2">
    <section class="panel"><div class="panel-head"><h2>批量导入</h2></div>
    <form id="job-import" class="stack"><label>数据类型<select name="kind">${options(["orders","retail","stock","refunds","payments","accounts","spend","wallets"])}</select></label>
      <label>CSV 文件<input type="file" name="file" accept=".csv,text/csv"></label>
      <p class="muted">UTF-8 编码；金额单位为分。使用模板前请替换示例行。售后和核销用原始订单行号匹配；同一流水的全部分摊行放在一个文件内。</p>
      <p class="muted" data-retail-help hidden>用订单来源行号匹配终端实付。已有历史退款时，在 refund_amounts 单元格内按售后来源单号填入 JSON，例如 {"REF-1":1200}。</p>
      <label hidden data-correction>消耗修订原因（选填）<input name="reason" maxlength="200" placeholder="仅需重新应用历史文件时填写">
      <span class="muted">填写后按独立批次修订已有消耗，保留修改前后的金额。常规导入请留空。</span></label>
      <div class="actions"><button type="button" class="btn secondary" data-template>下载模板</button><button class="btn primary" type="submit">预览导入</button></div>
      <div role="status" aria-live="polite"></div>
      <section data-preview hidden>
        <h3>核对本次导入</h3>
        <p data-preview-info></p>
        <ul data-preview-examples></ul>
        <button class="btn primary" type="button" data-confirm-import>确认导入</button>
      </section>
    </form></section>
    <section class="panel"><div class="panel-head"><h2>生成报表</h2></div>
    <form id="job-export" class="stack"><label>报表类型<select name="kind"><option value="orders">内部订单明细（含两侧价格）</option>${options(["customer","brand","ads"])}</select></label>
      <label data-group>团号<select name="group_code"><option value="">全部团</option>${data.groups.map(g=>`<option value="${e(g)}">${e(g)}</option>`).join("")}</select></label>
      <label data-party hidden>往来单位<select name="party" disabled></select></label>
      <div class="form-grid"><label data-start>开始日期<input type="date" name="start" value="${yesterday}" required></label>
      <label>截止日期<input type="date" name="end" value="${yesterday}" required></label></div>
      <p class="muted">内部明细按下单日期导出。客户和品牌对账单按业务发生日列期初、本期及期末，仅展示所选单位的结算价。</p>
      <div class="actions"><button class="btn primary" type="submit">生成 Excel</button></div><div role="status" aria-live="polite"></div>
    </form></section>
  </div>
  <section class="panel"><div class="panel-head"><h2>报表中心</h2><span class="muted">最近 80 份</span></div>
    <form id="job-lookup" class="toolbar"><label>按报表编号下载 <input type="number" name="report_id" min="1" step="1" required placeholder="如 123"></label>
      <button class="btn secondary" type="submit">下载指定报表</button><span role="status" class="muted"></span></form>
    ${data.pending_revisions?`<p role="status">正在核对 ${e(data.pending_revisions)} 份受补录影响的日报。</p>`:""}
    ${data.revision_errors.length?table(["待重试报表","修订异常"],data.revision_errors.map(r=>`<tr><td>#${e(r.report_id)}</td><td>${e(r.error)}</td></tr>`),""):""}
    ${table(["报表","业务日期","行数","生成时间","状态","操作"],reportRows,"尚无已生成的报表。选择类型和日期即可生成。")}</section>
  <section class="panel"><div class="panel-head"><h2>ERP 报表与导入任务</h2><span class="badge ${data.worker_online?"good":"warn"}">${data.worker_online?"报表调度运行中":"报表调度未启动"}</span></div><div class="stack">${scheduleRows}</div>
    <p class="muted">余额取出报日可用的最新快照。最近心跳 ${e(stamp(data.heartbeat)||"尚无记录")}。</p>
    <p>飞书日报推送 ${ui.role==="admin"?'<a href="#connections">核对送达与补发</a>':""} <span class="badge">${e(data.notifications.state)}</span></p>
    ${data.notifications.recent.length?table(["报表日期","版本","发送状态","尝试次数","更新时间"],data.notifications.recent.slice(0,5).map(r=>`<tr><td>${e(r.day)}</td><td>#${e(r.report_id)} · V${e(r.revision)}</td><td>${e(r.status)}</td><td>${e(r.attempts)}</td><td>${e(stamp(r.updated))}</td></tr>`),""):""}</section>
  <section class="panel"><div class="panel-head"><h2>导入记录</h2></div>${table(["类型","来源与操作人","文件行数","处理结果","导入时间"],imports,"尚无导入记录。")}<div data-changes></div></section>
  ${data.failures.length?`<section class="panel"><h2>自动接入异常</h2>${table(["类型","文件","说明"],data.failures.map(r=>`<tr><td>${e(types[r.kind])}</td><td>${e(r.filename)}</td><td>${e(r.reason)}</td></tr>`),"")}</section>`:""}</div>`;
  const imp=root.querySelector("#job-import");
  const exp=root.querySelector("#job-export");
  const operations=ui.role==='operations',finance=ui.role==='finance',viewer=ui.role==='viewer';
  if(operations || finance){
    const imports=operations?['orders','stock','accounts','wallets','spend']:['payments','refunds','retail'];
    for(const option of [...imp.elements.kind.options]) if(!imports.includes(option.value))option.remove();
    if(operations)for(const option of [...exp.elements.kind.options])if(['customer','brand'].includes(option.value))option.remove();
  }
  if(viewer){imp.querySelector('[type=submit]').disabled=true;exp.querySelector('[type=submit]').disabled=true;}
  if(operations || finance || viewer)for(const b of root.querySelectorAll('[data-retry]'))b.disabled=true;
  if(finance || viewer)for(const b of root.querySelectorAll('.job-schedule button'))b.disabled=true;
  imp.elements.kind.onchange=()=>{
    imp.querySelector("[data-retail-help]").hidden=imp.elements.kind.value!=="retail";
    imp.querySelector("[data-correction]").hidden=imp.elements.kind.value!=="spend";
  };
  imp.elements.kind.onchange();
  root.querySelectorAll("[data-diff]").forEach(btn=>{btn.onclick=async()=>{
    try {
      const {rows}=await ui.api("/api/jobs/import-changes?id="+btn.dataset.diff);
      const box=root.querySelector("[data-changes]");
      const money=n=>n===null?"—":(n/100).toFixed(2);
      box.innerHTML=`<h3>批次 #${e(btn.dataset.diff)} 金额变动（元）</h3>`+
        table(["行","账户","日期","原消耗","新消耗","原合格消耗","新合格消耗"],
          rows.map(r=>`<tr><td>${r.line}</td><td>${e(r.account_id)}</td><td>${e(r.day)}</td><td>${money(r.old_spend)}</td><td>${money(r.spend)}</td><td>${money(r.old_eligible)}</td><td>${money(r.eligible)}</td></tr>`),"没有金额变动");
      box.scrollIntoView({block:"start"});
    } catch(err) {ui.toast(err.message);}
  };});
  let revisionId, pendingImport, importing=false;
  const previewBox=imp.querySelector("[data-preview]");
  const confirmImport=imp.querySelector("[data-confirm-import]");
  const importFields=[imp.elements.kind,imp.elements.file,imp.elements.reason,imp.querySelector("[data-template]")];
  function clearPreview() {
    pendingImport=null;
    previewBox.hidden=true;
    previewBox.querySelector("[data-preview-examples]").replaceChildren();
    confirmImport.disabled=true;
    formInfo(imp,"");
  }
  function resetImport() {
    revisionId=null;
    clearPreview();
  }
  imp.addEventListener("input",resetImport);
  imp.addEventListener("change",resetImport);
  function lockImport(busy) {
    importing=busy;
    for(const field of importFields)field.disabled=busy;
    imp.querySelector("[type=submit]").disabled=busy||viewer;
    confirmImport.disabled=busy||viewer||!pendingImport;
  }
  clearPreview();
  async function getReport(id) {
    const item=await ui.api("/api/jobs/reports/"+id+"/download");
    const binary=atob(item.content);
    download(item.filename,new Blob([Uint8Array.from(binary,s=>s.charCodeAt(0))],{type:"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}));
  }
  const lookup=root.querySelector("#job-lookup");
  lookup.onsubmit=async event=>{
    event.preventDefault();
    try{await getReport(lookup.elements.report_id.value);formInfo(lookup,"已下载");}
    catch(err){formInfo(lookup,err.message,true);}
  };
  imp.querySelector("[data-template]").onclick=async()=>{
    try {
      const output=await ui.api("/api/jobs/template?kind="+encodeURIComponent(imp.elements.kind.value));
      download(output.filename,new Blob(["\uFEFF",output.text],{type:"text/csv;charset=utf-8"}));
    } catch (err) {formInfo(imp,err.message,true);}
  };
  imp.onsubmit=async event=>{
    event.preventDefault();
    if(importing || viewer)return;
    clearPreview();
    const file=imp.elements.file.files[0];
    if (!file || file.size>3*1024*1024) {formInfo(imp,"请选择小于等于 3 MiB 的 UTF-8 CSV 文件。",true);return;}
    lockImport(true);
    formInfo(imp,"正在核对文件与当前数据…");
    try {
      const body={kind:imp.elements.kind.value,text:await file.text(),filename:file.name};
      const reason=imp.elements.reason.value.trim();
      if(body.kind==="spend" && reason) {
        revisionId ||= globalThis.crypto?.randomUUID?.()||("rev-"+Date.now()+"-"+Math.random().toString(36).slice(2));
        Object.assign(body,{revision_id:revisionId,revision_reason:reason});
      }
      const preview=await post(ui,"/import",{...body,preview:true});
      if(preview.duplicate) {
        formInfo(imp,"此批次已处理，无需再次导入。");
        return;
      }
      if(!preview.preview_token)throw Error("未收到有效的预览版本，请刷新页面后重试。");
      previewBox.querySelector("[data-preview-info]").textContent=
        `${file.name} · ${types[body.kind]} · ${preview.count} 行 · ${preview.conflicts} 项冲突`+
        (body.revision_reason?` · 修订原因：${body.revision_reason}`:"");
      const list=previewBox.querySelector("[data-preview-examples]");
      for(const example of preview.examples) {
        const item=document.createElement("li");
        item.textContent=example;
        list.append(item);
      }
      pendingImport={...body,preview_token:preview.preview_token};
      previewBox.hidden=false;
      confirmImport.textContent=body.revision_id?"确认修订消耗":"确认导入";
      formInfo(imp,preview.conflicts?"请核对冲突与覆盖范围，确认后才会提交。":"预览完成，尚未提交。",!!preview.conflicts);
    } catch(err) {formInfo(imp,err.message,true);} finally {lockImport(false);}
  };
  confirmImport.onclick=async()=>{
    if(importing || viewer || !pendingImport)return;
    const body=pendingImport;
    clearPreview();
    lockImport(true);
    formInfo(imp,"正在提交已核对的文件…");
    try {
      const result=await post(ui,"/import",body);
      ui.toast(result.duplicate?"此批次已处理，无重复记账":summary(result.summary));
      await ui.refresh();
    } catch(err) {
      const hint=/冲突|版本|数据已|预览|过期/.test(err.message)?" 请刷新预览，核对最新数据后再确认。":"";
      formInfo(imp,err.message+hint,true);
    } finally {lockImport(false);}
  };
  exp.elements.kind.onchange=()=>{
    const kind=exp.elements.kind.value;
    const ad=kind==="ads";
    exp.querySelector("[data-group]").hidden=kind!=="orders";
    const scoped=kind==="customer" || kind==="brand";
    const party=exp.elements.party;
    exp.querySelector("[data-party]").hidden=!scoped;
    party.disabled=!scoped;
    party.required=scoped;
    party.innerHTML='<option value="">请选择单位</option>'+(data.parties[kind]||[]).map(name=>`<option value="${e(name)}">${e(name)}</option>`).join("");
    exp.querySelector("[data-start]").hidden=ad;
    exp.elements.start.disabled=ad;
  };
  exp.onsubmit=async event=>{
    event.preventDefault();
    const button=exp.querySelector("[type=submit]");
    button.disabled=true;
    try {
      const result=await post(ui,"/generate",{kind:exp.elements.kind.value,start:exp.elements.kind.value==="ads"?exp.elements.end.value:exp.elements.start.value,end:exp.elements.end.value,group_code:exp.elements.kind.value==="orders"?exp.elements.group_code.value:"",party:exp.elements.party.disabled?"":exp.elements.party.value,request_id:globalThis.crypto?.randomUUID?.()||("job-"+Date.now()+"-"+Math.random().toString(36).slice(2))});
      if(result.state!=="完成") throw Error(result.reason||"报表生成失败");
      await getReport(result.id);
      ui.toast("报表已生成");
      await ui.refresh();
    } catch (err) {formInfo(exp,err.message,true);} finally {button.disabled=false;}
  };
  function bindDownloads(container) {
    container.querySelectorAll("[data-download]").forEach(btn=>{btn.onclick=async()=>{
      try {await getReport(btn.dataset.download);} catch(err){ui.toast(err.message);}
    };});
  }
  bindDownloads(root);
  root.querySelectorAll("[data-versions]").forEach(btn=>{btn.onclick=async()=>{
    const row=root.querySelector("#job-versions-"+btn.dataset.versions);
    if (!row.hidden) {row.hidden=true;btn.setAttribute("aria-expanded","false");return;}
    btn.disabled=true;
    try {
      const {versions}=await ui.api("/api/jobs/reports/"+btn.dataset.versions+"/history");
      row.firstElementChild.innerHTML=table(["版本","生成时间","生成原因","操作"],versions.map(v=>
        `<tr><td>V${e(v.revision)} · #${e(v.id)}</td><td>${e(stamp(v.stamp))}</td><td>${e(v.reason||"定时生成")}</td><td><button type="button" class="btn secondary" data-download="${e(v.id)}">下载 V${e(v.revision)}</button></td></tr>`),"暂无版本记录");
      bindDownloads(row);
      row.hidden=false;
      btn.setAttribute("aria-expanded","true");
    } catch(err){ui.toast(err.message);} finally{btn.disabled=false;}
  };});
  root.querySelectorAll("[data-retry]").forEach(btn=>{btn.onclick=async()=>{
    btn.disabled=true;
    try {
      const result=await post(ui,"/reports/"+btn.dataset.retry+"/retry",{});
      ui.toast(result.state==="完成"?"报表已重新生成":result.reason||"生成失败");
      await ui.refresh();
    } catch(err){ui.toast(err.message);} finally {btn.disabled=false;}
  };});
  root.querySelectorAll(".job-schedule").forEach(form=>{form.onsubmit=async event=>{
    event.preventDefault();
    try{await post(ui,"/schedule",{kind:form.dataset.kind,at_time:form.elements.at_time.value,enabled:form.elements.enabled.checked,lag_days:Number(form.elements.lag_days?.value||1)});formInfo(form,"已保存");}
    catch(err){formInfo(form,err.message,true);}
  };});
}
