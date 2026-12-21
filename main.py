
import requests
import json
import os
from decimal import Decimal, InvalidOperation

STATE_FILE = "state.json"

DISCORD_APPLICATION_ID = os.getenv("DISCORD_APPLICATION_ID")
DISCORD_USER_ID = os.getenv("DISCORD_USER_ID")
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN")

LEETIFY_KEY = os.getenv("LEETIFY_KEY")
STEAM_API_KEY = os.getenv("STEAM_API_KEY")
STEAMWEBAPI_KEY = os.getenv("STEAMWEBAPI_KEY")
STEAM64_ID = os.getenv("STEAM64_ID")

STEAMWEBAPI_BASE = "https://www.steamwebapi.com/steam/api"
CURRENCY = "USD"

WINGMAN_RANKS = {
    1: "Silver 1",
    2: "Silver 2",
    3: "Silver 3",
    4: "Silver 4",
    5: "Silver Elite",
    6: "Silver Elite Master",
    7: "Gold Nova 1",
    8: "Gold Nova 2",
    9: "Gold Nova 3",
    10: "Gold Nova Master",
    11: "Master Guardian 1",
    12: "Master Guardian 2",
    13: "Master Guardian Elite",
    14: "Distinguished Master Guardian",
    15: "Legendary Eagle",
    16: "Legendary Eagle Master",
    17: "Supreme Master First Class",
    18: "The Global Elite"
}

session = requests.Session()


# ---------------- STATE HANDLING ---------------- #

def load_state():
    defaults = {
        "premier": None,
        "wingman": None,
        "name": None,
        "value": None,
        "hours": None
    }

    if not os.path.exists(STATE_FILE):
        return defaults

    try:
        with open(STATE_FILE, "r") as f:
            saved = json.load(f)

        defaults.update(saved)
        return defaults

    except (json.JSONDecodeError, OSError) as e:
        print(f"Could not load state: {e}")
        return defaults


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=4)


# ---------------- API CALLS ---------------- #

def get_leetify_data():
    url = (
        "https://api-public.cs-prod.leetify.com/v3/profile"
        f"?steam64_id={STEAM64_ID}"
    )

    headers = {"_leetify_key": LEETIFY_KEY}

    try:
        r = session.get(url, headers=headers, timeout=30)
        r.raise_for_status()
        return r.json()

    except requests.RequestException as e:
        print(f"Leetify API error: {e}")
        return None


def get_buff163_value():
    """
    Fetches the CS2 inventory through SteamWebAPI.

    markets=buff restricts third-party pricing to Buff163.
    pricereal is therefore the Buff163 price, not a blended
    price from multiple marketplaces.
    """

    if not STEAMWEBAPI_KEY:
        print("Missing STEAMWEBAPI_KEY environment variable.")
        return None

    if not STEAM64_ID:
        print("Missing STEAM64_ID environment variable.")
        return None

    url = f"{STEAMWEBAPI_BASE}/inventory"

    headers = {
        "X-Api-Key": STEAMWEBAPI_KEY
    }

    params = {
        "steam_id": STEAM64_ID,
        "game": "cs2",
        "markets": "buff",
        "currency": CURRENCY,
        "parse": "1",
        "group": "1",
        "limit": "10000",
        "production": "1"
    }

    total_value = Decimal("0")
    priced_items = 0
    unpriced_items = 0

    try:
        while True:
            r = session.get(
                url,
                headers=headers,
                params=params,
                timeout=60
            )

            r.raise_for_status()
            data = r.json()

            # SteamWebAPI normally returns an array of parsed items.
            if isinstance(data, dict):
                if data.get("error"):
                    raise RuntimeError(data["error"])

                items = (
                    data.get("items")
                    or data.get("data")
                    or data.get("inventory")
                )

                if items is None:
                    raise RuntimeError(
                        f"Unexpected inventory response: {data}"
                    )
            elif isinstance(data, list):
                items = data
            else:
                raise RuntimeError(
                    f"Unexpected inventory response type: {type(data)}"
                )

            for item in items:
                # With group=1, count represents the quantity
                # of identical items. Fall back to amount or 1.
                quantity = int(
                    item.get("count")
                    or item.get("amount")
                    or 1
                )

                # Because markets=buff is set, pricereal is
                # calculated using Buff163 prices only.
                price = item.get("pricereal")

                if price is None:
                    unpriced_items += quantity
                    continue

                try:
                    price = Decimal(str(price))
                except (InvalidOperation, ValueError):
                    unpriced_items += quantity
                    continue

                if price < 0:
                    unpriced_items += quantity
                    continue

                total_value += price * quantity
                priced_items += quantity

            # SteamWebAPI uses the last_assetid response header
            # to indicate that another inventory page is available.
            last_assetid = (
                r.headers.get("last_assetid")
                or r.headers.get("Last-Assetid")
            )

            if not last_assetid:
                break

            params["start_assetid"] = last_assetid

        if priced_items == 0:
            raise RuntimeError(
                "No inventory items had usable Buff163 prices."
            )

        if unpriced_items:
            print(
                f"Warning: {unpriced_items} items had no usable "
                "Buff163 price and were excluded from the total."
            )

        print(f"Buff163-priced item quantity: {priced_items}")
        print(f"Items without prices: {unpriced_items}")
        print(f"Buff163 inventory value: {total_value:.2f} {CURRENCY}")

        return f"{total_value:.2f}"

    except (requests.RequestException, ValueError, RuntimeError) as e:
        print(f"SteamWebAPI inventory error: {e}")
        return None


def get_cs2_hours():
    url = (
        "https://api.steampowered.com/IPlayerService/"
        "GetOwnedGames/v0001/"
    )

    params = {
        "steamid": STEAM64_ID,
        "key": STEAM_API_KEY,
        "format": "json",
        "appids_filter": 730
    }

    try:
        r = session.get(url, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()

        games = data.get("response", {}).get("games", [])

        for game in games:
            if game.get("appid") == 730:
                return str(game.get("playtime_forever", 0) // 60)

        return "0"

    except requests.RequestException as e:
        print(f"Steam API error: {e}")
        return None


# ---------------- DISCORD UPDATE ---------------- #

def send_discord_update(
    premier,
    wingman,
    player_name,
    inventory_value,
    cs2_hours
):
    wingman_rank = WINGMAN_RANKS.get(
        wingman,
        str(wingman)
    )

    payload = {
        "data": {
            "dynamic": [
                {
                    "type": 1,
                    "name": "name",
                    "value": str(player_name or "Unknown")
                },
                {
                    "type": 1,
                    "name": "hours",
                    "value": str(cs2_hours)
                },
                {
                    "type": 1,
                    "name": "value",
                    "value": f"${inventory_value}"
                },
                {
                    "type": 1,
                    "name": "premier",
                    "value": str(premier or "Unranked")
                },
                {
                    "type": 1,
                    "name": "wingman",
                    "value": wingman_rank
                }
            ]
        }
    }

    url = (
        f"https://discord.com/api/v9/applications/"
        f"{DISCORD_APPLICATION_ID}/users/{DISCORD_USER_ID}"
        "/identities/0/profile"
    )

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bot {DISCORD_BOT_TOKEN}"
    }

    try:
        r = session.patch(
            url,
            headers=headers,
            json=payload,
            timeout=30
        )

        r.raise_for_status()
        print(f"Discord update successful: {r.status_code}")
        return True

    except requests.RequestException as e:
        print(f"Discord update failed: {e}")

        if getattr(e, "response", None) is not None:
            print(e.response.text)

        return False


# ---------------- MAIN LOGIC ---------------- #

def check_and_update():
    print("Running update check...")

    last_state = load_state()

    data = get_leetify_data()

    if not data:
        print("Failed to get Leetify data.")
        return

    # Do not update Discord with a fake zero if pricing fails.
    inventory_value = get_buff163_value()

    if inventory_value is None:
        print("Could not retrieve Buff163 inventory value.")
        print("Skipping Discord update.")
        return

    cs2_hours = get_cs2_hours()

    if cs2_hours is None:
        print("Could not retrieve CS2 playtime.")
        print("Skipping Discord update.")
        return

    premier = data.get("ranks", {}).get("premier")
    wingman = data.get("ranks", {}).get("wingman")
    player_name = data.get("name")

    print(
        f"Current: {premier}, {wingman}, {player_name}, "
        f"${inventory_value}, {cs2_hours} hours"
    )

    print(f"Last: {last_state}")

    new_state = {
        "premier": premier,
        "wingman": wingman,
        "name": player_name,
        "value": inventory_value,
        "hours": cs2_hours
    }

    if new_state == last_state:
        print("No changes detected.")
        return

    print("Change detected, updating Discord...")

    success = send_discord_update(
        premier,
        wingman,
        player_name,
        inventory_value,
        cs2_hours
    )

    # Only save state after Discord confirms the update.
    if success:
        save_state(new_state)
        print("State saved successfully.")


if __name__ == "__main__":
    check_and_update()
