import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
import http.client

# 1. KONFIGURACJA TRYBU TESTOWEGO
# Ustaw TEST_MODE = True, aby pobrac tylko 1 gre i maks. 2 strony (200 recenzji) na probe.
# Ustaw TEST_MODE = False, aby pobrac pelna historie wszystkich 10 gier.
TEST_MODE = False

# 2. NAGŁÓWEK WIKIMEDII
HEADERS = {
    "User-Agent": "SteamWikiBigDataProject/1.0 (https://github.com/Martyna-265/Steam_x_Wikipedia; kontakt: msadowska05@gmail.com)"
}

# Sciezki zapisu
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUT_DIR = os.path.join(BASE_DIR, "bigdata-docker", "data", "input")

STEAM_OUT_DIR = os.path.join(INPUT_DIR, "steam")
WIKI_OUT_DIR = os.path.join(INPUT_DIR, "wiki")

GAMES = [
    ("Slay the Spire 2",         2868840, 2026, "review bomb", ["Slay_the_Spire_II", "Slay_the_Spire_2"]), # 1,5h
    ("007 First Light",          3768760, 2026, "kontrolna",   ["007_First_Light"]), #15min
    ("Split Fiction",            2001120, 2025, "kontrolna",   ["Split_Fiction"]), #30min
    ("Helldivers 2",             553850,  2024, "review bomb", ["Helldivers_2"]), # 5,5h
    ("Cities: Skylines II",      949230,  2023, "review bomb", ["Cities:_Skylines_II"]), # 30min
    ("Overwatch 2",              2357570, 2023, "review bomb", ["Overwatch_(2023_video_game)", "Overwatch_2"]), # 2h
    ("Total War: Warhammer III", 1142710, 2022, "review bomb", ["Total_War:_Warhammer_III"]), # 45min
    ("Need for Speed Unbound",   1846380, 2022, "kontrolna",   ["Need_for_Speed_Unbound"]), #15min
    ("Battlefield 2042",         1517290, 2021, "review bomb", ["Battlefield_2042"]), #1,5h
    ("Cyberpunk 2077",           1091500, 2020, "kontrolna",   ["Cyberpunk_2077"]), #5h
]

RECORDS_PER_FILE = 10000  # Co tyle recenzji zapisujemy nowy plik JSON (bezpieczne dla NiFi)


def print_progress(current, total, prefix="", suffix=""):
    """Rysuje prosty pasek postepu w konsoli bez zewnetrznych bibliotek."""
    bar_len = 30
    total = max(total, 1)
    filled = int(round(bar_len * current / float(total)))
    filled = min(filled, bar_len)
    percents = round(100.0 * current / float(total), 1)
    bar = "#" * filled + "-" * (bar_len - filled)
    sys.stdout.write(f"\r{prefix} [{bar}] {percents:5.1f}% ({current:,}/{total:,}) {suffix}")
    sys.stdout.flush()


def get_json(url, retries=5):
    req = urllib.request.Request(url, headers=HEADERS)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except (
            urllib.error.HTTPError,
            urllib.error.URLError,
            TimeoutError,
            http.client.HTTPException,
            ConnectionError,
        ) as e:
            code = getattr(e, "code", None)
            if code == 404:
                raise
            if attempt == retries:
                print(f"\n[BŁĄD] Nie udalo sie pobrac URL po {retries} probach: {e}")
                raise
            headers = getattr(e, "headers", None)
            wait = int(headers.get("Retry-After") or 0) if headers else 0
            wait = wait or 5 * (2 ** attempt)
            print(f"\n  [Limit zapytan / blad sieci ({e}) - czekam {wait} s...]")
            time.sleep(wait)


def save_games_dictionary():
    """Zapisuje tabele slownikowa games.csv dla Hive."""
    csv_path = os.path.join(INPUT_DIR, "games.csv")
    with open(csv_path, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["appid", "name", "release_year", "group", "wiki_articles"])
        for name, appid, year, group, articles in GAMES:
            writer.writerow([appid, name, year, group, "|".join(articles)])
    print(f"[OK] Zapisano tabele slownikowa: {csv_path}")


def download_wiki_history(games_list):
    """Pobiera cala historie wyswietlen z Wikipedii od 2015-07-01 do wczoraj."""
    print("\n=== ETAP 1: Pobieranie historii z Wikimedia API ===")
    start_str = "20150701"
    end_str = datetime.now(timezone.utc).strftime("%Y%m%d")

    for name, appid, _, _, articles in games_list:
        print(f"-> Pobieram Wikipedie dla: {name} ({articles})")
        all_items = []
        for article in articles:
            url = (
                "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
                f"en.wikipedia/all-access/user/{urllib.parse.quote(article, safe='')}/daily/"
                f"{start_str}/{end_str}"
            )
            try:
                data = get_json(url)
                items = data.get("items", [])
                for item in items:
                    item["appid"] = appid  # Dodajemy appid dla latwiejszego laczenia
                all_items.extend(items)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    print(f"   [Info] Brak artykulu '{article}' w tym okresie (404).")
                else:
                    raise
            time.sleep(0.5)

        out_file = os.path.join(WIKI_OUT_DIR, f"wiki_{appid}.json")
        with open(out_file, "w", encoding="utf-8") as f:
            # Zapisujemy jako JSON Lines (jeden obiekt na linie) - najwygodniejsze dla NiFi/Sparka
            for row in all_items:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"   [Zapisano] {len(all_items):,} rekordow -> {os.path.basename(out_file)}")


def get_steam_total(appid):
    params = {
        "appid": appid, "filter": 1, "languages": ["all"], "purchase_type": 1,
        "num_per_page": 1, "filter_offtopic_activity": False
    }
    url = ("https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/?input_json="
           + urllib.parse.quote(json.dumps(params)))
    data = get_json(url)
    return data.get("response", data).get("total_matching") or 0


def download_steam_history(games_list):
    """Pobiera historie recenzji ze Steam z paginacja i dzieli na paczki po 10 tys. rekordow."""
    print("\n=== ETAP 2: Pobieranie historii z Steamworks API ===")
    max_pages = 2 if TEST_MODE else 999999

    for name, appid, _, _, _ in games_list:
        first_part = os.path.join(STEAM_OUT_DIR, f"steam_{appid}_part_001.json")
        if os.path.exists(first_part):
            print(f"\n-> Gra: {name} (appid: {appid}) - pliki juz istnieja, pomijam.")
            continue

        total_est = get_steam_total(appid)
        if TEST_MODE:
            total_est = min(total_est, max_pages * 100)

        print(f"\n-> Gra: {name} (appid: {appid}) | Szacowana liczba recenzji: {total_est:,}")
        cursor = "*"
        seen_cursors = set()
        buffer = []
        downloaded_count = 0
        file_part = 1
        page = 0

        while page < max_pages:
            if cursor in seen_cursors:
                break
            seen_cursors.add(cursor)

            params = {
                "appid": appid,
                "filter": 1,
                "languages": ["all"],
                "purchase_type": 1,
                "num_per_page": 100,
                "filter_offtopic_activity": False,
                "cursor": cursor,
            }
            url = ("https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/?input_json="
                   + urllib.parse.quote(json.dumps(params)))
            data = get_json(url)
            resp = data.get("response", data)
            reviews = resp.get("reviews", [])

            if not reviews:
                break

            # Dodajemy appid do kazdej recenzji
            for r in reviews:
                r["appid"] = appid
            buffer.extend(reviews)
            downloaded_count += len(reviews)
            page += 1

            print_progress(downloaded_count, total_est, prefix="   Postep:", suffix=f"czesc #{file_part}")

            # Zapisujemy paczke na dysk, gdy zbierze sie 10 000 recenzji
            if len(buffer) >= RECORDS_PER_FILE:
                out_file = os.path.join(STEAM_OUT_DIR, f"steam_{appid}_part_{file_part:03d}.json")
                with open(out_file, "w", encoding="utf-8") as f:
                    for row in buffer:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                buffer = []
                file_part += 1

            cursor = resp.get("cursor")
            if not cursor:
                break
            time.sleep(1.2)  # Bezpieczny odstep, zeby Steam nie zablokowal IP

        # Zapisujemy resztke z bufora
        if buffer:
            out_file = os.path.join(STEAM_OUT_DIR, f"steam_{appid}_part_{file_part:03d}.json")
            with open(out_file, "w", encoding="utf-8") as f:
                for row in buffer:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")

        print(f"\n   [Zakonczono] Pobrano {downloaded_count:,} recenzji dla {name}.")


if __name__ == "__main__":
    os.makedirs(STEAM_OUT_DIR, exist_ok=True)
    os.makedirs(WIKI_OUT_DIR, exist_ok=True)

    print(f"Folder docelowy: {INPUT_DIR}")
    if TEST_MODE:
        print("!!! URUCHOMIONO W TRYBIE TESTOWYM (pobierze tylko 1 gre i 200 recenzji) !!!")
        target_games = [GAMES[1]]  # Helldivers 2
    else:
        print("URUCHOMIONO W TRYBIE PELNYM (pobierze cala historie dla 10 gier)")
        target_games = GAMES

    save_games_dictionary()
    download_wiki_history(target_games)
    download_steam_history(target_games)
    print("\nGotowe! Pliki czekaja w data/input/ na wczytanie przez NiFi.")