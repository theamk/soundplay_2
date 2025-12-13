#ifndef __COMMON_H__
#define __COMMON_H__

// **** serial_port.c ****
void UART1_Init();
// Check if we are receiving an upload command. Returns quickly if not, never returns if we do.
// Call once on boot.
void MaybeCheckUpload();

// Major software version
#define MAJOR_VERSION   "1"

// **** eeprom.c ****

// EEPROM settings, must match hardware installed
// Note: BR24G1M has SIZE=128, PAGE=256; while BR24G256 has SIZE=32, PAGE=64
#define EEPROM_SIZE_KB  128
#define EEPROM_PAGE     256

#define EEPROM_ADDR    0xA0

void EEPROM_Init();
void EEPROM_read(uint32_t offset, uint8_t* buffer, uint16_t len);
uint8_t EEPROM_write(uint32_t offset, uint8_t* buffer, uint16_t len);

// **** common stuff ****

#define LED       P12

// A shared buffer (between serial port and music). Saves memory, and we only do one thing at a time.
#define BUFFER_SIZE  256
extern __xdata uint8_t buffer[BUFFER_SIZE];

// printf's add quite a bit to code size, so don't emit them by default
#define DEBUG_OUT

#ifdef DEBUG_OUT
#define DEBUG_PRINTF(...)  printf(__VA_ARGS__)
#else
#define DEBUG_PRINTF(...)
#endif

#endif
