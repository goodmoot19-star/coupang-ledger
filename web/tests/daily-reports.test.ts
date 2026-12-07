import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { PGlite } from "@electric-sql/pglite";
import { delimitedReport, parseDailyReport, validReport, type RawDailyReport } from "../lib/daily-reports.ts";
import { dailySales, salesMonthDays, salesPeriod } from "../lib/daily-sales.ts";
import { dailyOrderPreviews } from "../lib/ledger-core.ts";

test("Wing 상품별 파일에서 옵션별 매출(원)과 판매량을 해당 날짜에 넣는다", () => {
  const csv = '\uFEFF옵션 ID,옵션명,판매량,매출(원),총 매출(원)\r\n77,충전형,2,"56,000",58000\r\n78,건전지형,1,22000,22000\r\n합계,,3,78000,80000\r\n';
  const rows = delimitedReport(csv);
  assert.throws(() => parseDailyReport(rows, "wing_products", ""), /기간을 하루로/);
  const [report] = parseDailyReport(rows, "wing_products", "2026-01-02");
  assert.equal(report.amount, 78000);
  assert.equal(report.quantity, 3);
  assert.deepEqual(report.sales_items?.map((item) => item.vendorItemId), ["77", "78"]);
  assert.equal(validReport(report, "2026-01-02"), true);
  assert.equal(validReport(report, "2026-01-01"), false);
  assert.throws(() => parseDailyReport([["날짜", "판매량", "매출(원)"]], "wing_products", ""), /상품별 판매/);
});

test("광고비는 매출성장 화면의 집행 광고비를 그대로 사용한다", () => {
  const rows = parseDailyReport([
    ["날짜", "집행 광고비 (원)", "광고 전환 매출"],
    ["2026.11.02", 61875, 117700],
  ], "ads_growth", "");
  assert.deepEqual(rows, [
    { report_date: "2026-11-02", source: "ads_growth", amount: 61875, quantity: null },
  ]);
  assert.throws(() => parseDailyReport([
    ["날짜", "캠페인 ID", "광고비"], [20261102, 1, 61885],
  ], "ads_growth", ""), /매출성장 화면/);
});

test("광고센터 차트 CSV에 연도가 없으면 조회 시작일에서 이어 붙인다", () => {
  const chart = [["Category", "집행 광고비 (원)"], ["12/31(목)", "2100"], ["1/1(금)", "900"]];
  assert.throws(() => parseDailyReport(chart, "ads_growth", ""), /조회 시작일/);
  assert.deepEqual(parseDailyReport(chart, "ads_growth", "2026-12-31").map((r) => r.report_date),
    ["2026-12-31", "2027-01-01"]);
  assert.throws(() => parseDailyReport([chart[0], ["2026-02-30", 900]], "ads_growth", ""), /날짜나 금액/);
});

test("엑셀에 입력된 월 광고비 합계는 소수 첫째 자리까지 저장한다", () => {
  const [row] = parseDailyReport([
    [null, "2026년"],
    [null, "월", "매출", "마진", "광고비"],
    [null, "3월", 2449030, 521625, 540762.2],
    [null, "12월", null, null, null],
    [null, "합계", 2449030, 521625, 540762.2],
  ], "ads_archive_month", "");
  assert.deepEqual(row, { report_date: "2026-03-01", source: "ads_archive_month", amount: 540762.2, quantity: null });
  assert.equal(validReport(row, "2026-12-01"), true);
  assert.equal(validReport({ ...row, report_date: "2026-03-02" }, "2026-12-01"), false);
});

test("판매·광고 장부는 자료가 있는 날짜끼리 차감하고 광고비 0원을 구분한다", () => {
  const days = [
    { date: "2026-11-01", wingSales: 100_000, advertisingSpend: 0 },
    { date: "2026-11-02", wingSales: 50_000, advertisingSpend: null },
    { date: "2026-11-03", wingSales: null, advertisingSpend: 20_000 },
    { date: "2026-11-04", wingSales: 0, advertisingSpend: 1_000 },
    { date: "2026-11-05", wingSales: 80_000, advertisingSpend: 10_000 },
  ];
  assert.equal(dailySales(days[0]).afterAdvertising, 100_000);
  assert.equal(dailySales(days[1]).afterAdvertising, null);
  assert.equal(dailySales(days[3]).afterAdvertising, -1_000);
  assert.deepEqual(salesPeriod(days, "2026-11-04"), {
    revenue: { amount: 150_000, partial: true, tentative: false },
    advertising: { amount: 21_000, partial: true, tentative: false },
    afterAdvertising: { amount: 99_000, partial: true, tentative: false },
  });
});

test("같은 날짜의 판매 파일을 다시 저장하면 광고비를 보존하면서 옵션 내역을 교체한다", async (t) => {
  const db = new PGlite();
  t.after(() => db.close());
  await db.exec(`create role authenticated; create schema auth; grant usage on schema auth to authenticated;
    create function auth.uid() returns uuid language sql as
      $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;`);
  const bootstrap = readFileSync(new URL("../../supabase/daily_reports.sql", import.meta.url), "utf8")
    .replace("    saved_at timestamptz not null default 'epoch',\n", "")
    .replace("source in ('wing_products', 'wing_seller', 'wing_growth')", "source = 'wing_products'");
  await db.exec(bootstrap);
  await db.exec("set role authenticated;");
  const actor = "12345678-1234-1234-1234-123456789abc";
  const signIn = (user: string) => db.query("select set_config('request.jwt.claim.sub', $1, false)", [user]);
  await signIn(actor);

  const date = "2026-11-02";
  const columns = ["옵션 ID", "상품명", "옵션명", "매출(원)", "판매량"];
  const [original] = parseDailyReport([columns, ["101", "컵", "파랑", 3000, 1], ["102", "컵", "빨강", 4500, 1]], "wing_products", date);
  const [updated] = parseDailyReport([columns, ["101", "컵", "파랑", 6000, 2]], "wing_products", date);
  const [ads] = parseDailyReport([["날짜", "집행 광고비 (원)"], [date, 800]], "ads_growth", "");
  const save = (row: RawDailyReport) => {
    assert.ok(validReport(row, date));
    return db.query(`insert into daily_reports (report_date, source, amount, quantity, sales_items)
      values ($1, $2, $3, $4, $5)
      on conflict (owner_id, report_date, source) do update set amount = excluded.amount,
        quantity = excluded.quantity, sales_items = excluded.sales_items`,
    [row.report_date, row.source, row.amount, row.quantity, row.sales_items ? JSON.stringify(row.sales_items) : null]);
  };
  await save(original);
  await db.exec("reset role");
  await db.exec(readFileSync(new URL("../../supabase/daily_reports_order_sources.sql", import.meta.url), "utf8"));
  await db.exec("set role authenticated");
  for (const row of [ads, original, updated, updated]) await save(row);
  const { rows } = await db.query<RawDailyReport>(`select report_date::text, source, amount, quantity, sales_items from daily_reports`);
  assert.equal(rows.length, 2);
  await signIn("12345678-1234-1234-1234-123456789abd");
  assert.equal((await db.query("select * from daily_reports")).rows.length, 0);
  const day = salesMonthDays("2026-11", rows).find((candidate) => candidate.date === date)!;
  assert.deepEqual(day.wingItems, [{ vendorItemId: "101", productName: "컵", name: "파랑", amount: 6000, quantity: 2 }]);
  const { revenue, advertising, afterAdvertising } = dailySales(day);
  assert.deepEqual({ revenue, advertising, afterAdvertising }, { revenue: 6000, advertising: 800, afterAdvertising: 5200 });
  await signIn(actor);
  const [scoped] = parseDailyReport([columns, ["200", "다른 컵", "흰색", 2000, 1]], "wing_growth", date);
  await save(scoped);
  await save(scoped);
  assert.equal((await db.query("select * from daily_reports where source = 'wing_growth'")).rows.length, 1);
});

test("판매방식별 Wing 자료가 해당 채널의 주문만 교체하고 늦은 로켓그로스 주문을 반영한다", () => {
  const date = "2026-12-08";
  const ordered_at = "2026-12-07T15:03:00Z";
  const sellerOrder = { order_id: "1", vendor_item_id: "77", product_name: "컵", source: "api", ordered_at, quantity: 2, order_amount: 6000 };
  const growthOrder = { ...sellerOrder, order_id: "2", source: "rocket_growth_api", quantity: 1, order_amount: 4900 };
  const headers = ["옵션 ID", "상품명", "옵션명", "매출(원)", "판매량", "판매방식"];
  const rowA = ["77", "컵", "파랑", 3500, 1, "판매자배송"];
  const rowB = ["77", "컵", "파랑", 4300, 1, "로켓그로스"];
  const [seller] = parseDailyReport([headers, rowA], "wing_seller", date);
  const [full] = parseDailyReport([headers, rowA, rowB], "wing_products", date);
  assert.equal(validReport(full, date), true);
  assert.throws(() => parseDailyReport([headers, rowB], "wing_seller", date), /판매방식/);
  const day = { date, wingSales: null, advertisingSpend: 1000, wingByChannel: { seller } };
  const first = dailySales(day, dailyOrderPreviews([sellerOrder])[date]);
  assert.deepEqual(first.waiting, ["growth"]);
  assert.equal(first.revenue, 3500);
  const orders = dailyOrderPreviews([sellerOrder, growthOrder]);
  const late = dailySales(day, orders[date]);
  assert.equal(late.revenue, 8400);
  assert.equal(late.afterAdvertising, 7400);
  assert.equal(late.quantity, 2);
  assert.equal(late.tentative, true);
  assert.deepEqual(late.items.map(({ origin, channel }) => [origin, channel]), [["wing", "seller"], ["order", "growth"]]);

  const confirmedDay = { ...day, wingSales: full.amount, wingQuantity: full.quantity, wingItems: full.sales_items!,
    wingSource: "wing_products" as const, wingSavedAt: "2026-12-08T02:00:00Z" };
  const confirmed = dailySales(confirmedDay, orders[date]);
  assert.equal(confirmed.revenue, 7800);
  assert.equal(confirmed.tentative, false);
  const corrected = { ...seller, amount: 3900, sales_items: [{ ...seller.sales_items![0], amount: 3900 }], saved_at: "2026-12-08T02:01:00Z" };
  assert.equal(dailySales({ ...confirmedDay, wingByChannel: { seller: corrected } }, orders[date]).revenue, 8200);
  assert.equal(dailySales({ ...confirmedDay, wingItems: undefined, wingByChannel: { seller: corrected } }, orders[date]).needsNewFullReport, true);
});
