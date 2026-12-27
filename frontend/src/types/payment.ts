// Mirrors backend/openapi.yaml's PaymentPublic/PaymentRecordedData
// schemas exactly (Payment.to_public_dict, the POST .../payments
// response shape).
import type { InvoicePublic } from "@/types/invoice";

export interface PaymentPublic {
  id: string;
  invoice_id: string;
  amount: string;
  payment_date: string;
  method: string;
  reference: string | null;
  notes: string | null;
  idempotency_key: string;
  recorded_by: string;
  created_at: string;
  /** F-03: set when the payment was voided; it then counts toward nothing. */
  voided_at: string | null;
  voided_by: string | null;
  void_reason: string | null;
}

/** A payment plus its invoice's currency, as listed in financial
 * summaries across invoices (F-01). */
export interface PaymentWithCurrency extends PaymentPublic {
  currency: string;
}

export interface PaymentRecordedData {
  payment: PaymentPublic;
  invoice: InvoicePublic;
  amount_paid: string;
  balance_due: string;
}
