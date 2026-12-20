# SPDX-License-Identifier: MIT
# Origin: patapovich/pcb800869-rtd2556vd (patches/dis8051.py) - see LICENSE-pcb800869-MIT
"""Compact 8051 disassembler (full opcode table) for checking patches.
usage: dis8051.py IMAGE BANK:ADDR [COUNT]"""
import sys

SFR = {0x80: 'P0', 0x81: 'SP', 0x82: 'DPL', 0x83: 'DPH', 0x86: 'DPS', 0x87: 'PCON', 0x88: 'TCON', 0x89: 'TMOD',
       0x8A: 'TL0', 0x8B: 'TL1', 0x8C: 'TH0', 0x8D: 'TH1', 0x8E: 'CKCON', 0x90: 'P1', 0x92: 'MPAGE', 0x98: 'SCON',
       0x99: 'SBUF', 0xA0: 'P2', 0xA8: 'IE', 0xB0: 'P3', 0xB8: 'IP', 0xC8: 'T2CON', 0xCA: 'RCAP2L', 0xCB: 'RCAP2H',
       0xCC: 'TL2', 0xCD: 'TH2', 0xD0: 'PSW', 0xE0: 'ACC', 0xF0: 'B'}
BIT = {0x8C: 'TR0', 0x8D: 'TF0', 0x8E: 'TR1', 0x8F: 'TF1', 0xA9: 'ET0', 0xAB: 'ET1', 0xAD: 'ET2', 0xAF: 'EA',
       0xB9: 'PT0', 0xBB: 'PT1', 0xBD: 'PT2', 0xCA: 'TR2', 0xCF: 'TF2', 0xD7: 'CY'}


def d(v): return SFR.get(v, '%02Xh' % v)


def bt(v):
    if v in BIT: return BIT[v]
    if v < 0x80: return '%02Xh.%d' % (0x20 + v // 8, v % 8)
    return '%s.%d' % (d(v & 0xF8), v & 7)


def one(m, pc):
    op = m[pc]; b1 = m[pc + 1] if pc + 1 < len(m) else 0; b2 = m[pc + 2] if pc + 2 < len(m) else 0
    r = lambda x, n: '%04X' % ((pc + n + (x - 256 if x > 127 else x)) & 0xFFFF)
    lo, hi = op & 0x0F, op >> 4
    if lo == 1:
        a11 = ((pc + 2) & 0xF800) | (hi >> 1) << 8 | b1
        return 2, ('ACALL' if hi & 1 else 'AJMP') + ' %04X' % a11
    if op >= 0x08 and lo >= 8:
        rn = 'R%d' % (lo - 8)
        T = {0: ('INC %s', 1), 1: ('DEC %s', 1), 2: ('ADD A,%s', 1), 3: ('ADDC A,%s', 1), 4: ('ORL A,%s', 1),
             5: ('ANL A,%s', 1), 6: ('XRL A,%s', 1), 7: ('MOV %s,#%02Xh', 2), 8: ('MOV %s,%s', 2), 9: ('SUBB A,%s', 1),
             10: ('MOV %s,%s', 2), 11: ('CJNE %s,#%02Xh,%s', 3), 12: ('XCH A,%s', 1), 13: ('DJNZ %s,%s', 2),
             14: ('MOV A,%s', 1), 15: ('MOV %s,A', 1)}
        f, n = T[hi]
        if hi == 7: return 2, f % (rn, b1)
        if hi == 8: return 2, 'MOV %s,%s' % (d(b1), rn)
        if hi == 10: return 2, 'MOV %s,%s' % (rn, d(b1))
        if hi == 11: return 3, 'CJNE %s,#%02Xh,%s' % (rn, b1, r(b2, 3))
        if hi == 13: return 2, 'DJNZ %s,%s' % (rn, r(b1, 2))
        return 1, f % rn
    if lo in (6, 7):
        ri = '@R%d' % (lo - 6)
        T = {0: 'INC %s', 1: 'DEC %s', 2: 'ADD A,%s', 3: 'ADDC A,%s', 4: 'ORL A,%s', 5: 'ANL A,%s', 6: 'XRL A,%s',
             9: 'SUBB A,%s', 12: 'XCH A,%s', 13: 'XCHD A,%s', 14: 'MOV A,%s', 15: 'MOV %s,A'}
        if hi == 7: return 2, 'MOV %s,#%02Xh' % (ri, b1)
        if hi == 8: return 2, 'MOV %s,%s' % (d(b1), ri)
        if hi == 10: return 2, 'MOV %s,%s' % (ri, d(b1))
        if hi == 11: return 3, 'CJNE %s,#%02Xh,%s' % (ri, b1, r(b2, 3))
        return 1, T[hi] % ri
    X = {
        0x00: (1, 'NOP'), 0x02: (3, 'LJMP %04X' % (b1 << 8 | b2)), 0x03: (1, 'RR A'), 0x04: (1, 'INC A'),
        0x05: (2, 'INC %s' % d(b1)), 0x10: (3, 'JBC %s,%s' % (bt(b1), r(b2, 3))), 0x12: (3, 'LCALL %04X' % (b1 << 8 | b2)),
        0x13: (1, 'RRC A'), 0x14: (1, 'DEC A'), 0x15: (2, 'DEC %s' % d(b1)), 0x20: (3, 'JB %s,%s' % (bt(b1), r(b2, 3))),
        0x22: (1, 'RET'), 0x23: (1, 'RL A'), 0x24: (2, 'ADD A,#%02Xh' % b1), 0x25: (2, 'ADD A,%s' % d(b1)),
        0x30: (3, 'JNB %s,%s' % (bt(b1), r(b2, 3))), 0x32: (1, 'RETI'), 0x33: (1, 'RLC A'), 0x34: (2, 'ADDC A,#%02Xh' % b1),
        0x35: (2, 'ADDC A,%s' % d(b1)), 0x40: (2, 'JC %s' % r(b1, 2)), 0x42: (2, 'ORL %s,A' % d(b1)),
        0x43: (3, 'ORL %s,#%02Xh' % (d(b1), b2)), 0x44: (2, 'ORL A,#%02Xh' % b1), 0x45: (2, 'ORL A,%s' % d(b1)),
        0x50: (2, 'JNC %s' % r(b1, 2)), 0x52: (2, 'ANL %s,A' % d(b1)), 0x53: (3, 'ANL %s,#%02Xh' % (d(b1), b2)),
        0x54: (2, 'ANL A,#%02Xh' % b1), 0x55: (2, 'ANL A,%s' % d(b1)), 0x60: (2, 'JZ %s' % r(b1, 2)),
        0x62: (2, 'XRL %s,A' % d(b1)), 0x63: (3, 'XRL %s,#%02Xh' % (d(b1), b2)), 0x64: (2, 'XRL A,#%02Xh' % b1),
        0x65: (2, 'XRL A,%s' % d(b1)), 0x70: (2, 'JNZ %s' % r(b1, 2)), 0x72: (2, 'ORL C,%s' % bt(b1)),
        0x73: (1, 'JMP @A+DPTR'), 0x74: (2, 'MOV A,#%02Xh' % b1), 0x75: (3, 'MOV %s,#%02Xh' % (d(b1), b2)),
        0x80: (2, 'SJMP %s' % r(b1, 2)), 0x82: (2, 'ANL C,%s' % bt(b1)), 0x83: (1, 'MOVC A,@A+PC'), 0x84: (1, 'DIV AB'),
        0x85: (3, 'MOV %s,%s' % (d(b2), d(b1))), 0x90: (3, 'MOV DPTR,#%04Xh' % (b1 << 8 | b2)),
        0x92: (2, 'MOV %s,C' % bt(b1)), 0x93: (1, 'MOVC A,@A+DPTR'), 0x94: (2, 'SUBB A,#%02Xh' % b1),
        0x95: (2, 'SUBB A,%s' % d(b1)), 0xA0: (2, 'ORL C,/%s' % bt(b1)), 0xA2: (2, 'MOV C,%s' % bt(b1)),
        0xA3: (1, 'INC DPTR'), 0xA4: (1, 'MUL AB'), 0xA5: (1, 'DB A5'), 0xB0: (2, 'ANL C,/%s' % bt(b1)),
        0xB2: (2, 'CPL %s' % bt(b1)), 0xB3: (1, 'CPL C'), 0xB4: (3, 'CJNE A,#%02Xh,%s' % (b1, r(b2, 3))),
        0xB5: (3, 'CJNE A,%s,%s' % (d(b1), r(b2, 3))), 0xC0: (2, 'PUSH %s' % d(b1)), 0xC2: (2, 'CLR %s' % bt(b1)),
        0xC3: (1, 'CLR C'), 0xC4: (1, 'SWAP A'), 0xC5: (2, 'XCH A,%s' % d(b1)), 0xD0: (2, 'POP %s' % d(b1)),
        0xD2: (2, 'SETB %s' % bt(b1)), 0xD3: (1, 'SETB C'), 0xD4: (1, 'DA A'), 0xD5: (3, 'DJNZ %s,%s' % (d(b1), r(b2, 3))),
        0xE0: (1, 'MOVX A,@DPTR'), 0xE2: (1, 'MOVX A,@R0'), 0xE3: (1, 'MOVX A,@R1'), 0xE4: (1, 'CLR A'),
        0xE5: (2, 'MOV A,%s' % d(b1)), 0xF0: (1, 'MOVX @DPTR,A'), 0xF2: (1, 'MOVX @R0,A'), 0xF3: (1, 'MOVX @R1,A'),
        0xF4: (1, 'CPL A'), 0xF5: (2, 'MOV %s,A' % d(b1)), 0xB6: None}
    return X.get(op) or (1, 'DB %02Xh' % op)


def dis(m, pc, n, base_label=''):
    out = []
    for _ in range(n):
        ln, txt = one(m, pc)
        out.append('%s%04X  %-9s %s' % (base_label, pc, ' '.join('%02X' % x for x in m[pc:pc + ln]), txt))
        pc += ln
    return out


if __name__ == '__main__':
    img = open(sys.argv[1], 'rb').read()
    bank, addr = sys.argv[2].split(':'); bank = int(bank); addr = int(addr, 16)
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 30
    m = img[bank * 0x10000:(bank + 1) * 0x10000]
    print('\n'.join(dis(m, addr, n, '%d:' % bank)))
