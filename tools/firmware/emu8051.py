# SPDX-License-Identifier: MIT
# Origin: patapovich/pcb800869-rtd2556vd (patches/emu8051.py) - see LICENSE-pcb800869-MIT
"""Minimal 8051 emulator for the opcodes the patches use; runs the real machine code."""


class CPU:
    def __init__(self, code, org, xdata):
        self.code, self.org, self.x = code, org, dict(xdata)
        self.iram = bytearray(256); self.sp = 0x60; self.cy = 0; self.steps = 0
        self.dptr = 0

    # SFR/IRAM direct access
    def rd(self, a):
        if a == 0xE0: return self.iram[0xE0]
        if a == 0x82: return self.dptr & 0xFF
        if a == 0x83: return self.dptr >> 8
        return self.iram[a]

    def wr(self, a, v):
        v &= 0xFF
        if a == 0x82: self.dptr = (self.dptr & 0xFF00) | v
        elif a == 0x83: self.dptr = (self.dptr & 0xFF) | v << 8
        else: self.iram[a] = v

    @property
    def A(self): return self.iram[0xE0]
    @A.setter
    def A(self, v): self.iram[0xE0] = v & 0xFF

    def R(self, n): return self.iram[n]
    def setR(self, n, v): self.iram[n] = v & 0xFF

    def push(self, v): self.sp += 1; self.iram[self.sp] = v & 0xFF
    def pop(self): v = self.iram[self.sp]; self.sp -= 1; return v

    def run(self, entry, max_steps=200000):
        pc = entry
        self.push(0xFF); self.push(0xFF)          # sentinel return 0xFFFF
        while pc != 0xFFFF:
            self.steps += 1
            if self.steps > max_steps: raise RuntimeError('runaway')
            c = self.code; o = pc - self.org
            op = c[o]; b1 = c[o + 1] if o + 1 < len(c) else 0; b2 = c[o + 2] if o + 2 < len(c) else 0
            rel = lambda b: b - 256 if b > 127 else b
            if op == 0x90: self.dptr = b1 << 8 | b2; pc += 3
            elif op == 0xE0: self.A = self.x.get(self.dptr, 0); pc += 1
            elif op == 0xF0: self.x[self.dptr] = self.A; pc += 1
            elif op == 0x04: self.A = (self.A + 1) & 0xFF; pc += 1
            elif op == 0xA3: self.dptr = (self.dptr + 1) & 0xFFFF; pc += 1
            elif op == 0x54: self.A &= b1; pc += 2
            elif op == 0x64: self.A ^= b1; pc += 2
            elif op == 0x44: self.A |= b1; pc += 2
            elif op == 0x74: self.A = b1; pc += 2
            elif op == 0xE4: self.A = 0; pc += 1
            elif op == 0x14: self.A = (self.A - 1) & 0xFF; pc += 1
            elif op == 0x24 or 0x28 <= op <= 0x2F:
                v = b1 if op == 0x24 else self.R(op - 0x28)
                s = self.A + v; self.cy = s >> 8; self.A = s; pc += 2 if op == 0x24 else 1
            elif op == 0x34 or 0x38 <= op <= 0x3F:
                v = b1 if op == 0x34 else self.R(op - 0x38)
                s = self.A + v + self.cy; self.cy = s >> 8; self.A = s; pc += 2 if op == 0x34 else 1
            elif op == 0x94 or 0x98 <= op <= 0x9F:
                v = b1 if op == 0x94 else self.R(op - 0x98)
                s = self.A - v - self.cy; self.cy = 1 if s < 0 else 0; self.A = s; pc += 2 if op == 0x94 else 1
            elif op == 0xC3: self.cy = 0; pc += 1
            elif op == 0xD3: self.cy = 1; pc += 1
            elif op == 0x33: n = self.A << 1 | self.cy; self.cy = n >> 8; self.A = n; pc += 1
            elif op == 0x13: n = self.A | self.cy << 8; self.cy = n & 1; self.A = n >> 1; pc += 1
            elif 0x48 <= op <= 0x4F: self.A = self.A | self.R(op - 0x48); pc += 1
            elif op in (0x45, 0x55, 0x65):
                v = self.rd(b1); self.A = (self.A | v) if op == 0x45 else (self.A & v) if op == 0x55 else (self.A ^ v); pc += 2
            elif op == 0x73: pc = (self.dptr + self.A) & 0xFFFF
            elif 0xE8 <= op <= 0xEF: self.A = self.R(op - 0xE8); pc += 1
            elif 0xF8 <= op <= 0xFF: self.setR(op - 0xF8, self.A); pc += 1
            elif 0x78 <= op <= 0x7F: self.setR(op - 0x78, b1); pc += 2
            elif 0xA8 <= op <= 0xAF: self.setR(op - 0xA8, self.rd(b1)); pc += 2
            elif 0x08 <= op <= 0x0F: self.setR(op - 0x08, self.R(op - 0x08) + 1); pc += 1
            elif op == 0x75: self.wr(b1, b2); pc += 3
            elif op == 0xF5: self.wr(b1, self.A); pc += 2
            elif op == 0xC0: self.push(self.rd(b1)); pc += 2
            elif op == 0xD0: self.wr(b1, self.pop()); pc += 2
            elif op == 0x12: r = pc + 3; self.push(r & 0xFF); self.push(r >> 8); pc = b1 << 8 | b2
            elif op == 0x02: pc = b1 << 8 | b2
            elif op == 0x22: hi = self.pop(); lo = self.pop(); pc = hi << 8 | lo
            elif op == 0x80: pc += 2 + rel(b1)
            elif op == 0x40: pc += 2 + (rel(b1) if self.cy else 0)
            elif op == 0x50: pc += 2 + (rel(b1) if not self.cy else 0)
            elif op == 0x60: pc += 2 + (rel(b1) if self.A == 0 else 0)
            elif op == 0x70: pc += 2 + (rel(b1) if self.A != 0 else 0)
            elif op == 0xB4 or 0xB8 <= op <= 0xBF:
                v = self.A if op == 0xB4 else self.R(op - 0xB8)
                self.cy = 1 if v < b1 else 0; pc += 3 + (rel(b2) if v != b1 else 0)
            elif op == 0xD5:
                n = (self.rd(b1) - 1) & 0xFF; self.wr(b1, n); pc += 3 + (rel(b2) if n else 0)
            else: raise RuntimeError('opcode %02X at %04X' % (op, pc))
        return self
