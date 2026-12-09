# 构建记录

- 20261121-071740-f3a55224 · 首个独立 Python API/CLI 构建，保留 SQLite 历史结构、查询/导出与人工确认识别；移除远端删除/裁剪，保护共享图片，保留部分更新未提交的时间和警告；校验图片与本地请求来源，模型错误正文脱敏。新增配置：BODYFAT_CONFIG、BODYFAT_DATA_DIR、BODYFAT_LOG_DIR、BODYFAT_WEB_DIR、BODYFAT_MODEL_ENDPOINT、BODYFAT_MODEL。破坏性：云同步默认关闭，孤立图片自动清理关闭，周期起点为空；写入 API 日期改为严格完整本地日期/时间，拒绝跨来源请求与非 JSON 写入。切换前须私下核对旧有效配置，未经批准不得启用云同步、清理或替换生产安装。配对 viewer：20261121-071740-f3a55224。
