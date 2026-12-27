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

interface CloseRequestDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Closes the request. A thrown error's message is shown in the dialog. */
  onClose: (reason: string) => Promise<void>;
}

// F-04 (D3): closing a request nobody worked on (spam, duplicate,
// withdrawn) needs a reason, which goes into the request's history.
export function CloseRequestDialog({ open, onOpenChange, onClose }: CloseRequestDialogProps) {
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
      setError("Say why this request is being closed.");
      return;
    }
    setError(null);
    setIsWorking(true);
    try {
      await onClose(reason.trim());
      close(false);
    } catch (closeError) {
      setError(closeError instanceof Error ? closeError.message : "Something went wrong. Please try again.");
    } finally {
      setIsWorking(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Close without resolving?</DialogTitle>
          <DialogDescription>
            Use this for spam, duplicates or requests the customer withdrew. A closed request can't be reopened.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="close-reason">Reason</Label>
          <Textarea
            id="close-reason"
            maxLength={REASON_MAX_LENGTH}
            placeholder="e.g. Duplicate of an earlier request"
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
            Keep it open
          </Button>
          <Button type="button" variant="destructive" onClick={() => void submit()} disabled={isWorking}>
            Close request
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
