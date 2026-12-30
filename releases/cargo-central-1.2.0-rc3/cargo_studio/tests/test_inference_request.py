import json
from pathlib import Path
import tempfile
import unittest

from cargo_studio.inference import read_request


class InferenceRequestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'wide.png').touch()
        (self.root / 'detail.png').touch()
        self.path = self.root / 'job.json'
        self.request = {
            'images': {'forward': 'wide.png', 'forward_hd': 'detail.png'},
            'classes': [{
                'id': 1, 'text': 'iron ore',
                'view_boxes': {
                    'forward': {'boxes': [[0.2, 0.3, 0.4, 0.5]], 'box_labels': [1]},
                    'forward_hd': {'boxes': [[0.3, 0.4, 0.5, 0.6], [0.7, 0.8, 0.85, 0.9]], 'box_labels': [1, 0]},
                },
            }],
        }

    def read(self):
        self.path.write_text(json.dumps(self.request))
        return read_request(self.path)

    def test_preserves_independent_view_boxes_and_polarities(self):
        images, (ore,) = self.read()
        self.assertEqual(images['forward'], self.root / 'wide.png')
        self.assertEqual(ore.view_boxes['forward'].boxes, ((0.2, 0.3, 0.4, 0.5),))
        self.assertEqual(ore.view_boxes['forward'].box_labels, (1,))
        self.assertEqual(ore.view_boxes['forward_hd'].box_labels, (1, 0))
        self.assertEqual(ore.view_boxes['forward_hd'].boxes[1], (0.7, 0.8, 0.85, 0.9))

    def test_omitted_view_uses_only_text(self):
        del self.request['classes'][0]['view_boxes']['forward_hd']
        _, (ore,) = self.read()
        self.assertNotIn('forward_hd', ore.view_boxes)

    def test_rejects_boxes_for_unspecified_image(self):
        del self.request['images']['forward_hd']
        with self.assertRaisesRegex(ValueError, 'only name requested views'):
            self.read()

    def test_rejects_default_boxes_for_two_views(self):
        prompt = self.request['classes'][0]
        prompt.update(prompt.pop('view_boxes')['forward'])
        with self.assertRaisesRegex(ValueError, 'specify boxes by view'):
            self.read()

    def test_accepts_default_boxes_for_one_view(self):
        del self.request['images']['forward_hd']
        prompt = self.request['classes'][0]
        prompt.update(prompt.pop('view_boxes')['forward'])
        _, (ore,) = self.read()
        self.assertEqual(ore.view_boxes['forward'].box_labels, (1,))

    def test_rejects_mismatched_box_polarities(self):
        self.request['classes'][0]['view_boxes']['forward_hd']['box_labels'] = [1]
        with self.assertRaisesRegex(ValueError, 'equal-length'):
            self.read()

    def test_rejects_inverted_normalized_box(self):
        self.request['classes'][0]['view_boxes']['forward']['boxes'] = [[0.5, 0.2, 0.3, 0.6]]
        with self.assertRaisesRegex(ValueError, 'normalized'):
            self.read()


if __name__ == '__main__':
    unittest.main()
