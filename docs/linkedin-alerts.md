# LinkedIn job alerts → JobRadar

JobRadar reads LinkedIn's job-alert **emails**, never LinkedIn itself. The emails go to your main Gmail as usual; a Gmail filter forwards them to a **second Gmail account used only for this**, and JobRadar reads that inbox over IMAP with an **app password**. Your main inbox and your LinkedIn password are never given to the app.

## 1. Create the alert inbox
1. Create a new Google account, e.g. `yourname.jobalerts@gmail.com`. Use it for nothing else.
2. Turn on **2-Step Verification** for it: <https://myaccount.google.com/signinoptions/two-step-verification>. Gmail only offers app passwords to accounts with 2-Step Verification.
3. Create an **app password**: <https://myaccount.google.com/apppasswords>. Name it "JobRadar", copy the 16-character password (spaces don't matter). You can revoke it there any time.
4. Gmail IMAP access is on by default for personal accounts. If you ever see "IMAP disabled", turn it on in Gmail → Settings → *Forwarding and POP/IMAP*.

## 2. Forward the alerts from your main Gmail
1. In your **main** Gmail: Settings → *Forwarding and POP/IMAP* → **Add a forwarding address** → the alert inbox.
2. Gmail sends a confirmation code to the alert inbox: open it there and confirm.
3. Create a filter (Settings → *Filters and Blocked Addresses* → *Create a new filter*):
   - **From:** `jobalerts-noreply@linkedin.com OR jobs-noreply@linkedin.com`
   - → *Create filter* → tick **Forward it to** the alert inbox. Optionally also *Skip the Inbox*.
   - Choose **Forward it to** (not a manual forward): Gmail then keeps LinkedIn as the sender, which is what JobRadar checks.

In LinkedIn, set up job alerts as usual (Jobs → search → *Set alert*), with **email** delivery on.

## 3. Configure JobRadar
In `.env` on the server (never commit it):

```
IMAP_HOST=imap.gmail.com
IMAP_PORT=993
IMAP_USER=yourname.jobalerts@gmail.com
IMAP_APP_PASSWORD=abcdefghijklmnop
IMAP_FOLDER=INBOX
LINKEDIN_ALERT_SENDERS=jobalerts-noreply@linkedin.com,jobs-noreply@linkedin.com
```

Restart (`docker compose up -d`), then try it once:

```powershell
docker compose exec worker python -m app.cli check-alerts
```

It prints how many emails and job cards it read and how many jobs were new. After that, every scheduled run (scope "all") reads new alerts by itself; the Runs page shows a `linkedin_alerts` agent.

## What happens to each alert
- Only **unseen** emails from the sender list are read; they're marked read after their jobs are saved.
- Each job card becomes a `linkedin_alert` job (title, company, location, LinkedIn job id). A LinkedIn id already stored, from an alert or a link you shared, is skipped.
- The links in the email are **never opened**. The email has no full description, so the job is scored provisionally.
- The Job Resolver looks for the same job on the company's own job board. Found: the feed shows that posting with its direct apply link. Not found: it's on the **LinkedIn** tab → **To-do**, where you can paste the full description (it's re-scored) and copy prepared Easy-Apply answers. You apply on LinkedIn yourself.
- Alert jobs that never matched a board are hidden after 30 days.

## Troubleshooting
- `AUTHENTICATIONFAILED`: wrong app password, or 2-Step Verification was turned off (which deletes app passwords). Create a new one.
- Nothing found: check that the forwarded emails really arrive in the alert inbox's `INBOX` and still show LinkedIn as the sender. If you use a label instead, set `IMAP_FOLDER` to it (e.g. `LinkedIn`).
- Changed sender: add the new address to `LINKEDIN_ALERT_SENDERS` (comma-separated).
