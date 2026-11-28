#!/usr/bin/env python3
"""Gera um perfil exploratório, somente leitura, das fontes locais da POC."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterable, Iterator


PROJECT_DIR = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_DIR / "data" / "raw"
DEFAULT_OUTPUT = PROJECT_DIR / "outputs" / "data_analysis" / "source_profile.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Perfila as fontes locais do RiskLens CVM.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args()


def file_inventory(path: Path) -> dict[str, object]:
    files = [item for item in path.rglob("*") if item.is_file()]
    return {
        "file_count": len(files),
        "bytes": sum(item.stat().st_size for item in files),
    }


def open_zip_rows(archive: Path, member: str) -> Iterator[dict[str, str]]:
    with zipfile.ZipFile(archive) as zf:
        with zf.open(member) as raw:
            text = io.TextIOWrapper(raw, encoding="cp1252", newline="")
            yield from csv.DictReader(text, delimiter=";")


def open_csv_rows(path: Path, delimiter: str = ";", encoding: str = "cp1252") -> Iterator[dict[str, str]]:
    with path.open("r", encoding=encoding, newline="") as handle:
        yield from csv.DictReader(handle, delimiter=delimiter)


def count_zip_rows(archive: Path, member: str) -> int:
    lines = 0
    with zipfile.ZipFile(archive) as zf:
        with zf.open(member) as raw:
            while chunk := raw.read(1024 * 1024):
                lines += chunk.count(b"\n")
    return max(0, lines - 1)


def zip_members(archive: Path) -> list[dict[str, object]]:
    with zipfile.ZipFile(archive) as zf:
        return [
            {
                "name": info.filename,
                "compressed_bytes": info.compress_size,
                "uncompressed_bytes": info.file_size,
            }
            for info in zf.infolist()
            if not info.is_dir()
        ]


def safe_float(value: str | None, decimal_comma: bool = False) -> float | None:
    if value is None:
        return None
    text = value.strip().strip('"')
    if not text:
        return None
    if decimal_comma:
        text = text.replace(".", "").replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def date_bounds(values: Iterable[str]) -> dict[str, str | None]:
    present = [value for value in values if value]
    return {"min": min(present) if present else None, "max": max(present) if present else None}


def top(counter: Counter[str], limit: int = 10) -> list[dict[str, object]]:
    return [{"value": key, "count": value} for key, value in counter.most_common(limit)]


def profile_ipe() -> dict[str, object]:
    directory = RAW_DIR / "cvm" / "ipe"
    archives = sorted(directory.glob("ipe_cia_aberta_*.zip"))
    latest = archives[-1]
    member = latest.stem + ".csv"
    rows = 0
    companies: set[str] = set()
    categories: Counter[str] = Counter()
    types: Counter[str] = Counter()
    references: list[str] = []
    deliveries: list[str] = []
    link_count = 0
    future_reference_count = 0
    implausible_reference_count = 0
    columns: list[str] = []
    for row in open_zip_rows(latest, member):
        rows += 1
        if not columns:
            columns = list(row)
        companies.add(row.get("Codigo_CVM", ""))
        categories[row.get("Categoria", "")] += 1
        types[row.get("Tipo", "")] += 1
        references.append(row.get("Data_Referencia", ""))
        deliveries.append(row.get("Data_Entrega", ""))
        link_count += bool(row.get("Link_Download"))
        reference = row.get("Data_Referencia", "")
        delivery = row.get("Data_Entrega", "")
        future_reference_count += bool(reference and delivery and reference > delivery)
        implausible_reference_count += bool(reference and reference > "2027-12-31")
    yearly_rows = {
        re.search(r"(\d{4})", archive.name).group(1): count_zip_rows(archive, archive.stem + ".csv")
        for archive in archives
    }
    return {
        "grain": "um protocolo/documento entregue por companhia e versão",
        "latest_archive": latest.name,
        "coverage_years": [min(yearly_rows), max(yearly_rows)],
        "yearly_rows": yearly_rows,
        "latest_rows": rows,
        "latest_unique_companies": len(companies - {""}),
        "reference_date": date_bounds(references),
        "delivery_date": date_bounds(deliveries),
        "download_link_coverage": link_count / rows if rows else None,
        "reference_after_delivery_count": future_reference_count,
        "reference_after_2027_count": implausible_reference_count,
        "top_categories": top(categories),
        "top_types": top(types),
        "columns": columns,
    }


def profile_statement_family(prefix: str) -> dict[str, object]:
    directory = RAW_DIR / "cvm" / prefix
    archives = sorted(directory.glob(f"{prefix}_cia_aberta_*.zip"))
    latest = archives[-1]
    year = re.search(r"(\d{4})", latest.name).group(1)
    members = zip_members(latest)
    row_counts = {item["name"]: count_zip_rows(latest, str(item["name"])) for item in members}
    dre_member = f"{prefix}_cia_aberta_DRE_con_{year}.csv"
    companies: set[str] = set()
    accounts: set[str] = set()
    scales: Counter[str] = Counter()
    exercise_order: Counter[str] = Counter()
    references: list[str] = []
    columns: list[str] = []
    for row in open_zip_rows(latest, dre_member):
        if not columns:
            columns = list(row)
        companies.add(row.get("CD_CVM", ""))
        accounts.add(row.get("CD_CONTA", ""))
        scales[row.get("ESCALA_MOEDA", "")] += 1
        exercise_order[row.get("ORDEM_EXERC", "")] += 1
        references.append(row.get("DT_REFER", ""))
    return {
        "grain": "uma conta contábil por companhia, demonstração, período, versão e ordem de exercício",
        "latest_archive": latest.name,
        "coverage_years": [re.search(r"(\d{4})", archives[0].name).group(1), year],
        "latest_member_count": len(members),
        "latest_total_rows": sum(row_counts.values()),
        "latest_rows_by_member": row_counts,
        "dre_consolidated": {
            "rows": row_counts[dre_member],
            "unique_companies": len(companies - {""}),
            "unique_accounts": len(accounts - {""}),
            "reference_date": date_bounds(references),
            "currency_scales": top(scales),
            "exercise_order": top(exercise_order),
            "columns": columns,
        },
        "members": [item["name"] for item in members],
    }


def profile_fca() -> dict[str, object]:
    directory = RAW_DIR / "cvm" / "fca"
    archives = sorted(directory.glob("fca_cia_aberta_*.zip"))
    latest = archives[-1]
    year = re.search(r"(\d{4})", latest.name).group(1)
    geral_member = f"fca_cia_aberta_geral_{year}.csv"
    security_member = f"fca_cia_aberta_valor_mobiliario_{year}.csv"
    companies: set[str] = set()
    active = 0
    sectors: Counter[str] = Counter()
    references: list[str] = []
    geral_columns: list[str] = []
    geral_rows = 0
    for row in open_zip_rows(latest, geral_member):
        geral_rows += 1
        if not geral_columns:
            geral_columns = list(row)
        companies.add(row.get("Codigo_CVM", ""))
        active += row.get("Situacao_Registro_CVM") == "Ativo"
        sectors[row.get("Setor_Atividade", "")] += 1
        references.append(row.get("Data_Referencia", ""))
    tickers: set[str] = set()
    markets: Counter[str] = Counter()
    securities: Counter[str] = Counter()
    security_columns: list[str] = []
    security_rows = 0
    for row in open_zip_rows(latest, security_member):
        security_rows += 1
        if not security_columns:
            security_columns = list(row)
        ticker = row.get("Codigo_Negociacao", "")
        if ticker:
            tickers.add(ticker)
        markets[row.get("Mercado", "")] += 1
        securities[row.get("Valor_Mobiliario", "")] += 1
    return {
        "grain": "cadastro anual da companhia e tabelas-filhas por documento/versão",
        "latest_archive": latest.name,
        "coverage_years": [re.search(r"(\d{4})", archives[0].name).group(1), year],
        "members": [item["name"] for item in zip_members(latest)],
        "general": {
            "rows": geral_rows,
            "unique_companies": len(companies - {""}),
            "active_records": active,
            "reference_date": date_bounds(references),
            "top_sectors": top(sectors),
            "columns": geral_columns,
        },
        "securities": {
            "rows": security_rows,
            "unique_tickers": len(tickers),
            "top_markets": top(markets),
            "top_security_types": top(securities),
            "columns": security_columns,
        },
    }


def profile_company_registry() -> dict[str, object]:
    path = RAW_DIR / "cvm" / "cad_cia_aberta" / "cad_cia_aberta.csv"
    rows = 0
    companies: set[str] = set()
    situations: Counter[str] = Counter()
    sectors: Counter[str] = Counter()
    registration_dates: list[str] = []
    columns: list[str] = []
    for row in open_csv_rows(path):
        rows += 1
        if not columns:
            columns = list(row)
        companies.add(row.get("CD_CVM", ""))
        situations[row.get("SIT", "")] += 1
        sectors[row.get("SETOR_ATIV", "")] += 1
        registration_dates.append(row.get("DT_REG", ""))
    return {
        "grain": "uma companhia aberta no cadastro corrente da CVM",
        "rows": rows,
        "unique_company_codes": len(companies - {""}),
        "registration_date": date_bounds(registration_dates),
        "top_situations": top(situations),
        "top_sectors": top(sectors),
        "columns": columns,
    }


def profile_fund_registry() -> dict[str, object]:
    directory = RAW_DIR / "cvm" / "cad_fundos"
    modern = directory / "registro_fundo_classe.zip"
    modern_profiles: dict[str, object] = {}
    with zipfile.ZipFile(modern) as zf:
        for member in ["registro_fundo.csv", "registro_classe.csv", "registro_subclasse.csv"]:
            rows = 0
            situations: Counter[str] = Counter()
            identifiers: set[str] = set()
            columns: list[str] = []
            with zf.open(member) as raw:
                text = io.TextIOWrapper(raw, encoding="cp1252", newline="")
                for row in csv.DictReader(text, delimiter=";"):
                    rows += 1
                    if not columns:
                        columns = list(row)
                    situations[row.get("Situacao", "")] += 1
                    id_column = "CNPJ_Fundo" if member == "registro_fundo.csv" else (
                        "CNPJ_Classe" if member == "registro_classe.csv" else "ID_Subclasse"
                    )
                    if row.get(id_column):
                        identifiers.add(row[id_column])
            modern_profiles[member] = {
                "rows": rows,
                "unique_identifiers": len(identifiers),
                "top_situations": top(situations),
                "columns": columns,
            }
    legacy = directory / "cad_fi.csv"
    legacy_rows = 0
    legacy_columns: list[str] = []
    legacy_situations: Counter[str] = Counter()
    for row in open_csv_rows(legacy):
        legacy_rows += 1
        if not legacy_columns:
            legacy_columns = list(row)
        legacy_situations[row.get("SIT", "")] += 1
    return {
        "grain": "cadastro moderno separado em fundo, classe e subclasse; cadastro legado por CNPJ de fundo",
        "modern": modern_profiles,
        "legacy_current": {
            "rows": legacy_rows,
            "top_situations": top(legacy_situations),
            "columns": legacy_columns,
        },
        "legacy_history_members": [item["name"] for item in zip_members(directory / "cad_fi_hist.zip")],
    }


def profile_cda() -> dict[str, object]:
    directory = RAW_DIR / "cvm" / "cda"
    archives = sorted(directory.glob("cda_fi_*.zip"))
    latest = archives[-1]
    competence = re.search(r"(\d{6})", latest.name).group(1)
    members = zip_members(latest)
    row_counts = {item["name"]: count_zip_rows(latest, str(item["name"])) for item in members}
    asset_member = f"cda_fi_BLC_4_{competence}.csv"
    pl_member = f"cda_fi_PL_{competence}.csv"
    rows = 0
    funds: set[str] = set()
    tickers: set[str] = set()
    isins: set[str] = set()
    asset_types: Counter[str] = Counter()
    applications: Counter[str] = Counter()
    competence_dates: list[str] = []
    positive_market_value = 0.0
    columns: list[str] = []
    for row in open_zip_rows(latest, asset_member):
        rows += 1
        if not columns:
            columns = list(row)
        funds.add(row.get("CNPJ_FUNDO_CLASSE", ""))
        if row.get("CD_ATIVO"):
            tickers.add(row["CD_ATIVO"])
        if row.get("CD_ISIN"):
            isins.add(row["CD_ISIN"])
        asset_types[row.get("TP_ATIVO", "")] += 1
        applications[row.get("TP_APLIC", "")] += 1
        competence_dates.append(row.get("DT_COMPTC", ""))
        value = safe_float(row.get("VL_MERC_POS_FINAL"))
        if value is not None and value > 0:
            positive_market_value += value
    pl_rows = 0
    pl_funds: set[str] = set()
    pl_values: list[float] = []
    pl_columns: list[str] = []
    for row in open_zip_rows(latest, pl_member):
        pl_rows += 1
        if not pl_columns:
            pl_columns = list(row)
        pl_funds.add(row.get("CNPJ_FUNDO_CLASSE", ""))
        value = safe_float(row.get("VL_PATRIM_LIQ"))
        if value is not None:
            pl_values.append(value)
    return {
        "grain": "uma posição por fundo/classe, bloco de ativo e competência; PL em arquivo separado",
        "coverage_competences": [
            re.search(r"(\d{6})", archives[0].name).group(1),
            competence,
        ],
        "archive_count": len(archives),
        "latest_archive": latest.name,
        "latest_total_rows": sum(row_counts.values()),
        "latest_rows_by_member": row_counts,
        "asset_block_4": {
            "rows": rows,
            "unique_funds": len(funds - {""}),
            "unique_asset_codes": len(tickers),
            "unique_isins": len(isins),
            "competence_date": date_bounds(competence_dates),
            "positive_market_value_sum_brl": positive_market_value,
            "top_asset_types": top(asset_types),
            "top_application_types": top(applications),
            "columns": columns,
        },
        "net_asset_value": {
            "rows": pl_rows,
            "unique_funds": len(pl_funds - {""}),
            "total_brl": sum(pl_values),
            "negative_count": sum(value < 0 for value in pl_values),
            "columns": pl_columns,
        },
        "members": [item["name"] for item in members],
    }


def profile_daily_funds() -> dict[str, object]:
    directory = RAW_DIR / "cvm" / "inf_diario"
    archives = sorted(directory.glob("inf_diario_fi_*.zip"))
    latest = archives[-1]
    competence = re.search(r"(\d{6})", latest.name).group(1)
    member = f"inf_diario_fi_{competence}.csv"
    rows = 0
    funds: set[str] = set()
    dates: list[str] = []
    columns: list[str] = []
    pl_values: list[float] = []
    quota_values: list[float] = []
    for row in open_zip_rows(latest, member):
        rows += 1
        if not columns:
            columns = list(row)
        funds.add(row.get("CNPJ_FUNDO_CLASSE", ""))
        dates.append(row.get("DT_COMPTC", ""))
        pl = safe_float(row.get("VL_PATRIM_LIQ"))
        quota = safe_float(row.get("VL_QUOTA"))
        if pl is not None:
            pl_values.append(pl)
        if quota is not None:
            quota_values.append(quota)
    monthly_rows = {
        re.search(r"(\d{6})", archive.name).group(1): count_zip_rows(
            archive,
            f"inf_diario_fi_{re.search(r'(\d{6})', archive.name).group(1)}.csv",
        )
        for archive in archives
    }
    return {
        "grain": "uma observação diária por fundo/classe e, quando aplicável, subclasse",
        "coverage_competences": [min(monthly_rows), max(monthly_rows)],
        "monthly_rows": monthly_rows,
        "latest_archive": latest.name,
        "latest_rows": rows,
        "latest_unique_funds": len(funds - {""}),
        "latest_date": date_bounds(dates),
        "missing_net_asset_value": rows - len(pl_values),
        "missing_quota": rows - len(quota_values),
        "columns": columns,
    }


def parse_bcb_date(value: str) -> str:
    return datetime.strptime(value.strip().strip('"'), "%d/%m/%Y").date().isoformat()


def profile_bcb() -> dict[str, object]:
    directory = RAW_DIR / "bcb" / "sgs"
    groups: dict[str, list[Path]] = defaultdict(list)
    for path in sorted(directory.glob("*.csv")):
        groups[path.name.split("_", 1)[0]].append(path)
    labels = {
        "1": "USD/BRL venda",
        "12": "CDI diário",
        "432": "Meta Selic",
        "433": "IPCA mensal",
        "1178": "Selic anualizada base 252",
    }
    result: dict[str, object] = {}
    for code, paths in groups.items():
        rows = 0
        dates: list[str] = []
        values: list[float] = []
        for path in paths:
            for row in open_csv_rows(path, delimiter=";", encoding="utf-8-sig"):
                rows += 1
                dates.append(parse_bcb_date(row["data"]))
                value = safe_float(row.get("valor"), decimal_comma=True)
                if value is not None:
                    values.append(value)
        result[code] = {
            "name": labels[code],
            "files": [path.name for path in paths],
            "rows": rows,
            "date": date_bounds(dates),
            "missing_values": rows - len(values),
            "min_value": min(values) if values else None,
            "max_value": max(values) if values else None,
            "last_value": values[-1] if values else None,
            "columns": ["data", "valor"],
        }
    return {
        "grain": "uma observação por data e série SGS; frequência depende da série",
        "series": result,
    }


def profile_yahoo() -> dict[str, object]:
    path = RAW_DIR / "yahoo" / "prices_daily_long.csv"
    rows = 0
    symbols: set[str] = set()
    dates: list[str] = []
    missing_close = 0
    dividends = 0
    splits = 0
    columns: list[str] = []
    coverage: dict[str, dict[str, object]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows += 1
            if not columns:
                columns = list(row)
            symbol = row["Ticker_Yahoo"]
            date = row["Date"]
            symbols.add(symbol)
            dates.append(date)
            missing_close += not row.get("Close")
            dividend = safe_float(row.get("Dividends")) or 0.0
            split = safe_float(row.get("Stock Splits")) or 0.0
            dividends += dividend != 0
            splits += split != 0
            info = coverage.setdefault(symbol, {"rows": 0, "first": date, "last": date})
            info["rows"] = int(info["rows"]) + 1
            info["first"] = min(str(info["first"]), date)
            info["last"] = max(str(info["last"]), date)
    shortest = sorted(
        ({"symbol": symbol, **info} for symbol, info in coverage.items()),
        key=lambda item: int(item["rows"]),
    )[:8]
    metadata = json.loads((RAW_DIR / "yahoo" / "collection_metadata.json").read_text(encoding="utf-8"))
    return {
        "grain": "uma observação diária por ticker em dia de negociação",
        "rows": rows,
        "unique_symbols": len(symbols),
        "date": date_bounds(dates),
        "missing_close": missing_close,
        "dividend_event_rows": dividends,
        "split_event_rows": splits,
        "shortest_histories": shortest,
        "columns": columns,
        "collection_metadata": metadata,
    }


def normalize_cvm_code(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    return str(int(digits)) if digits else ""


def profile_join_readiness() -> dict[str, object]:
    universe_path = RAW_DIR / "yahoo" / "universe.csv"
    universe: set[str] = set()
    with universe_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            ticker = row.get("ticker_b3", "")
            if ticker and ticker != "^BVSP":
                universe.add(ticker)

    fca_archive = RAW_DIR / "cvm" / "fca" / "fca_cia_aberta_2026.zip"
    ticker_to_cnpj: dict[str, str] = {}
    for row in open_zip_rows(fca_archive, "fca_cia_aberta_valor_mobiliario_2026.csv"):
        ticker = row.get("Codigo_Negociacao", "")
        if ticker:
            ticker_to_cnpj[ticker] = row.get("CNPJ_Companhia", "")
    cnpj_to_cvm: dict[str, str] = {}
    for row in open_zip_rows(fca_archive, "fca_cia_aberta_geral_2026.csv"):
        cnpj_to_cvm[row.get("CNPJ_Companhia", "")] = normalize_cvm_code(row.get("Codigo_CVM", ""))
    matched = {ticker for ticker in universe if ticker in ticker_to_cnpj}
    universe_cnpjs = {ticker_to_cnpj[ticker] for ticker in matched}
    universe_cvm_codes = {cnpj_to_cvm.get(cnpj, "") for cnpj in universe_cnpjs} - {""}

    ipe_archive = RAW_DIR / "cvm" / "ipe" / "ipe_cia_aberta_2026.zip"
    ipe_documents = 0
    ipe_categories: Counter[str] = Counter()
    ipe_companies: set[str] = set()
    for row in open_zip_rows(ipe_archive, "ipe_cia_aberta_2026.csv"):
        cvm_code = normalize_cvm_code(row.get("Codigo_CVM", ""))
        if cvm_code in universe_cvm_codes:
            ipe_documents += 1
            ipe_companies.add(cvm_code)
            ipe_categories[row.get("Categoria", "")] += 1

    ticker_to_cvm = {
        ticker: cnpj_to_cvm.get(ticker_to_cnpj[ticker], "")
        for ticker in matched
    }

    def statement_overlap(prefix: str, year: str) -> dict[str, object]:
        archive = RAW_DIR / "cvm" / prefix / f"{prefix}_cia_aberta_{year}.zip"
        member = f"{prefix}_cia_aberta_DRE_con_{year}.csv"
        companies = {
            normalize_cvm_code(row.get("CD_CVM", ""))
            for row in open_zip_rows(archive, member)
        }
        overlap = companies & universe_cvm_codes
        covered_tickers = {ticker for ticker, code in ticker_to_cvm.items() if code in overlap}
        return {
            "universe_company_count": len(overlap),
            "universe_coverage": len(overlap) / len(universe_cvm_codes) if universe_cvm_codes else None,
            "covered_tickers": sorted(covered_tickers),
            "missing_mapped_tickers": sorted(matched - covered_tickers),
        }

    cda_archive = RAW_DIR / "cvm" / "cda" / "cda_fi_202610.zip"
    equity_rows = 0
    equity_funds: set[str] = set()
    equity_market_value = 0.0
    for row in open_zip_rows(cda_archive, "cda_fi_BLC_4_202610.csv"):
        if row.get("CD_ATIVO", "") not in universe:
            continue
        equity_rows += 1
        equity_funds.add(row.get("CNPJ_FUNDO_CLASSE", ""))
        value = safe_float(row.get("VL_MERC_POS_FINAL"))
        if value is not None:
            equity_market_value += value

    pl_funds = {
        row.get("CNPJ_FUNDO_CLASSE", "")
        for row in open_zip_rows(cda_archive, "cda_fi_PL_202610.csv")
    }
    daily_archive = RAW_DIR / "cvm" / "inf_diario" / "inf_diario_fi_202611.zip"
    daily_funds = {
        row.get("CNPJ_FUNDO_CLASSE", "")
        for row in open_zip_rows(daily_archive, "inf_diario_fi_202611.csv")
    }
    equity_funds.discard("")
    return {
        "universe_tickers": len(universe),
        "fca_ticker_matches": len(matched),
        "fca_ticker_match_rate": len(matched) / len(universe) if universe else None,
        "unmatched_tickers": sorted(universe - matched),
        "mapped_company_cnpjs": len(universe_cnpjs),
        "mapped_company_cvm_codes": len(universe_cvm_codes),
        "ipe_2026": {
            "documents": ipe_documents,
            "companies_with_documents": len(ipe_companies),
            "top_categories": top(ipe_categories),
            "relevant_event_documents": (
                ipe_categories["Fato Relevante"] + ipe_categories["Comunicado ao Mercado"]
            ),
        },
        "dfp_2025_dre": statement_overlap("dfp", "2025"),
        "dfp_2026_dre": statement_overlap("dfp", "2026"),
        "itr_2026_dre": statement_overlap("itr", "2026"),
        "cda_202610": {
            "position_rows_for_universe": equity_rows,
            "funds_with_positions": len(equity_funds),
            "market_value_brl": equity_market_value,
            "funds_with_cda_pl": len(equity_funds & pl_funds),
            "cda_pl_coverage": len(equity_funds & pl_funds) / len(equity_funds) if equity_funds else None,
            "funds_with_daily_report_202611": len(equity_funds & daily_funds),
            "daily_report_coverage": len(equity_funds & daily_funds) / len(equity_funds) if equity_funds else None,
        },
    }


def main() -> int:
    args = parse_args()
    profile = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "inventory": {
            "all": file_inventory(RAW_DIR),
            "cvm": file_inventory(RAW_DIR / "cvm"),
            "bcb": file_inventory(RAW_DIR / "bcb"),
            "yahoo": file_inventory(RAW_DIR / "yahoo"),
        },
        "sources": {
            "cvm_ipe": profile_ipe(),
            "cvm_dfp": profile_statement_family("dfp"),
            "cvm_itr": profile_statement_family("itr"),
            "cvm_fca": profile_fca(),
            "cvm_company_registry": profile_company_registry(),
            "cvm_fund_registry": profile_fund_registry(),
            "cvm_cda": profile_cda(),
            "cvm_daily_funds": profile_daily_funds(),
            "bcb_sgs": profile_bcb(),
            "yahoo_market": profile_yahoo(),
            "join_readiness": profile_join_readiness(),
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
