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
"""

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
        return f"[{self.num}] " + (self.name  or "(name missing)") + \
            f" ({self.compression.name}, {self.duration_s:.2f}s, {self.size / 1024.0:.1f}K)"

    def __post_init__(self) -> None:
        # If origin is set, validate
        if self.origin:
            assert len(self.origin.data) == self.size
            assert self.origin.compression == self.compression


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

    # Create a copy of this object, with a selected track appended at the end
    def with_track(self, audio: sp2_audio.AudioFile, flags: int = 0) -> "MemoryContents":
        start = HEADER_MAX_LEN
        for track in self.tracks:
            start = max(start, track.start + track.size_with_padding())
        for num in range(HEADER_TRACK_COUNT):
            if not any(track.num == num for track in self.tracks):
                break
        else:
            raise Exception('Too many tracks, cannot add one more')

        # If we support multiple compression levels, we should do it here
        new_track = MemoryTrackEntry(
            num=num, flags=flags, start=start, size=len(audio.data), name=audio.name, origin=audio)
        tracks = list(self.tracks) + [new_track]
        # Add new track, discard warnings
        return MemoryContents(tracks=tuple(sorted(tracks, key=lambda x: x.num)))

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
            # Names got too long?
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

    @staticmethod
    def from_header(data: bytes) -> "MemoryContents":
        """Parse existing header (or whole file). Only HEADER_MAX_LEN bytes are used"""

        if data[:HEADER_MAX_LEN].rstrip(b'\xff') == b'':
            return MemoryContents(warnings=('Device empty', ))
        magic, files_data = HEADER_STRUCT.unpack_from(data)
        if magic != HEADER_MAGIC:
            return MemoryContents(warnings=(
                f'Invalid data, magic does not match (0x{magic:08X})',
                'Raw data: ' + binascii.b2a_hex(data[:32], sep=':').decode()))

        tracks = []
        for fnum in range(HEADER_TRACK_COUNT):
            f_flag, f_name_offset, f_start, f_size = HEADER_FILE_STRUCT.unpack_from(
                files_data, fnum*HEADER_FILE_STRUCT.size)
            if f_flag == 0xFFFF and f_start == 0xFFFFFFFF: # Empty track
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
        # TODO: check for "holes" between tracks
        # TODO: check for overlapping tracks
        return MemoryContents(tracks=tuple(tracks), warnings=())
