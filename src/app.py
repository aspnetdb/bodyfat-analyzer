# -*- coding: utf-8 -*-
"""体脂档案命令行入口。

  python3 app.py                         启动本地 API（可选 viewer，默认）
  python3 app.py serve --port 8765
  python3 app.py analyze 图1.png [图2.png] [--note 早晨空腹] [--save]
  python3 app.py list
  python3 app.py export [输出.csv]
"""
import argparse
import json
import logging
import sys
import uuid
from datetime import datetime
from pathlib import Path

from bodyfat import db, vision
from bodyfat.config import IMAGE_DIR, LOG_DIR, ensure_dirs, load_config
from bodyfat.schema import FIELD_MAP, FIELDS, PART_LABEL, PART_ORDER, SEG_METRIC_LABEL, SEG_METRIC_UNIT


def setup_logging():
    ensure_dirs()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.StreamHandler(sys.stderr),
                  logging.FileHandler(str(LOG_DIR / "app.log"), encoding="utf-8")],
    )


def print_human(draft, meta):
    dt = draft["measured_at"].replace("T", " ")
    print("测量时间：%s" % dt)
    print("识别模型：%s（%.1fs，%s）" % (meta["model"], meta["elapsed"], draft.get("confidence")))
    print("─" * 46)
    for f in FIELDS:
        v = draft.get(f["key"])
        if v is not None:
            print("%-8s %s %s" % (f["label"], v, f["unit"]))
    seg = draft.get("segments") or {}
    if seg:
        print("─" * 46)
        for m in ("fat_kg", "fat_pct", "skeletal_muscle_kg", "muscle_kg", "muscle_pct"):
            vals = seg.get(m) or {}
            if not vals:
                continue
            print("%s：" % SEG_METRIC_LABEL[m])
            for p in PART_ORDER:
                if p in vals:
                    print("  %-4s %s %s" % (PART_LABEL[p], vals[p], SEG_METRIC_UNIT[m]))
    if draft.get("warnings"):
        print("─" * 46)
        print("注意：" + "；".join(draft["warnings"]))
    if draft.get("notes"):
        print("模型备注：" + draft["notes"])


def cmd_analyze(args):
    cfg = load_config()
    paths = [Path(p) for p in args.images]
    for p in paths:
        if not p.is_file():
            sys.exit("文件不存在：%s" % p)
    try:
        draft, meta, raw = vision.analyze(paths, note=args.note, model_override=args.model, cfg=cfg)
    except vision.VisionError as exc:
        print("识别失败：" + str(exc), file=sys.stderr)
        for a in exc.attempts:
            print("  - %s: %s" % (a.get("model"), a.get("error")), file=sys.stderr)
        sys.exit(2)
    if args.json:
        print(json.dumps({"draft": draft, "meta": meta, "raw": raw}, ensure_ascii=False, indent=2))
    else:
        print_human(draft, meta)
    if args.save:
        batch = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        batch_dir = IMAGE_DIR / batch
        batch_dir.mkdir(parents=True, exist_ok=True)
        images = []
        for i, p in enumerate(paths):
            name = "%02d%s" % (i + 1, p.suffix.lower() or ".jpg")
            (batch_dir / name).write_bytes(p.read_bytes())
            images.append("%s/%s" % (batch, name))
        rec = {
            "measured_at": draft["measured_at"],
            "segments": draft.get("segments") or {},
            "images": images,
            "labels_seen": draft.get("labels_seen") or [],
            "extras": draft.get("extras") or {},
            "warnings": draft.get("warnings") or [],
            "uncertain_fields": draft.get("uncertain_fields") or [],
            "brand": draft.get("brand") or "",
            "confidence": draft.get("confidence") or "medium",
            "model": meta.get("model") or "",
            "note": args.note or "",
            "raw": raw,
        }
        for f in FIELDS:
            rec[f["key"]] = draft.get(f["key"])
        db.init_db()
        rec_id = db.save_record(rec)
        print("\n已保存记录 #%d" % rec_id)


def cmd_list(args):
    db.init_db()
    records = db.list_records()
    if not records:
        print("还没有记录。")
        return
    print("%-4s %-17s %8s %8s %8s %8s" % ("ID", "测量时间", "体重", "体脂率", "骨骼肌量", "内脏脂肪"))
    for r in records:
        def f(k, unit=""):
            v = r.get(k)
            return ("%g%s" % (v, unit)) if v is not None else "—"
        print("%-4d %-17s %8s %8s %8s %8s" % (
            r["id"], r["measured_at"].replace("T", " ")[:16],
            f("weight_kg", "kg"), f("body_fat_pct", "%"),
            f("skeletal_muscle_kg", "kg"), f("visceral_fat_level")))
    print("\n共 %d 条。" % len(records))


def cmd_export(args):
    db.init_db()
    out = Path(args.output or "bodyfat-export.csv")
    out.write_text("\ufeff" + db.export_csv(), encoding="utf-8")
    print("已导出：%s" % out.resolve())


def main(argv=None):
    parser = argparse.ArgumentParser(description="体脂秤报告识别与长期记录")
    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="启动本地 API（可选 viewer，默认）")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--no-open", action="store_true", help="不自动打开浏览器")

    p_an = sub.add_parser("analyze", help="识别图片并打印数据")
    p_an.add_argument("images", nargs="+")
    p_an.add_argument("--note", default="")
    p_an.add_argument("--model", default=None)
    p_an.add_argument("--json", action="store_true", help="输出完整 JSON")
    p_an.add_argument("--save", action="store_true", help="把识别结果写入数据库")

    sub.add_parser("list", help="列出全部记录")

    p_ex = sub.add_parser("export", help="导出 CSV")
    p_ex.add_argument("output", nargs="?", default=None)

    args = parser.parse_args(argv)
    setup_logging()
    ensure_dirs()
    if args.cmd == "analyze":
        return cmd_analyze(args)
    if args.cmd == "list":
        return cmd_list(args)
    if args.cmd == "export":
        return cmd_export(args)
    # 默认 serve
    from bodyfat.server import serve
    no_open = getattr(args, "no_open", False) if args.cmd == "serve" else False
    serve(host=getattr(args, "host", None), port=getattr(args, "port", None),
          open_browser=False if no_open else None)


if __name__ == "__main__":
    main()
