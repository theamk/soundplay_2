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
Unit tests for soundplay_2.memory

Run from uploader/ directory with "make tests".
"""

import binascii
import dataclasses
import json
from pathlib import Path
import struct
import unittest

from soundplay_2 import audio
from soundplay_2 import memory
from soundplay_2.memory import (
    EEPROM_PAGE_SIZE, HEADER_MAGIC, HEADER_MAX_LEN, HEADER_MIN_LEN,
    FileFormatError, HeaderTooLarge, MemoryContents, MemoryTrackEntry, TrackOriginMissing, Trigger,
)

RAW8U = audio.Compression.RAW8U
TRACK_RAW8U = 0x31

FALL_A = 0x40
FALL_B = 0x41
EVENT_1 = 0x49

SAMPLE_DATA = Path(__file__).resolve().parents[2] / 'sample-data'


def make_audio(name: str, size: int, fill: int = 0x80) -> audio.AudioFile:
    return audio.AudioFile(name=name, data=bytes([fill]) * size, compression=RAW8U)


def make_header(body: bytes) -> bytes:
    """Build a header from records+titles (everything between magic and checksum), with valid CRC."""
    prefix = struct.pack('<L', HEADER_MAGIC) + body
    crc = struct.pack('<L', binascii.crc32(prefix) & 0xFFFFFFFF)
    return (prefix + crc).ljust(HEADER_MIN_LEN, b'\xff')


class TestVle(unittest.TestCase):
    """VLE number encoding, see MEMORY_LAYOUT.md"""

    def test_encode_known_values(self) -> None:
        cases = {
            0: b'\x00',
            1: b'\x01',
            0x7F: b'\x7f',
            0x80: b'\x81\x00',
            300: b'\x82\x2c',
            0x3FFF: b'\xff\x7f',
            0x4000: b'\x81\x80\x00',
        }
        for val, expected in cases.items():
            with self.subTest(val=val):
                self.assertEqual(memory._vle_encode(val), expected)

    def test_roundtrip(self) -> None:
        for val in [0, 1, 63, 127, 128, 255, 256, 1000, 65535, 1 << 20, (1 << 32) - 1]:
            with self.subTest(val=val):
                encoded = b'\xaa' + memory._vle_encode(val) + b'\xbb'
                decoded, pos = memory._vle_decode(encoded, 1)
                self.assertEqual(decoded, val)
                self.assertEqual(encoded[pos], 0xBB)

    def test_encode_negative(self) -> None:
        with self.assertRaises(FileFormatError):
            memory._vle_encode(-1)

    def test_decode_truncated(self) -> None:
        with self.assertRaises(FileFormatError):
            memory._vle_decode(b'\x81', 0)
        with self.assertRaises(FileFormatError):
            memory._vle_decode(b'', 0)

    def test_decode_too_long(self) -> None:
        with self.assertRaises(FileFormatError):
            memory._vle_decode(b'\x80' * 20 + b'\x00', 0)


class TestTrigger(unittest.TestCase):

    def test_str_event_only(self) -> None:
        self.assertEqual(str(Trigger(event=FALL_A)), 'FALL_A')
        self.assertEqual(str(Trigger(event=EVENT_1)), 'EVENT_1')

    def test_str_unknown_event_and_flags(self) -> None:
        self.assertEqual(str(Trigger(event=0x7F)), '0x7F')
        self.assertEqual(str(Trigger(event=FALL_A, flags=1 << 20)), 'FALL_A,0x100000')

    def test_from_string_flags(self) -> None:
        self.assertEqual(Trigger.from_string('FALL_B,INTERRUPTABLE'), Trigger(event=FALL_B, flags=0x2))
        self.assertEqual(Trigger.from_string('FALL_A,REPEAT=X2'), Trigger(event=FALL_A, flags=1 << 2))
        self.assertEqual(Trigger.from_string('FALL_A,AUX_OUT=BLINK'), Trigger(event=FALL_A, flags=3 << 8))
        self.assertEqual(Trigger.from_string(' FALL_A , WHILE_ACTIVE '), Trigger(event=FALL_A, flags=0x1))

    def test_power_up_and_emit_event(self) -> None:
        """0x48 is power-up event; EMIT_EVENT_X value 0 means no event (so it is the default)"""
        self.assertEqual(str(Trigger(event=0x48)), 'POWER_UP')
        self.assertEqual(Trigger.from_string('POWER_UP'), Trigger(event=0x48))
        self.assertEqual(Trigger.from_string('FALL_A,EMIT_EVENT_X=NONE'), Trigger(event=FALL_A, flags=0))
        self.assertEqual(Trigger.from_string('FALL_A,EMIT_EVENT_X=EVENT_1'), Trigger(event=FALL_A, flags=1 << 14))
        self.assertEqual(str(Trigger(event=FALL_A, flags=7 << 14)), 'FALL_A,EMIT_EVENT_X=EVENT_7')
        for text in ['EVENT_0', 'EVENT_0_POWER_UP', 'FALL_A,EMIT_EVENT_X=EVENT_0']:
            with self.subTest(text):
                with self.assertRaises(FileFormatError):
                    Trigger.from_string(text)

    def test_from_string_zero_aliases(self) -> None:
        self.assertEqual(Trigger.from_string('FALL_A,REPEAT=X1,PAUSE=NONE'), Trigger(event=FALL_A, flags=0))
        self.assertEqual(Trigger.from_string('FALL_A,WHILE_ACTIVE=OFF'), Trigger(event=FALL_A, flags=0))

    def test_from_string_numeric(self) -> None:
        self.assertEqual(Trigger.from_string('0x49,0x5'), Trigger(event=EVENT_1, flags=5))
        self.assertEqual(Trigger.from_string('64'), Trigger(event=FALL_A))

    def test_str_roundtrip(self) -> None:
        for text in ['FALL_A', 'FALL_A,REPEAT=X2,PAUSE=S_0_5,AUX_OUT=PULSE_ONCE',
                     'FALL_B,INTERRUPTABLE,AUX_OUT=BLINK', 'EVENT_3,REPEAT=FOREVER,EMIT_EVENT_X=EVENT_7']:
            with self.subTest(text=text):
                self.assertEqual(str(Trigger.from_string(text)), text)

    def test_from_string_invalid(self) -> None:
        for text in ['', ' , ', 'BOGUS', 'FALL_A,BOGUS', '0x30', '0x80']:
            with self.subTest(text=text):
                with self.assertRaises(FileFormatError):
                    Trigger.from_string(text)

    def test_invalid_values(self) -> None:
        with self.assertRaises(FileFormatError):
            Trigger(event=0x3F)
        with self.assertRaises(FileFormatError):
            Trigger(event=0x80)
        with self.assertRaises(FileFormatError):
            Trigger(event=FALL_A, flags=-1)



class TestTriggerSettings(unittest.TestCase):
    """Structured view of settings.json"""

    def test_settings(self) -> None:
        groups, fields = memory.get_trigger_settings()
        settings = memory.get_settings_json()
        self.assertEqual([g.name for g in groups], [g['group_name'] for g in settings['trigger_events']])
        self.assertEqual(sum(len(g.events) for g in groups), sum(len(g['elements']) for g in settings['trigger_events']))
        self.assertIn((FALL_A, 'FALL_A'), groups[0].events)
        repeat = [f for f in fields if f.name == 'REPEAT'][0]
        self.assertEqual((repeat.bit_start, repeat.bit_length, repeat.mask), (2, 2, 0xC))
        self.assertEqual(repeat.values[1], ('X2', 'Repeat 2 times'))
        self.assertEqual(repeat.description, 'How many times to play this track')

    def test_fields_do_not_overlap(self) -> None:
        _, fields = memory.get_trigger_settings()
        used = 0
        for field in fields:
            self.assertEqual(used & field.mask, 0, field.name)
            self.assertLessEqual(len(field.values), 1 << field.bit_length, field.name)
            used |= field.mask

    def test_field_get_put(self) -> None:
        field = memory.TriggerFlagField('X', '', 4, 2, ())
        self.assertEqual(field.get(0b111111), 0b11)
        self.assertEqual(field.put(0b111111, 0b01), 0b011111)
        self.assertEqual(field.put(0, 0b10), 0b100000)
        with self.assertRaises(ValueError):
            field.put(0, 4)

    def test_default_trigger(self) -> None:
        self.assertEqual([str(memory.default_trigger(i)) for i in [0, 1, 4, 5, 11, 12]],
                         ['POWER_UP', 'FALL_A', 'FALL_D', 'EVENT_1', 'EVENT_7', 'EVENT_1'])


class TestMemoryTrackEntry(unittest.TestCase):

    def test_basic(self) -> None:
        track = MemoryTrackEntry(track_type=TRACK_RAW8U, start=256, size=8000, name='beep')
        self.assertEqual(track.compression, RAW8U)
        self.assertAlmostEqual(track.duration_s, 1.0)
        self.assertEqual(str(track), 'beep (RAW8U, 1.00s, 7.8K)')

    def test_str_with_triggers_and_no_name(self) -> None:
        track = MemoryTrackEntry(track_type=TRACK_RAW8U, start=256, size=8000,
                                 triggers=(Trigger(FALL_A), Trigger(FALL_B, 0x2)))
        self.assertEqual(str(track), '(name missing) (RAW8U, 1.00s, 7.8K, triggers: FALL_A, FALL_B,INTERRUPTABLE)')

    def test_size_with_padding(self) -> None:
        for size, padded in [(0, 0), (1, 256), (255, 256), (256, 256), (257, 512), (8000, 8192)]:
            with self.subTest(size=size):
                track = MemoryTrackEntry(track_type=TRACK_RAW8U, start=256, size=size)
                self.assertEqual(track.size_with_padding(), padded)

    def test_invalid(self) -> None:
        cases = {
            'track type too low': dict(track_type=0x2F, start=256, size=10),
            'track type too high': dict(track_type=0x34, start=256, size=10),
            'invalid compression': dict(track_type=0x30, start=256, size=10),
            'ADPCM unsupported': dict(track_type=0x32, start=256, size=10),
            'start inside header': dict(track_type=TRACK_RAW8U, start=0, size=10),
            'start unaligned': dict(track_type=TRACK_RAW8U, start=300, size=10),
            'negative size': dict(track_type=TRACK_RAW8U, start=256, size=-1),
        }
        for desc, kwargs in cases.items():
            with self.subTest(desc):
                with self.assertRaises(FileFormatError):
                    MemoryTrackEntry(**kwargs)  # type: ignore[arg-type]

    def test_origin_size_mismatch(self) -> None:
        with self.assertRaises(FileFormatError):
            MemoryTrackEntry(track_type=TRACK_RAW8U, start=256, size=10, origin=make_audio('x', 11))


class TestMemoryContentsBuild(unittest.TestCase):
    """Constructing and modifying MemoryContents"""

    def test_empty(self) -> None:
        mem = MemoryContents()
        self.assertEqual(mem.tracks, ())
        self.assertEqual(mem.summary, 'Newly created memory area')
        self.assertEqual(mem.used_bytes(), HEADER_MIN_LEN)
        self.assertEqual(mem.render(), mem.render_header())

    def test_with_track_layout(self) -> None:
        mem0 = MemoryContents()
        mem1, idx1 = mem0.with_track(make_audio('one', 1000))
        mem2, idx2 = mem1.with_track(make_audio('two', 256))
        mem3, idx3 = mem2.with_track(make_audio('three', 1))

        self.assertEqual((idx1, idx2, idx3), (0, 1, 2))
        self.assertEqual([t.start for t in mem3.tracks], [256, 256 + 1024, 256 + 1024 + 256])
        self.assertEqual([t.name for t in mem3.tracks], ['one', 'two', 'three'])
        self.assertEqual(mem3.used_bytes(), 256 + 1024 + 256 + 256)
        self.assertEqual(mem3.warnings, ())
        self.assertEqual(mem3.summary, '3 tracks, 2KB used')
        # Original objects are not modified
        self.assertEqual(mem0.tracks, ())
        self.assertEqual(len(mem1.tracks), 1)

    def test_with_track_large_header(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 10), header_size=HEADER_MAX_LEN)
        self.assertEqual(mem.tracks[0].start, HEADER_MAX_LEN)
        self.assertEqual(len(mem.render_header()), HEADER_MAX_LEN)
        # header_size is ignored for subsequent tracks
        mem, _ = mem.with_track(make_audio('two', 10), header_size=HEADER_MIN_LEN)
        self.assertEqual(mem.tracks[1].start, HEADER_MAX_LEN + 256)
        self.assertEqual(len(mem.render_header()), HEADER_MAX_LEN)

    def test_with_track_invalid_header_size(self) -> None:
        with self.assertRaises(FileFormatError):
            MemoryContents().with_track(make_audio('one', 10), header_size=1024)

    def test_default_triggers(self) -> None:
        mem = MemoryContents()
        for i in range(13):
            mem, _ = mem.with_track(make_audio(f't{i}', 1))
        actual = [str(t) for track in mem.tracks for t in track.triggers]
        self.assertEqual(actual, [
            'POWER_UP', 'FALL_A', 'FALL_B', 'FALL_C', 'FALL_D',
            'EVENT_1', 'EVENT_2', 'EVENT_3', 'EVENT_4', 'EVENT_5', 'EVENT_6', 'EVENT_7',
            'EVENT_1',
        ])

    def test_explicit_triggers(self) -> None:
        triggers = (Trigger(FALL_B, 0x2), Trigger(EVENT_1))
        mem, _ = MemoryContents().with_track(make_audio('one', 10), triggers=triggers)
        self.assertEqual(mem.tracks[0].triggers, triggers)

    def test_no_triggers(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 10), triggers=())
        self.assertEqual(mem.tracks[0].triggers, ())
        # Next track still gets default trigger for its position
        mem, _ = mem.with_track(make_audio('two', 10))
        self.assertEqual(mem.tracks[1].triggers, (Trigger(FALL_A),))

    def test_with_track_header_too_large(self) -> None:
        mem = MemoryContents()
        mem, _ = mem.with_track(make_audio('a' * 200, 10))
        with self.assertRaises(HeaderTooLarge):
            mem.with_track(make_audio('b' * 200, 10))

        # Same thing fits if we start with 512-byte header
        mem, _ = MemoryContents().with_track(make_audio('a' * 200, 10), header_size=HEADER_MAX_LEN)
        mem, _ = mem.with_track(make_audio('b' * 200, 10))
        self.assertEqual(len(mem.tracks), 2)

    def test_with_track_triggers(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 10))
        mem, _ = mem.with_track(make_audio('two', 10))
        old_track0 = mem.tracks[0]

        new_triggers = (Trigger(EVENT_1, 0x4),)
        mem2, modified = mem.with_track_triggers(1, new_triggers)
        self.assertTrue(modified)
        self.assertEqual(mem2.tracks[1].triggers, new_triggers)
        self.assertEqual(mem2.tracks[0], old_track0)
        self.assertEqual(mem.tracks[1].triggers, (Trigger(FALL_A),))

        mem3, modified = mem2.with_track_triggers(1, list(new_triggers))
        self.assertFalse(modified)
        self.assertEqual(mem3, mem2)

    def test_with_track_triggers_empty(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 10))
        mem, modified = mem.with_track_triggers(0, ())
        self.assertTrue(modified)
        self.assertEqual(mem.tracks[0].triggers, ())

    def test_with_track_triggers_missing_track(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 10))
        with self.assertRaises(AssertionError):
            mem.with_track_triggers(1, ())

    def test_from_tracks_gap(self) -> None:
        tracks = [
            MemoryTrackEntry(track_type=TRACK_RAW8U, start=256, size=10),
            MemoryTrackEntry(track_type=TRACK_RAW8U, start=1024, size=10),
        ]
        mem = MemoryContents.from_tracks(tracks)
        self.assertEqual(mem.warnings, ())
        self.assertEqual(mem.used_bytes(), 1024 + 256)

    def test_from_tracks_overlap(self) -> None:
        tracks = [
            MemoryTrackEntry(track_type=TRACK_RAW8U, start=256, size=300),
            MemoryTrackEntry(track_type=TRACK_RAW8U, start=512, size=10),
        ]
        with self.assertRaises(FileFormatError):
            MemoryContents.from_tracks(tracks)

    def test_from_tracks_header_len(self) -> None:
        """Header is 256 bytes if first track starts right after it, otherwise 512"""
        for start, header_len in [(256, 256), (512, 512), (768, 512), (8448, 512)]:
            with self.subTest(start=start):
                mem = MemoryContents.from_tracks([MemoryTrackEntry(track_type=TRACK_RAW8U, start=start, size=10)])
                self.assertEqual(mem.warnings, ())
                self.assertEqual(len(mem.render_header()), header_len)
                parsed = MemoryContents.from_header(mem.render_header())
                self.assertEqual(parsed.tracks, mem.tracks)
                self.assertEqual(parsed.warnings, ())

    def make_three_tracks(self) -> MemoryContents:
        mem = MemoryContents()
        for name, size, fill in [('one', 300, 0x11), ('two', 10, 0x22), ('three', 20, 0x33)]:
            mem, _ = mem.with_track(make_audio(name, size, fill))
        return mem

    def test_with_track_name(self) -> None:
        mem = self.make_three_tracks()
        mem2, modified = mem.with_track_name(1, 'Café menu')
        self.assertTrue(modified)
        self.assertEqual([t.name for t in mem2.tracks], ['one', 'Café menu', 'three'])
        self.assertEqual([t.name for t in mem.tracks], ['one', 'two', 'three'])
        # Everything else unchanged
        self.assertEqual(dataclasses.replace(mem2.tracks[1], name='two', origin=mem.tracks[1].origin), mem.tracks[1])
        # Survives round-trip, including origin name
        self.assertEqual(MemoryContents.from_raw(mem2.render()), mem2)

        mem3, modified = mem2.with_track_name(1, 'Café menu')
        self.assertFalse(modified)
        self.assertEqual(mem3, mem2)

        mem4, _ = mem.with_track_name(0, '')
        self.assertEqual(mem4.tracks[0].name, '')

    def test_with_track_name_errors(self) -> None:
        mem = self.make_three_tracks()
        with self.assertRaises(HeaderTooLarge):
            mem.with_track_name(0, 'x' * 300)
        with self.assertRaises(AssertionError):
            mem.with_track_name(3, 'x')

    def test_without_track(self) -> None:
        mem = self.make_three_tracks()
        data = mem.render()
        for idx in range(3):
            with self.subTest(idx=idx):
                new = mem.without_track(idx)
                expected = [t for i, t in enumerate(mem.tracks) if i != idx]
                self.assertEqual(list(new.tracks), expected)
                self.assertEqual(new.warnings, ())
                # Data of remaining tracks does not move
                new_data = new.render()
                for track in new.tracks:
                    self.assertEqual(new_data[track.start:track.start + track.size],
                                     data[track.start:track.start + track.size])
                self.assertEqual(MemoryContents.from_raw(new_data), new)

        # New tracks are appended after the last one, hole stays unused
        new, idx = mem.without_track(1).with_track(make_audio('four', 10))
        self.assertEqual(idx, 2)
        self.assertEqual(new.tracks[2].start, mem.tracks[2].start + 256)

        # Removing everything results in empty memory
        empty = mem.without_track(0).without_track(0).without_track(0)
        self.assertEqual(empty.tracks, ())
        self.assertEqual(len(empty.render_header()), HEADER_MIN_LEN)

        with self.assertRaises(AssertionError):
            mem.without_track(3)

    def test_debug_info(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 8000), triggers=[Trigger(FALL_A, 0x4)])
        info = mem.debug_info()
        json.dumps(info)  # Must be serializable
        self.assertEqual(info['tracks'], {
            1: {'name': 'one', 'start': 256, 'size': 8000, 'compression': 'RAW8U',
                'duration_s': 1.0, 'triggers': ['FALL_A,REPEAT=X2']},
        })
        self.assertEqual(info['summary'], mem.summary)
        self.assertEqual(info['warnings'], [])


class TestMemoryContentsRender(unittest.TestCase):

    def test_render_header_empty(self) -> None:
        self.assertEqual(MemoryContents().render_header(), make_header(b'\xff'))

    def test_render_header_golden(self) -> None:
        """Header bytes assembled by hand from MEMORY_LAYOUT.md"""
        mem, _ = MemoryContents().with_track(make_audio('ab', 100), triggers=[Trigger(FALL_A)])
        mem, _ = mem.with_track(make_audio('c', 300), triggers=[Trigger(FALL_B, 0x302), Trigger(EVENT_1)])
        expected = make_header(
            # TRACK raw8u, len=100, start=1*256; TRIGGER FALL_A flags=0
            b'\x31' + b'\x64' + b'\x01' + b'\x40\x00'
            # TRACK raw8u, len=300, start=2*256; TRIGGER FALL_B flags=0x302; TRIGGER EVENT_1 flags=0
            + b'\x31' + b'\x82\x2c' + b'\x02' + b'\x41\x86\x02' + b'\x49\x00'
            + b'\xff'
            + b'ab\x00c\x00'
        )
        self.assertEqual(mem.render_header(), expected)

    def test_render(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 300, fill=0x11))
        mem, _ = mem.with_track(make_audio('two', 10, fill=0x22))
        data = mem.render()

        self.assertEqual(len(data), mem.used_bytes())
        self.assertEqual(len(data), 256 + 512 + 256)
        self.assertEqual(data[:256], mem.render_header())
        self.assertEqual(data[256:556], b'\x11' * 300)
        self.assertEqual(data[556:768], b'\xff' * 212)
        self.assertEqual(data[768:778], b'\x22' * 10)
        self.assertEqual(data[778:], b'\xff' * 246)

    def test_render_track(self) -> None:
        mem, _ = MemoryContents().with_track(make_audio('one', 300, fill=0x11))
        mem, _ = mem.with_track(make_audio('two', 10, fill=0x22))
        self.assertEqual(mem.render_track(1), (b'\x22' * 10 + b'\xff' * 246, 768))
        with self.assertRaises(AssertionError):
            mem.render_track(2)

    def test_check_origins(self) -> None:
        with_data, _ = MemoryContents().with_track(make_audio('one', 10))
        tracks = list(with_data.tracks) + [
            MemoryTrackEntry(track_type=TRACK_RAW8U, start=512, size=10, name='two'),
            MemoryTrackEntry(track_type=TRACK_RAW8U, start=768, size=10, name='three'),
        ]
        mem = MemoryContents.from_tracks(tracks)
        self.assertEqual(mem.tracks_missing_origin(), [1, 2])
        self.assertEqual(mem.tracks_missing_origin([0, 2]), [2])
        mem.check_origins('Cannot do it', [0])  # Track 1 has data: no error
        with self.assertRaises(TrackOriginMissing) as ctx:
            mem.check_origins('Cannot do it')
        self.assertEqual(str(ctx.exception), "Cannot do it: track [2] 'two' has no audio data (and 1 more)")
        with self.assertRaises(TrackOriginMissing) as ctx:
            mem.check_origins('Cannot do it', [2])
        self.assertEqual(str(ctx.exception), "Cannot do it: track [3] 'three' has no audio data")
        with self.assertRaises(TrackOriginMissing):
            mem.render_track(1)
        self.assertEqual(mem.render_track(0)[1], 256)

    def test_render_missing_origin(self) -> None:
        mem = MemoryContents.from_tracks([MemoryTrackEntry(track_type=TRACK_RAW8U, start=256, size=10)])
        with self.assertRaises(TrackOriginMissing):
            mem.render()
        # Header can still be rendered
        self.assertEqual(len(mem.render_header()), HEADER_MIN_LEN)


class TestMemoryContentsParse(unittest.TestCase):

    def make_memory(self, header_size: int = HEADER_MIN_LEN) -> MemoryContents:
        mem, _ = MemoryContents().with_track(make_audio('one', 300, fill=0x11), header_size=header_size)
        mem, _ = mem.with_track(make_audio('Café', 10, fill=0x22),
                                triggers=[Trigger.from_string('FALL_B,REPEAT=X5,AUX_OUT=BLINK')])
        mem, _ = mem.with_track(make_audio('', 5000, fill=0x33), triggers=())
        return mem

    def test_header_roundtrip(self) -> None:
        for header_size in (HEADER_MIN_LEN, HEADER_MAX_LEN):
            with self.subTest(header_size=header_size):
                mem = self.make_memory(header_size)
                parsed = MemoryContents.from_header(mem.render_header())
                self.assertEqual(parsed.warnings, ())
                self.assertEqual(parsed.summary, mem.summary)
                expected_tracks = tuple(dataclasses.replace(t, origin=None) for t in mem.tracks)
                self.assertEqual(parsed.tracks, expected_tracks)

    def test_raw_roundtrip(self) -> None:
        for header_size in (HEADER_MIN_LEN, HEADER_MAX_LEN):
            with self.subTest(header_size=header_size):
                mem = self.make_memory(header_size)
                data = mem.render()
                parsed = MemoryContents.from_raw(data)
                self.assertEqual(parsed, mem)
                self.assertEqual(parsed.render(), data)

    def test_from_header_ignores_extra_data(self) -> None:
        mem = self.make_memory()
        parsed = MemoryContents.from_header(mem.render())
        self.assertEqual(parsed.warnings, ())
        self.assertEqual(len(parsed.tracks), 3)
        self.assertTrue(all(t.origin is None for t in parsed.tracks))

    def test_from_raw_truncated(self) -> None:
        mem = self.make_memory()
        data = mem.render()
        # Cut in the middle of track 2 (third track)
        parsed = MemoryContents.from_raw(data[:mem.tracks[2].start + 100])
        self.assertIsNotNone(parsed.tracks[0].origin)
        self.assertIsNotNone(parsed.tracks[1].origin)
        self.assertIsNone(parsed.tracks[2].origin)
        self.assertEqual(len(parsed.warnings), 1)
        self.assertIn('truncated', parsed.warnings[0])
        with self.assertRaises(TrackOriginMissing):
            parsed.render()

    def test_empty_device(self) -> None:
        for data in [b'', b'\xff' * 4, b'\xff' * HEADER_MAX_LEN, b'\xff' * 256 + b'\x00' * 256]:
            with self.subTest(len=len(data)):
                parsed = MemoryContents.from_header(data)
                self.assertEqual(parsed.summary, 'Empty device')
                self.assertEqual(parsed.tracks, ())
                self.assertEqual(parsed.warnings, ())
                self.assertEqual(MemoryContents.from_raw(data), parsed)

    def test_too_short(self) -> None:
        parsed = MemoryContents.from_header(b'\x53\x50')
        self.assertEqual(parsed.summary, 'Malformed data')
        self.assertEqual(parsed.warnings, ('Header is too short',))

    def test_bad_magic(self) -> None:
        parsed = MemoryContents.from_header(b'\x00' * 256)
        self.assertEqual(parsed.summary, 'Malformed data')
        self.assertIn('magic does not match', parsed.warnings[0])
        self.assertEqual(parsed.tracks, ())

    def test_checksum_mismatch(self) -> None:
        header = bytearray(self.make_memory().render_header())
        pos = header.index(b'one\x00')
        header[pos] = ord('X')
        parsed = MemoryContents.from_header(bytes(header))
        self.assertEqual(parsed.tracks[0].name, 'Xne')
        self.assertEqual(len(parsed.warnings), 1)
        self.assertIn('Checksum mismatch', parsed.warnings[0])

    def test_missing_checksum(self) -> None:
        header = self.make_memory().render_header()
        pos = header.index(b'\x00\x00') + 2  # End of title list ("" is last title)
        parsed = MemoryContents.from_header(header[:pos])
        self.assertEqual(len(parsed.tracks), 3)
        self.assertEqual(parsed.warnings, ('Missing checksum field in header',))

    def test_trigger_without_track(self) -> None:
        parsed = MemoryContents.from_header(make_header(b'\x40\x00\xff'))
        self.assertEqual(parsed.tracks, ())
        self.assertEqual(len(parsed.warnings), 1)
        self.assertIn('Ignoring trigger without preceding track', parsed.warnings[0])

    def test_unknown_record(self) -> None:
        parsed = MemoryContents.from_header(make_header(b'\x31\x0a\x01\x20\x00\xff' + b'one\x00'))
        self.assertTrue(any('Unknown record type 0x20' in w for w in parsed.warnings), parsed.warnings)
        self.assertEqual(len(parsed.tracks), 1)
        self.assertEqual(parsed.tracks[0].size, 10)

    def test_missing_titles(self) -> None:
        # Two tracks but only one title. CRC is valid, so title parser runs into checksum bytes.
        parsed = MemoryContents.from_header(
            make_header(b'\x31\x0a\x01\x31\x0a\x02\xff' + b'one\x00').rstrip(b'\xff'))
        self.assertEqual(parsed.tracks[0].name, 'one')
        self.assertTrue(parsed.warnings)

    def test_invalid_track_record(self) -> None:
        cases = {
            'start inside header': b'\x31\x0a\x00',
            'invalid compression': b'\x30\x0a\x01',
            'ADPCM unsupported': b'\x32\x0a\x01',
        }
        for desc, record in cases.items():
            with self.subTest(desc):
                # Valid first track, then invalid one
                parsed = MemoryContents.from_header(
                    make_header(b'\x31\x0a\x01' + record + b'\xff' + b'one\x00two\x00'))
                self.assertEqual(parsed.summary, 'Malformed data')
                self.assertEqual(parsed.tracks, ())
                self.assertEqual(len(parsed.warnings), 1)
                self.assertIn('Invalid TRACK record for track 1', parsed.warnings[0])

    def test_overlapping_tracks(self) -> None:
        # Two tracks at same page - reported as malformed
        parsed = MemoryContents.from_header(make_header(b'\x31\x0a\x01\x31\x0a\x01\xff' + b'a\x00b\x00'))
        self.assertEqual(parsed.summary, 'Malformed data')
        self.assertEqual(parsed.tracks, ())
        self.assertTrue(any('Tracks failed validation' in w for w in parsed.warnings), parsed.warnings)


class TestSampleFiles(unittest.TestCase):
    """Parse .sp2mem files from sample-data/ directory.

    Both files contain the same 7 one-second sine tracks, and differ only in triggers.
    """

    NAMES = ['sine:200,1', 'sine:400,1', 'sine:600,1', 'sine:800,1', 'sine:1200,1', 'sine:1600,1', 'sine:1800,1']
    TRIGGERS = {
        'example1': [
            ['POWER_UP'], ['FALL_A'], ['FALL_B'], ['FALL_C'], ['FALL_D'], ['EVENT_1'], ['EVENT_2'],
        ],
        'example2': [
            ['FALL_A,REPEAT=X2,PAUSE=S_0_5,AUX_OUT=PULSE_ONCE'],
            ['FALL_B,INTERRUPTABLE,AUX_OUT=BLINK'],
            ['FALL_C,AUX_OUT=PULSE_ONCE'],
            ['FALL_D'],
            ['EVENT_1', 'FALL_D,REPEAT=FOREVER,PAUSE=S_1_0'],
            ['EVENT_2'],
            ['EVENT_3'],
        ],
    }

    @staticmethod
    def read_sample(name: str) -> bytes:
        return (SAMPLE_DATA / f'{name}.sp2mem').read_bytes()

    def test_parse(self) -> None:
        for name, triggers in self.TRIGGERS.items():
            with self.subTest(name):
                data = self.read_sample(name)
                mem = MemoryContents.from_raw(data)
                self.assertEqual(mem.warnings, ())
                self.assertEqual(mem.summary, '7 tracks, 57KB used')
                self.assertEqual([t.name for t in mem.tracks], self.NAMES)
                self.assertEqual([t.start for t in mem.tracks], [256 + 8192 * i for i in range(7)])
                self.assertEqual([t.size for t in mem.tracks], [8000] * 7)
                self.assertEqual([[str(trig) for trig in t.triggers] for t in mem.tracks], triggers)
                self.assertEqual(mem.used_bytes(), len(data))
                for track in mem.tracks:
                    assert track.origin is not None
                    self.assertEqual(track.origin.data, data[track.start:track.start + track.size])

    def test_header_only(self) -> None:
        for name in self.TRIGGERS:
            with self.subTest(name):
                data = self.read_sample(name)
                full = MemoryContents.from_raw(data)
                header_only = MemoryContents.from_header(data)
                self.assertEqual(header_only.warnings, ())
                self.assertEqual(header_only.tracks, tuple(dataclasses.replace(t, origin=None) for t in full.tracks))

    def test_render_matches_file(self) -> None:
        for name in self.TRIGGERS:
            with self.subTest(name):
                data = self.read_sample(name)
                mem = MemoryContents.from_raw(data)
                self.assertEqual(mem.render_header(), data[:HEADER_MIN_LEN])
                self.assertEqual(mem.render(), data)
                for idx in range(len(mem.tracks)):
                    track_data, offset = mem.render_track(idx)
                    self.assertEqual(track_data, data[offset:offset + len(track_data)])

    def test_example1_to_example2(self) -> None:
        """Changing triggers in example1 produces exact copy of example2"""
        mem = MemoryContents.from_raw(self.read_sample('example1'))
        for idx, triggers in enumerate(self.TRIGGERS['example2']):
            mem, _ = mem.with_track_triggers(idx, [Trigger.from_string(t) for t in triggers])
        self.assertEqual(mem.render(), self.read_sample('example2'))

    def test_rebuild_example1(self) -> None:
        """Building memory from tracks of example1 with default triggers reproduces it exactly"""
        orig = MemoryContents.from_raw(self.read_sample('example1'))
        mem = MemoryContents()
        for track in orig.tracks:
            assert track.origin is not None
            mem, _ = mem.with_track(track.origin)
        self.assertEqual(mem, orig)


if __name__ == '__main__':
    unittest.main()
