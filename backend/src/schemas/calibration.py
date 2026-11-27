from pydantic import BaseModel, ConfigDict, Field

from src.domain.schema import CALIBRATION_TOLERANCES

_LENGTH = CALIBRATION_TOLERANCES['length_tolerance_mm']
_DIAMETER = CALIBRATION_TOLERANCES['diameter_tolerance_mm']


class CalibrationRuleCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    length_tolerance_mm: float = Field(ge=_LENGTH[1], le=_LENGTH[2])
    diameter_tolerance_mm: float = Field(ge=_DIAMETER[1], le=_DIAMETER[2])
    calipers: dict[str, list[str]] = Field(min_length=1)
