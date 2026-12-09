# -*- coding: utf-8 -*-
"""可选 OSS 同步，默认关闭；本地可独立工作，不执行任何远端删除或裁剪。

显式启用后，启动时（serve 入口，先于 db.init_db）：
  - 云端没有 bodyfat.db → 把本地全量推上去（首次播种）
  - 本地 db 有未同步的修改 → 推送本地（单机单用户，本地胜）
  - 否则若云端 db 有变化 → 拉取覆盖本地并补齐图片（换机/重装场景）
写入后：防抖后台推送（db + images/）。失败时数据仍完整保存在本地 data/，
标记 dirty 并按指数退避自动重试（30s → 最长 15 分钟），恢复后自动补推；
重启时也会根据本地未同步状态继续补推。

凭据由本机 aliyun CLI 管理（~/.aliyun/config.json 的当前 profile），
本程序不保存、不读取任何 AccessKey；可用 oss.profile / OSS_PROFILE 指定 profile，
用 ALIYUN_BIN 指定 CLI 路径。同步范围：bodyfat.db 与 images/；
legacy/ 识别缓存与归档不参与日常同步（体积大、丢了只影响重复导入的去重缓存）。
"""
import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR, DB_PATH, IMAGE_DIR

log = logging.getLogger("bodyfat.cloud")

STATE_PATH = DATA_DIR / ".sync-state.json"

_lock = threading.Lock()
_timer = None
_retry_timer = None
_retry_attempt = 0
_status = {"mode": "off", "detail": "未启用", "last_push": ""}


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


# 推送失败后的自动重试：30s 起，指数退避，最长 15 分钟一次。
RETRY_BASE = max(1.0, _env_float("BODYFAT_CLOUD_RETRY_BASE", 30))
RETRY_MAX = max(RETRY_BASE, _env_float("BODYFAT_CLOUD_RETRY_MAX", 900))


class CloudError(Exception):
    pass


def status(cfg=None):
    """给 /api/bootstrap 暴露的同步状态。"""
    return dict(_status)


# ---------------------------------------------------------------- 配置与签名

def _aliyun_path():
    """定位本机 aliyun CLI；凭据完全由 CLI 自己管理。"""
    cands = [os.environ.get("ALIYUN_BIN"), shutil.which("aliyun"),
             os.path.expanduser("~/.local/bin/aliyun"),
             "/usr/local/bin/aliyun", "/opt/homebrew/bin/aliyun"]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def settings(cfg):
    """合并本程序配置；不可用返回 None。"""
    oss = (cfg or {}).get("oss") or {}
    if not oss.get("enabled"):
        return None
    prefix = (oss.get("prefix") or "").strip().strip("/")
    host = (oss.get("endpoint") or "").strip().replace("https://", "").replace("http://", "").rstrip("/")
    bucket = (oss.get("bucket") or "").strip()
    if not (host and bucket and prefix):
        return None
    if not _aliyun_path():
        return None
    return {"bucket": bucket, "prefix": prefix,
            "images_prefix": prefix + "/images/", "db_key": prefix + "/bodyfat.db",
            "host": host, "profile": oss.get("profile") or os.environ.get("OSS_PROFILE") or ""}


# ---------------------------------------------------------------- CLI 调用

def _uri(s, key=""):
    return "oss://%s/%s" % (s["bucket"], key)


def _common_args(s):
    args = ["--endpoint", s["host"]]
    if s.get("profile"):
        args += ["--profile", s["profile"]]
    return args


def _run(args, timeout=180):
    """执行 aliyun 命令；失败时抛 CloudError（保留服务端错误码便于排错）。"""
    exe = _aliyun_path()
    if not exe:
        raise CloudError("未找到本机 aliyun CLI；请安装并 aliyun configure 配置凭据")
    try:
        p = subprocess.run([exe] + args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CloudError("aliyun CLI 执行超时（%ss）" % timeout)
    except OSError as e:
        raise CloudError("无法执行 aliyun CLI：%s" % e)
    if p.returncode != 0:
        text = (p.stderr or p.stdout or "").strip()
        lines = [ln.strip() for ln in text.splitlines()
                 if ln.strip() and "elapsed" not in ln]
        raise CloudError(" ".join(lines[:3]) or ("aliyun CLI 退出码 %d" % p.returncode))
    return p.stdout


# ---------------------------------------------------------------- 原子操作

def remote_stat(s, key):
    """对象元信息 {etag,size,last_modified}；不存在返回 None。"""
    try:
        out = _run(["oss", "stat", _uri(s, key)] + _common_args(s))
    except CloudError as e:
        if "StatusCode=404" in str(e) or "NoSuchKey" in str(e):
            return None
        raise
    info = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip().lower()] = v.strip()
    try:
        size = int(info.get("content-length") or 0)
    except ValueError:
        size = 0
    return {"etag": info.get("etag", "").strip('"'), "size": size,
            "last_modified": info.get("last-modified", "")}


def put_file(s, path, key):
    path = str(path)
    ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
    _run(["oss", "cp", path, _uri(s, key), "-f",
          "--meta=Content-Type:%s" % ctype] + _common_args(s), timeout=600)
    return os.path.getsize(path)


def put_bytes(s, data, key, ctype="application/octet-stream"):
    tmp = DATA_DIR / ".upload.tmp"
    tmp.write_bytes(data)
    try:
        _run(["oss", "cp", str(tmp), _uri(s, key), "-f",
              "--meta=Content-Type:%s" % ctype] + _common_args(s), timeout=600)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def get_file(s, key, dest):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run(["oss", "cp", _uri(s, key), str(dest), "-f"] + _common_args(s), timeout=600)


_LS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\S+\s+(oss://.+)$")


def list_keys(s, prefix):
    """列出 prefix 下所有对象，返回 {key: size}（CLI 内部自动翻页）。"""
    out = _run(["oss", "ls", _uri(s, prefix)] + _common_args(s), timeout=300)
    base = "oss://%s/" % s["bucket"]
    rows = {}
    for line in out.splitlines():
        m = _LS_RE.match(line.strip())
        if m:
            key = m.group(2)
            if key.startswith(base):
                key = key[len(base):]
            rows[key] = int(m.group(1))
    return rows


# ---------------------------------------------------------------- 同步状态

def _read_state():
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(st):
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(STATE_PATH))


def db_snapshot():
    """用 SQLite 在线备份拿到一致性快照字节（WAL 下直接拷贝文件不安全）。"""
    tmp = DATA_DIR / ".db-snapshot.tmp"
    for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
        if p.exists():
            p.unlink()
    try:
        with sqlite3.connect(str(DB_PATH), timeout=15) as src, \
                sqlite3.connect(str(tmp)) as dst:
            src.backup(dst)
        return tmp.read_bytes()
    finally:
        for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            if p.exists():
                p.unlink()


# ---------------------------------------------------------------- 推送 / 拉取

def push_all(s):
    """上传 db 快照及新增/变更图片，更新同步状态；保留所有远端多余对象。"""
    snap = db_snapshot()
    put_bytes(s, snap, s["db_key"], "application/x-sqlite3")
    remote = list_keys(s, s["images_prefix"])
    uploaded = 0
    if IMAGE_DIR.is_dir():
        for path in sorted(IMAGE_DIR.rglob("*")):
            if not path.is_file() or path.name == ".DS_Store":
                continue
            rel = path.relative_to(IMAGE_DIR).as_posix()
            key = s["images_prefix"] + rel
            if remote.get(key) != path.stat().st_size:
                put_file(s, path, key)
                uploaded += 1
    st = _read_state()
    etag = (remote_stat(s, s["db_key"]) or {}).get("etag", "")
    st.pop("last_error", None)
    st.pop("last_attempt", None)
    st.update({"db_md5": hashlib.md5(snap).hexdigest(), "remote_db_etag": etag,
               "last_push": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "dirty": False})
    _write_state(st)
    _status.update({"mode": "ok", "detail": "", "last_push": st["last_push"]})
    log.info("云端推送完成：db %dB，图片上传 %d（不删除远端对象）", len(snap), uploaded)


def pull_all(s):
    """用云端 db 覆盖本地（覆盖前备份），并补齐缺失图片。"""
    tmp_db = DATA_DIR / ".pull-bodyfat.db"
    get_file(s, s["db_key"], tmp_db)
    snap = tmp_db.read_bytes()
    backup = DATA_DIR / ("backup-before-pull-%s.db" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    if DB_PATH.exists():
        with sqlite3.connect(str(DB_PATH), timeout=15) as src, \
                sqlite3.connect(str(backup)) as dst:
            src.backup(dst)
    for suffix in ("-wal", "-shm"):
        p = Path(str(DB_PATH) + suffix)
        if p.exists():
            p.unlink()
    os.replace(str(tmp_db), str(DB_PATH))
    remote = list_keys(s, s["images_prefix"])
    got = 0
    for key, size in remote.items():
        rel = key[len(s["images_prefix"]):]
        dest = IMAGE_DIR / rel
        if dest.exists() and dest.stat().st_size == size:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        get_file(s, key, dest)
        got += 1
    st = _read_state()
    etag = (remote_stat(s, s["db_key"]) or {}).get("etag", "")
    st.pop("last_error", None)
    st.pop("last_attempt", None)
    st.update({"db_md5": hashlib.md5(snap).hexdigest(), "remote_db_etag": etag,
               "last_push": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "dirty": False})
    _write_state(st)
    _status.update({"mode": "ok", "detail": "", "last_push": st["last_push"]})
    log.info("云端拉取完成：db %dB，图片补齐 %d 张", len(snap), got)


# ---------------------------------------------------------------- 入口

def sync_on_startup(cfg):
    """serve 启动时调用；必须在 db.init_db() 之前（可能替换 db 文件）。"""
    s = settings(cfg)
    if not s:
        _status.update({"mode": "off", "detail": "未启用、OSS 配置不完整或未找到本机 aliyun CLI", "last_push": _read_state().get("last_push", "")})
        log.info("云端同步未启用")
        return
    try:
        remote = remote_stat(s, s["db_key"])
        st = _read_state()
        if remote is None:
            if DB_PATH.exists():
                log.info("云端还没有数据库，把本地数据推上去")
                push_all(s)
            else:
                _status.update({"mode": "ok", "detail": "云端为空", "last_push": ""})
            return
        local_md5 = None
        if DB_PATH.exists():
            local_md5 = hashlib.md5(db_snapshot()).hexdigest()
        local_dirty = local_md5 is not None and local_md5 != st.get("db_md5")
        if local_dirty:
            log.info("本地有未同步的修改，推送到云端（本地优先）")
            push_all(s)
            return
        remote_etag = remote.get("etag", "")
        if remote_etag != st.get("remote_db_etag") or local_md5 is None:
            log.info("云端有更新的数据，拉取到本地")
            pull_all(s)
        else:
            st.update({"dirty": False})
            st.pop("last_error", None)
            st.pop("last_attempt", None)
            _write_state(st)
            _status.update({"mode": "ok", "detail": "", "last_push": st.get("last_push", "")})
            log.info("云端与本地一致，无需同步")
    except CloudError as e:
        _mark_dirty(e)
        _schedule_retry(cfg, e)
        log.warning("启动同步失败（转为离线模式，自动重试）：%s", e)


def _mark_dirty(err):
    """把未同步状态落盘；数据本身已在本机，重启后也能继续补推。"""
    st = _read_state()
    st["dirty"] = True
    st["last_error"] = str(err)[:500]
    st["last_attempt"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    _write_state(st)


def _clear_retry():
    global _retry_timer, _retry_attempt
    if _retry_timer is not None:
        _retry_timer.cancel()
    _retry_timer = None
    _retry_attempt = 0
    for key in ("next_retry", "attempt"):
        _status.pop(key, None)


def _schedule_retry(cfg, err):
    """推送失败后按指数退避自动重试；成功或手动重试时取消。"""
    global _retry_timer, _retry_attempt
    if _retry_timer is not None:
        _retry_timer.cancel()
        _retry_timer = None
    delay = min(RETRY_MAX, RETRY_BASE * (2 ** min(_retry_attempt, 8)))
    _retry_attempt += 1
    _status.update({
        "mode": "dirty", "detail": str(err),
        "last_push": _read_state().get("last_push", ""),
        "next_retry": time.strftime("%H:%M:%S", time.localtime(time.time() + delay)),
        "attempt": _retry_attempt,
    })
    log.warning("推送失败，已本地暂存；%d 秒后自动重试（第 %d 次）：%s", int(delay), _retry_attempt, err)

    def run():
        global _retry_timer
        _retry_timer = None
        _push_with_lock(cfg)

    _retry_timer = threading.Timer(delay, run)
    _retry_timer.daemon = True
    _retry_timer.start()


def retry_now(cfg):
    """手动触发一次补推（例如恢复 AK 后），返回最新状态。"""
    global _timer
    if _timer is not None:
        _timer.cancel()
        _timer = None
    _clear_retry()
    _push_with_lock(cfg)
    return status()


def _push_with_lock(cfg):
    s = settings(cfg)
    if not s:
        _clear_retry()
        _status.update({"mode": "off", "detail": "未启用、OSS 配置不完整或未找到本机 aliyun CLI"})
        return
    with _lock:
        try:
            push_all(s)
            _clear_retry()
        except CloudError as e:
            _mark_dirty(e)
            _schedule_retry(cfg, e)
        except Exception as e:
            log.exception("推送异常")
            _mark_dirty(e)
            _schedule_retry(cfg, e)


def schedule_push(cfg, delay=4.0):
    """显式启用同步后，记录增删改触发防抖推送；失败后自动退避重试。"""
    global _timer
    if not settings(cfg):
        return

    def run():
        global _timer
        _timer = None
        _push_with_lock(cfg)

    if _timer:
        _timer.cancel()
    _timer = threading.Timer(delay, run)
    _timer.daemon = True
    _timer.start()
