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

## Testing notes:
- Power consumption is good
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
    - At the very least, decrease opamp feedback to 12K to get reasoanable range
    - Alternative: a 3/4 position switch
    - Alternative: no volume control at all, fix gain at max no-clip volume, decrease in software
    - Idea: make it 3-position switch, make loop/once a 3-pos switch as well to have fewer diff parts

- Audio output is pretty noisy on the scope, I can hear faint hissing:
   - Default setup (unmodified board), with old/bad scope:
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
  - Test 1: replace R4=47K feedback with 20K + 5pF in parallel
     - (Goal was 20K + 2nF in parallel (3978Hz cutoff) but did not have that capacitor on-hand)
     - This was done with a much better scope
     - Voltage on chip output (R6/P1.0): nice clean square wave, 0-4.73V, 128.57KHz
     - Voltage on POT high pin (C5/R6, after first filter):
       - Expected 200 Hz sine clearly visible
       - Riding on that, 128KHz (7.8uS) triangle wave with ~300mV peak-to-peak
         - Highest noise in the middle (where input slope is high), it's lower at the max/min value
         - With R6=1.2K/C5=33nF we have 4019Hz cut-off, so we'd expect 150mV via simple formula
         - falstaad sim shows 85mV to 230mV, depending on duty cycle
       - Sampling rate of ~8KHz (125uS) is clearly visible, mid-sine it takes ~1/3-1/2 of that time to settle
         - Note there is no "overshoot" - while things looks stair-y, they don't overshoot like 128KHz carrier does
     - Voltage on POT slider pin: 1.49V P-P, very smooth-looking 200Hz
       - Riding that is ~40-60mV 128KHz triangle, which would be ~120-180mV if scaled up
     - Voltage on other side of C6 (C6/R6 conn): practically constant 2.32V
       - <40mV noise, not even 200Hz sinewave is visible
       - which means C6=0.1uF is likely too small?
         - yep, at 200Hz it has 8K impedance, while it is 13 ohm @ 128 KHz. Compare to R5=20K and RV1=~2K equivalent
         - Need to try making it 1uF or even more
     - Voltage on (-) speaker connection:
       - Volume control is more useful: clipping starts at 45% or so
          - (for sine wave; subjectively, with complex clips, can set to 80% or more for overdrive)
       - Rest of the step is done at max volume withotu clipping
       - Noise is huge: 800-1000mV(!), but weird: it is biggest at max/min amplitude. At the lowest output:
          - 8KHz steps contribute ~400mV p-p
          - 128KHz carrier contributes ~620mV p-p
       - Yep, C6 is too small - this explains why 128KHz carrier is so big.
         - It is 0805, so up to 22uF possible
       - Not sure where does the huge 8KHz carrier comes from though
  - Test 2: Remove that 5pF cap, add 1.1uF in parallel to C6. Still has R4=20K
    - Voltage on POT high: 4.08V P-P, 300mV @ 128KHz, same settling time - looks like almostno changes
    - Voltage on POT slider: 140mV P-P, with 10mV of 128KHz noise riding on it.. No sign of 8KHz
      - Scaled, this would be ~300mV - consistent with pot input
    - Voltage on other side of C6: again, practically DC
    - Voltage on (-) speaker connection
      - Immediately started clipping, needed to tune down volume resistor to ~5%. Time to tweak R4 again.
      - Noise looks better, ~340mV P-P now, inluding ~150mV @ 8KHz, ~190mV @ 128KHz
    - Careful examination showed R5, which was supposed to be 20K, was C17521 - 2.2 ohm!
  - Test 3: Fix R5 to 20K as supposed to be; same as before, C6||=1.1uF, R4=20K
    - Tested on different sound track - sound much better, more low frequency, no high freq clipping-like noise.
    - Voltage on (-) speaker connection
      - Had to set volume to 100% and still no clipping, sounds like R5 needs to go back to 47K
         - Got 3.86V p-p (0.34V to 4.22V, with Vcc=4.59V)
      - Output is very much like POT in: only 128KHz nose, 8 KHz steps with no overshoot
         - 128K noise is 210mV p-p -> which scales to 347mV ftom Test 2, pretty close to input
  - Test 4: fresh board, fix R5=20K
    - Had tiny speaker connected. Observation:
      - High pitched hum - not something expected from 200Hz tone.
      - Lack of actual 200Hz tone, at least until we get to saturation and non-linearities appear
      - Noticeable voltage sag on battery (possibly via polyfuse?) - 4.7V drops to 3.83V at top of the sinewave
      - This disappeared with regular speaker
    - Voltage on (-) speaker connection
      - Had to set volume to just under 50% to get max volume before clipping
      - 8 KHz steps, ~260mV noise @ 128 KHz
  - Test 5: board from test 4 (R5=20K), add C6||=1.1uF, add R4(=47K)||=4.6nF
    - Wanted to add 1nF cap in parallel to opeamp feedback (R4, 47K) for 3.38kHz cut-off, but only found 4.7nF cap
    - Voltage on (-) speaker connection: very smooth sine, 4.625V p-p (adjusted to max v/o clipping)
       - no sign of steps, either 8Khz or 128Khz at all
       - Testing with 2KHz tone: somewhat deformed sine with 1.26V p-p
         - makes sense, F_cutoff=0.73KHz, gain@2KHz -9dB, or about 35%
    - Seems like a success, 1nF cap sounds like a good idea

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
- Audio processing: remove silence at the start and end (purely at uploader side)
- On-board LED: in upload mode, flash a nice pattern (slow/fast blink?)

Revision 2
----------
Major change with new focus - general "sound FX" device

## Changes:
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
- Adjusted feedback circuit: added C8, 1nF cap in feedback circuit, parallel to R4
- Increase filter cap C6: 0.1uF -> 1.0uF, new high-pass cutoff is 7.96Hz
- Fixed part number for R5, so it's actually 20K and not 2.2ohm(!)
- Changed main LED to yellow (as red was boring, and green is used for output)
- Added another GND testpoint to match hole pattern for BC3AAAPC/Keystone 2479 3xAAA battery holder
  (~12mm/0.500 pin spacing, 0.85mm pin, (-) closer to center, (+) on the bottom side)

## Order notes 2026-05-25:
- ordered 5x, prototype
- $35.20 total (green, lead-free)
  - $3.10 PCB, $32.10 assembly: $12.16 extended part fee (4x), $8.72 parts
    (note: $5.43 in parts before EEPROM upgrade)
- Final price: $31.44 (+$3.30 shipping, +$1.94 tax, -$9.00 SMT coupon)
- Estimated price for 30x: 12.15/30 + (3.10 + 8.72)/5 = $2.78 ea (+ speaker)

## Testing notes
- White LED is boring
- I hooked AMP-ON to pin 9, which is P5.5 in footprint I have. But STC8H has it as ADC_Vref+
  Will blue-wire it to pin 20, P1.1
- Need to rename AUX\_EN -> AUX\_OUT in schematics
- There is a bit of click when powering up, even when volume pot is low
  - Claude:
    - Main cause: C6 is too large
    - The 8002A has the same pinout and topology as TI's LM4871, and that datasheet describes this exact effect. Coming out of shutdown, the outputs and the input network ramp up to ½ V<sub>DD</sub>. The input coupling capacitor (C<sub>i</sub>, which is your C6) has to charge to that level, and the charge comes from the output through the feedback resistor. That's what gives the pop, and the bigger C<sub>i</sub>, the bigger the pop. The datasheet's recommendation is C<sub>B</sub> (your C4) = 1 µF with C<sub>i</sub> = 0.1–0.39 µF for "virtually clickless and popless" operation. Your C4 matches, but C6 is 1 µF, 2.5–10× too big.
    - C6 is also larger than the audio needs. With R5 it gives the 7.96 Hz high-pass noted on the schematic, but the datasheet points out that small speakers "have little ability to reproduce signals below 100Hz to 150Hz", and your 20–30 mm speakers certainly can't.
    - Suggested change: make C6 0.1 µF (high-pass at 80 Hz) or 0.22 µF (36 Hz). If any click remains, you could also raise C4 to 2.2 µF: the amplifier then ramps up more slowly and more quietly, at the cost of a slower turn-on.
- The lower frequency (~200Hz) are attenuated. Is this my speaker or amplifier?
  - `../uploader/sp2_uploader.py sine:200,1 sine:400,1 sine:600,1 sine:800,1 sine:1200,1 sine:1600,1 sine:1800,1`
  - hm, `./sp2_audio.py --play sine:200,1` is pretty inaudible too, so maybe it's not hardware?
  - update: after audio stack rewrite, the sp2_audio command above sounds pretty loud, need to re-test
