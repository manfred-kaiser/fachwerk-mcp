# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Source texts and tool outputs that more than one test module works on, so that each exists once."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: the first part of a module with variables, classes, overloads and a property: the modules that use it add the body of `helper` (the line numbers the tests name are those of this text)
SAMPLE_MODULE_HEAD = '''\
"""Sample module."""

import sqlite3
from typing import overload

LIMIT = 10
NAME: str = "x"
FIRST, SECOND = 1, 2
type Pair = tuple[int, int]


class Box:
    """A box."""

    size = 3
    label: str = "box"

    def grow(self) -> int:
        return self.size + 1

    @property
    def width(self) -> int:
        return 1

    @width.setter
    def width(self, value: int) -> None:
        self.size = value


class Crate(Box):
    def grow(self) -> int:
        return 2


@overload
def put(item: int) -> int: ...
@overload
def put(item: str) -> str: ...
def put(item):
    return item


def helper(cursor, items):
'''
#: the lines of `helper` that make a string a candidate for SQL (only the modules that test SQL detection use them)
HELPER_EXECUTES = """\
    cursor.execute("SELECT id, name FROM items WHERE id = ?", (1,))
    items.execute("anything")
"""
#: the last line of `helper`: a sentence that begins like SQL and is none
HELPER_RETURN = '    return "Select a plugin from the list below"\n'

#: a project with two classes named `Shape`, a protocol (`Store`) and classes that fit it by their method names
IMPLEMENTATION_FILES = {
    "app/base.py": """\
from typing import Protocol


class Store(Protocol):
    def save(self, item): ...

    def load(self): ...


class Shape:
    def area(self):
        return 0

    def name(self):
        return "shape"
""",
    "app/shapes.py": """\
from app.base import Shape


class Square(Shape):
    def area(self):
        return 4


class Cube(Square):
    pass


class Round(Shape):
    def area(self):
        return 3

    def name(self):
        return "round"


class Ball(Round):
    def area(self):
        return 5
""",
    "app/stores.py": """\
class MemoryStore:
    def save(self, item):
        self.item = item

    def load(self):
        return self.item


class Half:
    def save(self, item):
        pass


class Area:
    def area(self):
        return 1
""",
    "other/shape.py": """\
class Shape:
    def area(self):
        return 9


class Mine(Shape):
    def area(self):
        return 8
""",
}

#: a module with one function (`moved`) that uses the imports, a helper and a constant of its module
OLD_MODULE = '''"""Old module."""

import os
from typing import Any

LIMIT = 3


def helper() -> int:
    """Help."""
    return 1


# Explains moved.
@staticmethod
def moved(value: Any) -> int:
    """Use os, helper and LIMIT."""
    return os.getpid() + helper() + LIMIT


def stay() -> int:
    """Stay."""
    return helper()
'''

#: three modules for the reference tests: a function and a class family used through imports, aliases, `self`, and an unrelated module with the same names
REFERENCE_FILES = {
    "pkg/__init__.py": "from pkg.core import probe\n",
    "pkg/core.py": '''\
"""The core."""


def probe(x):
    return x


def other():
    return probe(1)


class Base:
    def report(self):
        return 1

    def call(self):
        return self.report()


class Child(Base):
    def report(self):
        return super().report() + 2
''',
    "pkg/user.py": """\
import pkg.core
from pkg import core
from pkg.core import probe as p
from pkg.core import Base


def one():
    return p(1)


def two():
    probe = 3
    return probe


def three():
    return core.probe(2) + pkg.core.probe(3)


class Mine(Base):
    def go(self):
        return self.report() + self.call()


def four(thing, base: Base):
    thing.report()
    return Base.report(base)
""",
    "pkg/unrelated.py": '''\
"""Has its own probe and report; imports nothing of the core."""


def probe(x):
    return x * 2


class Printer:
    def report(self):
        return 1

    def run(self):
        probe(1)
        return self.report()
''',
}


def unittest_output(root: Path | str, *, outside_frame: bool = False) -> str:
    """Return the output of a `unittest` run with one failure and one error (`outside_frame` adds a frame in a file outside the project to the error)."""
    outside = (
        '  File "/usr/lib/python3/somewhere.py", line 1, in outside\n    pass\n'
        if outside_frame
        else ""
    )
    return f"""\
======================================================================
FAIL: test_area (tests.test_shapes.ShapeTests.test_area)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "{root}/tests/test_shapes.py", line 8, in test_area
    self.assertEqual(3, area_of_circle(1))
AssertionError: 3 != 3.14

======================================================================
ERROR: test_boom (tests.test_shapes.ShapeTests.test_boom)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "{root}/tests/test_shapes.py", line 11, in test_boom
    area_of_circle(-1)
  File "{root}/pkg/shapes.py", line 6, in area_of_circle
    raise ValueError("negative")
{outside}ValueError: negative

----------------------------------------------------------------------
Ran 3 tests in 0.001s

FAILED (failures=1, errors=1)
"""


#: the failure part of a `pytest` run (the result line comes after it)
PYTEST_FAILURES = """\
=================================== FAILURES ===================================
______________________________ ShapeTests.test_area ____________________________

self = <tests.test_shapes.ShapeTests testMethod=test_area>

    def test_area(self):
>       self.assertEqual(3, area_of_circle(1))
E       AssertionError: 3 != 3.14

tests/test_shapes.py:8: AssertionError
=========================== short test summary info ============================
FAILED tests/test_shapes.py::ShapeTests::test_area - AssertionError: 3 != 3.14
"""
