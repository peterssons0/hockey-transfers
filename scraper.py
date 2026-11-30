import os
import re
import json
import hashlib
import requests
import feedparser

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL")
SEEN_FILE = "seen_transfers.json"

RSS_FEEDS = [
    {"source": "Hockeysverige", "url": "https://hockeysverige.se/feed/"},
    {"source": "Expressen Hockey", "url": "https://feeds.expressen.se/sport/hockey/"},
]

TRANSFER_KEYWORDS = [
    "klar för", "värvar", "rykte", "ryktas", "lämnar", "bryter",
    "skilda vägar", "lånas ut", "lånar", "förlänger", "nytt kontrakt",
    "bekräftat", "officiellt", "avslöjar", "uppges", "närmar sig",
    "presenterar", "skriver på", "dumpas", "sparkas"
]

SHL_TEAMS = [
    "Skellefteå", "Luleå", "Frölunda", "Färjestad", "Brynäs", "Leksand",
    "HV71", "Linköping", "Malmö", "Rögle", "Timrå", "Växjö", "Örebro", "MoDo"
]

HA_TEAMS = [
    "Djurgården", "Björklöven", "AIK", "Södertälje", "Karlskoga", "Mora",
    "Västerås", "Nybro", "Kalmar", "Almtuna", "Östersund", "Tingsryd", "Vimmerby"
]

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()

def save_seen(seen_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen_set)[-500:], f, indent=2)

def detect_league_and_team(text):
    text_lower = text.lower()
    matched_teams = [t for t in SHL_TEAMS + HA_TEAMS if t.lower() in text_lower]
    team_str = ", ".join(matched_teams) if matched_teams else "Ej specificerat"

    if any(t.lower() in text_lower for t in SHL_TEAMS) or "shl" in text_lower:
        return "SHL", team_str
    if any(t.lower() in text_lower for t in HA_TEAMS) or "hockeyallsvenskan" in text_lower:
        return "HockeyAllsvenskan", team_str
    return None, team_str

def classify_news(text):
    t = text.lower()
    if any(w in t for w in ["rykte", "ryktas", "avslöjar", "uppges", "närmar sig"]):
        return "🚨 RYKTE", "Rykte / Avslöjande", 15158332  # Röd
    if any(w in t for w in ["lämnar", "bryter", "skilda vägar", "dumpas", "sparkas"]):
        return "👋 LÄMNAR", "Lämnar klubben", 15105570      # Orange
    if any(w in t for w in ["lånas ut", "lånar", "lån"]):
        return "🔄 LÅN", "Utlåning", 15844367               # Guld/Gul
    return "✅ KLART", "Officiellt / Kontrakt", 3066993     # Grön

def get_image_url(entry):
    if "media_content" in entry and entry.media_content:
        return entry.media_content[0].get("url")
    if "enclosures" in entry and entry.enclosures:
        return entry.enclosures[0].get("href")
    return None

def send_discord_embed(source, title, link, summary, image_url):
    if not WEBHOOK_URL:
        print("Varning: DISCORD_WEBHOOK_URL saknas!")
        return

    full_text = f"{title} {summary}"
    league, team_str = detect_league_and_team(full_text)
    badge, status_label, color = classify_news(full_text)

    # Rensa HTML-taggar ordentligt
    clean_summary = re.sub(r"<[^>]+>", "", summary).strip()
    if len(clean_summary) > 220:
        clean_summary = clean_summary[:217] + "..."

    embed = {
        "author": {"name": f"{badge} • {league}"},
        "title": title,
        "url": link,
        "color": color,
        "fields": [
            {"name": "Klubb", "value": team_str, "inline": True},
            {"name": "Typ", "value": status_label, "inline": True},
        ],
        "footer": {"text": f"Källa: {source}"}
    }

    if clean_summary:
        embed["description"] = clean_summary

    if image_url:
        embed["thumbnail"] = {"url": image_url}

    response = requests.post(WEBHOOK_URL, json={"embeds": [embed]}, timeout=15)
    response.raise_for_status()

def check_feeds():
    seen = load_seen()
    first_run = len(seen) == 0
    new_items_found = False

    for feed_info in RSS_FEEDS:
        source = feed_info["source"]
        feed = feedparser.parse(feed_info["url"])

        for entry in reversed(feed.entries[:30]):
            title = entry.get("title", "")
            link = entry.get("link", "")
            summary = entry.get("summary", "")
            full_text = f"{title} {summary}"

            has_transfer = any(kw in full_text.lower() for kw in TRANSFER_KEYWORDS)
            league, _ = detect_league_and_team(full_text)

            if not (has_transfer and league):
                continue

            item_id = hashlib.md5(link.encode("utf-8")).hexdigest()

            if item_id not in seen:
                seen.add(item_id)
                new_items_found = True

                if not first_run:
                    print(f"Skickar: {title}")
                    img = get_image_url(entry)
                    send_discord_embed(source, title, link, summary, img)

    if first_run:
        print("Första körningen klar! Nuvarande artiklar sparade som baslinje.")

    if new_items_found:
        save_seen(seen)

if __name__ == "__main__":
    check_feeds()
