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
- Volume control is backwards (clockwise to make quieter)
- Volume control pot has no stop -> hard to use (known problem for this model)
- Volume control is linear -> almost impossible to do super-quiet
- Have not tested power-off current consumption yet
- Have not scoped audio signal to check if filtering is good yet
- Tried 2 speakers:
   20mm dia/15mm pin spacing - ok, very distored on high volumes
   35mm dia/20mm pin spacing - much better at any volume, worth extra $
- I've accidentally ordered STC8H1K17T instead of STC8H1K17
   Turns out they have different pinout of left side (I2C port)!
   Lucky for me, they ran out of -T model, and 2/5 board had part I want

Things to fix
- Volume control should be 3/4 position switch - or maybe make it "soft"?
  (need to scope)
- Fix MCU part number
- Maybe make A/B inputs more robust? For example add diode so one can power through them.
