#!/usr/bin/env python3
"""Fetch official The ANGLE 7-floor SVG floorplans and safely merge/enrich dashboard_data.js."""

import json
import re
import urllib.request
from pathlib import Path
from typing import Dict, List

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
FLOORPLANS_JS = DATA_DIR / "floorplans.js"
DASHBOARD_JS = DATA_DIR / "dashboard_data.js"

UA_HEADERS = {"User-Agent": "Mozilla/5.0"}
FLOORS_PAGE_URL = "https://www.theangle.com.hk/tc/floors"
FALLBACK_BUNDLE_URL = "https://www.theangle.com.hk/build/assets/main-1f3b8c88.js"
API_SHOPS_URL = "https://www.theangle.com.hk/api/shops?locale=zh-HK"
API_DINES_URL = "https://www.theangle.com.hk/api/dines?locale=zh-HK"

PREFIX_TO_FLOOR = {
    "G": "G/F",
    "L1": "1/F",
    "L6": "6/F",
    "L7": "7/F",
    "L8": "8/F",
    "L9": "9/F",
    "L10": "10/F",
}
FLOORS_ORDER = ["G/F", "1/F", "2/F", "6/F", "7/F", "8/F", "9/F", "10/F"]


def fetch_text(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers=UA_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def find_main_bundle_url() -> str:
    try:
        html = fetch_text(FLOORS_PAGE_URL, timeout=15)
        m = re.search(
            r'https://www\.theangle\.com\.hk/build/assets/main-[a-zA-Z0-9_-]+\.js',
            html,
        )
        if m:
            return m.group(0)
        m2 = re.search(r'/build/assets/main-[a-zA-Z0-9_-]+\.js', html)
        if m2:
            return "https://www.theangle.com.hk" + m2.group(0)
    except Exception as exc:
        print(f"[warn] Failed to inspect {FLOORS_PAGE_URL}: {exc}")
    return FALLBACK_BUNDLE_URL


def detect_floor_key(svg_text: str) -> str:
    ms = re.search(r'<g[^>]*id="map-shop"[^>]*>([\s\S]*?)</g>', svg_text)
    if not ms:
        return ""
    shop_ids = re.findall(r'id="([^"]+)"', ms.group(1))
    counts: Dict[str, int] = {}
    for sid in shop_ids:
        prefix = sid.split("-", 1)[0]
        if prefix in PREFIX_TO_FLOOR:
            fl = PREFIX_TO_FLOOR[prefix]
            counts[fl] = counts.get(fl, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def compact_svg(svg_text: str) -> str:
    s = re.sub(r"(\d+\.\d)\d+", r"\1", svg_text)
    s = re.sub(r">\s+<", "><", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()


def build_floorplans() -> Dict[str, str]:
    bundle_url = find_main_bundle_url()
    print(f"[info] Fetching bundle: {bundle_url}")
    js = fetch_text(bundle_url, timeout=30)
    svgs = re.findall(r"<svg[\s\S]*?</svg>", js)
    map_svgs = [s for s in svgs if 'id="map-shop"' in s]
    print(f"[info] Found {len(map_svgs)} map SVGs (out of {len(svgs)} total SVGs)")

    floor_map: Dict[str, str] = {}
    for svg in map_svgs:
        fl = detect_floor_key(svg)
        if not fl:
            print("[warn] Could not detect floor key for an SVG block; skipping.")
            continue
        compacted = compact_svg(svg)
        floor_map[fl] = compacted
        print(f"  - {fl}: {len(svg)/1024:.1f} KB -> {len(compacted)/1024:.1f} KB")

    expected = ["G/F", "1/F", "6/F", "7/F", "8/F", "9/F", "10/F"]
    missing = [f for f in expected if f not in floor_map]
    if missing:
        raise RuntimeError(f"Missing expected floor SVGs: {missing}")

    ordered = {f: floor_map[f] for f in expected}
    out_js = "window.FLOORPLAN_SVGS = " + json.dumps(ordered, ensure_ascii=False) + ";\n"
    FLOORPLANS_JS.write_text(out_js, encoding="utf-8")
    total_kb = FLOORPLANS_JS.stat().st_size / 1024
    print(f"[ok] Wrote {FLOORPLANS_JS} ({total_kb:.1f} KB)")
    return ordered


def normalize_unit_key(raw: str) -> str:
    if not raw:
        return ""
    s = str(raw).strip().lower()
    s = re.sub(r"^(?:l\d+|g/f|\d+/f|g)\s*[-–—]\s*", "", s)
    s = s.replace("kiosk no.", "kiosk").replace("kiosk no", "kiosk")
    s = re.sub(r"[\s,，、\-–—_]+", "", s)
    s = re.sub(r"^g(?=\d)", "", s)
    s = re.sub(r"&g(?=\d)", "&", s)
    return s


def merge_notes(a: str, b: str) -> str:
    parts: List[str] = []
    for txt in (a, b):
        for line in str(txt or "").splitlines():
            t = line.strip()
            if t and t not in parts:
                parts.append(t)
    return "\n".join(parts)


def merge_phones(p1: str, p2: str) -> str:
    tokens: List[str] = []
    for raw in (p1, p2):
        for part in re.split(r"[;；/、\n]+", str(raw or "")):
            t = part.strip()
            if not t or t in ("—", "-", "N/A", "TBC"):
                continue
            compact = re.sub(r"\s+", "", t)
            if not any(re.sub(r"\s+", "", ex) == compact for ex in tokens):
                tokens.append(t)
    return "; ".join(tokens) if tokens else "—"


def update_dashboard_data() -> None:
    raw = DASHBOARD_JS.read_text(encoding="utf-8")
    prefix = "window.DASHBOARD_DATA ="
    if prefix not in raw:
        raise RuntimeError("Unexpected dashboard_data.js format")
    payload = raw.split(prefix, 1)[1].strip().rstrip(";")
    data = json.loads(payload)

    shops: List[dict] = data.get("shops", [])
    print(f"[info] Loaded {len(shops)} shops from dashboard_data.js")

    # 1) Merge Dairy Queen duplicate on 1/F (id="116" + id="kiosk116")
    s_116 = next((s for s in shops if s.get("id") == "116"), None)
    s_k116 = next((s for s in shops if s.get("id") == "kiosk116"), None)
    if s_116 and s_k116:
        merged_dq = dict(s_k116)
        merged_dq["id"] = "kiosk116"
        merged_dq["unit"] = "Kiosk 116"
        merged_dq["phone"] = merge_phones(s_116.get("phone", ""), s_k116.get("phone", ""))
        merged_dq["hours"] = s_k116.get("hours") or s_116.get("hours") or "11:00-21:00"
        merged_dq["logoUrl"] = s_k116.get("logoUrl") or s_116.get("logoUrl") or ""
        merged_dq["thumbnailUrl"] = s_k116.get("thumbnailUrl") or s_116.get("thumbnailUrl") or ""
        merged_dq["officialDesc"] = s_k116.get("officialDesc") or s_116.get("officialDesc") or ""
        merged_dq["note"] = merge_notes(s_116.get("note", ""), s_k116.get("note", ""))
        merged_dq["updatedDate"] = max(s_116.get("updatedDate", ""), s_k116.get("updatedDate", ""))
        shops = [merged_dq if s.get("id") == "kiosk116" else s for s in shops if s.get("id") != "116"]
        print("[ok] Merged 1/F Dairy Queen (116 + kiosk116 -> Kiosk 116)")

    # 2) Merge Hobbyland x Battleground duplicate on 7/F (id="701703&705706" + id="701706")
    s_h1 = next((s for s in shops if s.get("id") == "701703&705706"), None)
    s_h2 = next((s for s in shops if s.get("id") == "701706"), None)
    if s_h1 and s_h2:
        merged_hb = dict(s_h2)
        merged_hb["id"] = "701706"
        merged_hb["unit"] = "701-706"
        merged_hb["name"] = s_h2.get("name") or s_h1.get("name")
        merged_hb["phone"] = merge_phones(s_h2.get("phone", ""), s_h1.get("phone", ""))
        merged_hb["hours"] = "11:00-21:00（模型玩具部）\n11:00-21:00（卡牌部）"
        merged_hb["logoUrl"] = s_h2.get("logoUrl") or s_h1.get("logoUrl") or ""
        merged_hb["thumbnailUrl"] = s_h2.get("thumbnailUrl") or s_h1.get("thumbnailUrl") or ""
        merged_hb["officialDesc"] = s_h2.get("officialDesc") or s_h1.get("officialDesc") or ""
        merged_hb["note"] = merge_notes(s_h1.get("note", ""), s_h2.get("note", ""))
        merged_hb["updatedDate"] = max(s_h1.get("updatedDate", ""), s_h2.get("updatedDate", ""))
        shops = [merged_hb if s.get("id") == "701706" else s for s in shops if s.get("id") != "701703&705706"]
        print("[ok] Merged 7/F Hobbyland (701703&705706 + 701706 -> 701-706)")

    # 3) Safely enrich missing logoUrl / thumbnailUrl from live official API (do NOT overwrite manual phone/note)
    try:
        api_shops = json.loads(fetch_text(API_SHOPS_URL, timeout=15)).get("data", [])
        api_dines = json.loads(fetch_text(API_DINES_URL, timeout=15)).get("data", [])
        api_all = [(x, "shops") for x in api_shops] + [(x, "dines") for x in api_dines]

        by_key = {normalize_unit_key(s.get("unit", "")): s for s in shops}
        # Extra key aliases for lookup
        aliases = {
            "116": "kiosk116",
            "701703&705706": "701706",
            "g06&g26a": "g06&26a",
        }
        enriched_logos = 0
        for item, src in api_all:
            k = normalize_unit_key(item.get("shop_number", ""))
            k = aliases.get(k, k)
            target = by_key.get(k)
            if not target:
                # try fuzzy match by exact name on same floor
                nm = str(item.get("shop_name", "")).strip().lower()
                for cand in shops:
                    if nm and cand.get("name", "").strip().lower() == nm:
                        target = cand
                        break
            if not target:
                continue
            logo_src = (item.get("logo") or {}).get("src") or ""
            thumb_src = (item.get("thumbnail") or {}).get("src") or ""
            if logo_src and not target.get("logoUrl"):
                target["logoUrl"] = logo_src
                enriched_logos += 1
            if thumb_src and not target.get("thumbnailUrl"):
                target["thumbnailUrl"] = thumb_src
            if not target.get("sourceType"):
                target["sourceType"] = src
            target["inOfficialApi"] = True
        data["apiCount"] = len(api_all)
        print(f"[ok] Checked official API ({len(api_all)} items), enriched {enriched_logos} missing logos")
    except Exception as exc:
        print(f"[warn] Live API enrichment skipped: {exc}")

    # 4) Recompute KPIs and floorBreakdown
    totals = {
        "total": 0,
        "營業中": 0,
        "試業中": 0,
        "即將開業": 0,
        "待確認": 0,
        "空置": 0,
        "updatedToday": 0,
    }
    today = data.get("today", "")
    by_floor: Dict[str, dict] = {
        fl: {"total": 0, "營業中": 0, "試業中": 0, "即將開業": 0, "待確認": 0, "空置": 0}
        for fl in FLOORS_ORDER
    }
    for s in shops:
        totals["total"] += 1
        st = s.get("status", "")
        if st in totals:
            totals[st] += 1
        if today and s.get("updatedDate") == today:
            totals["updatedToday"] += 1
        fl = s.get("floor", "其他")
        if fl not in by_floor:
            by_floor[fl] = {"total": 0, "營業中": 0, "試業中": 0, "即將開業": 0, "待確認": 0, "空置": 0}
        by_floor[fl]["total"] += 1
        if st in by_floor[fl]:
            by_floor[fl][st] += 1

    data["shops"] = shops
    data["kpis"] = totals
    data["floorBreakdown"] = [{"floor": f, **by_floor[f]} for f in FLOORS_ORDER if f in by_floor]

    DASHBOARD_JS.write_text(
        "window.DASHBOARD_DATA = " + json.dumps(data, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )
    print(f"[ok] Wrote {DASHBOARD_JS} (total shops={totals['total']}, with logo={sum(1 for s in shops if s.get('logoUrl'))})")


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    build_floorplans()
    update_dashboard_data()


if __name__ == "__main__":
    main()
