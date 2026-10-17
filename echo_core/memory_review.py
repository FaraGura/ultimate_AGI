"""Переходник: модуль переехал в memory/review.py — старый путь продолжает работать."""
import sys
import memory.review as _module

sys.modules[__name__] = _module
