# picocalc stm32 keyboard
 * STM32F103R8T6
 
## Libraries
* https://github.com/stm32duino/Arduino_Core_STM32/
* https://github.com/cuu/XPowersLib.git branch: stm32f103r8t6

To learn how to compile and flash, please visit [wiki](https://github.com/clockworkpi/PicoCalc/wiki/Setting-Up-Arduino-Development-for-PicoCalc-keyboard)

## Registers this fork adds
All over I2C at 0x1F: write `[reg | 0x80, value]`, read 2 bytes after writing `[reg]`. Older firmware answers `[0, 0]`.

| Reg | Read | Write |
|---|---|---|
| 0x01 VER | `[0, 0x23]` (upstream: 0x16, 0x17) | |
| 0x04 KEY | `[bits, 0]`, bit 7: headphones are plugged in (from 0x23, older firmware: 0; keeps its last value while 0x13 has the headphone output off). The rest as upstream: bits 0-4 keys waiting, 5 Caps Lock, 6 Num Lock | |
| 0x0E OFF | `[0x0E, 1]` | seconds until everything switches off, 0 cancels (upstream v1.6 has it too, but blocks and never waits under 6 s); bit 7: a power cycle instead |
| 0x0F BOOT | `[0x0F, 0xB0 \| flags]` | 0xB0: restart into the I2C bootloader (`../picocalc_kbd_bootloader`) |
| 0x10 PWR | `[0x10, bits]` | bit 0: speaker amplifiers off; bit 1: PC10 (module GP9, with a pull-up there) low while keys wait, open drain |
| 0x11 BATV | battery mV, high byte first; 0: no battery | |
| 0x12 LED | `[0x12, v]` | low nibble: indicator LED, high nibble: charge LED. 0 automatic, 1 off, 2 on; charge LED also 3 slow, 4 fast blink; indicator LED also 3: blinks as 0x18-0x1A say, starting with this write (from 0x23) |
| 0x13 RAIL | `[0x13, bits]` | supplies to switch off: bit 0 SD slot, 1 PSRAM, 2 LCD, 3 headphone output, 4 LCD light, 5 keyboard light |
| 0x14 CHG | `[0x14, v]` | bits 0-4 charge current (1-8: 25 mA each, 9-16: 300-1000 mA, 19: 1300 mA, what the chip starts with (from 0x23), 0 and the rest: as it is), bits 5-6 limit (0: 4.2 V, 1: 4.1, 2: 4.0, 3: as it is), bit 7 pause |
| 0x15 INFO | 10 bytes: 0x15, USB mV, system mV, power chip °C (signed), its registers 0x00, 0x01, 0x20 (why on), 0x21 (why off) | |
| 0x16 USB | `[0x16, n]` | most the USB-C input may draw, 0-5: 100, 500, 900, 1000, 1500, 2000 mA; the battery adds what is missing |
| 0x17 CHG_TIME | `[0x17, n]` | charging gives up after 4-7: 5, 8, 12, 20 hours, 0-3: never |
| 0x18 BLINK_ON | `[0x18, n]` | the indicator LED's blinking: on for n * 10 ms (5 after a reset) ... |
| 0x19 BLINK_T | `[0x19, n]` | ... every n * 100 ms (20 after a reset; 0: stays off) ... |
| 0x1A BLINK_N | `[0x1A, n]` | ... n times, then the mode from before is back in 0x12; 0: no end |
| 0x06 DEB | `[0x06, n]` | from here on all from 0x23. Debounce: a key counts as pressed or released once it was so for n ms; 0 (after a reset): at the first scan, one every 20 ms |
| 0x1B EVT | `[0x1B, bits]` | what comes through the key FIFO, as key 0xE0 + bit in state 1 (so it pulls the wake line too): 0 USB in, 1 out, 2 battery in, 3 out, 4 charging starts, 5 done, 6 headphones in, 7 out |
| 0x1C PMU | 3 bytes: 0x1C, n, value | n: read that register of the AXP2101 (writing them isn't possible); 0xFF as n: not there yet, takes about 10 ms |
| 0x1D HOLD | `[0x1D, n]` | a key counts as held after n * 10 ms (30 after a reset) |
| 0x1E REPEAT | `[0x1E, n]` | and is sent again every n * 10 ms (10 after a reset; scans are 20 ms apart) |
| 0x1F FADE | `[0x1F, n]` | both backlights take n * 10 ms to a new value; 0: at once |
| 0x20 FAULT | `[0x20, n]` | read only: bits 0-6 = how often the I2C slave hung and was restarted, bit 7 = the watchdog has restarted this chip (after 4 s without loop(); registers are at their defaults then) |

All but CHG, INFO, USB, CHG_TIME, BLINK_*, HOLD and REPEAT are 0 after a reset, which is how the firmware behaved before.

Power button: short press = key 0x91 pressed (as upstream), held 1.5 s = key 0x91 in state 2 (held): the module saves and
writes OFF; if it does not, everything goes off 5 s later. Held 6 s: the AXP2101 cuts the power by itself. Shift + short press still power-cycles the Pico.

Power: 8 MHz HSI instead of 64 MHz from the PLL, and WFI between passes of `loop()`.

Test: `python3 ../picocalc_kbd_bootloader/tools/app_test.py APP.bin` runs the built image in an STM32F103 model (needs `unicorn`).
