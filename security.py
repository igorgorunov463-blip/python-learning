import base64
import hashlib
import hmac
import os
import secrets
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

# Секретный ключ (на Render нужно добавить в Environment Variables!)
SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY не задан! Добавьте его в Environment Variables на Render.")
SESSION_COOKIE = "session_id"
SESSION_TTL = 8 * 60 * 60  # 8 часов

def hash_password(password: str) -> str:
    """Хеширует пароль с помощью scrypt (безопасно)."""
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"

def verify_password(password: str, stored_hash: str) -> bool:
    """Проверяет пароль. Поддерживает старый SHA-256 и новый scrypt."""
    # Обратная совместимость со старыми паролями
    if not stored_hash.startswith("scrypt$"):
        old_hash = hashlib.sha256(password.encode()).hexdigest()
        return hmac.compare_digest(old_hash, stored_hash)
    
    try:
        _, salt_b64, key_b64 = stored_hash.split("$")
        salt = base64.b64decode(salt_b64)
        expected_key = base64.b64decode(key_b64)
        actual_key = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual_key, expected_key)
    except Exception:
        return False

def needs_rehash(stored_hash: str) -> bool:
    """Если пароль старый (SHA-256), его нужно перехешировать."""
    return not stored_hash.startswith("scrypt$")

# --- ПОДПИСАННЫЕ СЕССИИ ---
serializer = URLSafeTimedSerializer(SECRET_KEY)

def make_session(user_id: int) -> str:
    return serializer.dumps({"user_id": user_id})

def read_session(cookie_value: str) -> int | None:
    if not cookie_value:
        return None
    try:
        data = serializer.loads(cookie_value, max_age=SESSION_TTL)
        return data.get("user_id")
    except (BadSignature, SignatureExpired):
        return None

# --- ОГРАНИЧЕНИЕ ПОПЫТОК ВХОДА ---
class RateLimiter:
    def __init__(self, limit: int = 5, window: int = 300):
        self.limit = limit
        self.window = window
        self.attempts = {}

    def is_blocked(self, key: str) -> bool:
        import time
        now = time.time()
        if key not in self.attempts:
            return False
        # Очищаем старые попытки
        self.attempts[key] = [t for t in self.attempts[key] if now - t < self.window]
        return len(self.attempts[key]) >= self.limit

    def add_attempt(self, key: str):
        import time
        if key not in self.attempts:
            self.attempts[key] = []
        self.attempts[key].append(time.time())

    def reset(self, key: str):
        if key in self.attempts:
            del self.attempts[key]

login_limiter = RateLimiter(limit=5, window=300)