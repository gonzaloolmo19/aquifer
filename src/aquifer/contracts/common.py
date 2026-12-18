"""Shared building blocks of the data contracts."""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict

from aquifer.contracts.isin import validate_isin

__all__ = ["SCHEMA_VERSION", "Contract", "Currency", "Isin"]

#: Version of every file format defined here. Bump it on any incompatible change.
SCHEMA_VERSION: Final = 1


def _only_eur(value: Any) -> Any:
    if isinstance(value, str) and value.strip().upper() == "EUR":
        return "EUR"
    raise ValueError(f"only EUR is supported for now (KNOWN_ISSUES M14); got {value!r}")


#: A validated, upper-case ISIN.
Isin = Annotated[str, AfterValidator(validate_isin)]

#: Currency code. Only EUR for now (KNOWN_ISSUES M14).
Currency = Annotated[Literal["EUR"], BeforeValidator(_only_eur)]


class Contract(BaseModel):
    """Base of every contract: immutable, no unknown fields, no NaN or infinity."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )
