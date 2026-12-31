import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

MARKERS_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "pred_brain" / "exp" / "markers.py"
)


class _FakeArray(list):
    @property
    def shape(self):
        return (len(self),)

    def astype(self, *args, **kwargs):
        return self


def _make_fake_numpy():
    fake_np = MagicMock()
    fake_np.bool_ = bool
    fake_np.int8 = int
    fake_np.asarray.side_effect = lambda seq, dtype=None: _FakeArray(
        [float(x) for x in seq]
    )
    fake_np.where.side_effect = lambda cond, a, b: _FakeArray([a, b])
    fake_np.fliplr.side_effect = lambda arr: arr
    fake_np.flipud.side_effect = lambda arr: arr
    fake_np.ascontiguousarray.side_effect = lambda arr: arr
    return fake_np


def load_markers_module():
    fake_cv2 = MagicMock()
    dictionary = Mock(markerSize=6, bytesList=list(range(50)))
    fake_cv2.aruco.getPredefinedDictionary.return_value = dictionary
    fake_cv2.aruco.DICT_APRILTAG_36H11 = 1
    fake_cv2.aruco.generateImageMarker.return_value = 1
    fake_cv2.copyMakeBorder.return_value = 1
    fake_cv2.BORDER_CONSTANT = 0

    fake_visual = MagicMock()
    fake_visual.ImageStim.side_effect = lambda **kwargs: Mock(**kwargs)
    fake_psychopy = MagicMock(visual=fake_visual)

    modules = {
        "cv2": fake_cv2,
        "numpy": _make_fake_numpy(),
        "psychopy": fake_psychopy,
    }

    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location(
            "markers_under_test", MARKERS_PATH
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, fake_cv2, fake_visual


class MarkersTests(unittest.TestCase):
    def setUp(self):
        self.markers, self.cv2, self.visual = load_markers_module()
        self.win = Mock(size=(1000, 800))

    def test_auto_layout_fails_fast_before_generating_markers(self):
        with self.assertRaisesRegex(ValueError, "4, 6, or 8"):
            self.markers.create_fiducial_marker_stimuli(
                win=self.win,
                marker_family="36h11",
                marker_ids=[0, 1, 2],
                marker_size_pixels=100,
                auto_layout=True,
            )
        self.cv2.aruco.generateImageMarker.assert_not_called()
        self.visual.ImageStim.assert_not_called()

    def test_duplicate_marker_ids_emit_warning(self):
        with self.assertWarnsRegex(UserWarning, "Duplicate marker IDs"):
            stimuli = self.markers.create_fiducial_marker_stimuli(
                win=self.win,
                marker_family="36h11",
                marker_ids=[0, 0, 1, 2],
                marker_size_pixels=100,
                auto_layout=True,
            )
        self.assertEqual(len(stimuli), 4)

    def test_clockwise_positions_for_four_markers(self):
        positions = self.markers._calculate_marker_positions(
            window_size_pixels=(1000, 800),
            number_of_markers=4,
            marker_size_pixels=100,
        )
        self.assertEqual(
            positions,
            [(-450.0, 350.0), (450.0, 350.0), (450.0, -350.0), (-450.0, -350.0)],
        )

    def test_rejects_boolean_and_float_marker_ids(self):
        with self.assertRaises(TypeError):
            self.markers._validate_marker_ids([True, 1])
        with self.assertRaises(TypeError):
            self.markers._validate_marker_ids([1.0])


if __name__ == "__main__":
    unittest.main()
