# -*- coding: utf-8 -*-
"""字段定义、别名映射与视觉模型输出的规范化。"""
import json
import re
from datetime import datetime

# 字段顺序即表单/CSV 顺序。rng 用于拦截明显 OCR 错误，超范围会置空并给出警告。
FIELDS = [
    {"key": "weight_kg", "label": "体重", "unit": "kg", "rng": (20, 300), "step": 0.1, "group": "core"},
    {"key": "body_fat_pct", "label": "体脂率", "unit": "%", "rng": (1, 70), "step": 0.1, "group": "core"},
    {"key": "bmi", "label": "BMI", "unit": "", "rng": (5, 80), "step": 0.1, "group": "core"},
    {"key": "muscle_mass_kg", "label": "肌肉量", "unit": "kg", "rng": (5, 120), "step": 0.1, "group": "body"},
    {"key": "skeletal_muscle_kg", "label": "骨骼肌量", "unit": "kg", "rng": (3, 100), "step": 0.1, "group": "body"},
    {"key": "skeletal_muscle_pct", "label": "骨骼肌率", "unit": "%", "rng": (5, 80), "step": 0.1, "group": "body"},
    {"key": "muscle_pct", "label": "肌肉率", "unit": "%", "rng": (5, 80), "step": 0.1, "group": "body"},
    {"key": "fat_mass_kg", "label": "脂肪量", "unit": "kg", "rng": (1, 100), "step": 0.1, "group": "body"},
    {"key": "lean_mass_kg", "label": "去脂体重", "unit": "kg", "rng": (5, 150), "step": 0.1, "group": "body"},
    {"key": "body_water_pct", "label": "体水分率", "unit": "%", "rng": (15, 85), "step": 0.1, "group": "body"},
    {"key": "water_mass_kg", "label": "水分量", "unit": "kg", "rng": (5, 100), "step": 0.01, "group": "body"},
    {"key": "protein_pct", "label": "蛋白质率", "unit": "%", "rng": (1, 40), "step": 0.1, "group": "body"},
    {"key": "protein_mass_kg", "label": "蛋白质量", "unit": "kg", "rng": (0.5, 40), "step": 0.01, "group": "body"},
    {"key": "bone_mass_kg", "label": "骨量", "unit": "kg", "rng": (0.3, 10), "step": 0.01, "group": "body"},
    {"key": "bmr_kcal", "label": "基础代谢", "unit": "kcal", "rng": (500, 6000), "step": 1, "group": "meta"},
    {"key": "metabolic_age", "label": "身体年龄", "unit": "岁", "rng": (5, 120), "step": 1, "group": "meta"},
    {"key": "visceral_fat_level", "label": "内脏脂肪", "unit": "级", "rng": (1, 60), "step": 0.1, "group": "meta"},
    {"key": "subcutaneous_fat_pct", "label": "皮下脂肪", "unit": "%", "rng": (1, 70), "step": 0.1, "group": "meta"},
    {"key": "heart_rate", "label": "心率", "unit": "bpm", "rng": (25, 220), "step": 1, "group": "meta"},
    {"key": "body_score", "label": "身体得分", "unit": "分", "rng": (0, 100), "step": 1, "group": "meta"},
    {"key": "height_cm", "label": "身高", "unit": "cm", "rng": (100, 250), "step": 0.5, "group": "profile"},
    {"key": "age", "label": "年龄", "unit": "岁", "rng": (5, 120), "step": 1, "group": "profile"},
    {"key": "waist_hip_ratio", "label": "腰臀比", "unit": "", "rng": (0.4, 1.5), "step": 0.01, "group": "profile"},
    {"key": "skeletal_muscle_index", "label": "四肢骨骼肌指数", "unit": "kg/m²", "rng": (1, 50), "step": 0.1, "group": "profile"},
]

TEXT_FIELDS = [
    {"key": "sex", "label": "性别", "group": "profile"},
    {"key": "body_type", "label": "体型", "group": "profile"},
    {"key": "body_shape", "label": "体态", "group": "profile"},
]

FIELD_MAP = {f["key"]: f for f in FIELDS}

# 中文/英文标签 -> 规范字段。顺序有意义：更具体的放前面。
ALIASES = {
    "weight_kg": ["体重", "重量", "weight", "体重(kg)", "体重（kg）", "weight_kg"],
    "body_fat_pct": ["体脂率", "体脂百分比", "体脂", "脂肪率", "body fat", "bodyfat", "body_fat"],
    "bmi": ["bmi", "体质指数", "身体质量指数"],
    "muscle_mass_kg": ["肌肉量", "肌肉重量", "muscle mass", "肌肉(kg)", "muscle_mass"],
    "skeletal_muscle_pct": ["骨骼肌率", "骨骼肌百分比", "skeletal muscle percentage"],
    "skeletal_muscle_kg": ["骨骼肌量", "骨骼肌(kg)", "骨骼肌", "skeletal muscle", "skeletal_muscle"],
    "muscle_pct": ["肌肉率", "肌肉百分比", "muscle percentage"],
    "fat_mass_kg": ["脂肪量", "脂肪重量", "脂肪(kg)", "fat mass", "fat_mass"],
    "lean_mass_kg": ["去脂体重", "去脂重量", "瘦体重", "lean body mass", "lean_mass"],
    "body_water_pct": ["体水分率", "体水分", "水分率", "body water", "body_water", "body_water_pct"],
    "water_mass_kg": ["水分量", "水分(kg)", "water mass", "water_mass"],
    "protein_pct": ["蛋白质率", "蛋白质百分比", "蛋白质(%)", "protein percentage"],
    "protein_mass_kg": ["蛋白质量", "蛋白质(kg)", "protein mass", "protein_mass"],
    "bone_mass_kg": ["骨量", "骨重", "骨盐量", "bone mass", "bone_mass"],
    "bmr_kcal": ["基础代谢率", "基础代谢", "bmr", "basal metabolic rate"],
    "metabolic_age": ["身体年龄", "代谢年龄", "体年龄", "body age", "metabolic age"],
    "visceral_fat_level": ["内脏脂肪等级", "内脏脂肪指数", "内脏脂肪", "visceral fat"],
    "subcutaneous_fat_pct": ["皮下脂肪率", "皮下脂肪", "subcutaneous fat"],
    "heart_rate": ["心率", "heart rate"],
    "body_score": ["身体得分", "健康评分", "身体评分", "body score", "health score"],
    "height_cm": ["身高", "height"],
    "age": ["年龄", "实际年龄", "age"],
    "waist_hip_ratio": ["推测腰臀比", "腰臀比", "waist hip ratio", "whr", "waist_hip_ratio"],
    "skeletal_muscle_index": ["四肢骨骼肌指数", "骨骼肌指数", "skeletal muscle index", "smi"],
}

TEXT_ALIASES = {
    "sex": ["性别", "gender", "sex"],
    "body_type": ["体型", "body type", "body_type"],
    "body_shape": ["体态", "体型形态", "body shape", "body_shape"],
}

def _alias_key(name):
    s = str(name).strip().lower()
    s = re.sub(r"[\s_\-（）()\[\]【】:：]+", "", s)
    s = s.replace("百分比", "率")
    s = re.sub(r"(kg|公斤|千克|kcal|千卡|大卡|bpm|次/分|级|岁|分|%)$", "", s)
    return s

_ALIAS_INDEX = {}
for _key, _names in ALIASES.items():
    for _name in _names + [_key]:
        _ALIAS_INDEX[_alias_key(_name)] = _key

_TEXT_ALIAS_INDEX = {}
for _key, _names in TEXT_ALIASES.items():
    for _name in _names + [_key]:
        _TEXT_ALIAS_INDEX[_alias_key(_name)] = _key

PARTS = [
    ("left_arm", "左臂", ["左臂", "左上肢", "左大臂", "左手", "left arm", "left_arm", "arm_l", "左臂(kg)", "左臂（kg）"]),
    ("right_arm", "右臂", ["右臂", "右上肢", "右大臂", "右手", "right arm", "right_arm", "arm_r"]),
    ("trunk", "躯干", ["躯干", "核心", "腹部", "身体", "trunk", "torso", "core"]),
    ("left_leg", "左腿", ["左腿", "左下肢", "左大腿", "左脚", "left leg", "left_leg", "leg_l"]),
    ("right_leg", "右腿", ["右腿", "右下肢", "右大腿", "右脚", "right leg", "right_leg", "leg_r"]),
]
PART_LABEL = {k: label for k, label, _ in PARTS}
PART_ORDER = [k for k, _, _ in PARTS]
PART_ALIAS = {}
for _k, _label, _names in PARTS:
    for _n in _names + [_k, _label]:
        PART_ALIAS[_alias_key(_n)] = _k

SEG_METRICS = {
    "fat_kg": ["脂肪量", "节段脂肪量", "脂肪重量", "脂肪(kg)", "fat mass", "fat_kg"],
    "fat_pct": ["脂肪率", "体脂率", "节段脂肪率", "脂肪百分比", "fat", "fat_pct", "fat percentage"],
    "skeletal_muscle_kg": ["骨骼肌量", "节段骨骼肌量", "骨骼肌", "骨骼肌(kg)", "skeletal muscle", "skeletal_muscle_kg"],
    "muscle_kg": ["肌肉量", "节段肌肉量", "肌肉", "muscle", "muscle_kg", "muscle mass"],
    "muscle_pct": ["肌肉率", "肌肉百分比", "muscle percentage", "muscle_pct"],
}
SEG_METRIC_LABEL = {"fat_kg": "脂肪量", "fat_pct": "脂肪率", "skeletal_muscle_kg": "骨骼肌量",
                    "muscle_kg": "肌肉量", "muscle_pct": "肌肉率"}
SEG_METRIC_UNIT = {"fat_kg": "kg", "fat_pct": "%", "skeletal_muscle_kg": "kg", "muscle_kg": "kg", "muscle_pct": "%"}
_SEG_ALIAS = {}
for _m, _names in SEG_METRICS.items():
    for _n in _names + [_m]:
        _SEG_ALIAS[_alias_key(_n)] = _m
_SEG_RANGE = {"fat_kg": (0.05, 60), "fat_pct": (0.1, 70), "skeletal_muscle_kg": (0.1, 80),
              "muscle_kg": (0.1, 80), "muscle_pct": (0.1, 100)}


def parse_number(value):
    """从 '18.6 %' / '1568 kcal' / '8 级' 这类文本中取出数字。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", "")
    if not s or s.lower() in ("null", "none", "n/a", "na", "-", "—", "无"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def normalize_datetime(value, warnings):
    now = datetime.now()
    if value is None or not str(value).strip():
        warnings.append("未识别到测量时间，已使用当前时间")
        return now.strftime("%Y-%m-%dT%H:%M"), "low"
    s = str(value).strip()
    nums = re.findall(r"\d+", s)
    date = None
    time_part = None
    # 常见：2026-10-30 07:12 / 2026/10/30 / 2026年10月30日 7:12
    m = re.search(r"(20\d{2})[^\d]{0,3}(\d{1,2})[^\d]{0,3}(\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        date = (y, mo, d)
        rest = s[m.end():]
    else:
        # 常见：10-30 07:12（省略年份）
        m = re.search(r"(\d{1,2})[^\d]{1,3}(\d{1,2})", s)
        if m and len(nums) >= 2:
            mo, d = int(m.group(1)), int(m.group(2))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                date = (now.year, mo, d)
                rest = s[m.end():]
                warnings.append("图中未显示年份，已按今年 %d 处理" % now.year)
            else:
                rest = ""
        else:
            rest = s
    if date:
        tm = re.search(r"(\d{1,2})[^\d]{1,2}(\d{1,2})", rest)
        if tm and 0 <= int(tm.group(1)) <= 23 and 0 <= int(tm.group(2)) <= 59:
            time_part = (int(tm.group(1)), int(tm.group(2)))
        try:
            dt = datetime(date[0], date[1], date[2], time_part[0] if time_part else 0,
                          time_part[1] if time_part else 0)
            if not time_part:
                warnings.append("只识别到日期，具体时刻记为 00:00")
            return dt.strftime("%Y-%m-%dT%H:%M"), "high" if time_part else "medium"
        except ValueError:
            pass
    warnings.append("测量时间格式无法解析（原值：%s），已使用当前时间" % s[:40])
    return now.strftime("%Y-%m-%dT%H:%M"), "low"


def _find_canonical_key(raw_key):
    k = _alias_key(raw_key)
    if k in _ALIAS_INDEX:
        return _ALIAS_INDEX[k]
    # 去掉“节段/全身”等修饰再试一次
    for prefix in ("节段", "全身", "总体", "整体"):
        if k.startswith(prefix):
            k2 = k[len(prefix):]
            if k2 in _ALIAS_INDEX:
                return _ALIAS_INDEX[k2]
    return None


def normalize_segments(raw, warnings):
    """把模型可能给出的多种节段结构统一为 {metric: {part: value}}。"""
    out = {m: {} for m in SEG_METRICS}
    if not raw:
        return {m: v for m, v in out.items() if v}

    def put(metric, part, value):
        if metric not in out:
            return
        num = parse_number(value)
        if num is None:
            return
        lo, hi = _SEG_RANGE[metric]
        if not (lo <= num <= hi):
            warnings.append("节段%s %s 数值 %s 超出合理范围，已忽略" % (SEG_METRIC_LABEL[metric], PART_LABEL.get(part, part), num))
            return
        out[metric][part] = num

    def metric_of(name):
        # 规范键优先：避免 fat_kg 被 _alias_key 去掉 kg 后误判成 fat_pct。
        if name in SEG_METRICS:
            return name
        return _SEG_ALIAS.get(_alias_key(name))

    def part_of(name):
        return PART_ALIAS.get(_alias_key(name))

    # 形式 A：metric -> {part: value} 或 metric -> [5 个数]
    if isinstance(raw, dict):
        # 先判断是否是 part -> {metric: value}
        part_keys = [part_of(k) for k in raw.keys()]
        metric_keys = [metric_of(k) for k in raw.keys()]
        if any(part_keys) and not any(metric_keys):
            for pname, inner in raw.items():
                part = part_of(pname)
                if not part or not isinstance(inner, dict):
                    continue
                for mname, val in inner.items():
                    metric = metric_of(mname)
                    if metric:
                        put(metric, part, val)
            return {m: v for m, v in out.items() if v}
        for mname, inner in raw.items():
            metric = metric_of(mname)
            if not metric:
                continue
            if isinstance(inner, dict):
                for pname, val in inner.items():
                    part = part_of(pname)
                    if part:
                        put(metric, part, val)
            elif isinstance(inner, (list, tuple)):
                if len(inner) == 5 and not any(isinstance(x, dict) for x in inner):
                    for part, val in zip(PART_ORDER, inner):
                        put(metric, part, val)
                else:
                    for item in inner:
                        if isinstance(item, dict):
                            pname = item.get("part") or item.get("部位") or item.get("名称")
                            part = part_of(pname) if pname else None
                            if part:
                                put(metric, part, item.get("value", item.get("数值")))
        return {m: v for m, v in out.items() if v}

    # 形式 B：列表，每项 {part/部位: 左臂, fat_pct: 16.8, muscle_kg: 3.2}
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            pname = item.get("part") or item.get("部位") or item.get("名称") or item.get("segment")
            part = part_of(pname) if pname else None
            if not part:
                continue
            for key, val in item.items():
                metric = metric_of(key)
                if metric:
                    put(metric, part, val)
    return {m: v for m, v in out.items() if v}


_NULL_TEXT = {"none", "null", "nil", "nan", "unknown", "未知", "无", "-", "—", ""}


def _clean_text(value):
    """文本字段清洗：丢弃模型常见的 None/null/未知 占位。"""
    if not isinstance(value, str):
        return None
    text = value.strip()[:40]
    return None if text.lower() in _NULL_TEXT else text


def normalize_draft(raw):
    """模型原始 dict -> (标准 draft, warnings)。draft 中缺失字段为 None。"""
    warnings = []
    if not isinstance(raw, dict):
        return None, ["模型返回的不是 JSON 对象"]

    draft = {f["key"]: None for f in FIELDS}
    for f in TEXT_FIELDS:
        draft[f["key"]] = None
    extras = {}
    canonical_consumed = set()
    composite_keys = {"segmental", "segments", "labels_seen", "brand", "device_model", "confidence",
                      "uncertain_fields", "uncertain", "notes", "measured_at", "date", "time"}

    # 1) 直接匹配规范键/别名
    for key, value in raw.items():
        if key in composite_keys or key in canonical_consumed:
            continue
        if key in FIELD_MAP:
            draft[key] = parse_number(value)
            canonical_consumed.add(key)
            continue
        if key in _TEXT_ALIAS_INDEX.values() and isinstance(value, str):
            draft[key] = _clean_text(value)
            canonical_consumed.add(key)
            continue
        target = _find_canonical_key(key)
        if target:
            draft[target] = parse_number(value)
            canonical_consumed.add(target)
            continue
        target_text = _TEXT_ALIAS_INDEX.get(_alias_key(key))
        if target_text:
            draft[target_text] = _clean_text(value)
            canonical_consumed.add(target_text)
            continue
        if not isinstance(value, (dict, list)):
            extras[str(key)] = value

    # 2) 特殊键 date / time
    if draft.get("measured_at") is None:
        pass

    # 3) 时间
    raw_time = raw.get("measured_at") or raw.get("date") or raw.get("time")
    if raw.get("date") and raw.get("time") and not raw.get("measured_at"):
        raw_time = "%s %s" % (raw.get("date"), raw.get("time"))
    measured_at, time_quality = normalize_datetime(raw_time, warnings)
    draft["measured_at"] = measured_at

    # 4) 范围校验
    bad = []
    for f in FIELDS:
        v = draft.get(f["key"])
        if v is None:
            continue
        lo, hi = f["rng"]
        if not (lo <= v <= hi):
            warnings.append("%s 数值 %s 超出合理范围 %s–%s，已置空" % (f["label"], v, lo, hi))
            draft[f["key"]] = None
            bad.append(f["key"])

    # 5) 节段
    seg_raw = raw.get("segmental") or raw.get("segments") or raw.get("四肢") or raw.get("节段")
    segments = normalize_segments(seg_raw, warnings)

    # 有些模型会把以 kg 为单位的节段图错标成 fat_pct / muscle_pct。
    # 若 4 个以上部位之和恰好等于对应总量，则纠正为重量。
    fat_total = draft.get("fat_mass_kg")
    if fat_total is None and draft.get("weight_kg") and draft.get("body_fat_pct"):
        fat_total = draft["weight_kg"] * draft["body_fat_pct"] / 100.0
    pct = segments.get("fat_pct") or {}
    if fat_total and "fat_kg" not in segments and len(pct) >= 4:
        if abs(sum(pct.values()) - fat_total) <= max(0.8, fat_total * 0.06):
            segments["fat_kg"] = pct
            segments.pop("fat_pct", None)
            warnings.append("节段脂肪按重量(kg)记录（合计与脂肪总量吻合）")
    muscle_total = draft.get("skeletal_muscle_kg") or draft.get("muscle_mass_kg")
    mpct = segments.get("muscle_pct") or {}
    if muscle_total and "muscle_kg" not in segments and "skeletal_muscle_kg" not in segments and len(mpct) >= 4:
        if abs(sum(mpct.values()) - muscle_total) <= max(0.8, muscle_total * 0.06):
            segments["skeletal_muscle_kg"] = mpct
            segments.pop("muscle_pct", None)
            warnings.append("节段肌肉按重量(kg)记录（合计与肌肉总量吻合）")

    # 6) 其它元信息
    labels = raw.get("labels_seen") or raw.get("labels") or []
    if isinstance(labels, dict):
        labels = [{"label": k, "value": v} for k, v in labels.items()]
    if not isinstance(labels, list):
        labels = []
    labels = [x for x in labels if isinstance(x, dict)][:80]
    for item in labels:
        item["label"] = str(item.get("label", ""))[:80]
        if "value" in item:
            item["value"] = str(item.get("value", ""))[:80]
        if "unit" in item:
            item["unit"] = str(item.get("unit", ""))[:20]

    confidence = str(raw.get("confidence") or "").lower()
    if confidence not in ("high", "medium", "low"):
        confidence = "medium"
    if warnings or bad:
        confidence = "low" if confidence == "medium" and len(warnings) >= 2 else confidence
    if time_quality == "low":
        confidence = "low"

    uncertain = raw.get("uncertain_fields") or raw.get("uncertain") or []
    if isinstance(uncertain, str):
        uncertain = [uncertain]
    if not isinstance(uncertain, list):
        uncertain = []
    uncertain = [str(x)[:40] for x in uncertain][:20]

    brand = raw.get("brand") or raw.get("device_model") or ""
    notes = raw.get("notes") or ""

    return {
        "measured_at": measured_at,
        "fields": draft,
        "segments": segments,
        "extras": extras,
        "labels_seen": labels,
        "confidence": confidence,
        "uncertain_fields": uncertain,
        "brand": str(brand)[:80],
        "notes": str(notes)[:600],
        "time_quality": time_quality,
        "warnings": warnings,
    }, warnings


def flatten_draft(draft):
    """把规范化 draft 转成前端方便使用的扁平结构。"""
    out = {"measured_at": draft["measured_at"], "segments": draft["segments"]}
    out.update(draft["fields"])
    out.update({
        "extras": draft.get("extras", {}),
        "labels_seen": draft.get("labels_seen", []),
        "confidence": draft.get("confidence", "medium"),
        "uncertain_fields": draft.get("uncertain_fields", []),
        "brand": draft.get("brand", ""),
        "notes": draft.get("notes", ""),
        "warnings": draft.get("warnings", []),
        "time_quality": draft.get("time_quality", "high"),
    })
    return out
