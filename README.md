# Automated Salesforce Deployment Assistant

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend%20%26%20Dashboard-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)](.github/workflows/sf-quality-gate.yml)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A **multi-source Salesforce pre-deployment quality gate** with a Python CLI, FastAPI REST backend, and dark-mode interactive web dashboard. Point it at **any public/private GitHub repository**, upload a **`.zip` archive**, scan a **local SFDX/Metadata folder**, or run the **one-click Demo Scan** — no Salesforce org required to try it.

---

## Problem Statement

Salesforce deployments frequently fail late in the release cycle because of:

- Malformed metadata XML, missing companion `-meta.xml` files, or unresolved `package.xml` dependencies
- Apex governor-limit violations (SOQL/DML statements inside loops)
- Hardcoded 15- or 18-character record IDs and unmaintainable high-complexity methods
- Missing `@isTest` classes or test coverage dropping below Salesforce's 75% deployment minimum
- Poor visibility across developers, QA engineers, and release managers

This tool automates those checks *before* code reaches a sandbox or production org and outputs a weighted **Deployment Readiness Score (0–100)** backed by hard-blocker gates.

---

## Screenshots

### Dashboard & GitHub Repo Scanner
Header, live KPI stats, and the **GitHub Repo URL** tab (supports public and private repos via shallow cloning):

![Dashboard Home & GitHub Repo Scanner](docs/screenshots/dashboard-home.png)

### Drag-and-Drop ZIP Upload
Safe `.zip` archive upload tab (SFDX, Classic Metadata API, and GitHub Download ZIPs):

![Upload ZIP Tab](docs/screenshots/dashboard-upload.png)

### Deployment Readiness Gauge & Filterable Issues
Animated **0–100 Deployment Readiness Score** gauge, category breakdown, hard-blocker banner, and filterable `HIGH` / `MEDIUM` / `LOW` findings table with fix suggestions:

![Deployment Readiness Results & Issues](docs/screenshots/dashboard-results.png)

### Apex Tests & Code Coverage
Test pass/fail breakdown with stack traces (`System.LimitException`) and per-class/trigger coverage bars against Salesforce's 75% minimum:

![Apex Tests & Coverage](docs/screenshots/dashboard-tests.png)

### Multi-Source Scan History
Tracks scans across **GitHub** (including a real scan of `trailheadapps/dreamhouse-lwc` scoring **96.5 READY**), **Demo**, and **Local** projects with one-click **Inspect** and **HTML** report links:

![Recent Scans History](docs/screenshots/dashboard-history.png)

---

## Key Features

- **Multi-Source Scanning (`src/sources/`)**
  - **GitHub Repo Connector:** Validates HTTPS GitHub URLs, shallow-clones (`git clone --depth 1`) into a `TemporaryDirectory()`, supports private repos via `http.extraheader` PAT auth (token never written to argv, URL, disk, or logs), auto-detects `sfdx-project.json` / `force-app/` / `src/` / nested folders, and guarantees temp cleanup in `finally`
  - **Safe ZIP Upload:** Zip-slip path traversal protection, symlink blocking, compressed/uncompressed size caps (default 25 MB / 100 MB), and file-count limits
  - **One-Click Demo Mode:** Bundled `tests/fixtures/sample-sf-app/` containing intentional SOQL/DML-in-loop, hardcoded ID, missing test class, bad XML, and missing dependency defects
- **Metadata Validator (`src/metadata/validator.py`)**
  - Parses SFDX and Classic Metadata API XML with line-accurate error reporting, validates required tags, checks `.cls`/`.trigger` meta pairs, verifies `package.xml` members, and warns on missing custom object layout references
- **Apex Code Quality Analyzer (`src/apex/code_quality.py`)**
  - Comment- and string-literal-aware preprocessing reduces regex false positives
  - Rules `APEX001`–`APEX008`: SOQL in loop, DML in loop, hardcoded Salesforce IDs, cyclomatic complexity, missing sharing declarations, missing `@isTest` classes, empty `catch` blocks, and business logic in triggers
- **Automated Test Runner (`src/sf_testing/test_runner.py` & `src/auth/salesforce_auth.py`)**
  - OAuth 2.0 `client_credentials` (default) and `jwt_bearer` flows with retrying HTTP session
  - Triggers async Tooling API tests (`runTestsAsynchronous`), polls `ApexTestQueueItem`, collects `ApexTestResult` stack traces and `ApexCodeCoverageAggregate`
  - Includes `--mock` and `--offline` modes for demos and CI without org credentials
- **FastAPI Backend + Interactive Web Dashboard (`src/api/app.py`, `templates/dashboard.html`)**
  - CORS-enabled REST API with OpenAPI docs at `/docs`
  - Input tabs: **GitHub Repo URL** | **Upload ZIP** | **Try Demo Project**
  - Animated SVG **Deployment Readiness Score Gauge (0–100)** + category breakdown bars
  - Filterable issues table (`HIGH` / `MEDIUM` / `LOW`, category dropdown, live search) with fix suggestions
  - One-click **Download JSON**, **Download HTML Report**, and historical scan inspection
- **Deployment Ready (`Dockerfile`, `render.yaml`, GitHub Actions)**
  - Non-root Python 3.12 container with `git` installed for live GitHub cloning on free-tier hosting
  - Optional local ZIP packager (`--dry-package`) and REST Metadata API `checkOnly` / deploy helper

---

## Architecture

```mermaid
flowchart TD
    subgraph Inputs["Input Sources (src/sources/)"]
        GH["GitHub Repo URL\n(git clone --depth 1)"]
        ZIP["ZIP Archive Upload\n(zip-slip & size guarded)"]
        LOCAL["Local SFDX / Metadata Dir"]
        DEMO["Demo Fixture\ntests/fixtures/sample-sf-app"]
    end

    subgraph Entry["Interfaces"]
        UI["Dark-Mode Web Dashboard\n(templates/dashboard.html)"]
        API["FastAPI REST API\n(src/api/app.py)"]
        CLI["Click CLI\n(src/cli.py)"]
    end

    LOC["Smart SF Root Locator\nsfdx-project.json / force-app / src"]
    PIPE["Pipeline Orchestrator\n(src/core/pipeline.py)"]

    subgraph Engines["Validation & Test Engines"]
        META["Metadata Validator\nXML + deps + pairs"]
        APEX["Apex Quality Analyzer\nAPEX001–APEX008"]
        TEST["Test Runner\nTooling API / Mock / Offline"]
    end

    SCORE["Readiness Scorer\n0–100 + Hard Blockers"]
    REP["Report Generator\nJSON · HTML · CSV"]
    SF[("Salesforce Org\nOAuth 2.0 + Tooling API")]

    UI --> API
    GH & ZIP & LOCAL & DEMO --> LOC
    API --> GH & ZIP & DEMO
    CLI --> GH & ZIP & LOCAL & DEMO
    LOC --> PIPE
    PIPE --> META & APEX & TEST
    TEST <--> SF
    META & APEX & TEST --> SCORE --> REP
```

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Health check (`{"status": "ok"}`) |
| `GET` | `/` | Interactive dark-mode Web Dashboard |
| `POST` | `/api/scan/github` | Scan public/private GitHub repo (`{ repo_url, branch?, github_token?, mode? }`) |
| `POST` | `/api/scan/upload` | Upload and scan a `.zip` archive (`multipart/form-data`) |
| `POST` | `/api/scan/demo` | Run one-click scan on bundled `sample-sf-app` |
| `GET` | `/api/scans` | List historical scan summaries |
| `GET` | `/api/scans/{scan_id}/report` | Fetch JSON report or download HTML/JSON/CSV (`?format=html&download=true`) |
| `GET` | `/docs` | Auto-generated Swagger / OpenAPI documentation |

---

## Local Setup

### Prerequisites
- Python **3.11+** (tested on 3.12)
- `git` installed and on `PATH` (required for scanning GitHub URLs)

### Install & Run

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy env template (optional for live Salesforce org features)
cp .env.example .env

# 4. Start the Web Dashboard + API
uvicorn src.api.app:app --reload
# Open http://127.0.0.1:8000 (Swagger docs at /docs)
```

---

## CLI Usage Examples

```bash
# Scan a public GitHub Salesforce repo
python -m src.cli scan --repo https://github.com/trailheadapps/dreamhouse-lwc --mock

# Scan a specific branch or private repo (token via env var recommended)
python -m src.cli scan --repo https://github.com/org/private-sf-app --branch develop --offline

# Scan a downloaded .zip archive or local folder
python -m src.cli scan --repo ./my-app.zip --mock --format json,html,csv --out reports
python -m src.cli scan --repo sample_project/clean --mock

# Run the built-in demo fixture
python -m src.cli scan --demo

# Run individual checks
python -m src.cli validate --path sample_project/clean
python -m src.cli analyze  --path sample_project/flawed
python -m src.cli deploy   --path sample_project/clean --dry-package
```

**CI/CD Exit Codes:** `0` = `READY`/`WARNING` · `1` = `BLOCKED` · `2` = `ERROR`

---

## Free-Tier Live Deployment

### Option A — Single-Container Deploy on Render (Fastest & Free)

This repository includes both a production [Dockerfile](Dockerfile) (with `git` preinstalled) and a [render.yaml](render.yaml) blueprint serving both the FastAPI API and Web Dashboard from one URL.

1. Push this repo to GitHub.
2. Go to [Render Dashboard](https://dashboard.render.com/) → **New** → **Blueprint**.
3. Select your GitHub repository — Render detects `render.yaml` automatically.
4. Click **Apply**. Render builds the Docker image, exposes `$PORT`, and verifies `/health`.
5. Open your live Render URL and click **Try Demo Project → Run Demo Scan** to verify!

### Option B — Split Hosting (Render Backend + Vercel Frontend)

If you later build a standalone React/Vite frontend on Vercel:
1. Deploy the backend on Render using `render.yaml`.
2. Set `CORS_ORIGINS=https://your-frontend.vercel.app` in Render's Environment settings.
3. Point the Vercel frontend's API base URL to your Render service URL.

### Option C — Local Docker Test

```bash
docker build -t salesforce-deploy-assistant .
docker run --rm -p 8000:8000 salesforce-deploy-assistant
# Open http://localhost:8000
```

---

## Optional: Connecting a Live Salesforce Org (Tooling API)

By default, external scans run with `--mock` or `--offline` so no Salesforce account is needed. To run **real Apex tests** or **Metadata API `checkOnly` validations** against a Salesforce Developer Edition or Sandbox org:

1. In Salesforce Setup → **App Manager** → **New Connected App**:
   - Enable **OAuth Settings**
   - Add scopes: `api`, `refresh_token`
   - Enable **Client Credentials Flow** (for `client_credentials`, recommended for quick setup) **or** upload an X.509 certificate (for `jwt_bearer`, recommended for enterprise CI/CD).
2. Assign a dedicated integration user (with minimum required permissions) as the Run As user.
3. Configure `.env` (or Render environment variables):
   ```env
   SF_LOGIN_URL=https://login.salesforce.com   # or https://test.salesforce.com for Sandbox
   SF_API_VERSION=v60.0
   SF_AUTH_FLOW=client_credentials
   SF_CLIENT_ID=<Connected App Consumer Key>
   SF_CLIENT_SECRET=<Connected App Consumer Secret>
   ```
4. Run live Apex tests:
   ```bash
   python -m src.cli test --suite SmokeTests
   python -m src.cli deploy --path ./force-app --check-only
   ```

---

## Running Tests

```bash
pytest -v
```

---

## Project Structure

```text
salesforce-deploy-assistant/
├── Dockerfile                      # Production container with git installed
├── render.yaml                     # Render free-tier deployment blueprint
├── .github/workflows/
│   └── sf-quality-gate.yml         # Automated CI quality gate
├── config/settings.json            # Scoring weights, rule config & API version
├── src/
│   ├── cli.py                      # Click CLI (`scan`, `run`, `validate`, `analyze`, `test`, `deploy`)
│   ├── api/app.py                  # FastAPI backend (CORS, multi-source endpoints, report downloads)
│   ├── sources/                    # Multi-source loaders (GitHub, safe ZIP, root locator)
│   ├── metadata/                   # XML/dependency validator & Metadata API deployer
│   ├── apex/code_quality.py        # Comment-aware Apex static analyzer (APEX001–APEX008)
│   ├── auth/salesforce_auth.py     # OAuth 2.0 client (client_credentials + jwt_bearer)
│   ├── sf_testing/test_runner.py   # Tooling API async test runner + mock/offline modes
│   ├── core/                       # Config, Pydantic models, scoring engine & pipeline
│   └── reports/report_generator.py # JSON, HTML, CSV & history index generator
├── templates/
│   ├── dashboard.html              # Dark-mode interactive web dashboard
│   └── report.html                 # Standalone downloadable HTML report
├── sample_project/                 # Local clean & flawed SFDX demo projects
├── tests/
│   ├── fixtures/sample-sf-app/     # Bundled demo fixture for one-click web scans
│   └── test_*.py                   # pytest unit & integration tests
├── .env.example
├── requirements.txt
└── README.md
```

---

## License

MIT — see [LICENSE](LICENSE).
