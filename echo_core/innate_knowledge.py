"""Переходник: модуль переехал в memory/innate.py — старый путь продолжает работать."""
import sys
import memory.innate as _module

sys.modules[__name__] = _module
