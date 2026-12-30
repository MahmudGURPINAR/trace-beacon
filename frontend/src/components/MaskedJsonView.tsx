import { Fragment } from "react";

interface MaskedJsonViewProps {
  data: Record<string, unknown> | null;
  emptyLabel: string;
}

const MASKED_TOKEN_REGEX = /(\[MASKED\])/g;

function renderHighlightedLine(line: string, lineIndex: number) {
  const parts = line.split(MASKED_TOKEN_REGEX);
  if (parts.length === 1) {
    return line;
  }

  return parts.map((part, idx) =>
    part === "[MASKED]" ? (
      <span
        key={`${lineIndex}-${idx}`}
        className="inline-block rounded-[4px] border px-1 font-medium"
        style={{
          backgroundColor: "var(--sem-warning-soft)",
          borderColor: "var(--sem-warning-border)",
          color: "var(--sem-warning-text)",
        }}
      >
        [MASKED]
      </span>
    ) : (
      <Fragment key={`${lineIndex}-${idx}`}>{part}</Fragment>
    )
  );
}

export function MaskedJsonView({ data, emptyLabel }: MaskedJsonViewProps) {
  if (!data || Object.keys(data).length === 0) {
    return (
      <p className="caption-mono py-4" style={{ color: "var(--text-caption)" }}>
        {emptyLabel}
      </p>
    );
  }

  let formatted = "";
  try {
    formatted = JSON.stringify(data, null, 2);
  } catch {
    formatted = String(data);
  }

  const lines = formatted.split("\n");

  return (
    <pre
      className="overflow-x-auto font-mono text-[13px] leading-[20px] m-0"
      style={{ color: "var(--text-ink)" }}
    >
      <code>
        {lines.map((line, index) => (
          <div key={index} className="whitespace-pre">
            {renderHighlightedLine(line, index)}
          </div>
        ))}
      </code>
    </pre>
  );
}
