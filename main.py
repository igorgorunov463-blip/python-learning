from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import psycopg2
from psycopg2.extras import RealDictCursor
import hashlib
import requests
from bs4 import BeautifulSoup
from datetime import datetime
import random
import string
import os
import json

app = FastAPI(title="Avatar Mode Startup")

templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# --- БАЗА ДАННЫХ POSTGRESQL ---
DATABASE_URL = os.getenv("DATABASE_URL")

def get_db_connection():
    if not DATABASE_URL:
        raise Exception("DATABASE_URL не задан")
    if DATABASE_URL.startswith("postgres://"):
        url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    else:
        url = DATABASE_URL
    conn = psycopg2.connect(url)
    return conn

def init_db():
    if not DATABASE_URL:
        print("ВНИМАНИЕ: DATABASE_URL не задан. База данных не инициализирована.")
        return
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        role TEXT DEFAULT 'user',
        password_hash TEXT
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tracked_items (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL,
        url TEXT NOT NULL,
        title TEXT
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS exercise_results (
        id SERIAL PRIMARY KEY,
        date TEXT NOT NULL,
        rep_count INTEGER NOT NULL
    )
    """)
    conn.commit()
    conn.close()

try:
    init_db()
except Exception as e:
    print(f"Ошибка инициализации БД: {e}")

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
            "INSERT INTO users (name, email, role, password_hash) VALUES (%s, %s, %s, %s)", 
            (user.name, user.email, user.role, password_hash)
        )
        conn.commit()
        return {"message": f"Пользователь {user.name} успешно создан!"}
    except psycopg2.IntegrityError:
        conn.rollback()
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
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM users WHERE email = %s", (user.email,))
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

# --- ПАРСЕР ---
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
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM tracked_items WHERE user_id = %s", (user_id,))
    items = cursor.fetchall()
    conn.close()
    return templates.TemplateResponse(request=request, name="my_items.html", context={"items": items})

# --- СИСТЕМА КОМНАТ ---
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

# --- WEBSOCKET И ПОДСКАЗКИ ---
class ConnectionManager:
    def __init__(self):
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
            data = await websocket.receive_text()
            payload = json.loads(data)
            
            # Логика подсказок прямо в WebSocket (мгновенно)
            if "landmarks" in payload:
                landmarks = payload["landmarks"]
                hints = []
                
                if len(landmarks) > 16:
                    right_shoulder = landmarks[12]
                    right_wrist = landmarks[16]
                    left_shoulder = landmarks[11]
                    left_wrist = landmarks[15]
                    
                    is_right_up = right_wrist["y"] < right_shoulder["y"]
                    is_left_up = left_wrist["y"] < left_shoulder["y"]
                    
                    if not is_right_up and not is_left_up:
                        hints.append("Поднимите руки выше плеч")
                
                payload["hints"] = hints
                data_to_send = json.dumps(payload)
            else:
                data_to_send = data

            await manager.broadcast(data_to_send, room_id)
            
    except WebSocketDisconnect:
        manager.disconnect(websocket, room_id)

# --- СОХРАНЕНИЕ И ИСТОРИЯ ---
@app.post("/save_result")
def save_result(request: Request):
    conn = get_db_connection()
    cursor = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("INSERT INTO exercise_results (date, rep_count) VALUES (%s, %s)", (now, 5))
    conn.commit()
    conn.close()
    return {"message": "Результат сохранен!"}

@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request):
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM exercise_results ORDER BY date DESC")
    results = cursor.fetchall()
    conn.close()
    return templates.TemplateResponse(request=request, name="history.html", context={"results": results})