import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

const REASON_MAX_LENGTH = 500;

interface VoidPaymentDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** e.g. "$40.00 on 2026-01-15", so the user can see which payment. */
  paymentLabel: string;
  /** Voids the payment. A thrown error's message is shown in the dialog. */
  onVoid: (reason: string) => Promise<void>;
}

// F-03: voiding needs a reason, so this is ConfirmDialog plus one field.
export function VoidPaymentDialog({ open, onOpenChange, paymentLabel, onVoid }: VoidPaymentDialogProps) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isWorking, setIsWorking] = useState(false);

  const close = (nextOpen: boolean) => {
    if (!nextOpen) {
      setReason("");
      setError(null);
    }
    onOpenChange(nextOpen);
  };

  const submit = async () => {
    if (!reason.trim()) {
      setError("Say why this payment is being voided.");
      return;
    }
    setError(null);
    setIsWorking(true);
    try {
      await onVoid(reason.trim());
      close(false);
    } catch (voidError) {
      setError(voidError instanceof Error ? voidError.message : "Something went wrong. Please try again.");
    } finally {
      setIsWorking(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Void this payment?</DialogTitle>
          <DialogDescription>
            {paymentLabel} will stay on the invoice, marked voided, and stop counting toward what's been paid. This
            can't be undone; record the payment again if it was voided by mistake.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="void-reason">Reason</Label>
          <Textarea
            id="void-reason"
            maxLength={REASON_MAX_LENGTH}
            placeholder="e.g. Recorded against the wrong invoice"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            aria-invalid={error ? "true" : "false"}
          />
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => close(false)} disabled={isWorking}>
            Keep it
          </Button>
          <Button type="button" variant="destructive" onClick={() => void submit()} disabled={isWorking}>
            Void payment
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
