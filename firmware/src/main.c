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

#include "vox_adpcm.h"

uint16_t voice_pos = 0;

__CODE uint8_t voice_bulk[] = {
//xxd -i < sounds/cat-meow-401729.vox >| src/sound.inc
#include "sound.inc"
};

#define LED       P12
#define AMP_OFF   P37

// skip last byte, it has click in it
uint16_t voice_size = sizeof(voice_bulk) - 1;

uint16_t delay_samples = 0;

#include <stdio.h>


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


// Diagnostic function
void i2c_scan() {
  printf("I2C scan start\n");
  uint8_t found = 0;
  for (uint8_t i=0; i<0xFE; i += 2) {
    SFRX_ON();
    I2C_MasterStart();
    I2C_MasterSendData(i);
    I2C_MasterRxAck();
    uint8_t ack = I2CMSST & (1<<1); // MSACKI
    I2C_MasterStop();
    SFRX_OFF();

    if (ack == 0) {
      printf("Found: 0x%X\n", i);
      found++;
    }
  }
  printf("Total found: %d\n", found);
}

#define EEPROM_ADDR  0xA0

void EEPROM_Init() {
  GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Output_PP); // WP
  GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_InOut_QBD); // SDA
  GPIO_P1_SetMode(GPIO_Pin_5, GPIO_Mode_Output_PP); // SCL
  P13 = 0; // write protect enabled
  I2C_SetWorkMode(I2C_WorkMode_Master);
  I2C_SetClockPrescaler(0x20); // I2C clock = FOSC / 2 / (__prescaler__ * 2 + 4)
  I2C_SetPort(I2C_AlterPort_P15_P14);
  I2C_SetEnabled(HAL_State_ON);
  //while (1) { i2c_scan(); SYS_Delay(1000);  }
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


__CODE const uint8_t serial_unlock[] = "\nUNLOCK!";

void MaybeCheckUpload() {
  printf("\n\n[[theamk-soundplay2-v1-upload-ready]]\n");
  uint16_t timeout = 1000; // 1000 is ~63mS
  uint8_t timeout2 = 0;
  uint8_t unlock_pos = 0;
  uint8_t rx_count = 0;
  while (1) {
    if (!RI) {
      if (--timeout2 == 0) {
        if (--timeout == 0) { break; }
      }
      continue;
    }    
    UART1_ClearRxInterrupt(); // Got a byte!
    uint8_t c = SBUF;
    rx_count++;
    if (c == serial_unlock[unlock_pos]) {
      unlock_pos++;
      if (unlock_pos == (sizeof(serial_unlock) - 1)) { break; }  // unlocked!
    } else {
      // invalid char, reset
      unlock_pos = (c == serial_unlock[0]) ? 1 : 0;
    }
    // do not reset timeout
  }
  if (unlock_pos != (sizeof(serial_unlock) - 1)) {
    printf("[timed out %d/%d]\n", unlock_pos, rx_count);
    return;
  }
  printf("[UNLOCKED]\n");
  while (1) {
    printf("[IDLE]\n");
    SYS_Delay(1000);
  }  
}

void main(void)
{
  //SYS_SetClock();
  GPIO_Init();
  //while (1) { LED = !LED; SYS_Delay(500); }
  UART1_Config8bitUart(UART1_BaudSource_Timer1, HAL_State_ON, 115200);
  UART1_SetRxState(HAL_State_ON);  
  EEPROM_Init();

  uint8_t playing = 0;
  
  while (1) {
    MaybeCheckUpload();
    if (!playing) {
      playing = 1;
      PWM_Init();
      Timer0_Init();
      vox_adpcm_init();
      AMP_OFF = 0;  // enable amp
    }
    
    while(1) {
      // Do we want to enter serial upload mode?
      if (RI) {
        UART1_ClearRxInterrupt(); // Got a byte!     
        if (SBUF == '\n') break;
      }
    }
    // TODO: stop sound play here
  }
  
}
