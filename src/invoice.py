"""Validated inputs and evidence for a three-way invoice match."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=4)]
Quantity = Annotated[int, Field(gt=0, le=1_000_000, strict=True)]
Disposition = Literal["matched", "manual_review", "missing_documents"]
Check = Literal[
    "missing_purchase_order", "missing_receipt", "currency_mismatch",
    "line_not_ordered", "quantity_exceeds_order", "quantity_exceeds_receipt",
    "partial_delivery_disallowed", "unit_price_mismatch",
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Line(Record):
    sku: Identifier
    quantity: Quantity


class PricedLine(Line):
    unit_price: Money


class Document(Record):
    id: Identifier
    lines: Annotated[list[Line], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def unique_skus(self):
        if len({line.sku for line in self.lines}) != len(self.lines):
            raise ValueError("SKU must be unique within each document")
        return self


class PricedDocument(Document):
    currency: Currency
    lines: Annotated[list[PricedLine], Field(min_length=1, max_length=100)]


class PurchaseOrder(PricedDocument):
    allow_partial_delivery: bool = True


class InvoiceRequest(Record):
    invoice: PricedDocument
    purchase_order: PurchaseOrder | None = None
    receipt: Document | None = None


class Evidence(Record):
    document: Literal["invoice", "purchase_order", "receipt"]
    document_id: Identifier
    sku: Identifier | None = None


class Finding(Record):
    check: Check
    evidence: list[Evidence]


class Review(Record):
    disposition: Disposition
    findings: list[Finding]
    evidence: list[Evidence]
    summary: str
    summary_source: Literal["model", "fallback"]


class InvoiceResponse(Review):
    trace_id: str
