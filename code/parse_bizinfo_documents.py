"""
기업마당 공고 첨부파일 다운로드 + 원문 추출 → parsed_documents 적재 (2단계)

지원 형식:
  - PDF  : pdfplumber + pypdf 교차 검증
  - HWPX : ZIP/XML regex + ElementTree 교차 검증
  - HWP  : pyhwp(hwp5txt) 이중 실행 검증

검증 정책:
  - 동일 추출기 2회 실행 → 결과 일치 여부 확인
  - 가능한 형식은 서로 다른 추출기 교차 비교
  - 검증 실패 시 DB 미적재 + verify_report.json 기록

실행:
  uv run python RM_AI_agent_projects/code/parse_bizinfo_documents.py
  uv run python RM_AI_agent_projects/code/parse_bizinfo_documents.py --force
  uv run python RM_AI_agent_projects/code/parse_bizinfo_documents.py --allow-unverified
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CODE_DIR = Path(__file__).resolve().parent
DOWNLOAD_DIR = PROJECT_ROOT / "RM_AI_agent_projects" / "data" / "downloads"
REPORT_PATH = PROJECT_ROOT / "RM_AI_agent_projects" / "data" / "verify_report.json"
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BizinfoDocumentParser/1.0)",
}

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from bizinfo_utils import split_multi_attachment
from document_extractors import ExtractionResult, extract_document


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


def fetch_all_files(client: Client) -> list[dict[str, Any]]:
    response = (
        client.table("announcement_files")
        .select("file_id, announcement_id, file_name, file_url, file_kind")
        .order("file_id")
        .execute()
    )
    return response.data or []


def fetch_parsed_source_ids(client: Client) -> set[int]:
    response = (
        client.table("parsed_documents")
        .select("source_file_id")
        .not_.is_("source_file_id", "null")
        .execute()
    )
    return {row["source_file_id"] for row in (response.data or []) if row.get("source_file_id")}


def safe_filename(file_id: int, file_name: str | None, suffix: str) -> str:
    base = (file_name or f"file_{file_id}").strip()
    base = re.sub(r'[\\/:*?"<>|]+', "_", base)
    if not base.lower().endswith(suffix):
        base = f"{base}{suffix}"
    return f"{file_id}_{base}"


def download_parts(file_name: str | None, file_url: str) -> list[tuple[str | None, str, bytes]]:
    """단일 또는 @ 결합 URL을 다운로드해 (이름, url, content) 목록을 반환한다."""
    parts = split_multi_attachment(file_name, file_url)
    results: list[tuple[str | None, str, bytes]] = []
    for part_name, part_url in parts:
        response = requests.get(part_url, headers=REQUEST_HEADERS, timeout=90)
        response.raise_for_status()
        results.append((part_name, part_url, response.content))
    return results


def save_local_copy(file_id: int, file_name: str | None, content: bytes, file_type: str) -> Path:
    suffix_map = {"pdf": ".pdf", "hwp": ".hwp", "hwpx": ".hwpx"}
    suffix = suffix_map.get(file_type, ".bin")
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = DOWNLOAD_DIR / safe_filename(file_id, file_name, suffix)
    path.write_bytes(content)
    return path


def insert_parsed_row(
    client: Client,
    *,
    announcement_id: str,
    source_file_id: int,
    file_name: str | None,
    file_url: str,
    extracted_text: str,
) -> None:
    row = {
        "announcement_id": announcement_id,
        "source_file_id": source_file_id,
        "file_name": file_name,
        "file_url": file_url,
        "extracted_text": extracted_text,
        "parsed_at": datetime.now(timezone.utc).isoformat(),
    }
    client.table("parsed_documents").insert(row).execute()


def process_file(
    client: Client,
    file_row: dict[str, Any],
    *,
    force: bool,
    allow_unverified: bool,
    parsed_ids: set[int],
    report_rows: list[dict[str, Any]],
) -> str:
    file_id = file_row["file_id"]
    file_name = file_row.get("file_name")
    file_url = file_row["file_url"]
    announcement_id = file_row["announcement_id"]

    if file_id in parsed_ids and not force:
        return "skip_done"

    try:
        parts = download_parts(file_name, file_url)
        part_name, part_url, content = parts[0]
    except requests.RequestException as exc:
        report_rows.append(
            {
                "file_id": file_id,
                "file_name": file_name,
                "status": "fail_download",
                "error": str(exc),
            }
        )
        return "fail_download"

    if not content:
        report_rows.append(
            {"file_id": file_id, "file_name": file_name, "status": "fail_empty_download"}
        )
        return "fail_download"

    try:
        result: ExtractionResult = extract_document(content, part_name or file_name)
    except Exception as exc:
        report_rows.append(
            {
                "file_id": file_id,
                "file_name": file_name,
                "status": "fail_parse",
                "error": str(exc),
            }
        )
        return "fail_parse"

    report_rows.append(
        {
            "file_id": file_id,
            "file_name": file_name,
            "status": "parsed",
            "file_type": result.file_type,
            "verified": result.verified,
            "verify_note": result.verify_note,
            "text_length": len(result.text),
        }
    )

    if result.file_type in ("image", "other", "empty"):
        return f"skip_{result.file_type}"

    if not result.text:
        return "fail_empty"

    if not result.verified and not allow_unverified:
        return "fail_verify"

    try:
        save_local_copy(file_id, part_name or file_name, content, result.file_type)
    except OSError:
        pass

    if file_id in parsed_ids and force:
        client.table("parsed_documents").delete().eq("source_file_id", file_id).execute()

    try:
        insert_parsed_row(
            client,
            announcement_id=announcement_id,
            source_file_id=file_id,
            file_name=part_name or file_name,
            file_url=part_url,
            extracted_text=result.text,
        )
    except Exception as exc:
        report_rows[-1]["status"] = "fail_insert"
        report_rows[-1]["error"] = str(exc)
        return "fail_insert"

    return "ok_verified" if result.verified else "ok_unverified"


def main() -> None:
    parser = argparse.ArgumentParser(description="기업마당 문서 다운로드 및 원문 추출")
    parser.add_argument("--force", action="store_true", help="이미 파싱된 파일도 재처리")
    parser.add_argument(
        "--allow-unverified",
        action="store_true",
        help="검증 실패해도 텍스트가 있으면 적재",
    )
    args = parser.parse_args()

    print("=" * 64)
    print("기업마당 문서 다운로드 + 원문 추출 (PDF/HWP/HWPX)")
    print("=" * 64)

    load_env()
    client = get_supabase_client()
    files = fetch_all_files(client)
    parsed_ids = fetch_parsed_source_ids(client)
    report_rows: list[dict[str, Any]] = []

    print(f"✓ 대상 파일: {len(files)}건 (이미 파싱: {len(parsed_ids)}건)")

    stats: dict[str, int] = {}

    for index, file_row in enumerate(files, start=1):
        file_id = file_row["file_id"]
        file_name = file_row.get("file_name") or "(이름 없음)"
        result = process_file(
            client,
            file_row,
            force=args.force,
            allow_unverified=args.allow_unverified,
            parsed_ids=parsed_ids,
            report_rows=report_rows,
        )
        stats[result] = stats.get(result, 0) + 1

        if result.startswith("ok"):
            mark = "✓" if result == "ok_verified" else "△"
            print(f"[{index:02d}/{len(files)}] {mark} {file_id} | {file_name[:58]}")
        elif result not in ("skip_done",):
            print(f"[{index:02d}/{len(files)}] · {file_id} | {result} | {file_name[:50]}")

        time.sleep(0.2)

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(report_rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    ok_verified = stats.get("ok_verified", 0)
    ok_unverified = stats.get("ok_unverified", 0)
    skip_done = stats.get("skip_done", 0)
    fail_verify = stats.get("fail_verify", 0)
    fail_total = sum(
        stats.get(k, 0)
        for k in (
            "fail_download",
            "fail_parse",
            "fail_empty",
            "fail_insert",
            "fail_verify",
        )
    )

    print("-" * 64)
    print(
        f"완료 — 검증 통과 {ok_verified}건 | "
        f"검증 미통과 적재 {ok_unverified}건 | "
        f"이미 완료 {skip_done}건 | "
        f"검증 실패 {fail_verify}건 | "
        f"기타 실패/스킵 {fail_total - fail_verify + sum(stats.get(k,0) for k in stats if k.startswith('skip_') and k != 'skip_done')}건"
    )
    print(f"검증 리포트: {REPORT_PATH}")
    print(f"로컬 저장: {DOWNLOAD_DIR}")
    print("=" * 64)


if __name__ == "__main__":
    main()
