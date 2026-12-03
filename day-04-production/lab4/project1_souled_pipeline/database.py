"""Keep the data: check each product, and save it in MongoDB with its price history. The same ideas as lesson 5."""
from pydantic import BaseModel, Field, ValidationError
from pymongo import MongoClient


class Product(BaseModel):
    """What a GOOD product is. A card that does not match is not saved."""
    product_id: int = Field(gt=0)
    title: str = Field(min_length=1)
    category: str
    price: int = Field(gt=0)
    url: str = Field(pattern=r"^https://")


def check(cards):
    """Cards -> (good products, bad cards). Each product once (a page can show a product twice)."""
    good, bad, seen = [], [], set()
    for card in cards:
        if card["product_id"] in seen:
            continue
        seen.add(card["product_id"])
        try:
            good.append(Product(**card))
        except ValidationError:
            bad.append(card)
    return good, bad


def open_database(uri):
    """Connect to MongoDB and return the "souled" database. An error at once if MongoDB is not running."""
    client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    return client["souled"]


def save(db, run_id, products):
    """Save the products in 2 collections. Returns how many are new, and how many have a new price.
    products: one document per product, with its latest price.   prices: one document per product per run."""
    counts = {"new": 0, "changed": 0}
    for p in products:
        old = db.products.find_one({"_id": p.product_id})            # the product, if we already have it
        if old is None:
            counts["new"] += 1
        elif old["price"] != p.price:
            counts["changed"] += 1
        # update the product, or insert it if it is new (upsert): never a duplicate
        db.products.update_one({"_id": p.product_id},
                               {"$set": {"title": p.title, "category": p.category, "price": p.price,
                                         "url": p.url, "last_seen": run_id},
                                "$setOnInsert": {"first_seen": run_id}},    # only when the product is new
                               upsert=True)
        db.prices.insert_one({"product_id": p.product_id, "run_id": run_id, "price": p.price})
    return counts
