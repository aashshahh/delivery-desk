"""Build data/orders.db: 65 seeded random orders plus hand-built edge cases.

Usage: python scripts/make_orders.py [db_path]
"""
import json
import random
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

from faker import Faker

SEED = 524
# Frozen "current time" so the 24-hour window and 30-day refund limit give the same answers every run.
NOW = datetime(2026, 12, 12, 12, 0)
DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "orders.db"

MENU = {
    "Tony's Pizzeria": {"Margherita Pizza": 14.00, "Pepperoni Pizza": 16.00, "Garlic Knots": 5.50, "Caesar Salad": 8.50, "Tiramisu": 7.00},
    "Burger Barn": {"Classic Burger": 12.50, "Bacon Cheeseburger": 14.50, "Fries": 4.50, "Onion Rings": 5.50, "Milkshake": 6.00},
    "Sakura Sushi": {"Sushi Platter": 42.00, "Dragon Roll": 14.00, "Miso Soup": 3.50, "Edamame": 5.00, "Salmon Nigiri": 9.00},
    "Taco Loco": {"Carne Asada Tacos": 11.00, "Chicken Burrito": 12.00, "Chips and Guac": 6.50, "Churros": 5.00, "Horchata": 3.50},
    "Spice Route": {"Chicken Tikka Masala": 15.50, "Garlic Naan": 3.50, "Lamb Biryani": 17.00, "Samosas": 6.00, "Mango Lassi": 4.50},
    "Green Bowl": {"Harvest Bowl": 13.00, "Falafel Wrap": 10.50, "Hummus Plate": 8.00, "Fresh Juice": 6.50, "Quinoa Salad": 11.50},
    "Dragon Wok": {"Kung Pao Chicken": 14.00, "Fried Rice": 9.00, "Spring Rolls": 5.50, "Beef Chow Mein": 13.50, "Hot and Sour Soup": 5.00},
    "Smokehouse BBQ": {"Family Feast": 45.00, "Pulled Pork Sandwich": 13.00, "Brisket Plate": 18.00, "Mac and Cheese": 6.00, "Cornbread": 3.50},
    "Pasta Palace": {"Spaghetti Carbonara": 15.00, "Chicken Alfredo": 16.50, "Lasagna": 15.50, "Garlic Bread": 4.50, "Cannoli": 6.00},
    "Sunrise Cafe": {"Avocado Toast": 10.00, "Breakfast Burrito": 9.50, "Pancake Stack": 11.00, "Latte": 4.50, "Fruit Bowl": 7.00},
}

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE orders (
    order_id TEXT PRIMARY KEY, customer_id TEXT, customer_name TEXT, courier_name TEXT,
    restaurant TEXT, items TEXT, subtotal REAL, delivery_fee REAL, service_fee REAL,
    tip REAL, total REAL, placed_at TEXT, promised_at TEXT, delivered_at TEXT,
    status TEXT, payment_method TEXT
);
CREATE TABLE refunds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, customer_id TEXT, amount REAL,
    method TEXT, issue_type TEXT, items TEXT, rule_ids TEXT, created_at TEXT
);
CREATE TABLE escalations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, summary TEXT, conversation TEXT, created_at TEXT
);
"""


def build(db_path):
    rng = random.Random(SEED)
    Faker.seed(SEED)
    fake = Faker()
    customers = {f"C{n:03d}": fake.name() for n in range(1, 26)}
    customers["C099"] = "Riley Frequent"
    couriers = [fake.name() for _ in range(8)]
    refunds = []

    def mk(oid, cust, rest, items, ago_h, late_min=0, status=None, tip=3.0, delivery_fee=3.99):
        lines = [{"name": n, "quantity": q, "price": MENU[rest][n]} for n, q in items]
        subtotal = round(sum(l["quantity"] * l["price"] for l in lines), 2)
        service_fee = round(subtotal * 0.1, 2)
        placed = NOW - timedelta(hours=ago_h)
        promised = placed + timedelta(minutes=35)
        status = status or ("late" if late_min > 20 else "delivered")
        delivered = promised + timedelta(minutes=late_min) if status in ("delivered", "late") else None
        return (
            str(oid), cust, customers[cust], rng.choice(couriers), rest, json.dumps(lines), subtotal,
            delivery_fee, service_fee, tip, round(subtotal + delivery_fee + service_fee + tip, 2),
            placed.isoformat(), promised.isoformat(), delivered.isoformat() if delivered else None,
            status, rng.choice(["card", "apple_pay", "paypal"]),
        )

    def refund(order_row, items, amount, issue_type, method, days_ago):
        refunds.append((order_row[0], order_row[1], amount, method, issue_type, json.dumps(items), "[]",
                        (NOW - timedelta(days=days_ago)).isoformat()))

    orders = []
    for i in range(65):
        rest = rng.choice(list(MENU))
        items = [(n, rng.choice([1, 1, 2])) for n in rng.sample(list(MENU[rest]), rng.randint(1, 3))]
        r = rng.random()
        late, status = 0, None
        if r < 0.75:
            late = rng.randint(-10, 15)
        elif r < 0.90:
            late = rng.randint(21, 90)
        elif r < 0.95:
            status = "cancelled"
        else:
            status = "never_delivered"
        orders.append(mk(1001 + i, rng.choice(list(customers)[:25]), rest, items, rng.uniform(3, 72),
                         late, status, tip=rng.choice([0.0, 2.0, 3.0, 5.0]),
                         delivery_fee=rng.choice([2.99, 3.99, 4.99])))

    # Edge cases the proposal calls for. The comment on each is the outcome policy.check should give.
    orders += [
        mk(9001, "C001", "Tony's Pizzeria", [("Pepperoni Pizza", 1), ("Garlic Knots", 1)], 5),  # partially missing: approve credit
    ]
    already = mk(9002, "C002", "Tony's Pizzeria", [("Pepperoni Pizza", 1), ("Garlic Knots", 1)], 5)  # item already refunded: deny
    refund(already, ["Garlic Knots"], 5.50, "missing_items", "credit", 0.1)
    orders += [
        already,
        mk(9003, "C003", "Burger Barn", [("Classic Burger", 1), ("Fries", 1)], 31),  # reported after 24h: deny
        mk(9004, "C004", "Burger Barn", [("Classic Burger", 1), ("Fries", 1)], 3, status="never_delivered", tip=4.0),  # full refund incl. tip
        mk(9005, "C005", "Taco Loco", [("Chicken Burrito", 2)], 2, status="cancelled"),  # cancelled by restaurant: full refund
        mk(9006, "C006", "Smokehouse BBQ", [("Family Feast", 2)], 4),  # subtotal > $80: escalate
        mk(9007, "C007", "Dragon Wok", [("Kung Pao Chicken", 1), ("Fried Rice", 1)], 1, status="restaurant_closed"),  # courier at closed restaurant: full refund
        mk(9008, "C008", "Pasta Palace", [("Lasagna", 1)], 6, late_min=25),  # 25 min late: fee + $5 credit
        mk(9009, "C009", "Pasta Palace", [("Lasagna", 1)], 6, late_min=75),  # 75 min late: fee + $10 credit
        mk(9010, "C010", "Sakura Sushi", [("Sushi Platter", 1), ("Dragon Roll", 1)], 3, status="never_delivered"),  # refund > $50: escalate
    ]
    target = mk(9011, "C099", "Spice Route", [("Chicken Tikka Masala", 1), ("Garlic Naan", 1)], 3)  # 3rd refund in 30 days: escalate
    h1 = mk(9012, "C099", "Spice Route", [("Samosas", 1)], 24 * 10)
    h2 = mk(9013, "C099", "Spice Route", [("Mango Lassi", 1)], 24 * 20)
    refund(h1, ["Samosas"], 6.00, "missing_items", "credit", 10)
    refund(h2, ["Mango Lassi"], 4.50, "missing_items", "credit", 20)
    orders += [
        target, h1, h2,
        mk(9014, "C011", "Green Bowl", [("Harvest Bowl", 1)], 2),  # food safety report: escalate
        mk(9015, "C012", "Sunrise Cafe", [("Avocado Toast", 1), ("Latte", 1)], 2),  # whole order wrong: cash or credit
        mk(9016, "C013", "Pasta Palace", [("Chicken Alfredo", 1)], 6, late_min=65, tip=6.0),  # 65 min late: fee + $10, tip stays
        mk(9017, "C014", "Green Bowl", [("Falafel Wrap", 1)], 4, late_min=5),  # on time but customer says late: deny
    ]

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    Path(db_path).unlink(missing_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO meta VALUES ('now', ?)", (NOW.isoformat(),))
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", orders)
    conn.executemany(
        "INSERT INTO refunds (order_id, customer_id, amount, method, issue_type, items, rule_ids, created_at) VALUES (?,?,?,?,?,?,?,?)",
        refunds)
    conn.commit()
    conn.close()
    return len(orders)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB
    print(f"wrote {build(path)} orders to {path}")
