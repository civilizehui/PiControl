const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const listeners={},nodes=new Map();
function node(selector){if(!nodes.has(selector))nodes.set(selector,{innerHTML:'',dataset:{},addEventListener(){},classList:{remove(){}}});return nodes.get(selector);}
const current={id:'recent',robot:'r',created:100,state:'installed',phase:'recent phase',logs:[]};
const active={id:'active',robot:'r',created:1,state:'unknown',phase:'active phase',logs:[]};
let nextResult,fetchCount=0;
const context=vm.createContext({state:{boot_id:'a',robots:[],packages:[],deployments:[active,current],deployments_cursor:'100,recent'},
 $:node,$$:()=>[],esc:String,number:String,pill:()=>'',robot:()=>null,robotName:String,
 document:{addEventListener(type,fn){(listeners[type]??=[]).push(fn);}},
 fetch:async()=>{fetchCount++;return {ok:true,json:async()=>await nextResult};},toast(message){throw Error(message);}});
vm.runInContext(fs.readFileSync('web/deployments.js','utf8'),context);
const run=code=>vm.runInContext(code,context);
function click(name){const button={disabled:false,hasAttribute:key=>key===name};return listeners.click.at(-1)({target:{closest:()=>button}});}
(async()=>{
 run('paintDeployments()');assert(node('#deployment-jobs').innerHTML.includes('recent phase'));
 nextResult={deployments:[{...current,id:'old',created:50,phase:'old phase'}],next_cursor:'50,old'};
 await click('data-deployment-older');
 assert(node('#deployment-jobs').innerHTML.includes('old phase'));assert(node('#deployment-jobs').innerHTML.includes('active phase'));
 assert(!node('#deployment-jobs').innerHTML.includes('recent phase'));
 let resolve;nextResult=new Promise(r=>resolve=r);const pending=click('data-deployment-older');
 await click('data-deployment-latest');resolve({deployments:[{...current,phase:'stale page'}],next_cursor:null});await pending;
 assert(node('#deployment-jobs').innerHTML.includes('recent phase'));assert(!node('#deployment-jobs').innerHTML.includes('stale page'));
 assert.equal(fetchCount,2);
 console.log('Deployment history: bounded pages, unresolved jobs retained, return to latest rejects late page response');
})().catch(e=>{console.error(e);process.exitCode=1;});
