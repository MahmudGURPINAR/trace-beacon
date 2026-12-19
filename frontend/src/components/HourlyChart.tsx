import { useState } from "react";
import type { HourlyStatBucket } from "../types/api";
import { formatBucketHour, formatBucketRange } from "../lib/format";

interface HourlyChartProps {
  buckets: HourlyStatBucket[];
  total: number;
  loading: boolean;
  projectLabel: string;
}

export function HourlyChart({
  buckets,
  total,
  loading,
  projectLabel,
}: HourlyChartProps) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const maxCount = buckets.reduce((max, b) => (b.count > max ? b.count : max), 0);
  const activeBucket =
    activeIndex !== null && buckets[activeIndex] ? buckets[activeIndex] : null;

  return (
    <section className="tb-panel p-4" aria-label="Son 24 saat olay yoğunluğu">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <h2 className="tb-section-title">Son 24 saat yoğunluğu</h2>
          <span className="caption-mono">{projectLabel}</span>
        </div>

        <div className="flex items-center gap-3 caption-mono tabular-nums">
          {activeBucket ? (
            <span style={{ color: "var(--text-ink)" }}>
              {formatBucketRange(activeBucket.hour)} · {activeBucket.count} olay
            </span>
          ) : (
            <span>
              Toplam:{" "}
              <span style={{ color: "var(--text-ink)" }}>{total}</span> olay
            </span>
          )}
        </div>
      </div>

      {loading && buckets.length === 0 ? (
        <div
          className="grid h-24 items-end gap-1 pt-2"
          style={{ gridTemplateColumns: "repeat(24, minmax(0, 1fr))" }}
        >
          {Array.from({ length: 24 }).map((_, idx) => (
            <div key={idx} className="tb-skeleton h-2 w-full" />
          ))}
        </div>
      ) : (
        <div
          className="relative"
          onMouseLeave={() => setActiveIndex(null)}
        >
          <div
            className="grid h-24 items-end gap-1 border-b pb-1"
            style={{
              gridTemplateColumns: `repeat(${Math.max(buckets.length, 24)}, minmax(0, 1fr))`,
              borderColor: "var(--border-hairline)",
            }}
          >
            {buckets.map((bucket, idx) => {
              const isHovered = activeIndex === idx;
              const ratio = maxCount > 0 ? bucket.count / maxCount : 0;
              const heightPx =
                bucket.count === 0 ? 1 : Math.max(4, Math.round(ratio * 84));

              return (
                <button
                  key={bucket.hour}
                  type="button"
                  onClick={() => setActiveIndex(idx)}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onFocus={() => setActiveIndex(idx)}
                  onBlur={() => setActiveIndex(null)}
                  className="group relative flex h-full w-full items-end justify-center cursor-default rounded-[2px] p-0"
                  aria-label={`${formatBucketRange(bucket.hour)}: ${bucket.count} olay`}
                  style={{
                    backgroundColor: isHovered
                      ? "var(--bg-surface-2)"
                      : "transparent",
                  }}
                >
                  {isHovered && (
                    <span
                      role="tooltip"
                      className="pointer-events-none absolute -top-9 z-20 whitespace-nowrap rounded-[6px] border px-2 py-1 caption-mono tabular-nums"
                      style={{
                        backgroundColor: "var(--bg-surface)",
                        borderColor: "var(--border-strong)",
                        color: "var(--text-ink)",
                        boxShadow: "var(--shadow-subtle)",
                        left: idx < 3 ? "0" : idx > buckets.length - 4 ? "auto" : "50%",
                        right: idx > buckets.length - 4 ? "0" : "auto",
                        transform:
                          idx < 3 || idx > buckets.length - 4
                            ? "none"
                            : "translateX(-50%)",
                      }}
                    >
                      {formatBucketHour(bucket.hour)} · {bucket.count} olay
                    </span>
                  )}
                  <span
                    className="block w-full rounded-t-[2px] transition-colors duration-150"
                    style={{
                      height: `${heightPx}px`,
                      backgroundColor:
                        bucket.count === 0
                          ? "var(--border-hairline)"
                          : isHovered
                            ? "var(--text-ink)"
                            : "var(--text-body)",
                    }}
                  />
                </button>
              );
            })}
          </div>

          {buckets.length > 0 && (
            <div className="mt-2 flex items-center justify-between caption-mono tabular-nums">
              <span>{formatBucketHour(buckets[0].hour)}</span>
              {buckets[6] && <span>{formatBucketHour(buckets[6].hour)}</span>}
              {buckets[12] && <span>{formatBucketHour(buckets[12].hour)}</span>}
              {buckets[18] && <span>{formatBucketHour(buckets[18].hour)}</span>}
              <span>Şimdi</span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
