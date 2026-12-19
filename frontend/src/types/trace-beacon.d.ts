declare module "@sdk" {
  export type SdkEventLevel = "debug" | "info" | "warning" | "error" | "fatal";

  export interface TraceBeaconConfig {
    endpoint: string;
    apiKey: string;
    environment?: string;
    timeoutMs?: number;
    attachGlobalHandlers?: boolean;
  }

  export interface TraceBeaconCaptureOptions {
    level?: SdkEventLevel;
    extra?: Record<string, unknown> | null;
    requestContext?: Record<string, unknown> | null;
  }

  export interface TraceBeaconIngestAck {
    event_id?: string;
    issue_id?: string;
    fingerprint?: string;
    status?: string;
    occurrence_count?: number;
    reopened?: boolean;
    spike_triggered?: boolean;
  }

  export interface TraceBeaconStats {
    sent: number;
    delivered: number;
    failed: number;
    lastStatus: number | null;
    lastResponse: TraceBeaconIngestAck | null;
    pending: number;
    active: boolean;
  }

  export interface TraceBeaconClient {
    captureException(
      error: unknown,
      options?: TraceBeaconCaptureOptions
    ): Promise<boolean>;
    captureMessage(
      message: string,
      options?: TraceBeaconCaptureOptions
    ): Promise<boolean>;
    flush(timeoutMs?: number): Promise<boolean>;
    uninstall(): void;
    getStats(): TraceBeaconStats;
  }

  export function createClient(config?: Partial<TraceBeaconConfig>): TraceBeaconClient;
  export function init(
    configOrEndpoint: Partial<TraceBeaconConfig> | string,
    apiKey?: string,
    options?: Omit<Partial<TraceBeaconConfig>, "endpoint" | "apiKey">
  ): TraceBeaconClient;
  export function captureException(
    error: unknown,
    options?: TraceBeaconCaptureOptions
  ): Promise<boolean>;
  export function captureMessage(
    message: string,
    options?: TraceBeaconCaptureOptions
  ): Promise<boolean>;
  export function flush(timeoutMs?: number): Promise<boolean>;
  export function uninstall(): void;

  const traceBeaconDefault: {
    init: typeof init;
    createClient: typeof createClient;
    captureException: typeof captureException;
    captureMessage: typeof captureMessage;
    flush: typeof flush;
    uninstall: typeof uninstall;
  };

  export default traceBeaconDefault;
}
