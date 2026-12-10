"""
Unit tests for StuntDouble LangGraph call recorder.

Tests:
- CallRecord: Data class for recording call details
- CallRecorder: Recording and verification of tool calls
"""

import json
from datetime import datetime

import pytest

from stuntdouble.exceptions import MockAssertionError
from stuntdouble.recorder import CallRecord, CallRecorder


class TestCallRecord:
    """Tests for CallRecord data class."""

    def test_basic_record_creation(self):
        """Test creating a basic call record."""
        record = CallRecord(
            tool_name="get_customer",
            args={"customer_id": "123"},
        )

        assert record.tool_name == "get_customer"
        assert record.args == {"customer_id": "123"}
        assert record.result is None
        assert record.error is None
        assert record.was_mocked is False
        assert record.scenario_id is None

    def test_record_with_result(self):
        """Test record with result value."""
        record = CallRecord(
            tool_name="get_customer",
            args={"customer_id": "123"},
            result={"name": "Alice"},
            was_mocked=True,
        )

        assert record.result == {"name": "Alice"}
        assert record.was_mocked is True

    def test_record_with_error(self):
        """Test record with error."""
        error = ValueError("Test error")
        record = CallRecord(
            tool_name="failing_tool",
            args={},
            error=error,
        )

        assert record.error is error
        assert record.result is None

    def test_record_repr(self):
        """Test string representation."""
        record = CallRecord(
            tool_name="get_customer",
            args={"customer_id": "123", "include_orders": True},
            was_mocked=True,
        )

        repr_str = repr(record)
        assert "get_customer" in repr_str
        assert "mocked" in repr_str

    def test_record_repr_with_error(self):
        """Test repr shows error when present."""
        error = ValueError("test")
        record = CallRecord(
            tool_name="failing_tool",
            args={},
            error=error,
        )

        repr_str = repr(record)
        assert "error" in repr_str


class TestCallRecordToDict:
    """Tests for the JSON-safe export of a CallRecord."""

    def test_exports_all_fields_with_identifiers(self):
        record = CallRecord(
            tool_name="get_customer",
            args={"customer_id": "123"},
            result={"name": "Acme"},
            was_mocked=True,
            scenario_id="s1",
            thread_id="t1",
            invocation_id="i1",
            duration_ms=1.5,
            timestamp=100.0,
        )

        assert record.to_dict() == {
            "tool_name": "get_customer",
            "args": {"customer_id": "123"},
            "result": {"name": "Acme"},
            "error": None,
            "timestamp": 100.0,
            "duration_ms": 1.5,
            "was_mocked": True,
            "scenario_id": "s1",
            "thread_id": "t1",
            "invocation_id": "i1",
        }

    def test_missing_identifiers_are_exported_as_none(self):
        exported = CallRecord(tool_name="t", args={}).to_dict()

        assert exported["scenario_id"] is None
        assert exported["thread_id"] is None
        assert exported["invocation_id"] is None

    def test_error_is_exported_as_a_string(self):
        record = CallRecord(tool_name="t", args={}, error=ValueError("bad input"))

        assert record.to_dict()["error"] == "ValueError: bad input"

    def test_values_json_cannot_represent_become_strings_and_keep_their_structure(self):
        when = datetime(2026, 1, 2, 3, 4, 5)
        record = CallRecord(tool_name="t", args={"when": when}, result={"items": [1, when], "obj": object})

        exported = record.to_dict()

        assert exported["args"] == {"when": str(when)}
        assert exported["result"]["items"] == [1, str(when)]
        assert exported["result"]["obj"] == str(object)
        json.dumps(exported)

    def test_non_finite_floats_become_strings(self):
        record = CallRecord(
            tool_name="t",
            args={"limit": float("inf")},
            result={"id": "CUST-001", "metrics": {"score": float("nan"), "low": float("-inf")}},
        )

        exported = record.to_dict()

        assert exported["args"] == {"limit": "Infinity"}
        assert exported["result"] == {"id": "CUST-001", "metrics": {"score": "NaN", "low": "-Infinity"}}
        json.dumps(exported, allow_nan=False)

    def test_result_that_cannot_be_converted_becomes_a_string(self):
        # tuple keys can't be JSON object keys, even with default=str
        record = CallRecord(tool_name="t", args={}, result={(1, 2): "x"})

        exported = record.to_dict()

        assert exported["result"] == str({(1, 2): "x"})
        json.dumps(exported)


class TestCallRecorder:
    """Tests for CallRecorder."""

    def test_empty_recorder(self):
        """Test newly created recorder has no calls."""
        recorder = CallRecorder()

        assert len(recorder) == 0
        assert recorder.calls == []
        assert recorder.call_count() == 0

    def test_record_single_call(self):
        """Test recording a single call."""
        recorder = CallRecorder()

        recorder.record(
            tool_name="get_customer",
            args={"customer_id": "123"},
            result={"name": "Test"},
            was_mocked=True,
        )

        assert len(recorder) == 1
        assert recorder.call_count("get_customer") == 1

    def test_record_multiple_calls(self):
        """Test recording multiple calls."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_b", {"y": 2})
        recorder.record("tool_a", {"x": 3})

        assert len(recorder) == 3
        assert recorder.call_count("tool_a") == 2
        assert recorder.call_count("tool_b") == 1

    def test_clear_calls(self):
        """Test clearing recorded calls."""
        recorder = CallRecorder()

        recorder.record("tool_a", {})
        recorder.record("tool_b", {})

        assert len(recorder) == 2

        recorder.clear()

        assert len(recorder) == 0
        assert recorder.calls == []

    def test_get_calls_all(self):
        """Test getting all calls."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_b", {"y": 2})

        calls = recorder.get_calls()

        assert len(calls) == 2
        assert calls[0].tool_name == "tool_a"
        assert calls[1].tool_name == "tool_b"

    def test_get_calls_filtered(self):
        """Test getting calls filtered by tool name."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_b", {"y": 2})
        recorder.record("tool_a", {"x": 3})

        calls = recorder.get_calls("tool_a")

        assert len(calls) == 2
        assert all(c.tool_name == "tool_a" for c in calls)

    def test_was_called_true(self):
        """Test was_called returns True when called."""
        recorder = CallRecorder()

        recorder.record("get_customer", {"id": "123"})

        assert recorder.was_called("get_customer") is True

    def test_was_called_false(self):
        """Test was_called returns False when not called."""
        recorder = CallRecorder()

        recorder.record("other_tool", {})

        assert recorder.was_called("get_customer") is False

    def test_was_called_with_args(self):
        """Test was_called with argument matching."""
        recorder = CallRecorder()

        recorder.record("get_customer", {"customer_id": "123", "include_orders": True})

        assert recorder.was_called("get_customer", customer_id="123") is True
        assert recorder.was_called("get_customer", customer_id="456") is False
        assert recorder.was_called("get_customer", customer_id="123", include_orders=True) is True

    def test_get_last_call(self):
        """Test getting the last call."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_a", {"x": 2})
        recorder.record("tool_a", {"x": 3})

        last = recorder.get_last_call("tool_a")

        assert last is not None
        assert last.args["x"] == 3

    def test_get_last_call_none(self):
        """Test get_last_call returns None when no calls."""
        recorder = CallRecorder()

        assert recorder.get_last_call("unknown") is None

    def test_get_first_call(self):
        """Test getting the first call."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_a", {"x": 2})

        first = recorder.get_first_call("tool_a")

        assert first is not None
        assert first.args["x"] == 1

    def test_get_args(self):
        """Test getting arguments from a call."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1, "y": 2})

        args = recorder.get_args("tool_a")

        assert args == {"x": 1, "y": 2}

    def test_get_args_by_index(self):
        """Test getting arguments by call index."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_a", {"x": 2})
        recorder.record("tool_a", {"x": 3})

        assert recorder.get_args("tool_a", call_index=0) == {"x": 1}
        assert recorder.get_args("tool_a", call_index=1) == {"x": 2}
        assert recorder.get_args("tool_a", call_index=-1) == {"x": 3}

    def test_get_result(self):
        """Test getting result from a call."""
        recorder = CallRecorder()

        recorder.record("tool_a", {}, result={"data": "test"})

        result = recorder.get_result("tool_a")

        assert result == {"data": "test"}

    def test_summary(self):
        """Test summary output."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1}, was_mocked=True)
        recorder.record("tool_b", {"y": 2}, was_mocked=False)

        summary = recorder.summary()

        assert "2 call(s)" in summary
        assert "tool_a" in summary
        assert "tool_b" in summary
        assert "MOCKED" in summary
        assert "REAL" in summary

    def test_summary_empty(self):
        """Test summary with no calls."""
        recorder = CallRecorder()

        summary = recorder.summary()

        assert "No calls recorded" in summary


class TestCallRecorderIdentity:
    """Telling apart calls from different scenarios and threads that share one recorder (#65)."""

    def _recorder(self) -> CallRecorder:
        recorder = CallRecorder()
        recorder.record("search", {"q": "a"}, scenario_id="s1", thread_id="t1")
        recorder.record("search", {"q": "b"}, scenario_id="s2", thread_id="t2")
        recorder.record("fetch", {"id": 1}, scenario_id="s1", thread_id="t1")
        recorder.record("search", {"q": "c"}, scenario_id="s1", thread_id="t3")
        recorder.record("search", {"q": "d"})
        return recorder

    def test_record_stores_thread_id(self):
        record = CallRecorder().record("t", {}, scenario_id="s1", thread_id="t1")

        assert record.scenario_id == "s1"
        assert record.thread_id == "t1"

    def test_get_calls_filters_by_scenario(self):
        calls = self._recorder().get_calls(scenario_id="s1")

        assert [c.args for c in calls] == [{"q": "a"}, {"id": 1}, {"q": "c"}]

    def test_get_calls_filters_by_thread(self):
        calls = self._recorder().get_calls(thread_id="t1")

        assert [c.args for c in calls] == [{"q": "a"}, {"id": 1}]

    def test_filters_combine_with_each_other_and_with_the_tool_name(self):
        recorder = self._recorder()

        assert [c.args for c in recorder.get_calls("search", scenario_id="s1", thread_id="t1")] == [{"q": "a"}]
        assert [c.args for c in recorder.get_calls("search", scenario_id="s1")] == [{"q": "a"}, {"q": "c"}]
        assert recorder.get_calls("fetch", scenario_id="s2") == []

    def test_call_count_takes_the_same_filters(self):
        recorder = self._recorder()

        assert recorder.call_count(scenario_id="s1") == 3
        assert recorder.call_count("search", thread_id="t1") == 1
        assert recorder.call_count("search", scenario_id="s1", thread_id="t3") == 1
        assert recorder.call_count(thread_id="unknown") == 0

    def test_invocation_filter_tells_apart_two_runs_on_one_thread(self):
        recorder = CallRecorder()
        recorder.record("search", {"q": "first"}, scenario_id="s1", thread_id="t1", invocation_id="i1")
        recorder.record("search", {"q": "second"}, scenario_id="s1", thread_id="t1", invocation_id="i2")
        recorder.record("search", {"q": "none"}, scenario_id="s1", thread_id="t1")

        assert recorder.call_count(thread_id="t1") == 3
        assert [c.args for c in recorder.get_calls(invocation_id="i1")] == [{"q": "first"}]
        assert recorder.call_count("search", thread_id="t1", invocation_id="i2") == 1
        assert recorder.call_count(invocation_id="i3") == 0

    def test_for_invocation_returns_a_recorder_for_that_run(self):
        recorder = CallRecorder()
        recorder.record("search", {"q": "first"}, thread_id="t1", invocation_id="i1")
        recorder.record("search", {"q": "second"}, thread_id="t1", invocation_id="i2")

        run = recorder.for_invocation("i2")

        run.assert_called_once("search")
        run.assert_called_with("search", q="second")
        assert [c.invocation_id for c in run.calls] == ["i2"]

    def test_unfiltered_queries_are_unchanged(self):
        recorder = self._recorder()

        assert recorder.call_count() == 5
        assert recorder.call_count("search") == 4
        assert len(recorder.get_calls()) == 5
        assert len(recorder.get_calls("search")) == 4

    def test_calls_without_identifiers_stay_recorded_but_match_no_filter(self):
        recorder = self._recorder()

        assert recorder.get_calls("search")[-1].args == {"q": "d"}
        assert {"q": "d"} not in [c.args for c in recorder.get_calls(scenario_id="s1")]
        assert {"q": "d"} not in [c.args for c in recorder.get_calls(thread_id="t1")]

    def test_for_thread_view_supports_counts_and_assertions(self):
        view = self._recorder().for_thread("t1")

        assert len(view) == 2
        assert view.call_count("search") == 1
        view.assert_called_once("search")
        view.assert_called_with("search", q="a")
        view.assert_not_called("unknown")
        view.assert_call_order("search", "fetch")
        assert view.get_last_call("search").args == {"q": "a"}

    def test_view_assertions_do_not_see_calls_from_other_threads(self):
        view = self._recorder().for_thread("t1")

        with pytest.raises(MockAssertionError):
            view.assert_called_with("search", q="b")

    def test_for_scenario_view_supports_counts_and_assertions(self):
        view = self._recorder().for_scenario("s1")

        view.assert_called_times("search", 2)
        view.assert_called("fetch")
        assert [c.thread_id for c in view.calls] == ["t1", "t1", "t3"]

    def test_view_of_an_unknown_id_is_empty(self):
        view = self._recorder().for_thread("unknown")

        assert len(view) == 0
        view.assert_not_called("search")

    def test_view_is_a_snapshot(self):
        recorder = self._recorder()
        view = recorder.for_thread("t1")

        recorder.record("search", {"q": "later"}, thread_id="t1")
        recorder.clear()

        assert len(view) == 2

    def test_to_dicts_exports_every_call_in_order(self):
        exported = self._recorder().to_dicts()

        assert [(d["tool_name"], d["scenario_id"], d["thread_id"]) for d in exported] == [
            ("search", "s1", "t1"),
            ("search", "s2", "t2"),
            ("fetch", "s1", "t1"),
            ("search", "s1", "t3"),
            ("search", None, None),
        ]
        json.dumps(exported)

    def test_filtered_view_exports_only_its_calls(self):
        exported = self._recorder().for_thread("t1").to_dicts()

        assert [d["args"] for d in exported] == [{"q": "a"}, {"id": 1}]


class TestCallRecorderAssertions:
    """Tests for CallRecorder assertion methods."""

    def test_assert_called_passes(self):
        """Test assert_called passes when tool was called."""
        recorder = CallRecorder()

        recorder.record("get_customer", {"id": "123"})

        # Should not raise
        recorder.assert_called("get_customer")

    def test_assert_called_fails(self):
        """Test assert_called fails when tool was not called."""
        recorder = CallRecorder()

        recorder.record("other_tool", {})

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_called("get_customer")

        assert "get_customer" in str(exc_info.value)
        assert "other_tool" in str(exc_info.value)

    def test_assert_not_called_passes(self):
        """Test assert_not_called passes when tool was not called."""
        recorder = CallRecorder()

        recorder.record("other_tool", {})

        # Should not raise
        recorder.assert_not_called("get_customer")

    def test_assert_not_called_fails(self):
        """Test assert_not_called fails when tool was called."""
        recorder = CallRecorder()

        recorder.record("get_customer", {"id": "123"})

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_not_called("get_customer")

        assert "get_customer" in str(exc_info.value)
        assert "1 time" in str(exc_info.value)

    def test_assert_called_once_passes(self):
        """Test assert_called_once passes with exactly one call."""
        recorder = CallRecorder()

        recorder.record("get_customer", {})

        # Should not raise
        recorder.assert_called_once("get_customer")

    def test_assert_called_once_fails_zero(self):
        """Test assert_called_once fails with zero calls."""
        recorder = CallRecorder()

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_called_once("get_customer")

        assert "0 time" in str(exc_info.value)

    def test_assert_called_once_fails_multiple(self):
        """Test assert_called_once fails with multiple calls."""
        recorder = CallRecorder()

        recorder.record("get_customer", {})
        recorder.record("get_customer", {})

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_called_once("get_customer")

        assert "2 time" in str(exc_info.value)

    def test_assert_called_times_passes(self):
        """Test assert_called_times passes with correct count."""
        recorder = CallRecorder()

        recorder.record("tool_a", {})
        recorder.record("tool_a", {})
        recorder.record("tool_a", {})

        # Should not raise
        recorder.assert_called_times("tool_a", 3)

    def test_assert_called_times_fails(self):
        """Test assert_called_times fails with wrong count."""
        recorder = CallRecorder()

        recorder.record("tool_a", {})
        recorder.record("tool_a", {})

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_called_times("tool_a", 5)

        assert "5 time" in str(exc_info.value)
        assert "2 time" in str(exc_info.value)

    def test_assert_called_with_passes(self):
        """Test assert_called_with passes with matching args."""
        recorder = CallRecorder()

        recorder.record("get_customer", {"customer_id": "123", "extra": "data"})

        # Should not raise - partial match
        recorder.assert_called_with("get_customer", customer_id="123")

    def test_assert_called_with_fails_no_calls(self):
        """Test assert_called_with fails when not called."""
        recorder = CallRecorder()

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_called_with("get_customer", customer_id="123")

        assert "never called" in str(exc_info.value)

    def test_assert_called_with_fails_wrong_args(self):
        """Test assert_called_with fails with wrong args."""
        recorder = CallRecorder()

        recorder.record("get_customer", {"customer_id": "456"})

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_called_with("get_customer", customer_id="123")

        assert "123" in str(exc_info.value)
        assert "456" in str(exc_info.value)

    def test_assert_called_with_any_match(self):
        """Test assert_called_with passes if ANY call matches."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_a", {"x": 2})
        recorder.record("tool_a", {"x": 3})

        # Should pass because second call matches
        recorder.assert_called_with("tool_a", x=2)

    def test_assert_last_called_with_passes(self):
        """Test assert_last_called_with passes with matching last call."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_a", {"x": 2})

        # Should pass - last call has x=2
        recorder.assert_last_called_with("tool_a", x=2)

    def test_assert_last_called_with_fails(self):
        """Test assert_last_called_with fails with non-matching last call."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})
        recorder.record("tool_a", {"x": 2})

        with pytest.raises(MockAssertionError):
            recorder.assert_last_called_with("tool_a", x=1)  # Last call has x=2

    def test_assert_any_call_alias(self):
        """Test assert_any_call works as alias for assert_called_with."""
        recorder = CallRecorder()

        recorder.record("tool_a", {"x": 1})

        # Should not raise
        recorder.assert_any_call("tool_a", x=1)

    def test_assert_call_order_passes(self):
        """Test assert_call_order passes with correct order."""
        recorder = CallRecorder()

        recorder.record("tool_a", {})
        recorder.record("tool_b", {})
        recorder.record("tool_c", {})

        # Should not raise
        recorder.assert_call_order("tool_a", "tool_b", "tool_c")

    def test_assert_call_order_passes_subsequence(self):
        """Test assert_call_order passes with subsequence."""
        recorder = CallRecorder()

        recorder.record("tool_a", {})
        recorder.record("tool_x", {})  # Extra call
        recorder.record("tool_b", {})
        recorder.record("tool_y", {})  # Extra call
        recorder.record("tool_c", {})

        # Should pass - a, b, c appear in order
        recorder.assert_call_order("tool_a", "tool_b", "tool_c")

    def test_assert_call_order_fails(self):
        """Test assert_call_order fails with wrong order."""
        recorder = CallRecorder()

        recorder.record("tool_a", {})
        recorder.record("tool_c", {})
        recorder.record("tool_b", {})

        with pytest.raises(MockAssertionError) as exc_info:
            recorder.assert_call_order("tool_a", "tool_b", "tool_c")

        assert "order" in str(exc_info.value).lower()


class TestCallRecorderThreadSafety:
    """Tests for thread safety of CallRecorder."""

    def test_concurrent_recording(self):
        """Test that concurrent recording is safe."""
        import threading

        recorder = CallRecorder()
        num_threads = 10
        calls_per_thread = 100

        def record_calls(thread_id):
            for i in range(calls_per_thread):
                recorder.record(f"tool_{thread_id}", {"i": i})

        threads = [threading.Thread(target=record_calls, args=(i,)) for i in range(num_threads)]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # All calls should be recorded
        assert len(recorder) == num_threads * calls_per_thread

    def test_concurrent_read_write(self):
        """Test concurrent reading and writing."""
        import threading

        recorder = CallRecorder()
        stop_event = threading.Event()
        errors = []

        def writer():
            for i in range(100):
                recorder.record("tool", {"i": i})

        def reader():
            while not stop_event.is_set():
                try:
                    _ = recorder.calls  # Read calls
                    _ = recorder.call_count()
                except Exception as e:
                    errors.append(e)

        reader_thread = threading.Thread(target=reader)
        writer_thread = threading.Thread(target=writer)

        reader_thread.start()
        writer_thread.start()

        writer_thread.join()
        stop_event.set()
        reader_thread.join()

        # No errors should have occurred
        assert len(errors) == 0


class TestCallRecorderRepr:
    """Tests for CallRecorder string representation."""

    def test_repr_empty(self):
        """Test repr with no calls."""
        recorder = CallRecorder()

        repr_str = repr(recorder)

        assert "CallRecorder" in repr_str
        assert "0" in repr_str

    def test_repr_with_calls(self):
        """Test repr with calls."""
        recorder = CallRecorder()

        recorder.record("tool_a", {})
        recorder.record("tool_b", {})

        repr_str = repr(recorder)

        assert "CallRecorder" in repr_str
        assert "2" in repr_str
