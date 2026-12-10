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
import re
import ipaddress
import socket
import time
from urllib.parse import urlparse

from security import (
    SESSION_COOKIE, SESSION_TTL, login_limiter, hash_password, verify_password,
    needs_rehash, make_session, read_session
)

app = FastAPI(title="Avatar Mode Startup")

templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# --- БАЗА ДАННЫХ POSTGRESQL ---
DATABASE_URL = os.getenv("DATABASE_URL")

def get_db_connection():
    if not DATABASE_URL:
        raise Exception("DATABASE_URL не задан")
    url = DATABASE_URL.replace("postgres://", "postgresql://", 1) if DATABASE_URL.startswith("postgres://") else DATABASE_URL
    conn = psycopg2.connect(url)
    return conn

def init_db():
    if not DATABASE_URL:
        print("DATABASE_URL не задан")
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
        user_id INTEGER NOT NULL,
        date TEXT NOT NULL,
        rep_count INTEGER NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS rooms (
        id TEXT PRIMARY KEY,
        instructor_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    conn.commit()
    conn.close()

try:
    init_db()
except Exception as e:
    print(f"Ошибка БД: {e}")

# --- ВСПОМОГАТЕЛЬНЫЕ ---
def current_user(request: Request):
    return read_session(request.cookies.get(SESSION_COOKIE))

# --- ГЛАВНАЯ ---
@app.get("/", response_class=HTMLResponse)
def read_root(request: Request):
    return templates.TemplateResponse(request=request, name="landing.html")

# --- РЕГИСТРАЦИЯ ---
@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")

class UserCreate(BaseModel):
    name: str
    email: str
    password: str

@app.post("/users")
def create_user(user: UserCreate):
    name, email = user.name.strip(), user.email.strip().lower()
    if not (1 < len(name) <= 100):
        return JSONResponse({"error": "Имя до 100 символов"}, status_code=400)
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) or len(email) > 254:
        return JSONResponse({"error": "Некорректный email"}, status_code=400)
    if not (8 <= len(user.password) <= 128):
        return JSONResponse({"error": "Пароль от 8 до 128 символов"}, status_code=400)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO users (name, email, role, password_hash) VALUES (%s, %s, 'user', %s)", 
            (name, email, hash_password(user.password))
        )
        conn.commit()
        return {"message": f"Пользователь {name} создан!"}
    except psycopg2.IntegrityError:
        conn.rollback()
        return JSONResponse({"error": "Этот email уже занят"}, status_code=409)
    finally:
        conn.close()

# --- ВХОД / ВЫХОД ---
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html")

class UserLogin(BaseModel):
    email: str
    password: str

@app.post("/login")
def login_user(user: UserLogin, request: Request, response: Response):
    email = user.email.strip().lower()
    client_ip = request.client.host if request.client else "?"
    key = f"{client_ip}|{email}"
    
    if login_limiter.is_blocked(key):
        return JSONResponse({"error": "Слишком много попыток. Ждите 5 минут."}, status_code=429)
    
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
    db_user = cursor.fetchone()
    
    if db_user and verify_password(user.password, db_user["password_hash"]):
        if needs_rehash(db_user["password_hash"]):
            cursor.execute("UPDATE users SET password_hash = %s WHERE id = %s", 
                           (hash_password(user.password), db_user["id"]))
            conn.commit()
        conn.close()
        
        login_limiter.reset(key)
        response.set_cookie(
            key=SESSION_COOKIE, value=make_session(db_user["id"]), max_age=SESSION_TTL,
            httponly=True, samesite="lax", secure=True
        )
        response.delete_cookie("user_id")
        return {"message": f"Добро пожаловать, {db_user['name']}!"}
    
    conn.close()
    login_limiter.add_attempt(key)
    return JSONResponse({"error": "Неверный email или пароль"}, status_code=401)

@app.get("/logout")
def logout():
    response = RedirectResponse(url="/login")
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie("user_id")
    return response

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request):
    if not current_user(request):
        return RedirectResponse(url="/login")
    return templates.TemplateResponse(request=request, name="dashboard.html")

# --- ПАРСЕР ---
def is_public_http_url(url: str) -> bool:
    try:
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        port = parts.port or (443 if parts.scheme == "https" else 80)
        for info in socket.getaddrinfo(parts.hostname, port):
            ip = ipaddress.ip_address(info[4][0])
            if (ip.is_private or ip.is_loopback or ip.is_link_local or 
                ip.is_reserved or ip.is_multicast or ip.is_unspecified):
                return False
            return True
    except Exception:
        return False
    return False

@app.get("/parser", response_class=HTMLResponse)
def parser_page(request: Request):
    if not current_user(request):
        return RedirectResponse(url="/login")
    return templates.TemplateResponse(request=request, name="parser.html")

class ParseRequest(BaseModel):
    url: str

@app.post("/parse")
def parse_url(req: ParseRequest, request: Request):
    if not current_user(request):
        return JSONResponse({"error": "Не авторизован"}, status_code=401)
    if not is_public_http_url(req.url):
        return JSONResponse({"error": "Недопустимый адрес"}, status_code=400)
    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        response = requests.get(req.url, headers=headers, timeout=10, allow_redirects=False)
        response.encoding = 'utf-8'
        soup = BeautifulSoup(response.text, "html.parser")
        
        price_element = soup.find("p", class_="price_color")
        title_element = soup.find("h1")
        title = title_element.get_text(strip=True) if title_element else "Книга"
        
        if price_element:
            clean_price = "".join(c for c in price_element.get_text() if c.isdigit() or c == ".")
            return {"title": title, "price": clean_price, "advice": "Отличная книга!"}
        return JSONResponse({"error": "Не удалось найти цену"}, status_code=400)
    except Exception:
        return JSONResponse({"error": "Не удалось загрузить страницу"}, status_code=500)

@app.get("/my-items", response_class=HTMLResponse)
def my_items_page(request: Request):
    if not current_user(request):
        return RedirectResponse(url="/login")
    return templates.TemplateResponse(request=request, name="my_items.html", context={"items": []})

# --- КОМНАТЫ ---
@app.post("/create_room")
def create_room(request: Request):
    user_id = current_user(request)
    if not user_id:
        return JSONResponse({"error": "Не авторизован"}, status_code=401)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # УДАЛЯЕМ СТАРЫЕ КОМНАТЫ (СТАРШЕ 12 ЧАСОВ)
    cursor.execute("DELETE FROM rooms WHERE created_at < NOW() - INTERVAL '12 hours'")
    conn.commit()
    
    room_id = "room_" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
    cursor.execute("INSERT INTO rooms (id, instructor_id) VALUES (%s, %s)", (room_id, user_id))
    conn.commit()
    conn.close()
    
    return {"room_id": room_id, "link": f"/join/{room_id}"}

@app.get("/join/{room_id}", response_class=HTMLResponse)
def join_room(request: Request, room_id: str):
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM rooms WHERE id = %s", (room_id,))
    room = cursor.fetchone()
    conn.close()

    if not room:
        return HTMLResponse(content="<h1>Комната не найдена.</h1>", status_code=404)
        
    return templates.TemplateResponse(request=request, name="student_join.html", context={"room_id": room_id})

# --- WEBSOCKET С ГИСТЕРЕЗИСОМ ---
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
            if websocket in self.active_connections[room_id]:
                self.active_connections[room_id].remove(websocket)
            if not self.active_connections[room_id]:
                del self.active_connections[room_id]

    async def broadcast(self, message: str, room_id: str, sender: WebSocket):
        if room_id in self.active_connections:
            for connection in self.active_connections[room_id]:
                if connection != sender:
                    try:
                        await connection.send_text(message)
                    except:
                        pass

manager = ConnectionManager()

# --- ГИСТЕРЕЗИС ПОДСКАЗОК ---
hint_timers = {} 

@app.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: str):
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM rooms WHERE id = %s", (room_id,))
    room = cursor.fetchone()
    conn.close()

    if not room:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket, room_id)
    try:
        while True:
            data = await websocket.receive_text()
            
            if len(data) > 4096:
                continue

            try:
                payload = json.loads(data)
            except json.JSONDecodeError:
                continue

            if "landmarks" in payload:
                landmarks = payload["landmarks"]
                hints = []
                now = time.time()
                
                if not isinstance(landmarks, list) or len(landmarks) != 33:
                    continue

                try:
                    r_sho, r_wri = landmarks[12], landmarks[16]
                    l_sho, l_wri = landmarks[11], landmarks[15]
                    
                    current_hint = ""
                    if r_wri["y"] >= r_sho["y"] and l_wri["y"] >= l_sho["y"]:
                        current_hint = "Ученик: руки ниже плеч"
                    
                    # ЛОГИКА ГИСТЕРЕЗИСА (1.5 секунды)
                    if current_hint:
                        if room_id not in hint_timers or hint_timers[room_id]["hint"] != current_hint:
                            hint_timers[room_id] = {"hint": current_hint, "start_time": now}
                        elif now - hint_timers[room_id]["start_time"] > 1.5:
                            hints.append(current_hint)
                    else:
                        if room_id in hint_timers:
                            del hint_timers[room_id]
                            
                except (KeyError, TypeError, IndexError):
                    continue

                payload["hints"] = hints
                data_to_send = json.dumps(payload)
            else:
                continue

            await manager.broadcast(data_to_send, room_id, websocket)
            
    except WebSocketDisconnect:
        manager.disconnect(websocket, room_id)

# --- СОХРАНЕНИЕ РЕЗУЛЬТАТОВ ---
@app.post("/save_result")
def save_result(request: Request, rep_count: int = 0):
    user_id = current_user(request)
    if not user_id:
        return JSONResponse({"error": "Не авторизован"}, status_code=401)
    
    if rep_count <= 0:
        return {"message": "Нет повторений для сохранения"}

    conn = get_db_connection()
    cursor = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("INSERT INTO exercise_results (user_id, date, rep_count) VALUES (%s, %s, %s)", (user_id, now, rep_count))
    conn.commit()
    conn.close()
    return {"message": f"Сохранено {rep_count} повторений!"}

@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request):
    user_id = current_user(request)
    if not user_id:
        return RedirectResponse(url="/login")
    
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute("SELECT * FROM exercise_results WHERE user_id = %s ORDER BY date DESC", (user_id,))
    results = cursor.fetchall()
    conn.close()
    return templates.TemplateResponse(request=request, name="history.html", context={"results": results})