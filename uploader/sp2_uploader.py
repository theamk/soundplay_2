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
#    "pyserial>=3.5",
# ]
# ///
"""
A tool to talk to soundplay_2 board, and upload sounds to it.

Main user-accessible CLI.
"""

import argparse
import binascii
import logging
import math
import os
import shlex
import struct
import subprocess
import sys

# Skip __pycache__ dir, our files are small
sys.dont_write_bytecode = True
from sp2_connection import BoardConnection, BoardError

HEADER_MAX_LEN = 256
HEADER_MAGIC = 0xBC325053 # little-endian "SP2\xBC" [0x53, 0x50, 0x32, 0xBC]
HEADER_FILE_STRUCT = struct.Struct('<HHLL')
HEADER_STRUCT = struct.Struct('<I' + str(HEADER_FILE_STRUCT.size*4) + 's')

def _read_one_file(filename):
    """Read a single input file, return "data" value (as bytes to be uploaded)"""
    logger = logging.getLogger('read_input')

    out_format = '-b8 -c1 -r8000 -eunsigned -traw -'.split()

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
    else:
        # Generic decode
        # -D decreases dynamic range, but also gets rid of the background noise
        cmd = ['sox', '-D', filename] + out_format + 'gain -n -1 highpass 10 lowpass 4000'.split()
        if logger.isEnabledFor(logging.DEBUG):
            cmd.insert(1, '-V3')
            logger.info('Running: ' + shlex.join(cmd))
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if result.returncode:
            raise Exception(
                f'Ccould not convert input file ({result.returncode}): {result.stderr.decode().strip()}')
        if result.stderr.strip():
            logger.info(f'Converter output: {result.stderr.decode().strip()}')
        data = result.stdout

    logger.info(f'Converted {filename}, got {len(data)} bytes of data, range {min(data)}..{max(data)}')
    return data

def read_input(filenames):
    """
    Read input filename(s) and generate raw stream (flash contents), including partition
    table.

    @returns bytes, a flash memory contents
    """
    #logger = logging.getLogger('read_input')

    if len(filenames) > 4:
        raise ValueError(f'Too many inputs, max 4, got {len(filenames)}')

    # Not a raw mode, build contents
    file_headers = [b'\xff' * HEADER_FILE_STRUCT.size] * 4
    name_block = b''
    data_block = b''

    for idx, filename in enumerate(filenames):
        data = _read_one_file(filename)
        # File header
        file_headers[idx] = HEADER_FILE_STRUCT.pack(
            0,  # flags: uncompressed data
            len(name_block) + HEADER_STRUCT.size, # start of filename offset
            HEADER_MAX_LEN + len(data_block), len(data))   # start and length

        # Record filename
        filename_short = os.path.basename(filename).encode('utf-8')[:64]
        name_block += (filename_short + b'\x00')

        data_block += data
        # Pad data to 256 byte block, and add another 256 bytes just in case
        data_block += b'\xff' * (256*2 - (len(data_block) % 256))


    # Pack fixed headers first
    header = HEADER_STRUCT.pack(HEADER_MAGIC,  b''.join(file_headers))
    # Next is zero-terminated filenames - ignored by firmware, for uploader too only
    header += name_block

    if len(header) > HEADER_MAX_LEN:
        raise Exception(f'Oops, header too long ({len(header)} > {HEADER_MAX_LEN}). '
                        'This could be fixed with dynamic header size, but it is not implemented yet')

    # Prepend header, left-padded to 256 bytes
    result = header.ljust(HEADER_MAX_LEN, b'\xff') + data_block
    return result


def download_header(conn: BoardConnection) -> None:
    """Download start of eeprom, where header is.
    Print debug info about it
    """
    conn.logger.info('Checking existing EEPROM content')
    data = conn.download_data_block(size=HEADER_MAX_LEN, offset=0)
    header = dict(decode_header(data))
    files = header.pop('files', {})
    for k, v in header.items():
        conn.logger.info(f"  {k} = {v}")
    for i, v in files.items():
        conn.logger.info(f"  file[{i}] = {v}")

def decode_header(data):
    """Given raw data (either full or initial bytes), extract and decode headers"""

    if data[:HEADER_MAX_LEN].rstrip(b'\xff') == b'':
        return dict(
            summary='Device empty',
            ok=False
        )
    magic, files_data = HEADER_STRUCT.unpack_from(data)
    if magic != HEADER_MAGIC:
        return dict(
            summary=f'Invalid data, magic does not match (0x{magic:08X})',
            raw_data=binascii.b2a_hex(data[:32], sep=':').decode(),
            ok=False
        )
    files = dict()
    max_size = HEADER_STRUCT.size
    for fnum in range(len(files_data)//HEADER_FILE_STRUCT.size):
        f_flag, f_name_offset, f_start, f_size = HEADER_FILE_STRUCT.unpack_from(
            files_data, fnum*HEADER_FILE_STRUCT.size)
        if f_flag == 0xFFFF and f_start == 0xFFFFFFFF: # Empty slot
            continue
        f_len_sec = f_size / 8000
        f_name = data[f_name_offset:].split(b'\x00')[0].strip(b'\xff').decode('utf-8', errors='backslashreplace')

        max_size = max(max_size, f_start + f_size)
        file_summary = f"{f_name!a} ({f_len_sec:.1f} sec)"
        if fnum != 0:
            file_summary = f'[S{fnum}] {file_summary}'
        files[fnum] = dict(summary=file_summary, name=f_name, size=f_size, start=f_start, seconds=f_len_sec,
                           flag=f_flag)

    summary = f'{max_size/1024.0:.1f}KB, ' +' + '.join(f['summary'] for f in files.values())
    if len(files) == 0:
        summary += 'No files uploaded'

    return dict(
        summary=summary,
        total_size=max_size,
        ok=True,
        files=files
    )


def play_data_locally(data):
    """Given "data", play it on local machine
    """
    # TODO: check header from hinfo
    _hinfo = decode_header(data)
    cmd = 'play -t raw -r 8k -c1 -b8 -e unsigned -'.split()
    logging.info('Running: ' + shlex.join(cmd))
    result = subprocess.run(cmd, input=data[256:], check=False)
    if result.returncode != 0:
        raise BoardError(f'Local playback failed ({result.returncode})')


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument('name', nargs='*',
                        help='Input filename')

    parser.add_argument('-P', '--serial-port',
                        help='Serial port name, default autodetect')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Show more output')

    actgroup = parser.add_argument_group('Action').add_mutually_exclusive_group()
    actgroup.add_argument('--info', action='store_true',
                          help='Read remote info, show on screen (default if no args are given)')
    actgroup.add_argument('--upload', action='store_true',
                          help='Upload given file to flash (default if filename is given)')
    actgroup.add_argument('--erase', action='store_true',
                          help='Erase entire chip')
    actgroup.add_argument('--convert-to-raw', action='store_true',
                          help='Convert input files to raw, print to stdout')
    actgroup.add_argument('--preview', action='store_true',
                          help='Test quality: play file on local PC')

    parser.add_argument('-c', '--verify', action='store_true',
                        help='After upload/download, verify flash crc32')
    parser.add_argument('-r', '--resume', '--play', action='store_true',
                        help='Quit loader after operation done, start playing sounds')

    args = parser.parse_args()
    if (args.upload or args.convert_to_raw) and not args.name:
        parser.error('Please specify filename for upload (or - for stdin)')

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        #format="%(asctime)s.%(msecs).3d [%(levelname).1s] %(name)s: %(message)s", datefmt="%T"
        format="[%(relativeCreated)5d %(levelname).1s] %(name)s: %(message)s"
    )

    want_read = (args.convert_to_raw or args.preview or args.upload)
    if args.info or args.erase:
        if args.name:
            parser.error(f'This option does not accept filename ({args.name!a})')
    elif want_read:
        if not args.name:
            parser.error('Input filename missing')
    elif args.name:  # No options, but filename is specified
        logging.debug('No action given, but have a filename - assuming upload')
        args.upload = True
        want_read = True

    data = None
    if want_read:
        data = read_input(args.name)

    if args.convert_to_raw:
        assert data
        logging.info('Generated new raw file')
        for k, v in decode_header(data).items():
            logging.info(f"  {k} = {v}")
        sys.stdout.buffer.write(data)
        return

    if args.preview:
        play_data_locally(data)
        return

    conn = BoardConnection(port=args.serial_port)
    conn.enter_loader()

    # Always show previous board state
    download_header(conn)

    if args.erase:
        conn.erase(verify=args.verify)
        download_header(conn)  # Show new header after operation

    if args.upload:
        assert data
        conn.upload(data=data, verify=args.verify)
        download_header(conn)  # Show new header after operation

    if args.resume:
        conn.quit()

    logging.info('Done')


if __name__ == '__main__':
    try:
        main()
    except BoardError as e:
        logging.error('Program failed, exiting')   # provide timestamp
        raise SystemExit(f'Fatal: {e}') from None
    except Exception as e:
        logging.error(f'Fatal unexpected error ({type(e)})')  # provide timestamp
        raise
