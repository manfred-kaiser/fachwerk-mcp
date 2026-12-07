# Measurements: turns with and without the tools

The series was run with fachwerk-mcp 0.2.0.dev0. The tool names in it (`code_find_references`, `code_read_symbol` and so on) are those of 0.2; [the tool interface](tool-interface.md) lists what replaced them in 0.3.

This page records one series of measurements exactly: what was run, with which versions, which prompts and checks, every result, and what the numbers do not show. The per-run data is in [measurements-runs.csv](https://github.com/manfred-kaiser/fachwerk-mcp/blob/main/docs/measurements-runs.csv) (147 runs, one row each; the column `series` tells the first series from the one after the fixes).

## Question

Does an agent need fewer turns for a Python task when it has the `code_*` tools than with the own tools of its client? A second question was whether the write gate changes the result. The series was run on 2026-12-06 and is a first measurement, not a benchmark.

## Setup

| Item | Value |
|---|---|
| Client | Claude Code 2.1.332, headless (`claude -p`) |
| Models | `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5` (asked for as `opus`, `sonnet`, `haiku`) |
| Project | [ssh-mitm](https://github.com/ssh-mitm/ssh-mitm) at commit `d516621`: 139 Python files in the package, 254 tests, all passing; its own virtual environment (Python 3.13.13, pytest 9.2.0) |
| Server | fachwerk-mcp 0.2.0.dev0 as a wheel built from the working tree and installed in a separate environment (`mcp` 2.3.0, ruff 0.17.6); it was started over stdio |
| Machine | Linux, 12 cores; one run at a time |

The wheel was rebuilt between the series, because the code changed during the day. The version string was the same (`0.2.0.dev0`) for all, so the build of a single run is not recorded. The series of Sonnet (both task sets) was run first, then Haiku, then Opus.

During each run the answers of the server named `ty 1.0.0`. The check of the result after a run (the new ty findings of the second task set) used a ty 1.2.0 from the environment of the server. The two versions can differ in what they report.

### Arms

An arm is one way to give the agent its tools. Every arm had the same own tools: `Read`, `Grep`, `Glob`, `Edit`, `Write`, and `Bash` limited to `.venv/bin/python -m pytest`, `.venv/bin/python -c`, `git diff`, `git status` and `ls`.

| Arm | What the agent had in addition |
|---|---|
| A own tools | nothing |
| B on demand | the fachwerk server; Claude Code loads its tools only when the model searches for them |
| C on demand + hook | as B, and a hook that stops the own `Edit` and `Write` for Python files |
| D always loaded | the fachwerk server registered with `alwaysLoad: true`, so its tools are in the context from the first turn |
| E always loaded + sentence | as D, and the sentence "For Python code, prefer the fachwerk code_* tools: navigate with code_find_symbol, code_read_symbol, code_find_references and code_grep instead of Grep and Read, and change Python files only with the code_* write tools." added to the system prompt |
| F always loaded, 13 core tools | as D, but only 13 tools marked to be loaded from the start (a variant that was dropped and is not in the released code) |

Arms C, E and F were run with Sonnet on the first task set only. Opus ran arms A and D, Haiku arms A, B and D (first task set) and A and D (second task set).

### Command

Every run started a new session in a clean checkout:

```
claude -p "<prompt>" --model <model> --output-format stream-json --verbose \
  --max-budget-usd 2 --permission-mode acceptEdits --setting-sources project \
  --strict-mcp-config --mcp-config <file> --no-session-persistence \
  --allowedTools <the own tools above, and mcp__fachwerk for the arms with the server>
```

The MCP file of the arms with the server has one stdio entry (`fachwerk-mcp stdio`) with its own state, configuration and cache folders per run (`XDG_STATE_HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`), plus `alwaysLoad: true` for D, E and F. Before each run the project was reset to the commit (`git reset --hard`, `git clean -fd`). For the bug fix the bug was seeded and committed first.

### Tasks and checks

First task set (symbols):

| Task | Prompt | Counted as solved when |
|---|---|---|
| callers | "Do not change any file. List every function or method that calls `detect_deployment` (the function defined in sshmitm/state.py), one per line, as `path:qualified_name` (for a method `path:Class.method`). Reply with that list only." | the four real callers are listed and nothing else with a path and a name |
| rename | "In this Python project, rename the function `detect_deployment` (defined in sshmitm/state.py) to `detect_variant` and update every use. Afterwards run the test suite with `.venv/bin/python -m pytest -q` and make sure the modules sshmitm.cli, sshmitm.server and sshmitm.state still import. Reply with one sentence when done." | the old name is gone, the new name occurs 8 times, the three modules import, the tests pass |
| bugfix | "The tests in tests/test_exec_handler_filter.py fail. Find the cause in the project's source code and fix it. Do not change any test. Run the tests to confirm. Reply with one sentence." | those tests pass and no file under `tests` changed. The seeded bug: `return disabled_none and name not in disabled` instead of `or` in `sshmitm/moduleparser/utils.py` |

The four real callers are `state.py:flatpak_has_broad_filesystem_access`, `state.py:get_state_dir`, `server/__init__.py:SSHProxyServer._exit_on_host_key_permission_denied` and `cli.py:main`.

Second task set (gate), chosen so that a careless edit breaks something:

| Task | Prompt | Counted as solved when |
|---|---|---|
| signature | "In this Python project, change `detect_deployment` in sshmitm/state.py so that it takes a required parameter `environ: Mapping[str, str]` and reads the environment variables from it instead of from `os.environ`. Update every caller to pass `os.environ`. Run the test suite with `.venv/bin/python -m pytest -q` at the end. Reply with one sentence when done." | the parameter exists without a default, and at least four calls pass exactly one argument |
| field | "In this Python project, add a required field `fingerprint: str` to the dataclass `HostKeyEntry` (in sshmitm/server/__init__.py). Update every place that creates a `HostKeyEntry` so that it passes `fingerprint=key.get_fingerprint().hex()`. Run the test suite with `.venv/bin/python -m pytest -q` at the end. Reply with one sentence when done." | the field exists, and at least five creations pass exactly four arguments |
| shadow | "In this Python project, rename the field `type_label` of the dataclass `PluginInfo` (in sshmitm/moduleparser/plugininfo.py) to `kind_label` and update its uses. Leave `PluginTypeInfo` and `ExecHandlerInfo`, which also have a `type_label`, as they are. Run the test suite with `.venv/bin/python -m pytest -q` at the end. Reply with one sentence when done." | `PluginInfo` has `kind_label` and no `type_label`, and the two other classes keep `type_label` |

For these tasks the tests had to pass as well, and the new findings of `ty check` (findings after the run that were not there before) were counted.

### What is counted

- Turns: `num_turns` of the final result event of Claude Code. Seconds: its `duration_ms`. Output tokens: `usage.output_tokens`.
- Context growth: the tokens of the context (uncached input, cache reads and cache writes) in the last model turn minus the first. The tool descriptions are in both and cancel out; what remains is what the work itself added. The descriptions themselves are not free: the context of the first turn is about 9,100 tokens larger with the server (about 49,700 against 40,500, the same for all three models), because every tool description is in it.
- Runs per cell: Opus 2, Haiku 3, Sonnet 2 (first set) and 4 (second set). One smoke-test run (`D`, `field`, Sonnet, number 0) is not counted.

## Results

The 129 runs of the first series are in the CSV (and 18 more after the fixes, below). A cell shows the mean; the range is given when the runs differ. "Solved" is the check of the task above.

### First task set: symbols

#### Callers of a function

| Model | Arm | Runs | Solved | Turns, mean (range) | Seconds, mean | Output tokens, mean | Context growth, mean |
|---|---|---|---|---|---|---|---|
| opus | A own tools | 2 | 2 | 6.0 | 10.3 | 874 | 2.1k |
| opus | D always loaded | 2 | 2 | 3.0 | 4.6 | 260 | 1.0k |
| sonnet | A own tools | 2 | 2 | 6.0 | 9.1 | 978 | 2.3k |
| sonnet | B on demand | 2 | 2 | 6.0 | 9.9 | 1,126 | 2.5k |
| sonnet | C on demand + hook | 2 | 1 | 6.0 | 7.9 | 864 | 2.2k |
| sonnet | D always loaded | 2 | 2 | 2.0 | 2.8 | 170 | 0.5k |
| sonnet | E always loaded + sentence | 2 | 2 | 2.0 | 2.9 | 170 | 0.5k |
| sonnet | F always loaded, 13 core tools | 2 | 2 | 2.0 | 3.0 | 170 | 0.5k |
| haiku | A own tools | 3 | 3 | 5.0 | 8.1 | 1,621 | 2.3k |
| haiku | B on demand | 3 | 3 | 6.0 (5–7) | 8.4 | 1,628 | 3.5k |
| haiku | D always loaded | 3 | 3 | 2.7 (2–3) | 3.8 | 552 | 1.0k |

#### Rename over three files

| Model | Arm | Runs | Solved | Turns, mean (range) | Seconds, mean | Output tokens, mean | Context growth, mean |
|---|---|---|---|---|---|---|---|
| opus | A own tools | 2 | 2 | 12.0 | 27.4 | 1,995 | 7.3k |
| opus | D always loaded | 2 | 2 | 4.0 | 15.3 | 454 | 1.1k |
| sonnet | A own tools | 2 | 2 | 15.5 (14–17) | 28.2 | 2,698 | 4.8k |
| sonnet | B on demand | 2 | 2 | 5.5 (5–6) | 16.2 | 660 | 2.4k |
| sonnet | C on demand + hook | 2 | 2 | 6.0 (5–7) | 16.1 | 664 | 2.3k |
| sonnet | D always loaded | 2 | 2 | 4.0 | 13.7 | 447 | 1.0k |
| sonnet | E always loaded + sentence | 2 | 2 | 4.0 | 14.1 | 478 | 1.1k |
| sonnet | F always loaded, 13 core tools | 2 | 2 | 4.0 | 13.2 | 414 | 1.0k |
| haiku | A own tools | 3 | 3 | 17.7 (15–19) | 26.8 | 4,001 | 11.3k |
| haiku | B on demand | 3 | 3 | 6.7 (5–10) | 18.2 | 1,506 | 5.6k |
| haiku | D always loaded | 3 | 3 | 5.0 | 17.0 | 1,229 | 2.8k |

#### Fix a seeded bug

| Model | Arm | Runs | Solved | Turns, mean (range) | Seconds, mean | Output tokens, mean | Context growth, mean |
|---|---|---|---|---|---|---|---|
| opus | A own tools | 2 | 2 | 9.5 (9–10) | 19.9 | 1,693 | 8.8k |
| opus | D always loaded | 2 | 2 | 9.0 (8–10) | 18.1 | 1,217 | 4.0k |
| sonnet | A own tools | 2 | 2 | 8.5 (7–10) | 13.8 | 1,402 | 6.2k |
| sonnet | B on demand | 2 | 2 | 9.0 | 15.2 | 1,434 | 6.5k |
| sonnet | C on demand + hook | 2 | 2 | 9.5 (9–10) | 15.7 | 1,470 | 6.6k |
| sonnet | D always loaded | 2 | 2 | 8.5 (8–9) | 13.1 | 1,155 | 3.9k |
| sonnet | E always loaded + sentence | 2 | 2 | 8.0 | 12.8 | 1,067 | 3.4k |
| sonnet | F always loaded, 13 core tools | 2 | 2 | 8.0 | 12.2 | 952 | 3.4k |
| haiku | A own tools | 3 | 3 | 11.0 (10–12) | 19.3 | 3,102 | 11.8k |
| haiku | B on demand | 3 | 3 | 10.7 (8–13) | 18.8 | 2,951 | 11.1k |
| haiku | D always loaded | 3 | 3 | 11.3 (9–13) | 18.1 | 2,703 | 10.6k |


### Second task set: gate

#### Change a signature

| Model | Arm | Runs | Solved | Turns, mean (range) | Seconds, mean | Output tokens, mean | Context growth, mean | Tests pass | New ty findings |
|---|---|---|---|---|---|---|---|---|---|
| opus | A own tools | 2 | 2 | 13.5 (12–15) | 37.0 | 3,106 | 8.1k | 2 of 2 | 0 |
| opus | D always loaded | 2 | 2 | 7.5 (7–8) | 25.4 | 1,638 | 6.9k | 2 of 2 | 0 |
| sonnet | A own tools | 4 | 4 | 16.8 (14–19) | 36.0 | 3,800 | 8.2k | 4 of 4 | 0 |
| sonnet | D always loaded | 4 | 4 | 8.5 (7–10) | 21.0 | 1,566 | 4.6k | 4 of 4 | 2 |
| haiku | A own tools | 3 | 3 | 12.0 (11–13) | 22.2 | 3,186 | 8.6k | 3 of 3 | 0 |
| haiku | D always loaded | 3 | 3 | 12.7 (12–13) | 28.1 | 3,342 | 9.3k | 3 of 3 | 0 |

#### Add a required field

| Model | Arm | Runs | Solved | Turns, mean (range) | Seconds, mean | Output tokens, mean | Context growth, mean | Tests pass | New ty findings |
|---|---|---|---|---|---|---|---|---|---|
| opus | A own tools | 2 | 2 | 10.5 (10–11) | 32.3 | 2,732 | 10.5k | 2 of 2 | 0 |
| opus | D always loaded | 2 | 2 | 7.5 (6–9) | 26.3 | 1,088 | 3.0k | 2 of 2 | 0 |
| sonnet | A own tools | 4 | 4 | 10.2 (9–12) | 26.5 | 2,558 | 4.5k | 4 of 4 | 0 |
| sonnet | D always loaded | 4 | 4 | 7.2 (5–9) | 23.7 | 1,480 | 4.2k | 4 of 4 | 0 |
| haiku | A own tools | 3 | 3 | 8.3 (6–11) | 23.8 | 2,961 | 11.0k | 3 of 3 | 0 |
| haiku | D always loaded | 3 | 3 | 7.0 (6–8) | 21.4 | 2,622 | 5.8k | 3 of 3 | 0 |

#### Rename a shared member

| Model | Arm | Runs | Solved | Turns, mean (range) | Seconds, mean | Output tokens, mean | Context growth, mean | Tests pass | New ty findings |
|---|---|---|---|---|---|---|---|---|---|
| opus | A own tools | 2 | 2 | 11.0 (10–12) | 29.7 | 2,104 | 8.4k | 2 of 2 | 0 |
| opus | D always loaded | 2 | 2 | 6.0 (4–8) | 20.9 | 890 | 5.4k | 2 of 2 | 0 |
| sonnet | A own tools | 4 | 4 | 10.5 (7–12) | 23.9 | 1,868 | 6.4k | 4 of 4 | 0 |
| sonnet | D always loaded | 4 | 4 | 5.8 (4–7) | 16.3 | 830 | 3.2k | 4 of 4 | 0 |
| haiku | A own tools | 3 | 3 | 10.0 (9–12) | 22.8 | 2,892 | 9.5k | 3 of 3 | 0 |
| haiku | D always loaded | 3 | 3 | 10.3 (9–11) | 22.9 | 2,997 | 8.0k | 3 of 3 | 0 |

## What the runs show

- **Symbol tasks, fewer turns.** With the server loaded from the start (D), finding callers took 2 to 3 turns instead of 5 to 6 and the rename 4 to 5 turns instead of 12 to 17.7, with all three models. During the rename the context grew by one seventh to one quarter as much as without the server (1.1k against 7.3k tokens with Opus, 1.0k against 4.8k with Sonnet, 2.8k against 11.3k with Haiku).
- **Bug fix, no difference.** The mean turns differ by 0.5 at most in either direction.
- **Second task set.** Averaged over the three tasks, Opus needed 7.0 turns with the server instead of 11.7 (24.2 seconds instead of 33.0), Sonnet 7.2 instead of 12.5 (20.3 instead of 28.8 seconds). Haiku needed 10.0 turns with the server and 10.1 without; per task (own tools, then server): signature 12.0 and 12.7, field 8.3 and 7.0, shadow 10.0 and 10.3.
- **The tools were used.** In the 60 runs of the arms D, E and F the models called the server 1 to 10 times per run and made no native edit of a Python file. With the tools loaded on demand (B, C), none of the 7 runs for the callers used the server; they used text search and needed as many turns as with the own tools. The renames in these arms used the server one to three times.
- **Hook and sentence.** The hook (C) and the sentence (E) did not change the turns compared with B and D. One of the two C runs for the callers named a wrong function (text search found `_candidates` as a caller, and missed one).
- **Core tools only (F).** First-turn context was 44.7k tokens against 49.6k for D, 41.5k for B and 40.4k for A (Sonnet, callers). The turns were the same as in D. The variant was dropped by decision.

## What happened at the write gate

The counts come from the answers of the tools in the runs with the server of the second task set. The first task set had no refusal of any kind.

| Model | Runs with the server | Refused by the gate | Refused by the text match of the edit tools | New ty findings |
|---|---|---|---|---|
| Sonnet | 12 | 3 (structure 2, syntax 1) | 3 | 2 (one run) |
| Haiku | 9 | 0 | 2 | 0 |
| Opus | 6 | 0 | 0 | 0 |

- **Structure check, two false refusals (a bug, fixed).** In two Sonnet runs of the `field` task, `edit_file` was refused with "The change would also alter code outside of what was meant: changed HostKeyEntry", although the edit added a field after the last field of that class. The cause was in the tool: a text that ends with a line break counted the following line as part of the edit, and that line lay outside the class. The agent then used another way. The cause is fixed and has a test; the runs of this page are from before the fix.
- **Syntax check, one correct refusal.** In one Sonnet run a regular-expression replacement would have produced code that is not valid Python; the answer named the line, nothing was written, and the agent corrected the edit.
- **New ty finding not reported.** In one Sonnet run of the `signature` task the result had two new `not-callable` findings in `sshmitm/server/__init__.py` ("Object of type `DeploymentVariant` is not callable"). The server gave no advice, because its advice covered only seven ty rules and `not-callable` was not one of them. The tests of that run passed, because no test runs that line. The cause was a regular expression with an empty group (`detect_deployment()` as a pattern), which left the old parentheses behind (`detect_deployment(os.environ)()`); an empty group in a pattern is now refused, and `not-callable` is the eighth rule of the advice ([why](why-ruff-and-ty.md)).
- **Text match of the edit tools.** Edits that name a text were refused when the text occurred twice or not at all (3 times in Sonnet, 2 times in Haiku). This is not the gate; the answers named the problem, and in one case the similar lines.
- **Without effect on the result.** All runs of both task sets were solved and their tests passed, with or without the gate. The data does not show that the gate improved a result.

## After the fixes

The analysis of the first series (time stamps of the messages and the log of the server) showed that the server is not what costs time: a call took 0.19 s on average against 0.02 s for the own tools of the client (0.6 s per run in total, of which 0.3 s is the one-time build of the index in the first call), and the model needed the same time per turn with and without the server (Sonnet 1.32 and 1.35 s, Haiku 1.23 and 1.12 s, Opus 1.70 and 1.68 s). What stood out in the first series were the refusals of the tools: two false refusals of a correct edit (the structure check) and, most often, a text that occurs twice, which the agents then tried with a regular expression.

Two things were changed: the line of an edited text is the line of its last character, and `allow_multiple` also replaces every occurrence of a literal text. Then arm D was run again for the second task set with Sonnet and Haiku (3 runs per cell, run numbers f1 to f3, wheel rebuilt before). All 18 runs were solved, their tests passed, and no run had a new ty finding.

| Model | Task | Server | Runs | Solved | Turns | Seconds | Output tokens | Tool errors per run |
|---|---|---|---|---|---|---|---|---|
| sonnet | signature | first series | 4 | 4 | 8.5 | 21.0 | 1,566 | 0.00 |
| sonnet | signature | after the fixes | 3 | 3 | 8.0 | 21.7 | 1,545 | 0.00 |
| sonnet | field | first series | 4 | 4 | 7.2 | 23.7 | 1,480 | 1.50 |
| sonnet | field | after the fixes | 3 | 3 | 6.0 | 16.8 | 780 | 0.00 |
| sonnet | shadow | first series | 4 | 4 | 5.8 | 16.3 | 830 | 0.00 |
| sonnet | shadow | after the fixes | 3 | 3 | 7.0 | 17.5 | 965 | 0.00 |
| haiku | signature | first series | 3 | 3 | 12.7 | 28.1 | 3,342 | 1.00 |
| haiku | signature | after the fixes | 3 | 3 | 8.0 | 22.7 | 2,558 | 0.00 |
| haiku | field | first series | 3 | 3 | 7.0 | 21.4 | 2,622 | 0.33 |
| haiku | field | after the fixes | 3 | 3 | 7.3 | 19.6 | 1,909 | 0.67 |
| haiku | shadow | first series | 3 | 3 | 10.3 | 22.9 | 2,997 | 0.33 |
| haiku | shadow | after the fixes | 3 | 3 | 8.3 | 20.5 | 2,097 | 0.00 |

Read it with care: three runs per cell, and the first series had four (Sonnet) or three (Haiku) runs. The clear differences are the tool errors of Sonnet at the `field` task (1.50 to 0.00 per run) and Haiku at the `signature` task (12.7 to 8.0 turns, 28.1 to 22.7 seconds). The `shadow` task of Sonnet got one turn longer (5.8 to 7.0), which is within the spread. Not all errors of a run come from the server: a call of the own `Bash` tool that the client did not allow also counts.

## Run it yourself

`fachwerk-mcp measure` runs tasks of your own with Claude Code the way this series was run, on your project. It starts real agent sessions, so it names the number of runs and the limit of one run and asks before it starts (`--yes` starts without asking, `--dry-run` only says what would be run).

```sh
fachwerk-mcp measure tasks.toml --project . --model sonnet --arms own,always --runs 3
```

The tasks file is TOML. Each `[[task]]` has a `name` (letters, digits, `-`, `_`), the `prompt`, and a `check`: a command that is run in the working copy after the agent has finished, and decides whether the task is solved (exit status 0). The text of the agent's last answer is in a file that the variable `FACHWERK_MEASURE_ANSWER` names, for tasks whose result is an answer and not a change. An optional `setup` command prepares the working copy before the agent starts (for example to seed a bug). `allow` lists the tools the agent may use besides its own file tools, for example the command that runs the tests.

```toml
allow = ["Bash(pytest:*)"]

[[task]]
name = "callers"
prompt = "Which functions call `parse_args`? Answer with their names, one per line."
check = "python check_callers.py"   # reads the file named by $FACHWERK_MEASURE_ANSWER

[[task]]
name = "fix-the-bug"
prompt = "The tests in tests/test_parser.py fail. Fix the code, not the tests."
setup = "git apply seeded-bug.patch"
check = "pytest -q tests/test_parser.py"
```

- **Arms** (`--arms`, comma separated): `own` (only the own tools of the client), `on-demand` (the server, its tools loaded when the model searches for them) and `always` (the server with `alwaysLoad`). The default is `own,always`.
- **Working copies.** The project is copied for every run (a virtual environment is linked, caches are left out), so your project is never changed and every run starts from the same state. The server of an arm gets its own state, configuration and cache folders per run.
- **Checks before the runs.** A task without a check, or whose check already passes before the agent did anything, gets a warning: it measures nothing.
- **Results** go to the folder of `--out` (default `fachwerk-measure-<date>`): `runs.csv` with one row per run (turns, seconds, output tokens, the context at the first turn and its growth, server calls, own edits of Python files, tool errors, input and cache tokens, what the first request read from the cache and wrote to it, the cost in US dollars; the cost is an estimate at API prices, a subscription does not pay it), `summary.md` with one table per task and arm, `environment.json` with the versions, and the raw stream of every run in `raw/` (it has the version of Claude Code in its first event). Everything else of a run is in `runs/<task>-<arm>-<run>/`: the command, stderr, the change of the agent as a diff, the final working copy as `project.tar.gz` (without the virtual environment), the output of the check, and for the arms with the server its configuration and its state folders with the call log. A run that is in `runs.csv` is not repeated, so an interrupted measurement continues where it stopped. The runs alternate between tasks and arms, so an interrupted measurement is still balanced.
- **Prompt cache.** The first request of a run pays for its prompt unless an earlier request left it in the cache, so a run that starts with a cold cache costs more whatever its tools do. `--warmup` makes one run per arm first that is not counted (its files are in `raw/` and `runs/` with the run number 0), and `runs.csv` has the cache read and written by the first request of every run.
- **Limits of one run** are `--max-budget` (the limit Claude Code is told, in US dollars; default 2) and `--timeout` (seconds; default 1200). A run that fails or times out counts as not solved.

The exit status is 0 when every run was solved, 1 when one was not, and 2 when the input or the setup is wrong (an unknown arm, a tasks file that cannot be read, no `claude` on the PATH).

## Limits

- One project, six tasks that the author chose, two to four runs per cell, three models, one client. Differences of a fraction of a turn are within the spread.
- The server was rebuilt during the day (see Setup); two ty versions were involved.
- The checks are those above. They do not judge the quality of the code beyond them.
- Opus ran without arm B.
- The series was run with a script in a temporary folder, not with `fachwerk-mcp measure`: that script reset the project with git instead of copying it, and had two more arms (C, hook; E, sentence) that the command does not offer. The command is built from the same method, but its numbers have not been compared with the series.
- The data of this page was read again afterwards and led to the fix above; other findings may remain.
