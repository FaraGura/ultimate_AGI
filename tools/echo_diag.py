"""Диагностика запуска Эхо: запускает main.py так же, как start_echo.bat,
и пишет в logs/diag.txt, каким Python запускается Эхо и с какой ошибкой падает.
Если окно Эхо поднялось и живёт дольше 40 секунд — пишет «запуск успешен»."""
import datetime
import os
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "logs", "diag.txt")
ERR = os.path.join(ROOT, "logs", "diag_stderr.txt")


def main():
    lines = [f"Диагностика {datetime.datetime.now():%Y-%m-%d %H:%M:%S}", f"Папка: {ROOT}"]
    where = subprocess.run("where python", shell=True, capture_output=True, text=True)
    lines.append("where python:\n" + (where.stdout or where.stderr).strip())
    ver = subprocess.run(["python", "--version"], capture_output=True, text=True, shell=True)
    lines.append("python --version: " + (ver.stdout or ver.stderr).strip())
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "echo_core", "libs") + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    with open(ERR, "w", encoding="utf-8") as err:
        proc = subprocess.Popen(["python", "-X", "faulthandler", os.path.join(ROOT, "main.py")],
                                cwd=ROOT, env=env, stdout=err, stderr=err, shell=False)
        for _ in range(40):
            time.sleep(1)
            if proc.poll() is not None:
                break
    code = proc.poll()
    if code is None:
        lines.append("РЕЗУЛЬТАТ: Эхо запущена и работает (окно должно быть открыто). Процесс не остановлен.")
    else:
        lines.append(f"РЕЗУЛЬТАТ: Эхо завершилась с кодом {code}. Вывод ошибки — в logs/diag_stderr.txt")
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


main()
