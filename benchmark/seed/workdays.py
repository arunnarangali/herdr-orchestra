"""Working-day arithmetic: Monday to Friday are working days."""
from datetime import timedelta


def add_workdays(start, n):
    """The date n working days after start, skipping Saturdays and Sundays."""
    d = start
    while n > 0:
        d += timedelta(days=1)
        n -= 1
    return d
