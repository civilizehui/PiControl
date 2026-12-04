const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const source=fs.readFileSync('web/app.js','utf8'),helpers=source.slice(source.indexOf('function actionRobots()'),source.indexOf('function saveTargets()'));
const state={robots:[{id:'old',connection:{ssh:false,fresh:false}},{id:'good',connection:{ssh:true,fresh:true}},{id:'stale',connection:{ssh:true,fresh:false}}]};let saves=0,stops=0;
const ctx=vm.createContext({state,online:r=>!!r?.connection?.fresh,robot:id=>state.robots.find(r=>r.id===id),saveTargets:()=>saves++,keyboardIsActive:()=>true,stopKeyboard:()=>stops++,motionHint:()=>''});
vm.runInContext("let actionRobot='old',chosenAction='old';"+helpers,ctx);
assert.equal(vm.runInContext('actionRobots().map(r=>r.id).join() ',ctx),'good');vm.runInContext('syncActionRobot()',ctx);assert.equal(vm.runInContext('actionRobot',ctx),'good');assert.equal(stops,1);
state.robots[1].connection.ssh=false;vm.runInContext('syncActionRobot()',ctx);assert.equal(vm.runInContext('actionRobot',ctx),'');assert.equal(vm.runInContext('chosenAction',ctx),'');
state.robots[0].connection={ssh:true,fresh:true};vm.runInContext('syncActionRobot()',ctx);assert.equal(vm.runInContext('actionRobot',ctx),'old');
const keyboard=fs.readFileSync('web/keyboard.js','utf8');assert(!keyboard.includes('30%'));assert(keyboard.includes("speedNames=['低','中','高','最大']"));
for(const saved of [null,'100','90','110','125','invalid']){
 const storage=new Map(saved?[['pi-panel-font',saved]]:[]),prefs=fs.readFileSync('web/preferences.js','utf8');
 const make=()=>vm.createContext({localStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v)},document:{addEventListener:()=>{}},Map,WeakMap});
 const pctx=make();vm.runInContext(prefs,pctx);assert.equal(vm.runInContext('panelFont',pctx),saved==='90'?90:saved==='125'?125:100);
 for(const [size,scale] of [[90,1.026],[100,1.14],[125,1.425]])assert(Math.abs(vm.runInContext(`panelFontScale(${size})`,pctx)-scale)<1e-10);
 const options=vm.runInContext('preferencesMarkup()',pctx);assert(!options.includes('value="110"'));assert.equal((options.match(/value="(?:90|100|125)"/g)||[]).length,3);
 storage.set('pi-panel-font','125');const again=make();vm.runInContext(prefs,again);assert.equal(vm.runInContext('panelFont',again),125,'Explicit size choice must survive later visits');
}
console.log('Action picker connected-only, named gears and new font baseline 102.6%/114%/142.5% passed');
