/** Shapes returned by the sync API. Keep in step with repo/app/main.py (openapi.json is the reference). */

export type VerticalSlug = "retail-stock" | "field-jobs" | "class-bookings";

export interface StockItem {
  sku: string;
  title: string;
  qty: number;
  price_pence: number;
}

export interface FieldJob {
  title: string;
  site: string;
  status: "open" | "in_progress" | "done";
  engineer: string | null;
}

export interface ClassBooking {
  class_name: string;
  starts_at: string;
  seats_total: number;
  seats_booked: number;
  status: "scheduled" | "full" | "cancelled";
}

export interface VerticalData {
  "retail-stock": StockItem;
  "field-jobs": FieldJob;
  "class-bookings": ClassBooking;
}

export interface RecordEnvelope<T = unknown> {
  id: string;
  version: number;
  data: T;
}

export interface PageEnvelope<T = unknown> {
  items: RecordEnvelope<T>[];
  next_cursor: string | null;
}

export interface ConflictBody {
  error: "conflict";
  server: RecordEnvelope | null;
}

export interface WriteBody<T = unknown> {
  base_version: number | null;
  data: T;
}
