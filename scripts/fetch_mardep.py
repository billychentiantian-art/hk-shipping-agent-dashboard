#!/usr/bin/env python3
"""
Hong Kong Marine Department (MARDEP) Ocean-Going Vessel Data Fetcher & Aggregator
Tailored for WIO SHIPPING SERVICE LIMITED — Hong Kong Shipping Agency & Bunkering Market Intelligence.

Data Sources (Official Hong Kong Marine Department / DATA.GOV.HK Open Data):
- RP04005i.XML : Vessels due to arrive (Ocean-Going)
- RP05005i.XML : Arrived in the last 36 hours (Ocean-Going)
- RP05505i.XML : Departed in the last 36 hours (Ocean-Going)
- RP06005i.XML : Vessels in port (Ocean-Going)
- pub_services/RP04005.XML, RP04505.XML, RP05005.XML, RP05505.XML, RP06005.XML, LOCATION.XML
  (Supplementary VTMS feeds providing Flag, Last Port, Next Port, Max Draft, and Location Codes)
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HKT = timezone(timedelta(hours=8))

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DOCS_DIR = ROOT_DIR / "docs"

HISTORY_JSON = DATA_DIR / "history_calls.json"
HISTORY_CSV = DATA_DIR / "hk_shipping_agents_calls.csv"
SNAPSHOT_JSON = DATA_DIR / "latest_snapshot.json"
DOCS_DATA_JS = DOCS_DIR / "data.js"
DOCS_DATA_JSON = DOCS_DIR / "data.json"

ENDPOINTS = {
    "due": "https://www.mardep.gov.hk/e_files/en/opendata/RP04005i.XML",
    "arrived": "https://www.mardep.gov.hk/e_files/en/opendata/RP05005i.XML",
    "departed": "https://www.mardep.gov.hk/e_files/en/opendata/RP05505i.XML",
    "inport": "https://www.mardep.gov.hk/e_files/en/opendata/RP06005i.XML",
    "pub_due": "https://www.mardep.gov.hk/e_files/en/pub_services/RP04005.XML",
    "pub_intend_dep": "https://www.mardep.gov.hk/e_files/en/pub_services/RP04505.XML",
    "pub_arrived": "https://www.mardep.gov.hk/e_files/en/pub_services/RP05005.XML",
    "pub_departed": "https://www.mardep.gov.hk/e_files/en/pub_services/RP05505.XML",
    "pub_inport": "https://www.mardep.gov.hk/e_files/en/pub_services/RP06005.XML",
    "locations": "https://www.mardep.gov.hk/e_files/en/pub_services/LOCATION.XML",
}

NON_COMMERCIAL_OGV_TYPES = {
    "PLEASURE VESSEL/ YACHT",
    "TUG",
    "FISHING",
    "PASSENGER",
    "GOVERNMENT",
    "WARSHIP",
}

LAMMA_BUNKERING_KEYWORDS = (
    "SOUTH LAMMA ANCHORAGE",
    "SOUTH WEST LAMMA ANCHORAGE",
    "SOUTH EAST LAMMA",
    "NORTH LAMMA ANCHORAGE",
    "EAST LAMMA ANCHORAGE",
    "WESTERN ANCHORAGE",
    "PUN SHAN SHEK ANCHORAGE",
    "ASSIGNED ANCHORAGE",
    "TUEN MUN IMMIGRATION ANCHORAGE",
    "JUNK BAY",
    "ANCHORAGE",
)

OIL_TERMINAL_KEYWORDS = (
    "EXXON",
    "MOBIL",
    "SHELL OIL",
    "CALTEX",
    "SINOPEC",
    "CRC",
    "OIL TERMINAL",
    "FUEL",
    "LPG",
    "CHEMICAL TERMINAL",
    "TSING YI",
)


def fetch_xml_rows(url: str, timeout: int = 25) -> list[dict[str, str]]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; HK-MARDEP-Analytics/1.0)",
            "Accept": "application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    root = ET.fromstring(raw)
    items = root.findall(".//G_SQL1")
    rows: list[dict[str, str]] = []
    for el in items:
        row = {child.tag.strip().upper(): (child.text or "").strip() for child in el}
        if any(row.values()):
            rows.append(row)
    return rows


def parse_hk_time(val: str) -> str:
    """Parse MARDEP timestamp strings into canonical 'YYYY-MM-DD HH:MM' (HKT)."""
    if not val:
        return ""
    s = re.sub(r"\s+", " ", val.strip()).upper()
    formats = [
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d %H:%M",
        "%d-%b-%Y %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%d-%b-%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return val.strip()


def to_dt(iso_str: str) -> datetime | None:
    if not iso_str:
        return None
    try:
        return datetime.strptime(iso_str[:16], "%Y-%m-%d %H:%M").replace(tzinfo=HKT)
    except ValueError:
        return None


def normalize_agent(name: str) -> str:
    if not name:
        return "UNKNOWN / UNSPECIFIED"
    s = re.sub(r"\s+", " ", name.strip()).upper()
    return s


def normalize_ship_type_group(ship_type: str) -> str:
    st = (ship_type or "").upper()
    if "CONTAINER" in st and "SEMI" not in st:
        return "集装箱船 (Container)"
    if "BULK" in st or "ORE" in st or "CEMENT" in st or "WOODCHIP" in st:
        return "散货船 (Bulk Carrier)"
    if "TANKER" in st or "CHEMICAL" in st or "LPG" in st or "LNG" in st or "LIQUIFIED" in st:
        if "NON-TANKER" in st:
            return "LNG动力非油轮 (LNG-Powered)"
        return "油化气船 (Tanker/Chem/Gas)"
    if "GENERAL" in st or "HEAVY LIFT" in st or "MULTI-PURPOSE" in st:
        return "杂货/多用途船 (General/MPV)"
    if "RORO" in st or "REEFER" in st or "VEHICLE" in st:
        return "滚装/冷藏船 (RoRo/Reefer)"
    if any(k in st for k in ("PLEASURE", "YACHT", "TUG", "FISHING", "PASSENGER")):
        return "非商船/辅助船 (Tug/Pass/Other)"
    return "其他远洋船 (Other)"


def classify_location(loc: str) -> tuple[str, bool]:
    """Return (zone_category, is_anchorage)."""
    u = (loc or "").upper()
    if not u:
        return ("未注明泊位 (Unknown)", False)
    if "KWAICHUNG CONTR" in u or "CONTAINER" in u or re.match(r"^KC\d+", u):
        return ("葵涌集装箱码头 (Container Terminal)", False)
    if "ANCHORAGE" in u:
        if "LAMMA" in u:
            return ("南丫加油锚地 (Lamma Anchorage)", True)
        return ("其他锚地 (Other Anchorage)", True)
    if any(k in u for k in ("EXXON", "MOBIL", "SHELL OIL", "CALTEX", "SINOPEC", "OIL TERMINAL", "CRC")):
        return ("油库/化工码头 (Oil/Chem Terminal)", False)
    if "DOCK" in u or "SHIPYARD" in u or "YIU LIAN" in u:
        return ("船厂/坞修 (Shipyard/Dock)", False)
    if "BUOY" in u:
        return ("系泊浮筒 (Mooring Buoy)", False)
    return ("其他码头/泊位 (Other Berth)", False)


def is_bunkering_candidate(record: dict[str, Any]) -> bool:
    """
    Heuristic to identify probable Hong Kong bunkering/anchorage-service ocean-going calls:
    - Located at an Anchorage (esp. Lamma / Western / Pun Shan Shek / Assigned Anchorage)
    - Commercial ocean-going ship type (excludes Tug / Yacht / Fishing / Passenger)
    - Short-stay call: departed stay <= 48h, or currently in port <= 48h
    """
    if not record.get("is_anchorage"):
        return False
    st = (record.get("ship_type") or "").upper()
    if any(nc in st for nc in NON_COMMERCIAL_OGV_TYPES):
        return False
    if record.get("is_laid_up"):
        return False
    stay = record.get("stay_hours")
    if stay is not None and stay > 48.0:
        return False
    elapsed = record.get("in_port_hours")
    if stay is None and elapsed is not None and elapsed > 48.0:
        return False
    return True


def is_wio_agent(agent_name: str) -> bool:
    return "WIO SHIPPING" in (agent_name or "").upper()


def load_existing_history() -> list[dict[str, Any]]:
    if not HISTORY_JSON.exists():
        return []
    try:
        with HISTORY_JSON.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return data.get("calls", [])
    except Exception as exc:
        print(f"[WARN] Failed reading existing history ({exc}), starting fresh.", file=sys.stderr)
        return []


def resolve_location(raw_loc: str, loc_map: dict[str, str]) -> str:
    if not raw_loc:
        return ""
    code = raw_loc.strip().upper()
    return loc_map.get(code, raw_loc.strip())


def vessel_key(call_sign: str, vessel_name: str) -> str:
    cs = re.sub(r"\s+", "", (call_sign or "").upper())
    vn = re.sub(r"\s+", " ", (vessel_name or "").upper()).strip()
    return cs if cs else vn


def merge_call_record(
    records: list[dict[str, Any]],
    incoming: dict[str, Any],
) -> None:
    """Merge an incoming observation into existing calls list with smart voyage deduplication."""
    vkey = vessel_key(incoming.get("call_sign", ""), incoming.get("vessel_name", ""))
    in_arr = to_dt(incoming.get("arrival_time", ""))
    in_dep = to_dt(incoming.get("departure_time", ""))

    matched: dict[str, Any] | None = None
    for rec in records:
        if vessel_key(rec.get("call_sign", ""), rec.get("vessel_name", "")) != vkey:
            continue
        r_arr = to_dt(rec.get("arrival_time", ""))
        r_dep = to_dt(rec.get("departure_time", ""))

        # Case 1: Both have arrival_time within 6 hours -> same voyage
        if in_arr and r_arr and abs((in_arr - r_arr).total_seconds()) <= 6 * 3600:
            matched = rec
            break

        # Case 2: Incoming is departure-only, existing has arrival_time before departure (within 7 days)
        if not in_arr and in_dep and r_arr:
            diff_h = (in_dep - r_arr).total_seconds() / 3600.0
            if -2.0 <= diff_h <= 168.0:
                if not r_dep or abs((in_dep - r_dep).total_seconds()) <= 6 * 3600:
                    matched = rec
                    break

        # Case 3: Incoming has arrival_time, existing is departure-only after arrival (within 7 days)
        if in_arr and not r_arr and r_dep:
            diff_h = (r_dep - in_arr).total_seconds() / 3600.0
            if -2.0 <= diff_h <= 168.0:
                matched = rec
                break

        # Case 4: Both departure-only within 6 hours
        if in_dep and r_dep and abs((in_dep - r_dep).total_seconds()) <= 6 * 3600:
            matched = rec
            break

    if matched is None:
        records.append(incoming)
        return

    # Merge fields (prefer fuller, non-empty values; prefer full location description over short code)
    for field in (
        "call_sign",
        "vessel_name",
        "ship_type",
        "flag",
        "imo_no",
        "last_port",
        "next_port",
        "max_draft",
        "trip_no",
    ):
        new_val = incoming.get(field)
        if new_val and not matched.get(field):
            matched[field] = new_val

    # Agent: prefer non-unknown
    if incoming.get("agent_name") and incoming["agent_name"] != "UNKNOWN / UNSPECIFIED":
        if not matched.get("agent_name") or matched["agent_name"] == "UNKNOWN / UNSPECIFIED":
            matched["agent_name"] = incoming["agent_name"]

    # Location: prefer longer readable location name
    new_loc = incoming.get("location", "")
    old_loc = matched.get("location", "")
    if new_loc and (not old_loc or len(new_loc) > len(old_loc)):
        matched["location"] = new_loc

    # Timestamps
    if incoming.get("arrival_time") and not matched.get("arrival_time"):
        matched["arrival_time"] = incoming["arrival_time"]
    if incoming.get("departure_time"):
        if not matched.get("departure_time") or incoming["departure_time"] > matched["departure_time"]:
            matched["departure_time"] = incoming["departure_time"]

    # Status progression: Departed overrides In Port / Arrived
    if incoming.get("status") == "Departed" or matched.get("departure_time"):
        matched["status"] = "Departed"
    elif incoming.get("status") == "In Port" and matched.get("status") != "Departed":
        matched["status"] = "In Port"

    # Merge sources list
    srcs = set(matched.get("sources", []))
    srcs.update(incoming.get("sources", []))
    matched["sources"] = sorted(srcs)


def enrich_record(rec: dict[str, Any], now_hkt: datetime) -> dict[str, Any]:
    arr_dt = to_dt(rec.get("arrival_time", ""))
    dep_dt = to_dt(rec.get("departure_time", ""))

    stay_hours: float | None = None
    in_port_hours: float | None = None
    if arr_dt and dep_dt:
        diff = (dep_dt - arr_dt).total_seconds() / 3600.0
        if 0 <= diff <= 24 * 60:
            stay_hours = round(diff, 1)
    elif arr_dt and not dep_dt and rec.get("status") == "In Port":
        elapsed = (now_hkt - arr_dt).total_seconds() / 3600.0
        if elapsed >= 0:
            in_port_hours = round(elapsed, 1)

    # Detect long-term laid-up vessel (arrived > 14 days ago and still in port without departing)
    is_laid_up = False
    if in_port_hours is not None and in_port_hours > 14 * 24:
        is_laid_up = True

    zone_cat, is_anch = classify_location(rec.get("location", ""))
    event_time = rec.get("arrival_time") or rec.get("departure_time") or ""
    event_date = event_time[:10] if len(event_time) >= 10 else ""

    rec["agent_name"] = normalize_agent(rec.get("agent_name", ""))
    rec["ship_type_group"] = normalize_ship_type_group(rec.get("ship_type", ""))
    rec["zone_category"] = zone_cat
    rec["is_anchorage"] = is_anch
    rec["stay_hours"] = stay_hours
    rec["in_port_hours"] = in_port_hours
    rec["is_laid_up"] = is_laid_up
    rec["is_bunkering_candidate"] = is_bunkering_candidate(rec)
    rec["is_wio"] = is_wio_agent(rec["agent_name"])
    rec["event_time"] = event_time
    rec["event_date"] = event_date
    return rec


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    now_hkt = datetime.now(HKT)
    now_str = now_hkt.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[INFO] Fetching Hong Kong Marine Department XML feeds at {now_str} HKT...")

    # 1. Fetch Location Code Map
    loc_map: dict[str, str] = {}
    try:
        for row in fetch_xml_rows(ENDPOINTS["locations"]):
            code = row.get("CODE", "").strip().upper()
            desc = row.get("DESCRIPTION", "").strip()
            if code and desc:
                loc_map[code] = desc
        print(f"[INFO] Loaded {len(loc_map)} MARDEP location codes.")
    except Exception as exc:
        print(f"[WARN] Could not fetch LOCATION.XML: {exc}", file=sys.stderr)

    # 2. Fetch primary opendata + supplementary pub_services feeds
    feeds: dict[str, list[dict[str, str]]] = {}
    for key in (
        "arrived",
        "departed",
        "inport",
        "due",
        "pub_arrived",
        "pub_departed",
        "pub_inport",
        "pub_due",
        "pub_intend_dep",
    ):
        try:
            feeds[key] = fetch_xml_rows(ENDPOINTS[key])
            print(f"[INFO] {key:15s}: {len(feeds[key]):4d} rows")
        except Exception as exc:
            feeds[key] = []
            print(f"[WARN] Failed fetching {key}: {exc}", file=sys.stderr)

    if not any(feeds[k] for k in ("arrived", "departed", "inport", "due")):
        print("[ERROR] All primary MARDEP opendata endpoints failed!", file=sys.stderr)
        return 1

    # Build quick metadata lookup from pub_due / pub_intend_dep / due for enrichment
    enrichment_by_vkey: dict[str, dict[str, str]] = {}
    for row in feeds["pub_due"] + feeds["due"]:
        vk = vessel_key(row.get("CALL_SIGN", ""), row.get("VESSEL_NAME", ""))
        if not vk:
            continue
        info = enrichment_by_vkey.setdefault(vk, {})
        if row.get("LAST_PORT") and not info.get("last_port"):
            info["last_port"] = row["LAST_PORT"]
        if row.get("FLAG") and not info.get("flag"):
            info["flag"] = row["FLAG"]
    for row in feeds["pub_intend_dep"]:
        vk = vessel_key(row.get("CALL_SIGN", ""), row.get("VESSEL_NAME", ""))
        if not vk:
            continue
        info = enrichment_by_vkey.setdefault(vk, {})
        if row.get("NEXT_PORT") and not info.get("next_port"):
            info["next_port"] = row["NEXT_PORT"]
        if row.get("FLAG") and not info.get("flag"):
            info["flag"] = row["FLAG"]

    # 3. Load historical calls and merge all observed port calls
    records = load_existing_history()
    before_count = len(records)

    # 3a. OpenData Arrived (last 36h)
    for r in feeds["arrived"]:
        vk = vessel_key(r.get("CALL_SIGN", ""), r.get("VESSEL_NAME", ""))
        extra = enrichment_by_vkey.get(vk, {})
        merge_call_record(
            records,
            {
                "call_sign": r.get("CALL_SIGN", ""),
                "vessel_name": r.get("VESSEL_NAME", ""),
                "ship_type": r.get("SHIP_TYPE", ""),
                "agent_name": normalize_agent(r.get("AGENT_NAME", "")),
                "location": resolve_location(r.get("CURRENT_LOCATION", ""), loc_map),
                "arrival_time": parse_hk_time(r.get("ARRIVAL_TIME", "")),
                "departure_time": "",
                "status": "Departed" if r.get("REMARK", "").lower() == "departed" else "Arrived",
                "flag": extra.get("flag", ""),
                "imo_no": "",
                "last_port": extra.get("last_port", ""),
                "next_port": extra.get("next_port", ""),
                "max_draft": "",
                "trip_no": "",
                "sources": ["RP05005i"],
            },
        )

    # 3b. OpenData Departed (last 36h)
    for r in feeds["departed"]:
        vk = vessel_key(r.get("CALL_SIGN", ""), r.get("VESSEL_NAME", ""))
        extra = enrichment_by_vkey.get(vk, {})
        merge_call_record(
            records,
            {
                "call_sign": r.get("CALL_SIGN", ""),
                "vessel_name": r.get("VESSEL_NAME", ""),
                "ship_type": r.get("SHIP_TYPE", ""),
                "agent_name": normalize_agent(r.get("AGENT_NAME", "")),
                "location": resolve_location(r.get("LAST_BERTH", ""), loc_map),
                "arrival_time": "",
                "departure_time": parse_hk_time(r.get("ATD_TIME", "")),
                "status": "Departed",
                "flag": extra.get("flag", ""),
                "imo_no": "",
                "last_port": extra.get("last_port", ""),
                "next_port": extra.get("next_port", ""),
                "max_draft": "",
                "trip_no": "",
                "sources": ["RP05505i"],
            },
        )

    # 3c. OpenData In Port
    inport_list: list[dict[str, Any]] = []
    for r in feeds["inport"]:
        vk = vessel_key(r.get("CALL_SIGN", ""), r.get("VESSEL_NAME", ""))
        extra = enrichment_by_vkey.get(vk, {})
        loc = resolve_location(r.get("CURRENT_LOCATION", ""), loc_map)
        arr_t = parse_hk_time(r.get("ARRIVAL_TIME", ""))
        item = {
            "call_sign": r.get("CALL_SIGN", ""),
            "vessel_name": r.get("VESSEL_NAME", ""),
            "ship_type": r.get("SHIP_TYPE", ""),
            "agent_name": normalize_agent(r.get("AGENT_NAME", "")),
            "location": loc,
            "arrival_time": arr_t,
            "departure_time": "",
            "status": "In Port",
            "flag": r.get("FLAG", "") or extra.get("flag", ""),
            "imo_no": r.get("IMO_NO", ""),
            "last_port": extra.get("last_port", ""),
            "next_port": extra.get("next_port", ""),
            "max_draft": "",
            "trip_no": "",
            "sources": ["RP06005i"],
        }
        merge_call_record(records, dict(item))
        inport_list.append(enrich_record(dict(item), now_hkt))

    # 3d. Supplementary pub_services Arrived / Departed / In Port (wider history + Flag/Last/Next Port/Draft)
    for r in feeds["pub_arrived"]:
        merge_call_record(
            records,
            {
                "call_sign": r.get("CALL_SIGN", ""),
                "vessel_name": r.get("VESSEL_NAME", ""),
                "ship_type": r.get("SHIP_TYPE", ""),
                "agent_name": normalize_agent(r.get("AGENT_NAME", "")),
                "location": resolve_location(r.get("BERTH", ""), loc_map),
                "arrival_time": parse_hk_time(r.get("ATA_TIME", "")),
                "departure_time": "",
                "status": "Arrived",
                "flag": r.get("FLAG", ""),
                "imo_no": "",
                "last_port": r.get("LAST_PORT", ""),
                "next_port": "",
                "max_draft": r.get("VESSEL_MAX_DRAFT", ""),
                "trip_no": "",
                "sources": ["RP05005"],
            },
        )

    for r in feeds["pub_departed"]:
        merge_call_record(
            records,
            {
                "call_sign": r.get("CALL_SIGN", ""),
                "vessel_name": r.get("VESSEL_NAME", ""),
                "ship_type": r.get("SHIP_TYPE", ""),
                "agent_name": normalize_agent(r.get("AGENT_NAME", "")),
                "location": resolve_location(r.get("BERTH", ""), loc_map),
                "arrival_time": "",
                "departure_time": parse_hk_time(r.get("ATD_TIME", "")),
                "status": "Departed",
                "flag": r.get("FLAG", ""),
                "imo_no": "",
                "last_port": "",
                "next_port": r.get("NEXT_PORT", ""),
                "max_draft": "",
                "trip_no": "",
                "sources": ["RP05505"],
            },
        )

    for r in feeds["pub_inport"]:
        merge_call_record(
            records,
            {
                "call_sign": r.get("CALL_SIGN", ""),
                "vessel_name": r.get("VESSEL_NAME", ""),
                "ship_type": r.get("SHIP_TYPE", ""),
                "agent_name": normalize_agent(r.get("AGENT_NAME", "")),
                "location": resolve_location(r.get("CURRENT_LOCATION", ""), loc_map),
                "arrival_time": parse_hk_time(r.get("ARRIVAL_TIME", "")),
                "departure_time": "",
                "status": "In Port",
                "flag": r.get("FLAG", ""),
                "imo_no": r.get("IMO_NO", ""),
                "last_port": "",
                "next_port": "",
                "max_draft": "",
                "trip_no": r.get("TRIP_NO", ""),
                "sources": ["RP06005"],
            },
        )

    # 3e. Due to Arrive (upcoming 36h+ radar)
    due_list: list[dict[str, Any]] = []
    pub_due_flags = {
        vessel_key(r.get("CALL_SIGN", ""), r.get("VESSEL_NAME", "")): r.get("FLAG", "")
        for r in feeds["pub_due"]
    }
    for r in feeds["due"]:
        vk = vessel_key(r.get("CALL_SIGN", ""), r.get("VESSEL_NAME", ""))
        ag = normalize_agent(r.get("AGENT_NAME", ""))
        due_list.append(
            {
                "call_sign": r.get("CALL_SIGN", ""),
                "vessel_name": r.get("VESSEL_NAME", ""),
                "ship_type": r.get("SHIP_TYPE", ""),
                "ship_type_group": normalize_ship_type_group(r.get("SHIP_TYPE", "")),
                "agent_name": ag,
                "is_wio": is_wio_agent(ag),
                "last_port": r.get("LAST_PORT", ""),
                "flag": pub_due_flags.get(vk, ""),
                "eta": parse_hk_time(r.get("ETA", "")),
                "pasi": r.get("PASI", ""),
                "status": r.get("STATUS", ""),
            }
        )
    due_list.sort(key=lambda x: x.get("eta", ""))

    # 4. Re-enrich all historical records & sort newest first
    enriched_records = [enrich_record(rec, now_hkt) for rec in records]
    enriched_records.sort(key=lambda x: x.get("event_time", ""), reverse=True)

    # Compute active tracking date range (excluding old laid-up vessels from >30d ago)
    recent_dates = sorted(
        {r["event_date"] for r in enriched_records if r.get("event_date") and not r.get("is_laid_up")}
    )

    inport_list.sort(key=lambda x: x.get("arrival_time", ""), reverse=True)

    # 5. Save persistent history JSON
    with HISTORY_JSON.open("w", encoding="utf-8") as f:
        json.dump(enriched_records, f, ensure_ascii=False, indent=2)

    # 6. Save Excel-friendly CSV (UTF-8 with BOM)
    csv_fields = [
        "event_date",
        "event_time",
        "vessel_name",
        "call_sign",
        "imo_no",
        "flag",
        "agent_name",
        "is_wio",
        "ship_type",
        "ship_type_group",
        "location",
        "zone_category",
        "is_anchorage",
        "is_bunkering_candidate",
        "arrival_time",
        "departure_time",
        "stay_hours",
        "status",
        "last_port",
        "next_port",
        "max_draft",
    ]
    with HISTORY_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        writer.writeheader()
        for rec in enriched_records:
            if not rec.get("is_laid_up"):
                writer.writerow(rec)

    # 7. Build Dashboard Bundle (JSON + JS for seamless file:// & GitHub Pages support)
    payload = {
        "meta": {
            "company_focus": "WIO SHIPPING SERVICE LIMITED",
            "company_cn": "全益船務有限公司",
            "updated_at_hkt": now_str,
            "data_source": "香港海事處官方公開數據 (mardep.gov.hk / DATA.GOV.HK)",
            "total_records": len([r for r in enriched_records if not r.get("is_laid_up")]),
            "laid_up_excluded": len([r for r in enriched_records if r.get("is_laid_up")]),
            "date_min": recent_dates[0] if recent_dates else "",
            "date_max": recent_dates[-1] if recent_dates else "",
            "tracked_days": len(recent_dates),
            "in_port_count": len(inport_list),
            "due_count": len(due_list),
        },
        "calls": enriched_records,
        "in_port": inport_list,
        "due_to_arrive": due_list,
    }

    with SNAPSHOT_JSON.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with DOCS_DATA_JSON.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    with DOCS_DATA_JS.open("w", encoding="utf-8") as f:
        f.write("// Auto-generated by scripts/fetch_mardep.py — Do not edit manually\n")
        f.write("window.MARDEP_DATA = ")
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    active_calls = [r for r in enriched_records if not r.get("is_laid_up")]
    bunker_calls = [r for r in active_calls if r.get("is_bunkering_candidate")]
    wio_calls = [r for r in active_calls if r.get("is_wio")]
    print(
        f"[DONE] Saved {len(active_calls)} active OGV calls "
        f"(+{len(enriched_records) - before_count} new), "
        f"{len(bunker_calls)} anchorage/bunkering calls, "
        f"{len(wio_calls)} WIO Shipping calls, "
        f"{len(inport_list)} in port, {len(due_list)} due to arrive."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
