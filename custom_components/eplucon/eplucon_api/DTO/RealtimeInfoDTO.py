from dataclasses import dataclass

from .CommonInfoDTO import CommonInfoDTO


@dataclass
class RealtimeInfoDTO:
    common: CommonInfoDTO
    heatpump: list
    flat: bool = False
