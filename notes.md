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
- U2, C42421786, "0.1% 1-Channel 1.5W×1@8Ω 2mA 3V\~6V 80dB Class AB Differential SOP-8 Audio Amplifiers ROHS"
  is SOP-8 package, but the footprint is Package_SO:SOIC-8_5.3x5.3mm_P1.27mm
  - Replaced footprint with Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
  - Replaced part with:
    C517270, LPA8003S, "-68dB 0.123% 1-Channel 1.8W×1@8Ω 2.5V~5.5V 3mA SOIC-8 Audio Amplifiers ROHS"
    - Isd=0.1uA min, 2uA "typ" - more than MCU, but this is not supposed to be low-power device anyway..

## Order notes 2025-10-15:
- ordered 5x, prototype.
- did not mount 0.100 connectors to save cost
- $35.57 total (green, lead-free)
  - $3.10 PCB, $32.47 assembly: $15.00 extended part fee (5x), $6.43 parts
- Final price: $31.74 (+$3.30 shipping, +$1.87 tax, -$9.00 SMT coupon)
- Estimated price for 30x: 15/30 + (3.10 + 6.43)/5 = $2.40 ea (+ speaker)

Testing notes:
- Power consumtion is good
  - Can get up to 2.8uA in sleep mode, years on AAA batteries

- Part selection has some bugs, but fixable
  - Tried 2 speakers:
      - 20mm dia/15mm pin spacing - ok, very distored on high volumes
      - 35mm dia/20mm pin spacing - much better at any volume, worth extra $
      - Got 100x pack of 35mm speakers, they have thicker pins which barely fit
      - TODO increase speaker pin hole diameter
      - TODO add "+" marker (does not matter too much, but let's be consistent)
  - I've accidentally ordered STC8H1K17T instead of STC8H1K17
      - Turns out they have different pinout of left side (I2C port)!
      - Lucky for me, they ran out of -T model, and 2/5 board had part I want
      - Also, nothing that software can't fix
      - TODO Fix MCU part number

- Volume control is very bad
  - Volume control pot is backwards (clockwise to make quieter)
  - Volume control pot stop is too soft -> hard to use (known problem for this model)
  - Volume control pot is linear -> almost impossible to do super-quiet (could be because gain is too high)
  - TODO: fix somehow
     - At the very least, decrease opeamp feedback to 12K to get reasoanable range
     - Alternative: a 3/4 position switch
     - Alternative: no volume control at all, fix gain at max no-clip volume, decrease in software
     - Idea: make it 3-position switch, make loop/once a 3-pos switch as well to have fewer diff parts

- Audio output is pretty noisy on the scope, I can hear faint hissing:
   - Default setup (unmodified board):
     - Loaded 'sine:200,2' track
     - Voltage on volume control input (R6/C5/RV1 connection)
         - Good range: 15mV to 3.5V (@4V Vcc)
         - Correct base freq (200 Hz)
         - Superimposed are "steps" at sampling rate (8KHz)
           - Each one is a clear ramp, maybe first 25% is distinct transition, then it goes flat-like.
           - For 200KHz, it's ~350mV mid-wave.. determined by input signal shape
         - Also superimposed is original PWM carrier frequency (128KHz, as this board has RATE_2X)
           - Close to triangle shape, P-P is ~200mV (6-7 LSB @ 7-bit resolution)
         - This indicates the first R/C filter (R6/C5) is not nearly agressive enough, and letting too many high frequencies through
     - Voltage on speaker connection
       - Gain too high: clipping stars at 20%-25% of the volume potentiometer position
       - Good range: clipping starts only at 0-4V range (gain at that stage is ~1.1x)
       - 8KHz Steps got _much_ worse:
         - at the sine's topmost/bottom-most point, there is 1V p-p superimposed
       - A large part of this is 128KHz noise: it's 500mV P-P now at the worst
       - Too much gain at high frequencies? C6/R5 cut off at 79Hz, perhaps C6 should be increased
  - Test 1: replace 47K feedback with 20K + 5(nF?pF?) in parallel
       - (Goal was 20K + 2nF in parallel (3978Hz cutoff) but did not have that capacitor on-hand)
       - No changes on volume control input that I can see
       - Voltage on speaker connection:
         - Volume control is more useful: clipping starts at 45% or so
           (for sine wave; subjectively, with complex clips, can set to 80% or more for overdrive)
         - Noise is 750mV P-P
            - 8KHz steps contribute ~250mV p-p
            - 128KHz carrier contributes ~500mV p-p
  - Test 2: replace 47K feedback with 12K
       - This brings op-amp gain to <1, and should prevent any oscillation, esp given datasheet claims "unity-gain stable"
       - Measuring on battery power (3.9V according to my scope)
         - Clipping starts at 55%-60% of volume control
         - Output oscillation still exists, but different: ~66KHz @ 1V
         - ... it's a raw PWM signal... not output oscillation
       - Re-uploaded RATE_2X mode...
       - Also using RATE_2K mode (based on previous tests, I think I will keep it always)
       - Looks like scope glitch, see "Test 1"
  - Idea: maybe 1.2K pre-filter to 2.2K (this increases cutoff to 2192Hz, so we'll have -6dB @ 4KHz)
  - TODO adjust feedback circuit just in case: add feedback cap

Hardware improvement ideas:
- Get rid of the LOOP switch, we can do it in firmware, re-label button as "TEST"
- More external inputs is good.. board supports INT0..INT4 as wake-up, so maybe break them all out (except leave one for button)?
   - Can do 6x1 header, with optional middle connection: VCC GND A B C D
   - INT0 and INT1 are especially important, as they support raising edge triggers
   - Make silk-screen for shrouded connector
- Red LED is boring, can we do green or yellow?
- Add placeholder for 2nd EEPROM, so one can double capacity if needed.
  - Make sure A pins can be changed as needed - add easy-to-cut traces
- Maybe make external inputs more robust?
  - For example add diode (and series resistance) so one can power through them.
    - This will allow compatibility with electro-pictures sequencers if we invert levels in software (and get pull-downs)
- Do we have space for AUX OUT, ideal with power transistor? Think flashing eyes while speaking...

Software improvement ideas:
- Programming protocol: play track X, then stop. Use to preview tracks from UI using onboard speaker.
- Audio processing: remove silence at the start and end

Revision 2
----------
Major change with new focus - general "sound FX" device

Changes:
- Changed STC8H1K17T-33I-TSSOP20 (C20416479, $0.218)
  to STC8H1K17-36I-TSSOP20 (C915675, $0.30 @ 50x+). Not sure why those are more
  expensive, but they have much higher stock. I've also pre-ordered 50x to get lower price.
- Added 2nd EEPROM footprint (unpopulated), with A2=1 (to support 2MBit chips)
- Deleted LOOP switch, renamed button to TEST
- Moved TEST button to P36/INT2, so we can have INT1 (with raising edge support) as TRIG_B
- Moved AMP_OFF to P55 (TODO maybe other), to make space for TRIG_C
- Made 6-pin TRIG connector, with JST "XH" footprint (still 2.54mm center, but can have polarized shroud)
- Renamed AUX_* to TRIG_{A,B}. AMP_OFF is moved to make space for TRIG_C.
- Added AUX_OUT - a high-side FET with 2-pin connector
- Added C8, feedback cap (TODO determine value)
- Added speaker "+"/"-" markers
- Flipped volume potentiometer left/right side (to make CW louder, CCW quieter)
- Had to introduce first 0402 part (it's R2, TEST_SW pull-up)
- Made sure all headers and mounting holes are aligned on 0.100" grid, PCB is is on 0.050" grid
- Increased speaker pin hole diameter (2/1mm -> 2.1/1.1mm)
- TODO Decreased gain, to increase useful volume control range: R4 47K -> 20K
- TODO adjust feedback circuit just in case: add feedback cap
