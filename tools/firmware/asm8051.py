# SPDX-License-Identifier: MIT
# Origin: patapovich/pcb800869-rtd2556vd (patches/asm8051.py) - see LICENSE-pcb800869-MIT
"""Tiny two-pass 8051 assembler for the handful of instructions the patches use."""
import re

REG = {f'R{i}': i for i in range(8)}
SFR = {'ACC': 0xE0, 'B': 0xF0, 'DPL': 0x82, 'DPH': 0x83, 'AR0': 0x00}


def num(s):
    s = s.strip().lstrip('#')
    return int(s, 16) if s.lower().startswith('0x') else int(s)


def assemble(src, org):
    lines = []
    for raw in src.splitlines():
        line = raw.split(';')[0].strip()
        if not line:
            continue
        m = re.match(r'^(\w+):\s*(.*)$', line)
        if m:
            lines.append(('label', m.group(1)))
            line = m.group(2).strip()
            if not line:
                continue
        lines.append(('ins', line))

    def enc(ins, pc, labels):
        op, _, rest = ins.partition(' ')
        op = op.upper()
        a = [x.strip() for x in rest.split(',')] if rest.strip() else []
        U = [x.upper() for x in a]

        def rel(t, size):
            if labels is None:
                return 0
            off = labels[t] - (pc + size)
            if not -128 <= off <= 127:
                raise ValueError('rel out of range: %s at %04X' % (ins, pc))
            return off & 0xFF

        def addr(t):
            return 0 if labels is None else labels[t] if t in labels else num(t)

        if op == 'MOV':
            d, s = U
            if d == 'DPTR':
                v = num(a[1]); return [0x90, v >> 8, v & 0xFF]
            if d == 'A' and s in REG: return [0xE8 + REG[s]]
            if d == 'A' and s.startswith('#'): return [0x74, num(a[1])]
            if d == 'A' and s in SFR: return [0xE5, SFR[s]]
            if d in REG and s == 'A': return [0xF8 + REG[d]]
            if d in REG and s.startswith('#'): return [0x78 + REG[d], num(a[1])]
            if d in REG and s in SFR: return [0xA8 + REG[d], SFR[s]]
            if d in SFR and s == 'A': return [0xF5, SFR[d]]
            if d in SFR and s.startswith('#'): return [0x75, SFR[d], num(a[1])]
        if op == 'MOVX':
            if U == ['A', '@DPTR']: return [0xE0]
            if U == ['@DPTR', 'A']: return [0xF0]
        if op == 'INC' and U == ['DPTR']: return [0xA3]
        if op == 'INC' and U == ['A']: return [0x04]
        if op == 'INC' and U[0] in REG: return [0x08 + REG[U[0]]]
        if op == 'DEC' and U == ['A']: return [0x14]
        if op in ('ANL', 'ORL', 'XRL', 'ADD', 'ADDC', 'SUBB') and U[0] == 'A':
            base = {'ANL': 0x50, 'ORL': 0x40, 'XRL': 0x60, 'ADD': 0x20, 'ADDC': 0x30, 'SUBB': 0x90}[op]
            if U[1].startswith('#'): return [base + 4, num(a[1])]
            if U[1] in REG: return [base + 8 + REG[U[1]]]
            if U[1] in SFR and op in ('ANL', 'ORL', 'XRL'): return [base + 5, SFR[U[1]]]
        if op == 'CLR' and U == ['A']: return [0xE4]
        if op == 'CLR' and U == ['C']: return [0xC3]
        if op == 'SETB' and U == ['C']: return [0xD3]
        if op == 'RLC': return [0x33]
        if op == 'RRC': return [0x13]
        if op == 'RET': return [0x22]
        if op == 'PUSH': return [0xC0, SFR[U[0]]]
        if op == 'POP': return [0xD0, SFR[U[0]]]
        if op == 'LJMP': v = addr(a[0]); return [0x02, v >> 8, v & 0xFF]
        if op == 'LCALL': v = addr(a[0]); return [0x12, v >> 8, v & 0xFF]
        if op in ('SJMP', 'JC', 'JNC', 'JZ', 'JNZ'):
            o = {'SJMP': 0x80, 'JC': 0x40, 'JNC': 0x50, 'JZ': 0x60, 'JNZ': 0x70}[op]
            return [o, rel(a[0], 2)]
        if op == 'CJNE':
            if U[0] == 'A': return [0xB4, num(a[1]), rel(a[2], 3)]
            if U[0] in REG: return [0xB8 + REG[U[0]], num(a[1]), rel(a[2], 3)]
        if op == 'DJNZ' and U[0] in SFR: return [0xD5, SFR[U[0]], rel(a[1], 3)]
        raise ValueError('unsupported: ' + ins)

    labels = {}
    pc = org
    for kind, v in lines:
        if kind == 'label':
            labels[v] = pc
        else:
            pc += len(enc(v, pc, None))
    out = bytearray(); pc = org; listing = []
    for kind, v in lines:
        if kind == 'label':
            listing.append('%04X        %s:' % (pc, v)); continue
        b = enc(v, pc, labels)
        listing.append('%04X  %-12s  %s' % (pc, ' '.join('%02X' % x for x in b), v))
        out += bytes(b); pc += len(b)
    return bytes(out), labels, listing
