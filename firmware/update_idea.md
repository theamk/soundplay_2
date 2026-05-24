New partitioning schema, try 1
-------------------------------
- Make # of tracks dynamic, stopping at first invalid track
- Make header dynamic-length, to allow more space for track names. At least support reading 512b, even if we still write 256
- Maybe give more bits to flags? We have 16, which may not be enough
- Maybe shorten track struct while at it? Right we have 2B(flags) + 2B(name_offset) + 4B(start) + 4B(len) = 12 bytes/track
   - Declare "start" as always 256-byte aligned, so we can drop 2 bytes (for max 16MB size)
   - "size" must be byte-precise, so will need at least 3 bytes.. but we can stick name_offset in byte 4 if we redefine it to refer to end of previous name instead
   - this makes 8B/track - or if we raise flags to 4B for flags, this makes 10 B
- Flags byte (option 1):
- Trigger sources: Bitset, any number of triggers may be set (7 bits at least)
   - Values: Power-up, A_down, B_down, C_down, D_down, A_up, B_up
       - If A_up or B_up trigger is selected on any track, disable pull-ups on that pin
   - Also maybe combined values? AB_down, BC_down - with diode in mind. Adds small (few ms) delay
   - If multiple tracks match, a random one is used (unless FOLLOW is set)
  - Extra flags (11 bits)
 - COMP[2]      - (RAW8U/VOX/reserved/reserved) compression
 - REPEAT[2]    - (once/3x/5x/forever) repeat count,
 - WHILE_ACTIVE - stop playing if input disappears (else, momentarily input pulse plays till end)
 - FOLLOW       - if multiple triggers match, this track will play _after_ others (non-FOLLOW) match
                 Ignored if only one track matches trigger
 - PRIORITY[2]  - (0,-1,1,2) what happens if another track matches trigger while this one is playing
                 this one higher priority -> intterupt currently playing one
                 this one lower or same priority -> queue/ignore trigger
 - QUEUE        - if set, and trying to play it while another track is playing, queue it
                 if unset, discard the request
                 Note: only one queue entry per track, repeated triggers won't queue
   AUX_OUT[2]   - (off/blink/pulse once/continious) What to do with AUX out while this is playing
  - "Command struct" (option 2):
 - Separate from track list, there is "command list", in format [TRIGGER, FLAGS, TRACK(s)]
- Much too complex, need to think of specific scenarios first.

New partitioning schema, try 2
-------------------------------
- Header is list of tracks, followed by list of triggers, followed by list of track names
  - Size can be 256 or 512 bytes, depending on start address of track 1
- Header contents:
  - Any number of tracks, numbered from 1 and up. Each is 8 bytes (or we could shrink down to 6, in 2/1/3 format)
    - *START* (2 bytes) - Multiple of 256-byte block, this allows up to 16MB ROM
    - *FLAGS* (2 byte) - track type + a whole bunch of reserved bits
    - *LEN* (4 bytes) - in bytes
  - Track list terminator (0xFF 0xFF) - corresponds to START of 0xFFFF
  - Any number of "triggers", each 4 bytes
    - *SOURCE* (1 byte)
      - Power-on, A_down, B_down, C_down, D_down, A_up, B_up
      - Maybe: If A_up or B_up source is selected on any trigger, disable pull-ups on that pin
      - Also maybe combined values? AB_down, BC_down - with diode in mind. Adds small (few ms) delay when set.  -
      - NOTE: If multiple tracks match, a random one is used (unless FOLLOW is set)
    - *TRACK* (1 byte)
        - Track number to play when triggered
    - *FLAGS* (2 bytes, bit field)
        - *REPEAT[2]* - play track multiple times (once/x3/x5/forever)
        - *VOLUME[2]* - decrease volume (100%, 50%, 25%, 12%) - shift data by N bit
        - *WHILE_ACTIVE[1]* - stop playing if input disappears (else, momentarily input pulse plays till end)
  - Trigger list terminator (0xFF 0xFF) - corresponds to SOURCE and TRACK both being 0xFF
  - Followed are track titles, in UTF-8, one per track, null-terminated
    - Those can be truncated if we are low on space
  - Padded until end of header with 0xFF
- Uploader CLI:
  - Triggers have text representation ("A->T1,x3;B->T2") that can be set with command-line option
  - If that option is missing, CLI will put some default triggers

New partitioning schema, try 3
-------------------------------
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
     - (1 byte) `0b1000_00xx` - flags, "xx" is encoding type (0 = invalid, 1=RAW8U, 2=ADPCM)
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
- No-data Options
   - `0x00` - **WHILE_ACTIVE**
      - stop playing if input disappears (else, momentarily input pulse plays till end)
   - `0x04`..`0x07` **REPEAT** - play track multiple times (x2/x3/x5/forever)
   - `0x08`..`0x0B` **VOLUME** - decrease volume to (50%, 25%, 12%, 6%) - shift data by 1..4 bit
   - `0x10`..`0x13` **AUX_OUT** - activate AUX_OUT while track is playing
       - continuous / pulse once / blink fast / blink slow
