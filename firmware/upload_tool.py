#!/usr/bin/env python3
import argparse
import glob
import logging
import os
import serial
import sys
import time

PORTS = [
    '/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0',
    '/dev/ttyUSB*',
    '/dev/ttyACM*'
]

BAUDRATE = 115200

BOOT_TOKEN = '[[theamk-soundplay2-v1-upload-ready]]'
UNLOCK_TOKEN = '\nUNLOCK!\n'
UNLOCK_DONE_TOKEN = '[UNLOCKED]'

def main():
    parser = argparse.ArgumentParser()

    parser.add_argument('-P', '--serial-port',
                        help='Serial port name')

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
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
    st.setDTR(1)  # Optional, Linux does this by default
    time.sleep(0.1)
    st.setDTR(0)

    logging.info('Power cycled, waiting for device to respond')

    st.timeout = 0.5
    
    while True:
        line = st.readline().decode('latin1')
        if line == '':
            continue  # timeout
        if line.strip() == BOOT_TOKEN:
            logging.info(f'Got boot token: {line!a}')
            break
        if not line.strip():
            logging.debug(f'Got empty line: {line!a}')
        else:
            logging.info(f'Ignoring unexpected pre-unlock response: {line!a}')
        
    st.write(UNLOCK_TOKEN.encode('latin1'))

    while True:
        line = st.readline().decode('latin1')
        if line == '':
            logging.error('FATAL: timed out waiting for unlock response')
            return 1
        if line.strip() == UNLOCK_DONE_TOKEN:
            logging.info(f'Unlocked configuration: {line!a}')
            break
        logging.info(f'Ignoring unexpected unlock response: {line!a}')
    
    

if __name__ == '__main__':
    sys.exit(main())

