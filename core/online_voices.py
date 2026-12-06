"""Online On-Demand Dual Voice Libraries with Auto-Caching (BA Female + Arknights Male).

100% pure Python 3.10+ stdlib.
- Female Library: Blue Archive (BA) full-series via open-source SchaleDB index (283 students)
  + R2 audio CDN (`https://r2.schaledb.com/voice/<clip>`).
- Male Library: Arknights (明日方舟) 39 live-verified male operators via PRTS Torappu CDN
  (`https://torappu.prts.wiki/assets/audio/{voice|voice_cn}/<char_id>/<clip>`), supporting both JP and CN dubs!
- Scheme C Hybrid: Streams on demand and atomically caches every played MP3 locally under
  `data/sfx/online_cache/`, plus a one-click curated offline pre-download for both genders.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .session import TavernStore

USER_AGENT = "AGY-Tavern/0.4.0 (+https://github.com/qq836629074/AGY-Tavern)"
SCHALEDB_STUDENTS_URL = "https://schaledb.com/data/cn/students.min.json"
SCHALEDB_VOICE_URL = "https://schaledb.com/data/cn/voice.min.json"
SCHALEDB_AUDIO_BASE = "https://r2.schaledb.com/voice/"
PRTS_AUDIO_BASE_JP = "https://torappu.prts.wiki/assets/audio/voice/"
PRTS_AUDIO_BASE_CN = "https://torappu.prts.wiki/assets/audio/voice_cn/"

MAX_ONLINE_CLIP_BYTES = 2 * 1024 * 1024  # 2 MB safety cap per clip

# Standard PRTS Arknights voice clip numbers mapped to AGY-Tavern 8 moods
AK_MOOD_CLIPS: dict[str, tuple[str, ...]] = {
    "normal": ("cn_021.mp3", "cn_022.mp3", "cn_042.mp3"),
    "happy": ("cn_029.mp3", "cn_033.mp3"),
    "shy": ("cn_034.mp3", "cn_036.mp3"),
    "angry": ("cn_025.mp3", "cn_026.mp3"),
    "sad": ("cn_032.mp3", "cn_031.mp3"),
    "surprised": ("cn_034.mp3", "cn_021.mp3"),
    "smug": ("cn_029.mp3", "cn_030.mp3", "cn_027.mp3"),
    "serious": ("cn_023.mp3", "cn_024.mp3", "cn_020.mp3"),
}

# 39 live-verified Arknights male operators covering diverse male anime/RP voice archetypes
AK_MALE_OPERATORS: tuple[dict[str, Any], ...] = (
    {"id": "char_172_svrash", "slug": "silverash", "name": "银灰", "style": "沉稳冷峻·领袖", "archetype": "calm_m", "aliases": ("银灰", "silverash", "恩希欧迪斯")},
    {"id": "char_293_thorns", "slug": "thorns", "name": "棘刺", "style": "慵懒酷哥", "archetype": "calm_m", "aliases": ("棘刺", "thorns")},
    {"id": "char_250_phatom", "slug": "phantom", "name": "傀影", "style": "优雅忧郁·低沉", "archetype": "calm_m", "aliases": ("傀影", "phantom")},
    {"id": "char_4064_mlynar", "slug": "mlynar", "name": "玛恩纳", "style": "沧桑疲惫·大叔", "archetype": "calm_m", "aliases": ("玛恩纳", "mlynar", "叔叔")},
    {"id": "char_2024_chyue", "slug": "chongyue", "name": "重岳", "style": "豪迈武者·大哥", "archetype": "calm_m", "aliases": ("重岳", "chongyue")},
    {"id": "char_4133_logos", "slug": "logos", "name": "逻各斯", "style": "清冷优雅·学者", "archetype": "calm_m", "aliases": ("逻各斯", "logos")},
    {"id": "char_4145_ulpia", "slug": "ulpianus", "name": "乌尔比安", "style": "冷酷深沉·猎人", "archetype": "calm_m", "aliases": ("乌尔比安", "ulpianus")},
    {"id": "char_472_pasngr", "slug": "passenger", "name": "异客", "style": "神秘温和·腹黑", "archetype": "calm_m", "aliases": ("异客", "passenger")},
    {"id": "char_4042_lumen", "slug": "lumen", "name": "流明", "style": "温柔治愈·少年", "archetype": "youth_m", "aliases": ("流明", "lumen")},
    {"id": "char_4046_ebnhlz", "slug": "ebenholz", "name": "黑键", "style": "傲娇毒舌·贵公子", "archetype": "youth_m", "aliases": ("黑键", "ebenholz")},
    {"id": "char_206_gnosis", "slug": "gnosis", "name": "灵知", "style": "冷淡毒舌·学者", "archetype": "calm_m", "aliases": ("灵知", "gnosis")},
    {"id": "char_322_lmlee", "slug": "lee", "name": "老鲤", "style": "幽默洒脱·大叔", "archetype": "calm_m", "aliases": ("老鲤", "lee")},
    {"id": "char_4072_ironmn", "slug": "stainless", "name": "白铁", "style": "爽朗元气·少年", "archetype": "youth_m", "aliases": ("白铁", "stainless")},
    {"id": "char_1032_excu2", "slug": "executor", "name": "圣约送葬人", "style": "三无冷面·理性", "archetype": "calm_m", "aliases": ("送葬人", "圣约送葬人", "executor")},
    {"id": "char_4109_baslin", "slug": "bassline", "name": "止颂", "style": "温和稳重·青年", "archetype": "calm_m", "aliases": ("止颂", "bassline")},
    {"id": "char_4088_hodrer", "slug": "hoederer", "name": "赫德雷", "style": "沧桑硬汉·佣兵", "archetype": "calm_m", "aliases": ("赫德雷", "hoederer")},
    {"id": "char_198_blackd", "slug": "courier", "name": "讯使", "style": "阳光开朗·青年", "archetype": "youth_m", "aliases": ("讯使", "courier")},
    {"id": "char_283_midn", "slug": "midnight", "name": "月见夜", "style": "轻浮帅气·绅士", "archetype": "calm_m", "aliases": ("月见夜", "midnight")},
    {"id": "char_325_bison", "slug": "bison", "name": "拜松", "style": "认真青涩·少年", "archetype": "youth_m", "aliases": ("拜松", "bison")},
    {"id": "char_4017_puzzle", "slug": "puzzle", "name": "谜图", "style": "狡黠从容·情报官", "archetype": "calm_m", "aliases": ("谜图", "puzzle")},
    {"id": "char_4025_aprot2", "slug": "shalem", "name": "暮落", "style": "温柔低沉·绅士", "archetype": "calm_m", "aliases": ("暮落", "shalem")},
    {"id": "char_225_haak", "slug": "aak", "name": "阿", "style": "狂气戏谑·捣蛋鬼", "archetype": "youth_m", "aliases": ("阿", "aak")},
    {"id": "char_294_ayer", "slug": "ayerscarpe", "name": "断崖", "style": "叛逆酷少年", "archetype": "youth_m", "aliases": ("断崖", "ayerscarpe")},
    {"id": "char_4036_forcer", "slug": "enforcer", "name": "见行者", "style": "温和礼貌·青年", "archetype": "youth_m", "aliases": ("见行者", "enforcer")},
    {"id": "char_131_flameb", "slug": "flamebringer", "name": "炎客", "style": "狂野冷酷·剑客", "archetype": "calm_m", "aliases": ("炎客", "flamebringer")},
    {"id": "char_4114_harold", "slug": "harold", "name": "哈洛德", "style": "幽默绅士·老者", "archetype": "calm_m", "aliases": ("哈洛德", "harold")},
    {"id": "char_4151_tinman", "slug": "tinman", "name": "锡人", "style": "优雅磁性·绅士", "archetype": "calm_m", "aliases": ("锡人", "tinman")},
    {"id": "char_4011_lessng", "slug": "lessing", "name": "莱辛", "style": "寡言冷峻·少年", "archetype": "youth_m", "aliases": ("莱辛", "lessing")},
    {"id": "char_486_takila", "slug": "tequila", "name": "龙舌兰", "style": "阳光爽朗·大哥哥", "archetype": "youth_m", "aliases": ("龙舌兰", "tequila")},
    {"id": "char_373_lionhd", "slug": "leonhardt", "name": "莱恩哈特", "style": "俏皮毒舌·美少年", "archetype": "youth_m", "aliases": ("莱恩哈特", "leonhardt")},
    {"id": "char_272_strong", "slug": "jaye", "name": "孑", "style": "低血压酷大叔", "archetype": "calm_m", "aliases": ("孑", "jaye")},
    {"id": "char_188_helage", "slug": "hellagur", "name": "赫拉格", "style": "威严老将·长者", "archetype": "calm_m", "aliases": ("赫拉格", "hellagur")},
    {"id": "char_401_elysm", "slug": "elysium", "name": "极境", "style": "阳光话痨·帅哥", "archetype": "youth_m", "aliases": ("极境", "elysium")},
    {"id": "char_437_mizuki", "slug": "mizuki", "name": "水月", "style": "软萌治愈·美少年", "archetype": "youth_m", "aliases": ("水月", "mizuki")},
    {"id": "char_455_nothin", "slug": "nothing", "name": "乌有", "style": "油滑江湖·青年", "archetype": "calm_m", "aliases": ("乌有", "nothing")},
    {"id": "char_379_sesa", "slug": "sesa", "name": "慑砂", "style": "中二狂气·反派感", "archetype": "calm_m", "aliases": ("慑砂", "sesa")},
    {"id": "char_349_chiave", "slug": "chiave", "name": "贾维", "style": "热血搞笑·青年", "archetype": "youth_m", "aliases": ("贾维", "chiave")},
    {"id": "char_355_ethan", "slug": "ethan", "name": "伊桑", "style": "痞气乐观·少年", "archetype": "youth_m", "aliases": ("伊桑", "ethan")},
    {"id": "char_498_inside", "slug": "insider", "name": "隐现", "style": "慵懒随性·青年", "archetype": "youth_m", "aliases": ("隐现", "insider")},
)

AK_CURATED_IDS: tuple[str, ...] = (
    "char_172_svrash",   # 银灰 (冷峻领袖)
    "char_293_thorns",   # 棘刺 (慵懒酷哥)
    "char_250_phatom",   # 傀影 (优雅低沉)
    "char_4042_lumen",   # 流明 (温柔少年)
    "char_4046_ebnhlz",  # 黑键 (傲娇贵公子)
    "char_401_elysm",    # 极境 (阳光爽朗)
    "char_2024_chyue",   # 重岳 (豪迈大哥)
    "char_4133_logos",   # 逻各斯 (清冷学者)
    "char_322_lmlee",    # 老鲤 (幽默大叔)
    "char_225_haak",     # 阿 (狂气戏谑)
)

# 54 live-verified Arknights female operators (supports BOTH JP and CN dubbing via PRTS Torappu CDN!)
AK_FEMALE_OPERATORS: tuple[dict[str, Any], ...] = (
    {"id": "char_002_amiya", "slug": "amiya", "name": "阿米娅", "style": "温柔坚定·少女领袖", "archetype": "gentle_f", "aliases": ("阿米娅", "amiya")},
    {"id": "char_003_kalts", "slug": "kaltsit", "name": "凯尔希", "style": "清冷理性·御姐医生", "archetype": "cool_f", "aliases": ("凯尔希", "kaltsit")},
    {"id": "char_102_texas", "slug": "texas", "name": "德克萨斯", "style": "寡言冷酷·酷姐", "archetype": "cool_f", "aliases": ("德克萨斯", "texas")},
    {"id": "char_103_angel", "slug": "exusiai", "name": "能天使", "style": "元气开朗·阳光少女", "archetype": "sweet_f", "aliases": ("能天使", "exusiai")},
    {"id": "char_140_whitew", "slug": "lappland", "name": "拉普兰德", "style": "狂气挑衅·危险御姐", "archetype": "cool_f", "aliases": ("拉普兰德", "lappland")},
    {"id": "char_010_chen", "slug": "chen", "name": "陈", "style": "飒爽干练·女警官", "archetype": "cool_f", "aliases": ("陈", "陈晖洁", "chen")},
    {"id": "char_263_skadi", "slug": "skadi", "name": "斯卡蒂", "style": "空灵清冷·深海猎人", "archetype": "cool_f", "aliases": ("斯卡蒂", "skadi")},
    {"id": "char_311_mudrok", "slug": "mudrock", "name": "泥岩", "style": "柔和沉稳·温柔大姐姐", "archetype": "gentle_f", "aliases": ("泥岩", "mudrock")},
    {"id": "char_358_lisa", "slug": "suzuran", "name": "铃兰", "style": "软萌乖巧·治愈萝莉", "archetype": "sweet_f", "aliases": ("铃兰", "suzuran")},
    {"id": "char_147_shining", "slug": "shining", "name": "闪灵", "style": "优雅忧郁·圣女御姐", "archetype": "gentle_f", "aliases": ("闪灵", "shining")},
    {"id": "char_179_cgbird", "slug": "nightingale", "name": "夜莺", "style": "轻柔虚幻·病弱少女", "archetype": "gentle_f", "aliases": ("夜莺", "nightingale")},
    {"id": "char_148_nearl", "slug": "nearl", "name": "临光", "style": "光明磊落·骑士大姐", "archetype": "cool_f", "aliases": ("临光", "nearl")},
    {"id": "char_144_red", "slug": "projekt_red", "name": "红", "style": "三无软糯·暗杀少女", "archetype": "cool_f", "aliases": ("红", "红豆", "projekt_red")},
    {"id": "char_113_cqbw", "slug": "w", "name": "W", "style": "病娇戏谑·坏笑反派", "archetype": "cool_f", "aliases": ("W", "维什戴尔")},
    {"id": "char_213_mostma", "slug": "mostima", "name": "莫斯提马", "style": "慵懒随性·神秘御姐", "archetype": "cool_f", "aliases": ("莫斯提马", "mostima")},
    {"id": "char_2014_nian", "slug": "nian", "name": "年", "style": "爽朗豪放·元气大姐", "archetype": "sweet_f", "aliases": ("年", "nian")},
    {"id": "char_2015_dusk", "slug": "dusk", "name": "夕", "style": "傲娇社恐·画师少女", "archetype": "cool_f", "aliases": ("夕", "dusk")},
    {"id": "char_2023_ling", "slug": "ling", "name": "令", "style": "微醺诗意·仙气御姐", "archetype": "gentle_f", "aliases": ("令", "ling")},
    {"id": "char_2025_shu", "slug": "shu", "name": "黍", "style": "温婉贤惠·大姐姐", "archetype": "gentle_f", "aliases": ("黍", "shu")},
    {"id": "char_350_surtr", "slug": "surtr", "name": "史尔特尔", "style": "冷傲毒舌·女王系", "archetype": "cool_f", "aliases": ("史尔特尔", "42姐", "surtr")},
    {"id": "char_180_amgoat", "slug": "eyjafjalla", "name": "艾雅法拉", "style": "乖巧甜美·学妹系", "archetype": "sweet_f", "aliases": ("艾雅法拉", "小羊", "eyjafjalla")},
    {"id": "char_128_plosis", "slug": "ptilopsis", "name": "白面鸮", "style": "三无机械感·学者", "archetype": "cool_f", "aliases": ("白面鸮", "ptilopsis")},
    {"id": "char_143_ghost", "slug": "specter", "name": "幽灵鲨", "style": "疯批优雅·修女御姐", "archetype": "cool_f", "aliases": ("幽灵鲨", "specter")},
    {"id": "char_136_hsguma", "slug": "hoshiguma", "name": "星熊", "style": "豪迈可靠·大姐头", "archetype": "cool_f", "aliases": ("星熊", "hoshiguma")},
    {"id": "char_308_swire", "slug": "swire", "name": "诗怀雅", "style": "骄傲大小姐·千金", "archetype": "sweet_f", "aliases": ("诗怀雅", "swire")},
    {"id": "char_1014_nearl2", "slug": "nearl_radiant", "name": "耀骑士临光", "style": "凛然威严·圣骑士", "archetype": "cool_f", "aliases": ("耀骑士临光", "耀光")},
    {"id": "char_377_gdglow", "slug": "goldenglow", "name": "澄闪", "style": "羞怯温柔·软妹", "archetype": "sweet_f", "aliases": ("澄闪", "澄闪", "goldenglow")},
    {"id": "char_4039_horn", "slug": "horn", "name": "号角", "style": "刚毅冷静·女军官", "archetype": "cool_f", "aliases": ("号角", "horn")},
    {"id": "char_4055_bgsnow", "slug": "pozyomka", "name": "鸿雪", "style": "优雅温柔·作家御姐", "archetype": "gentle_f", "aliases": ("鸿雪", "pozyomka")},
    {"id": "char_1028_texas2", "slug": "texas_omertosa", "name": "缄默德克萨斯", "style": "冷峻优雅·黑手党御姐", "archetype": "cool_f", "aliases": ("缄默德克萨斯", "异德")},
    {"id": "char_1020_reed2", "slug": "reed_flame", "name": "焰影苇草", "style": "温柔悲悯·气质少女", "archetype": "gentle_f", "aliases": ("焰影苇草", "苇草")},
    {"id": "char_4087_ines", "slug": "ines", "name": "伊内丝", "style": "冷淡敏锐·佣兵御姐", "archetype": "cool_f", "aliases": ("伊内丝", "ines")},
    {"id": "char_249_mlyss", "slug": "muelsyse", "name": "缪尔赛思", "style": "俏皮灵动·精灵系", "archetype": "sweet_f", "aliases": ("缪尔赛思", "缪缪", "muelsyse")},
    {"id": "char_2012_typhon", "slug": "typhon", "name": "提丰", "style": "淡然沉静·猎手少女", "archetype": "cool_f", "aliases": ("提丰", "typhon")},
    {"id": "char_245_cello", "slug": "virtuosa", "name": "塑心", "style": "魅惑神秘·大提琴圣女", "archetype": "gentle_f", "aliases": ("塑心", "阿尔图罗", "virtuosa")},
    {"id": "char_4116_blkkgt", "slug": "degenbrecher", "name": "锏", "style": "冷峻强悍·女剑圣", "archetype": "cool_f", "aliases": ("锏", "黑骑士", "degenbrecher")},
    {"id": "char_4146_nymph", "slug": "nymph", "name": "妮芙", "style": "活泼甜美·小恶魔少女", "archetype": "sweet_f", "aliases": ("妮芙", "nymph")},
    {"id": "char_4080_lin", "slug": "lin", "name": "林", "style": "冷艳高贵·大小姐御姐", "archetype": "cool_f", "aliases": ("林", "林雨霞", "lin")},
    {"id": "char_4065_judge", "slug": "penance", "name": "斥罪", "style": "肃穆威严·女法官", "archetype": "cool_f", "aliases": ("斥罪", "penance")},
    {"id": "char_4098_vvana", "slug": "viviana", "name": "薇薇安娜", "style": "高雅诗意·烛骑士", "archetype": "gentle_f", "aliases": ("薇薇安娜", "viviana")},
    {"id": "char_474_glady", "slug": "gladiia", "name": "歌蕾蒂娅", "style": "傲慢优雅·贵族御姐", "archetype": "cool_f", "aliases": ("歌蕾蒂娅", "gladiia")},
    {"id": "char_400_weedy", "slug": "weedy", "name": "温蒂", "style": "认真傲娇·洁癖少女", "archetype": "sweet_f", "aliases": ("温蒂", "weedy")},
    {"id": "char_222_bpipe", "slug": "bagpipe", "name": "风笛", "style": "元气热心·阳光少女", "archetype": "sweet_f", "aliases": ("风笛", "bagpipe")},
    {"id": "char_340_shwaz", "slug": "schwarz", "name": "黑", "style": "冷漠护主·保镖御姐", "archetype": "cool_f", "aliases": ("黑", "schwarz")},
    {"id": "char_017_huang", "slug": "blaze", "name": "煌", "style": "热血豪爽·元气御姐", "archetype": "sweet_f", "aliases": ("煌", "blaze")},
    {"id": "char_291_aglina", "slug": "angelina", "name": "安洁莉娜", "style": "青春甜美·恋爱情怀", "archetype": "sweet_f", "aliases": ("安洁莉娜", "洁哥", "angelina")},
    {"id": "char_134_ifrit", "slug": "ifrit", "name": "伊芙利特", "style": "暴躁中二·熊孩子系", "archetype": "sweet_f", "aliases": ("伊芙利特", "小火龙", "ifrit")},
    {"id": "char_204_platnm", "slug": "platinum", "name": "白金", "style": "懒散俏皮·摸鱼少女", "archetype": "gentle_f", "aliases": ("白金", "platinum")},
    {"id": "char_129_bluep", "slug": "bluepoison", "name": "蓝毒", "style": "温柔细腻·甜点少女", "archetype": "gentle_f", "aliases": ("蓝毒", "bluepoison")},
    {"id": "char_124_kroos", "slug": "kroos", "name": "克洛丝", "style": "慵懒调皮·眯眯眼", "archetype": "sweet_f", "aliases": ("克洛丝", "kroos")},
    {"id": "char_151_myrtle", "slug": "myrtle", "name": "桃金娘", "style": "活力奶萌·小可爱", "archetype": "sweet_f", "aliases": ("桃金娘", "myrtle")},
    {"id": "char_391_rosmon", "slug": "rosmontis", "name": "迷迭香", "style": "三无软萌·猫系少女", "archetype": "gentle_f", "aliases": ("迷迭香", "rosmontis")},
    {"id": "char_2013_cerber", "slug": "ceobe", "name": "刻俄柏", "style": "呆萌吃货·元气笨蛋", "archetype": "sweet_f", "aliases": ("刻俄柏", "小刻", "ceobe")},
    {"id": "char_112_siege", "slug": "siege", "name": "推进之王", "style": "霸气沉稳·女王范", "archetype": "cool_f", "aliases": ("推进之王", "维娜", "siege")},
)

AK_FEMALE_CURATED_IDS: tuple[str, ...] = (
    "char_002_amiya",    # 阿米娅 (温柔坚定)
    "char_003_kalts",    # 凯尔希 (清冷御姐)
    "char_102_texas",    # 德克萨斯 (冷酷酷姐)
    "char_103_angel",    # 能天使 (元气阳光)
    "char_140_whitew",   # 拉普兰德 (狂气御姐)
    "char_263_skadi",    # 斯卡蒂 (空灵清冷)
    "char_358_lisa",     # 铃兰 (软萌治愈)
    "char_113_cqbw",     # W (病娇坏笑)
    "char_2025_shu",     # 黍 (温婉大姐姐)
    "char_249_mlyss",    # 缪尔赛思 (俏皮灵动)
    "char_4080_lin",     # 林 (冷艳大小姐)
    "char_245_cello",    # 塑心 (魅惑神秘)
)

# 12 live-verified BA starter students (works immediately before syncing the full 283-student SchaleDB index)
BA_CURATED_STARTER: tuple[dict[str, Any], ...] = (
    {
        "slug": "hina", "name": "日奈", "style": "冷淡疲惫·委员长", "archetype": "cool_f",
        "aliases": ("日奈", "空崎日奈", "hina"),
        "clips": {
            "normal": ("jp_hina/hina_title.mp3", "jp_hina/hina_formation_select.mp3"),
            "happy": ("jp_hina/hina_battle_buffself_1.mp3",),
            "shy": ("jp_hina/hina_battle_defense_1.mp3",),
            "angry": ("jp_hina/hina_commonskill.mp3",),
            "sad": ("jp_hina/hina_battle_retire.mp3", "jp_hina/hina_tactic_defeat_1.mp3"),
            "surprised": ("jp_hina/hina_formation_select.mp3",),
            "smug": ("jp_hina/hina_battle_buffself_1.mp3",),
            "serious": ("jp_hina/hina_commonskill.mp3", "jp_hina/hina_battle_defense_1.mp3"),
        },
    },
    {
        "slug": "shiroko", "name": "白子", "style": "清冷寡言·运动系", "archetype": "cool_f",
        "aliases": ("白子", "砂狼白子", "黑子", "shiroko"),
        "clips": {
            "normal": ("jp_shiroko/shiroko_title.mp3", "jp_shiroko/shiroko_cafe_act_2.mp3"),
            "happy": ("jp_shiroko/shiroko_battle_victory_2.mp3",),
            "shy": ("jp_shiroko/shiroko_cafe_act_2.mp3",),
            "angry": ("jp_shiroko/shiroko_battle_defense_1.mp3",),
            "sad": ("jp_shiroko/shiroko_battle_retire.mp3", "jp_shiroko/shiroko_tactic_defeat_1.mp3"),
            "surprised": ("jp_shiroko/shiroko_battle_buffself_1.mp3",),
            "smug": ("jp_shiroko/shiroko_battle_victory_2.mp3",),
            "serious": ("jp_shiroko/shiroko_battle_defense_1.mp3",),
        },
    },
    {
        "slug": "aru", "name": "阿露", "style": "中二可爱·社长", "archetype": "sweet_f",
        "aliases": ("阿露", "爱露", "陆八魔阿露", "aru"),
        "clips": {
            "normal": ("jp_aru/aru_title.mp3", "jp_aru/aru_formation_in_2.mp3"),
            "happy": ("jp_aru/aru_battle_buffed_1.mp3",),
            "shy": ("jp_aru/aru_formation_in_2.mp3",),
            "angry": ("jp_aru/aru_battle_tacticalaction_1.mp3",),
            "sad": ("jp_aru/aru_battle_retire.mp3", "jp_aru/aru_tactic_defeat_1.mp3"),
            "surprised": ("jp_aru/aru_battle_buffself_1.mp3",),
            "smug": ("jp_aru/aru_battle_buffed_1.mp3",),
            "serious": ("jp_aru/aru_battle_tacticalaction_1.mp3",),
        },
    },
    {
        "slug": "yuuka", "name": "优香", "style": "傲娇认真·会计", "archetype": "gentle_f",
        "aliases": ("优香", "早濑优香", "yuuka"),
        "clips": {
            "normal": ("jp_yuuka/yuuka_title.mp3", "jp_yuuka/yuuka_battle_buffed_1.mp3"),
            "happy": ("jp_yuuka/yuuka_battle_buffself_1.mp3",),
            "shy": ("jp_yuuka/yuuka_battle_defense_1.mp3",),
            "angry": ("jp_yuuka/yuuka_battle_tacticalaction_1.mp3",),
            "sad": ("jp_yuuka/yuuka_battle_retire.mp3", "jp_yuuka/yuuka_tactic_defeat_1.mp3"),
            "surprised": ("jp_yuuka/yuuka_battle_buffed_1.mp3",),
            "smug": ("jp_yuuka/yuuka_battle_buffself_1.mp3",),
            "serious": ("jp_yuuka/yuuka_battle_tacticalaction_1.mp3",),
        },
    },
    {
        "slug": "hoshino", "name": "星野", "style": "慵懒软萌·大叔系少女", "archetype": "gentle_f",
        "aliases": ("星野", "小鸟游星野", "hoshino"),
        "clips": {
            "normal": ("jp_hoshino/hoshino_title.mp3", "jp_hoshino/hoshino_battle_buffed_1.mp3"),
            "happy": ("jp_hoshino/hoshino_battle_buffself_1.mp3",),
            "shy": ("jp_hoshino/hoshino_battle_buffed_1.mp3",),
            "angry": ("jp_hoshino/hoshino_exskill_level_3.mp3",),
            "sad": ("jp_hoshino/hoshino_battle_retire.mp3", "jp_hoshino/hoshino_tactic_defeat_1.mp3"),
            "surprised": ("jp_hoshino/hoshino_battle_defense_1.mp3",),
            "smug": ("jp_hoshino/hoshino_battle_buffself_1.mp3",),
            "serious": ("jp_hoshino/hoshino_exskill_level_3.mp3",),
        },
    },
    {
        "slug": "mika", "name": "未花", "style": "元气甜美·公主系", "archetype": "sweet_f",
        "aliases": ("未花", "咪卡", "圣园未花", "mika"),
        "clips": {
            "normal": ("jp_ch0069/ch0069_formation_in_1.mp3", "jp_ch0069/ch0069_battle_buffed_1.mp3"),
            "happy": ("jp_ch0069/ch0069_battle_victory_2.mp3",),
            "shy": ("jp_ch0069/ch0069_battle_recovery_1.mp3",),
            "angry": ("jp_ch0069/ch0069_battle_buffself_1.mp3",),
            "sad": ("jp_ch0069/ch0069_battle_retire.mp3", "jp_ch0069/ch0069_tactic_defeat_1.mp3"),
            "surprised": ("jp_ch0069/ch0069_formation_in_1.mp3",),
            "smug": ("jp_ch0069/ch0069_battle_victory_2.mp3",),
            "serious": ("jp_ch0069/ch0069_battle_buffself_1.mp3",),
        },
    },
    {
        "slug": "aris", "name": "爱丽丝", "style": "呆萌元气·勇者少女", "archetype": "sweet_f",
        "aliases": ("爱丽丝", "天童爱丽丝", "alice", "aris"),
        "clips": {
            "normal": ("jp_aris/aris_title.mp3", "jp_aris/aris_formation_select.mp3"),
            "happy": ("jp_aris/aris_battle_buffself_1.mp3",),
            "shy": ("jp_aris/aris_formation_select.mp3",),
            "angry": ("jp_aris/aris_battle_tacticalaction_1.mp3",),
            "sad": ("jp_aris/aris_battle_retire.mp3", "jp_aris/aris_tactic_defeat_1.mp3"),
            "surprised": ("jp_aris/aris_tactic_in_2.mp3",),
            "smug": ("jp_aris/aris_battle_buffself_1.mp3",),
            "serious": ("jp_aris/aris_battle_tacticalaction_1.mp3",),
        },
    },
    {
        "slug": "mutsuki", "name": "睦月", "style": "俏皮小恶魔·坏笑", "archetype": "sweet_f",
        "aliases": ("睦月", "浅黄睦月", "mutsuki"),
        "clips": {
            "normal": ("jp_mutsuki/mutsuki_title.mp3", "jp_mutsuki/mutsuki_cafe_monolog_3.mp3"),
            "happy": ("jp_mutsuki/mutsuki_battle_buffself_1.mp3",),
            "shy": ("jp_mutsuki/mutsuki_cafe_monolog_3.mp3",),
            "angry": ("jp_mutsuki/mutsuki_battle_tacticalaction_1.mp3",),
            "sad": ("jp_mutsuki/mutsuki_battle_retire.mp3", "jp_mutsuki/mutsuki_tactic_defeat_1.mp3"),
            "surprised": ("jp_mutsuki/mutsuki_battle_defense_1.mp3",),
            "smug": ("jp_mutsuki/mutsuki_battle_buffself_1.mp3",),
            "serious": ("jp_mutsuki/mutsuki_battle_tacticalaction_1.mp3",),
        },
    },
    {
        "slug": "kazusa", "name": "和纱", "style": "酷甜反差·猫系少女", "archetype": "cool_f",
        "aliases": ("和纱", "杏山和纱", "kazusa"),
        "clips": {
            "normal": ("jp_kazusa/kazusa_battle_move_1.mp3", "jp_kazusa/kazusa_battle_recovery_1.mp3"),
            "happy": ("jp_kazusa/kazusa_battle_buffself_1.mp3",),
            "shy": ("jp_kazusa/kazusa_battle_recovery_1.mp3",),
            "angry": ("jp_kazusa/kazusa_battle_tacticalaction_1.mp3",),
            "sad": ("jp_kazusa/kazusa_battle_retire.mp3", "jp_kazusa/kazusa_tactic_defeat_1.mp3"),
            "surprised": ("jp_kazusa/kazusa_battle_defense_1.mp3",),
            "smug": ("jp_kazusa/kazusa_battle_buffself_1.mp3",),
            "serious": ("jp_kazusa/kazusa_battle_tacticalaction_1.mp3",),
        },
    },
    {
        "slug": "mari", "name": "玛丽", "style": "温柔圣洁·治愈系", "archetype": "gentle_f",
        "aliases": ("玛丽", "伊落玛丽", "mari"),
        "clips": {
            "normal": ("jp_mari/mari_title.mp3", "jp_mari/mari_cafe_act_1.mp3"),
            "happy": ("jp_mari/mari_cafe_monolog_2.mp3",),
            "shy": ("jp_mari/mari_formation_in_2.mp3",),
            "angry": ("jp_mari/mari_exskill_2.mp3",),
            "sad": ("jp_mari/mari_lobby_1.mp3",),
            "surprised": ("jp_mari/mari_formation_in_2.mp3",),
            "smug": ("jp_mari/mari_exskill_1.mp3",),
            "serious": ("jp_mari/mari_exskill_3.mp3",),
        },
    },
    {
        "slug": "kisaki", "name": "妃咲", "style": "威严清冷·御姐/门主", "archetype": "cool_f",
        "aliases": ("妃咲", "龙华妃咲", "kisaki"),
        "clips": {
            "normal": ("jp_ch0139/ch0139_lobby_5_2.mp3", "jp_ch0139/ch0139_cafe_monolog_3.mp3"),
            "happy": ("jp_ch0139/ch0139_season_newyear_3.mp3",),
            "shy": ("jp_ch0139/ch0139_cafe_monolog_3.mp3",),
            "angry": ("jp_ch0139/ch0139_commonskill.mp3",),
            "sad": ("jp_ch0139/ch0139_formation_in_2.mp3",),
            "surprised": ("jp_ch0139/ch0139_exskill_level_1.mp3",),
            "smug": ("jp_ch0139/ch0139_exskill_level_3.mp3",),
            "serious": ("jp_ch0139/ch0139_exskill_level_2.mp3",),
        },
    },
    {
        "slug": "koyuki", "name": "小雪", "style": "鬼马元气·活宝", "archetype": "sweet_f",
        "aliases": ("小雪", "黑崎小雪", "koyuki"),
        "clips": {
            "normal": ("jp_ch0198/ch0198_formation_in_1.mp3", "jp_ch0198/ch0198_battle_move_1.mp3"),
            "happy": ("jp_ch0198/ch0198_battle_buffself_1.mp3",),
            "shy": ("jp_ch0198/ch0198_formation_in_1.mp3",),
            "angry": ("jp_ch0198/ch0198_commonskill.mp3",),
            "sad": ("jp_ch0198/ch0198_battle_retire.mp3", "jp_ch0198/ch0198_tactic_defeat_1.mp3"),
            "surprised": ("jp_ch0198/ch0198_battle_move_1.mp3",),
            "smug": ("jp_ch0198/ch0198_battle_buffself_1.mp3",),
            "serious": ("jp_ch0198/ch0198_battle_tacticalaction_1.mp3",),
        },
    },
)


def online_cache_dir(store: TavernStore) -> Path:
    return store.root / "data" / "sfx" / "online_cache"


def ba_index_path(store: TavernStore) -> Path:
    return online_cache_dir(store) / "ba" / "ba_index.json"


def _map_schaledb_group_to_mood(group: str, clip: str) -> str:
    s = f"{group} {clip}".lower()
    if any(k in s for k in ("retire", "defeat", "damage", "groggy", "lose", "hurt")):
        return "sad"
    if any(k in s for k in ("shout", "exskill", "tacticalaction", "commonskill", "attack")):
        return "angry"
    if any(k in s for k in ("victory", "mvp", "buffself", "levelup", "growup")):
        return "smug"
    if any(k in s for k in ("defense", "cover", "move", "tacticin", "battlein", "buffed")):
        return "serious"
    if any(k in s for k in ("relationship", "memorial", "recovery", "touch", "season", "birthday")):
        return "shy"
    if any(k in s for k in ("formation", "pickup", "gacha")):
        return "surprised"
    if any(k in s for k in ("cafe", "happy", "welcome", "event")):
        return "happy"
    return "normal"


def _http_get_bytes(url: str, timeout: float = 12.0, max_bytes: int = 8 * 1024 * 1024) -> tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = str(resp.headers.get("Content-Type") or "application/octet-stream").split(";")[0].strip().lower()
        raw = resp.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError("远程音频文件超过体积上限")
        return raw, ctype


def _is_valid_audio_bytes(raw: bytes, ctype: str) -> bool:
    if not raw or len(raw) < 256:
        return False
    if ctype.startswith("text/") or raw[:15].lstrip().startswith((b"<!DOCTYPE", b"<html", b"<HTML", b"{")):
        return False
    # Check common MP3 / OGG / WAV / M4A magic signatures or audio/* Content-Type
    if raw[:3] == b"ID3" or (raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0):
        return True
    if raw[:4] in (b"OggS", b"RIFF", b"fLaC") or b"ftyp" in raw[:16]:
        return True
    return ctype.startswith("audio/")


def sync_ba_schaledb_index(store: TavernStore, timeout: float = 20.0) -> dict[str, Any]:
    """Fetch full 283-student Blue Archive voice index from open-source SchaleDB and cache locally."""
    stu_raw, _ = _http_get_bytes(SCHALEDB_STUDENTS_URL, timeout=timeout, max_bytes=10 * 1024 * 1024)
    voi_raw, _ = _http_get_bytes(SCHALEDB_VOICE_URL, timeout=timeout, max_bytes=12 * 1024 * 1024)
    students_obj = json.loads(stu_raw.decode("utf-8"))
    voice_obj = json.loads(voi_raw.decode("utf-8"))
    if not isinstance(students_obj, dict) or not isinstance(voice_obj, dict):
        raise ValueError("SchaleDB 返回的数据格式异常")

    entries: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    # Sort by Id ascending so base costumes come before alts
    stu_list = sorted(students_obj.values(), key=lambda x: int(x.get("Id", 0)))
    for stu in stu_list:
        sid = str(stu.get("Id") or "")
        vdata = voice_obj.get(sid)
        if not isinstance(vdata, dict):
            continue
        raw_path = str(stu.get("PathName") or stu.get("DevName") or f"stu_{sid}").strip().lower()
        slug = re.sub(r"[^a-z0-9_]+", "_", raw_path).strip("_") or f"stu_{sid}"
        if slug in seen_slugs:
            slug = f"{slug}_{sid}"
        seen_slugs.add(slug)

        name = str(stu.get("Name") or slug).strip()
        school = str(stu.get("School") or "").strip()

        # Gather all short clips grouped by our 8 moods, sorted by shortest transcription first
        mood_candidates: dict[str, list[tuple[int, str]]] = {}
        for cat_priority, cat in enumerate(("Battle", "Normal", "Lobby")):
            for item in (vdata.get(cat) or []):
                if not isinstance(item, dict):
                    continue
                clip = str(item.get("AudioClip") or "").strip().lstrip("/")
                if not clip or not re.fullmatch(r"[A-Za-z0-9_/\-]+\.(?:mp3|ogg|wav)", clip):
                    continue
                grp = str(item.get("Group") or "")
                tr = str(item.get("Transcription") or "")
                mood = _map_schaledb_group_to_mood(grp, clip)
                # Prefer Battle reactions & short utterances (< 25 chars)
                score = cat_priority * 12 + (len(tr) if len(tr) > 0 else 4)
                mood_candidates.setdefault(mood, []).append((score, clip))

        if not mood_candidates:
            continue
        clips_map: dict[str, list[str]] = {}
        for mood, pairs in mood_candidates.items():
            pairs.sort(key=lambda x: x[0])
            dedup: list[str] = []
            for _, cl in pairs:
                if cl not in dedup:
                    dedup.append(cl)
                if len(dedup) >= 3:
                    break
            if dedup:
                clips_map[mood] = dedup

        if not clips_map:
            continue

        # Base name without parentheses (e.g. "日奈（泳装）" -> "日奈")
        base_cn = re.sub(r"[（(][^）)]+[）)]", "", name).strip()
        aliases = [a for a in {name, base_cn, raw_path} if a]
        entries.append({
            "id": sid,
            "slug": slug,
            "name": name,
            "school": school,
            "style": f"BA · {school}" if school else "BA 学生",
            "aliases": aliases,
            "clips": clips_map,
        })

    out_path = ba_index_path(store)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "count": len(entries), "students": entries}
    tmp = out_path.with_name(f".{out_path.name}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out_path)
    return {"ok": True, "count": len(entries), "synced": True}


def load_ba_students(store: TavernStore) -> tuple[list[dict[str, Any]], bool]:
    """Return (students_list, is_full_synced_index). Falls back to 12 curated starter students."""
    p = ba_index_path(store)
    if p.is_file():
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            stus = obj.get("students") if isinstance(obj, dict) else None
            if isinstance(stus, list) and len(stus) >= 10:
                return stus, True
        except Exception:
            pass
    return [dict(item) for item in BA_CURATED_STARTER], False


def fetch_or_cache_ba_clip(store: TavernStore, clip_rel: str) -> tuple[bytes, str]:
    """Serve a BA voice clip from local cache, or stream from SchaleDB R2 and cache atomically."""
    clean = urllib.parse.unquote(str(clip_rel or "")).strip().lstrip("/")
    if not clean or ".." in clean or not re.fullmatch(r"[A-Za-z0-9_/\-]+\.(?:mp3|ogg|wav)", clean):
        raise ValueError("无效的 BA 语音路径")

    cache_root = (online_cache_dir(store) / "ba" / "audio").resolve()
    target = (cache_root / clean).resolve()
    try:
        target.relative_to(cache_root)
    except ValueError as exc:
        raise ValueError("非法的缓存路径") from exc

    ctype_default = "audio/ogg" if clean.lower().endswith(".ogg") else ("audio/wav" if clean.lower().endswith(".wav") else "audio/mpeg")
    if target.is_file() and target.stat().st_size >= 256:
        return target.read_bytes(), ctype_default

    remote_url = SCHALEDB_AUDIO_BASE + urllib.parse.quote(clean, safe="/")
    raw, ctype = _http_get_bytes(remote_url, timeout=12.0, max_bytes=MAX_ONLINE_CLIP_BYTES)
    if not _is_valid_audio_bytes(raw, ctype):
        raise ValueError("远端返回了非音频数据")

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, target)
    return raw, (ctype if ctype.startswith("audio/") else ctype_default)


def fetch_or_cache_ak_clip(store: TavernStore, lang: str, char_id: str, clip_name: str) -> tuple[bytes, str]:
    """Serve an Arknights male operator voice clip from local cache, or fetch from PRTS Torappu CDN."""
    clean_lang = "cn" if str(lang or "").strip().lower() == "cn" else "jp"
    clean_char = str(char_id or "").strip()
    clean_clip = str(clip_name or "").strip()
    if not re.fullmatch(r"char_[A-Za-z0-9_]{2,32}", clean_char):
        raise ValueError("无效的干员语音 ID")
    if not re.fullmatch(r"cn_\d{3}\.mp3", clean_clip):
        raise ValueError("无效的方舟语音片段名")

    cache_root = (online_cache_dir(store) / "ak" / clean_lang).resolve()
    target = (cache_root / clean_char / clean_clip).resolve()
    try:
        target.relative_to(cache_root)
    except ValueError as exc:
        raise ValueError("非法的缓存路径") from exc

    if target.is_file() and target.stat().st_size >= 256:
        return target.read_bytes(), "audio/mpeg"

    base = PRTS_AUDIO_BASE_CN if clean_lang == "cn" else PRTS_AUDIO_BASE_JP
    remote_url = f"{base}{clean_char}/{clean_clip}"
    raw, ctype = _http_get_bytes(remote_url, timeout=12.0, max_bytes=MAX_ONLINE_CLIP_BYTES)
    if not _is_valid_audio_bytes(raw, ctype):
        raise ValueError("PRTS 远端返回了非音频数据")

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, target)
    return raw, "audio/mpeg"


def get_online_cache_stats(store: TavernStore) -> dict[str, Any]:
    root = online_cache_dir(store)
    ba_files = 0
    ba_bytes = 0
    ak_files = 0
    ak_bytes = 0
    ba_audio = root / "ba" / "audio"
    if ba_audio.is_dir():
        for fp in ba_audio.rglob("*"):
            if fp.is_file() and fp.suffix.lower() in (".mp3", ".ogg", ".wav"):
                ba_files += 1
                try:
                    ba_bytes += fp.stat().st_size
                except OSError:
                    pass
    ak_audio = root / "ak"
    if ak_audio.is_dir():
        for fp in ak_audio.rglob("*.mp3"):
            if fp.is_file():
                ak_files += 1
                try:
                    ak_bytes += fp.stat().st_size
                except OSError:
                    pass
    return {
        "ba_cached_files": ba_files,
        "ba_cached_kb": round(ba_bytes / 1024.0, 1),
        "ak_cached_files": ak_files,
        "ak_cached_kb": round(ak_bytes / 1024.0, 1),
        "total_cached_files": ba_files + ak_files,
        "total_cached_mb": round((ba_bytes + ak_bytes) / (1024.0 * 1024.0), 2),
    }


_DL_LOCK = threading.Lock()
_DL_JOB: dict[str, Any] = {
    "running": False,
    "cancel_requested": False,
    "tier": "curated",
    "scope": "all",
    "ak_lang": "jp",
    "total": 0,
    "done": 0,
    "downloaded": 0,
    "skipped": 0,
    "failed": 0,
    "phase": "idle",
    "error": "",
}


def get_offline_download_status(store: TavernStore) -> dict[str, Any]:
    with _DL_LOCK:
        snap = dict(_DL_JOB)
    snap["ok"] = True
    snap["cache_stats"] = get_online_cache_stats(store)
    return snap


def cancel_offline_download() -> dict[str, Any]:
    with _DL_LOCK:
        if _DL_JOB["running"]:
            _DL_JOB["cancel_requested"] = True
            _DL_JOB["phase"] = "cancelling"
        snap = dict(_DL_JOB)
    snap["ok"] = True
    return snap


def _build_offline_download_tasks(
    store: TavernStore,
    *,
    tier: str = "curated",
    scope: str = "all",
    ak_lang: str = "jp",
) -> list[tuple[str, tuple[str, ...]]]:
    clean_tier = str(tier or "curated").strip().lower()
    if clean_tier not in ("curated", "standard", "full"):
        clean_tier = "curated"
    clean_scope = str(scope or "all").strip().lower()
    clean_lang = "cn" if str(ak_lang or "").strip().lower() == "cn" else "jp"
    tasks: list[tuple[str, tuple[str, ...]]] = []

    want_ba = clean_scope in ("all", "ba")
    want_ak_f = clean_scope in ("all", "ak", "ak_all", "ak_female")
    want_ak_m = clean_scope in ("all", "ak", "ak_all", "ak_male")

    if want_ba:
        ba_students, ba_synced = load_ba_students(store)
        if clean_tier in ("standard", "full") and not ba_synced:
            try:
                sync_ba_schaledb_index(store)
                ba_students, _ = load_ba_students(store)
            except Exception:
                pass
        ba_slice = (
            ba_students[:10]
            if clean_tier == "curated"
            else (ba_students[:36] if clean_tier == "standard" else ba_students)
        )
        moods_pick = ("normal", "happy", "angry", "sad", "shy", "serious") if clean_tier != "full" else ("normal", "happy", "angry", "sad", "shy", "surprised", "smug", "serious")
        for stu in ba_slice:
            seen_c: set[str] = set()
            for mood in moods_pick:
                for clip in (stu.get("clips") or {}).get(mood, ())[:1]:
                    if clip and clip not in seen_c:
                        seen_c.add(clip)
                        tasks.append(("ba", (str(clip),)))

    ak_clips = (
        ("cn_021.mp3", "cn_025.mp3", "cn_029.mp3", "cn_032.mp3", "cn_034.mp3")
        if clean_tier == "curated"
        else ("cn_021.mp3", "cn_023.mp3", "cn_025.mp3", "cn_029.mp3", "cn_032.mp3", "cn_034.mp3", "cn_036.mp3")
    )

    if want_ak_f:
        if clean_tier == "curated":
            fem_ids = list(AK_FEMALE_CURATED_IDS)
        elif clean_tier == "standard":
            fem_ids = [op["id"] for op in AK_FEMALE_OPERATORS[:30]]
        else:
            fem_ids = [op["id"] for op in AK_FEMALE_OPERATORS]
        for cid in fem_ids:
            for cl in ak_clips:
                tasks.append(("ak", (clean_lang, cid, cl)))

    if want_ak_m:
        if clean_tier == "curated":
            male_ids = list(AK_CURATED_IDS)
        elif clean_tier == "standard":
            male_ids = [op["id"] for op in AK_MALE_OPERATORS[:24]]
        else:
            male_ids = [op["id"] for op in AK_MALE_OPERATORS]
        for cid in male_ids:
            for cl in ak_clips:
                tasks.append(("ak", (clean_lang, cid, cl)))

    return tasks


def _execute_download_tasks(
    store: TavernStore,
    tasks: list[tuple[str, tuple[str, ...]]],
    *,
    track_global: bool = False,
) -> dict[str, int]:
    downloaded = 0
    skipped = 0
    failed = 0

    def _run_one(task: tuple[str, tuple[str, ...]]) -> str:
        if track_global:
            with _DL_LOCK:
                if _DL_JOB["cancel_requested"]:
                    return "cancelled"
        kind, args = task
        if kind == "ba":
            clip = args[0]
            target = online_cache_dir(store) / "ba" / "audio" / clip
            if target.is_file() and target.stat().st_size >= 256:
                return "skipped"
            fetch_or_cache_ba_clip(store, clip)
            return "downloaded"
        lang_a, cid, cl = args
        target = online_cache_dir(store) / "ak" / lang_a / cid / cl
        if target.is_file() and target.stat().st_size >= 256:
            return "skipped"
        fetch_or_cache_ak_clip(store, lang_a, cid, cl)
        return "downloaded"

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_run_one, t) for t in tasks]
        for fut in concurrent.futures.as_completed(futs):
            try:
                res = fut.result()
                if res == "downloaded":
                    downloaded += 1
                elif res == "skipped":
                    skipped += 1
            except Exception:
                failed += 1
            if track_global:
                with _DL_LOCK:
                    _DL_JOB["done"] += 1
                    _DL_JOB["downloaded"] = downloaded
                    _DL_JOB["skipped"] = skipped
                    _DL_JOB["failed"] = failed
    return {"downloaded": downloaded, "skipped": skipped, "failed": failed}


def start_offline_download_job(
    store: TavernStore,
    *,
    tier: str = "standard",
    scope: str = "all",
    ak_lang: str = "jp",
) -> dict[str, Any]:
    """Start an asynchronous multi-tier/full offline voice download job with live progress polling."""
    with _DL_LOCK:
        if _DL_JOB["running"]:
            snap = dict(_DL_JOB)
            snap["ok"] = True
            snap["already_running"] = True
            return snap
        _DL_JOB.update({
            "running": True,
            "cancel_requested": False,
            "tier": str(tier or "standard"),
            "scope": str(scope or "all"),
            "ak_lang": "cn" if str(ak_lang or "").strip().lower() == "cn" else "jp",
            "total": 0,
            "done": 0,
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "phase": "preparing",
            "error": "",
        })

    def _worker() -> None:
        try:
            tasks = _build_offline_download_tasks(store, tier=tier, scope=scope, ak_lang=ak_lang)
            with _DL_LOCK:
                _DL_JOB["total"] = len(tasks)
                _DL_JOB["phase"] = "downloading"
            _execute_download_tasks(store, tasks, track_global=True)
            with _DL_LOCK:
                _DL_JOB["phase"] = "cancelled" if _DL_JOB["cancel_requested"] else "done"
                _DL_JOB["running"] = False
        except Exception as exc:
            with _DL_LOCK:
                _DL_JOB["error"] = str(exc)[:160]
                _DL_JOB["phase"] = "error"
                _DL_JOB["running"] = False

    t = threading.Thread(target=_worker, name="agy-voice-dl", daemon=True)
    t.start()
    return get_offline_download_status(store)


def download_curated_online_pack(
    store: TavernStore,
    *,
    scope: str = "all",
    ak_lang: str = "jp",
    tier: str = "curated",
) -> dict[str, Any]:
    """Synchronously download curated/tier short clips into local cache."""
    clean_scope = str(scope or "all").strip().lower()
    clean_lang = "cn" if str(ak_lang or "").strip().lower() == "cn" else "jp"
    tasks = _build_offline_download_tasks(store, tier=tier, scope=clean_scope, ak_lang=clean_lang)
    counts = _execute_download_tasks(store, tasks, track_global=False)
    stats = get_online_cache_stats(store)
    return {
        "ok": True,
        "tier": tier,
        "scope": clean_scope,
        "ak_lang": clean_lang,
        "downloaded": counts["downloaded"],
        "skipped": counts["skipped"],
        "failed": counts["failed"],
        "total_targets": len(tasks),
        "cache_stats": stats,
    }


def build_online_voice_catalog(
    store: TavernStore,
    *,
    ba_enabled: bool = True,
    ak_female_enabled: bool = True,
    ak_male_enabled: bool = True,
    ak_lang: str = "jp",
) -> dict[str, Any]:
    """Build online actor clips map + metadata list (BA Female + Arknights Female + Arknights Male)."""
    clean_lang = "cn" if str(ak_lang or "").strip().lower() == "cn" else "jp"
    online_actors: dict[str, dict[str, list[str]]] = {}
    actor_meta: list[dict[str, Any]] = []
    actor_aliases: dict[str, list[str]] = {}

    ba_students, ba_full_synced = load_ba_students(store)
    if ba_enabled:
        for stu in ba_students:
            slug = str(stu.get("slug") or "").strip()
            if not slug:
                continue
            key = f"ba:{slug}"
            clips_in = stu.get("clips") or {}
            mood_urls: dict[str, list[str]] = {}
            for mood, clip_list in clips_in.items():
                urls = [f"/api/sfx/online/ba/{urllib.parse.quote(str(c), safe='/')}" for c in clip_list if c]
                if urls:
                    mood_urls[mood] = urls
            if not mood_urls:
                continue
            online_actors[key] = mood_urls
            aliases = list(stu.get("aliases") or [])
            if slug not in aliases:
                aliases.append(slug)
            actor_aliases[key] = aliases
            actor_meta.append({
                "key": key,
                "name": str(stu.get("name") or slug),
                "gender": "female",
                "source": "ba",
                "style": str(stu.get("style") or "BA 学生"),
                "archetype": str(stu.get("archetype") or "gentle_f"),
                "sample_url": (mood_urls.get("normal") or next(iter(mood_urls.values())))[0],
            })

    if ak_female_enabled:
        for op in AK_FEMALE_OPERATORS:
            cid = op["id"]
            key = f"ak:{cid}"
            mood_urls = {
                mood: [f"/api/sfx/online/ak/{clean_lang}/{cid}/{cl}" for cl in clip_names]
                for mood, clip_names in AK_MOOD_CLIPS.items()
            }
            online_actors[key] = mood_urls
            actor_aliases[key] = list(op.get("aliases") or ()) + [op["slug"]]
            actor_meta.append({
                "key": key,
                "name": op["name"],
                "gender": "female",
                "source": "ak",
                "style": op["style"],
                "archetype": op["archetype"],
                "sample_url": mood_urls["normal"][0],
            })

    if ak_male_enabled:
        for op in AK_MALE_OPERATORS:
            cid = op["id"]
            key = f"ak:{cid}"
            mood_urls = {
                mood: [f"/api/sfx/online/ak/{clean_lang}/{cid}/{cl}" for cl in clip_names]
                for mood, clip_names in AK_MOOD_CLIPS.items()
            }
            online_actors[key] = mood_urls
            actor_aliases[key] = list(op.get("aliases") or ()) + [op["slug"]]
            actor_meta.append({
                "key": key,
                "name": op["name"],
                "gender": "male",
                "source": "ak",
                "style": op["style"],
                "archetype": op["archetype"],
                "sample_url": mood_urls["normal"][0],
            })

    return {
        "online_actors": online_actors,
        "actor_meta": actor_meta,
        "actor_aliases": actor_aliases,
        "ba_count": len(ba_students),
        "ba_full_synced": ba_full_synced,
        "ak_female_count": len(AK_FEMALE_OPERATORS),
        "ak_male_count": len(AK_MALE_OPERATORS),
        "ak_lang": clean_lang,
        "cache_stats": get_online_cache_stats(store),
    }
