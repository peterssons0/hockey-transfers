import os
import re
import html
import json
import hashlib
import difflib
import requests
import feedparser

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL")
SEEN_FILE = "seen_transfers.json"

RSS_FEEDS = [
    {"source": "Hockeysverige", "url": "https://hockeysverige.se/feed/"},
    {"source": "Expressen Hockey", "url": "https://feeds.expressen.se/sport/hockey/"},
]

# Mönster i rubriken som indikerar övergång, rykte, lån eller kontrakt
STRICT_TITLE_KEYWORDS = [
    "klar för", "värvar", "rykte", "ryktas", "lämnar", "bryter",
    "skilda vägar", "lånas ut", "lånar", "förlänger", "nytt kontrakt",
    "bekräftat", "bekräftar", "officiellt", "avslöjar", "uppges",
    "presenterar", "presenteras", "skriver på", "skrivit på",
    "dumpas", "sparkas", "ny klubb", "nyförvärv", "välkommen till",
    "stannar i", "tackar för sig", "ny back", "ny center", "ny forward",
    "ny målvakt", "ansluter till", "flyttar till", "återvänder till"
]

SHL_TEAMS = [
    "Skellefteå", "Luleå", "Frölunda", "Färjestad", "Brynäs", "Björklöven",
    "HV71", "Linköping", "Malmö", "Rögle", "Timrå", "Växjö", "Örebro", "Djurgården"
]

HA_TEAMS = [
    "Leksand", "MoDo", "AIK", "Södertälje", "Karlskoga", "Mora",
    "Västerås", "Nybro", "Kalmar", "Almtuna", "Östersund", "Oskarshamn",
    "Vimmerby", "Visby/Roma"
]

# Blockerar matchreferat, landslag, tränarbyten, krönikor och tillbakablickar
IGNORE_KEYWORDS = [
    "nhl", "ahl", "tre kronor", "jvm", "damkronorna", "sdhl",
    "huvudtränare", "tränare", "assisterande", "sportchef", "klubbchef",
    "sänkte", "besegrade", "vann mot", "förlorade", "uttagning",
    "inför matchen", "krönika", "betyg", "avstängd", "anmäls",
    "därför lämnade", "därför skrev", "ångrar", "podden", "studio"
]

def load_state():
    """Laddar både sedda URL:er och nyliga rubriker för dubblettskydd."""
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            # Hantera migrering om filen fortfarande bara är en gammal lista
            if isinstance(data, list):
                return {"urls": set(data), "recent": []}
            return {
                "urls": set(data.get("urls", [])),
                "recent": data.get("recent", [])
            }
    return {"urls": set(), "recent": []}

def save_state(state):
    payload = {
        "urls": list(state["urls"])[-500:],
        "recent": state["recent"][-40:]  # Sparar de 40 senaste postade händelserna
    }
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

def detect_league_and_team(text):
    text_lower = text.lower()
    matched_teams = [t for t in SHL_TEAMS + HA_TEAMS if t.lower() in text_lower]
    team_str = ", ".join(matched_teams) if matched_teams else "Ej specificerat"

    if any(t.lower() in text_lower for t in SHL_TEAMS) or "shl" in text_lower:
        return "SHL", team_str
    if any(t.lower() in text_lower for t in HA_TEAMS) or "hockeyallsvenskan" in text_lower:
        return "HockeyAllsvenskan", team_str
    return None, team_str

def is_madhawk_article(entry, full_text):
    author = entry.get("author", "").lower()
    t = full_text.lower()
    return any(x in author or x in t for x in ["johan svensson", "madhawk"])

def classify_news(title, is_madhawk):
    t = title.lower()
    if any(w in t for w in ["rykte", "ryktas", "avslöjar", "uppges"]):
        if is_madhawk:
            return "MRMADHAWK", "🦅 MRMADHAWK AVSLÖJAR", "Rykte / Avslöjande", 10181046  # Lila
        return "RYKTE", "🚨 RYKTE", "Rykte / Avslöjande", 15158332  # Röd
    if any(w in t for w in ["lämnar", "bryter", "skilda vägar", "dumpas", "sparkas", "tackar för sig"]):
        return "LAMNAR", "👋 LÄMNAR", "Lämnar klubben", 15105570      # Orange
    if any(w in t for w in ["lånas ut", "lånar"]):
        return "LAN", "🔄 LÅN", "Utlåning", 15844367               # Guld/Gul
    return "KLART", "✅ KLART", "Officiellt / Kontrakt", 3066993     # Grön

def is_duplicate_story(title, category, recent_items):
    """Hindrar att Expressen och Hockeysverige postar exakt samma sak två gånger,
    MEN tillåter ny post om status ändrats (t.ex. från RYKTE till KLART)."""
    clean_new = re.sub(r"[^a-zåäö0-9 ]", "", title.lower())
    for item in recent_items:
        if item["category"] != category:
            # Om det var ett rykte igår och är KLART idag -> INTE en dubblett!
            continue
        clean_old = re.sub(r"[^a-zåäö0-9 ]", "", item["title"].lower())
        similarity = difflib.SequenceMatcher(None, clean_new, clean_old).ratio()
        if similarity > 0.68:
            return True
    return False

def get_image_url(entry):
    if "media_content" in entry and entry.media_content:
        return entry.media_content[0].get("url")
    if "enclosures" in entry and entry.enclosures:
        return entry.enclosures[0].get("href")
    return None

def send_discord_embed(source, title, link, summary, image_url, badge, status_label, color):
    if not WEBHOOK_URL:
        print("Varning: DISCORD_WEBHOOK_URL saknas!")
        return

    full_text = f"{title} {summary}"
    league, team_str = detect_league_and_team(full_text)
    league_display = league if league else "SHL / HockeyAllsvenskan"

    clean_summary = html.unescape(re.sub(r"<[^>]+>", " ", summary))
    clean_summary = re.sub(r"\s+", " ", clean_summary).strip()
    if len(clean_summary) > 220:
        clean_summary = clean_summary[:217] + "..."

    embed = {
        "author": {"name": f"{badge} • {league_display}"},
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
    state = load_state()
    first_run = len(state["urls"]) == 0
    state_changed = False

    for feed_info in RSS_FEEDS:
        source = feed_info["source"]
        feed = feedparser.parse(feed_info["url"])

        for entry in reversed(feed.entries[:30]):
            title = html.unescape(entry.get("title", "")).strip()
            link = entry.get("link", "")
            summary = entry.get("summary", "")
            full_text = f"{title} {summary}"
            text_lower = full_text.lower()
            title_lower = title.lower()

            if any(ig in text_lower for ig in IGNORE_KEYWORDS):
                continue

            has_transfer = any(kw in title_lower for kw in STRICT_TITLE_KEYWORDS)
            league, _ = detect_league_and_team(full_text)
            madhawk = is_madhawk_article(entry, full_text)

            if not ((has_transfer and league) or (madhawk and has_transfer)):
                continue

            url_id = hashlib.md5(link.encode("utf-8")).hexdigest()
            if url_id in state["urls"]:
                continue

            state["urls"].add(url_id)
            state_changed = True

            category, badge, status_label, color = classify_news(title, madhawk)

            if not first_run:
                if is_duplicate_story(title, category, state["recent"]):
                    print(f"Hoppar över dubblett: {title}")
                    continue

                print(f"Skickar: [{category}] {title}")
                img = get_image_url(entry)
                send_discord_embed(source, title, link, summary, img, badge, status_label, color)

            state["recent"].append({"title": title, "category": category})

    if first_run:
        print("Första körningen klar! Nuvarande artiklar sparade som baslinje.")

    if state_changed:
        save_state(state)

if __name__ == "__main__":
    check_feeds()
