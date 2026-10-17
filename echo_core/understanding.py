"""Переходник: модуль переехал в speech/understanding.py — старый путь продолжает работать."""
import sys
import speech.understanding as _module

sys.modules[__name__] = _module
