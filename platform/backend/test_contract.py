"""Recorder behaviour that a golden comparison of response and event shapes cannot show.

These tests need no source system: they drive `Recorder` with local callables and a
controlled clock in place of `time.perf_counter`.
"""

import abc
import asyncio
import unittest
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest import mock

import contract
from contract import EventSink, Recorder, SyberEvent, SystemRefusal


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


class _SlowToPrint(Exception):
    """An upstream exception whose string conversion takes one second of clock time."""

    def __init__(self, clock: _Clock) -> None:
        super().__init__()
        self.clock = clock

    def __str__(self) -> str:
        self.clock.advance(1.0)
        return "slow_to_print"


class _SlowRefusal(_SlowToPrint):
    """Raised by an upstream as a system refusal (listed in `refusals`)."""


class _SlowError(_SlowToPrint):
    """Raised by an upstream as an ordinary error (not listed in `refusals`)."""


class _AbstractRefusal(Exception, metaclass=abc.ABCMeta):
    """A refusal type defined as an ABC, so an unrelated class can be registered as its virtual subclass."""

    @abc.abstractmethod
    def describe(self) -> str:
        """Never called; it makes this a well-formed ABC (ruff B024)."""


class _RegisteredError(Exception):
    """Not a real subclass of `_AbstractRefusal`, only a virtual one: `isinstance` matches it, `except` does not."""


_AbstractRefusal.register(_RegisteredError)


def _record(
    recorder: Recorder, upstream: Callable[[], Any], *, use_async: bool, **options: Any
) -> tuple[Any, SyberEvent]:
    """Record `upstream` through `Recorder.run`, or through `Recorder.arun` with an async wrapper."""
    if not use_async:
        return recorder.run(upstream, event_type="t", **options)

    async def upstream_async() -> Any:
        return upstream()

    return asyncio.run(recorder.arun(upstream_async, event_type="t", **options))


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

    # The clock starts before a lazy `refusals` iterable is consumed, as on main: consuming it
    # (2 ms) is timed along with the upstream call (5 ms), and string conversion of a recorded
    # exception (1 s) is not.

    def _slow_refusals(self, *types: type[BaseException]) -> Iterator[type[BaseException]]:
        self.clock.advance(0.002)
        yield from types

    def test_lazy_refusals_are_consumed_inside_the_timed_span_on_success(self) -> None:
        for use_async in (False, True):
            with self.subTest(use_async=use_async):
                _, event = _record(self.recorder, self._upstream, use_async=use_async,
                                   refusals=self._slow_refusals(_SlowRefusal), transform=_Result.to_dict)
                self.assertEqual(event.status, "ok")
                self.assertEqual(event.durationMs, 7.0)

    def test_recorded_refusal_is_timed_from_before_refusals_are_consumed(self) -> None:
        def upstream() -> None:
            self.clock.advance(0.005)
            raise _SlowRefusal(self.clock)

        for use_async in (False, True):
            with self.subTest(use_async=use_async):
                with self.assertRaises(SystemRefusal) as caught:
                    _record(self.recorder, upstream, use_async=use_async, refusals=self._slow_refusals(_SlowRefusal))
                self.assertEqual(caught.exception.event.status, "refused")
                self.assertEqual(caught.exception.event.durationMs, 7.0)

    def test_recorded_error_is_timed_from_before_refusals_are_consumed(self) -> None:
        def upstream() -> None:
            self.clock.advance(0.005)
            raise _SlowError(self.clock)

        for use_async in (False, True):
            with self.subTest(use_async=use_async):
                with self.assertRaises(_SlowError):
                    _record(self.recorder, upstream, use_async=use_async, refusals=self._slow_refusals(_SlowRefusal))
                event = self.sink.events()[-1]
                self.assertEqual(event["status"], "error")
                self.assertEqual(event["durationMs"], 7.0)


class RecorderMetadataTests(unittest.TestCase):
    """An empty `metadata` dict that the upstream fills in is recorded with its contents, as on main."""

    def setUp(self) -> None:
        self.sink = EventSink()
        self.recorder = Recorder(self.sink, "test")

    def _filled_on_success(self, use_async: bool) -> None:
        metadata: dict[str, Any] = {}

        def upstream() -> str:
            metadata["filled"] = True
            return "ok"

        _, event = _record(self.recorder, upstream, use_async=use_async, metadata=metadata)
        self.assertEqual(event.status, "ok")
        self.assertIs(event.metadata, metadata)
        self.assertEqual(event.metadata, {"filled": True})

    def _filled_on_refusal(self, use_async: bool) -> None:
        metadata: dict[str, Any] = {}

        def upstream() -> None:
            metadata["filled"] = True
            raise ValueError("refused_by_upstream")

        with self.assertRaises(SystemRefusal) as caught:
            _record(self.recorder, upstream, use_async=use_async, metadata=metadata, refusals=(ValueError,))
        self.assertEqual(caught.exception.event.status, "refused")
        self.assertIs(caught.exception.event.metadata, metadata)
        self.assertEqual(caught.exception.event.metadata, {"filled": True})

    def _filled_on_error(self, use_async: bool) -> None:
        metadata: dict[str, Any] = {}

        def upstream() -> None:
            metadata["filled"] = True
            raise RuntimeError("upstream failed")

        with self.assertRaises(RuntimeError):
            _record(self.recorder, upstream, use_async=use_async, metadata=metadata, refusals=(ValueError,))
        event = self.sink.events()[-1]
        self.assertEqual(event["status"], "error")
        self.assertEqual(event["metadata"], {"filled": True})

    def test_success_records_metadata_filled_by_the_upstream(self) -> None:
        for use_async in (False, True):
            with self.subTest(use_async=use_async):
                self._filled_on_success(use_async)

    def test_refusal_records_metadata_filled_by_the_upstream(self) -> None:
        for use_async in (False, True):
            with self.subTest(use_async=use_async):
                self._filled_on_refusal(use_async)

    def test_error_records_metadata_filled_by_the_upstream(self) -> None:
        for use_async in (False, True):
            with self.subTest(use_async=use_async):
                self._filled_on_error(use_async)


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


class RecorderMatchingTests(unittest.TestCase):
    """Refusals are matched as Python's `except` matches them, as on main: real subclasses only.

    A class registered as a virtual subclass of a listed ABC is an ordinary error: it is recorded
    as `error` and the original exception object is re-raised, not turned into `SystemRefusal`.
    """

    def test_virtual_subclass_of_a_listed_refusal_is_recorded_as_an_error(self) -> None:
        for use_async in (False, True):
            with self.subTest(use_async=use_async):
                sink = EventSink()
                raised = _RegisteredError("not_a_real_refusal")
                self.assertIsInstance(raised, _AbstractRefusal)

                def upstream(exc: BaseException = raised) -> None:
                    raise exc

                with self.assertRaises(_RegisteredError) as caught:
                    _record(Recorder(sink, "test"), upstream, use_async=use_async, refusals=(_AbstractRefusal,))
                self.assertIs(caught.exception, raised)
                events = sink.events()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["status"], "error")
                self.assertEqual(events[0]["error"]["type"], "_RegisteredError")


if __name__ == "__main__":
    unittest.main()
