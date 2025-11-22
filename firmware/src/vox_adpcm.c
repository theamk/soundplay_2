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

#include <vox_adpcm.h>

__CODE int16_t dialogic_ima_step[49] = {
  16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
  50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143,
  157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449,
  494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552
};

__CODE int adpcm_index_table[16] = {
  -1, -1, -1, -1, 2, 4, 6, 8,
  -1, -1, -1, -1, 2, 4, 6, 8
};

uint8_t di_low_nibble = 0; // if non-zero, need to decode low nibble
static uint8_t di_predictor = 0;
static int8_t di_index = 0;
static int16_t di_output = 0;

void vox_adpcm_init() {
  di_predictor = 0;
  di_index = 0;
  di_low_nibble = 0;
  di_output = 0;
}

// see: https://forums.nesdev.org/viewtopic.php?t=3881
// modified by: https://wiki.multimedia.cx/index.php/Dialogic_IMA_ADPCM
int16_t vox_adpcm_decode(uint8_t val) {
  if (di_low_nibble) {
    // low nibble second
    di_low_nibble = 0;
    val = val & 0xF;
  } else {
    // high nibble first
    di_low_nibble = 1;
    val = val >> 4;
  }

  int16_t step = dialogic_ima_step[di_index];

  di_index += adpcm_index_table[val];
  if (di_index > 48) { di_index = 48; }
  if (di_index < 0) { di_index = 0; }

  int16_t delta = step >> 3;
  if (val & 4) delta += step;
  if (val & 2) delta += (step >> 1);
  if (val & 1) delta += (step >> 2);

  if (val & 8) di_output -= delta;
  else         di_output += delta;

  if (di_output > 2047) { di_output = 2047; }
  if (di_output < -2048) { di_output = 2048; }

  return di_output;
}
