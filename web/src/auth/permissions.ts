// What each role may do: one allow list per role, a copy of `x-role-permissions` in the OpenAPI
// contract (permissions.test.ts fails when the two differ). It only decides which controls the UI
// shows; the server checks every call.
import type { components } from "../api/types";

export type Role = components["schemas"]["Role"];

export type Permission =
  | "fleet:read"
  | "mission:read"
  | "alert:read"
  | "command:send"
  | "mission:write"
  | "alert:ack"
  | "alert:remove"
  | "mission:remove"
  | "drone:admin"
  | "user:admin"
  | "audit:read"
  | "logs:read"
  | "feedback:read"
  | "feedback:delete"
  | "sandbox:use";

const VIEWER: readonly Permission[] = ["fleet:read", "mission:read", "alert:read"];
const OPERATE: readonly Permission[] = ["command:send", "mission:write", "alert:ack", "alert:remove", "mission:remove"];

export const ROLE_PERMISSIONS: Readonly<Record<Role, readonly Permission[]>> = {
  admin: [...VIEWER, ...OPERATE, "drone:admin", "user:admin", "audit:read", "logs:read", "feedback:read", "feedback:delete", "sandbox:use"],
  dispatcher: [...VIEWER, ...OPERATE],
  viewer: VIEWER,
  visitor: [...VIEWER, ...OPERATE, "sandbox:use"],
};

const isRole = (role: unknown): role is Role => typeof role === "string" && Object.hasOwn(ROLE_PERMISSIONS, role);

/** A signed-in user whose role is missing or unknown is a viewer (issue 44): no action controls. */
export function roleAllows(role: unknown, permission: Permission): boolean {
  return ROLE_PERMISSIONS[isRole(role) ? role : "viewer"].includes(permission);
}
