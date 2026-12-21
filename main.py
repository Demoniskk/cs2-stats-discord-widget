import requests
import json
import os
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation

STATE_FILE = "state.json"

DISCORD_APPLICATION_ID = os.getenv("DISCORD_APPLICATION_ID")
DISCORD_USER_ID = os.getenv("DISCORD_USER_ID")
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN")

LEETIFY_KEY = os.getenv("LEETIFY_KEY")
STEAM_API_KEY = os.getenv("STEAM_API_KEY")
STEAMWEBAPI_KEY = os.getenv("STEAMWEBAPI_KEY")
STEAM64_ID = os.getenv("STEAM64_ID")

BUFF_CACHE_DAYS = 5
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
        "hours": None,
        "value_updated_at": None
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


# ---------------- LEETIFY API ---------------- #

def get_leetify_data():
    url = (
        "https://api-public.cs-prod.leetify.com/v3/profile"
        f"?steam64_id={STEAM64_ID}"
    )

    headers = {
        "_leetify_key": LEETIFY_KEY
    }

    try:
        r = session.get(url, headers=headers, timeout=30)
        r.raise_for_status()
        return r.json()

    except requests.RequestException as e:
        print(f"Leetify API error: {e}")
        return None


# ---------------- BUFF163 PRICING ---------------- #

def fetch_buff163_value():
    """
    Fetches CS2 inventory pricing from SteamWebAPI.
    markets=buff requests Buff163 pricing.
    """

    if not STEAMWEBAPI_KEY:
        print("Missing STEAMWEBAPI_KEY.")
        return None

    url = "https://www.steamwebapi.com/steam/api/inventory"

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
                        f"Unexpected API response: {data}"
                    )

            elif isinstance(data, list):
                items = data

            else:
                raise RuntimeError(
                    f"Unexpected response type: {type(data)}"
                )

            for item in items:
                quantity = int(
                    item.get("count")
                    or item.get("amount")
                    or 1
                )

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

            last_assetid = (
                r.headers.get("last_assetid")
                or r.headers.get("Last-Assetid")
            )

            if not last_assetid:
                break

            params["start_assetid"] = last_assetid

        if priced_items == 0:
            raise RuntimeError(
                "No items had usable Buff163 prices."
            )

        if unpriced_items:
            print(
                f"Warning: {unpriced_items} items "
                "had no Buff163 price."
            )

        print(f"Priced item quantity: {priced_items}")
        print(f"Unpriced item quantity: {unpriced_items}")
        print(f"New Buff163 inventory value: ${total_value:.2f}")

        return f"{total_value:.2f}"

    except (requests.RequestException, ValueError, RuntimeError) as e:
        print(f"Buff163 API error: {e}")
        return None


def get_buff163_value(state):
    """
    Returns cached inventory value unless older than 5 days.
    Updates the supplied state in memory but does not save it.
    """

    cached_value = state.get("value")
    updated_at = state.get("value_updated_at")

    if cached_value is not None and updated_at:
        try:
            last_update = datetime.fromisoformat(updated_at)

            if last_update.tzinfo is None:
                last_update = last_update.replace(
                    tzinfo=timezone.utc
                )

            age = datetime.now(timezone.utc) - last_update

            if age < timedelta(days=BUFF_CACHE_DAYS):
                remaining = timedelta(days=BUFF_CACHE_DAYS) - age

                print(f"Using cached inventory value: ${cached_value}")
                print(f"Next price refresh in: {remaining}")

                return cached_value

        except (ValueError, TypeError):
            print("Invalid price cache. Refreshing.")

    print("Price cache expired. Fetching Buff163 prices...")

    new_value = fetch_buff163_value()

    if new_value is not None:
        state["value"] = new_value
        state["value_updated_at"] = (
            datetime.now(timezone.utc).isoformat()
        )

        print(f"Buff163 value refreshed: ${new_value}")
        return new_value

    if cached_value is not None:
        print("Price request failed. Using previous cached value.")
        return cached_value

    print("No cached inventory value available.")
    return None


# ---------------- STEAM PLAYTIME ---------------- #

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
                return str(
                    game.get("playtime_forever", 0) // 60
                )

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
    print("Running CS2 tracker...")
    print("--------------------------------")

    # Keep the original state untouched for comparison.
    last_state = load_state()

    # Work on a separate copy so cache refreshes do not
    # overwrite the previous saved state.
    working_state = last_state.copy()

    # Get Leetify data.
    data = get_leetify_data()

    if not data:
        print("Failed to retrieve Leetify data.")
        return

    # Get cached Buff163 value or refresh if expired.
    inventory_value = get_buff163_value(working_state)

    if inventory_value is None:
        print("No inventory value available. Skipping update.")
        return

    # Get Steam playtime.
    cs2_hours = get_cs2_hours()

    if cs2_hours is None:
        print("Failed to retrieve CS2 hours. Skipping update.")
        return

    # Extract profile data.
    premier = data.get("ranks", {}).get("premier")
    wingman = data.get("ranks", {}).get("wingman")
    player_name = data.get("name")

    print("--------------------------------")
    print("CURRENT PROFILE")
    print(f"Name: {player_name}")
    print(f"Premier: {premier}")
    print(f"Wingman: {wingman}")
    print(f"Inventory: ${inventory_value}")
    print(f"CS2 Hours: {cs2_hours}")
    print("--------------------------------")

    new_state = {
        "premier": premier,
        "wingman": wingman,
        "name": player_name,
        "value": inventory_value,
        "hours": cs2_hours,
        "value_updated_at": working_state.get("value_updated_at")
    }

    # Check whether visible profile values changed.
    visible_keys = [
        "premier",
        "wingman",
        "name",
        "value",
        "hours"
    ]

    changed = any(
        new_state.get(key) != last_state.get(key)
        for key in visible_keys
    )

    # Also save if the Buff163 cache timestamp was refreshed.
    cache_refreshed = (
        new_state.get("value_updated_at")
        != last_state.get("value_updated_at")
    )

    # Always send the latest profile to Discord.
    # Argument order is important!
    success = send_discord_update(
        new_state["premier"],
        new_state["wingman"],
        new_state["name"],
        new_state["value"],
        new_state["hours"]
    )

    if success:
        if changed or cache_refreshed:
            save_state(new_state)

            if changed:
                print("Profile changed. State saved.")
            else:
                print("Buff163 cache refreshed. State saved.")
        else:
            print("No changes detected. State file left unchanged.")

    else:
        print("Discord update failed. State file left unchanged.")

    print("--------------------------------")
    print("Tracker finished.")


if __name__ == "__main__":
    check_and_update()
