"""
기업마당(Bizinfo) API → Supabase DB 적재 스크립트 (1단계)

1단계 적재 대상:
  - support_programs
  - announcements
  - announcement_files

2~3단계(별도 스크립트 예정):
  - parsed_documents, announcement_details, required_documents, application_channels

사전 준비:
  1. Supabase SQL Editor에서 create_bizinfo_tables.sql 실행
  2. .env에 BIZINFO_KEY, SUPABASE_URL, SUPABASE_ANON_KEY 설정

실행:
  uv run python RM_AI_agent_projects/code/build_bizinfo_db.py
  uv run python RM_AI_agent_projects/code/build_bizinfo_db.py --all-finance
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from supabase import Client, create_client

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from bizinfo_utils import (
    API_URL,
    FINANCE_CATEGORY_CODE,
    extract_file_rows,
    is_small_business_item,
    map_announcement_row,
    map_support_program_row,
    normalize_program_name,
    pick_field,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PAGE_SIZE = 500
BATCH_SIZE = 100


def load_env() -> None:
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=True)


def load_bizinfo_key() -> str:
    api_key = (os.getenv("BIZINFO_KEY") or "").strip()
    if not api_key:
        raise ValueError("BIZINFO_KEY가 .env에 없습니다.")
    return api_key


def get_supabase_client() -> Client:
    url = (os.getenv("SUPABASE_URL") or "").strip()
    key = (os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_KEY") or "").strip()
    if not url or not key:
        raise ValueError("SUPABASE_URL, SUPABASE_ANON_KEY가 .env에 필요합니다.")
    return create_client(url, key)


def extract_items(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError(f"예상과 다른 응답 형식: {type(payload).__name__}")

    json_array = payload.get("jsonArray")
    if json_array is None:
        raise KeyError("응답에 'jsonArray' 키가 없습니다.")

    if isinstance(json_array, list):
        return [item for item in json_array if isinstance(item, dict)]

    if isinstance(json_array, dict):
        items = json_array.get("item", [])
        if isinstance(items, dict):
            return [items]
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]

    raise ValueError("jsonArray 형식을 해석할 수 없습니다.")


def fetch_finance_items(api_key: str) -> list[dict[str, Any]]:
    """금융 분야 공고를 수집한다. (현재 금융 분야는 단일 요청으로 수집 가능)"""
    params = {
        "crtfcKey": api_key,
        "dataType": "json",
        "searchLclasId": FINANCE_CATEGORY_CODE,
        "searchCnt": str(PAGE_SIZE),
    }
    response = requests.get(API_URL, params=params, timeout=60)
    response.raise_for_status()
    return extract_items(response.json())


def upsert_batches(client: Client, table: str, rows: list[dict[str, Any]], on_conflict: str) -> int:
    if not rows:
        return 0
    uploaded = 0
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        client.table(table).upsert(batch, on_conflict=on_conflict).execute()
        uploaded += len(batch)
    return uploaded


def get_program_id_map(client: Client, program_names: list[str]) -> dict[str, int]:
    if not program_names:
        return {}
    response = (
        client.table("support_programs")
        .select("program_id, program_name")
        .in_("program_name", program_names)
        .execute()
    )
    return {row["program_name"]: row["program_id"] for row in (response.data or [])}


def upsert_programs(client: Client, items: list[dict[str, Any]]) -> dict[str, int]:
    program_rows: dict[str, dict[str, Any]] = {}
    for item in items:
        title = pick_field(item, "pblancNm", "title")
        program_name = normalize_program_name(title)
        program_rows[program_name] = map_support_program_row(item, program_name)

    rows = list(program_rows.values())
    upsert_batches(client, "support_programs", rows, on_conflict="program_name")
    return get_program_id_map(client, list(program_rows.keys()))


def build_announcement_rows(
    items: list[dict[str, Any]],
    program_id_map: dict[str, int],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        title = pick_field(item, "pblancNm", "title")
        program_name = normalize_program_name(title)
        program_id = program_id_map.get(program_name)
        if program_id is None:
            continue
        announcement_id = pick_field(item, "pblancId", "seq")
        if not announcement_id:
            continue
        rows.append(map_announcement_row(item, program_id))
    return rows


def build_file_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        announcement_id = pick_field(item, "pblancId", "seq")
        if not announcement_id:
            continue
        rows.extend(extract_file_rows(announcement_id, item))
    return rows


def filter_items(items: list[dict[str, Any]], all_finance: bool) -> list[dict[str, Any]]:
    if all_finance:
        return items
    return [item for item in items if is_small_business_item(item)]


def main() -> None:
    parser = argparse.ArgumentParser(description="기업마당 API → Supabase DB 적재")
    parser.add_argument(
        "--all-finance",
        action="store_true",
        help="소상공인 필터 없이 금융 분야 전체 적재",
    )
    args = parser.parse_args()

    print("=" * 64)
    print("기업마당 API → Supabase DB 적재 (1단계)")
    print("=" * 64)

    load_env()
    api_key = load_bizinfo_key()
    client = get_supabase_client()

    print(f"✓ API 키 로드 | 분야=금융({FINANCE_CATEGORY_CODE})")
    print("✓ Supabase 연결 준비 완료")

    try:
        raw_items = fetch_finance_items(api_key)
    except requests.RequestException as exc:
        print(f"✗ API 요청 실패: {exc}")
        sys.exit(1)
    except (KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"✗ API 응답 파싱 실패: {exc}")
        sys.exit(1)

    items = filter_items(raw_items, args.all_finance)
    filter_label = "금융 전체" if args.all_finance else "금융 + 소상공인"
    print(f"✓ API 수집 {len(raw_items)}건 → 필터({filter_label}) {len(items)}건")

    if not items:
        print("적재할 공고가 없습니다.")
        return

    program_id_map = upsert_programs(client, items)
    print(f"✓ support_programs upsert: {len(program_id_map)}건")

    announcement_rows = build_announcement_rows(items, program_id_map)
    announcement_count = upsert_batches(
        client, "announcements", announcement_rows, on_conflict="announcement_id"
    )
    print(f"✓ announcements upsert: {announcement_count}건")

    file_rows = build_file_rows(items)
    file_count = upsert_batches(
        client, "announcement_files", file_rows, on_conflict="announcement_id,file_url"
    )
    print(f"✓ announcement_files upsert: {file_count}건")

    print("-" * 64)
    print("1단계 적재 완료")
    print("다음 단계: PDF 파싱 → parsed_documents / announcement_details 등")
    print("=" * 64)


if __name__ == "__main__":
    main()
