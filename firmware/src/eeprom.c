#include "fw_hal.h"
#include "common.h"
#include "hw.h"

/*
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
*/

// Each address addresses 64KB, they go A0, A2 (128KB), A4 A6 (256KB), A8 AA AC AE (512KB w/expansion)
uint16_t eeprom_size_kb = 0;

#define EEPROM_ADDR    0xA0

#define I2CERR_NO_ADDR_ACK  0x81

void EEPROM_Init() {
  EEPROM_WP = 1; // write protect: write disabled
  EEPROM_WP_INIT();

#ifdef SOFTWARE_I2C
  I2C_SW_PINS_INIT();
  I2C_SDA = 1;
  I2C_SCL = 1;
#else
  I2C_HW_PINS_INIT();
  I2C_SetWorkMode(I2C_WorkMode_Master);
  I2C_SetClockPrescaler(0x20); // I2C clock = FOSC / 2 / (__prescaler__ * 2 + 4)
  I2C_SetPort(I2C_AlterPort_P15_P14);
  I2C_SetEnabled(HAL_State_ON);
  //while (1) { i2c_scan(); SYS_Delay(1000);  }
#endif
  // TODO: looks like WP is not working (writing always enabled), debug this
}

void EEPROM_Shutdown() {
  // EEPROM has pull-downs on all inputs, so we need to float pins
  EEPROM_WP_DEINIT();
#ifdef SOFTWARE_I2C
  I2C_SW_PINS_DEINIT();
#else
  I2C_SetEnabled(HAL_State_OFF);
  I2C_HW_PINS_DEINIT();
#endif
}

#ifdef SOFTWARE_I2C

#define SDA_HIGH()   I2C_SDA = 1;
#define SDA_LOW()    I2C_SDA = 0;
#define SCL_HIGH()   I2C_SCL = 1;
#define SCL_LOW()    I2C_SCL = 0;

// Delay
void DEL() { NOP(); NOP(); NOP(); NOP(); }
//  for (uint8_t i=0; i<2; i++) {};


void MyI2C_Start() {
  SCL_HIGH();  DEL(); DEL();
  SDA_LOW();   DEL(); DEL();
}

void MyI2C_Stop() {
  SDA_LOW();   DEL(); DEL();
  SCL_HIGH();  DEL();
  SDA_HIGH();  DEL(); DEL();
}

// Return ACK bit (0=acked, 1=unacked)
uint8_t MyI2C_Send(uint8_t data) {
  for (uint8_t i=0; i<8; i++) {
    SCL_LOW(); DEL();
    if (data & 0x80) { SDA_HIGH(); } else { SDA_LOW(); }
    DEL(); DEL();

    SCL_HIGH(); DEL(); DEL();
    // If clock stretching, could wait for SCL to go back up
    data = data<<1;
  }
  // Read ACK
  SCL_LOW();   DEL();
  SDA_HIGH();  DEL();
  SCL_HIGH();  DEL();
  uint8_t ack = I2C_SDA;
  SCL_LOW();   DEL();
  return ack;
}

// Argument is 1 to NACK, 0 to ACK
uint8_t MyI2C_Recv(uint8_t nak) {
  uint8_t data = 0;
  SDA_HIGH();
  for (uint8_t i=0; i<8; i++) {
    SCL_LOW(); DEL(); DEL();
    data = data << 1;
    SCL_HIGH(); DEL(); DEL();
    // If clock stretching, could wait for SCL to go back up
    if (I2C_SDA) { data |= 1; }
  }
  SCL_LOW(); DEL();
  if (nak) { SDA_HIGH(); } else { SDA_LOW(); }
  DEL(); DEL();

  SCL_HIGH(); DEL(); DEL();
  SCL_LOW(); DEL(); DEL();
  return data;
}

#else
// hardware I2C
void MyI2C_Start() {
  SFRX_ON();
  I2C_MasterStart();
}

void MyI2C_Stop() {
  I2C_MasterStop();
  SFRX_OFF();
}

// Return ACK bit (0=acked, 1=unacked)
uint8_t MyI2C_Send(uint8_t data) {
  I2C_MasterSendData(data);
  I2C_MasterRxAck();
  return (I2CMSST & 2) ? 1 : 0;
}

// Argument is 1 to NACK, 0 to ACK
uint8_t MyI2C_Recv(uint8_t nak) {
  I2C_SendMasterCmd(I2C_MasterCmd_Recv);
  uint8_t rv = I2CRXD;
  if (nak) {
    I2C_MasterNAck();
  } else {
    I2C_MasterAck();
  }
  return rv;
}

#endif

// See if we can ACK given device. Returns 0 for success, 1 for error
static uint8_t MyI2C_Probe(uint8_t addr) {
  MyI2C_Start();
  uint8_t err = MyI2C_Send(addr & 0xFE);
  MyI2C_Stop();
  return err;
}

void EEPROM_Probe() {
  eeprom_size_kb = 0;
  if (MyI2C_Probe((uint8_t)EEPROM_ADDR - (uint8_t)2) == 0) {
    DEBUG_PRINTF("EEPROM_Probe: unexpected ACK, stuck bus?\n");
    return;
  }

  // TODO: instead of assuming linear address, probe all 8 and keep bitmask of
  // addresses which respond
  // bitmask, b0=0xA0, b1=0xA2 etc..; bit set means eeprom is present
  for (uint8_t addr = EEPROM_ADDR; addr < (EEPROM_ADDR + 16); addr+=2) {
    if (MyI2C_Probe(addr) != 0) {
      break;
    }
    eeprom_size_kb += 64;
  }
}

// return 0 for OK, non-zero for error
uint8_t EEPROM_read(uint32_t offset, uint8_t* buffer, uint16_t len) {
  // eeproms >64KB appear as multiple I2C devices
  // TODO: instead of assuming continious address, use bitmask of responding ones.
  uint8_t addr = EEPROM_ADDR + 2 * ((offset >> 16) & 0xff);
  // We used to do: I2C_Read16BitAddr(addr, offset & 0xffff, buffer, len);
  // but this does not return ACK info, so we switched to custom impl
  MyI2C_Start();
  if (MyI2C_Send(addr & 0xFE) != 0) {
    MyI2C_Stop();
    return 0x91;
  }
  MyI2C_Send((offset >> 8) & 0xff);
  MyI2C_Send(offset & 0xFF);
  MyI2C_Start();
  if (MyI2C_Send(addr | 0x01) != 0) {
    MyI2C_Stop();
    return 0x95;
  }
  while (len--) {
    *buffer++ = MyI2C_Recv((len == 0) ? 1 : 0);
  }
  MyI2C_Stop();
  return 0;
}

// return 0 on success, non-zero on error
uint8_t EEPROM_write(uint32_t offset, uint8_t* buffer, uint16_t len) {
  EEPROM_WP = 0; // enable writes
  uint8_t addr = EEPROM_ADDR + 2 * ((offset >> 16) & 0xff);
  // We used to do: I2C_Write16BitAddr(addr, offset & 0xffff, buffer, len);
  // but this does not return ACK info, so we switched to custom impl

  // If previous write just finished, we may need to wait up to 5mS until device starts responding again.
  // (hopefully 1000 polls is long enough)
  uint16_t retry;
  for (retry=1000; retry>0; retry--) {
    MyI2C_Start();
    if (MyI2C_Send(addr & 0xFE) == 0) { // ack'ed
      break;
    }
  }
  if (!retry) { // device never ack'ed
    MyI2C_Stop();
    return 0x71;
  }
  MyI2C_Send((offset >> 8) & 0xff);
  MyI2C_Send(offset & 0xFF);
  while (len--) {
    if (MyI2C_Send(*buffer++)) { // no ACK
      MyI2C_Stop();
      return 0x72;
    }
  }
  MyI2C_Stop();

  EEPROM_WP = 1; // disable writes
  return 0;
}
