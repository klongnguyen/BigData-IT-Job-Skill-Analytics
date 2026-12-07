"""[2] Silver: Spark cleans every bronze source on HDFS into tidy Parquet tables.

Input   HDFS bronze/hn, bronze/gharchive, bronze/npm, bronze/stackexchange
Output  HDFS silver/posting     one row per job posting: text, skill list, work-mode/pay/seniority flags
        silver/gh_pr            one row per opened GitHub pull request: month, repository language
        silver/npm_month        package, month, downloads
        silver/se_quarter       tag, quarter, questions
How     posting: explode the top-level comments of each thread, strip HTML, drop empty/short/duplicate comments,
        then extract skills and features on the executors (mapPartitions, 4 cores in parallel).
        gh_pr: read ~9 GB of JSON with an explicit 3-field schema (Spark parses only those fields),
        keep PullRequestEvent with action=opened.
"""

import calendar
import re
import time

from skill_radar.flow.spark import path

MIN_CHARS = 50                    # shorter comments are not postings ("Is this remote?")
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
TITLE_MONTH = re.compile(r"\(([A-Za-z]+)\s+(\d{4})\)")
FEATURES = ["is_remote", "is_onsite", "is_hybrid", "has_salary", "has_equity", "has_visa", "is_senior", "is_junior",
            "is_intern", "is_fulltime", "is_parttime", "is_contract"]


def thread_month(title, created_at_i):
    """The month printed in the thread title ("Ask HN: Who is hiring? (March 2024)"); threads are posted a day early."""
    match = TITLE_MONTH.search(title or "")
    if match and match.group(1).lower() in MONTHS:
        return f"{int(match.group(2)):04d}-{MONTHS[match.group(1).lower()]:02d}"
    import datetime as dt
    ts = dt.datetime.fromtimestamp(created_at_i, dt.timezone.utc)
    return f"{ts.year:04d}-{ts.month:02d}"


def _enrich(rows):
    """Runs on the executors: one pass per posting for quarter, skill list and every regex feature."""
    from skill_radar.process.features import extract_features
    from skill_radar.taxonomy import extract_skills
    for r in rows:
        f = extract_features(r.text)
        year, m = r.month.split("-")
        yield (r.thread_id, r.comment_id, r.author, r.created_at, r.month, f"{year}Q{(int(m) - 1) // 3 + 1}", r.text,
               extract_skills(r.text), *[bool(f[k]) for k in FEATURES], f["salary_usd_k"], f["region"])


def postings(spark):
    from pyspark.sql import Window, functions as F, types as T
    from skill_radar.taxonomy import clean_html
    threads = spark.read.option("multiLine", True).json(path("bronze", "hn", "threads.json")).select("id", "title", "created_at_i").collect()
    months = spark.createDataFrame([(int(t.id), thread_month(t.title, t.created_at_i)) for t in threads], ["thread_id", "month"])
    child = T.StructType([T.StructField("id", T.LongType()), T.StructField("author", T.StringType()),
                          T.StructField("created_at", T.StringType()), T.StructField("text", T.StringType())])
    schema = T.StructType([T.StructField("id", T.LongType()), T.StructField("children", T.ArrayType(child))])
    comments = (spark.read.text(path("bronze", "hn", "*.json.gz"), wholetext=True)          # one row per thread file
                .select(F.from_json("value", schema).alias("t"))
                .select(F.col("t.id").alias("thread_id"), F.explode("t.children").alias("c"))   # top-level comments only
                .select("thread_id", F.col("c.id").alias("comment_id"), F.col("c.author").alias("author"),
                        F.col("c.created_at").alias("created_at"), F.col("c.text").alias("html"))
                .join(F.broadcast(months), "thread_id").repartition(16).cache())
    n_comments = comments.count()
    clean = F.udf(lambda h: clean_html(h), T.StringType())
    cleaned = comments.withColumn("text", clean("html")).drop("html").cache()
    n_empty = cleaned.filter(F.col("text") == "").count()
    n_short = cleaned.filter((F.col("text") != "") & (F.length("text") < MIN_CHARS)).count()
    first = Window.partitionBy("comment_id").orderBy("thread_id")
    kept = (cleaned.filter(F.length("text") >= MIN_CHARS)
            .withColumn("rn", F.row_number().over(first)).filter("rn = 1").drop("rn")
            .select("thread_id", "comment_id", "author", "created_at", "month", "text"))
    schema_out = T.StructType([f for f in kept.schema.fields if f.name != "text"]
                              + [T.StructField("quarter", T.StringType()), T.StructField("text", T.StringType()),
                                 T.StructField("skills", T.ArrayType(T.StringType()))]
                              + [T.StructField(k, T.BooleanType()) for k in FEATURES]
                              + [T.StructField("salary_usd_k", T.DoubleType()), T.StructField("region", T.StringType())])
    order = ["thread_id", "comment_id", "author", "created_at", "month"]
    silver = spark.createDataFrame(kept.select(*order, "text").rdd.mapPartitions(_enrich), schema_out)
    silver.write.mode("overwrite").parquet(path("silver", "posting"))
    comments.unpersist()
    cleaned.unpersist()
    n_post = spark.read.parquet(path("silver", "posting")).count()
    return {"comments": n_comments, "dropped_empty": n_empty, "dropped_short": n_short,
            "dropped_duplicate": n_comments - n_empty - n_short - n_post, "postings": n_post}


def github(spark):
    from pyspark.sql import functions as F, types as T
    repo = T.StructType([T.StructField("language", T.StringType())])
    schema = T.StructType([
        T.StructField("type", T.StringType()), T.StructField("created_at", T.StringType()),
        T.StructField("payload", T.StructType([T.StructField("action", T.StringType()), T.StructField("pull_request", T.StructType([
            T.StructField("base", T.StructType([T.StructField("repo", repo)]))]))]))])
    events = spark.read.schema(schema).json(path("bronze", "gharchive", "*.json.gz"))
    prs = (events.filter((F.col("type") == "PullRequestEvent") & (F.col("payload.action") == "opened"))
           .select(F.substring("created_at", 1, 7).alias("month"), F.col("payload.pull_request.base.repo.language").alias("language"))
           .filter(F.col("language").isNotNull()))
    prs.coalesce(4).write.mode("overwrite").parquet(path("silver", "gh_pr"))
    return {"events": events.count(), "opened_prs": spark.read.parquet(path("silver", "gh_pr")).count()}


def csv_signals(spark):
    from pyspark.sql import functions as F
    npm = (spark.read.option("header", True).csv(path("bronze", "npm", "monthly_downloads.csv"))
           .select("package", "month", F.col("downloads").cast("long").alias("downloads")))
    npm.coalesce(1).write.mode("overwrite").parquet(path("silver", "npm_month"))
    se = (spark.read.option("header", True).csv(path("bronze", "stackexchange", "tag_counts_quarter.csv"))
          .select("tag", "quarter", F.col("questions").cast("long").alias("questions")))
    se.coalesce(1).write.mode("overwrite").parquet(path("silver", "se_quarter"))
    return {"npm_rows": npm.count(), "se_rows": se.count()}


def _n(value):
    return f"{int(value):,}".replace(",", ".")


def run(spark):
    t0 = time.time()
    post = postings(spark)
    print(f"  tin đã làm sạch: {post['postings']:,} tin ({post['comments']:,} bình luận đọc vào)", flush=True)
    t1 = time.time()
    gh = github(spark)
    print(f"  pull request đã lọc: {gh['opened_prs']:,} pull request từ {gh['events']:,} sự kiện", flush=True)
    t2 = time.time()
    sig = csv_signals(spark)
    t3 = time.time()
    log = [
        {"step": "2. Làm sạch dữ liệu", "tool": "Spark DataFrame", "input": "Tin tuyển dụng thô", "output": "Tin tuyển dụng đã làm sạch",
         "rows": post["postings"], "unit": "tin", "detail": f"đọc {_n(post['comments'])} bình luận, bỏ {post['dropped_empty']} tin rỗng, "
         f"{post['dropped_short']} tin quá ngắn, {post['dropped_duplicate']} tin trùng, nhận diện kỹ năng", "seconds": round(t1 - t0, 1)},
        {"step": "2. Làm sạch dữ liệu", "tool": "Spark DataFrame", "input": "Sự kiện GitHub thô", "output": "Pull request GitHub đã lọc",
         "rows": gh["opened_prs"], "unit": "pull request", "detail": f"lọc từ {_n(gh['events'])} sự kiện GitHub", "seconds": round(t2 - t1, 1)},
        {"step": "2. Làm sạch dữ liệu", "tool": "Spark DataFrame", "input": "Số liệu npm và Stack Overflow thô", "output": "Số liệu npm và Stack Overflow đã chuẩn hóa",
         "rows": sig["npm_rows"] + sig["se_rows"], "unit": "dòng", "detail": "chuẩn hóa kiểu dữ liệu", "seconds": round(t3 - t2, 1)}]
    return log, {**post, **gh, **sig}
