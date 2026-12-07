import hashlib
import hmac
import json
import os
from urllib.parse import parse_qsl

from flask import Flask, jsonify, request
import requests

app = Flask(__name__)

# Настройки проекта
BOT_TOKEN = "9252503586:AAF8GaHiZ4XAfPOauNEyuX4uLemQdr3r8Rg"
CHANNEL_ID = "@AeroflotNord"
CHANNEL_URL = "https://t.me/AeroflotNord"

# Путь к файлу votes.json рядом с app.py
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VOTES_FILE = os.path.join(BASE_DIR, "votes.json")


def load_votes() -> dict:
    """Читает сохранённые голоса из votes.json."""
    if not os.path.exists(VOTES_FILE):
        return {}
    try:
        with open(VOTES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_votes(data: dict) -> None:
    """Сохраняет словарь голосов в votes.json."""
    with open(VOTES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def validate_init_data(init_data: str) -> dict | None:
    """
    Проверяет криптографическую подпись Telegram WebApp initData.
    Если данные подделаны или пустые — возвращает None.
    """
    if not init_data:
        return None

    try:
        parsed = dict(parse_qsl(init_data, strict_parsing=True))
    except Exception:
        return None

    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None

    # Собираем строку проверки по правилам документации Telegram Mini Apps
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))

    # Вычисляем секретный ключ на основе 'WebAppData' и токена бота
    secret_key = hmac.new(
        b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256
    ).digest()

    calculated_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        return None

    user_raw = parsed.get("user")
    if not user_raw:
        return None

    try:
        user = json.loads(user_raw)
        return user if isinstance(user, dict) and "id" in user else None
    except Exception:
        return None


def is_subscribed(user_id: int) -> bool:
    """
    Проверяет через Telegram Bot API, подписан ли пользователь на CHANNEL_ID.
    Бот должен быть администратором канала, иначе Telegram может отказать в проверке.
    """
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember"
    try:
        resp = requests.get(
            url,
            params={"chat_id": CHANNEL_ID, "user_id": user_id},
            timeout=8,
        )
        data = resp.json()
        if not data.get("ok"):
            return False
        status = data.get("result", {}).get("status")
        return status in ("member", "administrator", "creator")
    except Exception:
        return False


def calc_totals(votes: dict) -> dict:
    """
    Считает общие суммы голосов по каждой номинации и кандидату.
    Формат на выходе: {"best_photo": {"bp1": 3, "bp2": 1}, ...}
    """
    totals: dict[str, dict[str, int]] = {}
    for user_votes in votes.values():
        if not isinstance(user_votes, dict):
            continue
        for nom_id, cand_id in user_votes.items():
            totals.setdefault(nom_id, {})
            totals[nom_id][cand_id] = totals[nom_id].get(cand_id, 0) + 1
    return totals


@app.after_request
def add_cors_headers(response):
    """
    Разрешает фронтенду с GitHub Pages обращаться к бэкенду на Render.
    """
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@app.route("/", methods=["GET"])
def index():
    """Проверка, что сервер живой."""
    return jsonify({"status": "ok", "service": "STAR_trophy backend"})
@app.route("/api/state", methods=["GET", "OPTIONS"])
def api_state():
    """
    Возвращает текущее состояние для пользователя:
    - авторизован ли через Telegram (authorized)
    - подписан ли на @AeroflotNord (subscribed)
    - его личные голоса (user_votes)
    - общую статистику по всем голосам (totals)
    """
    if request.method == "OPTIONS":
        return "", 204

    init_data = request.headers.get("X-Telegram-Init-Data", "")
    user = validate_init_data(init_data)
    votes = load_votes()
    totals = calc_totals(votes)

    if not user:
        return jsonify({
            "authorized": False,
            "subscribed": False,
            "channel_url": CHANNEL_URL,
            "user_votes": {},
            "totals": totals,
        })

    user_id = str(user["id"])
    subscribed = is_subscribed(int(user_id))

    return jsonify({
        "authorized": True,
        "subscribed": subscribed,
        "channel_url": CHANNEL_URL,
        "user_votes": votes.get(user_id, {}),
        "totals": totals,
    })


@app.route("/api/vote", methods=["POST", "OPTIONS"])
def api_vote():
    """
    Принимает голос в номинации:
    1) проверяет initData;
    2) проверяет подписку на @AeroflotNord;
    3) перезаписывает голос пользователя в этой номинации (1 голос на номинацию от 1 юзера).
    """
    if request.method == "OPTIONS":
        return "", 204

    init_data = request.headers.get("X-Telegram-Init-Data", "")
    user = validate_init_data(init_data)
    if not user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    user_id = str(user["id"])
    if not is_subscribed(int(user_id)):
        return jsonify({
            "ok": False,
            "error": "not_subscribed",
            "channel_url": CHANNEL_URL,
        }), 403

    body = request.get_json(silent=True) or {}
    nom_id = body.get("nomination_id")
    cand_id = body.get("candidate_id")

    if not isinstance(nom_id, str) or not isinstance(cand_id, str) or not nom_id or not cand_id:
        return jsonify({"ok": False, "error": "bad_request"}), 400

    votes = load_votes()
    votes.setdefault(user_id, {})
    votes[user_id][nom_id] = cand_id
    save_votes(votes)

    return jsonify({
        "ok": True,
        "user_votes": votes[user_id],
        "totals": calc_totals(votes),
    })


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
