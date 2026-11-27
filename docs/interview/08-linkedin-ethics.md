# 08 · LinkedIn and ethics

### Q: Why not just log in to LinkedIn and auto-apply?
LinkedIn's User Agreement forbids bots and automated activity, and they actively detect it. Accounts get restricted or banned. Storing my password in an app is also a security risk. So the app never stores LinkedIn credentials, never logs in, never fetches LinkedIn pages and never automates Easy Apply.

### Q: Then how do LinkedIn jobs get in?
- **Share link:** on my phone, Share → an Apple Shortcut posts the link plus the job text I copied to my API. The server only reads the job id out of the link and never fetches it. The LLM extracts title, company, location, requirements and a cleaned description from the pasted text into a Pydantic-validated schema. The Shortcut authenticates with a long-lived bearer token (stored only as a hash, like login sessions), because Shortcuts can't keep cookies.
- **Job alert emails:** LinkedIn emails alerts to my main Gmail. A Gmail filter forwards only those to a separate Gmail that the app reads over IMAP. My main inbox is never touched.

### Q: How does the Alert Reader work?
Each scheduled run, it logs in to the second Gmail over **IMAP with SSL** using an **app password** (Gmail requires 2-Step Verification for those, and I can revoke it any time). It searches for **unseen** messages from the alert senders (a configurable list), reads them with `BODY.PEEK` so they stay unread while it works, and parses the HTML job cards with the standard library's `HTMLParser`: every link to `/jobs/view/<id>` starts a card, its text is the title, and the next lines are "Company · Location" (or company and location on two lines), skipping badges like "Easy Apply" or "2 days ago". New job ids become `source=linkedin_alert` jobs; ids I already have (from an earlier alert or a pasted link) are skipped. Only after the jobs are committed are the messages marked seen, so a crash in between just means the email is read again, and the id check makes that harmless. It never opens the links in the email.

### Q: Why IMAP and not the Gmail API?
For a personal, unverified Google app, Gmail API tokens expire every 7 days, and full verification for Gmail scopes is a long, heavy process. IMAP with an app password is stable and standard (`imaplib` is in the standard library). Forwarding to a dedicated inbox also limits what the app can see to LinkedIn alerts only: even if the app password leaked, my real inbox isn't exposed.

### Q: How do you test that without a real mailbox?
The mailbox is a tiny interface (`unseen_from`, `fetch`, `mark_seen`). Tests use a fake one holding hand-made, anonymised `.eml` fixtures in both card layouts, a spoofed sender, a broken email (the others still get saved) and the "already stored" case. No test connects to Gmail.

### Q: Alert emails have no description. How do you score them?
They're saved as `snippet_only` with a short snippet ("title at company, location"), and the matcher scores them **provisionally**: the to-do tab labels the score that way. If one looks interesting, I paste the full job text on its card; that replaces the snippet, drops the judgement cached for the snippet, and re-scores just that job (filters, reranker, one LLM judge call). Pasting doesn't call the extraction LLM: the judge reads the text directly, which saves a call.

### Q: How do you apply to them without automating LinkedIn?
Most LinkedIn postings are copies of jobs on the company's own ATS. The **Job Resolver** runs at the start of matching on every run:
1. Find the company in the registry by normalised name ("Acme, Inc." = "acme"). If it's missing, look at other jobs from that company (GitHub lists, job APIs): when one links to a known ATS board, that board goes into the discovery queue, so a later run can match it.
2. Compare the title with every active posting on that company's own board or careers page using `difflib` similarity of normalised titles, also with the words sorted ("Engineer, Backend" = "Backend Engineer"). The best one at **≥ 0.88** wins, as long as the locations don't name two different cities (multi-city ATS strings, remote-to-remote and country-wide LinkedIn locations count as compatible).
3. Matched: the LinkedIn job gets `resolution=matched` and `resolved_job_id` → the ATS job. The feed shows only the ATS card, with the full description and the direct apply link. Not matched: `linkedin_only`, which puts it on the **LinkedIn to-do** tab.

### Q: Why a new `resolved_job_id` instead of reusing `duplicate_of_id`?
`duplicate_of_id` is recomputed by the Organizer from exact dedupe hashes every time a board is polled. A fuzzy match has a different hash, so the Organizer would quietly undo it. A separate column keeps the two kinds of "same job" apart: exact duplicates (any source) and LinkedIn copies resolved by the fuzzy matcher. Both are hidden from the feed and the matcher.

### Q: How did you pick the 0.88 threshold?
From a labelled table in the tests: punctuation and word-order variants ("Software Engineer, Backend" / "Software Engineer - Backend"), level suffixes ("II" / "2", "I" / no suffix) must match; "Senior Software Engineer" vs "Software Engineer", "Data Engineer" vs "Data Analyst" and "Frontend" vs "Backend" must not. 0.88 separates them; the location check catches the same title in another city. A wrong match would hide a LinkedIn job behind the wrong posting, so I'd rather miss a match (it stays on the to-do list) than make a bad one.

### Q: What does the LinkedIn to-do tab do?
It lists `linkedin_only` jobs best score first (every LinkedIn-only job gets scored even outside the top-200, since there are few). Each card has an **Open on LinkedIn** link that I tap myself, **Mark applied**, a **paste full description** box that re-scores, and **Prepare answers**: Easy-Apply helpers I copy with one tap.

### Q: How are the Easy-Apply answers made, and can they be wrong?
Two parts. **Facts come from code**, not the LLM: sponsorship from my settings, start date from the graduation date on my resume ("After I graduate in May 2027"), years of experience from the profile, relocation from my location rule. They can't be hallucinated. **Language comes from the LLM**: a 2–3 sentence "why I'm a fit" blurb and years with the job's main skills, validated by a Pydantic schema, generated once per (resume version, job) on first use and cached; pasting a new description clears it. Generating on demand instead of for every job keeps the free-tier LLM budget for the judge. The card says to check each answer before submitting.

### Q: Other responsible-crawling measures?
robots.txt checks, per-host rate limits, an identifying User-Agent, only public endpoints, and a monthly LLM spend cap. The Career-Page Reader follows the same rules (see 12).
