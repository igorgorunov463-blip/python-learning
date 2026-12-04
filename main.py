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
from apscheduler.schedulers.background import BackgroundScheduler
import atexit

app = FastAPI(title="Мой Первый Стартап")

# Подключаем папку с шаблонами (если используешь Jinja2)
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

# --- ГЛАВНАЯ И РЕГИСТРАЦИЯ ---
@app.get("/")
def read_root():
    return {"message": "Привет! Это API моего будущего стартапа."}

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
        return HTMLResponse(content="<h1>Вы не авторизованы! <a href='/login'>Войти</a></h1>", status_code=401)
    return templates.TemplateResponse(request=request, name="dashboard.html")

# --- ПАРСЕР ---
@app.get("/parser", response_class=HTMLResponse)
def parser_page(request: Request):
    if not request.cookies.get("user_id"):
        return HTMLResponse(content="<h1>Вы не авторизованы! <a href='/login'>Войти</a></h1>", status_code=401)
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
            advice = "Отличная книга! Я бы рекомендовал её к покупке, если вы любите поэзию."
            return {"title": title, "price": clean_price, "advice": advice}
        else:
            return JSONResponse(content={"error": "Не удалось найти цену"}, status_code=400)
            
    except Exception as e:
        return JSONResponse(content={"error": str(e)}, status_code=500)

# --- СОХРАНЕНИЕ ТОВАРА ---
class TrackRequest(BaseModel):
    url: str
    title: str

@app.post("/track")
def track_item(req: TrackRequest, request: Request):
    user_id = request.cookies.get("user_id")
    if not user_id:
        return JSONResponse(content={"error": "Не авторизован"}, status_code=401)
        
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM tracked_items WHERE user_id = ? AND url = ?", (user_id, req.url))
    if cursor.fetchone():
        conn.close()
        return {"message": "Этот товар уже отслеживается"}
        
    cursor.execute("INSERT INTO tracked_items (user_id, url, title) VALUES (?, ?, ?)", (user_id, req.url, req.title))
    conn.commit()
    conn.close()
    return {"message": "Товар добавлен в отслеживание!"}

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


# --- AVATAR MODE (ПЕРЕДАЧА СКЕЛЕТА И АНАЛИЗ) ---
latest_skeleton = {"data": None}
exercise_state = {"right_arm_up": False, "rep_count": 0} # Состояние упражнения

class SkeletonData(BaseModel):
    landmarks: list

@app.post("/update_skeleton")
def update_skeleton(data: SkeletonData):
    global latest_skeleton, exercise_state
    latest_skeleton["data"] = data.landmarks
    
    # --- ЛОГИКА ПОДСЧЕТА ПОВТОРЕНИЙ ---
    landmarks = data.landmarks
    if len(landmarks) > 16:
        right_shoulder = landmarks[12]
        right_wrist = landmarks[16]
        
        # В MediaPipe Y растет вниз. Значит, если запястье МЕНЬШЕ плеча, оно выше.
        is_arm_up = right_wrist["y"] < right_shoulder["y"]
        
        if is_arm_up and not exercise_state["right_arm_up"]:
            # Рука только что поднялась
            exercise_state["right_arm_up"] = True
            exercise_state["rep_count"] += 1
            print(f"✅ Засчитано повторение! Всего: {exercise_state['rep_count']}")
        elif not is_arm_up and exercise_state["right_arm_up"]:
            # Рука опустилась
            exercise_state["right_arm_up"] = False

    return {"status": "ok"}

@app.get("/get_skeleton")
def get_skeleton():
    return {
        "data": latest_skeleton["data"],
        "rep_count": exercise_state["rep_count"],
        "arm_up": exercise_state["right_arm_up"]
    }
# --- СОХРАНЕНИЕ РЕЗУЛЬТАТОВ ЗАНЯТИЯ ---
from datetime import datetime # На всякий случай, если еще нет

@app.post("/save_result")
def save_result():
    global exercise_state
    if exercise_state["rep_count"] > 0:
        conn = get_db_connection()
        cursor = conn.cursor()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # Сохраняем дату и количество повторений
        cursor.execute("INSERT INTO exercise_results (date, rep_count) VALUES (?, ?)", (now, exercise_state["rep_count"]))
        conn.commit()
        conn.close()
        
        # Обнуляем счетчик после сохранения
        exercise_state["rep_count"] = 0
        exercise_state["right_arm_up"] = False
        
        return {"message": "Результат сохранен!", "saved_count": exercise_state["rep_count"]}
    return {"message": "Нет повторений для сохранения"}
@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request):
    conn = get_db_connection()
    cursor = conn.cursor()
    # Берем все записи, сортируем по дате (сначала новые)
    cursor.execute("SELECT * FROM exercise_results ORDER BY date DESC")
    results = cursor.fetchall()
    conn.close()
    
    return templates.TemplateResponse(request=request, name="history.html", context={"results": results})