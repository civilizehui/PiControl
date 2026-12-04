'use strict';
let deploymentPackage='',deploymentRobot='',deploymentLabel='',deploymentSignature='';
let deploymentHistoryPage=null,deploymentHistoryCursor=null,deploymentHistoryLoading=false,deploymentHistoryBoot='',deploymentHistoryGeneration=0;
function renderDeployments(){
 $('#main').innerHTML=heading('POLICY DELIVERY','把新动作，部署到机器人','导入导出包，核对目标与空余键位，再部署和重新加载。',`<button data-deployment-guide>${icon('info')}使用文档</button>`)+`<div class="deployment-layout"><section class="panel deployment-import"><div class="panel-header"><h2>1 · 导入动作包</h2>${pill('ONNX → TensorRT','green')}</div><p class="section-description">最小包为同名 ONNX、策略 YAML、参考 JSON。推荐附 contract 和验收说明；TRT可在目标Orin自动构建。文件获取方式见右上角“使用文档”。</p><input type="file" id="deployment-file" accept=".zip" hidden><button class="primary" data-package-upload>${icon('upload')}选择ZIP动作包</button><details class="local-package"><summary>使用本机现有动作目录</summary><div class="form-field"><label for="package-path">完整目录路径</label><input type="text" id="package-path" placeholder="例如 /home/civilize/Pi_Workplace/my_action"></div><button data-package-local>读取目录</button></details><div class="form-field"><label for="deployment-package">已导入的动作包</label><select id="deployment-package"></select></div><div id="package-summary"></div></section><section class="panel deployment-target"><div class="panel-header"><h2>2 · 选择机器人并预检查</h2></div><div class="form-field"><label for="deployment-robot">部署到</label><select id="deployment-robot"></select></div><div class="form-field"><label for="deployment-label">动作显示名称</label><input type="text" id="deployment-label" value="${esc(deploymentLabel)}" placeholder="可填写中文名称"></div><p class="section-description">预检查不会停止运控。软件从实际运行目录读取配置，只分配已核对且空余的组合键，保留所有已有动作绑定。部署完成后需重新加载配置。</p><button class="primary" data-deployment-prepare>上传并预检查</button><div id="deployment-form-state" role="status"></div></section></div><section class="deployment-jobs"><div class="section-row"><h2>3 · 部署记录与加载</h2><span class="section-description">逐台反馈 · 页面关闭不撤销机器人端任务</span></div><div id="deployment-history-nav"></div><div id="deployment-jobs"></div></section>`;
 deploymentSignature='';paintDeployments();
}
function paintDeployments(){
 if(!$('#deployment-jobs'))return;
 const packages=state.packages||[],robots=state.robots.filter(r=>r.connection.ssh&&!r.gamepad_only);
 if(!packages.some(p=>p.id===deploymentPackage))deploymentPackage=packages[0]?.id||'';
 if(!robots.some(r=>r.id===deploymentRobot))deploymentRobot=robots[0]?.id||'';
 const ps=packages.map(p=>`<option value="${esc(p.id)}" ${p.id===deploymentPackage?'selected':''}>${esc(p.name)}</option>`).join('')||'<option value="">先导入动作包</option>';
 const rs=robots.map(r=>`<option value="${esc(r.id)}" ${r.id===deploymentRobot?'selected':''}>${esc(r.name)}${r.connection.fresh?'':' · 等待实时状态'}</option>`).join('')||'<option value="">暂无已连接机器人</option>';
 if($('#deployment-package').dataset.signature!==ps){$('#deployment-package').innerHTML=ps;$('#deployment-package').dataset.signature=ps;}
 if($('#deployment-robot').dataset.signature!==rs){$('#deployment-robot').innerHTML=rs;$('#deployment-robot').dataset.signature=rs;}
 const p=packages.find(p=>p.id===deploymentPackage);
 $('#package-summary').innerHTML=p?`<div class="package-facts"><strong>${esc(p.name)}</strong><p>${esc(p.algorithm)} · ${p.observations} → ${p.outputs} · ${number(p.duration,2)}秒参考</p><p>${p.files.length}个文件 · ${p.has_onnx?'目标机构建TRT':'目标机验证已有TRT'}</p>${pill(p.validation.includes('TEST')?'测试版 · 尚未完整验收':p.validation,p.validation.includes('TEST')?'amber':'')}<p class="section-description">实体动作验收：${esc(p.hardware_validation==='not_performed'?'尚未进行':p.hardware_validation)}；导入和部署不会自动执行动作。</p></div>`:'<div class="empty">导入后显示文件与接口检查结果。</div>';
 $('[data-deployment-prepare]').disabled=!p||!deploymentRobot||!robot(deploymentRobot)?.connection.fresh||robot(deploymentRobot)?.control_busy;
 if(deploymentHistoryBoot!==state.boot_id){deploymentHistoryGeneration++;deploymentHistoryPage=null;deploymentHistoryCursor=null;deploymentHistoryBoot=state.boot_id;}
 const current=state.deployments||[],currentById=new Map(current.map(j=>[j.id,j]));
 const active=current.filter(j=>!['prepared','installed','reloaded','rolled_back','failed'].includes(j.state));
 const rows=deploymentHistoryPage===null?current:[...active,...deploymentHistoryPage.map(j=>currentById.get(j.id)||j)];
 const jobs=[...new Map(rows.map(j=>[j.id,j])).values()].sort((a,b)=>b.created-a.created||b.id.localeCompare(a.id)),signature=JSON.stringify(jobs);
 const cursor=deploymentHistoryPage===null?state.deployments_cursor:deploymentHistoryCursor;
 const historyNav=`${deploymentHistoryPage!==null?'<button data-deployment-latest>返回最新记录</button>':''}${cursor?`<button data-deployment-older ${deploymentHistoryLoading?'disabled':''}>${deploymentHistoryLoading?'正在读取…':'查看更早记录'}</button>`:''}`;
 if($('#deployment-history-nav').dataset.signature!==historyNav){$('#deployment-history-nav').innerHTML=historyNav;$('#deployment-history-nav').dataset.signature=historyNav;}
 if(deploymentSignature===signature)return;deploymentSignature=signature;
 const selectedKeys=new Map($$('[data-deployment-key]').map(e=>[e.dataset.deploymentKey,e.value]));
 $('#deployment-jobs').innerHTML=jobs.map(j=>{
  const active=!['prepared','installed','reloaded','rolled_back','failed','unknown'].includes(j.state),plan=j.plan||{},receipt=j.receipt;
  return `<article class="panel deployment-job"><div class="deployment-job-heading"><div><h3>${esc(robotName(j.robot))} · ${esc(j.name||'动作包')}</h3><p>${esc(j.phase)}</p></div>${pill(({prepared:'可部署',installed:'待重新加载',reloaded:'已重新加载',rolled_back:'已回退',failed:'失败',unknown:'结果待核对'})[j.state]||'处理中',j.state==='failed'?'red':active||j.state==='unknown'?'amber':'green')}</div>${j.error?`<div class="connection-error">${esc(j.error)}</div>`:''}${j.state==='prepared'?`<div class="deployment-preview"><div><label for="key-${esc(j.id)}">自动选择空余键位</label><select id="key-${esc(j.id)}" data-deployment-key="${esc(j.id)}">${(plan.free_keys||[]).map(key=>`<option value="${esc(key)}" ${key===(selectedKeys.get(j.id)||plan.key)?'selected':''}>${esc(key.toUpperCase())}</option>`).join('')}</select></div><p>保留已有键位 · ${plan.build_from_onnx?'在此机器人构建TRT':'在此机器人验证TRT'} · 完成后需重新加载</p><button class="primary" data-deployment-apply="${esc(j.id)}">核对并部署</button></div><details><summary>查看目标文件</summary><div class="deployment-paths">${(plan.targets||[]).map(path=>`<p>${esc(path)}</p>`).join('')}</div></details>`:''}${receipt?`<p class="section-description">已分配 ${esc(receipt.key.toUpperCase())} · ${receipt.engine_verified?'目标机TRT检查通过':''} · 实体动作尚未验收</p><details><summary>备份与回退位置</summary><p class="deployment-paths">${esc(receipt.backup)}</p></details>`:''}<div class="deployment-job-actions">${['installed','rolled_back','failed'].includes(j.state)&&j.plan?`<button class="primary" data-deployment-restart="${esc(j.id)}">${j.state==='failed'?'重新加载原有运控':'重新加载配置'}</button>`:''}${receipt&&!j.rolled_back&&!active&&j.state!=='rolled_back'&&j.state!=='unknown'?`<button class="danger" data-deployment-rollback="${esc(j.id)}">回退此次部署</button>`:''}${j.state==='unknown'?`<button data-deployment-reconcile="${esc(j.id)}">读取原执行结果</button>`:''}</div><details ${active?'open':''}><summary>部署过程</summary><div class="deployment-job-log" tabindex="0">${(j.logs||[]).map(line=>`<div>${esc(line)}</div>`).join('')||'<div>等待处理…</div>'}</div></details></article>`;
 }).join('')||'<div class="panel empty">尚无部署记录。先导入一个动作包。</div>';
}
async function loadPackage(result){
 deploymentPackage=result.id;const response=await fetch('/api/packages',{cache:'no-store'});state.packages=(await response.json()).packages;paintDeployments();toast('动作包已导入，下一步选择机器人预检查','success');
}
async function showDeploymentGuide(){
 const response=await fetch(panelLanguage==='en'?'/deployment-guide.en.html':'/deployment-guide.html',{cache:'no-store'});
 if(!response.ok)throw new Error('使用文档暂时无法读取，请刷新后重试');
 modal('动作部署 · 使用文档',await response.text());
 $('#modal').classList.add('deployment-guide-modal');
 $('.modal-foot [data-close-modal]').textContent='关闭文档';
}
$('#modal').addEventListener('close',()=>$('#modal').classList.remove('deployment-guide-modal'));
function deploymentReview(id,operation){
 const j=state.deployments.find(j=>j.id===id)||deploymentHistoryPage?.find(j=>j.id===id);if(!j)return;
 const titles={apply:'核对动作部署',rollback:'回退此次部署',restart:'重新加载运控配置'},key=$(`[data-deployment-key="${id}"]`)?.value||j.plan?.key;
 modal(titles[operation],`<p class="subtitle">${esc(robotName(j.robot))} · ${esc(j.name)}</p>${operation==='apply'?`<p>将写入新动作文件和登记配置，分配空余键位 <b>${esc(key.toUpperCase())}</b>。已有动作和键位保留。</p>${j.plan?.walking?.can_patch?'<label class="ready-check"><input id="deploy-prefer-amp" type="checkbox" checked>启动时优先使用已安装的AMP行走策略，替代LR（与本次部署一起备份）</label>':''}`:''}<div class="modal-warning">${operation==='restart'?'会按预检查时记录的原有启动命令加载配置。请保持初始蹲姿和可靠支撑。':'此操作需要停止原有运控和自动拉起它的启动器，停止期间机器人会失去主动支撑。请先恢复初始蹲姿并使用可靠支撑。'} 不自动执行新动作。</div><label class="ready-check"><input id="deploy-site-ready" type="checkbox">已确认初始蹲姿、可靠支撑、有人看护并可立即停机</label>`,`<button class="primary" data-deployment-confirm="${esc(id)}" data-operation="${operation}" data-key="${esc(key||'')}" disabled>${operation==='apply'?'开始部署':titles[operation]}</button>`);
 $('#deploy-site-ready').onchange=e=>$('[data-deployment-confirm]').disabled=!e.target.checked;
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b||b.disabled)return;
 try{
  if(b.hasAttribute('data-deployment-guide'))await showDeploymentGuide();
  if(b.hasAttribute('data-package-upload'))$('#deployment-file').click();
  if(b.hasAttribute('data-package-local')){b.disabled=true;try{await loadPackage(await api('/api/deployments/import-local',{path:$('#package-path').value}));}finally{b.disabled=false;}}
  if(b.hasAttribute('data-deployment-prepare')){b.disabled=true;await api('/api/deployments/prepare',{package:deploymentPackage,robot:deploymentRobot,label:$('#deployment-label').value});toast('已开始上传和预检查');await refresh();paintDeployments();}
  for(const operation of ['apply','restart','rollback']){const id=b.dataset['deployment'+operation[0].toUpperCase()+operation.slice(1)];if(id)deploymentReview(id,operation);}
  if(b.dataset.deploymentConfirm){b.disabled=true;await api('/api/deployments/'+b.dataset.deploymentConfirm+'/'+b.dataset.operation,{key:b.dataset.key,stop_ready:true,prefer_amp:$('#deploy-prefer-amp')?.checked===true});deploymentHistoryGeneration++;deploymentHistoryPage=null;deploymentHistoryCursor=null;closeModal();toast('任务已提交，部署记录将逐步更新');await refresh();paintDeployments();}
  if(b.dataset.deploymentReconcile){await api('/api/deployments/'+b.dataset.deploymentReconcile+'/reconcile',{});await refresh();paintDeployments();}
 }catch(error){toast(error.message,'error');b.disabled=false;}
});
document.addEventListener('change',async e=>{
 try{
  if(e.target.id==='deployment-file'){
   const file=e.target.files[0];if(!file)return;if(file.size>200*1024*1024)throw new Error('ZIP动作包最大200MB');
   $('[data-package-upload]').disabled=true;$('#deployment-form-state').textContent='正在导入动作包…';
   try{const response=await fetch('/api/deployments/upload?name='+encodeURIComponent(file.name),{method:'POST',headers:{'X-Pi-Token':token},body:file});const result=await response.json();if(!response.ok)throw new Error(result.error);await loadPackage(result);}finally{$('[data-package-upload]').disabled=false;$('#deployment-form-state').textContent='';}
  }
  if(e.target.id==='deployment-package'){deploymentPackage=e.target.value;paintDeployments();}
  if(e.target.id==='deployment-robot'){deploymentRobot=e.target.value;paintDeployments();}
 }catch(error){toast(error.message,'error');}
});

document.addEventListener('click',async event=>{
 const button=event.target.closest('button');if(!button||button.disabled)return;
 if(button.hasAttribute('data-deployment-latest')){deploymentHistoryGeneration++;deploymentHistoryPage=null;deploymentHistoryCursor=null;paintDeployments();}
 if(button.hasAttribute('data-deployment-older')&&!deploymentHistoryLoading){
  const cursor=deploymentHistoryPage===null?state.deployments_cursor:deploymentHistoryCursor;
  if(!cursor)return;
  const boot=state.boot_id,generation=++deploymentHistoryGeneration;deploymentHistoryLoading=true;paintDeployments();
  try{
   const response=await fetch('/api/deployments?before='+encodeURIComponent(cursor),{cache:'no-store'});
   const result=await response.json();if(!response.ok)throw new Error(result.error||'读取历史失败');
   if(state.boot_id===boot&&generation===deploymentHistoryGeneration){deploymentHistoryPage=result.deployments;deploymentHistoryCursor=result.next_cursor;}
  }catch(error){toast(error.message,'error');}
  finally{deploymentHistoryLoading=false;paintDeployments();}
 }
});
