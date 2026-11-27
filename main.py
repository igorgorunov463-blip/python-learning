from datetime import datetime
from fastapi.middleware.cors import CORSMiddleware
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import sqlite3
import hashlib
import requests
import json
from bs4 import BeautifulSoup

app = FastAPI(title="Мой Первый Стартап")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Разрешаем запросы откуда угодно
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
templates = Jinja2Templates(directory="templates")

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
            # Устанавливаем куки (сессию) на 1 час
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
            current_price = float(clean_price)
            
            # --- СОХРАНЯЕМ ЦЕНУ В БАЗУ ---
            conn = get_db_connection()
            cursor = conn.cursor()
            
            # Узнаем прошлую цену (если она была)
            cursor.execute("SELECT price FROM price_history WHERE url = ? ORDER BY date DESC LIMIT 1", (req.url,))
            last_record = cursor.fetchone()
            last_price = last_record["price"] if last_record else None
            
            # Записываем новую цену
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("INSERT INTO price_history (url, price, date) VALUES (?, ?, ?)", (req.url, current_price, now))
            conn.commit()
            conn.close()
            
            # --- ФОРМИРУЕМ СОВЕТ ДЛЯ ИИ ---
            if last_price:
                if current_price < last_price:
                    price_status = f"Цена УПАЛА с {last_price} до {current_price}!"
                elif current_price > last_price:
                    price_status = f"Цена ВЫРОСЛА с {last_price} до {current_price}."
                else:
                    price_status = f"Цена не изменилась ({current_price})."
            else:
                price_status = "Это первое отслеживание цены."

            ai_url = "http://localhost:11434/api/generate"
            prompt = f"Ты эксперт по книгам. Книга '{title}'. {price_status} Стоит ли её покупать? Дай краткий ответ (до 3 предложений)."
            
            payload = {"model": "llama3.2", "prompt": prompt, "stream": False}
            
            try:
                ai_response = requests.post(ai_url, json=payload, timeout=60)
                advice = ai_response.json()["response"] if ai_response.status_code == 200 else "ИИ не ответил."
            except Exception:
                advice = "Ошибка подключения к ИИ."
            
            return {
                "title": title, 
                "price": clean_price, 
                "last_price": last_price,
                "advice": advice
            }
        else:
            return JSONResponse(content={"error": "Не удалось найти цену"}, status_code=400)
            
    except Exception as e:
        return JSONResponse(content={"error": str(e)}, status_code=500)# --- СОХРАНЕНИЕ ТОВАРА ---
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
    # Проверяем, нет ли уже такой ссылки у этого пользователя
    cursor.execute("SELECT id FROM tracked_items WHERE user_id = ? AND url = ?", (user_id, req.url))
    if cursor.fetchone():
        conn.close()
        return {"message": "Этот товар уже отслеживается"}
        
    cursor.execute("INSERT INTO tracked_items (user_id, url, title) VALUES (?, ?, ?)", (user_id, req.url, req.title))
    conn.commit()
    conn.close()
    return {"message": "Товар добавлен в отслеживание!"}

# --- ПОЛУЧЕНИЕ СПИСКА ТОВАРОВ ---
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