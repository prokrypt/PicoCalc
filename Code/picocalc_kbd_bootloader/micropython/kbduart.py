"""kbduart: write the whole flash of the PicoCalc keyboard chip (STM32F103) from the ESP32-P4 module, through the
chip's own serial loader. For the first install of the I2C bootloader; after that use kbdflash.py.

Wires: J702 pin 4 (chip RX) to J703 pin 7 (GP28), best through 1 kOhm, J702 pin 5 (chip TX) to J702 pin 3 (GP0, here an
input: usbrepl() off). Switch 1 on, reset button of the mainboard with no key held, switch 1 off again: while it is on,
the CH340 drives the chip's RX as well. The keyboard is dead and the screen dark from the reset on, so over WiFi:

    import kbduart
    kbduart.probe()
    kbduart.backup('/sd/kbd/before.bin')                                  # reads only, 64 KB
    kbduart.flash('/sd/kbd/combined.bin', '/sd/kbd/before.bin', 'sha256') # erases only the pages that change
    # the reset button starts the new firmware; then take the wires off

The chip's loader is in ROM: whatever breaks off, repeat from the reset button on. backup() needs a chip without read
protection; removing the protection would erase it, so that isn't offered here.
"""
import hashlib
import os
from binascii import hexlify

BASE = 0x08000000
SIZE = 0x10000
PAGE = 1024
N = 256         # bytes per command
ACK, NACK = 0x79, 0x1F


class Error(Exception):
    pass


def _xor(b):
    x = 0
    for c in b:
        x ^= c
    return x


class Rom:
    def __init__(self, uart=None):
        if uart is None:
            import __main__
            if getattr(__main__, '_p4_u', None):
                raise Error('usbrepl() is on: it drives GP0')
            from machine import Pin, UART
            Pin(52, Pin.IN)
            uart = UART(2, 57600, bits=8, parity=0, stop=1, tx=21, rx=52, timeout=1000, timeout_char=20, rxbuf=1024)
        self.u = uart
        while uart.any():
            uart.read()
        for _ in range(2):              # sets the chip's baud rate: ACK. Set already: two bytes of a wrong command, NACK
            uart.write(b'\x7f')
            r = uart.read(1)
            if r:
                break
        if not r or r[0] not in (ACK, NACK):
            raise Error('no answer (%r): wires, switch 1 on, reset button, switch 1 off' % r)
        self.cmd(0x02, 'id')
        n = self.get(1)[0] + 1
        self.id = int.from_bytes(self.get(n), 'big')
        self.ack('id')
        if self.id != 0x410:
            raise Error('chip id 0x%03x, not the 0x410 of an STM32F103x8' % self.id)

    def get(self, n):
        b = b''
        while len(b) < n:
            r = self.u.read(n - len(b))
            if not r:
                raise Error('the chip stopped answering')
            b += r
        return b

    def ack(self, what, tries=1):
        for _ in range(tries):
            r = self.u.read(1)
            if r:
                break
        if not r or r[0] != ACK:
            raise Error('%s: %s' % (what, 'refused' if r and r[0] == NACK else 'no answer' if not r else 'got %r' % r))

    def cmd(self, c, what):
        self.u.write(bytes((c, c ^ 0xFF)))
        self.ack(what)

    def addr(self, a, what):
        b = a.to_bytes(4, 'big')
        self.u.write(b + bytes((_xor(b),)))
        self.ack(what)

    def read(self, a, n):
        self.cmd(0x11, 'read (protected?)')
        self.addr(a, 'read address')
        self.u.write(bytes((n - 1, n - 1 ^ 0xFF)))
        self.ack('read length')
        return self.get(n)

    def erase(self, page):
        self.cmd(0x43, 'erase')
        self.u.write(bytes((0, page, page)))
        self.ack('erase page %d' % page, 3)

    def write(self, a, data):
        self.cmd(0x31, 'write')
        self.addr(a, 'write address')
        b = bytes((len(data) - 1,)) + data
        self.u.write(b + bytes((_xor(b),)))
        self.ack('write 0x%08x' % a, 3)


def _bar(what, i, n):
    print('\r[kbd] %s %3d%%' % (what, i * 100 // n), end='' if i < n else '\n')


def _dump(rom, what):
    out = bytearray(SIZE)
    for o in range(0, SIZE, N):
        out[o:o + N] = rom.read(BASE + o, N)
        _bar(what, o + N, SIZE)
    return out


def probe(uart=None):
    print('[kbd] chip id 0x%03x: ok' % Rom(uart).id)


def backup(path, uart=None):
    rom = Rom(uart)
    a = _dump(rom, 'reading')
    if a != _dump(rom, 'reading again'):
        raise Error('two reads differ, nothing saved')
    try:
        os.stat(path)
    except OSError:
        with open(path, 'wb') as f:
            f.write(a)
    with open(path, 'rb') as f:         # an older backup stays, and must be of the same firmware
        if f.read() != a:
            raise Error(path + ' is there already and differs, or was not written well')
    print('[kbd] saved', path, hexlify(hashlib.sha256(a).digest()).decode())


def flash(path, saved, sha256, uart=None):
    with open(path, 'rb') as f:
        new = f.read()
    if hexlify(hashlib.sha256(new).digest()).decode() != sha256:
        raise Error('%s: wrong sha256, nothing written' % path)
    if not PAGE < len(new) <= SIZE:
        raise Error('%s: %d bytes' % (path, len(new)))
    new += b'\xff' * (SIZE - len(new))
    with open(saved, 'rb') as f:
        if len(f.read()) != SIZE:
            raise Error(saved + ' is no backup, nothing written')
    rom = Rom(uart)
    now = _dump(rom, 'reading')
    todo = [p for p in range(SIZE // PAGE) if now[p * PAGE:(p + 1) * PAGE] != new[p * PAGE:(p + 1) * PAGE]]
    blank = b'\xff' * N
    for i, p in enumerate(todo):
        if any(now[o:o + N] != blank for o in range(p * PAGE, (p + 1) * PAGE, N)):
            rom.erase(p)
        for o in range(p * PAGE, (p + 1) * PAGE, N):
            if new[o:o + N] != blank:
                rom.write(BASE + o, new[o:o + N])
        _bar('writing', i + 1, len(todo))
    if _dump(rom, 'comparing') != new:
        raise Error('the flash differs from the file: run flash() again, do not reset')
    print('[kbd] done, %d pages written. Now the reset button' % len(todo))
