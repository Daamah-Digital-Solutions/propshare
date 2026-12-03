import type { ReactNode } from "react";
import { DoorOpen } from "lucide-react";

/**
 * A label that sits on a property photo. Client 2026-12-03: the light, see-through labels
 * vanished into colourful photos, so every label on a photo is solid with a shadow.
 */
export function PhotoTag({ className, children }: { className: string; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-semibold leading-none shadow-md ring-1 ring-black/10 ${className}`}
    >
      {children}
    </span>
  );
}

/**
 * Every listed property can be exited before its term: its units sell on the secondary
 * market or to a liquidity provider. Client 2026-12-03: say so on the card, readable on the photo.
 */
export function ExitEligibleTag() {
  return (
    <PhotoTag className="bg-sky-700 text-white">
      <DoorOpen size={12} aria-hidden="true" />
      Exit Eligible
    </PhotoTag>
  );
}

/** A soft shade at the top and bottom of a photo so its labels stand out. */
export function PhotoShade() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 bg-gradient-to-b from-black/35 via-transparent to-black/35"
    />
  );
}

export default PhotoTag;
