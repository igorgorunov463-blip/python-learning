import sqlite3

conn = sqlite3.connect("startup.db")
conn.execute("""
    CREATE TABLE IF NOT EXISTS price_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        url TEXT NOT NULL,
        price REAL NOT NULL,
        date TEXT NOT NULL
    )
""")
conn.commit()
conn.close()

print("Таблица price_history создана (или уже существовала).")