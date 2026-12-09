# Live benchmark results

One line per run of `tests/live/bench.sh` (real agents, 4 milestones). "Hidden tests" counts the milestones whose
hidden tests all pass: the coder never sees them, so they show whether the output is really correct. Tokens come
from `orch tokens` (each tool's own session log); "≥" means a log could not be read, so the real number is higher.

| Date | orch | Coder | Reviewer | Hidden tests | Merged | First pass | Fix rounds | Review rounds | Tokens | Time | Note |
|---|---|---|---|---|---|---|---|---|---|---|---|
