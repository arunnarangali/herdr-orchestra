"""Expense records. Amounts are whole paise (1 rupee = 100 paise), never floats."""
import csv
import io
import re


def format_paise(paise):
    return f"{paise // 100}.{paise % 100:02d}"


def totals(csv_text):
    out = {}
    for n, row in enumerate(csv.reader(io.StringIO(csv_text)), start=1):
        if n == 1 or not row:
            continue
        amount = row[2].strip() if len(row) > 2 else ""
        m = re.fullmatch(r"(\d+)(?:\.(\d{1,2}))?", amount)
        if not m:
            raise ValueError(f"line {n}: bad amount {amount!r}")
        paise = int(m[1]) * 100 + int((m[2] or "0").ljust(2, "0"))
        cat = row[1].strip()
        out[cat] = out.get(cat, 0) + paise
    return out
