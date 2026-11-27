# 12 · Notifications and career pages

### Q: How does the phone get "3 new strong matches"?
**Web push.** In Settings, the PWA asks permission and calls `pushManager.subscribe()` with my server's **VAPID public key**. The browser returns a subscription: an endpoint URL at its push service (Apple, Google or Mozilla) and two keys. The API stores it in `push_subscriptions`. At the end of each run the **Notifier** encrypts a small JSON message for each device and POSTs it to that endpoint, signed with the VAPID private key (`pywebpush` does both). The service worker on the phone wakes up, shows the notification, and tapping it opens the feed filtered to Strong.

### Q: What is VAPID, and where do the keys live?
"Voluntary Application Server Identification": a P-256 key pair. The public key goes to the browser at subscribe time, the private key signs every push, so the push service only accepts messages for that subscription from my server. `python -m app.cli generate-vapid` prints a new pair (generated with `cryptography`); I paste them into `.env` on the server. They're never committed, and the private key never reaches the frontend: it gets the public key from `GET /api/push/config`.

### Q: Why does iPhone need the app on the Home Screen?
Apple added web push in iOS 16.4, but only for web apps added to the Home Screen; a Safari tab can't subscribe. The Settings screen detects an iPhone tab that isn't installed and explains Share → Add to Home Screen instead of showing a button that can't work.

### Q: What does the Notifier send, and when not?
It counts matches labelled Strong (and Possible, if I switch that on) that were never announced (`matches.notified_at` empty), for visible jobs, and sends one message with the count and the top job. Rules:
- **Quiet hours** (e.g. 22:00–07:00 in my time zone, wrapping midnight): nothing is sent and nothing is marked, so the next run outside quiet hours announces them.
- **No keys or no subscribed device:** the matches are still marked, so turning push on later doesn't announce a backlog of hundreds.
- **404/410 from the push service** means the device unsubscribed: that row is deleted. Other errors are logged; if every device failed, nothing is marked and the next run retries.
It runs as its own stage after matching and can never fail the run.

### Q: Isn't storing a URL the server will POST to risky?
It could be an SSRF hole: someone stores `http://169.254.169.254/...` and the server calls it. The API only accepts **https** endpoints on the known push services (`push.apple.com`, `fcm.googleapis.com`, `push.services.mozilla.com`, `notify.windows.com`), and only for the logged-in user.

### Q: How are push and the service worker tested?
Backend: `pywebpush.webpush` is replaced by a fake that records calls and can answer 410 or 500, and tests cover quiet hours (including midnight wrap and time zones), the "announce once" rule, removal on 410, retry when every device fails, and the endpoint allow-list. Frontend: Vitest checks the base64url → bytes conversion of the VAPID key and the iPhone "not installed" check. The push handler itself is a ~40-line `push-sw.js` imported into the Workbox service worker.

### Q: What is the Career-Page Reader for?
Some companies I care about don't use a supported ATS; their jobs are on their own site, often built by JavaScript. I add them as a **custom careers page** (always watched). For those, a headless Chromium (**Playwright**) renders the page like a browser.

### Q: Walk me through one read.
1. **robots.txt first:** the URL is checked through the same `PoliteClient` rules as every collector, before the browser opens anything; a refusal skips the company quietly.
2. **Rate limit:** each page load takes a turn in the per-host limiter, at least 10 s apart (configurable).
3. **Clean:** the rendered HTML becomes visible text plus absolute links (scripts, styles, svg, noscript dropped). It follows up to 3 "Next / 2 / »" links on the same site.
4. **Hash:** sha256 of the cleaned text and links. **Unchanged → stop**, no LLM call. Most runs end here.
5. **Changed → LLM** extracts `{jobs: [{title, location, url, team}]}`, validated by Pydantic, from at most 24,000 characters (~6k tokens). Jobs are keyed by their URL: new ones go through the Organizer as `source=career_page`, vanished ones are deactivated straight away (the LLM read the whole list). The new hash is saved only after a successful extraction, so a failed call is retried next run.
6. Links on the page that point to a supported ATS (e.g. an embedded Greenhouse board) go to the discovery queue: then the cheap JSON collector can take over.

### Q: Why hash the page instead of asking the LLM every run?
Careers pages change rarely. Rendering costs a second of CPU; an LLM call costs money and free-tier rate limit. The hash makes the common case free, and it's easy to explain: same text in, same jobs out.

### Q: Why put Chromium only in the worker image?
The Dockerfile has two targets: `app` (API and Beat) and `worker` (the same plus `playwright install --with-deps --only-shell chromium`). Only the worker renders pages, so only its image carries the ~400 MB browser, and the API stays small. I considered a separate `worker-browser` service with its own queue, but that's one more container to run and one more queue to route; and if it were down, runs would wait forever for its tasks. Playwright ships Chromium builds for linux/arm64, so this works on the Oracle Ampere VM. The worker gets `shm_size: 256m` because Chromium uses `/dev/shm`.

### Q: How do you test a headless browser without running one?
The agent only needs `render(url) -> html`. Tests pass a fake browser that returns saved HTML, a fake LLM, and the polite client with a mock transport: first read extracts and saves, the same page again makes **no** LLM call, a changed page adds and deactivates jobs, a failed extraction keeps the old hash, robots.txt blocks before any render, the second page waits its turn, and the page/character caps hold. No test starts Chromium.
