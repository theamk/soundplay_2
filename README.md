Sound Player "2" (MCU-based version)

(Replaced of "isd1820_v2", but it's no longer based on ISD1820 chip)

Revision 1
----------
All-new design - STC8 MCU, eeprom, and audio amp
Audio amp allows smaller speaker without volume concerns
Audio amp also requires volume regulator

Order notes 2025-10-13:
- ordered 5x, prototype.
- did not mount 0.100 connectors to save cost
- $35.58 total (green, lead-free)
  - $3.10 PCB, $32.48 assembly: $15.00 extended part fee (5x), $6.25 parts (estimated)
- Final price: $31.75 (+$3.30 shipping, +$1.87 tax, -$9.00 SMT coupon)
- Cancelled due to problem

A problem:
- U2, C42421786, "0.1% 1-Channel 1.5W×1@8Ω 2mA 3V~6V 80dB Class AB Differential SOP-8 Audio Amplifiers ROHS"
  is SOP-8 package, but the footprint is Package_SO:SOIC-8_5.3x5.3mm_P1.27mm
  Replaced footprint with Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
Replaced with:
  C517270, LPA8003S, "-68dB 0.123% 1-Channel 1.8W×1@8Ω 2.5V~5.5V 3mA SOIC-8 Audio Amplifiers ROHS"
  Isd=0.1uA min, 2uA "typ" - more than MCU, but this is not supposed to be low-power device anyway..

Order notes 2025-10-15:
- ordered 5x, prototype.
- did not mount 0.100 connectors to save cost
- $35.57 total (green, lead-free)
  - $3.10 PCB, $32.47 assembly: $15.00 extended part fee (5x), $6.43 parts
- Final price: $31.74 (+$3.30 shipping, +$1.87 tax, -$9.00 SMT coupon)
- Estimated price for 30x: 15/30 + (3.10 + 6.43)/5 = $2.40 ea (+ speaker)

Testing notes:
- Power consumtion is good
  - Can get up to 2.8.uA in sleep mode, years on AAA batteries

- Part selection has some bugs, but fixable
  - Tried 2 speakers:
     20mm dia/15mm pin spacing - ok, very distored on high volumes
     35mm dia/20mm pin spacing - much better at any volume, worth extra $
     Got 100x pack of 35mm speakers, they have thicker pins which barely fit
     TODO increase speaker pin hole diameter
     TODO add "+" marker (does not matter too much, but let's be consistent)
  - I've accidentally ordered STC8H1K17T instead of STC8H1K17
     Turns out they have different pinout of left side (I2C port)!
     Lucky for me, they ran out of -T model, and 2/5 board had part I want
     Also, nothing that software can't fix
     TODO Fix MCU part number

- Volume control is very bad
  - Volume control pot is backwards (clockwise to make quieter)
  - Volume control pot stop is too soft -> hard to use (known problem for this model)
  - Volume control pot is linear -> almost impossible to do super-quiet (could be because gain is too high)
  - TODO: fix somehow
     - At the very least, decrease opeamp feedback to 12K to get reasoanable range
     - Alternative: a 3/4 position switch
     - Alternative: no volume control at all, fix gain at max no-clip volume, decrease in software
     - Idea: make it 3-position switch, make loop/once a 3-pos switch as well to have fewer diff parts

- Audio processing is oscillating
    Default setup:
     - Gain too high: clipping stars at 20%-25% of the volume potentiometer position
  -  - There is oscillation at audio amp output
       - depends on output level, at 0/max, could be as high as 200-500mV P-P
  - Test 1: replace 47K feedback with 20K + 5(nF?pF?) in parallel
       (Goal was 20K + 2nF in parallel (3978Hz cutoff) but did not have that capacitor on-hand)
       Enabled "RATE_2K" mode which only has 7 bit of data but runs PWM @128 KHz
       Measuring on battery power (3.9V according to my scope, ~30mV/LSB)
         After PWM filter, 0..3.5V output, with noise: 128KHz sawtooth @ 110mV amplitude
            (that's 4LSBs, or 5 effective bits)
         Volume control is more useful: clipping starts at 45% or so
            (for sine wave; subjectively, with complex clips, can set to 80% or more for overdrive)
         Still output oscillation: ~19KHz, ~0.6V (very similar to unmodified circuit)
       UPDATE: seems like a scope artifact? Shape changes with time/div settings, and if I put digital
       PWM on ch 2, it appears with same frequency (~19KHz or more). There is something there, but i cannot
       tell what until I get the better scope.
  - Test 2: replace 47K feedback with 12K
       This brings op-amp gain to <1, and should prevent any oscillation, esp given datasheet claims "unity-gain stable"
       Measuring on battery power (3.9V according to my scope)
         Clipping starts at 55%-60% of volume control
         Output oscillation still exists, but different: ~66KHz @ 1V
         ... it's a raw PWM signal... not output oscillation
       Re-uploaded RATE_2X mode...
       Also using RATE_2K mode (based on previous tests, I think I will keep it always)
       Looks like scope glitch, see "Test 1"
  - Idea: maybe 1.2K pre-filter to 2.2K (this increases cutoff to 2192Hz, so we'll have -6dB @ 4KHz)
  - TODO adjust feedback circuit just in case: add feedback cap

- Maybe make A/B inputs more robust?
  - For example add diode (and series resistance) so one can power through them.
    - This will allow compatibility with sequencers if we invert levels in software (and get pull-downs)
