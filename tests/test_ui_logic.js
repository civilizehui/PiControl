// Isolated logic regression: never connects to a robot or a browser.
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const events={},context=vm.createContext({document:{addEventListener:(event,fn)=>(events[event]??=[]).push(fn)},window:{addEventListener:()=>{}},Set,Number,performance:{now:()=>0},setInterval,clearInterval});
vm.runInContext(fs.readFileSync('web/keyboard.js','utf8'),context);
for(let gear=0;gear<4;gear++){
 const values=vm.runInContext(`movementGear=${gear};turnGear=${gear};keyboardState.keys=new Set(['KeyW','KeyA','KeyQ']);JSON.stringify(keyboardAxes())`,context);
 const axes=JSON.parse(values),expected={forward:[.215,.233,.251,.264],left:[.393,.396,.399,.402],turn:[.520,.580,.640,.700]};
 for(const [key,limit] of Object.entries({forward:.264,left:.402,turn:.700})){
  assert.equal(axes[key],expected[key][gear]);assert(axes[key]<=limit);
  // Independent native filter/deadband model: the previous implementation
  // remains stuck at zero forever at most lower gears. Test starting at rest.
  const scale={forward:1.5,left:.7,turn:1.57}[key],deadband=key==='turn'?.17:.08;
  for(const sign of [-1,1]){
   let previous=0;
   for(let tick=0;tick<20;tick++){
    let filtered=.3*axes[key]*sign*scale+.7*previous;
    if(Math.abs(filtered)<deadband)filtered=0;
    assert.notEqual(filtered,0,`${key} gear ${gear} failed to start`);
    assert.equal(Math.sign(filtered),sign);previous=filtered;
   }
  }
 }
 if(gear){const prior=JSON.parse(vm.runInContext(`movementGear=${gear-1};turnGear=${gear-1};JSON.stringify(keyboardAxes())`,context));for(const key of Object.keys(axes))assert(axes[key]>prior[key]);}
}
assert.equal(vm.runInContext("keyboardState.keys=new Set(['KeyW','KeyS','KeyA','KeyD','KeyQ','KeyE']);Object.values(keyboardAxes()).every(v=>v===0)",context),true);
vm.runInContext('movementGear=0;turnGear=3;keyboardState.keys=new Set(["ArrowUp","ArrowLeft","KeyE"])',context);
const independent=JSON.parse(vm.runInContext('JSON.stringify(keyboardAxes())',context));assert(Math.abs(independent.forward-.215)<1e-9);assert(Math.abs(independent.turn+.700)<1e-9);
const app=fs.readFileSync('web/app.js','utf8'),review=app.slice(app.indexOf('function review('),app.indexOf('function addStep('));
(async()=>{
 for(const kind of ['stand','crouch','ready']){
  const nodes={'#site-ready':{},'#run-submit':{}},calls=[];let navigations=0;
  const ctx=vm.createContext({$:key=>nodes[key],modal:()=>{},esc:x=>x,stepLabel:s=>s.kind,robotName:x=>x,icon:()=>'',api:async(path,body)=>calls.push({path,body}),recordActionUse:()=>{},closeModal:()=>{},toast:()=>{},refresh:async()=>{},navigate:()=>navigations++,render:()=>{},modalError:e=>{throw e}});
  vm.runInContext(review,ctx);ctx.review([{id:'test',kind}],['fake']);await nodes['#run-submit'].onclick();
  assert.equal(navigations,0);assert.equal(calls[0].path,'/api/tasks/run');assert.equal(calls[0].body.steps[0].kind,kind);
 }
 console.log('UI logic: four gears start through native deadbands, bounded independent axes, opposing keys and stay-on-page tasks passed');
})().catch(e=>{console.error(e);process.exitCode=1});
// Connected-first ordering must be stable and must not mutate saved profiles.
{
 const helpers=app.slice(app.indexOf('function overviewRobots()'),app.indexOf('function renderOverview()'));
 const robots=[{id:'a',connection:{ssh:false}},{id:'b',connection:{ssh:true}},{id:'c',connection:{ssh:true}}];
 const ctx=vm.createContext({state:{robots}});vm.runInContext(helpers,ctx);
 assert.equal(vm.runInContext("overviewRobots().map(r=>r.id).join(',')",ctx),'b,c,a');assert.equal(robots.map(r=>r.id).join(','),'a,b,c');
 robots[0].connection.ssh=true;robots[1].connection.ssh=false;
 assert.equal(vm.runInContext("overviewRobots().map(r=>r.id).join(',')",ctx),'a,c,b');
 assert.equal(ctx.displayLogText('键盘控制已停止：键盘输入已停止或心跳过期'),'键盘输入已停止');
 assert.equal(ctx.displayLogText('键盘控制已启用，松键回中，失去心跳停止'),'键盘输入已启用');
 assert.equal(ctx.displayLogText('原厂报错'),'原厂报错');
 const policy=app.slice(app.indexOf('function preloadNotice('),app.indexOf('function paintPolicyReadiness('));
 const pctx=vm.createContext({online:()=>true,live:r=>r});vm.runInContext(policy,pctx);
 assert.equal(pctx.preloadNotice({controller:{preload:{state:'unknown'}}}),'');
 assert.equal(pctx.policyActionHint({requires_preload:true,files:[]},{controller:{}}),'');
 assert(pctx.policyActionHint({requires_preload:true,files:[{role:'reference',path:'/bad'}]},{controller:{preload:{state:'unknown',failed:['/bad']}}}));
 console.log('Connected-first sorting, plain keyboard logs and missing-record action access passed');
}

{
 const node={hidden:true},ctx=vm.createContext({$:()=>node,keyboardState:{id:null,pending:true}});
 const source=fs.readFileSync('web/keyboard.js','utf8');
 vm.runInContext(source.slice(source.indexOf('function paintKeyboardIndicator()'),source.indexOf('function paintKeyboard(){')),ctx);
 ctx.paintKeyboardIndicator();assert.equal(node.hidden,true);
 ctx.keyboardState.id='test';ctx.paintKeyboardIndicator();assert.equal(node.hidden,false);
 ctx.keyboardState.id=null;ctx.paintKeyboardIndicator();assert.equal(node.hidden,true);
 console.log('Global keyboard indicator follows confirmed enable/stop state');
}
// Switching panels keeps the session but releases held directions; text fields do not stop the session.
{
 const source=fs.readFileSync('web/app.js','utf8'),keyboard=fs.readFileSync('web/keyboard.js','utf8');
 let stops=0,sends=0,paints=0;
 const ctx=vm.createContext({view:'camera',keyboardState:{id:'active',keys:new Set(['KeyW'])},sendKeyboard:()=>sends++,paintKeyboardIndicator:()=>paints++,renderNav:()=>{},renderCamera:()=>{},paintInlineTasks:()=>{},stopKeyboard:()=>stops++,stopCamera:()=>{},keyboardIsActive:()=>true});
 const start=source.indexOf('function render(){'),end=source.indexOf('\n',start);
 vm.runInContext(source.slice(start,end),ctx);ctx.render();assert.equal(stops,0);assert.equal(sends,1);assert.equal(ctx.keyboardState.keys.size,0);assert.equal(ctx.keyboardState.id,'active');assert.equal(paints,1);
 const line=keyboard.split('\n').find(l=>l.startsWith("document.addEventListener('focusin'"));let callback;
 ctx.document={addEventListener:(name,fn)=>callback=fn};ctx.paintKeyboard=()=>{};vm.runInContext(line,ctx);
 ctx.keyboardState.keys.add('KeyW');callback({target:{matches:()=>true}});assert.equal(stops,0);assert.equal(ctx.keyboardState.keys.size,0);assert.equal(sends,2);
 console.log('Cross-page keyboard session persists, direction input clears on navigation and typing');
}
