import unittest

import textutil


class TextutilTest(unittest.TestCase):
    def test_title_case(self):
        self.assertEqual(textutil.title_case("hello world"), "Hello World")


if __name__ == "__main__":
    unittest.main()
