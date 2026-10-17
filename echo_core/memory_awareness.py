"""Переходник: модуль переехал в memory/awareness.py — старый путь продолжает работать."""
import sys
import memory.awareness as _module

sys.modules[__name__] = _module
