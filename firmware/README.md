Initial Firmware upload
-----------------------

Get adapter, see https://github.com/theamk/stc8-blink for some advice

run:
```
pio run -t upload
```
if the adapter does not have auto-reset, manually power-cycle the device
(or connect the clamp/programming probe)


Upload protocols
----------------

CPU has 1.25KB of RAM, so 1K buffer is unreasonable.

EEPROM used has internal buffer of 64 (<128KB) or 256 (128KB) bytes,
and needs up to 5mS to write each page. If speed is more than 128_000 baud (small)
or 256_000 baud (large), then we may need to slow down the transfer.

    
   



