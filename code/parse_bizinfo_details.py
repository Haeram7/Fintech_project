"""
기업마당 공고 구조화 파싱 → announcement_details / required_documents / application_channels (3단계)

입력:
  - announcements (API 메타)
  - parsed_documents 전체 (공고문 + 신청서/서식 포함)

실행:
  uv run python RM_AI_agent_projects/code/parse_bizinfo_details.py
  uv run python RM_AI_agent_projects/code/parse_bizinfo_details.py --limit 5
  uv run python RM_AI_agent_projects/code/parse_bizinfo_details.py --force
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CODE_DIR = Path(__file__).resolve().parent
MAX_CONTEXT_CHARS = 90000
MODEL_NAME = "gpt-4o-mini"

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from bizinfo_utils import merge_application_channels, parse_apply_method_channels
from structured_extract_models import (
    AnnouncementStructuredExtract,
    normalize_doc_key,
)

SYSTEM_PROMPT = """당신은 한국 소상공인·중소기업 지원사업 공고문 분석 전문가입니다.
제공된 공고 원문(공고문, 신청서, 별지 서식 포함)만 근거로 구조화 정보를 추출하세요.

규칙:
1. 원문에 없는 숫자·금리·한도·기관명을 추측하지 마세요. 없으면 null/빈 배열.
2. 구비서류는 공고문과 신청서/별지/붙임 서식을 모두 확인하세요. 중복 서류는 하나로 합치세요.
3. doc_key는 영문 snake_case (예: business_registration, tax_certificate).
4. doc_group: common(공통), conditional(조건부), additional(추가).
5. application_channels: 보증→대출 등 실제 신청 단계 순서. 같은 단계에 병렬 선택지(여러 은행·플랫폼)가 있으면 동일 step_order로 여러 행을 만든다.
6. channel_type: online / offline / both.
7. support_type: loan / guarantee / subsidy / voucher / other.
8. 날짜는 YYYY-MM-DD. '예산 소진시', '상시' 등은 apply_period_note에.
9. benefit_summary·eligibility_text 등 텍스트 필드는 RAG용으로 원문 기반 요약(2~8문장).
"""


def load_env() -> None:
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=True)


def get_supabase_client() -> Client:
    url = (os.getenv("SUPABASE_URL") or "").strip()
    key = (os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_KEY") or "").strip()
    if not url or not key:
        raise ValueError("SUPABASE_URL, SUPABASE_ANON_KEY가 .env에 필요합니다.")
    return create_client(url, key)


def get_llm() -> ChatOpenAI:
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("OPENAI_API_KEY가 .env에 필요합니다.")
    return ChatOpenAI(model=MODEL_NAME, temperature=0, api_key=api_key)


def fetch_announcements(client: Client) -> list[dict[str, Any]]:
    response = client.table("announcements").select("*").order("registered_at", desc=True).execute()
    return response.data or []


def fetch_parsed_by_announcement(client: Client) -> dict[str, list[dict[str, Any]]]:
    response = (
        client.table("parsed_documents")
        .select("parsed_id, announcement_id, source_file_id, file_name, extracted_text")
        .order("parsed_id")
        .execute()
    )
    file_response = (
        client.table("announcement_files")
        .select("file_id, file_kind, file_name")
        .execute()
    )
    file_meta = {row["file_id"]: row for row in (file_response.data or [])}

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in response.data or []:
        ann_id = row["announcement_id"]
        meta = file_meta.get(row.get("source_file_id") or -1, {})
        enriched = {
            **row,
            "file_kind": meta.get("file_kind", "unknown"),
            "file_label": meta.get("file_name") or row.get("file_name") or "unknown",
        }
        grouped.setdefault(ann_id, []).append(enriched)
    return grouped


def fetch_done_ids(client: Client) -> set[str]:
    response = client.table("announcement_details").select("announcement_id").execute()
    return {row["announcement_id"] for row in (response.data or [])}


def sort_documents(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def priority(doc: dict[str, Any]) -> tuple[int, int]:
        kind = doc.get("file_kind", "")
        name = (doc.get("file_label") or "").lower()
        kind_score = 0 if kind == "print" else 1
        form_score = 0 if any(k in name for k in ("신청", "서식", "별지", "붙임", "별첨")) else 1
        return (kind_score, form_score)

    return sorted(docs, key=priority)


def build_context(announcement: dict[str, Any], docs: list[dict[str, Any]]) -> str:
    parts = [
        f"# 공고명\n{announcement.get('announcement_name', '')}",
        f"# 신청기간(원문)\n{announcement.get('apply_period_raw') or '(없음)'}",
        f"# 신청방법(원문)\n{announcement.get('apply_method_raw') or '(없음)'}",
        f"# 사업개요(API)\n{announcement.get('summary_text') or '(없음)'}",
        f"# 문의처\n{announcement.get('contact_info') or '(없음)'}",
    ]
    for doc in sort_documents(docs):
        text = (doc.get("extracted_text") or "").strip()
        if not text:
            continue
        label = doc.get("file_label", "unknown")
        kind = doc.get("file_kind", "unknown")
        parts.append(f"\n--- 파일: {label} ({kind}) ---\n{text}")

    context = "\n\n".join(parts)
    if len(context) > MAX_CONTEXT_CHARS:
        context = context[:MAX_CONTEXT_CHARS] + "\n\n...(이하 생략)"
    return context


def parse_date(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip()
    if raw.lower() in {"null", "none", "없음", ""}:
        return None
    for fmt in ("%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[:10], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def extract_structured(llm: ChatOpenAI, context: str) -> AnnouncementStructuredExtract:
    structured_llm = llm.with_structured_output(AnnouncementStructuredExtract)
    return structured_llm.invoke(
        [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=f"다음 공고 원문에서 구조화 정보를 추출하세요.\n\n{context}"),
        ]
    )


def save_details(
    client: Client,
    announcement_id: str,
    data: AnnouncementStructuredExtract,
    announcement: dict[str, Any] | None = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    detail_row = {
        "announcement_id": announcement_id,
        "eligibility_text": data.eligibility_text,
        "benefit_summary": data.benefit_summary,
        "exception_notes": data.exception_notes,
        "industry_rules_text": data.industry_rules_text,
        "region_requirement": data.region_requirement,
        "support_type": data.support_type,
        "min_business_age": data.min_business_age,
        "max_employees": data.max_employees,
        "max_loan_limit": data.max_loan_limit,
        "is_nationwide": data.is_nationwide,
        "eligible_region_tags": data.eligible_region_tags,
        "apply_start_date": parse_date(data.apply_start_date),
        "apply_end_date": parse_date(data.apply_end_date),
        "apply_period_note": data.apply_period_note,
        "parsed_at": now,
        "parse_source": "gpt-4o-mini:parsed_documents+announcements",
    }
    client.table("announcement_details").upsert(detail_row, on_conflict="announcement_id").execute()

    client.table("required_documents").delete().eq("announcement_id", announcement_id).execute()
    doc_rows = []
    seen_keys: set[str] = set()
    for item in data.required_documents:
        doc_key = normalize_doc_key(item.doc_key, item.doc_name)
        if doc_key in seen_keys:
            continue
        seen_keys.add(doc_key)
        doc_rows.append(
            {
                "announcement_id": announcement_id,
                "doc_group": item.doc_group,
                "doc_key": doc_key,
                "doc_name": item.doc_name,
                "doc_name_raw": item.doc_name_raw or item.doc_name,
                "is_mandatory": item.is_mandatory,
                "condition_note": item.condition_note,
                "submit_to": item.submit_to,
                "form_download_url": item.form_download_url,
            }
        )
    if doc_rows:
        client.table("required_documents").insert(doc_rows).execute()

    client.table("application_channels").delete().eq("announcement_id", announcement_id).execute()
    api_channels = []
    if announcement:
        api_channels = parse_apply_method_channels(
            announcement.get("apply_method_raw"),
            announcement.get("apply_url"),
        )
    merged_channels = merge_application_channels(api_channels, data.application_channels)
    channel_rows = [
        {
            "announcement_id": announcement_id,
            "step_order": item["step_order"],
            "channel_type": item["channel_type"],
            "channel_name": item["channel_name"],
            "channel_detail": item.get("channel_detail"),
        }
        for item in merged_channels
    ]
    if channel_rows:
        client.table("application_channels").insert(channel_rows).execute()


def has_parseable_content(announcement: dict[str, Any], docs: list[dict[str, Any]]) -> bool:
    if any(len((d.get("extracted_text") or "").strip()) > 50 for d in docs):
        return True
    return len((announcement.get("summary_text") or "").strip()) > 100


def main() -> None:
    parser = argparse.ArgumentParser(description="공고 구조화 파싱 (3단계)")
    parser.add_argument("--limit", type=int, default=0, help="처리 공고 수 제한 (0=전체)")
    parser.add_argument("--force", action="store_true", help="이미 파싱된 공고도 재처리")
    args = parser.parse_args()

    print("=" * 64)
    print("기업마당 구조화 파싱 (3단계)")
    print("=" * 64)

    load_env()
    client = get_supabase_client()
    llm = get_llm()

    announcements = fetch_announcements(client)
    parsed_map = fetch_parsed_by_announcement(client)
    done_ids = fetch_done_ids(client) if not args.force else set()

    targets = [
        ann
        for ann in announcements
        if ann["announcement_id"] not in done_ids
        and has_parseable_content(ann, parsed_map.get(ann["announcement_id"], []))
    ]
    if args.limit > 0:
        targets = targets[: args.limit]

    print(f"✓ 대상 공고: {len(targets)}건 (전체 {len(announcements)}건)")

    ok = 0
    fail = 0
    for index, announcement in enumerate(targets, start=1):
        ann_id = announcement["announcement_id"]
        name = announcement.get("announcement_name", "")[:50]
        docs = parsed_map.get(ann_id, [])
        try:
            context = build_context(announcement, docs)
            extracted = extract_structured(llm, context)
            save_details(client, ann_id, extracted, announcement)
            ok += 1
            print(
                f"[{index:02d}/{len(targets)}] ✓ {ann_id} | "
                f"docs={len(extracted.required_documents)} "
                f"channels={len(extracted.application_channels)} | {name}"
            )
        except Exception as exc:
            fail += 1
            print(f"[{index:02d}/{len(targets)}] ✗ {ann_id} | {exc} | {name}")
        time.sleep(0.5)

    print("-" * 64)
    print(f"완료 — 성공 {ok}건 | 실패 {fail}건")
    print("=" * 64)


if __name__ == "__main__":
    main()
