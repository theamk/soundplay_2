#include "fw_hal.h"
#include "common.h"
#include "hw.h"

volatile uint8_t trig_event = 0;

#if defined(PCB_REV1) || defined(PCB_REV1_K17T)

INTERRUPT(Int0_Routine, EXTI_VectInt0) { trig_event |= (1<<0); }
INTERRUPT(Int1_Routine, EXTI_VectInt1) { trig_event |= (1<<6); }
INTERRUPT(Int2_Routine, EXTI_VectInt2) { trig_event |= (1<<1); }
// No support for pin A/B
INTERRUPT(Int3_Routine, EXTI_VectInt3) {}
INTERRUPT(Int4_Routine, EXTI_VectInt4) {}

inline static void _Interrupt_Init() {
  // SETUP_BTN is P33, a.k.a INT1. Enable interrupt
  EXTI_Int1_SetTrigByFall;  EXTI_Int1_SetIntState(1);
  // AUX_A is P32, a.k.a INT0. Enable it too
  EXTI_Int0_SetTrigByFall;  EXTI_Int0_SetIntState(1);
  // AUX_B is P36, a.k.a INT2. This one only supports falling edge.
  EXTI_Int2_SetIntState(1);
}

uint8_t get_trigger_input() {
  return
    (TRIG_A ? 0 : (1 << 0)) |
    (TRIG_B ? 0 : (1 << 1));
}

void aux_enable(uint8_t enabled) { (void)enabled; }

#elif defined(PCB_REV2)

INTERRUPT(Int0_Routine, EXTI_VectInt0) {
  if (P32) { trig_event |= (1<<4); } else { trig_event |= (1<<0); }
}
INTERRUPT(Int1_Routine, EXTI_VectInt1) {
  if (P33) { trig_event |= (1<<5); } else { trig_event |= (1<<1); }
}
INTERRUPT(Int2_Routine, EXTI_VectInt2) { trig_event |= (1<<6); }
INTERRUPT(Int3_Routine, EXTI_VectInt3) { trig_event |= (1<<2); }
INTERRUPT(Int4_Routine, EXTI_VectInt4) { trig_event |= (1<<3); }

inline static void _Interrupt_Init() {
  // TRIG_A and TRIG_B can be triggered on both
  EXTI_Int0_SetTrigByBoth;  EXTI_Int0_SetIntState(1);
  EXTI_Int1_SetTrigByBoth;  EXTI_Int1_SetIntState(1);
  // TEST, TRIG_C and TRIG_D is falling edge only
  EXTI_Int2_SetIntState(1);
  EXTI_Int3_SetIntState(1);
  EXTI_Int4_SetIntState(1);
}

uint8_t get_trigger_input() {
  return
    (TRIG_A ? 0 : (1 << 0)) |
    (TRIG_B ? 0 : (1 << 1)) |
    (TRIG_C ? 0 : (1 << 2)) |
    (TRIG_D ? 0 : (1 << 3));
}

void aux_enable(uint8_t enable) {
  AUX_nOUT = !enable;
}

#else
#error Unknown chip type
#endif

void PWM_Init() {
    // Set GPIO pins output mode P10 -> PWMA.1P
    GPIO_P1_SetMode(GPIO_Pin_0, GPIO_Mode_Output_PP);
    // Turn off PWMA.1 before change its mode
    PWMA_PWM1_SetPortState(HAL_State_OFF);
    PWMA_PWM1N_SetPortState(HAL_State_OFF);
    // Set PWMA.1 port direction output
    PWMA_PWM1_SetPortDirection(PWMB_PortDirOut);
    // Set PWMA.1 output low voltage when counter is less than target value
    PWMA_PWM1_ConfigOutputMode(PWM_OutputMode_PWM_HighIfLess);
    // Enable comparison value preload to make duty cycle changing smooth
    PWMA_PWM1_SetComparePreload(HAL_State_ON);
    // Turn on PWMA.1
    PWMA_PWM1_SetPortState(HAL_State_ON);

    // Set PWM frequency to 16kHz, Fpwm = SYSCLK / (PWMx_PSCR + 1) / (PWMx_ARR + 1)
    // You will hear obvious noise if PWM frequency is less than 12kHz
    PWMA_SetPrescaler(0);
    // PWM width = Period + 1 (side alignment), or AutoReloadPeriod * 2 (center alignment)
#ifdef RATE_2X
    PWMA_SetPeriod(0x7F);   // 7 bit, 128KHz
#else
    PWMA_SetPeriod(0xFF);   // 8 bit, 64KHz
#endif
    // Counter direction, down:from [PWMA_ARRH,PWMA_ARRL] to 0
    PWMA_SetCounterDirection(PWM_CounterDirection_Down);
    // Enable preload on reload-period
    PWMA_SetAutoReloadPreload(HAL_State_ON);
    // Enable output on PWMA.1P
    PWMA_SetPinOutputState(PWM_Pin_1, HAL_State_ON);
    // Set PWMA.1 alternative ports to P1.0 and P1.1
    PWMA_PWM1_SetPort(PWMA_PWM1_AlterPort_P10_P11);
    // Enable overall output
    PWMA_SetOverallState(HAL_State_ON);
    // Start counter
    PWMA_SetCounterState(HAL_State_ON);
}

#define SAMPLE_RATE     8000UL
#define TIMER0_RELOAD   (0xFFFFUL - ((uint32_t)__CONF_FOSC / SAMPLE_RATE))

void Timer0_Init() {
    // Same as FwLib TIM_Timer0_Config(HAL_State_ON, TIM_TimerMode_16BitAuto, 8000), but with reload value
    // computed at compile time (avoids linking fw_tim.c, ~1KB). With 16.384MHz clock, 0xFFFF - 2048 = 0xF7FF.
    TIM_Timer0_Set1TMode(HAL_State_ON);
    TIM_Timer0_SetMode(TIM_TimerMode_16BitAuto);
    TIM_Timer0_SetInitValue((uint8_t)(TIMER0_RELOAD >> 8), (uint8_t)(TIMER0_RELOAD & 0xFF));
    EXTI_Timer0_SetIntState(HAL_State_ON);
    EXTI_Timer0_SetIntPriority(EXTI_IntPriority_High);
    EXTI_Global_SetIntState(HAL_State_ON);
    TIM_Timer0_SetRunState(HAL_State_ON);
}

void GPIO_Init() {
  LED = 1; // blink on boot
  LED_INIT(); // LED

  AMP_OFF = 1; // turn off amp
  AMP_OFF_INIT();

  TEST_BTN_INIT();
  TRIG_INIT();

#if !(defined(PCB_REV1) || defined(PCB_REV1_K17T))
  AUX_nOUT_INIT();
#endif

  _Interrupt_Init();
}

void clear_pending_inputs() {
  // Input interrupts are enabled in GPIO_Init(), but interrupts are globally disabled until Timer0_Init().
  // Edges seen before that stay latched in interrupt flags and fire as soon as interrupts are enabled.
  // On rev2, TRIG_D is also the UART RX pin, so every byte received in loader mode (including the QUIT
  // command which resumes normal operation) is such an edge: it would start FALL_D track right away.
  IE0 = 0;  // INT0 flag
  IE1 = 0;  // INT1 flag
  AUXINTIF &= (uint8_t)~((1 << 4) | (1 << 5) | (1 << 6));  // INT2IF, INT3IF, INT4IF
  trig_event = 0;
}

void sleep_until_trig_event() {
  LED = 0;
  EEPROM_Shutdown();
  aux_enable(0);
  PWMA_PWM1_SetCaptureCompareValue(0);
  SYS_Delay(10); // pass few PWM cycles

  while (1) {
    SYS_Delay(5); // If multiple inputs changed, give signal time to propagate
    uint8_t trig_inputs = get_trigger_input();
    DEBUG_PRINTF("Sleep TRIG=0x%X EVT=0x%X\n", trig_inputs, trig_event);
    if (trig_event) { break; }
    PCON = 0x02; // go to to sleep mode
  }
  EEPROM_Init();
}
