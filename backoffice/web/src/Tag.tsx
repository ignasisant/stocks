import type { ReactNode } from "react";

import type { Reason } from "./users.ts";

export function Tag({
  children,
  tone,
  title,
}: {
  children: ReactNode;
  tone?: "up" | "warn" | "down";
  title?: string;
}) {
  return (
    <span className={tone ? `bo-tag bo-tag-${tone}` : "bo-tag"} title={title}>
      {children}
    </span>
  );
}

/** Why an account needs a look: a failed import in red, the rest in amber. */
export function ReasonTag({ reason: r }: { reason: Reason }) {
  return (
    <Tag tone={r.id === "importError" ? "down" : "warn"} title={r.hint}>
      {r.label}
    </Tag>
  );
}
