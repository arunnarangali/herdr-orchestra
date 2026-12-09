"""Expense records. Amounts are whole paise (1 rupee = 100 paise), never floats."""


def format_paise(paise):
    return f"{paise // 100}.{paise % 100:02d}"
