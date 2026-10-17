# UnifiedCoreV11/project_paths.py
"""Пути проекта. Все пути абсолютные (Эхо работает, откуда бы её ни запустили),
и любой можно переопределить переменной окружения — удобно для тестов и
отдельных копий: ECHO_DB_PATH, ECHO_CONFIG_PATH, ECHO_KNOWLEDGE_DIR, ECHO_LOG_DIR,
ECHO_DATA_DIR, ECHO_GGUF_PATH и др."""
import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent


def _path_from_env(env_name: str, default_relative: str) -> str:
    value = os.environ.get(env_name)
    if value:
        return str(Path(value).expanduser().resolve())
    return str((ROOT_DIR / default_relative).resolve())


# Основные файлы и папки
DATABASE_FILE = _path_from_env("ECHO_DB_PATH", "unified_memory_v14.db")
ASSISTANT_CONFIG_FILE = _path_from_env("ECHO_CONFIG_PATH", "assistant_config_v14.json")
KNOWLEDGE_INPUT_DIR = _path_from_env("ECHO_KNOWLEDGE_DIR", "knowledge_input")
LOGS_DIR = _path_from_env("ECHO_LOG_DIR", "logs")
DATA_DIR = _path_from_env("ECHO_DATA_DIR", "data")

# Файлы логов
LOG_FILE = str(Path(LOGS_DIR) / "echo_log.txt")
SKILL_LOG_FILE = str(Path(LOGS_DIR) / "echo_skill.log")
TRAINING_RUN_LOG_FILE = str(Path(LOGS_DIR) / "training.log")
BUILD_RUN_LOG_FILE = str(Path(LOGS_DIR) / "build.log")

# Данные и модели
TRAINING_DATA_FILE = str(Path(DATA_DIR) / "processed" / "train_data.jsonl")
TEACHER_DATA_FILE = str(Path(DATA_DIR) / "teacher" / "teacher_lessons.jsonl")
MODEL_INFO_FILE = _path_from_env("ECHO_MODEL_INFO_PATH", "models/model_info.json")
LORA_OUTPUT_DIR = _path_from_env("ECHO_LORA_DIR", "models/echo-lora")
MERGED_MODEL_DIR = _path_from_env("ECHO_MERGED_MODEL_DIR", "models/echo-merged")
GGUF_MODEL_PATH = _path_from_env("ECHO_GGUF_PATH", "models/qwen-1_5b.gguf")
LLAMA_CPP_DIR = _path_from_env("ECHO_LLAMA_CPP_DIR", "llama.cpp")

# Seed-файлы для ядра
LANGUAGE_KERNEL_PATH = str(Path(DATA_DIR) / "language_kernel.json")
CORE_AXIOMS_PATH = str(Path(DATA_DIR) / "core_axioms.json")

SUPPORTED_KNOWLEDGE_SUFFIXES = {".txt", ".md", ".markdown", ".json", ".jsonl", ".csv", ".tsv"}
