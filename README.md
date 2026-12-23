# Chartered Studies auto-checker (no Chrome needed)

Every run: sign in to the portal, find "Not Checked" sheets, read them with Gemini, mark them
EXTREMELY strictly with Claude against a rubric built from the paper's answer key, build the checked
PDF in the same Chartered Studies format as before (csreport.mjs: green ticks, red cuts, numbered comments,
3-page report), upload with score + feedback, and log the rupee cost of every paper in costs.csv.

It never rejects sheets, never answers queries and never changes a query status.

## 1. Install (once)
Works on Windows, Mac or a Linux server.
```
pip install requests pillow pymupdf
npm install            (installs pdf-lib for csreport.mjs)
```
Node 18+ and Python 3.10+ needed.

## 2. Keys and password: `.env`
Copy `.env.example` to `.env` and fill it in. Keep this file private: it holds your portal password.
- `PORTAL_EMAIL`, `PORTAL_PASSWORD`: your checker login.
- `GEMINI_API_KEY`: https://aistudio.google.com/apikey
- `ANTHROPIC_API_KEY`: https://console.anthropic.com (add billing credit)
- `AUTO_UPLOAD=0` to start. Set it to 1 after the test week.

## 3. Test first (nothing is uploaded)
```
python run.py --only 32859 --dry-run
```
(--only marks right away, without batching.) Open `output/…_checked_sheet.pdf` and compare it with the sheet checked by hand. The cost is in `costs.csv`.

## 4. Run every 2 hours with no laptop or phone: GitHub Actions (recommended)
1. This repo is public: student files are only in private.tar.gz.enc (needs the DATA_KEY secret) and in the private Actions cache.
2. Go to Settings → Secrets and variables → Actions. Under Secrets, add `PORTAL_EMAIL`, `PORTAL_PASSWORD`,
   `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` and `SMTP_PASS`. Uploading stays off until you add the variable `AUTO_UPLOAD` = `1`.
3. Open the Actions tab and enable workflows. "chartered-studies-checker" then runs every 2 hours on GitHub's servers.
   "Run workflow" starts a run by hand.
4. Each run's page holds the checked PDFs and `run.log` to download. `costs.csv` and `state.json` are committed back to the repo.
5. After the test week, set `AUTO_UPLOAD` = `1`.

### Or run it on your own computer or server
- **Linux server (cron):** `0 */2 * * * cd /path/cs-pipeline && /usr/bin/python3 run.py >> cron.log 2>&1`
- **Windows (laptop, no Chrome needed):** Task Scheduler → Create Task → Trigger: daily, repeat every 2 hours →
  Action: `python` with argument `run.py`, Start in: this folder.

## Email summary
After every run that checks papers (or hits a problem), you get an email with a table of each paper: student,
score, pages, cost per paper and cost per page, and whether it was uploaded. It also shows this run's and today's
totals and your margin at ₹10 a paper, and lists anything that needs you (hard-to-read pages, failed upload,
portal sign-in failed). Runs that find nothing new send no email.
- Sent from kunalahuja392@gmail.com to kunalahuja392@gmail.com. Change this with `SMTP_USER` / `MAIL_TO` (commas for several addresses).
- `SMTP_PASS`: an **App Password** for kunalahuja392@gmail.com (Google Account → Security → 2-Step Verification →
  App passwords), not the normal password. If the branditude mail is not on Google Workspace, set `SMTP_HOST` to your
  mail provider's SMTP server (e.g. smtp.zoho.in or smtp.hostinger.com, port 465 SSL).

## Low-cost batch mode (default) - target about Rs 0.25 per page
- Each run first collects the marking sent to Claude on the previous run, builds and uploads those sheets, then
  sends all new sheets to Claude as one batch at half price. Most batches finish within an hour, so a sheet
  is uploaded on the next 2-hourly run (2-4 hours after it arrives). The portal gives 2 days.
- Claude replies in short codes (line number + tick/cross + cut code + a short note). The script turns them into the
  same red comment boxes and 3-page report. Up-front thinking is off (`MARK_EFFORT=low`) because the rubric,
  built once per paper by Opus, has already done the reasoning.
- Gemini reads grayscale pages at 1100px and skips blank pages.
- Urgent deadline: `python run.py --now` marks new sheets immediately at full price.
- `costs.csv` shows `rs_per_page` for every paper.
- If a reply fails the checks (totals don't add up, unknown lines, non-whole score), it is re-sent once. After a second
  failure it is marked immediately. If it still fails, it is left for you to check by hand.

## Models and cost
- `GEMINI_MODEL` (default `gemini-3.1-flash-lite`) only copies the handwriting, page by page, and fixes sideways pages.
- `RUBRIC_MODEL` (default Opus 5.5) runs once per paper and is cached in `keys/<paper id>/rubric.txt`.
- `MARK_MODEL` (default Sonnet 5.5, to stay under Rs 10 a paper). `claude-opus-5-5` gives the same quality as hand checking at about twice the cost.
- Pages Gemini marks as poorly legible are not uploaded automatically. They are logged so you can check them by hand.

## If something breaks
- `run.log` shows every step.
- "login failed": wrong password, or the portal blocked the sign-in.
- "form not found": the portal changed its pages, so `portal.py` needs updating.

---

# AuditGuru, TCA and Study Buddy checkers (same repo, red-ink format)

Same engine as above (Gemini reads, Opus builds the rubric once per paper, Sonnet marks strictly at batch
price), but the checked copy is the red-ink format used for these three since November: red ticks on every
right paragraph, a red cross and a "0 – reason" note on every wrong one, "Q1(a): 3½ / 5" heading at the start
of each answer, MARKS AWARDED box on page 1, feedback box on the last page. House mark splits are in `schemes/`.

| Checker | Where | Runs (IST) | Out | Script |
|---|---|---|---|---|
| AuditGuru | zone.auditguru.in/c | 11:47 and 15:47 | portal: "… checked.pdf" + ".txt" (same name) | `run_ag.py` |
| TCA | Drive "TCA Paper Checking" | 12:07 and 16:07 | "<test> - Checked" / "<name> checked.pdf" | `run_drive.py --source tca` |
| Study Buddy | Drive "Study Buddy Paper Checking" | 13:13 and 18:13 | same as TCA | `run_drive.py --source studybuddy` |

Each run sends an email with marks, cost per paper / page, question-wise marks and a ready-to-paste WhatsApp line
(for Ahuja Sir, Divyani or Study Buddy). WhatsApp itself is not sent automatically.

## Keys: what is shared and what is new
Already in the repo and reused as they are: `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `SMTP_PASS`.
New secrets (Settings → Secrets and variables → Actions → Secrets):

### A. `AG_COOKIE` (AuditGuru) - there is no password: checkers sign in with Google, so the run uses your sign-in cookie
1. On the laptop, open https://zone.auditguru.in/c in Chrome (signed in as the checker).
2. Press F12 → Network tab → reload the page → click the first request `c` → Headers → Request Headers.
3. Copy the whole value after `cookie:` and save it as the secret `AG_COOKIE`.
4. It works until that sign-in expires (or you press Sign out). When it stops working the run emails
   "AuditGuru sign-in has expired" - repeat steps 1-3.

### B. Google Drive (one set covers TCA and Study Buddy)
1. https://console.cloud.google.com → new project "paper-checker" → APIs & Services → Library → enable **Google Drive API**.
2. OAuth consent screen → External → app name "paper-checker", your email → save. Then **Publish app** (In production),
   otherwise Google cancels the token after 7 days.
3. Credentials → Create credentials → OAuth client ID → **Web application** → Authorized redirect URI:
   `https://developers.google.com/oauthplayground` → copy the Client ID and Client secret.
4. Open https://developers.google.com/oauthplayground → gear icon → tick "Use your own OAuth credentials" → paste both.
   In Step 1 type `https://www.googleapis.com/auth/drive` → Authorize APIs → sign in with **hitechpathshalaknn@gmail.com**
   (the owner of both folders) → "Google hasn't verified this app" → Advanced → Go to paper-checker → Allow.
5. Step 2 → "Exchange authorization code for tokens" → copy the **Refresh token**.
6. Secrets: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`.

### C. Test, then switch uploads on
- Actions → redink-checkers → Run workflow → pick the checker, extra `--dry-run --max 2`. Download the checked PDFs from the
  run page and compare with hand-checked copies.
- Then Variables: `AUTO_UPLOAD_AG` = `1`, `AUTO_UPLOAD_DRIVE` = `1`.
- Switch off the Chrome-based runs in the chats at the same time, so a sheet is not checked twice.

## Safety
- Never rejects sheets, never deletes or moves anything; only adds checked copies.
- Before each Drive upload it re-checks the "- Checked" folder; an existing copy is never overwritten.
- Pages Gemini marks as hard to read are not uploaded - the email lists them for hand checking.
- Empty student files, folders with no answer key and non-PDF uploads are listed in the email.
- A reply that fails the checks (ticks not adding up, a line left unmarked, headings not matching) is re-asked up to 3 times,
  then held for hand checking.
