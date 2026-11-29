#include "fw_hal.h"
#include "common.h"
#include "hw.h"

#include "hdrec.h"
#include "playback.h"

#include "vox_adpcm.h"

// How often to print stats, units of 40Hz
#define STAT_INTERVAL   20

// buffer, shared between voice and serial comms
__xdata uint8_t buffer[BUFFER_SIZE];

uint16_t delay_samples = 0;

#define CHUNK_SIZE              32
#define NUM_CHUNKS              (BUFFER_SIZE / CHUNK_SIZE)

// Interface for buffer.. the buffer itself is refilled in main() loop
__data uint8_t buff_chunk_pos = 0;           // position within current chunk (0-31)
__data volatile uint8_t buff_chunk_playing = 0;  // total chunks consumed (wraps at 256)
__data volatile uint8_t buff_chunk_ready = 0;    // total chunks loaded (wraps at 256)
__data volatile uint8_t buff_enabled = 0;
__data volatile uint8_t  buff_total_samples_b1 = 0; // low byte
__data volatile uint16_t buff_total_samples_b23 = 0; // next 2 bytes


__data uint8_t track_mode; // 1=unsigned u8, 2=vox-adpcm (4 bits/sample)
__data uint32_t track_end;
__data uint32_t track_read_pos = 0; // flash reading position

volatile __data uint8_t timer1 = 1;
volatile __data uint8_t stat_timer = 0; // decreased @ 40Hz
volatile __data uint8_t pause_timer = 0; // decreased @ 40Hz, only when non-zero
volatile __data uint8_t overruns = 0;

__data uint8_t aux_out_mode = AUX_OUT_OFF;
__data uint8_t aux_tick_counter = 0;

INTERRUPT(Timer0_Routine, EXTI_VectTimer0)
{
  if (--timer1 == 0) {
    timer1 = 200; // reload, every 40Hz
    if (pause_timer) { pause_timer--; }
    stat_timer--;
  }

  if (!buff_enabled) {
    return;
  }

  // Calculate absolute position in buffer from chunk and position within chunk
  // This is only fast enough because it becomes logical shifts and AND's after optimization.
  uint16_t sample_offset = (buff_chunk_playing % NUM_CHUNKS) * CHUNK_SIZE + buff_chunk_pos;
  uint8_t dc8 = buffer[sample_offset];

  if (track_mode == 2) {
    // vox compression
    int16_t dc16 = vox_adpcm_decode(buffer[sample_offset]);
    dc8 = (dc16 + 2048) >> 4; // offset by 2048, shift into 8 bits
  };
  // in track_mode=1, no compression, raw unsigned values

  uint8_t sw2_save = P_SW2; // preserve SXFX_* state
#ifdef RATE_2X
  PWMA_PWM1_SetCaptureCompareValue((uint16_t)(dc8 >> 1));
#else
  PWMA_PWM1_SetCaptureCompareValue((uint16_t)dc8);
#endif
  P_SW2 = sw2_save;

  if ((track_mode != 2) || vox_adpcm_should_advance()) {
    buff_chunk_pos++;
    if (buff_chunk_pos >= CHUNK_SIZE) {
      buff_chunk_pos = 0;
      buff_chunk_playing++;
      // Check if next chunk is ready
      if (buff_chunk_playing == buff_chunk_ready) {
        overruns++;
      }
    }

    if (!buff_total_samples_b1--) {
      if (!buff_total_samples_b23--) {
        // done!
        buff_enabled = 0;
        AMP_OFF = 1;  // disable amp
        aux_enable(0);
        aux_tick_counter = 0;
      }
    }
  }

  if (timer1 == 0) {
    LED = !LED;

    if (aux_out_mode == AUX_OUT_PULSE_ONCE) {
      if (aux_tick_counter) {
        aux_tick_counter--;
      }
      if (aux_tick_counter == 0) {
        aux_enable(0);
      }
    } else if (aux_out_mode == AUX_OUT_BLINK) {
      aux_tick_counter = (aux_tick_counter + 1) & 0x07; // 0..7 at 40Hz
      aux_enable(aux_tick_counter < 4);
    }
  }
}

void maybe_reload_buffers() {
  // Load 32-byte chunks one at a time as they become available.
  // Keep buff_chunk_ready ahead of buff_chunk_playing to ensure data is available.
  // Both counters wrap at 256 (every 8KB of data, ~1 sec), so compare their difference, not values.
  while ((uint8_t)(buff_chunk_ready - buff_chunk_playing) < NUM_CHUNKS) {
    uint8_t chunk_idx = buff_chunk_ready % NUM_CHUNKS;
    uint16_t chunk_offset = chunk_idx * CHUNK_SIZE;
    EEPROM_read(track_read_pos, &buffer[chunk_offset], CHUNK_SIZE);
    track_read_pos += CHUNK_SIZE;
    buff_chunk_ready++;
  }

  if (stat_timer == 0) {
    stat_timer = STAT_INTERVAL;
    DEBUG_PRINTF("Progress: enable=%d, bcp=%u, chunks=%u/%u, read_pos=%lld, ovr=%d\n",
              buff_enabled, buff_chunk_pos, buff_chunk_playing, buff_chunk_ready,
              track_read_pos, overruns);
    if (overruns) {
      UART1_TxString("ERROR buffer overrun, EEPROM too slow\n");
      overruns = 0;
    }
  }
}

void stop_playback() {
  // Same as end-of-track in Timer0_Routine. Disable first, so interrupt handler stops touching state.
  buff_enabled = 0;
  AMP_OFF = 1;  // disable amp
  aux_enable(0);
  aux_tick_counter = 0;
  DEBUG_PRINTF("Playback stopped\n");
}

uint8_t select_track_from_hdrec_buffer() {
  DEBUG_PRINTF("Start playback, trig=0x%X, trig_flags=0x%lX, track=%d, start=0x%lX, size=%ld, track_flags=0x%X\n",
      hdrec_trig_event, hdrec_trig_flags, hdrec_track_num, hdrec_track_start, hdrec_track_len, hdrec_track_flags & 0xF);
  track_mode = hdrec_track_flags & 0x03;
  if (track_mode != 1 && track_mode != 2) {
    DEBUG_PRINTF("Skipping unsupported compression flags=0x%X\n", hdrec_track_flags);
    return 0;
  }

  track_read_pos = hdrec_track_start;
  track_end = hdrec_track_len + track_read_pos;
  aux_out_mode = (uint8_t)((hdrec_trig_flags >> TRIG_FLAGS_AUX_OUT_SHIFT) & TRIG_FLAGS_AUX_OUT_MASK);
  aux_tick_counter = 0;

  if (aux_out_mode == AUX_OUT_CONTINUOUS) {
    aux_enable(1);
  } else if (aux_out_mode == AUX_OUT_PULSE_ONCE) {
    aux_enable(1);
    aux_tick_counter = 10; // 10 ticks at 40Hz = 0.25s
  } else if (aux_out_mode == AUX_OUT_BLINK) {
    aux_enable(1);
    aux_tick_counter = 0;
  } else {
    aux_enable(0);
  }

  uint32_t mem_end = eeprom_size_kb * 1024ULL;
  // Check sum and both components separately to prevent integer overflows.
  if ((track_read_pos > mem_end) || (hdrec_track_len > mem_end) || (track_end > mem_end)) {
    DEBUG_PRINTF("Skipping invalid track len\n");
    return 0;
  }

  buff_chunk_pos = 0;
  buff_chunk_playing = 0;
  buff_chunk_ready = 0;
  buff_total_samples_b1 = (hdrec_track_len & 0xff);
  buff_total_samples_b23 = (hdrec_track_len >> 8) & 0xffff;
  vox_adpcm_init();

  maybe_reload_buffers(); // pre-read chunks
  buff_enabled = 1; // start sending data
  stat_timer = STAT_INTERVAL;
  SYS_Delay(1); // Wait for first few samples for DAC to warm up
  AMP_OFF = 0;  // enable amp
  return 1;
}
