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

/*
Soundplay2 board

pinout:
  P1.0 audio out
  P1.2 red LED (to GND)
  P1.3 EEPROM WP    (BR24G1MF)
  P1.4 EEPROM SDA
  P1.5 EEPROM SCL

  P3.0 PROG RxD
  P3.1 PROG TxD
  P3.2 AUX A
  P3.3 SETUP button (to GND)
  P3.5 SWITCH (LOOP=GND, ONCE=open)
  P3.6 AUX B
  P3.7 AMP_OFF
*/

#include "fw_hal.h"
#include "common.h"

#ifdef DEBUG_OUT
#include <stdio.h>
#endif

#include "vox_adpcm.h"

// How often to print stat interval
#define STAT_INTERVAL   20

// buffer, shared between voice and serial comms
__xdata uint8_t buffer[BUFFER_SIZE];

void PWM_Init() {
    // Set GPIO pins output mode P10 -> PWMA.1P
    GPIO_P1_SetMode(GPIO_Pin_0, GPIO_Mode_Output_PP);
    // Turn off PWMA.1 before change its mode
    PWMA_PWM1_SetPortState(HAL_State_OFF);
    PWMA_PWM1N_SetPortState(HAL_State_OFF);
    // Set PWMA.1 port direction output
    PWMA_PWM1_SetPortDirection(PWMB_PortDirOut);
    // Set PWMA.1 output low voltage when counter is less than target value
    PWMA_PWM1_ConfigOutputMode(PWM_OutputMode_PWM_HighIfLess);
    // Enable comparison value preload to make duty cycle changing smooth
    PWMA_PWM1_SetComparePreload(HAL_State_ON);
    // Turn on PWMA.1
    PWMA_PWM1_SetPortState(HAL_State_ON);

    // Set PWM frequency to 16kHz, Fpwm = SYSCLK / (PWMx_PSCR + 1) / (PWMx_ARR + 1)
    // You will hear obvious noise if PWM frequency is less than 12kHz
    PWMA_SetPrescaler(0);
    // PWM width = Period + 1 (side alignment), or AutoReloadPeriod * 2 (center alignment)
#ifdef RATE_2X
    PWMA_SetPeriod(0x7F);   // 7 bit, 128KHz
#else
    PWMA_SetPeriod(0xFF);   // 8 bit, 64KHz
#endif
    // Counter direction, down:from [PWMA_ARRH,PWMA_ARRL] to 0
    PWMA_SetCounterDirection(PWM_CounterDirection_Down);
    // Enable preload on reload-period
    PWMA_SetAutoReloadPreload(HAL_State_ON);
    // Enable output on PWMA.1P
    PWMA_SetPinOutputState(PWM_Pin_1, HAL_State_ON);
    // Set PWMA.1 alternative ports to P1.0 and P1.1
    PWMA_PWM1_SetPort(PWMA_PWM1_AlterPort_P10_P11);
    // Enable overall output
    PWMA_SetOverallState(HAL_State_ON);
    // Start counter
    PWMA_SetCounterState(HAL_State_ON);
}

void Timer0_Init() {
    TIM_Timer0_Config(HAL_State_ON, TIM_TimerMode_16BitAuto, 8000);
    EXTI_Timer0_SetIntState(HAL_State_ON);
    EXTI_Timer0_SetIntPriority(EXTI_IntPriority_High);
    EXTI_Global_SetIntState(HAL_State_ON);
    TIM_Timer0_SetRunState(HAL_State_ON);
}

// Button.input interrupts
volatile uint8_t aux_a_changed = 0;
INTERRUPT(Int0_Routine, EXTI_VectInt0) { aux_a_changed = 1; }

volatile uint8_t setup_pressed = 0;
INTERRUPT(Int1_Routine, EXTI_VectInt1) { setup_pressed = 1; }

volatile uint8_t aux_b_changed = 0;
INTERRUPT(Int2_Routine, EXTI_VectInt2) { aux_b_changed = 1; }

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

void GPIO_Init() {
  LED = 1; // blink on boot
  LED_INIT(); // LED

  AMP_OFF = 1; // turn off amp
  AMP_OFF_INIT();

  LOOP_SWITCH_INIT();
  SETUP_BTN_INIT();
  AUX_INIT();

  // SETUP_BTN is P33, a.k.a INT1. Enable interrupt
  EXTI_Int1_SetTrigByFall;  EXTI_Int1_SetIntState(1);
  // AUX_A is P32, a.k.a INT0. Enable it too
  EXTI_Int0_SetTrigByFall;  EXTI_Int0_SetIntState(1);
  // AUX_B is P36, a.k.a INT2. This one only supports falling edge.
  EXTI_Int2_SetIntState(1);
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

  AMP_OFF = 0;  // enable amp
  buff_enabled = 1;
  stat_timer = STAT_INTERVAL;
}

void main(void)
{
  //SYS_SetClock();
  GPIO_Init();
  //while (1) { LED = !LED; SYS_Delay(500); }

  UART1_Init();
  EEPROM_Init();

  MaybeCheckUpload();

  // If we are here, no need to upload.. Start playback
  PWM_Init();
  Timer0_Init();

  select_track();

  LED = 1;

  while (1) {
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
      if (LOOP_SWITCH) {
        UART1_TxString("Playback done, sleeping\n");
        EEPROM_Shutdown();
        PWMA_PWM1_SetCaptureCompareValue(0);
        SYS_Delay(10); // pass few PWM cycles

        // Clear any pending change flags
        aux_a_changed = 0;
        setup_pressed = 0;
        aux_b_changed = 0;

        while (1) {
          DEBUG_PRINTF("Sleep LOOPSW=%d SETUP=%d(%d) AUXA=%d(%d) AUXB=%d(%d)\n",
                       LOOP_SWITCH, SETUP_BTN, setup_pressed, AUXA_PIN, aux_a_changed, AUXB_PIN, aux_b_changed);
#ifdef INPUT_LEVEL_TRIGGERED
          // level-triggered
          if (!SETUP_BTN) { break; } // SETUP pressed
          if (!AUXA_PIN || !AUXB_PIN) {
            // AUX_A/AUX_B went down
            track_num = ((!AUXA_PIN) ? 1 : 0) | ((!AUXB_PIN) ? 2 : 0);
            break;
          }
#else
          // edge-triggered
          if (aux_a_changed || aux_b_changed || setup_pressed) {
            SYS_Delay(5); // If both changed, give signal time to propagate
            track_num = (aux_a_changed ? 1 : 0) | (aux_b_changed ? 2 : 0);
            break;
          }
#endif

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
