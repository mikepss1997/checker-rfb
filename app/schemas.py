"""Schemas de entrada da API."""

from pydantic import BaseModel, Field, field_validator


class CheckRequest(BaseModel):
    cpf: str
    exercicio: str | None = None  # default: EXERCICIO_PADRAO do .env
    data_nascimento: str | None = None  # dd/mm/aaaa — opcional; se enviado, pula BDComp

    @field_validator("cpf")
    @classmethod
    def _cpf_strip(cls, v: str) -> str:
        return v.strip()


class ItemLote(BaseModel):
    cpf: str
    data_nascimento: str | None = None  # override por item
    exercicio: str | None = None  # override por item (multi-ano)

    @field_validator("cpf")
    @classmethod
    def _cpf_strip(cls, v: str) -> str:
        return v.strip()


class BatchRequest(BaseModel):
    cpfs: list[str] = Field(default_factory=list)
    itens: list[ItemLote] = Field(default_factory=list)
    exercicio: str | None = None
    concurrency: int | None = Field(default=None, ge=1, le=10)
