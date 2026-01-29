#!/usr/bin/env python3
"""GET list page → get update links → fetch each, get Tanggal Update → keep only today and within last 7h.
Config via .env or env vars. Run once: python fetch_stores.py
Run forever: python fetch_stores.py --watch [--interval 5]"""

import os
import re
import sys
import time
from datetime import datetime, timedelta

from dotenv import load_dotenv
load_dotenv()

import requests
from bs4 import BeautifulSoup

# --- Config from env ---
BASE = os.environ.get("STORES_BASE_URL", "https://wiseretailpartner.com").rstrip("/")
STORES_URL = os.environ.get("STORES_URL") or f"{BASE}/cms/stores/"
COOKIE = os.environ.get("CI_SESSION", "").strip()
COOKIE_UPDATE = os.environ.get("CI_SESSION_UPDATE", "").strip()
CHECK_INTERVAL_SECONDS = int(os.environ.get("CHECK_INTERVAL", "300"))
SHEET_ID = os.environ.get("SHEET_ID", "").strip()
SHEET_DEBUG = os.environ.get("SHEET_DEBUG", "").lower() in ("1", "true", "yes")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36"
HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "accept-encoding": "gzip, deflate",
    "accept-language": "en-US,en;q=0.9,id-ID;q=0.8,id;q=0.7",
    "cookie": f"ci_session={COOKIE}" if COOKIE else "",
    "dnt": "1",
    "priority": "u=0, i",
    "referer": f"{BASE}/cms/member/",
    "sec-ch-ua": '"Not(A:Brand";v="8", "Chromium";v="144", "Google Chrome";v="144"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "same-origin",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "user-agent": UA,
}
HEADERS_UPDATE = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "accept-encoding": "gzip, deflate",
    "accept-language": "en-US,en;q=0.9,id-ID;q=0.8,id;q=0.7",
    "cookie": f"ci_session={COOKIE_UPDATE}" if COOKIE_UPDATE else "",
    "dnt": "1",
    "priority": "u=0, i",
    "sec-ch-ua": '"Not(A:Brand";v="8", "Chromium";v="144", "Google Chrome";v="144"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "user-agent": UA,
}

UPDATE_LINK_RE = re.compile(r"/cms/stores/update/(\d+)/\d+/")
DAY_SHEET_NAMES = {0: "SENIN", 1: "SELASA", 2: "RABU", 3: "KAMIS", 4: "JUMAT"}
BULAN_ID = ("januari", "februari", "maret", "april", "mei", "juni", "juli", "agustus", "september", "oktober", "november", "desember")


def get_update_links(html):
    """Parse list page HTML; yield full update URLs."""
    soup = BeautifulSoup(html, "html.parser")
    seen = set()
    for tr in soup.select("table.table tr"):
        if tr.find("th"):
            continue
        link = tr.select_one("td big strong a[href*='/cms/stores/update/']")
        if not link or not link.get("href"):
            continue
        href = link["href"]
        if not UPDATE_LINK_RE.search(href):
            continue
        url = href if href.startswith("http") else BASE + href
        if url not in seen:
            seen.add(url)
            yield url


def get_dtm_updated(html):
    """From update page HTML get Tanggal Update from hidden input: name=\"dtm_updated\" value=\"2026-01-29 12:25:25\"."""
    soup = BeautifulSoup(html, "html.parser")
    inp = soup.find("input", {"name": "dtm_updated", "type": "hidden"})
    if inp and inp.get("value"):
        return inp["value"].strip()
    label_div = soup.find("div", class_="common-label", string=re.compile(r"Tanggal Update"))
    if label_div:
        parent = label_div.find_parent("div", class_="form-group")
        if parent:
            inp_div = parent.find("div", class_="common-input")
            if inp_div:
                text = inp_div.get_text(strip=True)
                if text:
                    return text
    return None


def get_owner_details(html):
    """From update page: Nama toko (txt_name), Owner Name/Mobile/Address."""
    soup = BeautifulSoup(html, "html.parser")
    out = {"store_name": "", "name": "", "mobile": "", "address": ""}
    inp = soup.find("input", {"name": "txt_name"})
    if inp and inp.get("value"):
        out["store_name"] = inp["value"].strip()
    inp = soup.find("input", {"name": "txt_owner_name"})
    if inp and inp.get("value"):
        out["name"] = inp["value"].strip()
    inp = soup.find("input", {"name": "txt_owner_mobile"})
    if inp and inp.get("value"):
        out["mobile"] = inp["value"].strip()
    ta = soup.find("textarea", {"name": "txa_address"})
    if ta:
        out["address"] = (ta.get_text() or "").strip()
    return out


def is_today_within_last_7h(dtm_str, now=None):
    """True if dtm_updated is today and within the last 7 hours (from 7h ago until now)."""
    if not dtm_str:
        return False
    try:
        dt = datetime.strptime(dtm_str.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    now = now or datetime.now()
    cutoff = now - timedelta(hours=7)
    return dt.date() == now.date() and cutoff <= dt <= now


def run_check():
    """One run: fetch 10 latest update URLs, filter by today+7h, return list of (url, dtm, owner)."""
    session = requests.Session()
    session.headers.update(HEADERS)
    r = session.get(STORES_URL, timeout=30)
    r.raise_for_status()
    links = list(get_update_links(r.text))[:10]
    now = datetime.now()
    cutoff = now - timedelta(hours=7)
    results = []

    for url in links:
        r2 = session.get(url, headers=HEADERS_UPDATE, timeout=30)
        r2.raise_for_status()
        html = r2.text
        dtm_str = get_dtm_updated(html)
        if is_today_within_last_7h(dtm_str, now):
            owner = get_owner_details(html)
            results.append((url, dtm_str, owner))
    return results, cutoff


def get_sheet_name_today():
    """Sheet tab for today: SENIN..JUMAT. Weekend returns None (no sheet update)."""
    wd = datetime.now().weekday()  # 0=Mon .. 6=Sun
    return DAY_SHEET_NAMES.get(wd)


def _sheet_debug(msg):
    if SHEET_DEBUG:
        print(f"[Sheet] {msg}", file=sys.stderr)

def append_results_to_sheet(results):
    """Append rows to today's sheet (SENIN/JUMAT). Columns: Tanggal, BARANG, NAMA TOKO, PENERIMA, NO HP, ALAMAT, STATUS, NO RESI."""
    _sheet_debug(f"SHEET_ID={SHEET_ID or '(empty)'}, results={len(results)}")
    if not SHEET_ID:
        _sheet_debug("Skip: SHEET_ID not set")
        return False
    sheet_name = get_sheet_name_today()
    if not sheet_name:
        _sheet_debug("Skip: weekend (no sheet for today)")
        return False
    _sheet_debug(f"Using tab: {sheet_name}")
    try:
        import gspread
        from google.oauth2.service_account import Credentials
        scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
        creds_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")
        _sheet_debug(f"Credentials file: {creds_path} (exists={os.path.isfile(creds_path)})")
        if not os.path.isfile(creds_path):
            _sheet_debug("Skip: credentials file not found")
            return False
        creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
        _sheet_debug("Authorizing gspread...")
        gc = gspread.authorize(creds)
        _sheet_debug(f"Opening spreadsheet by key: {SHEET_ID[:20]}...")
        sh = gc.open_by_key(SHEET_ID)
        _sheet_debug(f"Spreadsheet title: {sh.title}")
        try:
            ws = sh.worksheet(sheet_name)
            _sheet_debug(f"Worksheet '{sheet_name}' id={ws.id}, rows={ws.row_count}")
        except gspread.WorksheetNotFound:
            print(f"Sheet tab '{sheet_name}' not found. Create tabs SENIN, SELASA, RABU, KAMIS, JUMAT in the spreadsheet.", file=sys.stderr)
            _sheet_debug(f"Available worksheets: {[w.title for w in sh.worksheets()]}")
            return False
        # Sudah ada di sheet? (NAMA TOKO, PENERIMA, NO HP) → jangan input lagi
        existing = set()
        try:
            all_vals = ws.get_all_values()
            for i, row in enumerate(all_vals):
                if i == 0 and row and str(row[0]).strip().lower() in ("tanggal", "date"):
                    continue  # skip header
                if len(row) >= 5:
                    key = (
                        str(row[2]).strip() if len(row) > 2 else "",
                        str(row[3]).strip() if len(row) > 3 else "",
                        str(row[4]).strip() if len(row) > 4 else "",
                    )
                    if key[0] or key[1] or key[2]:
                        existing.add(key)
        except Exception as e:
            _sheet_debug(f"Read existing data: {e}")
        _sheet_debug(f"Existing rows (NAMA TOKO+PENERIMA+NO HP): {len(existing)}")

        now = datetime.now()
        tanggal_str = f"{now.day:02d} {BULAN_ID[now.month - 1]} {now.year}"
        rows = []
        for url, dtm, owner in results:
            store_name = (owner.get("store_name") or "").strip()
            name = (owner.get("name") or "").strip()
            mobile = (owner.get("mobile") or "").strip()
            key = (store_name, name, mobile)
            if key in existing:
                _sheet_debug(f"Skip duplicate: {store_name} | {name} | {mobile}")
                continue
            existing.add(key)
            rows.append([
                tanggal_str,
                "MERCHANDISE",
                store_name,
                name,
                mobile,
                (owner.get("address") or "").strip(),
                "Belum Terkirim",
                "",
            ])
        if not rows:
            _sheet_debug("No new rows (all duplicates or no results).")
            return True
        # Tulis persis di bawah baris terakhir yang ada NAMA TOKO/PENERIMA (abaikan baris kosong atau hanya fragment)
        try:
            all_vals = ws.get_all_values()
            last_filled = 0
            for i in range(len(all_vals) - 1, -1, -1):
                row = all_vals[i] if i < len(all_vals) else []
                if i == 0 and row and str(row[0]).strip().upper() in ("TANGGAL", "DATE", "NO", "RANG"):
                    continue  # skip header
                # Baris dianggap terisi hanya jika ada isi di kolom C (NAMA TOKO) atau D (PENERIMA)
                has_data = (len(row) > 2 and str(row[2]).strip()) or (len(row) > 3 and str(row[3]).strip())
                if has_data:
                    last_filled = i + 1  # 1-based
                    break
            start_row = last_filled + 1
            _sheet_debug(f"Last filled row (NAMA TOKO/PENERIMA)={last_filled}, writing from row {start_row}, {len(rows)} row(s)")
        except Exception:
            start_row = len(ws.get_all_values()) + 1
        end_row = start_row + len(rows) - 1
        range_str = f"A{start_row}:H{end_row}"
        ws.update(range_str, rows, value_input_option="USER_ENTERED")
        _sheet_debug("Update OK, adjusting columns/rows...")
        _adjust_sheet_columns_and_rows(sh, ws)
        _sheet_debug("Done.")
        return True
    except Exception as e:
        print(f"Sheet error: {e}", file=sys.stderr)
        if SHEET_DEBUG:
            import traceback
            traceback.print_exc(file=sys.stderr)
        return False


def _adjust_sheet_columns_and_rows(sh, ws):
    """Auto-resize columns A–H and set wrap on ALAMAT (F) so content fits."""
    try:
        sheet_id = ws.id
        _sheet_debug(f"batch_update: autoResize columns, wrap col F (sheetId={sheet_id})")
        requests = [
            # Auto-resize columns A–H (0–8) to fit content
            {
                "autoResizeDimensions": {
                    "dimensions": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": 8,
                    }
                }
            },
            # Wrap text in column F (ALAMAT) so long addresses wrap; row height fits content
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "endRowIndex": 1000,
                        "startColumnIndex": 5,
                        "endColumnIndex": 6,
                    },
                    "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP"}},
                    "fields": "userEnteredFormat.wrapStrategy",
                }
            },
        ]
        sh.batch_update({"requests": requests})
        _sheet_debug("batch_update OK")
    except Exception as e:
        _sheet_debug(f"batch_update failed (non-fatal): {e}")


def main():
    watch = "--watch" in sys.argv
    interval = CHECK_INTERVAL_SECONDS
    if "--interval" in sys.argv:
        i = sys.argv.index("--interval")
        if i + 1 < len(sys.argv):
            try:
                interval = int(sys.argv[i + 1]) * 60  # minutes -> seconds
            except ValueError:
                pass

    if not watch:
        results, cutoff = run_check()
        if not results:
            return
        if append_results_to_sheet(results):
            print(f"Appended {len(results)} row(s) to sheet [{get_sheet_name_today()}].\n")
        print(f"Stores updated today (from 7h ago until now, since {cutoff:%Y-%m-%d %H:%M:%S}): {len(results)}\n")
        for url, dtm, owner in results:
            print(f"{url}")
            print(f"  Nama toko: {owner['store_name']}")
            print(f"  Tanggal Update: {dtm}")
            print(f"  Name: {owner['name']}")
            print(f"  Mobile: {owner['mobile']}")
            print(f"  Address: {owner['address']}")
            print()
        return

    # --watch: run forever, check every interval
    print(f"Watching: check every {interval // 60} min. Ctrl+C to stop.\n")
    while True:
        try:
            results, cutoff = run_check()
            if results:
                if append_results_to_sheet(results):
                    print(f"[{datetime.now():%H:%M:%S}] Appended {len(results)} row(s) to sheet [{get_sheet_name_today()}]")
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                print(f"[{ts}] Stores updated today (last 7h): {len(results)}")
                for url, dtm, owner in results:
                    print(f"  {owner['store_name']} | {owner['name']} | {owner['mobile']} | {dtm}")
                print()
        except KeyboardInterrupt:
            print("\nStopped.")
            break
        except Exception as e:
            print(f"[{datetime.now():%H:%M:%S}] Error: {e}\n")
        time.sleep(interval)


if __name__ == "__main__":
    main()
