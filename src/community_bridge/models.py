"""Domain enums and output models (SPEC Appendix A). These models are also the MCP output schemas."""

from enum import StrEnum

from pydantic import BaseModel

from community_bridge.money import format_cents


class Category(StrEnum):
    RENT = "rent"
    UTILITIES = "utilities"
    TRANSPORTATION = "transportation"


class Status(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    PAID = "paid"


class WhoAmI(BaseModel):
    staff_id: str
    display_name: str
    role: str
    nonprofit_id: str
    nonprofit_name: str


class Participant(BaseModel):
    participant_id: str
    display_name: str


class ParticipantPage(BaseModel):
    items: list[Participant]
    total: int
    limit: int
    offset: int


class Fund(BaseModel):
    fund_id: str
    name: str
    allocated_cents: int
    allocated_display: str
    committed_cents: int
    committed_display: str
    paid_cents: int
    paid_display: str
    available_cents: int
    available_display: str

    @classmethod
    def from_totals(cls, fund_id: str, name: str, allocated: int, committed: int, paid: int) -> "Fund":
        available = allocated - committed - paid
        return cls(
            fund_id=fund_id,
            name=name,
            allocated_cents=allocated,
            allocated_display=format_cents(allocated),
            committed_cents=committed,
            committed_display=format_cents(committed),
            paid_cents=paid,
            paid_display=format_cents(paid),
            available_cents=available,
            available_display=format_cents(available),
        )


class FundList(BaseModel):
    funds: list[Fund]


class Totals(BaseModel):
    allocated_cents: int
    allocated_display: str
    committed_cents: int
    committed_display: str
    paid_cents: int
    paid_display: str
    available_cents: int
    available_display: str


class FundingSummary(BaseModel):
    nonprofit_id: str
    nonprofit_name: str
    funds: list[Fund]
    totals: Totals
    as_of: str


class Request(BaseModel):
    request_id: str
    participant_id: str
    participant_name: str
    fund_id: str
    fund_name: str
    category: Category
    description: str
    amount_cents: int
    amount_display: str
    status: Status
    created_by: str
    created_at: str
    decided_by: str | None
    decided_at: str | None
    rejection_reason: str | None
    paid_by: str | None
    paid_at: str | None
    payment_reference: str | None


class RequestPage(BaseModel):
    items: list[Request]
    total: int
    limit: int
    offset: int


class Event(BaseModel):
    from_status: Status | None
    to_status: Status
    actor_staff_id: str
    at: str
    note: str | None


class RequestDetail(BaseModel):
    request: Request
    events: list[Event]


class Payment(BaseModel):
    reference: str
    amount_cents: int
    amount_display: str
    paid_by: str
    paid_at: str


class CreateResult(BaseModel):
    request: Request
    already_applied: bool


class ApproveResult(BaseModel):
    request: Request
    fund: Fund
    already_applied: bool


class RejectResult(BaseModel):
    request: Request
    already_applied: bool


class PaymentResult(BaseModel):
    request: Request
    payment: Payment
    fund: Fund
    already_applied: bool
