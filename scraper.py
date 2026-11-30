import os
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

# Nyckelord för att fånga upp transfers, rykten och kontraktsnyheter
TRANSFER_KEYWORDS = [
    "klar för", "värvar", "rykte", "ryktas", "lämnar", "bryter",
    "lånas ut", "lånar", "förlänger", "nytt kontrakt", "silly",
    "bekräftat", "officiellt", "avslöjar", "uppges", "närmar sig",
    "presenterar", "skriver på", "dumpas", "sparkas"
]

# Filtrera på SHL och HockeyAllsvenskan (inklusive lagnamn)
LEAGUE_KEYWORDS = [
    "shl", "hockeyallsvenskan", "allsvenskan",
    "skellefteå", "luleå", "frölunda", "färjestad", "brynäs", "leksand",
    "hv71", "linköping", "malmö", "rögle", "timrå", "växjö", "örebro", "modo",
    "djurgården", "björklöven", "aik", "södertälje", "karlskoga", "mora",
    "västerås", "nybro", "kalmar", "almtuna", "östersund", "tingsryd", "vimmerby"
]

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()

def save_seen(seen_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen_set)[-500:], f, indent=2)

def send_discord_embed(source, title, link, summary, is_rumour):
    if not WEBHOOK_URL:
        print("Varning: DISCORD_WEBHOOK_URL saknas!")
        return

    color = 15158332 if is_rumour else 3066993  # Röd för rykte, Grön för övrigt
    badge = "🚨 RYKTE / AVSLÖJANDE" if is_rumour else "🏒 SILLY SEASON"

    # Korta ner sammanfattningen om den är lång och rensa bort eventuell HTML
    clean_summary = summary.split("<")[0].strip()
    if len(clean_summary) > 250:
        clean_summary = clean_summary[:247] + "..."

    embed = {
        "title": f"{badge}: {title}",
        "url": link,
        "description": clean_summary,
        "color": color,
        "footer": {"text": f"Källa: {source}"}
    }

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

            full_text = f"{title} {summary}".lower()

            # Kontrollera att artikeln handlar om både transfer/rykte OCH SHL/HA
            has_transfer = any(kw in full_text for kw in TRANSFER_KEYWORDS)
            has_league = any(kw in full_text for kw in LEAGUE_KEYWORDS)

            if not (has_transfer and has_league):
                continue

            item_id = hashlib.md5(link.encode("utf-8")).hexdigest()

            if item_id not in seen:
                seen.add(item_id)
                new_items_found = True

                is_rumour = any(w in full_text for w in ["rykte", "ryktas", "avslöjar", "uppges", "närmar sig", "silly"])

                if not first_run:
                    print(f"Skickar: {title}")
                    send_discord_embed(source, title, link, summary, is_rumour)

    if first_run:
        print("Första körningen klar! Nuvarande artiklar sparade som baslinje.")

    if new_items_found:
        save_seen(seen)

if __name__ == "__main__":
    check_feeds()
