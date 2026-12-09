
import os
import re
import json
import hashlib
import requests
from pathlib import Path
from bs4 import BeautifulSoup
from datetime import datetime, timezone

STATE = Path("state.json")
PENDING = Path("pending.json")

SOURCES = [
    ("Міністерство розвитку громад та територій",
     "https://mindev.gov.ua/news"),
    ("Адміністрація судноплавства",
     "https://marad.gov.ua/ua/news"),
    ("ДП «Документ»",
     "https://pasport.org.ua/news"),
    ("Telegram Адміністрації судноплавства",
     "https://t.me/s/shippingadm"),
]

KEYWORDS = re.compile(
    r"посвідчен\w*\s+особи\s+моряк|\bПОМ\b|"
    r"моряк\w*|seafarer|seaman",
    re.I
)
DOCUMENT = re.compile(
    r"дп\s*[«\"']?\s*документ|"
    r"паспортн\w*\s+сервіс|"
    r"державн\w+\s+підприємств\w+\s+[«\"']?документ",
    re.I
)
START = re.compile(
    r"розпочал[оаи]\s+прийом|розпочина[єе]\s+прийом|"
    r"прийом\s+документів\s+розпочат|почат[оа]\s+прийом|"
    r"запис\s+(?:вже\s+)?відкрит|відкрит[оа]\s+запис|"
    r"послуг[аеи]\s+(?:вже\s+)?доступн|"
    r"можна\s+подати\s+документ",
    re.I
)
PLANS = re.compile(
    r"плану|готують|підготовк|найближчим часом|"
    r"має розпочат|буде запроваджен|планується",
    re.I
)

HEADERS = {"User-Agent": "Mozilla/5.0 PassportWatch/1.0"}

def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default

def write_json(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

def classify(text):
    if not KEYWORDS.search(text) or not DOCUMENT.search(text):
        return None
    if START.search(text):
        return "🟢 ВОЗМОЖНОЕ НАЧАЛО ПРИЁМА — ПРОВЕРИТЬ"
    if PLANS.search(text):
        return "🟡 ПОКА ТОЛЬКО ПЛАНЫ"
    return "🔵 НОВАЯ РЕЛЕВАНТНАЯ ИНФОРМАЦИЯ"

def get_items(name, url):
    response = requests.get(url, headers=HEADERS, timeout=20)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    items = []

    if "t.me/s/" in url:
        for post in soup.select(".tgme_widget_message"):
            node = post.select_one(".tgme_widget_message_text")
            date = post.select_one(".tgme_widget_message_date")
            if node:
                text = node.get_text(" ", strip=True)
                link = date.get("href") if date else url
                items.append((text, link))
        return items

    links = set()
    for a in soup.find_all("a", href=True):
        title = a.get_text(" ", strip=True)
        if not title or not KEYWORDS.search(title):
            continue
        link = requests.compat.urljoin(url, a["href"])
        if link.startswith("http") and link not in links:
            links.add(link)
            items.append((title, link))

    return items[:40]

def send_telegram(message):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram secrets are not configured.")
        return False

    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": message[:4000],
            "disable_web_page_preview": True
        },
        timeout=20
    )
    response.raise_for_status()
    return response.json().get("ok", False)

def main():
    seen = set(read_json(STATE, []))
    pending = read_json(PENDING, [])
    found = []
    errors = []

    for name, url in SOURCES:
        try:
            for title, link in get_items(name, url):
                status = classify(title)
                if not status:
                    continue

                key = hashlib.sha256(
                    (link + title).encode("utf-8")
                ).hexdigest()

                if key not in seen:
                    found.append({
                        "id": key,
                        "source": name,
                        "title": title[:500],
                        "url": link,
                        "status": status
                    })
        except Exception as error:
            errors.append(f"{name}: {error}")
        print(f"Checked: {name}")

    for item in found:
        if item["id"] not in seen:
            pending.append(item)
            seen.add(item["id"])

    write_json(STATE, list(seen)[-5000:])
    write_json(PENDING, pending[-300:])

    # Отчёт отправляется только каждые три часа.
    now = datetime.now(timezone.utc)
    last_report = read_json(Path("last_report.json"), {})
    last = last_report.get("timestamp")

    due = True
    if last:
        try:
            previous = datetime.fromisoformat(last)
            due = (now - previous).total_seconds() >= 10800
        except Exception:
            due = True

    if due:
        if pending:
            lines = ["🇺🇦 МОНИТОРИНГ ПОМ — НОВЫЕ ПУБЛИКАЦИИ\n"]
            for item in pending:
                lines += [
                    item["status"],
                    item["source"],
                    item["title"],
                    item["url"],
                    ""
                ]
        else:
            lines = [
                "🇺🇦 МОНИТОРИНГ ПОМ",
                "За последние проверки новых подходящих публикаций не обнаружено."
            ]

        if errors:
            lines += ["", "⚠️ Ошибки источников:"]
            lines += errors[:5]

        if send_telegram("\n".join(lines)):
            write_json(PENDING, [])
            write_json(Path("last_report.json"), {
                "timestamp": now.isoformat()
            })

    print(f"New: {len(found)} | Pending: {len(pending)}")

if __name__ == "__main__":
    main()
