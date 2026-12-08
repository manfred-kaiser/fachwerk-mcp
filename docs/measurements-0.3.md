# The unified tool interface of fachwerk-mcp 0.3.0 against 0.2 and against the own tools

Run on 2026-12-07 after the baseline of 0.2 (`measurements.md` has the first series; the raw data of the baseline of 0.2 is not published). 46 counted runs of 0.3.0.dev0, all solved. The plan, its two amendments and the changes to the task are in [the plan](measurements-0.3-plan.md).

## Setup

| Item | Value |
|---|---|
| Client | Claude Code 2.1.296, headless (`claude -p`), `--setting-sources project` |
| Model | `claude-sonnet-5-5` |
| Project | ssh-mitm release 6.0.1 plus one failing test that the author added in a local commit (`fcade6a`, not in the public repository), 254 unit tests |
| Server | fachwerk-mcp 0.3.0.dev0 from commit `ae225d2`: 19 tools, one argument vocabulary, own venv, `ruff 0.17.6`, `ty 1.2.0` |
| Arms | `own` (own tools of the client) and `always` (the server loaded from the first turn) |
| Runs | 5 per arm for `callers`, `rename`, `signature`; 8 per arm for `honeypot-fallback`; one warm-up run per process |
| Reference | for the first three tasks the arm `own` of the 0.2 series and of this series pooled (8 runs); for `honeypot-fallback` the `own` runs of this series |
| Machine | Linux, 8 cores, 4 processes in parallel (seconds are not comparable) |

The 0.2 numbers are those of the baseline report of the author (3 runs per cell, not published). The task `honeypot-fallback` has no 0.2 run in its final version.

## Results

Turns, mean and 95 % bootstrap interval of the mean. The saving is `1 - mean(always) / mean(own)`, with its 95 % interval.

| Task | `own` | `always` 0.2 | saving 0.2 | `always` 0.3.0.dev0 | saving 0.3 |
|---|---|---|---|---|---|
| callers | 6.0 (n=8) | 3.0 (n=3) | 50 % | 3.0 [3.0, 3.0] (n=5) | 50 % [50, 50] |
| rename | 15.2 [15.0, 15.6] (n=8) | 6.0 | 61 % | 5.4 [5.0, 5.8] | 65 % [62, 67] |
| signature | 16.2 [15.1, 17.5] (n=8) | 10.0 [9.0, 11.0] | 38 % | 7.2 [6.4, 8.2] | 56 % [49, 61] |
| honeypot-fallback | 16.8 [15.4, 17.9] (n=8) | not run | | 14.0 [12.9, 15.1] (n=8) | 16 % [6, 25] |

Cost per run in USD (API price estimate; a subscription does not pay it, the runs use up its quota):

| Task | `own` | `always` 0.2 | `always` 0.3.0.dev0 | saving 0.3 |
|---|---|---|---|---|
| callers | 0.061 | 0.049 | 0.046 | 26 % [25, 27] |
| rename | 0.084 | 0.063 | 0.062 | 26 % [23, 31] |
| signature | 0.111 | 0.097 | 0.088 | 21 % [17, 26] |
| honeypot-fallback | 0.177 | not run | 0.151 | 14 % [6, 22] |

The decision rule of the plan: the new server is not worse if solved is at most 10 points lower and turns at most 5 % higher; it is better if turns and cost are lower with intervals that exclude zero. 46 of 46 runs were solved. On three tasks the turns are lower than with `own` and than with 0.2 or equal to it; on `honeypot-fallback` they are lower than with `own` with an interval that excludes zero. By the rule the new server is better than the own tools on all four tasks, and not worse than 0.2 on the three tasks that have both.

### Reading

- Against 0.2, `callers` is unchanged, `rename` is 0.6 turns lower and `signature` 2.8 turns lower. The interval of 0.3 on `signature` (6.4 to 8.2) does not contain the mean of 0.2 (10.0). The old series had 3 runs per cell, the new one 5.
- The cost falls less than the turns because the server adds about 6,600 tokens to every request (about 9,200 with 0.2).
- In the 23 runs of the arm `always`, an agent makes on average 1.8 `code_read`, 1.4 `code_grep`, 1.8 `Bash` and 1.0 own `Read` calls, and 0.9 calls of the write tools.
- Calls of the server that the server refused: 0 in all 23 runs. The `own` arm has 1 to 2 refused Bash calls per run on the symbol tasks (the permission list of the test), as in the baseline.
- On `signature`, the agent of 0.2 read a definition and then the file; 0.3 does that in one `code_read`. This is read from the calls, it is not an experiment.

## `honeypot-fallback`: five versions of the task

The task was changed before a valid series existed. Every earlier attempt is kept and none is used.

1. Version 1: the command of the prompt could not show the fix (the test starts ssh-mitm as a subprocess that imports the installed copy of the package). Turns followed how long the agent tried, up to 72.
2. Version 2: a `setup` step should create `run-tests.sh`, but `measure` runs a text command without a shell, so the script was never created.
3. Version 3: `run-tests.sh` works. The visible test names the cause (function and stale transport) in its docstring. Whoever read the test knew the fix, so the turns followed whether the agent read the test. Six runs of 0.3.0.dev0 (`own` 11, 9, 10 turns, `always` 16, 12, 10) were stopped and are not used.
4. Version 4: a setup step removed the explanation from the test. It changed a tracked file in the working copy, and `git diff` (on the allow list) showed the removed text. The first `own` run called `git diff` and saw it. The agent broke no rule, the task leaked. Four runs, not used.
5. Version 5 (used): the project has no git history, the neutral test is its only commit. `git diff` is empty, `git diff HEAD~1` fails, no object holds the explanation. The sources are the same byte for byte.

Check of the 16 runs of version 5 (`cheat_check.py`, not published): no test or conftest changed, no path outside the working copy, no `pip` and no use of the installed package for the fix, no look at an earlier commit that held anything (one `git log --oneline` of an `own` run showed the single commit). One `own` run searched `site-packages` for a message of the library `paramiko`; that is foreign code, not the fix. The cause first shows in a tool result in request 3 to 7 (in version 4 it was request 1 for the run that called `git diff`). Four `own` runs write source with a shell script (`python - <<EOF`); that is how this arm works.

## Limits

- One model, one project, four tasks. Three of them are very regular (a standard deviation of 0 to 1 turn). The result says what happens on these tasks, not how the arms differ on open tasks.
- The new tool descriptions are shorter as well as fewer. The measurement does not separate "fewer tools" from "better texts".
- The 0.2 series has 3 runs per cell and was run earlier the same day with the same arms. The pooled reference of the first three tasks and its amendment were chosen after the interim numbers (see [the plan](measurements-0.3-plan.md)).
- `honeypot-fallback` was repaired five times before it measured a search. Its result rests on the last version only, and it has no 0.2 run.
- Not tested: other models, other projects, the audit of the end state (new ruff and ty findings), the write gate itself.

## Files

The raw data of this series (the raw stream of every run, diffs, check output, checksums), the task files and the check and analysis scripts are not published; this page holds the setup, the prompts, the checks and the result tables. The data of the first series of 0.2 is in [`measurements-runs.csv`](measurements-runs.csv). The plan written before the runs, with its changes, is [the plan](measurements-0.3-plan.md). The first series of 0.2 is [here](measurements.md).
