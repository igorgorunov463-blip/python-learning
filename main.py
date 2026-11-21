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