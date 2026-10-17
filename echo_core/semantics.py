"""Переходник: модуль переехал в speech/semantics.py — старый путь продолжает работать."""
import sys
import speech.semantics as _module

sys.modules[__name__] = _module
