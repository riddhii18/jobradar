# Apple Shortcut: "Share → JobRadar"

Send a LinkedIn job to JobRadar from the LinkedIn app or Safari in two taps. The Shortcut
posts the **link** and the **job text you copied** to `POST /api/linkedin`. JobRadar never
opens the LinkedIn link: it only reads the job id from it. The job details come from the
text you copied.

## 1. Create an API token (once)

Shortcuts can't keep a login cookie, so they use a long-lived token instead. On the server:

```sh
docker compose exec api python -m app.cli create-api-token you@example.com
```

It prints the token once (it's valid for 365 days; use `--days N` to change that). Only a
hash of it is stored, like a login session. To revoke it, delete the row in `user_sessions`
or create a new token and stop using the old one.

## 2. Build the Shortcut

In the **Shortcuts** app, tap **+** and add these actions in order:

1. **Shortcut details** (the ⓘ / settings button): turn on **Show in Share Sheet** and set
   *Receives* to **URLs** (and Safari web pages). Name it `JobRadar`.
2. **Get URLs from Input** (input: *Shortcut Input*).
3. **Get Clipboard**.
4. **Get Contents of URL**:
   - URL: `https://<your-domain>/api/linkedin`
   - Method: **POST**
   - Headers: `Authorization` = `Bearer <the token from step 1>`
   - Request Body: **JSON**, with two **Text** fields:
     - `url` = *URLs* (the variable from action 2)
     - `text` = *Clipboard* (the variable from action 3)
5. **Get Dictionary Value**: key `job` from *Contents of URL*.
6. **Show Notification**: `Saved: ` + *Dictionary Value → title* + ` at ` +
   *Dictionary Value → company_name*.

## 3. Use it

1. Open a job in the LinkedIn app, tap **Show more**, select the description and **Copy**
   (or select all the text on the page).
2. Tap **Share → JobRadar**.
3. You get "Saved: Software Engineer at Acme". The job appears in JobRadar with
   `source = linkedin_manual`. Sharing the same job again updates it instead of adding a copy.

If the same job is also on the company's own job board (Greenhouse, Lever, Ashby…), JobRadar keeps the
company's copy as the main one and marks the LinkedIn copy as its duplicate.

## Errors you may see

| Status | Meaning |
|---|---|
| 401 | Wrong or expired token. Create a new one (step 1). |
| 422 | The link isn't a `linkedin.com/jobs/...` link, or the copied text is shorter than 50 characters (copy the description first). |
| 502 | The LLM couldn't read the text. Try again in a minute. |
| 503 | This month's LLM budget (`LLM_MONTHLY_BUDGET_USD`) is used up. |

## Test it without a phone

```sh
curl -X POST http://localhost:8000/api/linkedin \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"url": "https://www.linkedin.com/jobs/view/4012345678/", "text": "<paste the job text>"}'
```
