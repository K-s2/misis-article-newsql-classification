"""Точка входа: `python -m lab run|down|report` (см. README.md)."""
import argparse
import json
import time
import traceback
from pathlib import Path

from .chaos import run_scenario
from .systems import SYSTEMS

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def cmd_run(args):
    RESULTS.mkdir(exist_ok=True)
    seconds = (4, 12, 20) if args.quick else (12, 30, 45)
    for key in args.system or sorted(SYSTEMS):
        system = SYSTEMS[key](ROOT)
        result = {"system": system.title, "key": key}
        started = time.time()
        print(f"\n=== {system.title}: подъём стенда", flush=True)
        try:
            system.bring_up()
            system.prepare()
            result["facts"] = system.facts()
            result["axes"] = system.probes()
            for name, item in result["axes"].items():
                print(f"  {name}: {item['code']} — {item['evidence'][:150]}", flush=True)
            if not args.skip_faults:
                result["faults"] = []
                for scenario in system.scenarios:
                    print(f"  сценарий «{scenario['title']}» ...", flush=True)
                    outcome = run_scenario(system, scenario, seconds=seconds)
                    result["faults"].append(outcome)
                    fault = outcome["fault"]
                    print(f"    с отказом: чтение {fault['read']['pct']} %, запись {fault['write']['pct']} %, "
                          f"RTO записи {outcome['rto_write_s']} с", flush=True)
                    try:
                        system.recover()
                    except Exception as exc:  # стенд не восстановился — фиксируем и идём дальше
                        result.setdefault("notes", []).append(
                            f"после сценария «{scenario['title']}» стенд не восстановился: {exc}")
                        print(f"    стенд не восстановился: {exc}", flush=True)
                        break
        except Exception as exc:  # стенд может не подняться — это тоже результат
            result["error"] = f"{type(exc).__name__}: {exc}"
            result["traceback"] = traceback.format_exc()
            print(f"  ОШИБКА: {result['error']}", flush=True)
        finally:
            if not args.keep:
                system.stack.down()
        result["seconds"] = round(time.time() - started)
        (RESULTS / f"{key}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    environment(RESULTS)
    from . import report
    report.build(RESULTS, ROOT)
    print(f"\nОтчёт обновлён: {ROOT / 'REPORT.md'}")


def cmd_down(args):
    for key in args.system or sorted(SYSTEMS):
        system = SYSTEMS[key](ROOT)
        system.stack.down()
        print(f"{system.title}: стенд остановлен")


def environment(results_dir):
    """Параметры машины Docker — чтобы числа отчёта было с чем сопоставлять."""
    import platform
    import subprocess
    info = {}
    try:
        raw = subprocess.run(["docker", "info", "--format",
                              "{{.MemTotal}} {{.NCPU}} {{.OperatingSystem}} {{.Architecture}}"],
                             capture_output=True, text=True, timeout=30).stdout.split()
        info = {"memory_gb": round(int(raw[0]) / 2**30, 1), "cpus": raw[1],
                "os": " ".join(raw[2:-1]), "machine": platform.machine()}
    except Exception:
        pass
    (results_dir / "_environment.json").write_text(json.dumps(info, ensure_ascii=False, indent=2),
                                                   encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lab", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="поднять стенд(ы), проверить признаки, инжектировать отказы")
    run.add_argument("--system", action="append", choices=sorted(SYSTEMS), help="только эти системы")
    run.add_argument("--skip-faults", action="store_true", help="без сценариев отказов")
    run.add_argument("--keep", action="store_true", help="не останавливать стенд после проверки")
    run.add_argument("--quick", action="store_true", help="короткие фазы (для отладки)")
    run.set_defaults(func=cmd_run)
    down = commands.add_parser("down", help="остановить стенд(ы)")
    down.add_argument("--system", action="append", choices=sorted(SYSTEMS))
    down.set_defaults(func=cmd_down)
    report_cmd = commands.add_parser("report", help="пересобрать REPORT.md из results/*.json")
    report_cmd.set_defaults(func=lambda args: __import__("lab.report", fromlist=["build"]).build(RESULTS, ROOT))
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
