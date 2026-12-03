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
Unit tests for soundplay_2.uploader.Uploader class, using a fake board.

Run from uploader/ directory with "make tests".
"""

from pathlib import Path
import sys
import tempfile
from typing import Any, cast
import unittest
from unittest import mock

from soundplay_2 import audio
from soundplay_2 import uploader as uploader_module
from soundplay_2.memory import MemoryContents, Trigger, TrackOriginMissing
from soundplay_2.uploader import BoardChanged, Uploader
from test.fake_board import FakeBoard

SAMPLE_DATA = Path(__file__).resolve().parents[2] / 'sample-data'
EXAMPLE1 = SAMPLE_DATA / 'example1.sp2mem'
EXAMPLE2 = SAMPLE_DATA / 'example2.sp2mem'


class TestUploader(unittest.TestCase):

    def setUp(self) -> None:
        self.board = FakeBoard()
        # Uploader expects BoardConnection; FakeBoard implements the parts it uses
        self.conn = cast(Any, self.board)
        self.uploader = Uploader()
        tmpdir = tempfile.TemporaryDirectory(prefix='sp2test-')  # pylint: disable=consider-using-with
        self.addCleanup(tmpdir.cleanup)
        self.tmp = Path(tmpdir.name)

    # validate_board

    def test_validate_never_read(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.validate_board(self.conn)
        self.uploader.read_mem(str(EXAMPLE2))  # Reading file does not count as reading the board
        self.uploader.validate_board(self.conn)

    def test_validate_same_board(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.fetch_state(self.conn)
        self.uploader.validate_board(self.conn)
        # Changing track data (not header) cannot be detected, and is not a board swap
        self.board.mem[1000] ^= 0xFF
        self.uploader.validate_board(self.conn)

    def test_validate_swapped_board(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.fetch_state(self.conn)
        for desc, contents in [('different header', EXAMPLE2.read_bytes()), ('empty', b''),
                               ('last byte of 512-byte header window differs', EXAMPLE1.read_bytes()[:511] + b'\x00')]:
            with self.subTest(desc):
                self.board.load(contents)
                with self.assertRaises(BoardChanged) as ctx:
                    self.uploader.validate_board(self.conn)
                self.assertIn('Read info', str(ctx.exception))

    def test_validate_after_own_writes(self) -> None:
        """Changes made by uploader itself are not reported as board swap"""
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.fetch_state(self.conn)

        self.uploader.set_triggers(0, (Trigger.from_string('FALL_B'),))
        self.uploader.apply_changes(self.conn, verify=False)
        self.uploader.validate_board(self.conn)

        self.uploader.full_erase(self.conn)
        self.uploader.validate_board(self.conn)

        self.uploader.read_mem(str(EXAMPLE2))
        self.uploader.mark_all_tracks_changed()
        self.uploader.apply_changes(self.conn, verify=False)
        self.uploader.validate_board(self.conn)
        self.assertEqual(bytes(self.board.mem[:len(EXAMPLE2.read_bytes())]), EXAMPLE2.read_bytes())

    def test_validate_after_swap_and_fetch(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.fetch_state(self.conn)
        self.board.load(EXAMPLE2.read_bytes())
        self.uploader.fetch_state(self.conn)
        self.uploader.validate_board(self.conn)

    # write_mem

    def test_write_mem_from_board_with_edits(self) -> None:
        """Edits to contents read from board are saved, track data is downloaded from board"""
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.fetch_state(self.conn)
        self.uploader.set_triggers(0, (Trigger.from_string('FALL_B,REPEAT=X5'),))
        self.uploader.rename_track(1, 'renamed')
        self.uploader.remove_track(2)
        self.uploader.append_file(audio.AudioFile(name='new', data=b'\x42' * 100, compression=audio.Compression.RAW8U))

        out = self.tmp / 'out.sp2mem'
        self.uploader.write_mem(str(out), self.conn)
        saved = MemoryContents.from_raw(out.read_bytes())
        self.assertEqual(saved.warnings, ())
        self.assertEqual([str(t) for t in saved.tracks[0].triggers], ['FALL_B,REPEAT=X5'])
        self.assertEqual([t.name for t in saved.tracks],
                         ['sine:200,1', 'renamed', 'sine:800,1', 'sine:1200,1', 'sine:1600,1', 'sine:1800,1', 'new'])
        orig = EXAMPLE1.read_bytes()
        for track in saved.tracks[:6]:
            assert track.origin is not None
            self.assertEqual(track.origin.data, orig[track.start:track.start + track.size], track.name)
        assert saved.tracks[6].origin is not None
        self.assertEqual(saved.tracks[6].origin.data, b'\x42' * 100)
        # Board itself is not modified
        self.assertEqual(self.board.uploads, [])

    def test_write_mem_unchanged_board(self) -> None:
        self.board.load(EXAMPLE2.read_bytes())
        self.uploader.fetch_state(self.conn)
        out = self.tmp / 'out.sp2mem'
        self.uploader.write_mem(str(out), self.conn)
        self.assertEqual(out.read_bytes(), EXAMPLE2.read_bytes())

    def test_write_mem_swapped_board(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.fetch_state(self.conn)
        self.board.load(EXAMPLE2.read_bytes())
        out = self.tmp / 'out.sp2mem'
        with self.assertRaises(BoardChanged):
            self.uploader.write_mem(str(out), self.conn)
        self.assertFalse(out.exists())

    def test_write_mem_no_connection(self) -> None:
        self.board.load(EXAMPLE1.read_bytes())
        self.uploader.fetch_state(self.conn)
        with self.assertRaises(TrackOriginMissing):
            self.uploader.write_mem(str(self.tmp / 'out.sp2mem'), None)
        # No board needed if all data is available
        self.uploader.read_mem(str(EXAMPLE2))
        self.uploader.write_mem(str(self.tmp / 'out.sp2mem'), None)
        self.assertEqual((self.tmp / 'out.sp2mem').read_bytes(), EXAMPLE2.read_bytes())


    # Triggers

    def test_add_and_replace_trigger(self) -> None:
        self.uploader.read_mem(str(EXAMPLE1))
        new = Trigger.from_string('RAISE_B,REPEAT=X2')
        self.uploader.add_trigger(1, new)
        self.assertEqual(self.uploader.memory.tracks[1].triggers, (Trigger.from_string('FALL_A'), new))
        self.uploader.replace_trigger(1, 0, Trigger.from_string('EVENT_7'))
        self.assertEqual([str(t) for t in self.uploader.memory.tracks[1].triggers], ['EVENT_7', 'RAISE_B,REPEAT=X2'])
        self.assertTrue(self.uploader.need_update)
        self.uploader.remove_trigger(1, 1)
        self.assertEqual([str(t) for t in self.uploader.memory.tracks[1].triggers], ['EVENT_7'])
        with self.assertRaises(IndexError):
            self.uploader.replace_trigger(1, 5, new)



class TestUploaderMain(unittest.TestCase):
    """Command line tool with (fake) board connected"""

    def setUp(self) -> None:
        self.board = FakeBoard()
        tmpdir = tempfile.TemporaryDirectory(prefix='sp2test-')  # pylint: disable=consider-using-with
        self.addCleanup(tmpdir.cleanup)
        self.tmp = Path(tmpdir.name)

    def run_main(self, *args: str) -> None:
        with mock.patch.object(uploader_module, 'BoardConnection', return_value=self.board), \
                mock.patch.object(sys, 'argv', ['sp2_uploader.py', '-P', '/dev/fake', *args]):
            uploader_module.main()

    def test_read_mem_uploads(self) -> None:
        """-R file with board connected writes file contents to the board"""
        self.run_main('-R', str(EXAMPLE2))
        data = EXAMPLE2.read_bytes()
        self.assertEqual(bytes(self.board.mem[:len(data)]), data)

    def test_read_mem_with_changes(self) -> None:
        self.run_main('-R', str(EXAMPLE1), '-t', '1=FALL_A,REPEAT=X2,PAUSE=S_0_5,AUX_OUT=PULSE_ONCE',
                      '-t', '2=FALL_B,INTERRUPTABLE,AUX_OUT=BLINK', '-t', '3=FALL_C,AUX_OUT=PULSE_ONCE',
                      '-t', '4=FALL_D', '-t', '5=EVENT_1', '-t', '5=FALL_D,REPEAT=FOREVER,PAUSE=S_1_0',
                      '-t', '6=EVENT_2', '-t', '7=EVENT_3')
        data = EXAMPLE2.read_bytes()
        self.assertEqual(bytes(self.board.mem[:len(data)]), data)

    def test_read_mem_append(self) -> None:
        self.run_main('-R', str(EXAMPLE1), '--append', 'sine:440,0.5')
        board = MemoryContents.from_raw(bytes(self.board.mem))
        self.assertEqual(len(board.tracks), 8)
        orig = MemoryContents.from_raw(EXAMPLE1.read_bytes())
        self.assertEqual([t.origin for t in board.tracks[:7]], [t.origin for t in orig.tracks])

    def test_read_mem_no_upload(self) -> None:
        """--dry-run and --write-mem do not touch the board"""
        self.run_main('-R', str(EXAMPLE2), '--dry-run')
        self.run_main('-R', str(EXAMPLE2), '--write-mem', str(self.tmp / 'out.sp2mem'))
        self.assertEqual(self.board.uploads, [])
        self.assertEqual((self.tmp / 'out.sp2mem').read_bytes(), EXAMPLE2.read_bytes())

    def test_read_mem_truncated(self) -> None:
        """Truncated file is not uploaded at all (instead of leaving board half-written)"""
        (self.tmp / 'trunc.sp2mem').write_bytes(EXAMPLE1.read_bytes()[:20000])
        with self.assertRaises(SystemExit) as ctx:
            self.run_main('-R', str(self.tmp / 'trunc.sp2mem'))
        self.assertIn('TrackOriginMissing', str(ctx.exception))
        self.assertEqual(self.board.uploads, [])


if __name__ == '__main__':
    unittest.main()
