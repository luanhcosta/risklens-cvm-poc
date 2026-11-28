"""Provedores de dados. A ordem de REGISTRY é a ordem de execução."""

from ingest.providers.bcb import BcbSgs
from ingest.providers.cvm import MONTHLY, YEARLY, CvmMonthly, CvmSnapshots, CvmYearly
from ingest.providers.yahoo import MarketPrices


def build_registry() -> dict:
    registry: dict = {name: CvmYearly(spec) for name, spec in YEARLY.items()}
    registry["cvm_cadastros"] = CvmSnapshots()
    registry.update({name: CvmMonthly(spec) for name, spec in MONTHLY.items()})
    registry["bcb_sgs"] = BcbSgs()
    registry["market_prices"] = MarketPrices()  # por último: usa o CDA já baixado
    return registry
