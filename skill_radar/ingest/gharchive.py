"""Download one sampled hour of GitHub Archive per month (second Tuesday, 15:00 UTC), 2015-07 onward.

Each file is the full public event stream for that hour (21 MB in 2016, ~150 MB in 2024, gzip JSON lines).
Files are cached in data/raw/gharchive and never re-downloaded; interrupted runs resume.

Run:  python -m skill_radar.ingest.gharchive
"""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import requests

from skill_radar import db

RAW = db.DATA / "raw" / "gharchive"
URL = "https://data.gharchive.org/{stamp}.json.gz"
FIRST = (2015, 7)


def sample_stamps(today=None):
    today = today or dt.date.today()
    stamps, (y, m) = [], FIRST
    while (y, m) < (today.year, today.month):                   # only complete months
        first = dt.date(y, m, 1)
        tuesday = first + dt.timedelta(days=(1 - first.weekday()) % 7 + 7)
        stamps.append(f"{tuesday:%Y-%m-%d}-15")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return stamps


def fetch(stamp):
    path = RAW / f"{stamp}.json.gz"
    if path.exists():
        return stamp, path.stat().st_size
    tmp = path.with_suffix(".part")
    for attempt in range(3):
        try:
            with requests.get(URL.format(stamp=stamp), stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as out:
                    for chunk in r.iter_content(1 << 20):
                        out.write(chunk)
            tmp.replace(path)
            return stamp, path.stat().st_size
        except requests.RequestException:
            if attempt == 2:
                return stamp, None
    return stamp, None


def run(workers=4):
    RAW.mkdir(parents=True, exist_ok=True)
    stamps, total = sample_stamps(), 0
    with ThreadPoolExecutor(workers) as pool:
        for i, (stamp, size) in enumerate(pool.map(fetch, stamps), 1):
            total += size or 0
            print(f"{i}/{len(stamps)} {stamp} {'FAILED' if size is None else f'{size / 1e6:.0f} MB'}", flush=True)
    print(f"total {total / 1e9:.2f} GB")


if __name__ == "__main__":
    run()
