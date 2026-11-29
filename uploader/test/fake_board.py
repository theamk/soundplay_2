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
"""In-memory fake of soundplay_2 board, for tests."""

from typing import Optional

from soundplay_2.connection import BoardError, BoardProps


class FakeBoard:
    """In-memory replacement for BoardConnection"""

    def __init__(self, size_kb: int = 128) -> None:
        self.mem = bytearray(b'\xff' * size_kb * 1024)
        self.props = BoardProps(eeprom_size_kb=size_kb, eeprom_page=256, proto_version='2',
                                sw_version='fake', others={})
        self.uploads: list[tuple[int, int]] = []  # (offset, size)
        self.fail_upload = False
        self.enter_loader_count = 0
        self.quit_count = 0
        self.close_count = 0

    def load(self, data: bytes) -> None:
        """Replace whole board contents (e.g. to simulate swapping the board)"""
        self.mem[:] = data.ljust(len(self.mem), b'\xff')

    def enter_loader(self) -> None:
        self.enter_loader_count += 1

    def quit(self) -> None:
        self.quit_count += 1

    def close(self) -> None:
        self.close_count += 1

    def download_data_block(self, size: int, offset: int) -> bytes:
        return bytes(self.mem[offset:offset + size])

    def download(self, *, size: Optional[int] = None, offset: int = 0, verify: bool = False) -> bytes:
        del verify
        if size is None:
            size = len(self.mem) - offset
        return bytes(self.mem[offset:offset + size])

    def upload(self, *, data: bytes, offset: int = 0, verify: bool = False) -> None:
        del verify
        if self.fail_upload:
            raise BoardError('Fake upload failure')
        self.mem[offset:offset + len(data)] = data
        self.uploads.append((offset, len(data)))

    def erase(self, *, size: Optional[int] = None, offset: int = 0, verify: bool = False) -> None:
        del verify
        if size is None:
            size = len(self.mem) - offset
        self.mem[offset:offset + size] = b'\xff' * size
