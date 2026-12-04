const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const nodes={},events={},win={},requests=[];let timer,feedback=[1,2];
for(const k of ['#head-status','#head-site-ready','#head-active','#camera-robot','[data-head-start]','[data-head-stop]','[data-head-center]',...['yaw','pitch'].flatMap(axis=>['','-target','-actual','-rail','-thumb','-marker'].map(suffix=>'#head-'+axis+suffix))])nodes[k]={checked:true,style:{},classList:{toggle:()=>{}},setAttribute(name,value){this[name]=value}};
const r={id:'r',connection:{ssh:true},head:{active:false},keyboard:{active:false}};
const ctx=vm.createContext({$:s=>nodes[s],robot:()=>r,online:()=>true,live:()=>({telemetry:{joints:{value:{Head_Yaw:[.1,0],Head_Pitch:[.2,0]}}}}),cameraRobot:'r',view:'camera',token:'t',document:{activeElement:null,hidden:false,addEventListener:(n,f)=>events[n]=f},window:{addEventListener:(n,f)=>win[n]=f},setInterval:f=>(timer=f,1),clearInterval:()=>{},Date,toast:()=>{},apiURL:p=>'http://control'+p,fetch:async(url,o)=>requests.push({url,body:JSON.parse(o.body)}),api:async(path,body)=>{requests.push({path,body});return path.endsWith('/start')?{id:'s',angles:[1,2],active:true}:{angles:feedback,active:true}}});
vm.runInContext(fs.readFileSync('web/head.js','utf8'),ctx);
(async()=>{
 ctx.paintHead();assert.equal(nodes['#head-yaw'].disabled,true);
 await events.click({target:{closest:()=>({disabled:false,hasAttribute:n=>n==='data-head-start'})}});
 assert.equal(vm.runInContext('headState.id',ctx),'s');assert.equal(nodes['#head-yaw'].disabled,false);
 assert.equal(nodes['#head-yaw-thumb'].style.left,'49.375%');
 assert.equal(nodes['#head-pitch-thumb'].style.left,(50+2/45*50)+'%');
 ctx.document.activeElement=nodes['#head-yaw'];
 events.input({target:{id:'head-yaw',value:'-30'}});events.input({target:{id:'head-pitch',value:'-20'}});
 assert.equal(vm.runInContext('headState.target[0]',ctx),30,'leftward slider sends positive native yaw');
 assert.equal(nodes['#head-yaw-thumb'].style.left,'49.375%','mouse input must not move measured thumb');
 assert.equal(nodes['#head-yaw-marker'].style.left,'31.25%','target marker follows pointer');
 assert.equal(nodes['#head-yaw-actual'].textContent,'实际角度：左转 1.0°');
 assert.equal(nodes['#head-yaw-target'].textContent,'目标角度：左转 30.0°');
 assert.match(nodes['#head-yaw']['aria-valuetext'],/目标角度：左转 30.0°；实际角度：左转 1.0°/);
 await new Promise(setImmediate);await timer();assert.deepEqual(Array.from(requests.at(-1).body.angles),[30,-20]);
 assert.equal(nodes['#head-yaw-thumb'].style.left,'49.375%','unchanged feedback cannot create simulated movement');
 for(const angle of [2,3,4]){
  feedback=[angle,-angle];await timer();
  assert.equal(nodes['#head-yaw-thumb'].style.left,(50-angle/80*50)+'%','thumb follows each feedback sample while focused');
  assert.equal(nodes['#head-pitch-thumb'].style.left,(50-angle/45*50)+'%');
  assert.equal(nodes['#head-yaw-marker'].style.left,'31.25%');
 }
 await events.click({target:{closest:()=>({disabled:false,hasAttribute:n=>n==='data-head-center'})}});
 assert.equal(nodes['#head-yaw-marker'].style.left,'50%');
 assert.equal(nodes['#head-yaw-thumb'].style.left,'47.5%','centring sets a target without faking a centred head');
 events.input({target:{id:'head-yaw',value:'-90'}});events.input({target:{id:'head-pitch',value:'NaN'}});
 assert.deepEqual(Array.from(vm.runInContext('headState.target',ctx)),[0,0]);
 feedback=null;await timer();assert.equal(nodes['#head-yaw-thumb'].hidden,true);assert.equal(nodes['#head-yaw-actual'].textContent,'实际角度：—');
 feedback=[80,-45];await timer();assert.equal(nodes['#head-yaw-thumb'].style.left,'0%');assert.equal(nodes['#head-pitch-thumb'].style.left,'0%');
 feedback=[-80,45];await timer();assert.equal(nodes['#head-yaw-thumb'].style.left,'100%');assert.equal(nodes['#head-pitch-thumb'].style.left,'100%');
 await ctx.stopHead();assert.equal(requests.at(-1).url,'http://control/api/robots/r/head/stop');assert.equal(nodes['#head-yaw'].disabled,true);
 assert.equal(nodes['#head-yaw-marker'].hidden,true);
 let resolve;ctx.api=()=>new Promise(r=>resolve=r);
 const pending=events.click({target:{closest:()=>({disabled:false,hasAttribute:n=>n==='data-head-start'})}});
 ctx.view='overview';await ctx.stopHead();resolve({id:'late',angles:[0,0],active:true});
 // Route the cleanup request without leaving a promise pending.
 ctx.api=async(path,body)=>requests.push({path,body});await pending;
 assert.equal(requests.at(-1).body.id,'late');assert.equal(vm.runInContext('headState.id',ctx),null);
 console.log('Head UI: measured thumbs independent of targets, feedback-only movement, focused dragging, centring, missing feedback, both axes/limits, explicit stop and late-start cleanup passed');
})().catch(e=>{console.error(e);process.exitCode=1});
