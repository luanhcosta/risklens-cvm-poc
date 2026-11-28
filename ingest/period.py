"""Resolução e ajuste (clamp) de períodos.

Regra central: o período pedido pelo usuário nunca quebra uma fonte. Cada fonte
informa o primeiro e o último dado que possui; o período efetivo é a interseção.
Pedir 2000 para uma fonte que começa em 2010 gera um aviso, não um erro.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")
_BOUND = re.compile(r"^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$")


class PeriodError(ValueError):
    """Período inválido informado pelo usuário."""


def today() -> date:
    return datetime.now(TZ).date()


def parse_bound(value: object, *, is_end: bool, now: date | None = None) -> date:
    """Converte 'AAAA', 'AAAA-MM', 'AAAA-MM-DD' ou 'today' em data.

    Início: primeiro dia do período. Fim: último dia do período.
    """
    now = now or today()
    text = str(value).strip().lower()
    if text in {"today", "hoje"}:
        return now
    match = _BOUND.match(text)
    if not match:
        raise PeriodError(f"Período inválido: {value!r}. Use AAAA, AAAA-MM, AAAA-MM-DD ou 'today'.")
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) else (12 if is_end else 1)
    if not 1 <= month <= 12 or not 1900 <= year <= 2200:
        raise PeriodError(f"Período fora do intervalo válido: {value!r}.")
    last = calendar.monthrange(year, month)[1]
    if match.group(3):
        day = int(match.group(3))
        if not 1 <= day <= last:
            raise PeriodError(f"Dia inválido em {value!r}.")
    else:
        day = last if is_end else 1
    return date(year, month, day)


@dataclass(frozen=True)
class Effective:
    """Período efetivamente aplicável a uma fonte (ou item de fonte)."""

    requested_start: date
    requested_end: date
    start: date | None
    end: date | None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def empty(self) -> bool:
        return self.start is None or self.end is None


def clamp(
    requested_start: date,
    requested_end: date,
    earliest: date | None,
    latest: date | None,
    *,
    now: date | None = None,
) -> Effective:
    """Interseção entre o pedido e o que a fonte possui."""
    now = now or today()
    notes: list[str] = []

    end = requested_end
    if end > now:
        end = now
        notes.append(f"fim no futuro ajustado para hoje ({now.isoformat()})")
    if requested_start > end:
        raise PeriodError(
            f"Início ({requested_start.isoformat()}) posterior ao fim ({end.isoformat()})."
        )

    start = requested_start
    if earliest is not None and start < earliest:
        notes.append(
            f"início {requested_start:%Y-%m} anterior ao primeiro dado da fonte "
            f"({earliest:%Y-%m}); ajustado"
        )
        start = earliest
    if latest is not None and end > latest:
        notes.append(f"último dado publicado: {latest:%Y-%m}; fim ajustado")
        end = latest

    if start > end:
        notes.append("sem dados no intervalo pedido")
        return Effective(requested_start, requested_end, None, None, tuple(notes))
    return Effective(requested_start, requested_end, start, end, tuple(notes))


def overlaps(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    return a_start <= b_end and b_start <= a_end


def month_end(value: date) -> date:
    return date(value.year, value.month, calendar.monthrange(value.year, value.month)[1])


def shift_months(value: date, months: int) -> date:
    """Primeiro dia do mês deslocado em `months` meses."""
    index = value.year * 12 + (value.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)
