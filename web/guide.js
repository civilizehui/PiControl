'use strict';
let guideTopic='overview';
async function renderGuide(){
 const language=panelLanguage,suffix=language==='en'?'.en':'';
 $('#main').innerHTML=heading('OPERATING MANUAL','操作教程','按面板查找说明，按步骤完成操作。对照截图标注与步骤说明，点击截图可放大。',`<a class="guide-export" href="/guide/manual${suffix}.html" target="_blank" rel="noopener">独立文档 ↗</a><a class="guide-export" href="/guide/manual${suffix}.md" download>Markdown ↓</a><a class="guide-export" href="/guide/operation-guide.zip" download>图文离线包 ↓</a>`)+`<div class="guide-layout"><nav class="guide-toc" aria-label="教程章节">${[['overview','01','机器人总览'],['actions','02','动作库与键位'],['keyboard','03','键盘与速度'],['deploy','04','动作部署'],['sequence','05','动作编排'],['music','06','音乐控制'],['logs','07','运行日志'],['camera','08','机器人视野'],['development','09','远程开发']].map(([id,n,label])=>`<button data-guide-topic="${id}"><span>${n}</span>${label}</button>`).join('')}</nav><div class="guide-content" id="guide-content"><p>正在读取操作文档…</p></div></div>`;
 try{const response=await fetch(`/guide/content${suffix}.html`);if(!response.ok)throw new Error('文档读取失败');const html=await response.text();if(view!=='guide'||language!==panelLanguage)return;$('#guide-content').innerHTML=html;paintGuide();}catch(e){if($('#guide-content'))$('#guide-content').textContent=e.message;}
}
function paintGuide(){ $$('[data-guide-section]').forEach(s=>s.hidden=s.dataset.guideSection!==guideTopic);$$('[data-guide-topic]').forEach(b=>{b.classList.toggle('active',b.dataset.guideTopic===guideTopic);b.setAttribute('aria-current',b.dataset.guideTopic===guideTopic?'page':'false');});}
document.addEventListener('click',e=>{const b=e.target.closest('[data-guide-topic]');if(b){guideTopic=b.dataset.guideTopic;paintGuide();$('#main').scrollIntoView({block:'start'});}});

document.addEventListener('click',e=>{
 const figure=e.target.closest('.guide-content figure');if(!figure)return;
 modal('教程图解',figure.outerHTML);$('#modal').classList.add('guide-image-modal');
});
$('#modal').addEventListener('close',()=>$('#modal').classList.remove('guide-image-modal'));
