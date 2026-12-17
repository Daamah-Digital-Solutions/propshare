import { useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { CountrySelect } from "@/components/auth/CountrySelect";
import { useAuth } from "@/contexts/AuthContext";
import { ApiError, authApi } from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

/** Asks an account that has no country of residence for it, once, after sign-in (client
 * 2026-12-07). "Later" puts the question aside for good; the country can still be given from
 * Account Settings. */
export function ResidencePrompt() {
  const { user, applyMe } = useAuth();
  const { toast } = useToast();
  const [country, setCountry] = useState("");
  const [busy, setBusy] = useState(false);
  const [closed, setClosed] = useState(false);

  if (!user?.residence_prompt || closed) return null;

  const answer = async (value: string | null) => {
    setBusy(true);
    try {
      applyMe(await authApi.setResidence(value));
      setClosed(true);
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Please try again.";
      toast({ title: "Could not save", description: message, variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && answer(null)}>
      {/* a stray click outside or Escape must not use up the one-time question: only Later
          or the close button put it aside */}
      <DialogContent
        className="sm:max-w-md"
        onInteractOutside={(e) => e.preventDefault()}
        onEscapeKeyDown={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>Your country of residence</DialogTitle>
          <DialogDescription>
            Tell us where you live. We ask once, and you can change it later in Account Settings.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Label htmlFor="residencePrompt">Country of Residence</Label>
          <CountrySelect id="residencePrompt" value={country} onChange={setCountry} />
        </div>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="ghost" disabled={busy} onClick={() => answer(null)}>
            Later
          </Button>
          <Button disabled={busy || !country} onClick={() => answer(country)}>
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
