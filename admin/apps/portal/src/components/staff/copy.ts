export const SACCO_ADMIN_HELP =
  "An admin manages staff, products and settings and approves requests. For daily entry, such as deposits, they also need a role.";

export const ROLES_HELP =
  "Choose one or more. What the roles allow adds up. Without a role the person can sign in but can't do any work.";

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
