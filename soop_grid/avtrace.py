# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 source.soop contributors
"""Bounded, opt-in A/V timeline trace containing metadata only."""

import json
import os
from pathlib import Path
import re
import threading
import time

MAX_TRACE_BYTES = 512 << 10
MAX_TRACE_RECORDS = 2048
FIRST_MEDIA_MESSAGES = 128
TIMELINE_SAMPLE_NS = 30_000_000_000
CONTROL_EVENTS = frozenset(
    "cache_request_sent cache_first_media_received live_push_transition_requested grid_live_resumed "
    "overlap_frame_verified first_new_frame_accepted recovery_started recovery_completed "
    "recovery_failed parent_failover_started parent_failover_succeeded parent_rediscovery_started "
    "parent_rediscovery_completed".split()
)
_SAFE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_SAFE_TEXT = re.compile(r"^[A-Za-z0-9_.-]{0,80}$")
_SAFE_FIELDS = frozenset(
    "schema limit_bytes receive_order sequence raw_timestamp media_kind payload_bytes arrival_monotonic_ns "
    "discarded startup_buffered startup_buffer_count pending_audio_count control_event frames bytes "
    "first_video_timestamp first_audio_timestamp audio_minus_video_timestamp timing_status idr poc poc_type "
    "dts_90k pts_90k slice_type sample_rate channels object_type access_units core_samples "
    "sample_clock_timestamp_100ns excluded_frames emitted_monotonic_ns video_first_monotonic_ns "
    "audio_first_monotonic_ns audio_minus_video_monotonic_ns first_video_pts_90k audio_first_pts_90k "
    "video_end_pts_90k audio_end_pts_90k start_offset_90k end_offset_90k coverage_delta_90k "
    "coverage_edge_90k span_status video_preroll_frames audio_pending_unoutput sequence_discontinuities "
    "missing_frames pending_access_units pending_frames pending_count pending_bytes buffered_frames "
    "buffered_bytes trace_truncated trace_records "
    "trace_bytes media_messages validation error_code".split()
)


class AVTimelineTrace:
    """Write bounded numeric A/V facts when a private diagnostics dir is enabled."""

    def __init__(self, diagnostics_dir):
        self.file = None
        self.path = None
        if diagnostics_dir is None:
            return
        self.started_ns = time.monotonic_ns()
        self.lock = threading.Lock()
        self.bytes_written = 0
        self.record_count = 0
        self.truncated = False
        self.media_message_count = 0
        self.last_sample_ns = {"A": self.started_ns, "V": self.started_ns}
        self.first_media = {}
        self.first_output_ns = {}
        directory = Path(diagnostics_dir)
        for suffix in range(1, 5):
            name = "av-timeline.jsonl" if suffix == 1 else f"av-timeline-attempt-{suffix}.jsonl"
            path = directory / name
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            except OSError:
                return
            try:
                self.file = os.fdopen(fd, "wb")
            except OSError:
                os.close(fd)
                return
            self.path = path
            self.event("trace_started", schema=1, limit_bytes=MAX_TRACE_BYTES)
            break

    @staticmethod
    def _safe_fields(fields):
        result = {}
        for key, value in fields.items():
            if not isinstance(key, str) or key not in _SAFE_FIELDS or not _SAFE_NAME.fullmatch(key):
                continue
            if type(value) is bool:
                result[key] = value
            elif type(value) is int and -(1 << 63) <= value < 1 << 64:
                result[key] = value
            elif isinstance(value, str) and _SAFE_TEXT.fullmatch(value):
                result[key] = value
        return result

    def event(self, event, *, _final_record=False, **fields):
        if self.file is None:
            return False
        if not isinstance(event, str) or not _SAFE_TEXT.fullmatch(event):
            return False
        now_ns = time.monotonic_ns()
        record = {
            "event": event,
            "elapsed_ns": max(0, now_ns - self.started_ns),
            **self._safe_fields(fields),
        }
        try:
            encoded = json.dumps(record, separators=(",", ":"), sort_keys=True).encode("ascii") + b"\n"
        except (TypeError, UnicodeEncodeError):
            return False
        with self.lock:
            if self.truncated and not _final_record:
                return False
            record_limit = MAX_TRACE_RECORDS if _final_record else MAX_TRACE_RECORDS - 1
            byte_limit = MAX_TRACE_BYTES if _final_record else MAX_TRACE_BYTES - 1024
            if self.record_count >= record_limit:
                self.truncated = True
                return False
            if self.bytes_written + len(encoded) > byte_limit:
                self.truncated = True
                return False
            try:
                self.file.write(encoded)
                self.bytes_written += len(encoded)
                self.record_count += 1
                return True
            except OSError:
                self.truncated = True
                return False

    def ingress(
        self,
        *,
        receive_order,
        sequence,
        raw_timestamp,
        kind,
        payload_bytes,
        arrival_ns,
        discarded,
        startup_buffered,
        startup_buffer_count,
        pending_audio_count,
    ):
        self.media_message_count += 1
        detail = self.media_message_count <= FIRST_MEDIA_MESSAGES
        if detail:
            self.first_media[receive_order] = {"arrival_monotonic_ns": arrival_ns}
            self.event(
                "av_message_received",
                receive_order=receive_order,
                sequence=sequence,
                raw_timestamp=raw_timestamp,
                media_kind=kind,
                payload_bytes=payload_bytes,
                arrival_monotonic_ns=arrival_ns,
                discarded=discarded,
                startup_buffered=startup_buffered,
                startup_buffer_count=startup_buffer_count,
                pending_audio_count=pending_audio_count,
            )
        return detail

    def mapped(self, *, receive_order, fields):
        metadata = self.first_media.get(receive_order)
        if metadata is None:
            return
        self.event("av_message_timing", receive_order=receive_order, **metadata, **fields)

    def emitted(self, *, receive_order, kind, pts, dts=None):
        metadata = self.first_media.pop(receive_order, None)
        if metadata is None:
            return
        now_ns = time.monotonic_ns()
        self.event(
            "av_message_emitted",
            receive_order=receive_order,
            media_kind=kind,
            pts_90k=pts,
            emitted_monotonic_ns=now_ns,
            **metadata,
            **({"dts_90k": dts} if dts is not None else {}),
        )
        if kind not in self.first_output_ns:
            self.first_output_ns[kind] = now_ns
            if "A" in self.first_output_ns and any(x in self.first_output_ns for x in ("I", "P", "B")):
                video_ns = min(self.first_output_ns[x] for x in ("I", "P", "B") if x in self.first_output_ns)
                audio_ns = self.first_output_ns["A"]
                self.event(
                    "first_av_output_pair",
                    video_first_monotonic_ns=video_ns,
                    audio_first_monotonic_ns=audio_ns,
                    audio_minus_video_monotonic_ns=audio_ns - video_ns,
                )

    def timeline_sample(
        self, *, receive_order, sequence, raw_timestamp, kind, arrival_ns, pts=None, dts=None
    ):
        track = "A" if kind == "A" else "V"
        if self.file is None or arrival_ns - self.last_sample_ns[track] < TIMELINE_SAMPLE_NS:
            return
        self.last_sample_ns[track] = arrival_ns
        fields = {
            "receive_order": receive_order,
            "sequence": sequence,
            "raw_timestamp": raw_timestamp,
            "media_kind": kind,
            "arrival_monotonic_ns": arrival_ns,
        }
        if pts is not None:
            fields["pts_90k"] = pts
        if dts is not None:
            fields["dts_90k"] = dts
        self.event("timeline_sample", **fields)

    def control(self, event):
        if event in CONTROL_EVENTS:
            self.event("transport_event", control_event=event)

    def close(self, **final_fields):
        if self.file is None:
            return
        self.event(
            "trace_final",
            _final_record=True,
            trace_truncated=self.truncated,
            trace_records=self.record_count,
            trace_bytes=self.bytes_written,
            media_messages=self.media_message_count,
            **final_fields,
        )
        with self.lock:
            try:
                self.file.flush()
                os.fsync(self.file.fileno())
            except OSError:
                pass
            try:
                self.file.close()
            except OSError:
                pass
            self.file = None
