"""型号拆分、规范化比对与品牌推断词库。"""

from __future__ import annotations

import os
import re
import unicodedata

# 品牌规范名映射（中英文双向、大小写无关、区域简称归并）
BRAND_CANON = {
    "良信": "良信", "良信电器": "良信", "NADER": "良信",
    "施耐德": "施耐德", "SCHNEIDER": "施耐德", "SCHNEIDER ELECTRIC": "施耐德", "施耐德宝光": "施耐德",
    "常熟": "常熟", "常熟开关": "常熟", "CHANGSHU": "常熟",
    "兆正": "兆正", "ZHAOZHENG": "兆正",
    "ABB": "ABB", "日立ABB": "ABB", "HITACHI ABB": "ABB",
    "LEM": "LEM", "莱姆": "LEM",
    "中车时代": "中车时代", "中车": "中车时代", "株洲中车": "中车时代", "宁波中车时代": "中车时代",
    "时代电气": "中车时代", "CRRC": "中车时代", "TIMES ELECTRIC": "中车时代",
    "河源雅达": "河源雅达", "雅达": "河源雅达", "YADA": "河源雅达",
    "山西兴永明": "山西兴永明", "兴永明": "山西兴永明",
    "伊顿": "伊顿", "EATON": "伊顿", "山特": "伊顿", "SANTAK": "伊顿",
    "INHOUSE": "InHouse", "OEM": "InHouse", "自研": "InHouse",
    "EBMPAPST": "Ebmpapst", "EBM": "Ebmpapst", "EBM-PAPST": "Ebmpapst", "依必安派特": "Ebmpapst",
    "艾弗洛": "艾弗洛", "EFLOW": "艾弗洛",
    "施依洛": "施依洛", "ZIEHL-ABEGG": "施依洛", "ZIEHLABEGG": "施依洛",
    "泛仕达": "泛仕达", "FANS-TECH": "泛仕达", "FANSTECH": "泛仕达",
    "PTG": "PTG",
    "菲尼克斯": "菲尼克斯", "PHOENIX": "菲尼克斯", "PHOENIX CONTACT": "菲尼克斯",
    "DEHN": "DEHN", "DRHN": "DEHN", "盾牌": "DEHN", "德国盾牌": "DEHN",
    "安徽金力": "安徽金力", "金力": "安徽金力", "JINLI": "安徽金力",
    "BUSSMANN": "Bussmann", "巴斯曼": "Bussmann", "COOPER BUSSMANN": "Bussmann",
    "中熔": "中熔", "西安中熔": "中熔", "SINOFUSE": "中熔",
    "熔熠": "熔熠", "武汉熔熠": "熔熠",
    "HOLLYLAND": "Hollyland", "好利来": "Hollyland", "厦门好利来": "Hollyland",
    "铭熔": "铭熔", "茗熔": "铭熔", "浙江茗熔": "铭熔", "MINGRONG": "铭熔",
    "洛森": "洛森", "ROSENBERG": "洛森",
    "NMB": "NMB", "美蓓亚": "NMB", "MINEBEA": "NMB",
    "AVC": "AVC", "奇宏": "AVC",
    "ADDA": "ADDA", "协禧": "ADDA",
    "NIDEC": "NIDEC", "尼得科": "NIDEC",
    "SANYO DENKI": "Sanyo Denki", "SANYO": "Sanyo Denki", "三洋": "Sanyo Denki", "山洋": "Sanyo Denki",
    "SUNON": "建准", "建准": "建准",
    "法拉": "法拉", "法拉电子": "法拉", "FARATRONIC": "法拉", "FARA": "法拉",
    "EPCOS": "EPCOS", "TDK": "EPCOS", "爱普科斯": "EPCOS",
    "胜业": "胜业", "胜业电气": "胜业", "SHENGYE": "胜业",
    "江海": "江海", "南通江海": "江海", "JIANGHAI": "江海",
    "常捷": "常捷", "常捷科技": "常捷", "CHANGJIE": "常捷",
    "安徽铜峰": "安徽铜峰", "铜峰": "安徽铜峰", "TONGFENG": "安徽铜峰",
    "ELECTRONICON": "Electronicon", "益创": "Electronicon",
    "四川永星": "四川永星", "永星": "四川永星", "YONGXING": "四川永星",
    "上海鹰峰": "上海鹰峰", "鹰峰": "上海鹰峰", "EAGTOP": "上海鹰峰", "YINGFENG": "上海鹰峰",
    "福德电子": "福德电子", "福德": "福德电子", "FULDE": "福德电子",
    "金升阳": "金升阳", "MORNSUN": "金升阳",
    "明纬": "明纬", "MEANWELL": "明纬", "MEAN WELL": "明纬",
    "普尔世": "普尔世", "PULS": "普尔世",
    "成威": "成威",
    "三星气龙": "三星气龙",
    "斯菲尔": "斯菲尔", "SFERE": "斯菲尔", "ELECNOVA": "斯菲尔",
    "安科瑞": "安科瑞", "ACREL": "安科瑞",
    "上海康比利": "康比利", "康比利": "康比利", "KANG BILI": "康比利",
    "赛米控": "赛米控", "SEMIKRON": "赛米控", "SEMIKRON DANFOSS": "赛米控",
    "富士": "富士", "FUJI": "富士", "FUJI ELECTRIC": "富士",
    "英飞凌": "英飞凌", "INFINEON": "英飞凌",
    "斯达": "斯达", "斯达半导": "斯达", "STARPOWER": "斯达",
    "日立": "日立", "HITACHI": "日立",
    "三菱": "三菱", "MITSUBISHI": "三菱",
    "诺雅克": "诺雅克", "NOARK": "诺雅克",
    "西门子": "西门子", "SIEMENS": "西门子",
    "正泰": "正泰", "CHINT": "正泰",
    "科华": "科华", "KEHUA": "科华",
    "科士达": "科士达", "科仕达": "科士达", "KSTAR": "科士达",
    "易事特": "易事特", "EAST": "易事特",
    "APC": "APC",
    "科旺": "科旺", "KEWANG": "科旺",
    "云路": "云路", "青岛云路": "云路", "云路特变": "云路", "YUNLU": "云路",
    "金顺怡": "金顺怡",
    "广东本原": "广东本原", "本原": "广东本原",
    "意兰可": "意兰可", "ELECO": "意兰可",
    "博微田村": "田村", "田村电子": "田村", "田村": "田村", "TAMURA": "田村",
    "江阴宏大": "江阴宏大", "宏大": "江阴宏大",
    "元星": "元星", "YUANXING": "元星",
    "大连一互": "大连一互", "一互": "大连一互",
    "大连北方": "大连北方", "北方": "大连北方",
    "厦门宏发": "厦门宏发", "宏发": "厦门宏发", "HONGFA": "厦门宏发", "西安宏发": "厦门宏发",
    "魏德米勒": "魏德米勒", "WEIDMULLER": "魏德米勒", "WEIDMÜLLER": "魏德米勒",
    "万可": "万可", "WAGO": "万可",
    "台达": "台达", "DELTA": "台达",
    "LS": "LS", "LS产电": "LS", "LS ELECTRIC": "LS",
    "宁波希磁": "宁波希磁", "希磁": "宁波希磁", "SINOMAGS": "宁波希磁",
    "比亚迪": "比亚迪", "BYD": "比亚迪",
    "浙江中贝": "浙江中贝", "中贝": "浙江中贝",
    "浙江申乐": "浙江申乐", "申乐": "浙江申乐", "SHENLER": "浙江申乐",
    "浙江奔一": "浙江奔一", "奔一": "浙江奔一", "BENY": "浙江奔一",
    "深圳硕亚": "深圳硕亚", "硕亚": "深圳硕亚",
    "广州旭之源": "广州旭之源", "旭之源": "广州旭之源",
    "苏州永立": "苏州永立", "永立": "苏州永立",
    "GOODWAY": "Goodway", "古德威": "Goodway",
    "福联达": "福联达", "深圳福联达": "福联达",
    "上海坦泼秋尔": "上海坦泼秋尔", "坦泼秋尔": "上海坦泼秋尔",
    "ALFA": "ALFA", "阿尔法": "ALFA", "ALFA ELECTRIC": "ALFA",
    "百能堡": "百能堡", "PFANNENBERG": "百能堡",
    "DBK": "DBK", "德宝凯": "DBK",
    "OMRON": "欧姆龙", "欧姆龙": "欧姆龙",
    "倍加福": "倍加福", "PEPPERL+FUCHS": "倍加福", "P+F": "倍加福",
    "夏弗纳": "夏弗纳", "SCHAFFNER": "夏弗纳",
    "SOCOMEC": "SOCOMEC", "溯高美": "SOCOMEC",
    "LITTELFUSE": "Littelfuse", "力特": "Littelfuse",
    "MERSEN": "Mersen", "美尔森": "Mersen", "FERRAZ": "Mersen",
    "SIBA": "Siba", "西霸": "Siba",
    "IFM": "IFM", "易福门": "IFM",
    "ON": "ON", "ONSEMI": "ON", "安森美": "ON",
    "VINCOTECH": "Vincotech", "威科": "Vincotech",
    "RITTAL": "Rittal", "威图": "Rittal",
    "STEGO": "Stego", "斯泰高": "Stego",
    "FINDER": "Finder", "芬德": "Finder",
    "HARTING": "Harting", "浩亭": "Harting",
    "HONEYWELL": "Honeywell", "霍尼韦尔": "Honeywell",
    "三河同飞": "三河同飞", "同飞": "三河同飞",
    "欧伏电气": "欧伏电气", "欧伏": "欧伏电气",
    "APT": "APT", "上海二工": "APT",
    "友邦": "友邦",
    "AEG": "AEG",
    "CELSA": "CELSA",
    "EBG": "EBG",
    "PETERCEM": "PETERCEM",
    "RAINBOWALLY": "Rainbowally",
    "TELERGON": "Telergon",
    "TRANSTECTOR": "Transtector",
    "VAC": "VAC",
    "ALLEGRO": "allegro",
    "CONNECTWELL": "connectwell",
    "LM-THERM": "lm-therm",
    "PRONUTEC": "pronutec",
    "沈阳斯沃": "沈阳斯沃", "斯沃": "沈阳斯沃",
    "库伯西熔": "库伯西熔", "西熔": "库伯西熔",
    "西安西联": "西安西联", "西联": "西安西联",
    "士兰微": "士兰微", "SILAN": "士兰微",
    "江苏宏微": "江苏宏微", "宏微": "江苏宏微",
    "赛晶半导体": "赛晶半导体", "赛晶": "赛晶半导体",
    "可立克": "可立克", "CLICK": "可立克",
    "京泉华": "京泉华",
    "宁波生久": "宁波生久", "生久": "宁波生久",
    "上海思源": "上海思源", "思源": "上海思源",
    "上海民熔电气": "上海民熔电气", "民熔": "上海民熔电气",
    "广东瑞斯特": "广东瑞斯特", "瑞斯特": "广东瑞斯特",
    "镇江天力": "镇江天力", "天力": "镇江天力",
}

# 用于通用地域前缀与企业后缀剥离，解决“青岛云路 vs 云路特变”、“宏大 vs 江阴宏大”等变体匹配
_GEO_PREFIXES = (
    "青岛", "江阴", "厦门", "西安", "浙江", "上海", "四川", "河源", "安徽", "宁波",
    "深圳", "苏州", "广东", "山西", "武汉", "株洲", "南通", "常州", "大连", "沈阳",
    "北京", "南京", "杭州", "天津", "无锡", "江苏", "湖南", "贵州", "陕西", "广州",
    "东莞", "佛山", "昆山", "宝应", "镇江", "三河", "德阳", "余姚", "乐清", "吉林",
    "成都", "中国", "德国", "日本", "瑞士", "美国", "法国",
)
_CORP_SUFFIXES = (
    "股份有限公司", "有限责任公司", "有限公司", "电气", "电子", "科技", "特变",
    "开关", "股份", "集团", "半导体", "产电", "智能", "电器", "电机", "电力",
    "ELECTRIC", "ELECTRONICS", "TECH", "TECHNOLOGY", "CORP", "CO", "LTD", "INC", "GMBH",
)

# 型号前缀 -> 品牌推断（按前缀长度降序匹配）
MODEL_BRAND_PREFIXES: list[tuple[str, str]] = sorted([
    ("NDW3", "良信"), ("NDC5", "良信"), ("NDC3", "良信"), ("NDC1", "良信"),
    ("NDB1", "良信"), ("NDM5", "良信"), ("NDM3", "良信"),
    ("MVS", "施耐德"), ("LC1F", "施耐德"), ("LC1D", "施耐德"), ("LC1-D", "施耐德"),
    ("IC65", "施耐德"), ("SP2K", "施耐德"), ("SP3K", "施耐德"), ("RXM2", "施耐德"), ("CAD32", "施耐德"),
    ("EX9MY", "诺雅克"), ("EX9B", "诺雅克"),
    ("CW3", "常熟"),
    ("ZZC5", "兆正"),
    ("HAT1500", "LEM"), ("HAT 1500", "LEM"),
    ("NACF", "中车时代"),
    ("YDBH", "河源雅达"), ("DTSD3366", "河源雅达"), ("YD2037", "河源雅达"),
    ("KLY-", "康比利"),
    ("LMK0.66", "山西兴永明"),
    ("WP2K", "伊顿"), ("WP3K", "伊顿"),
    ("KR3000", "科华"), ("KR2000", "科华"),
    ("R2E250", "Ebmpapst"), ("R2E225", "Ebmpapst"), ("W2E200", "Ebmpapst"),
    ("B2E250", "艾弗洛"), ("B2D225", "艾弗洛"), ("B2E225", "艾弗洛"), ("B2D355", "艾弗洛"),
    ("RHA225", "施依洛"), ("RHA 225", "施依洛"), ("RHA280", "施依洛"), ("RHA 280", "施依洛"), ("RCBS355", "施依洛"),
    ("SC225", "泛仕达"), ("RCBH355", "泛仕达"), ("RCBH225", "泛仕达"),
    ("PE1000", "PTG"), ("PE 1000", "PTG"), ("PE1500", "PTG"), ("PE275", "PTG"), ("PE 275", "PTG"),
    ("VAL-MS", "菲尼克斯"), ("PS-EE", "菲尼克斯"),
    ("DG SE", "DEHN"), ("DG 1000", "DEHN"),
    ("GTSP", "安徽金力"), ("JLSP", "安徽金力"),
    ("170M", "Bussmann"),
    ("RS306", "中熔"), ("RT331", "中熔"),
    ("RYPIA", "熔熠"),
    ("HC14", "Hollyland"), ("NH1L", "Hollyland"), ("H3FF", "Hollyland"),
    ("BS100V", "铭熔"), ("NH3LKP", "铭熔"),
    ("C6MW", "法拉"), ("C3B1M", "法拉"), ("C3G4Q", "法拉"),
    ("B32373", "EPCOS"),
    ("L0850", "胜业"), ("I1000L", "胜业"),
    ("FCCA3", "江海"), ("FCC3A", "江海"),
    ("C60211", "常捷"),
    ("W22 E15", "安徽铜峰"),
    ("E62.C58", "Electronicon"),
    ("RXG14", "四川永星"), ("NRXG14", "四川永星"), ("RXHG", "四川永星"),
    ("RXLG-0400", "上海鹰峰"), ("RXLG-T-Y", "福德电子"), ("RXLG,T,Y", "福德电子"), ("RXG13", "福德电子"),
    ("LI120", "金升阳"), ("LM50-", "金升阳"), ("LM200-", "金升阳"),
    ("SDR-120", "明纬"),
    ("QRR0.15GW/S-CW", "成威"), ("QRR0.15GW/S-QL", "三星气龙"),
    ("PD194Z", "斯菲尔"),
    ("SEMIX", "赛米控"), ("SKM", "赛米控"),
    ("2MBI", "富士"), ("1MBI", "富士"),
    ("TG800", "中车时代"), ("TG600", "中车时代"),
    ("FF600", "英飞凌"), ("FF450", "英飞凌"), ("FF800", "英飞凌"), ("FF900", "英飞凌"), ("FF1200", "英飞凌"),
    ("GD450", "斯达"), ("GD600", "斯达"), ("GD800", "斯达"),
    ("5SNG", "日立"),
    ("HF18", "厦门宏发"),
    ("DRM270", "魏德米勒"),
    ("LWA150", "三河同飞"), ("LWA200", "三河同飞"),
    ("BL-WA", "欧伏电气"),
], key=lambda x: -len(x[0]))


def canon_brand(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "").strip()
    if not s:
        return ""
    u = s.upper()
    if u in BRAND_CANON:
        return BRAND_CANON[u]
    if s in BRAND_CANON:
        return BRAND_CANON[s]
    # 优先按词长降序匹配，避免短英文代号（如 LS/ABB/EBM/LEM/PTG/ON）误子串匹配其他品牌名
    for k, v in sorted(BRAND_CANON.items(), key=lambda kv: -len(kv[0])):
        ku = k.upper()
        if ku.isascii() and len(ku) <= 4:
            if re.search(rf"(?<![A-Z0-9]){re.escape(ku)}(?![A-Z0-9])", u):
                return v
        else:
            if ku in u:
                return v
    return s


def _brand_core(name: str) -> str:
    """提取品牌核心词（去除地域前缀与企业后缀，大小写统一），用于兜底匹配“青岛云路=云路特变”“宏大=江阴宏大”等。"""
    c = canon_brand(name)
    s = re.sub(r"[\s()（）\-_·.,]+", "", unicodedata.normalize("NFKC", c).upper())
    changed = True
    while changed and len(s) > 2:
        changed = False
        for suf in _CORP_SUFFIXES:
            if s.endswith(suf) and len(s) - len(suf) >= 2:
                s = s[: -len(suf)]
                changed = True
        for pre in _GEO_PREFIXES:
            if s.startswith(pre) and len(s) - len(pre) >= 2:
                s = s[len(pre) :]
                changed = True
    return s


def brands_match(brand_a: str, brand_b: str) -> bool:
    """判断两个品牌名是否等价（支持中英文互认、大小写无关、区域前缀/企业后缀自动等价）。"""
    if not brand_a or not brand_b:
        return False
    ca = canon_brand(brand_a)
    cb = canon_brand(brand_b)
    if ca.upper() == cb.upper():
        return True
    core_a = _brand_core(ca)
    core_b = _brand_core(cb)
    if not core_a or not core_b:
        return False
    if core_a == core_b:
        return True
    # 双向核心包含（仅对 >= 2 个中文字符或 >= 4 个英文字符的核心词生效，避免短词误判）
    min_len = min(len(core_a), len(core_b))
    is_ascii = core_a.isascii() and core_b.isascii()
    if (not is_ascii and min_len >= 2) or (is_ascii and min_len >= 4):
        if core_a in core_b or core_b in core_a:
            return True
    return False


def brand_in_set(brand: str, allowed_set: set[str] | list[str]) -> bool:
    return any(brands_match(brand, target) for target in allowed_set)


def is_inhouse_model(model: str) -> bool:
    """判断型号是否为企业自研内部编码/型号（可通过环境变量 INHOUSE_MODEL_PREFIXES 自定义前缀，逗号分隔）。"""
    s = unicodedata.normalize("NFKC", model or "").strip().upper()
    if not s or s == "/":
        return False
    raw = os.environ.get("INHOUSE_MODEL_PREFIXES", "OEM,INHOUSE")
    prefixes = tuple(p.strip().upper() for p in raw.split(",") if p.strip())
    return bool(prefixes and s.startswith(prefixes))


def infer_brand(model: str) -> str:
    s = (model or "").strip()
    if not s or s == "/":
        return ""
    u = re.sub(r"\s+", " ", s.upper())
    u_nospace = re.sub(r"[\s\-_]+", "", u)
    for prefix, brand in MODEL_BRAND_PREFIXES:
        p = prefix.upper()
        if u.startswith(p) or u_nospace.startswith(re.sub(r"[\s\-_]+", "", p)):
            return brand
    return ""


def split_alternatives(text: str) -> list[str]:
    """把 'A 或 B'、'A; B'、'A、B' 拆分为独立候选型号，不误拆型号内的斜杠（如 5000/1、NDW3-6300HU/63）。"""
    s = (text or "").strip()
    if not s or s == "/":
        return []
    parts = re.split(r"\s*(?:或者|或|;|；|、|\n|\r|\bOR\b)\s*", s, flags=re.I)
    out = []
    for p in parts:
        p = p.strip()
        if p and p != "/":
            out.append(p)
    return out


def normalize_model(text: str) -> str:
    """规范化型号用于精准前缀/核心比对：统一全角、Ω->R、去括号备注及标点空格。"""
    s = unicodedata.normalize("NFKC", text or "").strip().upper()
    # 去掉末尾括号备注，例如 WP2K (9103-73954EN1) 或 CTRL-100A(10010001)
    s_no_paren = re.sub(r"\([^)]*\)", "", s).strip()
    if s_no_paren:
        s = s_no_paren
    s = s.replace("Ω", "R").replace("OHM", "R")
    # 去掉电压/频率尾注如 110~250V 50/60HZ/DC
    s = re.sub(r"\s+\d+[~～\-]\d+\s*V.*$", "", s)
    s = re.sub(r"\s+\d+\s*V\s+50/60HZ.*$", "", s)
    return re.sub(r"[\s\-_,./]+", "", s)


def expand_allowed_models(allowed_models: list[str]) -> list[str]:
    """把协议里挤在一个单元格写的"同族变体型号"拆成独立型号，例如：
        CTRL-300U11/CTRL-300I11   ->  [CTRL-300U11/CTRL-300I11, CTRL-300U11, CTRL-300I11]

    仅当斜杠两侧都是"像型号的完整串"（两侧都 >=5 字符、都同时含字母和数字）且共享足够长的
    公共前缀时才拆，避免误拆 "NDW3-6300HU/63"（型号/规格）、"5000/1"（型号/序号）、
    "DC1000/AC1140"（两种电压写法）、"FW50AAJ100/60" 这类本来就是一个型号的写法。
    """
    out: list[str] = []
    for m in allowed_models or []:
        s = (m or "").strip()
        if not s or s == "/":
            continue
        out.append(s)
        if "/" not in s:
            continue
        parts = [p.strip() for p in s.split("/") if p.strip()]
        if len(parts) != 2:
            continue
        a, b = parts
        if min(len(a), len(b)) < 5:
            continue
        if not (any(c.isdigit() for c in a) and any(c.isalpha() for c in a)
                and any(c.isdigit() for c in b) and any(c.isalpha() for c in b)):
            continue
        na, nb = normalize_model(a), normalize_model(b)
        if not na or not nb:
            continue
        common = 0
        for ca, cb in zip(na, nb):
            if ca != cb:
                break
            common += 1
        if common >= max(5, int(0.6 * min(len(na), len(nb)))):
            out.extend([a, b])
    seen: set[str] = set()
    uniq: list[str] = []
    for x in out:
        k = normalize_model(x)
        if k and k not in seen:
            seen.add(k)
            uniq.append(x)
    return uniq


def model_matches_allowed(bom_alt: str, allowed_models: list[str]) -> tuple[bool, str]:
    """判断单个 BOM 候选型号是否命中协议允许型号之一。
    规则：规范化后完全相等，或 BOM 型号是协议主型号的带后缀具体化（如 2MBI800XRNE170-50 命中 2MBI800XRNE170，
    NDW3-6300HU/63/3/KM2... 命中 NDW3-6300HU/63）。
    注意：避免过短误匹配，且对 1500J vs 1500J1 这类关键后缀差异保持严格。
    """
    nb = normalize_model(bom_alt)
    if not nb:
        return False, ""
    for am in expand_allowed_models(allowed_models):
        na = normalize_model(am)
        if not na:
            continue
        if nb == na:
            return True, am
        # 容错：长型号（>=10位且等长）中极易因无衬线字体混淆的字符 I（大写i）与 L/l（L），如 FCCA3DL787JP158251I2 vs FCCA3DL787JP158251L2
        if len(na) >= 10 and len(nb) == len(na) and nb.replace("I", "L") == na.replace("I", "L"):
            return True, am
        # BOM 是协议型号的带后缀版本（如 2MBI800XRNE170-50 -> 2MBI800XRNE170, NDC5K-3200R ... -> NDC5K-3200R）
        if len(na) >= 4 and nb.startswith(na):
            # 确保不会把 NDW36300HU5 误匹配成 NDW36300HU50，或把数字截断
            rest = nb[len(na):]
            if not rest:
                return True, am
            # 如果协议型号以数字结尾，BOM 后一位如果也是紧连数字，需检查原串是否有分隔符
            if na[-1].isdigit() and rest[0].isdigit():
                # 仅当原始 BOM 串在对应位置有分隔符（/、-、空格、(）时才算后缀
                raw_b = unicodedata.normalize("NFKC", bom_alt).upper()
                raw_a = unicodedata.normalize("NFKC", am).upper()
                idx = raw_b.find(raw_a)
                if idx == 0 and len(raw_b) > len(raw_a) and raw_b[len(raw_a)] in (" ", "-", "/", "(", "（", "_", "."):
                    return True, am
            else:
                return True, am
        # 协议里带了物料号括号如 CTRL-100A(10010001)，规范化后已去括号；若 BOM 写简称且协议更长，仅在包含关系明确时
    return False, ""
