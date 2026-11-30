-- schema.sql을 먼저 실행한 장부에 매입·환율·재고 기능을 추가한다.
begin;

create table if not exists public.stock_products (
    sku text primary key check (char_length(sku) between 1 and 60),
    name text not null check (char_length(name) between 1 and 150),
    safety_stock integer not null default 0 check (safety_stock >= 0)
);
create table if not exists public.stock_options (
    vendor_item_id text primary key check (vendor_item_id ~ '^[0-9]{1,30}$'),
    sku text not null references public.stock_products,
    channel text not null check (channel in ('domestic', 'growth')),
    sale_price_won bigint check (sale_price_won > 0),
    platform_fee_pct numeric(7,4) not null default 0 check (platform_fee_pct between 0 and 100),
    selling_cost_won bigint not null default 0 check (selling_cost_won >= 0)
);
create table if not exists public.weekly_exchange_rates (
    valid_from date primary key,
    valid_to date not null check (valid_to = valid_from + 6),
    krw_per_cny numeric(12,4) not null check (krw_per_cny > 0),
    source text not null check (char_length(source) between 1 and 250)
);
create table if not exists public.purchase_orders (
    id uuid primary key,
    supplier text not null check (char_length(supplier) between 1 and 150),
    purchased_on date not null,
    namhae_order_no text references public.namhae_orders,
    deposit_on date,
    paid_on date not null check (deposit_on <= paid_on),
    actual_rate numeric(12,4) not null check (actual_rate > 0),
    goods_won bigint not null check (goods_won >= 0),
    purchase_fee_won bigint not null check (purchase_fee_won >= 0),
    second_paid_on date check (second_paid_on >= paid_on),
    freight_won bigint check (freight_won >= 0),
    other_won bigint check (other_won >= 0),
    freight_basis text check (freight_basis in ('quantity', 'value')),
    finalized_at timestamptz,
    created_at timestamptz not null default now()
);
create table if not exists public.stock_lots (
    id uuid primary key,
    purchase_id uuid references public.purchase_orders,
    line_no integer,
    sku text not null references public.stock_products,
    quantity integer not null check (quantity > 0),
    unit_cny numeric(14,4) check (unit_cny >= 0),
    goods_won bigint check (goods_won >= 0),
    purchase_fee_won bigint check (purchase_fee_won >= 0),
    freight_won bigint check (freight_won >= 0),
    other_won bigint check (other_won >= 0),
    landed_won bigint generated always as (goods_won + purchase_fee_won + freight_won + other_won) stored,
    created_at timestamptz not null default now(),
    unique (purchase_id, line_no)
);
create table if not exists public.stock_movements (
    id bigint generated always as identity primary key,
    request_id uuid not null,
    lot_id uuid not null references public.stock_lots,
    kind text not null check (kind in (
        'purchase', 'opening', 'count_in', 'transfer', 'sale', 'return', 'inspect_pass', 'inspect_fail', 'count_out'
    )),
    from_location text,
    to_location text,
    quantity integer not null check (quantity > 0),
    sale_key text,
    sale_movement_id bigint references public.stock_movements,
    sale_unit_cost numeric,
    memo text check (char_length(memo) <= 200),
    created_at timestamptz not null default now(),
    check (from_location is distinct from to_location),
    check (from_location in ('ordered','china','transit','domestic','growth','domestic_check','growth_check','china_bad','domestic_bad','growth_bad')),
    check (to_location in ('ordered','china','transit','domestic','growth','domestic_check','growth_check','china_bad','domestic_bad','growth_bad'))
);

create index if not exists stock_movements_request on public.stock_movements (request_id);
create index if not exists stock_movements_lot on public.stock_movements (lot_id);
create index if not exists stock_movements_sale on public.stock_movements (sale_key) where kind = 'sale';
create index if not exists stock_movements_return on public.stock_movements (sale_movement_id);
create index if not exists stock_lots_sku on public.stock_lots (sku);

create or replace view public.stock_balances with (security_invoker = true) as
select lot_id, location, sum(delta) as quantity
from (
    select lot_id, to_location as location, quantity as delta from public.stock_movements where to_location is not null
    union all
    select lot_id, from_location, -quantity from public.stock_movements where from_location is not null
) moves
group by lot_id, location
having sum(delta) > 0;

-- 한 판매가 여러 차수에서 출고된 경우에는 실제 출고한 수량으로 합산한다.
-- 환불은 원주문의 출고원가를 수량으로 안분한다. 재입고는 별도의 검수 이력을 따른다.
create or replace view public.inventory_sale_costs with (security_invoker = true) as
with allocated as (
    select s.sale_key, s.order_id, s.vendor_item_id, s.recognition_date, s.quantity,
           sum(m.sale_unit_cost * m.quantity) as exact_cost
    from public.sales s join public.stock_movements m on m.sale_key = s.sale_key and m.kind = 'sale'
    where s.quantity > 0 and s.sale_type = 'SALE' and s.source <> 'mock'
    group by s.sale_key
    having sum(m.quantity) = s.quantity
), original as (
    select s.order_id, s.vendor_item_id, sum(s.quantity) as quantity, sum(a.exact_cost) as exact_cost
    from public.sales s left join allocated a on a.sale_key = s.sale_key
    where s.sale_type = 'SALE' and s.quantity > 0 and s.source <> 'mock'
    group by s.order_id, s.vendor_item_id
    having count(*) = count(a.sale_key)
), refunds as (
    select s.*, -sum(s.quantity::bigint) over (
        partition by s.order_id, s.vendor_item_id order by s.recognition_date, s.sale_key rows unbounded preceding
    ) as refund_quantity
    from public.sales s
    where s.sale_type = 'REFUND' and s.quantity < 0 and s.source <> 'mock'
)
select sale_key, recognition_date, quantity, round(exact_cost)::bigint as cost_amount from allocated
union all
select r.sale_key, r.recognition_date, r.quantity,
       (round(o.exact_cost * (r.refund_quantity + r.quantity) / o.quantity)
        - round(o.exact_cost * r.refund_quantity / o.quantity))::bigint
from refunds r join original o using (order_id, vendor_item_id)
where r.refund_quantity <= o.quantity;

create or replace view public.stock_unallocated_sales with (security_invoker = true) as
select s.sale_key, s.order_id, s.vendor_item_id, s.recognition_date, s.quantity,
       o.sku, o.channel
from public.sales s join public.stock_options o using (vendor_item_id)
where s.sale_type = 'SALE' and s.quantity > 0 and s.source <> 'mock'
  and not exists (select 1 from public.stock_movements m where m.sale_key = s.sale_key and m.kind = 'sale');

create or replace view public.stock_returnable_sales with (security_invoker = true) as
select m.id, m.lot_id, l.sku, m.sale_key, s.order_id, m.from_location,
       m.quantity - coalesce(sum(r.quantity), 0) as quantity
from public.stock_movements m join public.stock_lots l on l.id = m.lot_id
join public.sales s on s.sale_key = m.sale_key
left join public.stock_movements r on r.sale_movement_id = m.id
where m.kind = 'sale'
group by m.id, l.sku, s.order_id
having m.quantity > coalesce(sum(r.quantity), 0);

-- 단일 계정 장부의 검증과 변경을 한 트랜잭션에 직렬화한다.
create or replace function public.stock_write_lock() returns void
language plpgsql security definer set search_path = '' as $$
begin
    if auth.uid() is null then raise exception '로그인해 주세요.'; end if;
    perform pg_advisory_xact_lock(823014, 1);
end;
$$;

create or replace function public.stock_save_product(p_sku text, p_name text, p_safety integer)
returns void language plpgsql security definer set search_path = '' as $$
begin
    perform public.stock_write_lock();
    insert into public.stock_products (sku, name, safety_stock) values (p_sku, p_name, p_safety)
    on conflict (sku) do update set name = excluded.name, safety_stock = excluded.safety_stock;
end;
$$;

create or replace function public.stock_save_option(
    p_id text, p_sku text, p_channel text, p_price bigint, p_fee numeric, p_selling_cost bigint
)
returns void language plpgsql security definer set search_path = '' as $$
begin
    perform public.stock_write_lock();
    insert into public.stock_options (vendor_item_id, sku, channel, sale_price_won, platform_fee_pct, selling_cost_won)
    values (p_id, p_sku, p_channel, p_price, p_fee, p_selling_cost)
    on conflict (vendor_item_id) do update set sku = excluded.sku, channel = excluded.channel,
        sale_price_won = excluded.sale_price_won, platform_fee_pct = excluded.platform_fee_pct,
        selling_cost_won = excluded.selling_cost_won;
end;
$$;

create or replace function public.stock_save_rate(p_from date, p_rate numeric, p_source text)
returns void language plpgsql security definer set search_path = '' as $$
begin
    perform public.stock_write_lock();
    if exists (
        select 1 from public.weekly_exchange_rates
        where valid_from <> p_from and valid_from <= p_from + 6 and valid_to >= p_from
    ) then raise exception '기존 환율의 적용 기간과 겹쳐요.'; end if;
    insert into public.weekly_exchange_rates values (p_from, p_from + 6, p_rate, p_source)
    on conflict (valid_from) do update set krw_per_cny = excluded.krw_per_cny, source = excluded.source;
end;
$$;

create or replace function public.stock_create_purchase(
    p_id uuid, p_supplier text, p_purchase_on date, p_namhae text, p_deposit_on date, p_paid_on date, p_rate numeric,
    p_goods bigint, p_fee bigint, p_lines jsonb
) returns void language plpgsql security definer set search_path = '' as $$
begin
    perform public.stock_write_lock();
    if exists (select 1 from public.purchase_orders where id = p_id) then return; end if;
    if p_lines is null or jsonb_typeof(p_lines) <> 'array' or jsonb_array_length(p_lines) not between 1 and 60
        or exists (
            select 1 from jsonb_to_recordset(p_lines) as item(sku text, quantity integer, unit_cny numeric)
            where item.sku is null or item.quantity is null or item.unit_cny is null
        ) then raise exception '매입 상품과 수량, 위안 단가를 입력해 주세요.'; end if;
    if p_purchase_on > (now() at time zone 'Asia/Seoul')::date or p_paid_on > (now() at time zone 'Asia/Seoul')::date
        then raise exception '매입일과 결제일은 오늘까지 입력할 수 있어요.'; end if;

    insert into public.purchase_orders (id, supplier, purchased_on, namhae_order_no, deposit_on, paid_on, actual_rate, goods_won, purchase_fee_won)
    values (p_id, p_supplier, p_purchase_on, p_namhae, p_deposit_on, p_paid_on, p_rate, p_goods, p_fee);
    with new_lots as (
        insert into public.stock_lots (id, purchase_id, line_no, sku, quantity, unit_cny)
        select gen_random_uuid(), p_id, pos, item.sku, item.quantity, item.unit_cny
        from rows from (jsonb_to_recordset(p_lines) as (sku text, quantity integer, unit_cny numeric))
            with ordinality as item(sku, quantity, unit_cny, pos)
        returning id, quantity
    )
    insert into public.stock_movements (request_id, lot_id, kind, to_location, quantity)
    select p_id, id, 'purchase', 'ordered', quantity from new_lots;
end;
$$;

create or replace function public.stock_finalize_purchase(
    p_id uuid, p_paid_on date, p_freight bigint, p_other bigint, p_basis text
) returns void language plpgsql security definer set search_path = '' as $$
declare purchase public.purchase_orders%rowtype;
        remaining_freight bigint;
begin
    perform public.stock_write_lock();
    select * into purchase from public.purchase_orders where id = p_id;
    if not found then raise exception '매입을 찾을 수 없어요.'; end if;
    if purchase.finalized_at is not null then
        if (purchase.second_paid_on, purchase.freight_won, purchase.other_won, purchase.freight_basis)
            is not distinct from (p_paid_on, p_freight, p_other, p_basis) then return; end if;
        raise exception '이미 원가가 확정된 매입이에요.';
    end if;
    if p_paid_on is null or p_paid_on < purchase.paid_on or p_paid_on > (now() at time zone 'Asia/Seoul')::date
        or p_freight is null or p_freight < 0 or p_other is null or p_other < 0
        or p_basis is null or p_basis not in ('quantity', 'value')
        then raise exception '2차 결제일·비용·배분 기준을 확인해 주세요.'; end if;
    if p_basis = 'value' and (p_freight > 0 or p_other > 0) and not exists (
        select 1 from public.stock_lots where purchase_id = p_id and unit_cny > 0
    ) then raise exception '상품가 합계가 0이면 수량 기준으로 배분해 주세요.'; end if;

    select n.shipping_amount - coalesce((
        select sum(o.freight_won) from public.purchase_orders o
        where o.namhae_order_no = n.order_no and o.id <> p_id and o.finalized_at is not null
    ), 0) into remaining_freight
    from public.namhae_orders n where n.order_no = purchase.namhae_order_no and n.shipping_payment_status = 'Y';
    if remaining_freight is not null and p_freight > greatest(0, remaining_freight) then
        raise exception '같은 남해운송 주문에 배분할 수 있는 남은 운임을 넘었어요.';
    end if;

    with weights as (
        select id, line_no, quantity, unit_cny * quantity as value_cny,
               sum(unit_cny * quantity) over () as total_value
        from public.stock_lots where purchase_id = p_id
    ), bases as (
        select id, line_no,
               case when total_value = 0 then quantity else value_cny end as goods_weight,
               case when p_basis = 'quantity' or total_value = 0 then quantity else value_cny end as freight_weight
        from weights
    ), running as (
        select *,
            sum(goods_weight) over (order by line_no rows unbounded preceding) as goods_to,
            sum(goods_weight) over () as goods_total,
            sum(freight_weight) over (order by line_no rows unbounded preceding) as freight_to,
            sum(freight_weight) over () as freight_total
        from bases
    )
    update public.stock_lots l set
        goods_won = round(purchase.goods_won * r.goods_to / r.goods_total)
                  - round(purchase.goods_won * (r.goods_to - r.goods_weight) / r.goods_total),
        purchase_fee_won = round(purchase.purchase_fee_won * r.goods_to / r.goods_total)
                         - round(purchase.purchase_fee_won * (r.goods_to - r.goods_weight) / r.goods_total),
        freight_won = round(p_freight * r.freight_to / r.freight_total)
                    - round(p_freight * (r.freight_to - r.freight_weight) / r.freight_total),
        other_won = round(p_other * r.freight_to / r.freight_total)
                  - round(p_other * (r.freight_to - r.freight_weight) / r.freight_total)
    from running r where r.id = l.id;

    update public.purchase_orders set second_paid_on = p_paid_on, freight_won = p_freight,
        other_won = p_other, freight_basis = p_basis, finalized_at = now() where id = p_id;
end;
$$;

create or replace function public.stock_opening(
    p_id uuid, p_sku text, p_location text, p_qty integer, p_unit bigint, p_kind text, p_memo text
) returns void language plpgsql security definer set search_path = '' as $$
begin
    perform public.stock_write_lock();
    if exists (select 1 from public.stock_movements where request_id = p_id) then return; end if;
    if p_location is null or p_location not in ('china','transit','domestic','growth')
        or p_kind is null or p_kind not in ('opening','count_in')
        or p_qty is null or p_qty <= 0 or p_unit is null or p_unit < 0
        or (p_kind = 'count_in' and nullif(btrim(p_memo), '') is null)
        then raise exception '위치·수량·원가를 확인해 주세요. 실사 조정에는 사유가 필요해요.'; end if;
    insert into public.stock_lots (id, sku, quantity, goods_won, purchase_fee_won, freight_won, other_won)
    values (p_id, p_sku, p_qty, p_unit * p_qty, 0, 0, 0);
    insert into public.stock_movements (request_id, lot_id, kind, to_location, quantity, memo)
    values (p_id, p_id, p_kind, p_location, p_qty, p_memo);
end;
$$;

create or replace function public.stock_move(
    p_id uuid, p_lot uuid, p_kind text, p_from text, p_to text, p_qty integer, p_memo text
) returns void language plpgsql security definer set search_path = '' as $$
begin
    perform public.stock_write_lock();
    if exists (select 1 from public.stock_movements where request_id = p_id) then return; end if;
    if p_qty is null or p_qty <= 0 or not exists (
        select 1 from public.stock_balances where lot_id = p_lot and location = p_from and quantity >= p_qty
    ) then raise exception '출발 위치에 해당 매입 건의 재고가 부족해요.'; end if;

    if (case p_kind
        when 'transfer' then (p_from, p_to) in (
            ('ordered','china'), ('china','transit'), ('transit','domestic'), ('transit','growth'),
            ('domestic','transit'), ('growth','transit')
        )
        when 'inspect_pass' then (p_from, p_to) in (('domestic_check','domestic'), ('growth_check','growth'))
        when 'inspect_fail' then (p_from, p_to) in (
            ('domestic_check','domestic_bad'), ('growth_check','growth_bad'),
            ('china','china_bad'), ('domestic','domestic_bad'), ('growth','growth_bad')
        )
        when 'count_out' then p_to is null and nullif(btrim(p_memo), '') is not null
        else false end) is not true
        then raise exception '이동 경로를 확인해 주세요. 실사 조정에는 사유가 필요해요.'; end if;

    insert into public.stock_movements (request_id, lot_id, kind, from_location, to_location, quantity, memo)
    values (p_id, p_lot, p_kind, p_from, p_to, p_qty, p_memo);
end;
$$;

create or replace function public.stock_record_sale(p_id uuid, p_sale_key text, p_lot uuid default null)
returns void language plpgsql security definer set search_path = '' as $$
declare sale record; candidate record; remaining integer; take_qty integer;
begin
    perform public.stock_write_lock();
    if exists (select 1 from public.stock_movements where request_id = p_id) then return; end if;
    select * into sale from public.stock_unallocated_sales where sale_key = p_sale_key;
    if not found then raise exception '이미 출고했거나 상품 옵션이 연결되지 않은 판매예요.'; end if;
    remaining := sale.quantity;

    for candidate in
        with eligible as (
            select id, landed_won::numeric / quantity as unit_cost
            from public.stock_lots
            where sku = sale.sku and landed_won is not null and (p_lot is null or id = p_lot)
        ), inbound as (
            select e.id, e.unit_cost, m.id as receipt_id, m.quantity,
                   sum(m.quantity) over (partition by e.id order by m.id rows unbounded preceding) as cumulative_in
            from eligible e join public.stock_movements m on m.lot_id = e.id and m.to_location = sale.channel
        ), outbound as (
            select e.id, sum(m.quantity) as total_out
            from eligible e join public.stock_movements m on m.lot_id = e.id and m.from_location = sale.channel
            group by e.id
        )
        select i.id, i.unit_cost, least(i.quantity, i.cumulative_in - coalesce(o.total_out, 0)) as available
        from inbound i left join outbound o using (id)
        where i.cumulative_in > coalesce(o.total_out, 0)
        order by i.receipt_id
    loop
        take_qty := least(remaining, candidate.available);
        insert into public.stock_movements
            (request_id, lot_id, kind, from_location, quantity, sale_key, sale_unit_cost)
        values (p_id, candidate.id, 'sale', sale.channel, take_qty, p_sale_key, candidate.unit_cost);
        remaining := remaining - take_qty;
        exit when remaining = 0;
    end loop;
    if remaining <> 0 then
        raise exception '해당 판매 위치에 원가가 확정된 재고가 부족해요.';
    end if;
end;
$$;

create or replace function public.stock_receive_return(p_id uuid, p_movement bigint, p_qty integer, p_memo text)
returns void language plpgsql security definer set search_path = '' as $$
declare original record;
begin
    perform public.stock_write_lock();
    if exists (select 1 from public.stock_movements where request_id = p_id) then return; end if;
    select * into original from public.stock_returnable_sales where id = p_movement;
    if not found or p_qty is null or p_qty <= 0 or original.quantity < p_qty
        then raise exception '이 출고 건에서 반품으로 받을 수 있는 수량을 확인해 주세요.'; end if;
    insert into public.stock_movements (request_id, lot_id, kind, to_location, quantity, sale_movement_id, memo)
    values (p_id, original.lot_id, 'return', original.from_location || '_check', p_qty, p_movement, p_memo);
end;
$$;

do $$
declare table_name text; signature text;
begin
    foreach table_name in array array['stock_products','stock_options','weekly_exchange_rates','purchase_orders','stock_lots','stock_movements']
    loop
        execute format('alter table public.%I enable row level security', table_name);
        execute format('revoke all on public.%I from anon, authenticated', table_name);
        execute format('grant select on public.%I to authenticated', table_name);
        execute format('drop policy if exists "signed-in read" on public.%I', table_name);
        execute format('create policy "signed-in read" on public.%I for select to authenticated using (true)', table_name);
    end loop;
    foreach signature in array array[
        'stock_save_product(text,text,integer)', 'stock_save_option(text,text,text,bigint,numeric,bigint)', 'stock_save_rate(date,numeric,text)',
        'stock_create_purchase(uuid,text,date,text,date,date,numeric,bigint,bigint,jsonb)',
        'stock_finalize_purchase(uuid,date,bigint,bigint,text)', 'stock_opening(uuid,text,text,integer,bigint,text,text)',
        'stock_move(uuid,uuid,text,text,text,integer,text)', 'stock_record_sale(uuid,text,uuid)',
        'stock_receive_return(uuid,bigint,integer,text)'
    ]
    loop
        execute format('revoke all on function public.%s from public, anon, authenticated', signature);
        execute format('grant execute on function public.%s to authenticated', signature);
    end loop;
end $$;
revoke all on function public.stock_write_lock() from public, anon, authenticated;
revoke all on public.stock_balances, public.stock_unallocated_sales, public.stock_returnable_sales,
    public.inventory_sale_costs from anon, authenticated;
grant select on public.stock_balances, public.stock_unallocated_sales, public.stock_returnable_sales,
    public.inventory_sale_costs to authenticated;
grant select on public.stock_movements, public.inventory_sale_costs to service_role;

commit;
