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
Dialog to record audio from microphone.

Recordings are saved in full quality (see audio.RECORD_RATE) to audio.recordings_dir(), named after
date and time, and never deleted. Result of the dialog is the path of the recording to add as a track.
"""

from __future__ import annotations

from contextlib import suppress
import logging
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk
from typing import Optional

import miniaudio

from . import audio
from .dialog_util import run_modal

# Dialog states
READY = "ready"            # Nothing recorded yet (or recording was empty)
RECORDING = "recording"
RECORDED = "recorded"      # Have a recording, can play or add it
PLAYING = "playing"

TICK_MS = 100


class RecordDialog(tk.Toplevel):  # pylint: disable=too-many-ancestors,too-many-instance-attributes
    """
    Modal recording dialog. After it is closed, "result" is path to recording which should be added
    as a track, or None if cancelled. Use ask_recording() to show it and wait for the result.
    """

    def __init__(self, parent: tk.Misc, *, backends: Optional[list[miniaudio.Backend]] = None,
                 directory: Optional[str] = None) -> None:
        super().__init__(parent)
        self.title("Record")
        self.resizable(False, False)
        self.result: str | None = None
        self.logger = logging.getLogger("soundplay_2.record")

        self._backends = backends
        self._directory = directory
        self._devices = audio.list_capture_devices(backends)
        self._state = READY
        self._recorder: audio.Recorder | None = None
        self._player: audio.Player | None = None
        self._recording_path: str | None = None
        self._recording_duration = 0.0
        self._converted: audio.AudioFile | None = None
        self._tick_id: str | None = None

        self._build()
        self._update_widgets()
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.bind("<Escape>", lambda _event: self._on_cancel())
        # Window may be destroyed without Cancel/Add (e.g. Ctrl-C in terminal closes everything).
        # Audio devices must be closed anyway: Python hangs at exit if one is still running.
        self.bind("<Destroy>", self._on_destroy)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return  # Child widget
        if self._recorder is not None:
            data = self._recorder.stop()
            self._recorder = None
            if data:
                with suppress(OSError):
                    audio.save_recording(data, self._directory)
        if self._player is not None:
            self._player.close()
            self._player = None

    def _build(self) -> None:
        body = ttk.Frame(self, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        input_row = ttk.Frame(body)
        input_row.pack(fill=tk.X)
        ttk.Label(input_row, text="Input:").pack(side=tk.LEFT, padx=(0, 8))
        names = [dev.name for dev in self._devices]
        self.input_combo = ttk.Combobox(input_row, values=names, state="readonly",
                                        width=max(30, max(len(name) for name in names) + 2))
        self.input_combo.current(0)
        self.input_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)

        base = tkfont.nametofont("TkDefaultFont", self)
        self._big_font = tkfont.Font(self, family=base.actual("family"), size=28, weight="bold")
        self.status_label = ttk.Label(body, text="", font=self._big_font, anchor=tk.CENTER, width=18)
        self.status_label.pack(fill=tk.X, pady=(20, 4))
        self.detail_label = ttk.Label(body, text="", anchor=tk.CENTER, foreground="gray40")
        self.detail_label.pack(fill=tk.X, pady=(0, 16))

        buttons = ttk.Frame(body)
        buttons.pack(fill=tk.X)
        self.record_button = ttk.Button(buttons, text="Record", command=self._on_record, width=10)
        self.record_button.pack(side=tk.LEFT, padx=(0, 6))
        self.play_button = ttk.Button(buttons, text="Play", command=self._on_play, width=10)
        self.play_button.pack(side=tk.LEFT, padx=(0, 6))
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self._on_cancel, width=10)
        self.cancel_button.pack(side=tk.LEFT, padx=(0, 6))
        self.add_button = ttk.Button(buttons, text="Add", command=self._on_add, width=10)
        self.add_button.pack(side=tk.LEFT)

    @property
    def phase(self) -> str:
        """READY, RECORDING, RECORDED or PLAYING (not "state", that is a Tk window method)"""
        return self._state

    @property
    def recording_path(self) -> str | None:
        return self._recording_path

    def _set_state(self, state: str) -> None:
        self._state = state
        self._update_widgets()

    def _update_widgets(self) -> None:
        state = self._state
        self.record_button.configure(
            text={READY: "Record", RECORDING: "Stop"}.get(state, "Re-record"),
            state=tk.DISABLED if state == PLAYING else tk.NORMAL)
        self.play_button.configure(text="Stop" if state == PLAYING else "Play",
                                   state=tk.NORMAL if state in (RECORDED, PLAYING) else tk.DISABLED)
        self.add_button.configure(state=tk.NORMAL if state in (RECORDED, PLAYING) else tk.DISABLED)
        self.input_combo.configure(state=tk.DISABLED if state == RECORDING else "readonly")

        if state == READY:
            self.status_label.configure(text="READY", foreground="black")
        elif state == RECORDING:
            duration = self._recorder.duration_s if self._recorder else 0.0
            self.status_label.configure(text=f"RECORDING {duration:.1f}s", foreground="red")
        elif state == RECORDED:
            self.status_label.configure(text=f"RECORDED {self._recording_duration:.1f}s", foreground="black")
        elif state == PLAYING:
            position = self._player.position_s if self._player else 0.0
            self.status_label.configure(
                text=f"PLAYING {position:.1f}s / {self._recording_duration:.1f}s", foreground="dark green")

    def _schedule_tick(self) -> None:
        if self._tick_id is None:
            self._tick_id = self.after(TICK_MS, self._tick)

    def _tick(self) -> None:
        self._tick_id = None
        if self._state == RECORDING and self._recorder is not None:
            if self._recorder.full:
                self.logger.info("Maximum recording length reached")
                self._stop_recording()
                return
        elif self._state == PLAYING and self._player is not None:
            if self._player.finished:
                self._stop_playing()
                return
        else:
            return
        self._update_widgets()
        self._schedule_tick()

    # Recording

    def _on_record(self) -> None:
        if self._state == RECORDING:
            self._stop_recording()
        else:
            # "Record" or "Re-record": previous recording (if any) stays on disk, but is not used
            self._start_recording()

    def _start_recording(self) -> None:
        device = self._devices[self.input_combo.current()]
        recorder = audio.Recorder(device, backends=self._backends)
        try:
            recorder.start()
        except audio.AudioError as err:
            messagebox.showerror("Recording failed", str(err), parent=self)
            return
        self._recorder = recorder
        self._recording_path = None
        self._converted = None
        self.detail_label.configure(text="")
        self._set_state(RECORDING)
        self._schedule_tick()

    def _stop_recording(self) -> None:
        if self._recorder is None:
            return
        data = self._recorder.stop()
        self._recorder = None
        if not data:
            self.detail_label.configure(text="Nothing was recorded")
            self._set_state(READY)
            return
        try:
            self._recording_path = audio.save_recording(data, self._directory)
        except OSError as err:
            messagebox.showerror("Cannot save recording", str(err), parent=self)
            self._set_state(READY)
            return
        self._recording_duration = len(data) / 2 / audio.RECORD_RATE
        self.detail_label.configure(text=f"Saved to {self._recording_path}")
        self._set_state(RECORDED)

    # Playback (in board quality, so user hears what the board will play)

    def _on_play(self) -> None:
        if self._state == PLAYING:
            self._stop_playing()
            return
        if self._recording_path is None:
            return
        try:
            if self._converted is None:
                self._converted = audio.read_one_file(self._recording_path)
            player = audio.Player(self._converted, backends=self._backends)
            player.start()
        except (audio.AudioError, OSError) as err:
            messagebox.showerror("Playback failed", str(err), parent=self)
            return
        self._player = player
        self._set_state(PLAYING)
        self._schedule_tick()

    def _stop_playing(self) -> None:
        if self._player is not None:
            self._player.close()
            self._player = None
        if self._state == PLAYING:
            self._set_state(RECORDED)

    # Closing

    def _finish(self) -> None:
        if self._state == RECORDING:
            self._stop_recording()  # Recording is still saved
        self._stop_playing()
        if self._tick_id is not None:
            self.after_cancel(self._tick_id)
            self._tick_id = None
        self.destroy()

    def _on_add(self) -> None:
        if self._recording_path is None:
            return
        self.result = self._recording_path
        self._finish()

    def _on_cancel(self) -> None:
        self.result = None
        self._finish()


def ask_recording(parent: tk.Misc, *, backends: Optional[list[miniaudio.Backend]] = None) -> str | None:
    """Show modal recording dialog. Returns path of recording to add as a track, or None if cancelled."""
    dialog = RecordDialog(parent, backends=backends)
    run_modal(dialog, parent, focus=dialog.record_button)
    return dialog.result
