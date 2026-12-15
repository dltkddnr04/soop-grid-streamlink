# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 source.soop contributors
from fractions import Fraction
from types import SimpleNamespace

import pytest

from soop_grid.media import MediaSink
from soop_grid.protocol import GridError
import soop_grid.stream as stream_module
from soop_grid.bootstrap import Config
from soop_grid.protocol import Network
from soop_grid.stream import receive, validate_media_output


def sink_with_timeline(
    video_count, audio_count, *, video_offset=0, audio_offset=0, extra_audio_samples=0, preroll=False
):
    output = MediaSink(lambda _data: None)
    if preroll:
        output.video_clock.preroll_frames = 30
        output.video_clock.preroll_timestamp = 0
        output.video_clock.origin_dts = 0
        output.first_discarded_vcl_timestamp = 0
        output.last_discarded_vcl_timestamp = 9833333
        output.first_output_video_dts = video_offset
    output.audio_config = SimpleNamespace(sample_rate=48000)
    for index in range(video_count):
        output._record_output(
            b"T" * 188,
            video=(b"same-picture-bytes", {"pts": video_offset + index * 3000, "decoder_prefix": b""}),
        )
    for index in range(audio_count):
        pts = Fraction(audio_offset, 1) + Fraction(index * 1024 * 90000, 48000)
        output._record_output(
            b"T" * 188,
            audio=[(b"aac", 1, 1024, pts)],
        )
    if extra_audio_samples:
        pts = Fraction(audio_offset, 1) + Fraction(audio_count * 1024 * 90000, 48000)
        output._record_output(
            b"T" * 188,
            audio=[(b"large-aac-bundle", 1, extra_audio_samples, pts)],
        )
    output.close()
    return output.stats


def test_explained_preroll_preserves_leading_audio_without_hiding_end_gap():
    facts = sink_with_timeline(30, 94, video_offset=180000, audio_offset=90000, preroll=True)
    assert facts["av_track_span_status"] == "consistent"
    assert facts["av_start_preroll_explained"] == 1
    validate_media_output(facts)
    missing_end = sink_with_timeline(10, 94, video_offset=180000, audio_offset=90000, preroll=True)
    assert missing_end["av_track_span_status"] == "incomplete"


def test_unexplained_leading_audio_does_not_become_preroll():
    facts = sink_with_timeline(30, 94, video_offset=180000, audio_offset=90000)
    assert facts["av_track_span_status"] == "incomplete"


def test_track_span_check_uses_clock_progress_not_payload_identity():
    # This is an arithmetic unit test (not an AAC/H.264 parser test): repeated
    # payload bytes must not affect the independently supplied track clocks.
    facts = sink_with_timeline(video_count=30, audio_count=47)
    assert facts["av_track_span_status"] == "consistent"
    validate_media_output(facts)


@pytest.mark.parametrize(
    ("video_count", "audio_count"),
    [(10, 47), (30, 10)],
    ids=["video-stops-while-audio-progresses", "audio-stops-while-video-progresses"],
)
def test_track_stall_during_other_track_progress_is_not_complete(video_count, audio_count):
    facts = sink_with_timeline(video_count, audio_count)
    assert facts["av_track_span_status"] == "incomplete"
    with pytest.raises(GridError, match="media_track_coverage_incomplete"):
        validate_media_output(facts)


def test_a_single_video_picture_is_not_enough_to_claim_track_coverage():
    facts = sink_with_timeline(video_count=1, audio_count=47)
    assert facts["av_track_span_status"] == "unverified"
    with pytest.raises(GridError, match="media_track_coverage_unverified"):
        validate_media_output(facts)


def test_missing_audio_cannot_be_accepted_as_complete_video_recording():
    facts = sink_with_timeline(video_count=30, audio_count=0)
    assert facts["av_track_span_status"] == "incomplete"
    with pytest.raises(GridError, match="no_playable_grid_audio"):
        validate_media_output(facts)


def test_receive_checks_media_coverage_after_sink_final_drain(monkeypatch):
    closed = []
    session = SimpleNamespace(
        center=object(),
        bno=12345,
        clear_gateway_auth=lambda: None,
        clear=lambda: None,
    )
    credentials = SimpleNamespace(clear=lambda: None)

    class Sink:
        def __init__(self, *args, **kwargs):
            self.stats = {}

        def close(self):
            closed.append(True)
            self.stats.update(
                video_output_frames=10,
                audio_output_access_units=10,
                av_track_span_status="incomplete",
            )

    monkeypatch.setattr(stream_module, "bootstrap", lambda *a, **k: session)
    monkeypatch.setattr(stream_module, "obtain_certificate", lambda *a: credentials)
    monkeypatch.setattr(stream_module, "discover_parent", lambda *a, **k: ([], 1))
    monkeypatch.setattr(stream_module, "MediaSink", Sink)
    monkeypatch.setattr(stream_module, "receive_media", lambda *a, **k: None)
    with pytest.raises(GridError, match="media_track_coverage_incomplete"):
        receive(Config("fixture_channel", "12345"), Network(), lambda _x: None, lambda _x: None, {})
    assert closed


def test_equal_length_but_disjoint_track_windows_are_not_consistent():
    facts = sink_with_timeline(video_count=30, audio_count=47, audio_offset=10 * 90000)
    assert facts["av_track_span_status"] == "incomplete"
    with pytest.raises(GridError, match="media_track_coverage_incomplete"):
        validate_media_output(facts)


def test_equal_length_overlapping_tracks_with_unexplained_start_shift_fail():
    facts = sink_with_timeline(video_count=30, audio_count=47, audio_offset=45000)
    assert facts["av_track_span_status"] == "incomplete"
    with pytest.raises(GridError, match="media_track_coverage_incomplete"):
        validate_media_output(facts)


def test_one_oversized_aac_bundle_cannot_hide_a_track_span_gap():
    facts = sink_with_timeline(video_count=30, audio_count=47, extra_audio_samples=48000 * 10)
    assert facts["audio_output_last_packet_duration_90k"] == 900000
    assert facts["av_output_coverage_edge_90k"] < 900000
    assert facts["av_track_span_status"] == "incomplete"
    with pytest.raises(GridError, match="media_track_coverage_incomplete"):
        validate_media_output(facts)


@pytest.mark.parametrize("group", [1, 2, 11, 33, 66])
@pytest.mark.parametrize("delay", [0, 33])
def test_coverage_independent_of_aac_group_size(group, delay):
    sink = MediaSink(lambda _: None)
    sink.audio_config = SimpleNamespace(sample_rate=48000)
    for i in range(42):
        sink._record_output(b"T" * 188, video=(b"v", {"pts": i * 3000, "decoder_prefix": b""}))
    for i in range(delay, 66, group):
        units = min(group, 66 - i)
        sink._record_output(b"T" * 188, audio=[(b"a", units, units * 1024, Fraction(i * 1920))])
    sink.close()
    assert sink.stats["av_track_span_status"] == ("incomplete" if delay else "consistent")


def test_grid_rescale_matches_fraction_for_signed_ties_and_large_timestamps():
    from soop_grid.h264clock import H264Clock

    for base in (0, 2**33, 2**63, -(2**63)):
        for value in range(base - 1000, base + 1001):
            assert H264Clock._rescale(value) == round(Fraction(value * 90000, 10000000))


@pytest.mark.parametrize("groups,expected", [(8, "consistent"), (7, "incomplete")])
def test_capture_cut_between_half_second_grid_audio_messages(groups, expected):
    # 4.33s video. A duration cut can leave 0.234s of video after the
    # last whole 512ms message, but a missing additional message must fail.
    sink = MediaSink(lambda _: None)
    sink.audio_config = SimpleNamespace(sample_rate=48000)
    for i in range(130):
        sink._record_output(b"T" * 188, video=(b"v", {"pts": i * 3000, "decoder_prefix": b""}))
    for i in range(groups):
        sink._record_output(b"T" * 188, audio=[(b"a", 24, 24576, Fraction(i * 46080))])
    sink.close()
    assert sink.stats["av_track_span_status"] == expected
