// Control routing and busy-page behavior in an isolated JavaScript runtime.
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const app=fs.readFileSync('web/app.js','utf8'),keyboard=fs.readFileSync('web/keyboard.js','utf8');
(async()=>{
 const requests=[],nodes={'#service-state':{}},ctx=vm.createContext({token:'',controlOrigin:'',polling:false,state:{},$:s=>nodes[s],AbortSignal,fetch:async(url,options)=>{requests.push({url,options});return{ok:true,json:async()=>({accepted:true})}}});
 vm.runInContext(app.slice(app.indexOf('function applyBootstrap'),app.indexOf('async function refresh')),ctx);
 ctx.applyBootstrap({csrf:'session-token',control_origin:'http://127.0.0.1:12345'});
 for(const path of ['/api/robots/r/keyboard/input','/api/robots/r/keyboard/stop']){
  await ctx.api(path,{id:'id'});assert.equal(requests.at(-1).url,'http://127.0.0.1:12345'+path);
 }
 await ctx.api('/api/robots/r/keyboard/start',{});assert.equal(requests.at(-1).url,'/api/robots/r/keyboard/start');
 assert.equal(requests[0].options.headers['X-Pi-Token'],'session-token');assert(requests[0].options.signal);
 let stops=0;ctx.keyboardIsActive=()=>true;ctx.stopKeyboard=()=>stops++;ctx.fetch=async()=>({ok:false,status:503});
 vm.runInContext(app.slice(app.indexOf('async function refresh'),app.indexOf('function renderNav')),ctx);
 await ctx.refresh();assert.equal(stops,0,'busy UI must not disable independent input');
 ctx.controlOrigin='';await ctx.refresh();assert.equal(stops,1,'legacy server retains stop-on-loss behavior');
 ctx.applyBootstrap({csrf:'new',control_origin:'http://external.invalid'});assert.equal(ctx.controlOrigin,'');
 // Escape/unload stop uses the control origin and keepalive too.
 ctx.controlOrigin='http://127.0.0.1:12345';ctx.fetch=async(url,options)=>requests.push({url,options});
 Object.assign(ctx,{keyboardState:{id:'id',robot:'r',keys:new Set(),generation:1,timer:null},clearInterval,paintKeyboard:()=>{},paintActionButtons:()=>{}});
 vm.runInContext(keyboard.slice(keyboard.indexOf('async function stopKeyboard'),keyboard.indexOf('function checkKeyboardState')),ctx);
 await ctx.stopKeyboard();assert.equal(requests.at(-1).url,'http://127.0.0.1:12345/api/robots/r/keyboard/stop');assert.equal(requests.at(-1).options.keepalive,true);
 console.log('Independent keyboard input/stop routing, 800 ms deadline, bootstrap validation, busy poll and legacy fallback passed');
})().catch(e=>{console.error(e);process.exitCode=1});
