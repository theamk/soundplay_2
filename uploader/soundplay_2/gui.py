# Copyright (C) 2026 theamk
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Tkinter/ttk GUI scaffold for soundplay_2 uploader."""

from __future__ import annotations

import argparse
from contextlib import suppress
import logging
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import audio
from .connection import BoardConnection, BoardError
from .memory import FileFormatError, MemoryContents
from .uploader import Uploader

try:
    from serial.tools import list_ports
except ImportError:  # pragma: no cover - optional at runtime
    LIST_PORTS = None
else:
    LIST_PORTS = list_ports


class _TextLogHandler(logging.Handler):  # pylint: disable=too-few-public-methods
    """Forward logging records to a Tk text widget."""

    def __init__(self, text_widget: tk.Text) -> None:
        super().__init__()
        self._text = text_widget

    def emit(self, record: logging.LogRecord) -> None:
        message = self.format(record)

        def append() -> None:
            self._text.insert(tk.END, message + "\n")
            self._text.see(tk.END)

        self._text.after(0, append)


class SoundplayGui:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """Main GUI window for uploader operations."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("soundplay_2 uploader")
        self.root.geometry("980x650")

        self.logger = logging.getLogger("soundplay_2.gui")
        self.serial_port = tk.StringVar(value="")
        self._uploader = Uploader()
        self._conn: BoardConnection | None = None
        self._conn_port: str | None = None
        self._uploader_raw_file: str | None = None

        self._build_layout()
        self._apply_min_window_size()
        self._setup_logging_to_text()
        self._refresh_serial_ports()
        self._populate_demo_tree()

    def _apply_min_window_size(self) -> None:
        """Prevent shrinking the window below usable control layout size."""
        self.root.update_idletasks()
        min_width = self.root.winfo_reqwidth()
        min_height = self.root.winfo_reqheight()
        self.root.minsize(min_width, min_height)

    def _build_layout(self) -> None:
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Top section.
        top = ttk.Frame(outer)
        top.pack(fill=tk.X, pady=(0, 10))

        top_left = ttk.LabelFrame(top, text="Connection")
        top_left.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

        ttk.Label(top_left, text="Serial port:").grid(row=0, column=0, padx=8, pady=8, sticky=tk.W)
        self.port_combo = ttk.Combobox(top_left, textvariable=self.serial_port, width=36, state="readonly")
        self.port_combo.grid(row=0, column=1, padx=8, pady=8, sticky=tk.W)

        ttk.Button(top_left, text="Refresh", command=self._refresh_serial_ports).grid(
            row=0, column=2, padx=6, pady=8, sticky=tk.W
        )
        ttk.Button(top_left, text="Read info", command=self._on_read_info).grid(
            row=0, column=3, padx=6, pady=8, sticky=tk.W
        )
        ttk.Button(top_left, text="Erase all", command=self._on_erase_all).grid(
            row=0, column=4, padx=6, pady=8, sticky=tk.W
        )
        ttk.Button(top_left, text="Upload", command=self._on_upload).grid(
            row=0, column=5, padx=6, pady=8, sticky=tk.W
        )

        top_right = ttk.LabelFrame(top, text="Memory file")
        top_right.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Button(top_right, text="load sp2mem", command=self._on_load_sp2mem).pack(
            side=tk.LEFT, padx=8, pady=8
        )
        ttk.Button(top_right, text="save sp2mem", command=self._on_save_sp2mem).pack(
            side=tk.LEFT, padx=(0, 8), pady=8
        )

        # Middle section.
        middle = ttk.LabelFrame(outer, text="Tracks and triggers")
        middle.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        self.tree = ttk.Treeview(middle, columns=("details",), show="tree headings")
        self.tree.heading("#0", text="Item")
        self.tree.heading("details", text="Details")
        self.tree.column("#0", width=300, anchor=tk.W)
        self.tree.column("details", width=560, anchor=tk.W)

        tree_scroll = ttk.Scrollbar(middle, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Bottom section.
        bottom = ttk.LabelFrame(outer, text="Logs")
        bottom.pack(fill=tk.BOTH, expand=False)

        self.log_text = tk.Text(bottom, height=10, wrap=tk.WORD)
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
        ports: list[str]
        if LIST_PORTS is None:
            ports = []
            self.logger.warning("pyserial port listing is not available")
        else:
            ports = [p.device for p in LIST_PORTS.comports()]

        self.port_combo["values"] = ports
        if ports:
            self.serial_port.set(ports[0])
            self.logger.info("Detected %d serial port(s)", len(ports))
        else:
            self.serial_port.set("")
            self.logger.info("No serial ports detected")

    def _close_connection(self) -> None:
        if self._conn is None:
            return
        with suppress(Exception):
            self._conn.quit()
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
        self._conn = BoardConnection(port=selected_port)
        self._conn.enter_loader()
        self._conn_port = selected_port
        self._uploader_raw_file = None
        return self._conn

    def _open_raw_snapshot(self, filename: str) -> None:
        self._close_connection()
        self.logger.info("Loading snapshot from %s", filename)
        self._uploader.read_mem(filename)
        self._uploader_raw_file = filename

    def set_memory_contents(self, memory: MemoryContents) -> None:
        """Populate tree from memory model."""
        self.tree.delete(*self.tree.get_children())

        for idx, track in enumerate(memory.tracks, start=1):
            track_node = self.tree.insert(
                "",
                tk.END,
                text=f"Track {idx}: {track.name or '(name missing)'}",
                values=(
                    f"start={track.start}, size={track.size}, "
                    f"compression={track.compression.name}, duration={track.duration_s:.2f}s",
                ),
            )

            if track.triggers:
                for trig_idx, trig in enumerate(track.triggers, start=1):
                    self.tree.insert(
                        track_node,
                        tk.END,
                        text=f"Trigger {trig_idx}",
                        values=(str(trig),),
                    )
            else:
                self.tree.insert(track_node, tk.END, text="(no triggers)", values=("",))

    def _populate_demo_tree(self) -> None:
        """Initial placeholder content until real memory contents are loaded."""
        self.tree.delete(*self.tree.get_children())
        node = self.tree.insert("", tk.END, text="No tracks loaded", values=("Use Read info or load sp2mem",))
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

    def _on_read_info(self) -> None:
        self.read_info()

    def read_info(self) -> None:
        """Connect to selected port (if not connected yet) and read memory contents from board."""
        try:
            conn = self._ensure_serial_connection()
            self._uploader.fetch_state(conn)
            self.set_memory_contents(self._uploader.memory)
        except (BoardError, FileFormatError) as err:
            messagebox.showerror("Read info failed", str(err))
            self.logger.error("Read info failed: %s", err)

    def _on_erase_all(self) -> None:
        if not messagebox.askyesno("Erase all", "Erase all tracks from the connected board?"):
            return
        try:
            conn = self._ensure_serial_connection()
            self._uploader.full_erase(conn, verify=False)
            self.set_memory_contents(self._uploader.memory)
        except (BoardError, FileFormatError) as err:
            messagebox.showerror("Erase failed", str(err))
            self.logger.error("Erase failed: %s", err)

    def _on_upload(self) -> None:
        names = filedialog.askopenfilenames(
            title="Select audio files to upload",
            filetypes=[
                ("Audio and RAW", "*.wav *.mp3 *.ogg *.flac *.raw8u"),
                ("All files", "*"),
            ],
        )
        if not names:
            return

        try:
            conn = self._ensure_serial_connection()
            self._uploader.clear_tracks()
            for filename in names:
                self._uploader.append_file(audio.read_one_file(filename))
            self._uploader.apply_changes(conn, verify=False)
            self.set_memory_contents(self._uploader.memory)
        except (BoardError, FileFormatError, audio.AudioError) as err:
            messagebox.showerror("Upload failed", str(err))
            self.logger.error("Upload failed: %s", err)

    def _on_load_sp2mem(self) -> None:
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
        try:
            self._open_raw_snapshot(filename)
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
        except (BoardError, FileFormatError, OSError) as err:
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
    root.mainloop()
