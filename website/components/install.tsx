'use client';

import { Check, Copy } from 'lucide-react';
import { useState } from 'react';

export function Install({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);

  return (
    <button
      type="button"
      onClick={async () => {
        await navigator.clipboard.writeText(command);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
      className="group inline-flex h-10 items-center gap-3 rounded-md border bg-fd-card px-4 font-mono text-sm transition-colors hover:border-fd-muted-foreground/40"
    >
      <span className="text-fd-muted-foreground">$</span>
      <span>{command}</span>
      {copied ? (
        <Check className="size-3.5 text-brand" />
      ) : (
        <Copy className="size-3.5 text-fd-muted-foreground transition-colors group-hover:text-fd-foreground" />
      )}
      <span className="sr-only">Copy install command</span>
    </button>
  );
}
