"""Переходник: модуль переехал в memory/persons.py — старый путь продолжает работать."""
import sys
import memory.persons as _module

sys.modules[__name__] = _module
