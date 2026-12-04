import sqlite3
conn = sqlite3.connect("startup.db")
cursor = conn.cursor()
cursor.execute("""
CREATE TABLE IF NOT EXISTS exercise_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    rep_count INTEGER NOT NULL
)
""")
conn.commit()
conn.close()
print("Таблица exercise_results создана!")