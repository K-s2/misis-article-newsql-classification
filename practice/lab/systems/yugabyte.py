"""YugabyteDB: три ноды yugabyted (master + tserver), Raft по таблетам, гибридные часы."""
from ..db import query, try_scalar
from ..dockerlab import wait_until
from ..probes import axis, http_json, isolation_probe, split_hybrid_time, wall_time_text
from .base import System


class YugabyteDB(System):
    key, title = "yugabyte", "YugabyteDB"
    project, compose, wire = "lab-yugabyte", "yugabyte.yaml", "pg"
    user, password, dbname = "yugabyte", "yugabyte", "yugabyte"
    nodes = [("yb-1", 25433), ("yb-2", 25434), ("yb-3", 25435)]
    data_services = ["yb-1", "yb-2", "yb-3"]
    master = "http://127.0.0.1:27000/api/v1"
    tservers = {"yb-1": "http://127.0.0.1:29001/api/v1",
                "yb-2": "http://127.0.0.1:29002/api/v1",
                "yb-3": "http://127.0.0.1:29003/api/v1"}

    scenarios = [
        {"name": "minority_down", "title": "отказ одной ноды из трёх",
         "crash": ["yb-2"], "revive": ["yb-2"]},
        {"name": "majority_down", "title": "отказ двух нод из трёх",
         "crash": ["yb-2", "yb-3"], "revive": ["yb-2", "yb-3"]},
    ]

    def bring_up(self):
        # ноды поднимаются по одной: следующая подключается к уже работающей
        self.stack.down()
        self.stack.up("yb-1")
        wait_until(lambda: try_scalar(self.endpoints[0], "SELECT 1") == 1, 240, 2,
                   what="YSQL на yb-1", broken=self.stack.exited)
        for node in ("yb-2", "yb-3"):
            self.stack.up(node)
            wait_until(lambda node=node: self._alive(node), 240, 2,
                       what=f"подключение {node} к кластеру", broken=self.stack.exited)
        self.wait_healthy(240)

    def servers(self):
        """{хост: сведения} по серверам хранения (таблет-серверам) кластера."""
        return list(http_json(self.master + "/tablet-servers").values())[0]

    def _alive(self, node):
        info = self.servers().get(f"{node}:9000")
        return bool(info) and info["status"] == "ALIVE"

    def healthy(self):
        try:
            return sorted(self.servers()) == ["yb-1:9000", "yb-2:9000", "yb-3:9000"] and all(
                info["status"] == "ALIVE" for info in self.servers().values())
        except Exception:
            return False

    def bench_tablet(self):
        """Сведения о таблете таблицы bench (таблет один, реплики на всех нодах)."""
        tablets = http_json(self.tservers["yb-1"] + "/tablets")
        return next(t for t in tablets.values() if t["table_name"] == "bench")

    def probes(self):
        ep = self.endpoints[0]
        version = query(ep, "SELECT version()")[0][0]
        servers = query(ep, "SELECT host, zone FROM yb_servers() ORDER BY host")
        counts = [query(e, "SELECT count(*) FROM bench")[0][0] for e in self.endpoints]
        wait_until(lambda: len(self.bench_tablet()["raft_config"]) == 3, 120,
                   what="три реплики таблета bench")
        tablet = self.bench_tablet()
        leader = next(entry["LEADER"] for entry in tablet["raft_config"] if "LEADER" in entry)
        followers = [entry["FOLLOWER"] for entry in tablet["raft_config"] if "FOLLOWER" in entry]
        value = query(ep, "SELECT yb_get_current_hybrid_time_lsn()")[0][0]
        wall_us, logical = split_hybrid_time(value)
        docdb = query(ep, "SELECT count(*) FROM pg_settings WHERE name ILIKE '%docdb%'")[0][0]
        return {
            "К2": axis("N", f"yb_servers(): {len(servers)} равноправных сервера "
                            f"({', '.join(host + ' (' + zone + ')' for host, zone in servers)}); "
                            f"таблица bench отвечает через каждую ноду (строк: {counts})"),
            "К3": axis("partition-consensus",
                       f"таблет таблицы bench: конфигурация Raft — лидер {leader}, "
                       f"последователи {', '.join(followers)}; по одной реплике в каждой ноде"),
            "К4": axis("hlc", f"yb_get_current_hybrid_time_lsn() = {value}: физическое время "
                              f"{wall_time_text(wall_us // 1000)} + логический счётчик {logical}"),
            "К5": isolation_probe(ep),
            "К6": axis("lsm", f"данные таблицы лежат в SST-файлах (num_sst_files = {tablet['num_sst_files']}, "
                              f"LSM); слой DocDB: {docdb} параметров yb_*docdb* в pg_settings"),
            "К7": axis("postgresql", f"подключение по протоколу PostgreSQL; version() = "
                                     f"'{version.split(',')[0]}'"),
        }
