# 핀콕 — 정책금융 상담 AI 코파일럿

> 정책금융 상담사가 소상공인의 정리되지 않은 이야기를 구조화하고, 공식 공고 기준과 비교해 **준비 서류와 다음 행동**을 안내하도록 돕는 AI 업무 지원 시스템

- **기간**: 2026.06.29 ~ 2026.07.10
- **팀 구성**: 6명 (기획 2 · 개발 4)
- **프로그램**: 숭실대학교 AX 핀테크 기반 글로벌 취업역량 강화 프로그램
- **발표 자료**: [`금융 상담 코파일럿.pdf`](./금융%20상담%20코파일럿.pdf)

이 레포지토리는 프로젝트 중 **제가 담당한 데이터 수집 · DB 구축 파이프라인**의 코드를 기록용으로 정리한 것입니다.

## 1. 배경

정책자금은 중기부·소진공·지자체 등 기관마다 기준이 다르고, 금리·업종 제한·신용 커트라인이 수시로 바뀝니다. 상담사는 상담 중에 수백 페이지짜리 공고문 PDF와 HWP 파일을 직접 확인해야 하고, 고객이 말한 내용에서 빠진 정보(업력, 매출, 신용 등)도 계속 신경 써야 합니다.

핀콕은 이 과정을 다음 흐름으로 돕습니다.

1. **상담 입력**: 상담사가 고객과의 대화나 메모를 입력
2. **AI 구조화**: 업종·업력·매출·자금 용도 등을 정형 데이터로 추출하고, 빠진 항목은 추가 질문으로 안내
3. **사람 확인**: 상담사가 추출값을 검토하고 수정
4. **규칙 비교**: DB의 공고별 조건과 고객 정보를 대조해 적합 / 부적합 / 추가 확인으로 분류
5. **신청 준비**: 필요 서류, 발급처, 진행 절차를 담은 안내문 초안 생성


## 2. 담당 파트: 데이터 파이프라인

기업마당(Bizinfo) API로 금융 분야 정책 공고를 수집하고, 첨부된 PDF·HWP·HWPX 문서를 파싱한 뒤 LLM으로 구조화해 Supabase(PostgreSQL)에 적재합니다. 위 흐름의 4단계 **규칙 비교**에서 사용하는 공고 조건 데이터가 여기서 만들어집니다.

```
기업마당 API (금융 분야)
   │  ① build_bizinfo_db.py         소상공인 대상 공고 필터링 → 적재
   ▼
support_programs / announcements / announcement_files
   │  ② parse_bizinfo_documents.py  첨부파일 다운로드 + 원문 추출 + 검증
   ▼
parsed_documents
   │  ③ parse_bizinfo_details.py   구조화
   ▼
announcement_details / required_documents / application_channels
```

### 기술 스택

| 구분 | 사용 기술 |
|---|---|
| Language | Python |
| DB | Supabase (PostgreSQL) |
| LLM | OpenAI API, LangChain, Pydantic |
| 문서 파싱 | pdfplumber, pypdf, pyhwp (`hwp5txt`), zipfile + XML (HWPX) |
| 도구 | uv, Cursor AI |



## 3. DB 스키마

전체 DDL은 [`code/create_bizinfo_tables.sql`](./code/create_bizinfo_tables.sql)에 있습니다.

| 테이블 | 설명 |
|---|---|
| `support_programs` | 지원사업 단위 묶음 (유형: 대출 · 보증 · 보조금 · 바우처) |
| `announcements` | API 공고 원본 |
| `announcement_files` | 첨부 · 인쇄용 파일 목록 |
| `parsed_documents` | PDF/HWP/HWPX에서 추출한 원문 텍스트 |
| `announcement_details` | 자격 · 혜택 · 기간 등 구조화 상세 (공고당 1행) |
| `required_documents` | 구비서류 목록 (공고당 여러 행) |
| `application_channels` | 신청 경로 · 단계 (공고당 여러 행) |



## 4. 디렉토리 구조

```
.
├── code/
│   ├── build_bizinfo_db.py              # ① API → 공고/첨부파일 적재
│   ├── parse_bizinfo_documents.py       # ② 첨부파일 다운로드 + 원문 추출
│   ├── parse_bizinfo_details.py         # ③ LLM 구조화 추출
│   ├── document_extractors.py           # PDF/HWP/HWPX 추출 + 검증
│   ├── structured_extract_models.py     # Pydantic 스키마, 서류명 정규화
│   ├── bizinfo_utils.py                 # API 응답 파싱 · 정규화
│   ├── backfill_*.py, fix_*.py, clean_*.py   # 후처리 · 백필 스크립트
│   └── *.sql                            # 테이블 생성 · 마이그레이션
├── data/
│   └── downloads/                       # 수집한 공고 첨부파일
├── prompts/
└── 금융 상담 코파일럿.pdf                 # 발표 자료
```


## 5. 세부 구현 포인트

### 공고 수집 — 재실행해도 안전한 적재
- 금융 분야 공고 중 소상공인 대상만 필터링해서 적재합니다.
- 모든 테이블을 `upsert`로 적재해, 스크립트를 여러 번 돌려도 데이터가 중복되지 않습니다. 공고는 `announcement_id`, 첨부파일은 `(announcement_id, file_url)` 기준입니다.
- 공고명을 정규화해 같은 사업의 공고를 `support_programs` 하나로 묶습니다.

### 문서 파싱 — 형식별 이중 검증
파일 헤더로 형식을 판별하고, 검증을 통과한 문서만 DB에 적재합니다.
| 형식 | 검증 방식 |
|---|---|
| PDF | pdfplumber 2회 실행 일치 + pypdf 교차 비교 (유사도 0.90 이상) |
| HWPX | 정규식 추출 2회 실행 일치 + ElementTree 교차 비교 (유사도 0.92 이상) |
| HWP | hwp5txt 2회 실행 결과 일치 |

- 이미지 파일이나 지원하지 않는 형식은 건너뛰어서, 일부 문서 때문에 전체 파이프라인이 멈추지 않도록 했습니다.
- 파일마다 처리 결과(다운로드 실패, 파싱 실패, 검증 실패, 적재 실패, 성공)를 `verify_report.json`에 기록해서 실패 원인을 바로 추적할 수 있습니다.
- 이미 처리한 파일은 건너뛰고, `--force`로 다시 처리할 수 있습니다.

### LLM 구조화 추출
- `with_structured_output`과 Pydantic 스키마로 지원 자격, 한도, 최소 업력, 상시근로자 수, 신청 기간, 구비서류, 신청 경로를 정해진 형식으로 받습니다.
- 구비서류명은 `사업자등록증명원` → `business_registration`처럼 표준 키로 정규화합니다.
- 신청 경로는 API 원문을 규칙 기반으로 파싱한 결과와 LLM 추출 결과를 병합합니다.

### 데이터 정합성 문제 해결
- **구비서류 중복으로 `UNIQUE` 제약 위반** → 공고 ID와 문서 유형으로 원인을 추적한 결과, 원본 데이터에 같은 서류가 중복 등록되어 있었습니다. 정규화한 `doc_key` 기준으로 중복을 걸러낸 뒤 적재하도록 수정했습니다.
- **신청 경로의 병렬 선택지** → 같은 단계에 여러 은행 · 플랫폼을 선택할 수 있는 경우를 담기 위해, `UNIQUE` 제약을 `(announcement_id, step_order)`에서 `(announcement_id, step_order, channel_name)`으로 변경했습니다.
- 그 밖에 `@`로 묶여 들어온 첨부파일 행 분리, HWP 잔여 태그(`<표>`) 정리, 지역 범위 · 신청 경로 백필 스크립트를 작성했습니다. 모두 `--dry-run`으로 DB를 바꾸기 전에 결과를 미리 볼 수 있습니다.
