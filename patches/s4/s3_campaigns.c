/* s3_campaigns: integrates all 8 official Settlers III campaigns (72 missions) into
 * The Settlers IV Gold when s3_nations is enabled and s3_mod/Config/s3_campaigns.dat
 * is present.
 *
 * Campaign IDs 101..108:
 *   101 = I. Roman (8)        105 = 3 Gods (12)
 *   102 = I. Egyptian (8)     106 = II. Roman (MCD, 8)
 *   103 = I. Asian (8)        107 = II. Egyptian (MCD, 8)
 *   104 = Amazon (12)         108 = II. Asian (MCD, 8)
 *
 * Reuses dialog 9 (CStateCampaignDark) with appended left-side campaign selector &
 * difficulty buttons, native dialog 10 (CStateBriefing) with original S3 briefings/tips/
 * voiceover MP3s, and persists campaign unlocks cleanly in <user_dir>/Config/S3Campaigns.cfg.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "addr.h"
#include "patchlist.h"
#include "s3_nations.h"

#define S3_CAMP_FIRST     101u
#define S3_CAMP_COUNT     8u
#define S3_CAMP_LAST      (S3_CAMP_FIRST + S3_CAMP_COUNT - 1u)
#define S3_MAX_MISSIONS   72u
#define S3_NUM_LANGS      3u /* 0=EN, 1=DE, 2=IT (matches S4 GAME_LANGUAGE) */

#define S3_DIFF_CURRENT   0x007b874cu
#define S3_DIFF_SAVED     0x007b8df8u
#define S3_STATE_LIST     0x007b93c8u
#define S3_STATE_HEAD     0x007b93ccu
#define S3_STATE_SWITCH   0x007b93dcu
#define FN_STATE_PUSH     0x004be800u
#define STATE_MAIN_MENU   0x004d4a40u
#define STATE_CAMP_DARK   0x004c2df0u
#define STATE_BRIEFING    0x004c0eb0u

#define BRIEF_CAMP_ID     0x007b441cu
#define BRIEF_MISSION_ID  0x007b4420u
#define BRIEF_STR_TITLE   0x007b43dcu
#define BRIEF_STR_STORY   0x007b43ecu
#define BRIEF_STR_OBJ     0x007b43fcu
#define BRIEF_STR_TIP     0x007b440cu
#define IMP_STD_ASSIGN    0x005c156cu
#define IMP_GFX_MODE      0x005c113cu
#define IMP_GUI_LOCK_IMG  0x005c1244u
#define IMP_GUI_UNLOCK    0x005c1240u
#define IMP_GUI_ERASE_IMG 0x005c1254u
#define IMP_GUI_TOOLTIP   0x005c1284u
#define MENU_EVENT_TIP    8u

typedef struct {
    uint8_t mission_count;
    uint8_t has_voice;
    uint8_t first_mission;
    uint8_t fallback_camp;
    char code[4];
    uint32_t name_off[S3_NUM_LANGS];
} S3CampMeta;

typedef struct {
    uint32_t title_off;
    uint32_t obj_off;
    uint32_t story_off;
    uint32_t tip_off;
} S3MissionMeta;

static uint8_t *s3_dat_buf;
static size_t s3_dat_size;
static bool s3_dat_tried;
static S3CampMeta s3_camps[S3_CAMP_COUNT];
static S3MissionMeta s3_missions[S3_MAX_MISSIONS * S3_NUM_LANGS];

static bool s3_camp_mode;
static uint32_t s3_selected_camp; /* 0..7 -> campId 101..108 */
static bool s3_brief_preview_drawn;

static uint16_t dlg9_camp_first;
static uint16_t dlg9_diff_label;
static uint16_t dlg9_diff_norm;
static uint16_t dlg9_diff_hard;

static bool s3_prog_loaded;
static uint32_t s3_progress[S3_CAMP_COUNT];

static uint32_t guest_fmt_map[S3_CAMP_COUNT];
static uint32_t guest_fmt_mp3[S3_CAMP_COUNT];
static uint32_t guest_state_scratch;
static uint32_t guest_dlg9_title;
static uint32_t guest_dlg9_diff;
static uint32_t guest_dlg9_tip;
static uint32_t guest_dlg9_camps[S3_CAMP_COUNT];
static uint32_t guest_dlg9_missions[DARK_TRIBE_MISSIONS];
static uint32_t guest_lock_scratch;

static const char *const s3_prog_keys[S3_CAMP_COUNT] = {
    "Roman1", "Egypt1", "Asian1", "Amazon", "ThreeGods", "Roman2", "Egypt2", "Asian2"
};

static uint32_t rle32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static const char *dat_str(uint32_t off)
{
    if (!s3_dat_buf || off >= s3_dat_size)
        return "";
    return (const char *)(s3_dat_buf + off);
}

static uint32_t cur_lang(void)
{
    uint32_t l = RD(GAME_LANGUAGE);
    return l < S3_NUM_LANGS ? l : 0u;
}

static bool load_campaigns_dat(void)
{
    if (s3_dat_tried)
        return s3_dat_buf != NULL;
    s3_dat_tried = true;

    char host[VFS_HOST_MAX];
    if (!vfs_lookup(GUEST_ROOT "\\Config\\s3_campaigns.dat", host, sizeof host))
        return false;

    FILE *f = fopen(host, "rb");
    if (!f)
        return false;
    if (fseek(f, 0, SEEK_END) != 0) {
        fclose(f);
        return false;
    }
    long sz = ftell(f);
    if (sz < 16 + (long)(S3_CAMP_COUNT * 20u + S3_MAX_MISSIONS * S3_NUM_LANGS * 16u)) {
        fclose(f);
        return false;
    }
    rewind(f);
    uint8_t *buf = malloc((size_t)sz + 1u);
    if (!buf) {
        fclose(f);
        return false;
    }
    if (fread(buf, 1, (size_t)sz, f) != (size_t)sz) {
        free(buf);
        fclose(f);
        return false;
    }
    fclose(f);
    buf[sz] = 0;

    if (memcmp(buf, "S3CP", 4) != 0 || rle32(buf + 4) != 1u ||
        rle32(buf + 8) != S3_NUM_LANGS || rle32(buf + 12) != S3_CAMP_COUNT) {
        free(buf);
        return false;
    }

    const uint8_t *p = buf + 16;
    for (uint32_t c = 0; c < S3_CAMP_COUNT; c++, p += 20) {
        s3_camps[c].mission_count = p[0];
        s3_camps[c].has_voice = p[1];
        s3_camps[c].first_mission = p[2];
        s3_camps[c].fallback_camp = p[3];
        memcpy(s3_camps[c].code, p + 4, 4);
        s3_camps[c].code[3] = 0;
        for (uint32_t l = 0; l < S3_NUM_LANGS; l++)
            s3_camps[c].name_off[l] = rle32(p + 8 + l * 4);
    }
    for (uint32_t i = 0; i < S3_MAX_MISSIONS * S3_NUM_LANGS; i++, p += 16) {
        s3_missions[i].title_off = rle32(p + 0);
        s3_missions[i].obj_off = rle32(p + 4);
        s3_missions[i].story_off = rle32(p + 8);
        s3_missions[i].tip_off = rle32(p + 12);
    }

    s3_dat_buf = buf;
    s3_dat_size = (size_t)sz;
    rt_log("s3_campaigns: loaded %zu bytes from %s", s3_dat_size, host);
    return true;
}

bool s3_campaigns_available(void)
{
    return s3_nations_active() && load_campaigns_dat();
}

bool s3_campaigns_is_mode(void)
{
    return s3_camp_mode;
}

bool s3_campaigns_is_active_map(void)
{
    uint32_t gt = RD(0x007b65c0u); /* CGameType * */
    if (!gt)
        return false;
    uint32_t camp = RD(gt + 0x2b4u);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST)
        return true;
    /* Also detect S3 campaign maps loaded directly (--map) or via savegame */
    uint32_t ptr = RD(gt + 0x14u); /* m_sMapFileName.c_str() */
    uint32_t len = RD(gt + 0x18u); /* m_sMapFileName.size() */
    if (ptr >= 0x10000u && len >= 3u && len < 512u) {
        const char *path = (const char *)MEM_PTR(ptr);
        const char *base = path;
        for (uint32_t i = 0; i < len && path[i]; i++) {
            if (path[i] == '\\' || path[i] == '/')
                base = path + i + 1u;
        }
        size_t rem = len - (size_t)(base - path);
        if (rem >= 3u && (base[0] == 's' || base[0] == 'S') &&
            base[1] == '3' && base[2] == '_')
            return true;
    }
    return false;
}

void s3_campaigns_set_dlg9_controls(uint16_t camp_first_id, uint16_t diff_label_id,
                                    uint16_t diff_norm_id, uint16_t diff_hard_id)
{
    dlg9_camp_first = camp_first_id;
    dlg9_diff_label = diff_label_id;
    dlg9_diff_norm = diff_norm_id;
    dlg9_diff_hard = diff_hard_id;
}

/* ============================================================================
 * Progress persistence (<user_dir>/Config/S3Campaigns.cfg)
 * ============================================================================ */

static void load_progress(void)
{
    if (s3_prog_loaded)
        return;
    s3_prog_loaded = true;
    memset(s3_progress, 0, sizeof s3_progress);

    char host[VFS_HOST_MAX];
    if (!vfs_lookup(GUEST_ROOT "\\Config\\S3Campaigns.cfg", host, sizeof host))
        return;
    FILE *f = fopen(host, "r");
    if (!f)
        return;
    char line[128];
    while (fgets(line, sizeof line, f)) {
        char key[32];
        unsigned val = 0;
        if (sscanf(line, " %31[^= \t] = %u", key, &val) == 2) {
            for (uint32_t c = 0; c < S3_CAMP_COUNT; c++) {
                if (strcmp(key, s3_prog_keys[c]) == 0) {
                    if (val > 15u)
                        val = 15u;
                    s3_progress[c] = val;
                }
            }
        }
    }
    fclose(f);
}

static void save_progress(void)
{
    char host[VFS_HOST_MAX];
    if (!vfs_write_path(GUEST_ROOT "\\Config\\S3Campaigns.cfg", host, sizeof host))
        return;
    FILE *f = fopen(host, "w");
    if (!f)
        return;
    fprintf(f, "[S3_CAMPAIGNS]\n");
    for (uint32_t c = 0; c < S3_CAMP_COUNT; c++)
        fprintf(f, "%s=%u\n", s3_prog_keys[c], s3_progress[c]);
    fclose(f);
}

static uint32_t get_camp_progress(uint32_t camp_idx)
{
    load_progress();
    if (camp_idx >= S3_CAMP_COUNT)
        return 0;
    if (settings_get("s3_unlock_all", 0))
        return s3_camps[camp_idx].mission_count;
    return s3_progress[camp_idx];
}

/* ============================================================================
 * Guest helpers
 * ============================================================================ */

static void gui_dlg(uint32_t dlg, uint32_t import, uint32_t id, uint32_t value)
{
    uint32_t engine = RD(GUI_OBJECT);
    if (!engine || !id)
        return;
    CPU saved = cpu;
    PUSH32(value);
    PUSH32(id);
    PUSH32(dlg);
    PUSH32(engine);
    guest_call(RD(import));
    cpu = saved;
}

static void gui9(uint32_t import, uint32_t id, uint32_t value)
{
    gui_dlg(DARK_TRIBE_DIALOG, import, id, value);
}

static uint32_t guest_str_buf(uint32_t *slot, size_t cap, const char *s)
{
    if (!*slot)
        *slot = guest_alloc((uint32_t)cap);
    snprintf((char *)MEM_PTR(*slot), cap, "%s", s ? s : "");
    return *slot;
}

static void gui_set_tooltip(const char *s)
{
    uint32_t engine = RD(GUI_OBJECT);
    if (!engine)
        return;
    uint32_t gs = guest_str_buf(&guest_dlg9_tip, 128, s);
    CPU saved = cpu;
    PUSH32(gs);
    PUSH32(engine);
    guest_call(RD(IMP_GUI_TOOLTIP));
    cpu = saved;
}

static void push_game_state(uint32_t factory_fn, uint32_t arg)
{
    if (!guest_state_scratch)
        guest_state_scratch = guest_alloc(16u);
    WD(guest_state_scratch + 0u, factory_fn);
    WD(guest_state_scratch + 4u, arg);
    WD(guest_state_scratch + 8u, 0u);
    uint32_t head = RD(S3_STATE_HEAD);
    CPU saved = cpu;
    PUSH32(guest_state_scratch);        /* const SStateEntry * */
    PUSH32(head);                       /* list head [0x7b93cc] */
    PUSH32(guest_state_scratch + 8u);   /* out iterator */
    ECX = S3_STATE_LIST;
    guest_call(FN_STATE_PUSH);
    cpu = saved;
    WB(S3_STATE_SWITCH, 1u);
}

static void assign_guest_std_string(uint32_t str_obj, const char *s)
{
    static uint32_t tmp_buf;
    static uint32_t tmp_cap;
    size_t len = s ? strlen(s) : 0;
    if (len + 1 > tmp_cap) {
        guest_free(tmp_buf);
        tmp_cap = (uint32_t)(len + 512);
        tmp_buf = guest_alloc(tmp_cap);
    }
    if (len)
        memcpy(MEM_PTR(tmp_buf), s, len);
    WB(tmp_buf + (uint32_t)len, 0);
    CPU saved = cpu;
    PUSH32((uint32_t)len);
    PUSH32(tmp_buf);
    ECX = str_obj;
    guest_call(RD(IMP_STD_ASSIGN));
    cpu = saved;
}

static void sync_diff_radios(void)
{
    if (!dlg9_diff_norm || !dlg9_diff_hard)
        return;
    uint32_t hard = RD(S3_DIFF_CURRENT) ? 1u : 0u;
    gui9(IMP_GUI_SELECT, dlg9_diff_norm, hard ? 0u : 1u);
    gui9(IMP_GUI_SELECT, dlg9_diff_hard, hard ? 1u : 0u);
}

static void refresh_dlg9_s3(void)
{
    if (!load_campaigns_dat())
        return;
    uint32_t lang = cur_lang();
    static const char *const hdrs[S3_NUM_LANGS] = {
        "Settlers III Campaigns",
        "Die Siedler III Kampagnen",
        "Campagne The Settlers III"
    };
    static const char *const diff_hdrs[S3_NUM_LANGS] = {
        "Difficulty", "Schwierigkeit", "Difficolt\xe0"
    };
    gui9(IMP_GUI_SET_TEXT, 0x81fu, guest_str_buf(&guest_dlg9_title, 64, hdrs[lang]));

    if (dlg9_camp_first) {
        for (uint32_t c = 0; c < S3_CAMP_COUNT; c++) {
            char label[64];
            const char *name = dat_str(s3_camps[c].name_off[lang]);
            if (c == s3_selected_camp)
                snprintf(label, sizeof label, "> %s <", name);
            else
                snprintf(label, sizeof label, "%s", name);
            gui9(IMP_GUI_VISIBILITY, dlg9_camp_first + c, 1u);
            gui9(IMP_GUI_ENABLE, dlg9_camp_first + c, 1u);
            gui9(IMP_GUI_SET_TEXT, dlg9_camp_first + c,
                 guest_str_buf(&guest_dlg9_camps[c], 64, label));
        }
    }
    if (dlg9_diff_label) {
        gui9(IMP_GUI_VISIBILITY, dlg9_diff_label, 1u);
        gui9(IMP_GUI_SET_TEXT, dlg9_diff_label,
             guest_str_buf(&guest_dlg9_diff, 32, diff_hdrs[lang]));
    }
    if (dlg9_diff_norm && dlg9_diff_hard) {
        gui9(IMP_GUI_VISIBILITY, dlg9_diff_norm, 1u);
        gui9(IMP_GUI_VISIBILITY, dlg9_diff_hard, 1u);
        sync_diff_radios();
    }

    const S3CampMeta *cm = &s3_camps[s3_selected_camp];
    uint32_t unlocked = get_camp_progress(s3_selected_camp);
    for (uint32_t i = 0; i < DARK_TRIBE_MISSIONS; i++) {
        uint32_t cid = DARK_TRIBE_FIRST_CONTROL + i;
        if (i < cm->mission_count) {
            uint32_t gi = (uint32_t)cm->first_mission + i;
            const char *mtitle = dat_str(s3_missions[gi * S3_NUM_LANGS + lang].title_off);
            char mlabel[96];
            snprintf(mlabel, sizeof mlabel, "%u. %s", i + 1u, mtitle);
            /* Fit cleanly inside Dlg 9's 175px wooden bar (full title appears in hover tooltip) */
            if (strlen(mlabel) > 21u) {
                mlabel[19] = '.';
                mlabel[20] = '.';
                mlabel[21] = '\0';
            }
            gui9(IMP_GUI_VISIBILITY, cid, 1u);
            gui9(IMP_GUI_SET_TEXT, cid,
                 guest_str_buf(&guest_dlg9_missions[i], 96, mlabel));
            gui9(IMP_GUI_ENABLE, cid, (i <= unlocked) ? 1u : 0u);
        } else {
            gui9(IMP_GUI_VISIBILITY, cid, 0u);
            gui9(IMP_GUI_ENABLE, cid, 0u);
        }
    }
}

void s3_campaigns_enter(void)
{
    if (!s3_campaigns_available())
        return;
    s3_camp_mode = true;
    /* Sync current difficulty from saved GameSettings difficulty */
    WD(S3_DIFF_CURRENT, RD(S3_DIFF_SAVED));
    push_game_state(STATE_CAMP_DARK, 0u);
}

void s3_campaigns_leave(void)
{
    s3_camp_mode = false;
}

bool s3_campaigns_init_dlg9(void)
{
    if (!s3_camp_mode) {
        /* Vanilla Dark Tribe mode: hide all S3 controls & restore all 12 vanilla bars */
        if (dlg9_camp_first) {
            for (uint32_t c = 0; c < S3_CAMP_COUNT; c++)
                gui9(IMP_GUI_VISIBILITY, dlg9_camp_first + c, 0u);
        }
        if (dlg9_diff_label)
            gui9(IMP_GUI_VISIBILITY, dlg9_diff_label, 0u);
        if (dlg9_diff_norm)
            gui9(IMP_GUI_VISIBILITY, dlg9_diff_norm, 0u);
        if (dlg9_diff_hard)
            gui9(IMP_GUI_VISIBILITY, dlg9_diff_hard, 0u);
        for (uint32_t i = 0; i < DARK_TRIBE_MISSIONS; i++)
            gui9(IMP_GUI_VISIBILITY, DARK_TRIBE_FIRST_CONTROL + i, 1u);
        return false;
    }
    refresh_dlg9_s3();
    return true;
}

/* ============================================================================
 * Dialog 9 GUI callback & CStateCampaignDark::OnEvent
 * ============================================================================ */

MOD_REPLACE(00535270)
{
    if (s3_camp_mode && ARG(0) == MENU_EVENT_TIP) {
        uint32_t tip = ARG(2);
        uint32_t lang = cur_lang();
        if (tip == 0x08deu) {
            static const char *const t_norm[S3_NUM_LANGS] = {
                "Difficulty: Normal", "Schwierigkeit: Normal", "Difficolt\xe0: Normale"
            };
            gui_set_tooltip(t_norm[lang]);
            MOD_RETURN(0, 1u);
            return;
        }
        if (tip == 0x08e4u) {
            static const char *const t_hard[S3_NUM_LANGS] = {
                "Difficulty: Hard", "Schwierigkeit: Schwer", "Difficolt\xe0: Difficile"
            };
            gui_set_tooltip(t_hard[lang]);
            MOD_RETURN(0, 1u);
            return;
        }
        /* Replace vanilla Dark Tribe mission tooltips (0x7d6..0x7de, 0x7d3..0x7d5)
         * with the full untruncated S3 mission title */
        int mi = -1;
        if (tip >= 0x07d6u && tip <= 0x07deu)
            mi = (int)(tip - 0x07d6u);
        else if (tip >= 0x07d3u && tip <= 0x07d5u)
            mi = 9 + (int)(tip - 0x07d3u);
        if (mi >= 0 && load_campaigns_dat() && s3_selected_camp < S3_CAMP_COUNT) {
            const S3CampMeta *cm = &s3_camps[s3_selected_camp];
            if ((uint32_t)mi < cm->mission_count) {
                uint32_t gi = (uint32_t)cm->first_mission + (uint32_t)mi;
                const char *mtitle = dat_str(s3_missions[gi * S3_NUM_LANGS + lang].title_off);
                char full[128];
                snprintf(full, sizeof full, "%d. %s", mi + 1, mtitle);
                gui_set_tooltip(full);
            } else {
                gui_set_tooltip("");
            }
            MOD_RETURN(0, 1u);
            return;
        }
    }
    if (s3_camp_mode && ARG(0) == MENU_EVENT_CLICK) {
        uint32_t cid = ARG(1) & 0xffffu;
        if (dlg9_camp_first && cid >= dlg9_camp_first && cid < dlg9_camp_first + S3_CAMP_COUNT) {
            uint32_t idx = cid - dlg9_camp_first;
            PUSH32(MENU_SOUND_CLICK);
            guest_call(FN_MENU_SOUND);
            ESP += 4;
            if (idx != s3_selected_camp) {
                s3_selected_camp = idx;
                refresh_dlg9_s3();
            }
            MOD_RETURN(0, 1u);
            return;
        }
        if (dlg9_diff_norm && cid == dlg9_diff_norm) {
            PUSH32(MENU_SOUND_CLICK);
            guest_call(FN_MENU_SOUND);
            ESP += 4;
            WD(S3_DIFF_CURRENT, 0u);
            sync_diff_radios();
            MOD_RETURN(0, 1u);
            return;
        }
        if (dlg9_diff_hard && cid == dlg9_diff_hard) {
            PUSH32(MENU_SOUND_CLICK);
            guest_call(FN_MENU_SOUND);
            ESP += 4;
            WD(S3_DIFF_CURRENT, 1u);
            sync_diff_radios();
            MOD_RETURN(0, 1u);
            return;
        }
    }
    MOD_ORIGINAL(00535270);
}

/* CStateCampaignDark::OnEvent (thiscall, ret 4):
 *   ev+4 == 0x64: mission index ev+8 clicked -> launch CStateBriefing for 101+selected
 *   ev+4 == 0x65: Back clicked -> leave S3 mode & return to Main Menu */
MOD_REPLACE(004c2f20)
{
    if (!s3_camp_mode) {
        MOD_ORIGINAL(004c2f20);
        return;
    }
    uint32_t ev = ARG(0);
    uint32_t ev_id = ev ? RD(ev + 4u) : 0u;
    if (ev_id == 0x64u) {
        uint32_t m = RD(ev + 8u);
        if (s3_selected_camp < S3_CAMP_COUNT && m < s3_camps[s3_selected_camp].mission_count) {
            /* Persist difficulty if changed */
            uint32_t cur_d = RD(S3_DIFF_CURRENT);
            if (cur_d != RD(S3_DIFF_SAVED)) {
                WD(S3_DIFF_SAVED, cur_d);
                CPU saved = cpu;
                guest_call(FN_SAVE_SETTINGS);
                cpu = saved;
            }
            uint32_t packed = (m << 16) | (S3_CAMP_FIRST + s3_selected_camp);
            push_game_state(STATE_BRIEFING, packed);
        }
        MOD_RETURN(4, 1u);
        return;
    }
    if (ev_id == 0x65u) {
        uint32_t cur_d = RD(S3_DIFF_CURRENT);
        if (cur_d != RD(S3_DIFF_SAVED)) {
            WD(S3_DIFF_SAVED, cur_d);
            CPU saved = cpu;
            guest_call(FN_SAVE_SETTINGS);
            cpu = saved;
        }
        s3_camp_mode = false;
        push_game_state(STATE_MAIN_MENU, 0u);
        MOD_RETURN(4, 1u);
        return;
    }
    MOD_ORIGINAL(004c2f20);
}

/* ============================================================================
 * Native Briefing (Dlg 10, CStateBriefing) for campId 101..108
 * ============================================================================ */

/* LoadBriefingTexts(campId, missionIdx) — cdecl */
MOD_REPLACE(004c2420)
{
    uint32_t camp = ARG(0);
    uint32_t m = ARG(1);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST && load_campaigns_dat()) {
        uint32_t ci = camp - S3_CAMP_FIRST;
        const S3CampMeta *cm = &s3_camps[ci];
        if (m >= cm->mission_count)
            m = 0;
        WD(BRIEF_CAMP_ID, camp);
        WD(BRIEF_MISSION_ID, m);
        uint32_t gi = (uint32_t)cm->first_mission + m;
        uint32_t lang = cur_lang();
        const S3MissionMeta *mm = &s3_missions[gi * S3_NUM_LANGS + lang];

        char full_title[128];
        snprintf(full_title, sizeof full_title, "%s - %u. %s",
                 dat_str(cm->name_off[lang]), m + 1u, dat_str(mm->title_off));
        assign_guest_std_string(BRIEF_STR_TITLE, full_title);
        assign_guest_std_string(BRIEF_STR_OBJ, dat_str(mm->obj_off));
        assign_guest_std_string(BRIEF_STR_STORY, dat_str(mm->story_off));
        assign_guest_std_string(BRIEF_STR_TIP, dat_str(mm->tip_off));
        MOD_RETURN(0, 0u);
        return;
    }
    MOD_ORIGINAL(004c2420);
}

/* ============================================================================
 * Real Settlers III Isometric Diamond Map Preview in Dlg 10 (control 0x81b)
 * ============================================================================ */

static uint16_t pack_rgb5(uint32_t r, uint32_t g, uint32_t b, bool is_555)
{
    if (r > 31u) r = 31u;
    if (g > 31u) g = 31u;
    if (b > 31u) b = 31u;
    if (is_555)
        return (uint16_t)((r << 10) | (g << 5) | b);
    uint32_t g6 = (g << 1) | (g >> 4);
    return (uint16_t)((r << 11) | (g6 << 5) | b);
}

static void draw_s3_briefing_map_preview(uint32_t camp, uint32_t m)
{
    if (camp < S3_CAMP_FIRST || camp > S3_CAMP_LAST || !load_campaigns_dat())
        return;
    uint32_t ci = camp - S3_CAMP_FIRST;
    const S3CampMeta *cm = &s3_camps[ci];
    if (m >= cm->mission_count)
        m = 0;

    char guest_path[128], host_path[VFS_HOST_MAX];
    snprintf(guest_path, sizeof guest_path,
             GUEST_ROOT "\\Map\\Campaign\\s3_%s%02u.map", cm->code, m + 1u);
    if (!vfs_lookup(guest_path, host_path, sizeof host_path))
        return;

    FILE *f = fopen(host_path, "rb");
    if (!f)
        return;

    static const uint8_t s4_pad[24] = {
        0x01, 0xfa, 0x38, 0x26, 0xe4, 0xc0, 0xe0, 0x40,
        0x0b, 0xc2, 0xc0, 0x7d, 0xfa, 0xe2, 0x1b, 0x8e,
        0xf6, 0xf4, 0x0b, 0x42, 0x36, 0x7b, 0x06, 0x03
    };

    uint32_t map_w = 0, n_players = 0;
    uint32_t p_sx[16] = {0}, p_sy[16] = {0};
    uint16_t *preview = NULL;
    uint32_t prev_dim = 0;

    if (fseek(f, 8, SEEK_SET) == 0) {
        for (int iter = 0; iter < 16; iter++) {
            uint8_t eh[24], ph[24];
            if (fread(eh, 1, 24, f) != 24)
                break;
            for (int k = 0; k < 24; k++)
                ph[k] = eh[k] ^ s4_pad[k];
            uint16_t cid = (uint16_t)(ph[0] | (ph[1] << 8));
            uint32_t clen = rle32(ph + 4);
            uint32_t ulen = rle32(ph + 8);
            uint32_t extra = rle32(ph + 20);
            if (cid == 0)
                break;
            if (cid == 1 && ulen == 0xffffffffu && clen >= 16u) {
                uint8_t buf[24];
                if (fread(buf, 1, 16, f) == 16) {
                    n_players = rle32(buf + 4);
                    map_w = rle32(buf + 12);
                    if (n_players > 16u)
                        n_players = 16u;
                }
                if (clen > 16u)
                    fseek(f, (long)(clen - 16u), SEEK_CUR);
            } else if (cid == 2 && ulen == 0xffffffffu && clen >= 45u) {
                uint32_t np = clen / 45u;
                if (np > 16u)
                    np = 16u;
                for (uint32_t i = 0; i < np; i++) {
                    uint8_t rec[45];
                    if (fread(rec, 1, 45, f) != 45)
                        break;
                    p_sx[i] = rle32(rec + 4);
                    p_sy[i] = rle32(rec + 8);
                }
                if (clen > np * 45u)
                    fseek(f, (long)(clen - np * 45u), SEEK_CUR);
            } else if (cid == 4 && ulen == 0xffffffffu && clen >= 256u * 256u * 2u) {
                prev_dim = (extra >= 64u && extra <= 256u) ? extra : 256u;
                size_t want = (size_t)prev_dim * (size_t)prev_dim * 2u;
                if (want <= clen) {
                    preview = malloc(want);
                    if (preview && fread(preview, 1, want, f) != want) {
                        free(preview);
                        preview = NULL;
                    }
                }
                break;
            } else {
                if (fseek(f, (long)clen, SEEK_CUR) != 0)
                    break;
            }
        }
    }
    fclose(f);
    if (!preview || !prev_dim) {
        free(preview);
        return;
    }

    uint32_t engine = RD(GUI_OBJECT);
    uint32_t gfx = RD(GFX_OBJECT);
    if (!engine || !gfx) {
        free(preview);
        return;
    }
    if (!guest_lock_scratch)
        guest_lock_scratch = guest_alloc(32u);

    CPU saved = cpu;
    /* Determine destination 16-bit pixel format (1 = RGB555, != 1 = RGB565) */
    PUSH32(gfx);
    guest_call(RD(IMP_GFX_MODE));
    bool is_555 = (EAX == 1u);

    /* Clear any prior drawing on control 0x81b */
    PUSH32(0x81bu);
    PUSH32(10u);
    PUSH32(engine);
    guest_call(RD(IMP_GUI_ERASE_IMG));

    /* LockOwnerImage(engine, 10, 0x81b, &rect, &dst_ptr, &dst_pitch) */
    uint32_t rect_va = guest_lock_scratch + 0u;
    uint32_t dst_va  = guest_lock_scratch + 16u;
    uint32_t pit_va  = guest_lock_scratch + 20u;
    WD(dst_va, 0u);
    WD(pit_va, 0u);
    PUSH32(pit_va);
    PUSH32(dst_va);
    PUSH32(rect_va);
    PUSH32(0x81bu);
    PUSH32(10u);
    PUSH32(engine);
    guest_call(RD(IMP_GUI_LOCK_IMG));

    uint32_t dst_ptr = RD(dst_va);
    uint32_t pitch = RD(pit_va);
    if (dst_ptr && pitch >= 480u) {
        uint8_t *base = (uint8_t *)MEM_PTR(dst_ptr);
        uint16_t border_px = pack_rgb5(5u, 4u, 2u, is_555);

        /* Blit S4-style isometric diamond (154x154 skewed 2:1 into 240x160 control) */
        for (uint32_t dy = 3u; dy < 157u; dy++) {
            uint32_t x_off = (160u - dy) / 2u + 3u;
            uint32_t sy = (dy * prev_dim) / 160u;
            if (sy >= prev_dim) sy = prev_dim - 1u;
            uint16_t *row = (uint16_t *)(base + dy * pitch);
            const uint16_t *srow = preview + sy * prev_dim;
            for (uint32_t dx = 3u; dx < 157u; dx++) {
                uint32_t out_x = x_off + dx;
                if (out_x >= 240u)
                    continue;
                if (dy == 3u || dy == 156u || dx == 3u || dx == 156u) {
                    row[out_x] = border_px;
                    continue;
                }
                uint32_t sx = (dx * prev_dim) / 160u;
                if (sx >= prev_dim) sx = prev_dim - 1u;
                uint16_t spx = srow[sx];
                /* S3 Chunk 4 RGB555 values are dim (~0..16); gently lift x1.35 for crispness */
                uint32_t r = ((spx >> 10) & 31u);
                uint32_t g = ((spx >> 5) & 31u);
                uint32_t b = (spx & 31u);
                r = (r * 11u) >> 3;
                g = (g * 11u) >> 3;
                b = (b * 11u) >> 3;
                row[out_x] = pack_rgb5(r, g, b, is_555);
            }
        }

        /* Overlay distinct colored diamonds at each player's starting position */
        static const uint8_t p_rgb[8][3] = {
            { 6, 22, 31}, /* P1 (Player): bright blue */
            {31,  5,  5}, /* P2: red */
            {31, 28,  4}, /* P3: yellow */
            { 6, 28,  8}, /* P4: green */
            {31, 16,  3}, /* P5: orange */
            {26,  8, 30}, /* P6: violet */
            {30, 30, 30}, /* P7: white */
            { 5, 28, 26}, /* P8: cyan */
        };
        if (map_w > 0u) {
            uint16_t outline = pack_rgb5(1u, 1u, 1u, is_555);
            for (uint32_t i = 0; i < n_players && i < 8u; i++) {
                if (p_sx[i] >= map_w || p_sy[i] >= map_w)
                    continue;
                int cy = 3 + (int)((p_sy[i] * 154u) / map_w);
                int cx = (int)((160 - cy) / 2) + 6 + (int)((p_sx[i] * 154u) / map_w);
                uint16_t fill = pack_rgb5(p_rgb[i][0], p_rgb[i][1], p_rgb[i][2], is_555);
                int rad = (i == 0u) ? 4 : 3;
                for (int oy = -rad; oy <= rad; oy++) {
                    int py = cy + oy;
                    if (py < 4 || py >= 156)
                        continue;
                    uint16_t *row = (uint16_t *)(base + (uint32_t)py * pitch);
                    for (int ox = -rad; ox <= rad; ox++) {
                        int d = (ox < 0 ? -ox : ox) + (oy < 0 ? -oy : oy);
                        if (d > rad)
                            continue;
                        int px = cx + ox;
                        if (px < 4 || px >= 236)
                            continue;
                        row[px] = (d == rad) ? outline : fill;
                    }
                }
            }
        }

        /* UnlockOwnerImage(engine, 10, 0x81b) */
        PUSH32(0x81bu);
        PUSH32(10u);
        PUSH32(engine);
        guest_call(RD(IMP_GUI_UNLOCK));
    }

    cpu = saved;
    free(preview);
}

/* Dlg 10 init: guard static artwork table 0x5fd844[camp*12 + mission] against OOB
 * and immediately show owner-drawn S3 map preview control 0x81b */
MOD_REPLACE(00534460)
{
    uint32_t camp = RD(BRIEF_CAMP_ID);
    uint32_t m = RD(BRIEF_MISSION_ID);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST && load_campaigns_dat()) {
        uint32_t ci = camp - S3_CAMP_FIRST;
        uint32_t fc = s3_camps[ci].fallback_camp;
        if (fc < 1u || fc > 4u)
            fc = 4u;
        uint32_t fmod = (fc == 4u) ? 12u : 3u;
        WD(BRIEF_CAMP_ID, fc);
        WD(BRIEF_MISSION_ID, m % fmod);
        MOD_ORIGINAL(00534460);
        WD(BRIEF_CAMP_ID, camp);
        WD(BRIEF_MISSION_ID, m);
        /* Show real S3 map preview immediately instead of the '?' placeholder */
        gui_dlg(10u, IMP_GUI_VISIBILITY, 0x81au, 0u);
        gui_dlg(10u, IMP_GUI_VISIBILITY, 0x81bu, 1u);
        s3_brief_preview_drawn = false;
        return;
    }
    MOD_ORIGINAL(00534460);
}

/* CStateBriefing frame tick: render the S3 map preview onto 0x81b before first RenderGui */
MOD_REPLACE(004c1ee0)
{
    uint32_t camp = RD(BRIEF_CAMP_ID);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST && !s3_brief_preview_drawn) {
        s3_brief_preview_drawn = true;
        draw_s3_briefing_map_preview(camp, RD(BRIEF_MISSION_ID));
    }
    MOD_ORIGINAL(004c1ee0);
}

/* Dlg 10 GUI callback: keep real S3 map preview (0x81b) visible when toggling Tips (0x819) */
MOD_REPLACE(00534570)
{
    uint32_t camp = RD(BRIEF_CAMP_ID);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST &&
        ARG(0) == MENU_EVENT_CLICK && (ARG(1) & 0xffffu) == 0x819u) {
        uint32_t show = (ARG(1) >> 16) & 1u;
        uint32_t tip_ptr = show ? RD(BRIEF_STR_TIP + 4u) : 0u;
        if (!tip_ptr)
            tip_ptr = 0x006829c4u; /* "" */
        gui_dlg(10u, IMP_GUI_SET_TEXT, 0x80au, tip_ptr);
        gui_dlg(10u, IMP_GUI_VISIBILITY, 0x81au, 0u);
        gui_dlg(10u, IMP_GUI_VISIBILITY, 0x81bu, 1u);
        MOD_RETURN(0, 1u);
        return;
    }
    MOD_ORIGINAL(00534570);
}

static uint32_t s3_map_fmt_guest(uint32_t ci)
{
    if (!guest_fmt_map[ci]) {
        char buf[64];
        snprintf(buf, sizeof buf, "Map\\Campaign\\s3_%s%%02i.map", s3_camps[ci].code);
        guest_fmt_map[ci] = guest_strdup(buf);
    }
    return guest_fmt_map[ci];
}

static uint32_t s3_mp3_fmt_guest(uint32_t ci)
{
    if (!guest_fmt_mp3[ci]) {
        char buf[64];
        snprintf(buf, sizeof buf, "Snd\\Campaign\\s3_%s%%02i.mp3", s3_camps[ci].code);
        guest_fmt_mp3[ci] = guest_strdup(buf);
    }
    return guest_fmt_mp3[ci];
}

/* CStateBriefing ctor: voiceover MP3 format string or skip for MCD (no voiceover) */
MOD_HOOK(004c145b)
{
    uint32_t camp = EAX;
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST && load_campaigns_dat()) {
        uint32_t ci = camp - S3_CAMP_FIRST;
        if (!s3_camps[ci].has_voice)
            return 0x004c15a8u;
        EAX = s3_mp3_fmt_guest(ci);
        return 0x004c1478u;
    }
    return 0;
}

/* CStateBriefing::OnEvent Back button: return to Dlg 9 in S3 Campaigns mode */
MOD_HOOK(004c17d4)
{
    uint32_t camp = RD(EDI + 4u);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST) {
        s3_camp_mode = true;
        return 0x004c17dau;
    }
    return 0;
}

/* CStateBriefing::OnEvent Start button: map path format string */
MOD_HOOK(004c18fe)
{
    uint32_t camp = RD(EDI + 4u);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST && load_campaigns_dat()) {
        EAX = s3_map_fmt_guest(camp - S3_CAMP_FIRST);
        return 0x004c1910u;
    }
    return 0;
}

/* ============================================================================
 * Campaign progression read / write (f_004e9470 / f_004e9640, cdecl)
 * ============================================================================ */

MOD_REPLACE(004e9470)
{
    uint32_t camp = ARG(0);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST) {
        load_progress();
        MOD_RETURN(0, s3_progress[camp - S3_CAMP_FIRST]);
        return;
    }
    MOD_ORIGINAL(004e9470);
}

MOD_REPLACE(004e9640)
{
    uint32_t camp = ARG(0);
    uint32_t val = ARG(1);
    if (camp >= S3_CAMP_FIRST && camp <= S3_CAMP_LAST) {
        load_progress();
        uint32_t ci = camp - S3_CAMP_FIRST;
        if (val > 15u)
            val = 15u;
        if (val > s3_progress[ci]) {
            s3_progress[ci] = val;
            save_progress();
            rt_log("s3_campaigns: unlocked %s mission %u", s3_prog_keys[ci], val + 1u);
        }
        MOD_RETURN(0, 0u);
        return;
    }
    MOD_ORIGINAL(004e9640);
}

MOD("s3_campaigns", 0);
