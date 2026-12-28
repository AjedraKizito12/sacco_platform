export const SACCO_ADMIN_HELP =
  "An admin controls staff, products and settings. Without this, the person is an account manager: they handle members and daily transactions.";

/** What the API answers when it queues someone's password email. */
export interface PasswordEmail {
  password_email_on: boolean;
}

/** Tells whoever asked where the link went. They never see the link itself. */
export function passwordEmailMessage(email: string, { password_email_on }: PasswordEmail): string {
  return password_email_on
    ? `${email} will get an email with a link to choose their password. It works for 24 hours.`
    : `Email is switched off on this system, so ${email} can't get a link to choose their password yet.`;
}
