"use client";

import { useActionState, useRef, type ReactNode } from "react";
import { applyStock } from "@/app/stock-actions";
import type { FormState } from "@/app/actions";

export default function StockForm({
  operation, submit = "저장", children,
}: { operation: string; submit?: string; children: ReactNode }) {
  const requestId = useRef<string | null>(null);
  const [state, action, pending] = useActionState<FormState, FormData>(async (_previous, form) => {
    try {
      requestId.current ??= crypto.randomUUID();
      form.set("request_id", requestId.current);
      const result = await applyStock(form);
      requestId.current = null;
      return result;
    } catch {
      return { ok: false, message: "응답을 받지 못했어요. 같은 내용으로 다시 눌러 주세요." };
    }
  }, null);
  return (
    <form action={action} className="stock-form">
      <input type="hidden" name="operation" value={operation} />
      {children}
      <div className="stock-submit">
        <button type="submit" disabled={pending}>{pending ? "저장 중…" : submit}</button>
        {state && <p role="status" className={state.ok ? "form-ok" : "form-error"}>{state.message}</p>}
      </div>
    </form>
  );
}

export function StockField({ label, children }: { label: string; children: ReactNode }) {
  return <label className="stock-field"><span>{label}</span>{children}</label>;
}
