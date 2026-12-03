# Copyright (C) 2026 theamk
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Tkinter/ttk GUI scaffold for soundplay_2 uploader."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from contextlib import suppress
import logging
from pathlib import Path
import queue
import signal
import threading
import traceback
import types
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

from . import audio
from .connection import BoardConnection, BoardError, list_serial_ports
from .memory import FileFormatError, MemoryContents, MemoryTrackEntry, default_trigger
from .record_dialog import ask_recording
from .trigger_dialog import ask_trigger
from .uploader import BoardChanged, Uploader



class _TextLogHandler(logging.Handler):  # pylint: disable=too-few-public-methods
    """Forward logging records to a Tk text widget."""

    POLL_MS = 100

    def __init__(self, text_widget: tk.Text) -> None:
        super().__init__()
        self._text = text_widget
        # Messages from other threads: Tk widgets may only be used from GUI thread
        self._pending: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._text.after(self.POLL_MS, self._poll)

    def _append(self, message: str) -> None:
        self._text.insert(tk.END, message + "\n")
        self._text.see(tk.END)

    def _drain(self) -> None:
        while True:
            try:
                message = self._pending.get_nowait()
            except queue.Empty:
                return
            self._append(message)

    def _poll(self) -> None:
        self._drain()
        if self._text.winfo_exists():
            self._text.after(self.POLL_MS, self._poll)

    def emit(self, record: logging.LogRecord) -> None:
        message = self.format(record)
        if threading.current_thread() is not threading.main_thread():
            self._pending.put(message)
            return
        # Board operations run in GUI thread and block the event loop, so show the message
        # right away (and redraw), instead of after the whole operation is done.
        self._drain()  # Keep order
        self._append(message)
        self._text.update_idletasks()


# Preferred fonts, first available is used. Only takes effect if Tk is built with Xft support.
UI_FONT_FAMILIES = ("Segoe UI", "Cantarell", "Ubuntu", "Noto Sans", "DejaVu Sans", "Liberation Sans")
MONO_FONT_FAMILIES = ("Consolas", "Ubuntu Mono", "DejaVu Sans Mono", "Noto Mono", "Liberation Mono")
UI_FONT_SIZE = 10


def setup_style(root: tk.Tk) -> str | None:
    """
    Pick theme and fonts. Uses built-in "clam" theme, so no extra dependencies are needed.
    Returns a hint for the user if nice fonts are not available.
    """
    hint = None
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    families = set(tkfont.families(root))
    ui_family = next((f for f in UI_FONT_FAMILIES if f in families), None)
    mono_family = next((f for f in MONO_FONT_FAMILIES if f in families), None)
    if ui_family is not None:
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont",
                     "TkSmallCaptionFont", "TkIconFont", "TkTooltipFont"):
            tkfont.nametofont(name, root).configure(family=ui_family, size=UI_FONT_SIZE)
        tkfont.nametofont("TkHeadingFont", root).configure(weight="bold")
    elif root.tk.call("tk", "windowingsystem") == "x11":
        # No scalable fonts: Tk was built without Xft (e.g. uv-managed Python), keep defaults.
        # (On Windows and macOS, Tk always uses native fonts.)
        hint = (f"Tk has no anti-aliased fonts ({len(families)} font families); for nicer fonts, run with "
                "a system Python which has tkinter installed (e.g. python3-tk package)")
    if mono_family is not None:
        tkfont.nametofont("TkFixedFont", root).configure(family=mono_family, size=UI_FONT_SIZE)

    # Highlighted button (e.g. Upload when there are unsaved changes)
    style.configure("Highlight.TButton", background="#ffb74d")
    style.map("Highlight.TButton", background=[("pressed", "#f59b00"), ("active", "#ffc870")])

    # Treeview does not adjust row height to the font
    linespace = tkfont.nametofont("TkDefaultFont", root).metrics("linespace")
    style.configure("Treeview", rowheight=linespace + 6)
    return hint


def track_details(track: MemoryTrackEntry) -> str:
    """Short description for track list, e.g. "2.00s, RAW8U, POWER_UP" """
    # Triggers themselves contain commas (e.g. "FALL_D,REPEAT=FOREVER"), so separate them differently
    triggers = "; ".join(str(trigger) for trigger in track.triggers) or "no triggers"
    return f"{track.duration_s:.2f}s, {track.compression.name}, {triggers}"


# Assumed EEPROM size until it is read from the board
DEFAULT_EEPROM_SIZE_KB = 256

# Space usage bar colors: header, then tracks (cycled)
USAGE_HEADER_COLOR = "gray55"
USAGE_TRACK_COLORS = ("#4e79a7", "#f28e2b", "#59a14f", "#e15759", "#b07aa1",
                      "#76b7b2", "#edc948", "#9c755f", "#ff9da7", "#86bc86")
USAGE_FREE_COLOR = "white"


def usage_segments(memory: MemoryContents) -> list[tuple[int, int, str]]:
    """Used parts of EEPROM as (start, end, color), in bytes: header, then tracks (with padding)."""
    segments = [(0, memory.header_len(), USAGE_HEADER_COLOR)]
    for idx, track in enumerate(memory.tracks):
        color = USAGE_TRACK_COLORS[idx % len(USAGE_TRACK_COLORS)]
        segments.append((track.start, track.start + track.size_with_padding(), color))
    return segments


def usage_text(memory: MemoryContents, eeprom_size_kb: int) -> tuple[str, bool]:
    """Space usage summary, e.g. "5/256 KB used (31 sec available)"; and whether contents fit at all."""
    used = memory.used_bytes()
    total = eeprom_size_kb * 1024
    used_kb = (used + 1023) // 1024
    if used > total:
        return f"{used_kb}/{eeprom_size_kb} KB used (does not fit!)", False
    # New tracks are added after the last one, so space in holes (from removed tracks) is not counted
    available_s = int(audio.calculate_duration_s(total - used, audio.Compression.RAW8U))
    return f"{used_kb}/{eeprom_size_kb} KB used ({available_s} sec available)", True


class SoundplayGui:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """Main GUI window for uploader operations."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("soundplay_2 uploader")
        style_hint = setup_style(self.root)

        self.logger = logging.getLogger("soundplay_2.gui")
        self.serial_port = tk.StringVar(value="")
        self._uploader = Uploader()
        self._conn: BoardConnection | None = None
        self._conn_port: str | None = None
        self._uploader_raw_file: str | None = None
        # Tree item id -> (track index, trigger index or None if item is a track)
        self._tree_items: dict[str, tuple[int, int | None]] = {}
        # Set when buffer has data that is neither saved to a file nor uploaded to the board.
        self._unsaved = False
        # EEPROM size of the board, updated every time we connect
        self._eeprom_size_kb = DEFAULT_EEPROM_SIZE_KB
        self.usage_text = ""  # Text shown over space usage bar

        self._build_layout()
        self._apply_min_window_size()
        self._setup_logging_to_text()
        if style_hint:
            self.logger.info(style_hint)
        self._refresh_serial_ports()
        self._populate_demo_tree()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # Default handler prints to stderr, which does not exist in stand-alone Windows executable
        self.root.report_callback_exception = self._report_callback_exception

    def _report_callback_exception(self, exc_type: type[BaseException], exc: BaseException,
                                   tb: types.TracebackType | None) -> None:
        """Show unexpected errors (program bugs) to user, with full traceback in the log pane"""
        self.logger.error("Unexpected error: %s", "".join(traceback.format_exception(exc_type, exc, tb)).rstrip())
        with suppress(Exception):
            messagebox.showerror("Unexpected error", f"{exc_type.__name__}: {exc}\n\nSee log for details.")

    def _apply_min_window_size(self) -> None:
        """Prevent shrinking the window below usable control layout size."""
        self.root.update_idletasks()
        min_width = self.root.winfo_reqwidth()
        min_height = self.root.winfo_reqheight()
        self.root.minsize(min_width, min_height)
        # Default size: a bit larger than minimum, but never smaller (e.g. with large fonts)
        self.root.geometry(f"{max(800, min_width)}x{max(600, min_height)}")

    def _build_layout(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Top section.
        top = ttk.Frame(outer)
        top.pack(fill=tk.X, pady=(0, 10))

        top_left = ttk.LabelFrame(top, text="Connection")
        top_left.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

        ttk.Label(top_left, text="Serial port:").grid(row=0, column=0, padx=(8, 4), pady=8, sticky=tk.W)
        self.port_combo = ttk.Combobox(top_left, textvariable=self.serial_port, width=16, state="readonly")
        self.port_combo.grid(row=0, column=1, padx=4, pady=8, sticky=tk.EW)
        top_left.columnconfigure(1, weight=1)

        ttk.Button(top_left, text="Read info", command=self._on_read_info).grid(
            row=0, column=2, padx=4, pady=8, sticky=tk.W
        )
        self.upload_button = ttk.Button(top_left, text="Upload", command=self._on_upload)
        self.upload_button.grid(row=0, column=3, padx=4, pady=8, sticky=tk.W)

        # Less common actions, in a menu to save space
        more = ttk.Menubutton(top_left, text="...", width=3)
        more_menu = tk.Menu(more, tearoff=False)
        more_menu.add_command(label="Refresh list of serial ports", command=self._refresh_serial_ports)
        more_menu.add_command(label="Erase all", command=self._on_erase_all)
        more_menu.add_command(label="Resume board operation", command=self._on_resume)
        more["menu"] = more_menu
        more.grid(row=0, column=4, padx=(4, 8), pady=8, sticky=tk.W)
        self.more_menu = more_menu

        top_right = ttk.LabelFrame(top, text="File")
        top_right.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Button(top_right, text="Load", command=self._on_load_sp2mem).pack(
            side=tk.LEFT, padx=8, pady=8
        )
        ttk.Button(top_right, text="Save", command=self._on_save_sp2mem).pack(
            side=tk.LEFT, padx=(0, 8), pady=8
        )

        # Middle section.
        middle = ttk.LabelFrame(outer, text="Tracks and triggers")
        middle.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        # Editing buttons below the tree: "Add File" on the left, the rest right-aligned.
        edit_bar = ttk.Frame(middle)
        edit_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=4, pady=(4, 4))

        # Space usage bar, right below the tree (packed after edit_bar, so it is above it).
        # Whole width is the whole EEPROM.
        self.usage_canvas = tk.Canvas(middle, height=22, background=USAGE_FREE_COLOR,
                                      highlightthickness=1, highlightbackground="gray60")
        self.usage_canvas.pack(side=tk.BOTTOM, fill=tk.X, padx=4, pady=(4, 0))
        self.usage_canvas.bind("<Configure>", lambda _event: self._draw_usage())
        ttk.Button(edit_bar, text="Add File", command=self._on_add_file).pack(side=tk.LEFT)
        ttk.Button(edit_bar, text="Record File", command=self._on_record_file).pack(side=tk.LEFT, padx=(6, 0))
        self.unsaved_label = ttk.Label(edit_bar, text="", foreground="red")
        self.unsaved_label.pack(side=tk.LEFT, padx=12)
        # Packed right-to-left, so they show up as "Edit", "Add trigger", "Remove"
        ttk.Button(edit_bar, text="Remove", command=self._on_remove).pack(side=tk.RIGHT)
        ttk.Button(edit_bar, text="Add trigger", command=self._on_add_trigger).pack(side=tk.RIGHT, padx=6)
        ttk.Button(edit_bar, text="Edit", command=self._on_edit).pack(side=tk.RIGHT)

        self.tree = ttk.Treeview(middle, columns=("details",), show="tree headings")
        self.tree.heading("#0", text="Item")
        self.tree.heading("details", text="Details")
        self.tree.column("#0", width=180, anchor=tk.W)
        self.tree.column("details", width=420, anchor=tk.W)

        tree_scroll = ttk.Scrollbar(middle, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Bottom section.
        bottom = ttk.LabelFrame(outer, text="Logs")
        bottom.pack(fill=tk.BOTH, expand=False)

        self.log_text = tk.Text(bottom, height=10, wrap=tk.WORD, font="TkFixedFont")
        log_scroll = ttk.Scrollbar(bottom, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)

        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def _setup_logging_to_text(self) -> None:
        self.log_text.configure(state=tk.NORMAL)

        handler = _TextLogHandler(self.log_text)
        handler.setFormatter(logging.Formatter("[%(levelname).1s] %(name)s: %(message)s"))

        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        root_logger.addHandler(handler)

    def _refresh_serial_ports(self) -> None:
        # Most likely board port first, so it gets selected by default
        ports = [device for device, _, _ in list_serial_ports()]
        self.port_combo["values"] = ports
        if ports:
            self.serial_port.set(ports[0])
            self.logger.info("Detected %d serial port(s)", len(ports))
        else:
            self.serial_port.set("")
            self.logger.info("No serial ports detected")

    def _close_connection(self, *, send_quit: bool = True) -> None:
        """Close serial port. If send_quit is set, ask board to exit loader first (start playing)."""
        if self._conn is None:
            return
        if send_quit:
            with suppress(BoardError):
                self._conn.quit()
        self._conn.close()
        self._conn = None
        self._conn_port = None
        self._uploader_raw_file = None

    def _selected_port(self) -> str | None:
        value = self.serial_port.get().strip()
        return value or None

    def _ensure_serial_connection(self) -> BoardConnection:
        selected_port = self._selected_port()
        if self._conn is not None and self._conn_port == selected_port:
            return self._conn

        self._close_connection()
        self.logger.info("Connecting to board on %s", selected_port or "auto-detected serial port")
        conn = BoardConnection(port=selected_port)
        try:
            conn.enter_loader()
        except BoardError:
            conn.close()
            raise
        # Only keep connection once it is fully working, so the next attempt reopens the port
        self._conn = conn
        self._conn_port = selected_port
        self._uploader_raw_file = None
        if conn.props is not None and conn.props.eeprom_size_kb:
            self._eeprom_size_kb = conn.props.eeprom_size_kb
            self._draw_usage()
        return self._conn

    @property
    def eeprom_size_kb(self) -> int:
        return self._eeprom_size_kb

    def _draw_usage(self) -> None:
        """Redraw space usage bar for current contents"""
        canvas = self.usage_canvas
        canvas.delete("all")
        memory = self._uploader.memory
        text, fits = usage_text(memory, self._eeprom_size_kb)
        self.usage_text = text
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        if width <= 1:
            return  # Not shown yet; will be redrawn on <Configure>
        total = self._eeprom_size_kb * 1024
        for start, end, color in usage_segments(memory):
            x0 = min(width, start * width // total)
            # At least 1 pixel, so small tracks are still visible
            x1 = min(width, max(x0 + 1, end * width // total))
            if x0 < width:
                canvas.create_rectangle(x0, 0, x1, height, fill=color, width=0)

        label = canvas.create_text(width // 2, height // 2, text=text, fill="black" if fits else "red")
        x0, y0, x1, y1 = canvas.bbox(label)
        # White box under the text, so it is readable over any color
        box = canvas.create_rectangle(x0 - 6, y0, x1 + 6, y1, fill="white", outline="gray60")
        canvas.tag_lower(box, label)

    def _board_failed(self, title: str, err: BoardError | FileFormatError) -> None:
        """Report failed operation. On communication errors, close the port, so next attempt reopens it."""
        if isinstance(err, BoardError) and not isinstance(err, BoardChanged) and self._conn is not None:
            self.logger.info("Closing serial port due to error")
            self._close_connection(send_quit=False)
        self.logger.error("%s: %s", title, err)
        messagebox.showerror(title, str(err))

    def _open_raw_snapshot(self, filename: str) -> None:
        self._close_connection()
        self.logger.info("Loading snapshot from %s", filename)
        self._uploader.read_mem(filename)
        self._uploader_raw_file = filename

    def set_memory_contents(self, memory: MemoryContents, select: tuple[int, int | None] | None = None) -> None:
        """Populate tree from memory model, optionally selecting (track index, trigger index or None)."""
        self.tree.delete(*self.tree.get_children())
        self._tree_items.clear()
        # Reverse of _tree_items, but without placeholders
        item_by_pos: dict[tuple[int, int | None], str] = {}

        for idx, track in enumerate(memory.tracks, start=1):
            track_node = self.tree.insert(
                "",
                tk.END,
                text=f"{idx}: {track.name or '(name missing)'}",
                values=(track_details(track),),
            )
            self._tree_items[track_node] = (idx - 1, None)
            item_by_pos[(idx - 1, None)] = track_node

            if track.triggers:
                for trig_idx, trig in enumerate(track.triggers, start=1):
                    trig_node = self.tree.insert(
                        track_node,
                        tk.END,
                        text=f"Trigger {trig_idx}",
                        values=(str(trig),),
                    )
                    self._tree_items[trig_node] = (idx - 1, trig_idx - 1)
                    item_by_pos[(idx - 1, trig_idx - 1)] = trig_node
            else:
                # Placeholder acts as the track itself
                placeholder = self.tree.insert(track_node, tk.END, text="(no triggers)", values=("",))
                self._tree_items[placeholder] = (idx - 1, None)

        if select is not None and select in item_by_pos:
            item_id = item_by_pos[select]
            self.tree.see(item_id)
            self.tree.selection_set(item_id)
            self.tree.focus(item_id)
        self._draw_usage()

    def _populate_demo_tree(self) -> None:
        """Initial placeholder content until real memory contents are loaded."""
        self.tree.delete(*self.tree.get_children())
        self._tree_items.clear()
        node = self.tree.insert("", tk.END, text="No tracks loaded", values=("Use Read info or Load",))
        self.tree.insert(node, tk.END, text="Trigger", values=("-",))

    def _on_tree_select(self, _event: object) -> None:
        selection = self.tree.selection()
        if not selection:
            return

        item_id = selection[0]
        text = str(self.tree.item(item_id, "text"))
        values = self.tree.item(item_id, "values")
        details = str(values[0]) if values else ""
        if details:
            self.logger.info("Selected: %s | %s", text, details)
        else:
            self.logger.info("Selected: %s", text)

    def select_port(self, port: str) -> None:
        """Select serial port by name, even if it was not auto-detected."""
        ports = list(self.port_combo["values"])
        if port not in ports:
            self.port_combo["values"] = ports + [port]
        self.serial_port.set(port)

    def _set_unsaved(self, unsaved: bool) -> None:
        self._unsaved = unsaved
        self.unsaved_label.configure(text="Unsaved changes" if unsaved else "")
        # Highlight Upload button, as this is what user most likely wants to do next
        self.upload_button.configure(style="Highlight.TButton" if unsaved else "TButton")

    def _confirm_discard_unsaved(self, action: str) -> bool:
        """If there are unsaved changes, ask user whether to discard them. Return True to proceed."""
        if not self._unsaved:
            return True
        return messagebox.askyesno(
            "Unsaved changes",
            "There are unsaved changes which will be lost.\n\n"
            "To keep them, answer No, then use \"save sp2mem\" to save them to a file, "
            "or \"Upload\" to write them to the board.\n\n"
            f"Discard changes and {action}?",
            icon=messagebox.WARNING,
        )

    def _on_close(self) -> None:
        if not self._confirm_discard_unsaved("exit"):
            return
        self.shutdown()

    def has_unsaved_changes(self) -> bool:
        return self._unsaved

    def shutdown(self) -> None:
        """Close board connection and the window, without asking anything."""
        self._close_connection()
        self.root.destroy()

    def _selected_item(self) -> tuple[int, int | None] | None:
        """Return (track index, trigger index or None) for selected tree item, show error if none."""
        selection = self.tree.selection()
        pos = self._tree_items.get(selection[0]) if selection else None
        if pos is None:
            messagebox.showerror("Nothing selected", "Select a track or a trigger first")
        return pos

    def _on_add_file(self) -> None:
        names = filedialog.askopenfilenames(
            title="Select audio files to add",
            filetypes=[
                ("Audio and RAW", "*.wav *.mp3 *.ogg *.flac *.raw8u"),
                ("All files", "*"),
            ],
        )
        if not names:
            return
        self._add_files(names)

    def _on_record_file(self) -> None:
        path = ask_recording(self.root)
        if path is not None:
            self._add_files([path])

    def _add_files(self, names: Sequence[str]) -> None:
        """Convert files and add them as tracks"""
        track_count = len(self._uploader.memory.tracks)
        try:
            for filename in names:
                self._uploader.append_file(audio.read_one_file(filename))
        except (FileFormatError, audio.AudioError, OSError) as err:
            messagebox.showerror("Add file failed", str(err))
            self.logger.error("Add file failed: %s", err)
        if len(self._uploader.memory.tracks) != track_count:
            self._set_unsaved(True)
        # Show tracks added so far, even if a later file failed
        self.set_memory_contents(self._uploader.memory, select=(len(self._uploader.memory.tracks) - 1, None))

    def _on_edit(self) -> None:
        pos = self._selected_item()
        if pos is None:
            return
        track_idx, trigger_idx = pos
        if trigger_idx is not None:
            self._edit_trigger(track_idx, trigger_idx)
            return

        old_name = self._uploader.memory.tracks[track_idx].name
        new_name = simpledialog.askstring(
            "Rename track", f"New name for track {track_idx + 1}:", initialvalue=old_name, parent=self.root)
        if new_name is None:
            return
        try:
            self._uploader.rename_track(track_idx, new_name)
        except FileFormatError as err:
            messagebox.showerror("Rename failed", str(err))
            self.logger.error("Rename failed: %s", err)
            return
        if new_name != old_name:
            self._set_unsaved(True)
        self.set_memory_contents(self._uploader.memory, select=pos)

    def _track_desc(self, track_idx: int) -> str:
        track = self._uploader.memory.tracks[track_idx]
        return f"track {track_idx + 1} ({track.name or '(name missing)'})"

    def _edit_trigger(self, track_idx: int, trigger_idx: int) -> None:
        old = self._uploader.memory.tracks[track_idx].triggers[trigger_idx]
        new = ask_trigger(self.root, "Edit trigger", old,
                          subtitle=f"Trigger {trigger_idx + 1} of {self._track_desc(track_idx)}")
        if new is None or new == old:
            return
        self._uploader.replace_trigger(track_idx, trigger_idx, new)
        self._set_unsaved(True)
        self.set_memory_contents(self._uploader.memory, select=(track_idx, trigger_idx))

    def _on_add_trigger(self) -> None:
        """Add trigger to selected track (or to the track of selected trigger)"""
        pos = self._selected_item()
        if pos is None:
            return
        track_idx = pos[0]
        new = ask_trigger(self.root, "Add trigger", default_trigger(track_idx),
                          subtitle=f"New trigger for {self._track_desc(track_idx)}")
        if new is None:
            return
        self._uploader.add_trigger(track_idx, new)
        self._set_unsaved(True)
        new_idx = len(self._uploader.memory.tracks[track_idx].triggers) - 1
        self.set_memory_contents(self._uploader.memory, select=(track_idx, new_idx))

    def _on_remove(self) -> None:
        pos = self._selected_item()
        if pos is None:
            return
        track_idx, trigger_idx = pos
        track = self._uploader.memory.tracks[track_idx]
        track_desc = f"track {track_idx + 1} ({track.name or '(name missing)'})"

        if trigger_idx is None:
            if not messagebox.askyesno("Remove track", f"Remove {track_desc}?"):
                return
            self._uploader.remove_track(track_idx)
            remaining = len(self._uploader.memory.tracks)
            select = (min(track_idx, remaining - 1), None) if remaining else None
        else:
            trigger = track.triggers[trigger_idx]
            if not messagebox.askyesno(
                    "Remove trigger", f"Remove trigger {trigger_idx + 1} ({trigger}) from {track_desc}?"):
                return
            self._uploader.remove_trigger(track_idx, trigger_idx)
            select = (track_idx, None)
        self._set_unsaved(True)
        self.set_memory_contents(self._uploader.memory, select=select)

    def _on_read_info(self) -> None:
        if not self._confirm_discard_unsaved("read board contents"):
            return
        self.read_info()

    def read_info(self) -> None:
        """Connect to selected port (if not connected yet) and read memory contents from board."""
        try:
            conn = self._ensure_serial_connection()
            self._uploader.fetch_state(conn)
            self._set_unsaved(False)
            self.set_memory_contents(self._uploader.memory)
        except (BoardError, FileFormatError) as err:
            self._board_failed("Read info failed", err)

    def _on_resume(self) -> None:
        """Exit loader mode, so board starts normal operation (same as --resume in CLI)"""
        if self._conn is None:
            messagebox.showinfo("Resume board operation",
                                "Board is not connected, so it is already in normal operation.")
            return
        try:
            self._conn.quit()
        except BoardError as err:
            self._board_failed("Resume failed", err)
            return
        self.logger.info("Board resumed normal operation")
        # Next board operation will reconnect. Track list and unsaved changes are kept.
        self._close_connection(send_quit=False)

    def _on_erase_all(self) -> None:
        if not self._confirm_discard_unsaved("erase the board"):
            return
        if not messagebox.askyesno("Erase all", "Erase all tracks from the connected board?"):
            return
        try:
            conn = self._ensure_serial_connection()
            # Refuse to erase if the board was swapped since we read it
            self._uploader.validate_board(conn)
            self._uploader.full_erase(conn, verify=False)
            self._set_unsaved(False)
            self.set_memory_contents(self._uploader.memory)
        except (BoardError, FileFormatError) as err:
            self._board_failed("Erase failed", err)

    def _on_upload(self) -> None:
        """Write current buffer (tracks and triggers shown in the list) to the board."""
        try:
            conn = self._ensure_serial_connection()
            # Refuse to write if the board was swapped since we read it: partial updates would corrupt it
            self._uploader.validate_board(conn)
            self._uploader.apply_changes(conn, verify=False)
            self._set_unsaved(False)
            self.set_memory_contents(self._uploader.memory)
        except (BoardError, FileFormatError) as err:
            self._board_failed("Upload failed", err)

    def _on_load_sp2mem(self) -> None:
        if not self._confirm_discard_unsaved("load the file"):
            return
        filename = filedialog.askopenfilename(
            title="Load .sp2mem snapshot",
            filetypes=[
                ("soundplay snapshots", "*.sp2mem *.sp2raw"),
                ("All files", "*"),
            ],
        )
        if not filename:
            return
        self.load_sp2mem(filename)

    def load_sp2mem(self, filename: str) -> None:
        """Load memory contents from .sp2mem file (closing board connection, if any)."""
        had_data = bool(self._uploader.memory.tracks)
        try:
            self._open_raw_snapshot(filename)
            # None of the file's tracks are known to be on the board, so "Upload" should send them all.
            self._uploader.mark_all_tracks_changed()
            # Buffer replaced data which came from somewhere else (board or other file),
            # so the new contents are not on the board.
            self._set_unsaved(had_data)
            self.set_memory_contents(self._uploader.memory)
        except (BoardError, FileFormatError) as err:
            messagebox.showerror("Load failed", str(err))
            self.logger.error("Loading snapshot failed: %s", err)

    def _on_save_sp2mem(self) -> None:
        initial_name = "snapshot.sp2mem"
        if self._uploader_raw_file:
            initial_name = Path(self._uploader_raw_file).name

        filename = filedialog.asksaveasfilename(
            title="Save .sp2mem snapshot",
            defaultextension=".sp2mem",
            initialfile=initial_name,
            filetypes=[
                ("soundplay snapshots", "*.sp2mem"),
                ("Raw dumps", "*.sp2raw"),
                ("All files", "*"),
            ],
        )
        if not filename:
            return

        if not self._uploader.memory.tracks:
            messagebox.showinfo("Save snapshot", "No tracks loaded to save")
            return

        try:
            size = self._uploader.memory.used_bytes()
            self._uploader.write_mem(filename, self._conn, verify=False)
            self.logger.info("Saved snapshot to %s (expected up to %d bytes)", filename, size)
            self._uploader_raw_file = filename
            self._set_unsaved(False)
        except (BoardError, FileFormatError) as err:
            self._board_failed("Save failed", err)
        except OSError as err:
            messagebox.showerror("Save failed", str(err))
            self.logger.error("Saving snapshot failed: %s", err)


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch soundplay_2 GUI uploader.")
    parser.add_argument("--port", metavar="NAME",
                        help="On startup, select this serial port and read info from the board")
    parser.add_argument("--load-sp2mem", metavar="NAME.sp2mem",
                        help="On startup, load this .sp2mem file (after reading the board, if --port is given)")
    args = parser.parse_args()

    root = tk.Tk()
    gui = SoundplayGui(root)

    def startup_actions() -> None:
        # Same order as if user pressed the buttons: read board first, then load file.
        if args.port:
            gui.select_port(args.port)
            gui.read_info()
        if args.load_sp2mem:
            gui.load_sp2mem(args.load_sp2mem)

    # Run once main loop is started, so the window and log pane are visible, and error dialogs work.
    root.after_idle(startup_actions)
    interrupted = _install_sigint_handler(root)
    root.mainloop()
    if interrupted:
        # Ctrl-C in terminal: exit right away, like a console program would
        if gui.has_unsaved_changes():
            logging.warning("Interrupted, discarding unsaved changes")
        gui.shutdown()
        raise SystemExit(130)


def _install_sigint_handler(root: tk.Tk) -> list[bool]:
    """
    Make Ctrl-C in the terminal stop the program. Returns a list which gets True appended on interrupt.

    Tk event loop runs in C, and Python signal handlers only run when Python code does, so without
    a periodic timer Ctrl-C is only noticed on next GUI event (e.g. mouse movement).
    """
    interrupted: list[bool] = []

    def on_sigint(_signum: int, _frame: object) -> None:
        interrupted.append(True)
        # Second Ctrl-C kills the program immediately, in case it is stuck
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        root.quit()

    def tick() -> None:
        root.after(200, tick)

    signal.signal(signal.SIGINT, on_sigint)
    tick()
    return interrupted
