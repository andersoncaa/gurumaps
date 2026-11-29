# Strava → Guru Maps GeoJSON Pipeline

Automatically fetches new Strava activities and appends them to the Guru Maps overlay files.

## Files

| File | Purpose |
|------|---------|
| `strava/strava_update.py` | Main script — fetches activities from Strava API, converts to GeoJSON |
| `.github/workflows/strava_update.yml` | GitHub Action — runs the script weekly and commits changes |

## One-time Setup

### 1. Get Your Strava API Credentials

1. Go to [https://www.strava.com/settings/api](https://www.strava.com/settings/api)
2. Create an application (name/description can be anything, e.g. "Guru Maps Sync")
3. Note your **Client ID** and **Client Secret**

### 2. Get a Refresh Token

You need to do a one-time OAuth flow to get a refresh token with `activity:read_all` scope.

Paste this URL into your browser (replace `YOUR_CLIENT_ID`):

```
https://www.strava.com/oauth/authorize?client_id=YOUR_CLIENT_ID&response_type=code&redirect_uri=http://localhost&approval_prompt=force&scope=activity:read_all
```

After authorizing, you'll be redirected to a URL like:
```
http://localhost/?state=&code=XXXXXXXXXX&scope=read,activity:read_all
```

Copy the `code` value, then run this curl command (replace the placeholders):

```bash
curl -X POST https://www.strava.com/oauth/token \
  -d client_id=YOUR_CLIENT_ID \
  -d client_secret=YOUR_CLIENT_SECRET \
  -d code=YOUR_CODE \
  -d grant_type=authorization_code
```

The response JSON contains `"refresh_token"` — copy that value.

### 3. Add GitHub Secrets

In your GitHub repo: **Settings → Secrets and variables → Actions → New repository secret**

Add these three secrets:

| Secret Name            | Value                         |
| ---------------------- | ----------------------------- |
| `STRAVA_CLIENT_ID`     | Your Strava app Client ID     |
| `STRAVA_CLIENT_SECRET` | Your Strava app Client Secret |
| `STRAVA_REFRESH_TOKEN` | The refresh token from step 2 |

### 4. Push the Files

Add these files to your repo and push:

```bash
git add strava/strava_update.py .github/workflows/strava_update.yml strava/README.md
git commit -m "Add Strava API pipeline"
git push
```

## Running Manually

Trigger from GitHub: **Actions → Update Strava GeoJSON Overlays → Run workflow**

Or run locally (with the env vars set):

```bash
export STRAVA_CLIENT_ID=...
export STRAVA_CLIENT_SECRET=...
export STRAVA_REFRESH_TOKEN=...
python strava/strava_update.py
```

## Schedule

The GitHub Action runs every **Sunday at 6:00 AM Mountain Time**. You can change the schedule by editing the `cron` line in `.github/workflows/strava_update.yml`.

## What Gets Updated

| File | Activities included |
|------|-------------------|
| `Run2026.geojson` | Runs from 2026 onward |
| `Bike2015-2025.geojson` | Rides from 2015 onward |

Indoor activities with no GPS are automatically skipped. Duplicates are detected by activity ID and never added twice.

## Notes

- The script uses the Strava API's activity list + GPS streams endpoints
- Access tokens are refreshed automatically each run — the refresh token is long-lived
- If the refresh token ever expires (Strava deactivates it after ~6 months of no use), redo step 2
