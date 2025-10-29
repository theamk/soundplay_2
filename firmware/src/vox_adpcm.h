
// decoder for "vox" file format,
// a.k.a. Dialogic IMA ADPCM
// See: https://wiki.multimedia.cx/index.php/Dialogic_IMA_ADPCM

// why dialogic variant and not IMA one?
// because it deals with 12-bit numbers, so overflow detection is very easy.

#include <fw_types.h>

extern uint8_t di_low_nibble;

void vox_adpcm_init();

// decode single OKI ADPCM value
// retur 12-bit sample, -2047..2047
int16_t vox_adpcm_decode(uint8_t val);

// return true if should advance to next input byte
#define vox_adpcm_should_advance()  (di_low_nibble == 0)
