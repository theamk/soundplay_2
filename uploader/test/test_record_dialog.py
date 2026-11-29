# Copyright (C) 2026 theamk
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""
Tests for audio recording (soundplay_2.audio.Recorder and soundplay_2.record_dialog).

Uses miniaudio "null" backend: it records silence and plays to nowhere, in real time, so no
microphone or speakers are used. Dialog tests need a display, and are skipped if there is none.

Run from uploader/ directory with "make tests".
"""

import os
from pathlib import Path
import re
import tempfile
import time
import tkinter as tk
from typing import Any, Callable, Optional
import unittest
from unittest import mock
import wave

import miniaudio

from soundplay_2 import audio, record_dialog
from soundplay_2.record_dialog import PLAYING, READY, RECORDED, RECORDING, RecordDialog

NULL = [miniaudio.Backend.NULL]


class TempDirMixin(unittest.TestCase):

    def setUp(self) -> None:
        tmpdir = tempfile.TemporaryDirectory(prefix='sp2test-')  # pylint: disable=consider-using-with
        self.addCleanup(tmpdir.cleanup)
        self.tmp = Path(tmpdir.name)


class TestRecorder(TempDirMixin):

    def test_record(self) -> None:
        recorder = audio.Recorder(backends=NULL)
        recorder.start()
        time.sleep(0.6)
        self.assertGreater(recorder.duration_s, 0.1)
        data = recorder.stop()
        self.assertEqual(len(data) % 2, 0)
        self.assertAlmostEqual(len(data) / 2 / audio.RECORD_RATE, recorder.duration_s)
        self.assertGreater(len(data), 0.1 * audio.RECORD_RATE * 2)
        self.assertFalse(recorder.full)

    def test_max_duration(self) -> None:
        recorder = audio.Recorder(backends=NULL, max_duration_s=0.15)
        recorder.start()
        deadline = time.monotonic() + 3
        while not recorder.full and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(recorder.full)
        time.sleep(0.3)
        data = recorder.stop()
        self.assertEqual(len(data), int(0.15 * audio.RECORD_RATE) * 2)

    def test_start_failure(self) -> None:
        bogus = audio.CaptureDeviceInfo(name='Bogus', device_id=None)
        recorder = audio.Recorder(bogus, backends=NULL)
        with mock.patch.object(audio.miniaudio, 'CaptureDevice', side_effect=miniaudio.MiniaudioError('no device')):
            with self.assertRaises(audio.AudioError) as ctx:
                recorder.start()
        self.assertIn("Cannot start recording from 'Bogus'", str(ctx.exception))
        self.assertEqual(recorder.stop(), b'')

    def test_list_devices(self) -> None:
        devices = audio.list_capture_devices(NULL)
        self.assertEqual([d.name for d in devices], ['System default', 'NULL Capture Device'])
        self.assertIsNone(devices[0].device_id)

    def test_save_recording(self) -> None:
        data = bytes(range(256)) * 10
        first = audio.save_recording(data, str(self.tmp))
        second = audio.save_recording(data, str(self.tmp))
        self.assertRegex(os.path.basename(first), r'^recording_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_\d+)?\.wav$')
        self.assertNotEqual(first, second)  # Same second: unique name
        with wave.open(first, 'rb') as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, audio.RECORD_RATE))
            self.assertEqual(w.readframes(10000), data)
        # Saved file can be converted to board format
        af = audio.read_one_file(first)
        self.assertEqual(len(af.data), len(data) // 2 * 8000 // audio.RECORD_RATE)

    def test_recordings_dir(self) -> None:
        with mock.patch.object(audio.tempfile, 'gettempdir', return_value=str(self.tmp)):
            path = audio.recordings_dir()
            self.assertEqual(path, os.path.join(str(self.tmp), 'sp2_recordings'))
            self.assertTrue(os.path.isdir(path))
            self.assertEqual(audio.recordings_dir(), path)  # Already exists: fine
            saved = audio.save_recording(b'\x00\x00' * 100)
        self.assertEqual(os.path.dirname(saved), path)


class TestPlayer(unittest.TestCase):

    def test_non_blocking(self) -> None:
        af = audio.AudioFile(name='x', data=b'\x80' * 4000, compression=audio.Compression.RAW8U)
        player = audio.Player(af, backends=NULL)
        t0 = time.monotonic()
        player.start()
        self.assertLess(time.monotonic() - t0, 0.3)  # Returns right away
        self.assertFalse(player.finished)
        while not player.finished and time.monotonic() - t0 < 5:
            time.sleep(0.02)
        self.assertTrue(player.finished)
        self.assertGreater(time.monotonic() - t0, 0.5)
        self.assertAlmostEqual(player.position_s, 0.5)
        player.close()

    def test_stop_early(self) -> None:
        af = audio.AudioFile(name='x', data=b'\x80' * 80000, compression=audio.Compression.RAW8U)
        player = audio.Player(af, backends=NULL)
        player.start()
        time.sleep(0.2)
        player.close()
        self.assertTrue(player.finished)


def _make_root() -> Optional[tk.Tk]:
    try:
        root = tk.Tk()
    except tk.TclError:
        return None
    root.withdraw()
    return root


class TestRecordDialog(TempDirMixin):

    def setUp(self) -> None:
        super().setUp()
        root = _make_root()
        if root is None:
            self.skipTest('No display available')
        self.root = root
        self.addCleanup(self.root.destroy)
        # Any unexpected dialog fails the test
        patcher = mock.patch.object(record_dialog.messagebox, 'showerror',
                                    side_effect=AssertionError('Unexpected showerror'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dialog = RecordDialog(self.root, backends=NULL, directory=str(self.tmp))
        self.addCleanup(lambda: self.dialog.winfo_exists() and self.dialog.destroy())

    def pump(self, seconds: float, until: Optional[Callable[[], bool]] = None) -> None:
        """Run Tk event loop for a while (dialog uses timers)"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not (until and until()):
            self.root.update()
            time.sleep(0.02)

    def text(self, widget: Any) -> str:
        return str(widget.cget('text'))

    def enabled(self, button: Any) -> bool:
        return str(button.cget('state')) != 'disabled'

    def record(self, seconds: float = 0.5) -> str:
        self.dialog.record_button.invoke()
        self.pump(seconds)
        self.dialog.record_button.invoke()
        self.assertEqual(self.dialog.phase, RECORDED)
        path = self.dialog.recording_path
        assert path is not None
        return path

    def test_initial(self) -> None:
        self.assertEqual(self.dialog.phase, READY)
        self.assertEqual(self.text(self.dialog.status_label), 'READY')
        self.assertEqual(self.text(self.dialog.record_button), 'Record')
        self.assertFalse(self.enabled(self.dialog.play_button))
        self.assertFalse(self.enabled(self.dialog.add_button))
        self.assertTrue(self.enabled(self.dialog.cancel_button))
        self.assertEqual(self.dialog.input_combo.get(), 'System default')
        self.assertEqual([str(v) for v in self.dialog.input_combo.cget('values')],
                         ['System default', 'NULL Capture Device'])

    def test_record_and_stop(self) -> None:
        self.dialog.record_button.invoke()
        self.assertEqual(self.dialog.phase, RECORDING)
        self.assertEqual(self.text(self.dialog.record_button), 'Stop')
        self.assertFalse(self.enabled(self.dialog.play_button))
        self.assertFalse(self.enabled(self.dialog.add_button))
        self.assertEqual(str(self.dialog.input_combo.cget('state')), 'disabled')
        self.pump(0.7)
        # Recording time is ticking
        match = re.fullmatch(r'RECORDING (\d+\.\d)s', self.text(self.dialog.status_label))
        assert match is not None
        self.assertGreater(float(match.group(1)), 0.0)

        self.dialog.record_button.invoke()
        self.assertEqual(self.dialog.phase, RECORDED)
        self.assertEqual(self.text(self.dialog.record_button), 'Re-record')
        self.assertTrue(self.enabled(self.dialog.play_button))
        self.assertTrue(self.enabled(self.dialog.add_button))
        self.assertRegex(self.text(self.dialog.status_label), r'^RECORDED \d+\.\ds$')
        path = self.dialog.recording_path
        assert path is not None
        self.assertEqual(os.path.dirname(path), str(self.tmp))
        self.assertIn(path, self.text(self.dialog.detail_label))
        with wave.open(path, 'rb') as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, audio.RECORD_RATE))
            self.assertGreater(w.getnframes(), 0)

    def test_rerecord(self) -> None:
        first = self.record()
        self.dialog.record_button.invoke()  # Re-record
        self.assertEqual(self.dialog.phase, RECORDING)
        self.assertIsNone(self.dialog.recording_path)
        self.pump(0.4)
        self.dialog.record_button.invoke()
        second = self.dialog.recording_path
        self.assertNotEqual(first, second)
        # Recordings are never deleted
        self.assertTrue(os.path.exists(first))
        self.assertEqual(len(os.listdir(self.tmp)), 2)

    def test_play(self) -> None:
        self.record(0.6)
        self.dialog.play_button.invoke()
        self.assertEqual(self.dialog.phase, PLAYING)
        self.assertEqual(self.text(self.dialog.play_button), 'Stop')
        self.assertFalse(self.enabled(self.dialog.record_button))
        self.pump(0.2)
        self.assertRegex(self.text(self.dialog.status_label), r'^PLAYING \d+\.\ds / \d+\.\ds$')
        # Goes back to RECORDED by itself when done
        self.pump(5, until=lambda: self.dialog.phase != PLAYING)
        self.assertEqual(self.dialog.phase, RECORDED)
        self.assertEqual(self.text(self.dialog.play_button), 'Play')

    def test_stop_playing(self) -> None:
        self.record(1.5)
        self.dialog.play_button.invoke()
        self.pump(0.2)
        self.dialog.play_button.invoke()
        self.assertEqual(self.dialog.phase, RECORDED)

    def test_add(self) -> None:
        path = self.record()
        self.dialog.add_button.invoke()
        self.assertEqual(self.dialog.result, path)
        self.assertFalse(self.dialog.winfo_exists())

    def test_add_while_playing(self) -> None:
        path = self.record(1.0)
        self.dialog.play_button.invoke()
        self.dialog.add_button.invoke()
        self.assertEqual(self.dialog.result, path)
        self.assertFalse(self.dialog.winfo_exists())

    def test_cancel(self) -> None:
        self.record()
        self.dialog.cancel_button.invoke()
        self.assertIsNone(self.dialog.result)
        self.assertFalse(self.dialog.winfo_exists())
        self.assertEqual(len(os.listdir(self.tmp)), 1)  # Recording is kept

    def test_cancel_while_recording(self) -> None:
        """Closing the dialog while recording still saves the recording"""
        for how in ['button', 'close']:
            with self.subTest(how):
                dialog = RecordDialog(self.root, backends=NULL, directory=str(self.tmp))
                dialog.record_button.invoke()
                self.pump(0.4)
                if how == 'button':
                    dialog.cancel_button.invoke()
                else:
                    self.root.call(dialog.protocol('WM_DELETE_WINDOW'))
                self.assertIsNone(dialog.result)
                self.assertFalse(dialog.winfo_exists())
        self.assertEqual(len(os.listdir(self.tmp)), 2)

    def test_destroyed_while_busy(self) -> None:
        """Destroying window directly (e.g. on Ctrl-C) closes audio devices and keeps the recording"""
        with mock.patch.object(audio.Recorder, 'stop', autospec=True, side_effect=audio.Recorder.stop) as stop:
            self.dialog.record_button.invoke()
            self.pump(0.3)
            self.dialog.destroy()
        stop.assert_called_once()
        self.assertEqual(len(os.listdir(self.tmp)), 1)

        dialog = RecordDialog(self.root, backends=NULL, directory=str(self.tmp))
        dialog.record_button.invoke()
        self.pump(1.0)
        dialog.record_button.invoke()
        dialog.play_button.invoke()
        with mock.patch.object(audio.Player, 'close', autospec=True, side_effect=audio.Player.close) as close:
            dialog.destroy()
        close.assert_called_once()

    def test_max_duration(self) -> None:
        with mock.patch.object(audio, 'RECORD_MAX_S', 0.3):
            self.dialog.record_button.invoke()
            self.pump(3, until=lambda: self.dialog.phase != RECORDING)
        self.assertEqual(self.dialog.phase, RECORDED)
        self.assertEqual(self.text(self.dialog.status_label), 'RECORDED 0.3s')

    def test_nothing_recorded(self) -> None:
        self.dialog.record_button.invoke()
        real_stop = audio.Recorder.stop

        def stop_with_no_data(recorder: audio.Recorder) -> bytes:
            real_stop(recorder)  # Must still close the device: open device hangs Python at exit
            return b''
        with mock.patch.object(audio.Recorder, 'stop', autospec=True, side_effect=stop_with_no_data):
            self.dialog.record_button.invoke()
        self.assertEqual(self.dialog.phase, READY)
        self.assertEqual(self.text(self.dialog.detail_label), 'Nothing was recorded')
        self.assertFalse(self.enabled(self.dialog.add_button))
        self.assertEqual(os.listdir(self.tmp), [])

    def test_start_failure(self) -> None:
        with mock.patch.object(audio.Recorder, 'start', side_effect=audio.AudioError('No microphone')), \
                mock.patch.object(record_dialog.messagebox, 'showerror') as showerror:
            self.dialog.record_button.invoke()
        showerror.assert_called_once()
        self.assertIn('No microphone', showerror.call_args.args[1])
        self.assertEqual(self.dialog.phase, READY)

    def test_ask_recording(self) -> None:
        """Modal helper returns path once dialog is closed with "Add" """
        def drive() -> None:
            dialogs = [w for w in self.root.winfo_children() if isinstance(w, RecordDialog) and w is not self.dialog]
            dialog = dialogs[0]
            if dialog.phase == READY:
                dialog.record_button.invoke()
                self.root.after(400, drive)
            elif dialog.phase == RECORDING:
                dialog.record_button.invoke()
                dialog.add_button.invoke()
        self.root.after(200, drive)
        with mock.patch.object(audio, 'recordings_dir', return_value=str(self.tmp)):
            path = record_dialog.ask_recording(self.root, backends=NULL)
        assert path is not None
        self.assertEqual(os.path.dirname(path), str(self.tmp))


if __name__ == '__main__':
    unittest.main()
