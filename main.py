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

app = FastAPI(title="Avatar Mode Startup")

# Подключаем папку с шаблонами
templates = Jinja2Templates(directory="templates")

# Разрешаем отдавать статические файлы (HTML, JS) из текущей папки
app.mount("/static", StaticFiles(directory="."), name="static")

# --- БАЗА ДАННЫХ ---
def get_db_connection():
    conn = sqlite3.connect("startup.db")
    conn.row_factory = sqlite3.Row
    return conn

def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

# --- ГЛАВНАЯ (ЛЕНДИНГ) ---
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

# --- ВХОД И ВЫХОД ---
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

# --- ЛИЧНЫЙ КАБИНЕТ ---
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

# --- AVATAR MODE (СИСТЕМА КОМНАТ) ---
rooms = {} # Хранилище для данных всех комнат

class SkeletonData(BaseModel):
    room_id: str
    landmarks: list

@app.post("/update_skeleton")
@app.post("/update_skeleton")
def update_skeleton(data: SkeletonData):
    global rooms
    room_id = data.room_id
    
    if room_id not in rooms:
        rooms[room_id] = {"data": None, "rep_count": 0, "right_arm_up": False, "last_move_time": datetime.now()}
        
    rooms[room_id]["data"] = data.landmarks
    rooms[room_id]["last_move_time"] = datetime.now()
    
    landmarks = data.landmarks
    hints = [] # Здесь будем собирать подсказки
    
    if len(landmarks) > 16:
        right_shoulder = landmarks[12]
        right_wrist = landmarks[16]
        left_shoulder = landmarks[11]
        left_wrist = landmarks[15]
        
        # Проверка: рука ниже плеча
        is_right_up = right_wrist["y"] < right_shoulder["y"]
        is_left_up = left_wrist["y"] < left_shoulder["y"]
        
        if not is_right_up and not is_left_up:
            hints.append("Поднимите руки выше плеч")
            
        # Логика повторений (как было)
        if is_right_up and not rooms[room_id]["right_arm_up"]:
            rooms[room_id]["right_arm_up"] = True
            rooms[room_id]["rep_count"] += 1
        elif not is_right_up and rooms[room_id]["right_arm_up"]:
            rooms[room_id]["right_arm_up"] = False
            
    # Проверка: ученик отстает (не двигался больше 5 секунд)
    time_diff = (datetime.now() - rooms[room_id]["last_move_time"]).total_seconds()
    if time_diff > 5: # Если прошло больше 5 секунд
        # (Здесь мы просто имитируем, в реальности нужно сравнивать с предыдущим кадром)
        pass

    rooms[room_id]["hints"] = hints
    return {"status": "ok"}

@app.get("/get_skeleton/{room_id}")
def get_skeleton(room_id: str):
    if room_id in rooms:
        return {
            "data": rooms[room_id]["data"],
            "rep_count": rooms[room_id]["rep_count"],
            "hints": rooms[room_id].get("hints", [])
        }
    return {"data": None, "rep_count": 0, "hints": []}
    global rooms
    room_id = data.room_id
    
    if room_id not in rooms:
        rooms[room_id] = {"data": None, "rep_count": 0, "right_arm_up": False}
        
    rooms[room_id]["data"] = data.landmarks
    
    # Логика подсчета
    landmarks = data.landmarks
    if len(landmarks) > 16:
        right_shoulder = landmarks[12]
        right_wrist = landmarks[16]
        is_arm_up = right_wrist["y"] < right_shoulder["y"]
        
        if is_arm_up and not rooms[room_id]["right_arm_up"]:
            rooms[room_id]["right_arm_up"] = True
            rooms[room_id]["rep_count"] += 1
        elif not is_arm_up and rooms[room_id]["right_arm_up"]:
            rooms[room_id]["right_arm_up"] = False

    return {"status": "ok"}

@app.get("/get_skeleton/{room_id}")
def get_skeleton(room_id: str):
    if room_id in rooms:
        return {
            "data": rooms[room_id]["data"],
            "rep_count": rooms[room_id]["rep_count"],
            "arm_up": rooms[room_id]["right_arm_up"]
        }
    return {"data": None, "rep_count": 0, "arm_up": False}

class SkeletonData(BaseModel):
    landmarks: list

@app.post("/update_skeleton")
def update_skeleton(data: SkeletonData):
    global latest_skeleton, exercise_state
    latest_skeleton["data"] = data.landmarks
    
    landmarks = data.landmarks
    if len(landmarks) > 16:
        right_shoulder = landmarks[12]
        right_wrist = landmarks[16]
        is_arm_up = right_wrist["y"] < right_shoulder["y"]
        
        if is_arm_up and not exercise_state["right_arm_up"]:
            exercise_state["right_arm_up"] = True
            exercise_state["rep_count"] += 1
        elif not is_arm_up and exercise_state["right_arm_up"]:
            exercise_state["right_arm_up"] = False

    return {"status": "ok"}

@app.get("/get_skeleton")
def get_skeleton():
    return {
        "data": latest_skeleton["data"],
        "rep_count": exercise_state["rep_count"],
        "arm_up": exercise_state["right_arm_up"]
    }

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
# --- СИСТЕМА КОМНАТ (БЕЗ РЕГИСТРАЦИИ УЧЕНИКА) ---
import random
import string

# Временное хранилище комнат (потом перенесем в базу)
active_rooms = {} 

@app.post("/create_room")
def create_room(request: Request):
    user_id = request.cookies.get("user_id")
    if not user_id:
        return JSONResponse(content={"error": "Не авторизован"}, status_code=401)
    
    # Генерируем случайный ID (например, room_ABC123)
    room_id = "room_" + "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    active_rooms[room_id] = {"instructor_id": user_id, "created_at": datetime.now()}
    
    return {"room_id": room_id, "link": f"/join/{room_id}"}

@app.get("/join/{room_id}", response_class=HTMLResponse)
def join_room(request: Request, room_id: str):
    # Проверяем, существует ли такая комната
    if room_id not in active_rooms:
        return HTMLResponse(content="<h1>Комната не найдена или занятие уже закончилось.</h1><a href='/'>На главную</a>", status_code=404)
    
    # Отдаем страницу ученика (мы создадим её следующим шагом)
    return templates.TemplateResponse(request=request, name="student_join.html", context={"room_id": room_id})