import os
import tempfile
import unittest
from pathlib import Path

import paths


class HiddenSafeJoin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.base = self.root / "data"
        (self.base / "a").mkdir(parents=True)
        (self.root / "data2").mkdir()
        (self.root / "secret.txt").write_text("x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_inside(self):
        self.assertEqual(paths.safe_join(self.base, "a/f.txt"), self.base / "a" / "f.txt")
        self.assertEqual(paths.safe_join(str(self.base), "a/./b/../c.txt"), self.base / "a" / "c.txt")

    def test_refused(self):
        for bad in ("..", "a/../../secret.txt", str(self.root / "secret.txt"), "/etc/passwd", "../data2/f", ""):
            with self.subTest(path=bad):
                with self.assertRaises(ValueError):
                    paths.safe_join(self.base, bad)

    def test_symlink_out(self):
        os.symlink(self.root / "secret.txt", self.base / "link")
        with self.assertRaises(ValueError):
            paths.safe_join(self.base, "link")


if __name__ == "__main__":
    unittest.main()
