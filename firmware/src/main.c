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

#include "vox_adpcm.h"

// How often to print stat interval
#define STAT_INTERVAL   20

// buffer, shared between voice and serial comms
__xdata uint8_t buffer[BUFFER_SIZE];

// in hw.c
void PWM_Init();
void Timer0_Init();
void GPIO_Init();

// Must declare all interrupts in main file
INTERRUPT(Int0_Routine, EXTI_VectInt0);
INTERRUPT(Int1_Routine, EXTI_VectInt1);
INTERRUPT(Int2_Routine, EXTI_VectInt2);
INTERRUPT(Int3_Routine, EXTI_VectInt3);
INTERRUPT(Int4_Routine, EXTI_VectInt4);

__data uint8_t dc8 = 0;

uint16_t delay_samples = 0;

// Interface for buffer.. the buffer itself is refilled in main() loop
__data uint16_t buff_pos = 0;
__data volatile uint8_t buff1_empty = 0;
__data volatile uint8_t buff2_empty = 0;
__data volatile uint8_t buff_enabled = 0;
__data volatile uint8_t  buff_total_samples_b1 = 0; // low byte
__data volatile uint16_t buff_total_samples_b23 = 0; // next 2 bytes

__data uint8_t track_num = 0;
__data uint8_t track_mode = 0; // 0=unsigned u8, 1=vox-adpcm (4 bits/sample)
__data uint32_t track_end;
__data uint32_t track_read_pos = 0; // flash reading position

volatile __data uint8_t timer1 = 1;
volatile __data uint8_t stat_timer = 0; // decreased @ 40Hz
volatile __data uint8_t overruns = 0;

INTERRUPT(Timer0_Routine, EXTI_VectTimer0)
{
  if (--timer1 == 0) {
    stat_timer--;
    timer1 = 200; // reload, every 40Hz

    if (buff_enabled) { LED = !LED; };
  }

  /*
  if (delay_samples) {
    if (--delay_samples == 0) {
     buff_enabled = 0;
    }
    if ((delay_samples & 0x3F) == 0) {
      // slowly take to 0 to avoid click
      if (dc8 > 0x80) { dc8--; };
      if (dc8 < 0x80) { dc8++; };
    }
    uint8_t sw2_save = P_SW2; // preserve SXFX_* state
    PWMA_PWM1_SetCaptureCompareValue((uint16_t)dc8);
    P_SW2 = sw2_save;
    return;
  }
  */
  if (!buff_enabled) {
    return;
  }

  if (track_mode) {
    // vox compression
    int16_t dc16 = vox_adpcm_decode(buffer[buff_pos]);
    dc8 = (dc16 + 2048) >> 4; // offset by 2048, shift into 8 bits
  } else {
    // No compression, raw unsigned values
    dc8 = buffer[buff_pos];
  }
  uint8_t sw2_save = P_SW2; // preserve SXFX_* state
#ifdef RATE_2X
  PWMA_PWM1_SetCaptureCompareValue((uint16_t)(dc8 >> 1));
#else
  PWMA_PWM1_SetCaptureCompareValue((uint16_t)dc8);
#endif
  P_SW2 = sw2_save;

  if ((track_mode == 0) || vox_adpcm_should_advance()) {
    buff_pos++;
    if (buff_pos == (BUFFER_SIZE >> 1)) {
      buff1_empty = 1;
      if (buff2_empty) { overruns += 1; }
    } else if (buff_pos == BUFFER_SIZE) {
      buff2_empty = 1;
      if (buff1_empty) { overruns += 1; }
      buff_pos = 0;
    }

    if (!buff_total_samples_b1--) {
      if (!buff_total_samples_b23--) {
        // done!
        buff_enabled = 0;
        AMP_OFF = 1;  // disable amp
        //delay_samples = 8000;
      }
    }
  }
}

void maybe_reload_buffers() {
  // Reload buffers
  if (buff1_empty) {
    EEPROM_read(track_read_pos, &buffer[0], (BUFFER_SIZE >> 1));
    buff1_empty = 0;
    track_read_pos += (BUFFER_SIZE >> 1);
  }
  if (buff2_empty) {
    EEPROM_read(track_read_pos, &buffer[(BUFFER_SIZE >> 1)], (BUFFER_SIZE >> 1));
    buff2_empty = 0;
    track_read_pos += (BUFFER_SIZE >> 1);
  }
}


// Header format:
//  4 bytes "magic"
// Repeat (up to 4 tracks are supported):
//     2 bytes "track flags" - set to 0xFFFF for invalid track
//     2 bytes "filename offset" (not used by chip, only for uploader_tool)
//     4 bytes "track start"
//     4 bytes "track len"

void select_track() {
  uint8_t err = EEPROM_read(0, &buffer[0], 128);
  if (err) {
    DEBUG_PRINTF("EEPROM READ FAIL: %d\n", err);
    SYS_Delay(1000);
    return;
  }

  uint8_t* pos = buffer;

  uint32_t magic = pos[0] | ((uint32_t)pos[1] << 8) | ((uint32_t)pos[2] << 16) | ((uint32_t)pos[3] << 24);
  pos += 4;
  if (magic == 0xFFFFFFFFull) {
    DEBUG_PRINTF("EEPROM empty, cannot playback anything\n");
    // TODO add some distinctive blink pattern
    return;
  }

  pos = &buffer[4 + track_num * 12];
  uint16_t flags = pos[0] | ((uint16_t)pos[1] << 8);
  if (flags == 0xffff && track_num != 0) {
    DEBUG_PRINTF("Track %d not found, trying track 0\n", track_num);
    track_num = 0;
    pos = &buffer[4];
    flags = pos[0] | ((uint16_t)pos[1] << 8);
  }

  if (flags == 0xFFFF) {
    DEBUG_PRINTF("Track 0 invalid, cannot playback anything\n");
    // TODO add some distinctive blink pattern
    return;
  }

  pos += 2; // skip flags
  pos += 2; // skip unused field

  track_read_pos = pos[0] | ((uint32_t)pos[1] << 8) | ((uint32_t)pos[2] << 16) | ((uint32_t)pos[3] << 24);
  pos += 4;

  uint32_t track_size = pos[0] | ((uint32_t)pos[1] << 8) | ((uint32_t)pos[2] << 16) | ((uint32_t)pos[3] << 24);

  track_end = track_size + track_read_pos;
  track_mode = 0; // no VOX

  buff_pos = 0;
  buff1_empty = 1;
  buff2_empty = 1;
  buff_total_samples_b1 = (track_size & 0xff);
  buff_total_samples_b23 = (track_size >> 8) & 0xffff;
  vox_adpcm_init();

  DEBUG_PRINTF("Selected track %d from %lld to %lld\n", track_num, track_read_pos, track_end);

  maybe_reload_buffers(); // pre-read buffers while amp is warming up
  buff_enabled = 1; // start sending data
  stat_timer = STAT_INTERVAL;
  SYS_Delay(1); // Wait for first few samples
  AMP_OFF = 0;  // enable amp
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
      UART1_TxString("[EEPROM INIT FAILED, NONE FOUND]\n");
      // TODO blink LED too somehow
      SYS_Delay(1000);
    }
  }

  MaybeCheckUpload();

  // If we are here, no need to upload.. Start playback
  PWM_Init();
  Timer0_Init();

  select_track();

  LED = 1;

  while (1) {
    maybe_reload_buffers();

    if (stat_timer == 0) {
      stat_timer = STAT_INTERVAL;
      DEBUG_PRINTF("be=%d, bp=%u, bts=%u+%u, trp=%lld, ovr=%d\n",
                   buff_enabled, buff_pos, buff_total_samples_b23, buff_total_samples_b1, track_read_pos, overruns);
      if (overruns) {
        UART1_TxString("ERROR buffer overrun, EEPROM too slow\n");
        overruns = 0;
      }
    }

    if (!buff_enabled) {
      LED = 0;
      if (1) { //LOOP_SWITCH) {
        UART1_TxString("Playback done, sleeping\n");
        EEPROM_Shutdown();
        aux_enable(0);
        PWMA_PWM1_SetCaptureCompareValue(0);
        SYS_Delay(10); // pass few PWM cycles

        // Clear any pending change flags
        trig_event = 0;
        test_event = 0;

        while (1) {
          SYS_Delay(5); // If multiple inputs changed, give signal time to propagate
          uint8_t trig_inputs = get_trigger_input();
          DEBUG_PRINTF("Sleep TEST=%d(%d) TRIG=0x%X(%X)\n",
                       TEST_BTN, test_event, trig_inputs, trig_event);
          // edge-triggered
          if (trig_event || test_event) {
            track_num = (trig_event & (1<<0)) ? 1 :
              (trig_event & (1<<1)) ? 2 :
              (trig_event & (1<<2)) ? 3 :
              (trig_event & (1<<3)) ? 4 :
              0; // must be test_event
            aux_enable(1);
            break;
          }

          PCON = 0x02; // got to sleep mode
        }
        EEPROM_Init();
      } else {
        UART1_TxString("Playback done, will restart\n");
        SYS_Delay(300);
      }
      UART1_TxString("Playback restart\n");
      select_track();
    }
  }
}
