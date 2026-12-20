"""Zero-dependency AI Auto-Sprite, Emotion Pack Importer & Auto Scene BG Engine.

Uses only Python 3.10+ stdlib (urllib.request, json, zipfile, re, hashlib, pathlib).
0 image-generation quota consumption: relies on keyless public APIs (Bangumi, MediaWiki
PRTS/Moegirl, Safebooru) + local asset caching + frontend procedural fallback.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .models import safe_id_path, slugify

if TYPE_CHECKING:
    from .session import TavernStore

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 AGY-Tavern/0.4.0"
ALLOWED_IMAGE_EXTS: tuple[str, ...] = (".png", ".webp", ".jpg", ".jpeg", ".gif")
MAX_REMOTE_IMAGE_BYTES = 10 * 1024 * 1024

# Short cooldown for sources that timed out / failed recently so batch fetch never hangs 60s+
_SOURCE_FAIL_UNTIL: dict[str, float] = {}
_SOURCE_COOLDOWN_SEC = 300.0


def _source_available(src: str) -> bool:
    return time.monotonic() >= _SOURCE_FAIL_UNTIL.get(src, 0.0)


def _mark_source_failed(src: str) -> None:
    _SOURCE_FAIL_UNTIL[src] = time.monotonic() + _SOURCE_COOLDOWN_SEC


def reset_source_cooldowns() -> None:
    _SOURCE_FAIL_UNTIL.clear()

# 8 canonical Galgame emotion slots with fuzzy Chinese/English keywords
EMOTION_SLOTS: tuple[str, ...] = (
    "normal",
    "happy",
    "shy",
    "angry",
    "sad",
    "surprised",
    "smug",
    "serious",
)

EMOTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "happy": ("happy", "joy", "smile", "laugh", "cheer", "glad", "delight", "excited", "开心", "高兴", "微笑", "大笑", "愉悦", "喜悦", "笑", "乐"),
    "shy": ("shy", "blush", "embarrass", "bashful", "fluster", "love", "heart", "害羞", "脸红", "羞涩", "娇羞", "心动", "腼腆", "娇"),
    "angry": ("angry", "anger", "mad", "furious", "annoy", "rage", "glare", "pout", "生气", "愤怒", "恼怒", "气愤", "鼓腮", "炸毛", "怒", "烦"),
    "sad": ("sad", "cry", "tear", "sorrow", "depress", "upset", "gloom", "hurt", "难过", "伤心", "悲伤", "哭", "委屈", "低落", "失落", "忧伤"),
    "surprised": ("surpris", "shock", "amaze", "stun", "panic", "startle", "wow", "惊讶", "震惊", "吃惊", "惊愕", "吓", "愣", "惊"),
    "smug": ("smug", "grin", "confident", "tease", "playful", "wink", "proud", "得意", "坏笑", "自信", "俏皮", "调侃", "挑眉", "傲"),
    "serious": ("serious", "stern", "cold", "focus", "battle", "combat", "think", "calm", "严肃", "认真", "冷峻", "凝重", "警惕", "思考", "战斗", "冷静"),
    "normal": ("normal", "default", "neutral", "idle", "stand", "base", "平静", "默认", "常态", "普通", "常规", "立绘"),
}

# Known ACG franchise prefixes for smart query parsing & wiki routing
_ACG_IP_PREFIX_RULES: tuple[tuple[str, str], ...] = (
    (r"^(?:明日方舟|方舟|罗德岛|arknights)[\s·\-_:：]*", "arknights"),
    (r"^(?:原神|genshin(?:\s*impact)?)[\s·\-_:：]*", "ys"),
    (r"^(?:崩坏[：:·\s]*星穹铁道|星穹铁道|星铁|崩铁|hsr)[\s·\-_:：]*", "sr"),
    (r"^(?:碧蓝航线|舰b|azur\s*lane)[\s·\-_:：]*", "blhx"),
    (r"^(?:蔚蓝档案|碧蓝档案|blue\s*archive)[\s·\-_:：]*", "ba"),
    (r"^(?:绝区零|zzz)[\s·\-_:：]*", "zzz"),
    (r"^(?:鸣潮|wuthering\s*waves)[\s·\-_:：]*", "ww"),
    (r"^(?:崩坏3|崩坏三|honkai\s*3rd)[\s·\-_:：]*", "bh3"),
    (r"^(?:东方project|东方|touhou)[\s·\-_:：]*", "touhou"),
    (r"^(?:fgo|fate(?:/grand\s*order)?)[\s·\-_:：]*", "fate"),
)

# High-precision official Safebooru character tags for popular ACG characters
_ACG_BOORU_TAGS: dict[str, str] = {
    "博士": "doctor_(arknights)",
    "明日方舟博士": "doctor_(arknights)",
    "罗德岛博士": "doctor_(arknights)",
    "普瑞赛斯": "priestess_(arknights)",
    "特蕾西娅": "theresa_(arknights)",
    "阿米娅": "amiya_(arknights)",
    "杜宾": "dobermann_(arknights)",
    "凯尔希": "kal'tsit_(arknights)",
    "斯卡蒂": "skadi_(arknights)",
    "德克萨斯": "texas_(arknights)",
    "拉普兰德": "lappland_(arknights)",
    "银灰": "silverash_(arknights)",
    "缪尔赛思": "muelsyse_(arknights)",
    "陈": "chen_(arknights)",
    "能天使": "exusiai_(arknights)",
    "艾雅法拉": "eyjafjalla_(arknights)",
    "史尔特尔": "surtr_(arknights)",
    "霜星": "frostnova_(arknights)",
    "塔露拉": "talulah_(arknights)",
    "维什戴尔": "w_(arknights)",
    "W": "w_(arknights)",
    "迷迭香": "rosmontis_(arknights)",
    "铃兰": "suzuran_(arknights)",
    "泥岩": "mudrock_(arknights)",
    "耀骑士临光": "nearl_(arknights)",
    "临光": "nearl_(arknights)",
    "玛恩纳": "mlynar_(arknights)",
    "逻各斯": "logos_(arknights)",
    "阿斯卡纶": "ascalon_(arknights)",
    "伊内丝": "ines_(arknights)",
    "红": "projekt_red_(arknights)",
    "白面鸮": "ptilopsis_(arknights)",
    "流萤": "firefly_(honkai:_star_rail)",
    "三月七": "march_7th_(honkai:_star_rail)",
    "卡芙卡": "kafka_(honkai:_star_rail)",
    "黄泉": "acheron_(honkai:_star_rail)",
    "知更鸟": "robin_(honkai:_star_rail)",
    "阮梅": "ruan_mei_(honkai:_star_rail)",
    "黑塔": "herta_(honkai:_star_rail)",
    "大黑塔": "the_herta_(honkai:_star_rail)",
    "花火": "sparkle_(honkai:_star_rail)",
    "银狼": "silver_wolf_(honkai:_star_rail)",
    "砂金": "aventurine_(honkai:_star_rail)",
    "丹恒": "dan_heng_(honkai:_star_rail)",
    "镜流": "jingliu_(honkai:_star_rail)",
    "芙宁娜": "furina_(genshin_impact)",
    "雷电将军": "raiden_shogun",
    "胡桃": "hu_tao_(genshin_impact)",
    "甘雨": "ganyu_(genshin_impact)",
    "神里绫华": "kamisato_ayaka",
    "纳西妲": "nahida_(genshin_impact)",
    "钟离": "zhongli_(genshin_impact)",
    "温迪": "venti_(genshin_impact)",
    "初音未来": "hatsune_miku",
    "蕾姆": "rem_(re:zero)",
    "爱蜜莉雅": "emilia_(re:zero)",
    "贝尔法斯特": "belfast_(azur_lane)",
    "企业": "enterprise_(azur_lane)",
    "光辉": "illustrious_(azur_lane)",
    "圣路易斯": "st._louis_(azur_lane)",
    "柴郡": "cheshire_(azur_lane)",
    "白子": "shiroko_(blue_archive)",
    "星野": "hoshino_(blue_archive)",
    "日奈": "hina_(blue_archive)",
    "爱丽丝": "aris_(blue_archive)",
    "优香": "yuuka_(blue_archive)",
    "星见雅": "hoshimi_miyabi",
    "艾莲": "ellen_joe",
    "今汐": "jinhsi_(wuthering_waves)",
    "长离": "changli_(wuthering_waves)",
    "守岸人": "the_shorekeeper_(wuthering_waves)",
}

_CHAR_VISUAL_TAG_RULES: tuple[tuple[str, str], ...] = (
    (r"兔耳|卡特斯", "rabbit_ears"),
    (r"猫耳|菲林", "cat_ears"),
    (r"狼耳|犬耳|鲁珀|佩洛", "wolf_ears"),
    (r"狐耳|沃尔珀", "fox_ears"),
    (r"精灵耳|尖耳|精灵", "pointy_ears"),
    (r"兽耳", "animal_ears"),
    (r"双角|恶魔角|萨卡兹|龙角", "horns"),
    (r"翅膀|羽翼|天使翼|恶魔翼", "wings"),
    (r"灰白|灰发|银灰", "grey_hair"),
    (r"银发|白发|雪发|白毛|银毛", "white_hair"),
    (r"黑发|乌发|墨发|黑毛", "black_hair"),
    (r"金发|黄发|金毛", "blonde_hair"),
    (r"红发|赤发|绯发|红毛", "red_hair"),
    (r"蓝发|青发|蓝毛", "blue_hair"),
    (r"紫发|紫毛", "purple_hair"),
    (r"粉发|樱发|粉毛", "pink_hair"),
    (r"棕发|褐发|茶发", "brown_hair"),
    (r"绿发|翠发", "green_hair"),
    (r"红瞳|赤瞳|血瞳|绯瞳|红眼", "red_eyes"),
    (r"蓝瞳|蔚蓝眼|青瞳|蓝眼", "blue_eyes"),
    (r"金瞳|琥珀瞳|黄瞳|金眼", "yellow_eyes"),
    (r"紫瞳|紫眼", "purple_eyes"),
    (r"绿瞳|翠瞳|碧瞳|绿眼", "green_eyes"),
    (r"异色瞳|鸳鸯眼", "heterochromia"),
    (r"双马尾", "twintails"),
    (r"马尾|高马尾", "ponytail"),
    (r"长发|飘逸长发|及腰", "long_hair"),
    (r"短发|齐耳|利落短发", "short_hair"),
    (r"兜帽|连帽", "hood"),
    (r"面具|面罩|口罩", "mask"),
    (r"眼镜|金丝眼镜|黑框", "glasses"),
    (r"女仆", "maid"),
    (r"黑风衣|黑色风衣|黑大衣", "black_coat"),
    (r"风衣|大衣|外套", "coat"),
    (r"白大褂|医生|研究员", "lab_coat"),
    (r"军装|制服|指挥官|干员", "military_uniform"),
    (r"校服|学园|中学生|高中生", "school_uniform"),
    (r"西装|总裁|职场|秘书|OL|白领|执事", "suit"),
    (r"古风|汉服|长袍|仙侠|道袍|古装|剑客|师尊", "chinese_clothes"),
    (r"和服|巫女|武士", "kimono"),
    (r"修女", "nun"),
    (r"洛丽塔|哥特", "lolita_fashion"),
    (r"盔甲|骑士|战甲|机甲", "armor"),
    (r"白裙|白色连衣裙", "white_dress"),
    (r"黑裙|黑色连衣裙", "black_dress"),
    (r"连衣裙|长裙|洋装|礼服", "dress"),
)

_CHAR_VISUAL_ZH_RULES: tuple[tuple[str, str], ...] = (
    (r"银发|银毛", "银发"),
    (r"白发|雪发|白毛", "白发"),
    (r"黑发|乌发|墨发|黑毛", "黑发"),
    (r"金发|黄发|金毛", "金发"),
    (r"红发|赤发|绯发|红毛", "红发"),
    (r"蓝发|青发|蓝毛", "蓝发"),
    (r"紫发|紫毛", "紫发"),
    (r"粉发|樱发|粉毛", "粉发"),
    (r"棕发|褐发|茶发", "棕发"),
    (r"绿发|翠发", "绿发"),
    (r"灰发|灰白", "灰发"),
    (r"异色瞳|鸳鸯眼", "异色瞳"),
    (r"红瞳|赤瞳|绯瞳|血瞳|红眼", "红瞳"),
    (r"蓝瞳|青瞳|蔚蓝眼|蓝眼", "蓝瞳"),
    (r"金瞳|琥珀瞳|金眼", "金瞳"),
    (r"紫瞳|紫眼", "紫瞳"),
    (r"绿瞳|翠瞳|碧瞳|绿眼", "绿瞳"),
    (r"猫耳|菲林", "猫耳"),
    (r"兔耳|卡特斯", "兔耳"),
    (r"狐耳|沃尔珀", "狐耳"),
    (r"狼耳|犬耳", "狼耳"),
    (r"精灵耳|尖耳", "精灵耳"),
    (r"恶魔角|龙角|双角|萨卡兹", "角"),
    (r"双马尾", "双马尾"),
    (r"高马尾|马尾", "马尾"),
    (r"长发|及腰", "长发"),
    (r"短发|齐耳", "短发"),
    (r"兜帽|连帽", "兜帽"),
    (r"面具|面罩", "面具"),
    (r"眼镜|金丝眼镜|黑框", "眼镜"),
    (r"黑风衣|黑色风衣|黑大衣", "黑风衣"),
    (r"风衣|大衣", "风衣"),
    (r"白大褂", "白大褂"),
    (r"女仆", "女仆装"),
    (r"军装|制服", "制服"),
    (r"校服|学园", "校服"),
    (r"西装|执事|秘书", "西装"),
    (r"古风|汉服|仙侠|道袍|古装|师尊|剑客", "古风"),
    (r"和服|巫女", "和服"),
    (r"修女", "修女"),
    (r"洛丽塔|哥特", "哥特洛丽塔"),
    (r"盔甲|骑士|战甲", "骑士盔甲"),
    (r"赛博|机甲|科幻", "赛博朋克"),
    (r"白裙", "白裙"),
    (r"黑裙", "黑裙"),
    (r"礼服|连衣裙|长裙", "礼服裙"),
    (r"冷漠|高冷|冷艳|冰山", "高冷"),
    (r"温柔|治愈", "温柔"),
    (r"侦探|魔法师|法师|刺客|吸血鬼", "奇幻"),
)

_SCENE_KEYWORD_RULES: tuple[tuple[str, str, str], ...] = (
    (r"切尔诺伯格|石棺|废墟|战区|断壁|灾难", "ruins,destroyed", "fantasy"),
    (r"咖啡|茶室|奶茶|甜品", "cafe,indoors", "indoor"),
    (r"教室|课堂|讲台|黑板", "classroom,indoors", "indoor"),
    (r"天台|屋顶|楼顶", "rooftop,sky", "urban"),
    (r"图书馆|书房|藏书|书架", "library,indoors", "indoor"),
    (r"展厅|美术馆|画廊|博物馆|艺术馆", "museum,indoors", "indoor"),
    (r"寝室|宿舍|卧室|房间|公寓|家中|客厅|酒店|老家|旧楼", "bedroom,indoors", "indoor"),
    (r"办公室|会议室|公司|工作室|画室", "office,indoors", "indoor"),
    (r"酒馆|酒吧|餐厅|食堂|客栈|饭店", "restaurant,indoors", "indoor"),
    (r"舰桥|飞船|太空|基地|指挥室|罗德岛|实验室|机库|核心塔|走廊|医疗室", "corridor,indoors", "scifi"),
    (r"雪原|雪山|冰原|暴雪|雪地|冬日", "snow,winter", "nature"),
    (r"森林|树林|竹林|山谷|山林|郊外", "forest,nature", "nature"),
    (r"海边|沙滩|海港|码头|岛屿|海岸|湖畔", "beach,ocean", "nature"),
    (r"宫殿|神殿|宗门|古堡|城墙|遗迹|祭坛|教堂|圣殿", "castle,architecture", "fantasy"),
    (r"校园|大学|操场|梧桐|礼堂|学院", "school,outdoors", "urban"),
    (r"龙门|街道|商业街|城市|地铁|广场|街头|夜市|路口|公园|老街|城南", "cityscape,street", "urban"),
)


def detect_ext_from_bytes(raw: bytes, fallback: str = ".png") -> str:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    ext = fallback.lower()
    if ext == ".jpeg":
        return ".jpg"
    return ext if ext in ALLOWED_IMAGE_EXTS else ".png"


def match_emotion_slot(label: str) -> str:
    """Map Chinese/English mood name or filename to one of the 8 canonical emotion slots."""
    low = str(label or "").strip().lower()
    if not low:
        return "normal"
    if low in EMOTION_SLOTS:
        return low
    for slot in ("smug", "shy", "angry", "sad", "surprised", "serious", "happy", "normal"):
        for kw in EMOTION_KEYWORDS[slot]:
            if kw in low:
                return slot
    return "normal"


def parse_acg_query(query: str) -> tuple[str, str]:
    """Split a Chinese/English query into (ip_hint, stripped_character_name)."""
    raw = str(query or "").strip()
    if not raw:
        return "", ""
    for pat, ip_code in _ACG_IP_PREFIX_RULES:
        m = re.match(pat, raw, re.I)
        if m:
            rest = raw[m.end():].strip()
            return ip_code, (rest or raw)
    return "", raw


def extract_chinese_visual_terms(
    name: str = "",
    description: str = "",
    personality: str = "",
    role: str = "",
) -> list[str]:
    """Extract clean Chinese visual appearance keywords from OC description/role (excludes character name!)."""
    blob = f"{role} {personality} {description}".strip()
    if not blob:
        return []
    is_male = bool(re.search(r"男性|男生|少年|青年男|大叔|男主|父亲|少爷|师兄|公子|先生|男子|美男|\b1boy\b|\bmale\b", blob, re.I))
    is_female = bool(re.search(r"女性|女生|少女|御姐|学姐|学妹|女主|小姐|夫人|姐姐|妹妹|女儿|公主|校花|仙子|萝莉|\b1girl\b|\bfemale\b", blob, re.I))
    terms: list[str] = []
    if is_male and not is_female:
        terms.append("少年" if re.search(r"少年|男孩|学弟|学生", blob) else ("大叔" if "大叔" in blob else "美男"))
    elif is_female and not is_male:
        terms.append("御姐" if re.search(r"御姐|高冷|冷艳|姐姐|女王|师尊", blob) else ("萝莉" if "萝莉" in blob else "少女"))
    for pattern, zh_term in _CHAR_VISUAL_ZH_RULES:
        if re.search(pattern, blob, re.I) and zh_term not in terms:
            terms.append(zh_term)
        if len(terms) >= 6:
            break
    return terms


def build_oc_visual_query(
    name: str = "",
    description: str = "",
    personality: str = "",
    role: str = "",
    kind: str = "sprite",
) -> str:
    """Build a crisp Chinese anime visual search query (max 3 traits) for an OC without using their OC name."""
    terms = extract_chinese_visual_terms(name=name, description=description, personality=personality, role=role)
    if not terms:
        return ""
    suffix = "头像" if kind == "avatar" else "立绘"
    # Keep to 3 core traits (e.g. hair + eye/outfit + gender) so Bing/Baidu return rich candidate pools
    return " ".join(["二次元"] + terms[:3] + [suffix])


def is_likely_original_character(
    name: str = "",
    description: str = "",
    personality: str = "",
    role: str = "",
) -> bool:
    """Detect whether a character is an Original Character (OC) that should be searched by appearance rather than name."""
    ip_hint, stripped = parse_acg_query(name)
    if ip_hint:
        return False
    if _lookup_acg_booru_tag(name) or _lookup_acg_booru_tag(stripped):
        return False
    zh_terms = extract_chinese_visual_terms(name=name, description=description, personality=personality, role=role)
    if len(zh_terms) >= 1:
        return True
    desc_blob = f"{role} {personality} {description}".strip()
    if len(desc_blob) >= 6 and not any(re.search(pat, desc_blob, re.I) for pat, _ in _ACG_IP_PREFIX_RULES):
        return True
    return False


def extract_visual_tags(
    name: str = "",
    description: str = "",
    personality: str = "",
    role: str = "",
) -> list[str]:
    """Extract anime visual appearance tags for keyless portrait search (0 LLM tokens)."""
    blob = f"{name} {role} {personality} {description}"
    is_male = bool(re.search(r"男性|男生|少年|青年男|大叔|男主|父亲|少爷|师兄|公子|先生|男子|美男|\b1boy\b|\bmale\b", blob, re.I))
    is_female = bool(re.search(r"女性|女生|少女|御姐|学姐|学妹|女主|小姐|夫人|姐姐|妹妹|女儿|公主|校花|仙子|萝莉|\b1girl\b|\bfemale\b", blob, re.I))
    tags: list[str] = ["1boy" if (is_male and not is_female) else "1girl", "solo"]
    for pattern, tag in _CHAR_VISUAL_TAG_RULES:
        if re.search(pattern, blob, re.I) and tag not in tags:
            tags.append(tag)
        if len(tags) >= 5:
            break
    return tags


def classify_scene_category(location: str) -> str:
    """Classify a story location into indoor / urban / nature / fantasy / scifi."""
    loc = str(location or "").strip()
    if not loc:
        return "urban"
    for pattern, _tags, cat in _SCENE_KEYWORD_RULES:
        if re.search(pattern, loc, re.I):
            return cat
    return "indoor" if re.search(r"室|馆|店|屋|房|厅|楼内|阁", loc) else "urban"


def extract_scene_tags(location: str, time_str: str = "") -> list[str]:
    """Map a Chinese/English story location + time into safe scenery search tags."""
    loc = str(location or "").strip()
    tags: list[str] = ["scenery", "no_humans"]
    matched = False
    for pattern, kw_csv, _cat in _SCENE_KEYWORD_RULES:
        if re.search(pattern, loc, re.I):
            for part in kw_csv.split(","):
                if part and part not in tags:
                    tags.append(part)
            matched = True
            break
    if not matched:
        tags.append("outdoors")
    t = str(time_str or "")
    if re.search(r"夜|晚|子时|深夜|午夜|星空|night|midnight", t, re.I):
        tags.append("night")
    elif re.search(r"黄昏|傍晚|夕阳|日落|sunset|dusk", t, re.I):
        tags.append("sunset")
    return tags[:5]


def _sprites_dir(avatars_dir: Path, avatar_key: str) -> Path:
    safe_id_path(avatars_dir, avatar_key, ".png")
    return avatars_dir / avatar_key / "sprites"


def _candidates_path(avatars_dir: Path, avatar_key: str) -> Path:
    safe_id_path(avatars_dir, avatar_key, ".png")
    return avatars_dir / avatar_key / "candidates.json"


def _avatar_candidates_path(avatars_dir: Path, avatar_key: str) -> Path:
    safe_id_path(avatars_dir, avatar_key, ".png")
    return avatars_dir / avatar_key / "avatar_candidates.json"


def _find_main_avatar_file(avatars_dir: Path, avatar_key: str) -> Path | None:
    if not avatar_key:
        return None
    for ext in (".png", ".webp", ".jpg", ".gif"):
        try:
            p = safe_id_path(avatars_dir, avatar_key, ext)
        except ValueError:
            return None
        if p.is_file():
            return p
    return None


def _find_sprite_normal_file(avatars_dir: Path, avatar_key: str) -> Path | None:
    if not avatar_key:
        return None
    try:
        sdir = _sprites_dir(avatars_dir, avatar_key)
    except ValueError:
        return None
    if not sdir.is_dir():
        return None
    for slot in ("normal", *EMOTION_SLOTS):
        for ext in (".png", ".webp", ".gif", ".jpg"):
            fp = sdir / f"{slot}{ext}"
            if fp.is_file():
                return fp
    return None


def list_character_sprites(avatars_dir: Path, avatar_key: str) -> dict[str, Any]:
    """Return strictly decoupled Galgame sprite URLs (sprites/) vs square avatar URL."""
    slots: dict[str, str] = {}
    avatar_file = _find_main_avatar_file(avatars_dir, avatar_key)
    avatar_url = None
    if avatar_file:
        ver = avatar_file.stat().st_mtime_ns // 1_000_000
        avatar_url = f"/api/avatars/{avatar_file.name}?v={ver}"

    sdir = _sprites_dir(avatars_dir, avatar_key)
    sprite_has_alpha = False
    if sdir.is_dir():
        for slot in EMOTION_SLOTS:
            for ext in (".png", ".webp", ".gif", ".jpg"):
                fp = sdir / f"{slot}{ext}"
                if fp.is_file():
                    ver = fp.stat().st_mtime_ns // 1_000_000
                    slots[slot] = f"/api/avatars/{avatar_key}/sprites/{fp.name}?v={ver}"
                    if slot == "normal" or not sprite_has_alpha:
                        sprite_has_alpha = fp.suffix.lower() in (".png", ".webp", ".gif")
                    break

    sprite_url = slots.get("normal") or (next(iter(slots.values())) if slots else None)

    cands_count = 0
    cand_index = 0
    cpath = _candidates_path(avatars_dir, avatar_key)
    if cpath.is_file():
        try:
            cdata = json.loads(cpath.read_text(encoding="utf-8"))
            cands_count = len(cdata.get("candidates") or [])
            cand_index = int(cdata.get("active_index", 0))
        except Exception:
            pass

    return {
        "key": avatar_key,
        "sprite_url": sprite_url,
        "main_url": sprite_url,
        "avatar_url": avatar_url,
        "has_dedicated_sprite": bool(slots),
        "has_alpha": sprite_has_alpha,
        "slots": slots,
        "available_emotions": sorted(slots.keys()),
        "candidates_count": cands_count,
        "active_candidate_index": cand_index,
    }


def _save_main_avatar_bytes(avatars_dir: Path, avatar_key: str, raw: bytes, fallback_ext: str = ".png") -> Path:
    avatars_dir.mkdir(parents=True, exist_ok=True)
    ext = detect_ext_from_bytes(raw, fallback=fallback_ext)
    for old_ext in (".png", ".webp", ".jpg", ".gif"):
        try:
            op = safe_id_path(avatars_dir, avatar_key, old_ext)
            if op.exists() and old_ext != ext:
                op.unlink()
        except OSError:
            pass
    dest = safe_id_path(avatars_dir, avatar_key, ext)
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, dest)
    return dest


def _save_sprite_slot_bytes(
    avatars_dir: Path,
    avatar_key: str,
    slot: str,
    raw: bytes,
    fallback_ext: str = ".png",
) -> Path:
    sdir = _sprites_dir(avatars_dir, avatar_key)
    sdir.mkdir(parents=True, exist_ok=True)
    ext = detect_ext_from_bytes(raw, fallback=fallback_ext)
    for old_ext in (".png", ".webp", ".gif", ".jpg"):
        op = sdir / f"{slot}{old_ext}"
        if op.exists() and old_ext != ext:
            try:
                op.unlink()
            except OSError:
                pass
    dest = sdir / f"{slot}{ext}"
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, dest)
    return dest


def import_sprite_files(
    avatars_dir: Path,
    avatar_key: str,
    files: list[tuple[str, bytes]],
) -> dict[str, Any]:
    """Import loose sprite images (PNG/WEBP/JPG/GIF) into 8 canonical emotion slots (never overwrites avatar)."""
    sdir = _sprites_dir(avatars_dir, avatar_key)
    sdir.mkdir(parents=True, exist_ok=True)
    imported: dict[str, str] = {}

    for fname, raw in files:
        if not raw or len(raw) < 32 or len(raw) > MAX_REMOTE_IMAGE_BYTES:
            continue
        p = Path(fname)
        if p.suffix.lower() not in ALLOWED_IMAGE_EXTS:
            continue
        slot = match_emotion_slot(p.stem)
        dest = _save_sprite_slot_bytes(avatars_dir, avatar_key, slot, raw, fallback_ext=p.suffix.lower())
        imported[slot] = f"/api/avatars/{avatar_key}/sprites/{dest.name}"

    info = list_character_sprites(avatars_dir, avatar_key)
    info["imported_count"] = len(imported)
    info["imported_slots"] = sorted(imported.keys())
    return info


MAX_SPRITE_ZIP_SINGLE_BYTES = 20 * 1024 * 1024
MAX_SPRITE_ZIP_TOTAL_BYTES = 150 * 1024 * 1024
MAX_SPRITE_ZIP_FILES = 500
SPRITE_ZIP_CHUNK_BYTES = 64 * 1024


def import_sprite_pack_zip(
    avatars_dir: Path,
    avatar_key: str,
    zip_bytes: bytes,
) -> dict[str, Any]:
    """Import LingChat / SillyTavern sprite pack .zip into 8 canonical emotion slots."""
    if not zip_bytes:
        raise ValueError("立绘压缩包为空。")
    if len(zip_bytes) > MAX_SPRITE_ZIP_TOTAL_BYTES:
        raise ValueError("立绘压缩包超过 150 MB 安全上限。")

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"立绘压缩包无效: {exc}") from exc

    files: list[tuple[str, bytes]] = []
    total_extracted = 0
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_SPRITE_ZIP_FILES:
            raise ValueError("立绘压缩包内文件数量超过 500 个安全上限。")

        for info in infos:
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError(f"立绘压缩包包含非法的符号链接条目: {info.filename}")
            raw_name = str(info.filename or "").replace("\\", "/")
            parts = [p for p in raw_name.split("/") if p]
            if not raw_name or raw_name.startswith("/") or "\x00" in raw_name or any(p == ".." or ":" in p for p in parts):
                raise ValueError(f"立绘压缩包包含非法的路径穿越条目: {info.filename}")
            if info.is_dir():
                continue
            name = Path(raw_name).name
            if not name or name.startswith(".") or "__MACOSX" in parts:
                continue
            if Path(name).suffix.lower() not in ALLOWED_IMAGE_EXTS:
                continue
            if info.file_size > MAX_SPRITE_ZIP_SINGLE_BYTES:
                raise ValueError(f"立绘压缩包内单文件体积超过 20 MB 安全上限: {name}")

            chunks: list[bytes] = []
            entry_bytes = 0
            with zf.open(info, "r") as src:
                while True:
                    chunk = src.read(SPRITE_ZIP_CHUNK_BYTES)
                    if not chunk:
                        break
                    entry_bytes += len(chunk)
                    total_extracted += len(chunk)
                    if entry_bytes > MAX_SPRITE_ZIP_SINGLE_BYTES:
                        raise ValueError(f"立绘压缩包内单文件体积超过 20 MB 安全上限: {name}")
                    if total_extracted > MAX_SPRITE_ZIP_TOTAL_BYTES:
                        raise ValueError("立绘压缩包解压总大小超过 150 MB 安全上限。")
                    chunks.append(chunk)
            files.append((name, b"".join(chunks)))
    if not files:
        raise ValueError("压缩包内未找到 PNG/WEBP/JPG/GIF 立绘图片。")
    return import_sprite_files(avatars_dir, avatar_key, files)


def _open_url(req: urllib.request.Request, timeout: float):
    # urllib.request.urlopen uses default opener with ProxyHandler (honors Windows/env proxy & unittest mocks)
    return urllib.request.urlopen(req, timeout=timeout)


def _http_get_json(url: str, timeout: float = 6.0, data: bytes | None = None, headers: dict[str, str] | None = None) -> Any:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    with _open_url(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _referer_for_image_url(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if any(h in host for h in ("baidu.com", "bdimg.com", "bcebos.com")):
        return "https://image.baidu.com/"
    if any(h in host for h in ("bing.com", "bing.net", "mm.bing.net")):
        return "https://cn.bing.com/"
    if "prts.wiki" in host:
        return "https://prts.wiki/"
    if "biligame.com" in host or "hdslb.com" in host:
        return "https://wiki.biligame.com/"
    if "duitang.com" in host:
        return "https://www.duitang.com/"
    if "pximg.net" in host:
        return "https://www.pixiv.net/"
    if "zerochan.net" in host:
        return "https://www.zerochan.net/"
    return ""


def _http_download_image(url: str, timeout: float = 8.0) -> tuple[bytes, str]:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "image/*,*/*", "Accept-Language": "zh-CN,zh;q=0.9"}
    ref = _referer_for_image_url(url)
    if ref:
        hdrs["Referer"] = ref
    req = urllib.request.Request(url, headers=hdrs)
    with _open_url(req, timeout=timeout) as resp:
        data = resp.read(MAX_REMOTE_IMAGE_BYTES + 1)
    if len(data) < 64 or len(data) > MAX_REMOTE_IMAGE_BYTES:
        raise ValueError("远程图片体积异常")
    ext = detect_ext_from_bytes(data, fallback=Path(urllib.parse.urlparse(url).path).suffix or ".png")
    # Confirm valid image magic header (reject HTML pages)
    if not (
        data.startswith(b"\x89PNG\r\n\x1a\n")
        or data[:3] == b"\xff\xd8\xff"
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or data[:6] in (b"GIF87a", b"GIF89a")
    ):
        raise ValueError("远程响应不是有效图片")
    return data, ext


def search_bangumi_character_images(name: str, limit: int = 3, timeout: float = 6.0) -> list[dict[str, str]]:
    """Query keyless Bangumi v0 character search API for official ACG character portraits."""
    q = str(name or "").strip()
    if not q or not _source_available("bangumi"):
        return []
    body = json.dumps({"keyword": q, "limit": max(3, limit)}).encode("utf-8")
    try:
        res = _http_get_json(
            "https://api.bgm.tv/v0/search/characters",
            timeout=min(timeout, 3.0),
            data=body,
            headers={"Content-Type": "application/json"},
        )
    except Exception:
        _mark_source_failed("bangumi")
        return []

    out: list[dict[str, str]] = []
    for item in (res.get("data") or []):
        if not isinstance(item, dict):
            continue
        imgs = item.get("images") or {}
        url = str(imgs.get("large") or imgs.get("medium") or imgs.get("grid") or "").strip()
        if url.startswith("//"):
            url = "https:" + url
        if url:
            out.append({"url": url, "source": "bangumi", "title": str(item.get("name") or q)})
        if len(out) >= limit:
            break
    return out


def search_mediawiki_character_images(name: str, limit: int = 2, timeout: float = 6.0) -> list[dict[str, str]]:
    """Query keyless MediaWiki pageimages APIs (PRTS first, Moegirl fallback)."""
    q = str(name or "").strip()
    if not q:
        return []
    endpoints = (
        ("prts", "https://prts.wiki/api.php"),
        ("moegirl_uk", "https://moegirl.uk/api.php"),
        ("moegirl_icu", "https://moegirl.icu/api.php"),
    )
    out: list[dict[str, str]] = []
    for src_name, base in endpoints:
        if not _source_available(src_name):
            continue
        params = urllib.parse.urlencode(
            {
                "action": "query",
                "titles": q,
                "prop": "pageimages",
                "pithumbsize": "800",
                "piprop": "thumbnail|original",
                "redirects": "1",
                "format": "json",
            }
        )
        try:
            res = _http_get_json(f"{base}?{params}", timeout=min(timeout, 3.0))
            pages = ((res.get("query") or {}).get("pages") or {})
            for pdata in pages.values():
                if not isinstance(pdata, dict):
                    continue
                url = str(
                    ((pdata.get("thumbnail") or {}).get("source"))
                    or ((pdata.get("original") or {}).get("source"))
                    or ""
                ).strip()
                if url:
                    out.append({"url": url, "source": src_name, "title": str(pdata.get("title") or q)})
                    if len(out) >= limit:
                        return out
        except Exception:
            _mark_source_failed(src_name)
            continue
    return out


def _lookup_acg_booru_tag(name: str) -> str:
    raw = str(name or "").strip()
    if not raw:
        return ""
    ip_hint, stripped = parse_acg_query(raw)
    candidates = [raw, _clean_character_query_name(raw), stripped, _clean_character_query_name(stripped)]
    for q in candidates:
        if not q:
            continue
        if q in _ACG_BOORU_TAGS:
            # Avoid matching generic "博士" as Arknights Doctor if user explicitly asked for Genshin ("ys")
            if q == "博士" and ip_hint and ip_hint != "arknights":
                continue
            return _ACG_BOORU_TAGS[q]
    for q in candidates:
        if not q:
            continue
        for k, tag in _ACG_BOORU_TAGS.items():
            if len(k) >= 2 and k in q:
                if k == "博士" and ip_hint and ip_hint != "arknights":
                    continue
                return tag
    return ""


def _score_booru_post(item: dict[str, Any], *, landscape_only: bool, for_sprite: bool) -> float:
    w = int(item.get("width") or 0)
    h = int(item.get("height") or 0)
    tags_str = str(item.get("tags") or "").lower()
    url = str(item.get("sample_url") or item.get("file_url") or item.get("image") or "").lower()
    score = 0.0
    if for_sprite:
        if "transparent_background" in tags_str or url.endswith(".png"):
            score += 45.0
        if "white_background" in tags_str:
            score += 32.0
        if "simple_background" in tags_str:
            score += 22.0
        if "standing" in tags_str or "upper_body" in tags_str or "portrait" in tags_str:
            score += 15.0
        if "looking_at_viewer" in tags_str:
            score += 10.0
        if "solo" in tags_str:
            score += 10.0
        if any(bad in tags_str for bad in ("2girls", "2boys", "multiple_girls", "comic", "4koma", "monochrome", "sketch", "chibi", "sd")):
            score -= 40.0
        if w > 0 and h > 0:
            ratio = h / max(w, 1)
            if 1.05 <= ratio <= 2.3:
                score += 18.0
            elif ratio < 0.75:
                score -= 22.0
    elif landscape_only:
        if "scenery" in tags_str or "background" in tags_str:
            score += 25.0
        if "no_humans" in tags_str:
            score += 25.0
        if any(bad in tags_str for bad in ("1girl", "1boy", "2girls", "comic", "4koma", "text", "monochrome")):
            score -= 60.0
        if w > 0 and h > 0:
            ratio = w / max(h, 1)
            if ratio >= 1.35:
                score += 28.0
            elif ratio >= 1.1:
                score += 14.0
            else:
                score -= 30.0
        if w >= 1200:
            score += 8.0
    return score


def _query_safebooru_once(
    clean_tags: list[str],
    limit: int,
    landscape_only: bool,
    timeout: float,
    for_sprite: bool = False,
    pid: int = 0,
) -> list[dict[str, str]]:
    query_str = " ".join(clean_tags[:7])
    params = urllib.parse.urlencode(
        {
            "page": "dapi",
            "s": "post",
            "q": "index",
            "json": "1",
            "pid": str(max(0, int(pid))),
            "limit": str(max(24, limit * 4)),
            "tags": query_str,
        }
    )
    try:
        res = _http_get_json(f"https://safebooru.org/index.php?{params}", timeout=timeout)
    except Exception:
        return []
    if not isinstance(res, list):
        return []

    scored: list[tuple[float, dict[str, str], bool]] = []
    for item in res:
        if not isinstance(item, dict):
            continue
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        # Prefer original PNG for transparent sprites (sample_url converts PNG alpha to JPG!)
        orig_url = str(item.get("file_url") or "").strip()
        if not orig_url and item.get("directory") and item.get("image"):
            orig_url = f"https://safebooru.org/images/{item['directory']}/{item['image']}"
        samp_url = str(item.get("sample_url") or "").strip()
        tags_str = str(item.get("tags") or "").lower()
        if for_sprite and ("transparent_background" in tags_str or orig_url.lower().endswith(".png")) and orig_url:
            url = orig_url
        else:
            url = samp_url or orig_url
        if url.startswith("//"):
            url = "https:" + url
        if not url:
            continue
        sc = _score_booru_post(item, landscape_only=landscape_only, for_sprite=for_sprite)
        entry = {
            "url": url,
            "source": "safebooru",
            "tags": query_str,
            "transparent": "transparent_background" in tags_str or url.lower().endswith(".png"),
        }
        is_strict = True
        if landscape_only and w > 0 and h > 0 and w < h:
            is_strict = False
        scored.append((sc, entry, is_strict))

    scored.sort(key=lambda x: x[0], reverse=True)
    strict_out = [e for _sc, e, ok in scored if ok][:limit]
    if strict_out:
        return strict_out
    return [e for _sc, e, _ok in scored][:limit]


def search_safebooru_images(
    tags: list[str],
    limit: int = 3,
    landscape_only: bool = False,
    timeout: float = 6.0,
    for_sprite: bool = False,
    pid: int = 0,
) -> list[dict[str, str]]:
    """Query keyless Safebooru JSON API with general-rating safety filter, pagination & progressive tag relaxation."""
    base = [re.sub(r"[^a-zA-Z0-9_:\-()'.]", "", t) for t in tags if t]
    if "rating:general" not in base:
        base.insert(0, "rating:general")

    pos_tags = [t for t in base if not t.startswith("-")]
    neg_tags = [t for t in base if t.startswith("-")]

    attempts: list[list[str]] = [pos_tags[:5] + neg_tags[:2]]
    if len(pos_tags) > 4:
        attempts.append(pos_tags[:4] + neg_tags[:2])
    if len(pos_tags) > 3:
        attempts.append(pos_tags[:3] + neg_tags[:1])
    if len(pos_tags) > 2:
        attempts.append(pos_tags[:2])

    collected: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for attempt in attempts:
        hits = _query_safebooru_once(
            attempt,
            limit=limit,
            landscape_only=landscape_only,
            timeout=timeout,
            for_sprite=for_sprite,
            pid=pid,
        )
        for h in hits:
            if h["url"] not in seen_urls:
                seen_urls.add(h["url"])
                collected.append(h)
        if len(collected) >= limit:
            return collected[:limit]
    return collected[:limit]


def _clean_character_query_name(name: str) -> str:
    s = re.sub(r"[🌏🌍🗺️✨📜🎭【】\[\]()（）·].*$", "", str(name or "").strip()).strip()
    return s or str(name or "").strip()


def _gather_character_candidates(
    name: str,
    description: str = "",
    personality: str = "",
    role: str = "",
    *,
    for_sprite: bool = True,
    timeout: float = 6.0,
) -> list[dict[str, str]]:
    q_name = _clean_character_query_name(name)
    candidates: list[dict[str, str]] = []

    # 1) High-precision ACG booru tag search FIRST when character is a known ACG character
    acg_tag = _lookup_acg_booru_tag(name)
    if acg_tag:
        if for_sprite:
            candidates.extend(search_safebooru_images([acg_tag, "solo", "transparent_background"], limit=3, timeout=timeout, for_sprite=True))
            if len(candidates) < 4:
                candidates.extend(search_safebooru_images([acg_tag, "solo", "white_background"], limit=3, timeout=timeout, for_sprite=True))
            if len(candidates) < 4:
                candidates.extend(search_safebooru_images([acg_tag, "solo", "simple_background"], limit=3, timeout=timeout, for_sprite=True))
        else:
            candidates.extend(search_safebooru_images([acg_tag, "solo", "upper_body"], limit=4, timeout=timeout, for_sprite=True))
            if len(candidates) < 4:
                candidates.extend(search_safebooru_images([acg_tag, "solo"], limit=3, timeout=timeout, for_sprite=True))

    # 2) Bangumi / MediaWiki official portraits (respects failure cooldown so never stalls)
    if q_name and len(q_name) <= 18 and len(candidates) < 3:
        candidates.extend(search_bangumi_character_images(q_name, limit=2, timeout=timeout))
        if len(candidates) < 2:
            candidates.extend(search_mediawiki_character_images(q_name, limit=2, timeout=timeout))

    # 3) Clean visual-tag search for OC / novel characters (preferring transparent/white/simple BG sprites!)
    if len(candidates) < 5:
        vtags = extract_visual_tags(name=q_name, description=description, personality=personality, role=role)
        if for_sprite:
            bg_tiers = (
                ["transparent_background", "-2girls"],
                ["white_background", "-2girls"],
                ["simple_background", "-2girls"],
            )
            for bg_extra in bg_tiers:
                if len(candidates) >= 5:
                    break
                candidates.extend(
                    search_safebooru_images(vtags[:4] + bg_extra, limit=3, landscape_only=False, timeout=timeout, for_sprite=True)
                )
        else:
            candidates.extend(
                search_safebooru_images(vtags[:4] + ["upper_body", "-2girls"], limit=4, landscape_only=False, timeout=timeout, for_sprite=True)
            )
            if len(candidates) < 4:
                candidates.extend(search_safebooru_images(vtags[:3], limit=3, landscape_only=False, timeout=timeout, for_sprite=True))

    dedup: list[dict[str, str]] = []
    seen: set[str] = set()
    for c in candidates:
        u = c.get("url", "")
        if u and u not in seen:
            seen.add(u)
            dedup.append(c)
        if len(dedup) >= 6:
            break
    return dedup


def auto_fetch_character_sprite(
    store: TavernStore,
    avatar_key: str,
    name: str,
    description: str = "",
    personality: str = "",
    role: str = "",
    force: bool = False,
    pick_index: int = 0,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Auto-fetch clean Galgame standing sprite into `sprites/normal.*` (NEVER overwrites square avatar)."""
    avatars_dir = store.avatars_dir
    if not force:
        existing = _find_sprite_normal_file(avatars_dir, avatar_key)
        if existing:
            info = list_character_sprites(avatars_dir, avatar_key)
            return {"ok": True, "cached": True, "source": "local", **info}

    # Prefer user-configured multi-source engine (PRTS / BiliGame / Bangumi / Moegirl / Konachan / Yandere / Safebooru)
    dedup: list[dict[str, str]] = []
    try:
        from .image_sources import search_media_candidates
        multi = search_media_candidates(
            store,
            kind="sprite",
            query=name,
            name=name,
            description=description,
            personality=personality,
            role=role,
            limit=8,
            timeout=timeout,
        )
        for c in (multi.get("candidates") or []):
            if c.get("url"):
                dedup.append({
                    "url": str(c["url"]),
                    "source": str(c.get("source_id") or c.get("source_name") or "online"),
                    "title": str(c.get("title") or name),
                })
    except Exception:
        pass
    if not dedup:
        dedup = _gather_character_candidates(
            name=name,
            description=description,
            personality=personality,
            role=role,
            for_sprite=True,
            timeout=timeout,
        )
    if not dedup:
        return {"ok": False, "error": f"未能为「{name}」搜寻到干净的匹配立绘（可检查网络或点「📦 立绘包」导入本地图）"}

    idx = pick_index % len(dedup)
    last_err = ""
    for offset in range(len(dedup)):
        cur_i = (idx + offset) % len(dedup)
        cand = dedup[cur_i]
        try:
            raw, ext = _http_download_image(cand["url"], timeout=timeout + 2.0)
            _save_sprite_slot_bytes(avatars_dir, avatar_key, "normal", raw, fallback_ext=ext)
            cpath = _candidates_path(avatars_dir, avatar_key)
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cpath.write_text(
                json.dumps({"name": name, "active_index": cur_i, "candidates": dedup}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            info = list_character_sprites(avatars_dir, avatar_key)
            return {
                "ok": True,
                "cached": False,
                "source": cand.get("source", "online"),
                "chosen_url": cand["url"],
                **info,
            }
        except Exception as exc:
            last_err = str(exc)
            continue

    return {"ok": False, "error": f"候选立绘下载失败: {last_err}"}


def cycle_character_sprite(
    store: TavernStore,
    avatar_key: str,
    name: str = "",
    description: str = "",
    personality: str = "",
    role: str = "",
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Cycle to the next cached sprite candidate in `sprites/normal.*` without touching avatar."""
    cpath = _candidates_path(store.avatars_dir, avatar_key)
    if cpath.is_file():
        try:
            cdata = json.loads(cpath.read_text(encoding="utf-8"))
            cands = list(cdata.get("candidates") or [])
            if len(cands) > 1:
                next_idx = (int(cdata.get("active_index", 0)) + 1) % len(cands)
                cand = cands[next_idx]
                raw, ext = _http_download_image(cand["url"], timeout=timeout + 2.0)
                _save_sprite_slot_bytes(store.avatars_dir, avatar_key, "normal", raw, fallback_ext=ext)
                cdata["active_index"] = next_idx
                cpath.write_text(json.dumps(cdata, ensure_ascii=False, indent=2), encoding="utf-8")
                info = list_character_sprites(store.avatars_dir, avatar_key)
                return {"ok": True, "source": cand.get("source", "candidate"), **info}
        except Exception:
            pass
    return auto_fetch_character_sprite(
        store,
        avatar_key=avatar_key,
        name=name or avatar_key,
        description=description,
        personality=personality,
        role=role,
        force=True,
        pick_index=1,
        timeout=timeout,
    )


def auto_fetch_character_avatar(
    store: TavernStore,
    avatar_key: str,
    name: str,
    description: str = "",
    personality: str = "",
    role: str = "",
    pick_index: int = 0,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Auto-fetch a square portrait avatar into `data/avatars/<key>.*` (NEVER touches `sprites/`)."""
    avatars_dir = store.avatars_dir
    dedup: list[dict[str, str]] = []
    try:
        from .image_sources import search_media_candidates
        multi = search_media_candidates(
            store,
            kind="avatar",
            query=name,
            name=name,
            description=description,
            personality=personality,
            role=role,
            limit=8,
            timeout=timeout,
        )
        for c in (multi.get("candidates") or []):
            if c.get("url"):
                dedup.append({
                    "url": str(c["url"]),
                    "source": str(c.get("source_id") or c.get("source_name") or "online"),
                    "title": str(c.get("title") or name),
                })
    except Exception:
        pass
    if not dedup:
        dedup = _gather_character_candidates(
            name=name,
            description=description,
            personality=personality,
            role=role,
            for_sprite=False,
            timeout=timeout,
        )
    if not dedup:
        return {"ok": False, "error": f"未能为「{name}」搜寻到可用头像"}

    idx = pick_index % len(dedup)
    last_err = ""
    for offset in range(len(dedup)):
        cur_i = (idx + offset) % len(dedup)
        cand = dedup[cur_i]
        try:
            raw, ext = _http_download_image(cand["url"], timeout=timeout + 2.0)
            dest = _save_main_avatar_bytes(avatars_dir, avatar_key, raw, fallback_ext=ext)
            cpath = _avatar_candidates_path(avatars_dir, avatar_key)
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cpath.write_text(
                json.dumps({"name": name, "active_index": cur_i, "candidates": dedup}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            ver = dest.stat().st_mtime_ns // 1_000_000
            return {
                "ok": True,
                "source": cand.get("source", "online"),
                "avatar_url": f"/api/avatars/{dest.name}?v={ver}",
                "candidates_count": len(dedup),
                "active_index": cur_i,
            }
        except Exception as exc:
            last_err = str(exc)
            continue

    return {"ok": False, "error": f"候选头像下载失败: {last_err}"}


def cycle_character_avatar(
    store: TavernStore,
    avatar_key: str,
    name: str = "",
    description: str = "",
    personality: str = "",
    role: str = "",
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Cycle to the next cached avatar candidate in `data/avatars/<key>.*`."""
    cpath = _avatar_candidates_path(store.avatars_dir, avatar_key)
    if cpath.is_file():
        try:
            cdata = json.loads(cpath.read_text(encoding="utf-8"))
            cands = list(cdata.get("candidates") or [])
            if len(cands) > 1:
                next_idx = (int(cdata.get("active_index", 0)) + 1) % len(cands)
                cand = cands[next_idx]
                raw, ext = _http_download_image(cand["url"], timeout=timeout + 2.0)
                dest = _save_main_avatar_bytes(store.avatars_dir, avatar_key, raw, fallback_ext=ext)
                cdata["active_index"] = next_idx
                cpath.write_text(json.dumps(cdata, ensure_ascii=False, indent=2), encoding="utf-8")
                ver = dest.stat().st_mtime_ns // 1_000_000
                return {
                    "ok": True,
                    "source": cand.get("source", "candidate"),
                    "avatar_url": f"/api/avatars/{dest.name}?v={ver}",
                    "candidates_count": len(cands),
                    "active_index": next_idx,
                }
        except Exception:
            pass
    return auto_fetch_character_avatar(
        store,
        avatar_key=avatar_key,
        name=name or avatar_key,
        description=description,
        personality=personality,
        role=role,
        pick_index=1,
        timeout=timeout,
    )


def scenes_dir_for(store: TavernStore) -> Path:
    d = store.root / "data" / "backgrounds" / "scenes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _scene_slug(location: str) -> str:
    clean = re.sub(r"\s+", "_", str(location or "").strip())
    h = hashlib.sha1(clean.encode("utf-8", errors="ignore")).hexdigest()[:8]
    base = slugify(clean)[:28] if clean else "scene"
    return f"{base}_{h}"


def find_local_scene_file(scenes_dir: Path, location: str) -> Path | None:
    if not scenes_dir.is_dir() or not location:
        return None
    slug = _scene_slug(location)
    for ext in (".webp", ".jpg", ".png", ".gif"):
        exact = scenes_dir / f"{slug}{ext}"
        if exact.is_file():
            return exact
    # Fuzzy keyword match against user-named local scene files
    loc_low = location.strip().lower()
    for p in sorted(scenes_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in ALLOWED_IMAGE_EXTS:
            stem = p.stem.lower()
            if stem and (stem in loc_low or loc_low in stem):
                return p
    return None


def save_custom_scene_bg(store: TavernStore, location: str, raw: bytes, fallback_ext: str = ".jpg") -> dict[str, Any]:
    """Save a user-uploaded custom scene background image for `location`."""
    loc = str(location or "").strip() or "default_scene"
    if not raw or len(raw) < 64 or len(raw) > MAX_REMOTE_IMAGE_BYTES:
        raise ValueError("场景图片体积无效")
    ext = detect_ext_from_bytes(raw, fallback=fallback_ext)
    sdir = scenes_dir_for(store)
    slug = _scene_slug(loc)
    for old_ext in (".webp", ".jpg", ".png", ".gif"):
        op = sdir / f"{slug}{old_ext}"
        if op.exists() and old_ext != ext:
            try:
                op.unlink()
            except OSError:
                pass
    dest = sdir / f"{slug}{ext}"
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, dest)
    ver = dest.stat().st_mtime_ns // 1_000_000
    return {
        "ok": True,
        "url": f"/api/scenes/{urllib.parse.quote(dest.name)}?v={ver}",
        "source": "custom",
        "location": loc,
        "category": classify_scene_category(loc),
    }


def find_or_fetch_scene_bg(
    store: TavernStore,
    location: str,
    time_str: str = "",
    allow_online: bool = True,
    force: bool = False,
    pick_index: int = 0,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Resolve scene background for `state.location` (local cache -> keyless scenery API -> procedural)."""
    loc = str(location or "").strip()
    category = classify_scene_category(loc)
    tags = extract_scene_tags(loc, time_str=time_str)
    sdir = scenes_dir_for(store)

    if loc and not force:
        local = find_local_scene_file(sdir, loc)
        if local:
            ver = local.stat().st_mtime_ns // 1_000_000
            return {
                "ok": True,
                "url": f"/api/scenes/{urllib.parse.quote(local.name)}?v={ver}",
                "source": "local",
                "location": loc,
                "category": category,
                "tags": tags,
            }

    if loc and allow_online:
        want = max(6, int(pick_index or 0) + 3)
        cands: list[dict[str, Any]] = []
        try:
            from .image_sources import search_media_candidates
            multi_sc = search_media_candidates(
                store,
                kind="scene",
                query=loc,
                location=loc,
                time_str=time_str,
                limit=max(8, want),
                timeout=timeout,
            )
            cands = list(multi_sc.get("candidates") or [])
        except Exception:
            cands = []
        if not cands:
            scene_query = list(tags) + ["-1girl", "-1boy"]
            cands = search_safebooru_images(scene_query, limit=want, landscape_only=True, timeout=timeout)
        if cands:
            start_i = int(pick_index or 0) % len(cands)
            slug = _scene_slug(loc)
            for offset in range(len(cands)):
                cand = cands[(start_i + offset) % len(cands)]
                try:
                    raw, ext = _http_download_image(cand["url"], timeout=timeout + 2.0)
                    for old_ext in (".webp", ".jpg", ".png", ".gif"):
                        op = sdir / f"{slug}{old_ext}"
                        if op.exists() and old_ext != ext:
                            try:
                                op.unlink()
                            except OSError:
                                pass
                    dest = sdir / f"{slug}{ext}"
                    tmp = dest.with_name(f".{dest.name}.tmp")
                    tmp.write_bytes(raw)
                    os.replace(tmp, dest)
                    ver = dest.stat().st_mtime_ns // 1_000_000
                    return {
                        "ok": True,
                        "url": f"/api/scenes/{urllib.parse.quote(dest.name)}?v={ver}",
                        "source": "online",
                        "location": loc,
                        "category": category,
                        "tags": tags,
                        "candidate_index": (start_i + offset) % len(cands),
                        "candidates_count": len(cands),
                    }
                except Exception:
                    continue

    return {
        "ok": True,
        "url": None,
        "source": "procedural",
        "location": loc,
        "category": category,
        "tags": tags,
    }


def auto_populate_visuals(
    store: TavernStore,
    session_id: str | None = None,
    allow_online: bool = True,
    max_entities: int = 8,
    max_scenes: int = 4,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """One-click parallel visual populator for active session's missing character/NPC sprites and key locations."""
    from .avatar_gen import entity_avatar_key

    s = store.get_session(session_id=session_id)
    char = store.get_character(s["character_id"])
    is_world_card = "世界卡" in (char.get("tags") or [])
    filled_chars: list[dict[str, Any]] = []
    skipped_chars: list[str] = []
    failed_chars: list[str] = []

    char_tasks: list[dict[str, str]] = []

    # 1. Primary character card (skip world cards - they represent GM/world, not an onstage character)
    cid = str(s["character_id"])
    if is_world_card:
        skipped_chars.append(f"{char.get('name', cid)}(世界卡)")
    elif _find_sprite_normal_file(store.avatars_dir, cid):
        skipped_chars.append(char.get("name", cid))
    elif allow_online:
        char_tasks.append(
            {
                "avatar_key": cid,
                "name": str(char.get("name", cid)),
                "description": str(char.get("description", "")),
                "personality": str(char.get("personality", "")),
                "role": "",
            }
        )

    # 2. Codex entities (NPC / Companion / Offspring) missing avatars
    raw_ents = s.get("entities") or {}
    ents = list(raw_ents.values()) if isinstance(raw_ents, dict) else list(raw_ents)
    for ent in ents:
        if not isinstance(ent, dict) or len(char_tasks) >= max_entities + 1:
            continue
        eid = str(ent.get("id") or "")
        ename = str(ent.get("name") or eid).strip()
        if not eid or not ename:
            continue
        akey = entity_avatar_key(s["id"], eid)
        if _find_sprite_normal_file(store.avatars_dir, akey):
            skipped_chars.append(ename)
            continue
        if not allow_online:
            continue
        char_tasks.append(
            {
                "avatar_key": akey,
                "name": ename,
                "description": str(ent.get("summary") or ent.get("appearance") or ""),
                "personality": str(ent.get("attitude") or ""),
                "role": str(ent.get("role") or ""),
            }
        )

    # 3. Current location + scenario act locations
    head = store.current_head(s)
    st = head.get("state") or {}
    locs: list[str] = []
    if st.get("location"):
        locs.append(str(st["location"]).strip())
    if s.get("scenario_id"):
        try:
            sc = store.get_scenario(s["scenario_id"])
            for act in (sc.get("acts") or []):
                aloc = str(act.get("location") or "").strip()
                if aloc and aloc not in locs:
                    locs.append(aloc)
        except Exception:
            pass
    scene_locs = locs[:max_scenes]

    def _run_char(task: dict[str, str]) -> tuple[str, dict[str, Any]]:
        r = auto_fetch_character_sprite(
            store,
            avatar_key=task["avatar_key"],
            name=task["name"],
            description=task["description"],
            personality=task["personality"],
            role=task["role"],
            timeout=timeout,
        )
        return task["name"], r

    def _run_scene(loc: str) -> dict[str, Any]:
        sr = find_or_fetch_scene_bg(store, loc, time_str=str(st.get("time") or ""), allow_online=allow_online, timeout=timeout)
        return {"location": loc, "source": sr.get("source"), "url": sr.get("url"), "category": sr.get("category")}

    filled_scenes: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        cfuts = [pool.submit(_run_char, t) for t in char_tasks]
        sfuts = [pool.submit(_run_scene, l) for l in scene_locs]
        for fut in cfuts:
            try:
                cname, res = fut.result()
                if res.get("ok"):
                    filled_chars.append({"name": cname, "source": res.get("source"), "url": res.get("main_url")})
                else:
                    failed_chars.append(cname)
            except Exception:
                pass
        for fut in sfuts:
            try:
                filled_scenes.append(fut.result())
            except Exception:
                pass

    return {
        "ok": True,
        "session_id": s["id"],
        "filled_characters": filled_chars,
        "skipped_existing": skipped_chars,
        "failed_characters": failed_chars,
        "scenes": filled_scenes,
    }
