import discord
from discord import app_commands
from discord.ext import commands
import requests
import aiohttp
import asyncio
import time
import random
import json

# === 🔧 НАСТРОЙКИ ===
import os
from dotenv import load_dotenv

load_dotenv()  # загрузка .env файла

BOT_TOKEN = os.getenv("BOT_TOKEN")
TWITCH_CLIENT_ID = os.getenv("TWITCH_CLIENT_ID")
TWITCH_SECRET = os.getenv("TWITCH_SECRET")
STEAM_API_KEY = os.getenv("STEAM_API_KEY")


intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# === 🟣 Twitch API ===
def get_twitch_top_games(limit=10):
    """
    Получает топ игр Twitch с количеством зрителей.
    """
    try:
        # 1. Авторизация
        auth_url = "https://id.twitch.tv/oauth2/token"
        auth_params = {
            "client_id": TWITCH_CLIENT_ID,
            "client_secret": TWITCH_SECRET,
            "grant_type": "client_credentials",
        }
        auth_response = requests.post(auth_url, params=auth_params)
        access_token = auth_response.json()["access_token"]

        headers = {
            "Client-ID": TWITCH_CLIENT_ID,
            "Authorization": f"Bearer {access_token}",
        }

        # 2. Топ категорий
        url = "https://api.twitch.tv/helix/games/top"
        response = requests.get(url, headers=headers, params={"first": limit})
        games = response.json().get("data", [])
        if not games:
            return ["⚠️ Не удалось получить данные с Twitch"]

        # 3. Потоки (для получения зрителей)
        streams_url = "https://api.twitch.tv/helix/streams"
        streams = []
        after = None
        while len(streams) < 800:  # чем больше — тем точнее
            params = {"first": 100}
            if after:
                params["after"] = after
            r = requests.get(streams_url, headers=headers, params=params)
            j = r.json()
            streams.extend(j.get("data", []))
            after = j.get("pagination", {}).get("cursor")
            if not after:
                break

        viewers = {}
        for s in streams:
            gid = s.get("game_id")
            v = s.get("viewer_count", 0)
            viewers[gid] = viewers.get(gid, 0) + v

        # 4. Формирование списка
        icons = ["🎮", "🔥", "🚀", "👾", "💥", "🧠", "⚡"]
        lines = []
        for g in games:
            gid = g["id"]
            name = g["name"]
            count = viewers.get(gid, 0)
            lines.append(f"{random.choice(icons)} {name} — 👁️ {count:,} зрителей")

        return lines

    except Exception as e:
        return [f"⚠️ Ошибка Twitch: {e}"]

# === 💻 Steam API ===
STEAM_CHARTS_URL = "https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/"
STEAM_PLAYERS_URL = "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/"
STEAM_APPDETAILS_URL = "https://store.steampowered.com/api/appdetails"

STEAM_NAME_FIX = {2507950: "Delta Force"}
_steam_cache = {"ts": 0, "data": None}

async def _fetch_json(session, url, params=None):
    try:
        async with session.get(url, params=params, timeout=15) as resp:
            return await resp.json()
    except Exception:
        return None

async def get_steam_top_games_async(api_key, top_n=10, cache_seconds=60):
    now = time.time()
    if _steam_cache["data"] and now - _steam_cache["ts"] < cache_seconds:
        return _steam_cache["data"]

    async with aiohttp.ClientSession() as session:
        charts = await _fetch_json(session, STEAM_CHARTS_URL, params={"key": api_key})
        if not charts:
            return ["⚠️ Не удалось получить список игр с Steam"]
        ranks = charts.get("response", {}).get("ranks", [])
        if not ranks:
            return ["⚠️ Нет данных с Steam"]

        
        sem = asyncio.Semaphore(8)

        async def fetch_one(entry):
            appid = entry.get("appid")
            if not appid:
                return None
            async with sem:
                players_json = await _fetch_json(session, STEAM_PLAYERS_URL, params={"appid": appid})
                players = players_json.get("response", {}).get("player_count", 0) if players_json else 0

                name = entry.get("name", f"AppID {appid}")
                if appid in STEAM_NAME_FIX:
                    name = STEAM_NAME_FIX[appid]

                info_json = await _fetch_json(session, STEAM_APPDETAILS_URL, params={"appids": appid})
                if info_json and str(appid) in info_json and info_json[str(appid)].get("success"):
                    data_block = info_json[str(appid)].get("data", {})
                    if data_block and data_block.get("name"):
                        name = data_block["name"]

                return (name, players)

                # Собираем все данные по кандидатам
                # Собираем данные по всем найденным играм
        results = await asyncio.gather(*[fetch_one(e) for e in ranks])

        # Фильтруем и сортируем
        valid = [r for r in results if r and isinstance(r[1], int) and r[1] > 0]
        valid.sort(key=lambda x: x[1], reverse=True)

        # Если после сортировки осталось меньше 10 игр — добавляем пустые слоты
        while len(valid) < top_n:
            valid.append(("❓ Неизвестная игра", 0))

        # Берём ровно top_n (например, 10)
        top = valid[:top_n]

        # Формируем вывод
        lines = [f"💻 {name} — 👥 {players:,} игроков" for name, players in top]

        # Кэшируем
        _steam_cache["ts"] = time.time()
        _steam_cache["data"] = lines

        return lines


from discord import app_commands

# === 🎮 Slash-команда /top ===
@bot.tree.command(name="top", description="Показать топ категорий Twitch и игр Steam")
async def slash_top(interaction: discord.Interaction):
    # Приватный ответ и "собираю данные..."
    await interaction.response.defer(thinking=True, ephemeral=False)

    try:
        # Получаем данные
        twitch_games = get_twitch_top_games(10)
        steam_games = await get_steam_top_games_async(STEAM_API_KEY, top_n=10)

        # Формируем embed
        embed = discord.Embed(
            title="📊 Топ категорий Twitch и игр Steam",
            description="🔥 Отслеживает активность в реальном времени: **категории Twitch** и **игры Steam**",
            color=discord.Color.from_rgb(128, 90, 213)
        )
        embed.set_author(
            name="Twitch & Steam Tracker",
            icon_url="https://cdn.discordapp.com/attachments/1187069452099995658/TSBOT.png"
        )
        embed.set_thumbnail(url="https://cdn-icons-png.flaticon.com/512/5968/5968819.png")

        twitch_text = "\n".join(twitch_games[:10])
        steam_text = "\n".join(steam_games[:10])

        embed.add_field(name="🟣 Twitch — по текущим зрителям", value=twitch_text or "⚠️ Нет данных", inline=False)
        embed.add_field(name="💻 Steam — по онлайну игроков", value=steam_text or "⚠️ Нет данных", inline=False)

        embed.set_footer(
            text=f"Запрошено: {interaction.user.display_name} • обновлено {time.strftime('%H:%M:%S')}",
            icon_url=interaction.user.avatar.url if interaction.user.avatar else None
        )

        # Отправляем embed
        msg = await interaction.followup.send(embed=embed)

        # 🕒 Удаляем сообщение через 90 секунд
        await asyncio.sleep(90)
        try:
            await msg.delete()
        except:
            pass

    except Exception as e:
        await interaction.followup.send(f"⚠️ Ошибка при выполнении: {e}", ephemeral=True)






# === 🚀 Запуск ===

@bot.event
async def on_ready():
    try:
        synced = await bot.tree.sync()
        print(f"✅ Синхронизировано {len(synced)} slash-команд")
    except Exception as e:
        print(f"Ошибка при синхронизации команд: {e}")
    print(f"🤖 Бот {bot.user} запущен и готов к работе!")


# === 🟢 Автообновляемый статус ===
async def update_presence():
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            # Получаем данные для статуса
            twitch_games = get_twitch_top_games(5)
            steam_games = await get_steam_top_games_async(STEAM_API_KEY, top_n=5)

            # Считаем общие цифры
            twitch_total = 0
            for g in twitch_games:
                if "👁️" in g:
                    try:
                        twitch_total += int(g.split("👁️")[1].split()[0].replace(",", ""))
                    except:
                        pass

            steam_total = 0
            for g in steam_games:
                if "👥" in g:
                    try:
                        steam_total += int(g.split("👥")[1].split()[0].replace(",", ""))
                    except:
                        pass

            # Формируем текст статуса
            status_list = [
                f"🎮 Twitch: {twitch_total:,} зрителей | Steam: {steam_total:,} игроков",
                "👾 Следит за топом игр",
                "📊 Обновляет статистику в реальном времени"
            ]

            # Перебор статусов
            for text in itertools.cycle(status_list):
                await bot.change_presence(
                    activity=discord.Activity(
                        type=discord.ActivityType.watching,
                        name=text
                    )
                )
                await asyncio.sleep(30)

        except Exception as e:
            print(f"[Presence Error] {e}")
            await asyncio.sleep(60)

# === ▶️ Запуск цикла и бота ===
@bot.event
async def setup_hook():
    bot.loop.create_task(update_presence())
# === 📡 Синхронизация слэш-команд ===
@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"✅ Бот {bot.user} запущен и slash-команды синхронизированы.")

bot.run(BOT_TOKEN)



