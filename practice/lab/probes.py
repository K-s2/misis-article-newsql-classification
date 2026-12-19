"""Проверки признаков профиля, которые выполняются запросами к поднятой системе."""
import datetime
import json
import urllib.request

from .db import OpError


def axis(code, evidence):
    """Итог проверки одного признака: код в словаре значений статьи и чем он подтверждён."""
    return {"code": code, "evidence": evidence}


def default_isolation(endpoint):
    sql = ("SHOW default_transaction_isolation" if endpoint.kind == "pg"
           else "SELECT @@global.transaction_isolation")
    return endpoint.connect(statement_timeout_ms=15000).scalar(sql)


def write_skew(endpoint):
    """Классический write-skew («дежурные врачи»).

    T1 читает строку 2 и меняет строку 1, T2 читает строку 1 и меняет строку 2.
    При snapshot isolation и read committed обе транзакции фиксируются, и сумма
    на счетах падает со 200 до 0 — аномалия. При serializable одна из них
    отменяется сервером с требованием повтора.
    """
    setup = endpoint.connect(statement_timeout_ms=15000)
    setup.run("DROP TABLE IF EXISTS skew")
    setup.run("CREATE TABLE skew (id INT PRIMARY KEY, v INT NOT NULL)")
    setup.run("INSERT INTO skew (id, v) VALUES (1, 100), (2, 100)")
    first = endpoint.connect(statement_timeout_ms=15000)
    second = endpoint.connect(statement_timeout_ms=15000)
    outcome = {}
    try:
        first.run("BEGIN")
        first.run("SELECT v FROM skew WHERE id = 2")
        second.run("BEGIN")
        second.run("SELECT v FROM skew WHERE id = 1")
        outcome["T1"] = _commit(first, "UPDATE skew SET v = v - 100 WHERE id = 1")
        outcome["T2"] = _commit(second, "UPDATE skew SET v = v - 100 WHERE id = 2")
    finally:
        first.close()
        second.close()
    try:
        total = setup.scalar("SELECT sum(v) FROM skew")
    finally:
        setup.close()
    return {"T1": outcome.get("T1"), "T2": outcome.get("T2"), "total_after": total,
            "anomaly": total == 0}


def _commit(conn, update_sql):
    try:
        conn.run(update_sql)
        conn.run("COMMIT")
        return "зафиксирована"
    except OpError as exc:
        try:
            conn.run("ROLLBACK")
        except OpError:
            pass
        return f"отменена сервером: {exc.msg[:140]}"


def http_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.load(response)


def wall_time_text(ms):
    moment = datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC")


def nonrepeatable_read(endpoint):
    """Неповторяющееся чтение: T1 читает строку, T2 меняет и фиксирует её, T1 читает снова.

    Если T1 увидел новое значение внутри своей транзакции — это read committed;
    при repeatable read / snapshot isolation T1 видит прежнее значение.
    """
    first = endpoint.connect(statement_timeout_ms=15000)
    second = endpoint.connect(statement_timeout_ms=15000)
    try:
        first.run("UPDATE skew SET v = 100")
        first.run("BEGIN")
        first.run("SELECT v FROM skew WHERE id = 1")
        second.run("UPDATE skew SET v = 50 WHERE id = 1")
        reread = first.scalar("SELECT v FROM skew WHERE id = 1")
        first.run("COMMIT")
    finally:
        first.close()
        second.close()
    return reread == 50


def isolation_probe(endpoint):
    """Признак К5 по умолчанию: настройка сервера плюс две поведенческие проверки.

    Если сервер отменил одну из транзакций write-skew — serializable.
    Если аномалия допущена, различаем read committed (неповторяющееся чтение)
    и snapshot isolation / repeatable read (чтение повторяется).
    """
    isolation = str(default_isolation(endpoint))
    skew = write_skew(endpoint)
    if not skew["anomaly"]:
        blocked = skew["T1"] if "отменена" in str(skew["T1"]) else skew["T2"]
        return axis("serializable", f"умолчание сервера — {isolation}; write-skew предотвращён: {blocked}")
    if nonrepeatable_read(endpoint):
        return axis("read-committed",
                    f"умолчание сервера — {isolation}; write-skew допущен (сумма на счетах "
                    f"{skew['total_after']} из 200); неповторяющееся чтение допущено")
    return axis("snapshot", f"умолчание сервера — {isolation}; write-skew допущен (сумма на счетах "
                            f"{skew['total_after']} из 200); чтение в транзакции повторяется")


def http_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.load(response)


def wall_time_text(ms):
    moment = datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC")


def isolation_probe(endpoint):
    """Признак К5 по умолчанию: настройка сервера плюс поведенческая проверка (write-skew).

    Код выводится из поведения: если аномалия допущена — это read committed,
    когда сервер так и заявляет, иначе snapshot isolation; если сервер отменил
    одну из транзакций — serializable.
    """
    isolation = str(default_isolation(endpoint))
    skew = write_skew(endpoint)
    if skew["anomaly"]:
        code = ("read-committed" if "read committed" in isolation.lower()
                or "read-committed" in isolation.lower() else "snapshot")
        behavior = f"аномалия допущена: обе транзакции зафиксированы, сумма на счетах {skew['total_after']} из 200"
    else:
        code = "serializable"
        blocked = skew["T1"] if "отменена" in str(skew["T1"]) else skew["T2"]
        behavior = f"аномалия предотвращена: {blocked}"
    return axis(code, f"умолчание сервера — {isolation}; write-skew: {behavior}")


def split_hlc(value, now_ms):
    """Расщепляет десятичную запись гибридных часов на физическое время (мс) и логический счётчик.

    Старшие цифры — время в миллисекундах, младшие — счётчик; граница подбирается так,
    чтобы время попало в окно вокруг текущего.
    """
    digits = str(value)
    for cut in range(len(digits), 0, -1):
        wall = int(digits[:cut])
        if abs(wall - now_ms) < 86_400_000:
            return wall, int(digits[cut:] or 0)
    return None, None


def split_tso(value):
    """Расщепляет метку времени TiDB (TSO): 46 старших битов — время в мс, 18 младших — логический счётчик."""
    return value >> 18, value & ((1 << 18) - 1)


def split_hybrid_time(value):
    """Расщепляет гибридные часы YugabyteDB: старшие биты — время в мкс, младшие 12 — логический счётчик."""
    return value >> 12, value & ((1 << 12) - 1)
