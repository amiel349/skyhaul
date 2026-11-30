import { describe, expect, it } from "vitest";
import contract from "../../../contracts/openapi/fleet-api.v1.json";
import { ROLE_PERMISSIONS, roleAllows } from "./permissions";

const sorted = (table: Readonly<Record<string, readonly string[]>>) =>
  Object.fromEntries(Object.entries(table).map(([role, permissions]) => [role, [...permissions].sort()]));

describe("role permissions", () => {
  it("is the contract's x-role-permissions, role by role", () => {
    expect(sorted(ROLE_PERMISSIONS)).toEqual(sorted(contract["x-role-permissions"]));
  });

  it("treats a missing or unknown role as a viewer", () => {
    for (const role of [undefined, null, "owner", "toString"]) {
      expect(roleAllows(role, "fleet:read")).toBe(true);
      expect(roleAllows(role, "command:send")).toBe(false);
    }
  });
});
