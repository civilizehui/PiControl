"""On-demand UVC preview over SSH stdio; no ROS publishers or network listeners."""
import argparse
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import struct
import sys
import threading
import time
try:
    from .camera_wire import write_frame
except ImportError:
    from camera_wire import write_frame


def devices():
    result = []
    for node in sorted(Path('/sys/class/video4linux').glob('video*')):
        path = '/dev/' + node.name
        try:
            with open(path, 'rb', buffering=0) as handle:
                info = bytearray(104)
                fcntl.ioctl(handle, 0x80685600, info, True)  # VIDIOC_QUERYCAP
            caps, device_caps = struct.unpack_from('II', info, 84)
            if (device_caps if caps & 0x80000000 else caps) & 1:
                name = (node/'name').read_text().strip()
                result.append(dict(device=path, name=name, stereo='ZED' in name.upper()))
        except OSError:
            continue
    return result


def stream(device, view, resolution=720, fps=30):
    if type(resolution) is not int or resolution not in (480, 720) or type(fps) is not int or fps not in (15, 30):
        raise ValueError('相机参数无效')
    if not re.fullmatch(r'/dev/video[0-9]+', device):
        raise ValueError('摄像头设备无效')
    item = next((d for d in devices() if d['device'] == device), None)
    if not item:
        raise ValueError('未找到可采集图像的摄像头')
    if view not in ('left', 'right', 'stereo'):
        raise ValueError('画面模式无效')
    deadline = [time.monotonic()+10]
    def heartbeat():
        for line in sys.stdin:
            if line.strip() == 'stop':
                break
            deadline[0] = time.monotonic()+8
        deadline[0] = 0
    def watchdog():
        while time.monotonic() < deadline[0]:
            time.sleep(.2)
        # Also releases the device if a driver read is blocked.
        os._exit(0)
    threading.Thread(target=heartbeat, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True).start()
    import cv2
    cv2.setNumThreads(1)
    cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
    try:
        if not cap.isOpened():
            raise RuntimeError('相机打开失败，可能被其他程序占用')
        # ZED has no native 480p mode: capture 720p and downsample each eye.
        capture_height = 720 if item['stereo'] else resolution
        capture_width = 2560 if item['stereo'] else (1280 if resolution == 720 else 640)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, capture_width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, capture_height)
        cap.set(cv2.CAP_PROP_FPS, fps)
        # A single UVC buffer cannot be requeued while the next frame arrives;
        # on ZED this drops every other frame (30 -> 15 fps). Four buffers
        # allow continuous capture; a dedicated reader keeps only the latest.
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 4)
        frames = threading.Condition()
        latest = [None, 0, None]
        finished = threading.Event()
        def capture():
            try:
                while not finished.is_set():
                    ok, frame = cap.read()
                    with frames:
                        if not ok:
                            latest[2] = '摄像头未返回画面，请检查连接或占用情况'
                            frames.notify_all()
                            return
                        latest[0] = frame
                        latest[1] += 1
                        frames.notify_all()
            except Exception as exc:
                with frames:
                    latest[2] = str(exc)
                    frames.notify_all()
        reader = threading.Thread(target=capture, daemon=True)
        reader.start()
        sequence = 0
        next_frame = 0
        while True:
            with frames:
                if not frames.wait_for(lambda: latest[1] > sequence or latest[2], timeout=3):
                    raise RuntimeError('摄像头未返回新画面')
                if latest[2]:raise RuntimeError(latest[2])
                frame, sequence = latest[:2]
            now = time.monotonic()
            if now < next_frame:
                time.sleep(next_frame - now)
                with frames:
                    frame, sequence = latest[:2]
            next_frame = time.monotonic() + 1 / fps
            if item['stereo'] and view != 'stereo':
                mid = frame.shape[1]//2
                frame = frame[:, :mid] if view == 'left' else frame[:, mid:]
            if frame.shape[0] > resolution:
                width = max(2, round(frame.shape[1] * resolution / frame.shape[0] / 2) * 2)
                frame = cv2.resize(frame, (width, resolution), interpolation=cv2.INTER_AREA)
            ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                raise RuntimeError('画面编码失败')
            if os.environ.get('PI_CAMERA_PROTOCOL') == 'binary':
                write_frame(sys.stdout.buffer, encoded, frame.shape[1], frame.shape[0])
            else:
                print(json.dumps(dict(jpeg=base64.b64encode(encoded).decode('ascii'),
                                     width=frame.shape[1], height=frame.shape[0])), flush=True)
    finally:
        if 'finished' in locals():
            finished.set()
            reader.join(timeout=1)
            # The lease watchdog exits the process if the driver is stuck;
            # never release OpenCV capture concurrently with a blocked read.
            if not reader.is_alive():cap.release()
        else:
            cap.release()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--device', default='/dev/video0')
    parser.add_argument('--view', choices=('left','right','stereo'), default='left')
    parser.add_argument('--resolution', type=int, choices=(480, 720), default=720)
    parser.add_argument('--fps', type=int, choices=(15, 30), default=30)
    args = parser.parse_args()
    try:
        if args.list:
            print(json.dumps(dict(devices=devices())))
        else:
            stream(args.device, args.view, args.resolution, args.fps)
    except Exception as exc:
        print(json.dumps(dict(error=str(exc))), flush=True)
