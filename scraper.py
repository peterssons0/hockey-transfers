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

# Klistra in dina kopierade Roll-ID:n från Discord innanför citattecknen
# Lämna tomt ("") för lag du inte vill pinga
TEAM_ROLES = {
    # SHL (2026/2027)
    "Skellefteå": "544910143582896138",
    "Luleå": "1023991697748795524",
    "Frölunda": "1023992327011836055",
    "Färjestad": "1023991414947844116",
    "Brynäs": "1105939706157473813",
    "Björklöven": "1105937612532887645",
    "HV71": "1023992691450720316",
    "Linköping": "1023992687923318854",
    "Malmö": "1023992048027697243",
    "Rögle": "1023992292362698825",
    "Timrå": "1023992474458411100",
    "Växjö": "1023992524815224902",
    "Örebro": "1023992153367646208",
    "Djurgården": "1105937725057663047",
    # HockeyAllsvenskan (2026/2027)
    "Leksand": "1023992649495085166",
    "MoDo": "1103023211257536542",
    "AIK": "1105936943910502470",
    "Södertälje": "1105938139144540240",
    "Karlskoga": "1105937967027068980",
    "Mora": "1105938135197687829",
    "Västerås": "1105938877576921159",
    "Nybro": "1105938992639262760",
    "Kalmar": "1130975845280923729",
    "Almtuna": "1105937501010526291",
    "Östersund": "1105938981650178108",
    "Oskarshamn": "1023992604104343723",
    "Vimmerby": "1355122435187413133",
    "Visby/Roma": "1500425052737503322",
}

STRICT_TITLE_KEYWORDS = [
    "klar för", "värvar", "rykte", "ryktas", "lämnar", "bryter",
    "skilda vägar", "lånas ut", "lånar", "förlänger", "nytt kontrakt",
    "bekräftat", "bekräftar", "officiellt", "avslöjar", "uppges",
    "presenterar", "presenteras", "skriver på", "skrivit på",
    "dumpas", "sparkas", "sparkad", "sparkats", "entledigas", "entledigad",
    "ny klubb", "nyförvärv", "välkommen till", "stannar i", "tackar för sig",
    "ny back", "ny center", "ny forward", "ny målvakt",
    "ny tränare", "ny huvudtränare", "ny assisterande", "tränarbyte",
    "ansluter till", "flyttar till", "återvänder till",
]

COACH_KEYWORDS = [
    "huvudtränare", "assisterande tränare", "assisterande", "tränare",
    "tränarbyte", "entledigas", "entledigad", "sparkad", "sparkats",
    "ledarstaben", "sportchef",
]

SHL_TEAMS = [
    "Skellefteå", "Luleå", "Frölunda", "Färjestad", "Brynäs", "Björklöven",
    "HV71", "Linköping", "Malmö", "Rögle", "Timrå", "Växjö", "Örebro", "Djurgården",
]

HA_TEAMS = [
    "Leksand", "MoDo", "AIK", "Södertälje", "Karlskoga", "Mora",
    "Västerås", "Nybro", "Kalmar", "Almtuna", "Östersund", "Oskarshamn",
    "Vimmerby", "Visby/Roma",
]

IGNORE_KEYWORDS = [
    "nhl", "ahl", "tre kronor", "jvm", "damkronorna", "sdhl",
    "sänkte", "besegrade", "vann mot", "förlorade", "uttagning",
    "inför matchen", "krönika", "betyg", "avstängd", "anmäls",
    "därför lämnade", "därför skrev", "ångrar", "podden", "studio",
]


def load_state():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return {"urls": set(data), "recent": []}
            return {
                "urls": set(data.get("urls", [])),
                "recent": data.get("recent", []),
            }
    return {"urls": set(), "recent": []}


def save_state(state):
    payload = {
        "urls": list(state["urls"])[-500:],
        "recent": state["recent"][-40:],
    }
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def detect_league_and_team(text):
    text_lower = text.lower()
    matched_teams = [t for t in SHL_TEAMS + HA_TEAMS if t.lower() in text_lower]
    team_str = ", ".join(matched_teams) if matched_teams else "Ej specificerat"

    if any(t.lower() in text_lower for t in SHL_TEAMS) or "shl" in text_lower:
        return "SHL", team_str, matched_teams
    if any(t.lower() in text_lower for t in HA_TEAMS) or "hockeyallsvenskan" in text_lower:
        return "HockeyAllsvenskan", team_str, matched_teams
    return None, team_str, matched_teams


def is_madhawk_article(entry, full_text):
    author = entry.get("author", "").lower()
    t = full_text.lower()
    return any(x in author or x in t for x in ["johan svensson", "madhawk"])


def is_coach_story(title, summary):
    combined = f"{title} {summary}".lower()
    return any(w in combined for w in COACH_KEYWORDS)


def classify_news(title, summary, is_madhawk):
    t = title.lower()
    if any(w in t for w in ["rykte", "ryktas", "avslöjar", "uppges"]):
        if is_madhawk:
            return "MRMADHAWK", "🦅 MRMADHAWK AVSLÖJAR", "Rykte / Avslöjande", 10181046
        return "RYKTE", "🚨 RYKTE", "Rykte / Avslöjande", 15158332
    if is_coach_story(title, summary):
        return "TRANARE", "🧑‍🏫 TRÄNARE", "Tränare / Ledarstab", 12745742
    if any(w in t for w in ["lämnar", "bryter", "skilda vägar", "dumpas", "sparkas", "sparkad", "sparkats", "entledigas", "entledigad", "tackar för sig"]):
        return "LAMNAR", "👋 LÄMNAR", "Lämnar klubben", 15105570
    if any(w in t for w in ["lånas ut", "lånar"]):
        return "LAN", "🔄 LÅN", "Utlåning", 15844367
    return "KLART", "✅ KLART", "Officiellt / Kontrakt", 3066993


def is_duplicate_story(title, category, recent_items):
    clean_new = re.sub(r"[^a-zåäö0-9 ]", "", title.lower())
    for item in recent_items:
        if item["category"] != category:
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
    league, team_str, matched_teams = detect_league_and_team(full_text)
    league_display = league if league else "SHL / HockeyAllsvenskan"

    pings = [f"<@&{TEAM_ROLES[t]}>" for t in matched_teams if TEAM_ROLES.get(t)]
    content_str = " ".join(pings)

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
        "footer": {"text": f"Källa: {source}"},
    }

    if clean_summary:
        embed["description"] = clean_summary

    if image_url:
        embed["thumbnail"] = {"url": image_url}

    payload = {"embeds": [embed]}
    if content_str:
        payload["content"] = content_str

    response = requests.post(WEBHOOK_URL, json=payload, timeout=15)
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
            league, _, _ = detect_league_and_team(full_text)
            madhawk = is_madhawk_article(entry, full_text)

            if not ((has_transfer and league) or (madhawk and has_transfer)):
                continue

            url_id = hashlib.md5(link.encode("utf-8")).hexdigest()
            if url_id in state["urls"]:
                continue

            state["urls"].add(url_id)
            state_changed = True

            category, badge, status_label, color = classify_news(title, summary, madhawk)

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
