import { createClient } from "@supabase/supabase-js";
import { useEffect, useState } from "react";

// Accept the URL with or without a trailing /rest/v1/ (as copied from the Supabase dashboard).
const url = String(import.meta.env.VITE_SUPABASE_URL ?? "").replace(/\/rest\/v1\/?$/, "").replace(/\/$/, "");
const key = String(import.meta.env.VITE_SUPABASE_ANON_KEY ?? "");

export const configured = Boolean(url && key);
export const supabase = configured ? createClient(url, key, { auth: { persistSession: false } }) : null;

type Result<T> = { data: T[]; loading: boolean; error: string | null };

/** Read a view or table with the public, read-only key. */
export function useRows<T>(table: string, select = "*", order?: { column: string; ascending?: boolean }): Result<T> {
  const [state, setState] = useState<Result<T>>({ data: [], loading: true, error: null });
  useEffect(() => {
    if (!supabase) {
      setState({ data: [], loading: false, error: "Supabase URL and key are not configured." });
      return;
    }
    let q = supabase.from(table).select(select);
    if (order) q = q.order(order.column, { ascending: order.ascending ?? true });
    q.limit(1000).then(({ data, error }) =>
      setState({ data: (data ?? []) as T[], loading: false, error: error ? error.message : null }),
    );
  }, [table, select, order?.column, order?.ascending]);
  return state;
}

export async function countRows(table: string): Promise<number | null> {
  if (!supabase) return null;
  const { count } = await supabase.from(table).select("id", { count: "exact", head: true });
  return count;
}
