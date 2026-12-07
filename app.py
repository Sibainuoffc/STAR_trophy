import base64
import hashlib
import hmac
import json
import os
from urllib.parse import parse_qsl
from flask import Flask, jsonify, request
import requests

app = Flask(__name__)

BOT_TOKEN = "9252503586:AAF8GaHiZ4XAfPOauNEyuX4uLemQdr3r8Rg"
CHANNEL_ID = "@AeroflotNord"
CHANNEL_URL = "https://t.me/AeroflotNord"

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.environ.get("GITHUB_REPO", "Sibainuoffc/STAR_trophy").strip()
GITHUB_BACKUP_PATH = os.environ.get("GITHUB_BACKUP_PATH", "backups/votes.json").strip().lstrip("/")
BACKUP_SECRET = os.environ.get("BACKUP_SECRET", "").strip()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VOTES_FILE = os.path.join(BASE_DIR, "votes.json")


def load_votes():
    if not os.path.exists(VOTES_FILE):
        return {}
    try:
        with open(VOTES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_votes(data):
    with open(VOTES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def validate_init_data(init_data):
    if not init_data:
        return None
    try:
        parsed = dict(parse_qsl(init_data, strict_parsing=True))
    except Exception:
        return None
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        return None
    user_raw = parsed.get("user")
    if not user_raw:
        return None
    try:
        user = json.loads(user_raw)
        return user if isinstance(user, dict) and "id" in user else None
    except Exception:
        return None


def is_subscribed(user_id):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember"
    try:
        r = requests.get(url, params={"chat_id": CHANNEL_ID, "user_id": user_id}, timeout=8)
        data = r.json()
        if not data.get("ok"):
            return False
        return data.get("result", {}).get("status") in ("member", "administrator", "creator")
    except Exception:
        return False


def calc_totals(votes):
    totals = {}
    for user_votes in votes.values():
        if not isinstance(user_votes, dict):
            continue
        for nom_id, cand_id in user_votes.items():
            totals.setdefault(nom_id, {})
            totals[nom_id][cand_id] = totals[nom_id].get(cand_id, 0) + 1
    return totals


def push_votes_to_github():
    if not GITHUB_TOKEN or not GITHUB_REPO or not GITHUB_BACKUP_PATH:
        return False, "missing_github_env"

    votes = load_votes()
    payload = {"votes": votes, "totals": calc_totals(votes)}
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    b64 = base64.b64encode(raw).decode("ascii")

    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{GITHUB_BACKUP_PATH}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    sha = None
    try:
        gr = requests.get(url, headers=headers, timeout=10)
        if gr.status_code == 200:
            sha = gr.json().get("sha")
        elif gr.status_code != 404:
            return False, f"github_get_failed_{gr.status_code}"
    except Exception as e:
        return False, f"github_get_error: {e}"

    body = {"message": "chore: hourly backup of votes.json", "content": b64}
    if sha:
        body["sha"] = sha

    try:
        pr = requests.put(url, headers=headers, json=body, timeout=15)
        if pr.status_code in (200, 201):
            return True, GITHUB_BACKUP_PATH
        return False, f"github_put_failed_{pr.status_code}: {pr.text[:200]}"
    except Exception as e:
        return False, f"github_put_error: {e}"
@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data, X-Backup-Secret"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@app.route("/", methods=["GET"])
def index():
    return jsonify({"status": "ok", "service": "STAR_trophy backend"})


@app.route("/api/state", methods=["GET", "OPTIONS"])
def api_state():
    if request.method == "OPTIONS":
        return "", 204
    user = validate_init_data(request.headers.get("X-Telegram-Init-Data", ""))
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
    uid = str(user["id"])
    return jsonify({
        "authorized": True,
        "subscribed": is_subscribed(int(uid)),
        "channel_url": CHANNEL_URL,
        "user_votes": votes.get(uid, {}),
        "totals": totals,
    })


@app.route("/api/vote", methods=["POST", "OPTIONS"])
def api_vote():
    if request.method == "OPTIONS":
        return "", 204
    user = validate_init_data(request.headers.get("X-Telegram-Init-Data", ""))
    if not user:
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    uid = str(user["id"])
    if not is_subscribed(int(uid)):
        return jsonify({"ok": False, "error": "not_subscribed", "channel_url": CHANNEL_URL}), 403

    body = request.get_json(silent=True) or {}
    nom_id = body.get("nomination_id")
    cand_id = body.get("candidate_id")
    if not isinstance(nom_id, str) or not isinstance(cand_id, str) or not nom_id or not cand_id:
        return jsonify({"ok": False, "error": "bad_request"}), 400

    votes = load_votes()
    votes.setdefault(uid, {})
    votes[uid][nom_id] = cand_id
    save_votes(votes)
    return jsonify({"ok": True, "user_votes": votes[uid], "totals": calc_totals(votes)})


@app.route("/api/backup-github", methods=["POST", "GET", "OPTIONS"])
def api_backup_github():
    if request.method == "OPTIONS":
        return "", 204
    secret = (
        request.headers.get("X-Backup-Secret", "").strip()
        or request.args.get("secret", "").strip()
    )
    if not BACKUP_SECRET or not hmac.compare_digest(secret, BACKUP_SECRET):
        return jsonify({"ok": False, "error": "forbidden"}), 403
    ok, info = push_votes_to_github()
    if not ok:
        return jsonify({"ok": False, "error": info}), 500
    return jsonify({"ok": True, "path": info})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
