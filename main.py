from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import sqlite3, hashlib, secrets, random, time, json, re, os
from datetime import datetime

try:
    import psycopg
except ImportError:
    psycopg = None

app = FastAPI()
os.makedirs("static/uploads", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")

DB_NAME = "messenger.db"
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_PG = bool(DATABASE_URL and psycopg is not None)

# === УНИВЕРСАЛЬНЫЙ АДАПТЕР БАЗЫ ДАННЫХ (PostgreSQL в облаке / SQLite на ПК) ===
class UniversalCursor:
    def __init__(self, cur, is_pg):
        self.cur = cur
        self.is_pg = is_pg

    def execute(self, sql, params=()):
        if self.is_pg:
            # Адаптируем синтаксис SQLite под PostgreSQL
            sql = sql.replace("?", "%s")
            sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
            sql = re.sub(r"INSERT OR IGNORE INTO banned_ips\s*\(ip,\s*banned_at\)\s*VALUES\s*\(%s,\s*%s\)",
                         "INSERT INTO banned_ips (ip, banned_at) VALUES (%s, %s) ON CONFLICT (ip) DO NOTHING", sql)
        self.cur.execute(sql, params)
        return self

    def fetchone(self):
        return self.cur.fetchone()

    def fetchall(self):
        return self.cur.fetchall()

class UniversalDB:
    def __init__(self):
        self.is_pg = USE_PG
        if self.is_pg:
            self.conn = psycopg.connect(DATABASE_URL)
        else:
            self.conn = sqlite3.connect(DB_NAME)

    def cursor(self):
        return UniversalCursor(self.conn.cursor(), self.is_pg)

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()

def get_db():
    return UniversalDB()

ADMIN_USERNAMES = {"user", "ichat", "admin"}
CAPTCHAS: dict[str, dict] = {}
REG_ATTEMPTS: dict[str, list[float]] = {}

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        display_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        avatar_url TEXT DEFAULT '',
        is_admin INTEGER DEFAULT 0,
        status TEXT DEFAULT 'active',
        last_ip TEXT DEFAULT ''
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_id TEXT NOT NULL,
        sender_username TEXT NOT NULL,
        sender_display TEXT NOT NULL,
        text TEXT DEFAULT '',
        image_url TEXT DEFAULT '',
        timestamp TEXT NOT NULL
    )""")
    c.execute("CREATE TABLE IF NOT EXISTS banned_ips (ip TEXT PRIMARY KEY, banned_at TEXT NOT NULL)")
    conn.commit()
    conn.close()

init_db()

def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()

def get_dm_room(u1: str, u2: str) -> str:
    pair = sorted([u1, u2])
    return f"dm:{pair[0]}:{pair[1]}"

def is_ip_banned(ip: str) -> bool:
    conn = get_db()
    res = conn.cursor().execute("SELECT 1 FROM banned_ips WHERE ip = ?", (ip,)).fetchone()
    conn.close()
    return res is not None

class AuthRequest(BaseModel):
    username: str
    password: str
    display_name: str = ""
    captcha_id: str = ""
    captcha_answer: str = ""
    website_trap: str = ""

class ProfileUpdate(BaseModel):
    current_username: str
    new_username: str
    new_display_name: str

class AdminAction(BaseModel):
    admin_username: str
    target_username: str = ""
    target_ip: str = ""
    action: str
@app.get("/api/check_username")
async def check_username(u: str = "", current: str = ""):
    clean = re.sub(r"[^a-z0-9_]", "", u.strip().lower())
    if len(clean) < 3:
        return {"available": False, "message": "Минимум 3 символа (латиница, цифры, _)"}
    if clean == current:
        return {"available": True, "message": f"@{clean} — ваш текущий юзернейм"}
    conn = sqlite3.connect(DB_NAME)
    exists = conn.cursor().execute("SELECT 1 FROM users WHERE username = ?", (clean,)).fetchone() is not None
    conn.close()
    return {"available": not exists, "message": f"@{clean} уже занят" if exists else f"@{clean} свободен!"}

@app.get("/api/captcha")
async def get_captcha():
    now = time.time()
    for k in [k for k, v in CAPTCHAS.items() if v["expires"] < now]:
        del CAPTCHAS[k]
    a, b = random.randint(2, 15), random.randint(2, 15)
    cid = secrets.token_hex(8)
    CAPTCHAS[cid] = {"answer": a + b, "expires": now + 300}
    return {"captcha_id": cid, "question": f"Сколько будет {a} + {b}?"}

@app.post("/api/register")
async def register(data: AuthRequest, request: Request):
    ip = request.client.host if request.client else "unknown"
    if is_ip_banned(ip):
        raise HTTPException(status_code=403, detail="Ваш IP заблокирован в iChat.")
    if data.website_trap.strip():
        raise HTTPException(status_code=403, detail="Обнаружен бот")

    now = time.time()
    attempts = [t for t in REG_ATTEMPTS.get(ip, []) if now - t < 600]
    if len(attempts) >= 8:
        raise HTTPException(status_code=429, detail="Слишком много регистраций. Подождите 10 минут.")
    REG_ATTEMPTS[ip] = attempts + [now]

    cap = CAPTCHAS.pop(data.captcha_id, None)
    if not cap or cap["expires"] < now or not data.captcha_answer.strip().isdigit() or int(data.captcha_answer.strip()) != cap["answer"]:
        raise HTTPException(status_code=400, detail="Неверный ответ на проверочный пример!")

    clean = re.sub(r"[^a-z0-9_]", "", data.username.strip().lower())
    if len(clean) < 3 or len(data.password) < 4:
        raise HTTPException(status_code=400, detail="Логин от 3 символов, пароль от 4 символов")

    dname = data.display_name.strip() or clean
    salt = secrets.token_hex(16)
    pwd_hash = hash_password(data.password, salt)
    is_adm = 1 if clean in ADMIN_USERNAMES else 0

    try:
        conn = sqlite3.connect(DB_NAME)
        conn.cursor().execute(
            "INSERT INTO users (username, display_name, password_hash, salt, is_admin, last_ip) VALUES (?, ?, ?, ?, ?, ?)",
            (clean, dname, pwd_hash, salt, is_adm, ip)
        )
        conn.commit()
        conn.close()
        return {"status": "ok", "username": clean, "display_name": dname, "avatar_url": "", "is_admin": is_adm, "account_status": "active"}
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="Этот @username уже занят!")

@app.post("/api/login")
async def login(data: AuthRequest, request: Request):
    ip = request.client.host if request.client else "unknown"
    if is_ip_banned(ip):
        raise HTTPException(status_code=403, detail="Ваш IP заблокирован в iChat.")

    clean = re.sub(r"[^a-z0-9_]", "", data.username.strip().lower())
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    user = c.execute("SELECT display_name, password_hash, salt, avatar_url, is_admin, status FROM users WHERE username = ?", (clean,)).fetchone()
    if not user or hash_password(data.password, user[2]) != user[1]:
        conn.close()
        raise HTTPException(status_code=400, detail="Неверный логин или пароль")
    if user[5] == "banned":
        conn.close()
        raise HTTPException(status_code=403, detail="Аккаунт заблокирован администратором.")

    c.execute("UPDATE users SET last_ip = ? WHERE username = ?", (ip, clean))
    conn.commit()
    conn.close()
    return {"status": "ok", "username": clean, "display_name": user[0], "avatar_url": user[3], "is_admin": user[4], "account_status": user[5]}
@app.post("/api/profile/update")
async def update_profile(data: ProfileUpdate):
    clean_new = re.sub(r"[^a-z0-9_]", "", data.new_username.strip().lower())
    if len(clean_new) < 3:
        raise HTTPException(status_code=400, detail="Юзернейм от 3 символов")
    new_display = data.new_display_name.strip() or clean_new

    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    if clean_new != data.current_username and c.execute("SELECT 1 FROM users WHERE username = ?", (clean_new,)).fetchone():
        conn.close()
        raise HTTPException(status_code=400, detail="Этот @username уже занят!")

    c.execute("UPDATE users SET username = ?, display_name = ? WHERE username = ?", (clean_new, new_display, data.current_username))
    c.execute("UPDATE messages SET sender_username = ?, sender_display = ? WHERE sender_username = ?", (clean_new, new_display, data.current_username))
    conn.commit()
    conn.close()
    return {"status": "ok", "username": clean_new, "display_name": new_display}

@app.post("/api/upload/avatar")
async def upload_avatar(username: str = Form(...), file: UploadFile = File(...)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Только картинки")
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Максимум 5 МБ")
    ext = os.path.splitext(file.filename)[1].lower() or ".png"
    fname = f"ava_{secrets.token_hex(8)}{ext}"
    with open(os.path.join("static/uploads", fname), "wb") as f:
        f.write(content)
    url = f"/static/uploads/{fname}"
    conn = sqlite3.connect(DB_NAME)
    conn.cursor().execute("UPDATE users SET avatar_url = ? WHERE username = ?", (url, username))
    conn.commit()
    conn.close()
    return {"avatar_url": url}

@app.post("/api/upload/image")
async def upload_chat_image(file: UploadFile = File(...)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Только картинки")
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Максимум 5 МБ")
    ext = os.path.splitext(file.filename)[1].lower() or ".png"
    fname = f"img_{secrets.token_hex(8)}{ext}"
    with open(os.path.join("static/uploads", fname), "wb") as f:
        f.write(content)
    return {"image_url": f"/static/uploads/{fname}"}

@app.get("/api/users/search")
async def search_users(q: str = "", current: str = ""):
    query = q.strip().lower().lstrip("@")
    conn = sqlite3.connect(DB_NAME)
    rows = conn.cursor().execute(
        "SELECT username, display_name, avatar_url FROM users WHERE (username LIKE ? OR LOWER(display_name) LIKE ?) AND username != ? AND status != 'banned' LIMIT 15",
        (f"%{query}%", f"%{query}%", current)
    ).fetchall()
    conn.close()
    return [{"username": r[0], "display_name": r[1], "avatar_url": r[2], "online": r[0] in manager.active_users} for r in rows]

@app.get("/api/dialogs/{username}")
async def get_dialogs(username: str):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    rooms = c.execute("SELECT DISTINCT room_id FROM messages WHERE room_id LIKE ?", (f"dm:%{username}%",)).fetchall()
    partners = {p[2] if p[1] == username else p[1] for (r,) in rooms if len(p := r.split(":")) == 3 and username in (p[1], p[2])}
    dialogs = []
    for p in partners:
        row = c.execute("SELECT display_name, avatar_url FROM users WHERE username = ?", (p,)).fetchone()
        if row:
            dialogs.append({"username": p, "display_name": row[0], "avatar_url": row[1], "online": p in manager.active_users})
    conn.close()
    return dialogs

@app.get("/api/history")
async def get_history(user: str, target: str = "global"):
    room_id = "global" if target == "global" else get_dm_room(user, target)
    conn = sqlite3.connect(DB_NAME)
    rows = conn.cursor().execute(
        "SELECT sender_username, sender_display, text, image_url, timestamp FROM messages WHERE room_id = ? ORDER BY id DESC LIMIT 60",
        (room_id,)
    ).fetchall()
    conn.close()
    return [{"room_id": room_id, "username": r[0], "display_name": r[1], "text": r[2], "image_url": r[3], "timestamp": r[4]} for r in reversed(rows)]

@app.get("/api/admin/data")
async def get_admin_data(admin: str):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    row = c.execute("SELECT is_admin FROM users WHERE username = ?", (admin,)).fetchone()
    if not row or row[0] != 1:
        conn.close()
        raise HTTPException(status_code=403, detail="Нет прав админа")
    users = [{"username": r[0], "display_name": r[1], "is_admin": r[2], "status": r[3], "last_ip": r[4]} for r in c.execute("SELECT username, display_name, is_admin, status, last_ip FROM users ORDER BY id DESC").fetchall()]
    ips = [{"ip": r[0], "banned_at": r[1]} for r in c.execute("SELECT ip, banned_at FROM banned_ips").fetchall()]
    conn.close()
    return {"users": users, "banned_ips": ips}

@app.post("/api/upload/avatar")
async def upload_avatar(username: str = Form(...), file: UploadFile = File(...)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Только картинки")
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Максимум 5 МБ")
    ext = os.path.splitext(file.filename)[1].lower() or ".png"
    fname = f"ava_{secrets.token_hex(8)}{ext}"
    with open(os.path.join("static/uploads", fname), "wb") as f:
        f.write(content)
    url = f"/static/uploads/{fname}"
    conn = sqlite3.connect(DB_NAME)
    conn.cursor().execute("UPDATE users SET avatar_url = ? WHERE username = ?", (url, username))
    conn.commit()
    conn.close()
    return {"avatar_url": url}

@app.post("/api/upload/image")
async def upload_chat_image(file: UploadFile = File(...)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Только картинки")
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Максимум 5 МБ")
    ext = os.path.splitext(file.filename)[1].lower() or ".png"
    fname = f"img_{secrets.token_hex(8)}{ext}"
    with open(os.path.join("static/uploads", fname), "wb") as f:
        f.write(content)
    return {"image_url": f"/static/uploads/{fname}"}

@app.get("/api/users/search")
async def search_users(q: str = "", current: str = ""):
    query = q.strip().lower().lstrip("@")
    conn = sqlite3.connect(DB_NAME)
    rows = conn.cursor().execute(
        "SELECT username, display_name, avatar_url FROM users WHERE (username LIKE ? OR LOWER(display_name) LIKE ?) AND username != ? AND status != 'banned' LIMIT 15",
        (f"%{query}%", f"%{query}%", current)
    ).fetchall()
    conn.close()
    return [{"username": r[0], "display_name": r[1], "avatar_url": r[2], "online": r[0] in manager.active_users} for r in rows]

@app.get("/api/dialogs/{username}")
async def get_dialogs(username: str):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    rooms = c.execute("SELECT DISTINCT room_id FROM messages WHERE room_id LIKE ?", (f"dm:%{username}%",)).fetchall()
    partners = {p[2] if p[1] == username else p[1] for (r,) in rooms if len(p := r.split(":")) == 3 and username in (p[1], p[2])}
    dialogs = []
    for p in partners:
        row = c.execute("SELECT display_name, avatar_url FROM users WHERE username = ?", (p,)).fetchone()
        if row:
            dialogs.append({"username": p, "display_name": row[0], "avatar_url": row[1], "online": p in manager.active_users})
    conn.close()
    return dialogs

@app.get("/api/history")
async def get_history(user: str, target: str = "global"):
    room_id = "global" if target == "global" else get_dm_room(user, target)
    conn = sqlite3.connect(DB_NAME)
    rows = conn.cursor().execute(
        "SELECT sender_username, sender_display, text, image_url, timestamp FROM messages WHERE room_id = ? ORDER BY id DESC LIMIT 60",
        (room_id,)
    ).fetchall()
    conn.close()
    return [{"room_id": room_id, "username": r[0], "display_name": r[1], "text": r[2], "image_url": r[3], "timestamp": r[4]} for r in reversed(rows)]

@app.get("/api/admin/data")
async def get_admin_data(admin: str):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    row = c.execute("SELECT is_admin FROM users WHERE username = ?", (admin,)).fetchone()
    if not row or row[0] != 1:
        conn.close()
        raise HTTPException(status_code=403, detail="Нет прав админа")
    users = [{"username": r[0], "display_name": r[1], "is_admin": r[2], "status": r[3], "last_ip": r[4]} for r in c.execute("SELECT username, display_name, is_admin, status, last_ip FROM users ORDER BY id DESC").fetchall()]
    ips = [{"ip": r[0], "banned_at": r[1]} for r in c.execute("SELECT ip, banned_at FROM banned_ips").fetchall()]
    conn.close()
    return {"users": users, "banned_ips": ips}

@app.post("/api/admin/action")
async def admin_action(data: AdminAction):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    row = c.execute("SELECT is_admin FROM users WHERE username = ?", (data.admin_username,)).fetchone()
    if not row or row[0] != 1:
        conn.close()
        raise HTTPException(status_code=403, detail="Нет прав админа")

    if data.action in ("freeze", "unfreeze", "ban", "unban") and data.target_username:
        st = {"freeze": "frozen", "unfreeze": "active", "ban": "banned", "unban": "active"}[data.action]
        c.execute("UPDATE users SET status = ? WHERE username = ?", (st, data.target_username))
        conn.commit()
        await manager.send_to_user(data.target_username, {"type": "account_status", "status": st})
    elif data.action == "ban_ip" and data.target_ip:
        c.execute("INSERT OR IGNORE INTO banned_ips (ip, banned_at) VALUES (?, ?)", (data.target_ip, datetime.now().strftime("%Y-%m-%d %H:%M")))
        conn.commit()
    elif data.action == "unban_ip" and data.target_ip:
        c.execute("DELETE FROM banned_ips WHERE ip = ?", (data.target_ip,))
        conn.commit()
    conn.close()
    return {"status": "ok"}

class ConnectionManager:
    def __init__(self):
        self.active_users: dict[str, list[WebSocket]] = {}

    async def connect(self, username: str, ws: WebSocket):
        await ws.accept()
        self.active_users.setdefault(username, []).append(ws)
        await self.broadcast({"type": "presence", "username": username, "online": True})

    async def disconnect(self, username: str, ws: WebSocket):
        if username in self.active_users and ws in self.active_users[username]:
            self.active_users[username].remove(ws)
            if not self.active_users[username]:
                del self.active_users[username]
                await self.broadcast({"type": "presence", "username": username, "online": False})

    async def send_to_user(self, username: str, msg: dict):
        for ws in self.active_users.get(username, []):
            await ws.send_text(json.dumps(msg, ensure_ascii=False))

    async def broadcast(self, msg: dict):
        for conns in self.active_users.values():
            for ws in conns:
                await ws.send_text(json.dumps(msg, ensure_ascii=False))

manager = ConnectionManager()

@app.get("/")
async def get():
    with open("index.html", "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())

@app.websocket("/ws/{username}")
async def websocket_endpoint(ws: WebSocket, username: str):
    conn = sqlite3.connect(DB_NAME)
    row = conn.cursor().execute("SELECT status FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    if not row or row[0] == "banned":
        await ws.close()
        return

    await manager.connect(username, ws)
    last_msg = 0.0
    try:
        while True:
            raw = await ws.receive_text()
            if time.time() - last_msg < 0.7:
                continue
            last_msg = time.time()

            conn = sqlite3.connect(DB_NAME)
            c = conn.cursor()
            u_row = c.execute("SELECT display_name, status, avatar_url FROM users WHERE username = ?", (username,)).fetchone()
            if not u_row or u_row[1] in ("frozen", "banned"):
                conn.close()
                await ws.send_text(json.dumps({"type": "account_status", "status": u_row[1] if u_row else "banned"}))
                continue

            payload = json.loads(raw)
            target = payload.get("target", "global")
            text = payload.get("text", "").strip()[:1000]
            img = payload.get("image_url", "").strip()
            if not text and not img:
                conn.close()
                continue

            ts = datetime.now().strftime("%H:%M")
            room_id = "global" if target == "global" else get_dm_room(username, target)
            c.execute("INSERT INTO messages (room_id, sender_username, sender_display, text, image_url, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                      (room_id, username, u_row[0], text, img, ts))
            conn.commit()
            conn.close()

            pkt = {"type": "chat", "room_id": room_id, "target": target, "username": username, "display_name": u_row[0], "avatar_url": u_row[2], "text": text, "image_url": img, "timestamp": ts}
            if target == "global":
                await manager.broadcast(pkt)
            else:
                await manager.send_to_user(username, pkt)
                if target != username:
                    await manager.send_to_user(target, pkt)
    except WebSocketDisconnect:
        await manager.disconnect(username, ws)
