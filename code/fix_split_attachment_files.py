"""
@로 결합된 announcement_files 행을 개별 파일 row로 분리한다.

실행:
  uv run python RM_AI_agent_projects/code/fix_split_attachment_files.py
  uv run python RM_AI_agent_projects/code/fix_split_attachment_files.py --dry-run
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from bizinfo_utils import split_multi_attachment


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


def fetch_concatenated_files(client: Client) -> list[dict[str, Any]]:
    response = (
        client.table("announcement_files")
        .select("file_id, announcement_id, file_name, file_url, file_kind")
        .like("file_url", "%@%")
        .order("file_id")
        .execute()
    )
    return response.data or []


def main() -> None:
    parser = argparse.ArgumentParser(description="@ 결합 파일 row 분리")
    parser.add_argument("--dry-run", action="store_true", help="DB 변경 없이 미리보기만")
    args = parser.parse_args()

    load_env()
    client = get_supabase_client()
    targets = fetch_concatenated_files(client)

    print("=" * 64)
    print("@ 결합 announcement_files 분리")
    print("=" * 64)
    print(f"대상 row: {len(targets)}건")

    new_rows: list[dict[str, Any]] = []
    delete_ids: list[int] = []

    for row in targets:
        file_id = row["file_id"]
        splits = split_multi_attachment(row.get("file_name"), row["file_url"])
        if len(splits) <= 1:
            print(f"  · file_id={file_id} — 분리 불필요, 건너뜀")
            continue

        delete_ids.append(file_id)
        print(f"  → file_id={file_id} | {len(splits)}개로 분리")
        for name, url in splits:
            new_rows.append(
                {
                    "announcement_id": row["announcement_id"],
                    "file_name": name,
                    "file_url": url,
                    "file_kind": row["file_kind"],
                }
            )
            print(f"      - {name or '(이름 없음)'}")

    print("-" * 64)
    print(f"삭제 예정: {len(delete_ids)}건 | 신규 삽입: {len(new_rows)}건")

    if args.dry_run:
        print("dry-run 모드 — DB 변경 없음")
        return

    if not delete_ids:
        print("분리할 row가 없습니다.")
        return

    for file_id in delete_ids:
        client.table("announcement_files").delete().eq("file_id", file_id).execute()

    inserted = 0
    for row in new_rows:
        client.table("announcement_files").upsert(row, on_conflict="announcement_id,file_url").execute()
        inserted += 1

    print(f"✓ 삭제 {len(delete_ids)}건 | 삽입 {inserted}건")
    print("이어서 실행: uv run python RM_AI_agent_projects/code/parse_bizinfo_documents.py")
    print("=" * 64)


if __name__ == "__main__":
    main()
