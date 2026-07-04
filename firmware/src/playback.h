#ifndef __PLAYBACK_H__
#define __PLAYBACK_H__

#include "fw_hal.h"

// How often to print stats, units of f_sample/256 = ~31Hz
#define STAT_INTERVAL   20

// If 1, playback is active; if 0, it's finished.
extern __data volatile uint8_t buff_enabled;

// Call periodically in main loop to refill buffers
void maybe_reload_buffers();

// Select and start playback for a trigger event.
// Return 1 on success, 0 on error
uint8_t select_track_for_event(uint8_t wanted_event);

// Select and start playback from the current hdrec position
// Return 1 on success, 0 on error
uint8_t select_track_from_hdrec_buffer();

#endif
