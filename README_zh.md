<p align="center">
  <img src="docs/images/banner.png" alt="BOM Compliance Checker Banner" width="100%">
</p>

<h1 align="center">BOM 关键器件归档校核系统 v2.0</h1>

<p align="center">
  <b>面向工业电气 / 电力电子 / 装备制造团队的 AI 辅助 BOM 器件合规校核与技术协议管理系统</b><br>
  <b>全面支持本地 AI 私有化部署（Ollama / vLLM / LM Studio / 企业内网 DeepSeek），敏感协议与 BOM 绝不出内网</b><br>
  纯 Python 标准库 + SQLite · 零前端构建 · 一键导出原表标红归档 Excel
</p>

<p align="center">
  <a href="README.md">English</a> &nbsp;|&nbsp; <a href="README_zh.md"><b>简体中文</b></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Local%20AI-Ollama%20%7C%20vLLM%20%7C%20LM%20Studio-0EA5E9?style=flat-square" alt="支持本地AI">
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Database-SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite">
  <img src="https://img.shields.io/badge/Frontend-Zero%20Build%20HTML%2FJS-F7DF1E?style=flat-square" alt="零前端构建">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2EA043?style=flat-square" alt="MIT License"></a>
</p>

---

## 为什么做这个工具？

在电气、新能源与装备制造研发归档中，客户技术协议动辄 **50~150 页**，项目临门一脚常有邮件变更强制指定，而生产 BOM 往往包含 **上千行多级结构与“A 或 B”多替代料**。纯人工核对耗时极长，且极易漏掉藏在替代料里的越界型号。

如果直接把整张 BOM 扔给大模型，又会出现**幻觉、漏行、同一次输入两次结论不一致**的问题。  
本系统采用**「大模型解析非结构化协议 + 确定性规则引擎毫秒级校核 BOM」**混合架构，兼顾智能化与 100% 工程级可复现准确性。

| 业务痛点 | 传统人工校核 | BOM 关键器件归档校核系统 v2.0 |
| :--- | :--- | :--- |
| **百页 PDF/Word 协议与散落邮件** | 人工翻页摘录耗时数小时 | AI 自动提取品牌/型号/参数规则，支持人工在线二次校对后发布 |
| **白名单 / 协议 / 邮件多处冲突** | 容易漏看项目邮件里的强制指定 | 严格 **三级规则优先级引擎**（项目强制指定 > 机型技术协议 > 客户通用白名单） |
| **BOM 单元格含“A 或 B”替代料** | 备选替代料越界极易漏网 | **底线子集原则**：所有候选替代料必须全部合规，精准标红指出需剔除项 |
| **多层级 BOM（`L0 -> L1 -> L2 -> L3`）** | 同类器件难以区分安装位置 | 树形父级路径定位，精准区分网侧/机侧/Chopper 等子模块器件 |
| **归档留痕与复核报告** | 人工逐行标红整理 Excel | 一键导出双页 Excel：**协议 vs BOM 一一对应汇总页** + **原表标红高亮页** |
| **研发数据保密安全** | 不敢把涉密 BOM/协议发给公网 AI | **100% 支持本地 AI / 内网私有模型**（Ollama / vLLM / LM Studio / 内网 DeepSeek），**数据全程不出局域网** |

---

## 效果预览

### 1. BOM 一键校核与原表标红结论页
拖入 [`examples/sample_bom.xlsx`](examples/sample_bom.xlsx)，毫秒级命中 Tier 3 项目强制指定拦截 `MVS40N3 或 ACB-4000A` 中的越界替代料，并一一对应输出协议依据与标红报告下载：

<p align="center">
  <img src="docs/images/ui-check-result.png" alt="BOM 校核结果界面" width="96%">
</p>

### 2. 多平台协议版本管理与 Tier 3 强制指定
支持单客户多平台协议共存（按协议标识独立版本迭代）、在线规则明细校对与项目级强制指定管理：

<p align="center">
  <img src="docs/images/ui-agreements.png" alt="协议与项目管理界面" width="96%">
</p>

---

## 系统架构与三级校核流程

```mermaid
flowchart LR
    subgraph Input["1. 非结构化需求输入"]
        DOC["PDF / Word / Excel / 邮件正文"]
        LLM["OpenAI / DeepSeek 大模型提取"]
        REV["产品经理在线二次校对"]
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

    subgraph Engine["3. 确定性规则引擎（毫秒级）"]
        BOM["多层级 BOM Excel (L0..L3)"]
        ERP["ERP 物料主数据（支持热更新）"]
        CHK["底线子集判定 + 树形定位 + 影子参数比对"]
        RPT["双视图标红归档 Excel 报告"]
        BOM --> CHK
        ERP --> CHK
        MERGE --> CHK
        CHK --> RPT
    end
```

### 核心特性一览
- **三级优先级合并**：`Tier 3 项目级强制指定` > `Tier 2 机型技术协议`（支持同客户多平台协议独立版本并存） > `Tier 1 客户通用白名单`。
- **底线子集判定**：BOM 单元格出现 `A 或 B` 时，必须**每一项**都在允许集合内，任一越界即标红阻断并指明具体剔除项。
- **影子模式参数比对**：协议中仅限定电气参数（无品牌/型号）的条款自动输出参考比对表，不影响正式归档判定。
- **ERP 物料库零停机热更新**：支持在 Web 后台拖入 `.xlsx`/`.xlsm`/`.csv` 增量合并或全量替换（自动备份旧库、即时刷新内存索引），亦支持外部系统直调 `POST /api/material_catalog/import`。
- **极简架构、离线友好**：后端仅依赖 `openpyxl` 与 `pypdf` 两个纯 Python 包，前端单文件免构建；内网离线部署可将依赖放入 `vendor/` 目录自动挂载。

---

## 30 秒快速上手

### 方式 A：本地 Python 启动（Python 3.9+）

```bash
git clone https://github.com/ChristopherZhang11/bom-compliance-checker.git
cd bom-compliance-checker
pip install -r requirements.txt
python run_server.py --host 0.0.0.0 --port 8765
```

> Windows 用户安装依赖后也可直接双击 `启动服务.bat`。

### 方式 B：Docker Compose 一键启动

```bash
docker compose up -d
```

启动后浏览器打开 **http://127.0.0.1:8765**，30 秒即可完整体验：
1. 使用默认演示管理员账号登录：`admin` / `admin123`（生产部署后请第一时间修改密码）。
2. 在「**BOM 校核**」页，直接拖入仓库自带的脱敏测试表 [`examples/sample_bom.xlsx`](examples/sample_bom.xlsx)。
3. 选择客户 **客户A（示例）** 与项目 **客户A PLAT-A1 示例项目（含 Tier3 强制指定演示）**，点击「**开始校核**」。
4. 即可看到系统精准拦截主断路器替代料 `ACB-4000A`（红色 `不合格（需剔除）`）、放行其余 4 项合规器件，并可一键下载原表标红 Excel！

> **100% 支持本地 AI 与断网/内网私有化部署（敏感数据绝不出内网！）**：
> - **日常 BOM 校核完全本地运行**：走确定性规则引擎，毫秒级出结果，**无需联网、无需调用任何大模型**。
> - **协议 AI 解析直连本地大模型**：只要是 OpenAI 兼容 `/v1` 接口即可无缝接入，在管理员后台填好地址即可热生效，零代码修改：
>
> | 本地 / 私有化 AI 引擎 | `API Base URL` 示例 | `API Key` | `模型名称` 示例 |
> | :--- | :--- | :--- | :--- |
> | **Ollama**（个人电脑 / 工作站） | `http://127.0.0.1:11434/v1` | *留空或填 `ollama`* | `qwen2.5:14b` / `deepseek-r1:14b` |
> | **LM Studio**（桌面图形化一键跑） | `http://127.0.0.1:1234/v1` | *留空即可* | 本地已加载的模型名 |
> | **vLLM / SGLang / 企业内网 DeepSeek** | `http://<内网IP>:8000/v1` | 内网密钥 *（免鉴权可留空）* | `DeepSeek-V3` / `Qwen2.5-72B` |
> | **公网 DeepSeek / OpenAI** *（可选）* | `https://api.deepseek.com/v1` | `sk-...` | `deepseek-chat` |
>
> 配好后点击「测试连通性」秒级验证，即可上传 [`examples/sample_protocol.txt`](examples/sample_protocol.txt) 体验本地 AI 自动解析！

---

## 三角色权限隔离与 BOM 保密机制

| 角色 | 权限与数据隔离范围 |
| :--- | :--- |
| **系统管理员 (`admin`)** | 全局管理：账号单条/批量创建、产品经理注册口令、客户词表维护、LLM API 配置、物料库热更新、查看与下载全部校核报告 |
| **项目经理 (`proj_mgr`)** | 仅可上传 BOM 执行校核、查看及下载**本人**的历史记录与标红 Excel 报告；严格隔离他人数据，不可访问管理接口（`403`） |
| **产品经理 (`pm`)** | 上传与维护**本人**创建的协议/白名单/项目与强制指定、更新物料库、查看命中本人协议的校核统计；**接口级严格禁止下载 BOM Excel**（返回 `403`） |

---

## 环境变量配置（可选）

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `BOMCHECK_HOST` | `0.0.0.0` | 服务监听地址 |
| `BOMCHECK_PORT` | `8765` | 服务监听端口 |
| `DEEPSEEK_BASE_URL` | `""` | OpenAI 兼容 API Base URL（如 `https://api.deepseek.com/v1`） |
| `DEEPSEEK_API_KEY` | `""` | LLM API 密钥（也可在管理员 Web 后台配置） |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 默认模型名称 |
| `DEEPSEEK_TIMEOUT` | `300` | 单次 LLM 请求超时时间（秒） |
| `PM_REGISTER_CODE` | `PM2026` | 产品经理自助注册初始口令 |
| `INHOUSE_MODEL_PREFIXES` | `OEM,INHOUSE` | 可选：自研内部型号前缀（逗号分隔），用于仅限品牌类器件的自研豁免规则 |

---

## 定制开发与联系作者

本系统核心框架基于 MIT 协议永久免费开源。如果你的企业或研发团队有**深度适配或私有化落地需求**，也支持承接定制开发与技术支持：

- **行业专属 BOM 与规则引擎适配**：定制企业内部 BOM 格式解析、专属器件分类与豁免规则、电气参数自动校验与定制化归档 Excel/PDF 报告。
- **ERP / PLM / OA 系统深度集成**：对接企业物料主数据自动同步、企业单点登录（SSO / 企微 / 钉钉）与归档审批流。
- **本地 AI / 断网内网私有化部署**：协助部署与调优 Ollama / vLLM / 企业内网 DeepSeek 或 Qwen 模型，保障涉密协议与 BOM 全程不出内网。

### 联系方式
- **邮箱（海内外商务 / 定制咨询）**：[chris19960307@gmail.com](mailto:chris19960307@gmail.com)
- **功能建议与问题反馈**：欢迎直接提交 [GitHub Issue](https://github.com/ChristopherZhang11/bom-compliance-checker/issues/new) 或在 [GitHub Discussions](https://github.com/ChristopherZhang11/bom-compliance-checker/discussions) 交流。
- **微信（定制开发 / 私有化部署 / 行业交流）**：扫码添加作者微信，**添加时请备注 `GitHub BOM`** 以便快速通过：

<p align="left">
  <img src="docs/images/wechat-qr.jpg" alt="作者微信二维码" width="200">
</p>

---

## 参与贡献与开源协议

如果这个工具帮你的团队省下了大量 BOM 核对时间，欢迎点个 **Star** 支持！  
欢迎提 Issue 或 PR，本项目基于 [MIT License](LICENSE) 开源。
