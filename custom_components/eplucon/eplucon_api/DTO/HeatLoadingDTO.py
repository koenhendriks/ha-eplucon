from dataclasses import dataclass


@dataclass
class HeatLoadingDTO:
    heatloading_active: bool | None
    configurations: dict[str, bool | None]
