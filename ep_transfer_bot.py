import os
import re
import json
import hashlib
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
import requests

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL")
SEEN_FILE = "seen_ep_transfers.json"

EP_SOURCES = [
    {
        "league": "SHL",
        "kind": "transfer",
        "url": "https://www.eliteprospects.com/league/shl/transfers/2026-2027",
    },
    {
        "league": "HockeyAllsvenskan",
        "kind": "transfer",
        "url": "https://www.eliteprospects.com/league/hockeyallsvenskan/transfers/2026-2027",
    },
    {
        "league": "SHL",
        "kind": "rumour",
        "url": "https://www.eliteprospects.com/rumours?league=SHL",
    },
    {
        "league": "HockeyAllsvenskan",
        "kind": "rumour",
        "url": "https://www.eliteprospects.com/rumours?league=HockeyAllsvenskan",
    },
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


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_seen(seen_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen_set)[-1000:], f, indent=2, ensure_ascii=False)


def match_tracked_team(raw_team_name):
    if not raw_team_name:
        return None
    low = raw_team_name.lower()
    special = {
        "djurgårdens": "Djurgården",
        "djurgården": "Djurgården",
        "skellefteå": "Skellefteå",
        "björklöven": "Björklöven",
        "karlskoga": "Karlskoga",
        "visby/roma": "Visby/Roma",
        "visby": "Visby/Roma",
        "modo": "MoDo",
    }
    for k, v in special.items():
        if k in low:
            return v
    for team in SHL_TEAMS + HA_TEAMS:
        if re.search(rf"(?<!\w){re.escape(team.lower())}(?!\w)", low):
            return team
    return None


def extract_rows_from_html(html_text, kind):
    soup = BeautifulSoup(html_text, "html.parser")
    items = []

    # 1. Försök först läsa strukturerad Next.js-JSON om den finns på sidan
    next_tag = soup.find("script", id="__NEXT_DATA__")
    if next_tag and next_tag.string:
        try:
            data = json.loads(next_tag.string)
            stack = [data]
            while stack:
                node = stack.pop()
                if isinstance(node, dict):
                    player_obj = node.get("player") or {}
                    from_obj = node.get("fromTeam") or node.get("from") or {}
                    to_obj = node.get("toTeam") or node.get("to") or {}
                    if isinstance(player_obj, dict) and player_obj.get("name") and (from_obj or to_obj):
                        from_name = from_obj.get("name", "") if isinstance(from_obj, dict) else str(from_obj)
                        to_name = to_obj.get("name", "") if isinstance(to_obj, dict) else str(to_obj)
                        status = str(node.get("status") or node.get("type") or "").lower()
                        slug = player_obj.get("slug") or player_obj.get("id") or ""
                        p_url = (
                            f"https://www.eliteprospects.com/player/{slug}"
                            if slug and not str(slug).startswith("http")
                            else (str(slug) or "https://www.eliteprospects.com")
                        )
                        items.append({
                            "date": str(node.get("date") or node.get("createdAt") or "")[:10],
                            "player": player_obj.get("name", "").strip(),
                            "position": str(player_obj.get("position") or "").strip(),
                            "from_team": from_name.strip(),
                            "to_team": to_name.strip(),
                            "status": status,
                            "url": p_url,
                        })
                    for v in node.values():
                        if isinstance(v, (dict, list)):
                            stack.append(v)
                elif isinstance(node, list):
                    stack.extend(node)
        except Exception:
            pass

    if items:
        return items

    # 2. Fallback: parsa HTML-tabellrader direkt
    for tr in soup.select("table tbody tr"):
        tds = tr.select("td")
        if len(tds) < 4:
            continue

        cells = [re.sub(r"\s+", " ", td.get_text(" ", strip=True)).strip() for td in tds]
        player_link = tr.select_one("a[href*='/player/']")
        if not player_link:
            continue

        player_name = re.sub(r"\s+", " ", player_link.get_text(" ", strip=True)).strip()
        href = player_link.get("href", "")
        player_url = href if href.startswith("http") else f"https://www.eliteprospects.com{href}"

        team_links = [
            re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            for a in tr.select("a[href*='/team/']")
        ]

        date_val = next((c for c in cells if re.match(r"^\d{4}-\d{2}-\d{2}$", c)), "")
        row_low = " ".join(cells).lower()

        if kind == "rumour":
            from_team = team_links[0] if len(team_links) >= 1 else ""
            to_team = team_links[1] if len(team_links) >= 2 else (team_links[0] if team_links else "")
            status = "doubtful" if "doubtful" in row_low else ("confirmed" if "confirmed" in row_low else "rumour")
        else:
            from_team = team_links[0] if len(team_links) >= 1 else ""
            to_team = team_links[1] if len(team_links) >= 2 else ""
            if not to_team and len(cells) >= 4:
                from_team, to_team = cells[2], cells[3]
            status = "loan" if "loan" in row_low else "confirmed"

        items.append({
            "date": date_val,
            "player": player_name,
            "position": "",
            "from_team": from_team,
            "to_team": to_team,
            "status": status,
            "url": player_url,
        })

    return items


def classify_ep_item(item, kind, league):
    from_tracked = match_tracked_team(item["from_team"])
    to_tracked = match_tracked_team(item["to_team"])
    status = item["status"]

    if kind == "rumour":
        if "doubtful" in status:
            return None
        target_team = to_tracked or from_tracked
        if not target_team:
            return None
        return {
            "badge": "🚨 RYKTE",
            "type_label": "Rykte (EliteProspects)",
            "color": 15158332,
            "ping_team": target_team,
            "league": league,
        }

    # Bekräftad övergång: avgör om spelaren kommer IN eller LÄMNAR
    is_loan = "loan" in status
    if to_tracked:
        return {
            "badge": "🔄 LÅN" if is_loan else "✅ KLART",
            "type_label": "Utlåning / Inlån" if is_loan else "Nyförvärv",
            "color": 15844367 if is_loan else 3066993,
            "ping_team": to_tracked,
            "league": league,
        }

    if from_tracked:
        return {
            "badge": "👋 LÄMNAR",
            "type_label": "Lämnar klubben",
            "color": 15105570,
            "ping_team": from_tracked,
            "league": league,
        }

    return None


def send_discord_embed(item, meta):
    if not WEBHOOK_URL:
        print("Varning: DISCORD_WEBHOOK_URL saknas!")
        return

    role_id = TEAM_ROLES.get(meta["ping_team"])
    content = f"<@&{role_id}>" if role_id else ""

    from_disp = item["from_team"] or "Okänd klubb"
    to_disp = item["to_team"] or "Okänd klubb"
    pos_disp = f" ({item['position']})" if item["position"] else ""

    embed = {
        "author": {"name": f"{meta['badge']} • {meta['league']}"},
        "title": f"{item['player']}{pos_disp}",
        "url": item["url"],
        "color": meta["color"],
        "description": f"**{from_disp}** ➔ **{to_disp}**",
        "fields": [
            {"name": "Klubb", "value": meta["ping_team"], "inline": True},
            {"name": "Typ", "value": meta["type_label"], "inline": True},
        ],
        "footer": {"text": "Källa: EliteProspects"},
    }

    payload = {"embeds": [embed]}
    if content:
        payload["content"] = content

    r = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    r.raise_for_status()


def run():
    seen = load_seen()
    first_run = len(seen) == 0
    changed = False

    for src in EP_SOURCES:
        try:
            resp = cffi_requests.get(src["url"], impersonate="chrome124", timeout=25)
            resp.raise_for_status()
        except Exception as exc:
            print(f"Kunde inte hämta {src['url']}: {exc}")
            continue

        rows = extract_rows_from_html(resp.text, src["kind"])
        print(f"[{src['league']} - {src['kind']}] Hittade {len(rows)} rader.")

        for item in reversed(rows[:40]):
            meta = classify_ep_item(item, src["kind"], src["league"])
            if not meta:
                continue

            uid_raw = f"{src['kind']}|{item['player']}|{item['from_team']}|{item['to_team']}"
            uid = hashlib.md5(uid_raw.lower().encode("utf-8")).hexdigest()
            if uid in seen:
                continue

            seen.add(uid)
            changed = True

            if not first_run:
                print(f"Skickar: {meta['badge']} {item['player']} ({item['from_team']} -> {item['to_team']})")
                send_discord_embed(item, meta)

    if first_run:
        print("Första körningen klar! Befintliga EP-poster sparade som baslinje.")

    if changed:
        save_seen(seen)


if __name__ == "__main__":
    run()
