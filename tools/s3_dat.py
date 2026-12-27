#!/usr/bin/env python3
"""Settlers III .dat (RGB565 *.f8007e01f.dat) archive decoder + minimal PNG writer."""
import os
import struct
import zlib

# S3 .dat header (0x54 bytes):
#   0x34: landscape (0x1904)
#   0x38: palette   (0x2412)
#   0x3c: gui       (0x11306)
#   0x40: gfx/body  (0x106)
#   0x44: torso     (0x3112)
#   0x48: shadow    (0x5982)
#   0x4c: anim/port (0x21702)
#   0x50: meta      (0x2607)


def rgb565_to_rgb888(v):
    r = (v >> 11) & 31
    g = (v >> 5) & 63
    b = v & 31
    return (r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)


def rgb888_to_rgb565(r, g, b):
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def rgb888_to_rgb555(r, g, b):
    return ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)


def rgb888_to_argb4444(r, g, b, a=255):
    return ((a >> 4) << 12) | ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)


def write_png(path, w, h, rgba_bytes):
    """Write an RGBA8 PNG using only Python stdlib zlib."""
    def chunk(ctype, payload):
        c = ctype + payload
        return struct.pack(">I", len(payload)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)

    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)  # filter type 0
        raw.extend(rgba_bytes[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class S3Frame:
    __slots__ = ("w", "h", "ox", "oy", "kind", "pixels")
    # kind: 'body' (list of w*h (r,g,b) or None),
    #       'torso' (list of w*h (r,g,b,lum) or None),
    #       'shadow' (bytearray w*h of 0/1)
    def __init__(self, w, h, ox, oy, kind, pixels):
        self.w = w
        self.h = h
        self.ox = ox
        self.oy = oy
        self.kind = kind
        self.pixels = pixels


class S3Dat:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        magic = struct.unpack_from("<I", self.data, 0)[0]
        if magic != 0x41304:
            raise ValueError(f"Not an S3 .dat file: {path} (magic=0x{magic:x})")
        offs = struct.unpack_from("<8I", self.data, 0x34)
        self.sec_offs = {
            "landscape": offs[0],
            "palette": offs[1],
            "gui": offs[2],
            "body": offs[3],
            "torso": offs[4],
            "shadow": offs[5],
            "anim": offs[6],
            "meta": offs[7],
        }
        self.sections = {}
        for name in ("gui", "body", "torso", "shadow", "anim"):
            self.sections[name] = self._parse_table(self.sec_offs[name])

    def _parse_table(self, off):
        if off == 0 or off + 8 > len(self.data):
            return []
        tag, tblsz, cnt = struct.unpack_from("<IHH", self.data, off)
        if cnt == 0 or off + 8 + cnt * 4 > len(self.data):
            return []
        return list(struct.unpack_from(f"<{cnt}I", self.data, off + 8))

    def num_sequences(self, kind="body"):
        return len(self.sections[kind])

    def sequence_frame_count(self, kind, seq_idx):
        tbl = self.sections[kind]
        if seq_idx < 0 or seq_idx >= len(tbl):
            return 0
        off = tbl[seq_idx]
        if off == 0 or off + 8 > len(self.data):
            return 0
        stag, u1, u2, fcnt = struct.unpack_from("<IHBB", self.data, off)
        return fcnt

    def _decode_rle_color(self, off, w, h, kind):
        # Returns list of w*h: None for transparent, or uint16 RGB565
        d = self.data
        n = len(d)
        px = [None] * (w * h)
        y = 0
        x = 0
        pos = off
        while y < h and pos + 2 <= n:
            cnt = d[pos]
            b1 = d[pos + 1]
            pos += 2
            eol = (b1 & 0x80) != 0
            skip = b1 & 0x7f
            x += skip
            if cnt > 0:
                if pos + cnt * 2 > n:
                    break
                row_base = y * w
                for i in range(cnt):
                    v = d[pos] | (d[pos + 1] << 8)
                    pos += 2
                    if 0 <= x < w:
                        px[row_base + x] = v
                    x += 1
            if eol:
                y += 1
                x = 0
        return px

    def _decode_rle_shadow(self, off, w, h):
        d = self.data
        n = len(d)
        px = bytearray(w * h)
        y = 0
        x = 0
        pos = off
        while y < h and pos + 2 <= n:
            cnt = d[pos]
            b1 = d[pos + 1]
            pos += 2
            eol = (b1 & 0x80) != 0
            skip = b1 & 0x7f
            x += skip
            if cnt > 0:
                row_base = y * w
                for i in range(cnt):
                    if 0 <= x < w:
                        px[row_base + x] = 1
                    x += 1
            if eol:
                y += 1
                x = 0
        return px

    def _decode_rle_torso(self, off, w, h):
        # Returns list of w*h: None for transparent, or 0..255 grayscale luminance
        d = self.data
        n = len(d)
        px = [None] * (w * h)
        y = 0
        x = 0
        pos = off
        while y < h and pos + 2 <= n:
            cnt = d[pos]
            b1 = d[pos + 1]
            pos += 2
            eol = (b1 & 0x80) != 0
            skip = b1 & 0x7f
            x += skip
            if cnt > 0:
                if pos + cnt > n:
                    break
                row_base = y * w
                for i in range(cnt):
                    v = d[pos]
                    pos += 1
                    if 0 <= x < w:
                        px[row_base + x] = v
                    x += 1
            if eol:
                y += 1
                x = 0
        return px

    def decode_frame(self, kind, seq_idx, frame_idx=0):
        tbl = self.sections[kind]
        if seq_idx < 0 or seq_idx >= len(tbl):
            return None
        off = tbl[seq_idx]
        if off == 0 or off + 8 > len(self.data):
            return None
        if kind == "gui":
            w, h, ox, oy, flg = struct.unpack_from("<HHhhH", self.data, off)
            if w == 0 or h == 0 or w > 2048 or h > 2048:
                return None
            px = self._decode_rle_color(off + 10, w, h, "gui")
            return S3Frame(w, h, ox, oy, "gui", px)
        stag, u1, u2, fcnt = struct.unpack_from("<IHBB", self.data, off)
        if frame_idx < 0 or frame_idx >= fcnt:
            return None
        f_rel = struct.unpack_from("<I", self.data, off + 8 + frame_idx * 4)[0]
        f_off = off + f_rel
        if f_off + 14 > len(self.data):
            return None
        hdr_extra, zero, w, h, ox, oy = struct.unpack_from("<HHHHhh", self.data, f_off)
        if w == 0 or h == 0 or w > 2048 or h > 2048:
            return None
        if kind == "shadow":
            px = self._decode_rle_shadow(f_off + 14, w, h)
        elif kind == "torso":
            px = self._decode_rle_torso(f_off + 14, w, h)
        else:
            # 16-bit RGB565 body RLE is 2-byte aligned after the 13-byte header!
            rle_off = (f_off + 14) & ~1
            px = self._decode_rle_color(rle_off, w, h, kind)
        return S3Frame(w, h, ox, oy, kind, px)


def composite_s3_rgba(body_f, torso_f=None, shadow_f=None, player_rgb=(220, 40, 40)):
    """Composite S3 body + optional torso + optional shadow into a tight RGBA image (w, h, ox, oy, rgba)."""
    frames = [f for f in (shadow_f, body_f, torso_f) if f is not None]
    if not frames:
        return 1, 1, 0, 0, bytearray(4)
    min_x = min(f.ox for f in frames)
    min_y = min(f.oy for f in frames)
    max_x = max(f.ox + f.w for f in frames)
    max_y = max(f.oy + f.h for f in frames)
    w = max_x - min_x
    h = max_y - min_y
    rgba = bytearray(w * h * 4)

    if shadow_f is not None:
        dx = shadow_f.ox - min_x
        dy = shadow_f.oy - min_y
        for y in range(shadow_f.h):
            srow = y * shadow_f.w
            drow = (dy + y) * w + dx
            for x in range(shadow_f.w):
                if shadow_f.pixels[srow + x]:
                    di = (drow + x) * 4
                    rgba[di] = 0
                    rgba[di + 1] = 0
                    rgba[di + 2] = 0
                    rgba[di + 3] = 110

    if body_f is not None:
        dx = body_f.ox - min_x
        dy = body_f.oy - min_y
        for y in range(body_f.h):
            srow = y * body_f.w
            drow = (dy + y) * w + dx
            for x in range(body_f.w):
                v = body_f.pixels[srow + x]
                if v is not None:
                    r, g, b = rgb565_to_rgb888(v)
                    di = (drow + x) * 4
                    rgba[di] = r
                    rgba[di + 1] = g
                    rgba[di + 2] = b
                    rgba[di + 3] = 255

    if torso_f is not None:
        pr, pg, pb = player_rgb
        dx = torso_f.ox - min_x
        dy = torso_f.oy - min_y
        for y in range(torso_f.h):
            srow = y * torso_f.w
            drow = (dy + y) * w + dx
            for x in range(torso_f.w):
                v = torso_f.pixels[srow + x]
                if v is not None:
                    # S3 torso pixel is 1-byte brightness (0..63 or 0..255; scale cleanly)
                    lum = min(255, v * 4)
                    tr = min(255, (pr * lum) // 200)
                    tg = min(255, (pg * lum) // 200)
                    tb = min(255, (pb * lum) // 200)
                    di = (drow + x) * 4
                    rgba[di] = tr
                    rgba[di + 1] = tg
                    rgba[di + 2] = tb
                    rgba[di + 3] = 255

    return w, h, min_x, min_y, rgba


if __name__ == "__main__":
    import sys
    BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    S3_DATA = os.environ.get("S3_DATA", os.path.join(os.path.dirname(BASE), "ReSettlered3", "game_data"))
    S3_GFX = os.path.join(S3_DATA, "GFX")
    OUT = os.environ.get("S3_WORK", os.path.join(BASE, "build", "s3_sheets"))
    os.makedirs(OUT, exist_ok=True)

    # 1. Print full inventory of S3 archives for Egyptians (20-25), Asians (30-36), Amazons (40-48)
    for num in ["20", "21", "22", "23", "24", "30", "31", "32", "33", "34", "36", "40", "41", "43", "44", "46", "48"]:
        p = f"{S3_GFX}/Siedler3_{num}.f8007e01f.dat"
        if not os.path.exists(p):
            continue
        dat = S3Dat(p)
        print(f"S3_{num}: body={dat.num_sequences('body')} torso={dat.num_sequences('torso')} shadow={dat.num_sequences('shadow')} gui={dat.num_sequences('gui')} anim={dat.num_sequences('anim')}")

    # 2. Render contact sheets for Buildings (23, 33, 43) and Settlers (20, 30, 40) and Vehicles/Soldiers (22, 32, 36, 46, 48) and GUI (24, 34, 44)!
    def make_sheet(dat, kind, out_png, cell_w, cell_h, cols, max_items=None, with_torso=False, with_shadow=False):
        n = dat.num_sequences(kind)
        if max_items:
            n = min(n, max_items)
        rows = (n + cols - 1) // cols
        sw, sh = cols * cell_w, rows * cell_h
        buf = bytearray(sw * sh * 4)
        # Fill dark slate checkerboard
        for y in range(sh):
            for x in range(sw):
                i = (y * sw + x) * 4
                c = 44 if ((x // cell_w) + (y // cell_h)) % 2 == 0 else 56
                buf[i] = c; buf[i + 1] = c + 4; buf[i + 2] = c + 8; buf[i + 3] = 255

        for idx in range(n):
            f = dat.decode_frame(kind, idx, 0)
            if f is None:
                continue
            tf = dat.decode_frame("torso", idx, 0) if with_torso and idx < dat.num_sequences("torso") else None
            sf = dat.decode_frame("shadow", idx, 0) if with_shadow and idx < dat.num_sequences("shadow") else None
            w, h, ox, oy, rgba = composite_s3_rgba(f, tf, sf, (220, 50, 50))
            cx = (idx % cols) * cell_w
            cy = (idx // cols) * cell_h
            # Scale down if larger than cell, otherwise center
            scale = min(1.0, (cell_w - 6) / max(1, w), (cell_h - 6) / max(1, h))
            dw = max(1, int(w * scale))
            dh = max(1, int(h * scale))
            px0 = cx + (cell_w - dw) // 2
            py0 = cy + (cell_h - dh) // 2
            for dy in range(dh):
                sy = min(h - 1, int(dy / scale))
                for dx in range(dw):
                    sx = min(w - 1, int(dx / scale))
                    si = (sy * w + sx) * 4
                    a = rgba[si + 3]
                    if a == 0:
                        continue
                    di = ((py0 + dy) * sw + (px0 + dx)) * 4
                    if a == 255:
                        buf[di:di + 3] = rgba[si:si + 3]
                    else:
                        inv = 255 - a
                        buf[di] = (rgba[si] * a + buf[di] * inv) >> 8
                        buf[di + 1] = (rgba[si + 1] * a + buf[di + 1] * inv) >> 8
                        buf[di + 2] = (rgba[si + 2] * a + buf[di + 2] * inv) >> 8
        write_png(out_png, sw, sh, buf)
        print(f"Wrote {out_png} ({n} items, {sw}x{sh})")

    for num, name in [("23", "egypt_bldgs"), ("33", "asian_bldgs"), ("43", "amazon_bldgs")]:
        make_sheet(S3Dat(f"{S3_GFX}/Siedler3_{num}.f8007e01f.dat"), "body", f"{OUT}/{name}.png", 120, 120, 8, with_shadow=True)

    for num, name in [("20", "egypt_settlers"), ("30", "asian_settlers"), ("40", "amazon_settlers")]:
        make_sheet(S3Dat(f"{S3_GFX}/Siedler3_{num}.f8007e01f.dat"), "body", f"{OUT}/{name}.png", 48, 56, 12, with_torso=True, with_shadow=True)

    for num, name in [("22", "egypt_22"), ("32", "asian_32"), ("46", "amazon_46"), ("48", "amazon_48")]:
        make_sheet(S3Dat(f"{S3_GFX}/Siedler3_{num}.f8007e01f.dat"), "body", f"{OUT}/{name}.png", 96, 96, 8, with_torso=True, with_shadow=True)

    for num, name in [("24", "egypt_gui"), ("34", "asian_gui"), ("44", "amazon_gui")]:
        make_sheet(S3Dat(f"{S3_GFX}/Siedler3_{num}.f8007e01f.dat"), "gui", f"{OUT}/{name}.png", 44, 44, 16, max_items=160)
