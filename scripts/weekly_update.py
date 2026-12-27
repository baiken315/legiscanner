#!/usr/bin/env python3
"""Weekly session refresh for the Legiscanner systemd timer.

Steps (all against the ACTIVE session):
  1. discover      - topic keyword search; adds newly indexed bills as bare rows
  2. run --update  - fetch full detail for new bills; change-hash check for the rest
  3. autotag       - full AI analysis for bills not yet analyzed

Run manually:  .venv/bin/python scripts/weekly_update.py
Logs to stdout (captured by journald under the user service).
"""
import logging
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from legiscanner import db
from legiscanner.client import LegiScanClient
from legiscanner.pipeline import Pipeline, discover_bills, regenerate_tracked_config
from legiscanner.tagger import auto_tag_bills

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("weekly_update")


def main() -> int:
    db_path = REPO / "legiscanner.db"
    conn = db.get_connection(db_path)
    db.init_db(conn)
    session = db.get_active_session(conn)
    if not session:
        log.error("No active session configured")
        return 1
    sid = session["id"]
    log.info(
        "Active session: %s (id=%s, legiscan=%s)",
        session["name"], sid, session["legiscan_session_id"],
    )

    # 1. Discover new bills via topic keyword search
    try:
        with LegiScanClient() as client:
            stats = discover_bills(
                conn, client, sid, legiscan_session_id=session["legiscan_session_id"]
            )
        log.info(
            "Discover: %s matched, %s new across %s topic(s)",
            stats["matched"], stats["added"], stats["topics"],
        )
    except Exception:
        log.exception("Discover failed; continuing with update pass")

    # 2. Fetch full detail (config regenerated from the DB-tracked set)
    config_path = regenerate_tracked_config(db_path)
    try:
        with Pipeline(db_path=db_path) as pipeline:
            result = pipeline.run(config_path=config_path, update_mode=True)
        log.info(
            "Run: %s new, %s updated, %s unchanged, %s failed",
            len(result.get("new_bills", [])),
            len(result.get("updated_bills", [])),
            len(result.get("skipped_bills", [])),
            len(result.get("failed_bills", [])),
        )
    except Exception:
        log.exception("Run failed; skipping autotag")
        conn.close()
        return 1

    # 3. Full AI analysis for newly tracked bills
    try:
        auto_tag_bills(conn, sid, full_analysis=True, new_only=True)
        log.info("Autotag complete")
    except Exception:
        log.exception("Autotag failed")
        conn.close()
        return 1
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
