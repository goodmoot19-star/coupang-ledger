begin;

alter table public.daily_reports add column if not exists saved_at timestamptz not null default 'epoch';
alter table public.daily_reports drop constraint if exists daily_reports_source_check;
alter table public.daily_reports add constraint daily_reports_source_check check (
    (source in ('wing_products', 'wing_seller', 'wing_growth') and quantity is not null and sales_items is not null
        and jsonb_typeof(sales_items) = 'array' and amount = trunc(amount))
    or (source = 'wing_summary' and quantity is not null and sales_items is null and amount = trunc(amount))
    or (source in ('ads_growth', 'ads_archive') and quantity is null and sales_items is null
        and amount >= 0 and amount = trunc(amount))
    or (source = 'ads_archive_month' and extract(day from report_date) = 1 and quantity is null
        and sales_items is null and amount >= 0)
);

commit;
