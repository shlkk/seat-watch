#!/usr/bin/env python3
"""
Pings your phone when B. Portzen's MUSC 1131 Aural Skills Lab 2 section
(MW 10:10-11:00, Spring 2027) at CU Boulder has an open seat.

No installs needed: Python 3 standard library only.
Notifications go through ntfy.sh (free, no account): install the "ntfy" app
on your phone and subscribe to the same topic name you put below.

Usage:
  python3 portzen_watch.py               # check once (used by GitHub Actions)
  python3 portzen_watch.py --loop 5      # keep checking every 5 min on your laptop
  python3 portzen_watch.py --debug       # print every section + raw seat info
  python3 portzen_watch.py --test-notify # send a test push to your phone
"""
import argparse
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# ---- settings -------------------------------------------------------------
COURSE = "MUSC 1131"          # Aural Skills Lab 2
INSTRUCTOR = "portzen"        # matched case-insensitively
TIME_MATCH = "10:10"          # matched against the meeting-time string
TERM_NAME = "Spring 2027"
FALLBACK_SRCDB = "2271"       # CU term code: 2 + YY + 1 (spring)
# Pick something long and random so strangers can't guess it.
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "CHANGE-ME-portzen-watch-8f3k2")
# ---------------------------------------------------------------------------

BASE = "https://classes.colorado.edu"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Referer": BASE + "/",
    "Origin": BASE,
    "X-Requested-With": "XMLHttpRequest",
}


def http(url, data=None):
    """GET a page (data=None) or POST the class-search API and parse the JSON.
    CU's search JS sends URL-encoded JSON; plain JSON is tried as a fallback."""
    if data is None:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8", "replace")

    raw = json.dumps(data)
    attempts = [
        (urllib.parse.quote(raw), "application/x-www-form-urlencoded; charset=UTF-8"),
        (raw, "application/json"),
    ]
    problems = []
    for body, ctype in attempts:
        req = urllib.request.Request(url, data=body.encode(),
                                     headers={**HEADERS, "Content-Type": ctype})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status, text = r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            status, text = e.code, e.read().decode("utf-8", "replace")
        try:
            return json.loads(text)
        except ValueError:
            snippet = re.sub(r"\s+", " ", text[:400]) or "(empty response)"
            problems.append(f"[{ctype.split(';')[0]}] HTTP {status}: {snippet}")
    raise RuntimeError("CU didn't return JSON.\n  " + "\n  ".join(problems))


def find_srcdb():
    """Look up the term code for TERM_NAME from the search page's term dropdown."""
    try:
        page = http(BASE + "/")
        for val, label in re.findall(r'<option[^>]*value="(\d{4})"[^>]*>([^<]+)<', page):
            if TERM_NAME.lower() in label.lower():
                return val
    except Exception:
        pass
    return FALLBACK_SRCDB


def search(srcdb):
    q = urllib.parse.quote(COURSE)
    data = {"other": {"srcdb": srcdb},
            "criteria": [{"field": "keyword", "value": COURSE}]}
    res = http(f"{BASE}/api/?page=fose&route=search&keyword={q}", data)
    if res.get("fatal") or res.get("error"):
        raise RuntimeError(f"CU search error: {res}")
    return [r for r in res.get("results", [])
            if r.get("code", "").upper().replace(" ", " ") == COURSE]


def details(srcdb, crn):
    data = {"group": f"code:{COURSE}", "key": f"crn:{crn}",
            "srcdb": srcdb, "matched": f"crn:{crn}"}
    return http(f"{BASE}/api/?page=fose&route=details", data)


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def open_seats(d):
    """Return (available_seats or None, readable seat text)."""
    raw = d.get("seats") or ""
    text = re.sub(r"\s+", " ", strip_tags(raw))
    m = (re.search(r'seats_avail[^>]*>\s*(-?\d+)', raw)
         or re.search(r'avail\w*\s*(?:seats)?\s*:?\s*(-?\d+)', text, re.I))
    if m:
        return int(m.group(1)), text
    if re.search(r'\bfull\b|\bclosed\b', text, re.I):
        return 0, text
    return None, text


def notify(msg, title="Portzen aural skills seat OPEN"):
    if "CHANGE-ME" in NTFY_TOPIC:
        print("[no ntfy topic set] would notify:", msg)
        return
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}", data=msg.encode(),
        headers={"Title": title, "Priority": "urgent", "Tags": "trumpet",
                 "Click": "https://buffportal.colorado.edu"})
    urllib.request.urlopen(req, timeout=15)


def check(debug=False):
    """Return (is_open, message)."""
    srcdb = find_srcdb()
    if debug:
        print(f"using term code {srcdb}")
    sections = search(srcdb)
    if debug:
        print(f"term code {srcdb}: {len(sections)} {COURSE} sections")
    if not sections:
        raise RuntimeError(f"no {COURSE} sections found for term {srcdb}")

    targets = []
    for s in sections:
        meets = s.get("meets", "")
        instr = s.get("instr", "")
        if debug:
            print(f"  sec {s.get('no')} CRN {s.get('crn')} | {meets} | {instr}")
        if TIME_MATCH in meets and (not instr or INSTRUCTOR in instr.lower()):
            targets.append(s)

    if not targets:
        raise RuntimeError("couldn't find Portzen's 10:10 section; run with --debug")

    for s in targets:
        d = details(srcdb, s["crn"])
        blob = json.dumps(d).lower()
        if INSTRUCTOR not in (s.get("instr", "").lower() + blob):
            continue
        avail, text = open_seats(d)
        if debug:
            print(f"  -> CRN {s['crn']} seats: {text!r} (avail={avail})")
        if avail is None:
            raise RuntimeError(f"couldn't read seat count: {text!r}")
        if avail > 0:
            return True, (f"{COURSE} sec {s.get('no')} (CRN {s['crn']}, "
                          f"{s.get('meets')}) has {avail} open seat(s). Register now!")
        return False, f"full ({text})"
    raise RuntimeError("Portzen not listed on the 10:10 section; run with --debug")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", type=float, metavar="MIN", help="re-check every MIN minutes")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--test-notify", action="store_true")
    a = ap.parse_args()

    if a.test_notify:
        notify("Test: seat watcher is hooked up to your phone.", title="Seat watcher test")
        print("sent")
        return

    if not a.loop:
        is_open, msg = check(a.debug)
        print(time.strftime("%H:%M"), msg)
        if is_open:
            notify(msg)
        return

    was_open, errors = False, 0
    while True:
        try:
            is_open, msg = check(a.debug)
            errors = 0
            print(time.strftime("%m/%d %H:%M"), msg, flush=True)
            if is_open and not was_open:
                notify(msg)
            was_open = is_open
        except Exception as e:
            errors += 1
            print(time.strftime("%m/%d %H:%M"), "error:", e, flush=True)
            if errors == 5:
                notify(f"Seat watcher has failed 5 times in a row: {e}",
                       title="Seat watcher broken")
        time.sleep(a.loop * 60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
