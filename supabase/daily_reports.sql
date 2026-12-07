begin;

create table public.daily_reports (
    owner_id uuid not null default auth.uid(),
    report_date date not null,
    source text not null,
    amount numeric(17,1) not null,
    quantity integer,
    sales_items jsonb,
    saved_at timestamptz not null default 'epoch',
    primary key (owner_id, report_date, source),
    constraint daily_reports_source_check check (
        (source in ('wing_products', 'wing_seller', 'wing_growth') and quantity is not null and sales_items is not null
            and jsonb_typeof(sales_items) = 'array' and amount = trunc(amount))
        or (source = 'wing_summary' and quantity is not null and sales_items is null and amount = trunc(amount))
        or (source in ('ads_growth', 'ads_archive') and quantity is null and sales_items is null
            and amount >= 0 and amount = trunc(amount))
        or (source = 'ads_archive_month' and extract(day from report_date) = 1 and quantity is null
            and sales_items is null and amount >= 0)
    )
);

alter table public.daily_reports enable row level security;
grant select, insert, update on public.daily_reports to authenticated;
create policy "owners can read daily reports" on public.daily_reports
    for select to authenticated using ((select auth.uid()) = owner_id);
create policy "owners can add daily reports" on public.daily_reports
    for insert to authenticated with check ((select auth.uid()) = owner_id);
create policy "owners can edit daily reports" on public.daily_reports
    for update to authenticated using ((select auth.uid()) = owner_id) with check ((select auth.uid()) = owner_id);

commit;
