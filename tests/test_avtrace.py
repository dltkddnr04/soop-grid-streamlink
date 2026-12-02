# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 source.soop contributors
import json
import os
import stat

import pytest

from soop_grid.avtrace import (
    FIRST_MEDIA_MESSAGES,
    MAX_TRACE_BYTES,
    MAX_TRACE_RECORDS,
    AVTimelineTrace,
)
from soop_grid.media import MediaSink
from soop_grid.protocol import GridError
from soop_grid.stream import _close_sink


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_avtrace_is_disabled_without_a_diagnostics_directory():
    trace = AVTimelineTrace(None)
    assert trace.file is None
    assert not trace.event("trace_started")
    sink = MediaSink(lambda _data: None)
    assert sink.timeline_trace is None
    assert sink.timeline_trace_first is None
    sink.close()


def test_avtrace_records_bounded_metadata_without_payload(tmp_path):
    trace = AVTimelineTrace(tmp_path)
    assert trace.file is not None
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(trace.path).st_mode) == 0o600
    for index in range(FIRST_MEDIA_MESSAGES + 4):
        first = trace.ingress(
            receive_order=index + 1,
            sequence=500 + index,
            raw_timestamp=10_000_000 + index * 333_333,
            kind="A" if index % 2 else "P",
            payload_bytes=321,
            arrival_ns=1_000_000_000 + index * 10_000_000,
            discarded=False,
            startup_buffered=index < 3,
            startup_buffer_count=index,
            pending_audio_count=0,
        )
        if first:
            trace.mapped(receive_order=index + 1, fields={"pts_90k": index * 3000, "poc_type": 2})
            trace.emitted(receive_order=index + 1, kind="A" if index % 2 else "P", pts=index * 3000)
    trace.event("unsafe_metadata", token="secret", payload="media-bytes")
    trace.close(validation="passed", error_code="none")

    records = rows(tmp_path / "av-timeline.jsonl")
    received = [record for record in records if record["event"] == "av_message_received"]
    assert len(received) == FIRST_MEDIA_MESSAGES
    assert received[0]["sequence"] == 500
    assert received[0]["arrival_monotonic_ns"] == 1_000_000_000
    assert all("payload" not in record and "token" not in record for record in records)
    assert any(record["event"] == "first_av_output_pair" for record in records)
    assert records[-1]["event"] == "trace_final"
    assert (tmp_path / "av-timeline.jsonl").stat().st_size <= MAX_TRACE_BYTES


def test_avtrace_keeps_pending_and_buffered_count_fields(tmp_path):
    trace = AVTimelineTrace(tmp_path)
    trace.event("pending_audio_queued", pending_count=3, pending_bytes=1024)
    trace.event("startup_buffer_abandoned", buffered_frames=4, buffered_bytes=2048)
    trace.close()
    records = rows(tmp_path / "av-timeline.jsonl")
    assert records[1]["pending_count"] == 3
    assert records[2]["buffered_frames"] == 4
    assert records[2]["buffered_bytes"] == 2048


def test_avtrace_caps_records_and_bytes(tmp_path):
    trace = AVTimelineTrace(tmp_path)
    for index in range(MAX_TRACE_RECORDS + 10):
        trace.event("bounded_event", sequence=index)
    assert trace.truncated
    trace.close(validation="not_reached", error_code="receiver_error")
    records = rows(tmp_path / "av-timeline.jsonl")
    assert records[-1]["event"] == "trace_final"
    assert len(records) <= MAX_TRACE_RECORDS
    assert (tmp_path / "av-timeline.jsonl").stat().st_size <= MAX_TRACE_BYTES


def test_avtrace_uses_a_distinct_file_for_a_retry(tmp_path):
    first = AVTimelineTrace(tmp_path)
    first.close()
    second = AVTimelineTrace(tmp_path)
    assert second.path.name == "av-timeline-attempt-2.jsonl"
    second.close()


def test_timeline_sampling_keeps_video_and_audio_clocks_independent(tmp_path):
    trace = AVTimelineTrace(tmp_path)
    base = trace.started_ns + 31_000_000_000
    for kind, order in (("P", 1000), ("A", 1001), ("P", 1002), ("A", 1003)):
        trace.timeline_sample(
            receive_order=order,
            sequence=order,
            raw_timestamp=order * 10_000,
            kind=kind,
            arrival_ns=base + order,
            pts=order * 90,
        )
    trace.close()
    samples = [row for row in rows(tmp_path / "av-timeline.jsonl") if row["event"] == "timeline_sample"]
    assert [row["media_kind"] for row in samples] == ["P", "A"]


@pytest.mark.parametrize("has_primary", [False, True])
def test_sink_close_failure_still_finalizes_trace(has_primary):
    class Trace:
        def __init__(self):
            self.final = None

        def close(self, **fields):
            self.final = fields

    class Sink:
        timeline_trace = Trace()

        def close(self):
            raise OSError("fixture close failure")

    sink = Sink()
    reports = []
    primary = RuntimeError("original failure") if has_primary else None
    if not has_primary:
        with pytest.raises(OSError, match="fixture close failure"):
            _close_sink(sink, primary, reports.append)
    else:
        _close_sink(sink, primary, reports.append)
        assert "cleanup_failed_after_primary_error" in reports
    assert sink.timeline_trace.final["validation"] == "sink_close_failed"


def test_media_sink_attempts_all_capture_file_closes_after_one_fails():
    class Handle:
        def __init__(self, fails):
            self.fails = fails
            self.was_closed = False

        def close(self):
            self.was_closed = True
            if self.fails:
                raise OSError("fixture close failure")

    sink = MediaSink(lambda _data: None)
    failed = Handle(True)
    later = Handle(False)
    sink.files = {"first": failed, "second": later}
    with pytest.raises(GridError, match="capture_close_failed"):
        sink.close()
    assert failed.was_closed and later.was_closed
    assert not sink.files
