#include "fw_hal.h"
#include <stdio.h>
#include "common.h"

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
