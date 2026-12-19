"""Тонкая обёртка над `docker compose`: поднять стенд, уронить ноду (SIGKILL), вернуть её."""
import subprocess
import time


class Stack:
    def __init__(self, name, compose_file):
        self.name = name
        self.file = compose_file

    def compose(self, *args, check=True, timeout=900):
        cmd = ["docker", "compose", "-p", self.name, "-f", str(self.file), *args]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if check and proc.returncode != 0:
            raise RuntimeError(f"$ {' '.join(cmd)}\n{proc.stdout.strip()}\n{proc.stderr.strip()}")
        return proc

    def up(self, *services):
        return self.compose("up", "-d", "--force-recreate", *services)

    def kill(self, *services):
        """Аварийный отказ: процессу ноды отправляется SIGKILL (как отказ машины)."""
        return self.compose("kill", "-s", "KILL", *services)

    def start(self, *services):
        return self.compose("start", *services)

    def down(self):
        return self.compose("down", "-v", "--remove-orphans", "-t", "1", check=False)

    def exited(self):
        """Имена сервисов, контейнеры которых завершились (стенд сломан — ждать нечего)."""
        proc = self.compose("ps", "-a", "--format", "{{.Service}} {{.State}}", check=False)
        return [line.split()[0] for line in proc.stdout.splitlines()
                if line.split()[-1:] in (["exited"], ["dead"])]

    def exec(self, service, *cmd, check=True):
        return self.compose("exec", "-T", service, *cmd, check=check)


def wait_until(probe, timeout, interval=1.0, what="условие", broken=None):
    """Ждёт, пока probe() вернёт истину; бросает TimeoutError иначе.

    broken (если задан) — функция, возвращающая список сломанных частей стенда;
    как только он не пуст, ожидание прекращается сразу.
    """
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            if broken and broken():
                raise RuntimeError(f"контейнеры завершились: {', '.join(broken())}")
            if probe():
                return
        except RuntimeError:
            raise
        except Exception as exc:  # нода ещё не готова — пробуем дальше
            last = exc
        time.sleep(interval)
    raise TimeoutError(f"не дождались: {what} за {timeout:.0f} с ({last})")
