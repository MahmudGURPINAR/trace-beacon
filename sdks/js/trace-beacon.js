/**
 * Trace Beacon JavaScript SDK (ESM, zero dependencies).
 * Works in modern browsers (Vite/React) and Node.js 24+.
 */

const SDK_NAME = "trace-beacon-js";
const SDK_VERSION = "0.1.0";
const DEFAULT_TIMEOUT_MS = 2000;
const MAX_IN_FLIGHT = 100;
const VALID_LEVELS = new Set(["debug", "info", "warning", "error", "fatal"]);

let defaultClient = null;

function resolveIngestUrl(endpoint) {
  if (typeof endpoint !== "string") return null;
  const trimmed = endpoint.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    const base = `${parsed.origin}${parsed.pathname.replace(/\/+$/, "")}`;
    return base.endsWith("/api/v1/ingest") ? base : `${base}/api/v1/ingest`;
  } catch {
    return null;
  }
}

function normalizeConfig(configOrEndpoint, apiKey, options, defaultAttach) {
  let raw = {};
  if (typeof configOrEndpoint === "string") {
    raw = {
      ...(options && typeof options === "object" ? options : {}),
      endpoint: configOrEndpoint,
      apiKey,
    };
  } else if (configOrEndpoint && typeof configOrEndpoint === "object") {
    raw = configOrEndpoint;
  }

  const environment =
    typeof raw.environment === "string" && raw.environment.trim()
      ? raw.environment.trim().slice(0, 100)
      : "production";

  const timeoutMs =
    typeof raw.timeoutMs === "number" &&
    Number.isFinite(raw.timeoutMs) &&
    raw.timeoutMs > 0
      ? raw.timeoutMs
      : DEFAULT_TIMEOUT_MS;

  const attachGlobalHandlers =
    raw.attachGlobalHandlers !== undefined
      ? raw.attachGlobalHandlers !== false
      : defaultAttach;

  return {
    endpoint: typeof raw.endpoint === "string" ? raw.endpoint : "",
    apiKey: typeof raw.apiKey === "string" ? raw.apiKey.trim() : "",
    environment,
    timeoutMs,
    attachGlobalHandlers,
  };
}

function safeJsonStringify(value) {
  const seen = new WeakSet();
  try {
    return JSON.stringify(value, (_key, val) => {
      if (typeof val === "bigint") return val.toString();
      if (val && typeof val === "object") {
        if (seen.has(val)) return "[Circular]";
        seen.add(val);
      }
      return val;
    });
  } catch {
    return null;
  }
}

function normalizeObject(value) {
  if (value == null) return null;
  if (typeof value === "object" && !Array.isArray(value)) return value;
  return { value };
}

function normalizeLevel(level, fallback) {
  return typeof level === "string" && VALID_LEVELS.has(level) ? level : fallback;
}

function getBrowserRequestContext(requestContext) {
  if (requestContext !== undefined) {
    return normalizeObject(requestContext);
  }
  try {
    if (
      typeof window !== "undefined" &&
      window.location &&
      typeof window.location.href === "string"
    ) {
      return { url: window.location.href };
    }
  } catch {
    // Ignore restricted location access.
  }
  return null;
}

function extractErrorFields(error, fallbackType = "Error") {
  if (error instanceof Error) {
    const errorType =
      typeof error.name === "string" && error.name.trim()
        ? error.name.trim()
        : fallbackType;
    const message =
      typeof error.message === "string" ? error.message : String(error);
    const stackTrace =
      typeof error.stack === "string" && error.stack ? error.stack : null;
    return { errorType, message, stackTrace };
  }

  if (error && typeof error === "object") {
    const errorType =
      typeof error.name === "string" && error.name.trim()
        ? error.name.trim()
        : fallbackType;
    const message =
      typeof error.message === "string"
        ? error.message
        : safeJsonStringify(error) || String(error);
    const stackTrace =
      typeof error.stack === "string" && error.stack ? error.stack : null;
    return { errorType, message, stackTrace };
  }

  if (typeof error === "string") {
    return { errorType: fallbackType, message: error, stackTrace: null };
  }

  return {
    errorType: fallbackType,
    message: error == null ? "Unknown error" : String(error),
    stackTrace: null,
  };
}

export function createClient(config = {}) {
  const settings = normalizeConfig(config, undefined, undefined, false);
  const ingestUrl = resolveIngestUrl(settings.endpoint);
  const active = Boolean(ingestUrl && settings.apiKey);

  const inFlight = new Set();
  const stats = {
    sent: 0,
    delivered: 0,
    failed: 0,
    lastStatus: null,
    lastResponse: null,
  };

  let installed = false;
  let previousOnError = null;
  let onErrorHandler = null;
  let onRejectionHandler = null;

  function buildPayload({
    errorType,
    message,
    stackTrace,
    level,
    extra,
    requestContext,
  }) {
    const cleanType =
      typeof errorType === "string" && errorType.trim()
        ? errorType.trim().slice(0, 200)
        : "Error";
    const cleanMessage = String(message ?? "").slice(0, 20000);
    const cleanStack =
      typeof stackTrace === "string" && stackTrace
        ? stackTrace.slice(0, 100000)
        : null;

    return {
      error_type: cleanType,
      message: cleanMessage,
      stack_trace: cleanStack,
      level,
      environment: settings.environment,
      request_context: getBrowserRequestContext(requestContext),
      extra: normalizeObject(extra),
      sdk_name: SDK_NAME,
      sdk_version: SDK_VERSION,
      timestamp: new Date().toISOString(),
    };
  }

  function sendPayload(payload) {
    if (!active || typeof fetch !== "function" || inFlight.size >= MAX_IN_FLIGHT) {
      stats.failed += 1;
      return Promise.resolve(false);
    }

    const body = safeJsonStringify(payload);
    if (!body) {
      stats.failed += 1;
      return Promise.resolve(false);
    }

    stats.sent += 1;

    const task = (async () => {
      let timer = null;
      try {
        const controller =
          typeof AbortController === "function" ? new AbortController() : null;
        if (controller) {
          timer = setTimeout(() => controller.abort(), settings.timeoutMs);
        }

        const response = await fetch(ingestUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-API-Key": settings.apiKey,
          },
          body,
          signal: controller ? controller.signal : undefined,
        });

        stats.lastStatus = response.status;
        if (response.ok) {
          try {
            stats.lastResponse = await response.json();
          } catch {
            stats.lastResponse = null;
          }
          stats.delivered += 1;
          return true;
        }

        try {
          await response.body?.cancel?.();
        } catch {
          // Ignore body cancel errors.
        }
        stats.failed += 1;
        return false;
      } catch {
        stats.failed += 1;
        return false;
      } finally {
        if (timer !== null) {
          clearTimeout(timer);
        }
        inFlight.delete(task);
      }
    })();

    inFlight.add(task);
    return task;
  }

  function captureException(error, options = {}) {
    try {
      const opts = options && typeof options === "object" ? options : {};
      const { errorType, message, stackTrace } = extractErrorFields(error);
      const payload = buildPayload({
        errorType,
        message,
        stackTrace,
        level: normalizeLevel(opts.level, "error"),
        extra: opts.extra,
        requestContext: opts.requestContext,
      });
      return sendPayload(payload);
    } catch {
      stats.failed += 1;
      return Promise.resolve(false);
    }
  }

  function captureMessage(message, options = {}) {
    try {
      const opts = options && typeof options === "object" ? options : {};
      const payload = buildPayload({
        errorType: "Message",
        message: message == null ? "" : String(message),
        stackTrace: null,
        level: normalizeLevel(opts.level, "info"),
        extra: opts.extra,
        requestContext: opts.requestContext,
      });
      return sendPayload(payload);
    } catch {
      stats.failed += 1;
      return Promise.resolve(false);
    }
  }

  function flush(timeoutMs = 3000) {
    if (inFlight.size === 0) {
      return Promise.resolve(true);
    }

    const waitMs =
      typeof timeoutMs === "number" && Number.isFinite(timeoutMs) && timeoutMs > 0
        ? timeoutMs
        : 3000;

    return new Promise((resolve) => {
      let settled = false;
      const done = (result) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve(result);
      };

      const timer = setTimeout(() => done(false), waitMs);
      Promise.allSettled(Array.from(inFlight)).then(() => done(true));
    });
  }

  function attachGlobalHandlers() {
    if (installed || typeof window === "undefined") return;
    try {
      previousOnError = window.onerror;

      onErrorHandler = (message, source, lineno, colno, error) => {
        try {
          if (error) {
            captureException(error, {
              extra: { source, lineno, colno, handler: "window.onerror" },
            });
          } else {
            const location = source ? `    at ${source}:${lineno || 0}:${colno || 0}` : null;
            captureException(
              {
                name: "Error",
                message: typeof message === "string" ? message : "Script error",
                stack: location,
              },
              {
                extra: { source, lineno, colno, handler: "window.onerror" },
              }
            );
          }
        } catch {
          // Never throw from global error handler.
        }

        if (typeof previousOnError === "function") {
          return previousOnError.call(window, message, source, lineno, colno, error);
        }
        return false;
      };

      onRejectionHandler = (event) => {
        try {
          const reason = event && "reason" in event ? event.reason : event;
          const { errorType, message, stackTrace } = extractErrorFields(
            reason,
            "UnhandledRejection"
          );
          sendPayload(
            buildPayload({
              errorType,
              message,
              stackTrace,
              level: "error",
              extra: { handler: "unhandledrejection" },
              requestContext: undefined,
            })
          );
        } catch {
          // Never throw from unhandledrejection handler.
        }
      };

      window.onerror = onErrorHandler;
      if (typeof window.addEventListener === "function") {
        window.addEventListener("unhandledrejection", onRejectionHandler);
      }
      installed = true;
    } catch {
      // Ignore environments with non-writable window properties.
    }
  }

  function uninstall() {
    if (!installed || typeof window === "undefined") return;
    try {
      if (window.onerror === onErrorHandler) {
        window.onerror = previousOnError;
      }
      if (
        typeof window.removeEventListener === "function" &&
        onRejectionHandler
      ) {
        window.removeEventListener("unhandledrejection", onRejectionHandler);
      }
    } catch {
      // Never throw on uninstall.
    } finally {
      installed = false;
      previousOnError = null;
      onErrorHandler = null;
      onRejectionHandler = null;
    }
  }

  function getStats() {
    return {
      ...stats,
      pending: inFlight.size,
      active,
    };
  }

  if (settings.attachGlobalHandlers) {
    attachGlobalHandlers();
  }

  return {
    captureException,
    captureMessage,
    flush,
    uninstall,
    getStats,
  };
}

export function init(configOrEndpoint, apiKey, options) {
  if (defaultClient) {
    defaultClient.uninstall();
  }
  const normalized = normalizeConfig(configOrEndpoint, apiKey, options, true);
  defaultClient = createClient(normalized);
  return defaultClient;
}

export function captureException(error, options = {}) {
  if (!defaultClient) return Promise.resolve(false);
  return defaultClient.captureException(error, options);
}

export function captureMessage(message, options = {}) {
  if (!defaultClient) return Promise.resolve(false);
  return defaultClient.captureMessage(message, options);
}

export function flush(timeoutMs = 3000) {
  if (!defaultClient) return Promise.resolve(true);
  return defaultClient.flush(timeoutMs);
}

export function uninstall() {
  if (!defaultClient) return;
  defaultClient.uninstall();
  defaultClient = null;
}

export default {
  init,
  createClient,
  captureException,
  captureMessage,
  flush,
  uninstall,
};
