'use strict';
const headState={id:null,robot:'',target:[0,0],angles:null,timer:null,pending:false,inflight:false,seq:0,generation:0,message:'启用后拖动滑杆，头部会缓慢移到目标角度。'};
function headAngleText(axis,value){if(!Number.isFinite(value))return '—';return Math.abs(value)<.05?'居中':(axis===0?(value>0?'左转':'右转'):(value>0?'低头':'抬头'))+' '+Math.abs(value).toFixed(1)+'°';}
function headControls(){return `<section class="head-control" aria-label="头部控制"><div class="head-control-title"><div><h2>头部控制</h2><p>左右各80° · 上下各45° · 最高8°/秒</p></div><span id="head-active" class="pill">未启用</span></div><div class="head-sliders">${[['yaw','左右转头','左80°','右80°',80],['pitch','上下俯仰','抬头45°','低头45°',45]].map(([axis,label,left,right,limit])=>`<label class="head-slider"><span><strong>${label}</strong><output id="head-${axis}-actual">实际角度：—</output></span><div id="head-${axis}-rail" class="head-position-rail"><span class="head-position-line" aria-hidden="true"></span><span id="head-${axis}-marker" class="head-target-marker" aria-hidden="true" hidden></span><span id="head-${axis}-thumb" class="head-measured-thumb" aria-hidden="true" hidden></span><input id="head-${axis}" type="range" min="-${limit}" max="${limit}" step="0.1" value="0" aria-label="${label}" aria-describedby="head-${axis}-actual head-${axis}-target" disabled></div><span class="head-range-labels"><small>${left}</small><small>0°</small><small>${right}</small></span><small id="head-${axis}-target">目标角度：—</small></label>`).join('')}</div><p class="head-position-legend">实心圆点跟随头部实际角度，细线标记显示目标位置。</p><div class="head-control-actions"><label><input id="head-site-ready" type="checkbox">机器人已站稳，头部周围无遮挡</label><button class="primary" data-head-start>启用头部控制</button><button data-head-center disabled>缓慢回中</button><button data-head-stop disabled>停止头部控制</button></div><p id="head-status" role="status"></p></section>`;}
function paintHead(){
 if(!$('#head-status'))return;
 const r=robot(cameraRobot),other=r?.head?.active&&r.head.id!==headState.id;
 const active=!!headState.id,available=r&&online(r)&&r.connection?.ssh;
 if(active&&(!available||headState.robot!==cameraRobot)){stopHead('机器人连接中断或目标已切换');return;}
 const actual=active?headState.angles:(live(r)?.telemetry?.joints?.value?['Head_Yaw','Head_Pitch'].map(n=>Number(live(r).telemetry.joints.value[n]?.[0])*180/Math.PI):null);
 if(!active&&actual?.every(Number.isFinite))headState.target=actual.map((v,i)=>Math.max(-[80,45][i],Math.min([80,45][i],v)));
 for(const [i,axis] of ['yaw','pitch'].entries()){
  const prefix='#head-'+axis,slider=$(prefix),thumb=$(prefix+'-thumb'),marker=$(prefix+'-marker'),rail=$(prefix+'-rail');
  const limit=[80,45][i],direction=i===0?-1:1;
  const position=value=>50+Math.max(-limit,Math.min(limit,value))*direction/limit*50;
  slider.disabled=!active||headState.pending;
  // The native input selects a target; only measured joint feedback moves the visible thumb.
  slider.value=direction*headState.target[i];
  rail.classList.toggle('head-following',active);
  thumb.hidden=!Number.isFinite(actual?.[i]);
  if(!thumb.hidden)thumb.style.left=position(actual[i])+'%';
  marker.hidden=!active;marker.style.left=position(headState.target[i])+'%';
  $(prefix+'-target').textContent='目标角度：'+(active?headAngleText(i,headState.target[i]):'—');
  $(prefix+'-actual').textContent='实际角度：'+headAngleText(i,actual?.[i]);
  slider.setAttribute('aria-valuetext',$(prefix+'-target').textContent+'；'+$(prefix+'-actual').textContent);
 }
 $('[data-head-start]').disabled=!available||active||other||headState.pending||!$('#head-site-ready').checked||r?.keyboard?.active||r?.control_busy||r?.deployment_busy;
 $('[data-head-stop]').disabled=!active&&!headState.pending;
 $('[data-head-center]').disabled=!active;
 $('#head-site-ready').disabled=active||headState.pending;
 $('#head-active').textContent=active?'已启用':other?'其他窗口控制中':'未启用';
 $('#head-active').className='pill'+(active?' green':'');
 $('#head-status').textContent=r?.keyboard?.active?'请先停用键盘，再启用头部控制。':headState.message;
 if(active||headState.pending)$('#camera-robot').disabled=true;
}
async function sendHead(generation){
 if(!headState.id||headState.inflight||generation!==headState.generation)return;
 headState.inflight=true;
 try{
  const result=await api(`/api/robots/${headState.robot}/head/input`,{id:headState.id,seq:++headState.seq,angles:[...headState.target],sent_at:Date.now()/1000});
  if(generation!==headState.generation)return;
  if(!result.active)throw new Error(result.reason||'头部控制已停止');
  headState.angles=result.angles;
  headState.message='按目标角度平滑转动；离开页面或窗口失焦后停止。';paintHead();
 }catch(e){if(generation===headState.generation)stopHead(e.message);}
 finally{if(generation===headState.generation)headState.inflight=false;}
}
async function stopHead(message='头部控制已停止'){
 const previous={id:headState.id,robot:headState.robot};
 headState.generation++;clearInterval(headState.timer);headState.id=null;headState.timer=null;headState.pending=false;headState.inflight=false;headState.message=message;paintHead();
 if(previous.id)try{await fetch(apiURL(`/api/robots/${previous.robot}/head/stop`),{method:'POST',headers:{'Content-Type':'application/json','X-Pi-Token':token},body:JSON.stringify({id:previous.id}),keepalive:true});}catch{}
}
document.addEventListener('input',e=>{
 const i=e.target.id==='head-yaw'?0:e.target.id==='head-pitch'?1:-1;
 if(i<0||!headState.id||headState.pending)return;
 const value=Number(e.target.value)*(i===0?-1:1);
 if(Number.isFinite(value)&&Math.abs(value)<=[80,45][i]){headState.target[i]=value;paintHead();}
});
document.addEventListener('change',e=>{if(e.target.id==='head-site-ready')paintHead();});
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b||b.disabled)return;
 if(b.hasAttribute('data-head-stop'))return stopHead();
 if(b.hasAttribute('data-head-center')&&headState.id){headState.target=[0,0];paintHead();return;}
 if(!b.hasAttribute('data-head-start'))return;
 const generation=++headState.generation,rid=cameraRobot;
 headState.pending=true;headState.message='正在读取头部角度…';paintHead();
 try{
  const result=await api(`/api/robots/${rid}/head/start`,{site_ready:$('#head-site-ready').checked});
  if(generation!==headState.generation||view!=='camera'||document.hidden||rid!==cameraRobot){await api(`/api/robots/${rid}/head/stop`,{id:result.id});return;}
  headState.id=result.id;headState.robot=rid;headState.target=[...result.angles];headState.angles=result.angles;headState.seq=0;
  headState.timer=setInterval(()=>sendHead(generation),150);sendHead(generation);
 }catch(e){if(generation===headState.generation){headState.message=e.message;toast(e.message,'error');}}
 finally{if(generation===headState.generation){headState.pending=false;paintHead();}}
});
window.addEventListener('pagehide',()=>stopHead());
window.addEventListener('blur',()=>stopHead('窗口失焦，头部控制已停止'));
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopHead('页面已转入后台，头部控制已停止');});
document.addEventListener('keydown',e=>{if(e.key==='Escape')stopHead();});
