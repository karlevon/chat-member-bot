import json
import os
import re
import csv
import io
import requests
import boto3
from botocore.exceptions import ClientError
from datetime import datetime

# ============================================================
# КОНФИГУРАЦИЯ
# ============================================================

MESSENGER_BOT_TOKEN = os.environ.get("MESSENGER_BOT_TOKEN", "")
MESSENGER_BASE_URL = "https://botapi.messenger.yandex.net/bot/v1"

AWS_ACCESS_KEY = os.environ.get("AWS_ACCESS_KEY", "")
AWS_SECRET_KEY = os.environ.get("AWS_SECRET_KEY", "")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "chat-bot-sessions")

BATCH_SIZE = 500
ADMIN_BATCH_SIZE = 100

# ============================================================
# ХРАНИЛИЩЕ СЕССИЙ (S3)
# ============================================================

def get_s3():
    return boto3.client(
        "s3",
        endpoint_url="https://storage.yandexcloud.net",
        aws_access_key_id=AWS_ACCESS_KEY,
        aws_secret_access_key=AWS_SECRET_KEY,
        region_name="ru-central1"
    )

def get_session(user_id: str) -> dict:
    try:
        s3 = get_s3()
        resp = s3.get_object(Bucket=BUCKET_NAME, Key=f"sessions/{user_id}.json")
        return json.loads(resp["Body"].read().decode("utf-8"))
    except ClientError:
        return {}
    except Exception as e:
        print(f"Ошибка чтения сессии: {e}")
        return {}

def save_session(user_id: str, session: dict):
    try:
        s3 = get_s3()
        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=f"sessions/{user_id}.json",
            Body=json.dumps(session, ensure_ascii=False).encode("utf-8")
        )
    except Exception as e:
        print(f"Ошибка сохранения сессии: {e}")

def delete_session(user_id: str):
    try:
        s3 = get_s3()
        s3.delete_object(Bucket=BUCKET_NAME, Key=f"sessions/{user_id}.json")
    except Exception as e:
        print(f"Ошибка удаления сессии: {e}")

def save_report(user_id: str, report: dict) -> str:
    try:
        s3 = get_s3()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        key = f"reports/{user_id}_{timestamp}.json"
        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=key,
            Body=json.dumps(report, ensure_ascii=False).encode("utf-8")
        )
        return key
    except Exception as e:
        print(f"Ошибка сохранения отчёта: {e}")
        return ""

def get_report(key: str) -> dict:
    try:
        s3 = get_s3()
        resp = s3.get_object(Bucket=BUCKET_NAME, Key=key)
        return json.loads(resp["Body"].read().decode("utf-8"))
    except Exception as e:
        print(f"Ошибка получения отчёта: {e}")
        return {}

# ============================================================
# MESSENGER API
# ============================================================

def messenger_headers():
    return {
        "Authorization": f"OAuth {MESSENGER_BOT_TOKEN}",
        "Content-Type": "application/json"
    }

def send_text(
    text: str,
    chat_id: str = None,
    login: str = None,
    buttons: list = None
):
    url = f"{MESSENGER_BASE_URL}/messages/sendText/"
    payload = {"text": text}

    if chat_id:
        payload["chat_id"] = chat_id
    elif login:
        payload["login"] = login
    else:
        print("Нет chat_id или login")
        return

    if buttons:
        btn_list = []
        for i, btn_text in enumerate(buttons):
            btn_list.append({
                "id": str(i + 1),
                "title": btn_text,
                "directives": [{"type": "send_message", "text": btn_text}]
            })
        payload["suggest_buttons"] = {
            "layout": "false",
            "persist": "true",
            "buttons": btn_list
        }

    print(f"Отправляю: {payload}")
    resp = requests.post(url, headers=messenger_headers(), json=payload)
    print(f"Ответ: {resp.status_code} {resp.text}")
    return resp.json()

def send_file_content(
    content: bytes,
    filename: str,
    chat_id: str = None,
    login: str = None
):
    url = f"{MESSENGER_BASE_URL}/messages/sendFile/"
    data = {}
    if chat_id:
        data["chat_id"] = chat_id
    elif login:
        data["login"] = login
    else:
        return

    files = {"document": (filename, content, "text/csv")}
    headers = {"Authorization": f"OAuth {MESSENGER_BOT_TOKEN}"}

    print(f"Отправляю файл: {filename}")
    resp = requests.post(url, headers=headers, data=data, files=files)
    print(f"Ответ файл: {resp.status_code} {resp.text}")
    return resp.json()

def get_file_content(file_id: str) -> bytes:
    url = f"{MESSENGER_BASE_URL}/messages/getFile/"
    resp = requests.get(
        url,
        headers={"Authorization": f"OAuth {MESSENGER_BOT_TOKEN}"},
        params={"file_id": file_id},
        stream=True
    )
    if resp.status_code == 200:
        return resp.content
    print(f"Ошибка получения файла: {resp.status_code} {resp.text}")
    return b""

def resolve_reply_target(update: dict) -> dict:
    chat = update.get("chat", {})
    chat_type = chat.get("type")
    from_user = update.get("from", {})

    if chat_type in ("group", "channel"):
        return {"chat_id": str(chat["id"])}

    login = from_user.get("login")
    if login:
        return {"login": login}

    return {}

# ============================================================
# MESSENGER CHAT API
# ============================================================

def get_chat_info(chat_id: str) -> dict:
    """Получить информацию о чате и определить его тип"""
    url = f"{MESSENGER_BASE_URL}/chats/getMembers/"
    resp = requests.get(
        url,
        headers=messenger_headers(),
        params={"chat_id": chat_id}
    )
    print(f"getMembers: {resp.status_code} {resp.text}")

    if resp.status_code != 200:
        error = resp.json()
        code = error.get("code", "")
        desc = error.get("description", "Неизвестная ошибка")
        if code in ("resource_not_found", "chat_not_found"):
            return {
                "success": False,
                "error": "Чат не найден. Убедитесь что бот добавлен в чат как администратор."
            }
        return {"success": False, "error": f"Ошибка: {desc}"}

    data = resp.json().get("data", [])

    # Определяем тип чата по ролям
    roles = set(m.get("role", "") for m in data)
    if "subscriber" in roles or "owner" in roles:
        chat_type = "channel"
    else:
        chat_type = "chat"

    return {"success": True, "data": data, "chat_type": chat_type}


def check_user_is_admin(chat_id: str, user_login: str) -> dict:
    print(f"Проверяю права: chat_id={chat_id}, user_login={user_login}")

    result = get_chat_info(chat_id)
    if not result["success"]:
        return {
            "is_admin": False,
            "error": result["error"],
            "chat_type": None
        }

    data = result["data"]
    chat_type = result["chat_type"]

    for member in data:
        member_login = member.get("login", "")
        member_role = member.get("role", "")
        print(f"Участник: {member_login}, роль: {member_role}")

        if member_login.lower() == user_login.lower():
            if member_role in ("admin", "owner"):
                return {
                    "is_admin": True,
                    "error": None,
                    "chat_type": chat_type
                }
            else:
                return {
                    "is_admin": False,
                    "error": "У вас нет прав администратора в этом чате.",
                    "chat_type": chat_type
                }

    return {
        "is_admin": False,
        "error": "Вы не являетесь участником этого чата.",
        "chat_type": chat_type
    }


def update_members(chat_id: str, logins: list, role: str) -> dict:
    url = f"{MESSENGER_BASE_URL}/chats/updateMembers/"
    users_list = [{"login": login} for login in logins]
    payload = {"chat_id": chat_id, role: users_list}

    print(f"updateMembers payload: {payload}")
    resp = requests.post(url, headers=messenger_headers(), json=payload)
    print(f"updateMembers: {resp.status_code} {resp.text}")

    if resp.status_code == 200 and resp.json().get("ok"):
        return {"success": True}

    error = resp.json()
    code = error.get("code", "")
    desc = error.get("description", "Неизвестная ошибка")
    return {"success": False, "error": desc, "code": code}


def process_members_in_batches(chat_id: str, logins: list, role: str) -> dict:
    batch_size = ADMIN_BATCH_SIZE if role == "admins" else BATCH_SIZE

    total = len(logins)
    success_logins = []
    failed_logins = []

    for i in range(0, total, batch_size):
        batch = logins[i:i + batch_size]
        result = update_members(chat_id, batch, role)

        if result["success"]:
            success_logins.extend(batch)
        else:
            code = result.get("code", "")

            if code == "user_not_found" and len(batch) > 1:
                print(f"Батч упал из-за user_not_found, пробуем по одному...")
                for login in batch:
                    single_result = update_members(chat_id, [login], role)
                    if single_result["success"]:
                        success_logins.append(login)
                    else:
                        single_code = single_result.get("code", "")
                        reason = _get_error_reason(
                            single_code,
                            single_result.get("error", "")
                        )
                        failed_logins.append({"login": login, "reason": reason})
            else:
                reason = _get_error_reason(code, result.get("error", ""))
                for login in batch:
                    failed_logins.append({"login": login, "reason": reason})

    return {
        "total": total,
        "success": len(success_logins),
        "errors": len(failed_logins),
        "success_logins": success_logins,
        "failed_logins": failed_logins
    }


def _get_error_reason(code: str, desc: str) -> str:
    reasons = {
        "user_not_found": "Пользователь не найден в организации",
        "chat_not_found": "Чат не найден",
        "permission_denied": "Недостаточно прав",
        "already_member": "Уже является участником",
        "authentication_failed": "Ошибка аутентификации",
    }
    return reasons.get(code, desc or "Неизвестная ошибка")

# ============================================================
# ПАРСИНГ СПИСКА УЧАСТНИКОВ
# ============================================================

def parse_logins(text: str) -> list:
    text = re.sub(r'[;\n\r\t]+', ',', text)
    logins = [l.strip() for l in text.split(',') if l.strip()]
    seen = set()
    unique = []
    for login in logins:
        if login.lower() not in seen:
            seen.add(login.lower())
            unique.append(login)
    return unique


def parse_logins_from_csv(content: bytes) -> list:
    logins = []
    try:
        for encoding in ("utf-8-sig", "utf-8", "cp1251"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            return []

        first_line = text.split('\n')[0]
        delimiter = ','
        for d in (';', ',', '\t'):
            if d in first_line:
                delimiter = d
                break

        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        for row in reader:
            if row:
                value = row[0].strip()
                if value and '@' in value:
                    logins.append(value)
    except Exception as e:
        print(f"Ошибка парсинга CSV: {e}")

    seen = set()
    unique = []
    for login in logins:
        if login.lower() not in seen:
            seen.add(login.lower())
            unique.append(login)
    return unique


def parse_logins_from_xlsx(content: bytes) -> list:
    logins = []
    try:
        import openpyxl
        wb = openpyxl.load_workbook(
            io.BytesIO(content),
            read_only=True,
            data_only=True
        )
        ws = wb.active
        for row in ws.iter_rows(min_col=1, max_col=1, values_only=True):
            value = row[0]
            if value is not None:
                value = str(value).strip()
                if value and '@' in value:
                    logins.append(value)
        wb.close()
    except ImportError:
        print("openpyxl не установлен")
        return []
    except Exception as e:
        print(f"Ошибка парсинга XLSX: {e}")

    seen = set()
    unique = []
    for login in logins:
        if login.lower() not in seen:
            seen.add(login.lower())
            unique.append(login)
    return unique


def generate_csv_report(stats: dict, action: str, chat_id: str) -> bytes:
    output = io.StringIO()
    writer = csv.writer(output)

    action_text = "Удаление" if action == "remove" else "Добавление"
    writer.writerow([f"Отчёт: {action_text} участников"])
    writer.writerow([f"Чат ID: {chat_id}"])
    writer.writerow([f"Дата: {datetime.now().strftime('%d.%m.%Y %H:%M')}"])
    writer.writerow([])
    writer.writerow(["Статистика"])
    writer.writerow(["Всего", stats["total"]])
    writer.writerow(["Успешно", stats["success"]])
    writer.writerow(["Ошибок", stats["errors"]])
    writer.writerow([])

    if stats["success_logins"]:
        writer.writerow(["Успешно обработаны"])
        writer.writerow(["Логин"])
        for login in stats["success_logins"]:
            writer.writerow([login])
        writer.writerow([])

    if stats["failed_logins"]:
        writer.writerow(["Не удалось обработать"])
        writer.writerow(["Логин", "Причина"])
        for item in stats["failed_logins"]:
            writer.writerow([item["login"], item["reason"]])

    return output.getvalue().encode("utf-8-sig")

# ============================================================
# ТЕКСТ ПОДСКАЗКИ ПО ID
# ============================================================

HOW_TO_GET_ID = (
    "💡 Не знаешь ID?\n"
    "1. Добавь меня в нужный чат как администратора\n"
    "2. Напиши в том чате команду /getid\n"
    "3. Я отвечу ID этого чата\n"
    "4. Скопируй ID и вернись сюда"
)

# ============================================================
# КНОПКИ
# ============================================================

MAIN_MENU_BUTTONS = [
    "👥 Добавить участников",
    "❌ Удалить участников"
]
ACTION_BUTTONS = ["👤 Обычные участники", "👑 Администраторы", "◀️ Назад"]
CONFIRM_BUTTONS = ["✅ Подтвердить", "◀️ Назад"]
BACK_BUTTON = ["◀️ Назад"]
INPUT_METHOD_BUTTONS = ["✏️ Ввести вручную", "📎 Загрузить файл", "◀️ Назад"]
REPORT_BUTTONS = ["📊 Скачать отчёт CSV", "🏠 Главное меню"]

# ============================================================
# ГЛАВНОЕ МЕНЮ
# ============================================================

def show_main_menu(reply_to, user_name: str = ""):
    greeting = f"👋 Привет, {user_name}!\n\n" if user_name else ""
    send_text(
        f"{greeting}"
        "Я помогу управлять участниками чатов и каналов "
        "в Яндекс Мессенджере.\n\n"
        "⚠️ Для работы бот должен быть добавлен в чат как администратор.\n\n"
        "Выбери действие:",
        buttons=MAIN_MENU_BUTTONS,
        **reply_to
    )

# ============================================================
# ОБРАБОТКА КОМАНД
# ============================================================

def cmd_get_id(reply_to, chat_id: str):
    send_text(
        f"📋 ID этого чата:\n\n"
        f"{chat_id}\n\n"
        "Скопируй этот ID для использования в боте.",
        **reply_to
    )

def cmd_add_members(reply_to, user_id):
    session = {
        "step": "waiting_chat_id",
        "action": "add",
        "task_data": {},
        "reply_to": reply_to
    }
    save_session(user_id, session)
    send_text(
        "👥 Добавление участников\n\n"
        "Введите ID чата или канала:\n\n"
        "Формат: 0/0/xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx\n\n"
        f"{HOW_TO_GET_ID}",
        buttons=BACK_BUTTON,
        **reply_to
    )

def cmd_remove_members(reply_to, user_id):
    session = {
        "step": "waiting_chat_id",
        "action": "remove",
        "task_data": {},
        "reply_to": reply_to
    }
    save_session(user_id, session)
    send_text(
        "❌ Удаление участников\n\n"
        "Введите ID чата или канала:\n\n"
        "Формат: 0/0/xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx\n\n"
        f"{HOW_TO_GET_ID}",
        buttons=BACK_BUTTON,
        **reply_to
    )

# ============================================================
# ДИАЛОГ
# ============================================================

def handle_dialog(reply_to, user_id, user_login, text, session, update=None):
    step = session["step"]
    action = session.get("action", "add")
    task_data = session["task_data"]

    # Кнопка назад
    if text == "◀️ Назад":
        delete_session(user_id)
        show_main_menu(reply_to)
        return

    # Главное меню из отчёта
    if text == "🏠 Главное меню":
        delete_session(user_id)
        show_main_menu(reply_to)
        return

    # Скачать отчёт
    if text == "📊 Скачать отчёт CSV":
        report_key = task_data.get("report_key", "")
        if report_key:
            report = get_report(report_key)
            if report:
                stats = report.get("stats", {})
                action_r = report.get("action", "add")
                chat_id = report.get("chat_id", "")
                csv_content = generate_csv_report(stats, action_r, chat_id)
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"report_{timestamp}.csv"
                send_file_content(csv_content, filename, **reply_to)
                send_text(
                    "📊 Отчёт отправлен файлом.",
                    buttons=MAIN_MENU_BUTTONS,
                    **reply_to
                )
                delete_session(user_id)
                return
        send_text("❌ Отчёт не найден.", buttons=MAIN_MENU_BUTTONS, **reply_to)
        delete_session(user_id)
        return

    # Шаг 1: Ввод ID чата
    if step == "waiting_chat_id":
        chat_id = text.strip().strip('`').strip()
        print(f"Очищенный chat_id: {chat_id}")

        send_text("⏳ Проверяю права доступа...", **reply_to)

        check = check_user_is_admin(chat_id, user_login)

        if not check["is_admin"]:
            send_text(
                f"❌ {check['error']}\n\n"
                "Попробуйте другой ID или убедитесь что:\n"
                "• Бот добавлен в чат как администратор\n"
                "• Вы являетесь администратором этого чата",
                buttons=BACK_BUTTON,
                **reply_to
            )
            return

        task_data["chat_id"] = chat_id
        chat_type = check.get("chat_type", "chat")
        task_data["chat_type"] = chat_type
        print(f"Тип чата: {chat_type}, ID: {chat_id}")

        if action == "remove":
            session["step"] = "waiting_input_method"
            save_session(user_id, session)
            send_text(
                f"✅ Права подтверждены!\n"
                f"🆔 {chat_id}\n\n"
                "Как хотите ввести список участников для удаления?",
                buttons=INPUT_METHOD_BUTTONS,
                **reply_to
            )
        else:
            if chat_type == "channel":
                task_data["role"] = "subscribers"
                session["step"] = "waiting_input_method"
                save_session(user_id, session)
                send_text(
                    f"✅ Права подтверждены!\n"
                    f"🆔 {chat_id}\n"
                    f"📢 Тип: Канал\n\n"
                    "Как хотите ввести список подписчиков?",
                    buttons=INPUT_METHOD_BUTTONS,
                    **reply_to
                )
            else:
                session["step"] = "waiting_role"
                save_session(user_id, session)
                send_text(
                    f"✅ Права подтверждены!\n"
                    f"🆔 {chat_id}\n"
                    f"💬 Тип: Чат\n\n"
                    "С какой ролью добавить участников?",
                    buttons=ACTION_BUTTONS,
                    **reply_to
                )

    # Шаг 2: Роль участника
    elif step == "waiting_role":
        role_map = {
            "👤 обычные участники": "members",
            "👑 администраторы": "admins",
        }
        role = role_map.get(text.lower())

        if not role:
            send_text("Выберите роль:", buttons=ACTION_BUTTONS, **reply_to)
            return

        task_data["role"] = role
        session["step"] = "waiting_input_method"
        save_session(user_id, session)

        chat_id = task_data.get("chat_id", "")
        limit_note = (
            "⚠️ Максимум 100 администраторов за раз"
            if role == "admins"
            else "⚠️ Максимум 500 участников за раз"
        )

        send_text(
            f"🆔 {chat_id}\n\n"
            f"{limit_note}\n\n"
            "Как хотите ввести список участников?",
            buttons=INPUT_METHOD_BUTTONS,
            **reply_to
        )

    # Шаг 3: Способ ввода
    elif step == "waiting_input_method":
        chat_id = task_data.get("chat_id", "")

        if text == "✏️ Ввести вручную":
            session["step"] = "waiting_users_text"
            save_session(user_id, session)
            role = task_data.get("role", "members")
            limit_note = (
                "⚠️ Максимум 100 за раз"
                if role == "admins"
                else "⚠️ Максимум 500 за раз"
            )
            send_text(
                f"🆔 {chat_id}\n\n"
                "Введите логины участников.\n\n"
                "Можно через запятую, точку с запятой или с новой строки:\n"
                "user1@yandex.ru, user2@yandex.ru\n\n"
                f"{limit_note}",
                buttons=BACK_BUTTON,
                **reply_to
            )

        elif text == "📎 Загрузить файл":
            session["step"] = "waiting_file"
            save_session(user_id, session)
            send_text(
                f"🆔 {chat_id}\n\n"
                "Отправьте файл .csv или .xlsx\n\n"
                "Требования к файлу:\n"
                "• Первый столбец — логины пользователей\n"
                "• Формат: user@yandex.ru\n"
                "• Заголовок не обязателен",
                buttons=BACK_BUTTON,
                **reply_to
            )
        else:
            send_text(
                "Выберите способ ввода:",
                buttons=INPUT_METHOD_BUTTONS,
                **reply_to
            )

    # Шаг 4а: Ввод участников текстом
    elif step == "waiting_users_text":
        logins = parse_logins(text)
        _process_logins(reply_to, user_id, session, task_data, action, logins)

    # Шаг 4б: Ожидание файла
    elif step == "waiting_file":
        chat_id = task_data.get("chat_id", "")
        send_text(
            f"🆔 {chat_id}\n\n"
            "Пожалуйста, отправьте файл .csv или .xlsx",
            buttons=BACK_BUTTON,
            **reply_to
        )

    # Шаг 5: Подтверждение
    elif step == "confirm":
        chat_id = task_data.get("chat_id", "")

        if text == "✅ Подтвердить":
            logins = task_data["logins"]
            role = task_data.get("role", "members")

            max_count = ADMIN_BATCH_SIZE if role == "admins" else BATCH_SIZE
            skipped_logins = []

            if len(logins) > max_count:
                skipped_logins = logins[max_count:]
                logins = logins[:max_count]
                send_text(
                    f"⚠️ В списке {len(logins) + len(skipped_logins)} участников.\n"
                    f"Обрабатываю первые {max_count}, "
                    f"остальные {len(skipped_logins)} — пропущены из-за превышения лимита.",
                    **reply_to
                )

            send_text(
                f"⏳ Обрабатываю {len(logins)} участников...",
                **reply_to
            )

            role_key = "remove" if action == "remove" else role
            stats = process_members_in_batches(chat_id, logins, role_key)

            # Добавляем пропущенных в failed
            for login in skipped_logins:
                stats["failed_logins"].append({
                    "login": login,
                    "reason": f"Превышен лимит ({max_count} за раз)"
                })
                stats["errors"] += 1
                stats["total"] += 1

            # Сохраняем отчёт
            report = {
                "action": action,
                "chat_id": chat_id,
                "role": role,
                "stats": stats,
                "timestamp": datetime.now().isoformat()
            }
            report_key = save_report(user_id, report)
            task_data["report_key"] = report_key
            session["step"] = "show_report"
            save_session(user_id, session)

            _send_result(reply_to, stats, action, chat_id)

        else:
            chat_id = task_data.get("chat_id", "")
            send_text(
                f"🆔 {chat_id}\n\n"
                "Подтвердите или вернитесь назад:",
                buttons=CONFIRM_BUTTONS,
                **reply_to
            )

    # Шаг 6: Показ отчёта
    elif step == "show_report":
        send_text(
            "Выбери действие:",
            buttons=REPORT_BUTTONS,
            **reply_to
        )


def _process_logins(reply_to, user_id, session, task_data, action, logins):
    chat_id = task_data.get("chat_id", "")
    role = task_data.get("role", "members")
    max_count = ADMIN_BATCH_SIZE if role == "admins" else BATCH_SIZE

    if not logins:
        send_text(
            f"🆔 {chat_id}\n\n"
            "⚠️ Не удалось распознать логины.\n\n"
            "Введите логины через запятую:\n"
            "user1@yandex.ru, user2@yandex.ru",
            buttons=BACK_BUTTON,
            **reply_to
        )
        return

    task_data["logins"] = logins
    session["step"] = "confirm"
    save_session(user_id, session)

    action_text = "удалить" if action == "remove" else "добавить"
    role_text = {
        "members": "обычные участники",
        "admins": "администраторы",
        "subscribers": "подписчики",
    }.get(role, role)

    limit_warning = ""
    if len(logins) > max_count:
        limit_warning = (
            f"\n⚠️ В списке {len(logins)} участников, лимит {max_count}.\n"
            f"Будут обработаны первые {max_count}, "
            f"остальные {len(logins) - max_count} — пропущены.\n"
        )

    preview_logins = logins[:10]
    more_count = len(logins) - 10
    logins_preview = "\n".join(f"• {l}" for l in preview_logins)
    if more_count > 0:
        logins_preview += f"\n...и ещё {more_count}"

    send_text(
        f"📋 Проверьте данные:\n\n"
        f"🆔 Чат: {chat_id}\n"
        f"📌 Действие: {action_text}\n"
        f"👤 Роль: {role_text}\n"
        f"👥 Количество: {len(logins)}\n"
        f"{limit_warning}\n"
        f"Участники:\n{logins_preview}\n\n"
        f"Подтвердить?",
        buttons=CONFIRM_BUTTONS,
        **reply_to
    )


def _send_result(reply_to, stats, action, chat_id):
    action_text = "удалено" if action == "remove" else "добавлено"

    result_text = (
        f"📊 Итог операции\n"
        f"🆔 Чат: {chat_id}\n\n"
        f"👥 Всего: {stats['total']}\n"
        f"✅ Успешно {action_text}: {stats['success']}\n"
        f"❌ Ошибок: {stats['errors']}\n"
    )

    if stats["success_logins"]:
        success_preview = stats["success_logins"][:10]
        more = len(stats["success_logins"]) - 10
        success_list = "\n".join(f"✅ {l}" for l in success_preview)
        if more > 0:
            success_list += f"\n...и ещё {more}"
        result_text += f"\nУспешно обработаны:\n{success_list}\n"

    if stats["failed_logins"]:
        failed_preview = stats["failed_logins"][:10]
        more = len(stats["failed_logins"]) - 10
        failed_list = "\n".join(
            f"❌ {item['login']} — {item['reason']}"
            for item in failed_preview
        )
        if more > 0:
            failed_list += f"\n...и ещё {more}"
        result_text += f"\nНе удалось обработать:\n{failed_list}\n"

    result_text += "\nДля полного отчёта нажмите 📊 Скачать отчёт CSV"

    send_text(result_text, buttons=REPORT_BUTTONS, **reply_to)


def handle_file(reply_to, user_id, update, session):
    file_info = update.get("file", {})
    file_id = file_info.get("id", "")
    file_name = file_info.get("name", "").lower()

    task_data = session["task_data"]
    chat_id = task_data.get("chat_id", "")
    action = session.get("action", "add")

    if not file_id:
        send_text(
            f"🆔 {chat_id}\n\n"
            "❌ Не удалось получить файл. Попробуйте ещё раз.",
            buttons=BACK_BUTTON,
            **reply_to
        )
        return

    if not (file_name.endswith(".csv") or file_name.endswith(".xlsx")):
        send_text(
            f"🆔 {chat_id}\n\n"
            "❌ Поддерживаются только файлы .csv и .xlsx\n\n"
            "Отправьте файл нужного формата:",
            buttons=BACK_BUTTON,
            **reply_to
        )
        return

    send_text("⏳ Читаю файл...", **reply_to)

    content = get_file_content(file_id)
    if not content:
        send_text(
            f"🆔 {chat_id}\n\n"
            "❌ Не удалось скачать файл. Попробуйте ещё раз.",
            buttons=BACK_BUTTON,
            **reply_to
        )
        return

    if file_name.endswith(".csv"):
        logins = parse_logins_from_csv(content)
    else:
        logins = parse_logins_from_xlsx(content)

    if not logins:
        send_text(
            f"🆔 {chat_id}\n\n"
            "❌ Не удалось найти логины в файле.\n\n"
            "Убедитесь что:\n"
            "• Логины находятся в первом столбце\n"
            "• Формат: user@yandex.ru",
            buttons=BACK_BUTTON,
            **reply_to
        )
        return

    send_text(f"✅ Найдено {len(logins)} логинов в файле.", **reply_to)
    _process_logins(reply_to, user_id, session, task_data, action, logins)

# ============================================================
# ГЛАВНЫЙ ОБРАБОТЧИК
# ============================================================

def process_update(update: dict):
    print(f"Обрабатываю: {update}")

    reply_to = resolve_reply_target(update)
    if not reply_to:
        print("Не удалось определить получателя")
        return

    from_user = update.get("from", {})
    user_id = str(from_user.get("id", from_user.get("login", "")))
    user_name = from_user.get("display_name", from_user.get("login", "друг"))
    user_login = from_user.get("login", "")
    text = update.get("text", "").strip() if update.get("text") else ""

    chat = update.get("chat", {})
    chat_type = chat.get("type", "private")
    chat_id = str(chat.get("id", ""))

    print(f"user_id: {user_id}, login: {user_login}, text: '{text}', chat_type: {chat_type}")

    # Команда /getid в группе
    if text == "/getid" and chat_type in ("group", "channel"):
        cmd_get_id(reply_to, chat_id)
        return

    # В группе только /getid
    if chat_type in ("group", "channel"):
        if text:
            send_text(
                "Для управления участниками напишите мне в личные сообщения.",
                **reply_to
            )
        return

    # Личная переписка

    # Кнопки главного меню
    if text == "👥 Добавить участников":
        delete_session(user_id)
        cmd_add_members(reply_to, user_id)
        return

    if text == "❌ Удалить участников":
        delete_session(user_id)
        cmd_remove_members(reply_to, user_id)
        return

    # Обработка файла
    session = get_session(user_id)
    file_info = update.get("file")

    if file_info and session and session.get("step") == "waiting_file":
        handle_file(reply_to, user_id, update, session)
        return

    # Текстовый диалог
    if text:
        if session:
            handle_dialog(reply_to, user_id, user_login, text, session, update)
        else:
            # Любое сообщение — показываем главное меню
            show_main_menu(reply_to, user_name)
    else:
        # Пустое сообщение или файл не в нужном шаге
        if not file_info:
            show_main_menu(reply_to, user_name)

# ============================================================
# ТОЧКА ВХОДА
# ============================================================

def handler(event, context):
    print("=== HANDLER CALLED ===")
    try:
        body = event.get("body", "{}")
        if isinstance(body, str):
            data = json.loads(body)
        else:
            data = body

        updates = data.get("updates", [])
        print(f"Updates: {len(updates)}")

        for update in updates:
            try:
                process_update(update)
            except Exception as e:
                print(f"Ошибка update: {e}")

        return {"statusCode": 200, "body": json.dumps({"status": "ok"})}

    except Exception as e:
        print(f"Критическая ошибка: {e}")
        return {
            "statusCode": 200,
            "body": json.dumps({"status": "error", "error": str(e)})
        }