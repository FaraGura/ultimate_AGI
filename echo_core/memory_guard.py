"""Переходник: модуль переехал в memory/guard.py — старый путь продолжает работать."""
import sys
import memory.guard as _module

sys.modules[__name__] = _module
