"""Bounded camera framing shared by the panel and the standalone SSH helper."""
import base64
import json
import struct

HEADER = struct.Struct('!4sIHH')
MAX_JPEG = 2 * 1024 * 1024
MAX_LINE = 2 * 1024 * 1024


def exact(stream, size, eof=False):
    data = stream.read(size)
    if eof and not data:
        return None
    if isinstance(data, str):
        data = data.encode('utf-8')
    parts = [data]
    remaining = size-len(data)
    while remaining:
        part = stream.read(remaining)
        if not part:
            raise ValueError('相机数据中断，帧未完整接收')
        if isinstance(part, str): part = part.encode('utf-8')
        parts.append(part)
        remaining -= len(part)
    return data if len(parts) == 1 else b''.join(parts)


def read_frame(stream):
    prefix = exact(stream, 4, eof=True)
    if prefix is None: return None
    if prefix == b'PICF':
        _, length, width, height = HEADER.unpack(prefix+exact(stream, HEADER.size-4))
        if not 4 <= length <= MAX_JPEG or not 1 <= width <= 4096 or not 1 <= height <= 2160:
            raise ValueError('相机帧大小或尺寸无效')
        jpeg = exact(stream, length)
    else:
        # Older helpers ignore PI_CAMERA_PROTOCOL and still emit JSON. Error
        # records are also JSON, including errors following binary frames.
        tail = stream.readline(MAX_LINE-4)
        if isinstance(tail, str): tail = tail.encode('utf-8')
        line = prefix+tail
        if len(line) >= MAX_LINE: raise ValueError('相机帧超出预览大小限制')
        record = json.loads(line)
        if record.get('error'): raise RuntimeError(record['error'])
        jpeg = base64.b64decode(record['jpeg'], validate=True)
        width, height = int(record.get('width', 0)), int(record.get('height', 0))
    if not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):
        raise ValueError('相机帧格式无效')
    return jpeg, width, height


def write_frame(output, jpeg, width, height):
    payload = memoryview(jpeg).cast('B')
    if not 4 <= len(payload) <= MAX_JPEG or not 1 <= width <= 4096 or not 1 <= height <= 2160:
        raise ValueError('相机帧大小或尺寸无效')
    output.write(HEADER.pack(b'PICF', len(payload), width, height))
    output.write(payload)
    output.flush()
