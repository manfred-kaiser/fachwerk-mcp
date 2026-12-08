# Made for Python

The server is not a generic file tool with a Python label. The code tools work on Python's own
structure:

| | What it does for a Python project |
|---|---|
| **Symbols, not lines** | Finds and reads a function, class or method by name, lists the places that use it, and changes it by symbol (`code_replace_symbol`), using Python's syntax tree (`ast`) and the language server. No line numbers that go stale. |
| **Your interpreter** | Finds the project's Python: a setting of yours (`init --python <path>`), `FACHWERK_MCP_PYTHON`, a virtual environment in the project, poetry, pipenv, conda or pyenv, else `python3`. ty and the language server see the packages the project actually uses. |
| **The Python toolchain** | ruff checks every write, the ty of the project adds type advice and navigation. `code_read` with `pkg:module` reads the source of installed libraries. |
| **Your tests** | The server runs no tests. `code_read` (no target) and the answers of the write tools name the test files of a changed definition and the command to run them, for `pytest`, `unittest` or Django. |
| **`pyproject.toml`** | Reads the project's configuration (pytest, the write gate) instead of asking you again. |

Python is the language the server is built for. The language server layer is generic, so other
languages could follow later, but they are not part of the plan for now.
