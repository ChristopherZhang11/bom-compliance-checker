<p align="center">
  <img src="docs/images/banner.png" alt="BOM Compliance Checker Banner" width="100%">
</p>

<h1 align="center">BOM &amp; Spec Compliance Checker</h1>

<p align="center">
  <b>Turn 100-page PDF specs, RFPs &amp; vendor lists into structured rules with Local AI, then audit 1,000-row Excel checklists (BOM · Bid Deviation · Procurement AVL) in milliseconds—zero hallucinations, zero cloud leaks.</b>
</p>

<p align="center">
  <a href="README.md"><b>English</b></a> &nbsp;|&nbsp; <a href="README_zh.md"><b>简体中文文档</b></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Local%20AI-Ollama%20%7C%20LM%20Studio%20%7C%20vLLM%20%7C%20DeepSeek-0EA5E9?style=flat-square" alt="Local AI Ready">
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/Deps-Only%202%20Packages-10B981?style=flat-square" alt="Only 2 Dependencies">
  <img src="https://img.shields.io/badge/UI-Bilingual%20EN%20%2F%20%E4%B8%AD%E6%96%87-8B5CF6?style=flat-square" alt="Bilingual UI">
  <img src="https://img.shields.io/badge/Frontend-Zero%20Build%20HTML%2FJS-F59E0B?style=flat-square" alt="Zero Build Frontend">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2EA043?style=flat-square" alt="MIT License"></a>
</p>

---

## Why This Exists

Hardware, electrical, and manufacturing teams routinely audit **thousands of multi-level Excel BOM rows** against **50–150 page customer PDF technical agreements** and last-minute project emails before archiving.

Feeding raw BOM spreadsheets directly to an LLM fails in real engineering workflows: **long tables drop rows, verdicts hallucinate, and confidential specs cannot be uploaded to public cloud APIs**.

**BOM &amp; Spec Compliance Checker** uses a pragmatic **Hybrid Architecture** across **3 built-in engineering &amp; supply-chain scenarios** (*Hardware BOM Audit · Bid/RFP Deviation Audit · Procurement AVL Vendor Audit*):
1. **Local AI for Unstructured Docs**: Connects to **Ollama, LM Studio, vLLM, or intranet DeepSeek** to extract brand, model, approved vendor, and parameter rules from PDFs, Word docs, Excel lists, and emails into editable JSON—**nothing leaves your machine or LAN**.
2. **Deterministic Rule Engine for Spreadsheet Auditing**: Supports both hierarchical multi-level BOMs (`L0 → L3`) and flat Bid/Procurement checklists with explicit `Brand / Vendor` + `Model` columns—strict **3-Tier Priority** (`Project Override > Platform/RFP Protocol > Customer Whitelist`), **Bottom-Line Subset** checking on `A or B` alternatives, and **one-click redlined Excel archive export**.
3. **Radical Simplicity**: Pure Python 3.9+ stdlib + SQLite + single-file HTML/JS (zero Node.js build, only 2 Python dependencies: `openpyxl` and `pypdf`).
4. **Bilingual UI (English / 中文)**: Built-in one-click **`EN / 中文`** language switcher in the header (auto-detects browser locale, remembers preference, supports `?lang=en` / `?lang=zh`).

---

## Screenshots

### 1. Three-Scenario Workspace (BOM · Bid/RFP Deviation · Procurement AVL)
Switch scenarios cleanly in one unified workspace—works out of the box with hierarchical BOMs (`sample_bom.xlsx`) as well as flat tender &amp; procurement sheets (`sample_bid_checklist.xlsx`):

<p align="center">
  <img src="docs/images/ui-scenarios.png" alt="Three-Scenario Compliance Workspace" width="96%">
</p>

### 2. Bid / Procurement AVL &amp; BOM Audit Verdict (Bilingual EN / 中文 UI)
Drop [`examples/sample_bid_checklist.xlsx`](examples/sample_bid_checklist.xlsx) or [`examples/sample_bom.xlsx`](examples/sample_bom.xlsx) to flag unauthorized vendors/alternatives in red, conditional brands in amber, and export a dual-sheet redlined Excel report (click **`EN / 中文`** in the top bar anytime):

<p align="center">
  <img src="docs/images/ui-bid-audit-en.png" alt="Bid and Procurement AVL Audit Result (English UI)" width="96%">
</p>

<details>
<summary><b>Click to preview Multi-Level BOM Audit &amp; Chinese UI (多层 BOM 校核与中文实拍图)</b></summary>
<p align="center">
  <img src="docs/images/ui-check-result-en.png" alt="BOM Check Result (English UI)" width="96%">
</p>
<p align="center">
  <img src="docs/images/ui-check-result.png" alt="BOM Check Result (Chinese UI)" width="96%">
</p>
</details>

### 2. Multi-Protocol Versioning & Tier 3 Overrides
Manage multiple active platform protocols per customer, review AI-extracted rules online, and maintain project-level forced overrides (click **`EN / 中文`** at top-right anytime to switch UI language):

<p align="center">
  <img src="docs/images/ui-agreements-en.png" alt="Protocol and Project Management Screenshot (English UI)" width="96%">
</p>

---

## Architecture

```mermaid
flowchart LR
    subgraph Input["1. Unstructured Specs (Local AI)"]
        DOC["PDF / Word / Excel / Email"]
        LLM["Ollama / LM Studio / vLLM / DeepSeek"]
        REV["Human-in-the-Loop Online Review"]
        DOC --> LLM --> REV
    end

    subgraph Rules["2. 3-Tier Priority Store (SQLite)"]
        T1["Tier 1: Customer Whitelist"]
        T2["Tier 2: Platform Protocol"]
        T3["Tier 3: Project Override (Highest)"]
        T1 --> MERGE["Effective Rule Merger"]
        T2 --> MERGE
        T3 --> MERGE
    end

    REV --> Rules

    subgraph Engine["3. Deterministic Audit Engine (ms-level)"]
        BOM["Multi-Level BOM Excel (L0..L3)"]
        ERP["ERP Material Catalog (Hot-Reload)"]
        CHK["Bottom-Line Subset + Tree Locator + Shadow Param Check"]
        RPT["Dual-View Redlined Excel Report"]
        BOM --> CHK
        ERP --> CHK
        MERGE --> CHK
        CHK --> RPT
    end
```

---

## 30-Second Quick Start

### Python (3.9+)

```bash
git clone https://github.com/ChristopherZhang11/bom-compliance-checker.git
cd bom-compliance-checker
pip install -r requirements.txt
python run_server.py
```

### Docker Compose

```bash
docker compose up -d
```

Open **http://127.0.0.1:8765** *(auto-detects browser language; click **`EN / 中文`** at top-right anytime, or append `?lang=en`)* and try either built-in demo in 30 seconds:
1. Sign in with the demo admin account: `admin` / `admin123` *(change immediately in production)*.
2. **Route A — Hardware BOM Audit**: Select **Hardware BOM Audit** → upload [`examples/sample_bom.xlsx`](examples/sample_bom.xlsx) → click **Run Compliance Audit** to see Tier 3 override catch `ACB-4000A`.
3. **Route B — Bid / Procurement AVL Audit**: Select **Bid / RFP Deviation Audit** → upload [`examples/sample_bid_checklist.xlsx`](examples/sample_bid_checklist.xlsx) → watch it flag unauthorized vendor &amp; conditional brand directly from spreadsheet `Brand` + `Model` columns.
4. Click **Export Redlined Excel** to download the archive-ready dual-sheet spreadsheet.

---

## 100% Local AI & Privacy Configuration

BOM auditing runs **completely offline** without any LLM. To enable AI protocol extraction from PDFs/Word/emails with zero cloud exposure, configure any OpenAI-compatible `/v1` endpoint in **Admin Web UI** (no restart required):

| Local / Private AI Runtime | Example `API Base URL` | `API Key` | Example `Model` |
| :--- | :--- | :--- | :--- |
| **Ollama** (Local PC / Workstation) | `http://127.0.0.1:11434/v1` | *(blank or `ollama`)* | `qwen2.5:14b` / `deepseek-r1:14b` |
| **LM Studio** (Desktop GUI) | `http://127.0.0.1:1234/v1` | *(blank)* | Your loaded local model |
| **vLLM / SGLang / Intranet DeepSeek** | `http://<lan-ip>:8000/v1` | Internal key *(or blank)* | `DeepSeek-V3` / `Qwen2.5-72B` |
| **Cloud DeepSeek / OpenAI** *(optional)* | `https://api.deepseek.com/v1` | `sk-...` | `deepseek-chat` |

Try uploading [`examples/sample_protocol.txt`](examples/sample_protocol.txt) right after clicking **Test Connection**.

---

## Key Engineering Highlights

| Capability | Details |
| :--- | :--- |
| **3-Tier Priority Engine** | `Tier 3 Project Override` > `Tier 2 Platform Protocol` (multi-protocol per customer via `agreement_key`) > `Tier 1 Customer Whitelist` |
| **Bottom-Line Subset Check** | Multi-alternative cells (`A 或 B` / `A / B`) must have **100% of candidates** inside allowed rules; exact non-compliant items are flagged red |
| **Tree-Aware Hierarchy Locator** | Parses `L0 → L1 → L2 → L3` parent chains to separate identical part types by sub-assembly; ambiguous nodes auto-flag yellow (`REVIEW`) |
| **Shadow-Mode Parameter Check** | Electrical-spec-only protocol rows compare against BOM descriptions as non-blocking reference feedback |
| **Hot-Reload ERP Catalog** | Drag-and-drop `.xlsx`/`.xlsm`/`.csv` updates (merge or replace) with auto-backup and instant in-memory refresh via Web UI or `POST /api/material_catalog/import` |
| **3-Role RBAC & BOM Isolation** | `admin` (full control), `proj_mgr` (strictly isolated to own BOMs/reports), `pm` (manages own protocols & views stats, **blocked from downloading BOM Excel with HTTP `403`**) |
| **Bilingual UI (EN / 中文)** | Built-in top-right **`EN / 中文`** instant toggle, auto-detects browser language, persists preference, supports `?lang=en` / `?lang=zh` |

---

## Environment Variables (Optional)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `BOMCHECK_HOST` | `0.0.0.0` | Listen host |
| `BOMCHECK_PORT` | `8765` | Listen port |
| `DEEPSEEK_BASE_URL` | `""` | OpenAI-compatible `/v1` endpoint |
| `DEEPSEEK_API_KEY` | `""` | API key (or configure in Admin Web UI) |
| `DEEPSEEK_MODEL` | `deepseek-chat` | Default model name |
| `DEEPSEEK_TIMEOUT` | `300` | Request timeout in seconds |
| `PM_REGISTER_CODE` | `PM2026` | Initial invite code for PM self-registration |
| `INHOUSE_MODEL_PREFIXES` | `OEM,INHOUSE` | Comma-separated internal model prefixes for optional brand-only exemption rules |

---

## Community & Feedback

If this tool saves your engineering team hours of BOM checking, a **Star** is always appreciated!

- **Issues & Feature Requests**: [GitHub Issues](https://github.com/ChristopherZhang11/bom-compliance-checker/issues/new) · [GitHub Discussions](https://github.com/ChristopherZhang11/bom-compliance-checker/discussions)
- **Email**: [chris19960307@gmail.com](mailto:chris19960307@gmail.com)

## License

Released under the [MIT License](LICENSE).
