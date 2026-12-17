"""The live side of the demo: people who type their own name, orders that really move, couriers, notifications, chats and team cases.

Everything is saved in the demo's throwaway database, next to the orders the assistant looks up. So when a courier presses a button in one window,
the customer sees it in another, and the assistant finds it too. The demo runs fast: one second of cooking or riding counts as one minute.

An order goes placed > cooking > ready > riding > at_door > done. If no real person is delivering, Sam (the automatic courier) takes it.
Refunds and handoffs are not made here. Those only happen through src/order_api.py, with the same rules as in the evaluation.
"""
import json
import sqlite3
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timedelta

from scripts.make_orders import MENU

TAKES = {"placed": 6, "cooking": 12, "riding": 14}  # minutes, so seconds in the demo
PROMISE = 35  # minutes from placing the order to the promised time, as in scripts/make_orders.py
DELAY = 25  # how late "stuck in traffic" makes an order. Late compensation starts after 20 (DDR-04)
OFFER_SECONDS = 30  # how long cooked food waits for a person to accept before Sam takes it
DELIVERY_FEE, SERVICE = 3.99, 0.1
AUTO = ("auto", "Sam")
STATUS = {"placed": "placed", "cooking": "preparing", "ready": "ready_for_pickup", "riding": "on_the_way", "at_door": "on_the_way"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (id TEXT PRIMARY KEY, side TEXT, name TEXT, online INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS live (order_id TEXT PRIMARY KEY, stage TEXT, done REAL DEFAULT 0, minutes REAL DEFAULT 0, seen_at REAL,
    courier_id TEXT, delayed INTEGER DEFAULT 0, miles REAL);
CREATE TABLE IF NOT EXISTS updates (id INTEGER PRIMARY KEY AUTOINCREMENT, person_id TEXT, order_id TEXT, at TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY AUTOINCREMENT, person_id TEXT, role TEXT, content TEXT, shown TEXT, record TEXT);
CREATE TABLE IF NOT EXISTS cases (case_id TEXT PRIMARY KEY, person_id TEXT, solved INTEGER DEFAULT 0);
"""


def clock(when):
    """5:07 PM"""
    when = datetime.fromisoformat(when) if isinstance(when, str) else when
    return when.strftime("%I:%M %p").lstrip("0")


def bill(restaurant, cart, tip):
    """The same sums as the orders in scripts/make_orders.py."""
    subtotal = round(sum(MENU[restaurant][name] * n for name, n in cart.items()), 2)
    service = round(subtotal * SERVICE, 2)
    return {"subtotal": subtotal, "delivery_fee": DELIVERY_FEE, "service_fee": service, "tip": tip, "total": round(subtotal + DELIVERY_FEE + service + tip, 2)}


def minutes_left(order):
    """Cooking and riding time that is still to come."""
    order_of = list(STATUS)
    now = order_of.index(order["stage"])
    return sum(max(0, t - order["done"]) if s == order["stage"] else t for s, t in TAKES.items() if order_of.index(s) >= now)


def arrival(order):
    return datetime.fromisoformat(order["placed_at"]) + timedelta(minutes=round(order["minutes"] + minutes_left(order)))


def pay(order):
    """What the courier earns (DDR-20): $3.00 plus $0.60 a mile, at least $4.50, plus the whole tip."""
    tip = order["tip"] if order["status"] != "restaurant_closed" else 0
    return round(max(4.5, 3 + 0.6 * order["miles"]) + tip, 2)


class World:
    def __init__(self, db):
        self.db = str(db)
        with self._open() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _open(self, write=False):
        conn = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE")  # one writer at a time, so two couriers can't take the same order
            yield conn
            if write:
                conn.execute("COMMIT")
        finally:
            conn.close()  # anything that wasn't committed is dropped

    def rows(self, sql, *values):
        with self._open() as c:
            return [dict(r) for r in c.execute(sql, values)]

    def start(self):
        """Move every live order along, about four times a second."""
        def loop():
            while True:
                try:
                    self.tick(time.time())
                except Exception:
                    traceback.print_exc()  # for example a busy database. The next tick tries again
                time.sleep(0.25)
        threading.Thread(target=loop, daemon=True).start()
        return self

    # ---------- people ----------

    def sign_in(self, side, name):
        """side is "customer" or "courier". Typing the same name again brings back the same orders and chat."""
        name = " ".join(name.split())[:40]
        with self._open(write=True) as c:
            found = next((p for p in c.execute("SELECT * FROM people WHERE side = ?", (side,)) if p["name"].casefold() == name.casefold()), None)
            if found:
                c.execute("UPDATE people SET online = 1 WHERE id = ?", (found["id"],))
                return {"id": found["id"], "name": found["name"]}
            n = c.execute("SELECT COUNT(*) FROM people WHERE side = ?", (side,)).fetchone()[0] + 1
            person = {"id": f"{'C' if side == 'customer' else 'K'}{200 + n}", "name": name}
            c.execute("INSERT INTO people (id, side, name) VALUES (?,?,?)", (person["id"], side, name))
            return person

    def set_online(self, courier_id, online):
        with self._open(write=True) as c:
            c.execute("UPDATE people SET online = ? WHERE id = ?", (int(online), courier_id))

    def leave(self, courier):
        """Sign out. Sam takes over whatever this courier was carrying."""
        with self._open(write=True) as c:
            c.execute("UPDATE people SET online = 0 WHERE id = ?", (courier["id"],))
            for row in c.execute("SELECT order_id FROM live WHERE courier_id = ? AND stage != 'done'", (courier["id"],)).fetchall():
                self._assign(c, self._order(c, row["order_id"]), *AUTO)

    def online(self, courier_id):
        return bool(self.rows("SELECT online FROM people WHERE id = ?", courier_id)[0]["online"])

    # ---------- notifications ----------

    def _tell(self, c, order, person_id, text):
        if person_id and person_id != AUTO[0]:
            at = datetime.fromisoformat(order["placed_at"]) + timedelta(minutes=round(order["minutes"]))
            c.execute("INSERT INTO updates (person_id, order_id, at, text) VALUES (?,?,?,?)", (person_id, order["order_id"], at.isoformat(), text))

    def tell(self, person_id, order_id, text):
        with self._open(write=True) as c:
            now = c.execute("SELECT value FROM meta WHERE key = 'now'").fetchone()[0]
            c.execute("INSERT INTO updates (person_id, order_id, at, text) VALUES (?,?,?,?)", (person_id, order_id, now, text))

    def updates(self, person_id, after=0, order_id=None):
        return [u for u in self.rows("SELECT * FROM updates WHERE person_id = ? AND id > ? ORDER BY id", person_id, after) if order_id in (None, u["order_id"])]

    # ---------- orders ----------

    def orders(self, customer_id=None, order_id=None, courier_id=None):
        """Orders placed in this demo, newest first, with how far along they are and what was refunded."""
        key, value = next((k, v) for k, v in {"o.customer_id": customer_id, "o.order_id": order_id, "l.courier_id": courier_id}.items() if v)
        return self.rows(f"""SELECT o.*, l.stage, l.done, l.minutes, l.courier_id, l.delayed, l.miles, l.seen_at,
            (SELECT SUM(amount) FROM refunds r WHERE r.order_id = o.order_id) AS refunded
            FROM orders o JOIN live l ON l.order_id = o.order_id WHERE {key} = ? ORDER BY o.order_id DESC""", value)

    def place(self, customer, restaurant, cart, tip, now=None):
        now = now or time.time()
        cart = {name: n for name, n in cart.items() if n}
        sums, placed = bill(restaurant, cart, tip), datetime.fromtimestamp(now).replace(second=0, microsecond=0)
        items = [{"name": name, "quantity": n, "price": MENU[restaurant][name]} for name, n in cart.items()]
        with self._open(write=True) as c:
            order_id = str(2001 + c.execute("SELECT COUNT(*) FROM live").fetchone()[0])
            c.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                order_id, customer["id"], customer["name"], "not assigned yet", restaurant, json.dumps(items), sums["subtotal"], sums["delivery_fee"], sums["service_fee"],
                tip, sums["total"], placed.isoformat(), (placed + timedelta(minutes=PROMISE)).isoformat(), None, "placed", "card"))
            miles = round(1.4 + 0.5 * list(MENU).index(restaurant), 1)
            c.execute("INSERT INTO live (order_id, stage, seen_at, miles) VALUES (?, 'placed', ?, ?)", (order_id, now, miles))
            self._tell(c, self._order(c, order_id), customer["id"], f"{restaurant} has your order. You can still cancel for free.")
        return order_id

    def _order(self, c, order_id):
        return dict(c.execute("SELECT o.*, l.stage, l.done, l.minutes, l.courier_id, l.delayed, l.miles FROM orders o JOIN live l USING (order_id) WHERE order_id = ?", (order_id,)).fetchone())

    def _stage(self, c, order, stage):
        order.update(stage=stage, done=0)
        c.execute("UPDATE live SET stage = ?, done = 0 WHERE order_id = ?", (stage, order["order_id"]))
        if stage in STATUS:
            order["status"] = STATUS[stage]
            c.execute("UPDATE orders SET status = ? WHERE order_id = ?", (order["status"], order["order_id"]))

    def _assign(self, c, order, courier_id, name):
        order.update(courier_id=courier_id, courier_name=name)
        c.execute("UPDATE live SET courier_id = ? WHERE order_id = ?", (courier_id, order["order_id"]))
        c.execute("UPDATE orders SET courier_name = ? WHERE order_id = ?", (name, order["order_id"]))
        self._tell(c, order, order["customer_id"], f"{name} will bring your order.")

    def _pick_up(self, c, order):
        self._stage(c, order, "riding")
        self._tell(c, order, order["customer_id"], f"{order['courier_name']} picked up your food and is on the way.")

    def _hand_over(self, c, order):
        late = round(order["minutes"]) - PROMISE
        at = datetime.fromisoformat(order["placed_at"]) + timedelta(minutes=round(order["minutes"]))
        self._stage(c, order, "done")
        c.execute("UPDATE orders SET delivered_at = ?, status = ? WHERE order_id = ?", (at.isoformat(), "late" if late > 20 else "delivered", order["order_id"]))
        self._tell(c, order, order["customer_id"], "Delivered. Enjoy your food!" if late <= 0 else f"Delivered, {late} minutes late. If that's a problem, raise an issue.")

    def tick(self, now):
        """Bring every live order up to now (seconds since 1970)."""
        with self._open() as c:
            if not c.execute("SELECT 1 FROM live WHERE stage != 'done'").fetchone():
                return
        with self._open(write=True) as c:
            for row in c.execute("SELECT order_id, seen_at FROM live WHERE stage != 'done'").fetchall():
                order, passed = self._order(c, row["order_id"]), max(0, now - row["seen_at"])
                moving = order["stage"] in TAKES
                order["done"] += passed
                order["minutes"] += passed if moving else passed / 60  # while we wait for a person, the clock runs at normal speed
                c.execute("UPDATE live SET done = ?, minutes = ?, seen_at = ? WHERE order_id = ?", (order["done"], order["minutes"], now, order["order_id"]))
                self._move(c, order)
            latest = c.execute("SELECT MAX(delivered_at) FROM orders WHERE order_id IN (SELECT order_id FROM live)").fetchone()[0] or ""
            c.execute("UPDATE meta SET value = ? WHERE key = 'now'", (max(latest, datetime.fromtimestamp(now).isoformat(timespec="seconds")),))

    def _move(self, c, order):
        stage, finished = order["stage"], order["done"] >= TAKES.get(order["stage"], 0)
        if stage == "placed" and finished:
            self._stage(c, order, "cooking")
            self._tell(c, order, order["customer_id"], "The kitchen said yes and is cooking.")
        elif stage == "cooking" and finished:
            self._stage(c, order, "ready")
            self._tell(c, order, order["customer_id"], "Your food is ready.")
            self._tell(c, order, order["courier_id"], f"Order {order['order_id']} is ready to pick up.")
        elif stage == "riding" and finished:
            self._stage(c, order, "at_door")
            self._tell(c, order, order["customer_id"], f"{order['courier_name']} is at your door.")
        if order["stage"] in ("cooking", "ready") and not order["courier_id"]:
            free = c.execute("""SELECT 1 FROM people WHERE side = 'courier' AND online = 1
                AND id NOT IN (SELECT courier_id FROM live WHERE stage != 'done' AND courier_id IS NOT NULL)""").fetchone()
            if not free or (order["stage"] == "ready" and order["done"] > OFFER_SECONDS):
                self._assign(c, order, *AUTO)
        if order["courier_id"] == AUTO[0]:
            if order["stage"] == "ready" and order["done"] >= 1:
                self._pick_up(c, order)
            elif order["stage"] == "at_door" and order["done"] >= 1:
                self._hand_over(c, order)

    def cancel(self, order_id):
        """Free until the restaurant confirms (DDR-11). Returns False when it's too late."""
        with self._open(write=True) as c:
            order = self._order(c, order_id)
            if order["stage"] != "placed":
                return False
            self._stage(c, order, "done")
            c.execute("UPDATE orders SET status = 'cancelled_by_customer' WHERE order_id = ?", (order_id,))  # "cancelled" means by the restaurant, and that one is refunded
            self._tell(c, order, order["customer_id"], "Cancelled. You weren't charged.")
            return True

    # ---------- the courier's side ----------

    def job(self, courier_id):
        return next((o for o in self.orders(courier_id=courier_id) if o["stage"] != "done"), None)

    def offer(self, courier_id):
        """The oldest order nobody has taken yet."""
        if not self.online(courier_id) or self.job(courier_id):
            return None
        waiting = self.rows("SELECT order_id FROM live WHERE courier_id IS NULL AND stage IN ('cooking', 'ready') ORDER BY order_id LIMIT 1")
        return self.orders(order_id=waiting[0]["order_id"])[0] if waiting else None

    def act(self, courier, order_id, action):
        """A button on the courier's screen. Returns False when the order has already moved on."""
        with self._open(write=True) as c:
            order = self._order(c, order_id)
            stage, customer, name = order["stage"], order["customer_id"], courier["name"]
            if action in ("accept", "pass"):
                if order["courier_id"] or stage == "done":
                    return False
                self._assign(c, order, *((courier["id"], name) if action == "accept" else AUTO))
                return True
            if order["courier_id"] != courier["id"]:
                return False
            if action == "pick_up" and stage == "ready":
                self._pick_up(c, order)
            elif action == "hand_over" and stage == "at_door":
                self._hand_over(c, order)
            elif action == "delay" and stage in ("ready", "riding") and not order["delayed"]:
                order["minutes"] = PROMISE + DELAY - minutes_left(order)  # the clock skips ahead
                c.execute("UPDATE live SET minutes = ?, delayed = 1 WHERE order_id = ?", (order["minutes"], order_id))
                self._tell(c, order, customer, f"{name} is stuck in traffic. New arrival time: {clock(arrival(order))}, {DELAY} minutes late.")
            elif action == "closed" and stage in ("cooking", "ready"):
                self._stage(c, order, "done")
                c.execute("UPDATE orders SET status = 'restaurant_closed' WHERE order_id = ?", (order_id,))
                self._tell(c, order, customer, f"{order['restaurant']} turned out to be closed, so your food isn't coming. Raise an issue to get your money back.")
            elif action == "give_up" and stage in ("riding", "at_door"):
                self._stage(c, order, "done")
                c.execute("UPDATE orders SET status = 'never_delivered' WHERE order_id = ?", (order_id,))
                self._tell(c, order, customer, f"{name} couldn't finish the delivery, so your food isn't coming. Raise an issue to get your money back.")
                now = c.execute("SELECT value FROM meta WHERE key = 'now'").fetchone()[0]  # a person always looks into these (DDR-21)
                case = c.execute("INSERT INTO escalations (order_id, summary, conversation, created_at) VALUES (?,?,'',?)",
                                 (order_id, f"The courier, {name}, couldn't finish this delivery. Check that they're safe.", now)).lastrowid
                c.execute("INSERT INTO cases (case_id, person_id) VALUES (?,?)", (str(case), courier["id"]))
            else:
                return False
            return True

    # ---------- support chats and team cases ----------

    def say(self, person_id, role, content, shown=None, record=None):
        """role is user, assistant or team. content goes to the assistant; shown is what the person typed."""
        with self._open(write=True) as c:
            c.execute("INSERT INTO chats (person_id, role, content, shown, record) VALUES (?,?,?,?,?)", (person_id, role, content, shown or content, json.dumps(record) if record else None))

    def chat(self, person_id):
        return [{**m, "record": json.loads(m["record"]) if m["record"] else None} for m in self.rows("SELECT * FROM chats WHERE person_id = ? ORDER BY id", person_id)]

    def chat_length(self, person_id):
        return self.rows("SELECT COUNT(*) AS n FROM chats WHERE person_id = ?", person_id)[0]["n"]

    def clear_chat(self, person_id):
        with self._open(write=True) as c:
            c.execute("DELETE FROM chats WHERE person_id = ?", (person_id,))

    def last_case(self):
        return self.rows("SELECT COALESCE(MAX(id), 0) AS n FROM escalations")[0]["n"]

    def open_cases(self, person_id, after):
        """Remember whose cases these are, so the team can write back."""
        with self._open(write=True) as c:
            c.execute("INSERT OR IGNORE INTO cases (case_id, person_id) SELECT CAST(id AS TEXT), ? FROM escalations WHERE id > ?", (person_id, after))

    def with_team(self, person_id):
        """Is a person on our team in this chat? From their first message until the case is solved, the assistant stays out of it."""
        last = self.rows("SELECT role FROM chats WHERE person_id = ? AND role != 'user' ORDER BY id DESC LIMIT 1", person_id)
        waiting = self.rows("SELECT 1 FROM cases WHERE person_id = ? AND solved = 0", person_id)
        return bool(waiting and last and last[0]["role"] == "team")

    def cases(self):
        return {r["case_id"]: r for r in self.rows("SELECT cases.*, people.name, people.side FROM cases LEFT JOIN people ON people.id = person_id")}

    def solve(self, case_id, solved=True):
        with self._open(write=True) as c:
            c.execute("INSERT INTO cases (case_id, solved) VALUES (?, ?) ON CONFLICT (case_id) DO UPDATE SET solved = excluded.solved", (case_id, int(solved)))
