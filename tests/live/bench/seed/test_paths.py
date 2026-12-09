import unittest

import paths


class PathsTest(unittest.TestCase):
    def test_ext(self):
        self.assertEqual(paths.ext("A.TXT"), ".txt")


if __name__ == "__main__":
    unittest.main()
