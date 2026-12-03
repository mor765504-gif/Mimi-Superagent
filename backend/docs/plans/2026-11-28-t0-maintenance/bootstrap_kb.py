#!/usr/bin/env python3
"""Offline maintenance evidence bootstrap. No dispatch, network, or product writes."""
import argparse
import collections
import hashlib
import io
import json
import os
import re
from pathlib import Path
import sqlite3
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OLD = HERE.parent / "2026-11-27-harness-reliability-closure"
TARGET = "e252817c36253128622a8606dd32c2b31810a947"
ARCHIVE_SHA = "7bae43b58f89fa2ba8ed991b5aebe2bbb4d30ddd7b8ad18d1d419e12f7eb8902"

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE archive_round(round_id TEXT PRIMARY KEY,filename TEXT NOT NULL,sha256 TEXT NOT NULL,expected_count INTEGER NOT NULL);
CREATE TABLE evidence_record(record_key TEXT PRIMARY KEY,round_id TEXT NOT NULL REFERENCES archive_round(round_id),project TEXT,category TEXT,title TEXT,availability TEXT NOT NULL CHECK(availability IN ('LOCATOR_ONLY','RAW_VERIFIED')),raw_json TEXT CHECK(raw_json IS NULL OR json_valid(raw_json)),CHECK((availability='RAW_VERIFIED')=(raw_json IS NOT NULL)));
CREATE TABLE source_url(url TEXT PRIMARY KEY,kind TEXT NOT NULL);
CREATE TABLE record_source(record_key TEXT NOT NULL REFERENCES evidence_record(record_key),url TEXT NOT NULL REFERENCES source_url(url),PRIMARY KEY(record_key,url));
CREATE TABLE applicability(record_key TEXT NOT NULL REFERENCES evidence_record(record_key),target_sha TEXT NOT NULL,decision TEXT NOT NULL CHECK(decision IN ('UNREVIEWED','APPLICABLE','NOT_APPLICABLE','ALREADY_COVERED','UNKNOWN')),reason TEXT,receipt_ref TEXT,PRIMARY KEY(record_key,target_sha));
CREATE TABLE regression_seed(seed_id TEXT PRIMARY KEY,title TEXT NOT NULL,owner TEXT NOT NULL,stimulus TEXT NOT NULL,assertion TEXT NOT NULL,observables TEXT,initial_status TEXT NOT NULL CHECK(initial_status='NOT_RUN'));
CREATE TABLE seed_evidence(seed_id TEXT NOT NULL REFERENCES regression_seed(seed_id),record_key TEXT NOT NULL REFERENCES evidence_record(record_key),PRIMARY KEY(seed_id,record_key));
CREATE TABLE risk_observation(risk_id TEXT PRIMARY KEY,mechanism TEXT NOT NULL,priority TEXT NOT NULL,target_sha TEXT NOT NULL,title TEXT NOT NULL,source_ref TEXT NOT NULL,repro TEXT NOT NULL,initial_status TEXT NOT NULL CHECK(initial_status='HYPOTHESIS_NOT_RUN'));
CREATE TABLE receipt_index(receipt_ref TEXT PRIMARY KEY,control_ledger_task_ref TEXT NOT NULL,record_key TEXT REFERENCES evidence_record(record_key),seed_id TEXT REFERENCES regression_seed(seed_id),risk_id TEXT REFERENCES risk_observation(risk_id),candidate_sha TEXT NOT NULL,evidence_sha256 TEXT NOT NULL,CHECK(record_key IS NOT NULL OR seed_id IS NOT NULL OR risk_id IS NOT NULL));
CREATE INDEX record_project ON evidence_record(project);
CREATE INDEX record_source_url ON record_source(url);
CREATE VIEW coverage AS SELECT round_id,availability,count(*) AS records FROM evidence_record GROUP BY round_id,availability;
CREATE VIRTUAL TABLE evidence_fts USING fts5(record_key UNINDEXED,project,category,title, tokenize='unicode61');
"""

def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def archive_rows(path, rounds):
    raw = Path(path).read_bytes()
    require(digest(raw) == ARCHIVE_SHA, "handoff SHA256 mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(json.loads(archive.read("SOURCE_MANIFEST.json")) == rounds, "round manifest mismatch")
        for row in rounds:
            require(digest(archive.read("inputs/" + row["filename"])) == row["sha256"], "source SHA256 mismatch")
        records = [json.loads(line) for line in archive.read("HISTORICAL_CORPUS.jsonl").splitlines() if line.strip()]
    require(len(records) == len({row["record_key"] for row in records}) == 771, "record count/identity mismatch")
    require(collections.Counter(row["round"] for row in records) == collections.Counter({r["round"]:r["record_count"] for r in rounds}), "round count mismatch")
    return records


def build(output, archive=None):
    manifest = load(OLD / "SOURCE_MANIFEST.json")
    seeds = load(OLD / "REGRESSION_SEEDS.json")["cases"]
    locators = load(HERE / "SOURCE_LOCATORS.json")
    locator_rows = locators["records"]
    locator_keys = {r["record_key"] for r in locator_rows}
    require(locators["frozen_handoff_sha256"] == ARCHIVE_SHA, "locator handoff mismatch")
    require(len(locator_rows) == len(locator_keys) == 771, "locator record count mismatch")
    require(len({u for r in locator_rows for u in r["urls"]}) == 1106, "locator URL count mismatch")
    require(sum(len(set(r["urls"])) for r in locator_rows) == 1402, "locator edge count mismatch")
    require(all(k in locator_keys for s in seeds for k in s["source_record_keys"]), "seed locator missing")
    risks_doc = load(HERE / "RISK_SEEDS.json")
    risks = risks_doc["risks"]
    require(risks_doc["candidate_sha"] == TARGET, "risk baseline mismatch")
    require(len(seeds) == len({x["id"] for x in seeds}) == 24, "seed count mismatch")
    require(len(risks) == len({x["id"] for x in risks}) == 22, "risk count mismatch")
    rounds = manifest["rounds"]
    require(manifest["handoff"]["sha256"] == ARCHIVE_SHA and manifest["records_total"] == 771, "frozen manifest mismatch")
    records = archive_rows(archive, rounds) if archive else None
    if records is not None:
        require({r["record_key"] for r in records} == locator_keys, "full archive identity mismatch")
    output = Path(output).expanduser().resolve()
    require(ROOT != output and ROOT not in output.parents, "store private catalog outside Git checkout")
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    con = None
    try:
        con = sqlite3.connect(output)
        con.executescript(SCHEMA)
        with con:
            con.executemany("INSERT INTO metadata VALUES(?,?)", [
                ("schema_version", "mimi-maintenance-bootstrap/1"),
                ("baseline_sha", TARGET),
                ("import_mode", "FULL_ARCHIVE" if records is not None else "LOCATOR_INDEX"),
                ("expected_archive_sha256", ARCHIVE_SHA),
                ("source_verification", "archive bytes verified; upstream claims not reverified" if records is not None else "source locators only"),
                ("local_product_verification", "NOT_RUN"),
                ("execution_authority", "existing ledger only"),
            ])
            con.executemany("INSERT INTO archive_round VALUES(?,?,?,?)", [(r["round"],r["filename"],r["sha256"],r["record_count"]) for r in rounds])
            def add(key, round_id, project, category, title, raw, urls, threads):
                available = "RAW_VERIFIED" if raw is not None else "LOCATOR_ONLY"
                con.execute("INSERT INTO evidence_record VALUES(?,?,?,?,?,?,?)", (key,round_id,project,category,title,available,encoded(raw) if raw is not None else None))
                con.execute("INSERT INTO evidence_fts VALUES(?,?,?,?)", (key,project,category,title))
                con.execute("INSERT INTO applicability VALUES(?,?, 'UNREVIEWED',NULL,NULL)", (key,TARGET))
                for url in sorted(set(urls)):
                    con.execute("INSERT OR IGNORE INTO source_url VALUES(?,?)", (url,"github_thread" if url in threads else "other"))
                    con.execute("INSERT INTO record_source VALUES(?,?)", (key,url))
            if records is not None:
                for row in records:
                    d = row["source_record"]
                    category = d.get("category") or d.get("failure_class")
                    if category is not None and not isinstance(category, str):
                        category = encoded(category)
                    add(row["record_key"],row["round"],row["project"],category,d.get("title") or d.get("symptom"),row,row["source_urls"],set(row["issue_pr_discussion_urls"]))
            else:
                for row in locator_rows:
                    urls = row["urls"]
                    threads = {u for u in urls if re.fullmatch(r"https://github\.com/[^/]+/[^/]+/(pull|issues|discussions)/\d+", u)}
                    add(row["record_key"],row["round"],row["project"],row["category"],None,None,urls,threads)
            for s in seeds:
                con.execute("INSERT INTO regression_seed VALUES(?,?,?,?,?,?,?)", (s["id"],s["title"],s["owner"],s["stimulus"],s["assertion"],s["observables"],s["status"]))
                for key in s["source_record_keys"]:
                    con.execute("INSERT INTO seed_evidence VALUES(?,?)", (s["id"],key))
            for r in risks:
                con.execute("INSERT INTO risk_observation VALUES(?,?,?,?,?,?,?,?)", (r["id"],r["mechanism"],r["priority"],TARGET,r["title"],r["source_ref"],r["repro"],r["status"]))
        require(con.execute("PRAGMA integrity_check").fetchone() == ("ok",), "integrity check failed")
        require(not con.execute("PRAGMA foreign_key_check").fetchall(), "foreign key check failed")
        def count(table):
            return con.execute("SELECT count(*) FROM " + table).fetchone()[0]
        require(count("regression_seed") == 24 and count("risk_observation") == 22, "seed readback mismatch")
        require(count("receipt_index") == 0, "unexpected verification receipts")
        require(count("evidence_record") == 771 and count("source_url") == 1106 and count("record_source") == 1402, "catalog count mismatch")
        require(con.execute("SELECT count(*) FROM source_url WHERE kind='github_thread'").fetchone()[0] == 571, "thread count mismatch")
        require(con.execute("SELECT count(*) FROM evidence_record WHERE raw_json IS NOT NULL").fetchone()[0] == (771 if records is not None else 0), "raw evidence scope mismatch")
        return {"mode":"FULL_ARCHIVE" if records is not None else "LOCATOR_INDEX", "records":count("evidence_record"), "sources":count("source_url"), "links":count("record_source"), "regression_seeds":24, "risk_hypotheses":22, "integrity":"PASS", "product_tests":"NOT_RUN"}
    except BaseException:
        if con is not None:
            con.close()
            con = None
        output.unlink(missing_ok=True)
        raise
    finally:
        if con is not None:
            con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="new private SQLite path outside the checkout")
    parser.add_argument("--archive", help="optional exact frozen V17R handoff ZIP")
    args = parser.parse_args()
    print(encoded(build(args.output,args.archive)))
