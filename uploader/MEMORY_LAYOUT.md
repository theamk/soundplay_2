EEPROM memory layout
====================
Internally, EEPROM is organized in pages of 256 bytes each.
When erased, each page is filled with bytes with 0xFF value

The overall layout is as following:
- Header (512 or 256 bytes)
- Track 1 data, padded to multiple of 256 bytes
- Track 2 data, padded to multiple of 256 bytes 
- etc..

New partitioning schema
-----------------------
- Header format
  - MAGIC-BYTES
  - List of header records
  - 0xFF
  - List of track titles, null-terminated, exactly same number as number of TRACK records
  - OxFF padding until end
- Size can be 256 or 512 bytes, depending on start address of track 1
- Internally, there is a list of tracks and associated trigger. On the disk,
  it is a list of records. High bits of first byte of record determine the type.
- Record:
  - **TRACK** - Define a track, 6 bytes
     - (1 byte) `0b1000_00xx` - flags, "xx" is compression type (0 = invalid, 1=RAW8U, 2=ADPCM)
     - (3 bytes) `L2 L1 L0`   - 24-bit track length, in bytes (16MB size limit)
     - (2 bytes) `S1 S0`      - 16-bit track start offset, in units of 256 bytes (never zero)
  - **TRIGGER** - Attach a trigger to the last defined track, 1 byte
     - (1 byte) `0b11xx_xxxx` - trigger type, xx is trigger event
  - **OPT0** - Attach a "short" option to the last trigger (no payload)
     - (1 byte) `0b00xx_xxxx` - option number (0x00..0x3F)
  - **OPT1** - Atach a longer option to the last trigger (1+ bytes of payload)
     - (1 byte) `0b0100_xxxx` - option number (0x40..0x4F)
     - (1+ bytes) payload value, in VLB-128
- Trigger Events (6 bits)
   - `0b1100_00xx` - specific input (A=0, B=1, C=2, D=3) going low
   - `0b1100_010x` - specific input (A=0 or B=1) going high
   - `0b1100_1000` - power-up / event 0 emitted
   - `0b1110_1xxx` - event X (1-7) emitted
   - `0b1101_dcba` - match levels on ABCD inputs
     - Wait for known wakeup event (either A/B/C/D going low or A/B going high or power-up or end-of-song)
     - Wait for ~10mS
     - Sample A,B,C,D - it must exactly match the trigger values
   - `0b1110_xxxx` - track X finished playing (or use "flag"?)
- No-data Options (`0x00` - `0x3F`)
   - `0x00` - **WHILE_ACTIVE**
      - stop playing if input disappears (else, momentarily input pulse plays till end)
   - `0x01` - **PAUSE_05**
      - wait for 0.5 sec before repeating/emitting event
   - `0x10`..`0x13` **REPEAT** - play track multiple times (x2/x3/x5/forever)
   - `0x14`..`0x17` **VOLUME** - decrease volume to (50%, 25%, 12%, 6%) - shift data by 1..4 bit
   - `0x18`..`0x1B` **AUX_OUT** - activate AUX_OUT while track is playing
       - continuous / pulse once / blink fast / blink slow
   - `0x30`..`0x3f` **EMIT_EVENT_X** - emit event 0..7 after playback is done