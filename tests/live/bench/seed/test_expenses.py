import unittest

import expenses


class ExpensesTest(unittest.TestCase):
    def test_format_paise(self):
        self.assertEqual(expenses.format_paise(1250), "12.50")


if __name__ == "__main__":
    unittest.main()
