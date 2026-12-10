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
import os
import json
import re
import ipaddress
import socket
import time
import secrets
from urllib.parse import urlparse

from ws_guard import (
    MAX_BYTES, clean_frame, hint_for, HintTracker, MsgBudget, RoomHub,
    same_token, origin_ok, count_exercise
)
from security import (
    SESSION_COOKIE, SESSION_TTL, login_limiter, hash_password, verify_password,
    needs_rehash, make_session, read_session
)

app = FastAPI(title="Avatar Mode Startup")
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

DATABASE_URL = os.getenv("DATABASE_URL")

def get_db_connection():
    if not DATABASE_URL:
        raise Exception("DATABASE_URL не задан")
    url = DATABASE_URL.replace("postgres://", "postgresql://", 1) if DATABASE_URL.startswith("postgres://") else DATABASE_URL
    return psycopg2.connect(url)

def init_db():
    if not DATABASE_URL:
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
    CREATE TABLE IF NOT EXISTS exercise_results (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL,
        student_name TEXT NOT NULL,
        date TEXT NOT NULL,
        rep_count INTEGER NOT NULL
    )
    """)
    cursor.execute("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS student_token TEXT")
    conn.commit()
    conn.close()

try:
    init_db()
except Exception as e:
    print(f"Ошибка БД: {e}")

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
    cursor.execute("DELETE FROM rooms WHERE created_at < NOW() - INTERVAL '12 hours'")
    conn.commit()
    
    room_id = "room_" + secrets.token_urlsafe(9)
    student_token = secrets.token_urlsafe(16)
    
    cursor.execute(
        "INSERT INTO rooms (id, instructor_id, student_token) VALUES (%s, %s, %s)",
        (room_id, user_id, student_token)
    )
    conn.commit()
    conn.close()
    
    return {"room_id": room_id, "link": f"/join/{room_id}?t={student_token}"}

def get_active_room(room_id: str):
    conn = get_db_connection()
    try:
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute(
            "SELECT id, instructor_id, student_token FROM rooms WHERE id = %s AND created_at > NOW() - INTERVAL '12 hours'",
            (room_id,)
        )
        return cursor.fetchone()
    finally:
        conn.close()

@app.get("/join/{room_id}", response_class=HTMLResponse)
def join_room(request: Request, room_id: str, t: str = ""):
    room = get_active_room(room_id)
    if not room or not same_token(t, room["student_token"]):
        return HTMLResponse(content="<h1>Ссылка недействительна или занятие закончилось.</h1>", status_code=404)
    return templates.TemplateResponse(
        request=request, name="student_join.html", context={"room_id": room_id, "token": t}
    )

# --- WEBSOCKET (ГРУППА) ---
hub = RoomHub()
hints = HintTracker(delay=1.5)
ALLOWED_ORIGINS = tuple(o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip())

# Хранилище для нескольких учеников в комнате
room_students = {} # { "room_id": { "student_id": { "landmarks": ..., "hints": ... } } }

@app.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: str):
    role = websocket.query_params.get("role", "")
    token = websocket.query_params.get("t", "")
    student_id = websocket.query_params.get("student_id", "default") # Имя или ID ученика
    
    if role not in ("instructor", "student") or not origin_ok(
        websocket.headers.get("origin"), websocket.headers.get("host"), ALLOWED_ORIGINS):
        await websocket.close(code=1008)
        return
    
    room = get_active_room(room_id)
    if not room:
        await websocket.close(code=1008)
        return

    if role == "instructor":
        allowed = read_session(websocket.cookies.get(SESSION_COOKIE)) == room["instructor_id"]
    else:
        allowed = same_token(token, room["student_token"])
        
    if not allowed:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    await hub.join(room_id, role, websocket)
    budget = MsgBudget()
    # --- СОХРАНЕНИЕ РЕЗУЛЬТАТОВ ---
@app.post("/save_result")
def save_result(request: Request, student_name: str = "Ученик", rep_count: int = 0):
    user_id = current_user(request)
    if not user_id:
        return JSONResponse({"error": "Не авторизован"}, status_code=401)
    
    if rep_count <= 0:
        return {"message": "Нет повторений для сохранения"}

    conn = get_db_connection()
    cursor = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute(
        "INSERT INTO exercise_results (user_id, student_name, date, rep_count) VALUES (%s, %s, %s, %s)", 
        (user_id, student_name, now, rep_count)
    )
    conn.commit()
    conn.close()
    return {"message": f"Сохранено {rep_count} повторений для {student_name}!"}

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

    # Если это ученик, добавляем его в список комнаты
    if role == "student":
        if room_id not in room_students:
            room_students[room_id] = {}
        room_students[room_id][student_id] = {"landmarks": None, "hints": []}
        await hub.to_instructor(room_id, json.dumps({"event": "student_joined", "student_id": student_id}))

    try:
        while True:
            data = await websocket.receive_text()
            
            if role != "student":
                continue

            if len(data) > MAX_BYTES:
                await websocket.close(code=1009)
                break

            if not budget.allow():
                continue

            try:
                payload = json.loads(data)
                frame = clean_frame(payload)
            except (json.JSONDecodeError, ValueError):
                continue

            if frame is None:
                continue

            # Считаем подсказки и повторения для конкретного ученика
            frame["hints"] = hints.update(room_id, hint_for(frame["landmarks"]))
            
            if room_id not in reps_state:
                reps_state[room_id] = {}
            if student_id not in reps_state[room_id]:
                reps_state[room_id][student_id] = {}
            
            exercise = "pushup" if "руки" in str(frame["hints"]) else "squat"
            reps = count_exercise(frame["landmarks"], exercise, reps_state[room_id][student_id])
            
            if reps > 0:
                if room_id not in total_reps:
                    total_reps[room_id] = {}
                if student_id not in total_reps[room_id]:
                    total_reps[room_id][student_id] = 0
                total_reps[room_id][student_id] += reps
            
            frame["rep_count"] = total_reps.get(room_id, {}).get(student_id, 0)
            frame["student_id"] = student_id
            
            # Обновляем данные ученика в комнате
            room_students[room_id][student_id] = {
                "landmarks": frame["landmarks"],
                "hints": frame["hints"],
                "rep_count": frame["rep_count"]
            }
            
            # Отправляем ВСЕХ учеников инструктору (сетка)
            all_students = []
            for s_id, s_data in room_students.get(room_id, {}).items():
                all_students.append({
                    "student_id": s_id,
                    "landmarks": s_data["landmarks"],
                    "hints": s_data["hints"],
                    "rep_count": s_data["rep_count"]
                })
            
            await hub.to_instructor(room_id, json.dumps({"students": all_students}))
            
            # Отправляем подсказку ученику
            try:
                await websocket.send_text(json.dumps(frame))
            except:
                pass
            
    except WebSocketDisconnect:
        pass
    finally:
        if hub.leave(room_id, role, websocket) and role == "student":
            hints.clear(room_id)
            if room_id in room_students and student_id in room_students[room_id]:
                del room_students[room_id][student_id]
            await hub.to_instructor(room_id, json.dumps({"event": "student_left", "student_id": student_id}))
# Состояние для подсчета повторений
reps_state = {}
total_reps = {}

@app.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: str):
    role = websocket.query_params.get("role", "")
    token = websocket.query_params.get("t", "")
    
    if role not in ("instructor", "student") or not origin_ok(
        websocket.headers.get("origin"), websocket.headers.get("host"), ALLOWED_ORIGINS):
        await websocket.close(code=1008)
        return
    
    room = get_active_room(room_id)
    if not room:
        await websocket.close(code=1008)
        return

    if role == "instructor":
        allowed = read_session(websocket.cookies.get(SESSION_COOKIE)) == room["instructor_id"]
    else:
        allowed = same_token(token, room["student_token"])
        
    if not allowed:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    await hub.join(room_id, role, websocket)
    budget = MsgBudget()

    if role == "student":
        await hub.to_instructor(room_id, json.dumps({"event": "student_joined"}))

    try:
        while True:
            data = await websocket.receive_text()
            
            if role != "student":
                continue

            if len(data) > MAX_BYTES:
                await websocket.close(code=1009)
                break

            if not budget.allow():
                continue

            try:
                payload = json.loads(data)
                frame = clean_frame(payload)
            except (json.JSONDecodeError, ValueError):
                continue

            if frame is None:
                continue

            frame["hints"] = hints.update(room_id, hint_for(frame["landmarks"]))
            
            # Считаем повторения
            if room_id not in reps_state:
                reps_state[room_id] = {}
            
            # Определяем упражнение по подсказкам (если руки ниже плеч — значит, pushup)
            exercise = "pushup" if "руки" in str(frame["hints"]) else "squat"
            reps = count_exercise(frame["landmarks"], exercise, reps_state[room_id])
            
            if reps > 0:
                if room_id not in total_reps:
                    total_reps[room_id] = 0
                total_reps[room_id] += reps
                frame["rep_count"] = total_reps[room_id]
            else:
                frame["rep_count"] = total_reps.get(room_id, 0)
            
            # Отправляем Инструктору
            await hub.to_instructor(room_id, json.dumps(frame))
            
            # Отправляем Ученику (чтобы он видел подсказку)
            try:
                await websocket.send_text(json.dumps(frame))
            except:
                pass
            
    except WebSocketDisconnect:
        pass
    finally:
        if hub.leave(room_id, role, websocket) and role == "student":
            hints.clear(room_id)
            if room_id in reps_state:
                del reps_state[room_id]
            await hub.to_instructor(room_id, json.dumps({"event": "student_left"}))