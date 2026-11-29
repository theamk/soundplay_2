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
Fake serial port with simulated soundplay_2 firmware, for testing BoardConnection.

Simulates the loader protocol (see firmware/src/serial_port.c) at a basic level. Reads never
block: if there is not enough data, they return what is available, as if timeout expired.
"""

import struct
from typing import Optional

from soundplay_2.connection import (
    CMD_CALC_CRC, CMD_CALC_CRC_INC, CMD_ERASE, CMD_PING, CMD_QUIT, CMD_READ_MEM, CMD_WRITE_END, CMD_WRITE_MEM, UNLOCK_DONE_TOKEN, UNLOCK_TOKEN,
    crc16_mcrf,
)

BOOT_TOKEN = b'[[theamk-soundplay2-ready version=2 eeprom_size_kb=128 eeprom_page=256 git=fake git_ts=now]]\n'


class FakeSerial:  # pylint: disable=too-many-instance-attributes
    """Replacement for serial.Serial object connected to soundplay_2 board"""

    def __init__(self, mem: Optional[bytearray] = None) -> None:
        self.mem = mem if mem is not None else bytearray(b'\xff' * 128 * 1024)
        self.timeout: Optional[float] = None
        self.powered = True
        self.unlocked = False
        self.closed = False
        self._rx = bytearray()  # Data from board to PC
        self._tx = bytearray()  # Data from PC to board, not processed yet
        # Statistics
        self.commands: list[int] = []
        self.writes_while_off = 0
        # If set, next command response will be corrupted
        self.corrupt_next_response = False
        # If set, next command gets error response, then board turns off (seen on real board when DTR is set)
        self.fail_and_power_off = False

    def power_off(self) -> None:
        """Turn board off, e.g. by another process setting DTR"""
        self.powered = False
        self.unlocked = False
        self._rx.clear()
        self._tx.clear()

    def setDTR(self, value: int) -> None:  # pylint: disable=invalid-name
        """DTR=1 turns power off, DTR=0 turns it back on (and board boots)"""
        if value:
            self.power_off()
        elif not self.powered:
            self.powered = True
            self._rx += b'\x00junk\n' + BOOT_TOKEN
        else:
            # Board was already on - still a reset
            self.unlocked = False
            self._rx += BOOT_TOKEN

    def close(self) -> None:
        self.closed = True

    def write(self, data: bytes) -> int:
        assert not self.closed, 'write to closed port'
        if not self.powered:
            self.writes_while_off += 1
            return len(data)
        if not self.unlocked:
            if data.decode('latin1') == UNLOCK_TOKEN:
                self.unlocked = True
                self._rx += UNLOCK_DONE_TOKEN.encode('latin1')
            return len(data)
        self._tx += data
        self._process()
        return len(data)

    def read(self, size: int = 1) -> bytes:
        assert not self.closed, 'read from closed port'
        data = bytes(self._rx[:size])
        del self._rx[:size]
        return data

    def readline(self) -> bytes:
        assert not self.closed, 'read from closed port'
        pos = self._rx.find(b'\n')
        end = len(self._rx) if pos < 0 else pos + 1
        data = bytes(self._rx[:end])
        del self._rx[:end]
        return data

    def _respond(self, err: int = 0, val: int = 0) -> None:
        resp = struct.pack('<BBH', 0xC8, err, val)
        resp += struct.pack('<H', crc16_mcrf(resp))
        if self.corrupt_next_response:
            self.corrupt_next_response = False
            resp = resp[:-1] + bytes([resp[-1] ^ 0xFF])
        self._rx += resp

    def _process(self) -> None:
        while len(self._tx) >= 10:
            magic, command, size, offset, crc = struct.unpack('<BBHIH', self._tx[:10])
            if magic != 0xC7 or crc != crc16_mcrf(bytes(self._tx[:8])):
                del self._tx[:10]
                self._respond(err=4)  # BAD_MAGIC
                continue
            extra_len = {CMD_WRITE_MEM: size + 2, CMD_CALC_CRC_INC: 2 + 2}.get(command, 0)
            if len(self._tx) < 10 + extra_len:
                return  # Wait for more data
            extra = bytes(self._tx[10:10 + extra_len])
            del self._tx[:10 + extra_len]
            self.commands.append(command)

            if self.fail_and_power_off:
                self._respond(err=7, val=0x95)  # FAILED
                rx = bytes(self._rx)
                self.power_off()
                self._rx += rx
                return
            if command == CMD_PING:
                self._respond(val=size)
            elif command == CMD_QUIT:
                self._respond()
                self.unlocked = False
            elif command == CMD_READ_MEM:
                self._respond()
                data = bytes(self.mem[offset:offset + size])
                self._rx += data + struct.pack('<H', crc16_mcrf(data))
            elif command == CMD_WRITE_MEM:
                self.mem[offset:offset + size] = extra[:size]
                self._respond()
            elif command == CMD_ERASE:
                self.mem[offset:offset + size] = b'\xff' * size
                self._respond()
            elif command == CMD_CALC_CRC:
                self._respond(val=crc16_mcrf(bytes(self.mem[offset:offset + size])))
            elif command == CMD_CALC_CRC_INC:
                start, = struct.unpack('<H', extra[:2])
                self._respond(val=crc16_mcrf(bytes(self.mem[offset:offset + size]), start))
            elif command == CMD_WRITE_END:
                self._respond()
            else:
                self._respond(err=5)  # UNK_COMMAND
