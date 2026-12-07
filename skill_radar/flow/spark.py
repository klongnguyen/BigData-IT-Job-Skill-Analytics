"""Shared Spark session and HDFS helpers for every step of the flow."""

import os
import sys

from skill_radar import db

HDFS_URI = "hdfs://localhost:9000"
ROOT = f"{HDFS_URI}/skill_radar"
NAMENODE_UI = "http://localhost:9870"


def path(*parts):
    """hdfs://localhost:9000/skill_radar/<parts...>"""
    return "/".join([ROOT, *parts])


def get_spark(cores=4):
    """Local Spark (cores tasks in parallel) wired to the HDFS cluster in Docker.

    Windows notes: local[*] with many Python workers times out, so the core count is fixed; shuffle files go to
    data/spark_tmp instead of the system Temp folder (which got cleaned mid-job once)."""
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)
    scratch = db.DATA / "spark_tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    from pyspark.sql import SparkSession
    spark = (SparkSession.builder.master(f"local[{cores}]").appName("skill-radar")
             .config("spark.driver.memory", "4g")
             .config("spark.sql.shuffle.partitions", "16")
             .config("spark.local.dir", str(scratch))
             .config("spark.python.worker.reuse", "true")
             .config("spark.ui.showConsoleProgress", "false")
             .config("spark.hadoop.fs.defaultFS", HDFS_URI)
             .config("spark.hadoop.dfs.client.use.datanode.hostname", "true")
             .config("spark.hadoop.dfs.replication", "1")
             .getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    return spark


class HDFS:
    """Thin wrapper over Hadoop's FileSystem API (through the Spark JVM)."""

    def __init__(self, spark):
        jvm = spark.sparkContext._jvm
        self._jvm = jvm
        self._Path = jvm.org.apache.hadoop.fs.Path
        conf = spark.sparkContext._jsc.hadoopConfiguration()
        self.fs = jvm.org.apache.hadoop.fs.FileSystem.get(jvm.java.net.URI(HDFS_URI), conf)

    def exists(self, p):
        return self.fs.exists(self._Path(p))

    def size(self, p):
        return self.fs.getFileStatus(self._Path(p)).getLen() if self.exists(p) else -1

    def put(self, local, remote):
        """Copy a local file to HDFS unless an identical-size copy is already there. Returns True if copied."""
        if self.size(remote) == os.path.getsize(local):
            return False
        self.fs.copyFromLocalFile(False, True, self._Path(str(local)), self._Path(remote))
        return True

    def usage(self, p):
        """(files, bytes, blocks) under an HDFS directory."""
        if not self.exists(p):
            return 0, 0, 0
        summary = self.fs.getContentSummary(self._Path(p))
        files, size = int(summary.getFileCount()), int(summary.getLength())
        blocks, it = 0, self.fs.listFiles(self._Path(p), True)
        while it.hasNext():
            blocks += len(it.next().getBlockLocations())
        return files, size, blocks

    def listing(self, p):
        """[(name, bytes)] of the files directly under p."""
        if not self.exists(p):
            return []
        return [(s.getPath().getName(), int(s.getLen())) for s in self.fs.listStatus(self._Path(p)) if s.isFile()]


def check_cluster():
    """Fail early with a clear message when the HDFS container is not running."""
    import requests
    try:
        beans = requests.get(f"{NAMENODE_UI}/jmx", params={"qry": "Hadoop:service=NameNode,name=FSNamesystemState"}, timeout=10).json()["beans"]
        live = beans[0]["NumLiveDataNodes"]
    except Exception as exc:
        raise SystemExit("HDFS chưa chạy. Bật Docker Desktop rồi chạy: docker compose -f infra/docker-compose.yml up -d") from exc
    if live < 1:
        raise SystemExit("NameNode đang chạy nhưng chưa có DataNode nào hoạt động. Đợi vài giây rồi chạy lại.")
    return beans[0]
