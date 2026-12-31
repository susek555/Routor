from typing import Any

from pydantic import BaseModel


class CalculatedVariantDTO(BaseModel):
    variant_index: int
    distance_meters: int
    fitness_score: float
    geojson: dict[str, Any]
    features: dict[str, float]
    preferences_score: float
    personal_model_used: bool
