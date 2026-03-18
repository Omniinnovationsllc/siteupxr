"""Seed the database with initial sites."""
from models import init_db, create_site

SITES = [
    ("Omni Innovations (www)", "https://www.omniinnovationsllc.com"),
    ("Omni Innovations", "https://omniinnovationsllc.com"),
    ("ATI", "https://ati.omniinnovationsllc.com"),
    ("Chat", "https://chat.omniinnovationsllc.com"),
    ("Clock", "https://clock.omniinnovationsllc.com"),
    ("DemoTP", "https://demotp.omniinnovationsllc.com"),
    ("DMS", "https://dms.omniinnovationsllc.com"),
    ("PA", "https://pa.omniinnovationsllc.com"),
    ("PM", "https://pm.omniinnovationsllc.com"),
    ("Portal", "https://portal.omniinnovationsllc.com"),
    ("Portfolio", "https://portfolio.omniinnovationsllc.com"),
    ("Rizz Cat Clothing", "https://rizzcatclothing.com"),
    ("Night Reel", "https://nightreel.me"),
]


def seed():
    init_db()
    for name, url in SITES:
        result = create_site(name, url)
        if result:
            print(f"  Added: {name} ({url})")
        else:
            print(f"  Exists: {name} ({url})")
    print("Seeding complete.")


if __name__ == "__main__":
    seed()
