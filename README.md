<p align="center">
  <img src="docs/images/banner.png" alt="BOM Compliance Checker Banner" width="100%">
</p>

<h1 align="center">BOM Compliance Checker v2.0</h1>

<p align="center">
  <b>AI-Assisted BOM Critical Component Compliance Auditor &amp; Technical Protocol Manager</b><br>
  <b>100% Local AI &amp; Air-Gapped Ready (Ollama / vLLM / LM Studio / Private DeepSeek)</b><br>
  Pure Python Stdlib + SQLite · Zero Frontend Build · Sensitive Specs Never Leave Your LAN · One-Click Redlined Excel
</p>

<p align="center">
  <a href="README.md"><b>English</b></a> &nbsp;|&nbsp; <a href="README_zh.md">简体中文</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Local%20AI-Ollama%20%7C%20vLLM%20%7C%20LM%20Studio-0EA5E9?style=flat-square" alt="Local AI Ready">
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Database-SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite">
  <img src="https://img.shields.io/badge/Frontend-Zero%20Build%20HTML%2FJS-F7DF1E?style=flat-square" alt="Zero Build Frontend">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2EA043?style=flat-square" alt="MIT License"></a>
</p>

---

## Why BOM Compliance Checker?

In industrial electrical, power electronics, and hardware manufacturing, customer technical agreements often span **50–150+ pages**, while project emails frequently add last-minute overrides and production BOMs contain **thousands of hierarchical rows with `A or B` alternative parts**. Manual verification is slow, error-prone, and risky for archiving.

Simply feeding a raw BOM to an LLM also fails due to **hallucinations, missed rows, and inconsistent verdicts**.  
**BOM Compliance Checker** solves this with a hybrid architecture: **LLM for unstructured document extraction + deterministic rule engine for 100% repeatable, millisecond-level BOM auditing**.

| Pain Point | Traditional Manual Check | BOM Compliance Checker v2.0 |
| :--- | :--- | :--- |
| **100-page PDF / Word protocols & emails** | Hours of manual reading & copy-pasting | AI extracts brand/model/parameter rules into structured JSON with human-in-the-loop review |
| **Conflicting rules across whitelist / protocol / email** | Easy to miss last-minute project emails | Strict **3-Tier Priority Engine** (`Project Override > Protocol > Customer Whitelist`) |
| **`A or B` alternative parts in one BOM cell** | Non-compliant backups slip through | **Bottom-Line Subset Principle**: every candidate alternative must comply, or exact offenders are flagged red |
| **Multi-level BOM context (`L0 -> L1 -> L2 -> L3`)** | Hard to distinguish sub-assembly roles | Full ancestor-tree parsing separates grid-side / machine-side / chopper components accurately |
| **Archive evidence & traceability** | Manual Excel highlighting | Exports dual-sheet Excel: **1-to-1 Requirement vs. BOM Summary** + **Redlined Original BOM** |
| **Data privacy & trade secrets** | Risk of leaking specs to public cloud AI | **100% Local AI Ready**: connect Ollama / vLLM / LM Studio / intranet DeepSeek — **zero data leaves your LAN** |

---

## Screenshots

### 1. BOM Compliance Audit & Redlined Verdict View
Drag and drop `examples/sample_bom.xlsx` to instantly flag non-compliant alternatives (caught by Tier 3 Project Override) with 1-to-1 protocol traceability and one-click Excel export:

<p align="center">
  <img src="docs/images/ui-check-result.png" alt="BOM Check Result Screenshot" width="96%">
</p>

### 2. Multi-Protocol Versioning & Tier 3 Project Overrides
Manage multiple active platform protocols per customer, inspect parsed rule tables, and configure project-level forced overrides:

<p align="center">
  <img src="docs/images/ui-agreements.png" alt="Protocol and Project Management Screenshot" width="96%">
</p>

---

## Architecture & 3-Tier Rule Engine

```mermaid
flowchart LR
    subgraph Input["1. Unstructured Requirements"]
        DOC["PDF / Word / Excel / Email"]
        LLM["OpenAI / DeepSeek LLM Extractor"]
        REV["Human-in-the-Loop Online Review"]
        DOC --> LLM --> REV
    end

    subgraph Rules["2. 3-Tier Priority Store (SQLite)"]
        T1["Tier 1: Customer Whitelist"]
        T2["Tier 2: Platform Technical Protocol"]
        T3["Tier 3: Project Forced Override (Highest)"]
        T1 --> MERGE["Effective Rule Merger"]
        T2 --> MERGE
        T3 --> MERGE
    end

    REV --> Rules

    subgraph Engine["3. Deterministic Audit Engine (ms-level)"]
        BOM["Multi-Level BOM Excel (L0..L3)"]
        ERP["ERP Material Catalog (Hot-Reload CSV/XLSX)"]
        CHK["Bottom-Line Subset & Tree Locator + Shadow Param Check"]
        RPT["Dual-View Redlined Excel Report"]
        BOM --> CHK
        ERP --> CHK
        MERGE --> CHK
        CHK --> RPT
    end
```

### Key Features
- **3-Tier Rule Priority**: `Tier 3 Project Override` > `Tier 2 Platform Protocol` (multi-protocol coexistence per customer via `agreement_key`) > `Tier 1 Customer Whitelist`.
- **Bottom-Line Subset Principle**: Any BOM cell with `A 或 B` / `A / B` alternatives must have **100% of its alternatives** inside the allowed set; any out-of-spec item triggers `FAIL_REMOVE` with the exact item to remove.
- **Shadow-Mode Electrical Parameter Check**: Clauses specifying only electrical specs (no brand/model) are compared against BOM descriptions as non-blocking reference feedback.
- **Hot-Reload ERP Material Catalog**: Drag-and-drop `.xlsx`/`.xlsm`/`.csv` updates in the Web UI (or call `POST /api/material_catalog/import`) with automatic backup and instant in-memory index refresh—no server restart required.
- **Zero-Build, Offline-Friendly Footprint**: Only 2 pure-Python dependencies (`openpyxl`, `pypdf`). Works cleanly in air-gapped intranets (drop packages into `vendor/` and run).

---

## 30-Second Quick Start

### Option A: Run Locally with Python (3.9+)

```bash
git clone https://github.com/ChristopherZhang11/bom-compliance-checker.git
cd bom-compliance-checker
pip install -r requirements.txt
python run_server.py --host 0.0.0.0 --port 8765
```

### Option B: Run with Docker Compose

```bash
docker compose up -d
```

Open **http://127.0.0.1:8765** in your browser and try the built-in demo in 30 seconds:
1. Sign in with the default demo admin account: `admin` / `admin123` (please change immediately in production).
2. On the **BOM 校核 (BOM Audit)** tab, drag and drop [`examples/sample_bom.xlsx`](examples/sample_bom.xlsx).
3. Select customer **客户A（示例）** and project **客户A PLAT-A1 示例项目（含 Tier3 强制指定演示）**, then click **开始校核 (Start Audit)**.
4. Watch the engine catch `ACB-4000A` inside `MVS40N3 或 ACB-4000A` via the Tier 3 override, pass the remaining 4 critical components, and export a redlined Excel report!

> **100% Local AI & Data Privacy (No Cloud API Required!)**:
> - **BOM auditing runs 100% locally** on the deterministic rule engine (millisecond-level, no internet or LLM needed).
> - **AI protocol extraction supports local / intranet LLMs** via any OpenAI-compatible `/v1` endpoint—your confidential BOMs and customer technical specifications **never leave your machine or corporate LAN**:
>
> | Local / Private AI Runtime | Example `API Base URL` | `API Key` | Example `Model` |
> | :--- | :--- | :--- | :--- |
> | **Ollama** (Single PC / Workstation) | `http://127.0.0.1:11434/v1` | *(leave blank or `ollama`)* | `qwen2.5:14b` / `deepseek-r1:14b` |
> | **LM Studio** (Desktop GUI) | `http://127.0.0.1:1234/v1` | *(leave blank)* | Your loaded local model name |
> | **vLLM / SGLang / Intranet DeepSeek** | `http://<lan-ip>:8000/v1` | Your internal key *(or blank)* | `DeepSeek-V3` / `Qwen2.5-72B` |
> | **Cloud OpenAI / DeepSeek** *(optional)* | `https://api.deepseek.com/v1` | `sk-...` | `deepseek-chat` |
>
> Configure directly in **Admin Web UI** (no restart required) and test with [`examples/sample_protocol.txt`](examples/sample_protocol.txt).

---

## Role-Based Access Control (RBAC) & Confidentiality

| Role | Scope & Data Isolation |
| :--- | :--- |
| **`admin`** | Full system administration: single & batch user management, registration invite codes, customer directory, LLM API config, ERP catalog hot-updates, full audit & download access |
| **`proj_mgr`** (Project Manager) | Uploads BOMs, views & downloads **only their own** check history and redlined Excel reports; strictly isolated from other project managers and admin APIs (`403`) |
| **`pm`** (Product Manager) | Uploads & manages **only their own** protocols, whitelists, projects, overrides, and views matched check statistics; **strictly blocked from downloading BOM Excel files** (`403` at API layer) |

---

## Configuration (Environment Variables)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `BOMCHECK_HOST` | `0.0.0.0` | Server bind host |
| `BOMCHECK_PORT` | `8765` | Server bind port |
| `DEEPSEEK_BASE_URL` | `""` | OpenAI-compatible API Base URL (e.g. `https://api.deepseek.com/v1`) |
| `DEEPSEEK_API_KEY` | `""` | LLM API key (can also be configured in Admin Web UI) |
| `DEEPSEEK_MODEL` | `deepseek-chat` | Model name |
| `DEEPSEEK_TIMEOUT` | `300` | Request timeout in seconds |
| `PM_REGISTER_CODE` | `PM2026` | Initial invite code for PM self-registration |
| `INHOUSE_MODEL_PREFIXES` | `OEM,INHOUSE` | Comma-separated prefixes for optional in-house model exemption rules |

---

## Project Structure

```text
.
├── run_server.py                 # Entrypoint (--host / --port, auto-mounts optional vendor/)
├── requirements.txt              # Pure-Python dependencies (openpyxl, pypdf)
├── Dockerfile & docker-compose.yml
├── examples/
│   ├── sample_bom.xlsx           # Ready-to-test synthetic multi-level BOM
│   └── sample_protocol.txt       # Sample protocol & Tier 3 override email text
├── app/
│   ├── db.py                     # SQLite schema, permanent sessions & settings
│   ├── seeddata.py               # Idempotent desensitized demo dataset
│   ├── server.py                 # HTTP server, RBAC enforcement & REST APIs
│   ├── data/material_catalog.csv # 15-row synthetic ERP catalog template
│   ├── engine/
│   │   ├── bom_parser.py         # Hierarchical BOM Excel parser (L0..L3)
│   │   ├── checker.py            # 3-tier merger, bottom-line subset & exemption engine
│   │   ├── llm_extractor.py      # PDF/Word/Excel preprocessor & OpenAI-compatible extractor
│   │   ├── matching.py           # Bilingual brand canonicalization & model normalization
│   │   ├── material_catalog.py   # ERP catalog indexing & hot-reload updater
│   │   ├── param_check.py        # Shadow-mode electrical parameter comparator
│   │   └── report.py             # Dual-view redlined Excel report generator
│   └── web/index.html            # Zero-build single-file responsive frontend
└── data/                         # Runtime SQLite DB, uploads & reports (gitignored)
```

---

## Custom Development & Contact

This core framework is 100% free and open-source under the MIT License. If your engineering or manufacturing team needs **tailored customization or private deployment support**, custom development is available:

- **Industry-Specific BOM & Rule Engine Adaptation**: Custom multi-level BOM templates, component taxonomy locators, parameter validation rules, and branded Excel/PDF archive reports.
- **ERP / PLM / OA Integration**: Automated material master sync, SSO login integration, and workflow/approval hooks.
- **Local AI / Air-Gapped Private Deployment**: Turnkey deployment & prompt/accuracy tuning with Ollama, vLLM, or intranet DeepSeek/Qwen models so zero proprietary data leaves your LAN.

### How to Reach Me
- **Email (Global / Enterprise Inquiries)**: [chris19960307@gmail.com](mailto:chris19960307@gmail.com)
- **Feature Requests & Bug Reports**: Open a [GitHub Issue](https://github.com/ChristopherZhang11/bom-compliance-checker/issues/new) or join [GitHub Discussions](https://github.com/ChristopherZhang11/bom-compliance-checker/discussions).
- **WeChat (Custom Development / Collaboration)**: Scan the QR code below and note **`GitHub BOM`** when adding:

<p align="left">
  <img src="docs/images/wechat-qr.jpg" alt="WeChat Contact QR Code" width="200">
</p>

---

## Contributing & License

If this tool saves your engineering team hours of BOM auditing, please consider giving it a **Star**!  
Issues, feature requests, and pull requests are welcome. Released under the [MIT License](LICENSE).
