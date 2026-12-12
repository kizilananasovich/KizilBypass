"""Один экземпляр приложения на пользователя.

Второй запуск не создаёт новое окно: он подключается к локальному
сокету первого процесса, отправляет команду SHOW и завершается.
Первый процесс показывает своё окно (в том числе из трея).
"""

import hashlib
import os
import socket
import threading

try:
    from . import __app_name__
except Exception:
    __app_name__ = "KizilBypass"


def _server_name():
    # Имя на сессию пользователя: разные пользователи Windows не мешают друг другу.
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    raw = ("%s-%s" % (__app_name__, user)).encode("utf-8", "ignore")
    digest = hashlib.sha256(raw).hexdigest()[:16]
    return "KizilBypass-%s" % digest


class TcpShowServer:
    """Простой TCP-сервер SHOW-команд для Tk fallback и тестов.

    Слушает 127.0.0.1 на фиксированном порту рядом с хэшем имени.
    Если порт занят живым процессом, start() возвращает False.
    """

    def __init__(self, on_show):
        self.on_show = on_show
        self.sock = None
        self.thread = None
        self._stop = threading.Event()
        self.port = 49152 + (int(hashlib.sha256(_server_name().encode()).hexdigest()[:4], 16) % 12000)

    def start(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", self.port))
            s.listen(5)
            s.settimeout(0.5)
        except Exception:
            return False
        self.sock = s

        def _loop():
            while not self._stop.is_set():
                try:
                    conn, _addr = s.accept()
                except socket.timeout:
                    continue
                except Exception:
                    break
                try:
                    conn.settimeout(2)
                    data = conn.recv(64)
                    if data:
                        try:
                            self.on_show()
                        except Exception:
                            pass
                        try:
                            conn.sendall(b"OK")
                        except Exception:
                            pass
                except Exception:
                    pass
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass

        self.thread = threading.Thread(target=_loop, name="kizil-single-instance", daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self._stop.set()
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass
        self.sock = None


def notify_existing_tcp(port, timeout=2.0):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=max(0.5, float(timeout or 2.0))) as s:
            s.sendall(b"SHOW")
            try:
                s.recv(16)
            except Exception:
                pass
        return True
    except Exception:
        return False
