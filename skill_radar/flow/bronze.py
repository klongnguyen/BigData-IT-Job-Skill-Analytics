"""[1] Bronze: put every raw download on HDFS, untouched.

Input   data/raw/hn/*.json.gz + threads.json      (Hacker News "Who is hiring?", from ingest/hn.py)
        data/raw/gharchive/*.json.gz               (GitHub Archive, one sampled hour per month, ingest/gharchive.py)
        data/raw/npm/monthly_downloads.csv         (npm, ingest/npm.py)
        data/raw/stackexchange/tag_counts_quarter.csv (Stack Overflow, ingest/stackexchange.py)
Output  HDFS /skill_radar/bronze/{hn,gharchive,npm,stackexchange}/...
Files already on HDFS with the same size are skipped, so a rerun only uploads what is new.
"""

import time

from skill_radar import db
from skill_radar.flow.spark import HDFS, path

SOURCES = {
    "hn": ["threads.json", "*.json.gz"],
    "gharchive": ["*.json.gz"],
    "npm": ["monthly_downloads.csv"],
    "stackexchange": ["tag_counts_quarter.csv"],
}


def run(spark):
    t0 = time.time()
    hdfs = HDFS(spark)
    out = []
    for source, patterns in SOURCES.items():
        local_dir = db.DATA / "raw" / source
        files = sorted({f for pattern in patterns for f in local_dir.glob(pattern)})
        copied = sum(hdfs.put(f, path("bronze", source, f.name)) for f in files)
        n_files, size, blocks = hdfs.usage(path("bronze", source))
        out.append({"source": source, "files": n_files, "bytes": size, "blocks": blocks, "uploaded_now": copied})
        print(f"  dữ liệu thô {source}: {n_files} file, {size / 1e9:.2f} GB, {copied} mới tải lên", flush=True)
    total = sum(o["bytes"] for o in out)
    return {"step": "1. Lưu dữ liệu thô", "tool": "HDFS", "input": "File tải về từ Hacker News, GitHub, npm, Stack Overflow",
            "output": "Dữ liệu thô trên HDFS", "rows": sum(o["files"] for o in out), "unit": "file",
            "detail": f"giữ nguyên như khi tải về, {total / 1e9:.2f} GB".replace(".", ","), "seconds": round(time.time() - t0, 1)}, out
