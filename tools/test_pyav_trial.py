# SPDX-License-Identifier: AGPL-3.0-only
import json
import subprocess
import time
import os
import pytest
from conftest import encoded_mmco5_poc0 as encoded_mmco5_poc0
from soop_grid.recovery import Continuity
from soop_grid.media import parse_media
from test_poc_type_e2e import generated_poc_streams as generated_poc_streams, _aus, _annexb, _run
from tools.pyav_trial import TrialSink
from tools.offline_media_soak import _body
from tools.verify_recording import scan_ts
from soop_grid.media import MediaSink
from soop_grid.protocol import Frame
from soop_grid.stream import validate_media_output


def data(src, k=0, delay=0):
    ff, probe, root, streams, audio = src
    s = streams[k]
    rows = json.loads(
        _run(
            probe,
            "-v",
            "error",
            "-f",
            "h264",
            "-show_frames",
            "-show_entries",
            "frame=coded_picture_number",
            "-of",
            "json",
            s["path"],
        )
    )["frames"]
    rank = {int(row["coded_picture_number"]): i for i, row in enumerate(rows)}
    lead = s["sps"]["max_reorder"]
    items = [
        (round(i * 1e7 / 30), "I" if i == 0 else "P", _annexb(g), round((rank[i] + lead - i) * 1e7 / 30))
        for i, g in enumerate(_aus(s["data"]))
    ]
    items.append((round(lead * 1e7 / 30) + delay, "A", audio, 0))
    return sorted(items)


def replay(items, cls, emit, n=1):
    s = cls(emit)
    try:
        continuity = Continuity({}, lambda _: None)
        for j in range(n):
            for i, (t, k, b, c) in enumerate(items):
                f = Frame(0xC748, _body(b, k, j * len(items) + i + 1, 50000000 + j * 10000000 + t, c))
                assert continuity.accept(parse_media(f.body))
                s.add(f)
                continuity.committed()
                if i == 6:
                    continuity.begin()
                    assert not continuity.accept(parse_media(f.body))
                    s.add(f, discard=True)
    finally:
        s.close()
    if cls is MediaSink:
        validate_media_output(s.stats)


@pytest.mark.parametrize("k", range(5))
def test_trial(generated_poc_streams, k, tmp_path):
    items = data(generated_poc_streams, k)
    results = []
    for cls in (MediaSink, TrialSink):
        p = tmp_path / (cls.__name__ + ".ts")
        p.write_bytes(read_trial(items, cls))
        results.append(verify(items, p, generated_poc_streams[0]))
        subprocess.run(
            [str(generated_poc_streams[0]), "-v", "error", "-xerror", "-i", str(p), "-f", "null", "-"],
            check=True,
        )
    assert results[0] == results[1]


def measure(args, paced=False):
    import psutil

    cls, items, seconds = args
    proc = psutil.Process()

    def sample():
        return [proc.memory_info().rss, proc.num_fds(), proc.num_threads()]

    before = sample()
    start = time.perf_counter()
    cpu = time.process_time()
    first = None
    size = 0
    peak = before[0]
    gap = last = 0

    def emit(b):
        nonlocal first, size, last, gap
        now = time.perf_counter() - start
        first = first or now
        gap = max(gap, now - last)
        last = now
        size += len(b)

    s = cls(emit)
    seq = 0
    for j in range(seconds):
        for t, k, b, c in items[j % 8]:
            if paced:
                time.sleep(max(0, start + j + t / 1e7 - time.perf_counter()))
            seq += 1
            s.add(Frame(0xC748, _body(b, k, seq, 50000000 + j * 10000000 + t, c)))
        peak = max(peak, sample()[0])
    stop = time.perf_counter()
    s.close()
    end = time.perf_counter()
    if cls is MediaSink:
        validate_media_output(s.stats)
    return [time.process_time() - cpu, end - start, first, gap, end - stop, size, before, peak, sample()]


@pytest.mark.skipif(not os.getenv("TRIAL_BENCH"), reason="explicit benchmark")
def test_bench(generated_poc_streams):
    from multiprocessing import get_context
    from soop_grid.aac import parse_adts

    base = data(generated_poc_streams, 2)
    audio = [bytes(f.data) for f in parse_adts(next(b for t, k, b, c in base if k == "A")).frames]
    items = [[row for row in base if row[1] != "A"] for _ in range(8)]
    for i in range(375):
        j, t = divmod(round(i * 1024 * 1e7 / 48000), 10000000)
        items[j].append((t, "A", audio[i % len(audio)], 0))
    for x in items:
        x.sort()
    if os.getenv("PACE"):
        with get_context("fork").Pool(2) as pool:
            print(pool.starmap(measure, [((cls, items, 600), True) for cls in (MediaSink, TrialSink)]))
        return
    for cls in (MediaSink, TrialSink):
        print("LONG", cls.__name__, measure((cls, items, 600)), flush=True)
    for count in (1, 4, 8, 12, 16):
        with get_context("fork").Pool(count) as pool:
            for iteration in range(4):
                for cls in (MediaSink, TrialSink):
                    begin = time.perf_counter()
                    rows = pool.map(measure, [(cls, items, 8)] * count, chunksize=1)
                    print(
                        json.dumps([count, iteration, cls.__name__, time.perf_counter() - begin, rows]),
                        flush=True,
                    )


def read_trial(items, cls):
    from types import SimpleNamespace
    from soop_grid.stream import SoopGridReader
    from soop_grid.bootstrap import Config

    def run(config, network, emit, report, stats):
        def write(b):
            emit(b)
            stats["stream_emit_bytes"] = stats.get("stream_emit_bytes", 0) + len(b)

        replay(items, cls, write)
        stats["stop_reason"] = "duration_limit"

    r = SoopGridReader(
        SimpleNamespace(buffer_size=188 * 8, timeout=3, config=Config("fixture_channel", "12345")), runner=run
    ).open()
    result = bytearray()
    try:
        while block := r.read(317):
            result.extend(block)
    finally:
        r.close()
    assert r.stats["reader_eof_observed"] == r.stats["stream_output_drain_complete"] == 1
    assert len(result) == r.buffer.accepted_bytes
    return result


def verify(items, p, ff):
    import av
    from soop_grid.mpegts import nals
    from soop_grid.aac import parse_adts
    from test_poc_type_e2e import _video_decode_hashes

    ts = scan_ts(p)
    assert ts["pat"] and ts["pmt"] and ts["pcr_samples"]
    assert not any(v for k, v in ts.items() if k.endswith(("_errors", "regressions")))
    assert ts["max_pcr_value_delta_seconds"] <= 0.1

    def coded(b):
        return [x for x in nals(b) if x[0] & 31 in (1, 5, 7, 8)]

    video = []
    audio = []
    with av.open(str(p)) as src:
        for pkt in src.demux():
            if not pkt.size:
                continue
            if pkt.stream.type == "video":
                video.append((pkt.dts, pkt.pts, coded(bytes(pkt))))
            else:
                audio.append((pkt.pts, bytes(pkt)))
    expected = [
        (90000 + round(t * 0.009), 90000 + round((t + c) * 0.009), coded(b))
        for t, k, b, c in items
        if k != "A"
    ]
    assert video == expected
    t, _, b, _ = next(x for x in items if x[1] == "A")
    a = parse_adts(b)
    assert [b for _, b in audio] == [bytes(f.data) for f in a.frames]
    assert all(
        abs(pts - 90000 - t * 0.009 - i * 1024 * 90000 / a.config.sample_rate) <= 2
        for i, (pts, _) in enumerate(audio)
    )
    hashes = _video_decode_hashes(ff, p)
    assert len(hashes) == 30
    return hashes


def test_edge(generated_poc_streams):
    from soop_grid.protocol import GridError

    items = data(generated_poc_streams, 2, 7000000)
    from soop_grid.aac import parse_adts

    t, _, b, _ = next(x for x in items if x[1] == "A")
    items = sorted(
        [x for x in items if x[1] != "A"]
        + [
            (t + round(i * 1024 * 1e7 / 48000), "A", bytes(f.data), 0)
            for i, f in enumerate(parse_adts(b).frames[:14])
        ]
    )
    # A missing prefix before join and silence at the source give identical observed packets.
    with pytest.raises(GridError, match="coverage_incomplete"):
        replay(items, MediaSink, lambda b: None)
    output = read_trial(items, TrialSink)
    import av
    import io

    with av.open(io.BytesIO(output)) as src:
        first = {}
        for pkt in src.demux():
            first.setdefault(pkt.stream.type, pkt.pts)
    assert first["audio"] - first["video"] == 63000


def test_corruption(generated_poc_streams):
    from soop_grid.protocol import GridError
    from soop_grid.mpegts import nals

    items = data(generated_poc_streams, 0)
    t, k, b, c = items[7]
    vcl = next(x for x in nals(b) if x[0] & 31 == 1)
    items[7] = (t, k, b.replace(vcl, bytes([vcl[0] | 128]) + vcl[1:]), c)
    with pytest.raises(GridError, match="h264_nal_header_invalid"):
        replay(items, MediaSink, lambda b: None)
    assert read_trial(items, TrialSink)


@pytest.mark.parametrize("rate", [44100, 48000])
def test_lead(generated_poc_streams, tmp_path, rate):
    from functools import partial

    ff = generated_poc_streams[0]
    b = _run(
        ff,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=sample_rate={rate}:duration=1",
        "-c:a",
        "aac",
        "-f",
        "adts",
        "-",
    )
    items = [(0, "A", b, 0)] + [
        (t + 100000, k, p, c) for t, k, p, c in data(generated_poc_streams, 2) if k != "A"
    ]
    for cls in [MediaSink, partial(TrialSink, rate=rate)]:
        p = tmp_path / "lead.ts"
        p.write_bytes(read_trial(items, cls))
        verify(items, p, ff)


def test_pcr_gap(generated_poc_streams, tmp_path):
    items = [
        (t + (2310000 - 333333 if k != "A" and t >= 333333 else 0), k, b, c)
        for t, k, b, c in data(generated_poc_streams, 2)
    ]
    for cls in (MediaSink, TrialSink):
        p = tmp_path / "gap.ts"
        p.write_bytes(read_trial(items, cls))
        gap = scan_ts(p)["max_pcr_value_delta_seconds"]
        print(cls.__name__, gap)
        assert (gap > 0.1) == (cls is TrialSink)


def test_grid_gap(generated_poc_streams):
    from soop_grid.protocol import GridError

    for cls in (MediaSink, TrialSink):
        s = cls(lambda b: None)
        try:
            continuity = Continuity({}, lambda _: None)
            with pytest.raises(GridError, match="frame_sequence_gap_or_reset"):
                for i, (t, k, b, c) in enumerate(data(generated_poc_streams, 2)[:3]):
                    f = Frame(0xC748, _body(b, k, i * 2 + 1, t + 50000000, c))
                    if continuity.accept(parse_media(f.body)):
                        s.add(f)
                        continuity.committed()
        finally:
            s.close()


@pytest.mark.parametrize("kind", [0, 1, 2])
def test_mmco(encoded_mmco5_poc0, tmp_path, kind):
    from poc_fixture import rewrite_type0_stream
    from test_poc_type_e2e import _video_decode_hashes
    from soop_grid.aac import parse_adts

    ff, _, source, _, video = encoded_mmco5_poc0
    if kind:
        video = rewrite_type0_stream(video, kind)
    items = [(round(i * 1e7 / 30), "I" if not i else "P", _annexb(g), 0) for i, g in enumerate(_aus(video))]
    audio = _run(
        ff,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=sample_rate=48000:duration=2",
        "-c:a",
        "aac",
        "-f",
        "adts",
        "-",
    )
    items += [
        (round(i * 1024 * 1e7 / 48000), "A", bytes(f.data), 0)
        for i, f in enumerate(parse_adts(audio).frames[:94])
    ]
    for cls in (MediaSink, TrialSink):
        path = tmp_path / "mmco.ts"
        path.write_bytes(read_trial(sorted(items), cls))
        hashes = _video_decode_hashes(ff, path)
        assert len(hashes) == 60 and hashes == _video_decode_hashes(ff, source)


def test_parser_limit(generated_poc_streams):
    import av
    from soop_grid.aac import parse_adts
    from soop_grid.protocol import GridError

    b = generated_poc_streams[-1][:-5]
    with pytest.raises(GridError):
        parse_adts(b)
    parser = av.CodecContext.create("aac", "r")
    packets = parser.parse(b) + parser.parse(None)
    assert b"".join(map(bytes, packets)) == b and not packets[-1].is_corrupt
    assert not parser.sample_rate and not packets[-1].duration


def test_wrap(generated_poc_streams, tmp_path):
    import av
    from fractions import Fraction

    items = data(generated_poc_streams, 2)
    p = tmp_path / "wrap.ts"
    shift = 2**33 - 45000
    with p.open("wb") as f:
        s = TrialSink(f.write)
        s.origin = -Fraction((shift - 90000) * 1000, 9)
        try:
            for i, (t, k, b, c) in enumerate(items):
                s.add(Frame(0xC748, _body(b, k, i + 1, t, c)))
        finally:
            s.close()
    with av.open(str(p)) as src:
        assert [pkt.dts % (2**33) for pkt in src.demux(video=0) if pkt.size] == [
            (shift + i * 3000) % (2**33) for i in range(30)
        ]
    assert not scan_ts(p)["pcr_regressions"]


def test_audio_change(generated_poc_streams):
    from soop_grid.protocol import GridError

    ff = generated_poc_streams[0]
    second = _run(
        ff,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=sample_rate=44100:duration=0.1",
        "-c:a",
        "aac",
        "-f",
        "adts",
        "-",
    )
    items = data(generated_poc_streams, 2) + [(9813333, "A", second, 0)]
    for cls in (MediaSink, TrialSink):
        with pytest.raises(GridError, match="config"):
            replay(items, cls, lambda _: None)


def test_changed_resolution(generated_poc_streams):
    from soop_grid.protocol import GridError

    ff = generated_poc_streams[0]
    b = _run(
        ff,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=640x360:rate=30",
        "-frames:v",
        "1",
        "-c:v",
        "libx264",
        "-bf",
        "0",
        "-f",
        "h264",
        "-",
    )
    items = data(generated_poc_streams, 2) + [(10000000, "I", b, 0)]
    with pytest.raises(GridError, match="parameter|sps|config"):
        replay(items, MediaSink, lambda _: None)
    assert read_trial(items, TrialSink)


@pytest.mark.parametrize(
    "opts",
    [
        "slices=4:bframes=0",
        "bframes=3:b-adapt=0:b-pyramid=normal",
        "nal-hrd=cbr:bframes=2",
        "force-cfr=0:bframes=0",
        "interlaced=1:tff=1:bframes=0",
    ],
)
def test_variants(generated_poc_streams, tmp_path, opts):
    import av
    from soop_grid.protocol import GridError
    from test_poc_type_e2e import _video_decode_hashes

    ff = generated_poc_streams[0]
    src = tmp_path / "input.ts"
    _run(
        ff,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x192:rate=30",
        "-frames:v",
        "30",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-b:v",
        "600k",
        "-maxrate",
        "600k",
        "-bufsize",
        "1200k",
        "-x264-params",
        opts,
        "-f",
        "mpegts",
        src,
    )
    with av.open(str(src)) as f:
        packets = [p for p in f.demux(video=0) if p.size]
    base = packets[0].dts
    items = [
        (
            round((p.dts - base) * 1e7 / 90000),
            "I" if p.is_keyframe else "P",
            bytes(p),
            round((p.pts - p.dts) * 1e7 / 90000),
        )
        for p in packets
    ]
    items.append((items[0][3], "A", generated_poc_streams[-1], 0))
    items.sort()
    hashes = _video_decode_hashes(ff, src)
    assert len(hashes) == 30
    for cls in [TrialSink, MediaSink]:
        dst = tmp_path / (cls.__name__ + ".ts")
        try:
            replay(items, cls, lambda _: None)
        except GridError as err:
            print(opts, cls.__name__, str(err))
            assert cls is MediaSink and "interlaced" in opts
            continue
        dst.write_bytes(read_trial(items, cls))
        assert verify(items, dst, ff) == hashes


def test_before_join_loss(generated_poc_streams):
    """An upstream loss before numbering cannot be inferred from the suffix."""
    from soop_grid.aac import parse_adts
    from soop_grid.protocol import GridError

    base = data(generated_poc_streams, 2)
    video = [x for x in base if x[1] != "A"]
    aus = parse_adts(next(x[2] for x in base if x[1] == "A")).frames
    sent = [(round(i * 1024 * 1e7 / 48000), "A", bytes(f.data), 0) for i, f in enumerate(aus)]
    late = sorted(video + sent[33:])
    lost = sorted(video + [a for a in sent if a[0] >= 7040000])
    assert late == lost
    for observed in (late, lost):
        with pytest.raises(GridError, match="coverage_incomplete"):
            replay(observed, MediaSink, lambda _: None)
    assert read_trial(late, TrialSink) == read_trial(lost, TrialSink)
    # Inside the observed interval the sample clock supplies independent evidence.
    for cls in (TrialSink, MediaSink):
        with pytest.raises(GridError, match="audio_chunk_clock_mismatch"):
            replay(sorted(video + sent[:15] + sent[17:]), cls, lambda _: None)


def test_cancel(generated_poc_streams):
    from soop_grid.stream import SoopGridReader
    from types import SimpleNamespace
    from soop_grid.bootstrap import Config

    items = data(generated_poc_streams)

    def runner(c, n, emit, report, stats):
        replay(items, TrialSink, emit)

    r = SoopGridReader(
        SimpleNamespace(config=Config("fixture_channel", "12345"), buffer_size=188, timeout=3), runner=runner
    ).open()
    r.close()
    assert not r.thread.is_alive()
    assert not r.stats["stream_output_drain_complete"]
