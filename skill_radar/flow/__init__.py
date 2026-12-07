"""Skill Radar data flow: every step runs on Spark and reads/writes HDFS.

    [1] bronze   raw downloads (data/raw/*)            -> HDFS /skill_radar/bronze/*      (Hadoop FileSystem API)
    [2] silver   HDFS bronze                           -> HDFS /skill_radar/silver/*      (Spark DataFrame)
    [3] gold     HDFS silver                           -> HDFS /skill_radar/gold/*        (Spark SQL)
    [4] model    HDFS gold/features                    -> HDFS gold/forecast, backtest    (Spark MLlib)
    [5] serve    HDFS gold                             -> data/gold.db (SQLite)           (dashboard reads only this)

Run everything:  python -m skill_radar.flow.run      (HDFS must be up: docker compose -f infra/docker-compose.yml up -d)
"""
