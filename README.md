# HR Management System

A complete HR management system for Indian companies, from the first job requisition to the final settlement. It covers employees, recruitment, onboarding, attendance, payroll, compliance, workforce planning, employee relations, exits and analytics, with role-based access, approvals, an audit log and DPDP privacy tools.

**Simple to run:** a Python backend and a plain HTML, CSS and JavaScript frontend. There is no Node.js, no npm and no build step. FastAPI serves the frontend files itself, so **one command (`python run.py`) installs and runs everything**.

![Dashboard](docs/images/dashboard.webp)

| Sign-in page (dark mode) | Recruitment pipeline |
|---|---|
| ![Sign-in page in dark mode](docs/images/sign-in-dark.webp) | ![Recruitment pipeline](docs/images/recruitment-pipeline.webp) |

**Guides:** [User Guide](docs/user-guide.md) for employees, managers and HR · [Admin Guide](docs/admin-guide.md) for settings, security, backups and deployment.

## Contents

- [Features](#features)
- [Technologies used](#technologies-used)
- [Getting started](#getting-started)
  - [Install dependencies](#install-dependencies)
  - [Run the application](#run-the-application)
- [How it works](#how-it-works)
- [Environment variables](#environment-variables)
- [Sample data](#sample-data)
- [Tests](#tests)
- [Backup and restore](#backup-and-restore)
- [Project structure](#project-structure)
- [Working on the code](#working-on-the-code)
- [Credits](#credits)

## Features

| Module | What it does |
|---|---|
| Employees | Employee master, profile photos, documents, encrypted ID, bank and salary details |
| Recruitment | Requisitions, resume reading, screening, interviews, offers, vendors |
| Onboarding | Document checks, employee record and login, IT, project, induction |
| Attendance & Payroll | Biometric import, leave, claims, payroll, payslips, roster |
| Compliance | PF, ESIC and PT files, challans, statutory rates, contractors, labour law |
| Workforce Planning | Headcount, sites, skills and gaps, movements, bench, training |
| Employee Relations | Surveys, grievances, appraisals, increments, feedback, events, cases |
| Strategic | Stakeholders, plans, decisions, retention, conflict management |
| Exit | Resignation, clearance, knowledge transfer, settlement, letters |
| Analytics | Dashboards, attrition risk, forecasts, utilization, costs, turnaround |
| Approvals, Audit, Privacy | Approval chains, full audit log, DPDP consent, export and erasure |

- **Security:** bcrypt passwords, account lockout, rotating refresh tokens with reuse detection, CSRF protection, a strict Content-Security-Policy, rate limits, validated input, and checked uploads (no macros, no disguised files). Sensitive fields are encrypted and masked, and every reveal is audit-logged.
- **Roles:** Admin, HR, Manager and Employee, with permissions per module and action that can be edited in Settings. A manager sees the whole reporting line; an employee sees only their own records.
- **Approval engine:** reusable multi-step chains (reporting manager, skip level, role, person), no self-approval, comments, notifications and decision hooks.
- **Audit log:** every create, update and delete with old and new values (sensitive values masked), plus sign-ins, downloads, exports and reveals.
- **Recruitment:** requisitions with approval, drafted job descriptions, bulk resume reading, portal import, duplicate merging, and match scores with reasons. Also a drag-and-drop or keyboard pipeline, interviews with clash checks and `.ics` invites, feedback, comparison, offer letters with approval, and vendors. A person makes every decision.
- **Onboarding:** a stepper from documents to completion; name, birth date, Aadhaar (Verhoeff) and PAN checks; employee code format; login creation; IT, project and induction.
- **Attendance and payroll:** punch import or ZKTeco; late, absent and missing-punch flags; unusual patterns (Isolation Forest); leave accrual; and claims with bill reading and a TA/DA policy. Payroll runs go Draft → Reviewed → Locked, with payslip PDFs, PF ECR, ESIC, PT and salary registers, and versioned statutory rates.
- **Workforce and relations:** headcount, skills matrix and gaps, movements, bench, and training effectiveness. Also surveys with sentiment, grievances with classification and an anonymous option, appraisals with weights and rating bands, and increments that update the salary structure.
- **Exit:** notice policy, clearance per department, knowledge transfer, and private exit interviews. Also a full and final settlement (salary, claims, encashment, gratuity, recoveries), letters, contractor document alerts, and labour law tracking.
- **Analytics:** attrition risk with reasons (XGBoost; HR and Admin only; consent respected; no protected attributes), headcount and hiring forecasts (Holt-Winters), utilization, cost anomalies, turnaround, model versions and retraining.
- **DPDP Act 2023:** consent records, and data export and erasure across all modules.
- **Interface:** responsive from phone to desktop, light and dark mode, background photos, and a command palette (**Ctrl + K**). It is keyboard accessible with visible focus, has loading skeletons and empty states, and its animations respect "reduce motion".
- **Operations:** JSON logs with request IDs and daily rotation, friendly errors, health checks, verified backups, tested with 5,000 employees.

## Technologies used

| Area | Technologies |
|---|---|
| Backend | Python 3.11+ (tested on 3.12), FastAPI, Uvicorn, Pydantic 2 |
| Database | SQLAlchemy 2 and Alembic; SQLite by default (nothing to install), PostgreSQL (psycopg 3) for production |
| Security | bcrypt, PyJWT, cryptography (Fernet field encryption), slowapi rate limits |
| Frontend | HTML, CSS with design tokens, JavaScript ES modules (no framework, no build step); Chart.js and Lucide icons included as files |
| Documents | pypdf, python-docx, openpyxl, fpdf2 (PDFs), Pillow, rapidfuzz; optional OCR with Tesseract (pytesseract) |
| Machine learning | pandas, scikit-learn, XGBoost, statsmodels, vaderSentiment, joblib; everything runs locally |
| Integrations (optional) | SMTP email; AI drafts with OpenAI, Anthropic Claude or Ollama; ZKTeco attendance devices (pyzk) |
| Tests | pytest, pytest-cov, Playwright for Python |

All versions are listed in [backend/requirements.txt](backend/requirements.txt) and [backend/requirements-dev.txt](backend/requirements-dev.txt).

## Getting started

**You need:** [Python 3.11 or newer](https://www.python.org/downloads/) and [Git](https://git-scm.com/downloads). No Node.js, no Docker, no database server.

Get the code:

```bash
git clone https://github.com/prajeet-desai-ssm/HR_management_AI_app.git
cd HR_management_AI_app
```

### Install dependencies

**Automatic (recommended).** `python run.py` (next section) installs everything on its first run:

1. It creates the virtual environment `backend/.venv` and installs [backend/requirements.txt](backend/requirements.txt) (about 500 MB). It installs again only when that file changes.
2. It creates `.env` from [.env.example](.env.example), with new secret keys.

**By hand**, if you prefer, in the `backend` folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt        # macOS/Linux: .venv/bin/python -m pip install -r requirements.txt
```

Then copy `.env.example` to `.env` in the project folder. Set `JWT_SECRET_KEY` to a long random string, for example the output of `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Set `FIELD_ENCRYPTION_KEYS` to the output of `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

For the tests, also install the development tools and a browser for Playwright:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

### Run the application

In a terminal (for example **Terminal → New Terminal** in VS Code), in the project folder:

```powershell
python run.py          # macOS/Linux: python3 run.py
```

The app opens in your browser at **http://localhost:8000**. Press **Ctrl+C** in the terminal to stop it.

The first run takes a few minutes. Besides installing the dependencies, it:

1. creates the database (`backend/hrms_dev.db`) and its tables (Alembic migrations)
2. adds demo users, 50 employees and two years of sample data
3. trains the analytics models in the background

Later runs start in a few seconds. After an update of the program, `run.py` installs new requirements, keeps a copy of the database and updates its tables. Every start signs everyone out, so the app opens at the sign-in page.

| Option | What it does |
|---|---|
| `--port 8080` | Use another port (default 8000) |
| `--no-browser` | Don't open the browser |
| `--no-reload` | Don't restart when the code changes |
| `--reset-data` | Delete the local SQLite database and create the sample data again. **All your data is lost.** Not possible in production |
| `--employees 5000` | Add sample employees until there are 5,000 (performance tests) |
| `--keep-sessions` | Stay signed in between starts. Without it, every start signs everyone out, so the app always opens at the sign-in page |

Options can be combined: `python run.py --port 8080 --no-browser`.

> Back up `FIELD_ENCRYPTION_KEYS` from `.env` somewhere safe. Without it, encrypted Aadhaar, PAN, bank and salary data cannot be read.

**Without `run.py`:** after installing the dependencies by hand, run these in `backend`:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head                          # create or update the tables
.\.venv\Scripts\python.exe -m scripts.seed                                  # demo users and sample data
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000     # start the server
```

#### Demo accounts

All demo accounts use the password `Demo@12345!`.

| Email | Role |
|---|---|
| admin@example.com | Admin |
| hr@example.com | HR |
| manager@example.com | Manager (has a team) |
| employee@example.com | Employee (reports to the manager) |

They exist only with the sample data, which can't be added in production.

#### Addresses

| What | Address |
|---|---|
| App | http://localhost:8000 |
| API documentation (Swagger UI; off in production) | http://localhost:8000/docs |
| Health | http://localhost:8000/health and http://localhost:8000/health/ready |

#### If it doesn't start

| Message | What to do |
|---|---|
| `Python 3.11 or newer is required` | Install Python from <https://www.python.org/downloads/> |
| `Port 8000 is used by another program` | `python run.py --port 8080` |
| `HRMS is already running` | It is open in another terminal; the browser opens it |
| `… is in use` with `--reset-data` | Stop the running HRMS first (Ctrl+C) |
| `Unsafe production configuration: …` | Correct the named settings in `.env` |
| The page says "HR Management System could not start" | Press **Reload**; check that the server is still running in the terminal |

#### Optional extras

| Extra | What it adds | Setup |
|---|---|---|
| Tesseract OCR | Reads photos and scanned PDFs of ID cards and bills | [Admin Guide 16.4](docs/admin-guide.md#164-document-verification-and-ocr-tesseract) |
| ZKTeco device | Pulls punches directly from the device | [Admin Guide 17.6](docs/admin-guide.md#176-attendance-devices-and-zkteco) |
| Email (SMTP) | Sends invites, payslips and notifications | [Admin Guide 8](docs/admin-guide.md#8-email-and-notifications) |
| AI drafts | Job descriptions and emails by OpenAI, Claude or Ollama | [Admin Guide 9](docs/admin-guide.md#9-ai--llm-service) |

Everything works without them.

#### Production

Use PostgreSQL, HTTPS and `ENVIRONMENT=production`. See [Deployment](docs/admin-guide.md#13-deployment) and the [security checklist](docs/admin-guide.md#12-security-checklist).

## How it works

```mermaid
flowchart LR
    B["Browser<br/>HTML, CSS and JavaScript modules"] -->|"JSON API /api/v1"| M["FastAPI middleware<br/>security headers, CSRF, rate limits, request IDs"]
    M --> R["API routes<br/>permission and record checks"]
    R --> S["Services<br/>business rules, approvals, audit, ML"]
    S --> D[("Database<br/>SQLite or PostgreSQL")]
    S --> F["backend/storage<br/>documents, photos, models"]
    J["Daily background jobs<br/>retraining, alerts"] --> S
    M -->|"frontend files"| B
```

- **One process.** `run.py` prepares everything and then starts Uvicorn with the FastAPI app in [backend/app/main.py](backend/app/main.py). The same app answers the JSON API under `/api/v1` and serves the files in `frontend/`, so there is no separate web server and nothing to build.
- **Frontend.** `index.html` loads plain JavaScript modules. [js/app.js](frontend/js/app.js) is a small router for addresses like `#/employees` or `#/recruitment/pipeline`. Each page lives in `js/pages/` and draws itself with the `html` template helper from [js/dom.js](frontend/js/dom.js), which escapes every value to prevent XSS. [js/api.js](frontend/js/api.js) talks to the API with `fetch`.
- **Sign-in.** `POST /api/v1/auth/login` checks the bcrypt password, with lockout after repeated failures. It returns a short-lived JWT access token, which the page keeps in memory only, and a refresh token in an httpOnly cookie. The refresh token changes on every use, and reuse of an old one is detected. A second cookie holds a CSRF token that the page sends back in the `X-CSRF-Token` header.
- **Permissions.** Every endpoint is guarded with `require_permission(module, action)`, using the role matrix that Admins can edit in Settings. [services/access_scope.py](backend/app/services/access_scope.py) limits which records each person may see.
- **Business rules** live in [backend/app/services/](backend/app/services/), for example payroll, recruitment, onboarding, exits, analytics and the approval engine. The route files stay thin.
- **Data.** SQLAlchemy 2 models with Alembic migrations, on SQLite by default or PostgreSQL in production.
  - Aadhaar, PAN, bank and salary fields are encrypted with Fernet keys from `.env`. Several keys can be listed, so they can be rotated.
  - These fields are masked on screen until a permitted user reveals them.
  - A SQLAlchemy `after_flush` hook writes every change to the audit log.
- **Files.** Uploaded documents and photos are checked and kept in `backend/storage/`. Payslips, letters and reports are PDFs made with fpdf2.
- **Analytics.** Models run locally:
  - XGBoost for attrition risk with reasons
  - Holt-Winters (statsmodels) for headcount and hiring forecasts
  - Isolation Forest for unusual attendance and costs
  - TF-IDF for resume matching
  - VADER for the sentiment of survey comments

  Models are saved with joblib. A background job, run at start-up and then daily, retrains them, refreshes the scores and sends alerts.
- **Updates.** Every CSS and JS file is loaded from an address that contains the app version (`/v/<version>/js/app.js`), and API answers carry `X-App-Version`. After an update, open pages reload themselves, and a browser never mixes old and new files.
- **Operations.** JSON logs with request IDs (in `backend/logs/`), health checks, and backup and restore scripts.

## Environment variables

Settings are read from `.env` in the project folder; real environment variables override it. `run.py` creates `.env` from [.env.example](.env.example), which explains every key. **Never commit `.env`** (it is in `.gitignore`).

| Variable | Default | Purpose |
|---|---|---|
| `ENVIRONMENT` | `development` | `development`, `test`, `staging` or `production` |
| `DATABASE_URL` | `sqlite:///./hrms_dev.db` | Production: `postgresql+psycopg://user:pass@host:5432/hrms` |
| `JWT_SECRET_KEY` | created by `run.py` | Signs the access tokens |
| `FIELD_ENCRYPTION_KEYS` | created by `run.py` | Encrypts ID, bank and salary data; newest key first |
| `FRONTEND_URL`, `CORS_ORIGINS` | `http://localhost:8000` | Address of the app |
| `COOKIE_SECURE` | `false` | Must be `true` with HTTPS |
| `MAX_FAILED_LOGIN_ATTEMPTS`, `ACCOUNT_LOCKOUT_MINUTES` | 5, 15 | Account lockout |
| `RATE_LIMIT_DEFAULT`, `RATE_LIMIT_LOGIN` | 300/minute, 10/minute | Requests per person, sign-in attempts per IP address |
| `MAX_UPLOAD_SIZE_MB`, `MAX_JSON_KB` | 10, 1024 | Largest file and largest other request |
| `UPLOAD_DIR`, `MODEL_DIR`, `LOG_DIR`, `BACKUP_DIR` | in the project | Folders for files, models, logs and backups |
| `SMTP_*` | off | Email |
| `LLM_PROVIDER` | `disabled` | `openai`, `claude`, `ollama` or `disabled` |
| `COMPANY_NAME`, `COMPANY_ADDRESS` | demo values | Printed on letters and payslips |
| `TESSERACT_CMD`, `OCR_LANGUAGES` | blank, `eng` | Optional OCR |
| `ZK_DEVICE_IP`, `ZK_DEVICE_PORT`, `ZK_DEVICE_PASSWORD` | blank, 4370, 0 | Optional attendance device |
| `BACKUP_RETENTION_DAYS`, `LOG_RETENTION_DAYS` | 14, 30 | How long backups and logs are kept |

For the tests: `E2E_BROWSER` (`chromium` or `firefox`) and `E2E_PORT` (8766).

## Sample data

`python run.py` adds the sample data by itself. To run it by hand, in `backend`:

```powershell
.\.venv\Scripts\python.exe -m scripts.seed                      # reference data + all sample data
.\.venv\Scripts\python.exe -m scripts.seed --reference          # only permissions, lookups, workflows, statutory rates (production)
.\.venv\Scripts\python.exe -m scripts.seed --employees 5000     # the same, then sample employees up to 5,000
.\.venv\Scripts\python.exe -m scripts.seed --reference --reset-permissions   # put the role permissions back to the defaults
```

- It never creates anything twice, so it is safe to run again.
- Sample data is refused when `ENVIRONMENT=production`.
- `--employees` adds a year of payslips, three months of attendance, leave, claims, appraisals, training, candidates, joiners and exits for every sample employee. It takes a few minutes. Use it on a separate database if you want to keep the small one:

```powershell
$env:DATABASE_URL = "sqlite:///./big.db"; python run.py --port 8080 --employees 5000
```

## Tests

Install the test tools once (see [Install dependencies](#install-dependencies)). Then, in `backend` (on macOS/Linux use `.venv/bin/python` instead of `.\.venv\Scripts\python.exe`):

| Command (in `backend`) | What it runs |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest` | All API tests, on a throw-away database (384 tests) |
| `.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term` | The same with coverage (about 93%) |
| `.\.venv\Scripts\python.exe -m pytest tests/test_payroll.py -k gratuity` | One file or one subject |
| `.\.venv\Scripts\python.exe -m pytest e2e` | All browser tests: starts the app on a fresh database (67 tests, about 10 minutes) |
| `$env:E2E_BROWSER="firefox"; .\.venv\Scripts\python.exe -m pytest e2e` | The same in Firefox (`python -m playwright install firefox` first) |
| `.\.venv\Scripts\python.exe -m pytest e2e/test_full_flow.py` | Hire → onboard → attendance → payroll → appraisal → exit → analytics |
| `.\.venv\Scripts\python.exe -m pytest e2e/test_roles.py` | What each role may see and do, on 42 pages at 390, 768 and 1366 px |
| `pip-audit -r requirements.txt` | Known security problems in the packages (`pip install pip-audit` first) |

The tests never touch your data: they use their own databases and folders.

| Tests | Cover |
|---|---|
| `test_auth`, `test_security`, `test_fuzz` | Sign-in, tokens, CSRF, headers, uploads, injection, odd input on every endpoint |
| `test_access`, `test_roles` | Every endpoint with every role; record scope in every module |
| `test_privacy` | Encryption, masking, reveal logging, consent, export and erasure across all tables |
| `test_backup` | Backup and restore with documents and generated PDFs, damaged files |
| `test_paging`, `test_platform` | Long lists, search, errors and logging, health, seed data |
| `test_approvals` | Approval chains and decisions |
| `test_recruitment`, `test_onboarding` | Parsing, scoring, interviews, offers; document checks, employee codes, completion |
| `test_payroll` | PF, ESIC, PT, leave, LOP, overtime, TA/DA, the run lifecycle, statutory files |
| `test_relations`, `test_exits` | Ratings, sentiment, grievances, increments; gratuity, settlement, holding, letters |
| `test_analytics` | Data preparation, predictions, forecasts, costs, anomalies, model files |
| `e2e/*` | The same flows in the browser, plus keyboard, dark mode, phone width, console errors and readable text on the background photo |

## Backup and restore

In `backend`:

```powershell
.\.venv\Scripts\python.exe -m scripts.backup                # database + documents, checked; old backups are deleted
.\.venv\Scripts\python.exe -m scripts.restore db latest     # stop HRMS first
.\.venv\Scripts\python.exe -m scripts.restore docs latest
```

Steps, scheduling and good practice: [Admin Guide 10](docs/admin-guide.md#10-backups-and-restore).

## Project structure

```
HR_management_AI_app/
├── run.py                one-command starter: setup, tables, sample data, server, browser
├── .env.example          every setting, explained (copied to .env, which is never committed)
├── docs/                 user-guide.md, admin-guide.md, images/ (screenshots)
├── backend/              FastAPI app (also serves the frontend)
│   ├── app/
│   │   ├── main.py       app, start-up, daily jobs, serving the frontend
│   │   ├── api/
│   │   │   ├── deps.py   signed-in user, permission guards
│   │   │   └── routes/   one file or folder per module
│   │   ├── core/         config, security, encryption, logging, errors, middleware, permissions, rate limits
│   │   ├── db/           engine, session, declarative base
│   │   ├── models/       SQLAlchemy models
│   │   ├── schemas/      request and response models (input validation)
│   │   └── services/     business rules: payroll/, recruitment/, onboarding/, analytics/ (ML), exits, audit, privacy ...
│   ├── alembic/          database migrations
│   ├── scripts/          seed, seed_bulk, backup, restore, rotate_encryption_key, sign_out_all, e2e_server
│   ├── storage/          documents, photos and trained models (created at run time, not in version control)
│   ├── tests/            pytest API tests
│   └── e2e/              Playwright browser tests (flows.py = shared steps)
└── frontend/             plain HTML / CSS / JS - no build step
    ├── index.html
    ├── css/              tokens.css (design tokens), base.css, components.css, layout.css, modern.css (look and background photos)
    ├── js/
    │   ├── app.js        routes and guards (entry point)
    │   ├── ui.js         components: table, modal, drawer, tabs, toast, kanban, stepper, KPI, chart ...
    │   ├── api.js        fetch client (tokens, refresh, CSRF, errors, update check)
    │   ├── dom.js        html`` builder that escapes everything by default (XSS-safe)
    │   ├── theme-init.js, boot-check.js   small plain scripts that run first (theme; message if the app cannot start)
    │   └── pages/        one file or folder per module
    ├── api-docs/         Swagger UI for /docs
    ├── img/              waves.svg and photos/ (free Unsplash photos, also the app background; credits in photos/CREDITS.md)
    └── vendor/           Chart.js (MIT) and the Lucide licence
```

## Working on the code

There is no build step: edit a file in `frontend/` and refresh the browser. The server restarts by itself when a Python file changes.

- **Re-brand:** change the colour, typography, spacing, radius and shadow tokens in `frontend/css/tokens.css`. Dark mode uses the `[data-theme="dark"]` block.
- **Add a page:**
  1. Create `frontend/js/pages/<name>.js` exporting `async (main, params, query) => {...}`.
  2. Register it with `addRoute()` in `js/app.js`.
  3. Optionally add it to `NAV` in `js/layout.js`, and to `e2e/test_roles.py`.
- **Build markup safely:** always use `` html`...` `` from `js/dom.js`. It escapes every value, which prevents XSS.
- **Content Security Policy:** only same-origin scripts and styles. Don't use inline `<script>`, `onclick=` or `style="..."`. Use files, `addEventListener` and CSS classes.
- **Add an endpoint:** guard it with `require_permission(Module.X, Action.Y)` and check the record with `app/services/access_scope.py`. `tests/test_access.py` fails for an endpoint without a guard.
- **Add a table with personal data:** add it to `TABLES` in `app/services/privacy.py`, to the export and to the erasure. `tests/test_privacy.py` fails if you forget.
- **Change a model:** `alembic revision --autogenerate -m "..."`, read the migration, then `alembic upgrade head`.

## Credits

- Photos: free photos from [Unsplash](https://unsplash.com); photographers and links in [frontend/img/photos/CREDITS.md](frontend/img/photos/CREDITS.md).
- [Chart.js](https://www.chartjs.org/) (MIT licence) and [Lucide](https://lucide.dev/) icons; their licences are in [frontend/vendor/](frontend/vendor/).
