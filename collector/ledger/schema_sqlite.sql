-- 쿠팡 장부 로컬 DB 구조 (SQLite)
-- supabase/schema.sql 과 같은 표, 같은 칸 이름을 쓴다.
-- 구매자 이름·주소·전화번호·우편번호 칸은 의도적으로 없다. (tests/test_no_pii.py 가 감시)

CREATE TABLE IF NOT EXISTS orders (
    order_item_key   TEXT PRIMARY KEY,          -- shipment_box_id:vendor_item_id
    order_id         TEXT NOT NULL,
    shipment_box_id  TEXT NOT NULL,
    vendor_item_id   TEXT NOT NULL,
    product_name     TEXT NOT NULL,
    ordered_at       TEXT NOT NULL,             -- 한국 시간 ISO 8601
    status           TEXT NOT NULL,             -- ACCEPT, INSTRUCT, DEPARTURE, DELIVERING, FINAL_DELIVERY ...
    quantity         INTEGER NOT NULL,
    order_amount     INTEGER NOT NULL,          -- 고객 결제 기준 상품 금액(원)
    source           TEXT NOT NULL,             -- api | mock | excel
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claims (
    claim_key        TEXT PRIMARY KEY,          -- receipt_id:vendor_item_id
    receipt_id       TEXT NOT NULL,
    order_id         TEXT NOT NULL,
    vendor_item_id   TEXT NOT NULL,
    claim_type       TEXT NOT NULL,             -- CANCEL | RETURN
    claim_status     TEXT NOT NULL,
    quantity         INTEGER NOT NULL,
    created_at       TEXT NOT NULL,
    source           TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sales (
    sale_key           TEXT PRIMARY KEY,        -- order_id:sale_type:vendor_item_id:recognition_date
    order_id           TEXT NOT NULL,
    sale_type          TEXT NOT NULL,           -- SALE | REFUND
    vendor_item_id     TEXT NOT NULL,           -- 배송비 줄은 'DELIVERY'
    product_name       TEXT NOT NULL,
    sale_date          TEXT,
    recognition_date   TEXT NOT NULL,           -- 매출인식일
    settlement_date    TEXT,                    -- 정산 예정일
    quantity           INTEGER NOT NULL,        -- 환불은 음수
    sale_amount        INTEGER NOT NULL,
    seller_discount    INTEGER NOT NULL,
    service_fee        INTEGER NOT NULL,        -- 판매수수료 + 부가세
    settlement_amount  INTEGER NOT NULL,        -- 판매자 정산 대상 금액
    source             TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payouts (
    payout_key         TEXT PRIMARY KEY,        -- settlement_type:settlement_date:recognition_from
    settlement_type    TEXT NOT NULL,           -- WEEKLY | MONTHLY | ...
    settlement_date    TEXT NOT NULL,           -- 지급(예정)일
    recognition_from   TEXT NOT NULL,
    recognition_to     TEXT NOT NULL,
    total_sale         INTEGER NOT NULL,
    service_fee        INTEGER NOT NULL,
    deduction_amount   INTEGER NOT NULL,
    final_amount       INTEGER NOT NULL,        -- 실제 지급액
    status             TEXT NOT NULL,           -- SUBJECT(예정) | DONE(지급완료)
    source             TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    vendor_item_id   TEXT PRIMARY KEY,
    product_name     TEXT NOT NULL,
    first_seen       TEXT NOT NULL,
    last_seen        TEXT NOT NULL
);

-- 원가는 적용 시작일과 함께 쌓는다. 매입가가 바뀌어도 지난 이익은 그대로다.
CREATE TABLE IF NOT EXISTS product_costs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_item_id   TEXT NOT NULL,
    unit_cost        INTEGER NOT NULL,
    effective_from   TEXT NOT NULL,             -- YYYY-MM-DD
    created_at       TEXT NOT NULL,
    UNIQUE (vendor_item_id, effective_from)
);

CREATE TABLE IF NOT EXISTS inventory_sale_costs (
    sale_key      TEXT PRIMARY KEY,
    quantity      INTEGER NOT NULL,
    cost_amount   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_date     TEXT NOT NULL,
    category         TEXT NOT NULL,             -- 광고비, 택배비, 포장비 ...
    amount           INTEGER NOT NULL,
    memo             TEXT,
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS namhae_orders (
    order_no                 TEXT PRIMARY KEY,
    order_status             TEXT NOT NULL,
    shipping_amount          INTEGER,
    shipping_payment_status  TEXT,
    updated_at               TEXT NOT NULL,
    pending_upload           INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS namhae_order_items (
    order_no         TEXT NOT NULL REFERENCES namhae_orders(order_no),
    pro_no           TEXT NOT NULL,
    product_code     TEXT NOT NULL,
    product_name     TEXT NOT NULL,
    product_status   TEXT NOT NULL,
    shop_order_no    TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (order_no, pro_no)
);

-- 수집 실행 이력. 시작만 있고 끝이 없는 줄 = 중간에 멈춘 실행.
CREATE TABLE IF NOT EXISTS sync_runs (
    run_id           TEXT PRIMARY KEY,
    mode             TEXT NOT NULL,             -- mock | live
    started_at       TEXT NOT NULL,
    finished_at      TEXT,
    status           TEXT NOT NULL,             -- running | success | failed | interrupted
    window_from      TEXT NOT NULL,
    window_to        TEXT NOT NULL,
    counts_json      TEXT,
    error            TEXT
);

CREATE TABLE IF NOT EXISTS app_state (
    key              TEXT PRIMARY KEY,
    value            TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
