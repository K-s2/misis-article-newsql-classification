"""Подключения по PostgreSQL- и MySQL-протоколу.

Любая ошибка СУБД схлопывается в OpError с видом:
  conn        — связи нет (нода остановлена, соединение разорвано, таймаут);
  retry       — сервер потребовал повторить транзакцию (конфликт при изоляции);
  unavailable — связь есть, но данные недоступны (потеря кворума и т. п.);
  other       — прочее.
"""
import re

import psycopg
import pymysql
import pymysql.err

_CONN_CODES = {2003, 2006, 2013, 2014, 2055}  # can't connect / lost connection
_RETRY_TEXT = re.compile(r"retry|write conflict|deadlock|try again", re.I)
_UNAVAIL_TEXT = re.compile(
    r"unavailable|quorum|not leader|no leader|region is unavailable|out of date|timed out|timeout",
    re.I,
)


class OpError(Exception):
    def __init__(self, msg, kind="other"):
        super().__init__(msg)
        self.msg = msg
        self.kind = kind


def _first_line(exc):
    return (str(exc) or exc.__class__.__name__).strip().splitlines()[0][:400]


def _classify(exc):
    if isinstance(exc, psycopg.Error):
        sqlstate = getattr(exc.diag, "sqlstate", None) if hasattr(exc, "diag") else None
        if isinstance(exc, (psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected)):
            return "retry"
        if sqlstate is None or isinstance(exc, psycopg.OperationalError):
            text = str(exc).lower()
            if "connection" in text or "server closed" in text or "could not" in text:
                return "conn"
            if _UNAVAIL_TEXT.search(str(exc)):
                return "unavailable"
            return "unavailable" if sqlstate is None else "other"
        return "other"
    if isinstance(exc, pymysql.err.MySQLError):
        code = exc.args[0] if exc.args else 0
        if code in _CONN_CODES:
            return "conn"
        if _RETRY_TEXT.search(str(exc)):
            return "retry"
        if _UNAVAIL_TEXT.search(str(exc)):
            return "unavailable"
        return "other"
    return "other"


class Endpoint:
    """Адрес одной ноды: протокол, хост, порт, учётная запись."""

    def __init__(self, kind, host, port, user, password="", dbname="test"):
        self.kind, self.host, self.port = kind, host, port
        self.user, self.password, self.dbname = user, password, dbname

    def connect(self, statement_timeout_ms=5000):
        try:
            if self.kind == "pg":
                raw = psycopg.connect(
                    host=self.host, port=self.port, user=self.user,
                    password=self.password or None, dbname=self.dbname,
                    autocommit=True, connect_timeout=3,
                    options=f"-c statement_timeout={statement_timeout_ms}",
                )
            elif self.kind == "mysql":
                raw = pymysql.connect(
                    host=self.host, port=self.port, user=self.user, password=self.password,
                    database=self.dbname, autocommit=True, connect_timeout=3,
                    read_timeout=max(statement_timeout_ms // 1000 + 2, 4),
                    write_timeout=max(statement_timeout_ms // 1000 + 2, 4),
                )
            else:
                raise ValueError(self.kind)
        except (psycopg.Error, pymysql.err.MySQLError) as exc:
            raise OpError(_first_line(exc), "conn") from None
        return Conn(self, raw)

    def __repr__(self):
        return f"{self.kind}://{self.host}:{self.port}/{self.dbname}"


class Conn:
    def __init__(self, endpoint, raw):
        self.endpoint, self.raw = endpoint, raw

    def run(self, sql, params=None):
        try:
            if self.endpoint.kind == "pg":
                cur = self.raw.execute(sql, params)
            else:
                cur = self.raw.cursor()
                cur.execute(sql, params)
            return cur.fetchall() if cur.description else []
        except (psycopg.Error, pymysql.err.MySQLError) as exc:
            raise OpError(_first_line(exc), _classify(exc)) from None

    def scalar(self, sql, params=None):
        rows = self.run(sql, params)
        return rows[0][0] if rows else None

    def close(self):
        try:
            self.raw.close()
        except Exception:
            pass


def try_scalar(endpoint, sql, params=None):
    """Значение первого столбца первой строки или None, если запрос не удался."""
    conn = None
    try:
        conn = endpoint.connect(statement_timeout_ms=15000)
        return conn.scalar(sql, params)
    except OpError:
        return None
    finally:
        if conn is not None:
            conn.close()


def query(endpoint, sql, params=None, timeout_ms=15000):
    conn = None
    try:
        conn = endpoint.connect(statement_timeout_ms=timeout_ms)
        return conn.run(sql, params)
    finally:
        if conn is not None:
            conn.close()
