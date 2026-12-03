# Uploader Tests

Unit tests for the soundplay_2 uploader modules, using the standard `unittest` module.

## Running Tests

From the `uploader/` directory:

```bash
make tests
```

## Test Coverage

- **test_memory.py**: tests for `soundplay_2/memory.py`
  - VLE number encoding
  - `Trigger` parsing and formatting
  - `MemoryTrackEntry` validation
  - `MemoryContents` building, header/full-image rendering (including a hand-assembled
    header checked against MEMORY_LAYOUT.md) and parsing of valid and malformed headers
  - Parsing and re-rendering `sample-data/example*.sp2mem` files
- **test_audio.py**: tests for `soundplay_2/audio.py`: resampling quality (passband / aliasing),
  normalization, decoding of generated WAV files, error handling, playback with a null audio device
- **test_trigger_dialog.py**, **test_record_dialog.py**: trigger editing and audio recording dialogs.
  Recording uses miniaudio's "null" audio devices (silence in, nothing out), so no microphone is used.
- **test_uploader.py**, **test_connection.py**: `Uploader` class and board protocol, using fake board
  (`fake_board.py`) and fake serial port with simulated firmware (`fake_serial.py`)
- **test_uploader_cli.py**: end-to-end tests which run `sp2_uploader.py --none`
  - Re-creating `sample-data/example*.sp2mem` byte-for-byte from `sine:` sources
  - Reading, modifying triggers, appending/replacing tracks, `--dump-json`, `--download-all`
  - Error handling for invalid arguments and truncated files
- **test_gui.py**: GUI track editing (Add File / Edit / Add trigger / Remove), using a hidden
  window with mocked dialogs. Needs a display and is skipped without one; on a headless machine
  run `xvfb-run -a make tests`.

The tests need `sample-data/example1.sp2mem` and `sample-data/example2.sp2mem`. Both contain the
same 7 sine tracks; example1 uses default triggers (POWER_UP, FALL_A..FALL_D, EVENT_1, EVENT_2),
example2 is made from it with:

```bash
./sp2_uploader.py --none -R ../sample-data/example1.sp2mem \
    -t '1=FALL_A,REPEAT=X2,PAUSE=S_0_5,AUX_OUT=PULSE_ONCE' \
    -t '2=FALL_B,INTERRUPTABLE,AUX_OUT=BLINK' \
    -t '3=FALL_C,AUX_OUT=PULSE_ONCE' \
    -t '4=FALL_D' \
    -t '5=EVENT_1 FALL_D,REPEAT=FOREVER,PAUSE=S_1_0' \
    -t '6=EVENT_2' \
    -t '7=EVENT_3' \
    --write-mem ../sample-data/example2.sp2mem
```
