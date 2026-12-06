# Why ruff and ty

The server checks every write with two tools: ruff and ty. This page says why it does not use mypy, pylint, bandit, flake8, pyflakes, black, isort, Pyright, Pyrefly or Zuban.

State of the measurements: December 2026. Versions: ruff 0.17.6, ty 1.0.0 (setup study) and ty 1.1.0 (language server study), Pyright 1.1.414, BasedPyright 1.40.2, Pyrefly 1.5.2, Zuban 0.11.1. The measurements are by the author and available on request. Each one is one run on one machine. The projects are four Python projects of the author (about 137 000 lines). Results for other projects can differ.

## 1. What a check per change has to do

The check runs on every write by an agent. That sets six requirements.

1. It finishes in a fraction of a second.
2. It gives no false alarm that blocks a write.
3. It does not depend on the configuration of the project.
4. It reports only findings the old text did not have.
5. It does not block a state on the way to a finished change.
6. It judges a single file or one atomic set of files.

Most linters are made for a different job. They run once on a whole project, in CI or in an editor, and a human reads the result. A pre-existing finding, a style rule or a rule that fires on a half finished edit is acceptable there. For a gate that blocks writes it is not.

The gate has two classes of result. A **blocking** finding refuses the write and nothing is written. An **advice** finding is shown and the write goes through. Only rules without a false alarm in the measurements below block.

## 2. ruff

### Why ruff

- Run time: median 4 ms per file, p95 5 ms, largest file (131 KiB) 8 ms. The times include the process start.
- `--isolated` reads no project configuration. Checked with a `per-file-ignores` setting: it acts without `--isolated` and has no effect with it.
- ruff reports syntax errors in every run.
- One program covers the pyflakes rules, the pylint rule PLE0101 and the flake8-bandit rules (section 2.3).

### 2.1 How the rules were chosen

Method. Four projects, 562 files, 136 605 lines. The author generated changes with known truth and ran ruff on the old and the new text. A finding counts as new when it occurs more often in the new text.

- 1583 mutants: a defect is built into a file. Groups: syntax errors, undefined names, errors the compiler reports (`return` outside a function, duplicate argument), latent defects, and a control group ruff cannot see.
- 867 harmless changes: whitespace, comments, docstrings, a reordering of functions, a renamed local variable, `ruff format` and others.
- 560 intermediate states: an edit that is correct only after the next edit. Examples: a call before its definition exists, a half done rename, a function deleted while callers remain.

Result for the blocking set (syntax errors, `F524`, `F601`, `F631`, `F632`, `F701`, `F706`, `F901`, `PLE0101`):

| Measure | Value |
|---|---|
| Harmless changes rejected | 0 of 867 |
| Intermediate states rejected | 0 of 560 |
| Findings on the 562 unchanged files | 0 |
| Mutants blocked | 755 of 1583 (47.7 %) |
| Mutants blocked or reported as advice | 1296 of 1583 (81.9 %) |
| Syntax and compile mutants blocked | 480 of 480 |
| Latent defects of the pyflakes group blocked | 214 of 214 |
| `PLE0101` (return in `__init__`) | 61 of 61 |

0 of 867 means an upper bound of 0.4 % (95 % Wilson interval). 0 of 560 means 0.7 %. A second run with another random seed differed by at most 0.2 percentage points.

### 2.2 Rules that are advice, not blocking

- `F821` (undefined name) finds 460 of 470 mutants with an undefined name (97.9 %) and rejects 0 of 867 harmless changes. It also rejects every intermediate state in which a name is defined in the next step: 320 of 320 in four state types. For ruff the text after "call inserted, definition follows" and the text after "typo in a name" look the same. Therefore `F821`, `F822`, `F823`, `F401`, `F841` and `F811` are advice. `B006`, `B015` and `E722` are advice because they flag a convention, and the four projects had no old findings to test the false alarm rate.
- With `F821` and `F822` blocking at the end of a step the detection would be 98.9 % of the core classes (940 of 950). That needs one check per step, not per write, so it is not used.
- A rule set that includes all of `E7`, `B`, `PLE` and `RUF0` rejected 80 of 867 harmless changes (9.2 %). All 80 are `E702`, raised when two lines are joined with a semicolon. Style rules depend on formatting, so none of them blocks.
- `ruff format` applied to a file produced 0 new findings in 80 of 80 cases.

What ruff does not see: a wrong attribute on `self` (65 of 65 not found) and a wrong number of arguments (80 of 80 not found). ty covers these (section 3).

Limits of the measurement. The mutants and the intermediate states are chosen by the author. Rejection rates for intermediate states are rates for that selection, not for real work. Files with many old findings, framework names such as the gettext `_`, notebooks and Python 2 code were not tested. ruff is not pinned to one version (`ruff>=0.17,<0.18`). A new version can add rules or change messages. The server records the version per project and warns when it changes (see [How the gate checks](gate.md)).

### 2.3 Security rules and bandit

The gate uses the `S` rules of ruff (a port of flake8-bandit) in files that are not tests. 26 rules block and 12 are advice. The list is in [Security checks of a write](security-checks.md).

Not compared: the `S` rules of ruff with bandit (rules covered, findings, run time). This page makes no claim about how bandit compares.

## 3. ty

ty checks what ruff cannot: attributes, arguments and imports. In the gate it gives advice and never blocks. The project sets it up (see [ty setup](ty-setup.md)).

### 3.1 Results with ty 1.0.0 on three projects

Six rules on: `missing-attribute`, `missing-union-attribute`, `missing-argument`, `too-many-positional-arguments`, `import-not-found`, `missing-module-member`. All other rules off.

| Project | Findings on unchanged code | Real | False alarm | Mutants found | Run time, whole project |
|---|---|---|---|---|---|
| ssh-mitm | 83 | 0 | 83 | 55 of 55 | 0.149 s |
| webdav-rfc4918 | 30 | 0 | 30 | 60 of 60 | 0.154 s |
| appimage | 1 | 0 | 1 | 47 of 47 | 0.067 s |

- 162 of 162 mutants found. The seven kinds: wrong attribute on a typed parameter, wrong module attribute, wrong `self` attribute, one argument too many, one argument missing, import of a missing symbol, import of a missing module.
- The mutants cover constructs with a known type. Untyped objects (`Any`, fixtures, `pickle.loads`) are not covered.
- A single file of 3312 lines: 0.132 s. A file of 1131 lines: 0.057 s.
- All 114 findings on unchanged code are false alarms. 113 of them sit on a line with a mypy style `# type: ignore[code]`. ty honours only a bare `# type: ignore`. The remaining one is an access on a value of type `Any | AbstractFileSystem`.
- Two ways to reach 0 findings were measured: `ty check --add-ignore` (adds `# ty: ignore[rule]`, changes code) and `[[tool.ty.overrides]]` per file (changes only the configuration, the rule is off in these files). The gate compares with the text before, so old findings do not block or appear as advice.
- A wrong interpreter gave 169 findings instead of 0 on ssh-mitm. The server therefore checks the setup before it works.
- Rule names change between ty versions. The gate selects rules by the names of the installed version.

Through the gate, one write of a 740 line module takes 0.22 s without ty, 0.32 s on the first call (ty starts) and 0.27 s after that.

### 3.2 ty against other type checkers as language server

Method. The same client ran each server over stdio. Projects: webdav-rfc4918 (107 files) and ssh-mitm (159 files). The 115 mutants are the ty mutants of 3.1 for these two projects (55 and 60). A mutant counts as found when a new finding of the four kinds appears after the file changes. "False alarm" is judged against the mypy run the projects already use: no mypy finding and no ignore comment on the line.

Start and memory (median of 5 starts, 100 open files):

| Server | First diagnostic | Memory, 100 files | Disk, venv | Needs Node |
|---|---|---|---|---|
| ty 1.1.0 | 50 to 90 ms | 184 to 214 MB | 52 MB | no |
| Zuban 0.11.1 | 61 to 150 ms | 61 to 115 MB | 148 MB | no |
| Pyrefly 1.5.2 | 160 to 200 ms | 286 to 361 MB | 51 MB | no |
| BasedPyright 1.40.2 | 0.93 to 1.4 s | 406 to 625 MB | 288 MB | included |
| Pyright 1.1.414 | 0.87 to 1.4 s | 445 to 642 MB | 48 MB | yes, from the system |

No server gives memory back after a file is closed.

Mutants found, of 115 (minimal configuration):

| Server | Found | Note |
|---|---|---|
| ty | 115 | same in three runs |
| Pyrefly | 114 | one missed |
| BasedPyright | 102 | 96 in a run with five servers in parallel |
| Pyright | 101 | 95 in the parallel run |
| Zuban | 99 | the server stopped 10 times on ssh-mitm; 29 panics in the log, all at one place; the cause is not clear |

The Pyright and BasedPyright results may come from the way the first diagnostic is taken: in one sample a missed mutant was found after one second of waiting. This was not checked in a full run.

False alarms on unchanged code against the mypy result of the project (minimal configuration):

| Server | webdav | ssh-mitm |
|---|---|---|
| ty | 30 (21 with an ignore comment) | 86 (83 with an ignore comment, 3 real) |
| Pyright | 24 | 185 (3 real) |
| BasedPyright | 24 | 185 (3 real) |
| Pyrefly | 76 (75 vanish with a `search-path` setting) | 7 (all real) |
| Zuban | 0 | 7 (all real) |

Ignore comments with a mypy code:

| Server | `# type: ignore[attr-defined]` |
|---|---|
| ty | reported, only a bare ignore works |
| Pyright | suppressed, any code works |
| BasedPyright (default) | reported, switched off by default |
| Pyrefly | suppressed, any code works |
| Zuban | suppressed, a wrong code is reported like in mypy |

Other results from the same runs:

- Pyrefly answered `references` with a subset in the first 0.2 to 0.5 s after opening a file. The answer carries no marker. On netbox (a Django project) it needed 1.4 to 1.8 s for the full answer, ty 0.23 s. Pyrefly used 723 MB with 100 open files there, ty 240 MB.
- Pyrefly with django-stubs found 3 of 3 instance attribute typos on 23 test cases, ty with django-stubs 2 of 3. Both found 0 of 10 ORM paths. On netbox it gave no measurable gain in false alarms.
- Pyright wrote 182 findings on ssh-mitm that mypy does not report. 171 of them are "is not a known attribute of module" findings.
- Only Zuban watches files itself. The other four need `didChangeWatchedFiles` from the client.

What this page does not claim: that ty is better than all others in every respect. In the runs above Zuban and Pyrefly had fewer false alarms than ty on ssh-mitm and Zuban uses less memory. The choice rests on these points: 115 of 115 mutants in all runs, the shortest start, a middle memory use and no Node. ty differs most from the others in the handling of mypy style ignore comments (section 3.1).

Not measured: Windows and macOS, projects above 22 000 lines in the server run, runs over several hours, the effect of the order of opened files on Zuban.

### 3.3 The eighth rule: `not-callable`

The seven rules of 3.1 were measured with mutants. `not-callable` (a call of a value that is not callable, such as `f(x)()` where `f` returns a string) was added later, on three kinds of evidence.

- **A real case.** In one run of an agent (Sonnet, a signature change over several files, see [Measurements](measurements.md)) a regular expression with an empty group left the old parentheses behind, and the written code called an enum member: `detect_deployment(os.environ)()`. The tests passed, because no test runs that line. ty reported it as `not-callable`; the server did not pass it on. It is the one real defect that the final check of ty found in the 72 runs of the second task set.
- **Mutants.** A call of a function that is annotated to return `str`, `int`, `bool`, `float`, `bytes`, `list`, `dict`, `tuple`, `set` or `None` got a second pair of parentheses (`x = f(a)` became `x = f(a)()`), for module functions of the same file and for `self.method()` calls. Randomly chosen, with ty 1.0.0 and the rule forced on: ssh-mitm 60 of 60 found, webdav-rfc4918 60 of 60, appimage 59 of 59, mathegenie 59 of 59; 238 of 238 in all. A finding counts when a new finding of the rule appears at the changed line. Like the mutants of 3.1, they cover constructs with a known type, and the author chose them.
- **Findings on unchanged code.** On 22 projects ty reports 79 findings of the rule in 6 of them (none in the other 16). 51 say `None` is not callable (an attribute that starts as `None` and is set before the call), 8 say `object` (a result of `hasattr`), 8 say `int` (values of a dictionary of classes and numbers); the sampled lines are code that works. One sits on a line with a mypy style `# type: ignore[operator]`, which ty does not honour. So the rule has false alarms on old code, like the rules of 3.1; the gate compares with the text before and reports only new findings (a test shows that an old finding does not come back when lines move).
- **Findings on new code.** The final state of the 72 runs of the second task set (three models, with and without the server) was checked with all rules of ty: the only new finding was the real case above, no false alarm of any rule.

What this does not show: how often an agent writes new code that has a false alarm of this rule. The rule is optional like `unknown-argument`: it is advice, never blocks, and a project may switch it off.

## 4. mypy and pylint

Not compared: mypy and pylint (run time per change, findings on unchanged code, mutants found, rejection of harmless changes and intermediate states). This page makes no claim about these two tools.

What is known from the other runs: the projects of the author use mypy as their own check, and the false alarms in section 3.2 were judged against it. The one pylint rule in the blocking set, `PLE0101`, comes from ruff.

## 5. Why the server does not format

The server runs no formatter (black, isort, `ruff format`) and no automatic fix. The text that is written is the text the agent submitted.

- Formatting is a decision of the user. The projects use different formatters and different settings, and the formatters disagree: in `pip`, which is formatted with black, `ruff format` would change 23 % of the files.
- In a file that is not in the format of the formatter, a formatter changes lines outside the intended change. That conflicts with the structure check, which refuses a change outside the intended definition. It also makes the diff larger and the review harder.
- The agent can run the formatter of the project itself after a change, with the tools of the client. The user can do it before a commit.
- Style rules are not part of the blocking set. The semicolon rule `E702` rejected 80 of 80 joined lines (section 2.2).

### 5.1 Measurement

1290 harmless changes (generated, not written by an agent) in 7 projects, with the formatter settings of each project. The run was stopped before the intermediate states. black and `ruff format` never failed on a file, a second run never changed anything, and the syntax tree was equal after formatting once the whitespace of docstrings was normalised.

| | File already in the format | File not in the format |
| --- | --- | --- |
| black, changes | 1181 | 109 |
| black changes the text | 304 (25.7 %) | 101 (92.7 %) |
| black changes lines outside the change | 1 (0.1 %) | 94 (86.2 %), median 9, at most 347 lines |
| `ruff format` (0.17.6), changes | 1040 | 250 |
| `ruff format` changes the text | 275 (26.4 %) | 241 (96.4 %) |
| `ruff format` changes lines outside the change | 1 (0.1 %) | 231 (92.4 %), median 3, at most 342 lines |

Share of the files that were already in the format of black: 83 to 100 % in six of the seven projects, 50 % in one. For `ruff format`: 62 to 91 %.

What the numbers say: in a file that is already formatted, a formatter touches almost only the changed lines. In a file that is not, nearly every change leads to changes elsewhere. The server cannot know which formatter a project uses, and a wrong one changes up to 23 % of the files of a clean project. For this reason the choice stays with the user.

## 6. What is not covered

The list comes from [How the gate checks](gate.md) and [Security checks of a write](security-checks.md).

- Format, import order, style and design rules.
- Type checks beyond the eight ty rules.
- The files that use a changed name.
- Data flow. A `shell=True` command built three calls earlier from input is judged by what ruff sees on the call line.
- Not reported by the security rules (measured with ruff 0.17): `yaml.unsafe_load`, `requests.Session(verify=False)`, secrets in a dict or tuple, `random.getrandbits`, `lxml` parsers, `cPickle.loads`, `assert` as access control, `hashlib.md5` and `hashlib.sha1` beyond advice.
- A security rule does not apply to a line where a name is undefined. `yaml.load(fh)` without `import yaml` gave `F821` and no `S506`.
- Security rules are not applied to test files.
- Wrong attributes on `self` in a class with a Django base are not reported with the recommended ty setup for Django.
- ty reports only eight rules, as advice. It never blocks.
- `# noqa: S...` and `# nosec` accept a finding. A model can add one, so read them in the diff.
- ruff is not pinned to one version. A new version can bring other rules.
- The rules are a filter for known patterns. They are not a proof of security.
