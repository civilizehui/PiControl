"""Local YOLO object detection for the camera's JPEG frames."""
import ast
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from zipfile import BadZipFile, ZipFile

MAX_MODEL_BYTES = 160 * 1024 * 1024
MAX_CLASSES = 256
MAX_DETECTIONS = 24


def model_names(metadata):
    raw = metadata.get('names', '')
    if not raw or len(raw) > 16384:
        return {}
    try:
        names = ast.literal_eval(raw)
        if isinstance(names, (list, tuple)):
            names = dict(enumerate(names))
        if isinstance(names, dict):
            return {
                int(index): label.strip()[:48]
                for index, label in names.items()
                if str(index).isascii() and str(index).isdigit()
                and isinstance(label, str) and label.strip()
            }
    except (SyntaxError, ValueError, TypeError, RecursionError):
        pass
    return {}


class Detector:
    def __init__(self, name, data):
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError('缺少视觉推理组件，请重新安装 Pi Control 依赖') from exc
        self.name = name
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        try:
            # Loading bytes associates no directory or filename with the ONNX graph.
            self.session = ort.InferenceSession(data, sess_options=options, providers=['CPUExecutionProvider'])
        except Exception as exc:
            raise ValueError('无法打开 ONNX 模型，请导入单文件 YOLOv8 / YOLO11 检测模型') from exc
        inputs, outputs = self.session.get_inputs(), self.session.get_outputs()
        metadata = self.session.get_modelmeta().custom_metadata_map
        if len(inputs) != 1 or len(outputs) != 1 or metadata.get('task', 'detect') != 'detect':
            raise ValueError('只支持单输入、单输出的 YOLO 目标检测模型')
        if metadata.get('end2end', '').lower() == 'true':
            raise ValueError('请导出未内置 NMS 的 YOLOv8 / YOLO11 ONNX 检测模型')
        source, output = inputs[0], outputs[0]
        if source.type != 'tensor(float)' or len(source.shape) != 4:
            raise ValueError('模型输入必须是 FP32 RGB 张量 [1, 3, H, W]')
        batch, channels, height, width = source.shape
        if (isinstance(batch, int) and batch != 1) or channels != 3:
            raise ValueError('模型输入必须是批大小为 1 的 RGB 图像')
        self.width, self.height = (width if isinstance(width, int) else 640,
                                   height if isinstance(height, int) else 640)
        if any(not 128 <= size <= 1280 or size % 32 for size in (self.width, self.height)):
            raise ValueError('模型输入宽高须为 32 的倍数，且介于 128 与 1280 像素之间')
        if output.type != 'tensor(float)' or len(output.shape) != 3:
            raise ValueError('模型输出必须是未内置 NMS 的 YOLO 检测张量')
        self.input_name, self.output_name = source.name, output.name
        self.labels = model_names(metadata)
        self.class_count = self.validate()

    def predict(self, tensor):
        return self.session.run([self.output_name], {self.input_name: tensor})[0]

    def validate(self):
        import numpy as np

        try:
            result = self.predict(np.zeros((1, 3, self.height, self.width), dtype=np.float32))
        except Exception as exc:
            raise ValueError('模型无法处理单张 RGB 图像，请检查导出设置') from exc
        if result.ndim != 3 or result.shape[0] != 1:
            raise ValueError('模型输出须为 [1, 4 + 类别数, 候选框数]')
        _, features, candidates = result.shape
        if not 5 <= features <= 4 + MAX_CLASSES or not features < candidates <= 120000:
            raise ValueError('模型输出须为 [1, 4 + 类别数, 候选框数]，导出时请关闭 NMS')
        if self.labels and set(self.labels) != set(range(features - 4)):
            raise ValueError('模型类别标签与输出通道数量不符，请检查检测模型的导出设置')
        return features - 4

    def status(self):
        return {
            'name': self.name, 'width': self.width, 'height': self.height,
            'classes': [self.labels.get(index, f'类别 {index}') for index in range(self.class_count)],
        }

    def detect(self, jpeg, confidence):
        import numpy as np
        from PIL import Image

        with Image.open(BytesIO(jpeg)) as source:
            width, height = source.size
            scale = min(self.width / width, self.height / height)
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            left, top = (self.width - size[0]) // 2, (self.height - size[1]) // 2
            image = Image.new('RGB', (self.width, self.height), (114, 114, 114))
            image.paste(source.convert('RGB').resize(size, Image.Resampling.BILINEAR), (left, top))
        tensor = np.asarray(image, dtype=np.float32).transpose(2, 0, 1)[None] / 255
        boxes = self.predict(np.ascontiguousarray(tensor))[0].T
        class_ids = np.argmax(boxes[:, 4:], axis=1)
        scores = boxes[np.arange(len(boxes)), 4 + class_ids]
        finite = np.isfinite(boxes[:, :4]).all(axis=1)
        order = np.flatnonzero(finite & (scores >= confidence) & (scores <= 1))
        order = order[np.argsort(scores[order])[::-1]][:600]
        xy = boxes[order, :2]
        half = boxes[order, 2:4] / 2
        origin, scaled_size = np.asarray((left, top)), np.asarray(size)
        leading = np.clip((xy - half - origin) / scaled_size, 0, 1)
        trailing = np.clip((xy + half - origin) / scaled_size, 0, 1)
        valid = (trailing > leading).all(axis=1)
        order, leading, trailing = order[valid], leading[valid], trailing[valid]
        areas = (trailing - leading).prod(axis=1)

        remaining = np.arange(len(order))
        results = []
        while remaining.size and len(results) < MAX_DETECTIONS:
            index, remaining = remaining[0], remaining[1:]
            row = order[index]
            class_id = int(class_ids[row])
            results.append({
                'class_id': class_id, 'label': self.labels.get(class_id, f'类别 {class_id}'),
                'score': round(float(scores[row]), 3),
                'box': [round(float(value), 5) for value in (*leading[index], *trailing[index])],
            })
            intersection = np.maximum(
                0, np.minimum(trailing[index], trailing[remaining])
                - np.maximum(leading[index], leading[remaining]),
            ).prod(axis=1)
            overlap = intersection / (areas[index] + areas[remaining] - intersection)
            remaining = remaining[(overlap < 0.45) | (class_ids[order[remaining]] != class_id)]
        return results


class Vision:
    def __init__(self, directory):
        self.path = Path(directory) / 'vision' / 'model.zip'
        self.lock = threading.Lock()
        self.import_slot = threading.Lock()
        self.inference_slot = threading.Lock()
        self.model = None
        self.loaded = False
        self.error = ''

    def current(self):
        with self.lock:
            if not self.loaded:
                self.loaded = True
                if self.path.is_file():
                    try:
                        with ZipFile(self.path) as archive:
                            name = json.loads(archive.read('name.json'))
                            self.model = Detector(name, archive.read('model.onnx'))
                    except (OSError, ValueError, RuntimeError, KeyError, BadZipFile) as exc:
                        self.error = '无法读取已保存的视觉模型，请重新导入：' + str(exc)
            return self.model, self.error

    def status(self):
        model, error = self.current()
        return {'model': model.status() if model else None, 'error': error}

    def import_file(self, name, stream):
        if (not name.lower().endswith('.onnx') or len(name) > 128 or
                any(char in name for char in ('/', '\\')) or any(ord(char) < 32 for char in name)):
            raise ValueError('请选择一个 .onnx 模型文件，PyTorch .pt 权重需要先导出为 ONNX')
        if not self.import_slot.acquire(blocking=False):
            raise ValueError('已有视觉模型正在导入，请稍后重试')
        try:
            data = stream.read(MAX_MODEL_BYTES + 1)
            if not 0 < len(data) <= MAX_MODEL_BYTES:
                raise ValueError('视觉模型文件为空或超过 160 MiB')
            model = Detector(name, data)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as output:
                staged = Path(output.name)
            try:
                with ZipFile(staged, 'w') as archive:
                    archive.writestr('name.json', json.dumps(name))
                    archive.writestr('model.onnx', data)
                with self.lock:
                    os.replace(staged, self.path)
                    self.model, self.error, self.loaded = model, '', True
            finally:
                staged.unlink(missing_ok=True)
            return {'model': model.status(), 'error': ''}
        finally:
            self.import_slot.release()

    def detect(self, jpeg, confidence):
        if not self.inference_slot.acquire(blocking=False):
            return {'busy': True}
        try:
            model, error = self.current()
            if model is None:
                return {'error': error or '请先导入视觉模型'}
            started = time.monotonic()
            detections = model.detect(jpeg, confidence)
            return {'detections': detections, 'ms': round((time.monotonic() - started) * 1000)}
        except Exception:
            return {'error': '这一帧的视觉识别失败，已保留相机预览'}
        finally:
            self.inference_slot.release()
