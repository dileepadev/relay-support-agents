import { scryptSync } from "node:crypto";

/** Test-only staff accounts for the local end-to-end stack. Synthetic; never deployed. */
export const STAFF = { username: "alex.specialist", password: "e2e-only-password" };
/** A lead may use the kill switches (STAFF_LEADS). */
export const LEAD = { username: "lee.lead", password: "e2e-only-lead-password" };

const SALT = Buffer.from("e2e-only-salt-00");

/** `scrypt$<salt>$<hash>` with the parameters `api/sessions.py` uses (n=2^14, r=8, p=1). */
export function staffHash(account: { password: string } = STAFF): string {
  const digest = scryptSync(account.password, SALT, 64, { N: 2 ** 14, r: 8, p: 1 });
  return ["scrypt", SALT.toString("base64"), digest.toString("base64")].join("$");
}
