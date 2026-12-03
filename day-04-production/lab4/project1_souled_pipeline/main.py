"""Project 1: collect the products of some categories of The Souled Store into MongoDB, every day.

On your laptop: start MongoDB once (`docker compose up -d` in the ESILV_LAB folder), then click Run ▶.
In Docker:      `docker compose up -d` in this folder (see Docker_Step_by_Step.html).
The data goes to MongoDB (database "souled"). In output/: pipeline.log, and failure.png when a page failed.
"""
import logging
import os
import time
from pathlib import Path

from database import check, open_database, save
from scraper import scrape

# ----- Settings: change them here (in Docker, compose.yaml gives them) -----
CATEGORIES = os.getenv("CATEGORIES", "/men/t-shirts,/men/hoodies").split(",")
MAX_ITEMS = int(os.getenv("MAX_ITEMS", "48"))                 # products per category
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")  # where MongoDB is
TRIES = 3                                                       # a page can be slow, Chrome can crash: try again
OUTPUT = Path(__file__).parent / "output"
OUTPUT.mkdir(exist_ok=True)

# ----- The logger: each line has the time and a level, on the screen AND in output/pipeline.log -----
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s",
                    handlers=[logging.StreamHandler(), logging.FileHandler(OUTPUT / "pipeline.log", encoding="utf-8")])
log = logging.getLogger("project1")


def scrape_with_tries(path):
    """scrape(), up to TRIES times, waiting a bit longer after each failure. None if every try failed."""
    for attempt in range(1, TRIES + 1):
        try:
            return scrape(path, MAX_ITEMS)
        except Exception as error:
            log.warning("%s: try %d failed (%s)", path, attempt, type(error).__name__)
            time.sleep(5 * attempt)                             # wait 5 s, then 10 s ...
    return None


def run():
    run_id = time.strftime("%Y-%m-%d %H:%M")                   # this run: today's date and time
    db = open_database(MONGO_URI)
    log.info("run %s: %d categories, %d products each", run_id, len(CATEGORIES), MAX_ITEMS)
    failed = 0
    for path in CATEGORIES:
        cards = scrape_with_tries(path)
        if cards is None:
            log.error("%s: FAILED after %d tries (see output/failure.png)", path, TRIES)
            failed += 1
            continue
        products, bad = check(cards)
        counts = save(db, run_id, products)
        log.info("%s: %d products (%d new, %d new prices), %d bad", path, len(products), counts["new"],
                 counts["changed"], len(bad))
        time.sleep(3)                                           # be polite: a pause between two pages
    log.info("done: %d categories ok, %d failed | in MongoDB: %d products, %d prices", len(CATEGORIES) - failed,
             failed, db.products.count_documents({}), db.prices.count_documents({}))
    return failed


if __name__ == "__main__":
    raise SystemExit(1 if run() else 0)                         # exit code 1 = something failed (for schedulers)
