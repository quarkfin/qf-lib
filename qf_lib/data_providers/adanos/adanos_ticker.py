from typing import Sequence, Union

from qf_lib.common.enums.security_type import SecurityType
from qf_lib.common.tickers.tickers import Ticker


class AdanosTicker(Ticker):
    """An exact stock identifier for the selected Adanos source, not a vendor listing ticker.

    Reddit and X use stock symbols such as BRK.A. News and Polymarket use company keys such as BRK.
    Polymarket also uses ETF product keys. Obtain the identifier from the selected source's search endpoint.
    No share-class, venue or vendor-symbol conversion is performed. Identifier validation remains API-owned.
    """

    def __init__(self, ticker: str):
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError("A nonempty Adanos stock identifier is required.")
        super().__init__(ticker.strip().upper(), SecurityType.STOCK, 1)

    @classmethod
    def from_string(cls, ticker_str: Union[str, Sequence[str]]) -> Union["AdanosTicker", Sequence["AdanosTicker"]]:
        if isinstance(ticker_str, str):
            return cls(ticker_str)
        return [cls(ticker) for ticker in ticker_str]
