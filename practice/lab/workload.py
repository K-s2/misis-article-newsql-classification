"""Фоновая OLTP-нагрузка: несколько потоков читают и обновляют случайные строки таблицы bench.

Поток держит одно соединение; после ошибки связи закрывает его и следующую
попытку делает через следующую ноду списка (как клиент с переключением).
Каждая операция попадает в журнал событий: (момент завершения, тип, исход, задержка).
"""
import random
import threading
import time
from collections import Counter

from .db import OpError

READ_SQL = "SELECT k, v FROM bench WHERE id = %s"
WRITE_SQL = "UPDATE bench SET k = k + 1 WHERE id = %s"


class Load:
    def __init__(self, endpoints, rows=200, threads=4):
        self.endpoints, self.rows, self.threads = endpoints, rows, threads
        self.events = []
        self._stop = threading.Event()
        self._workers = []

    def start(self):
        for seed in range(self.threads):
            worker = threading.Thread(target=self._loop, args=(seed,), daemon=True)
            worker.start()
            self._workers.append(worker)

    def halt(self):
        self._stop.set()
        for worker in self._workers:
            worker.join(timeout=30)

    def _loop(self, seed):
        rnd = random.Random(seed)
        conn, node, n = None, seed % len(self.endpoints), 0
        while not self._stop.is_set():
            endpoint = self.endpoints[node % len(self.endpoints)]
            sql = READ_SQL if n % 2 == 0 else WRITE_SQL
            kind, key, note = "ok", rnd.randint(1, self.rows), ""
            started = time.perf_counter()
            try:
                if conn is None:
                    conn = endpoint.connect(statement_timeout_ms=3000)
                conn.run(sql, (key,))
            except OpError as exc:
                kind, note = exc.kind, exc.msg[:160]
                if conn is not None:
                    conn.close()
                    conn = None
                if kind in ("conn", "unavailable"):
                    node += 1  # пробуем через другую ноду
                    time.sleep(0.05)
            self.events.append((time.perf_counter(), "read" if n % 2 == 0 else "write",
                                kind, time.perf_counter() - started, note))
            n += 1


def _percentile(sorted_values, percent):
    if not sorted_values:
        return None
    index = min(int(round(percent / 100 * (len(sorted_values) - 1))), len(sorted_values) - 1)
    return sorted_values[index]


def summarize(events, t_from, t_to):
    """Сводка операций, завершившихся в интервале [t_from, t_to)."""
    window = [e for e in events if t_from <= e[0] < t_to]
    seconds = max(t_to - t_from, 1e-9)

    def part(name):
        xs = [e for e in window if e[1] == name]
        ok = [e for e in xs if e[2] == "ok"]
        latency = sorted(e[3] for e in ok)
        return {
            "total": len(xs),
            "ok": len(ok),
            "pct": round(100 * len(ok) / len(xs), 1) if xs else None,
            "p50_ms": _ms(_percentile(latency, 50)),
            "p99_ms": _ms(_percentile(latency, 99)),
        }

    return {
        "seconds": round(seconds, 1),
        "ops": len(window),
        "ops_per_s": round(len(window) / seconds, 1),
        "read": part("read"),
        "write": part("write"),
        "errors": dict(Counter(e[2] for e in window if e[2] != "ok")),
        "error_samples": _samples(window),
    }


def _samples(window, per_kind=2):
    """По несколько разных сообщений об ошибках каждого вида — для отчёта."""
    samples = {}
    for e in window:
        if e[2] != "ok" and e[4] and len(samples.setdefault(e[2], [])) < per_kind \
                and e[4] not in samples[e[2]]:
            samples[e[2]].append(e[4])
    return samples


def _ms(seconds):
    return round(seconds * 1000, 2) if seconds is not None else None


def first_success(events, t_from, t_to, op=None):
    for e in events:
        if t_from <= e[0] < t_to and e[2] == "ok" and (op is None or e[1] == op):
            return e[0]
    return None


def last_success(events, t_until):
    found = None
    for e in events:
        if e[0] < t_until and e[2] == "ok":
            found = e[0]
    return found
