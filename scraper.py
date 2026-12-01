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

CONFIRM_SIGNING_KEYWORDS = [
    "klar för", "värvar", "skriver på", "skrivit på", "presenterar",
    "presenteras", "nyförvärv", "välkommen till", "ansluter till",
    "flyttar till", "återvänder till", "bekräftat", "bekräftar",
    "officiellt", "ny back", "ny center", "ny forward", "ny målvakt",
]

EXTENSION_KEYWORDS = [
    "förlänger", "förlängde", "nytt kontrakt", "stannar i",
]

RUMOR_KEYWORDS = [
    "rykte", "ryktas", "avslöjar", "uppges", "kan värva",
    "jagad av", "aktuell för",
]

LEAVE_KEYWORDS = [
    "lämnar", "bryter", "skilda vägar", "dumpas", "sparkas",
    "sparkad", "entledigas", "entledigad", "tackar för sig",
]

LOAN_KEYWORDS = [
    "lånas ut", "lånar", "lån",
]

COACH_ROLES = [
    "huvudtränare", "assisterande tränare", "tränarstaben", "ledarstaben",
    "ny tränare", "ny huvudtränare", "tränarbyte", "bakom bänken",
    "sportchef", "klubbchef",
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

TITLE_IGNORE_KEYWORDS = [
    "nhl", "ahl", "tre kronor", "jvm", "damkronorna", "sdhl",
    "sänkte", "besegrade", "vann mot", "förlorade", "uttagning",
    "inför matchen", "krönika", "betyg", "avstängd", "anmäls",
    "därför lämnade", "därför skrev", "ångrar", "podden", "studio",
    "comeback", "spelklar", "skadad", "skada", "rehab", "frånvaro",
    "ärliga samtalet", "talar ut", "berättar om", "sprack", "slår tillbaka",
]

FALSE_POSITIVE_PHRASES = [
    "klar för comeback",
    "spelklar",
    "tillbaka efter skada",
    "missat hela",
    "varför det inte blev",
    "blev inget spel",
    "blev aldrig någon",
    "tackade nej till",
    "i somras",
    "i våras",
    "tidigare i höstas",
    "valde i stället",
    "valde istället",
    "kopplades ihop med",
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


def clean_html(raw):
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    txt = re.sub(r"\s*The post\s+.*?\s+appeared first on\s+.*$", "", txt, flags=re.I)
    return re.sub(r"\s+", " ", txt).strip()


def detect_league_and_team(title, summary):
    title_l = title.lower()
    full_l = f"{title} {summary}".lower()

    # Rensa rena motståndarformuleringar som "vinsten mot Malmö" / "matchen mot Malmö"
    cleaned_full_l = re.sub(
        r"\b(?:vinsten|förlusten|segern|matchen|mötet)\s+mot\s+[a-zåäö/]+",
        "",
        full_l,
    )

    title_teams = [
        t for t in SHL_TEAMS + HA_TEAMS
        if re.search(rf"\b{re.escape(t.lower())}\b", title_l)
    ]
    if title_teams:
        matched_teams = title_teams
    else:
        if any(
            phrase in full_l
            for phrase in ["ryktades till", "kopplades ihop med", "i höstas", "i somras", "i våras"]
        ):
            return None, "Ej specificerat", []
        matched_teams = [
            t for t in SHL_TEAMS + HA_TEAMS
            if re.search(rf"\b{re.escape(t.lower())}\b", cleaned_full_l)
        ]

    team_str = ", ".join(matched_teams) if matched_teams else "Ej specificerat"

    if any(t in SHL_TEAMS for t in matched_teams) or "shl" in title_l:
        return "SHL", team_str, matched_teams
    if any(t in HA_TEAMS for t in matched_teams) or "hockeyallsvenskan" in title_l:
        return "HockeyAllsvenskan", team_str, matched_teams
    return None, team_str, matched_teams


def is_madhawk_article(entry, full_text):
    author = entry.get("author", "").lower()
    t = full_text.lower()
    return any(x in author or x in t for x in ["johan svensson", "madhawk"])


def is_coach_move(title, summary):
    title_l = title.lower()
    full_l = f"{title} {summary}".lower()
    has_role = any(r in full_l for r in COACH_ROLES)
    has_action = any(
        a in title_l for a in CONFIRM_SIGNING_KEYWORDS + EXTENSION_KEYWORDS + RUMOR_KEYWORDS + LEAVE_KEYWORDS
    ) or any(
        a in full_l
        for a in [
            "klar för", "ny huvudtränare", "ny tränare", "tar över",
            "entledigad", "entledigas", "sparkad", "sparkas", "tränarbyte",
        ]
    )
    return has_role and has_action


def classify_news(title, summary, is_madhawk):
    t = title.lower()
    full_l = f"{title} {summary}".lower()
    blocked_terms = FALSE_POSITIVE_PHRASES + ["comeback", "spelklar", "skada", "skadad"]

    # Tränarförändringar kollas före rykten så t.ex. "entlediga" inte fastnar på "uppgifter"
    if is_coach_move(title, summary):
        return "TRANARE", "🧑‍🏫 TRÄNARE", "Tränarbyte / Avtal", 12745742

    if any(w in t for w in ["rykte", "ryktas", "avslöjar", "uppges"]):
        if is_madhawk:
            return "MRMADHAWK", "🦅 MRMADHAWK AVSLÖJAR", "Rykte / Avslöjande", 10181046
        return "RYKTE", "🚨 RYKTE", "Rykte / Avslöjande", 15158332

    if any(w in t for w in LEAVE_KEYWORDS):
        return "LAMNAR", "👋 LÄMNAR", "Lämnar klubben", 15105570

    if any(w in t for w in LOAN_KEYWORDS):
        return "LAN", "🔄 LÅN", "Utlåning", 15844367

    if any(w in t for w in EXTENSION_KEYWORDS):
        if not any(bad in full_l for bad in blocked_terms):
            return "FORLANGNING", "✍️ FÖRLÄNGER", "Förlängning", 3447003

    if any(w in t for w in CONFIRM_SIGNING_KEYWORDS):
        if not any(bad in full_l for bad in blocked_terms):
            return "KLART", "✅ KLART", "Officiellt / Kontrakt", 3066993

    return None, None, None, None


def is_duplicate_story(title, category, recent_items):
    clean_new = re.sub(r"[^a-zåäö0-9 ]", "", title.lower())
    for item in recent_items:
        if item["category"] != category:
            continue
        clean_old = re.sub(r"[^a-zåäö0-9 ]", "", item["title"].lower())
        similarity = difflib.SequenceMatcher(None, clean_new, clean_old).ratio()
        if similarity > 0.72:
            return True
    return False


def get_image_url(entry):
    if "media_content" in entry and entry.media_content:
        return entry.media_content[0].get("url")
    if "enclosures" in entry and entry.enclosures:
        return entry.enclosures[0].get("href")
    return None


def clean_summary_text(summary):
    txt = clean_html(summary)
    if not txt:
        return ""

    sentences = re.findall(r"[^.!?]+[.!?]+(?=\s|$)", txt)
    if sentences:
        out = ""
        for s in sentences:
            s_clean = s.strip()
            if not out:
                out = s_clean
            elif len(out) + 1 + len(s_clean) <= 260:
                out += " " + s_clean
            else:
                break
        if len(out) >= 25:
            return out

    if len(txt) > 220:
        cut = txt[:220].rsplit(" ", 1)[0].rstrip(" ,;:-–—")
        return cut + "..."
    return txt


def send_discord_embed(source, title, link, summary, image_url, badge, status_label, color, league, team_str, matched_teams):
    if not WEBHOOK_URL:
        print("Varning: DISCORD_WEBHOOK_URL saknas!")
        return

    league_display = league if league else "SHL / HockeyAllsvenskan"
    pings = [f"<@&{TEAM_ROLES[t]}>" for t in matched_teams if TEAM_ROLES.get(t)]
    content_str = " ".join(pings)

    desc = clean_summary_text(summary)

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

    if desc:
        embed["description"] = desc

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

    all_move_keywords = (
        CONFIRM_SIGNING_KEYWORDS
        + EXTENSION_KEYWORDS
        + RUMOR_KEYWORDS
        + LEAVE_KEYWORDS
        + LOAN_KEYWORDS
    )

    for feed_info in RSS_FEEDS:
        source = feed_info["source"]
        feed = feedparser.parse(feed_info["url"])

        for entry in reversed(feed.entries[:50]):
            title = clean_html(entry.get("title", ""))
            link = entry.get("link", "")
            summary = clean_html(entry.get("summary", ""))
            full_text = f"{title} {summary}"
            title_lower = title.lower()
            full_lower = full_text.lower()

            if any(ig in title_lower for ig in TITLE_IGNORE_KEYWORDS):
                continue

            if any(phrase in full_lower for phrase in FALSE_POSITIVE_PHRASES):
                continue

            league, team_str, matched_teams = detect_league_and_team(title, summary)
            has_player_move = any(kw in title_lower for kw in all_move_keywords)
            has_coach_move = is_coach_move(title, summary)
            is_valid_item = has_player_move or has_coach_move
            madhawk = is_madhawk_article(entry, full_text)

            if not ((is_valid_item and league) or (madhawk and is_valid_item)):
                continue

            category, badge, status_label, color = classify_news(title, summary, madhawk)
            if not category:
                continue

            url_id = hashlib.md5(link.encode("utf-8")).hexdigest()
            if url_id in state["urls"]:
                continue

            state["urls"].add(url_id)
            state_changed = True

            if not first_run:
                if is_duplicate_story(title, category, state["recent"]):
                    print(f"Hoppar över dubblett: {title}")
                    continue

                print(f"Skickar: [{category}] {title}")
                img = get_image_url(entry)
                send_discord_embed(
                    source, title, link, summary, img,
                    badge, status_label, color, league, team_str, matched_teams
                )

            state["recent"].append({"title": title, "category": category})

    if first_run:
        print("Första körningen klar! Nuvarande artiklar sparade som baslinje.")

    if state_changed:
        save_state(state)


if __name__ == "__main__":
    check_feeds()
