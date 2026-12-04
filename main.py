from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import sqlite3
import hashlib
import requests
from bs4 import BeautifulSoup
from datetime import datetime
import random
import string

app = FastAPI(title="Avatar Mode Startup")

templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# --- БАЗА ДАННЫХ ---
def get_db_connection():
    conn = sqlite3.connect("startup.db")
    conn.row_factory = sqlite3.Row
    return conn

# --- АВТОМАТИЧЕСКОЕ СОЗДАНИЕ ТАБЛИЦ НА СЕРВЕРЕ ---
def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    # Таблица пользователей
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        role TEXT DEFAULT 'user',
        password_hash TEXT
    )
    """)
    # Таблица товаров (для парсера)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tracked_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        url TEXT NOT NULL,
        title TEXT
    )
    """)
    # Таблица результатов занятий
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS exercise_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL,
        rep_count INTEGER NOT NULL
    )
    """)
    conn.commit()
    conn.close()

# Вызываем создание таблиц при старте
init_db()

def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

# --- ГЛАВНАЯ ---
@app.get("/", response_class=HTMLResponse)
def read_root(request: Request):
    return templates.TemplateResponse(request=request, name="landing.html")

# --- РЕГИСТРАЦИЯ И ВХОД ---
@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")

class UserCreate(BaseModel):
    name: str
    email: str
    password: str
    role: str = "user"

@app.post("/users")
def create_user(user: UserCreate):
    conn = get_db_connection()
    cursor = conn.cursor()
    password_hash = hash_password(user.password)
    try:
        cursor.execute(
            "INSERT INTO users (name, email, role, password_hash) VALUES (?, ?, ?, ?)", 
            (user.name, user.email, user.role, password_hash)
        )
        conn.commit()
        return {"message": f"Пользователь {user.name} успешно создан!"}
    except sqlite3.IntegrityError:
        return {"error": "Этот email уже занят"}
    finally:
        conn.close()

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html")

class UserLogin(BaseModel):
    email: str
    password: str

@app.post("/login")
def login_user(user: UserLogin, response: Response):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE email = ?", (user.email,))
    db_user = cursor.fetchone()
    conn.close()

    if db_user:
        input_hash = hash_password(user.password)
        if input_hash == db_user["password_hash"]:
            response.set_cookie(key="user_id", value=str(db_user["id"]), max_age=3600)
            return {"message": f"Добро пожаловать, {db_user['name']}!"}
    
    return JSONResponse(content={"error": "Неверный email или пароль"}, status_code=401)

@app.get("/logout")
def logout():
    response = RedirectResponse(url="/login")
    response.delete_cookie("user_id")
    return response

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request):
    user_id = request.cookies.get("user_id")
    if not user_id:
        return RedirectResponse(url="/login")
    return templates.TemplateResponse(request=request, name="dashboard.html")

# --- ПАРСЕР (ОСТАВЛЯЕМ ДЛЯ ИСТОРИИ) ---
@app.get("/parser", response_class=HTMLResponse)
def parser_page(request: Request):
    if not request.cookies.get("user_id"):
        return RedirectResponse(url="/login")
    return templates.TemplateResponse(request=request, name="parser.html")

class ParseRequest(BaseModel):
    url: str

@app.post("/parse")
def parse_url(req: ParseRequest):
    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        response = requests.get(req.url, headers=headers, timeout=10)
        response.encoding = 'utf-8'
        soup = BeautifulSoup(response.text, "html.parser")
        
        price_element = soup.find("p", class_="price_color")
        title_element = soup.find("h1")
        title = title_element.get_text(strip=True) if title_element else "Неизвестная книга"
        
        if price_element:
            clean_price = "".join(c for c in price_element.get_text() if c.isdigit() or c == ".")
            advice = "Отличная книга!"
            return {"title": title, "price": clean_price, "advice": advice}
        else:
            return JSONResponse(content={"error": "Не удалось найти цену"}, status_code=400)
    except Exception as e:
        return JSONResponse(content={"error": str(e)}, status_code=500)

@app.get("/my-items", response_class=HTMLResponse)
def my_items_page(request: Request):
    user_id = request.cookies.get("user_id")
    if not user_id:
        return RedirectResponse(url="/login")
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tracked_items WHERE user_id = ?", (user_id,))
    items = cursor.fetchall()
    conn.close()
    return templates.TemplateResponse(request=request, name="my_items.html", context={"items": items})

# --- СИСТЕМА КОМНАТ (БЕЗ РЕГИСТРАЦИИ УЧЕНИКА) ---
active_rooms = {} 

@app.post("/create_room")
def create_room(request: Request):
    user_id = request.cookies.get("user_id")
    if not user_id:
        return JSONResponse(content={"error": "Не авторизован"}, status_code=401)
    
    room_id = "room_" + "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    active_rooms[room_id] = {"instructor_id": user_id, "created_at": datetime.now()}
    
    return {"room_id": room_id, "link": f"/join/{room_id}"}

@app.get("/join/{room_id}", response_class=HTMLResponse)
def join_room(request: Request, room_id: str):
    if room_id not in active_rooms:
        return HTMLResponse(content="<h1>Комната не найдена или занятие уже закончилось.</h1><a href='/'>На главную</a>", status_code=404)
    return templates.TemplateResponse(request=request, name="student_join.html", context={"room_id": room_id})

# --- AVATAR MODE (ПЕРЕДАЧА СКЕЛЕТА И ПОДСКАЗКИ) ---
latest_skeleton = {"data": None}
exercise_state = {"right_arm_up": False, "rep_count": 0, "last_move_time": datetime.now()}

class SkeletonData(BaseModel):
    room_id: str
    landmarks: list

@app.post("/update_skeleton")
def update_skeleton(data: SkeletonData):
    global active_rooms
    room_id = data.room_id
    
    # Создаем комнату, если ее нет
    if room_id not in active_rooms:
        active_rooms[room_id] = {}
        
    active_rooms[room_id]["data"] = data.landmarks
    active_rooms[room_id]["last_move_time"] = datetime.now()
    
    landmarks = data.landmarks
    hints = []
    
    if len(landmarks) > 16:
        right_shoulder = landmarks[12]
        right_wrist = landmarks[16]
        left_shoulder = landmarks[11]
        left_wrist = landmarks[15]
        
        is_right_up = right_wrist["y"] < right_shoulder["y"]
        is_left_up = left_wrist["y"] < left_shoulder["y"]
        
        # Подсказка: руки опущены
        if not is_right_up and not is_left_up:
            hints.append("Поднимите руки выше плеч")
            
        # Счетчик повторений
        if is_right_up and not active_rooms[room_id].get("right_arm_up", False):
            active_rooms[room_id]["right_arm_up"] = True
            active_rooms[room_id]["rep_count"] = active_rooms[room_id].get("rep_count", 0) + 1
        elif not is_right_up and active_rooms[room_id].get("right_arm_up", False):
            active_rooms[room_id]["right_arm_up"] = False

    active_rooms[room_id]["hints"] = hints
    return {"status": "ok"}

@app.get("/get_skeleton/{room_id}")
def get_skeleton(room_id: str):
    if room_id in active_rooms:
        room = active_rooms[room_id]
        return {
            "data": room.get("data"),
            "rep_count": room.get("rep_count", 0),
            "hints": room.get("hints", []),
            "arm_up": room.get("right_arm_up", False)
        }
    return {"data": None, "rep_count": 0, "hints": [], "arm_up": False}

@app.post("/save_result")
def save_result():
    global exercise_state
    if exercise_state["rep_count"] > 0:
        conn = get_db_connection()
        cursor = conn.cursor()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("INSERT INTO exercise_results (date, rep_count) VALUES (?, ?)", (now, exercise_state["rep_count"]))
        conn.commit()
        conn.close()
        
        saved = exercise_state["rep_count"]
        exercise_state["rep_count"] = 0
        exercise_state["right_arm_up"] = False
        return {"message": f"Сохранено {saved} повторений!"}
    return {"message": "Нет повторений для сохранения"}

@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM exercise_results ORDER BY date DESC")
    results = cursor.fetchall()
    conn.close()
    return templates.TemplateResponse(request=request, name="history.html", context={"results": results})
from fastapi import WebSocket, WebSocketDisconnect
import asyncio

# --- WEBSOCKET ДЛЯ ПЕРЕДАЧИ ДАННЫХ В РЕАЛЬНОМ ВРЕМЕНИ ---
class ConnectionManager:
    def __init__(self):
        # Храним подключения по комнатам: {"room_1234": [ws1, ws2]}
        self.active_connections: dict[str, list[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, room_id: str):
        await websocket.accept()
        if room_id not in self.active_connections:
            self.active_connections[room_id] = []
        self.active_connections[room_id].append(websocket)

    def disconnect(self, websocket: WebSocket, room_id: str):
        if room_id in self.active_connections:
            self.active_connections[room_id].remove(websocket)
            if not self.active_connections[room_id]:
                del self.active_connections[room_id]

    async def broadcast(self, message: str, room_id: str):
        if room_id in self.active_connections:
            for connection in self.active_connections[room_id]:
                try:
                    await connection.send_text(message)
                except:
                    pass

manager = ConnectionManager()

@app.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: str):
    await manager.connect(websocket, room_id)
    try:
        while True:
            # Ждем данные от ученика (или инструктора)
            data = await websocket.receive_text()
            
            # Если это данные скелета, обрабатываем и пересылаем всем в комнате
            # (В реальном проекте здесь была бы проверка ролей)
            await manager.broadcast(data, room_id)
            
    except WebSocketDisconnect:
        manager.disconnect(websocket, room_id)