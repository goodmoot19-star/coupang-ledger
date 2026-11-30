# AI 코딩 도구(Codex, Claude Code 등)를 위한 안내

이 저장소는 쿠팡 판매자가 자기 PC와 휴대폰으로 보는 장부다. 사용자는 개발을 모르는 판매자다.
변경을 요청받으면 아래를 지킨다.

## 구조

- `collector/` 수집기와 트레이 프로그램(Python 3.12, 표준 라이브러리 + pystray·Pillow). 사용자 PC에서 돈다.
  - `ledger/app.py` 트레이 아이콘·상태 창·설정 창(tkinter)
  - `ledger/runner.py` 수집 한 번, `ledger/normalize.py` 쿠팡 응답 → 장부 한 줄
  - `ledger/coupang_client.py` 쿠팡 Open API(서명, 오류 분류). **읽기(GET)만** 한다
- `web/` 장부 화면(Next.js, Cloudflare Workers). `lib/ledger-core.ts`의 계산은 `collector`의 계산과 같아야 한다
- `supabase/schema.sql` 데이터베이스 구조

## 반드시 지킬 것

1. 쿠팡에 쓰기 요청(POST·PUT·DELETE)을 추가하지 않는다. 주문·상품을 바꾸는 기능은 만들지 않는다.
2. 구매자 이름·주소·전화번호를 저장하는 칸을 만들지 않는다.
3. 새 외부 주소로 데이터를 보내는 코드를 넣으면 `SECURITY.md`의 표도 같이 고친다.
4. 키·비밀번호를 코드나 문서에 넣지 않는다. 설정은 `.env`(수집기)와 Cloudflare 변수(화면)로만 받는다.
5. 화면 문구는 쉬운 한국어로 쓴다. 사용자는 개발 용어를 모른다.

## 바꾼 뒤 확인

```bash
cd collector && python -m pip install pytest && python -m pytest -q tests
cd web && npm ci && npm run typecheck && npm test
```

계산을 바꾸면 `collector/ledger/report.py`와 `web/lib/ledger-core.ts`를 함께 바꾸고, `web/tests/parity.test.ts`가 통과해야 한다.
