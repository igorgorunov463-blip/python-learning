import hashlib

def hash_password(password):
    # Кодируем строку в байты и хешируем алгоритмом SHA-256
    return hashlib.sha256(password.encode()).hexdigest()

# Тестируем
password1 = "my_secret_password"
password2 = "my_secret_password"

print(f"Пароль: {password1}")
print(f"Хеш:   {hash_password(password1)}")

print("\nПроверка совпадения:")
if hash_password(password1) == hash_password(password2):
    print("✅ Пароли совпадают (значит, при входе мы сможем это проверить).")
else:
    print("❌ Пароли разные.")