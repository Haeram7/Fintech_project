"""
support_programs.region_scope 백필 스크립트

announcements + announcement_details 기준으로 region_scope를 재계산한다.

실행:
  uv run python RM_AI_agent_projects/code/backfill_region_scope.py
  uv run python RM_AI_agent_projects/code/backfill_region_scope.py --dry-run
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

from bizinfo_utils import infer_region_scope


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


def fetch_program_rows(client: Client) -> list[dict[str, Any]]:
    response = (
        client.table("announcements")
        .select(
            "announcement_id, announcement_name, program_id, "
            "support_programs(program_id, program_name, institution_name, region_scope), "
            "announcement_details(is_nationwide, eligible_region_tags)"
        )
        .execute()
    )
    return response.data or []


def main() -> None:
    parser = argparse.ArgumentParser(description="region_scope 백필")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    load_env()
    client = get_supabase_client()
    rows = fetch_program_rows(client)

    updates: dict[int, dict[str, Any]] = {}
    for row in rows:
        program = row.get("support_programs") or {}
        program_id = program.get("program_id")
        if not program_id:
            continue

        details = row.get("announcement_details") or {}
        tags = details.get("eligible_region_tags") or []
        if isinstance(tags, str):
            tags = []

        new_scope = infer_region_scope(
            "",
            row.get("announcement_name") or "",
            program.get("institution_name") or "",
            is_nationwide=details.get("is_nationwide"),
            eligible_region_tags=tags,
        )
        old_scope = program.get("region_scope")
        if new_scope == old_scope:
            continue

        updates[program_id] = {
            "program_id": program_id,
            "program_name": program.get("program_name"),
            "old_scope": old_scope,
            "new_scope": new_scope,
            "announcement_name": row.get("announcement_name"),
        }

    print("=" * 64)
    print("support_programs.region_scope 백필")
    print("=" * 64)
    print(f"변경 대상: {len(updates)}건")

    for item in sorted(updates.values(), key=lambda x: x["program_id"]):
        print(
            f"  [{item['program_id']}] {item['old_scope']} → {item['new_scope']} | "
            f"{(item['announcement_name'] or '')[:45]}"
        )
        if not args.dry_run:
            client.table("support_programs").update({"region_scope": item["new_scope"]}).eq(
                "program_id", item["program_id"]
            ).execute()

    print("-" * 64)
    if args.dry_run:
        print("dry-run 모드 — DB 변경 없음")
    else:
        print(f"✓ 업데이트 완료: {len(updates)}건")
    print("=" * 64)


if __name__ == "__main__":
    main()
