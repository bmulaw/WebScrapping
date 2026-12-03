"""Get the data: start Chrome, open a category page, scroll to load the products, read the product cards.
The same tools as lessons 1 and 5."""
import os
import re
import time
from pathlib import Path

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

SHOP = "https://www.thesouledstore.com"
USER_AGENT = "Mozilla/5.0 (compatible; ESILV-Lab-Advanced/1.0; educational use)"   # an honest robot name
CARD = "[data-impression^='prod-']"          # one product card on the page
OUTPUT = Path(__file__).parent / "output"


def make_driver():
    """Start Chrome. On your laptop: your own Chrome. In Docker: the Chrome of the "chrome" container."""
    options = webdriver.ChromeOptions()
    if os.getenv("HEADLESS", "true") == "true":
        options.add_argument("--headless=new")                    # no window
    options.add_argument("--window-size=1400,1000")
    options.add_argument(f"--user-agent={USER_AGENT}")
    selenium_url = os.getenv("SELENIUM_URL")                       # set in compose.yaml (Docker only)
    if selenium_url:
        return webdriver.Remote(command_executor=selenium_url, options=options)   # a Chrome in another container
    return webdriver.Chrome(options=options)                       # a Chrome on this computer


def count_cards(driver):
    return len(driver.find_elements(By.CSS_SELECTOR, CARD))


def scroll(driver, max_items):
    """Scroll down until max_items products are loaded, or nothing new comes 3 times in a row (the end)."""
    misses = 0
    while count_cards(driver) < max_items and misses < 3:
        before = count_cards(driver)
        # the shop loads more products when we ARRIVE at the bottom: so first up two screens, then down
        driver.execute_script("window.scrollBy(0, -2 * window.innerHeight)")
        time.sleep(0.3)
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight)")
        try:
            WebDriverWait(driver, 10).until(lambda d: count_cards(d) > before)    # new products came
            misses = 0
        except TimeoutException:                                                   # nothing new
            misses += 1


def price(text):
    """'₹ 1,099' -> 1099"""
    digits = re.sub(r"\D", "", text or "")
    return int(digits) if digits else None


def read_cards(html):
    """Read every product card of the page (with BeautifulSoup). One dict per product."""
    cards = []
    for card in BeautifulSoup(html, "lxml").select(CARD):
        title = card.select_one(".product-name-text")
        category = card.select_one(".listprice")
        offer = card.select_one(".price-block .offer")
        link = card.select_one("a[href*='/product/']")
        cards.append({"product_id": int(card["data-impression"].removeprefix("prod-")),
                      "title": title.get_text(strip=True) if title else "",
                      "category": category.get_text(strip=True) if category else "",
                      "price": price(offer.get_text()) if offer else None,
                      "url": SHOP + link["href"].split("?")[0] if link else ""})
    return cards


def scrape(path, max_items):
    """Open one category page (like "/men/t-shirts"), scroll, and return its products (at most max_items)."""
    driver = make_driver()
    try:
        driver.get(SHOP + path)
        WebDriverWait(driver, 20).until(lambda d: count_cards(d) > 0)     # wait for the first products
        scroll(driver, max_items)
        return read_cards(driver.page_source)[:max_items]
    except Exception:
        OUTPUT.mkdir(exist_ok=True)
        driver.save_screenshot(str(OUTPUT / "failure.png"))                # proof: what Chrome saw
        raise
    finally:
        driver.quit()                                                      # always close Chrome
