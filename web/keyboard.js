'use strict';
const speedNames=['低','中','高','最大'];
// Explicit user-selected normalized inputs, independent of the display labels.
const keyboardGears={forward:[.215,.233,.251,.264],left:[.393,.396,.399,.402],turn:[.520,.580,.640,.700]};
let movementGear=1,turnGear=2;
function keyboardMagnitude(axis,gear){return keyboardGears[axis][gear];}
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
function speedSlider(kind,label,gear){return `<div class="speed-control" data-speed-control="${kind}" data-level="${gear}"><div class="speed-heading"><label for="speed-${kind}">${label}</label><strong data-speed-label="${kind}"></strong></div><div class="speed-track"><div class="speed-fill"></div><div class="speed-particles" aria-hidden="true">${Array.from({length:12},(_,i)=>`<i></i>`).join('')}</div><div class="speed-dots" aria-hidden="true"><i></i><i></i><i></i><i></i></div><input type="range" id="speed-${kind}" data-speed="${kind}" aria-label="${label}档位" min="0" max="3" step="1" value="${gear}"></div><div class="speed-ticks"><span>低</span><span>中</span><span>高</span><span>最大</span></div></div>`;}
function keyboardMarkup(r){return `<section class="keyboard-panel"><div class="keyboard-info"><div class="eyebrow">KEYBOARD DRIVE</div><h2>键盘控制 · ${esc(r?.name||'选择机器人')}</h2><p id="keyboard-hint"></p><p id="walking-state"></p><label class="keyboard-ready"><input id="keyboard-site" type="checkbox">现场已准备，可安全行走并立即停机</label><div class="keyboard-buttons"><button class="small" data-keyboard-prepare="stand">站立</button><button class="small" data-keyboard-prepare="ready">动作准备</button><button class="primary" data-keyboard-toggle>启用键盘</button></div></div><div class="keyboard-pad" aria-label="键盘方向键"><div><kbd class="turn-key" data-drive="KeyQ">Q ↶</kbd><kbd data-drive="KeyW">W ↑</kbd><kbd class="turn-key" data-drive="KeyE">E ↷</kbd></div><div><kbd data-drive="KeyA">A ←</kbd><kbd data-drive="KeyS">S ↓</kbd><kbd data-drive="KeyD">D →</kbd></div><small>W/S 前进后退 · A/D 左右横移<br>Q/E 左右转向（右摇杆）<br>松键回中 · 空格回中 · Esc 停用</small></div><div class="keyboard-speeds">${speedSlider('move','移动速度',movementGear)}${speedSlider('turn','转向速度',turnGear)}</div><div id="keyboard-state" role="status"></div></section>`;}
function paintSpeedSliders(){
 for(const [kind,gear] of [['move',movementGear],['turn',turnGear]]){
  const box=$(`[data-speed-control="${kind}"]`),input=$(`#speed-${kind}`);if(!box)continue;
  box.dataset.level=gear;box.style.setProperty('--fill',`calc(13px + (100% - 26px) * ${gear/3})`);box.style.setProperty('--duration',(3.4-gear*.85)+'s');box.style.setProperty('--particle-opacity',.25+gear*.23);
  box.style.setProperty('--particle-count',[3,6,9,12][gear]);
  box.querySelectorAll('.speed-particles i').forEach((particle,index)=>particle.hidden=index>=[3,6,9,12][gear]);
  input.value=gear;input.disabled=keyboardIsActive();input.setAttribute('aria-valuetext',speedNames[gear]+'档');
  $(`[data-speed-label="${kind}"]`).textContent=speedNames[gear];
 }
}
function paintKeyboardIndicator(){
 const badge=$('#keyboard-active');if(badge)badge.hidden=!keyboardState.id;
}
function paintKeyboard(){
 paintKeyboardIndicator();
 const button=$('[data-keyboard-toggle]');if(!button)return;
 const r=robot(actionRobot),active=!!keyboardState.id,hint=keyboardHint(r);
 paintSpeedSliders();
 button.disabled=keyboardState.pending||(!active&&!!hint);button.textContent=keyboardState.pending?'正在启用…':active?'停用键盘':'启用键盘';button.classList.toggle('danger',active);
 $('#keyboard-hint').textContent=active?'低速控制已启用；保持当前页面在前台。':hint||'已就绪，勾选现场条件后启用。';
 const policy=live(r)?.controller?.policy;$('#walking-state').textContent=policy?'策略日志：'+policy.name.toUpperCase()+' · '+policy.algorithm.toUpperCase():'策略日志：连接后读取本次启动记录';
 $('#keyboard-state').textContent=active?'键盘输入已启用':keyboardState.message?'键盘输入已停止':'未启用';
 $$('[data-drive]').forEach(el=>{const code=el.dataset.drive,aliases={KeyW:'ArrowUp',KeyS:'ArrowDown',KeyA:'ArrowLeft',KeyD:'ArrowRight'};el.classList.toggle('pressed',keyboardState.keys.has(code)||keyboardState.keys.has(aliases[code]));});
 const stand=$('[data-keyboard-prepare="stand"]'),ready=$('[data-keyboard-prepare="ready"]');
 stand.disabled=!!motionHint(r)||live(r)?.pose!=='crouch';ready.disabled=!!motionHint(r)||live(r)?.pose!=='stand'||live(r)?.controller?.name==='running';
}
function keyboardAxes(){const k=keyboardState.keys,m=movementGear,t=turnGear;return {forward:keyboardMagnitude('forward',m)*(Number(k.has('KeyW')||k.has('ArrowUp'))-Number(k.has('KeyS')||k.has('ArrowDown'))),left:keyboardMagnitude('left',m)*(Number(k.has('KeyA')||k.has('ArrowLeft'))-Number(k.has('KeyD')||k.has('ArrowRight'))),turn:keyboardMagnitude('turn',t)*(Number(k.has('KeyQ'))-Number(k.has('KeyE')))};}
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
 try{await fetch(apiURL(`/api/robots/${rid}/keyboard/stop`),{method:'POST',headers:{'X-Pi-Token':token,'Content-Type':'application/json'},body:JSON.stringify({id}),keepalive:true});}catch{}
}
function checkKeyboardState(){
 if(!keyboardState.id)return;
 const r=robot(keyboardState.robot),s=r?.keyboard;if(online(r)&&live(r)?.fsm===5&&live(r)?.control?.owner==='agent'&&(!s?.active||s.id!==keyboardState.id)&&performance.now()-keyboardState.readyAt<2000)return;
 if(!online(r)||!s?.active||s.id!==keyboardState.id||live(r)?.fsm!==5||live(r)?.control?.owner!=='agent'||value(r,'battery')===null||value(r,'battery')<25)stopKeyboard(s?.reason||'控制条件变化，键盘已停用');
}
document.addEventListener('click',async e=>{
 if(e.target.closest('[data-keyboard-stop-global]')){await stopKeyboard();return;}
 const toggle=e.target.closest('[data-keyboard-toggle]');if(toggle&&!toggle.disabled){if(keyboardState.id)await stopKeyboard();else await startKeyboard();}
 const prepare=e.target.closest('[data-keyboard-prepare]');if(prepare&&!prepare.disabled)review([{id:uid(),kind:prepare.dataset.keyboardPrepare}],[actionRobot]);
});
document.addEventListener('keydown',e=>{
 if(!keyboardState.id)return;
 if(e.code==='Escape'){e.preventDefault();stopKeyboard();return;}
 if(e.target.closest('input,textarea,select,[contenteditable="true"],#operation-assistant')||$('#modal').open||e.isComposing)return;
 if(e.code==='Space'){e.preventDefault();keyboardState.keys.clear();sendKeyboard(true);paintKeyboard();return;}
 if(!keyboardCodes.has(e.code))return;e.preventDefault();if(e.repeat)return;
 keyboardState.keys.add(e.code);sendKeyboard();paintKeyboard();
});
document.addEventListener('keyup',e=>{if(!keyboardCodes.has(e.code))return;keyboardState.keys.delete(e.code);if(keyboardState.id){e.preventDefault();sendKeyboard(true);paintKeyboard();}});
window.addEventListener('blur',()=>stopKeyboard('页面失焦，键盘已停用'));
window.addEventListener('pagehide',()=>stopKeyboard('页面已关闭'));
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopKeyboard('页面转入后台，键盘已停用');});
document.addEventListener('focusin',e=>{if(keyboardState.id&&e.target.matches('input,textarea,select,[contenteditable="true"]')){keyboardState.keys.clear();sendKeyboard(true);paintKeyboard();}});


document.addEventListener('input',e=>{
 const kind=e.target.dataset.speed;if(!kind)return;
 const gear=Number(e.target.value);if(keyboardIsActive()||!Number.isInteger(gear)||gear<0||gear>3){paintSpeedSliders();return;}
 if(kind==='move')movementGear=gear;else if(kind==='turn')turnGear=gear;
 paintSpeedSliders();
});
