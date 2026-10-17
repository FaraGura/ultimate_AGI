"""Переходник: модуль переехал в memory/core_schemas.py — старый путь продолжает работать."""
import sys
import memory.core_schemas as _module

sys.modules[__name__] = _module
