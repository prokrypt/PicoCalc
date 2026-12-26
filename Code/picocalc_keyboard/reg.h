#ifndef REG_H
#define REG_H

#include <stdbool.h>
#include <stdint.h>

enum reg_id
{
  REG_ID_VER = 0x01, // fw version
  REG_ID_CFG = 0x02, // config
  REG_ID_INT = 0x03, // interrupt status
  REG_ID_KEY = 0x04, // key status
  REG_ID_BKL = 0x05, // backlight
  REG_ID_DEB = 0x06, // a key counts as pressed or released once it was so for n ms, 0: at the first scan (every 20 ms)
  REG_ID_FRQ = 0x07, // poll freq cfg
  REG_ID_RST = 0x08, // reset
  REG_ID_FIF = 0x09, // fifo
  REG_ID_BK2 = 0x0A, //keyboard backlight
  REG_ID_BAT = 0x0b,// battery
  REG_ID_C64_MTX = 0x0c,// read c64 matrix
  REG_ID_C64_JS = 0x0d, // joystick io bits
  REG_ID_OFF = 0x0e, // write n: power off in n seconds, 0 cancels (upstream v1.6: never under 6)
  REG_ID_BOOT = 0x0f, // write 0xB0: restart into the I2C bootloader; read: kbd_boot_flags() = 0xB0 | flags
  REG_ID_PWR = 0x10, // PWR_* bits, all off at reset
  REG_ID_BATV = 0x11, // battery millivolts, high byte first; 0: no battery
  REG_ID_LED = 0x12, // low nibble: indicator LED, high nibble: charge LED; LED_*, 0 at reset
  REG_ID_RAIL = 0x13, // RAIL_* bits: supplies that are off, all on at reset
  REG_ID_CHG = 0x14, // charging, CHG_*
  REG_ID_INFO = 0x15, // 10 bytes: 0x15, USB mV, system mV (high byte first), PMU deg C, its registers 0x00, 0x01, 0x20, 0x21
  REG_ID_USB = 0x16, // most the USB input may draw: 0-5 = 100, 500, 900, 1000, 1500, 2000 mA; kept like CHG
  REG_ID_CHG_TIME = 0x17, // charging gives up after: 4-7 = 5, 8, 12, 20 hours, 0-3: never; kept like CHG
  REG_ID_BLINK_ON = 0x18, // the indicator LED's blinking: 10 ms steps on
  REG_ID_BLINK_T = 0x19, // out of every n * 100 ms, 0: off all the time
  REG_ID_BLINK_N = 0x1A, // so many times, then the LED mode from before; 0: no end
  REG_ID_EVT = 0x1B, // EVT_* bits: what comes as key KEY_EVENT + bit, pressed; 0 at reset
  REG_ID_PMU = 0x1C, // write a power chip register's number, read [0x1C, number, value]; number 0xff: not there yet
  REG_ID_HOLD = 0x1D, // a key held n * 10 ms counts as held
  REG_ID_REPEAT = 0x1E, // and is sent again every n * 10 ms
  REG_ID_FADE = 0x1F, // both backlights go to a new value in n * 10 ms, 0: at once
  REG_ID_FAULT = 0x20, // times the I2C slave had to be restarted (0-127), bit 7: the watchdog has restarted this chip; read only
  REG_ID_LAST,
};

#define CFG_OVERFLOW_ON   (1 << 0) //When a FIFO overflow happens, should the new entry still be pushed, overwriting the oldest one. If 0 then new entry is lost.
#define CFG_OVERFLOW_INT  (1 << 1) //Should an interrupt be generated when a FIFO overflow happens
#define CFG_CAPSLOCK_INT  (1 << 2) //Should an interrupt be generated when Caps Lock is toggled.
#define CFG_NUMLOCK_INT   (1 << 3) //Should an interrupt be generated when Num Lock is toggled.
#define CFG_KEY_INT     (1 << 4)
#define CFG_PANIC_INT   (1 << 5)
#define CFG_REPORT_MODS   (1 << 6) // Should Alt, Sym and Shifts be reported as well
#define CFG_USE_MODS    (1 << 7) // Should Alt, Sym and Shifts modify the keys reported
// CFG_STICKY_MODS // Pressing and releasing a mod affects next key pressed

#define INT_OVERFLOW    (1 << 0)
#define INT_CAPSLOCK    (1 << 1)
#define INT_NUMLOCK     (1 << 2)
#define INT_KEY       (1 << 3)
#define INT_PANIC     (1 << 4)

#define KEY_CAPSLOCK    (1 << 5)
#define KEY_NUMLOCK     (1 << 6)
#define KEY_PHONES      (1 << 7) // headphones are plugged in
#define KEY_COUNT_MASK    0x1F  //0x1F == 31

#define PWR_AMP_OFF     (1 << 0) // speaker amplifiers off
#define PWR_WAKE_LINE   (1 << 1) // PC10 (the core module's GP9, needs a pull-up there) is low while keys wait in the FIFO

#define EVT_USB_IN      0        // bit numbers
#define EVT_USB_OUT     1
#define EVT_BAT_IN      2
#define EVT_BAT_OUT     3
#define EVT_CHG_START   4
#define EVT_CHG_DONE    5
#define EVT_PHONES_IN   6
#define EVT_PHONES_OUT  7

#define OFF_RESTART     (1 << 7) // REG_ID_OFF: a power cycle instead, the low bits are the seconds

#define RAIL_SD         (1 << 0) // the mainboard's SD slot
#define RAIL_PSRAM      (1 << 1) // loses its contents
#define RAIL_LCD        (1 << 2) // needs its setup again afterwards
#define RAIL_PHONES     (1 << 3) // audio buffer; also the headphone detection's pull-up
#define RAIL_LCD_BL     (1 << 4)
#define RAIL_KEY_BL     (1 << 5)

#define CHG_MA          0x1f     // 1-8: 25 mA each, 9-16: 300-1000 mA by 100; write 0: as it is
#define CHG_1300        19       // reserved in the datasheet, but what this AXP2101 starts with: 1.3-1.4 A measured
// bits 5-6: up to 4.2, 4.1 or 4.0 V; write 3: as it is. The PMU keeps both while it has a battery, even switched off
#define CHG_PAUSE       (1 << 7)

// REG_ID_LED nibbles; the indicator LED knows one blinking, LED_BLINK_1HZ, timed by REG_ID_BLINK_*; the PMU does the charge LED's
#define LED_AUTO        0        // this firmware decides: battery, charging
#define LED_OFF         1
#define LED_ON          2
#define LED_BLINK_1HZ   3
#define LED_BLINK_4HZ   4

#define VER_VAL       ((VERSION_MAJOR << 4) | (VERSION_MINOR << 0))

#define WRITE_MASK (1<<7)

uint8_t reg_get_value(enum reg_id reg);
void reg_set_value(enum reg_id reg, uint8_t value);
bool reg_is_bit_set(enum reg_id reg, uint8_t bit);
void reg_set_bit(enum reg_id reg, uint8_t bit);
void reg_init(void);

#endif
