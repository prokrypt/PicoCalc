#include "battery.h"


static uint8_t led_auto = LOW;     // what this firmware wants, unless REG_ID_LED says otherwise; PC13 low is on
extern volatile uint32_t blink_at;
extern volatile uint8_t blink_before;
static uint8_t chg_auto = XPOWERS_CHG_LED_CTRL_CHG;

void led_apply() {
  const uint8_t chg_modes[] = {chg_auto, XPOWERS_CHG_LED_OFF, XPOWERS_CHG_LED_ON, XPOWERS_CHG_LED_BLINK_1HZ, XPOWERS_CHG_LED_BLINK_4HZ};
  static uint8_t chg_now = 0xff;
  uint8_t led = reg_get_value(REG_ID_LED) & 15, chg = reg_get_value(REG_ID_LED) >> 4;

  if (led == LED_BLINK_1HZ) {
    noInterrupts();  // a write in between would be lost
    uint32_t every = reg_get_value(REG_ID_BLINK_T) * 100UL, ms = millis() - blink_at;
    uint8_t n = reg_get_value(REG_ID_BLINK_N);
    led = every && ms % every < reg_get_value(REG_ID_BLINK_ON) * 10UL ? LED_ON : LED_OFF;
    if (n && ms >= n * every) {
      led = blink_before;
      reg_set_value(REG_ID_LED, (reg_get_value(REG_ID_LED) & 0xf0) | led);
    }
    interrupts();
  }
  digitalWrite(PC13, led == LED_OFF ? HIGH : led == LED_ON ? LOW : led_auto);
  if (chg_auto == XPOWERS_CHG_LED_BLINK_4HZ) chg = LED_AUTO;  // the last battery warning always shows
  chg = chg_modes[chg <= LED_BLINK_4HZ ? chg : LED_AUTO];
  if (chg != chg_now) {
    chg_now = chg;
    PMU.setChargingLedMode(chg);
  }
}

void indicator_led_on(){
    led_auto = LOW;
    led_apply();
}

void indicator_led_off(){
    led_auto = HIGH;
    led_apply();
}

void charge_led(uint8_t mode) {
    chg_auto = mode;
    led_apply();
}

void flash_one_time(int ts,int restore_status) {
    for(int i=0;i<ts;i++) {
      indicator_led_on();
      delay(400);
      indicator_led_off();
      delay(200);
    }
    led_auto = restore_status;
    led_apply();
}

void show_bat_segs(){
  if(!PMU.isBatteryConnect()) return;

  int pcnt =  PMU.getBatteryPercent();
  int last_d201_status = led_auto;
  
  if(pcnt >0 && pcnt < 33) {
    //show one time
    flash_one_time(1,last_d201_status);
  }else if(pcnt >= 33 && pcnt <66){
    //show 2 times
     flash_one_time(2,last_d201_status);   
  }else if(pcnt >=66 && pcnt <= 100){
    //show 3 times
     flash_one_time(3,last_d201_status);
  }
  
  if(PMU.isCharging()){
    start_chg();
  }

}

void low_bat(){
  static uint8_t zeros = 0;  // readings of 0 % in a row: a single one can be wrong
  // after the batteries were out the gauge starts again at 0 % whatever they hold: "empty" needs a low voltage as well
  uint16_t mv = PMU.getBattVoltage();  // 0: not read
  bool low = mv && mv < 3500;
  if(PMU.isBatteryConnect() && !PMU.isCharging()){
    int pcnt = PMU.getBatteryPercent();
    if(pcnt != 0 || !low) zeros = 0;
     if(pcnt <= LOW_BAT_VAL){
      //This is related to the battery charging and discharging logic. If you're not sure what you're doing, please don't modify it, as it could damage the battery.
        indicator_led_off();      
        if(pcnt <= 1 && low) {//This is related to the battery charging and discharging logic. If you're not sure what you're doing, please don't modify it, as it could damage the battery.
          charge_led(XPOWERS_CHG_LED_BLINK_4HZ);
          if(pcnt==0 && ++zeros >= 4){//This is related to the battery charging and discharging logic. If you're not sure what you're doing, please don't modify it, as it could damage the battery.
            PMU.shutdown();//This is related to the battery charging and discharging logic. If you're not sure what you're doing, please don't modify it, as it could damage the battery.
          }
        }else{
          charge_led(XPOWERS_CHG_LED_ON);
        }
     }else{
        indicator_led_on();
        charge_led(XPOWERS_CHG_LED_OFF);
     }
  }
}

void start_chg(){
  indicator_led_on();
  charge_led(XPOWERS_CHG_LED_BLINK_1HZ);
}

void stop_chg(){
  charge_led(XPOWERS_CHG_LED_OFF);
  low_bat();
}
