// Copyright 2021 IOsetting <iosetting(at)outlook.com>
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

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
#include <stdio.h>

#include "common.h"

#include "vox_adpcm.h"

#define AMP_OFF   P37

/*
how music plays:
- interrupt plays buffer start-to-end, the starts over
  - if ADPCM is enabled, it does ADPCM decoding as well
  - if stop_pos is set, then once that buffer index is reached, playback stops

- main loop reloads buffer in the loop
   - it checks buffer_pos to see if it's first or 2nd buffer half
   - it fetches other one from eeprom
   - it sets stop_pos too

- end detection
   - maybe "parition table" - managed by upload_tool
   - maybe many (64x?) 0xffff?
       upload should pad files with 0xffff's
       detection could be tricky, need <1/4 buffer size...
 */

uint16_t voice_pos = 0;
uint16_t delay_samples = 0;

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
    PWMA_SetPeriod(0xFF);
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

uint8_t dc8;

INTERRUPT(Timer0_Routine, EXTI_VectTimer0)
{
    if (delay_samples) {
      delay_samples--;
      if ((delay_samples & 0x3F) == 0) {
        // slowly take to 0 to avoid click
        if (dc8 > 0x80) { dc8--; };
        if (dc8 < 0x80) { dc8++; };
      }
      PWMA_PWM1_SetCaptureCompareValue((uint16_t)dc8);
      return;
    }

    //dc8 = voice_bulk[voice_pos++] + 128;
    int16_t dc16 = vox_adpcm_decode(voice_bulk[voice_pos]);
    if (vox_adpcm_should_advance()) { voice_pos++; }

    dc8 = (dc16 + 2048) >> 4; // offset by 2048, shift into 8 bits
    PWMA_PWM1_SetCaptureCompareValue((uint16_t)dc8);

    if (voice_pos == voice_size) {
      voice_pos = 0;
      vox_adpcm_init();
      LED = !LED;
      delay_samples = 8000;
    }
}

void GPIO_Init() {
  GPIO_P1_SetMode(GPIO_Pin_2, GPIO_Mode_Output_PP); // LED
  GPIO_P3_SetMode(GPIO_Pin_7, GPIO_Mode_Output_PP); // AMP_OFF
  AMP_OFF = 1; // turn on amp
  LED = 1; // blink on boot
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
  vox_adpcm_init();
  AMP_OFF = 0;  // enable amp

  while (1) {
  }
}
