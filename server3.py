

import os
import json
import time
import hmac
import hashlib
import sqlite3
from urllib.parse import parse_qsl
from flask import Flask, request, jsonify
from flask_cors import CORS
app = Flask(__name__)
CORS(app, allow_headers=["Content-Type", "X-Telegram-Init-Data"])
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")
DB_PATH = os.environ.get("DB_PATH", "5gcoin.db")

MAX_ENERGY = 100
ENERGY_RECHARGE_SECONDS = 432
DAILY_BONUS = 50


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            first_name TEXT,
            username TEXT,
            photo_url TEXT,
            balance INTEGER DEFAULT 0,
            energy INTEGER DEFAULT 100,
            max_energy INTEGER DEFAULT 100,
            upgrade_level INTEGER DEFAULT 0,
            last_energy INTEGER DEFAULT 0,
            last_bonus INTEGER DEFAULT 0
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS transfers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender INTEGER,
            receiver INTEGER,
            amount INTEGER,
            created_at INTEGER
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            task TEXT,
            status TEXT DEFAULT 'pending'
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            amount INTEGER,
            status TEXT DEFAULT 'pending'
        )
        """)


def verify_telegram(init_data):
    if not BOT_TOKEN or not init_data:
        return None

    try:
        data = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = data.pop("hash", None)

        if not received_hash:
            return None

        check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated = hmac.new(
            secret_key,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated, received_hash):
            return None

        auth_date = int(data.get("auth_date", 0))
        if time.time() - auth_date > 86400:
            return None

        return json.loads(data["user"])

    except Exception:
        return None




def get_user():
    init_data = request.headers.get(
        "X-Telegram-Init-Data", ""
    )

    if not init_data:
        app.logger.warning(
            "AUTH DEBUG: initData header yo'q"
        )
        return None

    user = verify_telegram(init_data)

    if not user:
        app.logger.warning(
            "AUTH DEBUG: Telegram tekshiruvi muvaffaqiyatsiz"
        )
        return None

    app.logger.info("AUTH DEBUG: Telegram tekshiruvi OK")
    return user


def refresh_energy(user_id):
    now = int(time.time())

    with db() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if not user:
            return

        energy = user["energy"]
        last = user["last_energy"]

        if energy < user["max_energy"]:
            gained = (now - last) // ENERGY_RECHARGE_SECONDS
            if gained > 0:
                energy = min(user["max_energy"], energy + gained)
                last += gained * ENERGY_RECHARGE_SECONDS

        conn.execute(
            "UPDATE users SET energy=?, last_energy=? WHERE user_id=?",
            (energy, last, user_id)
        )


@app.route("/")
def home():
    return jsonify({
        "app": "5G COIN",
        "status": "online"
    })


@app.route("/auth", methods=["POST"])
def auth():
    user = get_user()
    if not user:
        return jsonify({"error": "Telegram authentication failed"}), 401

    user_id = user["id"]
    now = int(time.time())

    with db() as conn:
        conn.execute("""
        INSERT INTO users
        (user_id, first_name, username, photo_url, last_energy)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
        first_name=excluded.first_name,
        username=excluded.username,
        photo_url=excluded.photo_url
        """, (
            user_id,
            user.get("first_name", ""),
            user.get("username", ""),
            user.get("photo_url", ""),
            now
        ))

    refresh_energy(user_id)

    with db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

    return jsonify(dict(row))


@app.route("/balance", methods=["POST"])
def balance():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    refresh_energy(user["id"])

    with db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user["id"],)
        ).fetchone()

    return jsonify(dict(row))


@app.route("/earn", methods=["POST"])
def earn():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    uid = user["id"]
    refresh_energy(uid)

    with db() as conn:
        row = conn.execute(
            "SELECT energy FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()

        if not row or row["energy"] < 1:
            return jsonify({"error": "Energiya tugagan"}), 400

        conn.execute("""
        UPDATE users
        SET energy=energy-1, balance=balance+1
        WHERE user_id=?
        """, (uid,))

    return jsonify({"success": True, "earned": 1})


@app.route("/daily-bonus", methods=["POST"])
def daily_bonus():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    uid = user["id"]
    now = int(time.time())

    with db() as conn:
        row = conn.execute(
            "SELECT last_bonus FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()

        if now - row["last_bonus"] < 86400:
            return jsonify({"error": "Bonus already claimed"}), 400

        conn.execute("""
        UPDATE users
        SET balance=balance+?, last_bonus=?
        WHERE user_id=?
        """, (DAILY_BONUS, now, uid))

    return jsonify({"success": True, "bonus": DAILY_BONUS})


@app.route("/energy/upgrade", methods=["POST"])
def upgrade_energy():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    uid = user["id"]

    with db() as conn:
        row = conn.execute(
            "SELECT balance, energy, max_energy, upgrade_level FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()

        cost = 100 * (row["upgrade_level"] + 1)

        if row["balance"] < cost:
            return jsonify({"error": "Coin yetarli emas", "cost": cost}), 400

        conn.execute("""
        UPDATE users SET
        balance=balance-?,
        max_energy=max_energy+10,
        energy=MIN(energy+10, max_energy+10),
        upgrade_level=upgrade_level+1
        WHERE user_id=?
        """, (cost, uid))

    return jsonify({"success": True, "cost": cost})


@app.route("/transfer", methods=["POST"])
def transfer():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    receiver_name = str(data.get("username", "")).strip().lstrip("@")
    amount = data.get("amount")

    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        return jsonify({"error": "Noto‘g‘ri miqdor"}), 400

    if not receiver_name:
        return jsonify({"error": "Username kerak"}), 400

    sender_id = user["id"]

    with db() as conn:
        receiver = conn.execute(
            "SELECT user_id FROM users WHERE username=?",
            (receiver_name,)
        ).fetchone()

        sender = conn.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (sender_id,)
        ).fetchone()

        if not receiver:
            return jsonify({"error": "Foydalanuvchi topilmadi"}), 404

        if receiver["user_id"] == sender_id:
            return jsonify({"error": "O‘zingizga yubora olmaysiz"}), 400

        if sender["balance"] < amount:
            return jsonify({"error": "Balans yetarli emas"}), 400

        conn.execute(
            "UPDATE users SET balance=balance-? WHERE user_id=?",
            (amount, sender_id)
        )
        conn.execute(
            "UPDATE users SET balance=balance+? WHERE user_id=?",
            (amount, receiver["user_id"])
        )
        conn.execute("""
        INSERT INTO transfers(sender, receiver, amount, created_at)
        VALUES (?, ?, ?, ?)
        """, (sender_id, receiver["user_id"], amount, int(time.time())))

    return jsonify({"success": True, "commission": 0})


@app.route("/tasks", methods=["POST"])
def tasks():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    return jsonify([
        {
            "id": "instagram",
            "name": "Instagram",
            "url": os.environ.get("INSTAGRAM_URL", "https://instagram.com/")
        },
        {
            "id": "telegram",
            "name": "Telegram",
            "url": os.environ.get("TELEGRAM_CHANNEL", "https://t.me/")
        },
        {
            "id": "youtube",
            "name": "YouTube",
            "url": os.environ.get("YOUTUBE_URL", "https://youtube.com/")
        }
    ])


@app.route("/tasks/submit", methods=["POST"])
def submit_task():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    task = str(data.get("task", "")).strip()

    if task not in ("instagram", "telegram", "youtube"):
        return jsonify({"error": "Noto‘g‘ri topshiriq"}), 400

    with db() as conn:
        conn.execute(
            "INSERT INTO submissions(user_id, task) VALUES (?, ?)",
            (user["id"], task)
        )

    return jsonify({"success": True, "status": "pending"})


@app.route("/shop/order", methods=["POST"])
def shop_order():
    user = get_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    amount = data.get("amount")

    if amount not in (100, 500, 1000, 5000):
        return jsonify({"error": "Noto‘g‘ri paket"}), 400

    with db() as conn:
        conn.execute(
            "INSERT INTO orders(user_id, amount) VALUES (?, ?)",
            (user["id"], amount)
        )

    return jsonify({"success": True, "status": "pending"})


def admin_allowed():
    return bool(ADMIN_KEY) and hmac.compare_digest(
        request.headers.get("X-Admin-Key", ""),
        ADMIN_KEY
    )


@app.route("/admin/pending", methods=["GET"])
def admin_pending():
    if not admin_allowed():
        return jsonify({"error": "Forbidden"}), 403

    with db() as conn:
        orders = conn.execute(
            "SELECT * FROM orders WHERE status='pending'"
        ).fetchall()

        tasks_list = conn.execute(
            "SELECT * FROM submissions WHERE status='pending'"
        ).fetchall()

    return jsonify({
        "orders": [dict(x) for x in orders],
        "tasks": [dict(x) for x in tasks_list]
    })


@app.route("/admin/order/approve", methods=["POST"])
def approve_order():
    if not admin_allowed():
        return jsonify({"error": "Forbidden"}), 403

    data = request.get_json(silent=True) or {}
    order_id = data.get("id")

    with db() as conn:
        order = conn.execute(
            "SELECT * FROM orders WHERE id=? AND status='pending'",
            (order_id,)
        ).fetchone()

        if not order:
            return jsonify({"error": "Order topilmadi"}), 404

        conn.execute(
            "UPDATE users SET balance=balance+? WHERE user_id=?",
            (order["amount"], order["user_id"])
        )
        conn.execute(
            "UPDATE orders SET status='approved' WHERE id=?",
            (order_id,)
        )

    return jsonify({"success": True})


@app.route("/admin/task/approve", methods=["POST"])
def approve_task():
    if not admin_allowed():
        return jsonify({"error": "Forbidden"}), 403

    data = request.get_json(silent=True) or {}
    task_id = data.get("id")
    reward = data.get("reward", 10)

    if not isinstance(reward, int) or isinstance(reward, bool) or reward < 0:
        return jsonify({"error": "Noto‘g‘ri mukofot"}), 400

    with db() as conn:
        task = conn.execute(
            "SELECT * FROM submissions WHERE id=? AND status='pending'",
            (task_id,)
        ).fetchone()

        if not task:
            return jsonify({"error": "Topshiriq topilmadi"}), 404

        conn.execute(
            "UPDATE users SET balance=balance+? WHERE user_id=?",
            (reward, task["user_id"])
        )
        conn.execute(
            "UPDATE submissions SET status='approved' WHERE id=?",
            (task_id,)
        )

    return jsonify({"success": True, "reward": reward})


init_db()
