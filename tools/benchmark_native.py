# SPDX-License-Identifier: AGPL-3.0-only
"""Linux fork benchmark. Run with PYTHONPATH=. and SOOP_TEST_FFMPEG set."""

import cProfile
import hashlib
import multiprocessing
import os
import resource
import statistics
import subprocess
import time
from tools.offline_media_soak import _access_units, _body
from soop_grid.media import MediaSink, parse_media
from soop_grid.protocol import Frame
from soop_grid.recovery import Continuity
from soop_grid.aac import parse_adts
from soop_grid.stream import validate_media_output


def generate():
    def encode(*args):
        return subprocess.check_output(
            [os.environ["SOOP_TEST_FFMPEG"], "-v", "error", "-f", "lavfi", "-i", *args, "-"]
        )

    v = encode(
        "testsrc2=size=1920x1080:rate=60:duration=1",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-preset",
        "ultrafast",
        "-b:v",
        "8M",
        "-x264-params",
        "aud=1",
        "-f",
        "h264",
    )
    a = encode("sine=sample_rate=48000:duration=8", "-c:a", "aac", "-f", "adts")
    aus = _access_units(v, 60)
    rows = [(round(i * 1e7 / 60), "P" if i % 60 else "I", aus[i % 60]) for i in range(480)]
    rows.extend(
        (round(i * 1024 * 1e7 / 48000), "A", bytes(f.data)) for i, f in enumerate(parse_adts(a).frames[:375])
    )
    return [Frame(0xC748, _body(b, k, i + 1, t + 50000000)) for i, (t, k, b) in enumerate(sorted(rows))]


def run(_):
    start = time.perf_counter()
    cpu = time.process_time()
    h = hashlib.sha256()
    first = None

    def emit(b):
        nonlocal first
        if first is None:
            first = time.perf_counter() - start
        h.update(b)

    sink = MediaSink(emit, synchronize_startup=True)
    seq = Continuity({}, lambda _: None)
    for frame in frames:
        if seq.accept(parse_media(frame.body)):
            sink.add(frame)
            seq.committed()
    sink.close()
    validate_media_output(sink.stats)
    return time.process_time() - cpu, first, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, h.hexdigest()


def buffered(_):
    from types import SimpleNamespace
    from soop_grid.bootstrap import Config
    from soop_grid.stream import SoopGridReader

    start = time.perf_counter()
    cpu = time.process_time()
    digest = hashlib.sha256()

    def runner(config, network, emit, report, stats):
        sink = MediaSink(emit, synchronize_startup=True)
        continuity = Continuity({}, lambda _: None)
        for frame in frames:
            if continuity.accept(parse_media(frame.body)):
                sink.add(frame)
                continuity.committed()
        sink.close()
        validate_media_output(sink.stats)
        stats.update(sink.stats)
        stats["stop_reason"] = "duration_limit"

    stream = SimpleNamespace(config=Config("fixture_channel", "12345"), buffer_size=188 * 128, timeout=10)
    reader = SoopGridReader(stream, runner=runner).open()
    first = time.perf_counter() - start
    target = bytearray(8192)
    try:
        while n := reader.readinto(target):
            digest.update(memoryview(target)[:n])
            time.sleep(0.0001)
    finally:
        reader.close()
    assert reader.stats["stream_output_drain_complete"]
    return (
        time.process_time() - cpu,
        first,
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        digest.hexdigest(),
        reader.buffer.peak_bytes,
    )


if __name__ == "__main__":
    frames = generate()
    print(hashlib.sha256(b"".join(f.body for f in frames)).hexdigest(), run(None), flush=True)
    task = buffered if os.getenv("SLOW_READER") else run
    expected = run(None)[-1]
    cProfile.run("task(None)", sort="time")
    for n in [1, 4, 8, 12, 16]:
        with multiprocessing.get_context("fork").Pool(n) as pool:
            samples = []
            for i in range(4):
                t = time.perf_counter()
                rows = pool.map(task, range(n), chunksize=1)
                assert all(row[3] == expected for row in rows)
                if task is buffered:
                    print("peak buffer", max(row[4] for row in rows))
                if i:
                    samples.append(
                        [
                            sum(x[0] for x in rows),
                            time.perf_counter() - t,
                            max(x[2] for x in rows),
                            statistics.median(x[1] for x in rows),
                        ]
                    )
            print("batch", n, *map(statistics.median, zip(*samples, strict=True)), flush=True)
