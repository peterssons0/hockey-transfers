import os
import re
import html
import json
import time
import hashlib
import difflib
import requests
import feedparser

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
SEEN_FILE = "seen_transfers.json"

RSS_FEEDS = [
    {"source": "Hockeysverige", "url": "https://hockeysverige.se/feed/"},
    {"source": "Expressen Hockey", "url": "https://feeds.expressen.se/sport/hockey/"},
    {"source": "Sportbladet Hockey", "url": "https://rss.aftonbladet.se/rss2/small/pages/sections/sportbladet/hockey/"},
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

SHL_TEAMS = [
    "Skellefteå", "Luleå", "Frölunda", "Färjestad", "Brynäs", "Björklöven",
    "HV71", "Linköping", "Malmö", "Rögle", "Timrå", "Växjö", "Örebro", "Djurgården",
]

HA_TEAMS = [
    "Leksand", "MoDo", "AIK", "Södertälje", "Karlskoga", "Mora",
    "Västerås", "Nybro", "Kalmar", "Almtuna", "Östersund", "Oskarshamn",
    "Vimmerby", "Visby/Roma",
]

CANDIDATE_KEYWORDS = [
    "klar för", "klart:", "värvar", "värvas", "rykte", "ryktas",
    "lämnar", "bryter", "skilda vägar", "lånas", "lånar", "utlåning",
    "förlänger", "förlängde", "nytt kontrakt", "skriver kontrakt",
    "bekräftat", "bekräftar", "officiellt", "avslöjar", "uppges", "överens",
    "presenterar", "presenteras", "skriver på", "skrivit på",
    "dumpas", "sparkas", "sparkad", "entledigas", "entledigad",
    "ny klubb", "nyförvärv", "förstärker", "förstärkning", "tillskott",
    "tackar för sig", "ansluter", "återvänder", "tar över",
    "ny tränare", "ny sportchef", "slutförhandlar", "förhandlar",
    "på väg till", "aktuell för", "jagas av", "värvningsjakt",
]

HARD_IGNORE_TITLE = [
    "sänkte", "besegrade", "vann mot", "förlorade", "inför matchen",
    "krönika", "betyg", "avstängd", "anmäls", "podden", "studio",
    "comeback", "spelklar", "rehab", "tre kronor", "jvm", "damkronorna", "sdhl",
    "speltips", "systemförslag", "stänger dörren", "stänger shl-dörren", "ingen återkomst",
    "sillyrummet", "silly-svepet", "veckans silly",
]

CATEGORY_META = {
    "KLART": ("✅ KLART", "Officiellt / Kontrakt", 3066993),
    "FORLANGER": ("✍️ FÖRLÄNGER", "Förlängning", 3447003),
    "RYKTE": ("🚨 RYKTE", "Rykte / Avslöjande", 15158332),
    "MRMADHAWK": ("🦅 MRMADHAWK AVSLÖJAR", "Rykte / Avslöjande", 10181046),
    "LAN": ("🔄 LÅN", "Utlåning", 15844367),
    "LAMNAR": ("👋 LÄMNAR", "Lämnar klubben", 15105570),
    "TRANARE": ("🧑‍🏫 TRÄNARE", "Tränarbyte / Avtal", 12745742),
}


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
        "recent": state["recent"][-50:],
    }
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def clean_html(raw):
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    txt = re.sub(r"\s*The post\s+.*?\s+appeared first on\s+.*$", "", txt, flags=re.I)
    return re.sub(r"\s+", " ", txt).strip()


def is_madhawk_article(entry, full_text):
    author = entry.get("author", "").lower()
    t = full_text.lower()
    return any(x in author or x in t for x in ["johan svensson", "madhawk"])


def _pick_groq_model(preferred_model: str) -> str:
    blocked_substrings = ("guard", "whisper", "playai", "tts", "embedding")
    if not GROQ_API_KEY:
        return preferred_model
    try:
        r = requests.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            timeout=10,
        )
        if not r.ok:
            return preferred_model
        raw_models = [m.get("id", "") for m in r.json().get("data", []) if m.get("id")]
        chat_models = [
            m for m in raw_models
            if not any(b in m.lower() for b in blocked_substrings)
        ]
        if not chat_models:
            return preferred_model
        if preferred_model in chat_models:
            return preferred_model
        for candidate in chat_models:
            if any(k in candidate.lower() for k in ("120b", "70b", "qwen", "llama")):
                return candidate
        return chat_models[0]
    except Exception:
        return preferred_model


def analyze_with_ai(title, summary, is_madhawk):
    if not GROQ_API_KEY:
        print("Varning: GROQ_API_KEY saknas!")
        return "ERROR"

    all_teams = ", ".join(SHL_TEAMS + HA_TEAMS)
    prompt = f"""Du är en strikt redaktör för en svensk hockey-Discord som ENDAST bevakar NYA, aktuella spelar- och tränarövergångar, förlängningar, avsked, lån och seriösa transferrykten som direkt berör en klubb i SHL eller HockeyAllsvenskan (säsongen 2026/2027).

Analysera artikeln nedan och avgör om den ska publiceras eller ignoreras.

REGLER FÖR IGNORERA (sätt category = "IGNORERA"):
- Samlingsartiklar / svep / rundor med flera olika ämnen eller punkter (t.ex. "Sillyrummet").
- NHL- eller utlandskontrakt där en spelare som redan spelar i NHL/utomlands skriver på för en annan utländsk klubb (t.ex. "Simon Edvinsson skriver på för Seattle Kraken") – även om spelaren har en gammal bakgrund i en svensk klubb.
- Spelare som REDAN spelar utomlands (t.ex. Schweiz, NHL, AHL) och bara säger att de blir kvar utomlands, nobbar en återkomst eller "stänger dörren" för SHL/HA.
- Skadeuppdateringar eller comeback efter skada (t.ex. "Klar för comeback", "Spelklar").
- Gamla rykten eller samtal från tidigare säsonger/somras som inte blev av.
- Efterhandskommentarer, försvarstal eller reaktioner på ett redan känt beslut.
- Matchreferat, uttagningar, avstängningar eller rena NHL/AHL-nyheter utan direkt koppling till ett SHL- eller HockeyAllsvenskan-lag.

REGLER FÖR KLUBB-MATCHNING:
- Välj ENDAST lag ur denna exakta lista: {all_teams}
- Ta ENDAST med lag som faktiskt värvar, förlänger med, lånar, ryktas värva eller tappar/sparkar personen i fråga JUST NU.
- Ta ALDRIG med lag som bara nämns som matchmotståndare eller som spelarens gamla klubb från tidigare år.

KATEGORIER (välj exakt en):
- "KLART": Bekräftat nyförvärv till ett SHL/HA-lag.
- "FORLANGER": Bekräftad kontraktsförlängning i ett SHL/HA-lag.
- "RYKTE": Aktuellt transferrykte som rör ett enskilt SHL/HA-lag.
- "LAN": Bekräftad utlåning eller inlåning.
- "LAMNAR": Spelare lämnar eller bryter kontraktet med ett SHL/HA-lag JUST NU.
- "TRANARE": Ny tränare/sportchef eller tränare/sportchef som sparkas/lämnar ett SHL/HA-lag.
- "IGNORERA": Allt annat.

Svara ENDAST med giltig JSON i exakt detta format:
{{"category": "KLART", "league": "SHL", "teams": ["Skellefteå"], "person": "Förnamn Efternamn"}}

Rubrik: {title}
Ingress: {summary}
"""

    model_name = _pick_groq_model("openai/gpt-oss-120b")
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
    }

    try:
        res = requests.post(url, headers=headers, json=payload, timeout=20)
        res.raise_for_status()
        raw_text = res.json()["choices"][0]["message"]["content"]
        parsed = json.loads(raw_text)

        cat = parsed.get("category", "IGNORERA").upper()
        if cat == "RYKTE" and is_madhawk:
            cat = "MRMADHAWK"
        if cat not in CATEGORY_META:
            return None

        valid_teams = [t for t in parsed.get("teams", []) if t in TEAM_ROLES]
        if not valid_teams:
            return None

        person = clean_html(parsed.get("person", "")).strip()
        league = "SHL" if any(t in SHL_TEAMS for t in valid_teams) else "HockeyAllsvenskan"
        return {
            "category": cat,
            "league": league,
            "teams": valid_teams,
            "person": person,
        }
    except Exception as e:
        print(f"Groq-fel vid analys av '{title}': {e}")
        return "ERROR"


def is_duplicate_story(title, summary, analysis, recent_items):
    category = analysis["category"]
    teams = analysis["teams"]
    person = analysis.get("person", "").lower().strip()
    clean_new = re.sub(r"[^a-zåäö0-9 ]", "", f"{title} {summary}".lower())

    for item in recent_items[-25:]:
        same_team = bool(set(teams) & set(item.get("teams", [])))
        old_cat = item.get("category", "")
        old_person = item.get("person", "").lower().strip()

        # 1. Samma person + samma klubb = dubblett oavsett tidning
        if person and len(person) >= 4 and old_person and same_team:
            if person == old_person or person in old_person or old_person in person:
                return True

        # 2. En tidning utelämnar namnet ("går skilda vägar med nyförvärvet") för samma klubb & typ
        if same_team and old_cat == category and item in recent_items[-10:]:
            if not person or not old_person:
                return True

        clean_old = re.sub(r"[^a-zåäö0-9 ]", "", f"{item.get('title', '')} {item.get('summary', '')}".lower())
        similarity = difflib.SequenceMatcher(None, clean_new[:180], clean_old[:180]).ratio()
        if similarity > 0.68 or (same_team and similarity > 0.45):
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


def send_discord_embed(source, title, link, summary, image_url, analysis):
    if not WEBHOOK_URL:
        print("Varning: DISCORD_WEBHOOK_URL saknas!")
        return False

    badge, status_label, color = CATEGORY_META[analysis["category"]]
    teams = analysis["teams"]
    team_str = ", ".join(teams)
    pings = [f"<@&{TEAM_ROLES[t]}>" for t in teams if TEAM_ROLES.get(t)]
    content_str = " ".join(pings)

    desc = clean_summary_text(summary)

    embed = {
        "author": {"name": f"{badge} • {analysis['league']}"},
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

    try:
        response = requests.post(WEBHOOK_URL, json=payload, timeout=15)
        if response.status_code == 429:
            retry_after = float(response.json().get("retry_after", 2.0))
            time.sleep(retry_after + 0.5)
            response = requests.post(WEBHOOK_URL, json=payload, timeout=15)
        response.raise_for_status()
        time.sleep(1.2)
        return True
    except Exception as exc:
        print(f"Kunde inte skicka till Discord ({title}): {exc}")
        return False


def check_feeds():
    state = load_state()
    first_run = len(state["urls"]) == 0
    state_changed = False

    for feed_info in RSS_FEEDS:
        source = feed_info["source"]
        feed = feedparser.parse(feed_info["url"])
        print(f"Läser {source}: {len(feed.entries)} artiklar i flödet.")

        for entry in reversed(feed.entries[:50]):
            title = clean_html(entry.get("title", ""))
            link = entry.get("link", "")
            summary = clean_html(entry.get("summary", ""))
            full_text = f"{title} {summary}"
            title_lower = title.lower()
            full_lower = full_text.lower()

            if title.count("•") >= 2:
                continue

            if any(ig in title_lower for ig in HARD_IGNORE_TITLE):
                continue

            if not any(kw in full_lower for kw in CANDIDATE_KEYWORDS):
                continue

            url_id = hashlib.md5(link.encode("utf-8")).hexdigest()
            if url_id in state["urls"]:
                continue

            if first_run:
                state["urls"].add(url_id)
                state_changed = True
                continue

            print(f"[TESTAR AI] {title}")
            madhawk = is_madhawk_article(entry, full_text)
            analysis = analyze_with_ai(title, summary, madhawk)

            if analysis == "ERROR":
                continue

            if not analysis:
                print(f"[AI IGNORERA] {title}")
                state["urls"].add(url_id)
                state_changed = True
                continue

            if is_duplicate_story(title, summary, analysis, state["recent"]):
                print(f"[SKIP DUBBLETT] {title}")
                state["urls"].add(url_id)
                state_changed = True
                continue

            print(f"[SKICKAR] [{analysis['category']}] {title} -> {analysis['teams']}")
            img = get_image_url(entry)
            if send_discord_embed(source, title, link, summary, img, analysis):
                state["urls"].add(url_id)
                state["recent"].append({
                    "title": title,
                    "summary": summary[:200],
                    "category": analysis["category"],
                    "teams": analysis["teams"],
                    "person": analysis.get("person", ""),
                })
                state_changed = True

    if first_run:
        print("Första körningen klar! Nuvarande artiklar sparade som baslinje.")

    if state_changed:
        save_state(state)


if __name__ == "__main__":
    check_feeds()
