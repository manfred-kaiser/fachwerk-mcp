"""A work process that fails on purpose (tests of `ToolWorker` in `fachwerk_mcp.code.workers`).

`CRASH_WORKER_MODE`: `die` (ends with status 3 at the first request and says why on standard error), `second` (answers the first request, ends at the second),
`hang` (never answers).
"""

import json
import os
import sys
import time

mode = os.environ.get("CRASH_WORKER_MODE", "die")
count = 0
for _line in sys.stdin:
    count += 1
    if mode == "die" or (mode == "second" and count == 2):
        sys.stderr.write("boom: not enough memory\n")
        sys.stderr.flush()
        os._exit(3)
    if mode == "hang":
        time.sleep(60)
    sys.stdout.write(json.dumps({"ok": count}) + "\n")
    sys.stdout.flush()
