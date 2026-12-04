'use strict';
let keyboardTurn=.5;
let keyboardState={id:null,robot:null,seq:0,readyAt:0,generation:0,keys:new Set(),timer:null,pending:false,sending:false,message:''};
const keyboardCodes=new Set(['KeyW','KeyS','KeyA','KeyD','KeyQ','KeyE','ArrowUp','ArrowDown','ArrowLeft','ArrowRight']);
function keyboardIsActive(){return !!keyboardState.id||keyboardState.pending;}
function keyboardHint(r){
 if(!online(r))return '先连接机器人，再使用键盘。';
 if(r.gamepad_only)return '该机器人保留手柄输入。';
 if(!r.connection.metadata?.keyboard?.enabled)return '机器人尚未开放摇杆输入，需先核对并启用机器人摇杆接口。';
 if(motionHint(r))return motionHint(r);
 const l=live(r);if(l.pose!=='stand')return '先站立，再点击“动作准备”。';
 if(l.controller?.name!=='running')return '站稳后点击“动作准备”，再启用键盘。';
 return '';
}
function keyboardMarkup(r){return `<section class="keyboard-panel"><div class="keyboard-info"><div class="eyebrow">KEYBOARD DRIVE</div><h2>键盘控制 · ${esc(r?.name||'选择机器人')}</h2><p id="keyboard-hint"></p><p id="walking-state"></p><label class="keyboard-turn-level">转向强度 <select id="keyboard-turn" aria-label="转向强度">${[[.4,'柔和'],[.5,'标准'],[.55,'较强']].map(([v,label])=>`<option value="${v}" ${v===keyboardTurn?'selected':''}>${label}</option>`).join('')}</select><small>停用键盘后可调整</small></label><label class="keyboard-ready"><input id="keyboard-site" type="checkbox">现场已准备，可安全行走并立即停机</label><div class="keyboard-buttons"><button class="small" data-keyboard-prepare="stand">站立</button><button class="small" data-keyboard-prepare="ready">动作准备</button><button class="primary" data-keyboard-toggle>启用键盘</button></div></div><div class="keyboard-pad" aria-label="键盘方向键"><div><kbd class="turn-key" data-drive="KeyQ">Q ↶</kbd><kbd data-drive="KeyW">W ↑</kbd><kbd class="turn-key" data-drive="KeyE">E ↷</kbd></div><div><kbd data-drive="KeyA">A ←</kbd><kbd data-drive="KeyS">S ↓</kbd><kbd data-drive="KeyD">D →</kbd></div><small>W/S 前进后退 · A/D 左右横移<br>Q/E 左右转向（右摇杆）<br>松键即停 · 空格回中 · Esc 停用</small></div><div id="keyboard-state" role="status"></div></section>`;}
function paintKeyboard(){
 const button=$('[data-keyboard-toggle]');if(!button)return;
 const r=robot(actionRobot),active=!!keyboardState.id,hint=keyboardHint(r);
 $('#keyboard-turn').disabled=keyboardState.pending||active;
 button.disabled=keyboardState.pending||(!active&&!!hint);button.textContent=keyboardState.pending?'正在启用…':active?'停用键盘':'启用键盘';button.classList.toggle('danger',active);
 $('#keyboard-hint').textContent=active?'低速控制已启用；保持当前页面在前台。':hint||'已就绪，勾选现场条件后启用。';
 const policy=live(r)?.controller?.policy;$('#walking-state').textContent=policy?'策略日志：'+policy.name.toUpperCase()+' · '+policy.algorithm.toUpperCase():'策略日志：连接后读取本次启动记录';
 $('#keyboard-state').textContent=active?(keyboardState.keys.size?'正在发送方向输入':'键盘已启用 · 当前静止'):keyboardState.message||'未启用';
 $$('[data-drive]').forEach(el=>{const code=el.dataset.drive,aliases={KeyW:'ArrowUp',KeyS:'ArrowDown',KeyA:'ArrowLeft',KeyD:'ArrowRight'};el.classList.toggle('pressed',keyboardState.keys.has(code)||keyboardState.keys.has(aliases[code]));});
 const stand=$('[data-keyboard-prepare="stand"]'),ready=$('[data-keyboard-prepare="ready"]');
 stand.disabled=!!motionHint(r)||live(r)?.pose!=='crouch';ready.disabled=!!motionHint(r)||live(r)?.pose!=='stand'||live(r)?.controller?.name==='running';
}
function keyboardAxes(){const k=keyboardState.keys;return {forward:.2*(Number(k.has('KeyW')||k.has('ArrowUp'))-Number(k.has('KeyS')||k.has('ArrowDown'))),left:.4*(Number(k.has('KeyA')||k.has('ArrowLeft'))-Number(k.has('KeyD')||k.has('ArrowRight'))),turn:keyboardTurn*(Number(k.has('KeyQ'))-Number(k.has('KeyE')))};}
async function sendKeyboard(urgent=false){
 const kb=keyboardState;if(!kb.id||kb.sending&&!urgent)return;
 const id=kb.id,robotId=kb.robot;kb.sending=true;
 try{await api(`/api/robots/${robotId}/keyboard/input`,{id,seq:++kb.seq,axes:keyboardAxes(),sent_at:Date.now()/1000});}
 catch(e){if(keyboardState.id===id){await stopKeyboard(e.message);toast(e.message,'error');}}
 finally{kb.sending=false;}
}
async function startKeyboard(){
 if(!$('#keyboard-site')?.checked)return toast('请先确认现场准备条件','error');
 if(keyboardHint(robot(actionRobot)))return toast(keyboardHint(robot(actionRobot)),'error');
 const generation=++keyboardState.generation;
 keyboardState.pending=true;keyboardState.robot=actionRobot;keyboardState.message='';paintKeyboard();paintActionButtons();
 try{
  const rid=actionRobot,result=await api(`/api/robots/${rid}/keyboard/start`,{site_ready:true});
  if(generation!==keyboardState.generation||view!=='actions'||actionRobot!==rid||document.hidden||$('#modal').open){await api(`/api/robots/${rid}/keyboard/stop`,{id:result.id});return;}
  Object.assign(keyboardState,{id:result.id,robot:rid,seq:0,readyAt:performance.now(),sending:false,keys:new Set()});
  keyboardState.timer=setInterval(()=>sendKeyboard(),150);await sendKeyboard();
 }catch(e){keyboardState.message=e.message;toast(e.message,'error');}
 finally{keyboardState.pending=false;if(!keyboardState.id)keyboardState.robot=null;paintKeyboard();paintActionButtons();}
}
async function stopKeyboard(reason='键盘已停用'){
 const kb=keyboardState,id=kb.id,rid=kb.robot;
 kb.generation++;
 clearInterval(kb.timer);kb.keys.clear();kb.id=null;kb.robot=null;kb.message=reason;paintKeyboard();paintActionButtons();
 if(!id)return;
 try{await fetch(`/api/robots/${rid}/keyboard/stop`,{method:'POST',headers:{'X-Pi-Token':token,'Content-Type':'application/json'},body:JSON.stringify({id}),keepalive:true});}catch{}
}
function checkKeyboardState(){
 if(!keyboardState.id)return;
 const r=robot(keyboardState.robot),s=r?.keyboard;if(online(r)&&live(r)?.fsm===5&&live(r)?.control?.owner==='agent'&&(!s?.active||s.id!==keyboardState.id)&&performance.now()-keyboardState.readyAt<2000)return;
 if(!online(r)||!s?.active||s.id!==keyboardState.id||live(r)?.fsm!==5||live(r)?.control?.owner!=='agent'||value(r,'battery')===null||value(r,'battery')<25)stopKeyboard(s?.reason||'控制条件变化，键盘已停用');
}
document.addEventListener('click',async e=>{
 const toggle=e.target.closest('[data-keyboard-toggle]');if(toggle&&!toggle.disabled){if(keyboardState.id)await stopKeyboard();else await startKeyboard();}
 const prepare=e.target.closest('[data-keyboard-prepare]');if(prepare&&!prepare.disabled)review([{id:uid(),kind:prepare.dataset.keyboardPrepare}],[actionRobot]);
});
document.addEventListener('keydown',e=>{
 if(!keyboardState.id)return;
 if(e.code==='Escape'){e.preventDefault();stopKeyboard();return;}
 if(e.target.closest('input,textarea,select,[contenteditable="true"]')||$('#modal').open||e.isComposing)return;
 if(e.code==='Space'){e.preventDefault();keyboardState.keys.clear();sendKeyboard(true);paintKeyboard();return;}
 if(!keyboardCodes.has(e.code))return;e.preventDefault();if(e.repeat)return;
 keyboardState.keys.add(e.code);sendKeyboard();paintKeyboard();
});
document.addEventListener('keyup',e=>{if(!keyboardCodes.has(e.code))return;keyboardState.keys.delete(e.code);if(keyboardState.id){e.preventDefault();sendKeyboard(true);paintKeyboard();}});
window.addEventListener('blur',()=>stopKeyboard('页面失焦，键盘已停用'));
window.addEventListener('pagehide',()=>stopKeyboard('页面已关闭'));
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopKeyboard('页面转入后台，键盘已停用');});
document.addEventListener('focusin',e=>{if(keyboardState.id&&(e.target.matches('input[type="text"],input[type="number"],input[type="password"],textarea,select')||$('#modal').open))stopKeyboard('进入输入框，键盘已停用');});

document.addEventListener('change',e=>{if(e.target.id==='keyboard-turn'&&[.4,.5,.55].includes(Number(e.target.value))){keyboardTurn=Number(e.target.value);keyboardState.message='转向强度已更新';paintKeyboard();}});
