import hmac
import time
from urllib.parse import urlparse

MAX_BYTES = 8192  # 8 КБ

def clean_frame(payload):
    """Очищает кадр от лишних полей и проверяет структуру."""
    if not isinstance(payload, dict) or "landmarks" not in payload:
        return None
    landmarks = payload["landmarks"]
    if not isinstance(landmarks, list) or len(landmarks) != 33:
        return None
    
    clean = []
    for lm in landmarks:
        if not isinstance(lm, dict):
            return None
        try:
            # Округляем до 3 знаков
            clean.append({
                "x": round(float(lm["x"]), 3),
                "y": round(float(lm["y"]), 3),
                "z": round(float(lm["z"]), 3),
                "visibility": round(float(lm.get("visibility", 1)), 3)
            })
        except (KeyError, ValueError, TypeError):
            return None
    return {"landmarks": clean, "timestamp": payload.get("timestamp")}

def hint_for(landmarks):
    """Считает подсказки на сервере."""
    hints = []
    if not landmarks or len(landmarks) < 33:
        return ["Ученика плохо видно: плечи или руки вне кадра"]
    
    try:
        r_sho, r_wri = landmarks[12], landmarks[16]
        l_sho, l_wri = landmarks[11], landmarks[15]
        
        if r_wri["y"] >= r_sho["y"] and l_wri["y"] >= l_sho["y"]:
            hints.append("Ученик: руки ниже плеч")
    except (KeyError, IndexError):
        pass
    return hints

class HintTracker:
    def __init__(self, delay=1.5):
        self.delay = delay
        self.timers = {}

    def update(self, room_id, hints):
        now = time.time()
        if not hints:
            self.timers.pop(room_id, None)
            return []
        
        hint = hints[0]
        if room_id not in self.timers or self.timers[room_id]["hint"] != hint:
            self.timers[room_id] = {"hint": hint, "start": now}
            return []
        
        if now - self.timers[room_id]["start"] >= self.delay:
            return [hint]
        return []

    def clear(self, room_id):
        self.timers.pop(room_id, None)

class MsgBudget:
    def __init__(self, limit=40, window=1.0):
        self.limit = limit
        self.window = window
        self.history = []

    def allow(self):
        now = time.time()
        self.history = [t for t in self.history if now - t < self.window]
        if len(self.history) >= self.limit:
            return False
        self.history.append(now)
        return True

class RoomHub:
    def __init__(self):
        self.rooms = {}  # { room_id: { "instructor": ws, "student": ws } }

    async def join(self, room_id, role, websocket):
        if room_id not in self.rooms:
            self.rooms[room_id] = {}
        self.rooms[room_id][role] = websocket

    def leave(self, room_id, role, websocket):
        if room_id in self.rooms and self.rooms[room_id].get(role) == websocket:
            del self.rooms[room_id][role]
            if not self.rooms[room_id]:
                del self.rooms[room_id]
            return True
        return False

    async def to_instructor(self, room_id, message):
        ws = self.rooms.get(room_id, {}).get("instructor")
        if ws:
            try:
                await ws.send_text(message)
            except:
                pass

def same_token(a, b):
    return hmac.compare_digest(a or "", b or "")

def origin_ok(origin, host, allowed_origins):
    if not origin:
        return True  # Некоторые клиенты не передают Origin
    parsed = urlparse(origin)
    if parsed.netloc == host:
        return True
    return origin in allowed_origins