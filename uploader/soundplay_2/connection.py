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
A low-level library (and a CLI) to talk to soundplay_2 board.

This deals with raw data transfer, and does not know anything about actual meaning of
EEPRPOM bytes - see memory.py for this.

The protocol is defined in firmware/src/serial_port.c
"""

from collections.abc import Iterator
from typing import Optional, Tuple, Dict
import argparse
import binascii
import contextlib
import dataclasses
import json
import logging
import re
import struct
import sys
import time

import serial
from serial.tools import list_ports

# USB-to-serial chip used on the board: Silicon Labs CP2102
BOARD_USB_IDS = {(0x10C4, 0xEA60)}


def list_serial_ports() -> list[tuple[str, str, bool]]:
    """
    List serial ports as (device, description, is_usb), most likely board ports first:
    board's USB-to-serial chip, then other USB adapters, then built-in ports (like COM1 or /dev/ttyS0).
    Works on Linux and Windows.
    """
    def natural_key(name: str) -> list[object]:
        # So that COM10 sorts after COM9
        return [int(part) if part.isdigit() else part for part in re.split(r'(\d+)', name)]

    result = []
    for info in list_ports.comports():
        is_usb = info.vid is not None
        if (info.vid, info.pid) in BOARD_USB_IDS:
            rank = 0
        elif is_usb:
            rank = 1
        else:
            rank = 2
        result.append((rank, natural_key(info.device), info.device, info.description or '', is_usb))
    result.sort(key=lambda x: (x[0], x[1]))
    return [(device, description, is_usb) for _, _, device, description, is_usb in result]

BAUDRATE = 115200

# How long to wait for the board to boot after power cycle
BOOT_TIMEOUT_S = 3.0
# How long to wait for a command response
COMMAND_TIMEOUT_S = 3.0

BOOT_TOKEN_RE = re.compile(r'\[\[theamk-soundplay2-ready ([^\]\n]+)]]\n')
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
CMD_QUIT = 1
CMD_WRITE_MEM = 0x10
CMD_WRITE_END = 0x11
CMD_ERASE = 0x12
CMD_READ_MEM = 0x20
CMD_CALC_CRC = 0x30
CMD_CALC_CRC_INC = 0x32

CMD_NAMES = {
    CMD_PING: 'PING', CMD_QUIT: 'QUIT', CMD_WRITE_MEM: 'WRITE_MEM', CMD_WRITE_END: 'WRITE_END', CMD_ERASE: 'ERASE',
    CMD_READ_MEM: 'READ_MEM', CMD_CALC_CRC: 'CALC_CRC', CMD_CALC_CRC_INC: 'CALC_CRC_INC',
}

def crc16_mcrf(byte_list: bytes, start: int=0xFFFF) -> int:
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

@dataclasses.dataclass(frozen=True)
class BoardProps:
    """Information about attached board"""
    eeprom_size_kb: int
    eeprom_page: int
    proto_version: str
    sw_version: str
    others: Dict[str, str]


# Log progress of long operations every this many bytes
PROGRESS_INTERVAL = 4096


class _Progress:  # pylint: disable=too-few-public-methods
    """Log a line every PROGRESS_INTERVAL bytes. Completion is not logged: callers log their own summary."""

    def __init__(self, logger: logging.Logger, what: str, total: int) -> None:
        self._logger = logger
        self._what = what
        self._total = total
        self._next = PROGRESS_INTERVAL

    def update(self, done: int) -> None:
        if self._next <= done < self._total:
            self._logger.info(f'{self._what}: {done}/{self._total} bytes ({done * 100 // self._total}%)')
            self._next = (done // PROGRESS_INTERVAL + 1) * PROGRESS_INTERVAL


@contextlib.contextmanager
def _serial_errors() -> Iterator[None]:
    """Convert serial port errors (e.g. USB adapter unplugged) to BoardError"""
    try:
        yield
    except (serial.SerialException, OSError) as err:
        raise BoardError(f'Serial port error: {err}') from err


class BoardConnection:
    """A serial connection to soundplay_2 board"""
    logger = logging.getLogger('board')

    def __init__(self, port: Optional[str]):
        """Create object, find a port and open it. If port is missing, auto-detect.
        Raises on error. Does not enter loader.
        """
        if port is None:
            # Only USB adapters: built-in serial ports are never the board
            candidates = [device for device, _, is_usb in list_serial_ports() if is_usb]
            self.logger.debug(f'Port candidates: {candidates!a}')
            if not candidates:
                raise BoardError('Cannot find USB serial port (is the board connected?), and none are specified')
            port = candidates[0]
            self.logger.info(f'Selected port {port!a} (out of {len(candidates)} candidates)')

        try:
            self._st = serial.serial_for_url(port, baudrate=BAUDRATE)
        except serial.SerialException as err:
            raise BoardError(str(err)) from err
        self.props: Optional[BoardProps] = None

    def _send_command_nofail(self, command: int, size: int = 0, offset: int = 0, extra_data: Optional[bytes]=None) \
            -> Tuple[Optional[str], int]:
        """Send (command, size, offs) command to device.
        Returns (err, value) pair, where "err" is None if no error
        """
        self._st.timeout = COMMAND_TIMEOUT_S

        b = struct.pack('<BBHI', 0xC7, command, size, offset)
        b += struct.pack('<H', crc16_mcrf(b))
        b_text = binascii.b2a_hex(b, sep=' ').decode()

        if extra_data:
            b += extra_data + struct.pack('<H', crc16_mcrf(extra_data))

        self.logger.debug('TX command: (0x%X, 0x%X, 0x%X): %s%s' % (
            command, size, offset, b_text,
            f' + {len(extra_data)} bytes of extra_data' if extra_data else ''))
        with _serial_errors():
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


    def send_command(self, command: int, size: int = 0, offset: int = 0, *,
                     extra_data: Optional[bytes]=None, no_retry: bool = False) -> int:
        """Send command, raising BoardError on failure.
        Return response value"""
        err, val = self._send_command_nofail(command, size=size, offset=offset, extra_data=extra_data)
        if not err:
            return val

        cmd_name = CMD_NAMES.get(command, f'0x{command:X}')
        if err == 'RX-TIMEOUT' and val == 0:
            # Not a single byte back: board is gone (powered off, disconnected), no point in recovery.
            raise BoardError(
                f'Board is not responding (no answer to {cmd_name} command in {COMMAND_TIMEOUT_S} sec), '
                'is it connected and powered?')

        message = f'Error from {cmd_name} command (size 0x{size:X}, offset 0x{offset:X}): {err} (0x{val:X})'
        if not no_retry:
            # Flush buffer, ensure connection is in the good state for the next command.
            # TODO: retry the command itself
            try:
                self._ensure_stream_empty()
            except BoardError as recover_err:
                # E.g. board sent error while losing power; the second part is more useful to the user.
                raise BoardError(f'{message}. After that: {recover_err}') from None

        raise BoardError(message)

    def close(self) -> None:
        """Close serial port. Object cannot be used after that."""
        with contextlib.suppress(Exception):
            self._st.close()

    def enter_loader(self) -> None:
        """Reboot device and enter programming mode.
        Sets self.props, raises BoardError on failure
        """
        with _serial_errors():
            self._enter_loader()

    def _enter_loader(self) -> None:
        logger = self.logger.getChild('unlock')

        # setDTR(1) is optional, Linux does this by default on port open
        self._st.setDTR(1) # type: ignore
        time.sleep(0.1)
        self._st.setDTR(0) # type: ignore

        logger.info('Power cycled, waiting for device to respond')

        self._st.timeout = 0.5

        deadline = time.monotonic() + BOOT_TIMEOUT_S
        while True:
            line = self._st.readline().decode('latin1')
            if line == '':
                if time.monotonic() > deadline:
                    raise BoardError(
                        f'Board did not respond in {BOOT_TIMEOUT_S} sec after power cycle, '
                        'is it connected and powered?')
                continue  # timeout

            if mm := BOOT_TOKEN_RE.match(line):
                logger.debug(f'Got boot token: {line!a}')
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
        rp = dict(kv.split("=", 1) for kv in mm.group(1).split())

        # Convert props to struct
        props = BoardProps(
            eeprom_size_kb=int(rp.pop('eeprom_size_kb', '0'), 0),
            eeprom_page=int(rp.pop('eeprom_page', '0'), 0),
            proto_version=rp.pop('version', ''),
            sw_version=f"{rp.pop('git', '(no-git)')} ({rp.pop('git_ts', 'unknown-ts')})",
            others=rp,
        )
        self.logger.debug(f'Raw device props: {props!a}')

        # Make a nicer debug output
        self.logger.info("Device props: " + ", ".join([
            f"proto v{props.proto_version}",
            f"git {props.sw_version}",
            f"EEPROM {props.eeprom_size_kb} KB (page {props.eeprom_page})"
        ] + [f"{k}={v}" for k, v in props.others.items()]))

        if props.proto_version != "2":
            raise BoardError(f'Unsupported board protocol {props.proto_version} (from {props.sw_version!a}), '
                             ' please update firmware')
        self.props = props

        # Ping, just to make sure commands work.
        self.ping()


    def _ensure_stream_empty(self) -> None:
        """Ensure stream is empty - should be called after any error to make sure there is no data left"""
        self._st.timeout = 0.1
        with _serial_errors():
            for _ in range(100):
                resp = self._st.read(64)
                if not resp:
                    break
                self.logger.warning('Unexpected data: ' + binascii.b2a_hex(resp, sep=' ').decode())
            else:
                raise BoardError('Board keeps sending unexpected data')
        # Must not retry: this is called from retry path, retrying would recurse.
        self.ping(no_retry=True)

    def ping(self, *, no_retry: bool = False) -> None:
        """Send no-op packet, get response back.
        """
        random_echo = int(time.time() * 100000) % 65536
        self.logger.debug(f'Pinging device with 0x{random_echo:04X}')
        value = self.send_command(CMD_PING, random_echo, no_retry=no_retry)
        if value != random_echo:
            raise BoardError(f'Ping failed, sent 0x{random_echo:04X}, got 0x{value:04X}')

    def quit(self) -> None:
        """Quit bootloader, do normal boot (start playing sounds)"""
        self.send_command(CMD_QUIT)

    def download_data_block(self, size: int, offset: int) -> bytes:
        """Download a single data block and return it
        Produces no default-level logging
        """
        self.send_command(CMD_READ_MEM, size=size, offset=offset)
        # If we are here, command got ack'ed. Read data.
        resp = b''
        self._st.timeout = 1

        while len(resp) < (size + 2):
            to_read = min(2048, size + 2 - len(resp))
            with _serial_errors():
                block = self._st.read(to_read)
            self.logger.debug(f'download got block, {to_read=}, len={len(block)}, prev={len(resp)}')
            if not block:
                raise BoardError(f'read_data response: timeout, {offset=}, {size=}, so_far={len(resp)}')
            resp += block

        crc, = struct.unpack('<H', resp[-2:])
        crc_calc = crc16_mcrf(resp[:-2])
        if crc != crc_calc:
            try:
                self._ensure_stream_empty()
            except BoardError as recover_err:
                self.logger.warning(f'Could not recover after error: {recover_err}')
            # TODO should retry here
            resp_text = '(%d)%s' % (len(resp), binascii.b2a_hex(resp[:8], sep=':').decode())
            raise BoardError(f'read data bad crc: {size=}, {crc:04X}!={crc_calc:04X}, {resp_text}')
        return resp[:-2]


    def download(self, *, size: Optional[int] = None, offset : int = 0, verify : bool = False) -> bytes:
        """Download raw data from device at given size and offset,
        then return it.
        """
        assert self.props, 'Device not connected'
        if size is None:
            size = max(0, self.props.eeprom_size_kb * 1024 - offset)
        offset_str = ''
        if offset:
            offset_str = f' (at offset 0x{offset:X})'
        self.logger.info(f'Downloading {size} bytes{offset_str}')

        t0 = time.time()
        data = b''
        progress = _Progress(self.logger, 'Downloading', size)
        while len(data) < size:
            # Download in smaller blocks so we can get CRC checks more frequently
            data += self.download_data_block(size=min(1024, size - len(data)), offset=offset + len(data))
            progress.update(len(data))
        dt = time.time() - t0
        file_crc = crc16_mcrf(data)
        data_nonempty = data.rstrip(b'\xff')
        self.logger.info(f'Downloaded {size} bytes{offset_str} in {dt:.2f} sec ({size/1024.0/dt:.1f} KB/sec), ' +
                         f'CRC 0x{file_crc:04X}, {len(data_nonempty)} non-empty bytes')

        if verify:
            crc = self.remote_crc_calc(size=size, offset=offset)
            if file_crc != crc:
                self.logger.info(f'Calculated local CRC of downloaded data: MISMATCH, 0x{file_crc:04X} != 0x{crc:04X}')
                raise BoardError('CRC mismatch after download_raw')
        return data

    def remote_crc_calc(self, size: int, offset: int, *, expect_empty: bool=False) -> int:
        """Calculate CRC of the specified region of remote flash"""
        crc = None
        self.logger.info(f'Calculating CRC of {size} bytes at offset 0x{offset:X}')
        todo, pos = size, offset
        t0 = time.time()
        progress = _Progress(self.logger, 'Calculating CRC', size)
        while todo > 0:
            step = min(todo, 256)
            if crc is None:
                crc = self.send_command(CMD_CALC_CRC, size=step, offset=pos)
            else:
                crc = self.send_command(CMD_CALC_CRC_INC, size=step, offset=pos,
                                        extra_data=struct.pack('<H', crc))
            todo -= step
            pos += step
            progress.update(size - todo)

        if crc is None:  # Special-case zero-byte CRC
            crc = self.send_command(CMD_CALC_CRC, size=0, offset=offset)

        dt = time.time() - t0
        maybe_empty = ''
        if crc == crc16_mcrf(b'\xff' * size):
            maybe_empty = " (IT'S EMPTY)"
        self.logger.info(f'Calculated remote CRC of (0x{offset:X}+{size}) in {dt:.2f}sec '
                         f'({size/1024.0/dt:.1f} KB/sec): 0x{crc:04X}{maybe_empty}')
        if expect_empty and not maybe_empty:
            raise BoardError("Erase failed - some data remains")
        return crc


    def upload(self, *, data: bytes, offset: int = 0, verify: bool = False) -> None:
        """Upload raw stream to the device
        Raises on error.
        """
        assert self.props, 'Device not connected'
        logger = self.logger.getChild('upload')
        size = len(data)
        logger.info(f'Uploading {size} bytes at offset 0x{offset:X}')
        t0 = time.time()
        uploaded = 0
        assert (offset % self.props.eeprom_page) == 0, f'unaligned writes (at {offset}) not supported'
        progress = _Progress(logger, 'Uploading', size)
        while uploaded < size:
            # Upload in required blocks
            block_len = min(size - uploaded, self.props.eeprom_page)
            self.send_command(CMD_WRITE_MEM, size=block_len, offset=offset + uploaded,
                              extra_data=data[uploaded:uploaded + block_len])

            uploaded += block_len
            progress.update(uploaded)

        dt = time.time() - t0
        logger.info(f'Uploaded {size} bytes in {dt:.2f} sec ({size/1024.0/dt:.1f} KB/sec)')

        # Give EEPROM time to finish writing, in case there are more commands
        self.send_command(CMD_WRITE_END, size=0, offset=0)

        if verify:
            crc = self.remote_crc_calc(size=len(data), offset=offset)
            file_crc = crc16_mcrf(data)
            if file_crc != crc:
                logger.info(f'Calculated remote CRC of uploaded data: MISMATCH, 0x{file_crc:04X} != 0x{crc:04X}')
                raise BoardError('CRC mismatch after upload')

    def erase(self, *, size: Optional[int] = None, offset: int = 0, verify: bool = False) -> None:
        """Erase selected chip region (entire chip by default)"""
        assert self.props, 'Device not connected'
        if size is None:
            size = max(0, self.props.eeprom_size_kb * 1024 - offset)

        assert (offset % self.props.eeprom_page) == 0, f'unaligned erase (at {offset}) not supported'
        self.logger.info(f'Erasing {size} bytes at offset 0x{offset:X}')

        t0 = time.time()
        todo, pos = size, offset
        progress = _Progress(self.logger, 'Erasing', size)
        while todo > 0:
            step = min(todo, self.props.eeprom_page)
            self.send_command(CMD_ERASE, size=step, offset=pos)
            todo -= step
            pos += step
            progress.update(size - todo)

        # Give EEPROM time to finish writing, in case there are more commands
        self.send_command(CMD_WRITE_END, size=0, offset=0)

        dt = time.time() - t0
        self.logger.info(f'Erased {size} bytes in {dt:.2f} sec ({size/1024.0/dt:.1f} KB/sec)')

        if verify:
            self.remote_crc_calc(size=size, offset=offset, expect_empty=True)


def _read_raw(filename: str, size: Optional[int]) -> bytes:
    if filename == '-':
        data = sys.stdin.buffer.read()
    else:
        with open(filename, 'rb') as fin:
            if size is not None:
                data = fin.read(size + 1024)
            else:
                data = fin.read()

    if (not size) or (size == len(data)):
        size = len(data)
        logging.info(f'Read raw file {filename}, len {len(data)} bytes')
    elif size > len(data):
        logging.info(f'Read raw file {filename}, got {len(data)} bytes, padded to {size} bytes with 0xFF')
        data = data.ljust(size, b'\xff')
    else:
        logging.info(f'Read raw file {filename}, truncated to {size} bytes')
        data = data[:size]
    return data


def _unwrapped_main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument('-P', '--serial-port',
                        help='Serial port name, default autodetect')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Show more output')

    actgroup = parser.add_argument_group('Actions (multiple are OK)')
    actgroup.add_argument('--info', action='store_true',
                          help='Read remote info, print to stdout as JSON')
    actgroup.add_argument('--download-raw', metavar='NAME.sp2mem',
                          help='Read remote flash contents, store as .raw file with given name')
    actgroup.add_argument('--erase', action='store_true',
                          help='Erase entire chip')
    actgroup.add_argument('--upload-raw', metavar='NAME.sp2mem',
                          help='Upload given file to flash (default if filename is given)')
    actgroup.add_argument('--remote-crc', action='store_true',
                          help='Calculate CRC of remote area')

    parser.add_argument('-c', '--verify', action='store_true',
                        help='After upload/download, verify flash crc32')
    parser.add_argument('-r', '--resume', '--play', action='store_true',
                        help='Quit loader after operation done, start playing sounds')
    parser.add_argument('--size', type=int,
                        help='Override size (default whole flash for read, input size for write)')
    parser.add_argument('--offset', type=int, default=0,
                        help='Set remote (EEPROM) offset (default 0). Does not apply to file.')

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="[%(relativeCreated)5d %(levelname).1s] %(name)s: %(message)s"
    )

    conn = BoardConnection(port=args.serial_port)
    conn.enter_loader()

    if args.info:
        assert conn.props
        print(json.dumps(dataclasses.asdict(conn.props), indent=4))

    if args.download_raw:
        data = conn.download(size=args.size, offset=args.offset, verify=args.verify)
        if args.size is None and args.offset == 0:
            data = data.rstrip(b'\xff')  # Strip empty data from end

        if args.download_raw == '-':
            sys.stdout.buffer.write(data)
        else:
            logging.info(f'Writing {len(data)} bytes to {args.download_raw!a}')
            with open(args.download_raw, 'wb') as fout:
                fout.write(data)

    if args.erase:
        conn.erase(size=args.size, offset=args.offset, verify=args.verify)

    if args.upload_raw:
        data = _read_raw(args.upload_raw, size=args.size)
        conn.upload(data=data, offset=args.offset, verify=args.verify)

    if args.remote_crc:
        if args.size is None:
            parser.error('--remote-crc needs --size arg')
        crc = conn.remote_crc_calc(size=args.size, offset=args.offset)
        print(f'{crc:04X}')

    if args.resume:
        conn.quit()

    logging.info('Done')


def main() -> None:
    try:
        _unwrapped_main()
    except BoardError as e:
        logging.error('Program failed, exiting')   # provide timestamp
        raise SystemExit(f'Fatal: {e}') from None
    except Exception as e:
        logging.error(f'Fatal unexpected error ({type(e)})')  # provide timestamp
        raise
