#!/usr/bin/env python3
"""
Garmin Connect Personal API Daily Sync Script (zero external dependencies).

Authenticates via Garmin's official Personal API:
  1. POST https://personal.connectapi.garmin.com/personalapitoken-service/personal-api/personal-api-key/token
     with header: Authorization: ApiKey <GARMIN_PERSONAL_API_KEY>
     (returns a 24-hour JWT Bearer token as plain text)
  2. GET  https://personal.connectapi.garmin.com/activitylist-service/activities/search/activities
     with header: Authorization: Bearer <token>

Privacy & Safety:
  - Never prints or logs API keys or Bearer tokens.
  - Discards GPS coordinates and location metadata from API responses.
  - Strips administrative location prefixes from activity titles via sanitize_title().
  - Merges new running activities into Activities.csv and rebuilds data.js via update_dashboard.py.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from update_dashboard import BASE_DIR, CSV_PATH, build_dashboard, sanitize_title

DEFAULT_BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
ACTIVITIES_PATH = "/activitylist-service/activities/search/activities"

CSV_HEADERS = [
    "活動類型",
    "日期",
    "我的最愛",
    "標題",
    "距離",
    "卡路里",
    "時間",
    "平均心率",
    "最大心率",
    "有氧訓練效果",
    "平均步頻",
    "最高步頻",
    "平均配速",
    "最佳配速",
    "總爬升",
    "總下降",
    "平均步幅",
    "平均坡度校正配速",
    "Normalized Power® (NP®)",
    "Training Stress Score®",
    "平均功率",
    "最大功率",
    "步數",
    "減壓",
    "最佳圈耗時",
    "圈數",
    "平均呼吸速率",
    "最小呼吸速率",
    "最大呼吸速率",
    "移動時間",
    "經過時間",
    "最低海拔",
    "最高海拔",
]

RUNNING_TYPE_KEYS = {
    "running",
    "treadmill_running",
    "street_running",
    "track_running",
    "trail_running",
    "indoor_running",
    "ultra_run",
    "virtual_run",
    "obstacle_run",
}


def _http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str],
    timeout: float = 30.0,
    max_retries: int = 3,
) -> bytes:
    """Execute an HTTP request with retry/backoff on transient 429/5xx errors."""
    last_err: Exception | None = None
    for attempt in range(max_retries):
        req = urllib.request.Request(url, data=(b"" if method == "POST" else None), headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504) and attempt + 1 < max_retries:
                retry_after = e.headers.get("Retry-After")
                wait_s = float(retry_after) if (retry_after and retry_after.isdigit()) else (2 ** attempt) * 2
                print(f"[Garmin API] HTTP {e.code}, retrying in {wait_s:.0f}s...", file=sys.stderr)
                time.sleep(min(wait_s, 30.0))
                continue
            # Never echo request headers or secrets in error messages
            body_preview = ""
            try:
                body_preview = e.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            raise RuntimeError(f"Garmin API {method} failed with HTTP {e.code}: {body_preview}") from None
        except urllib.error.URLError as e:
            last_err = e
            if attempt + 1 < max_retries:
                wait_s = (2 ** attempt) * 2
                print(f"[Garmin API] Network error, retrying in {wait_s}s...", file=sys.stderr)
                time.sleep(wait_s)
                continue
            raise RuntimeError(f"Garmin API {method} network error: {e.reason}") from None
    raise RuntimeError(f"Garmin API {method} failed after {max_retries} attempts: {last_err}")


def obtain_bearer_token(api_key: str, base_url: str = DEFAULT_BASE_URL) -> str:
    """Exchange a Garmin Personal API Key for a 24-hour JWT Bearer token."""
    url = f"{base_url.rstrip('/')}{TOKEN_PATH}"
    raw = _http_request(
        url,
        method="POST",
        headers={
            "Authorization": f"ApiKey {api_key.strip()}",
            "Accept": "text/plain, application/json",
            "User-Agent": "garmin-running-dashboard-sync/1.0",
        },
    ).decode("utf-8").strip()

    if not raw:
        raise RuntimeError("Garmin token endpoint returned an empty response.")

    # Official Personal API returns bare JWT plain text ("eyJ..."),
    # but handle JSON wrapper gracefully if Garmin ever wraps it.
    if raw.startswith("{"):
        parsed = json.loads(raw)
        token = parsed.get("access_token") or parsed.get("token") or ""
        if not token:
            raise RuntimeError("Garmin token JSON response did not contain a token field.")
        return str(token).strip()

    return raw.strip('"')


def fetch_activities(
    bearer_token: str,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 50,
    max_pages: int = 10,
    base_url: str = DEFAULT_BASE_URL,
) -> list[dict]:
    """Fetch summarized activities (paginated) from Garmin Personal API."""
    all_items: list[dict] = []
    page_size = max(1, min(limit, 50))
    start = 0

    for _ in range(max_pages):
        params: dict[str, str | int] = {"start": start, "limit": page_size}
        if start_date:
            params["startDate"] = start_date
        if end_date:
            params["endDate"] = end_date

        qs = urllib.parse.urlencode(params)
        url = f"{base_url.rstrip('/')}{ACTIVITIES_PATH}?{qs}"
        raw = _http_request(
            url,
            method="GET",
            headers={
                "Authorization": f"Bearer {bearer_token}",
                "Accept": "application/json",
                "User-Agent": "garmin-running-dashboard-sync/1.0",
            },
        )
        if not raw:
            break

        payload = json.loads(raw.decode("utf-8"))
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items = None
            for key in ("activityList", "activities", "items", "data"):
                if isinstance(payload.get(key), list):
                    items = payload[key]
                    break
            if items is None:
                items = []
        else:
            items = []

        if not items:
            break

        all_items.extend(items)
        if len(items) < page_size:
            break
        start += len(items)
        time.sleep(0.5)

    return all_items


def _normalize_dt(raw_dt: str | None) -> str | None:
    if not raw_dt:
        return None
    s = str(raw_dt).strip().replace("T", " ")
    # Drop fractional seconds or timezone suffix if present
    if "." in s:
        s = s.split(".", 1)[0]
    if s.endswith("Z"):
        s = s[:-1]
    if len(s) >= 19:
        s = s[:19]
    try:
        datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        return s
    except ValueError:
        return None


def _fmt_hms(seconds: float | int | None) -> str:
    if seconds is None:
        return "--"
    try:
        sec = int(round(float(seconds)))
    except (TypeError, ValueError):
        return "--"
    if sec < 0:
        return "--"
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _fmt_pace_from_speed(speed_mps: float | None) -> str:
    if speed_mps is None:
        return "--"
    try:
        sp = float(speed_mps)
    except (TypeError, ValueError):
        return "--"
    if sp <= 0.1:
        return "--"
    sec_per_km = 1000.0 / sp
    m = int(sec_per_km // 60)
    s = int(round(sec_per_km % 60))
    if s == 60:
        m += 1
        s = 0
    return f"{m}:{s:02d}"


def _fmt_int(val: float | int | None, *, comma: bool = False) -> str:
    if val is None:
        return "--"
    try:
        n = int(round(float(val)))
    except (TypeError, ValueError):
        return "--"
    return f"{n:,}" if comma else str(n)


def _fmt_float(val: float | int | None, decimals: int = 1, default: str = "--") -> str:
    if val is None:
        return default
    try:
        return f"{float(val):.{decimals}f}"
    except (TypeError, ValueError):
        return default


def _is_running_activity(act: dict) -> bool:
    at = act.get("activityType")
    type_key = ""
    if isinstance(at, dict):
        type_key = str(at.get("typeKey") or "").lower()
    elif isinstance(at, str):
        type_key = at.lower()
    if type_key in RUNNING_TYPE_KEYS or "running" in type_key or "run" == type_key:
        return True
    return False


def activity_to_csv_row(act: dict) -> dict[str, str] | None:
    """Convert a Garmin Personal API activity JSON dict into a sanitized Activities.csv row."""
    if not _is_running_activity(act):
        return None

    dt_str = _normalize_dt(act.get("startTimeLocal") or act.get("startTimeGMT"))
    if not dt_str:
        return None

    dist_m = act.get("distance")
    dist_km = (float(dist_m) / 1000.0) if dist_m is not None else 0.0
    duration_s = act.get("duration")
    moving_s = act.get("movingDuration")
    elapsed_s = act.get("elapsedDuration")

    avg_speed = act.get("averageSpeed")
    if (avg_speed is None or float(avg_speed) <= 0) and dist_km > 0 and duration_s:
        avg_speed = (dist_km * 1000.0) / float(duration_s)

    max_speed = act.get("maxSpeed")
    gap_speed = act.get("avgGradeAdjustedSpeed")

    # Garmin returns strideLength in centimeters (e.g. 101.2 cm) or occasionally meters (1.01 m)
    stride_raw = act.get("strideLength")
    stride_m = None
    if stride_raw is not None:
        try:
            sv = float(stride_raw)
            stride_m = sv / 100.0 if sv > 5.0 else sv
        except (TypeError, ValueError):
            stride_m = None

    # Sanitize activity title to strip city/district prefixes
    clean_title = sanitize_title(act.get("activityName") or "跑步")

    return {
        "活動類型": "跑步",
        "日期": dt_str,
        "我的最愛": "true" if act.get("favorite") else "false",
        "標題": clean_title,
        "距離": f"{dist_km:.2f}",
        "卡路里": _fmt_int(act.get("calories")),
        "時間": _fmt_hms(duration_s),
        "平均心率": _fmt_int(act.get("averageHR")),
        "最大心率": _fmt_int(act.get("maxHR")),
        "有氧訓練效果": _fmt_float(act.get("aerobicTrainingEffect"), 1),
        "平均步頻": _fmt_int(act.get("averageRunningCadenceInStepsPerMinute")),
        "最高步頻": _fmt_int(act.get("maxRunningCadenceInStepsPerMinute")),
        "平均配速": _fmt_pace_from_speed(avg_speed),
        "最佳配速": _fmt_pace_from_speed(max_speed),
        "總爬升": _fmt_int(act.get("elevationGain")),
        "總下降": _fmt_int(act.get("elevationLoss")),
        "平均步幅": _fmt_float(stride_m, 2),
        "平均坡度校正配速": _fmt_pace_from_speed(gap_speed),
        "Normalized Power® (NP®)": _fmt_int(act.get("normPower")),
        "Training Stress Score®": _fmt_float(act.get("trainingStressScore"), 1, default="0.0"),
        "平均功率": _fmt_int(act.get("avgPower")),
        "最大功率": _fmt_int(act.get("maxPower")),
        "步數": _fmt_int(act.get("steps"), comma=True),
        "減壓": "否",
        "最佳圈耗時": "--",
        "圈數": _fmt_int(act.get("lapCount")),
        "平均呼吸速率": _fmt_int(act.get("avgRespirationRate")),
        "最小呼吸速率": _fmt_int(act.get("minRespirationRate")),
        "最大呼吸速率": _fmt_int(act.get("maxRespirationRate")),
        "移動時間": _fmt_hms(moving_s if moving_s is not None else duration_s),
        "經過時間": _fmt_hms(elapsed_s if elapsed_s is not None else duration_s),
        "最低海拔": _fmt_int(act.get("minElevation")),
        "最高海拔": _fmt_int(act.get("maxElevation")),
    }


def merge_into_csv(new_rows: list[dict[str, str]], csv_path: Path = CSV_PATH) -> tuple[int, int]:
    """Merge new activity rows into Activities.csv (keyed by 日期), sorted newest-first."""
    by_dt: dict[str, dict[str, str]] = {}
    if csv_path.exists():
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                dt_str = (row.get("日期") or "").strip()
                if not dt_str:
                    continue
                normalized = {h: (row.get(h) or "--").strip() for h in CSV_HEADERS}
                normalized["標題"] = sanitize_title(normalized["標題"])
                by_dt[dt_str] = normalized

    added = 0
    updated = 0
    for row in new_rows:
        dt_str = row["日期"]
        if dt_str not in by_dt:
            by_dt[dt_str] = row
            added += 1
        else:
            existing = by_dt[dt_str]
            merged = dict(existing)
            for h in CSV_HEADERS:
                new_val = row.get(h, "--")
                # Do not overwrite an existing populated metric with "--"
                if new_val != "--" or existing.get(h, "--") == "--":
                    merged[h] = new_val
            if merged != existing:
                by_dt[dt_str] = merged
                updated += 1

    if added > 0 or updated > 0 or not csv_path.exists():
        sorted_rows = sorted(by_dt.values(), key=lambda r: r["日期"], reverse=True)
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
            writer.writeheader()
            writer.writerows(sorted_rows)

    return added, updated


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync running activities from Garmin Connect Personal API.")
    parser.add_argument("--days", type=int, default=30, help="Lookback window in days (default: 30; 0 = full search)")
    parser.add_argument("--limit", type=int, default=50, help="Page size per API call (default: 50)")
    parser.add_argument("--max-pages", type=int, default=10, help="Max pagination pages to fetch (default: 10)")
    parser.add_argument("--force-rebuild", action="store_true", help="Rebuild data.js even if no activities changed")
    parser.add_argument(
        "--from-json",
        type=Path,
        default=None,
        help="Optional local JSON file (for offline testing without calling Garmin API)",
    )
    args = parser.parse_args()

    if args.from_json:
        raw_activities = json.loads(args.from_json.read_text(encoding="utf-8"))
        if isinstance(raw_activities, dict):
            raw_activities = raw_activities.get("activityList") or raw_activities.get("activities") or []
    else:
        api_key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
        if not api_key:
            print(
                "ERROR: Environment variable GARMIN_PERSONAL_API_KEY is not set.\n"
                "Add it in GitHub: Settings -> Secrets and variables -> Actions -> New repository secret.",
                file=sys.stderr,
            )
            return 1

        base_url = os.environ.get("GARMIN_PERSONAL_API_BASE_URL", DEFAULT_BASE_URL)
        # Use Taiwan time (UTC+8) as reference date so late-night runs are always included
        today_tw = datetime.now(timezone(timedelta(hours=8))).date()
        end_date = (today_tw + timedelta(days=1)).isoformat()
        start_date = (today_tw - timedelta(days=args.days)).isoformat() if args.days > 0 else None

        print(f"[Garmin Sync] Requesting Bearer token from {base_url}...")
        token = obtain_bearer_token(api_key, base_url=base_url)

        print(f"[Garmin Sync] Fetching activities (startDate={start_date or 'ALL'}, endDate={end_date})...")
        raw_activities = fetch_activities(
            token,
            start_date=start_date,
            end_date=end_date,
            limit=args.limit,
            max_pages=args.max_pages,
            base_url=base_url,
        )

    print(f"[Garmin Sync] Retrieved {len(raw_activities)} total activities from Garmin.")
    converted = [r for a in raw_activities if (r := activity_to_csv_row(a)) is not None]
    print(f"[Garmin Sync] Filtered {len(converted)} running activities (sanitized).")

    added, updated = merge_into_csv(converted, CSV_PATH)
    print(f"[Garmin Sync] Activities.csv merged: +{added} new, ~{updated} updated.")

    if added > 0 or updated > 0 or args.force_rebuild:
        build_dashboard()
    else:
        print("[Garmin Sync] No new or updated running activities; skipping data.js rebuild.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
