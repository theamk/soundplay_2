#ifndef __PLAYBACK_H__
#define __PLAYBACK_H__

#include "fw_hal.h"

// If 1, playback is active; if 0, it's finished.
extern __data volatile uint8_t buff_enabled;
// Decremented every 40Hz timer wrap while non-zero.
extern __data volatile uint8_t pause_timer;

// Call periodically in main loop to refill buffers
void maybe_reload_buffers();

// Stop playback right away (if any)
void stop_playback();

// Select and start playback from the current hdrec position
// Return 1 on success, 0 on error
uint8_t select_track_from_hdrec_buffer();

#endif
