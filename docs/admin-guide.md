# HR Management System Admin Guide

This guide is for system administrators and HR administrators: sign-in policy, roles, settings, security, privacy, backups, logging, deployment and the administration of each module.

Day-to-day use is in the [User Guide](user-guide.md).

## Contents

1. [Sign-in and account security](#1-sign-in-and-account-security)
2. [Roles and permissions](#2-roles-and-permissions)
3. [Users](#3-users)
4. [Settings](#4-settings)
5. [Approval workflows](#5-approval-workflows)
6. [Audit log](#6-audit-log)
7. [Privacy and DPDP Act 2023](#7-privacy-and-dpdp-act-2023)
8. [Email and notifications](#8-email-and-notifications)
9. [AI / LLM service](#9-ai--llm-service)
10. [Backups and restore](#10-backups-and-restore)
11. [Logging and monitoring](#11-logging-and-monitoring)
12. [Security checklist](#12-security-checklist)
13. [Deployment](#13-deployment)
14. [Updates and database migrations](#14-updates-and-database-migrations)
15. [Recruitment administration](#15-recruitment-administration)
16. [Onboarding administration](#16-onboarding-administration)
17. [Attendance, payroll and statutory compliance](#17-attendance-payroll-and-statutory-compliance)
18. [Workforce planning, employee relations and strategic](#18-workforce-planning-employee-relations-and-strategic)
19. [Exit management](#19-exit-management)
20. [Analytics and predictions](#20-analytics-and-predictions)

---

## 1. Sign-in and account security

| Setting | Default | Meaning |
|---|---|---|
| `MAX_FAILED_LOGIN_ATTEMPTS` | 5 | Failed attempts before the account locks |
| `ACCOUNT_LOCKOUT_MINUTES` | 15 | How long the lock lasts |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 15 | Lifetime of the API access token (renewed silently) |
| `REFRESH_TOKEN_EXPIRE_DAYS` | 7 | How long someone stays signed in without signing in again |
| `PASSWORD_RESET_EXPIRE_MINUTES` | 30 | Lifetime of a reset link |
| `RATE_LIMIT_LOGIN` | 10/minute | Sign-in attempts allowed per IP address |
| `RATE_LIMIT_DEFAULT` | 300/minute | Requests allowed per signed-in person (per IP address before sign-in) |
| `BCRYPT_ROUNDS` | 12 | Password hashing cost (higher is slower and stronger) |

### How sign-in works

- Passwords are hashed with **bcrypt**. The policy (at least 10 characters with upper case, lower case, a digit and a symbol) is enforced on the server.
- The **access token** is held only in browser memory.
- The **refresh token** is an `httpOnly`, `SameSite=Strict` cookie scoped to `/api/v1/auth`. It **rotates** on every use. If an old token is reused, the system treats it as theft and revokes all of that user's sessions.
- Cookie-authenticated endpoints (`/auth/refresh`, `/auth/logout`) also require a matching `X-CSRF-Token` header (double-submit CSRF protection).
- When the app opens, the browser first asks `GET /auth/session` whether its session can continue. An ended session leads to the sign-in page without a failed request, and its cookies are removed.
- `python run.py` signs everyone out at every start, so the app always opens at the sign-in page. Use `python run.py --keep-sessions` to stay signed in between starts. A server started with `uvicorn` (section 13) keeps sessions when it restarts. To sign everyone out at any time (for example after a security incident), run `python -m scripts.sign_out_all` in `backend`.
- Locking an account notifies the user. Failed and successful sign-ins are written to the audit log.
- The box with demo accounts on the sign-in page appears only with `ENVIRONMENT=development` or `test`.

### Unlocking an account

Go to **Settings → Users** and select **Unlock** next to the user. Resetting a password also clears the lock.

---

## 2. Roles and permissions

There are four built-in roles: **Admin, HR, Manager, Employee**. What each sees is summarised in the [User Guide](user-guide.md#2-what-each-role-can-see-and-do).

### 2.1 Module permissions

Permissions are granted per **module** and **action**.

- **Modules:** employees, recruitment, onboarding, attendance_payroll, workforce_planning, employee_relations, compliance_exit, analytics, approvals, documents, audit, users, settings, privacy, ai.
- **Actions:** view, create, update, delete, approve, export, view_sensitive.

Defaults (Admin has everything):

| Module | HR | Manager | Employee |
|---|---|---|---|
| employees | All | view | view |
| recruitment | All | view, create, approve | – |
| onboarding | All | view | – |
| attendance_payroll | All | view, create, approve | view, create |
| workforce_planning | view, create, update, delete, export | view, create | – |
| employee_relations | All | view, create | view, create |
| compliance_exit | All | view, approve | view, create |
| analytics | view, update, export | view | – |
| approvals | view, create, approve | view, create, approve | view, create |
| documents | All | view, create (own) | view, create (own) |
| privacy | All | view, create (own) | view, create (own) |
| audit | view | – | – |
| users | view, create, update | – | – |
| settings | – | – | – |
| ai | view, create | view, create | – |

**To change them (Admin only):**

1. Go to **Settings → Roles & permissions** and pick a role.
2. Tick or untick the actions and select **Save**. Changes apply within about a minute, with no restart.

- **Admin** always has full access and can't be edited, so nobody can lock the system.
- A permission you remove **stays removed** after restarts and updates. An update adds only permissions that are new in that version.
- To restore the defaults, run `python -m scripts.seed --reference --reset-permissions`, or call `POST /api/v1/roles/reset-defaults`. This discards your own changes.
- The defaults are defined in `backend/app/core/permissions.py`.

### 2.2 Record-level scope

This is applied on top of module permissions:

- **Admin / HR:** all employees.
- **Manager:** themselves and everyone below them in the reporting line, at any depth.
- **Employee:** only their own record.

Records outside someone's scope return *not found*, so the system doesn't reveal that they exist.

Some rules are fixed and can't be changed in the matrix:

| Rule | Reason |
|---|---|
| Documents of other people need `employees: view_sensitive` | They show ID numbers and pay in clear |
| Managers never see team salaries, payslips or settlement amounts | Pay is private |
| Exit interview answers and attrition risk: HR and Admin roles only | Confidential |
| Nobody can approve, clear or manage their own request or exit | Separation of duties |
| Admin and HR accounts are changed only by Admins | No self-promotion |

### 2.3 Sensitive data

Aadhaar, PAN, bank account, IFSC and salary are **encrypted in the database** and **masked in the UI and API**.

- Only roles with `employees: view_sensitive` can reveal or edit them.
- Each reveal writes a `view_sensitive` audit entry.

### 2.4 Profile photos

- Everyone can add, change or remove **their own** photo. Changing someone else's needs `employees: update` (HR and Admin by default).
- JPG, PNG or WebP, up to 5 MB and 60 megapixels. The file must really be a picture of that type.
- Each photo is redrawn as a 320 × 320 JPEG. Camera details and the GPS location that phones store are not kept, nor is the file name.
- Photos are stored under `UPLOAD_DIR/photos/` with random names. Backups of the documents folder include them.
- The API gives a signed link (`photo_url`) to people who may see the employee. A link works for one to two hours. It stops working at once when the photo is changed or removed. Photos are sent with `Cache-Control: no-store`.
- Erasing or deleting an employee deletes the photo ([7](#7-privacy-and-dpdp-act-2023)).

---

## 3. Users

Manage logins under **Settings → Users** (Admin and HR).

**Add a login**

1. Select **Add user**.
2. Enter the full name, email and role. Choose the **Employee record** if the person has one.
3. Enter a temporary password and select **Create**.
4. Give the temporary password to the person safely and ask them to change it in **Settings → Security**.

The employee record is what lets approval chains find a person's manager and lets people see their own profile, leave and payslips. One employee can have one login. Onboarding links it for you when **Create an HRMS login** is ticked.

**Change a role or the linked employee later** (for example when someone becomes a manager): an Admin does this with the API ([4.4](#44-calling-the-api)). Find the user's number with `GET /users?search=<email>`, then call `PATCH /users/<number>` with `{"role": "manager"}` or `{"employee_id": 12}`. The new role applies at once; the person sees the new menu after reloading the page. The change is audit-logged.

**Other actions**

- **Deactivate / Activate:** a deactivated user is signed out everywhere and can't sign in. Do this on the last working day; marking an employee as exited does not close the login.
- **Unlock:** clears a lockout.
- Only **Admins** can create or modify Admin and HR accounts.
- Nobody can change their own role or deactivate themselves.

---

## 4. Settings

### 4.1 Where each setting is

| What | Where | Who | Details |
|---|---|---|---|
| Roles and permissions | Settings → Roles & permissions | Admin | [2](#2-roles-and-permissions) |
| Logins | Settings → Users | Admin, HR | [3](#3-users) |
| Employee code format | Settings → Employee codes | Admin | [16.3](#163-employee-code-format) |
| PF, ESIC, PT, payroll and claims rules | Compliance & Exit → Statutory settings | Admin, HR | [17.2](#172-statutory-rates-pf-esic-pt) |
| Leave types and accrual | Attendance & Payroll → Leave → Leave types | Admin, HR | [17.4](#174-leave-policies) |
| Holidays | Attendance & Payroll → Leave → Holidays | Admin, HR | [17.4](#174-leave-policies) |
| Shifts and weekly offs | Attendance & Payroll → Roster | Admin, HR | [17.5](#175-shifts) |
| Device IDs, UAN, ESIC number, PT state | Attendance & Payroll → Biometric → Device IDs | Admin, HR | [17.6](#176-attendance-devices-and-zkteco) |
| Offer letter template | Recruitment → Jobs → Offer template | Admin, HR | [15.7](#157-offer-letter-template) |
| Relieving and experience letter templates | Settings → Exit policy | Admin, HR | [19.5](#195-relieving-and-experience-letter-templates) |
| Notice, gratuity, leave encashment | Settings → Exit policy | Admin, HR | [19.3](#193-exit-policy) |
| Prediction thresholds | Settings → Analytics | Admin, HR | [20.3](#203-minimum-data-not-enough-data) |
| Turnaround targets | Analytics → Turnaround → Set targets | Admin, HR | [User Guide](user-guide.md#197-turnaround) |
| Skills used to read resumes | Recruitment → Candidates → Skills list | Admin, HR | [15.4](#154-resumes-imports-and-the-skills-list) |
| Everything technical | `.env` file | Server administrator | below |
| Background photo and section photos | `frontend/img/photos/` | Server administrator | [4.5](#45-background-and-section-photos) |

### 4.2 The .env file

Technical settings are in `.env` in the project folder. `python run.py` creates it from `.env.example`, with new secret keys, if it doesn't exist. Every key is explained in `.env.example`. Environment variables override the file. Restart HRMS after a change.

Secrets belong only in `.env` or your secret manager, never in code or email.

| Group | Keys |
|---|---|
| General | `ENVIRONMENT`, `DEBUG`, `FRONTEND_URL` (address used in emails) |
| Database | `DATABASE_URL` (SQLite file by default; PostgreSQL in production) |
| Sign-in | `JWT_SECRET_KEY`, token lifetimes, lockout, `BCRYPT_ROUNDS`, `COOKIE_SECURE`, `COOKIE_SAMESITE` |
| Encryption | `FIELD_ENCRYPTION_KEYS` (comma-separated, newest first) |
| Limits | `CORS_ORIGINS`, `RATE_LIMIT_ENABLED`, `RATE_LIMIT_DEFAULT`, `RATE_LIMIT_LOGIN`, `RATE_LIMIT_STORAGE_URI`, `MAX_JSON_KB` (largest request that is not a file) |
| Email | `SMTP_*` |
| Documents | `UPLOAD_DIR`, `MAX_UPLOAD_SIZE_MB`, `ALLOWED_UPLOAD_EXTENSIONS` |
| Company | `COMPANY_NAME`, `COMPANY_ADDRESS` (printed on letters and payslips) |
| Recruitment | `INTERVIEW_*`, `GOOGLE_*`, `MS_*` ([15.3](#153-settings-env)) |
| Onboarding | `TESSERACT_CMD`, `OCR_LANGUAGES` ([16.4](#164-document-verification-and-ocr-tesseract)) |
| Attendance | `ZK_DEVICE_IP`, `ZK_DEVICE_PORT`, `ZK_DEVICE_PASSWORD` ([17.6](#176-attendance-devices-and-zkteco)) |
| Analytics | `MODEL_DIR` (trained models; default `backend/storage/models`) |
| AI | `LLM_PROVIDER`, `LLM_MAX_TOKENS`, `LLM_TIMEOUT_SECONDS`, `OPENAI_*`, `ANTHROPIC_*`, `OLLAMA_*` |
| Logging | `LOG_LEVEL`, `LOG_DIR`, `LOG_RETENTION_DAYS`, `LOG_JSON` |
| Backups | `BACKUP_DIR`, `BACKUP_RETENTION_DAYS`, `PG_BIN_DIR` |

With `ENVIRONMENT=production`, HRMS **refuses to start** if `JWT_SECRET_KEY` is a placeholder, `COOKIE_SECURE` is false, `DEBUG` is true, `CORS_ORIGINS` contains `*`, or the database is SQLite. Sample data is refused too.

Two keys need care:

- **`FIELD_ENCRYPTION_KEYS`**: without it, encrypted data can't be read, not even from a backup.
- **`JWT_SECRET_KEY`**: changing it signs everyone out, and cuts the link between anonymous reporters and their grievances and survey answers ([18.4](#184-sentiment-and-grievance-classification)).

### 4.3 Rotating the encryption key

1. Generate a new key and put it **first**: `FIELD_ENCRYPTION_KEYS=<new>,<old>`.
2. Restart HRMS. Data encrypted with either key can still be read.
3. Take a backup, then run `python -m scripts.rotate_encryption_key` in `backend`.
4. Remove the old key from the list. Keep it as long as you keep backups made with it.

### 4.4 Calling the API

A few rare tasks have no screen: changing a role ([3](#3-users)), carrying leave forward ([17.4](#174-leave-policies)) and new workflows ([5](#5-approval-workflows)). Outside production, use the API page at `/docs`. Otherwise use PowerShell; it asks for your email and password and stores neither:

```powershell
$base  = "https://hr.example.com/api/v1"
$cred  = Get-Credential
$login = Invoke-RestMethod -Method Post "$base/auth/login" -ContentType "application/json" -Body (@{ email = $cred.UserName; password = $cred.GetNetworkCredential().Password } | ConvertTo-Json)
$auth  = @{ Authorization = "Bearer $($login.access_token)" }

(Invoke-RestMethod "$base/users?search=asha" -Headers $auth).items | Select-Object id, full_name, role
Invoke-RestMethod -Method Patch "$base/users/5" -Headers $auth -ContentType "application/json" -Body '{"role": "manager"}'
```

The token is valid for 15 minutes. The same permissions and the audit log apply as on the screens.

### 4.5 Background and section photos

- The photos are free Unsplash photos in `frontend/img/photos/`. Their sources and photographers are listed in `CREDITS.md` there. The people in them are not employees.
- `wallpaper-light.webp` is the background of the whole app, and `wallpaper-dark.webp` is the background in dark mode. Each part of the app also has its own photo in its page headers.
- **To use your own photo,** save a landscape picture about 1920 pixels wide as WebP, under the same file name, and add its source to `CREDITS.md`. Use only photos you have the right to use. Calm, bright pictures work best. Open pages pick up the change by themselves ([14](#14-updates-and-database-migrations)).
- Text never sits on the bare photo. Cards are solid, and tabs, filter bars, back links and similar items get a frosted panel. A browser test checks this on the main pages (`e2e/test_ui.py`).
- People who turn on *high contrast* or *increase contrast* on their computer or phone see a plain background, and so do printouts.

---

## 5. Approval workflows

Workflows are templates. Nine are created by default:

| Code | Chain |
|---|---|
| `leave_request` | Reporting manager |
| `general_request` | Reporting manager → HR |
| `resignation` | Reporting manager → Skip-level manager → HR |
| `requisition` | HR → Admin (job requisitions) |
| `offer_approval` | The job's hiring manager → Admin (offer letters) |
| `reimbursement` | Reporting manager → HR (bill reimbursements) |
| `travel_claim` | Reporting manager → HR (TA/DA claims) |
| `increment_approval` | The employee's manager → Admin (salary increments) |
| `fnf_settlement` | The employee's manager → Admin (full and final settlement) |

### Approver types

| Type | Who approves |
|---|---|
| `reporting_manager` | The requester's manager. Falls back to HR if they have none. |
| `skip_level_manager` | The manager's manager. Falls back to HR if there is none. |
| `role` | Any active user with the given role (`approver_value`: "hr"). |
| `user` | A specific user id (`approver_value`). |
| `context` | A user supplied by the module when the request is raised (`approver_value` names it). `offer_approval` uses `hiring_manager`: the job's hiring manager. Falls back to HR if none is set. |

### Rules

- A step assigned to the requester is skipped automatically.
- Requesters can never approve their own request.
- Rejecting requires a comment.
- Admins can act on any step as an override. The override is recorded in the comment.
- Leave, claims, offers, increments, resignations and settlements take effect only when they are raised in their own module. A request raised with **Approvals → New request** is a note with a decision: it changes no other record.

### Creating a workflow

Admin and HR can create workflows with the API ([4.4](#44-calling-the-api)), `POST /approvals/workflows`:

```json
{
  "code": "expense_claim",
  "name": "Expense Claim",
  "module": "attendance_payroll",
  "steps": [
    {"name": "Manager", "approver_type": "reporting_manager"},
    {"name": "Finance", "approver_type": "role", "approver_value": "hr"}
  ]
}
```

### Using the engine from code

Developers can route anything for approval and react to the decision:

```python
from app.services import approval_engine as approvals

req = approvals.submit(db, "expense_claim", requester=user,
                       entity_type="expense", entity_id=claim.id,
                       title="Travel – ₹4,200", payload={"amount": 4200})

@approvals.on_decision("expense_claim")
def _on_expense_decided(db, request):
    if request.status == "approved":
        ...  # mark the claim payable
```

---

## 6. Audit log

**Settings → Audit log** (requires `audit: view`) shows every change: **who, what, when, old value and new value**.

- Records are captured automatically for every create, update and delete, in the same database transaction as the change. Bulk work is recorded once: a payroll run, not each of its payslips; a correction, not each recalculated attendance day.
- Also logged: `login`, `login_failed`, `logout`, `password_reset*`, `view_sensitive`, `download` and `export`.
- Sensitive fields appear as `***` / `***changed***`. Decrypted personal data never enters the audit table.
- Filter by record type and action. The API also supports `entity_id`, `user_id` and date ranges (`GET /api/v1/audit`).
- The audit table is append-only through the app. For tamper evidence, restrict `UPDATE`/`DELETE` on `audit_logs` at the database level for the app user. Erasure ([7](#7-privacy-and-dpdp-act-2023)) needs `UPDATE`, so run it with a different user if you do.

---

## 7. Privacy and DPDP Act 2023

| DPDP need | Where |
|---|---|
| Consent per purpose, with timestamp and notice version | Employee profile → **Privacy**. The history is append-only. |
| Role-based data access | Permissions plus record-level scope (section 2); masked sensitive fields |
| Right to access | **Download data (JSON)** on the own profile, or by HR in **Privacy (DPDP)** |
| Right to erasure | The person selects **Request erasure**; HR decides in **Privacy (DPDP)** |
| Accountability | Exports, reveals and erasures are audit-logged |

### Consent purposes

| Purpose | Text shown |
|---|---|
| `employment_records` | Maintaining employment and HR records |
| `payroll_processing` | Salary, tax and statutory deductions |
| `background_verification` | Pre-employment background checks |
| `communications` | HR announcements by email |
| `analytics` | Workforce analytics, including attrition risk estimates about you (seen only by HR and Admin) |

Refusing `analytics` deletes the person's attrition score, makes no new one and leaves them out of the training data. Texts are in `CONSENT_PURPOSES` in `backend/app/services/privacy.py`; raise `NOTICE_VERSION` there when you change one.

### What the data export contains

Everything the modules hold about the person: employee record, login, consents, documents (list), recruitment, onboarding, attendance, leave, payroll (locked months), claims, skills, movements, training, feedback shared with them, grievances, surveys, appraisals, approved increments, exit, approvals, notifications and their audit trail.

It leaves out, and says so:

- anonymous grievances and survey answers (a person who exports their **own** data gets their own anonymous grievances)
- confidential notes by others: feedback not shared, HR cases, internal grievance notes
- attrition risk estimates

### What erasure does

An employee who appears in reviewed or locked payroll can be erased only **after their exit**, because the employer must keep those records. Erasing can't be undone.

| Removed or deleted | Kept |
|---|---|
| Name, email, phone, address, birth date, gender, Aadhaar, PAN, bank and salary | Employee code, joining and exit dates, status, department, designation |
| Documents, profile photo, payslip PDFs, letters, handover and bill files | Payslip amounts (encrypted) and statutory files already produced |
| Login, sessions, notifications | Attendance days, leave days and overtime hours, without notes |
| UAN, ESIC number, device ID, punches, balances | Claim and settlement amounts (accounts) |
| Candidate and joiner details, emails, interview notes | Consent records, as proof of consent |
| Text in named grievances, appraisals, feedback, cases, exits | Scores, structured exit reasons, movement history |
| Attrition score, skills | Anonymous grievances and surveys (changing them would give the author away) |
| Old and new values in the audit log | The fact that something happened, and when |

The list per table is `TABLES` in `backend/app/services/privacy.py`; an automated test fails if a new table with personal data is missing from it. Review it, and `RETAINED_FIELDS`, with your legal adviser.

An employee with payroll records can't be deleted, only erased or marked as exited. A candidate who never joined is erased with **Delete candidate** ([15.8](#158-candidate-data-dpdp)).

Backups still hold erased data until they expire (`BACKUP_RETENTION_DAYS`). After restoring an older backup, repeat the erasures made since.

---

## 8. Email and notifications

- Set `SMTP_ENABLED=true` and the `SMTP_*` values. Port 465 uses SSL, and other ports use STARTTLS when `SMTP_USE_TLS=true`.
- Emails are queued and only sent **after the database transaction commits**, in a background thread. Failures are logged and never break a request.
- With SMTP disabled, emails are logged (not sent). In-app notifications always work.
- The browser checks the unread count every 30 seconds.

---

## 9. AI / LLM service

Optional. Set `LLM_PROVIDER` to one of:

| Provider | Settings |
|---|---|
| `openai` | `OPENAI_API_KEY`, `OPENAI_MODEL` |
| `claude` | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` (default `claude-opus-5-5`), `ANTHROPIC_EFFORT` |
| `ollama` | `OLLAMA_BASE_URL`, `OLLAMA_MODEL` (runs locally, so no data leaves your network) |
| `disabled` | The default: built-in templates are used |

`LLM_TIMEOUT_SECONDS` (120) limits how long a draft may take. If it takes longer, the template is used instead.

**A local model on a computer without a graphics card.** Ollama then runs on the processor, and a 3-billion-parameter model such as `llama3.2:3b` writes about 2 words a second on an older CPU: about 3-4 minutes for a job description and 2 minutes for an email. Set `LLM_TIMEOUT_SECONDS=600` so drafts are not cut off, and keep `OLLAMA_KEEP_ALIVE` (default `30m`) so the model stays in memory between drafts; loading it again takes 30-60 seconds. The email window opens with the template at once and asks the AI only when you select **Draft with AI**. If the model adds a gap of its own, such as `{date}`, the complete template is used instead. A cloud provider (`claude` or `openai`) answers in seconds.

Developers use `from app.services.llm import generate_text`. Users with `ai: create` can call `POST /api/v1/ai/generate`.

The Claude provider enables server-side refusal fallbacks (`fallbacks: "default"`), so a declined request is retried on a fallback model in the same call.

> **Privacy:** don't send Aadhaar, PAN, bank or salary data to external AI providers. Use Ollama if prompts must contain personal data.

---

## 10. Backups and restore

### 10.1 Back up

Run in `backend`, with the virtual environment (`.venv\Scripts\python.exe` on Windows, `.venv/bin/python` elsewhere):

| Command | What it does |
|---|---|
| `python -m scripts.backup` | Database and documents, then deletes backups older than the retention period |
| `python -m scripts.backup --db-only` | Database only |
| `python -m scripts.backup --docs-only` | Documents only |
| `python -m scripts.backup --retention-days 30` | Keep 30 days instead of `BACKUP_RETENTION_DAYS` (14) |
| `python -m scripts.backup --before-upgrade` | A SQLite copy, only if an update is about to change the tables (`run.py` does this by itself) |

- **SQLite (the default):** nothing extra to install. It uses SQLite's online-backup API, so it is safe while HRMS is running.
- **PostgreSQL:** needs the client tools (`pg_dump`, `pg_restore`) on PATH, or set `PG_BIN_DIR`. The password is passed through `PGPASSWORD`, not the command line.

Output:

| File | Holds |
|---|---|
| `backups/db/hrms_YYYYMMDD_HHMMSS.sqlite3` (or `.dump`) | The whole database |
| `backups/documents/documents_YYYYMMDD_HHMMSS.zip` | Uploaded files and generated PDFs: payslips, letters, offers, statutory files |

Each file is checked before it is kept. Old backups are deleted only after a successful run.

**Not in the backup:** `.env` (store `FIELD_ENCRYPTION_KEYS` safely and **separately**), logs, and trained models, which are trained again from the data.

### 10.2 Restore

1. **Stop HRMS** (Ctrl+C in its terminal, or stop the service).
2. Restore the database and the documents **from the same day**:

   ```bash
   cd backend
   python -m scripts.restore db latest       # or the path of a backup file
   python -m scripts.restore docs latest     # or the path of a .zip file
   ```

3. Confirm by typing `yes` (PostgreSQL: the database name). `--yes` skips the question.
4. Check that `.env` holds the encryption key that was in use when the backup was made.
5. Start HRMS. `run.py` updates the tables if the backup is from an older version; otherwise run `alembic upgrade head`.
6. Open an employee and select **Reveal**: readable details mean the key is right. Open a payslip PDF.
7. **Analytics → Models → Retrain** if a model is missing or older than the data.

What protects you:

- The backup is checked first. A damaged file, or one that is not from HRMS, is refused and nothing changes.
- What was there before is kept next to it as `*.before-restore-<time>`. Delete it when you are sure. It holds personal data.
- A PostgreSQL restore runs in one transaction. Documents are swapped in only after everything has been unpacked.

### 10.3 Daily backup

**Linux (cron)**, daily at 02:00:

```cron
0 2 * * * cd /opt/hrms/backend && .venv/bin/python -m scripts.backup >> logs/backup.log 2>&1
```

**Windows (Task Scheduler)**, in an admin PowerShell:

```powershell
$action  = New-ScheduledTaskAction -Execute "C:\hrms\backend\.venv\Scripts\python.exe" -Argument "-m scripts.backup" -WorkingDirectory "C:\hrms\backend"
$trigger = New-ScheduledTaskTrigger -Daily -At 2am
Register-ScheduledTask -TaskName "HRMS Daily Backup" -Action $action -Trigger $trigger -RunLevel Highest
```

### 10.4 Good practice

- Copy backups **off the server** (another disk, NAS or cloud bucket), and protect them: they hold personal data.
- Test a restore every month, on another computer or with another `DATABASE_URL` and `UPLOAD_DIR`.

---

## 11. Logging and monitoring

- Logs go to `backend/logs/app.log` (`LOG_DIR`) as JSON lines, rotated **daily at midnight (UTC)** and kept for `LOG_RETENTION_DAYS`. In development they also print to the console.
- Every request gets an **`X-Request-ID`**, which appears in the logs, in error messages and in audit entries.
- When a user reports *"Something went wrong … Reference abc123"*, search the log for that ID to find the full stack trace. Users never see internal details.
- Errors in the browser are sent to the log too (`Browser error on …`, logger `hrms.browser`), with the page and a request ID.
- Passwords, tokens and sensitive fields are redacted, and values in database errors are left out.

### Health endpoints

| Endpoint | Use |
|---|---|
| `GET /health` | Liveness: the process is up. Shows the environment. |
| `GET /health/ready` | Readiness: database and storage are reachable. Returns `503` if not. |

Point your load balancer or uptime monitor at these.

### Background jobs

When HRMS starts, and then every 24 hours, it checks contractor documents that expire soon, prepares the payroll figures for Analytics, trains models that are missing or too old, refreshes attrition scores and sends utilization alerts. A failed job is logged as `Daily job failed` and does not stop the app. No scheduler is needed.

---

## 12. Security checklist

Before going live:

- [ ] `ENVIRONMENT=production`, `DEBUG=false`
- [ ] Strong random `JWT_SECRET_KEY` and `FIELD_ENCRYPTION_KEYS`, stored in a secret manager and backed up separately
- [ ] HTTPS everywhere, with `COOKIE_SECURE=true`
- [ ] `CORS_ORIGINS` set to your real address only
- [ ] No demo users: production starts with reference data only. Create the first Admin as described in [13](#13-deployment).
- [ ] `RATE_LIMIT_STORAGE_URI=redis://…` if you run more than one API process
- [ ] Database user has least privilege. Consider revoking `UPDATE`/`DELETE` on `audit_logs`.
- [ ] Daily backups scheduled, copied off-server, and restore tested
- [ ] `UPLOAD_DIR`, `MODEL_DIR`, `LOG_DIR` and `BACKUP_DIR` outside the web root, readable only by the app's account
- [ ] Check the packages from time to time: `pip install pip-audit`, then `pip-audit -r requirements.txt` in `backend`

### Built-in protections

- **Permissions:** every API endpoint except sign-in, password reset and health needs a signed-in user. Module endpoints check the permission and the record's scope. Automated tests walk all endpoints with each role.
- **SQL injection:** ORM with bound parameters only. In searches, `%` and `_` are ordinary characters.
- **Input validation:** every body and query is validated (lengths, ranges, dates, enums); requests are limited to `MAX_JSON_KB`.
- **XSS:** the frontend builds all markup with an `html`` ` helper that escapes every value, markup is rejected in name and title fields, and a strict Content-Security-Policy blocks inline scripts, inline styles and third-party code.
- **CSRF:** SameSite=Strict cookies plus a double-submit token.
- **Uploads:** allowed extensions only, checked against the content; size limit while uploading; Office files with macros, oversized archives and images with extreme dimensions are refused; stored under random names; always downloaded, never executed.
- **Exports:** CSV and Excel cells that would start a formula are neutralised.
- **Headers:** `X-Frame-Options: DENY`, `nosniff`, HSTS in production. Rate limiting per person and per IP address.
- **API docs** (`/docs`) are off in production.

---

## 13. Deployment

There is nothing to build. FastAPI serves both the API (`/api/v1/...`) and the HTML/CSS/JS frontend (`/`) from one process. Put it behind a reverse proxy (nginx, Caddy or IIS) that terminates HTTPS:

```
https://hr.example.com/   ->  uvicorn (FastAPI) on 127.0.0.1:8000   (UI + API on one origin)
```

```bash
cd backend
alembic upgrade head
python -m scripts.seed --reference
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 4 --proxy-headers --forwarded-allow-ips=127.0.0.1
```

- Use `--proxy-headers` so that rate limiting and the audit log see real client IPs.
- Set `FRONTEND_URL=https://hr.example.com` so email links point to the right place.
- To serve the frontend from a different folder, set `FRONTEND_DIR`.

### The first Admin

Production has no demo users. Create the first Admin once, in `backend`. The password is asked for and not stored in your shell history:

```bash
python -c "import getpass; from app.db.session import SessionLocal; from app.models import User; from app.core.security import hash_password; db = SessionLocal(); db.add(User(email='admin@your-company.com', full_name='HR Administrator', role='admin', hashed_password=hash_password(getpass.getpass('Password: ')))); db.commit()"
```

Create everyone else in **Settings → Users** or through **Onboarding**.

### Size and speed

Tested with 5,000 employees, two years of payroll and attendance. Lists are paged and searched on the server. On a 4-core server with SQLite, payroll for 5,000 people computes in about 10 seconds and locks (with all PDFs) in under a minute, and training the attrition model takes about 45 seconds in the background. To try it yourself, use a separate database: `python run.py --employees 5000` adds sample employees (local use only).

---

## 14. Updates and database migrations

`python run.py` does all of this by itself. For a manual update:

1. Stop HRMS and take a backup.
2. Replace the program files. Keep `.env`, `backend/storage`, `backups` and the database.
3. Run:

   ```bash
   cd backend
   pip install -r requirements.txt
   alembic upgrade head                 # update the tables
   python -m scripts.seed --reference   # new permissions, workflows and reference data
   ```

4. Start HRMS.

With SQLite, `run.py` keeps a copy in `backups/db` before it changes any table. To go back, restore that copy together with the earlier program files.

Pages that are open during an update reload themselves the next time the user goes to another page. API answers carry `X-App-Version`, which changes when any frontend file changes. The page loads every CSS and JS file from an address that contains this version (`/v/<version>/js/app.js`), so after an update a browser never mixes in a file it kept from an older version. A page made of old and new files would not start at all. The app's own files are also sent with `Cache-Control: no-cache`, so browsers check them with the server before each use. If the app cannot start (for example, the server does not answer), the page shows "HR Management System could not start" with a **Reload** button instead of staying empty.

For developers:

```bash
alembic revision --autogenerate -m "add leave"    # after changing models
alembic downgrade -1                              # roll back one step
alembic check                                     # verify models and DB match
```

Always review autogenerated migrations. Encrypted columns are rendered as plain `TEXT`.

---

## 15. Recruitment administration

Day-to-day use is described in the [user guide](user-guide.md#11-recruitment). This section covers access, workflows, settings, data handling and the AI features.

### 15.1 Permissions

Every recruitment screen and API endpoint checks the `recruitment` module permission. An automated test walks all recruitment endpoints to confirm this.

| Action | Allows | Default roles |
|---|---|---|
| `view` | Jobs, candidates, pipeline, vendors, interviews, feedback on interviews you sit on | Admin, HR, Manager |
| `create` | Raise requisitions, add/upload/import candidates, schedule interviews, add vendors and vendor notes | Admin, HR, Manager |
| `update` | Edit candidates and jobs, screen and rank, move stages, offers, emails, panels, skills list, offer template | Admin, HR |
| `delete` | Delete draft jobs, candidates (erasure), vendors | Admin, HR |
| `approve` | Shown in the matrix for consistency. Approving requisitions and offers happens in **Approvals** and is controlled by the `approvals` → `approve` permission plus the workflow step | Admin, HR, Manager |
| `export` | Candidate CSV export | Admin, HR |
| `view_sensitive` | See candidate email, phone and salary unmasked, and salaries in comparisons | Admin, HR |

Change these in **Settings → Roles & permissions**. Employees have no recruitment access by default.

### 15.2 Approval workflows

| Workflow | Chain | When approved | When rejected or withdrawn |
|---|---|---|---|
| `requisition` | HR → Admin | The job becomes **Open** | The job returns to **Rejected** / **Draft** for editing |
| `offer_approval` | Job's hiring manager → Admin | The offer can be emailed | The offer returns to **Not approved** / **Draft** |

- A requester can never approve their own request. When HR raises a requisition, the HR step therefore needs another HR user, or an Admin acting as an override (recorded in the comment).
- If a job has no hiring manager, the first offer step falls back to HR.
- Offers are locked while in approval and after approval. The emailed PDF is exactly the letter the approvers saw.
- Decisions update jobs and offers through hooks in `backend/app/services/recruitment/hooks.py`.

### 15.3 Settings (.env)

| Setting | Default | Meaning |
|---|---|---|
| `COMPANY_NAME` | HRMS Demo Pvt Ltd | Used on offer letters, job descriptions and candidate emails |
| `COMPANY_ADDRESS` | Mumbai, Maharashtra, India | Printed on offer letters |
| `INTERVIEW_TIMEZONE` | Asia/Kolkata | Time zone for invites and suggested slots |
| `INTERVIEW_DAY_START` / `INTERVIEW_DAY_END` | 09:30 / 18:30 | Suggested slots fall inside these hours, Monday to Friday |
| `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_CALENDAR_SUBJECT` | blank | Optional Google Workspace free/busy check (service account with domain-wide delegation, scope `calendar.freebusy`) |
| `MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_ORGANIZER_EMAIL` | blank | Optional Microsoft 365 free/busy check (Graph `getSchedule`; the app needs the `Calendars.Read` application permission) |
| `LLM_PROVIDER` | disabled | AI drafting for job descriptions and emails (see [section 9](#9-ai--llm-service)) |
| `SMTP_*` | | Outbound email for invites, offers and follow-ups (see [section 8](#8-email-and-notifications)) |
| `MAX_UPLOAD_SIZE_MB` | 10 | Size limit per resume or document |

**Interview scheduling works with no calendar account.** Clashes are always checked against interviews already scheduled in HRMS. The Google and Microsoft checks run only when their credentials are set. If a provider fails, the scheduler shows a warning and carries on; it never blocks scheduling. Invites are standard `.ics` files (RFC 5545) attached to the email, so they open in any calendar app.

With `SMTP_ENABLED=false`, emails are written to the application log instead of being sent, and they still appear in the candidate's email history.

### 15.4 Resumes, imports and the skills list

- **Resume upload:** PDF (read with `pypdf`), Word .docx (`python-docx`) and TXT, up to 25 files per upload. Scanned image-only PDFs have no text to read; add those candidates by hand.
- **Portal import:** CSV or Excel .xlsx (`openpyxl`), up to 10 MB. Common column names from Naukri, LinkedIn and Indeed exports are recognised.
- **De-duplication:** by lower-cased email or by the phone number reduced to its digits (Indian numbers without the +91 or leading 0), both within the database and within one upload. Merges fill empty fields and add skills; they never overwrite existing values.
- **Extraction** is rule-based and local: nothing is sent to an external service. Skills are matched against the **skills list** (Candidates → Skills list), including aliases. Keep the list current for your roles.
- Files are validated (extension allow-list and file signature) and stored under `UPLOAD_DIR` with random names.

### 15.5 Screening scores

Scores are calculated locally with scikit-learn TF-IDF similarity plus rule checks:

| Component | Weight |
|---|---|
| Must-have skills covered | 40% |
| Resume text similarity to the job description (TF-IDF cosine; 0.35 or more counts as full marks) | 25% |
| Minimum experience met | 15% |
| Location (job city, or remote allowed) | 10% |
| Preferred skills covered | 10% |

Every score comes with plain-language reasons. Scores never move, shortlist or reject anyone: those actions always need a person. The weights are defined in `backend/app/services/recruitment/scoring.py`.

### 15.6 AI features and privacy

- With `LLM_PROVIDER=disabled`, or if the provider fails, job descriptions and emails fall back to built-in templates. No recruitment feature depends on AI.
- Prompts never include the candidate's name, email or phone. Emails are drafted with placeholders that HRMS fills in after the AI responds.
- AI output is always a draft that a person edits before saving or sending. The email log records whether each message started as an AI draft.

### 15.7 Offer letter template

1. Go to **Recruitment → Jobs** and select **Offer template**.
2. Edit the text. Words in braces are filled in for each candidate: `{candidate_name}`, `{candidate_first_name}`, `{designation}`, `{job_title}`, `{department}`, `{annual_ctc}`, `{joining_date}`, `{offer_expiry}`, `{location}`, `{company}`, `{hr_name}`, `{today}`.
3. Save. New offers start from this text; offers that already exist keep theirs.

PDFs are generated with `fpdf2`, with the company name and address from `.env`, and saved to the candidate's documents as `offer_letter` files. Have the wording checked by your legal adviser.

### 15.8 Candidate data (DPDP)

- Record the candidate's consent on their profile. Profiles without consent are flagged.
- **Delete candidate** erases the profile, applications, interviews, offers and stored files. Use it for erasure requests and to apply your retention period. Someone who became an employee is erased through the employee record ([7](#7-privacy-and-dpdp-act-2023)).
- All recruitment changes, document downloads and CSV exports are written to the audit log automatically.

### 15.9 Demo data, migrations and dependencies

- `python run.py` seeds demo recruitment data once (4 jobs, 24 candidates, 3 vendors, interviews, an offer in approval). Running it again does not duplicate anything.
- Tables: migration `0a2f57e09da8_recruitment_module`.
- Packages: `pypdf`, `python-docx`, `openpyxl`, `scikit-learn` and `fpdf2`. All install with pip on Windows.

---

## 16. Onboarding administration

Day-to-day use is in the [user guide](user-guide.md#12-onboarding).

### 16.1 Permissions

Every onboarding screen and endpoint checks the `onboarding` module permission (an automated test walks all endpoints). Defaults: HR has every action; managers have `view`; employees have none.

| Action | Allows |
|---|---|
| `view` | Tracker, joiner details (IDs masked), induction sessions. A joiner's assigned technical lead can also edit that joiner's technical checklist and result. |
| `create` | Add joiners, upload documents, schedule induction sessions, create the employee record (also needs `employees` → `create`; a login also needs `users` → `create`) |
| `update` | Edit details, verify or reject documents, checklists, project tagging, attendance, complete, cancel |
| `delete` | Delete induction sessions |
| `view_sensitive` | Reveal or edit Aadhaar, PAN and CTC. Every reveal is written to the audit log. |

### 16.2 Recruitment link

Moving a candidate to **Joined** creates the joiner record in the same transaction, through the recruitment `on_joined` hook (`backend/app/services/onboarding/workflow.py`). The hiring manager's employee record becomes the default reporting manager.

### 16.3 Employee code format

1. Go to **Settings → Employee codes** (Admin).
2. Set the **Prefix** (1–10 letters or digits), **Separator** (`-`, `/` or none), **Year** (`YYYY`, `YY` or none) and **Sequence digits** (3–6). The example shows the result, for instance `EMP-2026-0001`.
3. Select **Save format**. Existing codes don't change.

The next number is the highest one already used for that prefix and year, plus one, so it restarts each year. HR can still type a different code when the employee record is created; duplicates are refused.

### 16.4 Document verification and OCR (Tesseract)

- Text PDFs are read with `pypdf` and Word files with `python-docx`. Images and scanned PDFs need **Tesseract OCR**, which is optional.
- Names are compared with `rapidfuzz` (88% or more passes, 75–87% warns). Dates of birth are found in common formats, including "Year of Birth". Aadhaar numbers must pass the Verhoeff checksum. A PAN must look like `ABCDE1234F` with `P` as the 4th letter.
- Extracted text is stored encrypted. Check results store masked ID numbers only.

**Installing Tesseract on Windows (optional):**

1. Download the Windows installer from the UB Mannheim build: <https://github.com/UB-Mannheim/tesseract/wiki>.
2. Run it. The default folder is `C:\Program Files\Tesseract-OCR`. Tick extra languages (for example Hindi) if needed.
3. In `.env`, set `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` (and `OCR_LANGUAGES=eng+hin` for Hindi).
4. Restart `python run.py`. The Documents tab now says "OCR is on" instead of "OCR not available".

On Linux, install the package `tesseract-ocr` (and `tesseract-ocr-hin`); `TESSERACT_CMD` can stay blank.

Without Tesseract, everything else works: images are simply marked for manual checking. The same OCR reads bills in claims.

### 16.5 Data protection

- Aadhaar, PAN, CTC and extracted text are encrypted at rest with `FIELD_ENCRYPTION_KEYS`. They are masked in the API unless revealed by a user with `view_sensitive`.
- All changes are audit-logged automatically; document downloads and reveals are logged as events.

### 16.6 Demo data and migrations

`python run.py` seeds three demo joiners (one in documents, one at IT, one complete), two induction sessions, and a recruitment candidate (Pooja Shah) with an accepted offer, ready to be marked Joined. It runs once and never duplicates. Tables: migration `f280d44c947b_onboarding_module`.

Packages: `rapidfuzz`, `pytesseract` and `Pillow`. All install with pip on Windows. The Tesseract program itself is a separate, optional install.

---

## 17. Attendance, payroll and statutory compliance

### 17.1 Permissions and visibility

| Module / action | Allows | Default roles |
|---|---|---|
| `attendance_payroll` → `view` | Own attendance, leave, claims, payslips (managers: their reporting line's attendance, leave and claims) | Admin, HR, Manager, Employee |
| `attendance_payroll` → `create` | Apply for own leave, submit own claims | Admin, HR, Manager, Employee |
| `attendance_payroll` → `approve` | Approve overtime for the reporting line, see unusual patterns | Admin, HR, Manager |
| `attendance_payroll` → `update` | Process and correct attendance, roster, biometric import, leave types and holidays, payroll runs, everyone's payslips | Admin, HR |
| `compliance_exit` → `export` | Compliance files and statutory settings (read) | Admin, HR |
| `compliance_exit` → `update` | Add statutory setting versions, record challans | Admin, HR |

Managers never see team salaries: payslips are visible only to their owner and to HR. Leave, reimbursements and travel claims are approved through the **Approvals** engine (`leave_request`, `reimbursement`, `travel_claim`: reporting manager, then HR for claims). Unlocking a payroll run is Admin-only and recorded in the audit log with the reason.

### 17.2 Statutory rates (PF, ESIC, PT)

Rates are **never hardcoded**. They live in versioned rule sets with an **effective-from** date. Payroll uses the version in effect on the last day of the payroll month, and each run stores a snapshot of the rules it used.

To change a rate (for example a new PT slab notified by Gujarat from 1 April):

1. Go to **Compliance & Exit → Statutory settings** and open the tab (PF, ESIC, Professional Tax, Payroll rules, Claims & TA/DA).
2. Select **New version**. The editor starts from the latest version.
3. Set **Effective from** (the first day the new rate applies) and edit the numbers. Keep the keys as they are. Add a note with the notification reference.
4. Select **Save version**. The rules are checked before saving (rates 0–100%, the EPS rate not above the employer rate, PT at most ₹2,500 a year per slab, a default PT state with slabs).
5. Compute the next payroll and check one payslip by hand. Record the change in **Compliance & Exit → Labour law**.

Rules:
- You can't add a version effective in a month whose payroll is already locked. Unlock that month first (Admin) if a correction is really needed.
- Saving again for the same kind and date replaces that version.
- Old versions stay for audit and for recomputing past months.

What each rule set holds (defaults effective from 1 April 2024; **check them against current law before the first real payroll**):

| Kind | Keys |
|---|---|
| PF | `employee_rate` 12, `employer_rate` 12, `eps_rate` 8.33, `edli_rate` 0.5, `admin_rate` 0.5, `wage_ceiling` 15000, `restrict_to_ceiling` true, `wage_components` ["basic"] |
| ESIC | `employee_rate` 0.75, `employer_rate` 3.25, `wage_threshold` 21000 (eligibility on full-month fixed gross; contributions rounded up) |
| PT | `default_state` "Gujarat"; `states` → slabs `{above, amount, february_amount?}`. Gujarat: above ₹12,000 → ₹200. Maharashtra (₹300 in February) and Karnataka included. An employee's state comes from Device IDs (PT state), else the site's state, else the default. |
| Payroll | `ot_multiplier` 2, `ot_month_hours` 208, `ot_components` ["basic"], `min_ot_minutes` 60, `fallback_split` (used when an employee has only an annual CTC) |
| Claims | `reimbursement_limits` per category per month, `max_bill_age_days`, `travel` (DA per day and lodging per night by city tier A/B/C, km rates, same-day DA %, fare caps by mode) |

### 17.3 How pay is calculated

- **Pay:** each component × paid days ÷ days in month. LOP = absent days + 0.5 × half days + unpaid leave days. An employee with no attendance in the month is paid in full (noted on the payslip). Joining and exit dates pro-rate the month.
- **Overtime:** approved hours × (sum of `ot_components` ÷ `ot_month_hours`) × `ot_multiplier`.
- **PF:** on earned PF wages; EPS always on wages up to the ceiling; employer EPF = employer total − EPS. **ESIC:** on gross excluding reimbursements, only if the full-month fixed gross ≤ threshold. **PT:** state slab on gross.
- **Statutory files** on lock: ECR 2.0 text (`UAN#~#Name#~#Gross#~#EPF#~#EPS#~#EDLI#~#EE#~#EPS#~#ER#~#NCP#~#Refund`), ESIC monthly contribution .xlsx, PT register, salary register (.xlsx and .pdf). Employees without a UAN or ESIC number are left out and listed as warnings. Fill these in **Biometric → Device IDs**.
- TDS (income tax) is not calculated.

### 17.4 Leave policies

**Leave types:** **Attendance & Payroll → Leave → Leave types**: **New leave type**, or **Edit** next to a type.

| Field | Meaning |
|---|---|
| Name, Code | As shown to employees and in reports |
| Days per year | The yearly quota |
| Accrual | **Yearly**: the full quota on 1 January. **Monthly**: one twelfth for each month that has started |
| Carry forward up to | The most that can be carried into the next year (0 = nothing) |
| Paid leave | Unpaid types (such as Leave without pay) have no balance and reduce pay |
| Half days allowed | Employees may apply for half a day |
| Active | Only active types can be applied for |

Default types: Casual leave (8 days, yearly), Sick leave (8 days, yearly), Earned leave (18 days, monthly, carry forward up to 30, no half days), Leave without pay. A change to the quota or accrual applies to everyone's balance of the current year at once.

**How it is counted**

- Working days only: weekly offs of the person's shift and holidays are not counted.
- Balance = carried forward + accrued + adjustments − used − pending. Requests above the balance are refused; the rest can be taken as Leave without pay.
- Requests that run over the year end must be made separately for each year.
- Approval: the `leave_request` workflow ([section 5](#5-approval-workflows)).

**Year end:** carried-forward days are not added by themselves. Set them once the year has closed, per person and leave type: **Attendance & Payroll → Leave → Balances**, choose the person and the new year, then **Adjust**. Or with the API ([4.4](#44-calling-the-api), as HR or Admin):

`POST /leave/balances/adjust` with `{"employee_id": 12, "leave_type_id": 3, "year": 2027, "opening": 10}`

`opening` can't be above the carry-forward limit. Use `"adjusted": 2` (or `-2`) for a correction during the year. Both are audit-logged.

**Holidays:** **Leave → Holidays**, enter the date and name and select **Add**. Add them before the year starts: attendance already processed for that day is not changed until you process it again.

### 17.5 Shifts

**Attendance & Payroll → Roster.** A shift sets the start and end, the grace minutes before a person counts as late, the minutes below which a day counts as half, and the weekly offs. People without an assignment use the default shift.

**Night shifts:** a shift can end after midnight, for example 22:00 to 06:00. Punches belong to a day's shift, not to the calendar day: the 06:02 punch after that night belongs to the night before. Between two shifts the cut-off is two thirds of the way from the end of one shift to the start of the next, because people stay late more often than they come early. So the 00:40 punch of someone on the 09:30 to 18:30 shift who stayed late also belongs to the day before. Lateness, early exit, hours and overtime are counted from the shift's start and end. A correction with **Daily → Correct** can also cross midnight: an out time earlier than the in time means the next morning.

### 17.6 Attendance devices and ZKTeco

- **Import (no device needed):** CSV or .xlsx with one punch per row. The import screen suggests the column mapping (employee code or device ID; a date-time column, or separate date and time columns) and processes attendance for the imported dates.
- **Anomalies:** scikit-learn Isolation Forest on each employee's monthly arrival time (measured from the start of their shift, so night and day shifts compare fairly), its spread, late, absence and missing-punch rates and hours worked. It needs at least 8 employees with 5+ working days.

**ZKTeco device (optional):**

1. Connect the device to the network with a fixed IP address that the HRMS server can reach (port 4370).
2. In `.env`, set `ZK_DEVICE_IP=192.168.1.201` (your device), `ZK_DEVICE_PORT=4370` and `ZK_DEVICE_PASSWORD=0` (the device's communication key).
3. Restart HRMS. **Biometric** now offers **Pull from device**.
4. In **Biometric → Device IDs**, enter each person's **device user ID**, exactly as enrolled on the device.
5. Select **Pull from device**. The last 45 days are read; punches that are already stored are skipped. Unknown device IDs are listed.

It uses the `pyzk` package, which is installed with the requirements. If the device can't be reached, the screen says so and nothing is changed: import a file instead.

### 17.7 Records

Every payroll run, payslip PDF, statutory file and challan is kept. Locked runs can't change. File downloads are audit-logged. Demo data (`python run.py`) includes three months of attendance and payroll (two locked, the latest as a draft), leave, overtime and claims, plus three low-wage employees at the Ahmedabad plant so ESIC applies.

---

## 18. Workforce planning, employee relations and strategic

### 18.1 Permissions

| Permission | Allows | Default roles |
|---|---|---|
| `workforce_planning` → `view` | Headcount, sites, skills matrix, gaps, movements, bench, training (managers: their reporting line only) | Admin, HR, Manager |
| `workforce_planning` → `create` | Assess skills and nominate for training, for their scope | Admin, HR, Manager |
| `workforce_planning` → `update` | Headcount plans, skill requirements, movements, billability, trainings, attendance and scores | Admin, HR |
| `employee_relations` → `view` | Surveys, own grievances, own appraisal, feedback, events | Everyone |
| `employee_relations` → `create` | Answer surveys, raise grievances, give feedback, self review; managers also review their team, propose increments and open cases | Everyone |
| `employee_relations` → `update` | Build surveys and see results, triage grievances, cycles, KPIs, events, all cases | Admin, HR |

Cases and the retention/conflict registers are limited to HR, Admin and managers (anyone with a reporting line); managers see only those they own or opened. Strategic stakeholders, plans and decisions use `workforce_planning`; retention strategy and conflict management use `employee_relations`.

### 18.2 Increment approval

The `increment_approval` workflow runs the employee's manager → Admin. When approved, the employee's salary structure is scaled to the new CTC (PF employer capped at ₹1,800; a CTC-only structure is split 40% basic / 20% HRA / 35% special / 5% other). The change is applied as soon as the final approval is given; the effective date is recorded but does not delay it. It is audit-logged. Rejecting or withdrawing leaves salary unchanged.

### 18.3 Ratings

Final score = KPI score × KPI weight + competency average × competency weight. Each KPI score is the manager's score, or a blend with the self score if `self_share` is above 0, weighted by the KPI's weight. The score is mapped to the highest band whose minimum it reaches; the band gives the suggested increment %. Defaults: Outstanding ≥ 4.5 (+15%), Exceeds ≥ 3.75 (+10%), Meets ≥ 3.0 (+6%), Needs improvement ≥ 2.0 (+2%), Unsatisfactory (0%). Weights and bands are locked once a cycle is launched.

### 18.4 Sentiment and grievance classification

- **Survey comments:** `vaderSentiment` compound score (≥ 0.05 positive, ≤ -0.05 negative). Topics are frequent keywords (2+ mentions) with their average sentiment.
- **Grievances:** scikit-learn TF-IDF + Logistic Regression trained on labelled examples (52 seeded with the reference data). Every HR override is saved as a new example and the model retrains on the next request. If the model is less than 35% confident, or keyword rules detect harassment, safety or discrimination, the keyword rules decide. Urgent words (for example "gas leak", "threat") always give high priority.
- **Anonymity:** anonymous survey responses and grievances store only an HMAC key derived from `JWT_SECRET_KEY`, never the person. Changing that key breaks the link between anonymous reporters and their grievances: they can no longer follow them, and could answer an open anonymous survey a second time.

---

## 19. Exit management

### 19.1 Permissions

| Permission | Allows | Default roles |
|---|---|---|
| `compliance_exit` → `view` | Resign, own exit, assigned clearances and handovers (managers: their reporting line's exits) | Everyone |
| `compliance_exit` → `approve` | Manager clearance and knowledge transfer for the reporting line | Admin, HR, Manager |
| `compliance_exit` → `export` | Contractor documents, labour law updates, exit policy (read) | Admin, HR |
| `compliance_exit` → `update` | Last day, clearances, settlement, letters, contractors, labour law, exit policy | Admin, HR |
| `compliance_exit` → `delete` | Delete contractor documents | Admin, HR |

Fixed rules that the permission matrix can't change: exit interview answers are read only by the HR and Admin roles; settlement amounts and recoveries are seen by HR and Admin, and by the employee once approved; nobody can manage, clear or submit their own exit. Interview answers and amounts are masked in the audit log.

### 19.2 Workflows

| Workflow | Chain | When approved | When rejected or withdrawn |
|---|---|---|---|
| `resignation` | Manager → skip-level manager → HR | Status **notice**, exit date set, clearance opened | The exit closes; the employee stays active |
| `fnf_settlement` | Employee's manager → Admin | Status **exited**; approved claims marked paid | The settlement returns to draft |

Marking an employee as exited does not disable their login: do that in Settings → Users (it is on the IT clearance list).

### 19.3 Exit policy

**Settings → Exit policy:**

| Setting | Default | Notes |
|---|---|---|
| Notice | 60 days | Calendar days from the day after resignation. Probation (first 6 months): 15 days. Can differ per designation. |
| Notice recovery | monthly gross ÷ 30 × days short | Resignations only; HR can waive it |
| Gratuity | wages × 15 ÷ 26 × years | 5 years minimum (waivable per exit), a part-year above 6 months counts as a year, maximum ₹20,00,000, wages = Basic |
| Wages at least (% of gross) | 0 | Set this if your definition of wages needs a minimum share of gross |
| Leave encashment | Earned leave, up to 45 days, Basic ÷ 30 | A negative balance is recovered |

Check these values against current law before using them. TDS is not calculated. A wrong value is named in the message when you save.

### 19.4 How pending salary is worked out

Every month after the employee's last payslip in a locked run, up to the last working day. If there is no locked payslip at all, only the final month is included. Draft and reviewed runs are not treated as paid. Payroll holds those months (`held_for_fnf` on the payslip, `held` in the run totals), does not email held payslips, and refuses to lock a run computed before the exit changed.

### 19.5 Relieving and experience letter templates

1. Go to **Settings → Exit policy** and find the letter templates.
2. Edit the text. These words are filled in: `{employee_name}`, `{employee_first_name}`, `{employee_code}`, `{designation}`, `{department}`, `{joining_date}`, `{last_working_day}`, `{resignation_date}`, `{service_period}`, `{company}`, `{hr_name}`, `{today}`.
3. Select **Save relieving letter** or **Save experience letter**.

HR sees the filled-in text on the exit's **Letters** tab and can still change it before selecting **Create PDF**. The PDF is saved as a document (`relieving_letter`, `experience_letter`); creating it again replaces it.

### 19.6 Contractor alerts and erasure

Contractor expiry is checked when the app starts, every 24 hours, and whenever a document is added, once per document and expiry date (`POST /exit/contractors/check-expiry` runs it now).

Erasing a person's data (DPDP) clears the resignation reason, interview free text, letters and handover files; the reason codes and tenure stay for attrition analysis.

---

## 20. Analytics and predictions

### 20.1 Permissions

| Permission | Allows | Default roles |
|---|---|---|
| `analytics` → `view` | Dashboard, forecast, utilization, turnaround (managers: their reporting line) | Admin, HR, Manager |
| `analytics` → `update` | Retrain models, thresholds, turnaround targets, model history | Admin, HR |
| `analytics` → `export` | Excel and PDF | Admin, HR |
| `employees` → `view_sensitive` | Needed in addition for **Costs**, because they reveal salaries | Admin, HR |

Fixed rules that the permission matrix can't change: attrition risk (screen, details, exports, dashboard card) is for the **HR and Admin roles only**; grievance turnaround is shown only to people who see everyone.

### 20.2 How the predictions work

**Attrition risk: XGBoost.** The training data has one row per employee and month-end. Each row holds what was known on that day, and whether the person resigned in the following 6 months.

| Used | Source |
|---|---|
| Time with the company, time in the role, promotions and role changes | Employee record; designation changes are kept as history from now on |
| Pay level, pay compared with the same role, time since and size of the last increase | Payslips, approved increments |
| Latest rating and its change | Completed appraisals, from the day the manager submitted them |
| Absence, overtime, late arrivals, leave | Payslips, attendance, approved leave |
| Engagement score | Own answers in named surveys; otherwise the average of the department (at least 3 answers) |
| Time on the bench, trainings | Billability, training attendance |

- Gender, age, religion, marital status and similar data are never used.
- Terminations, retirements, ends of contract and deaths are not counted as resignations.
- Factors recorded for less than 30% of the rows are left out (listed in the version details).
- Factors with a clear meaning can only push the score one way. For example, a better rating never raises the risk.
- **Accuracy (AUC)** comes from 5-fold cross-validation grouped by employee, so nobody is in both the training and the test part. 0.5 is guessing and 1 is perfect. Below 0.6 the screen warns that the model is weak.
- **Reasons** are XGBoost's own feature contributions (`pred_contribs`). They show how the model weighed each fact. They do not prove a cause.

**Headcount and hiring: Holt-Winters (statsmodels).** It uses complete months since the first recorded exit or payroll month, at most 36. It chooses between a level, a damped trend, a linear trend and (from 36 months) a 12-month season: the method with the smallest error on the last months, which are held back for this test. Accuracy = 1 − average error of that test. One model is kept for the company, each department and each site; other filter combinations and managers' teams are calculated when they are opened. Expected exits are the smoothed monthly exits, or the people already serving notice if that is more.

**Payroll anomalies: Isolation Forest.** It compares every payslip with the employee's own last six months (pay per day, overtime, reimbursements, loss of pay, deductions), and every department with its own months. A row is listed when the forest marks it as unusual and a measurable difference explains it; extreme differences are always listed. Accuracy = the share of deliberately wrong test payslips that are found.

### 20.3 Minimum data ("Not enough data")

| Model | Default minimum |
|---|---|
| Attrition | 300 employee-months and 15 resignations |
| Forecast | 18 complete months |
| Payroll anomalies | 150 payslips in reviewed or locked runs, and 6 payroll months |

Change them in **Settings → Analytics**. Lower minimums give less reliable results.

### 20.4 Retraining the models

- **Automatic:** when the app starts, and then once a day, any model that is missing, unreadable or older than 30 days (Settings → Analytics) is trained in the background. Attrition scores are refreshed once a day.
- **By hand:**
  1. Go to **Analytics → Models**.
  2. Select **Retrain** on one model, or **Retrain all**. Leave the page open until the result appears.
  3. Check the new version's accuracy and the rows used.

  The API call is `POST /analytics/models/train` with `{"kind": "all"}`.
- **When:** after a large import, a reorganisation, a change of the prediction horizon, or a restore.
- If a training fails, the earlier version and its scores stay in use. Only one training runs at a time.
- Versions are kept in the table `an_models` (version, date, rows used, accuracy, details). The files are in `backend/storage/models` (`MODEL_DIR`, joblib); the last 5 per model are kept.
- A file is loaded only if its SHA-256 matches the database, because loading a joblib file runs code. Keep that folder writable only for the app. Models need no backup: they can be trained again from the database.

### 20.5 Definitions

| Figure | Definition |
|---|---|
| Headcount | Employees on the rolls on that day. People serving notice count until their settlement is approved |
| Attrition | Exits ÷ average headcount, scaled to a year |
| Utilization | Billable days ÷ (billable + bench days), calendar days. Bench time without a project counts for the employee's project on that day |
| Cost | Gross pay + reimbursements + employer PF, EDLI, admin charges and ESIC of reviewed and locked runs. Approved settlements add gratuity, leave encashment, claims and HR lines in the month of the last working day, once that month's payroll is final |
| Departments and sites | The current ones. Projects follow the movement history |
| Turnaround | Calendar days between two timestamps. Finished cases count in the month they ended |

### 20.6 Utilization alerts

Thresholds are in Settings → Analytics: low utilization (70%), drop (10 points against the previous three months), bench time (30 days). Departments are checked for the last complete month. HR and Admin are notified once per alert and month.

### 20.7 Privacy and responsible use

- A risk score is personal data. Each employee has one current score; it is not written to the audit log. Opening the details of one person and every export are logged.
- A score disappears at once when the person resigns, refuses the `analytics` consent (the score is deleted) or is erased (DPDP). People who refused are also left out of the training data.
- The consent text names attrition risk estimates ([7](#7-privacy-and-dpdp-act-2023)). Have it and your privacy notice checked by your legal adviser before you use attrition risk on real employees.
- Named surveys feed the engagement score, so tell employees before they answer. Anonymous surveys are only used as group averages and can't be traced back.
- Don't take automated decisions from a score.

### 20.8 Demo data, migrations and packages

- `python run.py` adds two years of demo history once (former employees and exits, 21 payroll months, utilization, ratings, engagement, hiring, approvals, grievances). Imported payroll months have no payslip PDFs or statutory files. The accuracy on demo data says nothing about your own data.
- Tables: migration `fbee5b5056aa_analytics` (`an_models`, `an_attrition_scores`, `an_alerts`, `wf_role_changes`).
- Packages: `pandas`, `scikit-learn`, `xgboost`, `statsmodels`, `joblib`. All install with pip on Windows (about 500 MB with their dependencies).
