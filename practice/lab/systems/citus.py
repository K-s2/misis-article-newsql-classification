"""PostgreSQL + Citus: расширение над тремя обычными PostgreSQL (координатор и два воркера)."""
from ..db import query
from ..dockerlab import wait_until
from ..probes import axis, isolation_probe
from .base import System


class Citus(System):
    key, title = "citus", "PostgreSQL + Citus"
    project, compose, wire = "lab-citus", "citus.yaml", "pg"
    user, password, dbname = "postgres", "citus", "postgres"
    nodes = [("citus-coordinator", 25432)]  # приложение, как обычно, подключено к координатору
    data_services = ["citus-coordinator", "citus-worker-1", "citus-worker-2"]
    workers = ["citus-worker-1", "citus-worker-2"]

    scenarios = [
        {"name": "coordinator_down", "title": "отказ координатора",
         "crash": ["citus-coordinator"], "revive": ["citus-coordinator"]},
        {"name": "worker_down", "title": "отказ одного воркера (на нём половина шардов)",
         "crash": ["citus-worker-1"], "revive": ["citus-worker-1"]},
    ]

    def bring_up(self):
        super().bring_up()
        wait_until(lambda: self._nodes() == (0, 0), 120, what="запуск PostgreSQL")
        for worker in self.workers:
            query(self.endpoints[0], f"SELECT citus_add_node('{worker}', 5432)")
        self.wait_healthy(120)

    def _nodes(self):
        return query(self.endpoints[0], "SELECT count(*) FILTER (WHERE isactive), count(*) "
                                         "FROM pg_dist_node")[0]

    def healthy(self):
        try:
            return self._nodes() == (2, 2)
        except Exception:
            return False

    def prepare(self):
        conn = self.endpoints[0].connect(statement_timeout_ms=60000)
        try:
            conn.run("DROP TABLE IF EXISTS bench")
            conn.run("CREATE TABLE bench (id INT PRIMARY KEY, k INT NOT NULL DEFAULT 0, "
                     "v TEXT NOT NULL DEFAULT 'x')")
            conn.run("SELECT create_distributed_table('bench', 'id')")
            values = ", ".join("(%d, 0, 'x')" % i for i in range(1, self.rows + 1))
            conn.run("INSERT INTO bench (id, k, v) VALUES " + values)
        finally:
            conn.close()

    def probes(self):
        ep = self.endpoints[0]
        version = query(ep, "SELECT version()")[0][0].split(",")[0]
        citus = query(ep, "SELECT citus_version()")[0][0].split(" on ")[0]
        per_node = query(ep, "SELECT nodename, count(*) FROM pg_dist_shard_placement "
                             "GROUP BY 1 ORDER BY 1")
        shards = query(ep, "SELECT count(*) FROM pg_dist_shard")[0][0]
        settings = dict(query(ep, "SELECT name, setting FROM pg_settings WHERE name IN "
                                  "('citus.shard_replication_factor', 'citus.recover_2pc_interval', "
                                  "'max_prepared_transactions', 'default_table_access_method')"))
        worker = self.stack.exec("citus-worker-1", "psql", "-U", "postgres", "-At", "-c",
                                 "EXPLAIN (COSTS OFF) SELECT count(*) FROM bench", check=False)
        routed = [line.strip() for line in worker.stdout.splitlines() if "Task Count" in line]
        return {
            "К2": axis("M", f"{citus}: расширение над тремя обычными PostgreSQL; таблица bench "
                            f"распределена на {shards} шардов ({', '.join(f'{n} — {c}' for n, c in per_node)}); "
                            f"воркер маршрутизирует запрос к шардам других узлов (EXPLAIN: "
                            f"{routed[0] if routed else 'нет данных'})"),
            "К3": axis("2pc-shards",
                       f"изменения нескольких шардов фиксируются двухфазно "
                       f"(citus.recover_2pc_interval = {settings['citus.recover_2pc_interval']}, "
                       f"max_prepared_transactions = {settings['max_prepared_transactions']}); "
                       f"фактор репликации шардов citus.shard_replication_factor = "
                       f"{settings['citus.shard_replication_factor']}"),
            "К4": axis(None, "отсутствие глобального порядка кодом не проверяется: у координатора "
                            "нет службы меток времени, порядок изменений задаёт 2PC (см. К3)"),
            "К5": isolation_probe(ep),
            "К6": axis("btree-heap", f"default_table_access_method = "
                                     f"{settings['default_table_access_method']}; индексы btree"),
            "К7": axis("postgresql", f"подключение по протоколу PostgreSQL; version() = '{version}'"),
        }
