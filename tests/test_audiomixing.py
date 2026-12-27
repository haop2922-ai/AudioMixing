"""Audio Mixing test suite (stdlib unittest, no extra dependencies).

    python -m unittest discover -s tests -v
    python tests/test_audiomixing.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from array import array
from unittest import mock

# ★ 测试公共沙箱/helper 已抽到 audiomixing_test_support.py（不直接被 discover 收集）；
#   必须在导入 numpy/audiomixing 之前导入，先设置好临时 AUDIOMIXING_HOME。
from audiomixing_test_support import ROOT, _mkdtemp, free_udp_port  # noqa: E402

import numpy as np  # noqa: E402

from audiomixing import proto  # noqa: E402
from audiomixing.config import Config  # noqa: E402
from audiomixing.audio import base as audio_base  # noqa: E402
from audiomixing.audio.format import (  # noqa: E402
    CHANNELS,
    SAMPLE_RATE,
    Resampler,
    channel_map,
    correlation,
    make_tone,
    measure_frequency,
    rms,
    saturating_mix_into,
    signal_report,
)
from audiomixing.engine import SinkEngine, AudioMixingNode  # noqa: E402

from audiomixing.net.discovery import BeaconService, DiscoveryRegistry, build_beacon  # noqa: E402
from audiomixing.net.rtpaudio import JitterBuffer, Receiver, SenderSession, StreamInfo, stable_ssrc  # noqa: E402

BLOCK = 480


class ToneSource:
    """Deterministic in-memory source: `blocks` packets of a sine, paced in time."""

    name = "test-tone"
    sample_rate = SAMPLE_RATE
    channels = CHANNELS

    # 作者：haop2922（HWHHYN）
    def __init__(self, freq: float = 1000.0, blocks: int = 200, pace: float = 0.0, gain: float = 0.35) -> None:
        self.freq = freq
        self.blocks = blocks
        self.pace = pace
        self.gain = gain
        self.i = 0
        self.eof = False

    def start(self) -> None:
        pass

    def read(self):
        if self.i >= self.blocks:
            self.eof = True
            return []
        self.i += 1
        if self.pace:
            time.sleep(self.pace)
        return make_tone(self.freq, BLOCK, self.gain, CHANNELS)

    def stop(self) -> None:
        pass


# --------------------------------------------------------------------------
# protocol
# --------------------------------------------------------------------------

class TestProtocol(unittest.TestCase):
    def test_header_layout_is_stable(self):
        self.assertEqual(proto.HEADER_SIZE, 28)
        self.assertEqual(proto.HEADER.format, "<HBBBBHIIQhH")

    def test_round_trip(self):
        pkt = proto.Packet(
            type=proto.T_AUDIO,
            payload=b"\x00\x01\x02\x03",
            codec=proto.CODEC_PCM_S16,
            seq=4321,
            ssrc=0xDEADBEEF & 0x7FFFFFFF,
            samples=960,
            ts_ns=1_700_000_000_000_000_000,
            gain_q14=7500,
        )
        out = proto.decode(pkt.encode())
        assert out is not None
        self.assertEqual(out.type, proto.T_AUDIO)
        self.assertEqual(out.seq, 4321)
        self.assertEqual(out.ssrc, 0xDEADBEEF & 0x7FFFFFFF)
        self.assertEqual(out.samples, 960)
        self.assertEqual(out.ts_ns, 1_700_000_000_000_000_000)
        self.assertEqual(out.gain_q14, 7500)
        self.assertAlmostEqual(out.gain, 0.75)
        self.assertEqual(out.payload, b"\x00\x01\x02\x03")

    def test_rejects_garbage(self):
        self.assertIsNone(proto.decode(b""))
        self.assertIsNone(proto.decode(b"hello world, not an audiomixing packet"))
        self.assertIsNone(proto.decode(b"WL\x01\x01\x00\x00\x00\x00"))
        good = proto.Packet(type=proto.T_AUDIO, payload=b"x" * 10).encode()
        truncated = good[:-5]
        self.assertIsNone(proto.decode(truncated))

    def test_sequence_wraparound(self):
        for seq in (0, 1, 0xFFFF, 0x8000):
            decoded = proto.decode(proto.Packet(type=proto.T_AUDIO, seq=seq).encode())
            assert decoded is not None
            self.assertEqual(decoded.seq, seq)

    def test_pcm_codecs_round_trip(self):
        samples = make_tone(1000.0, BLOCK, 0.5, CHANNELS)
        f32 = proto.decode_payload(proto.CODEC_PCM_F32, proto.encode_payload(proto.CODEC_PCM_F32, samples))
        self.assertLess(max(abs(a - b) for a, b in zip(samples, f32)), 1e-6)
        s16 = proto.decode_payload(proto.CODEC_PCM_S16, proto.encode_payload(proto.CODEC_PCM_S16, samples))
        self.assertLess(max(abs(a - b) for a, b in zip(samples, s16)), 1.0 / 32767 + 1e-6)

    def test_clock_sync_recovers_offset(self):
        # Remote clock is 5 s ahead; 2 ms one-way delay.
        remote_offset = 5_000_000_000
        t0 = proto.now_ns()
        ping = proto.Packet.control(proto.T_PING, proto.ping_body(t0))
        t1 = t0 + remote_offset + 2_000_000
        t2 = t1 + 300_000
        pong = proto.Packet.control(proto.T_PONG, proto.pong_body(ping, t1, t2))
        t3 = t2 - remote_offset + 2_000_000
        sync = proto.ClockSync("remote")
        self.assertTrue(sync.update(pong, t3))
        self.assertAlmostEqual(sync.offset_ns, remote_offset, delta=200_000)
        self.assertAlmostEqual(sync.rtt_ns, 4_000_000, delta=300_000)
        # Mapping a remote timestamp back to our clock must cancel the offset.
        self.assertAlmostEqual(sync.to_local_ns(t0 + remote_offset), t0, delta=200_000)

    def test_clock_sync_ignores_broken_pongs(self):
        sync = proto.ClockSync("x")
        self.assertFalse(sync.update(proto.Packet.control(proto.T_PONG, {"t0": 1}), proto.now_ns()))


# --------------------------------------------------------------------------
# jitter buffer
# --------------------------------------------------------------------------

class TestJitterBuffer(unittest.TestCase):
    def test_priming_then_playback(self):
        buf = JitterBuffer()
        t0 = proto.now_ns()
        played = 0
        for i in range(60):
            buf.write(make_tone(1000.0, BLOCK, 0.4, CHANNELS), t0 + i * 10_000_000, 0.0)
            block = buf.read(BLOCK)
            played += int(np.count_nonzero(block))
            time.sleep(0.01)
        stats = buf.stats()
        self.assertGreater(stats["played"], 480 * 40, "should have played most frames: %s" % stats)
        self.assertLess(stats["overflow"], 480 * 3, "should not overflow: %s" % stats)

    def test_late_packet_does_not_shift_the_timeline(self):
        buf = JitterBuffer()
        t0 = proto.now_ns()
        for i in range(10):
            buf.write(make_tone(1000.0, BLOCK, 0.4, CHANNELS), t0 + i * 10_000_000, 0.0)
        for _ in range(6):
            buf.read(BLOCK)
        before = buf._play_at
        # A packet that is 500 ms late must not move the playhead.
        buf.write(make_tone(1000.0, BLOCK, 0.4, CHANNELS), t0 - 500_000_000, 0.0)
        self.assertEqual(buf._play_at, before)

    def test_restart_resyncs_the_timeline(self):
        buf = JitterBuffer()
        t0 = proto.now_ns()
        for i in range(10):
            buf.write(make_tone(1000.0, BLOCK, 0.4, CHANNELS), t0 + i * 10_000_000, 0.0)
        for _ in range(6):
            buf.read(BLOCK)
        stale = buf._play_at
        # Sender restarted 3 seconds later: the buffer must re-anchor forward.
        for i in range(6):
            buf.write(make_tone(1000.0, BLOCK, 0.4, CHANNELS), t0 + 3_000_000_000 + i * 10_000_000, 0.0)
        self.assertGreater(buf._play_at, stale)
        self.assertGreaterEqual(buf.resyncs, 1)

    def test_silence_when_empty(self):
        buf = JitterBuffer()
        block = buf.read(BLOCK)
        self.assertEqual(float(np.max(np.abs(block))), 0.0)
        self.assertEqual(buf.underruns, 1)

    def test_a_tiny_gap_holds_the_last_sample_instead_of_a_click(self):
        """★ 2026-10-19 用户：「本次测试中发现各个链路的音频质量出现了下降，存在短小杂音」。

        一个块只差**几个采样**时（网络抖动让这一包晚到几毫秒），原来直接补静音 ——
        波形被硬切到 0 再跳回来，那正是一声"咔"。现在缺口不超过 JITTER_HOLD_MS 就
        **保持最后一个采样**，并单独记在 held_gaps 里（不算断流，也就不会去撑大缓冲）；
        真正的大缺口还是补静音 + 记一次 underrun。
        """
        from audiomixing.net import rtpaudio

        buf = JitterBuffer()
        t0 = proto.now_ns()
        flat = np.full(BLOCK * CHANNELS, 0.3, dtype=np.float32)   # 直流 0.3：不会撞上过零点
        # 按真实节奏喂：每 10ms 一包 + 睡 10ms，playhead 才会收敛到"现在 - 目标"这种健康位置
        # （不睡的话 8 次 read 会在零点几毫秒里把播放头推到"现在"前面，那一块就整个缺了）
        for i in range(15):
            buf.write(flat, t0 + i * 10_000_000, 0.0)
            time.sleep(0.01)
            buf.read(BLOCK)
        self.assertTrue(buf._primed, "先要播起来")

        # 让真实时间往前走一点：播放头会落后于"现在"（正常播放中的样子），再补一包让"最近有包"成立；
        # 否则播放头贴着（甚至超过）"现在"，due 只剩几毫秒，缺口会大得不像"小缺口"。
        time.sleep(0.06)
        buf.write(flat, proto.now_ns(), 0.0)
        time.sleep(0.01)

        # 小缺口：环里只剩 440 帧（比一个块少 40 帧 ≈ 0.83ms）→ 这一块必然差 40 帧
        buf._count = BLOCK - 40
        gaps, unders = buf.held_gaps, buf.underruns
        block = buf.read(BLOCK)
        self.assertGreater(buf.held_gaps, gaps, "小缺口该用「保持上一个采样」补，不是补静音")
        self.assertEqual(buf.underruns, unders, "听不出来的小缺口不许记成断流")
        self.assertGreater(abs(float(block[-1][0])), 0.1, "补上去的是上一个采样（0.3），不是 0")

        # 大缺口：环里一帧都没有 → 这一块整个缺（> JITTER_HOLD_MS）→ 仍旧静音 + 记一次 underrun
        buf._count = 0
        unders = buf.underruns
        block = buf.read(BLOCK)
        self.assertEqual(float(np.max(np.abs(block))), 0.0, "真断流就该是静音")
        self.assertGreater(buf.underruns, unders, "真断流要记 underrun")
        self.assertTrue(hasattr(rtpaudio, "JITTER_HOLD_MS"))

    def test_ring_never_reports_more_than_capacity(self):
        buf = JitterBuffer(capacity_ms=100.0)
        t0 = proto.now_ns()
        for i in range(100):
            buf.write(make_tone(500.0, BLOCK, 0.3, CHANNELS), t0 + i * 10_000_000, 0.0)
        self.assertLessEqual(buf._count, buf.capacity)
        self.assertGreater(buf.dropped_overflow, 0)

    def test_late_packet_ratio_above_ten_percent_raises_the_target(self):
        """★ 2026-11-03（Q2）：目标 25ms 却持续晚到，说明下限不够，自适应要看迟到比例。

        数据来自用户截图：9.2MB ≈ 48 秒 ≈ 4800 包，迟到 4670 —— 大部分包都晚到。
        ★ 2.49：迟到比例 50% 属于"严重缺缓冲"，一次涨 20ms（原来 10ms）；
        只涨到 JITTER_MAX_MS 为止。
        """
        from audiomixing.net import rtpaudio

        buf = JitterBuffer()
        buf.target_frames = rtpaudio._ms_to_frames(25.0)
        buf._last_adjust_ns = 0
        buf.samples_written = 480 * 100        # 这一秒 100 个 10ms 包
        buf.dropped_late = 50                  # 其中 50 个晚到 = 50%
        buf._adapt(10 ** 18)
        self.assertAlmostEqual(buf.stats()["target_ms"], 45.0, places=0,
                               msg="迟到一半的包，目标应一次涨 20ms")

    def test_a_handful_of_late_packets_does_not_inflate_the_target(self):
        from audiomixing.net import rtpaudio

        buf = JitterBuffer()
        buf.target_frames = rtpaudio._ms_to_frames(25.0)
        buf._last_adjust_ns = 0
        buf.samples_written = 480 * 100
        buf.dropped_late = 5                   # 5%，低于 10% 阈值
        buf._adapt(10 ** 18)
        self.assertAlmostEqual(buf.stats()["target_ms"], 25.0, places=0,
                               msg="偶发几包晚到不该把缓冲撑大")

    def test_overflow_never_raises_the_target(self):
        """溢出 = 队列已经太深/播放端停顿；此时涨目标只会更糟，只记录不涨。"""
        from audiomixing.net import rtpaudio

        buf = JitterBuffer()
        buf.target_frames = rtpaudio._ms_to_frames(25.0)
        buf._last_adjust_ns = 0
        buf.samples_written = 480 * 100
        buf.dropped_late = 80                  # 大量晚到
        buf.dropped_overflow = 480 * 30        # 同时溢出
        buf._adapt(10 ** 18)
        self.assertAlmostEqual(buf.stats()["target_ms"], 25.0, places=0,
                               msg="溢出这一秒不能涨目标")

    def test_pre_roll_overflow_does_not_stay_on_the_panel(self):
        """★ 2026-11-03（Q2）：还没开始播放时积压的溢出，开播那一刻清零一次。"""
        buf = JitterBuffer()
        t0 = proto.now_ns()
        for i in range(120):                   # 1.2 秒的包塞进 400ms 的环 → 必然溢出
            buf.write(make_tone(1000.0, BLOCK, 0.3, CHANNELS), t0 + i * 10_000_000, 0.0)
        self.assertGreater(buf.dropped_overflow, 0, "前提：预滚阶段真的溢出了")
        self.assertFalse(buf._primed)
        buf.read(BLOCK)                        # 开始播放
        self.assertTrue(buf._primed)
        self.assertEqual(buf.dropped_overflow, 0, "开播前的溢出不能永久挂在面板上")
        self.assertEqual(buf.dropped_late, 0)

    def test_clock_drift_is_corrected_by_smooth_resampling(self) -> None:
        """★ 2.52.4：漂移校正不再整帧丢/补，改成连续变速重采样（线性插值）。

        真机现场（2.52.3）：稳态每秒丢 100~260 帧，等于每 10ms 在块边界切一刀，
        用户听到的是"连续不间断的小变音"。现在把深度误差折算成 ±0.2% 的采样率
        偏差：输出仍是完整一块，波形连续，没有台阶。
        """
        from audiomixing.net import rtpaudio

        buf = JitterBuffer()
        buf.target_frames = rtpaudio._ms_to_frames(40.0)
        buf._have_timeline = True
        buf._primed = True
        buf._count = buf.target_frames + rtpaudio._ms_to_frames(120.0)   # 比目标深 120ms（未到应急阈值）
        before_trim = buf.trimmed
        consumed = 0
        for _ in range(10):
            buf._play_at = proto.now_ns() - buf.target_frames * (1_000_000_000 // SAMPLE_RATE)
            c0 = buf._count
            out = buf.read(BLOCK)
            consumed += c0 - buf._count
            self.assertEqual(len(out), BLOCK, "输出必须仍是完整一块")
        self.assertEqual(buf.trimmed, before_trim, "正常积压不许再整帧丢")
        self.assertGreater(consumed, 10 * BLOCK,
                           "偏深时必须连续多消费一点输入（比例略大于 1）")
        self.assertEqual(buf.samples_played, 10 * BLOCK, "输出样本数不受影响")

    def test_a_slower_sender_clock_is_stretched_without_duplicating(self) -> None:
        """★ 2.52.4：对方钟比我们慢时用重采样"拉长"，不再整帧重复。"""
        from audiomixing.net import rtpaudio

        buf = JitterBuffer()
        buf.target_frames = rtpaudio._ms_to_frames(40.0)
        buf._have_timeline = True
        buf._primed = True
        buf._count = buf.target_frames - rtpaudio._ms_to_frames(20.0)   # 比目标浅 20ms
        buf._depth_ema = float(buf._count)
        buf._play_at = proto.now_ns() - buf.target_frames * (1_000_000_000 // SAMPLE_RATE)
        c0 = buf._count
        out = buf.read(BLOCK)
        self.assertEqual(buf.drift_dup, 0, "不再整帧重复")
        self.assertLess(c0 - buf._count, BLOCK, "偏浅时必须少消费一点输入（比例小于 1）")
        self.assertGreater(c0 - buf._count, BLOCK - 5)
        self.assertEqual(len(out), BLOCK)
        self.assertEqual(buf.samples_played, BLOCK, "输出仍是完整一块")

    def test_a_redundant_packet_that_arrives_late_is_still_a_duplicate(self) -> None:
        """★ 2.48：手机抗丢包冗余包可能比下一包晚到，必须仍按重复丢弃。

        只比 last_seq 的话，晚到的 N-1 会被当成"旧包"写进缓冲尾部，
        20ms 音频就倒序了。最近 128 个 seq 的小窗口能认出来。
        """
        from audiomixing.net.rtpaudio import StreamInfo

        info = StreamInfo(ssrc=1)
        self.assertFalse(info.seen(10))
        self.assertFalse(info.seen(11))
        self.assertTrue(info.seen(10), "比下一包晚到的冗余包也必须认成重复")
        for seq in range(12, 12 + 200):
            info.seen(seq)
        self.assertFalse(info.seen(10), "超出 128 包窗口就按新包处理")


class TestOpusLossResilience(unittest.TestCase):
    """★ 2.46.23：Opus 丢包韧性（编码端开 FEC，解码端能 FEC/PLC 补包）。"""

    def setUp(self):
        from audiomixing.audio import opus

        if not opus.available():
            self.skipTest("当前环境没有 libopus：%s" % opus.load_error())

    def _packets(self, count: int = 4):
        from audiomixing.audio import opus

        enc = opus.OpusEncoder()
        self.assertTrue(enc.fec, "编码器必须打开 in-band FEC")
        packets = []
        for k in range(count):
            buf = array("f", bytes(4 * 960 * 2))
            for i in range(960):
                v = 0.3 * math.sin(2 * math.pi * 440 * (k * 960 + i) / 48000.0)
                buf[2 * i] = v
                buf[2 * i + 1] = v
            packets.append(enc.encode(buf))
        return packets

    def test_decoder_can_conceal_and_recover_a_lost_packet(self):
        from audiomixing.audio import opus

        packets = self._packets(4)
        dec = opus.OpusDecoder()
        self.assertEqual(len(dec.decode(packets[0])) // 2, 960)
        self.assertEqual(len(dec.decode(packets[1])) // 2, 960)
        plc = dec.conceal()
        self.assertEqual(len(plc) // 2, 960, "PLC 要按上一包的帧长补")
        self.assertGreater(max(abs(v) for v in plc), 0.01, "PLC 不能是静音")
        fec = dec.recover(packets[3])
        self.assertEqual(len(fec) // 2, 960, "FEC 恢复的也是上一包的帧长")
        self.assertGreater(max(abs(v) for v in fec), 0.01, "FEC 恢复不能是静音")

    def test_receiver_fills_a_one_packet_gap_with_fec(self):
        from audiomixing.net.rtpaudio import Receiver, _OpusStreamDecoder

        packets = self._packets(4)
        dec = _OpusStreamDecoder()
        dec(packets[0])
        dec(packets[1])
        receiver = Receiver("rx-opus-fec", 0, bind_host="127.0.0.1")
        buf = JitterBuffer()

        class _Pkt:
            ts_ns = proto.now_ns()
            payload = packets[3]

        receiver._conceal_gap(dec, buf, _Pkt(), 1, 0.0)
        self.assertEqual(buf.samples_written, 960,
                         "单包丢失应由下一包的 in-band FEC 补回一帧")

    def test_receiver_fills_a_burst_gap_with_plc(self):
        from audiomixing.net.rtpaudio import Receiver, _OpusStreamDecoder

        packets = self._packets(4)
        dec = _OpusStreamDecoder()
        dec(packets[0])
        dec(packets[1])
        receiver = Receiver("rx-opus-plc", 0, bind_host="127.0.0.1")
        buf = JitterBuffer()

        class _Pkt:
            ts_ns = proto.now_ns()
            payload = packets[3]

        receiver._conceal_gap(dec, buf, _Pkt(), 3, 0.0)
        self.assertEqual(buf.samples_written, 960 * 3,
                         "连丢 3 包要由 PLC 逐包补回来")


# --------------------------------------------------------------------------
# LAN data plane (two sockets on this machine)
# --------------------------------------------------------------------------

class TestUdpPath(unittest.TestCase):
    def test_tone_travels_over_udp(self):
        port = free_udp_port()
        receiver = Receiver("test-rx", port, bind_host="127.0.0.1")
        receiver.start()
        session = SenderSession(ToneSource(1000.0, 150, pace=0.0), "127.0.0.1", port, codec=proto.CODEC_PCM_S16)
        session.start()
        outs = []
        deadline = time.monotonic()
        end = deadline + 1.2
        while time.monotonic() < end:
            outs.append(receiver.mix(BLOCK))
            deadline += BLOCK / float(SAMPLE_RATE)
            sleep = deadline - time.monotonic()
            if sleep > 0:
                time.sleep(sleep)
            elif sleep < -0.05:
                deadline = time.monotonic()
        session.stop()
        time.sleep(0.1)
        receiver.stop()
        flat = np.concatenate([np.asarray(o, dtype=np.float32).reshape(-1) for o in outs])
        report = signal_report(list(flat))
        self.assertGreater(report["frames"], 40000)
        self.assertGreater(report["peak"], 0.3)
        self.assertAlmostEqual(report["frequency"], 1000.0, delta=25.0)
        self.assertGreater(rms(list(flat)), 0.2)

    def test_a_phone_style_opus_stream_plays(self):
        """★ 2.50：手机发来的是 **10ms 一个 Opus 包（480 帧）**，电脑必须能按 480 帧解出来。

        PC↔PC 的 Opus 是 20ms（960 帧）；手机端故意用 10ms，是为了和 PCM 路径的
        序号/时间戳口径完全一致。这一条用真 UDP + 480 帧 Opus 包走一遍接收端，
        证明手机改发 Opus 后电脑端不会"包收到了但没声音"。
        """
        from audiomixing.audio import opus

        if not opus.available():
            self.skipTest("当前环境没有 libopus：%s" % opus.load_error())
        port = free_udp_port()
        receiver = Receiver("test-rx-opus10", port, bind_host="127.0.0.1")
        receiver.start()
        session = SenderSession(
            ToneSource(1000.0, 150, pace=0.0),
            "127.0.0.1",
            port,
            codec=proto.CODEC_OPUS,
            frames_per_packet=480,
        )
        session.start()
        outs = []
        deadline = time.monotonic()
        end = deadline + 1.2
        while time.monotonic() < end:
            outs.append(receiver.mix(BLOCK))
            deadline += BLOCK / float(SAMPLE_RATE)
            sleep = deadline - time.monotonic()
            if sleep > 0:
                time.sleep(sleep)
            elif sleep < -0.05:
                deadline = time.monotonic()
        session.stop()
        time.sleep(0.1)
        receiver.stop()
        flat = np.concatenate([np.asarray(o, dtype=np.float32).reshape(-1) for o in outs])
        report = signal_report(list(flat))
        self.assertGreater(report["frames"], 40000)
        self.assertGreater(report["peak"], 0.3)
        self.assertAlmostEqual(report["frequency"], 1000.0, delta=30.0)
        self.assertGreater(rms(list(flat)), 0.2)

    def test_clock_is_locked_from_ping_pong(self):
        port = free_udp_port()
        receiver = Receiver("test-rx", port, bind_host="127.0.0.1")
        receiver.start()
        # A second receiver probes the first one, exactly like a node does.
        probe = Receiver("probe", free_udp_port(), bind_host="127.0.0.1")
        probe.start()
        threading.Thread(
            target=probe.ping_loop,
            args=(lambda: [("127.0.0.1", port, "test-rx")],),
            kwargs={"interval": 0.2},
            daemon=True,
        ).start()
        deadline = time.time() + 5.0
        while time.time() < deadline:
            clocks = probe.clock_stats()
            if clocks and clocks[0]["samples"] > 0:
                break
            time.sleep(0.1)
        clocks = probe.clock_stats()
        receiver.stop()
        probe.stop()
        self.assertTrue(clocks, "the probing receiver should have locked the peer clock")
        self.assertLess(abs(clocks[0]["offset_ms"]), 5.0)
        self.assertGreater(clocks[0]["samples"], 0)

    def test_rejects_foreign_datagrams(self):
        port = free_udp_port()
        receiver = Receiver("test-rx", port, bind_host="127.0.0.1")
        receiver.start()
        import socket

        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(b"not an audiomixing packet at all", ("127.0.0.1", port))
        s.close()
        time.sleep(0.2)
        stats = receiver.stats()
        receiver.stop()
        self.assertEqual(stats["packets_received"], 0)
        self.assertEqual(stats["packets_rejected"], 1)


# --------------------------------------------------------------------------
# discovery
# --------------------------------------------------------------------------

class TestDiscovery(unittest.TestCase):
    def test_beacon_round_trip_through_registry(self):
        registry = DiscoveryRegistry("node-self")
        payload = {
            "wl": 1,
            "id": "11111111-2222-3333-4444-555555555555",
            "name": "客厅电脑",
            "platform": "Windows-11",
            "version": "0.1.0",
            "audio_port": 47831,
            "web_port": 17800,
            "sources": [{"id": "a", "name": "扬声器 [loopback]", "detail": "loopback"}],
            "sinks": [{"id": "b", "name": "耳机", "detail": "render"}],
        }
        raw = build_beacon(
            payload["id"], payload["name"], payload["audio_port"], payload["web_port"], payload["sources"], payload["sinks"]
        )
        import json

        registry.update(json.loads(raw.decode("utf-8")), "192.168.1.20")
        peers = registry.all()
        self.assertEqual(len(peers), 1)
        self.assertEqual(peers[0].name, "客厅电脑")
        self.assertEqual(peers[0].host, "192.168.1.20")
        self.assertTrue(peers[0].online)
        # Resolve by name, short id and host.
        self.assertIsNotNone(registry.resolve("客厅电脑"))
        self.assertIsNotNone(registry.resolve("11111111"))
        self.assertIsNotNone(registry.resolve("192.168.1.20"))
        self.assertIsNone(registry.resolve("nothing-like-this"))

    def test_beacon_carries_whether_this_node_is_broadcasting(self):
        """★ 2.46.26：电脑端也要在信标里报 broadcast/send_mode。

        以前只有安卓端发这两个键，电脑↔电脑时「正在广播的设备」永远空着。
        """
        import json

        raw = build_beacon(
            "11111111-2222-3333-4444-555555555555", "广播源", 47831, 17800, [], [],
            send_mode=2, broadcast=True,
        )
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual(payload.get("send_mode"), 2)
        self.assertIs(payload.get("broadcast"), True)

        registry = DiscoveryRegistry("node-self")
        registry.update(payload, "192.168.1.20")
        peer = registry.all()[0]
        self.assertTrue(peer.broadcast)
        self.assertEqual(peer.send_mode, 2)
        self.assertGreater(peer.send_state_at, 0.0)

    def test_beacon_says_it_can_decode_opus_from_a_phone(self):
        """★ 2.50：电脑信标必须带 `opus_rx:1`，手机才敢把系统声音压成 Opus 发过来。

        手机只在**所有目标**都声明这一位时才改发 Opus（约 16 KB/s，PCM16 是 192 KB/s）。
        老电脑没有这个键 → 手机继续发 PCM16：判错成"支持"会让老电脑整包丢掉音频，
        现场表现就是"手机说在送、电脑完全没声音"。
        """
        import json

        raw = build_beacon(
            "11111111-2222-3333-4444-555555555555", "客厅电脑", 47831, 17800, [], [],
        )
        payload = json.loads(raw.decode("utf-8"))
        from audiomixing.audio import opus

        # 必须与本机 libopus 的真实可用性一致：报 1 却解不了 = 手机发 Opus、电脑全丢。
        self.assertEqual(payload.get("opus_rx"), 1 if opus.available() else 0)
        # 老版本不会因为多一个键就认不出这台设备。
        peer = DiscoveryRegistry("node-self").update(payload, "192.168.1.20")
        assert peer is not None
        self.assertEqual(peer.name, "客厅电脑")

    def test_beacon_carries_my_bluetooth_roster(self):
        """④ 的前半段：信标要带上"我能用蓝牙收谁的音"。

        用户原话（2026-10-15）：「手机界面点击送声音后，应当判断手机是否在电脑的蓝牙
        设备列表里。如果是就让用户判断到底用蓝牙还是 WiFi。」
        名单只能由电脑给出（列表在它手里），所以它必须出现在每台设备都收得到的信标里。
        """
        import json

        registry = DiscoveryRegistry("node-self")
        raw = build_beacon(
            "11111111-2222-3333-4444-555555555555", "客厅电脑", 47831, 17800, [], [],
            bt_devices=["小红的手机", "平板"],
        )
        payload = json.loads(raw.decode("utf-8"))
        self.assertEqual(payload["bt"], ["小红的手机", "平板"])
        peer = registry.update(payload, "192.168.1.20")
        assert peer is not None
        self.assertEqual(peer.bt_devices, ["小红的手机", "平板"])
        self.assertEqual(peer.to_json()["bt"], ["小红的手机", "平板"])

    def test_a_peer_without_the_bt_field_parses_as_empty(self):
        """老版本 / 没有蓝牙的机器：字段缺失只能是空表，不能是 None。

        否则手机端拿到 None 会在"名字在不在名单里"那一步炸掉 ——
        而这条路的正常结果本来就该是"没有名单 → 直接走 WiFi"。
        """
        registry = DiscoveryRegistry("me")
        peer = registry.update({"wl": 1, "id": "old", "name": "旧版", "audio_port": 1}, "127.0.0.1")
        assert peer is not None
        self.assertEqual(peer.bt_devices, [])
        self.assertEqual(peer.to_json()["bt"], [])

    def test_a_broken_bt_provider_never_blocks_the_beacon(self):
        """蓝牙那一路出问题（读缓存抛异常）不能连累发现层：信标照发，名单算空。"""
        import json

        def boom() -> list[str]:
            raise RuntimeError("蓝牙列表挂了")

        service = BeaconService(
            DiscoveryRegistry("me"), "me", "本机", 47831, 17800, lambda: [], lambda: [],
            bt_provider=boom,
        )
        payload = json.loads(service._beacon_bytes().decode("utf-8"))
        self.assertEqual(payload["bt"], [])
        self.assertEqual(payload["id"], "me")

    def test_own_beacon_is_ignored(self):
        registry = DiscoveryRegistry("me")
        registry.update({"wl": 1, "id": "me", "name": "me"}, "127.0.0.1")
        self.assertEqual(registry.all(), [])

    def test_offline_after_timeout(self):
        registry = DiscoveryRegistry("me")
        peer = registry.update({"wl": 1, "id": "other", "name": "other", "audio_port": 1}, "127.0.0.1")
        assert peer is not None
        peer.last_seen = time.time() - 60
        self.assertFalse(peer.online)
        self.assertEqual(registry.online(), [])
# 作者：haop2922（HWHHYN）

    def test_beacon_service_hears_another_node(self):
        """Two BeaconServices on the loopback interface must find each other."""
        port = free_udp_port()
        reg_a = DiscoveryRegistry("node-a")
        reg_b = DiscoveryRegistry("node-b")
        a = BeaconService(reg_a, "node-a", "A", 47831, 17800, list, list, port=port)
        b = BeaconService(reg_b, "node-b", "B", 47832, 17801, list, list, port=port)
        try:
            a.start()
            b.start()
            b.add_manual_target("127.0.0.1", port)
            a.add_manual_target("127.0.0.1", port)
            deadline = time.time() + 8.0
            while time.time() < deadline and not (reg_a.all() and reg_b.all()):
                time.sleep(0.2)
            self.assertTrue(reg_a.all(), "A should have heard B")
            self.assertEqual(reg_a.all()[0].name, "B")
        finally:
            a.stop()
            b.stop()


class TestControlPlaneOnDiscovery(unittest.TestCase):
    """★ 控制面搬家（2026-10-15）：控制消息从音频端口改走发现层。

    为什么（用户原话：「这一步不是瞎搞吗。我们设计了同一局域网设备能互相发现。
    那它本身就是多个设备都在互相同步数据啊」）：这一层信标每 2 秒一发一收、<b>设计上
    一直活着</b>；音频接收端是按需启停的（没在收听、没在听广播、没在送声音时它是停的）。
    控制消息（"我在把声音送给你，请自动打开收听"、共享音量、"请电脑去连我的蓝牙"）
    原来发到音频端口，接收器一停对端就永远收不到 —— 现场表现就是
    "电脑送声音打开了，手机的收听不会自己打开"。

    这几条盯住搬家之后不能塌的四件事：能力位、同 socket 不乱认设备、按能力分流、
    老版本对端照旧能收到。
    """

    def _service(self, port: int | None = None) -> BeaconService:
        return BeaconService(DiscoveryRegistry("self-node"), "self-node", "本机", 47831, 0,
                             lambda: [], lambda: [], port=port or free_udp_port())

    def test_the_beacon_advertises_the_control_channel(self) -> None:
        """信标里要有 ctl:1 和 disc_port —— 对端就是靠这两条决定"发给发现层还是音频端口"。"""
        import json

        port = free_udp_port()
        payload = json.loads(self._service(port)._beacon_bytes().decode("utf-8"))
        self.assertEqual(payload["ctl"], 1, "缺了它，对端只会照旧发音频端口")
        self.assertEqual(payload["disc_port"], port, "端口被占时换过端口，这里必须如实写")

        registry = DiscoveryRegistry("other")
        peer = registry.update(payload, "192.168.1.20")
        assert peer is not None
        self.assertTrue(peer.ctl)
        self.assertEqual(peer.disc_port, port)
        self.assertEqual(peer.to_json()["ctl"], True)
        self.assertEqual(peer.to_json()["disc_port"], port)

    def test_an_old_peer_is_read_as_plain_audio_only(self) -> None:
        """老版本没有这两个键 → ctl=False、disc_port=0，于是控制消息照旧走音频端口。

        这一条是"新旧混跑不打哑"的根据：判错成 True 就会把消息全发到一条
        老版本根本收不到的路上。
        """
        peer = DiscoveryRegistry("me").update(
            {"wl": 1, "id": "old", "name": "旧版", "audio_port": 47831}, "127.0.0.1")
        assert peer is not None
        self.assertFalse(peer.ctl)
        self.assertEqual(peer.disc_port, 0)

    def test_an_old_version_drops_the_envelope_without_creating_a_device(self) -> None:
        """老版本收到这份外衣必须【什么都不做】，绝不能多出一台假设备。

        老版本走的就是 registry.update（没有 ctl 那一层判断）：它只看 id，没有 id 直接
        返回 None。万一以后有人图省事给外衣也塞一个 id，这台"没名字的假设备"就会
        出现在每一台老版本的设备列表里。
        """
        registry = DiscoveryRegistry("other")
        self.assertIsNone(registry.update({"wl": 1, "ctl": {"t": "stats", "node": "x"}},
                                         "192.168.0.5"))
        self.assertEqual(registry.all(), [])

    def test_a_control_message_rides_the_beacon_socket(self) -> None:
        """真机跑一遍：这条消息必须到达对端的发现端口，正文原样，且不留下一台假设备。"""
        import json
        import socket

        port = free_udp_port()
        listener = self._service(port)
        raw = None
        listener.start()
        try:
            sender = self._service(free_udp_port())
            # 只给它一个 socket 就够：这一条只验"发得出去、对面收得到"。
            raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            raw.bind(("127.0.0.1", free_udp_port()))
            sender._sock = raw
            body = {"t": "stats", "node": "self-node", "name": "本机", "sending": True,
                    "want_listen": True, "gain": 0.5, "gain_ts": 11,
                    "gain_rx": 1.0, "gain_rx_ts": 22}
            self.assertTrue(sender.send_control(body, "127.0.0.1", port))

            deadline = time.time() + 3.0
            while time.time() < deadline and not listener.control_messages:
                time.sleep(0.05)
            msgs = listener.control_messages
            self.assertEqual(len(msgs), 1, "控制消息要真的到达对面的发现端口")
            msg = msgs[0]
            # ★ 下划线三个字段必须补齐：引擎处理两处消息走的是同一段代码。
            self.assertEqual(msg["_type"], "STATS")
            self.assertTrue(str(msg["_from"]).startswith("127.0.0.1:"))
            self.assertLess(abs(float(msg["_at"]) - time.monotonic()), 5.0)
            # ★ 正文原样透传：手机端/引擎都按原来那套字段名解析，一个都不许改。
            self.assertTrue(msg["want_listen"])
            self.assertAlmostEqual(float(msg["gain"]), 0.5, places=3)
            self.assertEqual(int(msg["gain_rx_ts"]), 22)
            self.assertEqual(listener.registry.all(), [],
                             "控制消息不是信标，绝不能变成一台设备")
        finally:
            if raw is not None:
                raw.close()
            listener.stop()

    def test_a_send_that_cannot_leave_reports_it(self) -> None:
        """socket 还没起来（start 之前 / 已经 stop）时必须返回 False。

        调用方靠这个返回值决定"退回音频端口再发一份" —— 报成功就等于把消息静默丢掉，
        而这正是最难查的一类故障。
        """
        service = self._service()
        self.assertFalse(service.send_control({"t": "stats"}, "127.0.0.1", 47830))


# --------------------------------------------------------------------------
# engine: routing decisions
# --------------------------------------------------------------------------

class TestRouting(unittest.TestCase):
    def setUp(self):
        self.node = AudioMixingNode(
            _config_stub(name="本机", node_id="node-self"),
            audio_port=free_udp_port(),
            discovery_port=free_udp_port(),
            simulate=True,
        )
        self.node.start(announce=False)

    def tearDown(self):
        self.node.stop()

    def _add_peer(self, node_id: str, name: str, audio_port: int) -> None:
        self.node.registry.update(
            {"wl": 1, "id": node_id, "name": name, "audio_port": audio_port,
             "broadcast_port": audio_port + 1, "web_port": 1,
             "sinks": [{"name": "耳机", "id": "x"}]},
            "192.168.1.50",
        )

    def test_no_route_no_traffic(self):
        self.node.set_routes([])
        self.assertEqual(self.node.desired_senders(), [])
        self.assertEqual(self.node.desired_sinks(), {})

    def test_self_to_peer_creates_a_sender(self):
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["伴侣电脑"], "codec": "pcm_s16"}])
        wanted = self.node.desired_senders()
        self.assertEqual(len(wanted), 1)
        session_key, target, rule = wanted[0]
        # The key is "<route>|<target node>": one route may name several speakers and
        # each needs its own stream, so the route id alone is not unique.
        self.assertEqual(session_key, "r1|peer-1")
        self.assertEqual(rule["id"], "r1")
        self.assertEqual(target.node_id, "peer-1")
        self.assertEqual(target.host, "192.168.1.50")

    def test_one_route_to_three_speakers_creates_three_senders(self):
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self._add_peer("peer-2", "客厅音箱", 47991)
        self._add_peer("peer-3", "书房耳机", 47992)
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["伴侣电脑", "客厅音箱", "书房耳机"]}])
        wanted = self.node.desired_senders()
        self.assertEqual(len(wanted), 3, "every target must get its own stream")
        self.assertEqual(sorted(k for k, _t, _r in wanted), ["r1|peer-1", "r1|peer-2", "r1|peer-3"])

    def test_peer_to_self_creates_a_sink(self):
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.set_routes([{"id": "r1", "from": ["伴侣电脑"], "to": ["self"]}])
        sinks = self.node.desired_sinks()
        self.assertIn("r1", sinks)
        self.assertEqual(self.node.desired_senders(), [])

    def test_changing_a_device_rebuilds_the_stream(self):
        """Editing 采集设备/播放设备 must take effect on an already-running stream.

        The reconciler used to reuse a session whenever the *destination* was
        unchanged, so a new device setting was silently ignored until the route was
        deleted and re-added - the panel looked broken.
        """
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.devices = []  # no device table here, so skip the sink-name filter
        # The route below names a made-up device ("devA"), which no real backend can
        # open. Stub the sink spec the same way this test already stubs the source spec,
        # so what it exercises stays "the reconciler rebuilds the stream" and not
        # "which backend happens to accept a nonsense device name".
        self.node.default_sink_spec = lambda: {"backend": "null", "device": "@default"}  # type: ignore[method-assign]
        self.node.set_routes([
            {"id": "up", "from": ["self"], "to": ["peer-1"]},
            {"id": "down", "from": ["peer-1"], "to": ["self"], "sink_device": "devA"},
        ], persist=False)
        up1 = self.node.sender.sessions["up|peer-1"]
        down1 = self.node.sinks["down"]
        self.assertEqual(down1.device_selector, "devA")

        self.node.default_source_spec = lambda: {"backend": "null", "device": "tone:1000", "freq": 1000.0}  # type: ignore[method-assign]
        self.node.set_routes([
            {"id": "up", "from": ["self"], "to": ["peer-1"]},
            {"id": "down", "from": ["peer-1"], "to": ["self"], "sink_device": "devB"},
        ], persist=False)

        up2 = self.node.sender.sessions["up|peer-1"]
        down2 = self.node.sinks["down"]
        self.assertIsNot(up1, up2, "a new capture device must rebuild the sender")
        self.assertEqual(up2.source_key, ("null", "tone:1000"))
        self.assertIsNot(down1, down2, "a new playback device must rebuild the sink")
        self.assertEqual(down2.device_selector, "devB")

    def test_the_configured_default_output_is_used_as_it_is(self):
        """Play to the endpoint Windows calls the default; do not second-guess it.

        Choosing "a nicer" device moved the audio to the speakers by itself as soon as
        a second route appeared, because the endpoint being captured was skipped.
        """
        self.node.simulate = False
        self.node.devices = [
            audio_base.AudioDevice("a", "耳机 (Air4 Stereo)", audio_base.KIND_SINK, "wasapi", "render", is_default=True),
            audio_base.AudioDevice("b", "扬声器 (Senary Audio)", audio_base.KIND_SINK, "wasapi", "render"),
            audio_base.AudioDevice("c", "耳机 (Air4 Stereo)", audio_base.KIND_SOURCE, "wasapi", "loopback", is_default=True),
        ]

        class _FakeSession:
            source = types.SimpleNamespace(name="@default", endpoint_name="耳机 (Air4 Stereo)")
            source_name = "@default"
            source_key = ("wasapi", "@default")

            def stop(self) -> None:
                pass

        # Even while that very endpoint is being captured, the default still wins:
        # the operator asked for it, and going elsewhere is worse than an echo.
        self.node.sender.sessions["r1|peer-1"] = _FakeSession()
        self.assertEqual(self.node.default_sink_spec()["device"], "耳机 (Air4 Stereo)")

        # A *virtual* default is the one case worth overriding: never audible.
        self.node.devices[0].is_default = False
        self.node.devices[1].is_default = False
        self.node.devices.append(
            audio_base.AudioDevice("v", "扬声器 (Steam Streaming Speakers)", audio_base.KIND_SINK, "wasapi", "render", is_default=True)
        )
        picked = self.node.default_sink_spec()["device"]
        self.assertNotIn("Steam", picked, "a virtual default must not be used for playback")
        self.assertIn(picked, ("耳机 (Air4 Stereo)", "扬声器 (Senary Audio)"))

        # An explicit choice still wins over everything.
        self.node.config.sink_device = "扬声器 (Senary Audio)"
        self.assertEqual(self.node.default_sink_spec()["device"], "扬声器 (Senary Audio)")

    def test_a_route_output_name_from_another_machine_is_a_hint(self):
        """The route's sink device is written on one panel and used on another.

        Demanding a match silenced the receiving machine whenever the name described
        the *sender's* hardware, which is what a shared route table easily produces.
        """
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.devices = [
            audio_base.AudioDevice("a", "耳机 (1MORE HQ51)", audio_base.KIND_SINK, "wasapi", "render", is_default=True),
        ]
        self.node.set_routes([
            {"id": "r1", "from": ["peer-1"], "to": ["self"], "sink_device": "耳机 (OPPO Enco Air4 Stereo)"},
        ], persist=False)
        sinks = self.node.desired_sinks()
        self.assertIn("r1", sinks, "a device we do not have must not silence the route")
        self.assertEqual(sinks["r1"]["rule"]["sink_device"], "", "fall back to this machine's own default")

        # A name this machine *does* have is still honoured.
        self.node.set_routes([
            {"id": "r1", "from": ["peer-1"], "to": ["self"], "sink_device": "1MORE HQ51"},
        ], persist=False)
        self.assertEqual(self.node.desired_sinks()["r1"]["rule"]["sink_device"], "1MORE HQ51")

    def test_capture_follows_the_windows_default_device(self):
        """`@default` is not a fixed endpoint - Windows switches it at will.

        A capture bound to the old default keeps reading a device that nothing plays
        to any more, so the peer hears silence: exactly the "I changed my output and
        the other side went quiet" report.
        """
        self.node.devices = [
            audio_base.AudioDevice("l1", "扬声器 (Senary Audio)", audio_base.KIND_SOURCE, "wasapi", "loopback", is_default=False),
            audio_base.AudioDevice("l2", "耳机 (Air4 Stereo)", audio_base.KIND_SOURCE, "wasapi", "loopback", is_default=True),
        ]
        spec = {"backend": "wasapi", "device": "@default", "loopback": True}
        first = self.node._resolved_source_key(spec)
        self.assertIn("Air4", first[1], "the key must name the endpoint @default resolves to")
        # The user plugs a different headset in; Windows makes it the default.
        self.node.devices[0].is_default = True
        self.node.devices[1].is_default = False
        self.assertNotEqual(first, self.node._resolved_source_key(spec), "a new default must be a new key")
        self.assertEqual(self.node._resolved_source_key({"backend": "wasapi", "device": "Senary Audio"}),
                         ("wasapi", "Senary Audio"), "an explicit device is already an identity")

    def test_a_running_sink_keeps_its_endpoint_unless_it_stops_making_sense(self):
        """Device choice is a preference, not something to re-decide every second.

        Windows flips its default whenever a Bluetooth device sleeps, so re-running
        the preference on every refresh made the sink hop between two equally good
        endpoints every few seconds, which is heard as constant dropouts.
        """
        self.node.simulate = False
        self.node.devices = [
            audio_base.AudioDevice("a", "耳机 (Air4 Stereo)", audio_base.KIND_SINK, "wasapi", "render", is_default=True),
            audio_base.AudioDevice("b", "扬声器 (Senary Audio)", audio_base.KIND_SINK, "wasapi", "render"),
            audio_base.AudioDevice("c", "耳机 (Air4 Stereo)", audio_base.KIND_SOURCE, "wasapi", "loopback", is_default=True),
        ]
        rule: dict = {"id": "r1", "sink_device": ""}
        engine = SinkEngine(route_id="r1", device_selector="扬声器 (Senary Audio)")
        # Still present and the route does not name another: keep it, even though it is
        # also being captured (an echo is preferable to a device that keeps reopening).
        self.assertTrue(self.node._sink_device_still_valid(engine, rule))

        # The route now names a different device: follow it.
        self.assertFalse(self.node._sink_device_still_valid(engine, {"id": "r1", "sink_device": "耳机 (Air4 Stereo)"}))

        # And a device that disappeared must be re-resolved.
        engine.device_selector = "已经不存在的耳机"
        self.assertFalse(self.node._sink_device_still_valid(engine, rule))

    def test_listen_only_plays_the_channel_and_sends_nothing(self):
        """The FM model: a receiver never transmits, so no loop can form."""
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.set_routes([{"id": "up", "from": ["self"], "to": ["peer-1"]}], persist=False)
        self.assertEqual(len(self.node.desired_senders()), 1, "without the channel it would send")

        self.node.config.listen = True
        # 旧行为是「只听 = 完全不发送」。那会把普通点对点路由的发送端一起关掉，
        # 现场表现就是：在发送端打开只听之后，点对点的声音凭空消失，对方什么都收不到。
        # 现在只拦广播通道的发送（那才是回环的来源），普通路由照常发送。
        wanted = {key.split("|", 1)[0] for key, _t, _r in self.node.desired_senders()}
        self.assertIn("up", wanted, "只听模式下普通路由的发送端必须保留")
        self.assertNotIn("channel", wanted, "只听模式下不该往广播通道发送")
        sinks = self.node.desired_sinks()
        self.assertIn("channel", sinks)
        self.assertEqual(sinks["channel"]["rule"]["kind"], "listen")
        self.assertFalse(self.node._is_origin_for(sinks["channel"]["rule"]))

    def test_broadcast_sends_this_machine_to_every_node(self):
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self._add_peer("peer-2", "客厅音箱", 47991)
        self.node.config.broadcast = True
        # ★ 2.42.2（第 1 条）：没有音源就不广播；这里显式选一块，验证广播发到广播端口。
        self.node.config.channel_sources = ["扬声器 (Realtek) [loopback]"]
        peers = {p.node_id: p for p in self.node.registry.all()}
        ports = {k.split("|", 1)[1]: self.node._send_target_port(r, peers[k.split("|", 1)[1]])
                 for k, _t, r in self.node.desired_senders()}
        self.assertEqual(ports["peer-1"], 47991, "广播必须发到对端 broadcast_port")
        self.assertEqual(ports["peer-2"], 47992, "广播必须发到对端 broadcast_port")
        keys = sorted(k for k, _t, _r in self.node.desired_senders())
        self.assertEqual(keys, ["channel|peer-1", "channel|peer-2"])
        self.assertNotIn("channel", self.node.desired_sinks(), "a station does not play itself")

    def test_broadcast_without_sources_creates_no_sender_and_zero_packets(self):
        """★ 2.42.2（第 1 条）：没选音源 = 一条流都不许建、发送 0 包。"""
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.config.broadcast = True
        self.node.config.channel_sources = []
        self.assertEqual(self.node.desired_senders(), [], "空音源不该产生任何广播发送端")
        state = self.node.channel_state()
        self.assertEqual(state["broadcast_sent"]["packets"], 0)
        self.assertIn("未选音源", state["broadcast_blocked"])

    def test_broadcast_source_spec_never_falls_back_to_desktop(self):
        """★ 2.42.2（第 1 条）：广播源的兜底只能是静音，绝不能是桌面混音。"""
        self.node.config.broadcast = True
        self.node.config.channel_sources = []
        spec = self.node._source_spec_for({"kind": "broadcast"})
        self.assertEqual(spec.get("backend"), "null")
        self.assertEqual(spec.get("device"), "silence")

        # 选了但被排除，同样不许回落桌面。
        self.node.config.channel_sources = ["某块采集设备"]
        self.node.config.broadcast_excluded = ["某块采集设备"]
        spec = self.node._source_spec_for({"kind": "broadcast"})
        self.assertEqual(spec.get("backend"), "null")
        self.assertEqual(spec.get("device"), "silence")

    def test_broadcast_and_point_to_point_admission_are_independent(self):
        """★ 2.42.2（第 2 条）：广播口只看「听广播」，点对点口只看具名路由。"""
        self._add_peer("peer-1", "伴侣电脑", 47990)
        # ★ 让对端显式声明「点对点送声」：只有声明了点对点、且没有具名路由时才应拒收。
        self.node._peer_send_mode["peer-1"] = (1, False, time.monotonic())
        self.node.config.listen = True
        self.assertTrue(self.node._stream_is_accepted("peer-1", "channel"),
                        "听广播打开时，广播口必须放行")
        self.assertFalse(self.node._stream_is_accepted("peer-1", "p2p"),
                         "点对点没开「收听」时，点对点口必须拒收 —— 不能被广播放行带过去")

        self.node.config.listen = False
        self.assertFalse(self.node._stream_is_accepted("peer-1", "channel"),
                         "听广播关掉时，广播口必须拒收")
        # 老版本/未声明点对点的来源仍按频道兼容放行 —— 这条只影响点对点口。
        self.node._peer_send_mode.clear()
        self.assertTrue(self.node._stream_is_accepted("peer-1", "p2p"),
                        "未声明点对点的老来源按兼容放行（只影响点对点口）")

    def test_one_muted_broadcaster_is_not_played_while_others_are(self):
        """★ 2.46.25（用户 图1）：逐台设备「不听」只拦这一台，其它照常收。"""
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self._add_peer("peer-2", "客厅音箱", 47991)
        self.node.config.listen = True
        self.assertTrue(self.node._stream_is_accepted("peer-1", "channel"))
        self.assertTrue(self.node._stream_is_accepted("peer-2", "channel"))

        self.node.config.channel_muted = ["peer-1"]
        self.assertFalse(self.node._stream_is_accepted("peer-1", "channel"),
                         "点了「不听」的设备不能继续往本机灌音频")
        self.assertTrue(self.node._stream_is_accepted("peer-2", "channel"),
                        "没点「不听」的其它设备必须照常收听")

        self.node.config.channel_muted = []
        self.assertTrue(self.node._stream_is_accepted("peer-1", "channel"),
                        "恢复「听」之后要立刻放行")

    def test_a_muted_broadcaster_gets_no_listening_receipt(self) -> None:
        """★ 2.46.28：第二段按 send_mode 补统计收件人时也必须尊重静音名单。

        否则第一段刚跳过，第二段又把同一台加回来；对端会继续收到 recv/streams，
        并把本机显示成“已收听”，与灰色「不听」和实际收包过滤相矛盾。
        """
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.config.listen = True
        self.node.config.channel_muted = ["peer-1"]
        self.node._peer_send_mode["peer-1"] = (2, True, time.monotonic())
        sent = []
        with mock.patch.object(self.node, "_send_ctl",
                               side_effect=lambda body, nid, host, port: sent.append(nid)):
            self.node._send_peer_stats(force=True)
        self.assertNotIn("peer-1", sent, "已静音设备不能收到本机的收听统计")

        self.node.config.channel_muted = []
        sent.clear()
        with mock.patch.object(self.node, "_send_ctl",
                               side_effect=lambda body, nid, host, port: sent.append(nid)):
            self.node._send_peer_stats(force=True)
        self.assertIn("peer-1", sent, "恢复收听后应重新回报接收统计")

    def test_channel_receipt_counts_only_channel_streams(self) -> None:
        """★ 2.46.29：点对点流不能证明对方在听广播。

        同一对端可以同时有点对点流和广播流。旧 _peer_recv_stats 汇总全部流，
        广播发送端会把点对点的 recv/streams 显示成“已收听广播”。
        """
        with mock.patch.object(self.node.receiver, "stats", return_value={
                "streams": [
                    {"node_id": "peer-1", "channel": False, "packets": 100,
                     "lost": 0, "buffered_ms": 40},
                ]}):
            rx = self.node._peer_recv_stats(channel=True)
        self.assertNotIn("peer-1", rx, "只有点对点流时不能回报广播收听证据")

        with mock.patch.object(self.node.receiver, "stats", return_value={
                "streams": [
                    {"node_id": "peer-1", "channel": False, "packets": 100},
                    {"node_id": "peer-1", "channel": True, "packets": 30,
                     "lost": 1, "buffered_ms": 50},
                ]}):
            rx = self.node._peer_recv_stats(channel=True)
        self.assertEqual(rx["peer-1"]["recv"], 30)
        self.assertEqual(rx["peer-1"]["streams"], 1)
        self.assertEqual(rx["peer-1"]["lost"], 1)

    def test_beacon_send_state_follows_the_channel_mode(self) -> None:
        """★ 2.46.26：信标要随面板状态现算，切完两秒内对端就能看见。"""
        self.node.config.broadcast = True
        self.node.config.channel_sources = ["扬声器 [loopback]"]
        self.assertEqual(self.node._beacon_send_state(), (2, True))
        self.node.config.broadcast = False
        self.node.sender.sessions = {}
        self.assertEqual(self.node._beacon_send_state(), (0, False))
        self.node.sender.sessions = {"r|p": types.SimpleNamespace(stop=lambda: None)}
        self.assertEqual(self.node._beacon_send_state(), (1, False))

    def test_broadcasters_list_defaults_to_listening_and_honours_mute(self):
        """★ 2.46.25：正在广播的设备默认蓝色在听；点成不听后状态要跟着变。"""
        now = time.monotonic()
        self.node._peer_send_mode = {
            "p-a": (2, True, now),
            "p-b": (2, True, now),
            "p-c": (1, False, now),   # 点对点送声，不该进「正在广播的设备」
        }
        peers = [
            {"node_id": "p-a", "name": "手机-A", "host": "10.0.0.2", "age_s": 2.0, "online": True},
            {"node_id": "p-b", "name": "手机-B", "host": "10.0.0.3", "age_s": 3.0, "online": True},
            {"node_id": "p-c", "name": "手机-C", "host": "10.0.0.4", "age_s": 4.0, "online": True},
        ]
        with mock.patch.object(self.node.registry, "snapshot", return_value=peers):
            self.node.config.listen = True
            rows = {r["node_id"]: r for r in self.node.channel_broadcaster_state()}
        self.assertEqual(set(rows), {"p-a", "p-b"})
        self.assertTrue(rows["p-a"]["enabled"])
        self.assertTrue(rows["p-a"]["listening"])
        self.assertFalse(rows["p-a"]["muted"])

        self.node.config.channel_muted = ["p-a"]
        with mock.patch.object(self.node.registry, "snapshot", return_value=peers):
            rows = {r["node_id"]: r for r in self.node.channel_broadcaster_state()}
        self.assertFalse(rows["p-a"]["enabled"])
        self.assertTrue(rows["p-a"]["muted"])
        self.assertFalse(rows["p-a"]["listening"])
        self.assertTrue(rows["p-b"]["enabled"], "只静音点过的那一台")

        # ★ 2.46.28：状态展示必须和收包过滤一样走完整身份解析。只存了历史
        #   alias 时，不能界面显示“在听”、实际却把包丢掉。
        self.node.config.channel_muted = ["old-a"]
        with mock.patch.object(self.node.registry, "snapshot", return_value=peers), \
                mock.patch.object(self.node, "_channel_mute_identity_keys",
                                  return_value={"p-a", "old-a"}):
            rows = {r["node_id"]: r for r in self.node.channel_broadcaster_state()}
        self.assertTrue(rows["p-a"]["muted"], "历史节点别名也必须识别为同一台设备")
        self.assertFalse(rows["p-a"]["enabled"])
        self.assertFalse(rows["p-a"]["listening"])

    def test_old_peer_without_broadcast_port_gets_no_broadcast(self):
        """★ 2.42.2：旧对端不公布 47832 时不发广播，也不回落到 audio_port。"""
        self.node.registry.update(
            {"wl": 1, "id": "old-peer", "name": "旧手机", "audio_port": 47990,
             "web_port": 1}, "192.168.1.60")
        self.node.config.broadcast = True
        self.node.config.channel_sources = ["扬声器 [loopback]"]
        self.assertEqual(self.node.desired_senders(), [])
        blocked = [v for v in self.node._senders_blocked.values() if v.get("old_peer")]
        self.assertTrue(blocked, "必须明确记下「版本过旧，没有广播端口」")

    def test_two_stations_mix_into_one_channel_route(self):
        """Every station stamps the same route id, so a listener gets one mixed block.

        Without that a listener would need one sink per station, each on its own
        timeline, instead of a single mixed stream.
        """
        recv = self.node.receiver
        for ssrc, owner in ((11, "node-b"), (22, "node-c")):
            buf = JitterBuffer(name="s%d" % ssrc)
            recv.streams[ssrc] = StreamInfo(ssrc=ssrc, node_id=owner)
            recv.buffers[ssrc] = buf
            recv.assign_routes(ssrc, {"channel"})
            start = proto.now_ns() - 300_000_000
            for i in range(8):
                blk = np.zeros((BLOCK, CHANNELS), dtype=np.float32)
                blk[:, 0] = 0.4
                buf.write(blk.reshape(-1), start + i * 10_000_000, 0.0)
        out = recv.mix_by_route(BLOCK, routes=["channel"])
        self.assertIn("channel", out)
        self.assertGreater(float(np.max(np.abs(out["channel"]))), 0.6,
                           "two 0.4 stations must sum, not replace each other")

    def test_a_capture_device_is_not_opened_as_a_loopback(self):
        """A microphone - or a phone arriving over Bluetooth A2DP - is an input.

        Windows exposes the phone's A2DP stream as "麦克风 (<phone> A2DP SNK)", i.e. a
        capture endpoint. Asking WASAPI for a *render* endpoint of that name finds
        nothing, so the source never opened at all.
        """
        self.node.devices = [
            audio_base.AudioDevice("l1", "扬声器 (Senary Audio)", audio_base.KIND_SOURCE, "wasapi", "loopback",
                                   is_default=True),
            audio_base.AudioDevice("c1", "麦克风 (瘾控 A2DP SNK)", audio_base.KIND_SOURCE, "wasapi", "capture"),
            audio_base.AudioDevice("c2", "麦克风阵列 (英特尔智音技术)", audio_base.KIND_SOURCE, "wasapi", "capture"),
        ]
        self.assertTrue(self.node._selector_is_loopback("@default"))
        self.assertTrue(self.node._selector_is_loopback("Senary Audio"))
        self.assertFalse(self.node._selector_is_loopback("瘾控 A2DP SNK"))
        self.assertFalse(self.node._selector_is_loopback("麦克风阵列 (英特尔智音技术)"))
        self.assertTrue(self.node._selector_is_loopback("没见过的设备"), "unknown keeps the old behaviour")

        self.node.simulate = False
        self.node.config.source_device = "瘾控 A2DP SNK"
        spec = self.node.default_source_spec()
        self.assertFalse(spec["loopback"], "a phone over Bluetooth must be opened as an input")
        self.node.config.source_device = "Senary Audio"
        self.assertTrue(self.node.default_source_spec()["loopback"])

    def test_mixer_combines_inputs_and_tolerates_a_silent_one(self):
        """Several sources become one stream - the point of the multi-source channel.

        A phone that is connected but quiet must not stall the others or add silence
        in a way that shifts them in time.
        """
        import array as _array

        from audiomixing.audio.capture import MixReader

        class _Tap:
            """Stands in for a TapReader, feeding one block per read."""

            def __init__(self, value: float, blocks: int) -> None:
                self.value = value
                self.blocks = blocks
                self.got = 0
                self.endpoint_name = "tap-%s" % value

            def drain_nowait(self):
                if self.got >= self.blocks:
                    return _array.array("f")
                self.got += 1
                return _array.array("f", [self.value] * (480 * CHANNELS))

            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

        loud, quiet = _Tap(0.4, 30), _Tap(0.2, 30)
        mixer = MixReader([loud, quiet], name="test")
        mixer.start()
        out = mixer.read()
        self.assertEqual(len(out), 480 * CHANNELS, "a mixer always emits one whole block")
        self.assertAlmostEqual(max(out), 0.6, places=3, msg="the two inputs must sum")

        silent = _Tap(0.5, 0)  # connected but sending nothing at all
        mixer2 = MixReader([_Tap(0.3, 30), silent], name="test2")
        mixer2.start()
        alone = mixer2.read()
        self.assertAlmostEqual(max(alone), 0.3, places=3, msg="a silent input contributes nothing")

    def test_the_channel_can_mix_several_sources(self):
        """`channel_sources` turns the broadcast into a mix of several devices."""
        self.node.config.broadcast = True
        self.node.config.channel_sources = ["麦克风 (瘾控 A2DP SNK)", "扬声器 (Senary Audio)"]
        rule = [r for r in self.node.channel_routes() if r.get("kind") == "broadcast"][0]
        spec = self.node._source_spec_for(rule)
        self.assertEqual(spec["sources"], ["麦克风 (瘾控 A2DP SNK)", "扬声器 (Senary Audio)"])

    def test_the_local_loop_refuses_to_capture_its_own_output(self):
        """Capturing the endpoint we play to is a howl, not a feature.

        A user heard "a lot of noise" the moment the local pass-through was switched
        on, because the channel's source list still named the output device. Silence
        plus an explanation is the right answer.
        """
        self.node.devices = [
            audio_base.AudioDevice("l1", "耳机 (1MORE HQ51)", audio_base.KIND_SOURCE, "wasapi", "loopback",
                                   is_default=True),
            audio_base.AudioDevice("r1", "耳机 (1MORE HQ51)", audio_base.KIND_SINK, "wasapi", "render",
                                   is_default=True),
        ]
        self.node.config.local = True
        self.node.config.sink_device = "耳机 (1MORE HQ51)"
        self.node.config.channel_sources = ["耳机 (1MORE HQ51)"]
        spec, _sink_spec, _key = self.node._local_loop_spec()
        self.assertEqual(self.node._capture_names_for(spec), ["耳机 (1MORE HQ51)"])
        self.assertTrue(self.node._looks_like_same_device("耳机 (1MORE HQ51)", "耳机 (1MORE HQ51)"))
        self.assertFalse(self.node._looks_like_same_device("麦克风 (瘾控 A2DP SNK)", "耳机 (1MORE HQ51)"),
                         "the phone is not the output device, so it must be allowed")
        self.node.config.local = False
        self.node.config.channel_sources = []

    def test_muted_route_is_inert(self):
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["伴侣电脑"], "mute": True}])
        self.assertEqual(self.node.desired_senders(), [])

    def test_wildcard_prefers_a_deterministic_origin(self):
        """With a '*' source rule exactly one node may capture, and it must be the
        same node on every machine (the lowest node id), or the sound is doubled."""
        self._add_peer("zzz-peer", "伴侣电脑", 47990)
        self.node.set_routes([{"id": "r1", "from": ["*"], "to": ["*"]}])
        # "node-self" < "zzz-peer", so this node is the origin here.
        self.assertTrue(self.node._is_origin_for(self.node.routes[0]))

    def test_wildcard_yields_to_a_lower_peer_id(self):
        self._add_peer("aaa-peer", "伴侣电脑", 47990)
        self.node.set_routes([{"id": "r1", "from": ["*"], "to": ["*"]}])
        self.assertFalse(self.node._is_origin_for(self.node.routes[0]))

    def test_unrelated_route_does_not_match(self):
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self._add_peer("peer-2", "客厅音箱", 47991)
        self.node.set_routes([{"id": "r1", "from": ["伴侣电脑"], "to": ["客厅音箱"]}])
        # Neither end is us, so this node does nothing at all.
        self.assertEqual(self.node.desired_senders(), [])
        self.assertEqual(self.node.desired_sinks(), {})

    def test_sink_device_name_is_only_a_hint(self):
        """The name is typed on one machine but used on another (shared table).

        It used to be a hard filter, so a route naming the *sender's* output device
        made the receiving machine go completely silent.
        """
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self.node.set_routes([{"id": "r1", "from": ["伴侣电脑"], "to": ["self"], "sink_device": "不存在的设备"}], persist=False)
        sinks = self.node.desired_sinks()
        self.assertIn("r1", sinks, "an unknown device name must not disable the route")
        self.assertEqual(sinks["r1"]["rule"]["sink_device"], "", "fall back to the local default")

    def test_two_routes_share_one_capture(self):
        self._add_peer("peer-1", "伴侣电脑", 47990)
        self._add_peer("peer-2", "客厅音箱", 47991)
        self.node.set_routes(
            [
                {"id": "r1", "from": ["self"], "to": ["伴侣电脑"]},
                {"id": "r2", "from": ["self"], "to": ["客厅音箱"]},
            ]
        )
        self.node.apply_routes()
        time.sleep(0.4)
        captures = self.node.hub.stats()
        self.assertEqual(len(captures), 1, "the same capture device must be opened once")
        self.assertEqual(captures[0]["consumers"], 2)
        self.assertEqual(len(self.node.sender.sessions), 2)
        # Both sessions must carry the same samples (fan-out, not interleaving).
        self.assertEqual(captures[0]["frames_read"] > 0, True)


def _config_stub(name: str = "test", node_id: str = "node-test"):
    from audiomixing.config import Config

    cfg = Config()
    cfg.node_id = node_id
    cfg.name = name
    cfg.codec = "pcm_s16"
    cfg.routes = []
    cfg.manual_peers = []
    cfg.accept_unknown = False
    return cfg


class TestEngineEndToEnd(unittest.TestCase):
    """Two nodes on this machine, engine to engine, using the built-in generators."""

    def test_broadcast_without_sources_receiver_has_zero_streams(self):
        """★ 2.42.2（第 1 条）：A 开广播但没选音源，B 开听广播也必须 0 流、0 包。"""
        audio_port_a = free_udp_port()
        audio_port_b = free_udp_port()
        bcast_a = free_udp_port()
        while bcast_a in (audio_port_a, audio_port_b):
            bcast_a = free_udp_port()
        bcast_b = free_udp_port()
        while bcast_b in (audio_port_a, audio_port_b, bcast_a):
            bcast_b = free_udp_port()
        node_a = AudioMixingNode(_config_stub("A", "node-a"), audio_port=audio_port_a,
                                 broadcast_port=bcast_a,
                                 discovery_port=free_udp_port(), simulate=True)
        node_b = AudioMixingNode(_config_stub("B", "node-b"), audio_port=audio_port_b,
                                 broadcast_port=bcast_b,
                                 discovery_port=free_udp_port(), simulate=True)
        node_a.config.broadcast = True
        node_a.config.channel_sources = []
        node_b.config.listen = True
        node_a.start(announce=False)
        node_b.start(announce=False)
        try:
            node_a.registry.update({"wl": 1, "id": "node-b", "name": "B",
                                    "audio_port": audio_port_b,
                                    "broadcast_port": bcast_b, "web_port": 1},
                                   "127.0.0.1", local=True)
            node_b.registry.update({"wl": 1, "id": "node-a", "name": "A",
                                    "audio_port": audio_port_a,
                                    "broadcast_port": bcast_a, "web_port": 1},
                                   "127.0.0.1", local=True)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                node_a.tick()
                node_b.tick()
                time.sleep(0.2)
            sent = node_a.channel_state()["broadcast_sent"]
            self.assertEqual(sent["packets"], 0, "未选音源时发送包数必须为 0")
            self.assertEqual(sent["sessions"], 0, "未选音源时一条广播会话都不许建")
            self.assertEqual(node_b.receiver.stats()["active_streams"], 0,
                             "接收端 streams 必须为 0")
            self.assertEqual(node_b.receiver.broadcast_packets_received, 0)
        finally:
            node_a.stop()
            node_b.stop()

    def test_audio_flows_between_two_nodes(self):
        audio_port_a = free_udp_port()
        audio_port_b = free_udp_port()
        # ★ 2.42.2：广播口必须显式给，且不能撞上另一台的 audio_port（Windows 的
        #   SO_REUSEADDR 允许两个 UDP socket 绑同一端口，会静默抢包）。
        bcast_a = free_udp_port()
        while bcast_a in (audio_port_a, audio_port_b):
            bcast_a = free_udp_port()
        bcast_b = free_udp_port()
        while bcast_b in (audio_port_a, audio_port_b, bcast_a):
            bcast_b = free_udp_port()
        node_a = AudioMixingNode(_config_stub("A", "node-a"), audio_port=audio_port_a,
                                 broadcast_port=bcast_a,
                                 discovery_port=free_udp_port(), simulate=True)
        node_b = AudioMixingNode(_config_stub("B", "node-b"), audio_port=audio_port_b,
                                 broadcast_port=bcast_b,
                                 discovery_port=free_udp_port(), simulate=True)
        node_a.start(announce=False)
        node_b.start(announce=False)
        try:
            # A sends its built-in tone to B's null sink.
            node_a.registry.update({"wl": 1, "id": "node-b", "name": "B", "audio_port": audio_port_b, "web_port": 1}, "127.0.0.1", local=True)
            node_b.registry.update({"wl": 1, "id": "node-a", "name": "A", "audio_port": audio_port_a, "web_port": 1}, "127.0.0.1", local=True)
            route = {"id": "r1", "from": ["A"], "to": ["B"], "codec": "pcm_s16", "gain": 1.0}
            node_a.set_routes([route], persist=False)
            node_b.set_routes([route], persist=False)
            node_a.tick()
            node_b.tick()
            deadline = time.time() + 6.0
            received = 0
            while time.time() < deadline:
                node_a.tick()
                node_b.tick()
                received = node_b.receiver.stats()["packets_received"]
                if received > 30:
                    break
                time.sleep(0.1)
            self.assertGreater(received, 30, "B should be receiving audio from A")
            self.assertGreaterEqual(node_b.receiver.stats()["active_streams"], 1)
            self.assertGreater(len(node_a.sender.sessions), 0)
        finally:
            node_a.stop()
            node_b.stop()


class TestCaptureHub(unittest.TestCase):
    """Fan-out readers must release their device when the last consumer leaves."""

    class _FakeSource:
        name = "假设备 [loopback]"
        sample_rate = SAMPLE_RATE
        channels = CHANNELS

        def start(self) -> None:
            pass

        def read(self):
            time.sleep(0.01)
            return None

        def stop(self) -> None:
            pass

        def describe(self) -> dict:
            return {"name": self.name}

    def test_a_capture_without_consumers_is_released(self):
        from audiomixing.audio.capture import CaptureHub

        hub = CaptureHub()
        hub.configure(lambda spec: self._FakeSource())
        reader = hub.reader({"backend": "null", "device": "x"}, name="x")
        self.assertEqual(len(hub.stats()), 1)
        reader.stop()
        hub.reap()
        self.assertEqual(hub.stats(), [], "a capture with no consumers must be released")

    def test_reconciliation_reaps_unused_captures(self):
        """The engine has to call reap(); nothing else does."""
        node = AudioMixingNode(_config_stub(name="t", node_id="node-hub"), audio_port=free_udp_port(),
                            discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        try:
            calls = []
            original = node.hub.reap

            def spy() -> None:
                calls.append(1)
                original()

            node.hub.reap = spy  # type: ignore[method-assign]
            node.apply_routes()
            self.assertTrue(calls, "apply_routes must reap captures that lost their consumers")
        finally:
            node.stop()


class TestRoutePortability(unittest.TestCase):
    """A route has to mean the same thing on every node.

    `self` is relative to whoever wrote the route. Sending it over the wire and
    letting the reader resolve it against *itself* turned "play A's sound on B"
    into a self-loop on A and a do-nothing rule on B, so no node ever opened a
    sender and the audio simply never started - while both panels looked fine.
    """

    def setUp(self):
        self.a = self._node("node-a", "A机")
        self.b = self._node("node-b", "B机")
        for node, other in ((self.a, ("node-b", "B机")), (self.b, ("node-a", "A机"))):
            node.registry.update(
                {"wl": 1, "id": other[0], "name": other[1], "audio_port": 47990, "web_port": 1,
                 "sinks": [{"name": "耳机", "id": "x"}]},
                "192.168.1.50",
            )

    def _node(self, node_id: str, name: str) -> AudioMixingNode:
        node = AudioMixingNode(_config_stub(name=name, node_id=node_id), audio_port=free_udp_port(), discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        self.addCleanup(node.stop)
        return node

    def test_self_is_resolved_to_the_authoring_node(self):
        # B's user drags "本机 -> A机".
        self.b.set_routes([{"id": "r1", "from": ["self"], "to": ["node-a"]}], persist=False)
        rule = self.b.routes[0]
        self.assertEqual(rule["from"], ["node-b"], "self must become B's own id")
        self.assertEqual(rule["to"], ["node-a"])
        self.assertEqual(rule["origin"], "node-b")

        wanted = self.b.desired_senders()
        self.assertEqual(len(wanted), 1, "B is the one that must capture and send")
        self.assertEqual(wanted[0][1].node_id, "node-a")

        # A receives exactly that table over the wire.
        self.a.set_routes(self.b.routes, persist=False, author_id="node-b", author_name="B机")
        self.assertEqual(self.a.desired_senders(), [], "A must not capture anything")
        self.assertIn("r1", self.a.desired_sinks(), "A must play B's audio")

    def test_a_peer_push_does_not_delete_my_own_routes(self):
        self.a.set_routes([{"id": "mine", "from": ["node-a"], "to": ["node-b"]}], persist=False)
        self.a.set_routes([{"id": "theirs", "from": ["node-b"], "to": ["node-a"]}], persist=False,
                          author_id="node-b", author_name="B机")
        self.assertEqual(sorted(r["id"] for r in self.a.routes), ["mine", "theirs"])
        self.assertEqual([r["id"] for r in self.a.local_routes()], ["mine"])

    def test_an_echoed_route_is_not_duplicated(self):
        self.a.set_routes([{"id": "mine", "from": ["node-a"], "to": ["node-b"]}], persist=False)
        # A peer that re-broadcasts the whole merged table hands our own route back.
        self.a.set_routes(list(self.a.routes), persist=False, author_id="node-b", author_name="B机")
        self.assertEqual([r["id"] for r in self.a.routes], ["mine"])
        self.assertEqual([r["id"] for r in self.a.local_routes()], ["mine"], "ownership must survive the round trip")

    def test_deleting_a_peer_route_removes_it_here_too(self):
        """Omitting a peer's route from the list is not enough to delete it.

        The merge keeps every route whose owner is someone else, so it restored the
        route from the current table and the delete appeared to do nothing.
        """
        from audiomixing.webui import AudioMixingApi

        self.a.set_routes([{"id": "theirs", "from": ["node-b"], "to": ["node-a"]}], persist=False,
                          author_id="node-b", author_name="B机")
        api = AudioMixingApi(self.a)
        api.delete_route({"id": "theirs"})
        self.assertEqual(self.a.routes, [], "the merge must not restore a route we just deleted")

    def test_deleting_a_peer_route_sticks(self):
        """Either panel may delete a route, and the owner must drop it too.

        Without the explicit "removed" list the owner kept its copy and re-pushed it
        on its next change, so the deleted route came straight back.
        """
        self.a.set_routes([{"id": "theirs", "from": ["node-b"], "to": ["node-a"]}], persist=False,
                          author_id="node-b", author_name="B机")
        self.assertEqual([r["id"] for r in self.a.routes], ["theirs"])

        # B removes its own route and says so in the push.
        self.a.receiver.control_messages.append({
            "_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
            "ts": time.time() + 1, "routes": [], "removed": ["theirs"],
        })
        self.a._apply_pushed_routes()
        self.assertEqual(self.a.routes, [])

    def test_route_push_from_wrong_or_unknown_source_is_rejected(self) -> None:
        """★ 2.59.24（审查第 2 条）：空作者、未知节点、来源地址不一致的推送都必须丢弃。"""
        self.a.set_routes([{"id": "mine", "from": ["node-a"], "to": ["node-b"]}], persist=False)
        now = time.time()
        for msg in (
            {"_type": "ROUTE", "routes": [{"id": "evil1", "from": ["node-b"], "to": ["node-a"]}],
             "ts": now + 1},
            {"_type": "ROUTE", "from": "", "_from": "192.168.1.50:9999",
             "routes": [{"id": "evil2", "from": ["node-b"], "to": ["node-a"]}], "ts": now + 2},
            {"_type": "ROUTE", "from": "node-b", "_from": "203.0.113.9:9999",
             "routes": [{"id": "evil3", "from": ["node-b"], "to": ["node-a"]}], "ts": now + 3},
            {"_type": "ROUTE", "from": "unknown-node", "_from": "192.168.1.50:9999",
             "routes": [{"id": "evil4", "from": ["node-b"], "to": ["node-a"]}], "ts": now + 4},
        ):
            self.a.receiver.control_messages.append(msg)
            self.a._apply_pushed_routes()
        self.assertEqual([r["id"] for r in self.a.routes], ["mine"],
                         "来源不合法或空作者的路由推送不能改本地路由表")

    def test_route_push_without_epoch_rejects_older_timestamp(self) -> None:
        """旧版对端没有 epoch 时，较旧的 UDP 路由推送不能把较新的路由表倒回去。"""
        self.a._last_push_ts = 0.0
        now = time.time()
        newer = {
            "_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
            "ts": now + 20, "routes": [{"id": "newer", "from": ["node-b"], "to": ["node-a"]}],
        }
        older = {
            "_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
            "ts": now + 10, "routes": [{"id": "older", "from": ["node-b"], "to": ["node-a"]}],
        }
        self.a.receiver.control_messages.append(newer)
        self.a._apply_pushed_routes()
        self.assertEqual([r["id"] for r in self.a.routes], ["newer"])
        self.assertAlmostEqual(self.a._last_push_ts, now + 20, places=3)

        self.a.receiver.control_messages.append(older)
        self.a._apply_pushed_routes()
        self.assertEqual([r["id"] for r in self.a.routes], ["newer"],
                         "延迟到达的旧无 epoch 推送必须被丢弃，不能把路由表倒回旧状态")

    def test_route_push_batch_keeps_each_author_and_isolates_timestamps(self) -> None:
        """同一轮多条 ROUTE：按作者各自取最新有效消息，坏消息不连累别人，时间戳按作者隔离。"""
        self.a._last_push_ts = 0.0
        self.a.registry.update(
            {"wl": 1, "id": "node-c", "name": "C机", "audio_port": 47991, "web_port": 1},
            "192.168.1.51",
        )
        now = time.time()
        # 同一批里：B 早一点、一个未知作者的坏消息、C 晚一点（但时间戳比 B 小）。
        self.a.receiver.control_messages.extend([
            {"_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
             "ts": now + 30, "routes": [{"id": "from-b", "from": ["node-b"], "to": ["node-a"]}]},
            {"_type": "ROUTE", "from": "unknown-node", "_from": "192.168.1.50:54321",
             "ts": now + 40, "routes": [{"id": "evil", "from": ["unknown-node"], "to": ["node-a"]}]},
            {"_type": "ROUTE", "from": "node-c", "_from": "192.168.1.51:54321",
             "ts": now + 5, "routes": [{"id": "from-c", "from": ["node-c"], "to": ["node-a"]}]},
        ])
        self.a._apply_pushed_routes()
        self.assertEqual(sorted(r["id"] for r in self.a.routes), ["from-b", "from-c"],
                         "同一轮里两个作者的有效推送都必须生效，未知作者的坏消息不能清掉别的")
        # 之后：B 的延迟旧消息必须丢弃；C 较小的新时间戳不能被 B 的大时间戳挡住。
        self.a.receiver.control_messages.extend([
            {"_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
             "ts": now + 20, "routes": [{"id": "old-b", "from": ["node-b"], "to": ["node-a"]}]},
            {"_type": "ROUTE", "from": "node-c", "_from": "192.168.1.51:54321",
             "ts": now + 6, "routes": [{"id": "new-c", "from": ["node-c"], "to": ["node-a"]}]},
        ])
        self.a._apply_pushed_routes()
        self.assertEqual(sorted(r["id"] for r in self.a.routes), ["from-b", "new-c"],
                         "无 epoch 时间戳必须按作者分别记录/比较")

    def test_route_push_same_author_picks_newest_valid_message(self) -> None:
        """同一作者同批多条：取最新一条有效消息；最新一条超限无效时回退到前面的有效消息。"""
        self.a._last_push_ts = 0.0
        now = time.time()
        self.a.receiver.control_messages.extend([
            {"_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
             "ts": now + 10, "routes": [{"id": "older", "from": ["node-b"], "to": ["node-a"]}]},
            {"_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
             "ts": now + 20, "routes": [{"id": "newer", "from": ["node-b"], "to": ["node-a"]}]},
        ])
        self.a._apply_pushed_routes()
        self.assertEqual([r["id"] for r in self.a.routes], ["newer"])
        # 最新一条超过 256 条限值：整条无效，必须回退到前面合法的 ts=now+10 消息。
        self.a.receiver.control_messages.extend([
            {"_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
             "ts": now + 25, "routes": [{"id": "valid-next", "from": ["node-b"], "to": ["node-a"]}]},
            {"_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321",
             "ts": now + 30,
             "routes": [{"id": "too-many-%d" % i, "from": ["node-b"], "to": ["node-a"]} for i in range(257)]},
        ])
        self.a._apply_pushed_routes()
        self.assertEqual([r["id"] for r in self.a.routes], ["valid-next"],
                         "最新一条超限无效时不能连前面的有效推送一起丢掉")

    def test_route_push_malformed_fields_are_rejected_without_breaking_batch(self) -> None:
        """畸形 ROUTE 字段不能中断同批其他消息，也不能把 NaN/Infinity 写进时间戳水位。"""
        import math

        self.a._last_push_ts = 0.0
        self.a.registry.update(
            {"wl": 1, "id": "node-c", "name": "C机", "audio_port": 47991, "web_port": 1},
            "192.168.1.51",
        )
        now = time.time()
        base = {"_type": "ROUTE", "from": "node-b", "_from": "192.168.1.50:54321"}
        self.a.receiver.control_messages.append(dict(
            base, ts=now + 20,
            routes=[{"id": "newer", "from": ["node-b"], "to": ["node-a"]}],
        ))
        self.a._apply_pushed_routes()
        self.assertEqual([r["id"] for r in self.a.routes], ["newer"])

        # 同批里塞入各种畸形字段 + C 的一条有效推送；不能抛异常，C 必须生效，B 的水位不能变 NaN。
        self.a.receiver.control_messages.extend([
            dict(base, epoch=float("inf"), ts=now + 30,
                 routes=[{"id": "bad-epoch-inf", "from": ["node-b"], "to": ["node-a"]}]),
            dict(base, epoch=1, ts=now + 31, removed=7,
                 routes=[{"id": "bad-removed", "from": ["node-b"], "to": ["node-a"]}]),
            dict(base, ts=float("nan"),
                 routes=[{"id": "bad-ts-nan", "from": ["node-b"], "to": ["node-a"]}]),
            dict(base, ts=float("inf"),
                 routes=[{"id": "bad-ts-inf", "from": ["node-b"], "to": ["node-a"]}]),
            dict(base, ts=now + 32, routes=["not-a-dict"]),
            {"_type": "ROUTE", "from": "node-c", "_from": "192.168.1.51:54321",
             "ts": now + 1, "routes": [{"id": "from-c", "from": ["node-c"], "to": ["node-a"]}]},
        ])
        self.a._apply_pushed_routes()
        self.assertEqual(sorted(r["id"] for r in self.a.routes), ["from-c", "newer"],
                         "畸形消息必须只丢自己，同批其他作者的有效路由要生效")
        self.assertTrue(math.isfinite(self.a._last_push_ts), "时间戳水位不能被 NaN 污染")
        self.assertAlmostEqual(self.a._last_push_ts, now + 20, places=3)
        self.assertEqual(self.a._push_epochs.get("node-b"), None,
                         "被拒绝的 epoch=Infinity 不能写入 push_epochs")

        # B 之后到达的旧 ts 仍必须被丢弃（NaN 没把比较搞坏）。
        self.a.receiver.control_messages.append(dict(
            base, ts=now + 10,
            routes=[{"id": "older-b", "from": ["node-b"], "to": ["node-a"]}],
        ))
        self.a._apply_pushed_routes()
        self.assertEqual(sorted(r["id"] for r in self.a.routes), ["from-c", "newer"],
                         "畸形时间戳不能破坏后续旧消息递增判断")

    def test_registered_manual_peer_can_push_routes_but_placeholder_cannot(self) -> None:
        """已登记真实身份的手动节点允许推送；manual:IP 占位仍拒绝。"""
        self.a._last_push_ts = 0.0
        peer = self.a.registry.register_identity("node-m", "192.168.1.60", 47990, 17890, "手动机")
        self.assertIsNotNone(peer)
        self.assertTrue(peer.manual, "手动节点标记保留，用于不参与自动淘汰")
        now = time.time()
        self.a.receiver.control_messages.append({
            "_type": "ROUTE", "from": "node-m", "_from": "192.168.1.60:54321",
            "ts": now + 1, "routes": [{"id": "manual-ok", "from": ["node-m"], "to": ["node-a"]}],
        })
        self.a._apply_pushed_routes()
        self.assertEqual([r["id"] for r in self.a.routes], ["manual-ok"])

        self.a.registry.add_manual("192.168.1.61", 47990, "占位")
        self.a.receiver.control_messages.append({
            "_type": "ROUTE", "from": "manual:192.168.1.61", "_from": "192.168.1.61:54321",
            "ts": now + 2, "routes": [{"id": "placeholder-bad", "from": ["node-b"], "to": ["node-a"]}],
        })
        self.a._apply_pushed_routes()
        self.assertNotIn("placeholder-bad", [r["id"] for r in self.a.routes])

    def test_any_panel_can_adjust_any_route(self):
        """The volume slider lives on whichever machine is doing the playing."""
        from audiomixing.webui import AudioMixingApi

        self.a.set_routes([{"id": "theirs", "from": ["node-b"], "to": ["node-a"], "gain": 1.0}],
                          persist=False, author_id="node-b", author_name="B机")
        self.assertEqual([r["id"] for r in self.a.local_routes()], [], "A does not own it")

        api = AudioMixingApi(self.a)
        applied = api.update_route({"id": "theirs", "gain": 0.4, "mute": True})["routes"]
        rule = [r for r in applied if r["id"] == "theirs"][0]
        self.assertAlmostEqual(rule["gain"], 0.4)
        self.assertTrue(rule["mute"])
        self.assertEqual(rule["origin"], "node-b", "ownership must survive a foreign edit")

    def test_ssrc_is_stable_per_sender_and_route(self):
        self.assertEqual(stable_ssrc("n1", "r1"), stable_ssrc("n1", "r1"))
        self.assertNotEqual(stable_ssrc("n1", "r1"), stable_ssrc("n2", "r1"))
        self.assertNotEqual(stable_ssrc("n1", "r1"), stable_ssrc("n1", "r2"))


class TestStreamRouteAttach(unittest.TestCase):
    """One incoming stream must reach every local sink that wants it - and only those."""

    def setUp(self):
        self.node = AudioMixingNode(_config_stub(name="本机", node_id="node-a"), audio_port=free_udp_port(), discovery_port=free_udp_port(), simulate=True)
        self.node.start(announce=False)
        self.addCleanup(self.node.stop)
        self.node.registry.update(
            {"wl": 1, "id": "node-b", "name": "B机", "audio_port": 47990, "web_port": 1, "sinks": [{"name": "耳机", "id": "x"}]},
            "192.168.1.50",
        )

    def test_two_sinks_for_one_source_are_both_found(self):
        # ★ v2.27：同端点、同输出设备的两条路由会被收敛成一条（重复播放的根因），
        #   所以这里用**两个不同的输出设备**表达"一台设备的声给两个喇叭"。
        self.node.set_routes([
            {"id": "r1", "from": ["node-b"], "to": ["self"], "sink_device": "speaker-a"},
            {"id": "r2", "from": ["node-b"], "to": ["self"], "sink_device": "speaker-b"},
        ], persist=False)
        self.assertEqual(self.node.routes_for_sender("node-b"), {"r1", "r2"})
        self.assertEqual(self.node.routes_for_sender("node-unknown"), set())

    def test_assign_routes_feeds_both_sinks_the_same_audio(self):
        buf = JitterBuffer(name="t")
        info = StreamInfo(ssrc=7)
        self.node.receiver.streams[7] = info
        self.node.receiver.buffers[7] = buf
        self.node.receiver.assign_routes(7, {"r1", "r2"})
        self.assertEqual(buf.route_ids, {"r1", "r2"})
        # 8 blocks of 0.5, timestamped in the past so they are already due.
        start = proto.now_ns() - 300_000_000
        for i in range(8):
            blk = np.zeros((BLOCK, CHANNELS), dtype=np.float32)
            blk[:, 0] = 0.5
            buf.write(blk.reshape(-1), start + i * 10_000_000, 0.0)
        out = self.node.receiver.mix_by_route(BLOCK, routes=["r1", "r2"])
        self.assertEqual(sorted(out), ["r1", "r2"])
        for key in ("r1", "r2"):
            self.assertGreater(float(np.max(np.abs(out[key]))), 0.4, "route %s got no audio" % key)
        self.assertIsNot(out["r1"], out["r2"], "shared blocks must be copied, not aliased")
        # A route that nobody asked for must stay silent.
        self.assertEqual(self.node.receiver.mix_by_route(BLOCK, routes=["r3"]), {})


class TestRenderLoop(unittest.TestCase):
    """The render loop must never throw away samples the device refused."""

    class _DripSink:
        """Accepts only a few frames per call, like a real device buffer."""

        def __init__(self, per_call: int) -> None:
            self.per_call = per_call
            self.out = array("f")

        def target_frames(self) -> int:
            return 0

        def write(self, samples) -> int:
            from audiomixing.audio.format import as_float_array

            arr = as_float_array(samples)
            take = min(self.per_call, len(arr) // CHANNELS)
            self.out.extend(arr[: take * CHANNELS])
            return take

        def stop(self) -> None:
            pass

        def describe(self) -> dict:
            return {"device": "drip"}

    def test_partial_writes_do_not_drop_samples(self):
        sink = self._DripSink(per_call=200)
        engine = SinkEngine(route_id="r1", device_selector="drip", frames_per_block=BLOCK, sink=sink)
        node = AudioMixingNode(_config_stub(name="t", node_id="node-render"), audio_port=free_udp_port(), discovery_port=free_udp_port(), simulate=True)
        state = {"pos": 0}

        class _Mixer:
            def mix_by_route(self, frames, routes=None):
                start = state["pos"]
                state["pos"] = start + frames
                ramp = np.arange(start, start + frames, dtype=np.float32)
                return {"r1": np.repeat(ramp, CHANNELS).reshape(frames, CHANNELS)}

        node.receiver = _Mixer()  # type: ignore[assignment]
        timer = threading.Timer(0.35, engine.stop_event.set)
        timer.start()
        try:
            node._render_loop(engine)
        finally:
            timer.cancel()

        written = np.asarray(sink.out, dtype=np.float32).reshape(-1)
        self.assertGreater(len(written), BLOCK * CHANNELS, "the loop must have produced audio")
        expected = np.repeat(np.arange(len(written) // CHANNELS, dtype=np.float32), CHANNELS)
        first_bad = int(np.argmax(written != expected)) if bool(np.any(written != expected)) else -1
        self.assertEqual(first_bad, -1, "render loop lost samples the device had not accepted (first mismatch at %d)" % first_bad)


class TestAudioRecovery(unittest.TestCase):
    """★ 2026-10-26 老问题：其他终端连上后没声音，Windows 里切换几次输出才恢复。

    自动看门狗负责“端点打开着但不再消费”的僵死；这里钉住手动兜底：
    `recover_audio()` 必须真的停掉每一路播放端并重新按当前默认输出打开。
    """

    def test_recover_audio_stops_every_sink(self) -> None:
        node = AudioMixingNode(_config_stub(name="t", node_id="node-recover"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)

        class _FakeSink:
            def __init__(self) -> None:
                self.stopped = False

            def stop(self) -> None:
                self.stopped = True

        fake = _FakeSink()
        node.sinks["r1"] = SinkEngine(route_id="r1", device_selector="d", sink=fake)
        result = node.recover_audio()
        self.assertTrue(result["ok"])
        self.assertIn("r1", result["stopped"])
        self.assertTrue(fake.stopped, "恢复声音必须真的关掉旧的 audio client")
        self.assertEqual(node.sinks, {}, "旧的播放端不能留在表里冒充还在工作")

    def test_the_watchdog_evidence_is_in_the_sink_status(self) -> None:
        engine = SinkEngine(route_id="r1", device_selector="d")
        engine.recoveries = 2
        engine.last_reopen_reason = "设备 3.2 秒没有收下任何音频"
        out = engine.describe()
        self.assertEqual(out["recoveries"], 2)
        self.assertIn("3.2", out["last_reopen_reason"])


class TestPhoneTap(unittest.TestCase):
    """The phone listener path: a browser cannot join the UDP plane, so the node it
    talks to mirrors what it plays over WebSocket instead."""

    def test_ws_accept_matches_the_rfc_example(self):
        from audiomixing.webui import ws_accept

        # RFC 6455 section 1.3 - the one published test vector.
        self.assertEqual(ws_accept("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_ws_frame_encodes_all_three_length_forms(self):
        from audiomixing.webui import ws_frame

        self.assertEqual(ws_frame(b"abc")[:2], bytes([0x82, 3]))
        medium = ws_frame(b"x" * 200)
        self.assertEqual(medium[:4], bytes([0x82, 126, 0, 200]))
        large = ws_frame(b"y" * 70000)
        self.assertEqual(large[:2], bytes([0x82, 127]))
        self.assertEqual(struct.unpack(">Q", large[2:10])[0], 70000)
        self.assertEqual(ws_frame(b"", opcode=0xA)[:2], bytes([0x8A, 0]), "a pong frame")

    def test_tap_fans_out_to_every_listener(self):
        from audiomixing.audio.tap import AudioTap

        tap = AudioTap()
        first, second = tap.subscribe(), tap.subscribe()
        tap.publish([0.5, -0.5])
        self.assertEqual(tap.drain(first), tap.drain(second), "each listener gets the same audio")
        self.assertEqual(tap.drain(first), b"", "drain must empty the queue")
        tap.unsubscribe(second)
        tap.publish([0.1, 0.1])
        self.assertEqual(tap.drain(second), b"", "an unsubscribed listener stops receiving")

    def test_a_stalled_listener_cannot_grow_without_bound(self):
        """A phone paused in a background tab must not stall playback or eat memory."""
        from audiomixing.audio.tap import AudioTap

        tap = AudioTap(max_blocks=4)
        sid = tap.subscribe()
        for _ in range(50):
            tap.publish([0.1, 0.1])
        self.assertLessEqual(len(tap.drain(sid)), 4 * 2 * 2, "the queue must stay bounded")
        self.assertGreater(tap.stats()["dropped_blocks"], 0, "and the drops must be counted")

    def test_pcm16_clips_instead_of_wrapping(self):
        from audiomixing.audio.tap import to_pcm16

        values = struct.unpack("<5h", to_pcm16([0.0, 1.0, -1.0, 2.0, -2.0]))
        self.assertEqual(values, (0, 32767, -32767, 32767, -32767))

    def test_a_selector_from_another_backend_switches_the_spec(self):
        """`null`, `tone:1000` and `file:out.wav` live outside WASAPI.

        Without this the silent null sink - the only way to exercise the phone path
        without making a sound - could not be selected at all.
        """
        base = {"backend": "wasapi", "device": "@default", "loopback": True}
        self.assertEqual(audio_base.spec_for_selector(base, "null"),
                         {"backend": "null", "device": "null"})
        self.assertEqual(audio_base.spec_for_selector(base, "tone:1000")["backend"], "null")
        kept = audio_base.spec_for_selector(base, "耳机 (1MORE HQ51)")
        self.assertEqual(kept["backend"], "wasapi")
        self.assertTrue(kept.get("loopback"), "a normal selector keeps the base spec")
        self.assertEqual(audio_base.spec_for_selector(base, "")["device"], "@default")

    def test_write_paced_reports_every_block(self):
        from audiomixing.audio.base import write_paced

        seen: list[int] = []

        class _Sink:
            def write(self, samples) -> int:
                return len(samples) // CHANNELS

        frames = SAMPLE_RATE // 5
        write_paced(_Sink(), make_tone(1000.0, frames, 0.2, CHANNELS),
                    frames_per_block=480, on_block=lambda chunk: seen.append(len(chunk) // CHANNELS))
        self.assertEqual(sum(seen), frames, "every block must be reported exactly once")
        self.assertTrue(all(n <= 480 for n in seen))


class TestBluetoothBridge(unittest.TestCase):
    """Phones send audio over Bluetooth A2DP; the PC is driven through PowerShell.

    Python/WinRT cannot call `DeviceInformation.FindAllAsync` (every arity raises
    "Invalid parameter count"), and a hand-built device id is rejected with
    E_NOINTERFACE. Windows PowerShell 5.1 can call WinRT directly, which is why the
    bridge shells out instead of using the winrt packages.
    """

    def test_the_parser_accepts_both_json_shapes(self):
        from audiomixing import bluetooth as bt

        original = bt._run
        try:
            # PowerShell 5.1 renders a one-element array as a bare object.
            bt._run = lambda *a, **k: '[{"id":"a","name":"手机A","state":"Closed"}]'
            self.assertEqual([d["name"] for d in bt.list_devices()], ["手机A"])
            bt._run = lambda *a, **k: '{"id":"b","name":"手机B","state":"Open"}'
            self.assertEqual([d["name"] for d in bt.list_devices()], ["手机B"])
            bt._run = lambda *a, **k: 'not json at all'
            self.assertEqual(bt.list_devices(), [], "garbage must not raise")
            bt._run = lambda *a, **k: ''
            self.assertEqual(bt.list_devices(), [], "no output means no devices")
        finally:
            bt._run = original

    def test_the_listing_script_no_longer_runs_the_slow_pnp_query(self):
        """★ 2026-12-18 用户：「蓝牙模块老是进去的很慢」。

        实测整次枚举 4.5 秒，其中 `Get-PnpDevice -Class AudioEndpoint` 一个人就占
        **4.0 秒**；它只用来算 endpoint / hfp 两个布尔值。现在脚本只做 WinRT
        FindAllAsync（约 0.13 秒），两个布尔值改从 MMDevices 注册表读（约 3 毫秒）。
        """
        from audiomixing import bluetooth as bt

        self.assertIn("FindAllAsync", bt._LIST_SCRIPT)
        self.assertNotIn("Get-PnpDevice", bt._LIST_SCRIPT,
                         "4 秒的 PnP 查询必须从列表脚本里拿掉")

    def test_endpoint_flags_come_from_the_registry_with_word_boundaries(self):
        """端点 active / hfp 判定口径沿用旧 PnP 脚本：active + 词边界匹配。"""
        from audiomixing import bluetooth as bt

        rows = [
            {"name": "手机A A2DP SNK", "active": True},
            {"name": "手机B的平板 A2DP SNK", "active": True},
            {"name": "手机A Hands-Free HF Audio", "active": False},
        ]
        self.assertEqual(bt._endpoint_flags("手机A", rows), (True, False))
        self.assertEqual(bt._endpoint_flags("手机B", rows), (False, False),
                         "短名字不能把「手机B的平板」认成自己的端点")
        self.assertEqual(bt._endpoint_flags("不存在", rows), (False, False))
        rows.append({"name": "手机A Hands-Free HF Audio", "active": True})
        self.assertEqual(bt._endpoint_flags("手机A", rows), (True, True))

        original_run = bt._run
        try:
            bt._run = lambda *a, **k: '[{"id":"a","name":"手机A","state":"Closed"}]'
            with mock.patch.object(bt, "_mmdevice_rows", return_value=[
                    {"name": "手机A A2DP SNK", "active": True}]):
                row = bt.list_devices()[0]
            self.assertTrue(row["endpoint"], "脚本不再返回 endpoint 时要用注册表实测值")
        finally:
            bt._run = original_run

    def test_the_radio_state_script_awaits_instead_of_polling(self):
        """★ 2026-12-18：旧脚本轮询原始 `$op.Status`（在 PowerShell 里永远不完成），
        每次干等 3.15 秒再报错 → 永远 unknown；还会把 `/api/bluetooth` 拖慢 3.5 秒。
        现在用 AsTask 正确等待，实测 30ms 拿到状态（on / off）。"""
        from audiomixing import bluetooth as bt

        self.assertIn("GetRadiosAsync", bt._RADIO_SCRIPT)
        self.assertIn("IReadOnlyList[Windows.Devices.Radios.Radio]", bt._RADIO_SCRIPT)
        self.assertIn(".Wait(3000)", bt._RADIO_SCRIPT, "必须有超时上限")
        self.assertNotIn("while ($op.Status", bt._RADIO_SCRIPT, "不许再轮询原始 Status")

    def test_a_dead_helper_is_forgotten_instead_of_shown_as_connected(self):
        """The Windows endpoint outlives the phone, so it must never mean "connected".

        A phone switched off leaves its A2DP endpoint present (Windows still reports it
        as OK) and a helper that died leaves `open:Opened` behind. Neither may let the
        panel claim a connection: a user hit exactly that - the phone's Bluetooth was
        off, the panel said 已连接, and pressing 断开 changed nothing.
        """
        import json as _json

        from audiomixing import bluetooth as bt

        device = {"id": r"\\?\BTHENUM#x\SNK", "name": "手机A", "state": "Opened", "endpoint": True}
        original_run, original_dir = bt._run, bt._STATE_DIR
        try:
            bt._run = lambda *a, **k: _json.dumps(device)
            bt._STATE_DIR = _mkdtemp()
            key = bt._key(device["id"])
            (bt._STATE_DIR / ("%s.keep" % key)).write_text("1", encoding="utf-8")
            (bt._STATE_DIR / ("%s.pid" % key)).write_text("999999", encoding="utf-8")
            (bt._STATE_DIR / ("%s.status" % key)).write_text("open:Opened", encoding="utf-8")

            row = bt.list_devices()[0]
            self.assertEqual(row["link"], "off", "a dead helper must not read as connected")
            self.assertFalse(row["held"])
            self.assertTrue(row["endpoint"], "the endpoint flag is still reported, as a hint")
            self.assertFalse((bt._STATE_DIR / ("%s.status" % key)).exists(),
                             "stale files must be cleaned up, not left to mislead")
        finally:
            bt._run, bt._STATE_DIR = original_run, original_dir

    def test_open_sink_without_the_phone_media_endpoint_is_waiting(self):
        """2026-10-21 现场：面板写「正在接收手机声音」，实际一点声音都没有。

        helper 的 `open:Opened` 只说明电脑这边把 A2DP sink 打开了；手机可能只挂着
        连接/控制通路，Windows 的 `麦克风 (<手机> A2DP SNK)` 采集端点还没起来
        （endpoint=False）。这时必须是 waiting（黄色提示），不能是 connected。
        """
        from audiomixing import bluetooth as bt

        device = {"id": r"\\?\BTHENUM#x\SNK", "name": "手机A", "state": "open:Opened",
                  "endpoint": False, "held": True}
        original_dir = bt._STATE_DIR
        sandbox = pathlib.Path(tempfile.mkdtemp(prefix="audiomixing-bt-test-"))
        try:
            bt._STATE_DIR = sandbox
            key = bt._key(device["id"])
            (sandbox / (key + ".keep")).write_text("1", encoding="utf-8")
            (sandbox / (key + ".pid")).write_text(str(os.getpid()), encoding="utf-8")
            (sandbox / (key + ".status")).write_text("open:Opened", encoding="utf-8")

            row = bt._apply_live_states([dict(device)])[0]
            self.assertEqual(row["link"], "waiting",
                             "sink 打开但手机媒体端点没起来 → 不能报 connected")
            self.assertTrue(row["held"])
            self.assertFalse(row["endpoint"])

            device["endpoint"] = True
            row = bt._apply_live_states([dict(device)])[0]
            self.assertEqual(row["link"], "connected",
                             "手机媒体端点也起来了 → 才是 connected")
        finally:
            bt._STATE_DIR = original_dir
            shutil.rmtree(sandbox, ignore_errors=True)

    def test_connect_without_an_id_is_refused(self):
        from audiomixing import bluetooth as bt

        self.assertFalse(bt.connect("")["ok"])

    def test_the_helper_key_is_stable_and_path_safe(self):
        from audiomixing import bluetooth as bt

        device_id = r"\\?\BTHENUM#{0000110a-...#abc\SNK"
        first = bt._key(device_id)
        self.assertEqual(first, bt._key(device_id), "the same device must map to the same file")
        self.assertNotEqual(first, bt._key(device_id + "x"))
        self.assertTrue(first.isalnum(), "the temp filename must not carry path separators")

    # ---- ★ v2.41.3「常开」 ---------------------------------------------------

    def test_always_recycle_waits_until_the_audio_beat_is_stale(self):
        """★ 2.47.3：20 分钟到点先看心跳；正在放音时不许断开重连。

        真机观察器实测 22:29:04 / 22:49:05 每 20 分钟断一次 A2DP，听感是一声爆鸣。
        """
        from audiomixing import bluetooth as bt

        script = bt._ALWAYS_SCRIPT
        self.assertIn("AUDIOMIXING_BT_BEAT", script)
        self.assertIn("always:recycle:stale", script, "长时间没有音频时仍要回收治假死")
        self.assertIn("-not $busy", script)
        self.assertIn("600", script, "心跳 10 分钟内算有音频")
        at = script.index("always:recycle:stale")
        self.assertIn("-not $busy", script[max(0, at - 800):at],
                      "回收必须在「心跳过期」分支里，不能回到无条件回收")

    def test_helper_env_carries_the_audio_beat_path(self):
        from audiomixing import bluetooth as bt

        original = bt._STATE_DIR
        sandbox = _mkdtemp(prefix="audiomixing-bt-env-")
        try:
            bt._STATE_DIR = sandbox
            env = bt._helper_env("dev", sandbox / "x.keep", sandbox / "x.status")
            self.assertTrue(env["AUDIOMIXING_BT_BEAT"].endswith("audio-heartbeat"))
        finally:
            bt._STATE_DIR = original

    def test_always_on_tries_one_connection_then_keeps_waiting(self):
        """★ 2.42.1：按下「打开」主动尝试连接一次，然后继续常驻等待。

        和 v2.42 的区别：v2.42 只 StartAsync（不主动连）；2.42.1 用户要求省一步人工操作，
        所以第一次 StartAsync 之后调一次 Open()（与 connect()/_HOLD_SCRIPT 同一条链路），
        失败也不退出，继续等手机自己连。
        """
        from audiomixing import bluetooth as bt

        self.assertIn("StartAsync", bt._ALWAYS_SCRIPT)
        self.assertEqual(bt._ALWAYS_SCRIPT.count("$conn.Open()"), 1,
                         "「打开」只主动尝试连接一次，不能每轮都重连")
        self.assertIn("$triedOpen", bt._ALWAYS_SCRIPT,
                      "必须用一次性标记，保证只尝试一次")
        self.assertIn("$conn.Open()", bt._HOLD_SCRIPT,
                      "connect()/「智连」的主动连接链路仍然保留")

    def test_always_status_reads_only_the_helper_file(self):
        """常开状态只读助手写的状态文件，不做设备枚举（枚举会扰动正在保持的连接）。"""
        from audiomixing import bluetooth as bt

        original_dir, original_run = bt._STATE_DIR, bt._run
        sandbox = pathlib.Path(tempfile.mkdtemp(prefix="audiomixing-bt-always-"))
        try:
            bt._STATE_DIR = sandbox

            def no_enumerate(*a, **k):
                raise AssertionError("常开状态读取不许枚举蓝牙设备")

            bt._run = no_enumerate
            key = bt._key("dev-A")
            (sandbox / (key + ".status")).write_text("always:ready:Closed", encoding="utf-8")
            self.assertEqual(bt.always_status("dev-A"), "always:ready:Closed")
            self.assertEqual(bt.always_status("unknown"), "",
                             "没有状态文件就是空，不许去枚举")
        finally:
            bt._STATE_DIR, bt._run = original_dir, original_run
            shutil.rmtree(sandbox, ignore_errors=True)

    def test_always_mode_is_its_own_link_state_not_waiting(self):
        """常开待机不能显示成 waiting（「手机未连接」）—— 常开本来就不主动连手机。"""
        from audiomixing import bluetooth as bt

        original_dir = bt._STATE_DIR
        sandbox = pathlib.Path(tempfile.mkdtemp(prefix="audiomixing-bt-always-"))
        try:
            bt._STATE_DIR = sandbox
            key = bt._key("dev-A")
            (sandbox / (key + ".keep")).write_text("1", encoding="utf-8")
            (sandbox / (key + ".pid")).write_text(str(os.getpid()), encoding="utf-8")
            (sandbox / (key + ".status")).write_text("always:ready:Closed", encoding="utf-8")
            device = {"id": "dev-A", "name": "手机A", "state": "always:ready:Closed",
                      "endpoint": False}
            row = bt._apply_live_states([dict(device)])[0]
            self.assertTrue(row["always"])
            self.assertTrue(row["held"])
            self.assertEqual(row["link"], "always", "常开待机是独立状态，不是 waiting")

            device["endpoint"] = True
            row = bt._apply_live_states([dict(device)])[0]
            self.assertEqual(row["link"], "connected",
                             "手机自己连上来、媒体音频到了才是 connected")
        finally:
            bt._STATE_DIR = original_dir
            shutil.rmtree(sandbox, ignore_errors=True)

    def test_turning_always_off_clears_the_cached_always_state(self):
        """★ 2026-11-30 真机：关闭「常开」后不能还显示 always / always:open:Opened。

        缓存里的 link/state/always 是"握着助手"时写下的。助手退出后普通轮询命中
        缓存，旧代码只把 link 改成 off，面板看起来像"关闭没生效"。
        """
        from audiomixing import bluetooth as bt

        original_dir = bt._STATE_DIR
        sandbox = pathlib.Path(tempfile.mkdtemp(prefix="audiomixing-bt-off-"))
        try:
            bt._STATE_DIR = sandbox   # 没有任何 keep/pid：助手已经退出
            for link in ("always", "connected", "waiting"):
                device = {"id": "dev-A", "name": "手机A",
                          "state": "always:open:Opened", "link": link,
                          "always": True, "held": True, "endpoint": True}
                row = bt._apply_live_states([dict(device)])[0]
                self.assertEqual(row["link"], "off", "link=%s 必须过期" % link)
                self.assertFalse(row["held"])
                self.assertFalse(row["always"], "「常开」标记必须一起清掉")
                self.assertEqual(row["state"], "Closed")
        finally:
            bt._STATE_DIR = original_dir
            shutil.rmtree(sandbox, ignore_errors=True)

    def test_the_open_roster_round_trips_and_smart_link_is_gone(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        self.addCleanup(shutil.rmtree, str(path.parent), True)
        cfg = Config()
        cfg.bt_always = ["id-A", "id-B"]
        cfg.save(path)
        again = Config.load(path, create=False)
        self.assertEqual(again.bt_always, ["id-A", "id-B"],
                         "「打开」名单按设备 id 存，重启后仍生效")
        self.assertFalse(hasattr(again, "autoconnect"),
                         "★ v2.42：蓝牙「智连」整条下线，配置里不再有 autoconnect")

    def test_stop_helper_asks_for_graceful_exit_instead_of_killing_with_os_kill(self):
        """★ 2.46.30：Windows 的 os.kill(pid,0) 会杀进程，不能用于探活。"""
        from audiomixing import bluetooth as bt

        root = _mkdtemp("am-bt-stop-")
        pid_file = pathlib.Path(root) / "abc.pid"
        pid_file.write_text("12345", encoding="utf-8")
        sentinel = pathlib.Path(root) / "abc.keep"
        sentinel.write_text("1", encoding="utf-8")
        alive = {"value": True}
        sleeps = []
        with mock.patch.object(bt, "_alive", side_effect=lambda pid: alive["value"]), \
                mock.patch.object(bt.time, "sleep", side_effect=lambda s: sleeps.append(s)), \
                mock.patch.object(bt.os, "kill") as os_kill, \
                mock.patch.object(bt.subprocess, "run") as run:
            def fake_sleep(s):
                sleeps.append(s)
                if s == 0.2:
                    alive["value"] = False

            bt.time.sleep.side_effect = fake_sleep
            stopped = bt._stop_helper(pid_file, grace_s=1.0, settle_s=0.8)
        self.assertTrue(stopped)
        self.assertFalse(sentinel.exists(), "先删哨兵，脚本才会执行 conn.Close() 并退出")
        os_kill.assert_not_called()
        run.assert_not_called()
        self.assertIn(0.8, sleeps, "旧进程退出后要等待 Windows 释放端点")

    def test_a_stuck_starting_helper_is_not_reused_forever(self):
        from audiomixing import bluetooth as bt

        root = _mkdtemp("am-bt-starting-")
        device = "dev-A"
        key = bt._key(device)
        sentinel = pathlib.Path(root) / (key + ".keep")
        pid_file = pathlib.Path(root) / (key + ".pid")
        status_file = pathlib.Path(root) / (key + ".status")
        sentinel.write_text("1", encoding="utf-8")
        pid_file.write_text("123", encoding="utf-8")
        status_file.write_text("always:starting", encoding="utf-8")
        old = time.time() - 60
        os.utime(pid_file, (old, old))
        launched = []
        with mock.patch.object(bt, "_STATE_DIR", pathlib.Path(root)), \
                mock.patch.object(bt, "_alive", return_value=True), \
                mock.patch.object(bt, "_stop_helper", return_value=True) as stop, \
                mock.patch.object(bt, "_launch", side_effect=lambda *a: (
                    launched.append(a),
                    {"proc": types.SimpleNamespace(pid=456), "log_file": status_file})[1]), \
                mock.patch.object(bt.time, "sleep", return_value=None):
            result = bt.always_on(device)
        stop.assert_called_once()
        self.assertEqual(len(launched), 1)
        self.assertFalse(result.get("reused"))

    def test_restart_aborts_when_old_helper_does_not_stop(self):
        """旧连接没释放时不能继续叠加新 helper。"""
        from types import SimpleNamespace

        from audiomixing import bluetooth as bt
        from audiomixing import webui

        cfg = SimpleNamespace(bt_always=["dev-A"], save=lambda strict=False: None)
        api = webui.AudioMixingApi.__new__(webui.AudioMixingApi)
        api.node = SimpleNamespace(config=cfg)
        opened = []
        with mock.patch.object(bt, "always_off", return_value={
                "ok": False, "state": "busy", "error": "old helper still running"}), \
                mock.patch.object(bt, "always_on",
                                  side_effect=lambda device_id: opened.append(device_id)):
            result = api.bluetooth_always({"id": "dev-A", "restart": True})
        self.assertFalse(result["ok"])
        self.assertEqual(opened, [])

    def test_restart_stops_the_old_helper_and_arms_a_new_one(self):
        """★ 2.46.13：「重启」= 先停旧助手，再按打开链路重新挂；名单必须保留。

        不能用前端先 close 再 open 拼出来：那会把设备从 bt_always 里删掉再写回，
        中途失败就会丢掉用户的「打开」设置。
        """
        from types import SimpleNamespace

        from audiomixing import bluetooth as bt
        from audiomixing import webui

        class FakeCfg:
            bt_always = ["dev-A"]
            saved = False

            def save(self, strict=False):
                self.saved = True

        cfg = FakeCfg()
        api = webui.AudioMixingApi.__new__(webui.AudioMixingApi)
        api.node = SimpleNamespace(config=cfg)
        calls = []
        original_off, original_on = bt.always_off, bt.always_on
        try:
            bt.always_off = lambda device_id: (calls.append(("off", device_id)),
                                              {"ok": True, "state": "off"})[1]
            bt.always_on = lambda device_id: (calls.append(("on", device_id)),
                                             {"ok": True, "state": "always:ready:Closed"})[1]
            result = api.bluetooth_always({"id": "dev-A", "restart": True})
        finally:
            bt.always_off, bt.always_on = original_off, original_on

        self.assertEqual(calls, [("off", "dev-A"), ("on", "dev-A")],
                         "必须先停旧助手，再重新挂")
        self.assertEqual(cfg.bt_always, ["dev-A"], "重启不是关闭，名单必须原样保留")
        self.assertTrue(cfg.saved)
        self.assertTrue(result.get("restarted"))


class TestBluetoothAutoRestartOnReconnect(unittest.TestCase):
    """★ 2026-12-19 用户需求：手机蓝牙离开后重新连回电脑，如果对应的电脑蓝牙卡片原本就是
    「打开」状态，就自动重启该设备的接收端（常开助手）；原本「关闭」的卡片不做任何动作。"""

    def _make_node(self, always):
        from audiomixing.engine import AudioMixingNode

        node = AudioMixingNode.__new__(AudioMixingNode)
        node.config = types.SimpleNamespace(bt_always=list(always))
        node.log = []
        node._bt_link_seen = {}
        node._bt_link_lock = threading.RLock()
        node._bt_link_poll_at = 0.0
        return node

    @staticmethod
    def _map(connected: bool):
        return {"5CA06CCA0A6E": {"mac": "5CA06CCA0A6E", "name": "手机A",
                                 "address": "5C:A0:6C:CA:0A:6E", "connected": connected}}

    def test_physical_state_matches_card_by_mac_then_name_fallback(self):
        from audiomixing import bluetooth as bt

        device_id = (r"\\?\BTHENUM#{0000110a-0000-1000-8000-00805f9b34fb}"
                     r"_VID&0001004c_PID&0001#b&62612bf&0&5CA06CCA0A6E_C00000000#{x}\SNK")
        yes = self._map(True)
        no = self._map(False)
        self.assertTrue(bt.device_physical_state(device_id, map_data=yes))
        self.assertFalse(bt.device_physical_state(device_id, map_data=no))
        self.assertIsNone(bt.device_physical_state(r"\\?\BTHENUM#x\SNK", map_data=yes),
                          "解析不出地址又不给名字时不能猜")
        self.assertTrue(bt.device_physical_state(r"\\?\BTHENUM#x\SNK", name=" 手机a ",
                                                map_data=yes),
                        "地址解析不出来时按归一化名字兜底")
        self.assertIsNone(bt.device_physical_state(device_id, map_data={}),
                          "没有蓝牙 API / 没有适配器时返回未知")
        self.assertIsInstance(bt.physical_bluetooth_devices(), list)

    def test_open_card_reconnect_triggers_auto_restart_once(self):
        from audiomixing import bluetooth as bt

        node = self._make_node(["dev-A"])
        calls = []
        node._spawn_bt_auto_restart = (
            lambda did, shown, action="reconnect": calls.append((did, shown, action)))
        with mock.patch.object(bt, "physical_connection_map", return_value=self._map(True)), \
                mock.patch.object(bt, "device_physical_state",
                                  side_effect=[True, False, True]), \
                mock.patch.object(node, "_bt_card_names", return_value={"dev-A": "手机A"}):
            node._bt_reconnect_tick(now=100.0)   # 基线：手机连着 → 不动作
            node._bt_reconnect_tick(now=102.0)   # 手机离开，蓝牙断开
            node._bt_reconnect_tick(now=104.0)   # 手机回来，蓝牙重连（离开 2s ≥ 1.5s）
        self.assertEqual(calls, [("dev-A", "手机A", "reconnect")])
        self.assertIn("重新连回电脑", node.log[-1], "日志要写清是重连触发的自动重启")
        # 之后一直保持连接：不能反复重启
        with mock.patch.object(bt, "physical_connection_map", return_value=self._map(True)), \
                mock.patch.object(bt, "device_physical_state", return_value=True):
            node._bt_reconnect_tick(now=106.0)
        self.assertEqual(len(calls), 1, "一直连着不能再触发")

    def test_closed_card_does_nothing_even_when_phone_reconnects(self):
        from audiomixing import bluetooth as bt

        node = self._make_node([])           # 卡片原本就是关闭（不在 bt_always）
        calls = []
        node._spawn_bt_auto_restart = lambda *a, **k: calls.append(a)
        with mock.patch.object(bt, "physical_connection_map", return_value=self._map(True)), \
                mock.patch.object(bt, "device_physical_state",
                                  side_effect=[True, False, True]):
            node._bt_reconnect_tick(now=100.0)
            node._bt_reconnect_tick(now=102.0)
            node._bt_reconnect_tick(now=104.0)
        self.assertEqual(calls, [], "关闭的蓝牙卡片绝不能因为手机重连而被打开/重启")
        self.assertEqual(node.config.bt_always, [])
        self.assertEqual(node._bt_link_seen, {})

    def test_brief_bluetooth_blip_does_not_restart(self):
        from audiomixing import bluetooth as bt

        node = self._make_node(["dev-A"])
        calls = []
        node._spawn_bt_auto_restart = lambda *a, **k: calls.append(a)
        with mock.patch.object(bt, "physical_connection_map", return_value=self._map(True)), \
                mock.patch.object(bt, "device_physical_state",
                                  side_effect=[True, False, True]):
            node._bt_reconnect_tick(now=100.0)
            node._bt_reconnect_tick(now=101.0)   # 断开
            node._bt_reconnect_tick(now=102.0)   # 只断了 1 秒 < 1.5 秒
        self.assertEqual(calls, [], "蓝牙射频抖动/瞬时断开不能误触发重启")

    def test_opened_while_phone_away_restarts_when_phone_returns(self):
        from audiomixing import bluetooth as bt

        node = self._make_node(["dev-A"])
        calls = []
        node._spawn_bt_auto_restart = (
            lambda did, shown, action="reconnect": calls.append((did, shown, action)))
        with mock.patch.object(bt, "physical_connection_map", return_value=self._map(False)), \
                mock.patch.object(bt, "device_physical_state", side_effect=[False, True]), \
                mock.patch.object(node, "_bt_card_names", return_value={"dev-A": "手机A"}):
            node._bt_reconnect_tick(now=100.0)   # 打开时手机不在 → 基线为断开
            node._bt_reconnect_tick(now=103.0)   # 手机回来连上
        self.assertEqual(calls, [("dev-A", "手机A", "reconnect")])

    def test_no_bluetooth_api_or_map_never_acts(self):
        from audiomixing import bluetooth as bt

        node = self._make_node(["dev-A"])
        calls = []
        node._spawn_bt_auto_restart = lambda *a, **k: calls.append(a)
        with mock.patch.object(bt, "physical_connection_map", return_value={}):
            node._bt_reconnect_tick(now=100.0)
            node._bt_reconnect_tick(now=102.0)
            node._bt_reconnect_tick(now=104.0)
        self.assertEqual(calls, [], "拿不到蓝牙物理状态时不能猜测动作")

    def test_auto_restart_worker_restarts_via_off_then_on_and_respects_close(self):
        from audiomixing import bluetooth as bt

        node = self._make_node(["dev-A"])
        calls = []
        with mock.patch.object(bt, "always_off",
                               side_effect=lambda did: (calls.append(("off", did)),
                                                        {"ok": True, "state": "off"})[1]), \
                mock.patch.object(bt, "always_on",
                                  side_effect=lambda did: (calls.append(("on", did)),
                                                           {"ok": True,
                                                            "state": "always:ready:Closed"})[1]):
            node._bt_auto_restart_worker("dev-A", "手机A", "reconnect")
        self.assertEqual(calls, [("off", "dev-A"), ("on", "dev-A")],
                         "自动重启必须和面板「重启」完全同一条链路：先停旧助手，再重新挂上")
        self.assertTrue(any("已自动重启蓝牙「手机A」" in line for line in node.log))
        self.assertEqual(node.config.bt_always, ["dev-A"], "自动重启不动「打开」名单")

        # 用户在自动重启期间点了「关闭」：绝不能重新打开
        node2 = self._make_node(["dev-A"])

        def off_then_user_closes(did):
            node2.config.bt_always = []
            return {"ok": True, "state": "off"}

        with mock.patch.object(bt, "always_off", side_effect=off_then_user_closes), \
                mock.patch.object(bt, "always_on",
                                  side_effect=AssertionError("关闭后不许重新打开")):
            node2._bt_auto_restart_worker("dev-A", "手机A", "reconnect")
        self.assertTrue(any("已取消" in line for line in node2.log))

        # 旧助手没退出：不能盲目再起一个（会和旧连接互相抢占）
        node3 = self._make_node(["dev-A"])
        with mock.patch.object(bt, "always_off",
                               return_value={"ok": False, "error": "old helper busy"}), \
                mock.patch.object(bt, "always_on",
                                  side_effect=AssertionError("旧助手没退不能开新的")):
            node3._bt_auto_restart_worker("dev-A", "手机A", "reconnect")
        self.assertTrue(any("没成功" in line for line in node3.log))

    def test_failed_auto_restart_is_retried_with_limit(self):
        from audiomixing import bluetooth as bt

        node = self._make_node(["dev-A"])
        calls = []
        node._spawn_bt_auto_restart = (
            lambda did, shown, action="reconnect": calls.append(action))
        with mock.patch.object(bt, "physical_connection_map", return_value=self._map(True)), \
                mock.patch.object(bt, "device_physical_state",
                                  side_effect=[True, False, True]):
            node._bt_reconnect_tick(now=100.0)
            node._bt_reconnect_tick(now=102.0)
            node._bt_reconnect_tick(now=104.0)
        self.assertEqual(calls, ["reconnect"])
        # 模拟这次重启失败，状态机安排 15 秒后重试，且最多重试到上限
        with mock.patch.object(bt, "always_off",
                               return_value={"ok": False, "error": "old helper busy"}):
            with node._bt_link_lock:
                node._bt_link_seen["dev-A"]["restarting"] = False
            node._bt_auto_restart_worker("dev-A", "手机A")
            with node._bt_link_lock:
                node._bt_link_seen["dev-A"]["last_restart_at"] = 104.0
                node._bt_link_seen["dev-A"]["next_retry_at"] = 120.0
            node._bt_reconnect_observe("dev-A", "手机A", True, 104.0 + 20.0)
        self.assertEqual(calls, ["reconnect", "retry"])
        # 连续失败到最大次数后不再重试
        with node._bt_link_lock:
            node._bt_link_seen["dev-A"]["restarting"] = False
            node._bt_link_seen["dev-A"]["attempts"] = 3
        node._bt_reconnect_observe("dev-A", "手机A", True, 104.0 + 100.0)
        self.assertEqual(calls, ["reconnect", "retry"])


class TestLocalLoop(unittest.TestCase):
    """The single-machine path: capture -> render on this PC, no LAN at all.

    This is how a phone arriving over Bluetooth reaches this machine's headphones, and
    it is checked with built-in devices only (a tone generator as the source, the
    silent null sink as the output), so it needs no phone and makes no sound.
    """

    def test_the_local_loop_carries_capture_into_render(self):
        from audiomixing.audio.local import LocalLoop
        from audiomixing.audio.tap import AudioTap

        source = audio_base.open_source({"backend": "null", "device": "tone:1000"})
        sink = audio_base.open_sink({"backend": "null", "device": "null"})
        tap = AudioTap()
        sid = tap.subscribe()
        loop = LocalLoop(source, sink, gain=0.5, tap=tap)
        loop.start()
        time.sleep(1.0)
        loop.stop()
        time.sleep(0.2)
        info = loop.describe()
        self.assertTrue(info["ready"], info["error"])
        self.assertGreater(info["frames"], 38000, "it must move real-time amounts of audio")
        self.assertLess(info["frames"], 58000)
        self.assertGreater(info["peak"], 0.01, "audio must actually flow through it")
        self.assertLess(info["peak"], 0.3, "and the gain must have been applied")
        self.assertGreater(len(tap.drain(sid)), 0, "the phone listener page hears it too")

    def test_a_loop_that_cannot_open_reports_instead_of_crashing(self):
        from audiomixing.audio.local import LocalLoop

        class _Broken:
            endpoint_name = "broken"

            def start(self):
                raise OSError("device in use")

            def stop(self):
                pass

            def read(self):
                return None

            def write(self, samples):
                return 0

        loop = LocalLoop(_Broken(), _Broken())
        loop.start()
        loop.join(timeout=3)
        self.assertFalse(loop.describe()["ready"])
        self.assertIn("device in use", loop.describe()["error"])


class TestStartupPreset(unittest.TestCase):
    """Startup presets: arm the 「打开」 roster, restore the channel switches.

    ★ v2.42：蓝牙「智连」(autoconnect) 已整条下线（和「打开」重复）。启动时唯一会碰
    蓝牙的动作，就是按 bt_always（设备 id）挂常驻接收端，而且**不许枚举**
    —— `bluetooth.py` 写明枚举会扰动正在保持的连接。手机连不连是手机那边的事。
    """

    def setUp(self):
        cfg = Config()
        cfg.node_id = "11111111-1111-1111-1111-111111111111"
        cfg.name = "本机"
        cfg.autostart = False
        self.cfg = cfg
        self.node = AudioMixingNode(cfg, simulate=True)
        self.addCleanup(self.node.stop)

    def test_the_open_roster_arms_resident_receivers_without_enumerating(self):
        from audiomixing import bluetooth as bt

        armed: list[str] = []
        original_always, original_cached = bt.always_on, bt.list_devices_cached

        def no_enumeration(*a, **k):
            raise AssertionError("启动「打开」时不许枚举蓝牙设备")

        try:
            bt.always_on = lambda device_id: (
                armed.append(device_id), {"ok": True, "state": "always:ready:Closed"})[1]
            bt.list_devices_cached = no_enumeration
            done = self.node._bt_always(["id-A", "id-B"])
        finally:
            bt.always_on, bt.list_devices_cached = original_always, original_cached

        self.assertEqual(armed, ["id-A", "id-B"], "按持久名单逐个挂常驻接收端")
        self.assertEqual(done, ["id-A", "id-B"])

    def test_an_empty_roster_touches_no_phone(self):
        from audiomixing import bluetooth as bt

        armed: list[str] = []
        original = bt.always_on
        try:
            bt.always_on = lambda device_id: (armed.append(device_id), {"ok": True})[1]
            self.assertEqual(self.node._bt_always([]), [])
        finally:
            bt.always_on = original
        self.assertEqual(armed, [], "没点过「打开」的手机，一个都不许碰")

    def test_the_preset_survives_a_config_round_trip(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        self.addCleanup(shutil.rmtree, str(path.parent), True)
        self.cfg.bt_always = ["id-A", "id-B"]
        self.cfg.broadcast = True
        self.cfg.listen = False
        self.cfg.save(path)
        again = Config.load(path, create=False)
        self.assertEqual(again.bt_always, ["id-A", "id-B"])
        self.assertTrue(again.broadcast, "广播状态必须在下一次启动时恢复")
        self.assertFalse(again.listen, "广播与收听严格互斥")
        # ★ 2.46.25：收听也能单独回来 —— 互斥之后不再有"两个都开"的状态。
        self.cfg.broadcast = False
        self.cfg.listen = True
        self.cfg.save(path)
        again = Config.load(path, create=False)
        self.assertFalse(again.broadcast)
        self.assertTrue(again.listen, "收听状态必须在下一次启动时恢复")
        # ★ 2.46.25：老配置里的"会议模式"（两个都开）读回来只保留广播。
        self.cfg.broadcast = True
        self.cfg.listen = True
        self.cfg.save(path)
        again = Config.load(path, create=False)
        self.assertTrue(again.broadcast)
        self.assertFalse(again.listen, "广播与收听严格互斥，老配置也要归一")


class TestNetworkMic(unittest.TestCase):
    """A phone's audio arrives as PCM over the node's web port.

    It then has to behave like any other capture device, because that is what makes the
    whole pipeline - channel source, local pass-through, broadcast - work with a phone
    that has no way of joining the UDP audio plane at all.
    """

    def _push_tone(self, mic, freq=1000.0, amp=12000, frames=4800):
        buf = array("h")
        for i in range(frames):
            buf.append(int(amp * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)))
        mic.push(buf.tobytes())

    def test_pushed_audio_reads_back_as_a_real_capture_device(self):
        from audiomixing.audio.backends import netmic

        mic = netmic.open_mic("测试手机", SAMPLE_RATE)
        try:
            # A device only becomes visible after a quarter of a second of audio, so
            # the app's 100 ms connectivity probe never turns into a phantom entry.
            for _ in range(6):
                self._push_tone(mic)
            state = mic.describe()
            # The queue is capped on purpose: a listener wants to be current, and a deep
            # backlog is felt as delay rather than as safety. Asserted as a range - the
            # exact sample count depends on when the last push crossed the cap.
            self.assertLessEqual(state["queued_frames"], netmic.MAX_QUEUED_FRAMES)
            self.assertGreater(state["queued_frames"], 0)
            self.assertTrue(state["live"])
            names = [d.name for d in audio_base.list_all_devices()
                     if d.backend == "netmic" and d.kind == audio_base.KIND_SOURCE]
            self.assertIn("测试手机", names, "it must show up in every device picker")

            mic.start()
            got = array("f")
            deadline = time.time() + 0.4
            while time.time() < deadline:
                got.extend(mic.read())
            self.assertGreater(len(got), 20000, "it must run at real time")
            from audiomixing.audio.format import peak as _peak

            self.assertAlmostEqual(_peak(got), 12000 / 32768.0, places=2)
            self.assertAlmostEqual(measure_frequency(got), 1000.0, delta=30.0)
        finally:
            netmic.close_mic("测试手机", mic)
        self.assertNotIn("测试手机", [d.name for d in audio_base.list_all_devices()])

    def test_a_phone_that_stops_sending_is_dropped(self):
        """Walking out of Wi-Fi range must not leave a dead device in the pickers."""
        from audiomixing.audio.backends import netmic

        mic = netmic.open_mic("走远的手机", SAMPLE_RATE)
        try:
            self._push_tone(mic, frames=14400)   # over the visibility threshold
            self.assertIn("走远的手机", [d.name for d in audio_base.list_all_devices()])
            mic.last_push -= netmic.STALE_S + 1
            netmic.reap()
            self.assertNotIn("走远的手机", [d.name for d in audio_base.list_all_devices()])
        finally:
            netmic.close_mic("走远的手机", mic)

    def test_an_odd_byte_count_does_not_corrupt_the_stream(self):
        from audiomixing.audio.backends import netmic

        mic = netmic.open_mic("半字节手机", SAMPLE_RATE)
        try:
            self.assertEqual(mic.push(b"\x01\x02\x03"), 1, "the trailing odd byte is dropped")
            self.assertEqual(mic.describe()["queued_frames"], 1)
        finally:
            netmic.close_mic("半字节手机", mic)


class TestLowLatencyCushions(unittest.TestCase):
    """低延迟改造的门禁：50ms 麦克风缓冲 + WASAPI 10ms 失败回退。"""

    def test_short_blocks_keep_a_short_cushion_and_long_blocks_grow_it(self):
        from audiomixing.audio.backends import netmic

        mic = netmic.open_mic("低延迟测试机", SAMPLE_RATE)
        try:
            base = mic.cushion_frames
            self.assertEqual(base, netmic.JITTER_FRAMES)
            self.assertLessEqual(base, int(SAMPLE_RATE * 0.06),
                                 "20ms 块的默认麦克风缓冲必须 ≤60ms")
            mic.push(array("h", [0] * 960).tobytes())          # 20ms
            self.assertEqual(mic.cushion_frames, base, "20ms 块不该把缓冲撑大")
            mic.push(array("h", [0] * 4800).tobytes())         # 100ms（老手机）
            self.assertGreaterEqual(mic.describe()["cushion_ms"], 140.0,
                                    "100ms 块必须抬高缓冲，否则每块末尾都会饿死")
            self.assertLessEqual(netmic.MAX_QUEUED_FRAMES, int(SAMPLE_RATE * 0.20) + 1,
                                 "队列上限必须收紧到 200ms，不能积到 400ms")
        finally:
            netmic.close_mic("低延迟测试机", mic)

    def test_netmic_cushion_follows_observed_gaps(self):
        """干净 20ms 块保持 50ms；出现 90ms 的 p95 间隔才涨，连续干净再慢慢收。"""
        from audiomixing.audio.backends import netmic

        mic = netmic.open_mic("自适应测试机", SAMPLE_RATE)
        try:
            now = time.monotonic()
            with mic._lock:
                mic._gap_times.clear()
                mic._gap_times.extend([20.0] * 100)
                mic._last_cushion_check = 0.0
                mic.underruns = 0
                mic._adapt_cushion(now)
            self.assertLessEqual(mic.describe()["cushion_ms"], 60.0,
                                 "干净链路不许自己加深缓冲")

            with mic._lock:
                mic._gap_times.clear()
                mic._gap_times.extend([20.0] * 95 + [90.0] * 5)
                mic._last_cushion_check = 0.0
                mic._adapt_cushion(now + 1.0)
            self.assertGreaterEqual(mic.describe()["cushion_ms"], 100.0,
                                    "p95 到 90ms 时必须把缓冲抬上去")

            with mic._lock:
                mic._gap_times.clear()
                mic._gap_times.extend([20.0] * 100)
                mic.underruns = 0
                for i in range(12):
                    mic._last_cushion_check = now + 1.0 + i
                    mic._adapt_cushion(now + 2.0 + i)
            self.assertGreaterEqual(mic.describe()["cushion_ms"], 50.0)
            self.assertLess(mic.describe()["cushion_ms"], 110.0,
                            "连续干净 10 秒后要开始往回收")

            before = mic.describe()["cushion_ms"]
            with mic._lock:
                mic._gap_times.clear()
                mic._gap_times.extend([20.0] * 20 + [2000.0] * 5)
                mic._last_cushion_check = 0.0
                mic._adapt_cushion(now + 30.0)
            self.assertLessEqual(mic.describe()["cushion_ms"], before,
                                 "手机停发 2 秒是暂停，不该当成网络抖动撑大缓冲")
        finally:
            netmic.close_mic("自适应测试机", mic)

    @unittest.skipUnless(sys.platform == "win32", "WASAPI is Windows-only")
    def test_wasapi_falls_back_to_20ms_when_10ms_is_rejected(self):
        from audiomixing.audio.backends import wasapi

        class FakeClient:
            def __init__(self, accept_ms):
                self.accept_ms = accept_ms
                self.durations = []

            def initialize(self, mode, flags, duration, period, fmt, session=None):
                self.durations.append(duration)
                if duration < self.accept_ms * wasapi.REFTIMES_PER_MS:
                    raise OSError("device rejects the short period")

        fast = FakeClient(wasapi.ENGINE_BUFFER_MS)
        self.assertEqual(wasapi._initialize_capture(fast, 0, 0), 10)
        self.assertEqual(fast.durations, [10 * wasapi.REFTIMES_PER_MS])

        slow = FakeClient(wasapi.ENGINE_BUFFER_FALLBACK_MS)
        self.assertEqual(wasapi._initialize_capture(slow, 0, 0), 20)
        self.assertEqual(slow.durations,
                         [10 * wasapi.REFTIMES_PER_MS, 20 * wasapi.REFTIMES_PER_MS])


class TestNoMachineSpecificCode(unittest.TestCase):
    """Nothing may key off one particular machine's hardware.

    Test fixtures may use realistic names - they exercise parsing and matching. Shipped
    code may not: a hint that reads "the output is currently <my headset>" is wrong the
    moment somebody else installs this, and a branch on a device name is wrong
    everywhere. This keeps that promise from eroding.
    """

    FORBIDDEN = [
        "1MORE", "瘾控", "悦瘾", "红腕", "真我", "M332BF", "OPPO Enco", "EDIFIER",
        "Senary", "RZ616", "2024TSJ", "2025BJB", "192.168.0.108", "192.168.0.109",
    ]

    # Third-party product names are a different thing from one user's hardware: they are
    # hints that apply to anyone who happens to have that product installed. The one
    # place that uses them is the virtual-endpoint heuristic, which prefers a real
    # speaker when Windows' default is a remote-desktop/streaming shim. Listing the
    # exception here keeps it visible instead of implicit - and name-based detection is
    # still a heuristic, so a structural signal (endpoint form factor) would be better.
    PRODUCT_HINTS = {
        "engine.py": {"Steam Streaming", "WO Mic"},
    }

    def test_the_shipped_package_names_no_particular_machine(self):
        root = pathlib.Path(__file__).resolve().parent.parent / "audiomixing"
        offenders: list[str] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in (".py", ".html", ".js"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            allowed = self.PRODUCT_HINTS.get(path.name, set())
            for name in self.FORBIDDEN:
                if name in text and name not in allowed:
                    offenders.append("%s mentions %r" % (path.relative_to(root), name))
        self.assertEqual(offenders, [], "shipped code is specialised to one machine: %s" % offenders)


class TestWedgedCapture(unittest.TestCase):
    """A source whose read() never returns used to freeze the pipeline silently."""

    def test_a_capture_that_never_produced_a_block_is_wedged(self):
        from audiomixing.audio.capture import WEDGED_AFTER_S, _Capture

        class _Blocked:
            name = "blocked"
            sample_rate = SAMPLE_RATE
            channels = CHANNELS

            def start(self): pass
            def read(self): return None
            def stop(self): pass
            def describe(self): return {}

        cap = _Capture({"backend": "test"}, _Blocked(), lambda spec: _Blocked())
        cap.consumers = 1
        cap.created_at = time.monotonic() - (WEDGED_AFTER_S + 1)
        self.assertTrue(cap.wedged(), "no block, someone waiting, too long: it is stuck")
        cap.blocks_read = 5
        self.assertFalse(cap.wedged(), "a capture that works is never dropped")
        cap.blocks_read = 0
        cap.closed = True
        self.assertFalse(cap.wedged(), "a closed capture is reaped, not rebuilt")


    def test_a_module_lock_is_never_taken_twice(self):
        """Calling a lock-taking helper from inside that same lock deadlocks the node.

        This is not hypothetical: /api/mic held the netmic lock and then called
        netmic.active(), which takes it again - a plain Lock is not reentrant, so the
        thread never let go and the whole node stopped answering until it was restarted.
        The check is precise on purpose: it looks for calls to functions that are known
        to take that lock, so it does not cry wolf about every `with self._lock:`.
        """
        import pathlib as _path
        import re as _re

        root = _path.Path(__file__).resolve().parent.parent / "audiomixing"
        # Which functions of each module take that module's lock?
        takers: dict[str, set[str]] = {}
        sources: dict[str, str] = {}
        for path in sorted(root.rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            sources[path.stem] = text
            names: set[str] = set()
            current = ""
            for line in text.split("\n"):
                if _re.match(r"\s*def ", line):
                    current = line.strip().split("(")[0].replace("def ", "")
                elif "with _LOCK" in line and current:
                    names.add(current)
            takers[path.stem] = names

        offenders: list[str] = []
        for name, text in sources.items():
            lines = text.split("\n")
            for index, line in enumerate(lines):
                match = _re.search(r"with\s+([A-Za-z_][A-Za-z0-9_]*)\._LOCK\s*:", line)
                if not match:
                    continue
                owner = match.group(1)
                indent = len(line) - len(line.lstrip())
                helpers = takers.get(owner, set())
                if not helpers:
                    continue
                for follow in lines[index + 1:]:
                    if follow.strip() and (len(follow) - len(follow.lstrip())) <= indent:
                        break
                    for helper in sorted(helpers):
                        if "%s.%s(" % (owner, helper) in follow:
                            offenders.append("%s:%d calls %s.%s() while holding its lock"
                                             % (name + ".py", index + 1, owner, helper))
        self.assertEqual(offenders, [], "nested module lock: %s" % offenders)

    def test_inputs_lists_every_path(self):
        """Every path must appear, otherwise a Bluetooth phone is invisible again.

        The panel used to show only the Wi-Fi phones, so a phone feeding audio over
        Bluetooth was missing from the machine's own status even while the Bluetooth
        card showed it playing.
        """
        from audiomixing import bluetooth as bt_mod
        from audiomixing import config as config_mod
        from audiomixing import engine as engine_mod

        node = engine_mod.AudioMixingNode(config_mod.Config(), audio_port=free_udp_port(),
                                       discovery_port=free_udp_port(), simulate=True)
        try:
            node.devices = []
            real = bt_mod.cached_devices

            def fake():
                return [
                    {"name": "电话A", "link": "connected"},
                    {"name": "电话B", "link": "hfp"},
                    {"name": "电话C", "link": "off"},
                    {"name": "电话D", "link": "waiting"},
                ]

            bt_mod.cached_devices = fake
            try:
                inputs = node.inputs_state()
            finally:
                bt_mod.cached_devices = real
            paths = {item["path"] for item in inputs}
            names = {item["name"] for item in inputs}
            self.assertIn("bluetooth", paths, "a connected phone must be listed")
            self.assertIn("电话A", names, "connected phone missing")
            self.assertIn("电话B", names, "hands-free link must be listed too")
            self.assertNotIn("电话C", names, "an off phone must not be listed")
            self.assertNotIn("电话D", names, "a phone only being waited for is not sending")
            labels = {item["name"]: item["path_label"] for item in inputs}
            self.assertIn("通话通路", labels.get("电话B", ""),
                          "hands-free is a different, lower-quality path and must say so")
        finally:
            node.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)

class TestTodayRegressions(unittest.TestCase):
    """今天真实出过的问题，钉在这里，避免再犯。

    每一条都对应一次现场故障：
      * 删掉路由之后发送端还在跑 —— 界面上就是一行"残留"，对端收不到东西；
      * 同一块设备被广播和点对点各开一路采集 —— 两路抢设备，声音时有时无；
      * 默认播放后端被解析成 "file" —— 两台电脑的声音全被写进文件，一点声音都没有。
    """

    def setUp(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "self"
        cfg.routes = []
        cfg.broadcast = False
        cfg.listen = False
        self.node = AudioMixingNode(cfg, audio_port=47899, discovery_port=47898, simulate=False)
        self.node.devices = []

    def test_removing_a_route_stops_its_sender(self) -> None:
        """删掉路由后，sender.sessions 里不能再留着它。"""
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["*"], "gain": 1.0}],
                            persist=False)
        self.node.apply_routes()
        # 没有可用的对端，所以不会有会话；直接造一个假的来验证清理逻辑。
        class _Fake:
            host = "127.0.0.1"
            port = 47831
            node_id = "peer-x"
            source_name = "@default"
            started_at = 0.0

            def stats(self):
                return {"bytes": 0}

            def stop(self):
                pass

        self.node.sender.sessions["r1|peer-x"] = _Fake()
        self.node.apply_routes()
        self.assertNotIn("r1|peer-x", self.node.sender.sessions,
                         "路由被删后，它的发送端必须被停掉")

    def test_a_zero_byte_session_on_a_stale_route_is_swept(self) -> None:
        """路由已标失效、且零字节的会话必须被清掉。

        现场就是这样：界面上挂着一行 0 B 的残留，路由已经失效，但对端每次推路由表
        又会把它带回来。判定标准是"失效 + 零字节"，不是"只要零字节"——在线路由的
        静音回环源零字节是正常的（2.46.19 的 pad 诊断包）。
        """
        class _Fake:
            host = "127.0.0.1"
            port = 47831
            source_name = "@default"
            started_at = 0.0

            def stats(self):
                return {"bytes": 0}

            def stop(self):
                pass

        self.node.routes = [{"id": "keep", "from": ["self"], "to": ["*"], "gain": 1.0}]
        self.node._stale_route_ids = {"keep"}
        self.node.sender.sessions["keep|peer-z"] = _Fake()
        self.node._sweep_dead_senders()
        self.node._session_first_seen["keep|peer-z"] = time.time() - 30.0
        self.node._sweep_dead_senders()
        self.assertNotIn("keep|peer-z", self.node.sender.sessions,
                         "失效路由上的零字节会话必须被清掉，哪怕路由表里还留着它的名字")

    def test_a_live_silent_route_is_not_swept(self) -> None:
        """在线路由的回环源可以暂时零字节（系统没放声音），不能当成死会话。"""
        class _Fake:
            host = "127.0.0.1"
            port = 47831
            source_name = "扬声器 (Surface) [loopback]"
            started_at = 0.0

            def stats(self):
                return {"bytes": 0}

            def stop(self):
                pass

        self.node.routes = [{"id": "live", "from": ["self"], "to": ["*"], "gain": 1.0}]
        self.node._stale_route_ids = set()
        self.node.sender.sessions["live|peer-pad"] = _Fake()
        self.node._session_first_seen = {"live|peer-pad": time.time() - 30.0}
        self.node._sweep_dead_senders()
        self.assertIn("live|peer-pad", self.node.sender.sessions,
                      "路由还在线，静音只是暂时没数据；清掉会让采集反复重建")

    def test_a_renamed_loopback_is_resolved_to_the_real_endpoint(self) -> None:
        """pad 诊断包：配置记着「Surface Omnisonic 扬声器 (…)」，系统里实际叫「扬声器 (…)」。

        宽松存在性判断会认为它还在，WASAPI 严格匹配却找不到，capture.start() 直接失败。
        这里必须换成设备清单里真实存在的名字，并把配置治好。
        """
        self.node.devices = [
            audio_base.AudioDevice(
                "id-speaker", "扬声器 (Surface High Definition Audio)",
                audio_base.KIND_SOURCE, "wasapi", "loopback", is_default=True),
        ]
        self.node.config.source_device = "Surface Omnisonic 扬声器 (Surface High Definition Audio) [loopback]"
        spec = self.node.default_source_spec()
        self.assertEqual(spec["device"], "扬声器 (Surface High Definition Audio)")
        self.assertTrue(spec["loopback"])
        self.assertEqual(self.node.config.source_device, "扬声器 (Surface High Definition Audio)",
                         "解析成功后配置要改成真实名字，下次启动不再失败")

    def test_send_mute_mutes_the_loopback_and_restores_it(self) -> None:
        """电脑「静音送音」：静音源输出端点，远端照常；退出/关闭时还原。"""
        from unittest import mock

        speaker = "扬声器 (Surface High Definition Audio)"
        self.node.devices = [
            audio_base.AudioDevice("id-speaker", speaker, audio_base.KIND_SOURCE,
                                   "wasapi", "loopback", is_default=True),
        ]
        self.node.config.source_device = speaker
        self.node.config.send_muted = True
        calls = []

        def fake_set(name, muted):
            calls.append((name, muted))
            return True

        with mock.patch("audiomixing.audio.backends.wasapi.get_endpoint_mute", return_value=False), \
                mock.patch("audiomixing.audio.backends.wasapi.set_endpoint_mute", side_effect=fake_set):
            self.node._apply_send_mute([("r1", object(), {"source_device": speaker})])
            self.assertIn((speaker, True), calls, "开启后必须静音源输出端点")
            self.assertEqual(self.node.config.send_mute_saved, {speaker: False})

            self.node._restore_send_mute()
            self.assertIn((speaker, False), calls, "关闭/退出时必须还原")
            self.assertEqual(self.node.config.send_mute_saved, {})

    def test_send_mute_recheck_remutes_when_user_unmutes(self) -> None:
        """★ 2.54.37：静音期间用户手动取消系统静音/误调音量 → 复查检测到并自动重新静音。"""
        from unittest import mock

        speaker = "扬声器 (Surface High Definition Audio)"
        self.node.devices = [
            audio_base.AudioDevice("id-speaker", speaker, audio_base.KIND_SOURCE,
                                   "wasapi", "loopback", is_default=True),
        ]
        self.node.config.source_device = speaker
        self.node.config.send_muted = True
        self.node.config.send_mute_saved = {}
        actual = {"muted": False}
        calls = []

        def fake_get(name):
            return actual["muted"]

        def fake_set(name, muted):
            calls.append((name, bool(muted)))
            actual["muted"] = bool(muted)
            return True

        with mock.patch("audiomixing.audio.backends.wasapi.get_endpoint_mute", side_effect=fake_get), \
                mock.patch("audiomixing.audio.backends.wasapi.set_endpoint_mute", side_effect=fake_set):
            self.node._apply_send_mute([("r1", object(), {"source_device": speaker})])
            self.assertEqual(calls, [(speaker, True)])
            # 用户误操作把端点恢复出声：下一次巡检要检测并立即重新静音
            actual["muted"] = False
            self.node._apply_send_mute([("r1", object(), {"source_device": speaker})])
            self.assertEqual(calls.count((speaker, True)), 2, "被用户取消静音后必须自动重新静音")
            # 状态正常时不要每次巡检都重复设置
            self.node._apply_send_mute([("r1", object(), {"source_device": speaker})])
            self.assertEqual(calls.count((speaker, True)), 2, "已保持静音时不应反复设置")
            self.node._restore_send_mute()
            self.assertEqual(calls[-1], (speaker, False))
            self.assertEqual(self.node.config.send_mute_saved, {})

    def test_send_mute_defaults_off_and_round_trips(self) -> None:
        from audiomixing.config import Config

        path = _mkdtemp("am-send-mute-") / "config.json"
        cfg = Config()
        self.assertFalse(cfg.send_muted, "默认不能替用户静音本机")
        cfg.send_muted = True
        cfg.send_mute_saved = {"speaker": False}
        cfg.save(path)
        again = Config.load(path, create=False)
        self.assertTrue(again.send_muted)
        self.assertEqual(again.send_mute_saved, {"speaker": False})

    def test_a_silent_loopback_capture_is_not_rebuilt_every_few_seconds(self) -> None:
        """回环源没在放声音时零块是正常的；6 秒判死会把它无限重建（pad 诊断包）。"""
        from audiomixing.audio.capture import _Capture, LOOPBACK_WEDGED_AFTER_S, WEDGED_AFTER_S

        class _Src:
            name = "扬声器 (Surface) [loopback]"

            def start(self):
                pass

            def read(self):
                return None

            def stop(self):
                pass

        now = time.monotonic()
        cap = _Capture({"backend": "wasapi", "device": "speaker", "loopback": True},
                       _Src(), lambda spec: None)
        cap.consumers = 1
        cap.created_at = now - (WEDGED_AFTER_S + 1)
        self.assertFalse(cap.wedged(now), "回环源静音 7 秒是正常的，不能重建")

        cap.created_at = now - (LOOPBACK_WEDGED_AFTER_S + 1)
        self.assertTrue(cap.wedged(now), "超过两分钟一直没数据才判死")

        plain = _Capture({"backend": "wasapi", "device": "mic"}, _Src(), lambda spec: None)
        plain.consumers = 1
        plain.created_at = now - (WEDGED_AFTER_S + 1)
        self.assertTrue(plain.wedged(now), "非回环采集仍按 6 秒判死")

    def test_the_dead_session_sweep_removes_zero_byte_leftovers(self) -> None:
        """兜底清扫：路由已不存在、且零字节的会话必须被清掉。"""
        class _Fake:
            host = "127.0.0.1"
            port = 47831
            source_name = "@default"
            started_at = 0.0

            def stats(self):
                return {"bytes": 0}

            def stop(self):
                pass

        self.node.sender.sessions["gone|peer-y"] = _Fake()
        # 第一次看见它只是登记时间；清扫有 20 秒宽限期，所以这里把时间往前挪，
        # 再跑一次，模拟"它已经挂了很久"。
        self.node._sweep_dead_senders()
        self.assertIn("gone|peer-y", self.node.sender.sessions, "刚出现的会话给宽限期")
        self.node._session_first_seen["gone|peer-y"] = time.time() - 30.0
        self.node._sweep_dead_senders()
        self.assertNotIn("gone|peer-y", self.node.sender.sessions,
                         "零字节且路由不存在的会话必须被清扫掉")

    def test_two_readers_of_one_device_share_a_single_capture(self) -> None:
        """同一规格的采集只应打开一次，广播和点对点共用它。"""
        spec = {"backend": "null", "device": "silence"}
        first = self.node.hub.reader(spec, name="a")
        second = self.node.hub.reader(spec, name="b")
        self.assertIsNot(first, second, "读取器是每路一个包装")
        # 关键是底层采集只有一路：hub 按 (后端, 设备) 复用，两个读取者共用它。
        stats = self.node.hub.stats()
        names = [str(x.get("device") or x.get("endpoint") or "") for x in stats] \
            if isinstance(stats, list) else list(stats or {})
        self.assertEqual(len(stats), 1,
                         "同一设备只应有一路采集，否则广播和点对点会抢设备：%s" % (stats,))

    def test_opus_decoder_output_survives_the_receiver_check(self) -> None:
        """解码结果必须能通过接收端的判空。

        接收端写的是 if not samples: return。PCM 解码器返回列表没问题，
        但返回 numpy 数组时真值判断会抛异常，整包被丢弃 —— 现场就是
        "Opus 编码的点对点完全没声音"。这条测试直接守住那个写法。
        """
        from audiomixing.audio import opus as op

        if not op.available():
            self.skipTest("这台机器没有 Opus 库")
        enc = op.OpusEncoder(channels=2)
        dec = op.OpusDecoder(channels=2)
        samples = dec.decode(enc.encode([0.0] * 960 * 2))
        self.assertTrue(samples, "解码结果不能为空")
        self.assertEqual(len(samples), 960 * 2)
        truthy = True
        try:
            truthy = bool(not samples)
        except Exception as exc:      # numpy 数组会在这里抛
            self.fail("解码结果不能触发真值判断异常：%s" % exc)
        self.assertFalse(truthy)

    def test_opus_round_trip_compresses_a_lot(self) -> None:
        """Opus 往返：能压很多倍，而且还原出来的样本数对得上。

        这条测试守着"多一台设备就糊"的根因：未压缩 1536 KB/s，
        三台就吃满 Wi-Fi。Opus 之后每路十几 KB/s。
        """
        import numpy as np

        from audiomixing.audio import opus as op

        if not op.available():
            self.skipTest("这台机器没有 Opus 库：%s" % op.load_error())
        enc = op.OpusEncoder(channels=2)
        dec = op.OpusDecoder(channels=2)
        frames = 960
        tone = np.zeros(frames * 2, dtype=np.float32)
        packet = enc.encode(tone)
        self.assertLess(len(packet), frames * 2 * 2 / 4,
                        "一个 20 毫秒的包应该远小于原始 PCM")
        back = dec.decode(packet)
        self.assertEqual(len(back), frames * 2, "还原的样本数必须和输入一致")

    def test_a_shared_sink_still_describes_itself(self) -> None:
        """借用的播放端也要能 describe()。

        状态接口对 self.sinks 里每个对象都调 describe()。占位对象少了这个方法，
        /api/status 直接 500 —— 现场就是"一打开只听，监控页就报错"。
        """
        from audiomixing.engine import _SinkFeed

        class _Holder:
            route_id = "primary"
            thread = None

        feed = _SinkFeed("secondary", "设备名", _Holder())
        info = feed.describe()
        self.assertEqual(info["route_id"], "secondary")
        self.assertEqual(info["device_selector"], "设备名")
        self.assertIn("feeds_into", info)

    def test_listen_only_does_not_kill_ordinary_route_senders(self) -> None:
        """只听只该停掉广播通道的发送，不该停点对点。

        现场故障：发送端打开只听之后，点对点的声音凭空消失（对方什么都收不到）。
        原因是 desired_senders() 在只听模式下直接 return []，把所有路由的发送端
        一起关掉了。
        """
        self.node.registry.add_manual("127.0.0.1", 47990, "peer-1")
        self.node.config.listen = True
        self.node.config.broadcast = False
        self.node.set_routes([
            {"id": "p2p", "from": ["self"], "to": ["peer-1"]},
        ], persist=False)
        wanted = {key.split("|", 1)[0] for key, _t, _r in self.node.desired_senders()}
        self.assertIn("p2p", wanted, "只听模式下点对点的发送端必须保留")
        self.assertNotIn("channel", wanted, "只听模式下不该往广播通道发送")

    def test_one_capture_feeds_two_output_devices(self) -> None:
        """一份采集要能同时喂两个输出设备。

        需求是"一台电脑给两个耳机同时出声音"。结构上就是：采集中心给每个设备
        一个独立读取器（同一份采集），每个读取器配一个播放端。
        这里用两个 WAV 文件当播放端，跑一秒，两个文件都必须有数据。
        """
        import wave

        from audiomixing.audio.capture import CaptureHub
        from audiomixing.audio.format import CHANNELS, SAMPLE_RATE, make_tone
        from audiomixing.audio.multiout import MultiOut

        # ★ 2.54.16：用登记的 _mkdtemp（退出统一清理）；之前 TemporaryDirectory
        #   ignore_cleanup_errors 在演示线程还开着文件时清理失败，每跑一轮留一个约 300KB 的
        #   tmp*/（one.wav+two.wav+src.wav）沙箱。
        tmp = _mkdtemp(prefix="am-multi-files-")
        if True:
            a = os.path.join(tmp, "one.wav")
            b = os.path.join(tmp, "two.wav")
            hub = CaptureHub()
            out = MultiOut(hub)
            spec = {"backend": "file", "device": os.path.join(tmp, "src.wav"),
                    "loopback": False}
            # 音源文件：一秒 440Hz
            tone = make_tone(440.0, SAMPLE_RATE, 0.25, CHANNELS)
            with wave.open(spec["device"], "wb") as fh:
                fh.setnchannels(CHANNELS)
                fh.setsampwidth(2)
                fh.setframerate(SAMPLE_RATE)
                fh.writeframes(b"".join(__import__("struct").pack("<h", int(max(-1.0, min(1.0, s)) * 32767))
                              for s in tone))
            try:
                out.configure(spec, [{"device": a, "gain": 1.0},
                                     {"device": b, "gain": 0.5, "delay_ms": 50.0}])
                deadline = time.time() + 6.0
                while time.time() < deadline:
                    done = 0
                    for path in (a, b):
                        try:
                            if os.path.getsize(path) > 8000:
                                done += 1
                        except OSError:
                            pass
                    if done == 2:
                        break
                    time.sleep(0.1)
                stats = out.stats()
                self.assertEqual(len(stats["devices"]), 2, "应该有两路输出")
                sizes = []
                for path in (a, b):
                    try:
                        sizes.append(os.path.getsize(path))
                    except OSError:
                        sizes.append(0)
                self.assertTrue(all(s > 8000 for s in sizes),
                                "两个输出设备都应该收到数据，实际大小：%s" % sizes)
            finally:
                out.stop()
                time.sleep(0.15)   # 等本地循环线程真正退出并关闭文件，沙箱才能被删掉
                # 采集中心没有 close：后台线程是守护线程，跟着进程退出即可

    def test_changing_one_gain_never_reopens_any_output(self) -> None:
        """★ 2026-11-17：调一路音量只改增益，不重开设备、不影响另一路。

        现场：两路同时出声时拖其中一路音量，会听到高频杂音。根因是 configure()
        把 gain 也算进整体 key —— 音量一变就 `_stop_all()` 把所有设备停掉重开。
        """
        from audiomixing.audio.multiout import MultiOut

        opened: list[str] = []

        class _Sink:
            def start(self) -> None:
                pass

        class _Loop:
            instances: list = []

            def __init__(self, reader, sink, *, gain=1.0, name="") -> None:
                self.gain = float(gain)
                self.gain_target = float(gain)
                self.pre_roll_ms = 0.0
                self.stopped = False
                _Loop.instances.append(self)

            def start(self) -> None:
                pass

            def stop(self) -> None:
                self.stopped = True

            def is_alive(self) -> bool:
                return not self.stopped

            def set_gain(self, gain) -> None:
                self.gain_target = float(gain)

        class _Hub:
            def reader(self, spec, name=""):
                return object()

        def _open(spec):
            opened.append(spec.get("device") or "")
            return _Sink()

        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink", _open), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop):
            out = MultiOut(_Hub())
            spec = {"backend": "wasapi", "device": "扬声器", "loopback": True}
            out.configure(spec, [{"device": "设备 A", "gain": 1.0},
                                 {"device": "设备 B", "gain": 1.0}])
            self.assertEqual(opened, ["设备 A", "设备 B"])
            loop_a, loop_b = _Loop.instances
            # 只调 A 的音量：两台设备都不许重开，B 的循环对象必须是原来那个。
            out.configure(spec, [{"device": "设备 A", "gain": 0.4},
                                 {"device": "设备 B", "gain": 1.0}])
            self.assertEqual(opened, ["设备 A", "设备 B"], "调音量不许重开设备")
            self.assertIs(_Loop.instances[0], loop_a)
            self.assertIs(_Loop.instances[1], loop_b)
            self.assertEqual(loop_a.gain_target, 0.4)
            self.assertEqual(loop_b.gain_target, 1.0)
            # 改 A 的延迟：只重开 A，B 仍不受影响。
            out.configure(spec, [{"device": "设备 A", "gain": 0.4, "delay_ms": 50},
                                 {"device": "设备 B", "gain": 1.0}])
            self.assertEqual(opened, ["设备 A", "设备 B", "设备 A"],
                             "只有改延迟的那一路重开")
            self.assertIs(_Loop.instances[1], loop_b)
            out.stop()

    def test_app_capture_really_uses_process_loopback(self) -> None:
        """★ 2026-11-17 真机 bug：给 AIR4 只连 QQ音乐，却听到整个系统声音。

        根因：WasapiBackend.open_source() 不管 spec 的 kind，一律返回桌面回环，
        `kind:"app"` 和 `pid` 被完全忽略，ProcessLoopbackSource 从未被接上。
        """
        from audiomixing.audio.backends.process_loopback import ProcessLoopbackSource
        from audiomixing.audio.backends.wasapi import WasapiBackend

        src = WasapiBackend.open_source(
            {"backend": "wasapi", "kind": "app", "pid": 4321, "name": "QQ音乐"})
        self.assertIsInstance(src, ProcessLoopbackSource)
        self.assertEqual(src.pid, 4321)
        # 桌面回环仍然按原样走
        plain = WasapiBackend.open_source({"backend": "wasapi", "device": "@default",
                                           "loopback": True})
        self.assertNotIsInstance(plain, ProcessLoopbackSource)

    def test_app_choice_is_not_dropped_just_because_it_is_paused(self) -> None:
        """没在出声不等于要回落：进程回环对暂停的进程也能打开，只是先读到静音。"""
        from audiomixing.audio.multiout import MultiOut, normalize_sources

        class _Cap:
            error = ""
            blocks_read = 1

        class _Reader:
            def __init__(self) -> None:
                self.capture = _Cap()

            def stop(self) -> None:
                pass

        class _Hub:
            def reader(self, spec, name=""):
                return _Reader()

        out = MultiOut(_Hub())
        sources = normalize_sources({"app_pid": 777, "app_name": "QQ音乐"})
        self.assertEqual(sources, [{"kind": "app", "pid": 777, "name": "QQ音乐"}])
        with mock.patch("audiomixing.audio.apps.supported", return_value=(True, "")):
            reader, kept, labels, fallbacks = out._open_reader(
                sources, {"backend": "wasapi", "device": "@default", "loopback": True})
        self.assertEqual(kept[0].get("kind"), "app")
        self.assertEqual(int(kept[0].get("pid") or 0), 777)
        self.assertEqual(fallbacks, [])
        self.assertEqual(len(labels), 1)

    def test_the_default_sink_is_a_real_sound_card(self) -> None:
        """默认播放后端必须是真实声卡，绝不能是写文件。"""
        from audiomixing.audio import base as audio_base

        spec = self.node.default_sink_spec()
        self.assertIn(spec["backend"], ("wasapi", "null", "coreaudio", "pipewire", "pulse"),
                      "默认播放不能落到 file 后端，否则声音会被写进文件")


class TestChannelSourceSafety(unittest.TestCase):
    """电脑端两个设计缺陷的回归测试（2026-10-12 用户实测）。

    现场一（★核心★）：`channel_sources=["M332BF"]`（那是他的【手机】）、
    `broadcast_excluded=["M332BF"]`、`broadcast=true` —— 唯一的音源被排除，
    广播永远没有音源、一个字节都不发；而界面上没有任何地方告诉他这件事。
    用户把"要广播给谁"理解成"音源是谁"，这是设计缺陷，不是用户的错。

    现场二：采集源是「扬声器 (UU远程虚拟音频设备)」，`blocks_read` 9512、
    `last_data_age_s` 145.5 —— 采了 95 秒之后就不再有数据，面板却写着"有数据"。

    这里钉住三件事：
      ① 网络上的另一台设备不能静默存成音源；
      ② 用不了的音源必须说清原因（网络节点 / 手机没在送 / 设备已拔出）；
      ③ 采集源空转、广播没有音源时，面板能拿到"一个字节都不会发"这句话。
    """

    UU = "扬声器 (UU远程虚拟音频设备)"

    def setUp(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import AudioMixingApi

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = []
        cfg.broadcast = True
        cfg.listen = False
        cfg.channel_sources = []
        cfg.broadcast_excluded = []
        self.node = AudioMixingNode(cfg, audio_port=47899, discovery_port=47898, simulate=False)
        self.node.devices = []
        self.api = AudioMixingApi(self.node)
        # 测试不能依赖"跑测试的这台机器上插了什么声卡/装了哪些虚拟声卡"：
        # 把本机设备清单固定成用例自己给的那一份。
        self._real_list_all = audio_base.list_all_devices
        audio_base.list_all_devices = lambda: list(self.node.devices)

    def tearDown(self) -> None:
        audio_base.list_all_devices = self._real_list_all
        try:
            self.node.stop()
        except Exception:
            pass

    # -- 小工具 -----------------------------------------------------------
    def _set_devices(self, *devices) -> None:
        self.node.devices = list(devices)
        self.node.devices_refreshed_at = time.time()

    @staticmethod
    def _source_device(name: str) -> audio_base.AudioDevice:
        return audio_base.AudioDevice("src-1", name, audio_base.KIND_SOURCE, "wasapi",
                                      "loopback", is_default=True)

    @staticmethod
    def _sink_device(name: str) -> audio_base.AudioDevice:
        return audio_base.AudioDevice("snk-1", name, audio_base.KIND_SINK, "wasapi",
                                      "render", is_default=True)

    def _add_peer(self, name: str) -> None:
        """让局域网里出现一台叫 name 的其它设备（真实场景：他的手机 M332BF）。"""
        self.node.registry.update(
            {"wl": 1, "id": "peer-" + name, "name": name, "audio_port": 47831,
             "web_port": 8080}, "198.51.100.10")

    def _fake_capture(self, name: str, blocks: int = 9512, age: float | None = 145.5,
                      alive: float = 253.8) -> None:
        """伪造采集端的实时计数，不真的去开声卡。"""
        self.node.hub.stats = lambda: [{          # type: ignore[method-assign]
            "name": name,
            "spec": {"backend": "wasapi", "device": name},
            "blocks_read": blocks,
            "frames_read": blocks * 480,
            "last_data_age_s": age,
            "alive_for_s": alive,
            "error": "",
        }]

    # -- 缺陷 1：音源不能是"网络上的另一台设备" -----------------------------
    def test_a_network_node_cannot_be_saved_as_a_channel_source(self) -> None:
        """PUT channel_sources 收下网络设备名 = 广播静默失效。必须拒绝并说人话。"""
        from audiomixing.webui import ApiError

        self._add_peer("M332BF")
        with self.assertRaises(ApiError) as ctx:
            self.api.set_settings({"channel_sources": ["M332BF"]})
        message = str(ctx.exception)
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("M332BF", message)
        self.assertIn("是网络上的另一台设备，不是本机的音源", message)
        self.assertIn("送声音", message, "必须告诉用户正确的做法")
        self.assertEqual(ctx.exception.data.get("rejected"), ["M332BF"])
        self.assertEqual(self.node.config.channel_sources, [],
                         "不能静默存进配置 —— 存了就是一个字节都不发")

    def test_settings_applies_jitter_buffer(self) -> None:
        """★ 2.46.9：抖动缓冲设置曾落在 raise 之后（不可达），改了完全没反应。"""
        from audiomixing.net import rtpaudio

        self.api.set_settings({"jitter_ms": 80})
        self.assertEqual(self.node.config.jitter_ms, 80)
        # 越界要夹到 JITTER_MIN/MAX，而不是原样存进去
        self.api.set_settings({"jitter_ms": 999})
        self.assertEqual(self.node.config.jitter_ms, rtpaudio.JITTER_MAX_MS)

    def test_channel_mode_is_strictly_exclusive(self) -> None:
        """★ 2.46.25（用户 图3）：收听 / 未工作 / 广播三选一，任何时刻只能有一个。"""
        from audiomixing.webui import ApiError

        self.api.set_settings({"channel_mode": "broadcast"})
        self.assertTrue(self.node.config.broadcast)
        self.assertFalse(self.node.config.listen)

        self.api.set_settings({"channel_mode": "listen"})
        self.assertFalse(self.node.config.broadcast)
        self.assertTrue(self.node.config.listen)

        self.api.set_settings({"channel_mode": "off"})
        self.assertFalse(self.node.config.broadcast)
        self.assertFalse(self.node.config.listen)

        # 旧页面/命令行同时提交两个 true：广播优先，一次定死，绝不互相回写。
        self.api.set_settings({"broadcast": True, "listen": True})
        self.assertTrue(self.node.config.broadcast)
        self.assertFalse(self.node.config.listen)

        # ★ 2.46.28：旧页面可能只提交 listen=true。它明确要求切到收听，
        #   不能因为 broadcast 仍为 true 就把这次请求重新解释成广播。
        self.api.set_settings({"listen": True})
        self.assertFalse(self.node.config.broadcast,
                         "单独请求 listen=true 必须退出广播，否则旧客户端无法切到收听")
        self.assertTrue(self.node.config.listen)

        with self.assertRaises(ApiError) as ctx:
            self.api.set_settings({"channel_mode": "conference"})
        self.assertEqual(ctx.exception.status, 400)

    def test_channel_peer_mute_roundtrip(self) -> None:
        """★ 2.46.25：逐台设备「不听」落盘，恢复「听」要能删干净（大小写不敏感）。"""
        self.api.set_settings({"channel_mute": {"node_id": "p-a", "listen": False}})
        self.assertEqual(self.node.config.channel_muted, ["p-a"])
        self.api.set_settings({"channel_mute": {"node_id": "P-A", "listen": True}})
        self.assertEqual(self.node.config.channel_muted, [])

        # ★ 2.46.28：历史名单可能存的是旧 node_id / device_id / host。恢复收听时
        #   必须清掉这台设备的所有身份键，否则界面点“听”后旧键仍让收包过滤拒收。
        self.node.config.channel_muted = ["p-a", "old-a", "10.0.0.2", "p-b"]
        peer = types.SimpleNamespace(
            node_id="p-a", device_id="dev-a", instance_id="inst-a",
            alias_ids=["old-a"], host="10.0.0.2", hosts=["10.0.0.2"])
        with mock.patch.object(self.node, "_channel_mute_identity_keys",
                               return_value={"p-a", "old-a", "10.0.0.2"}):
            self.api.set_settings({"channel_mute": {"node_id": "p-a", "listen": True}})
        self.assertEqual(self.node.config.channel_muted, ["p-b"])

        # 重新静音也应把旧别名合并成当前 node_id，避免名单越积越多。
        self.node.config.channel_muted = ["old-a", "10.0.0.2", "p-b"]
        with mock.patch.object(self.node, "_channel_mute_identity_keys",
                               return_value={"p-a", "old-a", "10.0.0.2"}):
            self.api.set_settings({"channel_mute": {"node_id": "p-a", "listen": False}})
        self.assertEqual(self.node.config.channel_muted, ["p-b", "p-a"])

    def test_channel_mute_host_alias_does_not_affect_another_node_at_same_ip(self) -> None:
        """同机双实例共用 IP：清 A 的静音不能误删 B 的 host 条目。"""
        self._add_peer("A")
        self._add_peer("B")
        # 两个节点使用同一测试 IP，但名字不同且都新鲜，注册表不会自动合并。
        for peer in self.node.registry.all():
            peer.host = "198.51.100.10"
            peer.hosts = ["198.51.100.10"]
        a = self.node.registry.resolve("peer-A")
        b = self.node.registry.resolve("peer-B")
        self.assertIsNotNone(a)
        self.assertIsNotNone(b)
        self.node.config.channel_muted = ["peer-a", "old-a", "198.51.100.10", "peer-b"]
        self.assertTrue(self.node._channel_peer_is_muted("peer-a"))
        keys_a = self.node._channel_mute_identity_keys("peer-a")
        self.assertIn("peer-a", keys_a)
        self.assertNotIn("198.51.100.10", keys_a,
                         "IP 不能作为某一实例的静音身份")

        self.api.set_settings({"channel_mute": {"node_id": "peer-A", "listen": True}})
        self.assertIn("198.51.100.10", self.node.config.channel_muted,
                      "A 解除静音不得删掉可能属于 B 的 host 条目")
        self.assertIn("peer-b", self.node.config.channel_muted)

        # 老版本若只存过 IP，无法可靠对应同 IP 的哪一个实例；不能让它在节点
        # 上下线后突然命中。重新点“不听”会写入明确 node_id，恢复可控。
        b.host = b.hosts[0] = "198.51.100.11"
        self.node.config.channel_muted = ["198.51.100.11"]
        self.assertFalse(self.node._channel_peer_is_muted("peer-B"))
        self.api.set_settings({"channel_mute": {"node_id": "peer-B", "listen": False}})
        self.assertEqual(self.node.config.channel_muted,
                         ["198.51.100.11", "peer-B"])

    def test_failed_settings_request_rolls_back_channel_changes(self) -> None:
        """★ 2.46.29：同一请求后面校验失败，不能把频道/静音留在“已生效”的假象里。"""
        from audiomixing.webui import ApiError

        self.node.config.broadcast = True
        self.node.config.listen = False
        self.node.config.channel_muted = ["p-a"]
        with self.assertRaises(ApiError):
            self.api.set_settings({
                "channel_mode": "listen",
                "channel_mute": {"node_id": "p-b", "listen": False},
                "channel_sources": ["这不是本机采集设备-xyz"],
            })
        self.assertTrue(self.node.config.broadcast, "请求失败后广播应恢复")
        self.assertFalse(self.node.config.listen, "请求失败后收听应恢复")
        self.assertEqual(self.node.config.channel_muted, ["p-a"],
                         "请求失败后静音名单也应恢复")

    def test_concurrent_mute_updates_do_not_overwrite_each_other(self) -> None:
        """★ 2.46.29：两个设备卡同时点“不听”，不能丢失另一台的更新。"""
        import concurrent.futures

        self.node.config.channel_muted = []
        original = self.node._channel_mute_identity_keys

        def delayed_identity(node_id):
            time.sleep(0.005)
            return original(node_id)

        with mock.patch.object(self.node, "_channel_mute_identity_keys",
                               side_effect=delayed_identity), \
                mock.patch.object(self.node.config, "save", return_value=None):
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(
                    lambda i: self.api.set_settings({
                        "channel_mute": {"node_id": f"p-{i}", "listen": False}}),
                    range(8)))
        self.assertCountEqual(self.node.config.channel_muted,
                              [f"p-{i}" for i in range(8)])

    def test_config_json_includes_all_lists_needed_by_the_panel(self) -> None:
        """★ 2.46.28：落盘与 /api/config 的列表字段不能各说各话。

        页面用 smart_link 初始化智连镜像；漏掉它会把已开设备的第一次点击
        误判成“开启”。broadcast_excluded 也必须可见，否则排查时看不到哪台
        手机被排除在广播之外。
        """
        self.node.config.smart_link = ["peer-a"]
        self.node.config.broadcast_excluded = ["手机-A"]
        data = self.node.config.to_json()
        self.assertEqual(data.get("smart_link"), ["peer-a"])
        self.assertEqual(data.get("broadcast_excluded"), ["手机-A"])

    def test_a_local_capture_device_is_still_accepted(self) -> None:
        """本机真实存在的采集设备必须照常能存（别把正常路径一起堵死）。"""
        speaker = "扬声器 (Senary Audio)"
        self._set_devices(self._sink_device(speaker), self._source_device(speaker))
        self.api.set_settings({"channel_sources": [speaker]})
        self.assertEqual(self.node.config.channel_sources, [speaker])

    def test_system_sound_token_is_accepted_as_channel_source(self) -> None:
        """★ 2.76：广播页只剩一张「系统声音」卡，@system 标记必须能被保存。"""
        self.api.set_settings({"channel_sources": ["@system"]})
        self.assertEqual(self.node.config.channel_sources, ["@system"])
        report = self.node.channel_sources_report()
        self.assertEqual(report["configured"], ["@system"])
        self.assertTrue(report["sources"][0]["is_local"],
                        "系统声音标记不是网络设备，不能在体检里标成用不了")
        # 不认识的假设备仍必须被拒绝
        with self.assertRaises(Exception):
            self.api.set_settings({"channel_sources": ["不是本机设备-xyz"]})
        self.assertEqual(self.node.config.channel_sources, ["@system"])

    def test_the_users_own_config_now_explains_itself(self) -> None:
        """用户那条真实配置：手机名当音源 + 被排除 —— 必须出现"用不了"的说明。"""
        self._add_peer("M332BF")
        self.node.config.channel_sources = ["M332BF"]
        self.node.config.broadcast_excluded = ["M332BF"]
        report = self.node.channel_sources_report()
        entry = report["sources"][0]
        self.assertEqual(entry["state"], "remote_node")
        self.assertTrue(entry["excluded"])
        self.assertIn("M332BF 是网络上的另一台设备，不是本机的音源", entry["reason"])
        self.assertFalse(report["will_send"])
        texts = [w["text"] for w in report["warnings"]]
        self.assertTrue(any("现在用不了" in t and "M332BF" in t for t in texts),
                        "面板必须有一条说清这条音源用不了：%s" % texts)

    def test_broadcast_receiver_list_says_who_is_listening(self) -> None:
        """★ 2.42.1：广播页要能说清在线 / 已收听 / 未收听 / 被拒，且拿对端上报当证据。"""
        now = time.monotonic()
        self.node._peer_rx_report = {
            "p-listen": {"node_id": "p-listen", "at": now, "recv": 42, "streams": 1},
            "p-silent": {"node_id": "p-silent", "at": now, "recv": 0, "streams": 0},
        }
        self.node._peer_listen_ack = {
            "p-reject": {"node_id": "p-reject", "action": "reject",
                         "reason": "用户拒绝", "at": time.time()},
        }
        peers = [
            {"node_id": "p-listen", "name": "手机-在听", "host": "10.0.0.2",
             "age_s": 2.0, "online": True},
            {"node_id": "p-silent", "name": "手机-没听", "host": "10.0.0.3",
             "age_s": 3.0, "online": True},
            {"node_id": "p-reject", "name": "手机-拒绝", "host": "10.0.0.4",
             "age_s": 4.0, "online": True},
        ]
        with mock.patch.object(self.node.registry, "snapshot", return_value=peers):
            state = self.node.broadcast_receiver_state()
        rows = {r["node_id"]: r for r in state["receiver_list"]}
        self.assertEqual(rows["p-listen"]["state"], "已收听")
        self.assertEqual(rows["p-listen"]["recv"], 42)
        self.assertIn("包", rows["p-listen"]["detail"])
        self.assertEqual(rows["p-silent"]["state"], "未收听")
        self.assertIn("流未建立", rows["p-silent"]["detail"])
        self.assertEqual(rows["p-reject"]["state"], "被拒")

    def test_broadcast_receipt_ignores_p2p_streams_when_channel_detail_exists(self) -> None:
        """新对端上报 channel_*=0 时，不能用它的点对点 streams 证明在听广播。"""
        now = time.monotonic()
        self.node._peer_rx_report = {
            "p-a": {"node_id": "p-a", "at": now, "recv": 100, "streams": 2,
                    "channel_recv": 0, "channel_streams": 0},
            "p-b": {"node_id": "p-b", "at": now, "recv": 100, "streams": 2,
                    "channel_recv": 30, "channel_streams": 1},
        }
        peers = [
            {"node_id": "p-a", "name": "A", "host": "10.0.0.2", "online": True},
            {"node_id": "p-b", "name": "B", "host": "10.0.0.3", "online": True},
        ]
        with mock.patch.object(self.node.registry, "snapshot", return_value=peers):
            rows = {r["node_id"]: r for r in
                    self.node.broadcast_receiver_state()["receiver_list"]}
        self.assertEqual(rows["p-a"]["state"], "未收听")
        self.assertEqual(rows["p-a"]["streams"], 0)
        self.assertEqual(rows["p-b"]["state"], "已收听")
        self.assertEqual(rows["p-b"]["streams"], 1)
        self.assertEqual(rows["p-b"]["recv"], 30)

    def test_broadcast_sent_counts_only_channel_sessions(self) -> None:
        """★ 2.42.1：本机广播到底送出去没有，必须给出会话/包数/字节。"""
        self.node.sender.sessions = {
            "channel|p-listen": types.SimpleNamespace(
                route_id="channel|p-listen", node_id="p-listen",
                packets_sent=30, bytes_sent=3000),
            "route-1": types.SimpleNamespace(
                route_id="route-1", node_id="p-other",
                packets_sent=999, bytes_sent=999999),
        }
        peers = [{"node_id": "p-listen", "name": "手机-在听", "host": "10.0.0.2",
                  "age_s": 2.0, "online": True}]
        with mock.patch.object(self.node.registry, "snapshot", return_value=peers):
            self.node.config.broadcast = True
            state = self.node.channel_state()
        self.assertEqual(state["broadcast_sent"]["sessions"], 1)
        self.assertEqual(state["broadcast_sent"]["packets"], 30)
        self.assertEqual(state["broadcast_sent"]["bytes"], 3000)
        self.assertEqual(state["broadcast_sent"]["targets"], 1)
        self.assertEqual(state["receiver_list"][0]["sent_packets"], 30)

    def test_a_phone_that_stopped_sending_is_named_as_such(self) -> None:
        """手机之前送过声音、现在没在送 —— 要和"设备已拔出"分开报。"""
        from audiomixing.audio.backends import netmic as netmic_backend

        mic = netmic_backend.open_mic("M332BF")
        try:
            self.node.config.channel_sources = ["M332BF"]
            report = self.node.channel_sources_report()
            entry = report["sources"][0]
            self.assertEqual(entry["state"], "phone_offline")
            self.assertIn("没有在送", entry["reason"])
        finally:
            netmic_backend.close_mic("M332BF", mic)

    def test_an_unplugged_device_says_it_is_gone(self) -> None:
        """真正拔掉的设备：说"现在不是这台电脑上的采集设备"，不要猜成网络节点。"""
        self.node.config.channel_sources = ["麦克风 (USB 声卡)"]
        entry = self.node.channel_sources_report()["sources"][0]
        self.assertEqual(entry["state"], "gone")
        self.assertIn("不是这台电脑上的采集设备", entry["reason"])

    # -- 缺陷 2：采集到了但一直没有数据 -------------------------------------
    def test_a_stalled_capture_is_flagged_with_a_suggestion(self) -> None:
        """用户的真实数字：blocks_read 9512、145 秒没有新音频 —— 必须醒目报出来。"""
        self._set_devices(self._sink_device(self.UU), self._source_device(self.UU))
        self.node.config.channel_sources = [self.UU]
        self.node.config.source_device = self.UU
        self._fake_capture(self.UU)
        channel = self.node.channel_state()
        entry = channel["sources"][0]
        self.assertEqual(entry["state"], "stalled")
        self.assertIn("没有数据", entry["reason"])
        self.assertGreaterEqual(entry["last_data_age_s"], 10.0)
        self.assertFalse(channel["will_send"])
        capture_warn = [w for w in channel["warnings"] if w["scope"] == "capture"]
        self.assertTrue(capture_warn, "音源状态区域必须有一条醒目警告")
        advice = " ".join(w.get("advice", "") for w in capture_warn)
        self.assertIn("虚拟声卡空转", advice)
        # 广播真的没有音源时，要直说"一个字节都不会发"，而不是只给一个 0 B。
        bad = [w for w in channel["warnings"] if w["level"] == "bad"]
        self.assertTrue(any("广播没有音源，一个字节都不会发" in w["text"] for w in bad),
                        "面板必须说清一个字节都不会发：%s" % [w["text"] for w in bad])

    def test_the_loopback_suffix_does_not_hide_a_stalled_capture(self) -> None:
        """采集对象的名字会多一个「 [loopback]」（用户机器上就是这样）。

        面板不能因此找不到它的计数 —— 否则"空转"永远报不出来，这正是缺陷 2。
        """
        self._set_devices(self._sink_device(self.UU), self._source_device(self.UU))
        self.node.config.channel_sources = [self.UU]
        self.node.config.source_device = self.UU
        self._fake_capture(self.UU + " [loopback]")
        channel = self.node.channel_state()
        self.assertEqual(channel["sources"][0]["state"], "stalled")
        self.assertFalse(channel["will_send"])

    def test_a_capture_with_fresh_data_is_not_flagged(self) -> None:
        """有数据时不能乱报警 —— 否则用户学会忽略这条警告。"""
        self._add_peer("手机")   # 局域网上有人能收到，排除"没有可发对象"那条警告
        self._set_devices(self._sink_device(self.UU), self._source_device(self.UU))
        self.node.config.channel_sources = [self.UU]
        self.node.config.source_device = self.UU
        self._fake_capture(self.UU, age=0.4)
        channel = self.node.channel_state()
        self.assertEqual(channel["sources"][0]["state"], "ok")
        self.assertTrue(channel["will_send"])
        self.assertEqual(channel["warnings"], [])

    def test_every_source_excluded_is_visible(self) -> None:
        """全部音源都被排除时，面板要看得见，而不是静悄悄退回"跟随采集设备"。"""
        speaker = "扬声器 (Senary Audio)"
        self._set_devices(self._sink_device(speaker), self._source_device(speaker))
        self.node.config.channel_sources = [speaker]
        self.node.config.broadcast_excluded = [speaker]
        self._fake_capture(speaker, age=0.4)   # 回落到"跟随采集设备"时采的就是它
        report = self.node.channel_sources_report()
        self.assertTrue(report["sources"][0]["excluded"])
        self.assertIn("已被排除", report["sources"][0]["reason"])
        self.assertTrue(any("现在用不了" in w["text"] for w in report["warnings"]),
                        "被排除的音源必须在面板上说清楚")
        self.assertTrue(report["effective"], "面板要能看到广播实际在采哪一块设备")

    # -- 只听（频道收听）：对方还没被登记也要"准备好出声" -----------------
    def test_listening_builds_the_channel_sink_before_the_broadcaster_is_known(self) -> None:
        """★ 2026-10-16 用户第 6 条：「广播模式下。电脑开只听没有声音。」

        根因（探针复现）：`desired_sinks()` 原来对**所有**规则都要求"至少有一个在线对端"，
        而频道收听那条规则的 from 是通配 `["*"]` —— 收听方本来就不需要先认识广播方。
        于是对方还没被登记成在线设备时（手动填的 IP、信标丢了、路由器 AP 隔离），
        播放端一个都不建 → 开关亮着、声音一个字节也没有、面板上看不出原因。
        """
        self.node.config.broadcast = False
        self.node.config.listen = True
        self.node.registry._peers.clear()          # 谁都不在线
        wanted = self.node.desired_sinks()
        self.assertIn("channel", wanted, "开着只听就必须先建好频道的播放端（谁在发就听谁）")
        self.assertEqual(wanted["channel"]["peers"], [], "这时确实还没认出任何发送方")

    def test_audio_from_an_unknown_sender_still_reaches_the_channel_sink(self) -> None:
        """同上：解析不出身份的流（手动 IP / 信标丢了 / 路由器 AP 隔离）也要送进频道那个播放端。

        播放端只播"route id 命中"的那几路缓冲，所以这里必须把 channel 命中上；
        否则流到了也只能在日志里写一句 "has no local sink yet"，用户听到的是静音。
        """
        self.node.config.broadcast = False
        self.node.config.listen = True
        self.node.registry._peers.clear()
        self.assertEqual(self.node.routes_for_sender("从未见过的节点"), {"channel"})

    def test_a_named_route_wins_over_the_wildcard_so_audio_is_played_once(self) -> None:
        """★ 我既开着「听广播」又点名收这一台时，只走具名那条 —— 否则同一声声音放两遍（音量翻倍）。

        （手机端那句说明写着同一件事：「同一台设备的声音如果从两条路都进来，只会播一路、不叠加」。）
        """
        self.node.config.broadcast = False
        self.node.config.listen = True
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机", "audio_port": 47831,
                                   "web_port": 0}, "198.51.100.10")
        self.node.set_routes([{"id": "named", "from": ["peer-1"],
                               "to": [self.node.config.node_id]}], persist=False)
        self.assertEqual(self.node.routes_for_sender("peer-1"), {"named"},
                         "具名路由命中时不要再把频道那条也算上")
        # 认不出身份的发送方（别人的流）照旧落频道那条 —— 通配那条不会因此失效
        self.assertEqual(self.node.routes_for_sender("谁都不是"), {"channel"})

    def test_a_broadcast_session_never_asks_the_peer_to_listen(self) -> None:
        """★ 2026-10-16 用户钉死的广播语义：「广播是和路由独立开的…不能关闭或者开启其他设备的听说…就像 FM 广播一样」。

        所以电脑开着「广播我的声音」时，那条频道会话**不许**再报 want_listen —— 那是
        "我在针对性送给你、请你自动打开收听"，它会替对端自动开出一条收听路由（= 替别人动"听"）。
        音频照发（另一条测试盯着同一条线上"没人听也不会静音"），这里只管控制面这一个字段。
        （点对点路由照旧报 want_listen —— 那是用户点名要的那一台，两端自动接通是既有约定。）
        """
        import socket as _socket

        class _FakeSession:
            host = "127.0.0.1"
            port = 0
            node_id = "peer-1"
            route_id = "channel|peer-1"
            packets_sent = 42
            bytes_sent = 80640

        sock = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.3)
        _FakeSession.port = sock.getsockname()[1]
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机", "audio_port": 47831,
                                   "web_port": 0}, "198.51.100.10")
        self.node.sender.sessions["channel|peer-1"] = _FakeSession()   # type: ignore[assignment]
        self.node.routes = []
        self.node.receiver._sock = sock
        self.node._send_peer_stats(force=True)
        try:
            data, _addr = sock.recvfrom(4096)
        finally:
            sock.close()
        body = proto.decode(data).json()
        self.assertFalse(body["want_listen"],
                         "广播这条线上不许请求对端自动收听（那是替别人开关『听』）")
        # 换成点对点那条 + 这张设备开着「智连」：必须请对端自动收听
        # （★ 2026-10-19 用户口径：智连没开就不许自动开关对端的「听」，所以这里要开着才验得出来）
        _FakeSession.route_id = "r1"
        # ★ 2026-11-04（A 硬规则）：广播模式不允许和智连组合；要点对点验"请对端自动收听"，
        #   必须先关广播。广播开着时 want_listen 必须为 False（见上一条断言）。
        self.node.config.broadcast = False
        self.node.config.smart_link = ["peer-1"]
        sock2 = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        sock2.bind(("127.0.0.1", 0))
        sock2.settimeout(0.3)
        _FakeSession.port = sock2.getsockname()[1]
        self.node.sender.sessions["r1|peer-1"] = _FakeSession()        # type: ignore[assignment]
        self.node.sender.sessions.pop("channel|peer-1", None)
        self.node.routes = [{"id": "r1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 1.0}]
        self.node.receiver._sock = sock2
        self.node._send_peer_stats(force=True)
        try:
            data2, _addr2 = sock2.recvfrom(4096)
        finally:
            sock2.close()
        self.assertTrue(proto.decode(data2).json()["want_listen"],
                        "点对点那条仍然要请对端自动收听（既有约定，用户点名要过）")


    def test_stats_go_to_a_peer_we_only_listen_to(self) -> None:
        """★ 2026-11-01 用户截图：电脑只在听手机时，两端音量条 1.00 / 0.59 对不上。

        根因：`_send_peer_stats` 原来只遍历"我正在送声音的会话"，电脑单纯收听时
        一个统计包都不发 —— 手机永远收不到电脑的 `gain_rx`，它的「我送它的」
        就只能停在本地值。手机端一直会对"收听目标"回话，电脑这里补齐。
        """
        import socket as _socket

        sock = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.3)
        port = sock.getsockname()[1]
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": port, "web_port": 0}, "127.0.0.1")
        self.node.sender.sessions.clear()
        self.node.routes = [{"id": "in1", "from": ["peer-1"],
                             "to": [self.node.config.node_id], "gain": 0.75}]
        self.node.receiver._sock = sock
        try:
            self.node._send_peer_stats(force=True)
            data, _addr = sock.recvfrom(4096)
        finally:
            sock.close()
        body = proto.decode(data).json()
        self.assertFalse(body["sending"], "单纯收听时不能谎报『我在送声音』")
        self.assertAlmostEqual(float(body["gain_rx"]), 0.75, places=3,
                               msg="电脑的『我听它的』必须报给手机，否则两端音量条永远对不上")

    def test_stats_go_to_a_peer_with_a_route_but_no_audio_yet(self) -> None:
        """★ 2026-11-01「电脑端修改音量手机不同步」的另一个成因。

        `_send_peer_stats` 原来的收件人只来自 `sender.sessions`，且要求
        `packets_sent > 0`。用户先调音量、后开声音（或采集刚好空转）时，这条
        唯一携带 `gain` 的消息一个都不发，手机只能停在旧值 / 滑杆写「—」。
        路由存在就已经说明"这条链路存在" —— 必须把共享增益报过去。
        """
        import socket as _socket

        sock = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.3)
        port = sock.getsockname()[1]
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": port, "web_port": 0}, "127.0.0.1")
        self.node.sender.sessions.clear()          # 还没有任何发送会话
        self.node.routes = [{"id": "out1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 1.56}]
        self.node.receiver._sock = sock
        try:
            self.node._send_peer_stats(force=True)
            data, _addr = sock.recvfrom(4096)
        finally:
            sock.close()
        body = proto.decode(data).json()
        self.assertFalse(body["sending"], "没发出过音频时不能谎报『正在送』")
        self.assertAlmostEqual(float(body["gain"]), 1.56, places=3,
                               msg="电脑的『我送它的』必须在还没出声时也能同步给手机")

    def test_a_remote_gain_burst_lands_on_the_last_value(self) -> None:
        """★ 2026-11-01 真机自测：快速拖动手机滑杆，电脑停在中间值 1.45，松手值 0.51 丢了。

        原因：`_apply_shared_gain` 采纳一次**远端**值后也写 `_gain_local_at`，
        接下来 1.2 秒的远端更新全被"本机用户正在拖"那条 hold 挡掉。
        这条 hold 只该由本机 UI 真正拖动（`note_local_gain_change`）写入。
        """
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831, "web_port": 0}, "198.51.100.10")
        self.node.routes = [{"id": "out1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 1.56}]
        # 模拟一次拖动：远端连续发来中间值，最后松手在 0.50
        for value in (1.45, 0.50):
            self.node._apply_shared_gain("peer-1", "out", value, 1)
        rule = [r for r in self.node.routes if str(r.get("id")) == "out1"][0]
        self.assertAlmostEqual(float(rule["gain"]), 0.50, places=3,
                               msg="一次拖动的最后一个值必须落地，不能被 1.2 秒 hold 挡掉")

    def test_a_mirror_echo_never_undoes_the_local_volume_change(self) -> None:
        """★ 2026-11-01 用户：「电脑端调节音量条手机端不同步」（电脑自己还弹回旧值）。

        对端每 2 秒把它那份"我听它的"（gain_rx）照回来 —— 那就是本机「我送它的」的
        **镜像回声**。旧逻辑按"最后到达的为准"采纳，于是电脑刚拖到 1.05，下一包回声
        1.30 又把路由改回 1.30；手机端看到的永远是旧值。
        这里钉住两件事：
          · 最近报出去的那个值回来 → 只当回声，不采纳；
          · 真正不同的值（对端用户自己拖的，例如 0.51）仍然照常落地。
        """
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831, "web_port": 0}, "198.51.100.10")
        self.node.routes = [{"id": "out1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 1.30}]
        # 本机曾经把 1.30 报给对端（_link_gains 会记下"最近报出去的值"）
        self.node._link_gains("peer-1")
        # 本机用户刚把滑杆拖到 1.05，而且已经过了 1.2 秒防抢 hold
        self.node.note_local_gain_change("out1")
        self.node._gain_local_at["out1"] = time.monotonic() - 2.0
        self.node.routes = [{"id": "out1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 1.05}]
        self.node._apply_shared_gain("peer-1", "out", 1.30, 1)
        rule = [r for r in self.node.routes if str(r.get("id")) == "out1"][0]
        self.assertAlmostEqual(float(rule["gain"]), 1.05, places=3,
                               msg="对端照回来的旧值（镜像回声）不能把本机刚改的音量顶回去")
        # 对端用户真的拖到 0.51：这个值本机没报过，必须照常采纳
        self.node._apply_shared_gain("peer-1", "out", 0.51, 2)
        rule = [r for r in self.node.routes if str(r.get("id")) == "out1"][0]
        self.assertAlmostEqual(float(rule["gain"]), 0.51, places=3,
                               msg="对端用户改的新值仍然要同步过来")

    def test_the_panel_volume_slider_stamps_a_local_change(self) -> None:
        """拖面板滑杆走的是 /api/routes/update —— 它必须记"本机刚动过"。

        旧实现只在 /api/routes（整表保存）里记，而且那里的 `route_id` 根本没定义
        （payload 一 gain 就 NameError）。结果：电脑拖完音量没有任何本地保护，
        对端下一包回声就把值改回去。
        """
        self.node.routes = [{"id": "out1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 1.30}]
        result = self.api.update_route({"id": "out1", "gain": 1.05})
        self.assertTrue(result["ok"])
        self.assertIn("out1", self.node._gain_local_at,
                      "面板拖滑杆必须写本地 hold（否则对端可以立刻抢回音量）")
        rule = [r for r in self.node.routes if str(r.get("id")) == "out1"][0]
        self.assertAlmostEqual(float(rule["gain"]), 1.05, places=3)

    def test_smart_capable_peer_decides_the_request_not_this_pc(self) -> None:
        """★ 2026-11-01 用户：手机开了智连、电脑没开，电脑送声音时手机不会自动收听。

        根因：`want_listen` 被**电脑自己的**「智连」挡掉了。新手机信标里有 `smart:1`
        → 请求必须照发，由手机自己的开关决定（请求 ≠ 命令）；旧手机没这个键时
        继续用保守口径（本机没开智连就不发），免得它收到就替自己打开收听。
        """
        import socket as _socket

        class _FakeSession:
            host = "127.0.0.1"
            port = 0
            node_id = "peer-1"
            route_id = "r1"
            packets_sent = 42
            bytes_sent = 80640

        def send_once(peer_payload: dict) -> bool:
            sock = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(0.3)
            _FakeSession.port = sock.getsockname()[1]
            self.node.registry.update(peer_payload, "198.51.100.10")
            self.node.receiver._sock = sock
            self.node._send_peer_stats(force=True)
            try:
                data, _addr = sock.recvfrom(4096)
            finally:
                sock.close()
            return bool(proto.decode(data).json().get("want_listen"))

        self.node.config.smart_link = []            # 电脑这张卡片没开智连
        self.node.routes = [{"id": "r1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 1.0}]
        self.node.sender.sessions["r1|peer-1"] = _FakeSession()   # type: ignore[assignment]
        self.assertTrue(send_once({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": _FakeSession.port, "web_port": 0,
                                   "smart": 1}),
                        "对端支持智连时，请求要照发 —— 收不收由它自己决定")
        self.assertFalse(send_once({"wl": 1, "id": "peer-1", "name": "手机",
                                    "audio_port": _FakeSession.port, "web_port": 0,
                                    "smart": 0}),
                         "旧对端没有智连能力时，本机没开智连就不该请求（保守口径）")

    def test_smart_link_still_auto_listens_when_the_peer_asks(self) -> None:
        """★ 2.42.1（E）：点对点「智联」没被砍 —— 对端发起、接受后无需手动点收听。"""
        self.node.config.broadcast = False
        self.node.config.smart_link = ["peer-1"]
        self.node.routes = []
        self.node._auto_listen_granted.clear()
        self.node._grant_listen_request("peer-1", "手机", "198.51.100.10")
        rule = next((r for r in self.node.routes
                     if str(r.get("id") or "").startswith("auto-listen-")), None)
        self.assertIsNotNone(rule, "开了智联就必须自动建收听路由")
        self.assertIn(self.node.node_id, [str(t) for t in rule.get("to") or []])
        self.assertIn("peer-1", [str(t) for t in rule.get("from") or []])

        # 广播开着时不能替用户乱收听（现有规则）。
        self.node.config.broadcast = True
        self.node.routes = []
        self.node._grant_listen_request("peer-2", "手机", "198.51.100.11")
        self.assertFalse([r for r in self.node.routes
                          if str(r.get("id") or "").startswith("auto-listen-")])

    def test_without_listening_an_unknown_sender_is_not_played(self) -> None:
        """反向：没开「只听」时，认不出身份的流绝不能被随便放进播放端（那是乱收别人的声音）。"""
        self.node.config.broadcast = False
        self.node.config.listen = False
        self.node.registry._peers.clear()
        self.assertEqual(self.node.routes_for_sender("从未见过的节点"), set())

    # -- 面板脚本：同名函数不能再来一份（正是它让定时刷新失效的） -----------

class TestListenQuality(unittest.TestCase):
    """★ 2.46.12：手机网页版听众三档（省电 / 均衡 / 音质）。"""

    def test_tiers_and_block_sizes(self):
        from audiomixing import webui

        self.assertEqual(webui.normalize_listen_quality("saver"), "saver")
        self.assertEqual(webui.normalize_listen_quality("QUALITY"), "quality")
        self.assertEqual(webui.normalize_listen_quality("loud"), "balanced")
        self.assertEqual(
            (webui.listen_format("saver")["rate"],
             webui.listen_format("saver")["channels"],
             webui.listen_format("saver")["block_bytes"]), (24000, 1, 480))
        self.assertEqual(
            (webui.listen_format("balanced")["rate"],
             webui.listen_format("balanced")["channels"],
             webui.listen_format("balanced")["block_bytes"]), (48000, 1, 960))
        self.assertEqual(
            (webui.listen_format("quality")["rate"],
             webui.listen_format("quality")["channels"],
             webui.listen_format("quality")["block_bytes"]), (48000, 2, 1920))
        # 480 帧 48k 立体声 PCM16（1920 字节）→ 各档固定块长
        pcm = b"\x01\x00\x02\x00" * 480
        self.assertEqual(len(webui.listen_pcm(pcm, "saver")), 480)
        self.assertEqual(len(webui.listen_pcm(pcm, "balanced")), 960)
        self.assertEqual(len(webui.listen_pcm(pcm, "quality")), 1920)

    def test_ws_text_payload_unmasks_client_frame(self):
        """★ 2.46.12：连接内切档要能解析浏览器发来的带掩码文本帧。"""
        from audiomixing.webui import ws_text_payload

        msg = b'{"type":"quality","quality":"quality"}'
        mask = b"\x01\x02\x03\x04"
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(msg))
        frame = bytes([0x81, 0x80 | len(msg)]) + mask + body
        self.assertEqual(ws_text_payload(frame), msg.decode("utf-8"))
        self.assertEqual(ws_text_payload(b"\x81\x02hi"), "hi")
        self.assertEqual(ws_text_payload(b"\x82\x02hi"), "", "二进制帧不是控制消息")

    def test_config_normalizes_unknown_value(self):
        from audiomixing.config import Config

        p = _mkdtemp("am-lq-") / "config.json"
        p.write_text(json.dumps({"listen_quality": "LOUD"}), encoding="utf-8")
        cfg = Config.load(p)
        self.assertEqual(cfg.listen_quality, "balanced")


class TestCustomPorts(unittest.TestCase):
    """v2.10：自定义端口只出现在「设置」页；保存只落盘，重启才生效。"""

    def setUp(self) -> None:
        import tempfile as _tempfile

        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import AudioMixingApi

        cfg = Config()
        cfg.web_port = 17800
        cfg.audio_port = 47831
        cfg.discovery_port = 47830
        self.node = AudioMixingNode(cfg, audio_port=47831, discovery_port=47830)
        self.node.devices = []
        self.api = AudioMixingApi(self.node)
        self.cfg_file = _mkdtemp(prefix="am-ports-") / "config.json"
        # 注入保存路径：测试不能写进用户真正的 config.json
        self.api.config_save_path = self.cfg_file
        self._real_list_all = audio_base.list_all_devices
        audio_base.list_all_devices = lambda: []

    def tearDown(self) -> None:
        audio_base.list_all_devices = self._real_list_all
        try:
            self.node.stop()
        except Exception:
            pass

    def test_legacy_default_name_migrates_to_hostname(self) -> None:
        """★ 2026-11-02 用户：电脑在别人设备上显示成「本机」。

        老配置把默认名存成了「本机」；新默认是主机名（2024TSJ）。
        只有"从没改过"的旧默认值才迁移，用户自己起的名字必须原样保留。
        """
        import json as _json

        from audiomixing.config import Config, default_node_name

        def load_with(name: str) -> str:
            p = _mkdtemp(prefix="am-name-") / "config.json"
            p.write_text(_json.dumps({"name": name, "node_id": "n1",
                                      "discovery_port": 17830,
                                      "audio_port": 47831, "web_port": 17800},
                                     ensure_ascii=False), encoding="utf-8")
            cfg = Config.load(p)
            saved = _json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(saved["name"], cfg.name, "迁移必须落盘，下一次启动才是新名字")
            return cfg.name

        host = default_node_name()
        self.assertEqual(load_with("本机"), host, "旧默认「本机」必须迁成主机名")
        self.assertEqual(load_with("我的电脑"), host, "旧默认「我的电脑」必须迁成主机名")
        self.assertEqual(load_with("客厅电脑"), "客厅电脑", "用户自己起的名字一律不动")

    def test_old_default_discovery_port_migrates_but_custom_stays(self) -> None:
        """★ 2026-11-01 用户：两端默认发现端口改为 17830。

        老配置里的 47830 是"从没改过"的默认值 → 升级时自动搬；用户自己填的
        17930 之类不能动，否则会把人家特意避开冲突的设置改掉。
        """
        import json as _json
        import tempfile as _tempfile

        from audiomixing.config import Config

        def load_with(port: int) -> int:
            p = _mkdtemp(prefix="am-mig-") / "config.json"
            p.write_text(_json.dumps({"discovery_port": port, "audio_port": 47831,
                                      "web_port": 17800}), encoding="utf-8")
            cfg = Config.load(p)
            saved = _json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(saved["discovery_port"], cfg.discovery_port,
                             "迁移必须落盘，下一次启动才是新默认")
            return cfg.discovery_port

        self.assertEqual(load_with(47830), 17830, "旧默认必须迁到 17830")
        self.assertEqual(load_with(17930), 17930, "用户自定义端口一律不动")

    def test_ports_are_saved_and_need_restart(self) -> None:
        result = self.api.set_settings({"web_port": 18001, "audio_port": 18031,
                                        "discovery_port": 18030})
        self.assertTrue(result["restart_required"],
                        "端口是启动时绑死的，保存后必须如实返回'要重启'")
        self.assertFalse(result["restart_scheduled"],
                         "源码/测试模式绝不能自动重启调用者进程")
        self.assertEqual(result["restart_blocked"], "not-enabled")
        self.assertIn("手动重启", result["restart_note"])
        # 运行中的这份不能改：信标/横幅还在用旧端口，改了就会广播一个没在听的端口
        self.assertEqual(self.node.config.web_port, 17800)
        self.assertEqual(result["pending_ports"]["web_port"], 18001)
        import json as _json
        saved = _json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["web_port"], 18001)
        self.assertEqual(saved["audio_port"], 18031)
        self.assertEqual(saved["discovery_port"], 18030)

    def test_later_settings_save_keeps_pending_restart_ports(self) -> None:
        """★ 2.46.29：端口保存后，后续普通设置不能把旧运行端口写回磁盘。"""
        import json as _json

        first = self.api.set_settings({"web_port": 18001, "audio_port": 18031,
                                       "discovery_port": 18030})
        self.assertTrue(first["restart_required"])
        self.assertEqual(self.node.config.web_port, 17800)

        # 用户尚未重启，又点了一次频道/设备设置。
        self.api.set_settings({"channel_gain": 0.8})
        saved = _json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["web_port"], 18001,
                         "普通保存不得覆盖已落盘、等待重启的新面板端口")
        self.assertEqual(saved["audio_port"], 18031)
        self.assertEqual(saved["discovery_port"], 18030)
        self.assertEqual(self.node.config.web_port, 17800,
                         "待重启端口仍不能变成当前运行端口")

        # 非 /api/settings 的保存路径（手机音源、蓝牙等）也不能覆盖待重启端口。
        self.node.config.channel_gain = 0.7
        self.node.config.save(self.cfg_file, strict=True)
        saved = _json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["web_port"], 18001)

        # 用户重新保存与当前运行值相同的端口，不应误判为“没有变化”；
        # 这会取消之前的待重启设置并写回当前值。
        result = self.api.set_settings({"web_port": 17800, "audio_port": 47831,
                                        "discovery_port": 47830})
        self.assertTrue(result["restart_required"],
                        "从待重启的 18001 改回当前 17800 仍需取消重启变更")
        saved = _json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["web_port"], 17800)
        self.assertFalse(self.api._pending_ports, "已写回当前端口，待重启差异应清空")

    def test_saving_the_same_ports_does_not_restart(self) -> None:
        """★ 2026-11-01：页面每次保存都会带三个端口；原样点一下不能把程序重启一遍。"""
        result = self.api.set_settings({"web_port": 17800, "audio_port": 47831,
                                        "discovery_port": 47830})
        self.assertFalse(result["restart_required"])
        self.assertFalse(result["restart_scheduled"])
        self.assertEqual(result["changed"], [], "端口没变时不要报成已修改")
        self.assertEqual(result["restart_note"], "端口没有变化。")

    def test_port_args_are_dropped_for_the_restart_command_line(self) -> None:
        """自动重启时 `serve` 的命令行必须去掉三个端口，改从新配置读。"""
        from audiomixing.webui import AudioMixingApi

        self.assertEqual(
            AudioMixingApi._strip_port_args(
                ["serve", "--host", "127.0.0.1", "--web-port", "50930",
                 "--audio-port=50931", "--discovery-port", "50932", "--simulate"]),
            ["serve", "--host", "127.0.0.1", "--simulate"])

    def test_the_restart_helper_is_reachable_when_frozen(self) -> None:
        """★ 2026-11-01 真机自测抓到的回归：`_is_frozen` 是 AudioMixingApi 的方法。

        写成 `WebUI._is_frozen()` 会 AttributeError，被 except 吞成 `not-frozen`，
        表现就是"端口保存成功但从不自动重启"。这里把 frozen 伪装成 True，
        并 mock 掉真正拉起进程 / 退出进程的两步，只钉住判断链。
        """
        import sys as _sys
        from unittest import mock

        from audiomixing.webui import AudioMixingApi

        api = AudioMixingApi(self.node, restart_argv=["serve", "--host", "127.0.0.1"])
        api._is_frozen = lambda: True          # type: ignore[assignment]
        with mock.patch("audiomixing.tray._real_exe", return_value=_sys.executable), \
                mock.patch("subprocess.Popen") as popen, \
                mock.patch("threading.Thread") as thread:
            ok, blocked = api._schedule_restart()
        self.assertTrue(ok, "打包形态 + 给了 restart_argv 时必须能调度重启")
        self.assertEqual(blocked, "")
        popen.assert_called_once()
        script = popen.call_args[0][0][-1]
        self.assertIn("Start-Process", script)
        thread.assert_called_once()

    def test_port_equal_to_web_plus_one_is_rejected(self) -> None:
        from audiomixing.webui import ApiError

        with self.assertRaises(ApiError) as ctx:
            self.api.set_settings({"audio_port": 17801})   # 面板端口 +1 是手机长连接口
        self.assertEqual(ctx.exception.status, 400)

    def test_out_of_range_port_is_rejected(self) -> None:
        from audiomixing.webui import ApiError

        with self.assertRaises(ApiError) as ctx:
            self.api.set_settings({"web_port": 80})
        self.assertEqual(ctx.exception.status, 400)

    def test_listen_quality_setting_and_status(self) -> None:
        """★ 2.46.12：三档音质可通过 /api/settings 切换，状态里带真实格式。"""
        from audiomixing.webui import ApiError

        self.api.set_settings({"listen_quality": "quality"})
        self.assertEqual(self.node.config.listen_quality, "quality")
        st = self.api.status()
        self.assertEqual(st["listen_quality"]["local"], "quality")
        self.assertEqual(st["listen_quality"]["format"]["channels"], 2)
        self.assertEqual(st["listen_quality"]["format"]["rate"], 48000)
        with self.assertRaises(ApiError) as ctx:
            self.api.set_settings({"listen_quality": "loud"})
        self.assertEqual(ctx.exception.status, 400)

    def test_audio_port_65534_has_no_broadcast_neighbour(self) -> None:
        """★ 2.46.10：广播端口 = 音频端口 + 1，65534 会算出 65535（保存成功、重启绑不上）。"""
        from audiomixing.webui import ApiError

        with self.assertRaises(ApiError) as ctx:
            self.api.set_settings({"audio_port": 65534})
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("65534", str(ctx.exception))

    def test_add_peer_rejects_non_numeric_port(self) -> None:
        """★ 2.46.10：外部输入（页面/CLI/MCP）给非数字端口时不能 500。"""
        from audiomixing.webui import ApiError

        with self.assertRaises(ApiError) as ctx:
            self.api.add_peer({"host": "192.168.0.50", "port": "abc"})
        self.assertEqual(ctx.exception.status, 400)

    def test_devices_api_does_not_force_enumerate_every_poll(self) -> None:
        """★ 2.46.11：主面板每 800ms 调 /api/devices；强制枚举会反复打开蓝牙端点，
        正在播的蓝牙音频就会一卡一卡。必须走 refresh_devices(force=False) 的缓存。"""
        calls = []
        orig = self.node.refresh_devices
        self.node.refresh_devices = (          # type: ignore[method-assign]
            lambda force=False: calls.append(force) or self.node.devices)
        try:
            self.api.devices()
        finally:
            self.node.refresh_devices = orig            # type: ignore[method-assign]
        self.assertEqual(calls, [False], "面板轮询必须走缓存，不能 force=True")

    def test_unwritable_config_is_reported_not_faked(self) -> None:
        """磁盘写不进去时必须报错，不能回一个“已保存”。"""
        from audiomixing.webui import ApiError

        blocker = _mkdtemp(prefix="am-blocked-") / "blocker"
        blocker.write_text("x", encoding="utf-8")
        self.api.config_save_path = blocker / "config.json"   # 父路径是个文件
        with self.assertRaises(ApiError) as ctx:
            self.api.set_settings({"web_port": 18002})
        self.assertEqual(ctx.exception.status, 500)
        # 运行中的端口不能被改坏
        self.assertEqual(self.node.config.web_port, 17800)

        # ★ 2.46.29：同一请求前面的频道修改也必须随写盘失败一起回滚。
        self.node.config.broadcast = False
        self.node.config.listen = True
        with self.assertRaises(ApiError):
            self.api.set_settings({"channel_mode": "broadcast", "web_port": 18003})
        self.assertFalse(self.node.config.broadcast)
        self.assertTrue(self.node.config.listen)
        self.assertIsNone(self.api._pending_ports,
                          "失败的端口保存不能留下待重启状态")

    def test_add_peer_save_failure_reports_error_and_rolls_back(self) -> None:
        """★ 2.59.24（审查第 7 条）：用户添加手动设备写盘失败要报错，不能假装成功。"""
        from unittest import mock
        from audiomixing.webui import ApiError

        before_manual = list(self.node.config.manual_peers)
        with mock.patch.object(self.node.config, "save", side_effect=OSError("disk full")):
            with self.assertRaises(ApiError) as ctx:
                self.api.add_peer({"host": "192.168.1.50", "audio_port": 47831, "name": "x"})
        self.assertEqual(ctx.exception.status, 500)
        self.assertEqual(self.node.config.manual_peers, before_manual)
        self.assertIsNone(self.node.registry.get("manual:192.168.1.50"))

    def test_launcher_reads_port_from_config(self) -> None:
        """启动器不能还写死 17800：改端口后再双击必须找到同一个实例。"""
        from audiomixing.config import Config

        home = _mkdtemp(prefix="am-home-")
        cfg = Config()
        cfg.web_port = 18010
        cfg.save(home / "config.json")
        old = os.environ.get("AUDIOMIXING_HOME")
        os.environ["AUDIOMIXING_HOME"] = str(home)
        try:
            import audiomixing_launcher as launcher
            self.assertEqual(launcher._configured_web_port(), 18010)
        finally:
            if old is None:
                os.environ.pop("AUDIOMIXING_HOME", None)
            else:
                os.environ["AUDIOMIXING_HOME"] = old


def _free_tcp_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _free_tcp_pair() -> int:
    for _ in range(80):
        port = _free_tcp_port()
        if port >= 65534:
            continue
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(("127.0.0.1", port + 1))
            return port
        except OSError:
            continue
        finally:
            probe.close()
    raise RuntimeError("找不到连续两个空闲 TCP 端口")


class TestHttpSecurity(unittest.TestCase):
    """v2.11：面板不再对任意网站开放；写接口只认同源；输出做转义。"""

    def setUp(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import WebUI

        self._real_list_all = audio_base.list_all_devices
        audio_base.list_all_devices = lambda: []
        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        self.node = AudioMixingNode(cfg, audio_port=_free_tcp_port(),
                                    discovery_port=_free_tcp_port(), simulate=True)
        self.node.devices = []
        self.ui = WebUI(self.node, host="127.0.0.1", port=_free_tcp_pair())
        self.port = self.ui.start()
        self.base = "http://127.0.0.1:%d" % self.port

    def tearDown(self) -> None:
        try:
            self.ui.stop()
        except Exception:
            pass
        try:
            self.node.stop()
        except Exception:
            pass
        audio_base.list_all_devices = self._real_list_all

    def _request(self, method: str, path: str, body=None, origin: str | None = None,
                 raw: bytes | None = None, ctype: str = "application/json",
                 headers: dict | None = None):
        data = raw if raw is not None else (None if body is None
                                            else json.dumps(body).encode("utf-8"))
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", ctype)
        if origin:
            req.add_header("Origin", origin)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def test_no_cors_and_no_python_version_in_headers(self) -> None:
        status, headers, _ = self._request("GET", "/plain")
        self.assertEqual(status, 200)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"),
                          "不能再让任意网站读到面板")
        self.assertEqual(headers.get("Server"), "AudioMixing",
                         "Server 头不能泄露 Python 版本")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

    def test_http11_keep_alive_reuses_connection_and_closes_on_unread_body_reject(self) -> None:
        """★ 2.54.29：面板接口改 HTTP/1.1 keep-alive，避免每 800ms 轮询都留下 TIME_WAIT 端口。"""
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/api/status")
            r1 = conn.getresponse()
            r1.read()
            self.assertEqual(r1.version, 11)
            self.assertFalse(r1.will_close, "HTTP/1.1 面板接口应复用连接")
            conn.request("GET", "/api/status")
            r2 = conn.getresponse()
            r2.read()
            self.assertEqual(r2.status, 200)
            conn.request("POST", "/api/settings", body=b'{"codec":"pcm_s16"}',
                         headers={"Content-Type": "application/json",
                                  "Origin": "http://evil.example"})
            r3 = conn.getresponse()
            r3.read()
            self.assertEqual(r3.status, 403)
            self.assertTrue(r3.will_close, "带未读请求体就拒绝的响应必须断开连接，避免 keep-alive 错位")
        finally:
            conn.close()

    def test_options_does_not_allow_cross_origin(self) -> None:
        status, headers, _ = self._request("OPTIONS", "/api/settings",
                                           origin="http://evil.example")
        self.assertEqual(status, 204)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_cross_origin_post_is_rejected(self) -> None:
        status, _, _ = self._request("POST", "/api/settings", {"codec": "pcm_s16"},
                                     origin="http://evil.example")
        self.assertEqual(status, 403)

    def test_same_origin_post_is_allowed(self) -> None:
        status, _, body = self._request("POST", "/api/settings", {"codec": "pcm_s16"},
                                        origin="http://127.0.0.1:%d" % self.port)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_plain_page_escapes_node_name(self) -> None:
        self.node.name = "<img src=x onerror=alert(1)>"
        status, _, body = self._request("GET", "/plain")
        self.assertEqual(status, 200)
        text = body.decode("utf-8")
        self.assertIn("&lt;img", text)
        self.assertNotIn("<img src=x", text)

    def test_firewall_get_is_rejected(self) -> None:
        # 以前一个 <img src=".../api/firewall"> 就能弹 UAC；现在只收 POST。
        with mock.patch("audiomixing.tray.add_firewall_rules") as called:
            status, _, _ = self._request("GET", "/api/firewall")
            self.assertEqual(status, 405)
            called.assert_not_called()

    def test_mic_stream_rejects_absurd_rate(self) -> None:
        status, _, _ = self._request("POST", "/api/mic/stream?name=phone&rate=999999",
                                     raw=b"\x00\x00", ctype="application/octet-stream")
        self.assertEqual(status, 400)

    def test_mic_stream_requires_token_and_revoke_stops_stream(self) -> None:
        """★ 2.59.24（审查第 3 条）：未带令牌拒收、令牌绑定名称、断开后立即失效且显示来源。"""
        from audiomixing.audio.backends import netmic

        name = "mic-token-test"
        netmic.close_mic(name)
        self.addCleanup(netmic.close_mic, name)
        status, headers, body = self._request(
            "POST", "/api/mic/stream?name=%s&rate=48000" % name,
            raw=b"\x00\x00", ctype="application/octet-stream")
        self.assertEqual(status, 403)
        self.assertTrue(json.loads(body).get("need_mic_token"))
        self.assertEqual(headers.get("Connection"), "close",
                         "未读请求体就拒绝时必须断开连接")

        token = self.ui.api.issue_mic_token(name)
        status, _, _ = self._request(
            "POST", "/api/mic/stream?name=other-name&rate=48000",
            raw=b"\x00\x00", ctype="application/octet-stream",
            headers={"X-AudioMixing-Mic-Token": token})
        self.assertEqual(status, 403, "令牌必须绑定到签发时的推流名称")
        status, _, body = self._request(
            "POST", "/api/mic/stream?name=%s&rate=48000" % name,
            raw=b"\x00\x00", ctype="application/octet-stream",
            headers={"X-AudioMixing-Mic-Token": token})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])
        mic = netmic.MICS.get(name)
        self.assertIsNotNone(mic)
        self.assertEqual(mic.describe().get("source_ip"), "127.0.0.1",
                         "面板要能显示推流来源地址")

        status, _, body = self._request("POST", "/api/mic/revoke", {"name": name})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["removed"])
        self.assertNotIn(name, netmic.MICS, "断开必须立即移除网络音源")
        status, _, _ = self._request(
            "POST", "/api/mic/stream?name=%s&rate=48000" % name,
            raw=b"\x00\x00", ctype="application/octet-stream",
            headers={"X-AudioMixing-Mic-Token": token})
        self.assertEqual(status, 403, "撤销后旧令牌必须立即失效")

    def test_mic_token_rate_limit_and_local_only_qr(self) -> None:
        """★ 2.59.24（审查第 3 条）：单令牌限速，且扫码令牌只允许本机面板生成。"""
        api = self.ui.api
        token = api.issue_mic_token("rate-test")
        ok, _ = api.check_mic_token(token, "rate-test", "127.0.0.1", 300 * 1024)
        self.assertTrue(ok)
        ok, reason = api.check_mic_token(token, "rate-test", "127.0.0.1", 300 * 1024)
        self.assertFalse(ok)
        self.assertEqual(reason, "rate", "1 秒内超过 512KB 必须拒绝")
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status, _, _ = self._request("GET", "/qr?what=mic")
        self.assertEqual(status, 403, "局域网客户端不能自行生成推流令牌")
        before = len(api._mic_tokens)
        with mock.patch("audiomixing.webui._qr_png", return_value=b"png"):
            status, headers, _ = self._request("GET", "/qr?what=mic")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertGreaterEqual(len(api._mic_tokens), before)

    def test_foreign_host_is_rejected(self) -> None:
        """DNS rebinding：域名解析到 127.0.0.1 时 Host 仍是恶意域名，必须拒绝。"""
        req = urllib.request.Request(self.base + "/healthz")
        req.add_unredirected_header("Host", "evil.example")
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        self.assertEqual(status, 403)

    def test_a_lan_write_without_the_token_is_rejected(self) -> None:
        """★ 2.46.23：同一 Wi-Fi 下的设备不能直接改设置/路由。"""
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status, _, body = self._request("POST", "/api/settings", {"codec": "pcm_s16"})
        self.assertEqual(status, 403)
        data = json.loads(body)
        self.assertTrue(data.get("need_token"), "要告诉页面需要填令牌，它才能弹输入框")
        self.assertIn("令牌", data.get("error", ""))

    def test_a_lan_write_with_the_token_is_allowed(self) -> None:
        token = self.ui.api.access_token
        self.assertTrue(token, "服务启动时必须生成令牌")
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status, _, _ = self._request("POST", "/api/settings", {"codec": "pcm_s16"},
                                         headers={"X-AudioMixing-Token": token})
        self.assertEqual(status, 200)
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status, _, _ = self._request("POST", "/api/settings", {"codec": "pcm_s16"},
                                         headers={"X-AudioMixing-Token": "wrong-token"})
        self.assertEqual(status, 403, "错误令牌必须被拒绝")

    def test_the_token_is_only_shown_to_the_local_panel(self) -> None:
        status, _, body = self._request("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body).get("access_token"), self.ui.api.access_token,
                         "本机面板要能看到令牌（它只在这台电脑上显示）")
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status, _, body = self._request("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertNotIn("access_token", json.loads(body), "局域网页面拿不到令牌")

    def test_a_local_panel_can_rotate_the_lan_token(self) -> None:
        """★ 2.47.1：本机可以换新令牌；旧令牌立即失效，新令牌可用。"""
        old = self.ui.api.access_token
        status, _, body = self._request("POST", "/api/token/rotate", {})
        self.assertEqual(status, 200)
        new = json.loads(body).get("access_token")
        self.assertTrue(new, "换新后必须返回新令牌")
        self.assertNotEqual(new, old, "换新必须真的换一串")
        self.assertEqual(self.ui.api.access_token, new)
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status_old, _, _ = self._request(
                "POST", "/api/settings", {"codec": "pcm_s16"},
                headers={"X-AudioMixing-Token": old})
        self.assertEqual(status_old, 403, "旧令牌必须立刻失效")
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status_new, _, _ = self._request(
                "POST", "/api/settings", {"codec": "pcm_s16"},
                headers={"X-AudioMixing-Token": new})
        self.assertEqual(status_new, 200, "新令牌必须能用")

    def test_a_lan_client_cannot_rotate_the_token(self) -> None:
        """★ 2.47.1：局域网设备即使拿着旧令牌也不能换令牌。"""
        token = self.ui.api.access_token
        with mock.patch("audiomixing.webui._is_local_client", return_value=False):
            status, _, body = self._request(
                "POST", "/api/token/rotate", {},
                headers={"X-AudioMixing-Token": token})
        self.assertEqual(status, 403)
        self.assertEqual(self.ui.api.access_token, token, "被拒绝时不能偷偷换掉")

    def test_removed_multi_repair_endpoint_is_gone(self) -> None:
        """★ 2026-12-19：多耳机「重新应用路由」整套移除，旧接口也不该再存在。"""
        status, _, _ = self._request("POST", "/api/repair", {})
        self.assertEqual(status, 404)

    def test_a_second_local_nic_ip_is_also_treated_as_local(self) -> None:
        """★ 2.46.27（用户反馈）：本机有 .102 / .103 两块网卡时，用哪个 IP
        打开面板都要能拿到令牌，不能因为 hostname 只解析出一个地址就当成局域网设备。
        """
        from audiomixing import webui

        fake = {"interfaces": [
            {"address": "192.168.0.102", "kind": "private"},
            {"address": "192.168.0.103", "kind": "private"},
        ]}
        webui._LOCAL_IPS.clear()
        webui._LOCAL_IPS_AT = 0.0
        self.addCleanup(webui._LOCAL_IPS.clear)
        self.addCleanup(setattr, webui, "_LOCAL_IPS_AT", 0.0)
        with mock.patch.object(webui.disc, "lan_report", return_value=fake):
            self.assertTrue(webui._is_local_client("192.168.0.103"))
            self.assertFalse(webui._is_local_client("192.168.1.50"))


class TestNetMicLimits(unittest.TestCase):
    """名字/采样率/槽位都要有上限 —— 否则局域网一台机器就能把内存刷起来。"""

    def test_name_and_rate_are_clamped(self) -> None:
        from audiomixing.audio.backends import netmic

        mic = netmic.open_mic("x" * 200, 10 ** 9)
        try:
            self.assertEqual(len(mic.name), 64)
            self.assertEqual(mic.device_rate, 48000)
        finally:
            netmic.close_mic(mic.name, mic)

    def test_slot_count_is_capped(self) -> None:
        from audiomixing.audio.backends import netmic

        for m in list(netmic.MICS.values()):
            netmic.close_mic(m.name, m)
        for i in range(netmic.MAX_MICS):
            netmic.open_mic("填充音源-%d" % i)
        with self.assertRaises(ValueError):
            netmic.open_mic("再多一个音源")
        for m in list(netmic.MICS.values()):
            netmic.close_mic(m.name, m)


class TestQuickStartAndVersion(unittest.TestCase):
    """「🚀 快速上手」四步自检 + 采集源空转自动回退 + 版本可见性（2026-10-12 第二轮）。

    用户的五个真实失败没有一个是他操作错，全是"没人告诉你怎么配"：
      ① 电脑在采一块空转的虚拟声卡（145 秒没有数据）—— 面板只显示 0 B；
      ② 广播音源被设成一台手机 —— 静默失效、0 字节；
      ③ 桌面上三个 exe，他跑的是 7 小时前的 v1.2 —— 所有修复都不在里面。

    这一组钉住的是"第一次用必然成功"：
      · 向导四步的结论必须和人看到的一致，并且每步都能一键修；
      · 采集源真的没数据时自动换到一块**试采确实收到过音频**的设备，并明确告知；
      · 面板要显示版本号与构建时间，发现更新的 exe 要提醒。
    """

    UU = "扬声器 (UU远程虚拟音频设备)"
    SPEAKER = "扬声器 (Realtek(R) Audio)"

    def setUp(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import AudioMixingApi

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "2024TSJ"
        cfg.routes = []
        cfg.broadcast = True
        cfg.listen = False
        cfg.local = True
        cfg.channel_sources = []
        cfg.broadcast_excluded = []
        self.node = AudioMixingNode(cfg, audio_port=47899, discovery_port=47898, simulate=False)
        self.node.devices = []
        self.api = AudioMixingApi(self.node)
        self._real_list_all = audio_base.list_all_devices
        audio_base.list_all_devices = lambda: list(self.node.devices)
        self._real_probe = self.node._probe_capture

    def tearDown(self) -> None:
        audio_base.list_all_devices = self._real_list_all
        self.node._probe_capture = self._real_probe          # type: ignore[method-assign]
        try:
            self.node.stop()
        except Exception:
            pass

    # -- 小工具 -----------------------------------------------------------
    def _set_devices(self, *devices) -> None:
        self.node.devices = list(devices)
        self.node.devices_refreshed_at = time.time()

    @staticmethod
    def _source_device(name: str) -> audio_base.AudioDevice:
        return audio_base.AudioDevice("src-1", name, audio_base.KIND_SOURCE, "wasapi",
                                      "loopback", is_default=True)

    @staticmethod
    def _sink_device(name: str, default: bool = False) -> audio_base.AudioDevice:
        return audio_base.AudioDevice("snk-" + name[:6], name, audio_base.KIND_SINK, "wasapi",
                                      "render", is_default=default)

    def _add_peer(self, name: str, host: str = "198.51.100.10") -> None:
        self.node.registry.update(
            {"wl": 1, "id": "peer-" + name, "name": name, "audio_port": 47831,
             "web_port": 8080}, host)

    def _fake_capture(self, name: str, blocks: int = 0, age: float | None = None,
                      alive: float = 0.5) -> None:
        self.node.hub.stats = lambda: [{          # type: ignore[method-assign]
            "name": name + " [loopback]",
            "spec": {"backend": "wasapi", "device": name, "loopback": True},
            "blocks_read": blocks,
            "frames_read": blocks * 480,
            "last_data_age_s": age,
            "alive_for_s": alive,
            "error": "",
        }]

    def _mark_dead_for(self, name: str, seconds: float) -> None:
        """把"这块设备已经连续 N 秒没数据"直接写进引擎的记录里（跨采集重建那份）。"""
        self.node._dead_since[self.node._device_name_key(name)] = time.monotonic() - seconds

    def _stub_probe_alive(self, alive: bool = True) -> list[str]:
        """替掉真开设备的试采：记录被试采过谁，并按 alive 返回。"""
        tried: list[str] = []

        def fake(name, timeout=2.0):
            tried.append(name)
            return {"alive": alive, "blocks": 3 if alive else 0, "frames": 1440,
                    "peak": 0.08 if alive else 0.0, "error": "", "seconds": 0.1}

        self.node._probe_capture = fake                 # type: ignore[method-assign]
        return tried

    # -- 第 1 步：采集源到底有没有声音？ -----------------------------------
    def test_the_guide_reports_a_stalled_capture(self) -> None:
        """用户现场：采的是空转的虚拟声卡 —— 向导必须说"采不到声音"，并给一键换。"""
        self._set_devices(self._sink_device(self.UU, default=True), self._source_device(self.UU),
                          self._sink_device(self.SPEAKER))
        self.node.config.channel_sources = [self.UU]
        self.node.config.source_device = self.UU
        self._fake_capture(self.UU)
        self._mark_dead_for(self.UU, 145.5)
        guide = self.api.guide()
        step1 = guide["steps"][0]
        self.assertEqual(step1["state"], "bad")
        self.assertIn("采不到声音", step1["text"])
        self.assertIn(self.UU, step1["text"])
        apis = {a["api"] for a in step1["actions"]}
        self.assertIn("/api/guide/fix", apis, "第 1 步必须给「一键修」按钮")

    def test_the_guide_says_it_works_when_everything_is_green(self) -> None:
        """四步都过时，必须给一句明确的结论（用户要的就是这句"可以用了"）。"""
        self._add_peer("M332BF")
        self._set_devices(self._sink_device(self.SPEAKER, default=True),
                          self._source_device(self.SPEAKER))
        self.node.config.channel_sources = [self.SPEAKER]
        self.node.config.source_device = self.SPEAKER
        self._fake_capture(self.SPEAKER, blocks=900, age=0.2)
        guide = self.api.guide()
        states = [s["state"] for s in guide["steps"][:3]]
        self.assertEqual(states, ["ok", "ok", "ok"], guide["steps"][:3])
        self.assertTrue(guide["ready"])
        self.assertIn("可以用了 ✓", guide["summary"])

    def test_the_phone_listen_address_skips_virtual_adapters(self) -> None:
        """★ 2026-10-26：快速上手第 4 步给的地址必须是手机真能连上的那块网卡。

        现场报告里给的是 172.18.x.x（WSL/Hyper-V 虚拟网卡），手机打不开；
        真实局域网是 192.168.137.x。排序口径必须和二维码/面板一致。
        """
        from unittest import mock

        from audiomixing.net import discovery as disc

        report = {"interfaces": [
            {"address": "172.18.0.1", "kind": "private"},
            {"address": "192.168.1.10", "kind": "private"},
        ]}
        with mock.patch.object(disc, "lan_report", return_value=report):
            url = self.api.phone_listen_url()
        self.assertEqual(url, "http://192.168.1.10:17800/listen", url)

    def test_panel_banner_uses_the_best_address_not_interface_zero(self) -> None:
        """★ 2026-11-06（真实截图自查）：横幅原来取 interfaces[0]。

        这台机器第一项是 Hyper-V/WSL 的 172.23.128.1，界面把它印成
        "别的电脑/手机用这个网址打开"，手机连不上；服务端必须下发 preferred。
        """
        from audiomixing.webui import _network_payload

        report = {"interfaces": [
            {"address": "172.23.128.1", "kind": "private"},
            {"address": "192.168.0.105", "kind": "private"},
        ]}
        node = types.SimpleNamespace(
            registry=types.SimpleNamespace(snapshot=lambda: []),
            config=types.SimpleNamespace(manual_peers=[]))
        payload = _network_payload(node, report)
        self.assertEqual(payload["preferred"], "192.168.0.105")
        self.assertEqual(len(payload["interfaces"]), 2)

    def test_startup_banner_lists_the_reachable_address_first(self) -> None:
        """★ 2026-11-06（真实启动自查）：控制台横幅也照 interfaces[0] 打印。

        真实输出里第一行是 `http://172.23.128.1:...`（WSL/Hyper-V），手机连不上；
        `--open-browser` 还会直接打开这个死地址。启动横幅必须把推荐地址排第一。
        """
        from audiomixing import cli

        report = {"interfaces": [
            {"address": "172.23.128.1", "kind": "private"},
            {"address": "192.168.0.105", "kind": "private"},
            {"address": "26.60.122.130", "kind": "public"},
        ]}
        node = types.SimpleNamespace(
            registry=types.SimpleNamespace(snapshot=lambda: []),
            config=types.SimpleNamespace(manual_peers=[]))
        ips = cli._ordered_lan_ips(node, report)
        self.assertEqual(ips[0], "192.168.0.105", ips)
        self.assertNotIn("26.60.122.130", ips, "非局域网地址不许进横幅")
        self.assertEqual(len(ips), 2)

    def test_self_host_prefers_the_subnet_a_known_peer_is_on(self) -> None:
        """★ 2026-11-03（Q1）：本机地址不能取 interfaces[0]（Hyper-V 的 172.26.x）。

        有对端时，和它对端同 /24 的那块网卡才是手机真正能到达的本机地址。
        """
        from audiomixing.webui import _best_local_address

        report = {"interfaces": [
            {"address": "172.26.192.1", "subnet": "172.26.192.0/24", "kind": "private"},
            {"address": "192.168.0.111", "subnet": "192.168.0.0/24", "kind": "private"},
        ]}
        node = types.SimpleNamespace(
            registry=types.SimpleNamespace(snapshot=lambda: [{"host": "192.168.0.100"}]),
            config=types.SimpleNamespace(manual_peers=[]))
        self.assertEqual(_best_local_address(node, report), "192.168.0.111")

    def test_self_host_falls_back_to_the_wired_private_range_without_peers(self) -> None:
        """没有对端时退回网段排序：192.168 优先，172.16~31（WSL/Hyper-V）最后。"""
        from audiomixing.webui import _best_local_address

        report = {"interfaces": [
            {"address": "172.26.192.1", "subnet": "172.26.192.0/24", "kind": "private"},
            {"address": "10.0.0.9", "subnet": "10.0.0.0/24", "kind": "private"},
            {"address": "192.168.0.111", "subnet": "192.168.0.0/24", "kind": "private"},
        ]}
        node = types.SimpleNamespace(
            registry=types.SimpleNamespace(snapshot=lambda: []),
            config=types.SimpleNamespace(manual_peers=[]))
        self.assertEqual(_best_local_address(node, report), "192.168.0.111")
        self.assertEqual(_best_local_address(node, {"interfaces": []}), "127.0.0.1")

    def test_the_peers_payload_does_not_report_a_virtual_adapter(self) -> None:
        """面板「本机」那一栏读的就是 /api/peers，不能显示 172.26.x 的虚拟网卡。"""
        from unittest import mock

        from audiomixing import webui as webui_mod

        report = {"interfaces": [
            {"address": "172.26.192.1", "subnet": "172.26.192.0/24", "kind": "private"},
            {"address": "192.168.0.111", "subnet": "192.168.0.0/24", "kind": "private"},
        ]}
        with mock.patch.object(webui_mod.disc, "lan_report", return_value=report):
            self_host = self.api.peers()["self"]["host"]
        self.assertEqual(self_host, "192.168.0.111")


    def test_the_diagnosis_separates_device_stutter_from_network_loss(self) -> None:
        """★ 2026-10-26：用户说"音频一卡一卡"，旧报告只写包/字节，根本分不清
        是网络丢了包还是声卡没喂上。现在必须同时给出两侧的证据。

        这份数据复刻现场：收包正常、丢 6 个；播放端声卡放空 1 次、喂块最长间隔
        38ms（声卡缓冲 20ms）—— 报告要能直接读出"声卡这侧断过"。
        """
        from unittest import mock

        from audiomixing import bluetooth as bt

        st = {
            "node": {"id": "self-node", "name": "本机", "web_port": 17800,
                     "audio_port": 47831, "discovery_port": 47830, "uptime_s": 66},
            "peers": [], "discovery": {}, "senders": [], "inputs": [],
            "local": {"enabled": False}, "sources": [],
            "sinks": [{
                "route_id": "c1bff8a5", "device_selector": "耳机", "gain": 1.0,
                "mute": False, "frames_written": 1096320, "underruns": 0,
                "dropped_frames": 0, "running": True, "error": "", "peak": 0.7112,
                "blocks": 1000, "late_blocks": 2, "max_block_gap_ms": 38.0,
                "device_buffer_ms": 20.0,
                "device": {"backend": "wasapi", "name": "耳机",
                           "endpoint_format": {"sample_rate": 48000, "channels": 2},
                           "capacity_ms": 20.0, "buffer_ms": 11.0, "backlog_frames": 0,
                           "resampled": False, "starvations": 1, "underruns": 40,
                           "dropped_frames": 0},
            }],
        }
        streams = {"receiver": {"streams": [{
            "node_name": "手机A", "codec": "PCM_F32", "packets": 3819,
            "bytes": 7332480, "lost": 6, "late": 0, "overflow": 0,
            "trimmed": 0, "held_gaps": 0, "underruns": 0, "resyncs": 0,
            "depth_ms": 50.0, "target_ms": 50.0, "peak": 0.7112,
            "played": 1096320, "written": 1100000,
        }]}}
        with mock.patch.object(self.api, "status", return_value=st), \
                mock.patch.object(self.api, "streams", return_value=streams), \
                mock.patch.object(self.api, "guide", return_value={"steps": []}), \
                mock.patch.object(self.api, "netcheck", return_value={"checks": []}), \
                mock.patch.object(self.api, "build_info", return_value={"text": "Audio Mixing v2.4"}), \
                mock.patch("audiomixing.webui._cpu_vendor", return_value="AuthenticAMD"), \
                mock.patch.object(bt, "radio_name", return_value="Test Bluetooth(R) Adapter"), \
                mock.patch.object(bt, "cached_devices", return_value=[]), \
                mock.patch.object(bt, "endpoint_report", return_value=[]):
            text = self.api.diagnose()["text"]
        self.assertIn("丢包=6（0.16%）", text)
        self.assertIn("下溢=0", text)
        self.assertIn("设备放空 1 次", text)
        self.assertIn("最长间隔 38.0ms / 声卡缓冲 20.0ms", text)
        self.assertIn("超过缓冲 2 次", text)
        # ★ 2026-10-26 用户图1：AMD 机器也要有适配说明，不能只写「Intel 适配」。
        self.assertIn("CPU AMD（AuthenticAMD）", text)
        self.assertIn("这是 AMD 平台", text)
        # ★ 2026-11-04（第 11 条）：诊断里的兜底提示改成「频道 → 音源 + 本机广播监听」，
        #   不再提已经删掉的「本机播放」按钮。
        self.assertIn("本机广播监听", text)
        # 老问题的自愈证据要出现在报告里。
        self.assertIn("自动重开：0 次", text)
        self.assertIn("蓝牙适配器 Test Bluetooth(R) Adapter", text,
                      "诊断里的适配器型号不能因为函数内局部 import 被吞成「未知」")

    def test_the_diagnostic_bundle_is_one_downloadable_zip(self) -> None:
        """★ 2026-10-26 用户：「下次直接生成诊断包吧，老是复制好麻烦」。

        一次下载就要拿到报告、状态、配置、设备/蓝牙端点和启动日志，
        不能再让用户在一屏文字里全选复制。
        """
        import io
        import zipfile
        from unittest import mock

        from audiomixing import bluetooth as bt

        with mock.patch.object(self.api, "diagnose", return_value={"text": "诊断正文"}), \
                mock.patch.object(self.api, "build_info",
                                  return_value={"text": "Audio Mixing v9.9",
                                                "built_at": "2026-10-26 23:00"}), \
                mock.patch.object(self.api, "status", return_value={"node": {"name": "本机"}}), \
                mock.patch.object(bt, "radio_name", return_value="Test Bluetooth(R) Adapter"), \
                mock.patch.object(bt, "cached_devices", return_value=[]), \
                mock.patch.object(bt, "endpoint_report", return_value=[]):
            data, name = self.api.diagnose_bundle()
        self.assertIn("诊断包", name)
        self.assertTrue(name.endswith(".zip"), name)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            for wanted in ("诊断报告.txt", "status.json", "config.json",
                           "devices.json", "bluetooth.json", "怎么发.txt"):
                self.assertIn(wanted, names, "诊断包缺少 %s" % wanted)
            self.assertIn("诊断正文", zf.read("诊断报告.txt").decode("utf-8"))

    def test_the_guide_flags_a_network_device_as_the_source(self) -> None:
        """第 2 步：音源是网络上的另一台设备 —— 直接说清"一个字节都不会发"。"""
        self._add_peer("M332BF")
        self.node.config.channel_sources = ["M332BF"]
        self._set_devices(self._sink_device(self.SPEAKER, default=True),
                          self._source_device(self.SPEAKER))
        self._fake_capture(self.SPEAKER, blocks=900, age=0.2)
        guide = self.api.guide()
        step2 = guide["steps"][1]
        self.assertEqual(step2["state"], "bad")
        self.assertIn("一个字节都不会发", step2["text"])
        self.assertTrue(any(a["payload"].get("action") == "fix_broadcast"
                            for a in step2["actions"]), "必须给一键修")

    def test_the_guide_lists_only_real_output_devices_as_candidates(self) -> None:
        """候选里不能出现写文件/空输出这类测试后端 —— 换过去一样没声音。"""
        self._set_devices(
            self._sink_device(self.SPEAKER, default=True),
            audio_base.AudioDevice("f1", "WAV 文件（输出）", audio_base.KIND_SINK, "file", "file"),
            audio_base.AudioDevice("n1", "空输出（仅统计）", audio_base.KIND_SINK, "null", "null"),
        )
        names = [c["device"] for c in self.node.capture_candidates()]
        self.assertEqual(names, [self.SPEAKER])

    # -- 一键修：换设备 / 修广播 -------------------------------------------
    def test_the_one_click_fix_moves_to_a_device_with_data(self) -> None:
        """【一键修广播】：清掉用不了的音源，换到一块真有数据的设备，并打开广播。"""
        self._set_devices(self._sink_device(self.UU, default=True), self._source_device(self.UU),
                          self._sink_device(self.SPEAKER))
        self.node.config.channel_sources = ["M332BF", self.UU]   # 一个是网络设备名，一个是空转设备
        self.node.config.source_device = self.UU
        self.node.config.broadcast = False
        self._fake_capture(self.UU)
        self._mark_dead_for(self.UU, 40.0)
        # 让"试采过并且有数据"这件事有据可依（真机上由引擎自己试采）
        self.node._capture_health[self.node._device_name_key(self.SPEAKER)] = {
            "alive": True, "blocks": 3, "peak": 0.05, "error": "", "checked_s": time.monotonic(),
            "note": "试采到 3 块音频（电平 0.050）"}
        result = self.api.guide_fix({"action": "fix_broadcast"})
        self.assertTrue(result["ok"])
        self.assertEqual(self.node.config.channel_sources, [self.SPEAKER])
        self.assertEqual(self.node.config.source_device, self.SPEAKER)
        self.assertTrue(self.node.config.broadcast, "一键修必须把广播打开")
        self.assertIn("M332BF", result["dropped"])
        self.assertIn(self.SPEAKER, result["note"])

    # -- 采集源空转自动回退 ------------------------------------------------
    def test_a_stalled_capture_is_switched_automatically_and_persisted(self) -> None:
        """空转 10 秒以上 + 存在试采有数据的设备 → 自动切过去，并写进配置。"""
        from audiomixing.config import Config as _Config

        self._set_devices(self._sink_device(self.UU, default=True), self._source_device(self.UU),
                          self._sink_device(self.SPEAKER))
        self.node.config.channel_sources = [self.UU]
        self.node.config.source_device = self.UU
        self.node.config.save()
        self._fake_capture(self.UU)
        self._mark_dead_for(self.UU, 20.0)
        tried = self._stub_probe_alive(True)

        self.node._recover_stalled_capture()        # 起试采（后台线程）
        deadline = time.time() + 5.0
        while self.node._probe_result is None and time.time() < deadline:
            time.sleep(0.05)
        self.node._capture_probe_tick()             # 收试采结果
        self.node._recover_stalled_capture()        # 应用切换

        self.assertEqual(self.node.config.channel_sources, [self.SPEAKER])
        self.assertEqual(self.node.config.source_device, self.SPEAKER)
        self.assertIn(self.SPEAKER, tried, "必须先真的试采过那块设备")
        switch = self.node._last_capture_switch or {}
        self.assertEqual(switch.get("from"), self.UU)
        self.assertEqual(switch.get("to"), self.SPEAKER)
        self.assertTrue(switch.get("auto"))
        self.assertIn("没有数据", switch.get("why") or "")
        # 持久化：下次启动不再走那块坏设备
        saved = _Config.load()
        self.assertEqual(saved.channel_sources, [self.SPEAKER])
        self.assertEqual(saved.source_device, self.SPEAKER)

    def test_no_alternative_device_means_no_switch(self) -> None:
        """没有别的输出设备（或试采也没有数据）时只告警，绝不能瞎切。"""
        self._set_devices(self._sink_device(self.UU, default=True), self._source_device(self.UU))
        self.node.config.channel_sources = [self.UU]
        self.node.config.source_device = self.UU
        self._fake_capture(self.UU)
        self._mark_dead_for(self.UU, 30.0)
        self.node._recover_stalled_capture()
        self.assertIsNone(self.node._last_capture_switch, "没有替代设备就不能切")
        self.assertEqual(self.node.config.channel_sources, [self.UU])

    def test_the_dead_timer_survives_capture_rebuilds(self) -> None:
        """坏设备每 6 秒被判一次"卡住"并重建 —— 判定必须跨重建累计，否则永远等不到 10 秒。"""
        stat = {"name": self.UU + " [loopback]", "spec": {"device": self.UU},
                "blocks_read": 0, "last_data_age_s": None, "alive_for_s": 0.4, "error": ""}
        state, _reason, definite = self.node._capture_data_state(stat)
        self.assertEqual(state, "no_data")
        self.assertFalse(definite, "刚打开 0.4 秒不能算「确定采不到」")
        self._mark_dead_for(self.UU, 12.0)
        state, reason, definite = self.node._capture_data_state(stat)
        self.assertTrue(definite, "连续 12 秒没数据才算「确定采不到」")
        self.assertIn("12 秒", reason)
        # 真的出数据了就立刻清掉，不能一直背着「坏设备」的标签
        self.node.hub.stats = lambda: [{          # type: ignore[method-assign]
            "name": self.UU + " [loopback]", "spec": {"device": self.UU},
            "blocks_read": 500, "last_data_age_s": 0.1, "alive_for_s": 9.0, "error": ""}]
        self.node._track_dead_captures()
        self.assertIsNone(self.node._dead_age_for(self.UU))

    def test_the_auto_switch_is_announced_with_from_and_to(self) -> None:
        """自动切换不能静默：面板要拿到"从哪换到哪、为什么"。"""
        self._set_devices(self._sink_device(self.UU, default=True), self._source_device(self.UU),
                          self._sink_device(self.SPEAKER))
        self.node.config.channel_sources = [self.UU]
        self.node.config.source_device = self.UU
        self._fake_capture(self.UU)
        self._mark_dead_for(self.UU, 11.0)
        self.node._stub_probe = None
        result = self.node.switch_capture(self.SPEAKER, why="测试里手动换的")
        self.assertTrue(result["ok"])
        state = self.node.channel_state()
        switch = state.get("switch") or {}
        self.assertEqual(switch.get("from"), self.UU)
        self.assertEqual(switch.get("to"), self.SPEAKER)
        self.assertFalse(switch.get("auto"))
        # capture_state() 是向导读的那份，也要带同样的记录
        self.assertEqual((self.node.capture_state().get("switch") or {}).get("to"), self.SPEAKER)

    # -- 版本可见性 --------------------------------------------------------
    def test_build_info_finds_a_newer_exe_next_to_the_desktop(self) -> None:
        """桌面上有更新版本时要提醒（用户就是拿旧 exe 测了一整天）。"""
        from unittest import mock

        from audiomixing import __version__
        from audiomixing.webui import AudioMixingApi

        with tempfile.TemporaryDirectory() as tmp:
            desk = pathlib.Path(tmp) / "Desktop"
            desk.mkdir()
            (desk / "Audio Mixing v9.9.exe").write_bytes(b"fake")
            (desk / "Audio Mixing v0.1.exe").write_bytes(b"fake")
            (desk / "别的东西.exe").write_bytes(b"fake")
            with mock.patch.dict(os.environ, {"USERPROFILE": tmp}):
                info = self.api.build_info()
        # 版本号每轮都涨，测试跟着 __version__ 走，别把某一版写死
        self.assertEqual(info["version"], __version__)
        self.assertIn("乐桥AUDIO MIXING v%s" % __version__, info["text"])
        self.assertTrue(info["build_time"], "必须给出构建时间")
        self.assertTrue(AudioMixingApi._version_tuple("9.9") > AudioMixingApi._version_tuple(__version__))
        self.assertIsNotNone(info["newer"], "应该发现 v9.9")
        self.assertEqual(info["newer"]["name"], "Audio Mixing v9.9.exe")

    def test_build_info_ignores_older_versions(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            desk = pathlib.Path(tmp) / "Desktop"
            desk.mkdir()
            (desk / "Audio Mixing v1.0.exe").write_bytes(b"fake")
            with mock.patch.dict(os.environ, {"USERPROFILE": tmp}):
                info = self.api.build_info()
        self.assertIsNone(info["newer"], "旧版本不该被当成「更新的版本」")

    # -- 打包形态（Nuitka onefile）下的版本可见性 ---------------------------
    # 2026-10-14 用户实测 exe 时发现两处：面板写「构建于 未知」、诊断报告写「源码运行」
    # 而同一份报告上方却写着「版本 exe」。两条的根因都是没按 Nuitka 的实际形态判。
    def _fake_nuitka(self, tmp: str, exe: pathlib.Path, ghost_dir: str = "") -> types.SimpleNamespace:
        """造一个 __compiled__，模拟 Nuitka onefile 编译后的模块。

        original_argv0 才是用户双击的那个 exe（实测 sys.executable 指向解包出来的
        临时 python.exe，所以这里也故意给一个不存在的路径当 ghost）。
        """
        return types.SimpleNamespace(
            original_argv0=str(exe),
            containing_dir=(ghost_dir or str(pathlib.Path(tmp) / "onefile_tmp")),
            onefile=True, standalone=True)

    def test_frozen_detection_covers_nuitka(self) -> None:
        """Nuitka 不设 sys.frozen，但跑的就是 exe —— 判据必须覆盖 __compiled__。"""
        from audiomixing import webui

        self.assertFalse(webui.AudioMixingApi._is_frozen(), "源码运行时不该被判成 exe")
        webui.__compiled__ = types.SimpleNamespace()      # 模拟 Nuitka 编译后的模块
        try:
            self.assertTrue(webui.AudioMixingApi._is_frozen())
        finally:
            del webui.__compiled__

    def test_build_info_reads_the_real_exe_under_nuitka_onefile(self) -> None:
        """缺陷 1 回归：onefile 下 sys.executable 指向临时 python.exe，
        构建时间不能因此变成「未知」—— 要去 __compiled__.original_argv0 找那个真 exe。
        """
        from unittest import mock

        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v9.9.exe"
            exe.write_bytes(b"fake")
            os.utime(exe, (1_600_000_000, 1_600_000_000))
            expected = time.strftime("%Y-%m-%d %H:%M", time.localtime(1_600_000_000))
            ghost = pathlib.Path(tmp) / "onefile_19100_393045" / "python.exe"  # 故意不存在
            webui.__compiled__ = self._fake_nuitka(tmp, exe)
            try:
                # 必须把"打包时写死的时间"清掉，这条测的才是"退回到 exe 文件时间"那一步。
                # 不清的话，只要有人**正在跑打包**（audiomixing/_buildmeta.py 正躺在源码树里），
                # 这条就会读到那次构建的时间而误报失败 —— 测试不该依赖构建产物在不在。
                with mock.patch.dict(os.environ, {"USERPROFILE": tmp}), \
                        mock.patch.object(sys, "executable", str(ghost)), \
                        mock.patch("audiomixing.__build_time__", "", create=True):
                    info = self.api.build_info()
            finally:
                del webui.__compiled__
        self.assertEqual(info["channel"], "exe")
        self.assertEqual(info["build_time"], expected, "应取到真 exe 的时间，而不是空")
        self.assertNotIn("未知", info["text"])

    def test_diagnose_says_exe_not_source_when_frozen(self) -> None:
        """缺陷 2 回归：跑 exe 时报告里绝不能写「源码运行」（与上方「版本 exe」矛盾）。"""
        from unittest import mock

        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v9.9.exe"
            exe.write_bytes(b"fake")
            ghost = pathlib.Path(tmp) / "onefile_tmp" / "python.exe"       # 故意不存在
            webui.__compiled__ = self._fake_nuitka(tmp, exe)
            try:
                with mock.patch.object(sys, "executable", str(ghost)):
                    report = self.api.diagnose()
            finally:
                del webui.__compiled__
        text = report["text"]
        self.assertIn("程序", text)
        self.assertNotIn("源码运行", text, "跑 exe 时报告不许说源码运行")
        self.assertIn(str(exe), text)
        # ★ 2026-10-26：用户看到任务管理器里两个 Audio Mixing，怀疑重复启动。
        #   onefile 的引导器 + 子进程本来就有两个，报告必须自己说清楚。
        self.assertIn("打包形态", text)
        self.assertIn("两个进程", text, "单文件版必须解释任务管理器里那两个进程是什么")

    def test_embedded_build_time_wins_over_file_mtime(self) -> None:
        """打包时写死的时间优先：exe 复制到桌面后文件时间变了，构建时间不该跟着变。"""
        from unittest import mock

        import audiomixing as pkg
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v9.9.exe"
            exe.write_bytes(b"fake")
            os.utime(exe, (1_600_000_000, 1_600_000_000))
            webui.__compiled__ = self._fake_nuitka(tmp, exe)
            try:
                with mock.patch.dict(os.environ, {"USERPROFILE": tmp}), \
                        mock.patch.object(sys, "executable", str(exe)), \
                        mock.patch.object(pkg, "__build_time__", "2026-10-14 22:00", create=True):
                    info = self.api.build_info()
            finally:
                del webui.__compiled__
        self.assertEqual(info["build_time"], "2026-10-14 22:00")

    # -- 手机端安装包：面板的「扫码装 App」页必须能自己找到它 -------------------
    # 2026-10-15 用户现场：手机扫二维码装 App，页面报「这台电脑上还没有手机端安装包」。
    # 真因有两层：① apk_path() 里 `Path(base)` 的 base 在非 PyInstaller 时是 None，
    # 于是直接抛 TypeError、/api/app 跟着 500，页面只剩兜底文案；② 候选名单里没有
    # 交付链用的新文件名（桌面那颗叫 AudioMixing-手机版.apk）。
    def test_apk_lookup_never_raises_outside_pyinstaller(self) -> None:
        from unittest import mock

        from audiomixing import webui

        self.assertFalse(getattr(sys, "_MEIPASS", None), "测试环境不该有 _MEIPASS")
        with mock.patch.object(webui, "_apk_dirs", return_value=[]):
            self.assertIsNone(webui.apk_path(), "找不到只能是 None，不许抛异常")
        found = webui.apk_path()
        if found is not None:
            self.assertTrue(found.is_file())

    def test_apk_lookup_prefers_the_package_next_to_the_exe(self) -> None:
        """onefile 下 sys.executable 是临时 python.exe，要按真 exe 的目录找安装包。"""
        from unittest import mock

        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v9.9.exe"
            exe.write_bytes(b"fake")
            apk_name = "AudioMixing-手机版-v%s.apk" % webui.__phone_version__
            (pathlib.Path(tmp) / apk_name).write_bytes(b"fake-apk")
            webui.__compiled__ = self._fake_nuitka(tmp, exe)
            try:
                ghost = str(pathlib.Path(tmp) / "onefile_tmp" / "python.exe")
                with mock.patch.object(sys, "executable", ghost), \
                        mock.patch.dict(os.environ, {"AUDIOMIXING_APK": ""}):
                    found = webui.apk_path()
            finally:
                del webui.__compiled__
        self.assertIsNotNone(found, "exe 旁边那颗 apk 必须被找到")
        self.assertEqual(found.name, apk_name,
                         "★ 第 6 条：交付名必须带版本号")

    def test_the_apk_download_header_stays_ascii_safe(self) -> None:
        """中文文件名的附件头必须仍然合法 —— 否则用户点「下载」就失败。

        交付链上这颗包叫「AudioMixing-手机版.apk」。HTTP 头只许 ASCII，原样写进去
        .NET 会报"协议冲突（CR 后面必须是 LF）"（2026-10-15 实测）。
        """
        from urllib.parse import unquote

        from audiomixing.webui import content_disposition

        for name in ("AudioMixing-手机版-v2.14.apk", "AudioMixing-手机版.apk", "AudioMixing-mic.apk", ""):
            header = content_disposition(name)
            header.encode("ascii")                      # 编码不过就是非法头
            self.assertIn("filename*=UTF-8''", header)
            if name:
                self.assertIn(unquote(header.split("UTF-8''")[-1]), name)
        # ASCII 兜底名也要像个正常文件名（不留下孤零零或连续的短横）
        header = content_disposition("AudioMixing-手机版-v2.14.apk")
        self.assertIn('filename="AudioMixing-v214.apk"', header)
        self.assertNotIn('filename="AudioMixing--', header)
        self.assertIn('filename="AudioMixing.apk"',
                      content_disposition("AudioMixing-手机版.apk"))

    def test_version_parsing(self) -> None:
        from audiomixing.webui import AudioMixingApi

        self.assertEqual(AudioMixingApi._version_tuple("Audio Mixing v1.9.exe"), (1, 9))
        self.assertEqual(AudioMixingApi._version_tuple("v1.10.2"), (1, 10, 2))
        self.assertEqual(AudioMixingApi._version_tuple("没有数字"), ())


        # ★ 2026-10-16（图4）：原来这里还断言过「我们这一层的音量：只改这台手机传进来的增益」
        #   —— 那句是「Wi-Fi 送声音的手机」那一列卡片上滑杆的 title，那一段已随图4 整块删掉。
        #   同样的语义现在由设备卡片上「我听它的」滑杆承担（它以名字找到这台手机的采集增益）。


class TestAudioPacketSamplesField(unittest.TestCase):
    """★ 根因回归 ★ `samples` 必须是【本包帧数】，不是累计帧偏移。

    2026-10-14 用户真机诊断报告：手机端把电脑发出的**每一个**音频包都判成坏包
    （"帧长不是 480：10266"），于是手机永远听不到电脑的声音。真凶在电脑端：

        samples=frame_offset & 0xFFFFFFFF   # 480 × seq，一直在涨

    Python 接收端不读这个字段（它按解码后的负载长度算帧数），所以电脑↔电脑一直没症状；
    手机端拿它做准入判据（`samples > 每包帧数` 即判坏包）才暴露出来。
    这组测试钉死语义：每包都写"这一包有多少帧"，与它是第几包无关。
    """

    class _SilentSource:
        """什么都不产出的音源，让发送线程安静地待着，测试自己直接调 _send_chunk。"""

        name = "silent"
        sample_rate = SAMPLE_RATE
        channels = CHANNELS

        def start(self) -> None:
            pass

        def read(self):
            time.sleep(0.01)
            return []

        def stop(self) -> None:
            pass

    def test_the_header_layout_is_untouched(self) -> None:
        """28 字节布局与版本号是跨语言对拍过的，谁都不许改。"""
        self.assertEqual(proto.HEADER_SIZE, 28)
        self.assertEqual(proto.VERSION, 1)
        self.assertEqual(proto.MAGIC, b"WL")
        self.assertEqual([n for n, _f in proto.HEADER_FIELDS],
                         ["magic", "version", "ptype", "flags", "codec", "seq", "ssrc",
                          "samples", "ts_ns", "gain_q14", "payload_len"])

    def test_every_packet_carries_its_own_frame_count(self) -> None:
        """连发多包：每包 samples 都必须等于本包帧数（不能随包号变大）。"""
        import socket

        port = free_udp_port()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.settimeout(3.0)
        session = SenderSession(ToneSource(440.0, 200, pace=0.0), "127.0.0.1", port,
                                codec=proto.CODEC_PCM_S16)
        session.start()
        seen: list[tuple[int, int]] = []          # (samples, 按负载算出来的帧数)
        try:
            end = time.time() + 1.5
            while time.time() < end and len(seen) < 12:
                try:
                    data, _addr = sock.recvfrom(4096)
                except socket.timeout:
                    break
                pkt = proto.decode(data)
                if pkt is None or pkt.type != proto.T_AUDIO:
                    continue
                seen.append((pkt.samples, len(pkt.payload) // 2 // CHANNELS))
        finally:
            session.stop()
            sock.close()
        self.assertGreaterEqual(len(seen), 5, "至少要收到几包才看得出语义：%s" % seen)
        for samples, frames in seen:
            self.assertEqual(
                samples, frames,
                "samples 必须是本包帧数；实际 %d，负载里是 %d 帧 —— 这就是那个根因" % (samples, frames))
        self.assertLess(max(s for s, _f in seen), 480 * 20,
                        "samples 不该随包号一路涨（一路涨就是累计偏移的写法）")

    def test_a_short_tail_packet_reports_its_own_frames(self) -> None:
        """收尾的短包也要按自己的帧数填，不能一律填 480。"""
        import socket

        port = free_udp_port()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.settimeout(3.0)
        session = SenderSession(self._SilentSource(), "127.0.0.1", port, codec=proto.CODEC_PCM_S16)
        session.start()
        try:
            time.sleep(0.05)
            session._send_chunk(array("f", [0.0] * (300 * CHANNELS)))
            data, _addr = sock.recvfrom(4096)
        finally:
            session.stop()
            sock.close()
        pkt = proto.decode(data)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt.type, proto.T_AUDIO)
        self.assertEqual(pkt.samples, 300, "短包要填它自己的帧数")

    def test_the_python_receiver_never_reads_samples(self) -> None:
        """写清楚"为什么一直没暴露"：接收端不读这个字段，所以填错了它也不报错。

        这条同时也是护栏：哪天接收端开始依赖 samples，就必须先跟手机端重新对拍语义。
        用 AST 找真正的属性访问（`pkt.samples`），注释和文档字符串里提到它不算。
        """
        import ast
        import inspect

        from audiomixing.net import rtpaudio as _rtpaudio

        tree = ast.parse(inspect.getsource(_rtpaudio))
        reads = []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and node.attr == "samples"
                    and isinstance(node.value, ast.Name)
                    and node.value.id in ("pkt", "packet", "parsed")):
                reads.append(getattr(node, "lineno", 0))
        self.assertEqual(reads, [],
                         "接收端一旦开始依赖 samples，就得重新跨语言对拍这个字段的语义（第 %s 行）" % reads)


class TestPeerLivenessAndAutoListen(unittest.TestCase):
    """④ 对端没了就停发（安全）+ ① 自动收听 / 共享增益。

    用户真机现场：「手机蓝牙向电脑传输音频，电脑关闭应用，手机声音还在向电脑发送」。
    根因是发送端的目标表只在用户点选时写一次，对方关机后没人移除它 ——
    而且 `PeerEndpoints.online` 对【手动添加】的对端恒为 True，连 15 秒的超时都不生效。
    """

    def setUp(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        self.node = AudioMixingNode(cfg, audio_port=free_udp_port(), discovery_port=free_udp_port(),
                                 simulate=True)
        self.node.devices = []
        # ★ 2026-10-18 用户第 6 条：自动收听现在是**每台设备一个「智连」**、默认全关。
        #   这个类测的是"请求来了要不要自动开"，所以这里统一给这些对端开上智连；
        #   "默认全关"本身由 test_a_device_without_smart_link_is_never_auto_added 单独钉住。
        self.node.config.smart_link = ["peer-1", "phone-abc", "M332BF", "node-phone"]

    def tearDown(self) -> None:
        try:
            self.node.stop()
        except Exception:
            pass

    def _peer(self, node_id: str = "peer-1", name: str = "手机", host: str = "198.51.100.10",
              age: float = 0.0, audio_port: int = 47831) -> None:
        """登记一台对端，并把它"最后一次被听到"设成 age 秒之前。"""
        self.node.registry.update(
            {"wl": 1, "id": node_id, "name": name, "audio_port": audio_port, "web_port": 0}, host)
        peer = self.node.registry.get(node_id)
        peer.last_seen = time.time() - age

    def _route_to_peer(self, peer: str = "peer-1") -> None:
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": [peer]}], persist=False)

    def _stats_from(self, node_id: str, host: str, **extra) -> None:
        body = {"t": "stats", "node": node_id, "name": node_id, "_type": "STATS",
                "_from": "%s:47831" % host, "_at": time.monotonic()}
        body.update(extra)
        self.node.receiver.control_messages.append(body)

    # ---- ④ 对端没了就停发 -------------------------------------------------
    def test_a_peer_that_went_silent_is_not_sent_to(self) -> None:
        self._peer(age=30.0)
        self._route_to_peer()
        self.assertEqual(self.node.desired_senders(), [],
                         "对端 30 秒没有任何消息了，不能再往它发声音")
        blocked = self.node.status()["senders_blocked"]
        self.assertTrue(blocked, "面板要能说明为什么停发")
        self.assertIn("已暂停向", blocked[0]["text"],
                      "★ 第 2 条：措辞要如实 —— 只是「这个 ID 没有消息」，不是断言关机")
        self.assertIn("秒没有任何消息", blocked[0]["text"])
        self.assertNotIn("关机", blocked[0]["text"],
                         "对端可能只是换了 ID/网络；报成关机就是误报")
        self.assertGreaterEqual(blocked[0]["silent_for_s"], 30.0)

    def test_a_manual_peer_also_expires(self) -> None:
        """手动添加的对端以前永远 online（online 对 manual 恒 True）→ 会一直白发。"""
        self.node.registry.add_manual("198.51.100.10", 47831, "手机")
        peer = self.node.registry.resolve("198.51.100.10")
        self.assertTrue(peer.online, "Discovery 层对手动设备就是这么设计的（不改它）")
        peer.last_seen = time.time() - 40.0
        self._route_to_peer(peer.node_id)
        self.assertEqual(self.node.desired_senders(), [], "手动对端同样要按活跃度判死活")

    def test_a_freshly_heard_peer_is_still_sent_to(self) -> None:
        self._peer(age=1.0)
        self._route_to_peer()
        wanted = self.node.desired_senders()
        self.assertEqual(len(wanted), 1, "刚听到的对端当然要继续发")
        self.assertEqual(self.node.status()["senders_blocked"], [])

    def test_the_grace_period_is_between_ten_and_fifteen_seconds(self) -> None:
        from audiomixing.engine import PEER_SILENCE_GRACE_S

        self.assertGreaterEqual(PEER_SILENCE_GRACE_S, 10.0, "太短会把 Wi-Fi 抖动判成离线")
        self.assertLessEqual(PEER_SILENCE_GRACE_S, 15.0, "太长会让用户觉得「关了还在发」")
        self._route_to_peer()
        self._peer(age=PEER_SILENCE_GRACE_S - 1.0)
        self.assertEqual(len(self.node.desired_senders()), 1)
        self._peer(age=PEER_SILENCE_GRACE_S + 1.0)
        self.assertEqual(self.node.desired_senders(), [])

    def test_recent_stats_keep_a_peer_alive_without_beacons(self) -> None:
        """信标停了但手机还在每 2 秒发统计包 → 它活着，不能停发。"""
        self._peer(age=60.0)
        self._route_to_peer()
        self._stats_from("peer-1", "198.51.100.10")
        self.node._track_peer_liveness()
        self.assertEqual(len(self.node.desired_senders()), 1)

    def test_an_old_stats_message_stops_counting(self) -> None:
        """旧消息不能反复当成新证据，否则死掉的对端永远不会被判死。"""
        self._peer(age=60.0)
        self._route_to_peer()
        self._stats_from("peer-1", "198.51.100.10")
        self.node.receiver.control_messages[-1]["_at"] = time.monotonic() - 60.0
        self.node._track_peer_liveness()
        self.assertEqual(self.node.desired_senders(), [],
                         "60 秒前的统计包不能再算「它还活着」")

    def test_audio_arriving_from_the_peer_keeps_it_alive(self) -> None:
        self._peer(age=60.0)
        self._route_to_peer()
        self.node.receiver.stats = lambda: {"streams": [{"node_id": "peer-1"}]}   # type: ignore[method-assign]
        self.node._track_peer_liveness()
        self.assertEqual(len(self.node.desired_senders()), 1)

    # ---- ① 自动收听 -------------------------------------------------------
    def test_a_listen_request_creates_a_route_marked_auto(self) -> None:
        self.node.config.save()
        self._stats_from("peer-1", "198.51.100.10",
                         want_listen=True)
        self.node._handle_peer_requests()
        auto = [r for r in self.node.routes if r.get("auto")]
        self.assertEqual(len(auto), 1, "对方请求收听 → 自动建一条路由")
        self.assertEqual(auto[0]["from"], ["peer-1"])
        self.assertEqual(auto[0]["to"], [self.node.config.node_id])
        self.assertIn("对方请求收听", auto[0]["label"])
        state = self.node.auto_listen_state()
        self.assertEqual(state["items"][0]["node_id"], "peer-1")
        self.assertTrue(state["items"][0]["active"])

    def test_a_listen_request_without_a_node_id_still_opens(self) -> None:
        """真机的 T_STATS 负载里【没有 node 字段】—— 手机端实测只报 name/target。

        电脑端原来拿不到 id 就在 _grant_listen_request 里直接早退，于是出现
        「手机按了发送、电脑不接收」：日志里反复的 "stream … has no local sink yet"。
        现在按来源 IP 从发现表反查 id，所以这条必须仍然开出自动路由。
        """
        self._peer(node_id="phone-abc", name="M332BF", host="198.51.100.10")
        self.node.config.save()
        self.node.receiver.control_messages.append({
            "t": "stats", "name": "M332BF", "_type": "STATS",
            "_from": "198.51.100.10:47831", "_at": time.monotonic(),
            "want_listen": True, "sending": True,          # ← 故意不带 node 字段
        })
        self.node._handle_peer_requests()
        auto = [r for r in self.node.routes if r.get("auto")]
        self.assertEqual(len(auto), 1, "没有 node 字段时也要靠 IP 反查出来、自动开门")
        self.assertEqual(auto[0]["from"], ["phone-abc"])
        self.assertEqual(auto[0]["to"], [self.node.config.node_id])

    def test_an_unknown_host_is_never_claimed(self) -> None:
        """发现表里查不到这台设备时不许瞎认领（宁可不开门，也不要认错人）。"""
        self.node.receiver.control_messages.append({
            "t": "stats", "name": "谁", "_type": "STATS",
            "_from": "10.9.9.9:47831", "_at": time.monotonic(), "want_listen": True,
        })
        self.node._handle_peer_requests()
        self.assertEqual([r for r in self.node.routes if r.get("auto")], [])

    def test_the_shared_gain_also_lands_without_a_node_id(self) -> None:
        """同根因：手机改过的音量（`gain_rx` = 它→我 那条链路）原来也认不到 id、落不下来，
        于是电脑「我送它的」停在旧值、手机「我听它的」是新值 ——
        用户截图里就是 1.45 对 0.68。
        """
        self._peer(node_id="phone-abc", name="M332BF", host="198.51.100.10")
        self.node.set_routes([{"id": "r1", "from": [self.node.config.node_id],
                               "to": ["phone-abc"], "gain": 1.45}], persist=False)
        ahead = int(time.time() * 1000) + 10_000        # 明显比本机的记录新
        self.node.receiver.control_messages.append({
            "t": "stats", "name": "M332BF", "_type": "STATS",
            "_from": "198.51.100.10:47831", "_at": time.monotonic(),
            "gain_rx": 0.68, "gain_rx_ts": ahead,       # ← 故意不带 node 字段
        })
        self.node._handle_peer_requests()
        rule = [r for r in self.node.routes if r["id"] == "r1"][0]
        self.assertAlmostEqual(float(rule["gain"]), 0.68, places=3,
                               msg="认不到 id 就采纳不了对端的音量 —— 两端音量条会对不上")

    def test_a_listen_request_does_not_duplicate_an_existing_route(self) -> None:
        self.node.set_routes([{"id": "mine", "from": ["peer-1"], "to": ["self"]}], persist=False)
        self._stats_from("peer-1", "198.51.100.10", want_listen=True)
        self.node._handle_peer_requests()
        self.assertEqual([r["id"] for r in self.node.routes], ["mine"], "已经有路由就别再加一条")

    def test_revoking_removes_only_the_auto_route(self) -> None:
        self.node.set_routes([{"id": "mine", "from": ["peer-1"], "to": ["self"]}], persist=False)
        self._stats_from("peer-1", "198.51.100.10", want_listen=True)
        self.node._handle_peer_requests()
        self.assertEqual([r["id"] for r in self.node.routes], ["mine"],
                         "已经有一条 它→本机 的路由了，不该再加一条")
        # 对方关掉送声音：只撤"自动"那种，用户自己建的路由必须原样留着
        self.node.receiver.control_messages.clear()
        self._stats_from("peer-1", "198.51.100.10", want_listen=False)
        self.node._handle_peer_requests()
        self.assertEqual([r["id"] for r in self.node.routes], ["mine"],
                         "撤销只能撤自动建的那条，用户自己建的不能动")

    def test_revoking_removes_the_auto_route_but_keeps_the_users(self) -> None:
        """自动建了一条之后，用户自己又建了一条 → 撤销只删自动那条。

        注意：协议里 want_listen 是幂等的（没有"取消"消息），撤销是【用户】的动作
        （面板上的「撤销」/关掉那台的收听），走的也是这个入口。
        ★ v2.27（Bug-3.1）：同语义的自动路由与手工路由会收敛成一条（手工优先）——
        两条都留着正是"取消收听要点两次"的根因，所以这里断言只剩手工那条。
        """
        self.node.config.save()
        self._stats_from("peer-1", "198.51.100.10", want_listen=True)
        self.node._handle_peer_requests()
        self.node.set_routes(list(self.node.routes)
                             + [{"id": "mine", "from": ["peer-1"], "to": ["self"]}],
                             persist=False)
        self.assertEqual([r["id"] for r in self.node.routes], ["mine"],
                         "同端点的自动路由与手工路由必须收敛成一条（手工优先）")
        self.node._revoke_auto_listen("peer-1")      # 用户点「撤销」
        self.assertEqual([r["id"] for r in self.node.routes], ["mine"],
                         "撤销只删自动那条，用户自己建的不动")

    # ---- ① 共享增益 -------------------------------------------------------
    def test_a_shared_gain_from_the_peer_updates_our_route(self) -> None:
        """对端的 gain 是"它→我"这条链路（= 我的「我听它的」）。"""
        self.node.set_routes([{"id": "in", "from": ["peer-1"], "to": ["self"], "gain": 1.0}],
                             persist=False)
        self._stats_from("peer-1", "198.51.100.10", gain=0.5, gain_ts=1700000000000)
        self.node._handle_peer_requests()
        rule = [r for r in self.node.routes if r["id"] == "in"][0]
        self.assertAlmostEqual(rule["gain"], 0.5, places=3, msg="两端共享同一个增益")

    def test_a_local_gain_change_wins_over_an_in_flight_value(self) -> None:
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["peer-1"], "gain": 1.2}],
                             persist=False)
        self.node.note_local_gain_change("r1")                 # 用户刚拖过这个滑块
        self._stats_from("peer-1", "198.51.100.10", gain_rx=0.5, gain_rx_ts=1700000000000)
        self.node._handle_peer_requests()
        rule = [r for r in self.node.routes if r["id"] == "r1"][0]
        self.assertAlmostEqual(rule["gain"], 1.2, places=3,
                               msg="本机刚动过，不能被对端在途的旧值抢回去")

    def test_gain_rx_updates_the_other_direction(self) -> None:
        """对端报的 gain_rx 是"我→它"这条链路（我的「我送它的」）。"""
        self.node.set_routes([
            {"id": "out", "from": ["self"], "to": ["peer-1"], "gain": 1.0},
            {"id": "in", "from": ["peer-1"], "to": ["self"], "gain": 1.0},
        ], persist=False)
        self._stats_from("peer-1", "198.51.100.10", gain=0.4, gain_ts=1700000000000,
                         gain_rx=0.9, gain_rx_ts=1700000000000)
        self.node._handle_peer_requests()
        by_id = {r["id"]: r["gain"] for r in self.node.routes}
        self.assertAlmostEqual(by_id["in"], 0.4, places=3, msg="对端 gain → 我的「我听它的」")
        self.assertAlmostEqual(by_id["out"], 0.9, places=3, msg="对端 gain_rx → 我的「我送它的」")

    def test_shared_gain_works_on_an_auto_listen_route_authored_by_the_peer(self) -> None:
        """★ 2026-11-02 用户截图：PC「我听它的」=1.60，手机同一链路「我送它的」=0.40。

        智连自动建的 `从它到本机` 路由，`origin` 记的是**对端**（它请求的）。
        而共享增益/统计收件人原来只扫 `local_routes()`（origin=本机）—— 恰好把
        这条唯一的路由整条跳过：手机报来的 0.40 落不下来，本机的 1.60 也报不回去。
        链路事实必须读整张路由表，不能读"哪些行归我编辑"。
        """
        self._peer(node_id="peer-1", name="手机", host="198.51.100.10")
        self.node.set_routes([{
            "id": "auto-listen-peer1", "from": ["peer-1"],
            "to": [self.node.config.node_id], "gain": 1.6,
            "label": "智连自动收听", "origin": "peer-1", "auto": True,
        }], persist=False)
        # 本机要能读到这条链路的两个方向（含报给手机的 gain_rx）
        gains = self.node._link_gains("peer-1")
        self.assertAlmostEqual(float(gains["gain_rx"]), 1.6, places=3,
                               msg="这条链路是本机在听，必须报 gain_rx")
        self.assertIn("peer-1", self.node._listening_peer_targets(),
                      "只听手机时，统计收件人必须包含它")
        # 手机把它那边的「我送它的」拖到 0.40 → 本机「我听它的」必须落地
        self._stats_from("peer-1", "198.51.100.10", want_listen=True,
                         gain=0.4, gain_ts=1700000000000)
        self.node._handle_peer_requests()
        rule = [r for r in self.node.routes if r["id"] == "auto-listen-peer1"][0]
        self.assertAlmostEqual(float(rule["gain"]), 0.4, places=3,
                               msg="origin=对端 的自动收听路由也必须参与共享增益同步")

    def test_an_equal_value_does_not_bounce_back(self) -> None:
        """值一样时只对齐时间戳，绝不回推（否则两端会互相弹）。"""
        self.node.set_routes([{"id": "in", "from": ["peer-1"], "to": ["self"], "gain": 0.7}],
                             persist=False)
        self._stats_from("peer-1", "198.51.100.10", gain=0.7, gain_ts=1700000000000)
        self.node._handle_peer_requests()
        self.assertEqual(self.node._gain_ts["in"], 1700000000000, "时间戳要对齐，值不动")
        self.assertAlmostEqual([r for r in self.node.routes if r["id"] == "in"][0]["gain"],
                               0.7, places=3)

    def test_a_peer_whose_clock_is_behind_is_adopted_without_waiting_five_seconds(self) -> None:
        """★ 2026-10-16 真机：「拖动音量调大约 5 秒另一个设备同步」+「有时候听送两条音量条都自己刷回 1」。

        根因是同一条**时钟偏差兜底**：本机改过之后，5 秒内对端的值一律不采纳（ts 比不过），
        而 5 秒一到又会把对端那个值（老电脑上可能是"没有那条路由"时的默认 1.0）采纳进来 ——
        延迟和回弹是同一个原因。现在判据里不再有时钟：值不一样、本机 1.2 秒内没动过 → 采纳。
        """
        self.node.set_routes([{"id": "in", "from": ["peer-1"], "to": ["self"], "gain": 1.0}],
                             persist=False)
        # 本机 2 秒前动过（还没到原来那条 5 秒线），而且对端的墙钟明显更慢
        self.node._gain_local_at["in"] = time.monotonic() - 2.0
        self.node._gain_ts["in"] = 9_999_999_999_999
        self._stats_from("peer-1", "198.51.100.10", gain=0.3, gain_ts=1700000000000)
        self.node._handle_peer_requests()
        self.assertAlmostEqual([r for r in self.node.routes if r["id"] == "in"][0]["gain"], 0.3,
                               places=3, msg="对端时钟慢不该让它干等 5 秒")

        # 本机 0.3 秒前刚动过 → 不抢（用户还在拖）
        self.node._gain_local_at["in"] = time.monotonic() - 0.3
        self.node.receiver.control_messages.clear()
        self._stats_from("peer-1", "198.51.100.10", gain=1.7, gain_ts=1700000001000)
        self.node._handle_peer_requests()
        self.assertAlmostEqual([r for r in self.node.routes if r["id"] == "in"][0]["gain"], 0.3,
                               places=3, msg="用户正在拖的时候对端不许抢")

    def test_a_gain_is_not_reported_at_all_when_there_is_no_route(self) -> None:
        """★ 同一个反馈的另一半：「有时候会出现听送两条音量条都自己刷回 1」。

        `_link_gains` 原来不管有没有那条路由都报 `gain=1.0` —— "没有这条路由"和"音量就是 1.0"
        在对面看起来一模一样，对面就把这个凭空来的 1.00 采纳过去，音量条当场跳回 1。
        现在没路由就一个字段都不报（缺字段对面什么都不做）。
        """
        self._peer(node_id="peer-1", name="手机", host="198.51.100.10")
        self.assertEqual(self.node._link_gains("peer-1"), {},
                         "两条路由都没有时，不该报任何增益值")
        self.node.set_routes([{"id": "out", "from": [self.node.config.node_id], "to": ["peer-1"],
                               "gain": 0.75}], persist=False)
        gains = self.node._link_gains("peer-1")
        self.assertEqual(gains.get("gain"), 0.75)
        self.assertNotIn("gain_rx", gains, "没有「它→我」那条路由就别报反方向的值")

    def test_a_huge_timestamp_is_parsed_as_an_integer(self) -> None:
        """13 位毫秒时间戳不许经过浮点（手机端踩过：被截断成 1.7e8）。"""
        from audiomixing.engine import AudioMixingNode

        self.assertEqual(AudioMixingNode._as_ms(1700000000000), 1700000000000)
        self.assertEqual(AudioMixingNode._as_ms("1700000000000"), 1700000000000)
        self.assertEqual(AudioMixingNode._as_ms(1700000000000.0), 1700000000000)
        self.assertEqual(AudioMixingNode._as_ms(1.7e12), 1700000000000)
        self.assertEqual(AudioMixingNode._as_ms(None), 0)

    # ---- ① 每台设备的「智连」（2026-10-18 用户第 6 条） --------------------
    def test_a_device_without_smart_link_is_never_auto_added(self) -> None:
        """★ 默认**一台都不自动**（用户原话「默认关闭」）。

        没开智连的设备送声音过来，引擎什么都不做 —— 也不再有"被拒请求"要通报
        （用户第 6 条：那种警告不要出现在界面上）。
        """
        self.node.config.smart_link = []          # 默认状态
        self.node.config.save()
        self._stats_from("peer-1", "198.51.100.10", want_listen=True)
        self.node._handle_peer_requests()
        self.assertEqual([r for r in self.node.routes if r.get("auto")], [],
                         "没开「智连」的设备不许被自动加进来")
        self.assertEqual(self.node.auto_listen_state()["items"], [])

    def test_a_device_with_smart_link_is_always_auto_added(self) -> None:
        """★ 用户第 1 条那个 bug 的回归：开了「智连」之后**每次都自动**，不会再被卡死。

        旧口径里有一份"关过一次就永不再自动"的黑名单，而它只在"对端不再请求"时才过期 ——
        可电脑一直在请求（want_listen 一直 true），于是手机端那台电脑被**永久**卡在名单里，
        电脑再怎么点「送给它」手机都不再自动打开收音。现在这条路径整个删掉了。
        """
        self.node.config.smart_link = ["peer-1"]
        self.node.config.save()
        for round_no in range(3):
            self.node.receiver.control_messages.clear()
            self._stats_from("peer-1", "198.51.100.10", want_listen=True)
            self.node._handle_peer_requests()
            self.assertEqual(len([r for r in self.node.routes if r.get("auto")]), 1,
                             "第 %d 轮：开着智连就一直自动打开，不许半路卡死" % (round_no + 1))
            self.node._revoke_auto_listen("peer-1")      # 用户点「撤销」：只撤这一条
            self.assertEqual([r for r in self.node.routes if r.get("auto")], [])

    def test_a_sending_device_with_smart_link_is_listened_to_without_want_listen(self) -> None:
        """★ 2026-10-26 用户钉死的 Wi-Fi 方向：本机开着「智连」的设备一开始送声音，
        本机自己就打开收听 —— 不等对方先发 want_listen。

        旧路径只认对端主动请求；对端不发（旧版本/手动路由/控制消息丢了）时，
        本机明明开着智连却什么都没发生。新路径由本机在收到无路由的流时排队建路由。
        """
        self.node.config.smart_link = []
        self.node._queue_auto_listen("peer-1", "手机", "198.51.100.10")
        self.node._apply_pending_auto_listen()
        self.assertEqual([r for r in self.node.routes if r.get("auto")], [],
                         "没开智连：对方送声音也不许自动收听")

        self.node.config.smart_link = ["peer-1"]
        self.node._queue_auto_listen("peer-1", "手机", "198.51.100.10")
        self.node._apply_pending_auto_listen()
        autos = [r for r in self.node.routes if r.get("auto")]
        self.assertEqual(len(autos), 1, "开了智连：不用对方请求也要自己打开收听")
        self.assertEqual(autos[0].get("from"), ["peer-1"])
        self.assertEqual(autos[0].get("to"), [self.node.node_id])

    # ---- ★ 2026-11-04（第 11 条）：删除「本机播放」与 /api/bluetooth/local ----
    def test_turning_smart_link_off_stops_it_and_on_resumes_it(self) -> None:
        """关掉智连 → 不再自动；再开回来 → 又自动了（没有任何"记忆"挡在中间）。"""
        self.node.config.smart_link = []
        self.node.config.save()
        self._stats_from("peer-1", "198.51.100.10", want_listen=True)
        self.node._handle_peer_requests()
        self.assertEqual([r for r in self.node.routes if r.get("auto")], [])

        self.node.set_smart_link("peer-1", "手机", on=True)
        self.assertIn("peer-1", self.node.config.smart_link)
        self.node.receiver.control_messages.clear()
        self._stats_from("peer-1", "198.51.100.10", want_listen=True)
        self.node._handle_peer_requests()
        self.assertEqual(len([r for r in self.node.routes if r.get("auto")]), 1)

        self.node.set_smart_link("peer-1", "手机", on=False)
        self.assertNotIn("peer-1", self.node.config.smart_link)
        self.assertNotIn("peer-1", [str(x) for x in self.node.config.smart_link])

    def test_turning_smart_link_on_takes_effect_at_once(self) -> None:
        """★ 2026-11-01 用户：「电脑的智连不是真实反馈，功能不完整」。

        旧实现只把名单写进配置：按钮变色了，引擎却要等下一包统计/下一轮清扫才动。
        这里钉住：对端**正在送声音**时打开「智连」→ 当场就有一条自动收听路由；
        关掉 → 当场撤回（两个方向都清）。没在送声音时不建（不白占输出设备）。
        """
        self._peer()
        # 假装这台手机已经有一路流进来（receiver.stats 是界面/引擎判"正在收"的口径）
        self.node.receiver.stats = lambda: {"streams": [
            {"node_id": "peer-1", "host": "198.51.100.10", "packets": 10}]}
        self.node.config.smart_link = []
        self.node.config.routes = []
        self.node.routes = []
        self.node.apply_smart_link_now()
        self.assertEqual([r for r in self.node.routes if r.get("auto")], [],
                         "没开智连时不能平白建自动收听")

        self.node.config.smart_link = ["peer-1"]
        effect = self.node.apply_smart_link_now()
        auto = [r for r in self.node.routes if r.get("auto")]
        self.assertEqual(len(auto), 1, "开着智连、对端又在送声音 → 必须当场建好收听")
        self.assertIn("peer-1", [str(t) for t in auto[0].get("from") or []])
        self.assertEqual(effect["granted"], ["手机"])

        self.node.config.smart_link = []
        self.node.apply_smart_link_now()
        self.assertEqual([r for r in self.node.routes if r.get("auto")], [],
                         "关掉智连要当场撤回自动建的收听（不等下一轮清扫）")

    def test_smart_link_on_does_not_open_a_route_when_nobody_is_sending(self) -> None:
        """没在送声音时只显示"等它送声音"，不要建一条空路由占着输出设备。"""
        self._peer()
        self.node.receiver.stats = lambda: {"streams": []}
        self.node.config.routes = []
        self.node.routes = []
        self.node.config.smart_link = ["peer-1"]
        effect = self.node.apply_smart_link_now()
        self.assertEqual([r for r in self.node.routes if r.get("auto")], [])
        self.assertEqual(effect["granted"], [])

    def test_routes_from_the_config_come_back_after_a_restart(self) -> None:
        """★ 2026-11-02 用户：「电脑端调节音量条手机端不同步」的另一半根因。

        `config.routes` 一直在写盘，但 `start()` 从来没把它读回内存 —— 每次重启
        （端口保存后的自动重启、用户自己重开）整张路由表都是空的：两条音量滑杆
        全变灰，手机端没有任何共享音量可同步。现场看起来就是"调音量不同步"。
        """
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = [{"id": "out1", "from": ["self-node"], "to": ["peer-1"],
                       "gain": 1.05, "mute": False, "codec": "pcm_s16"}]
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        try:
            node.start(announce=False)
            rule = [r for r in node.routes if str(r.get("id")) == "out1"]
            self.assertTrue(rule, "重启后上次的路由必须回到内存里（否则音量条全灰）")
            self.assertAlmostEqual(float(rule[0]["gain"]), 1.05, places=3)
        finally:
            try:
                node.stop()
            except Exception:
                pass

    # ---- ② 「正在发送的手机自动播放」并进「智连」（2026-10-18 用户图2） --------------
    def test_a_sending_phone_is_adopted_only_when_its_smart_link_is_on(self) -> None:
        """★ 用户（图2）：「「正在发送的手机自动播放」就是蓝牙的「智连」」。

        面板上那个全局勾（服务端 `auto_play`）整块删掉了 —— 收不收下一台正在送声音的设备，
        只看那张卡片上的「智连」：
          · 没开 → 什么都不做（默认全关，不替用户做主）；
          · 开了 → 自动把它加成「频道音源」（即自动播放它）。
        """
        from audiomixing.audio.backends import netmic as netmic_backend

        known = netmic_backend.open_mic("M332BF")        # setUp 里这台开着「智连」
        known.bytes_in = 10 ** 6
        known.last_push = time.monotonic()
        stranger = netmic_backend.open_mic("陌生手机")     # 这台不在任何名单里
        stranger.bytes_in = 10 ** 6
        stranger.last_push = time.monotonic()
        try:
            self.node.config.channel_sources = []
            self.node._auto_play_sources()
            self.assertEqual(self.node.config.channel_sources, ["M332BF"],
                             "只自动收下开了「智连」的那一台")

            self.node.config.smart_link = ["peer-1"]      # 把 M332BF 的「智连」关掉
            self.node.config.channel_sources = []
            self.node._auto_play_sources()
            self.assertEqual(self.node.config.channel_sources, [],
                             "关掉「智连」就不再自动收下它（默认关）")
        finally:
            netmic_backend.close_mic("M332BF")
            netmic_backend.close_mic("陌生手机")

    def test_bluetooth_smart_link_only_auto_connects_and_never_auto_captures(self) -> None:
        """蓝牙那一路：手机的声音在 Windows 里是一块采集设备「麦克风 (<手机名> A2DP SNK)」。

        ★ 2026-10-26 用户重新钉死语义：「蓝牙的智联应当是打开软件自动尝试一次连接
        有的蓝牙设备」。连上后手机媒体音频由 **Windows 直接播放**（用户真机已经
        听得到），本工具不能再自动把这块 A2DP SNK 塞进「音源」—— 那会采第二遍、
        再放一遍，和系统播放叠在一起。

        所以这里钉住：`_auto_play_sources()` 绝不改动 channel_sources
        （★ v2.42：蓝牙「智连」已下线，本来也没有任何名单能让它这么做）。
        要转发手机声音时，用户仍然可以手动在「音源」里选 A2DP SNK。
        """
        from audiomixing.engine import bt_sink_phone_name

        self.assertEqual(bt_sink_phone_name("麦克风 (手机A A2DP SNK)"), "手机A")
        self.assertEqual(bt_sink_phone_name("耳机 (某耳机)"), "", "只有 A2DP 采集设备才算手机进来的声音")
        self.assertEqual(bt_sink_phone_name(""), "")

        self.node.devices = [
            audio_base.AudioDevice("c1", "麦克风 (手机A A2DP SNK)",
                                   audio_base.KIND_SOURCE, "wasapi", "capture"),
        ]
        self.node.config.channel_sources = []
        self.node.config.local = False
        self.node._auto_play_sources()
        self.assertEqual(self.node.config.channel_sources, [],
                         "蓝牙音频由 Windows 直接播放，绝不能再自动收进音源")
        self.assertFalse(self.node.config.local, "也不许因此打开本机广播监听")

    # ---- ★ 2026-10-19 孤儿路由（整条都是没见过的设备）清扫 --------------------
    def test_a_route_about_devices_we_never_met_is_swept(self) -> None:
        """★ 用户连着两次在面板里看到 `preview-…`「不在线 / 不可达」的点和红线。

        那是我为了改功能在同一台电脑上起的**临时测试节点**留下的路由：路由表全网共享，
        被合进某台机器的内存表之后**再没人清**（作者早就不在了），两台机器还会互相推来推去
        —— 实测本机删掉 8 条后另一台还留着 7 条，只删一边就会被推回来。
        判据保守：只有"作者 + 两端，这台电脑一个都没见过"才清；宽限期内一条都不动。
        """
        self.node._route_first_seen = {}
        self.node.set_routes([
            {"id": "ghost", "from": ["preview-aaaa-1111"], "to": ["preview-bbbb-2222"],
             "origin": "preview-aaaa-1111"},
            {"id": "mine", "from": [self.node.config.node_id], "to": ["2025BJB"],
             "origin": self.node.config.node_id},
        ], persist=False)
        # 宽限期没过 → 一条都不清（防止"路由先到、对方信标后到"被误删）
        self.node._sweep_orphan_routes()
        self.assertIn("ghost", [r["id"] for r in self.node.routes],
                      "刚进表的路由不许立刻扫掉")

        old = time.monotonic() - self.node.ORPHAN_GRACE_S - 1
        self.node._route_first_seen = {"ghost": old, "mine": old}
        self.node._sweep_orphan_routes()
        ids = [r["id"] for r in self.node.routes]
        self.assertNotIn("ghost", ids, "整条说的设备都没见过 → 清掉")
        self.assertIn("mine", ids, "本机自己建的路由一条都不许动")

    def test_a_route_to_an_offline_peer_is_kept(self) -> None:
        """对方只是关机/睡着了，路由必须留着。

        注册表里的条目在本进程内**不会被删**（掉线只是 online=False），所以"查不到"才等于
        "从来没见过"——这正是这条判据能保守到"不影响正常路由"的原因。
        """
        self._peer(age=600.0)                       # 十分钟没有信标 → 判离线
        self.node._route_first_seen = {}
        self.node.set_routes([{"id": "keep", "from": ["peer-1"], "to": ["self"],
                               "origin": "peer-1"}], persist=False)
        self.node._route_first_seen = {
            "keep": time.monotonic() - self.node.ORPHAN_GRACE_S - 1}
        self.node._sweep_orphan_routes()
        self.assertIn("keep", [r["id"] for r in self.node.routes],
                      "对方只是离线，不许当成孤儿清掉")

    # ---- ★ 2026-10-19 串台：认得出的发送方没有收听路由，绝不许挂到别的端上 ----
    def test_a_known_sender_without_any_route_is_never_played(self) -> None:
        """★ 用户实测的严重串台（他原话："我怀疑你在代码里把路由混淆为广播了"）。

        现场：只在 2024TSJ 上开了「收听 2025BJB」（全表**唯一一条**入向路由），
        手机 瘾控 送声音过来 —— 2024TSJ 居然放出了手机的声音，而且监控页上两个流
        **共用同一个 route_id**（c2c2d7f6），那就是"被挂到别人那条路由上"的指纹。

        根因：`_attach_stream_routes` 里"只有一个播放端就兜底"那条老路，本来只该给
        **认不出身份**的手动对端（信标丢了 / AP 隔离），结果认得出身份、但本机没开它收听的
        发送方也走了兜底。现在只给真认不出身份的兜底。

        ★ 2026-11-04（审计 A1）：又把"认不出身份"收紧成"**用户手动添加的对端**"。
        原因：认不出身份不等于手动对端 —— 没接受的点对点单播，只要对方信标丢了
        （Wi-Fi 丢包 / AP 隔离 / 换了 IP），在这台电脑上就同样表现为"认不出身份"，
        于是照样被兜底收下。核对：没手动加过 127.0.0.1 → 一个端都不挂；加过才兜底。
        """
        class _Info:
            def __init__(self, node_id: str) -> None:
                self.node_id = node_id

        self._peer(node_id="peer-1", name="手机")        # 认得出的设备（注册表里有）
        self.node.sinks = {"only-sink": object()}          # 恰好只有一个播放端
        self.node.routes = []
        self.node.config.manual_peers = []
        self.assertEqual(self.node._attach_stream_routes(_Info("peer-1"), ("127.0.0.1", 1)),
                         set(),
                         "认得出身份、但本机没给它开收听 → 一个端都不许挂（挂了就是串台）")
        self.assertEqual(self.node._attach_stream_routes(_Info(""), ("127.0.0.1", 1)),
                         set(),
                         "认不出身份、又不是手动对端 → 不许兜底（这是没接受的点对点的第二条路）")
        self.node.config.manual_peers = [{"name": "手动电脑", "host": "10.0.0.9"}]
        self.assertEqual(self.node._attach_stream_routes(_Info(""), ("10.0.0.9", 1)),
                         {"only-sink"},
                         "用户手动添加过的对端，信标丢了也要兜底（这是原本的意图）")

    # ---- ★ 2026-11-04（审计 A4）：一条路由写了两台来源时，取最安静的那台 ----
    def test_a_route_with_two_sources_uses_the_quietest_volume(self) -> None:
        """改前：`_peer_media_volume_source` 命中第一个 token 就返回。

        一条具名路由 `from=[A, B]` 送进同一个播放端时，整条 sink 只有一份 gain，
        于是 A 的 0.9 会把 B 调到 0.2 的事实完全盖掉。改成取最小值。
        """
        now = time.monotonic()
        self.node._peer_volume["peer-a"] = (0.9, now)
        self.node._peer_volume["peer-b"] = (0.2, now)
        value, key = self.node._peer_media_volume_source({"from": ["peer-a", "peer-b"]})
        self.assertAlmostEqual(value, 0.2, places=3, msg="两台来源必须取最安静的那台")
        self.assertIn(key, ("peer-a", "peer-b"))
        self.assertAlmostEqual(
            self.node._peer_media_volume({"from": ["peer-a"]}), 0.9, places=3,
            msg="单源路由不受影响（行为不变）")

    # ---- ★ 2026-11-04（审计 A1 的回归）：开播时没认出身份的流必须能补上 ----
    def test_a_stream_that_started_before_the_beacon_gets_its_identity_later(self) -> None:
        """改前：`node_id` 只在第一个包时解析一次，之后永不更新。

        信标比音频晚到（同机自检、Wi-Fi 刚连上、对方刚启动）时，这条流拿着空身份
        匹配不上任何具名路由，既挂不上路由也不建播放端 —— 整场没声音且不会自愈。
        `_refresh_stream_identities()` 每半秒补一次空身份。
        """
        class _Info:
            node_id = ""
            host = "10.0.0.9"

        info = _Info()
        self.node.receiver.streams[9] = info
        self.node._refresh_stream_identities()
        self.assertEqual(info.node_id, "", "发现表里还没这台，就不许瞎认")
        # ★ 2026-11-04（审计 B1，第 2 轮）：手动添加只写 `manual:IP` 占位，那不是
        #   路由里认得的身份。把它当成 node_id 会让这条流永远匹配不上具名路由。
        self.node.registry.add_manual("10.0.0.9", 47831, "手动电脑")
        self.node._refresh_stream_identities()
        self.assertEqual(info.node_id, "",
                         "手动占位不算身份（改前会被写成 manual:10.0.0.9，整场挂不上路由）")
        # 同一 IP 上真实身份晚到（信标 / HTTP 探测）时，必须补上真实 id。
        self.node.registry.update({"wl": 1, "id": "real-node", "name": "真名",
                                   "audio_port": 47831}, "10.0.0.9")
        self.node._refresh_stream_identities()
        self.assertEqual(info.node_id, "real-node",
                         "真实身份一到，这条流就要补上（且不被 manual:IP 盖住）")
        self.node.receiver.streams[10] = _Info()
        self.node.receiver.streams[10].node_id = "peer-1"
        self.node._refresh_stream_identities()
        self.assertEqual(self.node.receiver.streams[10].node_id, "peer-1",
                         "已经认出身份的不许被覆盖")

    # ---- ★ 2026-11-04（审计 B1，第 2 轮）：手动占位不许盖住真实身份 ----
    def test_a_manual_placeholder_never_shadows_the_real_identity(self) -> None:
        """`add_manual()` 写的 `manual:IP` 记录可能比真实信标先入表。

        `registry.resolve(host)` 按字典顺序返回，先命中占位时，流身份会被写成
        `manual:IP`；之后即使真实信标到了也不会再更新（只补空身份）。这里直接钉住
        "同 host 两条记录、占位在前"时也必须解析出真实 id。
        """
        self.node.registry.add_manual("10.0.0.9", 47831, "手动电脑")
        self.node.registry.update({"wl": 1, "id": "real-node", "name": "真名",
                                   "audio_port": 47831}, "10.0.0.9")
        self.assertEqual(self.node._node_id_for_host("10.0.0.9"), "real-node",
                         "占位 manual:10.0.0.9 不许盖住真实 id")
        self.assertEqual(self.node._node_id_for_host(""), "", "没有地址就不认领")
        self.assertEqual(self.node._node_id_for_host("10.0.0.8"), "",
                         "发现表里没有这台，不许瞎认")

    def test_host_lookup_skips_manual_and_prefers_latest_real_peer(self) -> None:
        """★ 2.46.29：同 IP 有多条记录时不能被 resolve 的第一条提前返回。"""
        base = time.monotonic()
        self.node.registry.update({"wl": 1, "id": "old-node", "name": "旧实例",
                                   "audio_port": 47831}, "10.0.0.20")
        self.node.registry.update({"wl": 1, "id": "new-node", "name": "新实例",
                                   "audio_port": 47832}, "10.0.0.20")
        peers = [p for p in self.node.registry.all()
                 if p.host == "10.0.0.20" and not p.node_id.startswith("manual:")]
        self.assertEqual(len(peers), 2)
        for p in peers:
            p.last_seen = base - 100 if p.node_id == "old-node" else base
        # 让 resolve(host) 稳定地先返回旧记录，复现提前返回路径。
        self.node.registry._peers = {
            "old-node": next(p for p in peers if p.node_id == "old-node"),
            "new-node": next(p for p in peers if p.node_id == "new-node"),
        }
        self.assertEqual(self.node.registry.resolve("10.0.0.20").node_id, "old-node")
        self.assertEqual(self.node._node_id_for_host("10.0.0.20"), "new-node")

    def test_secondary_link_address_still_resolves_to_the_same_peer(self) -> None:
        """★ 2026-12-26：同一台手机同时有 USB 与 Wi-Fi 地址时，音频从哪条链路来都要认出来。

        改前 `_node_id_for_host` / `resolve` 只比对被选中的 peer.host：源 IP 是另一条链路时，
        流拿不到 node_id、挂不上具名路由（静默无声），广播/域通道更会直接被准入拒收。
        """
        payload = {"wl": 1, "id": "phone-node", "device_id": "phone-dev",
                   "instance_id": "inst-1", "name": "手机", "audio_port": 47831}
        self.node.registry.update(payload, "192.168.42.129")   # USB 网络共享地址
        self.node.registry.update(payload, "192.168.0.129")    # Wi-Fi 地址
        peer = self.node.registry.get("phone-node")
        self.assertIsNotNone(peer)
        self.assertIn("192.168.42.129", peer.hosts)
        self.assertIn("192.168.0.129", peer.hosts)
        self.assertEqual(self.node._node_id_for_host("192.168.42.129"), "phone-node")
        self.assertEqual(self.node._node_id_for_host("192.168.0.129"), "phone-node",
                         "非 peer.host 的那条链路也必须认成同一台设备")
        self.assertIs(self.node.registry.resolve("192.168.0.129"), peer)
        self.assertIs(self.node.registry.resolve_locked("192.168.42.129"), peer)

    def test_the_first_packet_records_only_the_real_identity(self) -> None:
        """首包解析也必须走同一条规则，否则占位身份会在开播那一刻就被写死。"""
        from audiomixing.net.rtpaudio import StreamInfo

        self.node.registry.add_manual("10.0.0.9", 47831, "手动电脑")
        self.node.registry.update({"wl": 1, "id": "real-node", "name": "真名",
                                   "audio_port": 47831}, "10.0.0.9")
        info = StreamInfo(ssrc=7)
        self.node._on_stream_start(info, ("10.0.0.9", 47831))
        self.assertEqual(info.host, "10.0.0.9")
        self.assertEqual(info.node_id, "real-node", "首包不许记成 manual:10.0.0.9")
        self.assertEqual(info.node_name, "真名")


    def test_a_non_finite_route_gain_cannot_poison_the_sink(self) -> None:
        """改前：`gain: float(raw.get("gain", 1.0))` 原样接收 JSON 的 NaN / Infinity。

        一旦写进路由，`apply_gain` 把 NaN 乘进每一声采样，整条输出变成 NaN ——
        听感是"彻底没声音"，而且不重启好不了（NaN 会一直留在总线上）。
        """
        for bad in (float("nan"), float("inf"), float("-inf")):
            self.assertEqual(self.node._normalize_route({"gain": bad})["gain"], 1.0,
                             "非有限值必须退回 1.0（改前会原样写进播放端）")
        self.assertEqual(self.node._normalize_route({"gain": "abc"})["gain"], 1.0)
        self.assertEqual(self.node._normalize_route({"gain": 100})["gain"], 8.0,
                         "超大增益夹到上限，避免削顶成方波")
        self.assertEqual(self.node._normalize_route({"gain": -5})["gain"], 0.0,
                         "负增益夹到 0（不允许反相）")
        rule = self.node._normalize_route({"sink_device": {"evil": 1}})
        self.assertIsInstance(rule["sink_device"], str,
                              "设备字段必须是字符串，否则渲染线程比较时抛 TypeError")

    # ---- ★ 2026-10-19 实测：智连没开，按钮也会自己亮（对端旧版本 + 本机请求）--------
    def test_we_never_ask_the_peer_to_auto_listen_when_its_smart_link_is_off(self) -> None:
        """★ 用户实测：「无论是否开启智连，设备都自动开启「听」「送」」。

        根因之一是**本机自己**那条请求：送声音时原来**无条件**发 `want_listen=True`
        （"我在送你声音，请自动打开收听"）—— 对端（尤其旧版本：全局自动接受、默认开着）
        收到就替它自己开了收听，等于**绕过本机的智连替对端开了「听」**。
        现在智连没开就不发这条请求（对端收不到，旧版本也一样）。
        """
        self._peer(node_id="peer-1", name="手机")
        self.node.config.smart_link = []
        self.assertFalse(self.node._smart_wants_listen("peer-1"), "没开智连就不许请求它自动开听")
        self.node.config.smart_link = ["peer-1"]
        self.assertTrue(self.node._smart_wants_listen("peer-1"), "开了智连才请求它自动开听")

    def test_an_auto_route_from_an_old_peer_is_recognised_and_cleared(self) -> None:
        """★ 2026-10-19：判据必须跨版本 —— 旧版本对端建的那条自动路由**没有 `auto` 字段**。

        只按 `auto` 判的话，旧版本（另一台电脑还是 v1.34 / 手机没重装）推来的自动收听路由
        会被当成"用户手动建的"：照样收发、两颗按钮照样自己亮。所以 id 前缀 `auto-listen-`
        与 label 文本也要认。认出之后还要**清掉**（两个方向都清），否则按钮还是会亮。
        """
        self._peer(node_id="peer-1", name="手机")
        self.node.config.smart_link = []
        # ① 旧版本对端推来的两条：一条"它听本机"（本机→它），一条"本机听它"（它→本机）
        old_peer_routes = [
            {"id": "auto-listen-peer1", "from": ["self"], "to": ["peer-1"],
             "label": "对方请求收听（自动）", "origin": self.node.config.node_id},   # 无 auto 字段
            {"id": "auto-listen-peer2", "from": ["peer-1"], "to": ["self"],
             "label": "对方请求收听（自动）", "origin": "peer-1"},
        ]
        self.node.set_routes(old_peer_routes, persist=False)
        self.assertTrue(all(self.node._is_auto_route(r) for r in self.node.routes),
                        "旧版本那两条也要认出来是自动路由")
        self.node._sweep_unwanted_auto_routes()
        self.assertEqual(self.node.routes, [], "智连没开 → 两个方向的自动路由都清掉（按钮才会如实熄灭）")

        # ② 开了智连 → 这两条要留着（那是应该的自动行为）。
        #    用**新的 id**：上一步清掉时把旧 id 记进了"已删除"名单（120 秒内挡住对端再推同样的 id），
        #    那是刻意的行为，不该用同一批 id 去验"留着"。
        self.node.config.smart_link = ["peer-1"]
        kept_routes = [
            {"id": "auto-listen-keep1", "from": ["self"], "to": ["peer-1"],
             "label": "对方请求收听（自动）", "origin": self.node.config.node_id},
            {"id": "auto-listen-keep2", "from": ["peer-1"], "to": ["self"],
             "label": "对方请求收听（自动）", "origin": "peer-1"},
        ]
        self.node.set_routes(kept_routes, persist=False)
        self.node._sweep_unwanted_auto_routes()
        ids = sorted(str(r["id"]) for r in self.node.routes)
        self.assertEqual(ids, ["auto-listen-keep1", "auto-listen-keep2"], "开了智连就该留着")

    # ---- ★ 2026-10-19 对端自己"自动来听本机"：智连没开就不给声音 --------------
    def test_a_remote_auto_listen_is_refused_unless_its_smart_link_is_on(self) -> None:
        """★ 用户：「智连按键反应的情况不真实 —— 智连未开启，设备也会自动开启「听」」。

        对端自己"自动开始听本机"时（它的引擎按**它的**名单决定的），会在共享表里放一条
        `auto` 路由 本机→它（label=「对方请求收听（自动）」）。按第 6 条的口径：
        **只有这张卡片开着「智连」才自动接受它的「听」**，没开就不给声音 ——
        而且要让面板能写出"已拦下"（不能只靠"居然还听得到声音"去反推）。
        用户自己点「送给它」建的那条（不带 auto）在任何情况下都照发。
        """
        self._peer(node_id="peer-1", name="手机")
        auto_rule = {"id": "auto-listen-peer1", "from": ["self"], "to": ["peer-1"],
                     "label": "对方请求收听（自动）", "origin": self.node.config.node_id,
                     "auto": True}
        # ① 智连关着 → 一条都不发，且面板能看到"被智连拦下"
        self.node.config.smart_link = []
        self.node.set_routes([auto_rule], persist=False)
        self.assertEqual(self.node.desired_senders(), [], "智连没开就不许给声音")
        blocked = [b for b in self.node.blocked_senders() if b.get("smart_blocked")]
        self.assertEqual(len(blocked), 1, "拦下的那条要让面板看得到")
        self.assertIn("智连", blocked[0]["text"])
        # ② 智连开着 → 正常发（这就是"自动接受它的听"）
        self.node.config.smart_link = ["peer-1"]
        self.assertTrue(self.node.desired_senders(), "开了「智连」就该自动接受它的「听」")
        # ③ 用户自己点「送给它」建的普通路由，任何时候都发
        self.node.config.smart_link = []
        self.node.set_routes([{"id": "manual-out", "from": ["self"], "to": ["peer-1"]}], persist=False)
        senders = self.node.desired_senders()
        self.assertTrue(senders, "手动送的路由不受「智连」影响")
        self.assertFalse([b for b in self.node.blocked_senders() if b.get("smart_blocked")])

    # ---- ① 发出去的报文（给手机端对齐用） --------------------------------
    def test_the_python_sender_announces_request_and_gain(self) -> None:
        """T_STATS 的负载里必须真的带 request_listen / route_gain，字段名就是协议。"""
        import socket

        from audiomixing import proto

        port = free_udp_port()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.settimeout(3.0)
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["peer-1"], "gain": 0.75}],
                             persist=False)

        class _FakeSession:
            host = "127.0.0.1"
            port = 0            # 类体里不能写 `port = port`（那会去全局找，NameError）
            node_id = "peer-1"
            route_id = "r1"
            packets_sent = 42
            bytes_sent = 80640

        _FakeSession.port = port
        self.node.sender.sessions["r1|peer-1"] = _FakeSession()   # type: ignore[assignment]
        # 控制包是从接收端那个 socket 发出去的；测试里不启动整个节点，直接给它一个。
        self.node.receiver._sock = sock
        self.node._send_peer_stats(force=True)
        try:
            data, _addr = sock.recvfrom(4096)
        finally:
            sock.close()
        pkt = proto.decode(data)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt.type, proto.T_STATS, "复用 T_STATS（旧版本忽略未知字段，不会崩）")
        body = pkt.json()
        # ★ 字段名与手机端（task-17）逐字对齐，不许另写一套 ★
        #   只钉"有那条路由的方向"——反方向没有路由时**一个字段都不报**（见下一条断言）。
        for key in ("want_listen", "gain", "gain_ts"):
            self.assertIn(key, body, "手机端要对齐的字段：%s" % key)
        self.assertNotIn("gain_rx", body,
                         "反方向没有路由 → 不许报一个凭空来的 1.0（那会把对端音量条刷回 1）")
        self.assertTrue(body["want_listen"], "幂等：还在送就一直 true")
        self.assertAlmostEqual(float(body["gain"]), 0.75, places=3,
                               msg="gain = 我→你 这条链路（我的「我送它的」）")
        self.assertIsInstance(body["gain_ts"], int, "时间戳必须是整数毫秒")

    # ---- ★ 2026-10-16 真机崩溃（栈溢出）与"同步太慢"------------------------------
    def test_a_phone_stats_message_never_recurses_into_set_routes(self) -> None:
        """★ 2026-10-16 真机崩溃的回归：应用在拖音量时**整个消失**。

        WER 记录：`Audio Mixing v1.31.exe` / `audiomixing_launcher.dll` / **0xC00000FD
        （栈溢出）**，崩在用户拖音量那几分钟里。探针复现出的回路是：

            set_routes() → apply_routes() → _handle_peer_requests()
              → _apply_shared_gain() / _grant_listen_request() → set_routes() → apply_routes() → …

        `set_routes` 结尾要 reconcile，而 reconcile 又会处理对端刚发来的控制消息、
        再回头改路由表 —— 手机每 2 秒一条 T_STATS（带 want_listen + gain/gain_rx）
        就会在这条回路上嵌套几百层（实测 198 层）。源码运行时只是慢
        （每条控制消息白跑几百遍完整 reconcile，这正是用户说的"调音量反应很久"），
        Nuitka 打包版每帧占的 C 栈更大，1MB 线程栈当场撑爆。

        修法是 `apply_routes` 里的**同线程重入保护**：内层直接返回，外层那一轮
        带着新的路由表把收发两端 reconcile 完（_handle_peer_requests 在 desired_senders
        之前执行，所以不会漏事）。这条测试断言两件事：不许再递归、而且效果没丢。
        """
        self._peer(node_id="phone-abc", name="M332BF", host="198.51.100.10")
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["phone-abc"],
                               "gain": 1.0}], persist=False)
        ahead = int(time.time() * 1000) + 10_000
        self._stats_from("phone-abc", "198.51.100.10", want_listen=True,
                         gain=0.8, gain_ts=ahead, gain_rx=1.28, gain_rx_ts=ahead)
        self.node.apply_routes()          # 旧代码：这里就会无限递归（打包版直接崩）
        self.assertGreaterEqual(int(getattr(self.node, "_apply_reentered", 0)), 1,
                                "这条消息必须真的触发过重入 —— 否则这条测试是假通过")
        # 效果一样不能丢：对端请求收听 → 自动那条路由要在，共享增益也要落下去
        auto = [r for r in self.node.routes if r.get("auto")]
        self.assertEqual(len(auto), 1, "自动收听那条路由必须还在（内层被挡掉不等于事情没做）")
        rule = [r for r in self.node.routes if r["id"] == "r1"][0]
        self.assertAlmostEqual(float(rule["gain"]), 1.28, places=3,
                               msg="对端报来的 gain_rx 要落到「我送它的」那条路由上")

    def test_a_local_change_is_pushed_without_waiting_for_the_two_second_cycle(self) -> None:
        """★ 用户真机反馈第 3、5 条：「两边的音量调同步太慢了，要反应很久」、
        「跨端自动启停（电脑开始送音→手机自动开收音 / 电脑停送→自动关）同样慢」。

        唯一携带 want_listen / gain / gain_rx 的消息是 `_send_peer_stats`，而它原来是
        **2 秒一次的节流循环** —— 用户拖完滑块，对端最多要等 2 秒（再叠上对端自己的周期）。
        现在本机一改路由表就 `push_peer_stats_now()`：置一个"这一次别等"的标记，
        维护循环下一次跑 `_send_peer_stats` 时就不再受那 2 秒限制（并且它会被立刻叫醒）。
        """
        import socket as _socket

        sock = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.2)
        port = sock.getsockname()[1]        # 控制包要发到这个端口，才看得到

        class _FakeSession:
            host = "127.0.0.1"
            port = 0            # 类体里不能写 `port = port`（那会去全局找，NameError）
            node_id = "peer-1"
            route_id = "r1"
            packets_sent = 42
            bytes_sent = 80640

        _FakeSession.port = port

        self._peer(node_id="peer-1", name="手机", host="198.51.100.10")
        self.node.sender.sessions["r1|peer-1"] = _FakeSession()   # type: ignore[assignment]
        self.node.routes = [{"id": "r1", "from": [self.node.config.node_id],
                             "to": ["peer-1"], "gain": 0.75}]
        self.node.receiver._sock = sock      # 控制包就是从这个 socket 发出去的

        def received() -> bool:
            try:
                sock.recvfrom(4096)
                return True
            except Exception:
                return False

        self.node._last_peer_stats = time.monotonic()     # 刚刚发过 → 正常路径会被节流
        self.node._send_peer_stats()
        self.assertFalse(received(), "2 秒节流窗口内不该发（这是原来的行为）")
        # 本机动了一下（面板拖音量 / 加删路由都会走到这里）→ 应该立刻补发一条
        self.node.push_peer_stats_now()
        self.node._send_peer_stats()
        self.assertTrue(received(), "本机改过音量/路由之后要立刻推给对端，不能再等那 2 秒")
        sock.close()

    def test_a_powershell_output_is_decoded_with_chinese(self) -> None:
        """★ 用户图1：「就是中文出现了点问题」（网络自检里规则路径中文变 "??" 方块）。

        PowerShell 5.1 在中文 Windows 上重定向输出用的是**系统编码（GBK）**，
        而面板那边原来写 `encoding="utf-8", errors="replace"` —— 解不出来就整片替换成方块：
        `Audio Mixing - LAN audio casting → E:\\AI\\Audio\\AudioMixing\\??\\v1.12-…`。
        现在先按字节读回来，再试 UTF-8、失败退系统 ANSI。
        """
        from audiomixing.netcheck import decode_powershell

        text = "版本备份\\v1.12-20261014-0406\\成品\\audiomixing v1.12.exe"
        self.assertEqual(decode_powershell(text.encode("utf-8")), text, "UTF-8 的输出照旧能解")
        self.assertEqual(decode_powershell(text.encode("mbcs")), text,
                         "GBK（中文 Windows 的默认）也必须能解对 —— 图1 那个乱码就是这条")
        self.assertNotIn("?", decode_powershell(text.encode("mbcs")))


class TestFirewallScriptCleansUpOldRules(unittest.TestCase):
    """★ 2026-10-15 自查 + 2026-10-27 用户要求：规则绑程序路径，每换一版就多一堆旧规则。

    用户机器上有大量 v1.11/v1.12/版本备份 的 exe，旧逻辑只删“文件已不存在”的规则，
    于是 `Audio Mixing*` 名下堆到几百条。用户明确要求「直接清理旧版本规则」：
    点一次「放行防火墙」= 清掉所有 Audio Mixing*/WaveLink* 旧规则，再为当前 exe
    重建 TCP/UDP（入站+出站）。只匹配我们自己的显示名，不碰其它软件。
    """

    def test_the_script_clears_all_old_versions_and_permits_this_exe(self) -> None:
        import pathlib
        import tempfile
        from unittest import mock

        from audiomixing import tray

        with tempfile.TemporaryDirectory(prefix="am-fw-") as tmp, \
                mock.patch.object(tray, "_runtime_state_dir", return_value=tmp), \
                mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW", return_value=42):
            path = tray.add_firewall_rules()          # 弹 UAC 那句被挡掉了，只生成脚本
            text = pathlib.Path(path).read_text(encoding="mbcs", errors="replace")
        self.assertIn("Remove-NetFirewallRule", text, "要清掉旧版本规则")
        self.assertIn("Audio Mixing*", text, "只匹配新版显示名")
        self.assertIn("WaveLink*", text, "旧版显示名也要清")
        self.assertNotIn("Test-Path", text,
                         "现在直接清全部旧版本规则，不再只删“文件已不存在”的")
        self.assertIn('name="Audio Mixing TCP"', text, "当前这份 exe 照旧要放行")
        self.assertNotIn("chcp", text, "批处理不带 chcp（中文路径会变乱码）")
        # 2.59.1：清理旧规则改批量取 ApplicationFilter（不再每条规则各跑一次慢查询）；写进度+停留 8 秒
        self.assertIn("Get-NetFirewallApplicationFilter", text)
        self.assertIn("$app[$_.InstanceID]", text)
        self.assertNotIn("$_ | Get-NetFirewallApplicationFilter", text)
        self.assertIn("RUNNING:clean", text)
        self.assertIn("echo [1/5]", text)
        self.assertIn("timeout /t 8 /nobreak", text)
        self.assertIn("本窗口 8 秒后自动关闭", text)

    def test_the_script_quotes_program_path_for_real_exe(self) -> None:
        """带空格/中文的安装路径必须完整包在 program="..." 里，四条规则都绑当前 exe。"""
        import pathlib
        import tempfile
        from unittest import mock

        from audiomixing import tray

        fake_exe = r"C:\Program Files\Audio Mixing 乐桥\AudioMixing-v2.52.32.exe"
        with tempfile.TemporaryDirectory(prefix="am-fw-") as tmp, \
                mock.patch.object(tray, "_runtime_state_dir", return_value=tmp), \
                mock.patch.object(tray, "_real_exe", return_value=fake_exe), \
                mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW", return_value=42):
            path = tray.add_firewall_rules()
            text = pathlib.Path(path).read_text(encoding="mbcs", errors="replace")
        self.assertEqual(text.count('program="%s"' % fake_exe), 4,
                         "入站/出站 × TCP/UDP 四条规则都必须精确绑定当前 exe")
        self.assertEqual(text.count("profile=any"), 4)
        self.assertEqual(text.count("action=allow"), 4)
        self.assertNotIn('program=""', text)


class TestNoHardcodedMachinePaths(unittest.TestCase):
    """★ 2026-10-15 自查发现的真 bug：代码里躺着**别的机器/别的目录**的绝对路径。

    现场：`tools/selftest_twonode.py` 和 `tools/loopback_probe.py` 开头都写着一行
    `sys.path.insert(0, r"<另一个目录的绝对路径>")` —— 那个目录早就不存在了，于是这两个
    **文档里写着**的自检怎么跑都起不来（ModuleNotFoundError: No module named 'audiomixing'），
    而且报错完全指不到真凶。`tools/check_drag_logic.js` 同理：包目录改名成 audiomixing 之后
    它还去旧目录找 index.html（那一份已经删掉了，它测的也是早就删掉的拖拽路由）。
    更严重的一处是 `audiomixing/netcheck.py` —— 那是**打包进 exe** 的代码，里面却拿一个
    机器上的目录名去猜"防火墙规则是不是别处来的"，换台机器只会一直误报。

    这类字面量一旦留下，换机器/换目录就静默失效，所以钉成一条规则。
    """

    # 机器相关的字面量。注意：**不允许**在注释里也留着它们（那样这条规则就不成立了）——
    # 要说明"以前写的是什么"，就用文字描述，别把字面量抄进去。
    BAD = ("deep blue", "E:\\", "E:/")

    def test_no_machine_specific_paths_in_code(self) -> None:
        bad = []
        roots = [ROOT / "audiomixing", ROOT / "tools",
                 ROOT / "android" / "app" / "src", ROOT / "android" / "tools"]
        for root in roots:
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in (".py", ".js", ".java", ".sh"):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for needle in self.BAD:
                    if needle in text:
                        bad.append("%s 含 %r" % (path.relative_to(ROOT).as_posix(), needle))
        self.assertEqual(bad, [], "机器相关的绝对路径/旧目录名不该出现在代码里：%s" % bad)

    def test_the_two_probes_bootstrap_from_their_own_location(self) -> None:
        """两个自检必须从**自己所在的文件**反推仓库根，而不是写死一个路径。"""
        for name in ("selftest_twonode.py", "loopback_probe.py"):
            text = (ROOT / "tools" / name).read_text(encoding="utf-8")
            self.assertIn("__file__", text, "%s 要从 __file__ 反推仓库根" % name)
            i = text.index("sys.path.insert")
            line = text[i:text.index("\n", i)]
            self.assertNotIn("\\", line, "%s 的 sys.path 不许写死路径：%s" % (name, line))


class TestBuildSelfCheckNeverTouchesUserConfig(unittest.TestCase):
    """★ 2026-10-16 审计工具抓到的真事：**打包自检把随机端口写进了用户真实配置**。

    自检为了不撞用户正在跑的实例，改成跑在临时空端口上 —— 但 exe 的 `serve` 会顺手把
    web_port/audio_port 存进配置，于是那两个随机端口就成了用户的正式端口：
    他下次双击，面板跑到 57590 那种端口上，手机和另一台电脑都找不到他。
    （`tools/selftest_twonode.py` 早就给自己一个临时配置目录，打包自检漏了这一步。）

    所以这条钉死：自检必须给 exe 一个一次性的 `AUDIOMIXING_HOME`，而且真的通过
    `Popen(env=...)` 传下去 —— 只写在注释里不算。
    """

    def test_the_self_check_runs_against_a_throwaway_config_dir(self) -> None:
        text = (ROOT / "tools" / "build_nuitka.py").read_text(encoding="utf-8")
        tail = text[text.index("def main("):]
        # 只查代码形状：注释里为了说明这件事必须提到这个变量名，不能算证据。
        code = "\n".join(l for l in tail.splitlines() if not l.strip().startswith("#"))
        self.assertIn("AUDIOMIXING_HOME", code, "自检要给 exe 一个临时配置目录")
        self.assertIn("env=env", code, "那个环境变量必须真的传给 exe（Popen 的 env=）")
        self.assertIn("mkdtemp", code, "临时配置目录要一次性生成")
        self.assertIn("rmtree", code, "用完要删掉，源码/临时目录里不留垃圾")


class TestRenameKeepsOldNamesWorking(unittest.TestCase):
    """★ 2026-10-15：项目从 WaveLink 改名成 Audio Mixing 之后，**旧名字不能一改就断**。

    换名会牵连到几处"外面还在用旧名字"的地方，它们必须继续认：
      * 环境变量 —— v1.22 及更早的启动器/脚本导出的还是 WAVELINK_HOME / WAVELINK_APK；
        新名优先、旧名兜底，否则那些调用方的配置目录/安装包会凭空找不到。
      * 类名 —— 从 WaveLinkNode / WaveLinkApi 换成带新品牌的名字，且旧名不许再定义
        （改一半留一半最容易出"某个文件还在 import 旧类名"的隐形故障）。
    """

    @staticmethod
    def _env(**overrides: str):
        """只留需要的那几个环境变量：先清掉两个 HOME，再看 overrides。"""
        import os
        from unittest import mock

        env = dict(os.environ)
        env.pop("AUDIOMIXING_HOME", None)
        env.pop("WAVELINK_HOME", None)
        env.pop("AUDIOMIXING_APK", None)
        env.pop("WAVELINK_APK", None)
        env.update(overrides)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_the_new_env_name_is_honoured(self) -> None:
        from audiomixing import config as config_mod

        with self._env(AUDIOMIXING_HOME="C:\\tmp\\am-home"):
            self.assertEqual(str(config_mod.config_dir()), "C:\\tmp\\am-home")

    def test_the_old_env_name_still_works(self) -> None:
        from audiomixing import config as config_mod

        with self._env(WAVELINK_HOME="C:\\tmp\\wl-home"):
            self.assertEqual(str(config_mod.config_dir()), "C:\\tmp\\wl-home")

    def test_the_new_env_name_wins_when_both_are_set(self) -> None:
        from audiomixing import config as config_mod

        with self._env(AUDIOMIXING_HOME="C:\\tmp\\new", WAVELINK_HOME="C:\\tmp\\old"):
            self.assertEqual(str(config_mod.config_dir()), "C:\\tmp\\new")

    def test_the_apk_env_var_knows_both_names(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            new = pathlib.Path(tmp) / "new.apk"
            old = pathlib.Path(tmp) / "old.apk"
            new.write_bytes(b"fake")
            old.write_bytes(b"fake")
            with self._env(AUDIOMIXING_APK=str(new)):
                self.assertEqual(webui.apk_path(), new)
            with self._env(WAVELINK_APK=str(old)):
                self.assertEqual(webui.apk_path(), old, "旧名 WAVELINK_APK 仍要认")
            with self._env(AUDIOMIXING_APK=str(new), WAVELINK_APK=str(old)):
                self.assertEqual(webui.apk_path(), new, "两个都设时新名优先")

    def test_the_public_classes_carry_the_new_brand(self) -> None:
        import ast
        import inspect

        from audiomixing import engine, webui

        self.assertTrue(inspect.isclass(engine.AudioMixingNode))
        self.assertTrue(inspect.isclass(webui.AudioMixingApi))
        for mod in (engine, webui):
            defined = {n.name for n in ast.walk(ast.parse(inspect.getsource(mod)))
                       if isinstance(n, ast.ClassDef)}
            self.assertNotIn("WaveLinkNode", defined, "旧类名不该再定义")
            self.assertNotIn("WaveLinkApi", defined, "旧类名不该再定义")


class TestControlChannelPicksTheRightRoad(unittest.TestCase):
    """★ 控制消息按对端能力分流（2026-10-15）：支持 ctl 的走发现层，老版本照旧走音频端口。

    这一条最重要的一点是<b>混跑不能互相打哑</b>：
      · 对端信标里有 ctl:1 → 发到它的发现端口（那一层一直活着，接收器停着也收得到）；
      · 老版本对端不认这层外衣 → 必须照旧发音频端口的二进制 T_STATS，一个字都不能少；
      · 从发现层收到的请求，和从音频端口收到的一样要能自动开门。
    """

    def setUp(self) -> None:
        self.node = AudioMixingNode(_config_stub(name="本机", node_id="node-self"),
                                 audio_port=free_udp_port(),
                                 discovery_port=free_udp_port(), simulate=True)
        self.node.devices = []
        self._socks: list = []

    def tearDown(self) -> None:
        for s in self._socks:
            try:
                s.close()
            except Exception:
                pass
        try:
            self.node.stop()
        except Exception:
            pass

    def _beacon(self) -> tuple:
        """给引擎挂一个"发现层 socket 是我们自己的"的 BeaconService，返回 (service, socket)。"""
        import socket

        service = BeaconService(self.node.registry, "node-self", "本机", 47831, 0,
                                lambda: [], lambda: [], port=free_udp_port())
        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        raw.bind(("127.0.0.1", free_udp_port()))
        raw.settimeout(1.5)
        self._socks.append(raw)
        service._sock = raw
        self.node.beacon = service
        return service, raw

    def _session(self, port: int) -> None:
        class _FakeSession:
            host = "127.0.0.1"
            node_id = "peer-1"
            route_id = "r1"
            packets_sent = 42
            bytes_sent = 80640

        session = _FakeSession()
        session.port = port
        self.node.sender.sessions["r1|peer-1"] = session   # type: ignore[assignment]

    def _route(self) -> None:
        self.node.set_routes([{"id": "r1", "from": [self.node.config.node_id],
                               "to": ["peer-1"], "gain": 0.75}], persist=False)

    def test_a_control_peer_is_served_over_its_discovery_port(self) -> None:
        import json

        _service, raw = self._beacon()
        port = raw.getsockname()[1]        # 对端公布给我们的那个发现端口
        # 顺序要紧：先建路由（此刻对端还没登记，引擎不会真去起采集），再登记对端，
        # 最后塞一条"已经发过 42 个包"的假会话 —— 反过来会被 apply_routes 清理掉。
        self._route()
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831, "ctl": 1, "disc_port": port},
                                  "127.0.0.1")
        self._session(0)                   # 音频端口故意给 0：走错了就什么也收不到
        # ★ 2026-10-19 用户口径：这条"请对端自动打开收听"的请求只在「智连」开着时才发。
        self.node.config.smart_link = ["peer-1"]
        self.node._send_peer_stats(force=True)

        data, _addr = raw.recvfrom(8192)
        payload = json.loads(data.decode("utf-8"))
        self.assertEqual(payload["wl"], 1)
        self.assertIsInstance(payload["ctl"], dict, "外衣：ctl 是对象 = 控制消息")
        body = payload["ctl"]
        self.assertTrue(body["want_listen"], "幂等：还在送 + 开着智连就一直 true")
        self.assertAlmostEqual(float(body["gain"]), 0.75, places=3)
        # 字段名和原来 T_STATS 一字不差；★ 但**没有那条路由的方向一个字段都不报**
        #   （2026-10-17：凭空报 gain_rx=1.0 会把对端的音量条刷回 1，见 _link_gains 的说明）。
        for key in ("gain", "gain_ts"):
            self.assertIn(key, body, "正文和原来 T_STATS 的字段名一字不差：%s" % key)
        self.assertNotIn("gain_rx", body, "反方向没有路由 → 不许报默认 1.0")

    def test_a_legacy_peer_still_gets_the_audio_port_packet(self) -> None:
        """老版本对端不认外衣 → 必须照旧收二进制 T_STATS（否则升级电脑就把老手机打哑）。"""
        import socket
        import json

        _service, raw_ctl = self._beacon()
        audio_port = free_udp_port()
        audio_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        audio_sock.bind(("127.0.0.1", audio_port))
        audio_sock.settimeout(1.5)
        self._socks.append(audio_sock)
        self.node.receiver._sock = audio_sock
        self._route()
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "老版本手机",
                                   "audio_port": audio_port}, "127.0.0.1")   # ← 没有 ctl
        self._session(audio_port)
        # ★ 2026-10-19 用户口径："请对端自动打开收听"这条请求只在「智连」开着时才发。
        #    ★★ 特别针对这个用例：**旧版本对端**（没有智连这一层、全局自动接受默认开着）
        #    正是用户实测"智连没开却自动开了听"的来源 —— 所以这条更必须由本机把关。
        self.node.config.smart_link = ["peer-1"]
        self.node._send_peer_stats(force=True)

        data, _addr = audio_sock.recvfrom(4096)
        pkt = proto.decode(data)
        self.assertIsNotNone(pkt, "老对端收到的还是原来那个二进制包")
        self.assertEqual(pkt.type, proto.T_STATS)
        self.assertTrue(pkt.json()["want_listen"])
        with self.assertRaises(socket.timeout):
            raw_ctl.recvfrom(4096)     # 发现层这条路对老对端一个字都不该发

    def test_a_request_arriving_on_the_discovery_layer_still_opens_a_route(self) -> None:
        """⑤ 的正面：请求从发现层来（接收器可能根本没开）也必须自动开门。"""
        service, _raw = self._beacon()
        self.node.config.save()
        # ★ 2026-10-18 第 6 条：自动收听由每台设备的「智连」决定，默认关 —— 这条测的是
        #   "从发现层收到的请求也走同一条路"，所以先把这台开上智连。
        self.node.config.smart_link = ["peer-1"]
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831}, "198.51.100.10")
        service._queue_control({"t": "stats", "node": "peer-1", "name": "手机",
                                "want_listen": True},
                               ("198.51.100.10", 47830), time.monotonic())
        self.node._handle_peer_requests()

        auto = [r for r in self.node.routes if r.get("auto")]
        self.assertEqual(len(auto), 1, "从发现层收到的「请我听它」同样要自动建路由")
        self.assertEqual(auto[0]["from"], ["peer-1"])

    # ---- ★ 第 2 条：手机端「经常丢失电脑端」的根因 -------------------------
    def test_the_pc_beacon_unicasts_to_a_peer_it_already_knows(self) -> None:
        """电脑以前只发组播/广播 —— 而安卓省电时会成批丢这两种帧。

        真机现场（2026-10-15 用户：「手机端经常丢失电脑端」）：74 秒里电脑发了 ~37 轮信标，
        手机只收到 8 个；手机端 15 秒没信标就把设备摘掉。更不对称的是手机一直在**单播**给
        电脑，所以电脑始终看得见手机、手机却经常丢掉电脑 —— 一个纯看现象根本解释不了的
        怪状态。补上单播这一路，两边就对称了。
        """
        service, _raw = self._beacon()
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831, "ctl": 1, "disc_port": 47833},
                                  "198.51.100.10")
        targets = service._unicast_targets()
        self.assertEqual(targets, [("198.51.100.10", 47833)],
                         "按对端自己公布的发现端口单播回去（端口被占时它可能不是 47830）")

        # 15 秒都没任何消息的对端不再单播：对端真走了就别一直往一个死地址发。
        peer = self.node.registry.get("peer-1")
        peer.last_seen = time.time() - 30.0
        self.assertEqual(service._unicast_targets(), [])

    def test_the_unicast_beacon_shows_up_in_the_stats(self) -> None:
        """「单播给了几台」必须能在诊断里看见 —— 不然用户没法确认这条路真的在走。"""
        service, _raw = self._beacon()
        stats = service.stats()
        self.assertIn("unicast_sent", stats)
        self.assertIn("unicast_targets", stats)
        self.assertEqual(stats["unicast_targets"], 0, "还没见过任何对端时是 0")

    def test_the_stats_report_what_this_machine_received_from_the_peer(self) -> None:
        """电脑端以前只报 sent、不报 recv —— 手机上那句"它收 0 包"是条假证据。

        2026-10-15 自查补的缺口：手机端设备卡片那行「它收 N 包 丢 M 缓冲 Xms」读的就是
        recv / lost / buf_ms / streams，而电脑端从来没发过这几个字段，
        于是手机上永远显示"它收 0 包"，明明正在收 —— 跨端排查时会被当成"包没到"。
        """
        import json

        _service, raw = self._beacon()
        port = raw.getsockname()[1]
        self._route()
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831, "ctl": 1, "disc_port": port},
                                  "127.0.0.1")
        self._session(0)
        # 假装接收端有一条来自 peer-1 的流（一条路由一条流，多路由时会求和）
        self.node.receiver.stats = lambda: {"streams": [                       # type: ignore[method-assign]
            {"node_id": "peer-1", "packets": 120, "lost": 3, "buffered_ms": 45.0},
            {"node_id": "peer-1", "packets": 30, "lost": 1, "buffered_ms": 10.0},
            {"node_id": "peer-9", "packets": 999, "lost": 0, "buffered_ms": 0.0},
        ]}
        self.node._send_peer_stats(force=True)
        body = json.loads(raw.recvfrom(8192)[0].decode("utf-8"))["ctl"]
        self.assertEqual(body["recv"], 150, "同一台的多条流要加起来（120+30）")
        self.assertEqual(body["lost"], 4)
        self.assertEqual(body["buf_ms"], 45, "取最厚的那个缓冲")
        self.assertEqual(body["streams"], 2)
        self.assertEqual(body["sent"], 42, "送出去的数照旧")

    # ---- ★ 第 3 条：电脑停了「送声音」，手机还在收 -------------------------
    def test_a_stopped_sender_keeps_saying_it_stopped(self) -> None:
        """第 3 条：我一停，会话立刻消失 —— 但"我停了"这句话必须送出去。

        对端是**没有状态**的接收方：我不说，它就一直保持"我还在送"那个状态，
        自动打开的那条收听永远关不掉。所以停掉之后还要再报 30 秒 want_listen=false。
        （手机端早就为同一个原因加了 30 秒宽限，电脑端一直漏着。）
        """
        import json

        _service, raw = self._beacon()
        port = raw.getsockname()[1]
        self._route()
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831, "ctl": 1, "disc_port": port},
                                  "127.0.0.1")
        self._session(0)
        # ★ 2026-10-19 用户口径：「智连」没开就不许自动开关对端的「听」——
        #   于是这条"请对端自动打开收听"的请求只在智连开着时才发。这里开着，验的是邀请本身。
        self.node.config.smart_link = ["peer-1"]

        self.node._send_peer_stats(force=True)
        first = json.loads(raw.recvfrom(8192)[0].decode("utf-8"))
        self.assertTrue(first["ctl"]["want_listen"], "还在送 + 开着智连 → 请对端自动打开收听")

        # 用户把「送声音」关掉：会话立刻没了（这正是老代码什么都发不出去的那一刻）
        self.node.sender.sessions.clear()
        self.node._send_peer_stats(force=True)
        second = json.loads(raw.recvfrom(8192)[0].decode("utf-8"))
        self.assertFalse(second["ctl"]["want_listen"],
                         "停了也要说一声，否则对端会一直收下去")
        self.assertFalse(second["ctl"]["sending"])
        self.assertEqual(second["ctl"]["sent"], 0)

    def test_discovery_layer_traffic_counts_as_the_peer_still_being_alive(self) -> None:
        """发现层收到的统计包也是"它还活着"的证据。

        漏掉这一条，聊天改走发现层之后对端就会被判成"没了"而停发 ——
        表现成"明明在传，过一会儿自己停了"。
        """
        service, _raw = self._beacon()
        self._route()
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831}, "198.51.100.10")
        peer = self.node.registry.get("peer-1")
        peer.last_seen = time.time() - 30.0     # 信标早就过期了
        self.assertEqual(self.node.desired_senders(), [], "先确认它现在是被判死的")

        service._queue_control({"t": "stats", "node": "peer-1", "name": "手机"},
                               ("198.51.100.10", 47830), time.monotonic())
        self.node._track_peer_liveness()
        peer = self.node.registry.get("peer-1")
        peer.last_seen = time.time() - 30.0     # 信标这一路仍然过期
        self.assertEqual(len(self.node.desired_senders()), 1,
                         "发现层刚收到的统计包就够证明它还活着")


class TestStopsSendingWithoutThePanel(unittest.TestCase):
    """④ 的清理必须在【后台线程】里跑，不能挂在界面上。

    手机端（task-17）的真根因就是这个：清理只写在界面 tick 里，一锁屏就停，
    所以"电脑关了还在发"能一直持续。电脑端的清理在引擎自己的循环里（tick → apply_routes），
    这条测试不打开任何页面，只让引擎自己跑，证明发送端真的会停。
    """

    def setUp(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.codec = "pcm_s16"
        cfg.routes = []
        self.node = AudioMixingNode(cfg, audio_port=free_udp_port(), discovery_port=free_udp_port(),
                                 simulate=True)

    def tearDown(self) -> None:
        try:
            self.node.stop()
        except Exception:
            pass

    def test_the_engine_stops_by_itself_when_the_peer_vanishes(self) -> None:
        # 用本机地址 + 关闭的端口：这样引擎的 HTTP/发现探测会立刻失败而不是挂在局域网上
        # （挂在网上的探测会让 tick 变慢，测试就会时灵时不灵）。
        self.node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": free_udp_port(), "web_port": free_udp_port()},
                                  "127.0.0.1")
        self.node.set_routes([{"id": "r1", "from": ["self"], "to": ["peer-1"], "gain": 1.0}],
                             persist=True)
        self.node.start(announce=False)          # 只启动引擎自己的线程，不开任何页面
        deadline = time.time() + 10.0
        while time.time() < deadline and not self.node.sender.sessions:
            time.sleep(0.1)
        self.assertTrue(self.node.sender.sessions,
                        "先要有一路在发（说明对端被判成活着）；引擎日志：%s"
                        % " | ".join(self.node.log[-4:]))
        peer = self.node.registry.get("peer-1")
        peer.last_seen = time.time() - 60.0     # 对端消失：信标停 60 秒，也没有统计/音频
        self.node._peer_seen.clear()
        deadline = time.time() + 12.0
        while time.time() < deadline and self.node.sender.sessions:
            time.sleep(0.2)
        self.assertEqual(self.node.sender.sessions, {},
                         "对端没了，后台循环必须自己把发送端停掉（不依赖面板）")
        self.assertTrue(self.node.status()["senders_blocked"], "而且要留下原因给面板显示")


class TestBackendAutoload(unittest.TestCase):
    """内置后端必须"谁先被 import 都不影响其它后端能加载"。

    现场（测试里稳定复现）：先跑过用 netmic 的用例之后，`_BACKENDS` 里只剩 netmic，
    老的 `_autoload()` 看到非空就直接返回 —— 于是 simulate 节点开 "null" 音源时报
    `unknown audio backend 'null' (have: netmic)`，表现是"什么都打不开、一点声音都没有"。
    """

    def test_a_lost_registration_is_repaired(self) -> None:
        """注册表被清空（模块早就 import 过、登记却丢了）时，下一次 backends() 必须补回来。

        真实现场：老代码用 "注册表非空 = 已经加载过" 当判据，于是一处先 import 了 netmic，
        其它后端就永远不加载 —— 开音源时报 unknown audio backend，一点声音都没有。
        """
        import ast
        import inspect

        from audiomixing.audio import base as audio_base

        # AST 判据（文档串里引用旧写法不算）：函数里不许出现 "if _BACKENDS: return"
        tree = ast.parse(inspect.getsource(audio_base._autoload))
        for node in ast.walk(tree):
            if not isinstance(node, ast.If):
                continue
            test = node.test
            bare_return = (len(node.body) == 1 and isinstance(node.body[0], ast.Return)
                           and node.body[0].value is None)
            if bare_return and isinstance(test, ast.Name) and test.id == "_BACKENDS":
                self.fail("不能拿「注册表非空」当「已经加载过」的判据（这就是那个 bug）")
        saved = dict(audio_base._BACKENDS)
        saved_flag = audio_base._AUTOLOADED
        try:
            audio_base._BACKENDS.clear()
            audio_base._AUTOLOADED = False
            names = set(audio_base.backends().keys())
        finally:
            # 原样恢复全局状态：这些后端类是全进程共用的，别给后面的用例留坑
            audio_base._BACKENDS.clear()
            audio_base._BACKENDS.update(saved)
            audio_base._AUTOLOADED = saved_flag
        for name in ("file", "netmic", "null", "wasapi"):
            self.assertIn(name, names, "%s 后端必须能自己补回来" % name)


class TestMonitorWindowReuse(unittest.TestCase):
    """★ 2026-10-26 用户现场「窗口无限开」：任务栏叠了十几个「Audio Mixing 监控」。

    根因是服务已就绪、但监控窗还没出现的那几秒里，多个双击实例都走到
    “没有窗口”这一步，各自执行 Edge --app。修法有两层：
      · 窗口识别改成按前缀找任意页面（监控/控制台/诊断），不再精确匹配标题；
      · 真正去开窗之前抢一把跨进程锁，第一个开，后面的只提窗、不再开。
    """

    def test_window_title_accepts_any_panel_page_but_not_browser_tabs(self) -> None:
        import audiomixing_launcher as launcher

        for title in ("Audio Mixing 监控", "Audio Mixing 控制台", "Audio Mixing 诊断",
                      "Audio Mixing 简洁", "Audio Mixing", "Audio Mixing 监控 - 个人",
                      # ★ 2.49.2：品牌改成「乐桥AUDIO MIXING」后，真实面板窗标题是这些，
                      #   必须同样识别（否则每次启动都会误判"监控窗没有出现"并弹框）。
                      "乐桥AUDIO MIXING · 局域网声音投射", "乐桥AUDIO MIXING 监控",
                      "乐桥AUDIO MIXING", "乐桥AUDIO MIXING 控制台 - 个人"):
            self.assertTrue(launcher._monitor_window_title(title), title)
        for title in ("Audio Mixing 监控 - Google Chrome",
                      "Audio Mixing 监控 - Microsoft Edge",
                      "Audio Mixing - Mozilla Firefox",
                      "乐桥AUDIO MIXING · 局域网声音投射 - Microsoft Edge",
                      "别的程序 Audio Mixing 监控", ""):
            self.assertFalse(launcher._monitor_window_title(title), title)

    def test_an_existing_window_is_raised_instead_of_opening_another(self) -> None:
        from unittest import mock

        import audiomixing_launcher as launcher

        with mock.patch.object(launcher, "_acquire_monitor_open_lock", return_value=1), \
                mock.patch.object(launcher, "_release_monitor_open_lock"), \
                mock.patch.object(launcher, "_panel_windows", return_value=[4242]), \
                mock.patch.object(launcher, "_raise_window") as raise_win, \
                mock.patch.object(launcher.subprocess, "Popen") as popen:
            launcher.open_monitor("http://127.0.0.1:17800")
        raise_win.assert_called_once_with(4242)
        popen.assert_not_called()

    def test_only_the_first_opener_launches_edge_and_later_ones_raise(self) -> None:
        from unittest import mock

        import audiomixing_launcher as launcher

        # 第一次检查：没有窗口 → 开；第二次检查：窗口已经在了 → 只提窗。
        with mock.patch.object(launcher, "_acquire_monitor_open_lock", return_value=1), \
                mock.patch.object(launcher, "_release_monitor_open_lock"), \
                mock.patch.object(launcher, "_panel_windows", side_effect=[[], [4242]]), \
                mock.patch.object(launcher, "_monitor_process_exists", return_value=False), \
                mock.patch.object(launcher, "_raise_window") as raise_win, \
                mock.patch.object(launcher, "_find_edge", return_value="msedge.exe"), \
                mock.patch.object(launcher, "_wait_for_monitor_window", return_value=True), \
                mock.patch.object(launcher.subprocess, "Popen") as popen:
            launcher.open_monitor("http://127.0.0.1:17800")
            launcher.open_monitor("http://127.0.0.1:17800")
        self.assertEqual(popen.call_count, 1, "同一个监控页只能拉起一次 Edge")
        raise_win.assert_called_once_with(4242)

    def test_startup_uses_native_webview_window_not_edge(self) -> None:
        """★ 2.59.13：有 WebView2 时走原生窗口，不再调用 Edge 应用窗；面板服务先于窗口创建。"""
        import os
        from unittest import mock

        import audiomixing_launcher as launcher

        order: list[str] = []
        fake_cfg = mock.Mock()
        fake_cfg.web_port = 17800
        fake_cfg.audio_port = 47831
        fake_cfg.discovery_port = 17830
        fake_cfg.autostart_method = "registry"
        fake_cfg.launch_at_login = False
        fake_node = mock.Mock()
        fake_node.config = fake_cfg
        fake_ui = mock.Mock()
        fake_ui.start.side_effect = lambda: (order.append("ui.start") or 17800)

        class FakeNativePanel:
            def __init__(self, *a, **k):
                order.append("panel.new")

            def create(self, page=""):
                order.append("panel.create")
                return True

            def run(self):
                order.append("panel.run")
                return True

            def close(self):
                order.append("panel.close")

            def set_tray_available(self, _v):
                pass

            def show(self, _page=""):
                pass

        fake_overlay = mock.Mock()

        def _overlay_start(_node):
            order.append("mini_overlay.start")
            return fake_overlay

        fake_tray = mock.Mock()
        fake_tray.run.return_value = True
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(launcher, "panel_allowed", return_value=True), \
                mock.patch.object(launcher, "_log"), \
                mock.patch.object(launcher, "open_monitor") as open_mon, \
                mock.patch("audiomixing.native_window.NativePanel", FakeNativePanel), \
                mock.patch("audiomixing.config.Config.load", return_value=fake_cfg), \
                mock.patch("audiomixing.ports.ensure_ports", return_value={}), \
                mock.patch("audiomixing.engine.AudioMixingNode", return_value=fake_node), \
                mock.patch("audiomixing.webui.WebUI", return_value=fake_ui), \
                mock.patch("audiomixing.mini_overlay.start", side_effect=_overlay_start), \
                mock.patch("audiomixing.tray.Tray", return_value=fake_tray), \
                mock.patch("audiomixing.tray.set_panel_opener"):
            rc = launcher.run_service()
        self.assertEqual(rc, 0)
        open_mon.assert_not_called()
        self.assertLess(order.index("ui.start"), order.index("panel.create"),
                        "面板服务一就绪才创建原生窗口")
        self.assertIn("panel.run", order)

    def test_a_loser_that_cannot_get_the_open_lock_never_opens_another_window(self) -> None:
        from unittest import mock

        import audiomixing_launcher as launcher

        with mock.patch.object(launcher, "_acquire_monitor_open_lock", return_value=0), \
                mock.patch.object(launcher, "_panel_windows", return_value=[]), \
                mock.patch.object(launcher.subprocess, "Popen") as popen:
            launcher.open_monitor("http://127.0.0.1:17800")
        popen.assert_not_called()

    def test_an_existing_monitor_process_blocks_a_second_window_even_if_title_is_unreadable(self) -> None:
        """★ 2026-10-26 真机兜底：Edge 版本可能把标题改成认不出的样子。

        只要已经有一个带 `panel-profile` 的 Edge 应用进程，就不许再开新窗。
        """
        from unittest import mock

        import audiomixing_launcher as launcher

        with mock.patch.object(launcher, "_acquire_monitor_open_lock", return_value=1), \
                mock.patch.object(launcher, "_release_monitor_open_lock"), \
                mock.patch.object(launcher, "_panel_windows", return_value=[]), \
                mock.patch.object(launcher, "_monitor_process_exists", return_value=True), \
                mock.patch.object(launcher.subprocess, "Popen") as popen:
            launcher.open_monitor("http://127.0.0.1:17800")
        popen.assert_not_called()

    def test_edge_launch_without_detectable_window_falls_back_to_browser_once(self) -> None:
        """★ 2.49.2：Edge 拉起了但窗口标题没认出来时，不再弹框让用户手动开。

        旧行为：只弹「监控窗没有自动出现」，用户每次启动都被拦一下。
        新行为：
          · 面板进程在（_monitor_process_exists=True）→ 按已打开处理，不弹框、不再开；
          · 进程不在 → 默认浏览器补一次；浏览器也失败才提示。
        """
        from unittest import mock

        import audiomixing_launcher as launcher

        with mock.patch.object(launcher, "_acquire_monitor_open_lock", return_value=1), \
                mock.patch.object(launcher, "_release_monitor_open_lock"), \
                mock.patch.object(launcher, "_panel_windows", return_value=[]), \
                mock.patch.object(launcher, "_monitor_process_exists", return_value=False), \
                mock.patch.object(launcher, "_find_edge", return_value="msedge.exe"), \
                mock.patch.object(launcher, "_wait_for_monitor_window", return_value=False), \
                mock.patch.object(launcher, "_message_box") as box, \
                mock.patch.object(launcher.subprocess, "Popen"), \
                mock.patch("webbrowser.open", return_value=True) as browser:
            launcher.open_monitor("http://127.0.0.1:17800")
        browser.assert_called_once_with("http://127.0.0.1:17800/?pane=monitor")
        box.assert_not_called()

    def test_a_running_panel_process_is_treated_as_opened_without_a_dialog(self) -> None:
        """★ 2.49.2：标题还没就绪但 Edge 面板进程已在 —— 不许弹框，也不许多开。"""
        from unittest import mock

        import audiomixing_launcher as launcher

        with mock.patch.object(launcher, "_acquire_monitor_open_lock", return_value=1), \
                mock.patch.object(launcher, "_release_monitor_open_lock"), \
                mock.patch.object(launcher, "_panel_windows", return_value=[]), \
                mock.patch.object(launcher, "_monitor_process_exists", return_value=True), \
                mock.patch.object(launcher, "_find_edge", return_value="msedge.exe"), \
                mock.patch.object(launcher, "_wait_for_monitor_window", return_value=False), \
                mock.patch.object(launcher, "_message_box") as box, \
                mock.patch.object(launcher.subprocess, "Popen") as popen, \
                mock.patch("webbrowser.open") as browser:
            launcher.open_monitor("http://127.0.0.1:17800")
        popen.assert_not_called()
        browser.assert_not_called()
        box.assert_not_called()

    def test_the_tray_double_click_uses_the_same_deduped_opener(self) -> None:
        """★ 2026-10-26 真机：托盘双击原来走 `_open_url`，绕过互斥体。

        这里钉住：托盘开监控必须调用启动器的 `open_monitor`，不能再自己开新窗。
        """
        from unittest import mock

        import audiomixing.tray as tray

        opener = mock.Mock()
        with mock.patch.object(tray, "_resolve_panel_opener", return_value=opener), \
                mock.patch.object(tray, "_open_url") as old_open:
            tray._open_panel("http://127.0.0.1:17800", "monitor")
        opener.assert_called_once_with("http://127.0.0.1:17800", "monitor")
        old_open.assert_not_called()

    def test_tray_menu_survives_overlay_ctypes_prototypes_and_context_event(self) -> None:
        """★ 2026-12-27 真机：右键托盘不出菜单。

        根因：mini_overlay 把共享的 user32.GetCursorPos.argtypes 改成 POINTER(自己的 POINT)，
        托盘的 _show_menu 用 byref(wintypes.POINT) 调时抛 ArgumentError、被 ctypes 回调吞掉。
        这里把两个模块的 _declare 按两种先后顺序各跑一遍，钉住取坐标/构建菜单都不再抛异常。
        """
        import ctypes
        import inspect
        from ctypes import wintypes

        from audiomixing import mini_overlay, tray

        class _Proxy:
            def __getattr__(self, name):
                real = ctypes.windll.user32
                if name == "TrackPopupMenu":
                    return lambda *a: 1
                if name == "SetForegroundWindow":
                    return lambda *a: 1
                if name == "PostMessageW":
                    return lambda *a: 1
                return getattr(real, name)

        for overlay_first in (False, True):
            if overlay_first:
                mw = mini_overlay._OverlayWindow(lambda: {})
                tr = tray.Tray("http://127.0.0.1:17800", on_quit=lambda: None)
                _ = mw
            else:
                tr = tray.Tray("http://127.0.0.1:17800", on_quit=lambda: None)
                mw = mini_overlay._OverlayWindow(lambda: {})
                _ = mw
            pt = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            tr.user32 = _Proxy()
            tr._show_menu(0)   # 旧代码在 mini_overlay 后声明时会在这里抛 ArgumentError
        # WndProc 的事件号兼容 WM_RBUTTONUP / WM_CONTEXTMENU，并取低 16 位
        src = inspect.getsource(tray.Tray._create_window)
        self.assertIn("int(lparam) & 0xFFFF", src)
        self.assertIn("WM_CONTEXTMENU", src)
        self.assertIn("PostMessageW(hwnd, WM_NULL, 0, 0)", inspect.getsource(tray.Tray._show_menu))

    def test_panel_url_maps_legacy_monitor_to_new_console_pane(self) -> None:
        """★ 2026-12-19：托盘/启动器的 monitor 入口必须指向新控制台的 ?pane=monitor，
        绝不能再拼出老的独立 /monitor 页面（用户截图里那种旧监控界面）。"""
        import audiomixing_launcher as launcher
        from audiomixing import tray

        for mod in (launcher, tray):
            self.assertEqual(mod._panel_url("http://127.0.0.1:17800", "monitor"),
                             "http://127.0.0.1:17800/?pane=monitor")
            self.assertEqual(mod._panel_url("http://127.0.0.1:17800", "diagnose"),
                             "http://127.0.0.1:17800/?pane=diagnose")
            self.assertEqual(mod._panel_url("http://127.0.0.1:17800", ""),
                             "http://127.0.0.1:17800/")
            self.assertEqual(mod._panel_url("http://127.0.0.1:17800/", "qr"),
                             "http://127.0.0.1:17800/?pane=qr")
            self.assertNotIn("/monitor", mod._panel_url("http://127.0.0.1:17800", "monitor"),
                             "不能再生成老的独立监控页地址")
        with mock.patch.object(launcher, "_acquire_monitor_open_lock", return_value=1), \
                mock.patch.object(launcher, "_release_monitor_open_lock"), \
                mock.patch.object(launcher, "_panel_windows", return_value=[]), \
                mock.patch.object(launcher, "_monitor_process_exists", return_value=False), \
                mock.patch.object(launcher, "_find_edge", return_value="msedge.exe"), \
                mock.patch.object(launcher, "_wait_for_monitor_window", return_value=True), \
                mock.patch.object(launcher.subprocess, "Popen") as popen:
            launcher.open_monitor("http://127.0.0.1:17800")
        argv = [str(a) for a in popen.call_args[0][0]]
        self.assertIn("--app=http://127.0.0.1:17800/?pane=monitor", argv,
                      "启动器拉起 Edge 时必须打开新控制台的监控页，而不是老监控页")

    def test_tray_fallback_never_opens_old_monitor_page(self) -> None:
        from unittest import mock

        from audiomixing import tray

        with mock.patch.object(tray, "_resolve_panel_opener", return_value=None), \
                mock.patch.object(tray, "_open_url") as open_url:
            tray._open_panel("http://127.0.0.1:17800", "monitor")
        open_url.assert_called_once_with("http://127.0.0.1:17800/?pane=monitor")

    def test_the_launcher_injects_its_opener_into_the_tray(self) -> None:
        """冻结包里 `import audiomixing_launcher` 不可靠，必须由启动器直接注入。"""
        from unittest import mock

        import audiomixing.tray as tray

        old = tray._PANEL_OPENER
        try:
            opener = mock.Mock()
            tray.set_panel_opener(opener)
            self.assertIs(tray._resolve_panel_opener(), opener)
        finally:
            tray.set_panel_opener(old)


class TestTakeOverOldVersion(unittest.TestCase):
    """「新版要把旧版关掉」——2026-10-14 用户明确提出的要求。

    真实现场：双击新版，旧版还在跑，新版只是把旧版的面板叫到前面就退出了
    （启动器原来就是这么写的：检测到有服务在跑就不再启动），于是用户测的
    始终是旧代码。这里钉住判据：比我们旧 → 接管（关掉它）；同版 / 更新 /
    读不到版本 → 让位，绝不乱杀 —— 杀错别人的程序比「没能接管」严重得多。
    """

    def test_an_older_version_is_taken_over(self) -> None:
        import audiomixing_launcher as launcher

        self.assertEqual(launcher.decide_takeover("1.12", "1.13"), launcher._TAKE_OVER)
        self.assertEqual(launcher.decide_takeover("1.9", "1.13"), launcher._TAKE_OVER)

    def test_same_or_newer_version_is_left_alone(self) -> None:
        import audiomixing_launcher as launcher

        self.assertEqual(launcher.decide_takeover("1.13", "1.13"), launcher._DEFER)
        self.assertEqual(launcher.decide_takeover("1.14", "1.13"), launcher._DEFER)
        self.assertEqual(launcher.decide_takeover("2.0", "1.13"), launcher._DEFER)

    def test_unreadable_versions_never_kill_anything(self) -> None:
        import audiomixing_launcher as launcher

        for running, mine in (("", "1.13"), ("1.13", ""), ("未知", "1.13"), (None, None)):
            self.assertEqual(launcher.decide_takeover(running, mine), launcher._DEFER,
                             "读不到版本时绝不能接管（杀错别人的程序更糟）")

    def test_version_text_is_parsed_out_of_the_status_line(self) -> None:
        import audiomixing_launcher as launcher

        self.assertEqual(launcher._parse_version("1.13"), (1, 13))
        self.assertEqual(launcher._parse_version("Audio Mixing v1.13 · exe"), (1, 13))
        self.assertEqual(launcher._parse_version("v1.10.2"), (1, 10, 2))
        self.assertEqual(launcher._parse_version(""), ())
        self.assertEqual(launcher._parse_version(None), ())

    def test_our_version_comes_from_the_package(self) -> None:
        """判据用的是产品自己的版本号，不是写死的常量 —— 版本号一涨它就跟着变。"""
        import audiomixing as pkg
        import audiomixing_launcher as launcher

        self.assertEqual(launcher._our_version(), pkg.__version__)
        self.assertTrue(launcher._parse_version(pkg.__version__))

    def test_build_forces_a_baseline_cpu_isa(self) -> None:
        """★ 2026-10-21 真机 0xc000001d：构建机 Ryzen 9800X3D 有 AVX-512，
        对方 Intel Core Ultra 5 125H 没有，zig 在**链接时**选了 AVX-512 的 memcpy，
        程序进 Python 之前就崩。只加 CFLAGS 不够，必须同时给 LDFLAGS；
        这里钉住构建环境，防止下次又交付一颗只有编译机能跑的 exe。
        """
        import importlib.util
        import pathlib
        import shutil

        root = pathlib.Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location(
            "build_nuitka_under_test", root / "tools" / "build_nuitka.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        env = module.build_env()
        try:
            for key in ("CFLAGS", "CXXFLAGS", "LDFLAGS"):
                self.assertIn("-mcpu=baseline", env[key], key)
            args = module.nuitka_args(onedir=True)
            self.assertIn("--zig", args)
            self.assertIn("--target-arch=x86_64", args)
        finally:
            shutil.rmtree(pathlib.Path(env["ZIG_GLOBAL_CACHE_DIR"]).parent,
                          ignore_errors=True)

    def test_the_port_owner_lookup_survives_gbk_output(self) -> None:
        """中文 Windows 上 netstat 输出是 GBK：只写 text=True 会按 UTF-8 解码并抛
        UnicodeDecodeError，被 except 吞掉就悄悄返回 0 —— 于是接管永远拿不到 PID、
        旧实例永远关不掉，新旧两个实例一起抢 17800（2026-10-14 实测现场）。
        这里用 GBK 字节的假 netstat 输出来钉住它。
        """
        import types as _types
        from unittest import mock

        import audiomixing_launcher as launcher

        gbk = ("\n活动连接\n\n  协议  本地地址          外部地址        状态            PID\n"
               "  TCP    0.0.0.0:17800          0.0.0.0:0              LISTENING       43268\n"
               ).encode("gbk")

        def fake_run(_args, **kwargs):
            # 真实 subprocess 的行为：没给 errors 就按 utf-8 严解码 → 抛异常
            if kwargs.get("errors") != "replace":
                raise UnicodeDecodeError("utf-8", gbk, 0, 1, "invalid start byte")
            return _types.SimpleNamespace(stdout=gbk.decode("utf-8", errors="replace"),
                                          stderr="")

        with mock.patch.object(launcher.subprocess, "run", side_effect=fake_run):
            self.assertEqual(launcher._port_owner(17800), 43268,
                             "必须能在 GBK 输出里认出监听端口的那一行")

    def test_build_only_packs_ui_files_and_current_apk_not_historical_apks(self) -> None:
        """★ 2.59.12：audiomixing/ui 里堆了几十个历史 APK（约 205MB），打包必须排除它们。

        改前：`--include-data-dir=audiomixing/ui=audiomixing/ui` 把全部旧 APK 塞进 payload，
        单文件每次启动解压 308MB、exe 从约 23MB 涨到 41MB；改后：ui 只带网页/脚本文件，
        手机 APK 只由 apk_args() 带当前版本这一份。
        """
        import importlib.util
        import pathlib

        import audiomixing as pkg

        root = pathlib.Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location(
            "build_nuitka_under_test", root / "tools" / "build_nuitka.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        args = module.nuitka_args(onedir=False)
        self.assertNotIn("--include-data-dir=audiomixing/ui=audiomixing/ui", args,
                         "不能再整目录包含 audiomixing/ui（会把历史 APK 全带进包）")
        ui_args = module.ui_data_args()
        self.assertTrue(any("audiomixing/ui/index.html" in a for a in ui_args),
                        "网页界面文件必须继续进包")
        self.assertFalse(any(a.lower().endswith(".apk") or ".apk=" in a.lower() for a in ui_args),
                         "历史 APK 不能由 ui 目录进包")
        apk_args = module.apk_args()
        self.assertEqual(len(apk_args), 1, "只编进当前这一份手机 APK")
        self.assertIn("AudioMixing-手机版-v%s.apk" % pkg.__phone_version__, apk_args[0])
        # ui 目录里的历史 APK 确实存在（以前正是它们把 payload 撑到 308MB）
        historical = list((root / "audiomixing" / "ui").glob("*.apk"))
        if len(historical) > 1:
            self.assertGreater(len(ui_args), 0)


class TestNativeWindowAndInstaller(unittest.TestCase):
    """★ 2.59.13：WebView2 原生窗口 + 当前用户安装包（运行不再往 TEMP 解压）。"""

    def test_native_panel_uses_webview2_and_persists_data_outside_temp(self) -> None:
        import os
        import tempfile
        from unittest import mock

        from audiomixing import native_window

        fake_wv = mock.MagicMock()
        fake_win = mock.MagicMock()
        fake_wv.create_window.return_value = fake_win
        loaded_callbacks = mock.MagicMock()
        closing_callbacks = mock.MagicMock()
        fake_win.events.loaded = loaded_callbacks
        fake_win.events.closing = closing_callbacks
        on_loaded = mock.Mock()
        with tempfile.TemporaryDirectory() as storage:
            panel = native_window.NativePanel(
                "http://127.0.0.1:17800", lambda a, p: a + "/?pane=" + p,
                title="乐桥AUDIO MIXING", on_loaded=on_loaded)
            with mock.patch.dict(sys.modules, {"webview": fake_wv}), \
                    mock.patch.object(native_window, "webview2_runtime_status",
                                      return_value=(True, "WebView2 test")), \
                    mock.patch.object(native_window.NativePanel, "_storage_dir",
                                      return_value=storage):
                self.assertTrue(panel.create("monitor"))
                self.assertTrue(panel.run())
        kwargs = fake_wv.create_window.call_args.kwargs
        self.assertEqual(kwargs["url"], "http://127.0.0.1:17800/?pane=monitor")
        self.assertEqual(fake_wv.create_window.call_args.args[0], "乐桥AUDIO MIXING")
        self.assertFalse(kwargs["confirm_close"])
        loaded_callbacks.__iadd__.assert_called_once()
        closing_callbacks.__iadd__.assert_called_once()
        start_kwargs = fake_wv.start.call_args.kwargs
        self.assertEqual(start_kwargs["gui"], "edgechromium")
        self.assertFalse(start_kwargs["private_mode"])
        self.assertEqual(start_kwargs["storage_path"], storage)
        self.assertFalse(start_kwargs["http_server"])
        self.assertFalse(start_kwargs["debug"])
        panel._on_loaded_event()
        panel._on_loaded_event()
        on_loaded.assert_called_once()

    def test_native_panel_refuses_ie_fallback_when_webview2_runtime_missing(self) -> None:
        """★ 2.59.18：缺 WebView2 Runtime/.NET 时 pywebview 会静默退 MSHTML；
        必须在 create/run 之前拦住返回 False，让启动器回退 Edge 应用模式。"""
        import sys
        from unittest import mock

        from audiomixing import native_window

        fake_wv = mock.MagicMock()
        panel = native_window.NativePanel("http://127.0.0.1:17800", lambda a, p: a)
        with mock.patch.dict(sys.modules, {"webview": fake_wv}), \
                mock.patch.object(native_window, "webview2_runtime_status",
                                  return_value=(False, "未检测到 Microsoft Edge WebView2 Runtime")):
            self.assertFalse(panel.create(""))
            fake_wv.create_window.assert_not_called()
            self.assertIn("WebView2", panel.last_error)
        self.assertEqual(native_window._version_tuple("86.0.622.0"), (86, 0, 622, 0))
        self.assertGreaterEqual(native_window._version_tuple("141.1.2.3"),
                                native_window.WEBVIEW2_MIN_VERSION)
        self.assertLess(native_window._version_tuple("85.9.9.9"),
                        native_window.WEBVIEW2_MIN_VERSION)

    def test_native_panel_close_button_hides_to_tray_and_tray_exit_really_closes(self) -> None:
        from unittest import mock

        from audiomixing import native_window

        panel = native_window.NativePanel("http://127.0.0.1:17800", lambda a, p: a)
        panel._window = mock.MagicMock()
        panel._tray_available = True
        timer = mock.MagicMock()
        with mock.patch.object(native_window.threading, "Timer", return_value=timer) as timer_cls:
            self.assertIs(panel._on_closing_event(), False, "有托盘时点 X 必须取消关闭")
        timer_cls.assert_called_once_with(0.02, panel.hide)
        timer.start.assert_called_once()
        self.assertFalse(panel._quitting)
        panel.close()
        panel._window.destroy.assert_called_once()
        self.assertIsNone(panel._on_closing_event(), "退出时允许真正关闭")

    def test_native_panel_without_tray_close_button_exits(self) -> None:
        from unittest import mock

        from audiomixing import native_window

        on_close = mock.Mock()
        panel = native_window.NativePanel("http://127.0.0.1:17800", lambda a, p: a,
                                          on_user_close=on_close)
        panel._window = mock.MagicMock()
        panel._tray_available = False
        self.assertIsNone(panel._on_closing_event())
        on_close.assert_called_once()
        self.assertTrue(panel._quitting)

    def test_native_panel_show_page_and_restore(self) -> None:
        from unittest import mock

        from audiomixing.native_window import NativePanel

        panel = NativePanel("http://127.0.0.1:17800",
                            lambda a, p: a + ("/?" + p if p else "/"))
        panel._window = mock.MagicMock()
        self.assertTrue(panel.show("monitor"))
        panel._window.load_url.assert_called_once_with("http://127.0.0.1:17800/?monitor")
        panel._window.show.assert_called_once()
        panel._window.restore.assert_called_once()
        panel.hide()
        panel._window.hide.assert_called_once()

    def test_native_panel_storage_follows_install_dir_so_uninstall_cleans_it(self) -> None:
        import os
        import tempfile
        from unittest import mock

        from audiomixing.native_window import NativePanel

        panel = NativePanel("http://127.0.0.1:17800", lambda a, p: a)
        with tempfile.TemporaryDirectory() as local:
            # ★ 2.59.14：安装位置可自定义，按“同目录有 uninstall.exe”判定为安装版。
            custom_dir = os.path.join(local, "D_drive_apps", "我的 AudioMix")
            installed_exe = os.path.join(custom_dir, "AudioMixing.exe")
            os.makedirs(custom_dir, exist_ok=True)
            with open(os.path.join(custom_dir, "uninstall.exe"), "wb") as fh:
                fh.write(b"stub")
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": local}), \
                    mock.patch.object(sys, "executable", installed_exe):
                storage = panel._storage_dir()
            self.assertEqual(storage, os.path.join(custom_dir, "webview-data"))
            self.assertTrue(os.path.isdir(storage))
            portable_dir = os.path.join(local, "Downloads")
            portable_exe = os.path.join(portable_dir, "AudioMixing.exe")
            os.makedirs(portable_dir, exist_ok=True)
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": local}), \
                    mock.patch.object(sys, "executable", portable_exe):
                portable = panel._storage_dir()
            self.assertEqual(portable, os.path.join(local, "Audio Mixing", "webview-data"))
            self.assertTrue(os.path.isdir(portable))

    def test_open_monitor_prefers_running_native_panel(self) -> None:
        from unittest import mock

        import audiomixing_launcher as launcher

        fake_panel = mock.Mock()
        with mock.patch.object(launcher, "_NATIVE_PANEL", fake_panel), \
                mock.patch.object(launcher.subprocess, "Popen") as popen:
            launcher.open_monitor("http://127.0.0.1:17800", page="monitor")
        fake_panel.show.assert_called_once_with("monitor")
        popen.assert_not_called()

    def test_build_packages_webview_runtime_and_user_installer(self) -> None:
        import importlib.util
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location(
            "build_nuitka_under_test2", root / "tools" / "build_nuitka.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        args = module.webview_args()
        self.assertIn("--include-module=clr", args)
        self.assertIn("--include-module=webview.platforms.winforms", args)
        self.assertIn("--include-module=webview.platforms.edgechromium", args)
        joined = "\n".join(args)
        for part in ("=webview/lib", "=webview/js",
                     "=pythonnet/runtime", "=clr_loader/ffi/dlls"):
            self.assertIn(part, joined)
        script = module.installer_script(
            "2.59.14", root / "dist_nuitka" / "demo.dist",
            root / "dist_nuitka" / "setup.exe", icon=root / "tools" / "audiomixing.ico")
        # ★ 2.59.14：中文界面 + 允许自定义安装目录 + 卸载可选删个人配置 + 清自启动
        self.assertIn('MUI_LANGUAGE "SimpChinese"', script)
        self.assertIn("!insertmacro MUI_PAGE_DIRECTORY", script)
        self.assertIn("!define MUI_WELCOMEPAGE_TITLE", script)
        self.assertIn("选择安装位置", script)
        self.assertIn('InstallDir "$LOCALAPPDATA\\Programs\\AudioMixing"', script)
        self.assertIn("InstallDirRegKey HKCU", script)
        self.assertIn("RequestExecutionLevel user", script)
        self.assertNotIn("no-user-change", script)
        self.assertIn("/DELETEUSERDATA", script)
        self.assertIn("/KEEPUSERDATA", script)
        self.assertIn('RMDir /r "$APPDATA\\AudioMixing"', script)
        self.assertIn("是否同时删除你的个人配置", script)
        self.assertIn('DeleteRegValue HKCU "Software\\Microsoft\\Windows\\CurrentVersion\\Run" "AudioMixing"',
                      script)
        self.assertIn("$SMSTARTUP\\AudioMixing.lnk", script)
        self.assertIn("AM_UNINSTALL_EXE", script)
        self.assertIn("audiomixing-stop.ps1", script)
        self.assertIn("Get-CimInstance Win32_Process", script)
        self.assertIn("ExecutionPolicy Bypass", script)
        self.assertLess(script.index("un_do_keep:"), script.index('RMDir /r "$APPDATA\\AudioMixing"'))
        # ★ 2.59.17：安装器把自身复制进 版本管理，并清掉旧版本安装包（只留当前最高版本）
        self.assertIn('CreateDirectory "$INSTDIR\\版本管理"', script)
        self.assertIn('Delete "$INSTDIR\\版本管理\\AudioMixing-v*-安装版.exe"', script)
        self.assertIn('CopyFiles /SILENT "$EXEPATH" "$INSTDIR\\版本管理"', script)
        self.assertIn('${GetFileName} "$EXEPATH" $3', script)
        self.assertIn('Rename "$INSTDIR\\版本管理\\$3" "$2"', script)
        self.assertIn("AudioMixing-v2.59.14-安装版.exe", script)
        self.assertLess(script.index('Delete "$INSTDIR\\版本管理'),
                        script.index('CopyFiles /SILENT "$EXEPATH"'), "必须先清旧包再复制当前包")
        # ★ 2.59.19：安装器区分首次安装 / 更新安装，欢迎页/完成页两套文案 + 写一次性 marker
        self.assertIn("Function DetectInstallMode", script)
        self.assertIn('IfFileExists "$INSTDIR\\AudioMixing.exe" am_mode_update', script)
        # ★ 2.59.20：有旧安装记录（即使这次改选了新目录）也统一按更新安装判定
        self.assertIn('ReadRegStr $R0 HKCU "Software\\Audio Mixing Project\\Audio Mixing" "InstallDir"', script)
        self.assertIn('ReadRegStr $OldVer HKCU "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Audio Mixing" "DisplayVersion"', script)
        finish = script[script.index("Function FinishCreate"):script.index("Function FinishLeave")]
        self.assertTrue(finish.index("Call DetectInstallMode") < finish.index("nsDialogs::Create"),
                        "完成页文案前必须按最终安装目录重新判定首次/更新")
        self.assertIn("更新 乐桥AUDIO MIXING", script)
        self.assertIn("本次是更新安装到 v2.59.14", script)
        self.assertIn("首次安装到你的电脑", script)
        self.assertIn("更新完成", script)
        self.assertIn("已从 $OldVerText 更新到 v2.59.14", script)
        self.assertIn("首次安装完成", script)
        self.assertIn('WriteINIStr "$INSTDIR\\install_state.ini" "install" "mode" "update"', script)
        self.assertIn('WriteINIStr "$INSTDIR\\install_state.ini" "install" "mode" "first"', script)
        self.assertIn('WriteINIStr "$INSTDIR\\install_state.ini" "install" "previous_version" "$OldVer"', script)
        self.assertEqual(module.installer_final_path("2.59.14").name,
                         "AudioMixing-v2.59.14-安装版.exe")

    def test_install_state_marker_reads_first_update_and_consumes_once(self) -> None:
        import os
        import tempfile

        from audiomixing import uninstall

        with tempfile.TemporaryDirectory() as base:
            exe = os.path.join(base, "AudioMixing.exe")
            with open(exe, "wb") as fh:
                fh.write(b"MZ")
            marker = os.path.join(base, "install_state.ini")
            # NSIS Unicode 写出的 UTF-16LE BOM
            text = "[install]\r\nmode=update\r\nprevious_version=2.59.18\r\nversion=2.59.19\r\n"
            with open(marker, "wb") as fh:
                fh.write(b"\xff\xfe" + text.encode("utf-16-le"))
            got = uninstall.read_install_state(exe)
            self.assertEqual(got["mode"], "update")
            self.assertEqual(got["previous_version"], "2.59.18")
            self.assertEqual(got["version"], "2.59.19")
            consumed = uninstall.consume_install_state(exe)
            self.assertEqual(consumed["mode"], "update")
            self.assertFalse(os.path.exists(marker), "标记只消费一次")
            self.assertEqual(uninstall.consume_install_state(exe), {})
            # 首次安装 UTF-8
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("[install]\nmode=first\nprevious_version=\nversion=2.59.19\n")
            first = uninstall.consume_install_state(exe)
            self.assertEqual(first["mode"], "first")
            self.assertEqual(first["previous_version"], "")
            # 损坏/未知模式必须拒绝
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("mode=weird\n")
            self.assertEqual(uninstall.read_install_state(exe), {})
            self.assertTrue(os.path.exists(marker), "无效标记不删除也可安全忽略")

    def test_webui_consumes_install_state_and_exposes_first_update_message(self) -> None:
        import os
        import pathlib
        import tempfile
        from types import SimpleNamespace
        from unittest import mock

        from audiomixing import __version__
        from audiomixing.webui import AudioMixingApi
        Path = pathlib.Path

        with tempfile.TemporaryDirectory() as base:
            exe = os.path.join(base, "AudioMixing.exe")
            with open(exe, "wb") as fh:
                fh.write(b"MZ")
            marker = os.path.join(base, "install_state.ini")
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("[install]\nmode=update\nprevious_version=2.59.18\nversion=2.59.19\n")
            fake_node = mock.Mock()
            fake_node.config = SimpleNamespace(_pending_ports=None)
            with mock.patch.object(AudioMixingApi, "_is_frozen", return_value=True), \
                    mock.patch.object(AudioMixingApi, "_frozen_exe_path", return_value=Path(exe)):
                api = AudioMixingApi(fake_node, restart_argv=[])
                info = api.build_info()
            self.assertEqual(info["install"]["mode"], "update")
            self.assertIn("更新安装完成", info["install"]["message"])
            self.assertIn("v2.59.18", info["install"]["message"])
            self.assertIn("v%s" % __version__, info["install"]["message"])
            self.assertEqual(api.build_info()["install"], {},
                             "安装方式提示只随第一次状态返回，刷新页面不重复弹")
            self.assertFalse(os.path.exists(marker), "程序启动读取后标记被消费，不重复提示")
            # 第二次启动：没有 marker，不再提示
            with mock.patch.object(AudioMixingApi, "_is_frozen", return_value=True), \
                    mock.patch.object(AudioMixingApi, "_frozen_exe_path", return_value=Path(exe)):
                api2 = AudioMixingApi(fake_node, restart_argv=[])
                info2 = api2.build_info()
            self.assertEqual(info2["install"], {})
            os.makedirs(base, exist_ok=True)
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write("[install]\nmode=first\nprevious_version=\nversion=2.59.19\n")
            with mock.patch.object(AudioMixingApi, "_is_frozen", return_value=True), \
                    mock.patch.object(AudioMixingApi, "_frozen_exe_path", return_value=Path(exe)):
                api3 = AudioMixingApi(fake_node, restart_argv=[])
                info3 = api3.build_info()
            self.assertEqual(info3["install"]["mode"], "first")
            self.assertIn("首次安装完成", info3["install"]["message"])

    def test_uninstall_helper_checks_installed_copy_and_launches_with_choice(self) -> None:
        import os
        import tempfile
        from unittest import mock

        from audiomixing import uninstall

        with tempfile.TemporaryDirectory() as base:
            inst = os.path.join(base, "自定义目录")
            os.makedirs(inst)
            exe = os.path.join(inst, "AudioMixing.exe")
            with open(exe, "wb") as fh:
                fh.write(b"x" * 16)
            self.assertFalse(uninstall.installer_status(exe, base)["available"],
                             "没有 uninstall.exe 不能当安装版")
            with open(os.path.join(inst, "uninstall.exe"), "wb") as fh:
                fh.write(b"y" * 32)
            info = uninstall.installer_status(exe, base)
            self.assertTrue(info["available"])
            self.assertEqual(info["uninstaller"], os.path.join(inst, "uninstall.exe"))
            self.assertGreater(info["config_bytes"], 0)
            self.assertFalse(uninstall.installer_status("", base)["available"])
            with mock.patch.object(uninstall.subprocess, "Popen") as popen:
                uninstall.spawn_uninstaller_after_exit(
                    info["uninstaller"], delete_config=True, pid=4321)
                arg = popen.call_args[0][0]
                script = arg[-1]
                self.assertIn("/DELETEUSERDATA", script)
                self.assertIn("4321", script)
                self.assertIn("Start-Process", script)
            with mock.patch.object(uninstall.subprocess, "Popen") as popen:
                uninstall.spawn_uninstaller_after_exit(
                    info["uninstaller"], delete_config=False, pid=4321)
                self.assertIn("/KEEPUSERDATA", popen.call_args[0][0][-1])

    def test_uninstall_api_is_local_only_and_passes_delete_config_choice(self) -> None:
        import os
        from types import SimpleNamespace
        from unittest import mock

        from audiomixing.webui import AudioMixingApi

        fake_node = mock.Mock()
        fake_node.config = SimpleNamespace(_pending_ports=None)
        api = AudioMixingApi(fake_node, restart_argv=[])
        info = {"available": True, "uninstaller": r"C:\Apps\AudioMixing\uninstall.exe",
                "install_dir": r"C:\Apps\AudioMixing", "config_dir": r"C:\Users\x\AppData\Roaming\AudioMixing",
                "config_bytes": 4096, "error": ""}
        with mock.patch.object(api, "uninstall_info", return_value=info), \
                mock.patch("audiomixing.uninstall.spawn_uninstaller_after_exit") as spawn, \
                mock.patch.object(api, "_schedule_uninstall_exit") as sched:
            result = api.uninstall({"delete_config": True})
        self.assertTrue(result["ok"])
        spawn.assert_called_once_with(info["uninstaller"], delete_config=True, pid=os.getpid())
        sched.assert_called_once()
        # 非安装版必须明确拒绝，不启动卸载器
        api._uninstall_started = False
        bad = {"available": False, "uninstaller": "", "install_dir": "", "config_dir": "",
               "config_bytes": 0, "error": "当前不是安装版"}
        with mock.patch.object(api, "uninstall_info", return_value=bad), \
                mock.patch("audiomixing.uninstall.spawn_uninstaller_after_exit") as spawn2:
            denied = api.uninstall({})
        self.assertFalse(denied["ok"])
        self.assertIn("不是安装版", denied["error"])
        spawn2.assert_not_called()

    def test_settings_page_has_uninstall_widget_and_api_routes(self) -> None:
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        html = (root / "audiomixing" / "ui" / "index.html").read_text(encoding="utf-8")
        webui = (root / "audiomixing" / "webui.py").read_text(encoding="utf-8")
        self.assertIn('id="settingsUninstall"', html)
        self.assertIn('id="uninstallDeleteConfig"', html)
        self.assertIn("function doUninstall()", html)
        self.assertIn("api('/api/uninstall'", html)
        self.assertIn("loadUninstallInfo();", html)
        self.assertIn('path == "/api/uninstall"', webui)
        self.assertIn('elif path == "/api/uninstall":', webui)


class TestUsageNoticeAndSupport(unittest.TestCase):
    """★ 2.59.15：使用须知（PC+Android）与电脑端 48H 支持作者。"""

    def _temp_home(self):
        tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict(os.environ, {"AUDIOMIXING_HOME": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(tmp.cleanup)
        return pathlib.Path(tmp.name)

    def test_notice_state_is_separate_from_config_and_accepts_once(self) -> None:
        from audiomixing import usernotice

        home = self._temp_home()
        self.assertFalse(usernotice.notice_accepted())
        self.assertFalse((home / "config.json").exists())
        usernotice.accept_notice()
        self.assertTrue(usernotice.notice_accepted())
        self.assertTrue((home / "ui_state.json").is_file())
        self.assertFalse((home / "config.json").exists(), "须知状态不能污染 config.json")

    def test_support_entry_only_after_48h_actual_seconds_and_prompt_only_once(self) -> None:
        from audiomixing import usernotice

        self._temp_home()
        self.assertFalse(usernotice.support_status()["entry_visible"])
        self.assertFalse(usernotice.support_status()["popup_pending"])
        usernotice.add_support_seconds(usernotice.SUPPORT_THRESHOLD_SECONDS - 1)
        self.assertFalse(usernotice.support_status()["entry_visible"])
        usernotice.add_support_seconds(1)
        st = usernotice.support_status()
        self.assertTrue(st["entry_visible"])
        self.assertTrue(st["popup_pending"])
        self.assertFalse(st["prompt_shown"])
        usernotice.mark_support_prompt_shown()
        st = usernotice.support_status()
        self.assertTrue(st["entry_visible"])
        self.assertFalse(st["popup_pending"], "只弹一次：标记后永不再弹")
        self.assertTrue(st["prompt_shown"])
        usernotice.add_support_seconds(3600)
        self.assertFalse(usernotice.support_status()["popup_pending"])

    def test_notice_and_support_api_local_behavior(self) -> None:
        from audiomixing import usernotice
        from audiomixing.webui import AudioMixingApi

        self._temp_home()
        fake_node = mock.Mock()
        fake_node.config = types.SimpleNamespace(_pending_ports=None)
        api = AudioMixingApi(fake_node, restart_argv=None)
        self.assertFalse(api.notice_state()["accepted"])
        api.accept_notice()
        self.assertTrue(api.notice_state()["accepted"])
        self.assertFalse(api.support_state()["entry_visible"])
        usernotice.add_support_seconds(usernotice.SUPPORT_THRESHOLD_SECONDS)
        self.assertTrue(api.support_state()["popup_pending"])
        api.mark_support_prompt_shown()
        self.assertFalse(api.support_state()["popup_pending"])
        denied = api.decline_notice()
        self.assertFalse(denied["ok"], "没有退出回调的自检/单测环境不能真的结束进程")

    def test_first_run_overlay_and_full_notice_are_wired_on_pc(self) -> None:
        html = (ROOT / "audiomixing" / "ui" / "index.html").read_text(encoding="utf-8")
        webui = (ROOT / "audiomixing" / "webui.py").read_text(encoding="utf-8")
        for needle in (
            'id="firstRunNoticeMask"', 'id="firstRunAgreeBtn"', 'id="firstRunDeclineBtn"',
            "我已阅读并同意", "不同意退出", "本软件完全免费，任何收费渠道均属盗版",
            "1012968310", "HAOP2922@GMAIL.COM", "https://github.com/haop2922-ai/AudioMixing",
            'id="settingsNotice"', 'id="settingsSupport"', 'id="supportPopupMask"',
            "你已经用了48小时了，设置最底下有一个支持作者。求求你了。就弹一次，下次不弹了。",
            "/api/notice/accept", "/api/notice/decline", "/api/support/prompt-shown",
            'src="/support/alipay.jpg"', 'src="/support/wechat.jpg"',
            # ★ 2.59.17：版本号连点 3 次显示支持作者（测试后门，不影响 48H 正常逻辑）
            "onVersionNumberClick", "openSupportBackdoor", "versionClickCount",
            "bindVersionNumberBackdoor", 'id="versionTag"', 'id="verline"',
            "supportBackdoorVisible",
        ):
            self.assertIn(needle, html, "缺少前端元素/文案: " + needle)
        for needle in ("/api/notice", "/api/support", "/api/notice/accept",
                       "/api/notice/decline", "/api/support/prompt-shown", "support_image"):
            self.assertIn(needle, webui)
        # 赞助入口在设置页最底部、默认折叠且初始隐藏，弹窗只放「知道了」。
        self.assertGreater(html.index('id="settingsSupport"'), html.index('id="settingsNotice"'))
        self.assertGreater(html.index('id="settingsSupport"'), html.index('data-card="logs"'))
        self.assertIn('id="supportBox" style="display:none', html)
        self.assertIn('<section class="card set-sec" id="settingsNotice"', html)
        self.assertIn('<section class="card set-sec" id="settingsSupport"', html,
                      "设置页卡片不能用 .full（简洁档 html:not(.fullui) .full 会整块隐藏）")
        self.assertIn('id="settingsSupport" data-card="support" data-pane="ver" style="display:none"', html)
        # 只做 PC 端赞助：手机网页/安卓不出现相关入口（手机 HTML 不在 PC 网页目录里放赞助文案）。
        # ★ 2.59.16：换成固定 1 元收款码（支付宝 ¥1.00 + 微信赞赏码），防止误付/黑产。
        for name in ("support-alipay.jpg", "support-wechat.jpg"):
            self.assertTrue((ROOT / "audiomixing" / "ui" / name).is_file())
        self.assertEqual(
            hashlib.sha256((ROOT / "audiomixing" / "ui" / "support-alipay.jpg").read_bytes()).hexdigest().upper(),
            "2EE6C0AAE12A191C804122A1005353F5673BFAAFF37109C5B3061A5FDBF6A81B")
        self.assertEqual(
            hashlib.sha256((ROOT / "audiomixing" / "ui" / "support-wechat.jpg").read_bytes()).hexdigest().upper(),
            "153883FEFAE7B4BA71392C8DE3AEF72958D8C5045382737320F13A10B61654CD")
        self.assertIn("每个收款码仅收 1 元", html)
        self.assertIn("#supportPopupMask .notice-box{background:#000", html,
                      "支持作者弹窗底色必须是不透底纯黑，不能沿用半透明 --card")
        spec = importlib.util.spec_from_file_location(
            "am_build_nuitka_notice_test", ROOT / "tools" / "build_nuitka.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        args_text = "\n".join(mod.ui_data_args())
        self.assertIn("audiomixing/ui/support-alipay.jpg", args_text)
        self.assertIn("audiomixing/ui/support-wechat.jpg", args_text)

    def test_launcher_and_cli_start_and_stop_usage_tracker(self) -> None:
        launcher = (ROOT / "audiomixing_launcher.py").read_text(encoding="utf-8")
        cli = (ROOT / "audiomixing" / "cli.py").read_text(encoding="utf-8")
        self.assertIn("UsageTracker()", launcher)
        self.assertIn("usage_tracker.stop()", launcher)
        self.assertIn("UsageTracker()", cli)
        self.assertIn("usage_tracker.stop()", cli)

    def test_webview_selftest_entry_is_wired_without_touching_single_instance(self) -> None:
        import ast
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent
        src = (root / "audiomixing_launcher.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        main_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        main_src = ast.get_source_segment(src, main_fn) or ""
        self.assertIn("--webview-selftest", main_src)
        self.assertLess(main_src.index("--webview-selftest"), main_src.index("return _main(argv)"),
                        "自检必须在普通启动/单实例接管之前拦截")


class TestTrayOpensAWindow(unittest.TestCase):
    """双击右下角托盘图标，必须开出「应用窗口」，不是默认浏览器里的网页版。

    现场（2026-10-14）：tray.py 里写的是 ``from wavelink_launcher import _find_edge``，
    而模块早改名成 audiomixing_launcher —— 那个 import 必然失败、异常又被吞掉，
    于是 edge 恒为空、每次都 webbrowser.open。用户看到的是「网页版」，
    任务栏里也不是那个应用窗。这两条测试钉住"必须走 Edge 应用模式"。
    """

    def test_no_leftover_import_of_the_old_module_name(self) -> None:
        """改名事故的遗留：不许再 import 旧模块名（docstring 里提到它没关系）。"""
        import ast
        import inspect

        from audiomixing import tray

        for node in ast.walk(ast.parse(inspect.getsource(tray))):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn("wavelink", alias.name.split(".")[0].lower())
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn("wavelink", node.module.split(".")[0].lower())
        self.assertTrue(callable(getattr(tray, "_find_edge", None)), "要能自己找到 Edge")

    def test_it_uses_edge_app_mode_when_edge_exists(self) -> None:
        from unittest import mock

        from audiomixing import tray

        with mock.patch.object(tray, "_find_edge", return_value=r"C:\fake\msedge.exe"), \
                mock.patch.object(tray, "_panel_windows", return_value=[]), \
                mock.patch.object(tray.subprocess, "Popen") as popen:
            tray._open_url("http://127.0.0.1:17800/monitor")
        popen.assert_called_once()
        argv = [str(a) for a in popen.call_args[0][0]]
        self.assertTrue(any(a.startswith("--app=") for a in argv),
                        "必须是 --app= 的应用模式（没有地址栏，才是那个窗口）")
        self.assertTrue(any(a.startswith("--user-data-dir=") for a in argv))

    def test_it_falls_back_to_the_browser_when_edge_is_missing(self) -> None:
        import sys
        from unittest import mock

        from audiomixing import tray

        fake_browser = mock.Mock()
        with mock.patch.object(tray, "_find_edge", return_value=""), \
                mock.patch.object(tray, "_panel_windows", return_value=[]), \
                mock.patch.object(tray.subprocess, "Popen") as popen, \
                mock.patch.dict(sys.modules, {"webbrowser": fake_browser}):
            tray._open_url("http://127.0.0.1:17800/monitor")
        popen.assert_not_called()
        fake_browser.open.assert_called_once()


class TestTrayKnowsTheRealExe(unittest.TestCase):
    """托盘那两处「当前程序是谁」必须按 Nuitka onefile 的真实形态算。

    自检现场（2026-10-15）：查防火墙规则绑定的程序路径，发现托盘菜单「放行防火墙」
    写出来的规则绑在 ``...\\Temp\\onefile_<pid>_<随机串>\\audiomixing_launcher.py`` ——
    一个**每次运行都不同**的临时路径，等于什么都没放行：用户点完按钮，诊断报告
    还是写「规则没有覆盖当前路径」，手机照样连不上。同一个判断还让托盘图标退化成
    系统默认图标（取不到 exe 自带的那一个）。
    """

    @staticmethod
    def _fake_onefile(tmp: str, exe: pathlib.Path, ghost_dir: str = "") -> types.SimpleNamespace:
        return types.SimpleNamespace(
            original_argv0=str(exe),
            containing_dir=(ghost_dir or str(pathlib.Path(tmp) / "onefile_tmp")),
            onefile=True, standalone=True)

    def test_the_real_exe_is_the_one_the_user_launched(self) -> None:
        from audiomixing import tray

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v9.9.exe"
            exe.write_bytes(b"fake")
            tray.__compiled__ = self._fake_onefile(tmp, exe)
            try:
                self.assertEqual(tray._real_exe(), str(exe))
            finally:
                del tray.__compiled__

    def test_source_runs_still_point_at_the_launcher_script(self) -> None:
        """源码运行没有 __compiled__：只能是入口 .py，不能是临时目录里的东西。"""
        from audiomixing import tray

        self.assertFalse(getattr(tray, "__compiled__", None))
        path = tray._real_exe()
        self.assertTrue(os.path.isfile(path))
        self.assertNotIn("onefile_", path)
        self.assertTrue(path.lower().endswith("audiomixing_launcher.py"))

    def test_the_firewall_script_targets_the_real_exe_not_a_temp_dir(self) -> None:
        """这条是缺陷回归：写进批处理的路径必须是真 exe，不许出现解包临时目录。"""
        from unittest import mock

        from audiomixing import tray

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v9.9.exe"
            exe.write_bytes(b"fake")
            tray.__compiled__ = self._fake_onefile(tmp, exe)
            try:
                # 千万不要真的弹 UAC：ShellExecuteW 换成空实现
                with mock.patch.object(tray, "_runtime_state_dir", return_value=tmp), \
                        mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW",
                                         return_value=42):
                    path = tray.add_firewall_rules()
                    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
            finally:
                del tray.__compiled__
        self.assertIn(str(exe), text, "规则必须绑在用户双击的那颗 exe 上")
        self.assertNotIn("onefile_", text, "临时解包目录不许出现在规则里")
        self.assertIn("protocol=TCP", text)
        self.assertIn("protocol=UDP", text)


class TestAutoListenRevoke(unittest.TestCase):
    """④':对端停了「送声音」→ 本机替它自动打开的那条收听要收回来。

    用户真机反馈（2026-10-15）：「手机 WiFi 送声音关闭后，电脑听的选项不会自动关。」
    边界同样重要：只撤**我们替他建的**那条；用户自己建的收听不能被动。
    """

    @staticmethod
    def _node():
        return AudioMixingNode(_config_stub("本机", "node-self"), audio_port=free_udp_port(),
                            discovery_port=free_udp_port(), simulate=True)

    def test_it_takes_back_the_route_we_opened(self) -> None:
        node = self._node()
        node.config.smart_link = ["node-phone"]    # ★ 第 6 条：先开智连，它才会自动开门
        node._grant_listen_request("node-phone", "手机", "192.168.1.9")
        self.assertTrue(any(str(r.get("auto")) == "True" or r.get("auto") for r in node.routes),
                        "先确认自动收听真的开过")
        node._revoke_auto_listen("node-phone")
        self.assertEqual([r for r in node.routes
                          if "node-phone" in [str(t) for t in r.get("from") or []]], [],
                         "对端停了，替它开的那条收听要收回去")

    def test_a_route_the_user_made_is_never_touched(self) -> None:
        """用户自己建的收听不算"我们替他开的"，撤销时必须原样留着。"""
        node = self._node()
        own = {"id": "my-route", "from": ["node-phone"], "to": [node.node_id], "gain": 1.0,
               "mute": False, "codec": node.config.codec, "source_device": "",
               "sink_device": "", "label": "我手动建的"}
        node.set_routes([own])
        node._grant_listen_request("node-phone", "手机", "192.168.1.9")   # 只记一笔（created=False）
        node._revoke_auto_listen("node-phone")
        self.assertEqual([str(r.get("id")) for r in node.routes], ["my-route"])


class TestBluetoothRequest(unittest.TestCase):
    """④ 的电脑端：手机点了「走蓝牙」之后，**由电脑**去连它。

    用户原话（2026-10-15）：「手机确认走蓝牙后应当由电脑发送蓝牙请求并配对互相连接。」
    他能做到的是"连接"（打开 A2DP sink）；"配对"Windows 不给普通程序 API，所以
    没配对过的设备必须如实回报 no_device，而不是假装成功。
    """

    @staticmethod
    def _node():
        return AudioMixingNode(_config_stub("本机", "node-bt"), audio_port=free_udp_port(),
                            discovery_port=free_udp_port(), simulate=True)

    def test_connect_by_name_finds_the_paired_phone(self) -> None:
        from unittest import mock

        from audiomixing import bluetooth as bt

        device = {"id": "\\\\?\\BTHENUM#dev#SNK", "name": "瘾控", "link": "off"}
        with mock.patch.object(bt, "list_devices_cached", return_value=[device]), \
                mock.patch.object(bt, "connect", return_value={"ok": True, "state": "Opened"}) as conn:
            result = bt.connect_by_name("瘾控")
        self.assertTrue(result["ok"])
        conn.assert_called_once_with(device["id"])

    def test_connect_by_name_does_not_reconnect_what_is_already_up(self) -> None:
        from unittest import mock

        from audiomixing import bluetooth as bt

        device = {"id": "x\\SNK", "name": "瘾控", "link": "waiting"}
        with mock.patch.object(bt, "list_devices_cached", return_value=[device]), \
                mock.patch.object(bt, "connect") as conn:
            result = bt.connect_by_name("瘾控")
        self.assertEqual(result["state"], "already")
        conn.assert_not_called()

    def test_connect_by_name_is_honest_when_the_phone_was_never_paired(self) -> None:
        """没配对过就要说清楚 —— 假成功比失败更害人（用户会一直等声音）。"""
        from unittest import mock

        from audiomixing import bluetooth as bt

        with mock.patch.object(bt, "list_devices_cached", return_value=[]):
            result = bt.connect_by_name("瘾控")
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "no_device")
        self.assertIn("配对", result["error"])

    def test_a_phone_asking_for_bluetooth_makes_the_pc_connect_once(self) -> None:
        from unittest import mock

        import audiomixing.bluetooth as bt

        node = self._node()
        with mock.patch.object(bt, "connect_by_name",
                               return_value={"ok": True, "state": "Opened", "device": "瘾控"}) as fn:
            node._request_bluetooth("node-phone", "瘾控")
            for _ in range(60):                      # 后台线程：最多等 3 秒
                reqs = node.bluetooth_requests()
                if reqs and reqs[0].get("state") != "connecting":
                    break
                time.sleep(0.05)
            node._request_bluetooth("node-phone", "瘾控")      # 30 秒内第二次：必须被节流
            time.sleep(0.2)
        self.assertEqual(fn.call_count, 1, "同一台 30 秒内只许去连一次（否则会把链路顶掉）")
        self.assertTrue(node.bluetooth_requests()[0].get("ok"))

    def test_the_diagnosis_report_has_a_bluetooth_section(self) -> None:
        """蓝牙这一路一直定位不了，就是因为报告里**根本没有它的状态**（2026-10-15 补上）。"""
        from unittest import mock

        import audiomixing.bluetooth as bt

        from audiomixing.webui import AudioMixingApi

        node = self._node()
        device = {"id": "x\\SNK", "name": "瘾控", "link": "waiting", "state": "Opened",
                  "held": True, "endpoint": False, "hfp": False}
        with mock.patch.object(bt, "cached_devices", return_value=[device]):
            text = AudioMixingApi(node).diagnose()["text"]
        self.assertIn("蓝牙（手机的声音经蓝牙进电脑", text)
        self.assertIn("手机已连接，但媒体音频未到", text)
        self.assertNotIn("电脑已就绪", text, "文案砍掉后半句（用户：「然后『手机未连接』」）")
        self.assertIn("瘾控", text)


class TestBluetoothAddress(unittest.TestCase):
    """★ 2026-10-16 新增：蓝牙方块上要标「蓝牙地址」（用户：「最好还能标记蓝牙地址」）。

    地址就在 Windows 的设备实例 ID 里；下面这个形状是实机抄下来的（真机名不写进来）。
    解析结果与 Windows 自己的 DEVPKEY_Bluetooth_DeviceAddress 一致 —— 实机核对过。
    """

    def test_endpoint_state_prefers_the_a2dp_endpoint_and_accepts_any_case(self) -> None:
        """★ 2026-10-26 用户真机：手机蓝牙已经出声，面板还报「媒体音频未到」。

        根因之一是只扫 Capture、要求名字里必须有 "A2DP SNK"，而且比较大小写敏感。
        这里钉住：优先用 A2DP/SNK 端点；名字归一化后大小写/空格不影响匹配。
        """
        from unittest import mock

        from audiomixing import bluetooth as bt

        self.assertEqual(bt._norm_device_text("  Phone   A "), "phonea")
        fake = [{"flow": "Capture", "name": "PHONE A A2DP SNK",
                 "state": 1, "active": True, "bluetooth": True}]
        with mock.patch.object(bt, "mmdevice_endpoints", return_value=fake) as fn:
            self.assertTrue(bt._endpoint_state_from_registry("Phone A"))
            fn.assert_called_once_with("Phone A")

    def test_a_non_a2dp_endpoint_is_only_a_fallback(self) -> None:
        """找不到 A2DP/SNK 名字时退回任何含设备名的端点；有 A2DP 时以它为准。"""
        from unittest import mock

        from audiomixing import bluetooth as bt

        # 只有 HFP 端点、且未激活 → False（至少证明"找到了，但没声音"）。
        fake = [{"flow": "Capture", "name": "Phone A Hands-Free",
                 "state": 8, "active": False, "bluetooth": False}]
        with mock.patch.object(bt, "mmdevice_endpoints", return_value=fake):
            self.assertFalse(bt._endpoint_state_from_registry("Phone A"))

        # A2DP 端点 active，HFP 未激活 → True（以 A2DP 为准）。
        fake.append({"flow": "Capture", "name": "Phone A A2DP SNK",
                     "state": 1, "active": True, "bluetooth": True})
        with mock.patch.object(bt, "mmdevice_endpoints", return_value=fake):
            self.assertTrue(bt._endpoint_state_from_registry("Phone A"))

        # 一个端点都找不到 → None（调用方沿用旧值，不瞎改）。
        with mock.patch.object(bt, "mmdevice_endpoints", return_value=[]):
            self.assertIsNone(bt._endpoint_state_from_registry("Phone A"))

    def test_it_reads_the_address_out_of_the_instance_id(self) -> None:
        from audiomixing import bluetooth as bt

        inst = (r"\\?\BTHENUM#{0000110a-0000-1000-8000-00805f9b34fb}"
                r"_VID&0001001d_PID&0000#b&62612bf&0&5CA06CCA0A6E_C00000000"
                r"#{6994ad04-93ef-11d0-a3cc-00a0c9223196}\SNK")
        self.assertEqual(bt.device_address(inst), "5C:A0:6C:CA:0A:6E")

    def test_a_foreign_id_gives_empty_not_a_guess(self) -> None:
        from audiomixing import bluetooth as bt

        for bad in ("", "not-an-id", r"\\?\BTHENUM#junk#b&1&0&ZZZZ_C0#x\SNK",
                    r"\\?\BTHENUM#x#b&62612bf&0&5CA06CCA0A6E"):
            self.assertEqual(bt.device_address(bad), "", "认不出来就写空，不许瞎猜")


class TestOutputLevelAndBluetoothCleanup(unittest.TestCase):
    """2026-10-16 三件真机反馈的回归：

    * 「手机播放声音这个电平没有反应」—— 手机走蓝牙进来时，声音是 **Windows 直接播放**
      的，本机广播监听那一路根本没有数据，所以面板上的电平恒为 0。修法是**直读当前输出
      设备的峰值表**（不采集、不播放、不动系统音量），见 engine.output_level()。
    * 「电脑手机现在都只有送/收两个条」—— 那两根条要改成**音量**条，不是码率条
      （静音也照样按 1536kbps 出数据）。所以 sender / receiver 各自报出 peak。
    * 「关闭服务后，手机声音依旧通过蓝牙传入电脑」—— 连接握在助手子进程里，
      主进程退掉不会挂断它，必须退出时显式 disconnect_all()。
    """

    @staticmethod
    def _node(config=None):
        cfg = config or _config_stub("本机", "node-meter")
        return AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)

    # ---- 电平 -------------------------------------------------------------
    def test_chunk_peak_accepts_every_shape_a_block_arrives_in(self) -> None:
        """同一块音频可能以 numpy / array / list 三种形状到这里，不能因为形状就抛异常。

        之前写成 `if not samples:` —— numpy 数组一进来就抛
        "truth value of an array with more than one element is ambiguous"，
        整条发送线程直接死掉（测试当场抓到）。
        """
        from audiomixing.net import rtpaudio

        self.assertEqual(rtpaudio._chunk_peak(None), 0.0)
        self.assertEqual(rtpaudio._chunk_peak([]), 0.0)
        self.assertEqual(rtpaudio._chunk_peak(np.zeros(0, dtype=np.float32)), 0.0)
        self.assertAlmostEqual(rtpaudio._chunk_peak([0.0, -0.5, 0.25]), 0.5, places=5)
        self.assertAlmostEqual(rtpaudio._chunk_peak(array("f", [0.0, 0.75])), 0.75, places=5)
        self.assertAlmostEqual(
            rtpaudio._chunk_peak(np.array([-0.9, 0.0], dtype=np.float32)), 0.9, places=5)

    def test_the_receiver_reports_how_loud_the_incoming_sound_is(self) -> None:
        """「收」那根条要显示**收到多大声**；从前只有码率，静音也显示满格。"""
        from audiomixing.net.rtpaudio import JitterBuffer

        buf = JitterBuffer(name="手机A", route_id="r1")
        self.assertEqual(buf.stats()["peak"], 0.0)
        loud = array("f", [0.6, -0.6] * 480)
        buf.write(loud, 0, 0)
        self.assertGreaterEqual(buf.stats()["peak"], 0.55, "收到大声的音频，峰值必须上来")

    def test_the_sender_reports_how_loud_the_outgoing_sound_is(self) -> None:
        """「送」那根条要显示**送出去多大声**，并且把这一层的增益算进去。"""
        from audiomixing.net import rtpaudio

        class _Sock:
            def send(self, payload):
                return len(payload)

        session = rtpaudio.SenderSession(
            None, "127.0.0.1", 9, codec=proto.CODEC_PCM_S16,
            gain=2.0, route_id="r1", node_id="node-self")
        session._sock = _Sock()
        session._send_chunk(array("f", [0.3, -0.3] * 480))
        # 0.3 × 增益 2.0 = 0.6：条上看到的必须是用户实际送出去的那份大小。
        self.assertAlmostEqual(session.stats()["peak"], 0.6, places=2)

    def test_the_sender_leaves_the_shared_gain_scaling_to_the_receiver(self) -> None:
        """★ 2026-11-02：同一条共享增益两端各乘一次 → 0.40 实际只有 0.16。

        现在发送端只写 `gain_q14`（如实描述这条流），样本原样发；接收端
        （PC 的 sink / 手机的 AudioRecv#hostGain）乘一次。电平台仍按增益显示。
        """
        from audiomixing.net import rtpaudio

        captured = {}

        class _Sock:
            def send(self, payload):
                captured["packet"] = payload
                return len(payload)

        session = rtpaudio.SenderSession(
            None, "127.0.0.1", 9, codec=proto.CODEC_PCM_S16,
            gain=0.4, route_id="r1", node_id="node-self")
        session._sock = _Sock()
        session._send_chunk(array("f", [0.3, -0.3] * 480))
        sent = proto.decode(captured["packet"])
        samples = proto.decode_pcm_s16(sent.payload)
        self.assertAlmostEqual(abs(samples[0]), 0.3, delta=0.002,
                               msg="发送端不能自己缩样本，否则接收端再乘一次就变成 0.12")
        self.assertAlmostEqual(sent.gain, 0.4, places=3,
                               msg="包头里的 gain_q14 仍要如实描述这条链路的音量")
        self.assertAlmostEqual(session.stats()["peak"], 0.12, places=2,
                               msg="「送」电平仍按最终会听到的大小显示")

    def test_output_level_stays_zero_when_nothing_is_playing(self) -> None:
        out = self._node().output_level()
        self.assertEqual(out["peak"], 0.0)
        self.assertEqual(out["source"], "none")
        self.assertFalse(out["measured"])

    def test_output_level_takes_the_loudest_of_meter_local_and_sinks(self) -> None:
        """三个来源各看得见声音的一部分，取最大 —— 手机蓝牙那种"我们没参与"的声音
        只有直读表看得见，而别的机器走我们自己的播放端时只有 sink 看得见。"""
        node = self._node()
        node.sinks["r1"] = types.SimpleNamespace(peak=0.4)
        self.assertEqual(node.output_level()["source"], "sink")
        self.assertAlmostEqual(node.output_level()["peak"], 0.4, places=4)
        node._out_meter = types.SimpleNamespace(peak=0.9, device="耳机", error="")
        top = node.output_level()
        self.assertEqual(top["source"], "meter")
        self.assertAlmostEqual(top["peak"], 0.9, places=4)
        self.assertEqual(top["device"], "耳机")
        self.assertTrue(top["meter_on"])
        self.assertTrue(top["meter_ok"])

    def test_output_meter_follows_the_windows_default(self) -> None:
        """默认输出换端点后，电平表必须跟着换，不能还读旧端点显示 0。"""
        from audiomixing import engine as engine_mod

        node = self._node()
        node.config.sink_device = "@default"
        old = types.SimpleNamespace(peak=0.0, device="测试输出 A", error="",
                                    stop=mock.Mock())
        node._out_meter = old
        node._default_render_name = lambda: "测试输出 B"
        with mock.patch.object(engine_mod, "_OutputLevelMeter") as meter_cls:
            replacement = meter_cls.return_value
            replacement.device = "测试输出 B"
            replacement.peak = 0.5
            replacement.error = ""
            out = node.output_level()
        old.stop.assert_called_once()
        meter_cls.assert_called_once_with({"backend": "wasapi", "device": "测试输出 B"})
        replacement.start.assert_called_once()
        self.assertIs(node._out_meter, replacement)
        self.assertAlmostEqual(out["peak"], 0.5)
        self.assertEqual(out["device"], "测试输出 B")

    def test_default_source_follows_the_windows_default(self) -> None:
        """音源是“跟随默认”时，Windows 默认换端点后必须解析到新端点。"""
        node = AudioMixingNode(
            _config_stub("本机", "node-follow"),
            audio_port=free_udp_port(), discovery_port=free_udp_port(),
            simulate=False)
        node.config.source_device = "@default"
        node.devices = [
            audio_base.AudioDevice("a", "测试输出 A", audio_base.KIND_SINK,
                                   "wasapi", "render", is_default=True),
            audio_base.AudioDevice("b", "测试输出 B", audio_base.KIND_SINK,
                                   "wasapi", "render", is_default=False),
        ]
        with mock.patch.object(audio_base, "available_backends", return_value={"wasapi": True}):
            first = node.default_source_spec()
            node.devices[0].is_default = False
            node.devices[1].is_default = True
            second = node.default_source_spec()
        self.assertEqual(first["device"], "测试输出 A")
        self.assertEqual(second["device"], "测试输出 B")

    def test_desktop_source_uses_all_apps_process_loopback(self) -> None:
        """★ 2.54.18：系统桌面音频要包含电脑上所有软件的声音（不再只采默认输出端点）。"""
        from audiomixing.audio import base as audio_base

        node = AudioMixingNode(
            _config_stub("本机", "node-desktop-all"),
            audio_port=free_udp_port(), discovery_port=free_udp_port(),
            simulate=False)
        node.config.source_device = "@default"
        node.devices = [
            audio_base.AudioDevice("a", "测试输出 A", audio_base.KIND_SINK,
                                   "wasapi", "render", is_default=True),
        ]
        with mock.patch.object(audio_base, "available_backends", return_value={"wasapi": True}), \
                mock.patch("audiomixing.audio.backends.wasapi_com.process_loopback_available",
                           return_value=(True, "")):
            spec = node._desktop_source_spec()
        self.assertTrue(spec.get("exclude_self"), "桌面音频要用排除本机进程树的全软件采集")
        self.assertEqual(spec.get("kind"), "desktop-all")
        # 显式指定了某个采集设备时仍尊重用户选择
        node.config.source_device = "测试输出 A"
        with mock.patch.object(audio_base, "available_backends", return_value={"wasapi": True}):
            explicit = node._desktop_source_spec()
        self.assertFalse(explicit.get("exclude_self"))

    def test_desktop_all_apps_source_does_not_mix_an_app_twice(self) -> None:
        """全软件桌面源已包含所有 App：同时勾选 App 时不能再混一遍（否则音量翻倍）。"""
        from audiomixing.audio.multiout import MultiOut

        class _Hub:
            def __init__(self) -> None:
                self.specs = []

            def reader(self, spec, name=""):
                self.specs.append(dict(spec))
                return types.SimpleNamespace(
                    stop=lambda: None,
                    capture=types.SimpleNamespace(error="", blocks_read=1))

        hub = _Hub()
        out = MultiOut(hub)
        source_specs = [{"kind": "desktop"}, {"kind": "app", "pid": 4321, "name": "QQ音乐"}]
        reader, kept, labels, fallbacks = out._open_reader(
            source_specs, {"backend": "wasapi", "kind": "desktop-all",
                           "exclude_self": True, "device": "@zone-exclude-self",
                           "loopback": False})
        self.assertEqual([s.get("kind") for s in kept], ["desktop"])
        self.assertEqual(len(hub.specs), 1)
        self.assertTrue(hub.specs[0].get("exclude_self"))
        self.assertEqual(fallbacks, [])

    def test_bt_heartbeat_is_refreshed_only_while_audio_is_playing(self) -> None:
        """★ 2.47.3：蓝牙常开助手 20 分钟回收连接前要看心跳；有声音时必须刷新它。"""
        from audiomixing import bluetooth as bt

        original = bt._STATE_DIR
        sandbox = _mkdtemp(prefix="audiomixing-bt-beat-")
        try:
            bt._STATE_DIR = sandbox
            node = self._node()
            node.config.bt_always = ["dev"]
            beat = bt.audio_beat_path()
            node._out_meter = types.SimpleNamespace(peak=0.2)
            node._bt_beat_at = 0.0
            node._touch_bt_audio_beat()
            self.assertTrue(beat.is_file(), "有音频时必须刷新心跳，不能让它过期")
            beat.unlink()
            node._out_meter = types.SimpleNamespace(peak=0.0)
            node._bt_beat_at = 0.0
            node._touch_bt_audio_beat()
            self.assertFalse(beat.is_file(), "没有音频时不该伪造心跳")
        finally:
            bt._STATE_DIR = original

    def test_bt_heartbeat_ignores_pc_audio_when_the_phone_link_is_silent(self) -> None:
        """★ 2.47.4：电脑在放歌不能把“手机链路已静默”盖住，否则假死不会被回收。"""
        from audiomixing import bluetooth as bt
        from audiomixing import engine as engine_mod

        original = bt._STATE_DIR
        sandbox = _mkdtemp(prefix="audiomixing-bt-a2dp-")
        try:
            bt._STATE_DIR = sandbox
            node = self._node()
            node.config.bt_always = ["dev-a2dp"]
            node.devices = [
                audio_base.AudioDevice("a2dp", "麦克风 (测试手机 A2DP SNK)",
                                       audio_base.KIND_SOURCE, "wasapi", "capture")]
            node._out_meter = types.SimpleNamespace(peak=0.5, device="测试耳机")
            node._bt_beat_at = 0.0
            with mock.patch.object(engine_mod, "_OutputLevelMeter") as meter_cls:
                phone = meter_cls.return_value
                phone.peak = 0.0
                phone.device = "麦克风 (测试手机 A2DP SNK)"
                node._touch_bt_audio_beat()
                meter_cls.assert_called_once_with({
                    "backend": "wasapi", "device": "麦克风 (测试手机 A2DP SNK)",
                    "kind": "capture"})
                beat = bt.audio_beat_path()
                self.assertFalse(beat.is_file(),
                                 "电脑本地有声音、手机链路没声音时，不能刷新心跳")
                phone.peak = 0.02
                node._bt_beat_at = 0.0
                node._touch_bt_audio_beat()
                self.assertTrue(beat.is_file(), "手机链路真的有声音时必须刷新心跳")
        finally:
            bt._STATE_DIR = original

    def test_enable_output_meter_is_off_in_tests_and_on_when_asked(self) -> None:
        """直读表只由真正的服务进程打开：模拟运行/没有 wasapi 时必须拒绝，
        否则跑一次单元测试就会去碰用户的真实声卡。"""
        from audiomixing import engine as engine_mod

        node = self._node()
        self.assertFalse(node.enable_output_meter(), "模拟运行不许打开真实声卡的电平表")

        with mock.patch.object(audio_base, "available_backends", return_value=["wasapi"]), \
                mock.patch.object(engine_mod, "_OutputLevelMeter") as meter_cls:
            node.simulate = False
            self.assertTrue(node.enable_output_meter())
            meter_cls.return_value.start.assert_called_once()
        node._out_meter = None

    def test_the_status_json_carries_the_output_level(self) -> None:
        """面板读的是 /api/status 里的 output 段，字段少一个界面就只能退回写 0。"""
        node = self._node()
        node._out_meter = types.SimpleNamespace(peak=0.33, device="耳机", error="")
        out = node.status()["output"]
        self.assertAlmostEqual(out["peak"], 0.33, places=4)
        self.assertEqual(out["source"], "meter")

    # ---- 退出时挂断蓝牙 ---------------------------------------------------
    def test_disconnect_all_hangs_up_every_held_helper(self) -> None:
        """退出服务时必须把所有还握着的蓝牙连接放掉，否则手机的声音会一直往里送。"""
        from unittest import mock

        from audiomixing import bluetooth as bt

        original_dir = bt._STATE_DIR
        try:
            bt._STATE_DIR = _mkdtemp()
            keys = [bt._key("dev-a"), bt._key("dev-b")]
            for key in keys:
                (bt._STATE_DIR / ("%s.keep" % key)).write_text("1", encoding="utf-8")
                (bt._STATE_DIR / ("%s.pid" % key)).write_text("999999", encoding="utf-8")
                (bt._STATE_DIR / ("%s.status" % key)).write_text("open:Opened", encoding="utf-8")
            stopped = []
            with mock.patch.object(bt, "_stop_helper", side_effect=stopped.append):
                result = bt.disconnect_all()
            self.assertEqual(result["count"], 2)
            self.assertEqual(sorted(result["closed"]), sorted(keys))
            self.assertEqual(len(stopped), 2, "每个助手都要收到一次停止请求")
            for key in keys:
                self.assertFalse((bt._STATE_DIR / ("%s.keep" % key)).exists(),
                                 "哨兵必须删掉，否则助手会一直握着连接")
                self.assertFalse((bt._STATE_DIR / ("%s.pid" % key)).exists())
            self.assertFalse(list(bt._STATE_DIR.glob("*.keep")), "退出后不该再留下任何握着的连接")
        finally:
            bt._STATE_DIR = original_dir

    def test_an_empty_bluetooth_list_is_still_cached(self) -> None:
        """★ 2026-10-16 实测抓到的**性能真故障**（v1.29 打包后跑 unittest 时抓到的）：

        枚举"这台机器现在一台配对的蓝牙设备都没有"时，原来**不进缓存**（旧代码要求缓存
        非空才算命中），于是每一次调用都重跑那个约 2.6 秒的 PowerShell。而引擎的
        `apply_routes()` 每一轮（维护循环 0.5 秒一轮）都要问一次蓝牙名单 ——
        结果整台机器的音频路径被一个 2.6 秒的子进程反复拖住：实测 `tick()` 单次 2.7 秒，
        两个节点之间的音频流直接超时（三条引擎测试当场变红）。用户侧的表现就是"越用越卡"。

        现在空结果同样算"刚查过"：查过就在 max_age 内命中缓存。
        """
        from unittest import mock

        from audiomixing import bluetooth as bt

        with mock.patch.object(bt, "list_devices", return_value=[]) as fn:
            bt.invalidate_cache()
            bt.list_devices_cached(max_age=60.0)
            bt.list_devices_cached(max_age=60.0)
            bt.list_devices_cached(max_age=60.0)
        self.assertEqual(fn.call_count, 1, "空表也要进缓存：三次调用只许真枚举一次")

    def test_a_forced_refresh_still_enumerates(self) -> None:
        """面板上那颗「刷新」按钮要真的去问一次（force / 缓存过期都不能被这条挡住）。"""
        from unittest import mock

        from audiomixing import bluetooth as bt

        with mock.patch.object(bt, "list_devices", return_value=[]) as fn:
            bt.invalidate_cache()
            bt.list_devices_cached(max_age=60.0)
            bt.list_devices_cached(max_age=60.0, force=True)
        self.assertEqual(fn.call_count, 2, "force=True 必须真的重查一次")

    def test_disconnect_all_is_safe_with_nothing_held(self) -> None:
        from audiomixing import bluetooth as bt

        original_dir = bt._STATE_DIR
        try:
            bt._STATE_DIR = _mkdtemp()
            result = bt.disconnect_all()
            self.assertTrue(result["ok"])
            self.assertEqual(result["count"], 0)
        finally:
            bt._STATE_DIR = original_dir


class TestSignalWithoutAudio(unittest.TestCase):
    """★ 2026-10-16 用户（图1）：「虽然二者没有收发声音，但是设备间信号应当存在」。

    缺陷：这一格原来只在"正在收它的音频流"时才有分数（netmic 的丢包/缓冲），
    两台设备明明互相看得见、链路好好的，卡片上却写着"还没有可测的链路"。
    修法是用**不依赖音频**的证据，顺序从精确到粗糙：正在收的声音 → PING/PONG 往返时延
    → 信标心跳（手机不回 PING/PONG，只能走这条），三种都没有才写"没有依据"。
    """

    @staticmethod
    def _node():
        cfg = _config_stub("本机", "node-signal")
        return AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)

    def test_the_scores_are_monotonic_and_bounded(self) -> None:
        from audiomixing import engine as engine_mod

        self.assertEqual(engine_mod._rtt_score(1.0), 100, "1ms 的局域网时延就是满分")
        self.assertLess(engine_mod._rtt_score(60.0), engine_mod._rtt_score(10.0))
        self.assertEqual(engine_mod._rtt_score(400.0), 0, "再差的时延也不会是负分")
        self.assertEqual(engine_mod._heartbeat_score(1.0, None), 100, "心跳刚收到 → 满分")
        self.assertEqual(engine_mod._heartbeat_score(5.0, None), 80, "迟到 5 秒 → 80 分")
        self.assertEqual(engine_mod._heartbeat_score(15.0, None), 0)
        self.assertLess(engine_mod._heartbeat_score(2.0, 40.0),
                        engine_mod._heartbeat_score(2.0, None), "心跳忽长忽短要再扣")
        self.assertIsNone(engine_mod._loss_score({"packets": 0, "lost": 0}),
                          "一个包都没统计到 = 没有依据（None），不是 0 分")
        self.assertEqual(engine_mod._loss_score({"packets": 100, "lost": 0}), 100)

    def test_the_registry_records_beacon_intervals(self) -> None:
        """心跳节奏是"没有音频流时"唯一的证据，所以必须真的被记下来。"""
        from audiomixing.net.discovery import DiscoveryRegistry

        reg = DiscoveryRegistry("node-self")
        payload = {"id": "node-phone", "name": "手机A", "audio_port": 47831}
        reg.update(payload, "198.51.100.10")
        peer = reg.get("node-phone")
        self.assertIsNotNone(peer)
        for gap in (2.0, 2.0, 2.1, 2.0):
            peer._beat_last -= gap       # 假装上一次被采纳的心跳是 gap 秒之前到的
            peer.last_seen -= gap
            reg.update(payload, "198.51.100.10")
        beats = reg.get("node-phone")
        self.assertIsNotNone(beats.beat_ms, "满 3 个样本之后就该有中位间隔")
        self.assertAlmostEqual(beats.beat_ms, 2000.0, delta=120.0)
        self.assertIsNotNone(beats.beat_jitter_ms)
        self.assertIn("beat_ms", beats.to_json())

    def test_duplicate_beacons_and_long_gaps_do_not_ruin_heartbeat_jitter(self) -> None:
        """★ 2026-12-19：放行防火墙后多网卡重复信标 / 断线长间隔不能把信号评分拉低。"""
        from audiomixing.net.discovery import DiscoveryRegistry

        reg = DiscoveryRegistry("node-self")
        payload = {"id": "node-phone", "name": "手机A", "audio_port": 47831}
        reg.update(payload, "198.51.100.10")
        peer = reg.get("node-phone")
        self.assertIsNotNone(peer)
        for _ in range(5):
            peer._beat_last -= 2.0
            reg.update(payload, "198.51.100.10")
        self.assertAlmostEqual(peer.beat_ms, 2000.0, delta=50.0)
        # 同一节点从另一块网卡又来一份重复信标（距真实心跳 0.12s）：只刷新 last_seen
        peer._beat_last -= 0.12
        reg.update(payload, "198.51.100.10")
        self.assertAlmostEqual(peer.beat_ms, 2000.0, delta=50.0, msg="重复信标不能当心跳样本")
        # 真正下一拍（距上次被采纳心跳 1.88s）仍被正常采纳
        peer._beat_last -= 1.88
        reg.update(payload, "198.51.100.10")
        self.assertAlmostEqual(peer.beat_ms, 2000.0, delta=80.0)
        self.assertLess(peer.beat_jitter_ms, 150.0, "多路径重复信标不应把抖动拉爆")
        # 断线/休眠 30 秒回来后：旧样本清空，不能把 30 秒记成心跳间隔
        peer._beat_last -= 30.0
        reg.update(payload, "198.51.100.10")
        self.assertIsNone(peer.beat_ms, "长间隔后清空旧样本，重新攒 3 个样本")

    def test_a_visible_peer_with_no_audio_still_has_a_signal(self) -> None:
        """这就是图1 的那个缺陷：没在收发声音，也要有信号。"""
        from unittest import mock

        node = self._node()
        peer = type("P", (), {})()
        peer.node_id, peer.age_s, peer.online = "node-phone", 1.2, True
        peer.beat_ms, peer.beat_jitter_ms = 2000.0, 20.0
        with mock.patch.object(node.registry, "all", return_value=[peer]), \
                mock.patch.object(node.receiver, "stats", return_value={"streams": []}), \
                mock.patch.object(node.receiver, "clock_stats", return_value=[]):
            sig = node.signals_state()["node-phone"]
        self.assertTrue(sig["known"], "看得见它就必须给得出信号")
        self.assertEqual(sig["source"], "heartbeat", "手机不回 PING/PONG，只能用心跳")
        self.assertGreaterEqual(sig["score"], 90, "心跳准点（抖动 20ms）应该接近满分")
        self.assertEqual(sig["beat_ms"], 2000.0)

    def test_rtt_beats_heartbeat_and_the_worst_evidence_wins(self) -> None:
        """三种证据都在时取**最差**的：哪条路有毛病都要看得见。"""
        from unittest import mock

        node = self._node()
        peer = type("P", (), {})()
        peer.node_id, peer.age_s, peer.online = "node-pc", 1.0, True
        peer.beat_ms, peer.beat_jitter_ms = 2000.0, 50.0
        streams = [{"node_id": "node-pc", "packets": 900, "lost": 100,
                    "buffered_ms": 40.0, "target_ms": 55.0}]
        clocks = [{"peer": "node-pc", "rtt_ms": 3.0, "samples": 20}]
        with mock.patch.object(node.registry, "all", return_value=[peer]), \
                mock.patch.object(node.receiver, "stats", return_value={"streams": streams}), \
                mock.patch.object(node.receiver, "clock_stats", return_value=clocks):
            sig = node.signals_state()["node-pc"]
        self.assertEqual(sig["source"], "stream", "丢包那一路最差 → 报它")
        self.assertEqual(sig["score"], 60, "丢 10% → 扣 40 分（缓冲正常，不再额外扣）")
        self.assertEqual(sig["rtt_ms"], 3.0, "三个证据的原始值都要留着，界面要说明它拿什么量的")

    def test_a_peer_that_never_answered_says_no_evidence(self) -> None:
        from unittest import mock

        node = self._node()
        with mock.patch.object(node.registry, "all", return_value=[]), \
                mock.patch.object(node.receiver, "stats", return_value={"streams": []}), \
                mock.patch.object(node.receiver, "clock_stats", return_value=[]):
            self.assertEqual(node.signals_state(), {}, "没有任何设备就没有任何信号条目")

    def test_the_status_json_carries_the_signals(self) -> None:
        node = self._node()
        self.assertIn("signals", node.status(), "面板读的是 /api/status 里的 signals 段")


class TestNetworkSelfCheckAndBluetoothRow(unittest.TestCase):
    """图2（网络自检永远红叉）与图3（蓝牙那一行没有断开按钮）的回归。"""

    @staticmethod
    def _api():
        from audiomixing.webui import AudioMixingApi

        cfg = _config_stub("本机", "node-netcheck")
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        return AudioMixingApi(node)

    @staticmethod
    def _run(stderr_ok=True):
        """假的 PowerShell：按脚本内容给不同的输出。"""
        def fake(args, **kwargs):
            script = " ".join(str(a) for a in (args or []))
            if "Get-NetConnectionProfile" in script:
                return types.SimpleNamespace(stdout="以太网|Private\n")
            if "Get-NetFirewallProfile" in script:
                return types.SimpleNamespace(stdout="Domain=True\nPrivate=True\nPublic=True\n")
            if "Get-NetFirewallRule" in script:
                program = r"C:\Users\x\Desktop\Audio Mixing v9.9.exe" if stderr_ok else r"C:\old\gone.exe"
                return types.SimpleNamespace(stdout=(
                    "Audio Mixing TCP|%s|TCP|Allow|True|Private\n"
                    "Audio Mixing UDP|%s|UDP|Allow|True|Private\n" % (program, program)))
            if "Get-Process" in script:
                # 旧写法就是靠这一句找"正在跑的 exe"，进程名对不上时永远写「读不到」。
                return types.SimpleNamespace(stdout="")
            return types.SimpleNamespace(stdout="")
        return fake

    def test_rules_are_found_by_name_not_by_a_stale_program_filter(self) -> None:
        """改名成 Audio Mixing 之后，旧的 `Program -like '*avelink*'` 一条规则都匹配不到，
        于是网络自检永远红着 —— 用户点多少次放行都不变。"""
        api = self._api()
        with mock.patch("subprocess.run", side_effect=self._run()), \
                mock.patch("audiomixing.tray._real_exe",
                           return_value=r"C:\Users\x\Desktop\Audio Mixing v9.9.exe"):
            result = api.netcheck()
        checks = {c["name"]: c for c in result["checks"]}
        row = checks["入站规则（当前程序）"]
        self.assertTrue(row["ok"], "当前程序路径有 TCP/UDP 规则就必须判通过")
        self.assertTrue(row["meta"]["covered"]["tcp"])
        self.assertTrue(row["meta"]["covered"]["udp"])
        self.assertTrue(result["ok"], "这几种情况下不该再有任何红叉")

    def test_current_program_path_comes_from_the_running_exe(self) -> None:
        """「当前程序路径：读不到」的根因是拿 `Get-Process -Name AudioMixing` 去找
        「Audio Mixing v1.27.exe」—— 进程名带空格带版本号，一个都匹配不上。"""
        api = self._api()
        with mock.patch("subprocess.run", side_effect=self._run()), \
                mock.patch("audiomixing.tray._real_exe",
                           return_value=r"C:\Users\x\Desktop\Audio Mixing v9.9.exe"):
            checks = {c["name"]: c for c in api.netcheck()["checks"]}
        self.assertTrue(checks["当前程序路径"]["ok"])
        self.assertIn("Audio Mixing v9.9.exe", checks["当前程序路径"]["detail"])

    def test_a_rule_bound_to_another_copy_is_not_counted_as_current(self) -> None:
        """只有旧版本规则时，主行绝不能显示“通过”；要说清点一次放行防火墙。"""
        api = self._api()
        with mock.patch("subprocess.run", side_effect=self._run(stderr_ok=False)), \
                mock.patch("audiomixing.tray._real_exe",
                           return_value=r"C:\Users\x\Desktop\Audio Mixing v9.9.exe"):
            checks = {c["name"]: c for c in api.netcheck()["checks"]}
        row = checks["入站规则（当前程序）"]
        self.assertFalse(row["ok"], "旧版本规则不能让当前程序判通过")
        self.assertIn("当前程序未放行", row["summary"])
        self.assertEqual(row["meta"]["history"]["total"], 2)
        self.assertIn("放行防火墙", row["detail"])

    def test_many_near_identical_versions_are_summarized_not_dumped(self) -> None:
        """★ 2026-10-27 用户：机器上大量近似版本时，旧规则不能把详情撑爆。

        120 条旧版本规则 + 当前程序规则：主行必须是短摘要，
        历史规则折叠成计数和最多 5 条示例；当前程序仍判通过。
        """
        api = self._api()
        current = r"C:\Users\x\Desktop\Audio Mixing v9.9.exe"

        def fake(args, **kwargs):
            script = " ".join(str(a) for a in (args or []))
            if "Get-NetConnectionProfile" in script:
                return types.SimpleNamespace(stdout="以太网|Private\n")
            if "Get-NetFirewallProfile" in script:
                return types.SimpleNamespace(stdout="Domain=True\nPrivate=True\nPublic=True\n")
            if "Get-NetFirewallRule" in script:
                lines = [
                    "Audio Mixing TCP|%s|TCP|Allow|True|Private" % current,
                    "Audio Mixing UDP|%s|UDP|Allow|True|Private" % current,
                ]
                for i in range(120):
                    lines.append(
                        "Audio Mixing - LAN audio casting|E:\\backup\\v%d\\audiomixing.exe|TCP|Allow|True|Private" % i)
                return types.SimpleNamespace(stdout="\n".join(lines))
            return types.SimpleNamespace(stdout="")

        with mock.patch("subprocess.run", side_effect=fake), \
                mock.patch("audiomixing.tray._real_exe", return_value=current):
            checks = {c["name"]: c for c in api.netcheck()["checks"]}
        row = checks["入站规则（当前程序）"]
        self.assertTrue(row["ok"])
        self.assertLess(len(row["detail"]), 260, "主行详情必须是摘要，不能铺 120 条路径")
        history = row["meta"]["history"]
        self.assertEqual(history["total"], 120)
        self.assertEqual(history["unique_paths"], 120)
        self.assertEqual(len(history["examples"]), 5)
        self.assertTrue(history["truncated"])
        self.assertNotIn("v119", row["detail"], "具体路径只能出现在折叠数据里")

    def test_a_rule_for_another_profile_is_not_counted_as_covering_this_network(self) -> None:
        """规则只放行 Domain、当前网络是 Private 时，不能判通过。"""
        api = self._api()
        current = r"C:\Users\x\Desktop\Audio Mixing v9.9.exe"

        def fake(args, **kwargs):
            script = " ".join(str(a) for a in (args or []))
            if "Get-NetConnectionProfile" in script:
                return types.SimpleNamespace(stdout="以太网|Private\n")
            if "Get-NetFirewallProfile" in script:
                return types.SimpleNamespace(stdout="Domain=True\nPrivate=True\nPublic=True\n")
            if "Get-NetFirewallRule" in script:
                return types.SimpleNamespace(
                    stdout="Audio Mixing TCP|%s|TCP|Allow|True|Domain\n"
                           "Audio Mixing UDP|%s|UDP|Allow|True|Domain\n" % (current, current))
            return types.SimpleNamespace(stdout="")

        with mock.patch("subprocess.run", side_effect=fake), \
                mock.patch("audiomixing.tray._real_exe", return_value=current):
            checks = {c["name"]: c for c in api.netcheck()["checks"]}
        row = checks["入站规则（当前程序）"]
        self.assertFalse(row["ok"])
        self.assertIn("没有覆盖当前网络类型", row["summary"])

    def test_the_bluetooth_row_can_be_disconnected_from_the_monitor(self) -> None:
        """图3：蓝牙那一行只有状态、没有断开按钮，用户想断只能进系统蓝牙设置。"""
        from unittest import mock

        from audiomixing import bluetooth as bt

        api = self._api()
        device = {"id": "\\\\?\\BTHENUM#dev#SNK", "name": "手机A", "link": "connected"}
        with mock.patch.object(bt, "cached_devices", return_value=[device]):
            flows = api.monitor()["flows"]
        row = [f for f in flows if f.get("channel") == "蓝牙"]
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["disconnect"], "bluetooth", "这一行必须给得出断开按钮")
        self.assertEqual(row[0]["route_id"], device["id"], "断开要按设备 id，不然断的是别人")

    def test_a_configured_but_idle_point_to_point_row_can_be_disconnected(self) -> None:
        """★ 2026-10-18 用户（图1）：「点对点没有"断开"。你忘加了。」

        图1 里那两条「已配置 · 当前没有数据」原来一个按钮都没有。它们和"正在发送/正在接收"
        是同一种东西（都是点对点路由），断开的方式也必须一致 —— **删掉这条路由**（不是静音：
        只静音的话路由还在，"断开"点了跟没点一样）。
        """
        from unittest import mock

        from audiomixing import bluetooth as bt
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import AudioMixingApi

        node = AudioMixingNode(_config_stub("本机", "node-monitor-idle"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.set_routes([{"id": "r-idle", "from": ["peer-1"], "to": ["node-monitor-idle"],
                          "gain": 1.0, "mute": False}], persist=False)
        api = AudioMixingApi(node)
        with mock.patch.object(bt, "cached_devices", return_value=[]), \
                mock.patch.object(node.receiver, "stats",
                                  return_value={"streams": [], "clocks": []}):
            flows = api.monitor()["flows"]
        row = [f for f in flows if f.get("route_id") == "r-idle"]
        self.assertEqual(len(row), 1, "已配置、当前没数据的那条路由要显示出来")
        self.assertEqual(row[0]["disconnect"], "route", "它必须给得出断开按钮")
        self.assertEqual(row[0]["disconnect_id"], "r-idle")
        self.assertIn("删掉这条路由", row[0]["hint"])

        # 点下去要真的把这条路由删掉（不是静音）
        code, result = api.monitor_disconnect("route", "r-idle")
        self.assertEqual(code, 200)
        self.assertTrue(result["ok"])
        self.assertEqual([r for r in node.routes if r["id"] == "r-idle"], [],
                         "「断开」= 删掉这条路由")

    def test_every_sound_row_in_the_monitor_has_a_way_out(self) -> None:
        """★ 2026-10-17 用户（图1）：「我们的每一个声音都应当有断开选项（WiFi/蓝牙/广播）」。

        收进来的三路原来只有数字、没有出口：手机经 Wi-Fi 送进来的声音、别的电脑送来的
        点对点流、以及广播流。这一条把三路都摆上，逐个查它给出的 kind 对不对。
        """
        from unittest import mock

        from audiomixing import bluetooth as bt
        from audiomixing.audio.backends import netmic as netmic_backend
        from audiomixing.webui import AudioMixingApi

        node = AudioMixingNode(_config_stub("本机", "node-monitor-out"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        api = AudioMixingApi(node)

        class _Mic(object):
            """假的网络音源：monitor() 只读 name/bytes_in，inputs_state() 还要 describe()。"""

            def __init__(self) -> None:
                self.name = "手机A"
                self.bytes_in = 4096
                self.muted = False

            def describe(self) -> dict:
                return {"name": self.name, "live": True, "muted": self.muted, "gain": 1.0,
                        "median_gap_ms": 20.0, "max_gap_ms": 30.0,
                        "gaps_over_100ms": 0, "underruns": 0}

        with mock.patch.object(netmic_backend, "active", return_value=[_Mic()]), \
                mock.patch.object(bt, "cached_devices", return_value=[]), \
                mock.patch.object(node.receiver, "stats", return_value={
                    "streams": [
                        {"node_name": "电脑B", "route_id": "route-abc", "bytes": 100},
                        {"node_name": "电脑C", "route_id": "channel", "bytes": 200},
                    ],
                    "clocks": [],
                }):
            flows = api.monitor()["flows"]

        wifi = [f for f in flows if f.get("channel") == "Wi-Fi"]
        self.assertEqual(len(wifi), 1)
        self.assertEqual(wifi[0]["disconnect"], "mic", "手机经 Wi-Fi 送来的声音要能断")
        self.assertEqual(wifi[0]["disconnect_id"], "手机A",
                         "断的是这台手机；id 单独放 disconnect_id，不借 route_id 搅乱去重逻辑")

        # ★ 2026-10-20 用户：「我手机用的点对点，这边监控怎么是点对点/广播」——
        #   监控页现在按**真实归属**分行标：命中的是具名路由 = 点对点；只落进频道那条 = 广播。
        recv = [f for f in flows if f.get("channel") in ("点对点", "广播")]
        self.assertEqual(len(recv), 2)
        named = [f for f in recv if f.get("channel") == "点对点"]
        chan = [f for f in recv if f.get("channel") == "广播"]
        self.assertEqual(len(named), 1, "具名路由那条要标成「点对点」")
        self.assertEqual(len(chan), 1, "落在频道（通配）那条要标成「广播」")
        self.assertEqual(named[0]["disconnect"], "route", "点对点那一行给 route")
        self.assertEqual(named[0]["disconnect_id"], "route-abc", "断的必须是本机那条路由")
        self.assertEqual(chan[0]["disconnect"], "listen", "广播那一行给 listen（关掉「听广播」）")

    def test_the_disconnect_api_takes_the_new_kinds(self) -> None:
        """mic / listen 两种新断开的落点必须真的生效 —— 不能只是页面上多了个按钮。"""
        from unittest import mock

        from audiomixing.audio.backends import netmic as netmic_backend

        api = self._api()
        node = api.node

        # listen：真的把「听广播」关掉
        node.config.listen = True
        code, result = api.monitor_disconnect("listen")
        self.assertEqual(code, 200)
        self.assertTrue(result["ok"])
        self.assertFalse(node.config.listen, "点了「停止收听广播」，开关就得真的落下去")

        # mic：真的把那一台网络音源静音，而且静的是它、不是别人
        calls = []

        def fake_mute(name, muted):        # noqa: N802
            calls.append((name, muted))
            return True

        with mock.patch.object(netmic_backend, "set_muted", side_effect=fake_mute):
            code, result = api.monitor_disconnect("mic", "手机A")
        self.assertEqual(code, 200)
        self.assertTrue(result["ok"])
        self.assertEqual(calls, [("手机A", True)])

        # 设备已经不在了：目标其实已经达成，如实说清楚，但别报成 HTTP 错
        with mock.patch.object(netmic_backend, "set_muted", return_value=False):
            code, result = api.monitor_disconnect("mic", "手机X")
        self.assertEqual(code, 200)
        self.assertFalse(result["ok"])
        self.assertIn("没有在送声音", result["note"])

        # 不认识的 kind 仍然是 400：页面上写错一个词不能静默"成功"
        code, _result = api.monitor_disconnect("nonsense")
        self.assertEqual(code, 400)

class Test20261103GhostsAndStats(unittest.TestCase):
    """★ 2026-11-03 用户三张截图：

    * 图1：`2cdffa7c-30ee-45c…` / `M332BF-999c` 这类历史设备一直挂在线/不可达；
    * 图3："正在接收 / 累计 9.2MB" 但 "速率 0 KB/s"、缓冲 60ms 而目标 25ms；
    * 图2：路由写着"送在跑"而卡片写"没有在送"、收没有在收。

    这里钉住三条口径：发现表按 TTL 淘汰但"见过"要留着（不误删真设备路由）；
    路由只 stale 不删除；收发状态/速率必须来自真实流，而不是另一个布尔开关。
    """

    def _node(self):
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        return node

    def test_a_forgotten_peer_leaves_the_list_but_stays_ever_seen(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "old-phone", "name": "M332BF-999c",
                                  "audio_port": 47831, "web_port": 0}, "192.168.0.100")
            node.registry.get("old-phone").last_seen = time.time() - 90.0
            removed = node.registry.prune(60.0)
            self.assertIn("old-phone", removed, "90 秒没有音讯的历史设备要从界面列表里消失")
            self.assertIsNone(node.registry.resolve("old-phone"))
            self.assertTrue(node.registry.ever_seen("old-phone"),
                            "‘见过一次’必须留下，否则关机中的真设备会被当假设备删路由")
        finally:
            node.stop()

    def test_a_manual_peer_is_never_pruned(self) -> None:
        node = self._node()
        try:
            node.registry.add_manual("192.168.0.102", 47831, "手动设备")
            peer = node.registry.resolve("192.168.0.102")
            peer.last_seen = time.time() - 600.0
            removed = node.registry.prune(60.0)
            self.assertNotIn(peer.node_id, removed, "手动添加是用户明确要求，TTL 不能删它")
        finally:
            node.stop()

    def test_a_route_to_a_vanished_peer_is_flagged_stale_not_deleted(self) -> None:
        node = self._node()
        try:
            node.set_routes([{"id": "r-old", "from": ["2cdffa7c-old"], "to": ["self"]}],
                            persist=False)
            node._refresh_route_staleness()
            self.assertFalse(node.status()["routes"][0]["stale"],
                             "刚发现找不到时先观察，不能立刻判死")
            node._unknown_route_since["r-old"] = time.monotonic() - 90.0
            node._refresh_route_staleness()
            self.assertTrue(node.status()["routes"][0]["stale"],
                            "持续找不到 60 秒后，界面不再画这个幽灵节点")
            self.assertEqual(len(node.routes), 1, "只是标记，不能删用户路由")
        finally:
            node.stop()

    def test_the_tick_loop_really_prunes_but_never_stales_a_real_device(self) -> None:
        """★ 2026-11-04（第 1 条回退）：tick 仍要真淘汰离线设备，但**不能**把见过面的真设备
        当"不存在"。这正是用户现场"虚线节点反而变多"的根因：以前只看"当前不在线"。

        tick 每半秒跑一次，是唯一稳定执行的地方；这条把"90s 淘汰 + 只有真 ghost 才 stale"
        钉在真正的调用链上（不是只测函数本身）。
        """
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "old-phone", "name": "M332BF-999c",
                                  "audio_port": 47831, "web_port": 0}, "192.168.0.100")
            node.registry.get("old-phone").last_seen = time.time() - 120.0
            node.set_routes([{"id": "r-ghost", "from": ["old-phone"], "to": ["self"]}],
                            persist=False)
            node._last_peer_prune = time.monotonic() - 30.0
            node._unknown_route_since["r-ghost"] = time.monotonic() - 90.0
            with mock.patch.object(node, "refresh_devices", lambda: None), \
                    mock.patch.object(node, "_apply_pushed_routes", lambda: None), \
                    mock.patch.object(node, "apply_routes", lambda: None), \
                    mock.patch.object(node, "_apply_multi_out", lambda: None), \
                    mock.patch.object(node, "_sweep_dead_senders", lambda: None), \
                    mock.patch.object(node, "_sweep_orphan_routes", lambda: None), \
                    mock.patch.object(node, "_sweep_unwanted_auto_routes", lambda: None):
                node.tick()
            self.assertNotIn("old-phone", [p["node_id"] for p in node.registry.snapshot()],
                             "tick 必须真的把 90 秒没音讯的设备从界面列表拿掉")
            item = node.status()["routes"][0]
            self.assertFalse(item["stale"],
                             "见过面的真设备只是关机/换网 → 实线（offline），不能当幽灵清掉")
            self.assertEqual(item["state"], "offline")
            self.assertEqual(len(node.routes), 1, "路由仍然保留（用户配置不能丢）")

            # 换成"本进程从没见过的 id"：这才是脏配置/旧 id，连续 60 秒解析不到必须标 missing。
            node.set_routes([{"id": "r-ghost", "from": ["b1fbc20c-b560-48"], "to": ["self"]}],
                            persist=False)
            node._unknown_route_since["r-ghost"] = time.monotonic() - 90.0
            node._refresh_route_staleness()
            ghost = node.status()["routes"][0]
            self.assertTrue(ghost["stale"], "真 ghost（从未见过）60 秒后才画虚线")
            self.assertEqual(ghost["state"], "missing")
        finally:
            node.stop()


    def test_receiver_reports_a_live_rate_instead_of_always_zero(self) -> None:
        from audiomixing.net.rtpaudio import Receiver, StreamInfo

        recv = Receiver("self", 0)
        info = StreamInfo(ssrc=7, node_id="phone", bytes=1000, packets=10)
        recv.streams[7] = info
        first = recv.stats()["streams"][0]
        self.assertEqual(first["kbps"], 0.0, "第一次没有窗口，先给 0")
        time.sleep(0.25)
        info.bytes = 3000
        second = recv.stats()["streams"][0]
        self.assertGreater(second["kbps"], 1.0,
                           "累计字节涨了 2000，速率不能再是 0（图3 的根因）")

    def test_the_listening_gain_is_attenuated_by_the_phone_volume_only(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node.set_routes([{"id": "r-listen", "from": ["peer-1"], "to": ["self"],
                              "gain": 0.8, "mute": False}], persist=False)
            node.receiver.control_messages.append(
                {"t": "stats", "node": "peer-1", "name": "手机", "_type": "STATS",
                 "_from": "198.51.100.10:47831", "_at": time.monotonic(), "vol": 0.5})
            node._handle_peer_requests()
            self.assertAlmostEqual(node._peer_media_volume(node.routes[0]), 0.5)
            self.assertAlmostEqual(node.routes[0]["gain"], 0.8,
                                   "路由上的『我听它的』不能被手机音量改写")
            # ★ 2026-11-04（Q2）：验收必须能从 /api/status 直接看到手机报的音量。
            peer = {p["node_id"]: p for p in node.status()["peers"]}["peer-1"]
            self.assertEqual(peer["media_vol"], 0.5)
            self.assertIsNotNone(peer["media_vol_age_s"])
            # v2.26 起 vol 会存进多个身份键（node_id / device_id / alias / host）。
            # "不再上报"必须让**所有**键一起过期，否则 host 上的新值会继续生效。
            node._peer_volume.clear()
            self.assertAlmostEqual(node._peer_media_volume(node.routes[0]), 1.0,
                                   msg="手机不再报音量（老版本）时行为必须回到 1.0")
            peer = {p["node_id"]: p for p in node.status()["peers"]}["peer-1"]
            self.assertIsNone(peer["media_vol"], "过期后状态里必须显示未上报，而不是旧值")
        finally:
            node.stop()

    def test_phone_volume_scales_the_final_sink_gain(self) -> None:
        """★ 2026-11-04（Q1）：钉死「最终播放端增益 = 路由增益 × 手机媒体音量」。

        用户现场看到的 `sinks[0].gain=0.49` 恰好等于路由增益 0.49，只有两种可能：
        ① 手机上跑的版本没报 vol；② 报了但乘算没发生（键对不上/走了通配路由）。
        这条测试钉住②：只要 vol 到了电脑，`_apply_sink_gain` 必须乘进去。
        """
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node.set_routes([{"id": "r-listen", "from": ["peer-1"], "to": [node.config.node_id],
                              "gain": 0.8, "mute": False}], persist=False)
            node.receiver.control_messages.append(
                {"t": "stats", "node": "peer-1", "name": "手机", "_type": "STATS",
                 "_from": "198.51.100.10:47831", "_at": time.monotonic(), "vol": 0.5})
            node._handle_peer_requests()
            rule = next(r for r in node.routes if r["id"] == "r-listen")
            sink = SinkEngine(route_id="r-listen", device_selector="d")
            node._apply_sink_gain(sink, rule)
            self.assertAlmostEqual(sink.gain, 0.4, msg="0.8 × 0.5 必须等于 0.4")
            self.assertEqual(sink.route_gain, 0.8)
            self.assertEqual(sink.media_vol, 0.5)
            self.assertEqual(sink.media_vol_source, "peer-1",
                             "诊断要能说出 vol 是从哪个键查到的")
            self.assertAlmostEqual(sink.describe()["gain"], 0.4,
                                   msg="面板/诊断读的就是 describe()，这里也必须是 0.4")
            # 同样：所有身份键一起清掉才算真正的"过期"，只陈旧 node_id 不够。
            node._peer_volume.clear()
            node._apply_sink_gain(sink, rule)
            self.assertAlmostEqual(sink.gain, 0.8)
            self.assertEqual(sink.media_vol, 1.0)
        finally:
            node.stop()

    def test_unaccepted_point_to_point_is_not_attached_to_the_channel(self) -> None:
        """★ 2026-11-06（用户第 1 条）：勾「只听」不等于放行点对点。

        v2.28 为了修"只听下彻底没声"把准入改成一律放行，结果没开「收听」的手机
        也能把点对点流灌进频道通配路由 —— 声音能听到，但走的是给广播准备的混音
        路径，真机表现是"很卡"。现在恢复文档铁律（BUG-20261104-04）：
          * 「只听」只收**频道广播**；
          * 点对点必须在这台设备卡片上开「收听」（具名路由）才收；
          * 广播流仍然照常落进频道通配。
        """
        node = self._node()
        try:
            node.config.broadcast = False
            node.config.listen = True
            node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node.set_routes([], persist=False)
            self.assertEqual(node.routes_for_sender("peer-1"), {"channel"},
                             "还没声明点对点时，频道收听本来就该收它")
            node.receiver.control_messages.append(
                {"t": "stats", "node": "peer-1", "name": "手机", "_type": "STATS",
                 "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                 "send_mode": 1, "broadcast": False, "sending": True,
                 "want_listen": True})
            node._handle_peer_requests()
            self.assertEqual(node._peer_send_mode_for("peer-1"), (1, False))
            self.assertEqual(node.routes_for_sender("peer-1"), set(),
                             "★ 第 1 条：只听 ≠ 放行点对点，没开「收听」就一个播放端都不挂")
            self.assertFalse(node._stream_is_accepted("peer-1"),
                             "★ 第 1 条：接收准入必须把未接受的点对点挡在流表之外")
            node.config.listen = False
            self.assertEqual(node.routes_for_sender("peer-1"), set(),
                             "没开「只听」且没接受 → 一个播放端都不挂")
            self.assertFalse(node._stream_is_accepted("peer-1"))
            node.config.listen = True
            node.set_routes([{"id": "named", "from": ["peer-1"],
                              "to": [node.config.node_id]}], persist=False)
            self.assertEqual(node.routes_for_sender("peer-1"), {"named"},
                             "接受之后要立刻挂上具名路由（不用等重启）")
            self.assertTrue(node._stream_is_accepted("peer-1"))
        finally:
            node.stop()

    def test_a_broadcast_from_a_known_sender_still_reaches_the_channel(self) -> None:
        """★ 2026-11-04（Q2）：修准入不能把正常的广播→只听一起弄死。

        广播那条线路不报 want_listen（手机端「广播是和路由独立开的」），所以同一台
        已登记的手机在广播时仍必须落进频道那条。
        """
        node = self._node()
        try:
            node.config.broadcast = False
            node.config.listen = True
            node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node.set_routes([], persist=False)
            # ★ 2026-11-04（Q1 回退）：广播时手机可能因为残留的 sendIds 同时报
            #   want_listen=true —— 这一条正是回退的触发链，必须照样能落进频道。
            node.receiver.control_messages.append(
                {"t": "stats", "node": "peer-1", "name": "手机", "_type": "STATS",
                 "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                 "send_mode": 1, "broadcast": True, "sending": True,
                 "want_listen": True})
            node._handle_peer_requests()
            self.assertEqual(node._peer_send_mode_for("peer-1"), (1, True))
            self.assertFalse(node._peer_sends_point_to_point("peer-1"),
                             "显式 broadcast=true 永远不算点对点，哪怕 want_listen 误报")
            self.assertEqual(node.routes_for_sender("peer-1"), {"channel"})
            self.assertTrue(node._stream_is_accepted("peer-1"))
        finally:
            node.stop()

    def test_a_legacy_phone_that_never_reports_its_mode_is_still_heard(self) -> None:
        """★ 2026-11-04（Q1 回退）：2.10 及以前没有 send_mode / broadcast。

        退化行为必须是"能听"：不许因为字段缺失就把它当成点对点拒掉
（历史上广播一直是能听的，回退比漏音更不能接受）。
        """
        node = self._node()
        try:
            node.config.broadcast = False
            node.config.listen = True
            node.registry.update({"wl": 1, "id": "peer-old", "name": "老手机",
                                  "audio_port": 47831, "web_port": 0}, "192.168.0.102")
            node.set_routes([], persist=False)
            node.receiver.control_messages.append(
                {"t": "stats", "node": "peer-old", "name": "老手机", "_type": "STATS",
                 "_from": "192.168.0.102:47831", "_at": time.monotonic(),
                 "want_listen": True})
            node._handle_peer_requests()
            self.assertIsNone(node._peer_send_mode_for("peer-old"),
                              "老版本没报模式，就不许凭空造一个")
            self.assertFalse(node._peer_sends_point_to_point("peer-old"))
            self.assertEqual(node.routes_for_sender("peer-old"), {"channel"})
            self.assertTrue(node._stream_is_accepted("peer-old"))
        finally:
            node.stop()

    def test_broadcast_listen_receives_real_audio_packets_end_to_end(self) -> None:
        """★ 2026-11-04（Q1）：端到端走一遍接收端准入 → 真的收下音频包。

        对照：同一条 stats 改成点对点（broadcast=false）且本机没接受 → 同一个
        接收端必须一个包都不收（`packets_denied` 增加）。
        """
        from audiomixing import proto

        def stats(node, cid, broadcast):
            node.receiver.control_messages.append(
                {"t": "stats", "node": cid, "name": "手机", "_type": "STATS",
                 "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                 "send_mode": 1, "broadcast": broadcast, "sending": True,
                 "want_listen": True})
            node._handle_peer_requests()

        node = self._node()
        try:
            node.config.broadcast = False
            node.config.listen = True
            node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node.set_routes([], persist=False)
            stats(node, "peer-1", True)
            pkt = proto.Packet(type=proto.T_AUDIO, payload=b"\x01\x02" * 480,
                               codec=proto.CODEC_PCM_S16, seq=1, ssrc=0x5151,
                               samples=480, ts_ns=proto.now_ns())
            self.assertTrue(node.receiver._admitted(pkt, "198.51.100.10"),
                            "广播流必须过准入闸门")
            node.receiver._handle_audio(pkt, ("198.51.100.10", 47831))
            found = node.receiver.stats()["streams"]
            self.assertEqual(len(found), 1, "广播必须真的进流表")
            self.assertEqual(found[0]["packets"], 1)
        finally:
            node.stop()

        node2 = self._node()
        try:
            node2.config.broadcast = False
            node2.config.listen = True
            node2.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                   "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node2.set_routes([], persist=False)
            stats(node2, "peer-1", False)
            # ★ 2026-11-06（第 1 条）：只听只收广播，未接受的点对点必须被拦住。
            self.assertFalse(node2.receiver._admitted(pkt, "198.51.100.10"),
                            "★ 第 1 条：只听 ≠ 放行点对点，准入必须拒绝")
            self.assertEqual(node2.routes_for_sender("peer-1"), set(),
                            "★ 第 1 条：未接受的点对点一个播放端都不挂")
        finally:
            node2.stop()

    def test_phone_volume_is_not_multiplied_twice_when_the_capture_is_already_attenuated(
            self) -> None:
        """★ 2026-11-04（Q2）：手机采集点在音量**之后**（用户实测结论）。

        vol 1.0→0.5、收到峰值 0.80→0.40 同比例降 → 判定"采集端已衰减" → PC 不再乘 vol。
        最终 gain 必须等于路由增益本身，否则手机音量会被平方（调小一半变四分之一）。
        """
        from types import SimpleNamespace

        from audiomixing.net.rtpaudio import JitterBuffer, StreamInfo

        node = self._node()
        try:
            peer = "peer-1"
            node.registry.update({"wl": 1, "id": peer, "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node._peer_volume[peer] = (0.5, time.monotonic())
            node.receiver.streams[4242] = StreamInfo(ssrc=4242, node_id=peer)
            buf = JitterBuffer(name="q2")
            node.receiver.buffers[4242] = buf
            base = time.monotonic() - 60.0
            buf.peak = 0.8
            node._observe_peer_volume(peer, 1.0, base)
            buf.peak = 0.4
            node._observe_peer_volume(peer, 0.5, base + 12.0)
            self.assertTrue(node._peer_vol_verdict.get(peer),
                            "峰值随 vol 同比例变化 → 采集端已衰减")
            rule = {"gain": 0.8, "from": [peer], "to": [node.config.node_id]}
            sink = SimpleNamespace()
            node._apply_sink_gain(sink, rule)
            self.assertAlmostEqual(sink.gain, 0.8, msg="判定已衰减时不许再乘 vol")
            self.assertAlmostEqual(sink.media_vol, 0.5, msg="上报值仍要显示出来")
            self.assertAlmostEqual(sink.volume_factor, 1.0)
            self.assertIn("不叠加", sink.volume_note)
            row = next(p for p in node._peers_with_media_volume() if p["node_id"] == peer)
            self.assertIn("vol=0.50", row["volume_note"], "诊断必须一眼看到 vol")
            self.assertIn("收到峰值=0.40", row["volume_note"])
            self.assertIn("不叠加", row["volume_note"])
            # 手动强制开：回到旧行为 0.8 × 0.5 = 0.40（对照，证明开关真的在起作用）
            node.config.phone_volume_mode = "on"
            node._apply_sink_gain(sink, rule)
            self.assertAlmostEqual(sink.gain, 0.4)
            # 手动强制关：即使判定是"需要乘"也只乘路由增益
            node.config.phone_volume_mode = "off"
            node._apply_sink_gain(sink, rule)
            self.assertAlmostEqual(sink.gain, 0.8)
        finally:
            node.stop()

    def test_phone_volume_is_still_applied_when_the_capture_precedes_the_volume(self) -> None:
        """★ 2026-11-04（Q2）：峰值**不随** vol 变 → 采集在音量之前 → 仍要乘一次。"""
        from types import SimpleNamespace

        from audiomixing.net.rtpaudio import JitterBuffer, StreamInfo

        node = self._node()
        try:
            peer = "peer-2"
            node._peer_volume[peer] = (0.5, time.monotonic())
            node.receiver.streams[4243] = StreamInfo(ssrc=4243, node_id=peer)
            buf = JitterBuffer(name="q2b")
            node.receiver.buffers[4243] = buf
            base = time.monotonic() - 60.0
            buf.peak = 0.8
            node._observe_peer_volume(peer, 1.0, base)
            buf.peak = 0.8
            node._observe_peer_volume(peer, 0.5, base + 12.0)
            self.assertFalse(node._peer_vol_verdict.get(peer),
                             "峰值没变 → 采集在音量之前，需要 PC 补上衰减")
            rule = {"gain": 0.8, "from": [peer], "to": [node.config.node_id]}
            sink = SimpleNamespace()
            node._apply_sink_gain(sink, rule)
            self.assertAlmostEqual(sink.gain, 0.4, msg="0.8 × 0.5")
            self.assertAlmostEqual(sink.volume_factor, 0.5)
            self.assertIn("叠加", sink.volume_note)
        finally:
            node.stop()

    def test_volume_decision_defaults_to_the_old_behaviour_without_samples(self) -> None:
        """★ 2026-11-04（Q2）：没有样本（老手机 / 还没调过音量）时按旧行为叠加，
        不许因为"判不出来"就把音量丢掉。"""
        node = self._node()
        try:
            node._peer_volume["peer-3"] = (0.5, time.monotonic())
            factor, note = node._volume_factor_for(
                0.5, node._volume_verdict_for(["peer-3"]))
            self.assertAlmostEqual(factor, 0.5)
            self.assertIn("样本不足", note)
        finally:
            node.stop()

    def test_the_receiver_drops_a_denied_source_before_it_enters_the_stats(self) -> None:
        """★ 2026-11-04（Q2）：准入在**计数之前**生效 —— 被拒绝的流不能出现在监控页。"""
        from types import SimpleNamespace

        from audiomixing import proto
        from audiomixing.net.rtpaudio import Receiver

        recv = Receiver("self", 0, accept_source=lambda nid: False,
                        resolve_source=lambda host: "peer-1")
        try:
            self.assertFalse(recv._admitted(SimpleNamespace(type=proto.T_AUDIO), "198.51.100.10"))
            self.assertTrue(recv._admitted(SimpleNamespace(type=proto.T_PING), "198.51.100.10"),
                            "控制包不受音频准入影响（时钟/统计还要能走）")
            self.assertIn("packets_denied", recv.stats())
        finally:
            recv.stop()
        recv2 = Receiver("self", 0, accept_source=lambda nid: False,
                         resolve_source=lambda host: "")
        try:
            self.assertTrue(recv2._admitted(SimpleNamespace(type=proto.T_AUDIO), "10.0.0.9"),
                            "认不出来源的流照旧放行（老行为：手动 IP / 信标丢了）")
        finally:
            recv2.stop()

    def test_a_synthetic_test_node_id_is_migrated_without_losing_routes(self) -> None:
        from audiomixing.config import Config, default_node_id

        path = _mkdtemp(prefix="am-cfg-mig-") / "config.json"
        path.write_text(json.dumps({
            "node_id": "self-node",
            "name": "本机",
            "routes": [{"id": "r1", "from": ["2cdffa7c"], "to": ["self-node"],
                        "origin": "self-node", "gain": 1.0}],
            "smart_link": ["peer-1", "real-phone"],
        }), encoding="utf-8")
        cfg = Config.load(path, create=True)
        self.assertNotEqual(cfg.node_id, "self-node", "测试身份必须换成真 UUID")
        self.assertEqual(len(cfg.node_id.split("-")), 5, "换成的是标准 uuid4")
        self.assertEqual(cfg.routes[0]["to"], [cfg.node_id], "指向旧身份的端点要原地改写")
        self.assertEqual(cfg.routes[0]["origin"], cfg.node_id)
        self.assertEqual(cfg.smart_link, ["real-phone"], "测试留下的 peer-1 不能继续自动连")
        self.assertEqual(len(cfg.routes), 1, "不能顺手删掉用户路由")
        # ★ 2026-11-03：迁移前必须留下原件，出问题能人工回退。
        backups = sorted(path.parent.glob(path.name + ".bak-*"))
        self.assertEqual(len(backups), 1, "迁移前应恰好生成一份 config.json.bak-<时间戳>")
        original = json.loads(backups[0].read_text(encoding="utf-8"))
        self.assertEqual(original["node_id"], "self-node", "备份必须是迁移前的原样内容")
        self.assertEqual(original["smart_link"], ["peer-1", "real-phone"])
        self.assertEqual(original["routes"][0]["to"], ["self-node"])


class Test20261104ClockAndJitter(unittest.TestCase):
    """★ 2026-11-04（Q1）：把"晚到包 595675 / 5960 秒 ≈ 100%"这个假数字钉死在测试里。

    诊断包证据：`clocks` 里 node_id 那条 samples=0；IP 那条 samples=8752、
    offset=-1173.839ms。音频流按 node_id 查 → offset=0 → 所有包都被判晚到。
    """

    def test_a_stream_uses_the_clock_learned_under_the_ip_address(self) -> None:
        from audiomixing.net.rtpaudio import Receiver, StreamInfo

        recv = Receiver("self", 0)
        cs = proto.ClockSync("192.168.0.100")
        cs.samples = 1
        cs.offset_ns = -1_173_839_000
        recv._clock["192.168.0.100"] = cs
        node_id = "605a4964-0000-0000-0000-000000000000"
        got = recv._clock_for(node_id, ("192.168.0.100", 47971))
        self.assertIs(got, cs, "node_id 名下没有样本时必须回退到 IP 上已同步的时钟")
        self.assertTrue(got.ready)
        self.assertAlmostEqual(got.offset_ns / 1e6, -1173.839, places=1)
        self.assertIs(recv._clock[node_id], cs, "回退成功后要登记到 node_id，stats 才能显示真实偏移")
        recv.streams[7] = StreamInfo(ssrc=7, node_id=node_id)
        stream = recv.stats()["streams"][0]
        self.assertTrue(stream["clock_ready"])
        self.assertAlmostEqual(stream["clock_ms"], -1173.8, places=1)
        self.assertEqual(stream["clock_samples"], 1)

    def test_unsynced_packets_are_not_counted_as_late(self) -> None:
        from audiomixing.net.rtpaudio import JitterBuffer

        buf = JitterBuffer()
        buf._have_timeline = True
        buf._primed = True
        buf._play_at = proto.now_ns()
        samples = make_tone(1000.0, BLOCK, 0.3, CHANNELS)
        # offset=0 时包时间戳不在本机时间轴上（手机墙钟比电脑慢 1.17 秒）。
        buf.write(samples, proto.now_ns() - 1_200_000_000, 0.0)
        self.assertEqual(buf.dropped_late, 1, "时钟已同步时该计就计（不变）")
        buf.dropped_late = 0
        buf.write(samples, proto.now_ns() - 1_200_000_000, 0.0, count_late=False)
        self.assertEqual(buf.dropped_late, 0, "时钟未同步时不允许把包算成晚到")

    def test_a_few_underruns_raise_target_slowly_not_to_the_max(self) -> None:
        from audiomixing.net.rtpaudio import JitterBuffer, _ms_to_frames

        buf = JitterBuffer()
        buf.target_frames = _ms_to_frames(55.0)
        now = proto.now_ns()
        buf._last_adjust_ns = now - 5_000_000_000
        buf.samples_written = 96_000
        buf._last_written = 0
        buf.underruns = 1
        buf._last_underruns = 0
        buf._reads = 200
        buf._last_reads = 0
        before = buf.target_frames
        buf._adapt(now)
        # ★ 2.54.16：哪怕只有 0.5%/秒的欠载也是可听的失音，必须小步加深（+5ms），
        #   但绝不能像旧版单次欠载就连跳 20ms、几十秒顶到上限。
        self.assertEqual(buf.target_frames - before, _ms_to_frames(5.0),
                         "少量欠载只涨 5ms，不一路推到上限")
        # 高欠载率（15%）才允许快速上调。
        buf.samples_written += 96_000          # 这一秒同样有连续音频（不是静音保活）
        buf.underruns = 31
        buf._last_underruns = 1
        buf._reads = 400
        buf._last_reads = 200
        buf._last_adjust_ns = now - 1_200_000_000
        buf._adapt(now)
        self.assertGreater(buf.target_frames, before + _ms_to_frames(5.0),
                           "欠载 >5% 必须一次涨 10~20ms")

    def test_a_resync_grows_the_target(self) -> None:
        """★ 2.50.1：重同步（播放头被强行拽回）也要加深缓冲。

        现场（手机 Opus 流）：目标 25ms，电脑端 93 秒里重同步 19 次、晚到 2%。
        重同步不走 late/underrun 计数，旧的自适应完全看不见，目标就永远停在 25ms，
        听感是每隔几秒跳一下。现在一次重同步至少 +10ms，两次以上 +20ms。
        """
        from audiomixing.net.rtpaudio import JitterBuffer, _ms_to_frames

        buf = JitterBuffer()
        buf.target_frames = _ms_to_frames(25.0)
        now = proto.now_ns()
        buf._last_adjust_ns = now - 1_200_000_000
        buf.samples_written = 48_000
        buf._last_written = 0
        buf._reads = 100
        buf._last_reads = 0
        before = buf.target_frames
        buf.resyncs = 1
        buf._adapt(now)
        self.assertGreater(buf.target_frames, before, "重同步一次必须加深缓冲")
        self.assertAlmostEqual(buf.stats()["target_ms"], 35.0, delta=1.0)
        buf.samples_written += 48_000          # 这一秒同样有连续音频（不是静音保活）
        buf._last_adjust_ns = now - 1_200_000_000
        buf.resyncs = 3
        buf._adapt(now)
        self.assertAlmostEqual(buf.stats()["target_ms"], 55.0, delta=1.0,
                               msg="一次出现 2 次以上重同步，按上限 +20ms")

    def test_growing_the_target_does_not_insert_silence(self) -> None:
        """★ 2.52.5：加深目标时不许挪播放头。

        旧代码把 `_play_at` 也往前推 `grow`，等于在"欠载加深缓冲"的瞬间
        又往声音里插 5~20ms 静音 —— 真机听感就是每 3~7 秒一次瑕疵。
        目标加深只该让重采样比例慢慢把深度拉上去，播放头必须保持连续。
        """
        from audiomixing.net.rtpaudio import JitterBuffer, _ms_to_frames

        buf = JitterBuffer()
        buf.target_frames = _ms_to_frames(25.0)
        now = proto.now_ns()
        buf._have_timeline = True
        buf._primed = True
        buf._play_at = now
        buf._last_adjust_ns = now - 1_200_000_000
        buf.samples_written = 48_000
        buf._last_written = 0
        buf._reads = 100
        buf._last_reads = 0
        buf.underruns = 20          # 20% 欠载 → 一次涨 20ms
        buf._last_underruns = 0
        before_target = buf.target_frames
        before_play_at = buf._play_at
        buf._adapt(now)
        self.assertGreater(buf.target_frames, before_target)
        self.assertEqual(buf._play_at, before_play_at, "涨目标不许挪播放头")

    def test_an_unsynced_clock_does_not_resync_every_packet(self) -> None:
        """★ 2.52.1：真机现场 = 时钟未同步、重同步 7013 次/86 秒、目标被顶到 300ms。

        手机墙钟比电脑快 1.7 秒、offset=0 时，旧逻辑把每个包都锚到"未来 1.7 秒"，
        `_read` 每次都认为播放头太靠前 → 每个包重同步一次。听感就是持续细小杂音。
        现在时钟未同步一律按到达时间起播，重同步必须是 0。
        """
        from audiomixing.net.rtpaudio import JitterBuffer, _ms_to_frames

        buf = JitterBuffer()
        buf.target_frames = _ms_to_frames(45.0)
        block = np.zeros(480 * 2, dtype=np.float32)   # 480 帧交错立体声
        base = proto.now_ns() + 1_700_000_000
        for i in range(5):
            buf.write(block, base + i * 10_000_000, 0.0, False, i,
                      count_late=False, clock_ready=False)
            buf.read(480)
        self.assertEqual(buf.resyncs, 0, "时钟未同步时不允许每包重同步")
        self.assertAlmostEqual(buf.stats()["target_ms"], 45.0, delta=1.0)
        self.assertLess(buf.depth_ms(), 100.0)

    def test_a_deep_target_does_not_resync_every_packet(self) -> None:
        """★ 2.52.3：真机现场 = 2.52.2 完全没声音、缓冲 399ms、下溢 98.7%、重同步 638 次。

        稳态下 `desired` 本来就比播放头深一个 target：自适应把目标涨到 250ms 以后，
        旧的固定阈值 200ms 让**每个包**都像"对端重启"，播放头被反复拽到
        now + target，读侧永远等不到到期样本 —— 缓冲满、几乎全下溢、一点声音都没有。
        阈值必须相对 target：只有"比正常预滚再多 200ms"才算真的前跳。
        """
        from audiomixing.net.rtpaudio import JitterBuffer, _ms_to_frames

        buf = JitterBuffer()
        buf.target_frames = _ms_to_frames(250.0)
        buf._have_timeline = True
        buf._primed = True
        block = np.zeros(960 * 2, dtype=np.float32)
        now = proto.now_ns()
        buf._play_at = now                      # 播放头正好到期 = 稳态
        ts = now - 2_000_000 + 603_000_000      # 手机墙钟快 603ms，采集于 2ms 前
        buf.write(block, ts, 603_000_000, False, 1, count_late=False, clock_ready=True)
        self.assertEqual(buf.resyncs, 0, "稳态 drift≈target，不许当成前跳重同步")
        # 真的前跳（对端重启，时间戳多出 1 秒）仍然要重同步
        buf.write(block, ts + 1_000_000_000, 603_000_000, False, 2,
                  count_late=False, clock_ready=True)
        self.assertEqual(buf.resyncs, 1)

    def test_idle_keepalive_silence_does_not_grow_the_target(self) -> None:
        """★ 2.52.3：手机静音门控每 100ms 只发一个 20ms 静音包。

        刚开 App、手机还没放声音时，读侧大量"欠载"其实是**真的静音**。
        旧逻辑把它当缺缓冲的证据，目标从 40ms 一路涨到 250ms（真机 14 秒就到顶）。
        这一秒写进来的音频不足半秒就一律不涨。
        """
        from audiomixing.net.rtpaudio import JitterBuffer

        buf = JitterBuffer()
        now = proto.now_ns()
        buf._last_adjust_ns = now - 1_200_000_000
        buf.samples_written = 9_600          # 这一秒只有 5 个 20ms 保活包
        buf._last_written = 0
        buf._reads = 100
        buf._last_reads = 0
        buf.underruns = 80                   # 保活间隔造成的"欠载"
        buf._last_underruns = 0
        before = buf.target_frames
        buf._adapt(now)
        self.assertEqual(buf.target_frames, before, "静音保活不许撑大目标")

    def test_the_target_shrinks_after_fifteen_clean_seconds_and_stops_at_min(self) -> None:
        """★ 2.54.16：连续 15 秒无欠载/短缺口/晚到/溢出才收 5ms，且绝不低于档位下限。"""
        from audiomixing.net.rtpaudio import JitterBuffer, _ms_to_frames

        buf = JitterBuffer()
        buf.target_frames = _ms_to_frames(60.0)
        now = proto.now_ns()
        buf.samples_written = 0
        # 第 1~14 秒：干净但还不收（避免偶发抖动一过就砍缓冲）。
        for i in range(14):
            buf._last_adjust_ns = now - (14 - i) * 1_000_000_000
            buf._adapt(now)
        before = buf.target_frames
        self.assertEqual(before, _ms_to_frames(60.0), "前 14 秒还不许收缩")
        # 第 15 秒：开始收缩，一次 5ms。
        buf._last_adjust_ns = now - 1_000_000_000
        buf._adapt(now)
        self.assertLess(buf.target_frames, before, "连续 15 秒干净后才允许收缩")
        self.assertAlmostEqual(buf.stats()["target_ms"], 55.0, places=0,
                               msg="每秒收 5ms（60 → 55）")
        # 缩到下限 40ms 后停住：20ms 一包的流不能把缓冲压到半包余量。
        for i in range(30):
            buf._last_adjust_ns = now + (18 + i) * 1_000_000_000
            buf._adapt(now + (20 + i) * 1_000_000_000)
        self.assertGreaterEqual(buf.stats()["target_ms"], 40.0)
        self.assertAlmostEqual(buf.stats()["target_ms"], 40.0, delta=0.1)

    def test_neutral_depth_does_not_apply_constant_pitch_resampling(self) -> None:
        """★ 2.54.16：20ms 一包时深度天然在 target..target+20ms 锯齿，均值 +10ms 不触发重采样。"""
        from audiomixing.net import rtpaudio
        from audiomixing.net.rtpaudio import JitterBuffer

        buf = JitterBuffer()
        buf.target_frames = rtpaudio._ms_to_frames(50.0)
        buf._have_timeline = True
        buf._primed = True
        # 稳态锯齿中点：深度 = target + 10ms；旧代码拿它和 target 比 → 常驻 +0.15% 变调。
        buf._count = buf.target_frames + rtpaudio._ms_to_frames(10.0)
        buf._depth_ema = float(buf._count)
        buf._spliced = False
        buf._play_at = proto.now_ns() - buf.target_frames * (1_000_000_000 // SAMPLE_RATE)
        # 用正弦波填充环，方便检查输出连续（只验证消费帧数：无变速时恰好 480 帧）。
        samples = make_tone(1000.0, int(buf._count), 0.3, CHANNELS)
        buf._buf[: buf._count] = np.asarray(samples, dtype=np.float32).reshape(-1, CHANNELS)
        c0 = buf._count
        out = buf.read(BLOCK)
        self.assertEqual(len(out), BLOCK)
        self.assertEqual(c0 - buf._count, BLOCK,
                         "锯齿中点必须 ratio=1.0（不持续变调/不多吃样本）")

    def test_shallow_buffer_refills_faster_than_old_slow_resample(self) -> None:
        """★ 2.54.21：深度远低于目标时必须真的往目标回填。

        旧版只有 ±0.1% 慢速重采样：现场 target 250ms、实际深度只有 40~70ms，
        要 200 秒才能补上 200ms，期间欠载反复发生（听感"一顿一顿"）。
        现在深度不足一侧最大允许 0.5% 回填（补满即停）。
        """
        from audiomixing.net import rtpaudio
        from audiomixing.net.rtpaudio import JitterBuffer

        buf = JitterBuffer()
        buf.target_frames = rtpaudio._ms_to_frames(50.0)
        buf._have_timeline = True
        buf._primed = True
        buf._count = rtpaudio._ms_to_frames(10.0)
        buf._depth_ema = float(buf._count)
        buf._play_at = proto.now_ns() - buf.target_frames * (1_000_000_000 // SAMPLE_RATE)
        samples = make_tone(1000.0, int(buf._count), 0.3, CHANNELS)
        buf._buf[: buf._count] = np.asarray(samples, dtype=np.float32).reshape(-1, CHANNELS)
        c0 = buf._count
        out = buf.read(BLOCK)
        self.assertEqual(len(out), BLOCK)
        consumed = c0 - buf._count
        self.assertLessEqual(consumed, BLOCK - 3,
                             "亏空大时应按约 0.5% 回填；旧版 0.1% 只会省 1 帧（480 帧里吃 479）")
        self.assertGreaterEqual(consumed, BLOCK - 3)

    def test_held_gap_raises_target_and_clean_shrink_requires_no_held_gaps(self) -> None:
        from audiomixing.net.rtpaudio import JitterBuffer, _ms_to_frames

        buf = JitterBuffer()
        buf.target_frames = _ms_to_frames(40.0)
        now = proto.now_ns()
        buf._last_adjust_ns = now - 5_000_000_000
        buf.samples_written = 48_000
        buf._last_written = 0
        buf._reads = 100
        buf._last_reads = 0
        buf.held_gaps = 1
        buf._last_held_gaps = 0
        before = buf.target_frames
        buf._adapt(now)
        self.assertEqual(buf.target_frames - before, _ms_to_frames(5.0),
                         "短缺口保持也是缺缓冲证据，必须 +5ms")
        self.assertEqual(buf._clean_s, 0)

    # ---- ★ 2026-11-04（审计 A2）：对端校时后 offset 必须跟得上 ----
    def test_a_peer_clock_step_is_followed_after_the_best_rtt_is_settled(self) -> None:
        """改前：offset 只在 `rtt <= 历史最小 RTT` 的样本上更新。

        `_best_rtt` 只减不增，采集几轮之后后续样本几乎永不命中 —— 对端墙钟被
        NTP 校正（或用户改时间）时 offset 永远停在旧值，播放头整体错位，
        表现为持续溢出/整段延迟直到重启。改后：250ms 以上的跳变两次 PONG 内重锚。
        """
        sync = proto.ClockSync("remote")

        def feed(offset_ns: float, rtt_us: int) -> None:
            t0 = proto.now_ns()
            ping = proto.Packet.control(proto.T_PING, proto.ping_body(t0))
            half = rtt_us * 1000 // 2
            t1 = t0 + offset_ns + half
            t2 = t1 + 300_000
            pong = proto.Packet.control(proto.T_PONG, proto.pong_body(ping, t1, t2))
            t3 = t2 - offset_ns + half
            sync.update(pong, t3)

        feed(0.0, 4000)
        self.assertAlmostEqual(sync.offset_ns, 0.0, delta=1_000_000)
        # 比历史最小值略大的正常样本：改前直接丢弃，改后允许小幅修正（窗口内）。
        feed(0.0, 5000)
        self.assertAlmostEqual(sync.offset_ns, 0.0, delta=3_000_000)
        # 对端校时：墙钟跳了 +500ms。
        feed(500_000_000.0, 5000)
        self.assertGreater(sync.offset_ns, 10_000_000,
                           "校时后的第一个样本就必须开始把 offset 拉过去（改前恒为 0）")
        feed(500_000_000.0, 5000)
        self.assertAlmostEqual(sync.offset_ns, 500_000_000.0, delta=5_000_000,
                               msg="两次 PONG 内必须重锚到新的墙钟（改前永远到不了）")

    # ---- ★ 2026-11-04（审计 A3）：乱序/重复包不许污染计数、不许重复入缓冲 ----
    def test_reordered_and_duplicate_packets_do_not_corrupt_the_counters(self) -> None:
        """改前：乱序旧包会把 `last_seq` 退回去，下一包被算成丢了几十个；
        重复包（同一 seq）照样写进抖动缓冲，10ms 音频被播第二遍。
        """
        from audiomixing.net.rtpaudio import Receiver

        recv = Receiver("self", 0)
        payload = b"\x00" * (480 * 2 * 2)   # 10ms 立体声 s16

        def pkt(seq: int) -> proto.Packet:
            return proto.Packet(type=proto.T_AUDIO, payload=payload,
                                codec=proto.CODEC_PCM_S16, seq=seq, ssrc=0x1234,
                                samples=480, ts_ns=proto.now_ns())

        for seq in (1, 2, 3):
            recv._handle_audio(pkt(seq), ("127.0.0.1", 5000))
        info = recv.streams[0x1234]
        self.assertEqual(info.lost, 0)
        self.assertEqual(info.last_seq, 3)
        # ★ 2.48：晚到的冗余包（seq 1 比 3 晚到）现在按"最近 128 个 seq"认重复，
        #   不再当成旧音频写进缓冲 —— 否则它会排在 3 后面，20ms 音频倒序。
        before_old = recv.buffers[0x1234].samples_written
        recv._handle_audio(pkt(1), ("127.0.0.1", 5000))
        self.assertEqual(info.duplicates, 1, "晚到的冗余包必须认成重复")
        self.assertEqual(recv.buffers[0x1234].samples_written, before_old,
                         "晚到的重复包不许再写进抖动缓冲")
        recv._handle_audio(pkt(4), ("127.0.0.1", 5000))
        self.assertEqual(info.lost, 0, "一个乱序旧包不许把丢包数撑大")
        self.assertEqual(info.last_seq, 4, "旧包不许把游标退回去")
        before = recv.buffers[0x1234].samples_written
        recv._handle_audio(pkt(4), ("127.0.0.1", 5000))   # 重复包
        self.assertEqual(info.duplicates, 2)
        self.assertEqual(recv.buffers[0x1234].samples_written, before,
                         "重复包不许再写进抖动缓冲（否则同一段音频播两遍）")
        self.assertEqual(info.lost, 0, "重复包不算丢包")

    # ---- ★ 2026-11-04（审计 B2，第 3 轮）：同一 ssrc 换编码必须换解码器 ----
    def test_a_stream_that_switches_codec_rebuilds_its_decoder(self) -> None:
        """改前 `_decoders[ssrc]` 只在首包建一次。

        发送端用同一条路由重启并换了编码时 ssrc 不变（`stable_ssrc` 由 node_id|route_id
        派生），接收端却继续用旧解码器解新负载 —— 整条流噪声/无声，诊断里还显示旧编码。
        """
        from audiomixing.net.rtpaudio import Receiver

        recv = Receiver("self", 0)
        ssrc = 0x4321
        pcm_f32 = proto.Packet(
            type=proto.T_AUDIO, payload=b"\x00" * (480 * 2 * 4),
            codec=proto.CODEC_PCM_F32, seq=1, ssrc=ssrc, samples=480,
            ts_ns=proto.now_ns())
        recv._handle_audio(pcm_f32, ("127.0.0.1", 5000))
        info = recv.streams[ssrc]
        self.assertEqual(info.codec, proto.CODEC_PCM_F32)
        before = recv.buffers[ssrc].samples_written

        pcm_s16 = proto.Packet(
            type=proto.T_AUDIO, payload=b"\x00" * (480 * 2 * 2),
            codec=proto.CODEC_PCM_S16, seq=2, ssrc=ssrc, samples=480,
            ts_ns=proto.now_ns())
        recv._handle_audio(pcm_s16, ("127.0.0.1", 5000))
        self.assertEqual(info.codec, proto.CODEC_PCM_S16,
                         "编码变了，流的编码字段必须跟着变")
        self.assertEqual(recv.buffers[ssrc].samples_written - before, 480,
                         "必须换成 s16 解码器（旧 f32 解码器只会解出 120 帧 = 240 字节）")


class TestApkReleaseGate(unittest.TestCase):
    """★ 2026-11-03（Q3）：交付门槛必须自己长牙，不能靠人记得升版本号。

    真机事故的形态：源码写着 2.10、交付目录里还是 2.9 的包，脚本却报 PASS。
    """

    def _mod(self):
        import importlib.util

        path = ROOT / "tools" / "check_apk.py"
        spec = importlib.util.spec_from_file_location("check_apk_for_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_the_debug_apk_is_the_current_version_and_has_the_new_symbols(self) -> None:
        mod = self._mod()
        # ★ 2.101 安全加固：源码清单无存储/电话状态权限，合并进来的同名权限必须 tools:node=remove，
        #   并关闭 allowBackup/fullBackupContent（保护无线调试密钥与本地偏好不被系统备份带走）。
        manifest_src = (ROOT / "android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertIn('android:allowBackup="false"', manifest_src)
        self.assertIn('android:fullBackupContent="false"', manifest_src)
        for perm in mod.FORBIDDEN_PERMISSIONS:
            for line in manifest_src.splitlines():
                if perm in line and "<uses-permission" in line:
                    self.assertIn('tools:node="remove"', line,
                                  "敏感权限 %s 只能以 tools:node=remove 出现，不能实际声明" % perm)
        import re as _re

        declared = set()
        for line in manifest_src.splitlines():
            if "<uses-permission" in line and 'tools:node="remove"' not in line:
                m = _re.search(r'android:name="(android\.permission\.[A-Z0-9_]+)"', line)
                if m:
                    declared.add(m.group(1))
        self.assertEqual(declared, set(mod.ALLOWED_PERMISSIONS),
                         "2.102：源清单实际声明的权限必须与权限页 17 项白名单完全一致")
        receiver_src = (ROOT / "android/app/src/main/java/com/audiomixing/app/PairingReplyReceiver.java"
                        ).read_text(encoding="utf-8")
        self.assertIn("ACTION_REPLY.equals(intent.getAction())", receiver_src)
        # ★ 2.102：源码级权限审计——没有外部存储/媒体库/电话状态 API 调用；权限页清单与 APK 17 项白名单一致。
        java_root = ROOT / "android/app/src/main/java/com/audiomixing/app"
        for java in sorted(java_root.glob("*.java")):
            src = java.read_text(encoding="utf-8")
            for banned in ("getExternalFilesDir", "getExternalStorageDirectory", "Environment.getExternalStorage",
                           "MediaStore", "TelephonyManager", "getDeviceId", "getImei", "getSubscriberId"):
                self.assertNotIn(banned, src, "2.102 审计：%s 不应调用 %s" % (java.name, banned))
        perm_page_src = (java_root / "MainActivity.java").read_text(encoding="utf-8")
        self.assertIn("buildAutoPermissionsSection", perm_page_src)
        self.assertIn("系统自动授予的基础权限（10 项）", perm_page_src)
        self.assertIn("本应用不申请：存储", perm_page_src)
        apk = mod.DEFAULT
        if not apk.is_file():
            self.skipTest("本机没有构建产物，跳过（打包机才会跑）")
        self.assertTrue(mod._manifest_has_version(apk, mod.REQUIRED_VERSION),
                        "交付版本必须是 %s" % mod.REQUIRED_VERSION)
        self.assertFalse(mod._manifest_has_version(apk, "2.16"), "2.16 的旧包必须被拦下")
        self.assertFalse(mod._manifest_has_version(apk, "2.12"), "2.12 的包必须被拦下")
        self.assertFalse(mod._manifest_has_version(apk, "2.14"), "2.14 的旧包必须被拦下")
        for perm in mod.FORBIDDEN_PERMISSIONS:
            self.assertFalse(mod._manifest_has_text(apk, perm),
                             "合并清单不能带敏感权限：%s" % perm)
        self.assertEqual(mod._manifest_permissions(apk), set(mod.ALLOWED_PERMISSIONS),
                         "2.102：最终 APK 权限全集必须与权限页 17 项清单完全一致")
        import zipfile

        blob = b"".join(zipfile.ZipFile(apk).read(n)
                        for n in zipfile.ZipFile(apk).namelist() if n.endswith(".dex"))
        self.assertIn(b"buildAutoPermissionsSection", blob,
                      "2.102：权限页完整清单方法必须在 dex 里")
        self.assertIn(b"ALLOWED_PERMISSIONS", pathlib.Path(mod.__file__).read_text(encoding="utf-8").encode("utf-8"),
                      "2.102：交付门禁必须锁定 17 项权限白名单")
        self.assertIn(b"mediaVolumeRatio", blob, "手机音量联动符号必须在 dex 里")
        self.assertIn(b"send_mode", blob, "送声音档位字段必须在 dex 里（Q1 准入判据靠它）")
        self.assertIn(b"originId", blob, "防自环扩展段字段必须在 dex 里（B 身份/防环）")
        self.assertIn(b"diagJson", blob, "2.17+：增益乘数/前后电平的取证字段必须在 dex 里")
        self.assertIn(b"bt_name", blob, "手机自报蓝牙身份字段必须在 dex 里（第 9 条合并证据）")
        self.assertIn(b"vol_in_capture", blob, "v2.27 的采集点声明必须在 dex 里（Bug-1）")
        self.assertIn(b"silent_vol_policy", blob, "2.20+：静音档乘数策略必须随统计包上报")
        self.assertIn(b"vol_policy", blob, "2.20+：电脑端读取静音档策略的字段必须在 dex 里")

    def test_delivery_copies_have_the_same_hash_as_the_installer_payload(self) -> None:
        mod = self._mod()
        if not mod.PAYLOAD.is_file():
            self.skipTest("本机没有 installer payload，跳过")
        want = mod._sha256(mod.PAYLOAD)
        for copy in mod.DELIVERY_COPIES:
            if not copy.is_file():
                self.skipTest("本机没有 %s，跳过" % copy)
            self.assertEqual(mod._sha256(copy), want,
                             "六处副本必须是同一颗 APK：%s" % copy)


class TestAuditFindsSyntheticIdentities(unittest.TestCase):
    """★ 2026-11-03（Q1）：审计工具必须把测试身份报出来，但不能替用户删。

    以前它只扫 manual_peers 与路由 id 前缀，`node_id="self-node"`、
    `smart_link=["peer-1"]` 明明在用户配置里，却打印 `[ok] no test peers/routes`。
    """

    def _identity_findings(self, cfg):
        import importlib.util

        path = ROOT / "tools" / "audit_leftovers.py"
        spec = importlib.util.spec_from_file_location("audit_leftovers_for_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.identity_findings(cfg)

    def test_synthetic_node_id_and_smart_link_are_reported(self) -> None:
        hits, routes = self._identity_findings({
            "node_id": "self-node",
            "smart_link": ["peer-1", "real-phone"],
            "routes": [{"id": "r1", "from": ["2cdffa7c-30ee-45cb-9862-46469ecf7ae8"],
                        "to": ["self-node"], "origin": "self-node"}],
        })
        self.assertTrue(any("node_id" in h for h in hits), "假 node_id 必须被 WARN 出来")
        self.assertTrue(any("peer-1" in h for h in hits), "smart_link 里的测试身份必须被 WARN 出来")
        self.assertTrue(any("origin" in h for h in routes), "路由 origin 指向假身份必须被 WARN 出来")
        self.assertTrue(any("to" in h for h in routes), "路由端点指向假身份必须被 WARN 出来")

    def test_real_uuid_and_real_devices_stay_quiet(self) -> None:
        hits, routes = self._identity_findings({
            "node_id": "a4c6d0f2-8b1e-4f7a-9c3d-2e5b6a7c8d9e",
            "smart_link": ["a4c6d0f2-8b1e-4f7a-9c3d-2e5b6a7c8d9e"],
            "routes": [{"id": "r-real", "from": ["b5d7e1a3-9c2f-4a8b-8d4e-3f6c7b8d9e0f"],
                        "to": ["a4c6d0f2-8b1e-4f7a-9c3d-2e5b6a7c8d9e"],
                        "origin": "a4c6d0f2-8b1e-4f7a-9c3d-2e5b6a7c8d9e"}],
        })
        self.assertEqual(hits, [], "真实 UUID 不能误报")
        self.assertEqual(routes, [], "真实设备路由不能误报")

    def test_readme_script_check_resolves_cd_directory(self) -> None:
        """★ 2026-12-27 审计第 3 条：README 先 cd android 再运行 gradlew.bat，不能误报缺失。"""
        import importlib.util

        path = ROOT / "tools" / "audit_leftovers.py"
        spec = importlib.util.spec_from_file_location("audit_leftovers_for_readme_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.readme_missing_scripts(
            "```bat\ncd android\ngradlew.bat testDebugUnitTest assembleDebug\n```\n", ROOT), [])
        self.assertIn("no_such_script.bat", mod.readme_missing_scripts(
            "```bat\ncd android\nno_such_script.bat\n```\n", ROOT))


# --------------------------------------------------------------------------
# ★ 2026-11-04（PC v2.22 / 手机 2.12）：A「智连」+ B「身份合并 / 防自环」
# --------------------------------------------------------------------------

class Test20261104SmartLinkAndIdentity(unittest.TestCase):
    """A「智连」= 接收方开了就自动接（发送方不需要开）：

    * 多台同时送 → 全接，不排队、不拒绝；
    * 「没声音」不挂断、数据流没了才挂（音频包静默 + 发现端口心跳消失，双判据）；
    * 自动打开的收听被用户手动关掉 → 智连按钮一起关，等下次人工打开；
    * 广播模式与智连互斥（不可用并给出原因）。

    B「身份合并 + 防自环」第一阶段：

    * 同一 deviceId 的多条链路（WiFi / 蓝牙）并成一个节点；
    * 同一 deviceId + 不同 instanceId = 两台真机，只提示、绝不自动合并；
    * 旧配置迁移：路由一条不少，旧 token 降级成 aliasIds，迁移前备份；
    * originId == 自己 → 丢帧并计数；hop 超限 → 丢帧并计数。
    """

    def _node(self, *, broadcast: bool = False, smart: list[str] | None = None):
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        cfg.broadcast = broadcast
        cfg.smart_link = list(smart or [])
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        return node

    def _peer(self, node, node_id: str = "peer-1", name: str = "手机A",
              host: str = "198.51.100.10", **extra):
        payload = {"wl": 1, "id": node_id, "name": name,
                   "audio_port": 47831, "web_port": 0}
        payload.update(extra)
        node.registry.update(payload, host)
        return node.registry.get(node_id)

    # ---- A1：接收方开了智连就自动接，发送方不需要也开 ----
    def test_smart_link_auto_accepts_on_the_receiver_side_only(self) -> None:
        node = self._node()
        try:
            self._peer(node)
            node._grant_listen_request("peer-1", "手机A", "198.51.100.10")
            self.assertEqual(node.routes, [], "接收方没开智连 → 不许自动接")
            self.assertFalse(node._auto_listen_granted)
            node.config.smart_link = ["手机A"]   # 只动接收方；发送方什么都不用开
            node._grant_listen_request("peer-1", "手机A", "198.51.100.10")
            self.assertEqual(len(node.routes), 1)
            rule = node.routes[0]
            self.assertEqual(rule["from"], ["peer-1"])
            self.assertEqual(rule["to"], [node.node_id])
            self.assertTrue(rule["auto"])
            self.assertTrue(node._auto_listen_granted["peer-1"]["created"])
        finally:
            node.stop()

    # ---- A2：多台同时送 → 全接，不排队、不拒绝 ----
    def test_two_sending_phones_are_both_answered_no_queue_no_refusal(self) -> None:
        node = self._node(smart=["手机A", "手机B"])
        try:
            self._peer(node, "peer-1", "手机A", "198.51.100.10")
            self._peer(node, "peer-2", "手机B", "192.168.0.102")
            node._grant_listen_request("peer-1", "手机A", "198.51.100.10")
            node._grant_listen_request("peer-2", "手机B", "192.168.0.102")
            self.assertEqual({r["from"][0] for r in node.routes}, {"peer-1", "peer-2"})
            self.assertEqual(len(node.auto_listen_state()["items"]), 2)
            self.assertEqual(node._pending_auto_listen, {}, "两边都要立刻接上，不能有排队")
        finally:
            node.stop()

    # ---- A3：静音不挂 / 断流才挂（双判据） ----
    def test_silent_audio_never_hangs_but_a_dead_stream_does(self) -> None:
        from audiomixing.engine import AUTO_LISTEN_HANG_S

        node = self._node(smart=["手机A"])
        try:
            peer = self._peer(node)
            node._grant_listen_request("peer-1", "手机A", "198.51.100.10")
            self.assertEqual(len(node.routes), 1)

            now = time.monotonic()
            peer.last_seen = time.time()
            node._auto_listen_granted["peer-1"]["last_audio"] = now
            node._sweep_auto_listen_hangs()
            self.assertEqual(len(node.routes), 1, "静音音频仍然有包 → 不许挂")
            self.assertFalse(node._auto_listen_hangs)

            # 只有音频静默、发现端口心跳还在 → 仍然不挂（双判据缺一不成立）。
            node._auto_listen_granted["peer-1"]["last_audio"] = now - 10.0
            peer.last_seen = time.time()
            node._sweep_auto_listen_hangs()
            self.assertEqual(len(node.routes), 1, "心跳还在 → 不挂")

            # 音频包和心跳都消失 → 这才是"数据流没了"。
            peer.last_seen = time.time() - 10.0
            node._sweep_auto_listen_hangs()
            self.assertEqual(node.routes, [])
            record = node._auto_listen_hangs["peer-1"]
            self.assertGreaterEqual(record["audio_silence_s"], AUTO_LISTEN_HANG_S)
            self.assertGreaterEqual(record["heartbeat_s"], AUTO_LISTEN_HANG_S)
            self.assertEqual(record["threshold_s"], AUTO_LISTEN_HANG_S,
                             "阈值要写成可观测字段，诊断页才解释得清")
            self.assertEqual(node._auto_listen_granted, {})
        finally:
            node.stop()

    # ---- A4：手动关自动收听 → 智连一起关；下次人工打开才恢复 ----
    def test_manual_listen_off_also_switches_the_smart_link_off(self) -> None:
        from audiomixing.webui import AudioMixingApi

        node = self._node(smart=["peer-1", "手机A"])
        try:
            self._peer(node)
            node._grant_listen_request("peer-1", "手机A", "198.51.100.10")
            self.assertEqual(len(node.routes), 1)
            # 走真实的删除入口（webui 会在同一个请求里先关智连、再删路由）。
            AudioMixingApi(node).set_routes({"routes": []})
            self.assertFalse(node.smart_link_allows("peer-1", "手机A"),
                             "手动关掉自动打开的收听 → 智连必须跟着关")
            self.assertEqual(node.config.smart_link, [])
            node._queue_auto_listen("peer-1", "手机A", "198.51.100.10")
            self.assertEqual(node._pending_auto_listen, {},
                             "下一包音频不许把它又自动打开（你越关它越开）")
            # 等用户下次人工打开才恢复。
            node.set_smart_link("peer-1", "手机A", on=True)
            self.assertTrue(node.smart_link_allows("peer-1", "手机A"))
        finally:
            node.stop()

    # ---- A 硬规则：广播模式下智连不可用 ----
    def test_smart_link_is_unavailable_while_broadcasting(self) -> None:
        node = self._node(broadcast=True, smart=["手机A"])
        try:
            self.assertFalse(node.smart_link_allows("peer-1", "手机A"),
                             "广播开着时智连一律不可用")
            result = node.set_smart_link("peer-1", "手机A", on=True)
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "broadcast")
            state = node.auto_listen_state()
            self.assertFalse(state["available"])
            self.assertIn("广播", state["reason"])
            self.assertFalse(node.status()["auto_listen"]["available"])
            self._peer(node)
            node._grant_listen_request("peer-1", "手机A", "198.51.100.10")
            self.assertEqual(node.routes, [], "广播模式下不许自动建收听路由")
        finally:
            node.stop()

    # ---- B1：同一 deviceId 的多条链路 = 一个节点 ----
    def test_multiple_links_with_one_device_id_become_one_node(self) -> None:
        reg = DiscoveryRegistry("self-node")
        base = {"wl": 1, "name": "手机", "audio_port": 47831, "web_port": 0,
                "device_id": "dev-1", "instance_id": "install-a", "ext": 1}
        reg.update(dict(base, id="phone-wifi"), "192.168.0.10")
        reg.update(dict(base, id="phone-bt"), "192.168.0.11")
        self.assertEqual(len(reg.all()), 1, "同一 deviceId 的 WiFi/蓝牙必须是一个节点")
        peer = reg.get("phone-wifi")
        self.assertEqual(peer.node_id, "phone-wifi", "主身份保留先到的那条")
        self.assertIn("phone-bt", peer.alias_ids)
        self.assertEqual(sorted(peer.hosts), ["192.168.0.10", "192.168.0.11"])
        self.assertTrue(peer.ext)
        self.assertIs(reg.get("phone-bt"), peer, "旧 id 必须仍能解析到同一个节点")
        self.assertIs(reg.resolve("phone-bt"), peer)
        self.assertEqual(reg.snapshot()[0]["device_id"], "dev-1")

    # ---- B1 反例：同一 deviceId + 不同 instanceId = 两台真机，不合并 ----
    def test_the_same_device_id_from_two_real_phones_is_never_auto_merged(self) -> None:
        reg = DiscoveryRegistry("self-node")
        base = {"wl": 1, "name": "手机", "audio_port": 47831, "web_port": 0,
                "device_id": "dev-shared"}
        reg.update(dict(base, id="phone-a", instance_id="install-a"), "192.168.0.20")
        reg.update(dict(base, id="phone-b", instance_id="install-b"), "192.168.0.21")
        self.assertEqual(len(reg.all()), 2,
                         "同一 deviceId 但 instanceId 不同 = 两台真机，绝不合并")
        self.assertTrue(reg.get("phone-a").identity_conflict)
        self.assertTrue(reg.get("phone-b").identity_conflict)

    # ---- B1 迁移：路由一条不少，旧 id 降级为 alias，迁移前备份 ----
    def test_old_config_migration_keeps_every_route_and_demotes_ids_to_aliases(self) -> None:
        folder = _mkdtemp(prefix="am-identity-")
        path = folder / "config.json"
        mine = "a4c6d0f2-8b1e-4f7a-9c3d-2e5b6a7c8d9e"
        raw = {
            "node_id": mine, "name": "本机",
            "routes": [
                {"id": "r-old-1", "from": ["legacy-node-a"], "to": [mine]},
                {"id": "r-old-2", "from": ["manual:192.168.0.9"], "to": ["legacy-node-b"]},
            ],
        }
        path.write_text(json.dumps(raw), encoding="utf-8")
        cfg = Config.load(path)
        self.assertEqual(len(cfg.routes), 2, "迁移不许删用户路由")
        self.assertEqual([r["id"] for r in cfg.routes], ["r-old-1", "r-old-2"])
        self.assertEqual(cfg.device_id, mine, "老配置没有 device_id 时取 node_id")
        self.assertTrue(cfg.instance_id)
        self.assertTrue(cfg.identity_migrated)
        self.assertEqual(cfg.routes[0]["aliasIds"], ["legacy-node-a"])
        self.assertEqual(set(cfg.routes[1]["aliasIds"]),
                         {"manual:192.168.0.9", "legacy-node-b"})
        self.assertEqual(len(list(folder.glob("config.json.bak-*"))), 1,
                         "迁移前必须留一份 config 备份")
        # 第二次加载不能再生成备份、也不能改路由。
        cfg2 = Config.load(path)
        self.assertEqual(len(list(folder.glob("config.json.bak-*"))), 1)
        self.assertEqual(len(cfg2.routes), 2)

    # ---- B2：originId == 自己 → 丢帧并计数（诊断可见） ----
    def test_frames_whose_origin_is_ourselves_are_dropped_and_counted(self) -> None:
        node = self._node()
        try:
            oid = node.origin_id
            self.assertTrue(oid)
            own = proto.Packet(type=proto.T_AUDIO, payload=b"\x00" * 1920,
                               codec=proto.CODEC_PCM_S16, seq=1, ssrc=1,
                               samples=480, ts_ns=proto.now_ns())
            own.origin_id = oid
            self.assertFalse(node.receiver._admitted(own, "198.51.100.10"))
            self.assertEqual(node.receiver.packets_echo_dropped, 1)
            self.assertEqual(node.status()["loop_guard"]["echo_dropped"], 1,
                             "诊断页必须显示「自回声丢弃 N」")
            # 老端没有扩展段（origin_id=0）→ 走老路径、照样收下，不报错、不拒流。
            legacy = proto.Packet(type=proto.T_AUDIO, payload=b"\x00" * 1920)
            self.assertTrue(node.receiver._admitted(legacy, "198.51.100.10"))
            self.assertEqual(node.receiver.packets_echo_dropped, 1)
            # 编码/解码：扩展段里的 originId + hop 全程跟着走；老包一个字节都不变。
            decoded = proto.decode(own.encode())
            self.assertEqual((decoded.origin_id, decoded.hop), (oid, 0))
            self.assertEqual(len(proto.Packet(type=proto.T_AUDIO, payload=b"abc").encode()),
                             proto.HEADER_SIZE + 3)
        finally:
            node.stop()

    # ---- B2：hop 超限 → 丢帧并计数（正好到上限仍允许） ----
    def test_frames_that_exceed_the_hop_limit_are_dropped_and_counted(self) -> None:
        recv = Receiver("self", 0, self_origin_id=proto.origin_id_of("other-device"))
        over = proto.Packet(type=proto.T_AUDIO, payload=b"\x00" * 1920,
                            origin_id=proto.origin_id_of("some-origin"),
                            hop=proto.MAX_HOP + 1)
        self.assertFalse(recv._admitted(over, "198.51.100.10"))
        self.assertEqual(recv.packets_hop_dropped, 1)
        edge = proto.Packet(type=proto.T_AUDIO, payload=b"\x00" * 1920,
                            origin_id=proto.origin_id_of("some-origin"),
                            hop=proto.MAX_HOP)
        self.assertTrue(recv._admitted(edge, "198.51.100.10"),
                        "正好到上限还允许（超过才丢）")
        self.assertEqual(recv.packets_hop_dropped, 1)


# --------------------------------------------------------------------------
# ★ 2026-11-04（PC v2.26 / 手机 2.14）：用户真机第二轮 11 条，逐条一条回归
# --------------------------------------------------------------------------

def _strip_markup(text: str) -> str:
    """去掉 HTML/JS/Java 注释后再查"残留"——注释里记录"已删除"不算残留。"""
    import re

    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    return text


class TestRoundTwoRegressions(unittest.TestCase):
    """11 条真机问题，每一条都有独立断言；不合并成"顺手重构"。"""

    def _node(self, *, smart: list[str] | None = None):
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        cfg.smart_link = list(smart or [])
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        return node

    def _peer(self, node, node_id: str = "peer-1", name: str = "手机A",
              host: str = "198.51.100.10", **extra):
        payload = {"wl": 1, "id": node_id, "name": name,
                   "audio_port": 47831, "web_port": 0}
        payload.update(extra)
        node.registry.update(payload, host)
        return node.registry.get(node_id)

    def _api(self, node):
        from audiomixing.webui import AudioMixingApi

        return AudioMixingApi(node)

    # ---- 第 1 条：僵尸路由必须能标失效、能一键清理 ----
    def test_zombie_routes_are_marked_with_missing_seconds_and_purged(self) -> None:
        node = self._node()
        try:
            self._peer(node, "live-peer", "手机在线", "198.51.100.10")
            node.set_routes([
                {"id": "r-live", "from": ["live-peer"], "to": [node.node_id]},
                {"id": "r-zombie", "from": ["b1fbc20c-b560-48"], "to": [node.node_id]},
            ], persist=False)
            node._refresh_route_staleness()
            zombie = next(r for r in node.routes_json() if r["id"] == "r-zombie")
            self.assertFalse(zombie["stale"], "刚发现端点消失时先观察，不能立刻判死")
            node._unknown_route_since["r-zombie"] = time.monotonic() - 90.0
            node._refresh_route_staleness()
            zombie = next(r for r in node.routes_json() if r["id"] == "r-zombie")
            self.assertTrue(zombie["stale"], "持续找不到 60 秒 → 路由必须标失效")
            self.assertGreaterEqual(zombie["missing_s"], 90.0,
                                    "诊断要能看到它消失了多久，而不是只给一个布尔值")
            result = self._api(node).purge_stale_routes()
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["removed"], ["r-zombie"])
            self.assertEqual([r["id"] for r in node.routes_json()], ["r-live"],
                             "一键清理只删失效的，活的路线一条都不能动")
        finally:
            node.stop()

    # ---- 第 2 条（a）：离线设备卡片按超时回收，manual 不回收 ----
    def test_offline_device_cards_expire_after_thirty_seconds(self) -> None:
        node = self._node()
        try:
            live = self._peer(node, "live-peer", "手机在线", "198.51.100.10")
            old = self._peer(node, "old-peer", "手机离线", "192.168.0.100")
            old.last_seen = time.time() - 40.0
            node.registry.add_manual("192.168.0.9", 47831, "手动设备")
            manual = node.registry.resolve("192.168.0.9")
            manual.last_seen = time.time() - 600.0
            peers = self._api(node).peers()["peers"]
            ids = [p["node_id"] for p in peers]
            self.assertIn("live-peer", ids)
            self.assertNotIn("old-peer", ids, "40 秒没音讯的卡片必须在面板上消失")
            self.assertIn(manual.node_id, ids,
                          "用户明确添加的对端不参与超时回收")
        finally:
            node.stop()

    # ---- 第 2 条（b）：同 IP 重复卡片合并；不同名的真机不许误合并 ----
    def test_duplicate_cards_on_the_same_host_are_merged_but_two_phones_are_not(self) -> None:
        reg = DiscoveryRegistry("self-node")
        base = {"wl": 1, "audio_port": 47831, "web_port": 0, "platform": "android"}
        reg.update(dict(base, id="M332BF-da71", name="M332BF-da71"), "192.168.0.100")
        reg.get("M332BF-da71").last_seen = time.time() - 30.0   # 旧卡已经超时
        reg.update(dict(base, id="M332BF-b1fb", name="M332BF-b1fb"), "192.168.0.100")
        self.assertEqual(len(reg.all()), 1,
                         "同 IP + 同机型前缀、旧记录已超时 → 必须并成一张卡")
        self.assertTrue(reg.resolve("M332BF-da71") is not None,
                        "旧 id 仍要能解析到合并后的那条（路由不能失联）")

        reg2 = DiscoveryRegistry("self-node")
        reg2.update(dict(base, id="phone-a", name="小明的手机"), "192.168.0.101")
        reg2.update(dict(base, id="phone-b", name="小红的手机"), "192.168.0.101")
        self.assertEqual(len(reg2.all()), 2,
                         "两条都新鲜、名字不同 → 绝不静默合并两台真机")
        reg2.update(dict(base, id="phone-b", name="小红的手机",
                         device_id="dev-b", instance_id="inst-b"), "192.168.0.101")
        reg2.update(dict(base, id="phone-a", name="小明的手机",
                         device_id="dev-a", instance_id="inst-a"), "192.168.0.101")
        self.assertEqual(len(reg2.all()), 2, "deviceId 不同的两台真机同样不合并")

    # ---- 第 2 条（c）：对端在线时不能报成"关机 / 没消息" ----
    def test_an_offline_duplicate_id_sends_to_the_live_alias_instead_of_alarming(self) -> None:
        node = self._node()
        try:
            self._peer(node, "new-id", "M332BF-b1fb", "192.168.0.100")
            old = self._peer(node, "old-id", "M332BF-da71", "192.168.0.100")
            old.last_seen = time.time() - 29.0     # 现场那张"29 秒没有消息"的卡
            node.set_routes([{"id": "r-send", "from": [node.node_id],
                              "to": ["old-id"]}], persist=False)
            target = node._matching_nodes(["old-id"])
            self.assertEqual([t.node_id for t in target], ["new-id"],
                             "同一 IP 上有在线记录 → 必须换成活的，不能继续对着死 ID 发")
            key = "r-send|new-id"
            self.assertEqual([k for k, t, _r in node.desired_senders() if t.node_id == "new-id"],
                             [key])
            self.assertNotIn(key, node._senders_blocked,
                             "对端明明在线 → 不许产生「没消息」的告警")
            self.assertFalse(any("关机" in str(v.get("text") or "")
                                for v in node._senders_blocked.values()),
                             "告警文案不能把「换 ID」写成「关机」")
            sent = node.desired_senders()
            self.assertTrue(sent and sent[0][1].node_id == "new-id")
        finally:
            node.stop()

    # ---- 第 3 条：蓝牙提示按真实状态分支 ----
    def test_bluetooth_empty_reason_distinguishes_each_real_state(self) -> None:
        from audiomixing import bluetooth as bt

        cases = []
        with mock.patch.object(bt, "available", return_value=True), \
                mock.patch.object(bt, "radio_state",
                                  return_value={"present": False, "state": "unknown",
                                                "name": ""}):
            cases.append(bt.empty_reason())
        with mock.patch.object(bt, "available", return_value=True), \
                mock.patch.object(bt, "radio_state",
                                  return_value={"present": True, "state": "off",
                                                "name": "Intel Bluetooth"}):
            cases.append(bt.empty_reason())
        with mock.patch.object(bt, "available", return_value=True), \
                mock.patch.object(bt, "radio_state",
                                  return_value={"present": True, "state": "on",
                                                "name": "Intel Bluetooth"}):
            cases.append(bt.empty_reason())
        self.assertIn("没有检测到蓝牙适配器", cases[0])
        self.assertIn("蓝牙已关闭", cases[1])
        self.assertNotIn("配对", cases[1], "蓝牙没开时不能叫用户去配对")
        self.assertIn("还没有配对", cases[2])
        self.assertIn("Intel Bluetooth", cases[2], "开着时要能说出适配器型号")
        self.assertEqual(len(set(cases)), 3, "四种状态必须给四种不同的话")

    # ---- 第 4 条：送声音改成循环键，第 2 档不做、不碰系统音量 ----
    # ---- 第 5 条：双判据挂断后状态回落待命，诊断可读两个数 ----
    def test_dual_criteria_hang_keeps_the_manual_route_and_returns_to_standby(self) -> None:
        node = self._node(smart=["手机A"])
        try:
            peer = self._peer(node)
            node.set_routes([{"id": "manual-listen", "from": ["peer-1"],
                              "to": [node.node_id]}], persist=False)
            node._auto_listen_granted["peer-1"] = {
                "node_id": "peer-1", "name": "手机A", "host": "198.51.100.10",
                "route_id": "manual-listen", "created": False,
                "at": time.time(), "last_audio": time.monotonic() - 10.0}
            peer.last_seen = time.time() - 10.0
            node._sweep_auto_listen_hangs()
            self.assertEqual([r["id"] for r in node.routes], ["manual-listen"],
                             "用户自己建的收听路由保留，只把状态收回到待命")
            self.assertEqual(node._auto_listen_granted, {}, "自动收听状态必须清空")
            hang = node._auto_listen_hangs["peer-1"]
            self.assertTrue(hang["route_kept"])
            self.assertGreaterEqual(hang["audio_silence_s"], 4.0)
            self.assertGreaterEqual(hang["heartbeat_s"], 4.0)
            card = next(p for p in self._api(node).peers()["peers"]
                        if p["node_id"] == "peer-1")
            self.assertIsNotNone(card["listen_hung"], "卡片要能看到「已挂断·待命」")
            self.assertGreaterEqual(float(card["listen_audio_s"]), 4.0,
                                    "诊断要显示音频静默秒数")
            self.assertGreaterEqual(float(card["listen_heartbeat_s"]), 4.0,
                                    "诊断要显示心跳秒数")
            self.assertFalse(card["smart_auto"], "智连状态要回落到「不是自动收听」")
            self.assertEqual(node.auto_listen_state()["items"], [])
        finally:
            node.stop()

    # ---- 第 6 条：APK 交付名一律带版本号 ----
    def test_apk_delivery_names_carry_the_phone_version_everywhere(self) -> None:
        from audiomixing import __phone_version__, webui

        name = "AudioMixing-手机版-v%s.apk" % __phone_version__
        self.assertEqual(webui.apk_display_name(), name)
        self.assertIn(name, webui._APK_NAMES)

    # ---- 第 7 条：接收方开智连 → 对方一送就自动收听（端到端） ----
    def test_smart_link_starts_listening_on_the_first_send_end_to_end(self) -> None:
        node = self._node(smart=["手机A"])
        try:
            self._peer(node)
            node.set_routes([], persist=False)
            node.receiver.control_messages.append(
                {"t": "stats", "node": "peer-1", "name": "手机A", "_type": "STATS",
                 "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                 "send_mode": 1, "broadcast": False, "sending": True,
                 "want_listen": True})
            node._handle_peer_requests()
            auto = [r for r in node.routes if r.get("auto")]
            self.assertEqual(len(auto), 1, "接收方开了智连 → 对方一送就必须自动开始收听")
            self.assertEqual(auto[0]["from"], ["peer-1"])
            self.assertEqual(node._auto_listen_granted["peer-1"]["route_id"], auto[0]["id"])
            self.assertIn(auto[0]["id"], node.routes_for_sender("peer-1"),
                          "自动建的路由要立刻挂到这路流上，不用等重启")
            self.assertTrue(node._stream_is_accepted("peer-1"))
        finally:
            node.stop()

    # ---- 第 8 条：「测连通」按钮与接口都下线 ----
    # ---- 第 9 条：一台手机两条链路并成一个节点，图上不自环 ----
    def test_one_phone_with_two_links_is_one_node_and_never_self_loops(self) -> None:
        reg = DiscoveryRegistry("self-node")
        base = {"wl": 1, "name": "手机", "audio_port": 47831, "web_port": 0,
                "device_id": "dev-1", "instance_id": "install-a"}
        reg.update(dict(base, id="M332BF-5e65"), "192.168.0.100")
        reg.update(dict(base, id="瘾控"), "192.168.0.100")
        self.assertEqual(len(reg.all()), 1, "同一 deviceId 的 WiFi/蓝牙链路必须是一个节点")
        self.assertIs(reg.get("M332BF-5e65"), reg.get("瘾控"))

        reg2 = DiscoveryRegistry("self-node")
        reg2.update(dict(base, id="phone-a", device_id="dev-a", instance_id="a"), "192.168.0.20")
        reg2.update(dict(base, id="phone-b", device_id="dev-b", instance_id="b"), "192.168.0.21")
        self.assertEqual(len(reg2.all()), 2, "两台真机绝不静默并成一个节点")

        html = (ROOT / "audiomixing" / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("identityCanonId", html, "图上必须先做身份归一")
        self.assertIn("observed_bt_mac", html, "蓝牙 MAC 是合并的强证据之一")
        self.assertIn("nameCount[nm] === 1", html,
                      "名字证据只允许「唯一一台」时使用，防止误合并")
        self.assertIn("if(!u || !v || u === v) return;", html,
                      "归一后同一台设备的边不算回环")
        self.assertIn("if(u === v) return;", html,
                      "归一后同一台设备不画自环")

    # ---- 第 10 条：超时后真 ghost **从图上消失**，只留在路由表并可一键清理 ----
    def test_a_stale_route_is_marked_missing_and_purgeable(self) -> None:
        """★ 2026-11-04（第四轮，用户截图）：missing 不能再画成红虚线幽灵卡片 ——
        它必须从关系图上消失，只剩路由表里的记录 + 「清理失效路由」入口。"""
        node = self._node()
        try:
            node.set_routes([{"id": "r-ghost", "from": ["b1fbc20c-b560-48"],
                              "to": [node.node_id]}], persist=False)
            node._unknown_route_since["r-ghost"] = time.monotonic() - 90.0
            node._refresh_route_staleness()
            row = node.routes_json()[0]
            self.assertTrue(row["stale"])
            self.assertEqual(row["state"], "missing")
            html = (ROOT / "audiomixing" / "ui" / "index.html").read_text(encoding="utf-8")
            self.assertIn("if(String(r.state || '') === 'missing' || r.stale) return;", html,
                          "missing 路由不进关系图（用户截图里的幽灵卡片就是这么来的）")
            self.assertIn("清理失效路由", html, "必须给用户一键清理入口")
            self.assertIn("purgeStaleRoutes", html)
            self.assertIn("/api/routes/purge-stale",
                          (ROOT / "audiomixing" / "webui.py").read_text(encoding="utf-8"))
        finally:
            node.stop()

    # ---- 第 11 条：「本机播放」按钮与接口彻底下线，兜底路径要写给用户 ----

class Test20261104V224(unittest.TestCase):
    """★ 2026-11-04（v2.26 / 手机 2.14）：本轮 4 项修复 + 第 2 档（用户已授权）。"""

    def _node(self):
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "self-v224"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        cfg.smart_link = []
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        return node

    # ---- 第 1 条回退：三态判定，只有真 missing 才是 stale ----
    def test_repeat_three_states_missing_no_data_offline(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "live-phone", "name": "live-phone",
                                  "audio_port": 47831, "web_port": 0}, "192.168.0.100")
            node.set_routes([{"id": "r-live", "from": ["live-phone"], "to": ["self"]}],
                            persist=False)
            with mock.patch.object(node, "_route_has_traffic", lambda rid: False):
                node._refresh_route_staleness()
            item = node.status()["routes"][0]
            self.assertEqual(item["state"], "no_data",
                             "两端在线但没有音频流 → no_data，必须保持实线")
            self.assertFalse(item["stale"], "no_data 绝不能反过来画成虚线")
            with mock.patch.object(node, "_route_has_traffic", lambda rid: True):
                node._refresh_route_staleness()
            self.assertEqual(node.status()["routes"][0]["state"], "ok")

            # 见过面的真设备掉线：offline，不是 missing
            node.registry.get("live-phone").last_seen = time.time() - 120.0
            node._refresh_route_staleness()
            item = node.status()["routes"][0]
            self.assertEqual(item["state"], "offline")
            self.assertFalse(item["stale"], "真设备关机/换网不能当幽灵清掉")

            # 从未见过的旧 id：60 秒后才是 missing
            node.set_routes([{"id": "r-old", "from": ["b1fbc20c-b560-48"], "to": ["self"]}],
                            persist=False)
            node._refresh_route_staleness()
            self.assertFalse(node.status()["routes"][0]["stale"], "先观察，不能立即判死")
            node._unknown_route_since["r-old"] = time.monotonic() - 90.0
            node._refresh_route_staleness()
            item = node.status()["routes"][0]
            self.assertTrue(item["stale"], "真 ghost 才画虚线并进入清理清单")
            self.assertEqual(item["state"], "missing")
        finally:
            node.stop()

    def test_purge_only_removes_true_missing(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "live-phone", "name": "live-phone",
                                  "audio_port": 47831, "web_port": 0}, "192.168.0.100")
            node.set_routes([
                {"id": "r-live", "from": ["live-phone"], "to": ["self"]},
                {"id": "r-old", "from": ["old-id-never-seen"], "to": ["self"]},
            ], persist=False)
            node._unknown_route_since["r-old"] = time.monotonic() - 90.0
            node._refresh_route_staleness()
            result = node.purge_stale_routes()
            ids = [r["id"] for r in node.routes]
            self.assertNotIn("r-old", ids, "真 missing 才可以清")
            self.assertIn("r-live", ids, "活路由一律不能动")
            self.assertEqual(result.get("removed"), ["r-old"])
        finally:
            node.stop()

    # ---- 第 8 条：挂断后卡片/诊断/实际秒数对齐 ----
    def test_hang_seconds_keep_ticking_and_clear_when_audio_returns(self) -> None:
        node = self._node()
        try:
            node._auto_listen_hangs["p-1"] = {
                "node_id": "p-1", "name": "phone", "audio_silence_s": 4.2,
                "heartbeat_s": 4.5, "threshold_s": 4.0, "at": time.time() - 26.0,
                "route_kept": True,
            }
            hang = node.auto_listen_state()["hangs"][0]
            self.assertGreaterEqual(hang["audio_silence_s"], 29.0,
                                    "截图过了 30 秒，诊断数字必须跟着涨，不能停在判定那一刻")
            self.assertIn("heartbeat_s", hang)
            # 新的音频包一到 → 旧的挂断记录必须立刻作废（否则一直显示"已挂断"）
            node.config.smart_link = ["p-1"]
            node._queue_auto_listen("p-1", "phone", "192.168.0.100")
            self.assertNotIn("p-1", node._auto_listen_hangs)
        finally:
            node.stop()

    # ---- 第 11 条：首个请求/首包即接，不等二十秒 ----
    # ---- 第 14 条：左进右出 + 颜色只跟链路种类 + 自环不画 ----
    # ---- 第 2 档：手机静音但继续送（用户已授权，唯一允许动系统音量的一条路径）----


class Test20261104V226(unittest.TestCase):
    """★ 2026-11-04（PC v2.26）：真机 v2.26 诊断包里的 4 条。

    1) 监控页仍有两条指向旧身份的幽灵路由（b1fbc20c / 5e65addb），只空转；
    2) 手机 2.14 明明发 vol，PC 却显示"未上报"（键没对齐）；
    3) 蓝牙 4 条交叉命名，端点按子串匹配挂到别的设备名下；
    4) 回环提示是英文，用户不知道怎么处置。
    """

    def _node(self):
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        cfg = Config()
        cfg.node_id = "20e66011-94c5-4fd2-98ab-6a5c488ed993"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        cfg.smart_link = []
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        return node

    def _phone(self, node, first_id="b1fbc20c-b560-4885-8ed4-62296354d54a"):
        """先登记旧身份，再登记当前身份（同一 device_id / 同一 host）→ aliasIds 生效。"""
        node.registry.update({"wl": 1, "id": first_id, "name": "M332BF-e9b8",
                              "audio_port": 47831, "web_port": 0,
                              "device_id": "dev-m332bf"}, "192.168.0.100")
        node.registry.update({"wl": 1, "id": "5e65addb-2edb-47dd-94c8-1398a7a9843e",
                              "name": "M332BF-e9b8", "audio_port": 47831, "web_port": 0,
                              "device_id": "dev-m332bf"}, "192.168.0.100")
        node.registry.update({"wl": 1, "id": "e9b8cc51-f1a3-4aae-9bb9-b2a47bb0797a",
                              "name": "M332BF-e9b8", "audio_port": 47831, "web_port": 0,
                              "device_id": "dev-m332bf"}, "192.168.0.100")
        return node

    # ---- 第 1 条：旧身份路由自动改写 + 合并重复 + 监控页可操作 ----
    def test_ghost_routes_are_rewritten_to_live_identity_and_deduped(self) -> None:
        node = self._node()
        try:
            self._phone(node)
            node.set_routes([
                {"id": "68c622a3", "from": [node.node_id],
                 "to": ["b1fbc20c-b560-4885-8ed4-62296354d54a"]},
                {"id": "4eecefd4", "from": [node.node_id],
                 "to": ["5e65addb-2edb-47dd-94c8-1398a7a9843e"]},
            ], persist=False)
            result = node.normalize_route_identities()
            self.assertGreaterEqual(result["changed"], 1, "旧 id 必须被改写")
            self.assertEqual(len(node.routes), 1,
                             "改写后两条完全相同的路由必须只留一条，否则手机会收到两份")
            self.assertEqual(node.routes[0]["to"], ["dev-m332bf"],
                             "改写目标 = identity 归一的 device_id")
            log = node.status()["identity"]["route_rewrites"]
            self.assertTrue(any(item.get("old") in
                                ("b1fbc20c-b560-4885-8ed4-62296354d54a",
                                 "5e65addb-2edb-47dd-94c8-1398a7a9843e") for item in log),
                            "诊断里能查到被改写的旧 id")
        finally:
            node.stop()

    def test_missing_route_can_be_repaired_to_the_only_online_peer(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "e9b8cc51-f1a3-4aae-9bb9-b2a47bb0797a",
                                  "name": "M332BF-e9b8", "audio_port": 47831, "web_port": 0,
                                  "device_id": "dev-m332bf"}, "192.168.0.100")
            node.set_routes([{"id": "ghost", "from": [node.node_id],
                              "to": ["b1fbc20c-b560-4885-8ed4-62296354d54a"]}],
                            persist=False)
            result = node.repair_route_identity("ghost")
            self.assertTrue(result.get("ok"), "只有一台在线对端时必须允许一键修复")
            self.assertEqual(result.get("target"), "dev-m332bf", "改写目标是归一后的 device_id")
            self.assertEqual(node.routes[0]["to"], ["dev-m332bf"])
            self.assertTrue(any(item.get("field") == "manual-repair"
                                for item in node.status()["identity"]["route_rewrites"]),
                            "人工确认的修复也要记进诊断")
        finally:
            node.stop()

    def test_monitor_missing_route_is_actionable_not_a_bare_unreachable_row(self) -> None:
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        try:
            node.set_routes([{"id": "ghost", "from": [node.node_id],
                              "to": ["dead-beef-0000-0000-000000000000"]}],
                            persist=False)
            # missing 要连续 60 秒解析不到才成立（见 _refresh_route_staleness 注释）。
            node._unknown_route_since["ghost"] = time.monotonic() - 61
            node._refresh_route_staleness()
            flows = AudioMixingApi(node).monitor().get("flows") or []
            ghost = [f for f in flows if str(f.get("route_id")) == "ghost"]
            self.assertTrue(ghost, "失效路由仍要出现在监控页（否则用户没法清）")
            row = ghost[0]
            self.assertNotIn("不可达", str(row.get("state")), "不允许裸的不可达行")
            self.assertIn("可清理", str(row.get("state")), "必须明确告诉用户能清理")
            self.assertEqual(row.get("action"), "清理失效路由", "按钮必须写清是清理")
            self.assertTrue(row.get("disconnect"), "必须有可点击的清理动作")
            self.assertIn("不会动 Windows 蓝牙配对", str(row.get("hint")),
                          "清理只删本机配置，表达要准确")
        finally:
            node.stop()

    # ---- 第 2 条：vol 在 identity 改名后仍能命中 ----
    def test_peer_volume_follows_alias_identity_and_reports_hit_key(self) -> None:
        node = self._node()
        try:
            self._phone(node)
            node._handled_stats_at = 0.0
            node._control_messages = lambda: [{
                "_type": "STATS", "_at": 1.0,
                "_from": "192.168.0.100:47831",
                # stats 用**当前** node id，而列表里的记录 node_id 仍是先登记的旧 id。
                "node": "e9b8cc51-f1a3-4aae-9bb9-b2a47bb0797a",
                "vol": 0.25, "name": "M332BF-e9b8",
            }]
            node._handle_peer_requests()
            peers = node.status()["peers"]
            phone = [p for p in peers if str(p.get("host")) == "192.168.0.100"][0]
            self.assertEqual(phone["media_vol"], 0.25,
                             "identity 改名后 vol 仍必须命中（不能显示未上报）")
            self.assertTrue(phone["media_vol_key"], "诊断必须写出命中的键")
            self.assertIn(phone["media_vol_key"], phone["media_vol_keys"],
                          "命中键必须包含在查过的键列表里")
            self.assertTrue(phone["media_vol_keys"], "诊断要列出查过的全部键")
            # host 兜底：只写 host 键也要能取到（stats 的 node 完全陌生时靠它）。
            node._peer_volume.clear()
            node._peer_volume[str(phone["host"])] = (0.3, time.monotonic())
            self.assertEqual(node._peer_media_volume_for_node(phone["node_id"]), 0.3,
                             "只按 host 存的 vol 也必须能查到")
            dbg = node.status()["peer_volume_debug"]
            self.assertEqual(dbg["last"]["vol"], 0.25, "最近一次原始上报要能查到")
            self.assertIn("192.168.0.100", dbg["last"]["keys"], "原始上报的存储键要能查到")
        finally:
            node.stop()

    # ---- 第 3 条：蓝牙同 MAC 合并、端点按词边界匹配、只清本程序记录 ----
    def test_bt_merge_same_address_and_keep_different_names_apart(self) -> None:
        from audiomixing.bluetooth import merge_paired_devices

        rows = [
            {"id": "old-1", "address": "AA:BB:CC:DD:EE:FF", "name": "瘾控",
             "state": "Closed", "held": False, "endpoint": False, "hfp": False, "link": "off"},
            {"id": "new-1", "address": "aa-bb-cc-dd-ee-ff", "name": "瘾控",
             "state": "Closed", "held": False, "endpoint": False, "hfp": False, "link": "off"},
            {"id": "pad", "address": "11:22:33:44:55:66", "name": "瘾控的Redmi Pad SE",
             "state": "Closed", "held": False, "endpoint": False, "hfp": False, "link": "off"},
        ]
        merged = merge_paired_devices(rows)
        self.assertEqual(len(merged), 2, "同 MAC 的两条必须合并；不同名字/地址不合并")
        group = [m for m in merged if m["name"] == "瘾控"][0]
        self.assertEqual(group["merged_count"], 2)
        self.assertEqual(sorted(group["ids"]), ["new-1", "old-1"])
        self.assertFalse(any(m["name"] == "瘾控的Redmi Pad SE" and m.get("merged_count", 1) > 1
                             for m in merged), "名字包含关系不是强证据，不能误合并")

    def test_bt_endpoint_matching_uses_a_word_boundary_not_substring(self) -> None:
        # ★ 2.52.16：端点匹配走 Python（`_endpoint_name_matches`），
        #   名字前后必须是开头/空白/左括号 与 空白/右括号/结尾。
        from audiomixing import bluetooth
        self.assertTrue(bluetooth._endpoint_name_matches("瘾控", "瘾控 (A2DP SNK)"))
        self.assertTrue(bluetooth._endpoint_name_matches("Pad SE", "Redmi Pad SE A2DP SNK"))
        self.assertFalse(bluetooth._endpoint_name_matches("瘾控", "瘾控的Redmi Pad SE A2DP SNK"),
                         "短名字是长名字的前缀时不能按子串命中")
        self.assertFalse(bluetooth._endpoint_name_matches("A", "A的平板 A2DP SNK"))

    def test_bt_cleanup_is_honest_about_windows_pairings(self) -> None:
        import tempfile
        from pathlib import Path
        from audiomixing import bluetooth

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            # 助手状态文件名 = _key(device_id)（sha1 前 12 位），不是原始 id。
            (state / ("%s.keep" % bluetooth._key("old-1"))).write_text("", encoding="utf-8")
            (state / ("%s.status" % bluetooth._key("new-1"))).write_text("{}", encoding="utf-8")
            with mock.patch.object(bluetooth, "_STATE_DIR", state), \
                    mock.patch.object(bluetooth, "list_devices",
                                      return_value=[{"id": "new-1", "name": "瘾控"}]):
                result = bluetooth.cleanup_stale_records()
            self.assertEqual(result["removed"], 1, "只清当前列表里已不存在的旧记录")
            self.assertIn("Windows", result["note"], "必须写明 Windows 配对要用户自己去删")
            self.assertIn("设置", result["note"], "给出具体去处")

    # ---- 第 4 条：英文回环提示改中文 ----
class TestV27Regressions(unittest.TestCase):
    """★ v2.27 回归：音量只乘一次、重复路由收敛、广播只走频道、关系合并/拆分、自启隔离。"""

    def _node(self):
        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        return node

    # ---- Bug-1：手机声明「采集已在音量之后」→ 电脑不能再乘 vol ----
    def test_declared_capture_volume_is_not_multiplied_again(self) -> None:
        node = self._node()
        try:
            node.receiver.control_messages.append({
                "t": "stats", "node": "phone-1", "name": "手机", "_type": "STATS",
                "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                "vol": 0.5, "vol_in_capture": True,
            })
            node._handle_peer_requests()
            self.assertTrue(node._peer_vol_declared.get("phone-1"),
                            "手机 2.16 的声明必须落地")
            factor, note = node._volume_factor_for(
                0.5, node._volume_verdict_for(["phone-1"]))
            self.assertEqual(factor, 1.0, "采集端已带音量 → 电脑的乘数必须是 1.0（不再平方衰减）")
            self.assertIn("已衰减", note)
            # 对照组：没声明的老手机仍是 vol 乘一次（行为不变）
            self.assertEqual(node._volume_factor_for(0.5, None)[0], 0.5)
        finally:
            node.stop()

    # ---- 2026-11-08（用户方案）：外放档 / 静音档都由手机处理一次，电脑恒不叠乘 ----
    def test_external_and_silent_send_modes_are_never_multiplied_again(self) -> None:
        node = self._node()
        try:
            for source, in_capture in (("external", False), ("silent", True)):
                node.receiver.control_messages.append({
                    "t": "stats", "node": "phone-mode", "name": "手机", "_type": "STATS",
                    "_from": "198.51.100.12:47831", "_at": time.monotonic(),
                    "vol": 0.5, "vol_in_capture": in_capture,
                    "vol_mode": source, "vol_source": source,
                    "vol_policy": "internal_only",
                })
                node._handle_peer_requests()
                self.assertEqual(node._peer_vol_source.get("phone-mode"), source)
                self.assertTrue(node._peer_vol_declared.get("phone-mode"))
                factor, note = node._volume_factor_for(
                    0.5, node._volume_verdict_for(["phone-mode"]), source)
                self.assertEqual(factor, 1.0,
                                 "%s 档手机已经处理过一次，电脑必须恒为 1.0" % source)
                self.assertIn("不叠加", note)
            # 切档后声明和字段必须同步变化（模拟手机端下一轮统计包）
            node.receiver.control_messages.append({
                "t": "stats", "node": "phone-mode", "name": "手机", "_type": "STATS",
                "_from": "198.51.100.12:47831", "_at": time.monotonic(),
                "vol": 0.5, "vol_in_capture": False,
                "vol_mode": "external", "vol_source": "external",
                "vol_policy": "last_nonzero",
            })
            node._handle_peer_requests()
            self.assertEqual(node._peer_vol_source.get("phone-mode"), "external")
            self.assertEqual(node._peer_vol_policy.get("phone-mode"), "last_nonzero")
        finally:
            node.stop()

    def test_silent_volume_policy_setting_pushes_a_control_packet(self) -> None:
        node = self._node()
        try:
            # ★ 2.42.3 修复（真机第 3 条）：默认 last_nonzero —— 静音档要跟随手机音量。
            self.assertEqual(node.config.phone_silent_vol_policy, "last_nonzero",
                             "默认必须是 last_nonzero（静音档乘手机当前音量）")
            self.assertEqual(node.set_phone_silent_vol_policy("last_nonzero"), "last_nonzero")
            self.assertEqual(node.config.phone_silent_vol_policy, "last_nonzero")
            self.assertGreaterEqual(node._silent_policy_seq, 1)
            self.assertEqual(node.set_phone_silent_vol_policy("bogus"), "last_nonzero")
            # 旧值 internal_only 也归一到 last_nonzero（老配置/老面板都还能调）。
            self.assertEqual(node.set_phone_silent_vol_policy("internal_only"), "last_nonzero")
        finally:
            node.stop()

    def test_peer_row_exposes_send_mode_and_multiplier_source(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "phone-row", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.13")
            node.receiver.control_messages.append({
                "t": "stats", "node": "phone-row", "name": "手机", "_type": "STATS",
                "_from": "198.51.100.13:47831", "_at": time.monotonic(),
                "vol": 0.25, "vol_in_capture": True,
                "vol_mode": "silent", "vol_source": "silent",
                "vol_policy": "internal_only",
            })
            node._handle_peer_requests()
            row = next(p for p in node._peers_with_media_volume()
                       if p["node_id"] == "phone-row")
            self.assertEqual(row["vol_source"], "silent")
            self.assertEqual(row["vol_mode"], "silent")
            self.assertEqual(row["vol_policy"], "internal_only")
            self.assertTrue(row["vol_in_capture"], "静音档必须报 true")
            self.assertEqual(row["volume_factor"], 1.0)
            self.assertIn("静音档", row["volume_note"])
        finally:
            node.stop()

    # ---- Bug-3.1：同端点重复路由收敛，删一次就干净 ----
    def test_duplicate_routes_collapse_and_one_delete_clears_them(self) -> None:
        node = self._node()
        try:
            node.set_routes([
                {"id": "old", "from": ["peer-1"], "to": ["self"]},
                {"id": "new", "from": ["peer-1"], "to": ["self"]},
            ], persist=False)
            self.assertEqual([r["id"] for r in node.routes], ["old"],
                             "语义相同的两条路由只能留一条")
            node.set_routes([], persist=False)
            self.assertEqual(node.routes, [], "取消收听点一次就该清干净")
        finally:
            node.stop()

    # ---- Bug-3.2：广播时只认频道「只听」，不被具名/自动路由绕过 ----
    def test_broadcast_peer_only_uses_the_channel_route(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "phone-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            node.set_routes([
                {"id": "chan", "from": ["*"], "to": ["self"]},
                {"id": "named", "from": ["phone-1"], "to": ["self"]},
            ], persist=False)
            node.receiver.control_messages.append({
                "t": "stats", "node": "phone-1", "_type": "STATS",
                "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                "send_mode": 1, "broadcast": True,
            })
            node._handle_peer_requests()
            self.assertEqual(node.routes_for_sender("phone-1"), {"chan"},
                             "广播时必须只走频道那条；残留具名路由不能再放一遍")
            # 没开「只听」时，广播流一条路由都不该命中（否则就是「没开只听也能听到」）
            node.set_routes([{"id": "named", "from": ["phone-1"], "to": ["self"]}],
                            persist=False)
            self.assertEqual(node.routes_for_sender("phone-1"), set(),
                             "广播没有频道路由 → 静音，不能借具名路由偷放")
        finally:
            node.stop()

    # ---- ★ 2026-11-06（Q2）：广播 → 只听，必须有明确证据，不能靠"猜" ----
    def test_broadcast_beacon_alone_is_accepted_by_a_listening_node(self) -> None:
        """手机的 STATS 可能只发给"它正在送的目标"，切换瞬间本机可能还拿着旧的
        "点对点"声明。信标里自报的 broadcast 必须能单独把准入打开。"""
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "phone-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0,
                                  "send_mode": 1, "broadcast": True}, "198.51.100.10")
            node.set_routes([{"id": "chan", "from": ["*"], "to": ["self"]}],
                            persist=False)
            # 5 秒前的旧控制消息说"点对点"，信标是刚收到的"广播" → 取信标
            node.receiver.control_messages.append({
                "t": "stats", "node": "phone-1", "_type": "STATS",
                "_from": "198.51.100.10:47831", "_at": time.monotonic() - 5.0,
                "send_mode": 1, "broadcast": False,
            })
            node._handle_peer_requests()
            self.assertTrue(node._stream_is_accepted("phone-1"),
                            "信标明确写着广播 → 只听必须放行（不能拿旧点对点声明拒收）")
            # 同一台设备改成点对点且没有具名路由 → 必须拒收（只听≠放行点对点）
            node.registry.update({"wl": 1, "id": "phone-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0,
                                  "send_mode": 1, "broadcast": False}, "198.51.100.10")
            self.assertFalse(node._stream_is_accepted("phone-1"),
                             "点对点没有具名路由时必须拦住")
        finally:
            node.stop()

    def test_send_mode_declaration_matches_through_identity_aliases(self) -> None:
        """现场做过身份归一（旧 id → 新 id）。声明按旧 id 存、音频包按新 id 查时，
        旧实现查不到就退回"按点对点拒收"。现在必须能通过别名互相命中。"""
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "phone-new", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            peer = node.registry.get("phone-new")
            node.registry._add_alias(peer, "phone-old")
            node.set_routes([{"id": "chan", "from": ["*"], "to": ["self"]}],
                            persist=False)
            node.receiver.control_messages.append({
                "t": "stats", "node": "phone-old", "_type": "STATS",
                "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                "send_mode": 1, "broadcast": True,
            })
            node._handle_peer_requests()
            self.assertTrue(node._stream_is_accepted("phone-new"),
                            "按新 id 查也必须看到旧 id 存下的广播声明")
            self.assertTrue(node._stream_is_accepted("phone-old"))
        finally:
            node.stop()

    # ---- ★ 2026-11-06（Q5）：蓝牙卡片"未到"与布尔 True 不能同时出现 ----
    def test_closed_bt_channel_never_reports_media_link_true(self) -> None:
        from audiomixing import bluetooth

        with tempfile.TemporaryDirectory() as tmp:
            state = pathlib.Path(tmp)
            key = bluetooth._key("dev-1")
            (state / ("%s.keep" % key)).write_text("", encoding="utf-8")
            (state / ("%s.pid" % key)).write_text(str(os.getpid()), encoding="utf-8")
            (state / ("%s.status" % key)).write_text("open:Closed", encoding="utf-8")
            row = {"id": "dev-1", "name": "瘾控", "link": "off", "held": False,
                   "endpoint": True, "state": "Closed"}
            with mock.patch.object(bluetooth, "_STATE_DIR", state), \
                    mock.patch.object(bluetooth, "_endpoint_state_from_registry",
                                      return_value=False):
                out = bluetooth._apply_live_states([dict(row)])[0]
            self.assertEqual(out["link"], "waiting")
            self.assertFalse(out["endpoint"],
                             "文案说'媒体音频未到'时，手机媒体链路不能还是 True")
            self.assertTrue(out["held"], "辅助进程还在，这个布尔可以保留")
            with mock.patch.object(bluetooth, "_STATE_DIR", state), \
                    mock.patch.object(bluetooth, "_endpoint_state_from_registry",
                                      return_value=True):
                out = bluetooth._apply_live_states([dict(row)])[0]
            self.assertEqual(out["link"], "connected",
                             "注册表里端点 active → 媒体音频确实到了，必须报连接")
            self.assertTrue(out["endpoint"])

    # ---- 第 6 条：拖动合并 / 拆开 ----
    def test_relation_merge_and_split_round_trip(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "198.51.100.10")
            out = node.relation_merge("bt:手机蓝牙", "peer-1")
            self.assertTrue(out.get("ok"), out)
            self.assertEqual(out.get("kind"), "relation")
            self.assertEqual(node.config.relation_merges[-1]["peer"], "peer-1")
            self.assertEqual(node.config.relation_merges[-1]["bt"], "手机蓝牙")
            self.assertIn("relation_merges", node.status().get("identity", {}),
                          "状态接口要把合并结果交给页面回填")
            out = node.relation_split("bt:手机蓝牙")
            self.assertTrue(out.get("ok"), out)
            self.assertEqual(node.config.relation_merges, [])
        finally:
            node.stop()

    # ---- Bug-3.1：手动删掉收听路由后，智连必须一起关，下一包统计不能再建回来 ----
    def test_deleting_a_listen_route_turns_smart_link_off(self) -> None:
        from audiomixing import webui

        node = self._node()
        try:
            node.config.smart_link = ["peer-1"]
            node.set_routes([{"id": "mine", "from": ["peer-1"], "to": ["self"]}],
                            persist=False)
            api = webui.AudioMixingApi.__new__(webui.AudioMixingApi)
            api.node = node
            api._note_manual_auto_close(list(node.routes))
            self.assertNotIn("peer-1", node.config.smart_link,
                             "删掉收听路由必须同时关智连，否则 2 秒后又被自动建回来")
            node.set_routes([], persist=False)      # 页面上的删除动作
            node.receiver.control_messages.append({
                "t": "stats", "node": "peer-1", "_type": "STATS",
                "_from": "198.51.100.10:47831", "_at": time.monotonic(),
                "want_listen": True,
            })
            node._handle_peer_requests()
            self.assertEqual(node.routes, [],
                             "智连关掉后，对端继续请求也不能再偷偷打开收听")
        finally:
            node.stop()

    # ---- 新 UI：开机自启动默认关，开启才写 HKCU Run，关闭要删值 ----
    def test_autostart_only_touches_the_run_key_when_enabled(self) -> None:
        node = self._node()
        try:
            self.assertFalse(node.config.launch_at_login)
            self.assertFalse(node.config.to_json()["launch_at_login"])
        finally:
            node.stop()

        from audiomixing import webui

        written: dict[str, str] = {}

        class _Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def _open_key(root, path, reserved=0, access=0):
            return _Key()

        # ★ 2026-11-06（Q4）：Windows 注册表值名**不区分大小写**。旧的 fake 用普通
        #   dict（区分大小写），于是 `DeleteValue("audiomixing")` 被当成没命中、
        #   真机上却会把刚写进去的 `AudioMixing` 一起删掉。这里按小写键模拟真机，
        #   旧实现会在这条用例上直接报 [WinError 2]。
        def _set_value_ex(key, name, reserved, typ, value):
            written[str(name).lower()] = value

        def _delete_value(key, name):
            k = str(name).lower()
            if k not in written:
                raise FileNotFoundError(name)
            del written[k]

        def _query_value_ex(key, name):
            k = str(name).lower()
            if k not in written:
                raise FileNotFoundError(name)
            return written[k], 1

        fake = types.SimpleNamespace(
            HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, KEY_QUERY_VALUE=4, REG_SZ=1,
            OpenKey=_open_key, SetValueEx=_set_value_ex, DeleteValue=_delete_value,
            QueryValueEx=_query_value_ex)
        with mock.patch.dict(sys.modules, {"winreg": fake}), \
                mock.patch.object(webui.sys, "platform", "win32"):
            ok, err = webui.set_windows_autostart(True)
            self.assertTrue(ok, err)
            self.assertIn("serve", written[webui._AUTOSTART_VALUE.lower()],
                          "登录后启动必须用 serve（后台就绪，不弹面板）")
            ok, err = webui.set_windows_autostart(False)
            self.assertTrue(ok, err)
            self.assertEqual(written, {}, "关闭自启动必须删掉 Run 值")

    # ---- ★ 2026-11-06（第 5 条）：自启动必须写外层 exe，不能写 onefile 临时目录 ----
    def test_autostart_uses_the_outer_exe_not_the_onefile_temp_python(self) -> None:
        """真机根因：Nuitka 不设 sys.frozen，旧代码走开发分支写进 onefile 临时目录。

        临时目录退出即删，所以注册表里那条 `...\\onefile_xxx\\python.exe ... launcher.py`
        下次开机必然不存在 —— 用户勾了自启动、开机不起。这里验证修复后写的是
        **外层 exe**，且带引号、带 `serve`。
        """
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v2.29.exe"
            exe.write_bytes(b"fake")
            ghost = pathlib.Path(tmp) / "onefile_123" / "python.exe"
            ghost.parent.mkdir()
            ghost.write_bytes(b"fake")

            class _Compiled:
                original_argv0 = str(exe)

            webui.__compiled__ = _Compiled()
            try:
                with mock.patch.object(sys, "executable", str(ghost)), \
                        mock.patch.object(sys, "argv", [str(exe), "serve"]), \
                        mock.patch.dict(os.environ, {"NUITKA_ONEFILE_PARENT": ""}):
                    self.assertEqual(webui._program_exe_path(), str(exe),
                                     "必须认出外层的 exe，而不是临时 python.exe")
                    cmd = webui._autostart_command()
                    self.assertEqual(cmd, '"%s" serve' % exe)
                    self.assertNotIn("onefile_", cmd)
                    self.assertNotIn("python.exe", cmd)
            finally:
                del webui.__compiled__

    # ---- ★ v2.36（用户）：两种自启动方式互斥，换方式先清旧的，别开机起两次 ----
    def test_autostart_methods_are_mutually_exclusive(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "AudioMixing-v2.36.exe"
            exe.write_bytes(b"fake")
            startup_dir = pathlib.Path(tmp) / "Startup"

            class _Compiled:
                original_argv0 = str(exe)

            order: list[str] = []

            def _del_reg():
                order.append("reg-del")
                return True, ""

            def _del_lnk():
                order.append("lnk-del")
                return True, ""

            def _write_lnk(spec):
                order.append("lnk-write")
                return True, ""

            webui.__compiled__ = _Compiled()
            written: dict[str, str] = {}

            class _Key:
                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            def _set_value_ex(key, name, reserved, typ, value):
                written[str(name).lower()] = value

            def _delete_value(key, name):
                written.pop(str(name).lower(), None)

            def _query_value_ex(key, name):
                k = str(name).lower()
                if k not in written:
                    raise FileNotFoundError(name)
                return written[k], 1

            fake = types.SimpleNamespace(
                HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, KEY_QUERY_VALUE=4, REG_SZ=1,
                OpenKey=lambda *a, **k: _Key(), SetValueEx=_set_value_ex,
                DeleteValue=_delete_value, QueryValueEx=_query_value_ex)
            try:
                with mock.patch.dict(sys.modules, {"winreg": fake}), \
                        mock.patch.object(webui.sys, "platform", "win32"), \
                        mock.patch.dict(os.environ, {"AUDIOMIXING_STARTUP_DIR": str(startup_dir)}), \
                        mock.patch.object(webui, "_delete_registry_values", _del_reg), \
                        mock.patch.object(webui, "_delete_startup_lnk", _del_lnk), \
                        mock.patch.object(webui, "_write_startup_lnk", _write_lnk), \
                        mock.patch.object(webui, "startup_state",
                                          lambda: {"ok": True, "exists": True, "problem": ""}):
                    # 切到启动文件夹：必须先删注册表值，再写 .lnk
                    order.clear()
                    ok, err = webui.set_windows_autostart(True, "startup")
                    self.assertTrue(ok, err)
                    self.assertEqual(order, ["reg-del", "lnk-write"],
                                     "换方式必须先清掉注册表值，再写快捷方式")

                    # 切回注册表：必须先删 .lnk，再写 Run 值
                    order.clear()
                    ok, err = webui.set_windows_autostart(True, "registry")
                    self.assertTrue(ok, err)
                    self.assertEqual(order[0], "lnk-del",
                                     "换方式必须先清掉启动文件夹快捷方式")
                    self.assertIn(webui._AUTOSTART_VALUE.lower(), written)

                    # 关闭：两种方式都清（这里两个删除函数是打桩的，只看调用顺序）
                    order.clear()
                    ok, err = webui.set_windows_autostart(False, "registry")
                    self.assertTrue(ok, err)
                    self.assertEqual(order, ["reg-del", "lnk-del"])
            finally:
                del webui.__compiled__

    # ---- ★ v2.36：快捷方式 target 必须是外层 exe，绝不能进 onefile_ / Temp ----
    def test_startup_shortcut_target_never_points_into_onefile_temp(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "AudioMixing-v2.36.exe"
            exe.write_bytes(b"fake")
            ghost = pathlib.Path(tmp) / "onefile_123" / "python.exe"
            ghost.parent.mkdir()
            ghost.write_bytes(b"fake")

            class _Compiled:
                original_argv0 = str(exe)

            webui.__compiled__ = _Compiled()
            try:
                with mock.patch.object(sys, "executable", str(ghost)), \
                        mock.patch.object(sys, "argv", [str(exe), "serve"]), \
                        mock.patch.dict(os.environ, {"NUITKA_ONEFILE_PARENT": ""}):
                    spec = webui._startup_spec()
                    self.assertEqual(spec.get("target"), str(exe),
                                     "target 必须是用户双击的那颗 exe")
                    self.assertEqual(spec.get("arguments"), "serve")
                    self.assertEqual(spec.get("workdir"), str(exe.parent))
                    low = spec["target"].lower()
                    self.assertNotIn("onefile_", low)
                    self.assertNotIn("python.exe", low)
                    self.assertFalse(webui._in_onefile_temp(spec["target"]),
                                     "快捷方式 target 不能是 onefile 临时目录")
            finally:
                del webui.__compiled__

            # 认不出外层 exe 时宁可不写：绝不允许把临时目录写进启动文件夹。
            webui.__compiled__ = types.SimpleNamespace(original_argv0=str(ghost))
            try:
                with mock.patch.object(sys, "argv", [str(ghost)]), \
                        mock.patch.object(sys, "executable", str(ghost)):
                    self.assertEqual(webui._startup_spec(), {})
            finally:
                del webui.__compiled__

    # ---- ★ v2.36：真实状态读取（注册表 + 启动文件夹各读一遍） ----
    def test_autostart_state_reads_real_registry_and_startup_folder(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "AudioMixing-v2.36.exe"
            exe.write_bytes(b"fake")
            startup_dir = pathlib.Path(tmp) / "Startup"
            startup_dir.mkdir()
            lnk = startup_dir / webui._STARTUP_LNK_NAME

            class _Compiled:
                original_argv0 = str(exe)

            written = {"audiomixing": '"%s" serve' % exe}

            class _Key:
                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            def _query_value_ex(key, name):
                k = str(name).lower()
                if k not in written:
                    raise FileNotFoundError(name)
                return written[k], 1

            fake = types.SimpleNamespace(
                HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, KEY_QUERY_VALUE=4, REG_SZ=1,
                OpenKey=lambda *a, **k: _Key(), QueryValueEx=_query_value_ex,
                SetValueEx=lambda *a, **k: None, DeleteValue=lambda *a, **k: None)
            webui.__compiled__ = _Compiled()
            try:
                with mock.patch.dict(sys.modules, {"winreg": fake}), \
                        mock.patch.object(webui.sys, "platform", "win32"), \
                        mock.patch.dict(os.environ, {"AUDIOMIXING_STARTUP_DIR": str(startup_dir)}):
                    state = webui.autostart_state("registry")
                    self.assertTrue(state["registry"]["exists"])
                    self.assertTrue(state["registry"]["ok"])
                    self.assertFalse(state["startup"]["exists"])
                    self.assertTrue(state["enabled"])
                    self.assertTrue(state["ok"])

                    # 启动文件夹里有快捷方式但指向别处 → 必须如实报"不一致"
                    lnk.write_bytes(b"fake lnk")
                    with mock.patch.object(
                            webui, "_powershell",
                            lambda script, timeout=25.0: (0, '{"target":"C:\\\\Other\\\\x.exe","arguments":"serve"}')):
                        state = webui.autostart_state("startup")
                    self.assertTrue(state["startup"]["exists"])
                    self.assertFalse(state["startup"]["ok"])
                    self.assertIn("不是当前程序", state["startup"]["problem"])
                    self.assertIn("两种方式同时存在", state["problem"])
                    self.assertFalse(state["ok"])
            finally:
                del webui.__compiled__

    # ---- ★ v2.37：serve 模式（开机自启）必须留下"已启动"日志，否则无法验证 ----
    def test_service_log_writes_launcher_log(self) -> None:
        from audiomixing import cli
        from audiomixing.config import config_path

        log = config_path().with_name("launcher.log")
        if log.exists():
            log.unlink()
        cli._service_log("单元测试：已启动 http://127.0.0.1:17800")
        self.assertTrue(log.exists(), "serve 模式应把启动记录写进 launcher.log")
        text = log.read_text(encoding="utf-8")
        self.assertIn("[serve]", text)
        self.assertIn("已启动 http://127.0.0.1:17800", text)

    # ---- ★ Q1（2026-11-16）：面板窗口无限多开 ----
    def test_panel_open_action_prefers_raise_then_skip(self) -> None:
        import audiomixing_launcher as launcher

        self.assertEqual(launcher.panel_open_action(0, False), "open")
        self.assertEqual(launcher.panel_open_action(0, True), "skip",
                         "Edge 进程在但标题认不出时只能跳过，不能再开一个")
        self.assertEqual(launcher.panel_open_action(1, False), "raise")
        self.assertEqual(launcher.panel_open_action(3, True), "raise")

    def test_extra_panel_windows_keeps_one(self) -> None:
        import audiomixing_launcher as launcher

        self.assertEqual(launcher.extra_panel_windows([11, 22, 33], 11), [22, 33])
        self.assertEqual(launcher.extra_panel_windows([11], 11), [])
        self.assertEqual(launcher.extra_panel_windows([], 0), [])

    def test_panel_not_allowed_for_sandbox_or_explicit_flag(self) -> None:
        import audiomixing_launcher as launcher

        self.assertTrue(launcher.panel_allowed({}), "用户正常运行时允许弹面板")
        self.assertTrue(launcher.panel_allowed({"AUDIOMIXING_NO_PANEL": "0"}))
        self.assertFalse(launcher.panel_allowed({"AUDIOMIXING_HOME": "C:\\tmp\\sandbox"}),
                         "验证/单测沙箱不许在桌面留窗口")
        self.assertFalse(launcher.panel_allowed({"AUDIOMIXING_NO_PANEL": "1"}))
        self.assertFalse(launcher.panel_allowed({"AUDIOMIXING_NO_PANEL": "true"}))

    def test_tray_pick_panel_window_ignores_normal_browser(self) -> None:
        from audiomixing import tray

        windows = [
            (1, "微信"),
            (2, "Audio Mixing 监控 - 个人 - Microsoft Edge"),
            (3, "Audio Mixing · 局域网声音投射"),
            (4, "Audio Mixing 监控"),
        ]
        self.assertEqual(tray.pick_panel_window(windows), 3)
        self.assertEqual(tray.pick_panel_window([(1, "微信"), (2, "记事本")]), 0)

    def test_tray_open_url_raises_existing_window_without_spawning(self) -> None:
        from audiomixing import tray

        raised: list[int] = []
        with mock.patch.object(tray, "_panel_windows", return_value=[(77, "Audio Mixing 监控")]), \
                mock.patch.object(tray, "_raise_window", side_effect=raised.append), \
                mock.patch.object(tray.subprocess, "Popen",
                                  side_effect=AssertionError("已经有一个面板窗，不该再起新进程")):
            tray._open_url("http://127.0.0.1:17800/monitor")
        self.assertEqual(raised, [77])

    # ---- ★ Q2（2026-11-16）：多耳机画布页 + 锁系统默认播放 ----
    def _bare_node(self, config):
        from audiomixing.engine import AudioMixingNode

        node = AudioMixingNode.__new__(AudioMixingNode)
        node.config = config
        node._notes = []
        node.note = lambda text: node._notes.append(str(text))
        node.save_config = lambda *a, **k: None
        return node

    def test_split_multi_devices_turns_default_into_passthrough(self) -> None:
        from audiomixing.engine import split_multi_devices

        devices = [{"device": "耳机 A", "gain": 0.7, "delay_ms": 30},
                   {"device": "耳机 B", "gain": 1.0, "delay_ms": 0},
                   {"device": "耳机 A", "gain": 1.0, "delay_ms": 0}]
        wanted, passthrough = split_multi_devices(devices, "耳机 A")
        self.assertEqual([d["device"] for d in wanted], ["耳机 B"])
        self.assertTrue(passthrough["passthrough"])
        self.assertEqual(passthrough["name"], "耳机 A")
        # 清单里重复的默认设备也只能留下一条直出，不许再有复制记录。
        self.assertEqual(sum(1 for d in devices if d["device"] == "耳机 A"), 2)
        self.assertNotIn("耳机 A", [d["device"] for d in wanted])

    def test_split_multi_devices_keeps_per_device_app_source(self) -> None:
        """按 App 采音：每路选的 App 要跟着设备进 MultiOut；直出不带 App。"""
        from audiomixing.engine import split_multi_devices

        devices = [{"device": "耳机 A", "gain": 1.0, "delay_ms": 0,
                    "app_pid": 111, "app_name": "哔哩哔哩"},
                   {"device": "耳机 B", "gain": 1.0, "delay_ms": 0},
                   {"device": "扬声器 C", "gain": 1.0, "delay_ms": 0,
                    "app_pid": 333, "app_name": "Chrome"}]
        wanted, passthrough = split_multi_devices(devices, "扬声器 C")
        self.assertEqual(wanted[0]["app_pid"], 111)
        self.assertEqual(wanted[0]["app_name"], "哔哩哔哩")
        self.assertEqual(wanted[1]["app_pid"], 0)
        self.assertTrue(passthrough["passthrough"])
        self.assertNotIn("app_pid", passthrough, "直出设备不参与按 App 采集")

    def test_multiout_opens_one_capture_per_selected_app(self) -> None:
        """两个耳机各选一个 App：必须开两路采集，不能共用同一路。"""
        from audiomixing.audio.multiout import MultiOut

        class _Cap:
            error = ""
            blocks_read = 1

        class _Reader:
            def __init__(self) -> None:
                self.capture = _Cap()

            def read(self):
                from array import array
                return array("f")

            def stop(self) -> None:
                pass

        class _Hub:
            def __init__(self) -> None:
                self.specs: list[dict] = []

            def reader(self, spec, name=""):
                self.specs.append(dict(spec))
                return _Reader()

        class _Sink:
            def start(self) -> None:
                pass

            def write(self, block) -> None:
                pass

            def stop(self) -> None:
                pass

        class _Loop:
            def __init__(self, *a, **kw) -> None:
                self.pre_roll_ms = 0.0

            def start(self) -> None:
                pass

            def is_alive(self) -> bool:
                return True

        hub = _Hub()
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop), \
                mock.patch("audiomixing.audio.apps.supported", return_value=(True, "")), \
                mock.patch("audiomixing.audio.apps.list_audio_apps",
                           return_value={"apps": [{"pid": 111, "name": "哔哩哔哩"},
                                                  {"pid": 222, "name": "Chrome"}]}):
            out = MultiOut(hub)
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "耳机 A", "gain": 1.0, "delay_ms": 0,
                            "app_pid": 111, "app_name": "哔哩哔哩"},
                           {"device": "耳机 B", "gain": 1.0, "delay_ms": 0,
                            "app_pid": 222, "app_name": "Chrome"}])
            stats = out.stats()
        pids = [s.get("pid") for s in hub.specs]
        self.assertEqual(pids, [111, 222], "两路必须是两个不同的采集源")
        got = {d["name"]: d for d in stats["devices"]}
        self.assertEqual(got["耳机 A"]["app_pid"], 111)
        self.assertEqual(got["耳机 B"]["app_name"], "Chrome")
        self.assertTrue(all(d["fallback"] == "" for d in stats["devices"]))

    def _multiout_env(self):
        """2.42.1 多音源测试的最小环境：真 MixReader + 假读取器/播放端。"""
        from array import array

        class _Cap:
            error = ""
            blocks_read = 1

        class _Reader:
            def __init__(self, spec) -> None:
                self.spec = dict(spec)
                self.capture = _Cap()
                self.started = False

            @property
            def endpoint_name(self) -> str:
                return str(self.spec.get("name") or self.spec.get("device") or "src")

            def start(self) -> None:
                self.started = True

            def read(self):
                return array("f")

            def drain_nowait(self):
                return array("f")

            def stop(self) -> None:
                self.started = False

        class _Hub:
            def __init__(self) -> None:
                self.specs: list[dict] = []

            def reader(self, spec, name=""):
                self.specs.append(dict(spec))
                return _Reader(spec)

        class _Sink:
            def start(self) -> None:
                pass

            def write(self, block) -> None:
                pass

            def stop(self) -> None:
                pass

        class _Loop:
            def __init__(self, *a, **kw) -> None:
                self.pre_roll_ms = 0.0

            def start(self) -> None:
                pass

            def set_gain(self, value) -> None:
                pass

            def is_alive(self) -> bool:
                return True

        return _Hub(), _Sink, _Loop

    def test_multiout_one_device_mixes_two_app_sources(self) -> None:
        """★ 2.42.1：一台输出可以同时接 QQ音乐 + 哔哩哔哩，连几个混几个。"""
        from audiomixing.audio.multiout import MultiOut

        hub, _Sink, _Loop = self._multiout_env()
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop), \
                mock.patch("audiomixing.audio.apps.supported", return_value=(True, "")):
            out = MultiOut(hub)
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "耳机 B", "gain": 1.0, "delay_ms": 0,
                            "sources": [{"kind": "app", "pid": 111, "name": "QQ音乐"},
                                        {"kind": "app", "pid": 222, "name": "哔哩哔哩"}]}])
            stats = out.stats()
        self.assertEqual([s.get("pid") for s in hub.specs], [111, 222],
                         "两条音源必须各自开一路采集")
        dev = stats["devices"][0]
        self.assertEqual(dev["source_count"], 2)
        self.assertEqual(dev["source_kind"], "mix")
        self.assertEqual([s["name"] for s in dev["sources"]], ["QQ音乐", "哔哩哔哩"])
        self.assertTrue(dev["running"])

    def test_multiout_removing_one_source_leaves_other_and_never_desktop(self) -> None:
        """★ 2.42.1：断开一条线只摘这一条；另一条继续放，绝不改采桌面混音。"""
        from audiomixing.audio.multiout import MultiOut

        hub, _Sink, _Loop = self._multiout_env()
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop), \
                mock.patch("audiomixing.audio.apps.supported", return_value=(True, "")):
            out = MultiOut(hub)
            base = {"backend": "wasapi", "device": "扬声器", "loopback": True}
            out.configure(base, [{"device": "耳机 B", "gain": 1.0, "delay_ms": 0,
                                  "sources": [{"kind": "app", "pid": 111, "name": "QQ音乐"},
                                              {"kind": "app", "pid": 222, "name": "哔哩哔哩"}]}])
            out.configure(base, [{"device": "耳机 B", "gain": 1.0, "delay_ms": 0,
                                  "sources": [{"kind": "app", "pid": 111, "name": "QQ音乐"}]}])
            stats = out.stats()
        dev = stats["devices"][0]
        self.assertEqual(dev["source_count"], 1)
        self.assertEqual(int(dev["sources"][0]["pid"]), 111)
        self.assertEqual(dev["source_kind"], "app")
        self.assertTrue(dev["running"])
        self.assertFalse([s for s in hub.specs if s.get("kind") != "app"],
                         "任何时候都不许出现桌面混音采集")
        self.assertEqual(dev["fallback"], "")

    def test_multiout_no_sources_is_silent_not_desktop(self) -> None:
        """★ 2.42.1：一条线都没有时该设备静音，绝不能回落桌面混音。"""
        from audiomixing.audio.multiout import MultiOut

        hub, _Sink, _Loop = self._multiout_env()
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop):
            out = MultiOut(hub)
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "耳机 B", "gain": 1.0, "delay_ms": 0,
                            "sources": []}])
            stats = out.stats()
        dev = stats["devices"][0]
        self.assertEqual(dev["source_count"], 0)
        self.assertEqual(dev["source_kind"], "silent")
        self.assertEqual(dev["fallback"], "")
        self.assertTrue(dev["running"], "设备仍然打开，只是写静音")
        self.assertEqual(hub.specs, [], "没有音源就不该开任何采集（尤其是桌面混音）")

    def test_split_multi_devices_keeps_explicit_sources_and_empty_is_silent(self) -> None:
        """★ 2.42.1：显式 sources 原样保留；空数组 = 静音，不能补成桌面混音。"""
        from audiomixing.engine import split_multi_devices

        devices = [
            {"device": "耳机 A", "sources": [{"kind": "app", "pid": 1, "name": "A"},
                                             {"kind": "app", "pid": 2, "name": "B"}]},
            {"device": "耳机 B", "sources": []},
            {"device": "耳机 C"},
        ]
        wanted, _ = split_multi_devices(devices, "扬声器")
        self.assertEqual(len(wanted[0]["sources"]), 2)
        self.assertEqual(wanted[1]["sources"], [], "显式空音源必须保持为空（静音）")
        self.assertEqual(wanted[2]["sources"], [{"kind": "desktop"}],
                         "只有老配置（完全没有 sources 键）才补桌面混音")

    def test_multiout_app_capture_failure_drops_only_that_source(self) -> None:
        """★ 2.42.1：按 App 打不开时只摘掉这一条音源，**绝不回落桌面混音**。

        只有这一条音源时，设备保留但输出静音；原因写进状态（不静默）。
        """
        from audiomixing.audio.multiout import MultiOut

        class _Cap:
            error = ""

            def __init__(self, error: str = "") -> None:
                self.error = error
                self.blocks_read = 1

        class _Reader:
            def __init__(self, error: str = "") -> None:
                self.capture = _Cap(error)

            def read(self):
                from array import array
                return array("f")

            def stop(self) -> None:
                pass

        class _Hub:
            def __init__(self) -> None:
                self.specs: list[dict] = []

            def reader(self, spec, name=""):
                self.specs.append(dict(spec))
                # 第一次（按 App）失败，第二次（桌面混音）正常。
                return _Reader("这个 App 受保护" if spec.get("kind") == "app" else "")

        class _Sink:
            def start(self) -> None:
                pass

            def write(self, block) -> None:
                pass

            def stop(self) -> None:
                pass

        class _Loop:
            def __init__(self, *a, **kw) -> None:
                self.pre_roll_ms = 0.0

            def start(self) -> None:
                pass

            def is_alive(self) -> bool:
                return True

        hub = _Hub()
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop), \
                mock.patch("audiomixing.audio.apps.supported", return_value=(True, "")), \
                mock.patch("audiomixing.audio.apps.list_audio_apps",
                           return_value={"apps": [{"pid": 111, "name": "哔哩哔哩"}]}):
            out = MultiOut(hub)
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "耳机 A", "gain": 1.0, "delay_ms": 0,
                            "app_pid": 111, "app_name": "哔哩哔哩"}])
            stats = out.stats()
        dev = stats["devices"][0]
        self.assertIn("这个 App 受保护", dev["fallback"])
        self.assertEqual(dev["source_kind"], "silent", "打不开就静音，绝不回落桌面混音")
        self.assertEqual(dev["source_count"], 0)
        self.assertEqual(len(hub.specs), 1, "只试了这一条 App，没有再去采桌面混音")
        self.assertEqual(hub.specs[-1].get("kind"), "app")

    def test_multiout_paused_app_stays_on_process_loopback(self) -> None:
        """★ 2026-11-17：App 暂时没在出声，也不能改回桌面混音。

        用户完全可能先连好设备再点播放。进程回环对暂停的进程也能打开，只是先读到静音；
        这样不会出现"只连了 QQ音乐，却听到整个系统声音"。
        """
        from audiomixing.audio.multiout import MultiOut

        class _Reader:
            def __init__(self) -> None:
                from types import SimpleNamespace
                self.capture = SimpleNamespace(error="", blocks_read=1)

            def read(self):
                from array import array
                return array("f")

            def stop(self) -> None:
                pass

        class _Hub:
            def __init__(self) -> None:
                self.specs: list[dict] = []

            def reader(self, spec, name=""):
                self.specs.append(dict(spec))
                return _Reader()

        class _Sink:
            def start(self) -> None:
                pass

            def write(self, block) -> None:
                pass

            def stop(self) -> None:
                pass

        class _Loop:
            def __init__(self, *a, **kw) -> None:
                self.pre_roll_ms = 0.0

            def start(self) -> None:
                pass

            def is_alive(self) -> bool:
                return True

        hub = _Hub()
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop), \
                mock.patch("audiomixing.audio.apps.supported", return_value=(True, "")), \
                mock.patch("audiomixing.audio.apps.list_audio_apps",
                           return_value={"apps": []}):
            out = MultiOut(hub)
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "耳机 A", "gain": 1.0, "delay_ms": 0,
                            "app_pid": 999999, "app_name": "不存在的App"}])
            dev = out.stats()["devices"][0]
        self.assertEqual(dev["fallback"], "", "暂停不等于失败，不许回落")
        self.assertEqual(hub.specs[0].get("kind"), "app")
        self.assertEqual(int(hub.specs[0].get("pid") or 0), 999999)
        self.assertTrue(dev["source"].startswith("App："))
        self.assertEqual(dev["source_kind"], "app")

    def test_multiout_unsupported_app_capture_says_why(self) -> None:
        """系统不支持按 App 采音时：回落 + 中文原因，不静默。"""
        from audiomixing.audio.multiout import MultiOut

        class _Reader:
            def __init__(self) -> None:
                from types import SimpleNamespace
                self.capture = SimpleNamespace(error="", blocks_read=1)

            def read(self):
                from array import array
                return array("f")

            def stop(self) -> None:
                pass

        class _Hub:
            def __init__(self) -> None:
                self.specs: list[dict] = []

            def reader(self, spec, name=""):
                self.specs.append(dict(spec))
                return _Reader()

        class _Sink:
            def start(self) -> None:
                pass

            def write(self, block) -> None:
                pass

            def stop(self) -> None:
                pass

        class _Loop:
            def __init__(self, *a, **kw) -> None:
                self.pre_roll_ms = 0.0

            def start(self) -> None:
                pass

            def is_alive(self) -> bool:
                return True

        hub = _Hub()
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop), \
                mock.patch("audiomixing.audio.apps.supported",
                           return_value=(False, "系统版本太旧（需要 Windows 10 2004 及以上）")):
            out = MultiOut(hub)
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "耳机 A", "gain": 1.0, "delay_ms": 0,
                            "app_pid": 111, "app_name": "哔哩哔哩"}])
            dev = out.stats()["devices"][0]
        self.assertIn("系统版本太旧", dev["fallback"])
        self.assertEqual(len(hub.specs), 0, "不支持时不该尝试进程回环，也不该回落桌面")
        self.assertEqual(dev["source_kind"], "silent")

    def test_list_audio_apps_dedupes_and_skips_own_process(self) -> None:
        from audiomixing.audio import apps as app_mod

        seen = {111: r"C:\Apps\bilibili.exe", 222: r"C:\Apps\chrome.exe"}
        with mock.patch("audiomixing.audio.backends.wasapi_com.process_loopback_available",
                        return_value=(True, "")), \
                mock.patch("audiomixing.audio.backends.wasapi_com.active_audio_pids",
                           return_value=[111, 111, 222, 4, 0,
                                         __import__("os").getpid()]), \
                mock.patch("audiomixing.audio.backends.wasapi_com.process_image_name",
                           side_effect=lambda pid: seen.get(pid, "")):
            got = app_mod.list_audio_apps()
        names = [a["name"] for a in got["apps"]]
        self.assertTrue(got["supported"])
        self.assertEqual(names, ["Chrome", "哔哩哔哩"], "去重、排除系统音与自身进程")
        self.assertEqual([a["pid"] for a in got["apps"]], [222, 111])

    def test_simple_audio_volume_vtable_is_idl_order_not_alphabetical(self) -> None:
        """★ 2026-11-16 致命 bug：vtable 顺序按字母序写反，GetMute 实际调了 SetMute。

        面板一打开（/api/multiout 每秒轮询）就把每个正在出声的 App 会话静音。
        这里既断言声明顺序，也用假 vtable 证明 call("GetMute") 真的落到第 4 个槽位。
        """
        import ctypes

        from audiomixing.audio.backends import wasapi_com as wc

        self.assertEqual(wc.ISimpleAudioVolume._method_names,
                         ("SetMasterVolume", "GetMasterVolume", "SetMute", "GetMute"),
                         "ISimpleAudioVolume 必须按 IDL 声明顺序，不能按文档字母序")

        calls: list[str] = []
        proto = ctypes.WINFUNCTYPE(wc.HRESULT, ctypes.c_void_p,
                                   ctypes.POINTER(ctypes.c_int))

        def make(name: str):
            def fn(_this, out):
                calls.append(name)
                if out:
                    out[0] = 0
                return 0
            return proto(fn)

        slots = [make("slot3_SetMasterVolume"), make("slot4_GetMasterVolume"),
                 make("slot5_SetMute"), make("slot6_GetMute")]
        dummy = ctypes.WINFUNCTYPE(wc.HRESULT, ctypes.c_void_p)(lambda _this: 0)
        vtable = (ctypes.c_void_p * 7)()
        for i in range(3):   # IUnknown
            vtable[i] = ctypes.cast(dummy, ctypes.c_void_p)
        for i, cb in enumerate(slots):
            vtable[3 + i] = ctypes.cast(cb, ctypes.c_void_p)
        holder = (ctypes.c_void_p * 1)()
        holder[0] = ctypes.cast(vtable, ctypes.c_void_p)

        volume = wc.ISimpleAudioVolume.from_ptr(ctypes.cast(holder, ctypes.c_void_p).value)
        mute = ctypes.c_int()
        hr = volume.call("GetMute", ctypes.byref(mute))
        self.assertEqual(hr, 0)
        self.assertEqual(calls, ["slot6_GetMute"],
                         "GetMute 必须调第 6 槽（SetMasterVolume, GetMasterVolume, SetMute, GetMute）")
        self.assertNotIn("slot5_SetMute", calls, "读静音状态绝不能写到 SetMute")

    @unittest.skipUnless(sys.platform.startswith("win"), "音频会话静音回归只在 Windows 上跑")
    def test_startup_polling_never_mutes_audio_sessions(self) -> None:
        """回归：只启动 / 只轮询面板（不进多耳机），会话静音状态前后必须完全一致。"""
        from audiomixing.audio import apps as app_mod
        from audiomixing.audio.backends import wasapi as wasapi_backend
        from audiomixing.audio.backends import wasapi_com as wc

        ok, reason = app_mod.supported()
        if not ok:
            self.skipTest("当前环境枚举不到音频会话：%s" % reason)
        try:
            wasapi_backend._ensure_com()
            before = wc.session_mute_states()
        except Exception as exc:
            self.skipTest("读不到音频会话：%s" % exc)
        if not before:
            self.skipTest("当前没有活动音频会话，无法验证（放点声音再跑）")

        # 模拟 2.40 面板打开后的轮询路径：两次 /api/multiout 等价调用。
        app_mod.list_audio_apps()
        app_mod.list_audio_apps()
        wc.active_audio_pids()

        after = wc.session_mute_states()
        before_map = {row["pid"]: row["muted"] for row in before}
        after_map = {row["pid"]: row["muted"] for row in after}
        newly_muted = sorted(pid for pid, muted in before_map.items()
                             if not muted and after_map.get(pid) is True)
        self.assertEqual(newly_muted, [], "轮询把原本没静音的会话静音了：PID %s" % newly_muted)
        changed = {pid: (before_map[pid], after_map[pid]) for pid in before_map
                   if pid in after_map and before_map[pid] != after_map[pid]}
        self.assertEqual(changed, {}, "轮询改变了会话静音状态：%s" % changed)

    def test_unmute_all_sessions_clears_mute_flags(self) -> None:
        """一键恢复：unmute_all_sessions 要显式 SetMute(FALSE)，结果里带改动数。"""
        from audiomixing.audio import apps as app_mod

        with mock.patch("audiomixing.audio.backends.wasapi._ensure_com"), \
                mock.patch("audiomixing.audio.backends.wasapi_com.set_all_sessions_mute",
                           return_value={"changed": 3, "total": 5}) as fake:
            got = app_mod.unmute_all_sessions()
        fake.assert_called_once_with(False)
        self.assertTrue(got["ok"])
        self.assertEqual(got["changed"], 3)
        self.assertEqual(got["total"], 5)

    def test_multi_view_puts_default_device_first_as_passthrough(self) -> None:
        from audiomixing import webui

        class _Node:
            def _default_render_name(self) -> str:
                return "耳机 A"

        out = {"devices": [{"name": "耳机 B", "device": "耳机 B", "running": True},
                           {"name": "耳机 A", "device": "耳机 A", "running": True}],
               "available": ["耳机 A", "耳机 B", "扬声器 C"]}
        got = webui._multi_view(_Node(), out)
        names = [d["name"] for d in got["devices"]]
        self.assertEqual(names[0], "耳机 A")
        self.assertTrue(got["devices"][0]["passthrough"])
        self.assertEqual(names.count("耳机 A"), 1, "默认设备不能留重复记录")
        self.assertNotIn("耳机 A", got["available"])
        self.assertEqual(got["passthrough"], "耳机 A")
        self.assertIn("耳机 A", got["playing_now"])

    def test_multi_default_switch_migrates_old_passthrough(self) -> None:
        """系统默认 A→B：A 自动变成普通复制设备，B 变直出，清单不重复。"""
        from audiomixing.config import Config

        cfg = Config()
        cfg.multi_out_devices = [{"device": "耳机 B", "gain": 1.0, "delay_ms": 0.0}]

        class _Out:
            def __init__(self) -> None:
                self.configured: list[dict] = []

            def running(self) -> bool:
                return True

            def available_devices(self, exclude=None) -> list[str]:
                return ["耳机 A", "耳机 B", "扬声器 C"]

            def configure(self, spec, devices) -> None:
                self.configured = devices

            def stop(self) -> None:
                pass

        node = self._bare_node(cfg)
        node.multi_out = _Out()
        node.multi_passthrough = {"device": "耳机 A", "name": "耳机 A", "passthrough": True}
        node._multi_passthrough_noted = True
        node.default_source_spec = lambda: {"device": "耳机 A", "loopback": True}
        node._default_render_name = lambda: "耳机 B"
        node._apply_multi_out()
        names = [d["device"] for d in cfg.multi_out_devices]
        self.assertEqual(names.count("耳机 A"), 1, "旧直出设备要转成普通设备，且不能重复")
        self.assertNotIn("耳机 B", names, "新默认设备是直出，不能再留一条复制记录")
        self.assertEqual(node.multi_passthrough["name"], "耳机 B")

    def test_find_render_endpoint_by_name_and_candidates(self) -> None:
        from audiomixing.audio import defaultdev

        endpoints = [
            {"id": "{0.0.0.1}", "name": "耳机 (1MORE HQ51)", "is_default": True},
            {"id": "{0.0.0.2}", "name": "AUDIO音频", "is_default": False},
        ]
        with mock.patch.object(defaultdev, "list_render_endpoints", return_value=endpoints):
            hit, names = defaultdev.find_render_endpoint("AUDIO音频")
            self.assertEqual(hit["id"], "{0.0.0.2}")
            self.assertIn("耳机 (1MORE HQ51)", names)
            # 大小写 / 包含都能命中；完全不相关则必须回 None 并带回候选。
            self.assertEqual(defaultdev.find_render_endpoint("audio音频")[0]["name"], "AUDIO音频")
            miss, names2 = defaultdev.find_render_endpoint("不存在的声卡")
            self.assertIsNone(miss)
            self.assertEqual(len(names2), 2)

    def test_multi_out_devices_survive_config_roundtrip(self) -> None:
        from audiomixing.config import Config

        cfg = Config()
        cfg.multi_out_devices = [{"device": "耳机 A", "gain": 0.8, "delay_ms": 20}]
        path = _mkdtemp(prefix="am-cfg-multi-") / "config.json"
        cfg.save(path)
        back = Config.load(path)
        self.assertEqual(back.multi_out_devices, cfg.multi_out_devices,
                         "多耳机设备清单必须持久化（之前 set 完重启就丢）")
        # ★ 2026-12-19：锁定/还原默认播放字段已整套删掉，配置里不再有它们。
        self.assertFalse(hasattr(back, "multi_lock_device"))
        self.assertFalse(hasattr(back, "multi_lock_active"))
        self.assertFalse(hasattr(back, "multi_lock_original"))

    def test_legacy_multi_lock_config_is_cleaned_and_marks_restore(self) -> None:
        """老配置里残留的 multi_lock_* 被丢弃；若当时锁着未还原，标记启动时还原一次。"""
        from audiomixing.config import Config

        path = _mkdtemp(prefix="am-cfg-legacy-lock-") / "config.json"
        path.write_text(json.dumps({
            "node_id": "legacy", "name": "legacy",
            "multi_out_devices": [{"device": "耳机 A", "gain": 1.0, "delay_ms": 0}],
            "multi_lock_device": "AUDIO音频",
            "multi_lock_original": {"id": "{0.0.0.PHONE}", "name": "耳机 (1MORE HQ51)"},
            "multi_lock_active": True,
        }, ensure_ascii=False), encoding="utf-8")
        back = Config.load(path)
        self.assertEqual(back.multi_out_devices[0]["device"], "耳机 A")
        self.assertFalse(hasattr(back, "multi_lock_device"))
        self.assertEqual(getattr(back, "_legacy_restore_default", {}).get("id"),
                         "{0.0.0.PHONE}")

    # ---- ★ v2.38（用户）：多版本自启动残留归一 ----
    def test_autostart_cleanup_keeps_single_entry(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            cur = pathlib.Path(tmp) / "AudioMixing-v2.38.exe"
            cur.write_bytes(b"x")
            old = pathlib.Path(tmp) / "Audio Mixing v2.35.exe"
            old.write_bytes(b"x")
            gone = pathlib.Path(tmp) / "Audio Mixing v2.20.exe"   # 故意不创建

            run = {
                "AudioMixing": '"%s" serve' % cur,
                "AudioMixing-old": '"%s" serve' % old,
                "AudioMixing-gone": '"%s" serve' % gone,
                "Weixin": '"D:\\Weixin\\Weixin.exe" -autorun',
            }
            plan = webui.plan_autostart_cleanup(run, {}, {}, {}, str(cur), "registry")
            self.assertEqual(plan["keep_run"], ("AudioMixing", '"%s" serve' % cur))
            self.assertEqual(sorted(plan["delete_run"]),
                             ["AudioMixing-gone", "AudioMixing-old"])
            self.assertNotIn("Weixin", plan["delete_run"])
            reasons = {r["name"]: r["reason"] for r in plan["rows"]}
            self.assertIn("不存在", reasons["AudioMixing-gone"])
            self.assertIn("旧版本", reasons["AudioMixing-old"])

    def test_autostart_cleanup_lnk_targets_resolved(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            cur = pathlib.Path(tmp) / "AudioMixing-v2.38.exe"
            cur.write_bytes(b"x")
            old = pathlib.Path(tmp) / "Audio Mixing v2.35.exe"
            old.write_bytes(b"x")
            lnk = {
                str(pathlib.Path(tmp) / "Audio Mixing v2.35.exe - 快捷方式.lnk"): str(old),
                str(pathlib.Path(tmp) / "AudioMixing.lnk"): str(cur),
                str(pathlib.Path(tmp) / "QQ.lnk"): "D:\\QQNT\\QQ.exe",
            }
            plan = webui.plan_autostart_cleanup({}, {}, {}, lnk, str(cur), "startup")
            self.assertEqual(plan["keep_lnk"],
                             (str(pathlib.Path(tmp) / "AudioMixing.lnk"), str(cur)))
            self.assertEqual(plan["delete_lnk"],
                             [str(pathlib.Path(tmp) / "Audio Mixing v2.35.exe - 快捷方式.lnk")])

            # 用注册表方式时，启动文件夹里本程序的 .lnk 一条都不留
            plan = webui.plan_autostart_cleanup({}, {}, {}, lnk, str(cur), "registry")
            self.assertIsNone(plan["keep_lnk"])
            self.assertEqual(len(plan["delete_lnk"]), 2)
            self.assertNotIn(str(pathlib.Path(tmp) / "QQ.lnk"), plan["delete_lnk"])

    def test_autostart_cleanup_runonce_hklm_and_foreign(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            cur = pathlib.Path(tmp) / "AudioMixing-v2.38.exe"
            cur.write_bytes(b"x")
            old = pathlib.Path(tmp) / "Audio Mixing v2.30.exe"
            old.write_bytes(b"x")
            plan = webui.plan_autostart_cleanup(
                {}, {"AudioMixing": '"%s" serve' % cur},
                {"AudioMixing": '"%s" serve' % old, "SecurityHealth": "C:\\WINDOWS\\system32\\SecurityHealthSystray.exe"},
                {}, str(cur), "registry")
            self.assertEqual(plan["delete_runonce"], ["AudioMixing"])
            self.assertEqual(plan["delete_hklm"], ["AudioMixing"])

    def test_normalize_exe_path_quotes_env_and_prefix(self) -> None:
        from audiomixing import webui

        with tempfile.TemporaryDirectory() as tmp:
            exe = pathlib.Path(tmp) / "Audio Mixing v2.38.exe"
            exe.write_bytes(b"x")
            got = webui._normalize_exe_path('"%s" serve' % exe)
            self.assertEqual(got, os.path.normcase(os.path.abspath(str(exe))))
            self.assertTrue(webui._normalize_exe_path("%TEMP%\\AudioMixing.exe").endswith("audiomixing.exe"))
            self.assertTrue(webui._looks_like_our_exe("C:\\x\\Audio Mixing v2.35.exe"))
            self.assertTrue(webui._looks_like_our_exe("C:\\x\\AudioMixing.exe"))
            self.assertFalse(webui._looks_like_our_exe("D:\\QQNT\\QQ.exe"))
            self.assertFalse(webui._looks_like_our_exe("C:\\x\\AudioMixing.txt"))

    # ---- ★ 2026-11-06（第 3 条）：采集"有数据但一直静音"要如实报出来 ----
    def test_a_device_that_streams_only_silence_is_reported_as_silent(self) -> None:
        """蓝牙端点"连上了、包在走、全是 0"以前显示健康，用户听到的是没声。"""
        from audiomixing.audio.capture import SILENT_AFTER_S

        node = self._node()
        try:
            state, reason, definite = node._capture_data_state({
                "name": "麦克风 (手机 A2DP SNK)",
                "blocks_read": 120, "last_data_age_s": 0.2, "alive_for_s": 60.0,
                "peak": 0.0, "silent_for_s": SILENT_AFTER_S + 5.0, "silent": True,
            })
            self.assertEqual(state, "silent")
            self.assertIn("没有电平", reason)
            self.assertFalse(definite, "用户可能只是暂停了播放，不能据此自动换设备")
            state2, _reason2, _d2 = node._capture_data_state({
                "name": "扬声器", "blocks_read": 120, "last_data_age_s": 0.2,
                "alive_for_s": 60.0, "peak": 0.4, "silent_for_s": 0.2, "silent": False,
            })
            self.assertEqual(state2, "ok")
        finally:
            node.stop()


# --------------------------------------------------------------------------
# ★ 2026-11-06（UI 残留）：把"肉眼能看出来的错误"变成门禁。
# --------------------------------------------------------------------------

def _load_ui_gate():
    path = ROOT / "tools" / "check_ui_residue.py"
    spec = importlib.util.spec_from_file_location("check_ui_residue", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestUiResidueGate(unittest.TestCase):
    def test_test_node_names_are_rejected(self) -> None:
        gate = _load_ui_gate()
        for bad in ("自启动复验", "test", "probe", "selftest", "peer-1",
                    "self-node", "demo", "example", "我的 test 设备"):
            self.assertIsNotNone(gate.bad_name(bad, set()), bad)
        for good in ("2024TSJ", "我的手机", "OPPO Enco Air4", "瘾控的Redmi Pad SE"):
            self.assertIsNone(gate.bad_name(good, set()), good)
        # 白名单是精确名字：用户明确允许的测试名可以放行（--allow）。
        self.assertIsNone(gate.bad_name("test-tone", {"test-tone"}))

    def test_shipped_ui_has_no_residue_and_hides_the_local_card(self) -> None:
        gate = _load_ui_gate()
        problems = gate.check_ui_source(set())
        self.assertEqual(problems, [], "页面源码里还有 UI 残留：%r" % problems)

    def test_every_self_identity_is_filtered_from_the_lan_list(self) -> None:
        """本机不能靠"只比 node_id"逃过过滤：device_id/别名/地址都要算。"""
        from audiomixing import webui

        keys = {"node-x", "dev-x", "inst-x", "alias-x", "192.168.0.105"}
        for item in ({"node_id": "node-x"}, {"device_id": "dev-x"},
                     {"instance_id": "inst-x"}, {"alias_ids": ["alias-x"]},
                     {"hosts": ["192.168.0.105"]}, {"host": "192.168.0.105"},
                     {"local": True}):
            self.assertTrue(webui._peer_is_self(item, keys), item)
        self.assertFalse(webui._peer_is_self({"node_id": "other", "host": "192.168.0.100"}, keys))

    def test_two_nodes_on_one_machine_are_not_hidden(self) -> None:
        """★ 双节点自检回归：同一台机器上的两个节点 host 相同，但不是本机。

        只按地址判会把 selftest 的 A/B 互相过滤，控制台 peers 直接变成 []。
        """
        from audiomixing import webui

        keys = {"self-node-id", "192.168.0.105", "127.0.0.1"}
        self.assertFalse(webui._peer_is_self(
            {"node_id": "peer-a", "host": "127.0.0.1"}, keys))
        self.assertFalse(webui._peer_is_self(
            {"node_id": "peer-b", "host": "192.168.0.105",
             "device_id": "peer-dev"}, keys))

    def test_self_identity_collects_config_aliases(self) -> None:
        from audiomixing import webui

        config = types.SimpleNamespace(device_id="dev-x", instance_id="inst-x",
                                       alias_ids=["alias-old"])
        node = types.SimpleNamespace(node_id="node-x", config=config)
        keys = webui._self_identity_keys(node)
        self.assertIn("node-x", keys)
        self.assertIn("dev-x", keys)
        self.assertIn("inst-x", keys)
        self.assertIn("alias-old", keys)


class TestReceiverBroadcastBind(unittest.TestCase):
    """★ 2.46.15：广播口绑不上要留下原因，但绝不能让点对点一起停。"""

    def test_control_packets_are_not_counted_as_audio_receipt(self):
        """★ 2.46.28：STATS/PING 是控制流量，不能让音频 rx 计数凭空 +1。

        双节点自检每组都会注入 STATS；它偶尔落在基线之后，旧实现就报
        “未获准收听却 rx+1”，同时 denied+30、没有流。真实监控也会把控制包
        误算成收到的音频字节，因此计数必须只在 T_AUDIO 上增加。
        """
        from audiomixing.net import rtpaudio

        receiver = rtpaudio.Receiver("node-b", free_udp_port(),
                                     broadcast_port=free_udp_port())
        stats_packet = proto.Packet.control(
            proto.T_STATS, {"t": "stats", "node": "node-a"})
        ping_packet = proto.Packet.control(proto.T_PING, {"t": "ping"})
        audio_packet = proto.Packet(
            type=proto.T_AUDIO, payload=b"\0\0" * 960,
            codec=proto.CODEC_PCM_S16, seq=0, ssrc=0x12345678,
            samples=480, ts_ns=proto.now_ns())
        for channel in (False, True):
            before = ((receiver.packets_received, receiver.bytes_received,
                       receiver.broadcast_packets_received,
                       receiver.broadcast_bytes_received))
            for packet in (stats_packet, ping_packet):
                receiver._process(packet.encode(), ("127.0.0.1", 47831), channel)
            after = ((receiver.packets_received, receiver.bytes_received,
                      receiver.broadcast_packets_received,
                      receiver.broadcast_bytes_received))
            self.assertEqual(after, before, "控制包不能增加音频收包/字节计数")

        receiver.accept_source = lambda _node: True
        receiver.resolve_source = lambda _host: "node-a"
        receiver._process(audio_packet.encode(), ("127.0.0.1", 47831), False)
        self.assertEqual(receiver.packets_received, 1)
        self.assertGreater(receiver.bytes_received, 0,
                           "真正的音频包仍要正常计数")

    def test_bind_failure_is_visible_and_point_to_point_still_runs(self):
        from audiomixing.net import rtpaudio

        audio = free_udp_port()
        broadcast = free_udp_port()
        while broadcast == audio:
            broadcast = free_udp_port()
        receiver = rtpaudio.Receiver("node-bind", audio, broadcast_port=broadcast)
        original = receiver._open_socket

        def fake(port):
            if port == broadcast:
                raise OSError("port already in use")
            return original(port)

        receiver._open_socket = fake
        try:
            receiver.start()
            self.assertIsNone(receiver._broadcast_sock)
            self.assertIn("广播端口", receiver.broadcast_bind_error)
            stats = receiver.stats()
            self.assertFalse(stats["broadcast_ready"])
            self.assertIn("广播端口", stats["broadcast_bind_error"])
            self.assertIsNotNone(receiver._sock, "点对点 socket 必须照常打开")
            self.assertTrue(receiver._thread.is_alive(), "接收线程必须照常起来")
        finally:
            receiver.stop()


class TestQualityPresets(unittest.TestCase):
    """★ 2.42.3（第 3 条）：三档「性能预算」的映射、协商与老配置兼容。"""

    def test_three_presets_map_to_real_knobs(self):
        from audiomixing import quality

        smooth = quality.params("smooth")
        balanced = quality.params("balanced")
        high = quality.params("high")

        # 流畅 = 低预算：包更大（包数更少）、编码/重采样更便宜。
        self.assertGreater(smooth["frames_per_packet"], balanced["frames_per_packet"])
        self.assertLessEqual(smooth["jitter_start_ms"], balanced["jitter_start_ms"])
        self.assertLess(smooth["opus_bitrate"], balanced["opus_bitrate"])
        self.assertLess(smooth["opus_complexity"], balanced["opus_complexity"])
        self.assertLess(smooth["resample_zero_crossings"], balanced["resample_zero_crossings"])
        # 高音质 = 高预算：码率、复杂度、重采样质量、缓冲全都更高。
        self.assertGreater(high["opus_bitrate"], balanced["opus_bitrate"])
        self.assertGreater(high["opus_complexity"], balanced["opus_complexity"])
        self.assertGreater(high["resample_zero_crossings"], balanced["resample_zero_crossings"])
        self.assertGreater(high["jitter_start_ms"], balanced["jitter_start_ms"])

        # 均衡是低延迟默认：10ms 一包，50/40/250（★ 2.54.16 下限 40ms 防包间隙失音）。
        self.assertEqual(balanced["frames_per_packet"], 480)
        self.assertEqual(balanced["jitter_start_ms"], 50.0)
        self.assertEqual(balanced["jitter_min_ms"], 40.0)
        self.assertEqual(balanced["jitter_max_ms"], 250.0)
        self.assertEqual(balanced["resample_zero_crossings"], 16)

    def test_negotiation_takes_the_lower_budget(self):
        from audiomixing import quality

        self.assertEqual(quality.negotiate("high", "smooth"), "smooth")
        self.assertEqual(quality.negotiate("smooth", "high"), "smooth")
        self.assertEqual(quality.negotiate("high", "balanced"), "balanced")
        self.assertEqual(quality.negotiate("balanced", "balanced"), "balanced")
        # 老版本信标没有 quality：按均衡处理，不把新端无谓降档，也不假装它支持高音质。
        self.assertEqual(quality.negotiate("high", ""), "balanced")
        self.assertEqual(quality.negotiate("smooth", ""), "smooth")
        self.assertEqual(quality.negotiate("high", None), "balanced")

    def test_old_or_broken_config_defaults_to_balanced(self):
        from audiomixing import quality
        from audiomixing.config import Config

        self.assertEqual(quality.normalize(None), "balanced")
        self.assertEqual(quality.normalize(""), "balanced")
        self.assertEqual(quality.normalize("turbo"), "balanced")

        tmp = _mkdtemp("am-quality-") / "config.json"
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertEqual(cfg.quality_preset, "balanced", "老配置没有 quality_preset 必须默认均衡")

        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node",
                                   "quality_preset": "nonsense"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertEqual(cfg.quality_preset, "balanced", "坏值也必须收敛到均衡")

    def test_switching_preset_changes_effective_receiver_values(self):
        node = AudioMixingNode(_config_stub(name="q", node_id="node-q"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        try:
            node.set_quality_preset("smooth", persist=False)
            st = node.audio_quality_state()
            self.assertEqual(st["local"], "smooth")
            self.assertEqual(st["receiver_jitter_start_ms"], 40.0)
            self.assertEqual(st["receiver_jitter_min_ms"], 40.0)
            self.assertEqual(st["receiver_jitter_max_ms"], 150.0)
            self.assertEqual(st["frames_per_packet"], 960)

            node.set_quality_preset("high", persist=False)
            st = node.audio_quality_state()
            self.assertEqual(st["local"], "high")
            self.assertEqual(st["receiver_jitter_start_ms"], 65.0)
            self.assertEqual(st["receiver_jitter_max_ms"], 300.0)
            self.assertEqual(st["opus_bitrate"], 192000)
        finally:
            node.stop()

    def test_auto_quality_chooses_stability_before_quality(self):
        """★ 2.46.13：自动档看 CPU / 丢包 / 接收卡顿，PCM 下不为了「高音质」白吃 CPU。"""
        from audiomixing import quality

        self.assertEqual(quality.auto_choice({"active": False})[0], "balanced",
                         "没有音频在流时按均衡待机")
        self.assertEqual(quality.auto_choice({"active": True, "cpu_load": 0.9})[0], "smooth")
        self.assertEqual(quality.auto_choice({"active": True, "out_loss_pct": 3.0})[0], "smooth")
        self.assertEqual(quality.auto_choice({
            "active": True, "in_underrun_pct": 2.0, "cpu_load": 0.4})[0], "high",
            "本机接收欠载时加深缓冲")
        self.assertEqual(quality.auto_choice({
            "active": True, "in_underrun_pct": 2.0, "cpu_load": 0.8})[0], "balanced",
            "CPU 已经偏高时不再加缓冲")
        self.assertEqual(quality.auto_choice({
            "active": True, "opus": True, "cpu_load": 0.3})[0], "high",
            "链路干净且真的在用 Opus 才提档")
        self.assertEqual(quality.auto_choice({
            "active": True, "opus": True, "cpu_load": 0.7})[0], "balanced")
        self.assertEqual(quality.auto_choice({
            "active": True, "opus": False, "cpu_load": 0.2})[0], "balanced",
            "PCM16 无损，升到高音质不会更好听")

    def test_auto_quality_is_the_default_and_manual_is_an_override(self):
        """★ 2.46.13：老配置默认自动；手动锁定要显式关掉自动。"""
        from audiomixing.config import Config

        tmp = _mkdtemp("am-quality-auto-") / "config.json"
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertTrue(cfg.quality_auto, "老配置升级后默认自动")

        cfg.quality_auto = False
        cfg.quality_preset = "high"
        cfg.save(tmp)
        again = Config.load(tmp, create=False)
        self.assertFalse(again.quality_auto)
        self.assertEqual(again.quality_preset, "high")

    def test_auto_tick_requires_hits_and_switches_receiver(self):
        """★ 2.52.18：升/降档都要连续 2 次命中；切档后接收端真的换参数。"""
        from audiomixing import engine as engine_mod

        node = AudioMixingNode(_config_stub(name="q-auto", node_id="node-q-auto"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.config.quality_auto = True
        node._auto_quality = "balanced"
        node._auto_candidate = ""
        node._auto_candidate_hits = 0
        node._auto_quality_signals = lambda now: {
            "active": True, "opus": True, "cpu_load": 0.2,
            "out_loss_pct": 0.0, "in_late_pct": 0.0, "in_underrun_pct": 0.0,
        }
        try:
            with mock.patch.object(engine_mod, "AUTO_QUALITY_EVAL_S", 0.0), \
                    mock.patch.object(engine_mod, "AUTO_QUALITY_SWITCH_COOLDOWN_S", 0.0):
                node._auto_quality_tick()
                self.assertEqual(node.local_quality(), "balanced",
                                 "升档不能一次就跳")
                node._auto_quality_tick()
                self.assertEqual(node.local_quality(), "high")
                self.assertEqual(node.audio_quality_state()["receiver_jitter_start_ms"], 65.0)

                node._auto_quality_signals = lambda now: {
                    "active": True, "opus": True, "cpu_load": 0.95,
                    "out_loss_pct": 0.0, "in_late_pct": 0.0, "in_underrun_pct": 0.0,
                }
                node._auto_quality_tick()
                self.assertEqual(node.local_quality(), "high", "降档也要连续 2 次")
                node._auto_quality_tick()
                self.assertEqual(node.local_quality(), "smooth")
                self.assertEqual(node.audio_quality_state()["receiver_jitter_start_ms"], 40.0)
        finally:
            node.stop()

    def test_auto_quality_change_updates_sender_in_place_without_rebuild(self):
        """★ 2.54.13（用户第 2 条）：自动音质在 均衡↔高音质 间切换时不能重建发送会话。

        现场：每 10~20 秒切一次档；重建 sessions + 重开采集源 → 手机端 0.5~3 秒无声。
        帧长/编码相同的档位变化只应原地更新 Opus 码率/复杂度。
        """
        from audiomixing import proto

        node = AudioMixingNode(_config_stub(name="q-sender", node_id="node-q-sender"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.config.quality_auto = False
        node.config.quality_preset = "high"
        node.registry.update({
            "wl": 1, "id": "peer-q", "name": "Q", "audio_port": 47831,
            "platform": "Windows", "opus": True, "quality": "high",
        }, "127.0.0.1", local=True)
        node.set_routes([{"id": "r1", "from": ["self"], "to": ["peer-q"],
                          "codec": "opus"}], persist=False)
        wanted = node.desired_senders()
        self.assertTrue(wanted, "应有一条到 peer-q 的发送会话")
        rid, target, rule = wanted[0]
        spec = node._source_spec_for(rule)
        resolved = node._resolved_source_key(spec)

        class _FakeSession:
            def __init__(self):
                self.host = target.host
                self.port = node._send_target_port(rule, target)
                self.codec = proto.CODEC_OPUS
                self.request_codec = proto.CODEC_OPUS
                self.frames_per_packet = 480
                self.quality_preset = "balanced"
                self.source_resolved = resolved
                self.started_at = time.time()
                self.packets_sent = 10
                self.target_node_id = target.node_id
                self.gain = 1.0
                self.updated = None

            def stats(self):
                return {"bytes": 100, "packets": 10}

            def set_audio_quality(self, bitrate, complexity):
                self.updated = (bitrate, complexity)
                return True

            def stop(self):
                pass

        fake = _FakeSession()
        node.sender.sessions[rid] = fake
        try:
            node._apply_routes_once()
            self.assertIs(node.sender.sessions.get(rid), fake,
                          "切档不得移除/重建在线的发送会话（否则手机端会断音）")
            self.assertEqual(fake.updated, (192000, 10), "应原地更新 Opus 码率/复杂度")
            self.assertEqual(fake.quality_preset, "high")
        finally:
            node.sender.sessions.pop(rid, None)
            node.stop()

    def test_zone_channel_sender_survives_dead_sweep_after_rebuild(self):
        """★ 2.54.13：私域里的 channel 发送端在线，不能被残留清扫当成死会话。

        现场日志：自动音质切档 → sending channel|realme → 立刻「清掉残留发送端 channel|realme」
        → 再 sending；新会话继承旧时间戳，第一包还没发就被清掉。
        """
        node = AudioMixingNode(_config_stub(name="q-zone", node_id="node-q-zone"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.config.zone_on = True
        node.config.zone_state = 1
        node.config.zone_server = True

        class _ZeroSession:
            host = "192.168.0.100"
            port = 47832
            started_at = 0.0

            def stats(self):
                return {"bytes": 0}

            def stop(self):
                pass

        key = "channel|peer-phone"
        sess = _ZeroSession()
        node.sender.sessions[key] = sess
        node._session_first_seen = {key: time.time() - 30.0}
        node._session_seen_obj = {key: id(sess)}
        try:
            node._sweep_dead_senders()
            self.assertIn(key, node.sender.sessions,
                          "私域激活时 channel 路由在线，零字节也不能清")
        finally:
            node.sender.sessions.pop(key, None)
            node.stop()

    def test_dead_sweep_does_not_inherit_old_first_seen_for_new_session(self):
        """★ 2.54.13：同 key 新建的会话必须重新获得 8 秒宽限（不能继承旧会话的时间戳）。"""
        node = AudioMixingNode(_config_stub(name="q-sweep", node_id="node-q-sweep"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)

        class _ZeroSession:
            host = "192.168.0.100"
            port = 47832
            started_at = 0.0

            def stats(self):
                return {"bytes": 0}

            def stop(self):
                pass

        key = "old|peer-phone"
        old = _ZeroSession()
        node.sender.sessions[key] = old
        node._session_first_seen = {key: time.time() - 30.0}
        node._session_seen_obj = {key: id(old)}
        # 模拟重建：同 key 换成了新会话对象，旧记录故意没清（最坏情况）。
        new = _ZeroSession()
        node.sender.sessions[key] = new
        try:
            node._sweep_dead_senders()
            self.assertIn(key, node.sender.sessions,
                          "新会话必须按自己的出现时间重新算宽限，不能被旧时间戳当场清掉")
        finally:
            node.sender.sessions.pop(key, None)
            node.stop()

    def test_auto_quality_high_sticks_while_mild_jitter_remains(self):
        """★ 2.54.13：高音质缓冲仍在吸收 0.2%~1% 的轻微卡顿时不要立刻降回均衡（防抖动来回切）。"""
        from audiomixing import engine as engine_mod

        node = AudioMixingNode(_config_stub(name="q-stick", node_id="node-q-stick"),
                               audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.config.quality_auto = True
        node._auto_quality = "high"
        node._auto_candidate = ""
        node._auto_candidate_hits = 0
        node._auto_reason = "test"
        node._auto_quality_signals = lambda now: {
            "active": True, "opus": True, "cpu_load": 0.3,
            "out_loss_pct": 0.0, "in_late_pct": 0.5, "in_underrun_pct": 0.0,
        }
        try:
            with mock.patch.object(engine_mod, "AUTO_QUALITY_EVAL_S", 0.0), \
                    mock.patch.object(engine_mod, "AUTO_QUALITY_SWITCH_COOLDOWN_S", 0.0):
                for _ in range(4):
                    node._auto_quality_tick()
                self.assertEqual(node.local_quality(), "high",
                                 "轻微卡顿还在被缓冲吸收时应留在高音质")
        finally:
            node.stop()


class TestBroadcastChain(unittest.TestCase):
    """★ 2.42.3（第 1 条）：PC 发 → 对端广播口 → 收到并打 channel 标记。"""

    def test_pc_broadcast_reaches_peer_broadcast_port_with_channel_flag(self):
        audio_port_a = free_udp_port()
        audio_port_b = free_udp_port()
        bcast_a = free_udp_port()
        while bcast_a in (audio_port_a, audio_port_b):
            bcast_a = free_udp_port()
        bcast_b = free_udp_port()
        while bcast_b in (audio_port_a, audio_port_b, bcast_a):
            bcast_b = free_udp_port()

        node_a = AudioMixingNode(_config_stub("A", "node-a"), audio_port=audio_port_a,
                                 broadcast_port=bcast_a,
                                 discovery_port=free_udp_port(), simulate=True)
        node_b = AudioMixingNode(_config_stub("B", "node-b"), audio_port=audio_port_b,
                                 broadcast_port=bcast_b,
                                 discovery_port=free_udp_port(), simulate=True)
        node_a.config.broadcast = True
        node_a.config.channel_sources = ["tone:880"]
        node_b.config.listen = True
        node_a.start(announce=False)
        node_b.start(announce=False)
        try:
            node_a.registry.update({"wl": 1, "id": "node-b", "name": "B",
                                    "audio_port": audio_port_b,
                                    "broadcast_port": bcast_b, "web_port": 1},
                                   "127.0.0.1", local=True)
            node_b.registry.update({"wl": 1, "id": "node-a", "name": "A",
                                    "audio_port": audio_port_a,
                                    "broadcast_port": bcast_a, "web_port": 1},
                                   "127.0.0.1", local=True)

            # 链式证据 1：PC 发出的广播包，目标端口 = 对端 broadcast_port。
            peers = {p.node_id: p for p in node_a.registry.all()}
            targets = {k.split("|", 1)[1]: node_a._send_target_port(r, peers[k.split("|", 1)[1]])
                       for k, _t, r in node_a.desired_senders()}
            self.assertEqual(targets.get("node-b"), bcast_b,
                             "广播必须发到对端 broadcast_port，不是 audio_port")

            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline:
                node_a.tick()
                node_b.tick()
                if (node_a.channel_state()["broadcast_sent"]["packets"] > 0
                        and node_b.receiver.broadcast_packets_received > 0):
                    break
                time.sleep(0.2)

            sent = node_a.channel_state()["broadcast_sent"]["packets"]
            got = node_b.receiver.broadcast_packets_received
            self.assertGreater(sent, 0, "PC 这一端必须真的发出广播包")
            self.assertGreater(got, 0, "对端广播口必须真的收到包")

            # 链式证据 2：收到的流带 channel 标记（用于区分广播/点对点）。
            stats = node_b.receiver.stats()
            self.assertEqual(stats["broadcast_port"], bcast_b)
            self.assertTrue(any(s.get("channel") for s in stats["streams"]),
                            "广播口收到的流必须带 channel=True：%s" % stats["streams"])
        finally:
            node_a.stop()
            node_b.stop()

    def test_legacy_peer_is_named_not_silently_muted(self):
        """★ 2.42.3：老版本对端没有广播端口时，面板要能拿到逐台提示。"""
        node = AudioMixingNode(_config_stub("C", "node-c"), audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        try:
            node.registry.update({"wl": 1, "id": "old-phone", "name": "旧手机",
                                  "audio_port": free_udp_port(), "web_port": 1},
                                 "127.0.0.1", local=True)
            node.config.broadcast = True
            node.config.channel_sources = ["tone:440"]
            legacy = node._legacy_broadcast_peers()
            self.assertTrue(legacy, "旧版本对端必须被列出来")
            self.assertIn("旧手机", legacy[0]["text"])
            self.assertIn("47832", legacy[0]["text"])
            self.assertIn("legacy_peers", node.channel_state())
        finally:
            node.stop()


class TestRouteEpochAndSelfLoop(unittest.TestCase):
    """★ 2.44.1（#6 防环最小闭环）：自环丢弃 + 路由 epoch 递增。"""

    def setUp(self):
        self.node = AudioMixingNode(_config_stub("epoch", "node-epoch"),
                                    audio_port=free_udp_port(),
                                    discovery_port=free_udp_port(),
                                    simulate=True)
        self.node.start(announce=False)
        self.addCleanup(self.node.stop)

    def test_self_loop_is_dropped_and_epoch_advances(self):
        before = self.node.route_epoch()
        self.node.set_routes([{"id": "loop", "from": ["self"], "to": ["self"]}],
                             persist=False)
        self.assertEqual([r["id"] for r in self.node.routes], [],
                         "本机↔本机自环必须被丢弃")
        self.assertGreater(self.node.route_epoch(), before,
                           "每次改表都要推进 epoch")
        self.node.set_routes([{"id": "ok", "from": ["self"], "to": ["peer-x"]}],
                             persist=False)
        self.assertEqual([r["id"] for r in self.node.routes], ["ok"],
                         "正常单向路由必须保留")


class TestOpusCapability(unittest.TestCase):
    """★ 2.44.1（#3）：Android Opus 能力协商（老手机强制 PCM，新手机才发 Opus）。"""

    def test_android_without_opus_is_forced_pcm(self):
        from audiomixing import proto
        from audiomixing.engine import codec_for_target
        self.assertEqual(codec_for_target(proto.CODEC_OPUS, "Android-17", False),
                         proto.CODEC_PCM_S16)

    def test_android_with_opus_keeps_opus(self):
        from audiomixing import proto
        from audiomixing.engine import codec_for_target
        self.assertEqual(codec_for_target(proto.CODEC_OPUS, "Android-17", True),
                         proto.CODEC_OPUS)

    def test_android_pcm16_auto_upgrades_to_opus_when_capable(self):
        """★ 2.72：默认 PCM16（1.5Mbps/路）发给能解 Opus 的手机时自动升 Opus，域内多设备才不挤爆 Wi-Fi。"""
        from audiomixing import proto
        from audiomixing.engine import codec_for_target
        self.assertEqual(codec_for_target(proto.CODEC_PCM_S16, "Android-16", True),
                         proto.CODEC_OPUS)
        # 不能解 Opus 的老手机仍强制 PCM16
        self.assertEqual(codec_for_target(proto.CODEC_PCM_S16, "Android-16", False),
                         proto.CODEC_PCM_S16)
        # 其它不认识的编码（如 pcm_f32）手机解不了 → 退回 PCM16
        self.assertEqual(codec_for_target(proto.CODEC_PCM_F32, "Android-16", True),
                         proto.CODEC_PCM_S16)
        # PC↔PC 不受影响
        self.assertEqual(codec_for_target(proto.CODEC_PCM_S16, "Windows-11", True),
                         proto.CODEC_PCM_S16)

    def test_pc_keeps_opus(self):
        from audiomixing import proto
        from audiomixing.engine import codec_for_target
        self.assertEqual(codec_for_target(proto.CODEC_OPUS, "Windows-11", False),
                         proto.CODEC_OPUS)

    def test_android_pcm16_is_pinned_to_480_frame_packets(self):
        """★ 2.46.3：Android PCM16 只认 480 帧/包；流畅档的 960 帧必须收敛。"""
        from audiomixing import proto
        from audiomixing.engine import frames_for_target
        self.assertEqual(frames_for_target(960, proto.CODEC_PCM_S16, "Android-17"), 480)
        self.assertEqual(frames_for_target(480, proto.CODEC_PCM_S16, "Android-17"), 480)
        # Opus 在手机端会解码后重新切块，960 帧仍然可以。
        self.assertEqual(frames_for_target(960, proto.CODEC_OPUS, "Android-17"), 960)
        # PC↔PC 不受影响。
        self.assertEqual(frames_for_target(960, proto.CODEC_PCM_S16, "Windows-11"), 960)

    def test_peer_beacon_reports_opus_capability(self):
        from audiomixing.net.discovery import DiscoveryRegistry
        reg = DiscoveryRegistry("self")
        reg.update({"wl": 1, "id": "peer", "name": "p", "audio_port": 1,
                    "web_port": 0, "opus": 1}, "192.168.1.2")
        peer = reg.get("peer")
        self.assertIsNotNone(peer)
        self.assertTrue(peer.opus)
        self.assertTrue(peer.to_json()["opus"])


class TestLinkPreference(unittest.TestCase):
    """★ 2.46.4：点对点链路偏好（有线 / Wi-Fi / USB 网络共享）。"""

    def test_address_rank_prefers_wired_when_asked(self):
        from audiomixing.net.discovery import address_rank

        local = {"192.168.0.10", "192.168.42.10"}
        kinds = {"192.168.0.10": "wireless", "192.168.42.10": "usb"}
        wifi = address_rank("192.168.0.50", local, kinds, "wired")
        usb = address_rank("192.168.42.50", local, kinds, "wired")
        self.assertLess(usb, wifi, "USB 网络共享地址必须排在 Wi-Fi 前面")
        self.assertLess(address_rank("192.168.0.50", local, kinds, "wireless"),
                        address_rank("192.168.42.50", local, kinds, "wireless"),
                        "Wi-Fi 优先时排序必须反过来")

    def test_rndis_adapter_is_usb_not_generic_wired(self):
        from audiomixing.net.discovery import _classify_iface
        self.assertEqual(_classify_iface(
            "以太网 3", "Remote NDIS based Internet Sharing Device", "", ""), "usb")
        self.assertEqual(_classify_iface(
            "Ethernet", "Realtek Gaming 2.5GbE Family Controller", "802.3", "802.3"), "wired")

    def test_best_local_address_prefers_wired_when_no_peer(self):
        from audiomixing.webui import _best_local_address

        report = {"interfaces": [
            {"address": "192.168.0.100", "subnet": "192.168.0.0/24",
             "kind": "private", "type": "wireless"},
            {"address": "192.168.42.100", "subnet": "192.168.42.0/24",
             "kind": "private", "type": "wired"},
        ]}
        node = types.SimpleNamespace(
            config=types.SimpleNamespace(link_preference="wired", manual_peers=[]),
            registry=types.SimpleNamespace(snapshot=lambda: []))
        self.assertEqual(_best_local_address(node, report), "192.168.42.100")
        node.config.link_preference = "wireless"
        self.assertEqual(_best_local_address(node, report), "192.168.0.100")
        node.config.link_preference = "auto"
        self.assertEqual(_best_local_address(node, report), "192.168.42.100")

    def test_best_local_address_still_prefers_peer_subnet(self):
        from audiomixing.webui import _best_local_address

        report = {"interfaces": [
            {"address": "192.168.0.100", "subnet": "192.168.0.0/24",
             "kind": "private", "type": "wireless"},
            {"address": "192.168.42.100", "subnet": "192.168.42.0/24",
             "kind": "private", "type": "wired"},
        ]}
        node = types.SimpleNamespace(
            config=types.SimpleNamespace(link_preference="wired", manual_peers=[]),
            registry=types.SimpleNamespace(snapshot=lambda: [{"host": "192.168.0.50"}]))
        self.assertEqual(_best_local_address(node, report), "192.168.0.100",
                         "对端只在 Wi-Fi 网段时必须选 Wi-Fi，不能为了有线把路选丢")

    def test_config_link_preference_defaults_and_normalizes(self):
        from audiomixing.config import Config

        tmp = _mkdtemp("am-link-") / "config.json"
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertEqual(cfg.link_preference, "auto")
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node",
                                   "link_preference": "nonsense"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertEqual(cfg.link_preference, "auto")
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node",
                                   "link_preference": "wired"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertEqual(cfg.link_preference, "wired")

    def test_auto_prefers_usb_over_wired_and_wifi(self):
        """★ 2.46.5（用户实测：只有「有线优先」能看见手机）：自动必须压过 Wi-Fi。"""
        from audiomixing.webui import _best_local_address

        report = {"interfaces": [
            {"address": "192.168.0.100", "subnet": "192.168.0.0/24",
             "kind": "private", "type": "wireless"},
            {"address": "192.168.1.100", "subnet": "192.168.1.0/24",
             "kind": "private", "type": "wired"},
            {"address": "192.168.42.100", "subnet": "192.168.42.0/24",
             "kind": "private", "type": "usb"},
        ]}
        node = types.SimpleNamespace(
            config=types.SimpleNamespace(link_preference="auto", manual_peers=[]),
            registry=types.SimpleNamespace(snapshot=lambda: []))
        self.assertEqual(_best_local_address(node, report), "192.168.42.100")

    def test_usb_auto_defaults_on(self):
        from audiomixing.config import Config

        tmp = _mkdtemp("am-usb-") / "config.json"
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertTrue(cfg.usb_auto, "插上 USB 自动触发默认应为开")
        self.assertFalse(cfg.usb_tether, "自动开 USB 网络共享默认必须关（否则会改整机默认路由）")
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node",
                                   "usb_auto": "false"}), encoding="utf-8")
        cfg = Config.load(tmp, create=False)
        self.assertFalse(cfg.usb_auto, "字符串 false 必须归一成关")
        self.assertFalse(cfg.usb_tether)
        tmp.write_text(json.dumps({"version": 1, "node_id": "old-node",
                                   "usb_tether": "true"}), encoding="utf-8")
        self.assertTrue(Config.load(tmp, create=False).usb_tether,
                        "只有用户显式存了 usb_tether 才开")

    def test_local_ip_addresses_never_runs_powershell(self):
        """★ 2.46.8：信标线程每 2 秒调 local_ip_addresses()，它绝不能跑 PowerShell。

        （本机实测一次 Get-NetIPAddress 约 1 秒，慢机器超时 6 秒；放在信标线程里
        会把信标卡住，对端 15 秒收不到就判死。）
        """
        from audiomixing.net import discovery

        class FakeSocket:
            def connect(self, addr):
                pass

            def getsockname(self):
                return ("192.168.0.10", 12345)

            def close(self):
                pass

        orig_hostname = discovery.socket.gethostname
        orig_addrinfo = discovery.socket.getaddrinfo
        orig_socket = discovery.socket.socket
        orig_types = discovery.iface_types
        orig_native = discovery._native_ipv4_adapters
        try:
            # ★ 2.54.28：正常路径已改原生 GetAdaptersAddresses；这里显式模拟原生不可用，
            #   验证回退路径同样只用主机名解析、绝不触发 PowerShell。
            discovery._native_ipv4_adapters = lambda: None
            discovery.socket.gethostname = lambda: "host"
            discovery.socket.getaddrinfo = lambda *a, **k: [
                (2, 1, 6, "", ("192.168.0.10", 0))]
            discovery.socket.socket = lambda *a, **k: FakeSocket()

            def must_not_probe(force=False):
                raise AssertionError("local_ip_addresses 不许触发 PowerShell 探测")

            discovery.iface_types = must_not_probe
            ips = discovery.local_ip_addresses()
            self.assertIn("192.168.0.10", ips)
        finally:
            discovery.socket.gethostname = orig_hostname
            discovery.socket.getaddrinfo = orig_addrinfo
            discovery.socket.socket = orig_socket
            discovery.iface_types = orig_types
            discovery._native_ipv4_adapters = orig_native

    def test_beacon_service_merges_iface_types_in_background(self):
        """★ 2.46.8：全量网卡地址的并集放在 BeaconService，而不是信标线程的 local_ip_addresses。"""
        from audiomixing.net import discovery

        calls = []
        registry = types.SimpleNamespace(
            set_local_ips=lambda ips, kinds=None: calls.append((set(ips), dict(kinds or {}))))
        svc = discovery.BeaconService(
            registry, "node", "name", 47831, 17800,
            lambda: [], lambda: [])
        orig_ips = discovery.local_ip_addresses
        orig_types = discovery.iface_types
        try:
            discovery.local_ip_addresses = lambda: ["192.168.0.10"]
            discovery.iface_types = lambda force=False: {"192.168.2.100": "wireless"}
            svc._probe_local_links()
        finally:
            discovery.local_ip_addresses = orig_ips
            discovery.iface_types = orig_types
        self.assertIn("192.168.2.100", svc._local_ips)
        self.assertTrue(calls, "探测完成后必须通知 registry")
        self.assertEqual(calls[-1][1].get("192.168.2.100"), "wireless")

    def test_lan_report_includes_iface_types_addresses(self):
        """★ 2.46.8：面板的「本机 IP」/二维码也要看到 Get-NetIPAddress 的全部网卡。"""
        from audiomixing.net import discovery

        orig_ips = discovery.local_ip_addresses
        orig_cached = discovery.cached_iface_types
        try:
            discovery.local_ip_addresses = lambda: ["192.168.0.10"]
            discovery.cached_iface_types = lambda: {"192.168.2.100": "wireless"}
            report = discovery.lan_report()
        finally:
            discovery.local_ip_addresses = orig_ips
            discovery.cached_iface_types = orig_cached
        addrs = [i.get("address") for i in report.get("interfaces") or []]
        self.assertIn("192.168.2.100", addrs, "第二块网卡必须出现在面板的本机地址里")

    def test_lan_report_does_not_spam_probe_when_cache_fresh_empty(self):
        """★ 2.46.9：缓存新鲜但结果为空（没有网卡）时，不能每 800ms 再起一次探测。"""
        from audiomixing.net import discovery

        orig_ips = discovery.local_ip_addresses
        orig_cached = discovery.cached_iface_types
        orig_kick = discovery._kick_iface_probe
        orig_at = discovery._IFACE_TYPES_CACHE.get("at")
        orig_types = discovery._IFACE_TYPES_CACHE.get("types")
        kicks = []
        try:
            discovery.local_ip_addresses = lambda: ["192.168.0.10"]
            discovery.cached_iface_types = lambda: {}
            discovery._kick_iface_probe = lambda: kicks.append(1)
            discovery._IFACE_TYPES_CACHE["at"] = time.time()
            discovery._IFACE_TYPES_CACHE["types"] = {}
            discovery.lan_report()
        finally:
            discovery.local_ip_addresses = orig_ips
            discovery.cached_iface_types = orig_cached
            discovery._kick_iface_probe = orig_kick
            discovery._IFACE_TYPES_CACHE["at"] = orig_at
            discovery._IFACE_TYPES_CACHE["types"] = orig_types
        self.assertEqual(kicks, [], "缓存新鲜时不许再起探测")

    def test_lan_report_never_runs_powershell(self):
        """★ 2.46.9：面板高频调用 lan_report，缓存命中时绝不能同步跑 iface_types。"""
        from audiomixing.net import discovery

        orig_ips = discovery.local_ip_addresses
        orig_cached = discovery.cached_iface_types
        orig_types = discovery.iface_types
        try:
            discovery.local_ip_addresses = lambda: ["192.168.0.10"]
            discovery.cached_iface_types = lambda: {"192.168.2.100": "wireless"}
            discovery.iface_types = lambda force=False: (_ for _ in ()).throw(
                AssertionError("lan_report 不许同步探测网卡"))
            report = discovery.lan_report()
        finally:
            discovery.local_ip_addresses = orig_ips
            discovery.cached_iface_types = orig_cached
            discovery.iface_types = orig_types
        addrs = [i.get("address") for i in report.get("interfaces") or []]
        self.assertIn("192.168.2.100", addrs)


class TestUsbAutoBridge(unittest.TestCase):
    """★ 2.46.5：可选 ADB 桥 —— 只碰装了本机手机端的设备，命令固定。"""

    def test_as_bool_normalizes_strings(self):
        """★ 2.46.8：API/AI 发 "false" 不能把 USB 自动模式打开。"""
        from audiomixing import usb_auto

        for value in (True, 1, "true", "TRUE", "1", "yes", "on", "开", "是"):
            self.assertTrue(usb_auto.as_bool(value), value)
        for value in (False, 0, "false", "FALSE", "0", "no", "off", "", None):
            self.assertFalse(usb_auto.as_bool(value), value)

    def test_find_adb_next_to_onefile_exe(self):
        """★ 2.46.8：onefile 下 __file__ 在临时目录，adb.exe 放在 exe 旁边必须能找到。"""
        from audiomixing import usb_auto

        folder = _mkdtemp("am-adb-")
        exe = folder / "AudioMixing.exe"
        exe.write_bytes(b"")
        adb = folder / "adb.exe"
        adb.write_bytes(b"")
        old_argv = usb_auto.sys.argv
        old_exec = usb_auto.sys.executable
        try:
            usb_auto.sys.argv = [str(exe)]
            usb_auto.sys.executable = str(exe)
            found = usb_auto.find_adb()
        finally:
            usb_auto.sys.argv = old_argv
            usb_auto.sys.executable = old_exec
        self.assertEqual(pathlib.Path(found).resolve(), adb.resolve())

    def test_list_devices_parses_authorized_only(self):
        from audiomixing import usb_auto

        def fake_run(adb, args, timeout=8.0):
            return 0, "List of devices attached\nS1\tdevice\nS2\tunauthorized\n\n", ""

        old = usb_auto._run
        usb_auto._run = fake_run
        try:
            self.assertEqual(usb_auto.list_devices("adb"), ["S1"])
        finally:
            usb_auto._run = old

    def test_device_states_distinguishes_adb_failure_from_no_devices(self):
        """★ 2.46.8：adb 读取失败要返回 None，不能当成“手机拔掉了”。"""
        from audiomixing import usb_auto

        old = usb_auto._run
        usb_auto._run = lambda *a, **k: (1, "", "adb server died")
        try:
            self.assertIsNone(usb_auto.device_states("adb"))
            self.assertEqual(usb_auto.list_devices("adb"), [])
        finally:
            usb_auto._run = old

    def test_has_app_requires_package_path(self):
        from audiomixing import usb_auto

        def found(adb, args, timeout=8.0):
            return 0, "package:/data/app/com.audiomixing.app/base.apk", ""

        def missing(adb, args, timeout=8.0):
            return 0, "", "Error: package not found"

        old = usb_auto._run
        try:
            usb_auto._run = found
            self.assertTrue(usb_auto.has_app("adb", "S1"))
            usb_auto._run = missing
            self.assertFalse(usb_auto.has_app("adb", "S1"))
        finally:
            usb_auto._run = old

    def test_is_usb_serial_skips_wireless_and_emulator(self):
        """★ 2.46.9：无线调试（host:port）与模拟器不是“插上 USB”，不能执行 USB 命令。"""
        from audiomixing import usb_auto

        self.assertTrue(usb_auto.is_usb_serial("R58M123ABC"))
        self.assertFalse(usb_auto.is_usb_serial("192.168.1.5:5555"))
        self.assertFalse(usb_auto.is_usb_serial("127.0.0.1:5555"))
        self.assertFalse(usb_auto.is_usb_serial("emulator-5554"))
        self.assertFalse(usb_auto.is_usb_serial(""))

    def test_prepare_device_stops_when_disabled(self):
        """★ 2.46.9：关掉开关后，剩下的命令不再继续跑。"""
        from audiomixing import usb_auto

        calls = []

        def fake_run(adb, args, timeout=8.0):
            calls.append(list(args))
            return 0, "ok", ""

        old = usb_auto._run
        usb_auto._run = fake_run
        try:
            usb_auto.prepare_device("adb", "S1",
                                    should_run=lambda: len(calls) < 1)
        finally:
            usb_auto._run = old
        self.assertEqual(len(calls), 1, "第一条命令之后应立刻停")

    def test_prepare_device_uses_fixed_commands(self):
        """★ 2026-12-19：默认只启动手机 App，绝不自动改 USB 功能/开 USB 网络共享。"""
        from audiomixing import usb_auto

        calls = []

        def fake_run(adb, args, timeout=8.0):
            calls.append(list(args))
            return 0, "ok", ""

        old = usb_auto._run
        usb_auto._run = fake_run
        try:
            out = usb_auto.prepare_device("adb", "S1")
            default_calls = [" ".join(item) for item in calls]
            calls.clear()
            out2 = usb_auto.prepare_device("adb", "S1", enable_tether=True)
            tether_calls = [" ".join(item) for item in calls]
        finally:
            usb_auto._run = old
        self.assertTrue(any("am start -n com.audiomixing.app/.MainActivity" in s for s in default_calls))
        self.assertFalse(any("rndis" in s or "tethering start" in s or "setFunctions" in s
                             for s in default_calls),
                         "默认不能自动开 USB 网络共享（会改整机上网路由）")
        self.assertEqual(out["serial"], "S1")
        self.assertEqual(len(out["results"]), 1, "默认只跑 am start 一条命令")
        self.assertTrue(any("am start -n com.audiomixing.app/.MainActivity" in s for s in tether_calls))
        self.assertTrue(any("tethering start --usb" in s for s in tether_calls))
        self.assertEqual(out2["serial"], "S1")
        self.assertEqual(len(out2["results"]), 4)

    def test_usb_tether_opt_in_api_and_persistence(self):
        """★ 2026-12-19：USB 网络共享必须由用户显式开启；接口/配置/引擎状态行为一致，且重启后仍记住。"""
        from audiomixing.config import Config
        from audiomixing.webui import AudioMixingApi

        node = AudioMixingNode(_config_stub(name="cfg", node_id="cfg-node"),
                               audio_port=free_udp_port(), discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        try:
            api = AudioMixingApi(node)
            self.assertFalse(api.status()["usb_auto"].get("tether", False))
            api.set_settings({"usb_tether": True})
            self.assertTrue(node.config.usb_tether)
            self.assertTrue(api.status()["usb_auto"]["tether"])
            # 保存到 config.json 后重新加载，显式开启的状态不会丢
            saved = _mkdtemp(prefix="am-usb-tether-") / "config.json"
            node.config.save(saved)
            self.assertTrue(Config.load(saved, create=False).usb_tether)
            api.set_settings({"usb_tether": False})
            self.assertFalse(node.config.usb_tether)
            self.assertFalse(api.status()["usb_auto"]["tether"])
        finally:
            node.stop()

    def test_bridge_passes_tether_flag_to_prepare_device_only_when_enabled(self):
        """★ 后台 bridge 只有在用户显式开启 usb_tether 时才会让 prepare_device 去开共享。"""
        from audiomixing import usb_auto

        for flag in (False, True):
            calls = []

            def fake_prepare(adb, serial, should_run=None, enable_tether=False):
                calls.append(enable_tether)
                return {"serial": serial, "results": [{"cmd": "am start", "code": 0, "out": "", "err": ""}]}

            with mock.patch.object(usb_auto, "device_states", return_value={"S1": "device"}), \
                    mock.patch.object(usb_auto, "has_app", return_value=True), \
                    mock.patch.object(usb_auto, "prepare_device", side_effect=fake_prepare):
                bridge = usb_auto.UsbAutoBridge(tether_enabled=lambda f=flag: f)
                bridge.adb = "adb"
                bridge.start()
                for _ in range(100):
                    if calls:
                        break
                    time.sleep(0.02)
                bridge.stop()
            self.assertEqual(calls, [flag],
                             "enable_tether 必须与用户开关一致（默认 False 不能去改整机路由）")


class Test20261130AuditRegressions(unittest.TestCase):
    """★ 2026-11-30：本轮审计的关键回归（配置损坏 / 并发保存 / 流回收 / 退出）。"""

    def test_config_load_survives_broken_container_shapes(self):
        """合法 JSON 但不是对象、或关键字段为 null 时，启动不能崩。"""
        p = _mkdtemp("am-cfg-shape-") / "config.json"
        p.write_text("[]", encoding="utf-8")
        cfg = Config.load(p, create=False)
        self.assertTrue(cfg.node_id, "非对象 JSON 也要能拿到可用的默认配置")

        p.write_text(json.dumps({"routes": None, "channel_sources": None,
                                 "web_port": "abc"}), encoding="utf-8")
        cfg = Config.load(p, create=False)
        self.assertEqual(cfg.routes, [], "routes=null 不能被当成可迭代对象使用")
        self.assertEqual(cfg.channel_sources, [])
        self.assertEqual(cfg.web_port, 17800, "坏端口要回落到默认值")

    def test_config_load_backs_up_corrupt_json_and_invalid_utf8(self):
        """★ 2.59.24（审查第 5 条）：坏 JSON / 非法 UTF-8 先留 .corrupt 原件再写默认配置。"""
        for payload in (b'{"routes": [', b'\xff\xfe\x00broken-utf8'):
            home = _mkdtemp("am-cfg-corrupt-")
            p = home / "config.json"
            p.write_bytes(payload)
            cfg = Config.load(p, create=True)
            self.assertTrue(getattr(cfg, "_load_recovery", None), "必须记录恢复原因")
            backups = sorted(home.glob("config.json.corrupt-*"))
            self.assertEqual(len(backups), 1, "必须备份坏配置原件")
            self.assertEqual(backups[0].read_bytes(), payload)
            self.assertEqual(cfg.web_port, 17800)
            self.assertIsInstance(json.loads(p.read_text(encoding="utf-8")), dict)

    def test_config_load_sanitizes_bad_scalar_fields_and_port_edges(self):
        """★ 2.59.24（审查第 6/8 条）：单个标量写坏/端口越界不能阻止启动。"""
        home = _mkdtemp("am-cfg-scalars-")
        p = home / "config.json"
        p.write_text(json.dumps({
            "netmic_jitter_ms": "abc", "jitter_ms": "bad", "channel_gain": "oops",
            "route_epoch": "x", "accept_unknown": "nope", "name": 123,
            "web_port": 80, "audio_port": 65534, "discovery_port": 65535,
            "broadcast_port": 0,
        }, ensure_ascii=False), encoding="utf-8")
        cfg = Config.load(p, create=False)
        self.assertEqual(cfg.netmic_jitter_ms, 50)
        self.assertEqual(cfg.jitter_ms, 55.0)
        self.assertEqual(cfg.channel_gain, 1.0)
        self.assertEqual(cfg.route_epoch, 0)
        self.assertFalse(cfg.accept_unknown)
        self.assertEqual(cfg.web_port, 17800)
        self.assertEqual(cfg.audio_port, 47831)
        self.assertEqual(cfg.discovery_port, 17830)
        self.assertEqual(cfg.broadcast_port, 47832)
        # 合法边界值要保留：web 65533、audio 65533、udp 65534
        p.write_text(json.dumps({
            "web_port": 65533, "audio_port": 65533, "discovery_port": 1024,
            "broadcast_port": 65534,
        }), encoding="utf-8")
        cfg = Config.load(p, create=False)
        self.assertEqual((cfg.web_port, cfg.audio_port, cfg.discovery_port, cfg.broadcast_port),
                         (65533, 65533, 1024, 65534))

    def test_discovery_rejects_unsafe_peer_ids(self):
        """★ 2.59.24（审查第 1 条）：发现表拒绝带引号/标签/控制字符/超长的设备 ID。"""
        reg = DiscoveryRegistry("self-node")
        for bad_id in ('evil" onclick="x', "<script>", "bad\x01id", "x" * 129):
            self.assertIsNone(reg.update({"id": bad_id, "name": "bad"}, "192.168.1.20"))
            self.assertEqual(len(reg.snapshot()), 0)
        peer = reg.update({"id": "peer-ok-1", "name": "正常设备"}, "192.168.1.21")
        self.assertIsNotNone(peer)
        self.assertEqual(peer.node_id, "peer-ok-1")

    def test_ui_q_escapes_js_and_html_attribute(self):
        """★ 2.59.24（审查第 1 条）：内联事件参数同时转义 JS 字符串与 HTML 属性。"""
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        html = (ROOT / "audiomixing" / "ui" / "index.html").read_text(encoding="utf-8")
        start = html.index("  const esc = ")
        end = html.index("  const volRow = ", start)
        snippet = html[start:end]
        code = snippet + "\nconst out = q('a\"b\\'c<d>e\\\\f\\ng'); process.stdout.write(out);"
        r = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("&quot;", out)
        self.assertIn("&#39;", out)
        self.assertIn("&lt;", out)
        self.assertIn("&gt;", out)
        self.assertNotIn('"', out)
        self.assertNotIn("'", out)
        self.assertNotIn("<", out)
        self.assertNotIn("\n", out)

    def test_concurrent_config_save_never_loses_the_file(self):
        """多线程同时保存（引擎/HTTP/托盘）不能因共用 .tmp 而互相踩掉。"""
        import concurrent.futures

        p = _mkdtemp("am-cfg-race-") / "config.json"
        cfg = Config()
        cfg.name = "racer"
        errors = []

        def work(_i: int) -> None:
            try:
                cfg.save(p, strict=True)
            except Exception as exc:  # strict=True 时任何失败都必须暴露
                errors.append(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(work, range(24)))
        self.assertEqual(errors, [])
        self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["name"], "racer")

    def test_config_snapshot_and_atomic_write_are_one_serialized_section(self):
        """★ 2.46.29：A 的旧快照不能在 B 保存后又写回旧内容。

        在 A 即将取 .tmp 路径时暂停，让 B 完整保存，再放行 A。旧实现 data 在
        锁外构造，最终磁盘=A、内存=B；只锁 tmp.write/replace 不够。
        """
        p = _mkdtemp("am-cfg-stale-") / "config.json"
        cfg = Config()
        cfg.name = "initial"
        cfg.save(p, strict=True)
        a_ready = threading.Event()
        b_done = threading.Event()
        original = pathlib.Path.with_suffix

        from audiomixing.config import _SAVE_LOCK

        def controlled(self, suffix):
            if suffix == ".tmp" and threading.current_thread().name == "saver-a":
                a_ready.set()
                # 新实现已在锁内，不能等待 B（否则就是测试自己制造死锁）；
                # 旧实现此时尚未持锁，会在这里等 B 先保存，从而复现旧快照覆盖。
                if not _SAVE_LOCK.locked():
                    self.assertTrue(b_done.wait(10))
            return original(self, suffix)

        errors = []

        def save_a():
            try:
                cfg.name = "A"
                cfg.save(p, strict=True)
            except Exception as exc:
                errors.append(exc)

        def save_b():
            try:
                cfg.name = "B"
                cfg.save(p, strict=True)
                b_done.set()
            except Exception as exc:
                errors.append(exc)
                b_done.set()

        with mock.patch.object(pathlib.Path, "with_suffix", autospec=True,
                               side_effect=controlled):
            a = threading.Thread(target=save_a, name="saver-a")
            b = threading.Thread(target=save_b, name="saver-b")
            a.start()
            self.assertTrue(a_ready.wait(10))
            b.start()
            b.join(10)
            a.join(10)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["name"], "B",
                         "后完成的新快照 B 不能被 A 的旧快照覆盖")

    def test_new_stream_without_routes_does_not_evict_the_playing_one(self):
        """首包还没认领路由时，不能按"同一对端"删掉正在播的流；认领后再回收旧流。"""
        r = Receiver("self", 0)
        old = StreamInfo(ssrc=1, codec=proto.CODEC_PCM_S16)
        old.node_id = "peer-a"
        new = StreamInfo(ssrc=2, codec=proto.CODEC_PCM_S16)
        new.node_id = "peer-a"
        with r._lock:
            r.streams[1] = old
            r.buffers[1] = JitterBuffer(route_ids=["route-1"])
            r._owners[1] = "peer-a"
            r.streams[2] = new
            r.buffers[2] = JitterBuffer()
            r._owners[2] = "peer-a"
        r._evict_superseded(2)
        self.assertIn(1, r.streams, "没有路由信息的新流不能误删正在播的那一路")
        r.assign_routes(2, ["route-1"])
        self.assertNotIn(1, r.streams, "同一路重启、新流认领后，旧流应被回收")
        self.assertIn(2, r.streams)

    def test_a_sender_that_never_started_is_rebuilt(self):
        """★ 2026-11-30 真机：建会话时音源打不开，会话留在表里但线程没起来。

        旧逻辑 `same_target` 只看 host/port/codec，会一直跳过它 → 广播永远 0 包。
        """
        from audiomixing.engine import sender_session_dead

        session = SenderSession(ToneSource(1000.0, 10), "127.0.0.1", 9)
        self.assertFalse(sender_session_dead(session),
                         "刚创建、还在 start 窗口里的会话不能判死（否则会重复开采集）")
        session.started_at = time.time() - 10.0
        self.assertTrue(sender_session_dead(session), "没启动、没发过包 → 必须重建")

        session.packets_sent = 1
        self.assertFalse(sender_session_dead(session), "发过数据的会话不再判死")

        session.packets_sent = 0

        class _Alive:
            def is_alive(self) -> bool:
                return True

        session._thread = _Alive()  # type: ignore[assignment]
        self.assertFalse(sender_session_dead(session), "线程还活着就不能重建")

    def test_node_stop_stops_local_pass_through(self):
        """★ 停止服务后本机广播监听不能继续占着设备出声。"""
        cfg = Config()
        cfg.node_id = "stop-loop"
        cfg.name = "stop-loop"
        cfg.routes = []
        cfg.manual_peers = []
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)

        class FakeLoop:
            stopped = False

            def stop(self) -> None:
                self.stopped = True

        fake = FakeLoop()
        node._loop = fake
        node._loop_key = ("fake",)
        try:
            node.stop()
            self.assertTrue(fake.stopped)
            self.assertIsNone(node._loop)
            self.assertIsNone(node._loop_key)
        finally:
            node.stop()


class Test20261201ColdDeviceCompat(unittest.TestCase):
    """★ 2026-12-01：冷门机型/驱动改名后的通用兜底。

    用户反馈「一些冷门的机型会出现无法使用我们软件的情况」。已确认的直接原因是
    端点友好名与配置里保存的名字不一致（Surface Pro 8 诊断包），修复思路：
    名字匹配改成分数制（精确 > 去 [loopback] > 包含 > 括号硬件名 > 词重叠）、
    默认端点按 eConsole/eMultimedia/eCommunications 三个角色回退、路由音源与
    送声目标同样做名字归一；顺带堵上「一块坏端点拖垮整个设备清单」和
    「打包 24 位格式按 4 字节读写」这两个兼容性隐患。
    """

    def test_endpoint_score_matches_a_renamed_speaker(self) -> None:
        from audiomixing.audio.backends import wasapi as w

        self.assertEqual(
            w._endpoint_match_score("扬声器 (Realtek(R) Audio)", "扬声器 (Realtek(R) Audio)"), 100)
        self.assertGreaterEqual(
            w._endpoint_match_score("扬声器 (Realtek(R) Audio) [loopback]", "扬声器 (Realtek(R) Audio)"), 95)
        # Surface Pro 8 诊断包的真实一对：配置里多了一整段硬件前缀。
        self.assertGreaterEqual(
            w._endpoint_match_score(
                "Surface Omnisonic 扬声器 (Surface High Definition Audio) [loopback]",
                "扬声器 (Surface High Definition Audio)"), 80)
        self.assertEqual(
            w._endpoint_match_score("扬声器 (Realtek(R) Audio)", "麦克风 (USB Microphone)"), 0)

    def test_endpoint_score_prefers_the_right_sibling(self) -> None:
        """同一块声卡上的扬声器和耳机括号名相同，扬声器必须比耳机更像。"""
        from audiomixing.audio.backends import wasapi as w

        selector = "Surface Omnisonic 扬声器 (Surface High Definition Audio) [loopback]"
        speaker = w._endpoint_match_score(selector, "扬声器 (Surface High Definition Audio)")
        phones = w._endpoint_match_score(selector, "耳机 (Surface High Definition Audio)")
        self.assertGreater(speaker, phones)

    def test_endpoint_id_detection(self) -> None:
        from audiomixing.audio.backends import wasapi as w

        self.assertTrue(w._looks_like_endpoint_id("{0.0.0.00000000}.{6c3e0d3d-1111-2222-3333-444455556666}"))
        self.assertTrue(w._looks_like_endpoint_id("{0.0.1.00000000}.{6c3e0d3d-1111-2222-3333-444455556666}"))
        self.assertFalse(w._looks_like_endpoint_id("扬声器 (Realtek(R) Audio)"))

    def test_default_endpoint_falls_back_across_roles(self) -> None:
        """只在 eMultimedia 上设了默认设备的机器，不能判成「没有默认输出」。"""
        from audiomixing.audio.backends import wasapi as w

        class _Dev:
            valid = True

            def release(self) -> None:
                pass

        class _Enum:
            def __init__(self) -> None:
                self.roles: list[int] = []

            def get_default_audio_endpoint(self, flow, role):
                self.roles.append(role)
                if role == 0:
                    raise OSError("E_NOTFOUND")
                return _Dev()

        enum = _Enum()
        dev = w._default_endpoint(enum, w.eRender)
        self.assertIsNotNone(dev)
        self.assertEqual(enum.roles, [0, 1], "eConsole 失败后必须继续试 eMultimedia")

    def test_24_bit_packed_formats_round_trip(self) -> None:
        """打包 24 位是 3 字节/样本；24 位装在 32 位容器里才是 4 字节。"""
        from audiomixing.audio.backends import wasapi as w

        packed = {"sample_format": "s24", "bits": 24, "block_align": 6, "channels": 2}
        wide = {"sample_format": "s24", "bits": 24, "block_align": 8, "channels": 2}
        self.assertEqual(w._sample_bytes(packed, 2), 3)
        self.assertEqual(w._sample_bytes(wide, 2), 4)

        samples = [0.5, -0.25, 0.0, 0.125]
        raw = w._encode_device_bytes(samples, packed)
        self.assertEqual(len(raw), len(samples) * 3, "打包 24 位必须是 3 字节/样本")
        for got, want in zip(w._decode_device_bytes(raw, 2, packed), samples):
            self.assertAlmostEqual(got, want, places=4)

        raw = w._encode_device_bytes(samples, wide)
        self.assertEqual(len(raw), len(samples) * 4)
        for got, want in zip(w._decode_device_bytes(raw, 2, wide), samples):
            self.assertAlmostEqual(got, want, places=4)

    def test_one_broken_endpoint_does_not_empty_the_device_list(self) -> None:
        """驱动给了一块坏端点（连 id 都取不到），整个设备清单也不能变空。"""
        from audiomixing.audio import base as audio_base
        from audiomixing.audio.backends import wasapi as w

        class _Dev:
            def __init__(self, name: str, broken: bool = False) -> None:
                self.name = name
                self.broken = broken
                self.released = False

            def get_id(self) -> str:
                if self.broken:
                    raise ValueError("bad endpoint")
                return "id-" + self.name

            def release(self) -> None:
                self.released = True

        class _Collection:
            def __init__(self, items) -> None:
                self.items = items

            def count(self) -> int:
                return len(self.items)

            def item(self, i):
                return self.items[i]

            def release(self) -> None:
                pass

        class _Enum:
            def enum_audio_endpoints(self, flow, state):
                return _Collection([_Dev("坏的", broken=True), _Dev("好的")])

            def get_default_audio_endpoint(self, flow, role):
                raise OSError("E_NOTFOUND")

            def release(self) -> None:
                pass

        with mock.patch.object(w.wc, "create_device_enumerator", return_value=_Enum()), \
                mock.patch.object(w.wc, "device_friendly_name", side_effect=lambda dev: dev.name), \
                mock.patch.object(w, "_ensure_com"):
            got = w._endpoint_devices(w.eRender, audio_base.KIND_SINK)
        self.assertEqual([d.name for d in got], ["好的"])

    def test_a_renamed_route_source_and_sink_resolve_to_real_names(self) -> None:
        """路由上的音源/送声目标被驱动改名后，也要按真实端点名打开。"""
        from audiomixing.audio import base as audio_base
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode

        node = AudioMixingNode.__new__(AudioMixingNode)
        node.config = Config()
        node.devices = []
        node._notes = []
        node.note = lambda text: node._notes.append(str(text))
        node.save_config = lambda *a, **k: None
        speaker = "扬声器 (Surface High Definition Audio)"
        phones = "耳机 (2- C34CHR (Realtek(R) Audio))"
        node.devices = [
            audio_base.AudioDevice("id-speaker", speaker, audio_base.KIND_SOURCE,
                                   "wasapi", "loopback", is_default=True),
            audio_base.AudioDevice("id-phones", phones, audio_base.KIND_SINK,
                                   "wasapi", "render"),
        ]
        node.default_source_spec = lambda: {"backend": "wasapi", "device": "@default", "loopback": True}
        node.default_sink_spec = lambda: {"backend": "wasapi", "device": "@default"}

        spec = node._source_spec_for({
            "kind": "route",
            "source_device": "Surface Omnisonic 扬声器 (Surface High Definition Audio) [loopback]",
        })
        self.assertEqual(spec["device"], speaker)
        self.assertTrue(spec["loopback"])

        sink = node._sink_spec_for({"sink_device": "2- C34CHR (Realtek(R) Audio)"})
        self.assertEqual(sink["device"], phones)

class TestThemeAndLanguage20261214(unittest.TestCase):
    """★ 2026-12-14：中文名「乐桥」+ 界面多语言（中英日韩）+ 8 套主题色。

    这轮改动大多是"看上去对不对"，单测抓不到；但有三条硬事实可以钉住：
      ① 五个页面都真的引入了共享运行时 —— 否则改了 kit.js 某些页面不跟着变；
      ② `:root` 必须保留字面量兜底 —— 曾经令牌化把 `--bg` 写成 `var(--bg)`，
         kit.js 一旦没加载整页就没有颜色（自引用）；
      ③ 译文表三种语言都在，且不是空壳（防止以后只留一个 en 键占位）。
    """

    UI = ROOT / "audiomixing" / "ui"
    PAGES = ("index.html", "phone.html", "listen.html", "mic.html", "app.html")

    def test_every_page_loads_the_shared_kit(self) -> None:
        for name in self.PAGES:
            html = (self.UI / name).read_text(encoding="utf-8")
            self.assertIn("/ui/kit.js", html, "%s 没引入主题/语言运行时" % name)
            self.assertIn("/ui/kit-dict.js", html, "%s 没引入译文表" % name)
            self.assertIn("/ui/kit-dict-extra.js", html, "%s 没引入补充译文层" % name)

    def test_root_keeps_literal_fallbacks_not_self_reference(self) -> None:
        for name in self.PAGES:
            html = (self.UI / name).read_text(encoding="utf-8")
            self.assertNotIn("--bg:var(--bg)", html, "%s 的 :root 自引用了" % name)
            self.assertIn("--bg:#", html, "%s 的 :root 少了兜底底色" % name)


class TestUiResponsiveness20261218(unittest.TestCase):
    """★ 2.52.17 用户：「软件现在感觉反应有点慢，有时候按键按下去没有反应」。

    两条根因都用可自动验证的判据钉住：
      ① 服务端：/api/status 每 800ms 被面板拉一次，旧实现每次都在 channel 状态里
         重新枚举两轮 WASAPI（实测 55~70ms），并占着 GIL；现在复用设备清单快照；
      ② 前端：轮询把设备卡片/勾选区整块 innerHTML 换掉，用户按下跨过重画那一下
         click 就丢了；现在按着不重画、内容没变不碰 DOM、松手后自动补一轮。
    """

    def setUp(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import AudioMixingApi

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "2024TSJ"
        cfg.routes = []
        cfg.broadcast = True
        cfg.listen = False
        cfg.local = False
        cfg.channel_sources = []
        cfg.broadcast_excluded = []
        self.node = AudioMixingNode(cfg, audio_port=47899, discovery_port=47898, simulate=False)
        self.api = AudioMixingApi(self.node)
        self._real_list_all = audio_base.list_all_devices
        self.calls = 0

        def counting():
            self.calls += 1
            return list(self.node.devices)

        audio_base.list_all_devices = counting

    def tearDown(self) -> None:
        audio_base.list_all_devices = self._real_list_all
        try:
            self.node.stop()
        except Exception:
            pass

    def _html(self) -> str:
        return (ROOT / "audiomixing" / "ui" / "index.html").read_text(encoding="utf-8")

    def test_status_does_not_reenumerate_wasapi_every_poll(self) -> None:
        speaker = "扬声器 (__am_fake_20261217__)"
        self.node.devices = [
            audio_base.AudioDevice("s1", speaker, audio_base.KIND_SINK, "wasapi", "render", is_default=True),
            audio_base.AudioDevice("c1", speaker, audio_base.KIND_SOURCE, "wasapi", "loopback", is_default=True),
        ]
        self.node.config.channel_sources = [speaker]
        self.node.config.local = True
        self.api.status()
        self.api.status()
        self.api.status()
        self.assertLessEqual(self.calls, 1,
                             "3 次 /api/status 最多枚举一次设备；旧实现每次至少枚举两轮")
        # 设备清单换了（新设备接上/拔掉）必须能重新认出来，不能一直吃旧缓存。
        self.node.devices = []
        self.node.devices_refreshed_at = 0.0
        self.assertIn(speaker, self.node.channel_sources_report()["configured"])
        self.assertNotIn(speaker, self.node.channel_sources_report()["usable"])
        self.assertGreaterEqual(self.calls, 2, "设备清单变化后必须重新取一次枚举")

    def test_find_device_can_reuse_a_device_snapshot(self) -> None:
        devs = [audio_base.AudioDevice("id-1", "扬声器 (快照)", audio_base.KIND_SINK,
                                       "wasapi", "render", is_default=True)]
        found = audio_base.find_device("扬声器 (快照)", devices=devs)
        self.assertIsNotNone(found)
        self.assertEqual(found.id, "id-1")
        self.assertEqual(self.calls, 0, "传了设备快照就不该再调 list_all_devices()")

class Test20261218ThemeGuideQuality(unittest.TestCase):
    """★ 2.52.18：主题自定义入口可点、顶部二级菜单悬浮、快速上手重做、
    音质切换更及时、手机主题跟随电脑（PC 侧：主题入库 + 随信标下发）。"""

    def _html(self) -> str:
        return (ROOT / "audiomixing" / "ui" / "index.html").read_text(encoding="utf-8")

    def test_theme_endpoint_saves_and_beacon_carries_it(self) -> None:
        from audiomixing.config import Config
        from audiomixing.engine import AudioMixingNode
        from audiomixing.webui import AudioMixingApi, normalize_theme

        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        api = AudioMixingApi(node)
        try:
            got = normalize_theme({"appearance": "light", "base": "purple",
                                   "custom": True, "c1": "#FF0066", "c2": "#ffcc00",
                                   "gradient": True})
            self.assertEqual(got["appearance"], "light")
            self.assertEqual(got["c1"], "#ff0066")
            self.assertTrue(got["custom"])
            # 不合法颜色/预设收敛为安全默认
            bad = normalize_theme({"appearance": "x", "base": "pink",
                                   "custom": True, "c1": "nope"})
            self.assertEqual(bad["appearance"], "dark")
            self.assertEqual(bad["base"], "blue")
            self.assertFalse(bad["custom"])

            r = api.set_theme(got)
            self.assertTrue(r["ok"])
            self.assertEqual(api.theme()["theme"]["c1"], "#ff0066")
            res = api.status()
            self.assertEqual(res["node"]["name"], "本机")
            # 随信标下发给手机（引擎的 theme_provider 读当前配置）
            beacon_theme = node._beacon_theme()
            self.assertEqual(beacon_theme["appearance"], "light")
            self.assertEqual(beacon_theme["c1"], "#ff0066")
            self.assertTrue(beacon_theme["gradient"])
            # 配置文件里也持久化了（重读后仍一致）
            again = Config.load(getattr(api, "config_save_path", None) or None, create=False)
            if getattr(api, "config_save_path", None) is not None:
                self.assertEqual(again.theme.get("appearance"), "light")
        finally:
            node.stop()

    def test_auto_quality_switches_faster(self) -> None:
        from audiomixing import engine as engine_mod

        self.assertLessEqual(engine_mod.AUTO_QUALITY_EVAL_S, 2.5, "自动音质要更快复评")
        self.assertLessEqual(engine_mod.AUTO_QUALITY_SWITCH_COOLDOWN_S, 10.0, "切档冷却不能太长")


class Test20261218DeepBugHunt(unittest.TestCase):
    """★ 2026-12-18 深度找 bug（换模型后的系统审计）：每一条都是先复现、再修。"""

    def test_ping_reaches_peers_discovered_after_the_first_one(self) -> None:
        """时钟同步 PING 的目标表不能在第一台对端出现后就冻死。

        旧实现把 targets 算一次就传给 `Receiver.ping_loop(lambda: targets)`（阻塞到
        receiver 停止），之后新上线的设备永远收不到 PING → 时钟锁不上。
        """
        pa = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        pb = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        pa.bind(("127.0.0.1", 0))
        pb.bind(("127.0.0.1", 0))
        pa.settimeout(0.2)
        pb.settimeout(0.2)
        node = AudioMixingNode(_config_stub(name="ping", node_id="node-ping"),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)

        def saw_ping(sock, seconds: float) -> bool:
            end = time.time() + seconds
            while time.time() < end:
                try:
                    data, _addr = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                pkt = proto.decode(data)
                if pkt is not None and pkt.type == proto.T_PING:
                    return True
            return False

        try:
            node.registry.update({"wl": 1, "id": "peer-a", "name": "手机A",
                                  "audio_port": pa.getsockname()[1], "web_port": 0}, "127.0.0.1")
            self.assertTrue(saw_ping(pa, 4.0), "第一台对端应当很快收到 PING")
            node.registry.update({"wl": 1, "id": "peer-b", "name": "手机B",
                                  "audio_port": pb.getsockname()[1], "web_port": 0}, "127.0.0.1")
            self.assertTrue(saw_ping(pb, 4.0),
                            "第一台之后才上线的对端也必须收到 PING（否则时钟永远锁不上）")
        finally:
            node.stop()
            pa.close()
            pb.close()

    def test_a_malformed_gain_in_peer_stats_cannot_wedge_route_reconciliation(self) -> None:
        """一条 gain 不是数字的局域网控制消息，不能让 apply_routes 永久每拍都抛。"""
        node = AudioMixingNode(_config_stub(name="gain", node_id="node-gain"),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        try:
            at = time.monotonic()
            node.receiver.control_messages.append({
                "_type": "STATS", "_at": at, "_from": "127.0.0.1:1234",
                "node": "evil-peer", "t": "stats", "gain": "not-a-number",
                "gain_rx": {"bad": 1},
            })
            node.apply_routes()
            node.apply_routes()
            self.assertGreaterEqual(node._handled_stats_at, at,
                                    "坏消息处理后时间戳要前移，否则每拍都会重放同一颗雷")
            # 后续正常消息也要能落地（_handled_stats_at 已经越过坏消息）。
            time.sleep(0.01)
            at2 = time.monotonic()
            node.receiver.control_messages.append({
                "_type": "STATS", "_at": at2, "_from": "127.0.0.1:1234",
                "node": "evil-peer", "t": "stats", "want_listen": False,
            })
            node.apply_routes()
            self.assertGreaterEqual(node._handled_stats_at, at2)
        finally:
            node.stop()

    def test_config_with_method_name_key_does_not_override_save(self) -> None:
        """配置里出现 "save" 这类方法名键时，不能把 cfg.save 覆盖成字符串。"""
        tmp = _mkdtemp(prefix="am-config-shadow-")
        p = tmp / "config.json"
        p.write_text(json.dumps({"save": "oops", "audio_port": "not-a-port"}), encoding="utf-8")
        cfg = Config.load(p)
        self.assertTrue(callable(cfg.save), "未知键不能覆盖 Config 的实例方法")
        self.assertEqual(cfg.audio_port, 47831)
        cfg.name = "测试改名"
        cfg.save(p)
        self.assertEqual(Config.load(p).name, "测试改名")

    def test_malformed_beacon_cannot_kill_discovery_listener(self) -> None:
        """发现端口收到的坏形状信标只能被忽略，绝不能让监听线程退出。"""
        reg = DiscoveryRegistry("self-node")
        for bad in ({"wl": 1, "id": "p1", "audio_port": "abc"},
                    {"wl": 1, "id": "p2", "sources": 5},
                    {"wl": 1, "id": "p3", "bt": 7}):
            peer = reg.update(bad, "127.0.0.1")
            self.assertIsNotNone(peer, "坏字段应被收敛成默认值，而不是抛异常")
        self.assertEqual(reg.get("p1").audio_port, 0)
        self.assertEqual(reg.get("p2").sources, [])
        self.assertEqual(reg.get("p3").bt_devices, [])

        port = free_udp_port()
        reg2 = DiscoveryRegistry("self-node")
        svc = BeaconService(reg2, "self-node", "本机", 47831, 0,
                            lambda: [], lambda: [], port=port)
        svc.start()
        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            raw.sendto(json.dumps({"wl": 1, "id": "bad-1", "audio_port": "abc",
                                   "sources": 5, "bt": 7}).encode("utf-8"),
                       ("127.0.0.1", port))
            time.sleep(0.15)
            raw.sendto(json.dumps({"wl": 1, "id": "good-1", "name": "好设备",
                                   "audio_port": 47831, "web_port": 0, "ctl": 1}).encode("utf-8"),
                       ("127.0.0.1", port))
            deadline = time.time() + 3.0
            while time.time() < deadline and reg2.get("good-1") is None:
                time.sleep(0.05)
            self.assertIsNotNone(reg2.get("good-1"),
                                 "坏信标之后监听线程必须还活着，后续正常信标照常登记")
        finally:
            raw.close()
            svc.stop()

    def test_sender_stats_use_the_target_peer_identity(self) -> None:
        """真实发送会话的统计必须按**目标对端**归账，而不是按本机 node_id。"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.15)
        port = sock.getsockname()[1]
        node = AudioMixingNode(_config_stub(name="PC", node_id="pc-self"),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        try:
            node.registry.update({"wl": 1, "id": "phone-1", "name": "手机",
                                  "audio_port": port, "web_port": 0, "ctl": 1,
                                  "disc_port": port, "smart": 1, "platform": "Android-14"},
                                 "127.0.0.1")
            node.config.smart_link = ["phone-1"]
            node.set_routes([{"id": "r1", "from": ["self"], "to": ["phone-1"], "gain": 0.75}],
                            persist=False)
            deadline = time.time() + 2.0
            session = None
            while time.time() < deadline:
                session = node.sender.get("r1|phone-1")
                if session is not None and int(getattr(session, "packets_sent", 0) or 0) > 0:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(session, "发送会话应当建起来")
            self.assertEqual(getattr(session, "target_node_id", ""), "phone-1",
                             "会话必须记住目标对端身份（session.node_id 是本机 ssrc 派生用的）")
            # 清掉旧包（限时：音频包每 10ms 一个，不能等超时），再强制推一轮，
            # 看这一轮里这台手机收到的所有统计是否口径一致。
            drain_end = time.time() + 0.15
            while time.time() < drain_end:
                try:
                    sock.recvfrom(8192)
                except socket.timeout:
                    continue
            node._send_peer_stats(force=True)
            bodies = []
            end = time.time() + 0.35
            while time.time() < end:
                try:
                    data, _addr = sock.recvfrom(8192)
                except socket.timeout:
                    continue
                pkt = proto.decode(data)
                if pkt is not None and pkt.type == proto.T_STATS:
                    bodies.append(pkt.json())
            self.assertTrue(bodies, "应当收到至少一条统计包")
            for body in bodies:
                self.assertTrue(body.get("sending"), "正在送的这条链路必须报 sending=true")
                self.assertTrue(body.get("want_listen"), "目标开着智连时必须报 want_listen=true")
                self.assertAlmostEqual(float(body.get("gain", -1)), 0.75, places=3,
                                       msg="同一条统计里必须带上这条链路的共享增益")
            # 广播页的「已发多少」也要按目标对端对得上账。
            class _FakeChannel:
                route_id = "channel|phone-1"
                target_node_id = "phone-1"
                node_id = "pc-self"
                packets_sent = 7
                bytes_sent = 700
            node.sender.sessions["channel|phone-1"] = _FakeChannel()  # type: ignore[assignment]
            state = node.broadcast_receiver_state()
            row = next(r for r in state["receiver_list"] if r["node_id"] == "phone-1")
            self.assertEqual(row["sent_packets"], 7)
            self.assertEqual(row["sent_bytes"], 700)
            self.assertEqual(state["targets"], 1, "不应出现一个本机 id 的假目标")
        finally:
            node.sender.sessions.pop("channel|phone-1", None)
            node.stop()
            sock.close()

    def test_netmic_underrun_keeps_fresh_audio_and_fades_smoothly(self) -> None:
        """多手机混音（NetMic.take）欠载时不能丢掉刚到的真实样本、也不能硬跳到 0。"""
        from audiomixing.audio.backends import netmic

        mic = netmic.NetMic("欠载测试机", 48000)
        mic.push(array("h", [12000] * (2400 + 100)).tobytes())   # 常量 +0.366
        # 一次推入 2500 帧会被 push 自身当成"大块"把预填充抬到 ~78ms；这里只测欠载
        # 逻辑，所以按 20ms 块的稳态把 cushion 定回 50ms（2400 帧）。
        mic.cushion_frames = 2400
        mic._primed = False
        for _ in range(5):
            full = mic.take(480)
            self.assertEqual(len(full), 480)
        out = mic.take(480)          # 队列只剩 100 帧 → 欠载
        self.assertEqual(len(out), 480)
        level = 12000 / 32768.0
        for v in out[:100]:
            self.assertAlmostEqual(v, level, places=3,
                                   msg="刚取出的 100 个真实样本必须保留，不能被旧块顶掉")
        self.assertLess(out[100], level, "缺口从最后一个真实样本开始线性淡出")
        self.assertGreater(out[100], level - 0.02, "淡出第一步不能出现台阶/咔哒声")
        self.assertLessEqual(abs(out[-1]), 1e-3, "缺口末尾淡到 0")
        self.assertLess(max(abs(b - a) for a, b in zip(out, out[1:])), 0.01,
                        "整块相邻样本差必须很小（原实现从衰减值硬跳到 0 会听到咔）")


class Test20261219MutualSmartAndAutomation(unittest.TestCase):
    """★ 2026-12-19：点对点相互智连 + 自动化（启动/快捷键1-3 → 蓝牙/点对点）+ 前端入口。"""

    def _node(self, name: str = "auto", node_id: str = "node-auto"):
        node = AudioMixingNode(_config_stub(name=name, node_id=node_id),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        return node

    def _stats_msg(self, node, node_id: str = "phone-1", name: str = "手机",
                   host: str = "127.0.0.1", **kw) -> dict:
        msg = {"_type": "STATS", "_at": time.monotonic(), "_from": host + ":12345",
               "node": node_id, "name": name, "t": "stats"}
        msg.update(kw)
        node.receiver.control_messages.append(msg)
        return msg

    def test_mutual_smart_mirrors_peer_open_and_close(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "phone-1", "name": "手机",
                                  "audio_port": 47831, "web_port": 0}, "127.0.0.1")
            # 首次收到 false 不能撤销本机刚打开的开关（请求还在路上）。
            node.config.smart_link = ["phone-1", "手机"]
            self._stats_msg(node, smart_link=False)
            node._handle_peer_requests()
            self.assertTrue(node.smart_link_allows("phone-1", "手机"),
                            "首次 false 不应清掉本机开关")
            # 对端打开 → 本机镜像打开（本机原本没开）。
            node.config.smart_link = []
            time.sleep(0.01)
            self._stats_msg(node, smart_link=True)
            node._handle_peer_requests()
            self.assertTrue(node.smart_link_allows("phone-1", "手机"),
                            "对端开了智连，本机要镜像成相互智连")
            # 对端关闭（看到 true 后变 false）→ 本机镜像关闭。
            time.sleep(0.01)
            self._stats_msg(node, smart_link=False)
            node._handle_peer_requests()
            self.assertFalse(node.smart_link_allows("phone-1", "手机"),
                             "对端明确关闭后本机也要关闭")
        finally:
            node.stop()

    def test_peer_stats_report_smart_link_even_without_route(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.05)
        port = sock.getsockname()[1]
        node = self._node("pc", "pc-self")
        try:
            node.registry.update({"wl": 1, "id": "phone-1", "name": "手机",
                                  "audio_port": port, "web_port": 0, "ctl": 1,
                                  "disc_port": port, "smart": 1, "platform": "Android-14"},
                                 "127.0.0.1")
            node.config.smart_link = ["phone-1"]
            node._send_peer_stats(force=True)

            def read_stats(seconds: float) -> list[dict]:
                out = []
                end = time.time() + seconds
                while time.time() < end:
                    try:
                        data, _addr = sock.recvfrom(8192)
                    except socket.timeout:
                        continue
                    pkt = proto.decode(data)
                    if pkt is not None and pkt.type == proto.T_STATS:
                        out.append(pkt.json())
                return out

            on = read_stats(0.35)
            self.assertTrue(on, "开了智连却没有路由时也要把状态报给对端")
            self.assertTrue(any(b.get("smart_link") is True for b in on))
            # 关掉后要能在短时窗口里把 false 发出去（否则对端镜像状态关不掉）。
            node.config.smart_link = []
            node._send_peer_stats(force=True)
            off = read_stats(0.35)
            self.assertTrue(any(b.get("smart_link") is False for b in off),
                            "关闭智连后要通知对端 mirror-off")
        finally:
            node.stop()
            sock.close()

    def test_automation_p2p_send_switches_to_p2p_and_opens_route(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "dev-a", "name": "设备A",
                                  "audio_port": 47831, "web_port": 1}, "192.168.1.20")
            node.config.broadcast = True
            node.config.listen = True
            node.config.automations = [
                {"id": "a1", "enabled": True, "trigger": "shortcut1",
                 "action": "p2p_send", "target": "设备A", "name": "送给设备A"}]
            res = node.run_automations("shortcut1")
            self.assertTrue(res["ok"])
            self.assertEqual(res["count"], 1)
            self.assertTrue(res["results"][0]["step_results"][0]["created"])
            self.assertFalse(node.config.broadcast, "点对点自动化应把频道切回未工作")
            self.assertFalse(node.config.listen)
            def is_me(tokens):
                return any(str(t) in (node.node_id, "self") for t in (tokens or []))

            sent = [r for r in node.routes
                    if "dev-a" in [str(x) for x in r.get("to") or []]
                    and is_me(r.get("from"))]
            self.assertEqual(len(sent), 1, "应建好 本机 → 设备A 的「送给它」路由")
            # 再按一次 = 关闭这条快捷键启动的东西（用户：快捷键点击是启动，再点应当关闭）。
            res2 = node.run_automations("shortcut1")
            self.assertTrue(res2["ok"], res2)
            self.assertEqual(res2.get("action"), "stop")
            self.assertFalse(res2.get("active"))
            self.assertEqual(len([r for r in node.routes
                                  if "dev-a" in [str(x) for x in r.get("to") or []]]), 0,
                             "再点一次快捷键应关闭已打开的「送给它」路由")
            # 第三次再点 = 重新启动（不是一直只能关）。
            res2b = node.run_automations("shortcut1")
            self.assertTrue(res2b["ok"], res2b)
            self.assertEqual(res2b.get("action"), "start")
            self.assertTrue(res2b.get("active"))
            self.assertEqual(len([r for r in node.routes
                                  if "dev-a" in [str(x) for x in r.get("to") or []]]), 1)
            # 收它的方向
            node.config.automations = [
                {"id": "a2", "enabled": True, "trigger": "shortcut2",
                 "action": "p2p_listen", "target": "设备A"}]
            res3 = node.run_automations("shortcut2")
            self.assertTrue(res3["ok"])
            recv = [r for r in node.routes
                    if "dev-a" in [str(x) for x in r.get("from") or []]
                    and is_me(r.get("to"))]
            self.assertEqual(len(recv), 1, "应建好 设备A → 本机 的「收听它的」路由")
        finally:
            node.stop()

    def test_automation_bluetooth_startup_uses_always_chain(self) -> None:
        """★ 自动化蓝牙「打开」必须走面板同一条链路：写 bt_always + always_on（不是一次性 connect）。"""
        node = self._node()
        try:
            fake = [{"id": "bt-yy", "name": "悦瘾", "link": "off", "ids": ["bt-yy"]}]
            node.config.automations = [
                {"id": "bt1", "enabled": True, "trigger": "startup",
                 "action": "bt_connect", "target": "悦瘾", "name": "启动连悦瘾"}]
            with mock.patch("audiomixing.bluetooth.list_devices_cached", return_value=fake), \
                 mock.patch("audiomixing.bluetooth.always_on",
                            return_value={"ok": True, "state": "always:open:Opened"}) as on:
                res = node.run_automations("startup")
            self.assertTrue(res["ok"], res)
            on.assert_called_once_with("bt-yy")
            self.assertIn("bt-yy", node.config.bt_always, "必须写进蓝牙页同一份 bt_always 名单")
            step = res["results"][0]["step_results"][0]
            self.assertEqual(step["device"], "悦瘾")
            self.assertEqual(step["op"], "bt_connect")
            self.assertIn("悦瘾", res["results"][0]["note"])
            self.assertIn("长期放行", res["results"][0]["note"])
            runs = node.automation_runs()
            self.assertTrue(runs and runs[0]["trigger"] == "startup")
            self.assertIn("悦瘾", runs[0]["note"])
        finally:
            node.stop()

    def test_automation_api_save_validate_and_run(self) -> None:
        from audiomixing.webui import ApiError, AudioMixingApi

        node = self._node("pc", "pc-self")
        try:
            node.registry.update({"wl": 1, "id": "dev-a", "name": "设备A",
                                  "audio_port": 47831, "web_port": 1}, "192.168.1.20")
            api = AudioMixingApi(node)
            out = api.set_automations({"automations": [
                {"kind": "key", "trigger": "shortcut3", "name": "送设备A", "enabled": True,
                 "steps": [{"mode": "p2p", "op": "p2p_send_on",
                            "device": "设备A", "device_name": "设备A"}]}]})
            self.assertTrue(out["ok"])
            self.assertEqual(len(out["automations"]), 1)
            self.assertEqual(out["automations"][0]["kind"], "key")
            self.assertEqual(out["automations"][0]["steps"][0]["device"], "dev-a")
            self.assertTrue(out["automations"][0]["id"], "保存时应补上规则 id")
            self.assertTrue(node.config.automations)
            run = api.run_automations({"trigger": "shortcut3"})
            self.assertEqual(run["count"], 1)
            self.assertTrue(run["ok"])
            self.assertTrue(any("dev-a" in [str(x) for x in r.get("to") or []]
                                for r in node.routes))
            with self.assertRaises(ApiError):
                api.set_automations({"automations": [
                    {"kind": "key", "trigger": "nope",
                     "steps": [{"mode": "p2p", "op": "p2p_send_on", "device": "设备A"}]}]})
            with self.assertRaises(ApiError):
                api.run_automations({"trigger": "nope"})
            ch = api.automations()["choices"]
            self.assertEqual(ch["ops"]["bt"][0]["value"], "bt_connect")
            self.assertEqual(ch["kinds"][0]["value"], "environment")
            self.assertEqual(ch["kinds"][1]["value"], "key")
            # ★ 第四轮：主题色/语言二级卡片 + 备注字数上限也随 choices 下发
            self.assertIn("theme", [m["value"] for m in ch["modes"]])
            self.assertIn("lang", [m["value"] for m in ch["modes"]])
            self.assertEqual(ch["ops"]["theme"][0]["value"], "theme_set")
            self.assertEqual(ch["ops"]["lang"][0]["value"], "lang_set")
            self.assertEqual(ch["name_limits"], {"cjk": 5, "en": 10})
            # 必须由用户主动选一级卡片 & 至少拖一张二级卡片
            with self.assertRaises(ApiError):
                api.set_automations({"automations": [
                    {"trigger": "startup",
                     "steps": [{"mode": "broadcast", "op": "broadcast_on"}]}]})
            with self.assertRaises(ApiError):
                api.set_automations({"automations": [
                    {"kind": "environment", "trigger": "startup", "steps": []}]})
        finally:
            node.stop()

    def test_automation_validation_reads_windows_bt_and_rejects_unknown(self) -> None:
        """蓝牙读 Windows 自带设备列表（未连接也能选）；不存在的拒绝；广播/多耳机必须预选。"""
        from audiomixing.webui import ApiError, AudioMixingApi

        node = self._node("pc", "pc-self")
        try:
            node.registry.update({"wl": 1, "id": "dev-a", "name": "设备A",
                                  "audio_port": 47831, "web_port": 1}, "192.168.1.20")
            api = AudioMixingApi(node)
            bt_list = [
                {"id": "bt-a", "name": "设备A", "link": "connected", "ids": ["bt-a"]},
                {"id": "bt-b", "name": "设备B", "link": "off", "ids": ["bt-b"]},
            ]
            live_sources = [{"name": "桌面音频", "backend": "wasapi",
                             "kind_class": "system", "detail": "loopback"}]
            live_sinks = [{"name": "耳机A", "backend": "wasapi",
                           "kind_class": "output", "detail": "render"}]
            with mock.patch("audiomixing.bluetooth.list_devices_cached", return_value=bt_list), \
                 mock.patch.object(node, "source_list", return_value=live_sources), \
                 mock.patch.object(node, "sink_list", return_value=live_sinks), \
                 mock.patch("audiomixing.audio.backends.netmic.active", return_value=[]), \
                 mock.patch("audiomixing.audio.apps.list_audio_apps",
                            return_value={"supported": False, "apps": []}):
                # 蓝牙：Windows 列表里的 A（已连接）和 B（未连接）都能选
                ok = api.set_automations({"automations": [
                    {"kind": "environment", "trigger": "startup",
                     "steps": [{"mode": "bt", "op": "bt_connect",
                                "device": "设备A", "device_name": "设备A"}]}]})
                self.assertTrue(ok["ok"])
                devs = api.automations(with_devices=True)["devices"]
                self.assertEqual({d["name"] for d in devs["bt"]}, {"设备A", "设备B"},
                                 "蓝牙三级卡片应读取 Windows 自带设备列表（含未连接）")
                ok_b = api.set_automations({"automations": [
                    {"kind": "environment", "trigger": "startup",
                     "steps": [{"mode": "bt", "op": "bt_disconnect",
                                "device": "设备B", "device_name": "设备B"}]}]})
                self.assertTrue(ok_b["ok"], "已配对但未连接的蓝牙设备也应可选")
                with self.assertRaises(ApiError) as ctx:
                    api.set_automations({"automations": [
                        {"kind": "environment", "trigger": "startup",
                         "steps": [{"mode": "bt", "op": "bt_connect",
                                    "device": "设备X", "device_name": "设备X"}]}]})
                self.assertIn("Windows 蓝牙设备列表", str(ctx.exception))
                # 点对点：不存在的设备 B 拒绝
                with self.assertRaises(ApiError) as ctx:
                    api.set_automations({"automations": [
                        {"kind": "key", "trigger": "shortcut1",
                         "steps": [{"mode": "p2p", "op": "p2p_send_on",
                                    "device": "设备B", "device_name": "设备B"}]}]})
                self.assertIn("不在线", str(ctx.exception))
                # 广播：打开广播必须预先选采音设备；不存在/不可用的拒绝
                with self.assertRaises(ApiError) as ctx:
                    api.set_automations({"automations": [
                        {"kind": "key", "trigger": "shortcut1",
                         "steps": [{"mode": "broadcast", "op": "broadcast_on"}]}]})
                self.assertIn("采音设备", str(ctx.exception))
                with self.assertRaises(ApiError) as ctx:
                    api.set_automations({"automations": [
                        {"kind": "key", "trigger": "shortcut1",
                         "steps": [{"mode": "broadcast", "op": "broadcast_on",
                                    "capture_devices": ["不存在的音源"]}]}]})
                self.assertIn("不可用", str(ctx.exception))
                ok_bc = api.set_automations({"automations": [
                    {"kind": "key", "trigger": "shortcut1",
                     "steps": [{"mode": "broadcast", "op": "broadcast_on",
                                "capture_devices": ["桌面音频"]}]}]})
                self.assertTrue(ok_bc["ok"])
                self.assertEqual(ok_bc["automations"][0]["steps"][0]["capture_devices"], ["桌面音频"])
                # 多耳机：打开多耳机必须预先设置音频链接线路；设备必须真实存在
                with self.assertRaises(ApiError) as ctx:
                    api.set_automations({"automations": [
                        {"kind": "key", "trigger": "shortcut2",
                         "steps": [{"mode": "multi", "op": "multi_on"}]}]})
                self.assertIn("音频链接线路", str(ctx.exception))
                with self.assertRaises(ApiError) as ctx:
                    api.set_automations({"automations": [
                        {"kind": "key", "trigger": "shortcut2",
                         "steps": [{"mode": "multi", "op": "multi_on",
                                    "lines": [{"device": "不存在的耳机", "source_kind": "desktop"}]}]}]})
                self.assertIn("不存在", str(ctx.exception))
                ok_mo = api.set_automations({"automations": [
                    {"kind": "key", "trigger": "shortcut2",
                     "steps": [{"mode": "multi", "op": "multi_on",
                                "lines": [{"device": "耳机A", "source_kind": "desktop",
                                           "source_name": "本机桌面混音"}]}]}]})
                self.assertTrue(ok_mo["ok"])
                out_lines = ok_mo["automations"][0]["steps"][0]["lines"]
                self.assertEqual(out_lines[0]["device"], "耳机A")
                self.assertEqual(out_lines[0]["source_kind"], "desktop")
        finally:
            node.stop()

    def test_automation_broadcast_capture_and_multi_lines_execute(self) -> None:
        node = self._node()
        try:
            calls = []
            node.set_multi_out = lambda items, **kw: calls.append([dict(x) for x in items])
            node.multi_out.stats = lambda: {"enabled": True, "devices": [{"device": "耳机A"}]}
            node.config.automations = [{
                "id": "w3", "enabled": True, "kind": "key", "trigger": "shortcut3",
                "steps": [
                    {"mode": "broadcast", "op": "broadcast_on",
                     "capture_devices": ["麦克风A", "桌面音频"]},
                    {"mode": "multi", "op": "multi_on", "lines": [
                        {"device": "耳机A", "source_kind": "desktop", "source_name": "本机桌面混音"},
                        {"device": "耳机A", "source_kind": "app", "pid": 123, "source_name": "QQ音乐"},
                        {"device": "耳机B", "source_kind": "desktop"},
                    ]},
                ]}]
            res = node.run_automations("shortcut3")
            self.assertTrue(res["ok"], res)
            self.assertTrue(node.config.broadcast)
            self.assertFalse(node.config.listen)
            self.assertEqual(node.config.channel_sources, ["麦克风A", "桌面音频"])
            self.assertIn("采音", res["results"][0]["step_results"][0]["note"])
            self.assertEqual(len(calls), 1)
            items = calls[0]
            self.assertEqual({it["device"] for it in items}, {"耳机A", "耳机B"})
            ear_a = next(it for it in items if it["device"] == "耳机A")
            self.assertEqual(ear_a["sources"][0], {"kind": "desktop"})
            self.assertEqual(ear_a["sources"][1]["kind"], "app")
            self.assertEqual(ear_a["sources"][1]["pid"], 123)
            # 关闭流程：关广播 + 关多耳机
            node.config.automations = [{
                "id": "w4", "enabled": True, "kind": "key", "trigger": "shortcut2",
                "steps": [{"mode": "broadcast", "op": "broadcast_off"},
                          {"mode": "multi", "op": "multi_off"}]}]
            res2 = node.run_automations("shortcut2")
            self.assertTrue(res2["ok"], res2)
            self.assertFalse(node.config.broadcast)
            self.assertEqual(calls[-1], [])
        finally:
            node.stop()

    def test_automation_workflow_runs_multiple_step_cards_in_order(self) -> None:
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "dev-a", "name": "设备A",
                                  "audio_port": 47831, "web_port": 1}, "192.168.1.20")
            node.config.automations = [{
                "id": "w1", "enabled": True, "kind": "key", "trigger": "shortcut1",
                "steps": [
                    {"mode": "broadcast", "op": "broadcast_on",
                     "capture_devices": ["测试采音"]},
                    {"mode": "p2p", "op": "p2p_send_on", "device": "dev-a", "device_name": "设备A"},
                    {"mode": "p2p", "op": "p2p_smart_on", "device": "dev-a", "device_name": "设备A"},
                ]}]
            res = node.run_automations("shortcut1")
            self.assertTrue(res["ok"], res)
            self.assertEqual(len(res["results"][0]["step_results"]), 3)
            self.assertFalse(node.config.broadcast, "打开点对点后应切回点对点模式")
            self.assertTrue(node.smart_link_allows("dev-a", "设备A"))
            self.assertTrue(any("dev-a" in [str(x) for x in r.get("to") or []]
                                for r in node.routes))
            # 关闭流程：关送给它 / 关智连 / 打开听广播
            node.config.automations = [{
                "id": "w2", "enabled": True, "kind": "key", "trigger": "shortcut2",
                "steps": [
                    {"mode": "p2p", "op": "p2p_send_off", "device": "dev-a", "device_name": "设备A"},
                    {"mode": "p2p", "op": "p2p_smart_off", "device": "dev-a", "device_name": "设备A"},
                    {"mode": "broadcast", "op": "broadcast_listen_on"},
                ]}]
            res2 = node.run_automations("shortcut2")
            self.assertTrue(res2["ok"], res2)
            self.assertFalse(any("dev-a" in [str(x) for x in r.get("to") or []]
                                 for r in node.routes))
            self.assertFalse(node.smart_link_allows("dev-a", "设备A"))
            self.assertTrue(node.config.listen)
            self.assertFalse(node.config.broadcast)
        finally:
            node.stop()

    def test_automation_bt_disconnect_and_restart_steps(self) -> None:
        node = self._node()
        try:
            fake = [{"id": "bt-a", "name": "设备A", "link": "connected",
                     "ids": ["bt-a", "bt-a2"]}]
            node.config.automations = [{
                "id": "b1", "enabled": True, "kind": "key", "trigger": "shortcut1",
                "steps": [{"mode": "bt", "op": "bt_restart",
                           "device": "设备A", "device_name": "设备A"}]}]
            with mock.patch("audiomixing.bluetooth.list_devices_cached", return_value=fake), \
                 mock.patch("audiomixing.bluetooth.always_off",
                            return_value={"ok": True, "state": "off"}) as off, \
                 mock.patch("audiomixing.bluetooth.always_on",
                            return_value={"ok": True, "state": "always:open:Opened"}) as on:
                res = node.run_automations("shortcut1")
            self.assertTrue(res["ok"], res)
            off.assert_called_once_with("bt-a")
            on.assert_called_once_with("bt-a")
            self.assertIn("bt-a", node.config.bt_always, "重启不是关闭，名单必须保留")
            node.config.automations = [{
                "id": "b2", "enabled": True, "kind": "key", "trigger": "shortcut2",
                "steps": [{"mode": "bt", "op": "bt_disconnect",
                           "device": "设备A", "device_name": "设备A"}]}]
            with mock.patch("audiomixing.bluetooth.list_devices_cached", return_value=fake), \
                 mock.patch("audiomixing.bluetooth.always_off",
                            return_value={"ok": True, "state": "off"}) as off2:
                res2 = node.run_automations("shortcut2")
            self.assertTrue(res2["ok"], res2)
            off2.assert_called_once_with("bt-a")
            self.assertNotIn("bt-a", node.config.bt_always, "关闭后要从常开名单移除")
            # 设备不在 Windows 蓝牙列表时执行失败但不能崩
            node.config.automations = [{
                "id": "b3", "enabled": True, "kind": "key", "trigger": "shortcut3",
                "steps": [{"mode": "bt", "op": "bt_disconnect",
                           "device": "设备B", "device_name": "设备B"}]}]
            with mock.patch("audiomixing.bluetooth.list_devices_cached", return_value=fake):
                res3 = node.run_automations("shortcut3")
            self.assertFalse(res3["ok"])
            self.assertIn("不在 Windows 蓝牙设备列表里", res3["results"][0]["note"])
        finally:
            node.stop()

    def test_automation_shortcut_toggles_bt_broadcast_and_multi_off(self) -> None:
        """★ 2026-12-19 用户：「快捷键点击是启动。再点应当关闭」——验证蓝牙/广播/多耳机再点都能关。"""
        node = self._node()
        try:
            fake = [{"id": "bt-a", "name": "设备A", "link": "off", "ids": ["bt-a"]}]
            node.config.automations = [{
                "id": "t-bt", "enabled": True, "kind": "key", "trigger": "shortcut1",
                "steps": [{"mode": "bt", "op": "bt_connect",
                           "device": "设备A", "device_name": "设备A"}]}]
            with mock.patch("audiomixing.bluetooth.list_devices_cached", return_value=fake), \
                 mock.patch("audiomixing.bluetooth.always_on",
                            return_value={"ok": True, "state": "always:open:Opened"}) as on, \
                 mock.patch("audiomixing.bluetooth.always_off",
                            return_value={"ok": True, "state": "off"}) as off:
                res = node.run_automations("shortcut1")
                self.assertTrue(res["ok"], res)
                self.assertEqual(res.get("action"), "start")
                self.assertTrue(res.get("active"))
                self.assertEqual(node.automation_shortcut_states()["shortcut1"], True)
                on.assert_called_once_with("bt-a")
                self.assertIn("bt-a", node.config.bt_always)
                # 再点一次 = 关闭
                res2 = node.run_automations("shortcut1")
                self.assertTrue(res2["ok"], res2)
                self.assertEqual(res2.get("action"), "stop")
                self.assertFalse(res2.get("active"))
                self.assertIs(node.automation_shortcut_states()["shortcut1"], False)
                off.assert_called_once_with("bt-a")
                self.assertNotIn("bt-a", node.config.bt_always)
                # 第三次再点 = 重新启动
                res3 = node.run_automations("shortcut1")
                self.assertTrue(res3["ok"], res3)
                self.assertEqual(on.call_count, 2)
                self.assertTrue(res3.get("active"))

            # 广播：打开（带采音）→ 再点关闭
            node.config.automations = [{
                "id": "t-bc", "enabled": True, "kind": "key", "trigger": "shortcut2",
                "steps": [{"mode": "broadcast", "op": "broadcast_on",
                           "capture_devices": ["麦克风A"]}]}]
            r_on = node.run_automations("shortcut2")
            self.assertTrue(r_on["ok"], r_on)
            self.assertTrue(node.config.broadcast)
            r_off = node.run_automations("shortcut2")
            self.assertTrue(r_off["ok"], r_off)
            self.assertEqual(r_off.get("action"), "stop")
            self.assertFalse(node.config.broadcast, "再点一次快捷键应关闭广播")
            self.assertFalse(r_off.get("active"))

            # 多耳机：打开线路 → 再点关闭
            calls = []
            node.set_multi_out = lambda items, **kw: calls.append([dict(x) for x in items])
            node.multi_out.stats = lambda: {"enabled": True, "devices": [{"device": "耳机A"}]}
            node.config.automations = [{
                "id": "t-mo", "enabled": True, "kind": "key", "trigger": "shortcut3",
                "steps": [{"mode": "multi", "op": "multi_on", "lines": [
                    {"device": "耳机A", "source_kind": "desktop"}]}]}]
            m_on = node.run_automations("shortcut3")
            self.assertTrue(m_on["ok"], m_on)
            self.assertEqual(len(calls[-1]), 1)
            m_off = node.run_automations("shortcut3")
            self.assertTrue(m_off["ok"], m_off)
            self.assertEqual(m_off.get("action"), "stop")
            self.assertEqual(calls[-1], [], "再点一次快捷键应关闭多耳机")
        finally:
            node.stop()

    def test_automation_theme_and_language_steps_return_ui_actions_and_toggle_off(self) -> None:
        """★ 2026-12-19：自动化支持换主题色、语言（二级卡片 theme / lang；快捷键返回 ui 动作供面板应用）。"""
        from audiomixing.webui import ApiError, AudioMixingApi

        node = self._node()
        try:
            api = AudioMixingApi(node)
            ok = api.set_automations({"automations": [{
                "kind": "key", "trigger": "shortcut2", "name": "夜间模式",
                "steps": [
                    {"mode": "theme", "op": "theme_set", "theme_color": "purple"},
                    {"mode": "lang", "op": "lang_set", "language": "en"},
                ]}]})
            self.assertTrue(ok["ok"])
            steps = ok["automations"][0]["steps"]
            self.assertEqual(steps[0]["theme_color"], "purple")
            self.assertEqual(steps[1]["language"], "en")
            run = api.run_automations({"trigger": "shortcut2"})
            self.assertTrue(run["ok"], run)
            self.assertEqual(run.get("action"), "start")
            self.assertTrue(run.get("active"))
            self.assertEqual(run["results"][0].get("ui"), {"theme": "purple", "language": "en"})
            self.assertTrue(api.automations()["shortcuts"]["shortcut2"])
            # 再点一次关闭（主题色/语言由面板恢复点击前的偏好，服务端只负责把状态切回关闭）
            run2 = api.run_automations({"trigger": "shortcut2"})
            self.assertTrue(run2["ok"], run2)
            self.assertEqual(run2.get("action"), "stop")
            self.assertFalse(run2.get("active"))
            self.assertFalse(api.automations()["shortcuts"]["shortcut2"])
            # 不合法的主题色/语言/缺少选项都要被拒绝
            with self.assertRaises(ApiError):
                api.set_automations({"automations": [
                    {"kind": "key", "trigger": "shortcut1",
                     "steps": [{"mode": "theme", "op": "theme_set", "theme_color": "pink"}]}]})
            with self.assertRaises(ApiError):
                api.set_automations({"automations": [
                    {"kind": "key", "trigger": "shortcut1",
                     "steps": [{"mode": "lang", "op": "lang_set"}]}]})
        finally:
            node.stop()

    def test_automation_name_limits_cjk_and_english(self) -> None:
        """★ 2026-12-19 用户：「备注限制在中文5字以下英文10字以下」。"""
        from audiomixing import automation
        from audiomixing.webui import ApiError, AudioMixingApi

        self.assertEqual(automation.normalize_name("回家连耳机"), "回家连耳机")   # 5 个中文字
        self.assertEqual(automation.normalize_name("  Home BT  "), "Home BT")      # 7 个英文字符
        self.assertEqual(automation.normalize_name("ABCDEFGHIJ"), "ABCDEFGHIJ")     # 10 个英文字符
        with self.assertRaises(ValueError):
            automation.normalize_name("回家连耳机听", strict=True)
        with self.assertRaises(ValueError):
            automation.normalize_name("ABCDEFGHIJK", strict=True)
        with self.assertRaises(ValueError):
            automation.normalize_name("BT耳机测试", strict=True)   # 含中文按 5 字算
        self.assertEqual(automation.normalize_name("回家连耳机听", strict=False), "回家连耳机")
        self.assertEqual(automation.normalize_name("ABCDEFGHIJK", strict=False), "ABCDEFGHIJ")

        node = self._node()
        try:
            api = AudioMixingApi(node)
            ok = api.set_automations({"automations": [
                {"kind": "key", "trigger": "shortcut1", "name": "回家连耳机",
                 "steps": [{"mode": "theme", "op": "theme_set", "theme_color": "green"}]}]})
            self.assertEqual(ok["automations"][0]["name"], "回家连耳机")
            with self.assertRaises(ApiError) as ctx:
                api.set_automations({"automations": [
                    {"kind": "key", "trigger": "shortcut1", "name": "回家连耳机听",
                     "steps": [{"mode": "theme", "op": "theme_set", "theme_color": "green"}]}]})
            self.assertIn("备注", str(ctx.exception))
        finally:
            node.stop()

    def test_shortcut_visual_state_matches_real_active_state(self) -> None:
        """★ 2026-12-19 修：/api/status 的 shortcuts 必须跟随真实启停（按钮高亮只认它）。"""
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        try:
            api = AudioMixingApi(node)
            api.set_automations({"automations": [{
                "kind": "key", "trigger": "shortcut1", "name": "回家连耳机",
                "steps": [{"mode": "theme", "op": "theme_set", "theme_color": "purple"}]}]})
            self.assertIs(api.status()["shortcuts"]["shortcut1"], False)
            api.run_automations({"trigger": "shortcut1"})
            self.assertIs(api.status()["shortcuts"]["shortcut1"], True)
            api.run_automations({"trigger": "shortcut1"})
            self.assertIs(api.status()["shortcuts"]["shortcut1"], False)
        finally:
            node.stop()

    def test_normalize_theme_accepts_flow_settings(self) -> None:
        """★ 流动灯效的开关/速度/颜色随 /api/theme 收敛并钳制到安全范围。"""
        from audiomixing.webui import normalize_theme
        th = normalize_theme({"appearance": "dark", "base": "blue", "flow": False,
                              "flow_speed": 99, "flow_c1": "#112233", "flow_c2": "#445566"})
        self.assertFalse(th["flow"])
        self.assertEqual(th["flow_speed"], 20)
        self.assertEqual(th["flow_c1"], "#112233")
        self.assertEqual(th["flow_c2"], "#445566")
        self.assertTrue(normalize_theme({})["flow"], "流动灯效默认开启（可关闭）")
        self.assertEqual(normalize_theme({"flow_speed": 1})["flow_speed"], 2)

    def test_async_bluetooth_failure_rolls_back_shortcut_active_state(self) -> None:
        """★ 异步蓝牙启动失败时，乐观亮起的快捷键状态必须自动回滚（不能一直显示已激活）。"""
        node = self._node()
        try:
            node.config.automations = [{
                "id": "async-bt", "enabled": True, "kind": "key", "trigger": "shortcut1",
                "steps": [{"mode": "bt", "op": "bt_connect",
                           "device": "设备A", "device_name": "设备A"}]}]
            fake = [{"id": "bt-a", "name": "设备A", "link": "off", "ids": ["bt-a"]}]
            with mock.patch("audiomixing.bluetooth.list_devices_cached", return_value=fake), \
                 mock.patch("audiomixing.bluetooth.always_on",
                            return_value={"ok": False, "state": "always:error:boom"}):
                res = node.run_automations("shortcut1", wait=False)
                self.assertTrue(res.get("active"), "点击后先乐观标记为已启动")
                # 等后台 worker 完成并回滚（最多 2 秒，避免固定睡死）
                for _ in range(80):
                    if node.automation_shortcut_states()["shortcut1"] is False:
                        break
                    time.sleep(0.025)
                self.assertIs(node.automation_shortcut_states()["shortcut1"], False,
                              "异步蓝牙失败必须回滚快捷键状态")
                runs = node.automation_runs()
                self.assertTrue(any(str(r.get("rule_id")) == "async-bt" and r.get("ok") is False
                                    for r in runs), "失败结果要写进最近执行记录")
        finally:
            node.stop()

    def test_startup_automation_is_scheduled_by_node_start(self) -> None:
        node = AudioMixingNode(_config_stub(name="pc", node_id="pc-startup"),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.config.automations = [{"id": "s1", "enabled": True, "trigger": "startup",
                                    "action": "bt_connect", "target": "悦瘾"}]
        called = []
        node.run_automations = lambda trigger, **kw: called.append(trigger) or {"ok": True, "count": 1, "results": []}
        node.start(announce=False)
        try:
            deadline = time.time() + 3.0
            while time.time() < deadline and not called:
                time.sleep(0.1)
            self.assertIn("startup", called, "软件启动时应自动执行触发时机=启动 的自动化")
        finally:
            node.stop()


class Test20261219DiagnoseRedesignAndReport(unittest.TestCase):
    """★ 2026-12-19：诊断页美化 + 监控模式「我要报官」（打包诊断包到下载 + 剪贴板群号 + 弹窗提示）。"""

    def test_diagnose_page_renders_cards_and_keeps_raw_text(self) -> None:
        from audiomixing.webui import render_diagnose_html

        report = (
            "乐桥AUDIO MIXING 诊断报告\n"
            "生成时间 2026-12-19 02:46:46\n"
            "系统 Windows-11-10.0.26200-SP0\n"
            "版本 乐桥AUDIO MIXING v2.52.24 · exe\n"
            "\n"
            "===== 本机 =====\n"
            "名称 2024TSJ\n"
            "端口 网页=17800 音频=47831\n"
            "\n"
            "===== 最近日志 =====\n"
            "★ 发现更新的版本：v2.53.0\n"
            "普通日志一行\n"
        )
        html = render_diagnose_html({"text": report})
        for token in ('class="grid"', 'class="sec', 'class="sum-card', 'class="toc"',
                      "系统诊断", "生成时间", "名称", "2024TSJ", 'id="rawText"',
                      "下载诊断包", "复制报告", "恢复声音", "最近日志", "查看原始诊断文本"):
            self.assertIn(token, html, "诊断页缺少：%s" % token)
        # 告警行高亮 & 原始文本折叠保留
        self.assertIn('class="logline warn"', html)
        self.assertIn("===== 本机 =====", html)  # 原始文本仍保留在 rawText 折叠区
        # 不再把整份报告直接扔进唯一的 <pre> 墙（<pre> 只在折叠区里出现一次）
        self.assertEqual(html.count("<pre"), 1)
        # 内联脚本必须是可解析的 Node 语法（check_ui_syntax 也会查页面脚本）
        self.assertNotIn("TODO", html)

    def test_diagnose_page_structures_bluetooth_steps_and_checks(self) -> None:
        """蓝牙设备卡 / 快速上手步骤 / 网络自检清单分别结构化，不再是一行行堆原文。"""
        from audiomixing.webui import render_diagnose_html

        report = (
            "乐桥AUDIO MIXING 诊断报告\n"
            "生成时间 2026-12-19 20:00:00\n"
            "版本 乐桥AUDIO MIXING v2.52.34 · exe\n\n"
            "===== 蓝牙（手机的声音经蓝牙进电脑） =====\n"
            "正在接收手机声音｜瘾控｜state=always:open:Opened｜电脑已打开sink=True｜手机媒体链路=True｜通话通路=False\n"
            "      MMDevice 端点：Capture「瘾控 A2DP SNK」state=1（active）；Render「瘾控 HF」state=8（未激活）\n"
            "      蓝牙「打开」：是\n"
            "      听不到声音时：到「频道 → 音源」选中 A2DP SNK\n\n"
            "===== 快速上手自检 =====\n"
            "第 1 步 电脑能采到声音吗？ → 还没开始采声音\n"
            "第 2 步 声音发给手机了吗？ → 正常发送中\n\n"
            "===== 网络自检 =====\n"
            "[通过] 防火墙状态：Domain=True\n"
            "[?] 当前程序路径：脚本方式启动\n"
            "[失败] 入站规则：没找到规则\n\n"
            "===== 最近日志 =====\n"
            "★ 发现更新的版本：v2.53.0\n"
        )
        html = render_diagnose_html({"text": report})
        for token in ('class="bt-list"', 'class="bt-card tone-ok"', "瘾控", "tag tag-on",
                      'class="steps"', 'class="step tone-warn"', "电脑能采到声音吗？",
                      'class="checks"', 'class="check-row ok"', 'class="check-row warn"',
                      'class="check-row err"', 'class="logbox"', 'class="logline warn"',
                      'class="sum-card tone-warn"', 'href="/?pane=monitor"',
                      'href="/?pane=diagnose"'):
            self.assertIn(token, html, "诊断页结构化渲染缺少：%s" % token)
        self.assertIn("A2DP SNK", html)
        self.assertIn("还没开始采声音", html)
        self.assertIn("Domain=True", html)

    def test_diagnose_flags_not_passed_checks_and_errors_but_ignores_healthy_counts(self) -> None:
        """★ 2026-12-19：现场报告里「[不通过] 入站规则…未放行」却没被顶部判成异常 ——
        [不通过]/打开失败/日志 error 都必须计入异常、对应分区小按键标黄；错误=无不能误报。"""
        from audiomixing.webui import render_diagnose_html

        bad = (
            "乐桥AUDIO MIXING 诊断报告\n"
            "生成时间 2026-12-19 20:30:00\n\n"
            "===== 网络自检 =====\n"
            "[通过] 防火墙状态：Domain=True\n"
            "[不通过] 入站规则（当前程序）：当前程序未放行；历史规则 4 条\n\n"
            "===== 最近日志 =====\n"
            "20:33:03 engine started\n"
            "20:33:04 maintenance error: boom\n\n"
            "===== 播放端 =====\n"
            "已收到 0 块 / 0 帧　运行 0 秒　错误=无\n"
            "断音证据：设备放空 0 次　设备满(不是断音) 0 次　丢弃 0 帧\n"
        )
        html = render_diagnose_html({"text": bad})
        self.assertIn("发现 2 项需要注意", html)
        self.assertIn('class="sum-card tone-warn"', html)
        self.assertIn('class="toc-btn abn"', html)
        self.assertIn('class="check-row err"', html)
        self.assertIn('class="logline err"', html)
        self.assertIn("当前程序未放行", html)
        # ★ 2.59.7（用户问题4）：分区小按键保留在诊断折叠下（监控原地页内），单击即跳转；不再双击隐藏/变淡；分区去卡片外框
        self.assertIn('class="toc-btn', html)
        self.assertIn('data-target="sec-', html)
        self.assertIn('<details class="diag-fold" open><summary>诊断 ', html)
        self.assertIn("单击：跳转到本分区", html)
        self.assertIn("单击跳转", html)
        self.assertNotIn("双击隐藏", html)
        for js_token in ("scrollIntoView", "jump(btn)"):
            self.assertIn(js_token, html, "小按键交互脚本缺少：%s" % js_token)
        for gone in ("hide(btn)", "dblclick", "is-hidden", "toc-btn.off", "pendingBtn"):
            self.assertNotIn(gone, html, "诊断小按键不应再有隐藏/延迟逻辑：%s" % gone)
        self.assertNotIn("此分区有异常（不能隐藏）", html)
        self.assertNotIn('if(btn.classList.contains("abn"))', html)
        # 去卡片化：sec 背景透明、无边框/圆角/阴影；grid 改单列竖排
        self.assertIn("background:transparent;border:0;border-radius:0;box-shadow:none", html)
        self.assertIn(".grid{display:flex;flex-direction:column;gap:16px", html)
        self.assertIn('class="toc-fix"', html)
        self.assertIn("runFix('firewall'", html)
        self.assertIn("/api/firewall", html)
        self.assertIn("一键修复", html)

        healthy = (
            "乐桥AUDIO MIXING 诊断报告\n"
            "生成时间 2026-12-19 20:30:00\n\n"
            "===== 播放端 =====\n"
            "已收到 0 块 / 0 帧　运行 0 秒　错误=无\n"
            "断音证据：设备放空 0 次　设备满(不是断音) 0 次　丢弃 0 帧\n"
            "重试失败 0 次\n"
        )
        html2 = render_diagnose_html({"text": healthy})
        self.assertIn("未发现明显异常", html2)
        self.assertIn('class="sum-card tone-ok"', html2)
        self.assertNotIn('class="toc-btn abn"', html2, "错误=无 / 失败 0 次 不该把正常分区标黄")
        self.assertNotIn('class="callout err"', html2)
        self.assertNotIn('class="toc-fix"', html2, "正常分区不该出现「一键修复」")
        self.assertNotIn('onclick="runFix(', html2)

    def test_diagnose_playback_failure_offers_recover_fix_action(self) -> None:
        from audiomixing.webui import render_diagnose_html

        report = (
            "乐桥AUDIO MIXING 诊断报告\n"
            "生成时间 2026-12-19 20:30:00\n\n"
            "===== 播放端（本机往设备写） =====\n"
            "路由 channel → 设备 耳机 (1MORE HQ51)\n"
            "      打开失败：设备被别的程序独占\n"
        )
        html = render_diagnose_html({"text": report})
        self.assertIn('class="sum-card tone-warn"', html)
        self.assertIn('class="toc-btn abn"', html)
        self.assertIn("runFix('recover'", html)
        self.assertIn("重开所有播放端", html)
        self.assertIn("/api/audio/recover", html)

    def test_old_monitor_page_redirects_to_new_console_and_embed_still_served(self) -> None:
        """★ 2026-12-19：老的独立 /monitor 页不能再被激活；只有 iframe 内嵌 ?embed=1 保留。"""
        from audiomixing.webui import WebUI

        node = AudioMixingNode(_config_stub(name="pc", node_id="pc-monitor-redirect"),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        ui = None
        try:
            ui = WebUI(node, host="127.0.0.1", port=_free_tcp_pair())
            port = ui.start()
            base = "http://127.0.0.1:%d" % port

            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None

            opener = urllib.request.build_opener(NoRedirect)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(base + "/monitor", timeout=5)
            self.assertEqual(ctx.exception.code, 302, "直接访问老监控页必须跳转")
            self.assertEqual(ctx.exception.headers.get("Location"), "/?pane=monitor")
            with urllib.request.urlopen(base + "/monitor?embed=1", timeout=5) as resp:
                embed_body = resp.read().decode("utf-8")
            self.assertIn('id="localOnly"', embed_body,
                          "新控制台 iframe 内嵌的监控内容仍要正常返回")
            # ★ 2.53：/diagnose 内部要串行跑 3 次 PowerShell（网络位置/防火墙/入站规则），
            #   系统繁忙时实测 ~5.8s，原来的 5s 超时会把正常响应误判成超时；
            #   这里只验证页面内容，给足 20s（与 netcheck 单条 25s 超时同量级）。
            with urllib.request.urlopen(base + "/diagnose", timeout=20) as resp:
                diag = resp.read().decode("utf-8")
            self.assertIn("系统诊断", diag)
        finally:
            if ui is not None:
                ui.stop()
            node.stop()

    def test_report_package_saves_zip_to_downloads_and_copies_qq(self) -> None:
        import zipfile
        from audiomixing import webui as webui_mod
        from audiomixing.webui import AudioMixingApi, REPORT_MESSAGE, REPORT_QQ

        self.assertEqual(REPORT_QQ, "1012968310")
        self.assertEqual(REPORT_MESSAGE, "QQ群号：1012968310，你的下载里有诊断包发群主。")
        node = AudioMixingNode(_config_stub(name="pc", node_id="pc-report"),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        tmp = _mkdtemp(prefix="am-downloads-")
        try:
            api = AudioMixingApi(node)
            with mock.patch.dict(os.environ, {"AUDIOMIXING_DOWNLOADS_DIR": str(tmp)}), \
                 mock.patch.object(webui_mod, "_set_clipboard_text", return_value=True) as clip:
                res = api.report_package()
            self.assertTrue(res["ok"], res)
            self.assertIn("诊断包", res["filename"])
            self.assertTrue(res["filename"].endswith(".zip"))
            saved = tmp / res["filename"]
            self.assertTrue(saved.is_file(), "诊断包应已写入「下载」文件夹")
            self.assertGreater(saved.stat().st_size, 200)
            with zipfile.ZipFile(saved) as zf:
                names = zf.namelist()
                self.assertIn("诊断报告.txt", names)
                self.assertIn("status.json", names)
            self.assertTrue(res["copied"])
            self.assertEqual(res["clip_text"], "1012968310")
            clip.assert_called_once_with("1012968310")
            self.assertEqual(res["message"], "QQ群号：1012968310，你的下载里有诊断包发群主。")
            # 打开文件位置：只打开服务端记住的诊断包（不接收前端传路径）
            with mock.patch("subprocess.Popen") as popen, \
                 mock.patch.object(webui_mod.sys, "platform", "win32"):
                op = api.open_last_report()
            self.assertTrue(op["ok"], op)
            self.assertEqual(op["path"], res["path"])
            args = popen.call_args[0][0]
            self.assertEqual(args[0], "explorer.exe")
            self.assertTrue(args[1].startswith("/select,"))
            self.assertIn(res["filename"], args[1])
            # 还没生成过诊断包的新实例没有可打开路径
            self.assertFalse(AudioMixingApi(node).open_last_report()["ok"])
        finally:
            node.stop()

    def test_report_package_reuses_recent_bundle_then_regenerates(self) -> None:
        """★ 2.54.37：短时间内重复点「我要报官」复用上次诊断包，超时或文件被删才重新打包。"""
        import pathlib
        from audiomixing import webui as webui_mod
        from audiomixing.webui import AudioMixingApi

        node = AudioMixingNode(_config_stub(name="pc", node_id="pc-report-reuse"),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        tmp = _mkdtemp(prefix="am-downloads-reuse-")
        try:
            api = AudioMixingApi(node)
            with mock.patch.dict(os.environ, {"AUDIOMIXING_DOWNLOADS_DIR": str(tmp)}), \
                    mock.patch.object(webui_mod, "_set_clipboard_text", return_value=True) as clip, \
                    mock.patch.object(api, "diagnose_bundle", wraps=api.diagnose_bundle) as bundle:
                first = api.report_package()
                second = api.report_package()
                self.assertTrue(first["ok"], first)
                self.assertFalse(first.get("reused"))
                self.assertTrue(second["ok"], second)
                self.assertTrue(second.get("reused"), "时间窗口内应复用上次诊断包")
                self.assertEqual(second["filename"], first["filename"])
                self.assertEqual(second["path"], first["path"])
                self.assertEqual(bundle.call_count, 1, "复用不应重新打包诊断包")
                self.assertEqual(len(list(tmp.glob("*.zip"))), 1, "下载目录里不应多出第二份")
                self.assertEqual(clip.call_count, 2, "每次点击仍确保 QQ 群号在剪贴板")
                # 超过时间窗口：重新打包并生成带序号的新文件
                api._last_report_at = 0.0
                third = api.report_package()
                self.assertTrue(third["ok"], third)
                self.assertFalse(third.get("reused"))
                self.assertNotEqual(third["filename"], first["filename"])
                self.assertEqual(bundle.call_count, 2)
                self.assertEqual(len(list(tmp.glob("*.zip"))), 2)
                # 窗口内但上次文件被用户删掉：也要重新打包
                pathlib.Path(third["path"]).unlink()
                fourth = api.report_package()
                self.assertTrue(fourth["ok"], fourth)
                self.assertFalse(fourth.get("reused"))
                self.assertEqual(bundle.call_count, 3)
        finally:
            node.stop()


class Test20261219LanAutoUpdate(unittest.TestCase):
    """★ 2026-12-19 用户方案：高版本电脑自动传安装包；低版本收到后在版本号处提示，用户手动确认安装。"""

    def _node(self, name: str = "low", node_id: str = "low-node"):
        node = AudioMixingNode(_config_stub(name=name, node_id=node_id),
                               audio_port=free_udp_port(), broadcast_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.start(announce=False)
        return node

    @staticmethod
    def _peer_server(payload: bytes, *, version: str = "2.52.30",
                     sha_override: str = "", source_name: str = "高版本电脑",
                     protocol: int = 2, kind: str = "installer"):
        import http.server

        from audiomixing import updater

        manifest = {
            "ok": True, "package_ready": True, "platform": "windows", "version": version,
            "protocol": protocol, "kind": kind,
            "filename": updater.installer_filename(version), "size": len(payload),
            "sha256": sha_override or hashlib.sha256(payload).hexdigest(),
            "source_name": source_name, "build_time": "2026-12-19 05:00",
        }

        hits = {"manifest": 0, "package": 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D401 - 静默测试日志
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/api/update/manifest":
                    hits["manifest"] += 1
                    body = json.dumps(manifest).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/api/update/package":
                    hits["package"] += 1
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.hits = hits
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    def test_version_helpers(self) -> None:
        from audiomixing import updater

        self.assertTrue(updater.is_newer("2.52.30", "2.52.29"))
        self.assertTrue(updater.is_newer("v2.52.29", "2.52.28"))
        self.assertFalse(updater.is_newer("2.52.28", "2.52.29"))
        self.assertFalse(updater.is_newer("2.52.29", "2.52.29"))
        self.assertFalse(updater.is_newer("2.52", "2.52.0"), "尾部 0 视为相同版本")
        self.assertFalse(updater.is_newer("", "2.52.29"))
        self.assertTrue(updater.is_windows_platform("Windows-11"))
        self.assertFalse(updater.is_windows_platform("Android-14"))
        self.assertEqual(updater.parse_version("乐桥 v2.52.29.exe"), (2, 52, 29))
        self.assertEqual(updater.package_filename("2.52.30"), "AudioMixing-v2.52.30-安装版.exe")
        self.assertEqual(updater.installer_filename("2.52.30"), "AudioMixing-v2.52.30-安装版.exe")
        self.assertTrue(updater.is_installer_filename("AudioMixing-v2.52.30-安装版.exe"))
        self.assertFalse(updater.is_installer_filename("AudioMixing-v2.52.30.exe"))
        from audiomixing.webui import AudioMixingApi
        exe = pathlib.Path(r"E:\AudioMixing\AudioMixing.exe")
        with mock.patch.object(AudioMixingApi, "_is_frozen", return_value=True), \
                mock.patch.object(AudioMixingApi, "_frozen_exe_path", return_value=exe):
            self.assertEqual(AudioMixingApi._version_manager_root(),
                             pathlib.Path(r"E:\AudioMixing\版本管理"))
        with mock.patch.object(AudioMixingApi, "_is_frozen", return_value=False):
            self.assertIsNone(AudioMixingApi._version_manager_root(),
                              "源码运行不能把版本管理写到源码目录")

    def test_low_version_downloads_newer_installer_replacing_old_in_version_dir(self) -> None:
        from audiomixing import updater

        payload = b"MZ" + (b"fake-new-installer-" * 400)
        srv, port = self._peer_server(payload, version="2.52.30", source_name="高版本电脑")
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-high", "name": "高版本电脑",
                                  "platform": "Windows-11", "version": "2.52.30",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            root = _mkdtemp(prefix="am-update-")
            old_installer = root / "AudioMixing-v2.52.29-安装版.exe"
            old_installer.write_bytes(b"old-installer-A")
            mgr = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            st = mgr.check_once()
            self.assertEqual(st["state"], "ready", st)
            self.assertTrue(st["available"])
            self.assertEqual(st["version"], "2.52.30")
            self.assertEqual(st["filename"], "AudioMixing-v2.52.30-安装版.exe")
            self.assertEqual(st["source_name"], "高版本电脑")
            self.assertEqual(st["sha256"], hashlib.sha256(payload).hexdigest())
            saved = root / "AudioMixing-v2.52.30-安装版.exe"
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.read_bytes(), payload)
            self.assertFalse(old_installer.exists(), "下载校验成功后应替换掉旧版本安装包")
            self.assertEqual(sorted(p.name for p in root.glob("*.exe")),
                             ["AudioMixing-v2.52.30-安装版.exe"])
            self.assertTrue((root / "pending.json").is_file())
            # 重新实例化（模拟重启）能恢复「已收到安装包、等待用户手动运行」状态
            again = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            self.assertTrue(again.status()["available"])
            self.assertEqual(again.status()["version"], "2.52.30")
            # 已经升到同版本后，pending 自动作废；但当前版本安装包必须保留在版本管理里
            newer = updater.UpdateManager(node, local_version="2.52.30", updates_root=root)
            self.assertFalse(newer.status()["available"])
            self.assertFalse((root / "pending.json").exists())
            self.assertTrue(saved.is_file(), "升级后不能把当前版本安装包删掉")
            self.assertEqual(updater.UpdateManager(
                node, local_version="2.52.30", updates_root=root).serving_package_path(), saved)
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_ignores_android_peers_and_older_or_same_version_windows(self) -> None:
        from audiomixing import updater

        payload = b"MZ" + (b"x" * 4096)
        srv, port = self._peer_server(payload, version="2.52.30")
        node = self._node()
        try:
            # 安卓手机版本号（2.50）即使比 PC 低/数值不同也不能拿来比较
            node.registry.update({"wl": 1, "id": "phone-high", "name": "手机",
                                  "platform": "Android-14", "version": "9.0",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            node.registry.update({"wl": 1, "id": "pc-old", "name": "旧电脑",
                                  "platform": "Windows-10", "version": "2.52.28",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            root = _mkdtemp(prefix="am-update-none-")
            mgr = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            st = mgr.check_once()
            self.assertEqual(st["state"], "idle", st)
            self.assertFalse(st["available"])
            self.assertEqual(list(root.glob("AudioMixing-v*-安装版.exe")) if root.exists() else [], [])
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_new_client_skips_legacy_server_manifest_without_installer_protocol(self) -> None:
        """高版本还是旧协议（没有 protocol=2 / kind=installer）时，新客户端不能把旧单 exe 当安装包。"""
        from audiomixing import updater

        payload = b"MZ" + (b"legacy-single-exe-" * 300)
        srv, port = self._peer_server(payload, version="2.52.30", protocol=0, kind="")
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-legacy", "name": "旧协议电脑",
                                  "platform": "Windows-11", "version": "2.52.30",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            root = _mkdtemp(prefix="am-update-legacy-")
            mgr = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            st = mgr.check_once()
            self.assertFalse(st["available"], st)
            self.assertEqual(srv.hits["package"], 0, "旧协议服务端不应被下载")
            self.assertFalse((root / "pending.json").exists())
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_bad_sha256_is_rejected_and_old_installer_is_kept(self) -> None:
        from audiomixing import updater

        payload = b"MZ" + (b"broken-" * 500)
        srv, port = self._peer_server(payload, version="2.52.30", sha_override="0" * 64)
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-bad", "name": "可疑电脑",
                                  "platform": "Windows-11", "version": "2.52.30",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            root = _mkdtemp(prefix="am-update-bad-")
            old_installer = root / "AudioMixing-v2.52.29-安装版.exe"
            old_installer.write_bytes(b"keep-old-A")
            mgr = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            st = mgr.check_once()
            self.assertFalse(st["available"], st)
            self.assertEqual(st["state"], "error", st)
            self.assertIn("SHA256", st["error"])
            self.assertFalse((root / "AudioMixing-v2.52.30-安装版.exe").exists())
            self.assertTrue(old_installer.is_file(), "校验失败时旧版本安装包不能被删")
            self.assertFalse((root / "pending.json").exists())
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_manifest_and_verify_pending_for_manual_installer_run(self) -> None:
        from audiomixing import updater

        payload = b"MZ" + (b"install-pkg-" * 300)
        srv, port = self._peer_server(payload, version="2.52.30")
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-high", "name": "高版本电脑",
                                  "platform": "Windows-11", "version": "2.52.30",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            root = _mkdtemp(prefix="am-update-install-")
            mgr = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            # 没有收到包之前不能打开安装包
            self.assertFalse(mgr.verify_pending()["ok"])
            st = mgr.check_once()
            self.assertTrue(st["available"], st)
            checked = mgr.verify_pending()
            self.assertTrue(checked["ok"], checked)
            self.assertEqual(checked["version"], "2.52.30")
            self.assertEqual(checked["filename"], "AudioMixing-v2.52.30-安装版.exe")
            self.assertEqual(checked["path"], str(root / "AudioMixing-v2.52.30-安装版.exe"))
            # 新流程只校验/定位，不自动替换、不清 pending、不退出进程
            self.assertTrue((root / "pending.json").is_file())
            self.assertTrue(mgr.pending())
            # 篡改下载包（同大小改一字节）后必须被 SHA256 拒绝
            pkg = root / "AudioMixing-v2.52.30-安装版.exe"
            tampered = bytearray(pkg.read_bytes())
            tampered[0] ^= 0xFF
            pkg.write_bytes(bytes(tampered))
            bad = mgr.verify_pending()
            self.assertFalse(bad["ok"], bad)
            self.assertIn("SHA256", bad["error"])
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_update_manager_skips_redownload_when_same_package_is_pending(self) -> None:
        """已经下载并校验过的同一版本，下一轮检查只确认清单、不再重复下。"""
        from audiomixing import updater

        payload = b"MZ" + (b"same-pkg-" * 300)
        srv, port = self._peer_server(payload, version="2.52.30")
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "peer-high", "name": "高版本电脑",
                                  "platform": "Windows-11", "version": "2.52.30",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            root = _mkdtemp(prefix="am-update-dedupe-")
            mgr = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            first = mgr.check_once()
            self.assertTrue(first["available"], first)
            self.assertEqual(srv.hits["package"], 1)
            second = mgr.check_once()
            self.assertTrue(second["available"], second)
            self.assertEqual(srv.hits["package"], 1, "同一 pending 包不应重复下载")
            self.assertGreaterEqual(srv.hits["manifest"], 2, "每轮仍会确认清单")
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_update_manager_ignores_non_lan_peer_and_lower_manifest_version(self) -> None:
        """安全边界：非局域网地址不拉；对端信标吹得再高，清单版本不高于本机也不收。"""
        from audiomixing import updater

        payload = b"MZ" + (b"lower-manifest-" * 200)
        srv, port = self._peer_server(payload, version="2.52.20")
        node = self._node()
        try:
            # 1) 非局域网地址：即便信标声称 9.9.9 也不进入候选
            node.registry.update({"wl": 1, "id": "peer-wan", "name": "公网",
                                  "platform": "Windows-11", "version": "9.9.9",
                                  "audio_port": 47831, "web_port": port}, "8.8.8.8")
            root = _mkdtemp(prefix="am-update-wan-")
            mgr = updater.UpdateManager(node, local_version="2.52.29", updates_root=root)
            st = mgr.check_once()
            self.assertEqual(st["state"], "idle", st)
            self.assertEqual(srv.hits["manifest"], 0, "非局域网地址不应该被请求")
            # 2) 局域网对端信标版本高（2.52.30），但清单实际版本 2.52.20（比本机低）
            node.registry.update({"wl": 1, "id": "peer-high-claim", "name": "吹牛电脑",
                                  "platform": "Windows-11", "version": "2.52.30",
                                  "audio_port": 47831, "web_port": port}, "127.0.0.1")
            st2 = mgr.check_once()
            self.assertEqual(st2["state"], "idle", st2)
            self.assertFalse(st2["available"])
            self.assertEqual(srv.hits["manifest"], 1, "清单只查不下载")
            self.assertEqual(srv.hits["package"], 0)
            self.assertFalse((root / "pending.json").exists())
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_webui_update_endpoints_serve_manifest_package_and_status(self) -> None:
        from audiomixing import __version__, updater
        from audiomixing.webui import WebUI

        payload = b"MZ" + (b"served-installer-" * 400)
        node = self._node()
        ui = None
        try:
            root = _mkdtemp(prefix="am-update-ui-")
            pkg = root / updater.installer_filename(__version__)
            pkg.write_bytes(payload)
            ui = WebUI(node, host="127.0.0.1", port=_free_tcp_pair())
            ui.api.update_manager.set_package_path(pkg)
            port = ui.start()
            base = "http://127.0.0.1:%d" % port
            # 旧客户端不带新协议头：不能给 package_ready，避免误把完整安装包当单 exe 替换
            with urllib.request.urlopen(base + "/api/update/manifest", timeout=5) as resp:
                legacy = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(legacy["package_ready"], legacy)
            self.assertIn("phone", legacy, "旧客户端仍要能读取手机更新清单")
            req_man = urllib.request.Request(
                base + "/api/update/manifest",
                headers={updater.UPDATE_PROTOCOL_HEADER: str(updater.UPDATE_PROTOCOL_VERSION)})
            with urllib.request.urlopen(req_man, timeout=5) as resp:
                man = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(man["ok"], man)
            self.assertTrue(man["package_ready"])
            self.assertEqual(man["platform"], "windows")
            self.assertEqual(man["kind"], "installer")
            self.assertEqual(man["protocol"], updater.UPDATE_PROTOCOL_VERSION)
            self.assertEqual(man["size"], len(payload))
            self.assertEqual(man["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertEqual(man["filename"], updater.installer_filename(__version__))
            # 旧客户端不带协议头直接拉安装包也要被拒绝
            with self.assertRaises(urllib.error.HTTPError) as pkg_ctx:
                urllib.request.urlopen(base + "/api/update/package", timeout=5)
            self.assertEqual(pkg_ctx.exception.code, 426)
            req_pkg = urllib.request.Request(
                base + "/api/update/package",
                headers={updater.UPDATE_PROTOCOL_HEADER: str(updater.UPDATE_PROTOCOL_VERSION)})
            with urllib.request.urlopen(req_pkg, timeout=5) as resp:
                got = resp.read()
            self.assertEqual(got, payload, "高版本电脑 /api/update/package 应返回完整安装包")
            with urllib.request.urlopen(base + "/api/update/status", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            self.assertIn("state", st)
            self.assertIn("available", st)
            with urllib.request.urlopen(base + "/api/status", timeout=5) as resp:
                full = json.loads(resp.read().decode("utf-8"))
            self.assertIn("update", full["build"], "版本信息里要带自动更新状态给前端展示")
            # 本机点「打开更新安装包」但还没收到包 → 明确报错，不会崩
            req = urllib.request.Request(base + "/api/update/install", data=b"{}",
                                         headers={"Content-Type": "application/json",
                                                  "Origin": base}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
            # 收到包后点击只打开资源管理器并选中安装包，不替换 exe、不退出进程
            mgr = ui.api.update_manager
            mgr.dir = root
            new_ver = "9.9.9"
            new_name = updater.installer_filename(new_ver)
            new_path = root / new_name
            new_path.write_bytes(payload)
            mgr._pending = {
                "version": new_ver, "filename": new_name, "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "source_name": "高版本电脑", "source_version": new_ver,
                "source_host": "192.168.1.50", "received_at": time.time(),
            }
            with mock.patch("subprocess.Popen") as popen:
                r = ui.api.install_update({})
            self.assertTrue(r["ok"], r)
            self.assertTrue(r.get("opened"))
            self.assertEqual(r["version"], new_ver)
            self.assertEqual(r["filename"], new_name)
            self.assertEqual(r["path"], str(new_path))
            self.assertIn(new_name, r["message"])
            popen.assert_called_once()
            argv = [str(x) for x in popen.call_args[0][0]]
            self.assertEqual(argv[0], "explorer.exe")
            self.assertTrue(any(a.lower().startswith("/select,") and new_name in a for a in argv), argv)
        finally:
            if ui is not None:
                ui.stop()
            node.stop()

    # ────────────── ★ 2026-12-19（第二轮）：手机↔手机 / 手机↔电脑 自动更新 ──────────────

    @staticmethod
    def _phone_server(apk: bytes, *, kind: str = "android", version: str = "2.51",
                      sha_override: str = "", source_name: str = "高版本手机",
                      pc_version: str = "2.52.33"):
        """假的高版本手机 / 电脑：manifest + /api/update/apk 两个只读接口。"""
        import http.server

        from audiomixing import updater

        digest = sha_override or hashlib.sha256(apk).hexdigest()
        phone = {
            "ok": True, "package_ready": True, "platform": "android",
            "version": version, "filename": updater.apk_filename(version),
            "size": len(apk), "sha256": digest, "source_name": source_name,
            "source_version": version, "url": "/api/update/apk", "cached": False,
        }
        manifest = dict(phone) if kind == "android" else {
            "ok": True, "package_ready": True, "platform": "windows",
            "version": pc_version, "filename": updater.package_filename(pc_version),
            "size": 4096, "sha256": "a" * 64, "source_name": "高版本电脑",
            "phone": phone,
        }
        hits = {"manifest": 0, "apk": 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D401 - 静默测试日志
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/api/update/manifest":
                    hits["manifest"] += 1
                    body = json.dumps(manifest).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/api/update/apk":
                    hits["apk"] += 1
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.android.package-archive")
                    self.send_header("Content-Length", str(len(apk)))
                    self.end_headers()
                    self.wfile.write(apk)
                else:
                    self.send_response(404)
                    self.end_headers()

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.hits = hits
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    def test_beacon_and_peer_carry_phone_update_fields(self) -> None:
        from audiomixing import updater
        from audiomixing.net import discovery as disc

        raw = disc.build_beacon(
            node_id="pc-1", name="高版本电脑", audio_port=47831, web_port=17800,
            sources=[], sinks=[], version="2.52.33",
            phone_version="2.51", update_port=17800)
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data["phone_version"], "2.51")
        self.assertEqual(data["update_port"], 17800)

        reg = disc.DiscoveryRegistry("self")
        reg.update({"wl": 1, "id": "pc-1", "name": "高版本电脑", "platform": "Windows-11",
                    "version": "2.52.33", "audio_port": 47831, "web_port": 17800,
                    "phone_version": "2.51"}, "192.168.1.20")
        pc = reg.get("pc-1")
        self.assertEqual(pc.phone_version, "2.51")
        self.assertEqual(pc.web_port, 17800)

        reg.update({"wl": 1, "id": "phone-1", "name": "手机", "platform": "Android-14",
                    "version": "2.51", "audio_port": 47831, "web_port": 0,
                    "update_port": 45678}, "192.168.1.21")
        phone = reg.get("phone-1")
        self.assertEqual(phone.update_port, 45678)
        self.assertTrue(updater.is_android_platform(phone.platform))

    def test_pc_pulls_newer_phone_apk_from_android_peer_and_caches_it(self) -> None:
        from audiomixing import updater

        apk = b"PK\x03\x04" + (b"new-apk-android-" * 200)
        srv, port = self._phone_server(apk, kind="android", version="2.51", source_name="新手机")
        node = self._node()
        try:
            node.beacon = mock.Mock(phone_version="2.50")
            node.registry.update({"wl": 1, "id": "phone-new", "name": "新手机",
                                  "platform": "Android-14", "version": "2.51",
                                  "audio_port": 47831, "web_port": 0,
                                  "update_port": port}, "127.0.0.1")
            root = _mkdtemp(prefix="am-apk-cache-")
            mgr = updater.UpdateManager(node, local_version="2.52.33",
                                        local_phone_version="2.50", updates_root=root,
                                        phone_apk_provider=lambda: None)
            st = mgr.check_once()
            phone = st["phone"]
            self.assertTrue(phone["ok"], phone)
            self.assertEqual(phone["version"], "2.51")
            self.assertTrue(phone["cached"])
            self.assertEqual(st["phone_version"], "2.51")
            self.assertEqual(phone["source_name"], "新手机")
            self.assertEqual(phone["size"], len(apk))
            self.assertEqual(phone["sha256"], hashlib.sha256(apk).hexdigest())
            saved = root / "android" / "AudioMixing-手机版-v2.51.apk"
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.read_bytes(), apk)
            self.assertTrue((root / "android.json").is_file())
            self.assertEqual(srv.hits["apk"], 1)
            self.assertEqual(node.beacon.phone_version, "2.51",
                             "缓存到新 APK 后信标要同步，其它手机才能发现")
            # 模拟重启：缓存校验通过并恢复为「可提供给别的手机」
            again = updater.UpdateManager(node, local_version="2.52.33",
                                          local_phone_version="2.50", updates_root=root,
                                          phone_apk_provider=lambda: None)
            self.assertEqual(again.phone_apk_info()["version"], "2.51")
            self.assertTrue(again.phone_apk_info()["cached"])
            self.assertEqual(again.serving_apk_path(), saved)
            # 本机内嵌 APK 已经升到同版本：旧的缓存自动作废，不再向外提供
            newer = updater.UpdateManager(node, local_version="2.52.33",
                                          local_phone_version="2.51", updates_root=root,
                                          phone_apk_provider=lambda: None)
            self.assertFalse(newer.phone_apk_info()["ok"])
            self.assertFalse((root / "android.json").exists())
            self.assertFalse(saved.exists())
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_pc_pulls_cached_phone_apk_from_newer_pc_peer(self) -> None:
        from audiomixing import updater

        apk = b"PK\x03\x04" + (b"pc-served-apk-" * 300)
        srv, port = self._phone_server(apk, kind="pc", version="2.51")
        node = self._node()
        try:
            node.registry.update({"wl": 1, "id": "pc-high", "name": "高版本电脑",
                                  "platform": "Windows-11", "version": "2.52.33",
                                  "audio_port": 47831, "web_port": port,
                                  "phone_version": "2.51"}, "127.0.0.1")
            root = _mkdtemp(prefix="am-apk-pc-")
            mgr = updater.UpdateManager(node, local_version="2.52.33",
                                        local_phone_version="2.50", updates_root=root,
                                        phone_apk_provider=lambda: None)
            st = mgr.check_once()
            self.assertTrue(st["phone"]["ok"], st)
            self.assertEqual(st["phone"]["version"], "2.51")
            self.assertEqual(
                (root / "android" / "AudioMixing-手机版-v2.51.apk").read_bytes(), apk)
        finally:
            node.stop()
            srv.shutdown()
            srv.server_close()

    def test_phone_apk_pull_rejects_bad_sha_and_older_manifest(self) -> None:
        from audiomixing import updater

        apk = b"PK\x03\x04" + (b"bad-apk-" * 200)
        node = self._node()
        srv_bad, port_bad = self._phone_server(apk, kind="android", version="2.51",
                                               sha_override="0" * 64)
        srv_old, port_old = self._phone_server(apk, kind="android", version="2.49")
        try:
            node.registry.update({"wl": 1, "id": "phone-bad", "name": "坏包手机",
                                  "platform": "Android-14", "version": "2.51",
                                  "audio_port": 47831, "update_port": port_bad}, "127.0.0.1")
            root = _mkdtemp(prefix="am-apk-bad-")
            mgr = updater.UpdateManager(node, local_version="2.52.33",
                                        local_phone_version="2.50", updates_root=root,
                                        phone_apk_provider=lambda: None)
            st = mgr.check_once()
            self.assertFalse(st["phone"]["ok"], st)
            self.assertEqual(st["phone_version"], "2.50")
            self.assertFalse((root / "android.json").exists())
            self.assertFalse((root / "android" / "AudioMixing-手机版-v2.51.apk").exists())
            # 信标虚报 2.52，但清单实际版本 2.49（不高于本机已能提供的 2.50）→ 不下载
            node.registry.update({"wl": 1, "id": "phone-claim", "name": "虚报手机",
                                  "platform": "Android-14", "version": "2.52",
                                  "audio_port": 47831, "update_port": port_old}, "127.0.0.1")
            mgr.check_once()
            self.assertEqual(srv_old.hits["apk"], 0,
                             "清单版本不高于本机版本时不应下载 APK")
        finally:
            node.stop()
            srv_bad.shutdown()
            srv_bad.server_close()
            srv_old.shutdown()
            srv_old.server_close()

    def test_webui_serves_phone_apk_manifest_and_download(self) -> None:
        from audiomixing import __phone_version__
        from audiomixing.webui import WebUI

        apk = b"PK\x03\x04" + (b"embedded-apk-" * 300)
        node = self._node()
        ui = None
        try:
            root = _mkdtemp(prefix="am-apk-ui-")
            apk_file = root / ("AudioMixing-手机版-v%s.apk" % __phone_version__)
            apk_file.write_bytes(apk)
            ui = WebUI(node, host="127.0.0.1", port=_free_tcp_pair())
            mgr = ui.api.update_manager
            mgr.set_package_path(None)
            mgr.set_phone_apk_path(apk_file)
            port = ui.start()
            base = "http://127.0.0.1:%d" % port
            with urllib.request.urlopen(base + "/api/update/manifest", timeout=5) as resp:
                man = json.loads(resp.read().decode("utf-8"))
            phone = man["phone"]
            self.assertTrue(phone["ok"], phone)
            self.assertTrue(phone["package_ready"])
            self.assertEqual(phone["platform"], "android")
            self.assertEqual(phone["version"], __phone_version__)
            self.assertEqual(phone["filename"], "AudioMixing-手机版-v%s.apk" % __phone_version__)
            self.assertEqual(phone["size"], len(apk))
            self.assertEqual(phone["sha256"], hashlib.sha256(apk).hexdigest())
            self.assertEqual(phone["url"], "/api/update/apk")
            with urllib.request.urlopen(base + "/api/update/apk", timeout=5) as resp:
                got = resp.read()
                ctype = resp.headers.get("Content-Type", "")
            self.assertEqual(got, apk, "电脑 /api/update/apk 要返回完整 APK 供手机自动更新")
            self.assertIn("android.package-archive", ctype)
            # 没有 APK 可提供时返回 404（不能 500）
            mgr.set_phone_apk_path(None)
            with mock.patch("audiomixing.webui.apk_path", return_value=None), \
                    mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AUDIOMIXING_UPDATE_APK", None)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(base + "/api/update/apk", timeout=5)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            if ui is not None:
                ui.stop()
            node.stop()


class Test20261220PrivateZone(unittest.TestCase):
    """★ 2026-12-20：私域服务端模式 —— 开关=服务端、邀请/手动同意、申请、双向白名单、三色分区。"""

    def _node_without_routes(self):
        from audiomixing.config import Config

        cfg = Config()
        cfg.node_id = "zone-pc"
        cfg.name = "私域电脑"
        cfg.zone_state = 0
        cfg.zone_server = False
        cfg.zone_master = ""
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.apply_routes = lambda: None
        node.save_config = lambda *a, **k: None
        return node

    @staticmethod
    def _peer_row(node_id, name, host="192.168.1.9", **extra):
        row = {
            "node_id": node_id, "name": name, "host": host, "platform": "Android-14",
            "online": True, "zone_on": False, "zone_mode": "", "zone_state": 0, "zone_mic": False,
            "zone_server": False, "zone_master": "", "device_id": node_id + "-dev",
            "instance_id": "", "alias_ids": [], "audio_port": 47831,
        }
        row.update(extra)
        return row

    def test_beacon_and_peer_carry_zone_state(self) -> None:
        from audiomixing.net import discovery as disc

        raw = disc.build_beacon(node_id="pc-z", name="电脑", audio_port=47831,
                                web_port=17800, sources=[], sinks=[],
                                version="2.54.0", zone_on=True, zone_mode="private",
                                zone_state=2, zone_mic=True,
                                zone_server=True, zone_master="")
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data["zone_on"], 1)
        self.assertEqual(data["zone_mode"], "private")
        self.assertEqual(data["zone_state"], 2)
        self.assertTrue(data["zone_mic"])
        self.assertEqual(data["zone_server"], 1)
        self.assertEqual(data["zone_master"], "")
        reg = disc.DiscoveryRegistry("self")
        reg.update({"wl": 1, "id": "phone-z", "name": "手机", "platform": "Android-14",
                    "version": "2.62", "audio_port": 47831, "web_port": 0,
                    "broadcast_port": 47832, "zone_on": 1, "zone_mode": "private",
                    "zone_state": 1, "zone_mic": True,
                    "zone_server": 0, "zone_master": "pc-server"}, "192.168.1.30")
        p = reg.get("phone-z")
        self.assertTrue(p.zone_on)
        self.assertEqual(p.zone_mode, "private")
        self.assertEqual(p.zone_state, 1)
        self.assertTrue(p.zone_mic)
        self.assertFalse(p.zone_server)
        self.assertEqual(p.zone_master, "pc-server")
        snap = reg.snapshot()[0]
        self.assertTrue(snap["zone_on"])
        self.assertEqual(snap["zone_mode"], "private")
        self.assertEqual(snap["zone_state"], 1)
        self.assertTrue(snap["zone_mic"])
        self.assertEqual(snap["zone_master"], "pc-server")
        # 老版本信标没有 zone_on / zone_mode → 视为没有打开域（隐身、不参与、不标记）
        reg.update({"wl": 1, "id": "old-phone", "name": "旧手机", "platform": "Android-16",
                    "version": "2.61", "audio_port": 47831, "web_port": 0,
                    "broadcast_port": 47832, "zone_state": 1, "zone_server": 0,
                    "zone_master": "old-srv"}, "192.168.1.31")
        old = reg.get("old-phone")
        self.assertFalse(old.zone_on)
        self.assertEqual(old.zone_mode, "")

    def test_zone_mode_uses_full_duplex_zone_routes_and_media_source(self) -> None:
        node = self._node_without_routes()
        node.config.listen = False
        node.config.broadcast = False
        self.assertEqual(node.channel_routes(), [])
        node.zone_set_server(True)
        self.assertEqual(node.channel_routes()[0]["kind"], "zone_listen")
        routes = node.channel_routes()
        kinds = {r["kind"] for r in routes}
        self.assertEqual(kinds, {"zone_listen", "zone_broadcast"},
                         "域必须同时收听和发声（全双工），且不依赖电台开关")
        # 私域：声音只走私域专用端口（随机高位端口），不再走 47832 广播口
        self.assertGreaterEqual(node.config.zone_port, 49152)
        self.assertEqual(node._send_target_port({"kind": "zone_broadcast"},
                                                mock.Mock(broadcast_port=47832, audio_port=47831)),
                         node.config.zone_port)
        # 公域：走所有打开域设备的广播口 47832
        node.zone_set_on(False)
        node.zone_set_on(True)
        self.assertEqual(node.zone_status()["mode"], "public")
        self.assertEqual(node._send_target_port({"kind": "zone_broadcast"},
                                                mock.Mock(broadcast_port=47832, audio_port=47831)), 47832)
        node.zone_set_server(True)
        spec = node._source_spec_for({"kind": "zone_broadcast"})
        self.assertTrue(spec, "域应有默认设备媒体声源（simulate 下为测试源）")
        node.zone_set_role(2, True)
        self.assertFalse(node.zone_status()["mic_effective"])
        node.zone_set_role(1, True)
        self.assertTrue(node.zone_status()["mic_effective"])

    def test_zone_any_mode_masks_p2p_and_broadcast(self) -> None:
        """★ 2.75（用户第 2 条）：开启域或私域都不支持点对点与广播（都只保留域全双工规则）。"""
        node = self._node_without_routes()
        node.config.listen = True
        node.config.broadcast = True
        node.config.channel_sources = ["扬声器 [loopback]"]
        p2p = {
            "id": "p2p-1", "from": [node.node_id], "to": ["manual:1"], "gain": 1.0,
            "mute": False, "codec": "pcm_s16", "source_device": "", "sink_device": "",
            "label": "点对点", "origin": node.node_id,
        }
        with node._routes_lock:
            node.routes = [dict(p2p)]
        off_eff = node.effective_routes()
        self.assertTrue(any(r.get("id") == "p2p-1" for r in off_eff),
                        "域关闭时点对点路由应正常生效")

        # 公域：只保留域规则，点对点入口返回空集
        node.zone_set_on(True)
        node.zone_set_role(2)
        self.assertEqual(node.zone_status()["mode"], "public")
        pub_eff = node.effective_routes()
        self.assertTrue(pub_eff, "公域开启应有全双工路由")
        self.assertTrue(all(r.get("kind") in ("zone_listen", "zone_broadcast") for r in pub_eff),
                        "公域开启时必须屏蔽点对点与电台广播，只留公域规则：%r" % pub_eff)
        self.assertFalse(any(r.get("id") == "p2p-1" for r in pub_eff))
        self.assertEqual(node.routes_for_sender("peer-x", channel=False), set(),
                         "公域开启时点对点入口也应拒绝")

        # 私域：和公域一样不支持点对点/广播 —— 即使表里还留着点对点路由也不生效
        node.zone_set_server(True)
        self.assertEqual(node.zone_status()["mode"], "private")
        with node._routes_lock:
            node.routes = [dict(p2p)]
        priv_eff = node.effective_routes()
        self.assertFalse(any(r.get("id") == "p2p-1" for r in priv_eff),
                         "私域也不允许点对点路由生效：%r" % priv_eff)
        self.assertTrue(priv_eff and all(
            r.get("kind") in ("zone_listen", "zone_broadcast") for r in priv_eff),
            "私域只保留域全双工规则：%r" % priv_eff)
        self.assertEqual(node.routes_for_sender("peer-x", channel=False), set(),
                         "私域开启时点对点入口也必须拒绝")

        # 对端开启域（未加入本机域）：即使本机域关闭，点对点入口/接收也不可用（不可见）
        node.zone_set_on(False)
        node.registry.update({"wl": 1, "id": "zone-peer", "name": "域内手机",
                              "platform": "Android-16", "audio_port": 47831,
                              "broadcast_port": 47832, "zone_on": 1,
                              "zone_mode": "private", "zone_state": 1,
                              "zone_server": 0, "zone_master": "x"}, "192.168.1.99")
        self.assertEqual(node.routes_for_sender("zone-peer", channel=False), set(),
                         "已开启域的对端在点对点不可见/不可收发")
        self.assertFalse(node._stream_is_accepted("zone-peer"),
                         "已开启域的对端点对点流必须拒绝")

    def test_zone_server_members_yellow_red_and_mic_effective(self) -> None:
        node = self._node_without_routes()
        node.config.zone_port_pref = 50241
        node.zone_set_server(True)
        self.assertTrue(node.config.zone_on)
        self.assertEqual(node.zone_status()["mode"], "private")
        self.assertEqual(node.zone_status()["port"], 50241, "用户指定私域端口优先")
        peers = [
            self._peer_row("p1", "手机A", "192.168.1.2", zone_on=True, zone_mode="private",
                           zone_state=2, zone_mic=True, zone_master=node.node_id),
            self._peer_row("p2", "手机B", "192.168.1.3", zone_on=True, zone_mode="public",
                           zone_state=1),
            self._peer_row("srv2", "别的私域", "192.168.1.4", zone_on=True,
                           zone_mode="private", zone_server=True, zone_state=1),
            # 没打开域的设备：整页不可见、不能被邀请/标记
            self._peer_row("off1", "没开域的手机", "192.168.1.5"),
        ]
        with mock.patch.object(node.registry, "snapshot", return_value=peers):
            st = node.zone_status()
            self.assertTrue(st["on"])
            self.assertTrue(st["server"])
            self.assertTrue(st["in_domain"])
            self.assertEqual(st["state"], 1)
            self.assertEqual(st["label"], "激活")
            self.assertEqual([g["node_id"] for g in st["green"]], ["p1"])
            self.assertEqual([y["node_id"] for y in st["yellow"]], ["p2"])
            # ★ 2.75（用户第 1 条）：未加入的私域不可见，其它私域服务端不再列出
            self.assertEqual(st["red"], [])
            self.assertEqual({p["node_id"] for p in st["peers"]}, {"p1", "p2"})
            self.assertNotIn("srv2", [p["node_id"] for p in st["peers"]],
                             "未加入的其它私域不可见")
            self.assertNotIn("off1", [p["node_id"] for p in st["peers"]],
                             "没打开域的设备不出现在域的任何列表里")
            self.assertEqual(st["active_count"], 2)
            with self.assertRaises(ValueError):
                node.zone_invite("off1")
            node.zone_set_role(2, True)
            st = node.zone_status()
            self.assertEqual(st["state"], 2)
            self.assertEqual(st["label"], "出声")
            self.assertFalse(st["mic_effective"])
            self.assertTrue(any("麦克风" in a for a in st["alerts"]))
            # 关闭私域服务端 → 回到公域（域仍开着），不再是服务端
            node.zone_set_server(False)
            st = node.zone_status()
            self.assertFalse(st["server"])
            self.assertEqual(st["mode"], "public")
            self.assertTrue(st["on"])
            self.assertEqual(st["state"], 2, "回到公域后角色保留")
            self.assertEqual(st["port"], 0)
            # 关闭域总开关 → 完全隐身
            node.zone_set_on(False)
            st = node.zone_status()
            self.assertFalse(st["on"])
            self.assertFalse(st["in_domain"])
            self.assertEqual(st["mode"], "")
            self.assertEqual(st["state"], 0)
            self.assertEqual(st["active_count"], 0)
            self.assertEqual(st["peers"], [])
            self.assertEqual(st["public_members"], [])

    def test_zone_invite_requires_manual_accept_and_apply_flow(self) -> None:
        server = self._node_without_routes()
        server.zone_set_server(True)
        sport = int(server.config.zone_port)
        self.assertTrue(1024 <= sport <= 65534)
        client = self._node_without_routes()
        client.config.node_id = "zone-phone"
        client.config.name = "私域手机"
        client.zone_set_on(True)          # ★ 2.54：先打开域（进公域），才能收到/接受私域邀请
        client_row = self._peer_row("zone-phone", "私域手机", "192.168.1.30",
                                    zone_on=True, zone_mode="public", zone_state=1)
        server_row = self._peer_row("zone-pc", "私域电脑", "192.168.1.10",
                                    zone_on=True, zone_mode="private",
                                    zone_server=True, zone_state=1)
        sent: list[dict] = []
        with mock.patch.object(server.registry, "snapshot", return_value=[client_row]), \
                mock.patch.object(server, "_zone_send",
                                  side_effect=lambda body, *a, **k: sent.append(dict(body)) or True):
            st = server.zone_invite("zone-phone")
            self.assertEqual(len(st["out_invites"]), 1)
            self.assertEqual(sent[-1]["t"], "zone_invite")
            self.assertEqual(sent[-1]["port"], sport, "邀请里必须带服务端协商的私域专用端口")
            req = sent[-1]["req"]
        # 客户端收到邀请：只是进入「待手动同意」，不得自动加入
        ctrl = {"_type": "ZONE_INVITE", "_from": "192.168.1.10:17830", "_at": 1.0,
                "t": "zone_invite", "req": req, "from": "zone-pc", "from_name": "私域电脑",
                "port": sport}
        with mock.patch.object(client, "_zone_send",
                               side_effect=lambda body, *a, **k: sent.append(dict(body)) or True):
            client._handle_zone_control(ctrl)
            self.assertFalse(client.config.zone_master)
            self.assertEqual(client.zone_status()["mode"], "public",
                             "收到邀请但未同意前仍留在公域")
            self.assertEqual(len(client.zone_status()["invites"]), 1)
            with mock.patch.object(client.registry, "snapshot", return_value=[server_row]):
                st = client.zone_respond_invite(req, True)
            self.assertTrue(st["in_domain"])
            self.assertTrue(st["joined"])
            self.assertEqual(st["mode"], "private")
            self.assertEqual(st["master"], "zone-pc")
            self.assertEqual(st["port"], sport, "同意后成员切到服务端协商的专用端口")
            self.assertEqual(st["state"], 1)
            self.assertEqual(sent[-1]["t"], "zone_invite_resp")
            self.assertEqual(sent[-1]["action"], "accept")
        # ★ 2.75（用户第 1 条）：私域只能被邀请加入 —— 主动申请入口彻底停用；旧端申请会被服务端拒绝
        client2 = self._node_without_routes()
        client2.config.node_id = "zone-phone2"
        client2.config.name = "私域手机2"
        with mock.patch.object(client2.registry, "snapshot", return_value=[server_row]):
            with self.assertRaises(ValueError):
                client2.zone_apply("zone-pc")
            client2.zone_set_on(True)
            with self.assertRaises(ValueError):
                client2.zone_apply("zone-pc")
            with self.assertRaises(ValueError):
                client2.zone_respond_apply(1, True)
        apply_ctrl = {"_type": "ZONE_APPLY", "_from": "192.168.1.31:17830", "_at": 2.0,
                      "t": "zone_apply", "req": 501, "from": "zone-phone2",
                      "from_name": "私域手机2"}
        with mock.patch.object(server, "_zone_send",
                               side_effect=lambda body, *a, **k: sent.append(dict(body)) or True):
            server._handle_zone_control(apply_ctrl)
            self.assertEqual(server.zone_status()["applies"], [])
            self.assertEqual(sent[-1]["t"], "zone_apply_resp")
            self.assertEqual(sent[-1]["action"], "reject")
            self.assertIn("邀请", sent[-1]["reason"])
        # 服务端改端口 → 已加入的成员收到 zone_port 后自动切换
        with mock.patch.object(client.registry, "snapshot", return_value=[server_row]), \
                mock.patch.object(client, "_zone_send", return_value=True):
            client._handle_zone_control({
                "_type": "ZONE_PORT", "_from": "192.168.1.10:17830", "_at": 4.0,
                "t": "zone_port", "from": "zone-pc", "port": sport + 1})
        self.assertEqual(client.config.zone_port, sport + 1)

    def test_zone_whitelist_bidirectional_blocks_and_allows(self) -> None:
        server = self._node_without_routes()
        server.zone_set_server(True)
        allowed = self._peer_row("p-ok", "允许设备", "192.168.1.20",
                                 zone_on=True, zone_mode="public", zone_state=1)
        blocked = self._peer_row("p-no", "陌生设备", "192.168.1.21",
                                 zone_on=True, zone_mode="public", zone_state=1)
        sent: list[dict] = []
        with mock.patch.object(server.registry, "snapshot", return_value=[allowed, blocked]), \
                mock.patch.object(server, "_zone_send",
                                  side_effect=lambda body, *a, **k: sent.append(dict(body)) or True):
            server.zone_update_list("whitelist", "add", "p-ok")
            self.assertEqual(server.config.zone_whitelist, ["p-ok"])
            self.assertTrue(server.zone_invite("p-ok")["out_invites"])
            self.assertEqual(sent[-1].get("wl"), 1, "服务端白名单明确命中必须带 wl=1")
            with self.assertRaises(ValueError):
                server.zone_invite("p-no")
            server.zone_update_list("whitelist", "clear")
            self.assertTrue(server.zone_invite("p-no")["out_invites"])
            self.assertEqual(sent[-1].get("wl"), 0, "空名单不算互为白名单")
        # 客户端可信私域白名单：不在名单内的服务端不能申请、邀请自动拒绝
        client = self._node_without_routes()
        client.config.node_id = "zone-client"
        client.config.name = "客户端"
        client.zone_set_on(True)
        trusted = self._peer_row("srv-ok", "可信服务端", "192.168.1.40",
                                 zone_on=True, zone_mode="private",
                                 zone_server=True, zone_state=1)
        untrusted = self._peer_row("srv-no", "陌生私域", "192.168.1.41",
                                   zone_on=True, zone_mode="private",
                                   zone_server=True, zone_state=1)
        sent: list[dict] = []
        with mock.patch.object(client.registry, "snapshot", return_value=[trusted, untrusted]), \
                mock.patch.object(client, "_zone_send",
                                  side_effect=lambda body, *a, **k: sent.append(dict(body)) or True):
            client.zone_update_list("trusted", "add", "srv-ok")
            self.assertEqual(client.config.zone_trusted, ["srv-ok"])
            with self.assertRaises(ValueError):
                client.zone_apply("srv-no")
            with self.assertRaises(ValueError):
                client.zone_apply("srv-ok")     # ★ 2.75：不再支持主动申请
            client._handle_zone_control({
                "_type": "ZONE_INVITE", "_from": "192.168.1.41:17830", "_at": 9.0,
                "t": "zone_invite", "req": 77, "from": "srv-no", "from_name": "陌生私域"})
            self.assertEqual(client.zone_status()["invites"], [])
            self.assertEqual(sent[-1]["t"], "zone_invite_resp")
            self.assertEqual(sent[-1]["action"], "reject")
            # 可信但服务端没有明确白名单命中（wl=0）→ 仍需手动同意
            client._handle_zone_control({
                "_type": "ZONE_INVITE", "_from": "192.168.1.40:17830", "_at": 10.0,
                "t": "zone_invite", "req": 78, "from": "srv-ok", "from_name": "可信服务端",
                "port": 50123, "wl": 0})
            self.assertEqual(len(client.zone_status()["invites"]), 1)
            self.assertEqual(client.config.zone_master, "", "非互为白名单不得自动加入")

    def test_zone_mutual_whitelist_invite_auto_accepts_like_smart_link(self) -> None:
        """★ 2.75（用户第 3 条）：双方白名单互相包含 → 邀请自动接受（类似智连）。"""
        client = self._node_without_routes()
        client.config.node_id = "zone-client"
        client.config.name = "客户端"
        client.zone_set_on(True)
        srv = self._peer_row("srv-ok", "可信服务端", "192.168.1.40",
                             zone_on=True, zone_mode="private",
                             zone_server=True, zone_state=1)
        sent: list[dict] = []
        with mock.patch.object(client.registry, "snapshot", return_value=[srv]), \
                mock.patch.object(client, "_zone_send",
                                  side_effect=lambda body, *a, **k: sent.append(dict(body)) or True):
            client.zone_update_list("trusted", "add", "srv-ok")
            client._handle_zone_control({
                "_type": "ZONE_INVITE", "_from": "192.168.1.40:17830", "_at": 11.0,
                "t": "zone_invite", "req": 88, "from": "srv-ok", "from_name": "可信服务端",
                "port": 50124, "wl": 1})
            self.assertEqual(client.zone_status()["invites"], [],
                             "互为白名单的邀请不应留在待手动同意列表")
            client._zone_tick()
            self.assertTrue(client.zone_status()["in_domain"])
            self.assertTrue(client.zone_status()["joined"])
            self.assertEqual(client.config.zone_master, "srv-ok")
            self.assertEqual(client.config.zone_port, 50124)
            self.assertEqual(sent[-1]["t"], "zone_invite_resp")
            self.assertEqual(sent[-1]["action"], "accept")

    def test_zone_join_can_default_to_local_speaker_and_monitor_says_zone(self) -> None:
        """★ 2.75（用户第 4、6 条）：加入域可默认本设备出声；监控里域流量写「域」不是「广播」。"""
        from audiomixing.webui import AudioMixingApi

        node = self._node_without_routes()
        try:
            node.zone_set_on(True, state=2)
            st = node.zone_status()
            self.assertEqual(st["mode"], "public")
            self.assertEqual(st["state"], 2)
            self.assertEqual(st["label"], "出声")
            api = AudioMixingApi(node)
            sender_rows = [{
                "route_id": "channel|phone-a", "target": "手机A", "host": "192.168.1.2",
                "port": 47832, "bytes": 100, "kbps": 12.0, "source": "扬声器",
                "state": "sending",
            }]
            recv_rows = {"streams": [{
                "node_name": "手机A", "route_id": "channel", "bytes": 10, "kbps": 1.0,
                "receiving": True, "age_s": 0.0, "lost": 0, "late": 0,
            }]}
            with mock.patch.object(node.sender, "stats", return_value=sender_rows), \
                    mock.patch.object(node.receiver, "stats", return_value=recv_rows):
                flows = api.monitor().get("flows") or []
            zone_rows = [f for f in flows if f.get("channel") == "域"]
            self.assertGreaterEqual(len(zone_rows), 2,
                                    "域内发送与接收两行都要显示为「域」：%r" % flows)
            self.assertTrue(any("域内发声" in str(f.get("state")) for f in zone_rows))
            self.assertTrue(any("接收" in str(f.get("state")) for f in zone_rows))
            self.assertFalse(any(f.get("channel") == "广播" and "域" in str(f.get("detail"))
                                 for f in flows))
        finally:
            node.stop()

    def test_zone_api_get_and_post(self) -> None:
        from audiomixing.webui import WebUI

        node = self._node_without_routes()
        node.start(announce=False)
        ui = None
        try:
            ui = WebUI(node, host="127.0.0.1", port=_free_tcp_pair())
            port = ui.start()
            base = "http://127.0.0.1:%d" % port

            def post(payload):
                req = urllib.request.Request(
                    base + "/api/zone", data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=5) as r:
                    return json.loads(r.read().decode("utf-8"))

            d = post({"action": "server_on"})
            self.assertTrue(d["server"])
            self.assertEqual(d["state"], 1)
            d = post({"action": "set_role", "state": 1, "mic": True})
            self.assertEqual(d["label"], "激活")
            self.assertTrue(d["mic_effective"])
            d = post({"action": "set_role", "state": 2})
            self.assertEqual(d["state"], 2)
            self.assertFalse(d["mic_effective"])
            d = post({"action": "whitelist_add", "device": "192.168.1.50"})
            self.assertIn("192.168.1.50", d["whitelist"])
            with urllib.request.urlopen(base + "/api/zone", timeout=5) as r:
                got = json.loads(r.read().decode("utf-8"))
            self.assertEqual(got["state"], 2)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post({"state": 9})
            self.assertEqual(ctx.exception.code, 400)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post({"action": "invite", "target": "no-such-device"})
            self.assertEqual(ctx.exception.code, 400)
            d = post({"action": "server_off"})
            self.assertFalse(d["server"])
            self.assertEqual(d["mode"], "public", "关闭私域服务端后回到公域，域仍打开")
            self.assertEqual(d["state"], 2)
            d = post({"action": "off"})
            self.assertFalse(d["on"])
            self.assertEqual(d["state"], 0)
            self.assertEqual(d["mode"], "")
            d = post({"action": "on"})
            self.assertTrue(d["on"])
            self.assertEqual(d["mode"], "public")
        finally:
            if ui is not None:
                ui.stop()
            node.stop()

    # ── ★ 2.52.47 / 2.60：私域默认关闭、进入即关点对点与广播、防私域泄漏、采集排除自身回放 ──

    def test_zone_defaults_off_on_load_and_keeps_whitelists(self) -> None:
        from audiomixing.config import Config

        box = _mkdtemp(prefix="am-zone-cfg-")
        path = box / "config.json"
        path.write_text(json.dumps({
            "version": 1,
            "zone_on": True, "zone_mode": "private", "zone_port": 50000,
            "zone_port_pref": 50123,
            "zone_state": 2, "zone_mic": True,
            "zone_server": True, "zone_master": "zone-pc",
            "zone_whitelist": ["p-ok"], "zone_trusted": ["srv-ok"],
        }), encoding="utf-8")
        cfg = Config.load(path, create=False)
        self.assertFalse(cfg.zone_on, "域默认关闭：上次打开域不能跨进程恢复")
        self.assertEqual(cfg.zone_mode, "")
        self.assertEqual(cfg.zone_port, 0)
        self.assertFalse(cfg.zone_server, "私域默认关闭：上次的服务端开关不能跨进程恢复")
        self.assertEqual(cfg.zone_master, "", "私域默认关闭：上次加入的私域不能跨进程恢复")
        self.assertEqual(cfg.zone_state, 0)
        self.assertFalse(cfg.zone_mic)
        self.assertEqual(cfg.zone_whitelist, ["p-ok"])
        self.assertEqual(cfg.zone_trusted, ["srv-ok"])
        self.assertEqual(cfg.zone_port_pref, 50123, "用户指定的私域端口偏好可以保留")

    # ── ★ 2.54.1：域卡片音量（本机/对端）、激活未戴耳机不播放、耳机检测按端点表单因子 ──

    def test_zone_volume_local_peer_and_stream_gain(self) -> None:
        node = self._node_without_routes()
        node.zone_set_on(True)          # 进入公域
        node.zone_set_role(2, True)     # 出声：收听不被耳机静音
        st = node.zone_action({"action": "set_volume", "target": "self", "value": 0.5})
        self.assertAlmostEqual(st["local_volume"], 0.5)
        self.assertAlmostEqual(node.config.zone_local_gain, 0.5)
        zl = [r for r in node.channel_routes() if r["kind"] == "zone_listen"][0]
        self.assertAlmostEqual(zl["gain"], float(node.config.channel_gain) * 0.5, places=5,
                               msg="本机播放音量要乘进域收听规则")
        # 对端设备卡片音量
        node.registry.update({
            "wl": 1, "id": "pub-a", "name": "手机A", "platform": "Android-16",
            "version": "2.63", "audio_port": 47831, "web_port": 0,
            "broadcast_port": 47832, "zone_on": 1, "zone_mode": "public",
            "zone_state": 1, "zone_mic": 0, "zone_server": 0, "zone_master": "",
        }, "192.168.1.8")
        with mock.patch.object(node, "_zone_send", return_value=True) as sent:
            st = node.zone_action({"action": "set_volume", "target": "pub-a", "value": 0.25})
            self.assertTrue(sent.called)
            self.assertEqual(sent.call_args[0][0].get("t"), "zone_vol")
            self.assertAlmostEqual(float(sent.call_args[0][0].get("vol")), 0.25)
        self.assertAlmostEqual(node.config.zone_volumes["pub-a"], 0.25)
        row = [p for p in st["public_members"] if p["node_id"] == "pub-a"][0]
        self.assertAlmostEqual(row["volume"], 0.25)
        self.assertAlmostEqual(node._zone_stream_output_gain("pub-a"), 0.25)
        self.assertAlmostEqual(node._zone_stream_output_gain("192.168.1.8"), 0.25,
                               msg="按地址也能查到同一台的音量")
        # 恢复 100% 从配置中移除；越界值会被拒绝或夹紧
        with mock.patch.object(node, "_zone_send", return_value=True):
            node.zone_set_volume("pub-a", 1.0)
        self.assertNotIn("pub-a", node.config.zone_volumes)
        with self.assertRaises(ValueError):
            node.zone_set_volume("self", -0.1)
        self.assertAlmostEqual(node.zone_set_volume("self", 9)["local_volume"], 2.0)
        # 混音时把「我听它的」音量乘进该来源的样本
        node.zone_set_volume("self", 1.0)
        node.zone_set_volume("node-b", 0.25)
        recv = node.receiver
        buf = JitterBuffer(name="z1")
        recv.streams[31] = StreamInfo(ssrc=31, node_id="node-b")
        recv.buffers[31] = buf
        recv.assign_routes(31, {"channel"})
        start = proto.now_ns() - 300_000_000
        for i in range(8):
            blk = np.zeros((BLOCK, CHANNELS), dtype=np.float32)
            blk[:, 0] = 0.4
            buf.write(blk.reshape(-1), start + i * 10_000_000, 0.0)
        out = recv.mix_by_route(BLOCK, routes=["channel"])
        self.assertIn("channel", out)
        peak = float(np.max(np.abs(out["channel"])))
        self.assertGreater(peak, 0.04)
        self.assertLess(peak, 0.2, "0.4×0.25≈0.1：对端卡片音量必须乘进混音样本")

    def test_zone_activation_mutes_without_headphones(self) -> None:
        """★ 2.54.2：没点「出声」的激活状态一律不播放（即使默认输出恰好连着耳机）。"""
        node = self._node_without_routes()
        node.zone_set_on(True)
        st = node.zone_status()
        self.assertTrue(st["in_domain"])
        self.assertEqual(st["state"], 1)
        self.assertFalse(st["headphones"], "simulate 下检测不到耳机")
        self.assertTrue(st["listen_muted"], "激活（没点出声）→ 本机不播放")
        zl = [r for r in node.channel_routes() if r["kind"] == "zone_listen"][0]
        self.assertTrue(zl["mute"])
        node._zone_headphone_provider = lambda: True
        st = node.zone_status()
        self.assertTrue(st["headphones"], "耳机检测仍如实上报")
        self.assertTrue(st["listen_muted"],
                        "激活未点出声：即使默认输出是已连接的耳机也不播放（手机出声、电脑不出声）")
        zl = [r for r in node.channel_routes() if r["kind"] == "zone_listen"][0]
        self.assertTrue(zl["mute"])
        node._zone_headphone_provider = lambda: False
        node.zone_set_role(2, True)
        st = node.zone_status()
        self.assertEqual(st["state"], 2)
        self.assertFalse(st["listen_muted"], "点「出声」后本机播放整个域混合声")
        zl = [r for r in node.channel_routes() if r["kind"] == "zone_listen"][0]
        self.assertFalse(zl["mute"])

    def test_zone_headphone_detection_uses_endpoint_form_factor(self) -> None:
        node = self._node_without_routes()
        node.zone_set_on(True)
        with mock.patch.object(node, "simulate", False):
            with mock.patch.object(node, "default_sink_spec", return_value={"device": "耳机 (USB Audio)"}):
                node.devices = [audio_base.AudioDevice(
                    "d1", "耳机 (USB Audio)", audio_base.KIND_SINK, "wasapi", "render",
                    extra={"form_factor": 3})]
                self.assertTrue(node._zone_headphones_connected(), "form_factor=3 是耳机")
                node.devices = [audio_base.AudioDevice(
                    "d2", "耳机 (USB Audio)", audio_base.KIND_SINK, "wasapi", "render",
                    extra={"form_factor": 1})]
                self.assertFalse(node._zone_headphones_connected(),
                                 "form_factor=1 是扬声器，不能因为名字带耳机就误判")
            with mock.patch.object(node, "default_sink_spec", return_value={"device": "扬声器 (Realtek)"}):
                node.devices = [audio_base.AudioDevice(
                    "d3", "扬声器 (Realtek)", audio_base.KIND_SINK, "wasapi", "render",
                    extra={"form_factor": 1})]
                self.assertFalse(node._zone_headphones_connected())
            with mock.patch.object(node, "default_sink_spec", return_value={"device": "Headset (Air4)"}):
                node.devices = [audio_base.AudioDevice(
                    "d4", "Headset (Air4)", audio_base.KIND_SINK, "wasapi", "render",
                    extra={})]
                self.assertTrue(node._zone_headphones_connected(), "拿不到表单因子时按名称兜底")

    def test_zone_volume_sync_beacon_control_and_remote_role(self) -> None:
        """★ 2.54.3：域音量随信标同步 + 控制消息改本机音量/角色；公域也能控制别的设备出声。"""
        from audiomixing.net import discovery as disc

        raw = disc.build_beacon(node_id="pc-z", name="电脑", audio_port=47831, web_port=17800,
                                sources=[], sinks=[], version="2.54.3",
                                zone_on=True, zone_mode="public", zone_state=1, zone_vol=0.4)
        data = json.loads(raw.decode("utf-8"))
        self.assertAlmostEqual(data["zone_vol"], 0.4)
        reg = disc.DiscoveryRegistry("self")
        reg.update(data, "192.168.1.8")
        p = reg.get("pc-z")
        self.assertAlmostEqual(p.zone_vol, 0.4)
        self.assertTrue(p.zone_vol_known)
        self.assertAlmostEqual(p.to_json()["zone_vol"], 0.4)

        node = self._node_without_routes()
        node.zone_set_on(True)             # 公域
        node.registry.update({
            "wl": 1, "id": "pub-a", "name": "手机A", "platform": "Android-17",
            "version": "2.65", "audio_port": 47831, "web_port": 0,
            "broadcast_port": 47832, "zone_on": 1, "zone_mode": "public",
            "zone_state": 1, "zone_mic": 0, "zone_server": 0, "zone_master": "",
            "zone_vol": 0.6,
        }, "192.168.1.8")
        st = node.zone_status()
        row = [p for p in st["public_members"] if p["node_id"] == "pub-a"][0]
        self.assertAlmostEqual(row["volume"], 0.6, msg="卡片音量取对端信标里的 zone_vol（全域网内同步）")
        self.assertAlmostEqual(node._zone_stream_output_gain("pub-a"), 0.6)
        # 对端叫我改音量（控制消息 zone_vol）
        node._handle_zone_control({
            "_type": "ZONE_VOL", "_from": "192.168.1.8:17830", "_at": 1.0,
            "t": "zone_vol", "from": "pub-a", "from_name": "手机A", "vol": 0.3,
        })
        self.assertAlmostEqual(node.config.zone_local_gain, 0.3)
        self.assertAlmostEqual(node.zone_status()["local_volume"], 0.3)
        # 对端叫我切「出声」（控制消息 zone_role）—— 公域任意设备可控制哪台出声
        node._handle_zone_control({
            "_type": "ZONE_ROLE", "_from": "192.168.1.8:17830", "_at": 2.0,
            "t": "zone_role", "from": "pub-a", "from_name": "手机A", "state": 2,
        })
        self.assertEqual(node.zone_status()["state"], 2)
        self.assertFalse(node.zone_status()["listen_muted"])
        # 本机也可以在公域把对端切出声
        with mock.patch.object(node, "_zone_send", return_value=True) as sent:
            node.zone_set_member_role("pub-a", 2)
            self.assertEqual(sent.call_args[0][0].get("t"), "zone_role")
            self.assertEqual(sent.call_args[0][0].get("state"), 2)

    def test_zone_activation_mutes_local_output_endpoint(self) -> None:
        """★ 2.54.3：域内激活(未点出声)=本机默认不出声（静音默认输出端点），出声/离开域还原。"""
        node = self._node_without_routes()
        node.config.zone_on = True
        node.config.zone_mode = "public"
        node.config.zone_state = 1
        calls = []
        fake_set = lambda name, muted: calls.append((name, bool(muted))) or True
        try:
            with mock.patch.object(node, "simulate", False), \
                    mock.patch.object(node, "default_sink_spec",
                                      return_value={"backend": "wasapi", "device": "耳机测试"}), \
                    mock.patch("audiomixing.audio.backends.wasapi.get_endpoint_mute", return_value=False), \
                    mock.patch("audiomixing.audio.backends.wasapi.set_endpoint_mute", side_effect=fake_set):
                node._apply_send_mute([])
                self.assertEqual(calls, [("耳机测试", True)], "激活(未点出声)要静音本机默认输出")
                self.assertEqual(node.config.send_mute_saved, {"耳机测试": False})
                node.config.zone_state = 2
                node._apply_send_mute([])
                self.assertEqual(calls[-1], ("耳机测试", False), "点出声后恢复本机输出")
                self.assertEqual(node.config.send_mute_saved, {})
                node.config.zone_state = 1
                node._apply_send_mute([])
                self.assertEqual(calls[-1], ("耳机测试", True))
                node.config.zone_on = False
                node._apply_send_mute([])
                self.assertEqual(calls[-1], ("耳机测试", False), "离开域恢复本机输出")
                self.assertEqual(node.config.send_mute_saved, {})
        finally:
            node.simulate = True

    def test_theme_ts_and_peer_theme_sync(self) -> None:
        """★ 2.54.4：主题带 ts（最后修改时间）；手机同步主题只采纳更新的，旧主题不回环。"""
        node = self._node_without_routes()
        node.config.theme = {"appearance": "dark", "base": "blue", "custom": False,
                             "c1": "", "c2": "", "gradient": True,
                             "flow": True, "flow_speed": 8, "flow_c1": "", "flow_c2": "",
                             "ts": 100}
        th = node._beacon_theme()
        self.assertEqual(th.get("ts"), 100)
        self.assertEqual(th.get("base"), "blue")
        node.registry.update({
            "wl": 1, "id": "pc-b", "name": "电脑B", "platform": "Windows-11",
            "version": "2.54.4", "audio_port": 47831, "web_port": 17800,
        }, "192.168.1.20")
        node._handle_theme_control({
            "_type": "THEME", "_from": "192.168.1.20:17830", "_at": 1.0,
            "from": "pc-b", "from_name": "电脑B", "ts": 200,
            "theme": {"appearance": "light", "base": "orange", "custom": False, "gradient": True,
                      "flow": False, "flow_speed": 12},
        })
        self.assertEqual(node.config.theme.get("ts"), 200)
        self.assertEqual(node.config.theme.get("base"), "orange")
        self.assertEqual(node.config.theme.get("appearance"), "light")
        # 更旧的主题不能覆盖更新的
        node._handle_theme_control({
            "_type": "THEME", "_from": "192.168.1.20:17830", "_at": 2.0,
            "from": "pc-b", "from_name": "电脑B", "ts": 150,
            "theme": {"appearance": "dark", "base": "green", "custom": False},
        })
        self.assertEqual(node.config.theme.get("ts"), 200)
        self.assertEqual(node.config.theme.get("base"), "orange")

    def test_zone_computer_follows_peer_theme_in_domain(self) -> None:
        """★ 2.55：同一个域内电脑跟随另一台电脑最后修改的主题（公域取最新 ts；私域成员跟服务端；服务端不跟）。"""
        node = self._node_without_routes()
        node.config.theme = {"appearance": "dark", "base": "blue", "custom": False,
                             "c1": "", "c2": "", "gradient": True, "flow": True,
                             "flow_speed": 8, "flow_c1": "", "flow_c2": "", "ts": 100}
        node.config.zone_on = True
        node.config.zone_state = 1
        node.config.zone_server = False
        node.config.zone_master = ""
        theme_new = {"appearance": "light", "base": "orange", "custom": False,
                     "c1": "", "c2": "", "gradient": True, "flow": False,
                     "flow_speed": 12, "flow_c1": "", "flow_c2": "", "ts": 300}
        # 对端信标里的主题被 discovery 解析到 peer 上
        self._put_peer(node, "pc-a", "192.168.1.41", zone_on=1, zone_mode="public",
                       zone_state=1, theme=theme_new)
        peer = node.registry.get("pc-a")
        self.assertIsNotNone(peer)
        self.assertTrue(peer.theme_seen)
        self.assertEqual(peer.theme_ts, 300)
        self.assertEqual(peer.theme.get("base"), "orange")
        self.assertTrue(node._zone_follow_theme())
        self.assertEqual(node.config.theme.get("ts"), 300)
        self.assertEqual(node.config.theme.get("appearance"), "light")
        self.assertEqual(node.config.theme.get("base"), "orange")
        self.assertFalse(node.config.theme.get("flow"))
        # 另一台更旧 ts 的电脑不能覆盖更新的主题
        old_theme = {"appearance": "dark", "base": "green", "custom": False,
                     "c1": "", "c2": "", "gradient": True, "flow": True,
                     "flow_speed": 8, "flow_c1": "", "flow_c2": "", "ts": 200}
        self._put_peer(node, "pc-b", "192.168.1.42", zone_on=1, zone_mode="public",
                       zone_state=1, theme=old_theme)
        self.assertFalse(node._zone_follow_theme())
        self.assertEqual(node.config.theme.get("base"), "orange")
        # 私域服务端以本机为准，不跟随成员
        node.config.zone_server = True
        newer = dict(theme_new, base="purple", ts=500)
        self._put_peer(node, "pc-c", "192.168.1.43", zone_on=1, zone_mode="private",
                       zone_state=1, zone_master=node.node_id, theme=newer)
        self.assertFalse(node._zone_follow_theme())
        self.assertEqual(node.config.theme.get("base"), "orange")
        # 私域成员：只跟随服务端，忽略其它成员
        node.config.zone_server = False
        node.config.zone_master = "pc-master"
        master_theme = dict(theme_new, base="green", ts=600)
        self._put_peer(node, "pc-master", "192.168.1.44", zone_on=1, zone_mode="private",
                       zone_server=1, zone_state=1, theme=master_theme)
        other_theme = dict(theme_new, base="orange", ts=900)
        self._put_peer(node, "pc-other", "192.168.1.45", zone_on=1, zone_mode="private",
                       zone_master="pc-master", zone_state=1, theme=other_theme)
        self.assertTrue(node._zone_follow_theme())
        self.assertEqual(node.config.theme.get("ts"), 600)
        self.assertEqual(node.config.theme.get("base"), "green")

    def test_zone_volume_config_sanitized_and_persisted(self) -> None:
        box = _mkdtemp(prefix="am-zone-vol-")
        path = box / "config.json"
        path.write_text(json.dumps({
            "version": 1,
            "zone_volumes": {"ok": 0.5, "big": 9, "neg": -2, "one": 1.0, "": 0.3, "bad": "x"},
            "zone_local_gain": 5,
        }), encoding="utf-8")
        cfg = Config.load(path, create=False)
        self.assertAlmostEqual(cfg.zone_local_gain, 2.0)
        self.assertEqual(cfg.zone_volumes, {"ok": 0.5},
                         "只保留 0~2 且不是 100% 的有效项")
        cfg.save(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(raw["zone_volumes"], {"ok": 0.5})
        self.assertEqual(raw["zone_local_gain"], 2.0)
        path.write_text(json.dumps({"version": 1, "zone_local_gain": 0.0}), encoding="utf-8")
        self.assertEqual(Config.load(path, create=False).zone_local_gain, 0.0,
                         "0% 静音不能被误当成缺省值恢复成 100%")

    def test_zone_enter_turns_off_point_to_point_and_broadcast(self) -> None:
        node = self._node_without_routes()
        node.save_config = mock.Mock()
        node.config.listen = True
        node.config.broadcast = False
        node.config.local = True
        node.config.channel_sources = ["扬声器 [loopback]"]
        p2p = {
            "id": "p2p-1", "from": [node.node_id], "to": ["manual:1"], "gain": 1.0,
            "mute": False, "codec": "pcm_s16", "source_device": "", "sink_device": "",
            "label": "点对点", "origin": node.node_id,
        }
        with node._routes_lock:
            node.routes = [dict(p2p)]
        node.config.routes = [dict(p2p)]
        node.zone_set_server(True)
        self.assertFalse(node.config.listen, "私域开启后听广播必须关闭")
        self.assertFalse(node.config.broadcast, "私域开启后广播必须关闭")
        self.assertFalse(node.config.local)
        self.assertEqual(node.routes, [], "私域开启后点对点路由必须清空")
        self.assertEqual(node.config.routes, [])
        self.assertTrue(node.save_config.called, "进入私域的状态变更要真正落盘（save_config 已实现）")
        node.zone_set_server(False)
        self.assertFalse(node.config.listen, "退出私域后广播保持关闭，不自动恢复")
        self.assertFalse(node.config.broadcast)
        self.assertEqual(node.routes, [])
        # 成员加入私域（邀请/申请同意）同样关闭点对点与广播
        client = self._node_without_routes()
        client.config.node_id = "zone-client"
        client.config.name = "成员"
        client.config.listen = True
        client.config.broadcast = True
        with client._routes_lock:
            client.routes = [dict(p2p, origin="zone-client")]
        client.config.routes = [dict(p2p, origin="zone-client")]
        client.zone_join("zone-pc", host="192.168.1.10", name="服务端")
        self.assertFalse(client.config.listen)
        self.assertFalse(client.config.broadcast)
        self.assertEqual(client.routes, [])

    @staticmethod
    def _put_peer(node, node_id: str, host: str, **extra) -> None:
        beacon = {
            "wl": 1, "id": node_id, "name": node_id, "platform": "Android-17",
            "version": "2.60", "audio_port": 47831, "web_port": 0,
            "broadcast_port": 47832,
        }
        beacon.update(extra)
        node.registry.update(beacon, host)

    def test_zone_output_role_ignores_legacy_channel_mute_and_send_muted(self) -> None:
        """★ 2.59.21：域内出声不能被旧「听广播」静音名单或旧「静音送音」选项压哑。"""
        node = self._node_without_routes()
        node.config.zone_on = True
        node.config.zone_mode = "public"
        node.config.zone_state = 2
        self._put_peer(node, "pub-a", "192.168.1.8", broadcast_port=47832,
                       zone_on=1, zone_mode="public", zone_state=1)
        node.config.channel_muted = ["pub-a"]
        self.assertTrue(node._channel_stream_is_accepted("pub-a"),
                        "同一域成员不能被旧频道静音名单拒收")
        calls = []
        fake_set = lambda name, muted: calls.append((name, bool(muted))) or True
        node.config.send_muted = True
        try:
            with mock.patch.object(node, "simulate", False), \
                    mock.patch.object(node, "default_sink_spec",
                                      return_value={"backend": "wasapi", "device": "耳机测试"}), \
                    mock.patch("audiomixing.audio.backends.wasapi.get_endpoint_mute", return_value=False), \
                    mock.patch("audiomixing.audio.backends.wasapi.set_endpoint_mute", side_effect=fake_set):
                node._apply_send_mute([])
                self.assertEqual(calls, [], "域内出声时旧 send_muted 不能静音本机默认输出")
                node.config.zone_state = 1
                node._apply_send_mute([])
                self.assertEqual(calls, [("耳机测试", True)], "域内激活仍由域角色静音本机输出")
        finally:
            node.simulate = True

    def test_zone_audio_never_leaks_to_non_members(self) -> None:
        node = self._node_without_routes()
        node.config.listen = True
        self._put_peer(node, "radio-peer", "192.168.1.5")
        self._put_peer(node, "zone-srv", "192.168.1.4", zone_on=1, zone_mode="private",
                       zone_server=1, zone_state=1)
        self._put_peer(node, "pub-peer", "192.168.1.8", zone_on=1, zone_mode="public",
                       zone_state=1)
        self.assertTrue(node._channel_stream_is_accepted("radio-peer"),
                        "普通「听广播」照常收普通广播")
        self.assertFalse(node._channel_stream_is_accepted("zone-srv"),
                         "域关闭的设备绝不能听到别人的私域广播")
        self.assertFalse(node._channel_stream_is_accepted("pub-peer"),
                         "域关闭的设备也听不到别人的公域声音")
        # 私域服务端：只发给同一私域成员里当前「出声」(state=2) 的；公域/未开域/激活都不发
        self._put_peer(node, "zone-member", "192.168.1.2", zone_on=1, zone_mode="private",
                       zone_state=2, zone_master=node.node_id)
        self._put_peer(node, "zone-idle", "192.168.1.9", zone_on=1, zone_mode="private",
                       zone_state=1, zone_master=node.node_id)
        self._put_peer(node, "outsider", "192.168.1.3")
        node.zone_set_server(True)
        senders = node.desired_senders()
        targets = {t.node_id for _k, t, _r in senders}
        self.assertIn("zone-member", targets)
        self.assertNotIn("zone-idle", targets, "域内激活设备不实时收声音（点出声后自动恢复）")
        self.assertNotIn("outsider", targets, "私域声音不得发给没开域的设备")
        self.assertNotIn("pub-peer", targets, "私域声音不得发给公域设备")
        self.assertTrue(node._channel_stream_is_accepted("zone-member"))
        self.assertFalse(node._channel_stream_is_accepted("outsider"))
        self.assertFalse(node._channel_stream_is_accepted("pub-peer"))
        # 私域成员侧：只发给服务端与同服务端成员中当前出声的
        client = self._node_without_routes()
        client.config.node_id = "zone-client"
        client.zone_join("zone-srv", host="192.168.1.4", name="服务端", port=50321)
        self._put_peer(client, "zone-srv", "192.168.1.4", zone_on=1, zone_mode="private",
                       zone_server=1, zone_state=2)
        self._put_peer(client, "zone-mate", "192.168.1.6", zone_on=1, zone_mode="private",
                       zone_state=2, zone_master="zone-srv")
        self._put_peer(client, "pub-peer", "192.168.1.8", zone_on=1, zone_mode="public",
                       zone_state=1)
        self._put_peer(client, "outsider", "192.168.1.3")
        targets = {t.node_id for _k, t, _r in client.desired_senders()}
        self.assertEqual(targets, {"zone-srv", "zone-mate"})
        # 公域：打开域的设备自动互通，只发给同样在公域且当前「出声」的设备（广播口 47832）
        pub = self._node_without_routes()
        pub.config.node_id = "zone-pub"
        pub.zone_set_on(True)
        self._put_peer(pub, "pub-a", "192.168.1.8", broadcast_port=47832,
                       zone_on=1, zone_mode="public", zone_state=2)
        self._put_peer(pub, "pub-idle", "192.168.1.7", broadcast_port=47832,
                       zone_on=1, zone_mode="public", zone_state=1)
        self._put_peer(pub, "priv-b", "192.168.1.4", zone_on=1, zone_mode="private",
                       zone_server=1, zone_state=1)
        self._put_peer(pub, "off-c", "192.168.1.3", broadcast_port=47832)
        targets = {t.node_id for _k, t, _r in pub.desired_senders()}
        self.assertEqual(targets, {"pub-a"}, "公域只发给当前出声成员，激活的不吃流量")
        self.assertTrue(pub._channel_stream_is_accepted("pub-a"))
        self.assertFalse(pub._channel_stream_is_accepted("priv-b"))
        self.assertFalse(pub._channel_stream_is_accepted("off-c"))

    def test_zone_source_excludes_own_playback_via_process_loopback(self) -> None:
        from audiomixing.audio.backends.process_loopback import ProcessLoopbackSource
        from audiomixing.engine import ZONE_EXCLUDE_SELECTOR

        node = self._node_without_routes()
        node.simulate = False
        # 测试绝不能调用真实的蓝牙 disconnect_all（会掐断用户正在用的蓝牙连接）。
        node._zone_disconnect_bluetooth = lambda: None
        spec = node._zone_process_loopback_spec()
        if spec is None:
            self.skipTest("本机系统不支持按进程回环（需要 Windows 10 2004+）")
        node.zone_set_server(True)
        self.addCleanup(lambda: node.zone_set_on(False))
        src = node._source_spec_for({"kind": "zone_broadcast"})
        self.assertTrue(src.get("exclude_self"),
                        "私域「设备媒体声」必须用排除本进程树的进程回环，防数字回环")
        self.assertEqual(src.get("kind"), "zone-exclude")
        self.assertEqual(src.get("device"), ZONE_EXCLUDE_SELECTOR)
        node.zone_set_role(1, True)
        with mock.patch.object(node, "_zone_mic_selector", return_value="麦克风 [mic]"):
            merged = node._zone_source_spec()
        self.assertEqual((merged.get("sources") or [None])[0], ZONE_EXCLUDE_SELECTOR)
        self.assertIn("麦克风 [mic]", merged.get("sources") or [])
        ps = ProcessLoopbackSource({"exclude_self": True, "kind": "zone-exclude"})
        self.assertEqual(ps.pid, os.getpid())
        self.assertTrue(ps.exclude_self)

    def _zone_relay_node(self):
        """★ 2026-12-26：域跨网段中继测试节点（公域，USB 与 Wi-Fi 两张本地子网）。"""
        import ipaddress
        node = self._node_without_routes()
        node.config.zone_on = True
        node.config.zone_state = 1
        node.config.zone_server = False
        node.config.zone_master = ""
        node.config.zone_port = 0
        node._zone_relay_subnets = lambda: [
            (ipaddress.ip_network("192.168.0.0/24"), "wireless"),
            (ipaddress.ip_network("192.168.42.0/24"), "usb"),
        ]
        self._put_peer(node, "realme-node", "192.168.42.129",
                       name="真我手机", device_id="dev-realme",
                       zone_on=1, zone_mode="public", zone_state=2,
                       zone_vol=0.8, ext=1)
        self._put_peer(node, "other-node", "192.168.0.137",
                       name="另一台手机", device_id="dev-other",
                       zone_on=1, zone_mode="public", zone_state=2, ext=1)
        return node

    def test_zone_relay_subnet_detection_and_member_list(self) -> None:
        """电脑能看见的跨网段域成员：音频目标判定 + 把成员名单中继给对面设备。"""
        node = self._zone_relay_node()
        realme = node.registry.get("realme-node")
        other = node.registry.get("other-node")
        self.assertTrue(node._zone_peer_needs_relay(realme, other),
                        "USB 网段(192.168.42.x) 与 Wi-Fi 网段(192.168.0.x) 必须判定为需要中继")
        self.assertEqual(node._zone_relay_targets(realme), [("192.168.0.137", 47832)])
        self.assertEqual(node._zone_relay_targets(other), [("192.168.42.129", 47832)])
        # 同一网段的两台设备不需要中继（它们本来就能直连，转发只会重复/回声）
        self._put_peer(node, "other2-node", "192.168.0.138", zone_on=1,
                       zone_mode="public", zone_state=1, ext=1)
        other2 = node.registry.get("other2-node")
        self.assertFalse(node._zone_peer_needs_relay(other, other2))
        self.assertEqual(set(node._zone_relay_targets(other)), {("192.168.42.129", 47832)},
                         "Wi-Fi 手机之间同网段直连，不需要经由电脑转发")
        self.assertNotIn(("192.168.0.138", 47832), node._zone_relay_targets(realme),
                         "域内激活（不出声）的成员不接中继音频，省流量")
        # 名单广播：给两台设备各发一份，里面是它看不见的对面成员
        sent = []
        node._zone_send = lambda body, node_id="", host="", audio_port=0: (
            sent.append((dict(body), node_id, host)) or True)
        node._zone_relay_sent_at = 0.0
        node._zone_relay_tick()
        by_node = {nid: body for body, nid, _h in sent}
        self.assertEqual(set(by_node), {"realme-node", "other-node", "other2-node"})
        realme_list = by_node["realme-node"]["members"]
        self.assertEqual({m["id"] for m in realme_list}, {"other-node", "other2-node"})
        other_list = by_node["other-node"]["members"]
        self.assertEqual([m["id"] for m in other_list], ["realme-node"])
        entry = other_list[0]
        self.assertEqual(entry["name"], "真我手机")
        self.assertEqual(entry["zone_state"], 2)
        self.assertEqual(entry["origin_id"], proto.origin_id_of("dev-realme"))
        self.assertEqual(by_node["other2-node"]["members"][0]["id"], "realme-node")

    def test_zone_relay_forwards_audio_across_subnets_with_origin_and_hop(self) -> None:
        """手机只插 USB 的音频 → 电脑原样转发给 Wi-Fi 手机：保留 originId、hop+1、不同网段才转。"""
        node = self._zone_relay_node()
        sent = []

        class FakeSock:
            def sendto(self, data, target):
                sent.append((data, target))

        node._zone_relay_socket = lambda: FakeSock()
        payload = b"\x01\x02" * 960
        pkt = proto.Packet(type=proto.T_AUDIO, payload=payload, codec=2, seq=77, ssrc=1234,
                           samples=480, ts_ns=9_000_000, origin_id=0)
        node._relay_domain_audio(pkt, ("192.168.42.129", 50000), True)
        self.assertEqual(len(sent), 1)
        data, target = sent[0]
        self.assertEqual(target, ("192.168.0.137", 47832))
        out = proto.decode(data)
        self.assertIsNotNone(out)
        self.assertEqual(out.payload, payload)
        self.assertEqual(out.seq, 77)
        self.assertEqual(out.ssrc, 1234)
        self.assertEqual(out.origin_id, proto.origin_id_of("dev-realme"),
                         "转发包必须带上真实来源 originId，接收端才能按真我手机显示/准入/调音量")
        self.assertEqual(out.hop, 1)
        # 已经是转发过的包（hop>0）不再二次转发，防止环路
        sent.clear()
        node._relay_domain_audio(out, ("192.168.42.129", 50000), True)
        self.assertEqual(sent, [])
        # 点对点口（channel=False）不参与域中继
        sent.clear()
        node._relay_domain_audio(pkt, ("192.168.42.129", 50000), False)
        self.assertEqual(sent, [])

    def test_zone_relay_cmd_forwarded_for_relayed_member(self) -> None:
        """手机在域里点中继出来的真我手机「出声」→ 电脑把 zone_relay_cmd 转给真我。"""
        node = self._zone_relay_node()
        captured = []
        node._zone_send = lambda body, node_id="", host="", audio_port=0: (
            captured.append((dict(body), node_id, host)) or True)
        node._handle_zone_control({
            "_type": "ZONE_RELAY_CMD",
            "_from": "192.168.0.137:17830",
            "_at": time.monotonic(),
            "from": "other-node", "from_name": "另一台手机",
            "req": 101, "to": "realme-node",
            "cmd": {"t": "zone_role", "req": 55, "state": 2},
        })
        self.assertEqual(len(captured), 1)
        inner, nid, host = captured[0]
        self.assertEqual(nid, "realme-node")
        self.assertEqual(host, "192.168.42.129")
        self.assertEqual(inner["t"], "zone_role")
        self.assertEqual(inner["state"], 2)
        self.assertEqual(inner["from"], node.node_id,
                         "以电脑身份转发，目标设备只认识并信任同域内的电脑")
        # 非域成员的指令不转
        captured.clear()
        node._handle_zone_control({
            "_type": "ZONE_RELAY_CMD",
            "_from": "192.168.0.99:17830",
            "_at": time.monotonic() + 0.1,
            "from": "stranger", "to": "realme-node",
            "cmd": {"t": "zone_role", "state": 2},
        })
        self.assertEqual(captured, [])


class Test20261220V253PrivateDomainAndEnvironmentAutomation(unittest.TestCase):
    """★ 2.53：私域开启断开蓝牙；环境自动化 WiFi 触发 + 私域加入/退出。"""

    def _node(self, node_id="pc-owner", name="本机"):
        from audiomixing.config import Config

        cfg = Config()
        cfg.node_id = node_id
        cfg.name = name
        cfg.zone_state = 0
        cfg.zone_server = False
        cfg.zone_master = ""
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.apply_routes = lambda: None
        node.save_config = lambda *a, **k: None
        return node

    @staticmethod
    def _put_zone_server(node, node_id, name, host, **extra):
        beacon = {
            "wl": 1, "id": node_id, "name": name, "platform": "Windows-11",
            "version": "2.54.0", "audio_port": 47831, "web_port": 17800,
            "broadcast_port": 47832, "zone_on": 1, "zone_mode": "private",
            "zone_state": 1, "zone_server": 1,
            "zone_master": "", "zone_mic": 0,
        }
        beacon.update(extra)
        node.registry.update(beacon, host)

    def test_zone_enter_disconnects_bluetooth_and_clears_always(self) -> None:
        from audiomixing import bluetooth as bt

        node = self._node()
        node.simulate = False
        node.receiver.set_zone_port = lambda port: {"ok": True, "port": port, "error": ""}
        node.config.bt_always = ["bt-phone-1"]
        with mock.patch.object(bt, "disconnect_all", return_value={"ok": True, "count": 1}) as m_disc, \
                mock.patch.object(bt, "invalidate_cache") as m_inv, \
                mock.patch.object(bt, "physical_connection_map", return_value={}) as m_phys:
            node.zone_set_server(True)
            self.assertTrue(m_disc.called, "私域开启必须调用蓝牙 disconnect_all")
            self.assertTrue(m_inv.called, "断开后要清蓝牙枚举缓存，卡片立刻显示断开")
            self.assertEqual(node.config.bt_always, [], "私域开启后清空蓝牙常开名单，防止自动重连")
            self.assertTrue(node._zone_in_domain())
            node._bt_link_poll_at = 0.0
            node._bt_reconnect_tick()
            self.assertFalse(m_phys.called, "私域开启期间不能做蓝牙自动重连探测/重启")

    def test_wifi_environment_rules_join_switch_and_leave_private_domain(self) -> None:
        from audiomixing import automation

        node = self._node()
        self._put_zone_server(node, "srv-a", "A房服务端", "192.168.1.10")
        self._put_zone_server(node, "srv-b", "B房服务端", "192.168.1.11")
        raw_rules = [
            {"id": "a", "enabled": True, "kind": "environment", "trigger": "wifi_connected",
             "wifi_ssid": "HomeA", "steps": [
                 {"mode": "zone", "op": "zone_join", "device": "srv-a", "device_name": "A房服务端"}]},
            {"id": "b", "enabled": True, "kind": "environment", "trigger": "wifi_connected",
             "wifi_ssid": "HomeB", "steps": [
                 {"mode": "zone", "op": "zone_join", "device": "srv-b", "device_name": "B房服务端"}]},
            {"id": "leave", "enabled": True, "kind": "environment", "trigger": "wifi_disconnected",
             "wifi_ssid": "HomeA", "steps": [{"mode": "zone", "op": "zone_leave"}]},
        ]
        rules = node.validate_automation_targets(raw_rules)
        self.assertEqual(rules[0]["kind"], "environment")
        self.assertEqual(rules[0]["trigger"], "wifi_connected")
        self.assertEqual(rules[0]["wifi_ssid"], "HomeA")
        self.assertEqual(rules[0]["steps"][0]["mode"], "zone")
        self.assertEqual(rules[0]["steps"][0]["device"], "srv-a")
        self.assertIn("HomeA", automation.describe_rule(rules[0]))
        node.config.automations = rules
        # 当前 WiFi = HomeA → 自动加入 A 私域
        node._wifi_ssid_provider = lambda: "HomeA"
        node._env_wifi_last = None
        node._env_wifi_poll_at = 0.0
        node._environment_tick()
        self.assertEqual(node.config.zone_master, "srv-a")
        self.assertTrue(node.zone_status()["in_domain"])
        # 断开 HomeA → 规则触发退出私域，回到公域（域仍打开）
        node._wifi_ssid_provider = lambda: ""
        node._env_wifi_poll_at = 0.0
        node._environment_tick()
        self.assertEqual(node.config.zone_master, "")
        self.assertEqual(node.zone_status()["mode"], "public", "退出私域后回到公域")
        self.assertTrue(node.zone_status()["in_domain"])
        # 连接到 HomeB → 自动加入 B 私域
        node._wifi_ssid_provider = lambda: "HomeB"
        node._env_wifi_poll_at = 0.0
        node._environment_tick()
        self.assertEqual(node.config.zone_master, "srv-b")
        self.assertEqual(node.zone_status()["mode"], "private")
        self.assertTrue(node.zone_status()["in_domain"])
        # 其它 WiFi 不匹配任何规则：域保持默认关闭（完全隐身）
        node2 = self._node()
        self._put_zone_server(node2, "srv-a", "A房服务端", "192.168.1.10")
        node2.config.automations = node2.validate_automation_targets([raw_rules[0]])
        node2._wifi_ssid_provider = lambda: "OtherWiFi"
        node2._env_wifi_last = None
        node2._env_wifi_poll_at = 0.0
        node2._environment_tick()
        self.assertEqual(node2.config.zone_master, "")
        self.assertFalse(node2.config.zone_on, "没匹配规则时域一直关闭、不被加入")
        self.assertFalse(node2.zone_status()["in_domain"])

    def test_wifi_environment_rule_validation_and_choices(self) -> None:
        from audiomixing import automation

        with self.assertRaises(ValueError):
            automation.normalize_rules([{
                "kind": "environment", "trigger": "wifi_connected",
                "steps": [{"mode": "zone", "op": "zone_leave"}],
            }], strict=True)
        ch = automation.choices()
        modes = {m["value"] for m in ch["modes"]}
        self.assertIn("zone", modes)
        self.assertIn("wifi_connected", {t["value"] for t in ch["env_triggers"]})
        # 只给了 zone_join 没选服务端必须拒绝
        with self.assertRaises(ValueError):
            automation.normalize_rules([{
                "kind": "environment", "trigger": "wifi_connected", "wifi_ssid": "HomeA",
                "steps": [{"mode": "zone", "op": "zone_join"}],
            }], strict=True)

    def test_to_phone_rule_maps_pc_automation_to_phone_subset(self) -> None:
        """★ 2.54.17：电脑编辑好的自动化复制给手机时，只保留手机能执行的触发/步骤。"""
        from audiomixing import automation

        rule = automation.normalize_rules([{
            "kind": "environment", "trigger": "wifi_connected", "wifi_ssid": "HomeA",
            "name": "回家",
            "steps": [
                {"mode": "p2p", "op": "p2p_send_on", "device": "phone-1", "device_name": "我的手机"},
                {"mode": "broadcast", "op": "broadcast_listen_on"},
                {"mode": "zone", "op": "zone_public_on"},
                {"mode": "zone", "op": "zone_output_on"},
                {"mode": "zone", "op": "zone_request_join", "device": "self-pc", "device_name": "本机"},
                {"mode": "zone", "op": "zone_join", "device": "srv-a", "device_name": "A房服务端"},
                {"mode": "theme", "op": "theme_set", "theme_color": "blue"},
                {"mode": "multi", "op": "multi_on",
                 "lines": [{"device": "耳机", "source_kind": "desktop"}]},
            ],
        }])[0]
        phone = automation.to_phone_rule(rule)
        self.assertIsNotNone(phone)
        self.assertEqual(phone["trigger"], "wifi_connected")
        self.assertEqual(phone["wifi_ssid"], "HomeA")
        # ★ 2.54.33：公域/出声/请求加入私域正确映射；电脑「加入私域」不再错映射成手机开公域
        self.assertEqual([(s["op"], s["mode"]) for s in phone["steps"]], [
            ("p2p_send_on", "p2p"), ("listen_broadcast_on", "broadcast"),
            ("zone_on", "zone"), ("zone_output_on", "zone"),
            ("zone_request_join", "zone"),
        ])
        self.assertEqual(phone["steps"][0]["device"], "phone-1")
        self.assertEqual(phone["steps"][4]["device"], "self-pc")
        self.assertEqual(phone["steps"][4]["device_name"], "本机")
        # 按键自动化（快捷键）手机没有，不能导出
        key_rule = automation.normalize_rules([{
            "kind": "key", "trigger": "shortcut1",
            "steps": [{"mode": "p2p", "op": "p2p_send_on", "device": "phone-1", "device_name": "手机"}],
        }])[0]
        self.assertIsNone(automation.to_phone_rule(key_rule))
        # 只有手机不支持的步骤 → None
        only_bt = automation.normalize_rules([{
            "kind": "environment", "trigger": "startup",
            "steps": [{"mode": "bt", "op": "bt_connect", "device": "耳机", "device_name": "耳机"}],
        }])[0]
        self.assertIsNone(automation.to_phone_rule(only_bt))

    def test_monitor_hides_point_to_point_when_zone_active(self) -> None:
        """★ 2.54.17（用户第 9 条）：开启域后监控不再显示旧的“点对点”路由行。"""
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        node.config.zone_on = True
        node.config.zone_state = 2
        node.config.routes = [{
            "id": "old-p2p", "from": ["peer-x"], "to": ["self"],
            "gain": 1.0, "codec": "pcm_s16",
        }]
        mon = AudioMixingApi(node).monitor()
        self.assertTrue(node._zone_active())
        self.assertFalse([f for f in mon["flows"] if f.get("channel") == "点对点"],
                         "域开启时监控只显示域/时钟等，不应再出现点对点")

    def test_zone_join_validation_rejects_offline_or_non_server(self) -> None:
        node = self._node()
        # 只有普通设备（非私域服务端）→ 不能保存 zone_join
        beacon = {"wl": 1, "id": "plain", "name": "普通设备", "platform": "Windows-11",
                  "version": "2.54.0", "audio_port": 47831, "web_port": 17800,
                  "broadcast_port": 47832, "zone_on": 1, "zone_mode": "public",
                  "zone_state": 1, "zone_server": 0}
        node.registry.update(beacon, "192.168.1.50")
        with self.assertRaises(ValueError):
            node.validate_automation_targets([{
                "kind": "environment", "trigger": "wifi_connected", "wifi_ssid": "HomeA",
                "steps": [{"mode": "zone", "op": "zone_join", "device": "plain", "device_name": "普通设备"}],
            }])

    # ── ★ 2.54：蓝牙重启卡顿修复 + 域（公域/私域/端口/隐身） ──

    @staticmethod
    def _bt_map(connected: bool):
        return {"5CA06CCA0A6E": {"mac": "5CA06CCA0A6E", "name": "手机A",
                                 "address": "5C:A0:6C:CA:0A:6E", "connected": connected}}

    def test_bt_runtime_reset_stops_meter_and_arms_guard(self) -> None:
        node = self._node()
        calls = []
        node._stop_a2dp_meter = lambda: calls.append("stop-meter")
        node.bt_runtime_reset("dev-A", guard_s=30.0)
        self.assertIn("stop-meter", calls, "重启/打开前必须停掉旧 A2DP 峰值表")
        self.assertGreater(node._bt_link_guard.get("dev-A", 0.0), time.monotonic())
        node.bt_runtime_reset("dev-A")
        self.assertNotIn("dev-A", node._bt_link_guard)
        self.assertNotIn("dev-A", node._bt_link_seen)

    def test_own_open_within_guard_does_not_auto_restart(self) -> None:
        from audiomixing import bluetooth as bt

        node = self._node()
        node.config.bt_always = ["dev-A"]
        calls = []
        node._spawn_bt_auto_restart = (
            lambda did, shown, action="reconnect": calls.append((did, shown, action)))
        base = time.monotonic()
        node.bt_runtime_reset("dev-A", guard_s=30.0)
        with mock.patch.object(bt, "physical_connection_map", return_value=self._bt_map(True)), \
                mock.patch.object(bt, "device_physical_state", side_effect=[False, True]), \
                mock.patch.object(node, "_bt_card_names", return_value={"dev-A": "手机A"}):
            node._bt_reconnect_tick(now=base + 1.0)
            node._bt_reconnect_tick(now=base + 2.0)
        self.assertEqual(calls, [], "本程序自己打开/重启拉起的连接，绝不能当成手机重连再拆一次")
        self.assertTrue(node._bt_link_seen["dev-A"]["connected"])
        # 保护窗过后手机真的离开再回来 → 正常自动重启
        with node._bt_link_lock:
            node._bt_link_guard["dev-A"] = base - 1.0
            node._bt_link_seen["dev-A"]["connected"] = True
        with mock.patch.object(bt, "physical_connection_map", return_value=self._bt_map(True)), \
                mock.patch.object(bt, "device_physical_state", side_effect=[False, True]), \
                mock.patch.object(node, "_bt_card_names", return_value={"dev-A": "手机A"}):
            node._bt_reconnect_tick(now=base + 10.0)
            node._bt_reconnect_tick(now=base + 12.0)
        self.assertEqual(calls, [("dev-A", "手机A", "reconnect")])

    def test_restart_waits_for_link_release_between_off_and_on(self) -> None:
        from types import SimpleNamespace

        from audiomixing import bluetooth as bt
        from audiomixing import webui

        node = SimpleNamespace(config=SimpleNamespace(bt_always=["dev-A"], save=lambda strict=False: None),
                               reset_calls=[])
        node.bt_runtime_reset = lambda did="", guard_s=0.0: node.reset_calls.append((did, guard_s))
        api = webui.AudioMixingApi.__new__(webui.AudioMixingApi)
        api.node = node
        events: list[str] = []
        with mock.patch.object(bt, "always_off",
                               side_effect=lambda did: (events.append("off"),
                                                        {"ok": True, "state": "off"})[1]), \
                mock.patch.object(bt, "wait_link_released",
                                  side_effect=lambda did, **k: (events.append("wait"),
                                                                {"ok": True, "released": True,
                                                                 "waited_s": 1.0})[1]), \
                mock.patch.object(bt, "always_on",
                                  side_effect=lambda did: (events.append("on"),
                                                           {"ok": True,
                                                            "state": "always:ready:Closed"})[1]):
            result = api.bluetooth_always({"id": "dev-A", "restart": True})
        self.assertEqual(events, ["off", "wait", "on"],
                         "重启必须等旧蓝牙链路释放再重新挂（对齐「关闭再打开」）")
        self.assertTrue(result.get("restarted"))
        self.assertIn(("dev-A", 30.0), node.reset_calls)

    def test_wait_link_released_polls_physical_state(self) -> None:
        from audiomixing import bluetooth as bt

        seq = [True, True, False]
        sleeps: list[float] = []
        with mock.patch.object(bt, "physical_connection_map", return_value={"MAC": {"connected": True}}), \
                mock.patch.object(bt, "device_physical_state",
                                  side_effect=lambda *a, **k: seq.pop(0) if seq else False), \
                mock.patch.object(bt.time, "sleep", side_effect=lambda s: sleeps.append(s)):
            res = bt.wait_link_released("dev", timeout_s=5.0, poll_s=0.1, settle_s=0.9)
        self.assertTrue(res["ok"])
        self.assertTrue(res["released"])
        self.assertEqual(sleeps.count(0.1), 2, "链路还连着时要继续轮询")
        self.assertIn(0.9, sleeps, "释放后再等 settle")
        sleeps.clear()
        with mock.patch.object(bt, "physical_connection_map", return_value={}), \
                mock.patch.object(bt.time, "sleep", side_effect=lambda s: sleeps.append(s)):
            res = bt.wait_link_released("dev-x", timeout_s=5.0, poll_s=0.1, settle_s=0.5)
        self.assertTrue(res["released"], "拿不到物理状态时直接按已释放处理")
        self.assertEqual(sleeps, [0.5])

    def test_public_domain_auto_join_and_members_list(self) -> None:
        node = self._node()
        peers = [
            {"wl": 1, "id": "pub1", "name": "公域手机", "platform": "Android-16",
             "version": "2.62", "audio_port": 47831, "web_port": 0,
             "broadcast_port": 47832, "zone_on": 1, "zone_mode": "public",
             "zone_state": 1, "zone_mic": 0, "zone_server": 0, "zone_master": ""},
            {"wl": 1, "id": "priv1", "name": "私域主机", "platform": "Windows-11",
             "version": "2.54.0", "audio_port": 47831, "web_port": 0,
             "broadcast_port": 47832, "zone_on": 1, "zone_mode": "private",
             "zone_state": 1, "zone_server": 1, "zone_master": ""},
            {"wl": 1, "id": "off1", "name": "没开域", "platform": "Android-16",
             "version": "2.62", "audio_port": 47831, "web_port": 0,
             "broadcast_port": 47832},
        ]
        for idx, beacon in enumerate(peers):
            node.registry.update(beacon, "192.168.1.%d" % (10 + idx))
        node.zone_set_on(True)
        st = node.zone_status()
        self.assertEqual(st["mode"], "public")
        self.assertTrue(st["on"])
        self.assertEqual([m["node_id"] for m in st["public_members"]], ["pub1"])
        self.assertEqual([y["node_id"] for y in st["yellow"]], [])
        self.assertEqual(st["red"], [])          # ★ 2.75：未加入的其它私域不可见
        self.assertEqual([p["node_id"] for p in st["peers"]], ["pub1"])
        self.assertNotIn("off1", [p["node_id"] for p in st["peers"]],
                         "没打开域的设备不被标记、不出现在域列表")
        self.assertTrue(node._channel_stream_is_accepted("pub1"))
        self.assertFalse(node._channel_stream_is_accepted("priv1"))
        self.assertFalse(node._channel_stream_is_accepted("off1"))
        # 打开私域服务端 → 离开公域，声音切到专用端口
        node.zone_set_server(True)
        st = node.zone_status()
        self.assertEqual(st["mode"], "private")
        self.assertEqual(st["public_members"], [])
        # 关闭私域服务端 → 回公域，公域成员重新可见
        node.zone_set_server(False)
        st = node.zone_status()
        self.assertEqual(st["mode"], "public")
        self.assertEqual([m["node_id"] for m in st["public_members"]], ["pub1"])

    def test_private_domain_port_manual_random_and_switch(self) -> None:
        node = self._node()
        node._zone_disconnect_bluetooth = lambda: None
        node.simulate = False
        binds: list[int] = []

        class FakeRecv:
            zone_port = 0
            _zone_sock = None

            def set_zone_port(self, p):
                binds.append(int(p))
                self.zone_port = int(p)
                self._zone_sock = object() if p else None
                return {"ok": True, "port": int(p), "error": ""}

        node.receiver = FakeRecv()
        node.zone_set_server(True)
        p1 = node.config.zone_port
        self.assertTrue(49152 <= p1 <= 65534, "默认每次随机高位端口")
        self.assertEqual(binds[-1], p1)
        node.zone_set_port(52222)
        self.assertEqual(node.config.zone_port, 52222)
        self.assertEqual(node.config.zone_port_pref, 52222)
        self.assertEqual(binds[-1], 52222)
        node.zone_set_port(0)
        self.assertEqual(node.config.zone_port_pref, 0, "留空=恢复随机")
        self.assertTrue(49152 <= node.config.zone_port <= 65534)
        for bad in (80, 9, 70000):
            with self.assertRaises(ValueError):
                node.zone_set_port(bad)
        client = self._node()
        with self.assertRaises(ValueError):
            client.zone_set_port(52222)
        node.zone_set_server(False)
        self.assertEqual(node.config.zone_port, 0)
        self.assertEqual(binds[-1], 0, "关闭私域服务端要关闭专用端口")
        self.assertEqual(node.zone_status()["mode"], "public")

    def test_receiver_set_zone_port_binds_and_clears(self) -> None:
        from audiomixing.net.rtpaudio import Receiver

        r = Receiver("n", free_udp_port(), broadcast_port=free_udp_port())
        zp = free_udp_port()
        try:
            res = r.set_zone_port(zp)
            self.assertTrue(res["ok"], res)
            self.assertEqual(r.zone_port, zp)
            self.assertIsNotNone(r._zone_sock)
            self.assertIn("zone_port", r.stats())
            self.assertFalse(r.set_zone_port(r.port)["ok"], "不能和点对点口冲突")
            self.assertTrue(r.set_zone_port(0)["ok"])
            self.assertEqual(r.zone_port, 0)
            self.assertIsNone(r._zone_sock)
        finally:
            r.set_zone_port(0)


class Test20261222V276CaptureZoneAndSystemSound(unittest.TestCase):
    """★ 2.76：声音总控补采音/麦克风 + 域双向虚拟节点；广播页系统声音合并单卡。"""

    def test_virtual_bus_fanout_independent_readers(self) -> None:
        from audiomixing.audio.bus import BLOCK_FRAMES, VirtualBus

        bus = VirtualBus("t")
        r1 = bus.subscribe("r1")
        r2 = bus.subscribe("r2")
        first_block = array("f", [0.25]) * (BLOCK_FRAMES * CHANNELS)
        second_block = array("f", [0.5]) * (BLOCK_FRAMES * CHANNELS)
        bus.publish(first_block)
        bus.publish(second_block)
        r1.start()
        got1 = r1.read()
        got2 = r1.read()
        self.assertEqual(len(got1), len(first_block))
        self.assertAlmostEqual(got1[0], 0.25)
        self.assertAlmostEqual(got2[0], 0.5)
        r1.stop()
        self.assertIsNone(r1.read(), "停掉的读取者不再交数据")
        self.assertEqual(bus.stats()["readers"], 1)
        r2.start()
        self.assertAlmostEqual(r2.read()[0], 0.25, "另一个读取者仍有自己的一份")
        r2.stop()
        # 引擎混音出来的是 numpy (frames, channels)，总线必须也能直接接收并展平。
        r3 = bus.subscribe("r3")
        bus.publish(np.full((BLOCK_FRAMES, CHANNELS), 0.125, dtype=np.float32))
        r3.start()
        flat = r3.read()
        r3.stop()
        self.assertEqual(len(flat), len(first_block))
        self.assertAlmostEqual(flat[0], 0.125)
        self.assertAlmostEqual(flat[-1], 0.125)
        # MultiOut 多音源混音会把这路虚拟读取器交给 MixReader（要求 drain_nowait）。
        r4 = bus.subscribe("r4")
        bus.publish(first_block)
        drained = r4.drain_nowait()
        self.assertEqual(len(drained), len(first_block))
        self.assertAlmostEqual(drained[0], 0.25)
        self.assertEqual(len(r4.drain_nowait()), 0)
        r4.stop()
        # 多音源（如桌面 + 域接收）走真实 MixReader：虚拟读取器必须能被它混音。
        from audiomixing.audio.capture import MixReader

        r5 = bus.subscribe("r5")
        mix = MixReader([r5], name="mix-test")
        bus.publish(first_block)
        mix.start()
        mixed = mix.read()
        mix.stop()
        self.assertEqual(len(mixed), 480 * CHANNELS)
        self.assertAlmostEqual(mixed[0], 0.25)

    def _multi_env(self):
        class _Cap:
            error = ""
            blocks_read = 1

        class _Reader:
            def __init__(self, spec) -> None:
                self.spec = dict(spec)
                self.capture = _Cap()
                self.name = str(spec.get("device") or spec.get("name") or "src")

            @property
            def endpoint_name(self) -> str:
                return self.name

            def start(self) -> None:
                pass

            def read(self):
                return array("f")

            def stop(self) -> None:
                pass

        class _Hub:
            def __init__(self) -> None:
                self.specs: list[dict] = []

            def reader(self, spec, name=""):
                self.specs.append(dict(spec))
                return _Reader(spec)

        class _Sink:
            def start(self) -> None:
                pass

            def write(self, block) -> int:
                return len(block) // CHANNELS

            def stop(self) -> None:
                pass

        class _Loop:
            def __init__(self, source=None, sink=None, **kw) -> None:
                self.source = source
                self.sink = sink
                self.pre_roll_ms = 0.0

            def start(self) -> None:
                pass

            def set_gain(self, value) -> None:
                pass

            def is_alive(self) -> bool:
                return True

        return _Hub(), _Sink, _Loop

    def test_multiout_opens_mic_with_injected_spec_and_zone_source(self) -> None:
        from audiomixing.audio.multiout import MultiOut, normalize_sources

        hub, _Sink, _Loop = self._multi_env()
        mic = {"kind": "mic", "device": "麦克风 A", "name": "Mic A",
               "_spec": {"backend": "wasapi", "device": "麦克风 A", "loopback": False}}
        norm = normalize_sources({"sources": [
            mic, {"kind": "mic", "device": "麦克风 A"}, {"kind": "zone"}, {"kind": "zone"}]})
        self.assertEqual([x["kind"] for x in norm], ["mic", "zone"],
                         "麦克风与域行按 kind 去重")
        self.assertEqual(norm[0].get("_spec"), mic["_spec"],
                         "引擎注入的采集 spec 不能在归一化时丢掉")
        zone_readers: list[str] = []
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        return_value=_Sink()), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop):
            out = MultiOut(hub)
            out.zone_source_reader = lambda: (zone_readers.append("r") or object())
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "耳机 B", "gain": 1.0, "delay_ms": 0,
                            "sources": [mic, {"kind": "zone"}]}])
            stats = out.stats()
        self.assertEqual(zone_readers, ["r"], "域接收音源必须订阅域接收总线")
        self.assertEqual(hub.specs[0]["device"], "麦克风 A")
        self.assertFalse(hub.specs[0]["loopback"], "麦克风必须按采集方向打开")
        dev = stats["devices"][0]
        self.assertEqual(dev["source_kind"], "mix")
        self.assertEqual(dev["source_count"], 2)
        self.assertEqual([s["kind"] for s in dev["sources"]], ["mic", "zone"])
        self.assertEqual(dev["fallback"], "")

    def test_multiout_zone_output_publishes_to_virtual_bus(self) -> None:
        from audiomixing.audio.multiout import MultiOut, _ZoneSink

        hub, _Sink, _Loop = self._multi_env()
        published: list = []
        sink = _ZoneSink(published.append)
        sink.start()
        frames = sink.write(array("f", [0.25]) * (480 * CHANNELS))
        self.assertEqual(frames, 480)
        self.assertEqual(len(published), 1)
        self.assertEqual(sink.describe()["device"], "@zone")
        sink.stop()
        self.assertEqual(sink.write(array("f", [0.25]) * (480 * CHANNELS)), 0)
        with mock.patch("audiomixing.audio.multiout.audio_base.open_sink",
                        side_effect=AssertionError("虚拟域输出不该打开真实声卡")), \
                mock.patch("audiomixing.audio.multiout.LocalLoop", _Loop):
            out = MultiOut(hub)
            out.zone_sink_publisher = published.append
            out.configure({"backend": "wasapi", "device": "扬声器", "loopback": True},
                          [{"device": "@zone", "gain": 1.0, "delay_ms": 0,
                            "sources": [{"kind": "desktop"}]}])
            stats = out.stats()
        dev = stats["devices"][0]
        self.assertEqual(dev["name"], "@zone")
        self.assertTrue(dev["running"])
        self.assertEqual(dev["source_kind"], "desktop")

    def test_multiout_retries_failed_device_after_cooldown(self) -> None:
        from audiomixing.audio import multiout as mo

        hub, _Sink, _Loop = self._multi_env()
        calls = []

        def open_sink(spec):
            calls.append(dict(spec))
            if len(calls) == 1:
                raise OSError("设备忙")
            return _Sink()

        spec = {"backend": "wasapi", "device": "扬声器", "loopback": True}
        devices = [{"device": "耳机 B", "gain": 1.0, "delay_ms": 0,
                    "sources": [{"kind": "desktop"}]}]
        with mock.patch.object(mo.audio_base, "open_sink", side_effect=open_sink), \
                mock.patch.object(mo, "LocalLoop", _Loop):
            out = mo.MultiOut(hub)
            out.configure(spec, devices)
            first = out.stats()["devices"][0]
            self.assertFalse(first["running"], "第一次打开失败")
            self.assertTrue(first["error"])
            out._devices["耳机 B"].next_retry_at = 0.0
            out.configure(spec, devices)
            second = out.stats()["devices"][0]
            self.assertTrue(second["running"], "冷却后应自动重新打开失败的一路")
            self.assertEqual(len(calls), 2)
            out.stop()

    def _bare_node(self):
        from audiomixing.config import Config

        cfg = Config()
        cfg.node_id = "pc-v276"
        cfg.name = "本机"
        cfg.zone_on = True
        cfg.zone_state = 2
        cfg.zone_server = False
        cfg.zone_master = ""
        cfg.channel_sources = []
        cfg.broadcast_excluded = []
        cfg.multi_out_devices = []
        node = AudioMixingNode.__new__(AudioMixingNode)
        node.config = cfg
        node.simulate = True
        node.devices = []
        node._notes = []
        node.note = lambda text: node._notes.append(str(text))
        node.save_config = lambda *a, **k: None
        return node

    def test_zone_virtual_source_and_output_in_engine(self) -> None:
        node = self._bare_node()
        self.assertTrue(node._zone_active())
        self.assertFalse(node._zone_listen_muted(),
                         "没把域接收接进声音总控时，出声角色照常由默认端播放")
        node.config.multi_out_devices = [
            {"device": "@zone", "gain": 1.0, "delay_ms": 0, "sources": [{"kind": "zone"}]}]
        self.assertFalse(node._zone_listen_muted(),
                         "@zone 是送声入域输出，域接收不能经它回环；不能因此静音默认域播放端")
        src = node._source_spec_for({"kind": "zone_broadcast"})
        self.assertEqual(src.get("backend"), "zone_bus")
        self.assertEqual(src.get("device"), "@zone")
        node.config.multi_out_devices = [
            {"device": "耳机 B", "gain": 1.0, "delay_ms": 0, "sources": [{"kind": "zone"}]}]
        self.assertFalse(node._zone_listen_muted(),
                         "声音总控的域接收输出路线路没运行时不能静音默认端（否则两边都没声）")
        from types import SimpleNamespace
        node.multi_out = SimpleNamespace(stats=lambda: {"devices": [
            {"name": "耳机 B", "device": "耳机 B", "running": False,
             "sources": [{"kind": "zone"}]}]})
        self.assertFalse(node._zone_listen_muted(), "输出路线路打开失败时回落默认域播放端")
        node.multi_out = SimpleNamespace(stats=lambda: {"devices": [
            {"name": "耳机 B", "device": "耳机 B", "running": True,
             "sources": [{"kind": "zone"}]}]})
        self.assertTrue(node._zone_listen_muted(), "运行中的域接收输出路线路存在时默认端才静音")
        node.config.multi_out_devices = []
        self.assertFalse(node._zone_listen_muted())

    def test_system_sound_token_resolves_to_default_loopback(self) -> None:
        node = self._bare_node()
        loop_name = "扬声器 (默认) [loopback]"
        node._default_loopback_name = lambda: loop_name
        node._default_render_name = lambda: "扬声器 (默认)"
        node.default_source_spec = lambda: {"backend": "wasapi", "device": loop_name,
                                            "loopback": True}
        node._resolve_device_name = lambda selector, detail=None: selector
        node._selector_is_loopback = lambda selector: True
        self.assertTrue(node._is_system_sound_token("@system"))
        self.assertTrue(node._is_system_sound_token("系统声音"))
        spec = node._single_source_spec("@system")
        self.assertEqual(spec["device"], loop_name)
        self.assertTrue(spec["loopback"])
        self.assertEqual(node._resolve_channel_selectors(["@system", "麦克风 A"]),
                         [loop_name, "麦克风 A"])
        node.config.channel_sources = ["@system"]
        bspec = node._source_spec_for({"kind": "broadcast"})
        self.assertEqual(bspec["sources"], [loop_name])
        self.assertEqual(bspec["device"], loop_name)
        # 本机监听/反馈保护路径也要把 @system 解析成真实回环设备名
        node._local_capture_names = lambda: set()
        node.default_sink_spec = lambda: {"backend": "wasapi", "device": "扬声器 (默认)"}
        with mock.patch("audiomixing.engine.audio_base.spec_for_selector",
                        side_effect=lambda base, sel: dict(base, device=sel, backend="wasapi")):
            channel_spec, _sink_spec, key = node._local_loop_spec()
        self.assertEqual(channel_spec["device"], loop_name)
        self.assertEqual(key[0], (loop_name,))

    def test_parse_multi_out_devices_keeps_mic_and_zone(self) -> None:
        from audiomixing.webui import parse_multi_out_devices

        got = parse_multi_out_devices([
            {"device": "耳机 B", "gain": 0.8, "delay_ms": 20, "sources": [
                {"kind": "desktop"},
                {"kind": "app", "pid": 12, "name": "QQ音乐"},
                {"kind": "mic", "device": "麦克风 A", "name": "麦克风 A"},
                {"kind": "zone"},
                {"kind": "bogus"}]},
            {"device": "@zone", "sources": [{"kind": "mic", "name": "麦克风 B"}]},
            {"device": "", "sources": []},
            {"device": "耳机 C", "app_pid": 99, "app_name": "旧版 App"},
        ])
        self.assertEqual(len(got), 3)
        self.assertEqual(got[0]["gain"], 0.8)
        self.assertEqual(got[0]["delay_ms"], 20)
        self.assertEqual([s["kind"] for s in got[0]["sources"]],
                         ["desktop", "app", "mic", "zone"])
        self.assertEqual(got[1]["device"], "@zone")
        self.assertEqual(got[1]["sources"][0],
                         {"kind": "mic", "device": "麦克风 B", "name": "麦克风 B"})
        self.assertEqual(got[2]["app_pid"], 99)
        self.assertEqual(got[2]["app_name"], "旧版 App")

    def test_http_multiout_lists_mics_and_accepts_mic_zone_sources(self) -> None:
        from audiomixing import webui
        from audiomixing.config import Config

        cfg = Config()
        cfg.node_id = "pc-http-276"
        cfg.name = "本机"
        node = AudioMixingNode(cfg, audio_port=_free_tcp_port(),
                               discovery_port=_free_tcp_port(), simulate=True)
        captured: list[tuple[list, bool]] = []
        node.set_multi_out = lambda devices, gain_only=False: captured.append((devices, gain_only))
        devices = [
            audio_base.AudioDevice("mic-1", "麦克风 A", audio_base.KIND_SOURCE, "wasapi",
                                   "capture", is_default=False),
            audio_base.AudioDevice("loop-1", "扬声器 A [loopback]", audio_base.KIND_SOURCE, "wasapi",
                                   "loopback", is_default=True),
            audio_base.AudioDevice("snk-1", "扬声器 A", audio_base.KIND_SINK, "wasapi",
                                   "render", is_default=True),
            audio_base.AudioDevice("mic-bt", "麦克风 (手机 A2DP SNK)", audio_base.KIND_SOURCE,
                                   "wasapi", "capture", is_default=False),
        ]
        ui = None
        try:
            with mock.patch.object(audio_base, "list_all_devices", return_value=devices), \
                    mock.patch("audiomixing.audio.apps.list_audio_apps",
                               return_value={"supported": False, "reason": "", "apps": []}):
                ui = webui.WebUI(node, host="127.0.0.1", port=_free_tcp_pair())
                port = ui.start()
                base = "http://127.0.0.1:%d" % port
                with urllib.request.urlopen(base + "/api/multiout?refresh=1", timeout=6) as r:
                    got = json.loads(r.read().decode("utf-8"))
                mic_names = [m["name"] for m in got.get("mics") or []]
                self.assertEqual(mic_names, ["麦克风 A", "麦克风 (手机 A2DP SNK)"],
                                 "采音组只列麦克风/采集端点，不再把每个回调端点混进来")
                self.assertIn("扬声器 A", got.get("passthrough") or "")
                payload = {"devices": [
                    {"device": "耳机 B", "gain": 1.0, "delay_ms": 0, "sources": [
                        {"kind": "mic", "device": "麦克风 A", "name": "麦克风 A"},
                        {"kind": "zone"}]},
                    {"device": "@zone", "gain": 1.0, "delay_ms": 0,
                     "sources": [{"kind": "desktop"}]},
                ]}
                req = urllib.request.Request(
                    base + "/api/multiout", data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=6) as r:
                    self.assertEqual(r.status, 200)
            self.assertEqual(len(captured), 1)
            sent = captured[0][0]
            self.assertEqual([d["device"] for d in sent], ["耳机 B", "@zone"])
            self.assertEqual([s["kind"] for s in sent[0]["sources"]], ["mic", "zone"])
            self.assertEqual(sent[0]["sources"][0]["device"], "麦克风 A")
            self.assertEqual(sent[1]["sources"], [{"kind": "desktop"}])
        finally:
            if ui is not None:
                try:
                    ui.stop()
                except Exception:
                    pass
            try:
                node.stop()
            except Exception:
                pass


class TestHighLoadAudioScheduling(unittest.TestCase):
    """★ 2.54.20：电脑高负载下域声音发"电音"——音频线程调度 + 发送时间戳回归。"""

    def test_rtprio_boost_returns_supported_mode(self) -> None:
        from audiomixing.audio.rtprio import boost_current_thread, ensure_timer_resolution

        ensure_timer_resolution()
        got = boost_current_thread("Audio")
        self.assertIn(got, ("mmcss", "highest", "none"))
        if sys.platform == "win32":
            self.assertNotEqual(got, "none", "Windows 上至少应能退到 HIGHEST 优先级")

    def test_send_chunk_uses_explicit_timestamp(self) -> None:
        import socket

        port = free_udp_port()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.settimeout(3.0)

        class _Idle:
            name = "idle"
            sample_rate = SAMPLE_RATE
            channels = CHANNELS

            def start(self):
                pass

            def read(self):
                time.sleep(0.05)
                return []

            def stop(self):
                pass

        session = SenderSession(_Idle(), "127.0.0.1", port, codec=proto.CODEC_PCM_S16)
        session.start()
        try:
            time.sleep(0.02)
            want_ts = 123456789012345
            session._send_chunk(array("f", [0.0] * (480 * CHANNELS)), ts_ns=want_ts)
            data, _addr = sock.recvfrom(4096)
        finally:
            session.stop()
            sock.close()
        pkt = proto.decode(data)
        self.assertIsNotNone(pkt)
        self.assertEqual(pkt.ts_ns, want_ts)

    def test_sender_stamps_planned_cadence_not_burst_time(self) -> None:
        """线程晚醒补发时，包时间戳仍按 10ms 计划节拍递增（不能挤成同一时刻）。"""
        import socket

        port = free_udp_port()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.settimeout(3.0)
        session = SenderSession(ToneSource(440.0, 4, pace=0.0), "127.0.0.1", port,
                                codec=proto.CODEC_PCM_S16)
        session.start()
        stamps: list[int] = []
        try:
            end = time.time() + 1.5
            while time.time() < end and len(stamps) < 4:
                try:
                    data, _addr = sock.recvfrom(4096)
                except socket.timeout:
                    break
                pkt = proto.decode(data)
                if pkt is not None and pkt.type == proto.T_AUDIO:
                    stamps.append(pkt.ts_ns)
        finally:
            session.stop()
            sock.close()
        self.assertGreaterEqual(len(stamps), 3, "至少应收到 3 包：%s" % stamps)
        deltas = [b - a for a, b in zip(stamps, stamps[1:])]
        for d in deltas:
            self.assertGreaterEqual(d, 9_000_000, "相邻包时间戳应保持约 10ms 节拍：%s" % deltas)
            self.assertLessEqual(d, 11_000_000, "相邻包时间戳不能挤在一起：%s" % deltas)


class TestAuditCleanupRegressions(unittest.TestCase):
    """★ 2.54.24 全面审计：启动/清理失败路径不能泄漏设备或资源。"""

    def test_local_loop_start_failure_stops_started_source_and_sink(self) -> None:
        from audiomixing.audio.local import LocalLoop

        class _Source:
            def __init__(self):
                self.stopped = False

            def start(self):
                pass

            def stop(self):
                self.stopped = True

            def read(self):
                return None

        class _Sink:
            def __init__(self):
                self.stopped = False

            def start(self):
                raise RuntimeError("device busy")

            def stop(self):
                self.stopped = True

            def write(self, block):
                return len(block) // 2

        src = _Source()
        snk = _Sink()
        loop = LocalLoop(src, snk)
        loop.run()
        self.assertIn("device busy", loop.error)
        self.assertTrue(src.stopped, "sink.start 失败后已启动的 source 必须被 stop")
        self.assertTrue(snk.stopped, "sink.start 失败后也应尝试 stop 回收半开设备")

    def test_sender_session_start_failure_does_not_leak_source(self) -> None:
        from audiomixing.net.rtpaudio import SenderSession

        class _BadSource:
            sample_rate = SAMPLE_RATE
            channels = CHANNELS
            name = "bad"

            def __init__(self):
                self.stopped = False

            def start(self):
                raise RuntimeError("capture busy")

            def read(self):
                return None

            def stop(self):
                self.stopped = True

        # 用未绑定的 UDP 目标也能 connect；让 source.start 抛错，验证异常上抛且 _sock 已关。
        src = _BadSource()
        session = SenderSession(src, "127.0.0.1", free_udp_port(), codec=proto.CODEC_PCM_S16)
        with self.assertRaises(RuntimeError):
            session.start()
        self.assertIsNone(session._sock, "start 失败后 UDP socket 必须关闭并清空")
        self.assertFalse(src.stopped, "source 没启动成功就不需要/也不该调用 stop")


class Test20261223AuditRoundTwo(unittest.TestCase):
    """★ 2.54.25 审计第二轮：自动化「发到手机」接口不得因未定义 proto / online 属性调用而 500。"""

    def _node(self):
        cfg = Config()
        cfg.node_id = "pc-audit2"
        cfg.name = "审计机"
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.apply_routes = lambda: None
        node.save_config = lambda *a, **k: None
        node.config.automations = [{
            "id": "r1", "name": "回家", "enabled": True,
            "kind": "environment", "trigger": "wifi_connected", "wifi_ssid": "HomeA",
            "steps": [{"mode": "p2p", "op": "p2p_send_on", "device": "phone-1",
                       "device_name": "我的手机"}],
        }]
        beacon = {"wl": 1, "id": "phone-1", "name": "我的手机", "platform": "Android-14",
                  "version": "2.85", "audio_port": 47831, "web_port": 0,
                  "broadcast_port": 47832, "ctl": 1}
        node.registry.update(beacon, "192.168.1.50")
        return node

    def test_share_automation_to_phone_sends_rule_to_online_android_peer(self) -> None:
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        sent = []
        node._send_ctl = lambda body, node_id, host, port: sent.append((body, node_id, host, port))
        out = AudioMixingApi(node).share_automation_to_phone(
            {"rule_id": "r1", "node_id": "phone-1", "host": "192.168.1.50"})
        self.assertTrue(out["ok"])
        self.assertTrue(out["sent"])
        self.assertEqual(out["rules"], 1)
        self.assertEqual(out["target"], "我的手机")
        self.assertEqual(len(sent), 1)
        body, node_id, host, port = sent[0]
        self.assertEqual(body["t"], "automation_share")
        self.assertEqual(node_id, "phone-1")
        self.assertEqual(host, "192.168.1.50")
        self.assertEqual(port, 47831)
        self.assertEqual(body["rules"][0]["steps"][0]["op"], "p2p_send_on")

    def test_share_automation_to_phone_rejects_offline_peer_with_404(self) -> None:
        from audiomixing.webui import ApiError, AudioMixingApi

        node = self._node()
        peer = node.registry.get("phone-1")
        self.assertIsNotNone(peer)
        peer.last_seen = time.time() - 3600.0
        with self.assertRaises(ApiError) as ctx:
            AudioMixingApi(node).share_automation_to_phone(
                {"rule_id": "r1", "node_id": "phone-1", "host": "192.168.1.50"})
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn("不在线", str(ctx.exception))


class Test20261223AuditRoundThree(unittest.TestCase):
    """★ 2.54.26 审计第三轮：可复用音源生命周期与打开失败回滚。"""

    def test_netmic_can_restart_after_stop(self) -> None:
        from audiomixing.audio.backends import netmic

        mic = netmic.NetMic("重启测试机", SAMPLE_RATE)
        tone = array("h", [1000] * 4800).tobytes()
        for _ in range(4):
            mic.push(tone)
        mic.start()
        first = mic.read()
        self.assertEqual(len(first), 480 * CHANNELS, "启动后应给出一整块 10ms 立体声")
        mic.stop()
        self.assertFalse(mic.started, "stop 后 started 必须复位，复用方才会再次 start")
        mic.start()
        second = mic.read()
        self.assertGreater(len(second), 0, "stop 后再 start 必须重新出数据，不能被旧 _stop 卡死")
        mic.stop()

    def test_multi_out_open_device_stops_sink_when_reader_fails(self) -> None:
        from audiomixing.audio import multiout
        from audiomixing.audio.capture import CaptureHub

        class _Sink:
            def __init__(self):
                self.started = False
                self.stopped = False

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

            def write(self, block):
                return len(block) // CHANNELS

        hub = CaptureHub()
        out = multiout.MultiOut(hub)
        sink = _Sink()
        with mock.patch.object(multiout.audio_base, "open_sink", return_value=sink), \
                mock.patch.object(out, "_open_reader", side_effect=RuntimeError("capture failed")):
            out._open_device({"device": "测试输出", "gain": 1.0},
                             {"backend": "null", "device": "silence"},
                             ("sig",), [{"kind": "desktop"}])
        self.assertTrue(sink.started)
        self.assertTrue(sink.stopped, "_open_reader 失败后已启动的 sink 必须被 stop 回收")
        dev = out._devices.get("测试输出")
        self.assertIsNotNone(dev)
        self.assertIn("capture failed", dev.error)

    def test_capture_hub_mixer_cleans_up_partial_readers_on_failure(self) -> None:
        from audiomixing.audio.capture import CaptureHub

        class _Reader:
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True

        hub = CaptureHub()
        first = _Reader()
        calls = []

        def fake_reader(spec, name=""):
            calls.append(spec)
            if len(calls) == 1:
                return first
            raise RuntimeError("second device busy")

        with mock.patch.object(hub, "reader", side_effect=fake_reader):
            with self.assertRaises(RuntimeError):
                hub.mixer([{"device": "a"}, {"device": "b"}])
        self.assertTrue(first.stopped, "mixer 部分失败时必须回收已打开的读取器")

    def test_null_source_can_restart_after_stop(self) -> None:
        from audiomixing.audio.backends import null

        src = null.NullSource({"device": "silence"})
        src.start()
        self.assertGreater(len(src.read()), 0)
        src.stop()
        src.start()
        self.assertGreater(len(src.read()), 0, "stop 后再 start 必须重新产出音频块")
        src.stop()


class Test20261227AuditRoundFour(unittest.TestCase):
    """★ 2.54.27 跨模块审计：共享音源扇出、失败回滚、可复用对象复活、长连接释放。"""

    def _node(self, node_id: str = "pc-audit4") -> AudioMixingNode:
        cfg = Config()
        cfg.node_id = node_id
        cfg.name = "审计机"
        return AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)

    def test_engine_netmic_readers_fan_out_and_do_not_stop_each_other(self) -> None:
        """同一台手机音源被频道发送与本机监听同时读取时，不能分块也不能互相停掉。"""
        from audiomixing.audio.backends import netmic

        node = self._node("pc-audit4-netmic")
        name = "扇出测试机"
        mic = netmic.open_mic(name, SAMPLE_RATE)
        spec = {"backend": "netmic", "device": name}
        push_stop = threading.Event()

        def _pusher() -> None:
            block = array("h", [8000] * 480).tobytes()
            while not push_stop.is_set():
                mic.push(block)
                time.sleep(0.008)

        th = threading.Thread(target=_pusher, daemon=True)
        try:
            first = node._open_source(spec)
            second = node._open_source(dict(spec))
            self.assertIsNot(first, second, "两个消费者必须各自拿到独立游标")
            self.assertIs(first.capture, second.capture, "同一台手机只能打开一份采集")
            th.start()
            first.start()
            second.start()
            a = [len(first.read() or []) for _ in range(3)]
            b = [len(second.read() or []) for _ in range(3)]
            self.assertEqual(a, [480 * CHANNELS] * 3)
            self.assertEqual(b, [480 * CHANNELS] * 3, "两个读者都应拿到完整块，不能隔块分走")
            first.stop()
            still = [len(second.read() or []) for _ in range(2)]
            self.assertEqual(still, [480 * CHANNELS] * 2, "停掉一个消费者不能把另一个的共享音源一起停掉")
            second.stop()
            node.hub.reap()
            self.assertTrue(mic._stop.is_set(), "所有消费者都退出后采集源应被停掉")
        finally:
            push_stop.set()
            node.hub.stop_all()
            netmic.close_mic(name)

    def test_engine_multi_phone_source_uses_hub_not_shared_mixer(self) -> None:
        from audiomixing.audio import capture

        class _Mic:
            def __init__(self, name: str) -> None:
                self.name = name
                self.sample_rate = SAMPLE_RATE
                self.channels = CHANNELS
                self.started = False

            def start(self) -> None:
                self.started = True

            def stop(self) -> None:
                self.started = False

            def describe(self) -> dict:
                return {"name": self.name}

        node = self._node("pc-audit4-mix")
        with mock.patch.object(node, "_single_source_spec",
                               side_effect=lambda s: {"backend": "netmic", "device": s}), \
                mock.patch.object(audio_base, "open_source",
                                  side_effect=lambda sp: _Mic(str(sp.get("device")))):
            reader = node._open_source({"sources": ["手机A", "手机B"]})
        try:
            self.assertIsInstance(reader, capture.MixReader)
            self.assertTrue(all(isinstance(r, capture.TapReader) for r in reader.readers),
                            "多台手机混音也必须走 hub 的独立游标，而不是直读共享 NetMic")
        finally:
            node.hub.stop_all()

    def test_apply_local_loop_stops_source_when_sink_open_fails(self) -> None:
        import audiomixing.engine as engine_mod

        node = self._node("pc-audit4-loop")
        node.config.local = True

        class _Source:
            def __init__(self) -> None:
                self.stopped = False

            def stop(self) -> None:
                self.stopped = True

        src = _Source()
        with mock.patch.object(node, "_live_channel_sources", return_value=(["测试麦克风"], [])), \
                mock.patch.object(node, "_local_loop_spec",
                                  return_value=({"backend": "wasapi", "device": "测试麦克风"},
                                                {"backend": "null", "device": "null"}, ("k",))), \
                mock.patch.object(node, "_open_source", return_value=src), \
                mock.patch.object(engine_mod.audio_base, "open_sink",
                                  side_effect=RuntimeError("sink busy")):
            node._apply_local_loop()
        self.assertIsNone(node._loop)
        self.assertTrue(src.stopped, "open_sink 失败后已打开的采集读取器必须回收")

    def test_wav_source_and_sink_can_restart_after_stop(self) -> None:
        import wave
        from audiomixing.audio.backends.file import WavSink, WavSource

        tmp = _mkdtemp(prefix="am-wav-restart-")
        src_path = tmp / "in.wav"
        with wave.open(str(src_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(array("h", [2000] * (480 * 4)).tobytes())
        src = WavSource({"path": str(src_path), "realtime": False})
        src.start()
        first = src.read()
        self.assertGreater(len(first), 0)
        src.stop()
        src.start()
        second = src.read()
        self.assertGreater(len(second), 0, "WavSource stop 后再 start 必须重新出数据")
        self.assertFalse(src.eof)
        src.stop()

        out_path = tmp / "out.wav"
        sink = WavSink({"path": str(out_path), "realtime": False})
        block = array("f", [0.1] * (480 * CHANNELS))
        sink.start()
        self.assertEqual(sink.write(block), 480)
        sink.stop()
        sink.start()
        self.assertEqual(sink.write(block), 480, "WavSink stop 后再 start 必须继续可写")
        sink.stop()
        from audiomixing.audio.backends.file import wav_info
        self.assertEqual(wav_info(str(out_path))["frames"], 480, "重启后写的是新文件，帧数从 0 计")

    def test_receiver_and_sender_can_restart_after_stop(self) -> None:
        from audiomixing.net.rtpaudio import Receiver, SenderSession

        recv = Receiver("rx-restart", free_udp_port(), bind_host="127.0.0.1")
        recv.start()
        time.sleep(0.05)
        self.assertTrue(recv._thread is not None and recv._thread.is_alive())
        recv.stop()
        recv.start()
        time.sleep(0.05)
        self.assertFalse(recv._stop.is_set())
        self.assertTrue(recv._thread is not None and recv._thread.is_alive(),
                        "Receiver stop 后再 start，收包线程必须重新运行")
        recv.stop()

        session = SenderSession(ToneSource(1000.0, 150, pace=0.0), "127.0.0.1",
                                free_udp_port(), codec=proto.CODEC_PCM_S16)
        session.start()
        time.sleep(0.05)
        self.assertTrue(session._thread is not None and session._thread.is_alive())
        session.stop()
        session.start()
        time.sleep(0.05)
        self.assertFalse(session._stop.is_set())
        self.assertTrue(session._thread is not None and session._thread.is_alive(),
                        "SenderSession stop 后再 start，发送线程必须重新运行")
        session.stop()

    def test_raw_audio_server_closes_stream_on_disconnect(self) -> None:
        from audiomixing.audio.backends import netmic
        from audiomixing.webui import RawAudioServer

        class _Stream:
            def __init__(self) -> None:
                self.closed = False

            def readline(self, limit: int = -1) -> bytes:
                return b"AM raw-audit-phone 48000\n"

            def read(self, n: int = -1) -> bytes:
                return b""

            def close(self) -> None:
                self.closed = True

        class _Conn:
            def __init__(self) -> None:
                self.stream = _Stream()
                self.closed = False
                self.timeout = None

            def setsockopt(self, *a, **k) -> None:
                pass

            def settimeout(self, value) -> None:
                self.timeout = value

            def makefile(self, mode: str = "rb"):
                return self.stream

            def close(self) -> None:
                self.closed = True

        class _Node:
            def wake(self) -> None:
                pass

            def note(self, message: str) -> None:
                pass

        conn = _Conn()
        srv = RawAudioServer(_Node(), 0)
        try:
            srv._serve(conn)
        finally:
            netmic.close_mic("raw-audit-phone")
        self.assertTrue(conn.closed)
        self.assertTrue(conn.stream.closed, "长连接断开时必须关闭 makefile 流，否则 socket fd 滞留到 GC")


class Test20261228NetworkIsolation(unittest.TestCase):
    """★ 2.54.28：蓝牙射频句柄泄漏 + 网卡探测去掉周期性 PowerShell/WMI。"""

    def test_physical_bluetooth_enumeration_does_not_leak_handles(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows only")
        import ctypes
        from ctypes import wintypes
        from audiomixing import bluetooth

        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]

        def _handles() -> int:
            n = wintypes.DWORD(0)
            k32.GetProcessHandleCount(k32.GetCurrentProcess(), ctypes.byref(n))
            return int(n.value)

        bluetooth.physical_bluetooth_devices()      # 预热：首次会加载 bthprops.cpl
        before = _handles()
        for _ in range(5):
            bluetooth.physical_bluetooth_devices()
        after = _handles()
        self.assertLessEqual(after - before, 1,
                             "physical_bluetooth_devices 每次调用必须关闭 hRadio，不能每次漏 1 个内核句柄")

    def test_iface_types_uses_native_without_spawning_powershell(self) -> None:
        import subprocess
        from audiomixing.net import discovery as disc
        rows = [
            {"ip": "192.168.9.9", "alias": "WLAN", "desc": "Intel Wi-Fi 6E", "iftype": 71},
            {"ip": "10.0.0.5", "alias": "以太网", "desc": "Realtek Gaming", "iftype": 6},
            {"ip": "169.254.10.20", "alias": "WLAN", "desc": "x", "iftype": 6},
        ]
        with mock.patch.object(disc, "_native_ipv4_adapters", return_value=rows), \
                mock.patch.object(subprocess, "run",
                                  side_effect=AssertionError("有原生枚举时不许再起 PowerShell")):
            with disc._IFACE_TYPES_LOCK:
                disc._IFACE_TYPES_CACHE.update({"at": 0.0, "types": {}})
            types = disc.iface_types(force=True)
        self.assertEqual(types.get("192.168.9.9"), "wireless")
        self.assertEqual(types.get("10.0.0.5"), "wired")
        self.assertNotIn("169.254.10.20", types)

    def test_local_ip_addresses_uses_native_and_skips_link_local(self) -> None:
        from audiomixing.net import discovery as disc
        rows = [
            {"ip": "192.168.1.5", "alias": "以太网", "desc": "Realtek", "iftype": 6},
            {"ip": "169.254.77.77", "alias": "WLAN", "desc": "Wi-Fi", "iftype": 71},
        ]
        with mock.patch.object(disc, "_native_ipv4_adapters", return_value=rows), \
                mock.patch.object(disc.socket, "getaddrinfo",
                                  side_effect=AssertionError("有原生枚举时不该再做主机名解析")):
            got = disc.local_ip_addresses()
        self.assertEqual(got, ["127.0.0.1", "192.168.1.5"])

    def test_bluetooth_async_refresh_is_non_blocking(self) -> None:
        """★ 2.54.29：缓存过期时只在后台起一次枚举，调用方立刻拿旧缓存，不阻塞引擎/HTTP 线程。"""
        import threading
        from audiomixing import bluetooth as bt

        gate = threading.Event()

        def fake_list():
            gate.wait(2.0)
            return [{"id": "bt-x", "name": "测试手机", "link": "off"}]

        with mock.patch.object(bt, "list_devices", side_effect=fake_list), \
                mock.patch.object(bt, "_CACHE", {"at": 0.0, "devices": []}):
            try:
                self.assertFalse(bt.cache_ready())
                self.assertTrue(bt.request_refresh_async(max_age=60.0))
                t0 = time.monotonic()
                self.assertEqual(bt.cached_devices(), [])
                self.assertLess(time.monotonic() - t0, 0.3, "取缓存不能被 PowerShell 枚举拖住")
                gate.set()
                deadline = time.time() + 3.0
                while not bt.cache_ready() and time.time() < deadline:
                    time.sleep(0.02)
                self.assertTrue(bt.cache_ready())
                self.assertEqual([d["id"] for d in bt.cached_devices()], ["bt-x"])
                self.assertFalse(bt.request_refresh_async(max_age=3600.0), "新鲜缓存不该重复起后台线程")
            finally:
                gate.set()


class Test20261230DiscoveryPrefixAndFirewallSelfcheck(unittest.TestCase):
    """★ 2.54.30：用户现场（绿天鹅，172.18.34.232/21）暴露的诊断误报/子网误算回归。"""

    def test_lan_report_uses_real_prefix_and_skips_down_or_tentative_adapters(self) -> None:
        from audiomixing.net import discovery as disc

        rows = [
            {"ip": "172.18.34.232", "alias": "以太网", "desc": "Realtek PCIe GbE",
             "iftype": 6, "oper": 1, "dad": 4, "prefix": 21},
            {"ip": "172.19.163.2", "alias": "以太网 2", "desc": "Netease UU TAP-Win32 Adapter V9.21",
             "iftype": 6, "oper": 2, "dad": 1, "prefix": 24},   # Disconnected + Tentative
            {"ip": "192.168.137.1", "alias": "本地连接* 2",
             "desc": "Microsoft Wi-Fi Direct Virtual Adapter #2",
             "iftype": 71, "oper": 1, "dad": 4, "prefix": 24},
        ]
        orig_native = disc._native_ipv4_adapters
        orig_cached = disc.cached_iface_types
        orig_cache = dict(disc._IFACE_TYPES_CACHE)
        try:
            disc._native_ipv4_adapters = lambda: rows
            disc.cached_iface_types = lambda: {"172.18.34.232": "wired",
                                               "172.19.163.2": "virtual"}
            self.assertEqual(disc.local_ip_addresses(),
                             ["127.0.0.1", "172.18.34.232", "192.168.137.1"])
            rep = disc.lan_report()
            by_addr = {item["address"]: item for item in rep["interfaces"]}
            self.assertNotIn("172.19.163.2", by_addr, "断开的虚拟网卡残留地址不能当 LAN 地址展示")
            self.assertEqual(by_addr["172.18.34.232"]["subnet"], "172.18.32.0/21")
            self.assertEqual(by_addr["172.18.34.232"]["broadcast"], "172.18.39.255")
            self.assertEqual(disc._local_subnet_broadcasts(),
                             ["172.18.39.255", "192.168.137.255"])
            types = disc.iface_types(force=True)
            self.assertEqual(types.get("172.18.34.232"), "wired")
            self.assertEqual(types.get("192.168.137.1"), "wireless")
            self.assertNotIn("172.19.163.2", types)
        finally:
            disc._native_ipv4_adapters = orig_native
            disc.cached_iface_types = orig_cached
            disc._IFACE_TYPES_CACHE.clear()
            disc._IFACE_TYPES_CACHE.update(orig_cache)

    def test_netcheck_accepts_windows_auto_rule_for_current_exe_on_public(self) -> None:
        """Windows 弹窗放行自动生成的规则名是 audiomixing-<exe>.exe，不能只认 Audio Mixing*。"""
        from audiomixing.webui import AudioMixingApi

        cfg = _config_stub("本机", "node-fw-auto")
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        api = AudioMixingApi(node)
        current = r"C:\Users\21217\Documents\xwechat_files\fx\AudioMixing-v2.54.28.exe"
        seen_scripts = []

        def fake(args, **kwargs):
            script = " ".join(str(a) for a in (args or []))
            if "Get-NetConnectionProfile" in script:
                return types.SimpleNamespace(stdout="以太网|Public\n")
            if "Get-NetFirewallProfile" in script:
                return types.SimpleNamespace(stdout="Domain=True\nPrivate=True\nPublic=True\n")
            if "Get-NetFirewallRule" in script:
                seen_scripts.append(script)
                return types.SimpleNamespace(stdout=(
                    "audiomixing-v2.54.28.exe|%s|TCP|Allow|True|Public\n"
                    "audiomixing-v2.54.28.exe|%s|UDP|Allow|True|Public\n" % (current, current)))
            return types.SimpleNamespace(stdout="")

        with mock.patch("subprocess.run", side_effect=fake), \
                mock.patch("audiomixing.tray._real_exe", return_value=current):
            checks = {c["name"]: c for c in api.netcheck()["checks"]}
        row = checks["入站规则（当前程序）"]
        self.assertTrue(row["ok"], "Windows 自动生成的 Public TCP/UDP 规则应判通过")
        self.assertTrue(row["meta"]["covered"]["tcp"])
        self.assertTrue(row["meta"]["covered"]["udp"])
        self.assertTrue(any("'audiomixing*'" in s for s in seen_scripts),
                        "PowerShell 查询必须包含 Windows 自动规则 audiomixing*")
        self.assertTrue(any("Get-NetFirewallApplicationFilter" in s for s in seen_scripts),
                        "规则路径必须从 ApplicationFilter 读，Get-NetFirewallRule 没有 Program 属性")

    def test_firewall_batch_also_clears_windows_auto_rules(self) -> None:
        import pathlib
        import tempfile
        from unittest import mock
        from audiomixing import tray

        with tempfile.TemporaryDirectory(prefix="am-fw-") as tmp, \
                mock.patch.object(tray, "_runtime_state_dir", return_value=tmp), \
                mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW", return_value=42):
            path = tray.add_firewall_rules()
            text = pathlib.Path(path).read_text(encoding="mbcs", errors="replace")
        self.assertIn("audiomixing*", text, "Windows 自动生成的 audiomixing-*.exe 规则也要清")
        self.assertIn("Audio Mixing*", text)
        self.assertIn("WaveLink*", text)

    def test_runtime_state_paths_stay_out_of_temp(self) -> None:
        import os
        import pathlib
        import tempfile
        from unittest import mock
        from audiomixing import bluetooth, tray

        with tempfile.TemporaryDirectory(prefix="am-state-") as tmp:
            env = {"LOCALAPPDATA": tmp, "APPDATA": tmp, "AUDIOMIXING_HOME": ""}
            with mock.patch.dict(os.environ, env):
                fw = pathlib.Path(tray.firewall_result_path())
                self.assertEqual(fw, pathlib.Path(tmp) / "Audio Mixing" / "firewall.result")
                self.assertNotEqual(fw.parent, pathlib.Path(tempfile.gettempdir()),
                                    "防火墙放行状态不能写回 TEMP")
                self.assertEqual(bluetooth._default_state_dir(),
                                 pathlib.Path(tmp) / "Audio Mixing" / "bluetooth")
            with mock.patch.dict(os.environ, {"AUDIOMIXING_HOME": tmp}):
                self.assertEqual(bluetooth._default_state_dir(), pathlib.Path(tmp) / "bluetooth")


class Test20261231OneClickFixAndUpdateCleanup(unittest.TestCase):
    """★ 2.54.31 用户三项反馈：
    1. 原神仍进不去（网络调度体检：只读展示默认路由/代理/hosts/DNS）；
    2. 测试电脑无法一键修复（UAC 取消/失败不能假成功；只对真实入站规则异常给修复；自动轮询结果并刷新）；
    3. 电脑更新后旧安装包没删除/没换成新文件名（更新到规范名并删旧 + 自启动改指向新路径）。
    """

    def test_firewall_launch_failure_is_reported_not_faked(self) -> None:
        import pathlib
        from unittest import mock
        from audiomixing import tray

        sandbox = _mkdtemp(prefix="am-fwres-")
        result = sandbox / "fw.result"
        with mock.patch.object(tray, "_runtime_state_dir", return_value=str(sandbox)), \
                mock.patch.object(tray, "firewall_result_path", return_value=str(result)), \
                mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW", return_value=5):
            with self.assertRaises(tray.FirewallError) as ctx:
                tray.add_firewall_rules(strict=True)
            self.assertIn("取消", str(ctx.exception), "UAC 取消/无管理员权限必须说清原因，不能报成功")
            # 非严格模式（托盘菜单）仍只返回批处理路径，不抛异常
            self.assertTrue(tray.add_firewall_rules())
        with mock.patch.object(tray, "firewall_result_path", return_value=str(result)):
            self.assertEqual(tray.firewall_result_state()["state"], "pending")
            pathlib.Path(result).write_text("RUNNING:clean\r\n", encoding="utf-8")
            st_run = tray.firewall_result_state()
            self.assertEqual(st_run["state"], "running")
            self.assertIn("清理", st_run["detail"])
            pathlib.Path(result).write_text("OK\r\n", encoding="utf-8")
            self.assertEqual(tray.firewall_result_state()["state"], "ok")
            pathlib.Path(result).write_text("FAIL:rules\r\n", encoding="utf-8")
            st = tray.firewall_result_state()
            self.assertEqual(st["state"], "fail")
            self.assertIn("入站规则", st["detail"])
        with mock.patch.object(tray, "_runtime_state_dir", return_value=str(sandbox)), \
                mock.patch.object(tray, "firewall_result_path", return_value=str(result)), \
                mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW", return_value=42):
            bat = tray.add_firewall_rules(strict=True)
        text = pathlib.Path(bat).read_text(encoding="mbcs", errors="replace")
        for token in ('set "RESULT=', 'OK>"%RESULT%"', 'FAIL:rules>"%RESULT%"',
                      "if errorlevel 1 goto fw_fail", ":fw_fail", "exit /b 0",
                      "timeout /t 8 /nobreak"):
            self.assertIn(token, text, "批处理缺少完成标记/校验：%s" % token)
        # 2.59.20：默认结果/批处理都写本地持久目录，不再写 TEMP
        with mock.patch.object(tray, "_runtime_state_dir", return_value=str(sandbox)), \
                mock.patch.object(tray, "firewall_result_path", return_value=str(sandbox / "firewall.result")), \
                mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW", return_value=42):
            bat2 = tray.add_firewall_rules(strict=True)
        self.assertEqual(pathlib.Path(bat2).parent, sandbox)
        self.assertTrue(pathlib.Path(bat2).name.endswith(".bat"))
        text2 = pathlib.Path(bat2).read_text(encoding="mbcs", errors="replace")
        self.assertIn(str(sandbox / "firewall.result"), text2)

    def test_one_click_fix_only_for_failed_inbound_rule_and_auto_refreshes(self) -> None:
        from audiomixing.webui import render_diagnose_html

        passed_rule_other_warn = (
            "乐桥AUDIO MIXING 诊断报告\n"
            "生成时间 2026-12-23 21:13:16\n\n"
            "===== 网络自检 =====\n"
            "[通过] 网络位置：以太网|Public\n"
            "[通过] 防火墙状态：Domain=False；Private=True；Public=True\n"
            "[通过] 入站规则（当前程序）：当前程序已放行 TCP/UDP（公用）\n"
            "[通过] 当前程序路径：C:\\Users\\Test\\Downloads\\AudioMixing-v2.53.0.exe\n"
            "[失败] hosts 自定义解析：发现 1 条自定义记录\n"
        )
        html = render_diagnose_html({"text": passed_rule_other_warn})
        self.assertNotIn('class="toc-fix"', html,
                         "入站规则已通过时不能给「一键修复」放行防火墙（点了也修不好别的异常）")
        self.assertNotIn("runFix('firewall'", html)

        failed_rule = (
            "乐桥AUDIO MIXING 诊断报告\n"
            "生成时间 2026-12-23 21:13:16\n\n"
            "===== 网络自检 =====\n"
            "[通过] 防火墙状态：Domain=True\n"
            "[不通过] 入站规则（当前程序）：当前程序未放行；历史规则 4 条\n"
            "[通过] 当前程序路径：C:\\Users\\Test\\Downloads\\AudioMixing-v2.53.0.exe\n"
        )
        html2 = render_diagnose_html({"text": failed_rule})
        self.assertIn('class="toc-fix"', html2)
        self.assertIn("runFix('firewall'", html2)
        for token in ("/api/firewall/result", 'state==="ok"', 'state==="fail"',
                      "location.reload()", "入站规则（当前程序）"):
            self.assertIn(token, html2, "一键修复脚本缺少结果轮询/自动刷新：%s" % token)

    def test_network_schedule_checks_are_read_only_advisory_with_evidence(self) -> None:
        from audiomixing import netcheck

        def fake_ps(script: str, timeout: float = 10.0) -> str:
            if "Get-NetRoute" in script:
                return "Radmin VPN|26.0.0.1|1\n以太网|172.18.39.254|25\n"
            if "Get-DnsClientServerAddress" in script:
                return "以太网=192.168.0.4,172.18.116.82\n"
            return ""

        with mock.patch.object(netcheck, "_ps_stdout", side_effect=fake_ps), \
                mock.patch.object(netcheck, "run_cmd", return_value="Direct access (no proxy server)."), \
                mock.patch.object(netcheck, "_read_wininet_proxy",
                                  return_value=(True, "已启用：ProxyEnable=1 ProxyServer=127.0.0.1:7890", "127.0.0.1:7890")), \
                mock.patch.object(netcheck, "_read_hosts_entries",
                                  return_value=(1, ["1.2.3.4 game.example.com"])):
            rows = {r["name"]: r for r in netcheck.network_schedule_checks()}
        self.assertIn("Radmin VPN", rows["默认路由（上网选路）"]["detail"])
        self.assertIn("⚠", rows["默认路由（上网选路）"]["detail"], "虚拟网卡抢占首选路由要标出风险")
        self.assertIn("⚠", rows["系统代理（WinINET/WinHTTP）"]["detail"], "代理开启要标出风险")
        self.assertIn("⚠", rows["hosts 自定义解析"]["detail"])
        self.assertIn("192.168.0.4", rows["DNS 服务器"]["detail"])
        for r in rows.values():
            self.assertIsNone(r["ok"], "网络调度体检只做只读提示，不该改变网络自检的通过/失败判定")

    def test_no_system_network_scheduling_mutation_in_production_code(self) -> None:
        """★ 2.54.31：用户怀疑「网络调度问题」—— 静态钉住：本程序不得改系统路由/跃点/网卡/代理/DNS。
        唯一会改整机上网路由的 USB 网络共享仍保持默认关（需要 adb + 用户显式勾选）。"""
        import pathlib
        import re

        root = pathlib.Path(__file__).resolve().parent.parent / "audiomixing"
        forbidden = re.compile(
            r"Set-NetRoute|New-NetRoute|Remove-NetRoute|Set-NetIPInterface|Set-NetIPAddress"
            r"|Disable-NetAdapter|Enable-NetAdapter|Set-DnsClientServerAddress"
            r"|netsh\s+interface|netsh\s+winhttp\s+set"
            r"|Set-ItemProperty.*ProxyEnable|Set-NetFirewallProfile", re.I)
        hits: list[str] = []
        for path in sorted(root.rglob("*.py")):
            for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if forbidden.search(code):
                    hits.append("%s:%d: %s" % (path.name, no, code.strip()))
        self.assertEqual(hits, [], "本程序不应修改系统路由/跃点/网卡/代理/DNS/防火墙配置：%s" % hits)

class Test20261233AutomationZoneAndSelf(unittest.TestCase):
    """★ 2.54.33 / 手机 2.92：
    ① 电脑给手机写自动化时设备选择器不再排除「本机（这台电脑）」；本机执行自身步骤跳过；
    ② 自动化「域」卡片统一公域/私域/本机出声/邀请/请求；
    ③ 手机加入私域 = 手机请求 → 电脑自动化邀请（规则固定选目标手机，仅请求方匹配才邀请）。
    """

    @staticmethod
    def _node():
        cfg = Config()
        cfg.name = "本机电脑"
        cfg.zone_state = 0
        cfg.zone_server = False
        cfg.zone_master = ""
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.apply_routes = lambda: None
        node.save_config = lambda *a, **k: None
        return node

    @staticmethod
    def _put_peer(node, node_id, name, host):
        node.registry.update({
            "wl": 1, "id": node_id, "name": name, "platform": "Android-14",
            "version": "2.92", "audio_port": 47831, "web_port": 17800,
            "broadcast_port": 47832, "zone_on": 0, "zone_mode": "public",
            "zone_state": 0, "zone_server": 0, "zone_master": "", "zone_mic": 0,
        }, host)

    def test_automation_choices_have_unified_zone_card_and_join_request_trigger(self) -> None:
        from audiomixing import automation

        ch = automation.choices()
        zone_modes = [m for m in ch["modes"] if m["value"] == "zone"]
        self.assertEqual(len(zone_modes), 1)
        self.assertEqual(zone_modes[0]["label"], "域")
        ops = [o["value"] for o in ch["ops"]["zone"]]
        for op in ("zone_public_on", "zone_public_off", "zone_join", "zone_leave",
                   "zone_server_on", "zone_server_off", "zone_output_on", "zone_output_off",
                   "zone_invite", "zone_request_join"):
            self.assertIn(op, ops)
        self.assertIn("zone_join_request", {t["value"] for t in ch["env_triggers"]})
        self.assertIn("zone_join_request", {t["value"] for t in ch["triggers"]})
        # 新触发不是 WiFi 事件，不需要 SSID
        r = automation.normalize_rules([{
            "kind": "environment", "trigger": "zone_join_request",
            "steps": [{"mode": "zone", "op": "zone_invite",
                       "device": "phone-1", "device_name": "我的手机"}],
        }], strict=True)[0]
        self.assertEqual(r["trigger"], "zone_join_request")
        self.assertEqual(r["wifi_ssid"], "")

    def test_live_devices_include_self_and_validate_self_and_invite_rules(self) -> None:
        node = self._node()
        self._put_peer(node, "phone-1", "我的手机", "192.168.1.20")
        live = node.automation_live_devices(need_p2p=True)
        selfs = [d for d in live["p2p"] if d.get("self")]
        self.assertEqual(len(selfs), 1, "p2p 设备列表必须包含本机卡片")
        self.assertEqual(selfs[0]["node_id"], node.node_id)
        # 点对点目标=本机（给发到手机用）可保存
        rules = node.validate_automation_targets([{
            "kind": "environment", "trigger": "startup",
            "steps": [{"mode": "p2p", "op": "p2p_send_on",
                       "device": node.node_id, "device_name": node.name}],
        }])
        self.assertEqual(rules[0]["steps"][0]["device"], node.node_id)
        # 请求电脑邀请加入私域 目标=本机 可保存
        rules = node.validate_automation_targets([{
            "kind": "environment", "trigger": "wifi_connected", "wifi_ssid": "快的飞起就是卡",
            "steps": [{"mode": "zone", "op": "zone_request_join",
                       "device": node.node_id, "device_name": node.name}],
        }])
        self.assertEqual(rules[0]["steps"][0]["op"], "zone_request_join")
        self.assertEqual(rules[0]["steps"][0]["device"], node.node_id)
        # 邀请指定设备加入私域：可选在线手机，不能邀请自己
        with self.assertRaises(ValueError):
            node.validate_automation_targets([{
                "kind": "environment", "trigger": "zone_join_request",
                "steps": [{"mode": "zone", "op": "zone_invite",
                           "device": node.node_id, "device_name": node.name}],
            }])
        rules = node.validate_automation_targets([{
            "kind": "environment", "trigger": "zone_join_request",
            "steps": [{"mode": "zone", "op": "zone_invite",
                       "device": "phone-1", "device_name": "我的手机"}],
        }])
        self.assertEqual(rules[0]["steps"][0]["device"], "phone-1")

    def test_local_execution_skips_self_steps_and_public_zone_actions_work(self) -> None:
        from audiomixing import automation

        node = self._node()
        step = {"mode": "p2p", "op": "p2p_send_on",
                "device": node.node_id, "device_name": node.name}
        out = node._run_automation_step(step)
        self.assertTrue(out["ok"])
        self.assertTrue(out.get("skipped"), "本机执行到目标=本机的点对点步骤必须跳过")
        self.assertIn("跳过", out["note"])

        out = node._run_automation_step({"mode": "zone", "op": "zone_request_join",
                                         "device": node.node_id, "device_name": node.name})
        self.assertTrue(out["ok"])
        self.assertTrue(out.get("skipped"), "电脑本地不执行请求加入私域（供手机触发）")

        with mock.patch.object(node, "zone_set_on", return_value={"in_domain": True, "mode": "public"}) as m_on, \
                mock.patch.object(node, "_zone_in_domain", return_value=False):
            out = node._run_automation_step({"mode": "zone", "op": "zone_public_on"})
        self.assertTrue(out["ok"])
        m_on.assert_called_once_with(True)
        with mock.patch.object(node, "zone_set_on", return_value={"in_domain": False}) as m_off:
            out = node._run_automation_step({"mode": "zone", "op": "zone_public_off"})
        self.assertTrue(out["ok"])
        m_off.assert_called_once_with(False)
        with mock.patch.object(node, "_zone_in_domain", return_value=True), \
                mock.patch.object(node, "zone_set_role", return_value={"state": 2}) as m_role:
            out = node._run_automation_step({"mode": "zone", "op": "zone_output_on"})
        self.assertTrue(out["ok"])
        m_role.assert_called_once_with(2)
        with mock.patch.object(node, "_zone_in_domain", return_value=False):
            out = node._run_automation_step({"mode": "zone", "op": "zone_output_on"})
        self.assertFalse(out["ok"])
        self.assertIn("域未打开", out["error"])
        # 停止反向映射：打开公域/出声 → 关闭
        self.assertEqual(automation.STOP_OPS.get("zone_public_on"), "zone_public_off")
        self.assertEqual(automation.STOP_OPS.get("zone_output_on"), "zone_output_off")

    def test_join_request_triggers_pc_invite_only_for_matching_requester(self) -> None:
        node = self._node()
        self._put_peer(node, "phone-1", "我的手机", "192.168.1.20")
        self._put_peer(node, "phone-2", "别的手机", "192.168.1.21")
        node.config.automations = node.validate_automation_targets([{
            "kind": "environment", "trigger": "zone_join_request",
            "name": "请求邀请",
            "steps": [{"mode": "zone", "op": "zone_invite",
                       "device": "phone-1", "device_name": "我的手机"}],
        }])
        calls: list[str] = []

        def fake_invite(nid: str):
            calls.append(str(nid))
            return {"in_domain": True, "mode": "private", "server": True, "port": 50321}

        with mock.patch.object(node, "zone_set_server", return_value={"port": 50321}) as m_srv, \
                mock.patch.object(node, "_zone_is_server", return_value=False), \
                mock.patch.object(node, "zone_invite", side_effect=fake_invite):
            # 请求方 phone-1 与规则邀请目标一致 → 开启服务端并邀请 phone-1
            node._handle_zone_control({
                "_type": "ZONE_JOIN_REQUEST", "_from": "192.168.1.20:50000", "_at": 1.0,
                "req": 1001, "from": "phone-1", "from_name": "我的手机",
            })
            self.assertEqual(calls, ["phone-1"])
            self.assertTrue(m_srv.called, "邀请加入私域前应确保本机私域服务端已开启")
            # 请求方 phone-2 不匹配规则目标 → 不邀请（防止 A 请求却邀请 B）
            node._handle_zone_control({
                "_type": "ZONE_JOIN_REQUEST", "_from": "192.168.1.21:50001", "_at": 2.0,
                "req": 1002, "from": "phone-2", "from_name": "别的手机",
            })
            self.assertEqual(calls, ["phone-1"])

    def test_zone_invite_step_skips_mismatched_requester(self) -> None:
        node = self._node()
        out = node._run_automation_zone(
            "zone_invite", "phone-2", "别的手机",
            {"mode": "zone", "op": "zone_invite", "ok": False, "note": "", "error": ""},
            requester={"node_id": "phone-1", "name": "我的手机", "host": "192.168.1.20"})
        self.assertTrue(out["ok"])
        self.assertTrue(out.get("skipped"))
        self.assertIn("不一致", out["note"])


class Test20261232FirewallQueryFallback(unittest.TestCase):
    """★ 2.54.32 现场（Windows 10 测试机 2025BJB）：一键修复后批处理确认已建规则，自检仍报
    「没有任何和本程序有关的入站规则」。修复：查询失败不再被吞成 0 条；Win10 PS 查询异常时
    自动用 netsh 全量入站文本兜底；两者都失败明确显示「规则查询失败」而不是“没放行”。
    """

    @staticmethod
    def _netsh_sample() -> str:
        return (
            "Rule Name:                            Audio Mixing TCP\r\n"
            "----------------------------------------------------------------------\r\n"
            "Enabled:                              Yes\r\n"
            "Direction:                            In\r\n"
            "Profiles:                             Domain,Private,Public\r\n"
            "Protocol:                             TCP\r\n"
            "Program:                              C:\\Users\\75341\\Downloads\\AudioMixing-v2.53.0.exe\r\n"
            "Action:                               Allow\r\n"
            "\r\n"
            "Rule Name:                            Other Software\r\n"
            "----------------------------------------------------------------------\r\n"
            "Enabled:                              Yes\r\n"
            "Direction:                            In\r\n"
            "Profiles:                             Private\r\n"
            "Protocol:                             TCP\r\n"
            "Program:                              C:\\Other\\other.exe\r\n"
            "Action:                               Allow\r\n"
            "Ok.\r\n"
        )

    def test_powershell_failure_falls_back_to_netsh_text(self) -> None:
        from audiomixing import netcheck

        def fake(args, **kwargs):
            cmd = " ".join(str(a) for a in (args or []))
            if "powershell" in cmd.lower():
                return types.SimpleNamespace(stdout=b"", stderr=b"Get-NetFirewallRule : Access is denied\r\n",
                                             returncode=1)
            if "netsh" in cmd.lower():
                return types.SimpleNamespace(stdout=self._netsh_sample().encode("ascii"),
                                             stderr=b"", returncode=0)
            return types.SimpleNamespace(stdout=b"", stderr=b"", returncode=0)

        with mock.patch("subprocess.run", side_effect=fake):
            snap = netcheck.firewall_rules_snapshot()
        self.assertEqual(snap["error"], "")
        self.assertEqual(snap["source"], "netsh")
        self.assertEqual(len(snap["rules"]), 1, "只保留本程序规则，忽略 Other Software")
        row = snap["rules"][0]
        self.assertEqual(row["name"], "Audio Mixing TCP")
        self.assertEqual(row["protocol"], "TCP")
        self.assertEqual(row["action"], "Allow")
        self.assertIn("AudioMixing-v2.53.0.exe", row["program"])
        self.assertEqual(row["profile"], "Domain,Private,Public")

    def test_query_error_is_reported_not_as_zero_rules(self) -> None:
        from audiomixing import netcheck
        from audiomixing.webui import AudioMixingApi, render_diagnose_html

        def fake(args, **kwargs):
            return types.SimpleNamespace(stdout=b"", stderr=b"not allowed", returncode=1)

        with mock.patch("subprocess.run", side_effect=fake):
            snap = netcheck.firewall_rules_snapshot()
        self.assertEqual(snap["rules"], [])
        self.assertTrue(snap["error"], "PowerShell/netsh 都失败必须返回 error，不能当成 0 条规则")

        cfg = _config_stub("本机", "node-fw-qerr")
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)

        def fake_run(args, **kwargs):
            script = " ".join(str(a) for a in (args or []))
            if "Get-NetConnectionProfile" in script:
                return types.SimpleNamespace(stdout="以太网|Private\n")
            if "Get-NetFirewallProfile" in script:
                return types.SimpleNamespace(stdout="Domain=True\nPrivate=True\nPublic=True\n")
            return types.SimpleNamespace(stdout="")

        api = AudioMixingApi(node)
        with mock.patch("subprocess.run", side_effect=fake_run), \
                mock.patch("audiomixing.tray._real_exe",
                           return_value=r"C:\Users\75341\Downloads\AudioMixing-v2.53.0.exe"), \
                mock.patch("audiomixing.netcheck.firewall_rules_snapshot",
                           return_value={"rules": [], "error": "Access is denied", "source": "none"}):
            res = api.netcheck()
        row = {c["name"]: c for c in res["checks"]}["入站规则（当前程序）"]
        self.assertFalse(row["ok"])
        self.assertIn("查询失败", row["summary"])
        self.assertIn("Access is denied", row["summary"])
        self.assertNotIn("没有任何和本程序有关的入站规则", row["summary"])
        self.assertFalse(res["ok"])
        # 查询失败不是“未放行”，不能给放行一键修复（点了也修不好查询本身）
        html = render_diagnose_html({"text": (
            "乐桥AUDIO MIXING 诊断报告\n生成时间 2026-12-23 22:00:00\n\n"
            "===== 网络自检 =====\n"
            "[不通过] 入站规则（当前程序）：防火墙规则查询失败：Access is denied\n"
        )})
        self.assertNotIn("runFix('firewall'", html)
        self.assertNotIn('class="toc-fix"', html)

    def test_batch_checks_each_add_exit_code_and_deletes_outbound_too(self) -> None:
        import pathlib
        import tempfile
        from audiomixing import tray

        with tempfile.TemporaryDirectory(prefix="am-fw-") as tmp, \
                mock.patch.object(tray, "_runtime_state_dir", return_value=tmp), \
                mock.patch.object(tray.ctypes.windll.shell32, "ShellExecuteW", return_value=42):
            path = tray.add_firewall_rules()
            text = pathlib.Path(path).read_text(encoding="mbcs", errors="replace")
        self.assertGreaterEqual(text.count("if errorlevel 1 goto fw_fail"), 5,
                                "4 条 add 之后都要检查退出码，外加 TCP/UDP show 校验")
        self.assertIn('name="Audio Mixing TCP-out" >nul 2>&1', text)
        self.assertIn('name="Audio Mixing UDP-out" >nul 2>&1', text)


class Test20261224WifiAutomationAndPhoneShare(unittest.TestCase):
    """★ 2.54.34 / 手机 2.94：电脑→手机自动化直传（目标/回执/重试/超时/状态接口）。"""

    def _node(self):
        cfg = Config()
        cfg.node_id = "pc-20261224"
        cfg.name = "测试电脑"
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.apply_routes = lambda: None
        node.save_config = lambda *a, **k: None
        node.config.automations = [{
            "id": "r1", "name": "回家", "enabled": True,
            "kind": "environment", "trigger": "wifi_connected", "wifi_ssid": "HomeA",
            "steps": [{"mode": "p2p", "op": "p2p_send_on", "device": "phone-1",
                       "device_name": "我的手机"}],
        }]
        beacon = {"wl": 1, "id": "phone-1", "name": "我的手机", "platform": "Android-14",
                  "version": "2.94", "audio_port": 47831, "web_port": 0,
                  "broadcast_port": 47832, "ctl": 1, "disc_port": 17830}
        node.registry.update(beacon, "192.168.1.50")
        return node

    def test_share_carries_share_id_target_and_from_port(self) -> None:
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        sent = []
        node._send_ctl = lambda body, node_id, host, port: sent.append((body, node_id, host, port))
        api = AudioMixingApi(node)
        out = api.share_automation_to_phone(
            {"rule_id": "r1", "node_id": "phone-1", "host": "192.168.1.50"})
        self.assertTrue(out["sent"])
        self.assertTrue(out.get("share_id"))
        self.assertEqual(len(sent), 1)
        body, node_id, host, port = sent[0]
        self.assertEqual(body["share_id"], out["share_id"])
        self.assertEqual(body["to"], "phone-1")
        self.assertEqual(body["from"], "pc-20261224")
        self.assertGreater(int(body["from_port"]), 0)
        self.assertEqual(node_id, "phone-1")
        # 发送后默认处于等待回执状态
        st = api.automation_share_status({"share_id": out["share_id"]})
        self.assertTrue(st["found"])
        self.assertEqual(st["state"], "pending")
        self.assertFalse(st["done"])
        self.assertIn("等待手机确认", st["message"])

    def test_ack_from_target_marks_share_done_and_wrong_sender_is_ignored(self) -> None:
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        node._send_ctl = lambda *a, **k: None
        api = AudioMixingApi(node)
        share_id = api.share_automation_to_phone(
            {"rule_id": "r1", "node_id": "phone-1", "host": "192.168.1.50"})["share_id"]
        # 别台设备伪造回执不生效
        node._handle_automation_share_ack({
            "_from": "192.168.1.99:17830", "from": "phone-x", "share_id": share_id,
            "ok": True, "status": "added", "message": "已新增 1 条自动化"})
        self.assertEqual(api.automation_share_status({"share_id": share_id})["state"], "pending")
        # 目标手机回执后结果固定
        node._handle_automation_share_ack({
            "_from": "192.168.1.50:17830", "from": "phone-1", "share_id": share_id,
            "ok": True, "status": "added", "message": "已新增 1 条自动化"})
        st = api.automation_share_status({"share_id": share_id})
        self.assertTrue(st["done"])
        self.assertEqual(st["result"], "added")
        self.assertTrue(st["ok_result"])
        self.assertIn("已接收并新增", st["message"])
        # 重复/迟到回执不覆盖首次结果（例如先被拒绝后伪造成功）
        node._handle_automation_share_ack({
            "_from": "192.168.1.50:17830", "from": "phone-1", "share_id": share_id,
            "ok": False, "status": "rejected", "message": "用户拒绝接收"})
        st = api.automation_share_status({"share_id": share_id})
        self.assertEqual(st["result"], "added")
        self.assertTrue(st["ok_result"])

    def test_rejected_ack_shows_reason(self) -> None:
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        node._send_ctl = lambda *a, **k: None
        api = AudioMixingApi(node)
        share_id = api.share_automation_to_phone(
            {"rule_id": "r1", "node_id": "phone-1", "host": "192.168.1.50"})["share_id"]
        node._handle_automation_share_ack({
            "_from": "192.168.1.50:17830", "from": "phone-1", "share_id": share_id,
            "ok": False, "status": "rejected", "message": "用户拒绝接收"})
        st = api.automation_share_status({"share_id": share_id})
        self.assertTrue(st["done"])
        self.assertFalse(st["ok_result"])
        self.assertEqual(st["result"], "rejected")
        self.assertIn("未接收", st["message"])
        self.assertIn("用户拒绝接收", st["message"])

    def test_share_retries_then_times_out(self) -> None:
        from audiomixing.webui import AudioMixingApi

        node = self._node()
        sent = []
        node._send_ctl = lambda body, node_id, host, port: sent.append(body)
        api = AudioMixingApi(node)
        share_id = api.share_automation_to_phone(
            {"rule_id": "r1", "node_id": "phone-1", "host": "192.168.1.50"})["share_id"]
        self.assertEqual(len(sent), 1)
        with node._automation_share_lock:
            rec = node._automation_shares[share_id]
            rec["next_at"] = time.monotonic() - 1.0
        node._automation_share_tick()
        self.assertEqual(len(sent), 2, "到点应重发一次")
        with node._automation_share_lock:
            rec = node._automation_shares[share_id]
            rec["expires_at"] = time.monotonic() - 1.0
        node._automation_share_tick()
        st = api.automation_share_status({"share_id": share_id})
        self.assertTrue(st["done"])
        self.assertEqual(st["result"], "timeout")
        self.assertFalse(st["ok_result"])
        self.assertIn("没有回执", st["message"])

    def test_status_endpoint_rejects_missing_share_id(self) -> None:
        from audiomixing.webui import ApiError, AudioMixingApi

        node = self._node()
        with self.assertRaises(ApiError) as ctx:
            AudioMixingApi(node).automation_share_status({})
        self.assertEqual(ctx.exception.status, 400)


class Test20261224AndroidPermissionsAndSettingsPage(unittest.TestCase):
    """★ 手机 2.95：设置改页面不弹窗 + 简洁/详细合并半边键 + 原简洁位置改「权限」页集中管理权限。"""

    def _main_src(self) -> str:
        import pathlib
        root = pathlib.Path(__file__).resolve().parent.parent
        return (root / "android/app/src/main/java/com/audiomixing/app/MainActivity.java").read_text(
            encoding="utf-8", errors="replace")

    def test_phone_matrix_has_permission_and_split_mode_buttons(self) -> None:
        src = self._main_src()
        self.assertIn('{"权限", "详细", "声源"}', src)
        self.assertIn('modeSimple = halfChip("简洁")', src)
        self.assertIn('modeDetail = halfChip("详细")', src)
        self.assertIn("styleHalfChip(modeSimple", src)
        self.assertIn("styleHalfChip(modeDetail", src)
        # 设置/权限都进主界面页面，不再是弹出对话框
        self.assertIn("pageSettings = buildSettingsPage()", src)
        self.assertIn("private void openSettingsPage()", src)
        self.assertIn("private void openPermissionsPage()", src)
        self.assertNotIn("private void showSettingsDialog()", src)

    def test_permissions_page_covers_manual_permissions_with_explanations(self) -> None:
        src = self._main_src()
        for needle in (
            "后台常驻（电池优化白名单）",
            "位置信息读取（仅用于匹配 WiFi 名称）",
            "麦克风 / 录音权限",
            "共享屏幕读取（采集本机声音）",
            "无线调试（免弹窗采音 / 自动静默更新）",
            "通知权限",
            "附近的设备 / 本地网络",
            "安装未知应用（自动更新）",
            "用途",
            "没有它会怎样",
            "详细说明",
            "ACTION_APPLICATION_DETAILS_SETTINGS",
            "ACTION_MANAGE_UNKNOWN_APP_SOURCES",
            "ACTION_LOCATION_SOURCE_SETTINGS",
        ):
            self.assertIn(needle, src)
        # 启动时不再自动弹出权限/电池优化窗口
        start = src.index("protected void onCreate")
        end = src.index("protected void onResume")
        body = src[start:end]
        for forbidden in ("requestPermissions(", "askNotificationPermission(", "askNearbyPermission(",
                          "askWifiLocationPermission(", "openBatteryWhitelist("):
            self.assertNotIn(forbidden, body, "应用启动时不应自动申请权限/弹电池窗")
        # 旧的自动定位提示不再直接请求权限，改为引导去「权限」页
        self.assertIn("hintWifiLocationIfNeeded", src)
        self.assertNotIn("askWifiLocationIfNeeded", src)

    def test_automation_has_delete_and_blocker_explanations(self) -> None:
        """★ 2.54.37：手机自动化支持删除；无法运行的规则要显示原因；定位权限绝不主动请求。"""
        src = self._main_src()
        self.assertIn("confirmDeleteAutomation(r)", src)
        self.assertIn("private void confirmDeleteAutomation(final Automation.Rule rule)", src)
        self.assertIn('chip("删除")', src)
        self.assertIn("engine.automationRuleBlocker(r)", src)
        self.assertIn("无法运行说明：", src)
        # 只在用指定 WiFi 自动化时提醒，且提示函数里不发起权限请求
        start = src.index("private void hintWifiLocationIfNeeded()")
        end = src.index("private void toast(", start)
        hint = src[start:end]
        self.assertIn("wifiAutomationNeedsLocation()", hint)
        self.assertIn("无法生效", hint)
        self.assertNotIn("requestPermissions", hint)
        self.assertNotIn("askWifiLocationPermission(", hint)
        # 引擎侧提供阻塞原因和指定 WiFi 缺权限判定
        import pathlib
        root = pathlib.Path(__file__).resolve().parent.parent
        eng = (root / "android/app/src/main/java/com/audiomixing/app/Engine.java").read_text(
            encoding="utf-8", errors="replace")
        self.assertIn("public String automationRuleBlocker(Automation.Rule rule)", eng)
        self.assertIn("public boolean wifiAutomationNeedsLocation()", eng)
        self.assertIn("无法自动触发：缺少定位权限或系统", eng)
        self.assertIn("无法采集本机声音：", eng)

    def test_permission_page_follows_simple_and_detail_mode(self) -> None:
        """★ 2.96：简洁-权限只列已开启/缺少；详细-权限才展示完整卡片；切模式时重建。"""
        src = self._main_src()
        self.assertIn("if (viewMode == MODE_DETAIL)", src)
        self.assertIn("buildSimplePermissionsPage()", src)
        self.assertIn('text(ok ? okText : "缺少"', src)
        self.assertIn('st.setText("缺少 ›")', src)
        self.assertIn("已开启 ", src)
        self.assertIn("权限（简洁）", src)
        self.assertIn("if (activePage == 4) {\n            rebuildPermissionsPage();", src)

    def test_automation_report_diagnosis_are_pages_not_dialogs(self) -> None:
        """★ 2.96：手机自动化/报官/诊断从弹窗改为独立页面。"""
        src = self._main_src()
        for needle in ("private void openAutomationPage()", "private void openReportPage()",
                       "private void openDiagnosisPage()", "rebuildAutomationPage()",
                       "rebuildReportPage()", "rebuildDiagnosisPage()",
                       "pageAutomation", "pageReport", "pageDiagnosis"):
            self.assertIn(needle, src)
        self.assertNotIn("private void showAutomationDialog()", src)
        self.assertNotIn("private void showReportDialog()", src)
        self.assertNotIn("private void showDiagnosisDialog()", src)


class Test20261224PcNoPopupReportAndAutoPicker(unittest.TestCase):
    """★ PC 2.54.36：电脑端「我要报官」与自动化设备选择器不再用弹窗遮罩。"""

    def _html(self) -> str:
        import pathlib
        root = pathlib.Path(__file__).resolve().parent.parent
        return (root / "audiomixing/ui/index.html").read_text(encoding="utf-8", errors="replace")

    def test_report_is_page_and_no_report_mask(self) -> None:
        html = self._html()
        self.assertIn('data-card="report" data-pane="report"', html)
        self.assertNotIn('id="reportMask"', html)
        self.assertNotIn('class="report-mask"', html)
        self.assertIn("const PAGES = TABS.concat(['qr', 'auto', 'ver', 'monitor', 'diagnose', 'report'])", html)
        self.assertIn("page !== 'report'", html)
        self.assertIn("activePane !== 'report'", html)

    def test_auto_device_picker_is_inline_not_modal(self) -> None:
        html = self._html()
        self.assertIn('class="auto-pick-inline" id="autoPickMask"', html)
        self.assertNotIn('class="report-mask auto-pick-mask"', html)
        self.assertNotIn('aria-modal="true" aria-labelledby="autoPickTitle"', html)
        auto_pos = html.index('data-card="auto" data-pane="auto"')
        pick_pos = html.index('id="autoPickMask"')
        next_pos = html.index('data-card="streams"')
        self.assertTrue(auto_pos < pick_pos < next_pos)

    def test_simple_status_ring_centered_and_report_reuse_message(self) -> None:
        """★ 2.54.37：简洁档隐藏左右 stats 后圆环要居中；报官页要显示复用诊断包提示。"""
        html = self._html()
        self.assertIn("html:not(.fullui) .card[data-pane=\"status\"] .ballrow{grid-template-columns:minmax(0,1fr)}", html)
        self.assertIn("html:not(.fullui) .card[data-pane=\"status\"] .ballrow .stage{width:100%}", html)
        self.assertIn("r.reused", html)
        self.assertIn("复用 ", html)


class Test20261224MiniOverlayAndroidAndPc(unittest.TestCase):
    """★ 2.56 / 手机 2.103：可选后台链路小浮窗（点击穿透、透明度 30%~100%、设置手动开关）。"""

    def _read(self, rel: str) -> str:
        import pathlib
        root = pathlib.Path(__file__).resolve().parent.parent
        return (root / rel).read_text(encoding="utf-8", errors="replace")

    def test_android_overlay_is_optional_click_through_and_permission_list_complete(self) -> None:
        manifest = self._read("android/app/src/main/AndroidManifest.xml")
        main = self._read("android/app/src/main/java/com/audiomixing/app/MainActivity.java")
        overlay = self._read("android/app/src/main/java/com/audiomixing/app/LinkOverlay.java")
        eng = self._read("android/app/src/main/java/com/audiomixing/app/Engine.java")
        check = self._read("tools/check_apk.py")
        self.assertIn("android.permission.SYSTEM_ALERT_WINDOW", manifest)
        self.assertIn('android:allowBackup="false"', manifest)
        # 点击完全穿透 + 不抢焦点 + 后台悬浮窗类型 + 透明度 30~100
        self.assertIn("FLAG_NOT_TOUCHABLE", overlay)
        self.assertIn("FLAG_NOT_FOCUSABLE", overlay)
        self.assertIn("TYPE_APPLICATION_OVERLAY", overlay)
        self.assertIn("MIN_OPACITY = 30", overlay)
        self.assertIn("MAX_OPACITY = 100", overlay)
        self.assertIn("isKeyguardLocked", overlay)
        self.assertIn("MainActivity.uiForeground", overlay)
        # 2.106：手机位置可拖动/四边吸附 + 横竖两排；贴边且非拖动模式下自动隐藏成小圆点边条
        self.assertIn("KEY_INTERACTIVE", overlay)
        self.assertIn("static boolean shouldHideAtEdge", overlay)
        self.assertIn("private static int[] hiddenMetrics", overlay)
        self.assertIn("void setHidden(boolean hidden, boolean vertical)", overlay)
        self.assertIn("drawHiddenDots", overlay)
        self.assertIn("hiddenMode", overlay)
        self.assertIn("grayRingPaint", overlay)
        self.assertIn("canvas.drawRoundRect(rect, radius, radius, bgPaint)", overlay)
        # 无论是否点击穿透/拖动模式，贴边都收起；触摸/悬停圆点边条附近临时弹出完整浮窗
        self.assertIn("private static void expandTemporarily()", overlay)
        self.assertIn("EXPAND_MS = 3500L", overlay)
        self.assertIn("flagsFor(inter, hidden)", overlay)
        self.assertIn("onHoverEvent", overlay)
        self.assertIn("LinkOverlay.expandTemporarily();", overlay)
        self.assertIn("触摸圆点边条附近", main)
        self.assertIn("左/右竖排、上/下横排", main)
        self.assertIn("KEY_HORIZONTAL", overlay)
        self.assertIn("KEY_DOCK", overlay)
        self.assertIn("Gravity.TOP | Gravity.START", overlay)
        self.assertIn("onTouchEvent", overlay)
        self.assertIn("finishDrag", overlay)
        self.assertIn("setInteractive", overlay)
        self.assertIn("setHorizontal", overlay)
        self.assertIn("setDockPosition", overlay)
        self.assertIn("horizontalMode", overlay)
        self.assertIn('"left"', overlay)
        self.assertIn('"right"', overlay)
        self.assertIn('"top"', overlay)
        self.assertIn('"bottom"', overlay)
        self.assertIn("cbDrag", main)
        self.assertIn("cbHoriz", main)
        self.assertIn("允许拖动浮窗位置", main)
        self.assertIn("横排显示浮窗", main)
        # 设置页手动开关/透明度 + 权限页可选卡片 + 只有用户点开关/按钮才跳系统授权页
        self.assertIn("buildOverlaySettings", main)
        self.assertIn("setMiniOverlay", main + self._read("audiomixing/ui/index.html"))
        self.assertIn("不透明度", main)
        self.assertIn("buildPermissionOverlayCard", main)
        self.assertIn("悬浮窗监控（可选）", main)
        self.assertIn("android:allowBackup", manifest)
        self.assertIn("pendingOverlayEnable", main)
        # Android 引擎提供链路快照：域按成员、广播发送灰、只听源、p2p 活动项、去抖在浮窗侧
        self.assertIn("public List<OverlayItem> overlayItems()", eng)
        self.assertIn("zonePeerAllowed(p)", eng)
        self.assertIn('new OverlayItem("b:tx", "播", 0)', eng)
        self.assertIn('new OverlayItem("l:wait", "听", 0)', eng)
        # 门禁白名单 18 项含可选悬浮窗，并检查权限页说明不允许回退成“不申请悬浮窗”
        self.assertIn("SYSTEM_ALERT_WINDOW", check)
        self.assertIn("18 项", check)
        page_src = main
        self.assertIn("18 项系统权限", page_src)
        self.assertIn("SYSTEM_ALERT_WINDOW", page_src)

    def test_android_211_user_stop_and_on_demand_service_guards(self) -> None:
        """★ 2.111：通知主动停止后引擎不得被界面自动重启；有后台工作但服务不在时按需拉起。"""
        eng = self._read("android/app/src/main/java/com/audiomixing/app/Engine.java")
        svc = self._read("android/app/src/main/java/com/audiomixing/app/MixService.java")
        main = self._read("android/app/src/main/java/com/audiomixing/app/MainActivity.java")
        self.assertIn("private volatile boolean stoppedByUser;", eng)
        self.assertIn("stoppedByUser = false;", eng)
        self.assertIn("public boolean stoppedByUser()", eng)
        self.assertIn("public void markStoppedByUser()", eng)
        self.assertIn("if (on && !isStarted()) {", eng)
        self.assertIn("public static boolean isRunning()", svc)
        self.assertIn("instanceRunning = true;", svc)
        self.assertIn("instanceRunning = false;", svc)
        self.assertIn("engine.markStoppedByUser();", svc)
        self.assertIn("if (!engine.stoppedByUser()) {", main)
        self.assertIn("engine.hasActiveWork() && !MixService.isRunning()", main)
        self.assertIn("nowMono - lastServiceCheckMs >= 1000L", main)

    def test_android_zone_output_silence_guards(self) -> None:
        """★ 2.111/2.112：域接收不受点对点旧增益污染；接收器失败可自愈；出声还原旧静音标记。"""
        recv = self._read("android/app/src/main/java/com/audiomixing/app/AudioRecv.java")
        eng = self._read("android/app/src/main/java/com/audiomixing/app/Engine.java")
        self.assertIn("private volatile boolean ignoreHostGain;", recv)
        self.assertIn("public void setIgnoreHostGain(boolean on)", recv)
        self.assertIn("float base = ignoreHostGain ? 1f : gainFor(host);", recv)
        self.assertIn("r.setIgnoreHostGain(zoneInDomain());", eng)
        self.assertIn("boolean listening = hasReceiver && current.isRunning();", eng)
        self.assertIn("prefActive = app.getSharedPreferences(\"audiomixing\", Context.MODE_PRIVATE)", eng)
        self.assertIn("if (wantsZone && inZone && p.zoneState != 2 && isAndroidPeer(p))", eng)
        self.assertIn("private static boolean isAndroidPeer(Discovery.Peer p)", eng)
        check = self._read("tools/check_apk.py")
        self.assertIn("setIgnoreHostGain", check)
        self.assertIn("isAndroidPeer", check)

    def test_android_215_lan_loss_auto_stop_and_clear_stale_zone_message(self) -> None:
        """★ PC 2.59.27 / 手机 2.115：所有局域网断开后点对点/广播自动停；恢复后清域旧提示。"""
        eng = self._read("android/app/src/main/java/com/audiomixing/app/Engine.java")
        main = self._read("android/app/src/main/java/com/audiomixing/app/MainActivity.java")
        netpick = self._read("android/app/src/main/java/com/audiomixing/app/NetPick.java")
        self.assertIn("public static boolean shouldClearLanLostMessage", netpick)
        self.assertIn("public static boolean shouldStopP2pOnLanLoss", netpick)
        self.assertIn("ZONE_LAN_LOST_MESSAGE", netpick)
        self.assertIn("P2P_LAN_LOST_MESSAGE", netpick)
        self.assertIn("private boolean stopP2pForLanLossLocked()", eng)
        self.assertIn("broadcastOn = false;", eng)
        self.assertIn("channelListen = false;", eng)
        self.assertIn("sendIds.clear();", eng)
        self.assertIn("listenIds.clear();", eng)
        self.assertIn("syncSenderTargets();", eng)
        self.assertIn("stopReceiver();", eng)
        self.assertIn("stopChannelReceiver();", eng)
        self.assertIn("NetPick.shouldStopP2pOnLanLoss(true, false, zoneNetMissingSince, now)", eng)
        self.assertIn("p2pAutoStopMsg = NetPick.P2P_LAN_LOST_MESSAGE;", eng)
        self.assertIn("clearStaleLanLostMessagesLocked();", eng)
        self.assertIn("NetPick.shouldClearLanLostMessage(zoneApplyError, true)", eng)
        self.assertIn("public String takeP2pAutoStopMessage()", eng)
        self.assertIn("engine.takeP2pAutoStopMessage()", main)

    def test_pc_overlay_click_through_opacity_toggle_and_wiring(self) -> None:
        overlay = self._read("audiomixing/mini_overlay.py")
        config = self._read("audiomixing/config.py")
        webui = self._read("audiomixing/webui.py")
        html = self._read("audiomixing/ui/index.html")
        cli = self._read("audiomixing/cli.py")
        tray = self._read("audiomixing/tray.py")
        self.assertIn("WS_EX_LAYERED | WS_EX_TRANSPARENT", overlay)
        self.assertIn("0x00000020", overlay)
        self.assertIn("0x08000000", overlay)
        self.assertIn("WM_NCHITTEST", overlay)
        self.assertIn("_HTTRANSPARENT", overlay)
        self.assertIn("MIN_OPACITY = 30", overlay)
        self.assertIn("MAX_OPACITY = 100", overlay)
        self.assertIn("UpdateLayeredWindow", overlay)
        # 2.58：清晰度（GDI+ 抗锯齿 + DPI 缩放）、边缘只露一条边 + 鼠标靠边展开、可切换鼠标穿透拖动
        # 2.59：贴边隐藏时每个圆环缩成彩色圆点（绿/黄/红实心，未测到/无反馈空心灰），悬停再展开完整浮窗
        self.assertIn("GdipSetSmoothingMode", overlay)
        self.assertIn("dot_r = max(2.6, 4.4 * s)", overlay)
        self.assertIn("semantic == COLOR_GRAY", overlay)
        self.assertIn("GdipFillEllipse", overlay)
        self.assertIn("GdipDrawString", overlay)
        self.assertIn("_hover_near_edge", overlay)
        self.assertIn("edge_hover_active", overlay)
        self.assertIn("_on_drag_end", overlay)
        # 贴边隐藏态：深色小边条 + 每设备一个彩色小圆点；贴边后自动收起（含拖动模式，悬停展开）
        self.assertIn("def hidden_dot_states", overlay)
        self.assertIn("peek = max(14, int(round(20 * s)))", overlay)
        self.assertIn("tab = brush(_BG)", overlay)
        self.assertIn("dots = hidden_dot_states(self._items)", overlay)
        self.assertIn("if self._dock in (\"left\", \"right\", \"top\", \"bottom\"):", overlay)
        self.assertIn("无论是否开启点击穿透，贴边后都会自动收起为小圆点边条，鼠标移到附近就弹出完整浮窗", html)
        # 2.59.1：PC 四边吸附自动方向（上/下横排，左/右竖排）
        self.assertIn("_is_horizontal", overlay)
        self.assertIn('self._dock in ("top", "bottom")', overlay)
        self.assertIn('"left", "right", "top", "bottom"', overlay)
        self.assertIn("length, cross, slot, peek", overlay)
        # 2.58：关闭悬浮窗时自动退出位置调整模式（界面与后端都不允许“关闭后又被自动打开”）
        self.assertIn("explicit_off", webui)
        self.assertIn("mini_overlay_interactive = False", webui)
        self.assertIn('mini_overlay_interactive: ($', html)
        self.assertIn("WM_NCLBUTTONDOWN", overlay)
        self.assertIn("mini_overlay_interactive", overlay)
        self.assertIn("mini_overlay: bool = False", config)
        self.assertIn("mini_overlay_opacity: int = 80", config)
        self.assertIn("mini_overlay_interactive: bool = False", config)
        self.assertIn('"mini_overlay"', webui)
        self.assertIn('"mini_overlay_opacity"', webui)
        self.assertIn('"mini_overlay_interactive"', webui)
        self.assertIn("30-100", webui)
        self.assertIn('id="setMiniOverlay"', html)
        self.assertIn('id="setMiniOverlayInteractive"', html)
        self.assertIn('id="setMiniOverlayOpacity"', html)
        self.assertIn('min="30" max="100"', html)
        self.assertIn("saveMiniOverlay()", html)
        self.assertIn("overlay_module.start(node)", cli)
        self.assertIn("overlay.stop()", cli)
        self.assertIn("_toggle_overlay_move", cli)
        launcher = self._read("audiomixing_launcher.py")
        self.assertIn("overlay_module.start(node)", launcher)
        self.assertIn("on_toggle_overlay=_toggle_overlay", launcher)
        self.assertIn("on_toggle_overlay_move=_toggle_overlay_move", launcher)
        self.assertIn("overlay.stop()", launcher)
        self.assertIn("ID_OVERLAY", tray)
        self.assertIn("ID_OVERLAY_MOVE", tray)
        self.assertIn("on_toggle_overlay_move", tray)

    def test_pc_overlay_stabilizer_provider_and_engine_snapshot(self) -> None:
        from audiomixing import mini_overlay as mo
        from types import SimpleNamespace as NS

        s = mo.LinkStabilizer()
        first = s.apply([{"key": "p:1", "label": "电脑A", "color": 1}])
        self.assertEqual(first[0]["color"], 1)
        # 一次变色不去抖立即跟随（2 次采样才切）
        one = s.apply([{"key": "p:1", "label": "电脑A", "color": 3}])
        self.assertEqual(one[0]["color"], 1)
        two = s.apply([{"key": "p:1", "label": "电脑A", "color": 3}])
        self.assertEqual(two[0]["color"], 3)
        self.assertEqual(s.apply([]), [])
        # 贴边隐藏小圆点：数量=设备数、颜色=各设备状态（0灰/1绿/2黄/3红）；超上限最后一点灰色占位
        self.assertEqual(mo.hidden_dot_states([]), [])
        self.assertEqual(mo.hidden_dot_states([
            {"key": "a", "color": 2}, {"key": "b", "color": 3}, {"key": "c", "color": 1},
        ]), [2, 3, 1])
        self.assertEqual(mo.hidden_dot_states([{"key": "x", "color": 99}]), [0])
        self.assertEqual(mo.hidden_dot_states([{"key": str(i), "color": 1} for i in range(7)]),
                         [1, 1, 1, 1, 1, 0])
        # 30~100 夹紧
        self.assertEqual(mo.clamp_opacity(10), 30)
        self.assertEqual(mo.clamp_opacity(120), 100)
        self.assertEqual(mo.clamp_opacity("bad"), 80)
        # 2.58 吸附边缘悬停：收起时靠边 36px 触发；展开后鼠标移到浮窗上不能立刻收回（保持区更宽）
        # 2.59.1：支持上/下边，上/下自动横排（edge_hover_active 增加 win_x / screen_h）
        sw, sh, w, y, h = 2560, 1440, 60, 600, 104
        self.assertTrue(mo.edge_hover_active("right", sw, 0, y, w, h, 2550, 650, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("right", sw, 0, y, w, h, 2500, 650, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("right", sw, 0, y, w, h, 2550, 100, screen_h=sh))
        # 已展开后光标在展开浮窗上（x=2510 < sw-36）仍保持展开；远离才收回
        self.assertTrue(mo.edge_hover_active("right", sw, 0, y, w, h, 2510, 650,
                                             was_expanded=True, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("right", sw, 0, y, w, h, 2440, 650,
                                              was_expanded=True, screen_h=sh))
        # 左侧对称
        self.assertTrue(mo.edge_hover_active("left", sw, 0, y, w, h, 8, 650, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("left", sw, 0, y, w, h, 200, 650, screen_h=sh))
        self.assertTrue(mo.edge_hover_active("left", sw, 0, y, w, h, 60, 650,
                                             was_expanded=True, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("left", sw, 0, y, w, h, 120, 650,
                                              was_expanded=True, screen_h=sh))
        # 顶部/底部（横排胶囊 w=104,h=60）：靠上/下边 36px 触发，展开后保持到胶囊本体
        self.assertTrue(mo.edge_hover_active("top", sw, 1200, 8, 104, 60, 1250, 5, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("top", sw, 1200, 8, 104, 60, 1250, 60, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("top", sw, 1200, 8, 104, 60, 200, 5, screen_h=sh))
        self.assertTrue(mo.edge_hover_active("top", sw, 1200, 8, 104, 60, 1250, 60,
                                             was_expanded=True, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("top", sw, 1200, 8, 104, 60, 1250, 140,
                                              was_expanded=True, screen_h=sh))
        self.assertTrue(mo.edge_hover_active("bottom", sw, 1200, sh - 68, 104, 60, 1250, sh - 5,
                                             screen_h=sh))
        self.assertFalse(mo.edge_hover_active("bottom", sw, 1200, sh - 68, 104, 60, 1250, sh - 100,
                                              screen_h=sh))
        self.assertTrue(mo.edge_hover_active("bottom", sw, 1200, sh - 68, 104, 60, 1250, sh - 40,
                                             was_expanded=True, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("bottom", sw, 1200, sh - 68, 104, 60, 1250, sh - 140,
                                              was_expanded=True, screen_h=sh))
        self.assertFalse(mo.edge_hover_active("", sw, 0, y, w, h, 2550, 650, screen_h=sh))
        # provider 只在开关打开时取链路快照，并带出位置/穿透模式
        cfg = NS(mini_overlay=False, mini_overlay_opacity=55,
                 mini_overlay_interactive=False, mini_overlay_dock="right",
                 mini_overlay_x=0, mini_overlay_y=0)
        node = NS(config=cfg, overlay_items=lambda: [{"key": "p:1", "label": "A", "color": 1}])
        p = mo.make_provider(node)
        st = p()
        self.assertFalse(st["enabled"])
        self.assertEqual(st["opacity"], 55)
        self.assertEqual(st["items"], [])
        self.assertEqual(st["dock"], "right")
        self.assertFalse(st["interactive"])
        cfg.mini_overlay = True
        st = p()
        self.assertTrue(st["enabled"])
        self.assertEqual(len(st["items"]), 1)
        # 上/下吸附边也能从配置读出（PC 2.59.1 自动横排）
        cfg.mini_overlay_dock = "top"
        self.assertEqual(p()["dock"], "top")
        cfg.mini_overlay_dock = "bottom"
        self.assertEqual(p()["dock"], "bottom")
        cfg.mini_overlay_dock = "bad"
        self.assertEqual(p()["dock"], "right")
        # 引擎快照：空场 []；广播发送灰“播”；只听无源灰“听”
        from audiomixing import engine as engine_mod

        n = engine_mod.AudioMixingNode(_config_stub(name="t", node_id="node-ov"),
                                       audio_port=free_udp_port(),
                                       discovery_port=free_udp_port(), simulate=True)
        try:
            self.assertEqual(n.overlay_items(), [])
            n.config.broadcast = True
            n.config.listen = False
            self.assertEqual(n.overlay_items(),
                             [{"key": "b:tx", "label": "播", "color": 0}])
            n.config.broadcast = False
            n.config.listen = True
            self.assertEqual(n.overlay_items(),
                             [{"key": "l:wait", "label": "听", "color": 0}])
        finally:
            n.stop()

    def test_pc_monitor_buttons_firewall_feedback_and_diagnose_cooldown(self) -> None:
        """★ 2.59.1：监控左栏三键重排（放行防火墙/我要报官移入设置）；诊断原地显示+10秒置灰；防火墙有进度结果。"""
        html = self._read("audiomixing/ui/index.html")
        start = html.index('id="monitorRail"')
        rail = html[start:html.index('</div>', start)]
        self.assertNotIn('onclick="runFirewall()"', rail, "放行防火墙应从监控左栏移走")
        self.assertNotIn('onclick="reportBug()"', rail, "我要报官应从监控左栏移走")
        self.assertIn('id="monitorDiagnose"', rail)
        self.assertIn("monitorShowDiagnose(this)", rail)
        self.assertLess(rail.index("恢复声音"), rail.index("monitorDiagnose"))
        self.assertLess(rail.index("monitorDiagnose"), rail.index("重载监控"))
        # 2.59.2：放行防火墙/我要报官/诊断/恢复声音改由左栏「工具」「设置」分组直接进入
        nav = html[html.index('id="pageTabs"'):html.index('</nav>', html.index('id="pageTabs"'))]
        self.assertIn('onclick="runFirewall()"', nav)
        self.assertIn('onclick="reportBug()"', nav)
        # 诊断按钮：原地把监控 iframe 切到诊断（不 setRail/不切页），并置灰 10 秒
        f_start = html.index("function monitorShowDiagnose")
        f_end = html.index("function reloadMonitor", f_start)
        fn = html[f_start:f_end]
        self.assertIn("f.setAttribute('src', diagnoseEmbedSrc())", fn)
        self.assertNotIn("setRail(", fn)
        self.assertNotIn("scrollTo", fn)
        self.assertIn("btn.disabled = true", fn)
        self.assertIn("}, 10000);", fn)
        self.assertIn(".monitor-act:disabled{opacity:.42;filter:grayscale(1)", html)
        # 放行防火墙：界面轮询结果，显示进行中/成功/失败
        self.assertIn("let firewallBusy = false;", html)
        self.assertIn("api('/api/firewall/result')", html)
        self.assertIn("st.state === 'running'", html)
        self.assertIn("'防火墙放行完成'", html)
        self.assertIn("st.state === 'fail'", html)

    def test_pc_sidebar_layout_matches_sketch_and_advanced_visible(self) -> None:
        """★ 2.59.7：左栏按图排布（工具→诊断两列 12 节点、设置→9 节点）；大标题点击跳转；高级设置 5 块直接展开显示。"""
        html = self._read("audiomixing/ui/index.html")
        nav_start = html.index('id="pageTabs"')
        nav = html[nav_start:html.index('</nav>', nav_start)]
        names = ["本机状态", "设备与路由", "广播", "声音总控", "域", "工具",
                 "放行防火墙", "诊断",
                 "进程", "适配", "本机", "对端", "路由", "发送端",
                 "快速上手自检", "接收端", "播放端", "蓝牙", "网络自检", "最近日志",
                 "恢复声音", "设置",
                 "外观与主题", "节点名称", "迷你悬浮窗", "开机自启动", "点对点链路", "高级设置",
                 "端口设置", "版本与运行", "设备关系图",
                 "我要报官", "手机端二维码", "自动化"]
        # ★ 2.59.5：按真实 button 文本顺序核对（注释/标题里的同名文字不参与排序）
        got = []
        for part in nav.split("<button")[1:]:
            body = part.split(">", 1)[1].split("</button>", 1)[0]
            if "<span" in body:
                body = body.split("<span", 1)[0]
            label = body.strip()
            if label:
                got.append(label)
        self.assertEqual(got, names, "左栏顺序应与用户图2/图3一致：%r" % got)
        self.assertIn('class="rail-group open" id="railGroupTools"', nav)
        self.assertIn('class="rail-group open" id="railGroupSettings"', nav)
        self.assertIn("toggleRailGroup('railGroupTools')", nav)
        # ★ 2.59.8（用户图1）：大标题保留跳转，同时恢复右侧 ▼ 展开/收起按键（设置/诊断/工具都可折叠）
        self.assertIn('id="railSettingsTitle"', nav)
        self.assertIn('onclick="openSettingsTitle()"', nav)
        self.assertIn('id="railDiagTitle"', nav)
        self.assertIn('onclick="openDiagTitle()"', nav)
        self.assertIn("toggleRailGroup('railGroupSettings')", nav)
        self.assertIn("toggleRailGroup('railDiagSub')", nav)
        self.assertIn('id="railSettingsHead"', nav)
        self.assertIn('id="railDiagHead"', nav)
        self.assertEqual(nav.count('class="rail-head-ar"'), 2)
        self.assertEqual(nav.count('<span class="ar">▼</span>'), 3)  # 工具 + 诊断 + 设置 三颗展开箭头
        self.assertIn('id="railDiagSub"', nav)
        self.assertIn('data-tab="report"', nav)
        self.assertIn('data-tab="qr" onclick="setRail(\'qr\')"', nav)
        # ★ 2.59.5（用户图2/图3）：设置组不再放「通用设置」总入口，直接放分区小标题
        self.assertNotIn('通用设置</button>', nav)
        self.assertNotIn('id="railVer"', html)
        self.assertEqual(nav.count('class="tab rail-diag-btn"'), 12)
        self.assertEqual(nav.count('data-diag-target="'), 12)
        self.assertEqual(nav.count('rail-set-btn'), 9)
        self.assertEqual(nav.count('data-target="'), 9)
        self.assertIn('onclick="runFirewall()"', nav)
        self.assertIn('onclick="recoverAudio()"', nav)
        self.assertIn('onclick="reportBug()"', nav)
        # ★ 2.59.7（用户问题4：图3没有隐藏的必要）：高级设置 5 块直接展开（无 details/折叠），左栏只留一颗「高级设置」定位
        self.assertNotIn('<details class="more" id="advancedSettings"', html)
        self.assertNotIn('id="advancedSettings"', html)
        self.assertNotIn('set-fold', html)
        self.assertIn("<h2>通用设置</h2>", html)
        card = html[html.index('id="cardSettings"'):html.index('data-card="ports"', html.index('id="cardSettings"'))]
        self.assertNotIn("<details", card, "设置页不应再有折叠 details（用户：图3没有隐藏的必要）")
        block_ids = ["setsec-token", "setsec-audio", "setsec-autostart", "setsec-usb", "setsec-mcp"]
        block_titles = {
            "setsec-token": "局域网令牌",
            "setsec-audio": "声音与编码",
            "setsec-autostart": "启动方式",
            "setsec-usb": "USB 连接（进阶）",
            "setsec-mcp": "AI 控制（MCP）",
        }
        for fid in block_ids:
            self.assertIn('<div class="set-block set-sec" id="%s">' % fid, card)
            self.assertIn('<div class="set-bh">%s</div>' % block_titles[fid], card)
        block_at = card.index('<div class="set-block set-sec" id="setsec-token">')
        head, adv = card[:block_at], card[block_at:]
        for common in ('id="setMiniOverlay"', 'id="setMiniOverlayInteractive"', 'id="setMiniOverlayOpacity"',
                       'id="setLaunchAtLogin"', 'id="linkPrefSeg"', 'id="setName"'):
            self.assertIn(common, head, "常用项应直接显示在高级块外面：%s" % common)
            self.assertNotIn(common, adv, "常用项不应混进高级块：%s" % common)
        # 每块拆出来的分区里放对控件（不再是一个大桶、也不再折叠隐藏）
        def block_html(fid):
            start = card.index('<div class="set-block set-sec" id="%s">' % fid)
            nxt = card.find('<div class="set-block set-sec"', start + 10)
            return card[start:nxt if nxt >= 0 else len(card)]
        expect_in_block = {
            "setsec-token": ('id="setLanToken"', 'id="copyLanTokenBtn"', 'id="rotateLanTokenBtn"'),
            "setsec-audio": ('id="setJitter"', 'id="setCodec"', 'id="setSilentVolHint"', 'id="testBtn"'),
            "setsec-autostart": ('id="setAutostartMethod"', 'id="setAutostartMethodHint"'),
            "setsec-usb": ('id="setUsbAuto"', 'id="setUsbTether"', 'id="setUsbAutoHint"'),
            "setsec-mcp": ('id="mcpConfigBox"', 'id="mcpConfigPre"', 'id="mcpConfigHint"'),
        }
        for fid, ids in expect_in_block.items():
            body = block_html(fid)
            for cid in ids:
                self.assertIn(cid, body, "技术项应在 %s 分区里：%s" % (fid, cid))
        # 长说明改用 .note（简洁档自动隐藏）
        self.assertIn('详细说明：置顶', head)
        self.assertIn('<div class="note" style="font-size:12px;opacity:.8">', head)
        self.assertIn(".set-block>.set-bh", html)
        self.assertIn("html:not(.fullui) .kitprefs .kitrow:nth-child(4)", html)
        self.assertIn("html:not(.fullui) .kitprefs .kitcolor", html)
        self.assertIn("html:not(.fullui) .kitprefs .kitlbl", html)
        self.assertIn('html:not(.fullui) .card[data-card="ports"]', html)
        self.assertIn('html:not(.fullui) .card[data-card="rel"]', html)
        self.assertIn('html:not(.fullui) .rail-set-btn[data-target="settingsPorts"]', html)
        self.assertIn('html:not(.fullui) .rail-set-btn[data-target="settingsRel"]', html)
        # 关键控件全页唯一，避免搬家后重复 id 导致 JS 取错
        self.assertEqual(html.count('id="setLaunchAtLogin"'), 1)
        self.assertEqual(html.count('id="linkPrefSeg"'), 1)
        self.assertEqual(html.count('id="setMiniOverlay"'), 1)
        # 设置页主体不再重复放这些按钮，只保留音箱测试
        for gone in ('onclick="runFirewall()"', 'onclick="reportBug()"',
                     "onclick=\"setRail('diagnose')\"", 'onclick="recoverAudio()"'):
            self.assertNotIn(gone, card, "设置页不应再重复放置：%s" % gone)
        self.assertIn('id="testBtn"', card)
        # 分组默认可折叠、进入分组页面自动展开
        self.assertIn(".rail-tabs .rail-group:not(.open) .rail-sub{display:none}", html)
        # 子按钮不能用 .sub 类：简洁档有全局规则 html:not(.fullui) .sub{display:none} 会把它藏掉
        self.assertNotIn('class="tab sub"', nav)
        self.assertIn('class="tab rail-sub-btn"', nav)
        self.assertIn(".rail-tabs .tab.rail-sub-btn.on", html)
        self.assertIn("expandRailGroupForPane(activePane)", html)
        self.assertIn("initRailGroups();", html)
        self.assertIn("localStorage.setItem('wl-group-' + id", html)

    def test_pc_settings_section_titles_click_jump_dblclick_hide(self) -> None:
        """★ 2.59.7（用户问题2/3/4/5）：设置大标题点击打开设置页顶；小节点单击/双击=跳转+高亮（不再隐藏/变淡）；
        高级设置 5 块直接展开显示；节点精简为 9 颗。"""
        html = self._read("audiomixing/ui/index.html")
        self.assertNotIn('id="settingsTocFold"', html)
        self.assertNotIn('set-toc-btn', html)
        self.assertNotIn('>通用设置</button>', html)
        nav_start = html.index('id="pageTabs"')
        nav = html[nav_start:html.index('</nav>', nav_start)]
        grp = nav[nav.index('id="railGroupSettings"'):]
        self.assertIn('id="railSettingsTitle"', grp)
        self.assertIn('onclick="openSettingsTitle()"', grp)
        # ★ 2.59.8（用户图1）：设置大标题保留跳转 + 右侧 ▼ 展开/收起按键
        self.assertIn('id="railSettingsHead"', grp)
        self.assertIn("toggleRailGroup('railGroupSettings')", grp)
        self.assertIn('class="rail-head-ar"', grp)
        self.assertIn('<span class="ar">▼</span>', grp)
        self.assertIn('aria-expanded="true"', grp)
        targets = ["setsec-appearance", "setsec-name", "setsec-overlay", "setsec-launch",
                   "setsec-link", "setsec-token", "settingsPorts", "settingsVersion", "settingsRel"]
        labels = ["外观与主题", "节点名称", "迷你悬浮窗", "开机自启动", "点对点链路",
                  "高级设置", "端口设置", "版本与运行", "设备关系图"]
        for t, label in zip(targets, labels):
            self.assertIn('rail-sub-btn rail-set-btn" type="button" data-target="%s"' % t, grp,
                          "左栏设置分区小标题缺少：%s" % t)
            self.assertIn('>%s</button>' % label, grp, "左栏设置分区小标题文案缺少：%s" % label)
            self.assertIn('id="%s"' % t, html, "设置小标题目标不存在：%s" % t)
        positions = [grp.index('>%s</button>' % label) for label in labels]
        self.assertEqual(positions, sorted(positions), "左栏设置分区小标题顺序应与图3一致")
        self.assertEqual(grp.count('data-target="'), 9)
        self.assertNotIn('aria-pressed', grp)
        self.assertIn('单击跳转到本分区', grp)
        self.assertNotIn('双击隐藏', grp)
        # 分区容器都带 set-sec；高级拆出的 5 块直接是 div.set-block.set-sec（不再 details 折叠）
        for sec_id in ("setsec-appearance", "setsec-name", "setsec-overlay", "setsec-launch",
                       "setsec-link", "settingsPorts", "settingsVersion", "settingsRel"):
            self.assertRegex(html, r'<[^>]*id="%s"[^>]*>' % sec_id)
            self.assertIn('set-sec', html[max(0, html.index('id="%s"' % sec_id) - 80):html.index('id="%s"' % sec_id)])
        for fid in ("setsec-token", "setsec-audio", "setsec-autostart", "setsec-usb", "setsec-mcp"):
            self.assertIn('<div class="set-block set-sec" id="%s">' % fid, html)
            self.assertNotIn('<details class="set-fold set-sec" id="%s"' % fid, html)
        self.assertNotIn('id="advancedSettings"', html)
        # 交互脚本：单击立即跳转+高亮；大标题点击打开设置页顶；不再有双击隐藏/off/pending 延迟
        self.assertIn("document.querySelectorAll('.rail-set-btn')", html)
        self.assertIn("btn.addEventListener('click', function(){ setTocJump(btn); });", html)
        for token in ("function setTocJump", "function openSettingsTitle", "scrollIntoView",
                      "if(activePane !== 'ver') setRail('ver'); else applyPane();",
                      "data-target", "activeSetTarget", "railSettingsTitle",
                      "const setTitleOn = activePane === 'ver' && !hit;",
                      "setHead.classList.toggle('on', setTitleOn);",
                      "setHeadWrap.classList.toggle('on', setTitleOn);",
                      ".set-sec.flash{animation:setSecFlash 1.2s ease}"):
            self.assertIn(token, html, "设置小标题交互缺少：%s" % token)
        for gone in ("function setTocHide", "setTocHide(btn)", ".set-sec.is-hidden", ".rail-set-btn.off",
                     "pending = setTimeout(function(){ pending = null; const b = pendingBtn"):
            self.assertNotIn(gone, html, "设置分区不应再有隐藏/延迟逻辑：%s" % gone)

    def test_monitor_comfyui_graph_octilinear_and_data_volume(self) -> None:
        """★ 2.59.22：监控页内置关系图保留原设置页关系图；折线只走 8 方向并标实时/累计数据量。"""
        import os
        import re
        import shutil
        import subprocess
        import tempfile
        from audiomixing import webui

        index = self._read("audiomixing/ui/index.html")
        self.assertIn('id="settingsRel"', index, "原设置页关系图必须保留")
        self.assertIn("function relPath", index)
        mon = webui.monitor_html()
        for token in ('id="monRelCard"', 'id="monRelWrap"', 'id="monRelSvg"',
                      'function monOctPoints', 'function monBuildGraph', 'function monEdgeSvg',
                      '累计 ', '8 方向折线', 'monln', 'monlabel', 'mon-arr-',
                      'Ctrl+滚轮缩放', 'renderMonRel(d, rows)',
                      'data-monview', 'am-monitor-view', 'marker-start=',
                      'html[data-monview="text"] #monRelCard{display:none!important}'):
            self.assertIn(token, mon, "监控关系图缺少：%s" % token)
        for token in ('id="monViewSplit"', 'id="monViewText"', 'id="monViewGraph"',
                      'function setMonitorView', 'am-monitor-view',
                      "&view=' + encodeURIComponent(monitorView)"):
            self.assertIn(token, index, "监控左栏文字/图像切换缺少：%s" % token)
        self.assertIn('"graph": graph,', self._read("audiomixing/webui.py"))

        node = shutil.which("node")
        if node:
            scripts = re.findall(r"<script>(.*?)</script>", mon, re.S)
            main = scripts[-1]
            pure = main[main.index("function monNorm"):main.index("function monArrowDefs")]
            js = """
function fmtBytes(n){
  if(n === null || n === undefined) return '不计量';
  if(n < 1024) return n + ' B';
  if(n < 1048576) return (n/1024).toFixed(1) + ' KB';
  if(n < 1073741824) return (n/1048576).toFixed(1) + ' MB';
  return (n/1073741824).toFixed(2) + ' GB';
}
function escHtml(v){ return String(v == null ? '' : v); }
var localOnly = false;
var monUserPos = {};
var MON_W = 190, MON_H = 104, MON_GX = 170, MON_GY = 26, MON_PAD = 28;
""" + pure + """
var d = {node:'PC', local_peak:0.5, graph:{
  node_id:'me', name:'PC',
  zone:{on:true, in_domain:true, mode:'public', state:2, server:false,
        public_members:[{node_id:'p1', name:'Phone', host:'10.0.0.2', online:true, zone_state:2, role:'member'}]},
  peers:[{node_id:'p1', name:'Phone', host:'10.0.0.2', online:true, zone_on:true, zone_state:2, zone_mode:'public'}],
  routes:[], bt:[]
}};
var rows = [
  {from:'Phone', to:'本机', channel:'域', state:'正在接收', bytes:1048576, rate_kbps:32.0},
  {from:'PC', to:'公域内设备（Phone）', channel:'域', state:'正在域内发声', bytes:2097152, rate_kbps:64.0},
  {from:'PC', to:'本机', channel:'Wi-Fi', state:'已配置 · 没有数据', bytes:0, rate_kbps:0}
];
var m = monBuildGraph(d, rows);
monAssignLanes(m);
monLayout(m);
if(m.edges.length !== 1) throw new Error('zone full-duplex should merge to 1 line, got ' + m.edges.length);
if(!m.edges[0].both) throw new Error('zone line must be bidirectional');
if(String(m.edges[0].l1).indexOf('双向 96.0 KB/s') < 0) throw new Error('missing duplex combined rate: ' + m.edges[0].l1);
if(String(m.edges[0].l2).indexOf('合计累计 3.0 MB') < 0) throw new Error('missing duplex cumulative: ' + m.edges[0].l2);
if(!m.zone || m.zone.members !== 2) throw new Error('zone frame should include self + member');
if(Math.round(m.nodes.self.outBytes) !== 2097152 || Math.round(m.nodes.self.inBytes) !== 1048576) throw new Error('node duplex totals wrong');
var bad = 0;
m.edges.forEach(function(e){
  var p = monEdgePath(m, e);
  if(!p || p.pts.length < 2) throw new Error('no path');
  for(var i = 1; i < p.pts.length; i++){
    var dx = Math.abs(p.pts[i][0] - p.pts[i-1][0]);
    var dy = Math.abs(p.pts[i][1] - p.pts[i-1][1]);
    if(!(dx < 0.01 || dy < 0.01 || Math.abs(dx - dy) < 0.05)) bad++;
  }
});
if(bad) throw new Error('off-octilinear segments: ' + bad);
console.log('OK');
"""
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as fh:
                fh.write(js)
                path = fh.name
            try:
                r = subprocess.run([node, path], capture_output=True, text=True, timeout=30)
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            self.assertIn("OK", r.stdout)

    def test_pc_diagnose_nodes_in_rail_two_columns_and_js(self) -> None:
        """★ 2.59.7（用户问题3/4/5）：诊断大标题点击打开诊断页顶；小节点精简为 12 个两列排，单击/双击=跳转+高亮（不再隐藏）；
        节点在 iframe 加载后按 DIAG_RAIL_KEEP 重建；诊断页内折叠在 railnav 下隐藏（监控原地保留）。"""
        html = self._read("audiomixing/ui/index.html")
        # ★ 拆分：render_diagnose_html 已迁到 audiomixing/web_pages/diagnose.py，断言原样保留。
        webui = self._read("audiomixing/web_pages/diagnose.py")
        nav_start = html.index('id="pageTabs"')
        nav = html[nav_start:html.index('</nav>', nav_start)]
        self.assertIn('id="railDiagSub"', nav)
        self.assertIn('id="railDiagTitle"', nav)
        self.assertIn('onclick="openDiagTitle()"', nav)
        # ★ 2.59.8（用户图1）：诊断大标题保留跳转 + 右侧 ▼ 展开/收起按键
        self.assertIn("toggleRailGroup('railDiagSub')", nav)
        self.assertIn('class="rail-head-ar"', nav)
        self.assertIn('id="railDiagHead"', nav)
        self.assertIn('id="railDiagGrid"', nav)
        # 两列网格 + 小按钮样式（不再有 .off）
        self.assertIn(".rail-diag-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))", html)
        for token in (".rail-tabs .tab.rail-diag-btn.abn{color:var(--warn)",
                      ".rail-tabs .tab.rail-diag-btn.on{",
                      ".rail-tabs .rail-diag-block:not(.open) .rail-diag-grid{display:none}",
                      ".rail-tabs .rail-head-split>.rail-head-ar .ar{font-size:10px;color:inherit;transition:transform .18s}",
                      ".rail-tabs .rail-group:not(.open) .rail-head-split>.rail-head-ar .ar{transform:rotate(-90deg)}"):
            self.assertIn(token, html, "诊断左栏样式缺少：%s" % token)
        self.assertNotIn(".rail-diag-btn.off", html)
        expected = [("sec-0", "进程"), ("sec-1", "适配"), ("sec-2", "本机"), ("sec-3", "对端"),
                    ("sec-5", "路由"), ("sec-6", "发送端"), ("sec-8", "快速上手自检"),
                    ("sec-9", "接收端"), ("sec-10", "播放端"), ("sec-12", "蓝牙"),
                    ("sec-13", "网络自检"), ("sec-16", "最近日志")]
        grid = nav[nav.index('id="railDiagGrid"'):]
        positions = []
        for target, label in expected:
            pat = 'class="tab rail-diag-btn" type="button" data-diag-target="%s"' % target
            self.assertIn(pat, grid, "左栏诊断节点缺少：%s" % target)
            self.assertIn('>%s</button>' % label, grid, "左栏诊断节点文案缺少：%s" % label)
            positions.append(grid.index('>%s</button>' % label))
        self.assertEqual(positions, sorted(positions), "左栏诊断节点顺序应与图一一致")
        self.assertEqual(grid.count('class="tab rail-diag-btn"'), 12)
        self.assertNotIn('aria-pressed', grid)
        # railnav=1：主控制台里隐藏诊断页内折叠（监控原地加载不带该参数，仍保留页内折叠）
        self.assertIn("function diagnoseEmbedSrc(railnav)", html)
        self.assertIn("railnav=1", html)
        self.assertIn("f.setAttribute('src', diagnoseEmbedSrc(true))", html)
        self.assertIn("f.setAttribute('src', diagnoseEmbedSrc())", html)  # monitorShowDiagnose 仍是页内折叠
        self.assertIn('if(location.search.indexOf("railnav=1")>=0)document.documentElement.classList.add("railnav")', webui)
        self.assertIn("html.railnav .diag-fold{display:none!important}", webui)
        # 交互脚本：iframe 加载后按 DIAG_RAIL_KEEP 重建；单击跳转+高亮；无隐藏/延迟
        for token in ("var DIAG_RAIL_KEEP = ['sec-0','sec-1','sec-2','sec-3','sec-5','sec-6','sec-8','sec-9','sec-10','sec-12','sec-13','sec-16']",
                      "DIAG_RAIL_KEEP.indexOf(id) < 0", "function syncDiagRail", "function doDiagJump",
                      "function diagJump", "function openDiagTitle", "doc.querySelectorAll('.grid .sec')",
                      ".sec-h .sec-t", "tone-warn", "data-diag-target", "pendingDiagJump",
                      "if(activePane !== 'diagnose') setRail('diagnose'); else applyPane();",
                      "f.addEventListener('load', function(){ try{ syncDiagRail(); }catch(e){} })",
                      "closest('.rail-diag-btn')", "diagJump(btn);", "scrollIntoView",
                      "const diagTitleOn = activePane === 'diagnose' && !hit;",
                      "diagHead.classList.toggle('on', diagTitleOn);",
                      "diagHeadWrap.classList.toggle('on', diagTitleOn);"):
            self.assertIn(token, html, "诊断左栏交互缺少：%s" % token)
        for gone in ("diagHide", "diagHidden", "setDiagBtnState",
                     "pending = setTimeout(function(){ pending = null; var b = pendingBtn"):
            self.assertNotIn(gone, html, "诊断分区不应再有隐藏/延迟逻辑：%s" % gone)
        # 分组：工具/诊断/设置都可折叠（▼ 按键），折叠状态存 localStorage；进入对应页面/点大标题自动展开
        self.assertIn("['railGroupTools', 'railDiagSub', 'railGroupSettings'].forEach", html)
        self.assertIn("ids = ['railGroupTools', 'railDiagSub']", html)
        self.assertIn("else if(pane === 'ver' || pane === 'qr' || pane === 'report') ids = ['railGroupSettings'];", html)
        self.assertIn("setHeadWrap.classList.toggle('on', setTitleOn)", html)
        self.assertIn("diagHeadWrap.classList.toggle('on', diagTitleOn)", html)
        self.assertIn("if(ar) ar.setAttribute('aria-expanded', open ? 'true' : 'false');", html)

    def test_pc_autostart_click_writes_when_real_state_missing_and_refreshes_button(self) -> None:
        """★ 2.59.7（用户图1）：配置里 launch_at_login 已是 true 但真实注册表/快捷方式没有时，
        顶层按钮点一下不能只弹成功提示（旧逻辑因配置已是 true 跳过写入，按钮一直显示关、提示假成功）。"""
        from audiomixing import webui
        html = self._read("audiomixing/ui/index.html")
        for token in ("if(!!asc.enabled === wantOn) toast(wantOn ? '已开启开机自启动' : '已关闭开机自启动', 'ok');",
                      "开机自启动没有生效：", "renderTopLaunch(asc);"):
            self.assertIn(token, html)

        class _Cfg:
            def __init__(self):
                self.launch_at_login = True   # 旧配置说已开，但真实注册表/启动项没有
                self.autostart_method = "registry"
                self.web_port = 17800
                self.audio_port = 17831
                self.broadcast_port = 17832
                self.discovery_port = 17830
                self._pending_ports = None
                self.saved = False

            def save(self, path=None, strict=False):
                self.saved = True

            def to_json(self):
                return {"launch_at_login": self.launch_at_login,
                        "autostart_method": self.autostart_method}

        class _Node:
            def __init__(self):
                self.config = _Cfg()
                self.name = "t"
                self.beacon = None
                self.receiver = types.SimpleNamespace(buffers={})

            def refresh_devices(self, force=False):
                pass

            def apply_routes(self):
                pass

        api = webui.AudioMixingApi.__new__(webui.AudioMixingApi)
        api.node = _Node()
        api._pending_ports = None
        calls = []

        def _write(enabled, method="registry"):
            calls.append((bool(enabled), method))
            return True, ""

        with mock.patch.object(webui, "autostart_state",
                               return_value={"enabled": False, "ok": False, "problem": ""}), \
                mock.patch.object(webui, "set_windows_autostart", side_effect=_write), \
                mock.patch.object(webui, "normalize_autostart", return_value={"ok": True}):
            out = api._apply_settings_payload({"launch_at_login": True}, {"completed": False})
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(calls, [(True, "registry")],
                         "配置已是 true 但注册表实际没有时必须补写，不能跳过写入导致按钮永远显示关")
        self.assertTrue(api.node.config.saved)
        calls.clear()
        with mock.patch.object(webui, "autostart_state",
                               return_value={"enabled": True, "ok": True, "problem": ""}), \
                mock.patch.object(webui, "set_windows_autostart", side_effect=_write), \
                mock.patch.object(webui, "normalize_autostart", return_value={"ok": True}):
            api._apply_settings_payload({"launch_at_login": True}, {"completed": False})
        self.assertEqual(calls, [], "真实状态已生效时不应重复写注册表")

    def test_pc_sidebar_adaptive_width_and_trae_scrollbar(self) -> None:
        """★ 2.59.9（用户）：左栏宽度自适应加宽（不再写死 172px，无横向滚动条）；滚动条改成 TRAE 风细圆角、跟随主题。"""
        html = self._read("audiomixing/ui/index.html")
        # ★ 拆分：诊断页 HTML 已迁到 audiomixing/web_pages/diagnose.py，断言原样保留。
        webui = self._read("audiomixing/web_pages/diagnose.py")
        # 左栏：clamp 自适应宽度 + 只纵向滚动
        self.assertIn("width:clamp(204px,18vw,256px)", html)
        self.assertIn("overflow-y:auto;overflow-x:hidden", html)
        self.assertNotIn("flex:0 0 172px", html)
        # 响应式窄屏仍回到横向全宽，不被固定宽度限制
        self.assertIn(".rail{flex:1 1 auto;width:auto;flex-direction:row", html)
        # TRAE 风滚动条：9px、透明轨道、半透明圆角滑块（主题变量 --surf-rgb）、无箭头、无角落块
        for token in ("::-webkit-scrollbar{width:9px;height:9px}",
                      "::-webkit-scrollbar-track{background:transparent}",
                      "::-webkit-scrollbar-thumb{background:rgba(var(--surf-rgb),.16);border-radius:999px;border:2px solid transparent;background-clip:content-box}",
                      "::-webkit-scrollbar-thumb:hover{background:rgba(var(--surf-rgb),.3);border:2px solid transparent;background-clip:content-box}",
                      "::-webkit-scrollbar-corner{background:transparent}",
                      "::-webkit-scrollbar-button{display:none;width:0;height:0}"):
            self.assertIn(token, html, "主面板滚动条样式缺少：%s" % token)
        # 诊断嵌入页同样使用这套细滚动条（用带兜底的 --surf-rgb）
        for token in ("::-webkit-scrollbar{width:9px;height:9px}",
                      "::-webkit-scrollbar-thumb{background:rgba(var(--surf-rgb,255,255,255),.16);border-radius:999px;border:2px solid transparent;background-clip:content-box}",
                      "::-webkit-scrollbar-corner{background:transparent}",
                      "::-webkit-scrollbar-button{display:none;width:0;height:0}"):
            self.assertIn(token, webui, "诊断页滚动条样式缺少：%s" % token)


class TestPublicUiSkinAndApiV1(unittest.TestCase):
    """2026-12-27：PC 端换肤/自定义 UI 与公开 API v1 回归。"""

    _ENV_KEYS = ("AUDIOMIXING_SKIN", "AUDIOMIXING_NO_SKIN",
                 "AUDIOMIXING_API_ADMIN", "AUDIOMIXING_HEADLESS", "AUDIOMIXING_HOME")

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in self._ENV_KEYS}
        self.home = _mkdtemp(prefix="am-public-ui-")
        os.environ["AUDIOMIXING_HOME"] = str(self.home)
        for key in self._ENV_KEYS:
            if key != "AUDIOMIXING_HOME":
                os.environ[key] = ""
        self._real_list_all = audio_base.list_all_devices
        audio_base.list_all_devices = lambda: []
        self._uis: list = []
        self._nodes: list = []
        self._orig_ui_start = None

    def tearDown(self) -> None:
        for ui in reversed(self._uis):
            try:
                ui.stop()
            except Exception:
                pass
        for node in reversed(self._nodes):
            try:
                node.stop()
            except Exception:
                pass
        audio_base.list_all_devices = self._real_list_all
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _skin(self, skin_id: str, manifest: dict, files: dict | None = None):
        root = self.home / "skins" / skin_id
        root.mkdir(parents=True, exist_ok=True)
        (root / "skin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        for rel, content in (files or {}).items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8")
        return root

    def _node(self):
        cfg = Config()
        cfg.node_id = "self-node"
        cfg.name = "本机"
        cfg.routes = []
        cfg.codec = "pcm_s16"
        cfg.zone_on = False
        node = AudioMixingNode(cfg, audio_port=free_udp_port(),
                               discovery_port=free_udp_port(), simulate=True)
        node.devices = []
        self._nodes.append(node)
        return node

    def _ui(self, node):
        from audiomixing.webui import WebUI
        ui = WebUI(node, host="127.0.0.1", port=_free_tcp_pair())
        ui.api.update_manager.start = lambda: None
        port = ui.start()
        self._uis.append(ui)
        return ui, "http://127.0.0.1:%d" % port

    def _req(self, base: str, method: str, path: str, body=None, *,
             raw: bytes | None = None, headers: dict | None = None):
        data = raw if raw is not None else (
            None if body is None else json.dumps(body).encode("utf-8"))
        req = urllib.request.Request(base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def test_skin_manifest_validation_tokens_css_and_safety(self) -> None:
        from audiomixing import skins

        self._skin("demo", {
            "schema": 1, "api": 1, "name": "演示皮肤", "version": "1.0",
            "tokens": {"--accent": "#ff5500", "--bg": "#101010"},
            "css": ["theme.css"], "index": "index.html",
        }, {
            "theme.css": "body{background:var(--bg);}",
            "index.html": "<!doctype html><html><head><title>X</title></head><body>DEMO</body></html>",
            "app.js": "console.log('skin');",
            "sub/logo.svg": "<svg xmlns='http://www.w3.org/2000/svg'></svg>",
            ".secret.js": "hidden",
            "payload.exe": "MZ",
        })
        self.assertIsNone(skins.active_skin(), "未启用皮肤时不能影响默认 UI")
        self.assertEqual(skins.inject_skin_css("<html><head></head></html>"),
                         "<html><head></head></html>", "无皮肤时不应改写内置页面")
        listed = skins.list_skins()
        self.assertEqual([row["id"] for row in listed["skins"]], ["demo"])
        self.assertTrue(listed["skins"][0]["compatible"])
        self.assertTrue(listed["skins"][0]["has_ui"])
        state = skins.set_active_skin("demo")
        self.assertEqual(state["active"], "demo")
        self.assertIn('"active": "demo"',
                      (self.home / "ui_skin.json").read_text(encoding="utf-8"))
        css, skin = skins.skin_css()
        self.assertIn("--accent:#ff5500 !important;", css)
        self.assertIn("body{background:var(--bg);}", css)
        self.assertEqual(skin["id"], "demo")
        injected = skins.inject_skin_css("<html><head><title>T</title></head></html>")
        self.assertIn('id="audiomixing-skin-css"', injected)
        self.assertIn('href="/skin/active.css?v=', injected)
        self.assertLess(injected.index("audiomixing-skin-css"), injected.index("</head>"))
        full = skins.full_ui_html()
        self.assertIsNotNone(full)
        html_text, _ = full
        self.assertIn('<base href="/skin/demo/">', html_text)
        self.assertIn("DEMO", html_text)
        self.assertIn('id="audiomixing-skin-css"', html_text)
        asset = skins.serve_asset("demo", "app.js")
        self.assertEqual(asset[0], b"console.log('skin');")
        self.assertEqual(asset[1], "application/javascript; charset=utf-8")
        self.assertIsNone(skins.serve_asset("demo", "../secret.txt"))
        self.assertIsNone(skins.serve_asset("demo", ".secret.js"))
        self.assertIsNone(skins.serve_asset("demo", "payload.exe"))
        self.assertIsNone(skins.serve_asset("demo", "nope.jpg"))
        self.assertIsNone(skins.serve_asset("../demo", "app.js"))
        with self.assertRaises(skins.SkinError):
            skins.validate_skin_id("../evil")

        os.environ["AUDIOMIXING_NO_SKIN"] = "1"
        self.assertIsNone(skins.active_skin(), "安全模式必须禁用全部第三方皮肤")
        self.assertTrue(skins.list_skins()["disabled"])
        os.environ["AUDIOMIXING_NO_SKIN"] = ""
        os.environ["AUDIOMIXING_SKIN"] = "demo"
        self.assertEqual(skins.active_skin_id(), "demo")
        os.environ["AUDIOMIXING_SKIN"] = "missing"
        self.assertEqual(skins.active_skin_id(), "", "环境变量指向不存在的皮肤时回退内置 UI")
        os.environ["AUDIOMIXING_SKIN"] = ""

        bad_cases = {
            "bad-api": ({"schema": 1, "api": 2}, "API v2"),
            "bad-token": ({"schema": 1, "tokens": {"--x": "red;}</style>"}}, "tokens"),
            "bad-css": ({"schema": 1, "css": ["../escape.css"]}, "跳出"),
            "bad-schema": ({"schema": 2}, "schema"),
            "missing-css": ({"schema": 1, "css": ["none.css"]}, "不存在"),
        }
        for skin_id, (manifest, _needle) in bad_cases.items():
            self._skin(skin_id, manifest)
            self.assertIsNone(skins.get_skin(skin_id), skin_id)
            with self.assertRaises(skins.SkinError, msg=skin_id):
                skins.set_active_skin(skin_id)
        listed = skins.list_skins()
        errors = {row["id"]: row for row in listed["skins"] if not row["compatible"]}
        self.assertEqual(set(errors), set(bad_cases))
        self.assertIn("API v2", errors["bad-api"]["error"])
        self.assertIn("tokens", errors["bad-token"]["error"])
        self.assertIn("跳出", errors["bad-css"]["error"])
        self.assertIn("schema", errors["bad-schema"]["error"])
        self.assertIn("不存在", errors["missing-css"]["error"])
        # 停用后必须回到内置 UI，且状态文件落成空 active
        self.assertEqual(skins.set_active_skin("")["active"], "")
        self.assertIsNone(skins.active_skin())
        self.assertIsNone(skins.full_ui_html())

    def test_http_skin_activation_builtin_injection_and_custom_page(self) -> None:
        self._skin("cssonly", {
            "schema": 1, "tokens": {"--accent": "#00aa88"}, "css": ["a.css"],
        }, {"a.css": ".x{color:red}"})
        self._skin("full", {
            "schema": 1, "index": "index.html", "css": ["skin.css"],
        }, {
            "index.html": ("<!doctype html><html><head><title>Custom</title></head>"
                           "<body>CUSTOM_UI</body></html>"),
            "skin.css": "body{margin:0}",
            "app.js": "window.X=1;",
            "logo.svg": "<svg xmlns='http://www.w3.org/2000/svg'></svg>",
            ".hidden.js": "hidden",
        })
        self._skin("future", {"schema": 1, "api": 2})
        node = self._node()
        _ui, base = self._ui(node)

        status, _headers, body = self._req(base, "GET", "/")
        self.assertEqual(status, 200)
        builtin = body.decode("utf-8")
        self.assertNotIn("audiomixing-skin-css", builtin)
        status, _headers, _body = self._req(base, "GET", "/skin/active.css")
        self.assertEqual(status, 404)

        status, _headers, body = self._req(base, "GET", "/api/v1/skins")
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["active"], "")
        ids = sorted(row["id"] for row in payload["data"]["skins"])
        self.assertEqual(ids, ["cssonly", "full", "future"])
        future = [row for row in payload["data"]["skins"] if row["id"] == "future"][0]
        self.assertFalse(future["compatible"])

        status, _headers, body = self._req(
            base, "PUT", "/api/v1/skins/active", {"active": "cssonly"})
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body.decode("utf-8"))["data"]["active"], "cssonly")
        status, _headers, body = self._req(base, "GET", "/")
        page = body.decode("utf-8")
        self.assertIn("局域网声音投射", page, "只有 CSS 的皮肤必须保留内置页面")
        self.assertIn('id="audiomixing-skin-css"', page)
        status, headers, body = self._req(base, "GET", "/skin/active.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("Content-Type", ""))
        self.assertIn("--accent:#00aa88 !important;", body.decode("utf-8"))
        status, _headers, body = self._req(base, "GET", "/listen")
        self.assertIn('id="audiomixing-skin-css"', body.decode("utf-8"),
                      "手机收听页等内置 HTML 也要注入当前皮肤")

        status, _headers, body = self._req(
            base, "PUT", "/api/v1/skins/active", {"active": "full"})
        self.assertEqual(status, 200, body)
        status, _headers, body = self._req(base, "GET", "/")
        page = body.decode("utf-8")
        self.assertIn("CUSTOM_UI", page)
        self.assertNotIn("局域网声音投射", page)
        self.assertIn('<base href="/skin/full/">', page)
        status, _headers, body = self._req(base, "GET", "/skin/full/app.js")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"window.X=1;")
        status, headers, _body = self._req(base, "GET", "/skin/full/logo.svg")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", headers.get("Content-Type", ""))
        status, _headers, _body = self._req(base, "GET", "/skin/cssonly/a.css")
        self.assertEqual(status, 404, "未启用皮肤的目录不能被当作文件服务")
        status, _headers, _body = self._req(base, "GET", "/skin/full/.hidden.js")
        self.assertEqual(status, 404)
        status, _headers, _body = self._req(base, "GET", "/ui/audiomixing-sdk.js")
        self.assertEqual(status, 200)
        self.assertIn("AudioMixing", _body.decode("utf-8"))

        status, _headers, body = self._req(
            base, "PUT", "/api/v1/skins/active", {"active": "missing"})
        self.assertEqual(status, 400)
        err = json.loads(body.decode("utf-8"))
        self.assertFalse(err["ok"])
        self.assertEqual(err["error"]["code"], "invalid_skin")
        status, _headers, body = self._req(
            base, "PUT", "/api/v1/skins/active", {"active": "future"})
        self.assertEqual(status, 400, body)

        status, _headers, body = self._req(base, "DELETE", "/api/v1/skins/active")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body.decode("utf-8"))["data"]["active"], "")
        status, _headers, body = self._req(base, "GET", "/")
        self.assertIn("局域网声音投射", body.decode("utf-8"))
        status, _headers, _body = self._req(base, "GET", "/skin/active.css")
        self.assertEqual(status, 404)

    def test_public_api_v1_envelope_read_control_and_remote_auth(self) -> None:
        from audiomixing import webui

        node = self._node()
        ui, base = self._ui(node)

        status, _headers, body = self._req(base, "GET", "/api/v1/health")
        self.assertEqual(status, 200)
        health = json.loads(body.decode("utf-8"))
        self.assertTrue(health["ok"])
        self.assertEqual(health["data"]["app"], "audiomixing")
        self.assertEqual(health["data"]["api_version"], 1)
        self.assertIn("version", health["data"])

        status, _headers, body = self._req(base, "GET", "/api/v1/capabilities")
        caps = json.loads(body.decode("utf-8"))["data"]
        self.assertEqual(caps["api_version"], 1)
        self.assertFalse(caps["admin_enabled"])
        endpoints = {(row["method"], row["path"]): row for row in caps["endpoints"]}
        self.assertTrue(endpoints[("GET", "/api/v1/health")]["available"])
        self.assertFalse(endpoints[("POST", "/api/v1/firewall")]["available"],
                         "高危接口默认不可用")
        self.assertIn("Bearer", caps["auth"]["remote"])
        for method, path in (("GET", "/api/v1/app"), ("GET", "/api/v1/mic"),
                             ("GET", "/api/v1/guide"), ("POST", "/api/v1/report"),
                             ("POST", "/api/v1/token/rotate"),
                             ("POST", "/api/v1/bluetooth/always"),
                             ("POST", "/api/v1/monitor/disconnect")):
            self.assertIn((method, path), endpoints, "能力清单漏登记 %s %s" % (method, path))

        for path in ("/api/v1/status", "/api/v1/routes", "/api/v1/settings",
                     "/api/v1/app", "/api/v1/mic"):
            status, _headers, body = self._req(base, "GET", path)
            self.assertEqual(status, 200, path)
            env = json.loads(body.decode("utf-8"))
            self.assertTrue(env["ok"], path)
            self.assertIsInstance(env["data"], dict, path)
        status, _headers, body = self._req(base, "GET", "/api/v1/settings")
        self.assertIn("config", json.loads(body.decode("utf-8"))["data"])
        status, _headers, body = self._req(base, "GET", "/api/v1/routes")
        self.assertIn("routes", json.loads(body.decode("utf-8"))["data"])

        # 旧面板接口保持原语义：不套 v1 的 {ok,data} 信封
        status, _headers, body = self._req(base, "GET", "/api/routes")
        self.assertEqual(status, 200)
        legacy = json.loads(body.decode("utf-8"))
        self.assertIn("routes", legacy)
        self.assertNotIn("ok", legacy)

        status, _headers, body = self._req(
            base, "PUT", "/api/v1/routes", {"routes": []})
        self.assertEqual(status, 200, body)
        self.assertTrue(json.loads(body.decode("utf-8"))["ok"])

        with mock.patch("audiomixing.audio.apps.list_audio_apps",
                        return_value={"supported": False, "reason": "", "apps": []}):
            status, _headers, body = self._req(base, "GET", "/api/v1/multout?refresh=1")
            self.assertEqual(status, 200, body)
            multi = json.loads(body.decode("utf-8"))["data"]
            self.assertIn("devices", multi)
            self.assertIn("available", multi)
            self.assertIn("mics", multi)
            self.assertIn("capture", multi)
            with mock.patch.object(node, "set_multi_out") as set_multi:
                status, _headers, body = self._req(
                    base, "PUT", "/api/v1/multout",
                    {"devices": [{"device": "耳机 A", "gain": 0.8,
                                  "sources": [{"kind": "desktop"}]}],
                     "gain_only": True})
                self.assertEqual(status, 200, body)
                self.assertEqual(set_multi.call_count, 1)
                sent, = set_multi.call_args.args
                self.assertEqual(sent[0]["device"], "耳机 A")
                self.assertEqual(sent[0]["sources"], [{"kind": "desktop"}])
                self.assertTrue(set_multi.call_args.kwargs.get("gain_only"))
                # Studio 习惯用 outputs 命名；必须等价并保留 gain_only
                set_multi.reset_mock()
                status, _headers, body = self._req(
                    base, "PUT", "/api/v1/mix",
                    {"outputs": [{"device": "耳机 B", "gain": 0.5}], "gain_only": True})
                self.assertEqual(status, 200, body)
                sent2, = set_multi.call_args.args
                self.assertEqual(sent2[0]["device"], "耳机 B")
                self.assertTrue(set_multi.call_args.kwargs.get("gain_only"),
                                "outputs 别名不能把 gain_only 丢掉")

        status, _headers, body = self._req(base, "GET", "/api/v1/nope")
        self.assertEqual(status, 404)
        err = json.loads(body.decode("utf-8"))
        self.assertFalse(err["ok"])
        self.assertEqual(err["error"]["code"], "not_found")
        self.assertEqual(err["error"]["status"], 404)

        status, _headers, body = self._req(base, "POST", "/api/v1/routes/add", raw=b"{bad")
        self.assertEqual(status, 400)
        err = json.loads(body.decode("utf-8"))
        self.assertEqual(err["error"]["code"], "bad_request")

        status, _headers, body = self._req(base, "POST", "/api/v1/firewall", {})
        self.assertEqual(status, 403)
        err = json.loads(body.decode("utf-8"))
        self.assertFalse(err["ok"])
        self.assertEqual(err["error"]["code"], "admin_disabled",
                         "高危接口未开 AUDIOMIXING_API_ADMIN=1 时不能放行")

        # 远程请求必须带令牌；支持 X-AudioMixing-Token 与 Bearer 两种写法
        token = ui.api.access_token
        with mock.patch.object(webui, "_is_local_client", return_value=False):
            status, _headers, body = self._req(base, "GET", "/api/v1/health")
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(body.decode("utf-8"))["error"]["code"], "need_token")
            status, _headers, _body = self._req(
                base, "GET", "/api/v1/health",
                headers={"X-AudioMixing-Token": token})
            self.assertEqual(status, 200)
            status, _headers, _body = self._req(
                base, "GET", "/api/v1/health",
                headers={"Authorization": "Bearer " + token})
            self.assertEqual(status, 200)
            status, _headers, _body = self._req(
                base, "GET", "/api/v1/health",
                headers={"X-AudioMixing-Token": "wrong"})
            self.assertEqual(status, 403)

        os.environ["AUDIOMIXING_API_ADMIN"] = "1"
        status, _headers, body = self._req(base, "GET", "/api/v1/capabilities")
        caps = json.loads(body.decode("utf-8"))["data"]
        self.assertTrue(caps["admin_enabled"])
        endpoints = {(row["method"], row["path"]): row for row in caps["endpoints"]}
        self.assertTrue(endpoints[("POST", "/api/v1/firewall")]["available"])
        # 高危接口即使开了 admin，也必须仅限本机（远程带合法令牌也不行）
        token = ui.api.access_token
        with mock.patch.object(webui, "_is_local_client", return_value=False):
            status, _headers, body = self._req(
                base, "POST", "/api/v1/firewall", {},
                headers={"X-AudioMixing-Token": token})
            self.assertEqual(status, 403)
            self.assertEqual(json.loads(body.decode("utf-8"))["error"]["code"], "local_only")

    def test_headless_flag_parser_sdk_and_cmd_serve_environment(self) -> None:
        import audiomixing_launcher as launcher
        from audiomixing import cli

        self.assertTrue(launcher.headless_requested({"AUDIOMIXING_HEADLESS": "1"}))
        self.assertTrue(launcher.headless_requested({"AUDIOMIXING_HEADLESS": "true"}))
        self.assertFalse(launcher.headless_requested({}))
        self.assertFalse(launcher.headless_requested({"AUDIOMIXING_HEADLESS": "0"}))

        args = cli.build_parser().parse_args(
            ["serve", "--headless", "--skin", "demo", "--no-skin", "--api-admin", "--simulate"])
        self.assertTrue(args.headless)
        self.assertEqual(args.skin, "demo")
        self.assertTrue(args.no_skin)
        self.assertTrue(args.api_admin)
        self.assertEqual(args.host, "", "host 留空由 cmd_serve 按是否 headless 决定默认值")
        defaults = cli.build_parser().parse_args(["serve"])
        self.assertFalse(defaults.headless)
        self.assertFalse(defaults.no_skin)
        self.assertFalse(defaults.api_admin)
        self.assertEqual(defaults.skin, "")

        # cmd_serve 必须在启动前把开关落到环境变量，并关掉 --open-browser
        class _Cfg:
            web_port = 17800
            audio_port = 47831
            discovery_port = 17830
            name = ""
            codec = ""
            source_device = ""
            sink_device = ""

            def save(self) -> None:
                pass

        args.open_browser = True
        with mock.patch.object(cli.Config, "load", return_value=_Cfg()), \
                mock.patch.object(cli, "AudioMixingNode", return_value=object()), \
                mock.patch.object(cli, "_existing_instance",
                                  return_value={"node": {}, "totals": {}}), \
                mock.patch.object(cli.disc, "lan_report", return_value={"interfaces": []}), \
                mock.patch("audiomixing.webui.WebUI") as webui_cls:
            rc = cli.cmd_serve(args)
        self.assertEqual(rc, 0)
        self.assertFalse(webui_cls.called, "已有实例时按单实例规则退出，不新建 WebUI")
        self.assertEqual(os.environ.get("AUDIOMIXING_HEADLESS"), "1")
        self.assertEqual(os.environ.get("AUDIOMIXING_SKIN"), "demo")
        self.assertEqual(os.environ.get("AUDIOMIXING_NO_SKIN"), "1")
        self.assertEqual(os.environ.get("AUDIOMIXING_API_ADMIN"), "1")
        self.assertFalse(args.open_browser, "headless 不能打开浏览器窗口")

        sdk = (ROOT / "audiomixing" / "ui" / "audiomixing-sdk.js").read_text(encoding="utf-8")
        for needle in ("AudioMixing", "/api/v1", "capabilities", "setMultout",
                       "subscribeStatus", "X-AudioMixing-Token", "monitorDisconnect",
                       "runAutomations", "activateSkin"):
            self.assertIn(needle, sdk)
        self.assertIn("routes: routes", sdk, "setRoutes 必须包成 {routes:[...]} 的 JSON 对象")
        self.assertNotIn("http://", sdk, "SDK 不能依赖外网/CDN")
        self.assertNotIn("https://", sdk)

