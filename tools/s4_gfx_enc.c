/*
 * s4_gfx_enc.c — Fast S3 (.dat) & custom RGBA (.raw) -> Settlers IV GFX compiler.
 *
 * Builds spec-exact S4 graphics sets:
 *   - Buildings (flag 0x3f, 12B sprite hdr, 1024B/2048B palettes)
 *   - Settlers  (flag 0x3a,  8B sprite hdr, 2048B/4096B palettes w/ 8 player colors)
 *   - Vehicles  (flag 0x09, 12B sprite hdr, 2048B/4096B palettes w/ 8 player colors)
 *   - GUI sets  (patch/append pictures in 0.* or 39.*: .gfx/.gil/.pil/.pa5/.pa6)
 *
 * Build: cc -O3 -Wall -o build/s4_gfx_enc tools/s4_gfx_enc.c -lm
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---------------- Binary I/O helpers ---------------- */
static uint16_t rd16(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static int16_t  rds16(const uint8_t *p) { return (int16_t)rd16(p); }
static uint32_t rd32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

typedef struct {
    uint8_t *data;
    size_t len;
    size_t cap;
} Buf;

static void buf_init(Buf *b) { b->data = NULL; b->len = 0; b->cap = 0; }
static void buf_free(Buf *b) { free(b->data); b->data = NULL; b->len = b->cap = 0; }
static void buf_reserve(Buf *b, size_t extra) {
    if (b->len + extra <= b->cap) return;
    size_t nc = b->cap ? b->cap * 2 : 4096;
    while (nc < b->len + extra) nc *= 2;
    b->data = (uint8_t *)realloc(b->data, nc);
    b->cap = nc;
}
static void buf_put8(Buf *b, uint8_t v) { buf_reserve(b, 1); b->data[b->len++] = v; }
static void buf_put16(Buf *b, uint16_t v) {
    buf_reserve(b, 2);
    b->data[b->len++] = (uint8_t)(v & 0xff);
    b->data[b->len++] = (uint8_t)(v >> 8);
}
static void buf_put32(Buf *b, uint32_t v) {
    buf_reserve(b, 4);
    b->data[b->len++] = (uint8_t)(v & 0xff);
    b->data[b->len++] = (uint8_t)((v >> 8) & 0xff);
    b->data[b->len++] = (uint8_t)((v >> 16) & 0xff);
    b->data[b->len++] = (uint8_t)(v >> 24);
}
static void buf_putbytes(Buf *b, const void *src, size_t n) {
    buf_reserve(b, n);
    memcpy(b->data + b->len, src, n);
    b->len += n;
}
static int write_file_buf(const char *path, const Buf *b) {
    FILE *f = fopen(path, "wb");
    if (!f) { perror(path); return -1; }
    if (b->len && fwrite(b->data, 1, b->len, f) != b->len) { fclose(f); return -1; }
    fclose(f);
    return 0;
}
static uint8_t *read_whole_file(const char *path, size_t *out_len) {
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "Cannot open %s\n", path); return NULL; }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *d = (uint8_t *)malloc((size_t)sz + 1);
    if (fread(d, 1, (size_t)sz, f) != (size_t)sz) { free(d); fclose(f); return NULL; }
    fclose(f);
    *out_len = (size_t)sz;
    return d;
}

/* ---------------- Color helpers ---------------- */
static inline void rgb565_to_888(uint16_t v, uint8_t *r, uint8_t *g, uint8_t *b) {
    uint8_t r5 = (v >> 11) & 31, g6 = (v >> 5) & 63, b5 = v & 31;
    *r = (uint8_t)((r5 << 3) | (r5 >> 2));
    *g = (uint8_t)((g6 << 2) | (g6 >> 4));
    *b = (uint8_t)((b5 << 3) | (b5 >> 2));
}
static inline uint16_t rgb888_to_565(uint8_t r, uint8_t g, uint8_t b) {
    return (uint16_t)(((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3));
}
static inline uint16_t rgb888_to_555(uint8_t r, uint8_t g, uint8_t b) {
    return (uint16_t)(((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3));
}
static inline uint16_t rgb888_to_4444(uint8_t r, uint8_t g, uint8_t b, uint8_t a) {
    return (uint16_t)(((a >> 4) << 12) | ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4));
}

/* ---------------- S3 .dat archive cache ---------------- */
typedef struct {
    char path[512];
    uint8_t *data;
    size_t len;
    uint32_t gui_off, body_off, torso_off, shadow_off;
    uint16_t gui_cnt, body_cnt, torso_cnt, shadow_cnt;
} S3Archive;

#define MAX_ARCHIVES 48
static S3Archive g_archives[MAX_ARCHIVES];
static int g_num_archives = 0;

static S3Archive *get_archive(const char *path) {
    for (int i = 0; i < g_num_archives; i++)
        if (strcmp(g_archives[i].path, path) == 0) return &g_archives[i];
    if (g_num_archives >= MAX_ARCHIVES) return NULL;
    size_t len = 0;
    uint8_t *d = read_whole_file(path, &len);
    if (!d) return NULL;
    S3Archive *a = &g_archives[g_num_archives++];
    strncpy(a->path, path, sizeof(a->path) - 1);
    a->data = d;
    a->len = len;
    a->gui_off    = rd32(d + 0x3c);
    a->body_off   = rd32(d + 0x40);
    a->torso_off  = rd32(d + 0x44);
    a->shadow_off = rd32(d + 0x48);
    a->gui_cnt    = (a->gui_off + 8 <= len) ? rd16(d + a->gui_off + 6) : 0;
    a->body_cnt   = (a->body_off + 8 <= len) ? rd16(d + a->body_off + 6) : 0;
    a->torso_cnt  = (a->torso_off + 8 <= len) ? rd16(d + a->torso_off + 6) : 0;
    a->shadow_cnt = (a->shadow_off + 8 <= len) ? rd16(d + a->shadow_off + 6) : 0;
    return a;
}

/* Composite pixel representation:
 *   tag == 0: transparent
 *   tag == 1: shadow
 *   tag == 2: opaque body RGB (r, g, b)
 *   tag == 3: player-color torso (lum 0..63 in r)
 */
typedef struct {
    uint8_t tag, r, g, b;
} Pix;

typedef struct {
    int w, h;
    int ox, oy; /* S3-style offset from anchor (usually negative: top-left relative to anchor) */
    Pix *px;
} Sprite;

static void sprite_free(Sprite *s) { free(s->px); s->px = NULL; s->w = s->h = 0; }

static int s3_decode_layer(S3Archive *a, int kind, int seq, int fr,
                           int *out_w, int *out_h, int *out_ox, int *out_oy, Pix **out_px) {
    /* kind: 0=body, 1=torso, 2=shadow, 3=gui */
    uint32_t sec_off = (kind == 0) ? a->body_off : (kind == 1) ? a->torso_off :
                       (kind == 2) ? a->shadow_off : a->gui_off;
    uint16_t sec_cnt = (kind == 0) ? a->body_cnt : (kind == 1) ? a->torso_cnt :
                       (kind == 2) ? a->shadow_cnt : a->gui_cnt;
    if (seq < 0 || seq >= sec_cnt) return 0;
    uint32_t off = rd32(a->data + sec_off + 8 + (size_t)seq * 4);
    if (off + 10 > a->len) return 0;
    uint32_t rle_pos;
    int w, h, ox, oy;
    if (kind == 3) {
        w  = rd16(a->data + off + 0);
        h  = rd16(a->data + off + 2);
        ox = rds16(a->data + off + 4);
        oy = rds16(a->data + off + 6);
        rle_pos = off + 10;
    } else {
        int fcnt = a->data[off + 7];
        if (fcnt <= 0) return 0;
        if (fr < 0) fr = 0;
        if (fr >= fcnt) fr = fr % fcnt;
        uint32_t f_rel = rd32(a->data + off + 8 + (size_t)fr * 4);
        uint32_t f_off = off + f_rel;
        if (f_off + 14 > a->len) return 0;
        w  = rd16(a->data + f_off + 4);
        h  = rd16(a->data + f_off + 6);
        ox = rds16(a->data + f_off + 8);
        oy = rds16(a->data + f_off + 10);
        if (kind == 0)
            rle_pos = (f_off + 14) & ~1u; /* 16-bit RGB565 is 2-byte aligned after 13B header */
        else
            rle_pos = f_off + 14;
    }
    if (w <= 0 || h <= 0 || w > 2048 || h > 2048) return 0;
    Pix *px = (Pix *)calloc((size_t)w * h, sizeof(Pix));
    int y = 0, x = 0;
    const uint8_t *d = a->data;
    size_t pos = rle_pos, n = a->len;
    while (y < h && pos + 2 <= n) {
        int cnt = d[pos];
        int b1 = d[pos + 1];
        pos += 2;
        int eol = (b1 & 0x80) != 0;
        int skip = b1 & 0x7f;
        x += skip;
        if (cnt > 0) {
            if (kind == 2) {
                for (int i = 0; i < cnt; i++, x++)
                    if (x >= 0 && x < w) px[(size_t)y * w + x].tag = 1;
            } else if (kind == 1) {
                if (pos + (size_t)cnt > n) break;
                for (int i = 0; i < cnt; i++, x++) {
                    uint8_t lum = d[pos++];
                    if (x >= 0 && x < w) {
                        Pix *p = &px[(size_t)y * w + x];
                        p->tag = 3; p->r = lum; p->g = lum; p->b = lum;
                    }
                }
            } else {
                if (pos + (size_t)cnt * 2 > n) break;
                for (int i = 0; i < cnt; i++, x++) {
                    uint16_t v = (uint16_t)(d[pos] | (d[pos + 1] << 8));
                    pos += 2;
                    if (x >= 0 && x < w) {
                        Pix *p = &px[(size_t)y * w + x];
                        p->tag = 2;
                        rgb565_to_888(v, &p->r, &p->g, &p->b);
                    }
                }
            }
        }
        if (eol) { y++; x = 0; }
    }
    *out_w = w; *out_h = h; *out_ox = ox; *out_oy = oy; *out_px = px;
    return 1;
}

static int s3_load_composite(const char *dat_path, int body_seq, int torso_seq, int shad_seq,
                             int fr, int is_gui, Sprite *out) {
    memset(out, 0, sizeof(*out));
    S3Archive *a = get_archive(dat_path);
    if (!a) return 0;
    int bw=0, bh=0, box=0, boy=0, tw=0, th=0, tox=0, toy=0, sw=0, sh=0, sox=0, soy=0;
    Pix *bp = NULL, *tp = NULL, *sp = NULL;
    int has_b = (body_seq >= 0) ? s3_decode_layer(a, is_gui ? 3 : 0, body_seq, fr, &bw, &bh, &box, &boy, &bp) : 0;
    int has_t = (!is_gui && torso_seq >= 0) ? s3_decode_layer(a, 1, torso_seq, fr, &tw, &th, &tox, &toy, &tp) : 0;
    int has_s = (!is_gui && shad_seq >= 0) ? s3_decode_layer(a, 2, shad_seq, fr, &sw, &sh, &sox, &soy, &sp) : 0;
    if (!has_b && !has_t && !has_s) return 0;

    int min_x = 100000, min_y = 100000, max_x = -100000, max_y = -100000;
    if (has_b) { if (box<min_x) min_x=box; if (boy<min_y) min_y=boy; if (box+bw>max_x) max_x=box+bw; if (boy+bh>max_y) max_y=boy+bh; }
    if (has_t) { if (tox<min_x) min_x=tox; if (toy<min_y) min_y=toy; if (tox+tw>max_x) max_x=tox+tw; if (toy+th>max_y) max_y=toy+th; }
    if (has_s) { if (sox<min_x) min_x=sox; if (soy<min_y) min_y=soy; if (sox+sw>max_x) max_x=sox+sw; if (soy+sh>max_y) max_y=soy+sh; }
    int W = max_x - min_x, H = max_y - min_y;
    if (W <= 0 || H <= 0) { free(bp); free(tp); free(sp); return 0; }
    Pix *dst = (Pix *)calloc((size_t)W * H, sizeof(Pix));
    if (has_s) {
        int dx = sox - min_x, dy = soy - min_y;
        for (int y = 0; y < sh; y++)
            for (int x = 0; x < sw; x++)
                if (sp[(size_t)y * sw + x].tag) dst[(size_t)(dy + y) * W + dx + x] = sp[(size_t)y * sw + x];
    }
    if (has_b) {
        int dx = box - min_x, dy = boy - min_y;
        for (int y = 0; y < bh; y++)
            for (int x = 0; x < bw; x++)
                if (bp[(size_t)y * bw + x].tag) dst[(size_t)(dy + y) * W + dx + x] = bp[(size_t)y * bw + x];
    }
    if (has_t) {
        int dx = tox - min_x, dy = toy - min_y;
        for (int y = 0; y < th; y++)
            for (int x = 0; x < tw; x++)
                if (tp[(size_t)y * tw + x].tag) dst[(size_t)(dy + y) * W + dx + x] = tp[(size_t)y * tw + x];
    }
    free(bp); free(tp); free(sp);
    out->w = W; out->h = H; out->ox = min_x; out->oy = min_y; out->px = dst;
    return 1;
}

/* Custom .raw sprite format:
 *   header (16 bytes): "S4RW" magic, u16 w, u16 h, int16 ox, int16 oy, u32 flags
 *   pixels: w*h * 4 bytes: (tag, r, g, b) — same Pix struct!
 *   (tag=0 transparent, tag=1 shadow, tag=2 opaque RGB, tag=3 player-color lum 0..63 in r)
 */
static int load_raw_sprite(const char *path, Sprite *out) {
    memset(out, 0, sizeof(*out));
    size_t len = 0;
    uint8_t *d = read_whole_file(path, &len);
    if (!d || len < 16 || memcmp(d, "S4RW", 4) != 0) { free(d); return 0; }
    int w = rd16(d + 4), h = rd16(d + 6);
    int ox = rds16(d + 8), oy = rds16(d + 10);
    if (len < 16 + (size_t)w * h * 4) { free(d); return 0; }
    Pix *px = (Pix *)malloc((size_t)w * h * sizeof(Pix));
    memcpy(px, d + 16, (size_t)w * h * 4);
    free(d);
    out->w = w; out->h = h; out->ox = ox; out->oy = oy; out->px = px;
    return 1;
}

/* ---------------- Native S4 settler template loader + S3 nation restyler ---------------- */
typedef struct {
    char key[512];
    uint8_t *gfx, *p46;
    uint32_t *jil, *dil, *gil, *pi4;
    size_t gfx_len, p46_len;
    int n_jil, n_dil, n_gil, n_pi4;
} S4TemplateSet;

#define MAX_S4_SETS 8
static S4TemplateSet g_s4_sets[MAX_S4_SETS];
static int g_num_s4_sets = 0;

static uint32_t *load_u32_table(const char *path, int *out_n) {
    size_t len = 0;
    uint8_t *d = read_whole_file(path, &len);
    if (!d || len < 20) { free(d); *out_n = 0; return NULL; }
    int n = (int)((len - 20) / 4);
    uint32_t *t = (uint32_t *)malloc((size_t)n * sizeof(uint32_t));
    for (int i = 0; i < n; i++) t[i] = rd32(d + 20 + (size_t)i * 4);
    free(d);
    *out_n = n;
    return t;
}

static S4TemplateSet *get_s4_set(const char *gfx_path, const char *idx_pref) {
    for (int i = 0; i < g_num_s4_sets; i++)
        if (strcmp(g_s4_sets[i].key, gfx_path) == 0) return &g_s4_sets[i];
    if (g_num_s4_sets >= MAX_S4_SETS) return NULL;
    S4TemplateSet *s = &g_s4_sets[g_num_s4_sets];
    memset(s, 0, sizeof(*s));
    strncpy(s->key, gfx_path, sizeof(s->key) - 1);
    s->gfx = read_whole_file(gfx_path, &s->gfx_len);
    char pbuf[600];
    snprintf(pbuf, sizeof(pbuf), "%s.p46", idx_pref); s->p46 = read_whole_file(pbuf, &s->p46_len);
    snprintf(pbuf, sizeof(pbuf), "%s.jil", idx_pref); s->jil = load_u32_table(pbuf, &s->n_jil);
    snprintf(pbuf, sizeof(pbuf), "%s.dil", idx_pref); s->dil = load_u32_table(pbuf, &s->n_dil);
    snprintf(pbuf, sizeof(pbuf), "%s.gil", idx_pref); s->gil = load_u32_table(pbuf, &s->n_gil);
    snprintf(pbuf, sizeof(pbuf), "%s.pi4", idx_pref); s->pi4 = load_u32_table(pbuf, &s->n_pi4);
    if (!s->gfx || !s->p46 || !s->jil || !s->dil || !s->gil || !s->pi4) return NULL;
    g_num_s4_sets++;
    return s;
}

static inline uint8_t cl8(double v) {
    int iv = (int)llround(v);
    return (uint8_t)(iv < 0 ? 0 : (iv > 255 ? 255 : iv));
}

static void s4_restyle_sprite(Sprite *sp, const char *style) {
    if (!style || !style[0] || strcmp(style, "none") == 0) return;
    int W = sp->w, H = sp->h, ox = sp->ox, oy = sp->oy;
    int ymin = H, ymax = 0;
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++)
            if (sp->px[(size_t)y * W + x].tag >= 2) {
                if (y < ymin) ymin = y;
                if (y > ymax) ymax = y;
            }
    if (ymin > ymax) return;

    int is_roman  = (strncmp(style, "roman", 5) == 0);
    int is_egypt  = (strncmp(style, "egypt", 5) == 0);
    int is_asian  = (strncmp(style, "asian", 5) == 0);
    int is_amazon = (strncmp(style, "amazon", 6) == 0);

    for (int y = 0; y < H; y++) {
        int yrel = y + oy; /* relative to feet anchor (0,0): head is at yrel <= -27 */
        for (int x = 0; x < W; x++) {
            Pix *p = &sp->px[(size_t)y * W + x];
            if (p->tag != 2) continue;
            int xrel = x + ox;
            int r = p->r, g = p->g, b = p->b;
            int lum = (r * 3 + g * 6 + b) / 10;
            int drg = abs(r - g), dgb = abs(g - b), drb = abs(r - b);
            int is_steel = (drg < 18 && dgb < 18 && drb < 18 && lum > 105);
            int is_skin = (r > 105 && g > 58 && b > 32 && r > g + 10 && g > b + 3 && (r - b) < 118);
            int is_bgw = (strncmp(style, "amazon_bgw", 10) == 0);
            int in_head = (yrel <= -27 && yrel >= -45 && abs(xrel) <= 14 && !is_steel);
            int in_plume = (is_bgw && yrel < -39 && abs(xrel) <= 14);

            if (is_roman) {
                r = cl8(r * 1.05); g = cl8(g * 0.98); b = cl8(b * 0.90);
                if (strcmp(style, "roman_med2") == 0 && in_head && !is_skin && lum > 85) {
                    r = cl8(lum * 1.06 + 15); g = cl8(lum * 1.08 + 15); b = cl8(lum * 1.12 + 18);
                } else if (strcmp(style, "roman_med3") == 0 && in_head && !is_skin && lum > 75) {
                    r = cl8(lum * 1.25 + 35); g = cl8(lum * 1.02 + 20); b = cl8(lum * 0.28 + 5);
                }
            } else if (is_egypt) {
                if (is_skin) {
                    r = cl8(r * 0.96); g = cl8(g * 0.80); b = cl8(b * 0.62);
                } else if (in_head) {
                    if (strcmp(style, "egypt_med3") == 0) {
                        if ((y % 3) == 0) { r = cl8(lum*0.25+20); g = cl8(lum*0.45+35); b = cl8(lum*0.95+80); }
                        else { r = cl8(lum*1.25+55); g = cl8(lum*1.02+35); b = cl8(lum*0.25+10); }
                    } else if (strcmp(style, "egypt_med2") == 0 || strcmp(style, "egypt_sa") == 0) {
                        if ((y % 2) == 0) { r = cl8(lum*0.25+25); g = cl8(lum*0.48+40); b = cl8(lum*0.98+85); }
                        else { r = cl8(lum*1.05+75); g = cl8(lum*1.00+65); b = cl8(lum*0.85+50); }
                    } else {
                        if (yrel == -41 || yrel == -40) { r = cl8(lum*0.25+25); g = cl8(lum*0.45+40); b = cl8(lum*0.95+85); }
                        else { r = cl8(lum*0.85+95); g = cl8(lum*0.83+90); b = cl8(lum*0.78+82); }
                    }
                } else {
                    r = cl8(r * 1.06); g = cl8(g * 0.97); b = cl8(b * 0.84);
                }
            } else if (is_asian) {
                if (is_skin) {
                    r = cl8(r * 1.02); g = cl8(g * 0.94); b = cl8(b * 0.72);
                } else if (in_head) {
                    if (strcmp(style, "asian_sa") == 0) {
                        r = cl8(lum*0.38+10); g = cl8(lum*0.40+12); b = cl8(lum*0.46+16);
                    } else if (strcmp(style, "asian_ga") == 0) {
                        r = cl8(lum*0.42+8); g = cl8(lum*0.38+8); b = cl8(lum*0.36+8); /* dark Asian hair */
                    } else if (strcmp(style, "asian_bcl2") == 0) {
                        if (yrel > -36) { r = cl8(lum*1.2+40); g = cl8(lum*0.95+25); b = cl8(lum*0.3+10); }
                        else { r = cl8(lum*0.55+25); g = cl8(lum*0.58+28); b = cl8(lum*0.66+35); }
                    } else if (strcmp(style, "asian_bcl3") == 0) {
                        if (((x + y) % 4) == 0 || yrel <= -43) { r = cl8(lum*1.25+55); g = cl8(lum*1.00+30); b = cl8(lum*0.22+8); }
                        else { r = cl8(lum*1.05+45); g = cl8(lum*0.25+10); b = cl8(lum*0.22+10); }
                    } else {
                        /* Iconic golden bamboo straw hat */
                        r = cl8(lum*1.15+65); g = cl8(lum*0.92+40); b = cl8(lum*0.35+12);
                    }
                } else {
                    r = cl8(r * 1.04); g = cl8(g * 0.96); b = cl8(b * 0.82);
                }
            } else if (is_amazon) {
                if (is_skin) {
                    if (is_bgw && yrel >= -26 && yrel <= -18 && abs(xrel) <= 7) {
                        /* Subtle silver-bronze Amazon breastplate strap over bare Mayan chest */
                        r = cl8(lum * 0.92 + 32); g = cl8(lum * 0.88 + 28); b = cl8(lum * 0.86 + 26);
                    } else {
                        r = cl8(r * 1.04); g = cl8(g * 0.94); b = cl8(b * 0.84);
                    }
                } else if (in_plume) {
                    if (strcmp(style, "amazon_bgw3") == 0) {
                        r = cl8(lum*1.25+35); g = cl8(lum*1.05+20); b = cl8(lum*0.25+5);
                    } else {
                        r = cl8(lum*0.25+15); g = cl8(lum*1.05+45); b = cl8(lum*0.55+25);
                    }
                } else if (in_head) {
                    if (g > r + 14) {
                        r = cl8(lum*0.25+15); g = cl8(lum*1.05+45); b = cl8(lum*0.55+25);
                    } else if (strcmp(style, "amazon_bgw2") == 0) {
                        r = cl8(lum*1.15+60); g = cl8(lum*0.92+40); b = cl8(lum*0.30+10); /* blonde */
                    } else {
                        r = cl8(lum*1.10+50); g = cl8(lum*0.52+18); b = cl8(lum*0.22+8);  /* auburn */
                    }
                } else {
                    r = cl8(r * 1.06); g = cl8(g * 0.96); b = cl8(b * 0.84);
                }
            }
            p->r = (uint8_t)r; p->g = (uint8_t)g; p->b = (uint8_t)b;
        }
    }
}

static int s4_load_template(const char *gfx_path, const char *idx_pref,
                            int jil_idx, int s4_dir, int fr, const char *style, Sprite *out) {
    memset(out, 0, sizeof(*out));
    S4TemplateSet *s = get_s4_set(gfx_path, idx_pref);
    if (!s || jil_idx < 0 || jil_idx >= s->n_jil || s->jil[jil_idx] < 20) return 0;
    int d0 = (int)((s->jil[jil_idx] - 20) / 4);
    if (d0 + s4_dir >= s->n_dil || s->dil[d0 + s4_dir] < 20) return 0;
    int g0 = (int)((s->dil[d0 + s4_dir] - 20) / 4);
    int next_g = s->n_gil;
    for (int k = d0 + s4_dir + 1; k < s->n_dil; k++) {
        if (s->dil[k] >= 20) { next_g = (int)((s->dil[k] - 20) / 4); break; }
    }
    int nf = next_g - g0;
    if (nf <= 0) return 0;
    if (fr < 0) fr = 0;
    uint32_t off = s->gil[g0 + (fr % nf)];
    if (off + 8 > s->gfx_len) return 0;
    int w = s->gfx[off], h = s->gfx[off + 1];
    int lx = (int8_t)s->gfx[off + 2], ly = (int8_t)s->gfx[off + 3];
    if (w <= 0 || h <= 0) return 0;

    uint32_t poff = (jil_idx < s->n_pi4) ? s->pi4[jil_idx] : 0;
    if (poff < 20 || poff + 1024 > s->p46_len) return 0;
    uint8_t b0[192][3], b1_p0[32][3];
    for (int i = 0; i < 192; i++)
        rgb565_to_888(rd16(s->p46 + poff + (size_t)i * 2), &b0[i][0], &b0[i][1], &b0[i][2]);
    for (int i = 0; i < 32; i++)
        rgb565_to_888(rd16(s->p46 + poff + 512 + (size_t)i * 2), &b1_p0[i][0], &b1_p0[i][1], &b1_p0[i][2]);

    size_t total = (size_t)w * h;
    Pix *px = (Pix *)calloc(total, sizeof(Pix));
    size_t pos = off + 8, idx = 0;
    while (idx < total && pos < s->gfx_len) {
        uint8_t bv = s->gfx[pos++];
        if (bv == 0) {
            if (pos >= s->gfx_len) break;
            idx += s->gfx[pos++];
        } else if (bv == 1) {
            if (pos >= s->gfx_len) break;
            uint8_t run = s->gfx[pos++];
            if (run == 0) break;
            for (int i = 0; i < run && idx < total; i++) px[idx++].tag = 1;
        } else if (bv < 192) {
            px[idx].tag = 2;
            px[idx].r = b0[bv][0]; px[idx].g = b0[bv][1]; px[idx].b = b0[bv][2];
            idx++;
        } else if (bv < 224) {
            /* Global 32-step player color ramp (192..223 -> lum 0..63) */
            uint8_t lum = (uint8_t)((bv - 192) * 2 + 1);
            if (lum > 63) lum = 63;
            px[idx].tag = 3; px[idx].r = px[idx].g = px[idx].b = lum;
            idx++;
        } else {
            uint8_t pr = b1_p0[bv - 224][0], pg = b1_p0[bv - 224][1], pb = b1_p0[bv - 224][2];
            if (pr > pg + 22 && pr > pb + 22) {
                uint8_t lum = (uint8_t)(((int)pr * 63) / 230);
                if (lum > 63) lum = 63;
                px[idx].tag = 3; px[idx].r = px[idx].g = px[idx].b = lum;
            } else {
                px[idx].tag = 2; px[idx].r = pr; px[idx].g = pg; px[idx].b = pb;
            }
            idx++;
        }
    }
    out->w = w; out->h = h; out->ox = -lx; out->oy = -ly; out->px = px;
    s4_restyle_sprite(out, style);
    return 1;
}

/* ---------------- Edge-preserving sprite scaler ---------------- */
static inline int pix_eq(Pix a, Pix b) {
    if (a.tag != b.tag) return 0;
    if (a.tag <= 1) return 1;
    int dr = (int)a.r - (int)b.r, dg = (int)a.g - (int)b.g, db = (int)a.b - (int)b.b;
    return (dr*dr + dg*dg + db*db) < 600;
}

/* Scale2x (EPX) doubling to keep crisp pixel-art diagonals */
static Sprite sprite_scale2x(const Sprite *src) {
    Sprite dst;
    dst.w = src->w * 2; dst.h = src->h * 2;
    dst.ox = src->ox * 2; dst.oy = src->oy * 2;
    dst.px = (Pix *)calloc((size_t)dst.w * dst.h, sizeof(Pix));
    int W = src->w, H = src->h;
    for (int y = 0; y < H; y++) {
        for (int x = 0; x < W; x++) {
            Pix P = src->px[(size_t)y * W + x];
            Pix A = (y > 0) ? src->px[(size_t)(y - 1) * W + x] : (Pix){0,0,0,0};
            Pix B = (x + 1 < W) ? src->px[(size_t)y * W + x + 1] : (Pix){0,0,0,0};
            Pix C = (x > 0) ? src->px[(size_t)y * W + x - 1] : (Pix){0,0,0,0};
            Pix D = (y + 1 < H) ? src->px[(size_t)(y + 1) * W + x] : (Pix){0,0,0,0};
            Pix e0 = P, e1 = P, e2 = P, e3 = P;
            if (!pix_eq(A, D) && !pix_eq(C, B)) {
                if (pix_eq(C, A)) e0 = A;
                if (pix_eq(A, B)) e1 = B;
                if (pix_eq(D, C)) e2 = C;
                if (pix_eq(B, D)) e3 = D;
            }
            dst.px[(size_t)(y * 2) * dst.w + x * 2]         = e0;
            dst.px[(size_t)(y * 2) * dst.w + x * 2 + 1]     = e1;
            dst.px[(size_t)(y * 2 + 1) * dst.w + x * 2]     = e2;
            dst.px[(size_t)(y * 2 + 1) * dst.w + x * 2 + 1] = e3;
        }
    }
    return dst;
}

/* Crisp scale by factor `scale` (uses Scale2x + majority/nearest downsample for ~1.5x!) */
static Sprite sprite_scale(const Sprite *src, double scale, int max_wh) {
    if (fabs(scale - 1.0) < 0.01 && src->w <= max_wh && src->h <= max_wh) {
        Sprite c = *src;
        c.px = (Pix *)malloc((size_t)src->w * src->h * sizeof(Pix));
        memcpy(c.px, src->px, (size_t)src->w * src->h * sizeof(Pix));
        return c;
    }
    int dw = (int)llround(src->w * scale);
    int dh = (int)llround(src->h * scale);
    if (dw < 1) dw = 1;
    if (dh < 1) dh = 1;
    if (dw > max_wh || dh > max_wh) {
        double clamp_s = (double)max_wh / (double)(dw > dh ? dw : dh);
        scale *= clamp_s;
        dw = (int)llround(src->w * scale);
        dh = (int)llround(src->h * scale);
        if (dw < 1) dw = 1;
        if (dh < 1) dh = 1;
        if (dw > max_wh) dw = max_wh;
        if (dh > max_wh) dh = max_wh;
    }
    Sprite s2 = (scale > 1.05 && scale <= 2.1) ? sprite_scale2x(src) : (Sprite){0};
    const Sprite *base = s2.px ? &s2 : src;
    Sprite dst;
    dst.w = dw; dst.h = dh;
    dst.ox = (int)llround(src->ox * scale);
    dst.oy = (int)llround(src->oy * scale);
    dst.px = (Pix *)calloc((size_t)dw * dh, sizeof(Pix));

    double sx_step = (double)base->w / (double)dw;
    double sy_step = (double)base->h / (double)dh;
    for (int y = 0; y < dh; y++) {
        int y0 = (int)floor(y * sy_step);
        int y1 = (int)ceil((y + 1) * sy_step);
        if (y1 <= y0) y1 = y0 + 1;
        if (y1 > base->h) y1 = base->h;
        for (int x = 0; x < dw; x++) {
            int x0 = (int)floor(x * sx_step);
            int x1 = (int)ceil((x + 1) * sx_step);
            if (x1 <= x0) x1 = x0 + 1;
            if (x1 > base->w) x1 = base->w;
            int cnt[4] = {0, 0, 0, 0};
            int sr = 0, sg = 0, sb = 0, slum = 0;
            for (int yy = y0; yy < y1; yy++) {
                for (int xx = x0; xx < x1; xx++) {
                    Pix p = base->px[(size_t)yy * base->w + xx];
                    cnt[p.tag]++;
                    if (p.tag == 2) { sr += p.r; sg += p.g; sb += p.b; }
                    else if (p.tag == 3) { slum += p.r; }
                }
            }
            int tot = (y1 - y0) * (x1 - x0);
            Pix outp = {0, 0, 0, 0};
            if (cnt[3] > 0 && (cnt[3] * 2 >= tot || cnt[3] >= cnt[2])) {
                outp.tag = 3;
                outp.r = outp.g = outp.b = (uint8_t)(slum / cnt[3]);
            } else if (cnt[2] > 0 && (cnt[2] + cnt[3]) * 2 >= tot) {
                outp.tag = 2;
                outp.r = (uint8_t)(sr / cnt[2]);
                outp.g = (uint8_t)(sg / cnt[2]);
                outp.b = (uint8_t)(sb / cnt[2]);
            } else if (cnt[1] * 2 >= tot) {
                outp.tag = 1;
            }
            dst.px[(size_t)y * dw + x] = outp;
        }
    }
    if (s2.px) sprite_free(&s2);
    return dst;
}

/* ---------------- Median-cut 256-color quantizer ---------------- */
typedef struct { uint8_t r, g, b; uint32_t count; } HistEntry;
typedef struct { int start, len; uint8_t rmin, rmax, gmin, gmax, bmin, bmax; } Box;

static int g_sort_ch = 0;
static int cmp_hist(const void *a, const void *b) {
    const HistEntry *ha = (const HistEntry *)a, *hb = (const HistEntry *)b;
    uint8_t va = (g_sort_ch == 0) ? ha->r : (g_sort_ch == 1) ? ha->g : ha->b;
    uint8_t vb = (g_sort_ch == 0) ? hb->r : (g_sort_ch == 1) ? hb->g : hb->b;
    return (int)va - (int)vb;
}

static void box_bounds(Box *bx, const HistEntry *h) {
    uint8_t r0=255,r1=0,g0=255,g1=0,b0=255,b1=0;
    for (int i = bx->start; i < bx->start + bx->len; i++) {
        if (h[i].r < r0) r0 = h[i].r; if (h[i].r > r1) r1 = h[i].r;
        if (h[i].g < g0) g0 = h[i].g; if (h[i].g > g1) g1 = h[i].g;
        if (h[i].b < b0) b0 = h[i].b; if (h[i].b > b1) b1 = h[i].b;
    }
    bx->rmin=r0; bx->rmax=r1; bx->gmin=g0; bx->gmax=g1; bx->bmin=b0; bx->bmax=b1;
}

/* Quantize opaque body pixels across `nspr` sprites into `max_colors` (e.g. 190 or 254).
 * Outputs palette RGB[2 .. 2+out_n-1] and builds a 32x32x32 LUT -> palette index (2..).
 */
typedef struct {
    uint8_t rgb[256][3];
    int num_body; /* stored in indices 2 .. 2+num_body-1 */
    uint8_t lut[32768]; /* RGB555 -> palette index */
} QuantPal;

static void quantize_sprites(const Sprite *sprs, int nspr, int max_colors, QuantPal *pal) {
    memset(pal, 0, sizeof(*pal));
    static uint32_t hist_cnt[32768];
    memset(hist_cnt, 0, sizeof(hist_cnt));
    for (int s = 0; s < nspr; s++) {
        size_t n = (size_t)sprs[s].w * sprs[s].h;
        for (size_t i = 0; i < n; i++) {
            Pix p = sprs[s].px[i];
            if (p.tag == 2) {
                int k = ((p.r >> 3) << 10) | ((p.g >> 3) << 5) | (p.b >> 3);
                hist_cnt[k]++;
            }
        }
    }
    HistEntry *he = (HistEntry *)malloc(32768 * sizeof(HistEntry));
    int nh = 0;
    for (int k = 0; k < 32768; k++) {
        if (hist_cnt[k]) {
            he[nh].r = (uint8_t)(((k >> 10) & 31) * 8 + 4);
            he[nh].g = (uint8_t)(((k >> 5) & 31) * 8 + 4);
            he[nh].b = (uint8_t)((k & 31) * 8 + 4);
            he[nh].count = hist_cnt[k];
            nh++;
        }
    }
    if (nh == 0) {
        pal->num_body = 1;
        pal->rgb[2][0] = pal->rgb[2][1] = pal->rgb[2][2] = 128;
        memset(pal->lut, 2, sizeof(pal->lut));
        free(he);
        return;
    }
    Box boxes[256];
    int nb = 1;
    boxes[0].start = 0; boxes[0].len = nh;
    box_bounds(&boxes[0], he);
    while (nb < max_colors) {
        int best = -1, best_span = -1;
        for (int i = 0; i < nb; i++) {
            if (boxes[i].len <= 1) continue;
            int sr = boxes[i].rmax - boxes[i].rmin;
            int sg = boxes[i].gmax - boxes[i].gmin;
            int sb = boxes[i].bmax - boxes[i].bmin;
            int sp = sr > sg ? (sr > sb ? sr : sb) : (sg > sb ? sg : sb);
            if (sp > best_span) { best_span = sp; best = i; }
        }
        if (best < 0 || best_span == 0) break;
        Box *bx = &boxes[best];
        int sr = bx->rmax - bx->rmin, sg = bx->gmax - bx->gmin, sb = bx->bmax - bx->bmin;
        g_sort_ch = (sg >= sr && sg >= sb) ? 1 : (sr >= sb ? 0 : 2);
        qsort(he + bx->start, (size_t)bx->len, sizeof(HistEntry), cmp_hist);
        uint64_t tot = 0, acc = 0;
        for (int i = 0; i < bx->len; i++) tot += he[bx->start + i].count;
        int split = bx->len / 2;
        for (int i = 0; i < bx->len - 1; i++) {
            acc += he[bx->start + i].count;
            if (acc * 2 >= tot) { split = i + 1; break; }
        }
        if (split < 1) split = 1;
        if (split >= bx->len) split = bx->len - 1;
        boxes[nb].start = bx->start + split;
        boxes[nb].len   = bx->len - split;
        bx->len = split;
        box_bounds(bx, he);
        box_bounds(&boxes[nb], he);
        nb++;
    }
    pal->num_body = nb;
    for (int i = 0; i < nb; i++) {
        uint64_t sr=0, sg=0, sb=0, sc=0;
        for (int j = boxes[i].start; j < boxes[i].start + boxes[i].len; j++) {
            sr += (uint64_t)he[j].r * he[j].count;
            sg += (uint64_t)he[j].g * he[j].count;
            sb += (uint64_t)he[j].b * he[j].count;
            sc += he[j].count;
        }
        int idx = 2 + i;
        pal->rgb[idx][0] = sc ? (uint8_t)(sr / sc) : 0;
        pal->rgb[idx][1] = sc ? (uint8_t)(sg / sc) : 0;
        pal->rgb[idx][2] = sc ? (uint8_t)(sb / sc) : 0;
        /* Direct assign all colors in this box to idx in LUT */
        for (int j = boxes[i].start; j < boxes[i].start + boxes[i].len; j++) {
            int k = ((he[j].r >> 3) << 10) | ((he[j].g >> 3) << 5) | (he[j].b >> 3);
            pal->lut[k] = (uint8_t)idx;
        }
    }
    free(he);
}

/* S4 8 standard player colors (matching 24.p26 b1!) */
static const uint8_t S4_PLAYER_RGB[8][3] = {
    {228,  48,  36}, /* 0 Red */
    { 56, 100, 232}, /* 1 Blue */
    { 44, 198,  64}, /* 2 Green */
    {236, 224,  38}, /* 3 Yellow */
    {184,  68, 220}, /* 4 Purple */
    {242, 142,  32}, /* 5 Orange */
    { 40, 204, 198}, /* 6 Cyan */
    {232, 236, 236}, /* 7 White */
};

/* Append 1 palette block (256 u16 entries) at brightness `mul` (0..1) into p24/p25/p26 */
static void emit_pal_block(Buf *p4, Buf *p5, Buf *p6, const uint8_t rgb[256][3],
                           double mul, int is_b0, int is_settler) {
    for (int i = 0; i < 256; i++) {
        if (is_b0 && i == 0) {
            uint8_t mr = (uint8_t)(248 * mul), mb = (uint8_t)(248 * mul);
            buf_put16(p4, is_settler ? rgb888_to_4444(mr, 0, mb, 255) : rgb888_to_4444(mr, 0, mb, 0));
            buf_put16(p5, rgb888_to_555(mr, 0, mb));
            buf_put16(p6, rgb888_to_565(mr, 0, mb));
        } else if (is_b0 && i == 1) {
            buf_put16(p4, is_settler ? 0xf000 : 0x0000);
            buf_put16(p5, 0x0000);
            buf_put16(p6, 0x0000);
        } else {
            uint8_t r = (uint8_t)(rgb[i][0] * mul);
            uint8_t g = (uint8_t)(rgb[i][1] * mul);
            uint8_t b = (uint8_t)(rgb[i][2] * mul);
            uint8_t a = (r || g || b) ? 255 : (is_settler ? 255 : 0);
            buf_put16(p4, rgb888_to_4444(r, g, b, a));
            buf_put16(p5, rgb888_to_555(r, g, b));
            buf_put16(p6, rgb888_to_565(r, g, b));
        }
    }
}

static void build_player_block(uint8_t b1[256][3]) {
    memset(b1, 0, 256 * 3);
    for (int p = 0; p < 8; p++) {
        double pr = S4_PLAYER_RGB[p][0];
        double pg = S4_PLAYER_RGB[p][1];
        double pb = S4_PLAYER_RGB[p][2];
        for (int s = 0; s < 32; s++) {
            /* s=0..31 maps S3 torso luminance 0..63 -> smooth dark-to-bright highlight ramp */
            double t = (double)s / 31.0;
            double r, g, b;
            if (t <= 0.72) {
                double k = 0.16 + (t / 0.72) * 0.84;
                r = pr * k; g = pg * k; b = pb * k;
            } else {
                double k = (t - 0.72) / 0.28;
                r = pr + (250.0 - pr) * (k * 0.55);
                g = pg + (250.0 - pg) * (k * 0.55);
                b = pb + (250.0 - pb) * (k * 0.55);
            }
            int idx = p * 32 + s;
            b1[idx][0] = (uint8_t)(r > 255 ? 255 : r);
            b1[idx][1] = (uint8_t)(g > 255 ? 255 : g);
            b1[idx][2] = (uint8_t)(b > 255 ? 255 : b);
        }
    }
}

/* Emit one complete S4 sprite into `gfx` buffer (returns offset) */
static uint32_t emit_s4_sprite(Buf *gfx, const Sprite *sp, const QuantPal *pal,
                               int is_8byte_hdr, uint16_t sprite_id, int has_player_color) {
    uint32_t start = (uint32_t)gfx->len;
    int w = sp->w, h = sp->h;
    int lx = -sp->ox, ly = -sp->oy; /* S4 lx,ly are positive distance from top-left to anchor! */
    if (is_8byte_hdr) {
        if (w > 255) w = 255;
        if (h > 255) h = 255;
        if (lx < -128) lx = -128; if (lx > 127) lx = 127;
        if (ly < -128) ly = -128; if (ly > 127) ly = 127;
        buf_put8(gfx, (uint8_t)w);
        buf_put8(gfx, (uint8_t)h);
        buf_put8(gfx, (uint8_t)(int8_t)lx);
        buf_put8(gfx, (uint8_t)(int8_t)ly);
        buf_put16(gfx, sprite_id);
        buf_put16(gfx, 0x0015);
    } else {
        buf_put16(gfx, (uint16_t)w);
        buf_put16(gfx, (uint16_t)h);
        buf_put16(gfx, (uint16_t)(int16_t)lx);
        buf_put16(gfx, (uint16_t)(int16_t)ly);
        buf_put8(gfx, 1);
        buf_put8(gfx, 8);
        buf_put16(gfx, sprite_id);
    }

    size_t total = (size_t)w * h;
    size_t i = 0;
    while (i < total) {
        int y = (int)(i / (size_t)w), x = (int)(i % (size_t)w);
        Pix p = sp->px[(size_t)y * sp->w + x];
        if (p.tag == 0 || p.tag == 1) {
            uint8_t tag = p.tag;
            int max_run = w - x;
            if (max_run > 255) max_run = 255;
            int run = 0;
            while (i < total && run < max_run) {
                int yy = (int)(i / (size_t)w), xx = (int)(i % (size_t)w);
                if (sp->px[(size_t)yy * sp->w + xx].tag != tag) break;
                i++; run++;
            }
            buf_put8(gfx, tag);
            buf_put8(gfx, (uint8_t)run);
        } else if (p.tag == 3 && has_player_color) {
            int sh = p.r >> 1; /* 0..63 -> 0..31 */
            if (sh < 0) sh = 0; if (sh > 31) sh = 31;
            buf_put8(gfx, (uint8_t)(224 + sh));
            i++;
        } else {
            int k = ((p.r >> 3) << 10) | ((p.g >> 3) << 5) | (p.b >> 3);
            uint8_t idx = pal->lut[k];
            if (idx < 2) idx = 2;
            buf_put8(gfx, idx);
            i++;
        }
    }
    buf_put8(gfx, 1);
    buf_put8(gfx, 0);
    return start;
}

static void put_s4_hdr(Buf *b, uint32_t magic, uint32_t flag) {
    buf_put32(b, magic); buf_put32(b, 0); buf_put32(b, 0); buf_put32(b, 0); buf_put32(b, flag);
}

/* ---------------- Mode 1: Compile full Building / Settler / Vehicle GFX set ---------------- */
/*
 * Manifest text format:
 *   SET <building|settler|vehicle> <out_prefix> <flag_hex> <num_sil> <num_jil> <base_sprite_id>
 *   SIL <idx> <jil_idx_or_neg1>
 *   PAL <jil_idx>                     # starts a new jobpart (1 palette per jil_idx)
 *   DIR <sub_idx>                     # starts a new direction/sub-slot inside current PAL
 *   EMPTYDIR                          # writes 0 into dil (unused sub-slot!)
 *   FRAME_S3 <dat_path> <body_seq> <torso_seq> <shad_seq> <frame_idx> <scale>
 *   FRAME_RAW <raw_path> <scale>
 *   ENDPAL
 *   ENDSET
 */
typedef struct {
    int kind; /* 0=s3, 1=raw, 2=s4_template */
    char path[512];
    char path2[512];
    char style[32];
    int bseq, tseq, sseq, fr;
    double scale;
} FrameSpec;

typedef struct {
    int is_empty;
    int nframes;
    FrameSpec *frames;
} DirSpec;

typedef struct {
    int active;
    int ndirs;
    DirSpec *dirs;
} JobSpec;

static int run_compile_set(FILE *mf) {
    char line[1024];
    char kind_s[32], out_pref[512];
    uint32_t flag = 0;
    int num_sil = 0, num_jil = 0, base_id = 10000;
    int *sil_map = NULL;
    JobSpec *jobs = NULL;
    int cur_jil = -1, cur_dir = -1;

    while (fgets(line, sizeof(line), mf)) {
        char *nl = strchr(line, '\n'); if (nl) *nl = 0;
        if (!line[0] || line[0] == '#') continue;

        if (strncmp(line, "SET ", 4) == 0) {
            sscanf(line + 4, "%31s %511s %x %d %d %d", kind_s, out_pref, &flag, &num_sil, &num_jil, &base_id);
            sil_map = (int *)malloc((size_t)num_sil * sizeof(int));
            for (int i = 0; i < num_sil; i++) sil_map[i] = -1;
            jobs = (JobSpec *)calloc((size_t)num_jil, sizeof(JobSpec));
        } else if (strncmp(line, "SIL ", 4) == 0) {
            int idx, jv;
            if (sscanf(line + 4, "%d %d", &idx, &jv) == 2 && idx >= 0 && idx < num_sil)
                sil_map[idx] = jv;
        } else if (strncmp(line, "PAL ", 4) == 0) {
            sscanf(line + 4, "%d", &cur_jil);
            if (cur_jil >= 0 && cur_jil < num_jil) jobs[cur_jil].active = 1;
            cur_dir = -1;
        } else if (strncmp(line, "DIR", 3) == 0) {
            if (cur_jil >= 0 && cur_jil < num_jil) {
                JobSpec *js = &jobs[cur_jil];
                js->dirs = (DirSpec *)realloc(js->dirs, (size_t)(js->ndirs + 1) * sizeof(DirSpec));
                cur_dir = js->ndirs++;
                memset(&js->dirs[cur_dir], 0, sizeof(DirSpec));
            }
        } else if (strncmp(line, "EMPTYDIR", 8) == 0) {
            if (cur_jil >= 0 && cur_jil < num_jil) {
                JobSpec *js = &jobs[cur_jil];
                js->dirs = (DirSpec *)realloc(js->dirs, (size_t)(js->ndirs + 1) * sizeof(DirSpec));
                cur_dir = js->ndirs++;
                memset(&js->dirs[cur_dir], 0, sizeof(DirSpec));
                js->dirs[cur_dir].is_empty = 1;
            }
        } else if (strncmp(line, "FRAME_S3 ", 9) == 0) {
            if (cur_jil >= 0 && cur_dir >= 0) {
                DirSpec *ds = &jobs[cur_jil].dirs[cur_dir];
                ds->frames = (FrameSpec *)realloc(ds->frames, (size_t)(ds->nframes + 1) * sizeof(FrameSpec));
                FrameSpec *fs = &ds->frames[ds->nframes++];
                fs->kind = 0;
                sscanf(line + 9, "%511s %d %d %d %d %lf", fs->path, &fs->bseq, &fs->tseq, &fs->sseq, &fs->fr, &fs->scale);
            }
        } else if (strncmp(line, "FRAME_RAW ", 10) == 0) {
            if (cur_jil >= 0 && cur_dir >= 0) {
                DirSpec *ds = &jobs[cur_jil].dirs[cur_dir];
                ds->frames = (FrameSpec *)realloc(ds->frames, (size_t)(ds->nframes + 1) * sizeof(FrameSpec));
                FrameSpec *fs = &ds->frames[ds->nframes++];
                memset(fs, 0, sizeof(*fs));
                fs->kind = 1;
                sscanf(line + 10, "%511s %lf", fs->path, &fs->scale);
            }
        } else if (strncmp(line, "FRAME_S4 ", 9) == 0) {
            if (cur_jil >= 0 && cur_dir >= 0) {
                DirSpec *ds = &jobs[cur_jil].dirs[cur_dir];
                ds->frames = (FrameSpec *)realloc(ds->frames, (size_t)(ds->nframes + 1) * sizeof(FrameSpec));
                FrameSpec *fs = &ds->frames[ds->nframes++];
                memset(fs, 0, sizeof(*fs));
                fs->kind = 2;
                sscanf(line + 9, "%511s %511s %d %d %d %lf %31s",
                       fs->path, fs->path2, &fs->bseq, &fs->tseq, &fs->fr, &fs->scale, fs->style);
            }
        } else if (strncmp(line, "ENDSET", 6) == 0) {
            break;
        }
    }

    int is_bldg    = (strcmp(kind_s, "building") == 0);
    int is_settler = (strcmp(kind_s, "settler") == 0);
    int is_8byte   = is_settler;
    int has_pcol   = !is_bldg;
    int max_colors = has_pcol ? 190 : 254;
    int max_wh     = is_8byte ? 240 : 1024;

    Buf gfx, gil, dil, jil, sil, pi2, pi4, p24, p25, p26, p44, p45, p46;
    buf_init(&gfx); buf_init(&gil); buf_init(&dil); buf_init(&jil); buf_init(&sil);
    buf_init(&pi2); buf_init(&pi4);
    buf_init(&p24); buf_init(&p25); buf_init(&p26);
    buf_init(&p44); buf_init(&p45); buf_init(&p46);

    put_s4_hdr(&gfx, 0x8000, flag);
    put_s4_hdr(&gil, 0x8003, flag);
    put_s4_hdr(&dil, 0x8003, flag);
    put_s4_hdr(&jil, 0x8003, flag);
    put_s4_hdr(&sil, 0x8003, flag);
    put_s4_hdr(&pi2, 0x8003, flag);
    put_s4_hdr(&pi4, 0x8003, flag);
    put_s4_hdr(&p24, 0x8001, flag);
    put_s4_hdr(&p25, 0x8001, flag);
    put_s4_hdr(&p26, 0x8001, flag);
    put_s4_hdr(&p44, 0x8001, flag);
    put_s4_hdr(&p45, 0x8001, flag);
    put_s4_hdr(&p46, 0x8001, flag);

    for (int i = 0; i < num_sil; i++) {
        buf_put32(&sil, (sil_map[i] >= 0) ? (uint32_t)(20 + sil_map[i] * 4) : 0u);
    }

    uint8_t player_blk[256][3];
    build_player_block(player_blk);

    uint32_t cur_sprite_id = (uint32_t)base_id;
    int total_sprites = 0;

    for (int j = 0; j < num_jil; j++) {
        JobSpec *js = &jobs[j];
        if (!js->active || js->ndirs == 0) {
            buf_put32(&jil, 0);
            buf_put32(&pi2, 0);
            buf_put32(&pi4, 0);
            continue;
        }
        buf_put32(&jil, (uint32_t)dil.len);
        buf_put32(&pi2, (uint32_t)p26.len);
        buf_put32(&pi4, (uint32_t)p46.len);

        /* Count & decode all frames in this jobpart so they share 1 optimal palette! */
        int tot_f = 0;
        for (int d = 0; d < js->ndirs; d++)
            if (!js->dirs[d].is_empty) tot_f += js->dirs[d].nframes;
        Sprite *sprs = (Sprite *)calloc((size_t)(tot_f > 0 ? tot_f : 1), sizeof(Sprite));
        int k = 0;
        for (int d = 0; d < js->ndirs; d++) {
            DirSpec *ds = &js->dirs[d];
            if (ds->is_empty) continue;
            for (int f = 0; f < ds->nframes; f++) {
                FrameSpec *fs = &ds->frames[f];
                Sprite raw = {0};
                int ok = 0;
                if (fs->kind == 0)
                    ok = s3_load_composite(fs->path, fs->bseq, fs->tseq, fs->sseq, fs->fr, 0, &raw);
                else if (fs->kind == 1)
                    ok = load_raw_sprite(fs->path, &raw);
                else if (fs->kind == 2)
                    ok = s4_load_template(fs->path, fs->path2, fs->bseq, fs->tseq, fs->fr, fs->style, &raw);
                if (!ok) {
                    /* tiny 4x4 fallback */
                    raw.w = 4; raw.h = 4; raw.ox = -2; raw.oy = -2;
                    raw.px = (Pix *)calloc(16, sizeof(Pix));
                }
                sprs[k++] = sprite_scale(&raw, fs->scale, max_wh);
                sprite_free(&raw);
            }
        }

        /* S4's building patch blitter assumes every sub-sprite (BUILD, STANDARD,
         * FRONTWALL, DOOR, ...) of a building shares the exact same (w, h, lx, ly)
         * canvas as STANDARD. Pad all sub-sprites of this building to their union bbox. */
        if (is_bldg && k > 1) {
            int min_x = 100000, min_y = 100000, max_x = -100000, max_y = -100000;
            for (int i = 0; i < k; i++) {
                if (sprs[i].ox < min_x) min_x = sprs[i].ox;
                if (sprs[i].oy < min_y) min_y = sprs[i].oy;
                if (sprs[i].ox + sprs[i].w > max_x) max_x = sprs[i].ox + sprs[i].w;
                if (sprs[i].oy + sprs[i].h > max_y) max_y = sprs[i].oy + sprs[i].h;
            }
            int W = max_x - min_x, H = max_y - min_y;
            if (W > 0 && H > 0 && W <= max_wh && H <= max_wh) {
                for (int i = 0; i < k; i++) {
                    if (sprs[i].w == W && sprs[i].h == H && sprs[i].ox == min_x && sprs[i].oy == min_y)
                        continue;
                    Pix *np = (Pix *)calloc((size_t)W * H, sizeof(Pix));
                    int dx = sprs[i].ox - min_x, dy = sprs[i].oy - min_y;
                    for (int y = 0; y < sprs[i].h; y++)
                        memcpy(np + (size_t)(dy + y) * W + dx,
                               sprs[i].px + (size_t)y * sprs[i].w,
                               (size_t)sprs[i].w * sizeof(Pix));
                    free(sprs[i].px);
                    sprs[i].px = np;
                    sprs[i].w = W; sprs[i].h = H;
                    sprs[i].ox = min_x; sprs[i].oy = min_y;
                }
            }
        }

        QuantPal qpal;
        quantize_sprites(sprs, k, max_colors, &qpal);

        /* Emit palettes: p24/p25/p26 (2 levels: 1.0, 0.40) and p44/p45/p46 (4 levels: 1.0, 0.83, 0.68, 0.40) */
        const double l2[2] = {1.0, 0.40};
        const double l4[4] = {1.0, 0.83, 0.68, 0.40};
        for (int lv = 0; lv < 2; lv++) {
            emit_pal_block(&p24, &p25, &p26, qpal.rgb, l2[lv], 1, is_settler);
            if (has_pcol) emit_pal_block(&p24, &p25, &p26, player_blk, l2[lv], 0, is_settler);
        }
        for (int lv = 0; lv < 4; lv++) {
            emit_pal_block(&p44, &p45, &p46, qpal.rgb, l4[lv], 1, is_settler);
            if (has_pcol) emit_pal_block(&p44, &p45, &p46, player_blk, l4[lv], 0, is_settler);
        }

        /* Emit dil + gil + gfx */
        k = 0;
        for (int d = 0; d < js->ndirs; d++) {
            DirSpec *ds = &js->dirs[d];
            if (ds->is_empty || ds->nframes == 0) {
                buf_put32(&dil, 0);
                continue;
            }
            buf_put32(&dil, (uint32_t)gil.len);
            for (int f = 0; f < ds->nframes; f++) {
                uint32_t off = emit_s4_sprite(&gfx, &sprs[k], &qpal, is_8byte,
                                              (uint16_t)(cur_sprite_id++), has_pcol);
                buf_put32(&gil, off);
                sprite_free(&sprs[k]);
                k++;
                total_sprites++;
            }
        }
        free(sprs);
    }

    /* Write all 13 files */
    char pbuf[600];
    const char *exts[13] = {"gfx","gil","dil","jil","sil","pi2","pi4","p24","p25","p26","p44","p45","p46"};
    Buf *bufs[13] = {&gfx,&gil,&dil,&jil,&sil,&pi2,&pi4,&p24,&p25,&p26,&p44,&p45,&p46};
    for (int i = 0; i < 13; i++) {
        snprintf(pbuf, sizeof(pbuf), "%s.%s", out_pref, exts[i]);
        if (write_file_buf(pbuf, bufs[i]) != 0) return 1;
        buf_free(bufs[i]);
    }
    printf("Compiled %s (%s): %d sprites, %d sil, %d jil\n", out_pref, kind_s, total_sprites, num_sil, num_jil);

    for (int j = 0; j < num_jil; j++) {
        for (int d = 0; d < jobs[j].ndirs; d++) free(jobs[j].dirs[d].frames);
        free(jobs[j].dirs);
    }
    free(jobs);
    free(sil_map);
    return 0;
}

/* ---------------- Mode 2: Patch / Append S4 GUI GFX set (0.* or 39.*) ---------------- */
/*
 * Manifest format:
 *   PATCH_GUI <in_gfx> <in_idx_pref> <out_pref>
 *   REPLACE_S3 <pic_idx> <s3_dat> <gui_idx> <target_w> <target_h>
 *   REPLACE_RAW <pic_idx> <raw_path>
 *   APPEND_RAW <raw_path>
 *   ENDPATCH
 */
static int run_patch_gui(FILE *mf) {
    char line[1024], in_gfx[512], in_idx[512], out_pref[512];
    if (!fgets(line, sizeof(line), mf)) return 1;
    if (sscanf(line, "PATCH_GUI %511s %511s %511s", in_gfx, in_idx, out_pref) != 3) return 1;

    size_t gfx_len, gil_len, pil_len, pa5_len, pa6_len;
    char pbuf[600];
    uint8_t *gfx_d = read_whole_file(in_gfx, &gfx_len);
    snprintf(pbuf, sizeof(pbuf), "%s.gil", in_idx); uint8_t *gil_d = read_whole_file(pbuf, &gil_len);
    snprintf(pbuf, sizeof(pbuf), "%s.pil", in_idx); uint8_t *pil_d = read_whole_file(pbuf, &pil_len);
    snprintf(pbuf, sizeof(pbuf), "%s.pa5", in_idx); uint8_t *pa5_d = read_whole_file(pbuf, &pa5_len);
    snprintf(pbuf, sizeof(pbuf), "%s.pa6", in_idx); uint8_t *pa6_d = read_whole_file(pbuf, &pa6_len);
    if (!gfx_d || !gil_d || !pil_d || !pa5_d || !pa6_d) return 1;

    Buf gfx, gil, pil, pa5, pa6;
    buf_init(&gfx); buf_init(&gil); buf_init(&pil); buf_init(&pa5); buf_init(&pa6);
    buf_putbytes(&gfx, gfx_d, gfx_len);
    buf_putbytes(&gil, gil_d, gil_len);
    buf_putbytes(&pil, pil_d, pil_len);
    buf_putbytes(&pa5, pa5_d, pa5_len);
    buf_putbytes(&pa6, pa6_d, pa6_len);
    free(gfx_d); free(gil_d); free(pil_d); free(pa5_d); free(pa6_d);

    int npics = (int)((gil.len - 20) / 4);
    int modified = 0;

    while (fgets(line, sizeof(line), mf)) {
        char *nl = strchr(line, '\n'); if (nl) *nl = 0;
        if (!line[0] || line[0] == '#') continue;
        if (strncmp(line, "ENDPATCH", 8) == 0) break;

        int pic_idx = -1;
        Sprite sp = {0};
        if (strncmp(line, "REPLACE_S3 ", 11) == 0) {
            char dat_p[512]; int gidx, tw, th;
            if (sscanf(line + 11, "%d %511s %d %d %d", &pic_idx, dat_p, &gidx, &tw, &th) != 5) continue;
            Sprite raw = {0};
            if (!s3_load_composite(dat_p, gidx, -1, -1, 0, 1, &raw)) continue;
            /* Fit inside target_w x target_h centered */
            double sc = 1.0;
            if (tw > 0 && th > 0) {
                double sx = (double)tw / (double)raw.w, sy = (double)th / (double)raw.h;
                sc = sx < sy ? sx : sy;
            }
            Sprite scaled = sprite_scale(&raw, sc, 512);
            sprite_free(&raw);
            if (tw > 0 && th > 0) {
                sp.w = tw; sp.h = th; sp.ox = 0; sp.oy = 0;
                sp.px = (Pix *)calloc((size_t)tw * th, sizeof(Pix));
                int dx0 = (tw - scaled.w) / 2, dy0 = (th - scaled.h) / 2;
                for (int y = 0; y < scaled.h; y++)
                    for (int x = 0; x < scaled.w; x++)
                        if (dx0 + x >= 0 && dx0 + x < tw && dy0 + y >= 0 && dy0 + y < th)
                            sp.px[(size_t)(dy0 + y) * tw + dx0 + x] = scaled.px[(size_t)y * scaled.w + x];
                sprite_free(&scaled);
            } else {
                sp = scaled; sp.ox = 0; sp.oy = 0;
            }
        } else if (strncmp(line, "REPLACE_S4_TPL ", 15) == 0) {
            char gfx_p[512], idx_p[512], style_s[32]; int jid, sdir, sfr, tw, th;
            if (sscanf(line + 15, "%d %511s %511s %d %d %d %31s %d %d",
                       &pic_idx, gfx_p, idx_p, &jid, &sdir, &sfr, style_s, &tw, &th) != 9) continue;
            Sprite raw = {0};
            if (!s4_load_template(gfx_p, idx_p, jid, sdir, sfr, style_s, &raw)) continue;
            /* Bake team-color red (player 0) and strip ground shadow, crop tightly, and center into tw x th */
            int x0 = raw.w, y0 = raw.h, x1 = 0, y1 = 0;
            for (int y = 0; y < raw.h; y++) {
                for (int x = 0; x < raw.w; x++) {
                    Pix *p = &raw.px[(size_t)y * raw.w + x];
                    if (p->tag == 1) { p->tag = 0; continue; }
                    if (p->tag == 3) {
                        double t = (double)p->r / 63.0;
                        double m = (t <= 0.72) ? (0.16 + (t / 0.72) * 0.84) : 1.0;
                        p->tag = 2;
                        p->r = cl8(228.0 * m + (t > 0.72 ? (250.0 - 228.0) * (t - 0.72) / 0.28 * 0.55 : 0.0));
                        p->g = cl8( 48.0 * m + (t > 0.72 ? (250.0 -  48.0) * (t - 0.72) / 0.28 * 0.55 : 0.0));
                        p->b = cl8( 36.0 * m + (t > 0.72 ? (250.0 -  36.0) * (t - 0.72) / 0.28 * 0.55 : 0.0));
                    }
                    if (p->tag == 2) {
                        if (x < x0) x0 = x; if (y < y0) y0 = y;
                        if (x + 1 > x1) x1 = x + 1; if (y + 1 > y1) y1 = y + 1;
                    }
                }
            }
            if (x0 >= x1 || y0 >= y1) { sprite_free(&raw); continue; }
            Sprite crop = { x1 - x0, y1 - y0, 0, 0, NULL };
            crop.px = (Pix *)calloc((size_t)crop.w * crop.h, sizeof(Pix));
            for (int y = 0; y < crop.h; y++)
                memcpy(crop.px + (size_t)y * crop.w, raw.px + (size_t)(y0 + y) * raw.w + x0, (size_t)crop.w * sizeof(Pix));
            sprite_free(&raw);
            double sc = 1.0;
            if (tw > 0 && th > 0) {
                double sx = (double)(tw - 2) / (double)crop.w, sy = (double)(th - 2) / (double)crop.h;
                sc = sx < sy ? sx : sy;
            }
            Sprite scaled = sprite_scale(&crop, sc, 512);
            sprite_free(&crop);
            if (tw > 0 && th > 0) {
                sp.w = tw; sp.h = th; sp.ox = 0; sp.oy = 0;
                sp.px = (Pix *)calloc((size_t)tw * th, sizeof(Pix));
                int dx0 = (tw - scaled.w) / 2, dy0 = (th - scaled.h) / 2;
                for (int y = 0; y < scaled.h; y++)
                    for (int x = 0; x < scaled.w; x++)
                        if (dx0 + x >= 0 && dx0 + x < tw && dy0 + y >= 0 && dy0 + y < th)
                            sp.px[(size_t)(dy0 + y) * tw + dx0 + x] = scaled.px[(size_t)y * scaled.w + x];
                sprite_free(&scaled);
            } else {
                sp = scaled; sp.ox = 0; sp.oy = 0;
            }
        } else if (strncmp(line, "REPLACE_RAW ", 12) == 0) {
            char raw_p[512];
            if (sscanf(line + 12, "%d %511s", &pic_idx, raw_p) != 2) continue;
            if (!load_raw_sprite(raw_p, &sp)) continue;
            sp.ox = 0; sp.oy = 0;
        } else if (strncmp(line, "APPEND_RAW ", 11) == 0) {
            char raw_p[512];
            if (sscanf(line + 11, "%511s", raw_p) != 1) continue;
            if (!load_raw_sprite(raw_p, &sp)) continue;
            sp.ox = 0; sp.oy = 0;
            pic_idx = npics++;
            buf_put32(&gil, 0);
            buf_put32(&pil, 0);
        } else {
            continue;
        }

        QuantPal qpal;
        quantize_sprites(&sp, 1, 254, &qpal);
        uint32_t pal_off = (uint32_t)pa6.len;
        /* Emit 256-entry RGB555 & RGB565 GUI palette */
        for (int i = 0; i < 256; i++) {
            if (i == 0) { buf_put16(&pa5, 0x7c1f); buf_put16(&pa6, 0xf81f); }
            else if (i == 1) { buf_put16(&pa5, 0x0000); buf_put16(&pa6, 0x0000); }
            else {
                buf_put16(&pa5, rgb888_to_555(qpal.rgb[i][0], qpal.rgb[i][1], qpal.rgb[i][2]));
                buf_put16(&pa6, rgb888_to_565(qpal.rgb[i][0], qpal.rgb[i][1], qpal.rgb[i][2]));
            }
        }
        /* Emit 12-byte GUI RLE sprite (type=1, lx=0, ly=0) */
        uint32_t spr_off = (uint32_t)gfx.len;
        buf_put16(&gfx, (uint16_t)sp.w);
        buf_put16(&gfx, (uint16_t)sp.h);
        buf_put16(&gfx, 0);
        buf_put16(&gfx, 0);
        buf_put8(&gfx, 1); /* RLE type=1 */
        buf_put8(&gfx, 0);
        buf_put16(&gfx, 0);
        size_t total = (size_t)sp.w * sp.h, i = 0;
        while (i < total) {
            Pix p = sp.px[i];
            if (p.tag == 0 || p.tag == 1) {
                uint8_t tag = p.tag;
                int max_run = sp.w - (int)(i % (size_t)sp.w);
                if (max_run > 255) max_run = 255;
                int run = 0;
                while (i < total && run < max_run && sp.px[i].tag == tag) { i++; run++; }
                buf_put8(&gfx, tag); buf_put8(&gfx, (uint8_t)run);
            } else {
                int k = ((p.r >> 3) << 10) | ((p.g >> 3) << 5) | (p.b >> 3);
                uint8_t idx = qpal.lut[k];
                if (idx < 2) idx = 2;
                buf_put8(&gfx, idx); i++;
            }
        }
        buf_put8(&gfx, 1); buf_put8(&gfx, 0);
        sprite_free(&sp);

        if (pic_idx >= 0 && pic_idx < npics) {
            uint8_t *gp = gil.data + 20 + (size_t)pic_idx * 4;
            gp[0]=spr_off&0xff; gp[1]=(spr_off>>8)&0xff; gp[2]=(spr_off>>16)&0xff; gp[3]=spr_off>>24;
            uint8_t *pp = pil.data + 20 + (size_t)pic_idx * 4;
            pp[0]=pal_off&0xff; pp[1]=(pal_off>>8)&0xff; pp[2]=(pal_off>>16)&0xff; pp[3]=pal_off>>24;
            modified++;
        }
    }

    const char *exts[5] = {"gfx","gil","pil","pa5","pa6"};
    Buf *bufs[5] = {&gfx,&gil,&pil,&pa5,&pa6};
    for (int i = 0; i < 5; i++) {
        snprintf(pbuf, sizeof(pbuf), "%s.%s", out_pref, exts[i]);
        if (write_file_buf(pbuf, bufs[i]) != 0) return 1;
        buf_free(bufs[i]);
    }
    printf("Patched GUI %s: %d pics total, %d modified/appended\n", out_pref, npics, modified);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "Usage: %s <compile|patch_gui> <manifest.txt>\n", argv[0]);
        return 1;
    }
    FILE *mf = fopen(argv[2], "r");
    if (!mf) { perror(argv[2]); return 1; }
    int rc = 1;
    if (strcmp(argv[1], "compile") == 0) rc = run_compile_set(mf);
    else if (strcmp(argv[1], "patch_gui") == 0) rc = run_patch_gui(mf);
    fclose(mf);
    for (int i = 0; i < g_num_archives; i++) free(g_archives[i].data);
    return rc;
}
