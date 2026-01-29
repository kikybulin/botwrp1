#!/usr/bin/env python3
"""GET list page → get update links → fetch each, get Tanggal Update → keep only today and within last 3h.
Run once: python fetch_stores.py
Run forever, check every N min: python fetch_stores.py --watch [--interval 5]"""

import re
import sys
import time
from datetime import datetime, timedelta

import requests
from bs4 import BeautifulSoup

STORES_URL = "https://wiseretailpartner.com/cms/stores/"
BASE = "https://wiseretailpartner.com"

HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "accept-encoding": "gzip, deflate",
    "accept-language": "en-US,en;q=0.9,id-ID;q=0.8,id;q=0.7",
    "cookie": "ci_session=6a998c297360c95569139c858291c8b936e843c6",
    "dnt": "1",
    "priority": "u=0, i",
    "referer": "https://wiseretailpartner.com/cms/member/",
    "sec-ch-ua": '"Not(A:Brand";v="8", "Chromium";v="144", "Google Chrome";v="144"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "same-origin",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
}

HEADERS_UPDATE = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "accept-encoding": "gzip, deflate",
    "accept-language": "en-US,en;q=0.9,id-ID;q=0.8,id;q=0.7",
    "cookie": "ci_session=e7eea3255480d8958bba6f1bd44688805281e410",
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
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36",
}

UPDATE_LINK_RE = re.compile(r"/cms/stores/update/(\d+)/\d+/")

# When --watch: check every this many seconds (default 5 min)
CHECK_INTERVAL_SECONDS = 300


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


def is_today_within_last_3h(dtm_str, now=None):
    """True if dtm_updated is today and within the last 3 hours (from 3h ago until now)."""
    if not dtm_str:
        return False
    try:
        dt = datetime.strptime(dtm_str.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    now = now or datetime.now()
    cutoff = now - timedelta(hours=3)
    return dt.date() == now.date() and cutoff <= dt <= now


def run_check():
    """One run: fetch 10 latest update URLs, filter by today+3h, return list of (url, dtm, owner)."""
    session = requests.Session()
    session.headers.update(HEADERS)
    r = session.get(STORES_URL, timeout=30)
    r.raise_for_status()
    links = list(get_update_links(r.text))[:10]
    now = datetime.now()
    cutoff = now - timedelta(hours=3)
    results = []

    for url in links:
        r2 = session.get(url, headers=HEADERS_UPDATE, timeout=30)
        r2.raise_for_status()
        html = r2.text
        dtm_str = get_dtm_updated(html)
        if is_today_within_last_3h(dtm_str, now):
            owner = get_owner_details(html)
            results.append((url, dtm_str, owner))
    return results, cutoff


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
        print(f"Stores updated today (from 3h ago until now, since {cutoff:%Y-%m-%d %H:%M:%S}): {len(results)}\n")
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
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                print(f"[{ts}] Stores updated today (last 3h): {len(results)}")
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
