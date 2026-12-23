#ifndef BATTERY_H
#define BATTERY_H

void led_apply();             // REG_ID_LED, from loop()
void charge_led(uint8_t mode);
void show_bat_segs();

void low_bat();

void start_chg();
void stop_chg();

#endif
