'use strict';

const cameraVision = {
 model: null,
 uploading: false,
 enabled: false,
 confidence: 35,
 revision: 0,
 detail: '',

 controls() {
  return `<section class="camera-vision" aria-labelledby="camera-vision-title">
   <div class="camera-vision-toolbar">
    <h2 id="camera-vision-title">视觉识别</h2>
    <button type="button" id="camera-vision-import">导入 ONNX 模型</button>
    <input type="file" id="camera-vision-file" accept=".onnx" hidden>
    <button type="button" id="camera-vision-toggle" aria-pressed="false" data-i18n-skip>开启识别</button>
    <label for="camera-vision-confidence">置信度 <output id="camera-vision-value" for="camera-vision-confidence">35%</output>
     <input type="range" id="camera-vision-confidence" min="5" max="95" value="35">
    </label>
   </div>
   <p id="camera-vision-model" data-i18n-skip></p>
   <p id="camera-vision-status" role="status" data-i18n-skip></p>
  </section>`;
 },

 async refresh() {
  const revision = this.revision;
  try {
   const response = await fetch('/api/vision/status', {cache: 'no-store'});
   const result = await response.json();
   if (!response.ok) throw new Error(result.error || '读取视觉模型状态失败');
   if (revision !== this.revision) return;
   this.model = result.model;
   if (result.error) this.detail = result.error;
  } catch (error) {
   if (revision !== this.revision) return;
   this.detail = error.message;
  }
  this.paint();
 },

 paint() {
  const toggle = $('#camera-vision-toggle');
  if (!toggle) return;
  const model = this.model;
  const translate = text => typeof translatePanelText === 'function' ? translatePanelText(text) : text;
  $('#camera-vision-import').disabled = this.uploading;
  toggle.disabled = !model || !cameraSession || this.uploading;
  toggle.setAttribute('aria-pressed', String(this.enabled));
  const toggleLabel = translate(this.enabled ? '关闭识别' : '开启识别');
  if (toggle.textContent !== toggleLabel) toggle.textContent = toggleLabel;
  const slider = $('#camera-vision-confidence');
  slider.disabled = !model || this.uploading;
  slider.value = this.confidence;
  const value = $('#camera-vision-value');
  if (value.textContent !== this.confidence + '%') value.textContent = this.confidence + '%';
  const modelInfo = $('#camera-vision-model');
  const classCount = model && (typeof panelLanguage !== 'undefined' && panelLanguage === 'en'
   ? `${model.classes.length} classes` : `${model.classes.length} 类`);
  const modelLabel = model ? `${model.name} · ${model.width} × ${model.height} · ${classCount}`
   : translate('支持 YOLOv8 / YOLO11 目标检测模型（ONNX，最大 160 MiB）。');
  if (modelInfo.textContent !== modelLabel) modelInfo.textContent = modelLabel;
  const modelTitle = model?.classes.join('、') || '';
  if (modelInfo.title !== modelTitle) modelInfo.title = modelTitle;
  const status = $('#camera-vision-status');
  const detail = translate(this.detail);
  if (status.textContent !== detail) status.textContent = detail;
 },

 clear() {
  const canvas = $('#camera-detections');
  if (canvas) canvas.hidden = true;
 },

 reset() {
  if (!this.enabled) return;
  this.enabled = false;
  this.revision++;
  this.detail = '';
  this.clear();
 },

 async importModel(file) {
  if (!file || this.uploading) return;
  if (!file.name.toLowerCase().endsWith('.onnx') || !file.size || file.size > 160 * 1024 * 1024) {
   this.detail = '请选择不超过 160 MiB 的 ONNX 文件。原始 .pt 权重需先导出为 ONNX。';
   this.paint();
   return;
  }
  this.reset();
  this.revision++;
  this.uploading = true;
  this.detail = '正在导入并验证模型…';
  this.paint();
  try {
   const result = await api('/api/vision/import?name=' + encodeURIComponent(file.name), file, true);
   this.model = result.model;
   this.detail = '模型已导入。开启相机预览后可开始识别。';
  } catch (error) {
   this.detail = error.message;
  } finally {
   this.uploading = false;
   this.paint();
  }
 },

 draw(result, width, height) {
  const canvas = $('#camera-detections');
  if (!canvas) return;
  canvas.hidden = true;
  if (result.error) {
   this.reset();
   this.detail = result.error;
   this.paint();
   return;
  }
  if (result.busy) {
   this.detail = '视觉推理繁忙，等待下一帧…';
   this.paint();
   return;
  }
  const detections = result.detections || [];
  this.detail = `${detections.length} 个目标 · 本帧识别 ${result.ms} ms`;
  this.paint();
  if (!detections.length || width <= 0 || height <= 0) return;

  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  const colors = ['#4de8ba', '#fbb85f', '#8fc5ff', '#efa8ff', '#fff074'];
  const font = Math.max(14, Math.round(height * .032));
  ctx.font = `600 ${font}px system-ui, sans-serif`;
  ctx.lineWidth = Math.max(2, height / 260);
  ctx.textBaseline = 'middle';
  for (const {box, label, score, class_id} of detections) {
   const [left, top, right, bottom] = box;
   const x = left * width, y = top * height;
   const color = colors[class_id % colors.length];
   ctx.strokeStyle = color;
   ctx.strokeRect(x, y, (right - left) * width, (bottom - top) * height);
   const caption = `${label} ${Math.round(score * 100)}%`;
   const captionWidth = Math.min(width, ctx.measureText(caption).width + 12);
   const captionHeight = font + 8;
   const textX = Math.min(x, width - captionWidth);
   const textY = Math.min(y >= captionHeight ? y - captionHeight : y, height - captionHeight);
   ctx.fillStyle = color;
   ctx.fillRect(textX, textY, captionWidth, captionHeight);
   ctx.fillStyle = '#132733';
   ctx.fillText(caption, textX + 6, textY + captionHeight / 2, captionWidth - 12);
  }
  canvas.hidden = false;
 },
};

document.addEventListener('click', event => {
 if (event.target.id === 'camera-vision-import') $('#camera-vision-file').click();
 if (event.target.id !== 'camera-vision-toggle' || !cameraSession || !cameraVision.model) return;
 if (cameraVision.enabled) cameraVision.reset();
 else {
  cameraVision.enabled = true;
  cameraVision.revision++;
  cameraVision.detail = '等待第一帧识别结果…';
 }
 cameraVision.paint();
});

document.addEventListener('change', event => {
 if (event.target.id !== 'camera-vision-file') return;
 const file = event.target.files[0];
 event.target.value = '';
 cameraVision.importModel(file);
});

document.addEventListener('input', event => {
 if (event.target.id !== 'camera-vision-confidence') return;
 cameraVision.confidence = Number(event.target.value);
 cameraVision.revision++;
 cameraVision.clear();
 if (cameraVision.enabled) cameraVision.detail = '等待新的识别结果…';
 cameraVision.paint();
});
