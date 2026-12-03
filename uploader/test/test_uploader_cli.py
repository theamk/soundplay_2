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
End-to-end tests: execute sp2_uploader.py tool (without a board, using --none)

Run from uploader/ directory with "make tests".
"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Optional
import unittest

from soundplay_2.memory import MemoryContents, Trigger

UPLOADER = Path(__file__).resolve().parents[1] / 'sp2_uploader.py'
SAMPLE_DATA = Path(__file__).resolve().parents[2] / 'sample-data'
EXAMPLE1 = SAMPLE_DATA / 'example1.sp2mem'
EXAMPLE2 = SAMPLE_DATA / 'example2.sp2mem'

# Sources for tracks in example files
SINE_SOURCES = ['sine:200,1', 'sine:400,1', 'sine:600,1', 'sine:800,1', 'sine:1200,1', 'sine:1600,1', 'sine:1800,1']
# Trigger args to convert example1 (default triggers) to example2
EXAMPLE2_TRIGGER_ARGS = [
    '-t', '1=FALL_A,REPEAT=X2,PAUSE=S_0_5,AUX_OUT=PULSE_ONCE',
    '-t', '2=FALL_B,INTERRUPTABLE,AUX_OUT=BLINK',
    '-t', '3=FALL_C,AUX_OUT=PULSE_ONCE',
    '-t', '4=FALL_D',
    '-t', '5=EVENT_1 FALL_D,REPEAT=FOREVER,PAUSE=S_1_0',
    '-t', '6=EVENT_2',
    '-t', '7=EVENT_3',
]


class TestUploaderCli(unittest.TestCase):

    def setUp(self) -> None:
        tmpdir = tempfile.TemporaryDirectory(prefix='sp2test-')  # pylint: disable=consider-using-with
        self.addCleanup(tmpdir.cleanup)
        self.tmp = Path(tmpdir.name)

    def run_uploader(self, *args: str, returncode: int = 0, cwd: Optional[Path] = None
                     ) -> subprocess.CompletedProcess[str]:
        """Run uploader with --none (in temp dir by default), check exit code"""
        result = subprocess.run(
            # Run with current interpreter, not via shebang: works on Windows too
            [sys.executable, str(UPLOADER), '--none', *args],
            cwd=cwd or self.tmp, capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(
            result.returncode, returncode,
            f'Unexpected exit code for {args}\n--- stdout:\n{result.stdout}\n--- stderr:\n{result.stderr}')
        return result

    def reassemble(self, dump_dir: str) -> MemoryContents:
        """Re-create memory from --download-all output, same as "cd DIR && sp2_uploader.py $(cat options.txt)" """
        # $(cat ...) splits on any whitespace, and does not process quotes
        options = (self.tmp / dump_dir / 'options.txt').read_text(encoding='utf-8').split()
        self.run_uploader(*options, '--write-mem', '../reassembled.sp2mem', cwd=self.tmp / dump_dir)
        return MemoryContents.from_raw((self.tmp / 'reassembled.sp2mem').read_bytes())

    def assert_same_except_names(self, actual: MemoryContents, expected: MemoryContents) -> None:
        def strip(mem: MemoryContents) -> list[tuple[int, int, tuple[Trigger, ...], Optional[bytes]]]:
            return [(t.start, t.size, t.triggers, t.origin.data if t.origin else None) for t in mem.tracks]
        self.assertEqual(actual.warnings, ())
        self.assertEqual(strip(actual), strip(expected))

    def assert_files_equal(self, actual: Path, expected: Path) -> None:
        # Not using assertEqual on whole contents, as diff of 57KB binary data is unreadable
        actual_data = actual.read_bytes()
        expected_data = expected.read_bytes()
        self.assertEqual(len(actual_data), len(expected_data))
        if actual_data != expected_data:
            pos = next(i for i, (a, b) in enumerate(zip(actual_data, expected_data)) if a != b)
            self.fail(f'{actual} differs from {expected} at offset {pos}')

    def test_help(self) -> None:
        result = self.run_uploader('--help')
        self.assertIn('--write-mem', result.stdout)

    def test_info_from_file(self) -> None:
        result = self.run_uploader('-R', str(EXAMPLE2))
        self.assertEqual(result.stdout, '')
        self.assertIn('Current content (initial load):', result.stderr)
        self.assertIn('| Summary: 7 tracks, 57KB used', result.stderr)
        self.assertIn(
            '| Track [5] sine:1200,1 (RAW8U, 1.00s, 7.8K, triggers: EVENT_1, FALL_D,REPEAT=FOREVER,PAUSE=S_1_0)',
            result.stderr)
        self.assertEqual(result.stderr.count('Current content'), 1)

    def test_build_example1(self) -> None:
        self.run_uploader(*SINE_SOURCES, '--write-mem', 'out.sp2mem')
        self.assert_files_equal(self.tmp / 'out.sp2mem', EXAMPLE1)

    def test_build_example2(self) -> None:
        self.run_uploader(*SINE_SOURCES, *EXAMPLE2_TRIGGER_ARGS, '--write-mem', 'out.sp2mem')
        self.assert_files_equal(self.tmp / 'out.sp2mem', EXAMPLE2)

    def test_modify_triggers(self) -> None:
        result = self.run_uploader('-R', str(EXAMPLE1), *EXAMPLE2_TRIGGER_ARGS, '--write-mem', 'out.sp2mem')
        self.assert_files_equal(self.tmp / 'out.sp2mem', EXAMPLE2)
        self.assertIn('Current content (before writing):', result.stderr)

    def test_copy_file(self) -> None:
        for example in (EXAMPLE1, EXAMPLE2):
            with self.subTest(example.name):
                self.run_uploader('-R', str(example), '--write-mem', 'out.sp2mem')
                self.assert_files_equal(self.tmp / 'out.sp2mem', example)

    def test_dump_json(self) -> None:
        result = self.run_uploader('-R', str(EXAMPLE2), '--dump-json')
        expected = MemoryContents.from_raw(EXAMPLE2.read_bytes()).debug_info()
        # JSON turns int keys into strings
        self.assertEqual(json.loads(result.stdout), json.loads(json.dumps(expected)))

    def test_download_all(self) -> None:
        self.run_uploader('-R', str(EXAMPLE2), '--download-all', 'dump')
        mem = MemoryContents.from_raw(EXAMPLE2.read_bytes())

        expected_names = [f'{i + 1}-{name.replace(":", "_").replace(",", "_")}.raw8u'
                          for i, name in enumerate(SINE_SOURCES)]
        self.assertEqual(sorted(p.name for p in (self.tmp / 'dump').iterdir()),
                         sorted(expected_names + ['header_info.json', 'options.txt']))
        for name, track in zip(expected_names, mem.tracks):
            assert track.origin is not None
            self.assertEqual((self.tmp / 'dump' / name).read_bytes(), track.origin.data, name)

        header_info = json.loads((self.tmp / 'dump' / 'header_info.json').read_text(encoding='utf-8'))
        self.assertEqual(header_info, json.loads(json.dumps(mem.debug_info())))

        options = (self.tmp / 'dump' / 'options.txt').read_text(encoding='utf-8')
        self.assertEqual(options.splitlines(), expected_names + [
            '-t 1=FALL_A,REPEAT=X2,PAUSE=S_0_5,AUX_OUT=PULSE_ONCE',
            '-t 2=FALL_B,INTERRUPTABLE,AUX_OUT=BLINK',
            '-t 3=FALL_C,AUX_OUT=PULSE_ONCE',
            '-t 4=FALL_D',
            '-t 5=EVENT_1',
            '-t 5=FALL_D,REPEAT=FOREVER,PAUSE=S_1_0',
            '-t 6=EVENT_2',
            '-t 7=EVENT_3',
        ])

    def test_download_all_reassemble(self) -> None:
        """Files from --download-all can be uploaded again with options.txt; only track names change."""
        for example in (EXAMPLE1, EXAMPLE2):
            with self.subTest(example.name):
                self.run_uploader('-R', str(example), '--download-all', 'dump')
                rebuilt = self.reassemble('dump')
                self.assertEqual([t.name for t in rebuilt.tracks],
                                 [f'{i + 1}-{name.replace(":", "_").replace(",", "_")}'
                                  for i, name in enumerate(SINE_SOURCES)])
                self.assert_same_except_names(rebuilt, MemoryContents.from_raw(example.read_bytes()))

    def test_download_all_reassemble_special_cases(self) -> None:
        """Track without triggers, non-default and numeric triggers, and track name with odd characters"""
        (self.tmp / 'my file (1).raw8u').write_bytes(b'\x80' * 1000)
        self.run_uploader('sine:300,0.5', 'my file (1).raw8u', 'sine:500,0.1',
                          '-t', '1=', '-t', '2=RAISE_B,0x10000 0x7F,0xC02', '-t', '3=FALL_A',
                          '--write-mem', 'orig.sp2mem')
        orig = MemoryContents.from_raw((self.tmp / 'orig.sp2mem').read_bytes())
        self.assertEqual([[str(t) for t in track.triggers] for track in orig.tracks],
                         [[], ['RAISE_B,EMIT_EVENT_X=EVENT_4', '0x7F,INTERRUPTABLE,0xC00'], ['FALL_A']])

        self.run_uploader('-R', 'orig.sp2mem', '--download-all', 'dump')
        self.assertIn('-t 1=\n', (self.tmp / 'dump' / 'options.txt').read_text(encoding='utf-8'))
        rebuilt = self.reassemble('dump')
        self.assertEqual([t.name for t in rebuilt.tracks], ['1-sine_300_0.5', '2-my_file_1_', '3-sine_500_0.1'])
        self.assert_same_except_names(rebuilt, orig)

    def test_download_all_truncated(self) -> None:
        data = EXAMPLE1.read_bytes()
        (self.tmp / 'trunc.sp2mem').write_bytes(data[:20000])
        result = self.run_uploader('-R', 'trunc.sp2mem', '--download-all', 'dump', returncode=1)
        self.assertIn('truncated', result.stderr)
        self.assertIn('TrackOriginMissing', result.stderr)
        self.assertFalse((self.tmp / 'dump').exists())

    def test_audio_file(self) -> None:
        """Audio file is converted to 8 kHz unsigned 8-bit (stereo 44.1 kHz WAV here)"""
        from test.test_audio import tone, write_wav  # pylint: disable=import-outside-toplevel
        write_wav(self.tmp / 'beep sound.wav', [tone(440, 44100, duration=0.75)] * 2, 44100)
        result = self.run_uploader('beep sound.wav', '--write-mem', 'out.sp2mem')
        self.assertIn("Converted 'beep sound.wav' (WAV, 44100 Hz, 0.75s)", result.stderr)
        new = MemoryContents.from_raw((self.tmp / 'out.sp2mem').read_bytes())
        self.assertEqual([(t.name, t.size) for t in new.tracks], [('beep sound.wav', 6000)])

    def test_append(self) -> None:
        self.run_uploader('-R', str(EXAMPLE1), '--append', 'sine:440,0.5', '--write-mem', 'out.sp2mem')
        orig_data = EXAMPLE1.read_bytes()
        new_data = (self.tmp / 'out.sp2mem').read_bytes()
        orig = MemoryContents.from_raw(orig_data)
        new = MemoryContents.from_raw(new_data)

        self.assertEqual(new.warnings, ())
        self.assertEqual(new.tracks[:7], orig.tracks)
        track = new.tracks[7]
        self.assertEqual((track.name, track.start, track.size), ('sine:440,0.5', len(orig_data), 4000))
        self.assertEqual([str(t) for t in track.triggers], ['EVENT_3'])
        # Existing track data is unchanged, only header is updated
        self.assertEqual(new_data[256:len(orig_data)], orig_data[256:])

    def test_replace(self) -> None:
        # Giving file names without --append replaces existing content
        self.run_uploader('-R', str(EXAMPLE1), 'sine:440,0.5', '--write-mem', 'out.sp2mem')
        new = MemoryContents.from_raw((self.tmp / 'out.sp2mem').read_bytes())
        self.assertEqual([(t.name, t.start, t.size) for t in new.tracks], [('sine:440,0.5', 256, 4000)])
        self.assertEqual([str(t) for t in new.tracks[0].triggers], ['POWER_UP'])

    def test_invalid_trigger_arg(self) -> None:
        result = self.run_uploader('-R', str(EXAMPLE1), '-t', '1=BOGUS', '--write-mem', 'out.sp2mem', returncode=2)
        self.assertIn('Could not parse --trigger value', result.stderr)
        self.assertFalse((self.tmp / 'out.sp2mem').exists())

    def test_trigger_for_missing_track(self) -> None:
        cases = {
            'existing content': ['-R', str(EXAMPLE1), '-t', '8=FALL_A'],
            'replaced content': ['-R', str(EXAMPLE1), 'sine:440', '-t', '2=FALL_A'],
            'download-all': ['-R', str(EXAMPLE1), '-t', '8=FALL_A', '--download-all', 'dump'],
        }
        for desc, args in cases.items():
            with self.subTest(desc):
                result = self.run_uploader(*args, '--write-mem', 'out.sp2mem', returncode=1)
                self.assertIn('Cannot set triggers for track', result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                self.assertFalse((self.tmp / 'out.sp2mem').exists())
                # Checked before any other action
                self.assertFalse((self.tmp / 'dump').exists())

    def test_trigger_combine(self) -> None:
        self.run_uploader('-R', str(EXAMPLE1),
                          '-t', '1=FALL_B', '-t', '1=EVENT_1,REPEAT=X2 EVENT_2',  # combined
                          '-t', '2=',  # no triggers
                          '-t', '3=', '-t', '3=FALL_A',  # empty + something is the same as something
                          '--write-mem', 'out.sp2mem')
        new = MemoryContents.from_raw((self.tmp / 'out.sp2mem').read_bytes())
        self.assertEqual([[str(t) for t in track.triggers] for track in new.tracks[:4]],
                         [['FALL_B', 'EVENT_1,REPEAT=X2', 'EVENT_2'], [], ['FALL_A'], ['FALL_C']])

    def test_trigger_for_appended_track(self) -> None:
        self.run_uploader('-R', str(EXAMPLE1), '--append', 'sine:440', '-t', '8=FALL_A,REPEAT=X5',
                          '--write-mem', 'out.sp2mem')
        new = MemoryContents.from_raw((self.tmp / 'out.sp2mem').read_bytes())
        self.assertEqual([str(t) for t in new.tracks[7].triggers], ['FALL_A,REPEAT=X5'])

    def test_dry_run(self) -> None:
        for args in [['-R', str(EXAMPLE1), *EXAMPLE2_TRIGGER_ARGS], ['-R', str(EXAMPLE1)], SINE_SOURCES]:
            with self.subTest(args=args):
                result = self.run_uploader(*args, '--dry-run', '--write-mem', 'out.sp2mem')
                self.assertIn("Not writing 'out.sp2mem' - dry-run mode", result.stderr)
                self.assertFalse((self.tmp / 'out.sp2mem').exists())

    def test_help_trigger_example(self) -> None:
        """Trigger example in --help output is valid"""
        help_text = ' '.join(self.run_uploader('--help').stdout.split())
        example = help_text.split('for example: "', 1)[1].split('"', 1)[0]
        self.assertEqual(example, '1=FALL_A,REPEAT=X2,0x10 EVENT_1')
        result = self.run_uploader('-R', str(EXAMPLE1), '-t', example, '--dump-json')
        triggers = json.loads(result.stdout)['tracks']['1']['triggers']
        self.assertEqual(triggers, ['FALL_A,REPEAT=X2,VOLUME=50PCT', 'EVENT_1'])


if __name__ == '__main__':
    unittest.main()
