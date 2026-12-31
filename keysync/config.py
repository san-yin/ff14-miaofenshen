# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""配置默认值、sanitize/加载/保存（原子写入），以及以太之光目录/住宅/传送目标解析等纯逻辑。"""

import json
import math
import os
import random

from .common import DEFAULT_GROUND_PLACEHOLDER, DEFAULT_MOVE_KEYS, FOLLOW_WL_SLOTS, GROUND_MACRO_SLOTS, GROUND_PLACEHOLDERS, MOVE_KEY_SLOTS, UI_SCALE_OPTIONS, VK_ESCAPE, VK_F10, VK_F12, VK_F9, VK_G, VK_SPACE, _valid_hotkey, app_dir, format_binding, hotkey_mod_bit, normalize_wl_entry


def sanitize_ui_scale(value):
    try:
        v = float(value)
    except Exception:
        return 1.0
    if v < 0.75 or v > 1.25:
        return 1.0
    return min(UI_SCALE_OPTIONS, key=lambda x: abs(x - v))
def default_config():
    return {
        "hotkey_mods": 0, "hotkey_vk": VK_F9,
        "follow_hotkey_mods": 0, "follow_hotkey_vk": 0,
        "park_hotkey_mods": 0, "park_hotkey_vk": VK_G,
        "follow_macro_mods": 0, "follow_macro_vk": VK_F12,
        "teleport_toggle_hotkey_mods": 0, "teleport_toggle_hotkey_vk": VK_F10,
        "follow_whitelist": [],
        "move_keys": list(DEFAULT_MOVE_KEYS),
        "auto_resume": True,
        "ground_macros": [],
        "ui_scale": 1.0,
        "calib_enabled": True,
        "calib_strategy": "hybrid",
        "calib_deviation": 3.0,
        "calib_camera_enabled": True,
        "calib_camera_yaw_trigger_deg": 15.0,
        "calib_camera_yaw_dead_deg": 5.0,
        "calib_camera_pitch_trigger_deg": 20.0,
        "calib_camera_pitch_dead_deg": 7.0,
        "calib_camera_dist_trigger_pct": 35.0,
        "calib_camera_dist_dead_pct": 12.0,
        "auto_start_sync": False,
        "teleport_auto": False,
        "teleport_mods": 0,
        "teleport_vk": 0,
        "teleport_unlocked": [],
        "teleport_housing": [],
        "teleport_profiles": {},
        "teleport_main_name": "",
        "teleport_alt_name": "",
        "teleport_bidirectional": True,
        "auto_accept_party_invite": True,
        "auto_accept_teleport_invite": True,
        "auto_accept_teleport_local_only": False,
        "auto_confirm_enter_duty": False,
        "auto_leave_duty": False,
        "leave_duty_menu_mods": 0,
        "leave_duty_menu_vk": 0x55,  # 默认 U：游戏默认“任务搜索器/任务菜单”键
        "auto_action_delay_mode": "immediate",
        "auto_action_delay_seconds": 3,
        "perception_enabled": False,  # 只读感知后台观测（默认关；只写诊断日志，不影响同步）
    }


CALIB_STRATEGIES = ("hybrid", "direct")
CALIB_DEFAULT_DEVIATION = 3.0
CALIB_STRATEGY_LABELS = {"hybrid": "智能（远距沿轨迹）", "direct": "仅直线纠偏"}
CALIB_LABEL_TO_STRATEGY = {v: k for k, v in CALIB_STRATEGY_LABELS.items()}


def normalize_calib_strategy(value):
    """距离策略：hybrid=智能（近距直线/远距沿主号轨迹），direct=仅直线纠偏。"""
    return value if value in CALIB_STRATEGIES else "hybrid"


def sanitize_calib_deviation(value):
    try:
        v = float(value)
    except Exception:
        return CALIB_DEFAULT_DEVIATION
    if v < 1.5 or v > 10.0:
        return CALIB_DEFAULT_DEVIATION
    return round(v, 2)


# 自动应答（同意邀请 / 确认进入副本 / 自动退本）共用的延迟执行模式：
# immediate=立即（默认）；fixed=固定等待 N 秒；random=每次新事件随机 1~10 秒。
AUTO_DELAY_MODES = ("immediate", "fixed", "random")
AUTO_DELAY_MODES_LABELS = {"immediate": "立即执行", "fixed": "固定等待", "random": "随机等待"}
AUTO_DELAY_LABEL_TO_MODE = {v: k for k, v in AUTO_DELAY_MODES_LABELS.items()}
AUTO_DELAY_DEFAULT_SECONDS = 3
AUTO_DELAY_MIN_SECONDS = 1
AUTO_DELAY_MAX_SECONDS = 10


def sanitize_auto_delay_mode(value):
    """延迟模式：非法值一律回落到立即执行，旧配置没有该键时也走这里。"""
    return value if value in AUTO_DELAY_MODES else "immediate"


def sanitize_auto_delay_seconds(value):
    """延迟秒数：只接受 1~10 的整数（无小数点），非法/越界回落默认值。"""
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return AUTO_DELAY_DEFAULT_SECONDS
    if v < AUTO_DELAY_MIN_SECONDS or v > AUTO_DELAY_MAX_SECONDS:
        return AUTO_DELAY_DEFAULT_SECONDS
    return v


def auto_delay_seconds_for(mode, seconds, rng=None):
    """按当前模式算出本次事件需要等待的秒数：立即=0；固定=配置整数；随机=1~10 抽一次。"""
    m = sanitize_auto_delay_mode(mode)
    if m == "immediate":
        return 0.0
    if m == "fixed":
        return float(sanitize_auto_delay_seconds(seconds))
    rng = rng or random
    return float(rng.randint(AUTO_DELAY_MIN_SECONDS, AUTO_DELAY_MAX_SECONDS))


# 镜头/相机距离校准：阈值单位分别为“度”和“百分比”，触发阈值必须大于结束死区。
# 这些键只作为内部默认值/兼容位，不暴露到界面（稳定版按实测合理值直接生效）。
CALIB_CAMERA_LIMITS = {
    "calib_camera_yaw_trigger_deg": (15.0, 2.0, 60.0),
    "calib_camera_yaw_dead_deg": (5.0, 0.5, 54.0),
    "calib_camera_pitch_trigger_deg": (20.0, 3.0, 80.0),
    "calib_camera_pitch_dead_deg": (7.0, 0.5, 72.0),
    "calib_camera_dist_trigger_pct": (35.0, 3.0, 100.0),
    "calib_camera_dist_dead_pct": (12.0, 1.0, 90.0),
}
CALIB_CAMERA_PAIRS = (
    ("calib_camera_yaw_trigger_deg", "calib_camera_yaw_dead_deg"),
    ("calib_camera_pitch_trigger_deg", "calib_camera_pitch_dead_deg"),
    ("calib_camera_dist_trigger_pct", "calib_camera_dist_dead_pct"),
)


def sanitize_calib_camera_value(key, value):
    """单个镜头校准阈值：非法值回落到该键默认值，返回 (值, 是否合法)。"""
    default, lo, hi = CALIB_CAMERA_LIMITS[key]
    try:
        v = float(value)
    except Exception:
        return default, False
    if not math.isfinite(v) or v < lo or v > hi:
        return default, False
    return round(v, 2), True


def sanitize_calib_camera_pair(trigger_key, dead_key, trigger, dead):
    """触发阈值与结束死区成对校验：死区必须明显小于触发阈值，否则按默认比例回退。"""
    t, t_ok = sanitize_calib_camera_value(trigger_key, trigger)
    d, d_ok = sanitize_calib_camera_value(dead_key, dead)
    if d >= t:
        d = round(t * 0.5, 2)
        d_ok = False
    return t, d, (t_ok and d_ok)


def sanitize_whitelist(values):
    """校验跟随模式白名单：固定最多 5 个槽位，每槽为 (mods, vk)，(0,0) 表示空槽；
    支持单键或 Ctrl/Alt/Shift 组合键（如 Ctrl+Space）；去重（重复槽置空），保留槽位顺序。"""
    out = []
    try:
        for v in list(values)[:FOLLOW_WL_SLOTS]:
            entry = normalize_wl_entry(v)
            if entry in out:
                entry = (0, 0)
            out.append(entry)
    except Exception:
        pass
    return out


def normalize_move_key(value):
    """规范化单个移动键 vk：0 表示空槽；排除修饰键与空格（空格固定放行）。"""
    try:
        vk = int(value)
    except Exception:
        return 0
    if not (1 <= vk <= 0xFF) or hotkey_mod_bit(vk) or vk == VK_SPACE:
        return 0
    return vk


def sanitize_move_keys(values):
    """校验移动键：固定 4 个方向槽位（前/后/左/右），0 表示空槽；去重并保留顺序。"""
    if not isinstance(values, (list, tuple)):
        return list(DEFAULT_MOVE_KEYS)
    out = []
    try:
        for v in list(values)[:MOVE_KEY_SLOTS]:
            vk = normalize_move_key(v)
            if vk and vk in out:
                vk = 0
            out.append(vk)
    except Exception:
        pass
    while len(out) < MOVE_KEY_SLOTS:
        out.append(0)
    return out


def default_ground_slot():
    """单个场地技能宏槽位的默认结构；vk=0 表示空槽（未绑定键位）。"""
    return {
        "label": "",
        "mods": 0,
        "vk": 0,
        "placeholder": DEFAULT_GROUND_PLACEHOLDER,
        "passthrough": True,
    }


def normalize_ground_placeholder(value):
    """规范化占位符：允许 t、attack1~attack8、2~8；兼容 <t>/<attack1> 写法，非法值回退 t。"""
    if not isinstance(value, str):
        return DEFAULT_GROUND_PLACEHOLDER
    s = value.strip().strip("<>").strip().lower()
    return s if s in GROUND_PLACEHOLDERS else DEFAULT_GROUND_PLACEHOLDER


def normalize_ground_slot(entry):
    """把单个场地技能宏槽位规范化为 dict；键位非法时按空槽处理（vk=0）。"""
    slot = default_ground_slot()
    if not isinstance(entry, dict):
        return slot
    label = entry.get("label", "")
    if isinstance(label, str):
        slot["label"] = label.strip().replace('"', "").replace("\n", " ").replace("\r", " ")[:24]
    try:
        mods = int(entry.get("mods", 0)) & 7
        vk = int(entry.get("vk", 0))
    except Exception:
        mods, vk = 0, 0
    if not (1 <= vk <= 0xFF) or hotkey_mod_bit(vk) or vk == VK_ESCAPE:
        mods, vk = 0, 0
    slot["mods"], slot["vk"] = mods, vk
    slot["placeholder"] = normalize_ground_placeholder(entry.get("placeholder", DEFAULT_GROUND_PLACEHOLDER))
    pt = entry.get("passthrough", True)
    slot["passthrough"] = pt if isinstance(pt, bool) else True
    return slot


def sanitize_ground_macros(values):
    """校验场地技能宏槽位：最多 8 个，每槽为 dict；键位重复时后者置空（vk=0），保留顺序。"""
    out = []
    try:
        for v in list(values)[:GROUND_MACRO_SLOTS]:
            slot = normalize_ground_slot(v)
            if slot["vk"]:
                key = (slot["mods"], slot["vk"])
                if any(s["vk"] and (s["mods"], s["vk"]) == key for s in out):
                    slot["mods"], slot["vk"] = 0, 0
            out.append(slot)
    except Exception:
        pass
    return out


# -------------------- 跨图自动传送：国服以太之光目录与列表解析 --------------------
# 数据来源：国服数据表 Aetheryte / Map / PlaceName，按游戏内 Order 字段排序；
# 元组字段：(排序, 目录ID, 以太之光名, 地区, 所在地图名, MapId, TerritoryTypeId)。
AETHERITE_CATALOG = [
    (1, 8, '利姆萨·罗敏萨下层甲板', '拉诺西亚', '利姆萨·罗敏萨下层甲板', 12, 129),
    (2, 52, '盛夏农庄', '拉诺西亚', '中拉诺西亚', 15, 134),
    (3, 10, '莫拉比造船厂', '拉诺西亚', '拉诺西亚低地', 16, 135),
    (4, 11, '太阳海岸', '拉诺西亚', '东拉诺西亚', 17, 137),
    (5, 12, '葡萄酒港', '拉诺西亚', '东拉诺西亚', 17, 137),
    (6, 13, '雨燕塔殖民地', '拉诺西亚', '西拉诺西亚', 18, 138),
    (7, 14, '小麦酒港', '拉诺西亚', '西拉诺西亚', 18, 138),
    (8, 15, '石绿湖营地', '拉诺西亚', '拉诺西亚高地', 19, 139),
    (9, 16, '瞭望阵营地', '拉诺西亚', '拉诺西亚外地', 30, 180),
    (10, 55, '狼狱停船场', '拉诺西亚', '狼狱停船场', 51, 250),
    (21, 2, '格里达尼亚新街', '黑衣森林', '格里达尼亚新街', 2, 132),
    (22, 3, '弯枝牧场', '黑衣森林', '黑衣森林中央林区', 4, 148),
    (23, 4, '霍桑山寨', '黑衣森林', '黑衣森林东部林区', 5, 152),
    (24, 5, '石场水车', '黑衣森林', '黑衣森林南部林区', 6, 153),
    (25, 6, '恬静路营地', '黑衣森林', '黑衣森林南部林区', 6, 153),
    (26, 7, '秋瓜浮村', '黑衣森林', '黑衣森林北部林区', 7, 154),
    (41, 9, '乌尔达哈现世回廊', '萨纳兰', '乌尔达哈现世回廊', 13, 130),
    (42, 17, '地平关', '萨纳兰', '西萨纳兰', 20, 140),
    (43, 53, '黑尘驿站', '萨纳兰', '中萨纳兰', 21, 141),
    (44, 18, '枯骨营地', '萨纳兰', '东萨纳兰', 22, 145),
    (45, 19, '小阿拉米格', '萨纳兰', '南萨纳兰', 23, 146),
    (46, 20, '遗忘绿洲', '萨纳兰', '南萨纳兰', 23, 146),
    (47, 21, '蓝雾营地', '萨纳兰', '北萨纳兰', 24, 147),
    (48, 22, '青磷精炼所', '萨纳兰', '北萨纳兰', 24, 147),
    (49, 62, '金碟游乐场', '萨纳兰', '金碟游乐场', 196, 144),
    (61, 70, '伊修加德基础层', '库尔札斯', '伊修加德基础层', 218, 418),
    (62, 23, '巨龙首营地', '库尔札斯', '库尔札斯中央高地', 53, 155),
    (63, 71, '隼巢', '库尔札斯', '库尔札斯西部高地', 211, 397),
    (81, 72, '云顶营地', '阿巴拉提亚', '阿巴拉提亚云海', 215, 401),
    (82, 73, '尊杜集落', '阿巴拉提亚', '阿巴拉提亚云海', 215, 401),
    (83, 74, '螺旋港', '阿巴拉提亚', '魔大陆阿济兹拉', 216, 402),
    (84, 75, '田园郡', '龙堡', '田园郡', 257, 478),
    (85, 76, '尾羽集落', '龙堡', '龙堡参天高地', 212, 398),
    (86, 77, '不洁三塔', '龙堡', '龙堡参天高地', 212, 398),
    (87, 78, '莫古力之家', '龙堡', '翻云雾海', 214, 400),
    (88, 79, '天极白垩宫', '龙堡', '翻云雾海', 214, 400),
    (101, 104, '神拳痕', '基拉巴尼亚', '神拳痕', 366, 635),
    (102, 98, '帝国东方堡', '基拉巴尼亚', '基拉巴尼亚边区', 367, 612),
    (103, 99, '对等石', '基拉巴尼亚', '基拉巴尼亚边区', 367, 612),
    (104, 100, '阿拉加纳', '基拉巴尼亚', '基拉巴尼亚山区', 368, 620),
    (105, 101, '阿拉基利', '基拉巴尼亚', '基拉巴尼亚山区', 368, 620),
    (106, 102, '天营门', '基拉巴尼亚', '基拉巴尼亚湖区', 369, 621),
    (107, 103, '阿拉米格人居住区', '基拉巴尼亚', '基拉巴尼亚湖区', 369, 621),
    (121, 111, '黄金港', '远东之国', '黄金港', 370, 628),
    (122, 105, '碧玉水', '奥萨德', '红玉海', 371, 613),
    (123, 106, '自凝岛', '奥萨德', '红玉海', 371, 613),
    (124, 107, '茨菰村', '奥萨德', '延夏', 354, 614),
    (125, 108, '烈士庵', '奥萨德', '延夏', 354, 614),
    (126, 109, '重逢集市', '奥萨德', '太阳神草原', 372, 622),
    (127, 110, '晨曦王座', '奥萨德', '太阳神草原', 372, 622),
    (128, 128, '朵洛衣楼', '奥萨德', '太阳神草原', 372, 622),
    (129, 127, '多玛飞地', '奥萨德', '多玛飞地', 463, 759),
    (141, 183, '拉札罕', '伊尔萨巴德', '拉札罕', 694, 963),
    (142, 169, '新港', '伊尔萨巴德', '萨维奈岛', 696, 957),
    (143, 170, '代米尔遗烈乡', '伊尔萨巴德', '萨维奈岛', 696, 957),
    (144, 171, '波洛伽护法村', '伊尔萨巴德', '萨维奈岛', 696, 957),
    (145, 172, '碎璃营地', '伊尔萨巴德', '加雷马', 697, 958),
    (146, 173, '第三站', '伊尔萨巴德', '加雷马', 697, 958),
    (161, 216, '图莱尤拉', '尤卡图拉尔', '图莱尤拉', 855, 1185),
    (162, 200, '瓦丘恩佩洛', '尤卡图拉尔', '奥阔帕恰山', 857, 1187),
    (163, 201, '沃拉的回响', '尤卡图拉尔', '奥阔帕恰山', 857, 1187),
    (164, 202, '哈努聚落', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (165, 203, '朋友的灯火', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (166, 204, '土陶郡', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (167, 238, '水果码头', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (168, 205, '红豹村', '尤卡图拉尔', '亚克特尔树海', 859, 1189),
    (169, 206, '玛穆克', '尤卡图拉尔', '亚克特尔树海', 859, 1189),
    (170, 217, '九号解决方案', '萨卡图拉尔', '九号解决方案', 856, 1186),
    (171, 207, '胡萨塔伊驿镇', '萨卡图拉尔', '夏劳尼荒野', 860, 1190),
    (172, 208, '谢申内青磷泉', '萨卡图拉尔', '夏劳尼荒野', 860, 1190),
    (173, 209, '美花黑泽恩', '萨卡图拉尔', '夏劳尼荒野', 860, 1190),
    (174, 210, '亚斯拉尼站', '萨卡图拉尔', '遗产之地', 861, 1191),
    (175, 211, '边郊镇', '萨卡图拉尔', '遗产之地', 861, 1191),
    (176, 212, '雷转质矿场', '萨卡图拉尔', '遗产之地', 861, 1191),
    (201, 133, '水晶都', '诺弗兰特', '水晶都', 497, 819),
    (202, 134, '游末邦', '诺弗兰特', '游末邦', 555, 820),
    (203, 132, '乔布要塞', '诺弗兰特', '雷克兰德', 491, 813),
    (204, 136, '奥斯塔尔严命城', '诺弗兰特', '雷克兰德', 491, 813),
    (205, 137, '滞潮村', '诺弗兰特', '珂露西亚岛', 492, 814),
    (206, 138, '工匠村', '诺弗兰特', '珂露西亚岛', 492, 814),
    (207, 139, '图姆拉村', '诺弗兰特', '珂露西亚岛', 492, 814),
    (208, 140, '鼹灵集市', '诺弗兰特', '安穆·艾兰', 493, 815),
    (209, 161, '上路客店', '诺弗兰特', '安穆·艾兰', 493, 815),
    (210, 141, '络尾聚落', '诺弗兰特', '安穆·艾兰', 493, 815),
    (211, 144, '群花馆', '诺弗兰特', '伊尔美格', 494, 816),
    (212, 145, '普拉恩尼茸洞', '诺弗兰特', '伊尔美格', 494, 816),
    (213, 146, '云村', '诺弗兰特', '伊尔美格', 494, 816),
    (214, 142, '蛇行枝', '诺弗兰特', '拉凯提卡大森林', 495, 817),
    (215, 143, '法诺村', '诺弗兰特', '拉凯提卡大森林', 495, 817),
    (216, 147, '鳍人潮池', '诺弗兰特', '黑风海', 496, 818),
    (217, 148, '马克连萨斯广场', '诺弗兰特', '黑风海', 496, 818),
    (221, 24, '丧灵钟', '摩杜纳', '摩杜纳', 25, 156),
    (222, 182, '旧萨雷安', '北洋地域', '旧萨雷安', 693, 962),
    (223, 166, '公堂保管院', '北洋地域', '迷津', 695, 956),
    (224, 167, '小萨雷安', '北洋地域', '迷津', 695, 956),
    (225, 168, '无路总部', '北洋地域', '迷津', 695, 956),
    (226, 174, '泪湾', '星外天域', '叹息海', 698, 959),
    (227, 175, '最佳威兔洞', '星外天域', '叹息海', 698, 959),
    (228, 179, '半途终旅', '星外天域', '天外天垓', 699, 960),
    (229, 180, '异亚村落', '星外天域', '天外天垓', 699, 960),
    (230, 181, '奥密克戎基地', '星外天域', '天外天垓', 699, 960),
    (231, 176, '醒悟天测园', '古代世界', '厄尔庇斯', 700, 961),
    (232, 177, '十二奇园', '古代世界', '厄尔庇斯', 700, 961),
    (233, 178, '创作者之家', '古代世界', '厄尔庇斯', 700, 961),
    (234, 213, '地场节点·忆', '无失世界', '活着的记忆', 862, 1192),
    (235, 214, '地场节点·火', '无失世界', '活着的记忆', 862, 1192),
    (236, 215, '地场节点·风', '无失世界', '活着的记忆', 862, 1192),
]
AETHERITE_BY_ID = {item[1]: item for item in AETHERITE_CATALOG}
AETHERITE_MAP_IDS = {item[5] for item in AETHERITE_CATALOG}
# 开阔地图（主城/野外）territory 集合：以太之光目录覆盖的地区。
# 不在集合内的 territory（副本/室内/特殊场景）按“受限空间”处理——相机距离更容易被地形压近，
# 距离校准用更严格的阈值。零维护：新增副本不需要更新任何表。
OPEN_WORLD_TERRITORIES = frozenset(item[6] for item in AETHERITE_CATALOG)


def is_open_world_territory(territory):
    """territory 是否属于开阔地图；读不到或不在目录内一律按受限空间处理。"""
    try:
        return int(territory) in OPEN_WORLD_TERRITORIES
    except (TypeError, ValueError):
        return False


def is_duty_territory(territory):
    """是否副本区域：既不是开阔地图，也不是住宅区（住宅区虽受限，但仍允许自动传送/校准）。"""
    try:
        t = int(territory)
    except (TypeError, ValueError):
        return False
    if not t:
        return False
    return t not in OPEN_WORLD_TERRITORIES and t not in HOUSING_TERRITORY_WARDS


# 四大主城各只有一座可传送的以太之光，另一侧街区没有（海都上层甲板、森都旧街、沙都来生回廊、伊修加德砥柱层）。
# 同城街区回退表：无以太之光的 MapId -> 同城有以太之光的 MapId，自动传送改为传到后者。
CITY_BLOCK_FALLBACK = {
    11: 12,    # 利姆萨·罗敏萨上层甲板 -> 下层甲板
    3: 2,      # 格里达尼亚旧街 -> 新街
    14: 13,    # 乌尔达哈来生回廊 -> 现世回廊
    219: 218,  # 伊修加德砥柱层 -> 基础层
}
CITY_BLOCK_NAMES = {
    11: "利姆萨·罗敏萨上层甲板", 12: "利姆萨·罗敏萨下层甲板",
    3: "格里达尼亚旧街", 2: "格里达尼亚新街",
    14: "乌尔达哈来生回廊", 13: "乌尔达哈现世回廊",
    219: "伊修加德砥柱层", 218: "伊修加德基础层",
}


def city_block_group(map_id):
    """返回该地图所属主城的街区组（两元组），不属于任何一组时返回空元组。"""
    try:
        m = int(map_id or 0)
    except Exception:
        return ()
    for no_aetheryte, with_aetheryte in CITY_BLOCK_FALLBACK.items():
        if m in (no_aetheryte, with_aetheryte):
            return (no_aetheryte, with_aetheryte)
    return ()


def maps_share_city(map_a, map_b):
    """两张地图是否属于同一主城的不同街区（如海都上层甲板与下层甲板）。"""
    try:
        b = int(map_b or 0)
    except Exception:
        return False
    group = city_block_group(map_a)
    return bool(group) and b in group
# 静态以太之光在地图上的位置近似值（目录ID -> (地图 SizeFactor, Aetherstream X, Aetherstream Y)）；
# 用于同地图有多个以太之光时挑离主号最近的一个；新版本部分条目数据为 0，此时退回列表顺序第一个。
AETHERITE_COORDS = {
    2: (200, 1560, 720), 3: (100, 1540, 820), 4: (100, 1700, 820), 5: (100, 1580, 920), 6: (100, 1520, 980), 7: (100, 1400, 720),
    8: (200, 640, 1200), 9: (200, 1260, 1380), 10: (100, 780, 1220), 11: (100, 820, 1120), 12: (100, 780, 1040), 13: (100, 600, 1100),
    14: (100, 540, 1100), 15: (100, 760, 1000), 16: (100, 680, 960), 17: (100, 1120, 1260), 18: (100, 1360, 1210), 19: (100, 1360, 1340),
    20: (100, 1360, 1440), 21: (100, 1280, 1160), 22: (100, 1260, 1100), 23: (100, 1180, 580), 24: (100, 1240, 860), 52: (100, 700, 1170),
    53: (100, 1290, 1230), 55: (400, 600, 1240), 62: (400, 1320, 1480), 70: (200, 1150, 450), 71: (95, 1000, 400), 72: (95, 1450, 300),
    73: (95, 1450, 260), 74: (95, 1300, 230), 75: (400, 550, 430), 76: (95, 700, 400), 77: (95, 650, 400), 78: (95, 600, 350),
    79: (95, 580, 340), 98: (100, 1984, 777), 99: (100, 2116, 870), 100: (100, 2323, 768), 101: (100, 2270, 952), 102: (100, 2459, 829),
    103: (100, 2632, 925), 104: (200, 2171, 745), 105: (100, 10501, 388), 106: (100, 10463, 358), 107: (100, 10231, 460), 108: (100, 10207, 420),
    109: (100, 10357, 234), 110: (100, 10291, 174), 111: (200, 10900, 630), 127: (400, 10231, 460), 128: (100, 10291, 174), 132: (100, 554, 10487),
    133: (200, 623, 10560), 134: (200, 170, 10562), 136: (100, 347, 10462), 137: (100, 254, 10430), 138: (100, 126, 10440), 139: (100, 100, 10303),
    140: (100, 696, 10737), 141: (100, 589, 10740), 142: (100, 475, 10224), 143: (100, 544, 10157), 144: (100, 717, 10344), 145: (100, 755, 10152),
    146: (100, 818, 10176), 147: (100, 333, 10723), 148: (100, 202, 10776), 161: (100, 713, 10772),
}
HOUSING_WARDS = (
    ("海雾村", 72),
    ("薰衣草苗圃", 82),
    ("高脚孤丘", 83),
    ("白银乡", 364),
    ("穹顶皓天", 679),
)
HOUSING_WARD_TO_MAP = {name: map_id for name, map_id in HOUSING_WARDS}
HOUSING_MAP_NAMES = {map_id: name for name, map_id in HOUSING_WARDS}
# 冒险者住宅区分组固定 5 个槽位（公寓 / 个人房屋 / 部队房屋 / 共享房屋 1 / 共享房屋 2），
# 按游戏内列表从上到下排列；槽位 key 同时作为配置里的 type。
HOUSING_SLOTS = (
    ("apartment", "公寓", "公寓"),
    ("personal", "个人房屋", "个人房屋"),
    ("fc", "部队房屋", "部队房屋"),
    ("shared1", "共享房屋 1", "共享房屋"),
    ("shared2", "共享房屋 2", "共享房屋"),
)
HOUSING_SLOT_KEYS = tuple(item[0] for item in HOUSING_SLOTS)
HOUSING_TYPE_LABELS = {item[0]: item[2] for item in HOUSING_SLOTS}


def resolve_fc_house_teleport(main_housing, entries, target_owned):
    """房区传送（一期仅部队房）：大号当前房屋门牌与小号名下部队房精确匹配后，
    在小号 TeleportList 中选中部队房屋条目；门牌不一致或不在房屋旁则返回不传送原因。"""
    total = len(entries or [])
    if not isinstance(main_housing, dict):
        return None, -1, total, "自动传送跳过：控制角色不在住宅区"
    try:
        main_key = (int(main_housing.get("territory") or 0),
                    int(main_housing.get("ward") or 0),
                    int(main_housing.get("plot") or 0))
    except Exception:
        return None, -1, total, "自动传送跳过：无法读取控制角色房屋门牌"
    if not all(main_key):
        return None, -1, total, "自动传送跳过：控制角色不在有效房屋门口/屋内（不传送）"
    fc = (target_owned or {}).get("fc")
    if not fc:
        return None, -1, total, "自动传送跳过：小号名下没有部队房屋（不传送）"
    try:
        fc_key = (int(fc.get("territory") or 0), int(fc.get("ward") or 0), int(fc.get("plot") or 0))
    except Exception:
        fc_key = (0, 0, 0)
    if fc_key != main_key:
        return None, -1, total, "自动传送跳过：主号所在房屋与小号名下部队房不在同一区/门牌（不传送）"
    for info in entries or []:
        h = describe_teleport_housing_info(info)
        if not h or h.get("base") != "fc" or h.get("territory") != main_key[0]:
            continue
        # TeleportInfo 0x10 处还带完整 HouseId；有则再核对一次门牌，避免列表/缓存元数据不一致
        info_house_key = info.get("house_key") if isinstance(info, dict) else None
        if info_house_key and tuple(info_house_key) != main_key:
            continue
        try:
            idx = int(info.get("index") or 0)
        except Exception:
            continue
        label = "%s 部队房屋（第%d区%d号）" % (h.get("ward") or "住宅区", main_key[1], main_key[2])
        entry = {
            "key": "L%d" % idx, "label": label, "zone": "",
            "region": "冒险者住宅区", "map_id": h["map_id"], "territory": h["territory"],
            "order": -100000 + idx, "custom": True, "type": "fc", "ward": h.get("ward", ""),
        }
        return entry, idx, total, ""
    return None, -1, total, "自动传送跳过：小号传送列表中没有部队房屋条目（不传送）"


def format_aetherite_entry(entry):
    """把可见列表条目格式化为界面/日志文本。"""
    label = entry.get("label") or entry.get("name") or "?"
    zone = entry.get("zone") or ""
    if entry.get("custom"):
        return "%s（住宅条目%s）" % (label, (" · 地图 %s" % entry.get("map_id")) if entry.get("map_id") else "")
    if zone and zone != label:
        return "%s（%s）" % (label, zone)
    return label


def build_teleport_visible_list(unlocked_ids, housing):
    """按游戏内顺序生成小号可见传送列表：冒险者住宅区自定义条目在前，静态目录按 Order 排列。"""
    out = []
    for idx, h in enumerate(housing or []):
        if not isinstance(h, dict):
            continue
        label = str(h.get("label", "") or "").strip()
        if not label:
            continue
        try:
            map_id = int(h.get("map_id", 0) or 0)
        except Exception:
            map_id = 0
        out.append({
            "key": "H%d" % idx,
            "label": label,
            "type": h.get("type", ""),
            "ward": h.get("ward", ""),
            "zone": "",
            "region": "冒险者住宅区",
            "map_id": map_id,
            "territory": 0,
            "order": -100000 + idx,
            "custom": True,
        })
    unlocked = set()
    try:
        unlocked = {int(v) for v in (unlocked_ids or [])}
    except Exception:
        pass
    for order, aid, name, region, zone, map_id, territory in AETHERITE_CATALOG:
        if aid in unlocked:
            coord = AETHERITE_COORDS.get(aid)
            out.append({
                "key": aid,
                "id": aid,
                "label": name,
                "zone": zone,
                "region": region,
                "map_id": map_id,
                "territory": territory,
                "order": order,
                "size_factor": coord[0] if coord else 100,
                "aether_x": coord[1] if coord else 0,
                "aether_y": coord[2] if coord else 0,
                "custom": False,
            })
    return out


def _teleport_entry_matches_main(entry, main_map, main_terr):
    try:
        e_map = int(entry.get("map_id") or 0)
        e_terr = int(entry.get("territory") or 0)
    except Exception:
        return False
    return bool((e_map and e_map == main_map) or (e_terr and e_terr == main_terr))


def teleport_entry_matches_map(entry, map_id, terr):
    """校验角色是否已落在该传送条目所在地图（落地校验用）。

    与控制角色的地图无关：同城街区回退时（如主号在上层甲板、条目是下层甲板），
    必须按条目自身的地图判断是否到达，否则会误报落点不符。
    """
    if not isinstance(entry, dict):
        return False
    try:
        e_map = int(entry.get("map_id") or 0)
        e_terr = int(entry.get("territory") or 0)
        m = int(map_id or 0)
        t = int(terr or 0)
    except Exception:
        return False
    return bool((e_map and m and e_map == m) or (e_terr and t and e_terr == t))


def resolve_teleport_target(main_snap, unlocked_ids, housing):
    """根据主号地图在主号附近找小号可见的传送目标；返回 (条目, 序号, 可见列表, 失败原因)。"""
    visible = build_teleport_visible_list(unlocked_ids, housing)
    if not visible:
        return None, -1, visible, "自动传送不可用：小号传送列表为空（请先在自动传送设置中勾选已解锁以太之光/填写住宅条目）"
    try:
        main_map = int(main_snap.get("map_id") or 0)
        main_terr = int(main_snap.get("territory") or 0)
    except Exception:
        return None, -1, visible, "自动传送暂停：无法读取主号地图信息"
    matches = [(idx, entry) for idx, entry in enumerate(visible)
               if _teleport_entry_matches_main(entry, main_map, main_terr)]
    if matches:
        if len(matches) > 1:
            pos = main_snap.get("pos")
            scored = []
            if pos and len(pos) >= 3:
                for idx, entry in matches:
                    dist = _teleport_entry_distance(entry, pos)
                    if dist is not None:
                        scored.append((dist, idx, entry))
            if scored:
                scored.sort(key=lambda item: (item[0], item[1]))
                _dist, idx, entry = scored[0]
                return entry, idx, visible, ""
        idx, entry = matches[0]
        return entry, idx, visible, ""
    # 同城街区回退：主号在无以太之光的街区（如海都上层甲板）时，改传同城有以太之光的街区
    fallback_map = CITY_BLOCK_FALLBACK.get(main_map)
    if fallback_map:
        fb_matches = [(idx, entry) for idx, entry in enumerate(visible)
                      if not entry.get("custom") and int(entry.get("map_id") or 0) == fallback_map]
        if fb_matches:
            idx, entry = fb_matches[0]
            entry = dict(entry)
            entry["fallback_from"] = main_map
            return entry, idx, visible, ""
    if main_map in HOUSING_MAP_NAMES:
        return None, -1, visible, "自动传送暂停：主号在住宅区（%s，地图 ID %d），小号可见列表中没有对应住宅条目" % (
            HOUSING_MAP_NAMES.get(main_map, "住宅区"), main_map)
    if fallback_map:
        return None, -1, visible, "自动传送暂停：主号在%s（地图 ID %d，无以太之光），小号可见列表未勾选%s的以太之光" % (
            CITY_BLOCK_NAMES.get(main_map, "同城街区"), main_map,
            CITY_BLOCK_NAMES.get(fallback_map, "同城街区"))
    if main_map not in AETHERITE_MAP_IDS:
        return None, -1, visible, "自动传送暂停：主号所在地图 ID %d 没有可用以太之光（可能在副本内）" % main_map
    return None, -1, visible, "自动传送暂停：主号地图 ID %d 有以太之光，但小号可见列表未勾选对应条目" % main_map


def describe_teleport_housing_info(info):
    """把 TeleportInfo（住宅条目）解析为住宅区/类型/地图 ID；非住宅返回 None。"""
    if not isinstance(info, dict):
        return None
    try:
        terr = int(info.get("territory") or 0)
        estate = int(info.get("estate_type") or 0)
        ward_num = int(info.get("ward") or 0)
        plot = int(info.get("plot") or 0)
        sub = int(info.get("sub_index") or 0)
    except Exception:
        return None
    ward_info = HOUSING_TERRITORY_WARDS.get(terr)
    if not ward_info:
        return None
    ward, map_id = ward_info
    if sub == 128 or estate == 6:
        base, type_label = "apartment", "公寓"
    elif estate == 2:
        base, type_label = "personal", "个人房屋"
    elif estate == 0:
        base, type_label = "fc", "部队房屋"
    elif estate == 4 or (ward_num > 0 and plot > 0):
        base, type_label = "shared", "共享房屋"
    else:
        return None
    label = "%s %s" % (ward, type_label)
    if base == "shared" and ward_num > 0 and plot > 0:
        label += "（第%d区%d号）" % (ward_num, plot)
    return {
        "base": base, "slot_key": base, "label": label, "ward": ward,
        "map_id": map_id, "territory": terr, "estate_type": estate,
        "ward_num": ward_num, "plot": plot, "sub_index": sub,
    }


def build_housing_from_teleport_list(entries):
    """从 Telepo 传送列表提取住宅条目，转换为固定 5 槽位的配置结构（用于自动填入/回退）。"""
    by_slot = {}
    shared_idx = 0
    for info in entries or []:
        if not isinstance(info, dict):
            continue
        if info.get("aetheryte_id") in AETHERITE_BY_ID:
            continue
        h = describe_teleport_housing_info(info)
        if not h:
            continue
        if h["base"] == "shared":
            shared_idx += 1
            if shared_idx > 2:
                continue
            slot_key = "shared1" if shared_idx == 1 else "shared2"
        else:
            slot_key = h["base"]
        if slot_key in by_slot:
            continue
        by_slot[slot_key] = {
            "label": h["label"], "map_id": h["map_id"],
            "type": slot_key, "ward": h["ward"],
        }
    return [by_slot[key] for key, _title, _type_label in HOUSING_SLOTS if key in by_slot]


def resolve_teleport_target_from_teleport_list(controller_snap, entries):
    """使用 Telepo 完整可见列表直接定位目标条目与索引（索引与游戏传送界面一致）。"""
    if not entries:
        return None, -1, 0, "自动传送暂停：未读取到被传送角色的传送列表"
    try:
        main_map = int(controller_snap.get("map_id") or 0)
        main_terr = int(controller_snap.get("territory") or 0)
    except Exception:
        return None, -1, len(entries), "自动传送暂停：无法读取控制角色地图信息"
    static_candidates = []
    fallback_candidates = []
    housing_candidates = []
    fallback_map = CITY_BLOCK_FALLBACK.get(main_map)
    pos = controller_snap.get("pos")
    for info in entries:
        try:
            idx = int(info.get("index") or 0)
            aid = int(info.get("aetheryte_id") or 0)
            int(info.get("territory") or 0)  # 校验字段仍为整数，非整数条目跳过
        except Exception:
            continue
        cat = AETHERITE_BY_ID.get(aid)
        if cat:
            order, _aid, name, region, zone, map_id, catalog_terr = cat
            direct = (map_id == main_map) or (catalog_terr == main_terr)
            fallback = bool(fallback_map) and map_id == fallback_map
            if direct or fallback:
                coord = AETHERITE_COORDS.get(aid)
                entry = {
                    "key": aid, "id": aid, "label": name, "zone": zone, "region": region,
                    "map_id": map_id, "territory": catalog_terr, "order": order,
                    "size_factor": coord[0] if coord else 100,
                    "aether_x": coord[1] if coord else 0,
                    "aether_y": coord[2] if coord else 0,
                    "custom": False,
                }
                dist = _teleport_entry_distance(entry, pos) if pos and len(pos) >= 3 else None
                bucket = static_candidates if direct else fallback_candidates
                if not direct:
                    entry["fallback_from"] = main_map
                bucket.append((dist if dist is not None else 1e18, idx, entry))
        else:
            h = describe_teleport_housing_info(info)
            if h and (h["territory"] == main_terr or h["map_id"] == main_map):
                entry = {
                    "key": "L%d" % idx, "label": h["label"], "zone": "",
                    "region": "冒险者住宅区", "map_id": h["map_id"], "territory": h["territory"],
                    "order": -100000 + idx, "custom": True, "type": h["slot_key"], "ward": h["ward"],
                }
                housing_candidates.append((0.0, idx, entry))
    if static_candidates:
        static_candidates.sort(key=lambda item: (item[0], item[1]))
        _d, idx, entry = static_candidates[0]
        return entry, idx, len(entries), ""
    if housing_candidates:
        housing_candidates.sort(key=lambda item: item[1])
        _d, idx, entry = housing_candidates[0]
        return entry, idx, len(entries), ""
    if fallback_candidates:
        fallback_candidates.sort(key=lambda item: (item[0], item[1]))
        _d, idx, entry = fallback_candidates[0]
        return entry, idx, len(entries), ""
    if main_map in HOUSING_MAP_NAMES:
        return None, -1, len(entries), "自动传送暂停：控制角色在住宅区（%s，地图 ID %d），被传送角色传送列表中没有对应住宅条目" % (
            HOUSING_MAP_NAMES.get(main_map, "住宅区"), main_map)
    if fallback_map:
        return None, -1, len(entries), "自动传送暂停：控制角色在%s（地图 ID %d，无以太之光），被传送角色传送列表中没有%s的以太之光条目" % (
            CITY_BLOCK_NAMES.get(main_map, "同城街区"), main_map,
            CITY_BLOCK_NAMES.get(fallback_map, "同城街区"))
    if main_map not in AETHERITE_MAP_IDS:
        return None, -1, len(entries), "自动传送暂停：控制角色所在地图 ID %d 没有可用以太之光（可能在副本内）" % main_map
    return None, -1, len(entries), "自动传送暂停：被传送角色传送列表中未找到地图 ID %d 的对应条目" % main_map


def _teleport_entry_distance(entry, pos):
    """按 Aetherstream 地图坐标近似换算，返回主号到静态以太之光的相对距离（仅用于同地图内排序）。"""
    if entry.get("custom"):
        return None
    try:
        ax = int(entry.get("aether_x") or 0)
        ay = int(entry.get("aether_y") or 0)
        if not ax and not ay:
            return None
        scale = float(entry.get("size_factor") or 100) / 100.0
        ex = ax * scale / 50.0
        ez = ay * scale / 50.0
        return math.hypot(float(pos[0]) - ex, float(pos[2]) - ez)
    except Exception:
        return None


def _infer_housing_slot(label):
    """从旧版手填文本推断住宅槽位类型（兼容“个人小屋”等叫法）。"""
    txt = str(label or "")
    if "公寓" in txt:
        return "apartment"
    if "个人" in txt:
        return "personal"
    if "部队" in txt:
        return "fc"
    if "共享" in txt:
        return "shared"
    return ""


def sanitize_teleport_housing(values):
    """校验小号住宅区条目：固定 5 个槽位（公寓/个人房屋/部队房屋/共享1/共享2），
    兼容新版 {label,map_id,type,ward} 与旧版手填文本；自动补全地区名和地图 ID，并按槽位顺序输出。"""
    slots = {}
    try:
        items = list(values)[:80]
    except Exception:
        items = []
    for item in items:
        label = ""
        ward = ""
        slot_key = ""
        map_id = 0
        if isinstance(item, dict):
            label = str(item.get("label", "") or "").strip().replace("\n", " ").replace("\r", " ")
            ward = str(item.get("ward", "") or "").strip()
            slot_key = str(item.get("type", "") or item.get("slot", "") or "").strip()
            try:
                map_id = int(item.get("map_id", 0) or 0)
            except Exception:
                map_id = 0
        elif isinstance(item, str):
            raw = item.strip()
            if "|" in raw:
                raw_label, raw_map = raw.rsplit("|", 1)
                label = raw_label.strip()
                try:
                    map_id = int(raw_map.strip())
                except Exception:
                    map_id = 0
            else:
                label = raw
        else:
            continue
        if not label and not ward:
            continue
        if ward not in HOUSING_WARD_TO_MAP:
            if map_id in HOUSING_MAP_NAMES:
                ward = HOUSING_MAP_NAMES[map_id]
            else:
                for wname in HOUSING_WARD_TO_MAP:
                    if wname and wname in label:
                        ward = wname
                        break
        if ward not in HOUSING_WARD_TO_MAP:
            continue
        map_id = HOUSING_WARD_TO_MAP[ward]
        if slot_key not in HOUSING_SLOT_KEYS:
            slot_key = _infer_housing_slot(label)
        if slot_key == "shared":
            if "shared1" not in slots:
                slot_key = "shared1"
            elif "shared2" not in slots:
                slot_key = "shared2"
            else:
                continue
        if slot_key not in HOUSING_SLOT_KEYS:
            continue
        if slot_key in slots:
            if slot_key in ("shared1", "shared2"):
                other = "shared2" if slot_key == "shared1" else "shared1"
                if other in slots:
                    continue
                slot_key = other
            else:
                continue
        type_label = HOUSING_TYPE_LABELS.get(slot_key, "住宅")
        slots[slot_key] = {
            "label": "%s %s" % (ward, type_label),
            "map_id": map_id,
            "type": slot_key,
            "ward": ward,
        }
    out = []
    for key, _title, _type_label in HOUSING_SLOTS:
        if key in slots:
            out.append(slots[key])
    return out


def sanitize_character_name(value):
    """规范化绑定的角色名。"""
    if not isinstance(value, str):
        return ""
    return value.strip().replace("\n", " ").replace("\r", " ")[:64]


def sanitize_teleport_unlocked(values):
    """校验小号已解锁的静态以太之光目录 ID：去重、按目录顺序排列。"""
    try:
        wanted = set(int(v) for v in list(values))
    except Exception:
        wanted = set()
    valid = {item[1] for item in AETHERITE_CATALOG}
    wanted &= valid
    return [item[1] for item in AETHERITE_CATALOG if item[1] in wanted]


def sanitize_teleport_profile(profile):
    """校验单个角色的传送配置（住宅条目 + 静态回退列表）。"""
    if not isinstance(profile, dict):
        return {"unlocked": [], "housing": []}
    return {
        "unlocked": sanitize_teleport_unlocked(profile.get("unlocked", []) or []),
        "housing": sanitize_teleport_housing(profile.get("housing", []) or []),
    }


def sanitize_teleport_profiles(values):
    """校验按角色名保存的传送配置字典：{角色名: {unlocked, housing}}。"""
    out = {}
    if not isinstance(values, dict):
        return out
    try:
        items = list(values.items())[:20]
    except Exception:
        items = []
    for raw_name, raw_prof in items:
        name = sanitize_character_name(raw_name)
        if not name:
            continue
        out[name] = sanitize_teleport_profile(raw_prof)
    return out


def migrate_legacy_teleport_profiles(cfg):
    """旧版配置迁移的唯一实现（F13）：把全局 teleport_unlocked / teleport_housing 归到绑定角色的 profile。

    规则：旧数据非空、绑定名（小号优先，退回主号）可用、且该角色还没有 profile 时回填；
    已有同名 profile 一律保留现条目，不覆盖、不合并。界面层只消费迁移后的 teleport_profiles。
    """
    profiles = cfg.get("teleport_profiles")
    if not isinstance(profiles, dict):
        profiles = {}
    legacy_unlocked = cfg.get("teleport_unlocked") or []
    legacy_housing = cfg.get("teleport_housing") or []
    key = sanitize_character_name(
        cfg.get("teleport_alt_name") or cfg.get("teleport_main_name") or "")
    if key and (legacy_unlocked or legacy_housing) and key not in profiles:
        profiles[key] = sanitize_teleport_profile({
            "unlocked": legacy_unlocked, "housing": legacy_housing})
    cfg["teleport_profiles"] = profiles
    return cfg


def build_ground_macro_text(slot):
    """生成单行施法宏文本（日志用），例如 /ac "庇护所" <t>。"""
    label = str(slot.get("label", "") or "").strip().replace('"', "")
    ph = normalize_ground_placeholder(slot.get("placeholder", DEFAULT_GROUND_PLACEHOLDER))
    return '/ac "%s" <%s>' % (label, ph)


def build_ground_macro_template(slot):
    """生成可粘贴到游戏宏的完整模板：/micon 技能名 + /ac 所选占位符 + /ac <1> 兜底行。"""
    label = str(slot.get("label", "") or "").strip().replace('"', "").replace("\n", " ").replace("\r", " ")
    ph = normalize_ground_placeholder(slot.get("placeholder", DEFAULT_GROUND_PLACEHOLDER))
    return '/micon %s\n/ac "%s" <%s>\n/ac "%s" <1>' % (label, label, ph, label)


def format_ground_slot_brief(idx, slot):
    """场地技能宏槽位摘要（日志/提示用）。"""
    name = slot.get("label") or "未命名"
    key_txt = format_binding(slot.get("mods", 0), slot.get("vk", 0))
    mode = "透传主号" if slot.get("passthrough", True) else "仅转发小号"
    return "槽位%d %s=%s <%s> %s" % (
        idx + 1, name, key_txt,
        normalize_ground_placeholder(slot.get("placeholder", DEFAULT_GROUND_PLACEHOLDER)), mode)


HOTKEY_BINDING_KEYS = ("toggle", "follow", "park", "macro", "teleport_toggle", "teleport", "leave_menu")

BINDING_KEY_NAMES = {
    "toggle": "开始/停止同步",
    "follow": "跟随模式",
    "park": "定点留守",
    "macro": "跟随宏键",
    "teleport_toggle": "自动过图",
    "teleport": "传送菜单键",
    "leave_menu": "任务菜单键",
}


def describe_binding_issue(issue):
    """把 validate_binding_set() 的一条问题翻成中文提示（配置加载 / 对话框 / 引擎共用）。"""
    kind = issue.get("kind")
    mods, vk = issue.get("mods", 0), issue.get("vk", 0)
    other = issue.get("other")
    if kind == "space":
        return "空格在跟随模式下固定放行，不能设为快捷键"
    if kind == "move":
        return "该按键是移动键，不能设为快捷键（可在“移动键”分页修改）"
    if kind == "duplicate":
        return "快捷键冲突：%s 已被“%s”占用，请更换或先清除" % (
            format_binding(mods, vk), BINDING_KEY_NAMES.get(other, other or "其他功能"))
    if kind == "whitelist":
        return "快捷键冲突：%s 已在跟随放行单键槽位中" % format_binding(mods, vk)
    if kind == "ground":
        return "快捷键冲突：%s 已在场地技能宏槽位 %d 中" % (format_binding(mods, vk), (issue.get("slot") or 0) + 1)
    return "键位冲突：%s" % format_binding(mods, vk)


def validate_binding_set(bindings, move_keys=(), follow_whitelist=(), ground_macros=()):
    """快捷键合法性与冲突的唯一事实源（无副作用）。

    bindings: {key: (mods, vk)}，key 见 HOTKEY_BINDING_KEYS；vk 为 0 表示未绑定。
    返回问题列表 [{"key","kind","other","mods","vk","slot"}]，kind ∈ space/move/duplicate/whitelist/ground。
    重复绑定时两个 key 各报一条（other 指向对方），便于任意一侧查询自己的冲突。
    """
    out = []
    pairs = {}
    moves = set(int(v) for v in (move_keys or ()) if v)
    wl = set((int(m) & 7, int(v)) for m, v in (follow_whitelist or ()) if v)
    grounds = [((int(s.get("mods", 0)) & 7), int(s.get("vk", 0) or 0)) for s in (ground_macros or ())]
    for key in HOTKEY_BINDING_KEYS:
        mods, vk = bindings.get(key, (0, 0))
        mods = int(mods or 0) & 7
        vk = int(vk or 0)
        if not vk:
            continue
        pair = (mods, vk)
        if mods == 0 and vk == VK_SPACE:
            out.append({"key": key, "kind": "space", "other": None, "mods": mods, "vk": vk, "slot": None})
            continue
        if mods == 0 and vk in moves:
            out.append({"key": key, "kind": "move", "other": None, "mods": mods, "vk": vk, "slot": None})
            continue
        if pair in pairs:
            prev = pairs[pair]
            out.append({"key": key, "kind": "duplicate", "other": prev, "mods": mods, "vk": vk, "slot": None})
            out.append({"key": prev, "kind": "duplicate", "other": key, "mods": mods, "vk": vk, "slot": None})
            continue
        pairs[pair] = key
        if pair in wl:
            out.append({"key": key, "kind": "whitelist", "other": None, "mods": mods, "vk": vk, "slot": None})
            continue
        for i, gp in enumerate(grounds):
            if gp == pair:
                out.append({"key": key, "kind": "ground", "other": None, "mods": mods, "vk": vk, "slot": i})
                break
    return out


def _load_hotkey_pair(d, cfg, issues, mods_key, vk_key):
    """读取一组快捷键；坏值只回退这一组，不拖累后面的字段。"""
    try:
        mods = int(d.get(mods_key, cfg[mods_key]))
        vk = int(d.get(vk_key, cfg[vk_key]))
    except (TypeError, ValueError, OverflowError):
        issues.append("警告：配置项 %s / %s 格式错误，已回退默认值" % (mods_key, vk_key))
        return
    if mods == 0 and vk == 0:  # 未设置
        cfg[mods_key] = 0
        cfg[vk_key] = 0
    elif _valid_hotkey(mods, vk):
        cfg[mods_key] = mods
        cfg[vk_key] = vk
    else:
        issues.append("警告：配置项 %s / %s 的值无效，已回退默认值" % (mods_key, vk_key))


def load_config_with_issues():
    """读取配置，返回 (cfg, issues)。缺失文件是首次运行不算问题；坏字段只回退自身并给出可读提示。"""
    cfg = default_config()
    issues = []
    path = os.path.join(app_dir(), "keysync_config.json")
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
    except FileNotFoundError:
        return cfg, issues  # 首次运行尚无配置文件：静默使用默认值
    except Exception as e:
        issues.append("警告：读取配置文件失败（%s: %s），已使用默认配置；原文件未改动" % (type(e).__name__, e))
        return cfg, issues
    if not isinstance(d, dict):
        issues.append("警告：配置文件顶层不是 JSON 对象（实际为 %s），已使用默认配置；原文件未改动" % type(d).__name__)
        return cfg, issues
    try:
        for mkey, vkey in (
            ("hotkey_mods", "hotkey_vk"),
            ("follow_hotkey_mods", "follow_hotkey_vk"),
            ("park_hotkey_mods", "park_hotkey_vk"),
            ("follow_macro_mods", "follow_macro_vk"),
            ("teleport_toggle_hotkey_mods", "teleport_toggle_hotkey_vk"),
        ):
            _load_hotkey_pair(d, cfg, issues, mkey, vkey)
        if cfg["hotkey_vk"] and (cfg["hotkey_mods"], cfg["hotkey_vk"]) == (
                cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]):
            cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"] = 0, 0
            issues.append("警告：跟随模式快捷键与开始/停止同步冲突，已恢复默认空置")
        # 迁移：跟随模式旧默认 F10 已让给「自动过图」，旧配置里的 follow=F10 自动清空，避免与自动过图抢键
        if (cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]) == (0, VK_F10):
            cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"] = 0, 0
        if cfg["follow_hotkey_vk"] and (cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]) == (
                cfg["teleport_toggle_hotkey_mods"], cfg["teleport_toggle_hotkey_vk"]):
            cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"] = 0, 0
            issues.append("警告：跟随模式快捷键与自动过图冲突，已恢复默认空置")
        wl = d.get("follow_whitelist", [])
        if isinstance(wl, list):
            cfg["follow_whitelist"] = sanitize_whitelist(wl)
        elif "follow_whitelist" in d:
            issues.append("警告：配置项 follow_whitelist 类型错误，已使用默认值")
        if isinstance(d.get("move_keys"), (list, tuple)):
            cfg["move_keys"] = sanitize_move_keys(d["move_keys"])
        elif "move_keys" in d:
            issues.append("警告：配置项 move_keys 类型错误，已使用默认值")
        for key in ("auto_resume", "calib_enabled", "auto_start_sync",
                    "teleport_auto", "teleport_bidirectional",
                    "auto_accept_party_invite", "auto_accept_teleport_invite",
                    "auto_accept_teleport_local_only", "calib_camera_enabled",
                    "auto_confirm_enter_duty", "auto_leave_duty", "perception_enabled"):
            if isinstance(d.get(key), bool):
                cfg[key] = d[key]
            elif key in d:
                issues.append("警告：配置项 %s 类型错误，已使用默认值" % key)
        for key, sanitize in (("auto_action_delay_mode", sanitize_auto_delay_mode),
                              ("auto_action_delay_seconds", sanitize_auto_delay_seconds)):
            if key not in d:
                continue
            raw = d.get(key)
            cfg[key] = sanitize(raw)
            if cfg[key] != raw:
                issues.append("警告：配置项 %s 的值无效，已回退默认值" % key)
        gm = d.get("ground_macros", [])
        if isinstance(gm, list):
            cfg["ground_macros"] = sanitize_ground_macros(gm)
        elif "ground_macros" in d:
            issues.append("警告：配置项 ground_macros 类型错误，已使用默认值")
        if "ui_scale" in d:
            cfg["ui_scale"] = sanitize_ui_scale(d.get("ui_scale", 1.0))
        if "calib_strategy" in d:
            cfg["calib_strategy"] = normalize_calib_strategy(d.get("calib_strategy"))
        if "calib_deviation" in d:
            cfg["calib_deviation"] = sanitize_calib_deviation(d.get("calib_deviation"))
        # 镜头/相机距离校准阈值：触发阈值与死区成对校验，坏值只回退自身并提示
        for t_key, d_key in CALIB_CAMERA_PAIRS:
            if t_key not in d and d_key not in d:
                continue
            t, dead, ok = sanitize_calib_camera_pair(
                t_key, d_key, d.get(t_key, CALIB_CAMERA_LIMITS[t_key][0]),
                d.get(d_key, CALIB_CAMERA_LIMITS[d_key][0]))
            cfg[t_key], cfg[d_key] = t, dead
            if not ok:
                issues.append("警告：配置项 %s / %s 的值无效或死区不小于触发阈值，已回退默认值"
                              % (t_key, d_key))
        try:
            tp_mods = int(d.get("teleport_mods", 0) or 0)
            tp_vk = int(d.get("teleport_vk", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            tp_mods, tp_vk = 0, 0
            issues.append("警告：配置项 teleport_mods / teleport_vk 格式错误，已回退默认值")
        if (tp_mods == 0 and tp_vk == 0) or _valid_hotkey(tp_mods, tp_vk):
            cfg["teleport_mods"], cfg["teleport_vk"] = tp_mods, tp_vk
        else:
            issues.append("警告：配置项 teleport_mods / teleport_vk 的值无效，已回退默认值")
        # 自动退本的任务菜单键（默认 U）：0 表示未设置，自动退本会跳过并在状态行提示
        try:
            ld_mods = int(d.get("leave_duty_menu_mods", 0) or 0)
            ld_vk = int(d.get("leave_duty_menu_vk", 0x55) or 0)
        except (TypeError, ValueError, OverflowError):
            ld_mods, ld_vk = 0, 0x55
            issues.append("警告：配置项 leave_duty_menu_mods / leave_duty_menu_vk 格式错误，已回退默认值")
        if not ld_vk or _valid_hotkey(ld_mods, ld_vk):
            cfg["leave_duty_menu_mods"], cfg["leave_duty_menu_vk"] = ld_mods, ld_vk
        else:
            issues.append("警告：配置项 leave_duty_menu_mods / leave_duty_menu_vk 的值无效，已回退默认值")
        if isinstance(d.get("teleport_unlocked"), list):
            cfg["teleport_unlocked"] = sanitize_teleport_unlocked(d.get("teleport_unlocked"))
        if isinstance(d.get("teleport_housing"), list):
            cfg["teleport_housing"] = sanitize_teleport_housing(d.get("teleport_housing"))
        if "teleport_main_name" in d:
            cfg["teleport_main_name"] = sanitize_character_name(d.get("teleport_main_name"))
        if "teleport_alt_name" in d:
            cfg["teleport_alt_name"] = sanitize_character_name(d.get("teleport_alt_name"))
        if isinstance(d.get("teleport_profiles"), dict):
            cfg["teleport_profiles"] = sanitize_teleport_profiles(d.get("teleport_profiles"))
        elif "teleport_profiles" in d:
            issues.append("警告：配置项 teleport_profiles 类型错误，已使用默认值")
        # 旧版配置迁移：唯一实现在 migrate_legacy_teleport_profiles()，界面不再重复迁移
        cfg = migrate_legacy_teleport_profiles(cfg)
        # 键位校验单一事实源：定点留守冲突时自动停用（含自动过图），其余冲突只告警不擅自改值
        bindings = {
            "toggle": (cfg["hotkey_mods"], cfg["hotkey_vk"]),
            "follow": (cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]),
            "park": (cfg["park_hotkey_mods"], cfg["park_hotkey_vk"]),
            "macro": (cfg["follow_macro_mods"], cfg["follow_macro_vk"]),
            "teleport_toggle": (cfg["teleport_toggle_hotkey_mods"], cfg["teleport_toggle_hotkey_vk"]),
            "teleport": (cfg["teleport_mods"], cfg["teleport_vk"]),
        }
        binding_issues = validate_binding_set(
            bindings, cfg.get("move_keys", ()), cfg.get("follow_whitelist", ()),
            cfg.get("ground_macros", ()))
        # 同一对键位冲突会被 validate_binding_set 双向各报一条；定点留守侧会自动停用，
        # 提示按冲突对合并，只保留“已自动停用定点留守”那条，避免加载期重复刷屏。
        park_conflict_others = set(
            issue.get("other") for issue in binding_issues
            if issue["key"] == "park" and issue.get("kind") == "duplicate")
        seen_msgs = set()
        for issue in binding_issues:
            if issue["key"] == "park":
                cfg["park_hotkey_mods"], cfg["park_hotkey_vk"] = 0, 0
                msg = "警告：配置项键位冲突，已自动停用定点留守 —— %s" % describe_binding_issue(issue)
            else:
                if (issue.get("kind") == "duplicate" and issue.get("other") == "park"
                        and issue.get("key") in park_conflict_others):
                    continue
                msg = "警告：配置项键位冲突 —— %s" % describe_binding_issue(issue)
            if msg in seen_msgs:
                continue
            seen_msgs.add(msg)
            issues.append(msg)
    except Exception as e:
        issues.append("警告：解析配置时出现未预期错误（%s: %s）；已保留已读取字段与其余默认值" % (type(e).__name__, e))
    return cfg, issues


def load_config():
    """兼容旧调用：只返回配置；需要读取告警时用 load_config_with_issues()。"""
    cfg, _issues = load_config_with_issues()
    return cfg


def save_config(cfg):
    """原子写入配置：先写同目录临时文件再 os.replace 覆盖；失败返回 (False, 错误信息) 且不动旧配置。"""
    path = os.path.join(app_dir(), "keysync_config.json")
    tmp_path = path + ".tmp"
    try:
        text = json.dumps(cfg, ensure_ascii=False, indent=2)
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
        return True, ""
    except Exception as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        return False, "%s: %s" % (type(e).__name__, e)


def describe_save_error(err):
    """把 save_config() 的原始错误归因成一句用户能看懂的话；原始异常仍由调用方写入运行日志。"""
    text = str(err or "")
    head = text.split(":", 1)[0].strip()
    low = text.lower()
    if head == "PermissionError" or "errno 13" in low or "permission denied" in low:
        return "拒绝访问，程序目录不可写"
    if "errno 28" in low or "no space left" in low:
        return "磁盘已满，请清理磁盘后重试"
    if head == "FileNotFoundError" or "errno 2" in low:
        return "保存目录不存在，请检查程序所在目录"
    return "写入失败，请检查程序目录是否可写"
HOUSING_TERRITORY_WARDS = {
    339: ("海雾村", 72),
    340: ("薰衣草苗圃", 82),
    341: ("高脚孤丘", 83),
    641: ("白银乡", 364),
    979: ("穹顶皓天", 679),
}
