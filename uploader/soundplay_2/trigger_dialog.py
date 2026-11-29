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
Dialog to edit a single trigger (event and flags).

The contents are generated from settings.json (via memory.get_trigger_settings()), so adding new
events or flag fields there does not need any changes here.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .memory import Trigger, TriggerFlagField, get_trigger_settings

UNKNOWN_SUFFIX = "(not in settings.json)"


class TriggerDialog(tk.Toplevel):  # pylint: disable=too-many-ancestors,too-many-instance-attributes
    """
    Modal dialog to edit trigger. After it is closed, "result" is the new trigger, or None if cancelled.
    Use ask_trigger() to show it and wait for the result.
    """

    def __init__(self, parent: tk.Misc, title: str, initial: Trigger, subtitle: str = "") -> None:
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.result: Trigger | None = None

        groups, self._fields = get_trigger_settings()

        # Event choices: (label, event code). Keep unknown event of the initial trigger, so it is not lost.
        self._event_choices: list[tuple[str, int]] = [
            (f"{name}  —  {group.name}", code) for group in groups for code, name in group.events]
        if initial.event not in {code for _, code in self._event_choices}:
            self._event_choices.append((f"0x{initial.event:X}  {UNKNOWN_SUFFIX}", initial.event))

        # Flag choices for each field: (label, field value). Same for unknown values.
        self._field_choices: list[list[tuple[str, int]]] = []
        for field in self._fields:
            choices = [(f"{short}  —  {long}" if long else short, idx)
                       for idx, (short, long) in enumerate(field.values)]
            current = field.get(initial.flags)
            if current >= len(field.values):
                choices.append((f"{current}  {UNKNOWN_SUFFIX}", current))
            self._field_choices.append(choices)

        # Flag bits which are not described by any field: kept as is
        known_mask = 0
        for field in self._fields:
            known_mask |= field.mask
        self._other_flags = initial.flags & ~known_mask

        self._build(subtitle)
        self.set_trigger(initial)

        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.bind("<Return>", lambda _event: self._on_save())
        self.bind("<KP_Enter>", lambda _event: self._on_save())
        self.bind("<Escape>", lambda _event: self._on_cancel())

    def _build(self, subtitle: str) -> None:
        body = ttk.Frame(self, padding=12)
        body.pack(fill=tk.BOTH, expand=True)
        row = 0
        if subtitle:
            ttk.Label(body, text=subtitle).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=(0, 8))
            row += 1

        ttk.Label(body, text="Event:").grid(row=row, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        self.event_combo = self._combo(body, [label for label, _ in self._event_choices])
        self.event_combo.grid(row=row, column=1, sticky=tk.EW, pady=4)
        row += 1

        flags_frame = ttk.LabelFrame(body, text="Flags", padding=8)
        flags_frame.grid(row=row, column=0, columnspan=2, sticky=tk.EW, pady=(8, 4))
        flags_frame.columnconfigure(1, weight=1)
        row += 1

        self.field_combos: list[ttk.Combobox] = []
        frow = 0
        for field, choices in zip(self._fields, self._field_choices):
            ttk.Label(flags_frame, text=f"{field.name}:").grid(row=frow, column=0, sticky=tk.W, padx=(0, 8))
            combo = self._combo(flags_frame, [label for label, _ in choices])
            combo.grid(row=frow, column=1, sticky=tk.EW, pady=(4, 0))
            self.field_combos.append(combo)
            frow += 1
            if field.description:
                ttk.Label(flags_frame, text=field.description, foreground="gray40").grid(
                    row=frow, column=1, sticky=tk.W, pady=(0, 4))
                frow += 1

        if self._other_flags:
            ttk.Label(flags_frame, text=f"Other flag bits (kept as is): 0x{self._other_flags:X}").grid(
                row=frow, column=0, columnspan=2, sticky=tk.W, pady=(4, 0))

        self.preview = ttk.Label(body, text="")
        self.preview.grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))
        row += 1

        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=2, sticky=tk.E, pady=(12, 0))
        ttk.Button(buttons, text="Save", command=self._on_save, default=tk.ACTIVE).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="Cancel", command=self._on_cancel).pack(side=tk.LEFT)

    def _combo(self, parent: tk.Misc, labels: list[str]) -> ttk.Combobox:
        combo = ttk.Combobox(parent, values=labels, state="readonly", width=max(len(label) for label in labels) + 2)
        combo.bind("<<ComboboxSelected>>", lambda _event: self._update_preview())
        return combo

    @property
    def fields(self) -> tuple[TriggerFlagField, ...]:
        return self._fields

    def set_trigger(self, trigger: Trigger) -> None:
        """Show given trigger in the widgets"""
        self.event_combo.current([code for _, code in self._event_choices].index(trigger.event))
        for field, choices, combo in zip(self._fields, self._field_choices, self.field_combos):
            combo.current([value for _, value in choices].index(field.get(trigger.flags)))
        self._update_preview()

    def current_trigger(self) -> Trigger:
        """Trigger, as currently selected in the widgets"""
        event = self._event_choices[self.event_combo.current()][1]
        flags = self._other_flags
        for field, choices, combo in zip(self._fields, self._field_choices, self.field_combos):
            flags = field.put(flags, choices[combo.current()][1])
        return Trigger(event=event, flags=flags)

    def _update_preview(self) -> None:
        # Same text as used by sp2_uploader.py --trigger option
        self.preview.configure(text=f"Trigger: {self.current_trigger()}")

    def _on_save(self) -> None:
        self.result = self.current_trigger()
        self.destroy()

    def _on_cancel(self) -> None:
        self.result = None
        self.destroy()


def ask_trigger(parent: tk.Misc, title: str, initial: Trigger, subtitle: str = "") -> Trigger | None:
    """Show modal trigger dialog, return new trigger or None if cancelled."""
    dialog = TriggerDialog(parent, title, initial, subtitle)
    toplevel = parent.winfo_toplevel()
    # Transient window of a hidden parent may never be shown, so only do this if parent is visible
    if toplevel.winfo_viewable():
        dialog.transient(toplevel)
        # Center over parent window
        dialog.update_idletasks()
        x = toplevel.winfo_rootx() + (toplevel.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = toplevel.winfo_rooty() + (toplevel.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
    dialog.wait_visibility()
    dialog.grab_set()
    dialog.event_combo.focus_set()
    parent.wait_window(dialog)
    return dialog.result
