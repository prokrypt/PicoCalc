
#include "backlight.h"

// Both backlights follow their registers from loop(), in REG_ID_FADE's time
void backlight_apply() {
  static struct { const uint8_t pin; const enum reg_id reg; int16_t now, from, to; uint32_t since; } lights[] = {
    {PA8, REG_ID_BKL, -1, 0, 0, 0}, {PC8, REG_ID_BK2, -1, 0, 0, 0}};
  const uint32_t fade = reg_get_value(REG_ID_FADE) * 10u;
  for (auto &l : lights) {
    const uint8_t to = reg_get_value(l.reg);
    if (to != l.to) {
      l.from = l.now < 0 ? to : l.now;
      l.to = to;
      l.since = millis();
    }
    const uint32_t t = millis() - l.since;
    const int16_t v = l.now < 0 || t >= fade ? to : l.from + (l.to - l.from) * (int32_t)t / (int32_t)fade;
    if (v == l.now) continue;
    l.now = v;
    analogWriteFrequency(10000);
    analogWrite(l.pin, v);
  }
}

void lcd_backlight_update(int v) {
    int val = reg_get_value(REG_ID_BKL);

    if (v > 0) {
        if (val < 1)
            val = 1;
        else {
            val <<= 1;
            if (val > 255)
              val = 255;
        }
    } else if (v < 0) {
        if (val > 1) {
          if (val >= 255)
            val = 256;
          val >>= 1;
        }
    }
    reg_set_value(REG_ID_BKL, val);
}

void kbd_backlight_update_offset(){
  int val;
  val = reg_get_value(REG_ID_BK2);
  if(val == 0 )
    val = 16;
  else
    val *= 2;
  if (val > 256)
    val = 0;
  else if(val >128)
    val = 255;
  reg_set_value(REG_ID_BK2,val);
}
