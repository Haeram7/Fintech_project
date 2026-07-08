"""
parsed_documents.extracted_text에서 <표> 등 HWP 잔여물을 일괄 제거한다.

실행:
  uv run python RM_AI_agent_projects/code/clean_parsed_documents.py
  uv run python RM_AI_agent_projects/code/clean_parsed_documents.py --dry-run
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from document_extractors import clean_extracted_text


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


def main() -> None:
    parser = argparse.ArgumentParser(description="parsed_documents 텍스트 정리")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    load_env()
    client = get_supabase_client()
    response = (
        client.table("parsed_documents")
        .select("parsed_id, extracted_text")
        .execute()
    )
    rows = response.data or []

    changed = 0
    removed_tags = 0

    print("=" * 64)
    print("parsed_documents <표> 태그 제거")
    print("=" * 64)

    for row in rows:
        original = row.get("extracted_text") or ""
        cleaned = clean_extracted_text(original)
        if cleaned == original:
            continue

        tag_count = original.count("<표>")
        changed += 1
        removed_tags += tag_count

        if args.dry_run:
            print(f"  [dry-run] parsed_id={row['parsed_id']} | <표> {tag_count}개 제거")
            continue

        client.table("parsed_documents").update({"extracted_text": cleaned}).eq(
            "parsed_id", row["parsed_id"]
        ).execute()

    print("-" * 64)
    if args.dry_run:
        print(f"변경 예정: {changed}건 | <표> 제거 예정: {removed_tags}개")
    else:
        print(f"✓ 업데이트 완료: {changed}건 | <표> 제거: {removed_tags}개")
    print("=" * 64)


if __name__ == "__main__":
    main()
