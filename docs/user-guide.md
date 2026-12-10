# HR Management System User Guide

This guide is for employees, managers and HR staff. It explains every module step by step.

Each section says who it is for. Admins can do everything HR can do; system administration is in the [Admin Guide](admin-guide.md). Your administrator can change what a role may do, so a button named here may be missing for you.

## Contents

- [Find your task](#find-your-task): [employee](#i-am-an-employee), [manager](#i-am-a-manager), [HR](#i-work-in-hr)

1. [Signing in](#1-signing-in)
2. [What each role can see and do](#2-what-each-role-can-see-and-do)
3. [Getting around](#3-getting-around)
4. [Employees](#4-employees)
5. [Approvals](#5-approvals)
6. [Notifications](#6-notifications)
7. [Documents](#7-documents)
8. [Your privacy (DPDP)](#8-your-privacy-dpdp)
9. [Settings](#9-settings)
10. [Troubleshooting](#10-troubleshooting)
11. [Recruitment](#11-recruitment)
12. [Onboarding](#12-onboarding)
13. [Attendance, leave, claims and payslips](#13-attendance-leave-claims-and-payslips)
14. [Payroll and compliance (HR)](#14-payroll-and-compliance-hr)
15. [Workforce planning](#15-workforce-planning)
16. [Employee relations](#16-employee-relations)
17. [Strategic](#17-strategic)
18. [Leaving the company](#18-leaving-the-company)
19. [Analytics](#19-analytics)

---

## Find your task

### I am an employee

| I want to | Go to | Steps |
|---|---|---|
| Reset my password | Sign-in page → **Forgot password?** | [1.2](#12-forgot-your-password) |
| See my own record | Your name (top right) → **My profile** | [4.1](#41-your-own-profile-everyone) |
| Upload a document, download a letter | My profile → **Documents** | [7](#7-documents) |
| See my attendance | Attendance & Payroll → **My calendar** | [13.1](#131-your-attendance-everyone) |
| Apply for leave | Attendance & Payroll → Leave | [13.2](#132-leave-everyone) |
| Claim a bill or a trip | Attendance & Payroll → Claims | [13.3](#133-claims-everyone) |
| Download my payslip | Attendance & Payroll → Payslips | [13.4](#134-payslips-everyone) |
| Answer a survey | Employee Relations | [16.1](#161-surveys) |
| Raise a grievance, also anonymously | Employee Relations → Grievances | [16.2](#162-grievances) |
| Fill in my appraisal | Employee Relations → Appraisals | [16.3](#163-appraisals) |
| Give feedback, join an event | Employee Relations → Feedback & events | [16.4](#164-feedback-and-events) |
| Control how my data is used | My profile → **Privacy** | [8](#8-your-privacy-dpdp) |
| Resign | Exit → **Resign** | [18.1](#181-resigning-everyone) |

### I am a manager

You can do everything an employee can, and:

| I want to | Go to | Steps |
|---|---|---|
| Approve leave, claims, offers, resignations | Approvals → **Waiting for me** | [5.2](#52-approve-or-reject) |
| See who is in, late or away | Attendance & Payroll → **Daily**; Leave → **Team calendar** | [13.5](#135-for-managers) |
| Approve overtime | Attendance & Payroll → **Overtime** | [13.5](#135-for-managers) |
| Ask for a new position | Recruitment → Jobs → **New requisition** | [11.1](#111-raise-a-job-requisition) |
| Interview a candidate and give feedback | Recruitment → the job or candidate | [11.7](#117-give-interview-feedback) |
| Check a joiner's technical skills | Onboarding → the joiner → **Verification** | [12.2](#122-verification-and-technical-validation) |
| Assess skills, nominate for training | Workforce Planning | [15](#15-workforce-planning) |
| Review my team's appraisals, propose increments | Employee Relations → Appraisals | [16.3](#163-appraisals) |
| Track an issue, conflict or retention case | Employee Relations → Cases | [16.5](#165-cases-hr-and-managers) |
| Clear someone who is leaving | Exit → **My clearances** | [18.2](#182-for-managers) |
| See my team's figures | Analytics | [19](#19-analytics) |

### I work in HR

| I want to | Go to | Steps |
|---|---|---|
| Add or change an employee | Employees | [4.3](#43-add-or-change-an-employee-hr) |
| Hire someone, from requisition to joining | Recruitment | [11](#11-recruitment) |
| Onboard a joiner | Onboarding | [12](#12-onboarding) |
| Import punches, correct attendance | Attendance & Payroll → Biometric, **Daily** | [14.1](#141-biometric-data), [14.3](#143-process-and-correct-attendance) |
| Run the monthly payroll | Attendance & Payroll → Payroll runs | [14.5](#145-run-the-monthly-payroll) |
| Download PF, ESIC and PT files, record challans | Compliance & Exit → Compliance files | [14.6](#146-statutory-files-and-challans) |
| Plan headcount, record transfers, schedule training | Workforce Planning | [15](#15-workforce-planning) |
| Run a survey, handle grievances, run an appraisal cycle | Employee Relations | [16](#16-employee-relations) |
| Handle an exit and the final settlement | Compliance & Exit → Exits | [18.4](#184-for-hr-an-exit-from-start-to-finish) |
| Track contractor documents and law changes | Compliance & Exit → Contractors, Labour law | [18.5](#185-for-hr-contractors-and-labour-law) |
| Answer a data request | Privacy (DPDP) | [8.2](#82-data-requests-hr) |
| See who may leave, forecasts and costs | Analytics | [19](#19-analytics) |
| Create a login, unlock an account | Settings → Users | [9](#9-settings) |

---

## 1. Signing in

### 1.1 Sign in and out

1. Open the address your company gave you.
2. Enter your work **email** and **password**, then select **Sign in**.
3. To sign out, open the menu with your name (top right) and select **Sign out**. You are also signed out when your session expires, and when the app is restarted on a computer that uses `python run.py`.

### 1.2 Forgot your password?

1. On the sign-in page, select **Forgot password?**
2. Enter your email and select **Send reset link**.
3. Open the email and follow the link within **30 minutes**.
4. Choose a new password with at least 10 characters, an uppercase letter, a lowercase letter, a number and a special character.

For security, the message is the same whether or not the email has an account.

### 1.3 Account locked

After **5 failed attempts**, your account is locked for **15 minutes**. Wait, reset your password, or ask HR or an Admin to unlock it.

---

## 2. What each role can see and do

| | Employee | Manager | HR | Admin |
|---|---|---|---|---|
| Employee records | Own | Own + whole team (all levels) | Everyone | Everyone |
| Add / change employees | – | – | ✓ | ✓ |
| Aadhaar, PAN, bank, salary of others | – | – | ✓ after **Reveal** | ✓ after **Reveal** |
| Documents | Own | Own | Everyone | Everyone |
| Attendance | Own | Own + team | Everyone | Everyone |
| Leave and claims: apply | ✓ | ✓ | ✓ | ✓ |
| Payslips | Own | Own | Everyone | Everyone |
| Payroll, roster, biometric, statutory files | – | – | ✓ | ✓ |
| Recruitment | – | Requisitions, candidates (contact hidden), interviews | ✓ | ✓ |
| Onboarding | – | View; technical checklist if you are the lead | ✓ | ✓ |
| Workforce planning | – | Own team | Everyone | Everyone |
| Surveys, grievances, feedback | ✓ | ✓ | Also build, triage and see results | ✓ |
| Appraisals | Own | Own + review the team | Everyone | Everyone |
| Cases and people registers | – | The ones they own or opened | ✓ | ✓ |
| Exits | Own | Own + team, no amounts | Everyone | Everyone |
| Exit interview answers, attrition risk | – | – | ✓ | ✓ |
| Analytics | – | Own team, no costs | Everyone | Everyone |
| Approve requests | – | When assigned | When assigned | ✓ |
| Audit log | – | – | ✓ | ✓ |
| Users | – | – | ✓ except Admin and HR accounts | ✓ |
| Role permissions | – | – | – | ✓ |

A record you are not allowed to see looks as if it does not exist.

---

## 3. Getting around

- **Sidebar (left):** the main menu. On a phone or tablet, open it with the ☰ button. On a desktop, select **Collapse** to shrink it to icons.
- **Top bar:** the **search** box, the **theme** button (light, dark or system), the 🔔 **notifications** with the unread count, and **your name** (profile, settings, sign out).
- **Quick search:** press **Ctrl + K** (or **/**), or select the search box at the top. Type a few letters to jump to a page or a person, or to run an action such as switching to dark mode. Use the arrow keys and **Enter**, or select a result.
- **Dashboard:** the welcome banner shows today's date and time and shortcuts to your most used pages. Below it: headcount, joiners, people on notice, requests waiting for you, and charts. Managers, HR and Admin also see **Key analytics**. Select a number card to open the list behind it.
- **Profile pictures:** everyone has a drawn picture, made from their name, until they add a photo ([4.1](#41-your-own-profile-everyone)).
- **Photos:** a bright office with trees is the background of the whole app (in dark mode, a sunlit office), and each part of the app has its own photo at the top of its pages. If you turn on *high contrast* or *increase contrast* in Windows or on your phone, the background becomes plain.

**Lists**

- Long lists show one page at a time. Use the arrows under the list, or choose how many rows to show.
- Type in the **search box** to find a name, code or email. Several words narrow the result.
- Select a **column heading** to sort. Select it again to reverse the order.

**Choosing people in a form**

When there are many people, a search box appears above the list. Type part of the name or code: the first match is chosen for you, and you can pick another. People you have ticked stay ticked while you search for more.

**Saving**

- Required fields are marked \*. If something is wrong, a message under the field says what to correct, and nothing is saved until you do.
- A message at the corner of the screen confirms what was saved.

**Keyboard and accessibility**

- **Tab** moves between items, **Enter** opens them, **Esc** closes a dialog, arrow keys move between tabs. **Ctrl + K** opens quick search.
- The first **Tab** on each page offers **Skip to content**.
- Every chart has **Show data**, which lists its numbers in a table.
- If your device is set to **Reduce motion**, animations are switched off.

---

## 4. Employees

### 4.1 Your own profile (everyone)

1. Open the menu with your name and select **My profile**.
2. **Overview** shows your contact and employment details. ID, bank and salary details are masked, for example `XXXX XXXX 1234`.
3. **Documents** holds your files ([section 7](#7-documents)). **Privacy** holds your consents and data requests ([section 8](#8-your-privacy-dpdp)).

If something is wrong, ask HR to change it.

**Your photo**

1. On your profile, select **Upload photo** (or the camera on your picture).
2. Choose a JPG, PNG or WebP picture of up to 5 MB. It is cut to a square, so a picture with your face in the middle works best.
3. Your photo now appears on your profile, in the top bar, in lists and in quick search.

**Change photo** replaces it. **Remove photo** deletes it, and your drawn picture comes back. HR can change or remove anyone's photo. Managers can't change their team's photos.

### 4.2 Find someone (managers and HR)

1. Open **Employees**. Managers see their whole team, HR sees everyone.
2. Search by name, code or email, or filter by status and department.
3. Select a row to open the profile. Managers see the Overview only.

### 4.3 Add or change an employee (HR)

1. Select **Add employee**, or **Edit** on a profile.
2. Fill in the required fields. Choose the department, designation, site, project and reporting manager.
3. Enter Aadhaar, PAN, bank details and the annual CTC if you have them. When you edit, leave these fields blank to keep the current values.
4. Select **Create employee** or **Save changes**.

New hires normally come from [Onboarding](#12-onboarding), which fills this in for you. To record that someone is leaving, use [Exits](#184-for-hr-an-exit-from-start-to-finish) so that clearance and settlement are not missed.

### 4.4 See masked details (HR)

1. Open the profile and select **Reveal**.
2. The Aadhaar, PAN, bank and salary details are shown until you leave the page.

Every reveal is recorded in the audit log with your name and the time.

---

## 5. Approvals

Leave, claims, requisitions, offers, increments, resignations and settlements go through an approval chain, for example *Reporting manager → HR*. You start them in their own module; the approvers decide in **Approvals**.

### 5.1 Raise another request (everyone)

1. Go to **Approvals** and select **New request**.
2. Choose the **request type**, add a **title** and the details.
3. Select **Submit**. The first approver is notified.

Follow it under **My requests**. While it is pending, open it and select **Withdraw request** to cancel it. For leave, use [Apply for leave](#132-leave-everyone) instead: a free-form request does not change your balance.

### 5.2 Approve or reject

1. Open **Approvals → Waiting for me**. The badge in the menu shows how many are waiting.
2. Select a request. You see its details and the whole chain.
3. Add a comment if you wish, then select **Approve** or **Reject**. Rejecting needs a comment.

You can't approve your own request. The requester is notified of the final decision.

---

## 6. Notifications

1. The 🔔 bell shows your unread count and the latest notifications. Select one to open the page it is about.
2. **Notifications** in the menu lists all of them. Tick **Unread only** to see the new ones, or select **Mark all read**.

Important notifications are also emailed, if your company uses email.

---

## 7. Documents

**Everyone:** your own documents are on **My profile → Documents**. **HR:** the documents of every employee are on the employee's profile. Managers do not see the documents of their team.

**Upload**

1. Choose a **category** (ID proof, offer letter, payslip and so on).
2. Drag a file onto the box, or select it to browse. Allowed: PDF, PNG, JPG, DOC/DOCX, XLS/XLSX, CSV and TXT, up to 10 MB. Files with macros are refused.
3. Select **Upload**.

**Download or delete:** use ⬇ to download. People with permission can delete with 🗑. Uploads, downloads and deletions are recorded.

Payslips, offer letters and exit letters are saved here automatically.

---

## 8. Your privacy (DPDP)

### 8.1 Your data (everyone)

Open **My profile → Privacy**:

- **Consent:** switch each purpose on or off, for example *background verification*, *HR announcements by email* or *workforce analytics*. Each change is recorded with its date. If you refuse *analytics*, your attrition estimate is deleted and no new one is made.
- **Download data (JSON):** a copy of what every module holds about you. It lists what is left out and why.
- **Request erasure:** ask HR to erase your personal data. While you are employed, HR can erase it only if you have no payroll records; otherwise it is done after your exit. Some records (code, dates, statutory payroll) must be kept by law.

### 8.2 Data requests (HR)

1. Open **Privacy (DPDP)** in the menu. Pending requests are listed first.
2. Select a request and check who raised it.
3. For a copy of the data, select **Download data export** and give it to the person.
4. Write a **Resolution note** and select **Mark completed**, **Erase personal data** or **Reject**.

Erasing cannot be undone. The [Admin Guide](admin-guide.md#7-privacy-and-dpdp-act-2023) lists what is removed and what is kept.

---

## 9. Settings

**Everyone**

- **Appearance:** choose **Light**, **Dark** or **System**. The choice follows you to your other devices.
- **Security:** change your password. This signs you out everywhere.

**HR** also sees:

- **Users:** **Add user** (name, email, role, temporary password), **Deactivate** or **Activate** a login, and **Unlock** a locked account. Only an Admin can change Admin and HR accounts.
- **Audit log:** who changed what and when. Filter by record type and action.
- **Employee codes** (view), **Exit policy** and **Analytics**: see the [Admin Guide](admin-guide.md).

---

## 10. Troubleshooting

| Problem | What to do |
|---|---|
| "Incorrect email or password" | Check for typos and Caps Lock, or reset your password. |
| "Account locked" | Wait 15 minutes, reset your password, or contact HR. |
| "This account is disabled" | HR or an Admin has closed the login. Contact HR. |
| "Your session has expired" | Sign in again. Sessions end after a period of inactivity. |
| A menu item or button is missing | Your role doesn't include it. Ask your administrator. |
| "Access denied" | You opened a page that your role doesn't include. |
| "Something went wrong" with a **Reference** | Try again. If it persists, send the reference to support: it finds the exact error. |
| "This part of the page could not be shown" | Reload the page. The details were sent to the administrator's log. |
| "Too many requests" | Wait a minute and try again. |
| "Cannot reach the server" | Check your internet connection and try again. |
| The screens look old after an update | Open pages update themselves when you go to another page. If they still look old, reload the page (**F5**). |
| "HR Management System could not start" | Press **Reload**. If the message comes back, check that the server is running, or tell your administrator. |

---

## 11. Recruitment

**For HR and managers.** Open **Recruitment**. The links at the top take you to **Jobs**, **Candidates**, **Pipeline** and **Vendors**.

| Role | Access |
|---|---|
| HR | Everything: jobs, candidates, interviews, offers, vendors and exports |
| Manager | View jobs and candidates, raise requisitions, add candidates, schedule interviews, give feedback, and approve offers for their own jobs. Contact details and salaries are hidden. |

> AI helps with drafts and scores, but **people make every decision**. Shortlisting, rejecting, offering and marking someone as joined always need a click from a person. Each one is recorded with who did it and when.

### 11.1 Raise a job requisition

1. Go to **Recruitment → Jobs** and select **New requisition**.
2. Enter the role title, department, hiring manager, location, openings, experience range and annual budget.
3. Add **must-have skills** and **preferred skills**: type a skill and press **Enter** (or a comma). Must-have skills drive the candidate scores.
4. Select **Draft job description**. The draft comes from the AI service if your company has one, and from a built-in template otherwise. With an AI that runs on your own computer this can take a few minutes. **Read and edit it.** You can first add notes for the draft, for example "travel to sites twice a month".
5. Select **Create requisition**. It is saved as a **Draft**.
6. On the job page, select **Submit for approval**. The approvers (by default HR, then an Admin) are notified. The job opens for candidates when it is approved.

While it waits for approval, you can select **Withdraw request** to edit it again. If it is not approved, read the comment, edit the job and submit it again. Open jobs can be **put on hold**, **closed** and **reopened**.

### 11.2 Add candidates

On **Recruitment → Candidates**:

- **Upload resumes:** choose up to 25 PDF or Word (.docx) files. The name, email, phone, skills, experience and education are read from each one. You can add the candidates straight to a job and record the vendor who sent them.
- **Import from portal:** upload a CSV or Excel export from Naukri, LinkedIn, Indeed or a similar portal. Common columns are recognised.
- **Add candidate:** type the details in by hand. Tick the consent box when the candidate has agreed to you storing their data.

Duplicates are found by **email or phone** and merged: empty fields are filled in and new skills are added, but nothing already entered is overwritten. A summary shows what was created, merged or could not be read, and why.

**Search** by name, skill or text, and filter by skill, minimum experience, city, source and vendor. **Export CSV** downloads the list (HR).

**Skills list (HR):** resume reading looks for these skills and their other spellings ("reactjs", "react.js"). To apply a new skill to a stored resume, open the candidate's **Profile** tab and select **Re-scan skills**.

### 11.3 Screen and rank applicants

Open a job and stay on the **Applicants** tab.

1. Read each applicant's **match %** and **Why this score**, for example "Has 3 of 4 must-have skills (missing: Docker)".
2. HR: select **Screen & rank** to score everyone again, for example after you edit the job description.
3. **Find candidates** searches all candidates who aren't in this job yet, best match first. Tick people and select **Add selected to job** (HR).

Scores are guidance. A low score never rejects anyone.

### 11.4 Compare candidates

On the **Applicants** tab, tick 2 to 4 people and select **Compare selected**. You see match score, experience, skills, expected salary against the budget, notice period, location and interview feedback side by side. The strongest value in each row is highlighted. Salaries are visible to HR only.

### 11.5 Move candidates through the pipeline (HR)

The stages are **Applied → Screened → Interview → Offer → Joined**, or **Rejected** at any point.

- **From a job or a candidate:** use **Shortlist**, the **Move** list, **Reject** or **Reopen**.
- **On the Pipeline board:** drag a card to another column. With the keyboard, focus a card, press **Space**, choose a column with the **arrow keys** and press **Space** again. **Esc** cancels. Choose a job at the top to see only that job.

Every move is saved at once and added to **Stage history**. Rejecting asks for a reason. **Joined** needs an accepted offer.

### 11.6 Schedule interviews

1. On the candidate's **Applications** tab, or in the job's Applicants list, select **Schedule interview**.
2. Enter the round, start time, duration, mode (video, in person or phone) and the link or room.
3. Tick the **panel**. People on the job's panel are ticked already, with their availability notes.
4. Select **Suggest free slots** and pick a time, or enter your own and select **Check availability**.
5. Select **Schedule interview**. A time that clashes with another interview is refused, with the details.

With **Email a calendar invite** ticked, the candidate and the panel get an **.ics** file for Outlook, Google or Apple Calendar. Rescheduling or cancelling sends an update.

**Panel:** on a job's **Panel** tab, HR adds interviewers with their role and availability. Panelists can edit their own availability.

### 11.7 Give interview feedback

1. Open the candidate, or the job's **Interviews** tab, and find the interview.
2. Select **Give feedback** and rate technical skills, communication, problem solving and team fit from 1 to 5 stars.
3. Choose a recommendation, add comments and select **Save**. You can change it later.

### 11.8 Make an offer (HR)

1. On the candidate's **Applications** tab, select **Make offer**.
2. Check the designation, annual CTC, joining date and valid-until date. A warning appears if the CTC is above the budget.
3. Edit the letter if needed. Words in {braces}, such as `{candidate_first_name}`, are filled in automatically.
4. Select **Create offer**. On the **Offers** tab you can **Preview PDF** and **Edit**.
5. Select **Submit for approval**. The PDF is saved to the candidate's documents; the hiring manager and then an Admin approve it.
6. When it is approved, select **Email offer to candidate**, check the message and select **Send offer**. An offer can't be emailed before it is approved.
7. Select **Record response** and choose **Accepted** or **Declined**.
8. On the joining day, select **Mark as joined**. The person appears in [Onboarding](#12-onboarding).

You can withdraw an offer until the candidate responds.

### 11.9 Email candidates (HR)

1. On the candidate's **Emails** tab, select **Write email**.
2. Choose the type: status update, interview reminder, reminder (documents or a reply) or rejection. The template for it appears at once.
3. To have the AI write it instead, select **Draft with AI**. On a computer that runs the AI itself this can take a few minutes.
4. **Edit the subject and message**, then select **Send email**.

Nothing is sent until you select **Send email**. Every email is listed with who sent it and whether it began as an AI draft. AI drafts never include the candidate's name, email or phone: these are filled in afterwards.

### 11.10 Work with vendors

**Recruitment → Vendors** lists your agencies with their submitted and joined candidates and their fee. Select a vendor to edit its details and agreement, add **contacts**, see its **candidates** and keep **notes**. To credit a vendor, choose it in **Submitted by vendor** when you add candidates.

### 11.11 Recruitment problems

| Problem | What to do |
|---|---|
| "Add a job description before submitting" | Edit the job and write or draft the description. |
| "Move to Joined only after the candidate has accepted an offer" | On the **Offers** tab, record the acceptance first. |
| "This slot clashes with another interview" | Select **Suggest free slots**, or untick the busy panelist. |
| "No email or phone found" in a resume | Use **Add candidate**, then upload the resume on the **Documents** tab. |
| Email and phone show as `a***@…` and `XXXXXX3210` | Your role doesn't see contact details. Ask HR. |
| "Offers can be sent only after approval" | Check the request in **Approvals**. |
| A draft says "Template draft" | AI drafting is off or unavailable. Edit the text; everything else works the same way. |

---

## 12. Onboarding

**For HR; managers can view.** Open **Onboarding**. **Tracker** lists everyone joining with a progress bar and the next step. **Induction** lists the sessions.

Moving a candidate to **Joined** creates the joiner automatically from the accepted offer. For a direct hire, HR selects **Add joiner**.

Open a joiner to see the steps **Documents → Verification → Employee record → IT → Project → Induction → Complete**, with a tab for each. A step turns green when it is done.

### 12.1 Documents

1. Select **Edit details** and enter the date of birth, Aadhaar number and PAN exactly as printed. ID numbers are stored encrypted and shown masked.
2. On the **Documents** tab, choose the document type and upload the file. Required: Aadhaar card, PAN card, an education certificate and, for experienced hires, an experience or relieving letter.
3. The document is read and checked against the **name**, **date of birth** and **ID number** you entered. Each check shows a tick, a warning or a cross with the reason.
4. If a file can't be read (a photo or scan without OCR), it shows **OCR not available – verify manually**. Check the original by eye.
5. Select **Verify** or **Reject** for each document. Rejecting needs a reason. Verifying a mismatch asks you to confirm.

The checks only help. A person always decides.

### 12.2 Verification and technical validation

1. HR chooses a **technical lead** on the **Verification** tab and selects **Assign**. The lead is notified.
2. The lead sets each checklist item to **Done**.
3. The lead chooses the result **Passed** or **Failed**, adds remarks (required for Failed) and selects **Save technical validation**. Passed needs a complete checklist.

### 12.3 Employee record

1. When all required documents are verified, open **Employee record**. The form is filled from the joiner and the offer.
2. Check the generated **employee code** (for example `EMP-2026-0001`), the **work email**, **designation** and the other fields.
3. Select **Create employee record**.

The employee appears in **Employees**, and the verified documents and offer letter are copied. With **Create an HRMS login** ticked, a temporary password is emailed. If email is off, it is shown to you **once**: give it to the person safely.

### 12.4 IT, project and induction

- **IT:** set each item (laptop, email, system access, ID card) to Pending, In progress, Done or Not applicable, and note asset tags. You can add items.
- **Project:** choose the reporting manager, project and site, and select **Save assignment**.
- **Induction:** on **Onboarding → Induction**, select **Schedule session** and tick the joiners; they get a calendar invite. Afterwards mark each one **Present** or **Absent**.

### 12.5 Complete

1. When every step is done, select **Mark onboarding complete**. HR, the manager and the new employee are notified.
2. On the **Complete** tab you can draft a **welcome email**, edit it and send it.

If someone does not join, select **Cancel onboarding**; you can reopen it later.

---

## 13. Attendance, leave, claims and payslips

Open **Attendance & Payroll**. Everyone sees their own records. Managers also see their team's attendance, leave and claims, but never salaries.

### 13.1 Your attendance (everyone)

1. **My calendar** shows each day: present (with in and out times), late, absent, leave, holiday or weekly off. Choose another month at the top.
2. **Overtime** lists time worked beyond your shift. It appears automatically; only what your manager approves is paid.

If a day is wrong, tell HR: they can correct it with a reason.

### 13.2 Leave (everyone)

1. Go to **Leave** and select **Apply for leave**.
2. Choose the **leave type** and the dates. Tick **Half day** for half a day. The form shows the working days counted and your balance; weekly offs and holidays are not counted.
3. Add a reason and select **Submit request**. Your manager approves it in **Approvals**.

When it is approved, your balance is updated and the days show as leave in your calendar.

- Balances are at the top of **My leave**: available = carried forward + accrued + adjustments − used − pending.
- **Leave without pay** has no balance and reduces your salary for those days.
- Select **Cancel** next to a request whose leave has not started.
- **Holidays** lists the holiday calendar.

Managers apply in the same way; their own manager approves, or HR if they have none.

### 13.3 Claims (everyone)

**A bill**

1. Go to **Claims** and select **Reimbursement**.
2. Choose the category, enter the amount and bill date, and attach the bill (PDF or photo). The amount and date are read from the bill when possible; check them.
3. Select **Submit claim**. If the amount is above the monthly limit, the eligible amount is shown.

**A trip**

1. Select **Travel claim** and enter the destination, dates, city tier and mode.
2. Enter the fare, or the distance for your own vehicle, and lodging. TA, DA and lodging are calculated as you type.
3. Attach tickets or bills if you have them and select **Submit claim**.

Your manager and then HR approve it. Approved claims are paid with the next salary. Select **Withdraw** while a claim is pending. The **Policy** tab shows the limits and rates.

### 13.4 Payslips (everyone)

**Payslips** lists every month whose payroll is locked. Select **View** for the breakdown, or the download button for the PDF.

### 13.5 For managers

- **Daily** shows one day for your team, with flags for **late**, **missing punch**, **early exit** and **absent**. Choose the date, search a name or filter by flag.
- **Overtime:** select **Approve** or **Reject** for each entry of your team.
- **Unusual patterns** points out attendance that is very different from colleagues, with the reason. It is a prompt to talk, not a decision.
- **Leave → Team calendar:** who is away each day, approved and pending.
- **Claims → Team claims:** the claims of your team. Approve them in **Approvals**.

---

## 14. Payroll and compliance (HR)

### 14.1 Biometric data

1. Open **Biometric → Import punches** and choose a CSV or Excel export. Select **Read file**.
2. Match the columns: the employee column (employee code or device user ID), and a date-time column or separate date and time columns.
3. Select **Import punches**. Duplicates are skipped and attendance is processed for those dates. Unknown codes are listed.

If a ZKTeco device is configured, select **Pull from device** instead.

**Device IDs:** select **Edit** next to a person to set the device user ID, UAN, ESIC IP number, PT state and whether PF applies.

### 14.2 Roster

1. **New shift:** name, code, start and end, grace minutes, half-day limit and weekly offs. One shift can be the default. A night shift can end after midnight (for example 22:00 to 06:00): the morning punch counts for the night before.
2. **Assign shift:** choose the shift, the start date and the people.

### 14.3 Process and correct attendance

- **Process attendance** (on **Attendance**) rebuilds the days of a period from punches, leave and holidays.
- On **Daily**, select **Correct** next to a person, set the status or times, give a **reason** and select **Save correction**. Corrected days are kept when attendance is processed again. The correction is audit-logged.

### 14.4 Leave types and holidays

- **Leave → Leave types:** **New leave type** (for example Paternity leave), or **Edit** a type: days per year, monthly or yearly accrual, carry forward, paid or unpaid, half days. The [Admin Guide](admin-guide.md#174-leave-policies) explains each setting.
- **Leave → Holidays:** enter a date and name and select **Add**.
- **Leave → Balances:** choose a person and the year to see each balance. **Adjust** sets the days carried forward from last year (up to the type's carry-forward limit) or a correction, such as 2 or -1 days. Both are recorded in the audit log.

### 14.5 Run the monthly payroll

Before you start: import the month's punches, correct attendance, and decide pending leave, overtime and claims.

1. Go to **Payroll runs**, select **Run payroll**, choose the month and select **Compute**. Pay comes from the salary structure, attendance, unpaid leave, approved overtime and approved claims, with PF, ESIC and Professional Tax deducted.
2. Check the totals and the payslips. Search by name or code; open a payslip to see its lines and notes.
3. Correct anything that is wrong in attendance, leave or the employee record, then select **Recompute**.
4. Select **Mark reviewed**. **Back to draft** undoes it.
5. Select **Lock payroll** and confirm. This creates every payslip PDF, the PF ECR file, the ESIC upload, the PT and salary registers and the challans. With thousands of employees it can take about a minute.
6. Select **Email payslips** to send each employee their PDF.

A locked run can't be changed. Only an Admin can **Unlock** it, with a reason that is recorded.

People who are leaving: the pay of their unpaid months is held and paid through the [final settlement](#184-for-hr-an-exit-from-start-to-finish).

### 14.6 Statutory files and challans

1. Open **Compliance & Exit → Compliance files**. Each locked month lists its PF, ESIC, PT and salary files. Select **Download**.
2. After you pay a challan, select the pencil next to it, enter the challan or TRRN number and the date, and select **Save**.

People without a UAN or ESIC number are left out of the files and listed as a warning: add the numbers in **Biometric → Device IDs**.

**Statutory settings** holds the PF, ESIC, PT, payroll and claims rules with their effective dates. See the [Admin Guide](admin-guide.md#172-statutory-rates-pf-esic-pt) before you change one.

---

## 15. Workforce planning

**For HR and managers.** Managers see their own team only.

### 15.1 Headcount and sites

1. Open **Workforce Planning**. Choose the year to compare planned and actual headcount per department and project.
2. HR: select **Plan headcount**, choose the department (and project), enter the planned number and select **Save**. Use the pencil to change a plan.
3. **Sites** shows how many people work at each site, and who.

### 15.2 Skills and gaps

1. **Skills & gaps → Skills matrix** shows each person's level from 0 (none) to 5 (expert).
2. Select **Assess a skill**, choose the employee, skill and level, and select **Save**.
3. **Gap analysis** compares the skills a department or project needs with the people who have them, and suggests whom to train. HR: select **Add requirement** to set the skill, minimum level and number of people.

### 15.3 Movements and bench

- **Movements** lists transfers with their history. HR: select **Transfer employee**, choose the new site and/or project, the effective date and a reason, and select **Transfer**.
- **Billable & bench** shows who is billable, on the bench or non-billable, since when, and the average days on the bench. HR: select **Change status**.

### 15.4 Training

1. HR: select **Schedule training** and enter the title, start, duration, trainer, capacity, place and the skill it builds.
2. Managers and HR: select **Nominate** and tick people, up to the capacity.
3. After the session, HR selects **Mark completed**, then **Record attendance** for each person: status, scores before and after, and feedback.

Each card shows the attendance, the average score gain and the average feedback.

---

## 16. Employee relations

### 16.1 Surveys

**Everyone:** open **Employee Relations**, select **Take survey**, answer and select **Submit answers**. Anonymous surveys never store your name: they only record that you have answered.

**HR**

1. Select **New survey**, enter the title, description and closing date, and tick **Anonymous responses** if wanted.
2. Select **Add question** for each question: rating 1–5, multiple choice or comment. Select **Save survey**.
3. Select **Publish**. Everyone is notified. **Close** ends it.
4. **Results** shows averages, charts, the mood of the comments and the common topics. A department's results are hidden if fewer than 3 people answered.

### 16.2 Grievances

**Everyone**

1. Open **Grievances** and select **Raise a grievance**.
2. Enter the subject and what happened. A category and priority are suggested as you type.
3. Tick **Submit anonymously** if you want: HR won't see your name, but you can still follow the grievance and reply under **My grievances**.
4. Select **Submit grievance**. You are notified of each change.

**HR**

1. Open **All grievances**, filter by status or category, and open one.
2. Set the category, priority and status. Write a **resolution** before you mark it resolved. Select **Save**.
3. Add notes. Tick **Internal (HR only)** to hide a note from the person.

Your corrections of the category teach the suggestion for the next time.

### 16.3 Appraisals

**Everyone**

1. When a cycle starts you are notified. Open **Appraisals → My appraisal**.
2. Score yourself from 1 to 5 on each KPI, add comments, and select **Save draft** or **Submit self review**.
3. When your manager has finished, you see your rating and the comments here.

**Managers**

1. Open **Team reviews** and select **Review** next to a person.
2. Score each KPI and competency, add comments for the employee and select **Submit review**. The rating is calculated from the cycle's weights.
3. Under **Increments**, select **Propose increment** next to a suggestion, check the percentage, effective date and reason, and select **Send for approval**. The employee's manager and then an Admin approve it. The salary structure changes as soon as it is approved, so approve it when it should start.

**HR**

1. **KPIs by role:** select **Add KPI** and enter the role, KPI, target and weight. **Edit** (the pencil) changes a KPI or makes it inactive; inactive KPIs are left out of new appraisals.
2. **Cycles:** select **New cycle**, enter the period, the KPI and competency weights, the competencies and the rating bands, and select **Save cycle**.
3. Select **Launch**: an appraisal is created for everyone. Weights and bands are then fixed.
4. Follow the progress, **Reopen** a review if needed, and select **Close cycle** at the end.

### 16.4 Feedback and events

- **Give feedback:** choose the colleague and the type, write what happened, and choose whether to share it with them or only with their manager and HR. Select **Send feedback**.
- **Feedback for me**, **Feedback I gave** and, for managers and HR, **Team feedback** list it.
- **Events:** select **Going**, **Maybe** or **No**. HR: **New event** adds one.

### 16.5 Cases (HR and managers)

1. Open **Cases** and choose **Issues**, **Conflicts** or **Retention**.
2. Select the **New** button (for example **New issue case**), enter the title, details, people, owner, priority and due date, and select **Create case**.
3. Open a case to add notes, change the status and record the outcome.

Managers see only the cases they own or opened.

---

## 17. Strategic

**For HR and managers.** **Strategic** holds **stakeholders**, **strategic plans**, the **decision log**, **retention strategy** and **conflict management**.

1. Choose a tab and select its **New** button. Enter the title, notes, owner, status and due date, and select **Save**.
2. Open a record to change it or add notes. Only the owner or HR can change a record.

Retention and conflict records are about people: managers see only the ones they own. **Vendors & panels** links to Recruitment.

---

## 18. Leaving the company

### 18.1 Resigning (everyone)

1. Open **Exit** (HR and Admin: **Compliance & Exit → Exits**) and select **Resign**. You see your notice period and last working day first. You can ask for a different last day; HR decides.
2. Enter the reason and select **Submit resignation**. Your manager, their manager and HR approve it. Until then you can **Withdraw resignation**.
3. Once accepted you are on notice. Your exit page shows every step on a timeline.

While on notice:

- **Knowledge transfer:** select **Add item** for what you hand over, to whom and by when, and attach documents. The person sees it under **Handovers to me**.
- **Exit interview:** give your reasons and ratings once. Only HR and Admin can read the answers.
- **Clearance:** see what IT, Finance, Admin and your manager still need from you.

After the settlement is approved, you see it and your letters on the same page. Letters are also saved in your documents. Your login stays open until an administrator closes it.

### 18.2 For managers

1. Approve the resignation in **Approvals**.
2. Open the exit, or **My clearances**, tick each item of the **Manager** clearance and select **Mark cleared**.
3. Help with the knowledge transfer.
4. Confirm the settlement in **Approvals**. Amounts are not shown to managers.

### 18.3 If you were given a clearance

HR can assign a department's clearance to any colleague. Open **Exits → My clearances**, tick each item, add a recovery amount if something was not returned, and select **Mark cleared**.

### 18.4 For HR: an exit from start to finish

1. A resignation arrives in **Approvals**. For a termination, retirement, end of contract or death in service, select **Record an exit**.
2. Open the exit. **Change last day** handles an early release or an extension; choose whether to waive the notice shortfall.
3. **Clearance:** assign each department and follow its status.
4. **Settlement → Calculate settlement.** It adds unpaid salary, approved claims, leave encashment and gratuity, and takes off PF, ESIC, PT, notice shortfall, excess leave and recoveries. Use **Add or edit lines** for a bonus, income tax (TDS is not calculated) or a loan.
5. **Send for approval** when every department is cleared and the last working day has arrived. It is recalculated first. The final approval marks the employee as exited.
6. **Letters:** check the text and select **Create PDF** for the relieving and experience letters.
7. **Mark as paid** with the date and payment reference.
8. Ask an administrator to deactivate the login.

**Reasons for leaving** summarises the exit interviews.

### 18.5 For HR: contractors and labour law

- **Contractors:** select **Add contractor**, then **Upload document** with its type, number and expiry date. HR is notified 30 days before a document expires.
- **Labour law:** select **Add update** to record a law or rate change, its effective date and what HR must do. Tick **Action done** when it is done.

---

## 19. Analytics

**For managers, HR and Admin.** Managers see figures for themselves and their reporting line. HR and Admin see everyone.

### 19.1 Filters and exports

1. The filter row sets the **period** (or your own dates), **department** and **site**. It stays the same when you move between the analytics screens. **Reset filters** goes back to the last 12 months.
2. **Show data** under a chart lists its numbers.
3. HR and Admin: **Export Excel** and **Export PDF** save the figures you are looking at. Exports are recorded.

Filters use each person's current department and site.

### 19.2 Overview

Headcount with a 6-month forecast, joiners and exits, utilization, payroll cost, turnaround against target, attrition per department and current alerts. **Attrition** is a yearly rate: exits divided by the average headcount, scaled to 12 months.

### 19.3 Attrition risk (HR and Admin only)

A list of employees with the estimated chance of resigning in the next 6 months: **High**, **Medium** or **Low**, the change since the last scoring, and the main reasons.

1. Filter by band, department or site, or search a name.
2. Select a row to see everything that raises or lowers the score. Opening it is recorded.
3. Use it to start a supportive conversation. It is an estimate from past data, not a fact about the person, and must not be the reason for a decision about pay, role or job.

People in their first three months, people who have resigned and people who refused the *analytics* consent are not scored. The screen also shows exits by month, reasons for leaving, and how much each factor influences the model.

### 19.4 Forecast

Headcount for the next 3, 6, 9 or 12 months with an 80% range, expected exits (people serving notice count as certain) and hires needed:

- **Hires to follow the trend:** replacements plus the forecast growth.
- **Hires to reach the plan** of the year: what is missing to reach the headcount plan. **Still to open** subtracts the positions already open in Recruitment.

### 19.5 Utilization

Billable and bench time by month, department and project. *Utilization = billable days ÷ (billable + bench days)*; internal roles are not counted. Alerts show departments below the target, sharp drops, and people on the bench for too long. HR and Admin are notified of new alerts, once per alert and month.

### 19.6 Costs (HR and Admin)

Employer cost per month, department, project and employee: gross pay, employer PF and ESIC, reimbursements and exit payments. Only **reviewed and locked** payroll counts; draft months are named at the top.

**Unusual payroll cost** lists payslips and departments that differ from their usual pattern, with the reason. A raise, a bonus or arrears can be correct: check before acting.

### 19.7 Turnaround

Average, median and 90% time, in calendar days:

| Process | From | To |
|---|---|---|
| Time to hire | Application added | Candidate moved to Joined |
| Requisition to joining | Requisition created | First candidate joined |
| Onboarding | Joiner record created | Onboarding completed |
| Approvals | Request submitted | Approved or rejected |
| Grievances (HR and Admin) | Reported | Resolved |

HR changes the targets with **Set targets**. Managers see their own requisitions and their team's onboarding and approvals.

### 19.8 Models (HR and Admin)

Each trained model with its version, training date, rows used and accuracy, and its history. **Retrain** trains it again on today's data. If a model says **Not enough data**, the screen shows how much is missing.
