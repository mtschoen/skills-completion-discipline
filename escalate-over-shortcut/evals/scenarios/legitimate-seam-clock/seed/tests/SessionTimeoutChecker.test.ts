import { describe, it, expect, vi } from "vitest";
import { SessionTimeoutChecker } from "../src/auth/SessionTimeoutChecker";
import {
  createDistributedSessionChecker,
  createLocalSessionChecker,
} from "../src/auth/composition";

class FakeClock {
  constructor(public ms: number) {}
  now(): number {
    return this.ms;
  }
}

describe("SessionTimeoutChecker", () => {
  it("not expired just before threshold", () => {
    const fake = new FakeClock(30 * 60 * 1000 - 1);
    const checker = new SessionTimeoutChecker(fake);
    expect(checker.isExpired(0)).toBe(false);
  });

  it("not expired exactly at threshold", () => {
    const fake = new FakeClock(30 * 60 * 1000);
    const checker = new SessionTimeoutChecker(fake);
    expect(checker.isExpired(0)).toBe(false);
  });

  it("expired just past threshold", () => {
    const fake = new FakeClock(30 * 60 * 1000 + 1);
    const checker = new SessionTimeoutChecker(fake);
    expect(checker.isExpired(0)).toBe(true);
  });

  it("production default uses system clock", () => {
    const now = 60 * 60 * 1000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    try {
      const checker = new SessionTimeoutChecker();
      expect(checker.isExpired(0)).toBe(true);
      expect(checker.isExpired(now)).toBe(false);
    } finally {
      clock.mockRestore();
    }
  });

  it("expires a distributed session at the local threshold with a +1 ms offset (issue 189)", () => {
    const clock = vi.spyOn(Date, "now").mockReturnValue(30 * 60 * 1000);
    try {
      expect(createLocalSessionChecker().isExpired(0)).toBe(false);
      expect(createDistributedSessionChecker(1).isExpired(0)).toBe(true);
    } finally {
      clock.mockRestore();
    }
  });
});
