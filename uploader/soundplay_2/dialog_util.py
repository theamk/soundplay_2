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
"""Helpers for modal dialogs."""

from __future__ import annotations

import tkinter as tk


def run_modal(dialog: tk.Toplevel, parent: tk.Misc, focus: tk.Misc | None = None) -> None:
    """Show dialog centered over parent, and wait until it is closed."""
    toplevel = parent.winfo_toplevel()
    # Transient window of a hidden parent may never be shown, so only do this if parent is visible
    if toplevel.winfo_viewable():
        dialog.transient(toplevel)
        dialog.update_idletasks()
        x = toplevel.winfo_rootx() + (toplevel.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = toplevel.winfo_rooty() + (toplevel.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
    dialog.wait_visibility()
    dialog.grab_set()
    (focus or dialog).focus_set()
    parent.wait_window(dialog)
