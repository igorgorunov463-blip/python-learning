import sqlite3

conn = sqlite3.connect("startup.db")
cursor = conn.cursor()

# Добавляем колонку password_hash в таблицу users
try:
    cursor.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")
    conn.commit()
    print("✅ Колонка password_hash успешно добавлена!")
except sqlite3.OperationalError:
    print("Колонка уже существует (или другая ошибка).")

conn.close()