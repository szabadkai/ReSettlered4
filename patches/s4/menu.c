/* The game's main menu, as ReSettlered II's patches/s2/name.c and options.c do it (owner,
 * 2026-12-07): "ReSettlered IV - Windows x86_64 - <revision> - for The Settlers IV Gold Edition"
 * one line above the copyright line, as the launcher shows it, and a ReSettlered IV button above
 * Exit that opens ReSettlered IV's menu in the game's window: settings that apply at once and
 * the Patches page (owner, 2026-12-08; until then the button was Patches). When S3 Nations &
 * Campaigns are active, also adds an "S3 Campaigns" button above ReSettlered IV and appends the
 * campaign-selector and difficulty controls to dialog 9 (Dark Tribe / S3 Campaigns screen). */
#include <stdio.h>
#include <string.h>

#include "addr.h"
#include "patchlist.h"
#include "s3_nations.h"

/* the GUI set's format (docs/game-notes.md, GUI sets, and The main menu) */
#define SET_DIALOGS 4u
#define SET_SIZE 12u
#define SET_OFFSETS 16u
#define DIALOG_CONTROLS 12u
#define DIALOG_HEAD 14u
#define CONTROL 36u
#define C_X 2u
#define C_Y 4u
#define C_W 6u
#define C_H 8u
#define C_ID 12u
#define C_TIP 22u
#define C_TIP_EXT 24u
#define C_DLG_BYTE 33u
#define ADDED_MAIN 3u                   /* build line, ReSettlered IV, S3 Campaigns */
#define ADDED_DLG9 11u                  /* 8 campaign bars, difficulty label, Normal & Hard */
#define LINE_RIGHT 730u                 /* where the Blue Byte logo begins */

/* The column's buttons top to bottom, 35 lines apart. The menu state (which extras the
 * copy has) shows some of them and puts Exit on the last one shown. */
#define ROWS 12
static const uint16_t row_ids[ROWS] = {0x9e7, 0x9f4, 0x9e3, 0x9e4, 0x9e6, 0x9e8,
                                       0x9e9, 0x9ea, 0x9e5, 0x9f5, 0x9f6, 0x9f7};
#define ROW_STRIDE 0xc0u
#define STATE_STRIDE 12u
#define STATES 16u

static uint32_t from_set, to_set;
static uint32_t line_id, patches_id, s3_camp_id;
static uint32_t line_text, patches_text, s3_camp_text;
static uint16_t row_y[ROWS];

static uint32_t control_of(uint32_t dialog, uint32_t id)
{
    for (uint32_t k = 0; k < RW(dialog + DIALOG_CONTROLS); k++)
        if (RW(dialog + DIALOG_HEAD + k * CONTROL + C_ID) == id)
            return dialog + DIALOG_HEAD + k * CONTROL;
    return 0;
}

/* The menus' set with extra controls in dialog 0 (Main Menu) and dialog 9 (S3 Campaigns);
 * returns 0 for any other GUI set. */
static uint32_t with_additions(uint32_t set)
{
    uint32_t count = RD(set + SET_DIALOGS), size = RD(set + SET_SIZE);
    uint32_t off0 = RD(set + SET_OFFSETS);
    uint32_t menu = set + off0;
    uint32_t copyright = control_of(menu, MENU_COPYRIGHT), button = control_of(menu, row_ids[ROWS - 1]);
    if (!count || !copyright || !button || !control_of(menu, MENU_VERSION))
        return 0;
    for (int r = 0; r < ROWS; r++) {
        uint32_t c = control_of(menu, row_ids[r]);
        if (!c)
            return 0;
        row_y[r] = RW(c + C_Y);
    }

    uint32_t last = 0;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t d = set + RD(set + SET_OFFSETS + 4 * i);
        for (uint32_t k = 0; k < RW(d + DIALOG_CONTROLS); k++) {
            uint32_t id = RW(d + DIALOG_HEAD + k * CONTROL + C_ID);
            if (id > last)
                last = id;
        }
    }

    /* Check if dialog 9 (Dark Tribe) and dialog 7 (difficulty radios) are present */
    uint32_t off9 = 0, dlg9 = 0, dlg7 = 0;
    uint32_t d9_title = 0, d7_norm = 0, d7_hard = 0;
    bool has_dlg9 = false;
    if (count > 9) {
        off9 = RD(set + SET_OFFSETS + 9 * 4);
        dlg9 = set + off9;
        dlg7 = set + RD(set + SET_OFFSETS + 7 * 4);
        d9_title = control_of(dlg9, 0x81fu);
        d7_norm = control_of(dlg7, 0x96du);
        d7_hard = control_of(dlg7, 0x96eu);
        if (off9 > off0 && d9_title && d7_norm && d7_hard && control_of(dlg9, 0x828u))
            has_dlg9 = true;
    }

    uint32_t add9 = has_dlg9 ? ADDED_DLG9 : 0u;
    if (last + ADDED_MAIN + add9 >= 0xffff)
        return 0;

    uint32_t n0 = RW(menu + DIALOG_CONTROLS);
    uint32_t end0 = off0 + DIALOG_HEAD + n0 * CONTROL;
    uint32_t n9 = has_dlg9 ? RW(dlg9 + DIALOG_CONTROLS) : 0u;
    uint32_t end9 = has_dlg9 ? (off9 + DIALOG_HEAD + n9 * CONTROL) : size;
    uint32_t bytes0 = ADDED_MAIN * CONTROL;
    uint32_t bytes9 = add9 * CONTROL;

    uint32_t copy = guest_alloc(size + bytes0 + bytes9);
    memcpy(MEM_PTR(copy), MEM_PTR(set), end0);
    if (has_dlg9) {
        memcpy(MEM_PTR(copy) + end0 + bytes0, MEM_PTR(set) + end0, end9 - end0);
        memcpy(MEM_PTR(copy) + end9 + bytes0 + bytes9, MEM_PTR(set) + end9, size - end9);
    } else {
        memcpy(MEM_PTR(copy) + end0 + bytes0, MEM_PTR(set) + end0, size - end0);
    }
    WD(copy + SET_SIZE, size + bytes0 + bytes9);

    for (uint32_t i = 0; i < count; i++) {
        uint32_t orig_off = RD(set + SET_OFFSETS + 4 * i);
        uint32_t shift = (orig_off >= end0 ? bytes0 : 0u) +
                         (has_dlg9 && orig_off >= end9 ? bytes9 : 0u);
        WD(copy + SET_OFFSETS + 4 * i, orig_off + shift);
    }

    /* Append 3 controls to dialog 0 (Main Menu) */
    uint32_t c0 = copy + end0;
    memcpy(MEM_PTR(c0), MEM_PTR(copyright), CONTROL);
    line_id = last + 1;
    WW(c0 + C_ID, line_id);
    WW(c0 + C_Y, RW(copyright + C_Y) - RW(copyright + C_H));
    WW(c0 + C_W, LINE_RIGHT - RW(copyright + C_X));

    memcpy(MEM_PTR(c0) + CONTROL, MEM_PTR(button), CONTROL);
    patches_id = last + 2;
    WW(c0 + CONTROL + C_ID, patches_id);

    memcpy(MEM_PTR(c0) + 2 * CONTROL, MEM_PTR(button), CONTROL);
    s3_camp_id = last + 3;
    WW(c0 + 2 * CONTROL + C_ID, s3_camp_id);

    for (uint32_t k = 0; k < ADDED_MAIN; k++) {
        WW(c0 + k * CONTROL + C_TIP, 0xffff);
        WW(c0 + k * CONTROL + C_TIP_EXT, 0xffff);
    }
    WW(copy + RD(copy + SET_OFFSETS) + DIALOG_CONTROLS, n0 + ADDED_MAIN);

    /* Append 11 controls to dialog 9 (8 campaign buttons, difficulty label, Normal/Hard radios) */
    if (has_dlg9) {
        uint32_t new_dlg9 = copy + RD(copy + SET_OFFSETS + 9 * 4);
        /* Widen centered title bar 0x81f so longer localized campaign headers never clip */
        uint32_t new_title = control_of(new_dlg9, 0x81fu);
        if (new_title) {
            WW(new_title + C_X, 200u);
            WW(new_title + C_W, 400u);
        }

        uint32_t c9 = copy + end9 + bytes0;
        uint16_t first_camp_id = (uint16_t)(last + ADDED_MAIN + 1u);
        for (uint32_t i = 0; i < 8u; i++) {
            uint32_t tmpl = control_of(dlg9, DARK_TRIBE_FIRST_CONTROL + i);
            uint32_t dst = c9 + i * CONTROL;
            memcpy(MEM_PTR(dst), MEM_PTR(tmpl), CONTROL);
            WW(dst + C_ID, first_camp_id + i);
            WW(dst + C_X, 115u);
            WW(dst + C_Y, 104u + i * 34u);
            WW(dst + C_W, 175u);
            WW(dst + C_H, 30u);
            WW(dst + C_TIP, 0xffff);
            WW(dst + C_TIP_EXT, 0xffff);
        }

        uint16_t diff_lbl_id = (uint16_t)(first_camp_id + 8u);
        uint32_t dlbl = c9 + 8u * CONTROL;
        memcpy(MEM_PTR(dlbl), MEM_PTR(d9_title), CONTROL);
        WW(dlbl + C_ID, diff_lbl_id);
        WW(dlbl + C_X, 115u);
        WW(dlbl + C_Y, 384u);
        WW(dlbl + C_W, 175u);
        WW(dlbl + C_H, 20u);
        WW(dlbl + C_TIP, 0xffff);
        WW(dlbl + C_TIP_EXT, 0xffff);

        uint16_t diff_norm_id = (uint16_t)(first_camp_id + 9u);
        uint32_t dnorm = c9 + 9u * CONTROL;
        memcpy(MEM_PTR(dnorm), MEM_PTR(d7_norm), CONTROL);
        WW(dnorm + C_ID, diff_norm_id);
        WW(dnorm + C_X, 114u);
        WW(dnorm + C_Y, 408u);
        WB(dnorm + C_DLG_BYTE, (uint8_t)DARK_TRIBE_DIALOG);

        uint16_t diff_hard_id = (uint16_t)(first_camp_id + 10u);
        uint32_t dhard = c9 + 10u * CONTROL;
        memcpy(MEM_PTR(dhard), MEM_PTR(d7_hard), CONTROL);
        WW(dhard + C_ID, diff_hard_id);
        WW(dhard + C_X, 206u);
        WW(dhard + C_Y, 408u);
        WB(dhard + C_DLG_BYTE, (uint8_t)DARK_TRIBE_DIALOG);

        WW(new_dlg9 + DIALOG_CONTROLS, n9 + add9);
        s3_campaigns_set_dlg9_controls(first_camp_id, diff_lbl_id, diff_norm_id, diff_hard_id);
    } else {
        s3_campaigns_set_dlg9_controls(0, 0, 0, 0);
    }
    return copy;
}

MOD_REPLACE(FN_GUI_INIT)
{
    uint32_t set = ARG(3);
    if (set && set != from_set) {
        uint32_t copy = with_additions(set);
        if (copy) {
            /* GuiEngine reads the set it gets and keeps nothing of the one before */
            guest_free(to_set);
            from_set = set;
            to_set = copy;
        }
    }
    if (set && set == from_set)
        WD(ESP + 4 + 3 * 4, to_set);
    MOD_ORIGINAL(FN_GUI_INIT);
}

/* IGuiEngine's (this, dialog 0, control, value), stdcall */
static void gui(uint32_t import, uint32_t id, uint32_t value)
{
    PUSH32(value);
    PUSH32(id);
    PUSH32(0);
    PUSH32(RD(GUI_OBJECT));
    guest_call(RD(import));
}

static uint32_t guest_text(uint32_t *buffer, size_t room, const char *s)
{
    if (!*buffer)
        *buffer = guest_alloc((uint32_t)room);
    snprintf((char *)MEM_PTR(*buffer), room, "%s", s);
    return *buffer;
}

/* Places "S3 Campaigns" (when available) and "ReSettlered IV" right above Exit in the main menu
 * column, shifting Exit down into the unused rows so Exit always remains last. */
static void place_patches(uint32_t menu)
{
    uint32_t state = RD(MENU_STATE);
    int last = -1;
    for (int r = 0; r < ROWS; r++) {
        WW(control_of(menu, row_ids[r]) + C_Y, row_y[r]);
        if (state < STATES && RB(MENU_ROW_SHOWN + r * ROW_STRIDE + state * STATE_STRIDE))
            last = r;
    }
    bool room1 = last >= 0 && last + 1 < ROWS;
    bool show_s3 = s3_campaigns_available() && last >= 0 && last + 2 < ROWS;

    const char *s3_label = "S3 Campaigns";
    uint32_t lang = RD(GAME_LANGUAGE);
    if (lang == 1u)
        s3_label = "S3 Kampagnen";
    else if (lang == 2u)
        s3_label = "Campagne S3";

    gui(IMP_GUI_SET_TEXT, patches_id, guest_text(&patches_text, 24, "ReSettlered IV"));
    gui(IMP_GUI_SET_TEXT, s3_camp_id, guest_text(&s3_camp_text, 24, s3_label));
    gui(IMP_GUI_VISIBILITY, patches_id, room1);
    gui(IMP_GUI_VISIBILITY, s3_camp_id, show_s3);

    if (!room1)
        return;

    if (show_s3) {
        /* S3 Campaigns takes Exit's old row, ReSettlered IV takes last+1, Exit takes last+2;
         * move both hidden rows out of the way so their background never covers visible buttons. */
        WW(control_of(menu, s3_camp_id) + C_Y, row_y[last]);
        WW(control_of(menu, patches_id) + C_Y, row_y[last + 1]);
        WW(control_of(menu, row_ids[last]) + C_Y, row_y[last + 2]);
        WW(control_of(menu, row_ids[last + 1]) + C_Y, row_y[last]);
        WW(control_of(menu, row_ids[last + 2]) + C_Y, row_y[last]);
    } else {
        /* Exit and the hidden button below it change places: a hidden button is drawn as the
         * background, which would cover Exit's picture */
        WW(control_of(menu, patches_id) + C_Y, row_y[last]);
        WW(control_of(menu, row_ids[last]) + C_Y, row_y[last + 1]);
        WW(control_of(menu, row_ids[last + 1]) + C_Y, row_y[last]);
    }
}

/* the game's main menu first, then the line and the buttons */
MOD_REPLACE(FN_MAIN_MENU)
{
    s3_campaigns_leave();
    MOD_ORIGINAL(FN_MAIN_MENU);
    discord_scene(RD(GAME_LANGUAGE), NULL, NULL);
    if (!to_set || RD(GUI_SET) != to_set)
        return;
    uint32_t eax = EAX, ecx = ECX, edx = EDX, last_ret = cpu.last_ret;
    char s[160];
    /* German dates as the launcher writes them, ISO for the other languages */
    snprintf(s, sizeof s, "%s", rt_build_line(RD(GAME_LANGUAGE) == 1 ? '.' : 0));
    gui(IMP_GUI_SET_TEXT, line_id, guest_text(&line_text, sizeof s, s));
    place_patches(to_set + RD(to_set + SET_OFFSETS));
    EAX = eax;
    ECX = ecx;
    EDX = edx;
    cpu.last_ret = last_ret;
}

MOD_REPLACE(FN_DARK_TRIBE_MENU)
{
    if (s3_campaigns_init_dlg9()) {
        MOD_RETURN(0, 0u);
        return;
    }
    uint32_t completed = RD(DARK_TRIBE_COMPLETED), engine = RD(GUI_OBJECT);
    if (completed && engine && settings_get("dark_tribe_unlock_fix", 1)) {
        CPU saved = cpu;
        /* The original menu disables locked buttons but leaves unlocked ones as they were. */
        for (uint32_t i = 1; i < DARK_TRIBE_MISSIONS && i <= completed; i++) {
            PUSH32(1);
            PUSH32(DARK_TRIBE_FIRST_CONTROL + i);
            PUSH32(DARK_TRIBE_DIALOG);
            PUSH32(engine);
            if (!guest_call(RD(IMP_GUI_ENABLE)))
                return;
        }
        cpu = saved;
    }
    MOD_ORIGINAL(FN_DARK_TRIBE_MENU);
}

static uint32_t map_path;

MOD_HOOK(HOOK_MAP_NAME)
{
    map_path = EAX;
    return 0;
}

MOD_HOOK(HOOK_GAME_TYPE)
{
    discord_scene(RD(GAME_LANGUAGE), gstr(EAX), gstr(map_path));
    return 0;
}

/* Clicks on ReSettlered IV or S3 Campaigns in the main menu */
MOD_REPLACE(FN_MENU_EVENT)
{
    if (to_set && RD(GUI_SET) == to_set && ARG(0) == MENU_EVENT_CLICK) {
        uint32_t cid = ARG(1) & 0xffffu;
        if (patches_id && cid == patches_id) {
            PUSH32(MENU_SOUND_CLICK);
            guest_call(FN_MENU_SOUND);
            ESP += 4;
            video_game_menu();
            MOD_RETURN(0, 1);
            return;
        }
        if (s3_camp_id && cid == s3_camp_id && s3_campaigns_available()) {
            PUSH32(MENU_SOUND_CLICK);
            guest_call(FN_MENU_SOUND);
            ESP += 4;
            s3_campaigns_enter();
            MOD_RETURN(0, 1);
            return;
        }
    }
    MOD_ORIGINAL(FN_MENU_EVENT);
}

MOD("menu", 0);
