#!/usr/bin/env python3
"""
strava_export_csv.py
--------------------
Recreates Strava's activities.csv export using the Strava API.
Much faster than downloading the full 10GB archive.

Produces activities.csv with the same columns as the official export,
populated from what the API provides. Some columns (weather, photos/media)
are not available via the API and will be left blank.

Usage:
    python strava_export_csv.py

Required environment variables:
    STRAVA_CLIENT_ID
    STRAVA_CLIENT_SECRET
    STRAVA_REFRESH_TOKEN

Output:
    activities.csv  (in current directory)

To update an existing file (append only new activities):
    python strava_export_csv.py --update
"""

import csv
import os
import sys
import time
import argparse
from datetime import datetime, timezone

import requests

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

STRAVA_TOKEN_URL      = "https://www.strava.com/oauth/token"
STRAVA_ACTIVITIES_URL = "https://www.strava.com/api/v3/athlete/activities"
STRAVA_DETAIL_URL     = "https://www.strava.com/api/v3/activities/{id}"

OUTPUT_FILE = "activities.csv"

# All 103 columns from the official Strava export, in order.
# Columns the API cannot fill are included but left blank.
COLUMNS = [
    "Activity ID",
    "Activity Date",
    "Activity Name",
    "Activity Type",
    "Activity Description",
    "Elapsed Time",
    "Distance",
    "Max Heart Rate",
    "Relative Effort",
    "Commute",
    "Activity Private Note",
    "Activity Gear",
    "Filename",
    "Athlete Weight",
    "Bike Weight",
    "Elapsed Time",        # duplicate col name in official export
    "Moving Time",
    "Distance",            # duplicate col name in official export (metres)
    "Max Speed",
    "Average Speed",
    "Elevation Gain",
    "Elevation Loss",
    "Elevation Low",
    "Elevation High",
    "Max Grade",
    "Average Grade",
    "Average Positive Grade",
    "Average Negative Grade",
    "Max Cadence",
    "Average Cadence",
    "Max Heart Rate",      # duplicate
    "Average Heart Rate",
    "Max Watts",
    "Average Watts",
    "Calories",
    "Max Temperature",
    "Average Temperature",
    "Relative Effort",     # duplicate
    "Total Work",
    "Number of Runs",
    "Uphill Time",
    "Downhill Time",
    "Other Time",
    "Perceived Exertion",
    "Type",
    "Start Time",
    "Weighted Average Power",
    "Power Count",
    "Prefer Perceived Exertion",
    "Perceived Relative Effort",
    "Commute",             # duplicate
    "Total Weight Lifted",
    "From Upload",
    "Grade Adjusted Distance",
    "Weather Observation Time",   # not available via API
    "Weather Condition",          # not available via API
    "Weather Temperature",        # not available via API
    "Apparent Temperature",       # not available via API
    "Dewpoint",                   # not available via API
    "Humidity",                   # not available via API
    "Weather Pressure",           # not available via API
    "Wind Speed",                 # not available via API
    "Wind Gust",                  # not available via API
    "Wind Bearing",               # not available via API
    "Precipitation Intensity",    # not available via API
    "Sunrise Time",               # not available via API
    "Sunset Time",                # not available via API
    "Moon Phase",                 # not available via API
    "Bike",
    "Gear",
    "Precipitation Probability",  # not available via API
    "Precipitation Type",         # not available via API
    "Cloud Cover",                # not available via API
    "Weather Visibility",         # not available via API
    "UV Index",                   # not available via API
    "Weather Ozone",              # not available via API
    "Jump Count",
    "Total Grit",
    "Average Flow",
    "Flagged",
    "Average Elapsed Speed",
    "Dirt Distance",
    "Newly Explored Distance",
    "Newly Explored Dirt Distance",
    "Activity Count",
    "Total Steps",
    "Carbon Saved",
    "Pool Length",
    "Training Load",
    "Intensity",
    "Average Grade Adjusted Pace",
    "Timer Time",
    "Total Cycles",
    "Recovery",
    "With Pet",
    "Competition",
    "Long Run",
    "For a Cause",
    "With Kid",
    "Downhill Distance",
    "Total Sets",
    "Total Reps",
    "Media",
]


# ---------------------------------------------------------------------------
# AUTH
# ---------------------------------------------------------------------------

def refresh_access_token(client_id, client_secret, refresh_token):
    resp = requests.post(STRAVA_TOKEN_URL, data={
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    })
    resp.raise_for_status()
    data = resp.json()
    print(f"Access token refreshed, expires {datetime.fromtimestamp(data['expires_at'])}")
    return data["access_token"]


# ---------------------------------------------------------------------------
# FETCH
# ---------------------------------------------------------------------------

def fetch_all_activities(access_token, after_epoch=None):
    """Fetch the activity list (summary fields only, no GPS streams)."""
    headers = {"Authorization": f"Bearer {access_token}"}
    activities = []
    page = 1
    while True:
        params = {"per_page": 100, "page": page}
        if after_epoch:
            params["after"] = int(after_epoch)
        resp = requests.get(STRAVA_ACTIVITIES_URL, headers=headers, params=params)
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        activities.extend(batch)
        print(f"  Page {page}: {len(batch)} activities (total so far: {len(activities)})")
        page += 1
        time.sleep(0.3)
    return activities


def fetch_detail(access_token, activity_id):
    """Fetch the detailed activity record (has fields not in the list endpoint)."""
    headers = {"Authorization": f"Bearer {access_token}"}
    url = STRAVA_DETAIL_URL.format(id=activity_id)
    resp = requests.get(url, headers=headers)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# CONVERSION
# ---------------------------------------------------------------------------

def fmt_date(iso_str):
    """Convert ISO date string to Strava's export format: 'Sep 29, 2026, 12:07:50 PM'"""
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%b %-d, %Y, %-I:%M:%S %p")
    except Exception:
        return iso_str


def activity_to_row(summary, detail):
    """
    Map a Strava activity (summary + detail dict) to a CSV row dict.
    Uses summary fields where available; detail fills in the rest.
    detail may be None if the detail fetch failed.
    """
    d = detail or summary  # fall back to summary if detail missing

    activity_id  = str(summary.get("id", ""))
    start_date   = summary.get("start_date_local", "")
    sport_type   = summary.get("sport_type", summary.get("type", ""))
    name         = summary.get("name", "")
    description  = d.get("description") or ""

    # Gear
    gear_name = ""
    gear_id   = ""
    if d.get("gear"):
        gear_name = d["gear"].get("name", "")
        gear_id   = d["gear"].get("id", "")
    elif summary.get("gear_id"):
        gear_id = summary["gear_id"]

    # Units: Strava API returns metres and m/s; CSV export uses mixed units
    dist_m       = summary.get("distance", 0) or 0          # metres
    dist_mi      = dist_m / 1609.344                         # miles (col 7)
    elapsed_sec  = summary.get("elapsed_time", 0) or 0
    moving_sec   = summary.get("moving_time", 0) or 0
    max_speed    = summary.get("max_speed", "") or ""        # m/s
    avg_speed    = summary.get("average_speed", "") or ""    # m/s
    elev_gain    = summary.get("total_elevation_gain", "") or ""  # metres
    elev_loss    = d.get("total_elevation_loss", "") or ""
    elev_low     = d.get("elev_low", "") or ""
    elev_high    = d.get("elev_high", "") or ""
    max_grade    = d.get("segment_efforts") and ""  # not in standard endpoint
    avg_grade    = ""  # not easily available

    max_hr       = summary.get("max_heartrate", "") or ""
    avg_hr       = summary.get("average_heartrate", "") or ""
    max_watts    = d.get("max_watts", "") or ""
    avg_watts    = summary.get("average_watts", "") or ""
    calories     = d.get("calories", "") or ""
    avg_temp     = summary.get("average_temp", "") or ""
    suffer_score = summary.get("suffer_score", "") or ""    # = Relative Effort
    kudos        = summary.get("kudos_count", "") or ""
    commute      = "true" if summary.get("commute") else "false"
    flagged      = "true" if summary.get("flagged") else "false"
    from_upload  = "true" if summary.get("upload_id") else "false"
    manual       = summary.get("manual", False)

    # Cadence
    max_cadence  = d.get("max_cadence", "") or ""
    avg_cadence  = summary.get("average_cadence", "") or ""

    # Power
    weighted_avg_power = d.get("weighted_average_watts", "") or ""
    training_load      = d.get("training_load", "") or ""  # not always present

    # Sport-specific
    total_steps   = d.get("step_count", "") or ""
    pool_length   = d.get("pool_length", "") or ""
    total_cycles  = ""  # not in standard API
    total_sets    = d.get("total_sets", "") or ""
    total_reps    = d.get("total_reps", "") or ""

    # Grade adjusted distance
    grade_adj_dist = d.get("grade_adjusted_distance", "") or ""

    # Average elapsed speed (dist / elapsed)
    avg_elapsed_speed = ""
    if dist_m and elapsed_sec:
        avg_elapsed_speed = round(dist_m / elapsed_sec, 3)

    # Perceived exertion (1-10 scale, user-set)
    perceived_exertion = d.get("perceived_exertion", "") or ""

    # Laps / segments fields we can derive
    competition = "true" if d.get("workout_type") in (1, 12) else ""
    long_run    = "true" if d.get("workout_type") in (2,) else ""

    # Filename: same pattern as archive
    filename = f"activities/{activity_id}.fit.gz" if not manual else ""

    # Build the row in column order — using positional list to handle duplicates
    row = [
        activity_id,                           # Activity ID
        fmt_date(start_date),                  # Activity Date
        name,                                  # Activity Name
        sport_type,                            # Activity Type
        description,                           # Activity Description
        elapsed_sec,                           # Elapsed Time (col 6, seconds)
        round(dist_mi, 2) if dist_mi else "",  # Distance (miles)
        max_hr,                                # Max Heart Rate
        suffer_score,                          # Relative Effort
        commute,                               # Commute
        "",                                    # Activity Private Note (not in API)
        gear_name,                             # Activity Gear
        filename,                              # Filename
        "",                                    # Athlete Weight (not in list endpoint)
        "",                                    # Bike Weight (not in API)
        elapsed_sec,                           # Elapsed Time (duplicate col)
        moving_sec,                            # Moving Time
        round(dist_m, 1) if dist_m else "",   # Distance (metres, duplicate col)
        max_speed,                             # Max Speed (m/s)
        avg_speed,                             # Average Speed (m/s)
        elev_gain,                             # Elevation Gain
        elev_loss,                             # Elevation Loss
        round(float(elev_low), 1) if elev_low != "" else "",   # Elevation Low
        round(float(elev_high), 1) if elev_high != "" else "", # Elevation High
        "",                                    # Max Grade
        "",                                    # Average Grade
        "",                                    # Average Positive Grade
        "",                                    # Average Negative Grade
        max_cadence,                           # Max Cadence
        avg_cadence,                           # Average Cadence
        max_hr,                                # Max Heart Rate (duplicate)
        avg_hr,                                # Average Heart Rate
        max_watts,                             # Max Watts
        avg_watts,                             # Average Watts
        calories,                              # Calories
        "",                                    # Max Temperature
        avg_temp,                              # Average Temperature
        suffer_score,                          # Relative Effort (duplicate)
        "",                                    # Total Work
        "",                                    # Number of Runs
        "",                                    # Uphill Time
        "",                                    # Downhill Time
        "",                                    # Other Time
        perceived_exertion,                    # Perceived Exertion
        sport_type,                            # Type (duplicate of Activity Type)
        start_date,                            # Start Time (ISO)
        weighted_avg_power,                    # Weighted Average Power
        "",                                    # Power Count
        "",                                    # Prefer Perceived Exertion
        "",                                    # Perceived Relative Effort
        commute,                               # Commute (duplicate)
        "",                                    # Total Weight Lifted
        from_upload,                           # From Upload
        grade_adj_dist,                        # Grade Adjusted Distance
        "",                                    # Weather Observation Time
        "",                                    # Weather Condition
        "",                                    # Weather Temperature
        "",                                    # Apparent Temperature
        "",                                    # Dewpoint
        "",                                    # Humidity
        "",                                    # Weather Pressure
        "",                                    # Wind Speed
        "",                                    # Wind Gust
        "",                                    # Wind Bearing
        "",                                    # Precipitation Intensity
        "",                                    # Sunrise Time
        "",                                    # Sunset Time
        "",                                    # Moon Phase
        gear_name if "bike" in sport_type.lower() or "ride" in sport_type.lower() else "",  # Bike
        gear_name,                             # Gear
        "",                                    # Precipitation Probability
        "",                                    # Precipitation Type
        "",                                    # Cloud Cover
        "",                                    # Weather Visibility
        "",                                    # UV Index
        "",                                    # Weather Ozone
        "",                                    # Jump Count
        "",                                    # Total Grit
        "",                                    # Average Flow
        flagged,                               # Flagged
        avg_elapsed_speed,                     # Average Elapsed Speed
        "",                                    # Dirt Distance
        "",                                    # Newly Explored Distance
        "",                                    # Newly Explored Dirt Distance
        "",                                    # Activity Count
        total_steps,                           # Total Steps
        "",                                    # Carbon Saved
        pool_length,                           # Pool Length
        training_load,                         # Training Load
        "",                                    # Intensity
        "",                                    # Average Grade Adjusted Pace
        "",                                    # Timer Time
        total_cycles,                          # Total Cycles
        "",                                    # Recovery
        "",                                    # With Pet
        competition,                           # Competition
        long_run,                              # Long Run
        "",                                    # For a Cause
        "",                                    # With Kid
        "",                                    # Downhill Distance
        total_sets,                            # Total Sets
        total_reps,                            # Total Reps
        "",                                    # Media (photo URLs — not in API)
    ]
    return row


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def load_existing_ids(filepath):
    """Return set of Activity IDs already in an existing CSV."""
    ids = set()
    if not os.path.exists(filepath):
        return ids
    with open(filepath, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        next(reader, None)  # skip header
        for row in reader:
            if row:
                ids.add(row[0].strip())
    return ids


def main():
    parser = argparse.ArgumentParser(description="Export Strava activities to CSV via API")
    parser.add_argument("--update", action="store_true",
                        help="Append only new activities to an existing CSV")
    parser.add_argument("--no-detail", action="store_true",
                        help="Skip per-activity detail fetch (faster, fewer fields)")
    parser.add_argument("--output", default=OUTPUT_FILE,
                        help=f"Output filename (default: {OUTPUT_FILE})")
    args = parser.parse_args()

    client_id     = os.environ.get("STRAVA_CLIENT_ID")
    client_secret = os.environ.get("STRAVA_CLIENT_SECRET")
    refresh_token = os.environ.get("STRAVA_REFRESH_TOKEN")

    if not all([client_id, client_secret, refresh_token]):
        print("ERROR: Set STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET, STRAVA_REFRESH_TOKEN")
        sys.exit(1)

    print("Refreshing access token...")
    access_token = refresh_access_token(client_id, client_secret, refresh_token)

    # In update mode, only fetch activities newer than what we have
    existing_ids = set()
    if args.update and os.path.exists(args.output):
        existing_ids = load_existing_ids(args.output)
        print(f"Update mode: {len(existing_ids)} existing activities in {args.output}")

    print("\nFetching activity list from Strava...")
    all_activities = fetch_all_activities(access_token)
    print(f"Total from API: {len(all_activities)}")

    # Filter to new ones only in update mode
    if args.update:
        new_activities = [a for a in all_activities if str(a["id"]) not in existing_ids]
        print(f"New activities to add: {len(new_activities)}")
    else:
        new_activities = all_activities

    if not new_activities:
        print("Nothing to add.")
        return

    # Write CSV
    write_mode = "a" if (args.update and os.path.exists(args.output)) else "w"
    write_header = write_mode == "w"

    errors = 0
    with open(args.output, write_mode, newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if write_header:
            writer.writerow(COLUMNS)

        for i, summary in enumerate(new_activities, 1):
            aid = summary["id"]
            name = summary.get("name", "")
            detail = None

            if not args.no_detail:
                try:
                    detail = fetch_detail(access_token, aid)
                    time.sleep(0.3)  # stay within rate limits
                except Exception as e:
                    print(f"  WARNING: detail fetch failed for {aid} ({name}): {e}")
                    errors += 1

            try:
                row = activity_to_row(summary, detail)
                writer.writerow(row)
            except Exception as e:
                print(f"  ERROR building row for {aid} ({name}): {e}")
                errors += 1

            if i % 50 == 0 or i == len(new_activities):
                print(f"  Processed {i}/{len(new_activities)} activities...")

    print(f"\nDone. Written to {args.output}")
    print(f"Rows written: {len(new_activities) - errors}")
    if errors:
        print(f"Errors: {errors} (those rows may be incomplete)")

    # Rate limit note
    if not args.no_detail and len(new_activities) > 100:
        print(f"\nNote: {len(new_activities)} detail fetches used API calls.")
        print("Strava allows 100 requests/15 min and 1000/day.")
        print("For large initial exports, run in batches or use --no-detail first.")


if __name__ == "__main__":
    main()
