# Copyright (C) 2025 theamk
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
# /// script
# requires-python = ">=3.11"
# dependencies = [
#    "pyserial>=3.5",
# ]
# ///
"""
A tool to talk to soundplay_2 board, and upload sounds to it.

Main user-accessible CLI.
"""

from typing import Optional
import argparse
import dataclasses
import json
import logging
import os
import re

from .connection import BoardConnection, BoardError
from . import audio
from .memory import HEADER_MAX_LEN, MemoryContents, FileFormatError, Trigger


class BoardChanged(BoardError):
    """Board contents do not match what was last read from it; most likely the board was replaced."""


class Uploader:
    """A high-level class for generic uploader operations"""
    def __init__(self, memory: Optional[MemoryContents] = None):
        self.logger = logging.getLogger('uploader')
        self.memory = memory if memory is not None else MemoryContents()
        # If true, need to update header
        self.need_update = False
        # If true, need to send new tracks (if non-empty, we guarantee self.need_update is set too)
        self.need_update_tracks: list[int] = []
        # Raw header as last read from the board (None if never read), to detect board replacement.
        # Boards have no unique serial numbers, so this is the best we can do.
        self.board_header: Optional[bytes] = None

    def fetch_state(self, conn: BoardConnection) -> None:
        """
        Fetch the state from the device and replace self.memory with it.
        Clears pending changes.
        """
        if self.need_update:
            self.logger.warning('Discarding pending changes due to fetch_state()')
        self.logger.info('Reading headers from device')
        # Always read full header window (512 bytes) for forward compatibility.
        header_read_size = HEADER_MAX_LEN
        data = conn.download_data_block(size=header_read_size, offset=0)

        self.board_header = data
        self.memory = MemoryContents.from_header(data)
        # Clear any pending updates
        self.need_update = False
        self.need_update_tracks.clear()

    def validate_board(self, conn: BoardConnection) -> None:
        """
        Check that the board was not replaced (or modified by someone else) since its header was last read,
        by reading the header again. Raises BoardChanged if it differs.

        If header was never read, there is nothing to compare against, and any board is accepted.
        Note that two boards with identical contents cannot be told apart.
        """
        if self.board_header is None:
            self.logger.info('Board contents were never read, skipping board check')
            return
        data = conn.download_data_block(size=len(self.board_header), offset=0)
        if data != self.board_header:
            current = MemoryContents.from_header(data)
            raise BoardChanged(
                'Board contents changed since they were last read, was the board replaced? '
                f'Now it has: {current.summary}. '
                'Use "Read info" to read the current board contents.')
        self.logger.info('Board check passed, header matches')

    def read_mem(self, filename: str) -> None:
        """Read memory snapshot from .sp2mem file."""
        try:
            with open(filename, 'rb') as f:
                data = f.read()
        except FileNotFoundError:
            data = b''
        except OSError as err:
            raise FileFormatError(f'Cannot read memory file {filename!r}: {err}') from err

        self.memory = MemoryContents.from_raw(data)
        self.need_update = False
        self.need_update_tracks.clear()

    def show_state(self, reason: str) -> None:
        """Log current state. Mostly for TUI use.

        `reason` explains why the state is shown (e.g. 'initial load'), and is included in the header line.
        """
        self.logger.info(f'Current content ({reason}):')
        if self.need_update:
            self.logger.info(f'| Pending changes found (to send: {self.need_update_tracks})')
        self.logger.info(f'| Summary: {self.memory.summary}')
        for track_num, track in enumerate(self.memory.tracks):
            track_num_user = track_num + 1
            change_flag = " [TO-SEND]" if track_num in self.need_update_tracks else ""
            self.logger.info(f'| Track [{track_num_user}] {track}{change_flag}')
            self.logger.debug(f'  {track!a}')
        for s in self.memory.warnings:
            self.logger.info(f'| Warning: {s}')

    def resume(self, conn: BoardConnection) -> None:
        """
        Exit loader and start playback, if any.

        If there are any unapplied changes, they are discarded.
        Class is invalid after that call, and must be re-created.
        """
        if self.need_update:
            # If we had pending changes, we won't have any change to apply it anymore
            self.logger.warning('Discarding pending changes (due to resume())')

        conn.quit()

    def download_all(self, conn: Optional[BoardConnection], dest_dir: str, verify: bool) -> None:
        """
        Save each track (and header info) as separate files in dest_dir.

        Track data comes from track origin if present (e.g. loaded from .sp2mem file),
        otherwise it is downloaded from the board.

        Also writes "options.txt" with command-line arguments to re-create the same tracks
        and triggers, to be used as: cd dest_dir && sp2_uploader.py $(cat options.txt)
        """
        self.logger.info(f'Saving contents to {dest_dir!a}')

        if not self.memory.tracks:
            self.logger.info('Nothing to do')
            return

        if conn is None:
            # Check upfront, so we don't leave partial output behind
            self.memory.check_origins('Cannot save tracks without board connection to download from')
        # No need to write header info if there is no tracks.

        os.makedirs(dest_dir, exist_ok=True)
        header_info_name = os.path.join(dest_dir, 'header_info.json')
        with open(header_info_name, 'w', encoding='utf-8') as f:
            json.dump(self.memory.debug_info(), f, indent=2)
            f.write('\n')

        # Each line is split into words by shell, so neither file names nor triggers may have spaces
        # or glob characters. File names are sanitized below, and str(Trigger) only uses [A-Z0-9_=,].
        options_lines: list[str] = []
        trigger_lines: list[str] = []
        for track_num, track in enumerate(self.memory.tracks):
            basename = f'{track_num + 1}-' + re.sub('[^a-zA-Z0-9_.-]+', '_', track.name)
            basename += '.' + track.compression.name.lower()
            outname = os.path.join(dest_dir, basename)
            options_lines.append(basename)
            if track.triggers:
                trigger_lines.extend(f'-t {track_num + 1}={trigger}' for trigger in track.triggers)
            else:
                trigger_lines.append(f'-t {track_num + 1}=')

            if track.origin is not None:
                data = track.origin.data
            else:
                assert conn is not None
                data = conn.download(size=track.size, offset=track.start, verify=verify)

            self.logger.info(f'Writing {len(data)} bytes to {outname!a}')
            with open(outname, 'wb') as f:
                f.write(data)

        options_name = os.path.join(dest_dir, 'options.txt')
        self.logger.info(f'Writing uploader options to {options_name!a}')
        with open(options_name, 'w', encoding='utf-8') as f:
            f.write('\n'.join(options_lines + trigger_lines) + '\n')

    def full_erase(self, conn: BoardConnection, *, verify: bool = False) -> None:
        """Execute full erase on the chip.
        This takes some time, but leaves no trace of previous data.

        This is executed immediately, and any unapplied changes are discarded.
        """
        self.logger.info('Erasing entire chip content')
        conn.erase(verify=verify)
        self.fetch_state(conn)

    def snapshot_raw(
        self,
        conn: BoardConnection,
        *,
        size: Optional[int] = None,
        verify: bool = False,
    ) -> bytes:
        """Return a raw memory snapshot of current source."""
        if size is None:
            size = self.memory.used_bytes()
        return conn.download(size=size, offset=0, verify=verify)

    def write_mem(self, filename: str, conn: Optional[BoardConnection] = None, *, verify: bool = False) -> None:
        """Write .sp2mem file from current memory contents (including any pending changes).
        Data of tracks without origin (e.g. read from board header only) is downloaded from the board;
        in this case, board is validated first.
        """
        memory = self.memory
        if conn is None:
            memory.check_origins('Cannot write memory without board connection to download from')
        elif missing := memory.tracks_missing_origin():
            self.validate_board(conn)
            self.logger.info(f'Downloading data for {len(missing)} track(s) from board')
            tracks = list(memory.tracks)
            for idx in missing:
                track = tracks[idx]
                track_data = conn.download(size=track.size, offset=track.start, verify=verify)
                origin = audio.AudioFile(name=track.name, data=track_data, compression=track.compression)
                tracks[idx] = dataclasses.replace(track, origin=origin)
            memory = MemoryContents.from_tracks(tracks)
        data = memory.render()

        try:
            with open(filename, 'wb') as f:
                f.write(data)
        except OSError as err:
            raise FileFormatError(f'Cannot write memory file {filename!r}: {err}') from err
        self.logger.info('Wrote %d bytes to %r', len(data), filename)

    def clear_tracks(self) -> None:
        """
        Clears pending tracks.

        Does not write anything until apply_changes() is called.
        """
        self.logger.info(f'Clearing {len(self.memory.tracks)} existing tracks')
        self.memory = MemoryContents()
        # Need to update header, but no need to send any of the tracks anymore
        self.need_update = True
        self.need_update_tracks.clear()

    def append_file(self, af: audio.AudioFile) -> None:
        """
        Add a track to a current track list.

        Does not write anything until apply_changes() is called.
        """
        self.memory, track_num = self.memory.with_track(af)
        self.logger.info(f'Appended new track [{track_num + 1}]: {self.memory.tracks[track_num]}')
        # Mark thread as "need to upload"
        self.need_update = True
        self.need_update_tracks.append(track_num)

    def set_triggers(self, track_num: int, triggers: tuple[Trigger, ...]) -> None:
        self.memory, modified = self.memory.with_track_triggers(track_num, triggers)
        if modified:
            self.logger.info(
                f'Triggers for track {track_num + 1} updated to: {" ".join(str(t) for t in triggers)}')
            self.need_update = True
        else:
            self.logger.info(f'Triggers for track {track_num + 1} were already set')

    def mark_all_tracks_changed(self) -> None:
        """
        Mark header and all tracks as needing upload, e.g. because contents came from a file
        rather than from the board.
        """
        self.need_update = True
        self.need_update_tracks[:] = list(range(len(self.memory.tracks)))

    def rename_track(self, track_num: int, name: str) -> None:
        """
        Rename the track. Raises HeaderTooLarge if the new name does not fit.

        Does not write anything until apply_changes() is called.
        """
        old_name = self.memory.tracks[track_num].name
        self.memory, modified = self.memory.with_track_name(track_num, name)
        if modified:
            self.logger.info(f'Renamed track [{track_num + 1}] from {old_name!r} to {name!r}')
            self.need_update = True

    def remove_track(self, track_num: int) -> None:
        """
        Remove the track; later tracks are renumbered. Data of other tracks stays in place.

        Does not write anything until apply_changes() is called.
        """
        track = self.memory.tracks[track_num]
        self.memory = self.memory.without_track(track_num)
        self.logger.info(f'Removed track [{track_num + 1}]: {track}')
        self.need_update = True
        # Track indices after the removed one shift down by one
        self.need_update_tracks[:] = [
            idx - 1 if idx > track_num else idx for idx in self.need_update_tracks if idx != track_num]

    def remove_trigger(self, track_num: int, trigger_num: int) -> None:
        """
        Remove a single trigger from the track.

        Does not write anything until apply_changes() is called.
        """
        triggers = list(self.memory.tracks[track_num].triggers)
        removed = triggers.pop(trigger_num)
        self.logger.info(f'Removing trigger {trigger_num + 1} ({removed}) from track [{track_num + 1}]')
        self.set_triggers(track_num, tuple(triggers))

    def add_trigger(self, track_num: int, trigger: Trigger) -> None:
        """
        Append a trigger to the track.

        Does not write anything until apply_changes() is called.
        """
        triggers = self.memory.tracks[track_num].triggers + (trigger,)
        self.logger.info(f'Adding trigger {len(triggers)} ({trigger}) to track [{track_num + 1}]')
        self.set_triggers(track_num, triggers)

    def replace_trigger(self, track_num: int, trigger_num: int, trigger: Trigger) -> None:
        """
        Replace a single trigger of the track.

        Does not write anything until apply_changes() is called.
        """
        triggers = list(self.memory.tracks[track_num].triggers)
        old = triggers[trigger_num]
        triggers[trigger_num] = trigger
        if old != trigger:
            self.logger.info(f'Changing trigger {trigger_num + 1} of track [{track_num + 1}]: {old} -> {trigger}')
        self.set_triggers(track_num, tuple(triggers))

    def _send_block(
        self,
        conn: BoardConnection,
        data: bytes,
        offset: int,
        *,
        verify: bool = False,
    ) -> None:
        end = offset + len(data)
        assert conn.props
        eeprom_size = conn.props.eeprom_size_kb * 1024
        if end > eeprom_size:
            raise BoardError(
                'Cannot upload: out of space. '
                f'Device has {eeprom_size/1024.0:.1f}KB, need {end/1024.0:.1f}KB')
        conn.upload(data=data, offset=offset, verify=verify)

    def apply_changes(self, conn: BoardConnection, verify: bool) -> None:
        if not self.need_update:
            self.logger.info('No changes to apply')
            return

        # Check before writing anything, so board is not left half-updated
        self.memory.check_origins('Cannot upload', self.need_update_tracks)

        for num in self.need_update_tracks:
            self.logger.info(f'Writing track {num + 1}')
            data, offset = self.memory.render_track(num)
            self._send_block(conn, data, offset=offset, verify=verify)

        self.logger.info('Writing header')
        self._send_block(conn, self.memory.render_header(), offset=0, verify=verify)

        self.need_update = False
        self.fetch_state(conn)


def _unwrapped_main() -> None:
    parser = argparse.ArgumentParser(
        usage="Upload or change content on the attached soundplay_2 device.\n\n"
        "If filename is specified, will replace/append to the chip ")

    parser.add_argument('name', nargs='*',
                        help='Filename(s) to write. Will replace existing content unless --append is specified.')

    srcgroup = parser.add_argument_group('Connection').add_mutually_exclusive_group()
    srcgroup.add_argument('--auto-serial-port', action='store_true',
                          help='Auto-detect serial port (default)')
    srcgroup.add_argument('-P', '--serial-port',
                          help='Serial port name, default autodetect')
    srcgroup.add_argument('--none', action='store_true',
                          help='Do not connect to board; ignore board-related operations')

    actgroup = parser.add_argument_group('Action').add_mutually_exclusive_group()
    actgroup.add_argument('--info', action='store_true',
                          help='Read remote info, show on screen (default if no args are given)')
    actgroup.add_argument('--replace', action='store_true',
                          help='Replace flash contents with given files (default if filename is given)')
    actgroup.add_argument('--append', action='store_true',
                          help='Append given files as tracks to flash')

    extrasgroup = parser.add_argument_group('Additional actions')
    extrasgroup.add_argument(
        '-R', '--read-mem', metavar='NAME.sp2mem',
        help='Load memory contents from snapshot file instead of reading them from the board. '
             'Other operations are applied to these contents; when connected to a board, the result '
             'is uploaded (use --none to only inspect the file).')
    extrasgroup.add_argument(
        '--download-all', metavar='DIR',
        help='Before updating, download every track into specified DIR (will be created as needed). '
        'Also writes DIR/options.txt, so the same tracks and triggers can be uploaded again with: '
        'cd DIR && sp2_uploader.py $(cat options.txt)')
    extrasgroup.add_argument(
        '--dump-json', action='store_true',
        help='Print final memory/header state as JSON to stdout')
    extrasgroup.add_argument(
        '--full-erase', action='store_true',
        help='Fully erase entire chip before updating (if not specified, will do quick-erase as needed)')
    extrasgroup.add_argument(
        '-c', '--verify', action='store_true',
        help='After upload/download/erase, verify flash crc32')
    extrasgroup.add_argument(
           '-t', '--trigger', action='append', metavar='TRACK=EVENT[,FLAGS...] [EVENT[,FLAGS...]]...',
           help='Set trigger list for a track. Pass one quoted string per track, for example: '
               '"1=FALL_A,REPEAT=X2,0x10 EVENT_1". '
               'EVENT may be a name (for example FALL_A, RAISE_B, EVENT_1) or integer; flags are optional '
               'and may be names (for example REPEAT=X2, AUX_OUT=BLINK, INTERRUPTABLE) and/or integers. '
               'Multiple --trigger options may be provided; options for the same track are combined. '
               'Use "TRACK=" (with nothing after "=") for a track without triggers.')
    extrasgroup.add_argument(
        '--write-mem', metavar='NAME.sp2mem',
        help='Instead of uploading to device, write new memory contents to file')
    extrasgroup.add_argument(
        '-r', '--resume', '--play', action='store_true',
        help='Quit loader after operation done, start playing sounds')

    # TODO: --download track:filename  -> download specific track to file.
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Show more output')
    parser.add_argument('--dry-run', action='store_true',
                        help="Don't actually write/upload anything, just pretend")

    args = parser.parse_args()
    if args.info and args.name:
        parser.error('Filenames make no sense with --info')
    if args.full_erase and args.append:
        parser.error('Cannot --append after --full-erase')

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        #format="%(asctime)s.%(msecs).3d [%(levelname).1s] %(name)s: %(message)s", datefmt="%T"
        format="[%(relativeCreated)5d %(levelname).1s] %(name)s: %(message)s"
    )

    # Parse all inputs before connecting
    inputs_af = [audio.read_one_file(name) for name in args.name]

    # Track number -> trigger list. Multiple --trigger options for the same track are combined.
    triggers_by_track: dict[int, list[Trigger]] = {}
    for arg_string in (args.trigger or []):
        arg_group = arg_string.split()
        if not arg_group:
            parser.error('Could not parse empty --trigger value')
        try:
            key, first_trigger = arg_group[0].split('=', 1)
            track_num_user = int(key, 0)
            if track_num_user < 1:
                raise ValueError('Track numbers are 1-based and must be >= 1')
            track_num = track_num_user - 1
            trigger_strings = ([first_trigger] if first_trigger else []) + arg_group[1:]
            triggers_by_track.setdefault(track_num, []).extend(Trigger.from_string(v) for v in trigger_strings)
        except (ValueError, FileFormatError):
            parser.error(
                f'Could not parse --trigger value {arg_group!a}, expected '
                'TRACK=EVENT[,FLAGS...] [EVENT[,FLAGS...]]...')
    trigger_steps = [(num, tuple(triggers)) for num, triggers in triggers_by_track.items()]

    conn: Optional[BoardConnection] = None
    if not args.none:
        conn = BoardConnection(port=args.serial_port)
        conn.enter_loader()

    uploader = Uploader()
    if args.read_mem:
        uploader.read_mem(args.read_mem)
        if conn is not None:
            # Board contents are unknown, so all tracks from the file need to be uploaded
            uploader.mark_all_tracks_changed()
    elif conn is not None:
        uploader.fetch_state(conn)
    else:
        logging.info('No board connection and no --read-mem provided, starting from empty memory state')
    uploader.show_state('initial load')

    # Validate --trigger track numbers before doing anything with side effects
    clear_tracks = bool(args.full_erase or args.replace or (inputs_af and not args.append))
    final_track_count = (0 if clear_tracks else len(uploader.memory.tracks)) + len(inputs_af)
    for num, _ in trigger_steps:
        if num >= final_track_count:
            raise SystemExit(
                f'Cannot set triggers for track {num + 1}: there will be only {final_track_count} track(s)')

    if args.download_all:
        uploader.download_all(conn, dest_dir=args.download_all, verify=args.verify)

    if args.full_erase:
        if args.dry_run:
            uploader.clear_tracks()
        elif conn is not None:
            uploader.full_erase(conn, verify=args.verify)
        else:
            logging.info('Ignoring --full-erase without board connection')
    elif clear_tracks:
        uploader.clear_tracks()

    for af in inputs_af:
        uploader.append_file(af)
    for num, triggers in trigger_steps:
        uploader.set_triggers(num, triggers)
    if uploader.need_update:
        uploader.show_state('before writing')

    if args.dry_run:
        if args.write_mem:
            uploader.logger.info(f'Not writing {args.write_mem!a} - dry-run mode')
        elif uploader.need_update:
            uploader.logger.info('Not applying changes - dry-run mode')
    elif args.write_mem:
        uploader.write_mem(args.write_mem, conn, verify=args.verify)
    elif conn is not None:
        uploader.apply_changes(conn, verify=args.verify)
    elif uploader.need_update:
        logging.info('Ignoring pending changes: no board connection and no --write-mem')

    if args.resume:
        if conn is not None:
            uploader.resume(conn)
        else:
            logging.info('Ignoring --resume without board connection')

    if args.dump_json:
        print(json.dumps(uploader.memory.debug_info(), indent=2))

    logging.info('Done')


def main() -> None:
    try:
        _unwrapped_main()
    except (BoardError, FileFormatError) as e:
        logging.error('Program failed, exiting')   # provide timestamp
        raise SystemExit(f'Fatal {type(e).__name__}: {e}') from None
    except Exception as e:
        logging.error(f'Fatal unexpected error ({type(e)})')  # provide timestamp
        raise
