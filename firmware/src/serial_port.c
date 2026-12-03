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

#include "fw_hal.h"

#include "common.h"
#include <hw.h>

#ifdef DEBUG_OUT
#include <stdio.h>
#endif

// binary protocol:
// PC sends fixed 10-byte packet: \xC7 CMD LEN1 LEN2 | OFFS1 OFFS2 OFFS3 OFFS4 | CRC1 CRC2
// Commands: see CMD_ constants below
// Device responds with 6 bytes : \xC8 STATUS VAR1 VAR2 CRC1 CRC2
// Status: see ERR_ constants

#define ERR_OK           0
#define ERR_NO_DATA      1    // timeout _and_ no data received
#define ERR_RX_TIMEOUT   2    // timeout after some data received
#define ERR_BAD_CKSUM    3
#define ERR_BAD_MAGIC    4
#define ERR_UNK_COMMAND  5
#define ERR_TOO_BIG      6    // "len" too big
#define ERR_FAILED       7    // command failed

#define CMD_PING          0x00   // send back "len" argument
#define CMD_QUIT          0x01   // exit flash mode, resume normal boot
#define CMD_WRITE_MEM     0x10   // must be followed by LEN bytes, followed by 2-byte CRC
#define CMD_WRITE_END     0x11   // switch from "write" to "read", arguments ignored
#define CMD_ERASE         0x12   // erase - write 0xff's
#define CMD_READ_MEM      0x20   // right after response, will send out LEN bytes and a 2-byte CRC
#define CMD_CALC_CRC      0x30   // calculate CRC
#define CMD_CALC_CRC_INC  0x32   // incremental CRC - takes 2 bytes of payload, initial value

// 1000 is ~63mS
#define RX_TIMEOUT      1000

// UART1 and its output functions are implemented here, instead of using FwLib's fw_uart.c: SDCC links
// whole object files, and fw_uart.c is ~1.6KB (most of it unused, plus run-time 32-bit division to
// compute the timer reload value). Functions keep FwLib names/signatures, so fw_uart.c is never linked.

#define UART_BAUDRATE   115200UL
// Timer1 in 1T mode, 16-bit auto-reload: same formula as FwLib's UART_Timer_InitValueCalculate,
// but computed at compile time. With 16.384MHz clock, 0x10000 - 35 = 0xFFDD.
#define UART_TIMER_RELOAD   (0x10000UL - ((uint32_t)__CONF_FOSC / (4UL * UART_BAUDRATE)))

void UART1_Init() {
  // Same register setup as FwLib UART1_Config8bitUart(UART1_BaudSource_Timer1, HAL_State_ON, 115200)
  SM0 = 0; SM1 = 1;  // 8-bit UART, variable baud rate
  UART1_SetBaudSource(UART1_BaudSource_Timer1);
  TIM_Timer1_Set1TMode(HAL_State_ON);
  TIM_Timer1_SetMode(TIM_TimerMode_16BitAuto);
  TIM_Timer1_SetInitValue((uint8_t)(UART_TIMER_RELOAD >> 8), (uint8_t)(UART_TIMER_RELOAD & 0xFF));
  TIM_Timer1_SetRunState(HAL_State_ON);
  UART1_SetRxState(HAL_State_ON);
}

void UART1_TxChar(char dat) {
  UART1_WriteBuffer(dat);
  while (!TI);
  UART1_ClearTxInterrupt();
}

void UART1_TxString(uint8_t *str) {
  while (*str) {
    UART1_TxChar(*str++);
  }
}

// Used by printf()
int putchar(int dat) {
  UART1_TxChar((char)dat);
  return dat;
}

__CODE const uint8_t serial_unlock[] = "\nUNLOCK!";

// Receive initial unlock sequence, ignoring any junk
static uint8_t check_for_unlock_with_timeout() {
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
#ifdef DEBUG_OUT
    DEBUG_PRINTF("[timed out %d/%d]\n", unlock_pos, rx_count);
#else
    UART1_TxString("[timed out]\n");
#endif
    return 0;
  }
  return 1;
}


// Compute 16-bin CRC-CCITT checksum (a.k.a CRC-16/MCRF4XX on https://crccalc.com/)
// Update "crc_val" global variable
// source: https://www.reddit.com/r/embedded/comments/1acoobg/crc16_again_with_a_little_gift_for_you_all/
static __data uint16_t crc16;
static void crc16_update(uint8_t data) {
  data ^= crc16 & 0xff;
  data ^= data << 4;
  crc16 = (((uint16_t)data << 8) | ((crc16 >> 8) & 0xff)) ^ (uint8_t)(data >> 4) ^ ((uint16_t)data << 3);
}


// Receive binary buffer of fixed length, with checksum (which is not included in len)
// stores into "buffer" array
// Return 0 on success, non-zero on error
static uint8_t rx_buffer(uint16_t len) {
  uint16_t pos = 0;
  uint16_t timeout = RX_TIMEOUT;
  uint8_t timeout2 = 0;
  crc16 = 0xFFFF;
  uint8_t crc1 = 0;

  while (1) {
    if (!RI) {
      if (--timeout2 == 0) {
        if (--timeout == 0) {
          return pos ? ERR_RX_TIMEOUT : ERR_NO_DATA;
        }
      }
      continue;
    }

    UART1_ClearRxInterrupt(); // Got a byte!
    uint8_t c = SBUF;
    if (pos < len) {
      buffer[pos] = c;
      crc16_update(c);
    } else if (pos == len) { // first byte of checksum
      crc1 = c;
    } else { // pos == maxlen + 1 or more, 2nd byte of checksum
      return (crc16 == (((uint16_t)c << 8) | crc1)) ? ERR_OK : ERR_BAD_CKSUM;
    }
    pos++;
  }
}


static void send_response(uint8_t err, uint16_t val) {
  crc16 = 0xFFFF;
  UART1_TxChar(0xC8); crc16_update(0xC8);
  UART1_TxChar(err); crc16_update(err);
  UART1_TxChar(val & 0xFF); crc16_update(val & 0xFF);
  UART1_TxChar(val >> 8); crc16_update(val >> 8);
  UART1_TxChar(crc16 & 0xFF);
  UART1_TxChar(crc16 >> 8);
}

// Re-implement to save program space
static void send_ascii_uint(uint16_t val) {
  uint8_t started = 0;
  for (uint16_t step = 10000; step >= 1; step /= 10) {
    if ((val < step) && (!started)) {
      continue;
    }
    started = 1;
    uint8_t digit = (val / step);
    val -= digit * step;
    UART1_TxChar('0' + digit);
  }
  if (!started) { // zero
    UART1_TxChar('0');
  }
}

#define STR_HELPER(x) #x
#define STR(x) STR_HELPER(x)

void MaybeCheckUpload() {
  UART1_TxString("\n\n[[theamk-soundplay2-ready"
                 " eeprom_size_kb=");
  send_ascii_uint(eeprom_size_kb);
  UART1_TxString(" eeprom_page=" STR(EEPROM_PAGE)
#ifdef RATE_2X
                 " pwm=128"
#endif
                 " version=" MAJOR_VERSION " hw_version=" HW_VERSION " git=" GIT_VERSION
                 " git_ts=" GIT_COMMIT_TIME "]]\n");
  if (!check_for_unlock_with_timeout()) {
    return;
  }
  UART1_TxString("[UNLOCKED]\n");
  uint8_t done = 0;

  while (!done) {
    LED = !LED; // blink LED at each command
    uint8_t err = rx_buffer(8);
    if (err == ERR_NO_DATA) {
      // idle
      continue;
    }
    if (buffer[0] != 0xC7) {
      send_response(ERR_BAD_MAGIC, buffer[0]);
      continue;
    }
    if (err) { // failed to rx
      send_response(err, crc16);
      continue;
    }
    uint8_t command = buffer[1];
    uint16_t len = *(__xdata uint16_t*)(buffer + 2);
    uint32_t offset = *(__xdata uint32_t*)(buffer + 4);

    switch (command) {
    case CMD_PING:
      send_response(ERR_OK, len);
      break;
    case CMD_QUIT:
      done = 1;
      send_response(ERR_OK, len);
      break;
    case CMD_WRITE_MEM: {
      if (len > BUFFER_SIZE) {
        send_response(ERR_TOO_BIG, len);
        break;
      }
      uint8_t err = rx_buffer(len);
      if (err) {
        send_response(err, 0x1000);
        break;
      }
      uint8_t result = EEPROM_write(offset, buffer, len);
      if (result) {
        send_response(ERR_FAILED, result);
        break;
      }
      send_response(ERR_OK, 0);
    }; break;
    case CMD_WRITE_END: {
      // Write done, poll until it responds again (EEPROM_write does this for us)
      uint8_t err = EEPROM_write(0, buffer, 0);
      if (err) {
        send_response(ERR_FAILED, err);
      } else {
        send_response(ERR_OK, 0);
      }
    }; break;
    case CMD_ERASE: {
      if (len > BUFFER_SIZE) {
        send_response(ERR_TOO_BIG, len);
        break;
      }
      for (uint16_t i=0; i<len; i++) { buffer[i] = 0xff; };
      uint8_t result = EEPROM_write(offset, buffer, len);
      if (result) {
        send_response(ERR_FAILED, result);
        break;
      }
      send_response(ERR_OK, 0);
    }; break;
    case CMD_READ_MEM: {
      // TODO: rewrite in "streaming" fashion, overlaying i2c and serial and crc calc
      ; // <-- sdcc compiler bu workaround
      uint16_t todo = len;
      crc16 = 0xffff;
      uint8_t need_response = 1;

      while (todo) {
        uint16_t block = (todo > BUFFER_SIZE) ? BUFFER_SIZE : todo;
        uint8_t err = EEPROM_read(offset, buffer, block);
        if (need_response) {
          // Send response after 1st successful command
          if (err) {
            send_response(ERR_FAILED, err);
            break;
          }
          send_response(ERR_OK, 0);
          need_response = 0;
          crc16 = 0xffff;
        } else if (err) {
          // Got error mid-read - can't return error, protocol expectes buffer. Fill with marker.
          for (uint16_t i=0; i<block; i++) {
            buffer[i] = 0xEE;
          }
        };

        for (uint16_t i=0; i<block; i++) {
          uint8_t val = buffer[i];
          UART1_TxChar(val); crc16_update(val);
        }
        todo -= block;
        offset += block;
      }
      if (!todo) { // not an error exit
        UART1_TxChar(crc16 & 0xFF);
        UART1_TxChar(crc16 >> 8);
      }
    }; break;
    case CMD_CALC_CRC: case CMD_CALC_CRC_INC: {
      // TODO: rewrite in streaming fashion, so we overlay I2C and crc calc
      uint32_t todo = len;
      crc16 = 0xffff;
      if (command == CMD_CALC_CRC_INC) {
        uint8_t err = rx_buffer(2);
        if (err) {
          send_response(err, 0x2000);
          break;
        }
        crc16 = ((uint16_t)buffer[1] << 8) | buffer[0];
      }
      uint8_t read_err = 0;
      while (todo != 0) {
        uint16_t block = (todo > BUFFER_SIZE) ? BUFFER_SIZE : todo;
        read_err = EEPROM_read(offset, buffer, block);
        if (read_err) { break; }
        for (uint16_t i=0; i<block; i++) {
          crc16_update(buffer[i]);
        }
        todo -= block;
        offset += block;
      }
      if (read_err) {
        send_response(ERR_FAILED, read_err);
      }
      send_response(ERR_OK, crc16);
    }; break;
    default:
      send_response(ERR_UNK_COMMAND, command);
    }
  };
}
