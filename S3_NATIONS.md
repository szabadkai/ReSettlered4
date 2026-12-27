# Settlers III Nations & Campaigns in The Settlers IV Gold (ReSettlered IV)

This fork of ReSettlered IV ports all four **The Settlers III** tribes — **Egyptians**, **Asians**, **Amazons**, and **Settlers III Romans** — and all **8 official Settlers III campaigns (72 missions)** into **The Settlers IV Gold** (GOG 2.50.1516) as a toggleable, non-destructive mod overlay (`s3_mod/`), expanding the engine from 5 to **9 internal races** (8 playable + Dark Tribe AI) so **Settlers IV Romans** and **Settlers III Romans** can play side by side in custom games.

## Nations Overview

| Internal ID | Lobby ID | Nation | Economy Flavor | Bespoke Specialist (L1–L3) | Siege Unit | Music |
|---:|---:|---|---|---|---|---|
| `0` | `0` | S4 Romans | Balanced | Medic | Catapult | Vanilla S4 |
| `1` | `1` | Vikings | Wood-heavy | Axe Warrior | Hammer | Vanilla S4 |
| `2` | `2` | Mayans | Stone-heavy | Blowgun Warrior | Cannon | Vanilla S4 |
| `3` | — | Dark Tribe (AI) | — | Shaman | — | Vanilla S4 |
| `4` | `4` | Trojans | Balanced | Backpack Catapultist | Ballista | Vanilla S4 |
| **`5`** | **`6`** | **Egyptians** | **Stone-heavy** | **Sun Healer** (`SETTLER_MEDIC_01..03`) | **Egyptian Ballista** | S3 Tracks 06, 07, 14 |
| **`6`** | **`7`** | **Asians** | **Wood-heavy** | **Fire-Lance Cannoneer** (`SETTLER_BACKPACKCATAPULTIST_01..03`) | **Asian Cannon** | S3 Tracks 04, 05, 13 |
| **`7`** | **`8`** | **Amazons** | **Balanced** | **Venom Huntress** (`SETTLER_BLOWGUNWARRIOR_01..03`) | **Amazon War Gong** | S3 Tracks 08–11 |
| **`8`** | **`9`** | **S3 Romans** | **Balanced** | **Medic** (`SETTLER_MEDIC_01..03`) | **S3 Roman Catapult** | S3 Tracks 02, 03, 12 |

## Settlers III Campaigns (8 Campaigns, 72 Missions)

Click **S3 Campaigns** on the Main Menu to open the Settlers III campaign selector (with Normal / Hard difficulty toggle, persistent progress in `Config/S3Campaigns.cfg`, and `--set s3_unlock_all=1` to unlock all missions):

| Campaign | Missions | Player Tribe | Source |
|---|---:|---|---|
| **I. Romans** | 8 | Romans | Settlers III Base |
| **I. Egyptians** | 8 | Egyptians | Settlers III Base |
| **I. Asians** | 8 | Asians | Settlers III Base |
| **Amazons** | 12 | Amazons | Quest of the Amazons |
| **3 Gods** | 12 | Romans / Egyptians / Asians / Amazons | Quest of the Amazons |
| **II. Romans** | 8 | Romans | Mission CD |
| **II. Egyptians** | 8 | Egyptians | Mission CD |
| **II. Asians** | 8 | Asians | Mission CD |

Each mission includes:
- Full terrain, elevation, rivers, resources, trees, stones, ruins, starting buildings, settlers, vehicles, and piles converted from the original Settlers III `.map` chunks into native S4 map format (`s3_mod/Map/Campaign/s3_<code%02d>.map`).
- Real Settlers III isometric diamond map preview rendered directly on the Briefing screen (`Dlg 10`), complete with colored player starting-position markers.
- Authentic Settlers III sprites for **all four S3 tribes** simultaneously — Egyptians (`15/25/33`), Asians (`16/26/38`), Amazons (`17/27/35`), and Settlers III Romans (`18/28/36-or-37` loaded in-game, yielding `18/28` cleanly back to menu screens) — so S3 Romans and vanilla S4 Romans (`10/20/30`) coexist in the same match without overwriting each other.
- Localized English and German briefings, mission objectives, tips (toggled via the Tips button), mission titles (with hover tooltips for truncated titles), S3 briefing voiceovers (`s3_mod/Snd/Campaign/s3_<code%02d>.mp3`), and all 13 authentic Settlers III in-game soundtrack tracks (including the S3 Roman score for S3 Roman campaign missions while keeping vanilla S4 Roman music for vanilla S4 games).
- Generated Lua mission scripts implementing each mission's victory and defeat conditions (building/settler/goods targets, territory control, time limits, enemy elimination, and victory progression).

## Launching the Game

From the repository root:

```bash
./build/resettlered4 -g orig
```

- **Playing S3 Campaigns**: Click **S3 Campaigns** on the Main Menu (pass `--set s3_unlock_all=1` to unlock every mission immediately).
- **Selecting an S3 nation in Skirmish / Custom Games**: Go to **Single Player → Free Map → Multi Maps** (unlocked race selection) or Multiplayer and cycle the **Race** selector in the Game Settings lobby. **Egyptians** (Pharaoh Nemes), **Asians** (Samurai Kabuto), **Amazons** (Winged Tiara), and **Settlers III Romans** (Crimson-Plumed Bronze Galea with `III`) all appear alongside **Settlers IV Romans**, Vikings, Mayans, and Trojans in the race cycle and in the Random (`?`) pool — so S3 Romans and S4 Romans can play in the same game.
- **Toggling the mod off**: Disable **Settlers III Nations** in the launcher's Patches page or pass `--set s3_nations=0` to revert cleanly to stock Settlers IV Gold (`orig/` is never modified, and **S3 Campaigns** is automatically hidden).

## Regenerating Assets (`s3_mod/`)

`orig/` and `s3_mod/` are git-ignored and generated locally from your GOG Settlers IV Gold install (`orig/`) and Settlers III assets (`S3_DATA`, defaulting to `../ReSettlered3/game_data`):

```bash
# 1. Compile all S3 buildings, settlers, vehicles, HUD icons, S3 Romans, MP3 soundtracks & S4 XMLs into s3_mod/
#    (automatically builds build/s4_gfx_enc, unpacks orig/game.lib & orig/gfx.lib, and extracts S4 enums)
python3 tools/import_s3_nations.py
# Selective rebuild flags are also supported: --buildings --settlers --vehicles --hud --s3roman --music --configs

# 2. Convert all 72 S3 campaign maps, Lua scripts, localized briefings/tips & voiceovers into s3_mod/
python3 tools/import_s3_campaigns.py
```

## Architecture Summary

- **Relocated 9-Race Static Tables** (`recomp/codegen.c`, `runtime/mem.c`): Expands `CBuildingInfo[9][83]`, `CSettlerInfo[9][70]`, `CVehicleInfo[9][6]`, and race combat factors into reserved guest memory (`0x05000000..0x05120000`) without shifting adjacent globals.
- **VFS Mod Overlay & Dynamic GFX Redirects** (`runtime/vfs.c`): Inserts read-only `s3_mod/` between `user_dir` and `game_dir`, dynamically redirects HUD GFX sets (`9.*` → `hud_egypt.*` / `hud_s3roman.*`, `39.*` → `hud_asian.*`, `29.*` → `hud_amazon.*`) per active player race, and scopes load-only redirects for Amazon vehicles (`35.*` → `veh_amazon.*`) and S3 Romans (`18.*` → `bldg_s3roman.*`, `28.*` → `sett_s3roman.*`, unused `36/37.*` → `veh_s3roman.*`) without modifying `orig/`.
- **Nations Engine Patch** (`patches/s4/s3_nations.c`, `config/s4_main-gog-2.50.1516.json`): Handles `CDefines::GetValue` (`RACE_EGYPTIAN`/`RACE_ASIAN`/`RACE_AMAZON`/`RACE_S3ROMAN`), `CEntityTaskListMgr` `[9][267]`, `CSettlerInfoMgr`/`CVehicleInfoMgr` `[9]`, `CAIBuildingInfo` `[9][83]`, `CGfxManager` slots (`15–18` buildings, `25–28` settlers, `33/38/35/36-or-37` vehicles, cleanly releasing menu slots `18`/`28` on return to Mission Disk / Trojan menus), `CPileMgr::ConvertGoodForRace`, `CGoodDistributionInfo::InitForRace`, `IAIEcoManager::GetRace` (`EconomyAI.dll`), Military AI, Magic, Vehicles, in-game building/goods/shipyard UI race tables, Lobby cycling & crests (`334–337`), and S3 MP3 soundtracks.
- **Campaigns Engine Patch** (`patches/s4/s3_campaigns.c`): Adds the Main Menu **S3 Campaigns** entry (reusing unused control `0x802` on `Dlg 0`), hooks `Dlg 9` (campaign/mission selection, difficulty, hover tooltips) and `Dlg 10` (briefing text, Tips toggle, voiceover playback, and direct RGB555/RGB565 isometric diamond map preview rendering from each `.map`'s Chunk 4 + Chunk 2 start markers), persists progress in `Config/S3Campaigns.cfg`, and handles mission victory/defeat progression.
