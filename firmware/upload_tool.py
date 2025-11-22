#!/usr/bin/env python3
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
"""
A tool to talk to soundplay_2 board, and upload sounds to it

"""

import argparse
import binascii
import glob
import logging
import os
import re
import shlex
import struct
import subprocess
import sys
import time

import serial


PORTS = [
    '/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0',
    '/dev/ttyUSB*',
    '/dev/ttyACM*'
]

BAUDRATE = 115200

BOOT_TOKEN_RE = re.compile(r'\[\[theamk-soundplay2-v1-ready eeprom_size=(0x[0-9a-f]+) eeprom_page=(0x[0-9a-f]+)]]\n')
UNLOCK_TOKEN = '\nUNLOCK!'
UNLOCK_DONE_TOKEN = '[UNLOCKED]\n'
ERROR_CODES = {
    0: 'OK',
    1: 'NO_DATA',
    2: 'RX_TIMEOUT',
    3: 'BAD_CKSUM',
    4: 'BAD_MAGIC',
    5: 'UNK_COMMAND',
    6: 'TOO_BIG',
    7: 'FAILED',
}

CMD_PING = 0
CMD_WRITE_MEM = 1
CMD_READ_MEM = 2
CMD_CALC_CRC = 3
CMD_CALC_CRC256 = 4

def crc16_mcrf(byte_list, start=0xFFFF):
    """Calculate CRC-16/MCRF4XX on https://crccalc.com/)
    Poly 0x1021, Init 0xFFFF, RefIn true, RefOut true, XorOut 0
    """
    crc16 = start
    for data in byte_list:
        data ^= crc16 & 0xff
        data = (data ^ (data << 4)) & 0xff
        crc16 = (((data << 8) | ((crc16 >> 8) & 0xff)) ^ (data >> 4) ^ (data << 3)) & 0xffff
    return crc16

assert crc16_mcrf(b'\xc8\x03\x77\xd8') == 0xd54d, '%X' % crc16_mcrf(b'\xc8\x03\x77\xd8')

def send_command_nofail(st, command, size=0, offset=0, extra_data=None):
    """Send (command, size, offs) command to device.
    Returns (err, value) pair, where "err" is None if no error
    """
    st.timeout = 3

    b = struct.pack('<BBHI', 0xC7, command, size, offset)
    b += struct.pack('<H', crc16_mcrf(b))
    b_text = binascii.b2a_hex(b, sep=' ').decode()

    if extra_data:
        b += extra_data + struct.pack('<H', crc16_mcrf(extra_data))

    logging.debug('TX command: (%d, 0x%X, 0x%X): %s%s' % (
        command, size, offset, b_text,
        f' + {len(extra_data)} bytes of extra_data' if extra_data else ''))
    st.write(b)

    resp = st.read(6)
    resp_text = binascii.b2a_hex(resp, sep=' ').decode()
    if len(resp) < 6:
        logging.debug(f'RX response: timeout, {resp_text}')
        return ('RX-TIMEOUT', len(resp))

    magic, err, val, crc = struct.unpack('<BBHH', resp)
    crc_calc = crc16_mcrf(resp[:-2])
    if crc != crc_calc:
        logging.debug(f'RX response: bad CRC {crc_calc:04X} != {crc:04X}, {resp_text}')
        return ('RX-BAD-CRC', 0)
    if magic != 0xc8:
        logging.debug(f'RX response: bad magic, {resp_text}')
        return ('RX-BAD-MAGIC', 0)
    if err != 0:
        code_str = ERROR_CODES.get(err, 'ERR-%d' % err)
        logging.debug(f'RX response: error {code_str} (0x{err:02X}), val 0x{val:04X}')
        return (code_str, val)
    logging.debug(f'RX response: success, val 0x{val:04X}')
    return (None, val)

def send_command(st, command, size=0, offset=0, extra_data=None):
    """Send command, retrying as needed, raising exception on failure
    Return response value"""
    while True:
        err, val = send_command_nofail(st, command, size=size, offset=offset, extra_data=extra_data)
        if not err:
            return val

        # TODO handle retry here. don't forget to flush buffer!

        raise Exception(
            f'Remote error from command ({command}, 0x{size:X}, 0x{offset:X}): {err} (0x{val:X})')


def cycle_and_unlock_device(st):
    logger = logging.getLogger('unlock')

    st.setDTR(1)  # Optional, Linux does this by default
    time.sleep(0.1)
    st.setDTR(0)

    logger.info('Power cycled, waiting for device to respond')

    st.timeout = 0.5

    while True:
        line = st.readline().decode('latin1')
        if line == '':
            continue  # timeout

        if mm := BOOT_TOKEN_RE.match(line):
            logger.info(f'Got boot token: {line!a}')
            break
        if not line.strip():
            logger.debug(f'Got empty line: {line!a}')
        else:
            logger.info(f'Ignoring unexpected pre-unlock response: {line!a}')

    st.write(UNLOCK_TOKEN.encode('latin1'))

    while True:
        line = st.readline().decode('latin1')
        if line == '':
            logger.error('FATAL: timed out waiting for unlock response')
            return 1
        if line == UNLOCK_DONE_TOKEN:
            logger.debug(f'Unlocked configuration: {line!a}')
            break
        logger.warning(f'Ignoring unexpected unlock response: {line!a}')

    return dict(eeprom_size=int(mm.group(1), 16), eeprom_page=int(mm.group(2), 16))


def download_data_block(st, size, offset):
    send_command(st, CMD_READ_MEM, size=size, offset=offset)
    # Command got ack'ed. Read data.

    resp = b''
    st.timeout = 1

    while len(resp) < (size + 2):
        to_read = min(2048, size + 2 - len(resp))
        block = st.read(to_read)
        logging.debug(f'download got block, {to_read=}, len={len(block)}, prev={len(resp)}')
        if not block:
            raise Exception(f'read_data response: timeout, {offset=}, {size=}, so_far={len(resp)}')
        resp += block

    crc, = struct.unpack('<H', resp[-2:])
    crc_calc = crc16_mcrf(resp[:-2])
    if crc != crc_calc:
        ensure_stream_empty(st)
        # TODO should retry here
        resp_text = '(%d)%s' % (len(resp), binascii.b2a_hex(resp[:8], sep=':').decode())
        raise Exception(f'read data bad crc: {size=}, {crc:04X}!={crc_calc:04X}, {resp_text}')
    return resp[:-2]


def do_download(st, props, size, offset, name):
    if size is None:
        size = props['eeprom_size'] * 1024
    fname = ('/dev/null' if name is None else
             '(stdout)' if name == '-' else
             name)

    logging.info(f'Downloading {size} bytes at offset 0x{offset:X} to {fname!a}')

    t0 = time.time()
    data = b''
    while len(data) < size:
        # Download in smaller blocks so we can get CRC checks more frequently
        data += download_data_block(st, size=min(1024, size - len(data)), offset=offset + len(data))
        # TODO print progress here
    dt = time.time() - t0
    data = data.rstrip(b'\xff')  # Strip empty data from end
    logging.info(f'Downloaded {size} bytes in {dt:.2f} sec ({size/dt:.1f}kB/sec), {len(data)} non-empty bytes')

    if name == '-':
        sys.stdout.buffer.write(data)
    else:
        with open(fname, 'wb') as fout:
            fout.write(data)
    return data


def remote_crc_calc(st, size, offset):
    if size < 65536:
        return send_command(st, CMD_CALC_CRC, size=size, offset=offset)
    if size & 0xFF:
        raise Exception(f'Invalid size for crc_calc: {size=}, {offset=}')
    return send_command(st, CMD_CALC_CRC256, size=(size >> 8), offset=offset)


def ensure_stream_empty(st):
    st.timeout = 0.1
    while True:
        resp = st.read(64)
        if not resp:
            break
        logging.warning('Unexpected data: ' + binascii.b2a_hex(resp, sep=' ').decode())

def do_upload(st, *, data, props, offset):
    logger = logging.getLogger('upload')
    size = len(data)
    logger.info(f'Will upload {size} bytes at offset 0x{offset:X}')
    t0 = time.time()
    uploaded = 0
    while uploaded < size:
        # Upload in required blocks
        block_len = min(size - uploaded, props['eeprom_page'])
        send_command(st, CMD_WRITE_MEM, size=block_len, offset=offset + uploaded,
                     extra_data=data[uploaded:uploaded + block_len])

        uploaded += block_len
        # TODO print progress here

    dt = time.time() - t0
    logging.info(f'Uploaded {size} bytes in {dt:.2f} sec ({size/dt:.1f}kB/sec)')

    # Give EEPROM time to finish writing, in case we want to do "check" next
    # TODO: this should really be on firmare side.... perhaps special "write end" command?
    time.sleep(0.01)


def _read_input(filename, size):
    logger = logging.getLogger('read_input')

    if filename.endswith('.raw'):
        filename = 'raw:' + filename

    if filename.startswith('raw:'):
        # Raw mode
        filename = filename[4:]
        if filename == '-':
            data = sys.stdin.buffer.read()
        else:
            with open(filename, 'rb') as fin:
                if size:
                    data = fin.read(size + 1)
                else:
                    data = fin.read()

        if (not size) or (size == len(data)):
            size = len(data)
            logger.info(f'Read raw file {filename}, len {len(data)} bytes')
        elif size > len(data):
            logger.info(f'Read raw file {filename}, got {len(data)} bytes, padded to {size} bytes with 0xFF')
            data = data.ljust(size, b'\xff')
        else:
            logger.info(f'Read raw file {filename}, truncated to {size} bytes')
            data = data[:size]

        return data

    # Not a raw mode, parse with "sox"
    cmd = ['sox', filename] + '-b 8 -c1 -r8k -t raw - gain -n -1 highpass 10 lowpass 4000'.split()
    logger.info('Running: ' + shlex.join(cmd))
    result = subprocess.run(cmd, stdout=subprocess.PIPE)
    if result.returncode:
        raise SystemExit(f'FATAL: could not convert input file ({result.returncode})')
    data = result.stdout
    logger.info(f'Converted {filename}, got {len(data)} bytes of data')
    # Prepend header, left-padded to 256 bytes to avoid eeprom page alignment problems
    data = struct.pack('<LL', len(data), 0).ljust(256, b'\xff') + data
    return data


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument('name', nargs='?',
                        help='Filename(s) to work on')

    parser.add_argument('-P', '--serial-port',
                        help='Serial port name')
    parser.add_argument('-v', '--verbose', action='store_true')

    udgroup = parser.add_mutually_exclusive_group()
    udgroup.add_argument('--download-raw', action='store_true',
                        help='Read remote flash contents, store as .raw file')
    udgroup.add_argument('-u', '--upload', action='store_true',
                         help='Upload given file to flash')
    udgroup.add_argument('--convert-to-raw', action='store_true',
                         help='Convert input files to raw, print to stdout')
    udgroup.add_argument('--play-locally', action='store_true',
                         help='Test quality: play file on local PC')

    parser.add_argument('-c', '--check', action='store_true',
                        help='Compare input data to the flash')

    parser.add_argument('--size', type=int,
                        help='Override size (default whole flash for read, input size for write)')
    parser.add_argument('--offset', type=int, default=0,
                        help='Set remote (EEPROM) offset (default 0). Does not apply to file.')


    args = parser.parse_args()
    if (args.upload or args.convert_to_raw) and not args.name:
        parser.error('Please specify filename for upload (or - for stdin)')

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        #format="%(asctime)s.%(msecs).3d [%(levelname).1s] %(name)s: %(message)s", datefmt="%T"
        format="[%(relativeCreated)5d %(levelname).1s] %(name)s: %(message)s"
    )

    data = None
    if (args.convert_to_raw or args.play_locally or args.upload):
        data = _read_input(args.name, size=args.size)

    if args.convert_to_raw:
        sys.stdout.buffer.write(data)
        return 0

    if args.play_locally:
        cmd = 'play -t raw -r 8k -c1 -b8 -es -'.split()
        logging.info('Running: ' + shlex.join(cmd))
        result = subprocess.run(cmd, input=data)
        return result.returncode

    port = args.serial_port
    if port is None:
        # Prefer earlier entry in list; if wildcards are present, sort first alphabetically
        candidates = sum([sorted(glob.glob(x)) for x in PORTS], [])
        logging.debug(f'Port candidates: {candidates!a}')
        if not candidates:
            raise SystemExit('Fatal: cannot find serial port, and none are specified')
        port = candidates[0]
        logging.info(f'Selected port {port!a} (out of {len(candidates)} candidates)')

    st = serial.serial_for_url(port, baudrate=BAUDRATE)

    props = cycle_and_unlock_device(st)
    logging.info(f'Device props: {props!a}')

    random_echo = 30053
    value = send_command(st, CMD_PING, random_echo)
    assert value == random_echo

    if args.download_raw:
        data = do_download(st, props=props,
                           size=args.size, offset=args.offset, name=args.name)

    if args.upload:
        do_upload(st, data=data, props=props, offset=args.offset)

    if args.check:
        size = args.size
        if data:
            size = len(data)
        elif size is None:
            if not args.name:
                parser.error('--check needs either --size or --name args')
            size = os.path.getsize(args.name)

        crc = remote_crc_calc(st, size=size, offset=args.offset)
        maybe_empty = ''
        if crc == crc16_mcrf([0xff] * size):
            maybe_empty = " (IT'S EMPTY)"
        logging.info(f'Calculated remote CRC of (0x{args.offset:X}+{size}): 0x{crc:04X}{maybe_empty}')

        if data:
            file_crc = crc16_mcrf(data)
            if file_crc != crc:
                logging.info(f'Calculated local CRC of {args.name!a}: MISMATCH, 0x{file_crc:04X} != 0x{crc:04X}')
                raise Exception('File CRC mismatch')
            logging.info(f'Calculated local CRC of {args.name!a}: CRC matches')

    ensure_stream_empty(st)
    logging.info('Done')
    return 0


if __name__ == '__main__':
    sys.exit(main())
