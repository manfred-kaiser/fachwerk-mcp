# Measurement plan for 0.3.0 (baseline pilot)

Written on 2026-12-07 before the first run. The baseline is measured with the old interface (commit `a9bb417`: 37 tools, old parameter names). The same tasks are run again with 0.3.0 later.

## Setup

| Item | Value |
|---|---|
| Project | ssh-mitm at commit `fcade6a` (release 6.0.1 plus the failing honeypot test) |
| Model | Sonnet (`claude-sonnet-5-5`) |
| Arms | `own` (own tools only), `always` (server loaded from the first turn) |
| Server | `a9bb417`, installed in its own venv, started with `measure --server` |
| Runs | 3 per task and arm, one warm-up run per arm (not counted) |
| Limits | 3 USD and 1800 s per run |
| Processes | 4 `measure` processes in parallel, one per task, each running both arms alternately (decided after the first run had started; the first sequential warm-up runs of `honeypot-fallback` are kept). Seconds are not comparable between runs because they share the CPU. |

## Tasks

| Task | Solved when |
|---|---|
| `honeypot-fallback` | the target test, all integration tests and the unit tests pass (hidden test files restored) |
| `callers` | the four real callers of `detect_deployment` are listed, nothing else |
| `rename` | `detect_deployment` is gone, `detect_variant` occurs 8 times, the modules import, the unit tests pass |
| `signature` | `detect_deployment(environ: Mapping[str, str])` has no default, at least 4 calls pass `os.environ`, the unit tests pass |

## Measures

Main: turns and cost from request 2 on (`runs.csv`). Secondary: solved, server calls, tool errors, native Python edits, context growth, cache read and written by the first request.

## What this pilot can and cannot say

3 runs per cell give the spread of each measure, not a decision. The spread decides how many runs the 0.3.0 comparison needs (about 9 runs per cell to see a difference of 2 turns at a standard deviation of 1.5). The decision rule for 0.3.0 is fixed before its runs and written here then: solved at most 10 points worse, turns at most 5 % worse, bootstrap interval on paired differences per task. Without a clear result the question stays open.

Cost is an estimate at API prices. A subscription does not pay it, but the runs use up its quota.

## Change to `honeypot-fallback` (2026-12-07, after 2 counted runs)

The first version of the task could not be verified by the agent: the test starts ssh-mitm as a subprocess that imports the copy of `sshmitm` installed in the project's `.venv`, and the prompt's command had no `PYTHONPATH`. The number of turns then followed how long an agent kept trying, not the tools (see `NOTES-honeypot-fallback.md`). Those runs are kept in `baseline-sonnet-0.2.1/honeypot-v1-excluded` and are not used.

Version 2: a `setup` step puts `run-tests.sh` (`PYTHONPATH=. exec .venv/bin/python -m pytest "$@"`) in the working copy, the prompt names it, and it is on the allow list. Identical for both arms, and to be used unchanged for 0.3.0. Checked: without the fix the target test fails (2 failed), with the fix of an earlier run applied it passes (2 passed), both through `run-tests.sh`.

The first attempt at version 2 also failed: `measure` splits a `setup` text like a shell but runs it without one, so `>` and `&&` made no file and the script was missing in 5 runs (`honeypot-v2-excluded`, not used). The setup is now `["sh", "-c", "..."]`. The first counted runs of version 3 had the script, used it and confirmed their fix.

## Comparison run with 0.3.0.dev0 (fixed before the first run, 2026-12-07)

- Server: fachwerk-mcp 0.3.0.dev0 from commit `ae225d2` (19 tools, one argument vocabulary), own venv, `ruff 0.17.6`, `ty 1.2.0`, same project, model, tasks, task version 3 of `honeypot-fallback`, limits and allow list as in the baseline.
- Arms: `own` (control: unchanged, shows drift of Claude Code, time of day and cache) and `always` (the new server). 5 runs per task and arm, one warm-up run per arm. 4 processes in parallel (one per task, both arms alternating).
- Main measures: turns and cost per run. Secondary: solved, tool errors, calls by tool (`tools/mix.py`, `tools/errs.py`).
- Decision rule, applied per task and over all tasks, on the paired difference of the means (`always` 0.3.0.dev0 minus `always` baseline, and the same for the control `own`), with a 95 % bootstrap interval: the new server is not worse if solved is at most 10 points lower and turns are at most 5 % higher; it is better if turns and cost are lower with intervals that exclude zero. If the control `own` moves by more than 5 % between the two series, the difference of the `always` arms is not read on its own, the change of the control is subtracted first (difference of differences). Anything else: the question stays open.
- Not tested and to be said with the result: one model, one project, deterministic tasks (very small spread), new tool descriptions as well as fewer tools.

### Amendment to the decision rule (2026-12-07, after the interim numbers of three tasks)

The reference for both servers is the arm `own` of both series pooled into one mean per task (the arm has the same tools in both series, so the differences between the series are noise and drift). The savings are `1 - mean(always) / mean(own pooled)` for turns and for cost, per task, with 95 % bootstrap intervals (seed 20261207). The difference of the differences of the control, which the rule above names, is not used. This was chosen by the user after the interim numbers of `callers`, `rename` and `signature` were known; `honeypot-fallback` was not yet measured. The old and the new `own` means are reported next to each other as well, so that the drift stays visible.

### Change to `honeypot-fallback` for the comparison run: version 4 (2026-12-07, before its runs)

The visible test of version 3 names the cause (the function and the stale transport) in its docstring and in an assertion message. An agent that reads the test knows the fix, so the task measured whether the agent reads the test. Six runs of 0.3.0.dev0 were made with it (`honeypot-v3-excluded`, not used; turns `own` 11, 9, 10, `always` 16, 12, 10) and the measurement was stopped.

Version 4: a setup step (`tasks/neutralize-test.py`) removes the explanation of the cause from the visible test (three places); the scenario and the expected behaviour stay, the check restores the original test files. Nothing else in the project names the cause apart from the source code itself, and the agent has no `git log`. Checked in a copy: the test no longer names `Authenticator`, `transport` or the functions, and with the known fix it passes (2 passed).

Scope for this task: 0.3.0.dev0 against `own` only (no 0.2 run of version 4, so the pooled reference of the other tasks is not used here). 8 runs per arm (4 processes with 4 runs each, one warm-up run per process), model, limits, allow list and `run-tests.sh` as before. Compared by the saving of turns and cost of `always` against `own` with 95 % bootstrap intervals; the decision rule above applies (not worse: solved at most 10 points lower, turns at most 5 % higher).

### Change to `honeypot-fallback`: version 5 (2026-12-07, after the first four runs of version 4)

Version 4 neutralised the visible test with a setup step. That step changes a tracked file in the working copy, and `git diff` (on the allow list) showed the removed text: the first run of `own` called `git diff` in its first request and saw the explanation of the cause. It was a flaw of the task, not a rule broken by the agent. The four runs of version 4 (one per process, `honeypot-v4-excluded`) are not used.

Version 5: the project for this task is a copy without the git history (`base-v5`): the neutral test is committed as the only commit, so `git diff` and `git status` show nothing and there is no earlier commit (`git diff HEAD~1` fails). Checked: no object of the repository contains the explanation (the one text with a similar first line belongs to another test about another feature), `git diff` has no lines, the sources equal those of the earlier base byte for byte. The task, the prompt, `run-tests.sh`, the allow list, the check and the plan of the runs (8 runs per arm, 4 processes, 0.3.0.dev0 against `own`) stay as in version 4; the setup step only creates `run-tests.sh`.
