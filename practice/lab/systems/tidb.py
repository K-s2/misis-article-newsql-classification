"""TiDB: PD (служба меток времени), три TiKV (Raft-хранилища), две SQL-ноды без состояния."""
from ..db import query, try_scalar
from ..dockerlab import wait_until
from ..probes import axis, http_json, isolation_probe, split_tso, wall_time_text
from .base import System


class TiDB(System):
    key, title = "tidb", "TiDB"
    project, compose, wire = "lab-tidb", "tidb.yaml", "mysql"
    user, password, dbname = "root", "", "test"
    text_type = "VARCHAR(255)"
    nodes = [("tidb-1", 4000), ("tidb-2", 4001)]
    data_services = ["pd", "tikv-1", "tikv-2", "tikv-3"]
    pd_api = "http://127.0.0.1:2379/pd/api/v1"

    scenarios = [
        {"name": "minority_down", "title": "отказ одного хранилища TiKV из трёх",
         "crash": ["tikv-2"], "revive": ["tikv-2"]},
        {"name": "majority_down", "title": "отказ двух хранилищ TiKV из трёх",
         "crash": ["tikv-2", "tikv-3"], "revive": ["tikv-2", "tikv-3"]},
        {"name": "tso_down", "title": "отказ PD — службы меток времени",
         "crash": ["pd"], "revive": ["pd"]},
    ]

    def bring_up(self):
        self.stack.up("pd")
        wait_until(lambda: http_json(self.pd_api + "/members"), 90, what="запуск PD")
        self.stack.up()
        self.wait_healthy(240)
        query(self.endpoints[0], "CREATE DATABASE IF NOT EXISTS test")

    def stores(self):
        return [s["store"]["state_name"] for s in http_json(self.pd_api + "/stores")["stores"]]

    def healthy(self):
        try:
            states = self.stores()
        except Exception:
            return False
        return sorted(states) == ["Up"] * 3 and try_scalar(self.endpoints[0], "SELECT 1") == 1

    def _bench_peers(self):
        return query(self.endpoints[0], "SELECT p.REGION_ID, p.STORE_ID, p.IS_LEADER "
                                         "FROM information_schema.TIKV_REGION_PEERS p "
                                         "WHERE p.REGION_ID IN (SELECT REGION_ID FROM "
                                         "information_schema.TIKV_REGION_STATUS "
                                         "WHERE TABLE_NAME = 'bench' AND IS_INDEX = 0) ORDER BY 1, 2")

    def _tso(self):
        """Метка времени выдаётся PD только внутри транзакции."""
        conn = self.endpoints[0].connect(statement_timeout_ms=15000)
        try:
            conn.run("BEGIN")
            value = int(conn.scalar("SELECT @@tidb_current_ts"))
            conn.run("COMMIT")
        finally:
            conn.close()
        return value

    def probes(self):
        ep = self.endpoints[0]
        version = query(ep, "SELECT VERSION()")[0][0]
        roles = query(ep, "SELECT type, count(*) FROM information_schema.CLUSTER_INFO "
                          "GROUP BY type ORDER BY type")
        counts = [query(e, "SELECT count(*) FROM bench")[0][0] for e in self.endpoints]
        # сразу после создания таблицы регион мог не получить трёх реплик
        wait_until(lambda: len(self._bench_peers()) == 3, 90, what="три реплики региона bench")
        peers = self._bench_peers()
        value = self._tso()
        wall, logical = split_tso(value)
        engine = query(ep, "SELECT DISTINCT `KEY`, VALUE FROM information_schema.CLUSTER_CONFIG "
                           "WHERE TYPE = 'tikv' AND `KEY` IN ('storage.engine', 'rocksdb.max-background-jobs') "
                           "ORDER BY `KEY`")
        tiflash = query(ep, "SELECT count(*) FROM information_schema.CLUSTER_INFO WHERE type = 'tiflash'")[0][0]
        engine_text = ", ".join(f"{key} = {val}" for key, val in engine)
        return {
            "К2": axis("N", f"роли узлов кластера: {', '.join(f'{t} — {n}' for t, n in roles)}; "
                            f"обе SQL-ноды равноправны, таблица bench отвечает через каждую (строк: {counts})"),
            "К3": axis("partition-consensus",
                       f"TIKV_REGION_PEERS: у региона {peers[0][0]} таблицы bench три реплики "
                       f"на хранилищах {[p[1] for p in peers]}, лидер — хранилище "
                       f"{[p[1] for p in peers if p[2] == 1][0]}"),
            "К4": axis("tso", f"@@tidb_current_ts = {value}: физическое время {wall_time_text(wall)} "
                              f"+ логический счётчик {logical}; метку выдаёт PD"),
            "К5": isolation_probe(ep),
            "К6": axis("lsm", f"конфигурация TiKV: {engine_text} (RocksDB, LSM); "
                              f"узлов TiFlash (колоночные реплики) в стенде: {tiflash}"),
            "К7": axis("mysql", f"подключение по протоколу MySQL; VERSION() = '{version}'"),
        }
