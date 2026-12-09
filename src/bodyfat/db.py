# -*- coding: utf-8 -*-
"""SQLite 存储层。"""
import csv
import io
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from .config import DB_PATH, IMAGE_DIR
from .schema import (FIELDS, PART_LABEL, PART_ORDER, SEG_METRICS, SEG_METRIC_LABEL,
                     SEG_METRIC_UNIT, TEXT_FIELDS)

FIELD_KEYS = [f["key"] for f in FIELDS]
TEXT_KEYS = [f["key"] for f in TEXT_FIELDS]

# 列名 -> SQLite 类型（用于建表与旧库迁移）
EXTRA_COLUMNS = {
    "water_mass_kg": "REAL", "protein_mass_kg": "REAL", "height_cm": "REAL", "age": "REAL",
    "waist_hip_ratio": "REAL", "skeletal_muscle_index": "REAL",
    "sex": "TEXT", "body_type": "TEXT", "body_shape": "TEXT",
    "cycle_phase": "TEXT", "fasted": "INTEGER DEFAULT 1",
}

META_COLUMNS = {
    "segments_json": "TEXT", "labels_json": "TEXT", "images_json": "TEXT",
    "extras_json": "TEXT", "warnings_json": "TEXT", "uncertain_json": "TEXT",
    "raw_json": "TEXT", "brand": "TEXT", "confidence": "TEXT", "model": "TEXT",
    "note": "TEXT", "created_at": "TEXT", "updated_at": "TEXT",
}


def connect():
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _all_columns():
    cols = {"id": "INTEGER PRIMARY KEY AUTOINCREMENT", "measured_at": "TEXT NOT NULL"}
    for f in FIELDS:
        cols[f["key"]] = "REAL"
    cols.update(EXTRA_COLUMNS)
    cols.update(META_COLUMNS)
    return cols


def init_db():
    cols = _all_columns()
    defs = ", ".join("%s %s" % (k, v) for k, v in cols.items())
    with connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS records (%s)" % defs)
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(records)").fetchall()}
        for name, typ in cols.items():
            if name not in existing and name != "id":
                conn.execute("ALTER TABLE records ADD COLUMN %s %s" % (name, typ))
        conn.execute("CREATE INDEX IF NOT EXISTS idx_records_time ON records(measured_at)")


def _now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _json(value, default):
    if value is None:
        return json.dumps(default, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False)


def _payload_values(rec):
    vals = [rec["measured_at"]]
    vals += [rec.get(k) for k in FIELD_KEYS]
    vals += [rec.get(k) for k in TEXT_KEYS]
    vals += [rec.get("cycle_phase") or "", 1 if rec.get("fasted", True) else 0]
    return vals


def save_record(rec):
    cols = ["measured_at"] + FIELD_KEYS + TEXT_KEYS + ["cycle_phase", "fasted"] + [
        "segments_json", "labels_json", "images_json", "extras_json", "warnings_json",
        "uncertain_json", "raw_json", "brand", "confidence", "model", "note",
        "created_at", "updated_at",
    ]
    vals = _payload_values(rec) + [
        _json(rec.get("segments"), {}),
        _json(rec.get("labels_seen"), []),
        _json(rec.get("images"), []),
        _json(rec.get("extras"), {}),
        _json(rec.get("warnings"), []),
        _json(rec.get("uncertain_fields"), []),
        _json(rec.get("raw"), {}),
        rec.get("brand") or "",
        rec.get("confidence") or "medium",
        rec.get("model") or "",
        rec.get("note") or "",
        _now(), _now(),
    ]
    sql = "INSERT INTO records (%s) VALUES (%s)" % (", ".join(cols), ", ".join(["?"] * len(cols)))
    with connect() as conn:
        cur = conn.execute(sql, vals)
        return cur.lastrowid


def update_record(rec_id, rec):
    imgs = [i.get("file") if isinstance(i, dict) else i for i in (rec.get("images") or [])]
    cols = ["measured_at"] + FIELD_KEYS + TEXT_KEYS + ["cycle_phase", "fasted"] + [
        "segments_json", "labels_json", "images_json", "extras_json", "warnings_json",
        "uncertain_json", "raw_json", "brand", "confidence", "model", "note", "updated_at",
    ]
    vals = _payload_values(rec) + [
        _json(rec.get("segments"), {}),
        _json(rec.get("labels_seen"), []),
        _json(imgs, []),
        _json(rec.get("extras"), {}),
        _json(rec.get("warnings"), []),
        _json(rec.get("uncertain_fields"), []),
        _json(rec.get("raw"), {}),
        rec.get("brand") or "",
        rec.get("confidence") or "medium",
        rec.get("model") or "",
        rec.get("note") or "",
        _now(),
    ]
    sql = "UPDATE records SET %s WHERE id=?" % ", ".join("%s=?" % c for c in cols)
    with connect() as conn:
        cur = conn.execute(sql, vals + [rec_id])
        return cur.rowcount > 0


def _image_url(path):
    return "/images/" + "/".join(quote(p) for p in str(path).split("/"))


def _row_to_record(row, include_raw=False):
    rec = {"id": row["id"], "measured_at": row["measured_at"]}
    for k in FIELD_KEYS:
        rec[k] = row[k]
    for k in TEXT_KEYS:
        rec[k] = row[k] or ""
    rec["cycle_phase"] = row["cycle_phase"] or ""
    rec["fasted"] = bool(row["fasted"]) if row["fasted"] is not None else True
    rec["segments"] = json.loads(row["segments_json"] or "{}")
    rec["labels_seen"] = json.loads(row["labels_json"] or "[]")
    images = json.loads(row["images_json"] or "[]")
    rec["images"] = [{"file": p, "url": _image_url(p)} for p in images if isinstance(p, str)]
    rec["extras"] = json.loads(row["extras_json"] or "{}")
    rec["warnings"] = json.loads(row["warnings_json"] or "[]")
    rec["uncertain_fields"] = json.loads(row["uncertain_json"] or "[]")
    rec["brand"] = row["brand"] or ""
    rec["confidence"] = row["confidence"] or "medium"
    rec["model"] = row["model"] or ""
    rec["note"] = row["note"] or ""
    rec["created_at"] = row["created_at"]
    rec["updated_at"] = row["updated_at"]
    if include_raw:
        rec["raw"] = json.loads(row["raw_json"] or "{}")
    return rec


def list_records(include_raw=False, limit=None):
    sql = "SELECT * FROM records ORDER BY measured_at DESC, id DESC"
    if limit:
        sql += " LIMIT %d" % int(limit)
    with connect() as conn:
        rows = conn.execute(sql).fetchall()
    return [_row_to_record(r, include_raw) for r in rows]


def get_record(rec_id, include_raw=True):
    with connect() as conn:
        row = conn.execute("SELECT * FROM records WHERE id=?", (rec_id,)).fetchone()
    return _row_to_record(row, include_raw) if row else None


def delete_record(rec_id):
    image_root = IMAGE_DIR.resolve()

    def image_paths(images_json):
        paths = set()
        for item in json.loads(images_json or "[]"):
            rel = item.get("file") if isinstance(item, dict) else item
            if not isinstance(rel, str) or not rel or "\x00" in rel:
                continue
            try:
                path = (image_root / rel).resolve()
                path.relative_to(image_root)
            except (OSError, RuntimeError, ValueError):
                continue
            if path != image_root:
                paths.add(path)
        return paths

    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT images_json FROM records WHERE id=?", (rec_id,)).fetchone()
        if not row:
            return False
        removed = image_paths(row["images_json"])
        conn.execute("DELETE FROM records WHERE id=?", (rec_id,))
        referenced = set()
        for remaining in conn.execute("SELECT images_json FROM records"):
            referenced.update(image_paths(remaining["images_json"]))
        # 保持写锁直到清理结束，避免检查引用后另一个写入抢先提交。
        for path in removed - referenced:
            try:
                if not path.is_file():
                    continue
                path.unlink()
                if path.parent != image_root:
                    path.parent.rmdir()
            except OSError:
                pass
    return True


def stats():
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        first = conn.execute("SELECT MIN(measured_at) FROM records").fetchone()[0]
        last = conn.execute("SELECT MAX(measured_at) FROM records").fetchone()[0]
    return {"count": n, "first": first, "last": last}


def export_csv():
    records = list_records()
    headers = ["测量时间"] + ["%s%s" % (f["label"], "(%s)" % f["unit"] if f["unit"] else "") for f in FIELDS]
    headers += [f["label"] for f in TEXT_FIELDS]
    headers += ["碳循环", "晨起空腹", "标签"]
    for m in ("fat_kg", "fat_pct", "skeletal_muscle_kg", "muscle_kg", "muscle_pct"):
        for p in PART_ORDER:
            headers.append("%s%s(%s)" % (PART_LABEL[p], SEG_METRIC_LABEL[m], SEG_METRIC_UNIT[m]))
    headers += ["设备/品牌", "备注", "识别置信度", "模型"]

    def fmt(v):
        if v is None:
            return ""
        if isinstance(v, float) and v.is_integer():
            return int(v)
        return v

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for r in reversed(records):  # 按时间正序，方便表格软件画图
        row = [r["measured_at"].replace("T", " ")[:16]]
        row += [fmt(r.get(f["key"])) for f in FIELDS]
        row += [r.get(f["key"], "") for f in TEXT_FIELDS]
        row += [r.get("cycle_phase", ""), "是" if r.get("fasted") else "否", r.get("note", "")]
        for m in ("fat_kg", "fat_pct", "skeletal_muscle_kg", "muscle_kg", "muscle_pct"):
            for p in PART_ORDER:
                row.append(fmt((r.get("segments") or {}).get(m, {}).get(p)))
        row += [r.get("brand", ""), r.get("note", ""), r.get("confidence", ""), r.get("model", "")]
        writer.writerow(row)
    return buf.getvalue()
