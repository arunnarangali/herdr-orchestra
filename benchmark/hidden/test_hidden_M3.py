import unittest
from datetime import date

import workdays

add = workdays.add_workdays


class HiddenWorkdays(unittest.TestCase):
    def test_skips_weekends(self):
        self.assertEqual(add(date(2026, 1, 2), 1), date(2026, 1, 5))     # Fri + 1 = Mon
        self.assertEqual(add(date(2026, 1, 5), 5), date(2026, 1, 12))    # Mon + 5 = Mon
        self.assertEqual(add(date(2026, 1, 8), 2), date(2026, 1, 12))    # Thu + 2 = Mon
        self.assertEqual(add(date(2026, 1, 5), 10), date(2026, 1, 19))

    def test_weekend_start(self):
        self.assertEqual(add(date(2026, 1, 3), 1), date(2026, 1, 5))     # Sat + 1 = Mon
        self.assertEqual(add(date(2026, 1, 4), 1), date(2026, 1, 5))     # Sun + 1 = Mon

    def test_zero(self):
        self.assertEqual(add(date(2026, 1, 7), 0), date(2026, 1, 7))
        self.assertEqual(add(date(2026, 1, 3), 0), date(2026, 1, 3))

    def test_negative(self):
        with self.assertRaises(ValueError):
            add(date(2026, 1, 5), -1)


if __name__ == "__main__":
    unittest.main()
