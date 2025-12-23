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
#define DEBUG_PRINTF(...)  printf(__VA_ARGS__)
#else
#define DEBUG_PRINTF(...)
#endif

// if set, double the PWM frequency at the expense of 1 bit of precision
#define RATE_2X

// **** pinout ****
#if defined(REAL_MCU_STC8H1K17)
// STC8H1K17 chip - what's on PCB
#define LED       P12
#define LED_INIT()   GPIO_P1_SetMode(GPIO_Pin_2, GPIO_Mode_Output_PP)
#define CHIP_MAGIC  0xF737
#define I2C_HW_PINS_INIT() \
  GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_InOut_QBD); /* SDA */ \
  GPIO_P1_SetMode(GPIO_Pin_5, GPIO_Mode_Output_PP); /* SCL */
#define I2C_HW_PINS_DEINIT() \
  GPIO_P1_SetMode(GPIO_Pin_4|GPIO_Pin_5, GPIO_Mode_Input_HIP); P14 = 0; P15 = 0;

#define EEPROM_WP  P13
#define EEPROM_WP_INIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Output_PP)
#define EEPROM_WP_DEINIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Input_HIP); EEPROM_WP = 0;

#elif defined(REAL_MCU_STC8H1K17T)
// STC8H1K17T chip - accidentally installed in rev1
// This one has same pinout on right side, but different on left
//   Pin      1   2   3   4   5    6   7   8    9   10
//   K17     P12 P13 P14 P15 P16  P17 P54 VCC  P55 GND
//   K17T    P14 P15 P16 P17 P13 Vcap P54 VCC Vref GND
#  define LED       P14
#  define LED_INIT()   GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_Output_PP)
#  define CHIP_MAGIC  0xF847

#define I2C_SDA   P16
#define I2C_SCL   P17
#define I2C_SW_PINS_INIT() \
  GPIO_P1_SetMode(GPIO_Pin_6, GPIO_Mode_InOut_QBD); /* SDA */ \
  GPIO_P1_SetMode(GPIO_Pin_7, GPIO_Mode_Output_PP); /* SCL */
#define I2C_SW_PINS_DEINIT() \
  GPIO_P1_SetMode(GPIO_Pin_6|GPIO_Pin_7, GPIO_Mode_Input_HIP); P14 = 0; P15 = 0;

#define EEPROM_WP  P15
#define EEPROM_WP_INIT() GPIO_P1_SetMode(GPIO_Pin_5, GPIO_Mode_Output_PP)
#define EEPROM_WP_DEINIT() GPIO_P1_SetMode(GPIO_Pin_5, GPIO_Mode_Input_HIP); EEPROM_WP = 0;

#define SOFTWARE_I2C

#else
#error Unknown chip type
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

// there is also PWM pin init (1.0) in PWM_Init

#endif

extern int x;
