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
Tests for trigger editing dialog (soundplay_2.trigger_dialog). Needs a display, skipped if there is none.

Run from uploader/ directory with "make tests".
"""

import tkinter as tk
from typing import Optional
import unittest
from unittest import mock

from soundplay_2 import memory, trigger_dialog
from soundplay_2.memory import Trigger, TriggerEventGroup, TriggerFlagField
from soundplay_2.trigger_dialog import TriggerDialog

FALL_A = 0x40


def _make_root() -> Optional[tk.Tk]:
    try:
        root = tk.Tk()
    except tk.TclError:
        return None
    root.withdraw()
    return root


class TestTriggerDialog(unittest.TestCase):

    def setUp(self) -> None:
        root = _make_root()
        if root is None:
            self.skipTest('No display available')
        self.root = root
        self.addCleanup(self.root.destroy)

    def make(self, initial: Trigger) -> TriggerDialog:
        dialog = TriggerDialog(self.root, 'Edit trigger', initial, subtitle='Trigger 1 of track 1')
        self.addCleanup(lambda: dialog.winfo_exists() and dialog.destroy())
        return dialog

    @staticmethod
    def labels(combo: 'tk.ttk.Combobox') -> list[str]:  # type: ignore[name-defined]
        return [str(v) for v in combo.cget('values')]

    def press(self, dialog: TriggerDialog, key: str) -> None:
        """Key events go to the focused widget, so give focus to the dialog first"""
        dialog.wait_visibility()
        dialog.event_combo.focus_force()
        dialog.update()
        dialog.event_combo.event_generate(f'<KeyPress-{key}>')
        if dialog.winfo_exists():
            dialog.update()

    def preview(self, dialog: TriggerDialog) -> str:
        return str(dialog.preview.cget('text'))

    def test_generated_from_settings(self) -> None:
        groups, fields = memory.get_trigger_settings()
        dialog = self.make(Trigger(FALL_A))
        # All events, each with its group name
        expected_events = [f'{name}  —  {group.name}' for group in groups for _, name in group.events]
        self.assertEqual(self.labels(dialog.event_combo), expected_events)
        self.assertIn('FALL_A  —  Input falling edge (connected to GND)', expected_events)
        # One combobox per flag field, with all values
        self.assertEqual(len(dialog.field_combos), len(fields))
        for field, combo in zip(fields, dialog.field_combos):
            self.assertEqual(len(self.labels(combo)), len(field.values))
        repeat = [combo for field, combo in zip(fields, dialog.field_combos) if field.name == 'REPEAT'][0]
        self.assertEqual(self.labels(repeat)[1], 'X2  —  Repeat 2 times')

    def test_default_emits_nothing(self) -> None:
        dialog = self.make(Trigger(FALL_A))
        emit = dialog.field_combos[[f.name for f in dialog.fields].index('EMIT_EVENT_X')]
        self.assertEqual(emit.get(), 'NONE  —  Do not emit any event')
        self.assertIn('POWER_UP  —  Internal events', self.labels(dialog.event_combo))

    def test_custom_settings(self) -> None:
        """Dialog uses whatever is in settings: nothing is hardcoded"""
        settings = (
            (TriggerEventGroup('Group one', ((0x40, 'FIRST'), (0x41, 'SECOND'))),),
            (TriggerFlagField('COLOR', 'Pick a color', 3, 2, (('RED', ''), ('GREEN', 'Green light'), ('BLUE', ''))),),
        )
        with mock.patch.object(trigger_dialog, 'get_trigger_settings', return_value=settings):
            dialog = self.make(Trigger(0x41, flags=3 << 3))
        self.assertEqual(self.labels(dialog.event_combo), ['FIRST  —  Group one', 'SECOND  —  Group one'])
        # Value 3 of 2-bit field is not described, so it is added
        self.assertEqual(self.labels(dialog.field_combos[0]),
                         ['RED', 'GREEN  —  Green light', 'BLUE', '3  (not in settings.json)'])
        self.assertEqual(dialog.current_trigger(), Trigger(0x41, flags=3 << 3))
        dialog.field_combos[0].current(1)
        self.assertEqual(dialog.current_trigger(), Trigger(0x41, flags=1 << 3))

    def test_roundtrip(self) -> None:
        """Every trigger shown in dialog comes back unchanged"""
        for text in ['FALL_A', 'FALL_B,INTERRUPTABLE,AUX_OUT=BLINK', 'EVENT_1,REPEAT=FOREVER,PAUSE=S_1_0',
                     'LEVELS_ABCD_1111,WHILE_ACTIVE,VOLUME=12PCT,EMIT_EVENT_X=EVENT_7']:
            with self.subTest(text):
                trigger = Trigger.from_string(text)
                dialog = self.make(trigger)
                self.assertEqual(dialog.current_trigger(), trigger)
                self.assertEqual(self.preview(dialog), f'Trigger: {text}')

    def test_unknown_values_kept(self) -> None:
        """Event and flag bits which are not in settings.json are not lost"""
        trigger = Trigger(0x7F, flags=(1 << 20) | (1 << 2))
        dialog = self.make(trigger)
        self.assertEqual(dialog.event_combo.get(), '0x7F  (not in settings.json)')
        self.assertEqual(dialog.current_trigger(), trigger)
        # Changing a known field keeps unknown bits
        dialog.event_combo.current(0)
        dialog.field_combos[[f.name for f in dialog.fields].index('REPEAT')].current(3)
        self.assertEqual(dialog.current_trigger(), Trigger(FALL_A, flags=(1 << 20) | (3 << 2)))

    def test_change(self) -> None:
        dialog = self.make(Trigger(FALL_A))
        names = [f.name for f in dialog.fields]
        dialog.event_combo.set('EVENT_2  —  Internal events')
        dialog.field_combos[names.index('AUX_OUT')].current(2)
        dialog.field_combos[names.index('INTERRUPTABLE')].current(1)
        dialog.event_combo.event_generate('<<ComboboxSelected>>')
        self.assertEqual(self.preview(dialog), 'Trigger: EVENT_2,INTERRUPTABLE,AUX_OUT=PULSE_ONCE')
        dialog._on_save()  # pylint: disable=protected-access
        self.assertEqual(dialog.result, Trigger.from_string('EVENT_2,INTERRUPTABLE,AUX_OUT=PULSE_ONCE'))
        self.assertFalse(dialog.winfo_exists())

    def test_cancel(self) -> None:
        for how in ['button', 'escape', 'close']:
            with self.subTest(how):
                dialog = self.make(Trigger(FALL_A))
                dialog.field_combos[0].current(1)
                if how == 'button':
                    dialog._on_cancel()  # pylint: disable=protected-access
                elif how == 'escape':
                    self.press(dialog, 'Escape')
                else:
                    self.root.call(dialog.protocol('WM_DELETE_WINDOW'))
                self.assertIsNone(dialog.result)
                self.assertFalse(dialog.winfo_exists())

    def test_enter_saves(self) -> None:
        dialog = self.make(Trigger(FALL_A))
        dialog.field_combos[0].current(1)
        self.press(dialog, 'Return')
        self.assertEqual(dialog.result, Trigger(FALL_A, flags=1))

    def test_ask_trigger(self) -> None:
        """Modal helper returns result once dialog is closed"""
        def press_save() -> None:
            for widget in self.root.winfo_children():
                if isinstance(widget, TriggerDialog):
                    widget.field_combos[0].current(1)
                    widget._on_save()  # pylint: disable=protected-access
        self.root.after(300, press_save)
        result = trigger_dialog.ask_trigger(self.root, 'Add trigger', Trigger(FALL_A))
        self.assertEqual(result, Trigger(FALL_A, flags=1))


if __name__ == '__main__':
    unittest.main()
