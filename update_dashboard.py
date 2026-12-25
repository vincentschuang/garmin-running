#!/usr/bin/env python3
"""
Garmin Running Progress & Schedule Dashboard Builder
Reads Activities.csv + training_plan.json -> writes data.js for offline index.html
Also prints a concise weekly coaching summary to stdout for AI check-ins.
"""

import csv
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CSV_PATH = BASE_DIR / "Activities.csv"
PLAN_PATH = BASE_DIR / "training_plan.json"
OUT_JS_PATH = BASE_DIR / "data.js"

# Strip administrative location prefixes Garmin automatically prepends (e.g. "某區 - 基礎", "某市 跑步", "X District - Running")
_LOCATION_PREFIX_RE = re.compile(
    r"^(?:(?:[\u4e00-\u9fff]{1,5}(?:市|縣|區|鄉|鎮|里)|[A-Za-z][A-Za-z\s]{1,25}\b(?:City|District|County|Township))\s*(?:[-–—]\s*|\s+))+",
    re.IGNORECASE,
)


def sanitize_title(title):
    if not title:
        return ""
    cleaned = _LOCATION_PREFIX_RE.sub("", str(title).strip()).strip()
    return cleaned or "跑步"


def parse_float(v):
    if v is None:
        return None
    s = str(v).strip()
    if s in ("", "--"):
        return None
    s = s.replace(",", "").replace("'", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_time_sec(v):
    if v is None:
        return None
    s = str(v).strip()
    if s in ("", "--"):
        return None
    parts = s.split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
    except ValueError:
        return None
    return None


def parse_pace_sec(v):
    if v is None:
        return None
    s = str(v).strip()
    if s in ("", "--"):
        return None
    parts = s.split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
    except ValueError:
        return None
    return None


def fmt_pace(sec):
    if sec is None or sec <= 0:
        return "--"
    m = int(sec // 60)
    s = int(round(sec % 60))
    if s == 60:
        m += 1
        s = 0
    return f"{m}:{s:02d}"


def fmt_hms(sec):
    if sec is None or sec <= 0:
        return "--"
    sec = int(round(sec))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def classify_title(title):
    if "閾值" in title:
        return "threshold"
    if "節奏" in title:
        return "tempo"
    if any(k in title for k in ("速度", "間歇", "無氧", "衝刺")):
        return "speed"
    if "基礎" in title:
        return "base"
    if "恢復" in title:
        return "recovery"
    return "general"


def estimate_hm_sec(runs, max_hr=179):
    """
    Estimate current Half Marathon race capability from recent 90-day valid runs >= 5 km.
    Uses a conservative HR-adjusted equivalent pace model (Riegel + %HRmax reserve)
    so training runs at submaximal effort map realistically to all-out HM race pace.
    """
    if not runs:
        return None
    latest = max(r["dt_obj"] for r in runs)
    cutoff = latest - timedelta(days=90)
    candidates = [
        r for r in runs
        if r["dt_obj"] >= cutoff
        and not r["is_anomaly"]
        and (r["dist"] or 0) >= 5.0
        and r["pace_s"] and 210 <= r["pace_s"] <= 480
        and r["avg_hr"] and r["avg_hr"] >= 120
    ]
    if not candidates:
        return None

    # For each run, estimate HM pace using Heart Rate Reserve (HRR, assuming RHR ~55):
    # A well-trained runner races HM at ~88% of Max HR (~157.5 bpm for max_hr=179).
    rhr = 55.0
    target_hm_hr = max_hr * 0.88  # ~157.5 bpm
    proj_hm_secs = []
    for r in candidates:
        speed = 1000.0 / r["pace_s"]  # m/s
        cur_hrr = max(r["avg_hr"] - rhr, 40.0)
        tgt_hrr = max(target_hm_hr - rhr, 60.0)
        hrr_ratio = min(max(tgt_hrr / cur_hrr, 0.94), 1.25)
        eff_speed_at_dist = speed * (hrr_ratio ** 0.65)
        est_time_at_dist = (r["dist"] * 1000.0) / eff_speed_at_dist
        hm_sec = est_time_at_dist * ((21.0975 / r["dist"]) ** 1.06)
        proj_hm_secs.append(hm_sec)

    # Take the top 25% best recent performances to reflect true fitness rather than easy recovery jogs
    proj_hm_secs.sort()
    k = max(3, int(math.ceil(len(proj_hm_secs) * 0.25)))
    best_slice = proj_hm_secs[:k]
    return int(round(statistics.median(best_slice)))


def load_activities(anomaly_map):
    activities = []
    with open(CSV_PATH, "r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            dt_str = row["日期"].strip()
            dt_obj = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
            date_str = dt_obj.strftime("%Y-%m-%d")
            act_type = row["活動類型"].strip()
            title = sanitize_title(row["標題"].strip())
            dist = parse_float(row["距離"])
            time_s = parse_time_sec(row["時間"])
            avg_hr = parse_float(row["平均心率"])
            max_hr = parse_float(row["最大心率"])
            te = parse_float(row["有氧訓練效果"])
            cad = parse_float(row["平均步頻"])
            pace_s = parse_pace_sec(row["平均配速"])
            best_pace_s = parse_pace_sec(row["最佳配速"])
            gap_s = parse_pace_sec(row["平均坡度校正配速"])
            stride = parse_float(row["平均步幅"])
            ascent = parse_float(row["總爬升"])
            pwr = parse_float(row["平均功率"])
            cal = parse_float(row["卡路里"])
            steps = parse_float(row["步數"])

            anomaly_info = anomaly_map.get(date_str)
            is_run = "跑" in act_type
            auto_anomaly = False
            auto_reason = None
            if is_run:
                if dist is None or dist < 0.5:
                    auto_anomaly = True
                    auto_reason = "距離紀錄過低或為 0 km"
                elif avg_hr is None or avg_hr < 100:
                    auto_anomaly = True
                    auto_reason = "心率感測異常偏低"
                elif pace_s is not None and (pace_s > 600 or pace_s < 180):
                    auto_anomaly = True
                    auto_reason = "配速異常"

            is_anomaly = bool(anomaly_info) or auto_anomaly
            anomaly_reason = (anomaly_info or {}).get("reason") or auto_reason

            ef = None
            if is_run and not is_anomaly and pace_s and avg_hr and avg_hr >= 110 and (dist or 0) >= 1.0:
                ef = round((1000.0 / (pace_s / 60.0)) / avg_hr, 3)

            activities.append({
                "dt_obj": dt_obj,
                "date": date_str,
                "datetime": dt_str,
                "type": act_type,
                "is_run": is_run,
                "title": title,
                "category": classify_title(title) if is_run else "other",
                "dist": round(dist, 2) if dist is not None else 0.0,
                "est_dist": (anomaly_info or {}).get("estimated_km"),
                "time_s": int(round(time_s)) if time_s is not None else 0,
                "avg_hr": round(avg_hr, 1) if avg_hr is not None else None,
                "max_hr": round(max_hr, 1) if max_hr is not None else None,
                "te": round(te, 1) if te is not None else None,
                "cadence": round(cad, 1) if cad is not None else None,
                "pace_s": pace_s,
                "pace": fmt_pace(pace_s),
                "best_pace": fmt_pace(best_pace_s),
                "gap": fmt_pace(gap_s),
                "stride": round(stride, 2) if stride is not None else None,
                "ascent": round(ascent, 1) if ascent is not None else 0.0,
                "pwr": round(pwr, 0) if pwr is not None else None,
                "cal": round(cal, 0) if cal is not None else None,
                "steps": int(steps) if steps is not None else None,
                "ef": ef,
                "is_anomaly": is_anomaly,
                "anomaly_reason": anomaly_reason,
            })

    activities.sort(key=lambda x: x["dt_obj"])
    return activities


def load_existing_dashboard_runs(anomaly_map):
    """Load previously parsed runs from existing data.js so partial Garmin CSV exports (e.g. latest 20 rows) never wipe history."""
    if not OUT_JS_PATH.exists():
        return [], 0
    try:
        txt = OUT_JS_PATH.read_text(encoding="utf-8")
        start = txt.index("{")
        end = txt.rindex("}") + 1
        prev = json.loads(txt[start:end])
    except Exception:
        return [], 0

    prev_runs = []
    for r in prev.get("runs", []):
        dt_str = r.get("datetime")
        if not dt_str:
            continue
        try:
            dt_obj = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        date_str = dt_obj.strftime("%Y-%m-%d")
        anomaly_info = anomaly_map.get(date_str)
        dist = r.get("dist")
        avg_hr = r.get("avg_hr")
        pace_s = r.get("pace_s")
        auto_anomaly = False
        auto_reason = None
        if dist is None or dist < 0.5:
            auto_anomaly = True
            auto_reason = "距離紀錄過低或為 0 km"
        elif avg_hr is None or avg_hr < 100:
            auto_anomaly = True
            auto_reason = "心率感測異常偏低"
        elif pace_s is not None and (pace_s > 600 or pace_s < 180):
            auto_anomaly = True
            auto_reason = "配速異常"

        is_anomaly = bool(anomaly_info) or auto_anomaly
        anomaly_reason = (anomaly_info or {}).get("reason") or auto_reason
        ef = None
        if not is_anomaly and pace_s and avg_hr and avg_hr >= 110 and (dist or 0) >= 1.0:
            ef = round((1000.0 / (pace_s / 60.0)) / avg_hr, 3)

        item = dict(r)
        item["title"] = sanitize_title(item.get("title", ""))
        item["category"] = classify_title(item["title"])
        item["dt_obj"] = dt_obj
        item["is_run"] = True
        item["est_dist"] = (anomaly_info or {}).get("estimated_km")
        item["is_anomaly"] = is_anomaly
        item["anomaly_reason"] = anomaly_reason
        item["ef"] = ef
        prev_runs.append(item)

    prev_total_activities = prev.get("summary", {}).get("total_activities", len(prev_runs))
    return prev_runs, prev_total_activities


def build_dashboard():
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    anomaly_map = {a["date"]: a for a in plan.get("anomalies", [])}
    activities = load_activities(anomaly_map)
    csv_runs = [a for a in activities if a["is_run"]]

    # Preserve historical runs from existing data.js if CSV is a partial export (e.g. latest 20 rows)
    prev_runs, prev_total_activities = load_existing_dashboard_runs(anomaly_map)
    merged_by_dt = {r["datetime"]: r for r in prev_runs}
    new_runs_added = sum(1 for r in csv_runs if r["datetime"] not in merged_by_dt)
    for r in csv_runs:
        merged_by_dt[r["datetime"]] = r
    preserved_old_count = len(merged_by_dt) - len(csv_runs)

    runs = sorted(merged_by_dt.values(), key=lambda x: x["dt_obj"])
    valid_runs = [r for r in runs if not r["is_anomaly"]]
    total_activities_count = (
        len(activities)
        if len(activities) >= prev_total_activities
        else prev_total_activities + new_runs_added
    )

    max_hr_est = plan.get("profile", {}).get("max_hr_est", 179)

    # Monthly stats
    by_month = defaultdict(list)
    for r in runs:
        by_month[r["date"][:7]].append(r)

    monthly = []
    for ym in sorted(by_month.keys()):
        ms = by_month[ym]
        v = [r for r in ms if not r["is_anomaly"]]
        dist_recorded = sum(r["dist"] for r in ms)
        dist_adjusted = sum(r["est_dist"] if (r["dist"] < 0.5 and r["est_dist"]) else r["dist"] for r in ms)
        paces = [r["pace_s"] for r in v if r["pace_s"]]
        hrs = [r["avg_hr"] for r in v if r["avg_hr"]]
        cads = [r["cadence"] for r in v if r["cadence"]]
        efs = [r["ef"] for r in v if r["ef"]]
        tes = [r["te"] for r in v if r["te"]]
        monthly.append({
            "month": ym,
            "runs": len(ms),
            "dist": round(dist_recorded, 1),
            "dist_adjusted": round(dist_adjusted, 1),
            "avg_dist": round(statistics.mean([r["dist"] for r in v]), 2) if v else 0,
            "max_dist": round(max([r["dist"] for r in v]), 2) if v else 0,
            "time_min": round(sum(r["time_s"] for r in ms) / 60.0, 1),
            "avg_pace_s": round(statistics.mean(paces), 1) if paces else None,
            "avg_pace": fmt_pace(statistics.mean(paces)) if paces else "--",
            "avg_hr": round(statistics.mean(hrs), 1) if hrs else None,
            "avg_cadence": round(statistics.mean(cads), 1) if cads else None,
            "avg_te": round(statistics.mean(tes), 2) if tes else None,
            "avg_ef": round(statistics.mean(efs), 3) if efs else None,
        })

    # Weekly stats (last 16 calendar weeks up to current week)
    latest_date = max(r["dt_obj"].date() for r in runs) if runs else datetime.today().date()
    this_monday = latest_date - timedelta(days=latest_date.weekday())
    weekly = []
    for w in range(15, -1, -1):
        ws = this_monday - timedelta(days=7 * w)
        we = ws + timedelta(days=6)
        w_runs = [r for r in runs if ws <= r["dt_obj"].date() <= we]
        w_valid = [r for r in w_runs if not r["is_anomaly"]]
        dist_rec = sum(r["dist"] for r in w_runs)
        dist_adj = sum(r["est_dist"] if (r["dist"] < 0.5 and r["est_dist"]) else r["dist"] for r in w_runs)
        hrs = [r["avg_hr"] for r in w_valid if r["avg_hr"]]
        paces = [r["pace_s"] for r in w_valid if r["pace_s"]]
        efs = [r["ef"] for r in w_valid if r["ef"]]
        quality_cnt = sum(1 for r in w_runs if r["category"] in ("tempo", "threshold", "speed"))
        easy_hr_cnt = sum(1 for r in w_valid if r["avg_hr"] and r["avg_hr"] <= 140)
        grey_hr_cnt = sum(1 for r in w_valid if r["avg_hr"] and 140 < r["avg_hr"] <= 150)
        hard_hr_cnt = sum(1 for r in w_valid if r["avg_hr"] and r["avg_hr"] > 150)
        weekly.append({
            "start": ws.strftime("%Y-%m-%d"),
            "end": we.strftime("%Y-%m-%d"),
            "label": f"{ws.strftime('%m/%d')}",
            "runs": len(w_runs),
            "dist": round(dist_rec, 1),
            "dist_adjusted": round(dist_adj, 1),
            "time_min": round(sum(r["time_s"] for r in w_runs) / 60.0),
            "avg_hr": round(statistics.mean(hrs), 1) if hrs else None,
            "avg_pace": fmt_pace(statistics.mean(paces)) if paces else "--",
            "avg_ef": round(statistics.mean(efs), 3) if efs else None,
            "quality_runs": quality_cnt,
            "hr_easy": easy_hr_cnt,
            "hr_grey": grey_hr_cnt,
            "hr_hard": hard_hr_cnt,
        })

    # HR Zone breakdown (all-time vs recent 30 days)
    cutoff_30 = latest_date - timedelta(days=30)
    recent_30 = [r for r in valid_runs if r["dt_obj"].date() >= cutoff_30]

    def hr_buckets(subset):
        if not subset:
            return {"easy": 0, "grey": 0, "hard": 0, "total": 0}
        e = sum(1 for r in subset if r["avg_hr"] and r["avg_hr"] <= 140)
        g = sum(1 for r in subset if r["avg_hr"] and 140 < r["avg_hr"] <= 150)
        h = sum(1 for r in subset if r["avg_hr"] and r["avg_hr"] > 150)
        return {"easy": e, "grey": g, "hard": h, "total": len(subset)}

    # Match actual runs to schedule days
    runs_by_date = defaultdict(list)
    for r in runs:
        runs_by_date[r["date"]].append({
            "title": r["title"],
            "dist": r["dist"],
            "est_dist": r["est_dist"],
            "time_s": r["time_s"],
            "pace": r["pace"],
            "avg_hr": r["avg_hr"],
            "max_hr": r["max_hr"],
            "te": r["te"],
            "cadence": r["cadence"],
            "is_anomaly": r["is_anomaly"],
            "anomaly_reason": r["anomaly_reason"],
        })

    # Estimated HM capability
    est_hm_sec = estimate_hm_sec(runs, max_hr_est)
    est_10k_sec = int(round(est_hm_sec * ((10.0 / 21.0975) ** 1.06))) if est_hm_sec else None
    est_hm_pace_s = round(est_hm_sec / 21.0975) if est_hm_sec else None

    longest_run = max(valid_runs, key=lambda r: r["dist"]) if valid_runs else None
    fastest_5k_plus = min([r for r in valid_runs if r["dist"] >= 5.0 and r["pace_s"]], key=lambda r: r["pace_s"], default=None)

    first_ef = monthly[0]["avg_ef"] if monthly and monthly[0]["avg_ef"] else None
    latest_ef = monthly[-1]["avg_ef"] if monthly and monthly[-1]["avg_ef"] else None
    ef_gain_pct = round((latest_ef - first_ef) / first_ef * 100, 1) if (first_ef and latest_ef) else 0.0

    # Prepare clean serializable runs (most recent first)
    clean_runs = []
    for r in reversed(runs):
        copy = {k: v for k, v in r.items() if k != "dt_obj"}
        clean_runs.append(copy)

    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "latest_activity_date": latest_date.strftime("%Y-%m-%d"),
        "total_activities": total_activities_count,
        "total_runs": len(runs),
        "total_run_km": round(sum(r["dist"] for r in runs), 1),
        "total_run_km_adjusted": round(sum(r["est_dist"] if (r["dist"] < 0.5 and r["est_dist"]) else r["dist"] for r in runs), 1),
        "first_ef": first_ef,
        "latest_ef": latest_ef,
        "ef_gain_pct": ef_gain_pct,
        "est_hm_sec": est_hm_sec,
        "est_hm_time": fmt_hms(est_hm_sec),
        "est_hm_pace": fmt_pace(est_hm_pace_s),
        "est_10k_time": fmt_hms(est_10k_sec),
        "gap_to_rival_sec": (est_hm_sec - plan["profile"]["rival_net_sec"]) if est_hm_sec else None,
        "longest_run": {
            "date": longest_run["date"],
            "dist": longest_run["dist"],
            "pace": longest_run["pace"],
            "avg_hr": longest_run["avg_hr"],
        } if longest_run else None,
        "fastest_run": {
            "date": fastest_5k_plus["date"],
            "dist": fastest_5k_plus["dist"],
            "pace": fastest_5k_plus["pace"],
            "avg_hr": fastest_5k_plus["avg_hr"],
        } if fastest_5k_plus else None,
        "hr_dist_all": hr_buckets(valid_runs),
        "hr_dist_30d": hr_buckets(recent_30),
        "recent_30d_cadence": round(statistics.mean([r["cadence"] for r in recent_30 if r["cadence"]]), 1) if recent_30 else None,
        "recent_30d_avg_hr": round(statistics.mean([r["avg_hr"] for r in recent_30 if r["avg_hr"]]), 1) if recent_30 else None,
        "this_week": weekly[-1] if weekly else None,
        "prev_week": weekly[-2] if len(weekly) >= 2 else None,
    }

    payload = {
        "summary": summary,
        "plan": plan,
        "monthly": monthly,
        "weekly": weekly,
        "runs": clean_runs,
        "runs_by_date": dict(runs_by_date),
    }

    js_content = (
        "// Auto-generated by update_dashboard.py — do not edit manually.\n"
        "window.DASHBOARD_DATA = "
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + ";\n"
    )
    OUT_JS_PATH.write_text(js_content, encoding="utf-8")

    # Print Weekly Coach Digest to stdout
    print("=== Dashboard Updated Successfully ===")
    if preserved_old_count > 0:
        print(f"[History Merge] CSV had {len(csv_runs)} runs; preserved {preserved_old_count} earlier runs from data.js (total {len(runs)} runs, +{new_runs_added} new).")
    print(f"Output: {OUT_JS_PATH}")
    print(f"Latest activity: {summary['latest_activity_date']} | Total runs: {summary['total_runs']} ({summary['total_run_km_adjusted']} km adj.)")
    print(f"EF Trend: {first_ef} -> {latest_ef} ({ef_gain_pct:+.1f}%)")
    print(f"Estimated 10K: {summary['est_10k_time']} | Estimated HM: {summary['est_hm_time']} ({summary['est_hm_pace']}/km)")
    print(f"Rival (Amber Heard): {plan['profile']['rival_net_time']} ({plan['profile']['rival_pace']}/km) | Gap: {fmt_hms(abs(summary['gap_to_rival_sec'])) if summary['gap_to_rival_sec'] else '--'}")
    tw = summary["this_week"]
    if tw:
        print(f"Latest Week ({tw['start']} ~ {tw['end']}): {tw['runs']} runs, {tw['dist_adjusted']} km, avg pace {tw['avg_pace']}, avg HR {tw['avg_hr']}, Easy/Grey/Hard = {tw['hr_easy']}/{tw['hr_grey']}/{tw['hr_hard']}")
    print("Recent 5 runs:")
    for r in clean_runs[:5]:
        flag = f" [ANOMALY: {r['anomaly_reason']}]" if r["is_anomaly"] else ""
        print(f"  {r['date']} | {r['title']:<14} | {r['dist']:5.2f}km | {r['pace']:>4}/km | HR {r['avg_hr']}/{r['max_hr']} | TE {r['te']} | EF {r['ef']}{flag}")


if __name__ == "__main__":
    build_dashboard()
