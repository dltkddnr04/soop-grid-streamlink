# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 source.soop contributors
import json
import os

from soop_grid.avtrace import (
    FIRST_MEDIA_MESSAGES,
    MAX_TRACE_BYTES,
    MAX_TRACE_RECORDS,
    AVTimelineTrace,
)


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_avtrace_is_disabled_without_a_diagnostics_directory():
    trace = AVTimelineTrace(None)
    assert trace.file is None
    assert not trace.event("trace_started")


def test_avtrace_records_bounded_metadata_without_payload(tmp_path):
    trace = AVTimelineTrace(tmp_path)
    assert trace.file is not None
    assert os.stat(trace.path).st_mode & 0o777 == 0o600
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
