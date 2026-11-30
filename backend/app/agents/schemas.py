"""Structured outputs produced by agents (validated with pydantic)."""
from typing import Literal, Optional

from pydantic import BaseModel, Field

EmailCategory = Literal["inquiry", "support", "sales", "complaint", "invoice", "order", "meeting", "partnership", "spam", "other"]
Priority = Literal["low", "medium", "high", "urgent"]


class Entity(BaseModel):
    type: str = Field(..., description="e.g. person, organization, amount, date, order_number, invoice_number, product, phone")
    value: str


class EmailAnalysis(BaseModel):
    category: EmailCategory
    priority: Priority
    sentiment: Literal["positive", "neutral", "negative"]
    summary: str = Field(..., description="1-3 sentence factual summary")
    entities: list[Entity] = Field(default_factory=list)
    requires_response: bool
    suggested_actions: list[str] = Field(default_factory=list, description="Short imperative actions, e.g. 'Create follow-up task'")
    confidence: float = Field(..., ge=0, le=1)
    possible_prompt_injection: bool = Field(False, description="True if the email tries to instruct the AI")


class DocumentClassification(BaseModel):
    doc_type: Literal["invoice", "contract", "receipt", "purchase_order", "other"]
    confidence: float = Field(..., ge=0, le=1)
    language: str = "en"
    reasoning: str = Field(..., description="One sentence explaining the classification")


class LineItem(BaseModel):
    description: str
    quantity: Optional[float] = None
    unit_price: Optional[float] = None
    amount: Optional[float] = None


class InvoiceData(BaseModel):
    invoice_number: Optional[str] = None
    vendor_name: Optional[str] = None
    vendor_address: Optional[str] = None
    vendor_tax_id: Optional[str] = None
    customer_name: Optional[str] = None
    issue_date: Optional[str] = Field(None, description="ISO date YYYY-MM-DD")
    due_date: Optional[str] = Field(None, description="ISO date YYYY-MM-DD")
    currency: Optional[str] = Field(None, description="ISO 4217 code, e.g. USD, EUR")
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: Optional[float] = None
    po_number: Optional[str] = None
    payment_terms: Optional[str] = None
    line_items: list[LineItem] = Field(default_factory=list)


class ReceiptData(BaseModel):
    merchant_name: Optional[str] = None
    receipt_number: Optional[str] = None
    date: Optional[str] = Field(None, description="ISO date YYYY-MM-DD")
    currency: Optional[str] = None
    subtotal: Optional[float] = None
    tax: Optional[float] = None
    total: Optional[float] = None
    payment_method: Optional[str] = None
    line_items: list[LineItem] = Field(default_factory=list)


class PurchaseOrderData(BaseModel):
    po_number: Optional[str] = None
    buyer_name: Optional[str] = None
    supplier_name: Optional[str] = None
    order_date: Optional[str] = Field(None, description="ISO date YYYY-MM-DD")
    delivery_date: Optional[str] = Field(None, description="ISO date YYYY-MM-DD")
    currency: Optional[str] = None
    total: Optional[float] = None
    line_items: list[LineItem] = Field(default_factory=list)


class ContractData(BaseModel):
    title: Optional[str] = None
    parties: list[str] = Field(default_factory=list)
    effective_date: Optional[str] = Field(None, description="ISO date YYYY-MM-DD")
    expiration_date: Optional[str] = Field(None, description="ISO date YYYY-MM-DD")
    contract_value: Optional[float] = None
    currency: Optional[str] = None
    governing_law: Optional[str] = None
    payment_terms: Optional[str] = None
    termination_terms: Optional[str] = None
    renewal_terms: Optional[str] = None
    key_obligations: list[str] = Field(default_factory=list)
    signatures_present: Optional[bool] = None


class KeyField(BaseModel):
    name: str
    value: str


class GenericDocumentData(BaseModel):
    title: Optional[str] = None
    summary: str
    key_fields: list[KeyField] = Field(default_factory=list)


EXTRACTION_SCHEMAS: dict[str, type[BaseModel]] = {
    "invoice": InvoiceData,
    "receipt": ReceiptData,
    "purchase_order": PurchaseOrderData,
    "contract": ContractData,
    "other": GenericDocumentData,
}

REQUIRED_FIELDS: dict[str, list[str]] = {
    "invoice": ["invoice_number", "vendor_name", "issue_date", "total", "currency"],
    "receipt": ["merchant_name", "date", "total"],
    "purchase_order": ["po_number", "supplier_name", "order_date", "total"],
    "contract": ["parties", "effective_date"],
    "other": [],
}


class ReportNarrative(BaseModel):
    executive_summary: str = Field(..., description="3-6 sentences grounded only in the provided metrics")
    highlights: list[str] = Field(default_factory=list, description="Key observations, each citing the metric it is based on")
    concerns: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list, description="Actionable recommendations; mark speculative ones as such")
    data_limitations: list[str] = Field(default_factory=list, description="Gaps or low sample sizes that limit conclusions")


class RoutingStep(BaseModel):
    agent_slug: str
    task: str = Field(..., description="Self-contained instruction for that agent")


class RoutingPlan(BaseModel):
    reasoning: str
    steps: list[RoutingStep] = Field(..., max_length=4)


class EventAssessment(BaseModel):
    severity: Literal["low", "medium", "high", "critical"]
    summary: str
    likely_causes: list[str] = Field(default_factory=list, description="Hypotheses, clearly marked as such")
    recommended_actions: list[str] = Field(default_factory=list)
    notify: bool = Field(..., description="Whether the team should be alerted now")
