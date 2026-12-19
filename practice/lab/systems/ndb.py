"""MySQL Cluster (NDB): управляющий узел, два узла данных, два SQL-узла (mysqld)."""
import time

from ..db import query, try_scalar
from ..dockerlab import wait_until
from ..probes import axis, isolation_probe
from .base import System


class MySQLCluster(System):
    key, title = "ndb", "MySQL Cluster (NDB)"
    project, compose, wire = "lab-ndb", "ndb/compose.yaml", "mysql"
    user, password, dbname = "root", "ndb", "test"
    text_type, engine = "VARCHAR(255)", " ENGINE=NDBCLUSTER"
    nodes = [("ndb-sql-1", 23306), ("ndb-sql-2", 23307)]
    data_services = ["ndb-1", "ndb-2"]

    scenarios = [
        {"name": "data_node_down", "title": "отказ одного узла данных из двух",
         "crash": ["ndb-2"], "revive": ["ndb-2"]},
        {"name": "data_nodes_down", "title": "отказ обоих узлов данных",
         "crash": ["ndb-1", "ndb-2"], "revive": ["ndb-1", "ndb-2"]},
    ]

    def bring_up(self):
        self.stack.down()
        self.stack.up("ndb-mgmd")
        time.sleep(6)  # ndb_mgm -e SHOW ждёт подключения узлов данных, поэтому просто пауза
        self.stack.up()
        self.wait_healthy(300)

    def _nodes(self):
        return query(self.endpoints[0], "SELECT node_id, status FROM ndbinfo.nodes ORDER BY 1")

    def healthy(self):
        try:
            return [n for n, _ in self._nodes()] == [2, 3] and try_scalar(self.endpoints[0], "SELECT 1") == 1
        except Exception:
            return False

    def probes(self):
        ep = self.endpoints[0]
        version = query(ep, "SELECT VERSION()")[0][0]
        counts = [query(e, "SELECT count(*) FROM bench")[0][0] for e in self.endpoints]
        engine = query(ep, "SELECT ENGINE, COMMENT FROM information_schema.ENGINES WHERE ENGINE = 'NDBCLUSTER'")[0]
        connect = query(ep, "SHOW VARIABLES LIKE 'ndb_connectstring'")[0][1]
        nodes = self._nodes()
        memory = query(ep, "SELECT * FROM ndbinfo.memoryusage ORDER BY 1")
        return {
            "К2": axis("N", f"движок NDBCLUSTER в ядре сервера ({engine[1]}); SQL-узлы подключены к управляющему "
                            f"узлу (ndb_connectstring = {connect}); оба SQL-узла видят таблицу bench (строк: {counts})"),
            "К3": axis("sync-cluster",
                       f"в конфигурации кластера NoOfReplicas = 2 (каждая строка синхронно на двух узлах "
                       f"данных); узлы данных: {', '.join(f'{n} {st}' for n, st in nodes)}; поведение "
                       f"проверено сценариями отказов"),
            "К4": axis(None, "глобального порядка транзакций нет по построению; кодом не проверяется"),
            "К5": isolation_probe(ep),
            "К6": axis("in-memory-disk", f"движок NDBCLUSTER: {engine[1]}; данные в памяти узлов "
                                          f"данных (ndbinfo.memoryusage: {memory[:2]})"),
            "К7": axis("mysql", f"подключение по протоколу MySQL; VERSION() = '{version}'"),
        }
