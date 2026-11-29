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
