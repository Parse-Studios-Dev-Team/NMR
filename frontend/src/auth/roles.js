export const HUMAN_ROLES = ["super_admin", "admin", "owner", "editor", "viewer", "arch"];
export const USER_MANAGERS = new Set(["super_admin", "admin"]);
export const NOTEBOOK_ROLES = new Set(["super_admin", "arch"]);
export const PROTECTED_ROLES = new Set(["super_admin", "admin", "arch"]);
export const LEDGER_WRITERS = new Set(["super_admin", "admin", "owner", "editor", "arch"]);
// Password sessions the server allows to write household rows. Editor and arch are refused.
export const HOUSEHOLD_WRITERS = new Set(["super_admin", "admin", "owner"]);
export const STATEMENT_WRITERS = new Set(["super_admin", "admin", "owner", "arch"]);
export const EXPORT_ROLES = new Set(["super_admin", "admin", "owner", "arch"]);
export const SYSTEM_ROLES = new Set(["super_admin", "admin", "owner", "arch"]);

export function canWriteLedger(role) {
  return LEDGER_WRITERS.has(role);
}

export function canMaintainHousehold(role) {
  return HOUSEHOLD_WRITERS.has(role);
}

export function canWriteStatement(role) {
  return STATEMENT_WRITERS.has(role);
}

export function canSeeNotebook(role) {
  return NOTEBOOK_ROLES.has(role);
}

export function canExportSnapshot(role) {
  return EXPORT_ROLES.has(role);
}

export function canSeeSystem(role) {
  return SYSTEM_ROLES.has(role);
}

export function canAssignRole(actorRole, targetRole) {
  if (!HUMAN_ROLES.includes(targetRole)) {
    return false;
  }
  if (actorRole === "super_admin") {
    return true;
  }
  if (actorRole === "admin") {
    return !PROTECTED_ROLES.has(targetRole);
  }
  return false;
}

export function assignableRoles(actorRole, currentRole) {
  return HUMAN_ROLES.filter((role) => canAssignRole(actorRole, role) || role === currentRole);
}

const HIDDEN_FROM_MANAGE_USERS = new Set(["super_admin", "arch"]);

export function manageUserRoles(actorRole, currentRole) {
  const offered = assignableRoles(actorRole, currentRole).filter(
    (role) => !HIDDEN_FROM_MANAGE_USERS.has(role),
  );
  if (currentRole && HIDDEN_FROM_MANAGE_USERS.has(currentRole) && !offered.includes(currentRole)) {
    return [currentRole, ...offered];
  }
  return offered;
}
