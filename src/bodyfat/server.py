# -*- coding: utf-8 -*-
"""本地 HTTP API：上传、识别、记录、导出，可选挂载独立 viewer。"""
import base64
import binascii
import ipaddress
import json
import logging
import mimetypes
import re
import shutil
import threading
import time
import uuid
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import cloud, db, vision
from .config import IMAGE_DIR, WEB_DIR, ensure_dirs, load_config
from .schema import (FIELDS, FIELD_MAP, PART_LABEL, PART_ORDER, SEG_METRICS,
                     SEG_METRIC_LABEL, SEG_METRIC_UNIT, TEXT_FIELDS,
                     normalize_segments, parse_number)

log = logging.getLogger("bodyfat.server")
SAFE_NAME = re.compile(r"[^a-zA-Z0-9._-]+")


def sniff_ext(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if b"ftypheic" in data[:32] or b"ftypheix" in data[:32]:
        return ".heic"
    return ".jpg"


def safe_image_rel(rel):
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        return None
    try:
        if Path(rel).is_absolute():
            return None
        p = (IMAGE_DIR / rel).resolve()
        p.relative_to(IMAGE_DIR.resolve())
        if not p.is_file():
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return str(Path(rel).as_posix())


def record_id_value(text):
    """避免无效 URL ID 触发 Python 整数转换或 SQLite 整数溢出。"""
    text = text.lstrip("0") or "0"
    if len(text) > 19:
        return None
    value = int(text)
    return value if 0 < value <= 9223372036854775807 else None


def coerce_record(payload, partial=False):
    """校验前端提交的记录，返回 (rec, error)。"""
    if not isinstance(payload, dict):
        return None, "请求 JSON 必须是对象"
    for key, expected in (("images", list), ("fields", dict), ("segments", dict)):
        if payload.get(key) is not None and not isinstance(payload[key], expected):
            return None, "%s 类型错误" % key
    if "measured_at" in payload and not isinstance(payload["measured_at"], str):
        return None, "measured_at 必须是字符串"
    errors = []
    rec = {}
    if "measured_at" in payload:
        measured_raw = payload["measured_at"]
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
                                r"(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?)?", measured_raw):
                raise ValueError
            datetime.fromisoformat(measured_raw.split(".", 1)[0])
            rec["measured_at"] = (measured_raw + "T00:00" if len(measured_raw) == 10
                                  else measured_raw.replace(" ", "T"))
        except ValueError:
            errors.append("measured_at 必须是有效日期 YYYY-MM-DD 或本地时间 YYYY-MM-DDTHH:MM[:SS[.fraction]]，不含时区")
    elif not partial:
        errors.append("缺少测量时间")

    fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else payload
    for f in FIELDS:
        key = f["key"]
        if partial and key not in fields:
            continue
        try:
            val = parse_number(fields.get(key))
        except (OverflowError, ValueError):
            errors.append("%s 数值无效" % f["label"])
            continue
        if val is not None:
            lo, hi = f["rng"]
            if not (lo <= val <= hi):
                errors.append("%s %s 超出合理范围（%s–%s）" % (f["label"], val, lo, hi))
                continue
        rec[key] = val

    if isinstance(payload.get("segments"), dict):
        seg_warnings = []
        try:
            rec["segments"] = normalize_segments(payload["segments"], seg_warnings)
        except (OverflowError, ValueError):
            return None, "segments 数值无效"
        if seg_warnings:
            rec.setdefault("warnings", []).extend(seg_warnings)
    elif not partial:
        rec["segments"] = {}

    for f in TEXT_FIELDS:
        if f["key"] in payload or not partial:
            rec[f["key"]] = str(payload.get(f["key"]) or "")[:60]
    if "cycle_phase" in payload or not partial:
        rec["cycle_phase"] = str(payload.get("cycle_phase") or "")[:20]
    if "fasted" in payload or not partial:
        rec["fasted"] = 1 if payload.get("fasted", True) else 0

    if "note" in payload or not partial:
        rec["note"] = str(payload.get("note") or "")[:1000]
    if "images" in payload:
        images = []
        for item in payload.get("images") or []:
            rel = item.get("file") if isinstance(item, dict) else item
            safe = safe_image_rel(rel)
            if safe:
                images.append(safe)
        rec["images"] = images
    elif not partial:
        rec["images"] = []
    if "labels_seen" in payload:
        labels = payload.get("labels_seen")
        rec["labels_seen"] = labels if isinstance(labels, list) else []
    elif not partial:
        rec["labels_seen"] = []
    if "extras" in payload:
        rec["extras"] = payload.get("extras") if isinstance(payload.get("extras"), dict) else {}
    elif not partial:
        rec["extras"] = {}
    if "warnings" in payload:
        rec["warnings"] = payload.get("warnings") if isinstance(payload.get("warnings"), list) else []
    elif not partial and "warnings" not in rec:
        rec["warnings"] = []
    if "uncertain_fields" in payload:
        rec["uncertain_fields"] = payload.get("uncertain_fields") if isinstance(payload.get("uncertain_fields"), list) else []
    elif not partial:
        rec["uncertain_fields"] = []
    for key in ("brand", "confidence", "model"):
        if key in payload or not partial:
            rec[key] = str(payload.get(key) or ("medium" if key == "confidence" else ""))[:200]
    if "raw" in payload or not partial:
        rec["raw"] = payload.get("raw") if isinstance(payload.get("raw"), dict) else {}
    if errors:
        return None, "；".join(errors)
    return rec, None


class Handler(BaseHTTPRequestHandler):
    server_version = "BodyFat/1.0"
    cfg = None

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, fmt, *args):
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _guard_request(self, json_body=False):
        def reject(code, message):
            self.close_connection = True
            self._error(code, message)
            return False

        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1:
            return reject(400, "必须提供唯一 Host")
        address, port = self.server.server_address[:2]
        names = {address.lower()}
        if ipaddress.ip_address(address).is_loopback:
            names.update(("localhost", "127.0.0.1"))
        names = {"[%s]" % name if ":" in name else name for name in names}
        allowed_hosts = {"%s:%d" % (name, port) for name in names}
        if port == 80:
            allowed_hosts.update(names)
        host = hosts[0].strip().lower()
        if host not in allowed_hosts:
            return reject(403, "Host 不匹配本地服务")
        host_name = urlparse("http://" + host).hostname
        for name in ("Origin", "Referer", "Sec-Fetch-Site"):
            if len(self.headers.get_all(name, [])) > 1:
                return reject(400, "%s 不得重复" % name)
        for name in ("Origin", "Referer"):
            value = self.headers.get(name)
            if value is None:
                continue
            value = value.strip()
            if re.search(r"[\x00-\x20\x7f\\]", value):
                return reject(403, "%s 无效" % name)
            try:
                source = urlparse(value)
                if (source.scheme != "http" or source.netloc.lower() not in allowed_hosts
                        or source.hostname != host_name or (source.port or 80) != port
                        or source.fragment):
                    return reject(403, "%s 不匹配请求来源" % name)
                if name == "Origin" and value.lower() != "http://" + source.netloc.lower():
                    return reject(403, "Origin 无效")
            except ValueError:
                return reject(403, "%s 无效" % name)
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site.strip().lower() not in ("same-origin", "none"):
            return reject(403, "不允许跨站请求")
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get_all("Transfer-Encoding") or len(lengths) > 1:
            return reject(400, "不支持 Transfer-Encoding 或重复 Content-Length")
        if lengths and not re.fullmatch(r"[0-9]+", lengths[0].strip()):
            return reject(400, "Content-Length 无效")
        if json_body:
            types = self.headers.get_all("Content-Type", [])
            if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
                return reject(415, "Content-Type 必须是 application/json")
        return True

    # ---------- 基础响应 ----------
    def _send(self, code, body, content_type="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, code, obj, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False), extra=extra)

    def _error(self, code, message, extra=None):
        obj = {"error": message}
        if extra:
            obj.update(extra)
        self._json(code, obj)

    def _body_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return None, "请求体为空"
        limit = 60 * 1024 * 1024
        if length > limit:
            return None, "请求体过大"
        try:
            raw = self.rfile.read(length)
        except OSError:
            self.close_connection = True
            return None, "请求体读取失败或超时"
        if len(raw) != length:
            return None, "请求体不完整"
        try:
            def reject_constant(value):
                raise ValueError("非法 JSON 常量")
            payload = json.loads(raw.decode("utf-8"), parse_constant=reject_constant)
        except (UnicodeError, ValueError, RecursionError):
            return None, "请求 JSON 格式错误"
        if not isinstance(payload, dict):
            return None, "请求 JSON 必须是对象"
        return payload, None

    # ---------- GET ----------
    def do_GET(self):
        if not self._guard_request():
            return
        path = unquote(urlparse(self.path).path)
        try:
            if path == "/api/health":
                return self._json(200, {"ok": True, "time": datetime.now().isoformat(timespec="seconds")})
            if path == "/api/bootstrap":
                v = self.cfg["vision"]
                return self._json(200, {
                    "stats": db.stats(),
                    "vision": {"models": v["models"], "model": v["models"][0],
                               "configured": bool(v.get("api_key"))},
                    "fields": FIELDS,
                    "text_fields": TEXT_FIELDS,
                    "parts": [{"key": p, "label": PART_LABEL[p]} for p in PART_ORDER],
                    "seg_metrics": [{"key": m, "label": SEG_METRIC_LABEL[m], "unit": SEG_METRIC_UNIT[m]} for m in SEG_METRICS],
                    "today": datetime.now().strftime("%Y-%m-%dT%H:%M"),
                    "app": {"carb_cycle_start": self.cfg["app"].get("carb_cycle_start", "")},
                    "cloud": cloud.status(),
                })
            if path == "/api/records":
                return self._json(200, {"records": db.list_records()})
            m = re.fullmatch(r"/api/records/([0-9]+)", path)
            if m:
                rec_id = record_id_value(m.group(1))
                if rec_id is None:
                    return self._error(400, "记录 ID 无效")
                rec = db.get_record(rec_id)
                if not rec:
                    return self._error(404, "记录不存在")
                return self._json(200, {"record": rec})
            if path == "/api/export.csv":
                csv_text = "\ufeff" + db.export_csv()
                fname = "bodyfat-%s.csv" % datetime.now().strftime("%Y%m%d")
                return self._send(200, csv_text, "text/csv; charset=utf-8",
                                  {"Content-Disposition": 'attachment; filename="%s"' % fname})
            if path.startswith("/images/"):
                rel = path[len("/images/"):]
                safe = safe_image_rel(rel)
                if not safe:
                    return self._error(404, "图片不存在")
                p = IMAGE_DIR / safe
                ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
                return self._send(200, p.read_bytes(), ctype)
            # 独立 viewer 可选；缺失时 analyzer 仍提供完整 API。
            if path in ("/", "/index.html"):
                p = WEB_DIR / "index.html"
                if not p.is_file():
                    return self._json(200, {
                        "service": "bodyfat-analyzer", "mode": "api-only",
                        "message": "Viewer 未安装；可设置 BODYFAT_WEB_DIR 挂载静态页面。",
                        "endpoints": {"health": "/api/health", "bootstrap": "/api/bootstrap",
                                      "records": "/api/records", "export": "/api/export.csv"},
                    })
                return self._send(200, p.read_bytes(), "text/html; charset=utf-8")
            static = re.fullmatch(r"/([A-Za-z0-9_.-]+\.(?:css|js|svg|png|ico|woff2?))", path)
            if static:
                p = WEB_DIR / static.group(1)
                if p.is_file() and p.parent == WEB_DIR:
                    ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
                    return self._send(200, p.read_bytes(), ctype)
            return self._error(404, "页面不存在")
        except Exception as exc:
            log.exception("GET %s 失败", path)
            return self._error(500, "服务器错误：%s" % exc)

    # ---------- POST ----------
    def do_POST(self):
        if not self._guard_request(json_body=True):
            return
        path = unquote(urlparse(self.path).path)
        payload, err = self._body_json()
        if err:
            return self._error(400, err)
        try:
            if path == "/api/analyze":
                return self._analyze(payload)
            if path == "/api/cloud/retry":
                return self._json(200, cloud.retry_now(self.cfg))
            if path == "/api/records":
                rec, err = coerce_record(payload)
                if err:
                    return self._error(400, err)
                rec_id = db.save_record(rec)
                cloud.schedule_push(self.cfg)
                return self._json(201, {"record": db.get_record(rec_id)})
            return self._error(404, "接口不存在")
        except Exception as exc:
            log.exception("POST %s 失败", path)
            return self._error(500, "服务器错误：%s" % exc)

    def do_PUT(self):
        if not self._guard_request(json_body=True):
            return
        path = unquote(urlparse(self.path).path)
        m = re.fullmatch(r"/api/records/([0-9]+)", path)
        if not m:
            return self._error(404, "接口不存在")
        payload, err = self._body_json()
        if err:
            return self._error(400, err)
        rec_id = record_id_value(m.group(1))
        if rec_id is None:
            return self._error(400, "记录 ID 无效")
        try:
            existing = db.get_record(rec_id)
            if not existing:
                return self._error(404, "记录不存在")
            rec, err = coerce_record(payload, partial=True)
            if err:
                return self._error(400, err)
            if "warnings" not in payload and rec.get("warnings"):
                rec["warnings"] = existing.get("warnings", []) + rec["warnings"]
            merged = dict(existing)
            merged.update(rec)
            db.update_record(rec_id, merged)
            cloud.schedule_push(self.cfg)
            return self._json(200, {"record": db.get_record(rec_id)})
        except Exception as exc:
            log.exception("PUT %s 失败", path)
            return self._error(500, "服务器错误：%s" % exc)

    def do_DELETE(self):
        if not self._guard_request():
            return
        path = unquote(urlparse(self.path).path)
        m = re.fullmatch(r"/api/records/([0-9]+)", path)
        if not m:
            return self._error(404, "接口不存在")
        rec_id = record_id_value(m.group(1))
        if rec_id is None:
            return self._error(400, "记录 ID 无效")
        ok = db.delete_record(rec_id)
        if not ok:
            return self._error(404, "记录不存在")
        cloud.schedule_push(self.cfg)
        return self._json(200, {"ok": True})

    # ---------- 识别 ----------
    def _analyze(self, payload):
        if not self.cfg["vision"].get("api_key"):
            return self._error(400, "未配置 API Key，请设置 BODYFAT_API_KEY 或配置 vision.api_key")
        items = payload.get("images")
        if not isinstance(items, list) or not items:
            return self._error(400, "请至少上传一张图片")
        if len(items) > 6:
            return self._error(400, "一次最多上传 6 张图片")
        max_mb = float(self.cfg["app"].get("max_upload_mb", 25))
        max_bytes = int(max_mb * 1024 * 1024)
        max_encoded = 4 * ((max_bytes + 2) // 3)
        batch = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        batch_dir = IMAGE_DIR / batch
        batch_dir.mkdir(parents=True, exist_ok=True)
        saved = []
        succeeded = False
        try:
            for i, item in enumerate(items):
                if not isinstance(item, dict) or not isinstance(item.get("data"), str):
                    return self._error(400, "第 %d 张图片必须是包含 data 字符串的对象" % (i + 1))
                data = item["data"]
                if data.startswith("data:"):
                    header, sep, data = data.partition(",")
                    if not sep or len(header) > 100 or not header.endswith(";base64"):
                        return self._error(400, "第 %d 张图片 data URI 无效" % (i + 1))
                if len(data) > max_encoded:
                    return self._error(400, "第 %d 张图片超过 %.0f MB" % (i + 1, max_mb))
                try:
                    raw = base64.b64decode(data, validate=True)
                except (binascii.Error, ValueError):
                    return self._error(400, "第 %d 张图片 base64 解码失败" % (i + 1))
                if not raw:
                    return self._error(400, "第 %d 张图片为空" % (i + 1))
                if len(raw) > max_bytes:
                    return self._error(400, "第 %d 张图片超过 %.0f MB" % (i + 1, max_mb))
                vision.validate_image(raw)
                ext = sniff_ext(raw)
                name = "%02d%s" % (i + 1, ext)
                (batch_dir / name).write_bytes(raw)
                saved.append({"file": "%s/%s" % (batch, name), "name": str(item.get("name") or name)[:120]})
            paths = [IMAGE_DIR / s["file"] for s in saved]
            started = time.time()
            draft, meta, raw_model = vision.analyze(paths, note=str(payload.get("note") or ""), cfg=self.cfg)
            meta["total_elapsed"] = round(time.time() - started, 1)
            succeeded = True
            return self._json(200, {
                "draft": draft,
                "images": [{"file": s["file"], "url": "/images/" + s["file"], "name": s["name"]} for s in saved],
                "meta": meta,
                "raw": raw_model,
            })
        except vision.ImageInputError as exc:
            return self._error(400, str(exc))
        except vision.VisionError as exc:
            return self._error(502, str(exc), {"attempts": exc.attempts})
        except Exception:
            log.exception("识别失败")
            return self._error(500, "识别失败")
        finally:
            if not succeeded:
                # 仅清除此失败请求的新批次，不清理历史图片或远端对象。
                shutil.rmtree(batch_dir, ignore_errors=True)


def cleanup_orphans(days=0):
    """仅显式设置正数天数时删除长期未被记录引用的本地上传目录。"""
    if days <= 0 or not IMAGE_DIR.exists():
        return
    cutoff = time.time() - days * 86400
    referenced = set()
    for rec in db.list_records():
        for item in rec.get("images", []):
            referenced.add(item["file"].split("/")[0])
    for child in IMAGE_DIR.iterdir():
        if not child.is_dir():
            continue
        if child.name in referenced:
            continue
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                log.info("清理未引用的图片批次 %s", child.name)
        except OSError:
            pass


def serve(host=None, port=None, open_browser=None):
    ensure_dirs()
    cfg = load_config()
    cloud.sync_on_startup(cfg)  # 必须在 db.init_db() 之前：可能替换本地 db
    db.init_db()
    Handler.cfg = cfg
    host = host or cfg["server"].get("host") or "127.0.0.1"
    port = int(port or cfg["server"]["port"])
    cleanup_days = int(cfg["app"].get("cleanup_days", 0))
    if cleanup_days > 0:
        cleanup_orphans(cleanup_days)
    httpd = ThreadingHTTPServer((host, port), Handler)
    url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "::") else host, port)
    log.info("服务启动：%s", url)
    should_open = cfg["server"].get("open_browser", True) if open_browser is None else open_browser
    if should_open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    print("体脂档案已启动：%s  (Ctrl+C 退出)" % url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        httpd.server_close()
