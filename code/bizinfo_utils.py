"""기업마당 API 응답 파싱·정규화 유틸리티."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any

FINANCE_CATEGORY_CODE = "01"
API_URL = "https://www.bizinfo.go.kr/uss/rss/bizinfoApi.do"

REGION_KEYWORDS = (
    "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
    "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
)

JURISDICTION_TO_REGION: dict[str, str] = {
    "서울특별시": "서울",
    "부산광역시": "부산",
    "대구광역시": "대구",
    "인천광역시": "인천",
    "광주광역시": "광주",
    "대전광역시": "대전",
    "울산광역시": "울산",
    "세종특별자치시": "세종",
    "경기도": "경기",
    "강원특별자치도": "강원",
    "강원도": "강원",
    "충청북도": "충북",
    "충청남도": "충남",
    "전북특별자치도": "전북",
    "전라북도": "전북",
    "전라남도": "전남",
    "경상북도": "경북",
    "경상남도": "경남",
    "제주특별자치도": "제주",
}

TITLE_BRACKET_TO_REGION: dict[str, str] = {
    "서울": "서울",
    "경기": "경기",
    "강원": "강원",
    "충북": "충북",
    "충남": "충남",
    "전북": "전북",
    "전남": "전남",
    "전남광주": "광주",
    "경북": "경북",
    "경남": "경남",
    "제주": "제주",
    "부산": "부산",
    "대구": "대구",
    "인천": "인천",
    "광주": "광주",
    "대전": "대전",
    "울산": "울산",
    "세종": "세종",
}

SUPPORT_TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "guarantee": ("보증", "신용보증", "보증드림"),
    "loan": ("대출", "융자", "자금", "경영안정", "운전자금"),
    "subsidy": ("보조금", "지원금", "이차보전", "이자보전", "이자지원"),
    "voucher": ("바우처", "상품권"),
}


def pick_field(item: dict[str, Any], *keys: str, default: str = "") -> str:
    for key in keys:
        value = item.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return default


def strip_html(text: str) -> str:
    if not text:
        return ""
    unescaped = html.unescape(text)
    no_tags = re.sub(r"<br\s*/?>", "\n", unescaped, flags=re.IGNORECASE)
    no_tags = re.sub(r"</p\s*>", "\n", no_tags, flags=re.IGNORECASE)
    no_tags = re.sub(r"<[^>]+>", "", no_tags)
    lines = [re.sub(r"\s+", " ", line).strip() for line in no_tags.splitlines()]
    return "\n".join(line for line in lines if line)


def normalize_program_name(title: str) -> str:
    """공고명에서 정규화된 지원사업명을 추출한다."""
    name = title.strip()
    name = re.sub(r"^\[[^\]]+\]\s*", "", name)
    name = re.sub(r"\b20\d{2}년?\b", "", name)
    name = re.sub(r"\b\d{1,2}차\b", "", name)
    name = re.sub(r"\b(공고|모집|안내|지원|사업)\b", "", name)
    name = re.sub(r"\s+", " ", name).strip(" -·")
    return name or title.strip()


def infer_support_type(*texts: str) -> str:
    joined = " ".join(t for t in texts if t)
    for support_type, keywords in SUPPORT_TYPE_KEYWORDS.items():
        if any(keyword in joined for keyword in keywords):
            return support_type
    return "other"


def extract_title_region(title: str) -> str | None:
    """공고명 앞 [지역] 괄호에서 지역을 추출한다."""
    match = re.match(r"^\[([^\]]+)\]", (title or "").strip())
    if not match:
        return None
    bracket = match.group(1).strip()
    if bracket in TITLE_BRACKET_TO_REGION:
        return TITLE_BRACKET_TO_REGION[bracket]
    for key, region in sorted(TITLE_BRACKET_TO_REGION.items(), key=lambda x: -len(x[0])):
        if key in bracket:
            return region
    for region in REGION_KEYWORDS:
        if region in bracket:
            return region
    return None


def infer_jurisdiction_region(jurisdiction: str) -> str | None:
    """소관기관명에서 시·도 단위 지역을 추출한다."""
    if not jurisdiction:
        return None
    if "중소벤처기업부" in jurisdiction:
        return "전국"
    for full_name, short_name in JURISDICTION_TO_REGION.items():
        if full_name in jurisdiction:
            return short_name
    for region in REGION_KEYWORDS:
        if jurisdiction.startswith(region):
            return region
    return None


def _resolve_title_institution_conflict(title_region: str, jurisdiction: str) -> str:
    """공고명 [지역]과 소관기관이 충돌하면 소관기관을 우선한다."""
    institution_region = infer_jurisdiction_region(jurisdiction)
    if not institution_region or institution_region == title_region:
        return title_region
    if institution_region == "전국":
        return title_region
    return institution_region


def infer_region_scope(
    hashtags: str,
    title: str,
    institution_name: str = "",
    *,
    is_nationwide: bool | None = None,
    eligible_region_tags: list[str] | None = None,
) -> str:
    """지원 지역 범위를 추론한다. (hashtags 다중 나열 버그 방지)"""
    if is_nationwide:
        return "전국"

    jurisdiction = (institution_name or "").split(" / ")[0].strip()
    if jurisdiction.startswith("중소벤처기업부") or "중소벤처기업부" in jurisdiction:
        return "전국"

    title_region = extract_title_region(title)
    if title_region:
        return _resolve_title_institution_conflict(title_region, jurisdiction)

    institution_region = infer_jurisdiction_region(jurisdiction)
    if institution_region:
        return institution_region

    if eligible_region_tags:
        normalized = [tag for tag in eligible_region_tags if tag in REGION_KEYWORDS]
        if len(normalized) == 1:
            return normalized[0]

    tags = [tag.strip() for tag in (hashtags or "").split(",") if tag.strip()]
    if "전국" in tags:
        return "전국"

    tag_regions = [tag for tag in tags if tag in REGION_KEYWORDS]
    if len(tag_regions) == 1:
        return tag_regions[0]

    return "전국"


def parse_api_datetime(value: str) -> str | None:
    """API 날짜 문자열을 ISO 8601 timestamptz 문자열로 변환한다."""
    if not value:
        return None
    raw = value.strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%Y%m%d%H%M%S",
        "%Y%m%d",
        "%Y.%m.%d",
    ):
        try:
            dt = datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue
    return None


def is_small_business_item(item: dict[str, Any]) -> bool:
    """소상공인 대상 공고인지 판별한다."""
    hashtags = pick_field(item, "hashtags", "hashTags")
    target = pick_field(item, "trgetNm", "trgtCn", "targetCn")
    title = pick_field(item, "pblancNm", "title")
    blob = f"{hashtags},{target},{title}"
    return "소상공인" in blob


def is_open_period(apply_period_raw: str) -> bool:
    """신청 기간 원문으로 모집 중 여부를 대략 판별한다."""
    if not apply_period_raw:
        return True
    lowered = apply_period_raw.lower()
    if "마감" in apply_period_raw or "종료" in apply_period_raw:
        return False
    if "예산 소진" in apply_period_raw or "소진시" in apply_period_raw:
        return True
    if "상시" in apply_period_raw:
        return True
    return "closed" not in lowered


def build_institution_name(item: dict[str, Any]) -> str:
    jrsd = pick_field(item, "jrsdInsttNm", "pldocInsttNm", "author")
    exc = pick_field(item, "excInsttNm")
    if jrsd and exc and jrsd != exc:
        return f"{jrsd} / {exc}"
    return jrsd or exc


def split_multi_attachment(file_name: str | None, file_url: str) -> list[tuple[str | None, str]]:
    """API가 @로 이어 붙인 복수 파일명·URL을 개별 (이름, URL) 쌍으로 분리한다."""
    urls = [part.strip() for part in file_url.split("@") if part.strip().startswith("http")]
    if len(urls) <= 1:
        return [(file_name, file_url)]

    names = [part.strip() for part in (file_name or "").split("@")] if file_name and "@" in file_name else []
    if len(names) != len(urls):
        names = [None] * len(urls)
        if file_name and "@" not in file_name:
            names[0] = file_name

    return list(zip(names, urls))


def normalize_channel_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip())[:100]


def infer_channel_type_from_text(*texts: str) -> str:
    blob = " ".join(t for t in texts if t)
    lowered = blob.lower()
    online_markers = (
        "온라인", "앱", "app", "웹", "http", "https", "포털", "누리집",
        "홈페이지", "비대면", "이메일", "@", "사이트", "모바일",
    )
    offline_markers = ("방문", "영업점", "우편", "내방", "창구", "지점", "센터", "시청", "구청")
    has_online = any(marker in lowered or marker in blob for marker in online_markers)
    has_offline = any(marker in blob for marker in offline_markers)
    if has_online and has_offline:
        return "both"
    if has_online:
        return "online"
    if has_offline:
        return "offline"
    return "both"


def _channel_detail_from_text(text: str) -> str:
    urls = re.findall(r"https?://[^\s)>\]]+", text)
    emails = re.findall(r"[\w.+-]+@[\w.-]+\.\w+", text)
    parts: list[str] = []
    for value in urls + emails:
        cleaned = value.rstrip(".,;")
        if cleaned not in parts:
            parts.append(cleaned)
    cleaned_text = re.sub(r"\s+", " ", text).strip()
    if parts:
        remainder = cleaned_text
        for part in parts:
            remainder = remainder.replace(part, "")
        remainder = remainder.strip(" /:")
        if remainder and len(remainder) > 8:
            return f"{remainder} | {' / '.join(parts)}"
        return " / ".join(parts)
    return cleaned_text[:500]


def _parse_bullet_channel(line: str, step_order: int) -> dict[str, Any] | None:
    line = line.strip().lstrip("-•·").strip()
    if not line or line.startswith("※"):
        return None

    name, detail = line, line
    if re.search(r"[:：]", line):
        name_part, detail_part = re.split(r"[:：]", line, maxsplit=1)
        name = name_part.strip()
        detail = detail_part.strip()

    name = re.sub(r"^(접수처|온라인|방문|모바일)\s*", "", name).strip() or "접수"
    if name in {"접수", "접수처", "온라인", "방문", "모바일"}:
        name = normalize_channel_name(detail.split("/")[0].strip()[:80]) or name
    if len(name) > 80 and not detail:
        detail = name

    detail_text = _channel_detail_from_text(detail)
    return {
        "step_order": step_order,
        "channel_type": infer_channel_type_from_text(line, detail),
        "channel_name": normalize_channel_name(name),
        "channel_detail": detail_text[:500] or None,
    }


def parse_apply_method_channels(
    apply_method_raw: str | None,
    apply_url: str | None = None,
) -> list[dict[str, Any]]:
    """API 신청방법 원문에서 application_channels 행을 추출한다."""
    text = (apply_method_raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        if apply_url:
            return [
                {
                    "step_order": 1,
                    "channel_type": "online",
                    "channel_name": "온라인 접수",
                    "channel_detail": apply_url,
                }
            ]
        return []

    channels: list[dict[str, Any]] = []

    if re.search(r"1단계.*2단계", text) and any(keyword in text for keyword in ("보증", "IBK", "은행")):
        channels = [
            {
                "step_order": 1,
                "channel_type": "online",
                "channel_name": "지역신용보증재단",
                "channel_detail": "보증신청 (온라인)",
            },
            {
                "step_order": 2,
                "channel_type": "online",
                "channel_name": "IBK기업은행",
                "channel_detail": "카드 발급신청 (온라인)",
            },
        ]
    else:
        numbered_items = re.findall(r"[①②③④⑤]\s*(.+?)(?=\n[①②③④⑤]|$)", text, re.S)
        if numbered_items:
            for index, item in enumerate(numbered_items, start=1):
                item = item.strip()
                channel = _parse_bullet_channel(item, index) or {
                    "step_order": index,
                    "channel_type": infer_channel_type_from_text(item),
                    "channel_name": f"신청 방법 {index}",
                    "channel_detail": _channel_detail_from_text(item),
                }
                channel["step_order"] = index
                channels.append(channel)

        if not channels:
            step_order = 1
            for raw_line in text.split("\n"):
                line = raw_line.strip()
                if not line.startswith(("-", "•", "·")):
                    continue
                channel = _parse_bullet_channel(line, step_order)
                if channel:
                    channels.append(channel)

        if not channels:
            first_line = text.split("\n")[0].strip()
            channels.append(
                {
                    "step_order": 1,
                    "channel_type": infer_channel_type_from_text(text),
                    "channel_name": first_line[:80] or "신청 접수",
                    "channel_detail": _channel_detail_from_text(text),
                }
            )

    if apply_url:
        url_present = any(apply_url in (channel.get("channel_detail") or "") for channel in channels)
        if not url_present:
            attached = False
            for channel in channels:
                if channel["channel_type"] in ("online", "both"):
                    existing = channel.get("channel_detail") or ""
                    channel["channel_detail"] = (
                        f"{existing} / {apply_url}".strip(" /") if existing else apply_url
                    )
                    attached = True
                    break
            if not attached:
                channels.append(
                    {
                        "step_order": channels[0]["step_order"] if channels else 1,
                        "channel_type": "online",
                        "channel_name": "온라인 접수",
                        "channel_detail": apply_url,
                    }
                )

    return finalize_application_channels(dedupe_application_channels(channels))


def finalize_application_channels(
    channels: list[dict[str, Any]],
    *,
    allow_same_step: bool = False,
) -> list[dict[str, Any]]:
    """DB 제약(구버전 step_order unique) 호환을 위해 병렬 선택지를 순번으로 펼친다."""
    channels = dedupe_application_channels(channels)
    if allow_same_step or len(channels) <= 1:
        return channels
    max_step = max(channel["step_order"] for channel in channels)
    if max_step > 1:
        return channels

    finalized: list[dict[str, Any]] = []
    for index, channel in enumerate(channels, start=1):
        detail = channel.get("channel_detail") or ""
        if not detail.startswith("[선택지]"):
            detail = f"[선택지] {detail}".strip()
        finalized.append({**channel, "step_order": index, "channel_detail": detail})
    return finalized


def dedupe_application_channels(channels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[int, str], dict[str, Any]] = {}
    for channel in channels:
        name = normalize_channel_name(channel.get("channel_name") or "접수")
        key = (int(channel.get("step_order") or 1), name.lower())
        row = {
            "step_order": int(channel.get("step_order") or 1),
            "channel_type": channel.get("channel_type") or "both",
            "channel_name": name,
            "channel_detail": channel.get("channel_detail") or None,
        }
        if key not in merged:
            merged[key] = row
            continue
        existing = merged[key]
        old_detail = existing.get("channel_detail") or ""
        new_detail = row.get("channel_detail") or ""
        if len(new_detail) > len(old_detail):
            existing["channel_detail"] = new_detail
        if existing["channel_type"] != row["channel_type"]:
            existing["channel_type"] = "both"
    return sorted(merged.values(), key=lambda item: (item["step_order"], item["channel_name"]))


def merge_application_channels(*channel_lists: list[Any]) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []
    for channel_list in channel_lists:
        for item in channel_list:
            if hasattr(item, "model_dump"):
                row = item.model_dump()
            elif hasattr(item, "step_order"):
                row = {
                    "step_order": item.step_order,
                    "channel_type": item.channel_type,
                    "channel_name": item.channel_name,
                    "channel_detail": item.channel_detail,
                }
            else:
                row = dict(item)
            flat.append(row)
    return finalize_application_channels(dedupe_application_channels(flat))


def extract_file_rows(announcement_id: str, item: dict[str, Any]) -> list[dict[str, Any]]:
    """API 항목에서 announcement_files 행 목록을 만든다."""
    rows: list[dict[str, Any]] = []
    pairs = (
        ("attachment", pick_field(item, "fileNm"), pick_field(item, "flpthNm")),
        ("print", pick_field(item, "printFileNm"), pick_field(item, "printFlpthNm")),
    )
    for file_kind, file_name, file_url in pairs:
        if not file_url:
            continue
        for split_name, split_url in split_multi_attachment(file_name, file_url):
            rows.append(
                {
                    "announcement_id": announcement_id,
                    "file_name": split_name or None,
                    "file_url": split_url,
                    "file_kind": file_kind,
                }
            )
    return rows


def map_support_program_row(item: dict[str, Any], program_name: str) -> dict[str, Any]:
    hashtags = pick_field(item, "hashtags", "hashTags")
    title = pick_field(item, "pblancNm", "title")
    target = pick_field(item, "trgetNm", "trgtCn", "targetCn")
    apply_period = pick_field(item, "reqstBeginEndDe", "reqstEndDt", "reqstDt")
    institution_name = build_institution_name(item)
    return {
        "program_name": program_name,
        "support_type": infer_support_type(title, hashtags, target),
        "institution_name": institution_name,
        "target_summary": strip_html(target) or None,
        "region_scope": infer_region_scope(hashtags, title, institution_name),
        "is_active": is_open_period(apply_period),
    }


def map_announcement_row(item: dict[str, Any], program_id: int) -> dict[str, Any]:
    announcement_id = pick_field(item, "pblancId", "seq")
    overview_raw = pick_field(item, "bsnsSumryCn", "bizPrposCn", "bizCn", "description")
    return {
        "announcement_id": announcement_id,
        "program_id": program_id,
        "announcement_name": pick_field(item, "pblancNm", "title"),
        "summary_text": strip_html(overview_raw) or None,
        "apply_period_raw": pick_field(item, "reqstBeginEndDe", "reqstEndDt", "reqstDt") or None,
        "apply_method_raw": pick_field(item, "reqstMthPapersCn") or None,
        "apply_url": pick_field(item, "rceptEngnHmpgUrl") or None,
        "detail_url": pick_field(item, "pblancUrl", "link") or None,
        "contact_info": pick_field(item, "refrncNm") or None,
        "registered_at": parse_api_datetime(pick_field(item, "creatPnttm", "pubDate")),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
