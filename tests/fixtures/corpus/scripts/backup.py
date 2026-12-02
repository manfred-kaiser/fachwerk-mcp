"""Copy a folder (a stand-alone script, no package)."""

import shutil
import sys
from pathlib import Path


def backup(source: Path, target: Path) -> int:
    """Copy `source` to `target` and return the number of files."""
    shutil.copytree(source, target, dirs_exist_ok=True)
    return sum(1 for item in target.rglob("*") if item.is_file())


if __name__ == "__main__":
    print(backup(Path(sys.argv[1]), Path(sys.argv[2])))
