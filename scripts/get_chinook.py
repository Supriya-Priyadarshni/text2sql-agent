"""Download the Chinook sample database (SQLite) into data/. Works on Windows, macOS and Linux."""
import ssl
import sys
import urllib.request
from pathlib import Path

URL = "https://raw.githubusercontent.com/lerocha/chinook-database/master/ChinookDatabase/DataSources/Chinook_Sqlite.sqlite"
dest = Path(__file__).resolve().parent.parent / "data" / "Chinook.sqlite"
dest.parent.mkdir(exist_ok=True)
if dest.exists() and dest.stat().st_size > 100_000:
    print(f"Already present: {dest}")
    sys.exit(0)

# python.org builds on macOS ship without root certificates; certifi (installed with
# streamlit/requests) fixes that. Fall back to the system defaults if it is missing.
try:
    import certifi
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cafile=certifi.where())
except ImportError:
    ctx = ssl.create_default_context()

print(f"Downloading {URL}")
try:
    with urllib.request.urlopen(URL, context=ctx, timeout=60) as resp:
        data = resp.read()
except Exception as e:  # noqa: BLE001
    sys.exit(f"Download failed: {e}\nManual option: download the file from the URL above and save it as {dest}")
if len(data) < 100_000 or not data.startswith(b"SQLite format 3"):
    sys.exit("Downloaded file is not a SQLite database; check the URL / network.")
dest.write_bytes(data)
print(f"Saved {dest} ({dest.stat().st_size:,} bytes)")
