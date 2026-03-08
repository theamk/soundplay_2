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
A library to support soundplay_2 parition table and memory layout

The memory layout table is parsed by code in firmware/src/main.c
"""

from collections.abc import Iterable
from typing import Optional
import binascii
import dataclasses
import struct

import sp2_audio

HEADER_MAX_LEN = 256
HEADER_MAGIC = 0xBC325053  # little-endian "SP2\xBC" [0x53, 0x50, 0x32, 0xBC]
HEADER_FILE_STRUCT = struct.Struct('<HHLL')
HEADER_TRACK_COUNT = 4
HEADER_STRUCT = struct.Struct('<I' + str(HEADER_FILE_STRUCT.size*HEADER_TRACK_COUNT) + 's')


class FileFormatError(Exception):
    """Exception raised when file format is invalid - it's malformed when reading,
    or we cannot write this if writing"""

@dataclasses.dataclass(frozen=True)
class MemoryTrackEntry:
    """A single track's entry in header"""
    # Track number, 0-based
    num: int

    # Header values
    flags: int  # Includes compression flags, if any
    start: int  # data start offset, bytes
    size: int   # data size, bytes

    # Name is stored separately
    name: str

    # Pointer to full contents, if available
    origin: Optional[sp2_audio.AudioFile]

    @property
    def compression(self) -> sp2_audio.Compression:
        # For now, it's always RAW8U
        return sp2_audio.Compression.RAW8U

    def size_with_padding(self) -> int:
        """Return padded size of the track, in bytes"""
        # Pad data to 256 byte block, and add another 256 bytes just in case
        return self.size + 256*2 - (self.size % 256)

    @property
    def duration_s(self) -> float:
        return sp2_audio.calculate_duration_s(self.size, self.compression)

    def __str__(self) -> str:
        # Once we have flags for compression, hide them from here.
        if self.flags:
            maybe_flags = f'flags 0x{self.flags:X}, '
        else:
            maybe_flags = ''
        return f"[{self.num}] " + (self.name  or "(name missing)") + \
            f" ({maybe_flags}{self.compression.name}, {self.duration_s:.2f}s, {self.size / 1024.0:.1f}K)"

    def __post_init__(self) -> None:
        # If origin is set, validate
        if self.origin:
            if len(self.origin.data) != self.size:
                raise FileFormatError(
                    f'Invalid size for track {self.num}: {self.size=}, {len(self.origin.data)=}')
            if self.origin.compression != self.compression:
                raise FileFormatError(
                    f'Invalid compresion for track {self.num}: {self.compression=}, {self.origin.compression=}')


@dataclasses.dataclass(frozen=True)
class MemoryContents:
    """A representation of soundplay_2's board's memory contents - partition table
    and all audio data.
    """
    # Track entries. Track can be None if we want to skip it
    tracks: tuple[MemoryTrackEntry, ...] = ()

    # Human-readable warnings/errors, populated by from_header method
    # (if those are non-empty, then roundtrip may not produce exactly the same value)
    warnings: tuple[str, ...] = ()

    # One-line, human-readable summary
    summary: str = "Newly created memory area"

    def with_track(self, audio: sp2_audio.AudioFile, flags: int = 0) -> tuple["MemoryContents", MemoryTrackEntry]:
        """
        Appends a new track to this object
        Returns a copy of this object with track appending, plus the TrackEntry itself
        """
        # Simple allocation algorithm: append to the end
        # If we ever support track deletion, we can replace with something more fancy
        start = HEADER_MAX_LEN
        for track in self.tracks:
            start = max(start, track.start + track.size_with_padding())

        # Assign next unused number
        for num in range(HEADER_TRACK_COUNT):
            if not any(track.num == num for track in self.tracks):
                break
        else:
            raise FileFormatError('Too many tracks, cannot add one more')

        # If we support multiple compression levels, we should do it here
        new_track = MemoryTrackEntry(
            num=num, flags=flags, start=start, size=len(audio.data), name=audio.name, origin=audio)
        tracks = list(self.tracks) + [new_track]
        # Add new track, discard warnings
        return MemoryContents.from_tracks(tracks), new_track

    def with_track_flags(self, num: int, new_flags: int) -> tuple["MemoryContents", bool]:
        """
        Modify track's flags. Return (new_contents, modified) value, where
        modified is a bool.
        Raises if given track does not exist.
        """
        new_tracks = []
        modified = False
        found = False
        for track in self.tracks:
            if track.num != num:
                new_tracks.append(track)
                continue
            found = True
            if track.flags == new_flags:
                new_tracks.append(track)
            else:
                modified = True
                new_tracks.append(dataclasses.replace(track, flags=new_flags))
        assert found, f'Cannot change flags for track {num} - not found'
        return MemoryContents.from_tracks(new_tracks), modified

    def render_header(self) -> bytes:
        """Generate byte representation of header """
        assert len(self.tracks) < HEADER_TRACK_COUNT, 'Too many tracks'

        file_headers = [b'\xff' * HEADER_FILE_STRUCT.size] * HEADER_TRACK_COUNT
        name_block = b''

        # Make sure we will never overflow header
        name_max_len = (HEADER_MAX_LEN - HEADER_STRUCT.size) // len(self.tracks) - 1

        for track in self.tracks:
            # File header
            name_location = len(name_block) + HEADER_STRUCT.size
            file_headers[track.num] = HEADER_FILE_STRUCT.pack(
                track.flags, name_location, track.start, track.size)

            # Truncate filename, and if we truncated utf-8 codepoint, fix this
            filename_short = track.name.encode('utf-8')[:name_max_len]
            try:
                filename_short.decode('utf-8')
            except UnicodeDecodeError as err:
                filename_short = filename_short[:err.start]
            name_block += (filename_short + b'\x00')

        # Pack fixed headers first
        header = HEADER_STRUCT.pack(HEADER_MAGIC,  b''.join(file_headers))
        # Next is zero-terminated filenames - ignored by firmware, for uploader too only
        header += name_block

        if len(header) > HEADER_MAX_LEN:
            # Names got too long? should not happen with name_max_len...
            raise Exception(f'Oops, header too long ({len(header)} > {HEADER_MAX_LEN}), this is not supposed to happen')
        # Pad with 0xff's, so we could only replace header if we wanted to
        return header.ljust(HEADER_MAX_LEN, b'\xff')

    def render(self) -> bytes:
        """Generate file representation for the whole thing - header + files. This can be written to device directly."""
        data = self.render_header()
        for track in sorted(self.tracks, key=lambda x: x.start):
            assert len(data) <= track.start, f'Intersecting track: have {len(data)}, want to add {track!a}'
            assert track.origin, f'Cannot render: track has no origin: {track!a}'
            data = data.ljust(track.start, b'\xff')
            data += track.origin.data.ljust(track.size_with_padding(), b'\xff')
        return data

    def render_track(self, num: int) -> tuple[bytes, int]:
        """Generate representation of a single track "num".
        Returns (data, offset) tuple to be written to device.
        If track not found, raises.
        """
        sel = [t for t in self.tracks if t.num == num]
        assert sel, f'Cannot render track {num!a} - track not found'
        track = sel[0]
        assert track.origin, f'Cannot render - origin not found for track {track}'
        return track.origin.data.ljust(track.size_with_padding(), b'\xff'), track.start

    @classmethod
    def from_header(cls, data: bytes) -> "MemoryContents":
        """Parse existing header (or whole file). Only HEADER_MAX_LEN bytes are used"""

        if data[:HEADER_MAX_LEN].rstrip(b'\xff') == b'':
            return MemoryContents(summary='Empty device')
        magic, files_data = HEADER_STRUCT.unpack_from(data)
        if magic != HEADER_MAGIC:
            return MemoryContents(
                summary='Malformed data',
                warnings=(f'Invalid data, magic does not match (0x{magic:08X})',
                          'Raw data: ' + binascii.b2a_hex(data[:32], sep=':').decode()))

        tracks = []
        warnings = []
        for fnum in range(HEADER_TRACK_COUNT):
            f_flag, f_name_offset, f_start, f_size = HEADER_FILE_STRUCT.unpack_from(
                files_data, fnum*HEADER_FILE_STRUCT.size)
            if f_flag == 0xFFFF and f_start == 0xFFFFFFFF: # Empty track
                continue
            if f_size > 100_000_000 or f_start > 100_000_000:
                warnings.append(f'Invalid value for track {fnum}: {f_flag=}, {f_name_offset=}, {f_start=}, {f_size=}')
                continue
            if f_name_offset == 0:
                f_name = ''
            else:
                # Null-terminate, remove any trailing \xff (in case of invalid eeprom), decode but ignore errors
                f_name = data[f_name_offset:]\
                    .split(b'\x00')[0].strip(b'\xff').decode('utf-8', errors='backslashreplace')
            tracks.append(
                MemoryTrackEntry(num=fnum, flags=f_flag, start=f_start, size=f_size, name=f_name, origin=None))

        # TODO: check for unknown data after header
        try:
            return cls.from_tracks(tracks, extra_warnings=warnings)
        except FileFormatError as err:
            warnings.append(f'Tracks failed validation: {err}')
            return MemoryContents(summary='Malformed data', warnings=tuple(warnings))


    @classmethod
    def from_tracks(cls, tracks: Iterable[MemoryTrackEntry], *, extra_warnings: Iterable[str]=()) -> "MemoryContents":
        tracks = sorted(list(tracks), key=lambda x: x.num)
        num_seen: list[int] = []
        warnings: list[str] = list(extra_warnings)

        pos = HEADER_MAX_LEN
        for track in sorted(tracks, key=lambda x: x.start):
            if track.num not in range(HEADER_TRACK_COUNT):
                raise FileFormatError(f'Invalid track number in {track!a}')
            if track.num in num_seen:
                raise FileFormatError(f'Duplicated track number {track.num} ({num_seen=})')
            if pos > track.start:
                raise FileFormatError(f'Intersecting track: {pos=}, found {track!a}')
            if pos != track.start:
                warnings.append(
                    f'Empty space between {num_seen} and {track.num}: {track.start-pos} bytes at offset {pos}')
            pos = track.start + track.size_with_padding()
            num_seen.append(track.num)

        summary = f'{len(num_seen)} tracks, {pos // 1024 + 1}KB used'

        return MemoryContents(tracks=tuple(tracks), warnings=tuple(warnings), summary=summary)
