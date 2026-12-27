import { userHasPermission } from "@/auth/permissions";

type User = Parameters<typeof userHasPermission>[0];

/**
 * Which sections of /platform/settings/security the user may see. Gated per
 * section, not per page: signing keys are superuser-only, dependency scans
 * are support+ (matching GET /platform/security/dependencies). The page
 * denies access only when both are false.
 */
export function visibleSecuritySections(user: User): {
  jwtKeys: boolean;
  dependencies: boolean;
} {
  return {
    jwtKeys: userHasPermission(user, "platform.security.jwt_keys.read"),
    dependencies: userHasPermission(user, "platform.security.dependencies.read"),
  };
}
