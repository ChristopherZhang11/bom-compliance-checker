"""v2.0 BOM 核心校核引擎：
1. 三级规则优先级：项目强制指定（邮件/变更单） > 机型技术协议 > 客户通用白名单
2. 底线子集原则：BOM 单元格内若含“A 或 B”，必须每一项都在允许范围内；任何不在范围内的项必须标红提示剔除！
3. 树形层级定位：基于 BOM 结构级别（L0->L1->L2->L3）与完整父级描述精准区分 网侧IGBT / 机侧IGBT / Chopper IGBT 及全部关键器件；
   无法从父项区分网侧/机侧的 IGBT 一律标黄（REVIEW）要求人工复核。
4. 豁免规则：端子排/接线端子不做校验；电感(=电抗，PFC=网侧，du/dt=机侧)有具体型号时校核、仅厂家要求时不做校验；
   变压器、CP电阻在仅厂家要求且 BOM 显示为自研内部型号时不做校验；单板不检测委外成品板；风扇不误匹配风扇故障检测板。
5. 1-to-1 对应输出：产品经理发布解读后的每一条有效规则，校核结果均逐条一一对应输出（含左栏协议要求与右栏BOM校核结果）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .bom_parser import BomDocument, BomNode
from .material_catalog import ACCESSORY_EXCLUDE_KWS, get_material_catalog
from .matching import (
    brand_in_set,
    canon_brand,
    infer_brand,
    is_inhouse_model,
    model_matches_allowed,
    split_alternatives,
)

# 永远不做校验的器件大类
EXEMPT_ALWAYS_CATEGORIES: set[str] = {"端子排", "接线端子"}

# 电感(=电抗)大类：协议有具体型号时正常校核；无具体型号仅厂家要求时不做校验
INDUCTOR_CATEGORIES: set[str] = {"电抗器", "网侧电抗", "机侧电抗"}

# 仅厂家要求且 BOM 为企业自研内部型号时不做校验的器件大类（含电感、变压器、CP电阻）
INHOUSE_MODEL_EXEMPT_CATEGORIES: set[str] = {
    "电抗器", "网侧电抗", "机侧电抗",
    "辅助变压器", "三相变压器",
    "Chopper电阻", "CHOPPER泄放电阻",
}

# 单板类别（必须排除委外成品板、单板烧录软件等）
BOARD_CATEGORIES: set[str] = {
    "核心控制板", "检测板", "接口板", "继电器板", "信号防雷板", "IGBT驱动板", "PUCM板",
}

# 允许在常规描述定位未命中时、按规则中明确给定的具体型号兜底反查 BOM 的类别
MODEL_HINT_FALLBACK_CATEGORIES: set[str] = {
    "网侧电抗", "机侧电抗", "电抗器",
    "网侧功率模块", "机侧功率模块", "Chopper组件",
    "IGBT驱动板", "PUCM板", "核心控制板", "检测板", "接口板", "继电器板", "信号防雷板",
    "水冷机", "通讯网关", "塑壳断路器", "隔离开关", "辅变高压侧开关",
}

# 虚拟组件/结构件/机械辅件通用排除词（避免把空型号的虚拟分组或钣金安装板当成电气器件；切勿排除“相间隔板”等断路器/接触器附件词）
_STRUCTURAL_EXCLUDE = [
    "虚拟组件", "虚拟框架组件", "结构套件", "导电套件", "钣金件", "紧固件",
    "喉箍", "卡箍", "抱箍", "扎带", "安装板", "安装支架", "固定板", "接线端子隔板",
]

# 风扇严格排除词（防止把“风扇故障检测板”等制成板/单板、电缆、薄膜电容或喉箍误判为风扇；
# 注意：不得泛排除“电容”/“电缆”/“线缆”，否则会误杀描述中含“不带启动电容/启动电容外接/电缆长度110mm”的交流/直流风扇本体！）
_FAN_EXCLUDE = [
    "成套电缆", "电源电缆", "控制电缆", "信号电缆", "反馈电缆", "电缆组件", "连接线缆",
    "电源", "套件", "滤网", "网罩",
    "薄膜电容", "电解电容", "滤波电容", "陶瓷电容", "贴片电容", "安规电容", "超级电容", "电容器", "电容柜",
    "开关", "换热器", "风扇孔",
    "风扇组件", "风机组件", "制造模块/组件",
    "制成板", "成品板", "委外成品板", "单板", "检测板", "控制板", "驱动板", "接口板",
    "转接板", "电源板", "故障检测", "PCB", "标签", "标牌", "支架",
    "喉箍", "卡箍", "抱箍", "扎带", "软管", "风管", "虚拟组件", "钣金件",
]

# 单板通用排除词（单板不检测委外成品板、烧录软件、线缆）
_BOARD_EXCLUDE = ["委外成品板", "烧录软件", "电缆", "线缆", "套件", "支架", "标签", "单板组件"]

# 器件类别 -> BOM 定位规则（中英文关键词均支持，匹配时统一大小写无关）
CATEGORY_LOCATORS: dict[str, dict[str, Any]] = {
    "主断路器": {
        "desc_any": ["交流框架断路器", "框架断路器", "主断路器", "发电机出口断路器", "出口断路器", "AIR CIRCUIT BREAKER", "MAIN CIRCUIT BREAKER", "ACB"],
        "desc_none": ["小型断路器", "微型断路器", "塑壳断路器", "剩余电流", "电缆", "套件", "绝缘套件", "绝缘隔板", "隔离开关", "虚拟组件", "横梁", "铜排"],
    },
    "并网接触器": {
        "desc_any": ["低压交流接触器", "真空接触器", "并网接触器", "AC CONTACTOR", "VACUUM CONTACTOR", "CONTACTOR"],
        "desc_all_or": ["1140", "2700A", "3185A", "3200A", "2600A", "4500A", "630A", "NDC1-630", "NDC5K", "LC1F"],
        "desc_none": ["电缆", "套件", "散热器", "辅助触点"],
    },
    "预充电接触器": {
        "desc_any": ["低压交流接触器", "CONTACTOR"],
        "desc_all_or": ["690VAC,32A", "18A(AC-3)", "NDC3-1811", "LC1-D18", "PRE-CHARGE"],
        "desc_none": ["1140VAC", "电缆", "套件"],
    },
    "接触器": {
        "desc_any": ["接触器", "CONTACTOR"],
        "erp_cat_any": ["接触器"],
        "desc_none": ["电缆", "套件", "散热器", "辅助触点"],
    },
    "辅变高压侧开关": {
        "desc_any": ["塑壳断路器", "隔离开关", "负荷开关", "辅变", "辅电开关", "MCCB", "ISOLATOR"],
        "desc_all_or": ["1140", "250A", "NDM5", "EX9MY", "辅变", "辅电", "隔离开关"],
        "desc_none": ["电缆", "线缆", "套件", "绝缘件", "绝缘套件", "框架断路器", "小型断路器", "微型断路器"],
    },
    "微型断路器": {
        "desc_any": ["小型断路器", "微型断路器", "MINIATURE CIRCUIT BREAKER", "MCB"],
        "erp_cat_any": ["微型断路器"],
        "desc_none": ["电缆", "套件", "绝缘件", "绝缘套件", "辅助触点", "漏电", "框架断路器"],
    },
    "塑壳断路器": {
        "desc_any": ["塑壳断路器", "MOLDED CASE CIRCUIT BREAKER", "MCCB"],
        "desc_none": ["电缆", "套件", "绝缘件", "绝缘套件", "框架断路器", "小型断路器", "微型断路器"],
    },
    "隔离开关": {
        "desc_any": ["隔离开关", "负荷开关", "ISOLATOR", "DISCONNECTOR", "LOAD SWITCH"],
        "erp_cat_any": ["隔离开关"],
        "desc_none": ["电缆", "套件", "绝缘件", "绝缘套件", "熔断器"],
    },
    "中间继电器": {
        "desc_any": ["中间继电器", "INTERMEDIATE RELAY", "RELAY"],
        "erp_cat_any": ["中间继电器"],
        "desc_none": ["电缆", "继电器底座", "套件", "卡扣", "继电器板", "制成板", "成品板", "时间继电器"],
    },
    "网侧功率模块": {
        "desc_any": ["水冷功率模块", "风冷功率模块", "液冷功率模块", "网侧功率模块", "功率模块", "POWER MODULE"],
        "model_not_empty": True,
        "desc_none": [
            "电缆", "绝缘件", "绝缘套件", "结构套件", "标签", "橡胶", "散热器", "散热铝块", "电源模块组件",
            "辅料组件", "塑胶件", "金属件", "钣金件", "铜排", "母排", "制成板", "成品板",
            "委外成品板", "IGBT模块", "CHOPPER",
        ],
    },
    "机侧功率模块": {
        "desc_any": ["水冷功率模块", "风冷功率模块", "液冷功率模块", "机侧功率模块", "功率模块", "POWER MODULE"],
        "model_not_empty": True,
        "desc_none": [
            "电缆", "绝缘件", "绝缘套件", "结构套件", "标签", "橡胶", "散热器", "散热铝块", "电源模块组件",
            "辅料组件", "塑胶件", "金属件", "钣金件", "铜排", "母排", "制成板", "成品板",
            "委外成品板", "IGBT模块", "CHOPPER",
        ],
    },
    "IGBT": {
        "desc_any": ["IGBT模块", "IGBT MODULE"],
        "erp_cat_any": ["IGBT"],
        "desc_none": ["绝缘膜", "制成板", "成品板", "委外成品板", "电缆", "母排", "驱动板", "辅助板", "塑胶件", "金属件", "支架", "散热"],
    },
    "网侧IGBT": {
        "desc_any": ["IGBT模块", "IGBT MODULE"],
        "erp_cat_any": ["IGBT"],
        "parent_none": ["CHOPPER", "斩波"],
        "desc_none": ["绝缘膜", "制成板", "成品板", "委外成品板", "电缆", "母排", "驱动板", "辅助板", "塑胶件", "金属件", "支架", "散热"],
    },
    "机侧IGBT": {
        "desc_any": ["IGBT模块", "IGBT MODULE"],
        "erp_cat_any": ["IGBT"],
        "parent_none": ["CHOPPER", "斩波"],
        "desc_none": ["绝缘膜", "制成板", "成品板", "委外成品板", "电缆", "母排", "驱动板", "辅助板", "塑胶件", "金属件", "支架", "散热"],
    },
    "Chopper IGBT": {
        "desc_any": ["IGBT模块", "IGBT MODULE"],
        "erp_cat_any": ["IGBT"],
        "parent_any": ["CHOPPER", "斩波", "故障穿越"],
        "desc_none": ["绝缘膜", "制成板", "成品板", "委外成品板", "电缆", "母排", "驱动板", "辅助板", "塑胶件", "金属件", "支架", "散热"],
    },
    "Chopper组件": {
        "desc_any": ["CHOPPER组件", "故障穿越组件", "电网故障穿越", "CHOPPER MODULE"],
        "model_not_empty": True,
        "desc_none": ["电缆", "绝缘件", "绝缘套件", "塑胶件", "金属件", "支架", "制成板", "成品板", "委外成品板"],
    },
    "Chopper电阻": {
        "desc_any": ["CHOPPER电阻", "泄放电阻", "云母叠片电阻", "CHOPPER RESISTOR", "BRAKING RESISTOR", "电阻"],
        "erp_cat_any": ["CHOPPER泄放电阻"],
        "desc_all_or": ["CHOPPER", "泄放", "0.16", "870MΩ", "1.5MJ"],
        "desc_none": ["电缆", "套件", "吸收电阻", "制成板", "制造模块/组件", "CHOPPER组件", "虚拟组件", "钣金件"],
    },
    "Du/Dt电阻、软启电阻、加热电阻": {
        "desc_any": ["电阻", "RESISTOR"],
        "erp_cat_any": ["Du/Dt电阻、软启电阻、加热电阻"],
        "desc_none": ["CHOPPER", "电缆", "套件", "制成板", "成品板", "委外成品板", "标签", "浪涌保护器", "防雷器", "压敏电阻", "电涌", "虚拟组件", "钣金件"],
    },
    "电流传感器": {
        "desc_any": ["电流传感器", "霍尔电流传感器", "霍尔传感器", "霍尔,", "CURRENT SENSOR", "HALL SENSOR"],
        "erp_cat_any": ["霍尔电流互感器"],
        "desc_none": ["电缆", "线缆", "制成板"],
    },
    "电流互感器": {
        "desc_any": ["电流互感器", "CURRENT TRANSFORMER"],
        "erp_cat_any": ["CT电流互感器"],
        "desc_none": ["电缆", "线缆", "扩展板", "制成板"],
    },
    "PT电压互感器": {
        "desc_any": ["电压互感器", "电压传感器", "VOLTAGE TRANSFORMER", "POTENTIAL TRANSFORMER"],
        "erp_cat_any": ["PT电压互感器"],
        "desc_none": ["电缆", "线缆", "制成板"],
    },
    "UPS": {
        "desc_any": ["UPS", "不间断电源", "UNINTERRUPTIBLE POWER SUPPLY"],
        "erp_cat_any": ["UPS"],
        "desc_none": ["电缆", "线缆", "插座", "电池包", "开关", "标签", "铅酸电池", "蓄电池", "锂电池"],
        "model_not_empty": True,
    },
    "网侧电抗": {
        "desc_any": ["网侧电抗", "网侧三相电感", "PFC电感", "PFC电抗", "滤波电抗", "滤波电感", "电抗器", "电感", "REACTOR", "INDUCTOR"],
        "erp_cat_any": ["电抗器"],
        "desc_all_or": ["网侧", "PFC", "滤波", "GRID"],
        "desc_none": ["机侧", "转子", "DU/DT", "电缆", "套件", "铜排", "连接排", "横梁", "风扇", "支架", "钣金件", "铝导电", "标签"],
    },
    "机侧电抗": {
        "desc_any": ["机侧电抗", "转子侧", "DU/DT电感", "DU/DT电抗", "电抗器", "电感", "REACTOR", "INDUCTOR"],
        "erp_cat_any": ["电抗器"],
        "desc_all_or": ["机侧", "转子", "DU/DT", "ROTOR", "GEN"],
        "desc_none": ["网侧", "PFC", "电缆", "套件", "铜排", "连接排", "横梁", "风扇", "支架", "钣金件", "铝导电", "标签"],
    },
    "电抗器": {
        "desc_any": ["电抗器", "电感", "REACTOR", "INDUCTOR"],
        "erp_cat_any": ["电抗器"],
        "desc_none": ["电缆", "套件", "支架", "铜排", "连接排", "横梁", "风扇", "钣金件", "铝导电", "绝缘件", "绝缘套件", "标签"],
    },
    "辅助变压器": {
        "desc_any": ["工频变压器", "三相变压器", "控制变压器", "辅助变压器", "自耦变压器", "TRANSFORMER"],
        "erp_cat_any": ["三相变压器"],
        "desc_none": ["电缆", "套件", "互感器", "支架", "标签"],
    },
    "并网柜风扇": {
        "desc_any": ["离心风机", "轴流风机", "散热风扇", "交流风扇", "直流风扇", "风机", "风扇", "FAN", "BLOWER"],
        "parent_any": ["并网柜", "防雷", "顶盖"],
        "desc_none": _FAN_EXCLUDE,
        "model_not_empty": True,
    },
    "功率柜风扇": {
        "desc_any": ["离心风机", "轴流风机", "散热风扇", "交流风扇", "直流风扇", "风机", "风扇", "FAN", "BLOWER"],
        "parent_any": ["功率柜", "功率"],
        "desc_none": _FAN_EXCLUDE,
        "model_not_empty": True,
    },
    "风机/风扇": {
        "desc_any": ["离心风机", "轴流风机", "散热风扇", "交流风扇", "直流风扇", "风机", "风扇", "FAN", "BLOWER"],
        "erp_cat_any": ["风扇"],
        "desc_none": _FAN_EXCLUDE,
        "model_not_empty": True,
    },
    "网侧防雷器": {
        "desc_any": ["浪涌保护器", "防雷器", "电涌保护器", "SURGE PROTECTOR", "SPD"],
        "desc_none": ["电缆", "信号防雷", "熔断器", "套件", "275VAC", "385VAC", "220VAC", "制成板"],
        "model_not_empty": True,
    },
    "辅变二次侧防雷器": {
        "desc_any": ["浪涌保护器", "防雷器", "电涌保护器", "SURGE PROTECTOR", "SPD"],
        "desc_all_or": ["275VAC", "385VAC", "220VAC", "230VAC", "辅变", "二次侧"],
        "desc_none": ["电缆", "信号防雷", "熔断器", "套件", "制成板"],
        "model_not_empty": True,
    },
    "防雷器": {
        "desc_any": ["浪涌保护器", "防雷器", "电涌保护器", "SURGE PROTECTOR", "SPD"],
        "erp_cat_any": ["防雷器"],
        "desc_none": ["电缆", "信号防雷", "熔断器", "套件", "制成板"],
    },
    "网侧熔丝": {
        "desc_any": ["熔断器,快熔", "快速熔断器", "网侧熔丝", "主回路熔断器", "FAST FUSE", "HIGH SPEED FUSE"],
        "desc_all_or": ["630A", "700A", "800A", "900A", "1300A", "1400A", "1250VAC", "1380V", "1100V", "1000V", "快熔"],
        "desc_none": ["熔断器底座", "绝缘套件", "铜排", "套件", "支架"],
    },
    "软起熔断器": {
        "desc_any": ["熔断器", "FUSE"],
        "desc_all_or": ["1500VDC,15A", "HC14GPV15"],
        "desc_none": ["熔断器底座", "绝缘套件"],
    },
    "防雷器回路熔断器": {
        "desc_any": ["熔断器", "FUSE"],
        "desc_all_or": ["1140VAC,125A", "125A1140V", "NH1LGG125", "NH1L-GKP", "150A"],
        "desc_none": ["熔断器底座", "绝缘套件"],
    },
    "滤波电容电流保护熔断器": {
        "desc_any": ["熔断器", "FUSE"],
        "desc_all_or": ["400A", "600A", "630A", "NH3LKP"],
        "desc_none": ["熔断器底座", "绝缘套件"],
    },
    "熔断器": {
        "desc_any": ["熔断器", "FUSE"],
        "erp_cat_any": ["熔断器"],
        "desc_none": ["熔断器底座", "绝缘套件", "铜排", "套件", "支架"],
    },
    "滤波电容": {
        "desc_any": ["薄膜电容", "交流电容", "FILTER CAPACITOR", "AC CAPACITOR"],
        "desc_all_or": ["850VAC,150UF", "850VAC", "150UF", "C6MW", "B32373"],
        "desc_none": ["电缆", "套件"],
    },
    "母线电容": {
        "desc_any": ["薄膜电容", "直流电容", "DC-LINK", "DC CAPACITOR"],
        "desc_all_or": ["1100VDC", "780UF", "450UF", "500UF", "1500VDC", "C3B1M", "FCCA3", "FCC3A", "C60211", "W22"],
        "desc_none": ["电缆", "套件", "吸收", "滤波", "CHOPPER"],
    },
    "机侧RC吸收电容": {
        "desc_any": ["薄膜电容", "RC吸收电容", "SNUBBER CAPACITOR"],
        "desc_all_or": ["1500VAC,0.1UF", "2100VAC", "0.1UF", "E62.C58", "C3G4Q"],
        "desc_none": ["电缆", "套件"],
    },
    "机侧RC吸收电阻": {
        "desc_any": ["铝壳电阻", "波纹电阻", "吸收电阻", "SNUBBER RESISTOR"],
        "desc_all_or": ["400W,22Ω", "400W,22R", "0400-0022", "400W,30Ω", "400W,30R", "400W30R", "吸收电阻"],
        "desc_none": ["电缆", "套件", "du/dt", "DU/DT", "云母", "CHOPPER", "加热"],
    },
    "24VDC电源板": {
        "desc_any": ["开关电源", "导轨电源", "24VDC电源", "电源模块", "POWER SUPPLY"],
        "desc_all_or": ["24V", "120W", "SDR-120", "LI120"],
        "desc_none": ["电缆", "UPS", "组件"],
        "model_not_empty": True,
    },
    "15VDC电源模块": {
        "desc_any": ["开关电源", "导轨电源", "电源模块", "POWER SUPPLY"],
        "desc_all_or": ["15V", "LM50", "LM200"],
        "desc_none": ["电缆", "UPS", "组件"],
    },
    "开关电源": {
        "desc_any": ["开关电源", "导轨电源", "电源模块", "SWITCHING POWER SUPPLY", "SMPS"],
        "erp_cat_any": ["开关电源"],
        "desc_none": ["电缆", "UPS", "套件", "组件"],
    },
    "机械温控开关": {
        "desc_any": ["温控开关", "温度继电器", "温控器", "THERMOSTAT"],
        "erp_cat_any": ["机械温控开关"],
        "desc_none": ["电缆", "线缆", "套件"],
    },
    "机械湿度开关": {
        "desc_any": ["湿度开关", "温湿度", "湿度控制器", "HUMIDITY"],
        "desc_none": ["电缆", "线缆", "套件", "加热器"],
    },
    "加热器": {
        "desc_any": ["加热器", "加热板", "HEATER"],
        "erp_cat_any": ["加热器"],
        "desc_none": ["电缆", "套件", "开关", "电阻"],
    },
    "加热膜": {
        "desc_any": ["加热膜", "硅胶加热", "HEATING FILM"],
        "erp_cat_any": ["加热膜"],
        "desc_none": ["电缆", "套件", "开关"],
    },
    "消防设备": {
        "desc_any": ["气溶胶", "灭火装置", "消防", "FIRE EXTINGUISHER"],
        "desc_none": ["电缆", "支架", "标签"],
        "model_not_empty": True,
    },
    "水冷机": {
        "desc_any": ["水冷机本体", "低压供水装置", "水冷机组", "水冷机", "WATER COOLER", "COOLING UNIT"],
        "desc_none": ["管路", "软管", "水管", "接口板", "控制DSP板", "制成板", "成品板", "委外成品板", "标签", "水冷机系统组件", "电缆", "套件"],
        "model_not_empty": True,
    },
    "IGBT驱动板": {
        "desc_any": ["驱动板", "IGBT驱动板", "DRIVER BOARD"],
        "desc_none": _BOARD_EXCLUDE + ["CHOPPER", "辅助板", "内管辅助", "接口板"],
        "model_not_empty": True,
    },
    "PUCM板": {
        "desc_any": ["PUCM", "接口检测板"],
        "desc_none": _BOARD_EXCLUDE + ["控制盒组件", "通用型PUCM"],
        "model_not_empty": True,
    },
    "核心控制板": {
        "desc_any": ["核心控制板", "主控板", "核心板", "CONTROL BOARD"],
        "desc_none": _BOARD_EXCLUDE + ["水冷机"],
        "model_not_empty": True,
    },
    "检测板": {
        "desc_any": ["检测板", "采样板", "采集板"],
        "desc_none": _BOARD_EXCLUDE + ["风扇故障检测", "接口检测板"],
        "model_not_empty": True,
    },
    "接口板": {
        "desc_any": ["接口板"],
        "desc_none": _BOARD_EXCLUDE + ["水冷机接口板", "电驱接口板", "驱动接口板", "ZYNQ7000接口板", "接口检测板"],
        "model_not_empty": True,
    },
    "继电器板": {
        "desc_any": ["继电器板"],
        "desc_none": _BOARD_EXCLUDE,
        "model_not_empty": True,
    },
    "信号防雷板": {
        "desc_any": ["信号防雷板"],
        "desc_none": _BOARD_EXCLUDE,
        "model_not_empty": True,
    },
    "电能表": {
        "desc_any": ["电能表", "电度表", "多功能仪表", "电力仪表", "ENERGY METER"],
        "desc_none": ["电缆", "线缆"],
        "model_not_empty": True,
    },
    "通讯网关": {
        "desc_any": ["通讯网关", "通信网关", "协议转换", "网关", "GATEWAY"],
        "desc_none": ["电缆", "线缆", "套件", "支架"],
        "model_not_empty": True,
    },
}

# 类别别名归并（大小写无关归一化；电感=电抗，PFC电感=网侧电抗，du/dt电感=机侧电抗）
CATEGORY_ALIASES = {
    "断路器": "主断路器", "框架断路器": "主断路器", "网侧断路器": "主断路器",
    "发电机出口断路器": "主断路器", "发电机断路器": "主断路器", "出口断路器": "主断路器", "主回路断路器": "主断路器",
    "定子接触器": "并网接触器", "网侧接触器": "并网接触器", "网侧主接触器": "并网接触器",
    "小型接触器": "接触器",
    "辅电开关": "辅变高压侧开关", "市电供电开关": "辅变高压侧开关",
    "小型断路器": "微型断路器",
    "IGBT模块": "IGBT", "功率模块IGBT": "IGBT", "功率模组IGBT": "IGBT", "IGBT厂商": "IGBT",
    "网侧功率模块IGBT": "网侧IGBT", "网侧IGBT模块": "网侧IGBT",
    "机侧功率模块IGBT": "机侧IGBT", "机侧IGBT模块": "机侧IGBT", "转子侧IGBT": "机侧IGBT",
    "CHOPPER回路IGBT": "Chopper IGBT", "斩波IGBT": "Chopper IGBT", "CHOPPER组件IGBT": "Chopper IGBT",
    "转子侧功率模块": "机侧功率模块",
    "并网柜风扇1": "风机/风扇", "并网柜风扇2": "风机/风扇",
    "并网柜风扇": "风机/风扇", "功率柜风扇": "风机/风扇", "风扇": "风机/风扇", "风机": "风机/风扇",
    "散热风机": "风机/风扇", "AC风机": "风机/风扇", "EC风机": "风机/风扇",
    "霍尔电流传感器": "电流传感器", "霍尔电流互感器": "电流传感器",
    "CT电流互感器": "电流互感器",
    "UPS（含电池）": "UPS", "230V UPS": "UPS",
    "网侧浪涌保护器": "网侧防雷器",
    "网侧滤波电容": "滤波电容", "交流滤波电容": "滤波电容",
    "直流电容": "母线电容",
    "转子侧滤波电容": "机侧RC吸收电容", "机侧滤波电容": "机侧RC吸收电容",
    "机侧RC吸收回路电容": "机侧RC吸收电容",
    "机侧RC吸收回路电阻": "机侧RC吸收电阻",
    "网侧熔断器": "网侧熔丝", "主回路熔断器": "网侧熔丝", "变流器熔断器": "熔断器",
    "24VDC电源模块": "24VDC电源板",
    "网侧三相电感": "网侧电抗", "网侧电感": "网侧电抗", "PFC电感": "网侧电抗", "PFC电抗": "网侧电抗", "PFC电抗器": "网侧电抗",
    "转子侧三相电感": "机侧电抗", "机侧三相电感": "机侧电抗", "机侧电感": "机侧电抗", "DU/DT电感": "机侧电抗", "DU/DT电抗": "机侧电抗", "DU/DT电抗器": "机侧电抗",
    "电感": "电抗器", "电感器": "电抗器",
    "电网故障穿越组件": "Chopper组件",
    "CP电阻": "Chopper电阻", "CHOPPER泄放电阻": "Chopper电阻",
    "控制板": "核心控制板", "DSP控制板": "核心控制板", "核心板": "核心控制板",
    "M5检测板": "检测板", "I9接口板": "接口板",
    "PUCM": "PUCM板", "PUCM板": "PUCM板", "机侧/网侧PUCM板": "PUCM板",
    "驱动板": "IGBT驱动板",
    "三相变压器": "辅助变压器", "变压器": "辅助变压器",
}
_CATEGORY_ALIASES_UPPER = {k.upper(): v for k, v in CATEGORY_ALIASES.items()}


def canonical_category(cat: str) -> str:
    c = (cat or "").strip()
    if not c:
        return ""
    u = c.upper()
    if u in _CATEGORY_ALIASES_UPPER:
        return _CATEGORY_ALIASES_UPPER[u]
    # 去除尾部括号说明（如 "IGBT（未区分网侧/机侧...）" / "辅变高压侧开关（如有）"）
    c_clean = re.sub(r"[（(][^）)]*[）)]\s*$", "", c).strip()
    if c_clean:
        return _CATEGORY_ALIASES_UPPER.get(c_clean.upper(), c_clean)
    return c


@dataclass
class EffectiveRule:
    category: str
    allowed_models: list[str]
    allowed_brands: list[str]
    conditional_brands: list[str]
    applies_models: list[str]
    priority_tier: int          # 3=项目强制指定, 2=机型技术协议, 1=客户通用白名单
    priority_label: str         # "项目强制指定" / "机型技术协议" / "客户通用白名单"
    source_name: str
    source_clause: str = ""
    notes: str = ""
    rule_index: int = 0


@dataclass
class CheckFinding:
    row: int | None
    part_no: str
    parent_summary: str
    desc: str
    category: str
    bom_model: str
    verdict: str                # FAIL_REMOVE | PASS_COND | REVIEW | PASS | EXEMPT | UNMATCHED
    verdict_label: str
    blocks_archive: bool
    rejected_items: list[str]
    passed_items: list[str]
    conditional_items: list[str]
    message: str
    allowed_summary: str
    source_label: str
    priority_tier: int
    req_category: str = ""
    req_brands: list[str] | None = None
    req_models: list[str] | None = None
    rule_index: int = 0


def match_machine_codes(doc: BomDocument, agreement_scopes: list[dict[str, Any]], explicit_machine: str | None = None) -> tuple[list[str], str]:
    """结合项目指定机型或 BOM 特征精准匹配协议机型。"""
    if explicit_machine:
        return [explicit_machine], f"按项目登记机型：{explicit_machine}"

    if not agreement_scopes:
        return [], "协议未限定细分机型（全系列适用）"

    f = doc.features
    pw = f.get("power_mw")
    site = f.get("site")
    cooling = f.get("cooling")
    levels = f.get("levels")

    cands = list(agreement_scopes)
    if pw is not None:
        exact = [s for s in cands if s.get("power_mw") is not None and abs(float(s["power_mw"]) - pw) <= 0.15]
        if exact:
            cands = exact
        else:
            near = [s for s in cands if s.get("power_mw") is not None and abs(float(s["power_mw"]) - pw) <= 0.65]
            if near:
                cands = near

    if site:
        site_m = [s for s in cands if not s.get("site") or s.get("site") == site]
        if site_m:
            cands = site_m

    if cooling:
        cool_m = [s for s in cands if not s.get("cooling") or s.get("cooling") == cooling]
        if cool_m:
            cands = cool_m

    if levels:
        lvl_m = [s for s in cands if not s.get("levels") or int(s["levels"]) == levels]
        if lvl_m:
            cands = lvl_m

    codes = [s["model_code"] for s in cands if s.get("model_code")]
    reason_parts = []
    if pw is not None:
        reason_parts.append(f"{pw}MW({f.get('power_source', '')})")
    if site:
        reason_parts.append(site)
    if cooling:
        reason_parts.append(cooling)
    reason = f"按 BOM 特征（{'/'.join(reason_parts)}）识别机型：{', '.join(codes) if codes else '未命中'}"
    return codes, reason


def resolve_effective_rules(
    agreement_rules_list: list[tuple[str, int, str, list[dict[str, Any]]]],
    project_overrides: list[dict[str, Any]],
    machine_codes: list[str],
) -> list[EffectiveRule]:
    """合并三级规则：
    Tier 3 (最高): 项目强制指定 (project_overrides)
    Tier 2: 机型技术协议 (agreement_type='protocol')
    Tier 1: 客户通用白名单 (agreement_type='whitelist')
    同一 category 下，高优先级完全覆盖低优先级；同优先级下按机型过滤后合并允许型号。
    """
    by_cat: dict[str, EffectiveRule] = {}
    order_seq: list[str] = []

    for src_name, tier, tier_label, rules in sorted(agreement_rules_list, key=lambda x: x[1]):
        cat_bucket: dict[str, dict[str, Any]] = {}
        bucket_order: list[str] = []
        for r in rules:
            applies = r.get("applies_models") or []
            if applies and machine_codes:
                applies_u = {a.upper() for a in applies}
                if not any(mc.upper() in applies_u for mc in machine_codes):
                    continue
            cat = canonical_category(r.get("category", ""))
            if not cat:
                continue
            models = list(r.get("allowed_models") or [])
            brands = [canon_brand(b) for b in (r.get("allowed_brands") or []) if b]
            conds = [canon_brand(b) for b in (r.get("conditional_brands") or []) if b]
            # rule_type=param_only：协议只给了电气参数、未指定品牌型号，不参与 BOM 型号判定（仅在协议明细里展示，供补齐型号）
            if r.get("rule_type") == "param_only":
                continue
            if not models and not brands:
                continue
            if cat not in cat_bucket:
                cat_bucket[cat] = {
                    "allowed_models": [],
                    "allowed_brands": [],
                    "conditional_brands": [],
                    "applies_models": list(applies),
                    "clause": r.get("source_clause", ""),
                    "notes": r.get("notes", ""),
                }
                bucket_order.append(cat)
            b = cat_bucket[cat]
            for m in models:
                if m not in b["allowed_models"]:
                    b["allowed_models"].append(m)
            for br in brands:
                if br not in b["allowed_brands"]:
                    b["allowed_brands"].append(br)
            for cb in conds:
                if cb not in b["conditional_brands"]:
                    b["conditional_brands"].append(cb)
            if r.get("source_clause") and r["source_clause"] not in b["clause"]:
                b["clause"] = (b["clause"] + " / " + r["source_clause"]).strip(" /")

        for cat in bucket_order:
            b = cat_bucket[cat]
            if cat not in by_cat or tier >= by_cat[cat].priority_tier:
                if cat not in order_seq:
                    order_seq.append(cat)
                by_cat[cat] = EffectiveRule(
                    category=cat,
                    allowed_models=b["allowed_models"],
                    allowed_brands=b["allowed_brands"],
                    conditional_brands=b["conditional_brands"],
                    applies_models=b["applies_models"],
                    priority_tier=tier,
                    priority_label=tier_label,
                    source_name=src_name,
                    source_clause=b["clause"],
                    notes=b["notes"],
                )

    for ov in project_overrides:
        cat = canonical_category(ov.get("category", ""))
        if not cat:
            continue
        models = list(ov.get("allowed_models") or [])
        brands = [canon_brand(b) for b in (ov.get("allowed_brands") or []) if b]
        conds = [canon_brand(b) for b in (ov.get("conditional_brands") or []) if b]
        if not models and not brands:
            continue
        if cat not in order_seq:
            order_seq.append(cat)
        by_cat[cat] = EffectiveRule(
            category=cat,
            allowed_models=models,
            allowed_brands=brands,
            conditional_brands=conds,
            applies_models=[],
            priority_tier=3,
            priority_label="项目强制指定",
            source_name=ov.get("source_note") or "项目强制指定",
            source_clause=ov.get("effective_date") or "",
            notes=ov.get("notes") or "项目级强制指定（优先级高于技术协议与白名单）",
        )

    out: list[EffectiveRule] = []
    for idx, cat in enumerate(order_seq, 1):
        rule = by_cat[cat]
        rule.rule_index = idx
        out.append(rule)
    return out


def _rule_source_label(rule: EffectiveRule) -> str:
    return f"[{rule.priority_label}] {rule.source_name}" + (f"（{rule.source_clause}）" if rule.source_clause else "")


def _rule_allowed_summary(rule: EffectiveRule) -> str:
    parts = []
    if rule.allowed_models:
        parts.append("型号: " + " / ".join(rule.allowed_models))
    if rule.allowed_brands:
        parts.append("品牌: " + " / ".join(rule.allowed_brands))
    if rule.conditional_brands:
        parts.append("需甲方同意: " + " / ".join(rule.conditional_brands))
    return "；".join(parts)


def _node_anc_upper(node: BomNode) -> str:
    parts = list(node.ancestor_descs or []) + list(node.ancestors or []) + list(node.ancestor_models or [])
    return " ".join(parts).upper()


def _node_matches_locator(node: BomNode, category: str, rule: EffectiveRule | None = None) -> bool:
    catalog = get_material_catalog()
    loc = CATEGORY_LOCATORS.get(category)
    desc = node.desc or ""
    desc_u = desc.upper()
    model = node.model or ""
    model_u = model.upper()

    # 强制规则 #4：任何单板类别一律不检测“委外成品板”
    if (category in BOARD_CATEGORIES or "板" in category or "PUCM" in category.upper()) and "委外成品板" in desc:
        return False

    # 通用结构件/虚拟分组排除（仅功率模块/Chopper组件允许“制造模块/组件”，且无型号的虚拟分组不参与电气器件校核）
    if any(ex.upper() in desc_u for ex in _STRUCTURAL_EXCLUDE):
        return False
    if (not model or model == "/") and node.part_no.upper().startswith(("3006", "15")):
        return False

    if not loc:
        if catalog.node_matches_erp_category(node.part_no, desc, category):
            return True
        if any(ex.upper() in desc_u for ex in ACCESSORY_EXCLUDE_KWS):
            return False
        if not category:
            return False
        cat_u = category.upper()
        if cat_u in desc_u:
            return True
        # 支持招投标/采购通用斜杠或括号复合类别（如 "交换机/路由器"、"储能变流器 (PCS)"）
        tokens = [t.strip().upper() for t in re.split(r"[/、,，()（）\s]+", category) if len(t.strip()) >= 2]
        return any(tok in desc_u for tok in tokens)

    anc_u = _node_anc_upper(node)

    if loc.get("model_not_empty") and (not model or model == "/"):
        return False
    if loc.get("desc_none") and any(k.upper() in desc_u for k in loc["desc_none"]):
        return False
    if loc.get("parent_none") and any(k.upper() in anc_u for k in loc["parent_none"]):
        return False

    if loc.get("model_any"):
        if not any(k.upper() in model_u for k in loc["model_any"]):
            return False

    if loc.get("desc_any"):
        desc_hit = any(k.upper() in desc_u for k in loc["desc_any"])
        erp_hit = False
        if not desc_hit and loc.get("erp_cat_any"):
            _, erp_name = catalog.lookup_part_category(node.part_no)
            erp_hit = erp_name.upper() in {e.upper() for e in loc["erp_cat_any"]}
        if not desc_hit and not erp_hit:
            return False

    if loc.get("desc_all_or"):
        combined_u = f"{desc_u} {model_u}"
        # 若该规则本身带具体型号，且当前 BOM 节点直接命中该型号，也视为满足细化条件
        model_direct = False
        if rule and rule.allowed_models and model and model != "/":
            for alt in split_alternatives(model):
                ok, _ = model_matches_allowed(alt, rule.allowed_models)
                if ok:
                    model_direct = True
                    break
        if not model_direct and not any(k.upper() in combined_u for k in loc["desc_all_or"]):
            return False

    if loc.get("parent_any") and not any(k.upper() in anc_u for k in loc["parent_any"]):
        return False

    return True


def _locate_nodes(doc: BomDocument, rule: EffectiveRule) -> list[BomNode]:
    category = rule.category
    hits = [n for n in doc.nodes if n.level > 0 and _node_matches_locator(n, category, rule=rule)]

    # 针对单板类：若规则指定了具体型号且已命中成品板/精确型号，滤除同 BOM 下未烧录制成板或无关杂板，避免误报
    if category in BOARD_CATEGORIES and rule.allowed_models and len(hits) > 0:
        matched_or_same_family = []
        for n in hits:
            alts = split_alternatives(n.model)
            if any(model_matches_allowed(a, rule.allowed_models)[0] for a in alts):
                matched_or_same_family.append(n)
        if matched_or_same_family:
            hits = matched_or_same_family

    # 模型兜底反查：若按类别词未命中任何行，但协议给了明确型号（如控制单板、水冷机、电抗器等），
    # 允许按具体型号精准反查 BOM（排除委外成品板与附件）
    if not hits and rule.allowed_models and category in MODEL_HINT_FALLBACK_CATEGORIES:
        is_board = (category in BOARD_CATEGORIES or "板" in category or "PUCM" in category.upper())
        for n in doc.nodes:
            if n.level <= 0 or not n.model or n.model == "/":
                continue
            d_u = (n.desc or "").upper()
            if is_board and ("委外成品板" in n.desc or "烧录软件" in n.desc):
                continue
            if not is_board and any(ex.upper() in d_u for ex in ("电缆", "线缆", "套件", "标签", "支架", "管路", "软管")):
                continue
            alts = split_alternatives(n.model)
            if any(model_matches_allowed(a, rule.allowed_models)[0] for a in alts):
                hits.append(n)

    # 针对网侧/机侧功率模块的精细区分
    if category == "机侧功率模块" and len(hits) > 1:
        only_650 = [n for n in hits if "650" in (n.model or "") or ("机侧" in (n.desc or "") and "网侧" not in (n.desc or ""))]
        if only_650:
            hits = only_650
    if category == "网侧功率模块" and len(hits) > 1:
        only_grid = [n for n in hits if "750" in (n.model or "") or ("网侧" in (n.desc or "") and "机侧" not in (n.desc or ""))]
        if only_grid:
            hits = only_grid

    return hits


def _make_finding(
    rule: EffectiveRule,
    verdict: str,
    verdict_label: str,
    blocks_archive: bool,
    message: str,
    node: BomNode | None = None,
    rejected: list[str] | None = None,
    passed: list[str] | None = None,
    cond: list[str] | None = None,
    category_override: str | None = None,
) -> CheckFinding:
    if node:
        m_txt = (node.model or "").strip()
        b_txt = (getattr(node, "brand", "") or "").strip()
        if b_txt and m_txt and m_txt != "/":
            display_bm = f"{b_txt} | {m_txt}"
        else:
            display_bm = m_txt if (m_txt and m_txt != "/") else (b_txt or "/")
    else:
        display_bm = ""
    return CheckFinding(
        row=node.row if node else None,
        part_no=node.part_no if node else "",
        parent_summary=node.parent_summary if node else "",
        desc=node.desc if node else "",
        category=category_override or rule.category,
        bom_model=display_bm,
        verdict=verdict,
        verdict_label=verdict_label,
        blocks_archive=blocks_archive,
        rejected_items=rejected or [],
        passed_items=passed or [],
        conditional_items=cond or [],
        message=message,
        allowed_summary=_rule_allowed_summary(rule),
        source_label=_rule_source_label(rule),
        priority_tier=rule.priority_tier,
        req_category=rule.category,
        req_brands=list(rule.allowed_brands),
        req_models=list(rule.allowed_models),
        rule_index=rule.rule_index,
    )


def _evaluate_node(node: BomNode, rule: EffectiveRule) -> CheckFinding:
    """核心底线子集校验：
    1. 若属于“仅厂家要求 + 自研内部型号豁免类”（电感/变压器/CP电阻），直接标记为 EXEMPT（不做校验）。
    2. 有具体允许型号（allowed_models 非空）：按原有型号精准校验逻辑执行（大小写不敏感）。
    3. 仅限定厂家/品牌（allowed_models 为空、allowed_brands 非空）：通过 ERP 物料主数据（物料编码 + 厂家型号/名称）
       匹配厂家简称，并使用中英文+区域简称等价匹配（如 青岛云路=云路特变、宏大=江阴宏大、Schneider=施耐德）。
    """
    catalog = get_material_catalog()
    alts = split_alternatives(node.model)
    explicit_brands = [canon_brand(b) for b in split_alternatives(getattr(node, "brand", "")) if b]
    allowed_brands_set = {canon_brand(b) for b in rule.allowed_brands if b}
    cond_brands_set = {canon_brand(b) for b in rule.conditional_brands if b}

    # 规则 #1 & #8：电感/变压器/CP电阻，无具体型号要求且 BOM 显示为自研内部型号 -> 不做校验
    if not rule.allowed_models and rule.category in INHOUSE_MODEL_EXEMPT_CATEGORIES:
        if alts and all(is_inhouse_model(a) for a in alts):
            return _make_finding(
                rule, "EXEMPT", "不做校验", False,
                f"BOM 显示为自研内部型号（{node.model}）且协议未限定具体型号，按约定不做校验",
                node=node,
            )

    if not alts:
        if explicit_brands and (allowed_brands_set or cond_brands_set):
            bad_b = [b for b in explicit_brands if not brand_in_set(b, allowed_brands_set) and not brand_in_set(b, cond_brands_set)]
            cond_b = [b for b in explicit_brands if brand_in_set(b, cond_brands_set)]
            ok_b = [b for b in explicit_brands if brand_in_set(b, allowed_brands_set) and not brand_in_set(b, cond_brands_set)]
            if bad_b:
                rej = [f"{b}（表格品牌列，品牌不符）" for b in bad_b]
                pas = [f"{b}（表格品牌列）" for b in ok_b]
                msg = f"含不在要求范围内的品牌/供应商，必须剔除：{'、'.join(rej)}"
                if pas:
                    msg += f"（保留项：{'、'.join(pas)}）"
                return _make_finding(rule, "FAIL_REMOVE", "不合格（需剔除）", True, msg, node=node, rejected=rej, passed=pas)
            if cond_b:
                cp = [f"{b}（表格品牌列）" for b in cond_b]
                return _make_finding(rule, "PASS_COND", "需甲方确认", False, f"包含需甲方书面同意的品牌：{'、'.join(cp)}", node=node, cond=cp)
            pas = [f"{b}（表格品牌列）" for b in ok_b]
            return _make_finding(rule, "PASS", "合格", False, f"品牌/供应商匹配通过（{'、'.join(pas)}）", node=node, passed=pas)

        if not rule.allowed_models and (allowed_brands_set or cond_brands_set) and node.part_no:
            p_brands, p_src = catalog.lookup_brands(node.part_no, "", node.desc)
            if p_brands:
                bad_b = [b for b in p_brands if not brand_in_set(b, allowed_brands_set) and not brand_in_set(b, cond_brands_set)]
                cond_b = [b for b in p_brands if brand_in_set(b, cond_brands_set)]
                ok_b = [b for b in p_brands if brand_in_set(b, allowed_brands_set) and not brand_in_set(b, cond_brands_set)]
                if bad_b:
                    rej = [f"编码{node.part_no}（{'/'.join(bad_b)}，{p_src}，品牌不符）"]
                    pas = [f"编码{node.part_no}（{'/'.join(ok_b)}，{p_src}）"] if ok_b else []
                    msg = f"按物料编码匹配到不在允许品牌范围的厂家，必须剔除：{'、'.join(rej)}"
                    if pas:
                        msg += f"（保留项：{'、'.join(pas)}）"
                    return _make_finding(rule, "FAIL_REMOVE", "不合格（需剔除）", True, msg, node=node, rejected=rej, passed=pas)
                if cond_b:
                    cp = [f"编码{node.part_no}（{'/'.join(cond_b)}，{p_src}）"]
                    return _make_finding(rule, "PASS_COND", "需甲方确认", False, f"按物料编码匹配到需甲方书面同意的品牌：{'、'.join(cp)}", node=node, cond=cp)
                pas = [f"编码{node.part_no}（{'/'.join(ok_b)}，{p_src}）"]
                return _make_finding(rule, "PASS", "合格", False, f"按物料编码匹配厂家（{'/'.join(ok_b)}，{p_src}）在允许品牌范围内", node=node, passed=pas)

        return _make_finding(
            rule, "REVIEW", "需人工复核", False,
            "BOM 厂家型号为空或为“/”，且物料库未匹配到对应编码厂家，请人工确认",
            node=node,
        )

    passed: list[str] = []
    cond_passed: list[str] = []
    rejected: list[str] = []
    unknown: list[str] = []

    for alt in alts:
        brands, brand_src = catalog.lookup_brands(node.part_no, alt, node.desc)
        if not brands and explicit_brands:
            brands, brand_src = explicit_brands, "表格品牌列"
        primary_brand = brands[0] if len(brands) == 1 else (infer_brand(alt) or (brands[0] if brands else ""))
        model_ok = False
        if rule.allowed_models:
            model_ok, _ = model_matches_allowed(alt, rule.allowed_models)

        if rule.allowed_models:
            if model_ok:
                cond_hit = [b for b in brands if brand_in_set(b, cond_brands_set)]
                if cond_hit:
                    cond_passed.append(f"{alt}（{'/'.join(cond_hit)}）")
                elif rule.priority_tier == 3 and rule.allowed_brands and primary_brand and not brand_in_set(primary_brand, allowed_brands_set):
                    rejected.append(f"{alt}（品牌 {primary_brand} 不在允许范围）")
                else:
                    passed.append(alt)
            else:
                brand_hint = "/".join(brands) if brands else primary_brand
                rejected.append(f"{alt}" + (f"（品牌:{brand_hint}）" if brand_hint else ""))
        else:
            if not brands:
                unknown.append(alt)
            else:
                bad_b = [b for b in brands if not brand_in_set(b, allowed_brands_set) and not brand_in_set(b, cond_brands_set)]
                cond_b = [b for b in brands if brand_in_set(b, cond_brands_set)]
                ok_b = [b for b in brands if brand_in_set(b, allowed_brands_set) and not brand_in_set(b, cond_brands_set)]
                if bad_b:
                    rejected.append(f"{alt}（{'/'.join(bad_b)}，{brand_src}，品牌不符）")
                    if ok_b:
                        passed.append(f"{alt}（{'/'.join(ok_b)}，{brand_src}）")
                elif cond_b:
                    cond_passed.append(f"{alt}（{'/'.join(cond_b)}，{brand_src}）")
                else:
                    passed.append(f"{alt}（{'/'.join(ok_b)}，{brand_src}）")

    if rejected:
        msg = f"含不在要求范围内的物料，必须剔除：{'、'.join(rejected)}"
        if passed:
            msg += f"（保留项：{'、'.join(passed)}）"
        return _make_finding(rule, "FAIL_REMOVE", "不合格（需剔除）", True, msg, node=node, rejected=rejected, passed=passed, cond=cond_passed)

    if unknown:
        return _make_finding(
            rule, "REVIEW", "需人工复核", False,
            f"物料库与型号词库均未能识别厂家：{'、'.join(unknown)}，请人工核对",
            node=node, passed=passed, cond=cond_passed,
        )

    if cond_passed:
        return _make_finding(
            rule, "PASS_COND", "需甲方确认", False,
            f"包含需甲方书面同意的品牌：{'、'.join(cond_passed)}，归档前请确认已获客户认可或剔除",
            node=node, passed=passed, cond=cond_passed,
        )

    ok_msg = "所有候选型号均在要求范围内" if rule.allowed_models else f"品牌匹配通过（{'、'.join(passed)}）"
    return _make_finding(rule, "PASS", "合格", False, ok_msg, node=node, passed=passed)


def _locate_all_igbt_nodes(doc: BomDocument) -> list[BomNode]:
    """全量筛选 BOM 中所有 IGBT 器件节点（排除绝缘膜、驱动板/制成板、母排、支架等附件）。"""
    catalog = get_material_catalog()
    excl = ("绝缘膜", "制成板", "成品板", "委外成品板", "驱动板", "辅助板", "电缆", "母排", "塑胶件", "金属件", "支架", "散热", "结构套件", "导电套件", "虚拟组件", "钣金件")
    out: list[BomNode] = []
    for n in doc.nodes:
        if n.level <= 0:
            continue
        if (not n.model or n.model == "/") and n.part_no.upper().startswith(("15", "3006")):
            continue
        d_u = (n.desc or "").upper()
        if any(e.upper() in d_u for e in excl):
            continue
        _, erp_cat = catalog.lookup_part_category(n.part_no)
        if "IGBT模块" in d_u or "IGBT MODULE" in d_u or erp_cat == "IGBT":
            out.append(n)
    return out


def _classify_igbt_side(node: BomNode, has_both_650_750: bool) -> str:
    """根据完整父级描述与父级型号判定 IGBT 归属：'Chopper IGBT' | '网侧IGBT' | '机侧IGBT' | 'BOTH' | 'UNKNOWN'。"""
    anc_u = _node_anc_upper(node)
    if any(k in anc_u for k in ("CHOPPER", "斩波", "故障穿越")):
        return "Chopper IGBT"

    has_grid = any(k in anc_u for k in ("网侧", "PFC", "GRID", "整流"))
    has_mach = any(k in anc_u for k in ("机侧", "转子", "ROTOR", "GEN", "逆变"))
    if has_grid and has_mach:
        return "BOTH"
    if has_grid:
        return "网侧IGBT"
    if has_mach:
        return "机侧IGBT"

    return "UNKNOWN"


def _evaluate_igbt_rules(doc: BomDocument, igbt_rules: list[EffectiveRule]) -> list[CheckFinding]:
    """规则 #6：全量筛选 BOM 内所有 IGBT，能从父项明确网侧/机侧/Chopper 的精准填在对应模块上；
    无法从父项筛选出是机侧还是网侧的，一律标黄（REVIEW）必须要求人工复核（若连所有候选规则都不符合则同时标红阻断）。
    """
    igbt_nodes = _locate_all_igbt_nodes(doc)
    by_cat = {r.category: r for r in igbt_rules}
    has_unified = "IGBT" in by_cat and not any(k in by_cat for k in ("网侧IGBT", "机侧IGBT", "Chopper IGBT"))

    has_both_650_750 = False

    findings: list[CheckFinding] = []
    rule_hit_count: dict[str, int] = {r.category: 0 for r in igbt_rules}

    if has_unified:
        r_uni = by_cat["IGBT"]
        for n in igbt_nodes:
            findings.append(_evaluate_node(n, r_uni))
            rule_hit_count["IGBT"] += 1
    else:
        side_rules = [by_cat[k] for k in ("网侧IGBT", "机侧IGBT") if k in by_cat]
        for n in igbt_nodes:
            side = _classify_igbt_side(n, has_both_650_750)
            if side == "Chopper IGBT":
                target_r = by_cat.get("Chopper IGBT") or by_cat.get("IGBT")
                if target_r:
                    findings.append(_evaluate_node(n, target_r))
                    rule_hit_count[target_r.category] += 1
            elif side == "网侧IGBT":
                target_r = by_cat.get("网侧IGBT") or by_cat.get("IGBT")
                if target_r:
                    findings.append(_evaluate_node(n, target_r))
                    rule_hit_count[target_r.category] += 1
            elif side == "机侧IGBT":
                target_r = by_cat.get("机侧IGBT") or by_cat.get("IGBT")
                if target_r:
                    findings.append(_evaluate_node(n, target_r))
                    rule_hit_count[target_r.category] += 1
            elif side == "BOTH":
                matched_any = False
                for sr in side_rules:
                    findings.append(_evaluate_node(n, sr))
                    rule_hit_count[sr.category] += 1
                    matched_any = True
                if not matched_any and "IGBT" in by_cat:
                    findings.append(_evaluate_node(n, by_cat["IGBT"]))
                    rule_hit_count["IGBT"] += 1
            else:
                # side == "UNKNOWN"：无法从父项区分网侧或机侧
                candidates = side_rules or ([by_cat["IGBT"]] if "IGBT" in by_cat else igbt_rules)
                evals = [(cr, _evaluate_node(n, cr)) for cr in candidates]
                # 若所有候选侧规则全部不通过（如 919 BOM 的 500A IGBT 不在任何允许清单内），仍报 FAIL_REMOVE 并提示需确认归属
                if evals and all(ev.verdict == "FAIL_REMOVE" for _, ev in evals):
                    for cr, ev in evals:
                        ev.message = ev.message + "（且无法从父项明确网侧/机侧，请一并复核）"
                        findings.append(ev)
                        rule_hit_count[cr.category] += 1
                else:
                    # 规则 #6 核心：无法从父项筛选出是机侧还是网侧 -> 标黄（REVIEW），必须人工复核！
                    primary_r, primary_ev = evals[0]
                    sub_notes = "；".join(f"{cr.category}:{ev.verdict_label}" for cr, ev in evals)
                    msg = f"无法从父项区分网侧或机侧IGBT，必须人工复核确认所属模块！（当前比对：{sub_notes}；{primary_ev.message}）"
                    findings.append(
                        _make_finding(
                            primary_r, "REVIEW", "需人工复核（IGBT归属待确认）", False, msg,
                            node=n,
                            rejected=primary_ev.rejected_items,
                            passed=primary_ev.passed_items,
                            cond=primary_ev.conditional_items,
                            category_override="IGBT（网/机侧待复核）",
                        )
                    )
                    for cr, _ in evals:
                        rule_hit_count[cr.category] += 1

    # 保证一一对应：若某条 IGBT 规则在 BOM 中未检出任何对应节点，补一条 UNMATCHED
    # （泛"IGBT"规则在存在网侧/机侧/Chopper 细分规则时，行已被细分规则判过，不应再报"未检出"）
    covered_elsewhere = sum(v for k, v in rule_hit_count.items() if k != "IGBT")
    for r in igbt_rules:
        if rule_hit_count.get(r.category, 0) == 0:
            if r.category == "IGBT" and covered_elsewhere > 0:
                findings.append(
                    _make_finding(
                        r, "EXEMPT", "不做校验", False,
                        "该协议的 IGBT 要求已由网侧IGBT/机侧IGBT/Chopper IGBT 细分规则逐行判定，本条不再重复校核",
                    )
                )
                continue
            findings.append(
                _make_finding(
                    r, "UNMATCHED", "未检出", False,
                    "BOM 中未检索到对应 IGBT 物料，请确认本机型是否配置",
                )
            )
    return findings


def run_check(
    doc: BomDocument,
    effective_rules: list[EffectiveRule],
    machine_codes: list[str],
    machine_reason: str,
) -> dict[str, Any]:
    findings: list[CheckFinding] = []
    seen_row_cat: set[tuple[int, str]] = set()

    igbt_cats = {"IGBT", "网侧IGBT", "机侧IGBT", "Chopper IGBT"}
    igbt_rules = [r for r in effective_rules if r.category in igbt_cats]
    other_rules = [r for r in effective_rules if r.category not in igbt_cats]

    # 先执行精细类别再执行泛大类（避免同一 BOM 行既被网侧熔丝检查又被泛熔断器重复检查）
    generic_cats = {"熔断器", "防雷器", "电抗器", "开关电源", "接触器"}
    ordered_others = sorted(other_rules, key=lambda r: (1 if r.category in generic_cats else 0, r.rule_index))
    checked_rows_by_family: dict[str, set[int]] = {}
    cat_family = {
        "网侧熔丝": "熔断器", "软起熔断器": "熔断器", "防雷器回路熔断器": "熔断器", "滤波电容电流保护熔断器": "熔断器", "熔断器": "熔断器",
        "网侧防雷器": "防雷器", "辅变二次侧防雷器": "防雷器", "防雷器": "防雷器",
        "网侧电抗": "电抗器", "机侧电抗": "电抗器", "电抗器": "电抗器",
        "24VDC电源板": "开关电源", "15VDC电源模块": "开关电源", "开关电源": "开关电源",
        "并网接触器": "接触器", "预充电接触器": "接触器", "接触器": "接触器",
    }

    for rule in ordered_others:
        # 规则 #1：端子排 / 接线端子不做校验
        if rule.category in EXEMPT_ALWAYS_CATEGORIES:
            findings.append(
                _make_finding(rule, "EXEMPT", "不做校验", False, "端子排/接线端子按约定不做校验")
            )
            continue

        # 规则 #8：电感/电抗无具体型号、仅有厂家要求 -> 不做校验
        if rule.category in INDUCTOR_CATEGORIES and not rule.allowed_models:
            findings.append(
                _make_finding(rule, "EXEMPT", "不做校验", False, "电感/电抗在协议中无具体型号（仅厂家要求），按规则不做校验")
            )
            continue

        nodes = _locate_nodes(doc, rule)
        fam = cat_family.get(rule.category)
        if rule.category in generic_cats and fam:
            nodes = [n for n in nodes if n.row not in checked_rows_by_family.get(fam, set())]

        if not nodes:
            findings.append(
                _make_finding(
                    rule, "UNMATCHED", "未检出", False,
                    "BOM 中未检索到对应物料，请确认本机型是否配置该器件",
                )
            )
            continue

        for node in nodes:
            key = (node.row, rule.category)
            if key in seen_row_cat:
                continue
            seen_row_cat.add(key)
            findings.append(_evaluate_node(node, rule))
            if fam:
                checked_rows_by_family.setdefault(fam, set()).add(node.row)

    # 统一执行 IGBT 全量筛选与归属判定（规则 #6）
    if igbt_rules:
        findings.extend(_evaluate_igbt_rules(doc, igbt_rules))

    # 按协议规则序号 1-to-1 顺序排列（同规则内按严重度及 BOM 行号排列）
    sev_order = {"FAIL_REMOVE": 0, "PASS_COND": 1, "REVIEW": 2, "PASS": 3, "EXEMPT": 4, "UNMATCHED": 5}
    findings.sort(key=lambda f: (f.rule_index or 9999, sev_order.get(f.verdict, 9), f.row or 99999))

    counts = {
        "FAIL_REMOVE": sum(1 for f in findings if f.verdict == "FAIL_REMOVE"),
        "PASS_COND": sum(1 for f in findings if f.verdict == "PASS_COND"),
        "REVIEW": sum(1 for f in findings if f.verdict == "REVIEW"),
        "PASS": sum(1 for f in findings if f.verdict == "PASS"),
        "EXEMPT": sum(1 for f in findings if f.verdict == "EXEMPT"),
        "UNMATCHED": sum(1 for f in findings if f.verdict == "UNMATCHED"),
        "TOTAL": len(findings),
    }

    return {
        "bom_filename": doc.filename,
        "header_row": doc.header_row,
        "root_part_no": doc.root_part_no,
        "root_desc": doc.root_desc,
        "root_model": doc.root_model,
        "total_bom_rows": doc.total_rows,
        "features": doc.features,
        "machine_codes": machine_codes,
        "machine_reason": machine_reason,
        "can_archive": counts["FAIL_REMOVE"] == 0,
        "counts": counts,
        "findings": [f.__dict__ for f in findings],
    }
