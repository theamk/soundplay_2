Sound Player "2" (MCU-based version)

(Original version, "isd1820_v2", was using ISD1820 chip, which was quite limited. This version does not)

## Hardware

- Power connector: 2x2 headers
  - 3-5V input, 3xAA/AAA cells work great
  - There are two + and two - pins connected together, this allows chaining multiple boards
- Trigger connector
  - GND, PWR, and 4 trigger inputs (A, B, C, D)
     - A, B support active-low and active-high; C and D are active-low only
     - Trigger D blocks programming when grounded, use with momentary switches only  (or with a diode)
  - GND and PWR are connected directly to power connector, this can be used as alternate power input
  - Trigger inputs are direct logic inputs, do not supply voltages less than GND or more than PWR
  - Default trigger is active-low: connect trigger to GND, and there is a weak pull-up
    - If using in active-high, the pull-up is disabled, and you need to supply your own pull-down if applicable
- Programming connector
  - Use with stc8 progamming adapter, or with regular USB-serial
  - TODO link to stc8 progammer repo here
- TEST button
   - press to play sound tracks, one at a time, at max volume
- Volume control potentiometer

## Operation

- The device has on-board FLASH, 128KB (1 Mbit).
    - (Not implemented yet) You can solder 2nd chip to double it, device will detect this automatically
        - Use SOIC-8 3.9x4.9mm parts, such as BR24G1MFJ-5AE2 (1 Mbit) or AT24CM02-SSHD-B (2 Mbit, untested!)
- Sound stored as "sound tracks"
   - Options are 8 KHz 8-bit raw (8 KB/sec) or "VOX" compression (4 KB/sec)
   - Sorry, no better compression supported as CPU is pretty weak
   - This means total 16 or 32 sec of sound total with standard flash
- Sound tracks are never played by itself, for that you need "trigger"
   - Trigger has inputs (like trigger pin number) and outputs (track number)
   - Trigger can also specify options, like volume and priority
- There are number of tracks or triggers is limited by header size, but at least 8 of each is possible.

## License

This work is licensed under [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International License][cc-by-nc-sa].

[![CC BY-NC-SA 4.0][cc-by-nc-sa-image]][cc-by-nc-sa]
[![CC BY-NC-SA 4.0][cc-by-nc-sa-shield]][cc-by-nc-sa]

[cc-by-nc-sa]: http://creativecommons.org/licenses/by-nc-sa/4.0/
[cc-by-nc-sa-image]: https://licensebuttons.net/l/by-nc-sa/4.0/88x31.png
[cc-by-nc-sa-shield]: https://img.shields.io/badge/License-CC%20BY--NC--SA%204.0-lightgrey.svg


The code (`pcb/` and `uploader/`) is licensed under GPLv3
