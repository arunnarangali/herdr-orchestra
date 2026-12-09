"""Working-day arithmetic: Monday to Friday are working days."""
from datetime import timedelta


def add_workdays(start, n):
    """The date n working days after start, skipping Saturdays and Sundays."""
    if n < 0:
        raise ValueError("n must be 0 or more")
    d = start
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d
