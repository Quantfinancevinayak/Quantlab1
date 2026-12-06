"""Downloader boundary for external market data providers."""

from datetime import date

from app.data.providers import MarketDataProvider, YFinanceProvider


class DataDownloader:
    def __init__(self, provider: MarketDataProvider | None = None):
        self.provider = provider or YFinanceProvider()

    def download_daily(self, symbol: str, start: date, end_exclusive: date):
        return self.provider.fetch_daily(symbol, start, end_exclusive)
