#!/usr/bin/env python3
"""Reader & unpacker for The Settlers IV .lib archives (game.lib, gfx.lib)."""

import os
import struct
import sys
from pathlib import Path

INIT_BUCKETS = [
    (2, 0), (3, 4), (3, 12), (4, 20),
    (4, 36), (4, 52), (4, 68), (4, 84),
    (4, 100), (4, 116), (4, 132), (4, 148),
    (4, 164), (5, 180), (5, 212), (5, 244),
]

INIT_SYMS = (
    list(range(256, 272))
    + [0, 32, 48, 255]
    + [i for i in range(1, 255) if i not in (32, 48)]
    + [272, 273]
)

LEN_TABLE = [
    (1, 8), (2, 10), (3, 14), (4, 22),
    (5, 38), (6, 70), (7, 134), (8, 262),
]

DIST_TABLE = [
    (0, 0), (0, 1), (1, 2), (2, 4),
    (3, 8), (4, 16), (5, 32), (6, 64),
]


def decompress_s4(src: bytes, expected_size: int) -> bytes:
    """Decompress an S4 adaptive-Huffman + LZ77 stream (S4_Main f_005a0ce0)."""
    win = bytearray(0x10000)
    wpos = 0
    out = bytearray()

    syms = list(INIT_SYMS)
    buckets = list(INIT_BUCKETS)
    freq = [0] * 274

    pos = 0
    src_len = len(src)
    bitbuf = 0
    nbits = 0

    def read_bits(n: int) -> int:
        nonlocal pos, bitbuf, nbits
        while nbits < n:
            if pos >= src_len:
                raise EOFError("Truncated S4 compressed stream")
            bitbuf |= src[pos] << (24 - nbits)
            pos += 1
            nbits += 8
        val = (bitbuf >> (32 - n)) & ((1 << n) - 1)
        bitbuf = (bitbuf << n) & 0xFFFFFFFF
        nbits -= n
        return val

    def read_bit_or_eof() -> int:
        nonlocal pos, bitbuf, nbits
        if nbits < 1:
            if pos >= src_len:
                nbits = 0
                return 1
            bitbuf |= src[pos] << (24 - nbits)
            pos += 1
            nbits += 8
        val = (bitbuf >> 31) & 1
        bitbuf = (bitbuf << 1) & 0xFFFFFFFF
        nbits -= 1
        return val

    while True:
        b_idx = read_bits(4)
        ebits, base = buckets[b_idx]
        if ebits == 0:
            sym = syms[base]
        else:
            idx = base + read_bits(ebits)
            if idx >= 274:
                raise ValueError(f"Invalid symbol index {idx}")
            sym = syms[idx]

        freq[sym] += 1

        if sym < 256:
            out.append(sym)
            win[wpos & 0xFFFF] = sym
            wpos += 1
        elif sym == 272:
            order = sorted(range(274), key=lambda s: (-freq[s], -s))
            syms = order
            for s in range(274):
                freq[s] >>= 1
            cur_bits = 0
            cur_base = 0
            for i in range(16):
                zeros = 0
                while read_bit_or_eof() == 0:
                    zeros += 1
                cur_bits += zeros
                buckets[i] = (cur_bits, cur_base)
                cur_base += 1 << cur_bits
        elif sym == 273:
            break
        else:
            if sym < 264:
                mlen = (sym - 256) + 4
            else:
                lbits, lbase = LEN_TABLE[sym - 264]
                mlen = lbase + read_bits(lbits) + 4

            di = read_bits(3)
            dbits, dbase = DIST_TABLE[di]
            tot_dbits = dbits + 9
            if tot_dbits > 8:
                hi = read_bits(8)
                lo = read_bits(tot_dbits - 8)
                dval = (hi << (tot_dbits - 8)) | lo
            else:
                dval = read_bits(tot_dbits)
            dist = (dbase << 9) + dval

            # Copy mlen bytes from sliding window starting at (wpos - dist)
            start = (wpos - dist) & 0xFFFF
            for k in range(mlen):
                if k < dist:
                    byte = win[(start + k) & 0xFFFF]
                else:
                    byte = out[-dist]
                out.append(byte)
                win[(wpos + k) & 0xFFFF] = byte
            wpos += mlen

    if len(out) != expected_size:
        raise ValueError(f"Decompressed size mismatch: got {len(out)}, expected {expected_size}")
    return bytes(out)


class S4LibArchive:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        dir_off = struct.unpack_from("<I", self.data, len(self.data) - 4)[0]
        size, ver, fdir_sz, fdir_cnt, fname_sz, fname_cnt = struct.unpack_from("<6I", self.data, dir_off)
        if ver != 0x1000:
            raise ValueError(f"Unsupported .lib version 0x{ver:x} in {path}")
        pos = dir_off + 24
        self.folders = [x.decode("latin1") for x in self.data[pos:pos + fdir_sz].split(b"\x00")[:fdir_cnt]]
        pos += fdir_sz
        self.names = [x.decode("latin1") for x in self.data[pos:pos + fname_sz].split(b"\x00")[:fname_cnt]]
        pos += fname_sz
        self.entries = []
        self.by_path = {}
        for i in range(fname_cnt):
            off, stored, orig, fld, unk, flags, crc = struct.unpack_from("<IIIHHII", self.data, pos + i * 24)
            folder = self.folders[fld]
            name = self.names[i]
            rel = f"{folder}/{name}".replace("\\", "/")
            ent = {
                "folder": folder,
                "name": name,
                "rel": rel,
                "offset": off,
                "stored": stored,
                "orig": orig,
                "flags": flags,
                "crc": crc,
            }
            self.entries.append(ent)
            self.by_path[rel.lower()] = ent

    def read_entry(self, ent: dict) -> bytes:
        raw = self.data[ent["offset"]:ent["offset"] + ent["stored"]]
        if ent["flags"] & 1:
            return decompress_s4(raw, ent["orig"])
        return raw

    def read(self, rel_path: str) -> bytes:
        key = rel_path.replace("\\", "/").lower()
        return self.read_entry(self.by_path[key])

    def extract_all(self, out_dir: str | Path) -> int:
        out_dir = Path(out_dir)
        for ent in self.entries:
            dst = out_dir / ent["rel"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(self.read_entry(ent))
        return len(self.entries)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: s4_lib.py <archive.lib> <out_dir>")
        sys.exit(1)
    arc = S4LibArchive(sys.argv[1])
    n = arc.extract_all(sys.argv[2])
    print(f"Extracted {n} files from {sys.argv[1]} -> {sys.argv[2]}")
