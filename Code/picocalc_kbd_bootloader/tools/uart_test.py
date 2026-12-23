#!/usr/bin/env python3
"""kbduart.py against a model of the STM32F1's ROM loader (ST AN3155). python3 tools/uart_test.py"""
import hashlib
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'micropython'))
import kbduart as k

A, B = b'\x79', b'\x1f'


class Loader:
    def __init__(self, mem, rdp=False, cid=0x410, die_after=None, flip=None):
        self.mem, self.rdp, self.cid, self.die, self.flip = bytearray(mem), rdp, cid, die_after, flip
        self.baud, self.out, self.erased, self.st, self.reads = False, b'', [], None, 0
        self.half = b''

    def any(self):
        return len(self.out)

    def read(self, n=-1):
        r, self.out = (self.out, b'') if n < 0 else (self.out[:n], self.out[n:])
        return r or None

    def write(self, b):
        if self.die is not None:
            self.die -= 1
            if self.die < 0:
                return
        if not self.baud:
            assert b == b'\x7f', b
            self.baud, self.out = True, A
        elif self.st is None:
            b, self.half = self.half + b, b''
            if len(b) == 1:             # waits for the complement
                self.half = b
                return
            assert len(b) == 2, b
            if b[0] ^ b[1] != 0xFF:
                self.out += B
                return
            if b[0] == 0x02:
                self.out += A + b'\x01' + self.cid.to_bytes(2, 'big') + A
            elif self.rdp:
                self.out += B
            else:
                self.st, self.out = (b[0],), self.out + A
        elif self.st[0] == 0x43:
            n, pages, x = b[0], b[1:-1], b[-1]
            assert n + 1 == len(pages) and x == k._xor(b[:-1])
            for p in pages:
                self.erased.append(p)
                self.mem[p * 1024:p * 1024 + 1024] = b'\xff' * 1024
            self.st, self.out = None, self.out + A
        elif len(self.st) == 1:
            assert len(b) == 5 and k._xor(b) == 0
            self.st, self.out = self.st + (int.from_bytes(b[:4], 'big') - 0x08000000,), self.out + A
        elif self.st[0] == 0x11:
            assert len(b) == 2 and b[0] ^ b[1] == 0xFF
            d = bytearray(self.mem[self.st[1]:self.st[1] + b[0] + 1])
            self.reads += 1
            if self.reads == self.flip:
                d[7] ^= 1
            self.st, self.out = None, self.out + A + d
        else:
            d, o = b[1:-1], self.st[1]
            assert k._xor(b) == 0 and b[0] + 1 == len(d) and len(d) % 4 == 0
            assert self.mem[o:o + len(d)] == b'\xff' * len(d), 'written without an erase'
            self.mem[o:o + len(d)] = d
            self.st, self.out = None, self.out + A


def raises(what, f, *a):
    try:
        f(*a)
    except k.Error as e:
        assert what in str(e), e
        return
    raise AssertionError('no error: ' + what)


d = tempfile.mkdtemp()
old = os.urandom(45000) + b'\xff' * (65536 - 45000)
new = os.urandom(3148) + b'\xff' * (8192 - 3148) + os.urandom(41060) + b'\xff' * (64512 - 8192 - 41060) + os.urandom(16)
new = new[:2048] + old[2048:3072] + new[3072:]             # one page the same
img, sav, sha = d + '/new.bin', d + '/old.bin', hashlib.sha256(new).hexdigest()
open(img, 'wb').write(new)
full = new + b'\xff' * (65536 - len(new))

raises('no answer', k.probe, Loader(old, die_after=0))
raises('0x414', k.probe, Loader(old, cid=0x414))
raises('protected', k.backup, sav, Loader(old, rdp=True))
raises('differ', k.backup, sav, Loader(old, flip=300))
assert not os.path.exists(sav)
u = Loader(old)
k.backup(sav, u)
assert open(sav, 'rb').read() == old and u.mem == old and not u.erased
k.backup(sav, u)                                           # a second session, baud rate already set
raises('differs', k.backup, sav, Loader(full))
assert open(sav, 'rb').read() == old

raises('sha256', k.flash, img, sav, '0' * 64, u)
try:
    k.flash(img, d + '/none', sha, u)
    raise AssertionError('flashed without a backup')
except OSError:
    pass
assert u.mem == old and not u.erased
k.flash(img, sav, sha, u)
assert u.mem == full and len(u.erased) == len(set(u.erased)) and 2 not in u.erased and max(u.erased) == 43, u.erased
u.erased.clear()
k.flash(img, sav, sha, u)
assert not u.erased and u.mem == full
u = Loader(old, die_after=1000)                            # breaks off in the middle, then a reset
raises('answer', k.flash, img, sav, sha, u)
assert u.mem not in (old, full)
u = Loader(u.mem)
k.flash(img, sav, sha, u)
assert u.mem == full
raises('differs from the file', k.flash, img, sav, sha, Loader(full, flip=400))
print('uart_test: all passed')
