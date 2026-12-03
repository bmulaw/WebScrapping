"""Project 1 · LDLC: all the exercises, in one file.

The settings are at the top, then the exercises in order. Fill in each exercise
(replace its `raise NotImplementedError(...)`), then click Run ▶ on check.py.
"""
import json
import re
import time
from urllib.parse import urljoin, urlsplit

import pandas as pd
import requests
from bs4 import BeautifulSoup


# ==============================================================================
# Settings: change them here
# ==============================================================================

# The honest robot format (see lab 2): it says "I am a robot called ESILV-Lab-Advanced". Never a copied browser one.
USER_AGENT = "Mozilla/5.0 (compatible; ESILV-Lab-Advanced/1.0; educational use)"

SITE = "https://www.ldlc.com"
CATEGORY_URL = f"{SITE}/informatique/pieces-informatique/carte-graphique-interne/c4684/"   # graphics cards
ROBOTS_URL = f"{SITE}/robots.txt"

TIMEOUT = 20
DELAY_SECONDS = 3          # a pause between two pages: one small shop server, 30 students
MAX_PAGES = 2              # safety limits for main.py: at most 2 listing pages ...
MAX_PRODUCTS = 12          # ... and 12 product pages


# ==============================================================================
# PART 1 · ROBOTS.TXT
#
# LDLC's robots.txt has rules with wildcards, for example:    Disallow: */stocks/        Disallow: /v4/
# Python's urllib.robotparser does not understand "*" and "$" in a rule. So you write your own check.
# The rules (the same as Google's):
#     - "*" means "any characters (or none)";
#     - "$" at the end of a rule means "the path must end here";
#     - a rule matches when the path STARTS with it;
#     - if several rules match, the LONGEST rule wins; if an Allow and a Disallow have the same length, Allow wins;
#     - if no rule matches, the page is allowed.
# ==============================================================================

def rule_matches(rule, path):
    """Say if one robots.txt rule matches a path.

    Input:  a rule (the text after "Allow:" or "Disallow:") and a path (the part of the URL after the site name).
    Return: True or False.

    Examples:
        rule_matches("/v4/", "/v4/fr-fr/header/user")          -> True    (the path starts with the rule)
        rule_matches("/recherche/", "/informatique/")           -> False
        rule_matches("*/stocks/", "/fiche/PB1/stocks/")         -> True    ("*" = any characters)
        rule_matches("/*.pdf$", "/doc/cgv.pdf")                 -> True
        rule_matches("/*.pdf$", "/doc/cgv.pdf?x=1")             -> False   ("$" = the path must end there)
        rule_matches("/a.b", "/axb")                            -> False   (a "." is just a dot)
        rule_matches("", "/anything")                           -> False   (an empty rule matches nothing)
    """
    # ----- Exercise 1: rule_matches -----
    if not rule: return False

    must_end_here = rule[-1] == "$"
    pattern = rule[:-1] if must_end_here else rule
    pattern = re.escape(pattern).replace(r"\*", ".*")
    if must_end_here:
        pattern += r"\Z"

    return re.match(pattern, path) != None

def rules_for_everyone(robots_text):
    """(Given.) The rules of the "User-agent: *" groups, as a list of ("allow" | "disallow", rule).

    A group is: one or more "User-agent:" lines, then its rules. Comments (# ...) and empty rules are ignored.
    """
    rules, agents, in_rules = [], [], False
    for line in robots_text.splitlines():
        line = line.split("#", 1)[0].strip()
        name, _, value = line.partition(":")
        name, value = name.strip().lower(), value.strip()
        if name == "user-agent":
            if in_rules:                       # a new group starts
                agents, in_rules = [], False
            agents.append(value)
        elif name in ("allow", "disallow"):
            in_rules = True
            if "*" in agents and value:
                rules.append((name, value))
    return rules


def allowed(robots_text, url):
    """Say if robots.txt allows us to download this URL.

    Input:  the text of robots.txt, and a full URL.
    Return: True (allowed) or False (not allowed).

    What to check: the path of the URL, WITH its query string if it has one ("/a?b=1", not just "/a").
    Use the rules for all robots (the given function rules_for_everyone) and exercise 1.
    Follow the rules written above PART 1: the longest matching rule wins, Allow wins a tie, no match = allowed.

    Examples (samples/robots.txt is LDLC's real robots.txt):
        allowed(LDLC robots, "https://www.ldlc.com/fiche/PB00686694.html")    -> True
        allowed(LDLC robots, "https://www.ldlc.com/v4/fr-fr/prices")          -> False   (Disallow: /v4/)
        allowed(LDLC robots, "https://www.ldlc.com/x/stocks/y")               -> False   (Disallow: */stocks/)
        allowed("User-agent: *\\nDisallow: /a\\nAllow: /a/b", "https://x/a/b/c") -> True  (the longer rule wins)
    """
    # ----- Exercise 2: allowed -----
    parsed = urlsplit(url)
    path = parsed.path or "/"
    if parsed.query: path += "?" + parsed.query

    matches = (
        (len(rule.rstrip("$").replace("*", "")), kind.lower() == "allow")
        for kind, rule in rules_for_everyone(robots_text)
        if rule_matches(rule, path)
    )
    _, is_allowed = max(matches, default=(0, True))
    return is_allowed


# ==============================================================================
# PART 2 · THE LISTING PAGE: 48 graphics cards per page, plain HTML from the server.
#
# One card (simplified; open samples/listing_page1.html and search "pdt-item"):
#   <li class="pdt-item" data-id="AR202505270061" ...>
#     <h3 class="title-3"><a href="/fiche/PB00686694.html">ASRock AMD Radeon RX 9060 XT ...</a></h3>
#     <p class="desc">16 Go GDDR6 - HDMI/Dual-DisplayPort - PCI Express ...</p>
#     <div class="ratingClient"><a href="..."><span class="star-10"></span>5 avis</a></div>
#     <div class="price"></div>              <- EMPTY! But the price IS somewhere in the page: exercise 7
#   </li>
#
# The pages of the list (at the bottom of each page):
#   <ul class="pagination">
#     <li class="active"><span>1 (current)</span></li>         <- the page you are on: not a link
#     <li><a data-page="2" href=".../c4684/page2/">2</a></li> ...
# ==============================================================================

def rating_from_class(class_name):
    """Turn the CSS class of the stars into a rating out of 5.

    The stars of a card are a class "star-N": N is a number of HALF stars. So the rating is N / 2.
    Return: the rating as a float, or None if the class is not "star-" + a number.

    Examples:
        rating_from_class("star-10") -> 5.0
        rating_from_class("star-9")  -> 4.5
        rating_from_class("big")     -> None
        rating_from_class(None)      -> None
    """
    # ----- Exercise 3: rating_from_class -----
    if not class_name or "star" not in class_name:
        return None

    split = class_name.split("-")
    return int(split[-1])/2


def count_from_text(text):
    """Read the number in a short text, like "5 avis" (5 reviews).

    Return: the number as an int. No number in the text: 0.
    Careful: in French, big numbers have a space inside ("1 234"), and this space is often a special
    invisible one: "\\xa0" or "\\u202f".

    Examples:
        count_from_text("5 avis")          -> 5
        count_from_text("1\\u202f234 avis") -> 1234
        count_from_text("")                -> 0
    """
    # ----- Exercise 4: count_from_text -----
    if not text: return 0

    normalized = "".join(str(text).split())
    match = re.search(r"\d+", normalized)
    return int(match.group()) if match else 0


def listing_items(html):
    """Read all the cards of a listing page.

    Input:  the HTML of a listing page.
    Return: one dict per card, in the order of the page. Example (the first card of samples/listing_page1.html):
        {"id": "AR202505270061",                                   # the data-id of the card
         "name": "ASRock AMD Radeon RX 9060 XT Challenger 16GB OC",
         "url": "https://www.ldlc.com/fiche/PB00686694.html",     # a FULL url (the page gives "/fiche/...")
         "description": "16 Go GDDR6 - HDMI/Dual-DisplayPort - PCI Express (AMD Radeon RX 9060 XT)",
         "rating": 5.0,                                            # from the stars class (exercise 3); None if no stars
         "reviews": 5}                                             # from the "5 avis" text (exercise 4); 0 if none
    """
    # ----- Exercise 5: listing_items -----
    soup = BeautifulSoup(html, "lxml")
    items = []

    for li in soup.select("li.pdt-item"):
        title = li.select_one("h3.title-3 a, h3 a")
        if not title:
            continue

        href = title.get("href")
        desc = li.select_one("p.desc")
        star = li.select_one("[class*=star-]")
        rating_box = li.select_one(".ratingClient")

        rating = None
        if star:
            classes = " ".join(star.get("class", []))
            rating = rating_from_class(classes)

        reviews = 0
        if rating_box:
            review_text = rating_box.get_text(" ", strip=True)
            reviews = count_from_text(review_text) or 0

        items.append({
            "id": li.get("data-id"),
            "name": title.get_text(" ", strip=True),
            "url": urljoin(SITE, href) if href else None,
            "description": desc.get_text(" ", strip=True) if desc else "",
            "rating": rating,
            "reviews": reviews,
        })

    return items

def page_urls(html, category_url=CATEGORY_URL):
    """Find the URLs of ALL the pages of the list, from any one of them.

    Read the page numbers in the pagination. The last page is the biggest number. Careful: the page you are on is
    not a link, so on the LAST page, the biggest link is not the last page.
    Page 1 is `category_url`. Page N is `category_url` + "pageN/".
    Return: the list of all the page URLs, from page 1 to the last one.

    Examples:
        page_urls(<listing_page1.html>)    -> [".../c4684/", ".../c4684/page2/", ".../c4684/page3/", ".../c4684/page4/"]
        page_urls(<listing_page2.html>)    -> the same 4 URLs
        page_urls("<p>no pagination</p>")  -> [category_url]
    """
    # ----- Exercise 6: page_urls -----
    soup = BeautifulSoup(html, "lxml")
    pagination = soup.select_one("ul.pagination")
    if not pagination: return [category_url]

    last_page = 1

    for tag in pagination.select("[data-page]"):
        page = tag.get("data-page", "").strip()
        if page.isdigit():
            last_page = max(last_page, int(page))

    for li in pagination.select("li.active"):
        match = re.search(r"\d+", li.get_text())
        if match:
            last_page = max(last_page, int(match.group()))

    base = category_url.rstrip("/")
    next_pages = [
        f"{base}/page{page}/" for page in range(2, last_page + 1)
    ]

    all_pages = [category_url] + next_pages
    return all_pages


def listing_prices(html):
    """Find the prices of the listing page, WITHOUT opening the 48 product pages.

    The price box of each card is empty. But open samples/listing_page1.html and search "969": the prices are in the
    page, in a JSON-LD block (a <script type="application/ld+json">) of type "ItemList", written for Google:
        {"@type": "ItemList", "itemListElement": [
            {"@type": "ListItem", "position": 1,
             "item": {"@type": "Product", "name": "...", "url": "https://www.ldlc.com/fiche/PB00686694.html",
                      "offers": {"@type": "Offer", "price": "969.95", "priceCurrency": "EUR", ...}}},
            ...]}
    Return: a dict {product url: price as a float}, for each product that has a price. No ItemList: {}.
    Skip a JSON-LD block that is not valid JSON.

    Example: listing_prices(<listing_page1.html>)["https://www.ldlc.com/fiche/PB00686694.html"] -> 969.95
    """
    # ----- Exercise 7: listing_prices -----
    soup = BeautifulSoup(html, "lxml")
    scripts = soup.select('script[type="application/ld+json"]')
    prices = {}

    for script in scripts:
        try: data = json.loads(script.get_text())
        except: continue

        if type(data) != dict or data.get("@type") != "ItemList" or not data.get("itemListElement"):
            continue

        for entry in data.get("itemListElement"):
            product = entry.get("item") if type(entry) ==  dict else None
            offers = product.get("offers") if type(product) ==  dict else None
            if type(offers) != dict: continue

            url = product.get("url")
            price = offers.get("price")

            if url and price is not None:
                prices[urljoin(SITE, url)] = float(price)

    return prices


# ==============================================================================
# PART 3 · THE PRODUCT PAGE: price, technical sheet, JSON-LD (open samples/product_PB00686694.html)
# ==============================================================================

def parse_price(text):
    """Turn a French price text into a float.

    LDLC writes the cents AFTER the euro sign, and puts spaces in many places (normal or invisible ones).
    Return: the price as a float, or None if the text is not a price.

    Examples:
        parse_price("969€ 95")        -> 969.95
        parse_price("1\\xa0129€95")     -> 1129.95
        parse_price("1 329,95 €")     -> 1329.95      (the usual French way)
        parse_price("969€")           -> 969.0
        parse_price("")               -> None
    """
    # ----- Exercise 8: parse_price -----
    if not text:
        return None

    cleaned = text.strip(" ").replace(",", ".")
    cleaned = re.sub(r"[\s\u00a0\u202f]+", "", cleaned)
    
    match = re.search(r"\d+(?:[€.]\d+)?€?", cleaned)
    if not match:
        return None

    price = match.group().replace("€", ".").rstrip(".")
    return float(price)

def main_price(html):
    """Find THE price of the product on its page.

    Careful: a product page shows many prices (the product, but also "similar products" at the bottom).
    The product's own price is the first element with the class "price" inside the box with the class
    "product-infoPrice".
    Return: the price as a float (use exercise 8), or None if there is no price.

    Example: main_price(<product_PB00686694.html>) -> 969.95
    """
    # ----- Exercise 9: main_price -----
    soup = BeautifulSoup(html, "lxml")
    infoprice = soup.select_one(".product-infoPrice")
    if not infoprice:
        return None

    price = infoprice.select_one(".price")
    if not price:
        return None
    return parse_price(price.get_text(" ", strip=True))


def spec_table(html):
    """Read the technical sheet of the product (the table with id "product-parameters").

    Return: a dict of dicts {section: {label: value}}.
    Example: spec_table(page)["Mémoire"]["Taille mémoire vidéo"]  -> "16 Go"

    The table uses ROWSPAN, so the rows do not all have the same number of cells:
        - 3 cells: a section name, a label, a value       -> a new section starts
        - 2 cells: a label, a value                       -> the same section as the row above
        - 1 cell:  a value                                -> one MORE value for the label above:
                                                             add it with ", " ("2 X DisplayPort Femelle, 1 X HDMI Femelle")
    Two traps:
        - many spaces inside the texts: "3290           MHz" must become "3290 MHz";
        - the value cell of "Marque" contains a hidden <label> that REPEATS the name ("ASRock ASRock"):
          the value must be "ASRock". Do not keep the text of <label> tags in the value cells.
    Look at the rows near "Sorties vidéo" and "Marque" in samples/product_PB00686694.html.
    """
    # ----- Exercise 10: spec_table -----
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table#product-parameters")
    if not table:
        return {}

    specs = {}
    current_section = None
    last_label = None

    for row in table.select("tr"):
        cells = row.find_all("td", recursive=False)
        if not cells:
            continue

        if len(cells) >= 3:
            heading = cells[0].find("h2")
            if heading:
                current_section = re.sub(r"\s+", " ", heading.get_text(" ")).strip()
                specs.setdefault(current_section, {})

        if len(cells) >= 2 and current_section:
            label_cell, value_cell = cells[-2], cells[-1]
            for hidden_label in value_cell.find_all("label"):
                hidden_label.decompose()

            sub_heading = label_cell.find("h3")
            if sub_heading:
                last_label = re.sub(r"\s+", " ", sub_heading.get_text(" ")).strip()
                value_text = re.sub(r"\s+", " ", value_cell.get_text(" ")).strip()
                specs[current_section][last_label] = value_text

        elif len(cells) == 1 and current_section and last_label:
            value_cell = cells[0]
            for hidden_label in value_cell.find_all("label"):
                hidden_label.decompose()

            extra_value = re.sub(r"\s+", " ", value_cell.get_text(" ")).strip()
            if extra_value:
                previous_value = specs[current_section].get(last_label, "")
                specs[current_section][last_label] = (
                    f"{previous_value}, {extra_value}" if previous_value else extra_value
                )

    return specs


def jsonld_product(html):
    """Read the JSON-LD block of type "Product" of a product page.

    Return: a small dict, or None if the page has no "Product" block:
        {"name": "ASRock AMD Radeon RX 9060 XT Challenger 16GB OC",
         "gtin13": "4711581491205",
         "brand": "ASRock",            # in the JSON, "brand" is a dict with a "name"
         "price": 969.95,              # from "offers" (a dict, or a list: then use the first one), as a float
         "currency": "EUR",            # from "offers"
         "in_stock": True}             # True when the "availability" of "offers" ends with "InStock"
    """
    # ----- Exercise 11: jsonld_product -----
    soup = BeautifulSoup(html, "lxml")
    scripts = soup.select('script[type="application/ld+json"]')

    for script in scripts:
        try: data = json.loads(script.get_text())
        except: continue

        if type(data) != dict: continue

        block_type = data.get("@type")
        if block_type != "Product" and "Product" not in (block_type):
            continue

        brand = data.get("brand")
        if type(brand) == dict:
            brand = brand.get("name")

        offers = data.get("offers")
        if type(offers) == list:
            offers = offers[0]

        return {
            "name": data.get("name"),
            "gtin13": data.get("gtin13"),
            "brand": brand,
            "price": float(offers.get("price")) if offers.get("price") else None,
            "currency": offers.get("priceCurrency"),
            "in_stock": str(offers.get("availability", "")).endswith("InStock"),
        }

    return None


def first_number(text):
    """(Given.) The first number of a text, as an int: "16 Go" -> 16, "3290 MHz" -> 3290, None -> None."""
    match = re.search(r"\d+", text or "")
    return int(match.group()) if match else None


def product_record(html, url):
    """Put together everything we know about one product, from its page.

    Input:  the HTML of a product page, and its URL.
    Return: one flat dict. Example (samples/product_PB00686694.html):
        {"id": "PB00686694",                          # the code in the URL: ".../fiche/PB00686694.html"
         "name": "ASRock AMD Radeon RX 9060 XT Challenger 16GB OC",     # the main title (<h1>)
         "brand": "ASRock",                           # technical sheet: "Informations générales" > "Marque"
         "chipset": "AMD Radeon RX 9060 XT",          # technical sheet: "Chipset graphique" > "Chipset graphique"
         "memory_gb": 16,                             # technical sheet: "Mémoire" > "Taille mémoire vidéo" (a number)
         "boost_mhz": 3290,                           # technical sheet: "Chipset graphique" > "Fréquence boostée" (a number)
         "price": 969.95,                             # the price shown on the page (exercise 9)
         "price_jsonld": 969.95,                      # the price of the JSON-LD (exercise 11)
         "same_price": True,                          # True when the two prices are equal (False if one is missing)
         "url": url}
    Use exercises 9, 10 and 11 and the given function first_number.
    If something is missing in the page, its value is None: the function must never crash.
    """
    # ----- Exercise 12: product_record -----
    soup = BeautifulSoup(html, "lxml")
    title = soup.select_one("h1.title-1")
    name = title.get_text(" ", strip=True) if title else None

    specs = spec_table(html)
    brand = specs.get("Informations générales", {}).get("Marque")
    chipset = specs.get("Chipset graphique", {}).get("Chipset graphique")
    memory = specs.get("Mémoire", {}).get("Taille mémoire vidéo")
    boost = specs.get("Chipset graphique", {}).get("Fréquence boostée")

    jsonld = jsonld_product(html)
    price = main_price(html)
    price_jsonld = jsonld.get("price") if jsonld else None

    match = re.search(r"/fiche/([^/?#]+)\.html", url)
    product_id = match.group(1) if match else None

    return {
        "id": product_id,
        "name": name,
        "brand": brand,
        "chipset": chipset,
        "memory_gb": first_number(memory) if memory else None,
        "boost_mhz": first_number(boost) if boost else None,
        "price": price,
        "price_jsonld": price_jsonld,
        "same_price": price is not None and price_jsonld is not None and price == price_jsonld,
        "url": url,
    }


# ==============================================================================
# PART 4 · THE CRAWL: robots.txt -> listing pages -> product pages, with pauses.
# ==============================================================================

def make_session(user_agent=USER_AGENT):
    """(Given.) A Session with our honest User-Agent and French as the language."""
    session = requests.Session()
    session.headers.update({"User-Agent": user_agent, "Accept-Language": "fr-FR,fr;q=0.9"})
    return session


def fetch_html(session, url, robots_text):
    """Download one page, politely, and return its HTML text.

    1. First ask robots.txt (exercise 2). If the URL is not allowed: raise a PermissionError, and do NOT send
       the request.
    2. Download the page with the session, with a timeout (TIMEOUT).
    3. If the server answers with an error (404, 500 ...): raise an HTTPError.
    4. Return the HTML text.
    """
    # ----- Exercise 13: fetch_html -----
    if not allowed(robots_text, url):
        raise PermissionError(f"URL {url} is disallowed by robots.txt")

    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    return response.text


def crawl(session, robots_text, category_url=CATEGORY_URL, max_pages=MAX_PAGES, max_products=MAX_PRODUCTS,
          delay=DELAY_SECONDS):
    """Do the whole crawl and return the list of product records (exercise 12), in the order of the list.

    1. Download page 1 of the list. Find the other pages (exercise 6). Read at most `max_pages` pages in total.
    2. Collect the product URLs of these pages (exercise 5), in order, without duplicates.
    3. Download the first `max_products` product pages, and make one record per product.
    Use exercise 13 for every download, and wait `delay` seconds before every download except the first one.
    """
    # ----- Exercise 14: crawl -----
    first_html = fetch_html(session, category_url, robots_text)
    urls = page_urls(first_html, category_url)
    htmls = [first_html]

    for url in urls[1:max_pages]:
        if delay: time.sleep(delay)
        htmls.append(fetch_html(session, url, robots_text))

    product_urls = []
    for html in htmls:
        for li in listing_items(html):
            url = li.get("url")
            if url and url not in product_urls:
                product_urls.append(url)

    records = []
    for product_url in product_urls[:max_products]:
        if delay: time.sleep(delay)
        html = fetch_html(session, product_url, robots_text)
        records.append(product_record(html, product_url))

    return records


# ==============================================================================
# PART 5 · ANALYSIS
# ==============================================================================

def price_table(records):
    """Make a table of the best deals: the price for each GB of video memory.

    Input:  a list of product records (exercise 12).
    Return: a pandas DataFrame with the columns name, chipset, memory_gb, price, eur_per_gb, where
            eur_per_gb = price / memory_gb, rounded to 2 decimals.
    Rules:
        - leave out the records with no price or no memory_gb;
        - sort by eur_per_gb, the smallest (the best deal) first;
        - the index must be 0, 1, 2 ... in the new order.
    """
    # ----- Exercise 15: price_table -----
    rows = [
        {
            "name": r.get("name"),
            "chipset": r.get("chipset"),
            "memory_gb": r["memory_gb"],
            "price": r["price"],
            "eur_per_gb": round(r["price"] / r["memory_gb"], 2),
        }
        for r in records
        if r.get("price") is not None and r.get("memory_gb")
    ]

    cols = ["name", "chipset", "memory_gb", "price", "eur_per_gb"]
    return pd.DataFrame(rows, columns=cols).sort_values("eur_per_gb").reset_index(drop=True)
