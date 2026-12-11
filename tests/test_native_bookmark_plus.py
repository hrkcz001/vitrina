"""Check plus-control acceptance integrity without launching Firefox."""
import contextlib
import copy
import importlib.util
import io
from pathlib import Path
import unittest


SPEC = importlib.util.spec_from_file_location(
    'native_bookmark_plus', Path(__file__).with_name('native-bookmark-plus.py'))
assert SPEC is not None and SPEC.loader is not None
plus = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(plus)


def aligned_geometry():
    # Native glyphs retain their optical offset, not mathematical slot centering.
    control = {
        'rect': {'x': 100, 'y': 20, 'top': 20, 'bottom': 44, 'width': 24, 'height': 24},
        'label': {'x': 106, 'y': 21, 'top': 21, 'bottom': 37, 'width': 12, 'height': 16},
        'glyphFont': {'family': 'sans-serif', 'weight': '400', 'size': '16px',
                      'lineHeight': '16px', 'alignContent': 'normal', 'verticalAlign': 'baseline'},
        'hit': True, 'clipPath': 'polygon(0 0, 100% 0, 100% 100%)',
        'pointerEvents': 'none',
    }
    return {'rows': 2, 'rowHeight': 24, 'toolbar': {'height': 48, 'bottom': 48},
            'controls': [control, copy.deepcopy(control)]}


class PlusGeometryTests(unittest.TestCase):
    def test_aligned_labels_keep_native_optical_offset(self):
        plus.check_geometry(aligned_geometry())

    def test_one_label_shifted_down_eight_pixels_is_rejected(self):
        data = aligned_geometry()
        for key in ('top', 'bottom'):
            data['controls'][1]['label'][key] += 8
        with self.assertRaisesRegex(AssertionError, r'glyph (top|bottom) bounds'):
            plus.check_geometry(data)


class PlusArgumentTests(unittest.TestCase):
    required = ['--browser', 'firefox.exe', '--xpi', 'vitrina.xpi', '--output', 'output']

    def test_downward_probe_requires_probe_only(self):
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            with self.assertRaises(SystemExit) as result:
                plus.parse_args(self.required + ['--probe-downward'])
        self.assertEqual(result.exception.code, 2)
        self.assertIn('--probe-downward requires --probe-only', error.getvalue())

    def test_downward_probe_with_probe_only_is_diagnostic(self):
        args = plus.parse_args(self.required + ['--probe-downward', '--probe-only'])
        self.assertTrue(args.probe_downward)
        self.assertTrue(args.probe_only)


if __name__ == '__main__':
    unittest.main()
