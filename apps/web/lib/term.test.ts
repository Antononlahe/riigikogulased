import { describe, it, expect } from "vitest";
import { withTerm } from "./term";
import { presentParties } from "./party";

describe("archive navigation", () => {
  it("preserves queries, anchors, explicit term changes and external links", () => {
    expect(withTerm("/saadik/ann#kulud", "15")).toBe("/saadik/ann?term=15#kulud");
    expect(withTerm("/api/speeches?q=keel", "16")).toBe("/api/speeches?q=keel&term=16");
    expect(withTerm("/?term=15", "16")).toBe("/?term=15");
    expect(withTerm("https://example.org", "15")).toBe("https://example.org");
    expect(withTerm("/", "xyz")).toBe("/");
  });
  it("includes new factions without merging them with unattached members", () => {
    expect(presentParties(["Uus erakond", null, "SDE", "RE", "RE"])).toEqual(["RE", "SDE", "Uus erakond"]);
  });
});
