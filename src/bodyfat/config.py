# -*- coding: utf-8 -*-
"""配置加载。密钥只保存在本地 config.json / 环境变量中，不会被前端读取。"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get("BODYFAT_CONFIG") or ROOT / "config.json").expanduser()
DATA_DIR = Path(os.environ.get("BODYFAT_DATA_DIR") or ROOT / "data").expanduser()
IMAGE_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "bodyfat.db"
WEB_DIR = Path(os.environ.get("BODYFAT_WEB_DIR") or ROOT.parent / "bodyfat-viewer" / "web").expanduser()
LOG_DIR = Path(os.environ.get("BODYFAT_LOG_DIR") or ROOT / "logs").expanduser()

DEFAULTS = {
    "server": {"host": "127.0.0.1", "port": 8765, "open_browser": True},
    "vision": {
        "base_url": "https://coding.dashscope.aliyuncs.com/v1",
        "api_key": "",
        "models": ["kimi-k2.5", "qwen3.6-plus", "qwen3.7-plus"],
        "timeout": 120,
        "max_image_side": 1800,
        "jpeg_quality": 88,
        "max_tokens": 2500,
        "temperature": 0,
    },
    "app": {
        "max_upload_mb": 25,
        "cleanup_days": 0,
        "carb_cycle_start": "",
    },
    "oss": {
        "enabled": False,
        "bucket": "",
        "endpoint": "",
        "prefix": "",
        "profile": "",  # 留空用本机 aliyun CLI 的当前 profile
    },
}


def _deep_merge(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = _deep_merge(cfg, json.load(f))
        except Exception as exc:
            raise RuntimeError("config.json 读取失败：%s" % exc)
    vision = cfg["vision"]
    env_key = os.environ.get("BODYFAT_API_KEY") or os.environ.get("DASHSCOPE_API_KEY")
    if env_key:
        vision["api_key"] = env_key.strip()
    env_endpoint = os.environ.get("BODYFAT_MODEL_ENDPOINT", "").strip()
    if env_endpoint:
        vision["base_url"] = env_endpoint
    env_model = os.environ.get("BODYFAT_MODEL", "").strip()
    models = [env_model] if env_model else vision.get("models")
    if not models:
        models = [vision.get("model") or "qwen3.6-plus"]
    if isinstance(models, str):
        models = [models]
    models = [str(m).strip() for m in models if str(m).strip()]
    vision["models"] = models or ["qwen3.6-plus"]
    return cfg


def ensure_dirs():
    for p in (DATA_DIR, IMAGE_DIR, LOG_DIR):
        p.mkdir(parents=True, exist_ok=True)
