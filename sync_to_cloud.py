"""
Sync local database to Railway.
Usage: python sync_to_cloud.py https://YOUR-RAILWAY-URL your-secret
"""
import sys
import json
import requests

def main():
    if len(sys.argv) < 2:
        print("Usage: python sync_to_cloud.py https://YOUR-RAILWAY-URL [secret]")
        sys.exit(1)

    railway_url = sys.argv[1].rstrip("/")
    secret = sys.argv[2] if len(sys.argv) > 2 else ""

    # Read data from local app
    print("Reading local data...")
    resp = requests.get("http://127.0.0.1:5000/api/players")
    resp.raise_for_status()
    players = resp.json()

    # Also grab batters, pitchers, prospects to get the full set
    all_players = {p["name"]: p for p in players}
    for endpoint in ["?type=batter", "?type=pitcher", "?prospects=1"]:
        r = requests.get(f"http://127.0.0.1:5000/api/players{endpoint}")
        for p in r.json():
            all_players[p["name"]] = p
    data = list(all_players.values())

    print(f"Sending {len(data)} players to {railway_url}...")
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Import-Secret"] = secret

    # Send in chunks of 300 to avoid timeouts
    chunk_size = 300
    total_sent = 0
    for i in range(0, len(data), chunk_size):
        chunk = data[i:i + chunk_size]
        endpoint = "/api/import" if i == 0 else "/api/import?append=1"
        resp = requests.post(f"{railway_url}{endpoint}", json=chunk, headers=headers, timeout=120)
        resp.raise_for_status()
        total_sent += len(chunk)
        print(f"  Sent {total_sent}/{len(data)} players...")

    print(f"Done! {total_sent} players synced to Railway.")

if __name__ == "__main__":
    main()
