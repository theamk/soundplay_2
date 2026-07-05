#ifndef __HDREC_H__
#define __HDREC_H__

#include "fw_hal.h"

// Current trigger context produced by hdrec_next_trigger().
// hdrec_track_num is 1-based and equals 0 when no TRACK record has been seen yet.
extern uint8_t hdrec_track_num;
extern uint32_t hdrec_track_start;
extern uint32_t hdrec_track_len;
extern uint8_t hdrec_track_flags;
extern uint8_t hdrec_trig_event;
extern uint32_t hdrec_trig_flags;

// Read and validate header from EEPROM into internal parser buffer.
// Returns 1 on success, 0 on failure.
uint8_t hdrec_load_data();

// Reset parser position to the first record after magic.
void hdrec_reset();

// Advance parser until next TRIGGER record.
// Returns 1 when trigger is found and globals are updated, 0 on end/error.
uint8_t hdrec_next_trigger();

// Advance parser until next TRACK record.
// Updates hdrec_track_* and clears hdrec_trig_*.
// Returns 1 when track is found, 0 on end/error.
uint8_t hdrec_next_track();

#endif
