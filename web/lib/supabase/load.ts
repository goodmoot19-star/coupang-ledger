import { redirect } from "next/navigation";
import { buildSnapshot, monthsBack, type RawLedger, type RawSaleCost } from "@/lib/ledger-core";
import type { Snapshot } from "@/lib/data";
import { createClient } from "./server";
import { fetchAll, missingRelation, todayKst } from "./read";

type Client = Awaited<ReturnType<typeof createClient>>;

export async function loadSnapshotFromSupabase(): Promise<Snapshot> {
  const supabase: Client = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) redirect("/login");

  const today = todayKst();
  const months = monthsBack(today);
  const start = `${months[months.length - 1]}-01`;
  const startTs = `${start}T00:00:00+09:00`;

  const [orders, claims, sales, payouts, costs, expenses, runs, state, saleCosts] = await Promise.all([
    fetchAll((a, b) =>
      supabase.from("orders").select("order_id,vendor_item_id,product_name,source,ordered_at,quantity,order_amount")
        .gte("ordered_at", startTs).order("order_item_key").range(a, b),
    ),
    fetchAll((a, b) =>
      supabase.from("claims").select("receipt_id,order_id,vendor_item_id,claim_status,quantity").gte("created_at", startTs).range(a, b),
    ),
    fetchAll((a, b) =>
      supabase.from("sales").select("sale_key,vendor_item_id,product_name,recognition_date,quantity,settlement_amount")
        .gte("recognition_date", start).order("sale_key").range(a, b),
    ),
    fetchAll((a, b) =>
      supabase.from("payouts").select("settlement_date,status,recognition_from,recognition_to,final_amount").gte("settlement_date", start).range(a, b),
    ),
    fetchAll((a, b) => supabase.from("product_costs").select("vendor_item_id,unit_cost,effective_from").range(a, b)),
    fetchAll((a, b) => supabase.from("expenses").select("expense_date,amount").gte("expense_date", start).range(a, b)),
    supabase.from("sync_runs").select("started_at,finished_at,status,mode,error,counts_json").order("started_at", { ascending: false }).limit(30),
    supabase.from("app_state").select("key,value"),
    fetchAll<RawSaleCost>((a, b) =>
      supabase.from("inventory_sale_costs").select("sale_key,quantity,cost_amount").gte("recognition_date", start).order("sale_key").range(a, b),
    ).catch((error: unknown) => {
      if (missingRelation(error)) return [];
      throw error;
    }),
  ]);

  const stateMap = new Map((state.data ?? []).map((r) => [r.key as string, r.value as string]));
  const raw = { orders, claims, sales, payouts, product_costs: costs, inventory_sale_costs: saleCosts,
    expenses, sync_runs: runs.data ?? [] } as RawLedger;
  const mode = (stateMap.get("mode") as "mock" | "live" | undefined) ?? (raw.sync_runs[0]?.mode as "mock" | "live") ?? "mock";
  return buildSnapshot(raw, { today, mode, keyExpiresOn: stateMap.get("key_expires_on") || null }) as Snapshot;
}
