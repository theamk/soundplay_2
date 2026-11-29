EEPROM memory layout
====================
Internally, EEPROM is organized in pages of 256 bytes each.
When erased, each page is filled with bytes with 0xFF value

The overall layout is as following:
- Header (512 or 256 bytes)
- Track 1 data, padded to multiple of 256 bytes
- Track 2 data, padded to multiple of 256 bytes 
- etc..

Logical view
------------
- EEPROM has header and data sections
- Header contains list of tracks. For each track, it defines:
    - Track offset (in data section) and length (bytes)
    - Encoding, which lets one calculate duration in seconds
    - List of "triggers" that cause this track to get played. Each is:
      - Trigger type (even which triggers it)
      - Trigger flags, grab-bag of options
    - Track title, an utf-8 string solely for user purposes

Partitioning schema
-------------------
- Header format
  - MAGIC-BYTES (0xBD325053), little-endian "SP2\xBD" [0x53, 0x50, 0x32, 0xBD]
  - List of header records
  - 0xFF
  - List of track titles, null-terminated, exactly same number as number of TRACK records
  - Checksum (CRC32 of header content from MAGIC up to end of title list; checksum field and trailing padding are excluded)
  - 0xFF padding until end
- Size can be 256 or 512 bytes, depending on start address of track 1
- Internally, there is a list of tracks and associated trigger. On the disk,
  it is a list of records. High bits of first byte of record determine the type.
- Variable-length numbers are used extensively, of VLE variety (little-endian)
  - 7-bit numbers `GFEDCBA` are stored as-is (`0b0GFE_DCBA`)
  - Additional bits are stored in LE, with bit 7 indicating continuation. 
    Example: `0bKJIH_GFEDCBA` is `0b1000_KJIH` `0b0GFE_DCBA`
- Record always starts with VLE "type", it's value determines type
  - **TRACK** (0x30-0x33) - Define a track
     - (VLE/1 byte) `0b0011_00xx` - flags, "xx" is compression type (0 = invalid, 1=RAW8U, 2=ADPCM)
     - (VLE)   - track length, in bytes
     - (VLE)   - track start offset, in units of 256 bytes (so it's never zero)
  - **TRIGGER** (0x40 - 0x7F) - Attach a trigger to the last defined track, 1 byte
     - (VLE/1 byte) `0b01xx_xxxx` - trigger event
     - (VLE)   - trigger flags
- Trigger Events (6 bits):
   - `0b0100_00xx` - specific input (A=0, B=1, C=2, D=3) going low
   - `0b0100_010x` - specific input (A=0 or B=1) going high
   - `0b0100_1000` - power-up
   - `0b0100_1xxx` - event X (1-7) emitted
   - `0b0101_dcba` - match levels on ABCD inputs *NOT IMPLEMENTED*
     - Wait for known wakeup event (either A/B/C/D going low or A/B going high or power-up or end-of-song)
     - Wait for ~10mS
     - Sample A,B,C,D - it must exactly match the trigger values
- Trigger flags (up to 32 bits):
   - bit 0 - **WHILE_ACTIVE** - stop playing if input disappears (else, momentarily input pulse plays till end) *NOT IMPLEMENTED*
   - bit 1 - **INTERRUPTABLE** - interrupt playing if a different input appears (else, keep playing until the end)
   - bit 2..3 - **REPEAT** - play track multiple times (x1/x2/x5/forever)
   - bit 4..5 - **VOLUME** - decrease volume to (0%, 12%, 25%, 50%) - shift data by 0..2 bits *NOT IMPLEMENTED*
   - bit 6..7 - **PAUSE** - wait before repeating/emitting event (none, 0.1 sec, 0.5 sec, 1 sec)
   - bit 8..9 - **AUX_OUT** - activate AUX_OUT while track is playing (off / continuous / pulse once / blink)
   - bit 14..16 - **EMIT_EVENT_X** - emit event X (1..7) after playback (including all repeats and the PAUSE after them)
     is done; 0 means do not emit anything. Interrupted playback does not emit.

Input handling during playback
------------------------------
- Inputs which have no trigger assigned (in any track) are ignored completely. For example, releasing
  a button (RAISE_x) does not interrupt the track that was started by pressing it (FALL_x),
  unless RAISE_x is assigned to some track. TEST button always counts.
- If the current trigger is **INTERRUPTABLE** and a different input appears (while playing, or during
  PAUSE between repeats), playback stops right away and the new input is handled.
- Otherwise, for **REPEAT=FOREVER**: current playback finishes, then the loop stops and the input is handled.
  If the input arrives during PAUSE between repeats, it is handled right away.
- Otherwise, the input is dropped.
- Inputs arriving after playback is done (even before the board goes to sleep) are not lost.
