"""Print the size of the files of a folder (a stand-alone script)."""

import sys
from pathlib import Path

LIMIT = 3


def sizes(folder: Path) -> list[tuple[str, int]]:
    """Return name and size of the largest files."""
    items = [(p.name, p.stat().st_size) for p in folder.iterdir() if p.is_file()]
    return sorted(items, key=lambda item: -item[1])[:LIMIT]


if __name__ == "__main__":
    for name, size in sizes(Path(sys.argv[1])):
        print(name, size)
