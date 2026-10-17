"""Переходник: модуль переехал в speech/frames.py — старый путь продолжает работать."""
import sys
import speech.frames as _module

sys.modules[__name__] = _module
