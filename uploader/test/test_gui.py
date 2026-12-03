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
Tests for GUI track editing (soundplay_2.gui).

Creates real (hidden) Tk window, but replaces dialogs with mocks. Needs a display;
tests are skipped if there is none (use "xvfb-run make tests" on headless machines).

Run from uploader/ directory with "make tests".
"""

import logging
import os
from pathlib import Path
import signal
import sys
import threading
import time
import tempfile
import tkinter as tk
from typing import Any, Optional
import unittest
from unittest import mock

from soundplay_2 import audio, connection, gui
from soundplay_2.memory import MemoryContents, Trigger
from test.fake_board import FakeBoard
from test.fake_serial import FakeSerial

SAMPLE_DATA = Path(__file__).resolve().parents[2] / 'sample-data'
EXAMPLE1 = SAMPLE_DATA / 'example1.sp2mem'
EXAMPLE2 = SAMPLE_DATA / 'example2.sp2mem'


def _make_root() -> Optional[tk.Tk]:
    try:
        root = tk.Tk()
    except tk.TclError:
        return None
    root.withdraw()
    return root


class TestGuiEditing(unittest.TestCase):  # pylint: disable=too-many-public-methods

    def setUp(self) -> None:
        root = _make_root()
        if root is None:
            self.skipTest('No display available')
        self.root = root
        self.addCleanup(self.root.destroy)
        # GUI attaches log handler to root logger; remove it, as its widget will be destroyed
        handlers_before = list(logging.getLogger().handlers)
        self.addCleanup(lambda: logging.getLogger().handlers.__setitem__(slice(None), handlers_before))

        tmpdir = tempfile.TemporaryDirectory(prefix='sp2test-')  # pylint: disable=consider-using-with
        self.addCleanup(tmpdir.cleanup)
        self.tmp = Path(tmpdir.name)

        # Never talk to the real board
        self.board = FakeBoard()
        patcher = mock.patch.object(gui, 'BoardConnection', return_value=self.board)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.gui = gui.SoundplayGui(self.root)
        self.gui.load_sp2mem(str(EXAMPLE2))
        self.orig = MemoryContents.from_raw(EXAMPLE2.read_bytes())

        # Any unexpected dialog fails the test
        for name in ['showerror', 'showinfo', 'askyesno']:
            patcher = mock.patch.object(gui.messagebox, name, side_effect=AssertionError(f'Unexpected {name}'))
            patcher.start()
            self.addCleanup(patcher.stop)

    @property
    def unsaved(self) -> bool:
        label = str(self.gui.unsaved_label.cget('text'))
        self.assertEqual(label, 'Unsaved changes' if self.gui._unsaved else '')  # pylint: disable=protected-access
        return self.gui._unsaved  # pylint: disable=protected-access

    @property
    def memory(self) -> MemoryContents:
        return self.gui._uploader.memory  # pylint: disable=protected-access

    def select(self, track_idx: int, trigger_idx: Optional[int] = None) -> None:
        items = [item for item, pos in self.gui._tree_items.items()  # pylint: disable=protected-access
                 if pos == (track_idx, trigger_idx) and self.gui.tree.item(item, 'text') != '(no triggers)']
        self.assertEqual(len(items), 1)
        self.gui.tree.selection_set(items[0])
        self.root.update()

    def selected(self) -> Optional[tuple[int, Optional[int]]]:
        selection = self.gui.tree.selection()
        self.assertLessEqual(len(selection), 1)
        return self.gui._tree_items[selection[0]] if selection else None  # pylint: disable=protected-access

    def tree_labels(self) -> list[str]:
        return [str(self.gui.tree.item(item, 'text')) for item in self.gui.tree.get_children()]

    @staticmethod
    def dialog(name: str, **kwargs: Any) -> Any:
        target = gui.simpledialog if name == 'askstring' else gui.messagebox
        return mock.patch.object(target, name, **kwargs)

    # Add File

    def test_add_file(self) -> None:
        raw = self.tmp / 'beep.raw8u'
        raw.write_bytes(b'\x80' * 1000)
        with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=(str(raw),)):
            self.gui._on_add_file()  # pylint: disable=protected-access
        self.assertEqual(len(self.memory.tracks), 8)
        self.assertEqual(self.memory.tracks[:7], self.orig.tracks)
        self.assertEqual(self.memory.tracks[7].name, 'beep')
        self.assertEqual(self.memory.tracks[7].size, 1000)
        self.assertEqual(self.tree_labels()[-1], '8: beep')
        self.assertEqual(self.selected(), (7, None))

    def test_record_file(self) -> None:
        """Recording is added as a track, same as Add File"""
        wav = self.tmp / 'recording_2026-01-02_03-04-05.wav'
        from test.test_audio import tone, write_wav  # pylint: disable=import-outside-toplevel
        write_wav(wav, [tone(440, 48000, duration=0.5)], 48000)
        with mock.patch.object(gui, 'ask_recording', return_value=str(wav)):
            self.gui._on_record_file()  # pylint: disable=protected-access
        self.assertEqual(len(self.memory.tracks), 8)
        self.assertEqual((self.memory.tracks[7].name, self.memory.tracks[7].size),
                         ('recording_2026-01-02_03-04-05.wav', 4000))
        self.assertEqual(self.selected(), (7, None))
        self.assertTrue(self.unsaved)

    def test_record_file_cancel(self) -> None:
        with mock.patch.object(gui, 'ask_recording', return_value=None):
            self.gui._on_record_file()  # pylint: disable=protected-access
        self.assertEqual(self.memory, self.orig)
        self.assertFalse(self.unsaved)

    def test_add_multiple_files(self) -> None:
        names = []
        for i in range(3):
            raw = self.tmp / f'f{i}.raw8u'
            raw.write_bytes(b'\x80' * 100)
            names.append(str(raw))
        with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=tuple(names)):
            self.gui._on_add_file()  # pylint: disable=protected-access
        self.assertEqual([t.name for t in self.memory.tracks[7:]], ['f0', 'f1', 'f2'])
        self.assertEqual(self.selected(), (9, None))

    def test_add_file_cancel(self) -> None:
        with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=()):
            self.gui._on_add_file()  # pylint: disable=protected-access
        self.assertEqual(self.memory, self.orig)

    def test_add_file_errors(self) -> None:
        long_name = self.tmp / ('x' * 240 + '.raw8u')
        long_name.write_bytes(b'\x80' * 100)
        not_audio = self.tmp / 'not-audio.wav'
        not_audio.write_text('hello', encoding='utf-8')
        for path, message in [(long_name, 'Header too large'), (not_audio, 'Could not convert'),
                              (self.tmp / 'missing.raw8u', 'No such file')]:
            with self.subTest(path.name[:20]):
                with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=(str(path),)), \
                        self.dialog('showerror') as showerror:
                    self.gui._on_add_file()  # pylint: disable=protected-access
                showerror.assert_called_once()
                self.assertIn(message, showerror.call_args.args[1])
                self.assertEqual(self.memory.tracks, self.orig.tracks)

    # Edit

    def test_rename(self) -> None:
        self.select(1)
        with self.dialog('askstring', return_value='Renamed track') as askstring:
            self.gui._on_edit()  # pylint: disable=protected-access
        self.assertEqual(askstring.call_args.kwargs['initialvalue'], 'sine:400,1')
        self.assertEqual([t.name for t in self.memory.tracks][:3], ['sine:200,1', 'Renamed track', 'sine:600,1'])
        self.assertEqual(self.tree_labels()[1], '2: Renamed track')
        self.assertEqual(self.selected(), (1, None))
        self.assertTrue(self.unsaved)

        # Saved file has new name, and nothing else changed
        out = self.tmp / 'out.sp2mem'
        with mock.patch.object(gui.filedialog, 'asksaveasfilename', return_value=str(out)):
            self.gui._on_save_sp2mem()  # pylint: disable=protected-access
        saved = MemoryContents.from_raw(out.read_bytes())
        self.assertEqual(saved, self.memory)
        self.assertEqual(saved.render()[256:], EXAMPLE2.read_bytes()[256:])
        self.assertFalse(self.unsaved)

    def test_rename_cancel(self) -> None:
        for new_name in [None, 'sine:400,1']:
            with self.subTest(new_name=new_name):
                self.select(1)
                with self.dialog('askstring', return_value=new_name):
                    self.gui._on_edit()  # pylint: disable=protected-access
                self.assertEqual(self.memory, self.orig)
                self.assertFalse(self.unsaved)

    def test_rename_too_long(self) -> None:
        self.select(1)
        with self.dialog('askstring', return_value='x' * 300), self.dialog('showerror') as showerror:
            self.gui._on_edit()  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertIn('Header too large', showerror.call_args.args[1])
        self.assertEqual(self.memory, self.orig)

    def ask_trigger(self, result: Optional[Trigger]) -> Any:
        return mock.patch.object(gui, 'ask_trigger', return_value=result)

    def test_edit_trigger(self) -> None:
        self.select(4, 1)
        new = Trigger.from_string('FALL_C,REPEAT=X5')
        with self.ask_trigger(new) as ask:
            self.gui._on_edit()  # pylint: disable=protected-access
        # Dialog shows current trigger
        self.assertEqual(ask.call_args.args[2], self.orig.tracks[4].triggers[1])
        self.assertEqual(ask.call_args.kwargs['subtitle'], 'Trigger 2 of track 5 (sine:1200,1)')
        self.assertEqual([str(t) for t in self.memory.tracks[4].triggers], ['EVENT_1', 'FALL_C,REPEAT=X5'])
        self.assertEqual([t for i, t in enumerate(self.memory.tracks) if i != 4],
                         [t for i, t in enumerate(self.orig.tracks) if i != 4])
        self.assertEqual(self.selected(), (4, 1))
        self.assertTrue(self.unsaved)

        # Shown in the tree
        track_item = self.gui.tree.get_children()[4]
        trig_item = self.gui.tree.get_children(track_item)[1]
        self.assertEqual(self.gui.tree.item(trig_item, 'values'), ('FALL_C,REPEAT=X5',))

    def test_edit_trigger_cancel_or_unchanged(self) -> None:
        for result in [None, self.orig.tracks[4].triggers[1]]:
            with self.subTest(result=result):
                self.select(4, 1)
                with self.ask_trigger(result):
                    self.gui._on_edit()  # pylint: disable=protected-access
                self.assertEqual(self.memory, self.orig)
                self.assertFalse(self.unsaved)

    # Add trigger

    def test_add_trigger(self) -> None:
        """Trigger is added to selected track, or to the track of selected trigger"""
        new = Trigger.from_string('RAISE_A,AUX_OUT=BLINK')
        for pos in [(2, None), (2, 0)]:
            with self.subTest(pos=pos):
                self.gui.load_sp2mem(str(EXAMPLE2))
                self.select(*pos)
                with self.ask_trigger(new) as ask:
                    self.gui._on_add_trigger()  # pylint: disable=protected-access
                # Dialog starts with default trigger for this track
                self.assertEqual(ask.call_args.args[2], Trigger.from_string('FALL_B'))
                self.assertEqual(ask.call_args.kwargs['subtitle'], 'New trigger for track 3 (sine:600,1)')
                self.assertEqual([str(t) for t in self.memory.tracks[2].triggers],
                                 ['FALL_C,AUX_OUT=PULSE_ONCE', 'RAISE_A,AUX_OUT=BLINK'])
                self.assertEqual(self.selected(), (2, 1))
                self.assertTrue(self.unsaved)

    def test_add_trigger_to_track_without_triggers(self) -> None:
        with self.dialog('askyesno', return_value=True):
            self.select(0, 0)
            self.gui._on_remove()  # pylint: disable=protected-access
        # Select "(no triggers)" placeholder
        track_item = self.gui.tree.get_children()[0]
        self.gui.tree.selection_set(self.gui.tree.get_children(track_item)[0])
        with self.ask_trigger(Trigger.from_string('EVENT_5')):
            self.gui._on_add_trigger()  # pylint: disable=protected-access
        self.assertEqual([str(t) for t in self.memory.tracks[0].triggers], ['EVENT_5'])
        self.assertEqual(self.selected(), (0, 0))

    def test_add_trigger_cancel(self) -> None:
        self.select(2)
        with self.ask_trigger(None):
            self.gui._on_add_trigger()  # pylint: disable=protected-access
        self.assertEqual(self.memory, self.orig)
        self.assertFalse(self.unsaved)

    def test_add_trigger_uploads(self) -> None:
        """Added trigger ends up on the board"""
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        self.select(6)
        with self.ask_trigger(Trigger.from_string('FALL_A,REPEAT=FOREVER')):
            self.gui._on_add_trigger()  # pylint: disable=protected-access
        self.gui._on_upload()  # pylint: disable=protected-access
        board = MemoryContents.from_header(bytes(self.board.mem))
        self.assertEqual([str(t) for t in board.tracks[6].triggers], ['EVENT_3', 'FALL_A,REPEAT=FOREVER'])
        # Only header was sent
        self.assertEqual(self.board.uploads, [(0, 256)])

    # Remove

    def test_remove_track(self) -> None:
        self.select(1)
        with self.dialog('askyesno', return_value=True) as askyesno:
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertIn('Remove track 2 (sine:400,1)?', askyesno.call_args.args[1])
        self.assertEqual(list(self.memory.tracks), [t for i, t in enumerate(self.orig.tracks) if i != 1])
        self.assertEqual(self.memory.warnings, ())
        self.assertEqual(self.tree_labels()[:2], ['1: sine:200,1', '2: sine:600,1'])
        self.assertEqual(len(self.tree_labels()), 6)
        # Next track is selected
        self.assertEqual(self.selected(), (1, None))

    def test_remove_last_and_all_tracks(self) -> None:
        with self.dialog('askyesno', return_value=True):
            self.select(6)
            self.gui._on_remove()  # pylint: disable=protected-access
            self.assertEqual(self.selected(), (5, None))
            for remaining in range(6, 0, -1):
                self.select(0)
                self.gui._on_remove()  # pylint: disable=protected-access
                self.assertEqual(len(self.memory.tracks), remaining - 1)
        self.assertEqual(self.memory.tracks, ())
        self.assertEqual(self.tree_labels(), [])
        self.assertIsNone(self.selected())

    def test_remove_track_cancel(self) -> None:
        self.select(1)
        with self.dialog('askyesno', return_value=False):
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertEqual(self.memory, self.orig)

    def test_remove_trigger(self) -> None:
        self.select(4, 1)
        with self.dialog('askyesno', return_value=True) as askyesno:
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertIn('Remove trigger 2 (FALL_D,REPEAT=FOREVER,PAUSE=S_1_0) from track 5 (sine:1200,1)?',
                      askyesno.call_args.args[1])
        self.assertEqual([str(t) for t in self.memory.tracks[4].triggers], ['EVENT_1'])
        self.assertEqual([t for i, t in enumerate(self.memory.tracks) if i != 4],
                         [t for i, t in enumerate(self.orig.tracks) if i != 4])
        self.assertEqual(self.selected(), (4, None))

    def test_remove_only_trigger(self) -> None:
        self.select(0, 0)
        with self.dialog('askyesno', return_value=True):
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertEqual(self.memory.tracks[0].triggers, ())
        track_item = self.gui.tree.get_children()[0]
        children = self.gui.tree.get_children(track_item)
        self.assertEqual([self.gui.tree.item(c, 'text') for c in children], ['(no triggers)'])

        # Placeholder acts as the track
        self.gui.tree.selection_set(children[0])
        with self.dialog('askyesno', return_value=True) as askyesno:
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertIn('Remove track 1 (sine:200,1)?', askyesno.call_args.args[1])
        self.assertEqual(len(self.memory.tracks), 6)

    def test_remove_trigger_cancel(self) -> None:
        self.select(4, 1)
        with self.dialog('askyesno', return_value=False):
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertEqual(self.memory, self.orig)

    # Misc

    def test_nothing_selected(self) -> None:
        for handler in ['_on_edit', '_on_add_trigger', '_on_remove']:
            with self.subTest(handler):
                self.gui.tree.selection_set(())
                with self.dialog('showerror') as showerror:
                    getattr(self.gui, handler)()
                showerror.assert_called_once()
                self.assertIn('Select a track or a trigger first', showerror.call_args.args[1])

    def test_unexpected_error(self) -> None:
        """Uncaught exception in a button handler is shown to the user and logged"""
        with self.dialog('showerror') as showerror, \
                mock.patch.object(self.gui, 'read_info', side_effect=ZeroDivisionError('oops')), \
                self.assertLogs('soundplay_2.gui', 'ERROR') as logs:
            # Same path as a button press: callback invoked by Tk
            self.root.call(self.root.register(self.gui._on_read_info))  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertEqual(showerror.call_args.args[0], 'Unexpected error')
        self.assertIn('ZeroDivisionError: oops', showerror.call_args.args[1])
        self.assertIn('Traceback', logs.output[0])

    def test_nothing_loaded(self) -> None:
        """Placeholder tree before anything is loaded is not editable"""
        gui2 = gui.SoundplayGui(self.root)
        gui2.tree.selection_set(gui2.tree.get_children()[0])
        with self.dialog('showerror') as showerror:
            gui2._on_remove()  # pylint: disable=protected-access
        self.assertIn('Select a track or a trigger first', showerror.call_args.args[1])

    def test_add_after_remove_keeps_pending_upload(self) -> None:
        """Track index of pending upload is updated when an earlier track is removed"""
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        raw = self.tmp / 'beep.raw8u'
        raw.write_bytes(b'\x80' * 1000)
        with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=(str(raw),)):
            self.gui._on_add_file()  # pylint: disable=protected-access
        uploader = self.gui._uploader  # pylint: disable=protected-access
        self.assertEqual(uploader.need_update_tracks, [7])

        with self.dialog('askyesno', return_value=True):
            self.select(0)
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertEqual(uploader.need_update_tracks, [6])
        self.assertEqual(self.memory.tracks[6].name, 'beep')

        with self.dialog('askyesno', return_value=True):
            self.select(6)
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertEqual(uploader.need_update_tracks, [])


    # Unsaved changes flag

    def make_unsaved(self) -> None:
        with self.dialog('askyesno', return_value=True):
            self.select(0, 0)
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertTrue(self.unsaved)

    def test_track_details(self) -> None:
        track_items = self.gui.tree.get_children()
        self.assertEqual(self.tree_labels()[:2], ['1: sine:200,1', '2: sine:400,1'])
        details = [str(self.gui.tree.item(item, 'values')[0]) for item in track_items]
        self.assertEqual(details[0], '1.00s, RAW8U, FALL_A,REPEAT=X2,PAUSE=S_0_5,AUX_OUT=PULSE_ONCE')
        self.assertEqual(details[4], '1.00s, RAW8U, EVENT_1; FALL_D,REPEAT=FOREVER,PAUSE=S_1_0')
        with self.dialog('askyesno', return_value=True):
            self.select(0, 0)
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertEqual(self.gui.tree.item(self.gui.tree.get_children()[0], 'values')[0],
                         '1.00s, RAW8U, no triggers')

    def test_upload_highlighted_when_unsaved(self) -> None:
        self.assertEqual(str(self.gui.upload_button.cget('style')), 'TButton')
        self.make_unsaved()
        self.assertEqual(str(self.gui.upload_button.cget('style')), 'Highlight.TButton')
        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertEqual(str(self.gui.upload_button.cget('style')), 'TButton')

    def test_more_menu(self) -> None:
        """Less common actions are in the "..." menu"""
        menu = self.gui.more_menu
        last = menu.index('end')
        assert last is not None
        labels = [menu.entrycget(i, 'label') for i in range(last + 1)]
        self.assertEqual(labels, ['Refresh list of serial ports', 'Erase all', 'Resume board operation'])
        with mock.patch.object(gui, 'list_serial_ports', return_value=[('COM7', 'x', True)]):
            menu.invoke(0)
        self.assertEqual(self.gui.serial_port.get(), 'COM7')
        self.board.load(EXAMPLE1.read_bytes())
        with self.dialog('askyesno', return_value=True):
            menu.invoke(1)
        self.assertEqual(self.board.mem, b'\xff' * len(self.board.mem))

    def test_resume(self) -> None:
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        self.make_unsaved()
        memory_before = self.memory
        self.gui._on_resume()  # pylint: disable=protected-access
        self.assertEqual(self.board.quit_count, 1)
        self.assertEqual(self.board.close_count, 1)
        self.assertIsNone(self.gui._conn)  # pylint: disable=protected-access
        # Track list and unsaved changes are kept, and can still be uploaded (reconnects)
        self.assertEqual(self.memory, memory_before)
        self.assertTrue(self.unsaved)
        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertFalse(self.unsaved)
        self.assertEqual(self.board_contents().tracks[0].triggers, ())

    def test_resume_not_connected(self) -> None:
        with self.dialog('showinfo') as showinfo:
            self.gui._on_resume()  # pylint: disable=protected-access
        self.assertIn('already in normal operation', showinfo.call_args.args[1])
        self.assertEqual(self.board.quit_count, 0)

    def test_resume_failure(self) -> None:
        self.gui.read_info()
        with mock.patch.object(self.board, 'quit', side_effect=gui.BoardError('Board is not responding')), \
                self.dialog('showerror') as showerror:
            self.gui._on_resume()  # pylint: disable=protected-access
        self.assertEqual(showerror.call_args.args[0], 'Resume failed')
        self.assertIsNone(self.gui._conn)  # pylint: disable=protected-access

    def test_log_shown_immediately(self) -> None:
        """Messages logged during long operations (which block event loop) show up right away"""
        logger = logging.getLogger('soundplay_2.test')
        logger.info('First message')
        # No event loop iteration in between
        self.assertIn('First message', self.gui.log_text.get('1.0', 'end'))

        # From other threads, message is added later by GUI thread
        thread = threading.Thread(target=lambda: logger.info('From thread'))
        thread.start()
        thread.join()
        self.assertNotIn('From thread', self.gui.log_text.get('1.0', 'end'))
        deadline = time.monotonic() + 2
        while 'From thread' not in self.gui.log_text.get('1.0', 'end') and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.02)
        self.assertIn('From thread', self.gui.log_text.get('1.0', 'end'))

    def test_usage_eeprom_size(self) -> None:
        """256KB assumed until board is read; then board's size is used"""
        self.assertEqual(self.gui.eeprom_size_kb, 256)
        self.assertEqual(self.gui.usage_text, '57/256 KB used (25 sec available)')
        self.board.load(EXAMPLE2.read_bytes())  # FakeBoard has 128KB
        self.gui.read_info()
        self.assertEqual(self.gui.eeprom_size_kb, 128)
        self.assertEqual(self.gui.usage_text, '57/128 KB used (9 sec available)')
        # Size is kept after board is disconnected
        self.gui.load_sp2mem(str(EXAMPLE1))
        self.assertEqual(self.gui.eeprom_size_kb, 128)

    def test_usage_updated_on_edits(self) -> None:
        with self.dialog('askyesno', return_value=True):
            self.select(6)
            self.gui._on_remove()  # pylint: disable=protected-access
        self.assertEqual(self.gui.usage_text, '49/256 KB used (26 sec available)')

    def test_usage_bar_drawn(self) -> None:
        """Bar has one rectangle per header/track, scaled to EEPROM size, plus text over white box"""
        self.root.deiconify()
        self.root.geometry('900x700')
        self.root.update()
        canvas = self.gui.usage_canvas
        width = canvas.winfo_width()
        fills = [(canvas.type(item), canvas.itemcget(item, 'fill')) for item in canvas.find_all()]
        rects = [canvas.coords(item) for item in canvas.find_all() if canvas.type(item) == 'rectangle']
        self.assertEqual([f for t, f in fills if t == 'rectangle'][:8],
                         [gui.USAGE_HEADER_COLOR] + list(gui.USAGE_TRACK_COLORS[:7]))
        # Last track ends at 57600 bytes of 256KB
        self.assertAlmostEqual(rects[7][2], 57600 * width // (256 * 1024), delta=1)
        # Text is on top of white box
        self.assertEqual([t for t, _ in fills][-2:], ['rectangle', 'text'])
        self.assertEqual(fills[-2][1], 'white')
        self.assertEqual(canvas.itemcget(canvas.find_all()[-1], 'text'), '57/256 KB used (25 sec available)')

    def test_unsaved_initial(self) -> None:
        # Loading a file into empty buffer is not an unsaved change
        self.assertFalse(self.unsaved)

    def test_unsaved_set_by_edits(self) -> None:
        raw = self.tmp / 'beep.raw8u'
        raw.write_bytes(b'\x80' * 1000)

        def add_file() -> None:
            with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=(str(raw),)):
                self.gui._on_add_file()  # pylint: disable=protected-access

        def rename() -> None:
            self.select(1)
            with self.dialog('askstring', return_value='new name'):
                self.gui._on_edit()  # pylint: disable=protected-access

        def remove_track() -> None:
            self.select(1)
            with self.dialog('askyesno', return_value=True):
                self.gui._on_remove()  # pylint: disable=protected-access

        def remove_trigger() -> None:
            self.select(4, 1)
            with self.dialog('askyesno', return_value=True):
                self.gui._on_remove()  # pylint: disable=protected-access

        for action in [add_file, rename, remove_track, remove_trigger]:
            with self.subTest(action.__name__):
                self.gui.load_sp2mem(str(EXAMPLE2))
                self.gui._set_unsaved(False)  # pylint: disable=protected-access
                action()
                self.assertTrue(self.unsaved)

    def test_unsaved_not_set_by_cancelled_edits(self) -> None:
        self.select(1)
        with self.dialog('askyesno', return_value=False):
            self.gui._on_remove()  # pylint: disable=protected-access
        with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=()):
            self.gui._on_add_file()  # pylint: disable=protected-access
        with mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=(str(self.tmp / 'missing.raw8u'),)), \
                self.dialog('showerror'):
            self.gui._on_add_file()  # pylint: disable=protected-access
        with self.ask_trigger(None):
            self.gui._on_add_trigger()  # pylint: disable=protected-access
        self.assertFalse(self.unsaved)

    def test_unsaved_load_over_existing_data(self) -> None:
        # Flag is not set, so no warning; but loading replaces existing data
        with mock.patch.object(gui.filedialog, 'askopenfilename', return_value=str(EXAMPLE1)):
            self.gui._on_load_sp2mem()  # pylint: disable=protected-access
        self.assertEqual(self.memory, MemoryContents.from_raw(EXAMPLE1.read_bytes()))
        self.assertTrue(self.unsaved)

    def test_unsaved_cleared_by_save(self) -> None:
        self.make_unsaved()
        out = self.tmp / 'out.sp2mem'
        with mock.patch.object(gui.filedialog, 'asksaveasfilename', return_value=str(out)):
            self.gui._on_save_sp2mem()  # pylint: disable=protected-access
        self.assertFalse(self.unsaved)
        self.assertEqual(MemoryContents.from_raw(out.read_bytes()), self.memory)

    def test_unsaved_save_cancelled_or_failed(self) -> None:
        self.make_unsaved()
        with mock.patch.object(gui.filedialog, 'asksaveasfilename', return_value=''):
            self.gui._on_save_sp2mem()  # pylint: disable=protected-access
        self.assertTrue(self.unsaved)
        with mock.patch.object(gui.filedialog, 'asksaveasfilename', return_value=str(self.tmp / 'no-dir' / 'x')), \
                self.dialog('showerror') as showerror:
            self.gui._on_save_sp2mem()  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertTrue(self.unsaved)

    def test_unsaved_warnings(self) -> None:
        """Read info / Erase all / load sp2mem / close warn about unsaved data, and do nothing if cancelled"""
        actions = {
            'read info': '_on_read_info',
            'erase all': '_on_erase_all',
            'load sp2mem': '_on_load_sp2mem',
            'close': '_on_close',
        }
        for desc, handler in actions.items():
            with self.subTest(desc):
                self.gui.load_sp2mem(str(EXAMPLE2))
                self.make_unsaved()
                memory_before = self.memory
                with self.dialog('askyesno', return_value=False) as askyesno, \
                        mock.patch.object(gui.filedialog, 'askopenfilename') as askopenfilename, \
                        mock.patch.object(self.root, 'destroy') as destroy:
                    getattr(self.gui, handler)()
                askyesno.assert_called_once()
                self.assertEqual(askyesno.call_args.args[0], 'Unsaved changes')
                message = askyesno.call_args.args[1]
                self.assertIn('save sp2mem', message)
                self.assertIn('Upload', message)
                askopenfilename.assert_not_called()
                destroy.assert_not_called()
                self.assertEqual(self.memory, memory_before)
                self.assertTrue(self.unsaved)
                self.assertEqual(self.board.uploads, [])

    def test_no_warning_without_unsaved(self) -> None:
        with mock.patch.object(self.root, 'destroy') as destroy:
            self.gui._on_close()  # pylint: disable=protected-access
        destroy.assert_called_once()

    def test_close_discard(self) -> None:
        self.make_unsaved()
        with self.dialog('askyesno', return_value=True), mock.patch.object(self.root, 'destroy') as destroy:
            self.gui._on_close()  # pylint: disable=protected-access
        destroy.assert_called_once()

    def test_read_info_discard(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.make_unsaved()
        with self.dialog('askyesno', return_value=True):
            self.gui._on_read_info()  # pylint: disable=protected-access
        self.assertEqual([t.triggers for t in self.memory.tracks],
                         [t.triggers for t in MemoryContents.from_raw(EXAMPLE1.read_bytes()).tracks])
        self.assertFalse(self.unsaved)

    def test_erase_discard(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.make_unsaved()
        with self.dialog('askyesno', return_value=True) as askyesno:
            self.gui._on_erase_all()  # pylint: disable=protected-access
        # Unsaved warning, then usual erase confirmation
        self.assertEqual([c.args[0] for c in askyesno.call_args_list], ['Unsaved changes', 'Erase all'])
        self.assertEqual(self.board.mem, b'\xff' * len(self.board.mem))
        self.assertEqual(self.memory.tracks, ())
        self.assertFalse(self.unsaved)

    def test_load_discard(self) -> None:
        self.make_unsaved()
        with self.dialog('askyesno', return_value=True), \
                mock.patch.object(gui.filedialog, 'askopenfilename', return_value=str(EXAMPLE1)):
            self.gui._on_load_sp2mem()  # pylint: disable=protected-access
        self.assertEqual(self.memory, MemoryContents.from_raw(EXAMPLE1.read_bytes()))
        # Loaded over existing data, so it is unsaved again
        self.assertTrue(self.unsaved)

    # Upload

    def board_contents(self) -> MemoryContents:
        return MemoryContents.from_raw(bytes(self.board.mem))

    def test_upload_loaded_file(self) -> None:
        self.gui._on_upload()  # pylint: disable=protected-access
        data = EXAMPLE2.read_bytes()
        self.assertEqual(bytes(self.board.mem[:len(data)]), data)
        self.assertEqual(self.board.mem[len(data):], b'\xff' * (len(self.board.mem) - len(data)))
        self.assertFalse(self.unsaved)
        # Buffer now shows board contents
        self.assertEqual([(t.name, t.triggers) for t in self.memory.tracks],
                         [(t.name, t.triggers) for t in self.orig.tracks])

    def test_upload_edits(self) -> None:
        """Edit what was read from the board, then upload: only header and new tracks are sent"""
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        raw = self.tmp / 'beep.raw8u'
        raw.write_bytes(b'\x42' * 1000)
        with self.dialog('askyesno', return_value=True), self.dialog('askstring', return_value='renamed'), \
                mock.patch.object(gui.filedialog, 'askopenfilenames', return_value=(str(raw),)):
            self.select(0)
            self.gui._on_remove()  # pylint: disable=protected-access
            self.select(1)
            self.gui._on_edit()  # pylint: disable=protected-access
            self.select(3, 1)
            self.gui._on_remove()  # pylint: disable=protected-access
            self.gui._on_add_file()  # pylint: disable=protected-access
        self.assertTrue(self.unsaved)

        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertFalse(self.unsaved)
        new_start = self.orig.tracks[-1].start + 8192
        self.assertEqual(self.board.uploads, [(new_start, 1024), (0, 512)])

        board = self.board_contents()
        self.assertEqual(board.warnings, ())
        self.assertEqual([t.name for t in board.tracks],
                         ['sine:400,1', 'renamed', 'sine:800,1', 'sine:1200,1', 'sine:1600,1', 'sine:1800,1', 'beep'])
        self.assertEqual([str(t) for t in board.tracks[3].triggers], ['EVENT_1'])
        self.assertEqual([t.start for t in board.tracks], [t.start for t in self.orig.tracks[1:]] + [new_start])
        for track in board.tracks[:6]:
            assert track.origin is not None
            self.assertEqual(track.origin.data, EXAMPLE2.read_bytes()[track.start:track.start + track.size])
        assert board.tracks[6].origin is not None
        self.assertEqual(board.tracks[6].origin.data, b'\x42' * 1000)
        self.assertEqual([t.name for t in self.memory.tracks], [t.name for t in board.tracks])

    def test_upload_file_over_board(self) -> None:
        """Read board, load file, upload: all tracks of the file are sent"""
        self.board.load(EXAMPLE1.read_bytes())
        self.gui.read_info()
        self.gui.load_sp2mem(str(EXAMPLE2))
        self.assertTrue(self.unsaved)
        self.gui._on_upload()  # pylint: disable=protected-access
        data = EXAMPLE2.read_bytes()
        self.assertEqual(bytes(self.board.mem[:len(data)]), data)
        self.assertFalse(self.unsaved)

    def test_upload_nothing_changed(self) -> None:
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertEqual(self.board.uploads, [])
        self.assertFalse(self.unsaved)

    def test_upload_failure(self) -> None:
        self.make_unsaved()
        self.board.fail_upload = True
        with self.dialog('showerror') as showerror:
            self.gui._on_upload()  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertIn('Fake upload failure', showerror.call_args.args[1])
        self.assertTrue(self.unsaved)

        # Retry works
        self.board.fail_upload = False
        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertFalse(self.unsaved)
        self.assertEqual(self.board_contents().tracks[0].triggers, ())

    def test_upload_out_of_space(self) -> None:
        self.board = FakeBoard(size_kb=32)
        with mock.patch.object(gui, 'BoardConnection', return_value=self.board), self.dialog('showerror') as showerror:
            self.gui._on_upload()  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertIn('out of space', showerror.call_args.args[1])


    # Board swap detection

    def read_board_and_edit(self) -> None:
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        self.make_unsaved()

    def test_swap_refuses_upload(self) -> None:
        self.read_board_and_edit()
        self.board.load(EXAMPLE1.read_bytes())
        with self.dialog('showerror') as showerror:
            self.gui._on_upload()  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertIn('Board contents changed since they were last read', showerror.call_args.args[1])
        self.assertEqual(self.board.uploads, [])
        self.assertEqual(bytes(self.board.mem[:len(EXAMPLE1.read_bytes())]), EXAMPLE1.read_bytes())
        self.assertTrue(self.unsaved)

    def test_swap_refuses_erase(self) -> None:
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        self.board.load(EXAMPLE1.read_bytes())
        with self.dialog('askyesno', return_value=True), self.dialog('showerror') as showerror:
            self.gui._on_erase_all()  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertIn('Board contents changed', showerror.call_args.args[1])
        self.assertEqual(bytes(self.board.mem[:len(EXAMPLE1.read_bytes())]), EXAMPLE1.read_bytes())

    def test_swap_refuses_save(self) -> None:
        """Saving contents read from board downloads track data, so it is checked too"""
        self.read_board_and_edit()
        self.board.load(EXAMPLE1.read_bytes())
        out = self.tmp / 'out.sp2mem'
        with mock.patch.object(gui.filedialog, 'asksaveasfilename', return_value=str(out)), \
                self.dialog('showerror') as showerror:
            self.gui._on_save_sp2mem()  # pylint: disable=protected-access
        self.assertIn('Board contents changed', showerror.call_args.args[1])
        self.assertFalse(out.exists())
        self.assertTrue(self.unsaved)

    def test_swap_refuses_upload_of_loaded_file(self) -> None:
        """Even full upload of a loaded file is refused if a different board was read earlier"""
        self.board.load(EXAMPLE1.read_bytes())
        self.gui.read_info()
        self.gui.load_sp2mem(str(EXAMPLE2))
        self.board.load(b'')
        with self.dialog('showerror') as showerror:
            self.gui._on_upload()  # pylint: disable=protected-access
        self.assertIn('Board contents changed', showerror.call_args.args[1])
        self.assertEqual(self.board.uploads, [])

    def test_swap_then_read_info(self) -> None:
        """After reading the new board, writes are allowed again"""
        self.read_board_and_edit()
        self.board.load(EXAMPLE1.read_bytes())
        with self.dialog('showerror'):
            self.gui._on_upload()  # pylint: disable=protected-access
        with self.dialog('askyesno', return_value=True):
            self.gui._on_read_info()  # pylint: disable=protected-access
        self.make_unsaved()
        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertFalse(self.unsaved)
        self.assertEqual(self.board_contents().tracks[0].triggers, ())

    def test_no_swap_repeated_uploads(self) -> None:
        """Own writes do not look like a board swap"""
        self.read_board_and_edit()
        self.gui._on_upload()  # pylint: disable=protected-access
        with self.dialog('askyesno', return_value=True):
            self.select(1)
            self.gui._on_remove()  # pylint: disable=protected-access
        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertEqual(len(self.board_contents().tracks), 6)
        with self.dialog('askyesno', return_value=True):
            self.gui._on_erase_all()  # pylint: disable=protected-access
        self.assertEqual(self.board_contents().tracks, ())

    def test_save_board_contents_with_edits(self) -> None:
        """Saving contents read from board keeps the edits"""
        self.board.load(EXAMPLE2.read_bytes())
        self.gui.read_info()
        self.select(1)
        with self.dialog('askstring', return_value='renamed'):
            self.gui._on_edit()  # pylint: disable=protected-access
        out = self.tmp / 'out.sp2mem'
        with mock.patch.object(gui.filedialog, 'asksaveasfilename', return_value=str(out)):
            self.gui._on_save_sp2mem()  # pylint: disable=protected-access
        saved = MemoryContents.from_raw(out.read_bytes())
        self.assertEqual(saved.tracks[1].name, 'renamed')
        self.assertEqual(out.read_bytes()[256:], EXAMPLE2.read_bytes()[256:])
        self.assertFalse(self.unsaved)



class TestUsage(unittest.TestCase):
    """Space usage calculations (no display needed)"""

    def test_text(self) -> None:
        example2 = MemoryContents.from_raw(EXAMPLE2.read_bytes())
        self.assertEqual(gui.usage_text(example2, 256), ('57/256 KB used (25 sec available)', True))
        self.assertEqual(gui.usage_text(MemoryContents(), 256), ('1/256 KB used (32 sec available)', True))
        self.assertEqual(gui.usage_text(example2, 32), ('57/32 KB used (does not fit!)', False))
        # Slightly too big (57600 bytes > 56KB)
        self.assertEqual(gui.usage_text(example2, 57600 // 1024 + 0), ('57/56 KB used (does not fit!)', False))

    def test_segments(self) -> None:
        mem = MemoryContents.from_raw(EXAMPLE2.read_bytes())
        segments = gui.usage_segments(mem)
        self.assertEqual(segments[0], (0, 256, gui.USAGE_HEADER_COLOR))
        self.assertEqual(segments[1], (256, 256 + 8192, gui.USAGE_TRACK_COLORS[0]))
        self.assertEqual(len(segments), 8)
        # Holes from removed tracks are not covered by any segment
        removed = mem.without_track(1)
        self.assertEqual([(s, e) for s, e, _ in gui.usage_segments(removed)][1:3],
                         [(256, 8448), (16640, 24832)])
        # Colors repeat for many tracks
        many = MemoryContents()
        for i in range(12):
            many, _ = many.with_track(audio.AudioFile(f't{i}', b'\x80' * 10, audio.Compression.RAW8U))
        colors = [c for _, _, c in gui.usage_segments(many)][1:]
        self.assertEqual(colors[len(gui.USAGE_TRACK_COLORS)], gui.USAGE_TRACK_COLORS[0])


class TestGuiBoardFailure(unittest.TestCase):
    """Real BoardConnection with simulated serial port: board stops responding"""

    def setUp(self) -> None:
        root = _make_root()
        if root is None:
            self.skipTest('No display available')
        self.root = root
        self.addCleanup(self.root.destroy)
        handlers_before = list(logging.getLogger().handlers)
        self.addCleanup(lambda: logging.getLogger().handlers.__setitem__(slice(None), handlers_before))

        self.port = FakeSerial()
        self.port.mem[:len(EXAMPLE2.read_bytes())] = EXAMPLE2.read_bytes()
        self.opens = 0

        def open_port(*_args: Any, **_kwargs: Any) -> FakeSerial:
            self.opens += 1
            self.port.closed = False
            return self.port

        for patcher in [mock.patch.object(connection.serial, 'serial_for_url', side_effect=open_port),
                        mock.patch.object(connection, 'BOOT_TIMEOUT_S', 0.3)]:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.gui = gui.SoundplayGui(self.root)
        self.gui.select_port('/dev/fake')

    def test_read_info_after_power_off(self) -> None:
        """Read info, board turned off, Read info fails with error and closes port, retry reopens"""
        self.gui._on_read_info()  # pylint: disable=protected-access
        self.assertEqual(len(self.gui._uploader.memory.tracks), 7)  # pylint: disable=protected-access
        self.assertEqual(self.opens, 1)

        self.port.power_off()
        with mock.patch.object(gui.messagebox, 'showerror') as showerror:
            self.gui._on_read_info()  # pylint: disable=protected-access
        showerror.assert_called_once()
        self.assertEqual(showerror.call_args.args[0], 'Read info failed')
        self.assertIn('not responding', showerror.call_args.args[1])
        self.assertTrue(self.port.closed)
        self.assertIsNone(self.gui._conn)  # pylint: disable=protected-access
        # Buffer is unchanged
        self.assertEqual(len(self.gui._uploader.memory.tracks), 7)  # pylint: disable=protected-access

        # Retry: port is reopened, board is power-cycled by enter_loader, and works again
        self.gui._on_read_info()  # pylint: disable=protected-access
        self.assertEqual(self.opens, 2)
        self.assertFalse(self.port.closed)
        self.assertEqual(len(self.gui._uploader.memory.tracks), 7)  # pylint: disable=protected-access

    def test_board_never_boots(self) -> None:
        """Board does not answer after power cycle: error, port closed, and next attempt reopens it"""
        with mock.patch.object(self.port, 'setDTR'), \
                mock.patch.object(gui.messagebox, 'showerror') as showerror:
            self.port.power_off()
            self.gui._on_read_info()  # pylint: disable=protected-access
            self.gui._on_read_info()  # pylint: disable=protected-access
        self.assertEqual(showerror.call_count, 2)
        self.assertIn('did not respond', showerror.call_args.args[1])
        self.assertEqual(self.opens, 2)
        self.assertTrue(self.port.closed)

        # Board fixed
        self.gui._on_read_info()  # pylint: disable=protected-access
        self.assertEqual(len(self.gui._uploader.memory.tracks), 7)  # pylint: disable=protected-access

    def test_upload_after_power_off(self) -> None:
        self.gui._on_read_info()  # pylint: disable=protected-access
        self.gui.select_port('/dev/fake')
        self.gui._uploader.set_triggers(0, ())  # pylint: disable=protected-access
        self.port.power_off()
        with mock.patch.object(gui.messagebox, 'showerror') as showerror:
            self.gui._on_upload()  # pylint: disable=protected-access
        self.assertEqual(showerror.call_args.args[0], 'Upload failed')
        self.assertIsNone(self.gui._conn)  # pylint: disable=protected-access

        # Retry works; board header was not changed, so it passes the board check
        self.gui._on_upload()  # pylint: disable=protected-access
        self.assertEqual(MemoryContents.from_header(bytes(self.port.mem)).tracks[0].triggers, ())

    def test_board_changed_keeps_connection(self) -> None:
        """Board swap is not a communication error, so port stays open"""
        self.gui._on_read_info()  # pylint: disable=protected-access
        self.port.mem[:len(EXAMPLE1.read_bytes())] = EXAMPLE1.read_bytes()
        with mock.patch.object(gui.messagebox, 'showerror') as showerror:
            self.gui._on_upload()  # pylint: disable=protected-access
        self.assertIn('Board contents changed', showerror.call_args.args[1])
        self.assertIsNotNone(self.gui._conn)  # pylint: disable=protected-access
        self.assertEqual(self.opens, 1)



@unittest.skipIf(sys.platform == 'win32', 'os.kill(SIGINT) works differently on Windows')
class TestGuiSigint(unittest.TestCase):

    def test_ctrl_c_without_gui_events(self) -> None:
        """Ctrl-C stops main loop even if there are no GUI events (e.g. mouse is not moving)"""
        root = _make_root()
        if root is None:
            self.skipTest('No display available')
        self.addCleanup(root.destroy)
        old_handler = signal.getsignal(signal.SIGINT)
        self.addCleanup(signal.signal, signal.SIGINT, old_handler)

        interrupted = gui._install_sigint_handler(root)  # pylint: disable=protected-access
        # Fallback, so the test fails instead of hanging
        root.after(3000, root.quit)
        threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGINT)).start()
        t0 = time.monotonic()
        root.mainloop()
        elapsed = time.monotonic() - t0

        self.assertEqual(interrupted, [True])
        self.assertLess(elapsed, 1.5)
        # Second Ctrl-C would kill the program
        self.assertIs(signal.getsignal(signal.SIGINT), signal.SIG_DFL)


if __name__ == '__main__':
    unittest.main()
