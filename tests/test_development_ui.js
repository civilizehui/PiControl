const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const forms=[];
const area={hidden:true,classList:{remove(){}}};
const context=vm.createContext({
 location:{hostname:'127.0.0.1'}, view:'development', token:'test',
 $:selector=>selector==='#development-workbench'?area:null,
 document:{addEventListener(){},body:{append(form){forms.push(form);}},
  createElement(tag){return {tag,children:[],append(child){this.children.push(child);},submit(){this.submitted=true;},remove(){this.removed=true;}};}},
 window:{addEventListener(){}},setInterval(){},
});
vm.runInContext(fs.readFileSync('web/development.js','utf8'),context);
function run(code){return vm.runInContext(code,context);}
run("developmentState={state:'ready',origin:'http://127.0.0.1:12345',query:'folder=%2Fhome%2Ftest',password:'ephemeral-secret'};loginDevelopment();");
assert.equal(forms.length,1);
const form=forms[0];
assert.equal(form.method,'POST');
assert.equal(form.target,'pi-development-frame');
assert.equal(form.action,'http://127.0.0.1:12345/login?to=%2F%3Ffolder%3D%252Fhome%252Ftest');
assert.ok(!form.action.includes('ephemeral-secret'));
assert.equal(form.children.find(x=>x.name==='password').value,'ephemeral-secret');
assert.equal(form.submitted,true);assert.equal(form.removed,true);
context.location.hostname='localhost';
assert.equal(run('developmentOrigin()'),'http://localhost:12345');
run("syncDevelopmentVisibility();");assert.equal(area.hidden,false);
context.view='overview';run('syncDevelopmentVisibility();');assert.equal(area.hidden,true);
context.view='development';run('syncDevelopmentVisibility();');assert.equal(area.hidden,false);
run("developmentState.origin='http://example.com:12345';loginDevelopment();");
assert.equal(forms.length,1,'untrusted origin must not receive the IDE password');
assert.equal(run('developmentOrigin()'),'');
run("developmentState.state='stopped';syncDevelopmentVisibility();");assert.equal(area.hidden,true);
console.log('Development UI: POST-only ephemeral credentials, loopback-only origin, localhost compatibility and page visibility passed');
