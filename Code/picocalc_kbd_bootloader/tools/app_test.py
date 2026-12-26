#!/usr/bin/env python3
"""Run the built keyboard app in an STM32F103 model and talk to it as the core module does.

    python3 tools/app_test.py build/app/picocalc_keyboard.ino.bin

Needs the `unicorn` Python package. emu_test.py covers the bootloader; there the app is only a stand-in. Here the
app's own code runs from its reset vector: clocks, SysTick, GPIO with the key matrix, I2C1 (slave, 0x1F, the module
side is this file), I2C2 (master) with an AXP2101 power chip behind it, EXTI and USART1. Interrupts are taken between
basic blocks and never nest (the app gives none a higher priority that matters here).
What it can't show: real currents, bus timing, clone-chip differences.
"""
import struct
import sys

from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_PROT_ALL, UC_HOOK_CODE, UC_HOOK_BLOCK
from unicorn.arm_const import UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_PRIMASK, UC_CPU_ARM_CORTEX_M3

BASE, RET = 0x08002000, 0x0A000000
CYCLES = 1.5                                # per instruction, F103 at 0 wait states: near enough
GPIO = {0x40010800: 'A', 0x40010C00: 'B', 0x40011000: 'C', 0x40011400: 'D'}
SHORT, LONG, BAT_INSERT, VBUS_INSERT = 0x08, 0x04, 0x20, 0x80   # AXP2101 0x49


class PMU:
    def __init__(self):
        self.r = bytearray(256)
        self.r[0x00], self.r[0x03], self.r[0xA4] = 0x08, 0x4A, 77
        self.volt(3912)
        self.r[0x90], self.r[0x62], self.r[0x64], self.r[0x18] = 0xC5, 11, 3, 0x0A
        self.r[0x16], self.r[0x67] = 4, 0xE6
        self.r[0x38], self.r[0x39], self.r[0x3A], self.r[0x3B] = 5010 >> 8, 5010 & 255, 4020 >> 8, 4020 & 255
        self.r[0x3C], self.r[0x3D], self.r[0x01], self.r[0x20], self.r[0x21] = 7034 >> 8, 7034 & 255, 0x55, 1, 2
        self.off = self.cycle = False
        self.ptr = None

    def volt(self, mv):
        self.r[0x34], self.r[0x35] = mv >> 8, mv & 255

    def start(self):
        self.ptr = None

    def wr(self, b):
        if self.ptr is None:
            self.ptr = b
            return
        if 0x48 <= self.ptr <= 0x4A:
            self.r[self.ptr] &= ~b          # write 1 to clear
        else:
            self.r[self.ptr] = b
            self.off |= self.ptr == 0x10 and bool(b & 1)
            self.cycle |= self.ptr == 0x10 and bool(b & 2)
        self.ptr += 1

    def rd(self):
        self.ptr += 1
        return self.r[self.ptr - 1]

    @property
    def irq(self):
        return any(self.r[0x48 + i] & self.r[0x40 + i] for i in range(3))


class I2C:
    """One I2C peripheral. Slave events come from Chip.xfer(), master ones from the CPU's own START."""

    def __init__(self, dev=None):
        self.dev = dev
        self.cr1 = self.cr2 = self.oar1 = self.ccr = 0
        self.f = dict(SB=0, ADDR=0, BTF=0, STOPF=0, RXNE=0, TXE=0, BERR=0, AF=0)
        self.tra = self.busy = self.msl = False
        self.rx, self.tx, self.sr1_read = [], None, False

    BITS = dict(SB=0, ADDR=1, BTF=2, STOPF=4, RXNE=6, TXE=7, BERR=8, AF=10)

    def ev(self):
        f = self.f
        return self.cr2 >> 9 & 1 and (f['SB'] or f['ADDR'] or f['STOPF'] or f['BTF'] or
                                      self.cr2 >> 10 & 1 and (f['RXNE'] or f['TXE']))

    def er(self):
        return self.cr2 >> 8 & 1 and (self.f['AF'] or self.f['BERR'])

    def read(self, o):
        f = self.f
        if o == 0x14:
            self.sr1_read = f['ADDR'] or f['STOPF']     # only counts with the flag already up
            return sum(1 << self.BITS[k] for k, v in f.items() if v)
        if o == 0x18:
            if self.sr1_read and f['ADDR']:
                f['ADDR'] = self.sr1_read = 0
                if self.tra:
                    f['TXE'] = 1
                elif self.msl:
                    self._more()
            return self.tra << 2 | self.busy << 1 | self.msl
        if o == 0x10:
            v = self.rx.pop(0) if self.rx else 0
            f['BTF'] = 0
            f['RXNE'] = int(bool(self.rx))
            if self.msl:
                self._more()
            return v
        return {0: self.cr1, 4: self.cr2, 8: self.oar1, 0x1C: self.ccr}.get(o, 0)

    def _more(self):                        # master receiver: DR and shift register fill up, the last byte is NACKed
        while self.msl and not self.tra and not self.nack and len(self.rx) < 2:
            self.rx.append(self.dev.rd())
            if not self.cr1 >> 10 & 1 and not (self.cr1 >> 11 & 1 and len(self.rx) == 1):
                self.nack = True
            self.f['RXNE'] = 1
            self.f['BTF'] = int(len(self.rx) == 2)

    def write(self, o, v):
        f = self.f
        if o == 0x14:
            if not v >> 10 & 1:
                f['AF'] = 0
        elif o == 0x00:
            if self.sr1_read and f['STOPF']:
                f['STOPF'] = self.sr1_read = 0
            if v >> 15 & 1:
                self.__init__(self.dev)
                return
            if v >> 8 & 1 and self.dev:     # START
                f['SB'], self.msl, self.busy = 1, True, True
                f['TXE'] = f['BTF'] = 0
            if v >> 9 & 1:                  # STOP
                self.msl = self.busy = self.tra = False
                f['TXE'] = f['BTF'] = 0
            self.cr1 = v & ~0x300
        elif o == 0x04:
            self.cr2 = v
        elif o == 0x08:
            self.oar1 = v
        elif o == 0x1C:
            self.ccr = v
        elif o == 0x10:
            if self.msl and f['SB']:
                f['SB'], self.tra, self.nack = 0, not v & 1, False
                if v >> 1 == 0x34:
                    f['ADDR'] = 1
                    if self.tra:
                        self.dev.start()
                else:
                    f['AF'] = 1
            elif self.msl:
                self.dev.wr(v & 255)
                f['TXE'] = f['BTF'] = 1
            else:
                self.tx, f['TXE'], f['BTF'] = v & 255, 0, 0


class Chip:
    def __init__(self, image, vtor=BASE):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M3)
        uc.mem_map(0x08000000, 0x10000, UC_PROT_ALL)
        uc.mem_write(BASE, image)
        uc.mem_map(0x20000000, 0x5000)
        uc.mem_map(RET, 0x1000)
        uc.mem_write(RET, b'\xfe\xe7')
        uc.mmio_map(0x40000000, 0x24000, self._rd, None, self._wr, None)
        uc.mmio_map(0x42000000, 0x480000, self._bb_rd, None, self._bb_wr, None)
        uc.mmio_map(0xE0001000, 0x1000, lambda *a: int(self.cycles) & 0xFFFFFFFF, None, lambda *a: None, None)   # DWT
        uc.mmio_map(0xE000E000, 0x1000, self._prd, None, self._pwr, None)
        uc.hook_add(UC_HOOK_BLOCK, self._block)
        for i in range(0, len(image) - 1, 2):
            if image[i:i + 2] == b'\x30\xbf':
                uc.hook_add(UC_HOOK_CODE, self._wfi, begin=BASE + i, end=BASE + i)
        self.reg, self.odr, self.iser = {}, dict(A=0, B=0, C=0, D=0), [0, 0]
        self.keys, self.btns, self.hp, self.sda = set(), set(), 0, 1     # keys: (column, row), btns: port B pins
        self.cycles = self.slept = 0.0
        self.tick_at, self.load, self.csr, self.ticks = None, 0, 0, 0
        self.exti = 0
        self.asleep = self.isr = False
        self.pmu = PMU()
        self.i1, self.i2 = I2C(), I2C(self.pmu)
        self.pc9 = 1
        self.reset, self.fed = False, None
        sp, pc = struct.unpack('<II', image[:8])
        uc.reg_write(UC_ARM_REG_SP, sp)
        self.pc = pc | 1

    # ---- CPU ----
    def _block(self, uc, addr, size, _):
        self.cycles += max(1, size * 2 / 5) * CYCLES
        if not self.isr and (self._tick_due() or self._irq() is not None):
            uc.emu_stop()

    def _wfi(self, uc, addr, size, _):
        self.asleep = True
        uc.emu_stop()

    def _tick_due(self):
        return self.tick_at is not None and self.cycles >= self.tick_at

    def _irq(self):
        if self.pmu.irq == bool(self.pc9):  # PC9 follows the power chip's open-drain line
            self.pc9 = int(not self.pmu.irq)
            if not self.pc9 and self.reg.get(0x40010400, 0) >> 9 & 1:
                self.exti |= 1 << 9
        for n, on in ((31, self.i1.ev()), (32, self.i1.er()), (33, self.i2.ev()), (34, self.i2.er()),
                      (23, self.exti >> 5 & 31), (37, self.reg.get(0x4001380C, 0) & 0xC0)):
            if on and self.iser[n >> 5] >> (n & 31) & 1:
                return n
        return None

    def _go(self, pc, until, **kw):
        try:
            self.uc.emu_start(pc, until, **kw)
        except UcError as e:
            raise AssertionError('CPU fault at %08x: %s' % (self.uc.reg_read(UC_ARM_REG_PC), e))

    def _take(self, n):
        ctx = self.uc.context_save()
        self.isr = True
        self.uc.reg_write(UC_ARM_REG_SP, self.uc.reg_read(UC_ARM_REG_SP) - 32 & ~7)
        self.uc.reg_write(UC_ARM_REG_LR, RET | 1)
        self.cycles += 24
        self._go(struct.unpack('<I', self.uc.mem_read(self.vtor + 4 * n, 4))[0], RET)
        self.isr = False
        self.uc.context_restore(ctx)

    vtor = BASE

    def step(self):
        """One interrupt, or code up to the next one."""
        if not self.uc.reg_read(UC_ARM_REG_PRIMASK) & 1:
            if self._tick_due():
                self.tick_at += self.load + 1
                self.ticks += 1
                self.asleep = False
                if self.csr & 2:
                    self._take(15)
                return
            n = self._irq()
            if n is not None:
                self.asleep = False
                self._take(16 + n)
                return
        if self.asleep:
            assert self.tick_at, 'asleep with no tick to wake it'
            self.slept += self.tick_at - self.cycles
            self.cycles = self.tick_at
            return
        self._go(self.pc, 0xFFFFFFFF)
        self.pc = self.uc.reg_read(UC_ARM_REG_PC) | 1
        if self.asleep:
            self.pc += 2

    def ms(self, n):
        end = self.ticks + n
        while self.ticks < end:
            self.step()

    def until(self, cond, what):
        end = self.ticks + 300
        while not cond():
            self.step()
            assert self.ticks < end, 'stuck: ' + what

    # ---- the core module's side of I2C1 ----
    def write(self, *data):
        i = self.i1
        self._addr(False)
        for b in data:
            self.until(lambda: not i.f['RXNE'], 'RXNE')
            i.rx.append(b)
            i.f['RXNE'] = 1
        self.until(lambda: not i.f['RXNE'], 'last byte')
        i.busy, i.f['STOPF'] = False, 1
        self.until(lambda: not i.f['STOPF'], 'STOPF')
        self.run_isrs()

    def _addr(self, tra):
        i = self.i1
        assert i.oar1 >> 1 & 0x7F == 0x1F and i.cr1 & 1 and i.cr1 >> 10 & 1, 'no ACK from 0x1F'
        i.busy, i.tra, i.f['ADDR'] = True, tra, 1
        self.until(lambda: not i.f['ADDR'], 'ADDR')

    def read(self, n):
        i, out = self.i1, []
        self._addr(True)
        for _ in range(n):
            self.until(lambda: i.tx is not None, 'TXE')
            out.append(i.tx)
            i.tx, i.f['TXE'] = None, 1
        i.busy, i.tra = False, False
        i.f['TXE'], i.f['AF'] = 0, 1
        i.tx = None
        self.until(lambda: not i.f['AF'], 'AF')
        self.run_isrs()
        return bytes(out)

    def run_isrs(self):
        while self._irq() is not None:
            self.step()

    def r(self, reg):
        self.write(reg)
        return self.read(2)

    def fifo(self):
        out = []
        while True:
            k = self.r(0x09)
            if not k[0]:
                return out
            out.append(tuple(k))

    # ---- pins ----
    def mode(self, port, n):
        base = next(b for b, p in GPIO.items() if p == port)
        return self.reg.get(base + (4 if n > 7 else 0), 0x44444444) >> (n % 8 * 4) & 15

    def out(self, port, n):
        """Level the app drives, None: not an output."""
        return self.odr[port] >> n & 1 if self.mode(port, n) & 3 else None

    def _idr(self, port):
        v = 0
        for n in range(16):
            o = self.out(port, n)
            if o is None:
                o = 1
                if port == 'A' and n < 7:
                    o = int(not any(r == n and self.out('C', c) == 0 for c, r in self.keys))
                elif port == 'C' and n == 9:
                    o = self.pc9
                elif port == 'B' and n in self.btns:
                    o = 0
                elif port == 'B' and n == 9:
                    o = self.sda
                elif port == 'C' and n == 12:
                    o = self.hp
            v |= o << n
        return v

    # ---- registers ----
    def _rd(self, uc, off, size, _):
        a = 0x40000000 + off
        if 0x40005400 <= a < 0x40005C00:
            return (self.i1 if a < 0x40005800 else self.i2).read(a & 0x3FF)
        p = GPIO.get(a & ~0x3FF)
        if p:
            return self._idr(p) if a & 0x3FF == 8 else self.odr[p] if a & 0x3FF == 0x0C else self.reg.get(a, 0x44444444)
        if a == 0x40010414:
            return self.exti
        if a == 0x40013800:
            return 0xC0                     # USART1: always sent
        v = self.reg.get(a, 0)
        if a == 0x40021000:                 # RCC_CR: ready follows on
            return v | 1 | 2 | (v & 0x01010000) << 1
        if a == 0x40021004:
            return v & ~0xC | (v & 3) << 2
        return v

    def _wr(self, uc, off, size, v, _):
        a = 0x40000000 + off
        if 0x40005400 <= a < 0x40005C00:
            return (self.i1 if a < 0x40005800 else self.i2).write(a & 0x3FF, v)
        p, o = GPIO.get(a & ~0x3FF), a & 0x3FF
        if p and o in (0x0C, 0x10, 0x14):
            self.odr[p] = v if o == 0x0C else (self.odr[p] | v & 0xFFFF) & ~(v >> 16) if o == 0x10 else self.odr[p] & ~v
        elif a == 0x40010414:
            self.exti &= ~v
        elif a == 0x40021010 and v >> 21 & 1:   # RCC resets I2C1
            self.i1.__init__()
        elif a == 0x40003000 and v == 0xAAAA:
            self.fed = self.ticks
        else:
            assert not 0x40022000 <= a < 0x40022400 or a == 0x40022000, 'flash controller written: %08x' % a
            self.reg[a] = v

    def _bb_rd(self, uc, off, size, _):     # bit-band alias of the peripherals
        return self._rd(uc, off >> 5 & ~3, 4, None) >> (off >> 2 & 31) & 1

    def _bb_wr(self, uc, off, size, v, _):
        a, b = off >> 5 & ~3, 1 << (off >> 2 & 31)
        self._wr(uc, a, 4, self._rd(uc, a, 4, None) & ~b | (b if v & 1 else 0), None)

    def _prd(self, uc, off, size, _):
        if off == 0x10:
            return self.csr
        if off == 0x14:
            return self.load
        if off == 0x18:
            return max(0, int(self.tick_at - self.cycles)) if self.tick_at else 0
        return self.vtor if off == 0xD08 else 0

    def _pwr(self, uc, off, size, v, _):
        if off == 0x10:
            self.csr = v & 7
            self.tick_at = self.cycles + self.load + 1 if v & 1 else None
        elif off == 0x14:
            self.load = v
        elif off in (0x100, 0x104):
            self.iser[(off - 0x100) // 4] |= v
        elif off in (0x180, 0x184):
            self.iser[(off - 0x180) // 4] &= ~v
        elif off == 0xD08:
            self.vtor = v
        elif off == 0xD0C and v & 4:
            raise AssertionError('system reset')


n_ok = 0


def check(what, ok, info=''):
    global n_ok
    print('  %-4s %s %s' % ('ok' if ok else 'FAIL', what, '' if ok else info))
    if not ok:
        sys.exit(1)
    n_ok += 1


def booted(image):
    c = Chip(image)
    c.ms(100)
    c.until(lambda: c.out('A', 13) == 1, 'PA13 (module power)')
    c.ms(2300)                              # past the first battery sample
    return c


def main():
    image = open(sys.argv[1], 'rb').read()
    c = booted(image)
    check('watchdog: 4 s, fed all the time', (c.reg[0x40003004], c.reg[0x40003008]) == (4, 2500) and c.ticks - c.fed < 30)
    check('no fault so far', c.r(0x20) == b'\x20\x00', c.r(0x20))
    w = Chip(image)
    w.reg[0x40021024] = 1 << 29
    low = []
    while w.ticks < 1500:
        w.step()
        low.append(w.out('A', 13) == 0)
    check('restarted by the watchdog: the module keeps its power', not any(low) and w.out('A', 13) == 1 and w.r(0x20) == b'\x20\x80', w.r(0x20))
    check('SysTick counts ms at 8 MHz', c.load == 7999, c.load)
    check('8 MHz: PLL off, HSI is the clock', not c.reg.get(0x40021000, 0) >> 24 & 1 and not c.reg.get(0x40021004, 0) & 3)
    check('amplifiers and LED on after a reset, wake line not driven',
          c.out('A', 14) == 1 and c.out('C', 13) == 0 and c.out('C', 10) is None)
    s, t = c.slept, c.cycles
    c.ms(4000)
    awake = 100 - 100 * (c.slept - s) / (c.cycles - t)
    print('       awake %.0f%% of the time' % awake)
    check('sleeps most of the time', awake < 40, awake)

    check('battery percent as before', c.r(0x0B) == b'\x0b\x4d', c.r(0x0B))
    check('battery millivolts', struct.unpack('>H', c.r(0x11))[0] == 3912, c.r(0x11))
    c.pmu.volt(3401)
    c.ms(2100)
    check('and they follow', struct.unpack('>H', c.r(0x11))[0] == 3401, c.r(0x11))

    p = c.pmu.r
    check('all supplies on after a reset, the other two left alone', p[0x90] == 0xFF and c.r(0x13) == b'\x13\x00', hex(p[0x90]))
    c.write(0x93, 0x28)
    c.ms(30)
    check('two off', p[0x90] == 0xD7, hex(p[0x90]))
    c.write(0x93, 0xC0)
    c.ms(30)
    check('all on again, bits 6 and 7 do nothing', p[0x90] == 0xFF, hex(p[0x90]))
    check('charging: 500 mA, 4.2 V, as the power chip has it', c.r(0x14) == b'\x14\x0b', c.r(0x14))
    c.write(0x94, 0xD0)
    c.ms(30)
    check('1000 mA, 4.0 V, paused', (p[0x62], p[0x64], p[0x18]) == (16, 1, 8), (p[0x62], p[0x64], p[0x18]))
    c.write(0x94, 0x60)
    c.ms(30)
    check('goes on, the rest as it is', (p[0x62], p[0x64], p[0x18]) == (16, 1, 10), (p[0x62], p[0x64], p[0x18]))
    for v in range(256):
        c.write(0x94, v)
        c.ms(12)
        assert (p[0x62] <= 16 or p[0x62] == 19) and 1 <= p[0x64] <= 3, v
    check('no value sets more than 1000 mA (but for 1300, the factory value) or 4.2 V', True)
    c.write(0x94, 0x13)
    c.ms(30)
    check('1300 mA', p[0x62] == 19 and c.r(0x14) == b'\x14\x13', (p[0x62], c.r(0x14)))
    c.write(0x94, 0x14)
    c.ms(30)
    check('a code above it: refused', p[0x62] == 19, p[0x62])
    p[0x64] = 4
    c.ms(2100)
    check('a limit set elsewhere shows as other', c.r(0x14)[1] >> 5 & 3 == 3)
    check('USB limit: 1500 mA, as the power chip has it', c.r(0x16) == b'\x16\x04')
    c.write(0x96, 1)
    c.ms(30)
    check('500 mA', p[0x16] == 1 and c.r(0x16) == b'\x16\x01')
    c.write(0x96, 7)
    c.ms(30)
    check('nothing past 2000 mA', p[0x16] == 1 and c.r(0x16) == b'\x16\x01')
    check('charging time: 12 h', c.r(0x17) == b'\x17\x06')
    c.write(0x97, 7)
    c.ms(30)
    check('20 h, the other bits stay', p[0x67] == 0xF6 and p[0x16] == 1, hex(p[0x67]))
    c.write(0x97, 0)
    c.ms(30)
    check('no limit', p[0x67] == 0x86 and c.r(0x17) == b'\x17\x00', hex(p[0x67]))
    c.write(0x15)
    v = c.read(10)
    check('info', struct.unpack('>BHHbBBBB', v) == (0x15, 0, 4020, 34, 8, 0x55, 1, 2), v)
    p[0] |= 0x20
    c.ms(2100)
    c.write(0x15)
    check('USB voltage once it is plugged in', struct.unpack('>BH', c.read(10)[:3])[1] == 5010)
    p[0] &= ~0x20

    c.keys = {(1, 3)}
    c.ms(60)
    c.keys = set()
    c.ms(60)
    k = c.fifo()
    check('a key: pressed, released', len(k) == 2 and [s for s, _ in k] == [1, 3] and k[0][1] == k[1][1], k)
    for name, keys, btns, code in (('Left', set(), {15}, 0xB4), ('Right', set(), {12}, 0xB7), ('Backspace', {(0, 1)}, set(), 8),
                                   ('Space', {(6, 6)}, set(), 32), ('Up is still PgUp', set(), {13}, 0xD6)):
        c.btns = {2}
        c.ms(60)
        c.keys, c.btns = keys, btns | {2}
        c.ms(60)
        c.keys, c.btns = set(), {2}
        c.ms(60)
        c.btns = set()
        c.ms(60)
        k = [x for x in c.fifo() if x[1] != 0xA2]
        check('Shift + ' + name, k == [(1, code), (3, code)], k)
    c.write(0x85, 0)
    check('backlight can go to 0', c.r(0x05) == b'\x05\x00')
    c.write(0x85, 200)
    check('and back', c.r(0x05) == b'\x05\xc8')

    c.pmu.r[0x49] |= SHORT
    c.ms(50)
    check('power button, short: key 0x91', c.fifo() == [(1, 0x91)] and not c.pmu.off and c.pmu.r[0x49] == 0)

    check('version', c.r(0x01) == b'\x00\x23')
    check('0x10 reads back', c.r(0x10) == b'\x10\x00')
    c.write(0x90, 3)
    c.ms(30)
    check('amplifiers off, wake line released', (c.out('A', 14), c.out('C', 10)) == (0, 1) and c.mode('C', 10) & 12 == 4)
    c.keys = {(1, 3)}
    c.ms(60)
    check('wake line low while a key waits', c.out('C', 10) == 0)
    c.keys = set()
    c.ms(60)
    c.fifo()
    c.ms(30)
    check('released once it is read', c.out('C', 10) == 1)
    c.write(0x90, 0)
    c.ms(30)
    check('all back', (c.out('A', 14), c.out('C', 10)) == (1, None))

    chg = lambda: c.pmu.r[0x69]
    auto = chg()
    c.write(0x92, 0x31)
    c.ms(2500)
    check('LEDs: indicator off, charge LED blinks, and both stay so', c.out('C', 13) == 1 and chg() != auto and c.r(0x12) == b'\x12\x31')
    def flashes(ms):
        n = t = was = 0
        for _ in range(ms // 5):
            c.ms(5)
            on = c.out('C', 13) == 0
            n, t, was = n + (on and not was), t + 5 * on, on
        return n, t
    c.write(0x92, 0x33)
    n, t = flashes(10000)
    check('indicator blinks by itself: 50 ms every 2 s', n == 5 and 200 <= t <= 320 and (c.r(0x18), c.r(0x19)) == (b'\x18\x05', b'\x19\x14'), (n, t))
    c.write(0x98, 10)
    c.write(0x99, 5)
    n, t = flashes(5000)
    check('100 ms every 0.5 s', n == 10 and 900 <= t <= 1150, (n, t))
    c.write(0x99, 0)
    check('0: off', flashes(500) == (0, 0) or flashes(500) == (0, 0))
    c.write(0x92, 0x32)
    c.ms(30)
    for r, v in (0x98, 10), (0x99, 3), (0x9A, 3), (0x92, 0x33):
        c.write(r, v)
    check('3 times, then on again as before', c.out('C', 13) == 0 and flashes(890)[0] == 3 and flashes(500)[1] >= 480 and c.r(0x12) == b'\x12\x32', c.r(0x12))
    c.write(0x9A, 0)
    c.write(0x92, 0x12)
    c.pmu.r[0xA4] = 15
    c.ms(2500)
    check('indicator on and charge LED off, low battery or not', c.out('C', 13) == 0 and chg() == auto, (auto, chg()))
    c.pmu.r[0xA4] = 0
    c.pmu.volt(3912)
    c.ms(2500)
    check('no warning at 0 % and 3.9 V: the gauge just started', chg() == auto)
    c.pmu.r[0xA4] = 1
    c.pmu.volt(3450)
    c.ms(2500)
    check('but the 1 % warning shows', chg() != auto)
    c.pmu.r[0xA4] = 15
    c.pmu.volt(3912)
    c.write(0x92, 0)
    c.ms(2500)
    c.ms(30)
    check('automatic again: a low battery puts the indicator out and the charge LED on', c.out('C', 13) == 1 and chg() != auto)
    c.pmu.r[0xA4] = 77
    c.ms(2500)
    check('and a good one the other way round', c.out('C', 13) == 0 and chg() == auto)
    c.i1.busy = True
    c.ms(500)
    check('a transfer is left alone', c.i1.busy)
    c.sda = 0
    c.ms(700)
    check('a hung I2C slave lets go, and waits while someone else holds the bus', not c.i1.cr1 & 1 and c.out('B', 8) is None)
    c.sda = 1
    c.ms(50)
    check('a hung I2C slave comes back', not c.i1.busy and c.r(0x0B)[0] == 0x0B)
    c.i1.f['BERR'] = 1
    c.run_isrs()
    check('a bus error leaves the I2C slave deaf', not c.i1.cr2 >> 9 & 1 and not c.i1.busy)
    c.ms(150)
    check('which it gets over by itself', c.r(0x0B)[0] == 0x0B)
    check('and counts', c.r(0x20) == b'\x20\x02', c.r(0x20))
    c.i1.f['BTF'] = 1                       # an event the HAL doesn't answer: its interrupt comes again and again
    s = c.slept
    c.ms(400)
    check('an interrupt storm stops loop()', c.slept == s)
    c.ms(400)
    check('but not for long', c.slept > s and c.r(0x20) == b'\x20\x03', c.r(0x20))
    # events come as keys, only those asked for
    P = c.pmu.r
    P[0x49] |= VBUS_INSERT
    c.ms(60)
    check('no event unasked', c.fifo() == [])
    c.write(0x9B, 0xFF)
    for r, b, n in (0x49, 0x80, 0), (0x49, 0x40, 1), (0x49, 0x20, 2), (0x49, 0x10, 3), (0x4A, 0x08, 4), (0x4A, 0x10, 5):
        P[r] |= b
        c.ms(60)
        k = c.fifo()
        check('event %d' % n, k == [(1, 0xE0 + n)], k)
    c.write(0x90, 2)
    c.hp = 1
    c.ms(300)
    line = c.out('C', 10)
    k = c.fifo()
    c.hp = 0
    c.ms(300)
    k += c.fifo()
    check('headphones in and out, and events pull the wake line', k == [(1, 0xE6), (1, 0xE7)] and line == 0, (k, line))
    c.write(0x90, 0)
    c.write(0x9B, 0)

    def pmu(n):
        c.write(0x9C, n)
        c.write(0x1C)
        early = c.read(3)
        c.ms(30)
        c.write(0x1C)
        return early, c.read(3)
    check('any power chip register, 0xFF until it is read', pmu(0xA4) == (bytes((0x1C, 0xFF, 0)), bytes((0x1C, 0xA4, P[0xA4]))), pmu(0xA4))
    before = bytes(P)
    [pmu(n) for n in range(255)]
    check('reading them all changes none', bytes(P) == before)

    # hold time, repeat, debounce
    def hold(ms):
        c.keys = {(4, 0)}           # F1: held is a state of its own
        c.ms(ms)
        c.keys = set()
        c.ms(100)
        return [x for x, _ in c.fifo()]
    k = hold(290), hold(1000)
    check('held after 0.3 s, again every 0.12 s', k[0] == [1, 3] and k[1][:2] == [1, 2] and k[1].count(2) in (6, 7), k)
    c.write(0x9D, 80)
    c.write(0x9E, 4)
    k = hold(700), hold(1000)
    check('after 0.8 s, every 40 ms (seen by the next scan)', k[0] == [1, 3] and k[1].count(2) in (4, 5, 6), k)
    c.write(0x9D, 30)
    c.write(0x9E, 10)
    c.write(0x86, 50)
    k = hold(30), hold(120)
    c.keys = {(4, 0)}
    c.ms(150)
    c.keys = set()
    c.ms(25)
    c.keys = {(4, 0)}
    c.ms(100)
    c.keys = set()
    c.ms(200)
    k += c.fifo(),
    check('debounce 50 ms: a short contact is none, a short gap neither', k == ([], [1, 3], [(1, 0x81), (3, 0x81)]), k)
    c.write(0x86, 0)

    # backlights: compare registers of the PWM timers (PA8 = TIM1 channel 1, PC8 = TIM3 channel 3)
    lcd, kbd = lambda: c.reg.get(0x40012C34, 0), lambda: c.reg.get(0x4000043C, 0)
    c.write(0x85, 0)
    c.write(0x8A, 0)
    c.ms(30)
    check('light at once', (lcd(), kbd()) == (0, 0), (lcd(), kbd()))
    c.write(0x85, 200)
    c.ms(30)
    full = lcd()
    c.write(0x9F, 50)
    c.write(0x85, 0)
    c.write(0x8A, 200)
    seen = []
    for _ in range(11):
        c.ms(50)
        seen.append((lcd(), kbd()))
    l, b = zip(*seen)
    check('0.5 s of fading, down and up', l[-1] == 0 and abs(b[-1] - full) <= 1 and 0.35 < l[4] / full < 0.65 and 0.35 < b[4] / full < 0.65
          and list(l) == sorted(l, reverse=True) and list(b) == sorted(b) and c.r(0x05) == b'\x05\x00', (full, seen))
    c.write(0x9F, 0)
    c.write(0x8A, 0)
    c.write(0x85, 200)

    c.hp = 1
    c.ms(30)
    check('headphones: amplifiers off', c.out('A', 14) == 0)
    c.hp = 0
    c.ms(300)
    check('a short contact is not reported', c.r(0x04) == b'\x00\x00')
    c.hp = 1
    c.ms(300)
    check('headphones reported', c.r(0x04) == b'\x80\x00', c.r(0x04))
    c.write(0x93, 8)
    c.ms(30)
    c.hp = 0
    c.ms(300)
    check('kept while their supply is off', c.r(0x04) == b'\x80\x00')
    c.write(0x93, 0)
    c.ms(300)
    check('unplugged', c.r(0x04) == b'\x00\x00' and c.out('A', 14) == 1)

    check('0x0E can be asked without switching off', c.r(0x0E) == b'\x0e\x01')
    c.ms(3000)
    check('still on', not c.pmu.off)
    for r in 0x85, 0x8A, 0x90, 0x92, 0x8E:
        was = c.r(r & 0x7F)
        c.write(r)
        assert c.r(r & 0x7F) == was, hex(r)
    c.ms(3000)
    check('nor by a write that was cut off', not c.pmu.off)
    c.write(0x8E, 2)
    c.ms(1000)
    c.write(0x8E, 0)
    c.ms(3000)
    check('power off, canceled', not c.pmu.off)
    c.write(0x8E, 2)
    c.ms(1900)
    check('power off waits', not c.pmu.off and c.r(0x0B)[0] == 0x0B)
    c.ms(200)
    check('then switches off', c.pmu.off and c.out('A', 13) == 0)

    c = Chip(image)
    c.ms(100)
    c.until(lambda: c.out('A', 13) == 1, 'PA13')
    c.ms(100)
    check('charging and limits are readable at once', (c.r(0x14)[1], c.r(0x16)[1], c.r(0x17)[1]) == (0x0B, 4, 6))

    c = booted(image)
    c.write(0x8E, 0x82)
    c.ms(1900)
    ok = not c.pmu.cycle
    c.ms(200)
    check('power cycle after 2 s', ok and c.pmu.cycle and not c.pmu.off)

    c = booted(image)
    check('power button held 6 s: the power chip switches off by itself', c.pmu.r[0x22] & 3 == 2 and c.pmu.r[0x27] >> 2 & 3 == 1)
    c.pmu.r[0x49] |= LONG
    c.ms(3000)
    check('held 1.5 s: key 0x91 as held, the module decides', c.fifo() == [(2, 0x91)] and not c.pmu.off)
    c.ms(8000)
    check('and the press that switched it on switches nothing off', not c.pmu.off)
    c.pmu.r[0x49] |= LONG
    c.ms(4000)
    check('later on it waits for the module', not c.pmu.off)
    c.ms(1200)
    check('and switches off without its answer', c.pmu.off)

    c = booted(image)
    c.pmu.r[0xA4] = 0
    c.ms(2100)
    c.pmu.r[0xA4] = 50
    c.ms(8200)
    check('one 0 % reading does not switch off', not c.pmu.off)
    c.pmu.r[0xA4] = 0
    c.ms(20000)
    check('nor 0 % for 20 s at 3.9 V', not c.pmu.off)
    c.pmu.volt(3400)
    c.ms(6000)
    check('nor 6 s at 3.4 V', not c.pmu.off)
    c.ms(4300)
    check('0 % for 10 s at 3.4 V does', c.pmu.off)

    c = booted(image)
    c.reg[0x40006C08] = 0
    check('0x0F: above the bootloader', c.r(0x0F) == b'\x0f\xb1', c.r(0x0F))
    c.write(0x8F, 0xB0)
    try:
        c.ms(100)
        ok = False
    except AssertionError as e:
        ok = 'system reset' in str(e) and c.reg.get(0x40006C04) == 0xB007
    check('0xB0 there restarts into flashing mode', ok)
    print('%d checks passed' % n_ok)


main()
