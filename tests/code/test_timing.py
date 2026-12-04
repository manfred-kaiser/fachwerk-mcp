# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The timing of the steps of a call: exclusive step times, phases, the line of a write."""

from __future__ import annotations

import threading
import time

from fachwerk_mcp.code import timing


def aged(timings: timing.Timings, seconds: float) -> timing.Timings:
    """Make a collector look as if its call began `seconds` ago."""
    timings.started -= seconds
    return timings


def test_nothing_is_recorded_outside_a_scope() -> None:
    with timing.step("alone"):
        pass
    assert timing.CURRENT.get() is None
    assert not timing.current_line()


def test_a_step_does_not_count_the_steps_inside_it() -> None:
    with timing.scope() as timings, timing.step("outer"):
        time.sleep(0.02)
        with timing.step("inner"):
            time.sleep(0.05)
    seconds = timings.seconds()
    assert 0.05 <= seconds["inner"] < 0.1
    assert 0.02 <= seconds["outer"] < 0.05
    assert sum(seconds.values()) <= timings.elapsed()


def test_a_phase_prefixes_the_names_and_a_repeated_step_is_counted() -> None:
    with timing.scope() as timings:
        with timing.phase("old"):
            with timing.step("pylint"):
                pass
            with timing.step("pylint"):
                pass
        with timing.step("pylint"):
            pass
    assert set(timings.seconds()) == {"old pylint", "pylint"}
    assert timings.counts() == {"old pylint": 2, "pylint": 1}


def test_the_decorator_names_a_method_as_a_step() -> None:
    class Work:
        """A class with one timed method."""

        @timing.timed("work")
        def run(self, value: int) -> int:
            return value + 1

    with timing.scope() as timings:
        assert Work().run(1) == 2
    assert timings.counts() == {"work": 1}


def test_the_line_names_the_long_steps_and_sums_up_the_rest() -> None:
    timings = aged(timing.Timings(), 9.4)
    timings.add("pylint", 6.8)
    timings.add("mypy", 1.0)
    timings.add("flake8", 0.6)
    timings.add("bandit", 0.1)
    assert timings.line() == "Time: 9.4 s (pylint 6.8, mypy 1.0, flake8 0.6, rest 1.0)"


def test_a_repeated_step_shows_how_often_it_ran() -> None:
    timings = aged(timing.Timings(), 3.0)
    timings.add("black", 0.5)
    timings.add("black", 0.5)
    assert timings.line() == "Time: 3.0 s (black 1.0 x2, rest 2.0)"


def test_a_quick_call_has_no_line() -> None:
    timings = aged(timing.Timings(), 0.5)
    timings.add("pylint", 0.4)
    assert not timings.line()


def test_the_log_gets_the_longest_steps_with_names_of_the_right_shape() -> None:
    timings = timing.Timings()
    timings.add("pylint", 6.0)
    timings.add("tiny", 0.01)
    timings.add("/home/me/secret/path", 3.0)
    assert timings.logged(7.5) == {"pylint": 6.0, "rest": 1.5}


def test_steps_from_several_threads_all_arrive() -> None:
    timings = timing.Timings()

    def work() -> None:
        for _ in range(200):
            timings.add("x", 0.001)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert timings.counts() == {"x": 800}
