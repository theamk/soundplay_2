#ifndef __COMMON_H__
#define __COMMON_H__

// serial_port.c
void UART1_Init();

// Check if we are receiving an upload command. Returns quickly if not, never returns if we do.
// Call once on boot.
void MaybeCheckUpload();

// A shared buffer (between serial port and music). Saves memory, and we only do one thing at a time.
#define BUFFER_SIZE  260
extern uint8_t buffer[BUFFER_SIZE];

// EEPROM settings, must match hardware installed
// Note: BR24G1M has SIZE=128*1024, PAGE=256
#define EEPROM_SIZE    (128*1024)
#define EEPROM_PAGE    256

#endif
