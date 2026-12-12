let mode = "login", ws, myUsername = "", myDisplayName = "", myAvatarUrl = "", isAdmin = 0;
let activeTarget = "global", knownDialogs = [], currentCaptchaId = "", usernameTimer = null;

window.addEventListener("DOMContentLoaded", () => {
    const savedFont = localStorage.getItem("ichat_font");
    const savedSize = localStorage.getItem("ichat_size");
    const savedAccent = localStorage.getItem("ichat_accent");
    if (savedFont) {
        document.documentElement.style.setProperty("--app-font", savedFont);
        document.getElementById("font-select").value = savedFont;
    }
    if (savedSize) {
        document.documentElement.style.setProperty("--msg-size", savedSize);
        document.getElementById("size-select").value = savedSize;
    }
    if (savedAccent) {
        document.documentElement.style.setProperty("--accent", savedAccent);
    }
});

function checkUsernameLive(val, statusElId) {
    clearTimeout(usernameTimer);
    const el = document.getElementById(statusElId);
    if (!val.trim()) { el.textContent = ""; return; }
    el.textContent = "Проверка...";
    el.className = "status-hint";

    usernameTimer = setTimeout(async () => {
        const res = await fetch(`/api/check_username?u=${encodeURIComponent(val)}&current=${myUsername}`);
        const data = await res.json();
        el.textContent = data.message;
        el.className = "status-hint " + (data.available ? "status-ok" : "status-err");
    }, 300);
}

async function loadCaptcha() {
    const res = await fetch("/api/captcha");
    const data = await res.json();
    currentCaptchaId = data.captcha_id;
    document.getElementById("captcha-question").textContent = "Проверка на бота: " + data.question;
    document.getElementById("captcha-answer").value = "";
}

function switchMode(newMode) {
    mode = newMode;
    document.getElementById("error-msg").textContent = "";
    document.getElementById("reg-username-status").textContent = "";
    document.getElementById("tab-login").classList.toggle("active", mode === "login");
    document.getElementById("tab-reg").classList.toggle("active", mode === "register");
    document.getElementById("display-name-field").style.display = mode === "register" ? "block" : "none";
    document.getElementById("captcha-field").style.display = mode === "register" ? "block" : "none";
    document.getElementById("submit-btn").textContent = mode === "login" ? "Войти в iChat" : "Создать аккаунт iChat";
    if (mode === "register") loadCaptcha();
}

async function submitAuth() {
    const username = document.getElementById("username").value;
    const password = document.getElementById("password").value;
    const display_name = document.getElementById("display-name").value;
    const captcha_answer = document.getElementById("captcha-answer").value;
    const website_trap = document.getElementById("website-trap").value;
    const errorDiv = document.getElementById("error-msg");
    errorDiv.textContent = "Подключение...";

    try {
        const url = mode === "login" ? "/api/login" : "/api/register";
        const res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, password, display_name, captcha_id: currentCaptchaId, captcha_answer, website_trap })
        });
        const data = await res.json();
        if (!res.ok) {
            errorDiv.textContent = data.detail || "Ошибка";
            if (mode === "register") loadCaptcha();
            return;
        }

        myUsername = data.username;
        myDisplayName = data.display_name;
        myAvatarUrl = data.avatar_url || "";
        isAdmin = data.is_admin || 0;

        updateMyProfileUI();
        applyAccountStatus(data.account_status);

        if (isAdmin === 1) {
            document.getElementById("mtab-admin").style.display = "block";
        }

        document.getElementById("auth-screen").style.display = "none";
        document.getElementById("app-screen").style.display = "flex";

        await loadDialogs();
        connectWS();
        selectChat("global", "Общий чат iChat", "Все участники сервера");
    } catch (e) {
        errorDiv.textContent = "Сервер не отвечает.";
    }
}
function updateMyProfileUI() {
    document.getElementById("my-profile-label").textContent = myDisplayName;
    document.getElementById("my-username-label").textContent = "@" + myUsername;
    renderAvatar(document.getElementById("my-avatar"), myAvatarUrl, myDisplayName);
    renderAvatar(document.getElementById("settings-avatar"), myAvatarUrl, myDisplayName);
}

function renderAvatar(el, url, name) {
    if (url) {
        el.innerHTML = `<img src="${url}" alt="ava">`;
    } else {
        el.textContent = (name || "U")[0].toUpperCase();
    }
}

function applyAccountStatus(status) {
    const isFrozen = status === "frozen";
    document.getElementById("frozen-banner").style.display = isFrozen ? "block" : "none";
    document.getElementById("chat-input-form").style.display = isFrozen ? "none" : "flex";
}

function openSettings(tabName) {
    document.getElementById("settings-modal").style.display = "flex";
    document.getElementById("set-display-name").value = myDisplayName;
    document.getElementById("set-username").value = myUsername;
    document.getElementById("set-username-status").textContent = "";
    document.getElementById("profile-msg").textContent = "";
    switchSettingsTab(tabName);
}

function closeSettings() {
    document.getElementById("settings-modal").style.display = "none";
}

function switchSettingsTab(tab) {
    ["profile", "custom", "admin"].forEach(t => {
        document.getElementById(`mtab-${t}`).classList.toggle("active", t === tab);
        document.getElementById(`tab-body-${t}`).style.display = t === tab ? "block" : "none";
    });
    if (tab === "admin") loadAdminData();
}

function applyCustomSettings() {
    const font = document.getElementById("font-select").value;
    const size = document.getElementById("size-select").value;
    document.documentElement.style.setProperty("--app-font", font);
    document.documentElement.style.setProperty("--msg-size", size);
    localStorage.setItem("ichat_font", font);
    localStorage.setItem("ichat_size", size);
}

function setAccent(color) {
    document.documentElement.style.setProperty("--accent", color);
    localStorage.setItem("ichat_accent", color);
}

async function saveProfile() {
    const new_display_name = document.getElementById("set-display-name").value;
    const new_username = document.getElementById("set-username").value;
    const msgEl = document.getElementById("profile-msg");

    const res = await fetch("/api/profile/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_username: myUsername, new_username, new_display_name })
    });
    const data = await res.json();
    if (!res.ok) {
        msgEl.textContent = data.detail || "Ошибка сохранения";
        msgEl.className = "status-hint status-err";
        return;
    }

    const oldUser = myUsername;
    myUsername = data.username;
    myDisplayName = data.display_name;
    updateMyProfileUI();
    msgEl.textContent = "Профиль обновлен!";
    msgEl.className = "status-hint status-ok";

    if (oldUser !== myUsername && ws) {
        ws.close();
        connectWS();
    }
}

async function uploadAvatar(event) {
    const files = event.target.files;
    if (!files || files.length === 0) return;
    const formData = new FormData();
    formData.append("username", myUsername);
    formData.append("file", files[0]);

    const res = await fetch("/api/upload/avatar", { method: "POST", body: formData });
    const data = await res.json();
    if (res.ok) {
        myAvatarUrl = data.avatar_url;
        updateMyProfileUI();
    } else {
        alert(data.detail || "Ошибка загрузки фото");
    }
}

async function loadAdminData() {
    const res = await fetch(`/api/admin/data?admin=${myUsername}`);
    if (!res.ok) return;
    const data = await res.json();

    const usersDiv = document.getElementById("admin-users-list");
    usersDiv.innerHTML = "";
    data.users.forEach(u => {
        const card = document.createElement("div");
        card.className = "admin-card";
        const statusLabel = u.status === "frozen" ? "❄️ Заморожен" : (u.status === "banned" ? "⛔ Забанен" : "🟢 Активен");
        const isMe = u.username === myUsername;

        card.innerHTML = `
            <div class="admin-card-top">
                <div><b>${u.display_name}</b> (@${u.username}) ${u.is_admin ? "👑" : ""}</div>
                <div>${statusLabel}</div>
            </div>
            <div style="font-size:12px;color:#a6adc8;">IP: ${u.last_ip || "неизвестен"}</div>
            ${isMe ? "" : `
            <div class="admin-actions">
                <button class="adm-btn adm-freeze" onclick="sendAdminAction('${u.status === 'frozen' ? 'unfreeze' : 'freeze'}', '${u.username}', '')">
                    ${u.status === 'frozen' ? 'Разморозить' : '❄️ Заморозить'}
                </button>
                <button class="adm-btn adm-ban" onclick="sendAdminAction('${u.status === 'banned' ? 'unban' : 'ban'}', '${u.username}', '')">
                    ${u.status === 'banned' ? 'Разбанить' : '⛔ Бан аккаунта'}
                </button>
                ${u.last_ip ? `<button class="adm-btn adm-ip" onclick="sendAdminAction('ban_ip', '', '${u.last_ip}')">🌐 Бан IP</button>` : ""}
            </div>`}
        `;
        usersDiv.appendChild(card);
    });

    const ipsDiv = document.getElementById("admin-ips-list");
    ipsDiv.innerHTML = data.banned_ips.length === 0 ? "<div style='font-size:13px;color:#6c7086;'>Нет заблокированных IP</div>" : "";
    data.banned_ips.forEach(item => {
        const card = document.createElement("div");
        card.className = "admin-card";
        card.innerHTML = `
            <div class="admin-card-top">
                <div>🌐 <b>${item.ip}</b> <span style="font-size:11px;color:#6c7086;">(${item.banned_at})</span></div>
                <button class="adm-btn adm-ok" onclick="sendAdminAction('unban_ip', '', '${item.ip}')">Разбанить IP</button>
            </div>
        `;
        ipsDiv.appendChild(card);
    });
}

async function sendAdminAction(action, target_username, target_ip) {
    await fetch("/api/admin/action", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ admin_username: myUsername, target_username, target_ip, action })
    });
    loadAdminData();
}
async function loadDialogs() {
    const res = await fetch(`/api/dialogs/${myUsername}`);
    knownDialogs = await res.json();
    renderSidebar();
}

function renderSidebar(searchResults = null) {
    const list = document.getElementById("chat-list");
    list.innerHTML = "";
    if (searchResults !== null) {
        const title = document.createElement("div");
        title.className = "section-title";
        title.textContent = "Результаты поиска";
        list.appendChild(title);
        if (searchResults.length === 0) {
            list.innerHTML += "<div style='padding:10px;font-size:13px;color:#6c7086;'>Пользователи не найдены</div>";
        } else {
            searchResults.forEach(u => list.appendChild(createChatItem(u.username, u.display_name, u.online ? "в сети" : "@" + u.username, false, u.avatar_url, u.online)));
        }
        return;
    }
    list.appendChild(createChatItem("global", "Общий чат iChat", "Все участники", true, "", true));
    if (knownDialogs.length > 0) {
        const title = document.createElement("div");
        title.className = "section-title";
        title.textContent = "Личные сообщения";
        list.appendChild(title);
        knownDialogs.forEach(d => list.appendChild(createChatItem(d.username, d.display_name, d.online ? "в сети" : "@" + d.username, false, d.avatar_url, d.online)));
    }
}

function createChatItem(targetId, titleText, subText, isGlobal = false, avatarUrl = "", isOnline = false) {
    const item = document.createElement("div");
    item.className = "chat-item" + (activeTarget === targetId ? " active" : "");
    item.onclick = () => {
        document.getElementById("search-input").value = "";
        if (!isGlobal && !knownDialogs.some(d => d.username === targetId)) {
            knownDialogs.unshift({ username: targetId, display_name: titleText, avatar_url: avatarUrl, online: isOnline });
        }
        selectChat(targetId, titleText, isGlobal ? "Все участники сервера" : (isOnline ? "в сети" : "@" + targetId), isOnline);
        renderSidebar();
    };
    const avaHtml = isGlobal ? "#" : (avatarUrl ? `<img src="${avatarUrl}">` : titleText[0].toUpperCase());
    item.innerHTML = `<div class="chat-info"><div class="avatar ${isGlobal ? 'global' : ''}">${avaHtml}</div><div class="chat-names"><div class="chat-title"></div><div class="chat-sub ${isOnline && !isGlobal ? 'online-text' : ''}"></div></div></div><div class="unread-dot" id="dot-${targetId}"></div>`;
    item.querySelector(".chat-title").textContent = titleText;
    item.querySelector(".chat-sub").textContent = subText;
    return item;
}

async function handleSearch() {
    const q = document.getElementById("search-input").value.trim();
    if (!q) { renderSidebar(); return; }
    const res = await fetch(`/api/users/search?q=${encodeURIComponent(q)}&current=${myUsername}`);
    renderSidebar(await res.json());
}

async function selectChat(targetId, titleText, subText, isOnline = false) {
    activeTarget = targetId;
    document.getElementById("active-chat-title").textContent = titleText;
    const subEl = document.getElementById("active-chat-sub");
    subEl.textContent = subText;
    subEl.className = isOnline && targetId !== "global" ? "online-text" : "";

    const dot = document.getElementById(`dot-${targetId}`);
    if (dot) dot.style.display = "none";

    const messagesDiv = document.getElementById("messages");
    messagesDiv.innerHTML = "";
    const res = await fetch(`/api/history?user=${myUsername}&target=${targetId}`);
    const history = await res.json();
    history.forEach(msg => appendMessage(msg));
}

function appendMessage(data) {
    const messagesDiv = document.getElementById("messages");
    const msgEl = document.createElement("div");
    msgEl.className = data.username === myUsername ? "msg my-msg" : "msg";
    msgEl.innerHTML = `<div class="msg-header"><span class="msg-author"></span><span class="msg-time"></span></div><div class="msg-body"></div>`;
    msgEl.querySelector(".msg-author").textContent = `${data.display_name} (@${data.username})`;
    msgEl.querySelector(".msg-time").textContent = data.timestamp || "";
    msgEl.querySelector(".msg-body").textContent = data.text || "";

    if (data.image_url) {
        const img = document.createElement("img");
        img.src = data.image_url;
        img.className = "msg-img";
        img.onclick = () => window.open(data.image_url, "_blank");
        msgEl.appendChild(img);
    }

    messagesDiv.appendChild(msgEl);
    messagesDiv.scrollTop = messagesDiv.scrollHeight;
}

function connectWS() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${protocol}//${window.location.host}/ws/${myUsername}`);
    ws.onmessage = function(event) {
        const data = JSON.parse(event.data);
        if (data.type === "account_status") {
            if (data.status === "banned") {
                alert("Ваш аккаунт заблокирован администратором.");
                location.reload();

            } else {
                applyAccountStatus(data.status);
            }
            return;
        }

        if (data.type === "presence") {
            const dlg = knownDialogs.find(d => d.username === data.username);
            if (dlg) {
                dlg.online = data.online;
                renderSidebar();
            }
            if (activeTarget === data.username) {
                const subEl = document.getElementById("active-chat-sub");
                subEl.textContent = data.online ? "в сети" : "@" + data.username;
                subEl.className = data.online ? "online-text" : "";
            }
            return;
        }

        let chatPartner = data.target === "global" ? "global" : (data.username === myUsername ? data.target : data.username);
        if (chatPartner !== "global" && !knownDialogs.some(d => d.username === chatPartner)) {
            knownDialogs.unshift({ username: chatPartner, display_name: data.display_name, avatar_url: data.avatar_url || "", online: true });
            renderSidebar();
        }
        if (activeTarget === chatPartner) {
            appendMessage(data);
        } else {
            const dot = document.getElementById(`dot-${chatPartner}`);
            if (dot) dot.style.display = "block";
        }
    };
}

function sendMessage(event) {
    event.preventDefault();
    const input = document.getElementById("message-input");
    if (input.value.trim() && ws) {
        ws.send(JSON.stringify({ target: activeTarget, text: input.value.trim() }));
        input.value = "";
    }
}

async function sendImage(event) {
    const files = event.target.files;
    if (!files || files.length === 0 || !ws) return;
    const formData = new FormData();
    formData.append("file", files[0]);

    const res = await fetch("/api/upload/image", { method: "POST", body: formData });
    const data = await res.json();
    if (res.ok && data.image_url) {
        ws.send(JSON.stringify({ target: activeTarget, text: "", image_url: data.image_url }));
    } else {
        alert(data.detail || "Ошибка загрузки картинки");
    }
    event.target.value = "";
}
