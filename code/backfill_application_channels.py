"""
application_channels 백필 스크립트

API apply_method_raw + apply_url 기준으로 신청 경로를 재생성한다.
(기존 LLM 결과와 병합하지 않고 API 파서 기준으로 전면 교체)

실행:
  uv run python RM_AI_agent_projects/code/backfill_application_channels.py
  uv run python RM_AI_agent_projects/code/backfill_application_channels.py --dry-run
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

from bizinfo_utils import finalize_application_channels, parse_apply_method_channels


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


def fetch_announcements(client: Client) -> list[dict[str, Any]]:
    response = client.table("announcements").select(
        "announcement_id, announcement_name, apply_method_raw, apply_url"
    ).execute()
    return response.data or []


def fetch_channel_counts(client: Client) -> dict[str, int]:
    response = client.table("application_channels").select("announcement_id").execute()
    counts: dict[str, int] = {}
    for row in response.data or []:
        ann_id = row["announcement_id"]
        counts[ann_id] = counts.get(ann_id, 0) + 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="application_channels 백필")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--parallel-same-step",
        action="store_true",
        help="병렬 선택지를 동일 step_order로 저장 (마이그레이션 적용 후)",
    )
    args = parser.parse_args()

    load_env()
    client = get_supabase_client()
    announcements = fetch_announcements(client)
    before_counts = fetch_channel_counts(client)

    print("=" * 64)
    print("application_channels 백필")
    print("=" * 64)

    total_before = sum(before_counts.values())
    total_after = 0
    changed = 0

    for announcement in announcements:
        ann_id = announcement["announcement_id"]
        channels = finalize_application_channels(
            parse_apply_method_channels(
                announcement.get("apply_method_raw"),
                announcement.get("apply_url"),
            ),
            allow_same_step=args.parallel_same_step,
        )
        old_count = before_counts.get(ann_id, 0)
        new_count = len(channels)
        total_after += new_count
        if old_count != new_count:
            changed += 1
            print(
                f"  [{ann_id}] {old_count}→{new_count} | "
                f"{(announcement.get('announcement_name') or '')[:50]}"
            )

        if args.dry_run or not channels:
            continue

        client.table("application_channels").delete().eq("announcement_id", ann_id).execute()
        rows = [
            {
                "announcement_id": ann_id,
                "step_order": channel["step_order"],
                "channel_type": channel["channel_type"],
                "channel_name": channel["channel_name"],
                "channel_detail": channel.get("channel_detail"),
            }
            for channel in channels
        ]
        client.table("application_channels").insert(rows).execute()

    print("-" * 64)
    print(f"총 channels: {total_before} → {total_after}")
    print(f"건수 변경 공고: {changed}건")
    if args.dry_run:
        print("dry-run 모드 — DB 변경 없음")
    else:
        print("✓ 백필 완료")
    print("=" * 64)


if __name__ == "__main__":
    main()
