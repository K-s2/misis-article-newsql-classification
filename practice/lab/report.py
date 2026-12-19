"""Сборка REPORT.md из результатов прогонов (results/*.json) и утверждений статьи (profiles.json)."""
import json
from datetime import date

CHECKED_AXES = ("К2", "К3", "К4", "К5", "К6", "К7")

# Ожидания взяты из таблицы статьи «Отображение признаков в классы сценариев отказов».
EXPECTATIONS = {
    "minority_down": ("К3, Raft/Paxos: отказ меньшинства копий безвреден", "minority"),
    "majority_down": ("К3, Raft/Paxos: отказ большинства — только чтение", "majority"),
    "tso_down": ("К4, TSO: недоступность службы меток останавливает транзакции", "tso"),
    "coordinator_down": ("К2, M: отказ координатора в контуре", "coordinator"),
    "worker_down": ("К3, 2PC + репликация шардов: шарды на отказавшем узле недоступны", "worker"),
    "data_node_down": ("К3, синхронная кластерная репликация: копия на другом узле выручает", "minority"),
    "data_nodes_down": ("К6, in-memory: без узлов данных доступности нет", "coordinator"),
}


def _pct(part):
    return part["pct"] if part["pct"] is not None else 0.0


def verdict(fault):
    """Сравнивает ожидание статьи с измеренной доступностью чтения и записи во время отказа."""
    rule = EXPECTATIONS.get(fault["name"])
    if rule is None:
        return "нет ожидания в статье"
    read, write = _pct(fault["fault"]["read"]), _pct(fault["fault"]["write"])
    kind = rule[1]
    if kind == "minority":
        return "подтверждается" if write >= 99 else f"не подтверждается (запись доступна на {write:g} %)"
    if kind == "majority":
        if read >= 99 and write <= 1:
            return "подтверждается"
        if read <= 1 and write <= 1:
            return "не подтверждается: недоступны и чтение, и запись"
        return "частично"
    if kind == "tso":
        return "подтверждается" if write <= 1 else f"не подтверждается (запись доступна на {write:g} %)"
    if kind == "coordinator":
        return "подтверждается" if read <= 1 and write <= 1 else f"не подтверждается (запись {write:g} %)"
    if kind == "worker":
        if 1 < write < 99:
            return "подтверждается при факторе репликации шардов 1 (в стенде)"
        return "не подтверждается" if write >= 99 else "отказали все операции"
    return "—"


def axis_verdict(claimed, observed):
    if observed is None:
        return "не проверяется кодом"
    if claimed is None:
        return "в статье значения нет"
    if claimed == observed:
        return "совпало"
    if claimed.startswith(observed.split("-")[0]) or observed.startswith(claimed.split("-")[0]):
        return "частично"
    return "расхождение"


def build(results_dir, root):
    profiles = json.loads((root / "profiles.json").read_text(encoding="utf-8"))
    runs = {path.stem: json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(results_dir.glob("*.json")) if not path.stem.startswith("_")}
    env_path = results_dir / "_environment.json"
    env = json.loads(env_path.read_text(encoding="utf-8")) if env_path.exists() else {}
    out = ["# Отчёт по практикуму", "",
           f"Прогоны: {', '.join(sorted(runs)) or 'нет'}. Дата сборки: {date.today().isoformat()}.", ""]
    if env:
        out += [f"Стенд: Docker VM {env.get('memory_gb')} ГБ памяти, {env.get('cpus')} CPU, "
                f"{env.get('machine')}; {env.get('os')}.", ""]

    out += ["## 1. Какие системы из таблицы статьи подняты", "",
            "| Система | Стенд | Проверенная версия | Статус |", "|---|---|---|---|"]
    for key, system in profiles["systems"].items():
        run = runs.get(key)
        if run is None:
            status = "не поднята: " + system["reason"] if not system.get("raised", True) else "нет данных прогона"
            out.append(f"| {system['name']} | — | — | {status} |")
            continue
        note = f"; ошибка: {run['error']}" if run.get("error") else ""
        out.append(f"| {system['name']} | {system['stand']} | {run.get('facts', {}).get('version', '?')[:70]} | "
                   f"прогнан за {run.get('seconds')} с{note} |")
    out.append("")

    out += ["## 2. Профили, восстановленные кодом", "",
            "К1 (генезис) и К4 у систем с координатором кодом не проверяются — это история разработки "
            "и отсутствие механизма, а не наблюдаемое поведение.", ""]
    tally = {}
    for key, system in profiles["systems"].items():
        run = runs.get(key)
        if not run or "axes" not in run:
            continue
        out += [f"### {system['name']}", "",
                "| Признак | В статье | Наблюдено кодом | Вердикт | Чем подтверждено |", "|---|---|---|---|---|"]
        for i, axis in enumerate(CHECKED_AXES):
            item = run["axes"].get(axis, {})
            claimed, observed = system["codes"].get(axis), item.get("code")
            verdict_text = axis_verdict(claimed, observed)
            tally[verdict_text] = tally.get(verdict_text, 0) + 1
            names = profiles["axes"][axis]["values"]
            out.append(f"| {axis} | {system['table'][i + 1]} | {names.get(observed, '—')} | {verdict_text} | "
                       f"{item.get('evidence', '')} |".replace("\n", " "))
        out.append("")
    out += ["Итог по проверяемым ячейкам: " + ", ".join(f"{k} — {v}" for k, v in sorted(tally.items())) + ".", ""]

    out += ["## 3. Сценарии отказов", "",
            "Нода получает SIGKILL во время нагрузки (4 потока, чтение и запись по первичному ключу); "
            "в скобках — доля успешных операций за время отказа. RTO — время до первой успешной записи "
            "после возврата ноды.", ""]
    for key, system in profiles["systems"].items():
        run = runs.get(key)
        if not run or not run.get("faults"):
            continue
        out += [f"### {system['name']}", "",
                "| Сценарий | Ожидание статьи | Чтение | Запись | Простой после отказа, с | RTO записи, с | Вердикт |",
                "|---|---|---|---|---|---|---|"]
        for fault in run["faults"]:
            f = fault["fault"]
            gap = fault.get("unavailability_s")
            rto = fault.get("rto_write_s")
            out.append(f"| {fault['title']} | {EXPECTATIONS.get(fault['name'], ('—',))[0]} | "
                       f"{_pct(f['read']):g} % | {_pct(f['write']):g} % | {gap if gap is not None else 'всё окно'} | "
                       f"{rto if rto is not None else 'не восстановилась'} | {verdict(fault)} |")
        out.append("")

    for note in notes(profiles, runs):
        out.append(f"- {note}")
    out.append("")

    out += ["## 5. Нагрузка без отказов", "",
            "| Система | Оп/с | Чтение p50 / p99, мс | Запись p50 / p99, мс |", "|---|---|---|---|"]
    for key, system in profiles["systems"].items():
        run = runs.get(key)
        if not run or not run.get("faults"):
            continue
        base = run["faults"][0]["baseline"]
        r, w = base["read"], base["write"]
        out.append(f"| {system['name']} | {base['ops_per_s']} | {r['p50_ms']} / {r['p99_ms']} | "
                   f"{w['p50_ms']} / {w['p99_ms']} |")
    out += ["", "Числа сравнимы только по порядку величины: стенды различаются по числу контейнеров и "
            "архитектуре, MySQL Cluster работает через эмуляцию amd64.", ""]
    (root / "REPORT.md").write_text("\n".join(out), encoding="utf-8")


def notes(profiles, runs):
    """Замечания к статье — только те, что следуют из данных прогонов."""
    found = []
    majority = []
    for key, system in profiles["systems"].items():
        run = runs.get(key)
        if not run or "axes" not in run:
            continue
        for i, axis in enumerate(CHECKED_AXES):
            item = run["axes"].get(axis, {})
            verdict_text = axis_verdict(system["codes"].get(axis), item.get("code"))
            if verdict_text in ("расхождение", "частично"):
                names = profiles["axes"][axis]["values"]
                found.append(f"{axis}, {system['name']}: в статье — «{system['table'][i + 1]}», "
                             f"кодом наблюдено — «{names.get(item.get('code'), '—')}» "
                             f"({verdict_text}).")
        for fault in run.get("faults", []):
            if fault["name"] == "majority_down":
                majority.append((system["name"], verdict(fault)))
    not_read_only = [name for name, v in majority if v.startswith("не подтверждается")]
    if not_read_only:
        found.insert(0, "К3, строка «Raft/Paxos: отказ большинства — только чтение»: у "
                       + ", ".join(not_read_only) + " при потере кворума недоступны и чтение, "
                       "и запись — чтение тоже требует кворума.")
    if any("MySQL Cluster (NDB): в статье — «read committed», кодом наблюдено — «snapshot»" in n
               for n in found):
        found.append("К5, MySQL Cluster (NDB): серверная переменная — REPEATABLE-READ, и тест показал "
                     "повторяющееся чтение; это может быть особенностью SQL-узла, а не движка NDB — "
                     "вывод для статьи требует отдельной проверки.")
    return found
