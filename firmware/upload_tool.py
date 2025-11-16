#!/usr/bin/env python3
import argparse
import glob
import logging
import os
import serial
import sys
import time
import re
import struct
import binascii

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
}

CMD_PING = 0
CMD_WRITE_MEM = 1
CMD_READ_MEM = 2
CMD_CALC_CRC = 3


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


def send_command_nofail(st, command, size=0, offs=0):
    """Send (command, size, offs) command to device.
    Returns (err, value) pair, where "err" is None if no error
    """
    st.timeout = 0.5

    b = struct.pack('<BBHI', 0xC7, command, size, offs)
    b += struct.pack('<H', crc16_mcrf(b))
    logging.debug('TX command: (%d, 0x%X, 0x%X): %s' % (
        command, size, offs, binascii.b2a_hex(b, sep=' ').decode()))
    st.write(b)

    resp = st.read(6)
    resp_text = binascii.b2a_hex(resp, sep=' ').decode()
    if len(resp) < 6:
        logging.debug(f'RX response: timeout, {resp_text}')
        return ('RX-TIMEOUT', resp_text)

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

def send_command(st, command, size=0, offs=0):
    """Send command, retrying as needed, raising exception on failure
    Return response value"""
    while True:
        err, val = send_command_nofail(st, command, size=size, offs=offs)
        if not err:
            return val

        # TODO handle retry here. don't forget to flush buffer!

        raise Exception(
            f'Error from sending command ({command}, 0x{size:X}, 0x{offs:X}): {err} (0x{val:X})')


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


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument('name',
                        help='Filename to work on')

    parser.add_argument('-P', '--serial-port',
                        help='Serial port name')
    parser.add_argument('-v', '--verbose', action='store_true')

    #parser.add_argument('-d', '--download', action='store_true',
    #                    help='Read remote flash contents, save to NAME.bin')
    parser.add_argument('-u', '--upload', action='store_true',
                        help='Upload given file to flash')
    parser.add_argument('-c', '--check', action='store_true',
                        help='Check given file vs flash')



    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        #format="%(asctime)s.%(msecs).3d [%(levelname).1s] %(name)s: %(message)s", datefmt="%T"
        format="[%(relativeCreated)5d %(levelname).1s] %(name)s: %(message)s"
    )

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

    st.timeout = 0.1
    while True:
        resp = st.read(64)
        if not resp:
            break
        logging.warning('Unexpected data: ' + binascii.b2a_hex(resp, sep=' ').decode())
    logging.info('Done')


if __name__ == '__main__':
    sys.exit(main())
