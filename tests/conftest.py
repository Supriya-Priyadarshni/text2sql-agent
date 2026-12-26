import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CHINOOK = Path(__file__).resolve().parent.parent / "data" / "Chinook.sqlite"


@pytest.fixture()
def db(tmp_path):
    """A tiny multi-table DB with foreign keys, so tests never need the real download."""
    p = tmp_path / "mini.sqlite"
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE Artist(ArtistId INTEGER PRIMARY KEY, Name TEXT NOT NULL);
        CREATE TABLE Album(AlbumId INTEGER PRIMARY KEY, Title TEXT NOT NULL,
            ArtistId INTEGER NOT NULL REFERENCES Artist(ArtistId));
        CREATE TABLE Sale(SaleId INTEGER PRIMARY KEY, AlbumId INTEGER REFERENCES Album, SaleDate TEXT, Amount REAL);
        INSERT INTO Artist VALUES (1,'AC/DC'),(2,'Accept'),(3,'Aerosmith');
        INSERT INTO Album VALUES (1,'Back in Black',1),(2,'Highway to Hell',1),(3,'Restless',2),(4,'Pump',3);
        INSERT INTO Sale VALUES (1,1,'2023-01-05',10.0),(2,1,'2023-02-07',12.5),(3,2,'2023-02-20',8.0),
                                (4,3,'2023-03-02',9.99),(5,4,'2023-03-15',20.0);
    """)
    c.commit()
    c.close()
    return p


@pytest.fixture()
def chinook():
    if not CHINOOK.exists():
        pytest.skip("run scripts/get_chinook.py first")
    return CHINOOK
