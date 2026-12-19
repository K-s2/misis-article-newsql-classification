"""Базовый стенд: подъём compose-файла, таблица нагрузки, точки подключения."""
from pathlib import Path

from ..db import Endpoint, query
from ..dockerlab import Stack, wait_until


class System:
    """Базовое описание стенда. Порядок нод в `nodes` — порядок переключения клиента."""

    key = title = project = compose = wire = None
    user = password = dbname = None
    nodes = []           # [(сервис compose, порт на хосте)] — точки подключения клиентов
    data_services = []   # сервисы, хранящие данные (их и роняют в сценариях)
    rows = 200
    text_type = "TEXT"
    engine = ""           # суффикс CREATE TABLE (например, ENGINE=NDBCLUSTER)
    scenarios = []

    def __init__(self, root):
        self.root = Path(root)
        self.stack = Stack(self.project, self.root / "compose" / self.compose)

    @property
    def endpoints(self):
        return [Endpoint(self.wire, "127.0.0.1", port, self.user, self.password, self.dbname)
                for _, port in self.nodes]

    def bring_up(self):
        self.stack.down()  # стенд всегда поднимается с нуля — результат воспроизводим
        self.stack.up()

    def prepare(self):
        """Таблица нагрузки bench с `rows` строками."""
        conn = self.endpoints[0].connect(statement_timeout_ms=60000)
        try:
            conn.run("DROP TABLE IF EXISTS bench")
            conn.run(f"CREATE TABLE bench (id INT PRIMARY KEY, k INT NOT NULL DEFAULT 0, "
                     f"v {self.text_type} NOT NULL DEFAULT 'x'){self.engine}")
            values = ", ".join("(%d, 0, 'x')" % i for i in range(1, self.rows + 1))
            conn.run("INSERT INTO bench (id, k, v) VALUES " + values)
        finally:
            conn.close()

    def healthy(self):
        raise NotImplementedError

    def wait_healthy(self, timeout=180):
        wait_until(self.healthy, timeout, what=f"готовность стенда {self.title}",
                   broken=self.stack.exited)

    def probes(self):
        raise NotImplementedError

    def recover(self):
        """Вернуть все контейнеры стенда и дождаться, когда кластер снова здоров."""
        self.stack.start()
        self.wait_healthy(240)

    def facts(self):
        version_sql = "SELECT version()" if self.wire == "pg" else "SELECT VERSION()"
        return {"version": query(self.endpoints[0], version_sql)[0][0]}
