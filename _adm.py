import load_env, bot, database as db
# render admin panel keyboard by calling the same builder logic indirectly:
import inspect, re
src = inspect.getsource(bot.cb_admin_home)
# rebuild the kb the same way the handler does
emp = {"role":"admin"}
# emulate: capture InlineKeyboardMarkup construction
ns = {}
import aiogram.types as at
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
rows = []
exec_src = src.split("kb = InlineKeyboardMarkup(")[1]
