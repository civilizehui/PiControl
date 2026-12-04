'use strict';
let discoveryGeneration=0,discoveryPending=false,discoveryDevices=[];
async function openDiscovery(){
 const generation=++discoveryGeneration;
 modal('扫描局域网机器人',`<p class="subtitle">自动扫描本机所在局域网，不发送动作、不尝试SSH密码。</p><div class="discovery-toolbar"><label for="discovery-network">扫描网络</label><select id="discovery-network" disabled></select><button data-discovery-scan disabled>${icon('refresh')}重新扫描</button></div><p id="discovery-status" role="status">正在读取网络接口…</p><div id="discovery-results"></div><p class="section-description">选择机器人即可自动填写IP与代理标识。新机器首次连接仍需SSH认证和主机指纹核对。</p>`);
 $('#modal').classList.add('discovery-modal');
 try{
  const response=await fetch('/api/discovery/networks',{cache:'no-store'}),data=await response.json();if(!response.ok)throw new Error(data.error);
  if(generation!==discoveryGeneration||!$('#discovery-network'))return;
  $('#discovery-network').innerHTML=data.networks.map(n=>`<option value="${esc(n.id)}">${esc(n.cidr)} · ${esc(n.interface)} · ${esc(n.address)}${n.limited?' · 仅当前/24':''}</option>`).join('');
  if(!data.networks.length){$('#discovery-status').textContent='没有可扫描的局域网，请先连接机器人所在的Wi-Fi或网线';return;}
  await scanDiscovery();
 }catch(e){if(generation===discoveryGeneration&&$('#discovery-status'))$('#discovery-status').textContent=e.message;}
}
async function scanDiscovery(){
 if(discoveryPending||!$('#discovery-network')?.value)return;
 const generation=discoveryGeneration;discoveryPending=true;discoveryDevices=[];
 $('#discovery-network').disabled=true;$('[data-discovery-scan]').disabled=true;
 $('#discovery-status').textContent='正在扫描机器人，通常需要几秒…';$('#discovery-results').innerHTML='<div class="scan-pulse" aria-hidden="true"></div>';
 try{
  const result=await api('/api/discovery/scan',{network:$('#discovery-network').value});
  if(generation!==discoveryGeneration||!$('#discovery-results'))return;
  discoveryDevices=result.devices;
  const robots=result.devices.filter(d=>d.kind==='robot'),others=result.devices.filter(d=>d.kind!=='robot');
  $('#discovery-status').textContent=`扫描完成 · ${result.network.cidr} · ${result.scanned} 个地址 · ${result.seconds} 秒`;
  const row=d=>{const saved=robot(d.saved_id),connected=saved?.connection?.ssh;return `<article class="discovery-row"><div><strong data-i18n-skip>${esc(d.host)}</strong><p><span>${d.kind==='robot'?'机器人代理已响应':'仅检测到SSH，尚未确认是机器人'}</span>${d.robot_id?` · <code>${esc(d.robot_id)}</code>`:''}</p><small>${d.ssh?'SSH可连接':'SSH暂不可用'}${d.battery!==null?` · 电量 ${d.battery}%`:''}${saved?' · 已在工作台':''}</small></div><button class="${d.kind==='robot'?'primary':'small'}" data-discovery-connect="${esc(d.host)}" ${!d.ssh||connected?'disabled':''}>${connected?'已连接':saved?'连接':d.kind==='robot'?'添加并连接':'填写并核对'}</button></article>`;};
  $('#discovery-results').innerHTML=`<h3>发现的机器人 · ${robots.length}</h3>${robots.map(row).join('')||'<div class="empty">暂未发现机器人。确认机器人已开机、与电脑处于同一网络，稍后重新扫描。</div>'}${others.length?`<details class="discovery-other"><summary>其他SSH设备 · ${others.length}（未确认机器人）</summary>${others.map(row).join('')}</details>`:''}<p class="section-description">扫描结果表示当前可达性；真正连接时仍会核对机器人身份。</p>`;
 }catch(e){if(generation===discoveryGeneration&&$('#discovery-status')){$('#discovery-status').textContent=e.message;$('#discovery-results').innerHTML='';}}
 finally{if(generation===discoveryGeneration){discoveryPending=false;if($('#discovery-network')){$('#discovery-network').disabled=false;$('[data-discovery-scan]').disabled=false;}}}
}
document.addEventListener('click',async e=>{
 const button=e.target.closest('button');if(!button||button.disabled)return;
 if(button.hasAttribute('data-discovery-open')){await openDiscovery();return;}
 if(button.hasAttribute('data-discovery-scan')){await scanDiscovery();return;}
 if(!button.dataset.discoveryConnect)return;
 const device=discoveryDevices.find(d=>d.host===button.dataset.discoveryConnect);if(!device)return;
 button.disabled=true;
 try{
  const saved=robot(device.saved_id);
  if(saved){closeModal();if(device.kind==='robot'&&device.robot_id!==saved.robot_id){robotModal(saved.id,{...saved,robot_id:device.robot_id});return;}connectModal(saved.id);return;}
  if(device.kind!=='robot'){closeModal();robotModal(null,{host:device.host,port:device.port,robot_id:'',agent_port:device.agent_port});return;}
  const created=await api('/api/robots',{host:device.host,port:device.port,username:'nvidia',robot_id:device.robot_id,agent_port:device.agent_port});
  closeModal();await refresh();connectModal(created.id);
 }catch(e){if($('#modal').open)modalError(e);else toast(e.message,'error');button.disabled=false;}
});
document.addEventListener('change',e=>{if(e.target.id==='discovery-network')scanDiscovery();});
$('#modal').addEventListener('close',()=>{if($('#modal').classList.contains('discovery-modal')){discoveryGeneration++;discoveryPending=false;$('#modal').classList.remove('discovery-modal');}});
