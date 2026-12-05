'use strict';
const FONT_BASE_SCALE=1.14;
let panelLanguage='zh',panelFont=100;
try{
 panelLanguage=localStorage.getItem('pi-panel-language')==='en'?'en':'zh';
 const saved=Number(localStorage.getItem('pi-panel-font'));
 if([90,100,125].includes(saved))panelFont=saved;
 if(localStorage.getItem('pi-panel-font-default')!=='114-base-v3'){
  localStorage.setItem('pi-panel-font',String(panelFont));
  localStorage.setItem('pi-panel-font-default','114-base-v3');
 }
}catch{}
function panelFontScale(size=panelFont){return FONT_BASE_SCALE*size/100;}
function preferencesMarkup(){return `<section class="preferences-bar" aria-label="界面设置"><div><strong>界面设置</strong><small>自动保存在本机</small></div><label>语言 / Language<select id="panel-language" aria-label="语言 / Language"><option value="zh" ${panelLanguage==='zh'?'selected':''}>简体中文</option><option value="en" ${panelLanguage==='en'?'selected':''}>English</option></select></label><label>字体大小<select id="panel-font" aria-label="字体大小">${[[90,'小'],[100,'标准'],[125,'大']].map(([n,label])=>`<option value="${n}" ${panelFont===n?'selected':''}>${label} · ${n}%</option>`).join('')}</select></label></section>`;}
const panelTranslations=new Map();
let panelPhrasePattern=null;
const translatedNodes=new WeakMap(),translatedAttributes=new WeakMap();
function translatePanelText(text){
 if(panelLanguage!=='en')return text;
 const trimmed=text.trim();if(panelTranslations.has(trimmed))return text.replace(trimmed,panelTranslations.get(trimmed));
 const value=panelPhrasePattern?text.replace(panelPhrasePattern,key=>panelTranslations.get(key)):text;
 return value.replace(/(\d+)\s*项/g,'$1 items').replace(/(\d+)\s*台/g,'$1 robots').replace(/(\d+(?:\.\d+)?)\s*秒/g,'$1 s');
}
function localizePanel(){
 document.documentElement.lang=panelLanguage==='en'?'en':'zh-CN';
 document.documentElement.style.setProperty('--font-scale',panelFontScale());
 document.title=panelLanguage==='en'?'Pi Control · Robot Control Panel':'Pi Control · 机器人控制面板';
 const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
 while(walker.nextNode()){
  const node=walker.currentNode;if(node.parentElement?.closest('script,style,pre,code,[data-i18n-skip],.action-title,.action-code,.robot-title,.track-title,#track-title,.track-row strong,.mini-log p,.log-message,#sequence-select option:not([value="__new"]),#palette-action option:not([value=""])'))continue;
  let record=translatedNodes.get(node);
  if(!record||node.nodeValue!==record.rendered)record={source:node.nodeValue};
  const value=translatePanelText(record.source);record.rendered=value;translatedNodes.set(node,record);
  if(node.nodeValue!==value)node.nodeValue=value;
 }
 for(const node of document.querySelectorAll('[title],[placeholder],[aria-label],[aria-valuetext],[alt]')){
  if(node.closest('[data-i18n-skip],.action-title,.action-code,.robot-title'))continue;
  let records=translatedAttributes.get(node)||{};
  for(const name of ['title','placeholder','aria-label','aria-valuetext','alt']){
   if(!node.hasAttribute(name))continue;const current=node.getAttribute(name);let record=records[name];
   if(!record||current!==record.rendered)record={source:current};
   record.rendered=translatePanelText(record.source);records[name]=record;
   if(current!==record.rendered)node.setAttribute(name,record.rendered);
  }
  translatedAttributes.set(node,records);
 }
}
function savePanelPreferences(){try{localStorage.setItem('pi-panel-language',panelLanguage);localStorage.setItem('pi-panel-font',String(panelFont));}catch{}}
document.addEventListener('change',e=>{
 if(e.target.id==='panel-language')panelLanguage=e.target.value==='en'?'en':'zh';
 else if(e.target.id==='panel-font'&&[90,100,125].includes(Number(e.target.value)))panelFont=Number(e.target.value);
 else return;
 savePanelPreferences();localizePanel();
 if(e.target.id==='panel-language'&&typeof view!=='undefined'){
  if(view==='guide')renderGuide();
  if(view==='camera')cameraVision.paint();
 }
});
document.addEventListener('DOMContentLoaded',async()=>{
 localizePanel();
 let values;try{const response=await fetch('/translations.json');if(!response.ok)throw new Error('translations');values=await response.json();}catch{return;}
 for(const [key,value] of Object.entries(values))panelTranslations.set(key,value);
 const keys=[...panelTranslations.keys()].filter(x=>x.length>1).sort((a,b)=>b.length-a.length).map(x=>x.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'));
 panelPhrasePattern=new RegExp(keys.join('|'),'g');
 let scheduled=false;
 new MutationObserver(()=>{if(scheduled)return;scheduled=true;queueMicrotask(()=>{scheduled=false;localizePanel();});}).observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['title','placeholder','aria-label','aria-valuetext','alt']});
 localizePanel();
});
