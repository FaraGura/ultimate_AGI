"""Запускает start_echo.bat в отдельном окне — так же, как двойной щелчок по нему.
Эхо не зависит от процесса, который её запустил (IDLE можно закрыть).
Из IDLE: exec(open(r'C:\\Users\\User\\Desktop\\UnifiedCoreV11\\tools\\launch_echo.py').read())"""
import os
import subprocess

ROOT = r"C:\Users\User\Desktop\UnifiedCoreV11"
BAT = os.path.join(ROOT, "start_echo.bat")
subprocess.Popen(["cmd", "/c", BAT], cwd=ROOT,
                 creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP,
                 close_fds=True)
print("Эхо запускается через start_echo.bat — журнал: logs\\start_echo.log")
