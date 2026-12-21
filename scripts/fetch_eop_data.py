#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Downloads ALL statutory pre-procurement signals for 2027 from the official public
CAIS EOP REST API (https://service.eop.bg/api/v1):
1. Art. 230a ZOP Annual Indicative Procurement Plans (2027 JSON + official .xlsx)
   for all ~295 target organizations in roster.py.
2. Art. 23 ZOP Prior Information / Periodic Indicative Notices (both org-level and
   nationwide 2026 eForms EF4-EF15, E1, F01, F04, F07, F08, F16, T1).
3. Art. 44 ZOP Market Consultations (Пазарни консултации, ProcedureType=19)
   published in H2 2026 nationwide.
"""

import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from roster import ORG_GROUPS, TARGET_ORGS

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(BASE_DIR, "raw")
RAW_PLANS_DIR = os.path.join(RAW_DIR, "plans_2027")
RAW_PINS_DIR = os.path.join(RAW_DIR, "preliminary_notices")
CACHE_ORGS_FILE = os.path.join(RAW_DIR, "all_cais_orgs.json")

API_BASE = "https://service.eop.bg/api/v1"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://app.eop.bg",
    "Referer": "https://app.eop.bg/today",
}
SSL_CTX = ssl.create_default_context()

# All statutory pre-procurement PublicationFormTypes (legacy TED + modern eForms)
PIN_FORM_TYPES = [1, 4, 7, 8, 16, 26, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 80]


def slugify(text: str) -> str:
    bg_map = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ж': 'zh',
        'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n',
        'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f',
        'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sht', 'ъ': 'a', 'ь': 'y',
        'ю': 'yu', 'я': 'ya',
    }
    out = []
    for ch in text.lower():
        if ch in bg_map:
            out.append(bg_map[ch])
        elif ch.isalnum():
            out.append(ch)
        else:
            out.append('_')
    slug = re.sub(r'_+', '_', ''.join(out)).strip('_')
    return slug[:60]


def http_json(url: str, payload=None, referer=None, retries: int = 3, timeout: int = 50):
    hdrs = dict(HEADERS)
    if referer:
        hdrs["Referer"] = referer
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"

    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
            with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
                raw = resp.read()
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}"
            if e.code in (400, 404):
                return None
            time.sleep(1.2 * attempt)
        except Exception as e:
            last_err = str(e)
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"Failed {url} after {retries} attempts: {last_err}")


def load_cais_directory():
    os.makedirs(RAW_DIR, exist_ok=True)
    # Refresh directory if older than 2 days or missing
    need_refresh = (not os.path.exists(CACHE_ORGS_FILE)) or ((time.time() - os.path.getmtime(CACHE_ORGS_FILE)) > 172800)
    if need_refresh:
        print("Refreshing full CAIS EOP contracting authority directory...", flush=True)
        data = http_json(
            f"{API_BASE}/Search/GetContractingAuthoritySearchResult",
            payload={"Request": {"StartIndex": 1, "EndIndex": 7500}},
            timeout=60,
        )
        with open(CACHE_ORGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    else:
        data = json.load(open(CACHE_ORGS_FILE, encoding="utf-8"))
    return {o["OrganizationId"]: o for o in data.get("CurrentPageResults", [])}


def fetch_one_org(org_tuple, dir_map):
    org_id, group_key, short_name, is_security_org = org_tuple
    group_info = ORG_GROUPS[group_key]
    org_dir = os.path.join(RAW_PLANS_DIR, group_info["folder"])
    os.makedirs(org_dir, exist_ok=True)

    meta = dir_map.get(org_id, {})
    official_name = meta.get("OrganizationName") or short_name
    eik = str(meta.get("RegistryNumber") or "")
    batch_no = meta.get("BatchNumber")
    city = meta.get("City") or ""
    guid = meta.get("OrganizationGuid") or ""
    pn_count_meta = meta.get("PreliminaryNoticeCount") or 0
    tender_count_meta = meta.get("TenderCount") or 0

    slug = slugify(short_name)
    buyer_url = f"https://app.eop.bg/buyer/{org_id}"

    result = {
        "organization_id": org_id,
        "organization_guid": guid,
        "group_key": group_key,
        "group_label": group_info["label"],
        "short_name": short_name,
        "official_name": official_name,
        "eik": eik,
        "batch_number": batch_no,
        "city": city,
        "is_security_org": is_security_org,
        "buyer_url": buyer_url,
        "historical_tender_count": tender_count_meta,
        "preliminary_notice_count_total": pn_count_meta,
        "has_2027_plan": False,
        "plan_id": None,
        "plan_version": None,
        "published_date": None,
        "confirmation_date": None,
        "published_years": [],
        "item_count": 0,
        "json_path": None,
        "xlsx_path": None,
        "xlsx_size_bytes": 0,
        "pins_2026_2027_count": 0,
        "pins_json_path": None,
        "error": None,
    }

    try:
        # 1. Always fetch latest 2027 Annual Procurement Plan JSON (catches new versions v2/v3!)
        plan_url = f"{API_BASE}/PublicBuyerProfile/GetPublicBuyerProfileAnnualProcurementPlan?organizationId={org_id}&year=2027"
        plan_data = http_json(plan_url, referer=buyer_url)

        if plan_data and isinstance(plan_data, dict):
            result["published_years"] = plan_data.get("PublishedYears") or []
            versions = plan_data.get("Versions") or []
            if versions:
                latest = max(versions, key=lambda v: (v.get("Plan") or {}).get("PlanVersion", 0))
                plan_meta = latest.get("Plan") or {}
                items = latest.get("Items") or []
                ver = plan_meta.get("PlanVersion", 1)

                result["has_2027_plan"] = True
                result["plan_id"] = plan_meta.get("Id")
                result["plan_version"] = ver
                result["published_date"] = plan_meta.get("PublishedDate")
                result["confirmation_date"] = plan_meta.get("ConfirmationDate")
                result["item_count"] = len(items)

                json_rel = os.path.join("raw", "plans_2027", group_info["folder"], f"{org_id}_{slug}_2027_v{ver}.json")
                json_abs = os.path.join(BASE_DIR, json_rel)
                with open(json_abs, "w", encoding="utf-8") as f:
                    json.dump(plan_data, f, ensure_ascii=False)
                result["json_path"] = json_rel

                # 2. Download official .xlsx if not already downloaded for this version
                xlsx_rel = os.path.join("raw", "plans_2027", group_info["folder"], f"{org_id}_{slug}_2027_v{ver}.xlsx")
                xlsx_abs = os.path.join(BASE_DIR, xlsx_rel)
                if not (os.path.exists(xlsx_abs) and os.path.getsize(xlsx_abs) > 1000):
                    xlsx_url = f"{API_BASE}/PublicBuyerProfile/DownloadPublicBuyerProfileAnnualProcurementPlanFileContent?organizationId={org_id}&year=2027&cultureAbbreviation=bg-BG"
                    byte_arr = http_json(xlsx_url, referer=buyer_url, timeout=60)
                    if isinstance(byte_arr, list) and len(byte_arr) > 4:
                        raw_bytes = bytes(byte_arr)
                        with open(xlsx_abs, "wb") as f:
                            f.write(raw_bytes)
                        result["xlsx_path"] = xlsx_rel
                        result["xlsx_size_bytes"] = len(raw_bytes)
                else:
                    result["xlsx_path"] = xlsx_rel
                    result["xlsx_size_bytes"] = os.path.getsize(xlsx_abs)

        # 3. Org-level Art. 23 Preliminary Notices
        if pn_count_meta > 0 and guid:
            os.makedirs(RAW_PINS_DIR, exist_ok=True)
            end_idx = min(pn_count_meta, 200)
            pin_resp = http_json(
                f"{API_BASE}/Search/GetPreliminaryNoticesByOrganization",
                payload={
                    "Request": {
                        "ParticipantGuid": guid,
                        "OrderColumn": "TedPublishDate",
                        "OrderAscending": False,
                        "StartIndex": 1,
                        "EndIndex": end_idx,
                    }
                },
                referer=buyer_url,
            )
            if pin_resp and pin_resp.get("CurrentPageResults"):
                pins_all = pin_resp["CurrentPageResults"]
                pins_recent = [p for p in pins_all if str(p.get("TedPublishDate") or "").startswith(("2026", "2027"))]
                result["pins_2026_2027_count"] = len(pins_recent)
                pins_rel = os.path.join("raw", "preliminary_notices", f"{org_id}_{slug}_pins.json")
                with open(os.path.join(BASE_DIR, pins_rel), "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "organization_id": org_id,
                            "short_name": short_name,
                            "official_name": official_name,
                            "total_count": pin_resp.get("ResultsCount", len(pins_all)),
                            "fetched_count": len(pins_all),
                            "recent_2026_2027_count": len(pins_recent),
                            "recent_2026_2027": pins_recent,
                            "all_fetched": pins_all,
                        },
                        f,
                        ensure_ascii=False,
                        indent=2,
                    )
                result["pins_json_path"] = pins_rel

    except Exception as e:
        result["error"] = str(e)

    return result


def fetch_nationwide_eforms_pins():
    """Fetch ALL 2026-2027 eForms & TED Preliminary Notices nationwide (Art. 23 ZOP)."""
    os.makedirs(RAW_PINS_DIR, exist_ok=True)
    print("Fetching nationwide 2026-2027 eForms Preliminary Notices (EF4-EF15, E1, F01-F16, T1)...", flush=True)
    all_docs = []
    start = 1
    page_size = 200
    while True:
        resp = http_json(
            f"{API_BASE}/Search/GetDocumentsAdvancedSearchResult",
            payload={
                "Request": {
                    "PublishedStartDate": "2026-01-01T00:00:00Z",
                    "PublicationFormTypes": PIN_FORM_TYPES,
                    "StartIndex": start,
                    "EndIndex": start + page_size - 1,
                }
            },
        )
        rows = (resp or {}).get("CurrentPageResults") or []
        total = (resp or {}).get("ResultsCount") or 0
        all_docs.extend(rows)
        if len(all_docs) >= total or not rows:
            break
        start += page_size

    out_path = os.path.join(RAW_PINS_DIR, "eforms_pins_2026_nationwide.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"total_count": len(all_docs), "fetched_at": datetime.utcnow().isoformat() + "Z", "documents": all_docs}, f, ensure_ascii=False, indent=2)
    print(f"  -> Saved {len(all_docs)} nationwide eForms PIN documents.", flush=True)
    return len(all_docs)


def fetch_nationwide_market_consultations():
    """Fetch ALL H2 2026 Market Consultations (Пазарни консултации по чл. 44 ЗОП, ProcedureType=19)."""
    print("Fetching nationwide H2 2026 Market Consultations (Art. 44 ZOP, ProcedureType=19)...", flush=True)
    all_mc = []
    start = 1
    page_size = 250
    while True:
        resp = http_json(
            f"{API_BASE}/Search/GetPublishedTendersAdvancedSearchResult",
            payload={
                "Request": {
                    "PublishStartDate": "2026-07-01T00:00:00Z",
                    "ProcedureType": 19,
                    "StartIndex": start,
                    "EndIndex": start + page_size - 1,
                }
            },
            timeout=60,
        )
        rows = (resp or {}).get("CurrentPageResults") or []
        total = (resp or {}).get("ResultsCount") or 0
        all_mc.extend(rows)
        if len(all_mc) >= total or not rows:
            break
        start += page_size

    out_path = os.path.join(RAW_DIR, "market_consultations_2026_h2.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"total_count": len(all_mc), "fetched_at": datetime.utcnow().isoformat() + "Z", "consultations": all_mc}, f, ensure_ascii=False)
    print(f"  -> Saved {len(all_mc)} H2 2026 Market Consultations.", flush=True)
    return len(all_mc)


def main():
    t0 = time.time()
    # Deduplicate TARGET_ORGS by org_id preserving order
    seen_ids = set()
    unique_targets = []
    for t in TARGET_ORGS:
        if t[0] not in seen_ids:
            seen_ids.add(t[0])
            unique_targets.append(t)

    dir_map = load_cais_directory()
    print(f"Loaded {len(dir_map)} contracting authorities from CAIS EOP directory.")
    print(f"Fetching 2027 Annual Plans + official .xlsx + Art. 23 PINs for {len(unique_targets)} target organizations...", flush=True)

    manifest = []
    done = 0
    published_cnt = 0
    total_items = 0
    total_xlsx = 0

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(fetch_one_org, org, dir_map): org for org in unique_targets}
        for fut in as_completed(futures):
            res = fut.result()
            manifest.append(res)
            done += 1
            if res["has_2027_plan"]:
                published_cnt += 1
                total_items += res["item_count"]
                if res["xlsx_path"]:
                    total_xlsx += 1
            status = f"OK ({res['item_count']} items, v{res['plan_version']}, xlsx={res['xlsx_size_bytes']//1024}KB)" if res["has_2027_plan"] else (f"ERR: {res['error']}" if res["error"] else "NO 2027 PLAN")
            if done % 25 == 0 or done == len(unique_targets) or res["error"]:
                print(f"[{done:3d}/{len(unique_targets)}] {res['short_name'][:48]:48s} -> {status}", flush=True)

    eforms_pins_cnt = fetch_nationwide_eforms_pins()
    mc_cnt = fetch_nationwide_market_consultations()

    manifest.sort(key=lambda r: (ORG_GROUPS[r["group_key"]]["order"], -r["item_count"], r["short_name"]))

    manifest_path = os.path.join(RAW_DIR, "fetch_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "fetched_at": datetime.utcnow().isoformat() + "Z",
                "target_org_count": len(unique_targets),
                "published_2027_count": published_cnt,
                "total_plan_items": total_items,
                "total_xlsx_downloaded": total_xlsx,
                "eforms_pins_2026_count": eforms_pins_cnt,
                "market_consultations_h2_2026_count": mc_cnt,
                "organizations": manifest,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    elapsed = time.time() - t0
    print(f"\nDONE in {elapsed:.1f}s!")
    print(f"  Target orgs:              {len(unique_targets)}")
    print(f"  Published 2027 plans:     {published_cnt} ({published_cnt*100/len(unique_targets):.1f}%)")
    print(f"  Total 2027 plan items:    {total_items:,}")
    print(f"  Official .xlsx files:     {total_xlsx}")
    print(f"  eForms PINs (2026):       {eforms_pins_cnt}")
    print(f"  Market Consultations H26: {mc_cnt}")


if __name__ == "__main__":
    main()
