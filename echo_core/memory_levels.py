"""Переходник: модуль переехал в memory/levels.py — старый путь продолжает работать."""
import sys
import memory.levels as _module

sys.modules[__name__] = _module
