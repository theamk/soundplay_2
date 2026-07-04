#include "fw_hal.h"
#include "common.h"
#include "hw.h"

#include "hdrec.h"
#include "playback.h"

#include "vox_adpcm.h"


// buffer, shared between voice and serial comms
__xdata uint8_t buffer[BUFFER_SIZE];

__data uint8_t dc8 = 0;

uint16_t delay_samples = 0;

// Interface for buffer.. the buffer itself is refilled in main() loop
__data uint16_t buff_pos = 0;
__data volatile uint8_t buff1_empty = 0;
__data volatile uint8_t buff2_empty = 0;
__data volatile uint8_t buff_enabled = 0;
__data volatile uint8_t  buff_total_samples_b1 = 0; // low byte
__data volatile uint16_t buff_total_samples_b23 = 0; // next 2 bytes

__data uint8_t track_mode; // 1=unsigned u8, 2=vox-adpcm (4 bits/sample)
__data uint32_t track_end;
__data uint32_t track_read_pos = 0; // flash reading position

volatile __data uint8_t timer1 = 1;
volatile __data uint8_t stat_timer = 0; // decreased @ 40Hz
volatile __data uint8_t overruns = 0;

INTERRUPT(Timer0_Routine, EXTI_VectTimer0)
{
  if (--timer1 == 0) {
    stat_timer--;
    timer1 = 200; // reload, every 40Hz

    if (buff_enabled) { LED = !LED; };
  }

  if (!buff_enabled) {
    return;
  }

  if (track_mode == 2) {
    // vox compression
    int16_t dc16 = vox_adpcm_decode(buffer[buff_pos]);
    dc8 = (dc16 + 2048) >> 4; // offset by 2048, shift into 8 bits
  } else {
    // No compression, raw unsigned values
    dc8 = buffer[buff_pos];
  }
  uint8_t sw2_save = P_SW2; // preserve SXFX_* state
#ifdef RATE_2X
  PWMA_PWM1_SetCaptureCompareValue((uint16_t)(dc8 >> 1));
#else
  PWMA_PWM1_SetCaptureCompareValue((uint16_t)dc8);
#endif
  P_SW2 = sw2_save;

  if ((track_mode != 2) || vox_adpcm_should_advance()) {
    buff_pos++;
    if (buff_pos == (BUFFER_SIZE >> 1)) {
      buff1_empty = 1;
      if (buff2_empty) { overruns += 1; }
    } else if (buff_pos == BUFFER_SIZE) {
      buff2_empty = 1;
      if (buff1_empty) { overruns += 1; }
      buff_pos = 0;
    }

    if (!buff_total_samples_b1--) {
      if (!buff_total_samples_b23--) {
        // done!
        buff_enabled = 0;
        AMP_OFF = 1;  // disable amp
      }
    }
  }
}

void maybe_reload_buffers() {
  // Reload buffers
  if (buff1_empty) {
    EEPROM_read(track_read_pos, &buffer[0], (BUFFER_SIZE >> 1));
    buff1_empty = 0;
    track_read_pos += (BUFFER_SIZE >> 1);
  }
  if (buff2_empty) {
    EEPROM_read(track_read_pos, &buffer[(BUFFER_SIZE >> 1)], (BUFFER_SIZE >> 1));
    buff2_empty = 0;
    track_read_pos += (BUFFER_SIZE >> 1);
  }
  if (stat_timer == 0) {
    stat_timer = STAT_INTERVAL;
    DEBUG_PRINTF("Progress: be=%d, bp=%u, bts=%u+%u, trp=%lld, ovr=%d\n",
              buff_enabled, buff_pos, buff_total_samples_b23, buff_total_samples_b1,
              track_read_pos, overruns);
    if (overruns) {
      UART1_TxString("ERROR buffer overrun, EEPROM too slow\n");
      overruns = 0;
    }
  }
}

uint8_t select_track_for_event(uint8_t wanted_event) {
  hdrec_reset();
  while (1) {
    if (!hdrec_next_trigger()) {
      DEBUG_PRINTF("No track found for event 0x%X\n", wanted_event);
      return 0;
    }
    if (hdrec_trig_event == wanted_event) {
      break;
    }
  }
  return select_track_from_hdrec_buffer();
}

uint8_t select_track_from_hdrec_buffer() {
  DEBUG_PRINTF("Start playback, event=0x%X, trig_flags=0x%lX, track=%d, start=0x%lX, size=%ld, track_flags=0x%X\n",
      hdrec_trig_event, hdrec_trig_flags, hdrec_track_num, hdrec_track_start, hdrec_track_len, hdrec_track_flags & 0xF);
  track_mode = hdrec_track_flags & 0x03;
  if (track_mode != 1 && track_mode != 2) {
    DEBUG_PRINTF("Skipping unsupported compression flags=0x%X\n", hdrec_track_flags);
    return 0;
  }

  track_read_pos = hdrec_track_start;
  track_end = hdrec_track_len + track_read_pos;
  uint32_t mem_end = eeprom_size_kb * 1024ULL;
  // Check sum and both components separately to prevent integer overflows.
  if ((track_read_pos > mem_end) || (hdrec_track_len > mem_end) || (track_end > mem_end)) {
    DEBUG_PRINTF("Skipping invalid track len\n");
    return 0;
  }

  buff_pos = 0;
  buff1_empty = 1;
  buff2_empty = 1;
  buff_total_samples_b1 = (hdrec_track_len & 0xff);
  buff_total_samples_b23 = (hdrec_track_len >> 8) & 0xffff;
  vox_adpcm_init();

  maybe_reload_buffers(); // pre-read buffers
  buff_enabled = 1; // start sending data
  stat_timer = STAT_INTERVAL;
  SYS_Delay(1); // Wait for first few samples for DAC to warm up
  AMP_OFF = 0;  // enable amp
  return 1;
}
