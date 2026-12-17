"""Universal BYO Galgame Voice Pack Loader (BA / Arknights / Genshin / Generic Folders & ZIPs).

100% pure Python 3.10+ stdlib.
- Main AGY-Tavern package ships with ZERO bundled or auto-generated voice audio files.
- When no voice pack is loaded, the frontend cleanly uses Scheme B (crisp classic Galgame SFX).
- Users can directly mount any local game voice folder (e.g. Blue Archive full-series voice packs,
  Arknights, Genshin, Star Rail, or any custom folder with .ogg/.mp3/.wav — zero copy, no 25MB cap),
  import a local .zip pack, or upload individual clips.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .session import TavernStore

ALLOWED_AUDIO_EXTS: tuple[str, ...] = (".mp3", ".ogg", ".wav", ".m4a", ".webm")
MAX_VOICE_PACK_BYTES = 50 * 1024 * 1024
MAX_SINGLE_CLIP_BYTES = 8 * 1024 * 1024
MAX_CLIPS_PER_BUCKET_MOOD = 24
MAX_SCAN_FILES = 12000

VOICE_ARCHETYPES: tuple[str, ...] = ("cool_f", "sweet_f", "gentle_f", "calm_m", "youth_m")
VOICE_MOODS: tuple[str, ...] = ("normal", "happy", "shy", "angry", "sad", "surprised", "smug", "serious")

DEFAULT_VOICE_PACK_URL = ""
MIRROR_PREFIXES: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
    "https://ghp.ci/",
    "",
)
USER_AGENT = "AGY-Tavern/0.4.0 (+https://github.com/qq836629074/AGY-Tavern)"

# Popular Blue Archive (BA) student slug -> Chinese & alternative aliases for instant actor matching.
# Works for both English-named files (e.g. Hina_Lobby_1.ogg, JP_Shiroko_Title.ogg) and folder packs!
BA_ACTOR_ALIASES: dict[str, tuple[str, ...]] = {
    "arona": ("阿罗娜", "阿洛娜"),
    "plana": ("普拉娜", "普拉纳"),
    "shiroko": ("白子", "砂狼白子", "黑子"),
    "hoshino": ("星野", "小鸟游星野"),
    "nonomi": ("野宫", "十六夜野宫"),
    "serika": ("芹香", "黑见芹香"),
    "ayane": ("绫音", "奥空绫音"),
    "hina": ("日奈", "空崎日奈"),
    "ako": ("亚子", "天雨亚子"),
    "iori": ("伊织", "银镜伊织"),
    "chinatsu": ("千夏", "火宫千夏"),
    "aru": ("阿露", "陆八魔阿露"),
    "mutsuki": ("睦月", "浅黄睦月"),
    "kayoko": ("佳代子", "鬼方佳代子"),
    "haruka": ("遥香", "伊草遥香"),
    "haruna": ("春奈", "黑馆春奈"),
    "fuuka": ("枫香", "爱清枫香"),
    "makoto": ("真琴", "羽沼真琴"),
    "ibuki": ("伊吹", "丹花伊吹"),
    "yuuka": ("优香", "早濑优香"),
    "noa": ("诺亚", "生盐诺亚"),
    "koyuki": ("小雪", "黑崎小雪"),
    "rio": ("莉音", "调月莉音"),
    "himari": ("阳葵", "明星日鞠", "日鞠"),
    "alice": ("爱丽丝", "天童爱丽丝", "aris"),
    "aris": ("爱丽丝", "天童爱丽丝", "alice"),
    "momoi": ("桃井", "才羽桃井"),
    "midori": ("绿", "才羽绿"),
    "yuzu": ("柚子", "花冈柚子"),
    "neru": ("妮露", "美甘妮露"),
    "asuna": ("明日奈", "一之濑明日奈"),
    "karin": ("花凛", "角楯花凛"),
    "akane": ("朱音", "室笠朱音"),
    "toki": ("时", "飞鸟马时"),
    "mika": ("未花", "咪卡", "圣园未花"),
    "nagisa": ("渚", "桐藤渚"),
    "seia": ("圣娅", "百合园圣娅"),
    "hifumi": ("日富美", "阿慈谷日富美"),
    "azusa": ("梓", "白洲梓"),
    "hanako": ("花子", "浦和花子"),
    "koharu": ("小春", "下江小春"),
    "tsurugi": ("鹤城", "剑先鹤城"),
    "hasumi": ("莲见", "羽川莲见"),
    "ichika": ("一花", "仲正一花"),
    "mari": ("玛丽", "伊落玛丽"),
    "hinata": ("日向", "若叶日向"),
    "ui": ("忧", "古关忧"),
    "kazusa": ("和纱", "杏山和纱"),
    "natsu": ("夏", "柚鸟夏"),
    "reisa": ("玲纱", "宇泽玲纱"),
    "serina": ("芹娜", "鹫见芹娜"),
    "sakurako": ("樱子", "歌住樱子"),
    "mine": ("美祢", "苍森美祢"),
    "wakamo": ("若藻", "狐坂若藻"),
    "izuna": ("泉奈", "久田泉奈"),
    "chise": ("知世", "和乐知世"),
    "kikyou": ("桔梗", "桐生桔梗"),
    "shun": ("瞬", "春原瞬"),
    "kisaki": ("妃咲", "龙华妃咲"),
    "saori": ("沙织", "锭前沙织"),
    "atsuko": ("亚津子", "秤亚津子"),
    "misaki": ("美咲", "戒野美咲"),
    "hiyori": ("日和", "槌永日和"),
    "miyako": ("宫子", "月雪宫子"),
    "saki": ("咲", "空井咲"),
    "miyu": ("美游", "霞泽美游"),
    "moe": ("萌绘", "风仓萌绘"),
    "kanna": ("康娜", "尾刃康娜"),
    "cherino": ("切里诺", "连河切里诺"),
    "nodoka": ("和香", "天见和香"),
    "sora": ("空", "索拉"),
    "rin": ("凛", "七神凛"),
    "momoka": ("桃香", "由良木桃香"),
}

# BA / generic game voice filename keywords -> AGY-Tavern 8 moods
_MOOD_KEYWORD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("shy", (
        "shy", "blush", "embarrass", "love", "memorial", "affinity", "relationship",
        "touch", "headpat", "pat", "kiss", "confess", "害羞", "脸红", "心动", "摸头",
    )),
    ("angry", (
        "angry", "anger", "rage", "mad", "shout", "exskill", "battle_tsa", "battle_shout",
        "attack", "scold", "annoy", "生气", "怒", "攻击", "大招",
    )),
    ("sad", (
        "sad", "cry", "tear", "retire", "defeat", "lose", "damage", "hurt", "hit",
        "groggy", "sorry", "apologize", "难过", "委屈", "战败", "受伤", "低落",
    )),
    ("surprised", (
        "surpris", "shock", "stun", "pickup", "formation_in", "tactic_in", "gacha_get",
        "惊讶", "吃惊", "编队",
    )),
    ("smug", (
        "smug", "tease", "grin", "confident", "mvp", "victory", "battle_win", "win",
        "得意", "胜利", "坏笑",
    )),
    ("serious", (
        "serious", "battle_in", "battle_move", "tactic", "reload", "cover", "buff",
        "command", "strategy", "ready", "common_skill", "normal_skill", "skill", "严肃", "战斗", "技能",
    )),
    ("happy", (
        "happy", "smile", "laugh", "joy", "levelup", "growup", "cafe_act", "cafe_monolog",
        "birthday", "season", "event", "greet", "morning", "welcome", "favor", "开心", "笑", "咖啡厅", "生日",
    )),
)

_GENERIC_CONTAINER_NAMES: set[str] = {
    "voice", "voices", "audio", "sfx", "sound", "sounds", "jp", "cn", "kr", "en",
    "japanese", "chinese", "korean", "english", "ba", "bluearchive", "blue_archive",
    "arknights", "genshin", "starrail", "student", "students", "character", "characters",
    "ogg", "mp3", "wav", "m4a", "voice_cues", "data", "assets", "media", "pack",
}


def voice_cues_dir(store: TavernStore) -> Path:
    return store.root / "data" / "sfx" / "voice_cues"


def voice_pack_config_path(store: TavernStore) -> Path:
    return store.root / "data" / "voice_pack.json"


def load_voice_pack_config(store: TavernStore) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "pack_url": DEFAULT_VOICE_PACK_URL,
        "installed_source": "",
        "installed_version": "",
        "local_dirs": [],
        "clip_max_sec": 2.0,
        "online_ba_enabled": True,
        "online_ak_female_enabled": True,
        "online_ak_male_enabled": True,
        "ak_lang": "jp",
        "actor_bindings": {},
    }
    p = voice_pack_config_path(store)
    if p.is_file():
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                cfg.update(obj)
        except Exception:
            pass
    if not isinstance(cfg.get("local_dirs"), list):
        cfg["local_dirs"] = []
    if not isinstance(cfg.get("actor_bindings"), dict):
        cfg["actor_bindings"] = {}
    cfg["online_ba_enabled"] = bool(cfg.get("online_ba_enabled", True))
    cfg["online_ak_female_enabled"] = bool(cfg.get("online_ak_female_enabled", True))
    cfg["online_ak_male_enabled"] = bool(cfg.get("online_ak_male_enabled", True))
    cfg["ak_lang"] = "cn" if str(cfg.get("ak_lang") or "jp").strip().lower() == "cn" else "jp"
    # Clean legacy broken default github release URL automatically
    if "voice-pack-v1/agy-voice-cues-v1.zip" in str(cfg.get("pack_url") or ""):
        cfg["pack_url"] = ""
    try:
        cfg["clip_max_sec"] = max(0.0, min(15.0, float(cfg.get("clip_max_sec", 2.0))))
    except Exception:
        cfg["clip_max_sec"] = 2.0
    return cfg


def save_voice_pack_config(store: TavernStore, patch: dict[str, Any]) -> dict[str, Any]:
    cfg = load_voice_pack_config(store)
    for k, v in patch.items():
        if v is not None:
            cfg[k] = v
    p = voice_pack_config_path(store)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return cfg


def _safe_segment(text: str, fallback: str = "custom") -> str:
    s = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", str(text or "").strip()).strip(". ")
    return s[:48] or fallback


def _guess_mood(stem: str) -> str:
    s = str(stem or "").lower()
    for mood, keys in _MOOD_KEYWORD_RULES:
        if any(k in s for k in keys):
            return mood
    return "normal"


def _extract_ba_or_actor_from_filename(stem: str) -> str:
    """Extract actor identifier from BA or standard game voice filenames.

    Examples:
      JP_Shiroko_Lobby_1 -> shiroko
      Hina_Battle_In_1 -> hina
      CH0066_Lobby_2 -> ch0066
      Arona_Title -> arona
      CN_白子_开心_01 -> 白子
    """
    s = str(stem or "").strip()
    if not s:
        return ""
    # Strip common language/pack prefixes like JP_, CN_, KR_, EN_, VO_, VOICE_
    s = re.sub(r"^(?:jp|cn|kr|en|zh|vo|voice|ba|sfx)[_\-\s]+", "", s, flags=re.I)
    tokens = [t for t in re.split(r"[_\-\s\.]+", s) if t]
    if not tokens:
        return ""
    first = tokens[0]
    low = first.lower()
    if low in BA_ACTOR_ALIASES:
        return low
    # Check BA internal character ID like CH0066 / CH0184 / NP0001
    if re.fullmatch(r"(?:ch|np)\d{3,5}", low):
        return low
    # Check if any token directly hits BA alias table (e.g. 01_Hina_Lobby)
    for tok in tokens[:3]:
        tl = tok.lower()
        if tl in BA_ACTOR_ALIASES:
            return tl
        for slug, aliases in BA_ACTOR_ALIASES.items():
            if tok in aliases:
                return slug
    # If filename starts with a non-generic character word (e.g. ShirokoSwimsuit_Lobby_1 -> shiroko)
    for slug in BA_ACTOR_ALIASES:
        if len(slug) >= 3 and low.startswith(slug) and low not in _GENERIC_CONTAINER_NAMES:
            return slug
    if len(first) >= 2 and low not in _GENERIC_CONTAINER_NAMES and low not in VOICE_MOODS:
        if not re.fullmatch(r"\d+", first):
            return first
    return ""


def _parse_audio_rel_path(rel_parts: tuple[str, ...]) -> tuple[str, str, str] | None:
    """Classify an audio path from built-in pack, ZIP, or mounted BA/game folder into (scope, bucket, mood)."""
    if not rel_parts:
        return None
    parts = [p.strip() for p in rel_parts if p and p.strip()]
    if not parts:
        return None
    fname = Path(parts[-1]).stem
    fname_low = fname.lower()
    low_parts = [p.lower() for p in parts]

    # 1) Explicit AGY structure: archetypes/<arch>/<mood>/<file> or actors/<name>/<mood>/<file>
    if len(parts) >= 3 and low_parts[0] in ("archetypes", "actors"):
        scope = low_parts[0]
        bucket = parts[1] if scope == "actors" else (low_parts[1] if low_parts[1] in VOICE_ARCHETYPES else "gentle_f")
        mood = low_parts[2] if len(parts) >= 4 and low_parts[2] in VOICE_MOODS else _guess_mood(fname_low)
        return scope, bucket, mood

    # 2) Compact archetype structure: <archetype>/<mood>/<file>
    if len(parts) >= 2 and low_parts[0] in VOICE_ARCHETYPES:
        mood = low_parts[1] if len(parts) >= 3 and low_parts[1] in VOICE_MOODS else _guess_mood(fname_low)
        return "archetypes", low_parts[0], mood

    # 3) Flat archetype filename: cool_f_happy_01.mp3
    for arch in VOICE_ARCHETYPES:
        if arch in fname_low:
            return "archetypes", arch, _guess_mood(fname_low)

    # 4) Universal game / Blue Archive folder & filename detection!
    # Look for a meaningful character folder (skipping generic wrapper folders like JP / Voice / BA / OGG)
    dir_parts = parts[:-1]
    folder_actor = ""
    folder_mood = ""
    for dp in reversed(dir_parts):
        dl = dp.lower()
        if dl in VOICE_MOODS and not folder_mood:
            folder_mood = dl
            continue
        if dl in _GENERIC_CONTAINER_NAMES or re.fullmatch(r"(?:vol|disc|part|cd|set)?\d+", dl):
            continue
        # Normalize BA English/Chinese folder names to canonical slug when known
        if dl in BA_ACTOR_ALIASES:
            folder_actor = dl
            break
        matched_slug = ""
        for slug, aliases in BA_ACTOR_ALIASES.items():
            if dp in aliases:
                matched_slug = slug
                break
        folder_actor = matched_slug or dp
        break

    mood = folder_mood or _guess_mood(fname_low)
    if folder_actor:
        return "actors", folder_actor, mood

    # 5) Flat BA / game folder (all .ogg files directly inside one folder, e.g. Hina_Lobby_1.ogg)
    file_actor = _extract_ba_or_actor_from_filename(fname)
    if file_actor:
        return "actors", file_actor, mood

    return "archetypes", "gentle_f", mood


def _scan_dir_into_manifest(
    base_dir: Path,
    url_prefix: str,
    archetypes: dict[str, dict[str, list[str]]],
    actors: dict[str, dict[str, list[str]]],
    remaining_budget: int,
) -> tuple[int, int]:
    """Scan one directory of audio files into archetypes/actors maps. Returns (added_clips, scanned_total)."""
    if not base_dir.is_dir() or remaining_budget <= 0:
        return 0, 0
    added = 0
    scanned = 0
    for fp in sorted(base_dir.rglob("*")):
        if scanned >= remaining_budget:
            break
        if not fp.is_file() or fp.suffix.lower() not in ALLOWED_AUDIO_EXTS:
            continue
        scanned += 1
        try:
            rel = fp.relative_to(base_dir)
        except Exception:
            continue
        parsed = _parse_audio_rel_path(rel.parts)
        if not parsed:
            continue
        scope, bucket, mood = parsed
        target = actors if scope == "actors" else archetypes
        mood_list = target.setdefault(bucket, {}).setdefault(mood, [])
        if len(mood_list) >= MAX_CLIPS_PER_BUCKET_MOOD:
            continue
        url_rel = "/".join(urllib.parse.quote(p) for p in rel.parts)
        try:
            ver = fp.stat().st_mtime_ns // 1_000_000
        except Exception:
            ver = 1
        mood_list.append(f"{url_prefix}/{url_rel}?v={ver}")
        added += 1
    return added, scanned


def resolve_mounted_voice_file(store: TavernStore, mount_idx: int, rel_subpath: str) -> Path | None:
    """Safely resolve a mounted local voice directory file for HTTP streaming."""
    cfg = load_voice_pack_config(store)
    local_dirs = cfg.get("local_dirs") or []
    if mount_idx < 0 or mount_idx >= len(local_dirs):
        return None
    root = Path(str(local_dirs[mount_idx])).expanduser().resolve()
    if not root.is_dir():
        return None
    clean_sub = urllib.parse.unquote(str(rel_subpath or "")).lstrip("/\\")
    if not clean_sub or ".." in Path(clean_sub).parts:
        return None
    target = (root / clean_sub).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if not target.is_file() or target.suffix.lower() not in ALLOWED_AUDIO_EXTS:
        return None
    return target


def get_voice_pack_manifest(store: TavernStore) -> dict[str, Any]:
    """Return current voice pack installation state & playable clip URLs (local pack + mounted BA/game folders)."""
    root = voice_cues_dir(store)
    cfg = load_voice_pack_config(store)
    archetypes: dict[str, dict[str, list[str]]] = {}
    actors: dict[str, dict[str, list[str]]] = {}
    clip_count = 0
    total_scanned = 0
    pack_meta: dict[str, Any] = {}

    if root.is_dir():
        mpath = root / "manifest.json"
        if mpath.is_file():
            try:
                pack_meta = json.loads(mpath.read_text(encoding="utf-8"))
            except Exception:
                pack_meta = {}
        added, scanned = _scan_dir_into_manifest(
            root, "/api/sfx/voice_cues", archetypes, actors, MAX_SCAN_FILES
        )
        clip_count += added
        total_scanned += scanned

    mounted_info: list[dict[str, Any]] = []
    local_dirs = [str(d).strip() for d in (cfg.get("local_dirs") or []) if str(d).strip()]
    for idx, raw_dir in enumerate(local_dirs):
        p = Path(raw_dir).expanduser()
        exists = p.is_dir()
        dir_added = 0
        if exists and total_scanned < MAX_SCAN_FILES:
            dir_added, dir_scanned = _scan_dir_into_manifest(
                p.resolve(),
                f"/api/sfx/voice_mount/{idx}",
                archetypes,
                actors,
                MAX_SCAN_FILES - total_scanned,
            )
            clip_count += dir_added
            total_scanned += dir_scanned
        mounted_info.append({
            "index": idx,
            "path": raw_dir,
            "exists": exists,
            "clips": dir_added,
        })

    # Include alias lookup for every present actor (enables BA Chinese <-> English auto-matching on frontend)
    actor_aliases: dict[str, list[str]] = {}
    for bucket in actors:
        low = bucket.lower()
        if low in BA_ACTOR_ALIASES:
            actor_aliases[bucket] = list(BA_ACTOR_ALIASES[low])

    # Merge Scheme C online dual voice libraries (BA Female 283 students + Arknights Male 39 operators)
    from .online_voices import build_online_voice_catalog

    online_cat = build_online_voice_catalog(
        store,
        ba_enabled=bool(cfg.get("online_ba_enabled", True)),
        ak_female_enabled=bool(cfg.get("online_ak_female_enabled", True)),
        ak_male_enabled=bool(cfg.get("online_ak_male_enabled", True)),
        ak_lang=str(cfg.get("ak_lang") or "jp"),
    )
    online_actors = online_cat["online_actors"]
    for okey, oaliases in (online_cat.get("actor_aliases") or {}).items():
        actor_aliases[okey] = oaliases

    return {
        "ok": True,
        "installed": clip_count > 0,
        "online_ready": len(online_actors) > 0,
        "has_any_voice": clip_count > 0 or len(online_actors) > 0,
        "clip_count": clip_count,
        "total_scanned": total_scanned,
        "archetypes": archetypes,
        "actors": actors,
        "online_actors": online_actors,
        "online_actor_meta": online_cat["actor_meta"],
        "actor_aliases": actor_aliases,
        "actor_bindings": cfg.get("actor_bindings") or {},
        "online_ba_enabled": bool(cfg.get("online_ba_enabled", True)),
        "online_ak_female_enabled": bool(cfg.get("online_ak_female_enabled", True)),
        "online_ak_male_enabled": bool(cfg.get("online_ak_male_enabled", True)),
        "ak_lang": online_cat["ak_lang"],
        "ba_count": online_cat["ba_count"],
        "ba_full_synced": online_cat["ba_full_synced"],
        "ak_female_count": online_cat["ak_female_count"],
        "ak_male_count": online_cat["ak_male_count"],
        "cache_stats": online_cat["cache_stats"],
        "local_dirs": mounted_info,
        "clip_max_sec": cfg.get("clip_max_sec", 2.0),
        "pack_url": cfg.get("pack_url") or "",
        "installed_source": cfg.get("installed_source") or "",
        "pack_meta": pack_meta,
    }


def bind_character_voice(store: TavernStore, character_name: str, actor_key: str) -> dict[str, Any]:
    """Bind (or unbind when actor_key is empty) a character name to a specific voice actor key."""
    cname = str(character_name or "").strip()
    if not cname:
        raise ValueError("角色名不能为空")
    akey = str(actor_key or "").strip()
    cfg = load_voice_pack_config(store)
    bindings = dict(cfg.get("actor_bindings") or {})
    if akey:
        bindings[cname] = akey
    else:
        bindings.pop(cname, None)
    save_voice_pack_config(store, {"actor_bindings": bindings})
    return get_voice_pack_manifest(store)


def mount_local_voice_dir(store: TavernStore, folder_path: str) -> dict[str, Any]:
    """Mount a local voice pack directory (e.g. BA full-series folder) with zero file copying."""
    raw = str(folder_path or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("请输入本机语音包文件夹路径（例如 D:\\VoicePacks\\BlueArchive）")
    p = Path(raw).expanduser()
    if not p.is_dir():
        raise ValueError(f"找不到该文件夹，请检查路径是否存在：{raw}")
    resolved = str(p.resolve())
    # Verify there is at least 1 audio file inside
    has_audio = any(
        fp.is_file() and fp.suffix.lower() in ALLOWED_AUDIO_EXTS
        for _, fp in zip(range(5000), p.rglob("*"))
    )
    if not has_audio:
        raise ValueError("该文件夹内未找到 .ogg / .mp3 / .wav / .m4a 音频文件")

    cfg = load_voice_pack_config(store)
    cur_dirs = [str(d).strip() for d in (cfg.get("local_dirs") or []) if str(d).strip()]
    if not any(os.path.normcase(d) == os.path.normcase(resolved) for d in cur_dirs):
        cur_dirs.append(resolved)
    save_voice_pack_config(store, {
        "local_dirs": cur_dirs,
        "installed_source": f"local_dir:{resolved}",
    })
    return get_voice_pack_manifest(store)


def unmount_local_voice_dir(store: TavernStore, folder_path: str) -> dict[str, Any]:
    """Remove a mounted local voice directory from config (never deletes the user's original files)."""
    raw = str(folder_path or "").strip().strip('"').strip("'")
    def _norm(p: str) -> str:
        try:
            return os.path.normcase(str(Path(p).expanduser().resolve()))
        except Exception:
            return os.path.normcase(p)
    target_norm = _norm(raw)
    cfg = load_voice_pack_config(store)
    cur_dirs = [str(d).strip() for d in (cfg.get("local_dirs") or []) if str(d).strip()]
    next_dirs = [d for d in cur_dirs if _norm(d) != target_norm and os.path.normcase(d) != os.path.normcase(raw)]
    save_voice_pack_config(store, {"local_dirs": next_dirs})
    return get_voice_pack_manifest(store)


def install_voice_pack_from_zip_bytes(
    store: TavernStore,
    zip_bytes: bytes,
    source_label: str = "zip",
) -> dict[str, Any]:
    """Validate and extract a user-supplied voice pack .zip into `data/sfx/voice_cues/`."""
    if not zip_bytes or len(zip_bytes) > MAX_VOICE_PACK_BYTES:
        raise ValueError("ZIP 语音包体积超过 50MB 限制；大体积语音包请直接使用上方「本机文件夹直连挂载」（不限大小、零拷贝）")
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"语音包不是有效的 ZIP 文件: {exc}") from exc

    dest_root = voice_cues_dir(store)
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted = 0

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        top_dirs = {Path(i.filename).parts[0] for i in infos if len(Path(i.filename).parts) > 1}
        strip_top = (
            next(iter(top_dirs))
            if len(top_dirs) == 1 and next(iter(top_dirs)).lower() not in ("archetypes", "actors", *VOICE_ARCHETYPES)
            else None
        )

        for info in infos:
            parts = [p for p in Path(info.filename).parts if p not in ("", ".")]
            if not parts or any(p == ".." for p in parts) or "__MACOSX" in parts:
                continue
            if strip_top and parts[0] == strip_top:
                parts = parts[1:]
            if not parts or parts[-1].startswith("."):
                continue
            ext = Path(parts[-1]).suffix.lower()
            if parts[-1].lower() == "manifest.json":
                raw = zf.read(info)
                if len(raw) <= 256 * 1024:
                    (dest_root / "manifest.json").write_bytes(raw)
                continue
            if ext not in ALLOWED_AUDIO_EXTS:
                continue
            if info.file_size > MAX_SINGLE_CLIP_BYTES:
                continue
            raw = zf.read(info)
            if not raw or len(raw) > MAX_SINGLE_CLIP_BYTES:
                continue
            parsed = _parse_audio_rel_path(tuple(parts))
            if not parsed:
                continue
            scope, bucket, mood = parsed
            safe_bucket = _safe_segment(bucket, "gentle_f")
            safe_name = _safe_segment(Path(parts[-1]).stem, f"cue_{extracted}") + ext
            target_dir = dest_root / scope / safe_bucket / mood
            target_dir.mkdir(parents=True, exist_ok=True)
            (target_dir / safe_name).write_bytes(raw)
            extracted += 1

    if extracted == 0:
        raise ValueError("压缩包内未找到有效的 .ogg / .mp3 / .wav 语音文件")

    save_voice_pack_config(store, {"installed_source": source_label})
    manifest = get_voice_pack_manifest(store)
    manifest["extracted_count"] = extracted
    return manifest


def download_and_install_voice_pack(
    store: TavernStore,
    custom_url: str | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Download a user-provided voice pack .zip URL and install."""
    cfg = load_voice_pack_config(store)
    url = str(custom_url or cfg.get("pack_url") or "").strip()
    if not url or not re.match(r"^https?://", url, re.I):
        raise ValueError("请先填入你自己的语音包 .zip 下载地址，或直接挂载本机语音包文件夹")

    if custom_url:
        save_voice_pack_config(store, {"pack_url": url})

    urls_to_try: list[str] = []
    if "github.com/" in url:
        for pref in MIRROR_PREFIXES:
            urls_to_try.append(f"{pref}{url}" if pref else url)
    else:
        urls_to_try.append(url)

    from .image_sources import _open_public_url

    last_err = ""
    for candidate_url in urls_to_try:
        req = urllib.request.Request(candidate_url, headers={"User-Agent": USER_AGENT})
        try:
            with _open_public_url(req, timeout=timeout) as resp:
                data = resp.read(MAX_VOICE_PACK_BYTES + 1)
            if len(data) > MAX_VOICE_PACK_BYTES:
                raise ValueError("远程语音包超过 50MB 限制，请先下载到本机后用「本机文件夹直连挂载」")
            return install_voice_pack_from_zip_bytes(store, data, source_label=candidate_url)
        except Exception as exc:
            last_err = str(exc)
            continue

    raise ValueError(f"语音包下载失败（{last_err[:120]}）。建议直接下载解压后挂载本机文件夹。")


def upload_custom_voice_clip(
    store: TavernStore,
    *,
    scope: str = "archetypes",
    bucket: str = "gentle_f",
    mood: str = "normal",
    filename: str = "cue.mp3",
    raw: bytes = b"",
) -> dict[str, Any]:
    """Save a user-uploaded short voice clip (.ogg/.mp3/.wav) for a character or archetype."""
    if not raw or len(raw) < 64 or len(raw) > MAX_SINGLE_CLIP_BYTES:
        raise ValueError("单个语音片段大小需在 64B ~ 8MB 之间")
    ext = Path(filename or "cue.mp3").suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        raise ValueError("仅支持 .ogg / .mp3 / .wav / .m4a / .webm 音频格式")
    clean_scope = "actors" if scope == "actors" else "archetypes"
    clean_bucket = _safe_segment(bucket, "gentle_f")
    if clean_scope == "archetypes" and clean_bucket not in VOICE_ARCHETYPES:
        clean_bucket = "gentle_f"
    clean_mood = mood if mood in VOICE_MOODS else "normal"
    safe_name = _safe_segment(Path(filename).stem, "cue") + ext

    dest_dir = voice_cues_dir(store) / clean_scope / clean_bucket / clean_mood
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, dest)
    return get_voice_pack_manifest(store)


def uninstall_voice_pack(store: TavernStore) -> dict[str, Any]:
    """Remove imported audio inside `data/sfx/voice_cues/` and clear mounted dir links (never deletes external folders)."""
    root = voice_cues_dir(store)
    if root.is_dir():
        shutil.rmtree(root, ignore_errors=True)
    save_voice_pack_config(store, {"installed_source": "", "installed_version": "", "local_dirs": []})
    return get_voice_pack_manifest(store)
