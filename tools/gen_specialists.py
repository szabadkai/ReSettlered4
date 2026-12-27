#!/usr/bin/env python3
"""
Generate bespoke isometric specialist sprites (6 directions x walk/fight/die, L1-L3),
custom Barracks/HUD specialist icons, and 30x24 S4-style Lobby Helmet Crests
for Egyptians (Sun Healer), Asians (Fire-Lance Cannoneer), and Amazons (Venom Huntress).

Uses weapon-free S3 settler skeletons (clean walk/body + player-colored torso + shadow)
so custom weapons, armor, headgear, and combat VFX have zero leftover bow/spear artifacts.
"""
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import s3_dat

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S3_DATA = os.environ.get("S3_DATA", os.path.join(os.path.dirname(BASE), "ReSettlered3", "game_data"))
S3_GFX = os.path.join(S3_DATA, "GFX")

# 6 S4 directions: 0=E, 1=SE, 2=SW, 3=W, 4=NW, 5=NE
DIR_VEC = [
    ( 1.00,  0.00),  # 0: East
    ( 0.58,  0.50),  # 1: SE
    (-0.58,  0.50),  # 2: SW
    (-1.00,  0.00),  # 3: West
    (-0.58, -0.45),  # 4: NW
    ( 0.58, -0.45),  # 5: NE
]


class Canvas:
    def __init__(self, w, h, ox, oy):
        self.w = w
        self.h = h
        self.ox = ox
        self.oy = oy
        self.px = [(0, 0, 0, 0)] * (w * h)

    def get(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.px[y * self.w + x]
        return (0, 0, 0, 0)

    def put(self, x, y, tag, r, g, b):
        if 0 <= x < self.w and 0 <= y < self.h:
            self.px[y * self.w + x] = (
                tag,
                max(0, min(255, int(r))),
                max(0, min(255, int(g))),
                max(0, min(255, int(b))),
            )

    def put_rgb(self, x, y, rgb):
        self.put(x, y, 2, rgb[0], rgb[1], rgb[2])

    def put_behind(self, x, y, tag, r, g, b):
        if 0 <= x < self.w and 0 <= y < self.h:
            if self.px[y * self.w + x][0] <= 1:
                self.put(x, y, tag, r, g, b)

    def line(self, x0, y0, x1, y1, rgb, outline=None, behind=False):
        dx = x1 - x0
        dy = y1 - y0
        steps = max(1, int(max(abs(dx), abs(dy)) * 1.6))
        pts = [(int(round(x0 + dx * (i / steps))), int(round(y0 + dy * (i / steps)))) for i in range(steps + 1)]
        if outline is not None:
            for px, py in pts:
                for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    if self.get(px + ox, py + oy)[0] <= 1:
                        self.put_rgb(px + ox, py + oy, outline)
        for px, py in pts:
            if behind:
                self.put_behind(px, py, 2, rgb[0], rgb[1], rgb[2])
            else:
                self.put_rgb(px, py, rgb)

    def thick_line(self, x0, y0, x1, y1, rgb, hi_rgb, outline=None, behind=False):
        self.line(x0, y0 + 1, x1, y1 + 1, rgb, outline, behind)
        self.line(x0, y0, x1, y1, hi_rgb, outline, behind)

    def disc(self, cx, cy, rad, rgb, outline=None, behind=False):
        r2 = rad * rad
        ro2 = (rad + 1.0) * (rad + 1.0)
        for y in range(int(math.floor(cy - rad - 1)), int(math.ceil(cy + rad + 1)) + 1):
            for x in range(int(math.floor(cx - rad - 1)), int(math.ceil(cx + rad + 1)) + 1):
                d2 = (x - cx) ** 2 + (y - cy) ** 2
                if d2 <= r2:
                    if behind:
                        self.put_behind(x, y, 2, rgb[0], rgb[1], rgb[2])
                    else:
                        self.put_rgb(x, y, rgb)
                elif outline is not None and d2 <= ro2:
                    if self.get(x, y)[0] <= 1:
                        self.put_rgb(x, y, outline)

    def add_glow(self, cx, cy, rad, rgb, strength=0.6):
        r2 = rad * rad
        for y in range(int(math.floor(cy - rad)), int(math.ceil(cy + rad)) + 1):
            for x in range(int(math.floor(cx - rad)), int(math.ceil(cx + rad)) + 1):
                d2 = (x - cx) ** 2 + (y - cy) ** 2
                if d2 > r2 or not (0 <= x < self.w and 0 <= y < self.h):
                    continue
                f = (1.0 - math.sqrt(d2) / max(0.01, rad)) * strength
                cur = self.px[y * self.w + x]
                if cur[0] == 2:
                    self.put(x, y, 2, min(255, int(cur[1] + rgb[0] * f)),
                             min(255, int(cur[2] + rgb[1] * f)),
                             min(255, int(cur[3] + rgb[2] * f)))
                elif cur[0] <= 1 and f > 0.25:
                    s = min(1.0, f * 1.4)
                    self.put(x, y, 2, int(rgb[0] * s), int(rgb[1] * s), int(rgb[2] * s))

    def save_raw(self, path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        out = bytearray(16 + self.w * self.h * 4)
        struct.pack_into("<4sHHhhI", out, 0, b"S4RW", self.w, self.h, self.ox, self.oy, 0)
        pos = 16
        for tag, r, g, b in self.px:
            out[pos] = tag; out[pos + 1] = r; out[pos + 2] = g; out[pos + 3] = b
            pos += 4
        with open(path, "wb") as f:
            f.write(out)

    def to_rgba(self, player_rgb=(228, 48, 36)):
        rgba = bytearray(self.w * self.h * 4)
        pr, pg, pb = player_rgb
        for i, (tag, r, g, b) in enumerate(self.px):
            di = i * 4
            if tag == 0:
                continue
            elif tag == 1:
                rgba[di + 3] = 110
            elif tag == 2:
                rgba[di] = r; rgba[di + 1] = g; rgba[di + 2] = b; rgba[di + 3] = 255
            elif tag == 3:
                t = (r >> 1) / 31.0
                if t <= 0.72:
                    k = 0.16 + (t / 0.72) * 0.84
                    tr, tg, tb = pr * k, pg * k, pb * k
                else:
                    k = (t - 0.72) / 0.28
                    tr = pr + (250 - pr) * k * 0.55
                    tg = pg + (250 - pg) * k * 0.55
                    tb = pb + (250 - pb) * k * 0.55
                rgba[di] = int(min(255, tr)); rgba[di + 1] = int(min(255, tg))
                rgba[di + 2] = int(min(255, tb)); rgba[di + 3] = 255
        return rgba


def load_s3_canvas(dat, bseq, tseq, sseq, fr, pad=14):
    bf = dat.decode_frame("body", bseq, fr) if bseq >= 0 else None
    tf = dat.decode_frame("torso", tseq, fr) if tseq >= 0 else None
    sf = dat.decode_frame("shadow", sseq, fr) if sseq >= 0 else None
    frames = [f for f in (sf, bf, tf) if f is not None]
    if not frames:
        return Canvas(32, 40, -16, -34)
    min_x = min(f.ox for f in frames) - pad
    min_y = min(f.oy for f in frames) - pad
    max_x = max(f.ox + f.w for f in frames) + pad
    max_y = max(f.oy + f.h for f in frames) + pad
    c = Canvas(max_x - min_x, max_y - min_y, min_x, min_y)
    if sf:
        dx, dy = sf.ox - min_x, sf.oy - min_y
        for y in range(sf.h):
            for x in range(sf.w):
                if sf.pixels[y * sf.w + x]:
                    c.put(dx + x, dy + y, 1, 0, 0, 0)
    if bf:
        dx, dy = bf.ox - min_x, bf.oy - min_y
        for y in range(bf.h):
            for x in range(bf.w):
                v = bf.pixels[y * bf.w + x]
                if v is not None:
                    r, g, b = s3_dat.rgb565_to_rgb888(v)
                    c.put(dx + x, dy + y, 2, r, g, b)
    if tf:
        dx, dy = tf.ox - min_x, tf.oy - min_y
        for y in range(tf.h):
            for x in range(tf.w):
                v = tf.pixels[y * tf.w + x]
                if v is not None:
                    c.put(dx + x, dy + y, 3, v, v, v)
    return c


def find_head_top(c, ax, ay):
    """Find top pixel of the head strictly in a narrow column around anchor x."""
    best_y = ay - 26
    for y in range(max(0, ay - 36), max(0, ay - 16)):
        for x in range(max(0, ax - 3), min(c.w, ax + 4)):
            if c.px[y * c.w + x][0] >= 2:
                return y
    return best_y


def generate_egypt_specialist(dat20, dat22, out_dir):
    """Egyptians: Sun Healer / Ankh Priest (MEDIC_01..03).
    Clean unarmed Egyptian walker base (S3_20 seq 0) + royal robes, Pharaoh Solar Crown,
    gleaming Golden Ankh Staff, and radiant Sun-Disk healing burst!
    """
    GOLD_HI  = (255, 236, 98)
    GOLD     = (224, 174, 38)
    GOLD_DK  = (138, 92, 16)
    OUTLINE  = (38, 24, 8)
    LAPIS    = (36, 96, 214)
    LINEN    = (244, 236, 206)
    LINEN_D  = (196, 184, 148)
    EMERALD  = (40, 214, 152)
    SUN_GLOW = (255, 224, 96)

    for tier in range(1, 4):
        for action in ("walk", "fight", "die"):
            n_dirs = 1 if action == "die" else 6
            n_fr = 12
            for s4_d in range(n_dirs):
                s3_d = (s4_d + 4) % 6
                vx, vy = DIR_VEC[s4_d]
                facing_back = s4_d in (4, 5)
                for fr in range(n_fr):
                    if action == "die":
                        c = load_s3_canvas(dat22, 32, 18, 18, min(21, fr * 2), pad=14)
                    else:
                        # For fight (healing cast), stand steadily on frame 0/1 with subtle sway
                        f_in = (s3_d * 12 + fr) if action == "walk" else (s3_d * 12 + (fr % 3))
                        c = load_s3_canvas(dat20, 0, 0, 0, f_in, pad=14)
                        ax, ay = -c.ox, -c.oy
                        head_y = find_head_top(c, ax, ay)
                        chest_y = head_y + 9
                        bob = int(round(math.sin(fr * math.pi / 6.0))) if action == "walk" else 0

                        # 1. White-gold priestly shoulder mantle / pectoral collar (distinct from carrier!)
                        if tier == 1:
                            c.line(ax - 4, chest_y, ax + 4, chest_y, LINEN, OUTLINE)
                            c.line(ax - 3, chest_y + 1, ax + 3, chest_y + 1, GOLD)
                        elif tier == 2:
                            c.line(ax - 5, chest_y - 1, ax + 5, chest_y - 1, GOLD_HI, OUTLINE)
                            c.line(ax - 4, chest_y, ax + 4, chest_y, LAPIS, OUTLINE)
                            c.line(ax - 3, chest_y + 1, ax + 3, chest_y + 1, GOLD)
                        else:
                            c.line(ax - 5, chest_y - 1, ax + 5, chest_y - 1, GOLD_HI, OUTLINE)
                            c.line(ax - 5, chest_y, ax + 5, chest_y, EMERALD, OUTLINE)
                            c.line(ax - 4, chest_y + 1, ax + 4, chest_y + 1, GOLD_HI)

                        # 2. Snug Pharaoh Nemes & Solar Crown right on the head (head_y)
                        if tier == 1:
                            # Crisp white linen nemes + gold brow band
                            c.line(ax - 4, head_y + 2, ax + 4, head_y + 2, LINEN_D, OUTLINE)
                            c.line(ax - 4, head_y + 1, ax + 4, head_y + 1, LINEN, OUTLINE)
                            c.line(ax - 3, head_y, ax + 3, head_y, GOLD_HI, OUTLINE)
                        elif tier == 2:
                            # Royal Lapis & Gold striped Pharaoh Nemes + gold cobra brow
                            c.line(ax - 5, head_y + 3, ax + 5, head_y + 3, LAPIS, OUTLINE)
                            c.line(ax - 5, head_y + 2, ax + 5, head_y + 2, GOLD, OUTLINE)
                            c.line(ax - 4, head_y + 1, ax + 4, head_y + 1, LAPIS, OUTLINE)
                            c.line(ax - 3, head_y, ax + 3, head_y, GOLD_HI, OUTLINE)
                            c.disc(ax, head_y - 1, 1.5, GOLD_HI, GOLD_DK)
                        else:
                            # L3: Royal Nemes + Towering Winged Sun-Disk Crown of Ra!
                            c.line(ax - 5, head_y + 3, ax + 5, head_y + 3, LAPIS, OUTLINE)
                            c.line(ax - 5, head_y + 2, ax + 5, head_y + 2, GOLD_HI, OUTLINE)
                            c.line(ax - 4, head_y + 1, ax + 4, head_y + 1, LAPIS, OUTLINE)
                            c.line(ax - 4, head_y, ax + 4, head_y, GOLD, OUTLINE)
                            # Golden crescent horns cupping blazing sun disc
                            c.line(ax - 4, head_y - 2, ax - 2, head_y, GOLD_HI, OUTLINE)
                            c.line(ax + 4, head_y - 2, ax + 2, head_y, GOLD_HI, OUTLINE)
                            c.disc(ax, head_y - 3, 2.3, GOLD_HI, GOLD_DK)
                            c.put_rgb(ax, head_y - 3, (255, 255, 224))

                        # 3. Gleaming Golden Ankh Staff held upright on the leading hand
                        cast_lift = int(round(4.5 * math.sin(fr * math.pi / 11.0))) if action == "fight" else 0
                        side_x = int(round(vx * 6.5)) + (2 if s4_d in (1, 5) else -2 if s4_d in (2, 4) else 0)
                        sx = ax + side_x
                        sy_bot = ay - 2 - cast_lift + bob
                        sy_top = sy_bot - (20 + tier * 2)
                        c.line(sx, sy_bot, sx, sy_top + 4, GOLD_DK, OUTLINE, behind=facing_back)
                        c.line(sx, sy_bot - 1, sx, sy_top + 5, GOLD, None, behind=facing_back)
                        # Ankh crossbar & loop
                        c.line(sx - 3, sy_top + 4, sx + 3, sy_top + 4, GOLD_HI, OUTLINE)
                        c.disc(sx, sy_top + 1, 2.2 + (0.4 if tier == 3 else 0.0), GOLD_HI, OUTLINE)
                        c.put_rgb(sx, sy_top + 1, EMERALD if tier >= 2 else (255, 252, 220))

                        # 4. Radiant Solar Healing Cast Aura during FIGHT!
                        if action == "fight" and 2 <= fr <= 10:
                            pulse = math.sin((fr - 2) * math.pi / 8.0)
                            rad = (4.5 + tier * 1.6) * (0.65 + 0.55 * pulse)
                            c.add_glow(sx, sy_top + 1, rad, SUN_GLOW, strength=0.8)
                            if fr % 2 == 0:
                                for ang in (0, 60, 120, 180, 240, 300):
                                    r_ray = 3.5 + tier
                                    c.put_rgb(sx + int(round(math.cos(math.radians(ang)) * r_ray)),
                                              sy_top + 1 + int(round(math.sin(math.radians(ang)) * r_ray)),
                                              (255, 252, 198))

                    c.save_raw(f"{out_dir}/egypt_spec{tier}_{action}_d{s4_d}_f{fr:02d}.raw")


def generate_asian_specialist(dat30, dat32, out_dir):
    """Asians: Fire-Lance / Hand-Cannoneer (BACKPACKCATAPULTIST_01..03).
    Clean unarmed Asian walker base (S3_30 seq 0) + samurai chest armor, strapped gunpowder
    keg/rocket pack on back, Kasa/Kabuto helm snug on head, aimed Hand-Cannon, & muzzle fire!
    """
    BAMBOO   = (184, 140, 62)
    BAMBOO_H = (224, 182, 92)
    BRONZE   = (188, 126, 42)
    BRONZE_H = (242, 188, 76)
    STEEL    = (146, 160, 178)
    STEEL_H  = (216, 226, 240)
    STEEL_DK = (62, 70, 82)
    GOLD_HI  = (255, 228, 82)
    CRIMSON  = (212, 42, 34)
    OUTLINE  = (26, 20, 16)
    FIRE1    = (255, 248, 168)
    FIRE2    = (255, 132, 24)
    FIRE3    = (224, 48, 16)

    for tier in range(1, 4):
        for action in ("walk", "fight", "die"):
            n_dirs = 1 if action == "die" else 6
            n_fr = 12
            for s4_d in range(n_dirs):
                s3_d = (s4_d + 4) % 6
                vx, vy = DIR_VEC[s4_d]
                facing_back = s4_d in (4, 5)
                for fr in range(n_fr):
                    if action == "die":
                        c = load_s3_canvas(dat32, 27, 18, 18, min(21, fr * 2), pad=14)
                    else:
                        f_in = (s3_d * 12 + fr) if action == "walk" else (s3_d * 12 + (fr % 2))
                        c = load_s3_canvas(dat30, 0, 0, 0, f_in, pad=14)
                        ax, ay = -c.ox, -c.oy
                        head_y = find_head_top(c, ax, ay)
                        chest_y = head_y + 10

                        # 1. Strapped Gunpowder Keg / Rocket Quiver on BACK (-vx, -vy)
                        bx = ax - int(round(vx * 5.2))
                        by = chest_y - 1 - int(round(vy * 2.0))
                        pack_col = BAMBOO if tier == 1 else CRIMSON
                        c.disc(bx, by, 3.0 + (0.6 if tier == 3 else 0.0), pack_col, OUTLINE, behind=(not facing_back))
                        c.line(bx - 2, by, bx + 2, by, GOLD_HI if tier >= 2 else STEEL_H, None, behind=(not facing_back))
                        if tier >= 2:
                            c.line(bx - 1, by - 2, bx - 1, by - 5 - tier, CRIMSON, OUTLINE, behind=(not facing_back))
                            c.put_rgb(bx - 1, by - 6 - tier, GOLD_HI)
                            if tier == 3:
                                c.line(bx + 2, by - 2, bx + 2, by - 7, CRIMSON, OUTLINE, behind=(not facing_back))
                                c.put_rgb(bx + 2, by - 8, GOLD_HI)

                        # 2. Samurai Pauldrons / Shoulder Armor
                        if tier >= 2:
                            arm_col = STEEL if tier == 2 else CRIMSON
                            c.line(ax - 5, chest_y - 2, ax + 5, chest_y - 2, arm_col, OUTLINE)
                            c.line(ax - 4, chest_y - 1, ax + 4, chest_y - 1, GOLD_HI if tier == 3 else STEEL_H)

                        # 3. Snug Headgear: L1 Straw Kasa, L2 Steel Kabuto, L3 Imperial Crimson-Gold Kabuto
                        if tier == 1:
                            c.line(ax - 7, head_y + 3, ax + 7, head_y + 3, (196, 160, 78), OUTLINE)
                            c.line(ax - 5, head_y + 2, ax + 5, head_y + 2, (224, 190, 106), OUTLINE)
                            c.line(ax - 3, head_y + 1, ax + 3, head_y + 1, (242, 212, 134), OUTLINE)
                            c.put_rgb(ax, head_y, (250, 228, 162))
                        elif tier == 2:
                            c.disc(ax, head_y + 2, 3.6, STEEL_DK, OUTLINE)
                            c.line(ax - 4, head_y + 3, ax + 4, head_y + 3, CRIMSON, OUTLINE)
                            c.line(ax - 3, head_y + 1, ax + 1, head_y + 1, STEEL_H)
                            c.line(ax - 3, head_y - 1, ax - 1, head_y + 1, GOLD_HI)
                            c.line(ax + 3, head_y - 1, ax + 1, head_y + 1, GOLD_HI)
                        else:
                            c.disc(ax, head_y + 2, 3.8, CRIMSON, OUTLINE)
                            c.line(ax - 5, head_y + 3, ax + 5, head_y + 3, GOLD_HI, OUTLINE)
                            c.line(ax - 5, head_y - 2, ax - 1, head_y + 1, GOLD_HI, OUTLINE)
                            c.line(ax + 5, head_y - 2, ax + 1, head_y + 1, GOLD_HI, OUTLINE)
                            c.put_rgb(ax, head_y, (255, 250, 190))

                        # 4. Aimed Fire-Lance / Bronze Hand-Cannon along exact facing vector!
                        recoil = -2.2 if (action == "fight" and fr in (6, 7)) else 0.0
                        blen = 11.5 + tier * 1.5
                        x_butt = ax + vx * (1.0 + recoil)
                        y_butt = chest_y + 2 + vy * (1.0 + recoil)
                        x_tip = x_butt + vx * blen
                        y_tip = y_butt + vy * blen - (1.8 if action == "fight" else 0.0)

                        b_dk = BAMBOO if tier == 1 else STEEL if tier == 2 else BRONZE
                        b_hi = BAMBOO_H if tier == 1 else STEEL_H if tier == 2 else BRONZE_H
                        c.thick_line(x_butt, y_butt, x_tip, y_tip, b_dk, b_hi, OUTLINE, behind=facing_back)
                        c.disc(x_tip, y_tip, 1.8 + (0.4 if tier == 3 else 0.0),
                               GOLD_HI if tier == 3 else STEEL_H, OUTLINE, behind=facing_back)
                        # Glowing fuse spark
                        c.put_rgb(int(round(x_butt + vx * 2)), int(round(y_butt + vy * 2 - 2)),
                                  FIRE1 if fr % 2 == 0 else FIRE2)

                        # 5. Explosive Muzzle Blast + Smoke during FIGHT (frames 5..10)!
                        if action == "fight" and 5 <= fr <= 10:
                            fx = x_tip + vx * 4.0
                            fy = y_tip + vy * 4.0
                            if fr in (5, 6, 7):
                                rad = (4.0 + tier * 1.0) if fr == 6 else (2.8 + tier * 0.6)
                                c.add_glow(fx, fy, rad + 2.5, FIRE3, strength=0.82)
                                c.disc(fx, fy, rad * 0.65, FIRE2)
                                c.disc(fx, fy, rad * 0.38, FIRE1)
                            else:
                                dy_s = (fr - 7) * 2.5
                                c.disc(fx + vx * 2.5, fy - dy_s, 2.8, (218, 218, 224), (112, 114, 122))

                    c.save_raw(f"{out_dir}/asian_spec{tier}_{action}_d{s4_d}_f{fr:02d}.raw")


def generate_amazon_specialist(dat40, dat42, out_dir):
    """Amazons: Venom Huntress / Blowpipe Warrior (BLOWGUNWARRIOR_01..03).
    Clean unarmed Amazon walker base (S3_40 seq 0) + vivid feathered crown, golden armlets,
    glowing emerald poison vial belt, long jade-tipped blowpipe, and emerald venom dart/mist!
    """
    BAMBOO   = (158, 138, 66)
    JADE     = (34, 204, 112)
    VENOM_HI = (140, 255, 122)
    VENOM_DK = (18, 118, 54)
    TEAL     = (32, 198, 190)
    GOLD_HI  = (255, 228, 86)
    OUTLINE  = (18, 30, 16)

    for tier in range(1, 4):
        for action in ("walk", "fight", "die"):
            n_dirs = 1 if action == "die" else 6
            n_fr = 12
            for s4_d in range(n_dirs):
                s3_d = (s4_d + 4) % 6
                vx, vy = DIR_VEC[s4_d]
                facing_back = s4_d in (4, 5)
                for fr in range(n_fr):
                    if action == "die":
                        c = load_s3_canvas(dat42, 25, 18, 18, min(21, fr * 2), pad=14)
                    else:
                        bf_tot = dat40.sequence_frame_count("body", 0)
                        fpd = max(1, bf_tot // 6)
                        if action == "walk":
                            s3_fr = s3_d * fpd + int(fr * fpd / n_fr)
                        else:
                            s3_fr = s3_d * fpd + (fr % 2)
                        c = load_s3_canvas(dat40, 0, 0, 0, s3_fr, pad=14)
                        ax, ay = -c.ox, -c.oy
                        head_y = find_head_top(c, ax, ay)
                        mouth_y = head_y + 6

                        # 1. Snug Feathered Jungle Crown right on the head (head_y)
                        if tier == 1:
                            c.line(ax - 3, head_y + 2, ax + 3, head_y + 2, JADE, OUTLINE)
                            c.line(ax - 3, head_y + 1, ax - 5, head_y - 2, JADE, OUTLINE)
                            c.line(ax + 3, head_y + 1, ax + 5, head_y - 2, TEAL, OUTLINE)
                        elif tier == 2:
                            c.line(ax - 4, head_y + 2, ax + 4, head_y + 2, GOLD_HI, OUTLINE)
                            c.line(ax - 3, head_y + 1, ax - 6, head_y - 3, JADE, OUTLINE)
                            c.line(ax, head_y + 1, ax, head_y - 4, VENOM_HI, OUTLINE)
                            c.line(ax + 3, head_y + 1, ax + 6, head_y - 3, TEAL, OUTLINE)
                        else:
                            # L3: Golden Winged-Serpent Tiara + lush emerald/gold plume fan
                            c.line(ax - 4, head_y + 2, ax + 4, head_y + 2, GOLD_HI, OUTLINE)
                            for fx, fy, col in [(-7, -4, JADE), (-4, -5, VENOM_HI), (0, -6, GOLD_HI), (4, -5, VENOM_HI), (7, -4, TEAL)]:
                                c.line(ax, head_y + 1, ax + fx, head_y + fy, col, OUTLINE)
                            # Golden shoulder sash
                            c.line(ax - 4, head_y + 9, ax + 4, head_y + 11, GOLD_HI)

                        # 2. Glowing Emerald Poison Vial on hip
                        c.disc(ax - int(round(vx * 3.0)), ay - 10, 1.8, VENOM_HI, VENOM_DK, behind=facing_back)

                        # 3. Long Emerald-Tipped Bamboo/Jade Blowpipe aimed cleanly along facing vector!
                        plen = 13.5 + tier * 1.5
                        x_mouth = ax + vx * 2.0
                        y_mouth = (mouth_y if action == "fight" else mouth_y + 3) + vy * 1.5
                        x_tip = x_mouth + vx * plen
                        y_tip = y_mouth + vy * plen
                        p_col = BAMBOO if tier == 1 else JADE if tier == 2 else GOLD_HI
                        c.line(x_mouth, y_mouth, x_tip, y_tip, p_col, OUTLINE, behind=facing_back)
                        c.disc(x_tip, y_tip, 1.4, VENOM_HI, VENOM_DK, behind=facing_back)

                        # 4. Luminous Emerald Venom Dart & Toxic Mist during FIGHT (frames 4..10)!
                        if action == "fight" and 4 <= fr <= 10:
                            prog = (fr - 4) / 6.0
                            dx_p = x_tip + vx * (2.5 + prog * 8.0)
                            dy_p = y_tip + vy * (2.5 + prog * 8.0)
                            c.add_glow(x_tip + vx * 2.0, y_tip + vy * 2.0, 3.8 + tier * 0.7, VENOM_HI, strength=0.72)
                            c.line(dx_p - vx * 3.0, dy_p - vy * 3.0, dx_p, dy_p, VENOM_HI, VENOM_DK)

                    c.save_raw(f"{out_dir}/amazon_spec{tier}_{action}_d{s4_d}_f{fr:02d}.raw")


def generate_lobby_helmets(out_dir):
    RIM = (206, 198, 152)
    OUT = (18, 16, 14)

    def _outline_and_rim(c):
        orig = list(c.px)
        for y in range(c.h):
            for x in range(c.w):
                if orig[y * c.w + x][0] == 0:
                    has_nb = any(0 <= x + ox < c.w and 0 <= y + oy < c.h and orig[(y + oy) * c.w + (x + ox)][0] == 2
                                 for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)))
                    if has_nb:
                        above = (y > 0 and orig[(y - 1) * c.w + x][0] == 2)
                        left = (x > 0 and orig[y * c.w + (x - 1)][0] == 2)
                        c.put_rgb(x, y, RIM if ((above or left) and y >= 14) else OUT)

    # 1. Egypt Pharaoh Nemes Headdress (30x24)
    eg = Canvas(30, 24, 0, 0)
    for y in range(2, 22):
        half = (6 + (y - 2) * 1.5) if y < 6 else (12 - (y - 6) * 0.25) if y < 14 else (10 - (y - 14) * 0.4)
        for x in range(int(15 - half), int(15 + half) + 1):
            if 11 <= y <= 19 and abs(x - 15) <= 4 - (y - 11) * 0.2:
                eg.put_rgb(x, y, (22, 18, 16)); continue
            if (y + (abs(x - 15) // 4)) % 2 == 0:
                col = (255, 224, 86) if (x < 14 and y < 12) else (222, 168, 36) if y < 17 else (132, 88, 18)
            else:
                col = (38, 92, 206) if (x < 16 and y < 15) else (20, 48, 128)
            eg.put_rgb(x, y, col)
    eg.line(15, 3, 15, 9, (255, 224, 86), OUT)
    eg.disc(15, 5, 1.6, (255, 244, 156), (132, 88, 18))
    eg.put_rgb(15, 5, (220, 42, 32))
    _outline_and_rim(eg)

    # 2. Asian Samurai Kabuto (30x24)
    as_h = Canvas(30, 24, 0, 0)
    for y in range(6, 16):
        half = math.sqrt(max(0.0, 1.0 - ((y - 14) / 8.5) ** 2)) * 9.0
        for x in range(int(15 - half), int(15 + half) + 1):
            col = (224, 232, 242) if (x < 13 and y < 12) else (146, 158, 174) if x < 17 else (68, 76, 88)
            as_h.put_rgb(x, y, col)
    for y in range(14, 21):
        half = 9 + (y - 14) * 0.75
        for x in range(int(15 - half), int(15 + half) + 1):
            if 15 <= y <= 20 and abs(x - 15) <= 5:
                as_h.put_rgb(x, y, (20, 16, 16)); continue
            as_h.put_rgb(x, y, (216, 162, 34) if y == 20 else (204, 40, 34) if y % 2 == 0 else (124, 22, 20))
    as_h.line(15, 11, 7, 3, (255, 228, 86), OUT); as_h.line(15, 12, 8, 5, (216, 162, 34))
    as_h.line(15, 11, 23, 3, (255, 228, 86), OUT); as_h.line(15, 12, 22, 5, (216, 162, 34))
    as_h.disc(15, 11, 2.0, (255, 228, 86), (124, 22, 20))
    _outline_and_rim(as_h)

    # 3. Amazon Golden Winged Tiara (30x24)
    am = Canvas(30, 24, 0, 0)
    for y in range(2, 11):
        for x in range(8, 22):
            if ((x - 15) / 6.5) ** 2 + ((y - 9) / 6.5) ** 2 <= 1.0 and y <= 9:
                am.put_rgb(x, y, (88, 244, 152) if (x < 14 and y < 6) else (34, 178, 96) if x < 18 else (18, 102, 52))
    for y in range(8, 21):
        half = 8.5 if y < 14 else 8.5 - (y - 14) * 0.4
        for x in range(int(15 - half), int(15 + half) + 1):
            if 13 <= y <= 20 and abs(x - 15) <= 4:
                am.put_rgb(x, y, (22, 18, 16)); continue
            am.put_rgb(x, y, (255, 234, 108) if (x < 13 and y < 14) else (224, 174, 44) if x < 18 else (140, 96, 20))
    am.line(7, 13, 2, 6, (255, 234, 108), OUT); am.line(7, 15, 3, 9, (224, 174, 44), OUT)
    am.line(23, 13, 28, 6, (255, 234, 108), OUT); am.line(23, 15, 27, 9, (224, 174, 44), OUT)
    am.disc(15, 11, 1.8, (232, 48, 72), (140, 96, 20)); am.put_rgb(14, 10, (255, 180, 190))
    _outline_and_rim(am)

    # 4. Settlers III Roman Imperial Galea with wide crimson crest & bold "III" (30x24)
    s3r = Canvas(30, 24, 0, 0)
    # Wide sweeping crimson Centurion transverse crest plume (y=1..8)
    for y in range(1, 9):
        half = 10.5 - abs(y - 4.0) * 0.65
        for x in range(int(15 - half), int(15 + half) + 1):
            if y == 1 and abs(x - 15) > 7:
                continue
            col = (248, 78, 56) if (y <= 4 and x < 16) else (204, 34, 28) if y <= 6 else (126, 18, 16)
            s3r.put_rgb(x, y, col)
    # Golden crest holder bar (y=8)
    for x in range(8, 23):
        s3r.put_rgb(x, 8, (255, 228, 102) if x < 16 else (206, 148, 34))
    # Warm bronze-gold Imperial Galea dome & neck/cheek guards (y=9..21)
    for y in range(9, 22):
        half = 8.5 if y < 15 else 9.0 - (y - 15) * 0.35
        for x in range(int(15 - half), int(15 + half) + 1):
            if 13 <= y <= 21 and abs(x - 15) <= 5:
                s3r.put_rgb(x, y, (26, 18, 16)); continue
            col = (252, 222, 112) if (x < 13 and y < 15) else (212, 154, 42) if x < 18 else (128, 82, 20)
            s3r.put_rgb(x, y, col)
    # Bold bright golden "III" numeral across the visor opening (x=11..19, y=14..20)
    GOLD_NUM = (255, 242, 148)
    for x in range(10, 21):
        s3r.put_rgb(x, 14, GOLD_NUM)
        s3r.put_rgb(x, 20, GOLD_NUM)
    for y in range(15, 20):
        for x in (11, 12, 15, 18, 19):
            s3r.put_rgb(x, y, GOLD_NUM if x in (11, 15, 18) else (228, 178, 52))
    _outline_and_rim(s3r)

    helms = [("lobby_egypt", eg), ("lobby_asian", as_h), ("lobby_amazon", am), ("lobby_s3roman", s3r)]
    for nm, cv in helms:
        cv.save_raw(f"{out_dir}/{nm}.raw")
    return helms


def make_specialist_hud_icons(raw_dir):
    icons = []
    for nation, pcol in [("egypt", (230, 170, 40)), ("asian", (215, 48, 38)), ("amazon", (46, 195, 110))]:
        for tier in (1, 2, 3):
            src_p = f"{raw_dir}/{nation}_spec{tier}_fight_d1_f06.raw"
            with open(src_p, "rb") as f:
                data = f.read()
            w, h, ox, oy = struct.unpack_from("<HHhh", data, 4)
            src = Canvas(w, h, ox, oy)
            for i in range(w * h):
                src.px[i] = tuple(data[16 + i * 4 : 20 + i * 4])
            x0, y0, x1, y1 = w, h, 0, 0
            for y in range(h):
                for x in range(w):
                    if src.px[y * w + x][0] >= 2:
                        if x < x0: x0 = x
                        if x > x1: x1 = x
                        if y < y0: y0 = y
                        if y > y1: y1 = y
            bw, bh = max(1, x1 - x0 + 1), max(1, y1 - y0 + 1)
            icon = Canvas(36, 36, 0, 0)
            for y in range(2, 34):
                for x in range(2, 34):
                    col = (118, 128, 140) if (y == 2 or x == 2) else (28, 32, 38) if (y == 33 or x == 33) else (52, 60, 72)
                    icon.put_rgb(x, y, col)
            rgba = src.to_rgba(pcol)
            sc = min(28.0 / bw, 28.0 / bh)
            dw, dh = int(bw * sc), int(bh * sc)
            px0, py0 = (36 - dw) // 2, (36 - dh) // 2
            for dy in range(dh):
                sy = y0 + min(bh - 1, int(dy / sc))
                for dx in range(dw):
                    sx = x0 + min(bw - 1, int(dx / sc))
                    si = (sy * w + sx) * 4
                    if rgba[si + 3] >= 200:
                        icon.put_rgb(px0 + dx, py0 + dy, (rgba[si], rgba[si + 1], rgba[si + 2]))
            for st in range(tier):
                icon.disc(6 + st * 6, 6, 1.6, (255, 232, 82), (40, 26, 8))
            icon.save_raw(f"{raw_dir}/icon_{nation}_spec{tier}.raw")
            icons.append((f"{nation} L{tier}", icon))
    return icons


def main():
    RAW_OUT = os.path.join(BASE, "s3_mod", "raw_specialists")
    SHEET_OUT = os.environ.get("S3_WORK", os.path.join(BASE, "build", "s3_sheets"))
    os.makedirs(RAW_OUT, exist_ok=True)
    os.makedirs(SHEET_OUT, exist_ok=True)

    d20 = s3_dat.S3Dat(f"{S3_GFX}/Siedler3_20.f8007e01f.dat")
    d22 = s3_dat.S3Dat(f"{S3_GFX}/Siedler3_22.f8007e01f.dat")
    d30 = s3_dat.S3Dat(f"{S3_GFX}/Siedler3_30.f8007e01f.dat")
    d32 = s3_dat.S3Dat(f"{S3_GFX}/Siedler3_32.f8007e01f.dat")
    d40 = s3_dat.S3Dat(f"{S3_GFX}/Siedler3_40.f8007e01f.dat")
    d42 = s3_dat.S3Dat(f"{S3_GFX}/siedler3_42.f8007e01f.dat")

    generate_egypt_specialist(d20, d22, RAW_OUT)
    generate_asian_specialist(d30, d32, RAW_OUT)
    generate_amazon_specialist(d40, d42, RAW_OUT)
    helms = generate_lobby_helmets(RAW_OUT)
    icons = make_specialist_hud_icons(RAW_OUT)

    # Render showcase PNG
    cw, ch = 128, 128
    all_rows = [
        ("egypt", 1, (228, 48, 36)), ("egypt", 2, (56, 100, 232)), ("egypt", 3, (236, 224, 38)),
        ("asian", 1, (228, 48, 36)), ("asian", 2, (44, 198, 64)), ("asian", 3, (184, 68, 220)),
        ("amazon", 1, (228, 48, 36)), ("amazon", 2, (40, 204, 198)), ("amazon", 3, (242, 142, 32)),
    ]
    cols_spec = [("walk", 1, 0), ("walk", 2, 3), ("walk", 0, 6), ("fight", 1, 6), ("fight", 2, 6), ("fight", 0, 6)]
    sw, sh = len(cols_spec) * cw, len(all_rows) * ch
    buf = bytearray(sw * sh * 4)
    for y in range(sh):
        for x in range(sw):
            i = (y * sw + x) * 4
            c = 46 if ((x // cw) + (y // ch)) % 2 == 0 else 58
            buf[i] = c; buf[i + 1] = c + 4; buf[i + 2] = c + 8; buf[i + 3] = 255
    for ri, (nat, tier, pcol) in enumerate(all_rows):
        for ci, (act, d, fr) in enumerate(cols_spec):
            p = f"{RAW_OUT}/{nat}_spec{tier}_{act}_d{d}_f{fr:02d}.raw"
            with open(p, "rb") as f:
                data = f.read()
            w, h, ox, oy = struct.unpack_from("<HHhh", data, 4)
            cv = Canvas(w, h, ox, oy)
            for i in range(w * h):
                cv.px[i] = tuple(data[16 + i * 4 : 20 + i * 4])
            rgba = cv.to_rgba(pcol)
            sc = 2
            ax = ci * cw + cw // 2 + ox * sc
            ay = ri * ch + int(ch * 0.78) + oy * sc
            for y in range(h):
                for x in range(w):
                    si = (y * w + x) * 4
                    a = rgba[si + 3]
                    if a == 0: continue
                    for dy in range(sc):
                        for dx in range(sc):
                            xx, yy = ax + x * sc + dx, ay + y * sc + dy
                            if 0 <= xx < sw and 0 <= yy < sh:
                                di = (yy * sw + xx) * 4
                                if a == 255: buf[di:di + 3] = rgba[si:si + 3]
                                else:
                                    inv = 255 - a
                                    for k in range(3): buf[di + k] = (rgba[si + k] * a + buf[di + k] * inv) >> 8
    s3_dat.write_png(f"{SHEET_OUT}/custom_specialists.png", sw, sh, buf)

    items = [(n, c, 4) for n, c in helms] + [(n, c, 3) for n, c in icons]
    lw, lh = len(items) * 144, 160
    lbuf = bytearray(lw * lh * 4)
    for i in range(0, len(lbuf), 4): lbuf[i:i + 4] = bytes([40, 44, 48, 255])
    for idx, (nm, cv, sc) in enumerate(items):
        rgba = cv.to_rgba()
        x0 = idx * 144 + (144 - cv.w * sc) // 2
        y0 = (lh - cv.h * sc) // 2
        for y in range(cv.h):
            for x in range(cv.w):
                si = (y * cv.w + x) * 4
                if rgba[si + 3] == 0: continue
                for dy in range(sc):
                    for dx in range(sc):
                        di = ((y0 + y * sc + dy) * lw + (x0 + x * sc + dx)) * 4
                        lbuf[di:di + 3] = rgba[si:si + 3]
    s3_dat.write_png(f"{SHEET_OUT}/custom_icons_and_helmets.png", lw, lh, lbuf)
    print("Regenerated clean specialist sprites + lobby helmets + HUD icons!")


if __name__ == "__main__":
    main()
