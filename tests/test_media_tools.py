"""End-to-end FFmpeg tests for all 7 offline studio tools in app/media_tools.py."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import media_tools  # noqa: E402
from audio_compressor import _ffmpeg_path, _no_window_flags  # noqa: E402


def _gen_wav(path: Path, seconds: float = 2.0, freq: int = 440) -> Path:
    cmd = [
        _ffmpeg_path(), "-y",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
        "-ar", "48000", "-ac", "1",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, creationflags=_no_window_flags())
    return path


def _gen_mp4(path: Path, seconds: float = 2.0) -> Path:
    cmd = [
        _ffmpeg_path(), "-y",
        "-f", "lavfi", "-i", f"color=c=black:s=160x120:d={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=520:duration={seconds}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, creationflags=_no_window_flags())
    return path


@unittest.skipUnless(media_tools.ffmpeg_available(), "FFmpeg unavailable")
class MediaToolsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.wav = _gen_wav(self.root / "sample.wav", seconds=2.0, freq=440)
        self.wav2 = _gen_wav(self.root / "sample2.wav", seconds=1.0, freq=660)
        self.mp4 = _gen_mp4(self.root / "clip.mp4", seconds=2.0)
        self.srt = self.root / "subs.srt"
        self.srt.write_text("1\n00:00:00,000 --> 00:00:01,500\nMerhaba Voxora\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_extract_audio_from_video(self):
        res_mp3 = media_tools.extract_audio_from_video(
            self.mp4, output_format="mp3", sample_rate=16000, channels=1, output_dir=self.root / "out"
        )
        self.assertTrue(res_mp3.ok, res_mp3.error)
        self.assertTrue(res_mp3.output_path.is_file())
        self.assertEqual(res_mp3.output_path.suffix, ".mp3")

        res_wav = media_tools.extract_audio_from_video(
            self.mp4, output_format="wav", output_dir=self.root / "out"
        )
        self.assertTrue(res_wav.ok, res_wav.error)
        self.assertEqual(res_wav.output_path.suffix, ".wav")

        # M4A must NOT silently downgrade to MP3
        res_m4a = media_tools.extract_audio_from_video(
            self.mp4, output_format="m4a", output_dir=self.root / "out"
        )
        self.assertTrue(res_m4a.ok, res_m4a.error)
        self.assertEqual(res_m4a.output_path.suffix, ".m4a")

        # Opus with 44100 Hz request snaps to 48 kHz and reports truthfully
        snaps = []
        res_opus = media_tools.extract_audio_from_video(
            self.mp4, output_format="opus", sample_rate=44100, channels=1,
            bitrate="64k", output_dir=self.root / "out",
            progress_callback=snaps.append,
        )
        self.assertTrue(res_opus.ok, res_opus.error)
        self.assertIn("48 kHz", res_opus.summary)
        self.assertTrue(any(s.get("percent") is not None for s in snaps))

    def test_mux_silent_video_mix_and_cancel_cleanup(self):
        silent_mp4 = self.root / "silent.mp4"
        subprocess.run([
            _ffmpeg_path(), "-y",
            "-f", "lavfi", "-i", "color=c=black:s=160x120:d=2.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(silent_mp4),
        ], check=True, capture_output=True, creationflags=_no_window_flags())
        res = media_tools.mux_video_media(
            silent_mp4, audio_path=self.wav2, replace_audio=False, output_dir=self.root / "mux_s"
        )
        self.assertTrue(res.ok, res.error)
        # Video must not be truncated to shorter 1s audio now that -shortest is removed
        self.assertGreaterEqual(media_tools.probe_duration(res.output_path), 1.8)

        # Cancelled run leaves no partial output behind
        out_dir = self.root / "cancel_out"
        res_cancel = media_tools.convert_audio_format(
            self.wav, output_format="mp3", output_dir=out_dir,
            should_stop=lambda: True,
        )
        self.assertFalse(res_cancel.ok)
        self.assertTrue(res_cancel.cancelled)
        self.assertEqual(list(out_dir.glob("*")), [])

    def test_compress_reports_progress_and_handles_cancel(self):
        import audio_compressor

        snaps = []
        res = audio_compressor.compress_to_opus(
            self.wav, bitrate="48k", channels=1, output_dir=self.root / "comp",
            progress_callback=snaps.append,
        )
        self.assertTrue(res.ok, res.error)
        self.assertTrue(res.output_path.is_file())
        self.assertTrue(any(s.get("percent") is not None for s in snaps))

        cancel_dir = self.root / "comp_cancel"
        res_c = audio_compressor.compress_to_opus(
            self.wav, output_dir=cancel_dir, should_stop=lambda: True,
        )
        self.assertFalse(res_c.ok)
        self.assertTrue(res_c.cancelled)
        self.assertEqual(list(cancel_dir.glob("*")), [])

    def test_convert_audio_formats(self):
        for fmt in ("mp3", "flac", "m4a", "opus"):
            res = media_tools.convert_audio_format(
                self.wav, output_format=fmt, sample_rate=48000, channels=1, output_dir=self.root / "conv"
            )
            self.assertTrue(res.ok, f"{fmt}: {res.error}")
            self.assertTrue(res.output_path.is_file())
            self.assertGreater(res.output_size, 0)

    def test_trim_and_split_audio(self):
        trimmed = media_tools.trim_audio(
            self.wav, start_sec=0.2, end_sec=1.2, output_format="wav", output_dir=self.root / "trim"
        )
        self.assertTrue(trimmed.ok, trimmed.error)
        dur = media_tools.probe_duration(trimmed.output_path)
        self.assertGreater(dur, 0.8)
        self.assertLess(dur, 1.3)

        bad = media_tools.trim_audio(self.wav, start_sec=1.5, end_sec=0.5)
        self.assertFalse(bad.ok)

        split = media_tools.split_audio_segments(
            self.wav, segment_seconds=1.0, output_format="wav", output_dir=self.root / "split"
        )
        self.assertTrue(split.ok, split.error)
        self.assertGreaterEqual(len(split.output_paths), 2)

    def test_merge_audio_files_with_gap(self):
        res = media_tools.merge_audio_files(
            [self.wav, self.wav2], gap_seconds=0.5, output_format="wav", output_dir=self.root / "merge"
        )
        self.assertTrue(res.ok, res.error)
        dur = media_tools.probe_duration(res.output_path)
        self.assertGreater(dur, 3.2)

    def test_enhance_audio(self):
        res = media_tools.enhance_audio(
            self.wav, normalize=True, denoise=True, trim_silence=False,
            output_format="wav", output_dir=self.root / "enh"
        )
        self.assertTrue(res.ok, res.error)
        self.assertTrue(res.output_path.is_file())

    def test_mux_video_media(self):
        res = media_tools.mux_video_media(
            self.mp4, audio_path=self.wav2, subtitle_path=self.srt,
            replace_audio=True, output_dir=self.root / "mux"
        )
        self.assertTrue(res.ok, res.error)
        self.assertTrue(res.output_path.is_file())
        self.assertGreater(res.output_size, 0)

    def test_change_audio_tempo(self):
        res = media_tools.change_audio_tempo(
            self.wav, speed=1.5, output_format="wav", output_dir=self.root / "tempo"
        )
        self.assertTrue(res.ok, res.error)
        orig_dur = media_tools.probe_duration(self.wav)
        new_dur = media_tools.probe_duration(res.output_path)
        self.assertLess(new_dur, orig_dur * 0.85)


if __name__ == "__main__":
    unittest.main()
