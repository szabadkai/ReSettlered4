/* s3_nations: ports the 3 missing Settlers III playable tribes into The Settlers IV Gold
 * via the read-only s3_mod/ VFS overlay, expanding the engine from 5 to 8 internal races:
 *   0 = Roman, 1 = Viking, 2 = Maya, 3 = Dark (AI), 4 = Trojan,
 *   5 = Egyptian (Sun Healer), 6 = Asian (Fire-Lance Cannoneer), 7 = Amazon (Venom Huntress).
 *
 * Static [5]-race tables (CBuildingInfo, CSettlerInfo, CVehicleInfo, combat factor) are
 * relocated into reserved guest memory at 0x05000000..0x05120000 by recomp/codegen.c and
 * runtime/mem.c so all 8 races live contiguously without touching any adjacent globals.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "patchlist.h"
#include "s3_nations.h"

#define S3_BLDG_BASE    0x05000000u
#define S3_BLDG_STRIDE  0x350u
#define S3_BLDG_COUNT   83u
#define S3_BLDG_RACE    (S3_BLDG_COUNT * S3_BLDG_STRIDE) /* 0x112f0 */

#define S3_VEH_BASE     0x05110000u
#define S3_VEH_STRIDE   0x5cu
#define S3_VEH_COUNT    6u
#define S3_VEH_RACE     (S3_VEH_COUNT * S3_VEH_STRIDE)   /* 0x228 */

#define S3_TASK_PER_RACE 267u
#define S3_TASK_RACE_BYTES (S3_TASK_PER_RACE * 4u)       /* 0x42c */

#define S3_PLAYER_RACE_BASE 0x007d19b4u
#define S3_PLAYER_STRIDE    0x30u
#define S3_GAMETYPE_PTR     0x007b65c0u
#define S3_GFX_MGR_PTR      0x00a32a1cu
#define S3_AI_BLDG_PTR      0x007d27fcu

static bool s3_active = false;
static bool s3_races_resolved = false;
static int s3_last_hud_race = -1;
static bool s3_roman_gfx_active = false;
static bool s3_last_hud_s3roman = false;
static uint32_t s3_guest_names[3]; /* guest strings: "EGYPTIAN", "ASIAN", "AMAZON" */
static uint32_t s3_guest_s3roman_name; /* guest string: "S3ROMAN" */
static uint32_t s3_rng_state = 0x53334956u;

static inline bool s3_on(void) { return s3_active; }
bool s3_nations_active(void) { return s3_active; }

/* UI / Magic / Vehicle-subclass template race for S3 nations:
 *   5 (Egyptian) -> 0 (Roman)  : Medic specialist / Roman UI
 *   6 (Asian)    -> 4 (Trojan) : Backpack Catapultist specialist / Trojan UI
 *   7 (Amazon)   -> 2 (Maya)   : Blowgun Warrior specialist / Maya UI
 */
static inline uint32_t s3_base_race(uint32_t r)
{
    switch (r) {
    case 5u: return 0u;
    case 6u: return 4u;
    case 7u: return 2u;
    default: return r;
    }
}

/* CGfxManager vehicle slot offset from 30:
 *   5 (Egyptian) -> 3 (slot 33)
 *   6 (Asian)    -> 8 (slot 38)
 *   7 (Amazon)   -> 5 (slot 35, never used by CGfxManager; files stored as
 *                      s3_mod/Gfx/veh_amazon.* and redirected only during load
 *                      so orig/Gfx/35.* stays untouched for campaign restore)
 */
static inline uint32_t s3_veh_race(uint32_t r)
{
    switch (r) {
    case 5u: return 3u;
    case 6u: return 8u;
    case 7u: return 5u;
    default: return r;
    }
}

static inline uint32_t s3_hud_slot(uint32_t r)
{
    switch (s3_base_race(r)) {
    case 1u: return 19u;
    case 2u: return 29u;
    case 4u: return 39u;
    default: return 9u;
    }
}

static uint32_t s3_race_name_guest(uint32_t r)
{
    if (r < 5u || r > 7u)
        return 0;
    uint32_t idx = r - 5u;
    if (!s3_guest_names[idx]) {
        static const char *const names[3] = {"EGYPTIAN", "ASIAN", "AMAZON"};
        s3_guest_names[idx] = guest_strdup(names[idx]);
    }
    return s3_guest_names[idx];
}

static bool dir_has_s3_mod(const char *dir)
{
    char probe[VFS_HOST_MAX];
    int n = snprintf(probe, sizeof probe, "%s/GameData/buildingInfo.xml", dir);
    if (n <= 0 || (size_t)n >= sizeof probe)
        return false;
    FILE *f = fopen(probe, "rb");
    if (!f)
        return false;
    fclose(f);
    return true;
}

static void s3_nations_init(void)
{
    if (!patch_on(P_S3_NATIONS)) {
        vfs_set_mod_dir(NULL);
        s3_active = false;
        return;
    }
    char cand[VFS_HOST_MAX];
    const char *found = NULL;

    if (opt.game_dir && opt.game_dir[0]) {
        /* 1. Sibling of opt.game_dir (e.g. /path/to/orig -> /path/to/s3_mod) */
        const char *fslash = strrchr(opt.game_dir, '/');
        const char *bslash = strrchr(opt.game_dir, '\\');
        const char *slash = (bslash && (!fslash || bslash > fslash)) ? bslash : fslash;
        if (slash && slash > opt.game_dir) {
            snprintf(cand, sizeof cand, "%.*s/s3_mod", (int)(slash - opt.game_dir), opt.game_dir);
            if (dir_has_s3_mod(cand))
                found = cand;
        }
        /* 2. Parent of opt.game_dir via .. (handles relative "orig") */
        if (!found) {
            snprintf(cand, sizeof cand, "%s/../s3_mod", opt.game_dir);
            if (dir_has_s3_mod(cand))
                found = cand;
        }
        /* 3. Inside opt.game_dir */
        if (!found) {
            snprintf(cand, sizeof cand, "%s/s3_mod", opt.game_dir);
            if (dir_has_s3_mod(cand))
                found = cand;
        }
    }
    /* 4. Current working directory */
    if (!found && dir_has_s3_mod("s3_mod")) {
        snprintf(cand, sizeof cand, "s3_mod");
        found = cand;
    }

    if (found) {
        vfs_set_mod_dir(found);
        s3_active = true;
        rt_log("s3_nations: active (overlay: %s)", found);
    } else {
        vfs_set_mod_dir(NULL);
        s3_active = false;
        rt_log("s3_nations: disabled (s3_mod/ overlay not found)");
    }
}

/* ============================================================================
 * 1. XML Defines (CDefines::GetValue)
 * ============================================================================ */

MOD_REPLACE(00496220)
{
    if (s3_on()) {
        uint32_t str_obj = RD(ESP + 4u);
        if (str_obj) {
            uint32_t cptr = RD(str_obj + 4u);
            uint32_t len = RD(str_obj + 8u);
            if (cptr) {
                const char *s = gstr(cptr);
                if (len == 13u && memcmp(s, "RACE_EGYPTIAN", 13) == 0) {
                    MOD_RETURN(4, 5u);
                    return;
                }
                if (len == 10u && memcmp(s, "RACE_ASIAN", 10) == 0) {
                    MOD_RETURN(4, 6u);
                    return;
                }
                if (len == 11u && memcmp(s, "RACE_AMAZON", 11) == 0) {
                    MOD_RETURN(4, 7u);
                    return;
                }
            }
        }
    }
    MOD_ORIGINAL(00496220);
}

/* ============================================================================
 * 2. CEntityTaskListMgr (JobInfo.xml): expand [5][267] -> [8][267]
 * ============================================================================ */

MOD_HOOK(004e476b)
{
    if (s3_on())
        WD(ESP, 8u * S3_TASK_RACE_BYTES); /* 0x2160 instead of 0x14dc */
    return 0;
}

MOD_HOOK(00473058)
{
    if (s3_on())
        ECX = 8u * S3_TASK_PER_RACE; /* 0x858 dwords instead of 0x537 */
    return 0;
}

MOD_HOOK(0047319d)
{
    if (!s3_on())
        return 0;
    WD(EBP - 0x20u, ESI);
    WD(EBP - 0x18u, EAX);
    return ((int32_t)EAX < (int32_t)(8u * S3_TASK_PER_RACE)) ? 0x00473068u : 0x004731aeu;
}

MOD_HOOK(00473344)
{
    if (!s3_on())
        return 0;
    WD(EBP - 0x20u, ESI);
    return ((int32_t)ESI < 8) ? 0x004731c9u : 0x00473350u;
}

MOD_HOOK(0047416d)
{
    if (s3_on()) {
        EBP = ECX + 7u * S3_TASK_RACE_BYTES;
        WD(ESP + 0x1cu, EBP);
        WD(ESP + 0x20u, 8u);
    }
    return 0;
}

/* ============================================================================
 * 3. CSettlerInfoMgr & CVehicleInfoMgr: expand [5] -> [8]
 * ============================================================================ */

MOD_HOOK(00454a75)
{
    if (s3_on())
        ECX = 0x1810u; /* 8 * 70 * 0x2c / 4 */
    return 0;
}

MOD_HOOK(00457040)
{
    if (!s3_on())
        return 0;
    WD(EBP - 0x24u, ECX);
    return ((int32_t)ECX < 8) ? 0x00456f83u : 0x0045704cu;
}

MOD_HOOK(004570c3)
{
    if (!s3_on())
        return 0;
    return ((int32_t)ECX < 8) ? 0x00457084u : 0x004570c8u;
}

/* Seed default CVehicleInfo structs (including valid flag +0x58 = 1) for races 5..7
 * from their template races 0/4/2 right before f_0046c810 overlays VehicleInfo.xml. */
MOD_HOOK(0046c7fb)
{
    if (s3_on()) {
        for (uint32_t r = 5u; r < 8u; r++) {
            uint32_t src = S3_VEH_BASE + s3_base_race(r) * S3_VEH_RACE;
            uint32_t dst = S3_VEH_BASE + r * S3_VEH_RACE;
            memcpy(MEM_PTR(dst), MEM_PTR(src), S3_VEH_RACE);
        }
    }
    return 0;
}

/* ============================================================================
 * 4. AI Building Info Cache (0x7d27fc): expand [5][83] -> [8][83]
 *    Layout in guest buffer (0x1a00 bytes):
 *      +0x0000 : uint8_t  b5[8][83][5]   (0xcf8 bytes, CBuildingInfo +0x34..+0x38)
 *      +0x0d00 : uint16_t bits[8][83]    (0x530 bytes, popcount of +0x2d4..+0x2d8 vec)
 *      +0x1230 : uint8_t  stone[8][83]   (0x298 bytes, CBuildingInfo +0x03)
 *      +0x14c8 : uint8_t  board[8][83]   (0x298 bytes, CBuildingInfo +0x02)
 *      +0x1760 : uint8_t  gold[8][83]    (0x298 bytes, CBuildingInfo +0x04)
 * ============================================================================ */

#define AI_OFF_B5    0x0000u
#define AI_OFF_BITS  0x0d00u
#define AI_OFF_STONE 0x1230u
#define AI_OFF_BOARD 0x14c8u
#define AI_OFF_GOLD  0x1760u
#define AI_BUF_SIZE  0x1a00u

static uint16_t popcount_vec(uint32_t beg, uint32_t end)
{
    uint32_t total = 0;
    if (beg && end > beg && (end - beg) < 0x10000u) {
        for (uint32_t p = beg; p < end; p += 4u) {
            uint32_t v = RD(p);
            while (v) {
                v &= v - 1u;
                total++;
            }
        }
    }
    return (uint16_t)total;
}

MOD_REPLACE(004f70d0)
{
    uint32_t ptr = RD(S3_AI_BLDG_PTR);
    if (!ptr) {
        uint32_t races = s3_on() ? 8u : 5u;
        ptr = guest_alloc(AI_BUF_SIZE);
        for (uint32_t r = 0; r < races; r++) {
            for (uint32_t b = 1u; b < S3_BLDG_COUNT; b++) {
                uint32_t bi = S3_BLDG_BASE + r * S3_BLDG_RACE + b * S3_BLDG_STRIDE;
                uint32_t idx = r * S3_BLDG_COUNT + b;
                memcpy(MEM_PTR(ptr + AI_OFF_B5 + idx * 5u), MEM_PTR(bi + 0x34u), 5);
                uint16_t bits = popcount_vec(RD(bi + 0x2d4u), RD(bi + 0x2d8u));
                WW(ptr + AI_OFF_BITS + idx * 2u, bits);
                WB(ptr + AI_OFF_STONE + idx, RB(bi + 0x03u));
                WB(ptr + AI_OFF_BOARD + idx, RB(bi + 0x02u));
                WB(ptr + AI_OFF_GOLD + idx, RB(bi + 0x04u));
            }
        }
        WD(S3_AI_BLDG_PTR, ptr);
    }
    MOD_RETURN(0, ptr);
}

MOD_REPLACE(004f7130)
{
    int32_t r = (int32_t)RD(ESP + 4u);
    uint32_t b = RD(ESP + 8u);
    int32_t max_r = s3_on() ? 8 : 5;
    if (r < 0 || r >= max_r || b >= S3_BLDG_COUNT) {
        MOD_RETURN(8, 0u);
        return;
    }
    MOD_RETURN(8, ECX + AI_OFF_B5 + ((uint32_t)r * S3_BLDG_COUNT + b) * 5u);
}

MOD_REPLACE(004f7160)
{
    int32_t r = (int32_t)RD(ESP + 4u);
    uint32_t b = RD(ESP + 8u);
    int32_t max_r = s3_on() ? 8 : 5;
    if (r < 0 || r >= max_r || b >= S3_BLDG_COUNT) {
        MOD_RETURN(8, 0u);
        return;
    }
    MOD_RETURN(8, RW(ECX + AI_OFF_BITS + ((uint32_t)r * S3_BLDG_COUNT + b) * 2u));
}

MOD_REPLACE(004f7190)
{
    int32_t r = (int32_t)RD(ESP + 4u);
    uint32_t b = RD(ESP + 8u);
    int32_t max_r = s3_on() ? 8 : 5;
    if (r < 0 || r >= max_r || b >= S3_BLDG_COUNT) {
        MOD_RETURN(8, 0u);
        return;
    }
    MOD_RETURN(8, RB(ECX + AI_OFF_STONE + (uint32_t)r * S3_BLDG_COUNT + b));
}

MOD_REPLACE(004f71c0)
{
    int32_t r = (int32_t)RD(ESP + 4u);
    uint32_t b = RD(ESP + 8u);
    int32_t max_r = s3_on() ? 8 : 5;
    if (r < 0 || r >= max_r || b >= S3_BLDG_COUNT) {
        MOD_RETURN(8, 0u);
        return;
    }
    MOD_RETURN(8, RB(ECX + AI_OFF_BOARD + (uint32_t)r * S3_BLDG_COUNT + b));
}

MOD_REPLACE(004f71f0)
{
    int32_t r = (int32_t)RD(ESP + 4u);
    uint32_t b = RD(ESP + 8u);
    int32_t max_r = s3_on() ? 8 : 5;
    if (r < 0 || r >= max_r || b >= S3_BLDG_COUNT) {
        MOD_RETURN(8, 0u);
        return;
    }
    MOD_RETURN(8, RB(ECX + AI_OFF_GOLD + (uint32_t)r * S3_BLDG_COUNT + b));
}

/* ============================================================================
 * 5. CGfxManager: load 9 S3 asset slots & remap vehicle slots (33, 38, 35)
 * ============================================================================ */

static bool s3_gfx_load_slot(uint32_t mgr, uint32_t slot, uint32_t type, uint32_t flag, uint32_t max_id)
{
    uint32_t eax = EAX, ecx = ECX, edx = EDX, lr = cpu.last_ret;
    PUSH32(max_id);
    PUSH32(flag);
    PUSH32(type);
    PUSH32(slot);
    ECX = mgr;
    bool ok = guest_call(0x00583f40u);
    uint8_t ret = AL;
    EAX = eax;
    ECX = ecx;
    EDX = edx;
    cpu.last_ret = lr;
    return ok && ret != 0;
}

static void s3_gfx_unload_slot(uint32_t mgr, uint32_t slot)
{
    if (!mgr)
        return;
    uint32_t eax = EAX, ecx = ECX, edx = EDX, lr = cpu.last_ret;
    PUSH32(slot);
    ECX = mgr;
    guest_call(0x00587ea0u);
    EAX = eax;
    ECX = ecx;
    EDX = edx;
    cpu.last_ret = lr;
}

static bool s3_want_s3_romans(void)
{
    return s3_on() && (s3_campaigns_is_active_map() || patch_on(P_S3_ROMANS));
}

/* Hot-swap Roman GFX slots 10 (buildings), 20 (settlers), and 30 (vehicles/ships)
 * between Settlers III Romans (during S3 campaigns, or always when s3_romans=1)
 * and vanilla Settlers IV Romans. */
static void s3_sync_roman_gfx(void)
{
    bool want = s3_want_s3_romans();
    if (want == s3_roman_gfx_active)
        return;
    uint32_t mgr = RD(S3_GFX_MGR_PTR);
    if (!mgr)
        return;
    s3_gfx_unload_slot(mgr, 10u);
    s3_gfx_unload_slot(mgr, 20u);
    s3_gfx_unload_slot(mgr, 30u);
    vfs_set_s3_roman_gfx(want);
    if (!s3_gfx_load_slot(mgr, 20u, 0u, 1u, 0x3au))
        rt_log("s3_nations: warning: failed to reload Roman settler Gfx/20 (s3=%d)", want);
    if (!s3_gfx_load_slot(mgr, 10u, 1u, 1u, 0x3fu))
        rt_log("s3_nations: warning: failed to reload Roman building Gfx/10 (s3=%d)", want);
    if (!s3_gfx_load_slot(mgr, 30u, 4u, 1u, 9u))
        rt_log("s3_nations: warning: failed to reload Roman vehicle Gfx/30 (s3=%d)", want);
    s3_roman_gfx_active = want;
    rt_log("s3_nations: %s Roman sprites (Gfx/10, 20, 30)",
           want ? "loaded Settlers III" : "restored vanilla Settlers IV");
}

MOD_REPLACE(00583d80)
{
    uint32_t mgr = ECX;
    vfs_set_s3_roman_gfx(false);
    s3_roman_gfx_active = false;
    MOD_ORIGINAL(00583d80);
    if (s3_on()) {
        uint32_t lr = cpu.last_ret;
        static const uint32_t settlers[3]  = {25u, 26u, 27u};
        static const uint32_t buildings[3] = {15u, 16u, 17u};
        static const uint32_t vehicles[3]  = {33u, 38u, 35u};
        for (int i = 0; i < 3; i++) {
            if (!s3_gfx_load_slot(mgr, settlers[i], 0u, 1u, 0x3au))
                rt_log("s3_nations: warning: failed to load settler Gfx/%u", settlers[i]);
            if (!s3_gfx_load_slot(mgr, buildings[i], 1u, 1u, 0x3fu))
                rt_log("s3_nations: warning: failed to load building Gfx/%u", buildings[i]);
            if (vehicles[i] == 35u)
                vfs_set_veh_amazon_redirect(true);
            bool vok = s3_gfx_load_slot(mgr, vehicles[i], 4u, 1u, 9u);
            if (vehicles[i] == 35u)
                vfs_set_veh_amazon_redirect(false);
            if (!vok)
                rt_log("s3_nations: warning: failed to load vehicle Gfx/%u", vehicles[i]);
        }
        AL = 1u;
        cpu.last_ret = lr;
    }
}

MOD_REPLACE(00586070)
{
    if (s3_on()) {
        uint32_t r = RD(ESP + 4u);
        if (r >= 5u && r <= 7u)
            WD(ESP + 4u, s3_veh_race(r));
    }
    MOD_ORIGINAL(00586070);
}

MOD_REPLACE(00586100)
{
    if (s3_on()) {
        uint32_t r = RD(ESP + 4u);
        if (r >= 5u && r <= 7u)
            WD(ESP + 4u, s3_veh_race(r));
    }
    MOD_ORIGINAL(00586100);
}

MOD_REPLACE(00586600)
{
    if (s3_on()) {
        uint32_t r = RD(ESP + 8u);
        if (r >= 5u && r <= 7u)
            WD(ESP + 8u, s3_veh_race(r));
    }
    MOD_ORIGINAL(00586600);
}

/* ============================================================================
 * 6. HUD GFX, GUISet*.DAT, and In-Game UI Race Switches
 * ============================================================================ */

MOD_HOOK(004c6292)
{
    if (s3_on()) {
        s3_sync_roman_gfx();
        vfs_set_hud_race((int)EAX);
        EAX = s3_base_race(EAX);
    }
    return 0;
}

MOD_HOOK(004ecee0)
{
    if (s3_on()) {
        s3_sync_roman_gfx();
        int cur = (int)EAX;
        bool need_hud_reload = false;
        if (s3_last_hud_race >= 0 && s3_last_hud_race != cur &&
            s3_hud_slot((uint32_t)s3_last_hud_race) == s3_hud_slot((uint32_t)cur))
            need_hud_reload = true;
        if (cur == 0 && s3_last_hud_race == 0 && s3_last_hud_s3roman != s3_roman_gfx_active)
            need_hud_reload = true;
        if (need_hud_reload) {
            /* Force CGfxManager to reload the shared HUD slot (Roman 9 <-> S3 Roman / Egypt) */
            s3_gfx_unload_slot(RD(S3_GFX_MGR_PTR), s3_hud_slot((uint32_t)cur));
        }
        vfs_set_hud_race(cur);
        s3_last_hud_race = cur;
        s3_last_hud_s3roman = s3_roman_gfx_active;
        EAX = s3_base_race(EAX);
    }
    return 0;
}

MOD_HOOK(0054abf0) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }
MOD_HOOK(0054ac48) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }
MOD_HOOK(0054aca0) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }
MOD_HOOK(00567650) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }

MOD_HOOK(0054f755) { if (s3_on()) ESI = s3_base_race(ESI); return 0; }
MOD_HOOK(00550605) { if (s3_on()) ESI = s3_base_race(ESI); return 0; }

MOD_HOOK(0056e013) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }
MOD_HOOK(0056e254) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }
MOD_HOOK(0056e7b4) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }
MOD_HOOK(0056eb64) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }

MOD_HOOK(0052e8b9) { if (s3_on()) ECX = s3_base_race(ECX); return 0; }
MOD_HOOK(0052e980) { if (s3_on()) ECX = s3_base_race(ECX); return 0; }
MOD_HOOK(0052ea8d) { if (s3_on()) ECX = s3_base_race(ECX); return 0; }

/* ============================================================================
 * 7. Vehicles Subclass Factory (Warship & WarMachine)
 * ============================================================================ */

MOD_HOOK(0046be1a) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }
MOD_HOOK(0046bff5) { if (s3_on()) EAX = s3_base_race(EAX); return 0; }

/* ============================================================================
 * 8. Magic System (Spell Flag Packer + 9 CMagic race-indexed functions)
 * ============================================================================ */

MOD_HOOK(00485d0a)
{
    if (!s3_on())
        return 0;
    return ((int32_t)ECX >= 0 && (int32_t)ECX < 8) ? 0x00485d0fu : 0x00485d53u;
}

static uint32_t s3_swap_player_race(uint32_t player, uint32_t *saved_addr, uint32_t *saved_val)
{
    *saved_addr = 0;
    if (player >= 1u && player <= 8u) {
        uint32_t addr = S3_PLAYER_RACE_BASE + player * S3_PLAYER_STRIDE;
        uint32_t r = RD(addr);
        if (r >= 5u && r <= 7u) {
            *saved_addr = addr;
            *saved_val = r;
            WD(addr, s3_base_race(r));
        }
    }
    return *saved_addr;
}

/* cdecl functions taking race in [ESP + 4] */
MOD_REPLACE(004b4d50)
{
    uint32_t arg_addr = ESP + 4u;
    uint32_t r = RD(arg_addr);
    bool swapped = s3_on() && r >= 5u && r <= 7u;
    if (swapped)
        WD(arg_addr, s3_base_race(r));
    MOD_ORIGINAL(004b4d50);
    if (swapped)
        WD(arg_addr, r);
}

MOD_REPLACE(004b71a0)
{
    uint32_t arg_addr = ESP + 4u;
    uint32_t r = RD(arg_addr);
    bool swapped = s3_on() && r >= 5u && r <= 7u;
    if (swapped)
        WD(arg_addr, s3_base_race(r));
    MOD_ORIGINAL(004b71a0);
    if (swapped)
        WD(arg_addr, r);
}

MOD_REPLACE(004b7230)
{
    uint32_t arg_addr = ESP + 4u;
    uint32_t r = RD(arg_addr);
    bool swapped = s3_on() && r >= 5u && r <= 7u;
    if (swapped)
        WD(arg_addr, s3_base_race(r));
    MOD_ORIGINAL(004b7230);
    if (swapped)
        WD(arg_addr, r);
}

/* thiscall functions reading race from [ECX + 4] */
MOD_REPLACE(004b4ee0)
{
    uint32_t field = ECX + 4u;
    uint32_t r = RD(field);
    bool swapped = s3_on() && r >= 5u && r <= 7u;
    if (swapped)
        WD(field, s3_base_race(r));
    MOD_ORIGINAL(004b4ee0);
    if (swapped)
        WD(field, r);
}

MOD_REPLACE(004b5180)
{
    uint32_t field = ECX + 4u;
    uint32_t r = RD(field);
    bool swapped = s3_on() && r >= 5u && r <= 7u;
    if (swapped)
        WD(field, s3_base_race(r));
    MOD_ORIGINAL(004b5180);
    if (swapped)
        WD(field, r);
}

/* cdecl functions reading player race from [0x7d19b4 + player*0x30] */
MOD_REPLACE(004b6d90)
{
    uint32_t addr = 0, orig = 0;
    if (s3_on())
        s3_swap_player_race(RD(ESP + 4u), &addr, &orig);
    MOD_ORIGINAL(004b6d90);
    if (addr)
        WD(addr, orig);
}

MOD_REPLACE(004b6e50)
{
    uint32_t addr = 0, orig = 0;
    uint32_t flags_addr = ESP + 0x14u;
    uint32_t orig_flags = RD(flags_addr);
    bool swapped_flags = false;
    if (s3_on()) {
        s3_swap_player_race(RD(ESP + 4u), &addr, &orig);
        if (orig_flags & 0x08000000u) {
            uint32_t fr = (orig_flags >> 24) & 7u;
            if (fr >= 5u && fr <= 7u) {
                uint32_t nf = (orig_flags & ~0x07000000u) | ((s3_base_race(fr) & 7u) << 24);
                WD(flags_addr, nf);
                swapped_flags = true;
            }
        }
    }
    MOD_ORIGINAL(004b6e50);
    if (addr)
        WD(addr, orig);
    if (swapped_flags)
        WD(flags_addr, orig_flags);
}

MOD_REPLACE(004b7540)
{
    uint32_t addr = 0, orig = 0;
    if (s3_on())
        s3_swap_player_race(RD(ESP + 4u), &addr, &orig);
    MOD_ORIGINAL(004b7540);
    if (addr)
        WD(addr, orig);
}

MOD_REPLACE(004b7850)
{
    uint32_t addr = 0, orig = 0;
    if (s3_on())
        s3_swap_player_race(RD(ESP + 4u) & 0xffu, &addr, &orig);
    MOD_ORIGINAL(004b7850);
    if (addr)
        WD(addr, orig);
}

/* ============================================================================
 * 9. Music / SoundTracks & Race Name String
 * ============================================================================ */

MOD_HOOK(004c7343)
{
    if (s3_on()) {
        s3_sync_roman_gfx();
        if (ESI == 0u && s3_want_s3_romans())
            ESI = 9u; /* 9=S3ROMAN (Settlers III Roman soundtrack) */
        else if (ESI >= 5u && ESI <= 7u)
            ESI += 1u; /* 6=EGYPTIAN, 7=ASIAN, 8=AMAZON (5 is MENU) */
    }
    return 0;
}

MOD_HOOK(004f3cc0)
{
    if (s3_on()) {
        if (EAX == 9u) {
            if (!s3_guest_s3roman_name)
                s3_guest_s3roman_name = guest_strdup("S3ROMAN");
            rt_log("s3_nations: loading soundtrack section S3ROMAN");
            PUSH32(7u);
            PUSH32(s3_guest_s3roman_name);
            return 0x004f3ce5u;
        }
        if (EAX >= 6u && EAX <= 8u) {
            uint32_t r = EAX - 1u; /* 5, 6, 7 */
            static const uint32_t lens[3] = {8u, 5u, 6u}; /* EGYPTIAN, ASIAN, AMAZON */
            static const char *const names[3] = {"EGYPTIAN", "ASIAN", "AMAZON"};
            uint32_t ptr = s3_race_name_guest(r);
            rt_log("s3_nations: loading soundtrack section %s", names[r - 5u]);
            PUSH32(lens[r - 5u]);
            PUSH32(ptr);
            return 0x004f3ce5u;
        }
    }
    return 0;
}

MOD_REPLACE(004f3100)
{
    if (s3_on()) {
        uint32_t r = RD(ESP + 4u);
        if (r >= 5u && r <= 7u) {
            MOD_RETURN(0, s3_race_name_guest(r));
            return;
        }
    }
    MOD_ORIGINAL(004f3100);
}

/* ============================================================================
 * 10. Lobby Race Selector, Helmet Icons (334..336), Random & Player Creation
 *     Lobby race values in CGameType + 0x17c + player*4:
 *       0=Roman, 1=Viking, 2=Maya, 4=Trojan, 6=Egyptian, 7=Asian, 8=Amazon, 5=Random
 * ============================================================================ */

MOD_HOOK(0057b925)
{
    if (!s3_on())
        return 0;
    uint32_t player = RD(ESI);
    uint32_t gt = RD(S3_GAMETYPE_PTR);
    if (!gt || RB(player + gt + 0x36bu) == 0)
        return 0x0057bbe2u;

    uint32_t btn = RD(ESI + 8u);
    bool allow_trojan = (RB(0x00a15880u) & BL) != 0;
    static const uint32_t order_with_trojan[8] = {0u, 1u, 2u, 4u, 6u, 7u, 8u, 5u};
    static const uint32_t order_no_trojan[7]   = {0u, 1u, 2u, 6u, 7u, 8u, 5u};
    const uint32_t *order = allow_trojan ? order_with_trojan : order_no_trojan;
    int count = allow_trojan ? 8 : 7;

    uint32_t slot = gt + player * 4u + 0x17cu;
    uint32_t cur = RD(slot);
    int idx = 0;
    for (int i = 0; i < count; i++) {
        if (order[i] == cur) {
            idx = i;
            break;
        }
    }
    if (btn == 6u)
        idx = (idx + count - 1) % count;
    else
        idx = (idx + 1) % count;
    WD(slot, order[idx]);
    return 0x0057bbe2u;
}

MOD_HOOK(00539a9c)
{
    if (s3_on() && EAX >= 6u && EAX <= 8u) {
        EAX = 334u + (EAX - 6u);
        return 0x00539aa3u;
    }
    return 0;
}

MOD_HOOK(00539e12)
{
    if (s3_on() && ECX >= 6u && ECX <= 8u) {
        EDX = 334u + (ECX - 6u);
        return 0x00539e19u;
    }
    return 0;
}

static uint32_t s3_next_rand(void)
{
    s3_rng_state = s3_rng_state * 1664525u + 1013904223u;
    return s3_rng_state >> 16;
}

MOD_REPLACE(004ce490)
{
    if (!s3_on()) {
        MOD_ORIGINAL(004ce490);
        return;
    }
    if (RB(ECX + 0x41c4u) != 0) {
        uint32_t gt = RD(S3_GAMETYPE_PTR);
        int32_t n = gt ? (int32_t)RD(gt + 0x300u) : 0;
        bool allow_trojan = gt && ((RB(gt + 0x218u) & 1u) != 0);
        static const uint32_t pool_with_trojan[7] = {0u, 1u, 2u, 4u, 5u, 6u, 7u};
        static const uint32_t pool_no_trojan[6]   = {0u, 1u, 2u, 5u, 6u, 7u};
        const uint32_t *pool = allow_trojan ? pool_with_trojan : pool_no_trojan;
        uint32_t plen = allow_trojan ? 7u : 6u;

        for (int32_t i = 0; i < n; i++) {
            uint32_t slot = gt + 0x17cu + (uint32_t)i * 4u;
            uint32_t r = RD(slot);
            if (r == 5u) {
                WD(slot, pool[s3_next_rand() % plen]);
            } else if (r >= 6u && r <= 8u) {
                WD(slot, r - 1u); /* lobby 6/7/8 -> internal 5/6/7 */
            }
        }
        s3_races_resolved = true;
    }
    MOD_RETURN(0, 0u);
}

MOD_REPLACE(004e5390)
{
    if (s3_on()) {
        uint32_t gt = RD(S3_GAMETYPE_PTR);
        int32_t n = gt ? (int32_t)RD(gt + 0x300u) : 0;
        bool is_save = gt && (RB(gt + 0x294u) != 0);
        bool is_sp   = gt && (RB(gt + 0x2acu) != 0);
        /* Only remap lobby 6/7/8 -> internal 5/6/7 for new non-lobby
         * singleplayer games (e.g. S3 campaigns whose Chunk 2 uses lobby IDs).
         * Multiplayer clients receive already-resolved internal IDs (5/6/7)
         * from the host's 004ce490, and savegames already store internal IDs. */
        bool need_remap = !s3_races_resolved && is_sp && !is_save;
        for (int32_t i = 0; i < n; i++) {
            uint32_t slot = gt + 0x17cu + (uint32_t)i * 4u;
            uint32_t r = RD(slot);
            if (need_remap && r >= 6u && r <= 8u) {
                r -= 1u;
                WD(slot, r);
            }
            rt_log("s3_nations: player %d race=%u", i + 1, r);
        }
        s3_races_resolved = false;
    }
    MOD_ORIGINAL(004e5390);
}

/* ============================================================================
 * 11. Economy AI (EconomyAI.dll) & Military AI Race Helpers + Goods/UI Tables
 *     Maps S3 nations to their template races (Egypt->Roman, Asian->Trojan,
 *     Amazon->Maya) for fixed 5-race tables inside EconomyAI.dll, Military AI,
 *     CGoodDistributionInfo, and in-game building/shipyard UI dialogs.
 * ============================================================================ */

/* IAIEcoManager::GetRace (vtable +0x88, stdcall ret 4) — EconomyAI.dll indexes
 * 25+ static [5][83] tables (e.g. 0x1981963c) with the returned race ID. */
MOD_REPLACE(004f9140)
{
    MOD_ORIGINAL(004f9140);
    if (s3_on())
        EAX = s3_base_race(EAX);
}

/* Military AI player race getter (cdecl) */
MOD_REPLACE(00508f80)
{
    MOD_ORIGINAL(00508f80);
    if (s3_on())
        EAX = s3_base_race(EAX);
}

/* CGoodDistributionInfo::InitForRace (thiscall ret 4): skips init for race > 4 */
MOD_REPLACE(004a5a60)
{
    if (s3_on()) {
        uint32_t r = RD(ESP + 4u) & 0xffu;
        if (r >= 5u && r <= 7u)
            WD(ESP + 4u, s3_base_race(r));
    }
    MOD_ORIGINAL(004a5a60);
}

/* Dlg 0x33 (Vehicle / Shipyard production menu): indexes [5] table at 0x5fff04 */
MOD_REPLACE(0054d7a0)
{
    uint32_t addr = 0, orig = 0;
    if (s3_on())
        s3_swap_player_race(RD(0x007d2080u), &addr, &orig);
    MOD_ORIGINAL(0054d7a0);
    if (addr)
        WD(addr, orig);
}

/* Goods Distribution / Transport dialog: caches local player race in 0xa17aa0 */
MOD_REPLACE(0054b4e0)
{
    uint32_t addr = 0, orig = 0;
    if (s3_on())
        s3_swap_player_race(RD(0x007d2080u), &addr, &orig);
    MOD_ORIGINAL(0054b4e0);
    if (addr)
        WD(addr, orig);
}

/* Building Info sidebar dialog: caches local player race in 0xa094e0 */
MOD_REPLACE(00529560)
{
    uint32_t addr = 0, orig = 0;
    if (s3_on())
        s3_swap_player_race(RD(0x007d2080u), &addr, &orig);
    MOD_ORIGINAL(00529560);
    if (addr)
        WD(addr, orig);
}

/* Building GUI icon & tooltip string ID lookups (cdecl: [ESP+4] = race) */
MOD_REPLACE(005706b0)
{
    uint32_t arg_addr = ESP + 4u;
    uint32_t r = RD(arg_addr);
    bool swapped = s3_on() && r >= 5u && r <= 7u;
    if (swapped)
        WD(arg_addr, s3_base_race(r));
    MOD_ORIGINAL(005706b0);
    if (swapped)
        WD(arg_addr, r);
}

MOD_REPLACE(00571a90)
{
    uint32_t arg_addr = ESP + 4u;
    uint32_t r = RD(arg_addr);
    bool swapped = s3_on() && r >= 5u && r <= 7u;
    if (swapped)
        WD(arg_addr, s3_base_race(r));
    MOD_ORIGINAL(00571a90);
    if (swapped)
        WD(arg_addr, r);
}

/* ============================================================================
 * 12. CPileMgr::ConvertGoodForRace (f_0041b9d0)
 *     Indexes a [5][15] pair table at 0x627770 to translate race-specific goods
 *     (alcohol / specialist weapons). Map races 5/6/7 to their template races so
 *     out-of-bounds reads never corrupt GOOD_STONE (0x20) or other goods.
 * ============================================================================ */

MOD_REPLACE(0041b9d0)
{
    if (s3_on()) {
        uint32_t r = RD(ESP + 8u);
        if (r >= 5u && r <= 7u)
            WD(ESP + 8u, s3_base_race(r));
    }
    MOD_ORIGINAL(0041b9d0);
}

/* ============================================================================
 * 13. CBarrackRole::LogicUpdate (f_0041db60) & Storage EcoSector Guard
 *     - f_0041db60 (thiscall ret 4, arg0 = CBuilding*) indexes a static [5][10]
 *       soldier-recruitment recipe table at 0x627b48/0x627c20 by the low race
 *       nibble of (bldg + 0x20). Map race 5/6/7 to s3_base_race() while
 *       preserving the owner in the high nibble, then restore after the call.
 *     - f_0043aed0 (CStorageBuildingRole::RegisterPilesInEcoSector, thiscall
 *       ret 4) dereferences g_cEcoSectorMgr[ecoSectorId] without a NULL check;
 *       guard eco == 0 / NULL so an isolated storage area can never fault.
 * ============================================================================ */

MOD_REPLACE(0041db60)
{
    uint32_t bldg = RD(ESP + 4u);
    uint8_t orig_or = 0;
    bool swapped = false;
    if (s3_on() && bldg) {
        /* Guard against a barracks whose ensign tile has EcoSectorId == 0
         * (NULL CEcoSector*), which otherwise faults at 0x0041dc95 (NULL+0x358+idx). */
        uint32_t tile_map = RD(0x00681dfcu);
        uint32_t map_w = RD(0x006829a8u);
        if (tile_map && map_w) {
            uint32_t packed = RD(bldg + 0x4cu);
            uint32_t ex = packed & 0xffffu;
            uint32_t ey = (uint32_t)((int32_t)packed >> 16);
            if (ex < map_w && ey < map_w) {
                uint32_t eco_tile = RW(tile_map + (ey * map_w + ex) * 2u);
                uint32_t eco_id = RD(eco_tile * 20u + 0x009040fcu) >> 16;
                if (eco_id == 0u || RD(0x007798a4u + eco_id * 4u) == 0u) {
                    MOD_RETURN(4, 0u);
                    return;
                }
            }
        }
        orig_or = RB(bldg + 0x20u);
        uint32_t r = orig_or & 0xfu;
        if (r >= 5u && r <= 7u) {
            WB(bldg + 0x20u, (uint8_t)((orig_or & 0xf0u) | (s3_base_race(r) & 0xfu)));
            swapped = true;
        }
    }
    MOD_ORIGINAL(0041db60);
    if (swapped)
        WB(bldg + 0x20u, orig_or);
}

MOD_REPLACE(0043aed0)
{
    if (s3_on()) {
        uint32_t eco = RD(ESP + 4u);
        if (eco == 0u || RD(0x007798a4u + eco * 4u) == 0u) {
            rt_log("s3_nations: skipped storage EcoSector registration (eco=%u)", eco);
            MOD_RETURN(4, 0u);
            return;
        }
    }
    MOD_ORIGINAL(0043aed0);
}

MOD("s3_nations", s3_nations_init);
