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
"""Support soundplay_2 memory layout and partition table handling.

This module implements the record-based layout documented in MEMORY_LAYOUT.md.
"""

from collections.abc import Iterable
from typing import Optional
import binascii
import dataclasses
import struct

import sp2_audio

HEADER_MAGIC = 0xBD325053  # little-endian "SP2\xBC" [0x53, 0x50, 0x32, 0xBD]
EEPROM_PAGE_SIZE = 256
HEADER_MAX_LEN = EEPROM_PAGE_SIZE * 2
HEADER_MIN_LEN = EEPROM_PAGE_SIZE
TRACK_RECORD_STRUCT = struct.Struct('<B3sH')


class FileFormatError(Exception):
    """Exception raised when file format is invalid - it's malformed when reading,
    or we cannot write this if writing"""


def _align_up(value: int, align: int) -> int:
    return (value + align - 1) // align * align


def _validate_header_len(header_len: int) -> None:
    if header_len not in (HEADER_MIN_LEN, HEADER_MAX_LEN):
        raise FileFormatError(f'Invalid header length {header_len}; expected 256 or 512 bytes')


def _encode_vlb128(value: int) -> bytes:
    if value < 0:
        raise FileFormatError(f'OPT1 value cannot be negative: {value}')
    out = bytearray()
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _decode_vlb128(data: bytes, pos: int, end: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while pos < end:
        b = data[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return value, pos
        shift += 7
        if shift > 63:
            raise FileFormatError('OPT1 VLB-128 payload is too large')
    raise FileFormatError('Truncated OPT1 VLB-128 payload')


@dataclasses.dataclass
class TriggerOpt1:
    # Full option byte for OPT1 record (0x40..0x4F)
    option: int
    # Decoded VLB-128 payload value
    value: int

    def __post_init__(self) -> None:
        if not (0x40 <= self.option <= 0x4F):
            raise FileFormatError(f'Invalid OPT1 option: 0x{self.option:02X}')
        if self.value < 0:
            raise FileFormatError(f'Invalid OPT1 payload value: {self.value}')


@dataclasses.dataclass
class TrackTrigger:
    # Full trigger record byte (0xC0..0xFF)
    trigger: int
    # List of short options (OPT0), each value in range 0x00..0x3F.
    opt0: list[int] = dataclasses.field(default_factory=list)
    # List of OPT1 records and payload values.
    opt1: list[TriggerOpt1] = dataclasses.field(default_factory=list)

    def __post_init__(self) -> None:
        if not (0xC0 <= self.trigger <= 0xFF):
            raise FileFormatError(f'Invalid TRIGGER record byte: 0x{self.trigger:02X}')
        for v in self.opt0:
            if not (0x00 <= v <= 0x3F):
                raise FileFormatError(f'Invalid OPT0 value: 0x{v:02X}')


@dataclasses.dataclass
class MemoryTrackEntry:
    """A single track's entry in header"""
    # Header values
    flags: int  # Includes compression flags, if any
    start: int  # data start offset, bytes
    size: int   # data size, bytes

    # Name is stored separately
    name: str

    # Trigger records associated with this track.
    triggers: list[TrackTrigger] = dataclasses.field(default_factory=list)

    # Pointer to full contents, if available
    origin: Optional[sp2_audio.AudioFile] = None

    @property
    def compression(self) -> sp2_audio.Compression:
        # Only RAW8U is currently supported by uploader conversion pipeline.
        return sp2_audio.Compression(self.flags & 3)

    def size_with_padding(self) -> int:
        """Return padded size of the track, in bytes"""
        # Track data is padded to 256-byte page boundary.
        return _align_up(self.size, EEPROM_PAGE_SIZE)

    @property
    def duration_s(self) -> float:
        return sp2_audio.calculate_duration_s(self.size, self.compression)

    def __str__(self) -> str:
        # Lower 2 bits are encoding, 0b1000_0000 bit is TRACK record marker.
        extra_flags = self.flags & ~0x83
        if extra_flags:
            maybe_flags = f'flags 0x{extra_flags:X}, '
        else:
            maybe_flags = ''
        return (
            (self.name  or "(name missing)") + 
            f" ({maybe_flags}{self.compression.name}, {self.duration_s:.2f}s, " +
            f"{self.size / 1024.0:.1f}K, {len(self.triggers)} triggers)")

    def __post_init__(self) -> None:
        # If origin is set, validate
        if self.origin:
            if len(self.origin.data) != self.size:
                raise FileFormatError(
                    f'Invalid size for track: {self.size=}, {len(self.origin.data)=}')
            if self.origin.compression != self.compression:
                raise FileFormatError(
                    f'Invalid compresion for track: {self.compression=}, {self.origin.compression=}')


@dataclasses.dataclass
class MemoryContents:
    """A representation of soundplay_2's board's memory contents - partition table
    and all audio data.
    """
    # Track entries. Track can be None if we want to skip it
    tracks: list[MemoryTrackEntry] = dataclasses.field(default_factory=list)

    # Human-readable warnings/errors, populated by from_header method
    # (if those are non-empty, then roundtrip may not produce exactly the same value)
    warnings: list[str] = dataclasses.field(default_factory=list)

    # One-line, human-readable summary
    summary: str = "Newly created memory area"

    # Fixed header size for this instance.
    header_len: int = HEADER_MIN_LEN

    def __post_init__(self) -> None:
        _validate_header_len(self.header_len)

    def append_track(self, audio: sp2_audio.AudioFile) -> MemoryTrackEntry:
        """
        Appends a new track to this object, based on given audio file.
        Modifies object in-place, and also returns newly created TrackEntry
        """
        # Simple allocation algorithm: append to the end.
        start = self.header_len
        for track in self.tracks:
            start = max(start, track.start + track.size_with_padding())
        start = _align_up(start, EEPROM_PAGE_SIZE)
        # TRACK record byte must be 0b1000_00xx, where xx is encoding.
        flags = 0x80 | audio.compression.value

        new_track = MemoryTrackEntry(
            flags=flags, start=start, size=len(audio.data), name=audio.name, triggers=[], origin=audio)
        self.tracks.append(new_track)
        try:
            self.render_header()
        except:
            # If any exception happens, undo the add to keep object in alive state
            self.tracks.pop()
            raise
        return new_track

    def render_header(self) -> bytes:
        """Generate byte representation of header """
        tracks = list(self.tracks)
        for track_index, track in enumerate(tracks):
            if (track.flags & 0xFC) != 0x80:
                raise FileFormatError(
                    f'Track {track_index} has invalid TRACK flags byte 0x{track.flags:02X}')
            if track.start % EEPROM_PAGE_SIZE != 0:
                raise FileFormatError(f'Track {track_index} start is not page-aligned: {track.start}')
            start_page = track.start // EEPROM_PAGE_SIZE
            if start_page == 0:
                raise FileFormatError(f'Track {track_index} start page cannot be zero')
            if track.size > 0xFFFFFF:
                raise FileFormatError(f'Track {track_index} too large ({track.size}), max is 16MB-1')

        if any(track.start < self.header_len for track in tracks):
            raise FileFormatError(
                f'Track starts inside configured header area ({self.header_len} bytes)')

        parts = [struct.pack('<I', HEADER_MAGIC)]
        for track in tracks:
            start_page = track.start // EEPROM_PAGE_SIZE
            size_bytes = track.size.to_bytes(3, 'little')
            parts.append(TRACK_RECORD_STRUCT.pack(track.flags, size_bytes, start_page))

            for trigger in track.triggers:
                parts.append(bytes([trigger.trigger]))
                for opt0 in trigger.opt0:
                    parts.append(bytes([opt0]))
                for opt1 in trigger.opt1:
                    parts.append(bytes([opt1.option]))
                    parts.append(_encode_vlb128(opt1.value))

        # End of record list.
        parts.append(b'\xFF')

        # Then title list, same order/count as TRACK records.
        for track in tracks:
            parts.append(track.name.encode('utf-8') + b'\x00')

        header = b''.join(parts)
        if len(header) >= self.header_len:
            raise FileFormatError(
                f'Header too small for current records/names: size {self.header_len}, generated {len(header)}')

        return header.ljust(self.header_len, b'\xFF')

    def render(self) -> bytes:
        """Generate file representation for the whole thing - header + files. This can be written to device directly."""
        data = self.render_header()
        for track in sorted(self.tracks, key=lambda x: x.start):
            assert len(data) <= track.start, f'Intersecting track: have {len(data)}, want to add {track!a}'
            assert track.origin, f'Cannot render: track has no origin: {track!a}'
            data = data.ljust(track.start, b'\xff')
            data += track.origin.data.ljust(track.size_with_padding(), b'\xff')
        return data

    def render_track(self, track_index: int) -> tuple[bytes, int]:
        """Generate representation of a single track by index.
        Returns (data, offset) tuple to be written to device.
        If track not found, raises.
        """
        assert track_index >= 0, f'Cannot render track {track_index!a} - negative index'
        assert track_index < len(self.tracks), f'Cannot render track {track_index!a} - track not found'
        track = self.tracks[track_index]
        assert track.origin, f'Cannot render - origin not found for track {track}'
        return track.origin.data.ljust(track.size_with_padding(), b'\xff'), track.start

    @classmethod
    def from_header(cls, data: bytes, *, header_len: int = HEADER_MIN_LEN) -> "MemoryContents":
        """Parse existing header (or whole file) using fixed configured header length."""

        _validate_header_len(header_len)

        data = (data[:header_len]).ljust(header_len, b'\xFF')
        if data.rstrip(b'\xFF') == b'':
            return MemoryContents(summary='Empty device', header_len=header_len)

        magic = struct.unpack_from('<I', data, 0)[0]
        if magic != HEADER_MAGIC:
            return MemoryContents(
                summary='Malformed data',
                warnings=[f'Invalid data, magic does not match (0x{magic:08X})',
                          'Raw data: ' + binascii.b2a_hex(data[:32], sep=':').decode()],
                header_len=header_len)

        pos = 4
        tracks: list[MemoryTrackEntry] = []
        current_track: Optional[MemoryTrackEntry] = None
        current_trigger: Optional[TrackTrigger] = None
        warnings: list[str] = []

        # Parse record list until 0xFF separator.
        while pos < header_len:
            rec = data[pos]
            if rec == 0xFF:
                pos += 1
                break

            if (rec & 0xFC) == 0x80:
                if pos + TRACK_RECORD_STRUCT.size > header_len:
                    warnings.append('Truncated TRACK record at end of header')
                    break
                flags, size3, start_page = TRACK_RECORD_STRUCT.unpack_from(data, pos)
                pos += TRACK_RECORD_STRUCT.size

                size = int.from_bytes(size3, 'little')
                start = start_page * EEPROM_PAGE_SIZE
                if start_page == 0:
                    warnings.append('Invalid TRACK record with start_page=0')
                    continue
                if (flags & 0x03) == 0:
                    warnings.append('Track encoding is 0 (invalid)')

                current_track = MemoryTrackEntry(
                    flags=flags,
                    start=start,
                    size=size,
                    name='',
                    triggers=[],
                    origin=None,
                )
                tracks.append(current_track)
                current_trigger = None
                continue

            if (rec & 0xC0) == 0xC0:
                # TRIGGER, one-byte record attached to the most recently defined track.
                if current_track is None:
                    warnings.append(f'TRIGGER record before first TRACK at offset {pos}')
                    pos += 1
                    continue
                trigger = TrackTrigger(trigger=rec, opt0=[], opt1=[])
                current_track.triggers.append(trigger)
                current_trigger = trigger
                pos += 1
                continue

            if (rec & 0xF0) == 0x40:
                # OPT1: option id + VLB-128 payload.
                pos += 1
                try:
                    payload, pos = _decode_vlb128(data, pos, header_len)
                except FileFormatError as err:
                    warnings.append(str(err))
                    break
                if current_trigger is None:
                    warnings.append(f'OPT1 record without TRIGGER context at offset {pos}')
                    continue
                current_trigger.opt1.append(TriggerOpt1(option=rec, value=payload))
                continue

            if (rec & 0xC0) == 0x00:
                # OPT0, one-byte record.
                if current_trigger is None:
                    warnings.append(f'OPT0 record without TRIGGER context at offset {pos}')
                    pos += 1
                    continue
                current_trigger.opt0.append(rec & 0x3F)
                pos += 1
                continue

            warnings.append(f'Unknown header record 0x{rec:02X} at offset {pos}')
            pos += 1
        else:
            warnings.append(f'Record list terminator (0xFF) not found in first {header_len} bytes')

        for i in range(len(tracks)):
            if pos >= header_len:
                warnings.append('Missing track title entries in header')
                tracks[i].name = ''
                continue

            title_end = data.find(b'\x00', pos, header_len)
            if title_end < 0:
                title_bytes = data[pos:header_len].rstrip(b'\xFF')
                pos = header_len
                warnings.append('Missing null terminator in title list')
            else:
                title_bytes = data[pos:title_end]
                pos = title_end + 1

            tracks[i].name = title_bytes.decode('utf-8', errors='backslashreplace')

        try:
            return cls.from_tracks(tracks, extra_warnings=warnings, header_len=header_len)
        except FileFormatError as err:
            warnings.append(f'Tracks failed validation: {err}')
            return MemoryContents(summary='Malformed data', warnings=warnings, header_len=header_len)


    @classmethod
    def from_tracks(
            cls,
            tracks: Iterable[MemoryTrackEntry],
            *,
            extra_warnings: Iterable[str]=(),
            header_len: int = HEADER_MIN_LEN) -> "MemoryContents":
        _validate_header_len(header_len)
        tracks = list(tracks)
        warnings: list[str] = list(extra_warnings)

        pos = header_len
        for track_index, track in enumerate(sorted(tracks, key=lambda x: x.start)):
            if track.start % EEPROM_PAGE_SIZE != 0:
                raise FileFormatError(f'Track start not aligned to page size ({EEPROM_PAGE_SIZE}): {track!a}')
            if track.start < header_len:
                raise FileFormatError(
                    f'Track starts inside header area ({header_len} bytes): {track!a}')
            if pos > track.start:
                raise FileFormatError(f'Intersecting track: {pos=}, found {track!a}')
            if pos != track.start:
                warnings.append(
                    f'Empty space before track {track_index}: {track.start-pos} bytes at offset {pos}')
            pos = track.start + track.size_with_padding()

        summary = f'{len(tracks)} tracks, {pos // 1024 + 1}KB used'

        new_val = MemoryContents(
            tracks=tracks, warnings=warnings, summary=summary, header_len=header_len)
        new_val.render_header()  # For side effects - raises on header too big
        return new_val
