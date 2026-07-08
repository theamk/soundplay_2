// Copyright (C) 2025 theamk
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.

// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.

// Based on Apache2-licensed sample code:
// Copyright 2021 IOsetting <iosetting(at)outlook.com>

#include "fw_hal.h"
#include "common.h"
#include "hw.h"

#include "hdrec.h"
#include "playback.h"

// Must declare all interrupts in main file
INTERRUPT(Int0_Routine, EXTI_VectInt0);
INTERRUPT(Int1_Routine, EXTI_VectInt1);
INTERRUPT(Int2_Routine, EXTI_VectInt2);
INTERRUPT(Int3_Routine, EXTI_VectInt3);
INTERRUPT(Int4_Routine, EXTI_VectInt4);
INTERRUPT(Timer0_Routine, EXTI_VectTimer0);

static uint8_t next_test_track = 1;
static uint8_t repeat_left = 0;             // additional playbacks after current one
static uint8_t current_trig_num = 0;        // 1-based trigger index for replay
static uint8_t repeat_pause_ticks = 0;      // pause before each replay, units of 40Hz ticks
static uint8_t repeat_waiting_pause = 0;

#define REPEAT_FOREVER   0xFF

static uint8_t event_from_inputs(uint8_t trig_bits) {
  if (trig_bits & (1 << 0)) { return 0x40; } // FALL_A
  if (trig_bits & (1 << 1)) { return 0x41; } // FALL_B
  if (trig_bits & (1 << 2)) { return 0x42; } // FALL_C
  if (trig_bits & (1 << 3)) { return 0x43; } // FALL_D
  if (trig_bits & (1 << 4)) { return 0x44; } // RISE_A
  if (trig_bits & (1 << 5)) { return 0x45; } // RISE_B
  return 0;
}

static void update_repeat_from_current_trigger() {
  uint8_t repeat_mode = (uint8_t)((hdrec_trig_flags >> TRIG_FLAGS_REPEAT_SHIFT) & TRIG_FLAGS_REPEAT_MASK);
  uint8_t pause_mode = (uint8_t)((hdrec_trig_flags >> TRIG_FLAGS_PAUSE_SHIFT) & TRIG_FLAGS_PAUSE_MASK);

  if (repeat_mode == 0) {
    repeat_left = 0; // x1
  } else if (repeat_mode == 1) {
    repeat_left = 1; // x2 total
  } else if (repeat_mode == 2) {
    repeat_left = 4; // x5 total
  } else {
    repeat_left = REPEAT_FOREVER; // forever
  }

  // PAUSE mode: none / 0.1s / 0.5s / 1.0s (40Hz ticks)
  if (pause_mode == 0) {
    repeat_pause_ticks = 0;
  } else if (pause_mode == 1) {
    repeat_pause_ticks = 4;
  } else if (pause_mode == 2) {
    repeat_pause_ticks = 20;
  } else {
    repeat_pause_ticks = 40;
  }

  repeat_waiting_pause = 0;
}

static void reset_repeat_state() {
  current_trig_num = 0;
  repeat_left = 0;
  repeat_pause_ticks = 0;
  repeat_waiting_pause = 0;
  pause_timer = 0;
}

static uint8_t select_track_for_trigger_num(uint8_t wanted_trig_num) {
  hdrec_reset();
  while (1) {
    if (!hdrec_next_trigger()) {
      DEBUG_PRINTF("No track found for trigger #%d\n", wanted_trig_num);
      return 0;
    }
    if (hdrec_trig_num == wanted_trig_num) {
      break;
    }
  }
  return select_track_from_hdrec_buffer();
}

static uint8_t select_track_for_event(uint8_t wanted_event) {
  hdrec_reset();
  while (1) {
    if (!hdrec_next_trigger()) {
      DEBUG_PRINTF("No track found for event 0x%X\n", wanted_event);
      reset_repeat_state();
      return 0;
    }
    if (hdrec_trig_event == wanted_event) {
      break;
    }
  }

  current_trig_num = hdrec_trig_num;
  if (!select_track_from_hdrec_buffer()) {
    reset_repeat_state();
    return 0;
  }
  update_repeat_from_current_trigger();
  return 1;
}

static uint8_t maybe_repeat_current_track() {
  if (!repeat_left || !current_trig_num) {
    return 0;
  }

  if (repeat_pause_ticks) {
    if (!repeat_waiting_pause) {
      pause_timer = repeat_pause_ticks;
      repeat_waiting_pause = 1;
      return 1;
    }
    if (pause_timer) {
      return 1;
    }
    repeat_waiting_pause = 0;
  }

  if (!select_track_for_trigger_num(current_trig_num)) {
    reset_repeat_state();
    return 0;
  }
  if (repeat_left != REPEAT_FOREVER) {
    repeat_left--;
  }
  return 1;
}

static uint8_t select_track_for_test() {
  uint8_t want = next_test_track;

  // Do not rely on parser's previous position/state.
  hdrec_reset();
  while (hdrec_next_track()) {
    if (hdrec_track_num == want) {
      break;
    }
  }

  // Reached end before requested track: wrap to the first track.
  if (hdrec_track_num != want) {
    hdrec_reset();
    if (!hdrec_next_track()) {
      DEBUG_PRINTF("No tracks available for TEST button\n");
      return 0;
    }
  }

  if (!select_track_from_hdrec_buffer()) {
    return 0;
  }
  // Test playback is track-driven, not trigger-driven: disable trigger repeat state.
  reset_repeat_state();
  next_test_track = hdrec_track_num + 1;
  return 1;
}

void main(void)
{
  //SYS_SetClock();
  GPIO_Init();
  //while (1) { LED = !LED; SYS_Delay(500); }

  UART1_Init();
  EEPROM_Init();
  EEPROM_Probe();
  if (eeprom_size_kb == 0) {
    while (1) {
      UART1_TxString("[ERROR: EEPROM INIT FAILED, NONE FOUND]\n");
      // TODO blink LED too somehow
      SYS_Delay(1000);
    }
  }

  MaybeCheckUpload();

  if (!hdrec_load_data()) {
    UART1_TxString("[HEADER LOAD FAILED]\n");
  }

  // If we are here, no need to upload.. Start playback
  PWM_Init();
  Timer0_Init();

  select_track_for_event(0x48); // POWER_UP / EVENT0

  LED = 1;

  while (1) {
    maybe_reload_buffers();

    if (buff_enabled) {
      // still playing
      continue;
    }
    if (maybe_repeat_current_track()) {
      continue;
    }

    // Clear any pending events
    trig_event = 0;
    sleep_until_trig_event();

    if (trig_event & (1 << 6)) {
      trig_event &= ~(1 << 6);
      select_track_for_test();
      continue;
    }

    uint8_t wanted_event = event_from_inputs(trig_event);
    trig_event = 0;
    if (wanted_event) {
      select_track_for_event(wanted_event);
    }
  }
}
