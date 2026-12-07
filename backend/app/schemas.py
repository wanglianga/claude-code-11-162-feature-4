"""API 请求模型。金额字段统一为整数分；也兼容 "600.00" 元字符串。"""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from .money import parse_cents_payload

Cents = Annotated[int, BeforeValidator(parse_cents_payload)]
OptCents = Annotated[int | None, BeforeValidator(lambda v: None if v is None else parse_cents_payload(v))]


class BaseIn(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LoginIn(BaseIn):
    username: str
    password: str


class TripIn(BaseIn):
    purpose: str = Field(min_length=2, max_length=200)
    destinations: list[str] = Field(default_factory=list)
    start_date: str
    end_date: str
    submit: bool = True


class TripApproveIn(BaseIn):
    scope_note: str = ""
    approved_scope: dict[str, Any] = Field(default_factory=dict)
    note: str = ""


class TripRejectIn(BaseIn):
    reason: str = Field(min_length=2)


class OrgChangeIn(BaseIn):
    employee_id: int
    new_manager_id: int
    reason: str = ""


class ReceiptIn(BaseIn):
    receipt_no: str = Field(min_length=1, max_length=80)
    issuer: str = ""
    kind: str = "other"
    title: str = ""
    total_cents: Cents = Field(gt=0)
    service_start: str | None = None
    service_end: str | None = None
    period_evidence: str = ""
    file_name: str = ""
    file_content: str | None = None  # 模拟文件文本/内容，用于计算内容哈希
    content_sha256: str | None = None
    sample: dict[str, Any] = Field(default_factory=dict)


class ReportIn(BaseIn):
    trip_id: int
    title: str = ""


class LineIn(BaseIn):
    receipt_id: int
    category: str = "其他"
    description: str = ""
    payer_type: str = "self"  # self | company | third_party
    payer_name: str = ""
    paid_cents: Cents = Field(gt=0)
    business_cents: Cents = Field(ge=0)
    private_cents: Cents = Field(ge=0)
    service_start: str | None = None
    service_end: str | None = None
    period_basis: str = ""


class LineUpdateIn(LineIn):
    pass


class SupplementIn(BaseIn):
    evidence: str = Field(min_length=2)
    file_name: str = ""


class VerifyIn(BaseIn):
    recognized_cents: Cents = Field(ge=0)
    note: str = ""


class ReturnIn(BaseIn):
    reason: str = Field(min_length=2)


class DenyIn(BaseIn):
    reason: str = Field(min_length=2)
    evidence: str = ""


class LoanIn(BaseIn):
    trip_id: int
    requested_cents: Cents = Field(gt=0)
    reason: str = ""


class LoanApproveIn(BaseIn):
    approved_cents: OptCents = None
    note: str = ""


class LoanRejectIn(BaseIn):
    reason: str = Field(min_length=2)


class ExecuteIn(BaseIn):
    sim_script: str | None = None  # normal | unknown_then_ok | unknown_always | fail


class RepaymentIn(BaseIn):
    settlement_id: int | None = None
    adjustment_id: int | None = None
    amount_cents: Cents = Field(gt=0)
    receipt_ref: str = ""
    note: str = ""
    sim_script: str = "normal"


class DemoActionIn(BaseIn):
    key: str


# ---------------------------------------------------------------- 票证退改签

class QuoteSegmentIn(BaseIn):
    seq: int | None = None
    replace_segment_id: int | None = None
    service_date: str = Field(min_length=8, max_length=10)
    from_station: str = Field(min_length=1, max_length=40)
    to_station: str = Field(min_length=1, max_length=40)
    carrier_no: str = ""
    scope: str = "business"  # business | private
    price_cents: OptCents = None


class QuoteIn(BaseIn):
    ticket_id: int
    operated_segment_ids: list[int] = Field(default_factory=list)
    target_segments: list[dict[str, Any]] = Field(default_factory=list)
    sim_script: str = "normal"


class ChangeCreateIn(BaseIn):
    quote_no: str = Field(min_length=4, max_length=64)
    reason: str = Field(min_length=4, max_length=500)


class ChangeManagerApproveIn(BaseIn):
    max_additional_cents: OptCents = None
    scope_note: str = ""
    note: str = ""


class ChangeRejectIn(BaseIn):
    reason: str = Field(min_length=2, max_length=500)


class FinanceVerifyIn(BaseIn):
    protocol: str  # atomic_swap | buy_refund
    note: str = ""


class ExecuteAtomicIn(BaseIn):
    sim_script: str = "normal"  # normal | reject | fail | unknown_then_ok | unknown_always


class ExecuteBuyRefundIn(BaseIn):
    issue_script: str = "normal"
    refund_script: str = "normal"


class OpQueryIn(BaseIn):
    op_id: int | None = None


class DualDecisionIn(BaseIn):
    decision: str  # keep_both | retry_refund
    note: str = ""
    sim_script: str = "normal"


class ChangeCancelIn(BaseIn):
    reason: str = ""
