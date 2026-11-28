"""Leitura do índice HTML dos diretórios de dados abertos da CVM.

Cada linha do índice traz nome, data de modificação e tamanho. A "assinatura"
(data|tamanho) detecta arquivos reapresentados sem uma requisição HEAD por arquivo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ROW = re.compile(
    r'<a href="(?P<name>[^"?][^"]*)">[^<]*</a>\s+'
    r"(?P<mod>\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2})\s+(?P<size>\S+)"
)
_UNITS = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


def parse_size(text: str) -> int:
    """Converte '140M', '1.4K', '123' em bytes aproximados; '-' vira 0."""
    text = text.strip().upper()
    if not text or text == "-":
        return 0
    unit = text[-1]
    try:
        if unit in _UNITS:
            return int(float(text[:-1]) * _UNITS[unit])
        return int(float(text))
    except ValueError:
        return 0


@dataclass(frozen=True)
class Entry:
    name: str
    modified: str
    size: str

    @property
    def sig(self) -> str:
        return f"{self.modified}|{self.size}"

    @property
    def size_bytes(self) -> int:
        return parse_size(self.size)


def parse_index(html: str) -> dict[str, Entry]:
    """Arquivos do diretório (subdiretórios, terminados em '/', são ignorados)."""
    entries: dict[str, Entry] = {}
    for match in _ROW.finditer(html):
        name = match.group("name")
        if name.endswith("/"):
            continue
        entries[name] = Entry(name, match.group("mod"), match.group("size"))
    return entries
