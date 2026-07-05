#!/usr/bin/env -S uv run --script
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
# ]
# ///
"""
A low-level library (and a CLI) to process sounds for soundplay_2 board.

This deals with audio formats. It does not know how to talk to board,
see sp2_uploader.py for this.

The audio conversion is currenly implemented by shelling out to "sox".
This seems to be the easiest on Linux systems. It is possible to change this
in the future if needed.
"""

import argparse
import dataclasses
import enum
import logging
import math
import os
import shlex
import subprocess
import sys


class Compression(enum.Enum):
    """Audio formats supported by the board
    Lowercased version of enum names are also used as file extensions.
    The numeric values match the values in MEMORY_LAYOUT.md
    """
    # Unsigned, mono, 8 bit, 8000 Hz
    RAW8U = 1

    # Dialogic/OKI 4-bit ADPCM audio, 8000 Hz
    # Not implemented yet
    # VOX = 2

def calculate_duration_s(data_len: int, compression: Compression) -> float:
    """Given the size of data block and compression, calculate the duration of audio in seconds"""
    if compression == Compression.RAW8U        :
        return data_len / 8000.0
    assert False

@dataclasses.dataclass(frozen=True)
class AudioFile:
    """Audio file, in the board-compatible format"""

    # Original name, for reference only
    name: str
    data: bytes  # Bytes to be uploaded
    compression: Compression

    @property
    def duration_s(self) -> float:
        return calculate_duration_s(len(self.data), self.compression)

    def size_whole_kb(self) -> int:
        """Size in KB, rounded up. This can be presented to user, and won't have
        "out of space" errors due to padding"""
        return (len(self.data) + 1023) // 1024

    def __str__(self) -> str:
        return (self.name  or "(name missing)") + \
            f" ({self.compression.name}, {self.duration_s:.2f}s, {self.size_whole_kb()}K)"

    def __repr__(self) -> str:
        if len(self.data) > 8:
            data_r = f'({len(self.data)}b){self.data[:8]!a}...'
        else:
            data_r = repr(self.data)
        return f'AudioFile(name={self.name!r}, data={data_r}, compression={self.compression!r}'


class AudioError(Exception):
    """An exception raised on audio problems (bad format)"""


def read_one_file(filename: str) -> AudioFile:
    """Read a single input file, return AudioFile object"""
    logger = logging.getLogger('read_input')

    out_format = '-b8 -c1 -r8000 -eunsigned -traw -'.split()
    name = filename

    if filename.startswith('sin:') or filename.startswith('sine:'):
        # sine wave generation, format is FREQ[,duration][
        parts = filename.split(':', 1)[1].split(',')
        freq = float(parts[0])
        duration = float(parts[1]) if len(parts) >= 2 else 1.0
        # "-n" after "synth" means use full range (0..255), '-D' means do not dither (clean sine)
        #cmd = ['sox', '-D', '-n'] + out_format + ['synth', '-n', str(duration), 'sin', str(freq), 'gain', '0.001']

        # We want the full range (0..255), but it's suprisingly hard to get sox to produce it, it wants
        # to leave "headroom" and stuff. So synthesize it ourselves.
        sample_rate = 8000
        step = freq * 2 * math.pi / sample_rate
        data = bytes([int(127.5 + 128 * math.sin(step * i)) for i in range(int(duration * sample_rate))])
        logger.info(f'Generated based on {filename!a}, got {len(data)} bytes of data, range {min(data)}..{max(data)}')
        return AudioFile(name=name, data=data, compression=Compression.RAW8U)

    if filename.endswith('.raw8u'):
        # Raw data, pass as-is
        with open(filename, 'rb') as f:
            data = f.read()
        name = os.path.splitext(os.path.basename(filename))[0]  # Split trailer
        logger.info(f'Read raw file {filename!a}, got {len(data)} bytes of data, range {min(data)}..{max(data)}')
        return AudioFile(name=name, data=data, compression=Compression.RAW8U)

    # Generic decode
    # -D decreases dynamic range, but also gets rid of the background noise
    cmd = ['sox', '-D', filename] + out_format + 'gain -n -1 highpass 10 lowpass 4000'.split()
    if logger.isEnabledFor(logging.DEBUG):
        cmd.insert(1, '-V3')
    logger.debug('Running: ' + shlex.join(cmd))
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if result.returncode:
        raise AudioError(
            f'Could not convert input file ({result.returncode}): {result.stderr.decode().strip()}')
    if result.stderr.strip():
        logger.info(f'Converter output: {result.stderr.decode().strip()}')
    data = result.stdout
    name = os.path.basename(filename)

    # TODO: strip silence at the beginning/end. Either directly remove 0x80 bytes, or use "silence" filter.

    logger.info(f'Converted {filename!a}, got {len(data)} bytes of data, range {min(data)}..{max(data)}')
    return AudioFile(name=name, data=data, compression=Compression.RAW8U)


def play_data_locally(af: AudioFile) -> None:
    """Given "data", play it on local machine.

    Useful to be able to tell if the sound quality degradation is from the cheap speaker on the board,
    or from the compression algorithms.
    """
    if af.compression == Compression.RAW8U:
        cmd = 'play -t raw -r 8k -c1 -b8 -e unsigned -'.split()
    else:
        assert False
    logging.info('Running: ' + shlex.join(cmd))
    result = subprocess.run(cmd, input=af.data, check=False)
    if result.returncode != 0:
        raise AudioError(f'Local playback failed ({result.returncode})')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('name', nargs=1,
                        help='Input filename')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Show more output')

    actgroup = parser.add_argument_group('Action').add_mutually_exclusive_group()
    actgroup.add_argument('--info', action='store_true',
                          help='Parse file, show info (default)')
    actgroup.add_argument('--play', action='store_true',
                          help='Test quality: play file on local PC')
    actgroup.add_argument('--to-raw', action='store_true',
                          help='Convert to raw format, output binary on stdout')

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s.%(msecs).3d [%(levelname).1s] %(name)s: %(message)s", datefmt="%T"
    )

    af = read_one_file(args.name[0])
    logging.info(f'Read: {af}')
    logging.debug(f'Repr: {af!a}')

    if args.play:
        play_data_locally(af)

    if args.to_raw:
        sys.stdout.buffer.write(af.data)


if __name__ == '__main__':
    try:
        main()
    except AudioError as err:
        sys.exit(f'FATAL AudioError: {err}')
