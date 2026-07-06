#ifndef __HDREC_H__
#define __HDREC_H__

#include "fw_hal.h"

// Trigger flag bitfields (hdrec_trig_flags).
#define TRIG_FLAGS_WHILE_ACTIVE_SHIFT    0
#define TRIG_FLAGS_WHILE_ACTIVE_MASK     0x01

#define TRIG_FLAGS_INTERRUPTABLE_SHIFT   1
#define TRIG_FLAGS_INTERRUPTABLE_MASK    0x01

#define TRIG_FLAGS_REPEAT_SHIFT          2
#define TRIG_FLAGS_REPEAT_MASK           0x03

#define TRIG_FLAGS_VOLUME_SHIFT          4
#define TRIG_FLAGS_VOLUME_MASK           0x03

#define TRIG_FLAGS_PAUSE_SHIFT           6
#define TRIG_FLAGS_PAUSE_MASK            0x03

#define TRIG_FLAGS_AUX_OUT_SHIFT         8
#define TRIG_FLAGS_AUX_OUT_MASK          0x03

#define AUX_OUT_OFF             0
#define AUX_OUT_CONTINUOUS      1
#define AUX_OUT_PULSE_ONCE      2
#define AUX_OUT_BLINK           3

#define TRIG_FLAGS_EMIT_EVENT_SHIFT      14
#define TRIG_FLAGS_EMIT_EVENT_MASK       0x07

// Current trigger context produced by hdrec_next_trigger().
// hdrec_track_num is 1-based and equals 0 when no TRACK record has been seen yet.
extern uint8_t hdrec_track_num;
extern uint32_t hdrec_track_start;
extern uint32_t hdrec_track_len;
extern uint8_t hdrec_track_flags;
// 1-based index of trigger records returned by hdrec_next_trigger(); 0 means none yet.
extern uint8_t hdrec_trig_num;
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
