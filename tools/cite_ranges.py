"""Приводит ссылки в тексте к виду с диапазонами и упорядочивает список литературы.

    python3 tools/cite_ranges.py article.tex

Что делает:
1. Список литературы переупорядочивается по первому появлению в тексте.
2. Каждая ссылка \\cite{a,b,c} записывается как [\\cite{a}--\\cite{c}] или
   [\\cite{a}, \\cite{b}--\\cite{d}]: ключи идут по номеру в списке, подряд идущие
   номера печатаются диапазоном. Скобки у \\cite снимаются в преамбуле, поэтому
   группа печатается как «[10–11, 18]».
3. Средние ключи диапазона из трёх и более номеров остаются в источнике настоящими
   \\cite внутри неотображаемого бокса: каждый источник процитирован в тексте,
   хотя в PDF напечатан только диапазон.

Повторный запуск безопасен: уже обработанные группы читаются обратно.
"""
import re
import sys
from pathlib import Path

BEGIN, END = "\\begin{thebibliography}{99}", "\\end{thebibliography}"
HIDDEN = "\\setbox0\\vbox{\\cite{%s}}"
CITE = r"\\cite\{([^{}]+)\}"
RANGE_OR_ONE = CITE + r"(?:--" + CITE + r")?"
GROUP = r"\[((?:" + RANGE_OR_ONE + r"|\\setbox0\\vbox\{\\cite\{[^{}]+\}\}|, )+)\]"


def flat_keys(group_text: str, number: dict) -> list[str]:
    """Ключи группы в том порядке, как они напечатаны; диапазоны разворачиваются."""
    keys = []
    inner = re.sub(r"\\setbox0\\vbox\{\\cite\{([^{}]+)\}\}", "", group_text)  # середина войдёт через диапазон
    for first, last in re.findall(RANGE_OR_ONE, inner):
        if last:
            keys += [k for k, n in sorted(number.items(), key=lambda pair: pair[1])
                     if number[first] <= n <= number[last]]
        else:
            keys.append(first)
    return keys


def main(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    head, rest = text.split(BEGIN, 1)
    bibliography, tail = rest.split(END, 1)
    items = {m.group(1): m.group(0).strip()
             for m in re.finditer(r"\\bibitem\{([^}]+)\}\s.*?(?=\n\s*\n\\bibitem|\Z)", bibliography, re.S)}
    number = {key: i for i, key in enumerate(items)}

    known = lambda keys: all(key in number for key in keys)

    # 1. вернуть группам исходный вид \cite{k1,k2,...}
    def flatten(match: re.Match) -> str:
        keys = flat_keys(match.group(1), number) if "\\cite{a}" not in match.group(1) else []
        return "\\cite{" + ",".join(keys) + "}" if keys and known(keys) else match.group(0)

    head = re.sub(GROUP, flatten, head)

    # 2. порядок первого появления (после шага 1 все ссылки развёрнуты в списки ключей;
    #    скрытые ссылки внутри диапазонов в порядок не вмешиваются)
    order = []
    head_visible = re.sub(r"\\setbox0\\vbox\{\\cite\{[^{}]+\}\}", "", head)
    for group in re.findall(CITE, head_visible):
        for key in group.split(","):
            if key in items and key not in order:
                order.append(key)
    assert all(key in items for key in order), [key for key in order if key not in items]
    assert all(key in order for key in items), [key for key in items if key not in order]
    number = {key: i for i, key in enumerate(order)}

    # 3. группы с диапазонами
    def build(match: re.Match) -> str:
        keys = [k.strip() for k in match.group(1).split(",")]
        if not known(keys):
            return match.group(0)  # пример в комментарии преамбулы
        keys = sorted(dict.fromkeys(keys), key=number.get)
        parts, first = [], 0
        while first < len(keys):
            last = first
            while last + 1 < len(keys) and number[keys[last + 1]] == number[keys[last]] + 1:
                last += 1
            if first == last:
                parts.append(f"\\cite{{{keys[first]}}}")
            else:
                middle = HIDDEN % ",".join(keys[first + 1:last]) if last - first >= 2 else ""
                parts.append(f"\\cite{{{keys[first]}}}--\\cite{{{keys[last]}}}{middle}")
            first = last + 1
        return "[" + ", ".join(parts) + "]"

    head = re.sub(CITE, build, head)
    text = head + BEGIN + "\n\n" + "\n\n".join(items[key] for key in order) + "\n\n" + END + tail
    path.write_text(text, encoding="utf-8")
    print(f"записей в списке: {len(order)}; диапазонов со скрытой серединой: {text.count(HIDDEN[:HIDDEN.index('%s')])}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
