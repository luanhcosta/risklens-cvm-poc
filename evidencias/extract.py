"""Extração de texto por página (poppler `pdftotext`, sem -layout).

Texto normalizado da página (base dos offsets do contrato): cada linha com strip,
linhas vazias descartadas, linhas unidas por um espaço. Esta função devolve as LINHAS;
`texto_pagina()` faz a junção.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

# média de caracteres por página abaixo disso = PDF-imagem / sem texto útil (valor a calibrar;
# Localiza/IPI tem 817 caracteres em 6 páginas ≈ 136 por página)
LIMITE_CARACTERES_POR_PAGINA = 200
# página com menos que isso é considerada vazia (aviso texto_parcial)
LIMITE_PAGINA_VAZIA = 20


class ExtracaoErro(RuntimeError):
    pass


def normalizar_linhas(texto: str) -> list[str]:
    linhas = (linha.strip() for linha in texto.replace("\r", "").split("\n"))
    return [linha for linha in linhas if linha]


def texto_pagina(linhas: list[str]) -> str:
    return " ".join(linhas)


def extrair_paginas(pdf: Path, timeout: int = 120) -> list[list[str]]:
    """Linhas normalizadas de cada página (índice 0 = página 1)."""
    try:
        proc = subprocess.run(
            ["pdftotext", str(pdf), "-"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise ExtracaoErro("pdftotext (poppler) não está instalado") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExtracaoErro(f"pdftotext excedeu {timeout}s") from exc
    if proc.returncode != 0:
        raise ExtracaoErro(f"pdftotext falhou (código {proc.returncode}): {proc.stderr.strip()[:200]}")
    paginas = proc.stdout.split("\f")
    if paginas and not paginas[-1].strip():
        paginas.pop()  # pdftotext termina cada página com \f
    return [normalizar_linhas(p) for p in paginas]


def extrair_layout(pdf: Path, timeout: int = 120) -> list[str]:
    """Texto de cada página com `pdftotext -layout` (colunas preservadas por espaços). Só serve para ler
    tabelas: os offsets do contrato continuam sendo os do texto normalizado de `extrair_paginas`."""
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise ExtracaoErro("pdftotext (poppler) não está instalado") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExtracaoErro(f"pdftotext -layout excedeu {timeout}s") from exc
    if proc.returncode != 0:
        raise ExtracaoErro(f"pdftotext -layout falhou (código {proc.returncode}): {proc.stderr.strip()[:200]}")
    paginas = proc.stdout.split("\f")
    if paginas and not paginas[-1].strip():
        paginas.pop()
    return paginas


def total_caracteres(paginas: list[list[str]]) -> int:
    return sum(len(texto_pagina(p)) for p in paginas)


def texto_insuficiente(paginas: list[list[str]]) -> bool:
    if not paginas:
        return True
    return total_caracteres(paginas) / len(paginas) < LIMITE_CARACTERES_POR_PAGINA


def paginas_vazias(paginas: list[list[str]]) -> list[int]:
    return [i for i, p in enumerate(paginas, 1) if len(texto_pagina(p)) < LIMITE_PAGINA_VAZIA]
