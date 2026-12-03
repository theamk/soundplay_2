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

// What the current playback sequence was started by. All zero when idle, and during TEST playback.
static uint8_t current_trig_num = 0;        // 1-based trigger index, for repeats
static uint8_t current_event = 0;           // event which started playback
static uint8_t current_interruptable = 0;   // INTERRUPTABLE flag of the trigger
static uint8_t repeat_left = 0;             // additional playbacks after current one
static uint8_t repeat_pause_ticks = 0;      // pause before each replay or emit, units of 40Hz ticks
static uint8_t emit_event = 0;              // event to emit when all repeats are done (0x49..0x4F), 0=none
static uint8_t waiting_pause = 0;           // 1 while waiting for pause (before repeat or emit)
// Input received during non-interruptable FOREVER loop: current playback finishes, then this input is handled
static uint8_t deferred_input = 0;

#define REPEAT_FOREVER   0xFF
#define INPUT_TEST       0xFF  // pseudo-event for TEST button
#define EVENT_POWER_UP   0x48
#define EVENT_1          0x49

static uint8_t event_from_inputs(uint8_t trig_bits) {
  if (trig_bits & (1 << 0)) { return 0x40; } // FALL_A
  if (trig_bits & (1 << 1)) { return 0x41; } // FALL_B
  if (trig_bits & (1 << 2)) { return 0x42; } // FALL_C
  if (trig_bits & (1 << 3)) { return 0x43; } // FALL_D
  if (trig_bits & (1 << 4)) { return 0x44; } // RISE_A
  if (trig_bits & (1 << 5)) { return 0x45; } // RISE_B
  return 0;
}

// Take pending input and clear all pending input bits. Returns event, INPUT_TEST, or 0 if none.
static uint8_t take_input() {
  EA = 0;  // trig_event is set from interrupt handlers
  uint8_t bits = trig_event;
  trig_event = 0;
  EA = 1;
  if (bits & (1 << 6)) {
    return INPUT_TEST;
  }
  return event_from_inputs(bits);
}

static void reset_trigger_state() {
  current_trig_num = 0;
  current_event = 0;
  current_interruptable = 0;
  repeat_left = 0;
  repeat_pause_ticks = 0;
  emit_event = 0;
  waiting_pause = 0;
  deferred_input = 0;
  pause_timer = 0;
}

static void load_trigger_state() {
  uint8_t repeat_mode = (uint8_t)((hdrec_trig_flags >> TRIG_FLAGS_REPEAT_SHIFT) & TRIG_FLAGS_REPEAT_MASK);
  uint8_t pause_mode = (uint8_t)((hdrec_trig_flags >> TRIG_FLAGS_PAUSE_SHIFT) & TRIG_FLAGS_PAUSE_MASK);
  uint8_t emit_mode = (uint8_t)((hdrec_trig_flags >> TRIG_FLAGS_EMIT_EVENT_SHIFT) & TRIG_FLAGS_EMIT_EVENT_MASK);

  current_trig_num = hdrec_trig_num;
  current_event = hdrec_trig_event;
  current_interruptable =
      (uint8_t)((hdrec_trig_flags >> TRIG_FLAGS_INTERRUPTABLE_SHIFT) & TRIG_FLAGS_INTERRUPTABLE_MASK);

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

  // EMIT_EVENT_X: 0 means none, 1..7 mean EVENT_1..EVENT_7
  emit_event = emit_mode ? (uint8_t)(EVENT_1 - 1 + emit_mode) : 0;

  waiting_pause = 0;
  deferred_input = 0;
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

// Find a trigger for this event. Returns 1 if found (and hdrec_* point at it).
static uint8_t find_trigger_for_event(uint8_t wanted_event) {
  hdrec_reset();
  while (hdrec_next_trigger()) {
    if (hdrec_trig_event == wanted_event) {
      return 1;
    }
  }
  return 0;
}

static uint8_t select_track_for_event(uint8_t wanted_event) {
  reset_trigger_state();
  if (!find_trigger_for_event(wanted_event)) {
    DEBUG_PRINTF("No track found for event 0x%X\n", wanted_event);
    return 0;
  }
  if (!select_track_from_hdrec_buffer()) {
    return 0;
  }
  load_trigger_state();
  return 1;
}

static uint8_t select_track_for_test() {
  uint8_t want = next_test_track;

  // Test playback is track-driven, not trigger-driven: no repeats, emits etc.
  reset_trigger_state();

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
  next_test_track = hdrec_track_num + 1;
  return 1;
}

static void start_for_input(uint8_t input) {
  if (input == INPUT_TEST) {
    select_track_for_test();
  } else if (input) {
    select_track_for_event(input);
  }
}

// Inputs without any track assigned are ignored. This matters because button press is a FALL_x event,
// and release is a RAISE_x one: releasing a button should not interrupt its own track.
static uint8_t input_has_track(uint8_t input) {
  return (input == INPUT_TEST) || (input && find_trigger_for_event(input));
}

// Handle input while playing or waiting for pause between repeats
static void handle_input_while_busy(uint8_t input) {
  if (!input_has_track(input)) {
    return;
  }
  if (current_interruptable && input != current_event) {
    // INTERRUPTABLE: a different input stops current playback right away
    DEBUG_PRINTF("Interrupted by input 0x%X\n", input);
    stop_playback();
    start_for_input(input);
    return;
  }
  if (repeat_left == REPEAT_FOREVER) {
    // Non-interruptable FOREVER loop: let current playback finish, then handle input
    if (!buff_enabled) {
      DEBUG_PRINTF("Repeat stopped by input 0x%X\n", input);
      start_for_input(input);  // Between repeats: playback has already finished
    } else {
      DEBUG_PRINTF("Repeat will stop after current playback, input 0x%X\n", input);
      deferred_input = input;
    }
    return;
  }
  // Non-interruptable: input is dropped
  DEBUG_PRINTF("Ignoring input 0x%X during playback\n", input);
}

// Called when playback finishes: repeat track, wait for pause, or emit event.
// Returns 1 if sequence continues (playing or waiting), 0 if it is done.
static uint8_t continue_sequence() {
  if (!current_trig_num) {
    return 0;
  }
  if (!repeat_left && !emit_event) {
    reset_trigger_state();
    return 0;
  }

  // PAUSE is applied before each repeat, and before emitting event
  if (repeat_pause_ticks) {
    if (!waiting_pause) {
      pause_timer = repeat_pause_ticks;
      waiting_pause = 1;
      return 1;
    }
    if (pause_timer) {
      return 1;
    }
    waiting_pause = 0;
  }

  if (repeat_left) {
    if (!select_track_for_trigger_num(current_trig_num)) {
      reset_trigger_state();
      return 0;
    }
    if (repeat_left != REPEAT_FOREVER) {
      repeat_left--;
    }
    return 1;
  }

  uint8_t event = emit_event;
  DEBUG_PRINTF("Emitting event 0x%X\n", event);
  return select_track_for_event(event);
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
  clear_pending_inputs();  // Must be before Timer0_Init(), which enables interrupts
  Timer0_Init();

  select_track_for_event(EVENT_POWER_UP);

  LED = 1;

  while (1) {
    maybe_reload_buffers();

    if (buff_enabled || waiting_pause) {
      if (trig_event) {
        handle_input_while_busy(take_input());
      }
      if (buff_enabled) {
        continue;  // still playing
      }
    }

    // Not playing: either current playback just finished, or waiting for pause
    if (deferred_input) {
      uint8_t input = deferred_input;
      DEBUG_PRINTF("Repeat stopped by input 0x%X\n", input);
      start_for_input(input);
      continue;
    }
    if (continue_sequence()) {
      continue;
    }

    // Idle. Inputs which arrived while we were finishing up are still pending: do not clear them.
    if (!trig_event) {
      sleep_until_trig_event();
    }
    start_for_input(take_input());
  }
}
