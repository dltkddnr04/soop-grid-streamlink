# SPDX-License-Identifier: AGPL-3.0-only
"""Offline experiment only. No codec validation or production fallback."""

from fractions import Fraction
import av
from soop_grid.media import parse_media
from soop_grid.aac import parse_adts
from soop_grid.protocol import GridError


class TrialSink:
    def __init__(self, emit, rate=48000):
        self.emit = emit
        self.rate = rate
        self.stats = {}
        self.origin = self.last = self.audio = self.previous = None
        self.output = av.open(
            self,
            mode="w",
            format="mpegts",
            buffer_size=188 * 32,
            options={"mpegts_copyts": "1", "flush_packets": "1", "max_interleave_delta": "100000"},
        )
        self.video = self.output.add_mux_stream("h264")
        self.sound = self.output.add_mux_stream("aac", rate=rate)

    def write(self, data):
        self.emit(data)
        return len(data)

    def packet(self, stream, data, dts, offset=0, key=False):
        p = av.Packet(data)
        p.stream = stream
        p.time_base = Fraction(1, 90000)
        p.dts = 90000 + round((dts - self.origin) * Fraction(9, 1000))
        p.pts = 90000 + round((dts + offset - self.origin) * Fraction(9, 1000))
        p.is_keyframe = key
        self.output.mux(p)

    def add(self, frame, discard=False):
        c = parse_media(frame.body)
        if discard:
            return c
        if self.last is not None and c.frame != self.last + 1:
            raise GridError("sequence_gap")
        self.last = c.frame
        if self.origin is None:
            self.origin = c.timestamp
        if c.kind != "A":
            self.packet(self.video, c.payload, c.timestamp, c.composition_offset_raw, c.kind == "I")
        else:
            a = parse_adts(c.payload)
            if self.rate != a.config.sample_rate or (self.audio and self.audio != a.config):
                raise GridError("audio_config_change")
            self.audio = a.config
            step = Fraction(10240000000, a.config.sample_rate)
            if self.previous is not None and abs(c.timestamp - self.previous) >= step:
                raise GridError("audio_chunk_clock_mismatch")
            t = c.timestamp
            for f in a.frames:
                if f.raw_data_blocks != 1:
                    raise GridError("aac_blocks")
                self.packet(self.sound, bytes(f.data), t)
                t += step
            self.previous = t
        return c

    def close(self):
        self.output.close()
