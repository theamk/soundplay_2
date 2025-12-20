#include "fw_hal.h"
#include "common.h"

#ifdef DEBUG_OUT
#include <stdio.h>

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
#endif

void EEPROM_Init() {
  EEPROM_WP = 1; // write protect: write disabled
  EEPROM_WP_INIT();
  I2C_HW_PINS_INIT();
  I2C_SetWorkMode(I2C_WorkMode_Master);
  I2C_SetClockPrescaler(0x20); // I2C clock = FOSC / 2 / (__prescaler__ * 2 + 4)
  I2C_SetPort(I2C_AlterPort_P15_P14);
  I2C_SetEnabled(HAL_State_ON);
  //while (1) { i2c_scan(); SYS_Delay(1000);  }

  // TODO: looks like WP is not working (writing always enabled), debug this
}

void EEPROM_Shutdown() {
  // EEPROM has pull-downs on all inputs, so we need to float pins
  I2C_SetEnabled(HAL_State_OFF);
  EEPROM_WP_DEINIT();
  I2C_HW_PINS_DEINIT();
}

void EEPROM_read(uint32_t offset, uint8_t* buffer, uint16_t len) {
  // eeproms >64KB appear as multiple I2C devices
  I2C_Read16BitAddr(EEPROM_ADDR + 2 * ((offset >> 16) & 0xff), offset & 0xffff, buffer, len);
}

// return 0 on success, non-zero on error
uint8_t EEPROM_write(uint32_t offset, uint8_t* buffer, uint16_t len) {
  P13 = 0; // enable writes
  I2C_Write16BitAddr(EEPROM_ADDR + 2 * ((offset >> 16) & 0xff), offset & 0xffff, buffer, len);
  P13 = 1; // disable writes
  // TODO: use better function which ensures that data was ack'ed
  // TODO: check for done-ness (poll device select)
  return 0;
}
