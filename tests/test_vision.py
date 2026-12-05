from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper
from PIL import Image

from panel.app import App
from panel.model import Store
from panel.vision import Vision
from server import Handler, PanelHTTPServer


def detector_fixture():
    candidates = np.zeros((1, 6, 336), dtype=np.float32)
    candidates[0, :, :4] = np.array([
        [64, 64, 64, 32, .90, .10],
        [65, 64, 64, 32, .80, .20],
        [64, 64, 64, 32, .05, .70],
        [64, 5, 64, 8, .98, .01],
    ]).T
    output = numpy_helper.from_array(candidates, 'candidates')
    graph = helper.make_graph(
        [helper.make_node('Constant', [], ['output'], value=output)],
        'camera-test',
        [helper.make_tensor_value_info('image', TensorProto.FLOAT, [1, 3, 128, 128])],
        [helper.make_tensor_value_info('output', TensorProto.FLOAT, list(candidates.shape))],
    )
    model = helper.make_model(graph, ir_version=9, opset_imports=[helper.make_opsetid('', 17)])
    helper.set_model_props(model, {'task': 'detect', 'names': "{0: '红柱', 1: 'blue_pillar'}"})
    return model.SerializeToString()


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.vision = Vision(self.directory.name)
        self.model = detector_fixture()
        image = BytesIO()
        Image.new('RGB', (320, 160), 'white').save(image, 'JPEG')
        self.jpeg = image.getvalue()

    def test_filter_coordinates_suppression_and_persistence(self):
        self.assertIsNone(self.vision.status()['model'])
        imported = self.vision.import_file('绕柱.onnx', BytesIO(self.model))
        self.assertEqual(imported['model']['classes'], ['红柱', 'blue_pillar'])
        results = self.vision.detect(self.jpeg, .35)['detections']
        self.assertEqual([x['label'] for x in results], ['红柱', 'blue_pillar'])
        self.assertEqual(results[0]['box'], [.25, .25, .75, .75])
        self.assertEqual(len(self.vision.detect(self.jpeg, .85)['detections']), 1)

        with self.assertRaises(ValueError):
            self.vision.import_file('bad.onnx', BytesIO(b'invalid'))
        with self.assertRaises(ValueError):
            self.vision.import_file('weights.pt', BytesIO(self.model))
        restarted = Vision(self.directory.name)
        self.assertEqual(restarted.status(), imported)
        self.assertEqual(restarted.detect(self.jpeg, .35)['detections'], results)

    def test_corrupt_saved_model_can_be_replaced(self):
        self.vision.path.parent.mkdir()
        self.vision.path.write_bytes(b'not a ZIP')
        self.assertTrue(self.vision.status()['error'])
        self.vision.import_file('working.onnx', BytesIO(self.model))
        self.assertEqual(self.vision.status()['error'], '')

    def test_http_opt_in_detection_matches_jpeg_and_rejects_untrusted_import(self):
        app = App(Store(Path(self.directory.name) / 'app'))
        server = PanelHTTPServer(('127.0.0.1', 0), Handler)
        server.app, server.csrf = app, 'vision-test'
        app.get_session = lambda _: SimpleNamespace(camera=SimpleNamespace(
            frame_snapshot=lambda identifier, after: (self.jpeg, 12, (320, 160)),
        ))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(app.close)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_port}'
        upload = url + '/api/vision/import?name=pillars.onnx'
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(upload, data=self.model), timeout=4)
        self.assertEqual(error.exception.code, 403)
        with urlopen(Request(upload, self.model, {'X-Pi-Token': server.csrf}), timeout=4) as response:
            self.assertEqual(json.load(response)['model']['name'], 'pillars.onnx')

        frames = url + '/api/robots/test/camera/frame?id=test-camera'
        with urlopen(frames, timeout=4) as response:
            self.assertIsNone(response.headers.get('X-Pi-Vision'))
            self.assertEqual(response.read(), self.jpeg)
        with urlopen(frames + '&confidence=.85', timeout=4) as response:
            self.assertEqual(response.headers['X-Frame-Sequence'], '12')
            result = json.loads(response.headers['X-Pi-Vision'])
            self.assertEqual(result['detections'][0]['label'], '红柱')
            self.assertEqual(response.read(), self.jpeg)
