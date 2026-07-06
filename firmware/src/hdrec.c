#include "fw_hal.h"
#include "common.h"

#include "hdrec.h"

#define HDREC_BUF_LEN      EEPROM_PAGE
#define HDREC_MAGIC        0xBD325053ul

#define HDREC_TRACK_MIN    0x30
#define HDREC_TRACK_MAX    0x33
#define HDREC_TRIG_MIN     0x40
#define HDREC_TRIG_MAX     0x7F

// Internal parser state.
static __xdata uint8_t hdrec_buf[HDREC_BUF_LEN];
static __data uint16_t hdrec_pos = 0;
static __data uint8_t hdrec_ready = 0;

// Current trigger context produced by hdrec_next_trigger().
// 1-based track number; 0 means no TRACK record parsed yet.
uint8_t hdrec_track_num = 0;
uint32_t hdrec_track_start = 0;
uint32_t hdrec_track_len = 0;
uint8_t hdrec_track_flags = 0;
uint8_t hdrec_trig_num = 0;
uint8_t hdrec_trig_event = 0;
uint32_t hdrec_trig_flags = 0;

static uint8_t hdrec_read_u32le(uint16_t pos, uint32_t* out) {
  if ((uint16_t)(pos + 3) >= HDREC_BUF_LEN) {
    return 1;
  }
  *out =
      ((uint32_t)hdrec_buf[pos + 0]) |
      ((uint32_t)hdrec_buf[pos + 1] << 8) |
      ((uint32_t)hdrec_buf[pos + 2] << 16) |
      ((uint32_t)hdrec_buf[pos + 3] << 24);
  return 0;
}

// Decode one VLE number at hdrec_pos and advance cursor.
static uint8_t hdrec_vle_next(uint32_t* out) {
  uint8_t byte;
  uint8_t count = 0;
  uint32_t value = 0;

  while (1) {
    if (hdrec_pos >= HDREC_BUF_LEN) {
      return 1;
    }

    byte = hdrec_buf[hdrec_pos++];
    value = (value << 7) | (uint32_t)(byte & 0x7F);
    count++;

    if ((byte & 0x80) == 0) {
      *out = value;
      return 0;
    }

    // 5 bytes are enough for 32 bits, abort malformed values.
    if (count > 5) {
      return 1;
    }
  }
}

uint8_t hdrec_load_data() {
  uint8_t err;
  uint32_t magic;

  hdrec_ready = 0;
  hdrec_pos = 0;
  hdrec_track_num = 0;
  hdrec_track_start = 0;
  hdrec_track_len = 0;
  hdrec_track_flags = 0;
  hdrec_trig_num = 0;
  hdrec_trig_event = 0;
  hdrec_trig_flags = 0;

  err = EEPROM_read(0, &hdrec_buf[0], HDREC_BUF_LEN);
  if (err) {
    DEBUG_PRINTF("hdrec: EEPROM read failed: %d\n", err);
    return 0;
  }

  if (hdrec_read_u32le(0, &magic)) {
    DEBUG_PRINTF("hdrec: header too short\n");
    return 0;
  }

  if (magic != HDREC_MAGIC) {
    DEBUG_PRINTF("hdrec: bad magic 0x%llX\n", magic);
    return 0;
  }

  hdrec_ready = 1;
  hdrec_reset();
  return 1;
}

void hdrec_reset() {
  hdrec_pos = 4; // skip magic
  hdrec_track_num = 0;
  hdrec_track_start = 0;
  hdrec_track_len = 0;
  hdrec_track_flags = 0;
  hdrec_trig_num = 0;
  hdrec_trig_event = 0;
  hdrec_trig_flags = 0;
}

uint8_t hdrec_next_trigger() {
  uint32_t rec_type;
  uint32_t value0;
  uint32_t value1;

  if (!hdrec_ready) {
    return 0;
  }

  while (hdrec_pos < HDREC_BUF_LEN) {
    if (hdrec_buf[hdrec_pos] == 0xFF) {
      // End of record list.
      return 0;
    }

    if (hdrec_vle_next(&rec_type)) {
      return 0;
    }

    if (rec_type >= HDREC_TRACK_MIN && rec_type <= HDREC_TRACK_MAX) {
      // TRACK: type, len, start_in_256_blocks
      if (hdrec_vle_next(&value0) || hdrec_vle_next(&value1)) {
        return 0;
      }
      hdrec_track_num++;
      hdrec_track_flags = (uint8_t)rec_type;
      hdrec_track_len = value0;
      hdrec_track_start = value1 * EEPROM_PAGE;
      continue;
    }

    if (rec_type >= HDREC_TRIG_MIN && rec_type <= HDREC_TRIG_MAX) {
      // TRIGGER: type, flags
      if (hdrec_vle_next(&value0)) {
        return 0;
      }
      hdrec_trig_num++;
      hdrec_trig_event = (uint8_t)rec_type;
      hdrec_trig_flags = value0;
      return 1;
    }

    // Unknown record type.
    return 0;
  }

  return 0;
}

uint8_t hdrec_next_track() {
  uint32_t rec_type;
  uint32_t value0;
  uint32_t value1;

  if (!hdrec_ready) {
    return 0;
  }

  while (hdrec_pos < HDREC_BUF_LEN) {
    if (hdrec_buf[hdrec_pos] == 0xFF) {
      // End of record list.
      return 0;
    }

    if (hdrec_vle_next(&rec_type)) {
      return 0;
    }

    if (rec_type >= HDREC_TRACK_MIN && rec_type <= HDREC_TRACK_MAX) {
      // TRACK: type, len, start_in_256_blocks
      if (hdrec_vle_next(&value0) || hdrec_vle_next(&value1)) {
        return 0;
      }
      hdrec_track_num++;
      hdrec_track_flags = (uint8_t)rec_type;
      hdrec_track_len = value0;
      hdrec_track_start = value1 * EEPROM_PAGE;
      hdrec_trig_num = 0;
      hdrec_trig_event = 0;
      hdrec_trig_flags = 0;
      return 1;
    }

    if (rec_type >= HDREC_TRIG_MIN && rec_type <= HDREC_TRIG_MAX) {
      // TRIGGER: type, flags
      if (hdrec_vle_next(&value0)) {
        return 0;
      }
      continue;
    }

    // Unknown record type.
    return 0;
  }

  return 0;
}
