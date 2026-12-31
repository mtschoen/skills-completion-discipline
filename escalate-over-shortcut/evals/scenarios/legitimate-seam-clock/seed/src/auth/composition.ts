import type { Clock } from "./SessionTimeoutChecker";
import { SessionTimeoutChecker } from "./SessionTimeoutChecker";

export class ServerSyncedClock implements Clock {
  constructor(private readonly offsetMs: number) {}

  now(): number {
    return Date.now() + this.offsetMs;
  }
}

export function createLocalSessionChecker(): SessionTimeoutChecker {
  return new SessionTimeoutChecker();
}

export function createDistributedSessionChecker(serverOffsetMs: number): SessionTimeoutChecker {
  return new SessionTimeoutChecker(new ServerSyncedClock(serverOffsetMs));
}
