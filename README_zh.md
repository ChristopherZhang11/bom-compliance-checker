<p align="center">
  <img src="docs/images/banner.png" alt="BOM Compliance Checker Banner" width="100%">
</p>

<h1 align="center">BOM &amp; 规范智能审计系统</h1>

<p align="center">
  <b>用本地 AI 把百页 PDF 技术协议、招标书与变更邮件提成结构化规则，再用确定性引擎毫秒级审计上千行 Excel 清单（研发 BOM · 招投标偏离 · 采购 AVL）并一键标红——零幻觉、涉密数据绝不出内网。</b>
</p>

<p align="center">
  <a href="README.md">English</a> &nbsp;|&nbsp; <a href="README_zh.md"><b>简体中文</b></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Local%20AI-Ollama%20%7C%20LM%20Studio%20%7C%20vLLM%20%7C%20DeepSeek-0EA5E9?style=flat-square" alt="支持本地AI">
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/依赖-仅%202%20个纯Python包-10B981?style=flat-square" alt="极简依赖">
  <img src="https://img.shields.io/badge/界面-中英双语一键切换-8B5CF6?style=flat-square" alt="中英双语界面">
  <img src="https://img.shields.io/badge/前端-零构建单文件-F59E0B?style=flat-square" alt="零前端构建">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2EA043?style=flat-square" alt="MIT License"></a>
</p>

---

## 为什么做这个工具？

在硬件、电气与装备制造研发中，归档前经常需要把 **上千行多层级 Excel 物料清单（BOM）**，逐项对照 **50~150 页的客户 PDF 技术协议** 和临时邮件变更单，核对关键器件品牌、型号以及“A 或 B”多替代料是否合规。

直接把整张 Excel 喂给大模型在真实工程里是行不通的：**长表会漏行、判定会幻觉，而且涉密图纸与 BOM 绝不能上传公网 AI**。

**BOM &amp; 规范智能审计系统**采用务实的 **「本地 AI + 确定性引擎」混合架构**，一套开源底座支持**三大高频企业场景**（*研发 BOM 校核 · 招投标配置偏离审查 · 供应链采购 AVL 审计*）：
1. **本地 AI 只干非结构化提取**：直连 **Ollama / LM Studio / vLLM / 企业内网 DeepSeek**，把 PDF、Word、Excel 与邮件正文提取为结构化规则并支持人工在线校对——**数据全程不出本机或局域网**。
2. **确定性规则引擎毫秒级审计**：同时兼容多级树形 BOM（`L0 → L3`）与扁平招投标/采购清单（自动识别表格中的 `品牌 / 供应商` 与 `型号` 列），严格执行 **三级优先级**（项目强制指定 > 协议/招标规范 > 客户白名单）与 `A 或 B` 替代料 **底线子集判定**，一键导出 **原表标红 + 汇总对照双页 Excel**。
3. **极简免维护**：纯 Python 3.9+ 标准库 + SQLite + 单文件原生 HTML/JS（免 Node.js 构建，仅依赖 `openpyxl` 与 `pypdf` 两个包）。
4. **中英双语界面可选**：内置右上角 **`EN / 中文`** 一键无缝切换（自动识别浏览器语言，亦支持 `?lang=en` / `?lang=zh` 参数），兼顾国内与海外团队。

---

## 效果预览

### 1. 三场景统一审计工作台（BOM 校核 · 招投标偏离 · 采购 AVL 审计）
顶部卡片一键切换演示场景，既支持仓库自带的多级结构 BOM 样例（`sample_bom.xlsx`），也直接支持带「投标品牌 / 型号」列的扁平招标或采购清单（`sample_bid_checklist.xlsx`）：

<p align="center">
  <img src="docs/images/ui-scenarios.png" alt="三场景统一审计工作台" width="96%">
</p>

### 2. 招投标 / 采购清单偏离与 BOM 标红结论页（支持中英双语一键切换）
拖入 [`examples/sample_bid_checklist.xlsx`](examples/sample_bid_checklist.xlsx) 或 [`examples/sample_bom.xlsx`](examples/sample_bom.xlsx)，毫秒级红牌拦截未入围供应商或越界替代料、黄牌提示需确认项，并一键导出归档标红 Excel（点击右上角 **`EN / 中文`** 实时切换界面语言）：

<p align="center">
  <img src="docs/images/ui-bid-audit-en.png" alt="招投标与采购AVL审计英文界面实拍" width="96%">
</p>

<details>
<summary><b>点击展开查看多层 BOM 校核中英文对比实拍图（Multi-Level BOM Audit）</b></summary>
<p align="center">
  <img src="docs/images/ui-check-result.png" alt="BOM 校核结果界面（中文）" width="96%">
</p>
<p align="center">
  <img src="docs/images/ui-check-result-en.png" alt="BOM Check Result (English UI)" width="96%">
</p>
</details>

### 2. 多平台协议版本管理与 Tier 3 强制指定
支持单客户多平台协议共存、在线校对 AI 提取规则以及项目级强制指定覆盖管理：

<p align="center">
  <img src="docs/images/ui-agreements.png" alt="协议与项目管理界面" width="96%">
</p>

---

## 系统架构

```mermaid
flowchart LR
    subgraph Input["1. 非结构化需求提取（本地 AI）"]
        DOC["PDF / Word / Excel / 邮件"]
        LLM["Ollama / LM Studio / vLLM / DeepSeek"]
        REV["人工在线二次校对"]
        DOC --> LLM --> REV
    end

    subgraph Rules["2. 三级规则优先级库 (SQLite)"]
        T1["Tier 1: 客户通用白名单"]
        T2["Tier 2: 机型技术协议"]
        T3["Tier 3: 项目强制指定（最高优先级）"]
        T1 --> MERGE["生效规则合并器"]
        T2 --> MERGE
        T3 --> MERGE
    end

    REV --> Rules

    subgraph Engine["3. 确定性校核引擎（毫秒级）"]
        BOM["多层级 BOM Excel (L0..L3)"]
        ERP["ERP 物料主数据（热更新）"]
        CHK["底线子集判定 + 树形定位 + 影子参数比对"]
        RPT["双视图标红归档 Excel 报告"]
        BOM --> CHK
        ERP --> CHK
        MERGE --> CHK
        CHK --> RPT
    end
```

---

## 30 秒快速体验

### 方式 A：本地 Python 启动（Python 3.9+）

```bash
git clone https://github.com/ChristopherZhang11/bom-compliance-checker.git
cd bom-compliance-checker
pip install -r requirements.txt
python run_server.py
```

### 方式 B：Docker Compose 一键启动

```bash
docker compose up -d
```

浏览器打开 **http://127.0.0.1:8765**（支持右上角 **`EN / 中文`** 一键切换界面语言，亦自动识别浏览器语言），30 秒体验两条完整路线：
1. 使用演示管理员账号登录：`admin` / `admin123` *（生产环境请立即修改密码）*。
2. **路线一（研发 BOM 校核）**：点「**研发 BOM 合规校核**」→ 拖入 [`examples/sample_bom.xlsx`](examples/sample_bom.xlsx) → 点「**开始校核**」，体验 Tier 3 强制指定拦截替代料 `ACB-4000A`。
3. **路线二（招投标 / 采购 AVL 审计）**：点「**招投标配置偏离审查**」→ 拖入 [`examples/sample_bid_checklist.xlsx`](examples/sample_bid_checklist.xlsx) → 点「**开始校核**」，体验自动识别表格品牌列拦截未入围供应商。
4. 点击「**导出标红 Excel**」即可下载双页归档报告。

---

## 100% 本地 AI 与内网私有化配置

日常 BOM 校核**完全离线本地运行**，不配置大模型也可正常使用。如需开启 AI 自动解析 PDF/Word/邮件协议，只需在管理员后台填入任意 OpenAI 兼容 `/v1` 接口（即时生效，无需重启）：

| 本地 / 私有化 AI 引擎 | `API Base URL` 示例 | `API Key` | `模型名称` 示例 |
| :--- | :--- | :--- | :--- |
| **Ollama**（个人电脑 / 工作站） | `http://127.0.0.1:11434/v1` | *留空或填 `ollama`* | `qwen2.5:14b` / `deepseek-r1:14b` |
| **LM Studio**（桌面图形化运行） | `http://127.0.0.1:1234/v1` | *留空即可* | 本地已加载的模型名 |
| **vLLM / SGLang / 企业内网 DeepSeek** | `http://<内网IP>:8000/v1` | 内网密钥 *（免鉴权可留空）* | `DeepSeek-V3` / `Qwen2.5-72B` |
| **公网 DeepSeek / OpenAI** *（可选）* | `https://api.deepseek.com/v1` | `sk-...` | `deepseek-chat` |

点「测试连通性」秒级验证通过后，即可上传 [`examples/sample_protocol.txt`](examples/sample_protocol.txt) 体验本地 AI 提取！

---

## 核心工程特性

| 模块 | 能力说明 |
| :--- | :--- |
| **三级优先级引擎** | `Tier 3 项目强制指定` > `Tier 2 机型技术协议`（同客户支持多平台协议独立版本并存） > `Tier 1 客户通用白名单` |
| **底线子集判定** | BOM 单元格含 `A 或 B` 多替代料时，必须 **100% 全部合规**，任一越界即标红并精准指明剔除项与保留项 |
| **树形层级定位** | 完整解析 `L0 → L1 → L2 → L3` 父级路径，精准区分同名不同位置子模块器件；归属不明时自动标黄（`REVIEW`）提醒人工复核 |
| **影子模式参数比对** | 协议仅给出电气参数（无品牌/型号）时，自动与 BOM 描述比对并输出独立参考页，不误阻断归档 |
| **ERP 物料库热更新** | Web 后台拖入 `.xlsx`/`.xlsm`/`.csv` 支持增量合并/全量替换，自动备份旧库并即时刷新内存索引（亦支持 `POST /api/material_catalog/import`） |
| **三角色权限隔离** | `admin`（全局管理）、`proj_mgr`（仅看/仅下载本人 BOM 与报告）、`pm`（维护本人协议并查看校核统计，**接口级禁止下载 BOM Excel，返回 `403`**） |
| **中英双语界面** | 顶部导航栏内置 **`EN / 中文`** 一键切换按钮，首次打开自动匹配浏览器语言并持久化记忆，支持通过 `?lang=en` / `?lang=zh` 指定语言 |

---

## 环境变量配置（可选）

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `BOMCHECK_HOST` | `0.0.0.0` | 监听地址 |
| `BOMCHECK_PORT` | `8765` | 监听端口 |
| `DEEPSEEK_BASE_URL` | `""` | OpenAI 兼容 `/v1` 接口地址 |
| `DEEPSEEK_API_KEY` | `""` | API 密钥（也可在管理员 Web 后台配置） |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 默认模型名称 |
| `DEEPSEEK_TIMEOUT` | `300` | 单次请求超时时间（秒） |
| `PM_REGISTER_CODE` | `PM2026` | 产品经理自助注册初始口令 |
| `INHOUSE_MODEL_PREFIXES` | `OEM,INHOUSE` | 可选：自研内部型号前缀（逗号分隔），用于仅限品牌类器件的自研豁免 |

---

## 交流与反馈

如果这个小工具帮你的团队省下了大量 BOM 核对时间，欢迎点个 **Star** 支持！

- **问题反馈与需求建议**：[GitHub Issues](https://github.com/ChristopherZhang11/bom-compliance-checker/issues/new) · [GitHub Discussions](https://github.com/ChristopherZhang11/bom-compliance-checker/discussions)
- **邮箱**：[chris19960307@gmail.com](mailto:chris19960307@gmail.com)

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
