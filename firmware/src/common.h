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
void EEPROM_Shutdown(); // do to save power
void EEPROM_read(uint32_t offset, uint8_t* buffer, uint16_t len);
uint8_t EEPROM_write(uint32_t offset, uint8_t* buffer, uint16_t len);

// **** common stuff ****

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

// **** pinout ****
#if 1
// STC8H1K17 chip - what's on PCB
#define LED       P12
#define LED_INIT()   GPIO_P1_SetMode(GPIO_Pin_2, GPIO_Mode_Output_PP)
#define CHIP_MAGIC  0xF737
#define I2C_HW_PINS_INIT() \
  GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_InOut_QBD); /* SDA */ \
  GPIO_P1_SetMode(GPIO_Pin_5, GPIO_Mode_Output_PP); /* SCL */
#define I2C_HW_PINS_DEINIT() \
  GPIO_P1_SetMode(GPIO_Pin_4|GPIO_Pin_5, GPIO_Mode_Input_HIP); P14 = 0; P15 = 0;


#else
// STC8H1K17T chip - accidentally installed in rev1
#  define LED       P14
#  define LED_INIT()   GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_Output_PP)
#  define CHIP_MAGIC  0xF847
// TODO: Hardware I2C is on wrong pins, need to switch to software ones
#endif // chip type

#define AMP_OFF   P37
#define AMP_OFF_INIT() GPIO_P3_SetMode(GPIO_Pin_7, GPIO_Mode_Output_PP)

#define LOOP_SWITCH P35
#define LOOP_SWITCH_INIT() LOOP_SWITCH = 1; GPIO_P3_SetMode(GPIO_Pin_5, GPIO_Mode_InOut_QBD)

#define SETUP_BTN P33
#define SETUP_BTN_INIT() SETUP_BTN = 1; GPIO_P3_SetMode(GPIO_Pin_3, GPIO_Mode_InOut_QBD)

#define AUXA_PIN  P32
#define AUXB_PIN  P36
// For noise immunity reasons, enable pull-up on AUXA/AUXB
#define AUX_INIT() \
  AUXA_PIN=1; AUXB_PIN=1; GPIO_P3_SetMode(GPIO_Pin_2|GPIO_Pin_6, GPIO_Mode_Input_HIP); \
  GPIO_SetPullUp(GPIO_Port_3, GPIO_Pin_2|GPIO_Pin_6, 1);

#define EEPROM_WP  P13
#define EEPROM_WP_INIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Output_PP)
#define EEPROM_WP_DEINIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Input_HIP); EEPROM_WP = 0;

// there is also PWM pin init (1.0) in PWM_Init

#endif
