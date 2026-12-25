#!/usr/bin/env python3
"""
Garmin FIT Workout Generator for Instinct 2S APAC (and other Garmin watches).
Reads training_plan.json -> generates valid binary .fit workout files (zero external deps).
Optionally deploys generated .fit files to a connected watch's GARMIN/NewFiles folder.
"""

import argparse
import json
import re
import shutil
import struct
import sys
from datetime import date, datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PLAN_PATH = BASE_DIR / "training_plan.json"
OUT_DIR = BASE_DIR / "workouts"

# FIT epoch: 1989-12-31 00:00:00 UTC
FIT_EPOCH = datetime(1989, 12, 31, 0, 0, 0, tzinfo=timezone.utc)

# FIT Base Types
BT_ENUM = 0x00
BT_UINT8 = 0x02
BT_STRING = 0x07
BT_UINT16 = 0x84  # 132
BT_UINT32 = 0x86  # 134
BT_UINT32Z = 0x8C  # 140

# Global Message Numbers
GNUM_FILE_ID = 0
GNUM_WORKOUT = 26
GNUM_WORKOUT_STEP = 27
GNUM_FILE_CREATOR = 49

# Workout Enums
SPORT_RUNNING = 1
SUB_SPORT_GENERIC = 0

DUR_TIME = 0          # value in milliseconds
DUR_DISTANCE = 1      # value in centimeters (m * 100)
DUR_OPEN = 5          # lap button press
DUR_REPEAT_STEPS = 6  # value = start_step_index, target_value = repeat_count

TARGET_HR = 1         # target_value=0 -> custom_low/high = bpm + 100
TARGET_OPEN = 2

INTENSITY_ACTIVE = 0
INTENSITY_REST = 1
INTENSITY_WARMUP = 2
INTENSITY_COOLDOWN = 3
INTENSITY_RECOVERY = 4


def fit_crc(data: bytes) -> int:
    crc_table = (
        0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
    )
    crc = 0
    for b in data:
        tmp = crc_table[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ tmp ^ crc_table[b & 0xF]
        tmp = crc_table[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ tmp ^ crc_table[(b >> 4) & 0xF]
    return crc


def encode_string(text: str, min_len: int = 1) -> bytes:
    raw = text.encode("utf-8") + b"\x00"
    if len(raw) < min_len:
        raw += b"\x00" * (min_len - len(raw))
    return raw


class FitBuilder:
    def __init__(self):
        self.body = bytearray()

    def write_record(self, local_num: int, gnum: int, field_specs):
        """
        field_specs: list of (field_num, base_type, packed_bytes)
        Emits a Definition message followed by a Data message (little-endian).
        """
        # Definition message header: 0x40 | local_num
        self.body.append(0x40 | (local_num & 0x0F))
        self.body.append(0)  # reserved
        self.body.append(0)  # architecture: 0 = little-endian
        self.body.extend(struct.pack("<H", gnum))
        self.body.append(len(field_specs))
        for fnum, btype, raw in field_specs:
            self.body.extend(struct.pack("<BBB", fnum, len(raw), btype))

        # Data message header: local_num
        self.body.append(local_num & 0x0F)
        for _, _, raw in field_specs:
            self.body.extend(raw)

    def build(self) -> bytes:
        data_size = len(self.body)
        # 14-byte FIT header (proto 1.0 = 0x10, profile 21.126 = 21126, matching Instinct 2S native files)
        hdr12 = struct.pack("<BBHI4s", 14, 0x10, 21126, data_size, b".FIT")
        hdr_crc = struct.pack("<H", fit_crc(hdr12))
        payload = hdr12 + hdr_crc + bytes(self.body)
        file_crc = struct.pack("<H", fit_crc(payload))
        return payload + file_crc


def build_workout_fit(name: str, steps: list, serial_number: int) -> bytes:
    fb = FitBuilder()
    now_fit = int((datetime.now(timezone.utc) - FIT_EPOCH).total_seconds())

    # 1. file_id (gnum=0)
    fb.write_record(0, GNUM_FILE_ID, [
        (0, BT_ENUM, struct.pack("<B", 5)),                 # type = workout (5)
        (1, BT_UINT16, struct.pack("<H", 1)),               # manufacturer = garmin (1)
        (2, BT_UINT16, struct.pack("<H", 65534)),           # product = garmin_connect
        (3, BT_UINT32Z, struct.pack("<I", serial_number)),  # unique serial
        (4, BT_UINT32, struct.pack("<I", now_fit)),         # time_created
    ])

    # 2. file_creator (gnum=49)
    fb.write_record(1, GNUM_FILE_CREATOR, [
        (0, BT_UINT16, struct.pack("<H", 1612)),
        (1, BT_UINT8, struct.pack("<B", 0)),
    ])

    # 3. workout (gnum=26)
    wkt_name_bytes = encode_string(name)
    fb.write_record(2, GNUM_WORKOUT, [
        (4, BT_ENUM, struct.pack("<B", SPORT_RUNNING)),
        (5, BT_UINT32Z, struct.pack("<I", 32)),             # capabilities = tcx
        (6, BT_UINT16, struct.pack("<H", len(steps))),
        (8, BT_STRING, wkt_name_bytes),
        (11, BT_ENUM, struct.pack("<B", SUB_SPORT_GENERIC)),
    ])

    # 4. workout_step (gnum=27)
    for idx, step in enumerate(steps):
        if step["kind"] == "repeat":
            fb.write_record(3, GNUM_WORKOUT_STEP, [
                (254, BT_UINT16, struct.pack("<H", idx)),
                (1, BT_ENUM, struct.pack("<B", DUR_REPEAT_STEPS)),
                (2, BT_UINT32, struct.pack("<I", step["start_step"])),
                (4, BT_UINT32, struct.pack("<I", step["repeat_count"])),
            ])
            continue

        fields = [(254, BT_UINT16, struct.pack("<H", idx))]
        if step.get("name"):
            fields.append((0, BT_STRING, encode_string(step["name"])))

        dur_type = step["duration_type"]
        fields.append((1, BT_ENUM, struct.pack("<B", dur_type)))
        if dur_type != DUR_OPEN:
            fields.append((2, BT_UINT32, struct.pack("<I", int(step["duration_value"]))))

        tgt_type = step.get("target_type", TARGET_OPEN)
        fields.append((3, BT_ENUM, struct.pack("<B", tgt_type)))
        if tgt_type == TARGET_HR:
            fields.append((4, BT_UINT32, struct.pack("<I", 0)))  # 0 = custom BPM range
            fields.append((5, BT_UINT32, struct.pack("<I", int(step["hr_low"]) + 100)))
            fields.append((6, BT_UINT32, struct.pack("<I", int(step["hr_high"]) + 100)))
        else:
            fields.append((4, BT_UINT32, struct.pack("<I", 0)))

        fields.append((7, BT_ENUM, struct.pack("<B", step.get("intensity", INTENSITY_ACTIVE))))
        fb.write_record(3, GNUM_WORKOUT_STEP, fields)

    return fb.build()


def parse_hr_range(hr_str: str):
    m = re.search(r"(\d{2,3})\s*[–\-~]\s*(\d{2,3})", hr_str or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    return 130, 140


def parse_strides_count(title: str, notes: str) -> int:
    combined = f"{title} {notes}"
    if "Strides" not in combined and "加速跑" not in combined:
        return 0
    m = re.search(r"(\d+)\s*[×xX]\s*15", combined)
    if m:
        return int(m.group(1))
    return 4


def verify_fit_bytes(raw: bytes) -> dict:
    """Parse back generated FIT bytes and verify CRCs and key messages."""
    hdr_size, proto, prof, data_size = struct.unpack_from("<BBHI", raw, 0)
    assert hdr_size == 14 and raw[8:12] == b".FIT", "Invalid FIT header"
    assert struct.unpack_from("<H", raw, 12)[0] == fit_crc(raw[:12]), "Header CRC mismatch"
    assert struct.unpack_from("<H", raw, len(raw) - 2)[0] == fit_crc(raw[:-2]), "File CRC mismatch"

    pos = hdr_size
    end = hdr_size + data_size
    defs = {}
    base_fmt = {0: "B", 2: "B", 4: "H", 6: "I", 12: "I"}
    summary = {"wkt_name": None, "sport": None, "num_steps": 0, "steps": []}
    while pos < end:
        hdr = raw[pos]; pos += 1
        is_def = bool(hdr & 0x40)
        local = hdr & 0x0F
        if is_def:
            _, arch = struct.unpack_from("<BB", raw, pos); pos += 2
            endian = ">" if arch else "<"
            gnum = struct.unpack_from(endian + "H", raw, pos)[0]; pos += 2
            nf = raw[pos]; pos += 1
            fields = [struct.unpack_from("<BBB", raw, pos + 3 * i) for i in range(nf)]
            pos += 3 * nf
            defs[local] = (gnum, endian, fields)
        else:
            gnum, endian, fields = defs[local]
            vals = {}
            for fnum, fsize, btype in fields:
                chunk = raw[pos:pos + fsize]; pos += fsize
                bt = btype & 0x1F
                if bt == 7:
                    vals[fnum] = chunk.split(b"\x00", 1)[0].decode("utf-8")
                else:
                    ch = base_fmt.get(bt, "B")
                    vals[fnum] = struct.unpack(endian + ch, chunk)[0]
            if gnum == GNUM_WORKOUT:
                summary["wkt_name"] = vals.get(8)
                summary["sport"] = vals.get(4)
                summary["num_steps"] = vals.get(6)
            elif gnum == GNUM_WORKOUT_STEP:
                summary["steps"].append(vals)
    assert summary["num_steps"] == len(summary["steps"]), "Step count mismatch"
    return summary


def make_run_steps(target_km: float, hr_low: int, hr_high: int, strides_n: int):
    """
    Build Instinct-friendly low-HR run steps:
    - Step 0: 1.0 km Warmup (HR 90 .. hr_high) -> avoids annoying "HR too low" beeps while warming up,
      but still alerts if starting too fast.
    - Step 1: (target_km - 1.0) km Active main block (HR hr_low .. hr_high).
      Total distance = exact target_km!
    - Optional Strides (if strides_n > 0):
      - Lap-button gate step ("按計圈跑加速"): if tired, just stop/save after main block;
        if feeling fresh, press LAP to start strides!
      - strides_n x (15s fast stride + 60s walk recovery)
    """
    warmup_km = 1.0 if target_km >= 3.0 else 0.5
    main_km = round(target_km - warmup_km, 2)
    steps = [
        {
            "kind": "step",
            "name": "暖身起跑",
            "duration_type": DUR_DISTANCE,
            "duration_value": int(round(warmup_km * 100000)),
            "target_type": TARGET_HR,
            "hr_low": 90,
            "hr_high": hr_high,
            "intensity": INTENSITY_WARMUP,
        },
        {
            "kind": "step",
            "name": "低心率主段",
            "duration_type": DUR_DISTANCE,
            "duration_value": int(round(main_km * 100000)),
            "target_type": TARGET_HR,
            "hr_low": hr_low,
            "hr_high": hr_high,
            "intensity": INTENSITY_ACTIVE,
        },
    ]

    if strides_n > 0:
        # Gate step: press LAP to enter optional strides, or press STOP to finish cleanly
        steps.append({
            "kind": "step",
            "name": "選配:按圈加速",
            "duration_type": DUR_OPEN,
            "target_type": TARGET_OPEN,
            "intensity": INTENSITY_COOLDOWN,
        })
        stride_start = len(steps)
        steps.append({
            "kind": "step",
            "name": "輕快加速15s",
            "duration_type": DUR_TIME,
            "duration_value": 15000,
            "target_type": TARGET_OPEN,
            "intensity": INTENSITY_ACTIVE,
        })
        steps.append({
            "kind": "step",
            "name": "慢走恢復60s",
            "duration_type": DUR_TIME,
            "duration_value": 60000,
            "target_type": TARGET_OPEN,
            "intensity": INTENSITY_RECOVERY,
        })
        steps.append({
            "kind": "repeat",
            "start_step": stride_start,
            "repeat_count": strides_n,
        })

    return steps


def make_tempo_interval_steps(reps: int, work_min: int, rec_min: int, hr_low: int, hr_high: int):
    """Warmup 10m -> reps x (work_min @ Tempo HR + rec_min easy) -> Cooldown 10m."""
    steps = [
        {
            "kind": "step",
            "name": "暖身10分",
            "duration_type": DUR_TIME,
            "duration_value": 10 * 60 * 1000,
            "target_type": TARGET_HR,
            "hr_low": 90,
            "hr_high": 140,
            "intensity": INTENSITY_WARMUP,
        },
        {
            "kind": "step",
            "name": f"節奏{work_min}分",
            "duration_type": DUR_TIME,
            "duration_value": work_min * 60 * 1000,
            "target_type": TARGET_HR,
            "hr_low": hr_low,
            "hr_high": hr_high,
            "intensity": INTENSITY_ACTIVE,
        },
        {
            "kind": "step",
            "name": f"慢跑休{rec_min}分",
            "duration_type": DUR_TIME,
            "duration_value": rec_min * 60 * 1000,
            "target_type": TARGET_HR,
            "hr_low": 90,
            "hr_high": 140,
            "intensity": INTENSITY_RECOVERY,
        },
        {
            "kind": "repeat",
            "start_step": 1,
            "repeat_count": reps,
        },
        {
            "kind": "step",
            "name": "緩和10分",
            "duration_type": DUR_TIME,
            "duration_value": 10 * 60 * 1000,
            "target_type": TARGET_HR,
            "hr_low": 90,
            "hr_high": 140,
            "intensity": INTENSITY_COOLDOWN,
        },
    ]
    return steps


def make_tempo_steady_steps(work_min: int, hr_low: int, hr_high: int):
    """Warmup 10m -> steady work_min @ Tempo HR -> Cooldown 10m."""
    return [
        {
            "kind": "step",
            "name": "暖身10分",
            "duration_type": DUR_TIME,
            "duration_value": 10 * 60 * 1000,
            "target_type": TARGET_HR,
            "hr_low": 90,
            "hr_high": 140,
            "intensity": INTENSITY_WARMUP,
        },
        {
            "kind": "step",
            "name": f"連續節奏{work_min}分",
            "duration_type": DUR_TIME,
            "duration_value": work_min * 60 * 1000,
            "target_type": TARGET_HR,
            "hr_low": hr_low,
            "hr_high": hr_high,
            "intensity": INTENSITY_ACTIVE,
        },
        {
            "kind": "step",
            "name": "緩和10分",
            "duration_type": DUR_TIME,
            "duration_value": 10 * 60 * 1000,
            "target_type": TARGET_HR,
            "hr_low": 90,
            "hr_high": 140,
            "intensity": INTENSITY_COOLDOWN,
        },
    ]


TEMPO_TEMPLATES = [
    {
        "fname": "tempo_T1_3x5m.fit",
        "name": "T1 節奏3x5分",
        "serial": 2026900101,
        "desc": "10m 暖身 + 3x(5m @ 152-162 / 2m 休) + 10m 緩和 (主段15m)",
        "steps": make_tempo_interval_steps(3, 5, 2, 152, 162),
    },
    {
        "fname": "tempo_T2_3x6m.fit",
        "name": "T2 節奏3x6分",
        "serial": 2026900102,
        "desc": "10m 暖身 + 3x(6m @ 154-164 / 2m 休) + 10m 緩和 (主段18m)",
        "steps": make_tempo_interval_steps(3, 6, 2, 154, 164),
    },
    {
        "fname": "tempo_T3_steady15m.fit",
        "name": "T3 連續節奏15分",
        "serial": 2026900103,
        "desc": "10m 暖身 + 連續 15m @ 152-162 + 10m 緩和 (主段15m)",
        "steps": make_tempo_steady_steps(15, 152, 162),
    },
    {
        "fname": "tempo_T4_steady20m.fit",
        "name": "T4 連續節奏20分",
        "serial": 2026900104,
        "desc": "10m 暖身 + 連續 20m @ 152-162 + 10m 緩和 (主段20m)",
        "steps": make_tempo_steady_steps(20, 152, 162),
    },
]


def format_km(km: float) -> str:
    return f"{int(km)}" if abs(km - round(km)) < 1e-6 else f"{km:g}"


def main():
    parser = argparse.ArgumentParser(description="Generate Garmin FIT workouts from training_plan.json")
    parser.add_argument("--from-date", default=date.today().strftime("%Y-%m-%d"),
                        help="Include running days on or after YYYY-MM-DD (default: today)")
    parser.add_argument("--tempo-only", action="store_true",
                        help="Only generate/deploy the undated reusable Tempo templates")
    parser.add_argument("--include-tempo", action="store_true",
                        help="Also include the undated reusable Tempo templates")
    parser.add_argument("--deploy", default=None,
                        help="Optional path to Garmin NewFiles folder (e.g. E:\\GARMIN\\NewFiles)")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    to_deploy = []

    if not args.tempo_only:
        plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        for old in OUT_DIR.glob("202*.fit"):
            old.unlink()

        generated = []
        idx_counter = 1
        for week in plan.get("weeks", []):
            for day in week.get("days", []):
                # Tempo days use the undated reusable TEMPO_TEMPLATES (tempo_T1..T4.fit)
                if day.get("type") not in ("easy", "long"):
                    continue
                d_str = day["date"]
                if d_str < args.from_date:
                    continue

                km = float(day.get("target_km", 0))
                if km <= 0:
                    continue

                hr_low, hr_high = parse_hr_range(day.get("target_hr", ""))
                strides_n = parse_strides_count(day.get("title", ""), day.get("notes", ""))
                mmdd = d_str[5:7] + d_str[8:10]
                km_tag = format_km(km)

                if day["type"] == "long":
                    tag = "長跑"
                elif km <= 6.0:
                    tag = "輕鬆"
                else:
                    tag = "基礎"

                suffix = "+加速" if strides_n > 0 else ""
                wkt_name = f"{mmdd} {tag}{km_tag}k{suffix}"
                fname = f"{d_str}_{day['type']}_{km_tag}k{'_strides' if strides_n else ''}.fit"

                serial = int(d_str.replace("-", "")) * 100 + idx_counter
                idx_counter += 1

                steps = make_run_steps(km, hr_low, hr_high, strides_n)
                raw = build_workout_fit(wkt_name, steps, serial)
                info = verify_fit_bytes(raw)

                out_path = OUT_DIR / fname
                out_path.write_bytes(raw)
                generated.append((out_path, wkt_name, km, hr_low, hr_high, strides_n, info))
                to_deploy.append(out_path)

        print(f"Generated {len(generated)} scheduled FIT workouts in {OUT_DIR}:")
        for p, name, km, lo, hi, sn, info in generated:
            extra = f" + 選配 {sn}x15s 加速" if sn else ""
            print(f"  - {p.name:<34} | 錶面名稱: {name:<14} | {km:4.1f} km | HR {lo}-{hi}{extra} | steps={info['num_steps']} | {p.stat().st_size}B")

    if args.tempo_only or args.include_tempo:
        print(f"Generated {len(TEMPO_TEMPLATES)} undated Tempo FIT workouts in {OUT_DIR}:")
        for tpl in TEMPO_TEMPLATES:
            raw = build_workout_fit(tpl["name"], tpl["steps"], tpl["serial"])
            info = verify_fit_bytes(raw)
            out_path = OUT_DIR / tpl["fname"]
            out_path.write_bytes(raw)
            to_deploy.append(out_path)
            print(f"  - {out_path.name:<26} | 錶面名稱: {tpl['name']:<14} | {tpl['desc']} | steps={info['num_steps']} | {out_path.stat().st_size}B")

    if args.deploy:
        deploy_dir = Path(args.deploy)
        if not deploy_dir.exists():
            print(f"ERROR: Deploy directory not found: {deploy_dir}", file=sys.stderr)
            sys.exit(1)
        for p in to_deploy:
            shutil.copy2(p, deploy_dir / p.name)
        print(f"\nDeployed {len(to_deploy)} workouts to {deploy_dir}!")


if __name__ == "__main__":
    main()
