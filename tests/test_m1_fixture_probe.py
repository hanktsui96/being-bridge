"""無聲測試不啟動播放器，讀檔出錯時也不能切換到系統擷取。"""
import io
from pathlib import Path
import struct
import unittest
from unittest.mock import patch
import wave

import fixture_probe
import run_m0
import run_m1


class FileInput(unittest.TestCase):
    def test_silent_by_default(self):
        with patch.object(run_m1.subprocess, "Popen", side_effect=RuntimeError("test")) as launch:
            with self.assertRaisesRegex(RuntimeError, "test"):
                run_m1.experiment(Path("."), False, "auto", 1, "test.wav", [], None, True)
        launch.assert_called_once()
        cmd = launch.call_args.args[0]
        self.assertEqual(Path(cmd[cmd.index("--probe") + 1]).resolve(), Path(fixture_probe.__file__).resolve())
        self.assertNotIn("--system-audio", cmd)
        self.assertNotIn("--mute-source", cmd)

    def test_hardware_volume_test_is_opt_in(self):
        for flags in ([], ["--play"]):
            with self.subTest(options=flags), patch.object(run_m0.sys, "argv", ["run_m0.py", *flags]), \
                    patch.object(run_m0.sys, "stderr", io.StringIO()), \
                    patch.object(run_m0, "prepared_work_dir") as setup, \
                    patch.object(run_m0, "experiment") as experiment, patch.object(run_m0.subprocess, "Popen") as launch:
                with self.assertRaises(SystemExit) as failure:
                    run_m0.main()
                self.assertEqual(failure.exception.code, 2)
                setup.assert_not_called()
                experiment.assert_not_called()
                launch.assert_not_called()

    def test_short_options_cannot_start_playback(self):
        with patch.object(run_m1.sys, "argv", ["run_m1.py", "--quick", "--play"]), \
                patch.object(run_m1.sys, "stderr", io.StringIO()) as stderr, \
                patch.object(run_m1, "prepared_work_dir") as setup, patch.object(run_m1.subprocess, "Popen") as launch:
            with self.assertRaises(SystemExit) as failure:
                run_m1.main()
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("--play", stderr.getvalue())
        setup.assert_not_called()
        launch.assert_not_called()

    def test_truncated_file_fails_instead_of_repeating_the_prefix(self):
        data, out = io.BytesIO(), io.BytesIO()
        with wave.open(data, "wb") as writer:
            writer.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            writer.writeframes(bytes(640))
        with wave.open(io.BytesIO(data.getvalue()[:-2])) as reader, patch.object(fixture_probe, "time"):
            with self.assertRaisesRegex(ValueError, "缺少樣本"):
                fixture_probe.stream(reader, out, 1)
        self.assertFalse(out.getvalue())

    def test_missing_probe_never_falls_back_to_playback(self):
        with patch.object(run_m1.os, "access", return_value=False), patch.object(run_m1.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(RuntimeError, "不可執行"):
                run_m1.experiment(Path("."), False, "auto", 1, "test.wav", [], None, True)
            launch.assert_not_called()

    def test_sample_order_gain_and_realtime_loop(self):
        data, out = io.BytesIO(), io.BytesIO()
        with wave.open(data, "wb") as writer:
            writer.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            writer.writeframes(struct.pack("<4h", -32768, -16384, 0, 16384) * 80)
        data.seek(0)
        with wave.open(data, "rb") as reader, patch.object(fixture_probe, "time") as clock:
            clock.monotonic.return_value = 0
            fixture_probe.stream(reader, out, 1.02)
            self.assertEqual(clock.sleep.call_count, 51)
            self.assertAlmostEqual(clock.sleep.call_args.args[0], 1.02)
        self.assertEqual(out.getvalue(), struct.pack("<4f", -.2, -.1, 0, .1) * (80 * 51))
