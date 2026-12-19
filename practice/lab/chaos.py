"""Сценарии отказов: во время нагрузки нода получает SIGKILL, позже возвращается в кластер.

Замеряются три окна: до отказа, с отказавшей нодой, после её возврата.
"""
import time

from .workload import Load, first_success, last_success, summarize


def run_scenario(system, scenario, seconds=(12, 30, 45), threads=4):
    baseline_s, fault_s, recovery_s = seconds
    crash, revive = scenario["crash"], scenario.get("revive", [])
    load = Load(system.endpoints, rows=system.rows, threads=threads)
    load.start()
    try:
        t0 = time.perf_counter()
        time.sleep(baseline_s)
        t_kill = time.perf_counter()
        system.stack.kill(*crash)
        t_killed = time.perf_counter()
        time.sleep(fault_s)
        t_revive = time.perf_counter()
        if revive:
            system.stack.start(*revive)
        t_restarted = time.perf_counter()
        time.sleep(recovery_s)
        t_end = time.perf_counter()
    finally:
        load.halt()
    events = load.events
    result = {
        "name": scenario["name"],
        "title": scenario["title"],
        "crash": crash,
        "revive": revive,
        "baseline": summarize(events, t0, t_kill),
        "fault": summarize(events, t_killed, t_revive),
        "recovery": summarize(events, t_restarted, t_end),
    }
    last_ok, next_ok = last_success(events, t_kill), first_success(events, t_killed, t_revive)
    result["unavailability_s"] = round(next_ok - last_ok, 2) if last_ok and next_ok else None
    result["recovered_during_fault"] = bool(next_ok)
    for op in ("read", "write"):
        moment = first_success(events, t_restarted, t_end, op)
        result[f"rto_{op}_s"] = round(moment - t_restarted, 2) if moment else None
    return result
