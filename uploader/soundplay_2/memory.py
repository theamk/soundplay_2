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
from typing import Any, Optional, cast
import binascii
import dataclasses
import functools
import json
from pathlib import Path
import struct

from . import audio

EEPROM_PAGE_SIZE = 256
HEADER_MIN_LEN = EEPROM_PAGE_SIZE
HEADER_MAX_LEN = EEPROM_PAGE_SIZE * 2
HEADER_MAGIC = 0xBD325053  # little-endian "SP2\xBD" [0x53, 0x50, 0x32, 0xBD]

RECORD_TRACK_MIN = 0x30
RECORD_TRACK_MAX = 0x33
RECORD_TRIGGER_MIN = 0x40
RECORD_TRIGGER_MAX = 0x7F

TRACK_COMPRESSION_INVALID = 0
TRACK_COMPRESSION_RAW8U = audio.Compression.RAW8U.value
TRACK_COMPRESSION_ADPCM = 2


class FileFormatError(Exception):
    """Exception raised when file format is invalid - it's malformed when reading,
    or we cannot write this if writing"""


class HeaderTooLarge(FileFormatError):
    """Header is too large and would overlap first data track."""


class TrackOriginMissing(FileFormatError):
    """Exception raised when a track has no origin data and cannot be rendered."""


@functools.cache
def get_settings_json() -> dict[str, Any]:
    """Load uploader settings from JSON and cache parsed result."""
    settings_path = Path(__file__).with_name('settings.json')
    try:
        with open(settings_path, 'r', encoding='utf-8') as f:
            data = cast(dict[str, Any], json.load(f))
    except OSError as err:
        raise FileFormatError(f'Cannot read settings file {settings_path}: {err}') from err
    except json.JSONDecodeError as err:
        raise FileFormatError(f'Invalid JSON in settings file {settings_path}: {err}') from err
    return data


@dataclasses.dataclass(frozen=True)
class TriggerEventGroup:
    """Group of trigger events, as described in settings.json"""
    name: str
    events: tuple[tuple[int, str], ...]  # (event code, short name)


@dataclasses.dataclass(frozen=True)
class TriggerFlagField:
    """Bit field in trigger flags, as described in settings.json"""
    name: str
    description: str
    bit_start: int
    bit_length: int
    values: tuple[tuple[str, str], ...]  # (short name, long description), indexed by field value

    @property
    def mask(self) -> int:
        return ((1 << self.bit_length) - 1) << self.bit_start

    def get(self, flags: int) -> int:
        """Extract this field's value from flags"""
        return (flags & self.mask) >> self.bit_start

    def put(self, flags: int, value: int) -> int:
        """Return flags with this field set to value"""
        if not 0 <= value < (1 << self.bit_length):
            raise ValueError(f'Value {value} does not fit in {self.name} ({self.bit_length} bits)')
        return (flags & ~self.mask) | (value << self.bit_start)


@functools.cache
def get_trigger_settings() -> tuple[tuple[TriggerEventGroup, ...], tuple[TriggerFlagField, ...]]:
    """Trigger events and flag fields, from settings.json. This is the only place that parses them."""
    settings = get_settings_json()
    groups = tuple(
        TriggerEventGroup(
            name=group['group_name'],
            events=tuple((int(key, 0), value) for key, value in group['elements'].items()),
        )
        for group in settings['trigger_events'])
    fields = tuple(
        TriggerFlagField(
            name=field['short_name'],
            description=' '.join(field.get('description', [])),
            bit_start=field['bit_start'],
            bit_length=field['bit_length'],
            values=tuple((value['short'], value.get('long', '')) for value in field['values']),
        )
        for field in settings['trigger_flags'])
    return groups, fields


@functools.cache
def _get_trigger_events() -> dict[int, str]:
    groups, _ = get_trigger_settings()
    return {event: name for group in groups for event, name in group.events}


@functools.cache
def _get_trigger_flag_tables() -> tuple[list[tuple[int, int, str]], dict[str, int]]:
    _, fields = get_trigger_settings()

    # For __str__: only non-zero values, same behavior as previous hardcoded flags.
    display_flags: list[tuple[int, int, str]] = []
    # For from_string: include all defined values, including zero-valued aliases.
    parse_flags: dict[str, int] = {}

    for field in fields:
        for idx, (value_short, _) in enumerate(field.values):
            flags_value = idx << field.bit_start
            full_name = f'{field.name}={value_short}'

            # Parsing aliases.
            parse_flags[full_name] = flags_value
            if field.bit_length == 1 and value_short == 'ON':
                parse_flags[field.name] = flags_value
                full_name = field.name

            # String rendering uses explicit non-zero names only.
            if flags_value != 0:
                display_flags.append((field.mask, flags_value, full_name))

    return display_flags, parse_flags


def default_trigger(track_num: int) -> "Trigger":
    """Default trigger for newly added track (or trigger) at given index"""
    return Trigger(event=_default_trigger_event(track_num), flags=0)


def _vle_decode(data: bytes, start: int) -> tuple[int, int]:
    """Decode a VLE integer from data[start:] and return (value, next_pos)."""
    val = 0
    pos = start
    while True:
        if pos >= len(data):
            raise FileFormatError(f'Truncated VLE value at {start}')
        byte = data[pos]
        pos += 1
        val = (val << 7) | (byte & 0x7F)
        if (byte & 0x80) == 0:
            return val, pos
        if pos - start > 8:
            raise FileFormatError(f'VLE value too long at {start}')


def _vle_encode(val: int) -> bytes:
    """Encode integer as VLE bytes."""
    if val < 0:
        raise FileFormatError(f'Cannot VLE-encode negative value {val}')
    parts = [val & 0x7F]
    val >>= 7
    while val:
        parts.append(val & 0x7F)
        val >>= 7

    out = bytearray()
    for idx in range(len(parts) - 1, -1, -1):
        byte = parts[idx]
        if idx != 0:
            byte |= 0x80
        out.append(byte)
    return bytes(out)


def _track_type_for_compression(compression: audio.Compression) -> int:
    if compression == audio.Compression.RAW8U:
        return RECORD_TRACK_MIN | TRACK_COMPRESSION_RAW8U
    raise FileFormatError(f'Unsupported compression for track record: {compression!r}')


def _compression_for_track_type(track_type: int) -> audio.Compression:
    compression = track_type & 0x03
    if compression == TRACK_COMPRESSION_RAW8U:
        return audio.Compression.RAW8U
    if compression == TRACK_COMPRESSION_ADPCM:
        raise FileFormatError('ADPCM track is not supported by uploader yet')
    if compression == TRACK_COMPRESSION_INVALID:
        raise FileFormatError('Invalid (empty) compression in track record')
    raise FileFormatError(f'Unknown compression id in track record: {compression}')


def _default_trigger_event(track_num: int) -> int:
    """Default trigger event for a track at given (0-based) index:
    POWER_UP, then FALL_A..FALL_D, then EVENT_1..EVENT_7 (repeating)."""
    if track_num == 0:
        return 0x48                                # POWER_UP
    if track_num in range(1, 5):
        return RECORD_TRIGGER_MIN + track_num - 1  # A/B/C/D low
    return 0x49 + ((track_num - 5) % 7)            # event 1..7


@dataclasses.dataclass(frozen=True)
class Trigger:
    """A trigger that starts playback for the track it is attached to."""

    event: int
    flags: int = 0

    def __str__(self) -> str:
        events = _get_trigger_events()
        display_flags, _ = _get_trigger_flag_tables()

        event_str = events.get(self.event, f'0x{self.event:X}')
        if self.flags == 0:
            return event_str

        parts = [event_str]
        matched_bits = 0
        for flags_mask, flags_value, short_name in display_flags:
            if (self.flags & flags_mask) == flags_value:
                parts.append(short_name)
                matched_bits |= flags_mask

        unmatched = self.flags & ~matched_bits
        if unmatched:
            parts.append(f'0x{unmatched:X}')

        return ','.join(parts)

    @classmethod
    def from_string(cls, value: str) -> "Trigger":
        parts = [part.strip() for part in value.strip().split(',') if part.strip()]
        if not parts:
            raise FileFormatError(
                f'Invalid trigger format {value!r}, expected EVENT[,FLAGS1[,FLAGS2...]]')

        events = _get_trigger_events()
        _, parse_flags = _get_trigger_flag_tables()

        event_str = parts[0]
        flag_parts = parts[1:]
        event_by_name = {v: k for k, v in events.items()}
        try:
            event = event_by_name[event_str] if event_str in event_by_name else int(event_str, 0)
            flags = 0
            for flag_part in flag_parts:
                flags |= parse_flags[flag_part] if flag_part in parse_flags else int(flag_part, 0)
        except ValueError as err:
            raise FileFormatError(
                f'Invalid trigger in {value!r}: event/flags must be names or integers') from err
        return cls(event=event, flags=flags)

    def __post_init__(self) -> None:
        if not RECORD_TRIGGER_MIN <= self.event <= RECORD_TRIGGER_MAX:
            raise FileFormatError(
                f'Invalid trigger event 0x{self.event:X}, expected {RECORD_TRIGGER_MIN:#x}..{RECORD_TRIGGER_MAX:#x}')
        if self.flags < 0:
            raise FileFormatError(f'Invalid negative trigger flags: {self.flags}')

@dataclasses.dataclass(frozen=True)
class MemoryTrackEntry:
    """A single track's entry in header"""
    # Header values
    track_type: int  # 0x30..0x33, low 2 bits are compression
    start: int  # data start offset, bytes
    size: int   # data size, bytes

    # Triggers are encoded as separate records after track record
    triggers: tuple[Trigger, ...] = ()

    # Name is stored separately
    name: str = ''

    # Pointer to full contents, if available
    origin: Optional[audio.AudioFile] = None

    @property
    def compression(self) -> audio.Compression:
        return _compression_for_track_type(self.track_type)

    def size_with_padding(self) -> int:
        """Return padded size of the track, in bytes"""
        return ((self.size + EEPROM_PAGE_SIZE - 1) // EEPROM_PAGE_SIZE) * EEPROM_PAGE_SIZE

    @property
    def duration_s(self) -> float:
        return audio.calculate_duration_s(self.size, self.compression)

    def __str__(self) -> str:
        trig = ', triggers: ' + ', '.join(str(t) for t in self.triggers) if self.triggers else ''
        return (self.name  or "(name missing)") + \
            f" ({self.compression.name}, {self.duration_s:.2f}s, {self.size / 1024.0:.1f}K{trig})"

    def __post_init__(self) -> None:
        if not RECORD_TRACK_MIN <= self.track_type <= RECORD_TRACK_MAX:
            raise FileFormatError(f'Invalid track record type 0x{self.track_type:X}')
        if self.start < HEADER_MIN_LEN or (self.start % EEPROM_PAGE_SIZE):
            raise FileFormatError(f'Invalid track start alignment: {self.start}')
        if self.size < 0:
            raise FileFormatError(f'Invalid negative size: {self.size}')

        # Validate compression id while constructing object.
        _ = self.compression

        # If origin is set, validate
        if self.origin:
            if len(self.origin.data) != self.size:
                raise FileFormatError(
                    f'Invalid track size: {self.size=}, {len(self.origin.data)=}')
            if self.origin.compression != self.compression:
                raise FileFormatError(
                    f'Invalid compresion: {self.compression=}, {self.origin.compression=}')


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

    @staticmethod
    def _header_len_from_tracks(tracks: list[MemoryTrackEntry]) -> int:
        """
        Header is small if first track starts right after it, otherwise large (followed by unused space,
        e.g. if first track was removed). Firmware does not care, it always reads the same amount.
        """
        if not tracks or min(track.start for track in tracks) == HEADER_MIN_LEN:
            return HEADER_MIN_LEN
        return HEADER_MAX_LEN

    def header_len(self) -> int:
        """Size of the header (256 or 512 bytes)"""
        return self._header_len_from_tracks(list(self.tracks))

    def used_bytes(self) -> int:
        """Return total used bytes including header and padded track payloads."""
        if not self.tracks:
            return HEADER_MIN_LEN
        return max(track.start + track.size_with_padding() for track in self.tracks)

    def with_track(
            self,
            audio_file: audio.AudioFile,
            triggers: Optional[Iterable[Trigger]] = None,
            header_size: int = HEADER_MIN_LEN,
        ) -> tuple["MemoryContents", int]:
        """
        Appends a new track to this object
        Returns a copy of this object with track appending and new track index.

        If triggers is None, a default trigger is assigned based on track index.
        Pass an empty sequence to create a track without triggers.

        header_size applies only when adding the very first track.
        """
        # Simple allocation algorithm: append to the end
        # If we ever support track deletion, we can replace with something more fancy
        if self.tracks:
            start = HEADER_MIN_LEN
            for track in self.tracks:
                start = max(start, track.start + track.size_with_padding())
        else:
            if header_size not in (HEADER_MIN_LEN, HEADER_MAX_LEN):
                raise FileFormatError(
                    f'Invalid header_size={header_size}, expected {HEADER_MIN_LEN} or {HEADER_MAX_LEN}')
            start = header_size

        # New track index is derived from position.
        track_idx = len(self.tracks)

        # If we support multiple compression levels, we should do it here
        if triggers is None:
            trigger_tuple: tuple[Trigger, ...] = (Trigger(event=_default_trigger_event(track_idx), flags=0),)
        else:
            trigger_tuple = tuple(triggers)
        new_track = MemoryTrackEntry(
            track_type=_track_type_for_compression(audio_file.compression),
            start=start,
            size=len(audio_file.data),
            triggers=trigger_tuple,
            name=audio_file.name,
            origin=audio_file,
        )
        tracks = list(self.tracks) + [new_track]

        # Add new track, discard warnings
        updated = MemoryContents.from_tracks(tracks)
        # Validate that new records and titles still fit before first data block.
        updated.render_header()
        return updated, track_idx

    def with_track_triggers(self, track_idx: int, new_triggers: Iterable[Trigger]) -> tuple["MemoryContents", bool]:
        """
        Modify track's triggers. Return (new_contents, modified) value, where
        modified is a bool.
        Raises if given track does not exist.
        """
        new_tracks = []
        modified = False
        trigger_tuple = tuple(new_triggers)
        for idx, track in enumerate(self.tracks):
            if idx != track_idx:
                new_tracks.append(track)
                continue
            if track.triggers == trigger_tuple:
                new_tracks.append(track)
            else:
                modified = True
                new_tracks.append(dataclasses.replace(track, triggers=trigger_tuple))
        assert 0 <= track_idx < len(self.tracks), f'Cannot change triggers for track {track_idx} - not found'
        return MemoryContents.from_tracks(new_tracks), modified

    def with_track_name(self, track_idx: int, name: str) -> tuple["MemoryContents", bool]:
        """
        Rename the track. Return (new_contents, modified) value.
        Raises if given track does not exist, or if new name does not fit in header.
        """
        assert 0 <= track_idx < len(self.tracks), f'Cannot rename track {track_idx} - not found'
        track = self.tracks[track_idx]
        if track.name == name:
            return self, False
        origin = dataclasses.replace(track.origin, name=name) if track.origin else None
        new_tracks = list(self.tracks)
        new_tracks[track_idx] = dataclasses.replace(track, name=name, origin=origin)
        updated = MemoryContents.from_tracks(new_tracks)
        # Validate that new title still fits before first data block.
        updated.render_header()
        return updated, True

    def without_track(self, track_idx: int) -> "MemoryContents":
        """
        Remove the track. Remaining tracks keep their data location, so there will be unused space
        in place of removed track (except for the last track); and later tracks will be renumbered.
        Raises if given track does not exist.
        """
        assert 0 <= track_idx < len(self.tracks), f'Cannot remove track {track_idx} - not found'
        new_tracks = [t for idx, t in enumerate(self.tracks) if idx != track_idx]
        return MemoryContents.from_tracks(new_tracks)

    def render_header(self) -> bytes:
        """Generate byte representation of header """
        tracks = list(self.tracks)
        first_track_start = min((track.start for track in tracks), default=HEADER_MIN_LEN)

        rec = bytearray()
        for track in tracks:
            rec += _vle_encode(track.track_type)
            rec += _vle_encode(track.size)
            rec += _vle_encode(track.start // EEPROM_PAGE_SIZE)
            for trigger in track.triggers:
                rec += _vle_encode(trigger.event)
                rec += _vle_encode(trigger.flags)
        rec += b'\xff'

        title_block = b''.join(track.name.encode('utf-8') + b'\x00' for track in tracks)
        # Checksum covers only non-padded header content before checksum field.
        header_prefix = struct.pack('<L', HEADER_MAGIC) + bytes(rec) + title_block
        checksum = binascii.crc32(header_prefix) & 0xFFFFFFFF
        checksum_block = struct.pack('<L', checksum)

        header = header_prefix + checksum_block
        if len(header) > first_track_start:
            raise HeaderTooLarge(
                f'Header too large ({len(header)} bytes), first track starts at {first_track_start}')

        header_len = self._header_len_from_tracks(tracks)
        return header.ljust(header_len, b'\xff')

    def tracks_missing_origin(self, indices: Optional[Iterable[int]] = None) -> list[int]:
        """Indices of tracks (all, or only given ones) which have no origin, i.e. no audio data"""
        if indices is None:
            indices = range(len(self.tracks))
        return [idx for idx in indices if self.tracks[idx].origin is None]

    def check_origins(self, reason: str, indices: Optional[Iterable[int]] = None) -> None:
        """Raise TrackOriginMissing if any of the tracks (all, or only given ones) has no audio data"""
        missing = self.tracks_missing_origin(indices)
        if missing:
            track = self.tracks[missing[0]]
            more = f' (and {len(missing) - 1} more)' if len(missing) > 1 else ''
            raise TrackOriginMissing(
                f'{reason}: track [{missing[0] + 1}] {track.name!r} has no audio data{more}')

    def render(self) -> bytes:
        """Generate file representation for the whole thing - header + files. This can be written to device directly."""
        self.check_origins('Cannot render')
        data = self.render_header()
        for track in sorted(self.tracks, key=lambda x: x.start):
            assert len(data) <= track.start, f'Intersecting track: have {len(data)}, want to add {track!a}'
            assert track.origin is not None  # Checked above
            data = data.ljust(track.start, b'\xff')
            data += track.origin.data.ljust(track.size_with_padding(), b'\xff')
        return data

    def render_track(self, num: int) -> tuple[bytes, int]:
        """Generate representation of a single track "num".
        Returns (data, offset) tuple to be written to device.
        If track not found, raises.
        """
        assert 0 <= num < len(self.tracks), f'Cannot render track {num!a} - track not found'
        self.check_origins('Cannot render', [num])
        track = self.tracks[num]
        assert track.origin is not None  # Checked above
        return track.origin.data.ljust(track.size_with_padding(), b'\xff'), track.start

    def debug_info(self) -> dict[str, Any]:
        """Return a JSON-compatible representation of memory contents."""
        tracks: dict[int, dict[str, Any]] = {}
        for idx, track in enumerate(self.tracks):
            tracks[idx + 1] = {
                'name': track.name,
                'start': track.start,
                'size': track.size,
                'compression': track.compression.name,
                'duration_s': track.duration_s,
                'triggers': [str(t) for t in track.triggers],
            }

        return {
            'summary': self.summary,
            'warnings': list(self.warnings),
            'tracks': tracks,
        }

    @classmethod
    def from_raw(cls, data: bytes) -> "MemoryContents":
        """Parse full raw image, load header and all tracks with origin data set."""
        # Parse header first
        memory = cls.from_header(data)
        if not memory.tracks:
            return memory

        # Try to load track data from raw image and set origin
        updated_tracks = []
        extra_warnings = list(memory.warnings)
        for track in memory.tracks:
            track_end = track.start + track.size
            if track_end > len(data):
                # Track data is incomplete
                extra_warnings.append(
                    f'Track {track.name!r} truncated: expected {track.size} bytes at offset {track.start}, '
                    f'but only {max(0, len(data) - track.start)} bytes available'
                )
                updated_tracks.append(track)
                continue
            track_data = data[track.start:track_end]
            audio_file = audio.AudioFile(
                name=track.name,
                data=track_data,
                compression=track.compression,
            )
            updated_track = dataclasses.replace(track, origin=audio_file)
            updated_tracks.append(updated_track)

        return cls.from_tracks(updated_tracks, extra_warnings=extra_warnings)

    @classmethod
    def from_header(cls, data: bytes) -> "MemoryContents":
        """Parse existing header (or whole file)."""

        # Parse only header area for forward compatibility.
        data = data[:HEADER_MAX_LEN]

        if data[:HEADER_MIN_LEN].rstrip(b'\xff') == b'':
            return MemoryContents(summary='Empty device')
        if len(data) < 4:
            return MemoryContents(summary='Malformed data', warnings=('Header is too short',))

        magic = struct.unpack_from('<L', data, 0)[0]
        if magic != HEADER_MAGIC:
            return MemoryContents(
                summary='Malformed data',
                warnings=(f'Invalid data, magic does not match (0x{magic:08X})',
                          'Raw data: ' + binascii.b2a_hex(data[:32], sep=':').decode()))

        tracks: list[MemoryTrackEntry] = []
        warnings: list[str] = []
        pos = 4

        while pos < len(data):
            if data[pos] == 0xFF:
                pos += 1
                break

            try:
                rec_type, pos = _vle_decode(data, pos)
            except FileFormatError as err:
                warnings.append(f'Cannot decode record type at {pos}: {err}')
                break

            if RECORD_TRACK_MIN <= rec_type <= RECORD_TRACK_MAX:
                try:
                    track_size, pos = _vle_decode(data, pos)
                    track_start_blocks, pos = _vle_decode(data, pos)
                except FileFormatError as err:
                    warnings.append(f'Cannot decode TRACK record fields: {err}')
                    break

                try:
                    track = MemoryTrackEntry(
                        track_type=rec_type,
                        start=track_start_blocks * EEPROM_PAGE_SIZE,
                        size=track_size,
                        triggers=(),
                        origin=None,
                    )
                except FileFormatError as err:
                    # We cannot skip the track, as titles are matched to TRACK records by position.
                    warnings.append(f'Invalid TRACK record for track {len(tracks)}: {err}')
                    return MemoryContents(summary='Malformed data', warnings=tuple(warnings))
                tracks.append(track)
                continue

            if RECORD_TRIGGER_MIN <= rec_type <= RECORD_TRIGGER_MAX:
                try:
                    trig_flags, pos = _vle_decode(data, pos)
                except FileFormatError as err:
                    warnings.append(f'Cannot decode TRIGGER record fields: {err}')
                    break
                if not tracks:
                    warnings.append(f'Ignoring trigger without preceding track: event=0x{rec_type:X}')
                    continue
                last_track = tracks[-1]
                tracks[-1] = dataclasses.replace(
                    last_track,
                    triggers=last_track.triggers + (Trigger(event=rec_type, flags=trig_flags),)
                )
                continue

            warnings.append(f'Unknown record type 0x{rec_type:X}, stopping parser')
            break

        # Track titles
        for idx in range(len(tracks)):
            if pos >= len(data):
                warnings.append(f'Not enough track titles, missing title for track {idx}')
                break
            title_end = data.find(b'\x00', pos)
            if title_end < 0:
                warnings.append(f'Unterminated title for track {idx}')
                break
            title = data[pos:title_end].strip(b'\xff').decode('utf-8', errors='backslashreplace')
            tracks[idx] = dataclasses.replace(tracks[idx], name=title)
            pos = title_end + 1

        stored_checksum = None
        calc_checksum = None
        if pos + 4 <= len(data):
            stored_checksum = struct.unpack_from('<L', data, pos)[0]
            calc_checksum = binascii.crc32(data[:pos]) & 0xFFFFFFFF
            if stored_checksum != calc_checksum:
                warnings.append(
                    f'Checksum mismatch: stored=0x{stored_checksum:08X}, calculated=0x{calc_checksum:08X}')
        else:
            warnings.append('Missing checksum field in header')

        try:
            return cls.from_tracks(tracks, extra_warnings=warnings)
        except FileFormatError as err:
            warnings.append(f'Tracks failed validation: {err}')
            return MemoryContents(summary='Malformed data', warnings=tuple(warnings))


    @classmethod
    def from_tracks(
        cls,
        tracks: Iterable[MemoryTrackEntry],
        *,
        extra_warnings: Iterable[str] = (),
    ) -> "MemoryContents":
        tracks = list(tracks)
        warnings: list[str] = list(extra_warnings)

        header_len = cls._header_len_from_tracks(tracks)
        pos = header_len
        # Unused space between tracks is fine (e.g. after a track was removed), but tracks may not overlap.
        for track in sorted(tracks, key=lambda x: x.start):
            if pos > track.start:
                raise FileFormatError(f'Intersecting track: {pos=}, found {track!a}')
            pos = track.start + track.size_with_padding()

        summary = f'{len(tracks)} tracks, {(pos + 1023) // 1024}KB used'

        return MemoryContents(
            tracks=tuple(tracks),
            warnings=tuple(warnings),
            summary=summary,
        )
