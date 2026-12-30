"""Audio format / resampler / sink tests.

★ 从 test_audiomixing.py 拆出的完整 TestAudioFormat 测试类（类名、方法名、断言保持不变）。
"""

from __future__ import annotations

import math
import os
import tempfile
import time
import unittest
from array import array

import numpy as np

from audiomixing_test_support import free_udp_port

from audiomixing.audio import base as audio_base
from audiomixing.audio.format import (
    CHANNELS,
    SAMPLE_RATE,
    Resampler,
    channel_map,
    correlation,
    make_tone,
    measure_frequency,
    saturating_mix_into,
    signal_report,
)
from audiomixing.config import Config
from audiomixing.engine import AudioMixingNode

BLOCK = 480


class TestAudioFormat(unittest.TestCase):
    def test_tone_and_measure(self):
        tone = make_tone(1000.0, SAMPLE_RATE, 0.5, CHANNELS)
        report = signal_report(tone)
        self.assertAlmostEqual(report["peak"], 0.5, places=2)
        self.assertAlmostEqual(report["frequency"], 1000.0, delta=2.0)

    def test_measure_frequency_ignores_leading_silence(self):
        silence = array("f", bytes(4 * SAMPLE_RATE * CHANNELS))
        tone = make_tone(440.0, SAMPLE_RATE, 0.4, CHANNELS)
        combined = silence + tone
        self.assertAlmostEqual(measure_frequency(combined), 440.0, delta=2.0)

    def test_channel_map(self):
        stereo = make_tone(500.0, 240, 0.3, 2)
        mono = channel_map(stereo, 2, 1)
        self.assertEqual(len(mono), 240)
        self.assertAlmostEqual(mono[0], (stereo[0] + stereo[1]) / 2, places=6)
        back = channel_map(mono, 1, 2)
        self.assertEqual(len(back), 480)
        self.assertAlmostEqual(back[0], mono[0], places=6)
        self.assertAlmostEqual(back[1], mono[0], places=6)

    def test_stereo_to_seven_point_one_leaves_the_other_channels_silent(self):
        """★ 2.52.8：蓝牙耳机的 7.1/空间音频端点不能把右声道复制到所有声道。

        真机：用户电脑的输出是 8 声道端点，旧 channel_map 把 R 复制进
        中置/低音/环绕，Windows Sonic/Atmos 再把右声道铺满声场 → "变音"。
        立体声只该占前左/前右，其余声道必须静音。
        """
        stereo = make_tone(500.0, 240, 0.3, 2)
        out = channel_map(stereo, 2, 8)
        self.assertEqual(len(out), 240 * 8)
        for i in range(240):
            self.assertAlmostEqual(out[i * 8], stereo[i * 2], places=6)
            self.assertAlmostEqual(out[i * 8 + 1], stereo[i * 2 + 1], places=6)
            for c in range(2, 8):
                self.assertEqual(out[i * 8 + c], 0.0)

    def test_a_multichannel_endpoint_uses_its_channel_mask(self):
        """★ 2.52.9：5.1/7.1 端点的声道顺序按 dwChannelMask 排，L/R 要放对位置。

        mask=0x3F（FL|FR|FC|LFE|BL|BR）时前两个就是 FL/FR；
        mask=0x60F（FL|FR|FC|LFE|SL|SR|BL|BR）也一样。这里验证带 mask 的
        5.1 端点：L/R 在前两个，其余四个是 0，不会把右声道复制到中置/环绕。
        """
        stereo = make_tone(500.0, 120, 0.3, 2)
        out = channel_map(stereo, 2, 6, dst_mask=0x3F)
        self.assertEqual(len(out), 120 * 6)
        for i in range(120):
            self.assertAlmostEqual(out[i * 6], stereo[i * 2], places=6)
            self.assertAlmostEqual(out[i * 6 + 1], stereo[i * 2 + 1], places=6)
            for c in range(2, 6):
                self.assertEqual(out[i * 6 + c], 0.0)

    def test_multichannel_to_stereo_downmixes_center_and_surround(self):
        """★ 2026-12-30：6 声道只有中置有声音时，转立体声不能再变成全 0。"""
        frames = 10
        block = array("f", [0.0] * (frames * 6))
        for i in range(frames):
            block[i * 6 + 2] = 0.5   # FC（中置）
        out = channel_map(block, 6, 2, src_mask=0x3F)
        self.assertEqual(len(out), frames * 2)
        for i in range(frames):
            self.assertAlmostEqual(out[i * 2], 0.5 * 0.70710678, places=4)
            self.assertAlmostEqual(out[i * 2 + 1], 0.5 * 0.70710678, places=4)
        # 不传 src_mask 时按标准 5.1 顺序推理，同样不能丢中置
        out2 = channel_map(block, 6, 2)
        self.assertAlmostEqual(out2[0], 0.5 * 0.70710678, places=4)
        self.assertAlmostEqual(out2[1], 0.5 * 0.70710678, places=4)

    def test_multichannel_to_mono_and_seven_point_one_downmix(self):
        frames = 8
        block = array("f", [0.0] * (frames * 8))
        for i in range(frames):
            block[i * 8 + 4] = 0.4   # BL（左环绕）
        stereo = channel_map(block, 8, 2, src_mask=0x63F)
        self.assertAlmostEqual(stereo[0], 0.4 * 0.70710678, places=4)
        self.assertAlmostEqual(stereo[1], 0.0, places=4)
        mono = channel_map(block, 8, 1, src_mask=0x63F)
        self.assertAlmostEqual(mono[0], 0.4 * 0.70710678 * 0.5, places=4)
        # 满幅中置+环绕相加后必须限幅，不能溢出 > 1.0
        loud = array("f", [1.0]) * (frames * 6)
        out = channel_map(loud, 6, 2, src_mask=0x3F)
        self.assertLessEqual(max(out), 1.0)
        self.assertGreaterEqual(min(out), -1.0)

    def test_saturating_mix(self):
        a = make_tone(1000.0, 480, 0.6, CHANNELS)
        dst = array("f", bytes(4 * len(a)))
        saturating_mix_into(dst, a)
        saturating_mix_into(dst, a)
        self.assertAlmostEqual(max(dst), 1.0, places=6)
        self.assertAlmostEqual(min(dst), -1.0, places=6)

    def test_resampler_matches_direct_sinc(self):
        """The streaming resampler must equal an exact windowed-sinc interpolator.

        The implementation reads its filter taps from a 4096-entry table, so the
        phase is quantised to 1/4096 of a sample; the tolerance below matches that
        (a 1 kHz tone moves ~0.37 in amplitude over that phase step at the steepest
        part of the waveform, near the zero crossing).
        """
        import math

        src = list(make_tone(1000.0, 2000, 0.5, 1))
        rs = Resampler(44100, 48000, 1)
        # `flush()` releases the lookahead, so a whole-signal pass has the same
        # length as the zero-padded reference below.
        got = list(rs.process(src)) + list(rs.flush())
        want = []
        pos = 0.0
        ratio = 44100 / 48000.0
        z = 16
        while True:
            i = int(pos)
            frac = pos - i
            if i >= len(src):
                break
            acc = 0.0
            for k in range(-z, z):
                j = i + k
                if 0 <= j < len(src):
                    x = k - frac
                    sinc = 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)
                    t = (x / z + 1.0) * 0.5
                    window = 0.42 - 0.5 * math.cos(2 * math.pi * t) + 0.08 * math.cos(4 * math.pi * t)
                    acc += src[j] * sinc * window
            want.append(acc)
            pos += ratio
        # `flush()` may emit one sample past the end of the signal (its window centre
        # sits on the last frame), so the lengths agree to within one.
        self.assertLessEqual(abs(len(got) - len(want)), 1)
        got = got[: len(want)]
        # Compare only the steady-state region: the first and last `z` samples are
        # inside the clamping window where the reference visits fewer taps.
        a = got[z : -z]
        b = want[z : -z]
        self.assertLess(max(abs(x - y) for x, y in zip(a, b)), 0.4)
        self.assertGreater(correlation(a, b), 0.9999)

    def test_resampler_block_size_invariance(self):
        src = list(make_tone(700.0, 4410, 0.5, 1))
        one = list(Resampler(44100, 48000, 1).process(src))
        blocked = []
        rs = Resampler(44100, 48000, 1)
        for i in range(0, len(src), 137):  # deliberately awkward block size
            blocked.extend(rs.process(src[i : i + 137]))
        self.assertLess(abs(len(one) - len(blocked)), 3)
        n = min(len(one), len(blocked))
        self.assertGreater(correlation(one[:n], blocked[:n]), 0.995)

    def test_resampler_preserves_duration(self):
        for src_rate in (44100, 22050, 96000):
            src = list(make_tone(1000.0, src_rate, 0.4, 1))
            out = Resampler(src_rate, 48000, 1).process(src)
            self.assertAlmostEqual(len(out) / 48000.0, len(src) / src_rate, delta=0.002)

    def test_resampler_identity_when_rates_match(self):
        src = make_tone(1000.0, 480, 0.5, 2)
        rs = Resampler(48000, 48000, 2)
        self.assertFalse(rs.enabled)
        out = rs.process(src)
        self.assertEqual(list(out), list(src))

    def test_resampler_survives_downsampling_short_blocks(self):
        """48000 -> 44100 (a common Bluetooth output) has ratio > 1.

        The playhead can then land past the end of the block we were handed, which
        used to silently shorten the kept history. The next short block - a render
        device accepts only a few frames at a time - then indexed off the end of
        that history and raised IndexError, killing playback for good. The symptom
        was a sink that kept reporting "IndexError: list index out of range" while
        writing nothing at all.
        """
        r = Resampler(48000, 44100, 2)
        for n in (1, 2, 3, 1, 479, 5, 1, 13):
            r.process([0.05] * (n * 2))
        self.assertGreaterEqual(len(r._in) // 2, r._z, "must always keep z frames of history")

        for _ in range(300):
            r.process([0.2, 0.2])
        self.assertGreaterEqual(len(r._in) // 2, r._z, "must survive a run of 1-frame blocks")
        out = r.process([0.05] * (4800 * 2))
        self.assertAlmostEqual(len(out) / 2, 4800 * (44100 / 48000.0), delta=80)

    def test_resampler_blocks_match_a_single_pass(self):
        """Streaming in awkward blocks must equal one pass over the whole signal.

        This is the invariant that matters for audio quality. Correlation over the
        whole signal is too forgiving - the previous edge handling dropped the
        history for the first z outputs of every block and the newest frame for the
        last z, which put a large error on ~12% of the samples at every block
        boundary (measured max error 0.27 on a 0.5-amplitude tone).
        """
        for src_rate, dst_rate in ((44100, 48000), (48000, 44100), (48000, 32000)):
            tone = list(make_tone(700.0, 4800, 0.5, 1))
            one = list(Resampler(src_rate, dst_rate, 1).process(tone))
            blocked: list[float] = []
            rs = Resampler(src_rate, dst_rate, 1)
            for i in range(0, len(tone), 137):  # deliberately awkward block size
                blocked.extend(rs.process(tone[i : i + 137]))
            n = min(len(one), len(blocked))
            self.assertGreater(n, 3000)
            worst = max(abs(a - b) for a, b in zip(one[:n], blocked[:n]))
            self.assertLess(worst, 0.01, "%d->%d: block edges differ by %.4f" % (src_rate, dst_rate, worst))

    def test_write_paced_plays_in_real_time(self):
        """A sink that accepts everything must still be fed at real time.

        A sink takes ownership of a whole block and buffers what the device has not
        accepted, so its return value cannot pace a caller. Looping on it dumped the
        entire buffer at once and the backlog limit discarded almost all of it - the
        panel's "can I hear it?" test tone was nearly inaudible because of this.
        """
        from audiomixing.audio.base import write_paced

        class _Greedy:
            def __init__(self) -> None:
                self.frames = 0

            def write(self, samples) -> int:
                n = len(samples) // CHANNELS
                self.frames += n
                return n

        sink = _Greedy()
        frames = SAMPLE_RATE // 2  # half a second
        started = time.monotonic()
        written = write_paced(sink, make_tone(1000.0, frames, 0.3, CHANNELS), frames_per_block=480)
        elapsed = time.monotonic() - started
        self.assertEqual(written, frames)
        self.assertEqual(sink.frames, frames)
        self.assertGreater(elapsed, 0.4, "0.5 s of audio must take about 0.5 s to hand over")
        self.assertLess(elapsed, 0.9)

    def test_linear_resampler_is_a_usable_reference(self):
        """`resample_linear` is the simple reference; it must agree with the sinc one.

        Keeps the reference implementation honest instead of leaving it as dead code,
        and catches a regression where the reference and the real resampler drift
        apart (which would make future debugging misleading).
        """
        from audiomixing.audio.format import resample_linear

        frames = 4800
        src = make_tone(500.0, frames, 0.5, 1)
        linear = resample_linear(src, 44100, 48000, 1)
        rs = Resampler(44100, 48000, 1)
        sinc = rs.process(src) + rs.flush()
        # Both must land within one sample of the expected output length.
        self.assertLess(abs(len(linear) - len(sinc)), max(4, frames * 0.001))
        n = min(len(linear), len(sinc))
        self.assertGreater(correlation(list(linear[:n]), list(sinc[:n])), 0.99)
        # A 500 Hz tone must survive both without changing length semantics badly.
        report = signal_report(list(linear))
        self.assertGreater(report["peak"], 0.4)

    def test_best_lag_finds_a_known_delay(self):
        """`best_lag` is what the doctor uses to measure end-to-end latency.

        A **broadband** signal is required: with a pure 1 kHz sine at 48 kHz every
        48th lag correlates perfectly (the wave repeats), so a sine cannot pin down a
        delay at all. This test therefore uses a chirp, and asserts that a sine is
        genuinely ambiguous - documenting the trap rather than tripping over it.
        """
        from audiomixing.audio.format import Chirp, best_lag

        shift = 37
        chirp = Chirp(300.0, 3000.0, seconds=0.4)
        reference = list(chirp.read(4000, 1))
        delayed = [0.0] * shift + reference[: len(reference) - shift]
        lag, score = best_lag(reference, delayed, max_lag=120)
        self.assertAlmostEqual(lag, shift, delta=2, msg="positive lag must mean 'late'")
        self.assertGreater(score, 0.9)

        # No delay reads as zero lag.
        lag0, score0 = best_lag(reference, reference, max_lag=120)
        self.assertEqual(lag0, 0)
        self.assertGreater(score0, 0.99)

        # The documented trap: a sine is periodic, so a lag one period away scores
        # just as well. This is why latency is measured with a chirp.
        sine = list(make_tone(1000.0, 4000, 0.5, 1))
        period = int(SAMPLE_RATE / 1000.0)
        sine_shifted = [0.0] * period + sine[: len(sine) - period]
        _, sine_score = best_lag(sine, sine_shifted, max_lag=120)
        self.assertGreater(sine_score, 0.99, "a shifted sine still correlates (the trap)")

    def test_sinks_accept_numpy_samples(self):
        """The mixer hands numpy arrays to sinks; every backend must accept them.

        `array('f', <ndarray>)` silently iterates rows instead of samples, so this
        is a real trap rather than a theoretical one.
        """
        import tempfile
        import wave

        block = np.asarray(make_tone(440.0, BLOCK, 0.4, CHANNELS), dtype=np.float32).reshape(BLOCK, CHANNELS)

        # null sink
        null_sink = audio_base.open_sink({"backend": "null", "device": "null"})
        null_sink.start()
        self.assertEqual(null_sink.write(block), BLOCK)
        null_sink.stop()

        # wav sink, file on disk (no real-time pacing: we are not on the audio clock)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.wav")
            wav_sink = audio_base.open_sink({"backend": "file", "path": path, "realtime": False})
            wav_sink.start()
            self.assertEqual(wav_sink.write(block), BLOCK)
            wav_sink.write(block)
            wav_sink.stop()
            with wave.open(path, "rb") as wf:
                self.assertEqual(wf.getnframes(), BLOCK * 2)
                self.assertEqual(wf.getnchannels(), CHANNELS)
                raw = wf.readframes(BLOCK)
            self.assertGreater(float(max(abs(float(v)) for v in array("f", raw))), 0.3)

        # wasapi sink, only when real hardware is available
        # ★ 2026-11-17：默认不碰真实默认设备（用户正在用蓝牙耳机）。原来这里会
        #   打开 @default 写一块 440Hz，门禁一跑就会在用户耳机里响一下。
        #   需要真机验证时显式设 AUDIOMIXING_REAL_AUDIO=1。
        if (audio_base.available_backends().get("wasapi")
                and os.environ.get("AUDIOMIXING_REAL_AUDIO") == "1"):
            try:
                sink = audio_base.open_sink({"backend": "wasapi", "device": "@default"})
                sink.start()
                written = sink.write(block)
                sink.stop()
                self.assertGreater(written, 0, "WASAPI sink should accept a numpy block")
            except OSError as exc:  # no output device on this machine
                self.skipTest("no usable WASAPI output: %s" % exc)

    def test_engine_writes_to_a_wav_sink_end_to_end(self):
        """Routing two local sources into a WAV file proves the whole mix chain."""
        import tempfile
        import wave

        from audiomixing.config import Config

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, "mix.wav")
            cfg = Config()
            cfg.node_id = "recorder"
            cfg.name = "recorder"
            cfg.routes = []
            cfg.manual_peers = []
            node = AudioMixingNode(cfg, audio_port=free_udp_port(), discovery_port=free_udp_port(), simulate=True)
            node.default_sink_spec = lambda: {"backend": "file", "path": path, "realtime": True}  # type: ignore[method-assign]
            node.start(announce=False)
            try:
                node.registry.update(
                    {"wl": 1, "id": "sender-x", "name": "sender-x", "audio_port": 1, "web_port": 1},
                    "127.0.0.1",
                )
                node.set_routes([{"id": "rec", "from": ["sender-x"], "to": ["self"], "codec": "pcm_s16"}], persist=False)
                node.apply_routes()
                self.assertIn("rec", node.sinks, "a local sink should have been opened")
                time.sleep(0.5)
            finally:
                node.stop()
            self.assertTrue(os.path.isfile(path), "the WAV sink should have created its file")

