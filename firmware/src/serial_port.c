#include "fw_hal.h"
#include <stdio.h>

#include "common.h"

__CODE const uint8_t serial_unlock[] = "\nUNLOCK!";

//INTERRUPT(UART1_Routine, EXTI_VectUART1)
  

void UART1_Init() {  
  UART1_Config8bitUart(UART1_BaudSource_Timer1, HAL_State_ON, 115200);
  UART1_SetRxState(HAL_State_ON);
  EXTI_UART1_SetIntState(HAL_State_ON);
}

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
