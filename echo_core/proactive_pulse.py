# echo_core/proactive_pulse.py
"""
Proactive Pulse: фоновый таймер, который раз в 15 минут инициирует
внутреннюю цель Эхо. Не обращается к БД напрямую — кладёт событие в очередь.
Главный поток EchoCore забирает событие и генерирует реплику.
Остановка мгновенная (Event, а не sleep), повторный start() безопасен.
"""
import threading
import time
from queue import Queue


class ProactivePulse:
    def __init__(self, queue: Queue, interval_sec: float = 900.0):
        self.queue = queue
        self.interval = interval_sec
        self._stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="ProactivePulse")

    def start(self):
        if self.thread.is_alive():
            return
        self._stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name="ProactivePulse")
        self.thread.start()

    def stop(self):
        self._stop_event.set()
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=2.0)

    def _run(self):
        # Первый запуск через 10 секунд после старта, затем каждые interval_sec
        if self._stop_event.wait(10):
            return
        while not self._stop_event.is_set():
            self.queue.put({
                "type": "proactive_pulse",
                "timestamp": time.time(),
                "message": "Эхо проявляет инициативу.",
            })
            if self._stop_event.wait(self.interval):
                return
