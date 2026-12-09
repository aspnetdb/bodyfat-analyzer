# -*- coding: utf-8 -*-
"""调用百炼 Coding Plan 的视觉模型，解析体脂秤报告。"""
import base64
import io
import json
import logging
import re
import time
import urllib.error
import urllib.request
import warnings
from pathlib import Path

from .schema import flatten_draft, normalize_draft

log = logging.getLogger("bodyfat.vision")

PROMPT = """你是体脂秤报告数据录入员。图片可能是小米/华为/荣耀/云麦/Withings 等 App 的截图，也可能是体脂秤显示屏照片。
请逐项读取并输出一个 JSON 对象，不要输出 Markdown 代码块或任何解释。

【硬性规则】
1. 只读图，不计算、不推测、不换算；图中没有的填 null。
2. 数值不要带单位（"18.6 %" 输出 18.6，"1568 kcal" 输出 1568）。
3. 标签与数值可能分列显示，务必读同一行，不要错位到相邻行。
4. "肌肉量"与"骨骼肌量/骨骼肌率"是不同指标，分别填写，不要混用。
5. "骨量"与"蛋白质"是不同指标；"皮下脂肪"与"内脏脂肪"是不同指标。
6. 内脏脂肪通常是等级（1-30 的整数）；身体年龄/代谢年龄是岁数；基础代谢是 kcal。
7. 四肢/躯干数据常按 5 行（左上肢、右上肢、躯干、左下肢、右下肢）或 5 列排列。必须按部位标签填入对应位置；读取不到的部位填 null。
8. 若上传多张图（例如总览页 + 四肢节段页），合并为一条记录。
9. measured_at 使用图上的测量时间，格式 "YYYY-MM-DD HH:MM"；只有日期就只写日期。
10. labels_seen 列出图中出现的关键标签和原始值，便于人工核对。
11. confidence：清晰完整为 high；有遮挡/缺项为 medium；模糊或明显缺页为 low。
12. notes 用一句中文说明模糊、缺页或不确定项；没有就填空字符串。
13. 不要因为性别、年龄等常识去补全缺失值。
14. 华为报告中的“骨骼肌分析（公斤）”和“脂肪分析（公斤）”是节段重量，单位 kg，不是百分比。
15. “体水分率”是百分比，“水分”是 kg；“蛋白质率”是百分比，“蛋白质”是 kg；“骨盐量/骨量”是 kg。
16. “身体年龄”是代谢年龄，和“年龄/实际年龄”不同，分别填写。
17. “四肢骨骼肌指数”单位 kg/m²；“推测腰臀比”无量纲。
18. 节段图必须区分重量(kg)和百分比(%)：单肢脂肪量一般 0.5–5 kg，躯干脂肪量 10–25 kg；单肢骨骼肌量一般 2–8 kg，躯干 5–15 kg，下肢 8–15 kg。华为“脂肪分析（公斤）”全部填 fat_kg，“骨骼肌分析（公斤）”全部填 skeletal_muscle_kg，绝不能填 fat_pct / muscle_pct。
19. 左右以图中文字标注为准：图上写“左上肢”就填 left_arm，写“右上肢”就填 right_arm；不要按观察者视角镜像。

【字段映射】
体重→weight_kg；体脂率/体脂百分比→body_fat_pct；BMI→bmi；
肌肉量→muscle_mass_kg；骨骼肌量→skeletal_muscle_kg；骨骼肌率→skeletal_muscle_pct；肌肉率→muscle_pct；
脂肪量/脂肪→fat_mass_kg；去脂体重→lean_mass_kg；体水分率/水分率→body_water_pct；水分/kg→water_mass_kg；
蛋白质率/%→protein_pct；蛋白质/kg→protein_mass_kg；骨量/骨盐量→bone_mass_kg；
基础代谢/基础代谢率→bmr_kcal；身体年龄/代谢年龄→metabolic_age；年龄→age；内脏脂肪→visceral_fat_level；
皮下脂肪→subcutaneous_fat_pct；心率→heart_rate；身体得分/健康评分→body_score；
身高→height_cm；性别→sex；推测腰臀比→waist_hip_ratio；四肢骨骼肌指数→skeletal_muscle_index；
体型→body_type；体态/体型形态→body_shape。

节段指标：脂肪(公斤)→segmental.fat_kg；脂肪率(%)→segmental.fat_pct；
骨骼肌/骨骼肌量(公斤)→segmental.skeletal_muscle_kg；肌肉量(公斤)→segmental.muscle_kg；肌肉率(%)→segmental.muscle_pct。
注意：同一张图可能同时有“脂肪(公斤)”和“骨骼肌(公斤)”两个 5 部位图，不要把它们混成一行。

【输出 JSON 骨架】
{
  "measured_at": null,
  "weight_kg": null,
  "body_fat_pct": null,
  "bmi": null,
  "muscle_mass_kg": null,
  "skeletal_muscle_kg": null,
  "skeletal_muscle_pct": null,
  "muscle_pct": null,
  "fat_mass_kg": null,
  "lean_mass_kg": null,
  "body_water_pct": null,
  "water_mass_kg": null,
  "protein_pct": null,
  "protein_mass_kg": null,
  "bone_mass_kg": null,
  "bmr_kcal": null,
  "metabolic_age": null,
  "visceral_fat_level": null,
  "subcutaneous_fat_pct": null,
  "heart_rate": null,
  "body_score": null,
  "height_cm": null,
  "age": null,
  "sex": null,
  "waist_hip_ratio": null,
  "skeletal_muscle_index": null,
  "body_type": null,
  "body_shape": null,
  "segmental": {
    "fat_kg":            {"left_arm": null, "right_arm": null, "trunk": null, "left_leg": null, "right_leg": null},
    "fat_pct":           {"left_arm": null, "right_arm": null, "trunk": null, "left_leg": null, "right_leg": null},
    "skeletal_muscle_kg": {"left_arm": null, "right_arm": null, "trunk": null, "left_leg": null, "right_leg": null},
    "muscle_kg":         {"left_arm": null, "right_arm": null, "trunk": null, "left_leg": null, "right_leg": null},
    "muscle_pct":        {"left_arm": null, "right_arm": null, "trunk": null, "left_leg": null, "right_leg": null}
  },
  "labels_seen": [{"label": "图中原始标签", "value": "原始数值", "unit": "单位"}],
  "brand": null,
  "confidence": "high",
  "uncertain_fields": [],
  "notes": ""
}
只输出上面的 JSON 对象本身。"""


class VisionError(Exception):
    def __init__(self, message, attempts=None):
        super().__init__(message)
        self.attempts = attempts or []


class ImageInputError(VisionError):
    """图片输入错误；HTTP 边界返回 400，不尝试调用模型。"""


MAX_IMAGE_PIXELS = 40_000_000


def _open_image(raw):
    """校验文件结构和像素数，完整解码首帧；由调用方关闭返回的图片。"""
    try:
        from PIL import Image
    except ImportError:
        raise VisionError("图片校验需要 Pillow，请安装 requirements.txt 中的依赖") from None
    img = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as probe:
                w, h = probe.size
                if w <= 0 or h <= 0 or w * h > MAX_IMAGE_PIXELS:
                    raise ImageInputError("图片像素数必须在 1 到 40000000 之间")
                probe.verify()
            img = Image.open(io.BytesIO(raw))
            img.load()
        return img
    except Exception as exc:
        if img is not None:
            img.close()
        if isinstance(exc, ImageInputError):
            raise
        raise ImageInputError("图片无效、已损坏、像素过大或格式不受 Pillow 支持") from None


def validate_image(raw):
    """HTTP 上传落盘前校验；CLI 也通过 image_data_uri 执行同样的校验。"""
    with _open_image(raw):
        pass


def image_data_uri(path, max_side=1800, quality=88, max_bytes=25 * 1024 * 1024):
    """有界读取并校验图片，然后压缩/纠正方向；绝不回退发送无效原文件。"""
    try:
        with Path(path).open("rb") as source:
            raw = source.read(max_bytes + 1)
    except OSError:
        raise ImageInputError("图片无法读取") from None
    if not raw or len(raw) > max_bytes:
        raise ImageInputError("图片为空或超过 app.max_upload_mb 限制")
    with _open_image(raw) as source:
        from PIL import Image, ImageOps
        original_format = source.format
        try:
            img = ImageOps.exif_transpose(source)
            if img.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", img.size, "white")
                img = img.convert("RGBA")
                bg.paste(img, mask=img.split()[-1])
                img = bg
            else:
                img = img.convert("RGB")
            w, h = img.size
            if max(w, h) > max_side:
                scale = max_side / float(max(w, h))
                img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            if len(data) < len(raw) or original_format not in ("PNG", "JPEG"):
                return "data:image/jpeg;base64," + base64.b64encode(data).decode(), len(data)
            mime = "image/png" if original_format == "PNG" else "image/jpeg"
            return "data:%s;base64," % mime + base64.b64encode(raw).decode(), len(raw)
        except Exception:
            raise ImageInputError("图片无法转换为模型支持的格式") from None


def _strip_json(text):
    if not text:
        return None
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    if start < 0:
        return None
    s = s[start:]
    # 容忍尾随逗号
    s = re.sub(r",\s*([}\]])", r"\1", s)
    try:
        decoder = json.JSONDecoder()
        obj, _ = decoder.raw_decode(s)
        return obj
    except Exception:
        end = s.rfind("}")
        if end > 0:
            try:
                return json.loads(s[:end + 1])
            except Exception:
                return None
        return None


def _call(model, messages, cfg):
    vision = cfg["vision"]
    url = vision["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": vision.get("temperature", 0),
        "max_tokens": vision.get("max_tokens", 2500),
        "stream": False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + vision["api_key"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
    started = time.time()
    with urllib.request.urlopen(req, timeout=float(vision.get("timeout", 120))) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    elapsed = time.time() - started
    content = ""
    try:
        content = data["choices"][0]["message"].get("content") or ""
    except Exception:
        content = ""
    if not content:
        raise ValueError("模型返回内容为空")
    return content, elapsed, data.get("usage") or {}


def analyze(image_paths, note="", model_override=None, cfg=None):
    """识别一张或多张图，返回 (draft, meta, raw)。失败会依次尝试备用模型。"""
    if cfg is None:
        cfg = {}
    vision = cfg.get("vision", {})
    models = [model_override] if model_override else list(vision.get("models") or ["qwen3.6-plus"])
    if not vision.get("api_key"):
        raise VisionError("未配置 API Key，请设置 BODYFAT_API_KEY 或配置 vision.api_key")

    image_paths = list(image_paths)
    if not 1 <= len(image_paths) <= 6:
        raise ImageInputError("一次需要 1 到 6 张图片")
    max_bytes = int(float(cfg.get("app", {}).get("max_upload_mb", 25)) * 1024 * 1024)
    images = []
    total_bytes = 0
    for p in image_paths:
        uri, size = image_data_uri(p, vision.get("max_image_side", 1800),
                                   vision.get("jpeg_quality", 88), max_bytes=max_bytes)
        images.append(uri)
        total_bytes += size

    user_content = [{"type": "text", "text": PROMPT}]
    if note.strip():
        user_content.append({"type": "text", "text": "用户补充说明（仅作参考，不要据此编造数据）：" + note.strip()[:500]})
    for i, uri in enumerate(images):
        user_content.append({"type": "text", "text": "第 %d/%d 张图片：" % (i + 1, len(images))})
        user_content.append({"type": "image_url", "image_url": {"url": uri}})
    messages = [{"role": "user", "content": user_content}]

    attempts = []
    for model in models:
        started = time.time()
        try:
            content, elapsed, usage = _call(model, messages, cfg)
            raw = _strip_json(content)
            if raw is None:
                raise ValueError("返回内容不是有效 JSON")
            draft, warnings = normalize_draft(raw)
            non_null = sum(1 for v in draft["fields"].values() if v is not None)
            has_seg = any(draft["segments"].get(m) for m in draft["segments"])
            if non_null == 0 and not has_seg:
                raise ValueError("未读出任何字段")
            attempt = {"model": model, "ok": True, "elapsed": round(elapsed, 1),
                       "usage": usage, "image_bytes": total_bytes}
            attempts.append(attempt)
            log.info("识别成功 model=%s %.1fs 字段=%d 节段=%s", model, elapsed, non_null, has_seg)
            meta = {
                "model": model,
                "elapsed": round(elapsed, 1),
                "image_count": len(images),
                "image_bytes": total_bytes,
                "attempts": attempts,
            }
            return flatten_draft(draft), meta, raw
        except urllib.error.HTTPError as exc:
            # 错误响应体可能包含凭据或健康数据；只记录状态码，不读取正文。
            exc.close()
            attempts.append({"model": model, "ok": False, "elapsed": round(time.time() - started, 1),
                             "error": "HTTP %s" % exc.code})
            log.warning("模型 %s HTTP %s", model, exc.code)
        except Exception as exc:
            attempts.append({"model": model, "ok": False, "elapsed": round(time.time() - started, 1),
                             "error": "%s: %s" % (type(exc).__name__, str(exc)[:300])})
            log.warning("模型 %s 失败：%s", model, exc)

    detail = "；".join("%s: %s" % (a["model"], a.get("error", "")) for a in attempts)
    raise VisionError("所有模型都未能识别，请检查图片或稍后重试。详情：" + detail, attempts)


def analyze_one(path, note="", model_override=None, cfg=None):
    return analyze([path], note=note, model_override=model_override, cfg=cfg)
