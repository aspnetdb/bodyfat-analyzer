# bodyfat-analyzer · 体脂档案分析器

本地运行的体脂/健康档案 Python API / CLI：查询历史记录、CSV 导出、体测截图识别（视觉大模型）、人工确认后保存。SQLite 存储，纯本机单用户使用；配套 viewer 为独立产品（`bodyfat-viewer`），不是运行本产品的前置条件。

Python 3.9+，基础设施仅标准库；图片识别需本机可用的 Pillow（`requirements.txt` 声明 `Pillow>=9.0`，`requirements.lock` 固定既有验收环境版本）。无 npm 依赖、无构建步骤。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `src/app.py` | CLI / API 入口（serve、analyze、list、export） |
| `src/bodyfat/` | 核心模块：`server.py`（HTTP API）、`db.py`（SQLite 存储层）、`schema.py`（字段与节段定义）、`vision.py`（图片识别）、`cloud.py`（可选 OSS 同步）、`config.py` |
| `src/config.example.json` | 配置模板（不含任何真实凭据） |
| `src/package.py` | 打包脚本（src/release 归档 + SHA256SUMS） |
| `src/start.command` | macOS 启动器 |
| `docs/PRODUCT.md` | 产品定位、来源、技术栈、部署与安全边界（仓库副本，以私有 OSS 原件为准） |
| `docs/CHANGELOG.md` | 已发布构建的变更记录 |

## 本地运行

```sh
cd src
# 从模板制作私有配置（api_key 等留在本机，不入库）
cp config.example.json ~/bodyfat-config.json
BODYFAT_CONFIG=~/bodyfat-config.json python3 app.py serve --host 127.0.0.1 --port 8765 --no-open
```

CLI 用法：`python3 app.py analyze 图1.png [--save]`、`python3 app.py list`、`python3 app.py export 输出.csv`。环境变量 `BODYFAT_CONFIG` / `BODYFAT_DATA_DIR` / `BODYFAT_LOG_DIR` / `BODYFAT_WEB_DIR` 见 `docs/PRODUCT.md`。

## 安全边界

默认监听 `127.0.0.1:8765`，无用户认证：仅允许可信本机回环使用，不得暴露到公网、局域网、公开隧道、CDN 或反向代理。OSS 云同步默认关闭，凭据由本机 aliyun CLI profile 管理，代码不保存、不读取任何 AccessKey。健康数据（数据库、图片、日志）一律存于代码目录之外，不随仓库分发。

## 构建溯源与状态

- 本仓库首次提交的源码取自不可变构建 `20261121-071740-f3a55224` 的 src 包（SHA256 已按构建目录 `SHA256SUMS` 校验一致），文件内容与构建包相同、未改动。
- 代码主库为本 GitHub 仓库（2026-12-09 首推 main）；私有 OSS `codes/bodyfat-analyzer/` 继续保留发布产物（`builds/`、`latest.json`）作为部署取源，发布元数据不入库。
- `docs/` 下文档为仓库副本，内容与私有 OSS 原件一致，以原件为准。
