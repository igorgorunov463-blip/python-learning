from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import sqlite3
import hashlib # Импортируем библиотеку для хеширования

app = FastAPI(title="Мой Первый Стартап")
templates = Jinja2Templates(directory="templates")

def get_db_connection():
    conn = sqlite3.connect("startup.db")
    conn.row_factory = sqlite3.Row
    return conn

# Функция для хеширования пароля
def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

@app.get("/")
def read_root():
    return {"message": "Привет! Это API моего будущего стартапа."}

@app.get("/users")
def get_users():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, name, email, role FROM users") # Пароли не отдаем наружу!
    users = cursor.fetchall()
    conn.close()
    return JSONResponse(content={"users": [dict(row) for row in users]}, media_type="application/json; charset=utf-8")

# Модель для регистрации теперь включает пароль
class UserCreate(BaseModel):
    name: str
    email: str
    password: str # Пароль приходит открытым текстом
    role: str = "user"

@app.post("/users")
def create_user(user: UserCreate):
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Хешируем пароль перед сохранением!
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

@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")
# --- СТРАНИЦА ВХОДА ---
@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html")

# --- API ДЛЯ ПРОВЕРКИ ПАРОЛЯ ---
class UserLogin(BaseModel):
    email: str
    password: str

from fastapi import Response # Добавь это в самый верх, если нет

# ... (код выше) ...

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

# И добавь маршрут для самого кабинета:
@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request):
    # Проверяем, есть ли у пользователя куки (то есть он вошел)
    user_id = request.cookies.get("user_id")
    if not user_id:
        # Если нет — отправляем на страницу входа
        return HTMLResponse(content="<h1>Вы не авторизованы! <a href='/login'>Войти</a></h1>", status_code=401)
    
    # Если куки есть — показываем кабинет
    return templates.TemplateResponse(request=request, name="dashboard.html")
    
    # Ищем пользователя по email
    cursor.execute("SELECT * FROM users WHERE email = ?", (user.email,))
    db_user = cursor.fetchone()
    conn.close()

    # Если пользователь найден
    if db_user:
        # Хешируем пароль, который он ввел, и сравниваем с тем, что в базе
        input_hash = hash_password(user.password)
        if input_hash == db_user["password_hash"]:
            return {"message": f"Добро пожаловать, {db_user['name']}!"}
    
    # Если не найден или пароль не совпал
    return JSONResponse(
        content={"error": "Неверный email или пароль"}, 
        status_code=401,
        media_type="application/json; charset=utf-8"
    )