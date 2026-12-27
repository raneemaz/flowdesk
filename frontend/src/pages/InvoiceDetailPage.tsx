import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "@/api/client";
import { getCustomer } from "@/api/customers";
import { cancelInvoice, getInvoice, invoicePdfUrl, issueInvoice, listInvoiceLineItems } from "@/api/invoices";
import { listPayments, recordPayment, voidPayment } from "@/api/payments";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/contexts/AuthContext";
import { useOrganization } from "@/contexts/OrganizationContext";
import { formatMoney, sumMoney } from "@/features/invoices/calculations";
import { STATUS_LABELS } from "@/features/invoices/constants";
import {
  canCancelInvoice,
  canEditInvoice,
  canIssueInvoice,
  canManageInvoices,
  canRecordPayment,
  canVoidPayments,
} from "@/features/invoices/permissions";
import { createPaymentSchema, type CreatePaymentFormValues } from "@/features/invoices/schemas";
import { VoidPaymentDialog } from "@/features/invoices/VoidPaymentDialog";
import type { PaymentPublic } from "@/types/payment";
import { todayInTimezone } from "@/lib/dates";

function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export function InvoiceDetailPage() {
  const { invoiceId } = useParams<{ invoiceId: string }>();
  const { csrfToken } = useAuth();
  const { activeMembership } = useOrganization();
  const organizationId = activeMembership?.organization.id ?? "";
  const canManage = activeMembership ? canManageInvoices(activeMembership.role) : false;
  const queryClient = useQueryClient();

  const [actionError, setActionError] = useState<string | null>(null);
  const [paymentError, setPaymentError] = useState<string | null>(null);
  // F-03: the payment whose void dialog is open, if any.
  const [voidTarget, setVoidTarget] = useState<PaymentPublic | null>(null);
  // Generated once per "payment attempt": reused across a retry of the
  // same submission (so a network hiccup doesn't accidentally create a
  // second payment - the whole point of FD-043's idempotency_key), and
  // only ever replaced after a submission actually succeeds.
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);

  const invoiceQueryKey = ["invoice", organizationId, invoiceId];
  const { data: invoice, isPending, isError, error } = useQuery({
    queryKey: invoiceQueryKey,
    queryFn: () => getInvoice(organizationId, invoiceId!),
    enabled: Boolean(organizationId && invoiceId),
  });

  const { data: customer } = useQuery({
    queryKey: ["customer-for-invoice", organizationId, invoice?.customer_id],
    queryFn: () => getCustomer(organizationId, invoice!.customer_id),
    enabled: Boolean(organizationId && invoice),
  });

  const lineItemsQueryKey = ["invoice-line-items", organizationId, invoiceId];
  const { data: lineItems } = useQuery({
    queryKey: lineItemsQueryKey,
    queryFn: () => listInvoiceLineItems(organizationId, invoiceId!),
    enabled: Boolean(organizationId && invoiceId),
  });

  const paymentsQueryKey = ["payments", organizationId, invoiceId];
  const { data: paymentsData } = useQuery({
    queryKey: paymentsQueryKey,
    queryFn: () => listPayments(organizationId, invoiceId!),
    enabled: Boolean(organizationId && invoiceId && invoice),
  });
  const payments = paymentsData?.payments ?? [];
  // Computed from the real, already-recorded payments - see
  // features/invoices/calculations.ts's own docstring for why this is
  // a display-only sum, not a re-derivation of record_payment's own
  // validation.
  // F-03: voided payments stay listed but don't count.
  const amountPaid = sumMoney(payments.filter((payment) => !payment.voided_at).map((payment) => payment.amount));
  const balanceDue = invoice ? Number(invoice.total) - amountPaid : 0;

  const paymentForm = useForm<CreatePaymentFormValues>({
    resolver: zodResolver(createPaymentSchema),
    defaultValues: { amount: "", payment_date: "", method: "", reference: "", notes: "" },
  });

  const invalidateInvoice = async () => {
    await queryClient.invalidateQueries({ queryKey: invoiceQueryKey });
    await queryClient.invalidateQueries({ queryKey: paymentsQueryKey });
    // The list's status column and the summary totals change too.
    await queryClient.invalidateQueries({ queryKey: ["invoices", organizationId] });
    await queryClient.invalidateQueries({ queryKey: ["invoices-financial-summary", organizationId] });
  };

  const onVoidPayment = async (reason: string) => {
    if (!csrfToken || !invoiceId || !voidTarget) return;
    await voidPayment(organizationId, invoiceId, voidTarget.id, reason, csrfToken);
    await invalidateInvoice();
  };

  const onIssue = async () => {
    if (!csrfToken || !invoiceId) return;
    setActionError(null);
    try {
      await issueInvoice(organizationId, invoiceId, csrfToken);
      await invalidateInvoice();
    } catch (submitError) {
      setActionError(submitError instanceof ApiError ? submitError.message : "Could not issue the invoice.");
    }
  };

  const onCancel = async () => {
    if (!csrfToken || !invoiceId) return;
    setActionError(null);
    try {
      await cancelInvoice(organizationId, invoiceId, csrfToken);
      await invalidateInvoice();
    } catch (submitError) {
      setActionError(submitError instanceof ApiError ? submitError.message : "Could not cancel the invoice.");
    }
  };

  const onRecordPayment = async (values: CreatePaymentFormValues) => {
    if (!csrfToken || !invoiceId) return;
    setPaymentError(null);
    try {
      await recordPayment(
        organizationId,
        invoiceId,
        {
          amount: values.amount,
          payment_date: values.payment_date,
          method: values.method,
          reference: values.reference || undefined,
          notes: values.notes || undefined,
          idempotency_key: idempotencyKey,
        },
        csrfToken,
      );
      paymentForm.reset({ amount: "", payment_date: "", method: "", reference: "", notes: "" });
      setIdempotencyKey(newIdempotencyKey());
      await invalidateInvoice();
    } catch (submitError) {
      // F-11: a refused date is shown next to the date field, not as a
      // bare "Validation failed".
      if (submitError instanceof ApiError && submitError.details.payment_date) {
        paymentForm.setError("payment_date", { message: "The payment date can't be after today." });
        return;
      }
      setPaymentError(submitError instanceof ApiError ? submitError.message : "Could not record the payment.");
    }
  };

  if (isPending) {
    return (
      <div className="flex items-center justify-center px-6 py-24">
        <p className="text-sm text-foreground/70">Loading invoice…</p>
      </div>
    );
  }

  if (isError || !invoice) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 px-6 py-24">
        <p role="alert" className="text-sm text-destructive">
          {error instanceof ApiError ? error.message : "Invoice not found."}
        </p>
        <Link to="/invoices" className="text-sm font-medium text-primary hover:underline">
          Back to invoices
        </Link>
      </div>
    );
  }

  return (
    <div className="px-4 py-6 sm:px-6 sm:py-8 lg:px-10">
      <div className="flex max-w-3xl flex-col gap-6">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <h1 className="text-2xl font-semibold">Invoice {invoice.invoice_number}</h1>
          <Link to="/invoices" className="text-sm font-medium text-primary hover:underline">
            Back to invoices
          </Link>
        </div>

        <div className="flex flex-col gap-3 rounded-md border border-border bg-card p-4 sm:p-6">
          <Field label="Status" value={STATUS_LABELS[invoice.status]} />
          <Field label="Customer" value={customer ? customer.name : "—"} />
          <Field label="Issue date" value={invoice.issue_date ?? "—"} />
          <Field label="Due date" value={invoice.due_date ?? "—"} />
          <Field label="Payment terms" value={invoice.payment_terms ?? "—"} />
          <Field label="Notes" value={invoice.notes ?? "—"} />
        </div>

        {canManage && (
          <div className="flex flex-wrap gap-3 rounded-md border border-border bg-card p-4 sm:p-6">
            {canEditInvoice(invoice.status) && (
              <Button asChild variant="outline" size="sm">
                <Link to={`/invoices/${invoice.id}/edit`}>Edit</Link>
              </Button>
            )}
            {canIssueInvoice(invoice.status) && (
              <Button type="button" size="sm" onClick={() => void onIssue()}>
                Issue invoice
              </Button>
            )}
            {/* F-03: not while a payment still counts - void it first. */}
            {canCancelInvoice(invoice.status) && amountPaid === 0 && (
              <Button type="button" variant="destructive" size="sm" onClick={() => void onCancel()}>
                Cancel invoice
              </Button>
            )}
            <Button asChild variant="outline" size="sm">
              <a href={invoicePdfUrl(organizationId, invoice.id)} target="_blank" rel="noreferrer">
                View PDF
              </a>
            </Button>
            {actionError && (
              <p role="alert" className="w-full text-sm text-destructive">
                {actionError}
              </p>
            )}
          </div>
        )}

        <div className="flex flex-col gap-3 rounded-md border border-border bg-card p-4 sm:p-6">
          <h2 className="text-lg font-medium">Line items</h2>
          {(lineItems ?? []).length === 0 && <p className="text-sm text-foreground/70">No line items.</p>}
          {(lineItems ?? []).length > 0 && (
            <div className="relative -mx-1 overflow-x-auto px-1">
              <table className="w-full text-left text-sm [&_td]:whitespace-nowrap [&_th]:whitespace-nowrap [&_td:not(:first-child)]:pl-4 [&_th:not(:first-child)]:pl-4">
                <thead>
                  <tr className="border-b border-border">
                    <th className="py-1 font-medium">Description</th>
                    <th className="py-1 text-right font-medium">Qty</th>
                    <th className="py-1 text-right font-medium">Unit price</th>
                    <th className="py-1 text-right font-medium">Tax</th>
                    <th className="py-1 text-right font-medium">Line total</th>
                  </tr>
                </thead>
                <tbody>
                  {(lineItems ?? []).map((item) => (
                    <tr key={item.id} className="border-b border-border/50">
                      <td className="py-1">{item.description}</td>
                      <td className="py-1 text-right">{item.quantity}</td>
                      <td className="py-1 text-right">{formatMoney(item.unit_price, invoice.currency)}</td>
                      <td className="py-1 text-right">{item.tax_rate ? `${item.tax_rate}%` : "—"}</td>
                      <td className="py-1 text-right">{formatMoney(item.line_total, invoice.currency)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="ml-auto flex w-64 flex-col gap-1 text-sm">
            <TotalRow label="Subtotal" value={formatMoney(invoice.subtotal, invoice.currency)} />
            <TotalRow label="Tax" value={formatMoney(invoice.tax_total, invoice.currency)} />
            <TotalRow label="Discount" value={`-${formatMoney(invoice.discount_total, invoice.currency)}`} />
            <TotalRow label="Total" value={formatMoney(invoice.total, invoice.currency)} emphasize />
          </div>
        </div>

        <div className="flex flex-col gap-3 rounded-md border border-border bg-card p-4 sm:p-6">
          <h2 className="text-lg font-medium">Payments</h2>
          <div className="ml-auto flex w-64 flex-col gap-1 text-sm">
            <TotalRow label="Amount paid" value={formatMoney(amountPaid, invoice.currency)} />
            <TotalRow label="Balance due" value={formatMoney(balanceDue, invoice.currency)} emphasize />
          </div>
          {payments.length === 0 && <p className="text-sm text-foreground/70">No payments recorded yet.</p>}
          {payments.length > 0 && (
            <ul className="flex flex-col gap-2">
              {payments.map((payment) => (
                <li
                  key={payment.id}
                  className={`flex flex-col gap-1 rounded-md border border-border p-2 text-sm ${payment.voided_at ? "bg-muted/40" : ""}`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className={payment.voided_at ? "text-foreground/60" : ""}>
                      {payment.payment_date} · {payment.method}
                      {payment.reference ? ` · ${payment.reference}` : ""}
                    </span>
                    <span className="flex items-center gap-3">
                      {payment.voided_at && (
                        <span className="rounded-sm border border-border px-1.5 py-0.5 text-xs font-medium text-foreground/70">
                          Voided
                        </span>
                      )}
                      <span className={payment.voided_at ? "text-foreground/60 line-through" : "font-medium"}>
                        {formatMoney(payment.amount, invoice.currency)}
                      </span>
                      {canManage && !payment.voided_at && canVoidPayments(invoice.status) && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setVoidTarget(payment)}
                          aria-label={`Void the payment of ${formatMoney(payment.amount, invoice.currency)} on ${payment.payment_date}`}
                        >
                          Void
                        </Button>
                      )}
                    </span>
                  </div>
                  {payment.voided_at && (
                    <p className="text-xs text-foreground/70">
                      Voided on {payment.voided_at.slice(0, 10)}: {payment.void_reason}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}

          {canManage && canRecordPayment(invoice.status) && (
            <form
              className="flex flex-col gap-3 border-t border-border pt-4"
              onSubmit={paymentForm.handleSubmit(onRecordPayment)}
              noValidate
            >
              <h3 className="text-sm font-medium">Record a payment</h3>
              <div className="flex flex-wrap gap-4">
                <div className="flex w-32 flex-col gap-1.5">
                  <Label htmlFor="payment-amount">Amount</Label>
                  <Input id="payment-amount" inputMode="decimal" {...paymentForm.register("amount")} />
                  {paymentForm.formState.errors.amount && (
                    <p className="text-sm text-destructive">{paymentForm.formState.errors.amount.message}</p>
                  )}
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="payment-date">Date</Label>
                  <Input
                    id="payment-date"
                    type="date"
                    // F-11: no future dates, by the organization's own calendar.
                    max={activeMembership ? todayInTimezone(activeMembership.organization.timezone) : undefined}
                    {...paymentForm.register("payment_date")}
                  />
                  {paymentForm.formState.errors.payment_date && (
                    <p className="text-sm text-destructive">{paymentForm.formState.errors.payment_date.message}</p>
                  )}
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="payment-method">Method</Label>
                  <Input id="payment-method" placeholder="e.g. bank_transfer" {...paymentForm.register("method")} />
                  {paymentForm.formState.errors.method && (
                    <p className="text-sm text-destructive">{paymentForm.formState.errors.method.message}</p>
                  )}
                </div>
                <div className="flex min-w-[160px] flex-1 flex-col gap-1.5">
                  <Label htmlFor="payment-reference">Reference (optional)</Label>
                  <Input id="payment-reference" {...paymentForm.register("reference")} />
                </div>
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="payment-notes">Notes (optional)</Label>
                <Textarea id="payment-notes" {...paymentForm.register("notes")} />
              </div>
              {paymentError && (
                <p role="alert" className="text-sm text-destructive">
                  {paymentError}
                </p>
              )}
              <Button type="submit" size="sm" className="self-start" disabled={paymentForm.formState.isSubmitting}>
                {paymentForm.formState.isSubmitting ? "Recording…" : "Record payment"}
              </Button>
            </form>
          )}
        </div>
      </div>
      <VoidPaymentDialog
        open={voidTarget !== null}
        onOpenChange={(open) => {
          if (!open) setVoidTarget(null);
        }}
        paymentLabel={
          voidTarget ? `The payment of ${formatMoney(voidTarget.amount, invoice.currency)} on ${voidTarget.payment_date}` : ""
        }
        onVoid={onVoidPayment}
      />
    </div>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      <span className="text-sm">{value}</span>
    </div>
  );
}

function TotalRow({ label, value, emphasize }: { label: string; value: string; emphasize?: boolean }) {
  return (
    <div className={`flex items-center justify-between ${emphasize ? "border-t border-border pt-1 font-semibold" : ""}`}>
      <span>{label}</span>
      <span>{value}</span>
    </div>
  );
}
