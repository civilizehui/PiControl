'use strict';
let libraryPreferences={favorites:{},recent:{},controllerOpen:false};
try{const saved=JSON.parse(localStorage.getItem('pi-panel-library')||'{}');if(saved&&typeof saved==='object')libraryPreferences={favorites:saved.favorites&&typeof saved.favorites==='object'?saved.favorites:{},recent:saved.recent&&typeof saved.recent==='object'?saved.recent:{},controllerOpen:saved.controllerOpen===true};}catch{}
function saveLibraryPreferences(){try{localStorage.setItem('pi-panel-library',JSON.stringify(libraryPreferences));}catch{}}
function favoriteActions(id=actionRobot){const items=libraryPreferences.favorites[id];return Array.isArray(items)?items:[];}
function recentActions(id=actionRobot){const items=libraryPreferences.recent[id];return Array.isArray(items)?items:[];}
function libraryFilter(actions){
 if(actionFilter==='favorites')return actions.filter(a=>favoriteActions().includes(a.id));
 if(actionFilter==='recent'){const recent=recentActions();return actions.filter(a=>recent.includes(a.id)).sort((a,b)=>recent.indexOf(a.id)-recent.indexOf(b.id));}
 return actions;
}
function recordActionUse(targets,steps){const ids=[...new Set(steps.filter(s=>s.kind==='action').map(s=>s.action))];if(!ids.length)return;for(const rid of targets)libraryPreferences.recent[rid]=[...ids,...recentActions(rid).filter(id=>!ids.includes(id))].slice(0,20);saveLibraryPreferences();}
function libraryTabs(){return `<div class="library-toolbar"><div class="library-tabs" role="group" aria-label="动作筛选">${[['all','全部动作'],['favorites','收藏'],['recent','最近使用']].map(([id,label])=>`<button data-action-filter="${id}" aria-pressed="${actionFilter===id}">${label}</button>`).join('')}</div><span class="library-context">${actionFilter==='recent'?'按最近提交的执行任务排序':actionFilter==='favorites'?'收藏保存在当前浏览器，按机器人分别记录':'点击星标收藏常用动作'}</span><button data-batch-bindings ${bindingDisabled(robot(actionRobot))?'disabled':''}>批量编辑键位</button></div>`;}
document.addEventListener('click',e=>{const b=e.target.closest('[data-favorite]');if(!b||!actionRobot)return;const id=b.dataset.favorite,items=favoriteActions();libraryPreferences.favorites[actionRobot]=items.includes(id)?items.filter(x=>x!==id):[...items,id];saveLibraryPreferences();paintActionGrid();});
document.addEventListener('toggle',e=>{if(e.target.id==='controller-details'){libraryPreferences.controllerOpen=e.target.open;saveLibraryPreferences();}},true);
