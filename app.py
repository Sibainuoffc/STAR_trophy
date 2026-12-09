import base64
import hashlib
import hmac
import json
import os
import random
import re
import time
import uuid
from urllib.parse import parse_qsl

from flask import Flask, jsonify, request
import requests

app = Flask(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHANNEL_ID = "@AeroflotNord"
CHANNEL_URL = "https://t.me/AeroflotNord"

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.environ.get("GITHUB_REPO", "Sibainuoffc/STAR_trophy").strip()
GITHUB_BACKUP_PATH = os.environ.get("GITHUB_BACKUP_PATH", "backups/votes.json").strip().lstrip("/")
BACKUP_SECRET = os.environ.get("BACKUP_SECRET", "").strip()
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "5073239897"))
WEBHOOK_BASE_URL = os.environ.get("RENDER_EXTERNAL_URL", "https://star-trophy.onrender.com").strip().rstrip("/")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VOTES_FILE = os.path.join(BASE_DIR, "votes.json")

NOMINATION_LABELS = {
    "best_photo": "1. Кадр года",
    "best_spotting": "2. Композиция года",
    "traveler": "3. Самая необычная локация",
    "rare_hunter": "4. Охотник за редкостью",
    "discovery": "5. Скриншот года",
    "hardcore": "6. Лучший найт-шот",
    "meme_fail": "7. Самый неожиданный ракурс",
}

USER_STATES = {}
PENDING_SUBMISSIONS = {}
FEEDBACK_REPLIES = {}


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
    if not init_data or not BOT_TOKEN:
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


def tg_api(method, payload=None, files=None):
    if not BOT_TOKEN:
        return {"ok": False, "error": "missing_bot_token"}
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    try:
        if files:
            r = requests.post(url, data=payload or {}, files=files, timeout=20)
        else:
            r = requests.post(url, json=payload or {}, timeout=15)
        return r.json()
    except Exception as e:
        return {"ok": False, "error": str(e)}


def ensure_webhook():
    if not BOT_TOKEN or not WEBHOOK_BASE_URL:
        return
    webhook_url = f"{WEBHOOK_BASE_URL}/webhook/telegram"
    info = tg_api("getWebhookInfo")
    current_url = (info.get("result") or {}).get("url", "")
    if current_url != webhook_url:
        tg_api("setWebhook", {"url": webhook_url})


def is_subscribed(user_id):
    res = tg_api("getChatMember", {"chat_id": CHANNEL_ID, "user_id": user_id})
    if not res.get("ok"):
        return False
    return res.get("result", {}).get("status") in ("member", "administrator", "creator")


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


def build_photo_cliche(nom_id, user):
    ts = int(time.time())
    rand_hex = f"{random.randint(0, 0xFFFF):04x}"
    raw_author = user.get("username") or str(user.get("id", "anon"))
    safe_author = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_author).strip("_")[:24] or "user"
    return f"{nom_id}__{ts}_{rand_hex}__{safe_author}.jpg"


def upload_photo_to_github(filename, image_bytes, commit_message):
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return False, "missing_github_env"

    repo_path = f"photos/{filename}"
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{repo_path}"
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

    b64 = base64.b64encode(image_bytes).decode("ascii")
    body = {"message": commit_message, "content": b64}
    if sha:
        body["sha"] = sha

    try:
        pr = requests.put(url, headers=headers, json=body, timeout=20)
        if pr.status_code in (200, 201):
            return True, repo_path
        return False, f"github_put_failed_{pr.status_code}: {pr.text[:200]}"
    except Exception as e:
        return False, f"github_put_error: {e}"


def download_tg_file(file_id):
    info = tg_api("getFile", {"file_id": file_id})
    if not info.get("ok"):
        return None
    file_path = info.get("result", {}).get("file_path")
    if not file_path:
        return None
    dl_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    try:
        r = requests.get(dl_url, timeout=20)
        if r.status_code == 200:
            return r.content
    except Exception:
        pass
    return None


def send_nomination_menu(chat_id):
    rows = []
    items = list(NOMINATION_LABELS.items())
    for i in range(0, len(items), 2):
        row = []
        for nom_id, label in items[i : i + 2]:
            row.append({"text": label, "callback_data": f"pick_nom:{nom_id}"})
        rows.append(row)

    rows.append([
        {"text": "Отправить заявку", "callback_data": "start_apply"},
        {"text": "Обратная связь", "callback_data": "start_feedback"},
    ])

    tg_api("sendMessage", {
        "chat_id": chat_id,
        "text": "Выбери номинацию для подачи заявки (обязательно нужны фото и подпись) или воспользуйся кнопками ниже:",
        "reply_markup": {"inline_keyboard": rows},
    })


def handle_feedback_reply(msg):
    reply = msg.get("reply_to_message") or {}
    reply_msg_id = reply.get("message_id")
    target_user_id = FEEDBACK_REPLIES.get(reply_msg_id)

    if not target_user_id:
        ref_text = (reply.get("text") or reply.get("caption") or "")
        m = re.search(r"\bID:\s*(\d+)\b", ref_text)
        if m:
            target_user_id = int(m.group(1))

    if not target_user_id:
        return False

    reply_text = (msg.get("text") or "").strip()
    if not reply_text:
        tg_api("sendMessage", {
            "chat_id": msg["chat"]["id"],
            "text": "Ответить на обращение можно текстовым сообщением.",
        })
        return True

    res = tg_api("sendMessage", {
        "chat_id": target_user_id,
        "text": f"<b>Ответ организаторов STAR:</b>\n{reply_text}",
        "parse_mode": "HTML",
    })
    if res.get("ok"):
        tg_api("sendMessage", {
            "chat_id": msg["chat"]["id"],
            "text": f"Ответ отправлен пользователю (ID: <code>{target_user_id}</code>).",
            "parse_mode": "HTML",
        })
    else:
        tg_api("sendMessage", {
            "chat_id": msg["chat"]["id"],
            "text": "Не удалось отправить ответ пользователю (возможно, он заблокировал бота).",
        })
    return True


def handle_message(msg):
    chat_id = msg.get("chat", {}).get("id")
    user = msg.get("from") or {}
    user_id = user.get("id")
    if not chat_id or not user_id:
        return

    if chat_id == ADMIN_CHAT_ID and msg.get("reply_to_message"):
        if handle_feedback_reply(msg):
            return

    text = (msg.get("text") or "").strip()

    if text in ("/start", "/apply"):
        if not is_subscribed(user_id):
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": f"Чтобы подать заявку, подпишись на канал {CHANNEL_ID} и затем снова нажми /start.",
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Подписаться на канал", "url": CHANNEL_URL}]]
                },
            })
            return
        USER_STATES[user_id] = {"step": "awaiting_nom"}
        send_nomination_menu(chat_id)
        return

    if text == "/feedback":
        USER_STATES[user_id] = {"step": "awaiting_feedback"}
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Напиши следующим сообщением свой вопрос, предложение или сообщение о проблеме — передам организаторам.",
        })
        return

    state = USER_STATES.get(user_id)
    if not state:
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Нажми /start, чтобы выбрать номинацию и отправить заявку.",
        })
        return

    step = state.get("step")

    if step == "awaiting_feedback":
        if not text:
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "Напиши текст обращения следующим сообщением.",
            })
            return

        USER_STATES.pop(user_id, None)
        uname = f"@{user['username']}" if user.get("username") else "без username"
        admin_msg = (
            f"<b>Обратная связь</b>\n"
            f"<b>От:</b> {uname}\n"
            f"<b>ID:</b> <code>{user_id}</code>\n\n"
            f"{text}\n\n"
            f"<i>Чтобы ответить, нажми «Ответить» на это сообщение.</i>"
        )
        sent = tg_api("sendMessage", {
            "chat_id": ADMIN_CHAT_ID,
            "text": admin_msg,
            "parse_mode": "HTML",
        })
        sent_id = (sent.get("result") or {}).get("message_id")
        if sent_id:
            FEEDBACK_REPLIES[sent_id] = user_id

        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Сообщение отправлено организаторам. Если потребуется ответ, он придёт сюда же.",
        })
        return

    if step == "awaiting_nom":
        send_nomination_menu(chat_id)
        return

    if step == "awaiting_photo":
        file_id = None
        if msg.get("photo"):
            file_id = msg["photo"][-1].get("file_id")
        elif msg.get("document"):
            mime = msg["document"].get("mime_type", "")
            if mime.startswith("image/"):
                file_id = msg["document"].get("file_id")

        if not file_id:
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "Нужна именно фотография (или картинка файлом). Пришли фото следующим сообщением.",
            })
            return

        state["photo_file_id"] = file_id
        state["step"] = "awaiting_caption"
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Фото принял. Теперь напиши подпись к заявке (где снято, борт/детали, комментарий):",
        })
        return

    if step == "awaiting_caption":
        if not text:
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "Подпись обязательна. Напиши текст следующим сообщением.",
            })
            return

        sub_id = uuid.uuid4().hex[:10]
        nom_id = state["nom_id"]
        photo_file_id = state["photo_file_id"]

        PENDING_SUBMISSIONS[sub_id] = {
            "sub_id": sub_id,
            "nom_id": nom_id,
            "user": user,
            "photo_file_id": photo_file_id,
            "caption": text,
        }
        USER_STATES.pop(user_id, None)

        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Заявка отправлена на модерацию. Если её одобрят, работа попадёт на голосование.",
        })

        uname = f"@{user['username']}" if user.get("username") else f"id:{user_id}"
        nom_title = NOMINATION_LABELS.get(nom_id, nom_id)
        mod_text = (
            f"<b>Новая заявка #{sub_id}</b>\n"
            f"<b>Номинация:</b> {nom_title} (<code>{nom_id}</code>)\n"
            f"<b>Участник:</b> {uname}\n"
            f"<b>Подпись:</b> {text}"
        )

        tg_api("sendPhoto", {
            "chat_id": ADMIN_CHAT_ID,
            "photo": photo_file_id,
            "caption": mod_text,
            "parse_mode": "HTML",
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": "✅ Одобрить", "callback_data": f"mod_ok:{sub_id}"},
                    {"text": "❌ Отклонить", "callback_data": f"mod_no:{sub_id}"},
                ]]
            },
        })


def handle_callback(cq):
    cq_id = cq.get("id")
    from_user = cq.get("from") or {}
    from_id = from_user.get("id")
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    message_id = msg.get("message_id")

    if data == "start_apply":
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id})
        if not is_subscribed(from_id):
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": f"Чтобы подать заявку, подпишись на канал {CHANNEL_ID} и затем снова нажми /start.",
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Подписаться на канал", "url": CHANNEL_URL}]]
                },
            })
            return
        USER_STATES[from_id] = {"step": "awaiting_nom"}
        send_nomination_menu(chat_id)
        return

    if data == "start_feedback":
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id})
        USER_STATES[from_id] = {"step": "awaiting_feedback"}
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Напиши следующим сообщением свой вопрос, предложение или сообщение о проблеме — передам организаторам.",
        })
        return

    if data.startswith("pick_nom:"):
        nom_id = data.split(":", 1)[1]
        if nom_id not in NOMINATION_LABELS:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Неизвестная номинация"})
            return
        if not is_subscribed(from_id):
            tg_api("answerCallbackQuery", {
                "callback_query_id": cq_id,
                "text": f"Сначала подпишись на {CHANNEL_ID}",
                "show_alert": True,
            })
            return

        USER_STATES[from_id] = {"step": "awaiting_photo", "nom_id": nom_id}
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id})
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": f"Номинация: <b>{NOMINATION_LABELS[nom_id]}</b>.\nТеперь отправь фотографию:",
            "parse_mode": "HTML",
        })
        return

    if data.startswith(("mod_ok:", "mod_no:")):
        if from_id != ADMIN_CHAT_ID:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Нет прав модератора", "show_alert": True})
            return

        action, sub_id = data.split(":", 1)
        sub = PENDING_SUBMISSIONS.get(sub_id)
        if not sub:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Заявка уже обработана или устарела"})
            return

        if action == "mod_no":
            PENDING_SUBMISSIONS.pop(sub_id, None)
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Отклонено"})
            tg_api("editMessageCaption", {
                "chat_id": chat_id,
                "message_id": message_id,
                "caption": (msg.get("caption") or "") + "\n\n❌ <b>ОТКЛОНЕНО</b>",
                "parse_mode": "HTML",
            })
            tg_api("sendMessage", {
                "chat_id": sub["user"]["id"],
                "text": f"Твоя заявка в номинацию «{NOMINATION_LABELS.get(sub['nom_id'], sub['nom_id'])}» не прошла модерацию.",
            })
            return

        img_bytes = download_tg_file(sub["photo_file_id"])
        if not img_bytes:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Не удалось скачать фото из Telegram", "show_alert": True})
            return

        cliche_name = build_photo_cliche(sub["nom_id"], sub["user"])
        ok, info = upload_photo_to_github(
            cliche_name,
            img_bytes,
            f"feat(photos): add approved entry {cliche_name}",
        )
        if not ok:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": f"Ошибка GitHub: {info[:120]}", "show_alert": True})
            return

        PENDING_SUBMISSIONS.pop(sub_id, None)
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Одобрено и загружено в photos/"})
        tg_api("editMessageCaption", {
            "chat_id": chat_id,
            "message_id": message_id,
            "caption": (msg.get("caption") or "") + f"\n\n✅ <b>ОДОБРЕНО</b>\nФайл: <code>{info}</code>",
            "parse_mode": "HTML",
        })
        tg_api("sendMessage", {
            "chat_id": sub["user"]["id"],
            "text": f"Твоя заявка в номинацию «{NOMINATION_LABELS.get(sub['nom_id'], sub['nom_id'])}» одобрена!",
        })


@app.route("/webhook/telegram", methods=["POST"])
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    if "message" in update:
        handle_message(update["message"])
    elif "callback_query" in update:
        handle_callback(update["callback_query"])
    return jsonify({"ok": True})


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


ensure_webhook()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)

            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_votes(data):
    with open(VOTES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def validate_init_data(init_data):
    if not init_data or not BOT_TOKEN:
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


def tg_api(method, payload=None, files=None):
    if not BOT_TOKEN:
        return {"ok": False, "error": "missing_bot_token"}
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    try:
        if files:
            r = requests.post(url, data=payload or {}, files=files, timeout=20)
        else:
            r = requests.post(url, json=payload or {}, timeout=15)
        return r.json()
    except Exception as e:
        return {"ok": False, "error": str(e)}


def ensure_webhook():
    if not BOT_TOKEN or not WEBHOOK_BASE_URL:
        return
    webhook_url = f"{WEBHOOK_BASE_URL}/webhook/telegram"
    info = tg_api("getWebhookInfo")
    current_url = (info.get("result") or {}).get("url", "")
    if current_url != webhook_url:
        tg_api("setWebhook", {"url": webhook_url})


def is_subscribed(user_id):
    res = tg_api("getChatMember", {"chat_id": CHANNEL_ID, "user_id": user_id})
    if not res.get("ok"):
        return False
    return res.get("result", {}).get("status") in ("member", "administrator", "creator")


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


def build_photo_cliche(nom_id, user):
    ts = int(time.time())
    rand_hex = f"{random.randint(0, 0xFFFF):04x}"
    raw_author = user.get("username") or str(user.get("id", "anon"))
    safe_author = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_author).strip("_")[:24] or "user"
    return f"{nom_id}__{ts}_{rand_hex}__{safe_author}.jpg"


def upload_photo_to_github(filename, image_bytes, commit_message):
    if not GITHUB_TOKEN or not GITHUB_REPO:
        return False, "missing_github_env"

    repo_path = f"photos/{filename}"
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{repo_path}"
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

    b64 = base64.b64encode(image_bytes).decode("ascii")
    body = {"message": commit_message, "content": b64}
    if sha:
        body["sha"] = sha

    try:
        pr = requests.put(url, headers=headers, json=body, timeout=20)
        if pr.status_code in (200, 201):
            return True, repo_path
        return False, f"github_put_failed_{pr.status_code}: {pr.text[:200]}"
    except Exception as e:
        return False, f"github_put_error: {e}"


def download_tg_file(file_id):
    info = tg_api("getFile", {"file_id": file_id})
    if not info.get("ok"):
        return None
    file_path = info.get("result", {}).get("file_path")
    if not file_path:
        return None
    dl_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    try:
        r = requests.get(dl_url, timeout=20)
        if r.status_code == 200:
            return r.content
    except Exception:
        pass
    return None


def send_nomination_menu(chat_id):
    rows = []
    items = list(NOMINATION_LABELS.items())
    for i in range(0, len(items), 2):
        row = []
        for nom_id, label in items[i : i + 2]:
            row.append({"text": label, "callback_data": f"pick_nom:{nom_id}"})
        rows.append(row)

    rows.append([
        {"text": "Отправить заявку", "callback_data": "start_apply"},
        {"text": "Обратная связь", "callback_data": "start_feedback"},
    ])

    tg_api("sendMessage", {
        "chat_id": chat_id,
        "text": "Выбери номинацию для подачи заявки (обязательно нужны фото и подпись) или воспользуйся кнопками ниже:",
        "reply_markup": {"inline_keyboard": rows},
    })


def handle_feedback_reply(msg):
    reply = msg.get("reply_to_message") or {}
    reply_msg_id = reply.get("message_id")
    target_user_id = FEEDBACK_REPLIES.get(reply_msg_id)

    if not target_user_id:
        ref_text = (reply.get("text") or reply.get("caption") or "")
        m = re.search(r"\bID:\s*(\d+)\b", ref_text)
        if m:
            target_user_id = int(m.group(1))

    if not target_user_id:
        return False

    reply_text = (msg.get("text") or "").strip()
    if not reply_text:
        tg_api("sendMessage", {
            "chat_id": msg["chat"]["id"],
            "text": "Ответить на обращение можно текстовым сообщением.",
        })
        return True

    res = tg_api("sendMessage", {
        "chat_id": target_user_id,
        "text": f"<b>Ответ организаторов STAR:</b>\n{reply_text}",
        "parse_mode": "HTML",
    })
    if res.get("ok"):
        tg_api("sendMessage", {
            "chat_id": msg["chat"]["id"],
            "text": f"Ответ отправлен пользователю (ID: <code>{target_user_id}</code>).",
            "parse_mode": "HTML",
        })
    else:
        tg_api("sendMessage", {
            "chat_id": msg["chat"]["id"],
            "text": "Не удалось отправить ответ пользователю (возможно, он заблокировал бота).",
        })
    return True


def handle_message(msg):
    chat_id = msg.get("chat", {}).get("id")
    user = msg.get("from") or {}
    user_id = user.get("id")
    if not chat_id or not user_id:
        return

    if chat_id == ADMIN_CHAT_ID and msg.get("reply_to_message"):
        if handle_feedback_reply(msg):
            return

    text = (msg.get("text") or "").strip()

    if text in ("/start", "/apply"):
        if not is_subscribed(user_id):
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": f"Чтобы подать заявку, подпишись на канал {CHANNEL_ID} и затем снова нажми /start.",
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Подписаться на канал", "url": CHANNEL_URL}]]
                },
            })
            return
        USER_STATES[user_id] = {"step": "awaiting_nom"}
        send_nomination_menu(chat_id)
        return

    if text == "/feedback":
        USER_STATES[user_id] = {"step": "awaiting_feedback"}
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Напиши следующим сообщением свой вопрос, предложение или сообщение о проблеме — передам организаторам.",
        })
        return

    state = USER_STATES.get(user_id)
    if not state:
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Нажми /start, чтобы выбрать номинацию и отправить заявку.",
        })
        return

    step = state.get("step")

    if step == "awaiting_feedback":
        if not text:
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "Напиши текст обращения следующим сообщением.",
            })
            return

        USER_STATES.pop(user_id, None)
        uname = f"@{user['username']}" if user.get("username") else "без username"
        admin_msg = (
            f"<b>Обратная связь</b>\n"
            f"<b>От:</b> {uname}\n"
            f"<b>ID:</b> <code>{user_id}</code>\n\n"
            f"{text}\n\n"
            f"<i>Чтобы ответить, нажми «Ответить» на это сообщение.</i>"
        )
        sent = tg_api("sendMessage", {
            "chat_id": ADMIN_CHAT_ID,
            "text": admin_msg,
            "parse_mode": "HTML",
        })
        sent_id = (sent.get("result") or {}).get("message_id")
        if sent_id:
            FEEDBACK_REPLIES[sent_id] = user_id

        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Сообщение отправлено организаторам. Если потребуется ответ, он придёт сюда же.",
        })
        return

    if step == "awaiting_nom":
        send_nomination_menu(chat_id)
        return

    if step == "awaiting_photo":
        file_id = None
        if msg.get("photo"):
            file_id = msg["photo"][-1].get("file_id")
        elif msg.get("document"):
            mime = msg["document"].get("mime_type", "")
            if mime.startswith("image/"):
                file_id = msg["document"].get("file_id")

        if not file_id:
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "Нужна именно фотография (или картинка файлом). Пришли фото следующим сообщением.",
            })
            return

        state["photo_file_id"] = file_id
        state["step"] = "awaiting_caption"
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Фото принял. Теперь напиши подпись к заявке (где снято, борт/детали, комментарий):",
        })
        return

    if step == "awaiting_caption":
        if not text:
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "Подпись обязательна. Напиши текст следующим сообщением.",
            })
            return

        sub_id = uuid.uuid4().hex[:10]
        nom_id = state["nom_id"]
        photo_file_id = state["photo_file_id"]

        PENDING_SUBMISSIONS[sub_id] = {
            "sub_id": sub_id,
            "nom_id": nom_id,
            "user": user,
            "photo_file_id": photo_file_id,
            "caption": text,
        }
        USER_STATES.pop(user_id, None)

        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Заявка отправлена на модерацию. Если её одобрят, работа попадёт на голосование.",
        })

        uname = f"@{user['username']}" if user.get("username") else f"id:{user_id}"
        nom_title = NOMINATION_LABELS.get(nom_id, nom_id)
        mod_text = (
            f"<b>Новая заявка #{sub_id}</b>\n"
            f"<b>Номинация:</b> {nom_title} (<code>{nom_id}</code>)\n"
            f"<b>Участник:</b> {uname}\n"
            f"<b>Подпись:</b> {text}"
        )

        tg_api("sendPhoto", {
            "chat_id": ADMIN_CHAT_ID,
            "photo": photo_file_id,
            "caption": mod_text,
            "parse_mode": "HTML",
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": "✅ Одобрить", "callback_data": f"mod_ok:{sub_id}"},
                    {"text": "❌ Отклонить", "callback_data": f"mod_no:{sub_id}"},
                ]]
            },
        })


def handle_callback(cq):
    cq_id = cq.get("id")
    from_user = cq.get("from") or {}
    from_id = from_user.get("id")
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    chat_id = msg.get("chat", {}).get("id")
    message_id = msg.get("message_id")

    if data == "start_apply":
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id})
        if not is_subscribed(from_id):
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": f"Чтобы подать заявку, подпишись на канал {CHANNEL_ID} и затем снова нажми /start.",
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Подписаться на канал", "url": CHANNEL_URL}]]
                },
            })
            return
        USER_STATES[from_id] = {"step": "awaiting_nom"}
        send_nomination_menu(chat_id)
        return

    if data == "start_feedback":
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id})
        USER_STATES[from_id] = {"step": "awaiting_feedback"}
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "Напиши следующим сообщением свой вопрос, предложение или сообщение о проблеме — передам организаторам.",
        })
        return

    if data.startswith("pick_nom:"):
        nom_id = data.split(":", 1)[1]
        if nom_id not in NOMINATION_LABELS:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Неизвестная номинация"})
            return
        if not is_subscribed(from_id):
            tg_api("answerCallbackQuery", {
                "callback_query_id": cq_id,
                "text": f"Сначала подпишись на {CHANNEL_ID}",
                "show_alert": True,
            })
            return

        USER_STATES[from_id] = {"step": "awaiting_photo", "nom_id": nom_id}
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id})
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": f"Номинация: <b>{NOMINATION_LABELS[nom_id]}</b>.\nТеперь отправь фотографию:",
            "parse_mode": "HTML",
        })
        return

    if data.startswith(("mod_ok:", "mod_no:")):
        if from_id != ADMIN_CHAT_ID:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Нет прав модератора", "show_alert": True})
            return

        action, sub_id = data.split(":", 1)
        sub = PENDING_SUBMISSIONS.get(sub_id)
        if not sub:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Заявка уже обработана или устарела"})
            return

        if action == "mod_no":
            PENDING_SUBMISSIONS.pop(sub_id, None)
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Отклонено"})
            tg_api("editMessageCaption", {
                "chat_id": chat_id,
                "message_id": message_id,
                "caption": (msg.get("caption") or "") + "\n\n❌ <b>ОТКЛОНЕНО</b>",
                "parse_mode": "HTML",
            })
            tg_api("sendMessage", {
                "chat_id": sub["user"]["id"],
                "text": f"Твоя заявка в номинацию «{NOMINATION_LABELS.get(sub['nom_id'], sub['nom_id'])}» не прошла модерацию.",
            })
            return

        img_bytes = download_tg_file(sub["photo_file_id"])
        if not img_bytes:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Не удалось скачать фото из Telegram", "show_alert": True})
            return

        cliche_name = build_photo_cliche(sub["nom_id"], sub["user"])
        ok, info = upload_photo_to_github(
            cliche_name,
            img_bytes,
            f"feat(photos): add approved entry {cliche_name}",
        )
        if not ok:
            tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": f"Ошибка GitHub: {info[:120]}", "show_alert": True})
            return

        PENDING_SUBMISSIONS.pop(sub_id, None)
        tg_api("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Одобрено и загружено в photos/"})
        tg_api("editMessageCaption", {
            "chat_id": chat_id,
            "message_id": message_id,
            "caption": (msg.get("caption") or "") + f"\n\n✅ <b>ОДОБРЕНО</b>\nФайл: <code>{info}</code>",
            "parse_mode": "HTML",
        })
        tg_api("sendMessage", {
            "chat_id": sub["user"]["id"],
            "text": f"Твоя заявка в номинацию «{NOMINATION_LABELS.get(sub['nom_id'], sub['nom_id'])}» одобрена!",
        })


@app.route("/webhook/telegram", methods=["POST"])
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    if "message" in update:
        handle_message(update["message"])
    elif "callback_query" in update:
        handle_callback(update["callback_query"])
    return jsonify({"ok": True})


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


ensure_webhook()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
