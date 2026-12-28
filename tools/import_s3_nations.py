#!/usr/bin/env python3
"""
Master S3 -> S4 Nations Asset & Config Compiler.
Generates the entire `s3_mod/` overlay directory (leaving `orig/` 100% untouched):
  - Buildings:  Gfx/15.* (Egyptians), Gfx/16.* (Asians), Gfx/17.* (Amazons)
  - Settlers:   Gfx/25.* (Egyptians), Gfx/26.* (Asians), Gfx/27.* (Amazons)
  - Vehicles:   Gfx/33.* (Egyptians), Gfx/38.* (Asians), Gfx/35.* (Amazons)
  - Lobby GFX:  Gfx/0.*  (appends 334=Egypt, 335=Asian, 336=Amazon, 337=S3 Roman 30x24 helmets)
  - HUD GFX:    Gfx/hud_egyptian.*, Gfx/hud_asian.*, Gfx/hud_amazon.*
  - Music:      Snd/s3_{egypt,asian,amazon}_01..03.mp3
  - Config/XML: GameData/{buildingInfo,SettlerValues,jobInfo,VehicleInfo}.xml,
                Config/{Magic,SoundTracks}.cfg, Script/Internal/StartResources.txt,
                Txt/s4_texts.dat0
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S3_DATA = os.environ.get("S3_DATA", os.path.join(os.path.dirname(BASE), "ReSettlered3", "game_data"))
S3_GFX = os.path.join(S3_DATA, "GFX")
S3_MUS = os.path.join(S3_DATA, "MUSIC")
S4_ORIG = f"{BASE}/orig"
S4_UNP = os.environ.get("S4_UNPACKED", f"{BASE}/build/s4_unpacked")
SCRATCH = os.environ.get("S3_WORK", f"{BASE}/build/s3_work")
MOD = os.environ.get("S3_MOD", f"{BASE}/s3_mod")
RAW_SPEC = f"{MOD}/raw_specialists"
ENC = f"{BASE}/build/s4_gfx_enc" + (".exe" if os.name == "nt" else "")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import s3_dat
import s4_lib


def ensure_s4_unpacked():
    """Auto-unpack orig/game.lib and orig/gfx.lib into S4_UNP, and build s4_gfx_enc if missing."""
    os.makedirs(SCRATCH, exist_ok=True)
    enc_src = f"{BASE}/tools/s4_gfx_enc.c"
    if not os.path.exists(ENC) or os.path.getmtime(enc_src) > os.path.getmtime(ENC):
        os.makedirs(os.path.dirname(ENC), exist_ok=True)
        cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if not cc:
            raise RuntimeError(f"C compiler not found to build {ENC} from {enc_src}")
        print(f"Building {ENC} with {cc} ...")
        subprocess.run([cc, "-O2", "-o", ENC, enc_src, "-lm"], check=True)
    need_game = not os.path.exists(f"{S4_UNP}/GameData/buildingInfo.xml")
    need_gfx = not os.path.exists(f"{S4_UNP}/Gfx/0.gil")
    if need_game:
        print(f"Unpacking {S4_ORIG}/game.lib -> {S4_UNP} ...")
        s4_lib.S4LibArchive(f"{S4_ORIG}/game.lib").extract_all(S4_UNP)
    if need_gfx:
        print(f"Unpacking {S4_ORIG}/gfx.lib -> {S4_UNP} ...")
        s4_lib.S4LibArchive(f"{S4_ORIG}/gfx.lib").extract_all(S4_UNP)


def extract_s4_jobparts():
    """Extract the 367 S4 jobpart enum names directly from orig/Exe/S4_Main.exe."""
    exe = open(f"{S4_ORIG}/Exe/S4_Main.exe", "rb").read()
    pe = struct.unpack_from("<I", exe, 0x3c)[0]
    nsect = struct.unpack_from("<H", exe, pe + 6)[0]
    opt = struct.unpack_from("<H", exe, pe + 20)[0]
    img_base = struct.unpack_from("<I", exe, pe + 24 + 28)[0]
    sects = []
    for i in range(nsect):
        o = pe + 24 + opt + i * 40
        vsz, rva, rsz, raw = struct.unpack_from("<IIII", exe, o + 8)
        sects.append((img_base + rva, vsz, raw, rsz))

    def raw_to_va(r):
        for sva, vsz, raw, rsz in sects:
            if raw <= r < raw + rsz:
                return sva + (r - raw)
        raise ValueError(f"Unmapped raw offset 0x{r:x}")

    def va_to_raw(va):
        for sva, vsz, raw, rsz in sects:
            if sva <= va < sva + max(vsz, rsz):
                return raw + (va - sva)
        raise ValueError(f"Unmapped VA 0x{va:x}")

    va = raw_to_va(exe.index(b"C_WALK_AGAVE\x00"))
    p = exe.index(struct.pack("<I", va)) - 20
    jnames = {}
    for i in range(367):
        eid, nva = struct.unpack_from("<II", exe, p + i * 8)
        nr = va_to_raw(nva)
        jnames[eid] = exe[nr:exe.index(b"\x00", nr)].decode("latin1")
    return jnames


def r32_table(path):
    b = open(path, "rb").read()
    return struct.unpack_from(f"<{(len(b) - 20) // 4}I", b, 20)


def s4_gfx_path(name):
    p = f"{S4_ORIG}/Gfx/{name}"
    return p if os.path.exists(p) else f"{S4_UNP}/Gfx/{name}"


def s4_idx_prefix(slot):
    return s4_gfx_path(f"{slot}.jil")[:-4]


# ---------------- 1. Building Mappings (S4 Building ID 0..82 -> S3_x3 seq) ----------------
# Verified visually against egypt_bldgs.png, asian_bldgs.png, amazon_bldgs.png!
EGYPT_BLDG_MAP = {
    1: 0,   # WOODCUTTERHUT
    2: 1,   # FORESTERHUT
    3: 7,   # SAWMILL
    4: 3,   # STONECUTTERHUT
    5: 24,  # WATERWORKHUT
    6: 20,  # FISHERHUT
    7: -2,  # HUNTERHUT (custom S3-palette Egyptian hunting lodge from seq 0)
    8: 26,  # SLAUGHTERHOUSE
    9: 21,  # MILL
    10: 23, # BAKERY
    11: 19, # GRAINFARM
    12: 25, # ANIMALRANCH
    13: 35, # DONKEYRANCH
    14: -3, # STONEMINE (custom S3-palette Egyptian stone mine from seq 4)
    15: 5,  # IRONMINE
    16: 6,  # GOLDMINE
    17: 4,  # COALMINE
    18: -4, # SULFURMINE (custom S3-palette Egyptian sulfur mine from seq 6)
    19: 8,  # SMELTGOLD
    20: 9,  # SMELTIRON
    21: 10, # TOOLSMITH
    22: 11, # WEAPONSMITH
    23: 34, # VEHICLEHALL
    24: 33, # BARRACKS
    25: 4,  # CHARCOALMAKER
    26: 33, # TRAININGCENTER
    27: 30, # HEALERHUT
    28: -5, # AMMOMAKERHUT (custom S3-palette Egyptian ammo works from seq 34)
    29: 34, # GUNPOWDERMAKERHUT
    30: 1,  # LANDSCAPEMAKERHUT
    31: 46, # SHIPYARD
    32: 45, # PORT
    33: 28, # MARKETPLACE
    34: 12, # STORAGEAREA
    35: 27, # VINYARD -> Egyptian Brewery!
    36: 19, # AGAVEFARMERHUT
    37: 27, # TEQUILAMAKERHUT
    38: 19, # BEEKEEPERHUT
    39: 27, # MEADMAKERHUT
    40: 16, # RESIDENCESMALL (Pyramid!)
    41: 17, # RESIDENCEMEDIUM
    42: 18, # RESIDENCEBIG
    43: 29, # SMALLTEMPLE
    44: 31, # BIGTEMPLE
    45: 2,  # LOOKOUTTOWER
    46: 14, # GUARDTOWERSMALL (1-tier Egyptian tower with f2 frontwall)
    47: 13, # GUARDTOWERBIG   (2-tier Egyptian tower with f2 frontwall)
    48: 15, # CASTLE
    51: 15, # FORTRESS
    52: 45, 53: 45, 54: 45, 55: 45, 56: 45, 57: 45, # PORTA..F
    58: 46, 59: 46, 60: 46, 61: 46, 62: 46, 63: 46, # SHIPYARDA..F
    64: 32, 65: 32, 66: 32, 67: 32, 68: 32, 69: 32, # EYECATCHERS (Sphinx!)
    70: 32, 71: 32, 72: 32, 73: 32, 74: 32, 75: 32,
    76: 46, 77: 46, 78: 45, 79: 45, # SHIPYARDG/H, PORTG/H
    80: 31, 81: 27, 82: 19,
}

ASIAN_BLDG_MAP = {
    1: 0,   # WOODCUTTERHUT
    2: 2,   # FORESTERHUT
    3: 36,  # SAWMILL
    4: 3,   # STONECUTTERHUT
    5: 26,  # WATERWORKHUT
    6: 25,  # FISHERHUT
    7: 29,  # HUNTERHUT (green-tiled Asian woodland lodge)
    8: 28,  # SLAUGHTERHOUSE
    9: 20,  # MILL
    10: 24, # BAKERY
    11: 18, # GRAINFARM
    12: 27, # ANIMALRANCH
    13: 35, # DONKEYRANCH
    14: -3, # STONEMINE (custom S3-palette Asian stone mine from seq 4)
    15: 5,  # IRONMINE
    16: 23, # GOLDMINE
    17: 4,  # COALMINE
    18: -4, # SULFURMINE (custom S3-palette Asian sulfur mine from seq 23)
    19: 6,  # SMELTGOLD
    20: 7,  # SMELTIRON
    21: 8,  # TOOLSMITH
    22: 9,  # WEAPONSMITH
    23: 37, # VEHICLEHALL
    24: 34, # BARRACKS
    25: 29, # CHARCOALMAKER
    26: 34, # TRAININGCENTER
    27: 30, # HEALERHUT
    28: -5, # AMMOMAKERHUT (custom S3-palette Asian arrow factory from seq 37)
    29: 29, # GUNPOWDERMAKERHUT
    30: 2,  # LANDSCAPEMAKERHUT
    31: 48, # SHIPYARD
    32: 47, # PORT
    33: 31, # MARKETPLACE
    34: 10, # STORAGEAREA
    35: 22, # VINYARD
    36: 19, # AGAVEFARMERHUT
    37: 22, # TEQUILAMAKERHUT
    38: 19, # BEEKEEPERHUT
    39: 22, # MEADMAKERHUT
    40: 14, # RESIDENCESMALL
    41: 15, # RESIDENCEMEDIUM
    42: 16, # RESIDENCEBIG
    43: 32, # SMALLTEMPLE (Pagoda!)
    44: 33, # BIGTEMPLE (Golden Dragon Pagoda!)
    45: 1,  # LOOKOUTTOWER
    46: 11, # GUARDTOWERSMALL
    47: 12, # GUARDTOWERBIG
    48: 13, # CASTLE
    51: 13, # FORTRESS
    52: 47, 53: 47, 54: 47, 55: 47, 56: 47, 57: 47,
    58: 48, 59: 48, 60: 48, 61: 48, 62: 48, 63: 48,
    64: 33, 65: 32, 66: 33, 67: 32, 68: 33, 69: 32,
    70: 33, 71: 32, 72: 33, 73: 32, 74: 33, 75: 32,
    76: 48, 77: 48, 78: 47, 79: 47,
    80: 33,
    81: 22, # SUNFLOWEROILMAKERHUT -> Asian Rice Distillery!
    82: 19, # SUNFLOWERFARMERHUT   -> Asian Rice Farm!
}

AMAZON_BLDG_MAP = {
    1: 1,   # WOODCUTTERHUT
    2: 5,   # FORESTERHUT
    3: 2,   # SAWMILL
    4: 6,   # STONECUTTERHUT
    5: 18,  # WATERWORKHUT
    6: 27,  # FISHERHUT
    7: 24,  # HUNTERHUT (pointed-roof Amazon woodland lodge)
    8: 26,  # SLAUGHTERHOUSE
    9: 19,  # MILL
    10: 12, # BAKERY
    11: 11, # GRAINFARM
    12: 25, # ANIMALRANCH
    13: 37, # DONKEYRANCH
    14: -3, # STONEMINE (custom S3-palette Amazon stone mine from seq 28)
    15: 29, # IRONMINE
    16: 30, # GOLDMINE
    17: 28, # COALMINE
    18: 31, # SULFURMINE
    19: 13, # SMELTGOLD
    20: 14, # SMELTIRON
    21: 15, # TOOLSMITH
    22: 16, # WEAPONSMITH
    23: 36, # VEHICLEHALL (Amazon Observatory/Workshop!)
    24: 32, # BARRACKS
    25: 28, # CHARCOALMAKER
    26: 32, # TRAININGCENTER
    27: 38, # HEALERHUT
    28: 4,  # AMMOMAKERHUT
    29: 0,  # GUNPOWDERMAKERHUT (Amazon Alchemist Tower!)
    30: 5,  # LANDSCAPEMAKERHUT
    31: 47, # SHIPYARD
    32: 48, # PORT
    33: 33, # MARKETPLACE
    34: 17, # STORAGEAREA
    35: 4,  # VINYARD
    36: 3,  # AGAVEFARMERHUT  -> Amazon Apiary (Beekeeper)!
    37: 4,  # TEQUILAMAKERHUT -> Amazon Meadery / Alchemist!
    38: 3,  # BEEKEEPERHUT
    39: 4,  # MEADMAKERHUT
    40: 8,  # RESIDENCESMALL
    41: 9,  # RESIDENCEMEDIUM
    42: 10, # RESIDENCEBIG
    43: 34, # SMALLTEMPLE
    44: 35, # BIGTEMPLE
    45: 7,  # LOOKOUTTOWER    (green-domed Amazon watchtower)
    46: 22, # GUARDTOWERSMALL (1-tier round Amazon tower with f2 frontwall)
    47: 23, # GUARDTOWERBIG   (2-tier round Amazon tower with f2 frontwall)
    48: 21, # CASTLE          (Amazon circular castle with f2 frontwall)
    51: 21, # FORTRESS
    52: 48, 53: 48, 54: 48, 55: 48, 56: 48, 57: 48,
    58: 47, 59: 47, 60: 47, 61: 47, 62: 47, 63: 47,
    64: 34, 65: 35, 66: 34, 67: 35, 68: 34, 69: 35,
    70: 34, 71: 35, 72: 34, 73: 35, 74: 34, 75: 35,
    76: 47, 77: 47, 78: 48, 79: 48,
    80: 36, 81: 4, 82: 3,
}


ROMAN_BLDG_MAP = {
    1: 0,   # WOODCUTTERHUT
    2: 7,   # FORESTERHUT
    3: 1,   # SAWMILL
    4: 3,   # STONECUTTERHUT
    5: 19,  # WATERWORKHUT
    6: 22,  # FISHERHUT
    7: 33,  # HUNTERHUT (authentic S3 Roman round shingled woodland cabin!)
    8: 13,  # SLAUGHTERHOUSE
    9: 14,  # MILL (Roman Windmill!)
    10: 23, # BAKERY
    11: 20, # GRAINFARM
    12: 21, # ANIMALRANCH
    13: 35, # DONKEYRANCH
    14: -3, # STONEMINE (custom S3-palette Roman stone mine from seq 4)
    15: 5,  # IRONMINE
    16: 6,  # GOLDMINE
    17: 4,  # COALMINE
    18: -4, # SULFURMINE (custom S3-palette Roman sulfur mine from seq 5)
    19: 8,  # SMELTGOLD
    20: 9,  # SMELTIRON
    21: 10, # TOOLSMITH
    22: 11, # WEAPONSMITH
    23: 27, # VEHICLEHALL (Siege Workshop!)
    24: 29, # BARRACKS
    25: 33, # CHARCOALMAKER
    26: 29, # TRAININGCENTER
    27: 44, # HEALERHUT
    28: -5, # AMMOMAKERHUT (custom S3-palette Roman ammo works from seq 27)
    29: 33, # GUNPOWDERMAKERHUT
    30: 7,  # LANDSCAPEMAKERHUT
    31: 34, # SHIPYARD
    32: 45, # PORT (Harbor!)
    33: 28, # MARKETPLACE
    34: 12, # STORAGEAREA
    35: 30, # VINYARD (Roman Winery!)
    36: 20, # AGAVEFARMERHUT
    37: 30, # TEQUILAMAKERHUT
    38: 20, # BEEKEEPERHUT
    39: 30, # MEADMAKERHUT
    40: 24, # RESIDENCESMALL
    41: 25, # RESIDENCEMEDIUM
    42: 26, # RESIDENCEBIG
    43: 31, # SMALLTEMPLE (Golden-Domed Rotunda!)
    44: 32, # BIGTEMPLE (Grand Temple of Jupiter!)
    45: 2,  # LOOKOUTTOWER
    46: 17, # GUARDTOWERSMALL
    47: 18, # GUARDTOWERBIG
    48: 16, # CASTLE
    51: 16, # FORTRESS
    52: 45, 53: 45, 54: 45, 55: 45, 56: 45, 57: 45, # PORTA..F
    58: 34, 59: 34, 60: 34, 61: 34, 62: 34, 63: 34, # SHIPYARDA..F
    64: 32, 65: 31, 66: 32, 67: 31, 68: 32, 69: 31, # EYECATCHERS (Temples!)
    70: 32, 71: 31, 72: 32, 73: 31, 74: 32, 75: 31,
    76: 34, 77: 34, 78: 45, 79: 45, # SHIPYARDG/H, PORTG/H
    80: 32, 81: 30, 82: 20,
}


def generate_egypt_hunter_raws(icon_wh=None):
    """Build S3-palette Egyptian Hunter's Hut (.raw) from Siedler3_23 seq 0:
    removes woodcutter axe/logs, shifts awning to striped crimson-ochre hide,
    and adds an isometric pelt-drying frame + doorway antlers."""
    os.makedirs(RAW_SPEC, exist_ok=True)
    d23 = s3_dat.S3Dat(f"{S3_GFX}/Siedler3_23.f8007e01f.dat")

    def build_frame(fr):
        bf = d23.decode_frame("body", 0, fr)
        sf = d23.decode_frame("shadow", 0, fr)
        frames = [x for x in (sf, bf) if x is not None]
        min_x = min(f.ox for f in frames)
        min_y = min(f.oy for f in frames)
        max_x = max(f.ox + f.w for f in frames)
        max_y = max(f.oy + f.h for f in frames)
        W, H = max_x - min_x, max_y - min_y
        px = bytearray(W * H * 4)
        if sf:
            dx, dy = sf.ox - min_x, sf.oy - min_y
            for y in range(sf.h):
                for x in range(sf.w):
                    if sf.pixels[y * sf.w + x]:
                        px[((dy + y) * W + (dx + x)) * 4] = 1
        dx, dy = bf.ox - min_x, bf.oy - min_y
        for y in range(bf.h):
            for x in range(bf.w):
                v = bf.pixels[y * bf.w + x]
                if v is None:
                    continue
                r, g, b = s3_dat.rgb565_to_rgb888(v)
                if fr == 0:
                    if x < 44 and y > 72:
                        continue  # remove woodcutter's axe & chopping logs
                    if x > 74 and y > 72:
                        continue  # remove protruding log ends
                    if x >= 48 and 25 <= y <= 82 and r > 130 and g > 95 and b < 90:
                        stripe = 18 if ((x + y) // 3) % 2 == 0 else 0
                        r = min(255, int(r * 0.85) + stripe)
                        g = max(0, int(g * 0.42))
                        b = max(0, int(b * 0.35) + 12)
                    else:
                        r = min(255, int(r * 1.04))
                        g = max(0, int(g * 0.90))
                        b = max(0, int(b * 0.82))
                di = ((dy + y) * W + (dx + x)) * 4
                px[di] = 2; px[di + 1] = r; px[di + 2] = g; px[di + 3] = b

        if fr == 0:
            def put(bx, by, col):
                x0, y0 = dx + bx, dy + by
                if 0 <= x0 < W and 0 <= y0 < H:
                    di = (y0 * W + x0) * 4
                    px[di] = 2; px[di + 1] = col[0]; px[di + 2] = col[1]; px[di + 3] = col[2]
            def shd(bx, by):
                x0, y0 = dx + bx, dy + by
                if 0 <= x0 < W and 0 <= y0 < H and px[(y0 * W + x0) * 4] == 0:
                    px[(y0 * W + x0) * 4] = 1
            for sy in range(86, 94):
                for sx in range(8, 28):
                    shd(sx, sy)
            for t in range(18):
                put(8, 72 + t, (110, 68, 32)); put(9, 72 + t, (82, 48, 20))
                put(21, 77 + t, (110, 68, 32)); put(22, 77 + t, (82, 48, 20))
            for k in range(15):
                rx = 8 + k; ry = 72 + (k * 5) // 14
                put(rx, ry, (132, 84, 40)); put(rx, ry + 1, (92, 56, 26))
            for k in range(2, 13):
                rx = 8 + k; top_y = 74 + (k * 5) // 14
                h_len = 11 + (2 if 4 <= k <= 10 else 0)
                for j in range(h_len):
                    if j == 0 or j == h_len - 1 or k in (2, 12):
                        col = (118, 72, 34)
                    elif 5 <= k <= 9 and 2 <= j <= 8:
                        col = (212, 168, 108)
                    else:
                        col = (176, 124, 68)
                    put(rx, top_y + j, col)
            for ax, ay in [(27,49),(26,47),(25,45),(26,44),(28,48),(29,49),(30,50),
                           (31,50),(32,49),(33,48),(34,47),(35,45),(34,44)]:
                put(ax, ay, (225, 210, 175))
                put(ax, ay + 1, (135, 118, 90))
        return W, H, min_x, min_y, px

    def save_raw(path, W, H, ox, oy, px):
        with open(path, "wb") as f:
            f.write(struct.pack("<4sHHhhI", b"S4RW", W, H, ox, oy, 0))
            f.write(px)

    done_p = f"{RAW_SPEC}/egypt_hunter_done.raw"
    bld_p = f"{RAW_SPEC}/egypt_hunter_build.raw"
    W0, H0, ox0, oy0, px0 = build_frame(0)
    save_raw(done_p, W0, H0, ox0, oy0, px0)
    W1, H1, ox1, oy1, px1 = build_frame(1)
    save_raw(bld_p, W1, H1, ox1, oy1, px1)

    if icon_wh is not None:
        iw, ih = icon_wh
        # Crop opaque pixels of done_p and fit neatly into (iw, ih) GUI icon!
        x0, y0, x1, y1 = W0, H0, 0, 0
        for y in range(H0):
            for x in range(W0):
                if px0[(y * W0 + x) * 4] == 2:
                    if x < x0: x0 = x
                    if y < y0: y0 = y
                    if x + 1 > x1: x1 = x + 1
                    if y + 1 > y1: y1 = y + 1
        cw, ch = max(1, x1 - x0), max(1, y1 - y0)
        sc = min((iw - 2) / cw, (ih - 2) / ch)
        dw, dh = max(1, round(cw * sc)), max(1, round(ch * sc))
        ox_i, oy_i = (iw - dw) // 2, (ih - dh) // 2
        ipx = bytearray(iw * ih * 4)
        for dy in range(dh):
            sy = y0 + min(ch - 1, int(dy / sc))
            for dx in range(dw):
                sx = x0 + min(cw - 1, int(dx / sc))
                si = (sy * W0 + sx) * 4
                if px0[si] == 2:
                    di = ((oy_i + dy) * iw + (ox_i + dx)) * 4
                    ipx[di:di + 4] = px0[si:si + 4]
        icon_p = f"{RAW_SPEC}/icon_egypt_hunter_{iw}x{ih}.raw"
        save_raw(icon_p, iw, ih, 0, 0, ipx)
        return icon_p
    return done_p, bld_p


def _crop_raw_icon(raw_w, raw_h, px0, iw, ih, out_path):
    """Crop opaque pixels of an S4RW buffer and center-fit into (iw, ih) GUI icon."""
    x0, y0, x1, y1 = raw_w, raw_h, 0, 0
    for y in range(raw_h):
        for x in range(raw_w):
            if px0[(y * raw_w + x) * 4] == 2:
                if x < x0: x0 = x
                if y < y0: y0 = y
                if x + 1 > x1: x1 = x + 1
                if y + 1 > y1: y1 = y + 1
    cw, ch = max(1, x1 - x0), max(1, y1 - y0)
    sc = min((iw - 2) / cw, (ih - 2) / ch)
    dw, dh = max(1, round(cw * sc)), max(1, round(ch * sc))
    ox_i, oy_i = (iw - dw) // 2, (ih - dh) // 2
    ipx = bytearray(iw * ih * 4)
    for dy in range(dh):
        sy = y0 + min(ch - 1, int(dy / sc))
        for dx in range(dw):
            sx = x0 + min(cw - 1, int(dx / sc))
            si = (sy * raw_w + sx) * 4
            if px0[si] == 2:
                di = ((oy_i + dy) * iw + (ox_i + dx)) * 4
                ipx[di:di + 4] = px0[si:si + 4]
    with open(out_path, "wb") as f:
        f.write(struct.pack("<4sHHhhI", b"S4RW", iw, ih, 0, 0, 0))
        f.write(ipx)
    return out_path


_S4_ONLY_BLDG_BASES = {
    ("roman",  "stonemine"):  ("Siedler3_13.f8007e01f.dat", 4),
    ("egypt",  "stonemine"):  ("Siedler3_23.f8007e01f.dat", 4),
    ("asian",  "stonemine"):  ("Siedler3_33.f8007e01f.dat", 4),
    ("amazon", "stonemine"):  ("Siedler3_43.f8007e01f.dat", 28),
    ("roman",  "sulfurmine"): ("Siedler3_13.f8007e01f.dat", 5),
    ("egypt",  "sulfurmine"): ("Siedler3_23.f8007e01f.dat", 6),
    ("asian",  "sulfurmine"): ("Siedler3_33.f8007e01f.dat", 23),
    ("roman",  "ammomaker"):  ("Siedler3_13.f8007e01f.dat", 27),
    ("egypt",  "ammomaker"):  ("Siedler3_23.f8007e01f.dat", 34),
    ("asian",  "ammomaker"):  ("Siedler3_33.f8007e01f.dat", 37),
}


def generate_s4_only_building_raws(nation, kind, icon_wh=None):
    """Build distinct S3-palette .raw sprites (done, build, optional HUD icon) for the
    3 S4-only buildable structures that lack dedicated S3 models:
      - stonemine  (all 4 nations): cool limestone quarry mine + dressed granite blocks
      - sulfurmine (roman/egypt/asian): brimstone-tinted mine + vivid sulfur crystal piles
      - ammomaker  (roman/egypt/asian): ordnance-trimmed workshop + boulders/bolts/fire-arrows
    """
    os.makedirs(RAW_SPEC, exist_ok=True)
    dat_fn, base_seq = _S4_ONLY_BLDG_BASES[(nation, kind)]
    d = s3_dat.S3Dat(f"{S3_GFX}/{dat_fn}")
    n_shad = d.num_sequences("shadow")
    fcnt = d.sequence_frame_count("body", base_seq)

    def build_frame(fr):
        use_fr = fr if fr < fcnt else 0
        bf = d.decode_frame("body", base_seq, use_fr)
        sf = d.decode_frame("shadow", base_seq, use_fr) if base_seq < n_shad else None
        frames = [x for x in (sf, bf) if x is not None]
        min_x = min(f.ox for f in frames)
        min_y = min(f.oy for f in frames)
        max_x = max(f.ox + f.w for f in frames)
        max_y = max(f.oy + f.h for f in frames)
        W, H = max_x - min_x, max_y - min_y
        px = bytearray(W * H * 4)
        if sf:
            dx, dy = sf.ox - min_x, sf.oy - min_y
            for y in range(sf.h):
                for x in range(sf.w):
                    if sf.pixels[y * sf.w + x]:
                        px[((dy + y) * W + (dx + x)) * 4] = 1
        dx, dy = bf.ox - min_x, bf.oy - min_y
        for y in range(bf.h):
            for x in range(bf.w):
                v = bf.pixels[y * bf.w + x]
                if v is None:
                    continue
                r, g, b = s3_dat.rgb565_to_rgb888(v)
                if fr == 0:
                    if kind == "stonemine":
                        # Cool quarry slate/limestone tint (distinct from warm Coal Mine)
                        lum = (r * 3 + g * 6 + b) // 10
                        if y < int(bf.h * 0.68):
                            r = min(255, int(r * 0.66 + lum * 0.30))
                            g = min(255, int(g * 0.72 + lum * 0.30))
                            b = min(255, int(b * 0.84 + lum * 0.34))
                        else:
                            r = min(255, int(r * 0.88 + 14))
                            g = min(255, int(g * 0.90 + 14))
                            b = min(255, int(b * 0.94 + 16))
                    elif kind == "sulfurmine":
                        # Warm brimstone-dusted eaves & sulfur-flecked lower rock
                        if y < int(bf.h * 0.56) and r > b + 20:
                            r = min(255, int(r * 1.12) + 12)
                            g = min(255, int(g * 1.08) + 10)
                            b = max(0, int(b * 0.58))
                        elif y >= int(bf.h * 0.56) and abs(r - g) < 26 and r > 70:
                            r = min(255, int(r * 1.14) + 16)
                            g = min(255, int(g * 1.06) + 10)
                            b = max(0, int(b * 0.52))
                    elif kind == "ammomaker":
                        # Deep ordnance crimson-iron roof trim (distinct from Vehicle Hall)
                        if y < int(bf.h * 0.60):
                            if nation == "asian" and b > r + 10:
                                # Shift Asian Vehicle Hall's blue roof/door trim -> imperial crimson
                                r, g, b = min(255, b + 52), max(0, int(g * 0.45)), max(0, int(r * 0.42))
                            elif r > 95 and g > 55 and b < 110:
                                r = min(255, int(r * 0.92) + 22)
                                g = max(0, int(g * 0.46))
                                b = max(0, int(b * 0.42))
                di = ((dy + y) * W + (dx + x)) * 4
                px[di] = 2; px[di + 1] = r; px[di + 2] = g; px[di + 3] = b

        if fr == 0:
            def put(bx, by, col):
                x0, y0 = dx + bx, dy + by
                if 0 <= x0 < W and 0 <= y0 < H:
                    di = (y0 * W + x0) * 4
                    px[di] = 2; px[di + 1] = col[0]; px[di + 2] = col[1]; px[di + 3] = col[2]

            def shd(bx, by):
                x0, y0 = dx + bx, dy + by
                if 0 <= x0 < W and 0 <= y0 < H and px[(y0 * W + x0) * 4] == 0:
                    px[(y0 * W + x0) * 4] = 1

            def draw_stone_block(cx, cy, bw=10, bh=7):
                for sy in range(cy + bh - 1, cy + bh + 3):
                    for sx in range(cx - 1, cx + bw + 3):
                        shd(sx, sy)
                for j in range(bh):
                    for i in range(bw):
                        if j < 2:
                            col = (224, 228, 232) if (i + j) % 3 else (204, 210, 218)
                        elif i < bw // 2:
                            col = (176, 182, 190) if j < bh - 1 else (132, 138, 148)
                        else:
                            col = (126, 132, 142) if j < bh - 1 else (92, 98, 108)
                        if i == 0 or i == bw - 1 or j == 0 or j == bh - 1:
                            col = (max(0, col[0] - 28), max(0, col[1] - 28), max(0, col[2] - 24))
                        put(cx + i, cy + j, col)

            def draw_sulfur_pile(cx, cy, rad=9):
                for sy in range(cy + 1, cy + 6):
                    for sx in range(cx - rad, cx + rad + 2):
                        if (sx - cx) * (sx - cx) + (sy - cy - 2) * (sy - cy - 2) * 3 <= rad * rad:
                            shd(sx, sy)
                for dy_p in range(-rad, 4):
                    hw = max(1, rad - abs(dy_p + 1) - (1 if dy_p < -3 else 0))
                    for dx_p in range(-hw, hw + 1):
                        # Faceted crystalline shading (bright top-left, deep ochre bottom-right)
                        h = (dx_p * 5 + dy_p * 7) & 3
                        if dy_p < -rad // 2 or (dx_p < 0 and dy_p < 0):
                            col = (252, 238, 78) if h != 0 else (246, 218, 42)
                        elif dx_p <= 1:
                            col = (224, 192, 26) if h != 0 else (238, 212, 48)
                        else:
                            col = (164, 132, 18) if h != 0 else (188, 154, 24)
                        put(cx + dx_p, cy + dy_p, col)

            def draw_boulder(cx, cy, rad=5):
                for dy_p in range(-rad, rad + 1):
                    for dx_p in range(-rad, rad + 1):
                        d2 = dx_p * dx_p + dy_p * dy_p
                        if d2 <= rad * rad:
                            if dx_p < -1 and dy_p < -1:
                                col = (166, 170, 178)
                            elif dx_p + dy_p <= 0:
                                col = (118, 122, 132)
                            elif d2 >= (rad - 1) * (rad - 1):
                                col = (48, 52, 58)
                            else:
                                col = (78, 82, 92)
                            put(cx + dx_p, cy + dy_p, col)

            if kind == "stonemine":
                # Stack of 3 dressed pale quarry granite blocks at the front apron
                bx = int(bf.w * 0.22)
                by = int(bf.h * 0.78)
                draw_stone_block(bx, by, 12, 7)
                draw_stone_block(bx + 11, by + 2, 12, 7)
                draw_stone_block(bx + 5, by - 5, 11, 7)
                # Second smaller cut block on right flank
                draw_stone_block(int(bf.w * 0.66), int(bf.h * 0.77), 10, 6)
            elif kind == "sulfurmine":
                # Vivid crystalline sulfur-yellow mounds flanking the mine mouth
                draw_sulfur_pile(int(bf.w * 0.28), int(bf.h * 0.80), 9)
                draw_sulfur_pile(int(bf.w * 0.66), int(bf.h * 0.78), 7)
                draw_sulfur_pile(int(bf.w * 0.48), int(bf.h * 0.84), 6)
            elif kind == "ammomaker":
                if nation in ("roman", "egypt"):
                    # Pyramid of iron-grey catapult boulders in front of the bay
                    cx = int(bf.w * 0.30)
                    cy = int(bf.h * 0.80)
                    for sx in range(cx - 12, cx + 16):
                        for sy in range(cy + 3, cy + 9):
                            shd(sx, sy)
                    draw_boulder(cx - 7, cy + 2, 5)
                    draw_boulder(cx + 2, cy + 3, 5)
                    draw_boulder(cx + 10, cy + 2, 5)
                    draw_boulder(cx - 3, cy - 4, 5)
                    draw_boulder(cx + 6, cy - 4, 5)
                    draw_boulder(cx + 2, cy - 10, 5)
                else:
                    # Asian Arrow Factory: quiver barrel packed with crimson-fletched fire arrows
                    cx = int(bf.w * 0.58)
                    cy = int(bf.h * 0.78)
                    for sy in range(cy + 8, cy + 13):
                        for sx in range(cx - 9, cx + 11):
                            shd(sx, sy)
                    # Barrel body
                    for j in range(11):
                        for i in range(-6, 7):
                            if j in (2, 8):
                                col = (72, 76, 84)  # iron hoop
                            elif i < -1:
                                col = (152, 98, 48)
                            elif i < 3:
                                col = (122, 76, 36)
                            else:
                                col = (88, 52, 24)
                            put(cx + i, cy + j, col)
                    # Bundle of golden shafts + bright crimson/flame fletching sticking out top
                    for ax, h_a in [(-4, 10), (-2, 12), (0, 13), (2, 11), (4, 10)]:
                        for k in range(h_a):
                            put(cx + ax, cy - k, (216, 178, 96))
                        # Crimson-gold fletching / fire tip
                        for fx in (-1, 0, 1):
                            put(cx + ax + fx, cy - h_a, (236, 56, 32))
                            put(cx + ax + fx, cy - h_a - 1, (252, 198, 44) if fx == 0 else (204, 38, 24))
        return W, H, min_x, min_y, px

    def save_raw(path, W, H, ox, oy, px):
        with open(path, "wb") as f:
            f.write(struct.pack("<4sHHhhI", b"S4RW", W, H, ox, oy, 0))
            f.write(px)

    done_p = f"{RAW_SPEC}/{nation}_{kind}_done.raw"
    bld_p = f"{RAW_SPEC}/{nation}_{kind}_build.raw"
    W0, H0, ox0, oy0, px0 = build_frame(0)
    save_raw(done_p, W0, H0, ox0, oy0, px0)
    W1, H1, ox1, oy1, px1 = build_frame(1)
    save_raw(bld_p, W1, H1, ox1, oy1, px1)
    if icon_wh is not None:
        iw, ih = icon_wh
        icon_p = f"{RAW_SPEC}/icon_{nation}_{kind}_{iw}x{ih}.raw"
        return _crop_raw_icon(W0, H0, px0, iw, ih, icon_p)
    return done_p, bld_p


def compile_buildings(slot_id, nation, dat_path, bmap, base_sprite_id, out_name=None, ref_slot=14):
    """Compile an S4 building GFX set matching ref_slot.*'s exact sil/jil/dil layout."""
    if out_name is None:
        out_name = str(slot_id)
    d = s3_dat.S3Dat(dat_path)
    n_shad = d.num_sequences("shadow")
    # Inspect ref_slot.jil / ref_slot.dil to preserve exact dil slot counts for every building 0..82!
    jil14 = r32_table(s4_gfx_path(f"{ref_slot}.jil"))
    dil14 = r32_table(s4_gfx_path(f"{ref_slot}.dil"))
    mf_path = f"{SCRATCH}/bldg_{out_name}.mf"
    with open(mf_path, "w") as mf:
        mf.write(f"SET building {MOD}/Gfx/{out_name} 3f 83 83 {base_sprite_id}\n")
        for b in range(83):
            mf.write(f"SIL {b} {b}\n")
        for b in range(83):
            # Determine dil slot count from 14.* (at least 2 for valid buildings: sub0=_BUILD, sub1=_STANDARD)
            if jil14[b] >= 20:
                d0 = (jil14[b] - 20) // 4
                d1 = next(((jil14[k] - 20) // 4 for k in range(b + 1, 83) if jil14[k] >= 20), len(dil14))
                nsub = max(2, d1 - d0)
            else:
                nsub = 2 if b in bmap else 0
            s3_seq = bmap.get(b, 0)
            if nsub == 0 or (b == 0):
                # Dummy slot 0 (1 frame)
                mf.write(f"PAL {b}\nDIR\nFRAME_S3 {dat_path} 0 -1 0 0 1.45\nENDPAL\n")
                continue
            if s3_seq in (-2, -3, -4, -5):
                if s3_seq == -2:
                    done_raw, bld_raw = generate_egypt_hunter_raws()
                elif s3_seq == -3:
                    done_raw, bld_raw = generate_s4_only_building_raws(nation, "stonemine")
                elif s3_seq == -4:
                    done_raw, bld_raw = generate_s4_only_building_raws(nation, "sulfurmine")
                else:
                    done_raw, bld_raw = generate_s4_only_building_raws(nation, "ammomaker")
                mf.write(f"PAL {b}\nDIR\nFRAME_RAW {bld_raw} 1.45\nDIR\nFRAME_RAW {done_raw} 1.45\n")
                for sub in range(2, nsub):
                    if jil14[b] >= 20 and dil14[d0 + sub] == 0:
                        mf.write("EMPTYDIR\n")
                    else:
                        mf.write(f"DIR\nFRAME_S3 {dat_path} -1 -1 -1 0 1.0\n")
                mf.write("ENDPAL\n")
                continue
            fcnt = d.sequence_frame_count("body", s3_seq)
            s_seq = s3_seq if s3_seq < n_shad else -1
            fr_done = 0
            fr_build = 1 if fcnt >= 2 else 0
            mf.write(f"PAL {b}\n")
            # Sub 0: _BUILD (construction site scaffolding!)
            mf.write("DIR\n")
            mf.write(f"FRAME_S3 {dat_path} {s3_seq} -1 {s_seq} {fr_build} 1.45\n")
            # Sub 1: _STANDARD (completed building!)
            mf.write("DIR\n")
            mf.write(f"FRAME_S3 {dat_path} {s3_seq} -1 {s_seq} {fr_done} 1.45\n")
            # Sub 2+:
            #   - For military buildings (46=Small Tower, 47=Big Tower, 48=Castle),
            #     sub 2 is _FRONTWALL (drawn ON TOP of occupying soldiers): emit S3's
            #     authentic frame 2 parapet/window cutout with NO shadow so soldiers
            #     stand cleanly behind the battlements and windows!
            #   - All other sub 2+ overlay slots (_DOOR, _TOWER1..3, S4-specific work
            #     patches) emit a 100%-transparent 4x4 placeholder instead of repeating
            #     the full building, so they never occlude soldiers or double shadows.
            for sub in range(2, nsub):
                if jil14[b] >= 20 and dil14[d0 + sub] == 0:
                    mf.write("EMPTYDIR\n")
                elif sub == 2 and b in (46, 47, 48) and fcnt >= 3:
                    mf.write("DIR\n")
                    mf.write(f"FRAME_S3 {dat_path} {s3_seq} -1 -1 2 1.45\n")
                else:
                    mf.write("DIR\n")
                    mf.write(f"FRAME_S3 {dat_path} -1 -1 -1 0 1.0\n")
            mf.write("ENDPAL\n")
        mf.write("ENDSET\n")
    subprocess.check_call([ENC, "compile", mf_path])


# ---------------- 2. Settler Mappings (S4 367 jobparts -> S3 20/21/22 + S4-Templated Units) ----------------
# Carrier good-carrying sequences audited frame-by-frame from carriers_{roman,egypt,asian,amazon}.png!
CARRIER_GOOD_SEQ = {
    "egypt": {
        "BOARD": 1, "STONE": 2, "PIG": 3, "LOG": 4, "BREAD": 5, "COAL": 6, "GOLDORE": 7,
        "IRONORE": 8, "FISH": 9, "MEAT": 10, "GRAIN": 11, "FLOUR": 12, "IRONBAR": 13, "GOLDBAR": 14,
        "WATER": 15, "HAMMER": 16, "PICKAXE": 17, "ROD": 18, "SCYTHE": 19, "SAW": 20, "SHOVEL": 21,
        "BOW": 22, "SPEAR": 23, "SWORD": 24, "MEAD": 35, "AXE": 36, "BATTLEAXE": 36,
        "SUNFLOWER": 37, "TEQUILA": 56, "SUNFLOWEROIL": 56, "HONEY": 57, "AGAVE": 58,
        "SULFUR": 59, "GUNPOWDER": 59, "WINE": 60, "AMMO": 6,
        "BLOWGUN": 22, "BACKPACKCATAPULT": 22, "EXPLOSIVEARROW": 22,
        "GOAT": 3, "SHEEP": 3, "GOOSE": 3, "ARMOR": 13,
    },
    "asian": {
        "BOARD": 1, "PIG": 2, "BREAD": 3, "COAL": 4, "GOLDORE": 5, "IRONORE": 6, "FISH": 7,
        "MEAT": 8, "GRAIN": 9, "IRONBAR": 10, "GOLDBAR": 11, "WATER": 12,
        "HAMMER": 13, "PICKAXE": 14, "ROD": 15, "SCYTHE": 16, "SAW": 17, "SHOVEL": 18,
        "STONE": 19, "LOG": 20, "BOW": 21, "SPEAR": 22, "SWORD": 23, "FLOUR": 28,
        "AXE": 35, "BATTLEAXE": 35, "AGAVE": 36, "TEQUILA": 37, "SUNFLOWEROIL": 37,
        "SULFUR": 38, "GUNPOWDER": 38, "HONEY": 39, "MEAD": 58, "SUNFLOWER": 59, "WINE": 60,
        "AMMO": 4, "BLOWGUN": 21, "BACKPACKCATAPULT": 21, "EXPLOSIVEARROW": 21,
        "GOAT": 2, "SHEEP": 2, "GOOSE": 2, "ARMOR": 10,
    },
    "amazon": {
        # Note: 54, 57, 59, 60 are female Amazon carriers (55, 56, 58, 61 are male Roman placeholders!)
        "BOARD": 1, "STONE": 2, "PIG": 3, "LOG": 4, "BREAD": 5, "COAL": 6, "GOLDORE": 7,
        "IRONORE": 8, "FISH": 9, "MEAT": 10, "GRAIN": 11, "FLOUR": 12, "IRONBAR": 13, "GOLDBAR": 14,
        "WATER": 15, "HAMMER": 16, "PICKAXE": 17, "ROD": 18, "SCYTHE": 19, "SAW": 20, "SHOVEL": 21,
        "BOW": 22, "SPEAR": 23, "SWORD": 24, "AXE": 35, "BATTLEAXE": 35,
        "MEAD": 54, "WINE": 54, "AGAVE": 57, "SUNFLOWER": 57,
        "SULFUR": 59, "GUNPOWDER": 59, "TEQUILA": 60, "SUNFLOWEROIL": 60, "HONEY": 60,
        "AMMO": 6, "BLOWGUN": 22, "BACKPACKCATAPULT": 22, "EXPLOSIVEARROW": 22,
        "GOAT": 3, "SHEEP": 3, "GOOSE": 3, "ARMOR": 13,
    },
    "roman": {
        "BOARD": 1, "STONE": 2, "PIG": 3, "LOG": 4, "BREAD": 5, "COAL": 6, "GOLDORE": 7,
        "IRONORE": 8, "FISH": 9, "MEAT": 10, "GRAIN": 11, "FLOUR": 12, "IRONBAR": 13, "GOLDBAR": 14,
        "WATER": 15, "HAMMER": 16, "PICKAXE": 17, "ROD": 18, "SCYTHE": 19, "SAW": 20, "SHOVEL": 21,
        "BOW": 22, "SPEAR": 23, "SWORD": 24, "AXE": 35, "BATTLEAXE": 35,
        "WINE": 54, "MEAD": 55, "TEQUILA": 56, "SUNFLOWEROIL": 56,
        "SUNFLOWER": 57, "HONEY": 57, "AGAVE": 58, "SULFUR": 59, "GUNPOWDER": 59,
        "AMMO": 6, "BLOWGUN": 22, "BACKPACKCATAPULT": 22, "EXPLOSIVEARROW": 22,
        "GOAT": 3, "SHEEP": 3, "GOOSE": 3, "ARMOR": 13,
    },
}


# S3 Carrier per-direction idle/action sequence base indices in Siedler3_{10,20,30,40}:
# Each base has 6 per-direction sequences (base + s3_d):
#   idle1 (21f: look around / hands on hips), idle2 (15f: pebble kick / hair toss),
#   down  (18f: bend down to pick up or drop good)
CARRIER_IDLE_BASE = {
    "roman":  (36, 42, 48),
    "egypt":  (38, 44, 50),
    "asian":  (40, 46, 52),
    "amazon": (36, 42, 48),
}


# S3 dat21 shadow section layout:
# The first (nb - nt = 13) body sequences have no torso/shadow; worker bodies b in
# [t21_off .. split-1] pair with shadow[b - t21_off], followed by 13 dummy 1-frame
# shadows, after which b >= split pairs with shadow[b].
DAT21_SHADOW_SPLIT = {
    "roman":  172,
    "egypt":  176,
    "asian":  194,
    "amazon": 179,
}

# Authentic S3 specialist/core-worker action animations in Siedler3_{11,21,31,41}:
#   geo_walk (6-dir 72/78f), geo_work (16f hammering sign), geo_search (31f tapping ground),
#   pio_walk (6-dir 72/78f), pio_work (12f claiming border),
#   thf_walk (6-dir 72/78f sneaking), thf_good (6-dir 72/78f), thf_steal_base (6x per-dir),
#   pri_walk (6-dir 72f), pri_cast_base (6x per-dir 12f golden spell cast),
#   dig_walk (6-dir 72/78f), dig_work_base (6x per-dir 12f shoveling),
#   bld_walk (6-dir 72/78f), bld_work_base (6x per-dir 12f hammering)
DAT21_ACTIONS = {
    "roman":  dict(geo_walk=37, geo_work=38, geo_search=39, pio_walk=204, pio_work=205,
                   thf_walk=231, thf_good=232, thf_steal=233, pri_walk=188, pri_cast=189,
                   dig_walk=13, dig_work=206, bld_walk=21, bld_work=218),
    "egypt":  dict(geo_walk=37, geo_work=38, geo_search=39, pio_walk=192, pio_work=193,
                   thf_walk=219, thf_good=220, thf_steal=221, pri_walk=176, pri_cast=177,
                   dig_walk=13, dig_work=194, bld_walk=21, bld_work=206),
    "asian":  dict(geo_walk=37, geo_work=38, geo_search=39, pio_walk=210, pio_work=211,
                   thf_walk=237, thf_good=238, thf_steal=239, pri_walk=194, pri_cast=195,
                   dig_walk=13, dig_work=212, bld_walk=21, bld_work=224),
    "amazon": dict(geo_walk=37, geo_work=38, geo_search=39, pio_walk=211, pio_work=212,
                   thf_walk=343, thf_good=344, thf_steal=345, pri_walk=195, pri_cast=196,
                   dig_walk=13, dig_work=213, bld_walk=21, bld_work=225),
}


def s3_walk_frame(fc, s3_d, fr, out_fr=12):
    """Map (s3_d, fr) into an S3 walk sequence.
    78-frame S3 sequences (all Amazon carriers/soldiers and several workers) store
    6x12 walk frames at 0..71 plus 6 dedicated standing/idle frames at 72..77;
    placing the standing pose at fr==0 gives crisp idle stances in S4 WAIT tasks."""
    if fc == 78:
        return (72 + s3_d) if fr == 0 else (s3_d * 12 + int(fr * 12 / out_fr))
    fpd = max(1, fc // 6)
    return s3_d * fpd + int(fr * fpd / out_fr)


def compile_settlers(slot_id, nation, dat20_p, dat21_p, dat22_p, base_sprite_id, out_name=None, ref_slot=24):
    """Compile an S4 settler GFX set mirroring ref_slot.*'s exact 67-sil / 367-jil layout!"""
    if out_name is None:
        out_name = str(slot_id)
    jnames = extract_s4_jobparts()

    sil24 = r32_table(s4_gfx_path(f"{ref_slot}.sil"))
    jil24 = r32_table(s4_gfx_path(f"{ref_slot}.jil"))

    d20 = s3_dat.S3Dat(dat20_p)
    d21 = s3_dat.S3Dat(dat21_p)
    d22 = s3_dat.S3Dat(dat22_p)
    d06_p = f"{S3_GFX}/Siedler3_06.f8007e01f.dat"
    d06 = s3_dat.S3Dat(d06_p)

    # Soldier base index in dat22: nb - 25 (Roman=9, Egypt=14, Asian=9, Amazon=7)
    sol_base = d22.num_sequences("body") - 25

    # Worker base sequences in dat21 (verified from roman_11_workers.png / egypt_21.png / amazon_41.png):
    # Find valid 72-frame (or 78-frame) walk sequences in dat21 for distinct worker professions!
    w_seqs = []
    nt21 = d21.num_sequences("torso")
    t21_off = d21.num_sequences("body") - nt21
    for i in range(t21_off, d21.num_sequences("body")):
        fc = d21.sequence_frame_count("body", i)
        if fc in (72, 78):
            w_seqs.append(i)
    # Helper to safely pick a worker sequence by index into w_seqs
    def wseq(idx):
        return w_seqs[idx % len(w_seqs)] if w_seqs else -1

    # Shadow sequence matching dat21 body sequence bseq (accounts for the 13-entry shadow shift)
    sh_split = DAT21_SHADOW_SPLIT[nation]
    def d21_sseq(bseq):
        fb = d21.sequence_frame_count("body", bseq)
        if bseq >= sh_split and d21.sequence_frame_count("shadow", bseq) == fb:
            return bseq
        if bseq >= t21_off and d21.sequence_frame_count("shadow", bseq - t21_off) == fb:
            return bseq - t21_off
        if d21.sequence_frame_count("shadow", bseq) == fb:
            return bseq
        return -1

    def emit_d21_walk(mf_out, j_idx, bseq):
        tseq = bseq - t21_off
        sseq = d21_sseq(bseq)
        fc = d21.sequence_frame_count("body", bseq)
        mf_out.write(f"PAL {j_idx}\n")
        for s4_d in range(6):
            s3_d = (s4_d + 4) % 6
            mf_out.write("DIR\n")
            for fr in range(12):
                s3_fr = s3_walk_frame(fc, s3_d, fr)
                mf_out.write(f"FRAME_S3 {dat21_p} {bseq} {tseq} {sseq} {s3_fr} 1.5\n")
        mf_out.write("ENDPAL\n")

    def emit_d21_perdir(mf_out, j_idx, base_bseq):
        mf_out.write(f"PAL {j_idx}\n")
        for s4_d in range(6):
            s3_d = (s4_d + 4) % 6
            bseq = base_bseq + s3_d
            tseq = bseq - t21_off
            sseq = d21_sseq(bseq)
            fc = d21.sequence_frame_count("body", bseq)
            mf_out.write("DIR\n")
            for fr in range(12):
                s3_fr = min(fc - 1, int(fr * fc / 12))
                mf_out.write(f"FRAME_S3 {dat21_p} {bseq} {tseq} {sseq} {s3_fr} 1.5\n")
        mf_out.write("ENDPAL\n")

    def emit_d21_1dir(mf_out, j_idx, bseq):
        tseq = bseq - t21_off
        sseq = d21_sseq(bseq)
        fc = d21.sequence_frame_count("body", bseq)
        mf_out.write(f"PAL {j_idx}\n")
        for _ in range(6):
            mf_out.write("DIR\n")
            for fr in range(12):
                s3_fr = min(fc - 1, int(fr * fc / 12))
                mf_out.write(f"FRAME_S3 {dat21_p} {bseq} {tseq} {sseq} {s3_fr} 1.5\n")
        mf_out.write("ENDPAL\n")

    acts = DAT21_ACTIONS[nation]

    # Pre-load native S4 settler template index tables (slots 20=Roman, 22=Maya, 24=Trojan)
    # so S4-only units emit exact native S4 frame counts with per-nation restyling!
    s4_tpl_tables = {}
    for tslot in (20, 22, 24):
        s4_tpl_tables[tslot] = (
            r32_table(s4_gfx_path(f"{tslot}.jil")),
            r32_table(s4_gfx_path(f"{tslot}.dil")),
            r32_table(s4_gfx_path(f"{tslot}.gil")),
        )

    def s4_tpl_nf(tslot, src_j, src_d):
        tjil, tdil, tgil = s4_tpl_tables[tslot]
        if src_j < 0 or src_j >= len(tjil) or tjil[src_j] < 20:
            return 0
        d0 = (tjil[src_j] - 20) // 4
        if d0 + src_d >= len(tdil) or tdil[d0 + src_d] < 20:
            return 0
        g0 = (tdil[d0 + src_d] - 20) // 4
        g1 = len(tgil)
        for k in range(d0 + src_d + 1, len(tdil)):
            if tdil[k] >= 20:
                g1 = (tdil[k] - 20) // 4
                break
        return max(0, g1 - g0)

    def emit_s4_tpl(mf_out, j_idx, tslot, src_j, style, scale=0.90, fixed_dir=None):
        gfx_p = s4_gfx_path(f"{tslot}.gfx")
        idx_p = s4_idx_prefix(tslot)
        mf_out.write(f"PAL {j_idx}\n")
        for s4_d in range(6):
            src_d = fixed_dir if fixed_dir is not None else s4_d
            nf = max(1, s4_tpl_nf(tslot, src_j, src_d))
            mf_out.write("DIR\n")
            for fr in range(nf):
                mf_out.write(f"FRAME_S4 {gfx_p} {idx_p} {src_j} {src_d} {fr} {scale:.2f} {style}\n")
        mf_out.write("ENDPAL\n")

    # Audited per-good worker sub-animation indices into dat21 w_seqs
    def worker_sub_idx(nm):
        if nm == "WC_WALK_LOG": return 11
        if nm == "ST_WALK": return 7
        if nm in ("ST_HACK", "ST_PICKUP"): return 8
        if nm == "ST_WALK_STONE": return 9
        if nm in ("F_WALK_TREE", "F_PLANT_SMALLTREE"): return 13
        if nm in ("SW_WALK_BOARD", "SW_PICKUP_BOARD"): return 1
        if nm in ("SW_WALK_LOG", "SW_PICKUP_LOG"): return 2
        if nm.startswith("M_"):
            if "COAL" in nm: return 18
            if "GOLD" in nm: return 19
            if "IRON" in nm or "STONE" in nm or "SULFUR" in nm: return 20
            return 23 if nation == "amazon" else 21
        if nm.startswith("SME_"):
            if "GOLD" in nm: return {"roman": 24, "egypt": 30, "asian": 30, "amazon": 26}[nation]
            if "IRON" in nm or "COAL" in nm: return {"roman": 27, "egypt": 33, "asian": 32, "amazon": 29}[nation]
            return {"roman": 23, "egypt": 29, "asian": 29, "amazon": 25}[nation]
        if nm.startswith("MI_"):
            if "GRAIN" in nm: return {"roman": 29, "egypt": 25, "asian": 25, "amazon": 31}[nation]
            if "FLOUR" in nm: return {"roman": 30, "egypt": 24, "asian": 24, "amazon": 32}[nation]
            return {"roman": 28, "egypt": 23, "asian": 23, "amazon": 30}[nation]
        if nm.startswith("BU_"):
            if "MEAT" in nm: return {"roman": 32, "egypt": 28, "asian": 28, "amazon": 35}[nation]
            if "ANIMAL" in nm: return {"roman": 33, "egypt": 27, "asian": 27, "amazon": 34}[nation]
            return {"roman": 31, "egypt": 26, "asian": 26, "amazon": 33}[nation]
        if nm.startswith("FG_"):
            if "GRAIN" in nm or "SEED" in nm: return {"roman": 34, "egypt": 35, "asian": 34, "amazon": 36}[nation]
            if "SCYTHE" in nm or "CUT" in nm: return {"roman": 37, "egypt": 38, "asian": 37, "amazon": 39}[nation]
            return {"roman": 35, "egypt": 36, "asian": 35, "amazon": 37}[nation]
        if nm.startswith("FI_"):
            if "FISH" in nm: return {"roman": 39, "egypt": 40, "asian": 39, "amazon": 41}[nation]
            return {"roman": 38, "egypt": 39, "asian": 38, "amazon": 40}[nation]
        if nm.startswith("BA_"):
            off = 2 if nation == "amazon" else 0
            if nm == "BA_WALK": return 46 + off
            if "SHOVEL" in nm: return 41 + off
            if "DOUGH" in nm: return 42 + off
            if "BREAD" in nm: return 43 + off
            if "FLOUR" in nm: return 44 + off
            if "WATER" in nm: return 45 + off
            return 41 + off
        if nm.startswith("W_"):
            if nation == "amazon":
                if "FULL" in nm or "PICKUP" in nm or "GET" in nm: return 56
                if nm == "W_WALK": return 55
                return 54
            if nation == "roman":
                return 48 if ("FULL" in nm or "PICKUP" in nm or "GET" in nm) else 47
            return 47
        if nm.startswith("FA_"):
            if "FOOD" in nm or "FEED" in nm: return {"roman": 50, "egypt": 49, "asian": 49, "amazon": 52}[nation]
            if "GRAIN" in nm: return {"roman": 51, "egypt": 50, "asian": 50, "amazon": 53}[nation]
            if "WATER" in nm: return {"roman": 52, "egypt": 51, "asian": 51, "amazon": 51}[nation]
            return {"roman": 49, "egypt": 48, "asian": 48, "amazon": 49}[nation]
        if nm.startswith("V_"):
            if nation == "roman":
                if "WINE" in nm: return 57
                if "WORK" in nm or "FILL" in nm: return 56
                return 55
            if nation == "egypt":
                if "WINE" in nm: return 59
                if "WORK" in nm or "GRAPE" in nm: return 56
                return 55
        if nm.startswith("SFF_") and nation == "asian":
            return 61 if nm == "SFF_WALK" else 60
        if nm.startswith("SOM_") and nation == "asian":
            return 64 if "OIL" in nm else 63
        if nm.startswith("AF_") and nation == "amazon":
            return 74
        if nm.startswith("TM_") and nation == "amazon":
            if "WATER" in nm: return 77
            return 75
        return None

    # Map profession prefix -> (dat_path, body_seq, torso_seq, shad_seq, is_custom_spec)
    cgoods = CARRIER_GOOD_SEQ[nation]
    mf_path = f"{SCRATCH}/settler_{out_name}.mf"
    stats = {"s4tpl": 0, "sol": 0, "donkey": 0, "carrier": 0, "worker": 0, "fallback": 0}
    with open(mf_path, "w") as mf:
        mf.write(f"SET settler {MOD}/Gfx/{out_name} 3a 67 367 {base_sprite_id}\n")
        for i in range(67):
            j_idx = (sil24[i] - 20) // 4 if sil24[i] >= 20 else -1
            mf.write(f"SIL {i} {j_idx}\n")

        for j in range(367):
            name = jnames.get(j, "")
            # Emit ALL 367 jobparts (even those 24.jil skipped like Medic/Blowgun, since Egyptians use Medic & Amazons use Blowgun!)
            if j == 0:
                mf.write("PAL 0\n")
                for _ in range(6):
                    mf.write(f"DIR\nFRAME_S3 {dat20_p} 0 0 0 0 1.5\n")
                mf.write("ENDPAL\n")
                continue

            # 0. Ambient death spirits (A01_FLY, A02_FLY, A03_FLY): native S4 floating spirits (dir 2)!
            if name in ("A01_FLY", "A02_FLY", "A03_FLY"):
                stats["s4tpl"] += 1
                emit_s4_tpl(mf, j, 20, j, "none", scale=1.0, fixed_dir=2)
                continue

            # 1. S4-Only Units & Specialists via native S4 sprite templates restyled per S3 nation!
            s4_match = None
            m_mel = re.match(r"^MEL0([123])_", name)
            m_bcl = re.match(r"^BCL0([123])_", name)
            m_bgw = re.match(r"^BGWL0([123])_", name)
            if m_mel and nation in ("roman", "egypt"):
                tier = int(m_mel.group(1))
                src_j = {261: 258, 265: 262}.get(j, j)
                s4_match = (20, src_j, f"{nation}_med{tier}")
            elif m_bcl and nation == "asian":
                tier = int(m_bcl.group(1))
                src_j = {346: 344, 349: 347}.get(j, j)
                s4_match = (24, src_j, f"asian_bcl{tier}")
            elif m_bgw and nation == "amazon":
                tier = int(m_bgw.group(1))
                src_j = {283: 281}.get(j, j)
                s4_match = (22, src_j, f"amazon_bgw{tier}")
            elif name.startswith("H_"):
                if nation == "roman":    s4_match = (20, j, "roman")
                elif nation == "egypt":  s4_match = (22, j, "egypt")
                elif nation == "asian":  s4_match = (20, j, "asian")
                elif nation == "amazon": s4_match = (24, 93 if j == 94 else j, "amazon")
            elif name.startswith("GA_"):
                st = {"roman": "roman", "egypt": "egypt", "asian": "asian_ga", "amazon": "amazon"}[nation]
                s4_match = (20, j, st)
            elif name.startswith("SA_"):
                st = {"roman": "roman", "egypt": "egypt_sa", "asian": "asian_sa", "amazon": "amazon"}[nation]
                s4_match = (20, j, st)
            elif name.startswith("AM_") and nation != "amazon":
                # Amazon uses authentic S3 female Alchemist (w67); Roman/Egypt/Asian use restyled S4 templates
                if nation == "asian":
                    s4_match = (24, j, "asian")
                else:
                    src_j = {176: 175, 177: 175, 180: 179, 181: 179}.get(j, j)
                    s4_match = (20, src_j, nation)

            if s4_match:
                stats["s4tpl"] += 1
                tslot, src_j, style = s4_match
                emit_s4_tpl(mf, j, tslot, src_j, style, scale=0.90)
                continue

            # 2. Soldiers (SML01..03 Swordsman, BML01..03 Bowman, SQL_ Squad Leader = Spearman L3)
            sol_k = None
            m_sm = re.match(r"^SML0([123])_", name)
            m_bm = re.match(r"^BML0([123])_", name)
            if m_sm:
                t = int(m_sm.group(1)) - 1
                sol_k = (9 + t) if "FIGHT" in name else (0 + t)
            elif m_bm:
                t = int(m_bm.group(1)) - 1
                sol_k = (15 + t) if ("FIGHT" in name or "SHOOT" in name or "THROW" in name) else (6 + t)
            elif name.startswith("SQL_") or re.match(r"^(AWL0|BGWL0|BCL0|MEL0)[123]_", name):
                sol_k = 14 if ("FIGHT" in name or "HEAL" in name) else 5  # Spearman L3 as Squad Leader / cross-race fallback
            elif "DIE" in name and any(name.startswith(p) for p in ("SML", "BML", "SQL", "MEL", "AWL", "BGWL", "BCL", "PR_", "TH_", "P_")):
                sol_k = 18

            if sol_k is not None:
                stats["sol"] += 1
                bseq = sol_base + sol_k
                tseq = sol_k
                sseq = sol_k
                fc = d22.sequence_frame_count("body", bseq)
                mf.write(f"PAL {j}\n")
                if sol_k == 18:
                    for s4_d in range(6):
                        mf.write("DIR\n")
                        for fr in range(12):
                            mf.write(f"FRAME_S3 {dat22_p} {bseq} {tseq} {sseq} {min(fc - 1, fr * 2)} 1.5\n")
                else:
                    out_fr = 12
                    for s4_d in range(6):
                        s3_d = (s4_d + 4) % 6
                        mf.write("DIR\n")
                        for fr in range(out_fr):
                            s3_fr = s3_walk_frame(fc, s3_d, fr, out_fr)
                            mf.write(f"FRAME_S3 {dat22_p} {bseq} {tseq} {sseq} {s3_fr} 1.5\n")
                mf.write("ENDPAL\n")
                continue

            # 3. Donkey! (S3_06 body 15..18 pair with torso 0..3 & shadow 0..3, all 78 frames!)
            if name.startswith("DO_") or "DONKEY" in name:
                stats["donkey"] += 1
                dseq = 15 if ("FULL" in name or "LOAD" in name) else 17
                dtseq = dseq - 15
                fc = d06.sequence_frame_count("body", dseq)
                mf.write(f"PAL {j}\n")
                for s4_d in range(6):
                    s3_d = (s4_d + 4) % 6
                    mf.write("DIR\n")
                    for fr in range(12):
                        s3_fr = s3_walk_frame(fc, s3_d, fr)
                        mf.write(f"FRAME_S3 {d06_p} {dseq} {dtseq} {dtseq} {s3_fr} 1.45\n")
                mf.write("ENDPAL\n")
                continue

            # 4a. Authentic S3 Carrier Idle, Strike & Pickup/Drop animations (all 4 nations!)
            if name in ("C_IDLE1", "C_IDLE2", "C_IDLE3", "C_STRIKE1", "C_STRIKE2") or name.startswith("C_DOWN"):
                stats["carrier"] += 1
                i1_base, i2_base, dn_base = CARRIER_IDLE_BASE[nation]
                if name.startswith("C_DOWN"):
                    base_seq = dn_base
                elif name == "C_IDLE2":
                    base_seq = i2_base
                else:
                    base_seq = i1_base
                mf.write(f"PAL {j}\n")
                for s4_d in range(6):
                    s3_d = (s4_d + 4) % 6
                    cseq = base_seq + s3_d
                    fc = d20.sequence_frame_count("body", cseq)
                    mf.write("DIR\n")
                    for fr in range(12):
                        s3_fr = min(fc - 1, int(fr * fc / 12))
                        mf.write(f"FRAME_S3 {dat20_p} {cseq} {cseq} {cseq} {s3_fr} 1.5\n")
                mf.write("ENDPAL\n")
                continue

            # 4b. Carriers carrying goods (C_WALK_*)
            if name.startswith("C_WALK_"):
                stats["carrier"] += 1
                good = name[7:]
                cseq = cgoods.get(good, 0)
                fc = d20.sequence_frame_count("body", cseq)
                mf.write(f"PAL {j}\n")
                for s4_d in range(6):
                    s3_d = (s4_d + 4) % 6
                    mf.write("DIR\n")
                    for fr in range(12):
                        s3_fr = s3_walk_frame(fc, s3_d, fr)
                        mf.write(f"FRAME_S3 {dat20_p} {cseq} {cseq} {cseq} {s3_fr} 1.5\n")
                mf.write("ENDPAL\n")
                continue

            # 4c. Authentic S3 Specialist & Core-Worker walk + action animations (all 4 nations!)
            if name == "G_WALK":
                stats["worker"] += 1
                emit_d21_walk(mf, j, acts["geo_walk"])
                continue
            if name == "G_WORK":
                stats["worker"] += 1
                emit_d21_1dir(mf, j, acts["geo_work"])
                continue
            if name == "G_SEARCH":
                stats["worker"] += 1
                emit_d21_1dir(mf, j, acts["geo_search"])
                continue
            if name == "P_WALK":
                stats["worker"] += 1
                emit_d21_walk(mf, j, acts["pio_walk"])
                continue
            if name in ("P_SHOVEL", "P_WORK"):
                stats["worker"] += 1
                emit_d21_1dir(mf, j, acts["pio_work"])
                continue
            if name == "TH_WALK":
                stats["worker"] += 1
                emit_d21_walk(mf, j, acts["thf_walk"])
                continue
            if name == "TH_WALK_GOOD":
                stats["worker"] += 1
                emit_d21_walk(mf, j, acts["thf_good"])
                continue
            if name in ("TH_STEAL", "TH_DROP_GOOD"):
                stats["worker"] += 1
                emit_d21_perdir(mf, j, acts["thf_steal"])
                continue
            if name in ("PR_WALK", "HE_WALK", "SHM_WALK"):
                stats["worker"] += 1
                emit_d21_walk(mf, j, acts["pri_walk"])
                continue
            if name in ("PR_CASTSPELL", "PR_DUEL", "HE_CONJURE", "SHM_ENSLAVE"):
                stats["worker"] += 1
                emit_d21_perdir(mf, j, acts["pri_cast"])
                continue
            if name == "D_WALK":
                stats["worker"] += 1
                emit_d21_walk(mf, j, acts["dig_walk"])
                continue
            if name == "D_WORK":
                stats["worker"] += 1
                emit_d21_perdir(mf, j, acts["dig_work"])
                continue
            if name == "B_WALK":
                stats["worker"] += 1
                emit_d21_walk(mf, j, acts["bld_walk"])
                continue
            if name == "B_WORK":
                stats["worker"] += 1
                emit_d21_perdir(mf, j, acts["bld_work"])
                continue

            # 4d. Audited S3 per-good worker sub-animations (log, stone, board, ores, bars, flour, bread, water, etc.)
            sub_wi = worker_sub_idx(name)
            if sub_wi is not None and w_seqs:
                cand = wseq(sub_wi)
                cand_t = cand - t21_off
                if 0 <= cand_t < nt21 and d21.sequence_frame_count("torso", cand_t) == d21.sequence_frame_count("body", cand):
                    stats["worker"] += 1
                    emit_d21_walk(mf, j, cand)
                    continue

            # 5. Distinct S3 Workers (exact S4 jobpart prefixes, longest-prefix-first!)
            # Visually verified per-tribe from Siedler3_{11,21,31,41} contact sheets.
            if nation == "roman":
                # 67 w_seqs in Siedler3_11
                worker_idx_map = [
                    ("SME_", 23), ("SYW_", 58), ("SFF_", 55), ("SOM_", 56), ("SW_", 3),
                    ("ST_", 8), ("SA_", 15), ("WC_", 10), ("FG_", 35), ("FA_", 49),
                    ("FI_", 38), ("MI_", 28), ("MM_", 56), ("BA_", 41), ("BU_", 31),
                    ("BK_", 55), ("HE_", 61), ("CO_", 59), ("AM_", 15), ("VM_", 58),
                    ("AF_", 55), ("TM_", 56), ("PR_", 61), ("TH_", 65), ("GA_", 12),
                    ("LS_", 7), ("TS_", 61), ("DG_", 63), ("MF_", 28), ("SHM_", 61),
                    ("SS_", 63), ("MCM_", 15),
                    ("D_", 0), ("B_", 4), ("F_", 12), ("W_", 47), ("M_", 18),
                    ("S_", 15), ("V_", 55), ("P_", 63), ("G_", 14),
                ]
            elif nation == "egypt":
                # 66 w_seqs in Siedler3_21
                worker_idx_map = [
                    ("SME_", 29), ("SYW_", 1), ("SFF_", 55), ("SOM_", 57), ("SW_", 3),
                    ("ST_", 8), ("SA_", 15), ("WC_", 10), ("FG_", 36), ("FA_", 48),
                    ("FI_", 39), ("MI_", 23), ("MM_", 57), ("BA_", 41), ("BU_", 26),
                    ("BK_", 55), ("HE_", 60), ("CO_", 18), ("AM_", 15), ("VM_", 1),
                    ("AF_", 55), ("TM_", 57), ("PR_", 60), ("TH_", 64), ("GA_", 12),
                    ("LS_", 7), ("TS_", 60), ("DG_", 62), ("MF_", 23), ("SHM_", 60),
                    ("SS_", 62), ("MCM_", 15),
                    ("D_", 0), ("B_", 4), ("F_", 12), ("W_", 47), ("M_", 18),
                    ("S_", 15), ("V_", 55), ("P_", 62), ("G_", 14),
                ]
            elif nation == "asian":
                # 73 w_seqs in Siedler3_31
                worker_idx_map = [
                    ("SME_", 29), ("SYW_", 1), ("SFF_", 60), ("SOM_", 63), ("SW_", 3),
                    ("ST_", 8), ("SA_", 15), ("WC_", 10), ("FG_", 35), ("FA_", 48),
                    ("FI_", 38), ("MI_", 23), ("MM_", 63), ("BA_", 41), ("BU_", 26),
                    ("BK_", 60), ("HE_", 67), ("CO_", 57), ("AM_", 15), ("VM_", 1),
                    ("AF_", 60), ("TM_", 63), ("PR_", 67), ("TH_", 71), ("GA_", 12),
                    ("LS_", 7), ("TS_", 67), ("DG_", 69), ("MF_", 23), ("SHM_", 67),
                    ("SS_", 69), ("MCM_", 15),
                    ("D_", 0), ("B_", 4), ("F_", 12), ("W_", 47), ("M_", 18),
                    ("S_", 15), ("V_", 60), ("P_", 69), ("G_", 14),
                ]
            else:
                # 84 w_seqs in siedler3_41 (Amazon)
                worker_idx_map = [
                    ("SME_", 25), ("SYW_", 60), ("SFF_", 74), ("SOM_", 75), ("SW_", 3),
                    ("ST_", 8), ("SA_", 15), ("WC_", 10), ("FG_", 37), ("FA_", 49),
                    ("FI_", 40), ("MI_", 30), ("MM_", 75), ("BA_", 43), ("BU_", 33),
                    ("BK_", 74), ("HE_", 63), ("CO_", 61), ("AM_", 67), ("VM_", 60),
                    ("AF_", 74), ("TM_", 75), ("PR_", 63), ("TH_", 82), ("GA_", 12),
                    ("LS_", 7), ("TS_", 67), ("DG_", 65), ("MF_", 30), ("SHM_", 63),
                    ("SS_", 65), ("MCM_", 67),
                    ("D_", 0), ("B_", 4), ("F_", 12), ("W_", 54), ("M_", 18),
                    ("S_", 15), ("V_", 74), ("P_", 65), ("G_", 14),
                ]
            use_dat = dat20_p
            bseq = 0; tseq = 0; sseq = 0
            fc = d20.sequence_frame_count("body", 0)
            matched_worker = False
            for pref, wi in worker_idx_map:
                if name.startswith(pref) and w_seqs:
                    cand = wseq(wi)
                    cand_t = cand - t21_off
                    if 0 <= cand_t < nt21 and d21.sequence_frame_count("torso", cand_t) == d21.sequence_frame_count("body", cand):
                        use_dat = dat21_p
                        bseq = cand; tseq = cand_t; sseq = d21_sseq(cand)
                        fc = d21.sequence_frame_count("body", cand)
                        matched_worker = True
                    break
            if matched_worker:
                stats["worker"] += 1
            else:
                stats["fallback"] += 1

            mf.write(f"PAL {j}\n")
            for s4_d in range(6):
                s3_d = (s4_d + 4) % 6
                mf.write("DIR\n")
                for fr in range(12):
                    s3_fr = s3_walk_frame(fc, s3_d, fr)
                    mf.write(f"FRAME_S3 {use_dat} {bseq} {tseq} {sseq} {s3_fr} 1.5\n")
            mf.write("ENDPAL\n")
        mf.write("ENDSET\n")
    print(f"  [{nation} slot {slot_id}] jobparts: {stats}")
    subprocess.check_call([ENC, "compile", mf_path])


# ---------------- 3. Vehicle Mappings (33=Egypt, 38=Asian, veh_amazon=slot 35, veh_s3roman=slot 30) ----------------
def compile_vehicles(slot_id, nation, base_sprite_id, out_name=None, ref_slot=34):
    """Compile S4 vehicle GFX set mirroring ref_slot.* (6 sil, 53 jil, 6 dirs each)."""
    if out_name is None:
        out_name = str(slot_id)
    sil34 = r32_table(s4_gfx_path(f"{ref_slot}.sil"))
    d36_p = f"{S3_GFX}/Siedler3_36.f8007e01f.dat"
    d46_p = f"{S3_GFX}/Siedler3_46.f8007e01f.dat"
    d06_p = f"{S3_GFX}/Siedler3_06.f8007e01f.dat"

    if nation == "roman":
        wm_dat = f"{S3_GFX}/Siedler3_12.f8007e01f.dat"
        wm_seqs = [2, 3, 4, 5, 6, 7]  # 6 directions of S3 Roman Catapult!
        ship_dat, warship_seq, transport_seq, ferry_seq = d36_p, 3, 7, 3
    elif nation == "egypt":
        wm_dat = f"{S3_GFX}/Siedler3_22.f8007e01f.dat"
        wm_seqs = [2, 3, 4, 5, 6, 7]  # 6 directions of Egyptian Ballista!
        ship_dat, warship_seq, transport_seq, ferry_seq = d36_p, 11, 11, 15
    elif nation == "asian":
        wm_dat = f"{S3_GFX}/Siedler3_32.f8007e01f.dat"
        wm_seqs = [2, 3, 4, 5, 6, 7]  # 6 directions of Asian Cannon!
        ship_dat, warship_seq, transport_seq, ferry_seq = d36_p, 23, 19, 27
    else:
        wm_dat = f"{S3_GFX}/siedler3_42.f8007e01f.dat"
        wm_seqs = [0, 1, 2, 3, 4, 5]  # 6 directions of Amazon War Gong!
        ship_dat, warship_seq, transport_seq, ferry_seq = d46_p, 7, 7, 3

    d_wm = s3_dat.S3Dat(wm_dat)
    d_sh = s3_dat.S3Dat(ship_dat)
    d_dk = s3_dat.S3Dat(d06_p)

    mf_path = f"{SCRATCH}/veh_{out_name}.mf"
    with open(mf_path, "w") as mf:
        mf.write(f"SET vehicle {MOD}/Gfx/{out_name} 9 6 53 {base_sprite_id}\n")
        for i in range(6):
            mf.write(f"SIL {i} {(sil34[i] - 20) // 4}\n")
        for j in range(53):
            mf.write(f"PAL {j}\n")
            for s4_d in range(6):
                s3_d = (s4_d + 4) % 6
                mf.write("DIR\n")
                if j == 0:
                    mf.write(f"FRAME_S3 {wm_dat} {wm_seqs[s3_d]} -1 -1 0 1.45\n")
                elif 1 <= j <= 9:  # WARSHIP
                    fc = max(1, d_sh.sequence_frame_count("body", warship_seq))
                    mf.write(f"FRAME_S3 {ship_dat} {warship_seq} -1 -1 {s3_d % fc} 1.45\n")
                elif 10 <= j <= 18:  # FERRY
                    fc = max(1, d_sh.sequence_frame_count("body", ferry_seq))
                    mf.write(f"FRAME_S3 {ship_dat} {ferry_seq} -1 -1 {s3_d % fc} 1.45\n")
                elif 19 <= j <= 27:  # TRANSPORTSHIP
                    fc = max(1, d_sh.sequence_frame_count("body", transport_seq))
                    mf.write(f"FRAME_S3 {ship_dat} {transport_seq} -1 -1 {s3_d % fc} 1.45\n")
                elif 28 <= j <= 36:  # WARMACHINE
                    sq = wm_seqs[s3_d]
                    fc = max(1, d_wm.sequence_frame_count("body", sq))
                    nfr = 5 if j == 28 else (min(12, fc) if j == 35 else 1)
                    for fr in range(nfr):
                        mf.write(f"FRAME_S3 {wm_dat} {sq} -1 -1 {fr % fc} 1.45\n")
                else:  # CART (37..52) -> Donkey with packs (S3_06 body 15/17 + torso/shadow 0/2)!
                    dseq = 15 if j in (37, 39, 40, 41, 42, 43, 44) else 17
                    dtseq = dseq - 15
                    fc = max(1, d_dk.sequence_frame_count("body", dseq))
                    fpd = max(1, fc // 6)
                    nfr = min(12, fpd) if j in (37, 38) else 1
                    for fr in range(nfr):
                        mf.write(f"FRAME_S3 {d06_p} {dseq} {dtseq} {dtseq} {(s3_d * fpd + fr) % fc} 1.5\n")
            mf.write("ENDPAL\n")
        mf.write("ENDSET\n")
    subprocess.check_call([ENC, "compile", mf_path])


# ---------------- 4. Patch Lobby 0.* and In-Game HUD Sets ----------------
def patch_lobby_and_huds(only_nations=None):
    # A. Append 334 (Egypt), 335 (Asian), 336 (Amazon), 337 (S3 Roman) 30x24 helmets to 0.*
    if only_nations is None:
        if not os.path.exists(f"{RAW_SPEC}/lobby_s3roman.raw"):
            subprocess.check_call([sys.executable, f"{BASE}/tools/gen_specialists.py"])
        mf0 = f"{SCRATCH}/patch_0.mf"
        with open(mf0, "w") as f:
            f.write(f"PATCH_GUI {S4_ORIG}/Gfx/0.gfx {S4_UNP}/Gfx/0 {MOD}/Gfx/0\n")
            f.write(f"APPEND_RAW {RAW_SPEC}/lobby_egypt.raw\n")
            f.write(f"APPEND_RAW {RAW_SPEC}/lobby_asian.raw\n")
            f.write(f"APPEND_RAW {RAW_SPEC}/lobby_amazon.raw\n")
            f.write(f"APPEND_RAW {RAW_SPEC}/lobby_s3roman.raw\n")
            f.write("ENDPATCH\n")
        subprocess.check_call([ENC, "patch_gui", mf0])

    # B. Patch HUD sets: hud_egyptian (from 9.* / GUISetRomans.DAT),
    #                    hud_asian    (from 39.* / GUISetTrojans.DAT),
    #                    hud_amazon   (from 29.* / GUISetMayas.DAT)
    d_txt = open(f"{S4_UNP}/Txt/s4_texts.dat0", "rb").read()
    pos = 4; strs = []
    while pos + 4 <= len(d_txt):
        n = struct.unpack_from("<I", d_txt, pos)[0]; pos += 4
        strs.append(d_txt[pos:pos + n].decode("cp1252", errors="replace")); pos += n

    # Map tooltip keyword -> S3 GUI icon index (verified from egypt_gui.png / amazon_gui.png!)
    # Each S3 building has 3 size variants in S3_x4 (small/med/large: stride 3, starting at 0; pick the medium crisp one!)
    S3_GUI_BLDG = {
        "egypt": {
            "Woodcutter": 1, "Sawmill": 4, "Forester": 7, "Lookout": 10, "Bakery": 13,
            "Grain Mill": 16, "Fisherman": 19, "Gold Smelter": 22, "Iron Smelter": 25,
            "Weapon": 28, "Toolsmith": 31, "Storage": 34, "Grain Farm": 37, "Waterworks": 40, "Waterworker": 40,
            "Stonecutter": 43, "Stone Mine": "RAW_STONEMINE", "Coal Mine": 46, "Iron Mine": 49,
            "Gold Mine": 52, "Sulfur Mine": "RAW_SULFURMINE", "Small Tower": 55, "Barracks": 58,
            "Large Tower": 61, "Castle": 64, "Large Residence": 67, "Medium Residence": 70,
            "Pig": 73, "Animal": 73, "Sheep": 73, "Slaughterhouse": 76, "Vineyard": 79,
            "Donkey Ranch": 82, "Harbor": 85, "Small Temple": 88, "Vehicle Hall": 91,
            "Ammunition": "RAW_AMMOMAKER", "Ammo": "RAW_AMMOMAKER", "Marketplace": 94, "Healer's": 97,
            "Large Temple": 100, "Small Residence": 103, "Shipyard": 109,
            "Hunter": "RAW_EGYPT_HUNTER",
        },
        "asian": {
            "Forester": 1, "Sawmill": 4, "Woodcutter": 7, "Lookout": 10, "Vehicle Hall": 13,
            "Arrow Factory": "RAW_AMMOMAKER", "Ammunition": "RAW_AMMOMAKER", "Shipyard": 16, "Grain Mill": 19,
            "Fisherman": 22, "Gold Smelter": 25, "Iron Smelter": 28, "Weapon": 31,
            "Toolsmith": 34, "Storage": 37, "Waterworks": 40, "Waterworker": 40, "Bakery": 43,
            "Stonecutter": 46, "Stone Mine": "RAW_STONEMINE", "Sulfur Mine": "RAW_SULFURMINE", "Gold Mine": 52,
            "Iron Mine": 55, "Small Tower": 58, "Goose": 61, "Pig": 61, "Animal": 61,
            "Large Tower": 64, "Castle": 67, "Grain Farm": 70, "Sunflower Farm": 73,
            "Small Residence": 76, "Medium Residence": 79, "Large Residence": 82,
            "Small Temple": 85, "Large Temple": 88, "Donkey Ranch": 91, "Healer's": 94,
            "Sunflower Oil": 97, "Oil Press": 97, "Marketplace": 100, "Hunter": 103,
            "Slaughterhouse": 106, "Coal Mine": 109, "Barracks": 112, "Harbor": 115,
        },
        "amazon": {
            "Forester": 1, "Bakery": 4, "Stonecutter": 7, "Stone Mine": "RAW_STONEMINE", "Lookout": 10,
            "Waterworks": 13, "Waterworker": 13, "Woodcutter": 16, "Grain Mill": 19, "Fisherman": 22,
            "Gold Smelter": 25, "Iron Smelter": 28, "Weapon": 31, "Toolsmith": 34,
            "Storage": 37, "Hunter": 40, "Coal Mine": 43, "Sawmill": 46,
            "Small Residence": 49, "Medium Residence": 52, "Large Residence": 55,
            "Grain Farm": 58, "Small Tower": 61, "Donkey Ranch": 64, "Large Tower": 67,
            "Castle": 70, "Goat": 73, "Pig": 73, "Animal": 73, "Slaughterhouse": 76,
            "Iron Mine": 79, "Gold Mine": 82, "Sulfur Mine": 85, "Gunpowder": 88,
            "Harbor": 91, "Healer's": 94, "Tequila": 97, "Small Temple": 100,
            "Barracks": 103, "Marketplace": 106, "Large Temple": 109, "Vehicle Hall": 112,
            "Shipyard": 115, "Agave": 118,
        },
        "s3roman": {
            "Woodcutter": 1, "Forester": 4, "Sawmill": 7, "Lookout": 10, "Slaughterhouse": 13,
            "Grain Mill": 16, "Fisherman": 19, "Gold Smelter": 22, "Iron Smelter": 25,
            "Weapon": 28, "Toolsmith": 31, "Storage": 34, "Waterworks": 37, "Waterworker": 37, "Bakery": 40,
            "Stonecutter": 43, "Stone Mine": "RAW_STONEMINE", "Coal Mine": 46, "Iron Mine": 49,
            "Gold Mine": 52, "Sulfur Mine": "RAW_SULFURMINE", "Small Tower": 55, "Shipyard": 58,
            "Large Tower": 61, "Castle": 64, "Grain Farm": 67, "Pig": 70, "Animal": 70,
            "Sheep": 70, "Small Residence": 73, "Medium Residence": 76, "Large Residence": 79,
            "Vineyard": 82, "Harbor": 85, "Donkey Ranch": 88, "Hunter": 91,
            "Barracks": 94, "Vehicle Hall": 97, "Marketplace": 100, "Small Temple": 103,
            "Large Temple": 106, "Healer's": 109, "Ammunition": "RAW_AMMOMAKER", "Ammo": "RAW_AMMOMAKER",
        },
    }

    # S4-templated unit portrait icons (30x47) rendered directly from restyled S4 templates!
    S4_HUD_UNIT_TPL = {
        "egypt": [
            ("Medic Level 3", 20, 262, "egypt_med3"),
            ("Medic Level 2", 20, 258, "egypt_med2"),
            ("Medic",         20, 254, "egypt_med1"),
            ("Hunter",        22,  91, "egypt"),
            ("Gardener",      20, 308, "egypt"),
            ("Saboteur",      20, 290, "egypt_sa"),
            ("Ammo Maker",    20, 174, "egypt"),
        ],
        "asian": [
            ("Level 3 Backpack Catapultist", 24, 347, "asian_bcl3"),
            ("Level 2 Backpack Catapultist", 24, 344, "asian_bcl2"),
            ("Backpack Catapultist",         24, 341, "asian_bcl1"),
            ("Hunter",                       20,  91, "asian"),
            ("Gardener",                     20, 308, "asian_ga"),
            ("Saboteur",                     20, 290, "asian_sa"),
            ("Ammo Maker",                   24, 174, "asian"),
        ],
        "amazon": [
            ("Blowgun Warrior Level 3", 22, 281, "amazon_bgw3"),
            ("Blowgun Warrior Level 2", 22, 278, "amazon_bgw2"),
            ("Blowgun Warrior",         22, 275, "amazon_bgw1"),
            ("Hunter",                  24,  91, "amazon"),
            ("Gardener",                20, 308, "amazon"),
            ("Saboteur",                20, 290, "amazon"),
            ("Gunpowder Maker",        -41,  67, "RAW_AMZ_ALCHEMIST"),
        ],
        "s3roman": [
            ("Medic Level 3", 20, 262, "roman_med3"),
            ("Medic Level 2", 20, 258, "roman_med2"),
            ("Medic",         20, 254, "roman_med1"),
            ("Hunter",        20,  91, "roman"),
            ("Gardener",      20, 308, "roman"),
            ("Saboteur",      20, 290, "roman"),
            ("Ammo Maker",    20, 174, "roman"),
        ],
    }

    hud_specs = [
        ("egypt",   "9",  "GUISetRomans.DAT",  f"{S3_GFX}/Siedler3_24.f8007e01f.dat"),
        ("asian",   "39", "GUISetTrojans.DAT", f"{S3_GFX}/Siedler3_34.f8007e01f.dat"),
        ("amazon",  "29", "GUISetMayas.DAT",   f"{S3_GFX}/Siedler3_44.f8007e01f.dat"),
        ("s3roman", "9",  "GUISetRomans.DAT",  f"{S3_GFX}/Siedler3_14.f8007e01f.dat"),
    ]
    if only_nations is not None:
        hud_specs = [h for h in hud_specs if h[0] in only_nations]
    for nation, base_slot, guiset_fn, s3_gui_dat in hud_specs:
        bldg_nat = "roman" if nation == "s3roman" else nation
        b = open(f"{S4_UNP}/Menu/{guiset_fn}", "rb").read()
        ndlg = struct.unpack_from("<I", b, 4)[0]
        offs = struct.unpack_from(f"<{ndlg}I", b, 16)
        g_orig = open(f"{S4_ORIG}/Gfx/{base_slot}.gfx", "rb").read()
        gil_orig = r32_table(f"{S4_UNP}/Gfx/{base_slot}.gil")

        replaced = {}  # pic_id -> line
        for di, doff in enumerate(offs):
            if doff == 0 or doff + 14 > len(b):
                continue
            nc = struct.unpack_from("<H", b, doff + 12)[0]
            for k in range(nc):
                c = doff + 14 + k * 36
                if c + 36 > len(b):
                    break
                pic = struct.unpack_from("<H", b, c + 10)[0]
                pic2 = struct.unpack_from("<H", b, c + 16)[0]
                tip = struct.unpack_from("<H", b, c + 22)[0]
                txt = strs[tip] if tip < len(strs) else ""
                if not txt:
                    continue

                # Building buttons (dialogs 9..13 in S4!) -> S3 building icons!
                if 9 <= di <= 13:
                    for kw, s3_idx in S3_GUI_BLDG[nation].items():
                        if kw in txt:
                            for pid in (pic, pic2):
                                if 0 < pid < len(gil_orig) and pid not in replaced:
                                    w, h = struct.unpack_from("<HH", g_orig, gil_orig[pid])
                                    if s3_idx == "RAW_EGYPT_HUNTER":
                                        icon_p = generate_egypt_hunter_raws(icon_wh=(w, h))
                                        replaced[pid] = f"REPLACE_RAW {pid} {icon_p}\n"
                                    elif s3_idx in ("RAW_STONEMINE", "RAW_SULFURMINE", "RAW_AMMOMAKER"):
                                        kind = s3_idx[4:].lower()
                                        icon_p = generate_s4_only_building_raws(bldg_nat, kind, icon_wh=(w, h))
                                        replaced[pid] = f"REPLACE_RAW {pid} {icon_p}\n"
                                    else:
                                        replaced[pid] = f"REPLACE_S3 {pid} {s3_gui_dat} {s3_idx} {w} {h}\n"
                            break
                    continue

                # S4-only unit portrait buttons (30x47: guard w>=24, h>=36 so 6x41 bars & 32x32 goods stay intact!)
                for kw, tslot, tjil, tstyle in S4_HUD_UNIT_TPL[nation]:
                    if kw in txt:
                        for pid in (pic, pic2):
                            if 0 < pid < len(gil_orig) and pid not in replaced:
                                w, h = struct.unpack_from("<HH", g_orig, gil_orig[pid])
                                if w >= 24 and h >= 36:
                                    if tstyle == "RAW_AMZ_ALCHEMIST":
                                        # Render authentic S3 Amazon Alchemist (Siedler3_41 w_seqs[67]) into (w, h)
                                        d41 = s3_dat.S3Dat(f"{S3_GFX}/Siedler3_41.f8007e01f.dat")
                                        nt41 = d41.num_sequences("torso")
                                        t41_off = d41.num_sequences("body") - nt41
                                        w41 = [i for i in range(t41_off, d41.num_sequences("body"))
                                               if d41.sequence_frame_count("body", i) in (72, 78)]
                                        bseq = w41[tjil]
                                        tseq = bseq - t41_off
                                        fc41 = d41.sequence_frame_count("body", bseq)
                                        fr41 = s3_walk_frame(fc41, (2 + 4) % 6, 0)
                                        bf = d41.decode_frame("body", bseq, fr41)
                                        tf = d41.decode_frame("torso", tseq, fr41)
                                        frames = [x for x in (bf, tf) if x is not None]
                                        mx0 = min(x.ox for x in frames); my0 = min(x.oy for x in frames)
                                        mx1 = max(x.ox + x.w for x in frames); my1 = max(x.oy + x.h for x in frames)
                                        cw, ch = mx1 - mx0, my1 - my0
                                        cpx = bytearray(cw * ch * 4)
                                        for fobj, is_t in ((bf, False), (tf, True)):
                                            if not fobj: continue
                                            fx0, fy0 = fobj.ox - mx0, fobj.oy - my0
                                            for yy in range(fobj.h):
                                                for xx in range(fobj.w):
                                                    v = fobj.pixels[yy * fobj.w + xx]
                                                    if v is None: continue
                                                    rr, gg, bb = s3_dat.rgb565_to_rgb888(v)
                                                    if is_t:
                                                        t = ((rr * 3 + gg * 6 + bb) / 10.0) / 255.0
                                                        k = 0.22 + min(1.0, t * 1.1) * 0.78
                                                        rr, gg, bb = int(228 * k), int(48 * k), int(36 * k)
                                                    di = ((fy0 + yy) * cw + (fx0 + xx)) * 4
                                                    cpx[di] = 2; cpx[di + 1] = rr; cpx[di + 2] = gg; cpx[di + 3] = bb
                                        icon_p = _crop_raw_icon(cw, ch, cpx, w, h, f"{RAW_SPEC}/icon_amazon_alchemist_{w}x{h}.raw")
                                        replaced[pid] = f"REPLACE_RAW {pid} {icon_p}\n"
                                    else:
                                        replaced[pid] = (
                                            f"REPLACE_S4_TPL {pid} {s4_gfx_path(f'{tslot}.gfx')} "
                                            f"{s4_idx_prefix(tslot)} {tjil} 2 0 {tstyle} {w} {h}\n"
                                        )
                        break

        mf_p = f"{SCRATCH}/patch_hud_{nation}.mf"
        with open(mf_p, "w") as f:
            f.write(f"PATCH_GUI {S4_ORIG}/Gfx/{base_slot}.gfx {S4_UNP}/Gfx/{base_slot} {MOD}/Gfx/hud_{nation}\n")
            for pid in sorted(replaced):
                f.write(replaced[pid])
            f.write("ENDPATCH\n")
        subprocess.check_call([ENC, "patch_gui", mf_p])


# ---------------- 5. Convert S3 OGG Music -> S4 MP3s ----------------
# Exact GOG Settlers III Ultimate MUSIC/Track02..Track14.ogg mapping, verified against:
#   - S3.EXE Gold CD1 (0x730b30), Gold CD2 (0x730b60), and QotA AMZ (0x730af0) tables
#   - Official Haiko Ruttmann Settlers III OST track durations
#   - Direct audio inspection of all 13 tracks
def convert_music(force=False):
    os.makedirs(f"{MOD}/Snd", exist_ok=True)
    stamp = f"{MOD}/Snd/.s3_music_v2"
    if not os.path.exists(stamp):
        force = True
    tracks = {
        "s3_roman_01.mp3":  "Track02.ogg",  # 2:03 Roman 1 (epic brass/horns/timpani)
        "s3_roman_02.mp3":  "Track03.ogg",  # 2:05 Roman 2 (low brass + bassoon/strings)
        "s3_roman_03.mp3":  "Track12.ogg",  # 2:26 Roman 3 (harp + playful bassoon march)
        "s3_asian_01.mp3":  "Track04.ogg",  # 2:02 Asian 1 (shakuhachi flute + koto + taiko)
        "s3_asian_02.mp3":  "Track05.ogg",  # 2:06 Asian 2 (pentatonic bamboo flute + chimes)
        "s3_asian_03.mp3":  "Track13.ogg",  # 1:44 Asian 3 (fast bamboo flute + taiko/shamisen)
        "s3_egypt_01.mp3":  "Track06.ogg",  # 1:56 Egyptian 1 (mystical pads + reed + choir)
        "s3_egypt_02.mp3":  "Track07.ogg",  # 2:36 Egyptian 2 (marimba/bassoon + desert reed)
        "s3_egypt_03.mp3":  "Track14.ogg",  # 3:10 Egyptian 3 (iconic zurna + darbuka)
        "s3_amazon_01.mp3": "Track08.ogg",  # 2:14 Amazon 1 (pastoral oboe/horn/strings)
        "s3_amazon_02.mp3": "Track09.ogg",  # 2:14 Amazon 2 (snare drum + brass/flute march)
        "s3_amazon_03.mp3": "Track10.ogg",  # 2:04 Amazon 3 (panpipe/flute + strings fanfare)
        "s3_amazon_04.mp3": "Track11.ogg",  # 3:04 Amazon 4 (QotA Celtic fiddle jig + guitar)
    }
    for out_name, src_name in tracks.items():
        dst = f"{MOD}/Snd/{out_name}"
        if not force and os.path.exists(dst) and os.path.getsize(dst) > 10000:
            continue
        src = f"{S3_MUS}/{src_name}"
        subprocess.check_call(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-codec:a", "libmp3lame", "-b:a", "128k", dst]
        )
    open(stamp, "w").write("v2\n")
    print(f"Converted {len(tracks)} S3 music tracks to {MOD}/Snd/")


# ---------------- 6. Generate S4 XMLs, Configs, StartResources.txt, & s4_texts.dat0 ----------------
# Authentic S3 Wood/Stone building cost flavor:
#   Egyptians: stone-heavy (stone +1..+2, boards -1 where >= 2)
#   Asians:    wood-heavy  (boards +1..+2, stone -1 where >= 2)
#   Amazons:   balanced    (authentic S3 Amazon balance)
def adjust_building_costs(race_xml, nation):
    def repl_bldg(m):
        blk = m.group(0)
        ms = re.search(r"<stone>(\d+)</stone>", blk)
        mb = re.search(r"<boards>(\d+)</boards>", blk)
        if not ms or not mb:
            return blk
        st, bd = int(ms.group(1)), int(mb.group(1))
        if st + bd == 0:
            return blk
        if nation == "egypt":
            if bd >= 2:
                st += 1; bd -= 1
            elif st >= 1:
                st += 1
        elif nation == "asian":
            if st >= 2:
                bd += 1; st -= 1
            elif bd >= 1:
                bd += 1
        # amazon keeps balanced S3 ratio
        blk = re.sub(r"<stone>\d+</stone>", f"<stone>{st}</stone>", blk, count=1)
        blk = re.sub(r"<boards>\d+</boards>", f"<boards>{bd}</boards>", blk, count=1)
        return blk
    return re.sub(r"<building\b.*?</building>", repl_bldg, race_xml, flags=re.S)


# Visually verified soldier standing slots & miniflag positions for all 12 S3 military buildings
# (at 1.45x building scale, aligned behind S3 frame-2 _FRONTWALL battlements & arched windows).
# Preserves exact S4 garrison counts: Small Tower (2 top + 1 inside), Big Tower (3+3), Castle (5+4).
S3_MILITARY_SLOTS = {
    "roman": {
        "BUILDING_GUARDTOWERSMALL": (
            (10, -135),
            [(4, -84, 2, True), (-10, 2, 2, False), (22, -96, 1, True)],
        ),
        "BUILDING_GUARDTOWERBIG": (
            (4, -175),
            [(2, -124, 2, True), (2, -48, 2, False), (-26, -78, 2, True),
             (22, -4, 1, False), (54, -22, 1, False), (36, -78, 1, True)],
        ),
        "BUILDING_CASTLE": (
            (4, -195),
            [(2, -142, 2, True), (-102, -24, 2, False), (-92, -88, 2, True),
             (-22, 24, 2, False), (-4, -30, 2, True), (18, 22, 1, False),
             (-46, -56, 2, True), (78, -2, 1, False), (18, -148, 1, True)],
        ),
    },
    "egypt": {
        "BUILDING_GUARDTOWERSMALL": (
            (10, -145),
            [(6, -84, 2, True), (-10, -4, 2, False), (24, -96, 1, True)],
        ),
        "BUILDING_GUARDTOWERBIG": (
            (2, -165),
            [(2, -120, 2, True), (2, -42, 2, False), (-44, -62, 2, True),
             (24, 6, 1, False), (50, -10, 1, False), (48, -62, 1, True)],
        ),
        "BUILDING_CASTLE": (
            (-78, -110),
            [(-74, -68, 2, True), (-42, 16, 2, False), (36, -82, 2, True),
             (-10, 32, 2, False), (68, -68, 1, True), (-76, -2, 2, False),
             (94, -54, 1, True), (26, -34, 2, False), (70, 14, 1, True)],
        ),
    },
    "asian": {
        "BUILDING_GUARDTOWERSMALL": (
            (10, -148),
            [(6, -98, 2, True), (-16, -12, 2, False), (22, -108, 1, True)],
        ),
        "BUILDING_GUARDTOWERBIG": (
            (26, -212),
            [(24, -162, 2, True), (14, -50, 2, False), (-14, -64, 2, True),
             (-14, -12, 2, False), (34, -14, 1, False), (42, -66, 1, True)],
        ),
        "BUILDING_CASTLE": (
            (-2, -242),
            [(-94, -76, 2, True), (-96, -12, 2, False), (10, -12, 2, True),
             (-6, 48, 2, False), (100, -84, 1, True), (98, -18, 1, False),
             (114, -72, 1, True), (-48, -32, 2, False), (-78, -86, 2, True)],
        ),
    },
    "amazon": {
        "BUILDING_GUARDTOWERSMALL": (
            (2, -142),
            [(-4, -92, 2, True), (-6, -10, 2, False), (16, -98, 1, True)],
        ),
        "BUILDING_GUARDTOWERBIG": (
            (-2, -190),
            [(-2, -142, 2, True), (4, -74, 2, False), (-28, -86, 2, True),
             (-24, -2, 2, False), (28, -2, 1, False), (34, -86, 1, True)],
        ),
        "BUILDING_CASTLE": (
            (48, -162),
            [(-80, -94, 2, True), (-86, -26, 2, False), (34, -108, 2, True),
             (22, 62, 2, False), (64, -98, 1, True), (52, 60, 1, False),
             (82, -82, 1, True), (-36, -24, 2, False), (38, 2, 2, True)],
        ),
    },
}


def patch_military_building_xml(race_xml, nation):
    """Update <miniflag> and <settler> slots for S3 military towers & castles."""
    specs = S3_MILITARY_SLOTS[nation]
    def repl_bldg(m):
        blk = m.group(0)
        mid = re.search(r'<building[^>]*id="([^"]+)"', blk)
        if not mid or mid.group(1) not in specs:
            return blk
        (fx, fy), slots = specs[mid.group(1)]
        blk = re.sub(
            r"<miniflag>.*?</miniflag>",
            f"<miniflag>\n        <xOffset>{fx}</xOffset>\n        <yOffset>{fy}</yOffset>\n      </miniflag>",
            blk, count=1, flags=re.S,
        )
        slot_iter = iter(slots)
        def repl_settler(sm):
            sx, sy, sdir, is_top = next(slot_iter)
            top_s = "true" if is_top else "false"
            return (
                f"<settler>\n        <xOffset>{sx}</xOffset>\n        <yOffset>{sy}</yOffset>"
                f"\n        <direction>{sdir}</direction>\n        <top>{top_s}</top>\n      </settler>"
            )
        blk = re.sub(r"<settler>.*?</settler>", repl_settler, blk, flags=re.S)
        return blk
    return re.sub(r"<building\b.*?</building>", repl_bldg, race_xml, flags=re.S)


def extract_race_block(xml_text, race_id):
    pat = re.compile(r'<race\s+id\s*=\s*"' + re.escape(race_id) + r'".*?</race>', re.S)
    m = pat.search(xml_text)
    if not m:
        raise ValueError(f"Could not find {race_id} block")
    return m.group(0)


def generate_configs_and_xmls():
    for sub in ("GameData", "Config", "Script/Internal", "Txt"):
        os.makedirs(f"{MOD}/{sub}", exist_ok=True)

    # 1. GameData/buildingInfo.xml
    bi = open(f"{S4_UNP}/GameData/buildingInfo.xml", "r", encoding="latin1").read()
    b_rom = extract_race_block(bi, "RACE_ROMAN")
    b_tro = extract_race_block(bi, "RACE_TROJAN")
    b_may = extract_race_block(bi, "RACE_MAYA")
    b_eg = patch_military_building_xml(adjust_building_costs(b_rom.replace("RACE_ROMAN", "RACE_EGYPTIAN", 1), "egypt"), "egypt")
    b_as = patch_military_building_xml(adjust_building_costs(b_tro.replace("RACE_TROJAN", "RACE_ASIAN", 1), "asian"), "asian")
    b_am = patch_military_building_xml(adjust_building_costs(b_may.replace("RACE_MAYA", "RACE_AMAZON", 1), "amazon"), "amazon")
    b_s3r = patch_military_building_xml(b_rom.replace("RACE_ROMAN", "RACE_S3ROMAN", 1), "roman")
    bi_out = bi.replace("</buildinglist>", f"\n{b_eg}\n{b_as}\n{b_am}\n{b_s3r}\n</buildinglist>")
    open(f"{MOD}/GameData/buildingInfo.xml", "w", encoding="latin1").write(bi_out)

    # 2. GameData/SettlerValues.xml
    sv = open(f"{S4_UNP}/GameData/SettlerValues.xml", "r", encoding="latin1").read()
    # RACE_ROMAN has full base defaults (which engine copies to all races 1..8),
    # while RACE_TROJAN / RACE_MAYA have specialist overrides.
    s_rom = extract_race_block(sv, "RACE_ROMAN")
    s_tro = extract_race_block(sv, "RACE_TROJAN")
    s_may = extract_race_block(sv, "RACE_MAYA")
    s_eg = s_rom.replace("RACE_ROMAN", "RACE_EGYPTIAN", 1)
    s_as = s_tro.replace("RACE_TROJAN", "RACE_ASIAN", 1)
    s_am = s_may.replace("RACE_MAYA", "RACE_AMAZON", 1)
    s_s3r = s_rom.replace("RACE_ROMAN", "RACE_S3ROMAN", 1)
    sv_out = sv.replace("</settlerlist>", f"\n{s_eg}\n{s_as}\n{s_am}\n{s_s3r}\n</settlerlist>")
    open(f"{MOD}/GameData/SettlerValues.xml", "w", encoding="latin1").write(sv_out)

    # 3. GameData/jobInfo.xml
    ji = open(f"{S4_UNP}/GameData/jobInfo.xml", "r", encoding="latin1").read()
    j_rom = extract_race_block(ji, "RACE_ROMAN")
    j_tro = extract_race_block(ji, "RACE_TROJAN")
    j_may = extract_race_block(ji, "RACE_MAYA")
    j_eg = j_rom.replace("RACE_ROMAN", "RACE_EGYPTIAN", 1)
    j_as = j_tro.replace("RACE_TROJAN", "RACE_ASIAN", 1)
    j_am = j_may.replace("RACE_MAYA", "RACE_AMAZON", 1)
    j_s3r = j_rom.replace("RACE_ROMAN", "RACE_S3ROMAN", 1)
    ji_out = ji.replace("</joblist>", f"\n{j_eg}\n{j_as}\n{j_am}\n{j_s3r}\n</joblist>")
    open(f"{MOD}/GameData/jobInfo.xml", "w", encoding="latin1").write(ji_out)

    # 4. GameData/VehicleInfo.xml
    vi = open(f"{S4_UNP}/GameData/VehicleInfo.xml", "r", encoding="latin1").read()
    v_rom = extract_race_block(vi, "RACE_ROMAN")
    v_tro = extract_race_block(vi, "RACE_TROJAN")
    v_may = extract_race_block(vi, "RACE_MAYA")
    v_eg = v_rom.replace("RACE_ROMAN", "RACE_EGYPTIAN", 1)
    v_as = v_tro.replace("RACE_TROJAN", "RACE_ASIAN", 1)
    v_am = v_may.replace("RACE_MAYA", "RACE_AMAZON", 1)
    v_s3r = v_rom.replace("RACE_ROMAN", "RACE_S3ROMAN", 1)
    vi_out = vi.replace("</VehicleList>", f"\n{v_eg}\n{v_as}\n{v_am}\n{v_s3r}\n</VehicleList>")
    if "</VehicleList>" not in vi:
        vi_out = re.sub(r"</vehiclelist>", f"\n{v_eg}\n{v_as}\n{v_am}\n{v_s3r}\n</vehiclelist>", vi, flags=re.I)
    open(f"{MOD}/GameData/VehicleInfo.xml", "w", encoding="latin1").write(vi_out)

    # 5. Config/SoundTracks.cfg (with CRLF)
    st = open(f"{S4_UNP}/Config/SoundTracks.cfg", "r", encoding="latin1").read()
    extra_st = """
;-------------------------------------------------------------------------------
;---Roman soundtracks (Settlers III Campaigns)---
;-------------------------------------------------------------------------------
[S3ROMANSOUNDTRACKS_SETTLE]
{
	S3ROMAN0 = "snd/s3_roman_01.mp3"
	S3ROMAN1 = "snd/s3_roman_02.mp3"
	S3ROMAN2 = "snd/s3_roman_03.mp3"
}
[S3ROMANSOUNDTRACKS_SETTLE_FADETIME]
{
	S3ROMAN0 = 2500
	S3ROMAN1 = 2500
	S3ROMAN2 = 2500
}
[S3ROMANSOUNDTRACKS_FIGHT]
{
	S3ROMAN0 = "snd/s3_roman_01.mp3"
	S3ROMAN1 = "snd/s3_roman_02.mp3"
}
[S3ROMANSOUNDTRACKS_FIGHT_FADETIME]
{
	S3ROMAN0 = 2500
	S3ROMAN1 = 2500
}
[S3ROMANSOUNDTRACKS_SEA]
{
	S3ROMAN0 = "snd/s3_roman_03.mp3"
	S3ROMAN1 = "snd/s3_roman_02.mp3"
}
[S3ROMANSOUNDTRACKS_SEA_FADETIME]
{
	S3ROMAN0 = 2500
	S3ROMAN1 = 2500
}
[S3ROMANSOUNDTRACKS_DARK]
{
	S3ROMAN0 = "snd/dark_tribe_01.mp3"
	S3ROMAN1 = "snd/dark_tribe_02.mp3"
}
[S3ROMANSOUNDTRACKS_DARK_FADETIME]
{
	S3ROMAN0 = 2500
	S3ROMAN1 = 2500
}

;-------------------------------------------------------------------------------
;---Egyptian soundtracks (Settlers III)---
;-------------------------------------------------------------------------------
[EGYPTIANSOUNDTRACKS_SETTLE]
{
	EGYPTIAN0 = "snd/s3_egypt_01.mp3"
	EGYPTIAN1 = "snd/s3_egypt_02.mp3"
	EGYPTIAN2 = "snd/s3_egypt_03.mp3"
}
[EGYPTIANSOUNDTRACKS_SETTLE_FADETIME]
{
	EGYPTIAN0 = 2500
	EGYPTIAN1 = 2500
	EGYPTIAN2 = 2500
}
[EGYPTIANSOUNDTRACKS_FIGHT]
{
	EGYPTIAN0 = "snd/s3_egypt_03.mp3"
	EGYPTIAN1 = "snd/s3_egypt_01.mp3"
}
[EGYPTIANSOUNDTRACKS_FIGHT_FADETIME]
{
	EGYPTIAN0 = 2500
	EGYPTIAN1 = 2500
}
[EGYPTIANSOUNDTRACKS_SEA]
{
	EGYPTIAN0 = "snd/s3_egypt_02.mp3"
	EGYPTIAN1 = "snd/s3_egypt_03.mp3"
}
[EGYPTIANSOUNDTRACKS_SEA_FADETIME]
{
	EGYPTIAN0 = 2500
	EGYPTIAN1 = 2500
}
[EGYPTIANSOUNDTRACKS_DARK]
{
	EGYPTIAN0 = "snd/dark_tribe_01.mp3"
	EGYPTIAN1 = "snd/dark_tribe_02.mp3"
}
[EGYPTIANSOUNDTRACKS_DARK_FADETIME]
{
	EGYPTIAN0 = 2500
	EGYPTIAN1 = 2500
}

;-------------------------------------------------------------------------------
;---Asian soundtracks (Settlers III)---
;-------------------------------------------------------------------------------
[ASIANSOUNDTRACKS_SETTLE]
{
	ASIAN0 = "snd/s3_asian_01.mp3"
	ASIAN1 = "snd/s3_asian_02.mp3"
	ASIAN2 = "snd/s3_asian_03.mp3"
}
[ASIANSOUNDTRACKS_SETTLE_FADETIME]
{
	ASIAN0 = 2500
	ASIAN1 = 2500
	ASIAN2 = 2500
}
[ASIANSOUNDTRACKS_FIGHT]
{
	ASIAN0 = "snd/s3_asian_03.mp3"
	ASIAN1 = "snd/s3_asian_01.mp3"
}
[ASIANSOUNDTRACKS_FIGHT_FADETIME]
{
	ASIAN0 = 2500
	ASIAN1 = 2500
}
[ASIANSOUNDTRACKS_SEA]
{
	ASIAN0 = "snd/s3_asian_02.mp3"
	ASIAN1 = "snd/s3_asian_01.mp3"
}
[ASIANSOUNDTRACKS_SEA_FADETIME]
{
	ASIAN0 = 2500
	ASIAN1 = 2500
}
[ASIANSOUNDTRACKS_DARK]
{
	ASIAN0 = "snd/dark_tribe_01.mp3"
	ASIAN1 = "snd/dark_tribe_02.mp3"
}
[ASIANSOUNDTRACKS_DARK_FADETIME]
{
	ASIAN0 = 2500
	ASIAN1 = 2500
}

;-------------------------------------------------------------------------------
;---Amazon soundtracks (Settlers III)---
;-------------------------------------------------------------------------------
[AMAZONSOUNDTRACKS_SETTLE]
{
	AMAZON0 = "snd/s3_amazon_01.mp3"
	AMAZON1 = "snd/s3_amazon_02.mp3"
	AMAZON2 = "snd/s3_amazon_03.mp3"
	AMAZON3 = "snd/s3_amazon_04.mp3"
}
[AMAZONSOUNDTRACKS_SETTLE_FADETIME]
{
	AMAZON0 = 2500
	AMAZON1 = 2500
	AMAZON2 = 2500
	AMAZON3 = 2500
}
[AMAZONSOUNDTRACKS_FIGHT]
{
	AMAZON0 = "snd/s3_amazon_02.mp3"
	AMAZON1 = "snd/s3_amazon_04.mp3"
}
[AMAZONSOUNDTRACKS_FIGHT_FADETIME]
{
	AMAZON0 = 2500
	AMAZON1 = 2500
}
[AMAZONSOUNDTRACKS_SEA]
{
	AMAZON0 = "snd/s3_amazon_03.mp3"
	AMAZON1 = "snd/s3_amazon_01.mp3"
}
[AMAZONSOUNDTRACKS_SEA_FADETIME]
{
	AMAZON0 = 2500
	AMAZON1 = 2500
}
[AMAZONSOUNDTRACKS_DARK]
{
	AMAZON0 = "snd/dark_tribe_01.mp3"
	AMAZON1 = "snd/dark_tribe_02.mp3"
}
[AMAZONSOUNDTRACKS_DARK_FADETIME]
{
	AMAZON0 = 2500
	AMAZON1 = 2500
}
"""
    open(f"{MOD}/Config/SoundTracks.cfg", "wb").write((st + extra_st).replace("\r\n", "\n").replace("\n", "\r\n").encode("latin1"))

    # 6. Script/Internal/StartResources.txt (add == 5 Egyptians stone-heavy, == 6 Asians wood-heavy, == 7 Amazons balanced!)
    sr = open(f"{S4_UNP}/Script/Internal/StartResources.txt", "r", encoding="latin1").read()
    # Replace each Trojan (== 4) block by keeping == 4 and adding == 5 (Maya/stone-heavy), == 6 (Viking/wood-heavy), == 7 (Roman/balanced)!
    def add_s3_starts(fn_name, text):
        # Extract the Roman (==0), Viking (==1), Maya (==2) blocks inside this function
        fn_start = text.index(f"function {fn_name}")
        fn_end = text.find("\nfunction ", fn_start + 10)
        if fn_end == -1:
            fn_end = len(text)
        body = text[fn_start:fn_end]
        def grab(r):
            m = re.search(rf"(\tif Game\.PlayerRace\(_Player\) == {r} then.*?\n\tend)", body, re.S)
            return m.group(1) if m else ""
        eg_blk = "\n\t--// Create Egyptians (stone-heavy)\n" + grab(2).replace("== 2 then", "== 5 then", 1)
        as_blk = "\n\t--// Create Asians (wood-heavy)\n" + grab(1).replace("== 1 then", "== 6 then", 1)
        am_blk = "\n\t--// Create Amazons (balanced)\n" + grab(0).replace("== 0 then", "== 7 then", 1)
        s3r_blk = "\n\t--// Create Settlers III Romans (balanced)\n" + grab(0).replace("== 0 then", "== 8 then", 1)
        ins_pos = body.find("--//Create AI stuff")
        if ins_pos == -1:
            ins_pos = body.find("-- Create AI stuff")
        new_body = body[:ins_pos] + eg_blk + "\n" + as_blk + "\n" + am_blk + "\n" + s3r_blk + "\n\n    " + body[ins_pos:]
        return text[:fn_start] + new_body + text[fn_end:]

    for fn_name in ("CreateStartResourcesFew", "CreateStartResourcesMedium", "CreateStartResourcesMany"):
        sr = add_s3_starts(fn_name, sr)
    open(f"{MOD}/Script/Internal/StartResources.txt", "wb").write(sr.replace("\r\n", "\n").replace("\n", "\r\n").encode("latin1"))

    # Note: vanilla CStringEngine strictly asserts 3836 strings in Txt/s4_texts.dat*,
    # so we intentionally leave Txt/ untouched and supply race names via MOD_REPLACE(004f3100).
    print("Generated all S4 XMLs, Configs, and StartResources.txt!")


def main():
    os.makedirs(f"{MOD}/Gfx", exist_ok=True)
    ensure_s4_unpacked()
    only = set(sys.argv[1:])
    run_all = not only

    # Verify custom specialists exist
    if not os.path.exists(f"{RAW_SPEC}/lobby_egypt.raw"):
        subprocess.check_call([sys.executable, f"{BASE}/tools/gen_specialists.py"])

    if run_all or "--buildings" in only or "--s3roman" in only:
        if "--s3roman" not in only:
            print("\n=== [1/5] Compiling S3 Buildings (15, 16, 17, bldg_s3roman) ===")
            compile_buildings(15, "egypt", f"{S3_GFX}/Siedler3_23.f8007e01f.dat", EGYPT_BLDG_MAP, 15000)
            compile_buildings(16, "asian", f"{S3_GFX}/Siedler3_33.f8007e01f.dat", ASIAN_BLDG_MAP, 16000)
            compile_buildings(17, "amazon", f"{S3_GFX}/Siedler3_43.f8007e01f.dat", AMAZON_BLDG_MAP, 17000)
        else:
            print("\n=== Compiling S3 Roman Buildings (bldg_s3roman) ===")
        compile_buildings(10, "roman", f"{S3_GFX}/Siedler3_13.f8007e01f.dat", ROMAN_BLDG_MAP, 18000,
                          out_name="bldg_s3roman", ref_slot=10)

    if run_all or "--settlers" in only or "--s3roman" in only:
        if "--s3roman" not in only:
            print("\n=== [2/5] Compiling S3 Settlers + Custom Specialists (25, 26, 27, sett_s3roman) ===")
            compile_settlers(25, "egypt",
                             f"{S3_GFX}/Siedler3_20.f8007e01f.dat",
                             f"{S3_GFX}/Siedler3_21.f8007e01f.dat",
                             f"{S3_GFX}/Siedler3_22.f8007e01f.dat", 25000)
            compile_settlers(26, "asian",
                             f"{S3_GFX}/Siedler3_30.f8007e01f.dat",
                             f"{S3_GFX}/Siedler3_31.f8007e01f.dat",
                             f"{S3_GFX}/Siedler3_32.f8007e01f.dat", 26000)
            compile_settlers(27, "amazon",
                             f"{S3_GFX}/Siedler3_40.f8007e01f.dat",
                             f"{S3_GFX}/Siedler3_41.f8007e01f.dat",
                             f"{S3_GFX}/siedler3_42.f8007e01f.dat", 27000)
        else:
            print("\n=== Compiling S3 Roman Settlers (sett_s3roman) ===")
        compile_settlers(20, "roman",
                         f"{S3_GFX}/Siedler3_10.f8007e01f.dat",
                         f"{S3_GFX}/Siedler3_11.f8007e01f.dat",
                         f"{S3_GFX}/Siedler3_12.f8007e01f.dat", 28000,
                         out_name="sett_s3roman", ref_slot=20)

    if run_all or "--vehicles" in only or "--s3roman" in only:
        if "--s3roman" not in only:
            print("\n=== [3/5] Compiling S3 Vehicles & Ships (33, 38, veh_amazon, veh_s3roman) ===")
            compile_vehicles(33, "egypt", 47000)
            compile_vehicles(38, "asian", 48000)
            compile_vehicles(35, "amazon", 49000, out_name="veh_amazon")
        else:
            print("\n=== Compiling S3 Roman Vehicles & Ships (veh_s3roman) ===")
        compile_vehicles(30, "roman", 50000, out_name="veh_s3roman", ref_slot=30)

    if run_all or "--hud" in only or "--s3roman" in only:
        if "--s3roman" not in only:
            print("\n=== [4/5] Patching Lobby Helmets (0.*) & HUD Icons (hud_egypt/asian/amazon/s3roman) ===")
            patch_lobby_and_huds()
        else:
            print("\n=== Patching S3 Roman HUD Icons (hud_s3roman) ===")
            patch_lobby_and_huds(only_nations={"s3roman"})

    if run_all or "--music" in only:
        print("\n=== Converting S3 Music (all 13 tracks) ===")
        convert_music(force="--music" in only)

    if run_all or "--configs" in only:
        print("\n=== [5/5] Converting S3 Music & Generating S4 XMLs/Configs ===")
        if "--music" not in only:
            convert_music()
        generate_configs_and_xmls()
    print("\nALL REQUESTED S3 NATION ASSETS READY IN", MOD)


if __name__ == "__main__":
    main()
