"""Стенды: как поднять систему, что у неё проверить и какие отказы инжектировать."""
from .base import System
from .citus import Citus
from .cockroach import CockroachDB
from .ndb import MySQLCluster
from .tidb import TiDB
from .yugabyte import YugabyteDB

SYSTEMS = {cls.key: cls for cls in (CockroachDB, YugabyteDB, TiDB, Citus, MySQLCluster)}
