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
            
            # --- ЗАПРОС К ЛОКАЛЬНОМУ ИИ (OLLAMA) ---
            ai_url = "http://localhost:11434/api/generate"
            prompt = f"Ты эксперт по книгам. Пользователь хочет купить книгу '{title}' за {clean_price} фунтов. Стоит ли она этих денег? Дай очень краткий и четкий ответ (максимум 3 предложения)."
            
            payload = {
                "model": "llama3.2",
                "prompt": prompt,
                "stream": False
            }
            
            try:
                # Отправляем запрос к Ollama
                ai_response = requests.post(ai_url, json=payload, timeout=60)
                if ai_response.status_code == 200:
                    advice = ai_response.json()["response"]
                else:
                    advice = "ИИ не смог ответить. Попробуйте позже."
            except Exception:
                advice = "Ошибка подключения к ИИ. Убедитесь, что Ollama запущена."
            
            return {"title": title, "price": clean_price, "advice": advice}
        else:
            return JSONResponse(content={"error": "Не удалось найти цену"}, status_code=400)
            
    except Exception as e:
        return JSONResponse(content={"error": str(e)}, status_code=500)