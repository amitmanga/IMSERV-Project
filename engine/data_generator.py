"""
IMSERV Platform - Connected Synthetic Dataset Generator.

The generated data now has a single source of truth:
data/inputs/master_operations.csv

The dashboard-facing CSVs are derived from that master ledger so the Journey,
Contact Centre, Cancellations, Field Ops, and Financial tabs reconcile through
the same job, engineer, patch, region, channel, and date keys.
"""
from array import array
import calendar as _cal
import csv
import itertools
import json
import random
import math
from collections import defaultdict
from datetime import date, timedelta, datetime, UTC
from pathlib import Path

from engine.date_windows import rolling_generation_profile, add_months

RANDOM_SEED = 42

BASE_DIR = Path(__file__).resolve().parent.parent
INPUTS_DIR = BASE_DIR / "data" / "inputs"
INPUTS_DIR.mkdir(parents=True, exist_ok=True)
SUPPLIERS_FILE = INPUTS_DIR / "suppliers.csv"

REGIONS = {
    "NW": {"name": "North West", "base_jobs": 1890, "engineers": 38, "patches": 6},
    "NE": {"name": "North East", "base_jobs": 1395, "engineers": 28, "patches": 5},
    "MID": {"name": "Midlands", "base_jobs": 2295, "engineers": 46, "patches": 7},
    "SE": {"name": "South East", "base_jobs": 2610, "engineers": 52, "patches": 8},
    "SW": {"name": "South West", "base_jobs": 1215, "engineers": 24, "patches": 4},
    "WAL": {"name": "Wales", "base_jobs": 990, "engineers": 20, "patches": 3},
    "SCO": {"name": "Scotland", "base_jobs": 1305, "engineers": 26, "patches": 4},
    "YRK": {"name": "Yorkshire", "base_jobs": 1710, "engineers": 34, "patches": 5},
}

METER_TYPES = ["SMETS1", "SMETS2", "SMETS2_GAS", "IHD"]
METER_WEIGHTS = [0.18, 0.45, 0.28, 0.09]

JOB_TYPES = ["NEW_INSTALL", "EXCHANGE", "REPAIR", "REMOVAL"]
JOB_TYPE_WEIGHTS = [0.35, 0.40, 0.18, 0.07]

CHANNELS = ["Phone", "Web", "App", "SMS", "IVR", "Agent Callback"]
CHANNEL_WEIGHTS = [0.38, 0.25, 0.18, 0.08, 0.07, 0.04]

CANCEL_REASONS = [
    "Customer not home",
    "No access to meter",
    "Wrong meter type",
    "Safety concern",
    "Customer refused",
    "Equipment fault",
    "Rescheduled by customer",
    "Work order error",
]
ABORT_REASONS = [
    "No access",
    "Safety hazard",
    "Faulty meter location",
    "Customer unavailable",
    "Health & safety concern",
    "Parts not available",
    "Eng didn't reach",
]

EMPLOYMENT_TYPES = ["Permanent", "Contract", "Agency"]
EMP_WEIGHTS = [0.70, 0.20, 0.10]

REVENUE_MAP = {"NEW_INSTALL": 185.0, "EXCHANGE": 165.0, "REPAIR": 120.0, "REMOVAL": 90.0}
COST_MAP = {"NEW_INSTALL": 95.0, "EXCHANGE": 82.0, "REPAIR": 65.0, "REMOVAL": 48.0}
ABORT_COST = 38.0
OVERHEAD_PCT = 0.22


def _load_suppliers() -> list[str]:
    if not SUPPLIERS_FILE.exists():
        return ["Unassigned Supplier"]
    with open(SUPPLIERS_FILE, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        suppliers = [r.get("supplier_name", "").strip() for r in reader]
    return [s for s in suppliers if s] or ["Unassigned Supplier"]


def _build_supplier_pool(suppliers: list[str]) -> list[str]:
    pool = []
    for idx, supplier in enumerate(suppliers):
        weight = max(1, round(60 / ((idx + 5) ** 0.55)))
        pool.extend([supplier] * weight)
    return pool or ["Unassigned Supplier"]


def date_range(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def week_of_year(d: date) -> int:
    return d.isocalendar()[1]


def seasonal_factor(d: date, amplitude: float = 0.20, peak_week: int = 28) -> float:
    w = week_of_year(d)
    return 1.0 + amplitude * math.sin(2 * math.pi * (w - peak_week) / 52)


def day_of_week_factor(d: date) -> float:
    factors = {0: 1.05, 1: 1.10, 2: 1.08, 3: 1.06, 4: 0.95, 5: 0.45, 6: 0.25}
    return factors[d.weekday()]


def gauss_noise(scale: float = 0.06) -> float:
    return 1.0 + random.gauss(0, scale)


def write_csv(filename: str, rows: list, fieldnames: list):
    path = INPUTS_DIR / filename
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"  OK  {filename}  ({len(rows):,} rows)")


def _month_name(month: int) -> str:
    return date(2000, month, 1).strftime("%B")


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _build_engineers() -> tuple[list, dict, dict]:
    engineers_rows = []
    by_patch = defaultdict(list)
    by_id = {}
    emp_counter = 1

    for region_code, rinfo in REGIONS.items():
        for i in range(1, rinfo["engineers"] + 1):
            eng_id = f"ENG-{region_code}-{i:03d}"
            patch_code = f"{region_code}-P{((i - 1) % rinfo['patches']) + 1}"
            row = {
                "engineer_id": eng_id,
                "name": f"Engineer {emp_counter:04d}",
                "region_code": region_code,
                "region_name": rinfo["name"],
                "patch_code": patch_code,
                "employment_type": random.choices(EMPLOYMENT_TYPES, EMP_WEIGHTS)[0],
                "target_jobs_day": random.randint(3, 5),
            }
            engineers_rows.append(row)
            by_patch[patch_code].append(row)
            by_id[eng_id] = row
            emp_counter += 1

    return engineers_rows, by_patch, by_id


_LEAVE_TYPES = ["Available", "Annual Leave", "Sick", "Training", "Unavailable"]
_LEAVE_WEIGHTS = [0.82, 0.09, 0.04, 0.03, 0.02]

_MASTER_FIELDNAMES = [
    "job_ref", "supplier_name", "region_code", "region_name", "patch_code",
    "primary_channel", "meter_type", "job_type", "status", "requested_date",
    "contact_date", "booked_date", "completed_date", "engineer_id",
    "contacts_count", "abandoned_contacts", "avg_handle_mins",
    "cancellation_reason", "abort_reason", "revenue_gbp", "cost_gbp",
    "is_forecast",
]

_AVAIL_FIELDNAMES = [
    "engineer_id", "region_code", "region_name", "patch_code",
    "employment_type", "avail_date", "year", "month", "week",
    "day_of_week", "status", "jobs_completed", "jobs_target",
    "utilisation_pct",
]

_CHANNEL_FIELDNAMES = [
    "contact_date", "year", "month", "week", "day_of_week",
    "region_code", "region_name", "channel", "volume", "bookings",
    "cancellations", "abandoned", "avg_handle_mins", "is_forecast",
]

_JOURNEY_FIELDNAMES = [
    "week_start", "week_end", "year", "week_number", "region_code",
    "region_name", "total_requests", "total_contacts",
    "avg_contacts_per_customer", "total_bookings", "total_cancellations",
    "total_aborts", "total_completions", "completion_rate_pct", "is_forecast",
]

_FINANCIAL_FIELDNAMES = [
    "year", "month", "month_name", "quarter", "region_code", "region_name",
    "job_type", "total_requests", "completions", "cancellations", "aborts",
    "revenue_gbp", "direct_cost_gbp", "overhead_gbp", "total_cost_gbp",
    "margin_gbp", "margin_pct", "cost_per_completion", "is_forecast",
]

_CAPACITY_FIELDNAMES = [
    "week_start", "year", "week_number", "region_code", "region_name",
    "patch_code", "available_engineers", "capacity_jobs", "demand_jobs",
    "gap_jobs", "utilisation_pct", "rag_status", "is_forecast",
]

_FIELD_ENG_FIELDNAMES = [
    "engineer_id", "engineer_name", "month", "month_num", "year",
    "working_days", "total_allocated", "total_bookings", "success_jobs",
    "abort_jobs", "cancelled_jobs", "success_rate", "productivity",
    "leaves_taken", "avg_jobs_per_day",
]

_FORECAST_BASELINE_FIELDNAMES = [
    "forecast_date", "year", "forecast_created_at", "forecast_name",
    "actual_volume", "forecast_volume",
]

_LEAVE_INDEX = {name: i for i, name in enumerate(_LEAVE_TYPES)}
_STATUS_BOOKED_SET = frozenset(("Completed", "Cancelled", "Aborted", "Booked"))
_STATUS_ASSIGN_SET = frozenset(("Completed", "Aborted", "Booked"))


def _build_availability_compact(engineers: list, start_date: date, end_date: date):
    """Build compact engineer-day availability arrays preserving exact RNG order.

    Returns (num_days, start_ordinal, status_codes, jobs_completed, targets, eng_index_by_id).
    Memory usage is <0.3 MB vs >100 MB for full row dicts.
    """
    num_eng = len(engineers)
    start_ord = start_date.toordinal()
    num_days = end_date.toordinal() - start_ord + 1
    total = num_days * num_eng

    status_codes = bytearray(total)
    jobs_completed = array("H", [0]) * total
    targets = array("B", (e["target_jobs_day"] for e in engineers))
    eng_index_by_id = {e["engineer_id"]: idx for idx, e in enumerate(engineers)}

    offset = 0
    for d in date_range(start_date, end_date):
        is_weekend = d.weekday() >= 5
        for _ in range(num_eng):
            if is_weekend and random.random() > 0.15:
                status_codes[offset] = 4  # Unavailable
            else:
                status = random.choices(_LEAVE_TYPES, _LEAVE_WEIGHTS)[0]
                status_codes[offset] = _LEAVE_INDEX[status]
            offset += 1

    return num_days, start_ord, status_codes, jobs_completed, targets, eng_index_by_id


def _build_availability(engineers: list, start_date: date, end_date: date) -> tuple[list, dict]:
    """Legacy dict-returning helper kept for backward compatibility."""
    rows = []
    by_key = {}
    for d in date_range(start_date, end_date):
        is_weekend = d.weekday() >= 5
        d_str = str(d)
        yr, mo, wk, dow = d.year, d.month, week_of_year(d), d.strftime("%A")
        for eng in engineers:
            if is_weekend and random.random() > 0.15:
                status = "Unavailable"
            else:
                status = random.choices(_LEAVE_TYPES, _LEAVE_WEIGHTS)[0]

            row = {
                "engineer_id": eng["engineer_id"],
                "region_code": eng["region_code"],
                "region_name": eng["region_name"],
                "patch_code": eng["patch_code"],
                "employment_type": eng["employment_type"],
                "avail_date": d_str,
                "year": yr,
                "month": mo,
                "week": wk,
                "day_of_week": dow,
                "status": status,
                "jobs_completed": 0,
                "jobs_target": eng["target_jobs_day"],
                "utilisation_pct": 0.0,
            }
            rows.append(row)
            by_key[(eng["engineer_id"], d_str)] = row

    return rows, by_key


def _choose_engineer_compact(
    patch_eng_indices: list[tuple[int, str]],
    day_base: int,
    status_codes: bytearray,
    targets: array,
    assigned_today: list[int],
) -> tuple[int, str]:
    best_assigned = 1 << 30
    best_idx = -1
    best_id = ""
    for e_idx, e_id in patch_eng_indices:
        if status_codes[day_base + e_idx] != 0:  # 0 == Available
            continue
        assigned = assigned_today[e_idx]
        if assigned < targets[e_idx] + 1:
            if assigned < best_assigned or (assigned == best_assigned and e_id < best_id):
                best_assigned = assigned
                best_idx = e_idx
                best_id = e_id
    return best_idx, best_id


def _choose_engineer(patch_engineers: list, availability: dict, d: date, assigned_counts: dict):
    available = []
    d_str = str(d)
    for eng in patch_engineers:
        row = availability.get((eng["engineer_id"], d_str))
        if not row or row["status"] != "Available":
            continue
        assigned = assigned_counts[(eng["engineer_id"], d_str)]
        if assigned < int(row["jobs_target"]) + 1:
            available.append((assigned, eng))

    if not available:
        return ""

    available.sort(key=lambda x: (x[0], x[1]["engineer_id"]))
    return available[0][1]["engineer_id"]


def _stream_master_and_aggregates(
    engineers: list,
    status_codes: bytearray,
    jobs_completed: array,
    targets: array,
    start_ord: int,
    num_days: int,
    supplier_pool: list[str],
    actual_start: date,
    actual_end: date,
    forecast_start: date,
    forecast_end: date,
) -> tuple[int, dict, dict, dict, dict, dict, dict, dict]:
    """Stream master_operations.csv directly to disk while accumulating all derived tables."""
    num_eng = len(engineers)
    patch_eng_indices: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for e_idx, eng in enumerate(engineers):
        patch_eng_indices[eng["patch_code"]].append((e_idx, eng["engineer_id"]))

    pool_len = len(supplier_pool)
    actual_start_str = str(actual_start)
    removed_year_token = str(2000 + 24)
    region_items = list(REGIONS.items())

    # Compact accumulator maps (no full-row dicts retained in memory)
    # channel_daily: key -> [volume, bookings, cancellations, abandoned, handle_total, handle_count, region_name, is_forecast]
    channel_daily: dict = {}
    # journey_weekly: key -> [requests, contacts, bookings, cancellations, aborts, completions, region_name, is_forecast]
    journey_weekly: dict = {}
    # fin_monthly: key -> [requests, completions, cancellations, aborts, revenue, direct_cost, region_name, is_forecast]
    fin_monthly: dict = {}
    # cap_demand: key -> count
    cap_demand: dict = defaultdict(int)
    # cap_meta: key -> (region_name, is_forecast)
    cap_meta: dict = {}

    master_path = INPUTS_DIR / "master_operations.csv"
    job_counter = 1
    master_row_count = 0

    with open(master_path, "w", newline="", encoding="utf-8") as mf:
        writer = csv.writer(mf)
        writer.writerow(_MASTER_FIELDNAMES)
        writerow = writer.writerow

        for d in itertools.chain(date_range(actual_start, actual_end), date_range(forecast_start, forecast_end)):
            is_forecast = d >= forecast_start
            is_forecast_int = 1 if is_forecast else 0
            d_ord = d.toordinal()
            d_str = str(d)
            d_year = d.year
            d_month = d.month
            ws = d - timedelta(days=d.weekday())
            sf = seasonal_factor(d)
            dof = day_of_week_factor(d)

            in_avail_range = 0 <= (d_ord - start_ord) < num_days
            day_base = (d_ord - start_ord) * num_eng if in_avail_range else -1
            assigned_today = [0] * num_eng if in_avail_range else None

            for region_code, rinfo in region_items:
                reg_name = rinfo["name"]
                n_patches = rinfo["patches"]
                daily_target = rinfo["base_jobs"] / 22
                daily_volume = max(0, int(daily_target * sf * dof * gauss_noise(0.08)))
                if daily_volume == 0:
                    continue

                j_key = (d_year, ws, region_code)
                j_bucket = journey_weekly.get(j_key)
                if j_bucket is None:
                    j_bucket = [0, 0, 0, 0, 0, 0, reg_name, is_forecast_int]
                    journey_weekly[j_key] = j_bucket
                else:
                    j_bucket[6] = reg_name
                    j_bucket[7] = is_forecast_int

                for _ in range(daily_volume):
                    meter = random.choices(METER_TYPES, METER_WEIGHTS)[0]
                    job_type = random.choices(JOB_TYPES, JOB_TYPE_WEIGHTS)[0]
                    channel = random.choices(CHANNELS, CHANNEL_WEIGHTS)[0]

                    contacts_count = 0
                    abandoned_contacts = 0
                    if is_forecast:
                        status = "Forecast"
                    else:
                        if random.random() < 0.80:
                            if random.random() < 0.46:
                                contacts_count = random.randint(1, 5)
                                if random.random() < 0.38:
                                    roll_outcome = random.random()
                                    if roll_outcome < 0.20:
                                        status = "Cancelled"
                                    elif roll_outcome < 0.27:
                                        status = "Aborted"
                                    elif roll_outcome < 0.38:
                                        status = "Completed"
                                    else:
                                        status = "Booked"
                                else:
                                    status = "Unbooked"
                            else:
                                contacts_count = random.randint(1, 5)
                                abandoned_contacts = contacts_count
                                status = "Unbooked"
                        else:
                            status = "Unbooked"

                    patch_code = f"{region_code}-P{random.randint(1, n_patches)}"
                    engineer_id = ""
                    eng_idx = -1
                    if status in _STATUS_ASSIGN_SET and in_avail_range:
                        eng_idx, engineer_id = _choose_engineer_compact(
                            patch_eng_indices[patch_code],
                            day_base,
                            status_codes,
                            targets,
                            assigned_today,
                        )
                        if eng_idx >= 0:
                            assigned_today[eng_idx] += 1

                    booked_date = ""
                    completed_date = ""
                    is_booked = False
                    if status in _STATUS_BOOKED_SET:
                        is_booked = True
                        booked_dt = d - timedelta(days=random.randint(3, 21))
                        booked_date = actual_start_str if booked_dt < actual_start else str(booked_dt)
                    is_completed = status == "Completed"
                    is_cancelled = status == "Cancelled"
                    is_aborted = status == "Aborted"
                    if is_completed:
                        completed_date = d_str
                        if eng_idx >= 0:
                            jobs_completed[day_base + eng_idx] += 1

                    cancellation_reason = random.choice(CANCEL_REASONS) if is_cancelled else ""
                    abort_reason = random.choice(ABORT_REASONS) if is_aborted else ""
                    avg_handle_mins = round(random.uniform(4.5, 12.5), 2)

                    direct_cost = 0.0
                    revenue = 0.0
                    if is_completed:
                        revenue = REVENUE_MAP[job_type]
                        direct_cost = COST_MAP[job_type]
                    elif is_aborted:
                        direct_cost = ABORT_COST

                    while removed_year_token in f"{job_counter:07d}":
                        job_counter += 1

                    supplier_name = supplier_pool[(job_counter - 1) % pool_len]
                    rev_r = round(revenue, 2)
                    cost_r = round(direct_cost, 2)

                    writerow((
                        f"IMSERV-{d_year}-{job_counter:07d}",
                        supplier_name,
                        region_code,
                        reg_name,
                        patch_code,
                        channel,
                        meter,
                        job_type,
                        status,
                        d_str,
                        d_str,
                        booked_date,
                        completed_date,
                        engineer_id,
                        contacts_count,
                        abandoned_contacts,
                        avg_handle_mins,
                        cancellation_reason,
                        abort_reason,
                        rev_r,
                        cost_r,
                        is_forecast_int,
                    ))

                    # Accumulate channel_volume
                    ch_key = (d_str, region_code, channel)
                    ch_bucket = channel_daily.get(ch_key)
                    if ch_bucket is None:
                        channel_daily[ch_key] = [
                            contacts_count + abandoned_contacts,
                            1 if is_booked else 0,
                            1 if is_cancelled else 0,
                            abandoned_contacts,
                            avg_handle_mins,
                            1,
                            reg_name,
                            is_forecast_int,
                        ]
                    else:
                        ch_bucket[0] += contacts_count + abandoned_contacts
                        if is_booked:
                            ch_bucket[1] += 1
                        if is_cancelled:
                            ch_bucket[2] += 1
                        ch_bucket[3] += abandoned_contacts
                        ch_bucket[4] += avg_handle_mins
                        ch_bucket[5] += 1
                        ch_bucket[6] = reg_name
                        ch_bucket[7] = is_forecast_int

                    # Accumulate booking_journey
                    j_bucket[0] += 1
                    j_bucket[1] += contacts_count
                    if is_booked:
                        j_bucket[2] += 1
                    if is_cancelled:
                        j_bucket[3] += 1
                    if is_aborted:
                        j_bucket[4] += 1
                    if is_completed:
                        j_bucket[5] += 1

                    # Accumulate financial_data
                    f_key = (d_year, d_month, region_code, job_type)
                    f_bucket = fin_monthly.get(f_key)
                    if f_bucket is None:
                        fin_monthly[f_key] = [
                            1,
                            1 if is_completed else 0,
                            1 if is_cancelled else 0,
                            1 if is_aborted else 0,
                            rev_r,
                            cost_r,
                            reg_name,
                            is_forecast_int,
                        ]
                    else:
                        f_bucket[0] += 1
                        if is_completed:
                            f_bucket[1] += 1
                        if is_cancelled:
                            f_bucket[2] += 1
                        if is_aborted:
                            f_bucket[3] += 1
                        f_bucket[4] += rev_r
                        f_bucket[5] += cost_r
                        f_bucket[6] = reg_name
                        f_bucket[7] = is_forecast_int

                    # Accumulate capacity_demand
                    c_key = (d_year, ws, region_code, patch_code)
                    if is_booked or is_forecast_int == 1:
                        cap_demand[c_key] += 1
                    cap_meta[c_key] = (reg_name, is_forecast_int)

                    job_counter += 1
                    master_row_count += 1

    print(f"  OK  master_operations.csv  ({master_row_count:,} rows)")
    return master_row_count, channel_daily, journey_weekly, fin_monthly, cap_demand, cap_meta


def _write_availability_and_capacity(
    engineers: list,
    status_codes: bytearray,
    jobs_completed: array,
    targets: array,
    actual_start: date,
    actual_end: date,
) -> tuple[int, dict]:
    """Stream engineer_availability.csv and accumulate weekly capacity buckets."""
    num_eng = len(engineers)
    cap_supply: dict = {}
    row_count = 0
    offset = 0
    eng_tuples = [
        (e["engineer_id"], e["region_code"], e["region_name"], e["patch_code"], e["employment_type"])
        for e in engineers
    ]

    path = INPUTS_DIR / "engineer_availability.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(_AVAIL_FIELDNAMES)
        writerow = writer.writerow

        for d in date_range(actual_start, actual_end):
            d_str = str(d)
            yr = d.year
            mo = d.month
            wk = week_of_year(d)
            dow = d.strftime("%A")
            ws = d - timedelta(days=d.weekday())

            for e_idx in range(num_eng):
                eng_id, rc, rname, pcode, emp_type = eng_tuples[e_idx]
                sc = status_codes[offset]
                comp = jobs_completed[offset]
                tgt = targets[e_idx]
                if sc == 0:  # Available
                    util = round(comp / max(tgt, 1) * 100, 1)
                    c_key = (yr, ws, rc, pcode)
                    bucket = cap_supply.get(c_key)
                    if bucket is None:
                        cap_supply[c_key] = [1, tgt, rname]
                    else:
                        bucket[0] += 1
                        bucket[1] += tgt
                        bucket[2] = rname
                else:
                    util = 0.0
                    c_key = (yr, ws, rc, pcode)
                    bucket = cap_supply.get(c_key)
                    if bucket is None:
                        cap_supply[c_key] = [0, 0, rname]
                    else:
                        bucket[2] = rname

                writerow((
                    eng_id, rc, rname, pcode, emp_type,
                    d_str, yr, mo, wk, dow,
                    _LEAVE_TYPES[sc], comp, tgt, util,
                ))
                offset += 1
                row_count += 1

    print(f"  OK  engineer_availability.csv  ({row_count:,} rows)")
    return row_count, cap_supply


def _write_channel_volume_from_agg(channel_daily: dict) -> int:
    path = INPUTS_DIR / "channel_volume.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(_CHANNEL_FIELDNAMES)
        writerow = writer.writerow
        count = 0
        for (contact_date, region_code, channel), item in sorted(channel_daily.items()):
            d = date.fromisoformat(contact_date)
            writerow((
                contact_date, d.year, d.month, week_of_year(d), d.strftime("%A"),
                region_code, item[6], channel,
                item[0], item[1], item[2], item[3],
                round(item[4] / max(item[5], 1), 2),
                item[7],
            ))
            count += 1
    print(f"  OK  channel_volume.csv  ({count:,} rows)")
    return count


def _write_booking_journey_from_agg(journey_weekly: dict) -> int:
    path = INPUTS_DIR / "booking_journey.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(_JOURNEY_FIELDNAMES)
        writerow = writer.writerow
        count = 0
        for (calendar_year, week_start, region_code), vals in sorted(journey_weekly.items()):
            requests, contacts, bookings, cancellations, aborts, completions, region_name, is_forecast = vals
            writerow((
                str(week_start), str(week_start + timedelta(days=6)),
                calendar_year, week_of_year(week_start), region_code, region_name,
                requests, contacts, round(contacts / max(requests, 1), 2),
                bookings, cancellations, aborts, completions,
                round(completions / max(requests, 1) * 100, 1),
                is_forecast,
            ))
            count += 1
    print(f"  OK  booking_journey.csv  ({count:,} rows)")
    return count


def _write_financial_data_from_agg(fin_monthly: dict) -> int:
    path = INPUTS_DIR / "financial_data.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(_FINANCIAL_FIELDNAMES)
        writerow = writer.writerow
        count = 0
        for (year, month, region_code, job_type), vals in sorted(fin_monthly.items()):
            requests, completions, cancellations, aborts, rev_sum, cost_sum, region_name, is_forecast = vals
            direct_cost = round(cost_sum, 2)
            overhead = round(direct_cost * OVERHEAD_PCT, 2)
            total_cost = round(direct_cost + overhead, 2)
            revenue = round(rev_sum, 2)
            margin = round(revenue - total_cost, 2)
            writerow((
                year, month, _month_name(month), f"Q{(month - 1) // 3 + 1}",
                region_code, region_name, job_type,
                requests, completions, cancellations, aborts,
                revenue, direct_cost, overhead, total_cost, margin,
                round(margin / max(revenue, 1) * 100, 2),
                round(total_cost / max(completions, 1), 2),
                is_forecast,
            ))
            count += 1
    print(f"  OK  financial_data.csv  ({count:,} rows)")
    return count


def _write_capacity_data_from_agg(
    cap_demand: dict,
    cap_meta: dict,
    cap_supply: dict,
    forecast_start: date,
) -> int:
    all_keys = set(cap_demand) | set(cap_supply)
    path = INPUTS_DIR / "capacity_demand.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(_CAPACITY_FIELDNAMES)
        writerow = writer.writerow
        count = 0
        for calendar_year, week_start, region_code, patch_code in sorted(all_keys):
            supply = cap_supply.get((calendar_year, week_start, region_code, patch_code))
            eng_days = supply[0] if supply else 0
            cap_jobs = int(supply[1]) if supply else 0
            supply_name = supply[2] if supply else ""
            region_name, is_forecast = cap_meta.get(
                (calendar_year, week_start, region_code, patch_code),
                (supply_name, 1 if week_start >= forecast_start else 0),
            )
            if str(is_forecast) == "1" and cap_jobs == 0:
                rinfo = REGIONS[region_code]
                engs_per_patch = max(1, rinfo["engineers"] // rinfo["patches"])
                cap_jobs = engs_per_patch * 4 * 5

            dem_jobs = int(cap_demand.get((calendar_year, week_start, region_code, patch_code), 0))
            util = round(dem_jobs / max(cap_jobs, 1) * 100, 1)
            rag = "Green" if util < 75 else ("Amber" if util < 90 else "Red")
            writerow((
                str(week_start), calendar_year, week_of_year(week_start),
                region_code, region_name, patch_code,
                int(round(eng_days / 5, 0)),
                cap_jobs, dem_jobs, cap_jobs - dem_jobs,
                util, rag, is_forecast,
            ))
            count += 1
    print(f"  OK  capacity_demand.csv  ({count:,} rows)")
    return count


def _generate_master_operations(
    engineers_by_patch: dict,
    availability: dict,
    supplier_pool: list[str],
    actual_start: date,
    actual_end: date,
    forecast_start: date,
    forecast_end: date,
) -> tuple[list, dict]:
    rows = []
    assigned_counts = defaultdict(int)
    job_counter = 1

    ledger_dates = list(date_range(actual_start, actual_end)) + list(date_range(forecast_start, forecast_end))
    for d in ledger_dates:
        is_forecast = d >= forecast_start
        sf = seasonal_factor(d)
        dof = day_of_week_factor(d)

        for region_code, rinfo in REGIONS.items():
            daily_target = rinfo["base_jobs"] / 22
            daily_volume = max(0, int(daily_target * sf * dof * gauss_noise(0.08)))

            for _ in range(daily_volume):
                meter = random.choices(METER_TYPES, METER_WEIGHTS)[0]
                job_type = random.choices(JOB_TYPES, JOB_TYPE_WEIGHTS)[0]
                channel = random.choices(CHANNELS, CHANNEL_WEIGHTS)[0]

                contacts_count = 0
                abandoned_contacts = 0
                if is_forecast:
                    status = "Forecast"
                else:
                    roll_loaded = random.random()
                    if roll_loaded < 0.80:
                        roll_contacted = random.random()
                        if roll_contacted < 0.46:
                            contacts_count = random.randint(1, 5)
                            abandoned_contacts = 0
                            roll_booked = random.random()
                            if roll_booked < 0.38:
                                roll_outcome = random.random()
                                if roll_outcome < 0.20:
                                    status = "Cancelled"
                                elif roll_outcome < 0.27:
                                    status = "Aborted"
                                elif roll_outcome < 0.38:
                                    status = "Completed"
                                else:
                                    status = "Booked"
                            else:
                                status = "Unbooked"
                        else:
                            contacts_count = random.randint(1, 5)
                            abandoned_contacts = contacts_count
                            status = "Unbooked"
                    else:
                        status = "Unbooked"

                patch_code = f"{region_code}-P{random.randint(1, rinfo['patches'])}"
                engineer_id = ""
                if status in ("Completed", "Aborted", "Booked"):
                    engineer_id = _choose_engineer(
                        engineers_by_patch[patch_code],
                        availability,
                        d,
                        assigned_counts,
                    )
                    if engineer_id:
                        assigned_counts[(engineer_id, str(d))] += 1

                booked_date = ""
                completed_date = ""
                if status in ("Completed", "Cancelled", "Aborted", "Booked"):
                    booked_dt = d - timedelta(days=random.randint(3, 21))
                    if booked_dt < actual_start:
                        booked_dt = actual_start
                    booked_date = str(booked_dt)
                if status == "Completed":
                    completed_date = str(d)
                    if engineer_id:
                        availability[(engineer_id, str(d))]["jobs_completed"] += 1

                cancellation_reason = random.choice(CANCEL_REASONS) if status == "Cancelled" else ""
                abort_reason = random.choice(ABORT_REASONS) if status == "Aborted" else ""

                # contacts_count and abandoned_contacts are set above in the funnel block
                avg_handle_mins = round(random.uniform(4.5, 12.5), 2)

                direct_cost = 0.0
                revenue = 0.0
                if status == "Completed":
                    revenue = REVENUE_MAP[job_type]
                    direct_cost = COST_MAP[job_type]
                elif status == "Aborted":
                    direct_cost = ABORT_COST

                removed_year_token = str(2000 + 24)
                while removed_year_token in f"{job_counter:07d}":
                    job_counter += 1

                rows.append({
                    "job_ref": f"IMSERV-{d.year}-{job_counter:07d}",
                    "supplier_name": supplier_pool[(job_counter - 1) % len(supplier_pool)],
                    "region_code": region_code,
                    "region_name": rinfo["name"],
                    "patch_code": patch_code,
                    "primary_channel": channel,
                    "meter_type": meter,
                    "job_type": job_type,
                    "status": status,
                    "requested_date": str(d),
                    "contact_date": str(d),
                    "booked_date": booked_date,
                    "completed_date": completed_date,
                    "engineer_id": engineer_id,
                    "contacts_count": contacts_count,
                    "abandoned_contacts": abandoned_contacts,
                    "avg_handle_mins": avg_handle_mins,
                    "cancellation_reason": cancellation_reason,
                    "abort_reason": abort_reason,
                    "revenue_gbp": round(revenue, 2),
                    "cost_gbp": round(direct_cost, 2),
                    "is_forecast": 1 if is_forecast else 0,
                })
                job_counter += 1

    for row in availability.values():
        if row["status"] == "Available":
            row["utilisation_pct"] = round(
                int(row["jobs_completed"]) / max(int(row["jobs_target"]), 1) * 100,
                1,
            )

    return rows, assigned_counts


def _derive_channel_volume(master_rows: list) -> list:
    daily = defaultdict(lambda: {
        "volume": 0,
        "bookings": 0,
        "cancellations": 0,
        "abandoned": 0,
        "handle_total": 0.0,
        "handle_count": 0,
        "region_name": "",
        "is_forecast": 0,
    })

    for row in master_rows:
        d = date.fromisoformat(row["contact_date"])
        key = (row["contact_date"], row["region_code"], row["primary_channel"])
        item = daily[key]
        item["region_name"] = row["region_name"]
        item["is_forecast"] = row["is_forecast"]
        item["volume"] += int(row["contacts_count"]) + int(row.get("abandoned_contacts", 0))
        item["bookings"] += 1 if row.get("booked_date") else 0
        item["cancellations"] += 1 if row["status"] == "Cancelled" else 0
        item["abandoned"] += int(row.get("abandoned_contacts", 0))
        item["handle_total"] += float(row["avg_handle_mins"])
        item["handle_count"] += 1

    rows = []
    for (contact_date, region_code, channel), item in sorted(daily.items()):
        d = date.fromisoformat(contact_date)
        rows.append({
            "contact_date": contact_date,
            "year": d.year,
            "month": d.month,
            "week": week_of_year(d),
            "day_of_week": d.strftime("%A"),
            "region_code": region_code,
            "region_name": item["region_name"],
            "channel": channel,
            "volume": item["volume"],
            "bookings": item["bookings"],
            "cancellations": item["cancellations"],
            "abandoned": item["abandoned"],
            "avg_handle_mins": round(item["handle_total"] / max(item["handle_count"], 1), 2),
            "is_forecast": item["is_forecast"],
        })
    return rows


def _derive_booking_journey(master_rows: list) -> list:
    weekly = defaultdict(lambda: defaultdict(int))
    meta = {}

    for row in master_rows:
        d = date.fromisoformat(row["requested_date"])
        ws = _week_start(d)
        key = (d.year, ws, row["region_code"])
        meta[key] = (row["region_name"], row["is_forecast"])
        weekly[key]["total_requests"] += 1
        weekly[key]["total_contacts"] += int(row["contacts_count"])
        weekly[key]["total_bookings"] += 1 if row.get("booked_date") else 0
        weekly[key]["total_cancellations"] += 1 if row["status"] == "Cancelled" else 0
        weekly[key]["total_aborts"] += 1 if row["status"] == "Aborted" else 0
        weekly[key]["total_completions"] += 1 if row["status"] == "Completed" else 0

    rows = []
    for (calendar_year, week_start, region_code), vals in sorted(weekly.items()):
        region_name, is_forecast = meta[(calendar_year, week_start, region_code)]
        requests = vals["total_requests"]
        contacts = vals["total_contacts"]
        completions = vals["total_completions"]
        rows.append({
            "week_start": str(week_start),
            "week_end": str(week_start + timedelta(days=6)),
            "year": calendar_year,
            "week_number": week_of_year(week_start),
            "region_code": region_code,
            "region_name": region_name,
            "total_requests": requests,
            "total_contacts": contacts,
            "avg_contacts_per_customer": round(contacts / max(requests, 1), 2),
            "total_bookings": vals["total_bookings"],
            "total_cancellations": vals["total_cancellations"],
            "total_aborts": vals["total_aborts"],
            "total_completions": completions,
            "completion_rate_pct": round(completions / max(requests, 1) * 100, 1),
            "is_forecast": is_forecast,
        })
    return rows


def _derive_financial_data(master_rows: list) -> list:
    monthly = defaultdict(lambda: defaultdict(float))
    meta = {}

    for row in master_rows:
        d = date.fromisoformat(row["requested_date"])
        key = (d.year, d.month, row["region_code"], row["job_type"])
        meta[key] = (row["region_name"], row["is_forecast"])
        monthly[key]["total_requests"] += 1
        monthly[key]["completions"] += 1 if row["status"] == "Completed" else 0
        monthly[key]["cancellations"] += 1 if row["status"] == "Cancelled" else 0
        monthly[key]["aborts"] += 1 if row["status"] == "Aborted" else 0
        monthly[key]["revenue_gbp"] += float(row["revenue_gbp"])
        monthly[key]["direct_cost_gbp"] += float(row["cost_gbp"])

    rows = []
    for (year, month, region_code, job_type), vals in sorted(monthly.items()):
        region_name, is_forecast = meta[(year, month, region_code, job_type)]
        direct_cost = round(vals["direct_cost_gbp"], 2)
        overhead = round(direct_cost * OVERHEAD_PCT, 2)
        total_cost = round(direct_cost + overhead, 2)
        revenue = round(vals["revenue_gbp"], 2)
        margin = round(revenue - total_cost, 2)
        completions = int(vals["completions"])
        rows.append({
            "year": year,
            "month": month,
            "month_name": _month_name(month),
            "quarter": f"Q{(month - 1) // 3 + 1}",
            "region_code": region_code,
            "region_name": region_name,
            "job_type": job_type,
            "total_requests": int(vals["total_requests"]),
            "completions": completions,
            "cancellations": int(vals["cancellations"]),
            "aborts": int(vals["aborts"]),
            "revenue_gbp": revenue,
            "direct_cost_gbp": direct_cost,
            "overhead_gbp": overhead,
            "total_cost_gbp": total_cost,
            "margin_gbp": margin,
            "margin_pct": round(margin / max(revenue, 1) * 100, 2),
            "cost_per_completion": round(total_cost / max(completions, 1), 2),
            "is_forecast": is_forecast,
        })
    return rows


def _derive_capacity_data(master_rows: list, availability_rows: list, forecast_start: date) -> list:
    demand = defaultdict(int)
    meta = {}
    for row in master_rows:
        d = date.fromisoformat(row["requested_date"])
        ws = _week_start(d)
        key = (d.year, ws, row["region_code"], row["patch_code"])
        if row.get("booked_date") or str(row.get("is_forecast", "0")) == "1":
            demand[key] += 1
        meta[key] = (row["region_name"], row["is_forecast"])

    capacity = defaultdict(lambda: {"engineer_days": 0, "capacity_jobs": 0, "region_name": ""})
    for row in availability_rows:
        d = date.fromisoformat(row["avail_date"])
        ws = _week_start(d)
        key = (d.year, ws, row["region_code"], row["patch_code"])
        capacity[key]["region_name"] = row["region_name"]
        if row["status"] == "Available":
            capacity[key]["engineer_days"] += 1
            capacity[key]["capacity_jobs"] += int(row["jobs_target"])

    all_keys = set(demand) | set(capacity)
    rows = []
    for calendar_year, week_start, region_code, patch_code in sorted(all_keys):
        region_name, is_forecast = meta.get(
            (calendar_year, week_start, region_code, patch_code),
            (
                capacity[(calendar_year, week_start, region_code, patch_code)]["region_name"],
                1 if week_start >= forecast_start else 0,
            ),
        )
        cap_jobs = int(capacity[(calendar_year, week_start, region_code, patch_code)]["capacity_jobs"])
        if str(is_forecast) == "1" and cap_jobs == 0:
            rinfo = REGIONS[region_code]
            engs_per_patch = max(1, rinfo["engineers"] // rinfo["patches"])
            cap_jobs = engs_per_patch * 4 * 5

        dem_jobs = int(demand[(calendar_year, week_start, region_code, patch_code)])
        util = round(dem_jobs / max(cap_jobs, 1) * 100, 1)
        rag = "Green" if util < 75 else ("Amber" if util < 90 else "Red")
        rows.append({
            "week_start": str(week_start),
            "year": calendar_year,
            "week_number": week_of_year(week_start),
            "region_code": region_code,
            "region_name": region_name,
            "patch_code": patch_code,
            "available_engineers": int(round(capacity[(calendar_year, week_start, region_code, patch_code)]["engineer_days"] / 5, 0)),
            "capacity_jobs": cap_jobs,
            "demand_jobs": dem_jobs,
            "gap_jobs": cap_jobs - dem_jobs,
            "utilisation_pct": util,
            "rag_status": rag,
            "is_forecast": is_forecast,
        })
    return rows


_FIELD_ENG_NAMES = [
    "James Mitchell", "Sarah Thompson", "Daniel Williams", "Emma Johnson",
    "Michael Brown", "Charlotte Davis", "Robert Wilson", "Laura Taylor",
    "Christopher Anderson", "Jessica Martinez", "Thomas Jackson", "Hannah White",
    "David Harris", "Olivia Martin", "Joseph Thompson", "Emily Garcia",
    "Andrew Robinson", "Sophie Clark", "Joshua Lewis", "Georgia Lee",
    "Ryan Walker", "Chloe Hall", "Samuel Allen", "Amy Wright",
    "Nathan King", "Megan Scott", "Jonathan Green", "Lucy Adams",
    "Benjamin Baker", "Rebecca Nelson", "Alexander Carter", "Natalie Mitchell",
    "Dylan Perez", "Stephanie Roberts", "George Turner", "Abigail Phillips",
    "Brandon Campbell", "Victoria Parker", "Adam Evans", "Danielle Edwards",
    "Ethan Collins", "Samantha Stewart", "Callum Morris", "Rachael Rogers",
    "Kyle Reed", "Harriet Cook", "Sean Morgan", "Fiona Bell",
    "Aaron Murphy", "Zoe Bailey",
]


def _generate_field_engineers(actual_start: date, actual_end: date) -> list:
    """Generate 50-engineer monthly scorecard over the rolling actuals window.

    Each month in [actual_start, actual_end] produces one row per engineer.
    Values are seeded by (engineer_num * 100_003 + year * 12 + month) so they
    are stable across restarts but shift naturally when a new month becomes
    the anchor.
    """
    rows = []
    # Collect every calendar month in the actuals window
    cursor = date(actual_start.year, actual_start.month, 1)
    final  = date(actual_end.year,   actual_end.month,   1)
    months = []
    while cursor <= final:
        months.append((cursor.year, cursor.month))
        cursor = add_months(cursor, 1)

    import calendar as _cal

    for eng_num in range(1, 51):
        eng_id   = f"ENG{eng_num:03d}"
        eng_name = _FIELD_ENG_NAMES[eng_num - 1]
        for yr, mo in months:
            seed = eng_num * 100_003 + yr * 12 + mo
            rng  = random.Random(seed)

            _, days_in_month = _cal.monthrange(yr, mo)
            working_days = sum(
                1 for d in range(1, days_in_month + 1)
                if date(yr, mo, d).weekday() < 5
            )

            leaves_taken    = rng.randint(0, max(0, working_days - 10))
            effective_days  = max(working_days - leaves_taken, 1)
            jobs_target_day = rng.randint(3, 5)
            total_allocated = effective_days * jobs_target_day
            total_bookings  = int(total_allocated * rng.uniform(0.60, 0.85))
            success_jobs    = int(total_bookings  * rng.uniform(0.70, 0.92))
            abort_jobs      = int(total_bookings  * rng.uniform(0.02, 0.08))
            cancelled_jobs  = max(total_bookings - success_jobs - abort_jobs, 0)
            success_rate    = round(success_jobs / max(total_bookings, 1) * 100, 1)
            productivity    = round(total_bookings / max(total_allocated, 1) * 100, 1)
            avg_jobs_per_day = round(success_jobs / max(effective_days, 1), 1)

            month_abbr = date(yr, mo, 1).strftime("%b")  # 'Jan', 'Feb', …

            rows.append({
                "engineer_id":     eng_id,
                "engineer_name":   eng_name,
                "month":           month_abbr,
                "month_num":       mo,
                "year":            yr,
                "working_days":    working_days,
                "total_allocated": total_allocated,
                "total_bookings":  total_bookings,
                "success_jobs":    success_jobs,
                "abort_jobs":      abort_jobs,
                "cancelled_jobs":  cancelled_jobs,
                "success_rate":    success_rate,
                "productivity":    productivity,
                "leaves_taken":    leaves_taken,
                "avg_jobs_per_day": avg_jobs_per_day,
            })
    return rows


def _generate_forecast_baseline(actual_start: date, actual_end: date) -> list:
    """Generate one daily row per day in the rolling actuals window.

    Replaces the static forecast_baseline_2025.csv with a version whose
    dates always match the past-12-month actuals window.
    Seed is based on the calendar date so values are stable across restarts.
    """
    rows = []
    for d in date_range(actual_start, actual_end):
        seed = d.toordinal() * 1_000_003 + 7
        rng  = random.Random(seed)
        sf   = seasonal_factor(d)
        dof  = day_of_week_factor(d)
        # Base total daily volume across all regions
        total_base = sum(rinfo["base_jobs"] for rinfo in REGIONS.values()) / 22
        actual_vol   = max(0, int(total_base * sf * dof * rng.gauss(1.0, 0.06)))
        forecast_vol = max(0, int(actual_vol * rng.uniform(0.88, 1.14)))
        month_label  = d.strftime("%b %Y")  # e.g. "Jun 2025"
        rows.append({
            "forecast_date":       str(d),
            "year":               d.year,
            "forecast_created_at": str(date(d.year, d.month, 1)),
            "forecast_name":       f"{month_label} forecast",
            "actual_volume":       actual_vol,
            "forecast_volume":     forecast_vol,
        })
    return rows


def generate_all(today: date | None = None):
    random.seed(RANDOM_SEED)
    profile = rolling_generation_profile(today)
    actual_start = profile["actual_start"]
    actual_end = profile["actual_end"]
    forecast_start = profile["forecast_start"]
    forecast_end = profile["forecast_end"]

    print("\nIMSERV - Generating connected synthetic datasets...\n")
    print(f"  Actuals:  {profile['actual_period']}")
    print(f"  Forecast: {profile['forecast_period']}\n")

    engineers, _, _ = _build_engineers()
    num_days, start_ord, status_codes, jobs_completed, targets, _ = _build_availability_compact(
        engineers, actual_start, actual_end
    )
    suppliers = _load_suppliers()
    supplier_pool = _build_supplier_pool(suppliers)

    (
        _master_count,
        channel_daily,
        journey_weekly,
        fin_monthly,
        cap_demand,
        cap_meta,
    ) = _stream_master_and_aggregates(
        engineers,
        status_codes,
        jobs_completed,
        targets,
        start_ord,
        num_days,
        supplier_pool,
        actual_start,
        actual_end,
        forecast_start,
        forecast_end,
    )

    if SUPPLIERS_FILE.exists():
        write_csv("suppliers.csv", [{"supplier_name": s} for s in suppliers], ["supplier_name"])

    _write_channel_volume_from_agg(channel_daily)
    del channel_daily
    _write_booking_journey_from_agg(journey_weekly)
    del journey_weekly
    write_csv("engineers.csv", engineers, list(engineers[0].keys()))
    _, cap_supply = _write_availability_and_capacity(
        engineers, status_codes, jobs_completed, targets, actual_start, actual_end
    )
    del status_codes, jobs_completed, targets
    _write_financial_data_from_agg(fin_monthly)
    del fin_monthly
    _write_capacity_data_from_agg(cap_demand, cap_meta, cap_supply, forecast_start)
    del cap_demand, cap_meta, cap_supply

    field_engineers = _generate_field_engineers(actual_start, actual_end)
    write_csv("field_engineers.csv", field_engineers, _FIELD_ENG_FIELDNAMES)
    del field_engineers
    forecast_baseline = _generate_forecast_baseline(actual_start, actual_end)
    write_csv("forecast_baseline_2025.csv", forecast_baseline, _FORECAST_BASELINE_FIELDNAMES)
    del forecast_baseline

    manifest = {
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "source_of_truth": "master_operations.csv",
        "relationship_model": {
            "master_operations.csv": "Job-level ledger keyed by job_ref with supplier, region, patch, channel, engineer, status, dates, revenue, and cost.",
            "suppliers.csv": "Supplier dimension assigned to every request in master_operations.csv by supplier_name.",
            "channel_volume.csv": "Daily region/channel aggregation derived from master_operations.csv.",
            "booking_journey.csv": "Weekly funnel aggregation derived from master_operations.csv.",
            "financial_data.csv": "Monthly region/job-type P&L aggregation derived from master_operations.csv.",
            "capacity_demand.csv": "Weekly patch demand from master_operations.csv joined to engineer_availability.csv capacity.",
            "engineer_availability.csv": "Engineer-day table whose completed jobs are assigned from master_operations.csv.",
            "engineers.csv": "Engineer dimension joined by engineer_id.",
            "field_engineers.csv": "50-engineer monthly scorecard for the rolling actuals window (past 12 months).",
            "forecast_baseline_2025.csv": "Daily actual vs forecast volume for the rolling actuals window.",
        },
        "files": [
            "master_operations.csv",
            "suppliers.csv",
            "channel_volume.csv",
            "booking_journey.csv",
            "engineers.csv",
            "engineer_availability.csv",
            "financial_data.csv",
            "capacity_demand.csv",
            "field_engineers.csv",
            "forecast_baseline_2025.csv",
        ],
        "rolling_anchor_month": profile["anchor_month"],
        "actual_period": profile["actual_period"],
        "forecast_period": profile["forecast_period"],
        "period": f"{actual_start} to {forecast_end}",
        "regions": list(REGIONS.keys()),
    }
    with open(INPUTS_DIR / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print("\n  OK  manifest.json")
    print("\nAll connected datasets generated successfully.\n")


if __name__ == "__main__":
    generate_all()
