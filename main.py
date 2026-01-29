import asyncio
import logging
import os
import sys
from typing import Optional, Dict, List
from dataclasses import dataclass

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, ReplyKeyboardMarkup,
    KeyboardButton, ReplyKeyboardRemove, FSInputFile
)
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties

# ========== НАСТРОЙКА ДЛЯ CLOUD RUN ==========
# Cloud Run требует HTTP сервер на порту 8080
import threading
import time
from http.server import HTTPServer, BaseHTTPRequestHandler


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/health':
            self.send_response(200)
            self.send_header('Content-type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'OK')
        elif self.path == '/':
            self.send_response(200)
            self.send_header('Content-type', 'text/html')
            self.end_headers()
            self.wfile.write(b'<html><body><h1>🤖 Telegram Bot is running on Google Cloud Run!</h1></body></html>')
        else:
            self.send_response(404)
            self.end_headers()


def run_health_server():
    """Запускает HTTP сервер для проверки здоровья Cloud Run"""
    server = HTTPServer(('0.0.0.0', 8080), HealthHandler)
    print("🌐 Health server started on port 8080")
    server.serve_forever()


# Запускаем HTTP сервер в отдельном потоке
health_server_thread = threading.Thread(target=run_health_server, daemon=True)
health_server_thread.start()
# ========== КОНЕЦ НАСТРОЕК CLOUD RUN ==========

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)


# Структуры данных
@dataclass
class Film:
    code: str
    title: str
    photo_path: str


@dataclass
class Channel:
    channel_id: str
    channel_name: str
    channel_username: str


class Storage:
    def __init__(self):
        self.films: Dict[str, Film] = {}
        self.channels: List[Channel] = []
        self.subscription_required = True
        self.admin_id: Optional[int] = None

    def add_film(self, code: str, title: str, photo_path: str):
        self.films[code] = Film(code=code, title=title, photo_path=photo_path)

    def remove_film(self, code: str):
        if code in self.films:
            del self.films[code]

    def add_channel(self, channel_id: str, channel_name: str):
        if channel_id.startswith('@'):
            username = channel_id[1:]
        else:
            username = channel_id

        self.channels.append(Channel(
            channel_id=channel_id,
            channel_name=channel_name,
            channel_username=username
        ))

    def remove_channel(self, channel_id: str):
        self.channels = [c for c in self.channels if c.channel_id != channel_id]

    def get_film(self, code: str) -> Optional[Film]:
        return self.films.get(code)


storage = Storage()


# FSM состояния для админки
class AdminStates(StatesGroup):
    waiting_for_film_code = State()
    waiting_for_film_title = State()
    waiting_for_film_photo = State()
    waiting_for_channel_id = State()
    waiting_for_channel_name = State()


# Роутер
router = Router()


# Функция проверки подписки
async def check_subscription(user_id: int, bot: Bot) -> bool:
    if not storage.subscription_required or not storage.channels:
        return True

    for channel in storage.channels:
        try:
            if channel.channel_id.startswith('@'):
                chat_id = channel.channel_id
            else:
                chat_id = int(channel.channel_id) if channel.channel_id.lstrip('-').isdigit() else channel.channel_id

            member = await bot.get_chat_member(chat_id=chat_id, user_id=user_id)

            if member.status in ["left", "kicked", "restricted"]:
                logger.info(f"Пользователь {user_id} не подписан на {channel.channel_name}")
                return False

        except Exception as e:
            logger.error(f"Ошибка проверки подписки на канал {channel.channel_id}: {e}")
            return False

    return True


# Клавиатура для подписки
def get_subscription_keyboard() -> Optional[InlineKeyboardMarkup]:
    if not storage.channels:
        return None

    keyboard = []
    for channel in storage.channels:
        if channel.channel_id.startswith('@'):
            username = channel.channel_id[1:]
        else:
            username = channel.channel_username

        keyboard.append([InlineKeyboardButton(
            text=f"📢 Подписаться: {channel.channel_name}",
            url=f"https://t.me/{username}"
        )])

    keyboard.append([InlineKeyboardButton(
        text="✅ Я подписался, проверить",
        callback_data="check_subscription"
    )])

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


# Главное меню админа
def get_admin_keyboard() -> ReplyKeyboardMarkup:
    subscription_text = f"{'❌' if storage.subscription_required else '✅'} Подписка: {'ВКЛ' if storage.subscription_required else 'ВЫКЛ'}"

    keyboard = [
        [KeyboardButton(text="➕ Добавить фильм")],
        [KeyboardButton(text="📺 Добавить канал")],
        [KeyboardButton(text=subscription_text)],
        [KeyboardButton(text="🎬 Список фильмов"), KeyboardButton(text="📢 Список каналов")],
        [KeyboardButton(text="🗑 Удалить фильм"), KeyboardButton(text="🗑 Удалить канал")],
        [KeyboardButton(text="🔙 Выход из админки")]
    ]
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)


# ========== ОСНОВНЫЕ ОБРАБОТЧИКИ ==========

# Команда старт
@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot, state: FSMContext):
    await state.clear()

    if message.text == "/start admin" and storage.admin_id is None:
        storage.admin_id = message.from_user.id
        await message.answer(
            "🔐 Вы назначены администратором!\n"
            "Используйте /admin для входа в админ-панель.",
            reply_markup=ReplyKeyboardRemove()
        )
        return

    if message.from_user.id == storage.admin_id:
        await message.answer(
            "🎬 Добро пожаловать в админ-панель бота!\n"
            "Используйте /admin для управления.",
            reply_markup=ReplyKeyboardRemove()
        )
        return

    if storage.subscription_required and storage.channels:
        if not await check_subscription(message.from_user.id, bot):
            keyboard = get_subscription_keyboard()
            if keyboard:
                await message.answer(
                    "📢 <b>Для использования бота необходимо подписаться на наши каналы!</b>\n\n"
                    "После подписки нажмите кнопку '✅ Я подписался, проверить'",
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard
                )
                return

    await message.answer(
        "🎬 <b>Добро пожаловать в бот поиска фильмов!</b>\n\n"
        "Введите код фильма чтобы получить информацию о нем.",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardRemove()
    )


# Проверка подписки
@router.callback_query(F.data == "check_subscription")
async def check_subscription_callback(callback: CallbackQuery, bot: Bot):
    if await check_subscription(callback.from_user.id, bot):
        await callback.message.edit_text(
            "✅ <b>Отлично! Вы подписаны на все каналы.</b>\n\n"
            "Теперь вы можете искать фильмы.\n\n"
            "Введите код фильма чтобы получить информацию о нем.",
            parse_mode=ParseMode.HTML
        )
        await callback.answer()
    else:
        keyboard = get_subscription_keyboard()
        await callback.message.edit_text(
            "❌ <b>Вы не подписаны на все каналы!</b>\n\n"
            "Пожалуйста, подпишитесь на каналы ниже и нажмите кнопку проверки еще раз.",
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard
        )
        await callback.answer("Вы не подписаны на все каналы!", show_alert=True)


# Админская команда
@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if message.from_user.id != storage.admin_id:
        await message.answer("⛔ У вас нет доступа к админ-панели!")
        return

    await message.answer(
        "⚙️ <b>Админ-панель</b>\n\n"
        "Выберите действие:",
        parse_mode=ParseMode.HTML,
        reply_markup=get_admin_keyboard()
    )


# ========== АДМИНСКИЕ КНОПКИ ==========

@router.message(F.text == "➕ Добавить фильм")
async def add_film_start(message: Message, state: FSMContext):
    if message.from_user.id != storage.admin_id:
        return

    await message.answer(
        "📝 <b>Введите код для нового фильма:</b>\n\n"
        "Например: 12345",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardRemove()
    )
    await state.set_state(AdminStates.waiting_for_film_code)


@router.message(F.text == "📺 Добавить канал")
async def add_channel_start(message: Message, state: FSMContext):
    if message.from_user.id != storage.admin_id:
        return

    await message.answer(
        "📢 <b>Введите данные канала для подписки:</b>\n\n"
        "1. <b>ID канала</b> (например: @channel_name или -1001234567890)\n"
        "2. <b>Название канала</b> (как будет отображаться пользователям)\n\n"
        "Сначала введите ID канала:",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardRemove()
    )
    await state.set_state(AdminStates.waiting_for_channel_id)


@router.message(F.text.contains("Подписка:"))
async def toggle_subscription_button(message: Message):
    if message.from_user.id != storage.admin_id:
        return

    storage.subscription_required = not storage.subscription_required
    status = "ВКЛ" if storage.subscription_required else "ВЫКЛ"

    await message.answer(
        f"✅ <b>Подписка на каналы теперь {'требуется' if storage.subscription_required else 'не требуется'}!</b>\n"
        f"Статус: {status}",
        parse_mode=ParseMode.HTML,
        reply_markup=get_admin_keyboard()
    )


# ========== FSM ДЛЯ ДОБАВЛЕНИЯ ФИЛЬМА ==========

@router.message(AdminStates.waiting_for_film_code)
async def process_film_code(message: Message, state: FSMContext):
    if message.from_user.id != storage.admin_id:
        await state.clear()
        return

    code = message.text.strip()

    if storage.get_film(code):
        await message.answer("❌ Фильм с таким кодом уже существует! Введите другой код:")
        return

    await state.update_data(film_code=code)
    await message.answer("📝 Теперь введите название фильма:")
    await state.set_state(AdminStates.waiting_for_film_title)


@router.message(AdminStates.waiting_for_film_title)
async def process_film_title(message: Message, state: FSMContext):
    if message.from_user.id != storage.admin_id:
        await state.clear()
        return

    title = message.text.strip()
    await state.update_data(film_title=title)
    await message.answer("📷 Теперь отправьте постер фильма (фото):")
    await state.set_state(AdminStates.waiting_for_film_photo)


@router.message(AdminStates.waiting_for_film_photo, F.photo)
async def process_film_photo(message: Message, state: FSMContext, bot: Bot):
    if message.from_user.id != storage.admin_id:
        await state.clear()
        return

    data = await state.get_data()
    code = data.get('film_code', 'unknown')
    title = data.get('film_title', 'Без названия')

    # Сохраняем фото
    photo = message.photo[-1]
    file_id = photo.file_id
    file = await bot.get_file(file_id)
    file_path = f"films/{code}.jpg"

    # Создаем папку если нет
    os.makedirs("films", exist_ok=True)

    await bot.download_file(file.file_path, file_path)

    # Добавляем фильм в хранилище
    storage.add_film(code, title, file_path)

    await message.answer(
        f"✅ <b>Фильм успешно добавлен!</b>\n\n"
        f"Код: <code>{code}</code>\n"
        f"Название: {title}",
        parse_mode=ParseMode.HTML,
        reply_markup=get_admin_keyboard()
    )
    await state.clear()


# ========== FSM ДЛЯ ДОБАВЛЕНИЯ КАНАЛА ==========

@router.message(AdminStates.waiting_for_channel_id)
async def process_channel_id(message: Message, state: FSMContext):
    if message.from_user.id != storage.admin_id:
        await state.clear()
        return

    channel_id = message.text.strip()

    if not channel_id.startswith('@') and not channel_id.startswith('-'):
        await message.answer("❌ ID канала должен начинаться с @ или -100. Введите правильно:")
        return

    await state.update_data(channel_id=channel_id)
    await message.answer("📝 Теперь введите название канала (как будет отображаться пользователям):")
    await state.set_state(AdminStates.waiting_for_channel_name)


@router.message(AdminStates.waiting_for_channel_name)
async def process_channel_name(message: Message, state: FSMContext):
    if message.from_user.id != storage.admin_id:
        await state.clear()
        return

    data = await state.get_data()
    channel_id = data.get('channel_id', '')
    channel_name = message.text.strip()

    if not channel_id:
        await message.answer("❌ Ошибка! Начните добавление канала заново.")
        await state.clear()
        return

    storage.add_channel(channel_id, channel_name)

    await message.answer(
        f"✅ <b>Канал успешно добавлен!</b>\n\n"
        f"ID: <code>{channel_id}</code>\n"
        f"Название: {channel_name}",
        parse_mode=ParseMode.HTML,
        reply_markup=get_admin_keyboard()
    )
    await state.clear()


# ========== ДРУГИЕ АДМИНСКИЕ ФУНКЦИИ ==========

@router.message(F.text == "🎬 Список фильмов")
async def list_films(message: Message):
    if message.from_user.id != storage.admin_id:
        return

    if not storage.films:
        await message.answer("📭 Список фильмов пуст!")
        return

    films_list = "\n".join([f"🔢 <code>{code}</code>: {film.title}" for code, film in storage.films.items()])
    await message.answer(f"🎬 <b>Список фильмов:</b>\n\n{films_list}", parse_mode=ParseMode.HTML)


@router.message(F.text == "📢 Список каналов")
async def list_channels(message: Message):
    if message.from_user.id != storage.admin_id:
        return

    if not storage.channels:
        await message.answer("📭 Список каналов пуст!")
        return

    channels_list = "\n".join([f"📢 {c.channel_name} (<code>{c.channel_id}</code>)" for c in storage.channels])
    await message.answer(f"📢 <b>Список каналов для подписки:</b>\n\n{channels_list}", parse_mode=ParseMode.HTML)


@router.message(F.text == "🗑 Удалить фильм")
async def remove_film_start(message: Message):
    if message.from_user.id != storage.admin_id:
        return

    if not storage.films:
        await message.answer("📭 Нет фильмов для удаления!")
        return

    keyboard = []
    for code in storage.films.keys():
        keyboard.append([InlineKeyboardButton(text=f"❌ {code}", callback_data=f"remove_film_{code}")])

    keyboard.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_admin")])

    await message.answer(
        "🗑 <b>Выберите фильм для удаления:</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard)
    )


@router.callback_query(F.data.startswith("remove_film_"))
async def remove_film_callback(callback: CallbackQuery):
    if callback.from_user.id != storage.admin_id:
        return

    film_code = callback.data.replace("remove_film_", "")

    if film_code in storage.films:
        storage.remove_film(film_code)
        await callback.message.edit_text(f"✅ Фильм с кодом <code>{film_code}</code> удален!", parse_mode=ParseMode.HTML)
    else:
        await callback.message.edit_text("❌ Фильм не найден!")

    await callback.answer()


@router.message(F.text == "🗑 Удалить канал")
async def remove_channel_start(message: Message):
    if message.from_user.id != storage.admin_id:
        return

    if not storage.channels:
        await message.answer("📭 Нет каналов для удаления!")
        return

    keyboard = []
    for channel in storage.channels:
        keyboard.append([InlineKeyboardButton(
            text=f"❌ {channel.channel_name}",
            callback_data=f"remove_channel_{channel.channel_id}"
        )])

    keyboard.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_admin")])

    await message.answer(
        "🗑 <b>Выберите канал для удаления:</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard)
    )


@router.callback_query(F.data.startswith("remove_channel_"))
async def remove_channel_callback(callback: CallbackQuery):
    if callback.from_user.id != storage.admin_id:
        return

    channel_id = callback.data.replace("remove_channel_", "")
    storage.remove_channel(channel_id)
    await callback.message.edit_text(f"✅ Канал удален!")
    await callback.answer()


@router.callback_query(F.data == "back_to_admin")
async def back_to_admin(callback: CallbackQuery):
    if callback.from_user.id != storage.admin_id:
        return

    await callback.message.edit_text(
        "⚙️ <b>Админ-панель</b>\n\n"
        "Выберите действие:",
        parse_mode=ParseMode.HTML,
        reply_markup=get_admin_keyboard()
    )
    await callback.answer()


@router.message(F.text == "🔙 Выход из админки")
async def exit_admin(message: Message):
    if message.from_user.id != storage.admin_id:
        return

    await message.answer(
        "🔓 <b>Вы вышли из админ-панели.</b>\n\n"
        "Теперь вы можете искать фильмы.",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardRemove()
    )


# ========== ПОИСК ФИЛЬМОВ ==========

@router.message(F.text)
async def search_film(message: Message, bot: Bot, state: FSMContext):
    # ЕСЛИ ПОЛЬЗОВАТЕЛЬ В СОСТОЯНИИ FSM - ПРОПУСКАЕМ
    current_state = await state.get_state()
    if current_state:
        return

    user_id = message.from_user.id
    text = message.text.strip()

    # АДМИНУ ВСЕГДА РАЗРЕШАЕМ
    if user_id == storage.admin_id:
        # Админ может искать фильмы
        pass
    else:
        # ПРОВЕРКА ПОДПИСКИ ДЛЯ ОБЫЧНЫХ ПОЛЬЗОВАТЕЛЕЙ
        if storage.subscription_required and storage.channels:
            if not await check_subscription(user_id, bot):
                keyboard = get_subscription_keyboard()
                if keyboard:
                    await message.answer(
                        "❌ <b>Для поиска фильмов необходимо подписаться на наши каналы!</b>\n\n"
                        "После подписки нажмите кнопку '✅ Я подписался, проверить'",
                        parse_mode=ParseMode.HTML,
                        reply_markup=keyboard
                    )
                    return

    # ПОИСК ФИЛЬМА
    film = storage.get_film(text)

    if film:
        try:
            await bot.send_photo(
                chat_id=message.chat.id,
                photo=FSInputFile(film.photo_path),
                caption=f"🎬 <b>{film.title}</b>\n\n"
                        f"🔢 Код: <code>{film.code}</code>",
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            logger.error(f"Ошибка отправки фото: {e}")
            await message.answer(
                f"🎬 <b>{film.title}</b>\n\n"
                f"🔢 Код: <code>{film.code}</code>\n\n"
                f"❌ Ошибка загрузки изображения",
                parse_mode=ParseMode.HTML
            )
    else:
        await message.answer(
            "❌ Фильм с таким кодом не найден.\n"
            "Проверьте правильность кода и попробуйте еще раз."
        )


# ========== ОСНОВНАЯ ФУНКЦИЯ ==========

async def main():
    # ========== КРИТИЧЕСКИЕ ИЗМЕНЕНИЯ ДЛЯ CLOUD RUN ==========
    # Получаем токен из переменных окружения Cloud Run
    BOT_TOKEN = os.environ.get("BOT_TOKEN")

    if not BOT_TOKEN:
        # Если нет в окружении, используем дефолтный (для локального теста)
        BOT_TOKEN = "8522747886:AAE_Lgn4XxPDq0wJajb6_G8qiY6RNwdJz5c"
        logger.warning("⚠️  Использую дефолтный токен. Для продакшена установи переменную окружения BOT_TOKEN")

    logger.info(f"✅ Токен получен (первые 10 символов): {BOT_TOKEN[:10]}...")
    # ========== КОНЕЦ ИЗМЕНЕНИЙ ==========

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    # Создаем папку для фильмов если её нет
    os.makedirs("films", exist_ok=True)

    print("=" * 60)
    print("🤖 ТЕЛЕГРАМ БОТ ЗАПУЩЕН НА GOOGLE CLOUD RUN")
    print("=" * 60)
    print("🌐 Health check доступен по: http://0.0.0.0:8080/health")
    print("📡 Бот ожидает сообщений...")
    print("\n📢 Инструкция:")
    print("1. Открой Telegram -> найдите своего бота")
    print("2. Напишите: /start admin (стать админом)")
    print("3. Потом: /admin (войти в админку)")
    print("4. Добавляйте фильмы через кнопки")
    print("=" * 60)

    # Удаляем старые вебхуки если были
    await bot.delete_webhook(drop_pending_updates=True)

    # Запускаем polling
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        # Добавляем асинхронный цикл для Cloud Run
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n🛑 Бот остановлен пользователем")
    except Exception as e:
        print(f"💥 Критическая ошибка: {e}")
        import traceback

        traceback.print_exc()
        # Для Cloud Run важно выйти с кодом ошибки
        sys.exit(1)