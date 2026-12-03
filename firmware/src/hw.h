#ifndef __HW_H__
#define __HW_H__

// Trigger inputs, bits 0..3 are A..D down, 4,5 are A, B up, 6 is TEST button down
extern volatile uint8_t trig_event;
// Current value of trigger inputs, bit0=A, bit3=D, etc.. Inverted, so default is 0.
uint8_t get_trigger_input();

// Forget inputs which happened before normal operation started (e.g. serial traffic in loader mode).
// Call before enabling interrupts.
void clear_pending_inputs();

// power-down everything we can and sleep until trig_event becomes non-zero
void sleep_until_trig_event();

void aux_enable(uint8_t enable);

#if defined(PCB_REV1) || defined(PCB_REV1_K17T)
// ***************************************************************************
// ***************************************************************************
// ********************         REVISION 1 PINOUT         ********************
// ***************************************************************************
// ***************************************************************************

#if defined(PCB_REV1)          // Proper chip, STC8H1K17
#define LED       P12
#define LED_INIT()   GPIO_P1_SetMode(GPIO_Pin_2, GPIO_Mode_Output_PP)
#define CHIP_MAGIC  0xF737
#define HW_VERSION  "rev1"   // Reported in boot message
#define I2C_HW_PINS_INIT() \
  GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_InOut_QBD); /* SDA P14 */ \
  GPIO_P1_SetMode(GPIO_Pin_5, GPIO_Mode_Output_PP); /* SCL P15*/
#define I2C_HW_PINS_DEINIT() \
  GPIO_P1_SetMode(GPIO_Pin_4|GPIO_Pin_5, GPIO_Mode_Input_HIP); P14 = 0; P15 = 0;

#define EEPROM_WP  P13
#define EEPROM_WP_INIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Output_PP)
#define EEPROM_WP_DEINIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Input_HIP); EEPROM_WP = 0;

#elif defined(PCB_REV1_K17T)   // Incorrect chip STC8H1K17T
// STC8H1K17T chip - accidentally installed in some rev1 board
// This one has same pinout on right side, but different on left
//   Pin      1   2   3   4   5    6   7   8    9   10
//   K17     P12 P13 P14 P15 P16  P17 P54 VCC  P55 GND
//   K17T    P14 P15 P16 P17 P13 Vcap P54 VCC Vref GND
#  define LED       P14
#  define LED_INIT()   GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_Output_PP)
#  define CHIP_MAGIC  0xF847
#  define HW_VERSION  "rev1-k17t"   // Reported in boot message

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

#endif // end of chip switch, now common settings

#define AMP_OFF   P37
#define AMP_OFF_INIT() GPIO_P3_SetMode(GPIO_Pin_7, GPIO_Mode_Output_PP)

// hardware on/off switch, 0=LOOP, 1=ONCE. Unused.
#define LOOP_SWITCH P35
#define LOOP_SWITCH_INIT() LOOP_SWITCH = 1; GPIO_P3_SetMode(GPIO_Pin_5, GPIO_Mode_InOut_QBD)

#define TEST_BTN  P33       // INT1, unlabeled button
#define TEST_BTN_INIT() TEST_BTN = 1; GPIO_P3_SetMode(GPIO_Pin_3, GPIO_Mode_InOut_QBD)

#define TRIG_A   P32       // INT0, labeled AUX_A
#define TRIG_B   P36       // INT2, labeled AUX_B
// For noise immunity reasons, enable pull-up on AUXA/AUXB
#define TRIG_INIT() \
  TRIG_A=1; TRIG_B=1; GPIO_P3_SetMode(GPIO_Pin_2|GPIO_Pin_6, GPIO_Mode_Input_HIP); \
  GPIO_SetPullUp(GPIO_Port_3, GPIO_Pin_2|GPIO_Pin_6, 1);


#elif defined(PCB_REV2)
// ***************************************************************************
// ***************************************************************************
// ********************         REVISION 2 PINOUT         ********************
// ***************************************************************************
// ***************************************************************************

#define LED       P12
#define LED_INIT()   GPIO_P1_SetMode(GPIO_Pin_2, GPIO_Mode_Output_PP)
#define CHIP_MAGIC  0xF737
#define HW_VERSION  "rev2"   // Reported in boot message
#define I2C_HW_PINS_INIT() \
  GPIO_P1_SetMode(GPIO_Pin_4, GPIO_Mode_InOut_QBD); /* SDA */ \
  GPIO_P1_SetMode(GPIO_Pin_5, GPIO_Mode_Output_PP); /* SCL */
#define I2C_HW_PINS_DEINIT() \
  GPIO_P1_SetMode(GPIO_Pin_4|GPIO_Pin_5, GPIO_Mode_Input_HIP); P14 = 0; P15 = 0;

#define EEPROM_WP  P13
#define EEPROM_WP_INIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Output_PP)
#define EEPROM_WP_DEINIT() GPIO_P1_SetMode(GPIO_Pin_3, GPIO_Mode_Input_HIP); EEPROM_WP = 0;

#define AMP_OFF   P11
#define AMP_OFF_INIT() GPIO_P1_SetMode(GPIO_Pin_1, GPIO_Mode_Output_PP)

#define TRIG_A   P32  // INT0
#define TRIG_B   P33  // INT1
#define TRIG_C   P37  // INT3
#define TRIG_D   P30  // INT4, also programming
// For noise immunity reasons, enable pull-up on all inputs
#define TRIG_INIT() \
  TRIG_A=1; TRIG_B=1; TRIG_C=1; TRIG_D=1; \
  GPIO_P3_SetMode(GPIO_Pin_2|GPIO_Pin_3|GPIO_Pin_7|GPIO_Pin_0, GPIO_Mode_Input_HIP);  \
  GPIO_SetPullUp(GPIO_Port_3, GPIO_Pin_2|GPIO_Pin_3|GPIO_Pin_7|GPIO_Pin_0, 1);

#define TEST_BTN  P36  // INT2
#define TEST_BTN_INIT() TEST_BTN = 1; GPIO_P3_SetMode(GPIO_Pin_6, GPIO_Mode_InOut_QBD)

#define AUX_nOUT   P35
#define AUX_nOUT_INIT() AUX_nOUT = 1; GPIO_P3_SetMode(GPIO_Pin_5, GPIO_Mode_Output_PP)

#else
#error Unknown chip type
#endif // chip type

// ***************************************************************************
// ********************           COMMON PINOUT           ********************
// ***************************************************************************

// Audio out is P10

void PWM_Init();
void Timer0_Init();
void GPIO_Init();

#endif
