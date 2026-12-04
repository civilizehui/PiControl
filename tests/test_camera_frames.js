const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const nodes={},created=[],revoked=[];let frames=0,sequence=1,now=1000;
for(const key of ['#camera-image','#camera-placeholder','#camera-badge'])nodes[key]={removeAttribute:()=>{},naturalWidth:640,naturalHeight:360};
const ctx=vm.createContext({$:s=>nodes[s],URL:{createObjectURL:()=>{const u='blob:frame-'+(++frames);created.push(u);return u},revokeObjectURL:u=>revoked.push(u)},fetch:async()=>({ok:true,status:200,headers:{get:k=>k==='X-Frame-Sequence'?String(sequence):'720'},blob:async()=>({})}),performance:{now:()=>now},AbortSignal,Date,clearTimeout:()=>{},setTimeout:()=>{},token:'test',document:{addEventListener:()=>{}},window:{addEventListener:()=>{}}});
vm.runInContext(fs.readFileSync('web/camera.js','utf8')+'\npaintCamera=()=>{};cameraSession={robot:"test",id:"session",device:"video0",fps:30,resolution:720};',ctx);
(async()=>{
 await vm.runInContext('cameraTick(0)',ctx);assert.equal(nodes['#camera-image'].src,'blob:frame-1');
 await vm.runInContext('cameraTick(0)',ctx);assert.equal(created.length,1,'Duplicate frame must not count or replace the image');
 sequence=2;now+=100;await vm.runInContext('cameraTick(0)',ctx);assert.deepEqual(revoked,['blob:frame-1']);
 assert.equal(vm.runInContext('cameraReceivedFPS()',ctx),10);
 now+=3000;assert.equal(vm.runInContext('cameraReceivedFPS()',ctx),0,'Old frames must age out');
 await vm.runInContext('stopCamera()',ctx);assert.deepEqual(revoked,created);
 assert.equal(vm.runInContext('cameraFrameURL',ctx),null);
 console.log('Camera frame object URLs: latest frame displayed and every URL released');
})().catch(e=>{console.error(e);process.exitCode=1});
