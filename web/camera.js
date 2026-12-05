'use strict';
let cameraFrameURL=null;
let cameraResolution=720,cameraFPS=30,cameraLastSequence=0,cameraFrameTimes=[];
function cameraReceivedFPS(now=performance.now()){
 cameraFrameTimes=cameraFrameTimes.filter(t=>now-t<=2000);
 return cameraFrameTimes.length<2?0:(cameraFrameTimes.length-1)*1000/Math.max(1,now-cameraFrameTimes[0]);
}
function cameraRateText(){return '实际接收帧率：'+cameraReceivedFPS().toFixed(1)+' FPS';}
let cameraRobot='',cameraDevices=[],cameraSession=null,cameraGeneration=0,cameraTimer=null,cameraPending=false,cameraMessage='选择机器人，读取摄像头后开启预览。';
function cameraConnectedRobots(){return state.robots.filter(r=>r.connection?.ssh&&online(r));}
function syncCameraRobots(){
 const connected=cameraConnectedRobots(),select=$('#camera-robot');if(!select)return;
 const next=connected.some(r=>r.id===cameraRobot)?cameraRobot:(connected[0]?.id||'');
 if(next!==cameraRobot){
  cameraRobot=next;cameraDevices=[];paintCameraDevices();
  stopCamera(next?'请读取此机器人的摄像头。':'暂无已连接机器人，请先在总览连接');
 }
 const signature=JSON.stringify(connected.map(r=>[r.id,r.name]));
 if(select.dataset.robots!==signature){select.dataset.robots=signature;select.innerHTML=connected.map(r=>`<option value="${esc(r.id)}">${esc(r.name)}</option>`).join('')||'<option value="">暂无已连接机器人</option>';}
 select.value=cameraRobot;
 if(!connected.length)cameraMessage='暂无已连接机器人，请先在总览连接';
}
function renderCamera(){
 $('#main').innerHTML=heading('ROBOT VISION','机器人视野','查看机器人摄像头画面，支持 ZED 双目相机的左眼、右眼与双目视图。',`<button data-nav="guide">${icon('info')}操作教程</button>`)+`<section class="panel camera-panel"><div class="camera-toolbar"><label>机器人 <select id="camera-robot" aria-label="摄像头机器人"></select></label><button data-camera-list>${icon('refresh')}读取摄像头</button><label>设备 <select id="camera-device" aria-label="摄像头设备"></select></label><label>画面 <select id="camera-view" aria-label="摄像头画面"><option value="left">左眼 / 单目</option><option value="right">右眼</option><option value="stereo">双目并排</option></select></label><label>清晰度 <select id="camera-resolution" aria-label="摄像头清晰度"><option value="720" ${cameraResolution===720?'selected':''}>720p · 默认</option><option value="480" ${cameraResolution===480?'selected':''}>480p</option></select></label><label>帧率 <select id="camera-fps" aria-label="摄像头帧率"><option value="30" ${cameraFPS===30?'selected':''}>30 FPS · 默认</option><option value="15" ${cameraFPS===15?'selected':''}>15 FPS</option></select></label><button class="primary" data-camera-start>开启预览</button><button data-camera-stop>关闭预览</button></div><p class="camera-quality-note">清晰度与帧率可分别调整，关闭预览后修改。实际效果取决于相机和网络；下方显示实际接收帧率与画面尺寸。</p>${cameraVision.controls()}<div class="camera-workspace"><div class="camera-view-pane"><div class="camera-stage"><img id="camera-image" alt="机器人摄像头实时画面" hidden><canvas id="camera-detections" aria-hidden="true" hidden></canvas><div id="camera-placeholder"><span class="camera-symbol">◎</span><h2>从机器人的视角看现场</h2><p>开启后显示实时画面，关闭后释放摄像头。</p></div><span id="camera-badge" class="camera-badge">未开启</span></div><p id="camera-status" role="status"></p><div class="camera-notes"><span>预览不改变机器人的控制来源或动作</span><span>离开页面或切入后台自动关闭</span><span>实时画面仅在本地展示，不自动录像</span></div></div>${typeof headControls==='function'?headControls():''}</div></section>`;
 paintCameraDevices();paintCamera();cameraVision.refresh();
}
function paintCameraDevices(){const select=$('#camera-device');if(!select)return;select.innerHTML=cameraDevices.map(d=>`<option value="${esc(d.device)}">${esc(d.name)} · ${esc(d.device)}</option>`).join('')||'<option value="">请先读取摄像头</option>';}
function paintCamera(){
 if(!$('#camera-status'))return;
 syncCameraRobots();
 const active=!!cameraSession,offline=!cameraConnectedRobots().some(r=>r.id===cameraRobot);
 $('#camera-status').textContent=cameraSession?cameraMessage+' · '+cameraRateText():cameraMessage;
 $('[data-camera-list]').disabled=cameraPending||active||offline;
 $('[data-camera-start]').disabled=cameraPending||active||offline||!cameraDevices.length;
 $('[data-camera-stop]').disabled=!active&&!cameraPending;
 $('#camera-robot').disabled=cameraPending||active||offline;$('#camera-device').disabled=cameraPending||active||offline;$('#camera-view').disabled=cameraPending||active||offline;
 $('#camera-resolution').disabled=cameraPending||active;$('#camera-fps').disabled=cameraPending||active;
 if(offline&&active)stopCamera('机器人连接中断，预览已关闭');
 if(typeof cameraVision!=='undefined')cameraVision.paint();
 if(typeof paintHead==='function')paintHead();
}
async function stopCamera(message='预览已关闭，摄像头已释放'){
 cameraGeneration++;clearTimeout(cameraTimer);const previous=cameraSession;cameraSession=null;cameraPending=false;cameraMessage=message;cameraLastSequence=0;cameraFrameTimes=[];
 if(typeof cameraVision!=='undefined')cameraVision.reset();
 if(cameraFrameURL){URL.revokeObjectURL(cameraFrameURL);cameraFrameURL=null;}
 const img=$('#camera-image');if(img){img.hidden=true;img.removeAttribute('src');$('#camera-placeholder').hidden=false;$('#camera-badge').textContent='未开启';}paintCamera();
 if(previous)try{await fetch(`/api/robots/${previous.robot}/camera/stop`,{method:'POST',headers:{'Content-Type':'application/json','X-Pi-Token':token},body:JSON.stringify({id:previous.id}),keepalive:true});}catch{}
}
async function cameraTick(generation){
 const session=cameraSession;if(!session||generation!==cameraGeneration)return;
 const started=performance.now();
 const vision=typeof cameraVision==='undefined'?null:cameraVision;
 const revision=vision?.enabled?vision.revision:null;
 const query=revision!==null?'&confidence='+(vision.confidence/100):'';
 try{
  const res=await fetch(`/api/robots/${session.robot}/camera/frame?id=${encodeURIComponent(session.id)}&after=${cameraLastSequence}${query}`,{cache:'no-store',signal:AbortSignal.timeout(5000)});
  if(!res.ok)throw new Error((await res.json()).error||'画面读取失败');
  if(generation!==cameraGeneration)return;
  if(res.status!==204){
   const sequence=Number(res.headers.get('X-Frame-Sequence'));
   const blob=await res.blob();if(generation!==cameraGeneration)return;
   if(Number.isSafeInteger(sequence)&&sequence>cameraLastSequence){
    const img=$('#camera-image');if(!img)return;
    cameraLastSequence=sequence;cameraFrameTimes.push(performance.now());
    const width=Number(res.headers.get('X-Frame-Width')),height=Number(res.headers.get('X-Frame-Height'));
    const result=revision!==null?JSON.parse(res.headers.get('X-Pi-Vision')||'null'):null;
    const previousURL=cameraFrameURL;const frameURL=URL.createObjectURL(blob);cameraFrameURL=frameURL;
    img.onload=result?()=>{
     if(generation===cameraGeneration&&frameURL===cameraFrameURL&&revision===vision.revision){
      vision.draw(result,width||img.naturalWidth,height||img.naturalHeight);
     }
    }:null;
    img.src=frameURL;
    if(previousURL)URL.revokeObjectURL(previousURL);img.hidden=false;$('#camera-placeholder').hidden=true;
    $('#camera-badge').textContent='● 实时 · '+new Date().toLocaleTimeString('zh-CN',{hour12:false});
    cameraMessage='正在预览 · '+session.device+' · '+width+' × '+height+' · '+session.resolution+'p / '+session.fps+' FPS';
    if(height<session.resolution)cameraMessage+=' · 相机实际分辨率低于所选档位';
   }
  }
  paintCamera();
  const displayFPS=vision?.enabled?Math.min(8,session.fps):session.fps;
  cameraTimer=setTimeout(()=>cameraTick(generation),Math.max(0,1000/displayFPS-(performance.now()-started)));
 }catch(e){
  if(generation!==cameraGeneration)return;
  if(revision!==null&&e.name==='TimeoutError'){
   if(revision===vision.revision){
    vision.reset();vision.detail='视觉识别超时，已恢复普通预览。';vision.paint();
   }
   cameraTimer=setTimeout(()=>cameraTick(generation),0);
  }else stopCamera(e.message);
 }
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b||b.disabled)return;
 try{
  if(b.hasAttribute('data-camera-stop'))await stopCamera();
  if(b.hasAttribute('data-camera-list')){
   const generation=++cameraGeneration,rid=cameraRobot;
   cameraPending=true;cameraMessage='正在读取机器人摄像头…';paintCamera();
   try{const result=await api(`/api/robots/${rid}/camera/list`);if(generation!==cameraGeneration||rid!==cameraRobot||view!=='camera')return;cameraDevices=result.devices;cameraMessage=cameraDevices.length?'已找到 '+cameraDevices.length+' 个图像设备。选择画面后开启预览。':'未找到摄像头，请检查 USB 连接与设备权限。';paintCameraDevices();}catch(e){if(generation===cameraGeneration)throw e;}finally{if(generation===cameraGeneration){cameraPending=false;paintCamera();}}
  }
  if(b.hasAttribute('data-camera-start')){
   const generation=++cameraGeneration,rid=cameraRobot;cameraPending=true;cameraMessage='正在打开摄像头…';paintCamera();
   try{
    const result=await api(`/api/robots/${rid}/camera/start`,{device:$('#camera-device').value,view:$('#camera-view').value,resolution:cameraResolution,fps:cameraFPS});
    if(generation!==cameraGeneration||view!=='camera'||document.hidden){await api(`/api/robots/${rid}/camera/stop`,{id:result.id});return;}
    cameraLastSequence=0;cameraFrameTimes=[];cameraSession={...result,robot:rid};cameraTick(generation);
   }finally{if(generation===cameraGeneration){cameraPending=false;paintCamera();}}
  }
 }catch(e){cameraMessage=e.message;cameraPending=false;paintCamera();toast(e.message,'error');}
});
document.addEventListener('change',e=>{
 if(e.target.id==='camera-resolution'&&!cameraSession&&!cameraPending){const n=Number(e.target.value);if([480,720].includes(n))cameraResolution=n;}
 if(e.target.id==='camera-fps'&&!cameraSession&&!cameraPending){const n=Number(e.target.value);if([15,30].includes(n))cameraFPS=n;}
 if(e.target.id==='camera-robot'){stopCamera();cameraRobot=e.target.value;cameraDevices=[];cameraMessage='请读取此机器人的摄像头。';paintCameraDevices();paintCamera();}});
window.addEventListener('pagehide',()=>stopCamera());
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopCamera('页面已转入后台，预览已关闭');});
