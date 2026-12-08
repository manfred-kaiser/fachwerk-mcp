# ty setup

This page holds the details of the ty setup. The README has the short version.

Contents:

- [Requirements](#requirements)
- [Install ty](#install-ty)
- [Configure ty](#configure-ty)
- [Environment](#environment)
- [Target version and project layout](#target-version-and-project-layout)
- [Check](#check)
- [Django](#django)
- [Ignore comments and mypy](#ignore-comments-and-mypy)
- [What the agent gets](#what-the-agent-gets)
- [Troubleshooting](#troubleshooting)

## Set up ty

ty is a required part of the server. It checks the attributes, arguments and imports of every change, and the gate passes its findings on as advice. ty never blocks a write.

**Nothing has to be set up.** ty is installed with the server (like ruff), and it needs no configuration: its defaults report everything the server uses. The server starts ty with the virtual environment of the project interpreter, so ty knows the packages the project installed, wherever the ty program itself lives. What the project brings is respected: a ty in the project environment is preferred over the one of the server (the version the project pins is the one that runs), and a `ty.toml` or `[tool.ty]` table is read as it is.

The server refuses its tools (every tool except `fachwerk` with the topics `info`, `status`, `setup`, `settings` and `proposals`, and `config`) only when something is really wrong: no ty program can be found, no environment of the project is known, a rule the gate needs is switched off, or ty rejects the configuration. The first refusal of a session holds the full instructions. Every later refusal is a note of about 200 characters, until the state of the project changes. Your agent can fix the cause with you (manual topic `setup`, tool `fachwerk` with `topic=status`). The full message is built from what the server finds in the project, see [What the agent gets](#what-the-agent-gets).

**Django.** Without django-stubs ty cannot see models, managers or fields and would report them as missing attributes. When the project has no ty configuration, Django is installed in its environment and django-stubs is not, the server gives ty a small configuration from its own state folder (`ty-django-<hash>.toml`, `replace-imports-with-any` for `django`). Nothing is written into the project. Install django-stubs to have the models checked, or write your own ty configuration, which then wins.

### Requirements

- The Python environment of the project, with all dependencies installed: runtime, development, test and documentation packages. This is the one thing the server cannot bring: ty reports an imported package that is not installed there.
- A `ty` program: the one in the scripts folder of that environment, else the one installed with the server, else the one on `PATH`.
- A ty configuration is optional: `[tool.ty...]` in `pyproject.toml`, or a `ty.toml`, when you want one (for example `extra-paths`, Django).

### Install ty

Only needed when the project wants to pin its own version of ty: the server installs a ty of its own, but a ty in the project environment wins. Pin the version (`ty==<version>`). Rule names change between ty versions (`unresolved-attribute` became `missing-attribute` and `unresolved-import` became `import-not-found` between ty 0.0.80 and 0.0.100, `missing-module-member` exists in ty 1.0.0 but not in 0.0.100), and a new version should enter the project when you decide. `pip index versions ty` lists the published versions. `ty --version` shows the installed one. Replace `<version>` below.

<details>
<summary>uv, pip, poetry, PDM</summary>

```sh
uv add --dev ty==<version>                      # uv project without a group or extra for tools
uv add --group <group> ty==<version>            # uv project with a dependency group (for example lint)
uv add --optional <extra> ty==<version>         # uv project that keeps its tools in an extra
uv pip install ty==<version>                    # uv, into the active environment
.venv/bin/python -m pip install ty==<version>   # pip in the project venv
poetry add --group dev ty==<version>            # poetry
pdm add -dG dev ty==<version>                   # PDM
```

</details>

<details>
<summary>requirements-dev.txt, dependency groups (PEP 735), setup.py extras, hatch</summary>

`requirements-dev.txt` (or the file your tests are installed from): add the line `ty==<version>`, then install it into the project environment.

Dependency groups in `pyproject.toml`, then `pip install --group dev` in the project root or `uv sync`. `--group` needs pip 25.1 or newer (pip 25.0.1 stops with `no such option: --group`):

```toml
[dependency-groups]
dev = ["ty==<version>"]
```

`setup.py` with extras, then `.venv/bin/python -m pip install ".[dev]"` (a regular install, not `-e`):

```python
from setuptools import setup

setup(
    extras_require={"dev": ["ty==<version>"]},
)
```

hatch: add `"ty==<version>"` to `dependencies` of the hatch environment the project uses (`[tool.hatch.envs.<name>]`, the environment `default` is `[tool.hatch.envs.default]`), then run `hatch env create`. `hatch env find` prints the folder of that environment. The server does not look for hatch environments, see [Environment](#environment).

</details>

### Configure ty

Use `pyproject.toml` or `ty.toml`, not both. When both exist, ty uses `ty.toml` and ignores the `[tool.ty]` table. Eight rules matter. Four must not be set to `ignore`: the missing attribute (`missing-attribute`), the missing argument (`missing-argument`), too many positional arguments (`too-many-positional-arguments`) and an import that cannot be resolved (`import-not-found`). Four are optional and reported when on: `missing-union-attribute`, `missing-module-member`, `unknown-argument` and `not-callable`. The simplest configuration sets `all = "ignore"` and these rules to `error`. An `[[overrides]]` entry may switch rules off for test files only. For other files it counts as a switch-off.

<details>
<summary>pyproject.toml</summary>

```toml
[tool.ty.rules]
all = "ignore"
missing-attribute = "error"
missing-union-attribute = "error"
missing-module-member = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
unknown-argument = "error"
not-callable = "error"
```

</details>

<details>
<summary>ty.toml</summary>

```toml
[rules]
all = "ignore"
missing-attribute = "error"
missing-union-attribute = "error"
missing-module-member = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
unknown-argument = "error"
not-callable = "error"

[environment]
python = ".venv"             # only when ty does not find the environment itself
```

</details>

Never write `src.root`: ty 1.1.0 stops with `unknown field root` and `fachwerk` with `topic=status` shows that message. Package sources outside `src` go into `environment.extra-paths` (`[tool.ty.environment]` in `pyproject.toml`):

```toml
[environment]
extra-paths = ["lib"]        # relative to the project root
```

### Environment

ty needs the environment of the project. It looks in this order:

1. `python` in the `[environment]` table of the ty configuration. It beats everything below.
2. The interpreter the server found for the project. The server hands it to ty as `VIRTUAL_ENV` and as `activeEnvironment`, but only for a venv interpreter (a folder with `pyvenv.cfg` above `bin/`).
3. `.venv` in the project root.
4. Otherwise the `python3` on `PATH`, without a message.

Step 4 is the fallback. ty then misses the packages installed in the project and reports their imports as `import-not-found`. The server does not accept this state: without a project interpreter and without `environment.python` it refuses its tools (`environment: MISSING`).

The server looks for the interpreter in this order:

1. `python` in the settings of the project (what `config` writes after you confirm it).
2. The environment variable `FACHWERK_MCP_PYTHON`.
3. The activated virtual environment (`VIRTUAL_ENV`) of the process that started the server, unless it is the venv of the server itself.
4. `.venv`, `venv`, `env` or `.conda` in the project folder, then in the two folders above it.
5. The folders where poetry, pipenv, conda and pyenv keep their environments.
6. The `python3` of `PATH`, which counts as not found.

A venv elsewhere is not found, for example a hatch environment or a venv in another folder. Name it yourself with `fachwerk-mcp init --python <path>` (the program or the environment folder; `init` offers the hatch environments that exist), or your agent proposes it with `config` (the interpreter and a reason). The proposal waits until you confirm it, in a question of your client or on the command line with `fachwerk-mcp config approve <id>`. Without a keyboard the command stops and asks for `--yes`.

After the approval the ty program is searched in that environment too. `fachwerk` with `topic=status` can still print `WARNING environment: ty uses <path>, the project interpreter is <path>`. The warning compares ty on its own with the interpreter. The server hands the interpreter to ty, and ty finds the packages (tested with a venv outside the project). The warning disappears when you set `environment.python` in the ty configuration. Without `config`, `environment.python` alone is not enough: the ty program must then be on `PATH`.

Project roots are different. Only you release them: `--root` on the command line, or `roots` in `~/.config/fachwerk-mcp/config.toml`. `config` cannot add one.

### Target version and project layout

The server checks the syntax of a write against the version from `requires-python` in `pyproject.toml`, or from `python_requires` in `setup.py` or `setup.cfg`. Without any of them it is the Python of the server. ty reads `requires-python` from `pyproject.toml` too, also next to a `ty.toml`. Without it ty takes the Python version of the environment. Set `python-version` in the `[environment]` table of `ty.toml` to change that.

Without a `pyproject.toml`, put the configuration in a `ty.toml` in the project root. A `setup.py` needs `setuptools` in the project environment, else ty reports `import-not-found` for it. A fresh venv has none.

One root is one project with one interpreter. Monorepos with several independent packages are not supported.

### Check

`fachwerk` with `topic=status` reports each point: the program, the ty version, the configuration, the environment and the rules (`rule names: all 7 known`). With a ty that lacks a rule it says `rule names: 6 of 7 known, this ty has no rule for: ...` and prints the warning of ty. When ty is set up, it also runs `ty check` over the project (10 s at most). The result is one of these lines:

- `environment: incomplete (N unresolved imports in M modules, sorted below)`, followed by rows that sort the modules:
  - `unresolved, but modules of the project itself: ...` names modules that lie in a folder ty does not search (scripts in `tests/` or `tools/` import their sibling modules, because the folder of a script is on `sys.path` when it runs). The row proposes the folders for `extra-paths`.
  - `unresolved imports in sample or fixture folders: ...` names folders such as `tests/fixtures` or `examples`. Sample projects, test data and code of others are not code of the project: exclude them from ty (`exclude = [...]` in `[tool.ty.src]` of `pyproject.toml`, `[src]` of `ty.toml`) instead of installing their packages.
  - `unresolved and not part of the project, so packages that are not installed: ...` names up to 10 packages with the files that import them. Install them in the environment, or switch `import-not-found` off for the files that import them with an `[[overrides]]` entry when they are missing on purpose (an optional dependency).
- `environment: found, no unresolved imports`.
- The message of ty, word for word, when ty does not accept the configuration.

Each of the first two is followed by `ty check over the project: N findings of the configured rules in 10 s at most, M of them unresolved imports`. Findings that are not unresolved imports stay as they are: the gate reports only findings that a change brings new, and the row says so.

Do not run `ty check` by hand to compare: ty takes the environment from `VIRTUAL_ENV` when it is set, and a shell with another environment gives other findings. Pass the project interpreter (`ty check --python <interpreter>`) if you must.

The server needs no restart. A change of the ty configuration or of the venv restarts ty automatically.

### Django

For a Django project use the configuration with django-stubs. Install the stubs in the project environment in the series of the installed Django (`django-stubs~=<series>.0`, for example `django-stubs~=5.2.0` for Django 5.2). Without the stubs ty reports every `Model.objects` as `missing-attribute` (tested). Never use `replace-imports-with-any`: it turns every Django import into `Any`, and ty then reports nothing in the models, not even a typo in `self.name` (tested). Then use this `ty.toml` (in `pyproject.toml` with the `tool.ty` prefix: `[tool.ty.rules]`, `[[tool.ty.overrides]]` and `[tool.ty.overrides.rules]`):

```toml
[rules]
all = "ignore"
missing-attribute = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
missing-module-member = "error"
unknown-argument = "error"
not-callable = "error"
# missing-union-attribute stays off: it is noisy in Django code

[[overrides]]
include = ["**/tests/**", "**/test_*.py", "**/tests.py", "**/testing/**", "**/conftest.py"]
[overrides.rules]
missing-attribute = "ignore"
missing-argument = "ignore"
too-many-positional-arguments = "ignore"
unknown-argument = "ignore"
```

What this costs, tested with Django 5.2 and 6.1 and the stubs of the same series:

- Found: a typo in an instance attribute (`product.nam`), a missing method, a typo in a manager method (`Product.objects.nothing()`).
- False alarms on valid code: the reverse name of a relation (`category.products`) and the `_id` attribute of a foreign key (`product.category_id`) are reported as `missing-attribute`.
- Not found: a typo in a lookup (`filter(categry__name="x")`) and an unknown keyword argument of a model (`Product(nme="x")`).
- The gate reports only findings that a change brought new. Existing lines with a false alarm stay silent. New code with such an attribute is reported. Fix it by a `# ty: ignore[missing-attribute]` on that line.
- Attribute and argument checks in test files are off, and `missing-union-attribute` is off everywhere.

### Ignore comments and mypy

Fix the code first. If you keep a finding, write the comment that ty honors on the line it reports: `# ty: ignore[rule]`, `# type: ignore[ty:rule]` or a bare `# type: ignore`. ty does not honor `# type: ignore[mypy-code]` (ty#2928, intended). A bare `# type: ignore` counts only on the line of the finding, not on another line of a multi-line statement.

The answer of the gate says this next to each ty finding, in three cases:

- No ignore on the line: `Fix the code. Add an ignore only if it cannot be fixed: # ty: ignore[rule]`.
- The line has `# type: ignore[code]`: the answer proposes the same line with `# ty: ignore[rule]` added after it.
- A bare `# type: ignore` sits on another line of the statement: the answer names that line and asks for the comment on the line of the finding.

The first answer of a session adds one sentence on where the hints come from. If mypy also runs, put the mypy comment first and the ty comment after it:

```python
value = obj.name  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]
```

Tested with ty and mypy strict:

| Comment | ty | mypy strict |
|---|---|---|
| none | reported | reported |
| `# type: ignore` | suppressed | suppressed |
| `# type: ignore[attr-defined]` | reported | suppressed |
| `# type: ignore[wrong-code]` | reported | reported, plus `unused-ignore` |
| `# ty: ignore[missing-attribute]` | suppressed | reported |
| `# type: ignore[attr-defined]  # ty: ignore[missing-attribute]` | suppressed | suppressed |
| `# ty: ignore[missing-attribute]  # type: ignore[attr-defined]` | suppressed | reported |

mypy reads only comments that start with `type:`, so the mypy comment must come first.

### What the agent gets

The first refused call of a session gets one full message (7.8 to 10 kB, measured on five small projects, the Django project is the largest). Every later refused call gets a short note of 200 to 225 characters with the missing points and a pointer to `fachwerk` with `topic=status` and `fachwerk` (topic `setup`). When the state changes (ty installed, configuration written), the next refusal is a full message again. The manual topic `setup` returns the same text without the `Missing:` list, at any time.

The full message has these parts, in this order (three short sections follow them: package sources outside `src`, a project without `pyproject.toml`, and the call of `fachwerk` with `topic=status` at the end):

1. `Missing:` the list of what is missing.
2. `What the server found in this project`: interpreter, ty, configuration, target Python version, layout, dependency tool, Django.
3. `Commands`: install commands for the tools the project uses (plus django-stubs for Django).
4. `Configuration`: a proposal for `pyproject.toml` or `ty.toml`.
5. `Decisions that belong to the user`: each with a proposed answer.
6. `Requirements` (the general part).
7. `What the language model does`: the steps, with the user.

The decisions are five, in this order: the environment that holds ty, whether ty is a development dependency, whether the version is pinned, which file holds the configuration, and whether the development, test and documentation packages are installed. With Django a sixth asks for django-stubs. In a project without a `pyproject.toml` the proposed configuration is a `ty.toml` with `python-version`. For a project without a found interpreter the first decision proposes a new `.venv`.

### Troubleshooting

| Problem | Cause | Fix |
|---|---|---|
| All tools refuse | ty is not set up, or a required rule is `ignore` | Run `fachwerk` with `topic=status`, fix what it lists |
| Many `import-not-found` | ty uses the wrong environment, or packages are missing | Check the order under Environment, install the development packages |
| ty reports nothing on a file | An optional rule is `ignore`, or an `[[overrides]]` entry for test files covers the file | Set the rule to `error`, check `include` of the overrides |
| Rule not known | `fachwerk` with `topic=status` says `rule names: 6 of 7 known`, the ty version lacks a rule | Pin a version that has it (`ty explain rule <name>`) |
| `unknown field root` | `src.root` in the configuration (ty 1.1.0) | Remove it, use `extra-paths` |
| venv outside the searched places | The server does not find it | `config`, then `fachwerk-mcp config approve <id>` |
| `[tool.ty]` has no effect | `ty.toml` exists too, ty uses only `ty.toml` | Keep one |
| Test overrides do not count | An `[[overrides]]` entry covers more than test files | Limit `include` to test files |
| `ty timeout` | The check of a write got no answer in 5 s | The write went through. The next notes read `ty advice off (see `fachwerk` with the topic `info`)`. After a second timeout ty is replaced |
| `ty crashed` | The ty process ended | The server starts it again and repeats the request once |
| `ty switched off` | Two crashes within 60 s | Ends after 60 s by itself, or restart it with `fachwerk` with `topic=servers` and `restart` |
| `ty not available` | ty is not installed or did not start | `fachwerk` with `topic=status`; see `fachwerk` with `topic=info` |
| ty hangs | The process does not answer | After two requests without answer the server replaces it. `fachwerk` with `topic=servers` and `restart` does it at once |

A timeout is not a crash. Only when two requests in a row get no answer and a short probe fails too, ty is replaced, and that is not counted as a crash.
