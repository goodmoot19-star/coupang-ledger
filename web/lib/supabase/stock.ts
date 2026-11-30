import { fetchAll, missingRelation } from "./read";
import { signedInClient } from "./server";
import type { Balance, Lot, PendingSale, Purchase, ReturnableSale, StockMovement, StockOption, StockProduct, WeekRate } from "../stock";

type Client = Awaited<ReturnType<typeof signedInClient>>;
type NamhaeOrder = { order_no: string; shipping_amount: number | null; shipping_payment_status: string | null };

export async function loadStock() {
  const db = await signedInClient();
  try {
    const [products, options, lots, balances] = await Promise.all([
      fetchAll<StockProduct>((a, b) => db.from("stock_products").select("*").order("sku").range(a, b)),
      fetchAll<StockOption>((a, b) => db.from("stock_options").select("*").order("vendor_item_id").range(a, b)),
      fetchAll<Lot>((a, b) => db.from("stock_lots").select("*").order("id").range(a, b)),
      fetchAll<Balance>((a, b) => db.from("stock_balances").select("lot_id,location,quantity").order("lot_id").order("location").range(a, b)),
    ]);
    return { db, products, options, lots, balances };
  } catch (error) {
    if (missingRelation(error)) return null;
    throw error;
  }
}

export async function loadPurchases(db: Client) {
  const [purchases, rates, namhae] = await Promise.all([
    fetchAll<Purchase>((a, b) => db.from("purchase_orders").select("*").order("purchased_on", { ascending: false }).order("id").range(a, b)),
    fetchAll<WeekRate>((a, b) => db.from("weekly_exchange_rates").select("*").order("valid_from", { ascending: false }).range(a, b)),
    fetchAll<NamhaeOrder>((a, b) => db.from("namhae_orders").select("order_no,shipping_amount,shipping_payment_status").order("order_no", { ascending: false }).range(a, b)),
  ]);
  return { purchases, rates, namhae };
}

export async function loadStockActivity(db: Client, sku: string, lots: Lot[]) {
  const [sales, returns, history] = await Promise.all([
    fetchAll<PendingSale>((a, b) =>
      db.from("stock_unallocated_sales").select("*").eq("sku", sku).order("recognition_date", { ascending: false }).order("sale_key").range(a, b)),
    fetchAll<ReturnableSale>((a, b) =>
      db.from("stock_returnable_sales").select("*").eq("sku", sku).order("id", { ascending: false }).range(a, b)),
    lots.length ? db.from("stock_movements").select("id,lot_id,kind,from_location,to_location,quantity,sale_key,memo,created_at,stock_lots!inner(sku)")
      .eq("stock_lots.sku", sku).order("id", { ascending: false }).limit(40) : { data: [], error: null },
  ]);
  if (history.error) throw history.error;
  return { sales, returns, movements: (history.data ?? []) as StockMovement[] };
}
