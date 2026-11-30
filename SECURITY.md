# 보안 확인 안내

이 프로그램은 쿠팡 판매 정보를 다룹니다. 그래서 **무엇을 어디로 보내는지 직접 확인할 수 있게** 모든 코드를 공개합니다.
아래 내용이 코드와 다르면 쓰지 마세요.

## 프로그램이 연결하는 곳 (전부)

| 어디 | 왜 | 코드 위치 |
| --- | --- | --- |
| `api-gateway.coupang.com` | 쿠팡 주문·정산 정보 읽기 (읽기만 함) | `collector/ledger/coupang_client.py` |
| `www.namhaeunsong.net` | 남해운송 주문 상태·배송비 조회. 설정한 회원 아이디·API 키·주문번호를 HTTPS로 전송 | `collector/ledger/namhae_client.py` |
| `api.ipify.org` | 이 PC의 인터넷 주소(IP) 확인. 쿠팡 등록 IP와 같은지 보려고 | `collector/ledger/runner.py` |
| 내가 만든 Supabase 주소 | 장부 데이터 저장 (내 계정) | `collector/ledger/supabase_sync.py` |
| `api.telegram.org`, 디스코드 웹훅 | 알림. 설정했을 때만 | `collector/ledger/alerts.py` |
| `cdn.jsdelivr.net` | 장부 화면 글꼴(Pretendard) | `web/app/layout.tsx` |

이 밖의 주소로는 아무것도 보내지 않습니다. 개발자 서버는 없습니다. 개발자는 내 데이터를 볼 수 없습니다.

## 쿠팡에서 하는 일

- **읽기만 합니다.** 주문 확인, 발송 처리, 가격 변경 같은 "쓰기" 요청은 코드에 없습니다.
  `coupang_client.py`에서 `"GET"` 말고 다른 요청이 없는지 확인할 수 있습니다.
- 구매자 이름·주소·전화번호는 **저장하지 않습니다.** 장부 표에 그런 칸이 아예 없고, 시험(`collector/tests`)이 이를 감시합니다.

## 남해운송에서 하는 일

- 주문 조회(`EX_301`)를 실행합니다. 장부에는 주문·상품 식별자, 상품명과 상태, 배송비와 결제 여부를 저장합니다.
- 수취인 이름·주소, 통관 확인 정보, 주문 채팅과 응답 전문은 저장 대상에서 제외합니다.

## 비밀값이 있는 곳

| 비밀값 | 저장 위치 | 주의 |
| --- | --- | --- |
| 쿠팡 Access Key·Secret Key | 내 PC `%LOCALAPPDATA%\CoupangLedger\.env` | 암호화되지 않은 글자 파일입니다. PC를 다른 사람과 같이 쓰면 주의하세요 |
| 남해운송 API 키 | 같은 파일 | 남해운송 연결에 사용합니다. 장부 서버로 보내지 않습니다 |
| Supabase secret key | 같은 파일 | 장부 데이터를 모두 읽고 쓸 수 있는 키입니다. 누구에게도 보내지 마세요 |
| Supabase publishable key | Cloudflare 변수 | 공개돼도 되는 키입니다. 로그인해야 데이터를 볼 수 있습니다 |

- [문제 해결 정보 복사]로 만든 글에는 키가 들어가지 않습니다 (`collector/ledger/tools.py`의 `support_report`).
- 장부 화면에는 로그인한 계정만 들어갈 수 있고, 로그인 계정은 하나만 만들 수 있습니다 (`supabase/schema.sql` 맨 아래).

## 직접 확인하는 방법

1. **AI에게 맡기기 (쉬움).** ChatGPT, Claude 등에 이 저장소 주소를 주고 이렇게 물어보세요.
   > 이 저장소 코드가 쿠팡 키나 판매 데이터를 `SECURITY.md`에 적힌 곳 말고 다른 곳으로 보내는지, 쿠팡에 쓰기 요청을 하는지 확인해 줘.
2. **글자로 찾기.** GitHub 저장소 위쪽 검색창에서 `https://`, `urlopen`, `fetch(` 를 찾아보면 연결하는 곳이 모두 나옵니다.
3. **실행 파일 확인.** Releases 의 `CoupangLedger.exe` 는 GitHub Actions(`.github/workflows/build-exe.yml`)가 이 저장소 코드로 만든 것입니다.
   Actions 탭의 실행 기록에서 어떤 코드로 만들었는지 볼 수 있습니다.

## 문제를 발견하면

GitHub 저장소의 Issues 에 적어 주세요. 키나 판매 정보는 적지 마세요.
