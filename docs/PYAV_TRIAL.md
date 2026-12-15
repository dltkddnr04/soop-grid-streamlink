# PyAV offline replacement trial

Decision **NO-GO for production replacement**. Baseline main af2b7d8426373c5ce765da86bcd45a9a0fcf780f, bundle 6ad54aa56f48ead798952103d578e950dba7c22535ab11c8db18a9a0c711f19c.
Only explicitly running the experiment loads PyAV. No live mode, installation dependency or bundle change.

## Reproduction

Linux x86-64, four CPUs available, CPython 3.12. Use an isolated environment with Streamlink 8.6.2, av==19.1.0, psutil, pytest and Ruff. Set SOOP_TEST_FFMPEG to FFmpeg 9.0.2 (imageio-ffmpeg 0.8.2 binary), SOOP_TEST_FFPROBE to a probe supporting coded_picture_number on raw AVC (ffmpeg-binaries 1.1.0). Use the binary directly. Its legacy CLI wrapper returned zero without producing frame hashes on trial TS and the legacy static probe crashed on TS here. For the existing suite use a recent BtbN FFprobe for TS and the legacy probe for raw .h264 and coded_picture_number. No probe output was edited.

```sh
export PYTHONPATH=.:tests
python -m pytest -q tools/test_pyav_trial.py
TRIAL_BENCH=1 python -m pytest -qs tools/test_pyav_trial.py -k bench
PACE=1 TRIAL_BENCH=1 python -m pytest -qs tools/test_pyav_trial.py -k bench
```

Benchmark uses Linux fork. Output rows contain CPU seconds, wall seconds, first write, maximum write interval, close time, bytes, initial [RSS bytes, FD, threads], maximum sampled RSS and final sample. Batch records add worker count, iteration, backend and elapsed time. PYAV_BENCH.csv summarizes each original batch including warmup 0. The 48 kHz run preceded an explicit check against the selected rate. Test harness continuity checks are outside the timed sink loop.

## Responsibility and evidence

|Code|Decision|Boundary|
|---|---|---|
|h264clock.py (1379 lines) RBSP, Exp-Golomb, SPS/PPS, slice, VUI, SEI/HRD|RETAIN|CodecContext.parse splits buffered packets. The tested H.264 context exposes parse but no public POC, DPB, SPS or MMCO state. Invalid forbidden_zero_bit and a changed resolution both passed through the trial. Existing checks reject both.|
|POC 0/1/2, reference marking, frame_num, DPB, MMCO5|RETAIN|Explicit composition suffices to mux, but cannot independently check display order, permitted reference transitions, reorder limits or quality. Successful decoding of test files is not an equivalent admission policy.|
|aac.py (145 lines) ADTS|RETAIN|Flush of an AAC parser fed a bundle shortened by five bytes returned the truncated last packet without is_corrupt. Rate and duration were zero. Reuse parse_adts for framing, raw blocks and config. Trial only accepts one block per frame with known rate.|
|AAC and video clock|RETAIN|100 ns Grid values rescaled independently to 90 kHz with rational rounding and one second origin bias. AAC advances 1024 samples within each bundle. Trial checks adjacent bundle error only, lacks cumulative drift and overlap policy. First arrival is the origin in the trial.|
|mpegts.py (293 lines) PES/TS/CC, PSI and CRC|REDUCE|libavformat can own packetization and interleaving. add_mux_stream avoids encoders. Copy timestamps, flush writes, 100 ms interleave setting. This is not a hard memory or latency cap.|
|PCR scheduling|RETAIN|231 ms video gap yielded 231 ms between PCRs versus 100 ms with production. 33-bit synthetic clock crossing passed. No T-STD simulation or real-time delivery guarantee.|
|media.py (943 lines) startup, preroll, coverage and accounting|RETAIN|Parsing Grid headers, deciding boundaries, hashing, diagnostics and committing output remain application policy. Delayed mux writes need explicit handling before recovery commits.|
|avtrace.py (235), stream.py (708)|RETAIN|Opt-in arrival/output evidence, auth and session orchestration, retry, quality/fallback, StreamIO error and shutdown contract stay outside FFmpeg.|

No complete module can be deleted today. The 69-line trial substitutes only a subset of the 2760 lines in the first four media modules. The 293-line mux is an upper bound on the next replacement target before adapter costs. A public C binding for libavformat would still need a Grid clock and validation policy. A separate codec parser would need equivalent negative controls before adoption. Neither extra binding was tested.

## Differential results

The harness feeds synthetic Grid frames containing actual compressed AUs through Continuity (including replayed anchor), selectable sink, bounded SoopGridReader and partial reads. It checks duplicate exclusion, gap rejection, cancellation and drain. No real Parent, rediscovery or live Cache handshake in this adapter. Generated kind labels simplify noninitial video to P. The actual slice bytes and presentation order drive the comparison.

Five progressive fixtures including type 1 variants, x264 multi-slice, B-pyramid, CBR HRD and force-cfr=0 settings passed. Encoder options alone do not establish every optional syntax bit. Interlaced x264 output matched 30 decoded source hashes with the trial, production rejected h264_interlaced_unsupported. Three MMCO5 cases matched 60 decoded hashes each. The main vectors check ordered VCL and SPS/PPS, full ADTS bytes, video PTS/DTS, audio PTS within two ticks, TS scanner errors including CC and PSI CRC, and independent decoded video hashes. AUD and SEI were excluded from byte comparisons. One 46-frame bundle became 46 audio PES instead of one. Audio decoded in full on the five core cases. No PCM hash or universal decoder conformance claim.

A 700 ms video lead with small AAC groups failed coverage and survived the trial at exactly 63000 ticks. One large AAC group instead passed the baseline due to the group-dependent edge. Two histories (late start and 33 omitted upstream AUs before numbering) have identical 704 ms suffix observations. Removing two internal AUs with continuous numbering triggered audio_chunk_clock_mismatch in both. Track boundary evidence must remain distinct from interior continuity. No conclusion on the original Cinety broadcast.

The offline negative controls rule out live promotion. No broadcast access or recording attempted. Production checks remain authoritative.

## Deployment

Installed Linux wheel occupied about 107 MiB including av.libs (105 MiB), libavcodec 63.24.100, libavformat 63.16.100, libavutil 61.19.100. [PyPI metadata](https://pypi.org/project/av/19.1.0/) lists CPython 3.12+ abi3 wheels for Linux, Windows and macOS on x86-64 and ARM64. Only Linux x86-64 ran. This version excludes current Python 3.10/3.11 users. A single Python file can import a separately installed wheel but cannot provide the native dependencies itself. PyAV metadata lists BSD-3-Clause. Before redistributing binaries audit the exact linked libraries and [FFmpeg licensing](https://ffmpeg.org/legal.html). No binaries distributed.

## Measurements

Eight seconds per worker, same repeating 30 fps low-delay fixture and 48 kHz ADTS, one warmup then three medians. Each pair is baseline / trial. Forked workers share imported libraries. CPU is summed worker process time, wall includes dispatch. RSS snapshots once per media second cannot isolate library overhead.

|Workers|CPU s|Wall s|
|---|---|---|
|1|0.0741 / 0.0233|0.0754 / 0.0244|
|4|0.3045 / 0.0975|0.1287 / 0.0469|
|8|0.6304 / 0.1954|0.2119 / 0.0765|
|12|0.9709 / 0.2982|0.3243 / 0.1113|
|16|1.3050 / 0.4042|0.4298 / 0.1437|

Accelerated 600 media seconds used 5.705 / 1.760 CPU seconds, 5.728 / 1.761 wall seconds and emitted 68,469,600 / 70,838,400 bytes to counting callbacks. Sampled peak RSS 66,760,704 / 67,653,632 bytes. These savings include omitted checks. No production-equivalent speedup established. The benchmark omits network, disk and consumer stalls. The short correctness harness uses a 1504-byte buffer and 317-byte reads.

### Final rerun

The complete explicit trial including accelerated measurement passed 26 tests. The existing unmodified source suite passed 995 and bundled suite 986 using the split probes and loopback access. Initial restricted runs failed 16 socket tests and four static probe tests per suite. Using only the newer probe instead caused 13 failures per suite including the missing raw coded picture index. Ruff lint, formatting, compileall and bundle check passed.

PYAV_FINAL.csv records the final rerun after rate validation. Median summed process CPU seconds for 1/4/8/12/16 tasks were 0.0750/0.3089/0.6373/0.9558/1.2768 and 0.0238/0.0984/0.2016/0.3041/0.3978 respectively. At 16 workers wall times were 0.4211 and 0.1416 seconds for 128 media seconds. The final 600-second accelerated replay used 5.7555 vs 1.7985 CPU seconds and 5.8804 vs 1.8009 wall seconds. Peak sampled RSS was 75,530,240 bytes for both in the shared process. The first output callback occurred after 0.787 vs 0.364 ms. These are callback timings, not player latency or proof of T-STD compliance.

### Paced control

Two concurrent workers replayed 600 media seconds each (599.979 s first-to-close because the final audio packet starts before the endpoint). This was the initial 48 kHz version, before adding the rate check. No socket or file sink. Raw measure rows below in baseline, trial order. FD and thread endpoints were unchanged. RSS rose by 0.86 and 3.04 MiB respectively. Two endpoints and sampled maxima do not prove leak freedom. No host-wide CPU or socket trend was measured.

```
[[12.726717624, 599.9793796669692, 0.0022499263286590576, 0.05733078718185425, 0.0001288028433918953, 68469600, [45289472, 13, 1], 46129152, [46194688, 13, 1]], [7.048805129, 599.9794246070087, 0.0023251348175108433, 0.05682240705937147, 9.912298992276192e-05, 70838400, [45289472, 15, 1], 48275456, [48472064, 15, 1]]]
```
