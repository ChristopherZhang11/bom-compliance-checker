# BOM 关键器件归档校核系统 v2.0 (BOM Compliance Checker)

一个轻量级、零前端构建依赖的 **BOM 关键器件合规校核与技术协议管理 Web 系统**，面向工业电气 / 电力电子 / 装备制造研发与工程团队。  
后端基于 **Python 3.9+ 标准库 + SQLite**（仅依赖 `openpyxl` 与 `pypdf`），前端为单文件原生 HTML/CSS/JS，支持接入任意 **OpenAI 兼容大模型 API**（如 DeepSeek、本地 vLLM / Ollama 等）自动解析客户技术协议、器件清单与变更邮件。

> 本仓库为**纯框架脱敏开源版**：不含任何企业内部物料库、真实客户协议、BOM 样例或生产数据库，开箱内置极简脱敏演示数据供快速体验。

---

## 核心特性

### 1. 三级规则优先级引擎
系统按以下严格优先级合并并判定每一类关键器件的允许品牌与型号：
1. **Tier 3 — 项目级强制指定（最高优先级）**：客户项目邮件 / 变更单对特定项目的单一指定，自动覆盖协议与白名单。
2. **Tier 2 — 机型技术协议**：支持单客户多平台协议共存（按 `agreement_key` 独立版本管理，发布新版本仅替代同标识旧版）。
3. **Tier 1 — 客户通用白名单**：客户级兜底白名单。

### 2. 底线子集校核与树形层级定位
- **底线子集原则**：当 BOM 某行包含 `A 或 B` 多替代料时，**所有候选替代料必须全部落在允许范围内**，任一越界项自动标红并明确提示需剔除的具体料号/型号。
- **层级树解析**：解析 BOM Excel 结构级别（`L0 -> L1 -> L2 -> L3`）及完整父级描述，精准区分同类别不同位置器件（如网侧 IGBT / 机侧 IGBT / Chopper IGBT），无法确定归属时自动标黄（`REVIEW`）提醒人工复核。
- **标红归档 Excel 报告**：自动生成双视图 Excel 报告（置顶「校核汇总」一一对应对照表 + 原 BOM 表右侧追加标红/标黄/标绿判定列）。
- **影子模式参数比对**：对于协议仅规定电气参数（未指定品牌/型号）的条款，自动执行参数比对并作为参考视图展示，不阻断归档结论。

### 3. AI 辅助协议提取 + 在线二次校对
- 支持拖拽上传 `.pdf` / `.docx` / `.xlsx` / `.xlsm` / `.txt` / `.json` 或直接粘贴邮件正文。
- 自动过滤目录页与空白确认模板，召回集中器件表及长文档中散落的品牌限制条款。
- 提取结果支持在线增删改、版本历史回溯与人工二次校对后发布生效。

### 4. ERP 物料主数据热更新
- 内置物料编码 / 厂家 / 型号索引（[app/data/material_catalog.csv](app/data/material_catalog.csv) 为 15 行示例数据）。
- 管理员与产品经理可在 Web 页面拖拽上传企业自己的 ERP 物料表（`.xlsx` / `.xlsm` / `.csv`），支持**增量合并**或**全量替换**，自动备份旧库并即时热刷新内存索引，无需重启服务。
- 也支持外部系统直接通过 `POST /api/material_catalog/import` 接口同步。

### 5. 三角色 RBAC 与数据隔离保密机制

| 角色 | 权限与数据隔离范围 |
| :--- | :--- |
| **系统管理员 (`admin`)** | 全局管理：账号增删改/批量建号、注册口令配置、客户词表维护、LLM API 配置、物料库热更新、查看与下载全部校核报告 |
| **项目经理 (`proj_mgr`)** | 仅可上传 BOM 执行校核、查看及下载**本人**的校核历史与标红 Excel 报告；严格隔离他人记录，不可访问管理接口 |
| **产品经理 (`pm`)** | 上传与维护**本人**创建的协议/白名单/项目与强制指定、更新物料库、查看命中本人协议的校核统计结论；**严格禁止下载 BOM Excel 原表/报告**（接口级返回 `403`） |

---

## 目录结构

```text
bom-compliance-checker-github/
├── run_server.py                 # 服务启动入口（支持 --host / --port 及环境变量）
├── requirements.txt              # Python 依赖（仅 openpyxl, pypdf）
├── 启动服务.bat                   # Windows 一键启动脚本
├── 静默启动.vbs                   # Windows 后台静默启动脚本
├── app/
│   ├── db.py                     # SQLite 数据库层、永久会话与系统配置
│   ├── seeddata.py               # 脱敏演示数据初始化（首次启动自动建库）
│   ├── server.py                 # HTTP API 服务、RBAC 鉴权与静态托管
│   ├── data/
│   │   └── material_catalog.csv  # 示例物料主数据（15 行合成演示数据）
│   ├── engine/
│   │   ├── bom_parser.py         # BOM Excel 层级树解析与特征提取
│   │   ├── checker.py            # 三级规则合并、底线子集判定与豁免引擎
│   │   ├── llm_extractor.py      # PDF/Word/Excel/文本预处理与 OpenAI 兼容 LLM 提取
│   │   ├── matching.py           # 品牌中英文归一化与型号规范化比对
│   │   ├── material_catalog.py   # ERP 物料主数据索引与热更新模块
│   │   ├── param_check.py        # 影子模式电气参数解析与比对
│   │   └── report.py             # 原表标红 + 汇总对照表 Excel 报告生成
│   └── web/
│       └── index.html            # 单文件原生前端页面
└── data/                         # 运行时自动生成 SQLite 库、上传文件与报告（已 gitignore）
```

---

## 快速开始

### 1. 安装依赖（Python 3.9+）

```bash
pip install -r requirements.txt
```

> 离线内网环境可将 `openpyxl`、`et_xmlfile`、`pypdf` 放入根目录 `vendor/` 文件夹，`run_server.py` 会自动优先挂载 `vendor/`。

### 2. 启动服务

```bash
python run_server.py --host 0.0.0.0 --port 8765
```

Windows 用户也可直接双击 `启动服务.bat`。  
启动后浏览器访问：`http://127.0.0.1:8765`

### 3. 默认演示账号

首次启动会自动初始化 `data/bomcheck_v2.db` 与脱敏演示数据：

| 角色 | 账号 | 初始密码 | 说明 |
| :--- | :--- | :--- | :--- |
| 系统管理员 | `admin` | `admin123` | 登录后请立即修改密码 |
| 示例产品经理 | `pm_demo` | `demo1234` | 可在管理后台停用或删除 |

> 产品经理自助注册默认口令为 `PM2026`，管理员可在「客户与资料库 -> 账号与权限管理」中随时修改或留空关闭。

---

## 环境变量配置（可选）

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `BOMCHECK_HOST` | `0.0.0.0` | 服务监听地址 |
| `BOMCHECK_PORT` | `8765` | 服务监听端口 |
| `DEEPSEEK_BASE_URL` | `""` | OpenAI 兼容 API Base URL（如 `https://api.deepseek.com/v1`） |
| `DEEPSEEK_API_KEY` | `""` | LLM API Key（也可在管理员 Web 后台配置并存入 SQLite） |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 默认模型名称 |
| `DEEPSEEK_TIMEOUT` | `300` | 单次 LLM 请求超时时间（秒） |
| `PM_REGISTER_CODE` | `PM2026` | 产品经理自助注册初始口令 |
| `INHOUSE_MODEL_PREFIXES` | `OEM,INHOUSE` | 可选：自研内部型号前缀（逗号分隔），用于「仅限品牌类器件自研型号豁免」规则 |

---

## 安全与使用提示

1. **切勿将 `data/` 目录提交到公共仓库**：`.gitignore` 已默认忽略数据库、上传文件、生成报告与日志。
2. **公网或多人内网部署前**：请务必修改 `admin` 默认密码与 `pm_register_code`，建议前置 Nginx/Caddy 启用 HTTPS。
3. **LLM 接口可选**：即使不配置 LLM API，系统也可完整执行 BOM 规则校核、Excel 标红报告导出、手动/JSON 规则管理与物料库热更新。

---

## License

[MIT License](LICENSE)
