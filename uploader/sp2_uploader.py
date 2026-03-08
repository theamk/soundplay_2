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

#from typing import Optional
import argparse
import logging
import sys

# Skip __pycache__ dir, our files are small
sys.dont_write_bytecode = True
from sp2_connection import BoardConnection, BoardError
import sp2_audio
from sp2_memory import HEADER_MAX_LEN, MemoryContents


def read_input(filenames: list[str]) -> MemoryContents:
    """
    Read input filename(s) and generate raw stream (flash contents), including partition
    table.

    @returns bytes, a flash memory contents
    """
    #logger = logging.getLogger('read_input')


    mc = MemoryContents()
    for filename in filenames:
        mc = mc.with_track(sp2_audio.read_one_file(filename))
    return mc


def download_header(conn: BoardConnection) -> None:
    """Download start of eeprom, where header is.
    Print debug info about it
    """
    logger = logging.getLogger('board')
    logger.info('Checking existing EEPROM content')
    data = conn.download_data_block(size=HEADER_MAX_LEN, offset=0)
    mc = MemoryContents.from_header(data)
    for s in mc.warnings:
        logger.info(f'| Warning: {s}')
        return
    for track in mc.tracks:
        logger.info(f'| Track {track}')


def main() -> None:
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

    want_read = (args.convert_to_raw or args.upload)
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
        sys.stdout.buffer.write(data.render())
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
        conn.upload(data=data.render(), verify=args.verify)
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
