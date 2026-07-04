#ifndef __COMMON_H__
#define __COMMON_H__

// **** serial_port.c ****
void UART1_Init();
// Check if we are receiving an upload command. Returns quickly if not, never returns if we do.
// Call once on boot.
void MaybeCheckUpload();

// Major software version, each increment means incompatible EEPROM format and/or serial protocol
#define MAJOR_VERSION   "2"

// **** eeprom.c ****

// EEPROM settings, must match hardware installed
// Some EEPROM settings:
//   BR24G1M  has SIZE_KB=128, PAGE=256
//   BR24G256 has SIZE_KB=32, PAGE=64 (we don't use it)
//   M24M02 has SIZE_KB=256, PAGE=256, has "id page" @ 0xB0..B6
#define EEPROM_PAGE     256

extern uint16_t eeprom_size_kb;

void EEPROM_Init();
void EEPROM_Probe(); // probe EEPROMS installed, sets eeprom_size_kb (sets to 0 if error)
void EEPROM_Shutdown(); // do to save power
// return 0 for OK, non-zero for error
uint8_t EEPROM_read(uint32_t offset, uint8_t* buffer, uint16_t len);
uint8_t EEPROM_write(uint32_t offset, uint8_t* buffer, uint16_t len);

// **** common stuff ****

// A shared buffer (between serial port and music). Saves memory, and we only do one thing at a time.
#define BUFFER_SIZE  256
extern __xdata uint8_t buffer[BUFFER_SIZE];

// printf's add quite a bit to code size, so don't emit them by default
#define DEBUG_OUT

#ifdef DEBUG_OUT
#include <stdio.h>
#endif

#ifdef DEBUG_OUT
#define DEBUG_PRINTF(...)  printf(__VA_ARGS__)
#else
#define DEBUG_PRINTF(...)
#endif

// if set, double the PWM frequency at the expense of 1 bit of precision
#define RATE_2X

extern int x;

#endif
