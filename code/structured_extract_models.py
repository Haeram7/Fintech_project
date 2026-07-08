"""LLM 구조화 추출용 Pydantic 스키마 + doc_key 정규화."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, Field


DOC_KEY_ALIASES: dict[str, str] = {
    "사업자등록증": "business_registration",
    "사업자등록증명원": "business_registration",
    "사업자등록": "business_registration",
    "납세증명서": "tax_certificate",
    "국세납세증명": "tax_certificate",
    "지방세납세증명": "local_tax_certificate",
    "주민등록등본": "resident_registration",
    "주민등록초본": "resident_registration_copy",
    "신분증": "id_card",
    "통장사본": "bank_account_copy",
    "재무제표": "financial_statement",
    "부가가치세과세표준증명": "vat_certificate",
    "건강보험료": "health_insurance",
    "4대보험": "social_insurance",
    "임대차계약서": "lease_contract",
    "법인등기부등본": "corporate_registry",
    "매출증빙": "sales_proof",
    "견적서": "quotation",
    "사업계획서": "business_plan",
    "개인정보동의": "privacy_consent",
    "신용정보조회동의": "credit_inquiry_consent",
}


class RequiredDocumentItem(BaseModel):
    doc_group: Literal["common", "conditional", "additional"] = "common"
    doc_key: str = Field(description="영문 snake_case 식별자. 예: business_registration")
    doc_name: str = Field(description="정규화된 서류명")
    doc_name_raw: str | None = Field(default=None, description="원문 서류명")
    is_mandatory: bool = True
    condition_note: str | None = None
    submit_to: str | None = None
    form_download_url: str | None = None


class ApplicationChannelItem(BaseModel):
    step_order: int = Field(ge=1, description="1=보증, 2=대출 등")
    channel_type: Literal["online", "offline", "both"]
    channel_name: str
    channel_detail: str | None = None


class AnnouncementStructuredExtract(BaseModel):
    eligibility_text: str | None = Field(default=None, description="지원자격 및 대상 설명")
    benefit_summary: str | None = Field(default=None, description="한도, 금리, 기간 등 지원내용")
    exception_notes: str | None = Field(default=None, description="제외·약관·특약")
    industry_rules_text: str | None = Field(default=None, description="지원·제외 업종")
    region_requirement: str | None = Field(default=None, description="지역·소재지 제한")
    support_type: Literal["loan", "guarantee", "subsidy", "voucher", "other"] = "other"
    min_business_age: int | None = Field(default=None, description="최소 업력(개월)")
    max_employees: int | None = Field(default=None, description="상시근로자 한도")
    max_loan_limit: int | None = Field(default=None, description="최대 한도(원)")
    is_nationwide: bool | None = None
    eligible_region_tags: list[str] = Field(default_factory=list)
    apply_start_date: str | None = Field(default=None, description="YYYY-MM-DD 또는 null")
    apply_end_date: str | None = Field(default=None, description="YYYY-MM-DD 또는 null")
    apply_period_note: str | None = None
    required_documents: list[RequiredDocumentItem] = Field(default_factory=list)
    application_channels: list[ApplicationChannelItem] = Field(default_factory=list)


def slugify_doc_key(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).lower()
    normalized = re.sub(r"[^a-z0-9가-힣]+", "_", normalized)
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    if re.search(r"[가-힣]", normalized):
        normalized = re.sub(r"[^a-z0-9_]", "", normalized.encode("ascii", "ignore").decode())
    return normalized[:64] or "unknown_doc"


def normalize_doc_key(doc_key: str, doc_name: str) -> str:
    for keyword, key in DOC_KEY_ALIASES.items():
        if keyword in doc_name:
            return key
    candidate = slugify_doc_key(doc_key or doc_name)
    if candidate and candidate != "unknown_doc":
        return candidate
    for keyword, key in DOC_KEY_ALIASES.items():
        if keyword in (doc_name or ""):
            return key
    return candidate or "unknown_doc"
