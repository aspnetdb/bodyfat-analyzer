#!/bin/bash
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3，请先安装 Python 3.9 或更新版本。"
  read -r -p "按回车键退出..."
  exit 1
fi
exec python3 app.py
