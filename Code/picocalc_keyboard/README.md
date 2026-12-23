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
| 0x01 VER | `[0, 0x20]` (upstream: 0x16, 0x17) | |
| 0x0E OFF | `[0x0E, 1]` | seconds until everything switches off, 0 cancels (upstream v1.6 has it too, but blocks and never waits under 6 s) |
| 0x0F BOOT | `[0x0F, 0xB0 \| flags]` | 0xB0: restart into the I2C bootloader (`../picocalc_kbd_bootloader`) |
| 0x10 PWR | `[0x10, bits]` | bit 0: speaker amplifiers off; bit 1: PC10 (module GP9, with a pull-up there) low while keys wait, open drain |
| 0x11 BATV | battery mV, high byte first; 0: no battery | |
| 0x12 LED | `[0x12, v]` | low nibble: indicator LED, high nibble: charge LED. 0 automatic, 1 off, 2 on; charge LED also 3 slow, 4 fast blink |

All are 0 after a reset, which is how the firmware behaved before.

Power button: short press = key 0x91 pressed (as upstream), held 1.5 s = key 0x91 in state 2 (held): the module saves and
writes OFF; if it does not, everything goes off 5 s later. Held 6 s: the AXP2101 cuts the power by itself. Shift + short press still power-cycles the Pico.

Power: 8 MHz HSI instead of 64 MHz from the PLL, and WFI between passes of `loop()`.

Test: `python3 ../picocalc_kbd_bootloader/tools/app_test.py APP.bin` runs the built image in an STM32F103 model (needs `unicorn`).
