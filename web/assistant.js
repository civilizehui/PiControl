'use strict';
// This UI can only ask for explanations and navigate; it never submits robot commands.
(() => {
 const words = (zh,en) => panelLanguage==='en'?en:zh;
 let opened=false,busy=false,preparing=false,status=null,history=[],poll=null,opener=null;
 const host=document.createElement('div');host.id='operation-assistant';host.dataset.i18nSkip='';
 document.body.append(host);
 function shell(){
  host.innerHTML=`<button class="assistant-launch" id="assistant-launch" aria-expanded="${opened}" aria-controls="assistant-drawer">${icon('info')}<span>${words('机器人助手','Robot assistant')}</span></button>
   <section id="assistant-drawer" class="assistant-drawer" role="dialog" aria-modal="false" aria-labelledby="assistant-title" ${opened?'':'hidden'}>
    <header><div><small>QWEN3.5 · LOCAL</small><h2 id="assistant-title">${words('机器人助手','Robot assistant')}</h2></div><button id="assistant-clear" class="icon-button" title="${words('清空对话','Clear conversation')}">${icon('trash')}</button><button id="assistant-close" class="icon-button" aria-label="${words('关闭助手','Close assistant')}">${icon('close')}</button></header>
    <div class="assistant-runtime"><span id="assistant-status" role="status"></span><button id="assistant-prepare" class="button small">${words('准备离线助手','Prepare offline assistant')}</button><a id="assistant-windows-runtime" href="https://aka.ms/vs/17/release/vc_redist.x64.exe" target="_blank" rel="noopener" hidden>${words('Windows 需要 VC++ x64 运行库 · 微软官方下载','Windows requires VC++ x64 · Download from Microsoft')}</a><progress id="assistant-progress" max="100" value="0" hidden></progress></div>
    <div class="assistant-conversation" id="assistant-messages" role="log" aria-label="${words('问答记录','Conversation')}"></div>
    <form id="assistant-form"><label for="assistant-question">${words('想了解机器人或哪个操作？','What would you like to know about the robot?')}</label><textarea id="assistant-question" rows="2" maxlength="1200" placeholder="${words('例如：LR和AMP有什么区别？','For example: how do LR and AMP differ?')}"></textarea><div class="assistant-compose-foot"><small>${words('本机离线回答 · 知识讲解与操作指导','Local answers · Robot knowledge and guidance')}</small><button type="submit" class="button primary" id="assistant-send">${words('发送','Send')}</button></div></form>
   </section>`;
  $('#assistant-launch').onclick=()=>opened?close():open();
  $('#assistant-close').onclick=close;
  $('#assistant-clear').onclick=()=>{if(busy)return;history=[];paintMessages();$('#assistant-question').focus();};
  $('#assistant-form').onsubmit=send;
  $('#assistant-question').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('#assistant-form').requestSubmit();}};
  $('#assistant-prepare').onclick=prepare;
  paintMessages();paintStatus();
 }
 function close(){opened=false;$('#assistant-drawer').hidden=true;$('#assistant-launch').setAttribute('aria-expanded','false');clearTimeout(poll);opener?.focus();}
 async function open(){opener=document.activeElement;opened=true;$('#assistant-drawer').hidden=false;$('#assistant-launch').setAttribute('aria-expanded','true');$('#assistant-question').focus();await readStatus();if(status?.installed&&!status.ready&&!preparing&&!['downloading','starting','verifying'].includes(status.phase))await prepare();}
 async function readStatus(){
  clearTimeout(poll);
  try{const response=await fetch('/api/assistant/status');if(!response.ok)throw new Error();status=await response.json();}catch{status={phase:'error',error:words('本机服务暂时不可用','Local service unavailable')};}
  paintStatus();if(opened)poll=setTimeout(readStatus,2000);
 }
 async function prepare(){
  if(preparing)return;preparing=true;paintStatus();
  try{status=await api('/api/assistant/prepare',{});}catch(e){status={phase:'error',error:e.message};}
  preparing=false;paintStatus();if(opened)readStatus();
 }
 function paintStatus(){
  const el=$('#assistant-status');if(!el)return;
  const phase=status?.phase,loading=preparing||['downloading','starting','verifying'].includes(phase);
  const labels={downloading:words('正在下载模型','Downloading model'),starting:words('正在启动模型','Starting model'),verifying:words('正在校验模型','Verifying model')};
  el.textContent=status?.ready?words('离线模型已就绪','Offline model ready'):labels[phase]||(phase==='error'?status.error:status?.installed?words('模型已安装，打开助手时自动启动','Model installed; starts when opened'):words('首次需下载约812MB，之后可离线使用','Download ~812 MB once, then use offline'));
  $('#assistant-prepare').hidden=!!status?.ready;$('#assistant-prepare').disabled=loading;
  $('#assistant-windows-runtime').hidden=status?.platform!=='win32'||!!status?.ready;
  const progress=$('#assistant-progress');progress.hidden=phase!=='downloading';progress.value=status?.total?status.downloaded/status.total*100:0;
  $('#assistant-send').disabled=busy;$('#assistant-clear').disabled=busy;
 }
 function paintMessages(){
  const messages=$('#assistant-messages');if(!messages)return;
  if(!history.length){messages.innerHTML=`<div class="assistant-welcome"><h3>${words('问操作，也可以问这台机器人','Ask about this robot or its controls')}</h3><p>${words('依据项目实机记录和教程回答，区分已核实事实与待确认事项。可分项回答多个问题；问题不明确时请补充具体功能和提示，不把历史记录当成实时状态。','Answers use inspected project records and guides, distinguish facts from open questions, and do not treat history as live telemetry.')}</p><a class="assistant-document" href="${words('/guide/robot-basics.html','/guide/robot-basics.en.html')}" target="_blank" rel="noopener">${words('浏览机器人基础知识','Browse robot basics')} ↗</a>${[words('怎样给动作分配键位？','How do I assign an action binding?'),words('LR和AMP有什么区别？','What is the difference between LR and AMP?'),words('预加载未知就是加载失败吗？','Does unknown preload mean loading failed?')].map(q=>`<button class="assistant-example" data-question="${esc(q)}">${esc(q)} ${icon('arrow')}</button>`).join('')}</div>`;}
  else messages.innerHTML=history.map(m=>`<article class="assistant-message ${m.role}"><small>${m.role==='user'?words('你','You'):m.mode==='model'?'Qwen3.5-0.8B':words('机器人知识库','Robot knowledge base')}${m.seconds?` · ${m.seconds}s`:''}</small><div class="assistant-answer">${esc(m.content)}</div>${(m.sources||[]).map(s=>`<details class="assistant-source"><summary>${esc(s.title)}</summary>${s.reviewed?`<small class="assistant-evidence">${esc(words(s.level||'已核对资料','Reviewed project information'))} · ${esc(s.reviewed)}</small>`:''}<p>${esc(s.excerpt)}</p>${(s.evidence||[]).length?`<p class="assistant-evidence">${words('核对依据','Evidence')}: ${esc(s.evidence.join(' / '))}</p>`:''}${s.images.map(img=>`<a href="${esc(img.src)}" target="_blank" rel="noopener"><img loading="lazy" src="${esc(img.src)}" alt="${esc(img.alt)}"></a>`).join('')}<div>${/^\/guide\/robot-basics(?:\.en)?\.html#[a-z-]+$/.test(s.document||'')?`<a class="assistant-document" href="${esc(s.document)}" target="_blank" rel="noopener">${words('查看机器人基础知识','Read robot basics')} ↗</a>`:''}<button data-assistant-page="${esc(s.page)}">${words('打开功能页面','Open panel')} ↗</button><button data-assistant-guide="${esc(s.topic)}">${words('查看图文教程','View guide')} ↗</button></div></details>`).join('')}${(m.suggestions||[]).map(q=>`<button class="assistant-example" data-question="${esc(q)}">${esc(q)} ${icon('arrow')}</button>`).join('')}</article>`).join('');
  if(busy)messages.insertAdjacentHTML('beforeend',`<p class="assistant-thinking" role="status">${words('正在查找说明并组织回答…','Finding instructions and composing an answer…')}</p>`);
  messages.querySelectorAll('[data-question]').forEach(b=>b.onclick=()=>{$('#assistant-question').value=b.dataset.question;$('#assistant-form').requestSubmit();});
  messages.querySelectorAll('[data-assistant-page]').forEach(b=>b.onclick=()=>{const page=b.dataset.assistantPage;if(Object.hasOwn(labels,page)){location.hash=page;close();}});
  messages.querySelectorAll('[data-assistant-guide]').forEach(b=>b.onclick=()=>{guideTopic=b.dataset.assistantGuide;if(view==='guide')paintGuide();else location.hash='guide';close();});
  messages.scrollTop=messages.scrollHeight;
 }
 async function send(e){
  e.preventDefault();if(busy)return;
  const input=$('#assistant-question'),question=input.value.trim();if(!question)return;
  const previous=history.slice(-6).map(m=>({role:m.role,content:m.content}));
  history.push({role:'user',content:question});input.value='';busy=true;paintMessages();paintStatus();
  try{const reply=await api('/api/assistant/ask',{question,history:previous,page:view,language:panelLanguage});history.push({...reply,role:'assistant',content:reply.answer});}
  catch(error){history.push({role:'assistant',mode:'knowledge',content:error.message});}
  finally{busy=false;history=history.slice(-30);paintMessages();paintStatus();}
 }
 document.addEventListener('change',e=>{if(e.target.id==='panel-language'){const draft=$('#assistant-question')?.value||'';shell();$('#assistant-question').value=draft;if(opened)$('#assistant-question').focus();}});
 shell();
})();
