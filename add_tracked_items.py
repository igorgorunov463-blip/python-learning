import sqlite3

conn = sqlite3.connect("startup.db")
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS tracked_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    FOREIGN KEY (user_id) REFERENCES users (id)
)
""")
conn.commit()
conn.close()
print("Таблица tracked_items создана!")