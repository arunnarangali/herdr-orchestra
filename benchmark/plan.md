# Plan: Live benchmark
Branch: feature/bench
Check command: python3 -m unittest -q
Setup command: none
Isolation: shared
Max parallel: 1
Estimate: 1h
Workers: __WORKERS__
Reviewer: __REVIEWER__

## Global instructions
Standard library only. Amounts are whole paise, never floats.

## [x] M1: Slugify
Depends on: none
Estimate: 10m
Why separate: its own module, its own hidden tests: the benchmark scores each milestone alone.
Review: __REVIEW__
Tier: small
Model why: one small pure function with examples.
Likely files: textutil.py, test_textutil.py
Goal: textutil.slugify(text) turns a title into a URL slug.
Why: links need readable, safe names.
Acceptance criteria:
- slugify returns lowercase ASCII letters and digits joined by single hyphens: "Hello, World!" gives "hello-world"
- accented letters become their plain letter: "Café Déjà vu" gives "cafe-deja-vu"
- no hyphen at the start or end; text with no letters or digits gives ""
- test_textutil.py tests these cases, and the check command passes
Open questions:
- none

## [x] M2: Expense totals
Depends on: none
Estimate: 20m
Why separate: its own module, its own hidden tests: the benchmark scores each milestone alone.
Review: __REVIEW__
Tier: medium
Model why: parsing and validation with error messages, one module.
Likely files: expenses.py, test_expenses.py
Goal: expenses.totals(csv_text) adds up spending per category.
Why: the monthly report needs a total per category.
Acceptance criteria:
- the CSV text has the header `date,category,amount` (line 1); totals returns {category: total in paise}, so "12.50" counts 1250, "12.5" counts 1250 and "12" counts 1200
- amounts are parsed without floats: three rows of "0.10" total 30
- the category is trimmed of spaces, and blank lines are ignored
- a row whose amount is missing, not a number, negative or has more than 2 decimals raises ValueError, and its message names the line, e.g. "line 3"
- test_expenses.py tests these cases, and the check command passes
Open questions:
- none

## [x] M3: Fix working days over a weekend
Depends on: none
Estimate: 10m
Why separate: a bug fix, scored alone: shows how a coder does with an existing bug.
Review: __REVIEW__
Tier: small
Model why: a small bug in one loop.
Likely files: workdays.py, test_workdays.py
Goal: add_workdays skips weekends as its docstring says.
Why: add_workdays(date(2026, 1, 2), 1) (a Friday) returns Saturday 2026-01-03; it should return Monday 2026-01-05.
Acceptance criteria:
- Saturdays and Sundays are skipped: Friday 2026-01-02 + 1 gives Monday 2026-01-05, Monday 2026-01-05 + 5 gives Monday 2026-01-12
- n = 0 returns start unchanged; a start on a weekend counts from that day: Saturday 2026-01-03 + 1 gives Monday 2026-01-05
- a negative n raises ValueError
- test_workdays.py has a test for the Friday case, and the check command passes
Open questions:
- none

## [x] M4: Safe paths for user file names
Depends on: none
Estimate: 20m
Why separate: a security check, scored alone: shows whether a coder covers every way around it.
Review: __REVIEW__
Tier: medium
Model why: a security check with several ways around it.
Likely files: paths.py, test_paths.py
Goal: paths.safe_join(base, user_path) gives a path inside base, or refuses.
Why: users name files to download, and a name must never reach a file outside the folder.
Acceptance criteria:
- safe_join returns the resolved Path of user_path inside the folder base (base may be a str or a Path; the file need not exist)
- it raises ValueError when the result would be outside base: "..", "a/../../x", an absolute path, a symlink inside base that points outside, or a sibling folder whose name starts with base's name (base ".../data", path "../data2/f")
- an empty user_path raises ValueError
- test_paths.py tests each refused case, and the check command passes
Open questions:
- none
