# Google Drive upload setup (manual / phone-friendly)

Produces ONE Actions secret: `GOOGLE_OAUTH_CREDENTIALS_JSON`.
`GDRIVE_FOLDER_ID` is already set: `1dRa5VJ5WdqnwpUgWs4ZHYHn9cKrfQFji`

Uses the OAuth **device flow** — no local web server, no Python, plain `curl`.
Requires a client of type **TVs and Limited Input devices**.
(A **Desktop app** client will fail with `invalid_client: Invalid client type`.)

## 1. Create the right client type
https://console.cloud.google.com/apis/credentials
Create credentials -> OAuth client ID -> Application type: **TVs and Limited Input devices** -> Create.
Copy the **client ID** and **client secret**.

## 2. Authorization screen
https://console.cloud.google.com/apis/credentials/consent
User type External. Add your exact Gmail under **Test users** -> Save.
Without this every attempt ends in `access_denied` / "Access blocked".
Testing mode expires refresh tokens after ~7 days; click **Publish app** to avoid redoing this.

## 3. Enable the Drive API
https://console.cloud.google.com/apis/library/drive.googleapis.com -> Enable.

## 4. Request a device code
```bash
CID='<client id>'
curl -s -X POST https://oauth2.googleapis.com/device/code \
  -d client_id="$CID" \
  -d scope=https://www.googleapis.com/auth/drive.file | tee dc.json
```
Returns `device_code`, `user_code`, `verification_url`, `interval`.

Use **`drive.file`**, not `drive`. Google's device flow rejects clients asking for
the broad `drive` scope with `invalid_scope`; `drive.file` is the widest scope a
TV/limited-input client can be granted. It only exposes files the app itself
creates, so `scripts/upload_gdrive.py` uploads first and then moves the file into
the target folder (`GDRIVE_FOLDER_ID` must be writable by that account).

## 5. Approve on the phone
Open https://www.google.com/device (or the returned `verification_url`),
enter the `user_code`, sign in with the SAME Gmail as step 2, Allow.

## 6. Exchange the device code for tokens
Rerun until `refresh_token` appears:
```bash
CSEC='<client secret>'
curl -s -X POST https://oauth2.googleapis.com/token \
  -d client_id="$CID" -d client_secret="$CSEC" \
  -d device_code="$(jq -r .device_code dc.json)" \
  -d grant_type=urn:ietf:params:oauth:grant-type:device_code | tee tok.json
```
`authorization_pending` -> wait `interval` seconds, rerun.
`slow_down` -> wait longer.
`access_denied` -> step 2 not saved, or wrong account approved.

## 7. Store the secret
```bash
jq -n --arg c "$CID" --arg s "$CSEC" --arg r "$(jq -r .refresh_token tok.json)" \
  '{type:"authorized_user",client_id:$c,client_secret:$s,refresh_token:$r,
    token_uri:"https://oauth2.googleapis.com/token"}' > authorized_user.json

gh secret set GOOGLE_OAUTH_CREDENTIALS_JSON \
  --repo Kanade1102/HyperOS_OnePlus < authorized_user.json

rm -f authorized_user.json dc.json tok.json
```
Do NOT also set `GOOGLE_OAUTH_REFRESH_TOKEN` — the JSON already contains it.

Verify: `gh secret list --repo Kanade1102/HyperOS_OnePlus`

## Alternative: Pixeldrain (zero OAuth)
https://pixeldrain.com/user/api_keys -> copy key
```bash
gh secret set PIXELDRAIN_API_KEY --repo Kanade1102/HyperOS_OnePlus --body '<key>'
```
`upload_pixeldrain` already defaults to true; the share URL appears in the Actions step summary.

## Failure decoder

| Symptom | Cause | Fix |
|---|---|---|
| `access_denied` / "Access blocked" | Gmail missing from Test users, or Workspace/org project | step 2, or use a personal-Gmail project |
| `invalid_client` "Invalid client type" | client is Desktop/Web, not TV | step 1 |
| `invalid_scope` on device/code | asked for `drive` instead of `drive.file` | step 4 |
| `invalid_grant` repeatedly | device code expired (~30 min) | redo step 4 |
| uploads fail after ~7 days | app in Testing | Publish app (step 2) |
| Drive 404 on upload | folder not owned/shared with the account | share folder with the same Gmail |

## Verify the secrets without a full build
Actions -> **Drive credential check** -> Run workflow. It uploads a tiny probe
file through the same `scripts/upload_gdrive.py` and prints the resulting URL.
