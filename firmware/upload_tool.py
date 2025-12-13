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

BOOT_TOKEN_RE = re.compile(r'\[\[theamk-soundplay2-v1-ready ([^\]\n]+)]]\n')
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

class BoardError(Exception):
    """A custom exception class for BoardConnection class
    Will have nice, descriptive message so can be shown without stack trace.
    """

class BoardConnection:
    """A serial connection to soundplay_2 board"""
    logger = logging.getLogger('board')

    def __init__(self, port):
        """Create object, find a port and open it. If port is missing, auto-detect.
        Raises on error. Does not enter loader.
        """
        if port is None:
            # Prefer earlier entry in list; if wildcards are present, sort first alphabetically
            candidates = sum([sorted(glob.glob(x)) for x in PORTS], [])
            self.logger.debug(f'Port candidates: {candidates!a}')
            if not candidates:
                raise BoardError('cannot find serial port, and none are specified')
            port = candidates[0]
            self.logger.info(f'Selected port {port!a} (out of {len(candidates)} candidates)')

        self._st = serial.serial_for_url(port, baudrate=BAUDRATE)
        self.props = None

    def _send_command_nofail(self, command, size=0, offset=0, extra_data=None):
        """Send (command, size, offs) command to device.
        Returns (err, value) pair, where "err" is None if no error
        """
        self._st.timeout = 3

        b = struct.pack('<BBHI', 0xC7, command, size, offset)
        b += struct.pack('<H', crc16_mcrf(b))
        b_text = binascii.b2a_hex(b, sep=' ').decode()

        if extra_data:
            b += extra_data + struct.pack('<H', crc16_mcrf(extra_data))

        self.logger.debug('TX command: (%d, 0x%X, 0x%X): %s%s' % (
            command, size, offset, b_text,
            f' + {len(extra_data)} bytes of extra_data' if extra_data else ''))
        self._st.write(b)

        resp = self._st.read(6)
        resp_text = binascii.b2a_hex(resp, sep=' ').decode()
        if len(resp) < 6:
            self.logger.debug(f'RX response: timeout, {resp_text}')
            return ('RX-TIMEOUT', len(resp))

        magic, err, val, crc = struct.unpack('<BBHH', resp)
        crc_calc = crc16_mcrf(resp[:-2])
        if crc != crc_calc:
            self.logger.debug(f'RX response: bad CRC {crc_calc:04X} != {crc:04X}, {resp_text}')
            return ('RX-BAD-CRC', 0)
        if magic != 0xc8:
            self.logger.debug(f'RX response: bad magic, {resp_text}')
            return ('RX-BAD-MAGIC', 0)
        if err != 0:
            code_str = ERROR_CODES.get(err, 'ERR-%d' % err)
            self.logger.debug(f'RX response: error {code_str} (0x{err:02X}), val 0x{val:04X}')
            return (code_str, val)
        self.logger.debug(f'RX response: success, val 0x{val:04X}')
        return (None, val)


    def send_command(self, command, size=0, offset=0, extra_data=None):
        """Send command, retrying as needed, raising exception on failure
        Return response value"""
        while True:
            err, val = self._send_command_nofail(command, size=size, offset=offset, extra_data=extra_data)
            if not err:
                return val

            # TODO handle retry here. don't forget to flush buffer!

            raise Exception(
                f'Remote error from command ({command}, 0x{size:X}, 0x{offset:X}): {err} (0x{val:X})')

    def enter_loader(self):
        """Reboot device and enter programming mode.
        Sets self.props, raises on exception
        """
        logger = self.logger.getChild('unlock')

        self._st.setDTR(1)  # Optional, Linux does this by default
        time.sleep(0.1)
        self._st.setDTR(0)

        logger.info('Power cycled, waiting for device to respond')

        self._st.timeout = 0.5

        while True:
            line = self._st.readline().decode('latin1')
            if line == '':
                continue  # timeout

            if mm := BOOT_TOKEN_RE.match(line):
                logger.info(f'Got boot token: {line!a}')
                break
            if not line.strip():
                logger.debug(f'Got empty line: {line!a}')
            else:
                logger.info(f'Ignoring unexpected pre-unlock response: {line!a}')

        self._st.write(UNLOCK_TOKEN.encode('latin1'))

        while True:
            line = self._st.readline().decode('latin1')
            if line == '':
                raise BoardError('Timed out waiting for unlock response')
            if line == UNLOCK_DONE_TOKEN:
                logger.debug(f'Unlocked configuration: {line!a}')
                break
            logger.warning(f'Ignoring unexpected unlock response: {line!a}')

        # Parse "k1=v2 k2=v2" into dict
        props = dict(kv.split("=", 1) for kv in mm.group(1).split())
        # Ponvert known fields to int
        props.update(eeprom_size=int(props['eeprom_size'], 16),
                     eeprom_page=int(props['eeprom_page'], 16))
        self.logger.info(f'Device props: {props!a}')
        self.props = props

    def ensure_stream_empty(self):
        """Ensure stream is empty - should be called after any error to make sure there is no data left"""
        self._st.timeout = 0.1
        while True:
            resp = self._st.read(64)
            if not resp:
                break
            self.logger.warning('Unexpected data: ' + binascii.b2a_hex(resp, sep=' ').decode())
        self.ping()

    def ping(self):
        """Send no-op packet, get response back.
        """
        random_echo = int(time.time() * 100000) % 65536
        self.logger.debug(f'Pinging device with 0x{random_echo:04X}')
        value = self.send_command(CMD_PING, random_echo)
        if value != random_echo:
            raise Exception(f'Ping failed, sent 0x{random_echo:0x4X}, got 0x{value:04X}')

    def _download_data_block(self, size, offset):
        self.send_command(CMD_READ_MEM, size=size, offset=offset)
        # If we are here, command got ack'ed. Read data.
        resp = b''
        self._st.timeout = 1

        while len(resp) < (size + 2):
            to_read = min(2048, size + 2 - len(resp))
            block = self._st.read(to_read)
            self.logger.debug(f'download got block, {to_read=}, len={len(block)}, prev={len(resp)}')
            if not block:
                raise Exception(f'read_data response: timeout, {offset=}, {size=}, so_far={len(resp)}')
            resp += block

        crc, = struct.unpack('<H', resp[-2:])
        crc_calc = crc16_mcrf(resp[:-2])
        if crc != crc_calc:
            self.ensure_stream_empty()
            # TODO should retry here
            resp_text = '(%d)%s' % (len(resp), binascii.b2a_hex(resp[:8], sep=':').decode())
            raise Exception(f'read data bad crc: {size=}, {crc:04X}!={crc_calc:04X}, {resp_text}')
        return resp[:-2]


    def download_raw(self, *, size=None, offset=0, name=None, verify=False):
        """Download raw data from device.
        If "name" is set, write to file with that name.
        Also return the received data.
        """
        if size is None:
            size = self.props['eeprom_size'] * 1024
        fname = ('/dev/null' if name is None else
                 '(stdout)' if name == '-' else
                 name)

        self.logger.info(f'Downloading {size} bytes at offset 0x{offset:X} to {fname!a}')

        t0 = time.time()
        data = b''
        while len(data) < size:
            # Download in smaller blocks so we can get CRC checks more frequently
            data += self._download_data_block(size=min(1024, size - len(data)), offset=offset + len(data))
            # TODO print progress here
        dt = time.time() - t0
        file_crc = crc16_mcrf(data)
        data = data.rstrip(b'\xff')  # Strip empty data from end
        self.logger.info(f'Downloaded {size} bytes in {dt:.2f} sec ({size/dt:.1f}kB/sec), {len(data)} non-empty bytes')

        if verify:
            crc = self.remote_crc_calc(size=size, offset=offset)
            if file_crc != crc:
                self.logger.info(f'Calculated local CRC of downloaded data: MISMATCH, 0x{file_crc:04X} != 0x{crc:04X}')
                raise Exception('CRC mismatch after download_raw')

        if name == '-':
            sys.stdout.buffer.write(data)
        else:
            with open(fname, 'wb') as fout:
                fout.write(data)
        return data

    def download_header(self):
        """Download start of eeprom, where header is.
        Print debug info about it
        """
        self.logger.info('Checking existing EEPROM content')
        data = self._download_data_block(size=HEADER_MAX_LEN, offset=0)
        for k, v in decode_header(data).items():
            self.logger.info(f"  {k} = {v}")


    def remote_crc_calc(self, size, offset):
        """Calculate CRC of the specified region of remote flash"""
        if size < 65536:
            return self.send_command(CMD_CALC_CRC, size=size, offset=offset)
        if size & 0xFF:
            raise Exception(f'Invalid size for crc_calc: {size=}, {offset=}')

        # TODO this can time out if data is big.. Can we do it in parts?
        crc = self.send_command(CMD_CALC_CRC256, size=(size >> 8), offset=offset)

        maybe_empty = ''
        if crc == crc16_mcrf([0xff] * size):
            maybe_empty = " (IT'S EMPTY)"
        self.logger.info(f'Calculated remote CRC of (0x{offset:X}+{size}): 0x{crc:04X}{maybe_empty}')
        return crc


    def upload(self, *, data, offset=0, verify=False):
        """Upload raw stream to the device
        Raises on error.
        """
        logger = self.logger.getChild('upload')
        size = len(data)
        logger.info(f'Will upload {size} bytes at offset 0x{offset:X}')
        t0 = time.time()
        uploaded = 0
        while uploaded < size:
            # Upload in required blocks
            block_len = min(size - uploaded, self.props['eeprom_page'])
            self.send_command(CMD_WRITE_MEM, size=block_len, offset=offset + uploaded,
                              extra_data=data[uploaded:uploaded + block_len])

            uploaded += block_len
            # TODO print progress here

        dt = time.time() - t0
        logger.info(f'Uploaded {size} bytes in {dt:.2f} sec ({size/dt:.1f}kB/sec)')

        # Give EEPROM time to finish writing, in case we want to do "check" next
        # TODO: this should really be on firmware side.... perhaps special "write end" command?
        time.sleep(0.01)

        if verify:
            crc = self.remote_crc_calc(size=len(data), offset=offset)
            file_crc = crc16_mcrf(data)
            if file_crc != crc:
                logger.info(f'Calculated remote CRC of uploaded data: MISMATCH, 0x{file_crc:04X} != 0x{crc:04X}')
                raise Exception('CRC mismatch after upload')


HEADER_MAX_LEN = 256

def read_input(filename, *, size=None):
    """
    Read input filename and generate raw stream (flash contents), including partition
    table.

    @returns bytes, a flash memory contents
    """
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

def decode_header(data):
    """Given raw data (either full or initial bytes, extract and decode headers"""

    blen, bflag = struct.unpack_from("<LL", data)
    return dict(
        file1_len=blen,
        file1_seconds=(blen / 8000),
        flag=bflag
    )


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument('name', nargs='?',
                        help='Input filename')

    parser.add_argument('-P', '--serial-port',
                        help='Serial port name')
    parser.add_argument('-v', '--verbose', action='store_true')

    actgroup = parser.add_argument_group('Action').add_mutually_exclusive_group()
    actgroup.add_argument('--info', action='store_true',
                          help='Read remote info, show on screen (default if no args are given)')
    actgroup.add_argument('--download-raw', metavar='NAME',
                          help='Read remote flash contents, store as .raw file with given name')
    actgroup.add_argument('--upload', action='store_true',
                          help='Upload given file to flash (default if filename is given)')
    actgroup.add_argument('--convert-to-raw', action='store_true',
                          help='Convert input files to raw, print to stdout')
    actgroup.add_argument('--play-locally', action='store_true',
                          help='Test quality: play file on local PC')
    actgroup.add_argument('--remote-crc', action='store_true',
                          help='Calculate CRC of remote area')

    parser.add_argument('-c', '--verify', action='store_true',
                        help='After upload/download, verify flash crc32')
    parser.add_argument('--size', type=int,
                        help='Override size (default whole flash for read, input size for write)')
    parser.add_argument('--offset', type=int, default=0,
                        help='Set remote (EEPROM) offset (default 0). Does not apply to file.')
    # TODO: --restart - restart device after command (will start audio playback)

    args = parser.parse_args()
    if (args.upload or args.convert_to_raw) and not args.name:
        parser.error('Please specify filename for upload (or - for stdin)')

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        #format="%(asctime)s.%(msecs).3d [%(levelname).1s] %(name)s: %(message)s", datefmt="%T"
        format="[%(relativeCreated)5d %(levelname).1s] %(name)s: %(message)s"
    )

    want_read = (args.convert_to_raw or args.play_locally or args.upload)
    if args.info or args.download_raw:
        if args.name is not None:
            parser.error('This option does not accept filename')
    elif want_read:
        if not args.name:
            parser.error('Input filename missing')
    elif args.name:  # No options, but filename is specified
        logging.debug('No action given, but have a filename - assuming upload')
        args.upload = True
        want_read = True

    data = None
    if want_read:
        data = read_input(args.name, size=args.size)

    if args.convert_to_raw:
        sys.stdout.buffer.write(data)
        return 0

    if args.play_locally:
        cmd = 'play -t raw -r 8k -c1 -b8 -es -'.split()
        logging.info('Running: ' + shlex.join(cmd))
        result = subprocess.run(cmd, input=data)
        return result.returncode

    conn = BoardConnection(port=args.serial_port)
    conn.enter_loader()
    conn.ping()

    # Always show previous board state
    conn.download_header()

    if args.download_raw:
        conn.download_raw(
            size=args.size, offset=args.offset, name=args.download_raw, verify=args.verify)

    if args.upload:
        conn.upload(data=data, offset=args.offset, verify=args.verify)

    if args.remote_crc:
        if args.size is None:
            parser.error('--remote-crc needs --size arg')
        conn.remote_crc_calc(size=args.size, offset=args.offset)

    conn.ensure_stream_empty()
    logging.info('Done')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except BoardError as e:
        raise SystemExit(f'Fatal: {e}') from None
