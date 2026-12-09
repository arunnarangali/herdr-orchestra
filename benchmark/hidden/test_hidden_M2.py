import unittest

import expenses

HEAD = "date,category,amount\n"


class HiddenTotals(unittest.TestCase):
    def test_totals(self):
        self.assertEqual(expenses.totals(HEAD + "2026-01-01,food,12.50\n2026-01-02,food,2\n2026-01-02,rent,100.5\n"),
                         {"food": 1450, "rent": 10050})

    def test_no_float_error(self):
        self.assertEqual(expenses.totals(HEAD + "d,a,0.10\nd,a,0.10\nd,a,0.10\n"), {"a": 30})

    def test_trim_and_blank_lines(self):
        self.assertEqual(expenses.totals(HEAD + "\nd, food ,1\n\nd,food,1\n"), {"food": 200})

    def test_bad_rows_name_their_line(self):
        for row in ("d,food,", "d,food,abc", "d,food,-1", "d,food,1.234"):
            with self.subTest(row=row):
                with self.assertRaises(ValueError) as cm:
                    expenses.totals(HEAD + "d,food,1\n" + row + "\n")
                self.assertIn("line 3", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
