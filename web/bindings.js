'use strict';
let bindingContext=null,bindingGeneration=0;
function bindingDisabled(r){return !r?.connection?.ssh||!online(r)||!!r.connection.metadata?.inventory?.binding_error||!!r.gamepad_only||!!r.control_busy||!!r.deployment_busy||!!r.keyboard?.active||keyboardIsActive()||state.tasks.some(t=>t.robot===r.id&&!['completed','failed','cancelled','unverified'].includes(t.state));}
function bindingChanges(c=bindingContext){return Object.keys(c.draft).filter(id=>(c.result.bindings[id]||'')!==c.draft[id]).map(action=>({action,key:c.draft[action]}));}
async function openBindingEditor(action=null){
 const rid=actionRobot,r=robot(rid);if(bindingDisabled(r))return toast('请先连接机器人并结束键盘或任务占用','error');
 const generation=++bindingGeneration;bindingContext=null;modal('批量编辑键位','<p>正在读取键位配置…</p>');
 try{
  const result=await api(`/api/robots/${rid}/bindings`);
  if(generation!==bindingGeneration||!$('#modal').open||!online(robot(rid)))return;
  const actions=actionsFor(rid).map(a=>({id:a.id,label:a.label}));
  bindingContext={rid,result,actions,draft:{...Object.fromEntries(actions.map(a=>[a.id,''])),...result.bindings},search:action||'',history:[],saving:false,review:false};
  paintBindingEditor();
 }catch(error){if(generation===bindingGeneration)modalError(error);}
}
function bindingLabel(id,c=bindingContext){return c.actions.find(a=>a.id===id)?.label||id;}
function paintBindingEditor(){
 const c=bindingContext;if(!c)return;const changes=bindingChanges(c);$('#modal').classList.add('binding-batch-modal');
 const summary=`<p class="subtitle">${esc(robotName(c.rid))} · <span>${changes.length}</span> <span>项未保存修改</span></p>`;
 const note='<p class="binding-note">保存会自动备份机器人配置，不触发动作。重启机器人并重新连接后，新键位才会生效。</p>';
 if(c.review){
  modal('核对键位变更',summary+`<div class="binding-review-list"><table class="binding-table"><thead><tr><th>动作</th><th>原键位</th><th>新键位</th></tr></thead><tbody>${changes.map(x=>`<tr><td data-i18n-skip>${esc(bindingLabel(x.action,c))}<small>${esc(x.action)}</small></td><td>${esc(c.result.bindings[x.action]||'未分配')}</td><td>${esc(x.key||'未分配')}</td></tr>`).join('')}</tbody></table></div>`+note,'<button data-binding-back>返回编辑</button><button class="primary" data-binding-commit>确认保存全部</button>');return;
 }
 modal('批量编辑键位',summary+`${c.result.reason?`<p class="modal-warning">${esc(c.result.reason)}</p>`:''}<p class="binding-note">选择已占用键位会交换两个动作的键位；未分配动作接收键位时，原动作将释放该键位。所有修改先保留在草稿中。</p><div class="binding-toolbar"><input id="binding-search" aria-label="搜索键位动作" placeholder="搜索动作或键位" value="${esc(c.search)}"><button data-binding-all>显示全部</button><button data-binding-undo ${!c.history.length?'disabled':''}>撤销上一步</button><button data-binding-reset ${!changes.length?'disabled':''}>撤销全部修改</button></div><div class="binding-table-scroll"><table class="binding-table"><thead><tr><th>动作</th><th>原键位</th><th>新键位</th><th>操作</th></tr></thead><tbody id="binding-rows"></tbody></table></div>`+note,`<button class="primary" data-binding-review ${!changes.length||!c.result.editable?'disabled':''}>核对变更</button>`);
 paintBindingRows();
}
function paintBindingRows(){
 const c=bindingContext;if(!c||c.review)return;const query=c.search.toLowerCase();
 const rows=c.actions.filter(a=>[a.id,a.label,c.draft[a.id]].join(' ').toLowerCase().includes(query));
 $('#binding-rows').innerHTML=rows.map(a=>{
  const current=c.draft[a.id]||'',old=c.result.bindings[a.id]||'',keys=c.result.keys.map(k=>k.key);if(current&&!keys.includes(current))keys.push(current);
  return `<tr class="${old!==current?'binding-changed':''}"><td><strong data-i18n-skip>${esc(a.label)}</strong><small data-i18n-skip>${esc(a.id)}</small>${a.id in c.result.pending?'<span class="pill amber">待重启</span>':''}</td><td>${esc(old||'未分配')}</td><td><select data-i18n-skip data-binding-action="${esc(a.id)}" aria-label="${esc(a.label+(panelLanguage==='en'?' · New key':'的新键位'))}" ${!c.result.editable?'disabled':''}><option value="">${esc(translatePanelText('未分配'))}</option>${keys.map(key=>{const owner=Object.keys(c.draft).find(id=>id!==a.id&&c.draft[id]===key);const allowed=!owner||c.actions.some(a=>a.id===owner);return `<option value="${esc(key)}" ${key===current?'selected':''} ${!allowed?'disabled':''}>${esc(key)}${owner?' · '+esc(bindingLabel(owner,c))+' ↔':''}</option>`;}).join('')}</select></td><td><button class="small" data-binding-clear="${esc(a.id)}" ${!current||!c.result.editable?'disabled':''}>清空</button></td></tr>`;
 }).join('')||'<tr><td colspan="4" class="empty">暂无匹配的动作</td></tr>';
}
function changeBinding(action,key){
 const c=bindingContext;if(!c||c.saving||!c.result.editable)return;
 const previous=c.draft[action]||'';if(previous===key)return;
 const owner=key?Object.keys(c.draft).find(id=>id!==action&&c.draft[id]===key):null;
 if(owner&&(!c.actions.some(a=>a.id===owner)||(previous&&!c.result.keys.some(k=>k.key===previous))))return modalError(new Error('该键位无法交换，请先清空原键位'));
 c.history.push({...c.draft});if(c.history.length>100)c.history.shift();
 if(owner)c.draft[owner]=previous;c.draft[action]=key;paintBindingEditor();
}
async function commitBindings(){
 const c=bindingContext,generation=bindingGeneration;if(!c||c.saving||!c.review)return;
 if(bindingDisabled(robot(c.rid)))return modalError(new Error('机器人已断开或存在任务占用，请重新核对'));
 const changes=bindingChanges(c);if(!changes.length)return;
 c.saving=true;$$('#modal button').forEach(b=>b.disabled=true);
 try{
  await api(`/api/robots/${c.rid}/binding-save`,{changes,revision:c.result.revision});
  if(generation===bindingGeneration&&bindingContext===c){bindingContext=null;closeModal();}
  await refresh();if(view==='actions')renderActions();toast('键位配置已保存，重启机器人后生效','success');
 }catch(error){if(generation===bindingGeneration&&bindingContext===c){c.saving=false;paintBindingEditor();modalError(error);}}finally{c.saving=false;}
}
document.addEventListener('input',e=>{if(e.target.id==='binding-search'&&bindingContext){bindingContext.search=e.target.value;paintBindingRows();}});
document.addEventListener('change',e=>{if(e.target.matches('[data-binding-action]'))changeBinding(e.target.dataset.bindingAction,e.target.value);});
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b||b.disabled)return;
 if(b.hasAttribute('data-batch-bindings'))return openBindingEditor();
 const c=bindingContext;if(!c||c.saving)return;
 if(b.hasAttribute('data-binding-clear'))changeBinding(b.dataset.bindingClear,'');
 if(b.hasAttribute('data-binding-all')){c.search='';paintBindingEditor();}
 if(b.hasAttribute('data-binding-undo')&&c.history.length){c.draft=c.history.pop();paintBindingEditor();}
 if(b.hasAttribute('data-binding-reset')){c.history.push({...c.draft});c.draft={...Object.fromEntries(c.actions.map(a=>[a.id,''])),...c.result.bindings};paintBindingEditor();}
 if(b.hasAttribute('data-binding-review')){c.review=true;paintBindingEditor();}
 if(b.hasAttribute('data-binding-back')){c.review=false;paintBindingEditor();}
 if(b.hasAttribute('data-binding-commit'))await commitBindings();
});
// Keep unsaved drafts visible when the user closes accidentally; discarding is explicit.
function requestBindingClose(e){const c=bindingContext;if(!c)return;if(c.saving){e.preventDefault();e.stopImmediatePropagation();return;}if(!bindingChanges(c).length)return;e.preventDefault();e.stopImmediatePropagation();if($('#binding-discard'))return;const box=document.createElement('div');box.id='binding-discard';box.className='binding-discard';box.innerHTML='<span>有未保存的键位修改</span><button data-binding-keep>继续编辑</button><button class="danger" data-binding-discard>放弃修改并关闭</button>';$('.modal-body').append(box);box.scrollIntoView({block:'nearest'});}
document.addEventListener('click',e=>{if(e.target.closest('[data-close-modal]'))requestBindingClose(e);if(e.target.closest('[data-binding-keep]'))$('#binding-discard')?.remove();if(e.target.closest('[data-binding-discard]')){bindingContext=null;closeModal();}},true);
$('#modal').addEventListener('cancel',requestBindingClose);
$('#modal').addEventListener('close',()=>{bindingGeneration++;bindingContext=null;$('#modal').classList.remove('binding-batch-modal');});
