#!/usr/bin/env python3
"""
strava_update.py
----------------
Fetches new Strava activities via the Strava API and appends them to the
GeoJSON overlay files used by Guru Maps:
  - Run2026.geojson        (activity type: Run, 2026+)
  - Bike2015-2021.geojson  (activity type: Ride, 2015–2021)
  - Bike2022-2025.geojson  (activity type: Ride, 2022–2025)

Usage:
  python strava/strava_update.py

Required environment variables (store as GitHub Secrets):
  STRAVA_CLIENT_ID      - From your Strava API application
  STRAVA_CLIENT_SECRET  - From your Strava API application
  STRAVA_REFRESH_TOKEN  - Long-lived refresh token (see README for how to get this)

The script automatically refreshes the access token each run using the
refresh token, so no manual re-auth is needed after initial setup.
"""

import io
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

# All files are split to stay under GitHub's 25MB web upload limit.
# Runs are split by half-year; rides are split by year range.
GEOJSON_FILES = {
    "Run_early":  "Run2026-Jan-Jun.geojson",   # Jan–Jun 2026
    "Run_late":   "Run2026-Jul-Dec.geojson",   # Jul–Dec 2026
    "Ride_early": "Bike2015-2021.geojson",     # 2015–2021
    "Ride_late":  "Bike2022-2025.geojson",     # 2022–2025
}

# Only append runs from 2026 onward; bikes from 2015 onward
YEAR_CUTOFFS = {
    "Run_early":  2026,
    "Run_late":   2026,
    "Ride_early": 2015,
    "Ride_late":  2022,
}

# Upper month boundary for runs (inclusive); upper year for rides
MONTH_MAX = {
    "Run_early":  6,    # Jan–Jun
    "Run_late":   12,   # Jul–Dec
}

# Upper year boundary (inclusive) — rides above this go to the next file
YEAR_MAX = {
    "Ride_early": 2021,
    "Ride_late":  9999,
}

STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
STRAVA_ACTIVITIES_URL = "https://www.strava.com/api/v3/athlete/activities"
STRAVA_STREAMS_URL = "https://www.strava.com/api/v3/activities/{id}/streams"


# ---------------------------------------------------------------------------
# TOKEN REFRESH
# ---------------------------------------------------------------------------

def refresh_access_token(client_id, client_secret, refresh_token):
    """Exchange refresh token for a new short-lived access token."""
    resp = requests.post(STRAVA_TOKEN_URL, data={
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })
    resp.raise_for_status()
    data = resp.json()
    print(f"Access token refreshed, expires at {datetime.fromtimestamp(data['expires_at'])}")
    return data["access_token"]


# ---------------------------------------------------------------------------
# GEOJSON HELPERS
# ---------------------------------------------------------------------------

def load_geojson(path):
    """Load an existing GeoJSON file, return the FeatureCollection dict."""
    if not os.path.exists(path):
        print(f"  WARNING: {path} not found — will create a new FeatureCollection.")
        return {"type": "FeatureCollection", "features": []}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_existing_ids(geojson):
    """Extract activity IDs already present in a GeoJSON file."""
    ids = set()
    for feat in geojson.get("features", []):
        path = feat.get("properties", {}).get("path", "")
        if path:
            # path looks like "activities/16906601861.fit.gz"
            activity_id = path.split("/")[-1].split(".")[0]
            ids.add(activity_id)
    return ids


def save_geojson(path, data):
    """Write a GeoJSON FeatureCollection back to disk."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    size_mb = os.path.getsize(path) / 1_048_576
    print(f"  Saved {path} ({len(data['features'])} features, {size_mb:.1f} MB)")


# ---------------------------------------------------------------------------
# STRAVA API CALLS
# ---------------------------------------------------------------------------

def fetch_activities(access_token, after_epoch=None, per_page=100):
    """
    Fetch all activities from Strava (paginated).
    after_epoch: Unix timestamp — only return activities after this time.
    """
    headers = {"Authorization": f"Bearer {access_token}"}
    activities = []
    page = 1
    while True:
        params = {"per_page": per_page, "page": page}
        if after_epoch:
            params["after"] = int(after_epoch)
        resp = requests.get(STRAVA_ACTIVITIES_URL, headers=headers, params=params)
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        activities.extend(batch)
        print(f"  Fetched page {page} ({len(batch)} activities)")
        page += 1
        time.sleep(0.5)  # be polite to the API
    return activities


def fetch_gps_stream(access_token, activity_id):
    """
    Fetch latlng + altitude streams for a single activity.
    Returns list of [lon, lat, ele] or [lon, lat] coordinates, or [] if no GPS.
    """
    headers = {"Authorization": f"Bearer {access_token}"}
    url = STRAVA_STREAMS_URL.format(id=activity_id)
    resp = requests.get(url, headers=headers, params={
        "keys": "latlng,altitude",
        "key_by_type": "true",
    })
    if resp.status_code == 404:
        return []
    resp.raise_for_status()
    data = resp.json()

    latlng = data.get("latlng", {}).get("data", [])
    altitude = data.get("altitude", {}).get("data", [])

    if not latlng:
        return []

    coords = []
    for i, (lat, lon) in enumerate(latlng):
        point = [round(lon, 6), round(lat, 6)]
        if altitude and i < len(altitude):
            point.append(round(float(altitude[i]), 1))
        coords.append(point)
    return coords


# ---------------------------------------------------------------------------
# FEATURE BUILDER
# ---------------------------------------------------------------------------

def activity_to_feature(activity, coords):
    """
    Convert a Strava activity dict + coordinate list into a GeoJSON Feature
    matching the schema used in Run2026.geojson / Bike2015-2021.geojson / Bike2022-2025.geojson.
    """
    activity_id = str(activity["id"])
    name = activity.get("name", f"Activity {activity_id}")
    sport = activity.get("sport_type", activity.get("type", "unknown"))

    # Parse start date for display
    start_date = activity.get("start_date_local", "")
    try:
        dt = datetime.fromisoformat(start_date.replace("Z", "+00:00"))
        date_str = dt.strftime("%-m/%d/%Y")
    except Exception:
        date_str = start_date[:10]

    # Distance in miles for the display name
    dist_m = activity.get("distance", 0)
    dist_mi = dist_m / 1609.344
    display_name = f"{name}_{dist_mi:.2f} mi {activity_id} {date_str}"

    activity_type = "running" if sport in ("Run", "TrailRun") else "cycling"

    return {
        "type": "Feature",
        "properties": {
            "name": display_name,
            "cmt": None,
            "desc": None,
            "src": None,
            "link1_href": None,
            "link1_text": None,
            "link1_type": None,
            "link2_href": None,
            "link2_text": None,
            "link2_type": None,
            "number": None,
            "type": activity_type,
            "layer": f"{activity_id} — tracks",
            "path": f"activities/{activity_id}.fit.gz",
        },
        "geometry": {
            "type": "MultiLineString",
            "coordinates": [coords],
        },
    }


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    client_id = os.environ.get("STRAVA_CLIENT_ID")
    client_secret = os.environ.get("STRAVA_CLIENT_SECRET")
    refresh_token = os.environ.get("STRAVA_REFRESH_TOKEN")

    if not all([client_id, client_secret, refresh_token]):
        print("ERROR: Missing STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET, or STRAVA_REFRESH_TOKEN")
        sys.exit(1)

    # Refresh access token
    print("Refreshing Strava access token...")
    access_token = refresh_access_token(client_id, client_secret, refresh_token)

    # Load existing GeoJSON files and collect existing activity IDs
    geojson_data = {}
    existing_ids = {}
    for sport_type, filename in GEOJSON_FILES.items():
        geojson_data[sport_type] = load_geojson(filename)
        existing_ids[sport_type] = get_existing_ids(geojson_data[sport_type])
        print(f"  {filename}: {len(geojson_data[sport_type]['features'])} existing features, "
              f"{len(existing_ids[sport_type])} unique IDs")

    # Fetch all activities from Strava (no date filter — dedup handles it)
    # For efficiency on subsequent runs, you could store the last-run timestamp
    # in a small state file and pass it as after_epoch here.
    print("\nFetching activities from Strava...")
    all_activities = fetch_activities(access_token)
    print(f"Total activities from Strava: {len(all_activities)}")

    # Process each activity
    new_counts = {"Run_early": 0, "Run_late": 0, "Ride_early": 0, "Ride_late": 0}
    skipped_no_gps = 0
    skipped_duplicate = 0
    skipped_wrong_year = 0
    skipped_other_type = 0

    for activity in all_activities:
        sport = activity.get("sport_type", activity.get("type", ""))
        activity_id = str(activity["id"])
        start_date = activity.get("start_date_local", "")

        # Map Strava sport type to our internal key
        # TrailRun is a separate sport_type in the API but we store it with Run
        if sport in ("Run", "TrailRun"):
            # Route to Jan-Jun or Jul-Dec file based on month
            try:
                month = int(start_date[5:7])
            except Exception:
                month = 0
            sport_key = "Run_early" if month <= 6 else "Run_late"
        elif sport == "Ride":
            # Determine which bike file based on year
            try:
                year = int(start_date[:4])
            except Exception:
                year = 0
            sport_key = "Ride_early" if year <= 2021 else "Ride_late"
        else:
            skipped_other_type += 1
            continue

        # Check year cutoff
        try:
            year = int(start_date[:4])
        except Exception:
            year = 0
        if year < YEAR_CUTOFFS[sport_key]:
            skipped_wrong_year += 1
            continue

        sport = sport_key  # use the mapped key from here on

        # Skip duplicates
        if activity_id in existing_ids[sport]:
            skipped_duplicate += 1
            continue

        # Fetch GPS stream
        print(f"  Fetching GPS for {sport} '{activity.get('name')}' ({activity_id})...")
        coords = fetch_gps_stream(access_token, activity_id)
        time.sleep(0.3)

        if not coords:
            print(f"    No GPS data — skipping.")
            skipped_no_gps += 1
            continue

        # Build feature and append
        feature = activity_to_feature(activity, coords)
        geojson_data[sport]["features"].append(feature)
        existing_ids[sport].add(activity_id)
        new_counts[sport] += 1
        print(f"    Added: {feature['properties']['name']}")

    # Save updated files — each file saved independently so one error doesn't block others
    print("\nSaving updated GeoJSON files...")
    total_new = sum(new_counts.values())
    save_errors = []
    if total_new == 0:
        print("No new activities to add — files unchanged.")
    else:
        for sport_type, filename in GEOJSON_FILES.items():
            if new_counts.get(sport_type, 0) > 0:
                try:
                    save_geojson(filename, geojson_data[sport_type])
                except Exception as e:
                    print(f"  ERROR saving {filename}: {e}")
                    save_errors.append(filename)

    # Summary
    print(f"""
Summary
-------
New runs (Jan-Jun):    {new_counts['Run_early']}
New runs (Jul-Dec):    {new_counts['Run_late']}
New rides (2015-2021): {new_counts['Ride_early']}
New rides (2022-2025): {new_counts['Ride_late']}
Duplicates:            {skipped_duplicate}
No GPS:                {skipped_no_gps}
Wrong year:            {skipped_wrong_year}
Other types:           {skipped_other_type}
Save errors:           {len(save_errors)} {('— ' + ', '.join(save_errors)) if save_errors else ''}
""")
    if save_errors:
        sys.exit(1)  # signal failure to GitHub Actions if any file failed to save


if __name__ == "__main__":
    main()
