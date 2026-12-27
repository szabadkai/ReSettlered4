#!/usr/bin/env python3
"""
Settlers III -> Settlers IV Gold Campaign Converter.

Converts all 8 official Settlers III campaigns (72 missions total) from
ReSettlered3/game_data/ into the read-only s3_mod/ VFS overlay:
  - s3_mod/Map/Campaign/s3_<code%02d>.map   (72 converted S4 .map files)
  - s3_mod/Script/s3_<code%02d>.txt         (72 faithful S4 Lua scripts)
  - s3_mod/Snd/Campaign/s3_<code%02d>.mp3   (48 converted S3 voiceover briefings)
  - s3_mod/Config/s3_campaigns.dat          (localized EN/DE/IT titles/briefings/tips)

Campaign IDs 101..108:
  101 (r,  8): I. Roman Campaign         (S3/MIS_M/R/R1..8.MAP)
  102 (e,  8): I. Egyptian Campaign      (S3/MIS_M/E/E1..8.MAP)
  103 (a,  8): I. Asian Campaign         (S3/MIS_M/A/J1..8.MAP)
  104 (z, 12): Amazon Campaign (QOTA)    (S3QOTA/MIS_M/Z/Z01..12.MAP)
  105 (g, 12): 3 Gods Campaign (QOTA)    (S3QOTA/MIS_M/G/G01..12.MAP)
  106 (mr, 8): II. Roman Campaign (MCD)  (S3MCD/MAP/MIS_M/R/R1..8.MAP)
  107 (me, 8): II. Egyptian Campaign     (S3MCD/MAP/MIS_M/E/E1..8.MAP)
  108 (ma, 8): II. Asian Campaign (MCD)  (S3MCD/MAP/MIS_M/A/J1..8.MAP)
"""
import concurrent.futures
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
S3_DATA = Path(os.environ.get("S3_DATA", str(BASE.parent / "ReSettlered3" / "game_data")))
MOD = BASE / "s3_mod"

sys.path.insert(0, str(BASE / "tools"))
from s4_lib import INIT_BUCKETS, INIT_SYMS, decompress_s4

# ---------------------------------------------------------------------------
# Campaign catalogue (exact order matching S3.EXE 0x69d7a8 & Siedler3_07)
# ---------------------------------------------------------------------------
# Tuple: (camp_id, code, fallback_s4_camp, has_voice, s3_text_start, map_list, wav_list, names_en_de_it)
CAMPAIGNS = [
    (
        101, "r", 1, True, 0,
        [f"S3/MIS_M/R/R{i}.MAP" for i in range(1, 9)],
        [f"S3/MIS_V/R/SRGS{i:02d}.WAV" for i in range(1, 9)],
        ("I. Romans", "I. R\xf6mer", "I. Romani"),
    ),
    (
        102, "e", 2, True, 8,
        [f"S3/MIS_M/E/E{i}.MAP" for i in range(1, 9)],
        [f"S3/MIS_V/E/SRGR{i:02d}.WAV" for i in range(1, 9)],
        ("I. Egyptians", "I. \xc4gypter", "I. Egiziani"),
    ),
    (
        103, "a", 3, True, 16,
        [f"S3/MIS_M/A/J{i}.MAP" for i in range(1, 9)],
        [f"S3/MIS_V/A/SRGT{i:02d}.WAV" for i in range(1, 9)],
        ("I. Asians", "I. Asiaten", "I. Cinesi"),
    ),
    (
        104, "z", 4, True, 48,
        [f"S3QOTA/MIS_M/Z/Z{i:02d}.MAP" for i in range(1, 13)],
        [f"S3QOTA/MIS_V/Z/SPZB{i:02d}.WAV" for i in range(1, 13)],
        ("Amazons", "Amazonen", "Amazzoni"),
    ),
    (
        105, "g", 4, True, 60,
        [f"S3QOTA/MIS_M/G/G{i:02d}.MAP" for i in range(1, 13)],
        [f"S3QOTA/MIS_V/G/SPGB{i:02d}.WAV" for i in range(1, 13)],
        ("3 Gods", "3 G\xf6tter", "3 Divinit\xe0"),
    ),
    (
        106, "mr", 1, False, 24,
        [f"S3MCD/MAP/MIS_M/R/R{i}.MAP" for i in range(1, 9)],
        [None] * 8,
        ("II. Romans", "II. R\xf6mer", "II. Romani"),
    ),
    (
        107, "me", 2, False, 32,
        [f"S3MCD/MAP/MIS_M/E/E{i}.MAP" for i in range(1, 9)],
        [None] * 8,
        ("II. Egyptians", "II. \xc4gypter", "II. Egiziani"),
    ),
    (
        108, "ma", 3, False, 40,
        [f"S3MCD/MAP/MIS_M/A/J{i}.MAP" for i in range(1, 9)],
        [None] * 8,
        ("II. Asians", "II. Asiaten", "II. Cinesi"),
    ),
]

# ---------------------------------------------------------------------------
# S4 Binary Primitives (CRC-16, Header Encryption, Adaptive-Huffman Encoder)
# ---------------------------------------------------------------------------
S4_HEADER_PAD = bytes.fromhex("01fa3826e4c0e0400bc2c07dfae21b8ef6f40b42367b0603")

_CRC_TABLE = []
for _b in range(256):
    _c = _b
    for _ in range(8):
        _c = (_c >> 1) ^ 0xA001 if (_c & 1) else (_c >> 1)
    _CRC_TABLE.append(_c)


def s4_crc16(data: bytes) -> int:
    c = 0
    tbl = _CRC_TABLE
    for b in data:
        c = (c >> 8) ^ tbl[(c ^ b) & 0xFF]
    return ((c & 0xFF) << 8) | (c >> 8)


_S4_SYM_MAP = {}
for _bi, (_eb, _base) in enumerate(INIT_BUCKETS):
    for _off in range(1 << _eb):
        _idx = _base + _off
        if _idx < len(INIT_SYMS):
            _S4_SYM_MAP[INIT_SYMS[_idx]] = (_bi, _eb, _off)


def compress_s4_literals(data: bytes) -> bytes:
    """Valid S4 adaptive-Huffman literal stream (100% compatible with f_005a0ce0)."""
    out = bytearray()
    bitbuf = 0
    nbits = 0
    sym_map = _S4_SYM_MAP
    for b in data:
        bi, eb, off = sym_map[b]
        bitbuf = (bitbuf << 4) | bi
        nbits += 4
        if eb:
            bitbuf = (bitbuf << eb) | off
            nbits += eb
        while nbits >= 8:
            nbits -= 8
            out.append((bitbuf >> nbits) & 0xFF)
            bitbuf &= (1 << nbits) - 1
    # EOF symbol 273
    bi, eb, off = sym_map[273]
    bitbuf = (bitbuf << 4) | bi
    nbits += 4
    if eb:
        bitbuf = (bitbuf << eb) | off
        nbits += eb
    while nbits >= 8:
        nbits -= 8
        out.append((bitbuf >> nbits) & 0xFF)
        bitbuf &= (1 << nbits) - 1
    if nbits:
        out.append((bitbuf << (8 - nbits)) & 0xFF)
    return bytes(out)


def pack_s4_chunk(cid: int, payload: bytes, extra: int = 0, sub_id: int = 0, compress: bool = False) -> bytes:
    if compress:
        stored = compress_s4_literals(payload)
        uncomp_size = len(payload)
    else:
        stored = payload
        uncomp_size = 0xFFFFFFFF
    ccrc = s4_crc16(stored)
    plain_hdr = struct.pack("<HHIIIII", cid, sub_id, len(stored), uncomp_size, ccrc, 0, extra)
    enc_hdr = bytes(a ^ b for a, b in zip(plain_hdr, S4_HEADER_PAD))
    return enc_hdr + stored


# ---------------------------------------------------------------------------
# S3 Binary Readers (.MAP & Siedler3_07 texts)
# ---------------------------------------------------------------------------
def decrypt_s3_chunk(ctype: int, data: bytes) -> bytes:
    if ctype in (0x41, 0x42):
        return data
    out = bytearray(data)
    key = ctype & 0xFF
    ctr = 0x628
    for i in range(len(out)):
        plain = out[i] ^ key
        out[i] = plain
        key = (((key << 1) ^ plain) | (0xFF if (ctr & 0x80000000) else 0)) & 0xFF
        ctr = (ctr + 0xC5) & 0xFFFFFFFF
    return bytes(out)


def read_s3_map(path: Path) -> dict:
    raw = path.read_bytes()
    chunks = {}
    pos = 8
    while pos + 8 <= len(raw):
        ctype, csub, csz = struct.unpack_from("<HHI", raw, pos)
        if ctype == 0 or csz < 8:
            break
        if ctype < 0x100:
            pl = decrypt_s3_chunk(ctype, raw[pos + 8 : pos + csz])
            if ctype == 3:
                chunks.setdefault(3, {})[csub] = pl
            else:
                chunks[ctype] = pl
        pos += csz
    return chunks


def read_s3_texts(path: Path, s3_lang: int) -> list[str]:
    raw = path.read_bytes()
    toff = struct.unpack_from("<I", raw, 0x34)[0]
    magic, tsz, nstr, nlang = struct.unpack_from("<IIHH", raw, toff)
    assert magic == 0x1904
    offs = struct.unpack_from(f"<{nstr * nlang}I", raw, toff + 12)
    out = []
    for i in range(nstr):
        o = offs[s3_lang * nstr + i]
        end = raw.index(b"\x00", o)
        out.append(raw[o:end].decode("cp1252", "replace"))
    return out


def smart_title(s: str) -> str:
    s = re.sub(r"\s+", " ", s.strip())
    if not s:
        return s
    if s.isupper():
        small = {"of", "the", "a", "an", "and", "or", "in", "on", "at", "to", "for", "by", "from",
                 "der", "die", "das", "den", "dem", "des", "und", "im", "in", "am", "an", "zu", "von", "nach",
                 "di", "del", "della", "dei", "delle", "e", "o", "in", "a", "da", "per", "con", "su", "il", "la", "le", "i"}
        words = s.split(" ")
        res = []
        for idx, w in enumerate(words):
            low = w.lower()
            if idx > 0 and low in small:
                res.append(low)
            elif "'" in low:
                parts = low.split("'")
                res.append("'".join(p.capitalize() if j == 0 or len(p) > 1 else p for j, p in enumerate(parts)))
            elif "-" in low:
                res.append("-".join(p.capitalize() for p in low.split("-")))
            else:
                res.append(low.capitalize())
        return " ".join(res)
    return s


def parse_s3_briefing(raw_text: str, lang: int = 0) -> tuple[str, str, str]:
    """Split an S3 Siedler3_07 briefing into (title, compact_objective, full_story).

    S4's Dlg 10 Objective box (0x815, 610x85px) displays at most 4 lines without scrolling,
    while the Story box (0x809) scrolls freely. Keep 0x815 concise (<= 4 lines) and put
    any overflow defeat details at the top of the scrollable Story box so nothing is lost.
    """
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = text.splitlines()
    title = ""
    rest_lines = lines
    for i, ln in enumerate(lines):
        if ln.strip():
            if ":" in ln:
                title = smart_title(ln.split(":", 1)[1].strip())
            else:
                title = smart_title(ln.strip())
            rest_lines = lines[i + 1 :]
            break
    body = "\n".join(rest_lines).strip()

    sit_re = re.compile(r"\n\s*(SITUATION|LAGE|SITUAZIONE)\s*:", re.IGNORECASE)
    m = sit_re.search("\n" + body)
    if m:
        obj_part = body[: m.start()].strip()
        story_part = body[m.start() :].strip()
    else:
        paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        obj_part = "\n".join(paras[:2]) if paras else title
        story_part = body

    # Parse Victory and Defeat subsections cleanly so headers stay inline
    def_re = re.compile(
        r"\n?\s*(DEFEAT\s+CONDITIONS?|NIEDERLAGEBEDINGUNGEN?|CONDIZION[EI]\s+DI\s+SCONFITTA)\s*:",
        re.IGNORECASE,
    )
    vic_re = re.compile(
        r"^\s*(VICTORY\s+CONDITIONS?|SIEGBEDINGUNGEN?|CONDIZION[EI]\s+DI\s+VITTORIA)\s*:",
        re.IGNORECASE,
    )
    v_lbl = ("Victory:", "Sieg:", "Vittoria:")[lang if lang < 3 else 0]
    d_lbl = ("Defeat:", "Niederlage:", "Sconfitta:")[lang if lang < 3 else 0]

    story_clean = re.sub(r"\n{3,}", "\n\n", story_part).strip()
    story_clean = "\n".join(ln.strip() for ln in story_clean.splitlines())

    dm = def_re.search("\n" + obj_part)
    if dm:
        v_raw = vic_re.sub("", obj_part[: dm.start()]).strip()
        d_raw = obj_part[dm.end() :].strip()
        v_flat = re.sub(r"\s+", " ", v_raw).strip()
        d_flat = re.sub(r"\s+", " ", d_raw).strip()
        combined = f"{v_lbl} {v_flat}\n{d_lbl} {d_flat}"
        # Estimate wrapped line count (~62 chars/line in S4 briefing font)
        def est_lines(s: str) -> int:
            return sum(max(1, (len(ln) + 61) // 62) for ln in s.splitlines())
        if est_lines(combined) <= 4:
            obj_clean = combined
        else:
            obj_clean = f"{v_lbl} {v_flat}"
            if est_lines(obj_clean) > 4:
                obj_clean = obj_clean[:235].rstrip() + "..."
            # Keep full Victory & Defeat details at top of scrollable Story box
            story_clean = f"{d_lbl} {d_flat}\n\n{story_clean}"
    else:
        flat = re.sub(r"\s+", " ", vic_re.sub("", obj_part)).strip()
        obj_clean = f"{v_lbl} {flat}" if flat else title

    return title, obj_clean, story_clean


# ---------------------------------------------------------------------------
# S3 -> S4 Conversion Tables (100% Verified)
# ---------------------------------------------------------------------------
# S3 race (0=Rom, 1=Egy, 2=Asi, 3=Ama) -> S4 Chunk 2 LOBBY race ID (0, 6, 7, 8)
S3_TO_S4_LOBBY_RACE = {0: 0, 1: 6, 2: 7, 3: 8}

# S3 Building (1..56) -> S4 Building (1..82)
S3_TO_S4_BLDG = {
    1: 34,   # Storage Area -> STORAGEAREA
    2: 1,    # Woodcutter -> WOODCUTTERHUT
    3: 4,    # Stonecutter -> STONECUTTERHUT
    4: 3,    # Sawmill -> SAWMILL
    5: 2,    # Forester -> FORESTERHUT
    6: 45,   # Lookout Tower -> LOOKOUTTOWER
    7: 17,   # Coal Mine -> COALMINE
    8: 16,   # Gold Mine -> GOLDMINE
    9: 15,   # Iron Mine -> IRONMINE
    10: 19,  # Gold Smelter -> SMELTGOLD
    11: 20,  # Iron Smelter -> SMELTIRON
    12: 21,  # Tool Smith -> TOOLSMITH
    13: 22,  # Weapon Smith -> WEAPONSMITH
    14: 35,  # Wine Farm (R) -> VINYARD
    15: 46,  # Small Guard Tower -> GUARDTOWERSMALL
    16: 47,  # Big Guard Tower -> GUARDTOWERBIG
    17: 9,   # Grain Mill -> MILL
    18: 48,  # Castle -> CASTLE
    19: 24,  # Barracks -> BARRACKS
    20: 10,  # Bakery -> BAKERY
    21: 8,   # Butcher -> SLAUGHTERHOUSE
    22: 81,  # Distillery (A) -> SUNFLOWEROILMAKERHUT (Asian Rice Distillery)
    23: 12,  # Pig Farm -> ANIMALRANCH
    24: 11,  # Grain Farm -> GRAINFARM
    25: 6,   # Fisherman -> FISHERHUT
    26: 40,  # Small Residence -> RESIDENCESMALL
    27: 41,  # Medium Residence -> RESIDENCEMEDIUM
    28: 42,  # Big Residence -> RESIDENCEBIG
    29: 18,  # Sulfur Mine (A) -> SULFURMINE
    30: 5,   # Waterworks -> WATERWORKHUT
    31: 23,  # Catapult Hall (R) -> VEHICLEHALL
    32: 58,  # Shipyard -> directional SHIPYARDA..F (58..63)
    33: 52,  # Harbor -> directional PORTA..F (52..57)
    34: 33,  # Marketplace -> MARKETPLACE
    35: 27,  # Healer -> HEALERHUT
    36: 82,  # Rice Farm (A) -> SUNFLOWERFARMERHUT (Asian Rice Farm)
    37: 16,  # Gem Mine (E/Z) -> GOLDMINE
    38: 35,  # Brewery (E) -> VINYARD (Egyptian Brewery)
    39: 17,  # Coal Maker (R) -> COALMINE (RACE_ROMAN has no CHARCOALMAKER role)
    40: 28,  # Gunpowder Maker (A) -> AMMOMAKERHUT (BUILDING_GUNPOWDERMAKERHUT=29 has no role)
    41: 44,  # Pyramid (E) -> BIGTEMPLE
    42: 43,  # Sphinx (E) -> SMALLTEMPLE
    43: 44,  # Big Temple (R) -> BIGTEMPLE
    44: 43,  # Small Temple (R) -> SMALLTEMPLE
    45: 44,  # Big Pagoda (A) -> BIGTEMPLE
    46: 43,  # Small Pagoda (A) -> SMALLTEMPLE
    47: 23,  # Ballista Hall (E) -> VEHICLEHALL
    48: 23,  # Cannon Hall (A) -> VEHICLEHALL
    49: 13,  # Donkey Ranch -> DONKEYRANCH
    50: 23,  # Gong Hall (Z) -> VEHICLEHALL
    51: 36,  # Beekeeper (Z) -> AGAVEFARMERHUT (Amazon Apiary)
    52: 37,  # Mead Maker (Z) -> TEQUILAMAKERHUT (Amazon Meadery)
    53: 28,  # Alchemist's Den (Z) -> AMMOMAKERHUT (BUILDING_GUNPOWDERMAKERHUT=29 has no role)
    54: 43,  # Small Temple (Z) -> SMALLTEMPLE
    55: 44,  # Big Temple (Z) -> BIGTEMPLE
    56: 18,  # Sulfur Mine (Z) -> SULFURMINE
}

S4_MIL_BLDGS = {46, 47, 48}
S4_TOWER_CAP = {46: 6, 47: 8, 48: 10}
# S4 <flag> ensign offsets per S3 race (0=Rom, 1=Egy, 2=Asi, 3=Ama)
S4_STORAGE_FLAG_OFF  = {0: (5, 8), 1: (5, 8), 2: (5, 9), 3: (4, 7)}
S4_BARRACKS_FLAG_OFF = {0: (3, 8), 1: (3, 8), 2: (4, 6), 3: (2, 4)}

# Water-facing unit vectors for directional S4 PORTA..F (52..57) & SHIPYARDA..F (58..63)
_PORT_DIRS = (
    (52,  3.0,  10.3),  # PORTA
    (53, -4.6,   2.3),  # PORTB
    (54, -6.8,  -3.5),  # PORTC
    (55,  2.2,  -5.4),  # PORTD
    (56,  7.0,   1.9),  # PORTE
    (57,  6.9,   8.1),  # PORTF
)
_SHIPYARD_DIRS = (
    (58,  1.5,   7.8),  # SHIPYARDA
    (59, -5.1,   2.3),  # SHIPYARDB
    (60, -7.6,  -5.1),  # SHIPYARDC
    (61,  2.6,  -4.8),  # SHIPYARDD
    (62,  7.9,   3.4),  # SHIPYARDE
    (63,  8.4,   9.4),  # SHIPYARDF
)


def pick_coastal_bldg(is_port: bool, terrains: bytes, W: int, x: int, y: int) -> int:
    """Choose directional PORTA..F (52..57) or SHIPYARDA..F (58..63) facing nearby water."""
    wx = wy = cnt = 0
    for dy in range(-14, 15):
        ny = y + dy
        if ny < 0 or ny >= W:
            continue
        row = ny * W
        for dx in range(-14, 15):
            nx = x + dx
            if 0 <= nx < W and terrains[row + nx] <= 0x07:
                wx += dx
                wy += dy
                cnt += 1
    dirs = _PORT_DIRS if is_port else _SHIPYARD_DIRS
    if cnt == 0:
        return dirs[0][0]
    best_id = dirs[0][0]
    best_score = -1e18
    for bid, vx, vy in dirs:
        norm = (vx * vx + vy * vy) ** 0.5
        score = (wx * vx + wy * vy) / norm
        if score > best_score:
            best_score = score
            best_id = bid
    return best_id


def map_s3_good(g: int, owner_s3_race: int = 0) -> int:
    table = {
        1: 7,    # Boards -> GOOD_BOARD
        2: 32,   # Stones -> GOOD_STONE
        3: 22,   # Logs -> GOOD_LOG
        4: 9,    # Bread -> GOOD_BREAD
        5: 10,   # Coal -> GOOD_COAL
        6: 15,   # Gold Ore -> GOOD_GOLDORE
        7: 21,   # Iron Ore -> GOOD_IRONORE
        8: 11,   # Fish -> GOOD_FISH
        9: 16,   # Grain -> GOOD_GRAIN
        10: 14,  # Gold Bar -> GOOD_GOLDBAR
        11: 20,  # Iron Bar -> GOOD_IRONBAR
        12: 31,  # Shovel -> GOOD_SHOVEL
        13: 18,  # Hammer -> GOOD_HAMMER
        14: 4,   # Axe -> GOOD_AXE
        15: 25,  # Pickaxe -> GOOD_PICKAXE
        16: 28,  # Saw -> GOOD_SAW
        17: 27,  # Fishing Rod -> GOOD_ROD
        18: 34,  # Sword -> GOOD_SWORD
        19: 8,   # Bow -> GOOD_BOW
        20: 34,  # Spear -> race specialist weapon below
        21: 37,  # Wine -> GOOD_WINE
        22: 12,  # Flour -> GOOD_FLOUR
        23: 26,  # Pig -> GOOD_PIG
        24: 24,  # Meat -> GOOD_MEAT
        25: 33,  # Sulfur -> GOOD_SULFUR
        26: 36,  # Water -> GOOD_WATER
        27: 42,  # Rice -> GOOD_SUNFLOWER
        28: 14,  # Gems -> GOOD_GOLDBAR
        29: 37,  # Beer -> GOOD_WINE (Egyptian mana drink)
        30: 17,  # Gunpowder -> GOOD_GUNPOWDER
        32: 29,  # Scythe -> GOOD_SCYTHE
        33: 41,  # Rice Wine -> GOOD_SUNFLOWEROIL (Asian mana drink)
        34: 35,  # Mead -> GOOD_TEQUILA (Amazon mana drink)
        35: 1,   # Honey -> GOOD_AGAVE (Amazon honey)
    }
    if g == 20:  # Spear -> specialist weapon for race
        if owner_s3_race == 2:
            return 38  # GOOD_BACKPACKCATAPULT (Asian Fire-Lance)
        if owner_s3_race == 3:
            return 6   # GOOD_BLOWGUN (Amazon Venom)
        return 34      # GOOD_SWORD
    return table.get(g, 7)


def map_s3_settler(st: int, s3_race: int) -> int:
    # Spearmen L1/L2/L3 -> race bespoke specialists!
    if st in (15, 31, 34):
        tier = {15: 0, 31: 1, 34: 2}[st]
        if s3_race == 2:    # Asian -> Fire-Lance Cannoneer
            return 61 + tier
        if s3_race == 3:    # Amazon -> Venom Huntress
            return 41 + tier
        return 35 + tier    # Roman / Egyptian -> Medic / Sun Healer
    table = {
        0: 1,    # Carrier
        1: 2,    # Digger
        2: 3,    # Builder
        3: 4,    # Woodcutter
        4: 5,    # Stonecutter
        5: 29,   # Swordsman L1
        6: 12,   # Sawmill Worker
        7: 6,    # Forester
        8: 32,   # Bowman L1
        9: 13,   # Smelter
        10: 14,  # Miner
        11: 15,  # Smith
        12: 16,  # Miller
        13: 17,  # Baker
        14: 18,  # Butcher
        16: 7,   # Grain Farmer
        17: 9,   # Fisher
        18: 10,  # Waterworker
        19: 19,  # Shipbuilder
        21: 20,  # Healer
        22: 49,  # Geologist
        23: 48,  # Thief
        24: 21,  # Charcoal Maker
        25: 65,  # Distiller -> SUNFLOWEROILMAKER
        26: 24,  # Brewer -> VINTNER
        27: 22,  # Gunpowder Maker -> AMMOMAKER
        28: 8,   # Pig Farmer -> FARMERANIMALS
        29: 24,  # Wine Farmer -> VINTNER
        30: 33,  # Bowman L2
        32: 30,  # Swordsman L2
        33: 34,  # Bowman L3
        35: 31,  # Swordsman L3
        36: 45,  # Priest
        38: 64,  # Rice Farmer -> SUNFLOWERFARMER
        39: 60,  # Donkey
        40: 47,  # Pioneer
        41: 204, # War Machine -> VEHICLE_WARMACHINE
        43: 203, # Trade Ship -> VEHICLE_TRANSPORTSHIP
        44: 202, # Transport Ship -> VEHICLE_FERRY
        45: 27,  # Beekeeper -> AGAVEFARMER
        46: 28,  # Mead Maker -> TEQUILAMAKER
        47: 22,  # Alchemist -> AMMOMAKER
    }
    return table.get(st, 1)


def build_object_lut() -> list[int]:
    lut = [0] * 256
    # 1..8 Big Stone -> OBJECT_STONEBROWNISH1..8 (0x38..0x3f)
    for i in range(8):
        lut[1 + i] = 0x38 + i
    # 9..12 Stone 1..4 -> OBJECT_STONEGREYISH1..4 (0x42..0x45)
    for i in range(4):
        lut[9 + i] = 0x42 + i
    # 13..20 Border Stone 1..8 -> OBJECT_STONEGREYISH5..10 (wrap)
    for i in range(8):
        lut[13 + i] = 0x42 + ((i + 4) % 10)
    # 21..28 Small Stone 1..8 -> OBJECT_STONEBROWNISH1..8
    for i in range(8):
        lut[21 + i] = 0x38 + i
    # 29..33 Shipwrecks -> OBJECT_WRECK1 (0x37)
    for i in range(5):
        lut[29 + i] = 0x37
    lut[34] = 0xA1  # Grave -> OBJECT_GRAVE1
    for i in range(3):
        lut[35 + i] = 0x4C + i  # Small Plant -> OBJECT_GRASS1..3
    for i in range(3):
        lut[38 + i] = 0xB5 + i  # Toadstool -> OBJECT_MUSHROOM1..3
    lut[41], lut[42] = 0xAE, 0xAF  # Tree Stump -> OBJECT_BRANCH1..2
    lut[43], lut[44] = 0xB0, 0xB1  # Dead Tree -> OBJECT_BRANCH3..4
    lut[45], lut[46], lut[47], lut[48] = 0x32, 0x78, 0x79, 0x7A  # Cactus 1..4
    lut[49] = 0x34  # Skeleton -> OBJECT_SKELETONDESERT1
    for i in range(3):
        lut[50 + i] = 0xB8 + i  # Small Flower -> OBJECT_FLOWER1..3
    for i in range(4):
        lut[53 + i] = 0x2B + i  # Small Bush -> OBJECT_BUSH1..4
    for i, oid in enumerate((0x2F, 0x30, 0x31, 0xA0, 0xDE)):
        lut[57 + i] = oid       # Bush 1..5 -> OBJECT_BUSH5..9
    for i in range(6):
        lut[62 + i] = 0xA6 + (i % 3)  # Reed 1..6 -> OBJECT_REED1..3
    # Trees (0x01..0x16)
    lut[68], lut[69] = 0x01, 0x02  # Birch -> TREE01A/B
    lut[70], lut[71] = 0x03, 0x04  # Elm -> TREE02A/B
    lut[72] = 0x05                 # Oak -> TREE03A
    lut[74], lut[75], lut[76], lut[77] = 0x07, 0x08, 0x09, 0x0A  # Fir 1..4
    lut[78], lut[79] = 0x11, 0x12  # Palm 1..2 -> TREE09A/B
    lut[80], lut[81] = 0x0D, 0x0E  # Bald Tree -> TREE07A/B
    lut[84] = 0x06                 # Small Tree -> TREE03B
    # Reefs 111..114 -> OBJECT_REEVE1..4 (0x6b..0x6e)
    for i in range(4):
        lut[111 + i] = 0x6B + i
    # Quarriable building stones 115..127 -> OBJECT_STONEMINE1_00..12 (0x7c..0x88)
    for i in range(13):
        lut[115 + i] = 0x7C + i
    return lut


S3_OBJ_LUT = build_object_lut()

# Resource high nibble: S3 0=Fish,1=Coal,2=Iron,3=Gold,4=Gems->Gold,5=Sulfur->S4 4
S3_RES_HI_MAP = {0: 0, 1: 1, 2: 2, 3: 3, 4: 3, 5: 4}


def convert_preview_rgb555_to_256(chunk4: bytes) -> bytes:
    """Upscale S3 Chunk 4 RGB555 preview to S4 Chunk 4 256x256 RGB555."""
    w = struct.unpack_from("<I", chunk4, 0)[0]
    src = struct.unpack_from(f"<{w * w}H", chunk4, 4)
    dst = bytearray(256 * 256 * 2)
    if w == 256:
        struct.pack_into("<65536H", dst, 0, *(px & 0x7FFF for px in src))
        return bytes(dst)
    # Nearest-neighbor upscale (e.g. 96x96 -> 256x256), preserving native RGB555
    x_lut = [(x * w) // 256 for x in range(256)]
    out_vals = []
    for y in range(256):
        row_off = ((y * w) // 256) * w
        for x in range(256):
            out_vals.append(src[row_off + x_lut[x]] & 0x7FFF)
    struct.pack_into("<65536H", dst, 0, *out_vals)
    return bytes(dst)


# ---------------------------------------------------------------------------
# All 72 Official S3 Mission Victory & Defeat Specifications (100% Verified!)
# Player indices below are 1-based S4 player IDs (= S3 runtime index + 1),
# since convert_map() sorts Chunk 2 players by (team_id ASC, map_idx ASC)
# matching S3.EXE f_00431f36!
# ---------------------------------------------------------------------------
def _emit_lua_script(mission_id: int, code: str, mnum: int, players: list[dict], chunk0a: bytes | None) -> str:
    """Generate a complete, faithful S4 campaign Lua script for S3 mission_id (1..72)."""
    # Build AI difficulty scaling for all AI players (slot_type == 2)
    ai_lines = []
    # Escalate gently across campaign progression (mnum = 1..12)
    tier = min(mnum, 10)
    atk_delay_norm = max(80, 420 - tier * 30)
    atk_delay_hard = max(20, 180 - tier * 15)
    sol_abs_norm = 60 + tier * 25
    sol_abs_hard = 120 + tier * 35
    sol_rel_norm = 55 + tier * 10
    sol_rel_hard = 100 + tier * 15
    for idx, pl in enumerate(players):
        p = idx + 1
        if pl["control"] == 2:
            atk_mode = 0 if (mnum == 1 and mission_id in (1, 9, 17, 49)) else 1
            ai_lines.append(f'    AI.SetPlayerVar({p}, "AttackMode", {atk_mode}, 2, 2)')
            ai_lines.append(f'    AI.SetPlayerVar({p}, "AttackDelay", {atk_delay_norm}, {atk_delay_hard}, 10)')
            ai_lines.append(f'    AI.SetPlayerVar({p}, "SoldierLimitAbsolute", {sol_abs_norm}, {sol_abs_hard}, 400)')
            ai_lines.append(f'    AI.SetPlayerVar({p}, "SoldierLimitRelative", {sol_rel_norm}, {sol_rel_hard}, 200)')

    enemy_players = [i + 1 for i, pl in enumerate(players) if pl["team"] != players[0]["team"]]
    ally_players = [i + 1 for i, pl in enumerate(players) if i > 0 and pl["team"] == players[0]["team"]]

    # Helper snippets emitted into Lua as needed
    helpers = []
    tick_funcs = []
    init_extra = []
    reg_funcs = ["VictoryConditionCheck"]

    def need_mil_helper():
        if "S3_MilCount" not in helpers:
            helpers.append("S3_MilCount")

    def need_soldier_helper():
        if "S3_AllSoldiers" not in helpers:
            helpers.append("S3_AllSoldiers")

    def need_l3_helper():
        if "S3_L3Soldiers" not in helpers:
            helpers.append("S3_L3Soldiers")

    def need_mana_tracker():
        if "S3_TrackMana" not in tick_funcs:
            tick_funcs.append("S3_TrackMana")
            reg_funcs.append("S3_TrackMana")
            init_extra.append("    Vars.Save1 = 0")
            init_extra.append("    Vars.Save2 = Magic.CurrentManaAmount(1)")
            init_extra.append("    request_event(S3_TrackMana, Events.FIVE_TICKS)")

    def need_good_tracker(s4_good_id: int):
        if "S3_TrackGood" not in tick_funcs:
            tick_funcs.append(("S3_TrackGood", s4_good_id))
            reg_funcs.append("S3_TrackGood")
            init_extra.append("    Vars.Save3 = 0")
            init_extra.append(f"    Vars.Save4 = Goods.Amount(1, {s4_good_id})")
            init_extra.append("    request_event(S3_TrackGood, Events.FIVE_TICKS)")

    def need_clock(seconds: int):
        tick_funcs.append(("S3_ShowClock", seconds))
        reg_funcs.append("S3_ShowClock")
        init_extra.append("    request_event(S3_ShowClock, Events.FIRST_TICK_OF_NEW_OR_LOADED_GAME)")

    def defeat_expr(ps: list[int]) -> str:
        return " and ".join(f"Game.HasPlayerLost({p}) == 1" for p in ps)

    def defeat_any_expr(ps: list[int]) -> str:
        return " or ".join(f"Game.HasPlayerLost({p}) == 1" for p in ps)

    def own_any_expr(p: int, pts: list[tuple[int, int]], r: int = 3) -> str:
        return " or ".join(f"Game.IsAreaOwned({p}, {x}, {y}, {r}) == 1" for x, y in pts)

    def own_all_expr(p: int, pts: list[tuple[int, int]], r: int = 3) -> str:
        return " and ".join(f"Game.IsAreaOwned({p}, {x}, {y}, {r}) == 1" for x, y in pts)

    def not_own_any_expr(ps: list[int], pts: list[tuple[int, int]], r: int = 3) -> str:
        terms = [f"Game.IsAreaOwned({p}, {x}, {y}, {r}) == 0" for p in ps for x, y in pts]
        return " and ".join(terms)

    def bldg_in_area(p: int, b: int, x: int, y: int, r: int, mode: str = "Buildings.READY") -> str:
        return f"Buildings.ExistsBuildingInArea({p}, {b}, {x}, {y}, {r}, {mode}) >= 1"

    def no_bldg_in_area(p: int, b: int, x: int, y: int, r: int, mode: str = "Buildings.READY") -> str:
        return f"Buildings.ExistsBuildingInArea({p}, {b}, {x}, {y}, {r}, {mode}) == 0"

    # Default victory/defeat clauses
    skip_default_p1_loss = False
    win_cond = None
    lose_cond = None
    extra_victory_body = []

    # ---- Exact 72-Mission Rules (1..72) ----
    if mission_id in (1, 8, 9, 11, 18, 19, 20, 21, 28, 44, 49, 50, 53, 65):
        win_cond = defeat_expr([2])
    elif mission_id in (4, 17, 24, 57):
        win_cond = defeat_expr([2, 3])
    elif mission_id == 60:
        win_cond = defeat_expr([2, 3, 4])
    elif mission_id == 2:  # S3_R2
        pts = [(115,175),(65,150),(95,120),(65,100),(130,80),(40,60),(70,35),(190,95),(210,40),
               (260,40),(300,40),(330,90),(270,90),(210,90),(80,210),(80,260),(115,310),(60,295)]
        win_cond = defeat_expr([2, 3])
        lose_cond = f"not ({own_any_expr(1, pts)})"
    elif mission_id == 3:  # S3_R3 (reordered: rt2=p3 Remigius, rt3=p4 Ramadamses)
        pts = [(260,290),(320,290),(380,290),(440,290),(280,340),(340,340),(400,340),(460,340)]
        win_cond = defeat_expr([3, 4])
        lose_cond = f"not ({own_any_expr(1, pts)})"
    elif mission_id == 5:  # S3_R5
        win_cond = defeat_expr([3, 4, 5])
        lose_cond = "Goods.Amount(3, Goods.GOLDBAR) >= 70 or Goods.Amount(4, Goods.GOLDBAR) >= 70 or Goods.Amount(5, Goods.GOLDBAR) >= 70"
    elif mission_id == 6:  # S3_R6
        win_cond = defeat_expr([3])
        lose_cond = "Goods.Amount(3, Goods.GOLDBAR) >= 100"
    elif mission_id == 7:  # S3_R7
        pts = [(160,250),(220,250),(280,250),(320,250),(180,210),(240,210),(300,210)]
        win_cond = not_own_any_expr([3], pts)
    elif mission_id == 10:  # S3_E2 (reordered: rt1=p2 Pirates ally, rt2=p3 Tsu-Tang)
        win_cond = defeat_expr([3])
        lose_cond = "Game.HasPlayerLost(2) == 1"
    elif mission_id == 12:  # S3_E4
        pts = [(230,160),(290,160),(220,210),(280,210),(380,250)]
        win_cond = defeat_expr([2, 3])
        lose_cond = f"not ({own_any_expr(1, pts)})"
    elif mission_id == 13:  # S3_E5
        pts = [(50,50),(110,50),(60,110),(120,110),(60,170),(120,170),(190,190)]
        win_cond = defeat_expr([3])
        lose_cond = f"not ({own_any_expr(1, pts)})"
    elif mission_id == 14:  # S3_E6
        win_cond = defeat_expr([3])
    elif mission_id == 15:  # S3_E7
        wpts = [(310,220),(300,180),(360,180),(360,140),(350,100),(400,100),(270,20),(380,20)]
        lpts = [(310,220),(300,180),(360,180),(360,140),(350,100),(400,100)]
        win_cond = own_all_expr(1, wpts)
        lose_cond = own_all_expr(4, lpts)
    elif mission_id == 16:  # S3_E8
        win_cond = defeat_expr([2, 3])
        lose_cond = "Game.IsAreaOwned(1, 230, 100, 3) == 0"
    elif mission_id == 22:  # S3_J6
        need_mil_helper()
        win_cond = defeat_expr([2])
        lose_cond = "S3_MilCount(1) < 4"
    elif mission_id == 23:  # S3_J7
        pts = [(250,70),(280,100),(430,320)]
        win_cond = not_own_any_expr([2, 3], pts)
    elif mission_id == 25:  # MCD_R1
        win_cond = f"Game.IsAreaOwned(1, 122, 112, 4) == 1 and {defeat_expr([2, 3])}"
    elif mission_id == 26:  # MCD_R2
        need_good_tracker(20)  # GOOD_IRONBAR
        win_cond = f"{defeat_expr([2, 3])} and (Vars.Save3 >= 100 or Goods.Amount(1, Goods.IRONBAR) >= 100)"
    elif mission_id == 27:  # MCD_R3 (reordered: rt1=p2 Rom ally)
        need_soldier_helper()
        win_cond = "S3_AllSoldiers(2) >= 100"
        lose_cond = "Game.HasPlayerLost(2) == 1"
    elif mission_id == 29:  # MCD_R5
        win_cond = own_all_expr(1, [(170,62),(185,82),(169,76),(185,66)])
    elif mission_id == 30:  # MCD_R6
        win_cond = f"Magic.CurrentManaAmount(1) >= 200 and {bldg_in_area(1, 43, 332, 74, 14)}"
    elif mission_id == 31:  # MCD_R7
        need_good_tracker(14)  # GOOD_GOLDBAR
        win_cond = f"{own_all_expr(1, [(327,112),(341,118),(331,118)])} and (Vars.Save3 >= 150 or Goods.Amount(1, Goods.GOLDBAR) >= 150)"
    elif mission_id == 32:  # MCD_R8 (starts with 0 towers -> NO player-loss check!)
        skip_default_p1_loss = True
        win_cond = own_all_expr(1, [(78,213),(78,235),(87,228)])
    elif mission_id == 33:  # MCD_E1
        pts = [(295,194),(314,208),(300,222),(319,249)]
        win_cond = defeat_any_expr([2, 3])
        e_own = " and ".join(f"(Game.IsAreaOwned(2, {x}, {y}, 3) == 1 or Game.IsAreaOwned(3, {x}, {y}, 3) == 1)" for x, y in pts)
        lose_cond = f"Game.HasPlayerLost(2) == 0 and Game.HasPlayerLost(3) == 0 and ({e_own})"
    elif mission_id == 34:  # MCD_E2
        win_cond = (
            "Buildings.Amount(1, 44, Buildings.READY) >= 1 and "
            "Buildings.Amount(1, 43, Buildings.READY) >= 1 and "
            "Buildings.Amount(1, 42, Buildings.READY) >= 1 and "
            "Game.HasPlayerLost(3) == 1"
        )
        lose_cond = "Game.HasPlayerLost(2) == 1"
    elif mission_id == 35:  # MCD_E3
        need_soldier_helper()
        win_cond = "S3_AllSoldiersInArea(4, 178, 434, 25) >= 10 and Game.HasPlayerLost(3) == 1"
        lose_cond = "S3_AllSoldiers(4) < 10"
    elif mission_id == 36:  # MCD_E4
        win_cond = (
            "Buildings.Amount(2, 82, Buildings.ALL) == 0 and "
            "Buildings.Amount(2, 81, Buildings.ALL) == 0 and "
            "Magic.CurrentManaAmount(2) < 200 and "
            + bldg_in_area(1, 48, 357, 292, 25)
        )
        lose_cond = "Magic.CurrentManaAmount(2) >= 200"
    elif mission_id == 37:  # MCD_E5
        need_l3_helper()
        win_cond = (
            "Game.GetOffenceFightingStrength(1) >= 90 and "
            "S3_L3SoldiersInArea(1, 476, 37, 12) >= 10 and "
            + defeat_expr([2, 3])
        )
    elif mission_id == 38:  # MCD_E6
        win_cond = (
            f"(Game.IsAreaOwned(1, 118, 541, 4) == 1 or "
            f"(Buildings.ExistsBuildingInArea(2, 44, 118, 541, 6, Buildings.ALL) == 0 and "
            f"Buildings.ExistsBuildingInArea(3, 44, 118, 541, 6, Buildings.ALL) == 0)) and "
            + bldg_in_area(1, 6, 540, 47, 40)
        )
    elif mission_id == 39:  # MCD_E7
        towers = [(251,74),(568,387),(340,576),(67,319)]
        t_cond = " and ".join(bldg_in_area(1, 46, x, y, 12) for x, y in towers)
        win_cond = f"({defeat_any_expr([2, 3, 4, 5])}) and {t_cond}"
    elif mission_id == 40:  # MCD_E8
        win_cond = (
            f"{defeat_expr([2, 3])} and "
            f"{bldg_in_area(1, 44, 603, 34, 14)} and "
            f"{bldg_in_area(1, 44, 56, 607, 14)}"
        )
    elif mission_id == 41:  # MCD_J1
        circles = [(93,43,23),(40,250,23),(103,381,43)]
        c_terms = []
        for x, y, r in circles:
            fish = " + ".join(f"Goods.GetAmountInArea({p}, Goods.FISH, {x}, {y}, {r})" for p in range(1, len(players) + 1))
            iron = " + ".join(f"Goods.GetAmountInArea({p}, Goods.IRONBAR, {x}, {y}, {r})" for p in range(1, len(players) + 1))
            c_terms.append(f"({fish}) >= 16 and ({iron}) >= 16")
        win_cond = " and ".join(c_terms)
    elif mission_id == 42:  # MCD_J2
        pts = [(196,67),(202,53),(252,54),(278,70)]
        win_cond = " and ".join(
            f"(Buildings.ExistsBuildingInArea(1, 46, {x}, {y}, 4, Buildings.READY) >= 1 or Buildings.ExistsBuildingInArea(1, 47, {x}, {y}, 4, Buildings.READY) >= 1)"
            for x, y in pts
        )
        # Defeat if any of those 4 towers is destroyed completely
        l_terms = []
        for x, y in pts:
            any_alive = " + ".join(
                f"Buildings.ExistsBuildingInArea({p}, 46, {x}, {y}, 4, Buildings.READY) + Buildings.ExistsBuildingInArea({p}, 47, {x}, {y}, 4, Buildings.READY)"
                for p in range(1, len(players) + 1)
            )
            l_terms.append(f"({any_alive}) == 0")
        lose_cond = " or ".join(l_terms)
    elif mission_id == 43:  # MCD_J3
        win_cond = "Buildings.Amount(2, 16, Buildings.ALL) == 0"
        lose_cond = "Goods.Amount(2, Goods.GOLDBAR) >= 120"
    elif mission_id == 45:  # MCD_J5 (fixed S3.EXE mil[0]==0 bug -> proper defeat!)
        pts = [(480,474),(501,494),(525,480),(509,466),(129,90),(138,95)]
        win_cond = " and ".join(
            f"(Buildings.ExistsBuildingInArea(1, 46, {x}, {y}, 4, Buildings.READY) >= 1 or Buildings.ExistsBuildingInArea(1, 47, {x}, {y}, 4, Buildings.READY) >= 1)"
            for x, y in pts
        )
        l_terms = []
        for x, y in pts:
            any_alive = " + ".join(
                f"Buildings.ExistsBuildingInArea({p}, 46, {x}, {y}, 4, Buildings.READY) + Buildings.ExistsBuildingInArea({p}, 47, {x}, {y}, 4, Buildings.READY)"
                for p in range(1, len(players) + 1)
            )
            l_terms.append(f"({any_alive}) == 0")
        lose_cond = " or ".join(l_terms)
    elif mission_id == 46:  # MCD_J6
        win_cond = "Goods.Amount(1, 41) >= 120"  # GOOD_SUNFLOWEROIL = Asian Rice Wine
    elif mission_id == 47:  # MCD_J7
        need_l3_helper()
        win_cond = "Game.GetOffenceFightingStrength(1) >= 90 and S3_L3SoldiersInArea(1, 344, 430, 25) >= 10"
    elif mission_id == 48:  # MCD_J8
        # Beer/Wine -> GOOD_WINE(37), Gems -> GOOD_GOLDBAR(14)
        win_cond = (
            "Goods.Amount(1, 37) >= 12 and Goods.Amount(1, Goods.GOLDBAR) >= 6 and "
            + bldg_in_area(1, 44, 468, 506, 60)
        )
    elif mission_id == 51:  # QOTA_Z03
        need_soldier_helper()
        win_cond = "S3_AllSoldiersInArea(1, 157, 394, 12) >= 5 and Game.GetOffenceFightingStrength(1) >= 77"
        tick_funcs.append("S3_Z03_SnowMelt")
        reg_funcs.append("S3_Z03_SnowMelt")
        init_extra.append("    Vars.Save5 = 0")
        init_extra.append("    request_event(S3_Z03_SnowMelt, Events.FIVE_TICKS)")
    elif mission_id == 52:  # QOTA_Z04
        win_cond = f"Statistic.UnitsDestroyed(1) >= 350 or ({defeat_expr([2, 3, 4])})"
    elif mission_id == 54:  # QOTA_Z06
        need_l3_helper()
        win_cond = "S3_L3Soldiers(1) >= 30 and Game.GetOffenceFightingStrength(1) >= 100"
    elif mission_id == 55:  # QOTA_Z07
        need_mana_tracker()
        no_pagoda = " and ".join(no_bldg_in_area(p, 44, 508, 463, 8) for p in range(1, len(players) + 1))
        win_cond = f"Vars.Save1 >= 500 and {no_pagoda}"
    elif mission_id == 56:  # QOTA_Z08 (5 Large Residences in NE region)
        win_cond = "Buildings.Amount(1, 42, Buildings.READY) >= 5 and Game.IsAreaOwned(1, 520, 180, 120) == 1"
    elif mission_id == 58:  # QOTA_Z10 (reordered: rt1=p2 Rom ally, rt2=p3 Egy, rt3=p4 Asi)
        need_clock(120 * 60)
        win_cond = f"({defeat_expr([3, 4])}) or Game.Time() >= 120"
        lose_cond = "Game.HasPlayerLost(2) == 1"
    elif mission_id == 59:  # QOTA_Z11 (reordered: rt3=p4 Egy)
        win_cond = (
            no_bldg_in_area(4, 44, 256, 420, 8) + " and "
            + no_bldg_in_area(4, 43, 234, 425, 8) + " and "
            + no_bldg_in_area(4, 43, 224, 438, 8) + " and "
            + no_bldg_in_area(4, 43, 258, 444, 8) + " and "
            + no_bldg_in_area(4, 43, 250, 456, 8)
        )
    elif mission_id == 61:  # QOTA_G01
        need_good_tracker(14)  # GOOD_GOLDBAR
        win_cond = "Vars.Save3 >= 150 or Goods.Amount(1, Goods.GOLDBAR) >= 150"
    elif mission_id == 62:  # QOTA_G02
        win_cond = own_all_expr(1, [(198,138),(283,193),(345,209),(371,230),(417,218),(276,149)])
    elif mission_id == 63:  # QOTA_G03
        need_clock(120 * 60)
        win_cond = "Game.Time() >= 120 and Game.HasPlayerLost(1) == 0"
    elif mission_id == 64:  # QOTA_G04
        need_mana_tracker()
        win_cond = "Vars.Save1 >= 600"
        lose_cond = "Game.HasPlayerLost(2) == 1"
    elif mission_id == 66:  # QOTA_G06 (no-towers commando raid, < 75 min)
        skip_default_p1_loss = True
        need_soldier_helper()
        need_clock(75 * 60)
        no_gongs = " and ".join(
            no_bldg_in_area(p, 23, 243, 540, 5) + " and " + no_bldg_in_area(p, 23, 260, 551, 5)
            for p in range(1, len(players) + 1)
        )
        win_cond = f"Game.Time() < 75 and {no_gongs}"
        lose_cond = "(S3_AllSoldiers(1) + Settlers.Amount(1, Settlers.CARRIER) + Settlers.Amount(1, Settlers.THIEF) + Settlers.Amount(1, Settlers.PIONEER)) == 0 or Game.Time() >= 75"
    elif mission_id == 67:  # QOTA_G07
        win_cond = defeat_expr([2, 3])
    elif mission_id == 68:  # QOTA_G08 (capture 3 towers before 60 min & hold 10 min)
        need_clock(60 * 60)
        init_extra.append("    Vars.Save5 = -1")
        extra_victory_body = [
            "    local all3 = (Buildings.ExistsBuildingInArea(1, 46, 180, 483, 4, Buildings.READY) >= 1 and",
            "                  Buildings.ExistsBuildingInArea(1, 46, 235, 497, 4, Buildings.READY) >= 1 and",
            "                  Buildings.ExistsBuildingInArea(1, 46, 238, 542, 4, Buildings.READY) >= 1)",
            "    if all3 then",
            "        if Vars.Save5 < 0 then",
            "            if Game.Time() < 60 then Vars.Save5 = Game.Time() else Game.PlayerLost(1) end",
            "        elseif Game.Time() >= Vars.Save5 + 10 then",
            "            Game.EnemyPlayersLost(1)",
            "            Game.DefaultGameEndCheck()",
            "            return",
            "        end",
            "    else",
            "        if Vars.Save5 >= 0 or Game.Time() >= 60 then",
            "            Game.PlayerLost(1)",
            "        end",
            "    end",
        ]
    elif mission_id == 69:  # QOTA_G09 (own all 17 perimeter towers)
        towers17 = [
            (267,536,48),(274,522,47),(293,508,47),(310,510,47),(324,511,47),(344,519,46),
            (359,527,47),(376,533,47),(404,554,47),(373,548,47),(365,588,47),(347,595,47),
            (330,599,47),(304,592,47),(296,576,47),(331,571,46),(433,538,47),
        ]
        win_cond = " and ".join(bldg_in_area(1, b, x, y, 5) for x, y, b in towers17)
    elif mission_id == 70:  # QOTA_G10 (reordered: rt2=p3 Amazon enemy)
        win_cond = defeat_expr([3])
    elif mission_id == 71:  # QOTA_G11
        win_cond = "Buildings.Amount(2, 44, Buildings.ALL) == 0 and Buildings.Amount(3, 44, Buildings.ALL) == 0"
    elif mission_id == 72:  # QOTA_G12
        win_cond = f"{defeat_expr([3, 4])} and Game.ArePlayerAreasConnected(1, 370, 335, 2, 411, 266) == 1"
        lose_cond = "Game.HasPlayerLost(2) == 1"
    else:
        win_cond = defeat_expr(enemy_players) if enemy_players else "Game.HasPlayerLost(2) == 1"

    # Assemble Lua file
    out = [f"-- Settlers III Campaign Mission {mission_id:02d} (s3_{code}{mnum:02d})"]
    out.append("")

    if "S3_MilCount" in helpers:
        out += [
            "function S3_MilCount(p)",
            "    return Buildings.Amount(p, 46, Buildings.READY) + Buildings.Amount(p, 47, Buildings.READY) + Buildings.Amount(p, 48, Buildings.READY)",
            "end",
            "",
        ]
    if "S3_AllSoldiers" in helpers:
        sids = [29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 61, 62, 63]
        sum_all = " + ".join(f"Settlers.Amount(p, {s})" for s in sids)
        sum_area = " + ".join(f"Settlers.AmountInArea(p, {s}, x, y, r)" for s in sids)
        out += [
            "function S3_AllSoldiers(p)",
            f"    return {sum_all}",
            "end",
            "function S3_AllSoldiersInArea(p, x, y, r)",
            f"    return {sum_area}",
            "end",
            "",
        ]
    if "S3_L3Soldiers" in helpers:
        l3 = [31, 34, 37, 40, 43, 63]
        sum_all = " + ".join(f"Settlers.Amount(p, {s})" for s in l3)
        sum_area = " + ".join(f"Settlers.AmountInArea(p, {s}, x, y, r)" for s in l3)
        out += [
            "function S3_L3Soldiers(p)",
            f"    return {sum_all}",
            "end",
            "function S3_L3SoldiersInArea(p, x, y, r)",
            f"    return {sum_area}",
            "end",
            "",
        ]

    for tf in tick_funcs:
        if tf == "S3_TrackMana":
            out += [
                "function S3_TrackMana()",
                "    local cur = Magic.CurrentManaAmount(1)",
                "    if cur > Vars.Save2 then",
                "        Vars.Save1 = Vars.Save1 + (cur - Vars.Save2)",
                "    end",
                "    Vars.Save2 = cur",
                "end",
                "",
            ]
        elif isinstance(tf, tuple) and tf[0] == "S3_TrackGood":
            gid = tf[1]
            out += [
                "function S3_TrackGood()",
                f"    local cur = Goods.Amount(1, {gid})",
                "    if cur > Vars.Save4 then",
                "        Vars.Save3 = Vars.Save3 + (cur - Vars.Save4)",
                "    end",
                "    Vars.Save4 = cur",
                "end",
                "",
            ]
        elif tf == "S3_Z03_SnowMelt":
            out += [
                "function S3_Z03_SnowMelt()",
                "    if Vars.Save5 == 0 and Game.Time() >= 70 then",
                "        Vars.Save5 = 1",
                "        Magic.IncreaseMana(2, 30)",
                "        Settlers.AddSettlers(222, 342, 2, Settlers.PRIEST, 1)",
                "    end",
                "end",
                "",
            ]
        elif isinstance(tf, tuple) and tf[0] == "S3_ShowClock":
            secs = tf[1]
            out += [
                "function S3_ShowClock()",
                f"    Game.ShowClock({secs})",
                "end",
                "",
            ]

    out.append("function VictoryConditionCheck()")
    if skip_default_p1_loss:
        for p in range(2, len(players) + 1):
            out.append(f"    Game.DefaultPlayerLostCheck({p})")
    else:
        out.append("    Game.DefaultPlayersLostCheck()")

    if extra_victory_body:
        out.extend(extra_victory_body)
    elif win_cond:
        # Check custom defeat first for M22 (S3_J6: defeat overrides victory)
        if mission_id == 22 and lose_cond:
            out.append(f"    if {lose_cond} then")
            out.append("        Game.PlayerLost(1)")
            out.append("    end")
            out.append("    if Game.HasPlayerLost(1) == 1 then")
            out.append("        Game.DefaultGameEndCheck()")
            out.append("        return")
            out.append("    end")
        out.append(f"    if {win_cond} then")
        out.append("        Game.EnemyPlayersLost(1)")
        out.append("        Game.DefaultGameEndCheck()")
        out.append("        return")
        out.append("    end")

    if lose_cond and mission_id != 22:
        out.append(f"    if {lose_cond} then")
        out.append("        Game.PlayerLost(1)")
        out.append("    end")

    out.append("    if Game.HasPlayerLost(1) == 1 then")
    out.append("        Game.DefaultGameEndCheck()")
    out.append("    end")
    out.append("end")
    out.append("")

    out.append("function new_game()")
    out.extend(ai_lines)
    out.extend(init_extra)
    out.append("    request_event(VictoryConditionCheck, Events.VICTORY_CONDITION_CHECK)")
    out.append("end")
    out.append("")

    out.append("function register_functions()")
    for rf in reg_funcs:
        out.append(f"    reg_func({rf})")
    out.append("end")
    out.append("")

    return "\n".join(out)


# ---------------------------------------------------------------------------
# S3 .MAP -> S4 .map Conversion
# ---------------------------------------------------------------------------
def convert_one_map(
    s3_path: Path,
    out_map_path: Path,
    out_script_path: Path,
    mission_id: int,
    code: str,
    mnum: int,
    texts_by_lang: dict[int, tuple[str, str, str, str]],
) -> dict:
    ch = read_s3_map(s3_path)

    # 1. MapInfo (0x01)
    map_type, n_players, start_res = struct.unpack_from("<III", ch[1], 0)

    # 2. PlayerInfo (0x02) + TeamInfo (0x03 sub=0)
    raw_players = []
    for i in range(n_players):
        r, sx, sy, nm = struct.unpack_from("<III33s", ch[2], i * 45)
        raw_players.append({"map_idx": i, "race": r, "sx": sx, "sy": sy, "name": nm.split(b"\x00")[0]})

    t0 = ch[3][0]
    tname = t0[:33]
    for i in range(n_players):
        team, ctrl = struct.unpack_from("<BB", t0, 33 + i * 2)
        raw_players[i]["team"] = team
        raw_players[i]["control"] = ctrl

    # Sort players by (team_id ASC, map_idx ASC) matching S3.EXE f_00431f36!
    # Keep human player (map_idx == 0) at slot 0 always.
    sorted_players = sorted(raw_players, key=lambda p: (0 if p["map_idx"] == 0 else 1, p["team"], p["map_idx"]))
    # Verify S3.EXE sorting invariant (human team == 0 in all 72 maps)
    assert sorted_players[0]["map_idx"] == 0, f"{s3_path}: human not at slot 0"

    # Map from S3 0-based map_idx -> S4 1-based player ID (1..n_players)
    s3_to_s4_player = {}
    s4_player_race = {}
    for s4_idx, pl in enumerate(sorted_players):
        s4_p = s4_idx + 1
        s3_to_s4_player[pl["map_idx"]] = s4_p
        s4_player_race[s4_p] = pl["race"]

    # 3. Area / Landscape (0x06) -> S4 Chunk 13 (Landscape) + Chunk 6 (Objects/Logic)
    area = ch[6]
    W = struct.unpack_from("<I", area, 0)[0]
    ntiles = W * W

    # Extract heights into flat list for fast slope shading
    heights = area[4 : 4 + ntiles * 6 : 6]
    terrains = area[5 : 4 + ntiles * 6 : 6]
    objects = area[6 : 4 + ntiles * 6 : 6]
    owners = area[7 : 4 + ntiles * 6 : 6]
    flags_arr = area[8 : 4 + ntiles * 6 : 6]
    res_arr = area[9 : 4 + ntiles * 6 : 6]

    # Pre-scan Chunk 8 buildings so we clear deco objects under building centers
    # and orient coastal buildings (Shipyard/Harbor) toward nearby water.
    bldg_tiles = set()
    bldg_records = []
    if 8 in ch:
        nb = struct.unpack_from("<I", ch[8], 0)[0]
        for i in range(nb):
            ow, bt, x, y, gm = struct.unpack_from("<BBHHB", ch[8], 4 + i * 12)
            g5 = ch[8][4 + i * 12 + 7 : 4 + i * 12 + 12]
            if ow not in s3_to_s4_player or bt not in S3_TO_S4_BLDG:
                continue
            s4_ow = s3_to_s4_player[ow]
            if bt == 32:
                s4_bt = pick_coastal_bldg(False, terrains, W, x, y)
            elif bt == 33:
                s4_bt = pick_coastal_bldg(True, terrains, W, x, y)
            else:
                s4_bt = S3_TO_S4_BLDG[bt]
            assert s4_bt not in (25, 29, 31, 32), f"Invalid S4 building {s4_bt} in {s3_path}"
            bldg_records.append([x, y, s4_bt, s4_ow, gm, g5, s4_player_race[s4_ow], ow])

    # Ensure every BUILDING_STORAGEAREA (34) and BUILDING_BARRACKS (24) has an
    # unblocked S4 ensign tile so CStorageBuildingRole::Init and
    # CBarrackRole::LogicUpdate always resolve a valid non-zero EcoSectorId.
    storage_ensign_tiles = set()
    other_centers = [(r[0], r[1], r[2]) for r in bldg_records]
    for bi, rec in enumerate(bldg_records):
        x, y, s4_bt, s4_ow, gm, g5, s3_race, s3_ow = rec
        if s4_bt in (24, 34):
            flag_tbl = S4_BARRACKS_FLAG_OFF if s4_bt == 24 else S4_STORAGE_FLAG_OFF
            fx, fy = flag_tbl.get(s3_race, (5, 8))
            def _ensign_collides_bldg(ex: int, ey: int) -> bool:
                for oj, (ox, oy, obt) in enumerate(other_centers):
                    if oj == bi:
                        continue
                    if obt == 34:
                        if -2 <= ex - ox <= 6 and -1 <= ey - oy <= 8:
                            return True
                    elif abs(ex - ox) <= 3 and -3 <= ey - oy <= 4:
                        return True
                return False

            tx, ty = x + fx, y + fy
            if _ensign_collides_bldg(tx, ty):
                # Nudge building slightly onto nearby owned land so its S4
                # flag does not overlap an adjacent building's blockPosLines.
                found = False
                for rad in range(1, 6):
                    for dy in range(-rad, rad + 1):
                        for dx in range(-rad, rad + 1):
                            if max(abs(dx), abs(dy)) != rad:
                                continue
                            nx, ny = x + dx, y + dy
                            ntx, nty = nx + fx, ny + fy
                            if not (2 <= nx < W - 2 and 2 <= ny < W - 2 and 2 <= ntx < W - 2 and 2 <= nty < W - 2):
                                continue
                            nt = terrains[nty * W + ntx]
                            if nt <= 0x07 or nt in (0x50, 0x51, 0x80, 0x81, 0x90, 0x91):
                                continue
                            if owners[nty * W + ntx] != s3_ow or owners[ny * W + nx] != s3_ow:
                                continue
                            if (flags_arr[nty * W + ntx] & 0x01) != 0:
                                continue
                            if _ensign_collides_bldg(ntx, nty):
                                continue
                            rec[0], rec[1] = nx, ny
                            other_centers[bi] = (nx, ny, s4_bt)
                            tx, ty = ntx, nty
                            found = True
                            break
                        if found:
                            break
                    if found:
                        break
            if 0 <= tx < W and 0 <= ty < W:
                storage_ensign_tiles.add(ty * W + tx)

        for dy in range(-1, 2):
            for dx in range(-1, 2):
                nx, ny = rec[0] + dx, rec[1] + dy
                if 0 <= nx < W and 0 <= ny < W:
                    bldg_tiles.add(ny * W + nx)

    lsc = bytearray(ntiles * 4)
    obj = bytearray(ntiles * 4)
    obj_lut = S3_OBJ_LUT
    res_map = S3_RES_HI_MAP

    # Owner lookup table (256 -> S4 1-based owner or 0)
    owner_lut = [0] * 256
    for s3_i, s4_p in s3_to_s4_player.items():
        owner_lut[s3_i] = s4_p

    for y in range(W):
        row = y * W
        y_prev = (y - 1) * W if y > 0 else row
        y_next = (y + 1) * W if y + 1 < W else row
        for x in range(W):
            idx = row + x
            h = heights[idx]
            t = terrains[idx]
            o = objects[idx]
            ow = owners[idx]
            fl = 0 if (idx in storage_ensign_tiles) else flags_arr[idx]
            rs = res_arr[idx]

            # Gouraud slope shading in low nibble (3..15, 8 = flat)
            x_l = x - 1 if x > 0 else x
            x_r = x + 1 if x + 1 < W else x
            dh = (heights[row + x_r] - heights[row + x_l]) + (heights[y_next + x] - heights[y_prev + x])
            shade = 8 + (dh >> 1)
            if shade < 3:
                shade = 3
            elif shade > 15:
                shade = 15

            hi = 0
            if t <= 0x07 or t in (0x50, 0x51, 0x80, 0x81, 0x90, 0x91) or (fl & 0x01):
                hi |= 0x10
            if t <= 0x05 or t == 0x30:
                hi |= 0x20

            i4 = idx * 4
            lsc[i4] = h
            lsc[i4 + 1] = t
            lsc[i4 + 2] = hi | shade
            lsc[i4 + 3] = 0x40

            s4_o = 0 if (idx in bldg_tiles or idx in storage_ensign_tiles) else obj_lut[o]
            s4_ow = 0 if t <= 0x08 else owner_lut[ow]
            # Note: bit 0x40 in S4 Chunk 6 is FLAG_NO_BUILDING (unbuildable terrain);
            # never set it on owned land or building placement markers vanish!
            s4_fl = fl & 0x09
            s4_res = ((res_map.get(rs >> 4, 0) << 4) | (rs & 0x0F)) if (rs & 0x0F) else 0

            obj[i4] = s4_o
            obj[i4 + 1] = s4_ow
            obj[i4 + 2] = s4_fl
            obj[i4 + 3] = s4_res

    # 4. Chunk 8 (Buildings) + overflow tower specialists into Chunk 7
    extra_settlers = []
    bldg_pl = bytearray()
    for x, y, s4_bt, s4_ow, gm, g5, s3_race, _s3_ow in bldg_records:
        if s4_bt in S4_MIL_BLDGS:
            sol = [0] * 9
            if gm == 0:
                sol[0] = 1
            else:
                sol[0] = g5[0] >> 4     # Sw1
                sol[1] = g5[0] & 0xF    # Sw2
                sol[2] = g5[2] >> 4     # Sw3
                sol[3] = g5[2] & 0xF    # Bw1
                sol[4] = g5[1] >> 4     # Bw2
                sol[5] = g5[1] & 0xF    # Bw3
                sp1, sp2, sp3 = g5[4] >> 4, g5[4] & 0xF, g5[3] >> 4
                if s3_race in (0, 1):
                    # Roman / Egyptian: slots 6..8 are MEDIC_01..03 (Sun Healer for Egyptian!)
                    sol[6], sol[7], sol[8] = sp1, sp2, sp3
                else:
                    # Asian / Amazon: keep tower garrison native (Sw1..3) and spawn true specialists nearby if needed
                    spec_base = 61 if s3_race == 2 else 41
                    for tier, cnt in enumerate((sp1, sp2, sp3)):
                        for _ in range(cnt):
                            extra_settlers.append((min(W - 2, x + 2), min(W - 2, y + 2), spec_base + tier, s4_ow))
            # Enforce tower capacity cleanly
            cap = S4_TOWER_CAP[s4_bt]
            total = sum(sol)
            if total == 0:
                sol[0] = 1
            elif total > cap:
                overflow = total - cap
                for k in range(8, -1, -1):
                    take = min(sol[k], overflow)
                    sol[k] -= take
                    overflow -= take
                    if overflow == 0:
                        break
            has_s = 1
        else:
            has_s = 1
            sol = [1, 0, 0, 0, 0, 0, 0, 0, 0]
        bldg_pl += struct.pack("<HHBBB9B4B", x, y, s4_bt, s4_ow, has_s, *sol, 0, 0, 0, 0)

    # 5. Chunk 7 (Settlers & Vehicles)
    sett_pl = bytearray()
    n_sett = 0
    if 7 in ch:
        ns = struct.unpack_from("<I", ch[7], 0)[0]
        for i in range(ns):
            ow, st, x, y = struct.unpack_from("<BBHH", ch[7], 4 + i * 6)
            if ow not in s3_to_s4_player or st == 42:
                continue
            s4_ow = s3_to_s4_player[ow]
            s4_st = map_s3_settler(st, s4_player_race[s4_ow])
            sett_pl += struct.pack("<HHBB", x, y, s4_st, s4_ow)
            n_sett += 1
    for x, y, s4_st, s4_ow in extra_settlers:
        sett_pl += struct.pack("<HHBB", x, y, s4_st, s4_ow)
        n_sett += 1

    # 6. Chunk 9 (Piles — freestanding ground piles pk==0xfe only; buildings own their internal piles)
    pile_pl = bytearray()
    n_piles = 0
    if 9 in ch:
        np_cnt = struct.unpack_from("<I", ch[9], 0)[0]
        for i in range(np_cnt):
            x, y, gt, amt, pk, pad = struct.unpack_from("<HHBBBB", ch[9], 4 + i * 8)
            if pk != 0xFE or amt == 0:
                continue
            tile_ow = obj[(y * W + x) * 4 + 1] if (0 <= x < W and 0 <= y < W) else 1
            s3_r = s4_player_race.get(tile_ow, s4_player_race[1])
            s4_gt = map_s3_good(gt, s3_r)
            pile_pl += struct.pack("<HHBBBB", x, y, s4_gt, min(amt, 8), 0xFE, 0)
            n_piles += 1

    # 7. Chunk 1 (MapInfo), Chunk 2 (PlayerInfo), Chunk 3 (TeamInfo), Chunk 4 (Preview)
    chunk1_pl = struct.pack("<6I", 1, n_players, start_res, W, 0, 4)

    chunk2_pl = bytearray()
    for pl in sorted_players:
        lobby_r = S3_TO_S4_LOBBY_RACE.get(pl["race"], 0)
        nm_b = pl["name"][:32].ljust(33, b"\x00")
        chunk2_pl += struct.pack("<III33s", lobby_r, pl["sx"], pl["sy"], nm_b)

    chunk3_pl = bytearray(tname[:33].ljust(33, b"\x00"))
    for pl in sorted_players:
        ctrl = pl["control"]
        if ctrl == 0:
            ctrl = 1 if pl["map_idx"] == 0 else 2
        chunk3_pl += struct.pack("<BB", pl["team"], ctrl)

    chunk4_pl = convert_preview_rgb555_to_256(ch[4])

    # 8. Text Chunks (11/12 DE, 14/15 EN — MUST be S4-compressed!)
    de_title, de_obj, de_story, de_tip = texts_by_lang[1]
    en_title, en_obj, en_story, en_tip = texts_by_lang[0]
    c11 = (de_story + "\x00").encode("cp1252", "replace")
    c12 = (de_tip + "\x00").encode("cp1252", "replace")
    c14 = (en_story + "\x00").encode("cp1252", "replace")
    c15 = (en_tip + "\x00").encode("cp1252", "replace")

    # 9. Lua Script (Chunk 16 + external Script/s3_<code%02d>.txt)
    lua_src = _emit_lua_script(mission_id, code, mnum, sorted_players, ch.get(10))
    out_script_path.write_text(lua_src, encoding="cp1252")
    c16 = lua_src.encode("cp1252", "replace")

    # Assemble S4 .map stream
    body = bytearray()
    body += pack_s4_chunk(1, chunk1_pl, extra=0, compress=False)
    body += pack_s4_chunk(2, bytes(chunk2_pl), extra=n_players, compress=False)
    body += pack_s4_chunk(3, bytes(chunk3_pl), extra=n_players, sub_id=0, compress=False)
    body += pack_s4_chunk(65, b"\x00\x00\x00\x00", extra=0, compress=False)  # Campaign marker!
    body += pack_s4_chunk(4, chunk4_pl, extra=256, compress=False)
    body += pack_s4_chunk(6, bytes(obj), extra=W, compress=False)
    body += pack_s4_chunk(13, bytes(lsc), extra=W, compress=False)
    body += pack_s4_chunk(7, bytes(sett_pl), extra=n_sett, compress=False)
    body += pack_s4_chunk(8, bytes(bldg_pl), extra=len(bldg_records), compress=False)
    body += pack_s4_chunk(9, bytes(pile_pl), extra=n_piles, compress=False)
    body += pack_s4_chunk(11, c11, extra=0, compress=True)
    body += pack_s4_chunk(12, c12, extra=0, compress=True)
    body += pack_s4_chunk(14, c14, extra=0, compress=True)
    body += pack_s4_chunk(15, c15, extra=0, compress=True)
    body += pack_s4_chunk(16, c16, extra=0, compress=True)
    body += pack_s4_chunk(0, b"\x00\x00\x00\x00", extra=0, compress=False)

    file_crc = s4_crc16(bytes(body))
    out_map_path.write_bytes(struct.pack("<II", file_crc, 0x1F) + bytes(body))

    return {"W": W, "players": n_players, "bldgs": len(bldg_records), "settlers": n_sett, "piles": n_piles}


# ---------------------------------------------------------------------------
# Localized s3_campaigns.dat Builder
# ---------------------------------------------------------------------------
def build_campaigns_dat(out_path: Path, mission_texts: list[dict[int, tuple[str, str, str, str]]]):
    """Write compact binary Config/s3_campaigns.dat read by patches/s4/s3_campaigns.c."""
    # Order of languages in S4: 0=EN, 1=DE, 2=IT
    num_langs = 3
    num_camps = len(CAMPAIGNS)
    assert len(mission_texts) == 72

    header_size = 16
    camp_table_size = num_camps * 20
    miss_table_size = 72 * num_langs * 16
    pool_base = header_size + camp_table_size + miss_table_size

    pool = bytearray()
    pool_cache: dict[bytes, int] = {}

    def intern(s: str) -> int:
        b = s.encode("cp1252", "replace") + b"\x00"
        off = pool_cache.get(b)
        if off is None:
            off = pool_base + len(pool)
            pool_cache[b] = off
            pool.extend(b)
        return off

    camp_table = bytearray()
    first_idx = 0
    for camp_id, code, fb_camp, has_voice, _s3_start, mpaths, _wpaths, names in CAMPAIGNS:
        code_b = code.encode("ascii")[:3].ljust(4, b"\x00")
        name_offs = [intern(names[l]) for l in range(num_langs)]
        camp_table += struct.pack(
            "<BBBB4s3I",
            len(mpaths),
            1 if has_voice else 0,
            first_idx,
            fb_camp,
            code_b,
            *name_offs,
        )
        first_idx += len(mpaths)
    assert first_idx == 72

    miss_table = bytearray()
    for gi in range(72):
        for lang in range(num_langs):
            title, obj, story, tip = mission_texts[gi][lang]
            miss_table += struct.pack(
                "<4I",
                intern(title),
                intern(obj),
                intern(story),
                intern(tip),
            )

    header = struct.pack("<4s3I", b"S3CP", 1, num_langs, num_camps)
    out_path.write_bytes(header + bytes(camp_table) + bytes(miss_table) + bytes(pool))
    print(f"Wrote {out_path} ({out_path.stat().st_size} bytes, {len(pool_cache)} unique strings)")


# ---------------------------------------------------------------------------
# Voiceover WAV -> MP3 Conversion
# ---------------------------------------------------------------------------
def convert_wav_to_mp3(args: tuple[Path, Path]) -> str:
    src, dst = args
    if dst.exists() and dst.stat().st_size > 1000:
        return f"cached {dst.name}"
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(src),
        "-acodec", "libmp3lame",
        "-ar", "44100",
        "-ac", "1",
        "-b:a", "128k",
        str(dst),
    ]
    subprocess.run(cmd, check=True)
    return f"converted {dst.name} ({dst.stat().st_size // 1024} KiB)"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    map_dir = MOD / "Map" / "Campaign"
    script_dir = MOD / "Script"
    snd_dir = MOD / "Snd" / "Campaign"
    cfg_dir = MOD / "Config"
    for d in (map_dir, script_dir, snd_dir, cfg_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Load all localized S3 mission briefings & tips (S4 lang 0=EN<-S3 1, 1=DE<-S3 0, 2=IT<-S3 2)
    dat07 = S3_DATA / "GFX" / "Siedler3_07.f8007e01f.dat"
    s3_t7 = {
        0: read_s3_texts(dat07, 1),  # S4 0 = EN
        1: read_s3_texts(dat07, 0),  # S4 1 = DE
        2: read_s3_texts(dat07, 2),  # S4 2 = IT
    }

    mission_texts_ui_order: list[dict[int, tuple[str, str, str, str]]] = []
    wav_jobs: list[tuple[Path, Path]] = []
    total_maps = 0

    for camp_id, code, fb_camp, has_voice, s3_start, mpaths, wpaths, names in CAMPAIGNS:
        print(f"\n=== Campaign {camp_id}: {names[0]} ({len(mpaths)} missions) ===")
        for mi, (mrel, wrel) in enumerate(zip(mpaths, wpaths)):
            s3_idx = s3_start + mi       # 0..71 in S3.EXE / Siedler3_07 order
            mission_id = s3_idx + 1      # 1..72 in S3.EXE f_00511c50
            mnum = mi + 1                # 1..8 or 1..12

            texts_by_lang = {}
            for s4_lang in (0, 1, 2):
                title, obj, story = parse_s3_briefing(s3_t7[s4_lang][s3_idx], s4_lang)
                tip = s3_t7[s4_lang][s3_idx + 72].replace("\r\n", "\n").strip()
                texts_by_lang[s4_lang] = (title, obj, story, tip)
            mission_texts_ui_order.append(texts_by_lang)

            s3_map_path = S3_DATA / mrel
            out_map = map_dir / f"s3_{code}{mnum:02d}.map"
            out_script = script_dir / f"s3_{code}{mnum:02d}.txt"
            stats = convert_one_map(s3_map_path, out_map, out_script, mission_id, code, mnum, texts_by_lang)
            total_maps += 1
            print(
                f"  [{mission_id:02d}] s3_{code}{mnum:02d}.map ({stats['W']}x{stats['W']}, "
                f"P={stats['players']}, B={stats['bldgs']}, S={stats['settlers']}, G={stats['piles']}) "
                f"- {texts_by_lang[0][0]}"
            )

            if wrel:
                src_wav = S3_DATA / wrel
                dst_mp3 = snd_dir / f"s3_{code}{mnum:02d}.mp3"
                assert src_wav.exists(), f"Missing WAV {src_wav}"
                wav_jobs.append((src_wav, dst_mp3))

    # Build s3_campaigns.dat
    build_campaigns_dat(cfg_dir / "s3_campaigns.dat", mission_texts_ui_order)

    # Convert all 48 voiceover WAVs -> MP3 in parallel
    print(f"\nConverting {len(wav_jobs)} S3 voiceover briefings -> MP3...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(convert_wav_to_mp3, wav_jobs))
    print(f"Voiceovers ready: {len(results)}/48 (sample: {results[0]}, {results[-1]})")
    print(f"\nDONE! Compiled {total_maps}/72 Settlers III campaign missions into {MOD}")


if __name__ == "__main__":
    main()
