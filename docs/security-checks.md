# Security checks of a write

The write gate applies the security rules of ruff (flake8-bandit, the `S` rules) to every file that is not a test. This page says which rules block, which only advise,
what a test file is, how to accept a finding and what the rules do not find. The lists are constants of `fachwerk_mcp.code.light`.

## What blocks

26 rules block a write when the new text has a finding the old text did not.

| Rules | Pattern |
|---|---|
| S102, S307 | `exec`, `eval` |
| S301, S302 | `pickle` (also `shelve`), `marshal` |
| S306 | `tempfile.mktemp` |
| S202 | `tarfile.extractall` without a filter |
| S313 to S319 | XML parsers of the standard library (`xml.etree`, `minidom`, `sax`, `expat`, `pulldom`) |
| S323 | unverified SSL context |
| S501 to S504 | `verify=False`, weak TLS versions, `ssl.wrap_socket` |
| S506 | `yaml.load` without a safe loader |
| S507 | paramiko `AutoAddPolicy` |
| S508, S509 | SNMP without authentication |
| S602, S604, S605 | `shell=True` or a shell command with a variable |
| S701 | Jinja2 `autoescape=False` |

A shell call with a literal command (ruff says `seems safe`) is only advice. The message of a blocking rule names the safe alternative and the way out.

## What only advises

12 rules are listed as advice and never block: S103 to S108 (permissive file mode, bind to all interfaces, hardcoded password, hardcoded temp path), S113 (`requests` without timeout),
S308 (`mark_safe`), S310 (`urlopen` with a variable scheme), S311 (`random` for security), S324 (`md5`, `sha1`), S608 (SQL built from strings).

## Test files

The security rules are not applied to test files: a file below a folder named `tests` or `test`, `test_*.py`, `*_test.py` and `conftest.py`. Tests pickle, parse XML and use fixed
passwords on purpose. Syntax and the other rules still apply.

## Accepting a finding

Add `# noqa: S<number>` (for example `# noqa: S506`) or `# nosec` to the line of the finding. Ruff reads the first, the gate reads the second. Both accept the finding for this
line only. They are not checked beyond that: a model can add one, so look at them in the diff.

## What the rules do not find

Measured with the ruff of the server (0.17), one line each:

- `yaml.unsafe_load(x)` is not reported. `yaml.load(x)` without a loader blocks (S506).
- `requests.Session(verify=False)` and `session.verify = False` are not reported. `requests.get(url, verify=False)` blocks (S501).
- Secrets in a dict (`{"password": "..."}`) and credentials as a tuple (`auth=("user", "secret")`) are not reported. `password = "..."` is advice (S105).
- `random.getrandbits(n)` is not reported. `random.random()` and `random.randint()` are advice (S311).
- Parsers of `lxml` (`etree.fromstring`) are not reported. Only the XML parsers of the standard library block.
- `cPickle.loads(x)` (Python 2 name) is not reported. `pickle.loads(x)` and `shelve.open()` block (S301).
- An undefined name (a missing import) is only reported as advice (F821). A security rule then does not apply either: `yaml.load(fh)` with `import yaml` missing gave F821 and no S506.
- `assert` used as access control (`assert user.is_admin`) is not reported by the gate. `python -O` removes asserts, so such a check disappears. The rule S101 is not selected.
- `hashlib.md5` and `hashlib.sha1` are advice only, also when the hash protects a password or a signature.

Beyond single patterns: no data flow is followed, so a `shell=True` command that is built three calls earlier from input is judged by what ruff sees on the call line. The rules are a
filter for known patterns, not a proof of security.
