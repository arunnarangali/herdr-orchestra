import unittest

import textutil


class HiddenSlugify(unittest.TestCase):
    def test_examples(self):
        self.assertEqual(textutil.slugify("Hello, World!"), "hello-world")
        self.assertEqual(textutil.slugify("Café Déjà vu"), "cafe-deja-vu")

    def test_runs_of_separators(self):
        self.assertEqual(textutil.slugify("  a--b__c  "), "a-b-c")
        self.assertEqual(textutil.slugify("Top 10 Tips"), "top-10-tips")

    def test_no_letters(self):
        self.assertEqual(textutil.slugify("!!!"), "")
        self.assertEqual(textutil.slugify(""), "")

    def test_accents_only(self):
        self.assertEqual(textutil.slugify("Ünïcödé"), "unicode")


if __name__ == "__main__":
    unittest.main()
