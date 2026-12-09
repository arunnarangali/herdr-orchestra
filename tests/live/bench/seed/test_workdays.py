import unittest
from datetime import date

import workdays


class WorkdaysTest(unittest.TestCase):
    def test_midweek(self):
        self.assertEqual(workdays.add_workdays(date(2026, 1, 5), 1), date(2026, 1, 6))


if __name__ == "__main__":
    unittest.main()
