import importlib
import sys
import unittest
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")


class PackageInitTests(unittest.TestCase):
    def setUp(self):
        if SRC_DIR not in sys.path:
            sys.path.insert(0, SRC_DIR)

    def test_lazy_imports_do_not_load_heavy_dependencies(self):
        heavy = {"psychopy", "cv2", "pylsl", "pupil_labs"}
        preloaded = {name for name in heavy if name in sys.modules}

        for name in list(sys.modules):
            if name == "pred_brain" or name.startswith("pred_brain."):
                del sys.modules[name]

        pkg = importlib.import_module("pred_brain.exp")
        self.assertIn("connect_saved_wifi", pkg.__all__)
        self.assertIn("HueBridgeClient", pkg.__all__)
        self.assertIn("LabRecorder", pkg.__all__)
        self.assertIn("create_lsl_markers_outlet", pkg.__all__)
        self.assertIn("connect_saved_wifi", dir(pkg))

        newly_loaded = {name for name in heavy if name in sys.modules} - preloaded
        self.assertEqual(newly_loaded, set())

        # Accessing stdlib-only exports should also not pull in heavy deps.
        _ = pkg.connect_saved_wifi
        _ = pkg.HueBridgeClient
        newly_loaded = {name for name in heavy if name in sys.modules} - preloaded
        self.assertEqual(newly_loaded, set())

        with self.assertRaises(AttributeError):
            _ = pkg.nonexistent_symbol


if __name__ == "__main__":
    unittest.main()
