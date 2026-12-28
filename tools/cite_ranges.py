"""Заменяет ссылки вида \\cite{a,b,c} на группу с диапазонами: [\\cite{a}--\\cite{c}, \\cite{e}].

Ключи упорядочиваются по номеру в списке литературы, подряд идущие номера даются диапазоном.
Скобки у \\cite снимаются переопределением \\@cite в преамбуле, поэтому группа печатается
как «[10–11, 18]». Номера берутся из настоящего \\cite, а не пишутся в текст буквами.

    python3 cite_ranges.py article.tex
"""
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
marker = "\\begin{thebibliography}{99}"
head, bibliography = text.split(marker, 1)
order = {key: number for number, key in enumerate(re.findall(r"\\bibitem\{([^}]+)\}", bibliography))}


def cite_group(match: "re.Match") -> str:
    keys = [key.strip() for key in match.group(1).split(",")]
    if not all(key in order for key in keys):
        return match.group(0)  # пример в комментарии преамбулы
    keys = sorted(set(keys), key=lambda key: order[key])
    parts, first = [], 0
    while first < len(keys):
        last = first
        while last + 1 < len(keys) and order[keys[last + 1]] == order[keys[last]] + 1:
            last += 1
        if first == last:
            parts.append(f"\\cite{{{keys[first]}}}")
        else:
            parts.append(f"\\cite{{{keys[first]}}}--\\cite{{{keys[last]}}}")
        first = last + 1
    return "[" + ", ".join(parts) + "]"


head, count = re.subn(r"\\cite\{([^}]*)\}", cite_group, head)
path.write_text(head + marker + bibliography, encoding="utf-8")
print(f"ссылок переписано: {count}, записей в списке: {len(order)}")
