import { z } from "zod";

// Deliberately minimal (spec Section 32: never duplicate backend
// business logic) - app/invoices/schemas.py remains the source of
// truth for every real constraint (e.g. a percentage discount capped
// at 100, the sum of payments never exceeding the balance). These
// only catch the obviously-malformed case early, as a UX nicety.

// The server keeps money and quantities to 2 decimal places (and rejects
// more); say so in the form instead of after a failed save.
const TWO_DECIMALS = /^\s*\d+(\.\d{1,2})?\s*$/;
const twoDecimals = (label: string) =>
  z.string().min(1, `${label} is required.`).regex(TWO_DECIMALS, `${label} must be a number with at most 2 decimal places.`);
const optionalTwoDecimals = (label: string) =>
  z
    .string()
    .regex(TWO_DECIMALS, `${label} must be a number with at most 2 decimal places.`)
    .optional()
    .or(z.literal(""));

export const lineItemSchema = z.object({
  description: z.string().min(1, "Description is required."),
  quantity: twoDecimals("Quantity"),
  unit_price: twoDecimals("Unit price"),
  tax_rate: optionalTwoDecimals("Tax rate"),
});

export type LineItemFormValues = z.infer<typeof lineItemSchema>;

export const invoiceFormSchema = z.object({
  customer_id: z.string().min(1, "Customer is required."),
  currency: z
    .string()
    .trim()
    .length(3, "Currency must be a 3-letter code.")
    .transform((value) => value.toUpperCase()),
  issue_date: z.string().optional().or(z.literal("")),
  due_date: z.string().optional().or(z.literal("")),
  notes: z.string().optional().or(z.literal("")),
  payment_terms: z.string().optional().or(z.literal("")),
  discount_type: z.enum(["flat", "percentage"]),
  discount_value: optionalTwoDecimals("Discount"),
  line_items: z.array(lineItemSchema),
});

export type InvoiceFormValues = z.infer<typeof invoiceFormSchema>;

export const createPaymentSchema = z.object({
  amount: twoDecimals("Amount"),
  payment_date: z.string().min(1, "Payment date is required."),
  method: z.string().min(1, "Method is required.").max(50),
  reference: z.string().max(255).optional().or(z.literal("")),
  notes: z.string().optional().or(z.literal("")),
});

export type CreatePaymentFormValues = z.infer<typeof createPaymentSchema>;
