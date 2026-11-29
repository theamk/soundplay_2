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
Tests for soundplay_2.connection.BoardConnection, using a fake serial port with simulated firmware.

Run from uploader/ directory with "make tests".
"""

import time
from typing import Optional
import unittest
from unittest import mock

import serial

from soundplay_2 import connection
from soundplay_2.connection import BoardConnection, BoardError
from test.fake_serial import FakeSerial


class TestBoardConnection(unittest.TestCase):

    def setUp(self) -> None:
        self.port = FakeSerial()
        self.port.mem[:4] = b'test'
        patcher = mock.patch.object(connection.serial, 'serial_for_url', return_value=self.port)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Fake port never waits, so only boot timeout is spent in real time; make it short
        patcher = mock.patch.object(connection, 'BOOT_TIMEOUT_S', 0.3)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self) -> BoardConnection:
        conn = BoardConnection(port='/dev/fake')
        conn.enter_loader()
        return conn

    def test_connect(self) -> None:
        conn = self.connect()
        assert conn.props is not None
        self.assertEqual(conn.props.eeprom_size_kb, 128)
        self.assertEqual(conn.download_data_block(size=4, offset=0), b'test')
        conn.upload(data=b'\x42' * 256, offset=256)
        self.assertEqual(self.port.mem[256:512], b'\x42' * 256)
        # Verification uses remote CRC calculation
        conn.upload(data=bytes(range(256)) * 20, offset=1024, verify=True)
        self.assertEqual(conn.download(size=5120, offset=1024, verify=True), bytes(range(256)) * 20)
        conn.close()
        self.assertTrue(self.port.closed)

    def test_progress(self) -> None:
        """Long operations log progress every 4KB (completion is logged separately)"""
        conn = self.connect()
        cases = [
            ('Uploading', lambda: conn.upload(data=b'\x42' * 10000, offset=256)),
            ('Downloading', lambda: conn.download(size=9000, offset=0)),
            ('Erasing', lambda: conn.erase(size=8448, offset=0)),
            ('Calculating CRC', lambda: conn.remote_crc_calc(size=12288, offset=0)),
        ]
        expected = {
            'Uploading': ['4096/10000 bytes (40%)', '8192/10000 bytes (81%)'],
            'Downloading': ['4096/9000 bytes (45%)', '8192/9000 bytes (91%)'],
            'Erasing': ['4096/8448 bytes (48%)', '8192/8448 bytes (96%)'],
            'Calculating CRC': ['4096/12288 bytes (33%)', '8192/12288 bytes (66%)'],
        }
        for what, action in cases:
            with self.subTest(what):
                with self.assertLogs('board', 'INFO') as logs:
                    action()
                lines = [line.split(f'{what}: ', 1)[1] for line in logs.output if f'{what}: ' in line]
                self.assertEqual(lines, expected[what])

    def test_progress_short(self) -> None:
        """Short operations (less than 4KB) do not log progress"""
        conn = self.connect()
        with self.assertLogs('board', 'INFO') as logs:
            conn.upload(data=b'\x42' * 4096, offset=256)
        self.assertEqual([line for line in logs.output if 'bytes (' in line], [])

    def test_board_off_during_command(self) -> None:
        """Board turned off after connecting: command fails quickly, without retrying forever"""
        conn = self.connect()
        self.port.power_off()
        for desc, action in [
                ('ping', conn.ping),
                ('read', lambda: conn.download_data_block(size=512, offset=0)),
                ('upload', lambda: conn.upload(data=b'\x42' * 256, offset=256)),
                ('erase', conn.erase),
                ('quit', conn.quit),
        ]:
            with self.subTest(desc):
                writes_before = self.port.writes_while_off
                with self.assertRaises(BoardError) as ctx:
                    action()
                self.assertIn('not responding', str(ctx.exception))
                # Single attempt, no recovery pings
                self.assertEqual(self.port.writes_while_off - writes_before, 1)

    def test_board_off_on_connect(self) -> None:
        """Board does not boot: enter_loader times out instead of waiting forever"""
        self.port.setDTR(1)
        # Simulate board which stays off even after DTR toggle
        with mock.patch.object(self.port, 'setDTR'):
            conn = BoardConnection(port='/dev/fake')
            t0 = time.monotonic()
            with self.assertRaises(BoardError) as ctx:
                conn.enter_loader()
        self.assertLess(time.monotonic() - t0, 2)
        self.assertIn('did not respond', str(ctx.exception))

    def test_reconnect_after_power_off(self) -> None:
        """New connection power-cycles the board, so it works again"""
        conn = self.connect()
        self.port.power_off()
        with self.assertRaises(BoardError):
            conn.ping()
        conn.close()
        self.port.closed = False  # Same fake object is "reopened"
        conn = self.connect()
        conn.ping()
        self.assertEqual(conn.download_data_block(size=4, offset=0), b'test')

    def test_bad_response_recovers(self) -> None:
        """Corrupted response raises error, but stream is resynchronized for the next command"""
        conn = self.connect()
        self.port.corrupt_next_response = True
        with self.assertRaises(BoardError) as ctx:
            conn.download_data_block(size=4, offset=0)
        self.assertIn('RX-BAD-CRC', str(ctx.exception))
        self.assertEqual(conn.download_data_block(size=4, offset=0), b'test')

    def test_error_then_power_off(self) -> None:
        """Error response followed by silence: error message says board is not responding"""
        conn = self.connect()
        self.port.fail_and_power_off = True
        with self.assertRaises(BoardError) as ctx:
            conn.download_data_block(size=512, offset=0)
        message = str(ctx.exception)
        self.assertIn('Error from READ_MEM command (size 0x200, offset 0x0): FAILED (0x95)', message)
        self.assertIn('After that: Board is not responding (no answer to PING command', message)

    def test_error_response(self) -> None:
        conn = self.connect()
        with self.assertRaises(BoardError) as ctx:
            conn.send_command(0x77)
        self.assertEqual(str(ctx.exception), 'Error from 0x77 command (size 0x0, offset 0x0): UNK_COMMAND (0x0)')
        conn.ping()

    def test_serial_error(self) -> None:
        """Serial port errors (e.g. USB adapter unplugged) become BoardError"""
        conn = self.connect()
        with mock.patch.object(self.port, 'write', side_effect=serial.SerialException('device disconnected')):
            with self.assertRaises(BoardError) as ctx:
                conn.ping()
        self.assertIn('device disconnected', str(ctx.exception))
        with mock.patch.object(self.port, 'setDTR', side_effect=OSError(5, 'Input/output error')):
            with self.assertRaises(BoardError):
                BoardConnection(port='/dev/fake').enter_loader()

    def test_open_error(self) -> None:
        with mock.patch.object(connection.serial, 'serial_for_url', side_effect=serial.SerialException('no port')):
            with self.assertRaises(BoardError):
                BoardConnection(port='/dev/fake')



class TestListPorts(unittest.TestCase):

    @staticmethod
    def port(device: str, vid: Optional[int] = None, pid: Optional[int] = None) -> mock.Mock:
        return mock.Mock(device=device, vid=vid, pid=pid, description=f'desc of {device}')

    def test_order(self) -> None:
        for desc, ports, expected in [
            ('windows', [self.port('COM1'), self.port('COM10', 0x0403, 0x6001), self.port('COM9', 0x10C4, 0xEA60),
                         self.port('COM3', 0x0403, 0x6001)],
             ['COM9', 'COM3', 'COM10', 'COM1']),
            ('linux', [self.port('/dev/ttyS0'), self.port('/dev/ttyACM0', 0x2341, 0x0043),
                       self.port('/dev/ttyUSB1', 0x10C4, 0xEA60), self.port('/dev/ttyUSB0', 0x10C4, 0xEA60)],
             ['/dev/ttyUSB0', '/dev/ttyUSB1', '/dev/ttyACM0', '/dev/ttyS0']),
        ]:
            with self.subTest(desc):
                with mock.patch.object(connection.list_ports, 'comports', return_value=ports):
                    result = connection.list_serial_ports()
                self.assertEqual([device for device, _, _ in result], expected)
                self.assertEqual([is_usb for _, _, is_usb in result], [True, True, True, False])

    def test_autodetect(self) -> None:
        port = FakeSerial()
        ports = [self.port('COM1'), self.port('COM4', 0x10C4, 0xEA60)]
        with mock.patch.object(connection.list_ports, 'comports', return_value=ports), \
                mock.patch.object(connection.serial, 'serial_for_url', return_value=port) as serial_for_url:
            BoardConnection(port=None)
        self.assertEqual(serial_for_url.call_args.args[0], 'COM4')

    def test_autodetect_no_usb(self) -> None:
        """Built-in serial ports are never auto-selected"""
        with mock.patch.object(connection.list_ports, 'comports', return_value=[self.port('COM1')]):
            with self.assertRaises(BoardError) as ctx:
                BoardConnection(port=None)
        self.assertIn('Cannot find USB serial port', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
