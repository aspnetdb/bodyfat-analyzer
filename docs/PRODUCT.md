# Bodyfat Analyzer

> 本文件为 GitHub 仓库副本（2026-12-09 主库化首推时自私有 OSS 复制，内容与原件一致，以 OSS 原件为准）。文中 `latest.json`、`builds/`、`ops/deploy-product.sh` 等指私有 OSS 产品目录内的发布元数据与工具，不随仓库分发。代码主库 = GitHub `aspnetdb/bodyfat-analyzer`。

独立的 Python API / CLI：查询历史记录、CSV 导出、图片识别、人工确认后保存。viewer 是另一个产品，不是运行查询的前置条件。沿用 `bodyfat/schema.py` 的字段、节段、别名及 `bodyfat/db.py` 的 SQLite 表与历史增列迁移；拆包不进行生产数据迁移。

## 来源、授权与验收范围

来自用户授权拆分的既有本地应用。原应用未发现 LICENSE；这里不新增开源许可、不臆造版权归属，也不授予公开再分发权。仅可在已获授权的私有环境部署；对外发布须另行厘清权利并获得授权。依赖的许可由依赖自身提供，不将其许可套用到本应用。

既有实际运行验收环境为 **macOS arm64、Python 3.9.6、Pillow 10.4.0、Chrome**，CLI / HTTP / 浏览器合成场景共 **190 项通过观察**。私人备份的查询兼容性已在本地单独核对，健康数据未随产品交付。以上不等于真实外部模型识别、可选 HEALTH 云同步在线行为或其他平台已经验证；这些尚未验证。未执行依赖安装或生产切换，未访问 HEALTH 云端健康数据。

## 独立部署与安全边界

需要 Python 3.9+。CLI / HTTP 基础设施使用标准库，图片识别需要本地可用的 Pillow；`requirements.txt` 声明 `Pillow>=9.0`，`requirements.lock` 固定既有环境版本 `Pillow==10.4.0`。查询/导出不调用模型，Pillow 只在识别图片时加载；aliyun CLI 仅用于显式启用的 OSS 同步。无 npm 依赖，不打包 Python、Pillow 或第三方 CLI。Python CLI 的跨平台范围以该平台的 Python 标准库及 Pillow 可用性为限；Windows/Linux 未经运行验证。`start.command` 仅为 macOS 启动器，使用 PATH 中的 `python3`，不会安装或自动切换虚拟环境。

以下为获批后的部署命令示例。校验归档摘要和成员后，解压到全新版本目录；归档唯一顶层为 `bodyfat-analyzer/`。在该目录中运行，不要求外层 `products/`：

```sh
# 已具备依赖的 Python；以下绝对路径均须换为自己的私有路径。
BODYFAT_CONFIG=/ABS/private/bodyfat/config.json \
BODYFAT_DATA_DIR=/ABS/private/bodyfat/data \
BODYFAT_LOG_DIR=/ABS/private/bodyfat/logs \
python3 app.py serve --host 127.0.0.1 --port 8765 --no-open
```

POSIX shell 如上；PowerShell 使用 `$env:BODYFAT_CONFIG` 等设置相同环境变量后运行 `python3 app.py ...`。依赖缺失时须另行获准，才在隔离环境按 `requirements.lock` 安装；不要用新虚拟环境覆盖现有环境。新安装可由 `config.example.json` 制作私有配置，但**不可覆盖原私人配置**；升级须先完成后文的有效配置核对。数据库、图片、日志、配置与版本目录分离，防止换代码时丢失数据。

默认监听 `127.0.0.1:8765`。**没有用户认证或授权；只允许可信本机单用户回环使用，不得暴露到公网、局域网、公开隧道、CDN 或反向代理。** 虽然 CLI 接受 `--host`，部署不得改为非回环地址；来源校验不能替代认证。

无 viewer 时 `GET /` 和 `/index.html` 返回 200 JSON，标明 `api-only`、查询入口及 viewer 配置提示。有 viewer 时，默认加载同级 `bodyfat-viewer/web/index.html`，也可用 `BODYFAT_WEB_DIR` 挂载静态目录。独立 viewer 在其解压目录运行 `python3 serve.py --backend http://127.0.0.1:8765 --port 8766 --no-open`，浏览器访问 `http://127.0.0.1:8766/`。它以固定回环上游同源代理 `/api/` 与 `/images/`；两个产品可独立替换，但须保持下述 API 契约兼容，不开放 CORS。

## 配置与环境变量

`root` 指含 `app.py` 的 analyzer 产品目录。JSON 配置与代码默认值递归合并；路径不从 JSON 读取。路径环境变量在进程导入时确定，支持 `~`，相对路径相对于启动工作目录；空路径变量使用默认值。环境变化后需重启进程。

| 环境变量 | 默认值 / 优先级与含义 |
| --- | --- |
| `BODYFAT_CONFIG` | `root/config.json`；不存在时使用代码默认值 |
| `BODYFAT_DATA_DIR` | `root/data`；数据库固定为其下 `bodyfat.db`，图片固定为其下 `images/` |
| `BODYFAT_LOG_DIR` | `root/logs`，日志文件为 `app.log` |
| `BODYFAT_WEB_DIR` | `root` 的同级 `bodyfat-viewer/web`；目录可以不存在 |
| `BODYFAT_MODEL_ENDPOINT` | 非空时覆盖 `vision.base_url`；默认 `https://coding.dashscope.aliyuncs.com/v1` |
| `BODYFAT_MODEL` | 非空时用一个模型替代 `vision.models` 的回退列表 |
| `BODYFAT_API_KEY` | 优先于 `DASHSCOPE_API_KEY`，再优先于 `vision.api_key`；默认空 |
| `DASHSCOPE_API_KEY` | 未提供 `BODYFAT_API_KEY` 时的兼容密钥环境变量 |
| `ALIYUN_BIN` | 可选 aliyun CLI 可执行路径；否则尝试 PATH 与已有常见安装路径 |
| `OSS_PROFILE` | `oss.profile` 非空时优先用配置，否则此变量，再否则 CLI 当前 profile |
| `BODYFAT_CLOUD_RETRY_BASE` | 重试起始秒数，默认 30，最小 1 |
| `BODYFAT_CLOUD_RETRY_MAX` | 重试最大秒数，默认 900，不小于起始秒数 |

模型 URL 仍按 `base_url.rstrip('/') + '/chat/completions'` 构造；endpoint 应是 API 基址，不要包含 `/chat/completions`。CLI `analyze --model` 优先于 `BODYFAT_MODEL`，后者优先于配置模型列表。未覆盖时依次尝试 `kimi-k2.5`、`qwen3.6-plus`、`qwen3.7-plus`；配置 `models` 为空时沿用 `vision.model` 或 `qwen3.6-plus` 回退。

服务地址仅通过 `serve --host/--port` 或 `server.host/port` 设置，CLI 优先；没有新增地址环境变量。代码默认 `server.open_browser=true`，示例配置使用 false；`--no-open` 可禁止打开浏览器。

密钥与私人 OSS 配置仅放私有配置或环境中，不写入示例。`app.carb_cycle_start` 默认空；`app.cleanup_days=0` 关闭启动时的本地孤立图片清理。代码仍有正数启用清理的能力，但本部署要求保持 0，不得重新启用自动删除。默认下有效的已上传但未保存图片会保留；失败请求仅清理该请求新建的批次。

## CLI 契约

```sh
python3 app.py
python3 app.py serve --host 127.0.0.1 --port 8765 --no-open
python3 app.py list
python3 app.py export report.csv
python3 app.py analyze report.png detail.png --note "可选备注" --json
python3 app.py analyze report.png --model MODEL_NAME --save
```

- 无子命令等同启动服务；`start.command` 保留该行为。
- `list` 按测量时间倒序打印本地记录；`export [output]` 输出带 UTF-8 BOM 的 CSV，默认工作目录下 `bodyfat-export.csv`，按时间正序导出，会覆盖指定输出文件。
- `analyze images... [--note TEXT] [--model NAME] [--json] [--save]` 接收 1–6 张图片，合并为一份识别草稿。无 `--save` 不写记录；`--json` 输出 `{draft, meta, raw}`，否则输出人读文本。识别失败返回退出码 2；文件不存在时退出。
- `--save` 复制原图并追加一条记录。重复运行仍会追加，**不去重**。`--json --save` 仍在 JSON 后打印保存提示，不能把完整 stdout 当单个 JSON 文档解析。
- CLI-only 的 `--save` **不调用云同步**，即使配置启用 OSS；此行为未改。随后若启动已启用同步的服务，其启动同步可能推送本地变化。
- CLI 启动会创建配置的数据/日志目录并初始化所需数据库；查询不要求模型密钥或 OSS 配置。

## HTTP API 契约

默认基址 `http://127.0.0.1:8765`。POST / PUT 必须带 `Content-Type: application/json`、UTF-8 JSON **对象**和正确 `Content-Length`；包括云端重试也需发送 `{}`。请求体上限 60 MiB。不接受 Transfer-Encoding 或重复 Content-Length。无分页、过滤、用户认证或新增路由；错误采用 `{ "error": "说明" }`。

所有 API 请求先检查唯一且匹配本地监听地址/端口的 Host。Origin、Referer、Sec-Fetch-Site（Fetch Metadata）如有提供则不能重复，且须通过同源/本地校验；Fetch Metadata 只接受 `same-origin` 或 `none`。analyzer 允许不带浏览器来源头的本地 CLI / 固定代理请求；viewer 的写请求则额外要求精确同源 Origin，不能混淆两者。来源保护不是用户鉴权，也不是允许网络暴露的理由。

| 方法与路径 | 成功响应 / 行为 |
| --- | --- |
| `GET /api/health` | 200 `{ok, time}` |
| `GET /api/bootstrap` | 200 `{stats, vision, fields, text_fields, parts, seg_metrics, today, app, cloud}`；vision 仅模型列表、首选模型和 configured 标志，不返回密钥 |
| `GET /api/records` | 200 `{records: [...]}`，按 `measured_at DESC, id DESC`；列表不含 raw |
| `GET /api/records/{id}` | 200 `{record: {...}}`，详情包含 raw；不存在 404 |
| `GET /api/export.csv` | 200，UTF-8 BOM CSV 附件 |
| `GET /images/{relative-file}` | 200 图片；仅数据图片目录内现有文件，非法/不存在路径 404 |
| `POST /api/analyze` | 200 `{draft, images, meta, raw}`；保存上传原图，但不保存记录 |
| `POST /api/records` | 201 `{record: {...}}`，追加记录 |
| `PUT /api/records/{id}` | 200 `{record: {...}}`，只校验提交字段，再与原记录合并更新；不存在 404 |
| `DELETE /api/records/{id}` | 200 `{ok: true}`，删除记录及不再被其他记录引用的本地关联图片；共享引用图片保留；不存在 404 |
| `POST /api/cloud/retry` | 200 同步状态对象；未启用/未配置时保持 off，不执行云操作 |

识别请求：`{"images":[{"name":"report.png","data":"BASE64_OR_DATA_URI"}],"note":""}`。`images` 必须为非空数组，元素必须是包含 data 字符串的对象。支持标准严格 base64 或 `data:image/png;base64,...` 等 URI；无效编码、空图片、单图超出 `app.max_upload_mb`（默认 25 MiB）、损坏/不支持图片、超过 40,000,000 像素均返回 400，且不调用模型。使用 Pillow verify 加完整首帧解码；不再绕过 Pillow 直接发送原文件。HEIC 等格式取决于本地 Pillow 解码支持，不额外安装插件。模型 HTTP 失败仅记录/返回状态码，不泄露其错误响应正文；全部模型失败为 502，包含 attempts。缺少密钥为 400。

POST 新记录必须有 `measured_at` 字符串；PUT 可省略。API 只接受有效日历日期 `YYYY-MM-DD`，或完整本地时间 `YYYY-MM-DD[T或空格]HH:MM[:SS[.fraction]]`（`[T或空格]` 必选其一；秒及小数为可选，fraction 为一位以上数字且只能跟在秒后）。例如 `2026-01-02`、`2026-01-02T08:30`、`2026-01-02 08:30:45.123`。不接受时区、`Z`、偏移量、斜杠日期或省略年份，不猜年份/当前时间。日期补 `T00:00`，时间中的空格变为 `T`，显式秒与小数保留。

部分 PUT 不重新规范化未提交的测量时间，保留原 `measured_at`（包括历史秒/小数）及未提交的 warnings；若节段校验产生新 warnings，则追加到原 warnings。`created_at` 保留，`updated_at` 正常记录本次修改时间，不保证它不变。显式提交 warnings 则以该字段的处理结果为准。

数值字段可放顶层或 `fields` 对象，规范键及范围见 bootstrap / schema。保留 `segments`、`images`（相对路径字符串或 `{file}`）、`labels_seen`、`extras`、`warnings`、`uncertain_fields`、`brand`、`confidence`、`model`、`note`、`raw` 以及原有文本/周期/空腹字段。不存在或非法图片引用被忽略。数值解析、节段规范化和存储 schema 沿用原规则。非对象 JSON、已知类型/数值溢出错误、无效 ID 范围返回 400。

**OCR 草稿不是上述写入 API 的日期解析器。** `schema.normalize_datetime` / `normalize_draft` 保留既有容错：识别缺少年份时可按当年推断，时间缺失/无法识别时可回退并生成警告，供人工核对；不应把草稿容错描述成 API 允许模糊日期。

## 可选 OSS 与最终切换限制

默认 `oss.enabled=false`，bucket / endpoint / prefix 均为空；只有在私有配置显式启用并提供三项非空值、且本机存在 aliyun CLI 时才同步。凭据由 CLI 管理，使用 `--endpoint`，本程序不读取 AccessKey。

保留原有启用后的行为：服务启动在初始化数据库前同步；本地未同步修改优先上传，云端变化可覆盖本地数据库（先备份）并补齐图片；服务端记录增删改触发防抖上传及指数退避重试。同步范围仍为数据库与图片，不包含 legacy 缓存。真实模型识别会把待识别图片送至所配置模型端点，不能把默认关闭 OSS 误认为模型离线。

**完全移除了远端删除函数与 push_all 的远端裁剪。** 仅允许读、列举、上传；本地缺失的远端图片保留。仍会覆盖同名数据库快照/变更图片，所以这不是不可变备份；本地删除记录后上传的新数据库快照也会反映该删除，但不执行远端对象删除。

`oss.enabled=false`、`app.cleanup_days=0`、`app.carb_cycle_start=""` 是相对原应用的**破坏性运维默认值变更**，不是无感替换。未来任何获批切换前，必须在私有环境列明原应用的完整有效配置（含旧代码隐式默认值），明确映射服务地址/端口、模型、周期、清理策略、OSS 地址/前缀/启用状态、数据与日志路径，并记录差异及批准决定。经批准且不涉及删除的原有效值须显式写入私有配置，不能让新默认值静默代替，也不能把安全示例覆盖生产配置。**不得重新启用删除/自动清理，不得恢复远端裁剪；cleanup_days 保持 0**，原删除策略只记录差异而不恢复。云同步仍默认关闭，只有另行明确批准后才可启用；HEALTH 云端健康数据访问和生产切换尚未获批。

## 构建与交付边界

打包仅需 Python 3.9+ 标准库；不会导入应用、安装依赖、启动服务、调用模型、上传或修改数据。发布负责人须先在产品根目录写好含所选 build ID 的 `CHANGELOG.md`；缺少任何白名单文件都会失败。本目录的 `package.py` 为构建源文件，仅收入 src，不收入 release。release 是可直接解释执行的 Python 代码包，不是包含运行环境的二进制安装包。

| 归档 | 明确白名单 |
| --- | --- |
| release | `app.py`、`start.command`、`bodyfat/__init__.py`、`bodyfat/cloud.py`、`bodyfat/config.py`、`bodyfat/db.py`、`bodyfat/schema.py`、`bodyfat/server.py`、`bodyfat/vision.py`、`config.example.json`、`requirements.txt`、`requirements.lock`、`PRODUCT.md`、`CHANGELOG.md` |
| src | release 全部文件，加 `package.py` |

在源码产品根目录执行以下示例，替换编号和绝对路径。`--build`、`--output` 必填，build 必须匹配 `[0-9]{8}-[0-9]{6}-[0-9a-fA-F]{8}`；示例编号不是已发布版本。输出父目录必须预先存在且为私有真实目录；analyzer/viewer 使用不同输出父目录。

```sh
python3 package.py --build 20260101-000000-a1b2c3d4 --output /ABS/private/builds/analyzer
```

成功只创建全新的 `/ABS/private/builds/analyzer/20260101-000000-a1b2c3d4/`，其中恰好三个文件：

- `bodyfat-analyzer-src-20260101-000000-a1b2c3d4.tar.gz`
- `bodyfat-analyzer-release-20260101-000000-a1b2c3d4.tar.gz`
- `SHA256SUMS`（恰好两条归档的 SHA-256 摘要及文件名）

每个 tar 的全部成员均是唯一 `bodyfat-analyzer/` 顶层下的普通文件；不递归扫描目录。输入文件/目录路径拒绝符号链接，文件拒绝硬链接、设备、FIFO 等特殊文件及不安全路径。输出 build 目录已存在（含链接）则失败，不覆盖。构建中途失败可能留下不完整的新目录；不得把它当发布物，须人工核查，脚本不自动删除或覆盖。

文件按名排序；tar 使用 USTAR，uid/gid 为 0、owner/group 名为空、mtime 为 0；gzip 无原始文件名且 mtime 为 0。`start.command` 和源包 `package.py` 保持可执行的 0755，其余 0644。无 macOS 扩展属性、资源叉或 AppleDouble 元数据。同一输入内容及相同 Python/zlib 工具链可在不同全新输出父目录复现同一归档字节；跨压缩库版本不承诺摘要相同。

明确排除 `config.json`、数据/数据库/WAL/SHM、健康图片、日志、备份、凭据、虚拟环境、缓存、`runtime-evidence`、验收 harness；白名单外的文件不被读取或打包。白名单不是内容脱敏器，交付前仍须核对 CHANGELOG/文档/示例无私密内容。**私人健康数据、私人配置和凭据不得写入源码或代码发布 OSS**；既有独立私人数据备份不是代码发布物。`latest.json` 是外部发布指针，不在归档或本地构建产物中；本地打包脚本从不上传或创建/更新发布指针。用户已授权在成功验证后上传代码发布物，但上传和发布指针变更必须等待所有强制扫描门禁通过并获扫描批准；打包成功不等于扫描批准，也不授予生产切换或 HEALTH 云同步权限。摘要用于完整性核对，不是签名或再分发许可。

## 升级与独立回滚

1. 未来获批部署时，先核对对应 `SHA256SUMS`、归档白名单和 CHANGELOG，再解压到新的私有版本目录，保留原安装和旧代码。不要直接解压覆盖运行目录，不要把旧数据/配置复制进代码归档。
2. 停止写入及可能操作同一数据的进程，先保留数据库与关联图片的一致性私有快照；有 WAL 时不能只复制正在运行的 `bodyfat.db`。配置、依赖环境和启动参数也在私下保留。按上节核对原有效配置，数据/日志/配置使用稳定的外部绝对路径，cleanup 保持 0、云保持关闭。
3. 获批切换只替换 analyzer 代码；用同一私有路径启动新版本并核对查询/导出和 viewer API 兼容性。查询优先核对不需要模型或云。不要让两个 analyzer 同时操作同一库，也不要凭本说明执行未批准的生产切换。
4. 需要回滚时先停新 analyzer，选择已知兼容当前数据库、且不会重新启用删除或云覆盖的旧代码版本；保留当前私有配置、依赖环境及数据路径，重启回环服务。viewer 可独立保持或回滚到兼容版本。**代码回滚不回滚数据，必须保留切换以来的新测量、编辑及关联图片**；不要用安全示例覆盖私有配置。
5. 如旧代码不兼容当前数据/安全边界，暂停回滚，不自动降级数据库。数据库恢复是另一项需明确批准的操作：先保留当前一致性快照及所有新增数据，确定恢复点、关联图片和增量合并方案，再在独立副本验证。**不得直接覆盖在线数据库或用旧备份抹去新记录**；快照恢复不属于常规代码回滚，也不得触发远端删除。
