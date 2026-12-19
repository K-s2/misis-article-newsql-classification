"""CockroachDB: три ноды, Raft по диапазонам, гибридные логические часы."""
import time

from ..db import query, try_scalar
from ..dockerlab import wait_until
from ..probes import axis, http_json, isolation_probe, split_hlc, wall_time_text
from .base import System


class CockroachDB(System):
    key, title = "cockroachdb", "CockroachDB"
    project, compose, wire = "lab-crdb", "cockroach.yaml", "pg"
    user, password, dbname = "root", "", "defaultdb"
    nodes = [("crdb-1", 26257), ("crdb-2", 26258), ("crdb-3", 26259)]
    data_services = ["crdb-1", "crdb-2", "crdb-3"]
    http = "http://127.0.0.1:8080"

    scenarios = [
        {"name": "minority_down", "title": "отказ одной ноды из трёх",
         "crash": ["crdb-2"], "revive": ["crdb-2"]},
        {"name": "majority_down", "title": "отказ двух нод из трёх",
         "crash": ["crdb-2", "crdb-3"], "revive": ["crdb-2", "crdb-3"]},
    ]

    def bring_up(self):
        super().bring_up()

        def initialized():
            proc = self.stack.exec("crdb-1", "cockroach", "init", "--insecure",
                                   "--host=crdb-1:26257", check=False)
            return proc.returncode == 0

        wait_until(initialized, 120, what="cockroach init")
        wait_until(lambda: try_scalar(self.endpoints[0], "SELECT 1") == 1, 90, what="SQL CockroachDB")
        # три реплики на каждом диапазоне, в том числе системном
        for sql in ("ALTER RANGE default CONFIGURE ZONE USING num_replicas = 3, gc.ttlseconds = 120",
                    "ALTER RANGE system CONFIGURE ZONE USING num_replicas = 3",
                    "ALTER DATABASE system CONFIGURE ZONE USING num_replicas = 3"):
            query(self.endpoints[0], sql)
        self.wait_healthy(120)

    def nodes_info(self):
        return http_json(self.http + "/_status/nodes", timeout=5)["nodes"]

    def healthy(self):
        now_ns = time.time() * 1e9
        nodes = self.nodes_info()
        return len(nodes) == 3 and all(now_ns - int(n["updatedAt"]) < 25e9 for n in nodes)

    def _bench_replicas(self):
        return query(self.endpoints[0], "SELECT range_id, lease_holder, replicas, replica_localities, "
                                        "voting_replicas FROM [SHOW RANGES FROM TABLE bench WITH DETAILS]")[0]

    def probes(self):
        ep = self.endpoints[0]
        version = query(ep, "SELECT version()")[0][0]
        addresses = sorted(n["desc"]["address"]["addressField"] for n in self.nodes_info())
        counts = [query(e, "SELECT count(*) FROM bench")[0][0] for e in self.endpoints]
        # сразу после создания таблицы реплики могли не успеть разъехаться по всем трём нодам
        wait_until(lambda: len(self._bench_replicas()[2]) == 3, 90, what="три реплики диапазона bench")
        _, lease, replicas, localities, voters = self._bench_replicas()
        value = int(query(ep, "SELECT cluster_logical_timestamp()")[0][0])
        wall, logical = split_hlc(value, time.time() * 1000)
        debug = self.stack.exec("crdb-1", "cockroach", "debug", "--help", check=False).stdout
        engine = sorted({line.strip() for line in debug.splitlines()
                         if "sstables" in line.lower() or "pebble" in line.lower()})[:2]
        return {
            "К2": axis("N", f"три равноправные ноды ({', '.join(addresses)}); таблица bench "
                            f"отвечает через каждую, строк: {counts}"),
            "К3": axis("partition-consensus",
                       f"SHOW RANGES FROM TABLE bench: реплики диапазона на нодах {replicas} "
                       f"({', '.join(localities)}), голосующих {len(voters)}, leaseholder — нода {lease}"),
            "К4": axis("hlc", f"cluster_logical_timestamp() = {value}: физическое время "
                              f"{wall_time_text(wall)} + логический счётчик {logical}"),
            "К5": isolation_probe(ep),
            "К6": axis("lsm", "`cockroach debug`: " + "; ".join(line[:90] for line in engine)),
            "К7": axis("postgresql", f"подключение по протоколу PostgreSQL; version() = '{version}'"),
        }
