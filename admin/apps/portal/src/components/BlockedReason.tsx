/** Why the button beside it is disabled. Point the button at `id` with aria-describedby. */
export function BlockedReason({ id, children }: { id: string; children: string }) {
  return (
    <p id={id} className="max-w-md text-right text-[13px] text-[var(--text-secondary)]">
      {children}
    </p>
  );
}
