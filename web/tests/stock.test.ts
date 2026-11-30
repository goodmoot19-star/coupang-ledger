import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { test } from "node:test";
import { PGlite } from "@electric-sql/pglite";
import { buildSnapshot, type RawLedger } from "../lib/ledger-core.ts";
import { currentStockCost, marginAtCost, stockSummary, type Balance, type Lot } from "../lib/stock.ts";

const ACTOR = "12345678-1234-1234-1234-123456789abc";
const DATE = "2026-01-05";
const SKU = "BLENDER";

test("매입 환율·운임부터 입고·판매·반품 및 정산원가까지", async (t) => {
  const db = new PGlite();
  t.after(() => db.close());
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users (id uuid);
    create function auth.uid() returns uuid language sql as
      $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
  `);
  for (const file of ["schema", "inventory", "inventory"]) {
    await db.exec(readFileSync(new URL(`../../supabase/${file}.sql`, import.meta.url), "utf8"));
  }

  const rpc = (name: string, ...args: (string | number | null)[]) =>
    db.query(`select public.stock_${name}(${args.map((_, i) => "$" + (i + 1)).join(",")})`, args);
  const signedIn = async () => {
    await db.exec(`set role authenticated; set request.jwt.claim.sub = '${ACTOR}'`);
  };
  const lotRows = async () => (await db.query<Lot>("select * from stock_lots order by purchase_id, line_no")).rows;
  const balances = async () => (await db.query<Balance>("select lot_id, location, quantity from stock_balances")).rows;
  const count = async (lot: string, at: string) =>
    Number((await db.query<{ quantity: number }>("select quantity from stock_balances where lot_id=$1 and location=$2", [lot, at])).rows[0]?.quantity ?? 0);
  const move = (lot: string, from: string, to: string | null, qty: number, kind = "transfer", id = randomUUID(), note: string | null = null) =>
    rpc("move", id, lot, kind, from, to, qty, note);
  const addSale = async (key: string, order: string, option: string, qty: number, settle: number, type = "SALE", source = "api") => {
    await db.exec("reset role");
    await db.query(`insert into sales (sale_key,order_id,sale_type,vendor_item_id,product_name,recognition_date,quantity,
                     sale_amount,seller_discount,service_fee,settlement_amount,source)
                     values ($1,$2,$3,$4,'상품',$5,$6,$7,0,0,$7,$8)`, [key, order, type, option, DATE, qty, settle, source]);
    await signedIn();
  };

  await t.test("로그인만 RPC 호출, 직접 재고 변경과 비회원 조회는 거절", async () => {
    await db.exec("set role anon");
    await assert.rejects(rpc("save_product", SKU, "거품기", 9), /permission denied/);
    await assert.rejects(db.query("select * from stock_balances"), /permission denied/);
    await db.exec("reset role; set role authenticated");
    await assert.rejects(rpc("save_product", SKU, "거품기", 9), /로그인/);
    await signedIn();
    await assert.rejects(db.query("insert into stock_products values ('UNSAFE','test',0)"), /permission denied/);
    await rpc("save_product", SKU, "거품기", 9);
    await rpc("save_product", "FILTER", "필터", 0);
    await rpc("save_option", "88001", SKU, "domestic", 10000, 10, 250);
    await rpc("save_option", "88002", SKU, "growth", 11000, 12, 0);
  });

  let firstLot: string;
  let secondLot: string;
  await t.test("공동 운임 합계 보존과 같은 상품 두 환율의 원가 고정", async () => {
    const firstPurchase = randomUUID(), secondPurchase = randomUUID();
    const firstLines = JSON.stringify([{ sku: SKU, quantity: 10, unit_cny: "10" }, { sku: "FILTER", quantity: 5, unit_cny: "20" }]);
    const create = (id: string, rate: string, goods: number, fee: number, lines: string) =>
      rpc("create_purchase", id, "공급처", DATE, null, "2026-01-03", "2026-01-04", rate, goods, fee, lines);
    await rpc("save_rate", "2026-01-04", "210.42", "남해운송 시험용");
    await assert.rejects(rpc("save_rate", "2026-01-06", "220", "겹치는 기간"), /겹쳐요/);
    await create(firstPurchase, "200", 40000, 1000, firstLines);
    await create(firstPurchase, "200", 40000, 1000, firstLines);
    const initial = await lotRows();
    assert.equal(initial.length, 2);
    assert.equal(initial.every((lot) => lot.landed_won === null), true);
    firstLot = initial.find((l) => l.sku === SKU)!.id;
    assert.equal(await count(firstLot, "ordered"), 10);
    await rpc("finalize_purchase", firstPurchase, DATE, 1001, 101, "quantity");
    await rpc("finalize_purchase", firstPurchase, DATE, 1001, 101, "quantity");
    await assert.rejects(rpc("finalize_purchase", firstPurchase, DATE, 1002, 101, "quantity"), /이미 원가/);
    await create(secondPurchase, "230", 18400, 0, JSON.stringify([{ sku: SKU, quantity: 8, unit_cny: "10" }]));
    await rpc("finalize_purchase", secondPurchase, DATE, 1600, 0, "value");
    const fixed = await lotRows();
    const first = fixed.filter((l) => l.purchase_id === firstPurchase);
    assert.deepEqual(first.map((l) => Number(l.freight_won)), [667, 334]);
    assert.equal(first.reduce((sum, l) => sum + Number(l.landed_won), 0), 42102);
    assert.equal(Number(first[0].landed_won) / first[0].quantity, 2123.4);
    const second = fixed.find((l) => l.purchase_id === secondPurchase)!;
    secondLot = second.id;
    assert.equal(Number(second.landed_won) / second.quantity, 2500);
    const nextRate = 225.42;
    await rpc("save_rate", "2026-01-04", String(nextRate), "주간 환율 변경");
    assert.deepEqual(await lotRows(), fixed);
    assert.ok(marginAtCost(10000, 10, 250, 10 * nextRate)!.margin < marginAtCost(10000, 10, 250, 10 * 210.42)!.margin);
  });

  await t.test("남해운송 운임이 같은 배송에 두 번 합산되지 않음", async () => {
    await db.exec("reset role; insert into namhae_orders values ('TEST-NH','입고완료',1000,'Y',now())");
    await signedIn();
    const first = randomUUID(), second = randomUUID();
    for (const id of [first, second]) {
      await rpc("create_purchase", id, "합배송", DATE, "TEST-NH", null, DATE, "230", 100, 0,
        JSON.stringify([{ sku: "FILTER", quantity: 1, unit_cny: "2" }]));
    }
    await rpc("finalize_purchase", first, DATE, 600, 0, "quantity");
    await assert.rejects(rpc("finalize_purchase", second, DATE, 600, 0, "quantity"), /남은 운임/);
    await rpc("finalize_purchase", second, DATE, 400, 0, "quantity");
  });

  await t.test("이동은 중복·초과 차감 없이 판매지별로 분리", async () => {
    const once = randomUUID();
    await move(firstLot, "ordered", "china", 10, "transfer", once);
    await move(firstLot, "ordered", "china", 10, "transfer", once);
    assert.equal(await count(firstLot, "china"), 10);
    await assert.rejects(move(firstLot, "china", "transit", 11), /부족/);
    await assert.rejects(move(firstLot, "china", "growth", 1), /이동 경로/);
    await move(firstLot, "china", "transit", 10);
    await move(firstLot, "transit", "domestic", 6);
    await move(firstLot, "transit", "growth", 4);
    assert.equal(await count(firstLot, "transit"), 0);
    assert.equal(await count(firstLot, "domestic"), 6);
    assert.equal(await count(firstLot, "growth"), 4);
    await move(secondLot, "ordered", "china", 8);
    await move(secondLot, "china", "transit", 8);
    await move(secondLot, "transit", "domestic", 8);
    const lots = new Map((await lotRows()).map((l) => [l.id, l]));
    const filtered = (await balances()).filter((b) => lots.get(b.lot_id)?.sku === SKU);
    const totals = stockSummary(filtered, lots);
    assert.deepEqual([totals.onHand, totals.incoming, totals.available], [18, 0, 18]);
    assert.deepEqual(currentStockCost(filtered, lots, "domestic"), {
      unit: (6 * 2123.4 + 8 * 2500) / 14, known: 14, missing: 0,
    });
  });

  await t.test("선입고와 수동 지정, 재고 부족 롤백, 반품 검수와 실사", async () => {
    await addSale("demo", "mock", "88001", 1, 1000, "SALE", "mock");
    assert.equal((await db.query("select * from stock_unallocated_sales where sale_key='demo'")).rows.length, 0);
    await addSale("too-large", "X", "88002", 5, 10000);
    await assert.rejects(rpc("record_sale", randomUUID(), "too-large", null), /부족/);
    assert.equal(await count(firstLot, "growth"), 4);
    await addSale("sale-a", "ORDER-A", "88001", 7, 28000);
    const saleAction = randomUUID();
    await rpc("record_sale", saleAction, "sale-a", null);
    await rpc("record_sale", saleAction, "sale-a", null);
    await assert.rejects(rpc("record_sale", randomUUID(), "sale-a", null), /이미 출고/);
    const a = (await db.query<{ id: number; lot_id: string; quantity: number }>(
      "select id, lot_id, quantity from stock_movements where sale_key='sale-a' order by id"
    )).rows;
    assert.deepEqual(a.map((r) => [r.lot_id, r.quantity]), [[firstLot, 6], [secondLot, 1]]);
    await addSale("sale-growth", "ORDER-G", "88002", 2, 8000);
    await assert.rejects(rpc("record_sale", randomUUID(), "sale-growth", secondLot), /부족/);
    await rpc("record_sale", randomUUID(), "sale-growth", firstLot);
    assert.equal(await count(firstLot, "growth"), 2);

    await rpc("receive_return", randomUUID(), String(a[0].id), 2, null);
    assert.equal(await count(firstLot, "domestic_check"), 2);
    assert.equal(await count(firstLot, "domestic"), 0);
    await assert.rejects(rpc("receive_return", randomUUID(), String(a[0].id), 5, null), /수량/);
    await move(firstLot, "domestic_check", "domestic", 1, "inspect_pass");
    await move(firstLot, "domestic_check", "domestic_bad", 1, "inspect_fail");
    assert.equal(await count(firstLot, "domestic"), 1);
    assert.equal(await count(firstLot, "domestic_bad"), 1);
    await addSale("fifo-return", "ORDER-B", "88001", 1, 4000);
    await rpc("record_sale", randomUUID(), "fifo-return", null);
    assert.equal(await count(firstLot, "domestic"), 1, "반품 재입고보다 기존 선입고분을 먼저 출고");
    assert.equal(await count(secondLot, "domestic"), 6);
    await assert.rejects(move(secondLot, "domestic", null, 1, "count_out"), /사유/);
    await move(secondLot, "domestic", null, 1, "count_out", randomUUID(), "실사");
    const opening = randomUUID();
    await rpc("opening", opening, SKU, "growth", 1, 3000, "count_in", "실사 증가");
    assert.equal(await count(opening, "growth"), 1);
  });

  await t.test("실제 출고원가와 환불원가가 기존 장부로 전달", async () => {
    await addSale("refund-a", "ORDER-A", "88001", -1, -4000, "REFUND");
    const costs = (await db.query<{ sale_key: string; quantity: number; cost_amount: number }>(
      "select sale_key, quantity, cost_amount from inventory_sale_costs order by sale_key"
    )).rows;
    assert.deepEqual(costs.map((r) => [r.sale_key, r.quantity, Number(r.cost_amount)]),
      [["fifo-return", 1, 2500], ["refund-a", -1, -2177], ["sale-a", 7, 15240], ["sale-growth", 2, 4247]]);
    const sales = (await db.query<RawLedger["sales"][number]>(
      "select sale_key, vendor_item_id, product_name, recognition_date::text, quantity, settlement_amount "
      + "from sales where sale_key in ('sale-a','refund-a','sale-growth')"
    )).rows;
    const snapshot = buildSnapshot({ orders: [], claims: [], payouts: [], product_costs: [], expenses: [], sync_runs: [],
      sales, inventory_sale_costs: costs }, { today: DATE, mode: "live", keyExpiresOn: null });
    assert.equal((snapshot.summaries["2026-01"] as { profit: number }).profit, 14690);
  });
});
