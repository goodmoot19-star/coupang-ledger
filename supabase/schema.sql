-- 쿠팡 장부 Supabase(Postgres) 구조
-- Supabase 대시보드 > SQL Editor 에 붙여넣고 실행한다.
-- 매입·재고 화면도 쓰려면 이 파일 다음에 inventory.sql을 실행한다.
-- collector/ledger/schema_sqlite.sql 과 표·칸 이름이 같다.
-- 구매자 이름·주소·전화번호·우편번호 칸은 의도적으로 없다.

create table if not exists orders (
    order_item_key   text primary key,
    order_id         text not null,
    shipment_box_id  text not null,
    vendor_item_id   text not null,
    product_name     text not null,
    ordered_at       timestamptz not null,
    status           text not null,
    quantity         integer not null,
    order_amount     bigint not null,
    source           text not null,
    updated_at       timestamptz not null default now()
);

create table if not exists claims (
    claim_key        text primary key,
    receipt_id       text not null,
    order_id         text not null,
    vendor_item_id   text not null,
    claim_type       text not null,
    claim_status     text not null,
    quantity         integer not null,
    created_at       timestamptz not null,
    source           text not null,
    updated_at       timestamptz not null default now()
);

create table if not exists sales (
    sale_key           text primary key,
    order_id           text not null,
    sale_type          text not null,
    vendor_item_id     text not null,
    product_name       text not null,
    sale_date          date,
    recognition_date   date not null,
    settlement_date    date,
    quantity           integer not null,
    sale_amount        bigint not null,
    seller_discount    bigint not null,
    service_fee        bigint not null,
    settlement_amount  bigint not null,
    source             text not null,
    updated_at         timestamptz not null default now()
);

create table if not exists payouts (
    payout_key         text primary key,
    settlement_type    text not null,
    settlement_date    date not null,
    recognition_from   date not null,
    recognition_to     date not null,
    total_sale         bigint not null,
    service_fee        bigint not null,
    deduction_amount   bigint not null,
    final_amount       bigint not null,
    status             text not null,
    source             text not null,
    updated_at         timestamptz not null default now()
);

create table if not exists products (
    vendor_item_id   text primary key,
    product_name     text not null,
    first_seen       date not null,
    last_seen        date not null
);

create table if not exists product_costs (
    id               bigint generated always as identity primary key,
    vendor_item_id   text not null,
    unit_cost        bigint not null,
    effective_from   date not null,
    created_at       timestamptz not null default now(),
    unique (vendor_item_id, effective_from)
);

create table if not exists expenses (
    id               bigint generated always as identity primary key,
    expense_date     date not null,
    category         text not null,
    amount           bigint not null,
    memo             text,
    created_at       timestamptz not null default now()
);

create table if not exists public.namhae_orders (
    order_no                 text primary key,
    order_status             text not null,
    shipping_amount          bigint,
    shipping_payment_status  text,
    updated_at               timestamptz not null
);

create table if not exists public.namhae_order_items (
    order_no         text not null references public.namhae_orders(order_no),
    pro_no           text not null,
    product_code     text not null,
    product_name     text not null,
    product_status   text not null,
    shop_order_no    text not null,
    updated_at       timestamptz not null,
    primary key (order_no, pro_no)
);

alter table public.namhae_orders enable row level security;
alter table public.namhae_order_items enable row level security;
grant select, insert, update on public.namhae_orders, public.namhae_order_items to service_role;
grant select on public.namhae_orders, public.namhae_order_items to authenticated;
drop policy if exists "signed-in read" on public.namhae_orders;
drop policy if exists "signed-in read" on public.namhae_order_items;
create policy "signed-in read" on public.namhae_orders for select to authenticated using (true);
create policy "signed-in read" on public.namhae_order_items for select to authenticated using (true);

create table if not exists sync_runs (
    run_id           text primary key,
    mode             text not null,
    started_at       timestamptz not null,
    finished_at      timestamptz,
    status           text not null,
    window_from      date not null,
    window_to        date not null,
    counts_json      jsonb,
    error            text
);

create table if not exists app_state (
    key              text primary key,
    value            text not null,
    updated_at       timestamptz not null default now()
);

create index if not exists orders_ordered_at_idx on orders (ordered_at);
create index if not exists sales_recognition_date_idx on sales (recognition_date);
create index if not exists payouts_settlement_date_idx on payouts (settlement_date);

-- API 접근 권한. 2026년 5월 이후 새 Supabase 프로젝트는 표를 만들어도 자동으로 열리지 않으므로 직접 준다.
-- 로그인하지 않은 사용자(anon)에게는 아무 권한도 주지 않는다.
grant select, insert, update, delete
  on public.orders, public.claims, public.sales, public.payouts, public.products,
     public.product_costs, public.expenses, public.sync_runs, public.app_state
  to service_role;
grant usage, select on all sequences in schema public to service_role;

grant select
  on public.orders, public.claims, public.sales, public.payouts, public.products,
     public.product_costs, public.expenses, public.sync_runs, public.app_state
  to authenticated;
grant insert, update on public.product_costs to authenticated;   -- 장부 화면에서 원가 저장
grant insert, delete on public.expenses to authenticated;        -- 장부 화면에서 비용 추가·삭제
grant usage, select on all sequences in schema public to authenticated;

-- 행 수준 보안: 로그인한 사용자만 읽고 쓴다.
-- 수집기는 service_role 키로 접속하므로 이 규칙을 거치지 않는다(판매자 PC에만 보관).
do $$
declare t text;
begin
  foreach t in array array['orders','claims','sales','payouts','products','product_costs','expenses','sync_runs','app_state']
  loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists "signed-in users" on %I', t);
    execute format('create policy "signed-in users" on %I for all to authenticated using (true) with check (true)', t);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- 로그인 계정은 하나만.
-- 위 규칙은 "로그인한 사람은 장부를 볼 수 있음"이다. 누가 회원가입을 해서 매출을 보는 일이 없도록
-- 첫 계정(장부 주인)을 만든 뒤에는 새 계정이 만들어지지 않게 막는다.
-- 비밀번호 찾기·변경은 새 계정이 아니므로 그대로 된다.
-- ---------------------------------------------------------------------------
create or replace function public.ledger_only_one_login()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if (select count(*) from auth.users) >= 1 then
    raise exception '장부 로그인 계정은 하나만 만들 수 있어요. 이미 계정이 있습니다.';
  end if;
  return new;
end
$$;

drop trigger if exists ledger_only_one_login on auth.users;
create trigger ledger_only_one_login
  before insert on auth.users
  for each row execute function public.ledger_only_one_login();
