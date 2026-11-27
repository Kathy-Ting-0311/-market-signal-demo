import re

import yfinance as yf

from .risk import ASSETS, STOCK_CAP

DEFAULTS = {
    "SPY": ("SPDR S&P 500 ETF", "etf"), "VXUS": ("Vanguard Total International Stock ETF", "etf"),
    "BND": ("Vanguard Total Bond Market ETF", "etf"), "AAPL": ("Apple", "stock"),
    "MSFT": ("Microsoft", "stock"), "NVDA": ("NVIDIA", "stock"),
}
US_EXCHANGES = {"NMS", "NGM", "NCM", "NYQ", "ASE", "PCX", "BTS", "BZX", "NYS", "IEX"}
SYMBOL = re.compile(r"^[A-Z][A-Z0-9]{0,7}(?:[.-][A-Z0-9]{1,3})?$")
LIMIT = 10


def canonical(symbol):
    value = symbol.strip().upper().replace(".", "-")
    return value if SYMBOL.fullmatch(value) else None


def alpaca_symbol(symbol):
    return symbol.replace("-", ".")


def result(symbol, name, kind):
    return {"symbol": symbol, "name": name, "kind": kind}


def search(query, replay):
    needle = query.strip()
    if not needle or len(needle) > 45 or not re.fullmatch(r"[\w .&'-]+", needle):
        return []
    found = {symbol: result(symbol, name, kind) for symbol, (name, kind) in DEFAULTS.items()
             if needle.casefold() in (symbol + " " + name).casefold()}
    exact = [item for item in found.values() if needle.casefold() in {item["name"].casefold(), item["symbol"].casefold()}]
    if exact:
        return exact
    if replay:
        return list(found.values())
    try:
        rows = yf.Search(needle, max_results=12, news_count=0, lists_count=0, timeout=5, raise_errors=True).quotes
    except Exception:
        return list(found.values())
    for row in rows:
        kind = {"EQUITY": "stock", "ETF": "etf"}.get(row.get("quoteType"))
        symbol = canonical(row.get("symbol") or "")
        if symbol and kind and row.get("exchange") in US_EXCHANGES:
            found.setdefault(symbol, result(symbol, row.get("shortname") or row.get("longname") or symbol, kind))
    return list(found.values())[:12]


def eligible(asset, assessment):
    return asset["kind"] == "etf" or assessment["stock_cap"] > 0


def candidate_policy(assessment, assets, symbols, hypothetical=False):
    base = assessment["constraints"]
    by_symbol = dict(zip(ASSETS, base["caps"]))
    for asset in assets:
        by_symbol[asset["symbol"]] = (STOCK_CAP if hypothetical else assessment["stock_cap"]) if asset["kind"] == "stock" else base["caps"][1]
    return {**base, "caps": [by_symbol[symbol] for symbol in symbols]}
