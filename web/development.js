'use strict';
let developmentState={state:'stopped'}, developmentPolling=false, developmentTimer=null;
let developmentTrust=null, developmentFrameId='', developmentSubmitting=false;
const developmentActive=()=>!['stopped','error'].includes(developmentState.state);
function developmentOrigin(){
 const origin=developmentState.origin||'';
 if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin))return '';
 // Keep the iframe same-site when the panel was opened using localhost.
 return location.hostname==='localhost'?origin.replace('127.0.0.1','localhost'):origin;
}

function syncDevelopmentVisibility(){
 const area=$('#development-workbench');
 if(area){area.hidden=view!=='development'||developmentState.state!=='ready';if(area.hidden)area.classList.remove('development-expanded');}
}

function renderDevelopment(){
 $('#main').innerHTML=heading('REMOTE DEVELOPMENT','远程开发','在面板内编辑远程项目、运行终端、管理 Git、安装扩展与调试。',`<button data-development-refresh>${icon('refresh')}刷新状态</button>`)+`
 <section class="panel development-connect" id="development-connect">
 <div class="panel-header"><h2>连接开发工作区</h2><span class="pill">独立 SSH 会话</span></div>
 <div class="development-fields">
 <div class="form-field"><label for="development-robot">目标设备</label><select id="development-robot">${state.robots.map(r=>`<option value="${esc(r.id)}">${esc(r.name)} · ${esc(r.username)}@${esc(r.host)}:${esc(r.port)}</option>`).join('')||'<option value="">请先添加机器人档案</option>'}</select></div>
 <div class="form-field"><label for="development-folder">远端项目目录</label><input id="development-folder" value="${esc(state.robots[0]?.sdk_path||'~')}" placeholder="/home/user/project"></div>
 <div class="form-field"><label for="development-password">SSH 密码</label><input id="development-password" type="password" autocomplete="off" placeholder="只用于本次连接"></div>
 <div class="form-field"><label for="development-key">本机私钥路径（可选）</label><input id="development-key" placeholder="留空使用密码或 SSH Agent"></div></div>
 <label class="checkbox-label"><input id="development-install" type="checkbox">首次安装远程开发环境（通过SSH上传内置安装包，远端需至少2GB可用空间）</label>
 <p class="section-description">安装到远端当前用户目录，不需要 sudo。开发连接不启动机器人监控，也不自动执行动作；终端命令与修改的代码以 SSH 用户权限运行。</p>
 <div id="development-trust" role="alert"></div>
 <button class="primary" data-development-start ${!state.robots.length?'disabled':''}>${icon('link')}连接并打开工作区</button>
 </section>
 <section class="panel development-status"><div class="development-status-row"><div><strong id="development-phase">检查开发环境…</strong><p id="development-message" class="section-description" role="status"></p></div><button class="danger" data-development-stop hidden>停止开发环境</button></div></section>
 <details class="panel development-help" id="development-ports" hidden><summary>SSH 端口转发</summary><p>把远端本机的 TCP 服务转发到电脑的 127.0.0.1。最多8个端口，停止开发环境时一起关闭。</p><div class="development-port-form"><label for="development-port">远端端口</label><input id="development-port" type="number" min="1" max="65535" placeholder="例如 8080"><button data-development-forward>添加转发</button></div><div id="development-forwards"></div></details>
 <details class="panel development-help"><summary>功能、资源与兼容性说明</summary><p>工作区包含文件管理、搜索、多个终端、Git、运行任务、调试和扩展。Python / C++ 补全及调试需在扩展面板安装相应的兼容扩展，并在远端安装语言工具链；网页预览可在编辑器的 Simple Browser 中打开。</p><p>内核使用 code-server，扩展来自 Open VSX，也支持安装兼容的 VSIX。微软专有扩展、浏览器截获的快捷键，以及部分桌面集成功能与桌面版 VS Code 不完全一致。</p><p>安装包随面板提供，安装和启动可离线进行；扩展下载需要远端联网。支持 Linux x86_64 / ARM64、Python 3.8+，还需满足 code-server 的系统库要求。</p><p>切换面板页面保留开发工作区。停止开发环境会结束该环境中的终端与任务，请先保存文件；所有面板页面关闭30分钟后自动释放，关闭本机服务立即释放。SSH 中断后远端监督进程在45秒内开始清理。扩展及已保存文件保留在远端。</p></details>`;
 developmentTrust=null;
 paintDevelopment();
 if(!developmentTimer)developmentTimer=setInterval(pollDevelopment,5000);
 pollDevelopment();
}

function paintDevelopment(){
 const active=developmentActive();
 if($('#development-connect')){
  $('#development-connect').hidden=active;
  $('#development-phase').textContent=({stopped:'开发环境未运行',connecting:'正在连接 SSH',installing:'正在准备开发环境',starting:'正在启动编辑器',ready:'远程工作区已连接',error:'开发环境未连接'})[developmentState.state]||'检查中';
  $('#development-message').textContent=developmentState.message||'选择设备和项目目录即可开始。无需先连接机器人控制。';
  const stop=$('[data-development-stop]');stop.hidden=!active;stop.disabled=developmentSubmitting;
  $('#development-ports').hidden=developmentState.state!=='ready';
  $('#development-forwards').innerHTML=(developmentState.forwards||[]).map(p=>`<div class="development-forward"><code>远端 127.0.0.1:${esc(p.remote)} → 本机 127.0.0.1:${esc(p.local)}</code><button data-development-remove-port="${esc(p.remote)}">关闭转发</button></div>`).join('');
 }
 const area=$('#development-workbench');
 if(developmentState.state==='ready'&&developmentFrameId!==developmentState.id){
  // Accept only an origin emitted by the authenticated local service.
  if(!developmentOrigin())return;
  developmentFrameId=developmentState.id;
  area.innerHTML=`<div class="development-toolbar"><span data-i18n-skip>${esc(robotName(developmentState.robot))} · ${esc(developmentState.folder)}</span><div><button data-development-reload>重新载入编辑器</button><button data-development-expand>展开 / 收起工作区</button></div></div><iframe id="development-frame" name="pi-development-frame" title="远程代码编辑器、终端与调试器" allow="clipboard-read *; clipboard-write *; fullscreen" referrerpolicy="no-referrer"></iframe>`;
  loginDevelopment();
 }else if(!active&&developmentFrameId){area.replaceChildren();developmentFrameId='';}
 syncDevelopmentVisibility();
}

function loginDevelopment(){
 // POST the ephemeral IDE password directly into the embedded login. Never put
 // credentials in a URL, localStorage, logs or the filesystem.
 const origin=developmentOrigin();if(!origin)return;
 const form=document.createElement('form');form.method='POST';form.target='pi-development-frame';
 form.action=origin+'/login?to='+encodeURIComponent('/?'+developmentState.query);
 for(const [name,value] of Object.entries({password:developmentState.password,base:'/'})){
  const input=document.createElement('input');input.type='hidden';input.name=name;input.value=value;form.append(input);
 }
 document.body.append(form);form.submit();form.remove();
}

async function pollDevelopment(){
 if(developmentPolling||developmentSubmitting||!token||(view!=='development'&&!developmentActive()))return;
 developmentPolling=true;
 try{developmentState=await api('/api/development/status');paintDevelopment();}
 catch(error){if($('#development-message')){$('#development-phase').textContent='开发连接状态待确认';$('#development-message').textContent=error.message;}}
 finally{developmentPolling=false;}
}

document.addEventListener('change',event=>{
 if(event.target.id==='development-robot'){
  $('#development-folder').value=robot(event.target.value)?.sdk_path||'~';
  $('#development-password').value='';$('#development-key').value='';
  $('#development-trust').replaceChildren();developmentTrust=null;
 }
});
document.addEventListener('click',async event=>{
 const button=event.target.closest('button');if(!button||button.disabled)return;
 if(button.hasAttribute('data-development-expand'))$('#development-workbench').classList.toggle('development-expanded');
 if(button.hasAttribute('data-development-reload'))loginDevelopment();
 if(button.hasAttribute('data-development-refresh'))await pollDevelopment();
 if(button.hasAttribute('data-development-forward')||button.hasAttribute('data-development-remove-port')){
  const remove=button.hasAttribute('data-development-remove-port');
  const port=Number(remove?button.dataset.developmentRemovePort:$('#development-port').value);
  button.disabled=true;
  try{developmentState=await api('/api/development/forward',{id:developmentState.id,port,remove});paintDevelopment();}
  catch(error){toast(error.message,'error');}
  finally{button.disabled=false;}
 }
 if(button.hasAttribute('data-development-stop')){
  if(!window.confirm('停止会结束开发环境中的终端与任务。已保存的文件会保留；请确认已保存编辑内容。'))return;
  developmentSubmitting=true;button.disabled=true;
  try{developmentState=await api('/api/development/stop',{id:developmentState.id});paintDevelopment();}
  catch(error){toast(error.message,'error');}
  finally{developmentSubmitting=false;button.disabled=false;}
 }
 if(button.hasAttribute('data-development-start')||button.hasAttribute('data-development-trust')){
  if(developmentSubmitting)return;
  const trust=button.hasAttribute('data-development-trust')?developmentTrust:null;
  const body={robot:$('#development-robot').value,folder:$('#development-folder').value,
   password:$('#development-password').value,key_path:$('#development-key').value,
   install:$('#development-install').checked,trust_fingerprint:trust};
  if(!body.robot)return;
  developmentSubmitting=true;button.disabled=true;
  $('#development-message').textContent='正在核对 SSH 连接…';
  try{
   developmentState=await api('/api/development/start',body);
   $('#development-password').value='';developmentTrust=null;paintDevelopment();
  }catch(error){
   if(error.host_key_required){
    developmentTrust=error.fingerprint;
    $('#development-trust').innerHTML=`<p>首次连接，请与设备管理员核对 SSH 主机指纹：</p><code>${esc(error.fingerprint)}</code><p><button data-development-trust>指纹一致，继续连接</button></p>`;
   }else{toast(error.message,'error');$('#development-message').textContent=error.message;}
  }finally{body.password='';developmentSubmitting=false;button.disabled=false;}
 }
});
window.addEventListener('beforeunload',event=>{
 if(developmentState.state==='ready'){event.preventDefault();event.returnValue='';}
});
