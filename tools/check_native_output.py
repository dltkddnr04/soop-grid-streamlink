# SPDX-License-Identifier: AGPL-3.0-only
"""Linux offline Streamlink CLI output checks with a real bundle and local Grid frames."""

import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import hashlib
from streamlink import Streamlink
from streamlink_cli.output.file import FileOutput
from streamlink_cli.streamrunner import StreamRunner
from benchmark_native import generate


def check():
    spec = importlib.util.spec_from_file_location("native_trial", Path("dist/soop_grid.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    frames = generate()

    def run(config, network, emit, report, stats):
        sink = module._sg_media_MediaSink(emit, synchronize_startup=True)
        try:
            for frame in frames:
                sink.add(frame)
        finally:
            sink.close()
        module._sg_stream_validate_media_output(sink.stats)
        stats.update(sink.stats)
        stats["stop_reason"] = "duration_limit"

    session = Streamlink()
    session.set_option("ringbuffer-size", 188 * 32)

    def exercise(output, fail):
        grid = module._sg_stream_SoopGridStream(
            session, module._sg_bootstrap_Config("fixture_channel", "12345")
        )
        reader = module._sg_stream_SoopGridReader(grid, runner=run).open()
        output.open()
        try:
            StreamRunner(reader, output).run(reader.read(8192))
        except OSError as err:
            if not fail or not isinstance(err.__cause__, OSError) or err.__cause__.errno != fail:
                raise
        else:
            assert not fail
        finally:
            output.close()
        assert reader.closed and not reader.thread.is_alive()
        assert reader.stats["stream_output_drain_complete"] == int(not fail)

    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "out.ts"
        exercise(FileOutput(filename=path), 0)
        print(hashlib.sha256(path.read_bytes()).hexdigest())
    import errno

    exercise(FileOutput(fd=open("/dev/full", "wb", buffering=0)), errno.ENOSPC)
    r, w = os.pipe()
    os.close(r)
    exercise(FileOutput(fd=os.fdopen(w, "wb", buffering=0)), errno.EPIPE)


if __name__ == "__main__":
    check()
