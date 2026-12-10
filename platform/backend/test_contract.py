"""Recorder behaviour that a golden comparison of response and event shapes cannot show.

These tests need no source system: they drive `Recorder` with local callables and a
controlled clock in place of `time.perf_counter`.
"""

import asyncio
import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

import contract
from contract import EventSink, Recorder


class _Clock:
    """A `perf_counter` stand-in that moves only when a test advances it."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _Result:
    """An upstream result whose conversion into an event payload takes one second."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock

    def to_dict(self) -> dict[str, Any]:
        self.clock.advance(1.0)
        return {"converted": True}


class _UnprintableInterrupt(BaseException):
    """A `BaseException` outside the refusal types whose string conversion fails."""

    def __str__(self) -> str:
        raise RuntimeError("str() of this exception fails")


class RecorderTimingTests(unittest.TestCase):
    """`durationMs` measures the upstream call (5 ms here), not the conversion of its result (1 s)."""

    def setUp(self) -> None:
        self.clock = _Clock()
        patcher = mock.patch.object(contract, "time", SimpleNamespace(perf_counter=self.clock))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sink = EventSink()
        self.recorder = Recorder(self.sink, "test")

    def _upstream(self) -> _Result:
        self.clock.advance(0.005)
        return _Result(self.clock)

    async def _upstream_async(self) -> _Result:
        return self._upstream()

    def test_run_with_transform_times_only_the_upstream_call(self) -> None:
        _, event = self.recorder.run(self._upstream, event_type="t", transform=_Result.to_dict)
        self.assertEqual(event.output, {"converted": True})
        self.assertEqual(event.durationMs, 5.0)

    def test_run_default_conversion_times_only_the_upstream_call(self) -> None:
        _, event = self.recorder.run(self._upstream, event_type="t")
        self.assertEqual(event.output, {"converted": True})
        self.assertEqual(event.durationMs, 5.0)

    def test_arun_with_transform_times_only_the_upstream_call(self) -> None:
        _, event = asyncio.run(self.recorder.arun(self._upstream_async, event_type="t", transform=_Result.to_dict))
        self.assertEqual(event.output, {"converted": True})
        self.assertEqual(event.durationMs, 5.0)

    def test_arun_default_conversion_times_only_the_upstream_call(self) -> None:
        _, event = asyncio.run(self.recorder.arun(self._upstream_async, event_type="t"))
        self.assertEqual(event.output, {"converted": True})
        self.assertEqual(event.durationMs, 5.0)


class RecorderPropagationTests(unittest.TestCase):
    """A `BaseException` outside `refusals` escapes unchanged and is not recorded."""

    def setUp(self) -> None:
        self.sink = EventSink()
        self.recorder = Recorder(self.sink, "test")
        self.raised = _UnprintableInterrupt()

    def test_run_lets_an_unhandled_base_exception_escape_unchanged(self) -> None:
        def upstream() -> None:
            raise self.raised

        with self.assertRaises(_UnprintableInterrupt) as caught:
            self.recorder.run(upstream, event_type="t", refusals=(ValueError,))
        self.assertIs(caught.exception, self.raised)
        self.assertEqual(self.sink.events(), [])

    def test_arun_lets_an_unhandled_base_exception_escape_unchanged(self) -> None:
        async def upstream() -> None:
            raise self.raised

        # Driven by hand rather than by an event loop, which treats a raw BaseException specially.
        coro = self.recorder.arun(upstream, event_type="t", refusals=(ValueError,))
        with self.assertRaises(_UnprintableInterrupt) as caught:
            coro.send(None)
        self.assertIs(caught.exception, self.raised)
        self.assertEqual(self.sink.events(), [])


if __name__ == "__main__":
    unittest.main()
