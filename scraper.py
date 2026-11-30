import os
import json
import hashlib
from curl_cffi import requests
from bs4 import BeautifulSoup

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL")
SEEN_FILE = "seen_transfers.json"

URLS = [
    {"league": "SHL", "url": "https://www.eliteprospects.com/transfers?league=shl"},
    {"league": "HockeyAllsvenskan", "url": "https://www.eliteprospects.com/transfers?league=hockeyallsvenskan"}
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "sv-SE,sv;q=0.9,en-US;q=0.8,en;q=0.7"
}

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()

def save_seen(seen_set):
    # Sparar de 500 senaste för att hålla filen liten och snabb
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen_set)[-500:], f, indent=2)

def send_discord_embed(league, status, player, player_url, from_team, to_team, date_str):
    if not WEBHOOK_URL:
        print("Varning: DISCORD_WEBHOOK_URL saknas!")
        return

    status_lower = status.lower()
    if "rumour" in status_lower:
        color = 15158332  # Röd
        badge = "🚨 RYKTE"
    elif "loan" in status_lower:
        color = 15844367  # Guld/Gul
        badge = "🔄 LÅN"
    elif "extension" in status_lower:
        color = 3447003   # Blå
        badge = "✍️ FÖRLÄNGNING"
    else:
        color = 3066993   # Grön
        badge = "✅ KLART"

    embed = {
        "title": f"{badge} ({league}): {player}",
        "url": player_url if player_url else "https://www.eliteprospects.com",
        "color": color,
        "fields": [
            {"name": "Från", "value": from_team or "Okänt", "inline": True},
            {"name": "Till", "value": to_team or "Okänt", "inline": True},
            {"name": "Status", "value": status, "inline": True}
        ],
        "footer": {"text": f"EliteProspects • Datum: {date_str}"}
    }

    response = requests.post(WEBHOOK_URL, json={"embeds": [embed]})
    response.raise_for_status()

def scrape_transfers():
    seen = load_seen()
    first_run = len(seen) == 0
    new_items_found = False

    for source in URLS:
        league = source["league"]
        resp = requests.get(source["url"], impersonate="chrome", timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        table = soup.find("table")
        if not table:
            print(f"Hittade ingen tabell för {league} (sidan kan ha ändrat struktur eller blockerat anropet).")
            continue

        rows = table.find_all("tr")[1:]  # Hoppa över rubrikraden
        # Loopa baklänges så att äldst av de nya postas först
        for row in reversed(rows[:25]):
            cols = row.find_all("td")
            if len(cols) < 5:
                continue

            # Plocka ut text ur kolumnerna (Datum, Status, Spelare, Från, Till)
            texts = [c.get_text(" ", strip=True) for c in cols]
            date_str = texts[0]
            status = texts[1]
            player = texts[2]
            from_team = texts[3]
            to_team = texts[4]

            # Hämta länk till spelarens profil om den finns
            player_link_tag = cols[2].find("a")
            player_url = ""
            if player_link_tag and player_link_tag.get("href"):
                href = player_link_tag["href"]
                player_url = href if href.startswith("http") else f"https://www.eliteprospects.com{href}"

            # Skapa ett unikt fingeravtryck för just denna övergång
            raw_id = f"{league}|{status}|{player}|{from_team}|{to_team}"
            item_id = hashlib.md5(raw_id.encode("utf-8")).hexdigest()

            if item_id not in seen:
                seen.add(item_id)
                new_items_found = True
                # Vid allra första körningen sparar vi bara historiken utan att spamma 50 gamla transfers
                if not first_run:
                    print(f"Skickar: {status} - {player} ({from_team} -> {to_team})")
                    send_discord_embed(league, status, player, player_url, from_team, to_team, date_str)

    if first_run:
        print("Första körningen klar! Nuvarande transfers har sparats som baslinje utan att spamma Discord.")

    if new_items_found:
        save_seen(seen)

if __name__ == "__main__":
    scrape_transfers()
