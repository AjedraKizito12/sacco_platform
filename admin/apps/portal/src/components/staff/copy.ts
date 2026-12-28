export const SACCO_ADMIN_HELP =
  "An admin controls staff, products and settings. Without this, the person is an account manager: they handle members and daily transactions.";

/** How someone turns their one-time code into a password. */
export function passwordCodeInstructions(slug?: string): string {
  const page =
    slug && typeof window !== "undefined"
      ? `${window.location.origin}/reset-password?tenant=${encodeURIComponent(slug)}`
      : "the SACCO's reset password page";
  return `Give this code to the person privately. They open ${page}, paste the code into "Reset token" and choose a password. The code won't be shown again.`;
}
