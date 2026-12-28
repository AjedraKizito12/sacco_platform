import type { ReactNode } from "react";

// Parallel-route layout: `modal` shows /staff/new over the list.
export default function StaffLayout({
  children,
  modal,
}: {
  children: ReactNode;
  modal: ReactNode;
}) {
  return (
    <>
      {children}
      {modal}
    </>
  );
}
